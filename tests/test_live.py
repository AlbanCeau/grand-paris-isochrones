"""The live map's engine without a server or a bundle: reach curves, the night
rule, the baseline bytes; and the raster index (needs the grid)."""

from __future__ import annotations

import datetime as dt
import numpy as np
import pytest

from idf_transit import live


class FakeBundle:
    day = dt.date(2026, 12, 8)

    def __init__(self, value, trips=1):
        self.value, self.departures, self.trips = value, [], trips

    def travel_times(self, lat, lon, dep, off=(), timed=False, counts=None, threads=1, rider=False):
        self.departures.append(dep)
        self.threads = threads
        if counts is not None:  # timed: trip counts per cell, minutes by rank (8 rows, row 0 the map's)
            ranks = np.full((8, 4), 255, np.uint8)
            ranks[:, 0] = np.arange(self.value, self.value - 8, -1)  # cell 0: one minute faster each rank
            ranks[0, 2:] = [120, 0]
            counts.append((np.array([self.trips, 0, 1, 1], np.uint8), ranks))
        return np.array([self.value, np.nan, 130.0, 0.0], np.float32)

    def travel_times_tagged(self, lat, lon, dep, off=(), timed=False, rider=False):  # tags: walk, (unreached), line 4 then a bus, line 0
        return self.travel_times(lat, lon, dep, off), np.array([0, 7, 11, 2], np.int32)

    def route_search(self, lat, lon, dep, off=()):  # the hover's search, started after a click
        self.searched = (lat, lon, dep)

    def lines(self):  # six RER routes, one pattern each, named L0..L5
        import idf_raptor

        return idf_raptor.Lines(np.arange(6, dtype=np.int32), np.full(6, 1, np.uint8), [f"L{r}" for r in range(6)],
                                np.full(6, 2, np.int32), ["123456"] * 6, [])


@pytest.fixture
def engine(monkeypatch):
    from idf_transit import bundle, on_foot

    monkeypatch.setattr(bundle, "exists", lambda s: pytest.fail("a bundle was looked up"))
    monkeypatch.setattr(on_foot, "click", lambda b, lat, lon, m, tags=None, ranks=None: m)  # no streets (test_on_foot.py)
    return live.LiveEngine(  # no grid, no bundle loaded
        pop=np.array([10.0, 20.0, 40.0, 80.0]), jobs=np.array([1.0, 2.0, 4.0, 8.0]),
        bundles={"current": FakeBundle(5.0, 2), "gpe2031": FakeBundle(30.0, 20), "gpe2031-stepfree": FakeBundle(9.0)})


def test_minutes_bytes_and_night_rule(engine):
    m, _, dep = engine.minutes("current", 48.8, 2.3, "04:59")
    assert m.tolist() == [5, 255, 120, 0]  # NaN -> 255, capped at 120
    assert engine.bundle("current").threads == 0  # a click: the CPU propagation on every core (ticket #46)
    assert dep == dt.datetime(2026, 12, 9, 4, 59)  # before 05:00: the next night
    _, _, dep = engine.minutes("current", 48.8, 2.3, "05:00")
    assert dep == dt.datetime(2026, 12, 8, 5, 0)


def test_reach_is_cumulative_and_ignores_unreached(engine):
    _, r = engine.query(48.8, 2.3, "08:00")  # minutes 5, (unreached), 120, 0
    assert len(r["reach_pop"]) == live.MAX_MINUTES + 1
    assert r["reach_pop"][0] == 80 and r["reach_pop"][5] == 90 and r["reach_pop"][119] == 90
    assert r["reach_pop"][120] == 130 and r["reach_jobs"][120] == 13  # 255 never counted


def test_query_appends_the_baseline_for_another_network(engine):
    body, meta = engine.query(48.8, 2.3, "08:00", "gpe2031")
    assert body == bytes([30, 255, 120, 0, 5, 255, 120, 0]) and meta["baseline"] and "base_reach_pop" in meta
    body, meta = engine.query(48.8, 2.3, "08:00", "gpe2031", baseline=False)
    assert len(body) == 4 and "baseline" not in meta
    body, meta = engine.query(48.8, 2.3, "08:00")
    assert len(body) == 4 and "baseline" not in meta


def test_step_free_is_compared_with_its_own_network(engine):
    body, meta = engine.query(48.8, 2.3, "08:00", "gpe2031-stepfree", ref="gpe2031")
    assert body == bytes([9, 255, 120, 0, 30, 255, 120, 0]) and meta["ref"] == "gpe2031"
    body, meta = engine.query(48.8, 2.3, "08:00", "gpe2031", ref="gpe2031")  # the reference itself: no baseline
    assert len(body) == 4 and "ref" not in meta


