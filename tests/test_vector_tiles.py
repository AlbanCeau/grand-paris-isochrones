"""The static layers' vector tiles (vector_tiles.py): valid Mapbox Vector Tiles, cut as MapLibre cuts GeoJSON (ticket
#41). Read back here with a small decoder of the format (vector_tile.proto 2.1)."""

from __future__ import annotations

import numpy as np
import pytest

from idf_transit import vector_tiles as vt


def _varint(b: bytes, i: int) -> tuple[int, int]:
    n = s = 0
    while True:
        c = b[i]
        n |= (c & 0x7F) << s
        i += 1
        s += 7
        if c < 0x80:
            return n, i


def _fields(b: bytes) -> list[tuple[int, object]]:
    out, i = [], 0
    while i < len(b):
        key, i = _varint(b, i)
        if key & 7 == 0:
            v, i = _varint(b, i)
        else:
            assert key & 7 == 2, "only varints and length-delimited fields are written"
            n, i = _varint(b, i)
            v, i = b[i:i + n], i + n
        out.append((key >> 3, v))
    return out


def _packed(b: bytes) -> list[int]:
    out, i = [], 0
    while i < len(b):
        v, i = _varint(b, i)
        out.append(v)
    return out


def decode(tile: bytes) -> dict[str, list[dict]]:
    """layer name -> features: {"props", "parts": [[(x, y), ...], ...]} in tile units."""
    layers = {}
    for num, layer in _fields(tile):
        assert num == 3
        f = _fields(layer)
        get = lambda k: [v for n, v in f if n == k]  # noqa: E731
        assert get(15) == [2] and get(5) == [vt.EXTENT]
        keys, values = [k.decode() for k in get(3)], [_fields(v)[0][1].decode() for v in get(4)]
        feats = []
        for feat in get(2):
            g = dict(_fields(feat))
            assert g[3] == 2  # LINESTRING
            tags = _packed(g[2]) if 2 in g else []
            cmd, parts, x, y, i = _packed(g[4]), [], 0, 0, 0
            while i < len(cmd):
                op, count = cmd[i] & 7, cmd[i] >> 3
                i += 1
                assert (op, count) == (1, 1) or (op == 2 and parts)
                for _ in range(count):
                    dx, dy = cmd[i], cmd[i + 1]
                    i += 2
                    x += (dx >> 1) ^ -(dx & 1)
                    y += (dy >> 1) ^ -(dy & 1)
                    if op == 1:
                        parts.append([(x, y)])
                    else:
                        parts[-1].append((x, y))
            feats.append({"props": {keys[tags[k]]: values[tags[k + 1]] for k in range(0, len(tags), 2)},
                          "parts": parts})
        layers[get(1)[0].decode()] = feats
    return layers


def _tile_of(lon: float, lat: float, z: int) -> tuple[int, int, float, float]:
    """The tile at zoom z holding a point, and the point in that tile's units (unrounded)."""
    x, y = vt._mercator(np.array([[lon, lat]]))[0] * (1 << z)
    return int(x), int(y), (x - int(x)) * vt.EXTENT, (y - int(y)) * vt.EXTENT


def _line(coords, **props) -> dict:
    return {"type": "Feature", "properties": props, "geometry": {"type": "LineString", "coordinates": coords}}


def test_a_line_comes_back_as_drawn_at_the_last_zoom(tmp_path):
    """At MAXZOOM: every point kept (no simplification), rounded to whole units, with its properties."""
    pts = [(2.3400 + 0.0007 * k, 48.8600 + 0.0003 * (k % 3)) for k in range(12)]  # ~50 m apart, zig-zag
    layers = {"bus": {"type": "FeatureCollection", "features": [_line(pts, color="#123456", name="left out")]}}
    vt.build(layers, tmp_path, {"base": ["bus"]})
    z = vt.MAXZOOM
    tx, ty, _, _ = _tile_of(*pts[0], z)
    got = decode((tmp_path / "base" / str(z) / str(tx) / f"{ty}.pbf").read_bytes())
    (feat,) = got["bus"]
    assert feat["props"] == {"color": "#123456"}  # KEEP: the style's properties only
    want = [(round(u), round(v)) for u, v in (_tile_of(lon, lat, z)[2:] for lon, lat in pts)]
    assert feat["parts"] == [want]


def test_a_line_across_tiles_is_in_each_with_its_buffer(tmp_path):
    """Clipped to each tile and BUFFER pixels around it; both tiles carry the stretch near their common edge."""
    z = vt.MAXZOOM
    n = 1 << z
    x_edge = 1038 / n  # a tile edge near Paris (Web Mercator x)
    lon = (x_edge - 0.5) * 360
    line = [(lon - 0.01, 48.86), (lon + 0.01, 48.86)]
    vt.build({"communes": {"type": "FeatureCollection", "features": [_line(line)]}}, tmp_path, {"base": ["communes"]})
    ty = _tile_of(lon, 48.86, z)[1]
    buf = vt.BUFFER * vt.EXTENT / vt.TILE_PX
    for tx in (1037, 1038):
        (feat,) = decode((tmp_path / "base" / str(z) / str(tx) / f"{ty}.pbf").read_bytes())["communes"]
        xs = [x for p in feat["parts"] for x, _ in p]
        assert min(xs) >= -buf and max(xs) <= vt.EXTENT + buf
        assert (max(xs) == round(vt.EXTENT + buf)) if tx == 1037 else (min(xs) == round(-buf))


