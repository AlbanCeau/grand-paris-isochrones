"""Find discontinuities in a travel-time grid: cells that are slower than a
neighbouring 200 m cell plus the walk between them.

    uv run python scripts/check_continuity.py outputs/isochrones/<run>.travel_times.parquet [--min-excess 5]

Why it works: you can always reach cell B by going to a neighbour A and
walking the remaining 200 m, so for every departure minute
    tt(B) <= tt(A) + walk(A, B)
and the same bound holds for any percentile over the window. At 4.8 km/h the
walk is 2.5 min (3.5 diagonally). For each cell, the *excess* is
    tt(B) - min over neighbours A of (tt(A) + walk(A, B)).
Street detours give a few minutes of excess. Much more than that means one of:
- a cell linked to the wrong place in the street network (a centroid in the
  Seine or a rail yard snapping to an isolated path),
- a station R5 can't walk out of (stops linked away from covered/tunnel
  footways: the station cell is fast, its neighbours much slower),
- a real barrier (river with no bridge, motorway, rail line, fenced park).

Prints the residents and jobs affected, and hotspots (clusters of flagged
cells) ranked by residents + jobs. Writes <run>.jumps.geojson for the map.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from scipy import ndimage
from shapely.geometry import box

from idf_transit.config import WALK_SPEED_KMH

GRID_M = 200
WALK_KMH = WALK_SPEED_KMH


def to_rasters(df: pd.DataFrame):
    """travel_time, pop, jobs as 2-D arrays (row 0 = south), plus the origin."""
    yx = df["cell_id"].str.extract(r"N(\d+)E(\d+)").astype(int)
    x0, y0 = yx[1].min(), yx[0].min()
    i, j = (yx[0] - y0) // GRID_M, (yx[1] - x0) // GRID_M
    out = []
    for col, fill in (("travel_time", np.nan), ("pop", 0.0), ("jobs", 0.0)):
        a = np.full((i.max() + 1, j.max() + 1), fill)
        a[i, j] = df[col].to_numpy()
        out.append(a)
    return *out, x0, y0


def shifted(a: np.ndarray, di: int, dj: int) -> np.ndarray:
    """out[i, j] = a[i + di, j + dj], NaN outside the grid."""
    h, w = a.shape
    out = np.full_like(a, np.nan)
    out[max(0, -di) : h - max(0, di), max(0, -dj) : w - max(0, dj)] = a[
        max(0, di) : h - max(0, -di), max(0, dj) : w - max(0, -dj)
    ]
    return out


def excess(tt: np.ndarray, walk_kmh: float = WALK_KMH) -> np.ndarray:
    """tt minus the best neighbour time + walk; NaN where unreachable or isolated."""
    best = np.full_like(tt, np.inf)
    for di in (-1, 0, 1):
        for dj in (-1, 0, 1):
            if di or dj:
                walk = GRID_M * np.hypot(di, dj) / (walk_kmh * 1000 / 60)
                best = np.fmin(best, shifted(tt, di, dj) + walk)
    return np.where(np.isfinite(best), tt - best, np.nan)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("parquet", type=Path)
    ap.add_argument("--min-excess", type=float, default=5.0, help="flag cells this many minutes too slow (default 5)")
    ap.add_argument("--top", type=int, default=20)
    a = ap.parse_args()

    tt, pop, jobs, x0, y0 = to_rasters(pd.read_parquet(a.parquet))
    ex = excess(tt)
    r = ~np.isnan(ex)
    P, J = pop[r].sum(), jobs[r].sum()
    print(f"{r.sum():,} reachable cells: {P / 1e6:.2f} M residents, {J / 1e6:.2f} M jobs")
    print(f"mean excess, weighted by residents: {(np.clip(ex[r], 0, None) * pop[r]).sum() / P:.2f} min\n")
    print("excess  cells   residents       jobs")
    for th in (1, 3, 5, 10, 20):
        m = r & (ex > th)
        print(
            f"> {th:>2} m {m.sum():7,} {pop[m].sum() / 1e3:7.0f}k {100 * pop[m].sum() / P:4.1f}%"
            f" {jobs[m].sum() / 1e3:6.0f}k {100 * jobs[m].sum() / J:4.1f}%"
        )

    flagged = r & (ex > a.min_excess)
    labels, n = ndimage.label(flagged, structure=np.ones((3, 3)))
    rows = []
    for k, sl in enumerate(ndimage.find_objects(labels), start=1):
        m = labels[sl] == k
        ii, jj = np.nonzero(m)
        # the fast cell the cluster should have been reachable from
        t = tt[sl][m]
        rows.append(
            {
                "cells": int(m.sum()),
                "max_excess": ex[sl][m].max(),
                "tt": f"{t.min():.0f}–{t.max():.0f}",
                "residents": pop[sl][m].sum(),
                "jobs": jobs[sl][m].sum(),
                "x": x0 + GRID_M * (sl[1].start + jj.mean() + 0.5),
                "y": y0 + GRID_M * (sl[0].start + ii.mean() + 0.5),
            }
        )
    if not rows:
        print("\nNo discontinuities.")
        return
    hot = pd.DataFrame(rows)
    pts = gpd.GeoSeries(gpd.points_from_xy(hot.x, hot.y), crs=3035).to_crs(4326)
    hot["lat"], hot["lon"] = pts.y.round(4), pts.x.round(4)
    hot = hot.sort_values(["residents", "jobs"], key=lambda s: hot.residents + hot.jobs, ascending=False)
    print(f"\n{n} hotspots with excess > {a.min_excess:g} min, by residents + jobs:")
    cols = ["cells", "max_excess", "tt", "residents", "jobs", "lat", "lon"]
    print(
        hot.head(a.top)[cols]
        .astype({"max_excess": int, "residents": int, "jobs": int})
        .to_string(index=False)
    )

    ii, jj = np.nonzero(flagged)
    xs, ys = x0 + GRID_M * jj, y0 + GRID_M * ii
    out = gpd.GeoDataFrame(
        {"travel_time": tt[ii, jj], "excess": ex[ii, jj], "pop": pop[ii, jj], "jobs": jobs[ii, jj]},
        geometry=[box(x, y, x + GRID_M, y + GRID_M) for x, y in zip(xs, ys)],
        crs=3035,
    ).to_crs(4326)
    path = a.parquet.with_name(a.parquet.name.replace(".travel_times.parquet", ".jumps.geojson"))
    out.to_file(path, driver="GeoJSON")
    print(f"\n→ {path}")


if __name__ == "__main__":
    main()
