"""Move the all-pairs matrices to networks built again, when the change can't reach their departures.

A matrix is filed under its network's name, so any new build asks for a new one. A change outside the hours a matrix
covers (the T12's evening, NOTES.md, 2026-12-26) leaves its minutes as they are. For each network, two checks between
the build the matrix was computed on and the new one:

- everything a trip of the matrix can use is the same: the streets, the cells' tables, the changes, and every train or bus
  running from the first departure (8:00) to the last arrival (11:00), wherever they are in the files;
- a sample of the matrix's rows and reach curves, computed again on the new build, is the stored one byte for byte:
  origins drawn at random, and those nearest to the stops whose trains did change.

With ``--move``, a matrix that passes both is moved to the new network's folder. One that doesn't is left alone: it has to
be computed (``idf-transit --scenario NAME allpairs``).

A build deletes its network's earlier folder in data/cache/bundles: clone them first (``cp -Rc``) and give the clones with
``--before``. Without the earlier folder the first check is left out, said so, and the sample is three times larger.

    uv run python scripts/carry_matrices.py --before CLONES [--move] [--rows 1000] [SCENARIO...]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np

SCENARIOS = ["gpe2027", "gpe2029", "gpe2031", "current"]
SAME = ("streets", "pathways", "grid")  # the folders of a bundle the minutes come from, with the day's timetable


def source(scenario: str, want: dict, before: Path) -> tuple[Path, Path | None]:
    """The matrix of the earlier build of ``scenario``, with the same request as ``want``, and that build's folder. Without
    the folder: the one matrix of that request no other network known claims (the rows then have to agree)."""
    from idf_transit import allpairs, bundle

    named, left = [], []
    known = {f.name.rsplit("-", 2)[1] for d in (before, bundle.BUNDLES) for f in d.glob("*-v*")}
    for f in sorted(allpairs.DIR.glob("*/settings.json")):
        s = json.loads(f.read_text())
        if s["network"] == want["network"] or s | {"network": want["network"]} != want:
            continue
        old = before / f"{scenario}-{s['network'][:16]}-v{bundle.VERSION}"
        if (old / "settings.json").exists():
            named.append((f.parent, old))
        elif s["network"][:16] not in known:
            left.append((f.parent, None))
    found = named or left
    if len(found) != 1:
        raise SystemExit(f"{scenario}: {len(found)} earlier matrices of the same request, one expected")
    return found[0]


def trains(day: Path, first: int, last: int) -> tuple[Counter, dict]:
    """The day's trips running between ``first`` and ``last`` (seconds), counted by their stops and times, and every
    trip's stops by the same key (the others too, to name the stops of what changed)."""
    a = {k: np.load(day / f"{k}.npy", mmap_mode="r") for k in ("pattern_offsets", "pattern_stops", "n_trips", "time_offsets",
                                                               "pickup", "dropoff", "running")}
    from idf_transit import timecode

    times = timecode.load(day)
    dep, arr = times["departures"], times["arrivals"]
    inside, every = Counter(), {}
    for p, (n, at) in enumerate(zip(a["n_trips"], a["time_offsets"])):
        s = slice(int(a["pattern_offsets"][p]), int(a["pattern_offsets"][p + 1]))
        stops = np.asarray(a["pattern_stops"][s])
        what = (stops.tobytes(), a["pickup"][s].tobytes(), a["dropoff"][s].tobytes(), bool(a["running"][p]))
        d, r = (x[at:at + n * len(stops)].reshape(n, len(stops)) for x in (dep, arr))
        for i, on in enumerate((d.max(1) >= first) & (r.min(1) <= last)):
            key = hash((what, d[i].tobytes(), r[i].tobytes()))
            every[key] = stops
            inside[key] += bool(on)
    return +inside, every


def same_files(a: Path, b: Path) -> list[str]:
    """The files under ``a`` and ``b`` that differ, or are in one only."""
    names = {str(f.relative_to(d)) for d in (a, b) for f in d.rglob("*") if f.is_file()}
    return sorted(n for n in names if not ((a / n).exists() and (b / n).exists() and (a / n).read_bytes() == (b / n).read_bytes()))


