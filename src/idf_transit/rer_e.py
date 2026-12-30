"""The RER E to Mantes-la-Jolie (28 February 2027), in the networks from 2027 on (ticket #73, NOTES.md RE1).

The published timetable stops before the opening. The change is made on the trains of the map's day, from
corrections/rer_e_2027.csv (IDFM's plan for 2027, scripts/rer_e_sources.py) and today's line J:

- RER E trains between Chelles and Nanterre-La-Folie are lengthened to Mantes-la-Jolie. As many an hour as the plan says,
  those nearest to an even interval, from the first to the last of line J's Mantes trains today. Where the day has too few
  Chelles trains (two an hour in the middle of the day in the school holidays, for four in the plan), the missing Mantes
  train is a copy of the nearest one, in the middle of the gap.
- West of Houilles they run at the times of today's line J trains with the same stops (medians over the feed's days: in the
  holidays most peak trains stop everywhere). Between Nanterre-La-Folie and
  Houilles, where no train carries passengers today, LINK_S (see there).
- Line J's trains between Paris and Mantes-la-Jolie via Poissy are taken out: the RER E replaces them. Its Les Mureaux trains
  stay (three an hour at the peaks in the plan): where the map's day has none (in the 2026 school holidays), those of the
  first weekday in the feed that has them. Its Vernon trains keep their times beyond Mantes and run direct between Mantes and Paris, at the
  time of today's direct trains.

From the 2030 timetable (the 2031 network), six trains an hour at the peaks, in the peak direction: trains of their own
between Mantes-la-Jolie and Rosa Parks, over the sixteen from the east, whose trains then turn at Nanterre-La-Folie. Half of them
make every stop, in place of line J's Les Mureaux trains, which end in 2029. One every ten minutes at
Vernouillet - Verneuil, where both kinds stop. The rest of the day is as in 2027: nothing is published for it.

Only the map's day changes: the feed's other days keep today's trains.
"""

from __future__ import annotations

import datetime as dt
import json
import zipfile
from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import stop_times
from .config import PROCESSED, ROOT, SOURCES

TABLE = ROOT / "corrections" / "rer_e_2027.csv"
E, J = "IDFM:C01729", "IDFM:C01739"
NANTERRE, HOUILLES, MANTES, PARIS = "Nanterre-La-Folie", "Houilles - Carrières-sur-Seine", "Mantes-la-Jolie", "Gare Saint-Lazare"
CHELLES, POISSY, VERNOUILLET, VERNON = "Chelles - Gournay", "Poissy", "Vernouillet - Verneuil", "Vernon - Giverny"
MUREAUX, ROSA_PARKS = "Les Mureaux", "Rosa Parks"
# Nanterre-La-Folie to Houilles, not published. 3.95 km in a straight line: 3.7 to 4.4 min by the run times of today's line J
# and RER E legs against their length (scripts/rer_e_check.py). With DWELL_S at Nanterre, Haussmann to Poissy is
# about 1 min longer than the project's 22 min, and Haussmann to Houilles about 2 min shorter than the 17 min of the press.
LINK_S = 240
DWELL_S = 60  # at Nanterre-La-Folie, no longer the end of the line: line J's stop at Houilles today
PREFIX = "RERE:"
TRACK = PROCESSED / "scenarios" / "rer_e_track-v2.json"  # track()


@dataclass
class Change:
    drop: set[str]  # trips taken out, the changed ones included
    trips: list[dict]
    stop_times: list[dict]
    shapes: list[dict]


def seconds(s: pd.Series) -> pd.Series:
    p = s.str.split(":", expand=True).astype(int)
    return p[0] * 3600 + p[1] * 60 + p[2]


def hms(t: float) -> str:
    t = int(round(t))
    return f"{t // 3600:02d}:{t // 60 % 60:02d}:{t % 60:02d}"


