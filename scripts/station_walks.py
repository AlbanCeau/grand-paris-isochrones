"""Walking times between the platforms of one station, from OpenStreetMap's indoor mapping (prototype, ticket #43).

    uv run python scripts/station_walks.py gare_du_nord [--extract]

1. Extract (once, cached in data/cache/station_walks/<station>.pkl): the walkable ways in the station's box
   (footways, corridors, stairs, escalators, lifts, platforms, streets), with their nodes' positions and levels,
   and the route relations' tracks there (for the platforms' lines).
2. Graph, in two versions: on foot (stairs and escalators) and step-free (lifts and ramps only). Times: flat
   at the model's walking speed, stairs and escalators at their own speeds along their mapped (horizontal)
   length, lifts a fixed wait and ride (SPEEDS: assumptions, to be calibrated against IDFM's declared times).
3. Platforms: OSM platforms, each given the lines whose tracks run beside it at the same height (a tunnel
   track for a platform below ground), then the station's own table (PLATFORMS) where it overrides that.
4. Per line pair: the walk from the middle of one line's platform to the middle of the other's (the SGP's
   convention), the shortest over the lines' platforms, beside IDFM's declared time and PRIM's.
"""

from __future__ import annotations

import argparse
import collections
import heapq
import pickle
import sys

import numpy as np
import pandas as pd

from idf_transit.config import CACHE, OUTPUTS, RAW, WALK_SPEED_M_S

STATIONS = {
    # box (lat min, lat max, lon min, lon max), the IDFM stop names, lines
    "gare_du_nord": {"box": (48.8770, 48.8850, 2.3480, 2.3640), "lines": ["B", "D", "E", "H", "K", "4", "5"]},
    "chatelet": {"box": (48.8560, 48.8645, 2.3400, 2.3530), "lines": ["A", "B", "D", "1", "4", "7", "11", "14"]},
    # a complex of four stations: each line's platforms named by station (the nearest of its stations, IDFM's file)
    "opera": {"box": (48.8685, 48.8780, 2.3230, 2.3370), "lines": ["3", "7", "8", "9", "A", "E"],
              "stations": {"3": ["Opéra", "Havre-Caumartin"], "7": ["Opéra"], "8": ["Opéra"], "9": ["Havre-Caumartin"],
                           "A": ["Auber"], "E": ["Haussmann Saint-Lazare"]}},
}
STATION_M = 150.0  # a platform point belongs to the nearest of its line's stations within this
STAIRS_M_S = 0.6  # along a staircase's mapped length (its horizontal run): ~2 steps a second, up or down
ESCALATOR_M_S = 0.5  # standing on it (0.5 m/s belt), along its mapped run
LIFT_S = 75.0  # wait + ride, per lift used
LEVEL_S = {"steps": 15.0, "escalator": 20.0}  # at least this per level crossed (stairs mapped by a short run)
MARGIN_S = 60.0  # added to the closest-point walk: it absorbs where on the platform one stands (the user, 2026-12-17)
LINK_M = 15.0  # a platform's nodes joined to walkable nodes this close at its level
WALKABLE = {"footway", "pedestrian", "path", "corridor", "steps", "living_street", "residential", "service",
            "unclassified", "tertiary", "secondary", "primary", "elevator", "platform", "cycleway", "track"}
EARTH = 6_371_000.0


def extract(name: str) -> dict:
    """The station box's walkable ways and platforms (node ids, positions, tags) and the route tracks there."""
    import osmium

    a, b, c, d = STATIONS[name]["box"]
    src = str(RAW / "osm" / "ile-de-france-latest.osm.pbf")
    track_lines = collections.defaultdict(set)
    for r in osmium.FileProcessor(src, osmium.osm.RELATION):
        t = r.tags
        if t.get("type") == "route" and t.get("route") in ("train", "subway", "light_rail"):
            ref = t.get("ref") or t.get("name", "?")
            for m in r.members:
                if m.type == "w" and m.role in ("", "forward", "backward"):
                    track_lines[m.ref].add(ref)
    ways, tracks, lifts = [], [], {}
    for o in osmium.FileProcessor(src, osmium.osm.NODE | osmium.osm.WAY).with_locations():
        if o.is_node():
            if o.tags.get("highway") == "elevator" and a <= o.location.lat <= b and c <= o.location.lon <= d:
                lifts[o.id] = dict(o.tags)
            continue
        try:
            nodes = [(n.ref, n.location.lat, n.location.lon) for n in o.nodes]
        except osmium.InvalidLocationError:
            continue
        if not any(a <= la <= b and c <= lo <= d for _, la, lo in nodes):
            continue
        t = dict(o.tags)
        if t.get("railway") in ("rail", "subway", "light_rail") and o.id in track_lines:
            tracks.append({"id": o.id, "nodes": nodes, "tags": t, "lines": sorted(track_lines[o.id])})
        if t.get("highway") in WALKABLE or t.get("railway") == "platform" or t.get("public_transport") == "platform":
            ways.append({"id": o.id, "nodes": nodes, "tags": t})
    return {"ways": ways, "tracks": tracks, "lifts": lifts}


