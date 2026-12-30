"""The Rust transit search must be byte-identical to R5's FastRaptorWorker.

These tests need the downloaded data and the cached R5 network (they take
~1 min). The full sweep (hundreds of cases) is scripts/verify_fastraptor.py.
"""

import datetime as dt

import numpy as np
import pytest

from idf_transit.config import SOURCES, board_wait_s

pytestmark = [pytest.mark.jvm,
              pytest.mark.skipif(not SOURCES["gtfs"].path.exists(), reason="missing data: IDFM's timetable (idf-transit download)")]


def _cells() -> str:
    from idf_transit.settings import current

    return current().model.cells


# R5 knows cell centres only: the Rust grid propagation equals it with R5's table of the grid (IDF_CELLS=centre),
# not with the stop medians (the default since 2026-12-11, NOTES.md "Build and matrix optimisations")
centre_cells = pytest.mark.skipif(_cells() != "centre", reason="compares the grid with R5's: run with IDF_CELLS=centre")

ORIGINS = [(48.862041, 2.346202), (48.8925, 2.2380), (48.7289, 2.3611), (48.6243, 2.4290)]
MAX = dt.timedelta(minutes=90)



@pytest.fixture(autouse=True, scope="module")
def _r5_boarding_wait():
    """These tests compare the engine with R5's own FastRaptorWorker: R5 waits 60 s before boarding (ticket #52)."""
    from idf_transit.config import r5_board_wait

    with r5_board_wait():
        yield

@pytest.fixture(scope="module")
def fr():
    pytest.importorskip("idf_raptor")
    from idf_transit import fastraptor

    return fastraptor


def same_bytes(a: np.ndarray, b: np.ndarray) -> bool:
    return a.shape == b.shape and a.dtype == b.dtype == np.int32 and a.tobytes() == b.tobytes()


@pytest.mark.parametrize("origin", ORIGINS)
def test_identical_to_r5(fr, origin):
    task = fr.request(origin, max_time=MAX)
    acc = fr.access(task)
    assert len(acc.stops) > 0
    assert same_bytes(fr.route(fr.export_transit(task), task, acc), fr.route_r5(task, acc))


@pytest.mark.parametrize(
    "over",
    [
        {"max_public_transport_rides": 1},
        {"departure": (0, dt.time(23, 40))},  # window runs past midnight (days after the representative Tuesday)
        {"speed_walking": 4.0},  # float32 rounding of 1.1111 m/s
        {"modes": ("SUBWAY", "WALK")},
        {"departure": (5, dt.time(8, 0))},  # Sunday service
    ],
    ids=["1 ride", "past midnight", "4 km/h", "metro only", "sunday"],
)
def test_identical_to_r5_variants(fr, over):
    if "departure" in over:  # relative to the feed's day: the test survives GTFS updates
        from idf_transit.network import representative_weekday

        days, at = over["departure"]
        over = {"departure": dt.datetime.combine(representative_weekday() + dt.timedelta(days=days), at)}
    task = fr.request(ORIGINS[0], **({"max_time": MAX} | over))
    acc = fr.access(task)
    assert same_bytes(fr.route(fr.export_transit(task), task, acc), fr.route_r5(task, acc))


def test_identical_on_random_access(fr):
    task = fr.request(ORIGINS[0], max_time=MAX)
    transit = fr.export_transit(task)
    rng = np.random.default_rng(0)
    for k in (1, 50, 3000):
        stops = rng.choice(transit.n_stops, k, replace=False)
        acc = fr.synthetic_access(stops, rng.integers(0, 90 * 60, k))
        assert same_bytes(fr.route(transit, task, acc), fr.route_r5(task, acc))