def plan(timetable: int = 2027) -> pd.DataFrame:
    """The table for a timetable (2027 or 2030), a row per kind of train and direction: ``stops`` in the direction of travel, ``start`` and ``end`` of its
    hours at Houilles in seconds (off-peak: none, the rest of the day)."""
    t = pd.read_csv(TABLE, dtype=str, keep_default_na=False)
    t = t[t.timetable == str(timetable)].reset_index(drop=True)
    t["n"] = t.trains_per_hour.astype(int)
    t["inbound"] = t.direction == "to Paris"
    t["stops"] = [x.split(" > ") if i else x.split(" > ")[::-1] for x, i in zip(t.stops_west_to_east, t.inbound)]
    hours = t.hours_at_houilles.str.extract(r"(\d+):(\d+)-(\d+):(\d+)").astype(float)
    t["start"], t["end"] = hours[0] * 3600 + hours[1] * 60, hours[2] * 3600 + hours[3] * 60
    return t


def trains(z: zipfile.ZipFile) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Lines E and J on every day of the feed: trips (``day``: on the map's day. ``next``: the first weekday from the map's
    day they run on, as a number of days, none past a month), and their stop times with ``a`` and ``d`` in seconds and
    the stops' names."""
    from . import full_timetable as ft

    rd = lambda n, **k: pd.read_csv(z.open(n), dtype=str, **k)
    cal, dates = rd("calendar.txt"), rd("calendar_dates.txt")
    runs: dict[str, int] = {}
    for n in range(31):
        if (ft.DAY + dt.timedelta(n)).weekday() < 5:
            for sid in ft.services(cal, dates, ft.DAY + dt.timedelta(n)):
                runs.setdefault(sid, n)
    trips = rd("trips.txt")
    trips = trips[trips.route_id.isin([E, J])]
    trips = trips.assign(next=trips.service_id.map(runs))
    trips = trips.assign(day=trips.next == 0)
    ids = set(trips.trip_id)
    (trip, of), = stop_times.columns(z, "trip_id")
    st = stop_times.rows(z, np.array([t in ids for t in of], bool)[trip])
    st = st.assign(seq=st.stop_sequence.astype(int), a=seconds(st.arrival_time), d=seconds(st.departure_time))
    names = rd("stops.txt", usecols=["stop_id", "stop_name"]).set_index("stop_id").stop_name
    st["name"] = st.stop_id.map(names)
    return trips, st.sort_values(["trip_id", "seq"])


def profile(j: pd.DataFrame, stops: list[str], inbound: bool) -> pd.DataFrame:
    """Median times of the trains ``j`` over a run of exactly ``stops`` (line J's between Mantes and Houilles): ``a`` and ``d`` at
    each stop, in seconds from the departure from the first, or with ``inbound`` before the arrival at the last."""
    names = j.name.to_numpy()
    n, trip = len(stops), j.trip_id.to_numpy()
    # rows where a run of exactly these stops, one after the other in the same trip, begins
    hit = np.ones(len(j) - n + 1, bool)
    for i, stop in enumerate(stops):
        hit &= (names[i : i + len(hit)] == stop) & (trip[i : i + len(hit)] == trip[: len(hit)])
    at = np.flatnonzero(hit)[:, None] + np.arange(n)
    a, d = j.a.to_numpy()[at], j.d.to_numpy()[at]
    if not len(at):
        raise ValueError(f"no train with these stops today: {stops}")
    zero = a[:, -1:] if inbound else d[:, :1]
    out = pd.DataFrame({"a": np.median(a - zero, axis=0).round(), "d": np.median(d - zero, axis=0).round()})
    ids = j.drop_duplicates("name").set_index("name").stop_id
    return out.assign(name=stops, stop_id=[ids[s] for s in stops], trains=len(at))