def _m(la1, lo1, la2, lo2) -> float:
    x = np.radians(lo2 - lo1) * np.cos(np.radians((la1 + la2) / 2))
    return float(EARTH * np.hypot(x, np.radians(la2 - la1)))


def graph(data: dict, step_free: bool) -> dict:
    """Adjacency between vertices (node, level): a node on ways at several levels is one vertex per level, so that
    changing level always costs something. A single-level way's nodes are at its level (untagged: 0). A way over
    several levels (stairs, escalators, lifts, ramps) has its own vertices (node, way id), joined at its two ends to
    the levels met there; crossing it costs its mapped run at its speed, never less than LEVEL_S per level crossed
    (stairs mapped short), and a lift LIFT_S. Two levels meeting at one node with no such way between them (a lift
    node, or a mapping shortcut) cost LIFT_S at a lift node, else LEVEL_S["steps"] per level (stairs assumed)."""
    import shapely

    adj = collections.defaultdict(list)
    at = collections.defaultdict(set)  # node -> its levels (single-level ways)
    for w in data["ways"]:
        ls = _levels(w["tags"])
        if len(ls) <= 1:
            for n, _, _ in w["nodes"]:
                at[n].add(next(iter(ls)) if ls else 0.0)

    def link(u, v, sec, both=True):
        adj[u].append((v, sec))
        if both:
            adj[v].append((u, sec))

    for w in data["ways"]:
        t = w["tags"]
        hw = t.get("highway")
        if t.get("access") in ("no", "private") or t.get("foot") == "no":
            continue
        ls = _levels(t)
        lift = hw == "elevator"
        if hw == "steps":
            if step_free:
                continue
            kind = "escalator" if t.get("conveying") else "steps"
            speed = ESCALATOR_M_S if kind == "escalator" else STAIRS_M_S
        else:
            kind, speed = ("lift" if lift else "flat"), WALK_SPEED_M_S
        ns = w["nodes"]
        seg = [_m(la1, lo1, la2, lo2) for (_, la1, lo1), (_, la2, lo2) in zip(ns, ns[1:])]
        run = sum(seg) or 1.0
        span = (max(ls) - min(ls)) if len(ls) > 1 else 0.0
        total = LIFT_S if lift else max(run / speed, span * LEVEL_S.get(kind, 0.0))
        one = t.get("conveying") in ("forward", "backward") or t.get("oneway") == "yes"
        back = t.get("conveying") == "backward"
        if len(ls) <= 1 and not lift:
            lev = next(iter(ls)) if ls else 0.0
            vx = [(n, lev) for n, _, _ in ns]
        elif lift:  # every level reached at the lift's nodes, each pair LIFT_S apart
            stops = sorted({(n, lev) for n, _, _ in ns for lev in at.get(n, ())}, key=str)
            for x_ in range(len(stops)):
                for y_ in range(x_ + 1, len(stops)):
                    link(stops[x_], stops[y_], LIFT_S)
            continue
        else:  # its own vertices, joined to the levels met at its nodes (its ends, mostly)
            vx = [(n, ("w", w["id"])) for n, _, _ in ns]
            for k_, (n, _, _) in enumerate(ns):
                for lev in at.get(n, ()):
                    link(vx[k_], (n, lev), 0.0)
        for k, d in enumerate(seg):
            sec = total * d / run
            if not one or not back:
                adj[vx[k]].append((vx[k + 1], sec))
            if not one or back:
                adj[vx[k + 1]].append((vx[k], sec))
    # several levels at one node with nothing between them: a lift node, or a shortcut in the mapping
    for n, levs in at.items():
        levs = sorted(levs)
        for a_, b_ in zip(levs, levs[1:]):
            sec = LIFT_S if n in data["lifts"] else (b_ - a_) * LEVEL_S["steps"]
            if step_free and n not in data["lifts"]:
                continue
            link((n, a_), (n, b_), sec)
    # platforms mapped as areas or lines often touch no footway: their nodes are joined to the walkable nodes
    # within LINK_M at the same level, at walking speed
    pos = {n: (la, lo) for w in data["ways"] for n, la, lo in w["nodes"]}
    plat = {(n, next(iter(_levels(w["tags"])), 0.0)) for w in data["ways"]
            if w["tags"].get("railway") == "platform" or w["tags"].get("public_transport") == "platform"
            for n, _, _ in w["nodes"]}
    verts = [v for v in list(adj) if not isinstance(v[1], tuple)]
    xy = np.array([pos[v[0]] for v in verts])
    k = np.cos(np.radians(xy[:, 0].mean()))
    pts = shapely.points(xy[:, 1] * k * 111_195, xy[:, 0] * 111_195)
    tree = shapely.STRtree(pts)
    for v in plat:
        p = shapely.Point(pos[v[0]][1] * k * 111_195, pos[v[0]][0] * 111_195)
        for i in tree.query(p, predicate="dwithin", distance=LINK_M):
            u = verts[i]
            if u != v and abs(u[1] - v[1]) < 0.5:
                link(v, u, p.distance(pts[i]) / WALK_SPEED_M_S)
    return adj


