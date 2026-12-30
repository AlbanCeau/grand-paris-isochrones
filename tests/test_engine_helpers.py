"""The engine's pure numpy helpers (the bundle path is built from them), on
hand-made inputs. Their R5 identity is in test_bundle_reference / test_fastraptor."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from idf_transit.engine import (
    UNREACHED,
    WalkLimits,
    cut_vertex_times,
    reached_stops,
    walk_from_split,
)
from idf_transit.settings import Model
from idf_transit.stations import access_through

U = UNREACHED


def test_cut_vertex_times_keeps_r5s_initial_states():
    vt = np.array([5, 40, 100, 150, U], np.int32)
    initial = {2: 100, 3: 150}  # the ends of the origin's edge
    # strictly below the limit; the cut removed something, so the initial states come back
    assert cut_vertex_times(vt, initial, 100).tolist() == [5, 40, 100, 150, U]
    assert cut_vertex_times(vt, {0: 5, 1: 40}, 100).tolist() == [5, 40, U, U, U]
    # nothing cut: unchanged, the initial states are not added
    assert cut_vertex_times(np.array([5, 40, U], np.int32), {2: 7}, 100).tolist() == [5, 40, U]


def test_reached_stops_in_stop_order():
    vt = np.array([U, 12, 30, U, 7], np.int32)
    stops, secs = reached_stops(vt, stop_vertex=np.array([4, 0, 2, 1]), stop=np.array([10, 11, 12, 13]))
    assert stops.tolist() == [10, 12, 13] and secs.tolist() == [7, 30, 12]


def test_a_stop_without_a_street_is_not_reached():
    """-1 is no vertex, not numpy's last one (R5 skips the stop)."""
    vt = np.array([U, 12, 7], np.int32)
    stops, secs = reached_stops(vt, stop_vertex=np.array([1, -1, 2]), stop=np.array([10, 11, 12]))
    assert stops.tolist() == [10, 12] and secs.tolist() == [12, 7]


def test_the_build_refuses_a_walk_to_a_stop_without_a_street():
    """bundle.check_stops_without_street, after each network build: stops 11 (nothing) and 12 (its entrances) have no street."""
    from types import SimpleNamespace

    from idf_transit.bundle import check_stops_without_street

    def net(walked, entrances=object()):
        return SimpleNamespace(folder=Path("net"), stop=np.array([10, 11, 12]), stop_vertex=np.array([4, -1, -1]), entrances=entrances,
                               pathways=(None, None, None, np.array([12])), vertex_fixed=(np.array([488600000]), np.array([23400000])),
                               _access=lambda lat, lon: walked and (np.array(walked), np.zeros(len(walked)), None))

    assert check_stops_without_street(net([10, 12]), np.array([10, 12])).tolist() == [11, 12]
    assert check_stops_without_street(net(None), np.array([10])).tolist() == [11, 12]  # no street near the last vertex
    for walked, table, entrances in (([10, 11], [10], object()), ([10], [10, 11], object()), ([12], [10], None)):
        with pytest.raises(RuntimeError, match="without a street"):
            check_stops_without_street(net(walked, entrances), np.array(table))


@pytest.mark.needs("stepfree")
def test_the_build_s_check_walks_on_a_step_free_network(tmp_path, monkeypatch):
    """add_cells opens the bundle without its grid, so without a walk: a step-free network has a stop its check walks for."""
    import json
    import shutil

    from idf_transit import bundle

    built = bundle.path_for("current-stepfree")
    net = tmp_path / built.name
    net.mkdir()
    for f in built.iterdir():  # as the build leaves it: the grid's linkage, no table yet
        if f.name not in ("grid", "grid_r5", "settings.json"):
            (net / f.name).symlink_to(f)
    (net / "grid").mkdir()
    for f in (built / "grid").glob("link*.npy"):
        shutil.copy(f, net / "grid")
    (net / "settings.json").write_text(json.dumps(json.loads((built / "settings.json").read_text()) | {"cells": []}))
    monkeypatch.setattr(bundle, "cell_tables", lambda b: {k: np.load(built / "grid" / f"{k}.npy") for k in ("offsets", "stops", "costs")})
    walks, access = [], bundle.Bundle._access
    monkeypatch.setattr(bundle.Bundle, "_access", lambda b, *at: walks.append(access(b, *at)) or walks[-1])
    bundle.add_cells(net)
    assert len(walks) == 1 and len(walks[0][0])  # the walk was made, from the last vertex, and led to stops
    assert json.loads((net / "settings.json").read_text())["cells"] == ["stops"]


class FakeGraph:
    def walk_times(self, seeds, speed, limit):
        self.args = (seeds, speed, limit)
        return np.zeros(3, np.int32)


def split(d0, d1, to_edge, v0=0, v1=1):
    return {"vertex0": v0, "vertex1": v1, "distance0_mm": d0, "distance1_mm": d1, "distance_to_edge_mm": to_edge}


def test_walk_from_split_seeds_as_r5():
    g = FakeGraph()
    speed = 1.333
    _, initial = walk_from_split(split(10_999, 50_500, 2_999), g, speed, off_street_mm_per_s=1333, limit_s=1800)
    off = 2_999 // 1333  # off-street: whole seconds by integer division
    t0 = off + int(np.float32(10) / np.float32(speed))  # on-street: whole metres, float32, truncated
    t1 = off + int(np.float32(50) / np.float32(speed))
    seeds, sp, limit = g.args
    assert seeds == [(1, t1), (0, t0)] and initial == {0: t0, 1: t1}
    assert sp == float(np.float32(speed)) and limit == 1800
    # both ends on one vertex: the smaller time; no limit: int32 max
    _, initial = walk_from_split(split(0, 4_000, 0, v0=2, v1=2), g, speed, 1333, limit_s=0)
    assert initial == {2: 0} and g.args[2] == 2**31 - 1


def test_access_through_entrances():
    speed = 1333  # mm/s
    # pathways (entrance, stop, mm): station stop 5 through entrances 0 and 1, stop 6 through entrance 2
    ent, stop, mm = np.array([0, 1, 2]), np.array([5, 5, 6]), np.array([40_000, 4_000, 1_000], np.int64)
    station_stops = np.array([5, 6], np.int32)
    to_entrance = np.array([100, 120, U], np.int32)  # entrance 2 not reached
    stops, secs = access_through(np.array([9, 5, 3], np.int32), np.array([50, 10, 70], np.int32), to_entrance,
                                 speed, 1800, ent, stop, mm, station_stops)
    # 5: best of 100 + 30 and 120 + 3 (its own street walk of 10 s is replaced); 6: dropped; sorted by stop
    assert stops.tolist() == [3, 5, 9] and secs.tolist() == [70, 123, 50]
    # at the limit: dropped (strictly below)
    stops, _ = access_through(np.array([9], np.int32), np.array([50], np.int32), to_entrance, speed, 123,
                              ent, stop, mm, station_stops)
    assert stops.tolist() == [9]


def test_small_constructors():
    assert WalkLimits.uniform(30) == WalkLimits(30, 30, 30, 30)
    assert Model().for_engine("rust") == Model()
    assert Model().for_engine("r5") == Model(transfers="r5", service_days="r5", pathways=False, cells="centre")
