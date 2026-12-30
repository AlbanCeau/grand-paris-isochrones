"""Trips entirely on foot without the 30-minute limit (on_foot.py, ticket #88): the last step on finished minutes.

The step's own Rust tests are in rust/idf_raptor/src/on_foot.rs. Whole matrices: test_matrix_pass.py.
"""

from __future__ import annotations

import datetime as dt

import numpy as np
import pytest

from idf_transit import allpairs, config, on_foot, parity

CASES = sorted(p for p in parity.CASES.glob("on-foot-*") if (p / "r5.npz").exists())


@pytest.mark.parametrize("folder", CASES, ids=lambda p: p.name)
def test_the_faster_of_r5s_two_answers(folder, tmp_path):
    """Stock R5 asked twice of each origin (parity.on_foot): with transit and 30 minutes on foot, then without transit and
    120 minutes on foot. Our minutes are the lower of the two, by the search and by the backward pass, with the shortcut and
    without. R5's walks of 120 minutes or more count as not reached (NOTES.md, WA1)."""
    longer = 0
    with np.load(folder / "r5.npz") as r5, parity._r5_model(), config.r5_board_wait():
        net = parity.Network(folder)
        every = np.arange(len(net.points))
        for k in range(0, len(net.requests), 2):
            r, walk = net.requests[k:k + 2]
            assert (r.max_walk_min, walk.max_walk_min, walk.modes, r.origins) == (30, 120, [], walk.origins)
            theirs = [np.stack([r5[f"r{q}_o{j}_minutes"][0] for j in range(len(r.origins))]) for q in (k, k + 1)]
            transit, foot = (np.where(m < 120, m, 255).astype(np.uint8) for m in theirs)
            longer += int(((theirs[1] >= 120) & (theirs[1] < parity.UNREACHED)).sum())
            b, when, cells = net.bundle(r, tmp_path / str(k)), parity.departure(r), np.asarray(r.origins)
            b._centres, b._gpu = (net.points[:, 0], net.points[:, 1]), False
            by_search = allpairs.as_bytes(b.matrix_rows(cells, None, when, workers=2, by_cell=False), 120)
            by_pass = parity._backward(net, b, when, cells)[0]
            for minutes in (by_search, by_pass):
                assert np.array_equal(minutes, transit)
                assert np.array_equal(on_foot.searched(b, minutes, cells, every), np.minimum(transit, foot))
                assert np.array_equal(on_foot.all_the_way(b, minutes, cells, every), np.minimum(transit, foot))
            print(folder.name, k, "faster on foot", int((foot < transit).sum()), "of", foot.size)
    print(folder.name, "R5's walks of 120 minutes or more, taken as not reached:", longer)


@pytest.mark.needs("bundle", "grid")
@pytest.mark.parametrize("hour", [8, 25])
def test_the_shortcut_on_the_current_network(hour):
    """Cells drawn at random: the same bytes as a walk searched to 120 minutes to every cell, never slower than before.
    ``travel_time_matrix`` gives them too, from the cells as from their centres' coordinates."""
    from idf_transit import bundle
    from idf_transit.isochrones import travel_time_matrix
    from idf_transit.matrix_pass import search

    b = bundle.load("current")
    when = dt.datetime.combine(b.day, dt.time()) + dt.timedelta(hours=hour)
    cells = allpairs.cells()
    origins = np.sort(np.random.default_rng(hour).choice(allpairs.routed_cells(), 24, replace=False))
    before = search(b, when, origins, cells, 120)
    want = on_foot.searched(b, before, origins, cells, 2)
    got = on_foot.all_the_way(b, before.copy(), origins, cells)
    assert np.array_equal(got, want) and (got <= before).all() and (got < before).sum() > 1000
    lat, lon = b.centres()
    asked = travel_time_matrix(list(zip(lat[origins], lon[origins])), when, origin_cells=origins.tolist(), destinations=cells)
    assert np.array_equal(allpairs.as_bytes(asked, 120), want)
    capped = travel_time_matrix(list(zip(lat[origins], lon[origins])), when, origin_cells=origins.tolist(), destinations=cells,
                                direct_walk=dt.timedelta(minutes=30))
    assert np.array_equal(allpairs.as_bytes(capped, 120), before)


PLACES = {"Châtelet": (48.8586, 2.3470), "Massy": (48.7247, 2.2596), "Provins": (48.5589, 3.2994), "La Courneuve": (48.93, 2.40)}


@pytest.fixture(scope="module")
def engine():
    from idf_transit import bundle, live, settings

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(settings, "_CURRENT", [settings.Settings()])
        b = bundle.load("current")
    b._gpu = False
    return live.LiveEngine(bundles={"current": b})


