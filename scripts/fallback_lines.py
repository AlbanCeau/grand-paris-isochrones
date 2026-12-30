"""The lines missing on the map's day: write corrections/fallback_lines.csv from their own trips in the same IDFM feed,
and measure how far the generated day is from the day it comes from (idf_transit.fallback_lines, NOTES.md 2026-12-22,
"Missing lines generated like the Grand Paris Express").

    uv run python -W ignore scripts/fallback_lines.py             # the table from IDFM's feed, measured, results/fallback_lines.json
    uv run python -W ignore scripts/fallback_lines.py --feed data/raw/gtfs_check_2026-12-22/IDFM-gtfs.zip
        # another feed: its own table written beside (--out, not the committed one), and the committed table applied to it

The measure: per line, the trips, first and last departures, mean run time and trips per hour of the generated day,
against the line's source weekday, and against the trips of Tuesday 2026-12-08 in the feed of 2026-12-04 that the
full timetable copied before (if that feed is on the disk: it is only read here, to compare).
"""

import argparse
import datetime as dt
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

from idf_transit import fallback_lines as fl
from idf_transit import full_timetable as ft
from idf_transit.config import DATA, ROOT
from idf_transit.results import record

DONOR = DATA / "raw" / "gtfs_2026-12-04" / "IDFM-gtfs.zip"
DONOR_DAY = dt.date(2026, 12, 8)
NAMED = ["T12", "T13"]


def spans(z: zipfile.ZipFile, ids: set[str]) -> pd.DataFrame:
    """Per trip: first departure and last arrival (s)."""
    st = pd.concat([c[c.trip_id.isin(ids)] for c in pd.read_csv(
        z.open("stop_times.txt"), usecols=["trip_id", "arrival_time", "departure_time", "stop_sequence"], dtype=str,
        chunksize=3_000_000)]).dropna()
    st = st.assign(seq=st.stop_sequence.astype(int)).sort_values(["trip_id", "seq"])
    g = st.groupby("trip_id")
    return pd.DataFrame({"first": fl.seconds(g.departure_time.first()), "end": fl.seconds(g.arrival_time.last())},
                        index=g.size().index).reset_index()


def donor_trips(routes: set[str]) -> pd.DataFrame | None:
    if not DONOR.exists():
        return None
    with zipfile.ZipFile(DONOR) as z:
        cal, dates, trips = (ft._table(z, f"{n}.txt") for n in ("calendar", "calendar_dates", "trips"))
        t = trips[trips.route_id.isin(routes) & trips.service_id.isin(ft.services(cal, dates, DONOR_DAY))]
        return t[["route_id", "trip_id"]].merge(spans(z, set(t.trip_id)), on="trip_id")


