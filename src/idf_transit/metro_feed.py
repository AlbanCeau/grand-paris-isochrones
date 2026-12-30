"""The metro's trains from a recording of PRIM's real-time feed, and the day's timetable (tickets #61, #65; what the feed
can and can't tell: scripts/realtime_metro.py)."""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import zipfile
from concurrent.futures import ProcessPoolExecutor
from functools import partial

import pandas as pd

from . import realtime
from .config import ROOT, SOURCES

CACHE = ROOT / "data/cache/realtime"


def routes() -> dict[str, str]:
    with zipfile.ZipFile(SOURCES["gtfs"].path) as z, z.open("routes.txt") as f:
        return {r["route_id"].split(":")[-1]: r["route_short_name"]
                for r in csv.DictReader(io.TextIOWrapper(f, "utf-8-sig")) if r["route_type"] == "1"}


def calls_in(names: dict[str, str], path) -> list[tuple]:
    """The metro calls of a source: one answer, or an hour's pack."""
    return [r for _, body in realtime.read(path) for r in snapshot(names, body)]


def snapshot(names: dict[str, str], body: bytes) -> list[tuple]:
    """(answered, line, trip, stop, predicted) of every metro call in one answer."""
    sd, out = json.loads(body)["Siri"]["ServiceDelivery"], []
    for part in sd["EstimatedTimetableDelivery"]:
        for frame in part.get("EstimatedJourneyVersionFrame", []):
            for j in frame["EstimatedVehicleJourney"]:
                line = names.get(j["LineRef"]["value"].rstrip(":").split(":")[-1])
                if line is None:
                    continue
                trip = j["DatedVehicleJourneyRef"]["value"]
                for c in j["EstimatedCalls"]["EstimatedCall"]:
                    out.append((sd["ResponseTimestamp"], line, trip, c["StopPointRef"]["value"].split(":")[3],
                                c.get("ExpectedArrivalTime") or c.get("ExpectedDepartureTime")))
    return out


def predictions(day: dt.date) -> pd.DataFrame:
    path = CACHE / f"metro_calls_{day:%Y%m%d}.parquet"
    if not path.exists():
        with ProcessPoolExecutor(4) as pool:
            rows = [r for x in pool.map(partial(calls_in, routes()), realtime.sources(day)) for r in x]
        CACHE.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(rows, columns=["now", "line", "trip", "sid", "t"]).to_parquet(path)
    d = pd.read_parquet(path)
    midnight = pd.Timestamp(day, tz="Europe/Paris")
    for c in ("now", "t"):
        d[c] = (pd.to_datetime(d[c], utc=True, format="ISO8601") - midnight).dt.total_seconds()
    return d


def passages(d: pd.DataFrame) -> pd.DataFrame:
    k = ["line", "trip", "sid"]
    d = d.sort_values([*k, "now"])
    g = d.groupby(k)
    d["run"] = ((g.t.diff() > 240) & (g.t.shift() < g.now.shift() + 150)).groupby([d[c] for c in k]).cumsum()
    o = d.groupby([*k, "run"]).agg(a=("t", "last"), seen=("now", "last")).reset_index()
    o["lead"] = o.a - o.seen
    return o[o.lead <= 300].sort_values(["line", "sid", "a"])  # longer: it left the feed long before it was due


def timetable(day: dt.date) -> pd.DataFrame:
    import duckdb

    path = CACHE / f"timetable_metro_{day:%Y%m%d}.parquet"
    if not path.exists():
        folder = CACHE / "gtfs"
        with zipfile.ZipFile(SOURCES["gtfs"].path) as z:
            for f in ("calendar", "calendar_dates", "trips", "routes", "stop_times", "stops"):
                z.extract(f"{f}.txt", folder)
        r = lambda f: f"read_csv('{folder}/{f}.txt', all_varchar=true)"
        s = lambda c: "+".join(f"split_part({c},':',{i})::int*{m}" for i, m in ((1, 3600), (2, 60), (3, 1)))
        ex = f"select service_id from {r('calendar_dates')} where date='{day:%Y%m%d}' and exception_type="
        con = duckdb.connect()
        con.execute("set memory_limit='4GB'")
        con.execute(f"""copy (with s as ((select service_id from {r('calendar')} where {day:%A}='1'
            and '{day:%Y%m%d}' between start_date and end_date except {ex}'2') union {ex}'1')
            select route_short_name line, trip_id trip, replace(stop_id,'IDFM:','') sid, stop_name stop,
            stop_sequence::int seq, {s('arrival_time')} a, {s('departure_time')} dp from {r('trips')} t
            join s using(service_id) join {r('routes')} r using(route_id) join {r('stop_times')} x using(trip_id)
            join {r('stops')} p using(stop_id) where route_type='1') to '{path}' (format parquet)""")
        for f in folder.iterdir():
            f.unlink()
        folder.rmdir()
    t = pd.read_parquet(path)
    return t.assign(a=t[["a", "dp"]].mean(axis=1))
