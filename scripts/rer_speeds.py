"""Timetabled RER speeds between interchanges, by line and by zone (2026-12-09, user question).

For each RER line (A–E), a station is an *interchange* when a stop of another RER line, of a
Grand Paris Express line (15–18) or of metro 14 lies within RADIUS m of it (``--no-m14``
leaves line 14 out). On every trip of the day, the segment between two consecutive
interchanges the train serves gets:

- distance: along the trip's GTFS shape (stops projected onto it, Lambert 93); straight lines
  between stops if the shape is missing or the projections go backwards;
- time: departure from the first interchange to arrival at the next (stops and dwell
  included: a commercial speed).

Express and stopping trains are separate rows; a segment's median is over every trip that runs
it. Zones: a segment is "Paris" when both ends are in 75, "PC" when both ends are in 75 / 92 /
93 / 94 but not both in 75 (so Paris ↔ inner-suburb segments count as PC), "out" otherwise.
Line averages are weighted by distance (sum of distances over sum of times, all trips).

    uv run python scripts/rer_speeds.py [--scenario gpe2031] [--day 2026-12-08] [--radius 400] [--no-m14]

Writes results/rer_speeds/<scenario>[-nom14]/segments.csv (one row per segment: km, median
minutes and km/h, p10 / p90, intermediate stops, trips, zone) and lines.csv (per line and
zone), and the per-trip rows to outputs/rer_speeds/<...>/trips.csv. Takes ~10 s (stop_times
read with pyarrow, filtered to the RER, GPE and line 14 trips of the day).

Caveats: only segments between two interchanges count, so outer branches beyond the last
interchange are left out, and coverage differs by line (for the A it is mostly the central
tunnel). The radius misses some real interchanges (Stade de France–Saint-Denis, RER D, is
~500 m from Saint-Denis Pleyel).
"""

from __future__ import annotations

import argparse
import datetime as dt
import zipfile
from itertools import pairwise

import geopandas as gpd
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pcc
import pyarrow.csv as pc
from pyproj import Transformer
from shapely.geometry import LineString, Point

from idf_transit.config import OUTPUTS, PROCESSED, ROOT
from idf_transit.network import gtfs_path

PC_DEPS = {"75", "92", "93", "94"}
ST_COLS = ["trip_id", "arrival_time", "departure_time", "stop_id", "stop_sequence"]


def services_on(z: zipfile.ZipFile, day: dt.date) -> set[str]:
    rd = lambda n: pd.read_csv(z.open(n), dtype=str)
    cal, cd, d = rd("calendar.txt"), rd("calendar_dates.txt"), day.strftime("%Y%m%d")
    on = set(cal[(cal.start_date <= d) & (cal.end_date >= d) & (cal[day.strftime("%A").lower()] == "1")].service_id)
    on |= set(cd[(cd.date == d) & (cd.exception_type == "1")].service_id)
    return on - set(cd[(cd.date == d) & (cd.exception_type == "2")].service_id)


