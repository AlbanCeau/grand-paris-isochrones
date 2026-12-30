"""The trip detail panel's engine code on the region's network (tickets #75, #77): what the panel lists for a place
(``Bundle.detail``) is what the map shows there. The rules themselves are checked on small networks by the Rust tests
(query.rs, streets.rs, answer.rs), the walks it draws by test_detail_walks.py."""

from __future__ import annotations

import datetime as dt

import numpy as np
import pytest

from idf_transit import on_foot

pytestmark = pytest.mark.needs("bundle")
NATION = (48.8484, 2.3959)
ORIGINS = {"Nation": NATION, "Meaux": (48.9550, 2.8820), "Rambouillet": (48.6440, 1.8290)}
PANEL_ONLY = ("pattern", "from_stop", "to_stop", "board_s", "alight_s")  # a leg's, in Bundle.detail and not in the hover's route


@pytest.fixture(scope="module")
def current():
    from idf_transit import bundle, settings

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(settings, "_CURRENT", [settings.Settings()])
        b = bundle.load("current")
    b._gpu = False
    return b


def _departure(b) -> dt.datetime:
    return dt.datetime.combine(b.day, dt.time(8, 0))


def _places(b, origin, n: int, seed: int) -> tuple[np.ndarray, dict]:
    """The map's minutes from an origin (NaN: not reachable), and ``n`` cells of each kind: every departure arrives,
    only some do and the median is reached, only some do and it isn't, only some do by transit and the walk all the way
    gets there (on_foot.py: ``travel_times`` gives the minutes before it, ``click`` the map's)."""
    s, dep = b.s, _departure(b)
    transit = b.travel_times(*origin, dep)
    low, high = b.grid.propagate(b.route_search(*origin, dep), b._access(*origin)[2], speed_mm_per_s=b.walk_mm,
                                 egress_limit_s=s["max_walk_min"] * 60, max_travel_time_s=s["max_trip_min"] * 60,
                                 percentiles=[1.0, 100.0]) < 2**31 - 1
    m = on_foot.click(b, *origin, np.where(np.isnan(transit), 255, transit).astype(np.uint8))
    tt = np.where(m == 255, np.nan, m)
    foot = on_foot.click(b, *origin, np.full(len(m), 255, np.uint8)) < 255
    some = low & ~high
    kinds = {"all": high, "some": some & ~foot & ~np.isnan(tt), "few": some & ~foot & np.isnan(tt),
             "on foot": some & foot & np.isnan(transit)}
    rng = np.random.default_rng(seed)
    return tt, {k: rng.choice(np.flatnonzero(v), min(n, v.sum()), replace=False) for k, v in kinds.items()}


def _hhmm(s: int) -> str:
    return f"{s // 3600 % 24:02d}:{s // 60 % 60:02d}"


def _counted(r: dict) -> float:
    """The map's minutes for a departure (inf: doesn't arrive), as the page reads them (41-detail.js mapMinutes)."""
    m = r.get("map_minutes", r["minutes"])
    return np.inf if m is None else m


