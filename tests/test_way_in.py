"""A cell is left by the stations' entrances and reached by their exits: two tables (doors.stop_access, stop_egress). Until 2026-12-29 the
matrices read one for both, and half the platform, counted on the way out, was counted on the way in too (NOTES.md)."""

import datetime as dt

import numpy as np
import pytest

from idf_transit import allpairs, bundle, doors

SCENARIOS = ["current", "gpe2031", "current-stepfree"]


def test_only_the_stations_entries_are_replaced():
    """Three cells, stops 1 and 4 on the street, 2 and 3 in stations. Cell 1 gains an entry, cell 2 loses its only one."""
    table = (np.array([0, 3, 4, 5]), np.array([1, 2, 4, 1, 3], np.int32), np.array([10, 20, 40, 11, 33], np.int32))
    inward = (np.array([0, 2, 3, 3]), np.array([2, 3, 2], np.int32), np.array([5, 6, 7], np.int32))
    off, stops, costs = doors.leaving(*table, np.array([2, 3], np.int32), inward)
    assert off.tolist() == [0, 4, 6, 6]
    assert stops.tolist() == [1, 2, 3, 4, 1, 2] and costs.tolist() == [10, 5, 6, 40, 11, 7]
    assert stops.dtype == costs.dtype == np.int32


def _load(scenario):
    if not (bundle.exists(scenario) and bundle.has_cells(scenario)):
        pytest.skip(f"missing data: the network {scenario} (idf-transit --scenario {scenario} bundle)")
    b = bundle.load(scenario)
    if b.cells != "stops":
        pytest.skip("cells by their centres")
    return b


def _ways(b):
    """(stop, entrance) -> mm, the ways in and the ways out."""
    ent, stop, mm, _ = b.pathways
    f = b.folder / "pathways"
    out = zip(*(np.load(f / f"out_{k}.npy").tolist() for k in ("stop", "entrance", "mm")))
    return dict(zip(zip(stop.tolist(), ent.tolist()), mm.tolist())), {(s, e): m for s, e, m in out}


@pytest.mark.needs("grid", "bundle")
@pytest.mark.parametrize("scenario", SCENARIOS)
def test_a_station_is_entered_by_its_ways_in(scenario):
    """From the street, a stop costs the same both ways. A station with the same doors both ways costs, on the way out, what its doors
    add to their way in: no less than the least, no more than the most. One with exits only is walked to from the street."""
    b = _load(scenario)
    n = len(b._cell_table()[0]) - 1
    entries = [(np.repeat(np.arange(n), np.diff(off)) * 10**6 + stops, stops, costs) for off, stops, costs in (b._leaving_table(), b._cell_table())]
    assert all((np.diff(k) > 0).all() for k, _, _ in entries)  # a stop once per cell, ascending
    street = [~np.isin(s, doors.station_stops(b)) for _, s, _ in entries]
    assert all(np.array_equal(x[street[0]], y[street[1]]) for x, y in zip(*entries))
    ways_in, ways_out = _ways(b)
    more, less, sides = {}, {}, {}
    for w, side in ((ways_in, 0), (ways_out, 1)):
        for s, e in w:
            sides.setdefault(s, (set(), set()))[side].add(e)
    for (s, e), mm in ways_in.items():
        if sides[s][0] == sides[s][1]:
            d = ways_out[s, e] - mm
            more[s], less[s] = max(more.get(s, d), d), min(less.get(s, d), d)
    assert len(more) > 100 and max(more.values()) > 60_000  # platforms of over 90 m
    both, i, o = np.intersect1d(entries[0][0], entries[1][0], assume_unique=True, return_indices=True)
    s = both % 10**6
    k = np.isin(s, list(more))
    d = entries[1][2][o][k] - entries[0][2][i][k]
    lo, hi = (np.array([x[v] for v in s[k].tolist()]) for x in (less, more))
    assert k.sum() > 10_000 and (d >= lo).all() and (d <= hi).all()


def _sample(n: int) -> np.ndarray:
    return allpairs.cells()[np.random.default_rng(29).choice(len(allpairs.cells()), n, replace=False)]


@pytest.mark.needs("grid", "bundle")
def test_a_matrix_leaves_a_cell_as_a_click_does():
    """The minutes from the cells by their table, and from their centres as a click: another walk to the stop for each cell, but no longer
    on average. One way counted twice shows here at once (35 s on 2026-12-29)."""
    b = _load("current")
    when, cells = dt.datetime.combine(b.day, dt.time(8)), allpairs.cells()
    by_table, by_click = (b.matrix_rows(_sample(256), cells, when, by_cell=k) for k in (True, False))
    ok = ~np.isnan(by_table) & ~np.isnan(by_click)
    assert abs((by_table - by_click)[ok].mean() * 60) < 12


@pytest.mark.needs("grid", "bundle")
def test_the_half_platform_slows_no_trip_by_more_than_itself():
    """Today's network with the half platforms and without: no trip is faster with them, and none slower than the longest one takes, but where
    the last walk goes over its 30 minutes (0.02% of the trips)."""
    b, plain = _load("current"), _load("current")
    ways_in, ways_out = _ways(b)
    half = np.zeros(int(b.stop.max()) + 1, np.int64)
    for k, mm in ways_in.items():
        if k in ways_out:
            d = max(ways_out[k] - mm, 0)
            half[k[0]] = min(half[k[0]], d) if half[k[0]] else d
    off, stops, costs = b._cell_table()
    plain._table = (off, stops, (costs - half[stops]).astype(np.int32))
    plain._leaving = b._leaving_table()
    when, cells, origins = dt.datetime.combine(b.day, dt.time(8)), allpairs.cells(), _sample(128)
    rows, before = b.matrix_rows(origins, cells, when), plain.matrix_rows(origins, cells, when)
    ok = ~np.isnan(rows) & ~np.isnan(before)
    slower = (rows - before)[ok]
    longest = int(half.max() // b.walk_mm // 60) + 1  # whole minutes, rounded down at both ends
    assert longest <= 4 and slower.min() >= 0 and 0.2 < slower.mean() < 1
    assert (slower > longest).mean() < 0.001
