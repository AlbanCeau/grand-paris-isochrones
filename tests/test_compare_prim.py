"""``idf-transit compare-prim`` on a small network and answers written by hand: no request, no key, .env never read."""

from __future__ import annotations

import datetime as dt
import types

import numpy as np
import pandas as pd
import pytest
import requests

from idf_transit import census, cli, compare_prim, isochrones, prim, settings

DAY = dt.date(2027, 1, 5)
EIGHT = dt.datetime(2027, 1, 5, 8, 0)
N = 30


class Network:
    """Vehicles at 8:10, 8:25, 8:40... towards every cell: cell c is reached 20 + c min after one leaves. The last cell never is."""

    day, s = DAY, {"window_min": 60}

    def travel_times(self, lat, lon, departure, timed=False):
        m = (departure - EIGHT).seconds // 60
        ride = np.arange(N, dtype=float) + 20
        ride[-1] = np.nan
        if self.s["window_min"] == 1:
            return (10 - m) % 15 + ride
        return ride + (0 if timed else 7)


def answer(when: dt.datetime, minutes: int, trip: int) -> dict:
    end = when + dt.timedelta(minutes=minutes)
    text = lambda t: f"{t:%Y%m%dT%H%M%S}"  # noqa: E731
    ride = {"type": "public_transport", "display_informations": {"code": "14", "commercial_mode": "Metro"}}
    walk = {"arrival_date_time": text(when + dt.timedelta(minutes=5)), "departure_date_time": text(when), "duration": 3000, "sections": []}
    late = {"arrival_date_time": text(end + dt.timedelta(minutes=9)), "departure_date_time": text(when), "duration": 60, "sections": [ride]}
    return {"journeys": [walk, late, {"arrival_date_time": text(end), "departure_date_time": text(end - dt.timedelta(minutes=trip)),
                                      "duration": trip * 60, "sections": [ride]}]}