@pytest.mark.parametrize("origin", ORIGINS)
def test_the_panels_median_is_the_maps(current, origin):
    """The departure marked gives the map's minutes, "not reachable" included, and it is the median with the
    departures that don't arrive counted as longest. The panel counted only those that arrive: 108 min against the
    map's 112 (cell 82014 from Nation, 41 of 60 arrive), 110 against not reachable (70906, 25 of 60)."""
    tt, places = _places(current, ORIGINS[origin], 8, seed=77)
    if origin == "Nation":  # the ticket's own two
        places = {k: np.r_[c, {"some": [82014], "few": [70906]}.get(k, [])].astype(int) for k, c in places.items()}
    for kind, cells in places.items():
        for cell in cells:
            rs = current.detail(*ORIGINS[origin], _departure(current), int(cell))
            assert len(rs) == current.s["window_min"]
            (shown,) = [r for r in rs if r.get("map")]
            wanted = np.inf if np.isnan(tt[cell]) else tt[cell]
            assert _counted(shown) == wanted, (kind, cell)
            assert sorted(map(_counted, rs))[(len(rs) + 1) // 2 - 1] == wanted, (kind, cell)
            arrive = sum(r["minutes"] is not None for r in rs)
            assert arrive == len(rs) if kind in ("all", "on foot") else 0 < arrive < len(rs), (kind, cell, arrive)
            hover = current.route_answer(*ORIGINS[origin], _departure(current), int(cell))
            assert hover == {k: v for k, v in shown.items() if k not in ("map", "counted_s")} | {
                "legs": [{k: v for k, v in leg.items() if k not in PANEL_ONLY} for leg in shown["legs"]]}
            for leg in shown["legs"]:  # the panel's times to the second are the hover's, in minutes
                assert (_hhmm(leg["board_s"]), _hhmm(leg["alight_s"])) == (leg["board"], leg["alight"]), (kind, cell)
                assert leg["alight_s"] - leg["board_s"] == leg["ride_s"], (kind, cell)


def test_every_departures_parts_add_up_with_nothing_amiss(current):
    """Walks, waits, rides and the walk at the end make each departure's minutes, every walk found and none shortened
    (query.rs ``WalkIssue``: the sum alone can't tell). Where the journey isn't the map's to the second, it says so."""
    _, places = _places(current, NATION, 8, seed=78)
    n = inexact = 0
    for cell in np.concatenate(list(places.values())):
        for r in current.detail(*NATION, _departure(current), int(cell)):
            assert (r.get("exact") is False) == ("map_minutes" in r), r
            assert r.get("counted_s", np.inf) // 60 == _counted(r) or r["minutes"] is None and "counted_s" not in r, r
            inexact += "map_minutes" in r
            if not r["legs"]:
                continue
            n += 1
            assert not any("walk_issue" in leg for leg in r["legs"]), r
            assert min(leg[k] for leg in r["legs"] for k in ("walk_s", "wait_s", "ride_s")) >= 0, r
            assert (sum(leg["walk_s"] + leg["wait_s"] + leg["ride_s"] for leg in r["legs"]) + r["egress_s"]) // 60 == r["minutes"]
    assert n > 500 and inexact <= n / 50, (n, inexact)


@pytest.mark.parametrize("origin", ORIGINS)
def test_the_timed_panel_lists_the_maps_trips(current, origin):
    """Departures timed to the timetable: the trips listed are those the map takes its median over, as many as it counts, and the one
    marked has the map's minutes, on foot all the way included. Against a network with fewer trips, the median over as many. Each
    trip's parts add up, and it leaves at its own minute (the early margin apart, 3 minutes)."""
    at, dep = ORIGINS[origin], _departure(current)
    counts: list = []
    tt = current.travel_times(*at, dep, (), True, counts, rider=True)
    n_trips = np.asarray(counts[0][0])
    rng, n = np.random.default_rng(79), 0
    for cell in rng.choice(np.flatnonzero(~np.isnan(tt)), 40, replace=False):
        for keep in (0, 1):
            rs = current.detail(*at, dep, int(cell), timed=True, keep=keep)
            hover = current.route_answer(*at, dep, int(cell), timed=True, keep=keep, rider=True)
            (shown,) = [r for r in rs if r.get("map")]
            assert _counted(shown) == hover["minutes"], (cell, keep)
            assert [leg["line"] for leg in shown["legs"]] == [leg["line"] for leg in hover["legs"]], (cell, keep)
        rs = current.detail(*at, dep, int(cell), timed=True)
        (shown,) = [r for r in rs if r.get("map")]
        trips = [r for r in rs if not r.get("at_random") and not (r["walk_only"] and r is rs[-1] and len(rs) > n_trips[cell])]
        assert len(trips) == n_trips[cell], cell
        if shown in trips:
            assert sorted(map(_counted, trips))[(len(trips) + 1) // 2 - 1] == _counted(shown), cell
        for r in rs:
            if r["legs"]:
                n += 1
                assert (sum(leg["walk_s"] + leg["wait_s"] + leg["ride_s"] for leg in r["legs"]) + r["egress_s"]) // 60 == r["minutes"], (cell, r)
    assert n > 40
