"""The live map's static layers as pre-built vector tiles (Mapbox Vector Tile 2.1): the bus routes, communes,
départements and major roads. As GeoJSON sources, MapLibre cut them into tiles in its worker (geojson-vt) and kept
the cut, a copy of every feature at every zoom from 0, whatever the screen showed: ~50 MB of the worker's memory after
map motions on a 2 GB tablet (ticket #41). Pre-built, a tile is fetched and read only when it shows, and a layer
hidden (the major roads, under the basemap's streets) costs nothing.

The cut is geojson-vt's, as MapLibre's GeoJSON sources make it: Web Mercator, 512-pixel tiles of EXTENT units, each
line simplified (Douglas-Peucker) by TOLERANCE pixels at its zoom but none at MAXZOOM (overzoomed beyond, as the GeoJSON
sources were on phones), lines shorter than the tolerance left out below MAXZOOM, clipped to the tile and BUFFER
pixels around it, rounded to whole units. Polygons are drawn as outlines on the map: they are tiled as their rings.
At MAXZOOM a unit is ~0.8 m at Paris's latitude, finer than the layers' coordinates (5 decimals of a degree).

Two tile sets (SETS): the roads alone, so that their tiles are fetched only when the roads show. Written once per
content to ``data/cache/web_tiles/tiles.<content hash>/<set>/<z>/<x>/<y>.pbf`` (every tile within the set's bounds,
empty ones as empty files: no 404 on the map's console). The web version copies the folder into ``page/`` (cached
for good: its name changes with its content), the live server serves it from the cache at the same address."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
from pathlib import Path

import numpy as np
import shapely

from .config import CACHE

TILES = CACHE / "web_tiles"
EXTENT = 8192  # tile units (MapLibre's own: it rounds any other extent to it)
TILE_PX = 512
MINZOOM, MAXZOOM = 7, 12  # the map's zoom limit is 7.9 (20-map.js): 512-pixel tiles of zoom 7 first
TOLERANCE = 0.375  # px at each zoom: geojson-vt's in MapLibre
BUFFER = 32  # px around each tile (20-map.js GEO_LOW's)
SETS = {"base": ["bus", "communes", "departements"], "roads": ["roads"]}
KEEP = {"bus": ("color",), "communes": (), "departements": (), "roads": ("class",)}  # properties the map's style reads
VERSION = 1  # bump when the cut changes: every tile is built again


# --------------------------------------------------------------------------- #
# Protocol buffers (vector_tile.proto 2.1): lines only
# --------------------------------------------------------------------------- #
def _varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if not n:
            out.append(b)
            return bytes(out)
        out.append(b | 0x80)


def _field(num: int, payload: bytes) -> bytes:  # length-delimited (wire type 2)
    return _varint(num << 3 | 2) + _varint(len(payload)) + payload


def _packed(num: int, values) -> bytes:
    return _field(num, b"".join(_varint(v) for v in values))


def _zigzag(v: int) -> int:
    return (v << 1) ^ (v >> 63)


def _line_geometry(parts: list[np.ndarray]) -> list[int]:
    """The commands of a (multi)line: per part a MoveTo then a LineTo, zigzag deltas from a cursor kept across parts."""
    cmd, cursor = [], np.zeros(2, dtype=np.int64)
    for p in parts:
        d = np.diff(np.vstack([cursor, p]), axis=0)
        cmd += [1 | 1 << 3, _zigzag(int(d[0, 0])), _zigzag(int(d[0, 1])), 2 | (len(p) - 1) << 3]
        cmd += [_zigzag(int(v)) for v in d[1:].ravel()]
        cursor = p[-1]
    return cmd


def _layer(name: str, feats: list[tuple[list[int], dict]]) -> bytes:
    """A layer of line features: (geometry commands, properties: strings)."""
    keys, values, body = {}, {}, b""
    for cmd, props in feats:
        tags = []
        for k, v in props.items():
            tags += [keys.setdefault(k, len(keys)), values.setdefault(v, len(values))]
        body += _field(2, (_packed(2, tags) if tags else b"") + _varint(3 << 3) + _varint(2) + _packed(4, cmd))
    return _field(3, _varint(15 << 3) + _varint(2) + _field(1, name.encode()) + body
                  + b"".join(_field(3, k.encode()) for k in keys)
                  + b"".join(_field(4, _field(1, v.encode())) for v in values)
                  + _varint(5 << 3) + _varint(EXTENT))


# --------------------------------------------------------------------------- #
# The cut
# --------------------------------------------------------------------------- #
def _mercator(c: np.ndarray) -> np.ndarray:
    """lon/lat -> Web Mercator in [0, 1], y down (geojson-vt's projectX, projectY)."""
    s = np.sin(np.radians(c[:, 1]))
    y = 0.5 - 0.25 * np.log((1 + s) / (1 - s)) / math.pi
    return np.column_stack([c[:, 0] / 360 + 0.5, np.clip(y, 0, 1)])


def _lines(fc: dict, keep: tuple[str, ...]) -> tuple[np.ndarray, list[dict]]:
    """A FeatureCollection as lines in Web Mercator (polygons: their rings), with the properties kept (strings)."""
    geoms, props = [], []
    for f in fc["features"]:
        if not f.get("geometry"):
            continue
        g = shapely.geometry.shape(f["geometry"])
        geoms.append(shapely.transform(g.boundary if g.geom_type in ("Polygon", "MultiPolygon") else g, _mercator))
        props.append({k: str(f["properties"][k]) for k in keep if f["properties"].get(k) is not None})
    return np.array(geoms, dtype=object), props


def _parts(g) -> list[np.ndarray]:
    if g is None or g.is_empty:
        return []
    if g.geom_type == "LineString":
        return [shapely.get_coordinates(g)]
    if g.geom_type in ("MultiLineString", "GeometryCollection"):
        return [p for h in g.geoms for p in _parts(h)]
    return []  # a point left by a clip


def _bounds(x0: float, y0: float, x1: float, y1: float) -> list[float]:
    """Web Mercator box -> [west, south, east, north] in degrees, rounded outwards to 6 decimals."""
    lat = lambda y: math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y))))  # noqa: E731
    down, up = (lambda v: math.floor(v * 1e6) / 1e6), (lambda v: math.ceil(v * 1e6) / 1e6)
    return [down((x0 - 0.5) * 360), down(lat(y1)), up((x1 - 0.5) * 360), up(lat(y0))]


