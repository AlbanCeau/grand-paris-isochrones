"""Entrance-to-platform walks on OpenStreetMap at every station, and a page to review them by hand (/revue/).

Why (ticket #47): IDFM's entrance pathways are the straight line x 1.2 at 0.94 m/s, without depth, and its journey
planner repeats them. scripts/station_walk.py draws walks by hand for three stations. This runs without a
per-station config, so that it covers the network, and the user reviews each station (user, 2026-12-19: "give me
a way to say yes / no / looks fishy", a few hundred stations by hand).

The walk (compute(), `idf-transit station-review`):
- stations: the stop areas of metro, RER and Transilien lines with IDFM entrance pathways (IDFM's GTFS), in a
  random order (SEED): stopping early still leaves a random sample.
- the network: OSM's walkable ways within R_M of the stop area (streets, footways, corridors, steps, linear
  platforms). A way costs its length at the reference pace (config.WALK_SPEED_M_S). Steps cost their climb only,
  at the access rule's S_PER_M (depth.py): the step count x STEP_M, else the flight's length x STAIR_SLOPE (a usual
  stair, rise over run). Lifts don't count.
- the platforms of a line: OSM's platforms (railway=platform, public_transport=platform) within PLAT_NEAR_M of one
  of IDFM's stop points of the line, on a route relation of the line (role platform) or with the line in
  route_ref, else without a line at all and within UNTAGGED_NEAR_M of the line's stop point.
- the user's rule (2026-12-19): trains are full length and any point of a platform lets one board, so a
  platform's time is to its nearest point: any node within PLATFORM_BUFFER_M of it on a way at its level (the same
  level tag when the platform has one, else no level tag, the same layer and no bridge or tunnel). A train may
  leave from any platform of the line: each platform, and their median.
- the entrance: IDFM's, joined in a straight line at the reference pace to the nearest OSM entrance node within
  SNAP_M, else the nearest node of a street-level way.
- flags for the review: a platform under or over the street reached without a stair (a gap in the mapping), a
  platform not reached, no platform found for the line, an entrance snapped far.

Out: data/processed/station_review/ (index.json, one file per station: the drawing and the walks, git-ignored) and
results/station_review/walks.csv (one row per entrance and line). Verdicts: results/station_review/verdicts.csv,
written by the review page through the local server.
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import heapq
import html
import json
import math
import random
import re
import unicodedata
import zipfile
from collections import defaultdict
from functools import lru_cache

import numpy as np
import pandas as pd

from .config import PROCESSED, RAW, ROOT, SOURCES, WALK_SPEED_M_S
from .depth import S_PER_M

SEED = 20261219
R_M, DRAW_M, SNAP_M, PLATFORM_BUFFER_M = 300, 260, 30, 0.5
PLAT_NEAR_M, UNTAGGED_NEAR_M = 200, 60
STEP_M, STAIR_SLOPE, LEVEL_M, VERTICAL_PENALTY_S = 0.17, 0.58, 5.0, 30.0
OUT = PROCESSED / "station_review"
RESULTS = ROOT / "results" / "station_review"
VERDICTS = RESULTS / "verdicts.csv"
OSM_CACHE = OUT / "osm.json"  # one per set of stations: osm-<hash>.json
CELL = 0.004
EXTRACT_VERSION = "2"  # bump when extract() keeps more: a new cache
GATES = {"turnstile", "full-height_turnstile"}  # fare gates (barrier=*)
WALKABLE = {"footway", "pedestrian", "path", "steps", "corridor", "living_street", "residential", "service",
            "unclassified", "tertiary", "secondary", "primary", "platform", "track", "cycleway"}
KEEP_TAGS = ("highway", "railway", "public_transport", "level", "layer", "bridge", "tunnel", "step_count",
             "est_step_count", "conveying", "route_ref", "ref", "name", "area", "access", "foot", "indoor", "location",
             "incline")
PARAMS = dict(seed=SEED, r_m=R_M, snap_m=SNAP_M, platform_buffer_m=PLATFORM_BUFFER_M, plat_near_m=PLAT_NEAR_M,
              untagged_near_m=UNTAGGED_NEAR_M, step_m=STEP_M, stair_slope=STAIR_SLOPE, level_m=LEVEL_M, vertical_penalty_s=VERTICAL_PENALTY_S, s_per_m=S_PER_M,
              walk=WALK_SPEED_M_S)
VERSION = hashlib.sha1(json.dumps(PARAMS, sort_keys=True).encode()).hexdigest()[:8]


def slug(name: str) -> str:
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


# ---------------------------------------------------------------- inputs

def frame() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """(entrance pathways by station, entrance and line: idfm_s, idfm_m, model_s), (stations), (stop points:
    station, stop, line, lat, lon)."""
    from . import corrections
    src = SOURCES["gtfs"].path
    with zipfile.ZipFile(src) as z:
        g = {f: pd.read_csv(z.open(f), dtype=str) for f in ("stops.txt", "pathways.txt", "routes.txt", "trips.txt")}
    st = g["stops.txt"].set_index("stop_id")
    kind = st.location_type.fillna("0")
    pw = g["pathways.txt"]
    pw = pw[pw.from_stop_id.map(kind).eq("2") & pw.to_stop_id.map(kind).eq("0")]
    ro = g["routes.txt"]
    ro = ro[ro.route_type.isin(["1", "2"])]
    line_of = g["trips.txt"][["trip_id", "route_id"]].merge(ro[["route_id", "route_short_name"]]).set_index(
        "trip_id").route_short_name
    cache = OUT / f"stop-lines-{src.stem}-{int(src.stat().st_mtime)}.parquet"
    if cache.exists():
        sl = pd.read_parquet(cache)
    else:
        seen = []
        with zipfile.ZipFile(src) as z:
            for ch in pd.read_csv(z.open("stop_times.txt"), dtype=str, usecols=["trip_id", "stop_id"],
                                  chunksize=3_000_000):
                ch = ch[ch.stop_id.isin(set(pw.to_stop_id)) & ch.trip_id.isin(line_of.index)]
                seen.append(ch.assign(line=ch.trip_id.map(line_of))[["stop_id", "line"]].drop_duplicates())
        sl = pd.concat(seen).drop_duplicates()
        cache.parent.mkdir(parents=True, exist_ok=True)
        sl.to_parquet(cache)
    p = pw.merge(sl, left_on="to_stop_id", right_on="stop_id")
    p = p.assign(station=p.to_stop_id.map(st.parent_station), idfm_s=p.traversal_time.astype(float),
                 idfm_m=p.length.astype(float))
    with zipfile.ZipFile(corrections.corrected_feed()) as z:  # the model's: the same pathway with the depth
        cp = pd.read_csv(z.open("pathways.txt"), dtype=str)
    p["model_s"] = p.pathway_id.map(dict(zip(cp.pathway_id, cp.traversal_time.astype(float))))
    p = (p.sort_values("idfm_s").groupby(["station", "from_stop_id", "line"], as_index=False)
         .agg(stop=("to_stop_id", "first"), idfm_s=("idfm_s", "first"), idfm_m=("idfm_m", "first"),
              model_s=("model_s", "min")))
    p["entrance"] = p.from_stop_id.map(st.stop_name)
    p["e_lat"] = p.from_stop_id.map(st.stop_lat).astype(float)
    p["e_lon"] = p.from_stop_id.map(st.stop_lon).astype(float)
    stations = pd.DataFrame({"id": sorted(set(p.station))})
    stations["name"] = stations.id.map(st.stop_name)
    stations["lat"] = stations.id.map(st.stop_lat).astype(float)
    stations["lon"] = stations.id.map(st.stop_lon).astype(float)
    sp = sl[sl.stop_id.isin(set(pw.to_stop_id))].rename(columns={"stop_id": "stop"})
    sp = sp.assign(station=sp.stop.map(st.parent_station), lat=sp.stop.map(st.stop_lat).astype(float),
                   lon=sp.stop.map(st.stop_lon).astype(float))
    return p, stations, sp


def extract(stations: pd.DataFrame) -> dict:
    """Nodes and ways around the stations, the entrance nodes, the lines of the platforms (four passes, cached by
    the set of stations)."""
    key = hashlib.sha1((EXTRACT_VERSION + ",".join(sorted(stations.id))).encode()).hexdigest()[:10]
    cache = OSM_CACHE.with_name(f"osm-{key}.json")
    if cache.exists():
        return json.loads(cache.read_text())
    import osmium
    pbf = str(RAW / "osm" / "ile-de-france-latest.osm.pbf")
    cells = {(int(la // CELL) + i, int(lo // CELL) + j) for la, lo in zip(stations.lat, stations.lon)
             for i in range(-2, 3) for j in range(-2, 3)}
    nodes, tagged, ways, plat_lines, points = {}, {}, [], defaultdict(set), {}

    class Nodes(osmium.SimpleHandler):
        def node(self, n):
            if (int(n.location.lat // CELL), int(n.location.lon // CELL)) in cells:
                nodes[n.id] = (round(n.location.lon, 7), round(n.location.lat, 7))
                t = n.tags
                if "entrance" in t or t.get("railway") in ("subway_entrance", "train_station_entrance"):
                    tagged[n.id] = {k: v for k, v in t if k in ("entrance", "railway", "name", "level", "ref")}
                if t.get("barrier") in GATES:
                    points[n.id] = "gate"
                elif t.get("highway") == "elevator":
                    points[n.id] = "lift"

    class Ways(osmium.SimpleHandler):
        def way(self, w):
            t = w.tags
            if (t.get("highway") in WALKABLE or t.get("railway") in ("platform", "rail")
                    or t.get("public_transport") == "platform"):
                refs = [r.ref for r in w.nodes]
                if any(r in nodes for r in refs):
                    ways.append({"id": w.id, "nodes": refs, "tags": {k: v for k, v in t if k in KEEP_TAGS}})

    class Rels(osmium.SimpleHandler):
        def relation(self, r):
            t = r.tags
            if t.get("type") == "route" and t.get("route") in ("train", "subway", "light_rail") and t.get("ref"):
                for m in r.members:
                    if m.type == "w" and m.role.startswith("platform"):
                        plat_lines[m.ref].add(t["ref"])

    Nodes().apply_file(pbf)
    Ways().apply_file(pbf)
    Rels().apply_file(pbf)
    need = {r for w in ways for r in w["nodes"] if r not in nodes}

    class More(osmium.SimpleHandler):
        def node(self, n):
            if n.id in need:
                nodes[n.id] = (round(n.location.lon, 7), round(n.location.lat, 7))

    More().apply_file(pbf)
    d = {"nodes": {str(k): v for k, v in nodes.items()}, "tagged": {str(k): v for k, v in tagged.items()},
         "ways": ways, "plat_lines": {str(k): sorted(v) for k, v in plat_lines.items()},
         "points": {str(k): v for k, v in points.items()}}
    OUT.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(d))
    return d


# ---------------------------------------------------------------- one station

def _levels(t: dict) -> set[float]:
    out = set()
    for x in str(t.get("level", "")).split(";"):
        try:
            out.add(float(x))
        except ValueError:
            pass
    return out


def _kind(t: dict) -> str:
    """How a way is drawn: platform, steps, escalator, bridge (a footbridge), inside (a passage in the station:
    corridor, indoor, tunnel, underground, a level other than 0), foot, road, rail."""
    if t.get("railway") == "platform" or t.get("public_transport") == "platform":
        return "platform"
    if t.get("railway") == "rail":
        return "rail"
    hw = t.get("highway")
    if hw == "steps":
        return "escalator" if t.get("conveying") not in (None, "no") else "steps"
    if t.get("bridge") not in (None, "no") and hw in ("footway", "pedestrian", "path", "corridor"):
        return "bridge"
    inside = (hw == "corridor" or t.get("indoor") not in (None, "no") or t.get("location") in ("underground", "indoor")
              or t.get("tunnel") not in (None, "no") or bool(_levels(t) - {0.0}))
    if inside:
        return "inside"
    return "foot" if hw in ("footway", "pedestrian", "path", "platform", "living_street", "cycleway", "track") else "road"


def _eff_level(t: dict) -> float | str:
    """The level a way is walked at: its level tag (one value), else its layer when it is under or over the street
    (tunnel, bridge, indoor, underground), else 0. "C": a connector between levels (steps, a way with several level
    values such as a ramp), crossed from one end to the other."""
    if t.get("highway") == "steps":
        return "C"
    lv = _levels(t)
    if len(lv) > 1:
        return "C"
    if lv:
        return next(iter(lv))
    lay = t.get("layer", "0")
    off = t.get("tunnel") not in (None, "no") or t.get("bridge") not in (None, "no") or \
        t.get("location") in ("underground", "indoor") or t.get("indoor") not in (None, "no")
    try:
        return float(lay) if off else 0.0
    except ValueError:
        return 0.0


class Station:
    """One station's walk graph, in metres around its stop area (x east, y north). A state is (node, level): ways
    at different levels that share a node (a lift, a gap in the mapping) meet through a vertical link, which costs
    the level difference x LEVEL_M of climb plus VERTICAL_PENALTY_S and is flagged. At an OSM entrance node the street
    meets the building's levels freely: OSM counts levels from each building's own floors."""

    def __init__(self, osm: dict, ways: list[dict], lat: float, lon: float):
        self.kx, self.ky, self.lat, self.lon = 111_320 * math.cos(math.radians(lat)), 110_540, lat, lon
        N = osm["nodes"]
        self.xy = {}
        self.ways = []
        for w in ways:
            q = [(r, N.get(str(r))) for r in w["nodes"]]
            q = [(r, self.m(*c)) for r, c in q if c]
            if len(q) >= 2 and min(math.hypot(*c) for _, c in q) < R_M:
                self.ways.append(w)
                for r, c in q:
                    self.xy[r] = c
        # state -> (state, seconds, metres walked, metres climbed, steps way id | "vertical" | None). A state is
        # (node, level), or (node, way id, "in" | "out") at the end of a connector (steps, a ramp with several level
        # values): one enters it from the node's levels, crosses it, and leaves at its other end.
        self.adj = defaultdict(list)
        self.street = set()
        at = defaultdict(set)  # node -> its numeric levels
        ends = defaultdict(list)  # node -> (way id, the levels the connector serves)
        for w in self.ways:
            t, hw = w["tags"], w["tags"].get("highway")
            linear_platform = t.get("railway") == "platform" and w["nodes"][0] != w["nodes"][-1]
            if (hw not in WALKABLE and not linear_platform) or t.get("access") in ("no", "private") or t.get("foot") == "no":
                continue
            ns = [r for r in w["nodes"] if r in self.xy]
            if len(ns) < 2:
                continue
            lv = _eff_level(t)
            if lv == "C":
                L = sum(math.dist(self.xy[a], self.xy[b]) for a, b in zip(ns, ns[1:]))
                if hw == "steps":
                    h = self.stair_height(t, L)[0]
                    cost, walk, wid = h * S_PER_M, 0.0, w["id"]
                else:  # a ramp: walked
                    h, cost, walk, wid = 0.0, L / WALK_SPEED_M_S, L, None
                for a, b in ((ns[0], ns[-1]), (ns[-1], ns[0])):
                    self.adj[(a, w["id"], "in")].append(((b, w["id"], "out"), cost, walk, h, wid))
                for r in (ns[0], ns[-1]):
                    ends[r].append((w["id"], _levels(t)))
                continue
            if lv == 0.0 and not t.get("level") and _kind(t) in ("foot", "road"):
                self.street.update(ns)
            for a, b in zip(ns, ns[1:]):
                L = math.dist(self.xy[a], self.xy[b])
                self.adj[(a, lv)].append(((b, lv), L / WALK_SPEED_M_S, L, 0.0, None))
                self.adj[(b, lv)].append(((a, lv), L / WALK_SPEED_M_S, L, 0.0, None))
            for r in ns:
                at[r].add(lv)
        for r, es in ends.items():  # into and out of connectors, from and to the node's levels
            for wid, _ in es:
                for x in at[r]:
                    self.adj[(r, x)].append(((r, wid, "in"), 0.0, 0.0, 0.0, None))
                    self.adj[(r, wid, "out")].append(((r, x), 0.0, 0.0, 0.0, None))
                for wid2, _ in es:  # from one connector straight into another (a stair onto an escalator)
                    if wid2 != wid:
                        self.adj[(r, wid, "out")].append(((r, wid2, "in"), 0.0, 0.0, 0.0, None))
        doors = osm["tagged"]
        for r, lvs in at.items():  # levels sharing a node: a lift or a gap in the mapping
            for x in lvs:
                for y in lvs:
                    if x == y:
                        continue
                    if str(r) in doors and 0.0 in (x, y):  # a door: OSM's levels count from the building's own
                        self.adj[(r, x)].append(((r, y), 0.0, 0.0, 0.0, None))  # floor, the street meets any
                        continue
                    h = abs(x - y) * LEVEL_M
                    self.adj[(r, x)].append(((r, y), h * S_PER_M + VERTICAL_PENALTY_S, 0.0, h, "vertical"))
        self.at, self.ends = at, ends

    def m(self, lon, lat):
        return ((lon - self.lon) * self.kx, (lat - self.lat) * self.ky)

    @staticmethod
    def stair_height(t: dict, length: float) -> tuple[float, str]:
        n = t.get("step_count") or t.get("est_step_count")
        if n and n.isdigit():
            return int(n) * STEP_M, f"{n} marches"
        return STAIR_SLOPE * length, "longueur"

    def platforms(self, plat_lines: dict, stops: list[dict]) -> list[dict]:
        """OSM's platforms of the station's lines (see the module's docstring)."""
        out = []
        by_line = defaultdict(list)
        stop_lines = defaultdict(set)  # lines sharing an IDFM stop point share its platforms (L and U at Saint-Cloud)
        for s in stops:
            by_line[s["line"]].append(s["xy"])
            stop_lines[s["stop"]].add(s["line"])
        shares = defaultdict(set)
        for ls in stop_lines.values():
            for x in ls:
                shares[x] |= ls
        for w in self.ways:
            t = w["tags"]
            if _kind(t) != "platform":
                continue
            pts = [self.xy[r] for r in w["nodes"] if r in self.xy]
            if len(pts) < 2:
                continue
            named = set(plat_lines.get(str(w["id"]), [])) | {x.strip() for x in t.get("route_ref", "").split(";") if x.strip()}
            ls = set()
            for line, sps in by_line.items():
                d = min(min(math.dist(a, b) for b in pts) for a in sps)
                if (named & shares[line] and d <= PLAT_NEAR_M) or (not named and d <= UNTAGGED_NEAR_M):
                    ls.add(line)
            if not ls:
                continue
            lv = _eff_level(t)
            lv = 0.0 if lv == "C" else lv
            out.append({"id": w["id"], "lines": sorted(ls), "pts": pts, "closed": w["nodes"][0] == w["nodes"][-1],
                        "level": lv, "level_txt": t.get("level") or (f"layer {t['layer']}" if t.get("layer") else ""),
                        "off_street": lv != 0.0})
        return out

    def targets(self, plat: dict) -> set:
        """The states on the platform, within PLATFORM_BUFFER_M of it: at its level, or the end of a stair (or
        ramp) that serves its level (a platform mapped as an area with no path on it)."""
        from shapely.geometry import LineString, Point, Polygon
        from shapely.prepared import prep
        g = Polygon(plat["pts"]).buffer(PLATFORM_BUFFER_M) if plat["closed"] and len(plat["pts"]) > 3 else \
            LineString(plat["pts"]).buffer(PLATFORM_BUFFER_M)
        pg = prep(g)
        out = set()
        for r in set(self.at) | set(self.ends):
            if not pg.contains(Point(self.xy[r])):
                continue
            if plat["level"] in self.at.get(r, ()):
                out.add((r, plat["level"]))
            for wid, lvs in self.ends.get(r, ()):
                if plat["level"] in lvs:
                    out.add((r, wid, "out"))
        return out

    def snap(self, xy: tuple[float, float], tagged: dict) -> tuple[tuple | None, float, bool]:
        """The entrance's start: the nearest OSM entrance node within SNAP_M, else the nearest street node."""
        best = None
        for r in set(self.at) | set(self.ends):
            if str(r) in tagged:
                d = math.dist(xy, self.xy[r])
                if d <= SNAP_M and (best is None or d < best[1]):
                    best = (r, d, True)
        if best is None:
            for r in (self.street or set(self.at) | set(self.ends)):
                d = math.dist(xy, self.xy[r])
                if best is None or d < best[1]:
                    best = (r, d, False)
        if best is None:
            return None, math.nan, False
        r = best[0]
        lvs = self.at.get(r, set())
        if lvs:
            return (r, 0.0 if 0.0 in lvs else next(iter(lvs))), best[1], best[2]
        return (r, self.ends[r][0][0], "out"), best[1], best[2]  # a stair end: start as if off it

    def dijkstra(self, src: tuple) -> tuple[dict, dict]:
        dist, prev, h = {src: 0.0}, {}, [(0.0, 0, src)]
        k = 0
        while h:
            d, _, u = heapq.heappop(h)
            if d > dist[u]:
                continue
            for v, c, L, hh, wid in self.adj[u]:
                if d + c < dist.get(v, math.inf):
                    dist[v] = d + c
                    prev[v] = (u, L, hh, wid)
                    k += 1
                    heapq.heappush(h, (d + c, k, v))
        return dist, prev


def _station(osm: dict, ways: list[dict], s: dict, rows: pd.DataFrame, stops: pd.DataFrame) -> dict:
    S = Station(osm, ways, s["lat"], s["lon"])
    stop_list = [{"stop": r.stop, "line": r.line, "xy": S.m(r.lon, r.lat)} for r in stops.itertuples()]
    plats = S.platforms(osm["plat_lines"], stop_list)
    tg = [S.targets(p) for p in plats]
    ents = []
    for r in rows.itertuples():
        e_xy = S.m(r.e_lon, r.e_lat)
        src, d0, on_entrance = S.snap(e_xy, osm["tagged"])
        res = []
        if src is not None:
            dist, prev = S.dijkstra(src)
            for k, p in enumerate(plats):
                if r.line not in p["lines"]:
                    continue
                reach = [v for v in tg[k] if v in dist]
                if not reach:
                    res.append({"plat": k, "reached": False})
                    continue
                v = min(reach, key=dist.get)
                path, walk_m, climb_m, stairs, vertical = [v], 0.0, 0.0, [], []
                while path[-1] in prev:
                    u, L, hh, wid = prev[path[-1]]
                    walk_m += L
                    climb_m += hh
                    if wid == "vertical":
                        vertical.append(S.xy[u[0]])
                    elif wid:
                        stairs.append(wid)
                    path.append(u)
                path = path[::-1]
                gates = sum(1 for x in path if osm["points"].get(str(x[0])) == "gate")
                res.append({"plat": k, "reached": True, "s": round(d0 / WALK_SPEED_M_S + dist[v], 1), "gates": gates,
                            "walk_m": round(d0 + walk_m), "climb_m": round(climb_m, 1), "stairs": len(stairs),
                            "vertical": [[round(c, 1) for c in q] for q in vertical],
                            "gap": bool(vertical) or (not stairs and p["off_street"]),
                            "path": [[round(c, 1) for c in S.xy[x[0]]] for x in path]})
        ok = [x["s"] for x in res if x.get("reached")]
        ents.append({"name": r.entrance, "id": r.from_stop_id, "line": r.line, "xy": [round(c, 1) for c in e_xy],
                     "snap": [round(c, 1) for c in S.xy[src[0]]] if src is not None else None,
                     "snap_m": round(d0, 1) if d0 == d0 else None, "on_entrance_node": on_entrance,
                     "idfm_s": r.idfm_s, "idfm_m": r.idfm_m, "model_s": r.model_s, "per": res,
                     "nearest_s": round(min(ok)) if ok else None,
                     "median_s": round(float(np.median(ok))) if ok else None})
    # the drawing
    draw = []
    for w in S.ways:
        q = [S.xy[r] for r in w["nodes"] if r in S.xy]
        if min(math.hypot(*c) for c in q) > DRAW_M:
            continue
        t = w["tags"]
        k = _kind(t)
        item = {"k": k, "p": [[round(a, 1), round(b, 1)] for a, b in q]}
        tip = [t.get("highway") or t.get("railway") or "", t.get("name", "")]
        lv = t.get("level") or (f"layer {t['layer']}" if t.get("layer") and t["layer"] != "0" else "")
        if lv:
            item["lv"] = lv
            tip.append("niveau " + t["level"] if t.get("level") else lv)
        if k in ("steps", "escalator"):
            L = sum(math.dist(a, b) for a, b in zip(q, q[1:]))
            h, how = S.stair_height(t, L)
            item["h"] = round(h, 1)
            tip.append(f"{h:.1f} m ({how})")
        if t.get("indoor"):
            tip.append("indoor=" + t["indoor"])
        if t.get("tunnel"):
            tip.append("tunnel=" + t["tunnel"])
        tip.append(f"way {w['id']}")
        item["t"] = " · ".join(x for x in tip if x)
        draw.append(item)
    return {"id": s["id"], "name": s["name"], "slug": s["slug"], "order": s["order"], "version": VERSION,
            "lines": sorted(set(rows.line)),
            "stops": [{"line": x["line"], "xy": [round(c, 1) for c in x["xy"]]} for x in stop_list],
            "plats": [{"lines": p["lines"], "pts": [[round(a, 1), round(b, 1)] for a, b in p["pts"]],
                       "closed": p["closed"], "lv": p["level_txt"], "off": p["off_street"], "id": p["id"]}
                      for p in plats],
            "ents": ents, "draw": draw,
            "entrance_nodes": [[round(c, 1) for c in S.m(*osm["nodes"][k])] for k in osm["tagged"]
                               if k in osm["nodes"] and math.hypot(*S.m(*osm["nodes"][k])) < DRAW_M],
            "points": [{"k": kind, "xy": [round(c, 1) for c in S.m(*osm["nodes"][k])]} for k, kind in osm["points"].items()
                       if k in osm["nodes"] and math.hypot(*S.m(*osm["nodes"][k])) < DRAW_M]}


def compute(names: list[str] | None = None, metro: int = 0) -> None:
    """Every station's walks (see the module's docstring), or only the stations named and ``metro`` metro stations
    drawn at random (SEED), to tune the review."""
    p, stations, sp = frame()
    if names or metro:
        names = list(names or [])
        missing = set(names) - set(stations.name)
        if missing:
            raise SystemExit(f"not in the frame: {sorted(missing)}")
        metro_lines = {ln for ln in p.line.unique() if re.fullmatch(r"\d+(bis)?", ln)}
        served = p[p.line.isin(metro_lines)].station.unique()
        pool = sorted(set(stations[stations.id.isin(served)].name) - set(names))
        names += random.Random(SEED).sample(pool, metro)
        stations = stations[stations.name.isin(names)].reset_index(drop=True)
    osm = extract(stations)
    N = osm["nodes"]
    idx = defaultdict(list)
    for k, w in enumerate(osm["ways"]):
        for c in {(int(N[str(r)][1] // CELL), int(N[str(r)][0] // CELL)) for r in w["nodes"] if str(r) in N}:
            idx[c].append(k)
    order = list(stations.id)
    random.Random(SEED).shuffle(order)
    rank = {sid: i + 1 for i, sid in enumerate(order)}
    stations["order"] = stations.id.map(rank)
    stations = stations.sort_values("order")
    seen = defaultdict(int)
    slugs = []
    for n in stations.name:
        b = slug(n)
        seen[b] += 1
        slugs.append(b if seen[b] == 1 else f"{b}-{seen[b]}")
    stations["slug"] = slugs
    import shutil
    shutil.rmtree(OUT / "stations", ignore_errors=True)  # a station left from another run is not in the index
    (OUT / "stations").mkdir(parents=True, exist_ok=True)
    rows_out, index = [], []
    for s in stations.to_dict("records"):
        ci, cj = int(s["lat"] // CELL), int(s["lon"] // CELL)
        ks = sorted({k for i in range(-2, 3) for j in range(-2, 3) for k in idx.get((ci + i, cj + j), [])})
        d = _station(osm, [osm["ways"][k] for k in ks], s, p[p.station == s["id"]], sp[sp.station == s["id"]])
        (OUT / "stations" / f"{s['slug']}.json").write_text(json.dumps(d, separators=(",", ":"), ensure_ascii=False))
        flags = _flags(d)
        index.append({"slug": s["slug"], "name": s["name"], "order": s["order"], "lines": d["lines"],
                      "flags": flags})
        for e in d["ents"]:
            rows_out.append({"order": s["order"], "slug": s["slug"], "station": s["name"], "line": e["line"],
                             "entrance": e["name"], "entrance_id": e["id"], "idfm_s": e["idfm_s"],
                             "idfm_m": e["idfm_m"], "model_s": e["model_s"], "nearest_s": e["nearest_s"],
                             "median_s": e["median_s"], "platforms": sum(1 for x in e["per"] if x.get("reached")),
                             "gaps": sum(1 for x in e["per"] if x.get("gap")),
                             "unreached": sum(1 for x in e["per"] if not x.get("reached")), "snap_m": e["snap_m"]})
    (OUT / "index.json").write_text(json.dumps({"version": VERSION, "params": PARAMS, "stations": index},
                                               ensure_ascii=False))
    RESULTS.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows_out).to_csv(RESULTS / "walks.csv", index=False)
    print(f"{len(index)} stations, {len(rows_out)} entrance x line rows, version {VERSION} -> {OUT}")


def _flags(d: dict) -> list[str]:
    f = []
    for line in d["lines"]:
        if not any(line in p["lines"] for p in d["plats"]):
            f.append(f"pas de quai {line}")
    if any(x.get("gap") for e in d["ents"] for x in e["per"]):
        f.append("changement de niveau sans escalier")
    if any(not x.get("reached") for e in d["ents"] for x in e["per"]):
        f.append("quai non atteint")
    if any((e["snap_m"] or 0) > 20 for e in d["ents"]):
        f.append("accès loin du réseau")
    return f


# ---------------------------------------------------------------- the review

@lru_cache(maxsize=1)
def _index(mtime: float) -> dict:
    return json.loads((OUT / "index.json").read_text())


def index() -> dict:
    return _index((OUT / "index.json").stat().st_mtime)


def verdicts() -> dict[str, dict]:
    if not VERDICTS.exists():
        return {}
    with VERDICTS.open(newline="") as f:
        return {r["slug"]: r for r in csv.DictReader(f)}


FIELDS = ["order", "slug", "station", "verdict", "note", "reviewed_at", "version"]


def save_verdict(sl: str, body: bytes) -> bool:
    ix = {s["slug"]: s for s in index()["stations"]}
    if sl not in ix:
        return False
    data = json.loads(body or b"{}")
    v = data.get("verdict")
    allv = verdicts()
    if v in ("", None):  # cleared
        allv.pop(sl, None)
    elif v in ("oui", "non", "douteux"):
        allv[sl] = {"order": ix[sl]["order"], "slug": sl, "station": ix[sl]["name"], "verdict": v,
                    "note": (data.get("note") or "").strip(), "version": index()["version"],
                    "reviewed_at": dt.datetime.now().isoformat(timespec="seconds")}
    else:
        return False
    RESULTS.mkdir(parents=True, exist_ok=True)
    tmp = VERDICTS.with_suffix(".tmp")
    with tmp.open("w", newline="") as f:
        w = csv.DictWriter(f, FIELDS)
        w.writeheader()
        for r in sorted(allv.values(), key=lambda r: int(r["order"])):
            w.writerow({k: r.get(k, "") for k in FIELDS})
    tmp.replace(VERDICTS)
    return True


CSS = """body{font:14px/1.4 system-ui,sans-serif;margin:0;color:#222;background:#fafaf8}
main{padding:10px 16px} h1{font-size:20px;margin:4px 0} a{color:#1565c0}
.top{display:flex;gap:14px;align-items:center;flex-wrap:wrap}
.btn{border:1px solid #bbb;border-radius:6px;padding:5px 10px;background:#fff;cursor:pointer;font:inherit}
.btn.oui{border-color:#2e7d32}.btn.non{border-color:#c62828}.btn.douteux{border-color:#ef6c00}
.btn.on.oui{background:#2e7d32;color:#fff}.btn.on.non{background:#c62828;color:#fff}.btn.on.douteux{background:#ef6c00;color:#fff}
.lay{display:flex;gap:12px;margin-top:8px} #map{flex:1 1 60%;height:calc(100vh - 120px);background:#fff;border:1px solid #ddd;cursor:grab}
.side{flex:1 1 40%;max-width:620px;overflow:auto;height:calc(100vh - 120px)}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums;font-size:13px}
td,th{padding:3px 5px;border-bottom:1px solid #eee;text-align:left;vertical-align:top}
tr.e{cursor:pointer} tr.e:hover,tr.on{background:#fff3c4}
.flag{display:inline-block;background:#fde0dc;color:#a00;border-radius:4px;padding:0 5px;margin:1px;font-size:12px}
.k{display:inline-block;min-width:16px;height:16px;border-radius:8px;background:#000;color:#fff;text-align:center;font-size:11px;line-height:16px;font-weight:700;padding:0 2px}
.leg span{margin-right:10px;white-space:nowrap} .leg i{display:inline-block;width:18px;height:4px;vertical-align:middle;margin-right:3px}
textarea{width:100%;font:inherit} .muted{color:#777} .gap{color:#a00}
"""

KIND_STYLE = {  # colour, width in screen pixels
    "road": ("#e2e2e2", 2), "foot": ("#9fc9c3", 1.5), "rail": ("#b5b5b5", 1), "inside": ("#8e24aa", 3.5),
    "bridge": ("#8d6e63", 3.5), "steps": ("#d32f2f", 4.5), "escalator": ("#f57c00", 4.5)}


def _review_page(d: dict, n: int, prev: str | None, nxt: str | None, verdict: dict | None) -> str:
    e = html.escape
    v = (verdict or {}).get("verdict", "")
    note = (verdict or {}).get("note", "")
    flags = "".join(f'<span class="flag">{e(f)}</span>' for f in _flags(d))
    data = json.dumps({"st": d, "kinds": KIND_STYLE}, separators=(",", ":"), ensure_ascii=False).replace("</", "<\\/")
    return f"""<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8"><title>{e(d['name'])} : revue</title>
<style>{CSS}</style></head><body><main>
<div class="top"><a href="/revue/">← liste</a><span class="muted">{d['order']} / {n}</span>
<h1>{e(d['name'])}</h1><span>{" ".join(e(x) for x in d["lines"])}</span>{flags}
<span>
<button class="btn oui{' on' if v == 'oui' else ''}" data-v="oui">Oui (y)</button>
<button class="btn non{' on' if v == 'non' else ''}" data-v="non">Non (n)</button>
<button class="btn douteux{' on' if v == 'douteux' else ''}" data-v="douteux">Douteux (f)</button>
<button class="btn" data-v="">Effacer</button></span>
{f'<a href="/revue/{prev}">← (p)</a>' if prev else ''} {f'<a href="/revue/{nxt}">suivante (→)</a>' if nxt else ''}
<span id="saved" class="muted"></span></div>
<div class="lay"><svg id="map"></svg><div class="side">
<div class="leg"><span><i style="background:#9fc9c3"></i>trottoir, chemin</span><span><i style="background:#8e24aa"></i>passage dans la gare (couloir, souterrain)</span>
<span><i style="background:#8d6e63"></i>passerelle</span><span><i style="background:#d32f2f"></i>escalier</span><span><i style="background:#f57c00"></i>escalier mécanique</span>
<span><i style="background:#a5d6a7"></i>quai</span><span><i style="background:#1565c0"></i>chemin de l'accès</span>
<span>■ point d'arrêt IDFM</span><span>▲ entrée OSM</span><span style="background:#fdd835;border:1px solid #000;padding:0 4px">|||</span> valideurs
<span>Ⓐ ascenseur</span>
<label><input type="checkbox" id="lv" checked> niveaux et hauteurs</label></div>
<table id="t"></table>
<p class="muted">Temps : la marche au pas de référence ({WALK_SPEED_M_S} m/s) et la montée des escaliers ({S_PER_M:g} s/m :
le nombre de marches × {STEP_M} m, sinon la longueur × {STAIR_SLOPE}). Distance : mètres marchés, ↕ mètres montés ou descendus.
En rouge : un changement de niveau sans escalier (un ascenseur ou un trou dans la carte, ✕ sur la carte),
compté {LEVEL_M:g} m par niveau et {VERTICAL_PENALTY_S:g} s de plus : un escalier passe avant.</p>
<textarea id="note" rows="3" placeholder="Note (c pour écrire, Échap pour sortir)">{e(note)}</textarea>
</div></div></main>
<script>const D = {data}, NEXT = {json.dumps(nxt)}, PREV = {json.dumps(prev)}, SLUG = {json.dumps(d['slug'])};
{REVIEW_JS}</script></body></html>"""


REVIEW_JS = r"""
const S = D.st, svg = document.getElementById("map"), NS = "http://www.w3.org/2000/svg";
const el = (t, a, p = svg) => { const e = document.createElementNS(NS, t); for (const k in a) e.setAttribute(k, a[k]); p.appendChild(e); return e; };
const pl = ps => ps.map(p => p[0].toFixed(1) + "," + (-p[1]).toFixed(1)).join(" ");
const mmss = s => s == null || !isFinite(s) ? "—" : Math.floor(s / 60) + ":" + String(Math.round(s % 60)).padStart(2, "0");
const root = el("g", {});
const gBg = el("g", {}, root), gPl = el("g", {}, root), gIn = el("g", {}, root), gSt = el("g", {}, root),
  gPath = el("g", {}, root), gLv = el("g", {}, root), gTop = el("g", {}, root);
// lines keep their width on screen; labels and markers keep their size (pins: drawn in pixels around a point)
const pins = [];
const pin = (x, y, parent) => { const g = el("g", {}, parent); pins.push([g, x, y]); return g; };
const label = (x, y, txt, color, parent, size = 11, bold = false, dx = 6, dy = -6) => {
  const g = pin(x, y, parent);
  const t = el("text", {x: dx, y: dy, "font-size": size, fill: color, "font-weight": bold ? 700 : 400,
    stroke: "#fff", "stroke-width": 3, "paint-order": "stroke", "stroke-linejoin": "round"}, g);
  t.textContent = txt; return g; };
const line = (pts, color, w, parent, extra = {}) => el("polyline", Object.assign({points: pl(pts), fill: "none", stroke: color,
  "stroke-width": w, "vector-effect": "non-scaling-stroke", "stroke-linecap": "round", "stroke-linejoin": "round"}, extra), parent);
const placed = [];
for (const w of S.draw) { const [c, wd] = D.kinds[w.k] || ["#ccc", 1];
  if (w.k === "platform") continue;
  const stair = w.k === "steps" || w.k === "escalator", inside = w.k === "inside" || w.k === "bridge";
  const p = line(w.p, c, wd, stair ? gSt : inside ? gIn : gBg);
  el("title", {}, p).textContent = w.t;
  const lv = w.lv && w.lv !== "0" ? "n" + w.lv : "";  // level 0 goes without saying
  if ((stair || inside) && (lv || w.h != null)) { const m = w.p[Math.floor(w.p.length / 2)];
    const txt = [lv, w.h != null ? "↕" + w.h.toFixed(1) + " m" : ""].filter(Boolean).join(" ");
    if (stair || !placed.some(([x, y, s]) => s === txt && Math.hypot(x - m[0], y - m[1]) < 15)) {  // one level label per spot
      placed.push([m[0], m[1], txt]); label(m[0], m[1], txt, stair ? "#b71c1c" : "#6a1b9a", gLv, 10); } } }
S.plats.forEach((p, i) => {
  const e = p.closed ? el("polygon", {points: pl(p.pts), fill: "#c8e6c9", stroke: "#66bb6a", "stroke-width": 1.5,
      "vector-effect": "non-scaling-stroke"}, gPl) : line(p.pts, "#a5d6a7", 8, gPl);
  el("title", {}, e).textContent = `quai ${p.lines.join(", ")} · ${p.lv || "niveau non dit"} · way ${p.id}`;
  const m = p.pts[Math.floor(p.pts.length / 2)];
  label(m[0], m[1], "Q" + (i + 1) + (p.lv && p.lv !== "0" ? " n" + p.lv : ""), "#2e7d32", gLv, 12, true, -8, 4); });
for (const s of S.stops) { const g = pin(s.xy[0], s.xy[1], gTop);
  el("rect", {x: -4, y: -4, width: 8, height: 8, fill: "#000"}, g);
  const t = el("text", {x: 6, y: 4, "font-size": 10, stroke: "#fff", "stroke-width": 3, "paint-order": "stroke"}, g); t.textContent = s.line; }
for (const q of S.entrance_nodes) el("path", {d: "M0 -5l4.5 8h-9z", fill: "#616161"}, pin(q[0], q[1], gTop));
for (const q of S.points) { const g = pin(q.xy[0], q.xy[1], gTop);
  if (q.k === "gate") { el("rect", {x: -7, y: -3, width: 14, height: 6, rx: 1, fill: "#fdd835", stroke: "#000", "stroke-width": 1.2}, g);
    el("path", {d: "M-3 -3v6M0 -3v6M3 -3v6", stroke: "#000", "stroke-width": 1}, g); el("title", {}, g).textContent = "valideurs (barrier=turnstile)"; }
  else { el("rect", {x: -5, y: -5, width: 10, height: 10, fill: "#fff", stroke: "#37474f", "stroke-width": 1.5}, g);
    const t = el("text", {y: 3.5, "font-size": 9, "text-anchor": "middle", "font-weight": 700, fill: "#37474f"}, g); t.textContent = "A";
    el("title", {}, g).textContent = "ascenseur"; } }
// one marker and one row per entrance (the walks are by entrance and line: L and U through the same door)
const G = [];
for (const e of S.ents) { let g = G.find(x => x.id === e.id); if (!g) G.push(g = Object.assign({}, e, {rows: []})); g.rows.push(e); }
G.forEach((e, i) => {
  if (e.snap) line([e.xy, e.snap], "#000", 1.2, gTop, {"stroke-dasharray": "3 3"});
  const g = pin(e.xy[0], e.xy[1], gTop); g.style.cursor = "pointer"; g.onclick = () => pick(i);
  el("circle", {r: 8, fill: "#000", stroke: "#fff", "stroke-width": 1.5}, g);
  const t = el("text", {y: 4, "font-size": 11, "text-anchor": "middle", fill: "#fff", "font-weight": 700}, g); t.textContent = i + 1; });
// view: fit the paths, entrances and stops; wheel zoom, drag pan
const pts = S.ents.flatMap(e => [e.xy, ...e.per.flatMap(x => x.path || [])]).concat(S.stops.map(s => s.xy));
let x0 = Math.min(...pts.map(p => p[0])) - 40, x1 = Math.max(...pts.map(p => p[0])) + 40;
let y0 = Math.min(...pts.map(p => p[1])) - 40, y1 = Math.max(...pts.map(p => p[1])) + 40;
if (!isFinite(x0)) { x0 = -150; x1 = 150; y0 = -150; y1 = 150; }
let vb = [x0, -y1, x1 - x0, y1 - y0];
const scale = () => { const r = svg.getBoundingClientRect(); return Math.min(r.width / vb[2], r.height / vb[3]); };
const setVb = () => { svg.setAttribute("viewBox", vb.join(" ")); const k = 1 / scale();
  for (const [g, x, y] of pins) g.setAttribute("transform", `translate(${x} ${-y}) scale(${k})`); };
setVb(); addEventListener("resize", setVb);
svg.addEventListener("wheel", ev => { ev.preventDefault(); const r = svg.getBoundingClientRect();
  const s = scale(), f = ev.deltaY > 0 ? 1.075 : 1 / 1.075;
  const ox = vb[0] + (ev.clientX - r.left - (r.width - vb[2] * s) / 2) / s, oy = vb[1] + (ev.clientY - r.top - (r.height - vb[3] * s) / 2) / s;
  vb = [ox - (ox - vb[0]) * f, oy - (oy - vb[1]) * f, vb[2] * f, vb[3] * f]; setVb(); }, {passive: false});
let drag = null;
svg.addEventListener("mousedown", ev => { drag = [ev.clientX, ev.clientY, vb[0], vb[1]]; svg.style.cursor = "grabbing"; });
addEventListener("mouseup", () => { drag = null; svg.style.cursor = "grab"; });
addEventListener("mousemove", ev => { if (!drag) return; const s = scale();
  vb[0] = drag[2] - (ev.clientX - drag[0]) / s; vb[1] = drag[3] - (ev.clientY - drag[1]) / s; setVb(); });
document.getElementById("lv").onchange = ev => gLv.style.display = ev.target.checked ? "" : "none";
// the table
const T = document.getElementById("t");
T.innerHTML = "<tr><th>Accès</th><th>Ligne</th><th>IDFM</th><th>Modèle</th><th>Marche par quai</th><th>Méd.</th></tr>";
const perHtml = e => e.per.map(x => !x.reached ? `Q${x.plat + 1} <span class="gap">non atteint</span>` :
    `<span class="${x.gap ? "gap" : ""}">Q${x.plat + 1} <b>${mmss(x.s)}</b> · ${x.walk_m} m · ↕${x.climb_m} m · ${x.stairs} esc.` +
    ` · ${x.gates ? x.gates + " valideur" + (x.gates > 1 ? "s" : "") : '<span class="gap">sans valideur</span>'}` +
    (x.vertical.length ? ` · ${x.vertical.length} sans escalier` : "") + "</span>").join("<br>") || '<span class="gap">aucun quai</span>';
// a value the entrance's lines share is written once, else line by line
const byLine = (rows, f) => { const v = rows.map(f); return v.every(x => x === v[0]) ? v[0] :
  rows.map((r, k) => `<span class="muted">${r.line}</span> ${v[k]}`).join("<br>"); };
G.forEach((e, i) => { const r = T.insertRow(); r.className = "e"; r.onclick = () => pick(i);
  r.innerHTML = `<td><span class="k">${i + 1}</span> ${e.name}<br><span class="muted">${e.snap_m == null ? "pas de réseau" : e.snap_m + " m jusqu'au réseau" + (e.on_entrance_node ? " (entrée OSM)" : "")}</span></td>` +
    `<td>${e.rows.map(x => x.line).join(", ")}</td>` +
    `<td>${byLine(e.rows, x => mmss(x.idfm_s) + '<br><span class="muted">' + Math.round(x.idfm_m) + " m</span>")}</td>` +
    `<td>${byLine(e.rows, x => mmss(x.model_s))}</td><td>${byLine(e.rows, perHtml)}</td>` +
    `<td><b>${byLine(e.rows, x => mmss(x.median_s))}</b></td>`; });
function pick(i) {
  for (let k = pins.length - 1; k >= 0; k--) if (pins[k][0].parentNode === gPath) pins.splice(k, 1);
  gPath.innerHTML = ""; [...T.rows].slice(1).forEach((r, k) => r.classList.toggle("on", k === i));
  const seen = new Set();
  for (const x of G[i].rows.flatMap(r => r.per)) if (x.path && !seen.has(x.plat) && seen.add(x.plat)) {
    line(x.path, x.gap ? "#c62828" : "#1565c0", 3, gPath, {opacity: .8, "stroke-dasharray": "7 4"});
    for (const q of x.vertical) el("path", {d: "M-6 -6l12 12m0 -12l-12 12", stroke: "#c62828", "stroke-width": 2.5}, pin(q[0], q[1], gPath));
    const m = x.path[x.path.length - 1]; const g = pin(m[0], m[1], gPath);
    el("circle", {r: 4, fill: "#1565c0", stroke: "#fff", "stroke-width": 1.5}, g);
    const t = el("text", {x: 7, y: -7, "font-size": 12, fill: "#0d47a1", "font-weight": 700, stroke: "#fff", "stroke-width": 3,
      "paint-order": "stroke"}, g); t.textContent = `Q${x.plat + 1} ${mmss(x.s)}`; }
  setVb(); }
if (G.length) pick(0);
// verdicts
const note = document.getElementById("note");
async function save(v, go) { const r = await fetch("/revue/" + SLUG, {method: "POST", body: JSON.stringify({verdict: v, note: note.value})});
  document.getElementById("saved").textContent = r.ok ? (v ? "enregistré : " + v : "effacé") : "erreur d'enregistrement";
  document.querySelectorAll(".btn[data-v]").forEach(b => b.classList.toggle("on", !!v && b.dataset.v === v));
  if (r.ok && go && NEXT) location.href = "/revue/" + NEXT; }
document.querySelectorAll(".btn[data-v]").forEach(b => b.onclick = () => save(b.dataset.v, !!b.dataset.v));
addEventListener("keydown", ev => { if (ev.target === note) { if (ev.key === "Escape") note.blur(); return; }
  const k = ev.key.toLowerCase();
  if (k === "y") save("oui", true); else if (k === "n") save("non", true); else if (k === "f") save("douteux", true);
  else if (k === "arrowright" && NEXT) location.href = "/revue/" + NEXT; else if (k === "p" && PREV) location.href = "/revue/" + PREV;
  else if (k === "c") { ev.preventDefault(); note.focus(); }
  else if (/^[1-9]$/.test(k) && G[+k - 1]) pick(+k - 1); });
"""


def _list_page() -> str:
    ix = index()
    vs = verdicts()
    e = html.escape
    st = ix["stations"]
    counts = defaultdict(int)
    for v in vs.values():
        counts[v["verdict"]] += 1
    nxt = next((s["slug"] for s in st if s["slug"] not in vs), None)
    rows = "".join(
        f'<tr><td>{s["order"]}</td><td><a href="/revue/{s["slug"]}">{e(s["name"])}</a></td><td>{" ".join(map(e, s["lines"]))}</td>'
        f'<td>{"".join(f"<span class=flag>{e(f)}</span>" for f in s["flags"])}</td>'
        f'<td>{e(vs.get(s["slug"], {}).get("verdict", ""))}</td><td>{e(vs.get(s["slug"], {}).get("note", ""))}</td></tr>'
        for s in st)
    return f"""<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8"><title>Revue des accès</title><style>{CSS}</style></head>
<body><main><h1>Revue des accès : de l'entrée au quai</h1>
<p>{len(vs)} / {len(st)} gares revues · oui {counts['oui']} · non {counts['non']} · douteux {counts['douteux']} ·
version des marches {e(ix['version'])}. Ordre tiré au hasard : s'arrêter en route laisse un échantillon au hasard.</p>
<p>{f'<a class="btn" href="/revue/{nxt}">Continuer : {e(next(s["name"] for s in st if s["slug"] == nxt))}</a>' if nxt else 'Tout est revu.'}</p>
<p class="muted">Touches sur une gare : y oui, n non, f douteux (enregistre et passe à la suivante), → suivante, p précédente,
c écrire une note, 1-9 choisir un accès.</p>
<table><tr><th>#</th><th>Gare</th><th>Lignes</th><th>Signaux</th><th>Avis</th><th>Note</th></tr>{rows}</table></main></body></html>"""


def serve(path: str, method: str = "GET", body: bytes = b"") -> tuple[int, bytes, str]:
    """The local server's answer under /revue: status, body, content type (a redirect's body: its location)."""
    if not (OUT / "index.json").exists():
        return 503, "Lancer d'abord : idf-transit station-review".encode(), "text/plain; charset=utf-8"
    parts = [x for x in path.split("/") if x]
    if method == "POST":
        ok = len(parts) == 2 and save_verdict(parts[1], body)
        return (204 if ok else 400), b"", ""
    if path == "/revue":
        return 308, b"/revue/", ""
    if len(parts) == 1:
        return 200, _list_page().encode(), "text/html; charset=utf-8"
    st = index()["stations"]
    i = next((k for k, s in enumerate(st) if s["slug"] == parts[1]), None)
    if i is None:
        return 404, b"", ""
    d = json.loads((OUT / "stations" / f"{parts[1]}.json").read_text())
    vs = verdicts()
    prev = st[i - 1]["slug"] if i > 0 else None
    nxt = next((s["slug"] for s in st[i + 1:] if s["slug"] not in vs), None) or (st[i + 1]["slug"] if i + 1 < len(st) else None)
    return 200, _review_page(d, len(st), prev, nxt, vs.get(parts[1])).encode(), "text/html; charset=utf-8"