def test_end_to_end_travel_times_identical(fr):
    """Rust stop times + R5's own propagation == R5's complete TravelTimeComputer."""
    import jpype

    from idf_transit.jvm import import_r5py

    import_r5py()  # the JVM, before its classes (when this test runs alone)
    from com.conveyal.r5.analyst import TravelTimeComputer, TravelTimeReducer
    from com.conveyal.r5.profile import PerTargetPropagater, StreetMode
    from com.conveyal.r5.streets import LinkedPointSet
    from java.util import EnumSet

    from idf_transit.isochrones import _grid_pointset
    from idf_transit.network import load_network

    from idf_transit.network import ensure_distance_tables

    net = load_network()._transport_network
    ensure_distance_tables()  # R5 itself computes below: its walking tables (not stored in the network file)
    pointset = _grid_pointset()
    for origin in ORIGINS[:2]:
        task = fr.request(origin, max_time=MAX)
        task.destinationPointSets = [pointset]
        expected = np.asarray(TravelTimeComputer(task, net).computeTravelTimes().travelTimes.getValues()[0], np.int32)

        acc = fr.access_r5(task)  # R5's router, for its own eval below
        stop_times = fr.route(fr.export_transit(task), task, acc)
        linked = net.linkageCache.getLinkage(pointset, net.streetLayer, StreetMode.WALK)
        cost = jpype.JProxy(LinkedPointSet.CostToVertexFunction, dict(getCost=acc.router.getTravelTimeToVertex))
        speed = int(np.float32(task.getSpeedForMode(StreetMode.WALK)) * np.float32(1000))
        direct = linked.eval(cost, jpype.JObject(speed, jpype.java.lang.Integer), fr.walk_speed_mm_per_s(task),
                             acc.router.getOriginSplit())
        rows = jpype.JArray(jpype.JInt, 2)([jpype.JArray(jpype.JInt)(r) for r in stop_times])
        prop = PerTargetPropagater(pointset, net.streetLayer, EnumSet.of(StreetMode.WALK), task, rows, direct.travelTimes)
        prop.travelTimeReducer = TravelTimeReducer(task, net)
        got = np.asarray(prop.propagate().travelTimes.getValues()[0], np.int32)
        assert same_bytes(got, expected)
        assert (got < 90).sum() > 10_000  # a real isochrone, not an empty one


@pytest.mark.parametrize(
    "over",
    [{}, {"modes": ("WALK",)}, {"modes": ("SUBWAY", "WALK"), "max_time": dt.timedelta(minutes=45)}],
    ids=["transit", "walk only", "metro 45 min"],
)
@centre_cells
def test_rust_pipeline_identical_to_r5_travel_time_computer(fr, over):
    """Rust search + Rust propagation == R5's complete TravelTimeComputer (minutes to all cells)."""
    from idf_transit.isochrones import _grid_pointset

    ps = _grid_pointset()
    for origin in ORIGINS[:3] + [(49.6, 0.5)]:  # last one is outside the street network
        task = fr.request(origin, **({"max_time": MAX} | over))
        assert same_bytes(fr.travel_times_minutes(task, ps), fr.travel_times_minutes_r5(task, ps))


@centre_cells
def test_travel_time_matrix_engines_agree_in_parallel():
    pytest.importorskip("idf_raptor")
    from idf_transit.isochrones import travel_time_matrix

    origins = ORIGINS + [(48.8448, 2.3735), (48.9362, 2.3590)]
    rust = travel_time_matrix(origins, max_time=MAX, engine="rust", workers=4, transfers="r5", pathways=False, source="r5")
    r5 = travel_time_matrix(origins, max_time=MAX, engine="r5", workers=4, source="r5")
    assert rust.shape == r5.shape == (len(origins), 304239)
    assert np.array_equal(rust, r5, equal_nan=True)


# --------------------------------------------------------------------------- #
# Separate walking limits (Rust engine only)
# --------------------------------------------------------------------------- #
WALK_ORIGINS = [ORIGINS[0], (48.70, 2.10), (48.9362, 2.3590)]  # centre, outer suburb, Saint-Denis


def test_wider_search_filtered_equals_r5_search_at_smaller_cap(fr):
    """R5 keeps states strictly below its limit; durations only grow along a walk,
    so filtering a wider search reproduces the narrower one exactly."""
    for origin in WALK_ORIGINS:
        task = fr.request(origin, max_time=MAX)
        for small, big in [(10, 25), (25, 60), (20, 90)]:
            a = fr.access_r5(task, limit_s=small * 60)
            b = fr.access_r5(task, limit_s=big * 60)
            keep = b.seconds < small * 60
            assert dict(zip(a.stops.tolist(), a.seconds.tolist())) == dict(zip(b.stops[keep].tolist(), b.seconds[keep].tolist()))
            va, vb = a.router.getReachedVertices(), b.router.getReachedVertices()
            ka, kb, xb = np.asarray(va.keys()), np.asarray(vb.keys()), np.asarray(vb.values())
            assert dict(zip(ka.tolist(), np.asarray(va.values()).tolist())) == dict(zip(kb[xb < small * 60].tolist(), xb[xb < small * 60].tolist()))