def _walked(b, place) -> np.ndarray:
    """The whole minutes on foot from a place to every cell, searched to 120 minutes without the shortcut (255: beyond)."""
    _, to, minutes, _ = b.query_with(120).walks_to(np.array([place[0]]), np.array([place[1]]), np.arange(b.s["n_points"]), 1)
    out = np.full(b.s["n_points"], 255, np.uint8)
    out[to[minutes < 120]] = minutes[minutes < 120]
    return out


@pytest.mark.needs("bundle", "grid")
@pytest.mark.parametrize("hour", ["08:00", "01:00"])
@pytest.mark.parametrize("place", PLACES)
def test_a_click_is_the_faster_of_the_map_and_the_walk(engine, monkeypatch, place, hour):
    """The live map's minutes: the search's, or the walk all the way where it takes fewer, on foot then (tag 0). The timed
    rider's too, with the minutes by rank its comparisons read."""
    b, at = engine.bundle("current"), PLACES[place]
    walk, real, before = _walked(b, at), on_foot.click, {}

    def spy(b, lat, lon, m, tags=None, ranks=None):
        before.update(m=m.copy(), tags=None if tags is None else tags.copy(), ranks=None if ranks is None else ranks.copy())
        return real(b, lat, lon, m, tags, ranks)

    monkeypatch.setattr(on_foot, "click", spy)
    tags: list = []
    m, _, _ = engine.minutes("current", *at, hour, tags=tags)
    sooner = walk < before["m"]
    assert np.array_equal(m, np.minimum(before["m"], walk)) and (before["m"][sooner] > 30).all()
    assert np.array_equal(tags[0], np.where(sooner, 0, before["tags"]))
    assert np.array_equal(engine.minutes("current", *at, hour)[0], m)
    counts: list = []
    m, _, _ = engine.minutes("current", *at, hour, timed=True, counts=counts)
    sooner = walk < before["m"]
    assert np.array_equal(m, np.minimum(before["m"], walk))
    assert np.array_equal(counts[0][1], np.where(sooner, np.minimum(before["ranks"], walk), before["ranks"]))
    assert np.array_equal(counts[0][1][0][m < 255], m[m < 255])


@pytest.mark.needs("bundle", "grid")
@pytest.mark.parametrize("place", ["Massy", "Provins"])
def test_the_journey_on_foot_is_the_maps(engine, monkeypatch, place):
    """Where the map shows the walk all the way, the hover box, the trip detail panel and the walk it draws give its minutes."""
    b, at = engine.bundle("current"), PLACES[place]
    before: dict = {}
    real = on_foot.click
    monkeypatch.setattr(on_foot, "click", lambda b, lat, lon, m, *a: (before.update(m=m.copy()), real(b, lat, lon, m, *a))[1])
    m, _, dep = engine.minutes("current", *at, "01:00")
    plain = before["m"]  # the median's, not the timed rider's
    timed, _, _ = engine.minutes("current", *at, "01:00", timed=True)
    rng = np.random.default_rng(88)
    changed, kept = np.flatnonzero(m < plain), np.flatnonzero((m == plain) & (m < 255))
    for cell in rng.choice(changed, 12, replace=False):
        r = b.route_answer(*at, dep, int(cell))
        assert (r["minutes"], r["walk_only"]) == (m[cell], True) and not r.get("legs")
        shown = next(r for r in b.detail(*at, dep, int(cell)) if r.get("map"))
        assert shown.get("map_minutes", shown["minutes"]) == m[cell]
        assert b.detail_walks(*at, int(cell), [])["direct"]["total_s"] // 60 == m[cell]
    for cell in rng.choice(kept, 12, replace=False):
        assert b.route_answer(*at, dep, int(cell))["minutes"] == m[cell]
    for cell in rng.choice(np.flatnonzero(timed < 255), 12, replace=False):
        assert b.route_answer(*at, dep, int(cell), timed=True, rider=True)["minutes"] == timed[cell]


@pytest.mark.needs("bundle", "grid")
def test_the_finer_maps_walk_is_the_cells(engine):
    """The points of a finer tile taken at the cells' centres: the same walks as the 200 m map's."""
    import idf_raptor

    from idf_transit import fine

    b, at = engine.bundle("current"), PLACES["Massy"]
    walk, (lat, lon) = _walked(b, at), b.centres()
    cells = np.random.default_rng(88).choice(np.flatnonzero(walk < 255), 400, replace=False)
    a = fine.egress_table(b, lat[cells], lon[cells])
    e = idf_raptor.Egress(*a["link"], a["offsets"], a["stops"], a["costs"])
    before = np.random.default_rng(1).integers(31, 121, 400).astype(np.uint8)
    before[::5] = 255
    got = on_foot.tile(b, e, (lat[cells], lon[cells]), *at, before.copy())
    assert np.array_equal(got, np.minimum(before, walk[cells])) and (got < before).sum() > 100
