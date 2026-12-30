"""The network as it really runs (as_run.py, ticket #65)."""

import datetime as dt
from types import SimpleNamespace

import numpy as np
import pytest

from idf_transit import as_run


def line(gap, hours=(5.5, 11.5)):  # three whole blocks
    dep = np.arange(int(hours[0] * 3600), int(hours[1] * 3600), gap)
    d = np.stack([dep, dep + 600], 1)
    return {"n_trips": np.array([len(dep)]), "pattern_offsets": np.array([0, 2]), "time_offsets": np.array([0]),
            "departures": d.ravel().astype(np.int32), "arrivals": d.ravel().astype(np.int32), "no_overtaking": np.array([True])}


def test_a_line_untouched_keeps_its_times():
    a = line(120)
    b = as_run.stretch(a, np.ones(1), np.ones(1))
    assert all(np.array_equal(a[k], b[k]) for k in a)


def test_gaps_and_rides_grow_and_no_trip_leaves_its_two_hours():
    a = line(120)
    b = as_run.stretch(a, np.array([1.5]), np.array([1.1]))
    d = b["departures"].reshape(-1, 2)
    was = a["departures"].reshape(-1, 2)[:, 0]
    runs = d[:, 0] > 0
    assert abs(d[runs, 1] - d[runs, 0] - 660).max() <= 1
    assert abs(d[runs, 0] - was[runs]).max() < as_run.BLOCK / 2  # an evening train is not pushed to the night
    x = np.unique(d[runs, 0])  # the trips pushed out are copies of their neighbours
    h = np.diff(x[(x > 7.6 * 3600) & (x < 9.4 * 3600)])
    assert set(h) == {180}
    assert len(x) == pytest.approx(len(d) / 1.5, rel=0.05)
    assert b["no_overtaking"][0] and (np.diff(d, axis=0) >= 0).all()  # still in order


def test_the_metro_keeps_its_measured_gaps_the_others_are_raised():
    g, r = as_run.raised(np.array(["metro", "rer", "bus"]), np.array([1.2, 1.2, 0.9]), np.array([0.95, 1.02, 1.0]))
    assert g == pytest.approx([1.2, 1.4, 1.0]) and r == pytest.approx([0.95, 1.04, 1.0])


def test_the_new_lines_take_the_driverless_lines_mean():
    t = as_run.table()
    assert not [k for k in t if k[0] == "metro" and k[1] in ("15", "16", "17", "18")]
    b = SimpleNamespace(pattern_modes=lambda: ["metro"] * 3, _lines=lambda: {
        "pattern_route": np.arange(3), "route_name": np.array(["15", "14", "13"]),
        "route_agency": np.array(["Grand Paris Express (scenario)", "RATP", "RATP"])})
    gaps, ride = as_run.factors(b)
    known = [t.get(("metro", n, "RATP"), (1.0, 1.0)) for n in ("1", "4", "14")]
    assert (gaps[0], ride[0]) == pytest.approx(tuple(np.mean(known, axis=0)))
    assert gaps[2] == t["metro", "13", "RATP"][0]
    assert ("metro", "13", "RATP") in t and as_run.captured() == [dt.date(2026, 12, 22)]


@pytest.mark.needs("grid", "bundle")
def test_the_network_itself_does_not_change():
    from idf_transit import bundle

    b = bundle.load("current")
    dep = dt.datetime.combine(b.day, dt.time(8))
    at = (48.8412, 2.3003)
    before = b.travel_times(*at, dep)
    r = as_run.bundle(b)
    real = r.travel_times(*at, dep)
    assert np.array_equal(b.travel_times(*at, dep), before, equal_nan=True)
    both = ~np.isnan(before) & ~np.isnan(real)
    assert 0.3 < (real - before)[both].mean() < 5
    no_bus = r.travel_times(*at, dep, ("bus",))  # modes taken out: still the corrected times
    ok = ~np.isnan(no_bus) & ~np.isnan(real)
    assert (no_bus[ok] >= real[ok]).all()
    cell = int(np.flatnonzero(both & (before > 30) & (before < 40))[0])
    assert r.route_answer(*at, dep, cell) != b.route_answer(*at, dep, cell) or real[cell] == before[cell]


def test_the_delays_page_shows_both_riders_and_keeps_the_gains():
    import json

    from idf_transit import delays_page

    d = json.loads(delays_page.latest().read_text(encoding="utf-8"))["tables"]
    assert {r["rider"] for r in d["riders"]} == {r["rider"] for r in d["line_delays"]} == {"random", "timed"}
    text = delays_page.page().split("<main>")[1]  # what is read: no missing value, no semicolon
    assert "nan" not in text.lower() and ";" not in text
    assert delays_page.duration(-0.5) == "−30 s" and delays_page.duration(0) == "0 s" and delays_page.duration(2.5) == "2 min 30"


@pytest.mark.needs("grid", "bundle")
def test_the_maps_with_delays_are_kept_apart_from_the_studies():
    from idf_transit import allpairs, scenarios

    plain, late = (allpairs.settings(delays=x) for x in (False, True))
    assert "delays" not in plain and late == plain | {"delays": as_run.version()}
    assert allpairs.path_for(plain) != allpairs.path_for(late)
    assert scenarios.onehour_dir("gpe2031", 45, delays=True) != scenarios.onehour_dir("gpe2031", 45, delays=False)
