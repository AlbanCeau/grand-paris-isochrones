"""The least accessible place in Paris: the populated cell, inside the
périphérique, whose isochrone holds the fewest residents within 30 min.

    uv run python scripts/paris_inaccessibility.py [--recompute]

1. One isochrone per populated Paris cell (~2,000, about 1.5 min), cached in
   outputs/accessibility/paris_cells.csv (--recompute to redo).
2. Kept: cells inside the périphérique (which leaves out both Bois), with at
   least 50 residents, whose origin reaches somebody (an origin stuck on an
   isolated bit of street map reaches nobody).
3. Ranked by the median of the cell and its 8 neighbours, so that one cell
   badly attached to the street map can't win. Cells far below their
   neighbours, and stuck origins, are reported as suspect cells.
Writes paris_intramuros.csv and markers_paris.json (shown on the map).
"""

from __future__ import annotations

import argparse
import json
import time

import numpy as np
import pandas as pd
import shapely
from shapely.ops import polygonize, unary_union

from idf_transit import layers, settings
from idf_transit.census import grid_index, load_grid
from idf_transit.config import CRS_GRID, OUTPUTS
from idf_transit.isochrones import grid_destinations, travel_time_matrix

OUT = OUTPUTS / "accessibility"
THRESHOLDS = (20, 30, 45, 60)
MIN_RESIDENTS = 50
SUSPECT_RATIO = 0.5  # a cell reaching under half of its neighbourhood's median


def score_paris(grid) -> pd.DataFrame:
    pts = grid_destinations()
    paris = grid["commune"].astype(str).str.startswith("75").to_numpy()
    cells = np.flatnonzero(paris & (grid["pop"].to_numpy() > 0))
    pop = grid["pop"].to_numpy(float)
    lat, lon = pts.geometry.y.to_numpy(), pts.geometry.x.to_numpy()
    rows, t = [], time.perf_counter()
    for s in range(0, len(cells), 512):
        ch = cells[s:s + 512]
        tt = np.nan_to_num(travel_time_matrix([(lat[c], lon[c]) for c in ch]), nan=1e9)
        for c, row in zip(ch, tt):
            rows.append({"cell": c, "lat": lat[c], "lon": lon[c], "residents_here": pop[c],
                         **{f"r{T}": pop[row < T].sum() for T in THRESHOLDS},
                         "mean_to_paris": np.average(np.minimum(row[paris], 120), weights=pop[paris])})
    print(f"{len(cells)} isochrones in {time.perf_counter() - t:.0f} s")
    return pd.DataFrame(rows)


def intramuros():
    roads = layers.load_roads().to_crs(CRS_GRID)
    ring = roads[roads["name"].fillna("").str.contains("Périphérique")]
    polys = sorted(polygonize(unary_union(ring.geometry.buffer(30)).boundary), key=lambda p: -p.area)
    return next(p for p in polys if p.area < 120e6)  # the area inside the ring (~83 km²)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recompute", action="store_true")
    settings.add_arguments(ap)
    a = ap.parse_args()
    settings.from_arguments(a)
    grid = load_grid()
    OUT.mkdir(parents=True, exist_ok=True)
    cache = OUT / "paris_cells.csv"
    df = score_paris(grid) if a.recompute or not cache.exists() else pd.read_csv(cache)
    df.to_csv(cache, index=False)

    ix, iy, _, _ = grid_index()
    cent = grid.geometry.centroid
    df["intra"] = shapely.contains_xy(intramuros(), cent.x.to_numpy()[df.cell], cent.y.to_numpy()[df.cell])
    df["stuck"] = df.r60 < 10_000
    d = df[df.intra & ~df.stuck].copy()
    at = {(ix[c], iy[c]): r for c, r in zip(d.cell, d.r30)}
    nb = [[at[(ix[c] + i, iy[c] + j)] for i in (-1, 0, 1) for j in (-1, 0, 1) if (ix[c] + i, iy[c] + j) in at]
          for c in d.cell]
    d["r30_nbhd"], d["n_nb"] = [np.median(v) for v in nb], [len(v) for v in nb]
    d.to_csv(OUT / "paris_intramuros.csv", index=False)

    st = layers.load_stations().to_crs(CRS_GRID)
    sx, sy = st.geometry.x.to_numpy(), st.geometry.y.to_numpy()

    def near(c):
        dist = np.hypot(sx - cent.iloc[c].x, sy - cent.iloc[c].y)
        o = dist.argsort()[:2]
        return ", ".join(f"{st.name.iloc[i]} {dist[i]:.0f} m" for i in o)

    ok = d[(d.residents_here >= MIN_RESIDENTS) & (d.n_nb >= 5)]
    worst = ok.sort_values("r30_nbhd").iloc[0]
    med = ok.r30.median()
    markers = [{
        "kind": "worst", "name": "Least accessible place in Paris (intra-muros)",
        "lat": round(worst.lat, 6), "lon": round(worst.lon, 6),
        "lines": [f"{worst.r30 / 1e3:.0f}k residents within 30 min (Paris median {med / 1e3:.0f}k)",
                  f"{worst.r45 / 1e6:.2f} M within 45 min",
                  f"average {worst.mean_to_paris:.0f} min to Paris residents (median {ok.mean_to_paris.median():.0f})",
                  f"nearest stations: {near(int(worst.cell))}",
                  "ranked by the median of the cell and its 8 neighbours"],
    }]
    suspects = pd.concat([
        df[df.stuck & (df.residents_here >= MIN_RESIDENTS)].assign(why="reaches nobody: origin stuck on an isolated bit of street map"),
        d[(d.residents_here >= MIN_RESIDENTS) & (d.r30 < SUSPECT_RATIO * d.r30_nbhd)].assign(
            why=lambda x: [f"reaches {r / 1e3:.0f}k within 30 min, neighbours {n / 1e3:.0f}k" for r, n in zip(x.r30, x.r30_nbhd)]),
    ])
    for s in suspects.itertuples():
        markers.append({"kind": "suspect", "name": "Suspect cell (routing check)", "lat": round(s.lat, 6),
                        "lon": round(s.lon, 6), "lines": [s.why, f"nearest stations: {near(int(s.cell))}"]})
    (OUT / "markers_paris.json").write_text(json.dumps(markers, ensure_ascii=False, indent=1))
    print(f"worst: ({worst.lat:.5f}, {worst.lon:.5f}) {worst.r30 / 1e3:.0f}k within 30 min, near {near(int(worst.cell))}")
    print(f"{len(suspects)} suspect cells")
    for s in suspects.itertuples():
        print(f"  ({s.lat:.5f}, {s.lon:.5f}) {s.why}; {near(int(s.cell))}")
    print(f"→ {OUT / 'markers_paris.json'}")


if __name__ == "__main__":
    main()
