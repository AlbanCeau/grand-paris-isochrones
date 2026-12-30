"""Stations opened on the tracks of existing lines beside a Grand Paris Express station, in the networks from their opening on (NOTES.md
2026-12-30): the RER E and line P at Villiers - Champigny - Bry.

corrections/new_stops.csv says which lines stop, the year it opens and the time a train loses, each value with its quote
(scripts/new_stop_sources.py). On the map's day, every train of these lines whose track passes the station stops there:

- The platform is on the lines' own track in OpenStreetMap, the nearest to the Grand Paris Express station's point, as long as
  their longest train (station_platforms). It is the lines' one stop, as at Chelles or Tournan.
- Without the stop, a train would pass it at the time its distance along its track gives between its stops before and after. The
  time lost is added around that: half before the stop's DWELL (the stops of the same trains within NEAR_KM), half after.
- The times on the Paris side don't move. A train to Paris leaves the stations before the new one earlier, a train from Paris
  reaches those after it later: the RER E's trains keep their place in the tunnel.

The way in and the change with the new line are scenarios.build_feed's, as at an existing line's platform.
"""

from __future__ import annotations

import zipfile
from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import stop_times
from .config import ROOT
from .rer_e import Change, hms, seconds

TABLE = ROOT / "corrections" / "new_stops.csv"
PREFIX = "NEW:"
RAIL = "2"
PASS_M = 100.0  # a train passes the station if its track is this close to the platform
NEAR_KM = 3.0
PARIS = (48.8530, 2.3499)  # the parvis of Notre-Dame, the roads' kilometre zero: which way a train goes


@dataclass(frozen=True)
class NewStop:
    code: str  # the Grand Paris Express station it is beside (SGP's code)
    lines: tuple[str, ...]
    opens: int
    extra_s: int  # lost by a train that stops

    @property
    def stop_id(self) -> str:
        return PREFIX + self.code


def table() -> list[NewStop]:
    t = pd.read_csv(TABLE, dtype=str).pivot(index="station_code", columns="fact", values="value")
    return [NewStop(r.Index, tuple(r.lines.split()), int(r.opens), int(r.extra_s)) for r in t.itertuples()]


def opened(year: int) -> list[NewStop]:
    return [s for s in table() if s.opens <= year]


def platform(s: NewStop, lat: float, lon: float) -> dict:
    """The generated platform (as station_platforms.generated's) beside the station at ``lat``, ``lon``. In it, ``lat`` and ``lon``:
    its middle, the stop's place."""
    from .station_platforms import BRIDGE_M, FLIGHT_M, Tracks, lengths, raised_share

    length = max(lengths()[x] for x in s.lines)
    p = Tracks().platform(lon, lat, "rail", length, lines=sorted(s.lines), strict=True)
    if p is None:
        raise ValueError(f"corrections/new_stops.csv: no track of {' or '.join(s.lines)} beside {s.code}")
    k = np.cos(np.radians(lat))
    pts = np.array(p["line"]) * [k, 1]
    a, v = pts[:-1], np.diff(pts, axis=0)
    u = np.clip(((np.array([lon * k, lat]) - a) * v).sum(1) / np.maximum((v ** 2).sum(1), 1e-18), 0, 1)
    x, y = min(a + v * u[:, None], key=lambda q: np.hypot(q[0] - lon * k, q[1] - lat))
    up, _ = raised_share(p["tags"])
    return {"line": p["line"], "length": length, "lines": sorted(s.lines), "lat": round(float(y), 6), "lon": round(float(x / k), 6),
            "depth": -BRIDGE_M if 2 * up >= len(p["tags"]) > 0 else FLIGHT_M}  # none published: depth.access_depths' rule


def _along(shape: np.ndarray, lat: float, lon: float) -> tuple[float, float]:
    """(metres along a (lat, lon) shape, metres from it) of a point's nearest place on it."""
    k = 111_195 * np.array([1.0, np.cos(np.radians(lat))])
    p = (shape - [lat, lon]) * k
    a, v = p[:-1], np.diff(p, axis=0)
    long = np.hypot(*v.T)
    u = np.clip(-(a * v).sum(1) / np.maximum(long ** 2, 1e-9), 0, 1)
    off = np.hypot(*(a + v * u[:, None]).T)
    i = int(off.argmin())
    return float(long[:i].sum() + u[i] * long[i]), float(off[i])