def build(layers: dict[str, dict], out: Path, sets: dict[str, list[str]] = SETS) -> dict:
    """The tiles of ``layers`` (name -> FeatureCollection, KEEP's properties) into ``out``/<set>/<z>/<x>/<y>.pbf:
    every tile of each set's bounds. Returns each set's bounds and count of tiles."""
    data = {name: _lines(fc, KEEP.get(name, ())) for name, fc in layers.items()}
    box = {s: shapely.total_bounds(np.concatenate([data[k][0] for k in names])) for s, names in sets.items()}
    meta = {s: {"bounds": _bounds(*b), "tiles": 0} for s, b in box.items()}
    buf = BUFFER * EXTENT / TILE_PX
    for z in range(MINZOOM, MAXZOOM + 1):
        n, tol = 1 << z, 0 if z == MAXZOOM else TOLERANCE * EXTENT / TILE_PX
        cut = {}
        for name, (geoms, props) in data.items():
            g = shapely.transform(geoms, lambda c, k=n * EXTENT: c * k)
            if tol:  # simplified, and lines shorter than the tolerance left out (geojson-vt), line by line
                parts, idx = shapely.get_parts(shapely.simplify(g, tol, preserve_topology=False), return_index=True)
                ok = shapely.length(parts) >= tol
                g = np.array([shapely.MultiLineString()] * len(geoms), dtype=object)
                shapely.multilinestrings(parts[ok], indices=idx[ok], out=g)
            cut[name] = (g, props, shapely.STRtree(g))
        for s, names in sets.items():
            x0, y0, x1, y1 = box[s]
            for tx in range(int(x0 * n), min(int(x1 * n), n - 1) + 1):
                for ty in range(int(y0 * n), min(int(y1 * n), n - 1) + 1):
                    rect = (tx * EXTENT - buf, ty * EXTENT - buf, (tx + 1) * EXTENT + buf, (ty + 1) * EXTENT + buf)
                    body = b""
                    for name in names:
                        g, props, tree = cut[name]
                        feats = []
                        for i in sorted(tree.query(shapely.box(*rect))):
                            parts = []
                            for p in _parts(shapely.clip_by_rect(g[i], *rect)):
                                q = np.rint(p - (tx * EXTENT, ty * EXTENT)).astype(np.int64)
                                q = q[np.r_[True, np.any(np.diff(q, axis=0) != 0, axis=1)]]  # repeated points out
                                if len(q) >= 2:
                                    parts.append(q)
                            if parts:
                                feats.append((_line_geometry(parts), props[i]))
                        if feats:
                            body += _layer(name, feats)
                    p = out / s / str(z) / str(tx) / f"{ty}.pbf"
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_bytes(body)
                    meta[s]["tiles"] += 1
    return meta


