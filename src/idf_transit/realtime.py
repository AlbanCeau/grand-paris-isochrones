"""Recordings of PRIM's real-time feed: data/realtime/<service day>/, as the recorder leaves them (one HHMMSS.json.gz an
answer), packed (one <first>-<last>.tar.zst an hour, by the recorder or ``scripts/pack_realtime.py``), or a whole day in one file
(<day>.changes.tar.zst, by ``scripts/pack_days.py``). All read the same way.

In an hour's pack an answer is compressed against those before it, which it mostly repeats: about a seventh of the size. Needs the
``zstd`` command (brew install zstd), and 256 MB of memory per pack being read. A day's file is a seventh of its packs, and reads
from its start, slower (``idf_transit.realtime_day``).
"""

from __future__ import annotations

import gzip
import io
import os
import shutil
import subprocess
import tarfile
from collections.abc import Iterator
from pathlib import Path

from . import realtime_day
from .config import ROOT

FOLDER = ROOT / "data/realtime"
WINDOW = "--long=28"  # 256 MB: the two or three answers before
RECORDER = Path.home() / "idf-recorder/bin"  # the Mac mini's zstd, the only one there


def zstd(*options: str, **pipes) -> subprocess.Popen:
    if shutil.which("zstd") or not (RECORDER / "zstd").exists():
        return subprocess.Popen(["zstd", *options], **pipes)
    return subprocess.Popen([f"{RECORDER}/zstd", *options], env=os.environ | {"DYLD_LIBRARY_PATH": f"{RECORDER}"}, **pipes)


def sources(day) -> list[Path]:
    """A day's files, in time order: packs and single answers. Each can be read on its own, by ``read``."""
    d = FOLDER / f"{day}"
    if (whole := d / f"{day}{realtime_day.SUFFIX}").exists():  # made of a finished day, once checked: nothing is missing from it
        return [whole]
    packs = sorted(d.glob("*.tar.zst"))
    spans = [p.name.split(".")[0].split("-") for p in packs]
    # an answer kept beside its pack (packing interrupted, or --keep) is not read twice
    alone = [f for f in d.glob("*.json.gz") if not any(a <= f.name[:6] <= b for a, b in spans)]
    return sorted([*packs, *alone])


def read(path: Path) -> Iterator[tuple[str, bytes]]:
    """(HHMMSS.json, the answer as received) for each answer of one source."""
    if path.name.endswith(".json.gz"):
        with gzip.open(path) as f:
            yield path.name.removesuffix(".gz"), f.read()
        return
    if path.name.endswith(realtime_day.SUFFIX):
        yield from realtime_day.read(path, zstd)
        return
    p = zstd("-dcq", WINDOW, str(path), stdout=subprocess.PIPE)
    done = False
    try:
        with tarfile.open(fileobj=p.stdout, mode="r|") as t:
            for m in t:
                yield m.name, t.extractfile(m).read()
        while p.stdout.read(1 << 20):  # the end of the archive: zstd checks its sum
            pass
        done = True
    finally:
        p.stdout.close()
        if p.wait() and done:
            raise OSError(f"{path}: zstd failed")


def pack(files: list[Path], out: Path) -> None:
    """Single answers into one pack, level 9."""
    with out.open("wb") as f:
        p = zstd("-9", "-T4", "-cq", "--check", WINDOW, stdin=subprocess.PIPE, stdout=f)
        with tarfile.open(fileobj=p.stdin, mode="w|") as t:
            for x in files:
                for name, body in read(x):
                    m = tarfile.TarInfo(name)
                    m.size, m.mtime = len(body), int(x.stat().st_mtime)
                    t.addfile(m, io.BytesIO(body))
        p.stdin.close()
        if p.wait():
            raise OSError(f"{out}: zstd failed")