def choose(times: pd.Series, start: float, end: float, every: float) -> list[tuple[str, float]]:
    """One train every ``every`` seconds from ``start`` to ``end``: (trip, its time). The trips of ``times`` nearest to an even
    interval, each taken once, none further from its time than half the interval. A time without a trip gets a copy of
    the nearest one, in the middle of the gap it falls in where that is longer than the interval."""
    here = times[(times >= start) & (times < end)].sort_values()
    left, out, missing = here, [], []
    for t in np.arange(start + every / 2, end, every):
        gap = (left - t).abs()
        if len(left) and gap.min() <= every / 2:
            out.append((gap.idxmin(), float(left[gap.idxmin()])))
            left = left.drop(gap.idxmin())
        else:
            missing.append(t)
    at = np.array([start, *(t for _, t in out), end])
    for t in missing:  # in the middle of the gap it falls in
        i = int(np.clip(np.searchsorted(at, t) - 1, 0, len(at) - 2))
        if len(here) and at[i + 1] - at[i] > every:
            t = (at[i] + at[i + 1]) / 2
            out.append(((here - t).abs().idxmin(), t))
            at = np.sort(np.append(at, t))
    return sorted(out, key=lambda x: x[1])


def build(z: zipfile.ZipFile, timetable: int = 2027) -> Change:
    trips, st = trains(z)
    st["route"] = st.trip_id.map(trips.set_index("trip_id").route_id)
    every_j, every_e, all_trips = st[st.route == J], st[st.route == E], trips  # every day's: the run times
    st = st[st.trip_id.isin(set(trips.trip_id[trips.day]))]
    trips = trips[trips.day].drop(columns=["day", "next"])
    j, e = st[st.route == J], st[st.route == E]
    seqs = j.groupby("trip_id", sort=False).name.agg(list)
    west = seqs[seqs.map(lambda s: VERNOUILLET in s and MANTES in s)]  # line J's Mantes trains via Poissy
    vernon = west[west.map(lambda s: VERNON in s)]
    replaced = west.drop(vernon.index)
    ends = e.groupby("trip_id", sort=False).name.agg(["first", "last"])
    by_trip = {t: g for t, g in e.groupby("trip_id", sort=False)}
    row = trips.set_index("trip_id")
    out = Change(set(replaced.index) | set(vernon.index), [], [], [])
    shapes = _Shapes(z, trips, st)
    copies = overlay = 0

    def add(old: str, stops: list[tuple[str, float, float]], shape: str | None, copy: str = "") -> None:
        new = PREFIX + copy + old
        out.trips.append(row.loc[old].dropna().to_dict() | {"trip_id": new, "shape_id": shape or ""})
        for i, (sid, a, d) in enumerate(stops):
            out.stop_times.append(dict(trip_id=new, arrival_time=hms(a), departure_time=hms(d), stop_id=sid, stop_sequence=str(i),
                                       pickup_type="0", drop_off_type="0"))

    p = plan(timetable)
    dwell = _dwell(every_j)
    for inbound in (True, False):
        # today's hours of line J's Mantes trains at Houilles, and the RER E's Chelles trains by their time at Houilles
        at = j[j.trip_id.isin(west.index) & (j.name == HOUILLES)]
        at = at[at.trip_id.map(lambda t: seqs[t].index(MANTES) < seqs[t].index(HOUILLES)) == inbound]
        first, last = at.a.min(), at.a.max()
        q = ends[(ends["first"] == NANTERRE) & (ends["last"] == CHELLES)] if inbound else ends[(ends["first"] == CHELLES) & (ends["last"] == NANTERRE)]
        times = pd.Series({t: by_trip[t].d.iloc[0] - DWELL_S - LINK_S if inbound else by_trip[t].a.iloc[-1] + DWELL_S + LINK_S for t in q.index})
        kinds = p[p.inbound == inbound]
        busy = kinds[kinds.train != "off-peak"].sort_values("start")
        off = kinds[kinds.train == "off-peak"].iloc[0]
        spans, t0 = [], first - 1800  # half an hour of margin: the first and the last interval
        for start, end in busy[["start", "end"]].drop_duplicates().itertuples(index=False):
            here = list(busy[busy.start == start].itertuples())
            spans += [(t0, start, off), (start, end, here[0] if len(here) == 1 else here)]
            t0 = end
        spans.append((t0, last + 1800, off))
        for start, end, kind in spans:
            if isinstance(kind, list):
                like = min(times.index, key=lambda t: abs(times[t] - (start + end) / 2))  # its trip and shape
                for stops in _overlay(every_e, every_j, kind, start, end, inbound, dwell):
                    overlay += 1
                    add(like, stops, shapes.lengthened(like, kind[-1].stops, inbound, ROSA_PARKS), f"W{overlay}:")
                continue
            prof = profile(every_j, kind.stops, inbound)
            for t, h in choose(times, start, end, 3600 / kind.n):
                g, shift = by_trip[t], h - times[t]  # a copy: moved to its own time
                own = [[s, a + shift, d + shift] for s, a, d in zip(g.stop_id, g.a, g.d)]
                if inbound:  # h: leaves Houilles for Nanterre
                    tail = [(s, h - dwell + a, h - dwell + d) for s, a, d in zip(prof.stop_id, prof.a, prof.d)]
                    tail[-1] = (tail[-1][0], h - dwell, h)
                    own[0][1] = own[0][2] - DWELL_S
                    stops = tail + own
                else:  # h: arrives at Houilles from Nanterre
                    tail = [(s, h + dwell + a, h + dwell + d) for s, a, d in zip(prof.stop_id, prof.a, prof.d)]
                    tail[0] = (tail[0][0], h, h + dwell)
                    own[-1][2] = own[-1][1] + DWELL_S
                    stops = own + tail
                copies += shift != 0
                out.drop |= {t} if shift == 0 else set()
                add(t, stops, shapes.lengthened(t, kind.stops, inbound), f"{copies}:" if shift else "")

    direct = {i: _direct(every_j, i) for i in (True, False)}
    for t in vernon.index:
        g = j[j.trip_id == t]
        names, m = g.name.tolist(), g.name.tolist().index(MANTES)
        stops = list(zip(g.stop_id, g.a, g.d))
        if names[0] == VERNON:  # towards Paris: as today to Mantes, then direct
            arrive = stops[m][2] + direct[True]
            new = stops[: m + 1] + [(stops[-1][0], arrive, arrive)]
        elif names[0] == PARIS:  # from Paris: leaves as today, direct to Mantes, then today's run times
            shift = stops[0][2] + direct[False] - stops[m][1]
            new = [stops[0]] + [(s, a + shift, d + shift) for s, a, d in stops[m:]]
        else:  # starts on the way (Poissy, early): from Mantes on, as today
            new = stops[m:]
        add(t, new, row.shape_id.get(t))
    out.shapes = shapes.rows

    if timetable >= 2030:  # line J's Les Mureaux trains have ended
        out.drop |= set(seqs.index[seqs.map(_mureaux)])
    elif not seqs.map(_mureaux).any():  # the day has none: another weekday's
        every = every_j.groupby("trip_id", sort=False).name.agg(list)
        there = all_trips[all_trips.trip_id.isin(every.index[every.map(_mureaux)])].dropna(subset=["next"])
        there = there[there.next == there.next.min()].drop(columns=["day", "next"]).set_index("trip_id")
        for t, r in there.iterrows():
            g = every_j[every_j.trip_id == t]
            new = f"{PREFIX}J:{t}"
            out.trips.append(r.dropna().to_dict() | {"trip_id": new, "service_id": trips.service_id.iloc[0]})
            out.stop_times += [dict(trip_id=new, arrival_time=hms(a), departure_time=hms(d), stop_id=s, stop_sequence=str(i), pickup_type="0",
                                    drop_off_type="0") for i, (s, a, d) in enumerate(zip(g.stop_id, g.a, g.d))]
    return out