def segments(feed, day: dt.date, radius: float, with_m14: bool) -> pd.DataFrame:
    z = zipfile.ZipFile(feed)
    rd = lambda n: pd.read_csv(z.open(n), dtype=str)
    routes, trips, stops = rd("routes.txt"), rd("trips.txt"), rd("stops.txt")
    rer = routes[(routes.route_type == "2") & routes.route_short_name.isin(list("ABCDE"))]
    line_of = dict(zip(rer.route_id, rer.route_short_name))
    for r in routes[routes.route_id.str.startswith("GPE:")].itertuples():
        line_of[r.route_id] = r.route_short_name
    if with_m14:
        for r in routes[(routes.route_short_name == "14") & (routes.route_type == "1")].itertuples():
            line_of[r.route_id] = "14"
    day_trips = trips[trips.route_id.isin(line_of) & trips.service_id.isin(services_on(z, day))]

    t = pc.read_csv(z.open("stop_times.txt"), convert_options=pc.ConvertOptions(
        include_columns=ST_COLS, column_types={c: pa.string() for c in ST_COLS}))
    t = t.filter(pcc.is_in(t["trip_id"], value_set=pa.array(day_trips.trip_id.unique()))).to_pandas()
    t["stop_sequence"] = t.stop_sequence.astype(int)
    sec = lambda s: s.str.split(":", expand=True).astype(int).pipe(lambda x: x[0] * 3600 + x[1] * 60 + x[2])
    t["arr"], t["dep"] = sec(t.arrival_time), sec(t.departure_time)
    t = t.merge(day_trips[["trip_id", "route_id", "shape_id"]], on="trip_id")
    t["line"] = t.route_id.map(line_of)
    st = stops.set_index("stop_id")
    t["parent"] = t.stop_id.map(st.parent_station).fillna(t.stop_id)
    t["name"] = t.stop_id.map(st.stop_name)
    to93 = Transformer.from_crs(4326, 2154, always_xy=True)
    t["x"], t["y"] = to93.transform(t.stop_id.map(st.stop_lon).astype(float).values,
                                    t.stop_id.map(st.stop_lat).astype(float).values)
    served = t.drop_duplicates(["stop_id", "line"])[["line", "x", "y"]]

    sh = rd("shapes.txt")
    sh = sh[sh.shape_id.isin(set(t[t.line.isin(list("ABCDE"))].shape_id.dropna()))].copy()
    sh["q"] = sh.shape_pt_sequence.astype(int)
    sh = sh.sort_values(["shape_id", "q"])
    sh["X"], sh["Y"] = to93.transform(sh.shape_pt_lon.astype(float).values, sh.shape_pt_lat.astype(float).values)
    shapes = {k: LineString(g[["X", "Y"]].values) for k, g in sh.groupby("shape_id") if len(g) > 1}

    rows = []
    for L in "ABCDE":
        c = t[t.line == L]
        other = served[served.line != L]
        sta = c.groupby("parent").agg(x=("x", "mean"), y=("y", "mean")).reset_index()
        hub = {r.parent for r in sta.itertuples() if (np.hypot(other.x - r.x, other.y - r.y) < radius).any()}
        for tid, g in c.sort_values("stop_sequence").groupby("trip_id"):
            g = g.reset_index(drop=True)
            line = shapes.get(g.shape_id.iloc[0])
            s = np.array([line.project(Point(x, y)) for x, y in zip(g.x, g.y)]) if line is not None else None
            on_shape = s is not None and bool((np.diff(s) >= -50).all())
            hi = g.index[g.parent.isin(hub)].tolist()
            for a, b in pairwise(hi):
                d = s[b] - s[a] if on_shape else np.hypot(np.diff(g.x[a:b + 1]), np.diff(g.y[a:b + 1])).sum()
                rows.append({"line": L, "trip_id": tid, "a": g.name[a], "b": g.name[b], "dist_m": d,
                             "time_s": g.arr[b] - g.dep[a], "stops": b - a - 1, "on_shape": on_shape,
                             "ax": g.x[a], "ay": g.y[a], "bx": g.x[b], "by": g.y[b]})
    R = pd.DataFrame(rows)
    R = R[R.time_s > 0].copy()
    R["segment"] = [" – ".join(sorted(p)) for p in zip(R.a, R.b)]
    R["kmh"] = R.dist_m / R.time_s * 3.6

    deps = gpd.read_parquet(PROCESSED / "departements_idf.parquet").to_crs(2154)[["departement", "geometry"]]
    def dep(x, y):
        p = gpd.GeoDataFrame(geometry=gpd.points_from_xy(x, y), crs=2154)
        return gpd.sjoin(p, deps, how="left", predicate="within").departement.values
    R["dep_a"], R["dep_b"] = dep(R.ax, R.ay), dep(R.bx, R.by)
    R["zone"] = np.where((R.dep_a == "75") & (R.dep_b == "75"), "Paris",
                         np.where(R.dep_a.isin(PC_DEPS) & R.dep_b.isin(PC_DEPS), "PC", "out"))
    return R.drop(columns=["ax", "ay", "bx", "by"])


def summarise(R: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    seg = (R.groupby(["line", "segment"])
           .agg(zone=("zone", "first"), km=("dist_m", lambda s: s.median() / 1000), trips=("trip_id", "count"),
                minutes=("time_s", lambda s: s.median() / 60), kmh=("kmh", "median"),
                kmh_p10=("kmh", lambda s: s.quantile(.1)), kmh_p90=("kmh", lambda s: s.quantile(.9)),
                stops=("stops", "median"))
           .reset_index().sort_values(["line", "kmh"]))
    w = lambda g: g.dist_m.sum() / g.time_s.sum() * 3.6 if len(g) else np.nan
    km = lambda g: g.groupby("segment").dist_m.median().sum() / 1000
    lines = []
    for L, g in R.groupby("line"):
        inner = g[g.zone != "out"]
        paris, pc, out = g[g.zone == "Paris"], g[g.zone == "PC"], g[g.zone == "out"]
        lines.append({"line": L, "segments": g.segment.nunique(), "trips": g.trip_id.nunique(),
                      "all_kmh": w(g), "all_km": km(g), "paris_kmh": w(paris), "paris_km": km(paris),
                      "pc_kmh": w(pc), "pc_km": km(pc), "paris_pc_kmh": w(inner), "paris_pc_km": km(inner),
                      "out_kmh": w(out), "out_km": km(out)})
    return seg, pd.DataFrame(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--scenario", default="gpe2031")
    ap.add_argument("--day", default="2026-12-08", help="service day (default: the representative Tuesday)")
    ap.add_argument("--radius", type=float, default=400.0, help="interchange radius, metres")
    ap.add_argument("--no-m14", action="store_true", help="metro 14 stations are not interchanges")
    a = ap.parse_args()
    tag = a.scenario + ("-nom14" if a.no_m14 else "")
    R = segments(gtfs_path(a.scenario), dt.date.fromisoformat(a.day), a.radius, not a.no_m14)
    seg, lines = summarise(R)
    res, out = ROOT / "results" / "rer_speeds" / tag, OUTPUTS / "rer_speeds" / tag
    res.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    seg.round(2).to_csv(res / "segments.csv", index=False)
    lines.round(2).to_csv(res / "lines.csv", index=False)
    R.to_csv(out / "trips.csv", index=False)
    pd.set_option("display.width", 220)
    print(lines.round(1).to_string(index=False))
    print(f"\n{res}/segments.csv, lines.csv; per trip: {out}/trips.csv")


if __name__ == "__main__":
    main()
