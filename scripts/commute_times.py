"""Door-to-door transit times between named places, on several networks (no JVM:
query bundles). For quick checks of single commutes, e.g. Créteil -> Issy.

    uv run python scripts/commute_times.py                       # the built-in examples
    uv run python scripts/commute_times.py --from 48.7905,2.4553 --to 48.8236,2.2633 --time 08:00

Times: median over the 60-min departure window from --time, on each network's
representative day, to the 200 m cell of the destination.
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys

import numpy as np

from idf_transit import bundle
from idf_transit.isochrones import grid_destinations

EXAMPLES = {  # from, to
    "Créteil centre -> Issy (Issy RER)": ((48.7905, 2.4553), (48.8236, 2.2633)),
    "Créteil centre -> 8th (Saint-Lazare)": ((48.7905, 2.4553), (48.8756, 2.3253)),
    "Créteil centre -> 8th (Madeleine)": ((48.7905, 2.4553), (48.8700, 2.3245)),
}


def latlon(s: str) -> tuple[float, float]:
    la, lo = s.split(",")
    return float(la), float(lo)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="origin", type=latlon)
    ap.add_argument("--to", dest="dest", type=latlon)
    ap.add_argument("--time", default="08:00")
    ap.add_argument("--scenarios", default="current,gpe2031")
    a = ap.parse_args()
    trips = {"trip": (a.origin, a.dest)} if a.origin and a.dest else EXAMPLES
    pts = grid_destinations()
    la, lo = pts.geometry.y.to_numpy(), pts.geometry.x.to_numpy()
    cell = lambda p: int(np.argmin((la - p[0]) ** 2 + ((lo - p[1]) * np.cos(np.radians(p[0]))) ** 2))  # noqa: E731
    names = a.scenarios.split(",")
    rows = {k: {} for k in trips}
    for sc in names:
        b = bundle.load(sc)
        dep = dt.datetime.combine(b.day, dt.time.fromisoformat(a.time))
        cache = {}
        for k, (o, d) in trips.items():
            if o not in cache:
                cache[o] = b.travel_times(*o, dep)
            v = cache[o][cell(d)]
            rows[k][sc] = "not reachable" if np.isnan(v) else f"{v:.0f} min"
    w = max(len(k) for k in rows)
    print(f"{'':{w}s}  " + "  ".join(f"{n:>14s}" for n in names))
    for k, r in rows.items():
        print(f"{k:{w}s}  " + "  ".join(f"{r[n]:>14s}" for n in names))
    return 0


if __name__ == "__main__":
    sys.exit(main())