def _overlay(e: pd.DataFrame, j: pd.DataFrame, kinds: list, start: float, end: float, inbound: bool, dwell: float):
    """The stops (stop, arrival, departure) of the trains between Mantes and Rosa Parks from ``start`` to ``end``: the ``kinds``
    in turn, evenly spaced at Vernouillet - Verneuil, in the tunnel at the times of today's RER E."""
    names = e[e.trip_id == e.trip_id.iloc[0]].name  # the stations between Nanterre and Rosa Parks, in today's order
    for _, g in e.groupby("trip_id", sort=False):
        names = g.name.tolist()
        if names[0] == NANTERRE and ROSA_PARKS in names:
            names = names[: names.index(ROSA_PARKS) + 1]
            break
    tunnel = profile(e, names if inbound else names[::-1], not inbound)
    west = [profile(j, k.stops, inbound) for k in kinds]
    every = 3600 / sum(k.n for k in kinds)
    mean = np.mean([w.d[w.name == VERNOUILLET].iloc[0] for w in west])
    for i, at in enumerate(np.arange(start + every / 2, end, every)):
        w = west[i % len(west)]
        h = at + mean - w.d[w.name == VERNOUILLET].iloc[0]  # the kinds' own times, even at Vernouillet
        if inbound:  # h: arrives at Houilles, then to Nanterre
            n = h + dwell + LINK_S + DWELL_S  # leaves Nanterre
            branch = [[s, h + a, h + d] for s, a, d in zip(w.stop_id, w.a, w.d)]
            branch[-1][2] = h + dwell
            middle = [[s, n + a, n + d] for s, a, d in zip(tunnel.stop_id, tunnel.a, tunnel.d)]
            middle[0][1] = n - DWELL_S
            yield branch + middle
        else:  # h: leaves Houilles for Mantes
            n = h - dwell - LINK_S - DWELL_S  # arrives at Nanterre
            branch = [[s, h + a, h + d] for s, a, d in zip(w.stop_id, w.a, w.d)]
            branch[0][1] = h - dwell
            middle = [[s, n + a, n + d] for s, a, d in zip(tunnel.stop_id, tunnel.a, tunnel.d)]
            middle[-1][2] = n + DWELL_S
            yield middle + branch


