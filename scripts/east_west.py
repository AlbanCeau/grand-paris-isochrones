"""Why does the one-hour city lean east? Population vs network, by direction from Châtelet.

For rings of distance around Châtelet (straight line) and four sectors (N, E, S, W:
90° each, centred on the compass points), from the current network's all-pairs matrix:
- residents (and jobs) in each ring x sector: does the population lean east?
- residents-weighted median time to Châtelet and residents + jobs reachable within 45 min:
  at equal distance, is the west worse connected?
Plus Paris arrondissements at similar distances (15th, 16th, 17th vs 11th, 12th, 19th, 20th).

    uv run python scripts/east_west.py [--scenario current]

Writes outputs/east_west.json.
"""

from __future__ import annotations

import argparse
import json
import sys

import numpy as np
import pyproj

from idf_transit import allpairs, runs
from idf_transit.census import load_grid
from idf_transit.config import CRS_GRID, OUTPUTS
from idf_transit.stats import wmedian

CHATELET = (48.8620, 2.3470)
RINGS = [(0, 3), (3, 6), (6, 9), (9, 12), (12, 15), (15, 20)]
SECTORS = ["N", "E", "S", "W"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", default="current")
    runs.add_arguments(ap)
    a = ap.parse_args()
    out_dir = runs.out_dir(OUTPUTS, a, "east_west")
    g = load_grid()
    mc = allpairs.cells()
    pop, jobs = g["pop"].to_numpy(float)[mc], g["jobs"].to_numpy(float)[mc]
    # arrondissement of each cell from the arrondissement outlines (the grid's commune is
    # 75056 "Paris" for most Paris cells: the Paris polygon overlaps its arrondissements)
    import geopandas as gpd

    from idf_transit.config import COMMUNES_IDF

    arr_poly = gpd.read_parquet(COMMUNES_IDF)
    arr_poly = arr_poly[arr_poly.code.str.match(r"^751\d\d$")].to_crs(CRS_GRID)
    pts = gpd.GeoDataFrame(geometry=g.geometry.centroid.iloc[mc].reset_index(drop=True), crs=CRS_GRID)
    j = gpd.sjoin(pts, arr_poly[["code", "geometry"]], how="left", predicate="within")
    com = j[~j.index.duplicated()].code.fillna("").to_numpy()
    x, y = g.geometry.centroid.x.to_numpy()[mc], g.geometry.centroid.y.to_numpy()[mc]
    cx, cy = pyproj.Transformer.from_crs("EPSG:4326", CRS_GRID, always_xy=True).transform(CHATELET[1], CHATELET[0])
    dist = np.hypot(x - cx, y - cy) / 1000
    ang = np.degrees(np.arctan2(y - cy, x - cx)) % 360  # 0 = east, counter-clockwise
    sector = np.array(SECTORS)[(((90 - ang) % 360 + 45) // 90).astype(int) % 4]  # compass: N, E, S, W
    mx = allpairs.Matrix.open(a.scenario)
    chat = int(np.argmin(np.hypot(x - cx, y - cy)))
    to_chat = np.asarray(mx.m[:, chat], float)  # minutes from each cell to Châtelet
    to_chat[to_chat == allpairs.UNREACHED] = np.nan
    reach45 = np.asarray(mx.reach[:, :, 44]).sum(1)

    out = {"scenario": a.scenario, "rings": []}
    print(f"{'ring km':8s}" + "".join(f"{s:>30s}" for s in SECTORS))
    print(f"{'':8s}" + "".join(f"{'residents / min to Ch. / reach45':>30s}" for _ in SECTORS))
    for lo, hi in RINGS:
        ring = (dist >= lo) & (dist < hi)
        row = {"ring_km": [lo, hi]}
        line = f"{lo:>2d}-{hi:<5d}"
        for s in SECTORS:
            m = ring & (sector == s) & (pop > 0)
            ok = m & ~np.isnan(to_chat)
            r = {"residents": round(float(pop[m].sum())), "jobs": round(float(jobs[ring & (sector == s)].sum())),
                 "median_min_to_chatelet": wmedian(to_chat[ok], pop[ok]),
                 "median_reach45_M": round(wmedian(reach45[m], pop[m]) / 1e6, 2)}
            row[s] = r
            line += f"{r['residents'] / 1e6:>12.2f}M {r['median_min_to_chatelet']:>5.0f} min {r['median_reach45_M']:>5.2f}M"
        out["rings"].append(row)
        print(line)
    tot = {s: sum(r[s]["residents"] for r in out["rings"][:4]) for s in SECTORS}
    print("residents within 12 km: " + ", ".join(f"{s} {v / 1e6:.2f} M" for s, v in tot.items()))
    out["residents_within_12km"] = tot

    print("\nParis arrondissements: distance to Châtelet, median time to Châtelet, median reach within 45 min")
    arr = {}
    for code in ["75115", "75116", "75117", "75111", "75112", "75119", "75120", "75113", "75114", "75118"]:
        m = (com == code) & (pop > 0)
        ok = m & ~np.isnan(to_chat)
        arr[code] = {"residents": round(float(pop[m].sum())), "median_km": round(wmedian(dist[m], pop[m]), 1),
                     "median_min_to_chatelet": wmedian(to_chat[ok], pop[ok]),
                     "median_reach45_M": round(wmedian(reach45[m], pop[m]) / 1e6, 2)}
        r = arr[code]
        print(f"  {int(code[3:]):>2d}e: {r['residents'] / 1e3:4.0f}k residents, {r['median_km']:4.1f} km, "
              f"{r['median_min_to_chatelet']:3.0f} min, {r['median_reach45_M']:.2f} M within 45 min")
    out["arrondissements"] = arr
    (out_dir / "east_west.json").write_text(json.dumps(out, indent=1))
    print(f"-> {out_dir / 'east_west.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
