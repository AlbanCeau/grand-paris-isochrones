"""Whole matrices by the backward pass (matrix_pass, ticket #82) are the search's, byte for byte, and whatever the pass
can't do falls back on the search. A made-up region: no data needed. The pass itself, against the search on random
timetables and case by case: rust/idf_raptor/src/backward.rs."""

from __future__ import annotations

import datetime as dt
import functools
import importlib.util
import logging
import threading
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from idf_transit import allpairs, bundle, census, isochrones, matrix_pass, network, on_foot, settings

POINTS, STOPS, FAR = 900, 120, np.iinfo(np.int32).max


def _timetable(rng, fast: int = 2, **change) -> dict:
    """25 lines of 4 to 9 stops, a trip every 4 to 15 minutes from 7:00 to 11:00. On ``fast`` of them, some trips
    overtake the one before."""
    pats, n_trips, dep, arr, ordered = [], [], [], [], []
    for k in range(25):
        stops = rng.choice(STOPS, rng.integers(4, 10), replace=False)
        ride = rng.integers(90, 400, len(stops) - 1)
        starts = np.arange(7 * 3600 + rng.integers(600), 11 * 3600, rng.integers(4, 16) * 60)
        times = starts[:, None] + np.r_[0, np.cumsum(ride)]
        if k < fast:
            times[::3] = starts[::3, None] + np.r_[0, np.cumsum(ride // 4)]
        pats.append(stops)
        n_trips.append(len(starts))
        dep.append((times + 20).ravel())
        arr.append(times.ravel())
        ordered.append(bool((np.diff(times, axis=0) >= 0).all()))
    lens = [len(p) for p in pats]
    of = [np.flatnonzero([s in p for p in pats]) for s in range(STOPS)]
    walks = [np.c_[rng.choice(STOPS, 2), rng.integers(50_000, 900_000, 2)].ravel() for _ in range(STOPS)]
    n = sum(lens)
    return dict(pattern_offsets=np.r_[0, np.cumsum(lens)], pattern_stops=np.concatenate(pats).astype(np.int32),
                pickup=np.ones(n, bool), dropoff=np.ones(n, bool), running=np.ones(25, bool), no_overtaking=np.array(ordered),
                n_trips=np.array(n_trips), time_offsets=np.r_[0, np.cumsum(np.array(n_trips) * lens)][:-1],
                departures=np.concatenate(dep).astype(np.int32), arrivals=np.concatenate(arr).astype(np.int32),
                stop_pattern_offsets=np.r_[0, np.cumsum([len(x) for x in of])], stop_patterns=np.concatenate(of).astype(np.int32),
                street_transfer_offsets=np.arange(STOPS + 1) * 4, street_transfers=np.concatenate(walks).astype(np.int32),
                gtfs_transfer_offsets=np.zeros(STOPS + 1, np.int64), gtfs_transfers=np.zeros(0, np.int32)) | change


class _Query:
    """The walks from a point (its latitude: its number) to stops, and to every other point: ``access`` for the search
    ``stops_from`` (the pass from the cells' centres) and ``walks_to`` for the pass, from one table of seconds. ``whole``: the
    walks without the 30 minutes, some over the trip's 120, for the step on foot (on_foot.py)."""

    def __init__(self, rng):
        self.direct = np.where(rng.random((POINTS, POINTS)) < 0.02, rng.integers(0, 1800, (POINTS, POINTS)), FAR).astype(np.int32)
        self.linked = rng.random(POINTS) > 0.01
        self.near = [(np.sort(rng.choice(STOPS, k, replace=False)).astype(np.int32), rng.integers(0, 1800, k).astype(np.int32))
                     for k in rng.integers(0, 5, POINTS)]
        far = np.random.default_rng(88)
        self.whole = np.where(self.direct < FAR, self.direct, np.where(far.random((POINTS, POINTS)) < 0.1, far.integers(
            1800, 9000, (POINTS, POINTS)), FAR)).astype(np.int32)

    def access(self, lat, lon):
        i = int(lat)
        return (*self.near[i], self.direct[i]) if self.linked[i] else None

    def stops_from(self, lat, lon, threads):
        near = [self.near[int(i)] if self.linked[int(i)] else (np.zeros(0, np.int32),) * 2 for i in lat]
        return np.r_[0, np.cumsum([len(x[0]) for x in near])].astype(np.int64), *(np.concatenate([x[k] for x in near]) for k in (0, 1))

    def walks_to(self, lat, lon, points, threads, table=None):
        i = lat.astype(int)
        d = np.where(self.linked[i, None], (self.direct if table is None else table)[i][:, points], FAR)
        o, p = np.nonzero(d < FAR)
        return (np.r_[0, np.cumsum(np.bincount(o, minlength=len(i)))].astype(np.int64), p.astype(np.int32),
                (d[o, p] // 60).astype(np.uint8), self.linked[i])


class _Places:
    """The step on foot (idf_raptor.Places), from the made-up table."""

    def __init__(self, query, cells, lat, lon):
        self.query, self.cells = query, cells

    def faster_on_foot(self, lat, lon, minutes):
        i = lat.astype(int)
        d = np.where(self.query.linked[i, None], self.query.whole[i][:, self.cells], FAR)
        np.copyto(minutes, (d // 60).astype(np.uint8), where=d < 60 * np.minimum(minutes, 120).astype(int))


@pytest.fixture
def region(tmp_path, monkeypatch):
    """A Bundle's own code on the made-up region (CPU), and the matrix's 700 cells and 150 more."""
    import idf_raptor

    rng = np.random.default_rng(82)
    (tmp_path / "grid").mkdir()
    for i in range(6):
        np.save(tmp_path / "grid" / f"link{i}.npy", np.full(POINTS, -1 if i == 0 else 0, np.int32))
    k = rng.integers(0, 4, POINTS)
    b = bundle.Bundle.__new__(bundle.Bundle)
    b.folder, b._gpu, b.walk_mm, b.off_mm = tmp_path, False, 1000, 1000
    b.s = dict(max_trip_min=120, max_walk_min=30, window_min=60, percentiles=[50.0], max_rides=8, board_wait_sec=60, n_points=POINTS,
               pathways=True)
    b.cells = "stops"
    b._table, b._leaving = (_unique(np.r_[0, np.cumsum(k)], rng.integers(0, STOPS, k.sum()).astype(np.int32),
                                    rng.integers(0, 2_000_000, k.sum()).astype(np.int32)) for _ in range(2))  # reached one way, left another
    b._centres = (np.arange(POINTS, dtype=float), np.zeros(POINTS))
    b._lock = threading.RLock()
    b.query = _Query(rng)
    b.query_with = lambda limit: SimpleNamespace(walks_to=lambda *a: b.query.walks_to(*a, table=b.query.whole))
    monkeypatch.setattr(idf_raptor, "Places", _Places)
    b.timetable_of = lambda **x: idf_raptor.Transit(n_stops=STOPS, **{q: v.astype(np.int64) if q.endswith("offsets") or q == "n_trips" else v
                                                                       for q, v in _timetable(np.random.default_rng(5), **x).items()})
    now = b.timetable_of()
    b.transit = lambda day: now
    monkeypatch.setattr(bundle.Bundle, "_use_gpu", lambda self: False)
    grid = {"pop": SimpleNamespace(to_numpy=lambda t=float: w[0]), "jobs": SimpleNamespace(to_numpy=lambda t=float: w[1])}
    w = rng.random((2, POINTS)) * 1000  # sums that depend on their order
    monkeypatch.setattr(census, "load_grid", lambda: grid)
    monkeypatch.setattr(allpairs, "load_grid", lambda: grid)
    xy = SimpleNamespace(to_numpy=lambda: np.arange(POINTS, dtype=float))
    monkeypatch.setattr(isochrones, "grid_destinations", lambda: SimpleNamespace(geometry=SimpleNamespace(x=xy, y=xy)))
    some = rng.permutation(POINTS)
    monkeypatch.setattr(allpairs, "cells", lambda: np.sort(some[:700]))
    monkeypatch.setattr(allpairs, "extra_reach", lambda mx: [allpairs.ExtraReach(mx, "neighbours", np.sort(some[700:830])),
                                                              allpairs.ExtraReach(mx, "rail", np.sort(some[830:850]))])
    monkeypatch.setattr(matrix_pass, "_together", lambda c: np.random.default_rng(len(c)).permutation(len(c)))
    monkeypatch.setattr(matrix_pass, "WORTH", 1)
    monkeypatch.setattr(matrix_pass, "SAMPLE", 60)
    monkeypatch.setattr(allpairs.MatrixSpec, "for_scenario", classmethod(
        lambda cls, departure=None, max_minutes=120, scenario=None, delays=None: cls(settings.Model(), dt.datetime(2026, 12, 8, 8), max_minutes)))
    monkeypatch.setattr(network, "network_file", lambda scenario=None: Path("/x/made-up.transport_network"))
    monkeypatch.setattr(allpairs.Matrix, "_bundle", lambda self: b)

    def matrix(name: str, how: str = "pass", files=("matrix.idx.npy", "matrix.u8z")):
        monkeypatch.setattr(allpairs, "DIR", tmp_path / name)
        monkeypatch.setattr(settings, "_CURRENT", [settings.Settings(runtime=settings.Runtime(matrices=how))])
        d = allpairs.compute()
        assert sorted(p.name for p in d.iterdir()) == sorted(
            ["done_rows.npy", *files, "reach.f32", "reach_done.npy", "settings.json"]
            + [f"reach_{x}{y}" for x in ("neighbours", "rail") for y in (".f32", "_done.npy")] + ["reach_rail_cells.npy"]), "no file left behind"
        mx = allpairs.Matrix.open()
        assert mx.done.all() and mx.reach_done.all() and all(e.done.all() for e in allpairs.extra_reach(mx))
        return np.asarray(mx.m), {f.name: f.read_bytes() for f in d.glob("*.f32")}, d

    b.matrix = matrix
    return b


def _unique(off, stops, costs):
    """A stop once per cell, as in a real table."""
    keep = np.zeros(len(stops), bool)
    for a, z in zip(off[:-1], off[1:]):
        keep[a + np.unique(stops[a:z], return_index=True)[1]] = True
    n = np.r_[0, np.cumsum(keep)]
    return n[off], stops[keep], costs[keep]


def _same(x, y):
    assert np.array_equal(x[0], y[0]) and x[1] == y[1], "minutes and curves, byte for byte"


def test_the_whole_matrix_is_the_searchs(region, caplog):
    caplog.set_level(logging.INFO)
    want = region.matrix("search", "search")
    assert "backward pass" not in caplog.text
    assert 0.2 < (want[0] < 255).mean() < 0.99
    _same(region.matrix("pass"), want)
    assert "by the backward pass" in caplog.text and "by the search" not in caplog.text.replace("put right by the search", "") \
        .replace("origins by the search", "")
    # some pairs were in doubt, and not from every origin: both ways of getting a row are in the comparison
    aside, changed = (int(next(r.args[i] for r in caplog.records if r.msg.startswith(t))) for t, i in
                      (("%d pairs in doubt", 1), ("matrix %s by the backward pass", 2)))
    print("origins aside", aside, "of 850, pairs put right", changed)
    assert 20 < aside < 700 and changed > 0, (aside, changed)


@pytest.mark.parametrize("how", ["pass", "search"])
def test_walks_all_the_way_come_last(region, monkeypatch, how):
    """A matrix holds the lower of the search's minutes and of the whole walk, and its curves are those rows'. The step gone
    wrong on one of the rows checked stops the run: no matrix, no curve."""
    dest = allpairs.cells()
    before = matrix_pass.search(region, dt.datetime(2026, 12, 8, 8), dest, dest, 120)
    walk = np.where(region.query.linked[dest, None], region.query.whole[np.ix_(dest, dest)] // 60, 255)
    want = np.minimum(before, np.where(walk < 120, walk, 255))
    got = region.matrix("walked", how)
    assert np.array_equal(got[0], want) and 0.01 < (want < before).mean() < 0.2 and (want[want < before] >= 30).any()
    grid = census.load_grid()
    weights = np.stack([grid[k].to_numpy() for k in ("pop", "jobs")])[:, dest]
    curves = allpairs.reach_curves(np.where(want == 255, 120, want), weights, 120)
    assert np.array_equal(allpairs.Matrix.open().reach, curves)

    monkeypatch.setattr(matrix_pass, "WALKED", 850)
    monkeypatch.setattr(_Places, "faster_on_foot", lambda self, lat, lon, minutes: None)
    with pytest.raises(on_foot.Wrong, match="by the whole search"):
        region.matrix("wrong", how)
    assert not allpairs.Matrix.open().done.all() and not allpairs.Matrix.open().reach_done.all()


@pytest.mark.parametrize("what", ["back in time", "master network", "over 30 rides", "walk over the trip limit"])
def test_what_the_pass_does_not_cover_goes_to_the_search(region, caplog, monkeypatch, what):
    if what == "back in time":
        bad = _timetable(np.random.default_rng(5))["arrivals"].copy()
        bad[1] = bad[0] - 7200
        now = region.timetable_of(arrivals=bad)
        region.transit = lambda day: now
    elif what == "over 30 rides":
        region.s["max_rides"] = 31
    elif what == "walk over the trip limit":
        region.query.direct[allpairs.cells()[3], allpairs.cells()[5]] = 121 * 60
    else:
        import idf_raptor

        class Refuses:
            BLOCK = 256

            def __init__(self, *a, **k):
                raise ValueError("the backward pass does not cover a master network's timetable")

        monkeypatch.setattr(idf_raptor, "Backward", Refuses)
    got = region.matrix("pass")
    assert "matrix by the search: the backward pass does not cover" in caplog.text and what in caplog.text
    _same(got, region.matrix("search", "search"))


def test_a_wrong_pass_is_thrown_away(region, caplog, monkeypatch):
    """One origin's boardings lost: its minutes are too high. The check finds it and the search computes the matrix."""
    real = bundle.Bundle.cell_access
    monkeypatch.setattr(matrix_pass, "SAMPLE", 850)

    def lost(self, origins):
        off, stops, secs = real(self, origins)
        o = int(np.argmax(np.diff(off)))
        keep = np.ones(len(stops), bool)
        keep[off[o]:off[o + 1]] = False
        return np.r_[0, np.cumsum(np.diff(off) * (np.arange(len(origins)) != o))].astype(np.int64), stops[keep], secs[keep]

    monkeypatch.setattr(bundle.Bundle, "cell_access", lost)
    got = region.matrix("pass")
    assert "THE BACKWARD PASS IS WRONG" in caplog.text
    _same(got, region.matrix("search", "search"))


@pytest.mark.parametrize("together", [1, 64, 100, 1024])
def test_only_the_pairs_in_doubt_are_replaced(tmp_path, monkeypatch, together):
    """The search is run to the columns in doubt only: it puts a listed pair right. Another pair that differs, or a pair
    earlier by the search, is a Mismatch."""
    monkeypatch.setattr(matrix_pass, "TOGETHER", together)
    rng, block = np.random.default_rng(3), 16
    minutes, order = rng.integers(20, 90, (300, 70), np.uint8), rng.permutation(70)
    by_block = np.full((300, 80), 255, np.uint8)
    by_block[:, :70] = minutes[:, order]
    doubt = np.array([[5, 3], [5, 40], [200, 3]])
    origins, columns = map(np.unique, doubt.T)

    def read(origin: int, column: int, by: int) -> np.ndarray:
        again = minutes[np.ix_(origins, columns)]
        again[origins == origin, columns == column] += np.int8(by).astype(np.uint8)
        with (tmp_path / "pass").open("w+b") as f:
            f.write(by_block.reshape(300, -1, block).transpose(1, 0, 2).tobytes())
            f.flush()
            rows = matrix_pass.Rows(f, 300, order, doubt, [matrix_pass.Searched(origins, columns, again)], block)
            return np.concatenate([rows[a:a + 64] for a in range(0, 300, 64)])

    want = minutes.copy()
    want[5, 3] += 2
    assert np.array_equal(read(5, 3, 2), want)
    for wrong in ((200, 40, 2), (5, 40, -1)):
        with pytest.raises(matrix_pass.Mismatch, match=f"origin {wrong[0]}, column 40"):
            read(*wrong)


def test_no_room_on_the_disk_or_few_rows_go_to_the_search(region, caplog, monkeypatch):
    want = region.matrix("search", "search")
    monkeypatch.setattr(matrix_pass.shutil, "disk_usage", lambda p: SimpleNamespace(free=10**9))
    _same(region.matrix("full disk"), want)
    assert "GB free on the disk" in caplog.text
    monkeypatch.setattr(matrix_pass, "WORTH", 10**6)
    monkeypatch.setattr(matrix_pass, "compute", lambda *a: pytest.fail("the pass, for a few rows"))
    _same(region.matrix("few"), want)


def test_only_the_missing_curves_when_the_matrix_is_whole(region):
    want = region.matrix("search", "search")
    (want[2] / "reach_rail_done.npy").unlink()
    (want[2] / "reach_rail.f32").unlink()
    before = (want[2] / "matrix.u8z").stat().st_mtime_ns
    _same(region.matrix("search", "pass"), want)
    assert (want[2] / "matrix.u8z").stat().st_mtime_ns == before


@pytest.mark.parametrize("how", ["pass", "search"])
def test_the_same_matrix_uncompressed(region, monkeypatch, how):
    want = region.matrix("packed", "search")
    monkeypatch.setattr(settings, "Runtime", functools.partial(settings.Runtime, pack=False))
    got = region.matrix("plain", how, files=("matrix.u8",))
    _same(got, want)
    assert (got[2] / "matrix.u8").read_bytes() == want[0].tobytes()


def test_stopped_before_its_last_step_starts_again(region, monkeypatch):
    """matrix.u8z in place, the plain file gone, the rows not marked done: never read as done, computed again."""
    want = region.matrix("search", "search")
    save = np.save
    monkeypatch.setattr(allpairs.np, "save", lambda f, *a: (_ for _ in ()).throw(KeyboardInterrupt) if str(f).endswith("/reach_done.npy")
                        else save(f, *a))
    with pytest.raises(KeyboardInterrupt):
        region.matrix("stopped")
    d = allpairs.path_for(allpairs.Matrix.open().spec.key("made-up.transport_network", 700))
    assert (d / "matrix.u8z").exists() and not (d / "matrix.u8").exists() and not allpairs.Matrix.open().done.any()
    monkeypatch.setattr(allpairs.np, "save", save)
    _same(region.matrix("stopped"), want)


@pytest.mark.parametrize("by_cell", [True, False])
def test_chosen_rows_from_the_cells_or_their_centres(region, by_cell):
    """``rows``, what is set beside R5's own (which knows the centres only): the search's bytes, and the pass's before
    the pairs in doubt were put right."""
    dest, day = allpairs.cells(), dt.datetime(2026, 12, 8, 8)
    origins = np.random.default_rng(3).permutation(POINTS)[:200]
    got, passed, doubt = matrix_pass.rows(region, day, origins, dest, by_cell=by_cell)
    want = matrix_pass.search(region, day, origins, dest, 120, by_cell)
    assert np.array_equal(got, want) and (want < 255).any()
    listed = np.zeros(want.shape, bool)
    listed[doubt[:, 0], doubt[:, 1]] = True
    assert 0 < listed.sum() < listed.size / 4 and np.array_equal(passed[~listed], want[~listed]) and (passed <= want).all()
    other = matrix_pass.search(region, day, origins, dest, 120, not by_cell)
    assert not np.array_equal(want, other), "the two ways of leaving a cell are not the same here"


def test_the_citys_empty_neighbours_by_the_pass_or_the_search(region, monkeypatch, caplog):
    """The one-hour city's times between its members and the empty cells beside them (scripts/one_hour_city.py): the same
    by the pass, by the search when it is asked for or the pass can't, with the walks all the way, and the worst of both ways.
    Two cities at once."""
    spec = importlib.util.spec_from_file_location("one_hour_city", Path(__file__).parents[1] / "scripts" / "one_hour_city.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    mx = SimpleNamespace(_bundle=lambda: region, spec=SimpleNamespace(departure=dt.datetime(2026, 12, 8, 8)), max_minutes=120)
    monkeypatch.setattr(region, "release_matrix_gpu", lambda: None, raising=False)
    every = np.arange(POINTS)
    before = matrix_pass.search(region, mx.spec.departure, every, every, 120, False)
    walk = np.where(region.query.linked[:, None], region.query.whole // 60, 255)
    times = np.minimum(before, np.where(walk < 120, walk, 255)).astype(np.uint8)  # trips entirely on foot come last (on_foot.py)
    both = np.maximum(times, times.T)
    members = np.argsort((both == 255).sum(1), kind="stable")[:4]  # most cells are too far from one of any four others
    empty = np.setdiff1d(every, members)
    asked = [(empty, np.sort(members)), (empty[::3], members[:1])]
    want = [both[np.ix_(e, m)].max(1) for e, m in asked]
    assert 0.05 < (want[0] < 255).mean() < 0.95
    assert (want[0] < np.maximum(before, before.T)[np.ix_(empty, asked[0][1])].max(1)).any(), "no walk all the way counts here"

    def right():
        got = script.worst_pairs(asked, mx)
        return len(got) == 2 and all(np.array_equal(g, np.where(w == 255, 999.0, w)) for g, w in zip(got, want))

    assert right()
    monkeypatch.setattr(settings, "_CURRENT", [settings.Settings(runtime=settings.Runtime(matrices="search"))])
    monkeypatch.setattr(matrix_pass, "rows", lambda *a, **k: pytest.fail("the pass, when the search is asked for"))
    assert right()
    monkeypatch.setattr(settings, "_CURRENT", [settings.Settings()])
    for error in (matrix_pass.NotCovered, matrix_pass.Mismatch):
        monkeypatch.setattr(matrix_pass, "rows", lambda *a, **k: (_ for _ in ()).throw(error("no")))
        assert right()
    assert "by the search, the backward pass can't" in caplog.text


def test_the_option_is_checked():
    assert settings.Settings.from_env({}).runtime.matrices == "pass"
    assert settings.Settings.from_env({"IDF_MATRICES": "search"}).runtime.matrices == "search"
    with pytest.raises(ValueError, match="matrices"):
        settings.Settings.from_env({"IDF_MATRICES": "gpu"})