def _mureaux(names: list[str]) -> bool:
    return {names[0], names[-1]} == {MUREAUX, PARIS}


def _dwell(j: pd.DataFrame) -> float:
    """Line J's stop at Houilles."""
    g = j[(j.name == HOUILLES) & (j.d > j.a)]
    return float((g.d - g.a).median())


def _direct(j: pd.DataFrame, inbound: bool) -> float:
    """Mantes to Paris (or back) without a stop: the median of line J's direct trains."""
    a, b = (MANTES, PARIS) if inbound else (PARIS, MANTES)
    then = j.groupby("trip_id", sort=False)[["name", "a"]].shift(-1)
    return float((then.a - j.d)[(j.name == a) & (then.name == b)].median())


def track() -> dict:
    """For drawing only: ``link``, the railway from Nanterre-La-Folie to Houilles in OpenStreetMap (the shortest path along
    its tracks, (lon, lat) points), its length ``metres``, and the position of the stations used (``at``). Read once from the
    OSM extract, then from TRACK."""
    if TRACK.exists():
        return json.loads(TRACK.read_text())
    import osmium

    from .gpe_tracks import Graph

    with zipfile.ZipFile(SOURCES["gtfs"].path) as z:
        s = pd.read_csv(z.open("stops.txt"), dtype=str).drop_duplicates("stop_name").set_index("stop_name")
    at = {n: [float(s.stop_lon[n]), float(s.stop_lat[n])] for n in (NANTERRE, HOUILLES, POISSY, MANTES, ROSA_PARKS)}
    (x0, y0), (x1, y1) = at[HOUILLES], at[NANTERRE]
    lines, ids = [], []
    ways = osmium.FileProcessor(str(SOURCES["osm"].path)).with_locations().with_filter(osmium.filter.KeyFilter("railway"))
    for w in ways:
        if w.is_way() and w.tags.get("railway") in ("rail", "construction"):
            try:
                pts = [(n.lon, n.lat) for n in w.nodes]
            except osmium.InvalidLocationError:
                continue
            if any(x0 - 0.02 < x < x1 + 0.02 and y1 - 0.02 < y < y0 + 0.02 for x, y in pts):
                lines.append(pts)
                ids.append([n.ref for n in w.nodes])
    found = Graph(lines, ids).path(at[NANTERRE], at[HOUILLES])
    if found is None:
        raise ValueError("no railway between Nanterre-La-Folie and Houilles in the OSM extract")
    out = {"link": [list(map(float, p)) for p in found[0]], "metres": round(found[1]), "at": at}
    TRACK.parent.mkdir(parents=True, exist_ok=True)
    TRACK.write_text(json.dumps(out))
    return out


