"""Finer isochrones (fine.py, ticket #25): egress tables built on demand for any points must be R5's.

The grid's own cells are points like any others: the table built here for them must equal the
bundle's (R5's EgressCostTable plus the station exits), and the minutes through the fine path the
grid's (Bundle.travel_times)."""

from __future__ import annotations

import datetime as dt

import numpy as np
import pytest

pytestmark = pytest.mark.needs("bundle", "grid")


@pytest.fixture(scope="module")
def setup():
    from pyproj import Transformer

    from idf_transit import bundle
    from idf_transit.census import load_grid

    if not (bundle.path_for("current") / "grid_r5").exists():
        pytest.skip("missing data: R5's grid table, cell centres (idf-transit bundle --r5-grid)")
    # the fine lattice's points against the grid's cell centres: R5's table (IDF_CELLS=centre)
    b = bundle.Bundle(bundle.path_for("current"), cells="centre")
    if not (b.folder / "pathways" / "out_stop.npy").exists():
        pytest.skip("missing data: the bundle's exits (python -m idf_transit.bundle current --exits)")
    g = load_grid()
    cx, cy = g.geometry.centroid.x.to_numpy(), g.geometry.centroid.y.to_numpy()
    X, Y = Transformer.from_crs(4326, 3035, always_xy=True).transform(2.3553, 48.8809)  # Gare du Nord: exits
    cells = np.flatnonzero((np.abs(cx - X) < 1000) & (np.abs(cy - Y) < 1000))
    return b, cells


def test_egress_tables_are_r5s_for_grid_cells(setup):
    from idf_transit import fine

    b, cells = setup
    r = fine.check_against_grid(b, cells)
    assert r["linkage_identical"] == len(cells)
    for k in ("grid linkage", "snapper linkage"):
        assert r[k]["identical"] == len(cells), r[k]


def test_fine_minutes_equal_the_grids(setup):
    import idf_raptor

    from idf_transit import fine
    from idf_transit.isochrones import grid_destinations

    b, cells = setup
    g = grid_destinations()
    a = fine.egress_table(b, g.geometry.y.to_numpy()[cells], g.geometry.x.to_numpy()[cells])
    e = idf_raptor.Egress(*a["link"], a["offsets"], a["stops"], a["costs"])
    b._use_gpu = lambda: False
    for lat, lon, hhmm in [(48.8457, 2.4265, "08:00"), (48.83, 2.37, "01:00")]:
        t = dt.time.fromisoformat(hhmm)
        dep = dt.datetime.combine(b.day + dt.timedelta(days=1) if t < dt.time(5) else b.day, t)
        want = b.travel_times(lat, lon, dep)[cells]
        got = fine.tile_minutes(b, [e], lat, lon, dep)[0][0]
        got = np.where(got >= 2**31 - 1, np.nan, got).astype(np.float32)
        assert np.array_equal(np.nan_to_num(want, nan=-1), np.nan_to_num(got, nan=-1))
        # the timed rider (ticket #60): the 200 m map's timed mode
        want = b.travel_times(lat, lon, dep, timed=True, rider=True)[cells]
        got = fine.tile_minutes(b, [e], lat, lon, dep, n=len(cells), timed=True)[0][0]
        got = np.where(got >= 2**31 - 1, np.nan, got).astype(np.float32)
        assert np.array_equal(np.nan_to_num(want, nan=-1), np.nan_to_num(got, nan=-1))


