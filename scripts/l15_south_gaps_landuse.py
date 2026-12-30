"""What the cells with no resident and no job are, from OSM land use, for l15_south_gaps.py.

Reads the polygons (closed ways and multipolygons) of data/raw/osm/ile-de-france-latest.osm.pbf
with a land-use tag within --radius m of the origin, and gives each grid cell of that window the
class of the polygon holding its centre (when several do: the first of CLASSES).

    cd scripts && uv run python l15_south_gaps_landuse.py OUT.parquet [--lat 48.7965 --lon 2.4495] [--radius 16000]

One pass over the region's file with pyosmium (a few minutes, one core, under 2 GB).
Writes OUT.parquet: cell, landuse (cells of the window whose centre is in no such polygon: "none").
"""

from __future__ import annotations

import argparse
import sys

import numpy as np
import osmium
import pandas as pd
import shapely

from idf_transit.config import RAW
from idf_transit.l15_south import grid, xy

CLASSES = ["water", "cemetery", "railway", "airport", "sports", "park or wood", "industry", "commerce", "farmland",
           "institution", "residential"]
KEYS = ("landuse", "leisure", "natural", "waterway", "amenity", "aeroway")


def classify(tags) -> str | None:
    lu, le, na = tags.get("landuse"), tags.get("leisure"), tags.get("natural")
    if na == "water" or tags.get("waterway") in ("riverbank", "dock") or lu in ("basin", "reservoir"):
        return "water"
    if lu == "cemetery" or tags.get("amenity") == "grave_yard":
        return "cemetery"
    if lu == "railway":
        return "railway"
    if tags.get("aeroway") == "aerodrome":
        return "airport"
    if le in ("pitch", "sports_centre", "stadium", "track", "golf_course"):
        return "sports"
    if le in ("park", "garden", "nature_reserve") or na in ("wood", "scrub", "grassland", "heath") or lu in (
            "forest", "grass", "meadow", "recreation_ground", "village_green", "allotments"):
        return "park or wood"
    if lu in ("industrial", "port", "quarry", "landfill", "depot"):
        return "industry"
    if lu in ("commercial", "retail"):
        return "commerce"
    if lu in ("farmland", "orchard", "vineyard", "farmyard", "plant_nursery", "greenhouse_horticulture"):
        return "farmland"
    if tags.get("amenity") in ("hospital", "school", "university", "college") or lu in ("education", "military"):
        return "institution"
    if lu == "residential":
        return "residential"
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--lat", type=float, default=48.7965)
    ap.add_argument("--lon", type=float, default=2.4495)
    ap.add_argument("--radius", type=float, default=16000)
    a = ap.parse_args()
    g = grid()
    ox, oy = xy(a.lat, a.lon)
    win = np.flatnonzero((np.abs(g.cx - ox) <= a.radius) & (np.abs(g.cy - oy) <= a.radius))
    lon0, lon1 = g.lon[win].min() - 0.01, g.lon[win].max() + 0.01
    lat0, lat1 = g.lat[win].min() - 0.01, g.lat[win].max() + 0.01
    fab = osmium.geom.WKBFactory()
    geoms, kinds, names = [], [], []
    fp = (osmium.FileProcessor(str(RAW / "osm" / "ile-de-france-latest.osm.pbf"))
          .with_areas(osmium.filter.KeyFilter(*KEYS)).with_filter(osmium.filter.KeyFilter(*KEYS)))
    for o in fp:
        if not o.is_area():
            continue
        k = classify(o.tags)
        if k is None:
            continue
        try:
            wkb = fab.create_multipolygon(o)
        except Exception:
            continue
        geoms.append(wkb)
        kinds.append(k)
        names.append(o.tags.get("name", ""))
    geo = shapely.from_wkb(geoms)
    b = shapely.bounds(geo)
    keep = (b[:, 2] >= lon0) & (b[:, 0] <= lon1) & (b[:, 3] >= lat0) & (b[:, 1] <= lat1)
    geo, kinds, names = geo[keep], np.array(kinds)[keep], np.array(names, dtype=object)[keep]
    print(f"{len(geo)} polygons in the window", file=sys.stderr)
    tree = shapely.STRtree(geo)
    pts = shapely.points(g.lon.to_numpy()[win], g.lat.to_numpy()[win])
    pi, gi = tree.query(pts, predicate="within")
    rank = np.array([CLASSES.index(k) for k in kinds])
    area = shapely.area(geo)
    best = np.full(len(win), len(CLASSES))
    best_name = np.full(len(win), "", dtype=object)
    order = np.lexsort((area[gi], rank[gi]))  # per point: the first class, then the smallest polygon
    for p, q in zip(pi[order][::-1], gi[order][::-1]):
        best[p], best_name[p] = rank[q], names[q]
    lab = np.array([*CLASSES, "none"])[best]
    pd.DataFrame({"cell": win, "landuse": lab, "name": best_name}).to_parquet(a.out, index=False)
    print(pd.Series(lab).value_counts().to_string(), file=sys.stderr)


if __name__ == "__main__":
    main()
