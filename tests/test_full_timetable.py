"""The full timetable: works undone with another day's trains, missing lines generated from their table rows, other days
untouched."""

import datetime as dt
import zipfile

import pandas as pd
import pytest

from idf_transit import fallback_lines as fl
from idf_transit import full_timetable as ft

HEAD = "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"


@pytest.fixture(autouse=True)
def day(monkeypatch):
    """The feeds below are for Tuesday 2027-01-05 (the map's day is the download day, network.map_day)."""
    for k, v in ft.days(dt.date(2027, 1, 5)).items():
        monkeypatch.setattr(ft, k, v)


def _feed(path, calendar, trips, routes):
    """``trips``: (id, route, service, hour it starts in, stops served)."""
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("calendar.txt", "service_id," + ",".join(ft.WEEK) + ",start_date,end_date\n" + "".join(
            f"{s},{','.join('1' if i in d else '0' for i in range(7))},{a},{b}\n" for s, d, a, b in calendar))
        z.writestr("calendar_dates.txt", "service_id,date,exception_type\n")
        z.writestr("routes.txt", "route_id,route_short_name,route_long_name,route_type\n" + "".join(",".join(r) + "\n" for r in routes))
        z.writestr("stops.txt", "stop_id\n" + "".join(f"s{i}\n" for i in range(9)))
        z.writestr("trips.txt", "route_id,service_id,trip_id,block_id,shape_id\n" + "".join(f"{r},{s},{t},,\n" for t, r, s, _, _ in trips))
        z.writestr("stop_times.txt", HEAD + "".join(
            f"{t},{h:02d}:{i:02d}:00,{h:02d}:{i:02d}:00,s{i},{i}\n" for t, _, _, h, n in trips for i in range(n)))
    return path


def _row(route, first, last, **kw):
    """A row of corrections/fallback_lines.csv: four stops a minute apart, the headways given (min) or none."""
    r = {"route_id": route, "line": route, "operator": "x", "route_type": "0", "direction_id": "0", "pattern": "1",
         "headsign": "h", "shape_id": "", "first": first, "last": last, **{f"{k}_min": "" for k in fl.TIERS},
         **{f"trips_{k}": "0" for k in fl.TIERS}, "stops": "s0 s1 s2 s3", "arrivals": "0 60 120 180",
         "departures": "0 60 150 180", "pickup": "0 0 0 1", "drop_off": "1 0 0 0", "source_feed": "test",
         "source_day": "2026-12-18", "source_kind": "ordinary", "trips_counted": "1"}
    r.update({f"{k}_min": str(v) for k, v in kw.items()})
    return r


@pytest.fixture
def built(tmp_path):
    routes = [("B", "B", "B", "2"), ("X", "B", "Remplacement RER B", "3"), ("T", "T12", "T12", "0"), ("G", "G", "G", "2")]
    jan = ("20270104", "20270117")
    new = _feed(tmp_path / "new.zip", [("wk", range(5), *jan), ("sat", [5], *jan), ("sun", [6], *jan)], [
        ("b20", "B", "wk", 20, 5), ("b22", "B", "wk", 22, 2), ("g23", "G", "wk", 23, 1), ("x22", "X", "wk", 22, 3), ("x8", "X", "wk", 8, 3),
        ("s20", "B", "sat", 20, 3), ("s22", "B", "sat", 22, 5), ("g22", "G", "sat", 22, 5), ("s0", "B", "sun", 0, 4), ("b0", "B", "wk", 0, 1),
        ("t22", "T", "sat", 22, 5), ("t0", "T", "sun", 0, 4)], routes)  # T12 runs on weekends only
    # T12 is missing and has a row, B has trips on the day and a row (kept as it is), G is not in the table
    table = tmp_path / "fallback.csv"
    pd.DataFrame([_row("T", "08:00:00", "08:00:00"), _row("B", "08:00:00", "09:00:00", am_peak=30)]).to_csv(table, index=False)
    works = tmp_path / "works.csv"
    works.write_text("route_id,line,mode,begin,end\nB,B,RapidTransit,20270105T224500,20270106T030000\n")
    lines = ft.build(tmp_path / "full.zip", new, works, table)
    with zipfile.ZipFile(tmp_path / "full.zip") as z:
        t = {n: ft._table(z, f"{n}.txt") for n in ("trips", "calendar", "calendar_dates")}
    return lines, t


def _on(t, day):
    return set(t["trips"].trip_id[t["trips"].service_id.isin(ft.services(t["calendar"], t["calendar_dates"], day))])


def test_the_day_gets_saturdays_evening_and_the_missing_line(built):
    _, t = built
    p = ft.SERVICE + ":"
    # 20:00 kept (Saturday is thinner there), 22:00 replaced, its shuttle gone but not the morning's, line G without works kept
    assert _on(t, ft.DAY) == {"b0", "b20", "g23", "x8", p + "s22", GEN}


def test_the_night_after_gets_saturdays_night_and_the_missing_line(built):
    _, t = built  # filed under the next day, whose own evening doesn't change
    assert _on(t, ft.NIGHT) == {"b20", "b22", "g23", "x22", "x8", ft.SERVICE + ":s0", GEN}


GEN = f"{ft.SERVICE}-both:T:0:1:0"  # the missing line's one generated trip