def test_rust_walk_search_identical_to_r5(fr):
    """The Rust access search == R5's StreetRouter: vertex and stop times,
    initial states and origin split, at several limits (incl. the 1 s edge case)."""
    rng = np.random.default_rng(5)
    task = fr.request(ORIGINS[0], max_time=MAX)
    origins = WALK_ORIGINS + [(48.85 + d, 2.35 + e) for d, e in rng.uniform(-0.25, 0.25, (12, 2))]
    for lat, lon in origins:
        for limit in (None, 1, 600, 2700):
            a, b = fr.access(task, lat, lon, limit_s=limit), fr.access_r5(task, lat, lon, limit_s=limit)
            assert (a is None) == (b is None)
            if a is None:
                continue
            assert same_bytes(a.vertex_times, b.vertex_times)
            assert dict(zip(a.stops.tolist(), a.seconds.tolist())) == dict(zip(b.stops.tolist(), b.seconds.tolist()))
            assert a.initial == b.initial and a.split == b.split


@pytest.mark.parametrize("minutes", [10, 25, 45])
@centre_cells
def test_equal_walk_limits_reproduce_r5(minutes):
    pytest.importorskip("idf_raptor")
    from idf_transit.isochrones import travel_time_matrix

    w = dt.timedelta(minutes=minutes)
    rust = travel_time_matrix(WALK_ORIGINS, max_time=MAX, engine="rust", transfers="r5", pathways=False,
                              access_walk=w, egress_walk=w, transfer_walk=w, direct_walk=w, source="r5")
    r5 = travel_time_matrix(WALK_ORIGINS, max_time=MAX, engine="r5", max_time_walking=w, source="r5")
    assert np.array_equal(rust, r5, equal_nan=True)


@centre_cells
def test_long_direct_walk_equals_min_of_r5_runs():
    """access = egress = transfer = 25 min, direct = 60 min must equal, cell by cell,
    min(R5 with a single 25-min cap, R5 walking only for up to 60 min): percentiles
    and whole-minute rounding both commute with a minimum against a constant."""
    pytest.importorskip("idf_raptor")
    from idf_transit.isochrones import travel_time_matrix

    short, long_ = dt.timedelta(minutes=25), dt.timedelta(minutes=60)
    mixed = travel_time_matrix(WALK_ORIGINS, max_time=MAX, engine="rust", transfers="r5", pathways=False, access_walk=short,
                               egress_walk=short, transfer_walk=short, direct_walk=long_, source="r5")
    transit25 = travel_time_matrix(WALK_ORIGINS, max_time=MAX, engine="r5", max_time_walking=short, source="r5")
    walk60 = travel_time_matrix(WALK_ORIGINS, max_time=long_, engine="r5", modes=("WALK",), source="r5")
    expected = np.fmin(transit25, walk60)
    assert np.array_equal(mixed, expected, equal_nan=True)
    assert (np.nan_to_num(mixed, nan=1e9) < np.nan_to_num(transit25, nan=1e9)).sum() > 0  # the long walk matters somewhere


@pytest.mark.parametrize("leg", ["access", "egress", "transfer", "direct"])
def test_raising_one_walk_limit_never_slows_anything(leg):
    pytest.importorskip("idf_raptor")
    from idf_transit.isochrones import travel_time_matrix

    base = {f"{x}_walk": dt.timedelta(minutes=8) for x in ("access", "egress", "transfer", "direct")}
    raised = base | {f"{leg}_walk": dt.timedelta(minutes=40)}
    a = np.nan_to_num(travel_time_matrix(WALK_ORIGINS, max_time=MAX, engine="rust", **base, source="r5"), nan=1e9)
    b = np.nan_to_num(travel_time_matrix(WALK_ORIGINS, max_time=MAX, engine="rust", **raised, source="r5"), nan=1e9)
    assert (b <= a).all()
    assert (b < a).sum() > 0  # and the limit actually has an effect


