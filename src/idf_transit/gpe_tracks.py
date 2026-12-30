"""The Grand Paris Express lines along their real alignments, for display only
(ticket #19): the scenarios route on run times, not on geometry.

Sources, the best available for each pair of consecutive stations:
- the SGP's official centre line of L15 South (data.gouv.fr, 2017, KML;
  ``data/raw/gpe/l15s_trace``);
- OpenStreetMap: GPE ways in service, under construction or proposed
  (``railway=subway|construction|proposed`` named after lines 15-18 or the
  GPE), and unnamed metro works (``construction=subway``).
The ways form a graph (shared nodes; ends within ``JOIN_M`` of each other
joined, mapping gaps), and each pair of stations is joined by its shortest
path. No interpolation: where no source connects the two stations plausibly
(a station more than ``SNAP_M`` from any way, or a path longer than ``DETOUR``
times the straight line), the segment stays straight and is marked so
(``source: "straight"``).
"""

from __future__ import annotations

import json
import logging
import re
from functools import lru_cache
from pathlib import Path

import numpy as np

from .config import PROCESSED, SOURCES

log = logging.getLogger(__name__)

VERSION = 1  # bump when the rules change (the cached geometry is rebuilt)
KML = Path(__file__).resolve().parents[2] / "data" / "raw" / "gpe" / "l15s_trace" / "GPE_Ligne_L15Sud_2017-04_01.kml"
CACHE_FILE = PROCESSED / "scenarios" / f"gpe_tracks-v{VERSION}.json"
SNAP_M = 400.0  # a station's farthest distance to a way it is taken to be on
JOIN_M = 40.0  # way ends this close are joined (gaps in the mapping)
DETOUR = 1.5  # longest path accepted, relative to the straight line
STEP_M = 50.0  # ways get a vertex at least this often (stations attach to the nearest ones)
ATTACH_COST = 4.0  # a station's link to the track costs this many times its length: the path joins the
# track at its nearest point rather than cutting a corner, unless that way leads nowhere near the next station
GPE_NAME = re.compile(r"(ligne|line|métro|metro)\s*1[5-8]|grand paris express|^1[5-8]$", re.IGNORECASE)


def _to_m():
    import pyproj

    return pyproj.Transformer.from_crs(4326, 2154, always_xy=True)  # Lambert 93, metres


KML_URL = ("https://static.data.gouv.fr/resources/ligne-15-sud-trace-et-localisation-des-gares/"
           "20170412-134341/GPE_Ligne_L15Sud_2017-04_01.kml")


def ensure_kml() -> Path | None:
    """The SGP's L15 South centre line, downloaded once (data.gouv.fr); None if unavailable."""
    if not KML.exists():
        import requests

        try:
            r = requests.get(KML_URL, timeout=60)
            r.raise_for_status()
        except requests.RequestException as e:
            log.warning("L15 South alignment not downloaded (%s): OSM only", e)
            return None
        KML.parent.mkdir(parents=True, exist_ok=True)
        KML.write_bytes(r.content)
    return KML


def kml_lines(path: Path = KML) -> list[list[tuple[float, float]]]:
    """The 'Axe ligne' line strings of an SGP KML file, (lon, lat)."""
    s = path.read_text()
    out = []
    for p in re.findall(r"<Placemark.*?</Placemark>", s, re.DOTALL):
        if ">Axe ligne<" not in p:
            continue  # depot links, tail tracks
        for c in re.findall(r"<coordinates>(.*?)</coordinates>", p, re.DOTALL):
            out.append([tuple(map(float, xy.split(",")[:2])) for xy in c.split()])
    return out


def is_gpe_way(tags) -> bool:
    """Whether an OSM way is GPE track (``tags``: a mapping)."""
    r = tags.get("railway")
    text = " ".join(tags.get(k, "") for k in ("name", "ref", "construction:name", "proposed:name")).strip()
    if r in ("subway", "construction", "proposed") and GPE_NAME.search(text):
        return True
    # unnamed metro works: the GPE's (other metro extensions are named)
    return r == "construction" and tags.get("construction") == "subway" and not text