# --------------------------------------------------------------------------- #
# The tiles of the map's layers: built once per content, served, exported
# --------------------------------------------------------------------------- #
def tileset(layers: dict[str, dict]) -> dict:
    """The tiles of ``layers`` (name -> FeatureCollection), built unless already in the cache: {"name":
    "tiles.<content hash>", "minzoom", "maxzoom", "sets": {set: {"bounds", "tiles"}}}."""
    key = hashlib.sha256(json.dumps([VERSION, EXTENT, MINZOOM, MAXZOOM, TOLERANCE, BUFFER, SETS, KEEP, layers],
                                    sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]
    index = TILES / f"{key}.json"
    if index.exists():
        meta = json.loads(index.read_text())
        if (TILES / meta["name"]).is_dir():
            return meta
    tmp = TILES / f"tmp-{key}-{os.getpid()}"
    shutil.rmtree(tmp, ignore_errors=True)
    sets = build(layers, tmp)
    h = hashlib.sha256()
    for p in sorted(tmp.rglob("*.pbf")):
        h.update(str(p.relative_to(tmp)).encode() + b"\0" + p.read_bytes())
    name = f"tiles.{h.hexdigest()[:12]}"
    if (TILES / name).is_dir():
        shutil.rmtree(tmp)
    else:
        tmp.rename(TILES / name)
    meta = {"name": name, "minzoom": MINZOOM, "maxzoom": MAXZOOM, "sets": sets}
    index.write_text(json.dumps(meta))
    return meta


def page_tiles(static: dict[str, dict]) -> dict:
    """What the live map's page needs (DATA.tiles): the tiles of the static layers (``static``: the communes,
    départements and roads, as webmap.static_layers gives them, with the bus routes added), at ``url`` from the page."""
    from .tab_layers import bus_lines_geojson

    meta = tileset({**static, "bus": json.loads(bus_lines_geojson())})
    return {"url": f"page/{meta['name']}", "minzoom": meta["minzoom"], "maxzoom": meta["maxzoom"],
            "sets": {s: {"bounds": v["bounds"]} for s, v in meta["sets"].items()}}


TILE_PATH = re.compile(r"/page/(tiles\.[0-9a-f]{12})/(\w+)/(\d+)/(\d+)/(\d+)\.pbf")


def read(path: str) -> bytes | None:
    """A tile asked for at ``path`` (/page/tiles.<hash>/<set>/<z>/<x>/<y>.pbf), from the cache (None: none)."""
    m = TILE_PATH.fullmatch(path)
    if not m:
        return None
    p = TILES.joinpath(*m.groups()[:-1], f"{m[5]}.pbf")
    return p.read_bytes() if p.is_file() else None


def copy(page: str, folder: Path) -> None:
    """The tiles a page names (page/tiles.<hash>) into ``folder`` (the web version's page/)."""
    for name in sorted(set(re.findall(r"page/(tiles\.[0-9a-f]{12})", page))):
        shutil.copytree(TILES / name, folder / name)
