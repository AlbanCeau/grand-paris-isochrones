"""The foot network around each station, as the model walks it: the street graph of the network's bundle (R5's,
from the OpenStreetMap extract), where each entrance snaps onto it, and the approaches to each entrance.

- the snap: R5's findSplit (``idf_raptor.Snapper``, the bundle's own), the nearest walkable edge within 1600 m,
  as the engine links the entrances (checked against the bundle's stored linkage).
- the approaches: from every street vertex in the 400 m square centred on the entrance, the shortest walk to it
  (Dijkstra on the walkable edges, in the walker's direction, the last bit along the snapped edge and across to
  the entrance). The page draws the union of these paths, coloured by the time left to the entrance at the
  reference pedestrian's speed.

    idf-transit station-access --foot      ->  data/processed/station_access/foot/<slug>.json

Uses the "current" network's bundle for every station, the Grand Paris Express's entrances included: the
scenarios walk the same OpenStreetMap extract.
"""

from __future__ import annotations

import heapq
import json
import logging
import math
from collections import defaultdict
from pathlib import Path

import numpy as np

from .config import PROCESSED, WALK_SPEED_M_S

log = logging.getLogger(__name__)

OUT = PROCESSED / "station_access" / "foot"
ALLOWS_PEDESTRIAN, LINK = 1 << 15, 1 << 14  # R5's EdgeStore flags (streets.rs)
HALF_M = 200.0  # the approaches: from the 400 m square centred on the entrance
AROUND_M = 250.0  # the foot network drawn: the entrances' box and this much around it
GRAPH_M = 900.0  # the graph searched: the entrances' box and this much around it (paths leaving the square)
M_LAT = 111_320.0


def _bundle_dir() -> Path:
    """The current network's bundle, or, until it is rebuilt for a new feed, the newest "current" bundle with
    streets: the street graph comes from OpenStreetMap alone, not from the feed."""
    from . import bundle

    want = bundle.path_for("current")
    if (want / "streets" / "from.npy").exists():
        return want
    have = sorted(want.parent.glob("current-[0-9a-f]*-v*/streets/from.npy"), key=lambda f: f.stat().st_mtime)
    if not have:
        return want
    log.warning("no bundle %s yet: streets from %s", want.name, have[-1].parents[1].name)
    return have[-1].parents[1]


class Streets:
    """The bundle's street arrays, a snapper and a vertex index by cell."""

    def __init__(self, folder: Path):
        import idf_raptor

        ld = lambda k: np.load(folder / "streets" / f"{k}.npy")  # noqa: E731
        st = {k: ld(k) for k in ("from", "to", "lengths_mm", "flags", "fixed_lats", "fixed_lons", "geom_offsets",
                                 "geom")}
        self.snapper = idf_raptor.Snapper(st["fixed_lats"], st["fixed_lons"], st["from"], st["to"],
                                          st["lengths_mm"], st["flags"], st["geom_offsets"], st["geom"])
        self.lat, self.lon = st["fixed_lats"] / 1e7, st["fixed_lons"] / 1e7
        self.frm, self.to, self.mm = st["from"], st["to"], st["lengths_mm"]
        f = st["flags"]
        self.walk_fwd = (f[0::2] & ALLOWS_PEDESTRIAN) != 0
        self.walk_bwd = (f[1::2] & ALLOWS_PEDESTRIAN) != 0
        self.link = ((f[0::2] | f[1::2]) & LINK) != 0
        self.go, self.geom = st["geom_offsets"], st["geom"]
        # edge pairs by their from vertex's 0.01-degree cell
        self.cell = defaultdict(list)
        for i, c in enumerate(zip((self.lat[self.frm] * 100).astype(int), (self.lon[self.frm] * 100).astype(int))):
            self.cell[c].append(i)

    def pairs_in(self, s: float, w: float, n: float, e: float) -> np.ndarray:
        out = [self.cell.get((a, b), []) for a in range(int(s * 100) - 1, int(n * 100) + 2)
               for b in range(int(w * 100) - 1, int(e * 100) + 2)]
        p = np.fromiter((i for x in out for i in x), np.int64)
        la, lo = self.lat[self.frm[p]], self.lon[self.frm[p]]
        la2, lo2 = self.lat[self.to[p]], self.lon[self.to[p]]
        inside = (((la >= s) & (la <= n) & (lo >= w) & (lo <= e)) | ((la2 >= s) & (la2 <= n) & (lo2 >= w) & (lo2 <= e)))
        return p[inside & (self.walk_fwd[p] | self.walk_bwd[p]) & ~self.link[p]]

    def line(self, pair: int) -> list[tuple[float, float]]:
        """The edge pair's geometry, from vertex to to vertex: (lon, lat)."""
        g = self.geom[self.go[pair]:self.go[pair + 1]]
        mid = [(g[k + 1] / 1e7, g[k] / 1e7) for k in range(0, len(g), 2)]
        a, b = self.frm[pair], self.to[pair]
        return [(self.lon[a], self.lat[a]), *mid, (self.lon[b], self.lat[b])]