def profile(t: pd.DataFrame) -> pd.DataFrame:
    """Per line: trips, first and last departures, mean run time (min), trips per hour."""
    night = (t["first"] < fl.DAY_START) * 86400  # the evening before's trips after midnight, at 24:00 and after
    t = t.assign(first=t["first"] + night, end=t.end + night)
    t = t.assign(run=(t.end - t["first"]) / 60, h=t["first"] // 3600)
    g = t.groupby("route_id")
    return pd.DataFrame({"trips": g.size(), "first": g["first"].min(), "last": g["first"].max(), "run_min": g.run.mean(),
                         "hours": pd.Series({r: h.value_counts().to_dict() for r, h in g.h})})


def compare(a: pd.DataFrame, b: pd.DataFrame, names: pd.Series, what: str) -> pd.DataFrame:
    """``a`` (generated) against ``b``, per line both have."""
    rows = []
    for r in sorted(set(a.index) & set(b.index)):
        x, y = a.loc[r], b.loc[r]
        hours = set(x.hours) | set(y.hours)
        moved = sum(abs(x.hours.get(h, 0) - y.hours.get(h, 0)) for h in hours) / 2
        rows.append({"line": names[r], "route_id": r, f"trips_{what}": int(y.trips), "trips_generated": int(x.trips),
                     "trips_gap": int(x.trips - y.trips), "first_gap_min": (x["first"] - y["first"]) / 60,
                     "last_gap_min": (x["last"] - y["last"]) / 60, f"run_min_{what}": y.run_min,
                     "run_gap_min": x.run_min - y.run_min,
                     "trips_in_another_hour": moved / max(x.trips, y.trips)})
    return pd.DataFrame(rows)


def summary(c: pd.DataFrame) -> dict:
    q = lambda s: {"median": float(s.median()), "p90": float(s.quantile(0.9)), "max": float(s.max())}
    return {"lines": len(c), "trips_gap_share_abs": q((c.trips_gap / c.iloc[:, 2]).abs()), "first_gap_min_abs": q(c.first_gap_min.abs()),
            "last_gap_min_abs": q(c.last_gap_min.abs()), "run_gap_min_abs": q(c.run_gap_min.abs()),
            "trips_in_another_hour": q(c.trips_in_another_hour)}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--feed", type=Path, default=ft.FEED)
    p.add_argument("--out", type=Path, help="where the table goes (default: corrections/fallback_lines.csv for IDFM's feed)")
    a = p.parse_args()
    other = a.feed.resolve() != ft.FEED.resolve()
    out = a.out or (fl.TABLE if not other else DATA / "processed" / "full" / f"fallback_lines-{a.feed.parent.name}.csv")

    m = fl.measure(a.feed, ft.DAY)
    table, lines, days = m["table"], m["lines"], m["days"]
    out.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(out, index=False, lineterminator="\n")
    print(days.to_string())
    print(lines.to_string())
    names = lines.set_index("route_id").line
    gen_trips, gen_times = fl.generate(fl.read(out), "gen")
    g = gen_times.groupby("trip_id", sort=False)
    ends = pd.DataFrame({"first": fl.seconds(g.departure_time.first()), "end": fl.seconds(g.arrival_time.last())},
                        index=g.size().index)
    gen = profile(gen_trips[["route_id", "trip_id"]].merge(ends, left_on="trip_id", right_index=True))
    src = profile(m["trips"])
    vs_source = compare(gen, src, names, "source")
    headline = {
        "feed": table.source_feed.iloc[0] if len(table) else str(a.feed), "day": str(ft.DAY),
        "weekdays": {str(r.day): f"{r.kind}, {r.trips} trips, {r.lines} lines" for r in days.itertuples()},
        "lines_missing": len(lines), "lines_with_rows": int(table.route_id.nunique()) if len(table) else 0,
        "rows": len(table), "trips_generated": len(gen_trips),
        "source_days": {str(k): int(v) for k, v in lines.source_day.value_counts().items()},
        "lines_from_holidays": sorted(lines.line[lines.source_kind == "holiday"]),
        "lines_without_row": {f"{r.line} ({r.route_id})": r.no_row for r in lines[lines.no_row != ""].itertuples()},
        "vs_source": summary(vs_source) if len(vs_source) else None,
    }
    tables = {"lines": vs_source}
    donor = donor_trips(set(lines.route_id)) if not other else None
    if donor is not None:
        vs_donor = compare(gen, profile(donor), names, "donor")
        headline["vs_donor_2026_12_08"] = summary(vs_donor)
        headline["donor_trips"] = len(donor)
        tables["vs_donor"] = vs_donor
    named = lines[lines.line.isin(NAMED)]
    headline["named"] = {}
    for r in named.itertuples():
        rows = table[table.route_id == r.route_id]
        headline["named"][r.line] = {
            "source_day": str(r.source_day), "source_kind": r.source_kind,
            "patterns": rows[["direction_id", "pattern", "headsign", "first", "last", *(f"{k}_min" for k in fl.TIERS),
                              "trips_counted"]].astype(str).to_dict("records"),
            **{k: t[t.route_id == r.route_id].drop(columns=["route_id"]).to_dict("records")
               for k, t in tables.items() if k != "lines"},
            "vs_source": vs_source[vs_source.route_id == r.route_id].drop(columns=["route_id"]).to_dict("records")}
    if other:  # the committed table, applied to this feed
        with zipfile.ZipFile(a.feed) as z:
            known = set(ft._table(z, "stops.txt").stop_id)
        committed = fl.read(fl.TABLE)
        rows = committed[committed.route_id.isin(lines.route_id)]
        ok = rows.stops.str.split().map(lambda s: set(s) <= known)
        headline["committed_table"] = {
            "source": committed.source_feed.iloc[0], "lines_covered": int(rows.route_id.nunique()),
            "rows_usable": int(ok.sum()), "rows_with_unknown_stops": sorted(set(rows.line[~ok])),
            "lines_not_in_it": sorted(set(lines.line[~lines.route_id.isin(committed.route_id)]))}
        theirs = fl.generate(rows[ok], "gen")[0].groupby("route_id").size()
        ours = gen_trips.groupby("route_id").size()
        both = pd.DataFrame({"line": names, "trips_from_this_feed": ours, "trips_from_committed": theirs}).dropna()
        headline["committed_table"]["trips_gap_this_feed_vs_committed"] = {
            "total": [int(both.trips_from_this_feed.sum()), int(both.trips_from_committed.sum())],
            "median_share": float(((both.trips_from_this_feed - both.trips_from_committed) / both.trips_from_committed).median())}
        tables["this_feed_vs_committed"] = both.reset_index(names="route_id")
    print(headline)
    record("fallback_lines" if not other else f"fallback_lines_{a.feed.parent.name}", headline, tables,
           table=str(out.relative_to(ROOT) if out.is_relative_to(ROOT) else out.name))


if __name__ == "__main__":
    main()