def check(scenario: str, n_rows: int, move: bool, before: Path, spots: list) -> bool:
    """``spots``: the coordinates of the stops whose trains changed, added to, for the networks compared after."""
    import datetime as dt

    import idf_raptor

    from idf_transit import allpairs, bundle, on_foot
    from idf_transit.census import load_grid

    t = time.perf_counter()
    want = allpairs.settings(scenario=scenario, delays=False)
    dst = allpairs.path_for(want)
    if (dst / "matrix.u8z").exists():
        print(f"{scenario}: already has its matrix ({dst.name})")
        return True
    src, old = source(scenario, want, before)
    new = bundle.path_for(scenario)
    leave = dt.datetime.fromisoformat(want["departure"])
    first = leave.hour * 3600 + leave.minute * 60
    last = first + (want["window_min"] + want["max_minutes"]) * 60
    day = f"transit-{leave:%Y%m%d}"

    b = bundle.load(scenario)

    # 1. what a trip of the matrix can use
    same = True
    if old is None:
        n_rows *= 3
        print(f"{scenario}: {src.name} -> {new.name}: the earlier build is gone, only its rows are compared")
    else:
        differ = [f"{d}/{n}" for d in SAME for n in same_files(old / d, new / d)]
        differ += [f"{day}/{n}" for n in same_files(old / day, new / day) if "transfer" in n]
        (was, all_was), (now, all_now) = trains(old / day, first, last), trains(new / day, first, last)
        changed = set(all_was) ^ set(all_now)
        same = not differ and was == now
        print(f"{scenario}: {src.name}, {old.name} -> {new.name}: {sum(now.values()):,} trips from {first // 3600}:00 to "
              f"{last // 3600}:00, {'all the same' if was == now else 'NOT the same'}, {len(changed)} different at other hours"
              + (f", files that differ: {differ}" if differ else ", streets, cells and changes the same"))
        if move and not same:
            print(f"{scenario}: left where it is, to compute again")
            return False
        at = np.unique(np.concatenate([all_was.get(k, all_now.get(k)) for k in changed])) if changed else np.zeros(0, int)
        at = b.stop_vertex[at[at < len(b.stop_vertex)]]  # the earlier build can have more stops
        spots.extend((b.vertex_fixed[0][v] / 1e7, b.vertex_fixed[1][v] / 1e7) for v in at if v >= 0)

    # 2. rows and curves computed again
    cells, grid = allpairs.cells(), load_grid()
    rng = np.random.default_rng(5)
    rows = set(rng.choice(len(cells), n_rows, replace=False).tolist())
    if spots:
        lat, lon = (np.asarray(x)[cells] for x in b.centres())
        far = np.min([((lat - y) * 111.2) ** 2 + ((lon - x) * 73.2) ** 2 for y, x in set(spots)], axis=0)
        rows |= set(np.argsort(far)[:n_rows // 2].tolist())
    rows, M = np.array(sorted(rows)), want["max_minutes"]
    weights = np.ascontiguousarray(np.stack([grid[k].to_numpy(float) for k in ("pop", "jobs")])[:, cells])
    curves = lambda m: idf_raptor.reach_curves_u8(m, weights, M, 4)
    got = on_foot.rows(b, leave, cells[rows], cells, M)
    packed = allpairs.PackedRows(src / "matrix.u8z", len(cells))
    bad = int((got != packed[rows]).any(1).sum())
    stored = np.memmap(src / "reach.f32", np.float32, "r", shape=(len(cells), 2, M))
    bad_curves, n_curves = int((curves(got) != stored[rows]).any((1, 2)).sum()), len(rows)
    sets = [("neighbours", allpairs.empty_neighbours()), ("petite_couronne", allpairs.petite_couronne_rest())]
    if (src / "reach_rail_cells.npy").exists():  # the cells these curves are of: today's may differ (`allpairs` then computes them again)
        sets.append(("rail", np.load(src / "reach_rail_cells.npy")))
    for name, extra in sets:
        k = np.sort(rng.choice(len(extra), min(n_rows // 5, len(extra)), replace=False))
        stored = np.memmap(src / f"reach_{name}.f32", np.float32, "r", shape=(len(extra), 2, M))
        bad_curves += int((curves(on_foot.rows(b, leave, extra[k], cells, M)) != stored[k]).any((1, 2)).sum())
        n_curves += len(k)
    b.release_matrix_gpu()
    done = all(np.load(f).all() for f in src.glob("*done*.npy"))
    ok = same and done and not bad and not bad_curves
    print(f"{scenario}: {len(rows) - bad}/{len(rows)} rows and {n_curves - bad_curves}/{n_curves} reach curves identical"
          f"{'' if done else ', the matrix is NOT complete'} ({time.perf_counter() - t:.0f} s)", flush=True)
    if not ok:
        print(f"{scenario}: left where it is, to compute again")
    elif move:
        if dst.exists():
            raise SystemExit(f"{dst} exists without a complete matrix: look at it first")
        os.rename(src, dst)
        (dst / "settings.json").write_text(json.dumps(want, indent=1))
        print(f"{scenario}: moved to {dst.name}")
    return ok


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("scenarios", nargs="*", default=SCENARIOS + [f"{s}-stepfree" for s in SCENARIOS])
    p.add_argument("--before", type=Path, help="the folder of the earlier builds' clones (default: data/cache/bundles)")
    p.add_argument("--rows", type=int, default=1000, help="origins drawn at random")
    p.add_argument("--move", action="store_true", help="move those that pass")
    a = p.parse_args()
    from idf_transit import bundle

    spots: list = []
    return 0 if all([check(s, a.rows, a.move, a.before or bundle.BUNDLES, spots) for s in a.scenarios]) else 1


if __name__ == "__main__":
    sys.exit(main())