def _box(pts: list[tuple[float, float]], m: float) -> tuple[float, float, float, float]:
    la = [p[1] for p in pts]
    lo = [p[0] for p in pts]
    dla, dlo = m / M_LAT, m / (M_LAT * math.cos(math.radians(sum(la) / len(la))))
    return min(la) - dla, min(lo) - dlo, max(la) + dla, max(lo) + dlo


def _split_point(line: list[tuple[float, float]], lon: float, lat: float) -> tuple[float, float]:
    """The nearest point of a polyline to (lon, lat), in a local metric frame."""
    kx = math.cos(math.radians(lat))
    best, at = float("inf"), line[0]
    for (x0, y0), (x1, y1) in zip(line, line[1:]):
        ax, ay, bx, by = (x0 - lon) * kx, y0 - lat, (x1 - lon) * kx, y1 - lat
        dx, dy = bx - ax, by - ay
        t = 0.0 if dx == dy == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / (dx * dx + dy * dy)))
        px, py = ax + t * dx, ay + t * dy
        if (d := px * px + py * py) < best:
            best, at = d, (lon + px / kx, lat + py)
    return at


def _points(s: dict) -> list[dict]:
    """The station's access points as the page numbers them: IDFM's entrances (or the platform standing in for
    one), the Grand Paris Express's extra entrances, then its station point (the entrance "à la gare"),
    numbered after them."""
    pts = [{"n": str(i), "name": en["name"], "lon": en["lon"], "lat": en["lat"]}
           for i, en in enumerate(s["entrances"], 1)]
    g = s.get("gpe")
    if g:
        gx = [k for k in g["links"] if k["kind"] == "entrance"]
        pts += [{"n": str(i), "name": k["name"], "lon": k["lon"], "lat": k["lat"]}
                for i, k in enumerate(gx, len(s["entrances"]) + 1)]
        p = g["platforms"][0]
        pts.append({"n": str(len(s["entrances"]) + len(gx) + 1), "name": f"{g['name']} (Grand Paris Express), accès à la gare", "lon": p["lon"],
                    "lat": p["lat"]})
    return pts