def test_gpu_propagation_identical_to_cpu():
    raptor = pytest.importorskip("idf_raptor")
    if not raptor.HAS_GPU:
        pytest.skip("built without GPU support")
    from idf_transit.isochrones import travel_time_matrix

    origins = ORIGINS + [(48.8448, 2.3735), (49.6, 0.5)]  # last one is outside the street network
    gpu = travel_time_matrix(origins, max_time=MAX, device="gpu", workers=3, source="r5")
    cpu = travel_time_matrix(origins, max_time=MAX, device="cpu", workers=3, source="r5")
    assert np.array_equal(gpu, cpu, equal_nan=True)
    # and with a window over 64 minutes (the fallback kernel) and separate walking limits
    w = dt.timedelta(minutes=20)
    kw = dict(max_time=MAX, departure_time_window=dt.timedelta(minutes=70), access_walk=w, egress_walk=w)
    assert np.array_equal(travel_time_matrix(origins[:3], device="gpu", **kw, source="r5"),
                          travel_time_matrix(origins[:3], device="cpu", **kw, source="r5"), equal_nan=True)


# --------------------------------------------------------------------------- #
# IDFM transfer times
# --------------------------------------------------------------------------- #
def test_idfm_transfer_table(fr):
    """Every IDFM pair takes max(R5 walk, declared time - boarding wait) at 4.8 km/h,
    no transfer gets shorter, and pairs IDFM doesn't declare are untouched. Changes marked inside a station (corrected
    feed after v9, ticket #80) take the feed's time as it is, shorter than the walk or not."""
    import pandas as pd

    task = fr.request(ORIGINS[0], max_time=MAX)
    a = fr.export_arrays(task)
    b = fr.with_idfm_transfers(a)

    def table(x):
        off, f = x["street_transfer_offsets"], x["street_transfers"].reshape(-1, 2)
        return pd.DataFrame({"from": np.repeat(np.arange(len(off) - 1), np.diff(off) // 2),
                             "to": f[:, 0], "mm": f[:, 1]}).astype(np.int64)

    r5, new, idfm = table(a), table(b), fr.idfm_transfers()
    assert len(idfm) > 150_000
    assert not new.duplicated(["from", "to"]).any()
    m = r5.merge(new, on=["from", "to"], how="outer", suffixes=("_r5", "_new")).merge(idfm, on=["from", "to"], how="left")
    assert m.mm_new.notna().all() and (m.mm_new >= m.mm_r5.fillna(0))[m.inside != 1].all()
    other = m[m.seconds.isna()]
    assert (other.mm_new == other.mm_r5).all()
    d = m[m.seconds.notna()]
    speed = fr.walk_speed_mm_per_s(task)
    assert speed == fr.WALK_MM_PER_S
    want = np.maximum((d.mm_r5.fillna(0) // speed).where(d.inside != 1, 0), np.maximum(d.seconds - board_wait_s(), 0))
    assert (d.mm_new // speed == want).all()


def test_idfm_transfers_change_transfers_only():
    """The model's change times (IDFM's, corrected) move journeys with changes, more often slower than R5's street walks
    between stops, and leave walking alone. Slower for most until 2026-12-21, when the planner's margin was taken off them."""
    pytest.importorskip("idf_raptor")
    from idf_transit.isochrones import travel_time_matrix

    r5 = np.nan_to_num(travel_time_matrix(ORIGINS[:3], max_time=MAX, transfers="r5", source="r5"), nan=1e9)
    idfm = np.nan_to_num(travel_time_matrix(ORIGINS[:3], max_time=MAX, transfers="idfm", source="r5"), nan=1e9)
    reached = (r5 < 1e9) & (idfm < 1e9)
    assert (idfm != r5)[reached].mean() > 0.3  # transfers matter...
    assert (idfm > r5)[reached].mean() > 2 * (idfm < r5)[reached].mean()  # ...and slow things more than they speed them up
    walk = dict(max_time=MAX, modes=("WALK",))
    assert np.array_equal(travel_time_matrix(ORIGINS[:3], transfers="r5", **walk, source="r5"),
                          travel_time_matrix(ORIGINS[:3], transfers="idfm", **walk, source="r5"), equal_nan=True)
    with pytest.raises(ValueError):
        travel_time_matrix(ORIGINS[:1], engine="r5", transfers="idfm", source="r5")


# --------------------------------------------------------------------------- #
# Station entrances (pathways.txt)
# --------------------------------------------------------------------------- #
def test_access_through_entrances_rule():
    pytest.importorskip("idf_raptor")
    from idf_transit import stations

    pw = stations.pathways()
    inb = pw[pw.inbound]
    station = int(inb.stop.iloc[0])
    other = int(np.setdiff1d(np.arange(station + 1, station + 50_000), inb.stop.unique())[0])
    ent_s = np.full(len(stations.entrances()), stations.UNREACHED, np.int32)
    mine = inb[inb.stop == station]
    ent_s[mine.entrance.to_numpy()] = 100 + 10 * np.arange(len(mine))
    stops, secs = stations.access_through_entrances(np.array([station, other], np.int32),
                                                    np.array([5, 7], np.int32), ent_s, 1333, 1800)
    got = dict(zip(stops.tolist(), secs.tolist()))
    assert got[other] == 7  # no pathway: R5's walk kept
    assert got[station] == min(100 + 10 * k + m // 1333 for k, m in enumerate(mine.mm))  # R5's 5 s replaced
    # nothing reached through an entrance -> the station stop is dropped
    stops, _ = stations.access_through_entrances(np.array([station], np.int32), np.array([5], np.int32),
                                                 np.full_like(ent_s, stations.UNREACHED), 1333, 1800)
    assert station not in stops


def test_egress_table_with_exits(fr):
    from idf_transit import stations
    from idf_transit.isochrones import _grid_pointset

    ps = _grid_pointset()
    base, pw_egress = fr.export_egress(ps), fr.export_egress(ps, True)
    a = fr._egress_arrays_cached(ps)
    off, stops, costs = stations.egress_table_with_exits(a["offsets"], a["stops"], a["costs"], base, base.n_points)
    out_pw = stations.pathways().query("not inbound")
    exits = set(out_pw.stop)
    walks = stations.exit_walks(base, base.n_points)
    rng = np.random.default_rng(3)
    points = rng.choice(np.flatnonzero(np.diff(off) > 0), 300, replace=False)
    for p in points:
        new = dict(zip(stops[off[p]:off[p + 1]].tolist(), costs[off[p]:off[p + 1]].tolist()))
        old = dict(zip(a["stops"][a["offsets"][p]:a["offsets"][p + 1]].tolist(),
                       a["costs"][a["offsets"][p]:a["offsets"][p + 1]].tolist()))
        assert {s: c for s, c in old.items() if s not in exits} == {s: c for s, c in new.items() if s not in exits}
        w = walks[walks.point == p].merge(out_pw, on="entrance")
        want = (w.mm_x + w.mm_y).groupby(w.stop).min().to_dict() if len(w) else {}
        assert {s: c for s, c in new.items() if s in exits} == want
    assert pw_egress.n_points == base.n_points


def test_pathways_options():
    pytest.importorskip("idf_raptor")
    from idf_transit.isochrones import travel_time_matrix

    with pytest.raises(ValueError):
        travel_time_matrix(ORIGINS[:1], engine="r5", pathways=True, source="r5")
    off = np.nan_to_num(travel_time_matrix(ORIGINS[:2], max_time=MAX, pathways=False, source="r5"), nan=1e9)
    on = np.nan_to_num(travel_time_matrix(ORIGINS[:2], max_time=MAX, pathways=True, source="r5"), nan=1e9)
    assert (on != off).mean() > 0.05


def test_origin_far_along_its_edge(fr):
    """R5 keeps the walk search's two initial states (the ends of the origin's
    edge) even past its limit: here both are over the 5-min limit, and they time
    18 of the 20 cells R5 reaches."""
    from idf_transit.isochrones import _grid_pointset

    ps = _grid_pointset()
    kw = dict(max_time=MAX, max_time_walking=dt.timedelta(minutes=5))
    origin = (49.017209, 2.865136)  # a long rural road east of Meaux
    ref = fr.travel_times_minutes_r5(fr.request(origin, **kw), ps)
    assert same_bytes(fr.travel_times_minutes(fr.request(origin, **kw), ps), ref)
    task = fr.request(origin, **kw)
    assert same_bytes(fr.travel_times_gpu([fr.prepare(task, ps, transit_on_gpu=True)], task, ps)[0], ref)
    assert (ref < fr.UNREACHED).sum() >= 20


def test_service_days_span_is_r5_by_day(fr):
    """At 08:00 no shifted trip can be boarded: "span" gives R5's result."""
    task = fr.request(ORIGINS[0], max_time=MAX)
    acc = fr.access(task)
    assert same_bytes(fr.route(fr.export_transit(task, service_days="span"), task, acc), fr.route_r5(task, acc))


def test_service_days_span_at_night(fr):
    """After midnight, "span" adds the previous day's trips running past
    midnight (IDFM lists the last metros as 24:xx). More trips can only help:
    never worse than R5 on the night's date, nor than R5 on the previous
    service day at the same instant (24:30), where those trips are its own;
    and it reaches stops R5 on the night's date doesn't."""
    from idf_transit.network import representative_weekday

    day = representative_weekday()  # the feed's day (survives GTFS updates: 2026-12-08 then 2027-01-05)
    night = fr.request(ORIGINS[0], dt.datetime.combine(day + dt.timedelta(days=1), dt.time(0, 30)), max_time=MAX)
    acc = fr.access(night)
    span = fr.route(fr.export_transit(night, service_days="span"), night, acc)
    same_day = fr.route_r5(night, acc)
    prev = fr.request(ORIGINS[0], dt.datetime.combine(day, dt.time(8, 0)), max_time=MAX)
    prev.fromTime, prev.toTime = night.fromTime + 86400, night.toTime + 86400
    prev_day = fr.route(fr.export_transit(prev), prev, acc)  # R5's model, checked by the identity tests
    assert span.shape == same_day.shape == prev_day.shape
    assert (span <= same_day).all() and (span <= prev_day).all()
    reached = lambda a: int((a != fr.UNREACHED).sum())
    assert reached(span) > reached(same_day)


def test_egress_disk_cache_equals_r5(fr):
    """The egress arrays cached on disk are R5's linkage and egress table, as
    exported from R5 now (the export rebuilds R5's walking tables if scrubbed).
    r5=True: R5's own table, whatever the cell model (the stop medians are the bundle's grid/)."""
    from idf_transit.isochrones import _grid_pointset
    from idf_transit.network import ensure_distance_tables

    ps = _grid_pointset()
    cached = fr._egress_arrays_cached(ps, r5=True)
    ensure_distance_tables()
    fresh = fr._egress_arrays(ps)
    for k in ("offsets", "stops", "costs"):
        assert np.array_equal(cached[k], fresh[k]), k
    assert all(np.array_equal(x, y) for x, y in zip(cached["link"], fresh["link"]))


# --------------------------------------------------------------------------- #
# Bulk copies out of R5 (jvm.bulk, java/Bulk.java)
# --------------------------------------------------------------------------- #
def test_bulk_copies_match_element_by_element(fr, monkeypatch):
    """The streets and timetables copied with the Java helper are the arrays copied one element at a
    time (the path for a Java runtime without a compiler)."""
    from idf_transit import jvm, network, r5_export

    tn = network.load_network()._transport_network
    task = fr.request(ORIGINS[0], max_time=MAX)
    assert jvm.bulk() is not None
    fast = [r5_export.street_arrays(tn), r5_export.export_arrays(task, "span")]
    monkeypatch.setattr(jvm, "_BULK", [None])
    slow = [r5_export.street_arrays(tn), r5_export.export_arrays(task, "span")]
    for f, s in zip(fast, slow):
        assert f.keys() == s.keys()
        for k in f:
            assert np.asarray(f[k]).dtype == np.asarray(s[k]).dtype and np.array_equal(f[k], s[k]), k
