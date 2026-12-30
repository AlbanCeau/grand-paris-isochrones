"""Speed and memory of the CPU engine (ticket #46): a click's phases at four origins, and the peak memory of loading
a bundle.

    uv run python scripts/engine_speed.py [--scenario current] [--runs 7] [--record]

Per origin, at 08:00 on the bundle's day, one core (IDF_RAPTOR_THREADS=1), the median of ``--runs``:
- ``access``: the walk from the click (``Bundle._access``),
- ``search``: the transit search (``Transit.route``, laid out by stop as propagation reads it),
- ``search_tagged``: the same with line tags (``Transit.route_tagged``, the line colours),
- ``click``: the whole CPU click (``Query.travel_times``: walk, search and propagation, the live server's CPU path and
  the browser's), and ``propagation`` = click - access - search,
- ``click_cores``: the same click with the propagation on the machine's cores (at most 8), as the live map runs it.
With ``--rider`` (ticket #60), the timed mode too: ``timed_click`` the old timed pick (``Query.travel_times(timed=
True)``), ``rider_search`` the timed rider's walk, planner search and rides (``Query.rider``), ``rider_click`` the
same with its map (``Query.rider_minutes``), and the bytes the rider holds per click (``rider_mb``: its planner's and
rider's times per stop and minute, against the show up and go search's ``search_mb``) and the planner's (built at the
first timed click, ``planner_mb``, ``planner_s``).

The bundle's load runs in a child process under ``/usr/bin/time -l`` (macOS): its peak memory footprint.
``--record`` writes results/engine46/speed-<scenario>.json. The minutes are not checked here: that is
scripts/engine_regression.py's job.
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import statistics
import subprocess
import sys
import time

os.environ["IDF_RAPTOR_THREADS"] = "1"
os.environ["IDF_DEVICE"] = "cpu"

CORES = min(os.cpu_count() or 1, 8)  # raptor::n_threads, which IDF_RAPTOR_THREADS=1 sets to 1 here
ORIGINS = {"Châtelet": (48.8586, 2.3470), "Massy": (48.7247, 2.2596), "Cergy": (49.0364, 2.0761),
           "Provins": (48.5589, 3.2994)}


def _ms(f, runs: int) -> float:
    xs = []
    for _ in range(runs):
        t = time.perf_counter()
        f()
        xs.append((time.perf_counter() - t) * 1e3)
    return round(statistics.median(xs), 1)


def load_peak_mb(scenario: str) -> float:
    """Peak memory footprint (MB) of a process that loads the scenario's bundle and nothing else."""
    code = f"from idf_transit import bundle; bundle.load({scenario!r})"
    r = subprocess.run(["/usr/bin/time", "-l", sys.executable, "-c", code], capture_output=True, text=True, check=True)
    m = re.search(r"(\d+)\s+peak memory footprint", r.stderr)
    return round(int(m.group(1)) / 2**20, 1)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--scenario", default="current")
    p.add_argument("--runs", type=int, default=7)
    p.add_argument("--record", action="store_true")
    p.add_argument("--rider", action="store_true", help="the timed mode too (ticket #60)")
    a = p.parse_args()
    from idf_transit import bundle, results

    t = time.perf_counter()
    b = bundle.load(a.scenario)
    load_s = round(time.perf_counter() - t, 1)
    dep = dt.datetime.combine(b.day, dt.time(8, 0))
    tr = b.transit(b.day)
    req = b._request(dep)
    tags = b.pattern_tags()
    rows = []
    for name, (lat, lon) in ORIGINS.items():
        stops, secs, _ = b._access(lat, lon)
        row = {"origin": name,
               "access": _ms(lambda: b._access(lat, lon), a.runs),
               "search": _ms(lambda: tr.route(stops, secs, stop_major=True, **req), a.runs),
               "search_tagged": _ms(lambda: tr.route_tagged(stops, secs, tags, **req), a.runs),
               "click": _ms(lambda: b.query.travel_times(tr, lat, lon, from_time=req["from_time"]), a.runs)}
        row["propagation"] = round(row["click"] - row["access"] - row["search"], 1)
        row["click_cores"] = _ms(lambda: b.query.travel_times(tr, lat, lon, from_time=req["from_time"], threads=CORES),
                                 a.runs)
        if a.rider:
            if "planner" not in locals():
                t0 = time.perf_counter()
                planner = b.planner()
                planner_s = round(time.perf_counter() - t0, 2)
            ft = req["from_time"]
            row["timed_click"] = _ms(lambda: b.query.travel_times(tr, lat, lon, from_time=ft, timed=True), a.runs)
            row["rider_search"] = _ms(lambda: b.query.rider(tr, planner, lat, lon, from_time=ft), a.runs)
            row["rider_click"] = _ms(lambda: b.query.rider_minutes(tr, planner, b.query.rider(tr, planner, lat, lon,
                                                                                              from_time=ft)), a.runs)
            row["rider_mb"] = round(b.query.rider(tr, planner, lat, lon, from_time=ft).nbytes / 1e6, 1)
            row["search_mb"] = round(4 * tr.n_stops * b.s["window_min"] / 1e6, 1)
        rows.append(row)
        print("  ".join(f"{k} {v}" for k, v in row.items()), flush=True)
    if a.rider:
        print(f"planner: {planner.nbytes / 1e6:.1f} MB, built in {planner_s} s")
    peak = load_peak_mb(a.scenario)
    print(f"bundle load: {load_s} s here, peak footprint {peak} MB in a process of its own")
    if a.record:
        headline = {"load_peak_mb": peak,
                    **{f"{r['origin']}_{k}_ms": r[k] for r in rows for k in ("search", "click", "click_cores")}}
        if a.rider:
            headline |= {"planner_mb": round(planner.nbytes / 1e6, 1), "planner_s": planner_s,
                         **{f"{r['origin']}_{k}": r[k] for r in rows for k in ("timed_click", "rider_click", "rider_mb")}}
        name = f"engine46/speed-{a.scenario}" + ("-rider" if a.rider else "")
        path = results.record(name, headline, {"clicks": rows}, runs=a.runs,
                              departure="08:00", threads=1, cores=CORES)
        print(f"-> {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
