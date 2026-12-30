"""Build the full timetable (idf_transit.full_timetable) and run the checks set in NOTES.md (2026-12-22, FT1 to FT3).

    uv run python -W ignore scripts/full_timetable.py            # build, check, record results/full_timetable.json
    uv run python -W ignore scripts/full_timetable.py --check    # the checks on the feed already built
"""

import argparse
import datetime as dt
import zipfile

import pandas as pd

from idf_transit import fallback_lines
from idf_transit import full_timetable as ft
from idf_transit.results import record

B = "IDFM:C01743"


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--check", action="store_true")
    a = p.parse_args()
    if not a.check:
        ft.build(ft.path())
    old, new = zipfile.ZipFile(ft.FEED), zipfile.ZipFile(ft.path())
    lines = ft.plan(old, ft.read_works(), fallback_lines.read(ft.FALLBACK))["lines"]
    T = {k: {n: ft._table(z, f"{n}.txt") for n in ("trips", "calendar", "calendar_dates")} for k, z in (("old", old), ("new", new))}

    def running(k: str, day: dt.date) -> pd.DataFrame:
        t = T[k]
        return t["trips"][t["trips"].service_id.isin(ft.services(t["calendar"], t["calendar_dates"], day))]

    # FT1: other days the same trips. On DAY, only the planned lines. The original stop times are the file's first bytes.
    days = [dt.date(2026, 12, 17) + dt.timedelta(i) for i in range(33)]
    moved = [d for d in days if d not in (ft.DAY, ft.NIGHT) and set(running("old", d).trip_id) != set(running("new", d).trip_id)]
    o, n = running("old", ft.DAY), running("new", ft.DAY)
    night = running("old", ft.NIGHT), running("new", ft.NIGHT)
    diff = pd.concat([x[~x.trip_id.isin(y.trip_id)] for a, b in ((o, n), night) for x, y in ((a, b), (b, a))])
    routes = ft._table(old, "routes.txt").set_index("route_id")
    shuttle = routes.route_long_name.str.lower().str.startswith("remplacement")
    outside = [r for r in diff.route_id.unique() if r not in set(lines.route_id) and not shuttle[r]]
    same = True
    with old.open("stop_times.txt") as f, new.open("stop_times.txt") as g:
        while chunk := f.read(1 << 24):
            other = g.read(len(chunk))
            while len(other) < len(chunk) and (more := g.read(len(chunk) - len(other))):
                other += more
            same &= chunk == other

    # FT2: RER B's stops served from 22:00, against Tuesday 22 December. FT3: every stop is in the feed.
    ids = {"22 December": set(running("old", dt.date(2026, 12, 22)).query("route_id == @B").trip_id),
           "5 January": set(o[o.route_id == B].trip_id), "5 January, full": set(n[n.route_id == B].trip_id)}
    late, stops = dict.fromkeys(ids, 0), set(ft._table(new, "stops.txt").stop_id)
    unknown = 0
    for c in pd.read_csv(new.open("stop_times.txt"), usecols=["trip_id", "departure_time", "stop_id"], dtype=str,
                         chunksize=3_000_000):
        after = c.departure_time.str.split(":").str[0].astype(float) >= 22
        for k, i in ids.items():
            late[k] += int((after & c.trip_id.isin(i)).sum())
        added = c[c.trip_id.str.startswith(ft.SERVICE)]
        unknown += int((~added.stop_id.dropna().isin(stops)).sum())
    gap = late["5 January, full"] / late["22 December"] - 1
    print(lines[lines.rule != "missing"].to_string())
    out = {
        "trips_on_day": {"idfm": len(o), "full": len(n)},
        "trips_on_the_day_after": {"idfm": len(night[0]), "full": len(night[1])},
        "missing_lines_restored": int((lines.rule == "missing").sum()),
        "missing_trips_restored": int(lines.trips_after[lines.rule == "missing"].sum()),
        "works": lines[lines.rule != "missing"].astype(object).where(lines.notna(), None).to_dict("records"),
        "FT1": {"other_days_changed": len(moved), "lines_changed_outside_the_plan": outside, "original_stop_times_kept": same,
                "trips_without_shape": int((T["new"]["trips"].shape_id[T["new"]["trips"].trip_id.str.startswith(ft.SERVICE)] == "").sum())},
        "FT2": {"rer_b_stops_from_22h": late, "gap": round(gap, 4), "holds": abs(gap) <= 0.03},
        "FT3": {"unknown_stops": unknown},
    }
    print({k: v for k, v in out.items() if k != "works"})
    record("full_timetable", str(ft.DAY), out)


if __name__ == "__main__":
    main()
