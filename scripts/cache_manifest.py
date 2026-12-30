"""List the cached artefacts (name and size), or check that none appeared or vanished.

    uv run python scripts/cache_manifest.py > outputs/validation/cache_manifest.txt
    uv run python scripts/cache_manifest.py --check outputs/validation/cache_manifest.txt

Covers data/cache/{allpairs,bundles,egress,stations,gtfs_feeds} and r5py's networks
(~/.cache/r5py/*.transport_network). A refactor must leave the names alone: a new
name means a key moved and something would be recomputed.
"""

from __future__ import annotations

import argparse
import sys

from idf_transit.config import CACHE
from idf_transit.network import R5PY_CACHE

FOLDERS = ("allpairs", "bundles", "egress", "stations", "gtfs_feeds")


def manifest() -> list[tuple[str, int]]:
    rows = []
    for name in FOLDERS:
        for p in sorted((CACHE / name).rglob("*")):
            if p.is_file():
                rows.append((str(p.relative_to(CACHE)), p.stat().st_size))
    for p in sorted(R5PY_CACHE.glob("*.transport_network")):
        rows.append((f"~/.cache/r5py/{p.name}", p.stat().st_size))
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", metavar="FILE", help="compare with a saved manifest (names only)")
    a = ap.parse_args()
    rows = manifest()
    if not a.check:
        for name, size in rows:
            print(f"{name}\t{size}")
        return 0
    saved = {line.split("\t")[0] for line in open(a.check) if line.strip()}
    now = {name for name, _ in rows}
    new, gone = sorted(now - saved), sorted(saved - now)
    for n in new:
        print(f"new:  {n}")
    for n in gone:
        print(f"gone: {n}")
    print("OK: same names" if not (new or gone) else f"CHANGED: {len(new)} new, {len(gone)} gone")
    return 1 if new or gone else 0


if __name__ == "__main__":
    sys.exit(main())
