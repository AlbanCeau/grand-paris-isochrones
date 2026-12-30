"""Pack the stop times of the bundles already on disk (idf_transit.timecode), without rebuilding them.

A bundle written before the packing holds a day's stop times as arrivals.npy and departures.npy (30 MB a day). This
rewrites each transit-<date>/ of the bundles given (default: all of data/cache/bundles) with arrival_codes.npy.z and
dwell.npy.z in their place (0.7 MB a day). Per day it checks, before removing anything, that the packed files give
back the two arrays byte for byte. The bundle's other files are not touched, nor its name: the matrices computed on
it stay valid. A day already packed is left alone.

    uv run python scripts/pack_timetables.py                 # every bundle of data/cache/bundles
    uv run python scripts/pack_timetables.py FOLDER...       # these bundle folders
    uv run python scripts/pack_timetables.py --check         # change nothing, say what would be packed
    uv run python scripts/pack_timetables.py --unpack        # the other way: arrivals.npy and departures.npy, for other tools

Stop the live server first (it maps the files being replaced) and start it again on code that reads the packed
form. R5's reference bundles (data/cache/reference/) are left plain: they are R5's output as it was recorded.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np


def pack_day(day: Path, check: bool) -> tuple[int, int]:
    """Pack one transit-<date>/ folder. Returns its stop times' bytes before and after (0, 0 if already packed)."""
    from idf_transit import timecode

    plain = [day / f"{k}.npy" for k in timecode.PLAIN]
    if timecode.is_packed(day):
        if any(p.exists() for p in plain):
            raise SystemExit(f"{day}: both packed and plain stop times, from an interrupted run: remove the .npy.z files")
        return 0, 0
    before = sum(p.stat().st_size for p in plain)
    if check:
        return before, 0
    arrays = {p.stem: np.load(p) for p in day.glob("*.npy")}
    coded = timecode.encode(arrays)
    packed = {k: timecode.pack(v) for k, v in coded.items()}
    back = timecode.decode(arrays, *(timecode.unpack(packed[k]) for k in timecode.PACKED))
    for k, p in zip(timecode.PLAIN, plain):
        if back[k].dtype != arrays[k].dtype or not np.array_equal(back[k], arrays[k]):
            raise SystemExit(f"{day}: {k} does not survive the packing, nothing changed")
    for k, raw in packed.items():
        tmp = day / f"{k}.npy.z.part"
        tmp.write_bytes(raw)
        tmp.rename(day / f"{k}.npy.z")
    want = {p.name: p.read_bytes() for p in plain}
    if timecode.plain_bytes(day) != want:  # read back from the disk, against the files about to go
        for k in timecode.PACKED:
            (day / f"{k}.npy.z").unlink()
        raise SystemExit(f"{day}: the packed files do not read back as the plain ones, nothing changed")
    for p in plain:
        p.unlink()
    return before, sum(len(raw) for raw in packed.values())


def unpack_day(day: Path) -> tuple[int, int]:
    """The other way: the plain files written, then the packed ones go. Returns the bytes before and after (0, 0 if plain)."""
    from idf_transit import timecode

    if not timecode.is_packed(day):
        return 0, 0
    packed = [day / f"{k}.npy.z" for k in timecode.PACKED]
    before, plain = sum(p.stat().st_size for p in packed), timecode.plain_bytes(day)
    for name, raw in plain.items():
        tmp = day / f"{name}.part"
        tmp.write_bytes(raw)
        tmp.rename(day / name)
    for p in packed:
        p.unlink()
    return before, sum(map(len, plain.values()))


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("folders", nargs="*", type=Path)
    p.add_argument("--check", action="store_true", help="change nothing, say what would be packed")
    p.add_argument("--unpack", action="store_true", help="write them as they are instead")
    a = p.parse_args()
    from idf_transit import bundle

    folders = a.folders or sorted(f for f in bundle.BUNDLES.iterdir() if (f / "settings.json").exists())
    total = [0, 0]
    for f in folders:
        for day in sorted(f.glob("transit-*")):
            before, after = unpack_day(day) if a.unpack else pack_day(day, a.check)
            total[0] += before
            total[1] += after
            state = f"already {'plain' if a.unpack else 'packed'}" if not before else f"{before / 1e6:.1f} MB to pack" if a.check else \
                f"{before / 1e6:.1f} MB -> {after / 1e6:.2f} MB"
            print(f"{f.name}/{day.name}: {state}")
    print(f"{len(folders)} bundles: {total[0] / 1e6:.0f} MB of stop times" + ("" if a.check else f" -> {total[1] / 1e6:.1f} MB"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
