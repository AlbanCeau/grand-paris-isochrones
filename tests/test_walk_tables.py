"""Rust port of R5's stop distance tables (idf_raptor.WalkGraph), on tiny
graphs. The full check (all 300 M entries identical to R5's) is in the README."""

import idf_raptor
import numpy as np

WALK, LINK = 32768, 16384


def tables(edges, n, origins, limit_mm=2_000_000):
    """edges: (from, to, mm, flags forward, flags backward) per edge pair."""
    f, t, mm, ff, fb = map(np.array, zip(*edges))
    flags = np.stack([ff, fb], 1).ravel().astype(np.int32)
    g = idf_raptor.WalkGraph(f.astype(np.int32), t.astype(np.int32), mm.astype(np.int32), flags, n)
    off, v, d = g.distance_tables(np.array(origins, np.int32), limit_mm)
    return [dict(zip(v[off[i]:off[i + 1]].tolist(), d[off[i]:off[i + 1]].tolist())) for i in range(len(origins))]


def test_origin_only_when_reached_back():
    # 0 - 1 street; the origin appears via the U-turn, at twice the edge length
    assert tables([(0, 1, 100, WALK, WALK)], 2, [0]) == [{1: 100, 0: 200}]


def test_no_two_link_edges_in_a_row():
    # stop 0 -link- 1 -link- 2: the second link edge can't follow the first
    # (and the U-turn back to the stop is itself a second link edge)
    e = [(0, 1, 10, WALK | LINK, WALK | LINK), (1, 2, 10, WALK | LINK, WALK | LINK)]
    assert tables(e, 3, [0]) == [{1: 10}]


def test_limit_inclusive_and_walk_only():
    e = [(0, 1, 1000, WALK, WALK), (1, 2, 1000, WALK, WALK), (0, 3, 5, 0, 0)]
    assert tables(e, 4, [0], limit_mm=2000) == [{0: 2000, 1: 1000, 2: 2000}]


def test_one_way_and_unlinked():
    e = [(0, 1, 50, WALK, 0)]
    assert tables(e, 2, [0, 1, -1]) == [{1: 50}, {}, {}]


# --------------------------------------------------------------------------- #
# WalkGraph.walk_times: R5's walk search from an origin split, in seconds
# --------------------------------------------------------------------------- #
UNREACHED = 2**31 - 1


def graph(edges, n):
    f, t, mm, ff, fb = map(np.array, zip(*edges))
    flags = np.stack([ff, fb], 1).ravel().astype(np.int32)
    return idf_raptor.WalkGraph(f.astype(np.int32), t.astype(np.int32), mm.astype(np.int32), flags, n)


SPEED = float(np.float32(1.333))  # what walk_from_split passes


def test_walk_seconds_round_up_per_edge():
    # (int) ceil(m / speed) per edge, at least one second
    g = graph([(0, 1, 100_000, WALK, WALK), (1, 2, 1, WALK, WALK)], 3)
    t = g.walk_times([(0, 0)], SPEED, 10_000)
    assert t.tolist() == [0, int(np.ceil(100 / SPEED)), int(np.ceil(100 / SPEED)) + 1]


def test_two_seeds_and_strict_limit():
    # the origin's edge ends: vertex 1 at 30 s, vertex 0 at 50 s; a chain 0 - 2 - 3 beyond
    g = graph([(0, 1, 40_000, WALK, WALK), (0, 2, 40_000, WALK, WALK), (2, 3, 40_000, WALK, WALK)], 4)
    edge = int(np.ceil(40 / SPEED))  # 31 s
    t = g.walk_times([(1, 30), (0, 50)], SPEED, 10_000)
    assert t.tolist() == [50, 30, 50 + edge, 50 + 2 * edge]
    # strictly below the limit: a vertex at exactly the limit is not reached
    t = g.walk_times([(1, 30), (0, 50)], SPEED, 50 + 2 * edge)
    assert t.tolist() == [50, 30, 50 + edge, UNREACHED]


def test_one_way_and_unreached():
    g = graph([(0, 1, 10_000, WALK, 0), (2, 3, 10_000, WALK, WALK)], 4)
    assert g.walk_times([(1, 0)], SPEED, 10_000).tolist() == [UNREACHED, 0, UNREACHED, UNREACHED]
    assert g.walk_times([(0, 0)], SPEED, 10_000).tolist() == [0, 8, UNREACHED, UNREACHED]


def test_no_two_link_edges_in_a_row_for_walks():
    e = [(0, 1, 10_000, WALK | LINK, WALK | LINK), (1, 2, 10_000, WALK | LINK, WALK | LINK)]
    assert graph(e, 3).walk_times([(0, 0)], SPEED, 10_000).tolist() == [0, 8, UNREACHED]
