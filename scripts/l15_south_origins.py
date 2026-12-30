"""Reach by direction from a lattice of origins around Line 15 South, on three networks.

Origins: the centres of populated cells (>= --min-pop residents) outside Paris, on a 400 m
lattice (every other cell each way), within --radius m (crow-fly) of a Line 15 South station.
For each origin, one isochrone per network (current, l15s, gpe2031; the live server's /api/tt:
median over 08:00-09:00 departures), and the residents and jobs reached within T = 0..60 min
by class of destination (idf_transit.l15_south.direction_class: paris, corridor, sideways).

    uv run python scripts/l15_south_origins.py [--radius 3500] [--min-pop 50]

Writes results/l15_south/origins.csv (one row per origin: place, nearest L15S station and
distance, reach at 30/35/40 min by class and network) and, with the whole curves,
results/l15_south/origins_reach.npz (reach[origin, network, class, pop|jobs, T]).
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

from idf_transit.census import grid_index
from idf_transit.l15_south import CLASS_NAMES, direction_class, grid, tt, xy
from idf_transit.l15_south import stations as l15s_stations

NETWORKS = ["current", "l15s", "gpe2031"]
OUT = Path(__file__).parent.parent / "results" / "l15_south"
TMAX = 60


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--radius", type=float, default=3500)
    ap.add_argument("--min-pop", type=float, default=50)
    a = ap.parse_args()
    g = grid()
    st = l15s_stations()
    print(st.head(3).to_string(), file=sys.stderr)
    sx, sy = np.array([xy(la, lo) for la, lo in zip(st["lat"], st["lon"])]).T
    d = np.hypot(g["cx"].to_numpy()[:, None] - sx, g["cy"].to_numpy()[:, None] - sy)
    near, dist = d.argmin(1), d.min(1)
    gi = grid_index()
    keep = ((dist <= a.radius) & (g["pop"].to_numpy() >= a.min_pop) & (g["departement"].to_numpy() != "75")
            & (gi.ix % 2 == 0) & (gi.iy % 2 == 0))
    cells = np.flatnonzero(keep)
    print(f"{len(cells)} origins", file=sys.stderr)
    pop, jobs = g["pop"].to_numpy(), g["jobs"].to_numpy()
    reach = np.zeros((len(cells), len(NETWORKS), 3, 2, TMAX + 1))
    t0 = time.time()
    for k, c in enumerate(cells):
        lat, lon = float(g["lat"][c]), float(g["lon"][c])
        cls = direction_class(lat, lon)
        m31, mcur, _ = tt(lat, lon, "gpe2031", "current")
        ms, _, _ = tt(lat, lon, "l15s")
        for n, m in enumerate((mcur, ms, m31)):
            ok = m <= TMAX  # NaN (unreached) is False
            mi = m[ok].astype(int)
            for q in range(3):
                sel = cls[ok] == q
                for w, wt in enumerate((pop, jobs)):
                    reach[k, n, q, w] = np.bincount(mi[sel], weights=wt[ok][sel], minlength=TMAX + 1).cumsum()
        if k % 100 == 0:
            print(k, f"{time.time() - t0:.0f} s", file=sys.stderr, flush=True)
    rows = pd.DataFrame({"cell": cells, "lat": g["lat"].to_numpy()[cells], "lon": g["lon"].to_numpy()[cells],
                         "commune": g["commune"].to_numpy()[cells], "pop": pop[cells], "jobs": jobs[cells],
                         "station": st["name"].to_numpy()[near[cells]], "station_m": dist[cells].round()})
    for T in (30, 35, 40, 45):
        for n, net in enumerate(NETWORKS):
            for q, cn in enumerate(CLASS_NAMES):
                rows[f"pop_{cn}_{T}_{net}"] = reach[:, n, q, 0, T].round()
                rows[f"jobs_{cn}_{T}_{net}"] = reach[:, n, q, 1, T].round()
    OUT.mkdir(parents=True, exist_ok=True)
    rows.to_csv(OUT / "origins.csv", index=False)
    np.savez_compressed(OUT / "origins_reach.npz", reach=reach.astype(np.float32), cells=cells,
                        networks=NETWORKS, classes=CLASS_NAMES, weights=["pop", "jobs"])
    print(f"wrote {OUT}/origins.csv, origins_reach.npz ({len(cells)} origins, {time.time() - t0:.0f} s)")


if __name__ == "__main__":
    main()
