"""A whole recorded day of PRIM's real-time feed in one file, each answer kept as what changed since the one before it.

    <day>.changes.tar.zst    about a seventh of the hourly packs, a six-hundredth of the answers (28 December 2026: 69 MB, 505 MB, 41.6 GB)

An answer is cut into pieces: a trip's head, or one of its calls at a stop. A piece is a text, whose times are taken out, and these times.
Most pieces are the same from one answer to the next, and most of the others only have new times. So an answer is written as: the place of
each piece in the answer before (``step``), whether it changed (``same``), whether its text did (``text``, ``texts``), and its times, as
differences (``shift`` from the same piece before, ``age`` before the answer's own time, ``gap`` from the time before it in the answer).
A text is written once, the first time it is seen in the day.

Nothing here goes by the clock: after answers missed, or an outage, the next one is compared with the last there is, and only takes more
room. An answer that can't be cut (bytes a JSON text never holds) is kept whole. If the feed's form changes so much that pieces can't be
told, ``write`` refuses, and the day stays in its hourly packs.

The file is a tar archive compressed by zstd, one folder per hourly pack it was made from: ``index.json`` (the answers' names, dates and
SHA-256), ``words`` (the new texts) and the streams of numbers, their bytes by rank. It reads from its start, an answer at a time, and
each answer is checked against its SHA-256. If the file is damaged, those before the damage still read.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import multiprocessing
import re
import subprocess
import tarfile
from array import array
from collections import deque
from collections.abc import Callable, Iterator
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

SUFFIX = ".changes.tar.zst"
VERSION = 1
WINDOW = "--long=27"  # 128 MB
LEVEL = ("--ultra", "-19")
NEW = -1_000_000  # the step of a piece that isn't in the answer before
LARGEST = 1 << 20  # bytes of a piece, above which it isn't a trip or a call

CUT = re.compile(rb'(?=\{"RecordedAtTime"|\{"StopPointRef")')
TRIP = re.compile(rb'"DatedVehicleJourneyRef":\{"value":"([^"]*)"')
STAMP = re.compile(rb"(20[0-4]\d-\d\d-\d\d)T([01]\d|2[0-3]):([0-5]\d):([0-5]\d)\.(\d{3})(Z|\+01:00|\+02:00)")
MARKS = {b"Z": b"\x01", b"+01:00": b"\x02", b"+02:00": b"\x03"}
ZONES = {m: (z, h * 3_600_000) for (z, m), h in zip(MARKS.items(), (0, 1, 2), strict=True)}
MARK = re.compile(rb"[\x01-\x03]")
APART = re.compile(rb"[\x00-\x03]")  # what separates the texts and stands for the times
START = dt.datetime(2026, 1, 1)

FLAGS = ("same", "text")
COUNTS = ("step", "texts")
TIMES = ("age", "age0", "shift", "gap")  # ms, written as seconds and milliseconds

_days: dict[bytes, int | None] = {}
_seconds: dict[int, bytes] = {}


# Cutting


def _day(text: bytes) -> int | None:
    """ms from START to a date. None if there is no such date."""
    if text not in _days:
        try:
            _days[text] = (dt.date.fromisoformat(text.decode()) - START.date()).days * 86_400_000
        except ValueError:
            _days[text] = None
    return _days[text]


def _split(piece: bytes) -> tuple[bytes, list[int]]:
    """A piece's text, a mark in place of each time, and the times (ms)."""
    times = []

    def take(m: re.Match) -> bytes:
        d, h, mi, s, ms, zone = m.groups()
        if (day := _day(d)) is None:
            return m[0]
        mark = MARKS[zone]
        times.append(day + int(h) * 3_600_000 + int(mi) * 60_000 + int(s) * 1000 + int(ms) - ZONES[mark][1])
        return mark

    return STAMP.sub(take, piece), times


def _stamp(t: int, mark: bytes) -> bytes:
    zone, ahead = ZONES[mark]
    s, ms = divmod(t + ahead, 1000)
    if (text := _seconds.get(s)) is None:
        text = _seconds[s] = (START + dt.timedelta(seconds=s)).strftime("%Y-%m-%dT%H:%M:%S").encode()
    return b"%s.%03d%s" % (text, ms, zone)


def _is_trip(text: bytes) -> bool:
    return text[2:5] == b"Rec"


def _keyed(pieces: list[bytes]) -> Iterator[tuple[int, bytes, tuple]]:
    """Each piece with what finds it again in the next answer: its trip, its stop, and its rank among those."""
    seen, trip = {}, b""
    for i, x in enumerate(pieces):
        if _is_trip(x):
            trip = m[1] if (m := TRIP.search(x)) else b"?"
            k = (trip, b"")
        else:
            k = (trip, x[27:x.find(b'"', 27)]) if i else (b"", b"")
        n = seen[k] = seen.get(k, 0) + 1
        yield i, x, (*k, n)


