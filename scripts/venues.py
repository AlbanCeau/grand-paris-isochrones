"""Bars, concert halls, theatres and the like: inside and outside the one-hour city
and the 60-minute isochrone from Châtelet.

Two sources:
- OpenStreetMap (the Île-de-France extract): amenity bar, pub, nightclub, theatre,
  cinema, arts_centre, music_venue, concert_hall; tourism museum (nodes and the
  centroids of ways, cached in data/processed/osm_venues.parquet);
- Sirene establishments by NAF code: 56.30Z drinking places, 90.04Z performance
  venues, 59.14Z cinemas, 91.02Z museums, 56.10A restaurants (for scale).

Each venue is placed in its 200 m cell. Areas: the current one-hour city
(outputs/onehour/cells.csv) and the cells within 60 min of Châtelet by transit
(bundle query, median over a 60-min window from 08:00, and from 20:00 for going out).

    uv run python scripts/venues.py [--minutes 60] [--scenario current]

Writes outputs/venues/summary.json.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys

import numpy as np
import pandas as pd
import pyproj

from idf_transit import bundle, runs, scenarios
from idf_transit.census import load_grid
from idf_transit.config import CRS_GRID, OUTPUTS
from idf_transit.venues import SIRENE_KINDS, cell_of, osm_venues, sirene_venues

CHATELET = (48.8620, 2.3470)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=int, default=60, help="isochrone from Châtelet")
    ap.add_argument("--scenario", default="current")
    runs.add_arguments(ap)
    a = ap.parse_args()
    out_dir = runs.out_dir(OUTPUTS / "venues", a, "venues")
    g = load_grid()
    pop = g["pop"].to_numpy(float)
    n = len(g)

    cells = pd.read_csv(scenarios.onehour_dir(a.scenario) / "cells.csv")
    in_city = np.zeros(n, bool)
    in_city[cells[cells.in_set].cell] = True
    b = bundle.load(a.scenario)
    areas = {"one-hour city": in_city}
    for hhmm in ("08:00", "20:00"):
        tt = b.travel_times(*CHATELET, dt.datetime.combine(b.day, dt.time.fromisoformat(hhmm)))
        areas[f"Châtelet {a.minutes} min ({hhmm})"] = tt < a.minutes  # NaN compares False
    paris = g["departement"].astype(str).to_numpy() == "75"
    areas["Paris (75)"] = paris

    to_grid = pyproj.Transformer.from_crs("EPSG:4326", CRS_GRID, always_xy=True)
    osm = osm_venues()
    ox, oy = to_grid.transform(osm.lon.to_numpy(), osm.lat.to_numpy())
    osm["cell"] = cell_of(g, ox, oy)
    sir = sirene_venues(SIRENE_KINDS)
    l93 = pyproj.Transformer.from_crs("EPSG:2154", CRS_GRID, always_xy=True)
    sx, sy = l93.transform(sir.x_l93.to_numpy(), sir.y_l93.to_numpy())
    sir = sir.assign(kind=sir.naf.map(SIRENE_KINDS), cell=cell_of(g, sx, sy))

    out = {"minutes": a.minutes, "scenario": a.scenario,
           "areas": {k: {"residents": round(float(pop[m].sum())), "km2": round(float(m.sum()) * 0.04, 1)}
                     for k, m in areas.items()},
           "residents_total": round(float(pop.sum())), "osm": {}, "sirene": {}}
    for src, df in (("osm", osm), ("sirene", sir)):
        df = df[df.cell >= 0]
        kinds = list(dict.fromkeys(df.kind))
        for k in kinds + ["all"]:
            c = df.cell.to_numpy() if k == "all" else df.cell[df.kind == k].to_numpy()
            row = {"total": int(len(c))}
            for area, m in areas.items():
                row[area] = int(m[c].sum())
            out[src][k] = row
    # print
    names = list(areas)
    for src in ("osm", "sirene"):
        print(f"\n{src.upper()}: share of venues inside each area (count)")
        print(f"{'':30s}{'total':>8s}" + "".join(f"{n[:22]:>24s}" for n in names))
        for k, row in out[src].items():
            print(f"{k:30s}{row['total']:8d}" + "".join(f"{row[n] / row['total']:>15.0%} ({row[n]:6d})" for n in names))
    print(f"\n{'residents':30s}{pop.sum() / 1e6:7.2f}M" + "".join(
        f"{out['areas'][n]['residents'] / pop.sum():>15.0%} ({out['areas'][n]['residents'] / 1e6:5.2f}M)" for n in names))
    print(f"{'area km²':30s}{n * 0.04:8.0f}" + "".join(f"{out['areas'][n]['km2']:>24.0f}" for n in names))
    d = out_dir
    (d / "summary.json").write_text(json.dumps(out, indent=1, ensure_ascii=False))
    print(f"-> {d / 'summary.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
