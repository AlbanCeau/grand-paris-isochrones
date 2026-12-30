"""Rust port of R5's findSplit (idf_raptor.Snapper), on tiny street layers. The
full check (every grid centroid and random points identical to R5's) is
scripts/verify_bundle.py."""

import numpy as np
import idf_raptor

WALK, LINK, LINKABLE = 32768, 16384, 1 << 20
OK = WALK | LINKABLE


def snapper(vertices, edges, geoms=None):
    """vertices: (lat, lon) degrees; edges: (from, to, mm, flags fwd, flags back)."""
    lat = np.array([int(v[0] * 1e7) for v in vertices], np.int32)
    lon = np.array([int(v[1] * 1e7) for v in vertices], np.int32)
    f, t, mm, ff, fb = map(np.array, zip(*edges))
    geoms = geoms or [[] for _ in edges]
    off = np.zeros(len(edges) + 1, np.int64)
    off[1:] = np.cumsum([len(g) for g in geoms])
    flat = np.array([x for g in geoms for x in g], np.int32)
    flags = np.stack([ff, fb], 1).ravel().astype(np.int32)
    return idf_raptor.Snapper(lat, lon, f.astype(np.int32), t.astype(np.int32), mm.astype(np.int32), flags, off, flat)


def test_cos_lat_is_commons_math():
    # FastMath.cos(FastMath.toRadians(lat)) as the JVM computes it (libm differs in the last bit)
    assert idf_raptor.cos_lat(48.85) == 0.6580326035166145
    assert idf_raptor.cos_lat(49.2341567) == 0.6529692076688653
    assert idf_raptor.cos_lat(2.5) == 0.9990482215818578


def test_split_in_the_middle():
    # an east-west street of ~147 m at 48.85 N; a point 50 m north of its middle
    s = snapper([(48.85, 2.35), (48.85, 2.352)], [(0, 1, 146_500, OK, OK)])
    sp = s.find_split(48.85 + 50 / 111111.111, 2.351)
    assert sp["edge"] == 0 and sp["vertex0"] == 0 and sp["vertex1"] == 1
    assert abs(sp["distance_to_edge_mm"] - 50_000) < 10
    assert abs(sp["distance0_mm"] - 73_100) < 200 and sp["distance0_mm"] + sp["distance1_mm"] == 146_500


def test_out_of_range_and_unlinkable():
    s = snapper([(48.85, 2.35), (48.85, 2.352)], [(0, 1, 146_500, OK, OK)])
    assert s.find_split(48.87, 2.351) is None  # 2.2 km away
    for flags in [(WALK, WALK), (OK | LINK, OK | LINK), (OK, LINKABLE)]:  # not linkable, a link, one way not walkable
        assert snapper([(48.85, 2.35), (48.85, 2.352)], [(0, 1, 146_500, *flags)]).find_split(48.8501, 2.351) is None


def test_nearest_edge_and_ties():
    v = [(48.85, 2.35), (48.85, 2.352), (48.851, 2.35), (48.851, 2.352)]
    s = snapper(v, [(0, 1, 146_500, OK, OK), (2, 3, 146_500, OK, OK)])
    assert s.find_split(48.8502, 2.351)["edge"] == 0
    assert s.find_split(48.8508, 2.351)["edge"] == 2  # edges are numbered by pair: pair 1 = edge 2
    # the same street twice: the lower edge wins
    s = snapper(v[:2], [(0, 1, 146_500, OK, OK), (0, 1, 146_500, OK, OK)])
    assert s.find_split(48.8502, 2.351)["edge"] == 0


def test_intermediate_points_and_batch():
    # an L-shaped street through an intermediate point (48.85, 2.352)
    s = snapper([(48.85, 2.35), (48.852, 2.352)], [(0, 1, 368_800, OK, OK)], geoms=[[488_500_000, 23_520_000]])
    sp = s.find_split(48.851, 2.3523)
    assert sp["seg"] == 1 and sp["distance0_mm"] > 146_000
    rows = s.find_splits(np.array([48.851, 48.9]), np.array([2.3523, 2.35]))
    assert rows[0].tolist() == [sp[k] for k in ("edge", "seg", "vertex0", "vertex1", "distance0_mm", "distance1_mm",
                                                 "distance_to_edge_mm")]
    assert rows[1, 0] == -1