class Cutter:
    """Answers one after the other, as changes. ``out`` holds the streams, ``texts`` the texts met, by their first number."""

    def __init__(self) -> None:
        self.before: dict[tuple, tuple] = {}  # an answer's pieces: place, bytes, text, times
        self.clear()

    def clear(self) -> None:
        self.out = {s: array("b") for s in FLAGS} | {s: array("i") for s in COUNTS} | {s: array("q") for s in TIMES}
        self.texts: dict[bytes, int] = {}

    def add(self, answer: bytes) -> int | None:
        """The answer's number of pieces. None if it can't be cut: to be kept whole."""
        if APART.search(answer):
            return None
        pieces, out, texts = CUT.split(answer), self.out, self.texts
        if len(max(pieces, key=len)) > LARGEST:
            raise ValueError("the feed no longer has the form this file is made for")
        step, same, text, ids, age, age0, shift, gap = (out[s] for s in ("step", "same", "text", "texts", "age", "age0", "shift", "gap"))
        now, last, base, near = {}, -1, 0, 0  # base: the answer's own time, the first of its first piece
        for i, x, key in _keyed(pieces):
            old = self.before.get(key)
            if old is None:
                step.append(NEW)
            else:
                step.append(old[0] - last - 1)
                last = old[0]
                if old[1] == x:
                    same.append(1)
                    if i == 0 and old[3]:
                        base = near = old[3][0]
                    now[key] = (i, *old[1:])
                    continue
                same.append(0)
            t, times = _split(x)
            if i == 0 and times:
                base = near = times[0]
            if old is not None:
                text.append(old[2] != t)
            if old is None or old[2] != t:
                ids.append(texts.setdefault(t, len(texts)))
            now[key] = (i, x, t, times)
            trip = _is_trip(t)
            if old is not None and len(old[3]) == len(times) and i:
                for k, a in enumerate(times):
                    if trip and k == 0:
                        age.append(base - a)
                    else:
                        shift.append(a - old[3][k])
                continue
            for k, a in enumerate(times):
                if trip and k == 0:
                    age0.append(base - a)
                elif i == 0 and k == 0:
                    gap.append(a)
                else:
                    gap.append(a - near)
                    if not trip:
                        near = a
        self.before = now
        return len(pieces)


def _hour(packs: tuple[Path, ...], read: Callable) -> dict:
    """The last of ``packs`` as changes, from the last answer of the ones before it."""
    cut = Cutter()
    for pack in reversed(packs[:-1]):  # the last answer that can be cut
        last = None
        for _, body in read(pack):
            last = body if not APART.search(body) else last
        if last is not None:
            cut.add(last)
            break
    cut.clear()
    index, whole = {"names": [], "sha256": [], "pieces": []}, {}
    for name, body in read(packs[-1]):
        index["names"].append(name)
        index["sha256"].append(hashlib.sha256(body).hexdigest())
        n = cut.add(body)
        index["pieces"].append(n)
        if n is None:
            whole[name] = body
    return {"index": index, "whole": whole, "texts": list(cut.texts), "out": {s: np.array(a, a.typecode) for s, a in cut.out.items()}}


# Writing


def _planes(a: np.ndarray, kind: type) -> bytes:
    """Numbers as bytes, the first bytes of all, then the second: they compress better."""
    return np.ascontiguousarray(a.astype(kind)).view(np.uint8).reshape(-1, np.dtype(kind).itemsize).T.tobytes()


def _numbers(b: bytes, kind: type) -> np.ndarray:
    return np.frombuffer(b, np.uint8).reshape(np.dtype(kind).itemsize, -1).T.copy().view(kind).ravel()


def _streams(out: dict[str, np.ndarray]) -> Iterator[tuple[str, bytes]]:
    for s in COUNTS:
        yield s, _planes(out[s], np.int32)
    for s in FLAGS:
        yield s, np.packbits(out[s].astype(np.uint8)).tobytes()
    for s in TIMES:
        yield f"{s}.s", _planes(np.floor_divide(out[s], 1000), np.int32)
        yield f"{s}.ms", _planes(np.mod(out[s], 1000), np.uint16)


