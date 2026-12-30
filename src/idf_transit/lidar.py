"""Heights at a station from IGN's LiDAR HD point clouds (ticket #58).

LiDAR HD is an airborne laser survey of France, about 10 pulses per m2 or more, each point classified by IGN
(ground 2, buildings 6, bridge decks 17...), in Lambert-93 and NGF-IGN69 altitudes, by tiles of 1 km. The laser sees
what is open to the sky: platforms, tracks, streets, open stairs, decks from above. It doesn't see under a roof, in
a tunnel, or the underside of a bridge.

A tile is 100 to 500 MB: `fetch` downloads it into a cache of TILES_GB at most (the least recently used go first),
and checks its SHA-256 against results/lidar/tiles.csv, or pins it there the first time. The heights are read where OpenStreetMap draws things: a platform's surface, a footway's profile, a bridge's deck. Where the path
is covered (an underpass, a station hall), its height is a straight line between the two ends the laser sees.
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import heapq
import json
import math
import os
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .config import CACHE, ROOT

WFS = "https://data.geopf.fr/wfs/ows"
LAYER = "IGNF_LIDAR-HD_METADONNEE:metadata"  # one feature per tile: download URL, dates, edition
TILES = CACHE / "lidar" / "tiles"
TILES_GB = 10.0  # the tiles kept on disk at most: neighbouring stations share them
MANIFEST = ROOT / "results" / "lidar" / "tiles.csv"
FIELDS = ["tile", "url", "bytes", "sha256", "points", "flown_from", "flown_to", "edition", "classification", "retrieved"]

GROUND, BUILDING, BRIDGE = 2, 6, 17
CLASSES = {1: "unclassified", 2: "ground", 3: "low vegetation", 4: "medium vegetation", 5: "high vegetation",
           6: "building", 9: "water", 17: "bridge deck", 64: "other permanent structure", 65: "artefact",
           66: "virtual point", 67: "other built"}

PATH_M = 0.75  # points this close to a footway's line give its height
STEP_M = 1.0  # a footway is read every metre
SPREAD_M = 1.0  # points spread more than this around one spot: a wall or a tunnel's mouth, the spot is left out
HEADROOM_M = 1.9  # an underpass's floor is at least this far under the ground above it, else it wasn't seen
STAIR_RISE_M = 0.5  # a stair longer than 2.5 m that rises less than this wasn't seen (a roof, the ground above it)
CLIMB_TOL_M = 0.3  # ups and downs smaller than this along a path are noise
STRIP_M = (1.9, 4.0)  # a platform's surface is read this far from its track's axis (the edge is at 1.6 to 1.8 m)
GAUGE_M = 0.72  # the middle of a rail's head from the track's axis (gauge 1.435 m)
SNAP_M = 15.0  # an entrance farther than this from any footway isn't linked
DETOUR = (3.0, 60.0)  # a way longer than 3 times the straight line plus 60 m leaves the station: OSM misses the real one
ARRIVE_M = 1.0  # a footway's vertex this close to a platform, at its height, is on it
FOOT = {"footway", "steps", "path", "pedestrian", "cycleway", "corridor", "living_street", "residential", "tertiary",
        "secondary", "service", "unclassified", "track"}


# --------------------------------------------------------------------------- #
# Tiles
# --------------------------------------------------------------------------- #
def tile_names(x0: float, y0: float, x1: float, y1: float) -> list[str]:
    """The tiles over a Lambert-93 box, by the km of their north-west corner ("0629_6857")."""
    return [f"{kx:04d}_{ky + 1:04d}" for kx in range(int(x0 // 1000), int(x1 // 1000) + 1)
            for ky in range(int(y0 // 1000), int(y1 // 1000) + 1)]


def manifest(path: Path = MANIFEST) -> dict[str, dict]:
    if not path.exists():
        return {}
    with open(path, newline="") as fh:
        return {r["tile"]: r for r in csv.DictReader(fh)}


def _write_manifest(rows: dict[str, dict], path: Path = MANIFEST) -> None:
    tmp = path.with_suffix(".part")
    with open(tmp, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows[k] for k in sorted(rows))
    tmp.replace(path)


def _pin(row: dict, path: Path = MANIFEST) -> None:
    """Add a tile to the manifest, one process at a time."""
    import fcntl

    path.parent.mkdir(parents=True, exist_ok=True)
    CACHE.mkdir(parents=True, exist_ok=True)
    with open(CACHE / "lidar-tiles.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        _write_manifest({**manifest(path), row["tile"]: row}, path)


def _describe(tile: str) -> dict:
    """The tile's record in IGN's index (WFS): where to download it, when it was flown and published."""
    import requests

    kx, ky = (int(v) for v in tile.split("_"))
    box = f"{kx * 1000 + 499},{ky * 1000 - 501},{kx * 1000 + 501},{ky * 1000 - 499},EPSG:2154"
    r = requests.get(WFS, timeout=60, params={"SERVICE": "WFS", "VERSION": "2.0.0", "REQUEST": "GetFeature",
                                              "TYPENAMES": LAYER, "OUTPUTFORMAT": "application/json", "BBOX": box})
    r.raise_for_status()
    found = [f["properties"] for f in r.json()["features"] if f["properties"].get("url_npl")]
    if not found:
        raise SystemExit(f"IGN has no LiDAR HD point cloud for tile {tile}")
    p = max(found, key=lambda q: q["date_edition"])
    return {"tile": tile, "url": p["url_npl"], "flown_from": p["date_debut_acquisition"].rstrip("Z"),
            "flown_to": p["date_fin_acquisition"].rstrip("Z"), "edition": p["date_edition"].rstrip("Z"),
            "classification": p["procede_classement"]}


def check(row: dict, sha256: str, size: int) -> None:
    """The bytes are the ones the committed heights were read from."""
    if row["sha256"] != sha256 or int(row["bytes"]) != size:
        raise SystemExit(f"tile {row['tile']}: got {size} bytes, sha256 {sha256}, but results/lidar/tiles.csv pins "
                         f"{row['bytes']} bytes, {row['sha256']}. IGN may have republished it: remove the tile's row "
                         "to pin the new file, and read the heights again.")


def trim(folder: Path = TILES, keep: tuple = (), gb: float = TILES_GB) -> None:
    """Delete the least recently used tiles beyond gb, never those in keep."""
    files = sorted(folder.glob("*.laz"), key=lambda f: f.stat().st_mtime)
    size = sum(f.stat().st_size for f in files)
    for f in files:
        if size <= gb * 1e9:
            break
        if f not in keep:
            size -= f.stat().st_size
            f.unlink()


def fetch(tile: str, folder: Path = TILES, manifest_path: Path = MANIFEST, say=lambda done, total: None) -> Path:
    """The tile's file, downloaded unless in the cache, its hash checked against the manifest or added to it.
    say(bytes so far, bytes in all) follows the download."""
    import requests

    rows = manifest(manifest_path)
    row = rows.get(tile) or _describe(tile)
    f = folder / row["url"].rsplit("/", 1)[1]
    if not f.exists():
        folder.mkdir(parents=True, exist_ok=True)
        part = f.with_suffix(f".{os.getpid()}.part")
        with requests.get(row["url"], stream=True, timeout=60) as r, open(part, "wb") as out:
            r.raise_for_status()
            total, done = int(r.headers.get("Content-Length") or 0), 0
            for block in r.iter_content(1 << 20):
                out.write(block)
                done += len(block)
                say(done, total)
        part.rename(f)
    f.touch()
    with open(f, "rb") as fh:
        sha = hashlib.file_digest(fh, "sha256").hexdigest()
    if tile in rows:
        check(row, sha, f.stat().st_size)
    else:
        import laspy

        with laspy.open(f) as las:
            n = las.header.point_count
        _pin({**row, "bytes": f.stat().st_size, "sha256": sha, "points": n, "retrieved": dt.date.today().isoformat()},
             manifest_path)
    return f


@dataclass
class Cloud:
    x: np.ndarray
    y: np.ndarray
    z: np.ndarray
    c: np.ndarray  # IGN's class
    i: np.ndarray  # intensity of the return

    def __len__(self) -> int:
        return len(self.x)

    def where(self, m: np.ndarray) -> Cloud:
        return Cloud(self.x[m], self.y[m], self.z[m], self.c[m], self.i[m])


def crop(files: list[Path], x0: float, y0: float, x1: float, y1: float) -> Cloud:
    """The points inside a box. The files are COPC: only the blocks over the box are read."""
    from laspy.copc import Bounds, CopcReader

    parts = []
    for f in files:
        with CopcReader.open(str(f)) as r:
            p = r.query(bounds=Bounds(mins=np.array([x0, y0]), maxs=np.array([x1, y1])))
            parts.append([np.asarray(p.x), np.asarray(p.y), np.asarray(p.z), np.asarray(p.classification),
                          np.asarray(p.intensity)])
    a = [np.concatenate(v) for v in zip(*parts)]
    o = np.lexsort((a[2], a[1], a[0]))  # an order of its own: the result doesn't depend on the reader's
    return Cloud(*(v[o] for v in a))


# --------------------------------------------------------------------------- #
# OpenStreetMap around the station
# --------------------------------------------------------------------------- #
def _osm_index(pbf: Path) -> Path:
    """The extract's ways with a railway, highway or public_transport tag, their nodes and the platforms drawn as
    relations, as Parquet files sorted by place (about 130 MB in data/cache/lidar/, 5 to 15 s once per extract)."""
    st = pbf.stat()
    key = hashlib.sha256(f"{pbf.name}|{st.st_size}|{st.st_mtime_ns}".encode()).hexdigest()[:16]
    d = CACHE / "lidar" / f"osm-{key}"
    if (d / "nodes.parquet").exists():
        return d
    import duckdb

    d.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    for q in ("SET threads=4", "SET memory_limit='5GB'", "SET preserve_insertion_order=false", "INSTALL spatial", "LOAD spatial"):
        con.execute(q)
    src = "ST_ReadOSM('" + str(pbf).replace("'", "''") + "')"
    out = str(d).replace("'", "''")
    con.execute(f"CREATE TEMP TABLE r AS SELECT id, tags, refs, ref_types, ref_roles FROM {src} WHERE kind = 'relation' "
                "AND tags IS NOT NULL AND (tags['railway'] = 'platform' OR tags['public_transport'] = 'platform')")
    con.execute(f"CREATE TEMP TABLE w AS SELECT id, tags, refs FROM {src} WHERE kind = 'way' AND (id IN (SELECT "
                "unnest(refs) FROM r) OR (tags IS NOT NULL AND (map_contains(tags, 'railway') OR map_contains(tags, "
                "'highway') OR map_contains(tags, 'public_transport'))))")
    con.execute("CREATE TEMP TABLE i AS SELECT DISTINCT unnest(refs) AS id FROM w")
    con.execute(f"CREATE TEMP TABLE n AS SELECT s.id, s.lon, s.lat, s.tags FROM {src} s JOIN i USING (id) WHERE s.kind = 'node'")
    con.execute("CREATE TEMP TABLE b AS SELECT u.way AS id, min(lon) x0, min(lat) y0, max(lon) x1, max(lat) y1 FROM "
                "(SELECT id AS way, unnest(refs) AS node FROM w) u JOIN n ON n.id = u.node GROUP BY 1")
    con.execute(f"COPY (SELECT * FROM r ORDER BY id) TO '{out}/relations.parquet' (COMPRESSION zstd)")
    con.execute(f"COPY (SELECT w.*, x0, y0, x1, y1 FROM w JOIN b USING (id) ORDER BY round(y0, 2), x0) TO "
                f"'{out}/ways.parquet' (COMPRESSION zstd)")
    con.execute(f"COPY (SELECT * FROM n ORDER BY round(lat, 2), lon) TO '{out}/nodes.part' (FORMAT parquet, COMPRESSION zstd)")
    (d / "nodes.part").rename(d / "nodes.parquet")  # last: the index is whole
    return d


def osm_cut(pbf: Path, box: tuple[float, float, float, float]) -> dict:
    """What OpenStreetMap has over a lon/lat box: {"ways": [{id, tags, refs}], "nodes": {id: (lon, lat, tags)},
    "relations": [{id, tags, outers}]} (the platforms drawn as relations, by their outer ways' ids), ways whole."""
    import duckdb

    d = str(_osm_index(pbf)).replace("'", "''")
    con = duckdb.connect()
    con.execute("SET threads=4")
    ways = con.execute(f"SELECT id, tags, refs FROM '{d}/ways.parquet' WHERE x1 >= ? AND x0 <= ? AND y1 >= ? AND y0 <= ? "
                       "ORDER BY id", [box[0], box[2], box[1], box[3]]).fetchall()
    ids = sorted({n for _, _, refs in ways for n in refs})
    nodes = con.execute(f"SELECT id, lon, lat, tags FROM '{d}/nodes.parquet' WHERE id IN (SELECT unnest(?::BIGINT[]))",
                        [ids]).fetchall()
    have = {i for i, _, _ in ways}
    rel = [{"id": i, "tags": dict(t), "outers": [w for w, k, role in zip(refs, kinds, roles) if k == "way" and role != "inner"]}
           for i, t, refs, kinds, roles in con.execute(f"SELECT * FROM '{d}/relations.parquet' ORDER BY id").fetchall()]
    return {"ways": [{"id": i, "tags": dict(t) if t else {}, "refs": list(refs)} for i, t, refs in ways],
            "nodes": {i: (x, y, dict(t) if t else {}) for i, x, y, t in nodes},
            "relations": [q for q in rel if q["outers"] and set(q["outers"]) <= have]}


# --------------------------------------------------------------------------- #
# Reading heights
# --------------------------------------------------------------------------- #
def climb(z, tol: float = CLIMB_TOL_M) -> tuple[float, float]:
    """(metres up, metres down) along a profile, leaving out ups and downs smaller than tol."""
    z = [float(v) for v in z]
    lo = hi = start = ext = z[0]
    up = down = 0.0
    way = 0  # 1 climbing, -1 going down, 0 not known yet
    for v in z[1:]:
        if way == 0:
            lo, hi = min(lo, v), max(hi, v)
            if v - lo >= tol:
                way, start, ext = 1, lo, v
            elif hi - v >= tol:
                way, start, ext = -1, hi, v
        elif (v - ext) * way > 0:
            ext = v
        elif (ext - v) * way >= tol:
            up, down = (up + ext - start, down) if way > 0 else (up, down + start - ext)
            way, start, ext = -way, ext, v
    if way > 0:
        up += ext - start
    elif way < 0:
        down += start - ext
    return up, down


class Reader:
    """Heights of the ground (or of bridge decks) around a spot."""

    def __init__(self, cloud: Cloud):
        from scipy.spatial import cKDTree

        self.sets = {}
        for name, c in (("ground", GROUND), ("deck", BRIDGE)):
            p = cloud.where(cloud.c == c)
            self.sets[name] = (cKDTree(np.c_[p.x, p.y]) if len(p) else None, p.z)

    def at(self, xy: np.ndarray, r: float, what: str = "ground") -> np.ndarray:
        """The median height within r of each spot. NaN with fewer than 4 points, or when they spread too much."""
        tree, z = self.sets[what]
        out = np.full(len(xy), np.nan)
        if tree is None:
            return out
        for k, idx in enumerate(tree.query_ball_point(xy, r)):
            if len(idx) >= 4:
                a, m, b = np.percentile(z[idx], (10, 50, 90))
                if b - a <= SPREAD_M:
                    out[k] = m
        return out


def fill_nodes(z: dict, edges: list[tuple]) -> dict:
    """Heights of the vertices the laser doesn't see: a steady slope between the seen ones, along the covered edges
    (a, b, length). A vertex linked to no seen one stays out."""
    adj = defaultdict(list)
    for a, b, d in edges:
        adj[a].append((b, 1 / max(d, 0.01)))
        adj[b].append((a, 1 / max(d, 0.01)))
    todo, out = [v for v in adj if v not in z], dict(z)
    reach, stack = {v for v in adj if v in z}, [v for v in adj if v in z]
    while stack:
        for b, _ in adj[stack.pop()]:
            if b not in reach:
                reach.add(b)
                stack.append(b)
    todo = [v for v in todo if v in reach]
    if todo:
        ix = {v: k for k, v in enumerate(todo)}
        A, y = np.zeros((len(todo), len(todo))), np.zeros(len(todo))
        for v, k in ix.items():
            for b, w in adj[v]:
                A[k, k] += w
                if b in ix:
                    A[k, ix[b]] -= w
                else:
                    y[k] += w * z[b]
        out.update(zip(todo, np.linalg.solve(A, y).tolist()))
    return out


class Paths:
    """The footways and streets around a station, with a height at each vertex and along each segment."""

    def __init__(self, osm: dict, xy: dict[int, tuple], reader: Reader, box: tuple):
        def walkable(t: dict) -> bool:
            return (t.get("highway") in FOOT and t.get("area") != "yes" and t.get("foot") not in ("no", "private")
                    and (t.get("access") not in ("private", "no") or t.get("foot") in ("yes", "designated")))

        def under(t: dict) -> bool:  # drawn on underground levels only
            try:
                lv = [float(v) for v in t.get("level", "").replace(",", ";").split(";") if v]
            except ValueError:
                return False
            return bool(lv) and max(lv) < 0

        self.xy, self.reader = dict(xy), reader
        # a private gate, or a lift (its one point stands for two heights: the way goes by the stairs or ramps)
        shut = {i for i, v in osm["nodes"].items() if v[2].get("access") in ("private", "no")
                or v[2].get("highway") == "elevator"}
        self.tunnels = set()
        self.segs, self.tags = [], {}  # (way, a, b, kind): kind is ground, deck, or covered
        for w in osm["ways"]:
            t = w["tags"]
            if not walkable(t):
                continue
            if t.get("tunnel") not in (None, "no", "building_passage") or (under(t) and t["highway"] != "steps"):
                self.tunnels.add(w["id"])
            hidden = w["id"] in self.tunnels or t.get("tunnel") == "building_passage" or t.get("indoor") == "yes" or t.get("covered") == "yes"
            kind = "covered" if hidden else "deck" if t.get("bridge") not in (None, "no") else "ground"
            self.tags[w["id"]] = t
            for a, b in zip(w["refs"], w["refs"][1:]):
                p = self.xy.get(a), self.xy.get(b)
                if a not in shut and b not in shut and all(q and box[0] < q[0] < box[2] and box[1] < q[1] < box[3] for q in p):
                    self.segs.append((w["id"], a, b, kind))

    def attach(self, name, p: tuple) -> float | None:
        """Add an entrance as a vertex on the nearest footway open to the sky. Returns its distance to it, or None
        beyond SNAP_M. A footway goes before a street at the same distance or less than 3 m farther."""
        from shapely.geometry import LineString, Point

        best = None
        for k, (w, a, b, kind) in enumerate(self.segs):
            if kind == "covered":
                continue
            g = LineString([self.xy[a], self.xy[b]])
            d = g.distance(Point(p))
            street = self.tags[w]["highway"] not in ("footway", "steps", "path", "pedestrian", "cycleway", "corridor")
            if best is None or d + 3 * street < best[0]:
                best = (d + 3 * street, d, k, g.interpolate(g.project(Point(p))).coords[0])
        if best is None or best[1] > SNAP_M:
            return None
        _, d, k, q = best
        w, a, b, kind = self.segs.pop(k)
        self.xy[name] = q
        self.segs += [(w, a, name, kind), (w, name, b, kind)]
        return d

    def read(self) -> None:
        """Read the height along every segment, then at every vertex, then fill the covered ones."""
        self.prof, self._rise, near = {}, {}, defaultdict(list)
        for w, a, b, kind in self.segs:
            p, q = np.array(self.xy[a]), np.array(self.xy[b])
            d = math.hypot(*(q - p))
            n = max(2, math.ceil(d / STEP_M) + 1)
            s = np.linspace(0, d, n)
            z = np.full(n, np.nan)
            if kind != "covered" and d > 0:
                z = self.reader.at(p + np.outer(s / d, q - p), PATH_M, kind)
                ok = np.flatnonzero(~np.isnan(z))
                for v, e in ((a, s), (b, d - s)):  # the vertex takes the heights read within 2 m of it
                    near[v] += [(e[k], z[k]) for k in ok if e[k] <= 2.0]
            self.prof[w, a, b] = (s, z)
        known = {v: float(np.median([z for e, z in sorted(r)[:4]])) for v, r in near.items() if r}
        self.z = fill_nodes(known, [(a, b, self.prof[w, a, b][0][-1]) for w, a, b, _ in self.segs])
        self.unseen = {}  # metres of each segment the laser doesn't see
        for (w, a, b), (s, z) in self.prof.items():
            if a not in self.z or b not in self.z:
                continue
            bad = np.isnan(z)
            z[0], z[-1] = self.z[a], self.z[b]
            m = np.isnan(z)
            z[m] = np.interp(s[m], s[~m], z[~m])
            self.unseen[w, a, b] = float(s[-1] * bad.mean())
        self.adj = defaultdict(list)
        for w, a, b in self.unseen:
            d = self.prof[w, a, b][0][-1]
            self.adj[a].append((b, d, (w, a, b), False))
            self.adj[b].append((a, d, (w, a, b), True))

    def route(self, start, goals: set) -> dict | None:
        """The shortest way on foot from a vertex to any of the goals: its profile, ups and downs, ways used."""
        dist, prev, todo = {start: 0.0}, {}, [(0.0, 0, start)]
        k = 0
        while todo:
            d, _, v = heapq.heappop(todo)
            if d > dist[v]:
                continue
            if v in goals:
                break
            for b, e, seg, back in self.adj[v]:
                if d + e < dist.get(b, math.inf):
                    dist[b], prev[b] = d + e, (v, seg, back)
                    k += 1
                    heapq.heappush(todo, (d + e, k, b))
        else:
            return None
        end, chain = v, []
        while v != start:
            v, seg, back = prev[v]
            chain.append((seg, back))
        z, xy, ways, unseen, guess = [self.z[start]], [self.xy[start]], [], 0.0, False
        for seg, back in reversed(chain):
            s, p = self.prof[seg]
            a, b = (np.array(self.xy[seg[k]]) for k in (1, 2))
            pts = a + np.outer(s / max(s[-1], 1e-9), b - a)
            z += (p[::-1] if back else p)[1:].tolist()
            xy += [tuple(q) for q in (pts[::-1] if back else pts)[1:]]
            unseen += self.unseen[seg]
            guess = guess or self._guessed(seg)
            if not ways or ways[-1] != seg[0]:
                ways.append(seg[0])
        return {"end": end, "length": dist[end], "z": z, "xy": xy, "ways": ways, "unseen": unseen,
                "guess": guess}

    def _guessed(self, seg: tuple) -> bool:
        """The segment's height can't be trusted: a tunnel less than HEADROOM_M under the ground above it (its stairs
        weren't seen, under a roof say), or a stair that doesn't rise."""
        w, a, b = seg
        s, z = self.prof[seg]
        if w in self.tunnels:
            p, q = np.array(self.xy[a]), np.array(self.xy[b])
            top = self.reader.at(p + np.outer(s / max(s[-1], 1e-9), q - p), PATH_M)
            seen = ~np.isnan(top)
            return bool(seen.any() and np.median(top[seen] - z[seen]) < HEADROOM_M)
        if self.tags[w]["highway"] == "steps":
            if w not in self._rise:
                own = [k for k in self.prof if k[0] == w]
                ends = [v for k in own for v in (self.z.get(k[1]), self.z.get(k[2])) if v is not None]
                self._rise[w] = (max(ends) - min(ends) if ends else 0.0, sum(self.prof[k][0][-1] for k in own))
            rise, length = self._rise[w]
            return length > 2.5 and rise < STAIR_RISE_M
        return False


def rail_height(cloud: Cloud, line, lo: float, hi: float, every: float = 10.0,
                classes: tuple = (GROUND, BRIDGE)) -> tuple[np.ndarray, np.ndarray]:
    """(positions, heights) of the rails' top along a track between lo and hi: the 90th percentile of the points
    on the two rails (the rest fell on their sides, the sleepers and the ballast), every 10 m."""
    import shapely

    p = cloud.where(np.isin(cloud.c, classes))
    pts = shapely.points(p.x, p.y)
    d, s = shapely.distance(line, pts), shapely.line_locate_point(line, pts)
    on = np.abs(d - GAUGE_M) < 0.15
    at, z = [], []
    for a in np.arange(lo, hi, every):
        m = on & (s >= a) & (s < a + every)
        if m.sum() >= 8:
            at.append(a + every / 2)
            z.append(np.percentile(p.z[m], 90))
    return np.array(at), np.array(z)


def platform_height(cloud: Cloud, polygon, line) -> dict | None:
    """A platform's surface: ground points in its polygon, STRIP_M from its track's axis (the part people board
    from, clear of the forecourt), as a smooth slope along the track (`coef`, numpy's order). And how far it stands
    above the rails. None when the laser sees too little of it (a roof)."""
    import shapely
    from scipy.stats import theilslopes

    e = shapely.line_locate_point(line, shapely.points(np.array(polygon.exterior.coords)))
    lo, hi = float(e.min()), float(e.max())
    x0, y0, x1, y1 = polygon.bounds
    p = cloud.where(np.isin(cloud.c, (GROUND, BRIDGE)) & (cloud.x > x0) & (cloud.x < x1) & (cloud.y > y0) & (cloud.y < y1))
    p = p.where(shapely.contains_xy(polygon, p.x, p.y))
    pts = shapely.points(p.x, p.y)
    d, s = shapely.distance(line, pts), shapely.line_locate_point(line, pts)
    m = (d >= STRIP_M[0]) & (d <= STRIP_M[1])
    if m.sum() < 50:
        return None
    bins = [(m & (s >= v) & (s < v + 10)) for v in np.arange(lo, hi, 10)]
    bins = [k for k in bins if k.sum() >= 8]
    if len(bins) < 3:
        return None
    # a first slope that a footbridge over the platform doesn't pull, then the points along it
    coef = np.array(theilslopes([np.median(p.z[k]) for k in bins], [np.median(s[k]) for k in bins])[:2])
    for tol in (0.4, 0.25, 0.25):  # drops benches, bins, shelters' edges
        k = m & (np.abs(p.z - np.polyval(coef, s)) < tol)
        if k.sum() < 50:
            return None
        covered = np.ptp(s[k]) > 0.8 * (hi - lo) and len(bins) > 0.7 * (hi - lo) / 10  # a curve only where it is seen
        coef = np.polyfit(s[k], p.z[k], 2 if hi - lo > 60 and covered else 1)
    r = p.z[k] - np.polyval(coef, s[k])
    at, rail = rail_height(cloud, line, lo, hi)
    f = lambda v: float(np.polyval(coef, v))  # noqa: E731
    return {"coef": coef.tolist(), "lo": lo, "hi": hi, "z": f((lo + hi) / 2),
            "range": [min(v), max(v)] if (v := [f(q) for q in np.linspace(lo, hi, 21)]) else [],
            "sd": float(r.std()), "points": int(k.sum()),
            "above_rail": float(np.median(np.polyval(coef, at) - rail)) if len(at) else math.nan,
            "rail": float(np.median(rail)) if len(at) else math.nan}


def beside(line, lo: float, hi: float, side: int, near: float = 1.6, far: float = 4.0):
    """The strip along a track, on its left (1) or right (-1), between lo and hi: a platform nobody drew."""
    from shapely.geometry import Polygon
    from shapely.ops import substring

    t = substring(line, lo, hi)
    a, b = (t.offset_curve(side * d) for d in (near, far))
    if a.is_empty or b.is_empty or a.geom_type != "LineString" or b.geom_type != "LineString":
        return None
    g = Polygon(list(a.coords) + list(b.coords)[::-1])
    return g if g.is_valid else g.buffer(0)


def edge(line, lo: float, hi: float, side: int, off: float, coef: list) -> list[tuple]:
    """The edge people board from, a point every 5 m with its height."""
    out = []
    for v in np.linspace(lo, hi, max(2, round((hi - lo) / 5) + 1)):
        p, q = (np.array(line.interpolate(w).coords[0]) for w in (max(v - 1, 0), min(v + 1, line.length)))
        u = (q - p) / max(math.hypot(*(q - p)), 1e-9)
        c = np.array(line.interpolate(v).coords[0]) + side * off * np.array([-u[1], u[0]])
        out.append((float(c[0]), float(c[1]), float(np.polyval(coef, v))))
    return out


def crossing(cloud: Cloud, reader: Reader, deck, under, rail: bool) -> dict | None:
    """A bridge's running or walking surface above what passes under it, where their two lines cross. The surface
    below comes from ground points only (another bridge may stand beside this one), at the nearest spots seen on each
    side of the crossing, up to 15 m away, and straight between them: `gap` is the distance between the two spots.
    The underside of the deck isn't seen, so this is not the headroom."""
    q = deck.intersection(under)
    if q.is_empty:
        return None
    q = q.centroid
    top = reader.at(np.array([[q.x, q.y]]), 1.5, "deck")[0]
    if np.isnan(top):
        return None
    at = under.project(q)
    lo, hi = max(0.0, at - 15), min(under.length, at + 15)
    if rail:
        s, z = rail_height(cloud, under, lo, hi, 2.0, (GROUND,))
    else:
        s = np.arange(lo, hi)
        z = reader.at(np.array([under.interpolate(v).coords[0] for v in s]).reshape(-1, 2), PATH_M)
        s, z = s[~np.isnan(z)], z[~np.isnan(z)]
    if not (s <= at).any() or not (s >= at).any():
        return None
    below = float(np.interp(at, s, z))
    return {"xy": (q.x, q.y), "top": float(top), "below": below, "height": float(top) - below,
            "gap": float(s[s >= at].min() - s[s <= at].max())}
