"""Heights read in a point cloud (ticket #58), on small synthetic scenes: no download, no laspy."""

from __future__ import annotations

import csv

import numpy as np
import pytest
from shapely.geometry import LineString, Polygon

from idf_transit import lidar


def cloud(*parts) -> lidar.Cloud:
    """parts: (x0, x1, y0, y1, height or function of x and y, class), a point every 20 cm."""
    out = []
    for x0, x1, y0, y1, z, c in parts:
        x, y = (v.ravel() for v in np.meshgrid(np.arange(x0, x1, 0.2), np.arange(y0, y1, 0.2)))
        h = z(x, y) if callable(z) else np.full(len(x), float(z))
        out.append((x, y, h, np.full(len(x), c), np.zeros(len(x))))
    return lidar.Cloud(*(np.concatenate(v) for v in zip(*out)))


def test_tile_names_use_the_north_west_corner():
    assert lidar.tile_names(629370, 6856700, 629710, 6856880) == ["0629_6857"]
    assert lidar.tile_names(629900, 6856900, 630100, 6857100) == ["0629_6857", "0629_6858", "0630_6857", "0630_6858"]


@pytest.mark.parametrize("z, up, down", [
    ([0, 1, 2, 3], 3, 0),
    ([4, 0, 0, 4.5], 4.5, 4),
    ([0, 0.1, -0.1, 0.1, 0], 0, 0),  # noise
    ([0, 2, 1.9, 4], 4, 0),  # a dip smaller than the tolerance
    ([0, -0.2, 3], 3.2, 0),
])
def test_climb(z, up, down):
    assert lidar.climb(z) == pytest.approx((up, down))


def test_unseen_vertices_follow_a_steady_slope():
    z = lidar.fill_nodes({"a": 0.0, "d": 6.0}, [("a", "b", 10), ("b", "c", 30), ("c", "d", 20), ("x", "y", 5)])
    assert z["b"] == pytest.approx(1.0) and z["c"] == pytest.approx(4.0)
    assert "x" not in z  # linked to nothing seen


def test_a_changed_tile_is_refused(tmp_path):
    row = {"tile": "0629_6857", "bytes": "10", "sha256": "aa"}
    lidar.check(row, "aa", 10)
    with pytest.raises(SystemExit, match="republished"):
        lidar.check(row, "bb", 10)


def test_fetch_checks_a_file_against_the_manifest(tmp_path):
    m = tmp_path / "tiles.csv"
    with open(m, "w", newline="") as fh:
        w = csv.DictWriter(fh, lidar.FIELDS)
        w.writeheader()
        w.writerow({"tile": "0001_0002", "url": "https://example.invalid/t.laz", "bytes": 3, "sha256": "0" * 64})
    (tmp_path / "t.laz").write_bytes(b"abc")
    with pytest.raises(SystemExit, match="0001_0002"):
        lidar.fetch("0001_0002", tmp_path, m)


def test_platform_height_ignores_a_footbridge_and_benches():
    track = LineString([(0, 0), (200, 0)])
    slope = lambda x, y: 50 + 0.01 * x  # noqa: E731
    c = cloud((0, 200, -1.5, 1.5, slope, 2), (0, 200, 1.7, 5, lambda x, y: 50.55 + 0.01 * x, 2),
              (90, 94, -5, 8, 57, 17), (20, 22, 2, 3, 51.5, 2))
    h = lidar.platform_height(c, Polygon([(0, 1.7), (200, 1.7), (200, 5), (0, 5)]), track)
    assert h["z"] == pytest.approx(51.55, abs=0.02)
    assert h["range"] == pytest.approx([50.55, 52.55], abs=0.05)
    assert h["above_rail"] == pytest.approx(0.55, abs=0.06)


def test_a_bridge_beside_another_is_measured_from_the_ground():
    """The neighbour's deck, 10 m along the track, isn't the ground (Fontenay-le-Fleury: 5.6 m read instead of 8)."""
    track = LineString([(-40, 0), (40, 0)])
    c = cloud((-40, 40, -10, 10, 100, 2), (-1.5, 1.5, -10, 10, 108, 17), (6, 18, -10, 10, 108.2, 17))
    r = lidar.crossing(c, lidar.Reader(c), LineString([(0, -10), (0, 10)]), track, rail=True)
    assert r["height"] == pytest.approx(8.0, abs=0.05)