def test_fine_timed_minutes_equal_the_grids():
    """The finer map in timed mode (ticket #60) follows the 200 m map's rule: the timed rider's plan to each point,
    the ridden time, reduced over the window alike. With the grid's own cells as the finer map's points (their
    linkage and their rows of the bundle's table, unpruned), its minutes by rank, trip counts, minutes with line
    colours and tags are the 200 m map's, and a timed comparison keeps the compared network's trip counts alike."""
    import idf_raptor
    from pyproj import Transformer

    from idf_transit import bundle, fine
    from idf_transit.census import load_grid
    from idf_transit.config import UNREACHED
    from idf_transit.live import departure

    for sc in ("current", "current-stepfree"):
        if not bundle.exists(sc):
            pytest.skip(f"missing data: the network {sc} (idf-transit --scenario {sc} bundle)")
    g = load_grid()
    cx, cy = g.geometry.centroid.x.to_numpy(), g.geometry.centroid.y.to_numpy()
    X, Y = Transformer.from_crs(4326, 3035, always_xy=True).transform(2.3553, 48.8809)  # Gare du Nord: exits
    cells = np.flatnonzero((np.abs(cx - X) < 2000) & (np.abs(cy - Y) < 2000))

    def grid_rows(b):
        off, stops, costs = b._cell_table()
        k = off[cells + 1] - off[cells]
        rows = np.concatenate([np.arange(off[c], off[c + 1]) for c in cells])
        link = [np.ascontiguousarray(np.load(b.folder / "grid" / f"link{i}.npy")[cells]) for i in range(6)]
        return idf_raptor.Egress(*link, np.r_[0, np.cumsum(k)].astype(np.int64), np.ascontiguousarray(stops[rows]),
                                 np.ascontiguousarray(costs[rows]))

    b, bs = bundle.load("current"), bundle.load("current-stepfree")
    e, es = grid_rows(b), grid_rows(bs)
    nan = lambda a: np.nan_to_num(np.where(a >= UNREACHED, np.nan, a).astype(np.float32), nan=-1)  # noqa: E731
    for lat, lon, hhmm in [(48.8457, 2.4265, "08:00"), (48.83, 2.37, "01:00"), (48.862041, 2.346202, "18:00")]:
        dep = departure(b.day, hhmm)
        grid: list = []
        want = b.travel_times(lat, lon, dep, timed=True, counts=grid, rider=True)[cells]
        fine_counts: list = []
        got = fine.tile_minutes(b, [e], lat, lon, dep, n=len(cells), timed=True, counts=fine_counts)[0][0]
        assert (~np.isnan(want)).sum() > len(cells) // 2
        np.testing.assert_array_equal(np.nan_to_num(want, nan=-1), nan(got))
        (c, alts), (fc, falts) = grid[0], fine_counts[0]
        np.testing.assert_array_equal(fc, c[cells])
        np.testing.assert_array_equal(falts, alts[:, cells])
        tw, tg = b.travel_times_tagged(lat, lon, dep, timed=True, rider=True)
        gm, gt = fine.tile_minutes(b, [e], lat, lon, dep, tagged=True, n=len(cells), timed=True)
        np.testing.assert_array_equal(np.nan_to_num(tw[cells], nan=-1), nan(gm[0]))
        np.testing.assert_array_equal(tg[cells], gt[0])
        # a timed comparison (step-free against today's): the 200 m map's own minutes over the compared trip counts
        ref: list = []
        bs.travel_times(lat, lon, departure(bs.day, hhmm), timed=True, counts=ref, rider=True)
        fref: list = []
        fine.tile_minutes(bs, [es], lat, lon, departure(bs.day, hhmm), n=len(cells), timed=True, counts=fref)
        np.testing.assert_array_equal(fref[0][0], ref[0][0][cells])
        np.testing.assert_array_equal(idf_raptor.keep_timed(falts, fc, fref[0][0]),
                                      idf_raptor.keep_timed(alts, c, ref[0][0])[cells])


def test_stop_envelopes_follow_r5():
    from idf_transit import fine

    env = fine.stop_envelopes(np.array([488_800_000]), np.array([23_553_000]))[0]
    # 2000 m of latitude: (int) (2000 / 40041438.5 * 360 * 1e7) fixed units
    assert round((env[1] - env[0]) / 2 * 1e7) == int(2000 / 40041438.5 * 360 * 1e7)
    assert env[2] < 2.3553 < env[3] and env[0] < 48.88 < env[1]


