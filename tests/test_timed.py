"""Departures timed to the timetable (Bundle.percentile, propagation.rs timed_pick) on the current network:
never slower than R5's median, the same minutes with and without line tags, and the hover route's
minutes those of the map. The reduction itself: the Rust unit tests (propagation::tests::timed_*)."""
import numpy as np
import pytest

pytestmark = pytest.mark.needs("bundle")

ORIGINS = {"Châtelet": (48.8584, 2.3470), "Meaux": (48.9550, 2.8820), "Rambouillet": (48.6440, 1.8290)}


@pytest.fixture(scope="module")
def b():
    from idf_transit import bundle

    return bundle.load("current")


@pytest.mark.parametrize("origin", ORIGINS)
def test_timed_never_slower_than_the_median(b, origin):
    from idf_transit.bundle import departure

    lat, lon = ORIGINS[origin]
    dep = departure(b.day, "08:00")
    med = b.travel_times(lat, lon, dep)
    timed = b.travel_times(lat, lon, dep, timed=True)
    both = ~np.isnan(med)
    assert not np.isnan(timed[both]).any()  # reached at the median: reached timed
    gain = med[both] - timed[both]
    assert gain.min() >= 0
    assert np.median(gain) > 0  # waits matter somewhere
    tagged, _ = b.travel_times_tagged(lat, lon, dep, timed=True)
    np.testing.assert_array_equal(np.nan_to_num(tagged, nan=-1), np.nan_to_num(timed, nan=-1))


def test_hover_route_gives_the_maps_timed_minutes(b):
    from idf_transit.bundle import departure

    lat, lon = ORIGINS["Meaux"]
    dep = departure(b.day, "08:00")
    timed = b.travel_times(lat, lon, dep, timed=True)
    med = b.travel_times(lat, lon, dep)
    cells = np.flatnonzero(~np.isnan(med) & (med - timed >= 5))
    rng = np.random.default_rng(0)
    for k in rng.choice(cells, 20, replace=False):
        r = b.route_to(lat, lon, dep, int(k), timed=True)
        assert r["minutes"] == int(timed[k]), k


# ---- the timed rider (ticket #60, rider.rs), the live map's timed mode ----------------------------------------------
def test_rider_with_the_models_changes_plans_as_r5_and_rides_no_later(b):
    """The rider's planner given the model's own change times and no margin (rider.rs PlannerRules::model) plans as
    R5 searches, stop for stop and minute for minute, on the region's network. Riding, the rider is never later than
    its plan: it takes the first vehicle to reach the next planned stop, where R5 boards the first to leave (the
    Rust tests: the timed pick exactly where every pattern's trips keep their order)."""
    import idf_raptor

    from idf_transit.bundle import departure

    t = b.transit(b.day)
    n_stops, bw = b.s[f"n_stops_{b.day:%Y%m%d}"], b.s["board_wait_sec"]
    model = idf_raptor.Planner(n_stops, np.zeros(n_stops + 1, np.int64), np.empty(0, np.int32), np.empty(0, np.int32),
                               undeclared_extra_s=bw + 1, same_stop_s=bw + 1, early_s=0, early_headway_s=2**31 - 1)
    for lat, lon in list(ORIGINS.values())[:2]:
        dep = departure(b.day, "08:00")
        r = b.query.rider(t, model, lat, lon, from_time=dep.hour * 3600 + dep.minute * 60)
        planned, ridden = r.planned(), r.ridden()
        np.testing.assert_array_equal(planned, t.route(*b._access(lat, lon)[:2], **b._request(dep)))
        reached = planned < idf_raptor.UNREACHED
        assert (ridden[reached] != idf_raptor.RIDE_NONE).all() and (ridden[reached] <= planned[reached]).all()
        assert (ridden[reached] == planned[reached]).mean() > 0.999  # 2026-12-21: 0.99994 at Châtelet


@pytest.mark.parametrize("origin", list(ORIGINS)[:2])
def test_rider_tagged_minutes_and_hover_routes_are_the_maps(b, origin):
    """The timed rider's map, with and without line tags, and its hover routes' minutes, the same."""
    from idf_transit.bundle import departure

    lat, lon = ORIGINS[origin]
    dep = departure(b.day, "08:00")
    rider = b.travel_times(lat, lon, dep, timed=True, rider=True)
    tagged, tags = b.travel_times_tagged(lat, lon, dep, timed=True, rider=True)
    np.testing.assert_array_equal(np.nan_to_num(tagged, nan=-1), np.nan_to_num(rider, nan=-1))
    assert (tags[~np.isnan(rider)] != 0).any()
    cells = np.flatnonzero(~np.isnan(rider) & (rider > 15))
    rng = np.random.default_rng(1)
    exact = 0
    for k in rng.choice(cells, 20, replace=False):
        r = b.route_to(lat, lon, dep, int(k), timed=True, rider=True)
        assert r["minutes"] == int(rider[k]), k
        assert r["walk_only"] or r["legs"], k
        exact += bool(r.get("exact"))
    assert exact >= 15  # a single minute's plan can differ from the window's at equal planned times


@pytest.mark.parametrize("origin", ["Châtelet", "Meaux"])
def test_rider_hover_parts_add_up(b, origin):
    """The timed rider's hover (query.rs rider_route, then breakdown): walk, wait and ride add up to its minutes, the
    early margin counted as a wait (test_route_paths for the median's route)."""
    from idf_transit.bundle import departure

    lat, lon = ORIGINS[origin]
    dep = departure(b.day, "08:00")
    rider = b.travel_times(lat, lon, dep, timed=True, rider=True)
    rng = np.random.default_rng(2)
    exact = n = 0
    for k in rng.choice(np.flatnonzero(~np.isnan(rider) & (rider > 15)), 20, replace=False):
        r = b.route_to(lat, lon, dep, int(k), timed=True, rider=True)
        if r["walk_only"]:
            continue
        n += 1
        h, m = map(int, r["departure"].split(":"))
        t = h * 3600 + m * 60
        total = r["egress_s"]
        for leg in r["legs"]:
            assert min(leg["walk_s"], leg["wait_s"], leg["ride_s"]) >= 0, leg
            assert leg["board"] == t + leg["walk_s"] + leg["wait_s"]
            t = leg["alight"]
            total += leg["walk_s"] + leg["wait_s"] + leg["ride_s"]
        exact += total // 60 == r["minutes"]
    assert n >= 10 and exact >= n - 5