def test_path_through_an_underpass():
    """Forecourt at 4 m, stairs down to 0, a tunnel under the tracks at 4 m, stairs up to the far platform at 4 m."""
    xy = {1: (0, 0), 2: (10, 0), 3: (12, 0), 4: (32, 0), 5: (34, 0), 6: (44, 0)}
    osm = {"nodes": {k: [0, 0, {}] for k in xy},
           "ways": [{"id": 10, "tags": {"highway": "steps"}, "refs": [1, 2]}, {"id": 11, "tags": {"highway": "footway"}, "refs": [2, 3]},
                    {"id": 12, "tags": {"highway": "footway", "tunnel": "yes"}, "refs": [3, 4]},
                    {"id": 13, "tags": {"highway": "footway"}, "refs": [4, 5]}, {"id": 14, "tags": {"highway": "steps"}, "refs": [5, 6]},
                    {"id": 15, "tags": {"highway": "footway", "access": "private"}, "refs": [1, 6]}]}
    c = cloud((-5, 0, -3, 3, 4, 2), (0, 10, -3, 3, lambda x, y: 4 - 0.4 * x, 2), (10, 12, -3, 3, 0, 2), (12, 32, -3, 3, 4, 2),
              (32, 34, -3, 3, 0, 2), (34, 44, -3, 3, lambda x, y: 0.4 * (x - 34), 2), (44, 50, -3, 3, 4, 2))
    p = lidar.Paths(osm, xy, lidar.Reader(c), (-10, -10, 60, 10))
    assert p.attach("door", (0.5, 1)) == pytest.approx(1.0)
    assert p.attach("far", (0, 40)) is None
    p.read()
    r = p.route("door", {6})
    assert not r["guess"]
    assert r["ways"] == [10, 11, 12, 13, 14]  # not by the private way
    assert r["length"] == pytest.approx(43.5)
    assert r["unseen"] >= 20
    assert lidar.climb(r["z"]) == pytest.approx((4, 4), abs=0.45)
    assert p.z[3] == pytest.approx(0, abs=0.3)  # the tunnel's mouth, not the ground above it


def test_an_underpass_whose_stairs_are_roofed_is_not_trusted():
    """Nothing read on the stairs: the tunnel would come out level with the ground above it."""
    xy = {1: (0, 0), 2: (10, 0), 3: (30, 0), 4: (40, 0)}
    osm = {"nodes": {k: (0, 0, {}) for k in xy},
           "ways": [{"id": 10, "tags": {"highway": "steps", "covered": "yes"}, "refs": [1, 2]},
                    {"id": 11, "tags": {"highway": "footway", "tunnel": "yes"}, "refs": [2, 3]},
                    {"id": 12, "tags": {"highway": "steps", "covered": "yes"}, "refs": [3, 4]},
                    {"id": 13, "tags": {"highway": "footway"}, "refs": [4, 5]}, {"id": 14, "tags": {"highway": "footway"}, "refs": [6, 1]}]}
    xy |= {5: (50, 0), 6: (-10, 0)}
    osm["nodes"] |= {5: (0, 0, {}), 6: (0, 0, {})}
    c = cloud((-12, 52, -3, 3, 4, 2))
    p = lidar.Paths(osm, xy, lidar.Reader(c), (-20, -10, 60, 10))
    p.read()
    assert p.route(6, {5})["guess"]


def test_the_tile_cache_is_capped(tmp_path):
    import os

    for k in range(4):
        f = tmp_path / f"{k}.laz"
        f.write_bytes(b"x" * 100)
        os.utime(f, (k, k))
    lidar.trim(tmp_path, keep=(tmp_path / "0.laz",), gb=250e-9)
    assert sorted(f.name for f in tmp_path.iterdir()) == ["0.laz", "3.laz"]
