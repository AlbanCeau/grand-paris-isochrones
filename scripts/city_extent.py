"""Where do the one-hour (or N-minute) cities lie? Residents inside by area, the
share of petite-couronne residents inside, and how many stations of a GPE line
the city reaches (a member cell within 400 m of the station).

    uv run python scripts/city_extent.py [--minutes 60,90] [--scenarios current,gpe2031] [--line 15]

Reads outputs/onehour[/<scenario>][/<T>min]/cells.csv (scripts/one_hour_city.py
--minutes T); writes outputs/onehour/extent.json.
"""

from __future__ import annotations

import argparse
import json
import sys

import geopandas as gpd
import numpy as np
import pandas as pd

from idf_transit import scenarios
from idf_transit.census import load_grid
from idf_transit.config import CRS_GRID, OUTPUTS

AREAS = {"Paris": ("75",), "Petite couronne": ("92", "93", "94"), "Grande couronne": ("77", "78", "91", "95")}
NEAR_M = 400


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", default="60,90")
    ap.add_argument("--scenarios", default="current,gpe2031")
    ap.add_argument("--line", default="15", help="GPE line whose stations are checked (gpe2031 geometry)")
    a = ap.parse_args()
    g = load_grid()
    dep, pop = g["departement"].astype(str).to_numpy(), g["pop"].to_numpy()
    cx, cy = g.geometry.centroid.x.to_numpy(), g.geometry.centroid.y.to_numpy()
    st = [f for f in scenarios.lines_geojson("gpe2031")["features"]
          if f["properties"]["kind"] == "station" and a.line in f["properties"]["lines"].split()]
    pts = gpd.GeoSeries(gpd.points_from_xy([f["geometry"]["coordinates"][0] for f in st],
                                           [f["geometry"]["coordinates"][1] for f in st]), crs=4326).to_crs(CRS_GRID)
    pc = np.isin(dep, AREAS["Petite couronne"])
    out = []
    for T in map(int, a.minutes.split(",")):
        for sc in a.scenarios.split(","):
            f = scenarios.onehour_dir(sc, minutes=T) / "cells.csv"
            if not f.exists():
                print(f"missing {f}: scripts/one_hour_city.py --minutes {T} with IDF_SCENARIO={sc}")
                continue
            c = pd.read_csv(f)
            inside = np.zeros(len(g), bool)
            inside[c[c.in_set].cell] = True
            reached = [bool(inside[np.hypot(cx - p.x, cy - p.y) < NEAR_M].any()) for p in pts]
            row = {"minutes": T, "scenario": sc, "residents": round(float(pop[inside].sum())),
                   **{area: round(float(pop[inside & np.isin(dep, d)].sum())) for area, d in AREAS.items()},
                   "petite_couronne_share": round(float(pop[inside & pc].sum() / pop[pc].sum()), 3),
                   f"L{a.line}_stations_reached": sum(reached), f"L{a.line}_stations": len(reached),
                   f"L{a.line}_stations_missed": [f["properties"]["name"] for f, r in zip(st, reached) if not r]}
            out.append(row)
            print(f"{T} min {sc:8s} {row['residents'] / 1e6:.2f} M | Paris {row['Paris'] / 1e6:.2f} M, "
                  f"PC {row['Petite couronne'] / 1e6:.2f} M ({row['petite_couronne_share']:.0%} of PC), "
                  f"GC {row['Grande couronne'] / 1e6:.2f} M | L{a.line} stations {sum(reached)}/{len(reached)}")
    path = OUTPUTS / "onehour" / "extent.json"
    path.write_text(json.dumps(out, indent=1, ensure_ascii=False))
    print(f"-> {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
