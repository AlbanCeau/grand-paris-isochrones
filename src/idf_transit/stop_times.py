"""A GTFS feed's stop_times.txt by whole lines (ticket #82). It has 15 million rows, and most steps of a network's build need
two of its columns, or change a few rows. So they read those columns only, and copy the other lines as they are."""

from __future__ import annotations

import csv
import io
import zipfile
from collections.abc import Iterator

import numpy as np
import pandas as pd

NAME = "stop_times.txt"
PIECE = 1 << 26  # bytes read at a time


def pieces(z: zipfile.ZipFile) -> Iterator[bytes]:
    """The file, header included, in pieces that end with a line. A line is a row: ValueError when a quoted field holds a
    line's end."""
    with z.open(NAME) as f:
        rest = b""
        while piece := f.read(PIECE):
            piece = rest + piece
            n = piece.rfind(b"\n") + 1
            rest = piece[n:]
            if n:
                yield _whole(z, piece[:n])
        if rest:
            yield _whole(z, rest + b"\n")


def put(out: zipfile.ZipFile, name: str, text: str | bytes) -> None:
    """Write a table into a feed without the time of day it is written at: the same tables make the same archive, to the
    byte, and a network is named after its feed's bytes (network.network_cache_file)."""
    out.writestr(zipfile.ZipInfo(name), text, compress_type=out.compression, compresslevel=out.compresslevel)


def _whole(z: zipfile.ZipFile, piece: bytes) -> bytes:
    if b'"' in piece:
        text = np.frombuffer(piece, np.uint8)
        if (np.cumsum(text == ord('"'))[text == ord("\n")] % 2).any():
            raise ValueError(f"{z.filename}: a line's end inside a field of {NAME}")
    return piece


def _header(piece: bytes) -> list[str]:
    return next(csv.reader([piece[:piece.index(b"\n")].decode("utf-8-sig").strip()]))


def columns(z: zipfile.ZipFile, *names: str) -> list[tuple[np.ndarray, list[str]]]:
    """Per column of ``names``, each row's value as a number (int32), and the values by number, in order of appearance."""
    import pyarrow as pa
    from pyarrow import csv as pc

    header, codes, seen = None, [[] for _ in names], [{} for _ in names]
    for piece in pieces(z):
        first = header is None
        header = header or _header(piece)
        table = pc.read_csv(pa.py_buffer(piece), read_options=pc.ReadOptions(column_names=header, skip_rows=int(first)),
                            convert_options=pc.ConvertOptions(include_columns=list(names), column_types=dict.fromkeys(names, pa.string())))
        for name, parts, number in zip(names, codes, seen):
            for c in table[name].chunks:
                e = c.dictionary_encode()
                of = [number.setdefault(v, len(number)) for v in e.dictionary.to_pylist()]
                parts.append(np.array(of, np.int32)[e.indices.to_numpy()])
    return [(np.concatenate(parts) if parts else np.zeros(0, np.int32), list(number)) for parts, number in zip(codes, seen)]


def _kept(z: zipfile.ZipFile, keep: np.ndarray) -> Iterator[np.ndarray]:
    """The header and the lines where ``keep`` (one bool per row), as bytes, a piece at a time."""
    at = -1  # the header
    for piece in pieces(z):
        text = np.frombuffer(piece, np.uint8)
        ends = np.flatnonzero(text == ord("\n")) + 1
        kept = np.r_[True, keep[:len(ends) - 1]] if at < 0 else keep[at:at + len(ends)]
        at += len(ends)
        yield text[np.repeat(kept, np.diff(ends, prepend=0))]
    if at != len(keep):
        raise ValueError(f"{z.filename}: {at} lines in {NAME} for {len(keep)} rows")


def copy(src: zipfile.ZipFile, dst: zipfile.ZipFile, keep: np.ndarray, added: bytes = b"") -> None:
    """``src``'s file to ``dst``, the rows where ``keep`` only, each line as it is, then the lines ``added``."""
    with dst.open(NAME, "w", force_zip64=True) as out:
        for lines in _kept(src, keep):
            out.write(lines)
        out.write(added)


def rows(z: zipfile.ZipFile, keep: np.ndarray, **read) -> pd.DataFrame:
    """The rows where ``keep``, every column as text, with their numbers in the file as index (``read``: read_csv's options)."""
    df = pd.read_csv(io.BytesIO(b"".join(x.tobytes() for x in _kept(z, keep))), dtype=str, **read)
    return df.set_index(np.flatnonzero(keep))


def replace(src: zipfile.ZipFile, dst: zipfile.ZipFile, column: str, values: list[tuple[int, str]]) -> None:
    """``src``'s file to ``dst`` with other values in ``column``: (row, value), by row. The other lines as they are."""
    at, k, col = -1, 0, None
    with dst.open(NAME, "w", force_zip64=True) as out:
        for piece in pieces(src):
            col = _header(piece).index(column) if col is None else col
            ends = np.flatnonzero(np.frombuffer(piece, np.uint8) == ord("\n")) + 1
            done = 0
            while k < len(values) and values[k][0] < at + len(ends):
                row, value = values[k]
                end = int(ends[row - at])
                start = int(ends[row - at - 1]) if row > at else 0
                fields = next(csv.reader([piece[start:end].decode()]))
                fields[col] = value
                line = io.StringIO()
                csv.writer(line, lineterminator="\n").writerow(fields)
                out.write(piece[done:start])
                out.write(line.getvalue().encode())
                done, k = end, k + 1
            out.write(piece[done:])
            at += len(ends)
    if k != len(values):
        raise ValueError(f"{src.filename}: no row {values[k][0]} in {NAME}")
