"""OpenStreetMap platform levels per line, to cross-check the depth tables' order (NOTES.md 2026-12-17, "Station
depth").

    uv run python scripts/osm_platform_levels.py

1. Platforms: the members with a "platform" role of the subway, train and light-rail route relations (their `ref`
   is the line), ways or nodes, with their `level` and `layer` tags and position (a way's mean node position).
2. Each documented station (results/depth/line_<n>.csv, gpe.csv) gets, per line, the OSM platforms of that line
   within STATION_M of the line's GTFS stop: their levels.
3. Checks: within a station, two lines' depths (metres, else flights down; up = above the street) should order
   like their OSM levels; across Grand Paris Express stations, depth against level.
Writes outputs/depth/osm_platforms.csv and results/depth/osm_level_check.csv.
"""

from __future__ import annotations

import collections
import csv
import re
import sys

import numpy as np
import pandas as pd

from idf_transit.config import OUTPUTS, RAW, ROOT
from idf_transit.network import read_gtfs

PBF = RAW / "osm" / "ile-de-france-latest.osm.pbf"
STATION_M = 250.0
TRACK_M = 12.0  # a platform belongs to the lines whose tracks pass this close
ROUTES = {"subway", "train", "light_rail"}


def _num(v: str | None) -> float | None:
    try:
        return float(str(v).split(";")[0])
    except (TypeError, ValueError):
        return None


def platforms() -> pd.DataFrame:
    """Every OSM platform (railway=platform or public_transport=platform, way or node) with its level, layer and
    position, and its lines: route relations it belongs to (platform role), its own route_ref tag, and the lines
    whose tracks (route members without a platform or stop role) pass within TRACK_M of it at the same level (when
    both say: a line crossing above or below doesn't count)."""
    import osmium
    import shapely

    member = collections.defaultdict(set)  # ("w"|"n", id) -> line refs, as a platform
    track = collections.defaultdict(set)  # way id -> line refs, as a track
    for r in osmium.FileProcessor(str(PBF), osmium.osm.RELATION):
        if r.tags.get("type") == "route" and r.tags.get("route") in ROUTES:
            ref = r.tags.get("ref") or ""
            for m in r.members:
                if m.role.startswith("platform") and m.type in ("w", "n"):
                    member[(m.type, m.ref)].add(ref)
                elif m.type == "w" and not m.role.startswith("stop"):
                    track[m.ref].add(ref)
    rows, way_nodes, track_nodes, track_lv = [], {}, {}, {}
    for o in osmium.FileProcessor(str(PBF), osmium.osm.WAY | osmium.osm.NODE):
        t = o.tags
        if o.is_way() and o.id in track:
            track_nodes[o.id] = [n.ref for n in o.nodes]
            track_lv[o.id] = _num(t.get("level")) if t.get("level") else _num(t.get("layer"))
        if not (t.get("railway") == "platform" or t.get("public_transport") == "platform"):
            continue
        if t.get("highway") == "bus_stop" or t.get("bus") == "yes":
            continue
        k = ("w" if o.is_way() else "n", o.id)
        refs = set(member.get(k, ())) | {x.strip() for x in str(t.get("route_ref") or "").split(";") if x.strip()}
        row = dict(kind=k[0], id=o.id, lines=";".join(sorted(refs)), source="member/route_ref" if refs else "",
                   name=t.get("name", ""), level=_num(t.get("level")), layer=_num(t.get("layer")), lat=None, lon=None)
        if o.is_node():
            row.update(lat=o.location.lat, lon=o.location.lon)
        else:
            way_nodes[o.id] = [n.ref for n in o.nodes]
        rows.append(row)
    need = {n for ns in way_nodes.values() for n in ns} | {n for ns in track_nodes.values() for n in ns}
    pos = {}
    for n in osmium.FileProcessor(str(PBF), osmium.osm.NODE):
        if n.id in need:
            pos[n.id] = (n.location.lat, n.location.lon)
    for row in rows:
        if row["kind"] == "w":
            pts = [pos[n] for n in way_nodes[row["id"]] if n in pos]
            if pts:
                row["lat"], row["lon"] = np.mean(pts, axis=0)
    p = pd.DataFrame(rows).dropna(subset=["lat"]).reset_index(drop=True)
    # tracks: lines whose tracks pass within TRACK_M of a platform (metric plane around Paris)
    k = np.cos(np.radians(48.85)) * 111_195.0
    geoms, refs, tlv = [], [], []
    for w, ns in track_nodes.items():
        c = [(pos[n][1] * k, pos[n][0] * 111_195.0) for n in ns if n in pos]
        if len(c) >= 2:
            geoms.append(shapely.LineString(c))
            refs.append(track[w])
            tlv.append(track_lv.get(w))
    tree = shapely.STRtree(geoms)
    pts = shapely.points(p.lon.to_numpy() * k, p.lat.to_numpy() * 111_195.0)
    pi, ti = tree.query(pts, predicate="dwithin", distance=TRACK_M)
    near = collections.defaultdict(set)
    plv = p.level.fillna(p.layer).to_numpy()
    for i, j in zip(pi, ti):
        a, b = plv[i], tlv[j]
        if a == a and b is not None and abs(a - b) > 0.5:
            continue  # a track at another level: a line passing above or below the platform
        near[i] |= refs[j]
    for i, ls in near.items():
        old = set(filter(None, p.at[i, "lines"].split(";")))
        if ls - old:
            p.at[i, "lines"] = ";".join(sorted(old | ls))
            p.at[i, "source"] = (p.at[i, "source"] + "+tracks").lstrip("+")
    return p