def write(packs: list[Path], out: Path, read: Callable, zstd: Callable, workers: int = 3) -> None:
    """A day's hourly packs into one file. ``read`` gives a pack's answers and ``zstd`` starts the command (``idf_transit.realtime``'s).
    Needs about 0.5 GB per worker, and as much for zstd. The packs aren't touched."""
    known: dict[bytes, int] = {}
    with out.open("wb") as f, zstd(*LEVEL, "-T1", "-cq", "--check", WINDOW, stdin=subprocess.PIPE, stdout=f) as p:
        with (tarfile.open(fileobj=p.stdin, mode="w|") as tar,
              ProcessPoolExecutor(workers, mp_context=multiprocessing.get_context("spawn")) as pool):

            def put(name: str, body: bytes) -> None:
                m = tarfile.TarInfo(name)
                m.size = len(body)
                tar.addfile(m, io.BytesIO(body))

            left, under_way = list(range(len(packs))), deque()
            while left or under_way:
                while left and len(under_way) <= workers:  # no more: a cut hour waits in memory for its turn
                    k = left.pop(0)
                    under_way.append((k, pool.submit(_hour, tuple(packs[:k + 1]), read)))
                k, got = under_way.popleft()
                h = got.result()
                number, new = np.empty(len(h["texts"]), np.int64), []
                for i, t in enumerate(h["texts"]):  # by a digest: the day's texts are 300 MB
                    d = hashlib.blake2b(t, digest_size=16).digest()
                    if (n := known.get(d)) is None:
                        n = known[d] = len(known)
                        new.append(t)
                    number[i] = n
                before, seen = len(known) - len(new), h["out"]["texts"]
                ids = number[seen] + 1 if len(seen) else np.empty(0, np.int64)
                if len(ids):  # 0 for a text met for the first time: it is the next of ``words``
                    fresh = np.unique(ids, return_index=True)
                    ids[fresh[1][fresh[0] > before]] = 0
                index = h["index"] | {"version": VERSION, "flags": {s: len(h["out"][s]) for s in FLAGS}, "words": len(new)}
                put(f"{k:02d}/index.json", json.dumps(index).encode())
                put(f"{k:02d}/words", b"\0".join(new))
                for name, body in _streams(h["out"] | {"texts": ids}):
                    put(f"{k:02d}/{name}", body)
                for name, body in h["whole"].items():
                    put(f"{k:02d}/whole/{name}", body)
        p.stdin.close()
        if p.wait():
            raise OSError(f"{out.name}: zstd failed")


# Reading


def _folders(tar: tarfile.TarFile) -> Iterator[dict[str, bytes]]:
    """The archive's folders, one at a time."""
    at, files = None, {}
    for m in tar:
        k, name = m.name.split("/", 1)
        if k != at and files:
            yield files
            files = {}
        at = k
        files[name] = tar.extractfile(m).read()
    if files:
        yield files


def read(path: Path, zstd: Callable) -> Iterator[tuple[str, bytes]]:
    """(HHMMSS.json, the answer as received) for each answer of the day, checked. An error where the file is damaged."""
    p = zstd("-dcq", WINDOW, f"{path}", stdout=subprocess.PIPE)
    done = False
    try:
        with tarfile.open(fileobj=p.stdout, mode="r|") as tar:
            words: list[bytes] = []
            before: list[tuple] = []  # the answer before: each piece's bytes, text and times
            for files in _folders(tar):
                index = json.loads(files["index.json"])
                if index["version"] != VERSION:
                    raise ValueError(f"{path.name}: version {index['version']}, this code reads {VERSION}")
                new = len(words)
                words += files["words"].split(b"\0") if index["words"] else []
                step, ids = (iter(_numbers(files[s], np.int32).tolist()) for s in COUNTS)
                same, text = (iter(np.unpackbits(np.frombuffer(files[s], np.uint8))[:index["flags"][s]].tolist()) for s in FLAGS)
                age, age0, shift, gap = (iter((_numbers(files[f"{s}.s"], np.int32).astype(np.int64) * 1000
                                               + _numbers(files[f"{s}.ms"], np.uint16)).tolist()) for s in TIMES)
                for name, digest, n in zip(index["names"], index["sha256"], index["pieces"], strict=True):
                    if n is None:
                        body = files[f"whole/{name}"]
                    else:
                        now, last, base, near = [], -1, 0, 0
                        for i in range(n):
                            s, old = next(step), None
                            if s != NEW:
                                last += s + 1
                                old = before[last]
                                if next(same):
                                    if i == 0 and old[2]:
                                        base = near = old[2][0]
                                    now.append(old)
                                    continue
                            if old is None or next(text):
                                if w := next(ids):
                                    t = words[w - 1]
                                else:
                                    t = words[new]
                                    new += 1
                            else:
                                t = old[1]
                            marks, trip = MARK.findall(t), _is_trip(t)
                            if old is not None and len(old[2]) == len(marks) and i:
                                times = [base - next(age) if trip and k == 0 else old[2][k] + next(shift) for k in range(len(marks))]
                            else:
                                times = []
                                for k in range(len(marks)):
                                    if trip and k == 0:
                                        a = base - next(age0)
                                    elif i == 0 and k == 0:
                                        a = base = near = next(gap)
                                    else:
                                        a = near + next(gap)
                                        if not trip:
                                            near = a
                                    times.append(a)
                            it = iter(times)
                            now.append((MARK.sub(lambda m, it=it: _stamp(next(it), m[0]), t), t, times))
                        before = now
                        body = b"".join(x[0] for x in now)
                    if hashlib.sha256(body).hexdigest() != digest:
                        raise OSError(f"{path.name}: {name} reads back different")
                    yield name, body
        while p.stdout.read(1 << 20):  # the end of the archive: zstd checks its sum
            pass
        done = True
    finally:
        p.stdout.close()
        if p.wait() and done:
            raise OSError(f"{path}: zstd failed")
