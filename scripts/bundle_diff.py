"""Bundles compared array by array: the network build's check (ticket #45).

The Rust build numbers stops, patterns, vertices and edges as R5 does, so a bundle it writes must equal the one
written from R5's network, file for file. This reports, per array, whether it is equal, or how it differs.

    uv run python scripts/bundle_diff.py A B                    # two bundle folders
    uv run python scripts/bundle_diff.py A --hashes REF.json    # a folder against recorded hashes
    uv run python scripts/bundle_diff.py --record REF.json F... # record the hashes of bundle folders

The references of #45 (step 0) are tests/data/engine45/bundles.json, the bundles of the starting commit, kept on
disk in data/cache/reference/bundles/ (cloned, so their bytes are shared until one changes). Exit status 1 when
anything differs.

A day's stop times are stored packed (idf_transit.timecode). They are compared and recorded as the arrivals.npy and
departures.npy they stand for, so a packed bundle and a plain one (R5's references) compare file for file.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import sys
from pathlib import Path

import numpy as np


def files(folder: Path) -> dict[str, bytes]:
    """A bundle's files by path relative to the folder (arrays and settings.json), a packed day's stop times as the
    arrivals.npy and departures.npy they stand for. Read when asked for (``raw``)."""
    from idf_transit import timecode

    out = {str(p.relative_to(folder)): p for p in sorted(folder.rglob("*")) if p.is_file()
           and not (p.name.endswith(".npy.z") and p.name[:-6] in timecode.PACKED)}
    for t in sorted(folder.glob("transit-*")):
        if timecode.is_packed(t):
            out |= {str((t / k).relative_to(folder)): (t, k) for k in ("arrivals.npy", "departures.npy")}
    return dict(sorted(out.items()))


def raw(entry) -> bytes:
    """The bytes of one of ``files``' entries: the file's, or the plain array's of a packed day."""
    if isinstance(entry, Path):
        return entry.read_bytes()
    from idf_transit import timecode

    return timecode.plain_bytes(entry[0])[entry[1]]


def sha256(entry) -> str:
    return hashlib.sha256(raw(entry)).hexdigest()


def describe(a: np.ndarray, b: np.ndarray) -> str:
    """How two arrays differ: dtype, shape, or the elements (count, first index, values there)."""
    if a.dtype != b.dtype:
        return f"dtype {a.dtype} vs {b.dtype}"
    if a.shape != b.shape:
        return f"shape {a.shape} vs {b.shape}"
    d = np.flatnonzero((a != b).ravel())
    i = int(d[0])
    return f"{len(d)} of {a.size} elements differ, first at {i}: {a.ravel()[i]} vs {b.ravel()[i]}"


def compare(a: Path, b: Path) -> int:
    fa, fb = files(a), files(b)
    bad = 0
    for name in sorted(fa.keys() | fb.keys()):
        if name not in fa or name not in fb:
            print(f"{name}: only in {a if name in fa else b}")
            bad += 1
            continue
        ra, rb = raw(fa[name]), raw(fb[name])
        if ra == rb:
            continue
        bad += 1
        if name.endswith(".npy"):
            print(f"{name}: {describe(np.load(io.BytesIO(ra)), np.load(io.BytesIO(rb)))}")
        elif name.endswith(".json"):
            ja, jb = json.loads(ra), json.loads(rb)
            keys = sorted(k for k in ja.keys() | jb.keys() if ja.get(k) != jb.get(k))
            print(f"{name}: " + ", ".join(f"{k} {ja.get(k)!r} vs {jb.get(k)!r}" for k in keys))
        else:
            print(f"{name}: bytes differ")
    print(f"{len(fa.keys() | fb.keys()) - bad}/{len(fa.keys() | fb.keys())} files identical")
    return 1 if bad else 0


def against(folder: Path, ref: Path) -> int:
    recorded = json.loads(ref.read_text())["bundles"]
    entry = recorded.get(folder.name)
    if entry is None:
        print(f"{folder.name} is not in {ref} (it has {', '.join(recorded)})")
        return 1
    have = files(folder)
    bad = 0
    for name in sorted(have.keys() | entry.keys()):
        h = sha256(have[name]) if name in have else None
        if h != entry.get(name):
            print(f"{name}: " + ("missing" if h is None else "not recorded" if name not in entry else "differs"))
            bad += 1
    print(f"{len(entry) - bad}/{len(entry)} files identical to {ref.name}")
    return 1 if bad else 0


def record(ref: Path, folders: list[Path]) -> int:
    import subprocess

    commit = subprocess.run(["git", "describe", "--always", "--dirty"], capture_output=True, text=True).stdout.strip()
    out = {"commit": commit, "bundles": {f.name: {n: sha256(p) for n, p in files(f).items()} for f in folders}}
    ref.parent.mkdir(parents=True, exist_ok=True)
    ref.write_text(json.dumps(out, indent=1) + "\n")
    print(f"{len(folders)} bundles recorded in {ref} at {commit}")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("folders", nargs="*", type=Path)
    p.add_argument("--hashes", type=Path, help="compare one folder against these recorded hashes")
    p.add_argument("--record", type=Path, help="record the folders' hashes here")
    a = p.parse_args()
    if a.record:
        return record(a.record, a.folders)
    if a.hashes:
        return max((against(f, a.hashes) for f in a.folders), default=0)
    if len(a.folders) != 2:
        p.error("two folders, or --hashes, or --record")
    return compare(*a.folders)


if __name__ == "__main__":
    sys.exit(main())