def station(st: Streets, s: dict) -> dict:
    pts = _points(s)
    if not pts:
        return {"edges": [], "ents": [], "half_m": HALF_M, "speed": WALK_SPEED_M_S}
    ll = [(p["lon"], p["lat"]) for p in pts]
    graph = st.pairs_in(*_box(ll, GRAPH_M))
    # the walker's graph, reversed: from the entrance outwards
    rev = defaultdict(list)  # vertex -> (vertex the walker came from, mm, pair)
    for p in graph:
        a, b, mm = int(st.frm[p]), int(st.to[p]), int(st.mm[p])
        if st.walk_fwd[p]:
            rev[b].append((a, mm, p))
        if st.walk_bwd[p]:
            rev[a].append((b, mm, p))
    drawn = list(st.pairs_in(*_box(ll, AROUND_M)))
    index = {int(p): i for i, p in enumerate(drawn)}
    lines = [st.line(int(p)) for p in drawn]
    ents = []
    for q in pts:
        sp = st.snapper.find_split(q["lat"], q["lon"], 1600.0)
        e = {"n": q["n"], "name": q["name"], "ll": [round(q["lon"], 6), round(q["lat"], 6)]}
        if sp is None:
            ents.append(e | {"snap": None, "ap": []})
            continue
        pair = sp["edge"] >> 1
        snap = _split_point(st.line(pair), q["lon"], q["lat"])
        dte = sp["distance_to_edge_mm"]
        # Dijkstra from the entrance: the two ends of the snapped edge, then the walker's edges backwards
        dist, pred = {}, {}
        h = [(dte + sp["distance0_mm"], sp["vertex0"], -1, -1), (dte + sp["distance1_mm"], sp["vertex1"], -1, -1)]
        while h:
            d, v, u, p = heapq.heappop(h)
            if v in dist:
                continue
            dist[v], pred[v] = d, (u, p)
            for w, mm, pp in rev.get(v, ()):
                if w not in dist:
                    heapq.heappush(h, (d + mm, w, v, int(pp)))
        kx = M_LAT * math.cos(math.radians(q["lat"]))
        ap = {}
        for v, d in dist.items():
            if abs((st.lon[v] - q["lon"]) * kx) > HALF_M or abs((st.lat[v] - q["lat"]) * M_LAT) > HALF_M:
                continue
            while v in pred and (pp := pred[v][1]) >= 0 and pp not in ap:  # up the tree to the snapped edge
                ap[pp] = dist[v]
                v = pred[v][0]
        for pp in ap:
            if pp not in index:
                index[pp] = len(lines)
                drawn.append(pp)
                lines.append(st.line(pp))
        # the snapped edge itself: the two halves walked to the split point
        line = [(round(x, 6), round(y, 6)) for x, y in st.line(pair)]
        e |= {"snap": [round(snap[0], 6), round(snap[1], 6)], "dte": round(dte / 1000, 1),
              "edge": index.get(pair, -1),
              "ap": sorted([index[pp], round(d / 1000 / WALK_SPEED_M_S)] for pp, d in ap.items())}
        if pair not in index:
            index[pair] = len(lines)
            drawn.append(pair)
            lines.append(line)
            e["edge"] = index[pair]
        if pair not in ap:  # the snapped edge: walked from its far end to the split point
            far = dte + max(sp["distance0_mm"], sp["distance1_mm"])
            e["ap"] = sorted(e["ap"] + [[index[pair], round(far / 1000 / WALK_SPEED_M_S)]])
        ents.append(e)
    return {"edges": [[[round(x, 6), round(y, 6)] for x, y in ln] for ln in lines], "ents": ents,
            "half_m": HALF_M, "speed": WALK_SPEED_M_S}


BOX_M = 60.0  # a works site within this of the Grand Paris Express station point is its box


def works_sites() -> list[tuple]:
    """OpenStreetMap's works sites of stations (landuse or building = construction, tagged for a metro or station,
    or named after one): (shapely polygon, "way" or "relation", OSM id, name)."""
    import osmium
    import shapely

    from .config import SOURCES

    f = osmium.filter.TagFilter(("landuse", "construction"), ("building", "construction"))
    fab = osmium.geom.WKTFactory()
    out = []
    for a in osmium.FileProcessor(str(SOURCES["osm"].path)).with_areas(f).with_filter(f):
        if not a.is_area():
            continue
        t = dict(a.tags)
        txt = " ".join(f"{k}={v}" for k, v in t.items()).lower()
        if not any(w in txt for w in ("subway", "station", "gare", "grand paris", "ligne 1", "gpe", "métro")):
            continue
        try:
            out.append((shapely.from_wkt(fab.create_multipolygon(a)), "way" if a.from_way() else "relation",
                        a.orig_id(), t.get("name")))
        except Exception:  # broken multipolygons
            continue
    return out


def boxes(s: dict, sites: list[tuple]) -> list[dict]:
    """The works sites at a Grand Paris Express station's point (within BOX_M), outer rings in (lon, lat)."""
    from shapely.geometry import Point

    g = s.get("gpe")
    if not g:
        return []
    p = g["platforms"][0]
    at = Point(p["lon"], p["lat"])
    out = []
    for poly, kind, oid, name in sites:
        if poly.distance(at) * M_LAT > BOX_M:
            continue
        rings = [[[round(x, 6), round(y, 6)] for x, y in part.exterior.coords] for part in getattr(poly, "geoms", [poly])]
        out.append({"osm": f"{kind}/{oid}", "name": name, "rings": rings, "inside": poly.contains(at)})
    return out


def compute() -> Path:
    from .station_access import data

    d = data()
    folder = _bundle_dir()
    log.info("foot network from %s", folder.name)
    st = Streets(folder)
    OUT.mkdir(parents=True, exist_ok=True)
    meta = {"bundle": folder.name}
    sites = works_sites()
    for s in d["stations"]:
        r = station(st, s) | meta | {"boxes": boxes(s, sites)}
        (OUT / f"{s['slug']}.json").write_text(json.dumps(r, separators=(",", ":"), ensure_ascii=False))
    log.info("foot network: %d stations in %s", len(d["stations"]), OUT)
    return OUT


def load(slug: str) -> dict | None:
    f = OUT / f"{slug}.json"
    return json.loads(f.read_text()) if f.exists() else None


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    compute()
