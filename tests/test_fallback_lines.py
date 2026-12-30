"""Missing lines generated like the Grand Paris Express: the table measured from a line's own trips (its source day,
tiers, run times), and the trips generated from it."""

import datetime as dt
import zipfile

import pandas as pd
import pytest

from idf_transit import fallback_lines as fl
from idf_transit import full_timetable as ft

DAY = dt.date(2027, 1, 5)


@pytest.fixture(scope="module", autouse=True)
def day():
    """The feed below is for Tuesday 2027-01-05 (the map's day is the download day, network.map_day)."""
    with pytest.MonkeyPatch.context() as m:
        for k, v in ft.days(DAY).items():
            m.setattr(ft, k, v)
        yield


def _hms(s):
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def _feed(path, services, trips):
    """``services``: (id, days). ``trips``: (id, route, service, direction, first departure (s), stops, run times (s))."""
    routes = sorted({t[1] for t in trips})
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("calendar.txt", "service_id," + ",".join(ft.WEEK) + ",start_date,end_date\n")
        z.writestr("calendar_dates.txt", "service_id,date,exception_type\n" + "".join(
            f"{s},{d:%Y%m%d},1\n" for s, days in services for d in days))
        z.writestr("agency.txt", "agency_id,agency_name\na,Op\n")
        z.writestr("routes.txt", "route_id,agency_id,route_short_name,route_long_name,route_type\n" + "".join(
            f"{r},a,{r},{r},3\n" for r in routes))
        z.writestr("trips.txt", "route_id,service_id,trip_id,trip_headsign,direction_id,shape_id\n" + "".join(
            f"{r},{s},{t},to {d},{d},sh{r}\n" for t, r, s, d, *_ in trips))
        z.writestr("stop_times.txt", "trip_id,arrival_time,departure_time,stop_id,stop_sequence,pickup_type,drop_off_type\n" + "".join(
            f"{t},{_hms(f + o)},{_hms(f + o)},{s},{i},0,0\n"
            for t, _, _, _, f, stops, runs in trips for i, (s, o) in enumerate(zip(stops, [0, *pd.Series(runs).cumsum()]))))
    return path


def _weekdays(a, b):
    return [a + dt.timedelta(i) for i in range((b - a).days + 1) if (a + dt.timedelta(i)).weekday() < 5]


TERM = dt.date(2026, 12, 18)  # Friday, the last school day
HOLIDAYS = _weekdays(dt.date(2026, 12, 21), dt.date(2026, 12, 24))
JANUARY = _weekdays(dt.date(2027, 1, 4), dt.date(2027, 1, 18))


@pytest.fixture(scope="module")
def feed(tmp_path_factory):
    """20 lines every weekday, 5 school lines (not in the holidays), line M missing in January (on the term day every
    10 min from 6:00 to 22:00 one way, at the peaks only the other; in the holidays every 30 min), line H missing and
    only in the holidays, line N missing and only on a day the feed hardly covers."""
    p = tmp_path_factory.mktemp("fb") / "feed.zip"
    services = [("all", [TERM, *HOLIDAYS, *JANUARY]), ("school", [TERM, *JANUARY]), ("term", [TERM]),
                ("hol", HOLIDAYS), ("stub", [dt.date(2026, 12, 17)])]
    trips = [(f"r{i}", f"R{i}", "all", "0", 8 * 3600, ["a", "b"], [300]) for i in range(20)]
    trips += [(f"s{i}", f"S{i}", "school", "0", 8 * 3600, ["a", "b"], [300]) for i in range(5)]
    trips += [(f"m{k}", "M", "term", "0", 6 * 3600 + 600 * k, ["m1", "m2", "m3"], [120, 180 + k % 2 * 60]) for k in range(97)]
    trips += [(f"p{k}", "M", "term", "1", t, ["m3", "m1"], [400]) for k, t in enumerate(
        [7 * 3600, 8 * 3600, 9 * 3600, 17 * 3600, 18 * 3600])]
    trips += [(f"mh{k}", "M", "hol", "0", 6 * 3600 + 1800 * k, ["m1", "m2", "m3"], [100, 100]) for k in range(10)]
    trips += [("h1", "H", "hol", "0", 9 * 3600, ["h1", "h2"], [60]), ("n1", "N", "stub", "0", 9 * 3600, ["n1", "n2"], [60])]
    return _feed(p, services, trips)