def test_simplified_below_the_last_zoom_and_tiny_lines_left_out(tmp_path):
    """Below MAXZOOM a line loses the points within TOLERANCE pixels of its course (Douglas-Peucker); a line shorter
    than the tolerance is left out."""
    straight = [(2.30 + 0.001 * k, 48.85 + 1e-7 * (k % 2)) for k in range(30)]  # straight to a hair
    tiny = [(2.31, 48.84), (2.31 + 1e-6, 48.84)]
    fc = {"type": "FeatureCollection", "features": [_line(straight, color="a"), _line(tiny, color="b")]}
    vt.build({"bus": fc}, tmp_path, {"base": ["bus"]})
    z = vt.MAXZOOM - 2
    tx, ty, _, _ = _tile_of(*straight[0], z)
    feats = decode((tmp_path / "base" / str(z) / str(tx) / f"{ty}.pbf").read_bytes())["bus"]
    assert [f["props"]["color"] for f in feats] == ["a"]
    assert sum(len(p) for p in feats[0]["parts"]) == 2  # its two ends


def test_polygons_are_tiled_as_their_rings_and_every_tile_of_the_bounds_is_written(tmp_path):
    ring = [(2.30, 48.80), (2.40, 48.80), (2.40, 48.90), (2.30, 48.90), (2.30, 48.80)]
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"nom": "x"}, "geometry": {"type": "Polygon", "coordinates": [ring]}}]}
    meta = vt.build({"departements": fc}, tmp_path, {"base": ["departements"]})
    w, s, e, n = meta["base"]["bounds"]
    assert w <= 2.30 and s <= 48.80 and e >= 2.40 and n >= 48.90 and max(abs(w - 2.30), abs(e - 2.40)) < 1e-5
    files = sorted(tmp_path.rglob("*.pbf"))
    assert len(files) == meta["base"]["tiles"]
    for z in range(vt.MINZOOM, vt.MAXZOOM + 1):  # the ring's box at each zoom, inside tiles empty but written
        x0, y1, _, _ = _tile_of(2.30, 48.80, z)
        x1, y0, _, _ = _tile_of(2.40, 48.90, z)
        assert len(list((tmp_path / "base" / str(z)).rglob("*.pbf"))) == (x1 - x0 + 1) * (y1 - y0 + 1)
    tx, ty, _, _ = _tile_of(2.30, 48.85, vt.MAXZOOM)  # on the ring's west side
    (feat,) = decode((tmp_path / "base" / str(vt.MAXZOOM) / str(tx) / f"{ty}.pbf").read_bytes())["departements"]
    assert feat["props"] == {} and feat["parts"]


def test_tiles_without_lines_are_written_empty(tmp_path):
    """Two short lines far apart: the tiles between them hold nothing, and are written (empty: no 404 on the map)."""
    fc = {"type": "FeatureCollection", "features": [_line([(2.0, 48.6), (2.001, 48.6)]), _line([(2.6, 49.0), (2.601, 49.0)])]}
    vt.build({"communes": fc}, tmp_path, {"base": ["communes"]})
    z = vt.MAXZOOM
    tx, ty, _, _ = _tile_of(2.3, 48.8, z)
    assert (tmp_path / "base" / str(z) / str(tx) / f"{ty}.pbf").read_bytes() == b""


def test_tile_addresses_are_read_only_inside_the_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(vt, "TILES", tmp_path)
    (tmp_path / "tiles.0123456789ab" / "base" / "7" / "64").mkdir(parents=True)
    (tmp_path / "tiles.0123456789ab" / "base" / "7" / "64" / "44.pbf").write_bytes(b"x")
    assert vt.read("/page/tiles.0123456789ab/base/7/64/44.pbf") == b"x"
    for bad in ("/page/tiles.0123456789ab/base/7/64/45.pbf", "/page/tiles.0123456789ab/../7/64/44.pbf",
                "/page/tiles.0123456789ab/base/7/64/44.pbf/..", "/page/tiles.xyz/base/7/64/44.pbf"):
        assert vt.read(bad) is None


@pytest.mark.needs("grid")
def test_the_live_page_names_its_tiles_and_the_static_map_keeps_geojson():
    from idf_transit import webmap

    live = webmap.build_payload(live=True)
    assert live["tiles"]["url"].startswith("page/tiles.") and "communes" not in live
    assert set(live["tiles"]["sets"]) == set(vt.SETS)
    assert (vt.TILES / live["tiles"]["url"].split("/")[1] / "base").is_dir()
    static = webmap.build_payload()
    assert "tiles" not in static and static["communes"]["type"] == "FeatureCollection"
