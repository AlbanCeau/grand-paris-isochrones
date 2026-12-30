"""If a workplace moves from the 8th (Saint-Lazare) to a GPE station: Paris residents' commute and the region's
labour pool (preregistered in NOTES.md, R2).

Workplace area: the cells within 400 m of the point (Saint-Lazare, or each GPE station with >= 1000 residents +
jobs within 400 m, as pair_speeds.py). From an origin cell, the time to the area: the jobs-weighted mean of the
all-pairs matrix minutes to its cells (08:00-09:00 median), unreached cells left out. Per workplace and network
(today, gpe2031): the median over Paris (inside the périphérique) residents of that time, and the residents of the
whole region whose time is within 45 (60) min.

    uv run python scripts/workplace_moves.py

Writes results/workplace_moves.csv and results/workplace_moves.json.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import shapely

from idf_transit import allpairs, results, scenarios
from idf_transit.areas import UNREACHED, areas
from idf_transit.census import load_grid
from idf_transit.census import xy as _xy

SAINT_LAZARE = (48.8763, 2.3253)
RADIUS = 400.0
CHUNK = 2000


def main() -> None:
    t0 = time.time()
    g = load_grid()
    order = allpairs.cells()
    pos_of = np.full(len(g), -1)
    pos_of[order] = np.arange(len(order))
    cx = g["x"].to_numpy()[order] + 100.0
    cy = g["y"].to_numpy()[order] + 100.0
    pop = g["pop"].to_numpy()[order].astype(float)
    jobs = g["jobs"].to_numpy()[order].astype(float)
    p = pos_of[areas(g, "current")["paris_inside_peripherique"][0]]
    paris = np.zeros(len(order), bool)
    paris[p[p >= 0]] = True

    st = scenarios.stations()
    codes = sorted({c for sec in scenarios.sections_for("gpe2031") for c in sec.stations})
    sx, sy = _xy(st.loc[codes, "lat"].to_numpy(), st.loc[codes, "lon"].to_numpy())
    lx, ly = _xy(np.array([SAINT_LAZARE[0]]), np.array([SAINT_LAZARE[1]]))
    names = ["Saint-Lazare (8th)"] + list(st.loc[codes, "name"])
    px, py = np.r_[lx, sx], np.r_[ly, sy]
    tree = shapely.STRtree(shapely.points(cx, cy))
    act = pop + jobs
    cells = [tree.query(shapely.Point(x, y), predicate="dwithin", distance=RADIUS) for x, y in zip(px, py)]
    act400 = np.array([act[c].sum() for c in cells])
    keep = [0] + [i for i in range(1, len(names)) if act400[i] >= 1000]
    cells = [cells[i] for i in keep]
    names = [names[i] for i in keep]
    wcols = np.unique(np.concatenate(cells))
    loc = [np.searchsorted(wcols, c) for c in cells]
    wj = [jobs[c] / jobs[c].sum() for c in cells]
    print(f"{len(names)} workplaces, {len(wcols)} cells", file=sys.stderr)

    rows = []
    for net in ("current", "gpe2031"):
        mx = allpairs.Matrix.open(None if net == "current" else net)
        tmin = np.full((len(order), len(names)), np.nan, np.float32)
        for a in range(0, len(order), CHUNK):
            m = np.asarray(mx.m[a:a + CHUNK])[:, wcols].astype(np.float32)
            m[m >= UNREACHED] = np.nan
            for k, (l, w) in enumerate(zip(loc, wj)):
                x = m[:, l]
                ok = np.isfinite(x)
                ww = np.where(ok, w[None], 0)
                tmin[a:a + CHUNK, k] = np.where(ww.sum(1) > 0, np.nansum(np.where(ok, x, 0) * ww, 1)
                                                / np.maximum(ww.sum(1), 1e-12), np.nan)
        print(f"{net}: {mx.dir.name}, {time.time() - t0:.0f} s", file=sys.stderr, flush=True)
        for k, n in enumerate(names):
            t = tmin[:, k]
            ok = paris & np.isfinite(t) & (pop > 0)
            i = np.argsort(t[ok])
            c = np.cumsum(pop[ok][i])
            med = float(t[ok][i][np.searchsorted(c, c[-1] / 2)])
            fin = np.isfinite(t)
            rows.append({"workplace": n, "network": net, "paris_median_min": round(med, 1),
                         "paris_share_within_30": round(float(pop[ok & (t <= 30)].sum() / pop[ok].sum()), 3),
                         "paris_share_within_45": round(float(pop[ok & (t <= 45)].sum() / pop[ok].sum()), 3),
                         "pool_45_M": round(float(pop[fin & (t <= 45)].sum()) / 1e6, 2),
                         "pool_60_M": round(float(pop[fin & (t <= 60)].sum()) / 1e6, 2)})
    out = pd.DataFrame(rows)
    w = out.pivot(index="workplace", columns="network")
    w.columns = [f"{a}_{b}" for a, b in w.columns]
    w = w.sort_values("paris_median_min_gpe2031")
    Path("results").mkdir(exist_ok=True)
    w.to_csv("results/workplace_moves.csv")
    pd.set_option("display.width", 250)
    print(w.to_string())
    sl = w.loc["Saint-Lazare (8th)"]
    gpe = w.drop("Saint-Lazare (8th)")
    results.record("workplace_moves", {
        "saint_lazare": sl.to_dict(),
        "stations": len(gpe),
        "stations_longer_for_parisians_than_8th_today": int((gpe.paris_median_min_gpe2031 > sl.paris_median_min_current).sum()),
        "median_extra_min_gpe": round(float((gpe.paris_median_min_gpe2031 - sl.paris_median_min_current).median()), 1),
        "median_gap_closed_share": round(float(((gpe.paris_median_min_current - gpe.paris_median_min_gpe2031)
                                                / (gpe.paris_median_min_current - sl.paris_median_min_current)).median()), 3),
        "stations_pool45_above_8th_gpe": int((gpe.pool_45_M_gpe2031 > sl.pool_45_M_current).sum()),
    }, tables={"workplaces": w.reset_index()})
    print(f"{time.time() - t0:.0f} s", file=sys.stderr)


if __name__ == "__main__":
    main()