@pytest.fixture(scope="module")
def measured(feed):
    return fl.measure(feed, DAY)


def test_ordinary_holiday_and_other_days(measured):
    kind = measured["days"].set_index("day").kind
    assert kind[TERM] == "ordinary" and set(kind[HOLIDAYS]) == {"holiday"} and kind[dt.date(2026, 12, 17)] == "other"


def test_source_day_term_first_then_holidays_else_no_row(measured):
    lines = measured["lines"].set_index("route_id")
    assert set(lines.index) == {"M", "H", "N"}
    assert (lines.source_day["M"], lines.source_kind["M"]) == (TERM, "ordinary")
    assert (lines.source_day["H"], lines.source_kind["H"]) == (HOLIDAYS[-1], "holiday")
    assert lines.source_day["N"] is None and lines.no_row["N"]
    assert set(measured["table"].route_id) == {"M", "H"}


def test_tiers_run_times_and_schedule(measured):
    t = measured["table"].set_index(["route_id", "direction_id"])
    m = t.loc[("M", "0")]
    assert (m["first"], m["last"], m.trips_counted) == ("06:00:00", "22:00:00", 97)
    assert all(m[f"{k}_min"] == 10 for k in fl.TIERS)  # every 10 min all day
    assert m.stops == "m1 m2 m3" and m.arrivals == "0 120 300"  # the median of 49 runs of 180 s and 48 of 240
    p = t.loc[("M", "1")]
    assert pd.isna(p.midday_min) and pd.isna(p.early_min) and p.trips_counted == 5


def test_generated_like_the_source(tmp_path, measured):
    path = tmp_path / "t.csv"
    measured["table"].to_csv(path, index=False)
    trips, times = fl.generate(fl.read(path), "x")
    m = times[times.trip_id.str.startswith("x:M:0:")]
    first = m.groupby("trip_id", sort=False).departure_time.first()
    assert list(first) == [_hms(6 * 3600 + 600 * k) for k in range(97)]  # the source's departures exactly
    run = fl.seconds(m.arrival_time[m.stop_id == "m3"]) - fl.seconds(first)
    assert m.groupby("trip_id").size().eq(3).all() and set(run) == {300}  # the table's run time on every trip
    peak = times[times.trip_id.str.startswith("x:M:1:")].groupby("trip_id", sort=False).departure_time.first()
    assert all(fl.tier(int(fl.seconds(pd.Series([d]))[0])) in ("am_peak", "pm_peak") for d in peak)  # none at midday
    assert len(peak) == 5 and peak.iloc[0] == "07:00:00" and peak.iloc[-1] == "18:00:00"


def test_deterministic(feed, measured):
    pd.testing.assert_frame_equal(fl.measure(feed, DAY)["table"], measured["table"])


def test_schedule_steps_by_tier_and_ends_on_the_last():
    hw = {"early": 1200, "am_peak": 600, "midday": None, "pm_peak": 900, "evening": None}
    d = [_hms(x)[:5] for x in fl.schedule(6 * 3600, 17 * 3600, hw)]
    # every 20 min to 7:00, every 10 to 10:00, nothing at midday (unserved: on to 16:00), every 15 to the last
    assert d == ["06:00", "06:20", "06:40", *(f"{h:02d}:{m}0" for h in (7, 8, 9) for m in range(6)),
                 "16:00", "16:15", "16:30", "16:45", "17:00"]