def test_comparison_and_step_free_tiles():
    """LiveEngine.fine with a compared network: its own bytes, then the compared network's, each as
    asked alone; step-free networks are served too (the stop medians of their 200 m map use the same
    walks and exits)."""
    from idf_transit import bundle, live

    for sc in ("current", "current-stepfree"):
        if not bundle.exists(sc):
            pytest.skip(f"missing data: the network {sc} (idf-transit --scenario {sc} bundle)")
    from pyproj import Transformer

    from idf_transit.census import grid_index

    e = live.LiveEngine()
    lat, lon = 48.8457, 2.4265
    _, _, x0, y0 = grid_index()
    x, y = Transformer.from_crs(4326, 3035, always_xy=True).transform(lon, lat)
    tiles = [(int((x - x0) // 2000), int((y - y0) // 2000))]
    n = 20 * 20  # a 100 m tile
    alone = {sc: e.fine(sc, lat, lon, "08:00", tiles, step_m=100)[0] for sc in ("current-stepfree", "current")}
    body, meta = e.fine("current-stepfree", lat, lon, "08:00", tiles, step_m=100, ref="current")
    assert meta["ref"] == "current" and len(body) == 2 * n
    assert body[:n] == alone["current-stepfree"] and body[n:] == alone["current"]
    own, ref = (np.frombuffer(b, np.uint8).astype(int) for b in (body[:n], body[n:]))
    reached = (own < 255) & (ref < 255)
    assert reached.sum() > n // 2
    assert (own[reached] >= ref[reached] - 1).all()  # step-free never faster (the engine's 1 min residue)
    # timed (the rider, ticket #60): the compared network's bytes as asked alone, this network's over as many trips
    alone = {sc: e.fine(sc, lat, lon, "08:00", tiles, step_m=100, timed=True)[0] for sc in ("current-stepfree", "current")}
    body, meta = e.fine("current-stepfree", lat, lon, "08:00", tiles, step_m=100, ref="current", timed=True)
    assert meta["ref"] == "current" and body[n:] == alone["current"]
    own, mine = (np.frombuffer(x, np.uint8).astype(int) for x in (body[:n], alone["current-stepfree"]))
    assert (own <= mine).all() and (own < 255).sum() > n // 2  # the slowest trips dropped: the median no later


def test_tables_free_search_is_the_same():
    """The web version's search (no egress tables: one walk from every stop per departure minute,
    fine.search_minutes, wasm.rs fine_minutes) gives the server's minutes: a tile in the inner
    suburbs, two in Cergy (long edges: points routed again with the exact dominance)."""
    from idf_transit import bundle, fine
    from idf_transit.live import departure

    if not bundle.exists("current"):
        pytest.skip("missing data: the current network (idf-transit bundle)")
    b = bundle.load("current")
    dep = departure(b.day, "08:00")
    for (lat, lon), tiles, step in (((48.8457, 2.4265), [(34, 41)], 25), ((49.037, 2.078), [(21, 53), (21, 52)], 50)):
        egs = fine.FineTiles(b).egress(tiles, step)
        want = fine.tile_minutes(b, egs, lat, lon, dep, n=fine.tile_size(step) ** 2)[0]
        got = fine.search_minutes(b, tiles, lat, lon, dep, step_m=step)
        for w, g in zip(want, got):
            assert (w < 255).sum() > len(w) // 2
            np.testing.assert_array_equal(g, w)


def test_tables_free_search_is_the_same_timed():
    """The web version's search for the timed rider (fine.search_minutes ``timed``, wasm.rs fine_minutes with a
    planner) gives the server's minutes (egress tables, Egress.rider_minutes): central Paris, the inner suburbs,
    Cergy, by day and night. And the timed rider differs from the show up and go rider there (not the same map)."""
    from idf_transit import bundle, fine
    from idf_transit.live import departure

    if not bundle.exists("current"):
        pytest.skip("missing data: the current network (idf-transit bundle)")
    b = bundle.load("current")
    differ = 0
    for (lat, lon), tiles, step, hhmm in (((48.8457, 2.4265), [(34, 41)], 25, "08:00"),
                                          ((49.037, 2.078), [(21, 53), (21, 52)], 50, "08:00"),
                                          ((48.862041, 2.346202), [(31, 42)], 100, "01:00")):
        dep = departure(b.day, hhmm)
        egs = fine.FineTiles(b).egress(tiles, step)
        want = fine.tile_minutes(b, egs, lat, lon, dep, n=fine.tile_size(step) ** 2, timed=True)[0]
        got = fine.search_minutes(b, tiles, lat, lon, dep, step_m=step, timed=True)
        plain = fine.tile_minutes(b, egs, lat, lon, dep, n=fine.tile_size(step) ** 2)[0]
        for w, g, p in zip(want, got, plain):
            assert (w < 255).sum() > len(w) // 2
            np.testing.assert_array_equal(g, w)
            differ += int((w != p).sum())
    assert differ > 0


def test_lattice_points_without_pyproj():
    """The web engine's lattice points (fine.rs tile_points, its own LAEA inverse) are pyproj's to
    1e-12 degree (0.1 mm)."""
    import idf_raptor

    from idf_transit import fine
    from idf_transit.census import grid_index

    _, _, x0, y0 = grid_index()
    for step in fine.STEPS_M:
        for tx, ty in ((31, 42), (0, 0), (60, 70), (21, 53)):
            want = fine.tile_points(tx, ty, step)
            got = idf_raptor.fine_tile_points(float(x0), float(y0), float(step), fine.tile_size(step), tx, ty)
            assert np.abs(got[0] - want[0]).max() < 1e-12 and np.abs(got[1] - want[1]).max() < 1e-12