def osm_ways() -> list[dict]:
    """GPE ways of the OSM extract: id, tags, node ids, (lon, lat) points."""
    import osmium

    out = []
    fp = osmium.FileProcessor(str(SOURCES["osm"].path)).with_locations().with_filter(osmium.filter.KeyFilter("railway"))
    for w in fp:
        if not w.is_way() or not is_gpe_way(w.tags):
            continue
        try:
            out.append({"id": w.id, "name": w.tags.get("name", ""), "nodes": [n.ref for n in w.nodes],
                        "pts": [(n.lon, n.lat) for n in w.nodes]})
        except osmium.InvalidLocationError:
            continue
    return out


class Graph:
    """Track graph in metres (Lambert 93): vertices with (lon, lat), edges by length."""

    def __init__(self, lines: list[list[tuple[float, float]]], node_ids: list[list[int]] | None = None):
        from scipy.spatial import cKDTree

        to_m = _to_m()
        key, lonlat, edges = {}, [], []

        def vertex(k, ll):
            if k not in key:
                key[k] = len(lonlat)
                lonlat.append(ll)
            return key[k]

        for i, pts in enumerate(lines):
            ids = node_ids[i] if node_ids else [None] * len(pts)
            vs = [vertex(("osm", n) if n is not None else ("line", i, j), p) for j, (n, p) in enumerate(zip(ids, pts))]
            for j, (u, v) in enumerate(zip(vs, vs[1:])):  # long edges split, so stations find a vertex nearby
                (x0, y0), (x1, y1) = to_m.transform(*pts[j]), to_m.transform(*pts[j + 1])
                k = int(np.hypot(x1 - x0, y1 - y0) // STEP_M)
                prev = u
                for m in range(1, k + 1):
                    f = m / (k + 1)
                    mid = vertex(("mid", i, j, m), (pts[j][0] + f * (pts[j + 1][0] - pts[j][0]),
                                                    pts[j][1] + f * (pts[j + 1][1] - pts[j][1])))
                    edges.append((prev, mid))
                    prev = mid
                edges.append((prev, v))
        self.lonlat = np.array(lonlat, float)
        self.xy = np.column_stack(to_m.transform(self.lonlat[:, 0], self.lonlat[:, 1]))
        # join line ends to any vertex within JOIN_M (mapping gaps, the KML line meeting OSM ways)
        tree = cKDTree(self.xy)
        deg = np.bincount(np.array(edges).ravel(), minlength=len(lonlat)) if edges else np.zeros(len(lonlat), int)
        for v in np.flatnonzero(deg == 1):
            for u in tree.query_ball_point(self.xy[v], JOIN_M):
                if u != v:
                    edges.append((v, u))
        self.edges = np.array(edges, np.int64).reshape(-1, 2)
        self.tree = tree

    def path(self, a_lonlat, b_lonlat) -> tuple[list[tuple[float, float]], float] | None:
        """Shortest path between the vertices nearest two points (within SNAP_M):
        (lon, lat) points, length in metres; None if none."""
        from scipy.sparse import coo_matrix
        from scipy.sparse.csgraph import dijkstra

        to_m = _to_m()
        pa, pb = (np.array(to_m.transform(*p)) for p in (a_lonlat, b_lonlat))
        ca, cb = self.tree.query_ball_point(pa, SNAP_M), self.tree.query_ball_point(pb, SNAP_M)
        if not ca or not cb:
            return None
        # two extra vertices, the stations, joined to every track vertex within SNAP_M
        n = len(self.xy)
        e = self.edges
        w = np.linalg.norm(self.xy[e[:, 0]] - self.xy[e[:, 1]], axis=1) + 1e-6
        sa, sb = n, n + 1
        da, db = np.linalg.norm(self.xy[ca] - pa, axis=1), np.linalg.norm(self.xy[cb] - pb, axis=1)
        src = np.r_[e[:, 0], e[:, 1], np.full(len(ca), sa), ca, np.full(len(cb), sb), cb]
        dst = np.r_[e[:, 1], e[:, 0], ca, np.full(len(ca), sa), cb, np.full(len(cb), sb)]
        ka, kb = ATTACH_COST * da, ATTACH_COST * db
        adj = coo_matrix((np.r_[w, w, ka, ka, kb, kb], (src, dst)), (n + 2, n + 2)).tocsr()
        dist, pred = dijkstra(adj, indices=sa, return_predecessors=True)
        if not np.isfinite(dist[sb]):
            return None
        vs = [pred[sb]]
        while pred[vs[-1]] != sa:
            vs.append(pred[vs[-1]])
        vs.reverse()
        length = float(np.linalg.norm(np.diff(self.xy[vs], axis=0), axis=1).sum())
        length += float(np.linalg.norm(self.xy[vs[0]] - pa) + np.linalg.norm(self.xy[vs[-1]] - pb))
        return [tuple(self.lonlat[v]) for v in vs], length


def build() -> dict:
    """Geometry of every pair of consecutive stations of every GPE section:
    {"A|B": {"coords": [[lon, lat], ...], "source": "sgp"|"osm"|"straight"}}, cached."""
    from . import scenarios

    st = scenarios.stations()
    official = Graph(kml_lines()) if ensure_kml() else None
    ways = osm_ways()
    osm = Graph([w["pts"] for w in ways], [w["nodes"] for w in ways]) if ways else None
    to_m = _to_m()
    out = {}
    for sec in [s for y in (2027, 2029, 2031) for s in scenarios.sections(y)]:
        for a, b in zip(sec.stations, sec.stations[1:]):
            if f"{a}|{b}" in out or f"{b}|{a}" in out:
                continue
            pa, pb = (float(st.loc[a].lon), float(st.loc[a].lat)), (float(st.loc[b].lon), float(st.loc[b].lat))
            straight = float(np.hypot(*np.subtract(to_m.transform(*pa), to_m.transform(*pb))))
            best = None
            for source, g in (("sgp", official), ("osm", osm)):
                found = g.path(pa, pb) if g is not None else None
                if found and found[1] <= DETOUR * straight + 2 * SNAP_M:
                    best = ([list(pa), *map(list, found[0]), list(pb)], source)
                    break
            coords, source = best or ([list(pa), list(pb)], "straight")
            out[f"{a}|{b}"] = {"coords": [[round(x, 6), round(y, 6)] for x, y in coords], "source": source}
    CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    CACHE_FILE.write_text(json.dumps(out))
    n = {s: sum(v["source"] == s for v in out.values()) for s in ("sgp", "osm", "straight")}
    log.info("GPE tracks: %s segments (%s) → %s", len(out), n, CACHE_FILE)
    return out


@lru_cache(maxsize=1)
def segments() -> dict:
    """The cached geometry (built on first use, about a minute: one pass over the
    OSM extract; rebuilt when the extract or the SGP file is newer)."""
    inputs = [p for p in (SOURCES["osm"].path, KML) if p.exists()]
    if CACHE_FILE.exists() and all(CACHE_FILE.stat().st_mtime > p.stat().st_mtime for p in inputs):
        return json.loads(CACHE_FILE.read_text())
    return build()


def section_coords(stations: tuple[str, ...]) -> tuple[list[list[float]], list[str]]:
    """The line through a section's stations along the tracks, and each segment's source."""
    seg = segments()
    coords, sources = [], []
    for a, b in zip(stations, stations[1:]):
        if f"{a}|{b}" in seg:
            s = seg[f"{a}|{b}"]
            c = s["coords"]
        else:
            s = seg[f"{b}|{a}"]
            c = s["coords"][::-1]
        coords += c if not coords else c[1:]
        sources.append(s["source"])
    return coords, sources