def test_generated_trips_only_for_the_missing_line(built):
    lines, t = built
    assert set(t["trips"].trip_id[t["trips"].service_id == f"{ft.SERVICE}-both"]) == {GEN}
    assert lines[lines.rule == "missing"][["route_id", "trips_after"]].values.tolist() == [["T", 1]]


def test_a_generated_line_takes_no_saturday_evening(built):
    """The T12 of January 2027: no trip on the day, so its whole timetable is generated. Its evening, empty in IDFM's
    file, isn't a cut one: Saturday's trams would come on top of the generated ones."""
    lines, t = built
    assert lines[lines.route_id == "T"].rule.tolist() == ["missing"]
    assert {ft.SERVICE + ":t22", ft.SERVICE + ":t0"}.isdisjoint(t["trips"].trip_id)


def test_generated_stop_times_follow_the_row(tmp_path, built):
    with zipfile.ZipFile(tmp_path / "full.zip") as z:
        st = ft._table(z, "stop_times.txt")
    g = st[st.trip_id == GEN]
    assert g.arrival_time.tolist() == ["08:00:00", "08:01:00", "08:02:00", "08:03:00"]
    assert g.departure_time.tolist() == ["08:00:00", "08:01:00", "08:02:30", "08:03:00"]
    assert g.stop_id.tolist() == ["s0", "s1", "s2", "s3"]
    assert (st[st.trip_id != GEN].trip_id.str.startswith(ft.SERVICE + ":")).sum() == 9  # Saturday's trains (s22: 5, s0: 4)


def test_a_missing_line_without_a_row_is_named(tmp_path, caplog):
    routes = [("T", "T12", "T12", "0"), ("G", "G", "G", "2")]
    jan = ("20270104", "20270117")
    new = _feed(tmp_path / "new.zip", [("wk", range(5), *jan)], [("g8", "G", "wk", 8, 2)], routes)
    table = tmp_path / "fallback.csv"
    pd.DataFrame([_row("G", "08:00:00", "08:00:00")]).to_csv(table, index=False)
    works = tmp_path / "works.csv"
    works.write_text("route_id,line,mode,begin,end\n")
    with caplog.at_level("WARNING"):
        ft.build(tmp_path / "full.zip", new, works, table)
    assert "T12 (T)" in caplog.text


def test_other_days_do_not_change(built):
    _, t = built
    assert _on(t, dt.date(2027, 1, 7)) == {"b0", "b20", "b22", "g23", "x22", "x8"}
    assert _on(t, dt.date(2027, 1, 10)) == {"s0", "t0"}
    assert _on(t, ft.SATURDAY) == {"s20", "s22", "g22", "t22"}


def test_takeover_only_where_saturday_is_never_thinner():
    s = lambda **k: pd.Series({int(a[1:]): b for a, b in k.items()})
    assert ft.takeover(s(h20=9, h21=5, h22=2), s(h20=5, h21=5, h22=5)) == 21
    assert ft.takeover(s(h22=5, h23=5), s(h22=5, h23=4)) is None
    assert ft.takeover(s(h22=5), s(h22=5)) is None


def test_cut_evenings_found_from_the_timetable():
    """An evening hour under CUT of the line's fullest Saturday's is cut, whatever the works list says, the fullest
    Saturday is the one taken, and hours after midnight don't decide it (NOTES.md, 2026-12-22)."""
    import datetime as dt

    import pandas as pd

    def trips(rows):
        return pd.DataFrame(rows, columns=["route_id", "h", "n"])

    s1, s2 = dt.date(2026, 12, 19), dt.date(2026, 12, 26)
    day = trips([("C", 22, 143), ("C", 23, 0), ("A", 22, 388), ("A", 23, 388), ("M", 22, 100), ("M", 23, 100)])
    sats = {s1: trips([("C", 22, 362), ("C", 23, 269), ("A", 22, 364), ("A", 23, 353), ("M", 22, 100), ("M", 23, 100),
                       ("M", 25, 80)]),
            s2: trips([("C", 22, 258), ("C", 23, 189), ("A", 22, 400), ("A", 23, 394), ("M", 22, 90), ("M", 23, 90)])}
    got = ft.cut_evenings(day, sats, {"A", "C", "M", "Z"})
    assert got["C"] == (s1, True)       # 0 at 23:00 against 269: cut, from the fuller Saturday
    assert got["A"] == (s2, False)      # 388 against 394-400: an ordinary weekday evening
    assert got["M"] == (s1, False)      # the metro's later Saturday night (25h) doesn't count
    assert "Z" not in got               # no Saturday evening at all


def test_a_copy_of_the_feed_has_the_same_full_timetable(tmp_path, monkeypatch):
    """The name, and so the networks', follows the file's contents, not its date."""
    import os

    from idf_transit import network

    f = tmp_path / "IDFM-gtfs.zip"
    monkeypatch.setattr(network, "_DIGESTS", tmp_path / "digests.json")
    monkeypatch.setattr(ft, "FEED", f)
    names = []
    for body, s in ((b"feed", 1798295083), (b"feed", 1798295084), (b"another", 1798295084)):
        f.write_bytes(body)
        os.utime(f, (s, s))
        names.append(ft.path().name)
    assert names[0] == names[1] != names[2]
