"""Routes on hover (ticket #20): idf_raptor ``Transit.route_paths`` and
``Bundle.route_to``. The single-minute search with predecessors must give the
window search's arrivals (also a Rust test on random networks), and the route
must explain the map's median time."""

from __future__ import annotations

import datetime as dt

import numpy as np
import pytest

pytestmark = pytest.mark.needs("bundle")
NATION = (48.8483, 2.3958)
DEPARTURE = None  # 08:00 on the bundle's own day, set by the fixture (survives GTFS updates)


@pytest.fixture(scope="module")
def current():
    from idf_transit import bundle, settings

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(settings, "_CURRENT", [settings.Settings()])
        b = bundle.load("current")
    b._gpu = False
    global DEPARTURE
    DEPARTURE = dt.datetime.combine(b.day, dt.time(8, 0))
    return b


def test_route_paths_equal_a_single_minute_search(current):
    """Exactly the worker's arrivals for that minute alone. The window search (the map's)
    reuses later minutes' state, as R5's range RAPTOR does, and differs at ~1 stop in 53k."""
    stops, secs, _ = current._access(*NATION)
    tr = current.transit(DEPARTURE.date())
    req = current._request(DEPARTURE)
    window = tr.route(stops, secs, **req)  # row i: departure to_time - 60 (i + 1)
    for i in (0, 17, 59):
        dep = req["to_time"] - 60 * (i + 1)
        p = tr.route_paths(stops, secs, departure=dep, max_rides=req["max_rides"],
                           max_trip_duration_minutes=req["max_trip_duration_minutes"],
                           walk_speed_mm_per_s=req["walk_speed_mm_per_s"], max_walk_time_minutes=req["max_walk_time_minutes"],
                           board_wait_sec=req["board_wait_sec"])
        last = p["nt_time"][-1]
        got = np.where(last == 2**31 - 1, last, last - dep)
        single = tr.route(stops, secs, **dict(req, from_time=dep, to_time=dep + 60))[0]
        assert np.array_equal(got, single), f"minute {i}"
        assert (got != window[i]).sum() <= 5


def test_route_explains_the_median_time(current):
    tt = current.travel_times(*NATION, DEPARTURE)
    rng = np.random.default_rng(3)
    exact = 0
    for cell in rng.choice(np.flatnonzero(tt < 100), 25, replace=False):
        r = current.route_to(*NATION, DEPARTURE, int(cell))
        exact += r["exact"]
        assert abs(r["minutes"] - int(tt[cell])) <= 2, f"cell {cell}"
        h, m = map(int, r["departure"].split(":"))
        t = h * 3600 + m * 60
        if r["walk_only"]:
            assert not r["legs"]
            continue
        assert 1 <= len(r["legs"]) <= current.s["max_rides"]
        for leg in r["legs"]:
            assert t < leg["board"] < leg["alight"]  # board after arriving (wait >= 60 s), ride forward in time
            t = leg["alight"]
        assert (t - (h * 3600 + m * 60)) // 60 <= r["minutes"]  # the egress walk comes after the last ride
    assert exact >= 23  # the route explains the map's own median time almost always


def test_unlinked_origin(current):
    assert current.route_to(48.0, 4.5, DEPARTURE, 0) == {"minutes": None, "legs": []}


@pytest.fixture(scope="module")
def with_lines(current):
    if current._lines() is None:
        pytest.skip("missing data: the bundle's lines (python -m idf_transit.bundle current --lines)")
    return current


def test_every_map_mode_has_patterns(with_lines):
    from idf_transit.bundle import MODES

    modes, n = np.unique(with_lines.pattern_modes(), return_counts=True)
    counts = dict(zip(modes.tolist(), n.tolist()))
    assert all(counts.get(m, 0) > 0 for m in MODES), counts


def test_modes_off(with_lines):
    from idf_transit.bundle import MODES

    full = with_lines.travel_times(*NATION, DEPARTURE)
    no_bus = with_lines.travel_times(*NATION, DEPARTURE, off=("bus",))
    both = ~np.isnan(full) & ~np.isnan(no_bus)
    assert (no_bus[both] >= full[both]).all() and (no_bus[both] > full[both]).sum() > 1000
    assert not (np.isnan(full) & ~np.isnan(no_bus)).any()
    walk = with_lines.travel_times(*NATION, DEPARTURE, off=MODES)  # no transit left: walking only
    _, _, direct = with_lines._access(*NATION)
    expect = np.where(direct < 2**31 - 1, direct // 60, np.nan)  # R5's direct walk (street limit + off-street links)
    assert np.array_equal(walk, expect, equal_nan=True) and 0 < np.count_nonzero(~np.isnan(walk)) < 3000
    r = with_lines.route_to(*NATION, DEPARTURE, int(np.flatnonzero(no_bus < 60)[123]), off=("bus",))
    assert all(leg["type"] != 3 for leg in r["legs"])  # no bus in a route without buses


def _check_parts(r) -> bool:
    """The hover's walk, wait and ride (query.rs breakdown): one triple per leg, none negative, the ride its board to
    alight, and with the walk at the end they add up to the route's minutes. Returns whether they did exactly."""
    assert len(r["legs"]) and "egress_s" in r and r["egress_s"] >= 0
    h, m = map(int, r["departure"].split(":"))
    t = h * 3600 + m * 60
    total = r["egress_s"]
    for leg in r["legs"]:
        assert min(leg["walk_s"], leg["wait_s"], leg["ride_s"]) >= 0, leg
        assert leg["ride_s"] == leg["alight"] - leg["board"]
        assert leg["board"] == t + leg["walk_s"] + leg["wait_s"]  # the parts are the route's own times
        t = leg["alight"]
        total += leg["walk_s"] + leg["wait_s"] + leg["ride_s"]
    return total // 60 == r["minutes"]


def test_hover_parts_add_up_to_the_route(current):
    tt = current.travel_times(*NATION, DEPARTURE)
    stops, secs, _ = current._access(*NATION)
    access = dict(zip(stops.tolist(), secs.tolist()))
    rng = np.random.default_rng(5)
    exact = n = 0
    for cell in rng.choice(np.flatnonzero((tt > 15) & (tt < 100)), 25, replace=False):
        r = current.route_to(*NATION, DEPARTURE, int(cell))
        if r["walk_only"]:
            continue
        n += 1
        ok = _check_parts(r)
        assert ok == r["exact"], cell
        exact += ok
        assert r["legs"][0]["walk_s"] == access[r["legs"][0]["from_stop"]]  # the access walk to the first stop
        for a, b in zip(r["legs"], r["legs"][1:]):
            if a["to_stop"] == b["from_stop"]:
                assert b["walk_s"] == 0  # a change on the same platform: no walk, the board wait is a wait
    assert n >= 15 and exact >= n - 2