@pytest.fixture
def asked(tmp_path, monkeypatch):
    """The command's surroundings. Gives the requests PRIM received, and ``reply`` to change what it answers."""
    pts = pd.DataFrame({"geometry": [types.SimpleNamespace(x=2 + c / 100, y=48.0) for c in range(N)]})
    points = types.SimpleNamespace(geometry=types.SimpleNamespace(y=pd.Series([g.y for g in pts.geometry]), x=pd.Series([g.x for g in pts.geometry])))
    monkeypatch.setattr(census, "load_grid", lambda: pd.DataFrame({"pop": np.ones(N), "jobs": np.ones(N)}))
    monkeypatch.setattr(isochrones, "grid_destinations", lambda: points)
    monkeypatch.setattr(compare_prim.bundle, "exists", lambda n: True)
    monkeypatch.setattr(compare_prim.bundle, "load", lambda n: Network())
    monkeypatch.setattr(compare_prim, "OUTPUTS", tmp_path / "outputs")
    monkeypatch.setattr(prim, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(prim, "MIN_INTERVAL_S", 0)
    monkeypatch.setattr(prim, "api_key", lambda: "k")
    got = types.SimpleNamespace(when=[], status=200, reply=lambda when: answer(when, 40, 30))

    def get(url, params, headers, timeout):
        got.when.append(when := dt.datetime.strptime(params["datetime"], "%Y%m%dT%H%M%S"))
        r = requests.Response()
        r.status_code = got.status
        r._content = pd.io.json.ujson_dumps(got.reply(when)).encode()
        return r

    monkeypatch.setattr(prim.requests, "get", get)
    return got


def test_the_models_times_as_over_the_whole_hour():
    b = Network()
    t = compare_prim.per_minute(b, 48, 2, EIGHT, 60)
    for m in (0, 9, 10, 11, 24, 25):
        assert compare_prim.model_times(b, 48, 2, 5, EIGHT + dt.timedelta(minutes=m)) == (t[m, 5], compare_prim.trip_duration(t[:, 5], m))
    assert compare_prim.model_times(b, 48, 2, 5, EIGHT) == (35, 25)  # leaves at 8:10 at the latest
    assert all(np.isnan(compare_prim.model_times(b, 48, 2, N - 1, EIGHT)))
    assert b.s == {"window_min": 60}


def test_a_narrower_window_has_its_own_query():
    """2026-12-29: on the CPU, the query made for the hour answered for one minute too."""
    b = compare_prim.bundle.Bundle.__new__(compare_prim.bundle.Bundle)
    b.s, b.grid, b.query_with = {"window_min": 60, "max_walk_min": 30}, object(), lambda walk: (b.s["window_min"], walk)
    b.query = b.query_with(30)
    hour, b.s = b.s, dict(b.s, window_min=1)
    assert b.query == (1, 30) and b.query is b.query
    b.s = hour
    assert b.query == (60, 30)
    b.query = "set by hand"
    assert b.query == "set by hand"


@pytest.mark.needs("bundle")
def test_one_departure_minute_on_the_cpu(monkeypatch):
    """A click over one minute is that minute of the hour's search: the times to the stops, then the walk from them."""
    b = compare_prim.bundle.load("current")
    monkeypatch.setattr(b, "_gpu", False)
    at, eight = (48.8483, 2.3958), dt.datetime.combine(b.day, compare_prim.HOUR)
    hour, direct = b.route_search(*at, eight), b._access(*at)[2]  # the latest departure first
    limit = b.s["max_walk_min"] * 60  # the table has longer walks, which the engine leaves out
    cells = np.random.default_rng(7).choice(len(direct), 1000, replace=False)
    for m in (0, 23, 59):
        got = compare_prim.per_minute(b, *at, eight + dt.timedelta(minutes=m), 1)[0, cells]
        secs = np.array([min([int(direct[c]), *(hour[59 - m][s].astype(np.int64) + w)[w <= limit]]) for c in cells for s, w in [b._egress(int(c))]])
        want = np.where(secs < b.s["max_trip_min"] * 60, secs // 60, np.nan)
        assert np.isfinite(want).sum() > 200
        np.testing.assert_array_equal(got, want)


def test_prims_earliest_arrival():
    """The later one and the 50 minutes' walk are left out."""
    assert compare_prim.prim_times(answer(EIGHT, 40, 30), EIGHT) == (40, 30, dt.datetime(2027, 1, 5, 8, 40), "14")
    a = compare_prim.prim_times({"error": {"id": "no_solution"}}, EIGHT)
    assert np.isnan(a[0]) and np.isnan(a[1]) and a[2:] == (None, "no_solution")


def test_the_comparison_then_again_without_a_request(asked, capsys):
    q = compare_prim.run(trips=8)
    assert len(q) == len(asked.when) == 8 and all(EIGHT <= t < EIGHT + dt.timedelta(hours=1) for t in asked.when)
    assert (q.prim == 40).all() and (q.prim_trip == 30).all() and (q.model >= q.model_trip).all()
    said = capsys.readouterr().out
    assert "8 requests to PRIM, 0 already answered" in said and "leaving at that minute" in said and "The largest gaps" in said
    again = compare_prim.run(trips=8)
    assert len(asked.when) == 8 and again.equals(q) and "0 requests to PRIM, 8 already answered" in capsys.readouterr().out


def test_asks_no_more_than_allowed(asked, monkeypatch, capsys):
    assert compare_prim.run(trips=8, dry_run=True) is None
    with pytest.raises(SystemExit, match="More than 5 requests"):
        compare_prim.run(trips=8, most=5)
    monkeypatch.setattr(prim, "api_key", lambda: None)
    with pytest.raises(SystemExit, match="a free key"):
        compare_prim.run(trips=8)
    assert asked.when == []


@pytest.mark.parametrize("status, said", [(401, "refuses the key"), (429, "quota is used up")])
def test_stops_at_the_first_refusal(asked, status, said):
    asked.status = status
    with pytest.raises(SystemExit, match=said):
        compare_prim.run(trips=8)
    assert len(asked.when) == 1


def test_a_request_that_fails_leaves_the_others(asked, capsys):
    asked.status = 500
    assert len(compare_prim.run(trips=4)) == 0 and len(asked.when) == 4
    assert capsys.readouterr().out.count("no answer from PRIM (500)") == 4
    asked.status = 200
    assert len(compare_prim.run(trips=4)) == 4 and len(asked.when) == 8


def test_a_day_prim_no_longer_has(asked):
    asked.status, asked.reply = 404, lambda when: {"error": {"id": "date_out_of_bounds"}}
    for n in (1, 2):  # asked again the next time: another day, PRIM may have it
        with pytest.raises(SystemExit, match="no timetable for 2027-01-05"):
            compare_prim.run(trips=4)
        assert len(asked.when) == n


def test_the_command(asked, monkeypatch):
    monkeypatch.setattr(compare_prim.bundle, "exists", lambda n: False)
    with pytest.raises(SystemExit, match="isn't built yet"):
        cli.main(["compare-prim", "--trips", "3"])
    before = settings.current()
    try:
        with pytest.raises(SystemExit, match="only knows today's network"):
            cli.main(["--scenario", "gpe2031", "compare-prim"])
    finally:
        settings.activate(before.scenario)