def _m(la1, lo1, la2, lo2):
    x = np.radians(lo2 - lo1) * np.cos(np.radians((la1 + la2) / 2))
    return 6_371_000.0 * np.hypot(x, np.radians(la2 - la1))


def _key(s: str) -> str:
    import unicodedata

    s = re.sub(r"[\W_]+", " ", s)  # punctuation (dashes, apostrophes) to spaces before folding accents
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def documented() -> pd.DataFrame:
    """(line, station, depth): metres (+ down) where given, else flights (+ down, - up), with its unit."""
    out = []
    for f in sorted((ROOT / "results" / "depth").glob("line_*.csv")):
        line = f.stem.split("_", 1)[1]
        for r in csv.DictReader(open(f)):
            up = r.get("direction") == "up"
            h = _num(r.get("height_m"))
            if h is not None:
                out.append(dict(line=line, station=r["station"], depth=-h if up else h, unit="m"))
            out.append(dict(line=line, station=r["station"], depth=-float(r["flights_best"]) if up
                            else float(r["flights_best"]), unit="flights"))
    for r in csv.DictReader(open(ROOT / "results" / "depth" / "gpe.csv")):
        d = _num(r["platform_depth_m"])
        if d is not None and "/" not in r["line"]:
            out.append(dict(line=r["line"], station=r["station"], depth=d, unit="m"))
    return pd.DataFrame(out)


def gtfs_points() -> pd.DataFrame:
    """Every stop point's position and name, from the GTFS, and the SGP's Grand Paris Express stations (not in the
    GTFS until they open)."""
    from idf_transit import scenarios

    s = read_gtfs("stops.txt", usecols=["stop_id", "stop_name", "stop_lat", "stop_lon"])
    s = s.assign(lat=s.stop_lat.astype(float), lon=s.stop_lon.astype(float))
    g = scenarios.stations().reset_index().rename(columns={"name": "stop_name"})
    return pd.concat([s[["stop_name", "lat", "lon"]], g[["stop_name", "lat", "lon"]]], ignore_index=True)


def main():
    out = OUTPUTS / "depth"
    out.mkdir(parents=True, exist_ok=True)
    cache = out / "osm_platforms.csv"
    if cache.exists() and "--refresh" not in sys.argv:
        p = pd.read_csv(cache)
    else:
        p = platforms()
        p.to_csv(cache, index=False)
    p = p.dropna(subset=["lat"])
    p["lv"] = p.level.fillna(p.layer)
    print(f"{len(p)} OSM route platforms, {p.lv.notna().mean():.0%} with a level or layer")

    doc = documented()
    s = gtfs_points()
    names = {}
    for r in s.itertuples():
        names.setdefault(_key(r.stop_name), []).append((r.lat, r.lon))
    rows = []
    for d in doc.itertuples():
        pts = names.get(_key(d.station)) or names.get(_key(re.sub(r" \(.*\)", "", d.station)))
        if not pts:
            rows.append(dict(**d._asdict(), osm_levels="", osm_platforms=0, note="no GTFS stop of that name"))
            continue
        la, lo = np.mean(pts, axis=0)
        mine = p[p.lines.astype(str).str.split(";").apply(lambda ls: d.line in ls)]
        near = mine[_m(la, lo, mine.lat.to_numpy(), mine.lon.to_numpy()) < STATION_M]
        lv = sorted(set(near.lv.dropna()))
        rows.append(dict(**d._asdict(), osm_levels=";".join(f"{x:g}" for x in lv), osm_platforms=len(near),
                         note=""))
    t = pd.DataFrame(rows).drop(columns="Index")
    t["osm_level"] = t.osm_levels.apply(lambda s: np.mean([float(x) for x in s.split(";")]) if s else np.nan)

    # within a station: every pair of lines with the same unit, depth order against level order
    checks = []
    for (st, unit), g in t.dropna(subset=["osm_level"]).groupby(["station", "unit"]):
        g = g.sort_values("depth")
        for i in range(len(g)):
            for j in range(i + 1, len(g)):
                a, b = g.iloc[i], g.iloc[j]
                if a.depth == b.depth:
                    continue
                ok = b.osm_level < a.osm_level if b.osm_level != a.osm_level else None
                checks.append(dict(station=st, unit=unit, shallower=f"{a.line} ({a.depth:g})",
                                   deeper=f"{b.line} ({b.depth:g})", osm_shallower=a.osm_levels,
                                   osm_deeper=b.osm_levels, agrees={True: "yes", False: "NO", None: "same level"}[ok]))
    c = pd.DataFrame(checks)
    res = ROOT / "results" / "depth"
    t.to_csv(res / "osm_levels.csv", index=False)
    c.to_csv(res / "osm_level_check.csv", index=False)
    print("\nwithin stations:")
    print(c.to_string(index=False) if len(c) else "  no station with two documented lines and OSM levels")
    g = t[(t.unit == "m") & t.osm_level.notna()]
    if len(g) > 2:
        print(f"\nmetres against OSM level, {len(g)} platforms: Spearman "
              f"{g.depth.rank().corr(g.osm_level.rank()):.2f} (negative = deeper is lower)")
        print(g.sort_values("depth")[["line", "station", "depth", "osm_levels"]].to_string(index=False))
    print(f"\ncoverage: {t.osm_platforms.gt(0).mean():.0%} of documented platforms found in OSM, "
          f"{t.osm_level.notna().mean():.0%} with a level")


if __name__ == "__main__":
    main()
