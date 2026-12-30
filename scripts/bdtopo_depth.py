"""Can IGN's BD TOPO give station depths? Rail altitudes against the street at each station of metro lines (NOTES.md
2026-12-17, "Station depth: no open source").

    uv run python scripts/bdtopo_depth.py [--lines 14 2]

Reads data/raw/bdtopo/D075.7z (BD TOPO 3.5, Paris, GeoPackage, Lambert-93, from data.geopf.fr): extracts the
GeoPackage to a temporary folder, deleted afterwards (1.4 GB). Per station (mean of its stop points, IDFM's GTFS):
the street's altitude (median Z of surface road vertices within 60 m), the rail segments within 80 m (nature,
position against the ground, altimetry method) and their Z range. Finding: the underground metro is not mapped;
underground RER tracks carry Z = 30.0 (a placeholder); viaducts are right. Writes results/access/bdtopo_depth.csv.
"""

from __future__ import annotations

import argparse
import subprocess
import tempfile
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from idf_transit.config import RAW, ROOT
from idf_transit.depth_sources import line_stops
from idf_transit.network import read_gtfs

ARCHIVE = RAW / "bdtopo" / "D075.7z"
ROAD_M, RAIL_M = 60.0, 80.0


def zs_near(df: gpd.GeoDataFrame, p, radius: float) -> tuple[gpd.GeoDataFrame, list[float]]:
    near = df[df.distance(p) < radius]
    z = []
    for geom in near.geometry:
        c = shapely.get_coordinates(geom, include_z=True)
        z += list(c[np.hypot(c[:, 0] - p.x, c[:, 1] - p.y) < radius, 2])
    return near, z


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lines", nargs="+", default=["14", "2"])
    a = ap.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["bsdtar", "-xf", str(ARCHIVE), "-C", tmp, "--include", "*.gpkg"], check=True)
        gpkg = str(next(Path(tmp).rglob("*.gpkg")))
        rail = gpd.read_file(gpkg, layer="troncon_de_voie_ferree")
        road = gpd.read_file(gpkg, layer="troncon_de_route",
                             columns=["position_par_rapport_au_sol", "methode_d_acquisition_altimetrique"])
    print(pd.crosstab(rail.nature, rail.position_par_rapport_au_sol).to_string(), end="\n\n")
    road = road[(road.position_par_rapport_au_sol == "0") & (road.methode_d_acquisition_altimetrique != "Pas de Z")]

    st = line_stops(a.lines)
    s = read_gtfs("stops.txt", usecols=["stop_id", "stop_name", "stop_lon", "stop_lat"])
    m = (st[["line", "stop_id"]].drop_duplicates().merge(s)
         .assign(stop_lon=lambda d: d.stop_lon.astype(float), stop_lat=lambda d: d.stop_lat.astype(float))
         .groupby(["line", "stop_name"], as_index=False)[["stop_lon", "stop_lat"]].mean())
    m = gpd.GeoDataFrame(m, geometry=gpd.points_from_xy(m.stop_lon, m.stop_lat), crs=4326).to_crs(rail.crs)
    rows = []
    for _, r in m.iterrows():
        _, zr = zs_near(road, r.geometry, ROAD_M)
        near, zt = zs_near(rail, r.geometry, RAIL_M)
        zt = [z for z in zt if z > -100]  # "Pas de Z" segments carry -1000
        rows.append(dict(line=r.line, station=r.stop_name, street_z=np.median(zr) if zr else None,
                         rail_segments=len(near), natures="/".join(sorted(set(near.nature))),
                         positions="/".join(sorted(set(near.position_par_rapport_au_sol))),
                         methods="/".join(sorted(set(near.methode_d_acquisition_altimetrique))),
                         rail_z_min=min(zt) if zt else None, rail_z_max=max(zt) if zt else None))
    df = pd.DataFrame(rows)
    df["street_minus_rail_max"] = df.street_z - df.rail_z_max
    out = ROOT / "results" / "access"
    out.mkdir(parents=True, exist_ok=True)
    df.round(1).to_csv(out / "bdtopo_depth.csv", index=False)
    print(df.round(1).sort_values(["line", "station"]).to_string(index=False))


if __name__ == "__main__":
    main()
