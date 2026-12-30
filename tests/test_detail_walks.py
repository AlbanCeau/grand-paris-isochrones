"""The trip detail's walks (tickets #75, #77, #78, ``Bundle.detail_walks``): drawn to the clicked network's own stops, as
long as the engine's times say."""

from __future__ import annotations

import numpy as np
import pytest

from idf_transit import bundle, doors

NATION = (48.8484, 2.3959)


@pytest.mark.needs("grid", "bundle")
@pytest.mark.parametrize("scenario", ["current", "gpe2031"])
def test_a_stop_a_few_minutes_away_is_nearby(scenario):
    """The positions came from the feed of the network in use, today's, under the clicked network's stop numbers: on
    the 2031 network, a walk was drawn to another stop's place, anywhere in the region."""
    if not bundle.exists(scenario):
        pytest.skip(f"missing data: the network {scenario} (idf-transit --scenario {scenario} bundle)")
    b = bundle.load(scenario)
    stops, secs, _ = b._access(*NATION)
    near = np.asarray(secs) <= 5 * 60
    assert near.sum() > 5
    lat, lon = b._stop_ll()[np.asarray(stops)[near]].T
    m = np.hypot((lat - NATION[0]) * 111_200, (lon - NATION[1]) * 73_200)
    # 400 m in 5 min, and a station's position up to a few hundred metres from its entrances
    assert (m < 900).all(), f"up to {np.nanmax(m):.0f} m away, {np.isnan(m).sum()} unknown"


def _metres(coords) -> float:
    """A line's length, [lon, lat], as R5 measures its streets."""
    lon, lat = np.array(coords, float).T
    return float(np.hypot(np.diff(lat), np.diff(lon) * np.cos(np.radians(lat.mean()))).sum() * 111_111.111)


@pytest.mark.needs("grid", "bundle")
def test_the_first_walk_drawn_takes_the_engines_seconds():
    """The access walk's seconds are the search's own access time to that stop, its street and station parts their sum. The
    line drawn, at the walking speed, takes the street part less what R5 adds: each edge's seconds are rounded up, so
    under a second for each point drawn. On foot all the way: the engine's direct time."""
    b = bundle.load("current")
    stops, secs, direct = b._access(*NATION)
    rng = np.random.default_rng(79)
    through = 0
    for i in rng.choice(len(stops), 200, replace=False):
        a = b.detail_walks(*NATION, 0, [{"from_stop": int(stops[i]), "to_stop": int(stops[i])}])["access"]
        assert a["total_s"] == secs[i] == a["street_s"] + a["station_s"], stops[i]
        through += a["entrance"] >= 0
        rounding = a["street_s"] - _metres(a["coords"]) / b.s["walk_speed_mode"]
        assert 0 <= rounding <= len(a["coords"]), stops[i]
    assert through > 10
    for cell in rng.choice(np.flatnonzero(direct < 2**31 - 1), 40, replace=False):
        assert b.detail_walks(*NATION, int(cell), [])["direct"]["total_s"] == direct[cell], cell


@pytest.mark.needs("grid", "bundle")
@pytest.mark.parametrize("scenario", ["current", "gpe2031"])
def test_the_last_walk_drawn_is_the_tables_entry(scenario):
    """The walk at the end, from the table build's own search with its trace, costs the very mm of the grid's table for that
    stop and cell, from a stop on the street or by a station's exit, and its line is as long as they say."""
    if not bundle.exists(scenario):
        pytest.skip(f"missing data: the network {scenario} (idf-transit --scenario {scenario} bundle)")
    b = bundle.load(scenario)
    if b.cells != "stops":
        pytest.skip("the grid's table isn't by stop medians")
    off, stops, costs = b._cell_table()
    by_exit = np.isin(stops, np.load(b.folder / "pathways" / "out_stop.npy"))
    rng = np.random.default_rng(78)
    for exits in (False, True):
        for k in rng.choice(np.flatnonzero(by_exit == exits), 150, replace=False):
            stop, cell = int(stops[k]), int(np.searchsorted(off, k, "right") - 1)
            w = doors.stop_walk(b, stop, cell)
            assert w["mm"] == costs[k] and (w["entrance"] >= 0) == exits, (stop, cell)
            assert _metres(np.array(w["coords"])[:, ::-1]) == pytest.approx((w["mm"] - w["station_mm"]) / 1000, rel=0.01, abs=2), (stop, cell)


@pytest.mark.needs("grid", "bundle")
def test_the_last_walk_is_the_journeys():
    """The walk drawn at the end of a journey takes the seconds the panel lists for it."""
    import datetime as dt

    b = bundle.load("current")
    dep = dt.datetime.combine(b.day, dt.time(8, 0))
    tt = b.travel_times(*NATION, dep)
    n = 0
    for cell in np.random.default_rng(80).choice(np.flatnonzero(tt > 20), 12, replace=False):
        for r in b.detail(*NATION, dep, int(cell))[::20]:
            if r["legs"]:
                w = b.detail_walks(*NATION, int(cell), r["legs"])["egress"]
                assert w["total_s"] == r["egress_s"] == w["street_s"] + w["station_s"], (cell, r)
                n += 1
    assert n > 20
