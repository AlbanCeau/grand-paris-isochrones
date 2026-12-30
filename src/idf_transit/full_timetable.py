"""A full timetable for the model's day: IDFM's feed without works (NOTES.md, 2026-12-22, "A full timetable").

The model assumes everything runs, but IDFM's timetable of the day has the planned works in it, and some lines may have
no trips yet. The day is the map's (network.map_day: the day IDFM's feed was downloaded, the nearest weekday on a
weekend), and every other date here follows from it. Each gap is filled by one rule for all lines:

- a line without any trip in the two weeks from the day (``WINDOW``): trips generated like the Grand Paris Express lines, from its row in
  corrections/fallback_lines.csv (fallback_lines.py: its stops, run times, headways and first and last departures,
  measured on its last ordinary weekday in the same feed). One IDFM feed only;
- a train, metro or tram line that runs on the day, with a cut evening: from 20:00 to 23:00 an hour under ``CUT`` of the stops it serves on its
  fullest Saturday evening in the feed (``cut_evenings``), or evening works on the works list (corrections/works/<day>.csv,
  from a saved answer of PRIM's messages, scripts/prim_messages.py): that Saturday's evening. Without the works file, only
  the cuts found in the timetable are undone, with a warning;
- a train line with works in the day: the hours they touch, on ``WEEKDAY``, another weekday of the same week;
- the replacement buses of those lines, over the same hours: removed.

The model's day goes on into the night after it, and IDFM files a train that starts after midnight under the next day:
so the lines with evening works also take Sunday's trains from 0:00 to 3:00, where they serve more stops, and the missing
lines run on both days. No other day changes. ``build`` writes a feed in IDFM's format, and ``feed`` gives the one the
corrected feed is built from (corrections.corrected_feed, since feed v9).
"""

from __future__ import annotations

import datetime as dt
import io
import logging
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

from . import fallback_lines, stop_times
from .config import PROCESSED, ROOT, SOURCES

log = logging.getLogger(__name__)

VERSION = 6  # bump when the rule below changes. 6: no Saturday evening for a line without a trip on the day (T12). 5: cut evenings found from the timetable, the fullest Saturday. 2: the night after the day too, December's shapes. 3: missing lines
# generated. 4: the day is the download day (every date below follows it)
NIGHT_END = 3


def days(day: dt.date) -> dict:
    """The dates the full timetable of ``day`` uses: ``NIGHT`` (its trips from 0:00 to NIGHT_END are the night after
    the day), ``SATURDAY`` (the Saturday after, whose evening replaces evening works), ``WEEKDAY`` (another weekday of
    the same week, two days away, whose hours replace daytime works), ``WINDOW`` (the two weeks from the day: a line
    without a trip on any of them is missing), ``WORKS`` (the day's works list)."""
    return {"DAY": day, "NIGHT": day + dt.timedelta(1), "SATURDAY": day + dt.timedelta((5 - day.weekday()) % 7 or 7),
            "WEEKDAY": day + dt.timedelta(2 if day.weekday() < 3 else -2),
            "WINDOW": [day + dt.timedelta(i) for i in range(14)], "WORKS": ROOT / "corrections" / "works" / f"{day}.csv"}


def _map_day() -> dt.date:
    from .network import map_day

    return map_day()


DAY = _map_day()
NIGHT, SATURDAY, WEEKDAY, WINDOW, WORKS = (days(DAY)[k] for k in ("NIGHT", "SATURDAY", "WEEKDAY", "WINDOW", "WORKS"))
FEED = SOURCES["gtfs"].path
FALLBACK = fallback_lines.TABLE
EVENING = 20  # the first hour Saturday's trains may take over
CUT = 0.5  # an evening hour under this share of the line's fullest Saturday's is cut (NOTES.md, 2026-12-22)
CUT_HOURS = range(20, 24)  # the hours that decide it: the metro runs later on Saturday nights, so not after midnight
RAIL_TYPES = {"0", "1", "2"}  # tram, metro, train
SERVICE = "full-timetable"  # the services of the added trips, and the mark of the changed ones
WEEK = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def path() -> Path:
    """Where the full timetable is, built or not: named after what it is made from (versions.full), the same on every machine."""
    from . import versions

    return PROCESSED / "full" / f"IDFM-full-{versions.version(versions.full())}-gtfs.zip"


