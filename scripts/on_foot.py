"""The walk all the way without its 30-minute limit (ticket #88): the step checked and timed on a network's own rows.

    uv run python scripts/on_foot.py check [--scenario current] [--hour 08:00] [--origins 1500] [--record [--timed NOTE]]
        Rows of cells drawn at random, by the search. The step (on_foot.all_the_way) against a walk searched to 120 minutes
        from each origin to every cell: the same bytes, nothing slower. What it changes, and what it costs.
    uv run python scripts/on_foot.py clicks [--scenario current] [--hour 08:00] [--origins 100] [--record [--timed NOTE]]
        The same for the map's clicks (on_foot.click, all the grid's cells), one core.
    uv run python scripts/on_foot.py web [--scenario current] [--site outputs/web] [--record [--timed NOTE]]
        The browser's engine under Node (on_foot_web.mjs): the street files a click reads before its map is drawn, and after for
        these walks, with no street in memory.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np

SEED = 88


def check(a) -> dict:
    from idf_transit import allpairs, bundle, matrix_pass, on_foot

    b = bundle.load(a.scenario)
    h, m = map(int, a.hour.split(":"))
    departure = dt.datetime.combine(b.day, dt.time(h, m)) + dt.timedelta(days=h < 5)
    cells, every = allpairs.cells(), allpairs.routed_cells()
    origins = np.sort(np.random.default_rng(SEED).choice(every, a.origins, replace=False))
    before = matrix_pass.search(b, departure, origins, cells, b.s["max_trip_min"])

    def step(x):
        k = slice(x, x + 64)
        return on_foot.all_the_way(b, before[k].copy(), origins[k], cells)

    t = time.perf_counter()
    on_foot._places(b, cells)
    made = time.perf_counter() - t
    with ThreadPoolExecutor(a.threads) as pool:
        list(pool.map(step, range(0, 64 * a.threads, 64)))  # the threads' arrays
    t = time.perf_counter()
    with ThreadPoolExecutor(a.threads) as pool:
        after = np.concatenate(list(pool.map(step, range(0, len(origins), 64))))
    took = time.perf_counter() - t
    t = time.perf_counter()
    want = on_foot.searched(b, before, origins, cells, a.threads)
    long = time.perf_counter() - t
    changed = after != before
    sooner = changed & (before != 255)
    gain = (before[sooner] - after[sooner]).astype(int)
    head = {"scenario": a.scenario, "departure": f"{departure:%Y-%m-%d %H:%M}", "origins": len(origins), "cells": len(cells),
            "differ_from_the_long_way": int((after != want).sum()), "slower": int((after > before).sum()),
            "pairs_changed_pct": 100 * changed.mean(), "newly_reached_pct": 100 * (changed & (before == 255)).mean(),
            "walks_changed_min": [int(after[changed].min()), int(after[changed].max())] if changed.any() else [],
            "minutes_sooner": {"pairs_pct": 100 * sooner.mean(), "median": float(np.median(gain)), "mean": float(gain.mean()),
                               "90%": float(np.percentile(gain, 90)), "most": int(gain.max())} if len(gain) else {},
            "newly_reached_median_min": float(np.median(after[changed & (before == 255)])),
            "origins_with_a_change_pct": 100 * changed.any(1).mean(),
            "ms_an_origin_one_core": 1000 * took * a.threads / len(origins), "threads": a.threads,
            "s_to_prepare": made, "s_a_matrix": took * len(every) / len(origins), "long_way_s_a_matrix": long * len(every) / len(origins)}
    print(json.dumps(head, indent=1))
    return head


def clicks(a) -> dict:
    from idf_transit import allpairs, bundle, on_foot

    b = bundle.load(a.scenario)
    b._gpu = False
    when, every = bundle.departure(b.day, a.hour), np.arange(b.s["n_points"])
    origins = np.random.default_rng(SEED).choice(allpairs.routed_cells(), a.origins, replace=False)
    lat, lon = b.centres()
    longer = b.query_with(b.s["max_trip_min"])
    on_foot._places(b, on_foot._every_cell(b))
    differ = slower = 0
    ms, search_ms, changed, new, walks = [], [], [], [], []
    for o in origins:
        t = time.perf_counter()
        tt = b.travel_times(lat[o], lon[o], when)
        search_ms.append(1000 * (time.perf_counter() - t))
        before = np.where(np.isnan(tt), 255, tt).astype(np.uint8)
        t = time.perf_counter()
        after = on_foot.click(b, lat[o], lon[o], before.copy())
        ms.append(1000 * (time.perf_counter() - t))
        _, to, walk, _ = longer.walks_to(lat[[o]], lon[[o]], every, 1)
        want = before.copy()
        near = walk < b.s["max_trip_min"]
        want[to[near]] = np.minimum(want[to[near]], walk[near])
        differ, slower = differ + int((after != want).sum()), slower + int((after > before).sum())
        moved = after != before
        changed.append(int(moved.sum()))
        new.append(int((moved & (before == 255)).sum()))
        walks += [int(after[moved].min()), int(after[moved].max())] if moved.any() else []
    of = lambda v, q: float(np.percentile(v, q))  # noqa: E731
    head = {"scenario": a.scenario, "departure": f"{when:%Y-%m-%d %H:%M}", "clicks": len(origins), "cells": len(every),
            "differ_from_the_long_way": differ, "slower": slower, "walks_changed_min": [min(walks), max(walks)] if walks else [],
            "cells_changed": {"median": of(changed, 50), "90%": of(changed, 90), "most": max(changed)},
            "newly_reached": {"median": of(new, 50), "90%": of(new, 90), "most": max(new)},
            "clicks_with_a_change_pct": 100 * float(np.mean(np.array(changed) > 0)),
            "step_ms_one_core": {"median": of(ms, 50), "90%": of(ms, 90), "most": max(ms)},
            "click_ms_before_it_one_core": {"median": of(search_ms, 50), "90%": of(search_ms, 90)}}
    print(json.dumps(head, indent=1))
    return head


PLACES = {"Châtelet": (48.8586, 2.3470), "Massy": (48.7247, 2.2596), "Provins": (48.5589, 3.2994)}


def web(a) -> dict:
    import subprocess
    import tempfile
    from pathlib import Path

    asked = [{"name": n, "lat": la, "lon": lo, "hour": h} for h in ("08:00", "01:00") for n, (la, lo) in PLACES.items()]
    with tempfile.NamedTemporaryFile("w", suffix=".json") as f:
        json.dump(asked, f)
        f.flush()
        out = subprocess.run(["node", Path(__file__).with_name("on_foot_web.mjs"), a.site, a.scenario, f.name], check=True,
                             capture_output=True, text=True).stdout
    head = {"scenario": a.scenario, "clicks": [json.loads(x) for x in out.splitlines()]}
    for c in head["clicks"]:
        print(json.dumps(c, ensure_ascii=False))
    return head


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=("check", "clicks", "web"))
    ap.add_argument("--scenario", default="current")
    ap.add_argument("--hour", default="08:00")
    ap.add_argument("--origins", type=int, default=0, help="default: 1500, clicks 100")
    ap.add_argument("--site", default="outputs/web")
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--record", action="store_true")
    ap.add_argument("--timed", default="", help="with --record: what else ran on the machine")
    a = ap.parse_args()
    a.origins = a.origins or (1500 if a.what == "check" else 100)
    head = globals()[a.what](a)
    if a.record:
        from idf_transit import results

        results.record(f"on_foot/{a.what}-{a.scenario}" + (f"-{a.hour.replace(':', '')}" if a.what != "web" else ""), head | ({"timed": a.timed} if a.timed else {}),
                       scenario=a.scenario)
    return int(bool(head.get("differ_from_the_long_way") or head.get("slower")))


if __name__ == "__main__":
    sys.exit(main())
