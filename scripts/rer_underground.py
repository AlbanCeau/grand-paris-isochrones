"""Which RER stations are underground, from OpenStreetMap's tracks (results/depth/README.md).

    uv run python scripts/rer_underground.py

For each RER line (A-E) and station (its stop points in IDFM's GTFS, mean position): the line's tracks in
OpenStreetMap (ways of the line's route relations, route=train, ref = the letter) within NEAR_M of the station,
clipped to that circle. The station is underground when more than half of that track length is tagged tunnel=yes
(or covered=yes) or has a negative layer or level. Writes results/depth/rer_underground.csv with the share and the
OSM ways that decide it. These are the RER stations whose depth is read from documents (scripts/depth_docs.py).
"""

from __future__ import annotations

import collections

import numpy as np
import pandas as pd

from idf_transit.config import RAW, ROOT
from idf_transit.depth_sources import line_stops
from idf_transit.network import read_gtfs

PBF = RAW / "osm" / "ile-de-france-latest.osm.pbf"
LINES = ["A", "B", "C", "D", "E"]
NEAR_M = 80.0
K = np.cos(np.radians(48.85)) * 111_195.0  # metres per degree of longitude around Paris


def _num(v):
    try:
        return float(str(v).split(";")[0])
    except (TypeError, ValueError):
        return None


def tracks() -> tuple[list, list, list, list]:
    """(geometry, line, underground?, way id) of every way of the RER route relations."""
    import osmium
    import shapely

    of = collections.defaultdict(set)
    for r in osmium.FileProcessor(str(PBF), osmium.osm.RELATION):
        t = r.tags
        if t.get("type") == "route" and t.get("route") == "train" and t.get("ref") in LINES:
            for m in r.members:
                if m.type == "w" and not m.role.startswith(("platform", "stop")):
                    of[m.ref].add(t["ref"])
    ways = {}
    for w in osmium.FileProcessor(str(PBF), osmium.osm.WAY):
        if w.id in of:
            t = w.tags
            lv = [x for x in (_num(t.get("layer")), _num(t.get("level"))) if x is not None]
            under = t.get("tunnel") in ("yes", "building_passage", "culvert") or t.get("covered") == "yes" or \
                any(x < 0 for x in lv)
            ways[w.id] = ([n.ref for n in w.nodes], under)
    need = {n for ns, _ in ways.values() for n in ns}
    pos = {}
    for n in osmium.FileProcessor(str(PBF), osmium.osm.NODE):
        if n.id in need:
            pos[n.id] = (n.location.lon * K, n.location.lat * 111_195.0)
    geoms, lines, under, ids = [], [], [], []
    for w, (ns, u) in ways.items():
        c = [pos[n] for n in ns if n in pos]
        if len(c) >= 2:
            for line in of[w]:
                geoms.append(shapely.LineString(c))
                lines.append(line)
                under.append(u)
                ids.append(w)
    return geoms, lines, under, ids


def main():
    import shapely

    geoms, lines, under, ids = tracks()
    tree = shapely.STRtree(geoms)
    st = line_stops(LINES)
    s = read_gtfs("stops.txt", usecols=["stop_id", "stop_name", "stop_lat", "stop_lon"])
    m = st[["line", "stop_id"]].drop_duplicates().merge(s)
    m = m.assign(x=m.stop_lon.astype(float) * K, y=m.stop_lat.astype(float) * 111_195.0)
    rows = []
    for (line, name), g in m.groupby(["line", "stop_name"]):
        c = shapely.Point(g.x.mean(), g.y.mean()).buffer(NEAR_M)
        total = tun = 0.0
        ways_u, ways_s = set(), set()
        for j in tree.query(c, predicate="intersects"):
            if lines[j] != line:
                continue
            length = geoms[j].intersection(c).length
            total += length
            if under[j]:
                tun += length
                ways_u.add(ids[j])
            else:
                ways_s.add(ids[j])
        share = tun / total if total else np.nan
        rows.append(dict(line=line, station=name, track_m=round(total), underground_share=round(share, 2),
                         underground=bool(share > 0.5) if total else None,
                         osm_ways_underground=";".join(map(str, sorted(ways_u))),
                         osm_ways_surface=";".join(map(str, sorted(ways_s)))))
    r = pd.DataFrame(rows).sort_values(["line", "station"])
    r.to_csv(ROOT / "results" / "depth" / "rer_underground.csv", index=False)
    print(r.groupby("line").underground.agg(["sum", "size"]).to_string())
    print(f"no OSM track found: {r.underground.isna().sum()}")
    print(r[r.underground == True][["line", "station", "underground_share"]].to_string(index=False))


if __name__ == "__main__":
    main()