def feed() -> Path:
    """The feed the corrected one is built from: the full timetable of the map's day (built if missing)."""
    if not WORKS.exists():
        log.warning("No works list for %s (%s): the full timetable undoes no works. To list them from PRIM's last "
                    "saved answer: uv run python scripts/prim_messages.py", DAY, WORKS)
    if not path().exists():
        build(path())
    return path()


def _table(z: zipfile.ZipFile, name: str) -> pd.DataFrame:
    return pd.read_csv(z.open(name), dtype=str, keep_default_na=False)


def services(cal: pd.DataFrame, dates: pd.DataFrame, day: dt.date) -> set[str]:
    """The services that run on ``day``."""
    x = f"{day:%Y%m%d}"
    on = set(cal.service_id[(cal.start_date <= x) & (cal.end_date >= x) & (cal[WEEK[day.weekday()]] == "1")])
    e = dates[dates.date == x]
    return (on | set(e.service_id[e.exception_type == "1"])) - set(e.service_id[e.exception_type == "2"])


def shuttle_routes(routes: pd.DataFrame) -> pd.DataFrame:
    """The replacement buses."""
    return routes[(routes.route_type == "3") & routes.route_long_name.str.lower().str.startswith("remplacement")]


def missing_lines(cal: pd.DataFrame, dates: pd.DataFrame, trips: pd.DataFrame, routes: pd.DataFrame) -> set[str]:
    """The lines (replacement buses left out) without any trip in ``WINDOW``."""
    window = set().union(*(services(cal, dates, d) for d in WINDOW))
    return set(routes.route_id) - set(trips.route_id[trips.service_id.isin(window)]) - set(shuttle_routes(routes).route_id)


def first_times(z: zipfile.ZipFile) -> tuple[dict[str, int], dict[str, int]]:
    """Per trip, the hour it starts in and the stops it serves (trips without times, on demand, left out)."""
    (trip, trips), (at, times) = stop_times.columns(z, "trip_id", "departure_time")
    hours = np.array([int(t.split(":")[0]) if t else 99 for t in times], int)[at]
    first, size = np.full(len(trips), 99), np.bincount(trip, hours < 99, len(trips)).astype(int)
    np.minimum.at(first, trip, hours)
    return ({t: h for t, h in zip(trips, first.tolist()) if h < 99}, {t: n for t, n in zip(trips, size.tolist()) if n})


def takeover(day: pd.Series, saturday: pd.Series) -> int | None:
    """The first hour from EVENING after which Saturday never serves fewer stops (both: stops served per hour)."""
    first = None
    for h in range(29, EVENING - 1, -1):
        if saturday.get(h, 0) < day.get(h, 0):
            break
        first = h
    return first if first is not None and saturday[saturday.index >= first].sum() > day[day.index >= first].sum() else None


def cut_evenings(day: pd.DataFrame, saturdays: dict[dt.date, pd.DataFrame], lines: set[str]) -> dict[str, tuple[dt.date, bool]]:
    """Per line of ``lines`` running on a Saturday evening: (its fullest Saturday evening in ``saturdays``, whether the day's
    evening is cut: an hour of CUT_HOURS where it serves under CUT of that Saturday's stops). ``day`` and the Saturdays:
    trips with route_id, h (their first hour) and n (their stops)."""
    def evening(t: pd.DataFrame) -> pd.DataFrame:
        t = t[t.route_id.isin(lines) & (t.h >= EVENING)]
        return t.groupby(["route_id", "h"]).n.sum()
    sats = {s: evening(t) for s, t in saturdays.items()}
    own = evening(day)
    out = {}
    for r in sorted(lines):
        totals = {s: (e.loc[r].sum() if r in e.index.get_level_values(0) else 0) for s, e in sats.items()}
        best = max(sorted(totals), key=lambda s: totals[s])  # the fullest, the earliest among equals
        if not totals[best]:
            continue
        sat = sats[best].loc[r]
        mine = own.loc[r] if r in own.index.get_level_values(0) else pd.Series(dtype=float)
        out[r] = (best, any(mine.get(h, 0) < CUT * sat.get(h, 0) for h in CUT_HOURS))
    return out