def with_stop(g: pd.DataFrame, at: list[float], here: float, stop_id: str, extra: int, dwell: float, inbound: bool) -> list[tuple[str, float, float]]:
    """A train's stops (stop, arrival, departure) with the new one. ``g``: its stops in order, ``a`` and ``d`` in seconds. ``at``: their
    metres along its track, ``here``: the new one's."""
    i = next(n for n in range(len(at) - 1) if at[n] <= here < at[n + 1])
    a, d = g.a.to_numpy(float), g.d.to_numpy(float)
    passes = d[i] + (here - at[i]) / (at[i + 1] - at[i]) * (a[i + 1] - d[i])
    arrives = passes + (extra - dwell) / 2
    shift = -extra if inbound else 0  # to Paris, what comes after the new stop is what stays
    stops = list(zip(g.stop_id, a, d))
    return ([(s, x + shift, y + shift) for s, x, y in stops[: i + 1]] + [(stop_id, arrives + shift, arrives + dwell + shift)]
            + [(s, x + shift + extra, y + shift + extra) for s, x, y in stops[i + 1 :]])


def _day_trains(z: zipfile.ZipFile, lines: set[str]) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """The rail trips of some lines on the map's day (``line``), their stop times (``a``, ``d`` in seconds) and the stops' places."""
    from . import full_timetable as ft

    rd = lambda n, **k: pd.read_csv(z.open(n), dtype=str, **k)  # noqa: E731
    routes = rd("routes.txt")
    routes = routes[routes.route_short_name.isin(lines) & (routes.route_type == RAIL)].set_index("route_id").route_short_name
    trips = rd("trips.txt")
    trips = trips[trips.route_id.isin(routes.index) & trips.service_id.isin(ft.services(rd("calendar.txt"), rd("calendar_dates.txt"), ft.DAY))]
    ids = set(trips.trip_id)
    (trip, of), = stop_times.columns(z, "trip_id")
    st = stop_times.rows(z, np.array([t in ids for t in of], bool)[trip])
    st = st.assign(seq=st.stop_sequence.astype(int), a=seconds(st.arrival_time), d=seconds(st.departure_time)).sort_values(["trip_id", "seq"])
    places = rd("stops.txt", usecols=["stop_id", "stop_lat", "stop_lon"]).drop_duplicates("stop_id").set_index("stop_id")
    return trips.assign(line=trips.route_id.map(routes)), st, places[["stop_lat", "stop_lon"]].astype(float)  # in this order, whatever the file's


def _km(lat, lon, to) -> np.ndarray:
    return np.hypot((np.asarray(lat) - to[0]) * 111.195, (np.asarray(lon) - to[1]) * 111.195 * np.cos(np.radians(to[0])))


def build(z: zipfile.ZipFile, s: NewStop, lat: float, lon: float) -> Change:
    """The trains of the corrected feed ``z`` that take the new stop at ``lat``, ``lon``, each under a new name in place of its own."""
    trips, st, places = _day_trains(z, set(s.lines))
    shapes = pd.read_csv(z.open("shapes.txt"), dtype=str)
    shapes = shapes[shapes.shape_id.isin(set(trips.shape_id.dropna()))].assign(n=lambda d: d.shape_pt_sequence.astype(int)).sort_values("n")
    line_of = {k: g[["shape_pt_lat", "shape_pt_lon"]].astype(float).to_numpy() for k, g in shapes.groupby("shape_id")}
    here = {k: _along(p, lat, lon) for k, p in line_of.items()}
    passing = trips[trips.shape_id.map(lambda x: x in here and here[x][1] <= PASS_M)]
    st = st[st.trip_id.isin(set(passing.trip_id))]
    p = places.loc[st.stop_id]
    near = _km(p.stop_lat, p.stop_lon, (lat, lon)) <= NEAR_KM
    waits = (st.d - st.a)[near & (st.d > st.a).to_numpy()]
    dwell = float(waits.median()) if len(waits) else 0.0
    row, line = passing.set_index("trip_id").drop(columns="line"), passing.set_index("trip_id").line
    along: dict[tuple[str, str], float] = {}
    out = Change(set(), [], [], [])
    for t, g in st.groupby("trip_id", sort=False):
        shape = row.shape_id[t]
        for x in g.stop_id:
            if (shape, x) not in along:
                along[shape, x] = _along(line_of[shape], *places.loc[x])[0]
        at = [along[shape, x] for x in g.stop_id]
        if not at[0] < here[shape][0] < at[-1]:
            continue  # it starts or ends before the station
        first, last = (_km(*places.loc[g.stop_id.iloc[i]], PARIS) for i in (0, -1))
        out.drop.add(t)
        out.trips.append(row.loc[t].dropna().to_dict() | {"trip_id": PREFIX + t})
        out.stop_times += [dict(trip_id=PREFIX + t, arrival_time=hms(a), departure_time=hms(d), stop_id=x, stop_sequence=str(i), pickup_type="0",
                                drop_off_type="0")
                           for i, (x, a, d) in enumerate(with_stop(g, at, here[shape][0], s.stop_id, s.extra_s, dwell, bool(last < first)))]
    if missing := set(s.lines) - {line[t] for t in out.drop}:
        raise ValueError(f"no train of {sorted(missing)} takes the new stop at {s.code}")
    return out