def _nearest(points: np.ndarray, at) -> int:
    return int(np.hypot(*((points - np.asarray(at)) * [0.66, 1]).T).argmin())


def map_line(shapes):
    """The whole line as the map draws it, Chelles to Mantes-la-Jolie: a row of ``shapes`` (layers.load_line_shapes), the
    RER E's longest shape that ends at Nanterre-La-Folie, the link, and line J's shape from Houilles."""
    import shapely

    t = track()
    lines = [(r.name, np.array(r.geometry.coords)) for r in shapes.itertuples() if r.name in "EJ" and r.geometry.geom_type == "LineString"]
    near = lambda pts, n, m=0.003: np.hypot(*((pts - t["at"][n]) * [0.66, 1]).T).min() < m
    own = max((p for n, p in lines if n == "E" and near(p[[0, -1]], NANTERRE)), key=lambda p: shapely.LineString(p).length)
    west = max((p for n, p in lines if n == "J" and all(near(p, s) for s in (HOUILLES, POISSY, MANTES))),
               key=lambda p: -shapely.LineString(p).length)
    own = own if near(own[-1:], NANTERRE) else own[::-1]
    i, k = _nearest(west, t["at"][HOUILLES]), _nearest(west, t["at"][MANTES])
    west = west[i : k + 1] if i < k else west[k : i + 1][::-1]
    row = shapes[(shapes.name == "E")].iloc[[0]].copy()
    row["geometry"] = [shapely.LineString(np.vstack([own, t["link"], west]))]
    return row


class _Shapes:
    """The lengthened trains' shapes: the RER E train's own, the railway to Houilles (track), and line J's from there."""

    def __init__(self, z: zipfile.ZipFile, trips: pd.DataFrame, st: pd.DataFrame):
        self.shape_of = trips.set_index("trip_id").shape_id
        sh = pd.read_csv(z.open("shapes.txt"), dtype=str)
        sh = sh[sh.shape_id.isin(set(self.shape_of.dropna()))]
        sh["n"] = sh.shape_pt_sequence.astype(int)
        self.points = {k: g.sort_values("n")[["shape_pt_lat", "shape_pt_lon"]].astype(float).to_numpy() for k, g in sh.groupby("shape_id")}
        t = track()
        self.link, self.houilles, self.east = np.array(t["link"])[:, ::-1], np.array(t["at"][HOUILLES]), t["at"]
        self.of_stops = {}
        for t, g in st[st.route == J].groupby("trip_id", sort=False):
            self.of_stops.setdefault(tuple(x for x in g.name if x != PARIS), t)
        self.rows, self.made = [], {}

    def lengthened(self, trip: str, stops: list[str], inbound: bool, east: str = "") -> str | None:
        """The name of the shape of ``trip`` lengthened to Mantes with ``stops`` (from the station ``east``, not its own end)."""
        e, j = self.shape_of.get(trip), self.shape_of.get(self.of_stops.get(tuple(stops)))
        if e not in self.points or j not in self.points:
            return None
        key = (e, j, east)
        if key not in self.made:
            self.made[key] = name = f"{PREFIX}{len(self.made)}"
            own, west = self.points[e], self.points[j]
            if east:
                i = _nearest(own[:, ::-1], self.east[east])
                own = own[: i + 1] if inbound else own[i:]
            cut = _nearest(west[:, ::-1], self.houilles)
            pts = np.vstack([west[: cut + 1], self.link[::-1], own] if inbound else [own, self.link, west[cut:]])
            self.rows += [dict(shape_id=name, shape_pt_lat=f"{a:.6f}", shape_pt_lon=f"{b:.6f}", shape_pt_sequence=str(i)) for i, (a, b) in enumerate(pts)]
        return self.made[key]