def dijkstra(adj, sources: dict) -> dict:
    import itertools

    tie = itertools.count()  # vertices mix levels and way ids: never compared
    dist = dict(sources)
    pq = [(s, next(tie), n) for n, s in sources.items()]
    heapq.heapify(pq)
    while pq:
        s, _, n = heapq.heappop(pq)
        if s > dist.get(n, np.inf):
            continue
        for m, c in adj.get(n, ()):
            if s + c < dist.get(m, np.inf):
                dist[m] = s + c
                heapq.heappush(pq, (s + c, next(tie), m))
    return dist


def level(t: dict) -> float | None:
    for k in ("level", "layer"):
        v = t.get(k)
        if v:
            try:
                return float(str(v).split(";")[0])
            except ValueError:
                pass
    return None


def _levels(t: dict) -> set[float]:
    """A way's levels (``level``, else ``layer``): several for stairs and lifts ("-7;-6;-5")."""
    v = t.get("level") or t.get("layer")
    out = set()
    for x in str(v or "").split(";"):
        try:
            out.add(float(x))
        except ValueError:
            pass
    return out


def node_levels(data: dict) -> dict:
    """Each walkable node's level, from the single-level ways it is on (0 when none says)."""
    lv = {}
    for w in data["ways"]:
        ls = _levels(w["tags"])
        if len(ls) == 1:
            for n, _, _ in w["nodes"]:
                lv.setdefault(n, next(iter(ls)))
    for w in data["ways"]:
        for n, _, _ in w["nodes"]:
            lv.setdefault(n, 0.0)
    return lv


