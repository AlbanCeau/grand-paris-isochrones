"""Pack a recorded day of PRIM's real-time feed: about a seventh of the size, nothing lost.

    uv run python scripts/pack_realtime.py 2026-12-22 [--keep]

Ticket #61. Each hour's answers go into one compressed archive (``idf_transit.realtime``). The archives are then read back
and every answer compared with its original (SHA-256, names, count, and the files the recorder's log lists). Only when the
whole day matches are the originals deleted (--keep: never). log.csv stays. A day still being recorded is refused.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import os
import shutil
import sys
import time
from itertools import groupby

from idf_transit import realtime

QUIET = 600  # s without a new answer before a day may be packed


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("day")
    p.add_argument("--keep", action="store_true", help="keep the originals")
    a = p.parse_args()
    if not shutil.which("zstd"):
        sys.exit("zstd not found: brew install zstd")
    folder = realtime.FOLDER / a.day
    files = sorted(folder.glob("*.json.gz"))
    if not files:
        sys.exit(f"{folder}: nothing to pack")
    if time.time() - max(f.stat().st_mtime for f in files) < QUIET:
        sys.exit(f"{a.day}: recorded less than {QUIET // 60} min ago, still running?")
    with (folder / "log.csv").open(newline="") as f:
        logged = {r["file"] for r in csv.DictReader(f) if r["file"]}
    already = {n + ".gz" for x in folder.glob("*.tar.zst") for n, _ in realtime.read(x)}
    if lost := logged - {f.name for f in files} - already:
        sys.exit(f"{a.day}: in the log but not on disk, nothing done: {sorted(lost)[:5]}")
    before = sum(f.stat().st_size for f in files)
    packs, sums = [], {}
    for _, group in groupby(files, lambda f: f.name[:2]):
        group = list(group)
        out = folder / f"{group[0].name[:6]}-{group[-1].name[:6]}.tar.zst"
        tmp = folder / f"{out.name}.tmp"
        realtime.pack(group, tmp)
        packs.append((tmp, out, group))
    for f in files:
        sums[f.name] = hashlib.sha256(next(realtime.read(f))[1]).digest()
    for tmp, out, group in packs:
        checked = tmp.rename(out)  # read under its final name, as an analysis will
        back = [(n + ".gz", hashlib.sha256(body).digest()) for n, body in realtime.read(checked)]
        if back != [(f.name, sums[f.name]) for f in group]:
            checked.unlink()
            sys.exit(f"{out.name}: differs from its originals, which are all kept")
        with out.open("rb") as f:
            os.fsync(f.fileno())
    after = sum(out.stat().st_size for _, out, _ in packs)
    print(f"{a.day}: {len(files)} answers in {len(packs)} packs, identical. {before / 1e6:.0f} MB to {after / 1e6:.0f} MB")
    if a.keep:
        return
    for f in files:
        f.unlink()
    print(f"{len(files)} originals deleted")


if __name__ == "__main__":
    main()
