"""Lines missing on the map's day, generated like the Grand Paris Express (NOTES.md, 2026-12-22, the user's rule).

IDFM's feed can lack a line's trips on the map's day (timetables not delivered yet: T12, T13 and 77 bus lines in the
feed of 2026-12-21). Such a line gets generated trips, laid out as scenarios.py lays out the GPE lines: departures from
a first to a last one, each a headway after the one before, the headway set by the time of day, and the same run times
on every trip. Its values come from the line's own trips in the same feed, on its last ordinary weekday before the
map's day, and are written into ``corrections/fallback_lines.csv`` (scripts/fallback_lines.py), a row per pattern (a
line's direction and stops), with their source. Nothing is typed by hand.

- **Source day:** a Monday to Friday before the map's day. Ordinary where at least ``LINES_SHARE`` of the map's day's
  lines run and ``TRIPS_SHARE`` of its trips, a school holiday where both are only above ``COVERED_SHARE`` (school
  buses stop: 1,417 lines on 21 December 2026 against 1,930 on 5 January 2027), left out below (Christmas Day: 818
  lines, and 17 December 2026 in the feed of 2026-12-21, which it only partly covers: 35 lines). A line takes the last ordinary weekday it runs on, else its last
  holiday weekday (the user, 2026-12-22: holidays don't matter that much), marked ``holiday`` in ``source_kind``. In
  both cases a day with at least ``FULL_SHARE`` of the line's most trips on a day of that kind (T12's calendar ends on
  30 December in the feed of 2026-12-22: on the 31st it has one trip, the night of the 30th, and takes the 30th). A line
  with no trip on any of them gets no row: it stays missing, with a warning.
- **Night:** a trip that starts before ``DAY_START`` (4:00) is the end of the evening before: it is laid out after the
  evening's trips, at 24:00 and after, as the trips of the night after the map's day.
- **Tiers:** the GPE's peaks (scenarios._headway: 7:00 to 10:00 and 16:00 to 20:00), each with its own headway, and
  the hours around them in three: ``early`` before 7:00, ``midday`` 10:00 to 16:00, ``evening`` from 20:00. The GPE
  has one headway for both peaks, one off peak (6:30 to 7:00, 10:00 to 16:00, 20:00 to 21:00) and one for the evening
  and early morning: a real line's stretches differ more (school and peak-only patterns run in one peak and not the
  other, or only in the morning), and a tier spread over separate stretches let a pattern that runs in one of them
  step over the others (measured: a peak-only Grand Melun line, 3634, came out with 7 trips for 16). A tier's headway is the time it covers from the
  pattern's first departure to a mean gap after its last, divided by the departures in it, rounded to the minute
  (a line at an even headway all day gets that headway). Departures step from the first one, at the headway of the
  hour they are in, and end on the last one. A tier without any
  departure has no headway, and no trip is generated in it.
- **Run times:** per stop, the median time from the first stop, over the pattern's trips that day (arrival and
  departure), never decreasing. Pickup and drop-off: the most common at each stop.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

from .config import ROOT
from .scenarios import _hms, departures

TABLE = ROOT / "corrections" / "fallback_lines.csv"
LINES_SHARE = 0.95
TRIPS_SHARE = 0.90
COVERED_SHARE = 0.60
FULL_SHARE = 0.5  # a line's source day has at least this share of its most trips on a day of the same kind
H = 3600
DAY_START = 4 * H  # a trip that starts before is the evening before's, after midnight: laid out at 24:00 and after
TIERS = {  # tier -> its hours, (from, to) in seconds of the service day
    "early": [(0, 7 * H)],
    "am_peak": [(7 * H, 10 * H)],
    "midday": [(10 * H, 16 * H)],
    "pm_peak": [(16 * H, 20 * H)],
    "evening": [(20 * H, 48 * H)],
}
_BOUNDS = sorted((a, b, k) for k, v in TIERS.items() for a, b in v)


def tier(t: int) -> str:
    """The tier of a time of the service day (seconds)."""
    for a, b, k in _BOUNDS:
        if a <= t < b:
            return k
    return "late"


def seconds(s: pd.Series) -> np.ndarray:
    """GTFS times (HH:MM:SS, beyond 24:00 too) to seconds."""
    p = s.str.split(":", expand=True).astype(int)
    return (p[0] * 3600 + p[1] * 60 + p[2]).to_numpy()


def headways(deps: list[int] | np.ndarray) -> dict[str, int | None]:
    """Each tier's headway (s, a whole minute, at least one): the time the tier covers between the first departure and
    a mean gap after the last, divided by its departures. None where the tier has none."""
    deps = np.sort(np.asarray(deps))
    first, last = int(deps[0]), int(deps[-1])
    last += (last - first) // max(1, len(deps) - 1)
    out = {}
    for k, spans in TIERS.items():
        n = sum(int(((deps >= a) & (deps < b)).sum()) for a, b in spans)
        span = sum(max(0, min(b, last) - max(a, first)) for a, b in spans)
        out[k] = max(60, int(round(span / n / 60)) * 60) if n else None
    return out


def schedule(first: int, last: int, hw: dict[str, int | None]) -> list[int]:
    """The departures of a pattern: scenarios.departures from ``first`` to ``last``, at the headway of each tier. A
    departure that would fall in a tier without service moves to the start of the next served hours. The last one is
    ``last``: the one stepped to if within half a headway of it, else one more."""
    def step(t: int) -> int:
        if hw[tier(t)] is None:  # a departure in an unserved tier: the first one, given alone
            return last - t + 1
        n = t + hw[tier(t)]
        for a, b, k in _BOUNDS:
            if hw[k] is None and a <= n < b:
                n = b
        return n - t

    out = departures(first, last, step)
    if out[-1] != last:
        if len(out) > 1 and last - out[-1] < (hw[tier(out[-1])] or 0) / 2:
            out[-1] = last
        else:
            out.append(last)
    return out


def source_id(feed: Path) -> str:
    """The feed a row comes from: its folder and file, and the start of its SHA-1."""
    h = hashlib.sha1()
    with open(feed, "rb") as f:
        while b := f.read(1 << 24):
            h.update(b)
    return f"{feed.parent.name}/{feed.name} sha1:{h.hexdigest()[:10]}"


def ordinary_weekdays(cal: pd.DataFrame, dates: pd.DataFrame, trips: pd.DataFrame, day: dt.date) -> pd.DataFrame:
    """Every Monday to Friday of the feed before ``day``: its trips and lines, and its kind: ``ordinary``, ``holiday``
    (fewer lines and trips, the school holidays) or ``other`` (a public holiday, or a day the feed only partly covers)."""
    from .full_timetable import services

    def count(d: dt.date) -> tuple[int, int]:
        t = trips[trips.service_id.isin(services(cal, dates, d))]
        return len(t), t.route_id.nunique()

    ref_trips, ref_lines = count(day)
    start = dt.datetime.strptime(min([*cal.start_date, *dates.date]), "%Y%m%d").date()
    rows = []
    for i in range((day - start).days):
        d = start + dt.timedelta(i)
        if d.weekday() < 5:
            n, r = count(d)
            if r >= LINES_SHARE * ref_lines and n >= TRIPS_SHARE * ref_trips:
                kind = "ordinary"
            elif r >= COVERED_SHARE * ref_lines and n >= COVERED_SHARE * ref_trips:
                kind = "holiday"
            else:
                kind = "other"
            rows.append({"day": d, "trips": n, "lines": r, "kind": kind})
    return pd.DataFrame(rows, columns=["day", "trips", "lines", "kind"])


def _mode(s: pd.Series) -> str:
    v = s.value_counts()
    return min(v.index[v == v.max()])


def measure(feed: Path, day: dt.date, routes: set[str] | None = None) -> dict[str, pd.DataFrame]:
    """The table for the lines missing on ``day`` in ``feed`` (or ``routes``): ``table`` (its rows), ``lines`` (a row per
    line, its source day or why it has none), ``days`` (the weekdays considered), ``trips`` (the source trips: first
    departure and last arrival, s)."""
    from . import full_timetable as ft

    with zipfile.ZipFile(feed) as z:
        cal, dates, trips, rt, ag = (ft._table(z, f"{n}.txt") for n in ("calendar", "calendar_dates", "trips", "routes", "agency"))
        if routes is None:
            routes = ft.missing_lines(cal, dates, trips, rt)
        days = ordinary_weekdays(cal, dates, trips, day)
        rt = rt.set_index("route_id")
        operator = rt.agency_id.map(ag.set_index("agency_id").agency_name)
        lines, take = [], {}
        for r in sorted(routes):
            ran = {d: trips[(trips.route_id == r) & trips.service_id.isin(ft.services(cal, dates, d))] for d in days.day}
            ran = {d: t for d, t in ran.items() if len(t)}
            kind = days.set_index("day").kind
            by_kind = {k: {d: len(t) for d, t in ran.items() if kind[d] == k} for k in ("ordinary", "holiday")}
            src, k = next(((max(d for d, n in v.items() if n >= FULL_SHARE * max(v.values())), k)
                           for k, v in by_kind.items() if v), (None, ""))
            why = "" if src else ("only public holidays or days the feed partly covers" if ran else "no weekday trip before the day")
            lines.append({"route_id": r, "line": rt.route_short_name[r], "operator": operator[r], "source_day": src,
                          "source_kind": k, "weekdays_run": len(ran), "no_row": why})
            if src:
                take[r] = (src, k, ran[src])
        want = (pd.concat([t.assign(source_day=d, source_kind=k) for d, k, t in take.values()]) if take
                else trips.iloc[:0].assign(source_day=None, source_kind=None))
        ids = set(want.trip_id)
        cols = ["trip_id", "arrival_time", "departure_time", "stop_id", "stop_sequence", "pickup_type", "drop_off_type"]
        st = pd.concat([c[c.trip_id.isin(ids)] for c in pd.read_csv(z.open("stop_times.txt"), usecols=cols, dtype=str,
                                                                     keep_default_na=False, chunksize=3_000_000)])
    src = source_id(feed)
    st = st.assign(seq=st.stop_sequence.astype(int)).sort_values(["trip_id", "seq"])
    timed = st.groupby("trip_id").apply(lambda g: (g.arrival_time != "").all() and (g.departure_time != "").all())
    st = st[st.trip_id.isin(timed.index[timed])]
    st = st.assign(arr=seconds(st.arrival_time), dep=seconds(st.departure_time))
    night = (st.groupby("trip_id", sort=False).dep.transform("min") < DAY_START) * 24 * H
    st = st.assign(arr=st.arr + night, dep=st.dep + night)
    per_trip = st.groupby("trip_id", sort=False).agg(stops=("stop_id", " ".join), first=("dep", "first"), end=("arr", "last"))
    want = want.merge(per_trip, left_on="trip_id", right_index=True)
    rows = []
    for (r, d, stops), g in want.groupby(["route_id", "direction_id", "stops"], sort=True):
        s = st[st.trip_id.isin(g.trip_id)].merge(g[["trip_id", "first"]], on="trip_id")
        s = s.assign(i=s.groupby("trip_id").cumcount())
        by = s.groupby("i")
        arr = np.maximum.accumulate((s.arr - s["first"]).groupby(s.i).median().round().to_numpy())
        dep = np.maximum(arr, (s.dep - s["first"]).groupby(s.i).median().round().to_numpy())
        dep = np.maximum.accumulate(dep)
        arr = np.minimum(arr, dep)
        arr[0] = dep[0] = 0
        deps = np.sort(g["first"].to_numpy())
        hw = headways(deps)
        rows.append({
            "route_id": r, "line": rt.route_short_name[r], "operator": operator[r], "route_type": rt.route_type[r],
            "direction_id": d, "headsign": _mode(g.trip_headsign), "shape_id": _mode(g.shape_id),
            "first": _hms(int(deps[0])), "last": _hms(int(deps[-1])),
            **{f"{k}_min": (None if v is None else v // 60) for k, v in hw.items()},
            **{f"trips_{k}": sum(int(((deps >= a) & (deps < b)).sum()) for a, b in v) for k, v in TIERS.items()},
            "stops": stops, "arrivals": " ".join(str(int(x)) for x in arr), "departures": " ".join(str(int(x)) for x in dep),
            "pickup": " ".join(by.pickup_type.agg(_mode)), "drop_off": " ".join(by.drop_off_type.agg(_mode)),
            "source_feed": src, "source_day": g.source_day.iloc[0],
            "source_kind": g.source_kind.iloc[0], "trips_counted": len(g),
        })
    table = pd.DataFrame(rows)
    if len(table):  # the patterns of a direction, most trips first
        table = table.sort_values(["route_id", "direction_id", "trips_counted", "first", "stops"],
                                  ascending=[True, True, False, True, True], kind="stable")
        table.insert(5, "pattern", table.groupby(["route_id", "direction_id"]).cumcount() + 1)
        for k in TIERS:
            table[f"{k}_min"] = table[f"{k}_min"].astype("Int64")
    return {"table": table.reset_index(drop=True), "lines": pd.DataFrame(lines), "days": days,
            "trips": want[["route_id", "direction_id", "trip_id", "first", "end"]]}


def read(path: Path = TABLE) -> pd.DataFrame:
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def generate(rows: pd.DataFrame, service: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Trips and stop times for the table's ``rows`` (a feed's columns, ids ``<service>:<route>:<direction>:<pattern>:<k>``)."""
    trips, times = [], []
    for r in rows.itertuples():
        hw = {k: (int(getattr(r, f"{k}_min")) * 60 if getattr(r, f"{k}_min") != "" else None) for k in TIERS}
        first, last = (int(seconds(pd.Series([x]))[0]) for x in (r.first, r.last))
        stops, arr, dep = r.stops.split(), [int(x) for x in r.arrivals.split()], [int(x) for x in r.departures.split()]
        pick, drop = r.pickup.split(), r.drop_off.split()
        for k, t0 in enumerate(schedule(first, last, hw)):
            tid = f"{service}:{r.route_id}:{r.direction_id}:{r.pattern}:{k}"
            trips.append({"route_id": r.route_id, "service_id": service, "trip_id": tid, "trip_headsign": r.headsign,
                          "direction_id": r.direction_id, "shape_id": r.shape_id})
            times += [{"trip_id": tid, "arrival_time": _hms(t0 + a), "departure_time": _hms(t0 + d), "stop_id": s,
                       "stop_sequence": str(i), "pickup_type": p, "drop_off_type": q}
                      for i, (s, a, d, p, q) in enumerate(zip(stops, arr, dep, pick, drop))]
    return (pd.DataFrame(trips, columns=["route_id", "service_id", "trip_id", "trip_headsign", "direction_id", "shape_id"]),
            pd.DataFrame(times, columns=["trip_id", "arrival_time", "departure_time", "stop_id", "stop_sequence",
                                         "pickup_type", "drop_off_type"]))