def line_platforms(data: dict, lines: list[str], near_m: float = 10.0) -> pd.DataFrame:
    """Per line: the walkable nodes beside its tracks (within ``near_m``) at the tracks' level (a node with no level
    beside a track with none): its platforms, whether mapped as platforms or as footways along the tracks. Their
    middle: the node nearest the centre of them all."""
    import shapely

    at = collections.defaultdict(set)
    for w in data["ways"]:
        ls = _levels(w["tags"])
        if len(ls) <= 1:
            for n, _, _ in w["nodes"]:
                at[n].add(next(iter(ls)) if ls else 0.0)
    pos = {n: (la, lo) for w in data["ways"] for n, la, lo in w["nodes"]}
    ids = np.array(list(pos))
    xy = np.array([pos[n] for n in ids])
    k = np.cos(np.radians(xy[:, 0].mean()))
    pts = shapely.points(xy[:, 1] * k * 111_195, xy[:, 0] * 111_195)
    tree = shapely.STRtree(pts)
    rows = []
    for line in lines:
        found = set()
        mine = [t for t in data["tracks"] if line in t["lines"]]
        surface = sum(not _levels(t["tags"]) or _levels(t["tags"]) == {0.0} for t in mine) > len(mine) / 2
        for t in mine:
            tl = _levels(t["tags"])
            if surface and tl and tl != {0.0}:
                continue  # a surface line's segment tagged below ground (Gare du Nord: one H track at level -3)
            g = shapely.LineString([(lo * k * 111_195, la * 111_195) for _, la, lo in t["nodes"]])
            for i in tree.query(g, predicate="dwithin", distance=near_m):
                n = ids[i]
                for lev in at.get(n, ()):  # the node's levels, one vertex each (graph)
                    if (not tl and lev == 0) or any(abs(lev - x) < 0.5 for x in tl):
                        found.add((n, lev))
        if not found:
            rows.append({"line": line, "nodes": 0, "mid_node": None})
            continue
        f = np.array([pos[n] for n, _ in found])
        c = f.mean(axis=0)
        mid = min(found, key=lambda v: (pos[v[0]][0] - c[0]) ** 2 + ((pos[v[0]][1] - c[1]) * k) ** 2)
        rows.append({"line": line, "nodes": len(found), "levels": sorted({l for _, l in found}), "mid_node": mid,
                     "lat": pos[mid[0]][0], "lon": pos[mid[0]][1], "node_set": found})
    return pd.DataFrame(rows)


def by_station(p: pd.DataFrame, stations: dict, data: dict) -> pd.DataFrame:
    """Split each line's platform points between its stations (the nearest within STATION_M; the rest, the tunnels
    between them, left out): one row per (line, station), named "line station"."""
    from idf_transit.stations import station_points

    st = station_points((n, l) for l, ns in stations.items() for n in ns)
    pos = {n: (la, lo) for w in data["ways"] for n, la, lo in w["nodes"]}
    rows = []
    for _, r in p.iterrows():
        if not isinstance(r.get("node_set"), set):
            continue
        names = stations.get(r.line, [])
        groups = collections.defaultdict(set)
        for v in r.node_set:
            la, lo = pos[v[0]]
            d = {n: _m(la, lo, *st[(n, r.line)]) for n in names}
            n = min(d, key=d.get)
            if d[n] <= STATION_M:
                groups[n].add(v)
        for n, g in groups.items():
            rows.append({"line": f"{r.line} {n}", "nodes": len(g), "levels": sorted({l for _, l in g}), "node_set": g})
    return pd.DataFrame(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("station", choices=list(STATIONS))
    ap.add_argument("--extract", action="store_true", help="re-read the OSM file")
    a = ap.parse_args()
    cache = CACHE / "station_walks" / f"{a.station}.pkl"
    if a.extract or not cache.exists():
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(pickle.dumps(extract(a.station)))
    data = pickle.loads(cache.read_bytes())
    print(f"{len(data['ways'])} walkable ways, {len(data['tracks'])} route tracks, {len(data['lifts'])} lift nodes")
    lines = STATIONS[a.station]["lines"]
    p = line_platforms(data, lines)
    if "stations" in STATIONS[a.station]:
        p = by_station(p, STATIONS[a.station]["stations"], data)
        lines = p.line.tolist()
    pd.set_option("display.width", 200)
    print(p.drop(columns=[c for c in ("node_set",) if c in p]).to_string(index=False))
    res = {}
    for sf in (False, True):
        adj = graph(data, sf)
        m = pd.DataFrame(np.nan, index=lines, columns=lines)
        for _, r in p.iterrows():
            if not isinstance(r.get("node_set"), set):
                continue
            dist = dijkstra(adj, {n: 0.0 for n in r.node_set})
            for _, q in p.iterrows():
                if q.line != r.line and isinstance(q.get("node_set"), set):
                    m.loc[r.line, q.line] = min((dist.get(n, np.inf) for n in q.node_set), default=np.inf) / 60
        m = m.replace(np.inf, np.nan)
        res["stepfree" if sf else "walk"] = m
        m.to_csv(OUTPUTS / "validation" / f"station_walks_{a.station}_{'stepfree' if sf else 'walk'}.csv")
        print(f"\n{'step-free' if sf else 'on foot (stairs, escalators)'}: closest platform points, walk only, min")
        print(m.round(1).to_string())


if __name__ == "__main__":
    sys.exit(main())
