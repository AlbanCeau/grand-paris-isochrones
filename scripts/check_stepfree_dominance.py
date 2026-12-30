"""A step-free network can never be faster than the same network for everyone:
count the cells where it is (ticket #7). No JVM: the two bundles.

    uv run python scripts/check_stepfree_dominance.py [--base current] [--minute]

From fixed origins (Nation, Créteil, Saint-Denis), 08:00 on the representative
day, median over the window (``--minute``: the single minute 08:00): cells
faster step-free, the residents in them, the largest gain. Also the feed's
step-free stops per metro line (lines 4 and 12: none).
Writes outputs/validation/stepfree_dominance_<base>.json; exit 1 on any violation.

Baseline (2026-12-07, step-free streets = OSM without steps): Nation 1,135
cells / 145k residents (max 24 min), Créteil 779 / 139k (25), Saint-Denis
584 / 87k (31).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import zipfile

import numpy as np
import pandas as pd

from idf_transit import bundle, settings
from idf_transit.census import load_grid
from idf_transit.config import OUTPUTS, SOURCES

ORIGINS = {"Nation": (48.8483, 2.3958), "Créteil": (48.79, 2.455), "Saint-Denis": (48.936, 2.358)}


def metro_step_free_stops() -> dict[str, int]:
    """Stops flagged step-free (wheelchair_boarding 1) per metro line, of the stops it serves."""
    z = zipfile.ZipFile(SOURCES["gtfs"].path)
    rd = lambda n, **k: pd.read_csv(z.open(n), dtype=str, keep_default_na=False, **k)
    routes = rd("routes.txt")
    routes = routes[routes.route_type == "1"]
    trips = rd("trips.txt", usecols=["route_id", "trip_id"]).merge(routes[["route_id", "route_short_name"]])
    tid = set(trips.trip_id)
    served = pd.concat(c[c.trip_id.isin(tid)] for c in rd("stop_times.txt", usecols=["trip_id", "stop_id"],
                                                         chunksize=3_000_000))
    served = served.merge(trips[["trip_id", "route_short_name"]]).drop_duplicates(["stop_id", "route_short_name"])
    wb = rd("stops.txt").set_index("stop_id").wheelchair_boarding
    served["ok"] = served.stop_id.map(wb) == "1"
    g = served.groupby("route_short_name").ok
    return {line: f"{int(g.sum()[line])}/{int(g.size()[line])}" for line in sorted(g.size().index, key=lambda x: (len(x), x))}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="current", help="the network for everyone (its step-free version: <base>-stepfree)")
    ap.add_argument("--minute", action="store_true", help="the single minute 08:00 instead of the window's median")
    a = ap.parse_args()
    settings.activate("current")
    ev, sf = bundle.load(a.base), bundle.load(f"{a.base}-stepfree")
    if a.minute:
        for b in (ev, sf):
            b.s = dict(b.s, window_min=1)
    pop = load_grid()["pop"].to_numpy(float)
    when = dt.datetime.combine(ev.day, dt.time(8, 0))
    out = {"base": a.base, "departure": when.isoformat(), "window_min": ev.s["window_min"], "origins": {}}
    bad = 0
    for name, (la, lo) in ORIGINS.items():
        e, s = ev.travel_times(la, lo, when), sf.travel_times(la, lo, when)
        faster = (s < e) | (np.isnan(e) & ~np.isnan(s))
        both = faster & ~np.isnan(e)
        r = {"cells": int(faster.sum()), "residents": round(float(pop[faster].sum())),
             "reached_only_step_free": int((faster & np.isnan(e)).sum()),
             "max_gain_min": float(np.max((e - s)[both])) if both.any() else 0.0}
        out["origins"][name] = r
        bad += r["cells"]
        print(f"{name}: {r['cells']} cells faster step-free ({r['reached_only_step_free']} reached only step-free), "
              f"{r['residents']:,} residents, max {r['max_gain_min']:.0f} min")
    out["metro_step_free_stops"] = metro_step_free_stops()
    print("metro stops flagged step-free, per line:", out["metro_step_free_stops"])
    from idf_transit import results

    results.record(f"stepfree/dominance-{a.base}" + ("-minute" if a.minute else ""),
                   {"cells_faster": bad, **{f"{k}_cells": v["cells"] for k, v in out["origins"].items()}},
                   tables={"origins": [{"origin": k, **v} for k, v in out["origins"].items()],
                           "metro_step_free_stops": [{"line": k, "step_free/served": v}
                                                     for k, v in out["metro_step_free_stops"].items()]})
    path = OUTPUTS / "validation" / f"stepfree_dominance_{a.base}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=1, ensure_ascii=False))
    print("OK: step-free never faster" if bad == 0 else f"FAILED: {bad} cells faster step-free", "→", path)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