def works_hours(works: pd.DataFrame, day: dt.date) -> tuple[set[str], dict[str, set[int]]]:
    """Train lines with evening works, and per train line the daytime hours its works touch."""
    evening, daytime = set(), {}
    midnight = dt.datetime.combine(day, dt.time())
    for r in works[works["mode"].isin(["LocalTrain", "RapidTransit"])].itertuples():
        a, b = ((dt.datetime.strptime(t, "%Y%m%dT%H%M%S") - midnight).total_seconds() / 3600 for t in (r.begin, r.end))
        if EVENING <= a < 25:
            evening.add(r.route_id)
        elif 5 <= a < EVENING and b <= EVENING:  # the first trains of the day, before 5:00, are left as they are
            daytime.setdefault(r.route_id, set()).update(range(int(a), int(-(-b // 1))))
    return evening, daytime


def plan(feed: zipfile.ZipFile, works: pd.DataFrame, fallback: pd.DataFrame) -> dict:
    """What to change: ``remove`` (trip id -> the date it no longer runs), ``add`` ((feed, trip id, the service it takes)),
    ``generated`` (trips and stop times of the missing lines, from ``fallback``'s rows), ``lines`` (a row per change)."""
    cal, dates, trips, routes = (_table(feed, f"{n}.txt") for n in ("calendar", "calendar_dates", "trips", "routes"))
    trips = trips[["trip_id", "route_id", "service_id"]]
    hour, size = first_times(feed)
    trips = trips.assign(h=trips.trip_id.map(hour), n=trips.trip_id.map(size))

    def on(day: dt.date) -> pd.DataFrame:
        return trips[trips.service_id.isin(services(cal, dates, day))]

    today, thu, wed = on(DAY), on(WEEKDAY), on(NIGHT)
    evening, daytime = works_hours(works, DAY)
    names = routes.set_index("route_id").route_short_name
    shuttles = shuttle_routes(routes)
    # the feed's Saturdays, and per line its fullest Saturday evening: the one a cut evening (found in the timetable, or
    # on the works list) takes its trains from
    span = pd.to_datetime(pd.concat([cal.start_date, cal.end_date, dates.date]), format="%Y%m%d")
    first, last = span.min().date(), span.max().date()
    saturdays = {d: on(d) for d in (first + dt.timedelta(i) for i in range((last - first).days + 1)) if d.weekday() == 5}
    rail = set(routes.route_id[routes.route_type.isin(RAIL_TYPES)]) - set(shuttles.route_id)
    fullest = cut_evenings(today, saturdays, rail)
    evening = {r for r in evening if r in fullest} | {r for r, (_, cut) in fullest.items() if cut}
    evening &= set(today.route_id)  # a line without a trip on the day is generated whole (below) or stays missing: its evening isn't cut
    remove, add, lines = {}, [], []

    def swap(route: str, hours: set[int], new: pd.DataFrame, rule: str, base=today, day=DAY) -> None:
        old = base[(base.route_id == route) & base.h.isin(hours)]
        bus = base[base.route_id.isin(shuttles.route_id[shuttles.route_short_name == names[route]]) & base.h.isin(hours)]
        remove.update(dict.fromkeys([*old.trip_id, *bus.trip_id], day))
        add.extend(("feed", i, SERVICE if day == DAY else f"{SERVICE}-night") for i in new.trip_id)
        lines.append({"line": names[route], "route_id": route, "rule": rule, "from_hour": min(hours), "to_hour": max(hours) + 1,
                      "trips_before": len(old), "trips_after": len(new), "stops_before": int(old.n.sum()),
                      "stops_after": int(new.n.sum()), "shuttles_removed": len(bus)})

    for r in sorted(evening):
        night = set(range(NIGHT_END))
        sat_day = fullest[r][0]
        sat, sun = saturdays[sat_day], on(sat_day + dt.timedelta(1))
        own, late = (d[(d.route_id == r) & d.h.isin(night)] for d in (wed, sun))
        if late.n.sum() > own.n.sum():
            swap(r, night, late, "night", wed, NIGHT)
        h = takeover(*(d[d.route_id == r].groupby("h").n.sum() for d in (today, sat)))
        if h is None:
            lines.append({"line": names[r], "route_id": r, "rule": "evening, Saturday no fuller: unchanged"})
            continue
        swap(r, set(range(h, 30)), sat[(sat.route_id == r) & (sat.h >= h)], f"evening, Saturday {sat_day}")
    for r, hours in sorted(daytime.items()):
        swap(r, hours, thu[(thu.route_id == r) & thu.h.isin(hours)], "day")

    # A line without a trip on the day, and a row in the table, gets its generated trips on the day and the night after.
    # A line with trips on the day keeps them. A line missing in January without a row stays missing, with a warning.
    known = set(_table(feed, "stops.txt").stop_id)
    rows = fallback[fallback.route_id.isin(set(routes.route_id) - set(today.route_id) - set(shuttles.route_id))]
    bad = rows.stops.str.split().map(lambda s: not set(s) <= known).astype(bool)
    if bad.any():
        log.warning("Fallback rows with stops this feed doesn't have, left out: %s",
                    ", ".join(sorted(set(rows.line[bad] + " (" + rows.route_id[bad] + ")"))))
    rows = rows[~bad]
    gen = fallback_lines.generate(rows, f"{SERVICE}-both")
    for r, n in (gen[0].groupby("route_id").size().items() if len(gen[0]) else []):
        lines.append({"line": names[r], "route_id": r, "rule": "missing", "trips_before": 0, "trips_after": int(n)})
    if without := sorted(missing_lines(cal, dates, trips, routes) - set(rows.route_id)):
        log.warning("%d lines missing on %s have no row in %s, they stay missing: %s", len(without), DAY,
                    FALLBACK.name, ", ".join(f"{names[r]} ({r})" for r in without))
    return {"remove": remove, "add": add, "generated": gen, "lines": pd.DataFrame(lines), "trips": trips}


def read_works(works: Path | None = None) -> pd.DataFrame:
    """The day's works list (none without the file)."""
    works = works or WORKS
    if works.exists():
        return pd.read_csv(works, dtype=str)
    return pd.DataFrame(columns=["route_id", "line", "mode", "begin", "end"])


def build(dst: Path, feed: Path = FEED, works: Path | None = None, fallback: Path = FALLBACK) -> pd.DataFrame:
    """Write the full timetable to ``dst``. Returns what changed, a row per line."""
    with zipfile.ZipFile(feed) as zf:
        p = plan(zf, read_works(works), fallback_lines.read(fallback))
        src = {"feed": zf}
        trips = _table(zf, "trips.txt")
        stops = set(_table(zf, "stops.txt").stop_id)
        cal, dates = _table(zf, "calendar.txt"), _table(zf, "calendar_dates.txt")
        cals, exc = [cal], [dates]
        # Removed trips keep their other days: a copy of their service without the day they are removed from.
        for day in (DAY, NIGHT):
            x, mark = f"{day:%Y%m%d}", f":{SERVICE}-{day:%m%d}"
            gone = trips.trip_id.isin([t for t, d in p["remove"].items() if d == day])
            off = sorted(set(trips.service_id[gone]))
            trips.loc[gone, "service_id"] += mark
            c, e = (t[t.service_id.isin(off)].assign(service_id=lambda d: d.service_id + mark) for t in (cal, dates))
            cals.append(c)
            exc += [e[e.date != x], pd.DataFrame({"service_id": [s + mark for s in off], "date": x, "exception_type": "2"})]
        on = [(SERVICE, DAY), (f"{SERVICE}-night", NIGHT), (f"{SERVICE}-both", DAY), (f"{SERVICE}-both", NIGHT)]
        exc.append(pd.DataFrame([(s, f"{d:%Y%m%d}", "1") for s, d in on], columns=["service_id", "date", "exception_type"]))
        cal, dates = pd.concat(cals), pd.concat(exc)

        ids = {k: {i: v for f, i, v in p["add"] if f == k} for k in src}
        new = []
        for k, z in src.items():
            t = _table(z, "trips.txt")
            t = t[t.trip_id.isin(ids[k])].copy()
            t["service_id"], t["block_id"] = t.trip_id.map(ids[k]), ""
            t["trip_id"] = SERVICE + ":" + t.trip_id
            new.append(t)
        gen_trips, gen_times = p["generated"]
        trips = pd.concat([trips, *new, gen_trips]).fillna("")
        extra = {}  # rows to add at the end of a file: the stop times
        if "shapes.txt" in zf.namelist():  # a row's shape this feed doesn't have (a table from an earlier feed): none
            want = set(trips.shape_id) - {""}
            for c in pd.read_csv(zf.open("shapes.txt"), usecols=["shape_id"], dtype=str, chunksize=3_000_000):
                want -= set(c.shape_id)
            trips.loc[trips.shape_id.isin(want), "shape_id"] = ""

        added = []
        rules = set(_table(zf, "booking_rules.txt").iloc[:, 0]) if "booking_rules.txt" in zf.namelist() else set()
        for k, z in src.items():
            (trip, of), = stop_times.columns(z, "trip_id")
            c = stop_times.rows(z, np.array([t in ids[k] for t in of], bool)[trip], keep_default_na=False)
            for col in [n for n in c if n.endswith("booking_rule_id")]:
                c.loc[~c[col].isin(rules), col] = ""
            c["trip_id"] = SERVICE + ":" + c.trip_id
            added.append(c)
        added = extra["stop_times.txt"] = pd.concat([*added, gen_times]).fillna("")
        unknown = set(added.stop_id) - stops - {""}
        if unknown:
            raise ValueError(f"{len(unknown)} stops of the added trips are not in the feed: {sorted(unknown)[:5]}")

        dst.parent.mkdir(parents=True, exist_ok=True)
        part = dst.with_suffix(".part")
        changed = {"trips.txt": trips, "calendar.txt": cal, "calendar_dates.txt": dates}
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as out:
            for info in zf.infolist():
                if info.filename in changed:
                    stop_times.put(out, info.filename, changed[info.filename].to_csv(index=False, lineterminator="\n"))
                    continue
                with zf.open(info) as f, out.open(info.filename, "w", force_zip64=True) as g:
                    last = b"\n"
                    while chunk := f.read(1 << 24):
                        g.write(chunk)
                        last = chunk[-1:]
                    if info.filename in extra:
                        cols = pd.read_csv(zf.open(info), nrows=0).columns
                        buf = io.StringIO()
                        extra[info.filename].reindex(columns=cols, fill_value="").to_csv(buf, index=False, header=False, lineterminator="\n")
                        g.write((b"" if last == b"\n" else b"\n") + buf.getvalue().encode())
        part.replace(dst)
    for r in p["lines"].itertuples():  # what a new day's feed was filled with, in the log
        if r.rule != "missing":
            log.info("Full timetable of %s, line %s (%s), %s", DAY, r.line, r.route_id, r.rule if pd.isna(r.trips_after) else
                     f"{r.rule}: {r.trips_before:.0f} trips before, {r.trips_after:.0f} after, from {r.from_hour:.0f}:00")
    return p["lines"]