@pytest.mark.needs("grid")
def test_raster_index_covers_the_grid():
    import pyproj

    from idf_transit.census import load_grid
    from idf_transit.config import CRS_GRID

    r = live.raster_index()
    idx, n = r["index"], r["n_cells"]
    assert idx.shape == (r["width"] * r["height"],) and idx.max() == n  # pixels outside the grid
    grid = load_grid()
    assert n == len(grid)
    # every populated cell is under at least one pixel (100 m pixels, 200 m cells)
    assert np.isin(np.flatnonzero(grid["pop"].to_numpy() > 0), idx).all()
    # the pixel under a cell's centre is that cell
    (w, nl), (e, _), (_, s) = r["corners"][0], r["corners"][1], r["corners"][2]
    to_merc = pyproj.Transformer.from_crs("EPSG:4326", "EPSG:3857", always_xy=True)
    x0, y1 = to_merc.transform(w, nl)
    x1, y0 = to_merc.transform(e, s)
    c = grid.geometry.centroid.iloc[[1000, 50_000, 200_000]]
    cx, cy = pyproj.Transformer.from_crs(CRS_GRID, "EPSG:3857", always_xy=True).transform(c.x.to_numpy(), c.y.to_numpy())
    col = ((cx - x0) / (x1 - x0) * r["width"]).astype(int)
    row = ((y1 - cy) / (y1 - y0) * r["height"]).astype(int)
    assert idx[row * r["width"] + col].tolist() == [1000, 50_000, 200_000]


def test_tagged_query_appends_uint16_tags_after_the_baseline(engine):
    body, meta = engine.query(48.8, 2.3, "08:00", "gpe2031", tagged=True)
    assert meta["tagged"] and meta["baseline"]
    assert body[:4] == bytes([30, 255, 120, 0]) and body[4:8] == bytes([5, 255, 120, 0])
    assert np.frombuffer(body[8:], "<u2").tolist() == [0, 0, 11, 2]  # unreached cell: no tag
    assert [l["id"] for l in meta["lines"]] == [0, 4]
    assert meta["lines"][0] == {"id": 0, "name": "L0", "color": "#123456", "mode": "rer"}


def test_a_click_starts_the_hover_search_after_a_pause(engine, monkeypatch):
    import time

    monkeypatch.setattr(live.LiveEngine, "ROUTE_PREWARM_S", 0.05)
    engine.query(48.8, 2.3, "08:00")
    engine.query(48.9, 2.4, "08:00")  # the next click cancels the first one's
    time.sleep(0.3)
    assert engine.bundles["current"].searched[:2] == (48.9, 2.4)


def test_a_timed_click_starts_no_show_up_search(engine, monkeypatch):
    import time

    monkeypatch.setattr(live.LiveEngine, "ROUTE_PREWARM_S", 0.05)
    engine.query(48.8, 2.3, "08:00")
    engine.query(48.9, 2.4, "08:00", timed=True)  # its hover routes read the timed rider's search: none started,
    time.sleep(0.3)                               # and the click before's cancelled
    assert not hasattr(engine.bundles["current"], "searched")


def test_layer_cache_builds_once_under_concurrent_requests():
    import threading
    import time

    cache, calls = live.LayerCache(), []

    def build():
        calls.append(1)
        time.sleep(0.05)
        return b"layer"

    threads = [threading.Thread(target=cache.get, args=("k", build)) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(calls) == 1 and cache.get("k", build) == b"layer"


def test_layer_cache_does_not_keep_none():
    cache = live.LayerCache()
    assert cache.get("missing", lambda: None) is None
    assert cache.get("missing", lambda: "now") == "now"


def test_api_errors_carry_their_status(engine):
    srv = live.Live(engine, b"", b"")
    with pytest.raises(live.ApiError) as e:
        live.ROUTES["/api/tt"](srv, {"lon": ["2.3"]})
    assert e.value.status == 400
    with pytest.raises(live.ApiError) as e:
        live.ROUTES["/api/tt"](srv, {"lat": ["48.8"], "lon": ["2.3"], "scenario": ["nowhere"]})
    assert e.value.status == 404
    with pytest.raises(live.ApiError) as e:
        live.ROUTES["/api/onehour"](srv, {"minutes": ["50"]})
    assert e.value.status == 400
    body, ctype, gz, meta = live.ROUTES["/api/tt"](srv, {"lat": ["48.8"], "lon": ["2.3"]})
    assert body == bytes([5, 255, 120, 0]) and ctype == live.BINARY and not gz and "X-Meta" in meta


def test_route_mode_rule():
    from idf_transit.bundle import route_mode

    assert route_mode(1, "RATP", "14") == "metro" and route_mode(0, "ADP", "ORLYVAL") == "metro"
    assert route_mode(2, "RER", "B") == "rer" and route_mode(2, "Transilien", "H") == "transilien"
    assert route_mode(2, "TER", "P") == "transilien"  # unlike layers._classify, TER is kept (as Transilien)
    assert [route_mode(t, "", "") for t in (0, 5, 6, 7, 3, 4)] == ["tram"] * 4 + ["bus", "other"]


def test_timed_comparison_keeps_as_many_trips_as_the_compared_network(engine):
    """A timed map against current (answer.rs keep_timed): cell 0 has 20 trips on gpe2031, 2 on current, so its
    median over 2 trips is the rank pi(20) - pi(2) = 9, beyond the last row (7): the last row; the hover routes get
    current's counts."""
    body, meta = engine.query(48.8, 2.3, "08:00", "gpe2031", timed=True)
    assert meta["timed"] and meta["ref"] == "current"
    assert body[:4] == bytes([23, 255, 120, 0]) and body[4:8] == bytes([5, 255, 120, 0])
    (key, counts), = engine._counts.items()
    assert key[:2] == ("gpe2031", "current") and counts.tolist() == [2, 0, 1, 1]
