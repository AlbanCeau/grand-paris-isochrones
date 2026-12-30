"""Small networks made to be hard, answered once by stock R5 and compared with every path of our engine (ticket #83).

A case is a folder: ``streets.osm.pbf``, ``feed.zip`` and ``case.json`` (the points, the requests). R5 builds one in about
a second in a 2 GB heap (scripts/make_parity_reference.py), and its answers at each stage are kept in ``r5.npz``: streets,
timetable, stops linked, transfers, points linked, egress table, access, seconds at the stops, minutes at the points.
``check`` compares ours with them without Java, through the bundle a real network goes through (``bundle.Bundle``).

The networks are drawn by ``draw`` from a seed. What they hold on purpose is listed there. The inputs are stored, not
only the seed: a change to this file does not move the reference.
"""

from __future__ import annotations

import datetime as dt
import io
import json
import math
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .config import ROOT, UNREACHED

CASES = ROOT / "tests" / "data" / "parity"
DAY = dt.date(2026, 12, 22)  # a Tuesday, the requests' first date
ORIGIN = [48.85, 2.35]  # of the network being drawn (draw: elsewhere for some)
M_LAT = 111_194.0  # metres per degree of latitude, near enough to place things


def _ll(x: float, y: float) -> tuple[float, float]:
    """(lat, lon) of a point x m east and y m north of the origin."""
    return ORIGIN[0] + y / M_LAT, ORIGIN[1] + x / (M_LAT * math.cos(math.radians(ORIGIN[0])))


def _xy(lat: float, lon: float) -> tuple[float, float]:
    return (lon - ORIGIN[1]) * M_LAT * math.cos(math.radians(ORIGIN[0])), (lat - ORIGIN[0]) * M_LAT


# --------------------------------------------------------------------------- #
# Writing the inputs
# --------------------------------------------------------------------------- #
class Streets:
    """An OSM extract being drawn: nodes and ways, in metres."""

    def __init__(self):
        self.nodes: dict[int, tuple[float, float, dict]] = {}
        self.ways: list[tuple[list[int], dict]] = []
        self._next = 1000

    def node(self, x: float, y: float, **tags) -> int:
        self._next += 1
        i = self._next if self._next % 7 else self._next + 6_000_000_000  # ids beyond 32 bits too
        self.nodes[i] = (x, y, tags)
        return i

    def way(self, refs: list[int], **tags) -> None:
        self.ways.append((refs, {k.replace("__", ":"): v for k, v in tags.items()}))

    def write(self, path: Path) -> None:
        import osmium

        path.unlink(missing_ok=True)
        with osmium.SimpleWriter(str(path)) as w:
            for i in sorted(self.nodes):
                x, y, tags = self.nodes[i]
                lat, lon = _ll(x, y)
                w.add_node(osmium.osm.mutable.Node(id=i, version=1, location=(round(lon, 7), round(lat, 7)), tags=tags))
            for k, (refs, tags) in enumerate(self.ways):
                w.add_way(osmium.osm.mutable.Way(id=100 + k, version=1, nodes=refs, tags=tags))


def write_feed(path: Path, tables: dict[str, list[dict]]) -> None:
    """A GTFS zip, the same bytes for the same tables (fixed file times)."""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, rows in tables.items():
            cols = list(dict.fromkeys(c for r in rows for c in r))
            buf = io.StringIO()
            buf.write(",".join(cols) + "\n")
            for r in rows:
                buf.write(",".join(str(r.get(c, "")) for c in cols) + "\n")
            z.writestr(zipfile.ZipInfo(f"{name}.txt", (2026, 1, 1, 0, 0, 0)), buf.getvalue().encode(),
                       zipfile.ZIP_DEFLATED)


def hms(s: int) -> str:
    return f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}"


@dataclass
class Request:
    """One search setting, asked from several of the case's points."""

    origins: list[int]
    date: str = DAY.isoformat()
    time_s: int = 8 * 3600
    window_min: int = 60
    max_trip_min: int = 120
    max_walk_min: int = 60
    max_rides: int = 8
    speed_kmh: float = 3.6
    percentiles: list[int] = field(default_factory=lambda: [50])
    modes: list[str] = field(default_factory=lambda: ["TRANSIT"])


# --------------------------------------------------------------------------- #
# Drawing a network
# --------------------------------------------------------------------------- #
WALK_TAGS = [dict(highway="residential")] * 6 + [
    dict(highway="footway"), dict(highway="steps"), dict(highway="pedestrian"), dict(highway="path"),
    dict(highway="service", access="private"), dict(highway="tertiary", oneway="yes"),
    dict(highway="residential", oneway="-1"), dict(highway="footway", tunnel="yes"),
    dict(highway="footway", covered="yes"), dict(highway="trunk", foot="no", sidewalk="Both"),
    dict(highway="cycleway", foot="designated"), dict(highway="track", foot="Yes;no"),
    dict(highway="footway", oneway__foot="yes"), dict(highway="footway", oneway__foot="-1"),
    dict(railway="platform"), dict(public_transport="platform"), dict(highway="road", junction="roundabout"),
    dict(highway="secondary", access="no", foot="permissive"), dict(highway="secondary_link", foot="customers"),
    dict(highway="unclassified", foot="opposite"), dict(highway="nonsense")]
NO_WALK_TAGS = [dict(highway="motorway"), dict(highway="motorway_link"), dict(highway="primary", foot="no"),
                dict(highway="residential", access="no"), dict(highway="construction"),
                dict(highway="residential", construction="minor"), dict(highway="raceway"), dict(building="yes"),
                dict(railway="platform", usage="tourism"), dict(highway="footway", foot="use_sidepath")]


def _town(rng, st: Streets, x0: float, y0: float, nx: int, ny: int, plain: bool = False) -> list[list[int]]:
    """A crooked grid of streets, one way per row and column (cut in two at times): most walkable."""
    xs = x0 + np.cumsum(rng.integers(25, 230, nx))
    ys = y0 + np.cumsum(rng.integers(25, 230, ny))
    ids = [[st.node(x + rng.normal(0, 6), y + rng.normal(0, 6)) for x in xs] for y in ys]
    lines = [row for row in ids] + [[ids[j][i] for j in range(ny)] for i in range(nx)]
    for k, line in enumerate(lines):
        refs = []
        for a, b in zip(line, line[1:]):  # bends between crossings: several segments per edge
            refs.append(a)
            if rng.random() < 0.3:
                (xa, ya, _), (xb, yb, _) = st.nodes[a], st.nodes[b]
                for f in sorted(rng.random(rng.integers(1, 4))):
                    refs.append(st.node(xa + f * (xb - xa) + rng.normal(0, 9), ya + f * (yb - ya) + rng.normal(0, 9)))
        refs.append(line[-1])
        tags = dict(highway="residential") if plain or k < 2 else WALK_TAGS[rng.integers(len(WALK_TAGS))]
        if not plain and k >= 2 and rng.random() < 0.12:
            tags = NO_WALK_TAGS[rng.integers(len(NO_WALK_TAGS))]
        cut = int(rng.integers(1, len(refs))) if rng.random() < 0.3 else 0
        for part in ([refs[:cut + 1], refs[cut:]] if cut else [refs]):
            if len(part) > 1:
                st.way(part, **{k.replace(":", "__"): v for k, v in tags.items()})
    return ids


def _oddities(rng, st: Streets, ids: list[list[int]]) -> None:
    """Closed ways, a node twice in a way, a way of missing nodes, two nodes nearly at one place, a barrier, a dead end."""
    x, y, _ = st.nodes[ids[0][0]]
    a = st.node(x - 40, y - 40)
    b, c = st.node(x - 90, y - 40), st.node(x - 90, y - 95)
    st.way([ids[0][0], a, b, c, a], highway="footway")  # a loop at the end of a dead end
    st.way([b, c, b], highway="path")  # there and back
    x, y, _ = st.nodes[ids[-1][-1]]
    d = st.node(x + 60, y)
    e = st.node(x + 60.03, y)  # 3 cm apart (at one place: ``edge_of_no_length``)
    f = st.node(x + 130, y + 3, barrier="gate", access="no")
    st.way([ids[-1][-1], d, e, f, st.node(x + 180, y)], highway="residential")
    st.way([d, 999_999, e], highway="footway")  # a node the extract doesn't have
    st.way([999_998, 999_997], highway="footway")
    st.way([ids[1][0], ids[1][0], ids[0][0]], highway="footway")  # a node twice in a row
    st.way([ids[1][1]], highway="footway")
    x, y, _ = st.nodes[ids[0][1]]
    g = [st.node(x + r * math.cos(t), y - 70 + r * math.sin(t)) for r, t in ((22, k * math.pi / 4) for k in range(8))]
    st.way([*g, g[0]], highway="service", junction="roundabout")
    st.way([ids[0][1], g[2]], highway="residential", foot="yes")


TAGS = {  # values R5 reads, for the side lanes: each lane a few at random
    "highway": ["residential", "service", "unclassified", "tertiary", "tertiary_link", "secondary", "primary", "trunk", "motorway",
                "living_street", "footway", "path", "cycleway", "steps", "pedestrian", "track", "bridleway", "platform", "road",
                "construction", "proposed", "services", "rest_area", "raceway"],
    "foot": ["yes", "no", "designated", "private", "permissive", "use_sidepath", "destination", "unknown"],
    "access": ["yes", "no", "private", "destination", "customers", "permissive", "delivery"],
    "bicycle": ["yes", "no", "designated", "dismount"], "motor_vehicle": ["yes", "no", "destination"], "vehicle": ["no", "yes"],
    "wheelchair": ["yes", "no", "limited"], "oneway": ["yes", "-1", "no", "true", "reverse"], "oneway:bicycle": ["no", "yes"],
    "cycleway": ["lane", "track", "opposite", "opposite_lane", "opposite_track", "shared_lane", "crossing", "no"],
    "cycleway:left": ["lane", "track", "opposite_lane", "yes"], "cycleway:right": ["lane", "track", "yes", "no"],
    "cycleway:both": ["lane", "no"], "sidewalk": ["both", "left", "right", "none", "no", "yes", "Both"], "footway": ["sidewalk", "crossing"],
    "segregated": ["yes", "no"], "junction": ["roundabout"], "tunnel": ["yes"], "covered": ["yes"], "railway": ["platform"],
    "public_transport": ["platform"], "lanes": ["1", "2", "3", "4", "2;3"], "maxspeed": ["20", "30", "50", "90", "20 mph", "walk"],
    "bicycle:forward": ["yes", "no"], "bicycle:backward": ["yes", "no"], "oneway:foot": ["yes"], "ramp:wheelchair": ["yes"],
    "building": ["yes"], "tourism": ["attraction"], "usage": ["tourism"], "service": ["parking_aisle"]}
NODE_TAGS = [dict(highway="traffic_signals"), dict(highway="crossing"), dict(crossing="traffic_signals"), dict(entrance="yes"),
             dict(entrance="emergency"), dict(access="no"), dict(access="no", foot="yes"), dict(railway="subway_entrance")]


def _side_lanes(rng, st: Streets, start: int, n: int = 420) -> None:
    """A road of its own with ``n`` dead ends of 15 m, each with a few street tags at random (some none: not a street)."""
    x, y, _ = st.nodes[start]
    road = [start]
    for k in range(n):
        road.append(st.node(x - 14.0 * (k + 1), y + rng.normal(0, 1)))
        side = 15 * (1 if k % 2 else -1)
        mid = st.node(x - 14.0 * (k + 1), y + side / 2, **(NODE_TAGS[rng.integers(len(NODE_TAGS))] if k % 4 == 0 else {}))
        keys = [str(t) for t in rng.choice(list(TAGS), int(rng.integers(1, 5)), replace=False)]
        tags = {t: str(rng.choice(TAGS[t])) for t in sorted({"highway", *keys} if rng.random() < 0.9 else keys)}
        st.way([road[-1], mid, st.node(x - 14.0 * (k + 1), y + side)], **{t.replace(":", "__"): v for t, v in sorted(tags.items())})
    st.way(road, highway="residential")


def draw(seed: int) -> tuple[Streets, dict[str, list[dict]], np.ndarray, list[Request]]:
    """A network, its points (lat, lon) and its requests. On purpose, beside the odd tags above:

    - two towns and a chain of hamlets 1.6 km apart, one shuttle per gap: more rides than any limit allows;
    - a street island of under 40 corners (R5 removes it) and one of more (kept), both with stops, others of 39, 40 and 41;
    - stops 2 cm from a corner, within 5 m of one, off the streets, beyond 300 m, beyond 1,600 m, twice at one place;
    - times on whole minutes (arrival + 60 s equal to a departure, again and again) and on odd seconds;
    - trips that overtake, that leave together, that arrive together, loops, a stop twice, one-stop trips, hops of no time;
    - pairs of stops at one place on the same line: which of the two a change goes to is R5's order alone;
    - no boarding, no alighting, times left out (interpolated), times going back (left out), hours past 24;
    - services by calendar, by exception only, removed, ended, not started, rows given twice;
    - points every 2 m along a street, so that some fall exactly on every limit; points off the streets and too far;
    - one network in four far from Paris, south of the equator and west of Greenwich too (R5's distances on the globe);
    - from seed 101 on, some 150 stops in place of 55 (``_widen``).
    """
    ORIGIN[:] = [(-33.45, -70.66), (60.17, 24.94), (6.45, -3.39)][seed // 4 % 3] if seed % 4 == 0 else (48.85, 2.35)
    rng = np.random.default_rng(seed)
    st = Streets()
    a = _town(rng, st, 0, 0, int(rng.integers(6, 9)), int(rng.integers(6, 8)))
    b = _town(rng, st, 2600, -300, 7, 7)
    _oddities(rng, st, a)
    _side_lanes(rng, st, a[3][0])
    # the chain: a road east from the second town, a hamlet of side lanes every 1.6 km
    x, y, _ = st.nodes[b[3][-1]]
    road, hamlets, n_ham = [b[3][-1]], [], int(rng.integers(9, 12))
    for k in range(n_ham):
        cx = x + 1600 * (k + 1)
        for dx in (-60, 0, 60):
            road.append(st.node(cx + dx, y + rng.normal(0, 8)))
            tip = st.node(cx + dx, y + 80 + rng.normal(0, 8))
            st.way([road[-1], tip], highway="residential")
        hamlets.append((cx, y))
    st.way(road, highway="primary")
    if seed % 3:  # the towns joined on foot, or not
        st.way([a[2][-1], b[2][0]], highway="secondary")
    i1 = _town(rng, st, 0, 2200, 6, 6, plain=True)  # 36 corners: removed
    i2 = _town(rng, st, 2600, 2200, 7, 6, plain=True)  # 42: kept
    for k, corners in enumerate((39, 40, 41)):  # R5 removes an island under 40
        lane = [st.node(500 + 30 * n, -900 - 60 * k) for n in range(corners)]
        for two in zip(lane, lane[1:]):
            st.way(list(two), highway="residential")
    tables = _feed(rng, st, a, b, hamlets, i1, i2)
    if seed > 100:
        _widen(rng, st, a, b, tables)
    points = _points(rng, st, a, b, hamlets, i2, tables)
    requests = _requests(rng, len(points))
    if seed > 100:
        requests[4].window_min = 65  # one departure minute more than the GPU takes at once
    return st, tables, points, requests


def _feed(rng, st, a, b, hamlets, i1, i2) -> dict[str, list[dict]]:
    stops: list[dict] = []
    where: dict[str, tuple[float, float]] = {}

    def stop(x, y, i=None, **kw) -> str:
        i = i or f"{'SsÉ9_'[rng.integers(5)]}{len(stops):03d}"
        lat, lon = _ll(x, y)
        where[i] = (x, y)
        stops.append(dict(stop_id=i, stop_name=f"stop {len(stops)}", stop_lat=f"{lat:.7f}", stop_lon=f"{lon:.7f}", **kw))
        return i

    def near(ids, spread) -> str:
        row = ids[rng.integers(len(ids))]
        x, y, _ = st.nodes[row[rng.integers(len(row))]]
        return stop(x + rng.normal(0, spread), y + rng.normal(0, spread))

    ta = [near(a, s) for s in (0.02, 1.5, 3, 3, 25, 40, 40, 60, 90)]
    ta.append(stop(*where[ta[2]]))  # twice at one place: equal transfers
    twins = [near((a, b)[k % 2], 12) for k in range(4)]
    twins += [stop(*where[t]) for t in twins]
    tb = [near(b, s) for s in (0.02, 2, 4, 25, 40, 60, 90)]
    tb.append(stop(where[tb[3]][0] + 0.02, where[tb[3]][1]))
    beyond = stop(1300, max(y for _, y, _ in st.nodes.values()) + 1600.6)  # between 1,600 and 1,601 m from a street
    ham = [[stop(x + rng.normal(0, 40), y + rng.normal(0, 25)) for _ in range(2)] for x, y in hamlets]
    # off the streets, then beyond any: one of these the last in R5's order, as in the region (``stop_without_street``)
    odd = [near(i1, 10), near(i2, 10), near(i2, 30), stop(-500, -420), stop(-900, 900), stop(1500, 6500),
           stop(1500, 6700, "\uff5a999")]
    for i in ("\U0001f689", "\uff21"):  # in Java's order, not that of their code points
        stop(700, 300, i)
    stops.append(dict(stop_id="station", stop_name="", stop_lat=f"{ORIGIN[0] + 0.001:.3f}", stop_lon=f"{ORIGIN[1] + 0.001:.3f}", location_type=1))
    stops.append(dict(stops[3], stop_name="given twice"))  # the later row stays
    order = rng.permutation(len(stops) - 1)
    stops[:-1] = [stops[k] for k in order]

    services = ["week", "sat", "only", "removed", "ended", "later", "twice", "none"]
    cal = lambda i, days, s, e: dict(service_id=i, **dict(zip(  # noqa: E731
        ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"), days)), start_date=s, end_date=e)
    calendar = [cal("week", "1111100", 20261201, 20261231), cal("sat", "0000010", 20261201, 20261231),
                cal("removed", "1111111", 20261201, 20261231), cal("ended", "1111111", 20261201, 20261222),
                cal("later", "1111111", 20261223, 20261231), cal("twice", "0100000", 20261222, 20261222),
                cal("twice", "1111111", 20260101, 20261231), cal("none", "0000000", 20261201, 20261231)]
    dates = [dict(service_id="only", date=20261222, exception_type=1), dict(service_id="removed", date=20261222, exception_type=2),
             dict(service_id="sat", date=20261223, exception_type=1), dict(service_id="week", date=20261224, exception_type=2),
             dict(service_id="only", date=20261223, exception_type=2), dict(service_id="only", date=20261223, exception_type=1),
             dict(service_id="none", date=20261224, exception_type=1)]
    weights = np.array([0.62, 0.06, 0.08, 0.05, 0.05, 0.05, 0.05, 0.04])

    types = [3, 3, 3, 1, 0, 2, 700, 100, 900, 4, 11, 1400]
    routes, trips, times = [], [], []

    def route(kind=None) -> str:
        i = f"R{len(routes):02d}"
        routes.append(dict(route_id=i, agency_id=("A" if len(routes) % 4 else ""), route_short_name=f"{len(routes)}",
                           route_type=types[rng.integers(len(types))] if kind is None else kind))
        return i

    def trip(r, seq, at, legs, dwell=0, service=None, pick=None, drop=None, holes=(), raw=None) -> None:
        i = f"{'tT'[rng.integers(2)]}{len(trips):04d}"
        trips.append(dict(trip_id=i, route_id=r, service_id=service or services[rng.choice(8, p=weights)]))
        t = at
        for k, s in enumerate(seq):
            arr = t
            t += dwell if 0 < k < len(seq) - 1 else 0
            row = dict(trip_id=i, stop_id=s, stop_sequence=k * 5 + 1, arrival_time=hms(arr), departure_time=hms(t),
                       pickup_type=(pick or {}).get(k, ""), drop_off_type=(drop or {}).get(k, ""))
            if k in holes:
                row["arrival_time"] = row["departure_time"] = ""
            elif raw is not None and rng.random() < 0.3:
                row["departure_time" if k else "arrival_time"] = ""  # one of the two missing
            times.append(row)
            if k < len(legs):
                t += legs[k]

    def line(seq, headway, legs, first=5 * 3600, last=29 * 3600, whole=True, kind=None, overtake=0.0, **kw) -> None:
        r = route(kind)
        t = first + int(rng.integers(0, 60)) * 60
        while t < last:
            at = t if whole else t + int(rng.integers(0, 60))
            ls = [int(l) for l in legs]
            if overtake and rng.random() < overtake:  # an express leaving behind an all-stops trip
                ls = [max(30, l // 3) for l in ls]
            if not whole:
                ls = [max(5, l + int(rng.integers(-25, 26))) for l in ls]
            trip(r, seq, at, ls, **kw)
            if rng.random() < 0.08:
                trip(r, seq, at, [l + 60 for l in ls], **kw)  # leaving together
            t += headway * 60

    pickn = lambda pool, n: [str(s) for s in rng.choice(pool, n, replace=False)]  # noqa: E731
    town = ta + tb
    # through the towns and between them
    line([ta[0], ta[4], ta[7], tb[0], tb[4]], 12, [120, 120, 420, 120], overtake=0.35, kind=2)
    line([tb[4], tb[0], ta[7], ta[4], ta[0]], 12, [120, 420, 120, 120], dwell=20, overtake=0.2)
    line([ta[1], tb[1]], 9, [360], service="week")
    line([tb[1], ta[1]], 9, [360], service="week")
    for _ in range(int(rng.integers(5, 8))):
        n = int(rng.integers(2, 7))
        seq = pickn(town, n)
        line(seq, int(rng.integers(11, 45)), rng.integers(1, 6, n - 1) * 60, whole=bool(rng.random() < 0.6),
             dwell=int(rng.choice([0, 0, 30, 60, 90])), overtake=float(rng.choice([0, 0, 0.3])))
    pairs = [t for k in range(4) for t in (twins[k], twins[k + 4])[::1 if k % 2 else -1]]
    line(pairs, 15, [0, 120, 0, 180, 0, 120, 0])  # both of each pair, no time between them
    line(pairs[::-1], 18, [0, 180, 0, 120, 0, 180, 0], dwell=30)
    line([ta[8], beyond, tb[6]], 31, [180, 180])
    # loops: back to the first stop, a stop twice within
    s = pickn(town, 4)
    line([*s, s[0]], 20, [180, 120, 240, 120])
    line([s[1], s[2], s[1], s[3], s[1]], 25, [60, 60, 180, 120], dwell=30)
    # the chain, a shuttle per gap each way, on whole minutes: 60 s to change, met exactly or missed by a second
    chain = [[tb[5], tb[6]], *ham]
    for k in range(len(chain) - 1):
        off = int(rng.integers(0, 3))
        line([chain[k][0], chain[k + 1][0]], 4, [120], first=6 * 3600 + 60 * off, last=23 * 3600, service="week", kind=3)
        line([chain[k + 1][0], chain[k][0]], 6, [120 + int(rng.integers(0, 2))], first=6 * 3600, last=23 * 3600, service="week")
    line([c[1] for c in chain[::2]], 17, [200] * (len(chain[::2]) - 1), service="week", overtake=0.3, dwell=10)
    # islands, stops without a street, no boarding or alighting, holes, trips that can't be used
    line([ta[3], odd[0], odd[1], tb[2]], 14, [240, 240, 240])
    line([odd[3], ta[5], odd[4], odd[2]], 16, [300, 240, 240])
    line([ta[6], odd[5], tb[3]], 19, [240, 240])
    line([odd[6], tb[2]], 21, [240], service="week")
    p = pickn(town, 5)
    line(p, 13, [120] * 4, pick={1: 1, 2: 3, 3: 2}, drop={2: 1, 3: 5, 1: 2})
    line(p, 23, [180] * 4, holes=(1, 2), service="week")
    line(p[::-1], 24, [180] * 4, raw=True, whole=False)
    r = route(3)
    for k, legs in enumerate(([-300, 200], [200, 200], [100, -5])):
        trip(r, p[:3], 8 * 3600 + 600 * k, legs, service="week")  # going back in time: left out
    trip(r, p[:1], 8 * 3600, [], service="week")
    trip(r, p[:3], 8 * 3600 + 500, [60, 60], holes=(0,), service="week")
    trip(r, p[:3], 8 * 3600 + 900, [60, 60], holes=(2,), service="week")
    for text in ("8:15:00", "08:15", "+8:15:00", "08:15:00:", " 08:15:00", "08:15:0x"):  # R5 reads some, drops others
        trip(r, p[:4], 8 * 3600 + 600, [300] * 3, service="week")
        times[-3]["arrival_time"] = times[-3]["departure_time"] = text
    times[-2]["pickup_type"], times[-3]["stop_sequence"] = "+1", "+6"
    trip(r, p[:3], 8 * 3600 + 700, [200, 200], service="week")
    times.append(dict(times[-2], arrival_time=hms(8 * 3600 + 800), departure_time=hms(8 * 3600 + 830)))  # a row given twice
    trip(r, p[:3], 8 * 3600 + 720, [100, 100], service="week")
    times[-2]["departure_time"] = hms(8 * 3600 + 780)  # leaving before it arrives
    for h in range(3):
        trip(r, p[:3], (h * 40) * 60, [240, 300], service="week")  # just past midnight
    shuffled = rng.permutation(len(times))
    return dict(agency=[dict(agency_id="A", agency_name="agency", agency_url="http://a", agency_timezone="Europe/Paris")],
                stops=stops, routes=routes, trips=[trips[k] for k in rng.permutation(len(trips))],
                stop_times=[times[k] for k in shuffled], calendar=calendar, calendar_dates=dates)


def _widen(rng, st: Streets, a, b, tables: dict[str, list[dict]]) -> None:
    """More stops than two machine words hold (a search marks its stops 64 to a word), on a dozen long lines of which some
    overtake on arriving at their last stop only (not in their departures), and the street tags for cars alone, or for a cycle lane being built (R5 then takes
    the whole street for one being built)."""
    new = []
    for k in range(96):
        ids = (a, b)[k % 2]
        x, y, _ = st.nodes[ids[rng.integers(len(ids))][rng.integers(len(ids[0]))]]
        lat, lon = _ll(x + rng.normal(0, 30), y + rng.normal(0, 30))
        new.append(dict(stop_id=f"w{k:03d}", stop_name=f"wide {k}", stop_lat=f"{lat:.7f}", stop_lon=f"{lon:.7f}"))
    tables["stops"][:0] = new[:48]  # before the others and after them: the first stops and the last are both in use
    tables["stops"][-1:-1] = new[48:]
    old = [t["stop_id"] for t in tables["stops"] if not t["stop_id"].startswith("w") and "location_type" not in t]
    for k in range(14):
        n = int(rng.integers(6, 13))
        seq = [new[i]["stop_id"] for i in rng.choice(len(new), n, replace=False)]
        seq[int(rng.integers(n))] = old[int(rng.integers(len(old)))]
        tables["routes"].append(dict(route_id=f"W{k:02d}", agency_id="A", route_short_name=f"W{k}", route_type=(3, 0, 1, 2)[k % 4]))
        legs, headway = rng.integers(40, 260, n - 1), int(rng.integers(7, 26)) * 60
        legs[-1] += headway * (k % 2)
        for j, t in enumerate(range(6 * 3600 + int(rng.integers(0, 600)), 22 * 3600, headway)):
            i = f"w{k:02d}{j:04d}"
            tables["trips"].append(dict(trip_id=i, route_id=f"W{k:02d}", service_id="week"))
            for m, stop in enumerate(seq):
                at = t + int(legs[:m].sum())
                first = m == n - 1 and k % 2 and j % 3 == 1  # every third trip: at the last stop 30 s before the one it follows
                tables["stop_times"].append(dict(trip_id=i, stop_id=stop, stop_sequence=m, departure_time=hms(at),
                                                 arrival_time=hms(at - headway - 30 if first else at),
                                                 pickup_type="", drop_off_type=""))
    x, y, _ = st.nodes[b[0][0]]
    for k, tags in enumerate((dict(cycleway="construction"), dict(cycleway="proposed"), dict(motorcar="no"), dict(motorcar="yes", access="no"),
                              dict(oneway__motorcar="yes"), dict(oneway__motorcar="-1", oneway="yes"), dict(motorcar="no", foot="yes"))):
        ends = [st.node(x + 30 * k, y - 60), st.node(x + 30 * k, y - 95)]
        st.way([b[0][0], *ends], highway="residential", **tags)


def _points(rng, st, a, b, hamlets, i2, tables) -> np.ndarray:
    pts: list[tuple[float, float]] = []
    corner = lambda ids: st.nodes[ids[rng.integers(len(ids))][rng.integers(len(ids[0]))]][:2]  # noqa: E731
    for ids, n in ((a, 26), (b, 22), (i2, 6)):  # the first: origins too
        for k in range(n):
            x, y = corner(ids)
            d = (0, 1.0, 12, 60)[k % 4]
            pts.append((x + rng.normal(0, d) if d else x, y + rng.normal(0, d) if d else y))
    pts += [(x + rng.normal(0, 70), y + rng.normal(0, 50)) for x, y in hamlets for _ in range(2)]
    pts += [(-700, -650), (-1100, 300), (1300, 5200), (1300, 9000), (60_000, 0)]  # far from a street, then too far
    for t in tables["stops"][:14]:  # at the stops
        pts.append(_xy(float(t["stop_lat"]), float(t["stop_lon"])))
    n = len(pts)
    x, y = hamlets[0]
    pts += [(x - 1500 + 2.0 * k, y + 4) for k in range(150)]  # every 2 m along the road: some exactly at each limit
    pts += [tuple(np.array(corner(a)) + rng.normal(0, 300, 2)) for _ in range(300 - n)]
    return np.array([_ll(*p) for p in pts])


def _requests(rng, n_points: int) -> list[Request]:
    """The settings: the map's first, then the edges of each one."""
    some = lambda k: sorted(int(o) for o in rng.choice(75, k, replace=False))  # noqa: E731
    hour = lambda: int(rng.integers(6 * 60, 22 * 60)) * 60  # noqa: E731
    out = [Request(some(9)),
           Request(some(5), window_min=int(rng.integers(5, 40)), percentiles=[5, 25, 50, 75, 95], time_s=hour(),
                   speed_kmh=4.8, max_walk_min=int(rng.integers(6, 20))),
           Request(some(5), max_rides=int(rng.integers(1, 4)), time_s=hour(), max_trip_min=int(rng.integers(20, 70)),
                   max_walk_min=int(rng.integers(8, 20)), percentiles=[1, 99]),
           Request(some(4), max_rides=12, max_trip_min=180, max_walk_min=15, time_s=hour(), speed_kmh=5.1),
           Request(some(4), date="2026-12-23", time_s=23 * 3600 + 1800, window_min=90, max_walk_min=20),
           Request(some(4), date="2026-12-24", time_s=0, max_walk_min=30, speed_kmh=3.7, window_min=15),
           Request(some(4), date="2026-12-26", time_s=hour(), window_min=30, max_walk_min=12, speed_kmh=2.9),
           Request(some(3), modes=["BUS"], time_s=hour(), window_min=20, max_walk_min=25),
           Request(some(3), modes=["RAIL", "SUBWAY", "TRAM"], time_s=hour(), window_min=20, max_walk_min=25)]
    return out


def on_foot(seed: int) -> tuple[Streets, dict[str, list[dict]], np.ndarray, list[Request]]:
    """A drawn network asked twice of each origin: as the map asks, every walk under 30 minutes, then without transit, a walk
    of 120 minutes at most (``modes`` empty). A trip entirely on foot has no other limit than a trip's (ticket #88), so our
    minutes are the lower of R5's two."""
    st, tables, points, _ = draw(seed)
    rng = np.random.default_rng(1000 + seed)
    asked = []
    for time_s, speed in ((8 * 3600, 4.8), (22 * 3600 + 1800, 4.8), (12 * 3600, 2.9)):
        origins = sorted(int(o) for o in rng.choice(75, 6, replace=False))
        asked += [Request(origins, time_s=time_s, speed_kmh=speed, max_walk_min=30),
                  Request(origins, time_s=time_s, speed_kmh=speed, max_walk_min=120, modes=[])]
    return st, tables, points, asked


def stop_without_street() -> tuple[Streets, dict[str, list[dict]], np.ndarray, list[Request]]:
    """The smallest network where a stop too far from any street matters: one road with side lanes, stop A beyond 1,600 m
    of it, B at its far end, C, the last stop, at its near end. One trip a minute, A to B. From a point near C nobody can
    board at A. Our engine boards there: -1, A's vertex, is read as the last vertex, C's."""
    return _one_road(dict(A=(0, 4000), B=(5990, 5), C=(10, 5)), "AB", [(50, 3), (3000, 3), (5950, 3)], [Request([0, 2])])


def limits() -> tuple[Streets, dict[str, list[dict]], np.ndarray, list[Request]]:
    """Every limit met exactly. Forty points 1.35 m apart (a second each) leave for stops along one road, so that some walk
    takes the whole limit, some trip the whole time allowed. From D to E: 538,560 mm, all that 6 minutes at 1.496 m/s allow.
    H is in the middle of a street of 8 m, to the millimetre, I 5,000 mm from a corner: R5 links a stop to a corner under 5 m."""
    at = dict(A=(10, 5), B=(3000, 2), C=(3400, 5), D=(1500, 4), E=(2030.17, 4.7), F=(5000, 3), G=(2900, -3))
    pts = [(300 + 1.35 * k, 3) for k in range(40)] + [(2500 + 1.35 * k, 3) for k in range(150)] + [(4900, 3), (5400, 3)]
    each = list(range(40))
    st, tables, points, requests = _one_road(at, "ADBF", pts, [
        Request(each, window_min=6, max_walk_min=4, max_trip_min=20, speed_kmh=4.8),
        Request(each, window_min=6, max_walk_min=6, max_trip_min=24, speed_kmh=5.3856),
        Request(each, window_min=6, max_walk_min=20, max_trip_min=12, max_rides=1, speed_kmh=5.4),
        Request(each[::4], window_min=6, max_walk_min=8, max_trip_min=11, max_rides=2, speed_kmh=5.4)], other="EGC")
    for i, start, length, x, y in (("H", 3167.26, 8.11, 3171.32, -198), ("I", 3035.47, 48.06, 3078.54, -298)):
        lane = [st.node(start, y - 2), st.node(start + length, y - 2)]
        st.way([st.ways[0][0][12], lane[0]], highway="residential")
        st.way(lane, highway="residential")
        lat, lon = _ll(x, y)
        tables["stops"].append(dict(stop_id=i, stop_name=i, stop_lat=f"{lat:.7f}", stop_lon=f"{lon:.7f}"))
    return st, tables, points, requests


def edge_of_no_length() -> tuple[Streets, dict[str, list[dict]], np.ndarray, list[Request]]:
    """The smallest network with a street edge of length zero: stop B exactly on a corner. R5 counts 1 mm for it, so that a
    step always adds something (EdgeStore.traverse). Our walks from the stops count none."""
    return _one_road(dict(A=(10, 5), B=(3000, 0), C=(3400, 5)), "AB", [(50, 3), (3300, 3), (3700, 3)], [Request([0, 2])])


def pruning() -> tuple[Streets, dict[str, list[dict]], np.ndarray, list[Request]]:
    """What the pruned table of walks from the stops rests on (``prune.rs``), a line for each condition. On each, stops A, B, C,
    D: points beside D, 7 minutes on foot from B, seem always better served by D. They are not, on the one trip asked for:

    1. the vehicle caught at A is first at B and at D, though not in its departures: at C, R5 moves the rider to the other one;
    2. the same, seen in the departures: the vehicle caught waits at C, the next one leaves before it and is the last at D;
    3. nobody may get off at D;
    4. the last trip of the day is slow after B;
    5. the first one is.

    One departure minute a request: a later one would serve D well, and R5 carries its time back."""
    slow, fast = [(200, 200), (320, 320), (440, 440), (1200, 1200)], [(200, 200), (320, 320), (440, 440), (500, 500)]
    lines = [[(0, [(150, 150), (500, 500), (550, 550), (880, 880)]), (0, [(210, 210), (330, 510), (540, 560), (560, 890)])],
             [(0, [(200, 200), (320, 320), (440, 600), (700, 700)]), (0, [(400, 400), (520, 520), (580, 590), (900, 900)])],
             [(0, fast), (600, fast)], [(-1200, fast), (-600, fast), (0, slow)], [(0, slow), (3000, fast), (3600, fast)]]
    at = {f"{i}{k}": (x + 2 * k, y) for k in range(1, 6) for i, x, y in (("A", 420, 5), ("B", 4560, 4), ("C", 310, -5), ("D", 5000, 3))}
    st, tables, points, _ = _one_road(at, "", [(300, 3), (306, 3), (4990, 3), (5010, -3), (5060, 4), (4800, 3)], [])
    for k, trips in enumerate(lines, 1):  # arrivals and departures in seconds after 6:00 + 2 h a line
        tables["routes"].append(dict(route_id=f"P{k}", agency_id="A", route_short_name=f"P{k}", route_type=3))
        for j, (after, legs) in enumerate(trips):
            tables["trips"].append(dict(trip_id=f"p{k}{j}", route_id=f"P{k}", service_id="S"))
            for n, (arrive, leave) in enumerate(legs):
                start = (6 + 2 * k) * 3600 + after
                tables["stop_times"].append(dict(trip_id=f"p{k}{j}", stop_id=f"{'ABCD'[n]}{k}", stop_sequence=n, arrival_time=hms(start + arrive),
                                                 departure_time=hms(start + leave), drop_off_type=int(k == 3 and n == 3)))
    return st, tables, points, [Request([0, 1], time_s=(6 + 2 * k) * 3600, window_min=1, max_walk_min=15, max_trip_min=60) for k in range(1, 6)]


def _one_road(at: dict, line: str, points: list, requests: list, other: str = "") -> tuple[Streets, dict[str, list[dict]], np.ndarray, list[Request]]:
    st = Streets()
    ORIGIN[:] = 48.85, 2.35
    road = [st.node(250.0 * k, 0) for k in range(25)]
    st.way(road, highway="residential")
    for k in range(25):
        st.way([road[k], st.node(250.0 * k, 60)], highway="residential")
    stops = []
    for i, (x, y) in at.items():
        lat, lon = _ll(x, y)
        stops.append(dict(stop_id=i, stop_name=i, stop_lat=f"{lat:.7f}", stop_lon=f"{lon:.7f}"))
    trips, times = [], []
    for name, seq in (("t", line), ("u", other)):  # a trip a minute, two minutes between stops
        for k in range(120 if seq else 0):
            trips.append(dict(trip_id=f"{name}{k:03d}", route_id="R", service_id="S"))
            for n, i in enumerate(seq):
                t = hms(8 * 3600 + 60 * k + 120 * n)
                times.append(dict(trip_id=trips[-1]["trip_id"], stop_id=i, stop_sequence=n, arrival_time=t, departure_time=t))
    days = dict.fromkeys(("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"), 1)
    tables = dict(agency=[dict(agency_id="A", agency_name="a", agency_url="http://a", agency_timezone="Europe/Paris")],
                  stops=stops, routes=[dict(route_id="R", agency_id="A", route_short_name="R", route_type=3)], trips=trips,
                  stop_times=times, calendar=[dict(service_id="S", **days, start_date=20261201, end_date=20261231)])
    return st, tables, np.array([_ll(*p) for p in points]), requests


# --------------------------------------------------------------------------- #
# A case on disk
# --------------------------------------------------------------------------- #
def write_case(folder: Path, streets: Streets, tables: dict, points: np.ndarray, requests: list[Request], note: str = "") -> None:
    folder.mkdir(parents=True, exist_ok=True)
    streets.write(folder / "streets.osm.pbf")
    write_feed(folder / "feed.zip", tables)
    (folder / "case.json").write_text(json.dumps(dict(
        note=note, points=[[round(float(a), 9), round(float(b), 9)] for a, b in points],
        requests=[vars(r) for r in requests]), indent=None, separators=(",", ":")) + "\n")


def read_case(folder: Path) -> tuple[np.ndarray, list[Request]]:
    c = json.loads((folder / "case.json").read_text())
    return np.array(c["points"], np.float64).reshape(-1, 2), [Request(**r) for r in c["requests"]]


def region(folder: Path, seed: int = 83) -> None:
    """The network in use as a case, its real streets and feed (scripts/make_parity_reference.py --region): 3,000 of the
    grid's cells as points, most of them populated, and 100 searches in five requests."""
    import shutil

    from .census import load_grid
    from .isochrones import grid_destinations
    from .network import feed_file, osm_path, representative_weekday
    from .r5_network import r5_osm

    folder.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(r5_osm(osm_path()), folder / "streets.osm.pbf")
    shutil.copyfile(feed_file(), folder / "feed.zip")
    rng, cells = np.random.default_rng(seed), grid_destinations().geometry
    lat, lon = cells.y.to_numpy(), cells.x.to_numpy()
    people = load_grid()["pop"].to_numpy(float)
    lived = np.flatnonzero(people > 0)
    dense = rng.choice(lived, 1500, replace=False, p=people[lived] / people[lived].sum())
    pick = np.unique(np.concatenate([dense, rng.choice(lived, 1000, replace=False), rng.choice(len(lat), 500, replace=False)]))
    day = representative_weekday()
    some = lambda: sorted(int(o) for o in np.r_[rng.choice(np.flatnonzero(np.isin(pick, dense)), 14, replace=False),  # noqa: E731
                                                rng.choice(len(pick), 6, replace=False)])
    asked = [dict(max_trip_min=90, max_walk_min=30, speed_kmh=4.8),
             dict(date=f"{day + dt.timedelta(days=1)}", time_s=3600, max_trip_min=180, max_walk_min=30, max_rides=12),
             dict(time_s=23 * 3600 + 1800, window_min=120, max_trip_min=120, percentiles=[5, 50, 95]),
             dict(time_s=17 * 3600 + 2700, max_rides=2, max_trip_min=60, max_walk_min=45, speed_kmh=3.2),
             dict(time_s=12 * 3600, modes=["RAIL", "SUBWAY", "TRAM"], max_trip_min=120, max_walk_min=30)]
    requests = [Request(some(), **{"date": f"{day}", **a}) for a in asked]
    (folder / "case.json").write_text(json.dumps(dict(
        note=f"parity.region(), {feed_file().name}", points=np.stack([lat[pick], lon[pick]], axis=1).tolist(),
        requests=[vars(x) for x in requests])) + "\n")


SNAPS, SNAPS_EACH = 12_000, 100


def snap_points(points: np.ndarray) -> np.ndarray:
    """More points to link to the streets only (R5's findSplit), around the case's: metres to a kilometre away."""
    rng = np.random.default_rng(83)
    near = points[rng.integers(len(points), size=SNAPS)]
    return near + rng.normal(size=(SNAPS, 2)) * np.array([1e-6, 3e-5, 4e-4, 8e-3])[rng.integers(4, size=SNAPS)][:, None]


def _ints(trove) -> np.ndarray:
    return np.asarray(trove.toArray(), np.int32) if trove is not None else np.empty(0, np.int32)


def _csr(lists) -> tuple[np.ndarray, np.ndarray]:
    off = np.r_[0, np.cumsum([len(x) for x in lists])].astype(np.int64)
    return off, np.concatenate([*lists, np.empty(0, np.int32)]).astype(np.int32)


def network_arrays(tn) -> dict[str, np.ndarray]:
    """The streets, the patterns and the transfers of a network of R5's (com.conveyal.r5.transit.TransportNetwork)."""
    es, vs, tl = tn.streetLayer.edgeStore, tn.streetLayer.vertexStore, tn.transitLayer
    geo_off, geo = _csr([np.asarray(g, np.int32) for g in es.geometries])
    n = int(tl.getStopCount())
    none = tl.tripPatterns.get(0).pickups[0].NONE
    pats = list(tl.tripPatterns)
    p_off, p_stops = _csr([np.asarray(p.stops, np.int32) for p in pats])
    sp_off, sp = _csr([_ints(tl.patternsForStop.get(s)) for s in range(n)])
    # R5 numbers a stop's transfers as its hash map comes: sorted by target here
    pairs = []
    for s in range(n):
        t = _ints(tl.streetTransfers.get(s)).reshape(-1, 2)
        pairs.append(t[np.argsort(t[:, 0], kind="stable")].ravel())
    t_off, t = _csr(pairs)
    return {"from": _ints(es.fromVertices), "to": _ints(es.toVertices), "lengths_mm": _ints(es.lengths_mm),
            "flags": _ints(es.flags), "osmids": np.asarray(es.osmids.toArray(), np.int64),
            "fixed_lats": _ints(vs.fixedLats), "fixed_lons": _ints(vs.fixedLons), "geom_offsets": geo_off, "geom": geo,
            "stop_vertex": _ints(tl.streetVertexForStop),
            "stop_ids": np.array([str(tl.stopIdForIndex.get(i)).split(":", 1)[1] for i in range(n)]),
            "pattern_offsets": p_off, "pattern_stops": p_stops, "stop_pattern_offsets": sp_off, "stop_patterns": sp,
            "pickup": np.array([x != none for p in pats for x in p.pickups]),
            "dropoff": np.array([x != none for p in pats for x in p.dropoffs]),
            "pattern_type": np.array([int(tl.routes.get(p.routeIndex).route_type) for p in pats], np.int32),
            "transfer_offsets": t_off, "transfers": t}


def digests(parts) -> np.ndarray:
    """Eight bytes for each array: enough to tell that one differs, and which, where all of R5's numbers take too much room."""
    import hashlib

    return np.array([int.from_bytes(hashlib.sha256(np.ascontiguousarray(x, np.int64).tobytes()).digest()[:8], "little", signed=True)
                     for x in parts], np.int64)


def snap_digests(splits: np.ndarray) -> np.ndarray:
    """findSplit's rows (idf_raptor.Snapper.find_splits), one digest per hundred points."""
    return digests(splits[k:k + SNAPS_EACH] for k in range(0, len(splits), SNAPS_EACH))


# --------------------------------------------------------------------------- #
# Our engine's answers
# --------------------------------------------------------------------------- #
class Network:
    """A case built without Java, by the same functions as a scenario's (netbuild), with stock R5's rules: no IDFM
    times, no pathways, no service days past midnight, no change to the streets' flags."""

    def __init__(self, folder: Path):
        import idf_raptor

        self.folder = folder
        from . import netbuild

        self.points, self.requests = read_case(folder)
        self.tt = idf_raptor.Timetable(str(folder / "feed.zip"))
        self.pats = self.tt.patterns()
        base = idf_raptor.osm_streets(str(folder / "streets.osm.pbf"))
        lat, lon = self.tt.stop_coordinates()
        self.st = s = idf_raptor.link_stops(base["fixed_lats"], base["fixed_lons"], base["from"], base["to"],
                                            base["lengths_mm"], base["flags"], base["geom_offsets"], base["geom"], lat, lon)
        self.transfers = idf_raptor.find_transfers(s["from"], s["to"], s["lengths_mm"], s["flags"], len(s["fixed_lats"]),
                                                   s["stop_vertex"], self.pats["stop_pattern_offsets"],
                                                   self.pats["stop_patterns"])
        self.stop_vertex, self.stop = netbuild.stop_map(s["stop_vertex"])
        self.snapper = idf_raptor.Snapper(s["fixed_lats"], s["fixed_lons"], s["from"], s["to"], s["lengths_mm"],
                                          s["flags"], s["geom_offsets"], s["geom"])
        self.walk = idf_raptor.WalkGraph(s["from"], s["to"], s["lengths_mm"], s["flags"], len(s["fixed_lats"]))
        plat, plon = np.ascontiguousarray(self.points[:, 0]), np.ascontiguousarray(self.points[:, 1])
        edges, d0, d1, dte = netbuild.linkage(self.snapper, plat, plon)
        v0, v1 = netbuild._ends(edges, s["from"], s["to"])
        self.link = (edges, v0, v1, d0, d1, dte)
        self.table = self._egress(plat, plon)

    # what fine.egress_table reads of a bundle
    s: dict = {}

    @property
    def vertex_fixed(self):
        return self.st["fixed_lats"], self.st["fixed_lons"]

    def _egress(self, lat, lon) -> dict:
        from . import fine

        return fine.egress_table(self, lat, lon, np.stack(self.link, axis=1))

    def day(self, date: dt.date, modes: list[str]) -> dict:
        """The day's transit arrays, as netbuild.transit writes them, the patterns of other modes not running."""
        arrays = {k: self.pats[k] for k in ("pattern_offsets", "pattern_stops", "pickup", "dropoff", "stop_pattern_offsets",
                                            "stop_patterns")}
        arrays.update(self.tt.day(int(f"{date:%Y%m%d}"), False))
        if modes != ["TRANSIT"]:
            mode = np.array([transit_mode(t) for t in self.tt.routes()["route_type"]])[self.pats["pattern_route"]]
            arrays["running"] = arrays["running"] & np.isin(mode, modes)
        n = len(self.tt.stop_ids)
        arrays["street_transfer_offsets"], arrays["street_transfers"] = self.transfers
        arrays["gtfs_transfer_offsets"] = np.zeros(n + 1, np.int64)
        arrays["gtfs_transfers"] = np.empty(0, np.int32)
        return arrays

    def bundle(self, r: Request, folder: Path, prune: bool = True):
        """The request's bundle, written and opened as a scenario's (``bundle.Bundle``)."""
        from . import bundle, settings

        date = dt.date.fromisoformat(r.date)
        n, s = len(self.tt.stop_ids), self.st
        bundle._save(folder / "streets", **{k: s[k] for k in ("from", "to", "lengths_mm", "flags", "fixed_lats", "fixed_lons",
                                                              "geom_offsets", "geom")},
                     walk_flags=s["flags"], stop_vertex=self.stop_vertex, stop=self.stop)
        bundle._save(folder / "grid", **{f"link{i}": x for i, x in enumerate(self.link)}, offsets=self.table["offsets"],
                     stops=self.table["stops"], costs=self.table["costs"])
        bundle.save_timetable(folder / f"transit-{date:%Y%m%d}", **self.day(date, r.modes))
        speed = float(np.float32(r.speed_kmh / 3600 * 1000))
        model = settings.current().model.for_engine("r5")
        (folder / "settings.json").write_text(json.dumps(dict(
            version=bundle.VERSION, scenario="parity", day=r.date, cells=["centre"], walk_speed=speed, walk_speed_mode=speed,
            max_walk_min=r.max_walk_min, max_trip_min=r.max_trip_min, max_rides=r.max_rides, window_min=r.window_min,
            percentiles=[float(p) for p in r.percentiles], n_vertices=len(s["fixed_lats"]), n_points=len(self.points),
            **{f"n_stops_{date:%Y%m%d}": n}, **bundle._model_fields(model))))
        return bundle.Bundle(folder, cells="centre", prune=prune)


def transit_mode(t: int) -> str:
    """R5's mode of a GTFS route type (``TransitLayer.getTransitModes``, all of it: read in the jar's bytecode, 2026-12-25).
    Île-de-France's cable car C1 is a 6."""
    for least, most, mode in ((100, 200, "RAIL"), (200, 300, "BUS"), (300, 500, "RAIL"), (500, 700, "SUBWAY"), (700, 900, "BUS"),
                              (900, 1000, "TRAM"), (1000, 1100, "FERRY"), (1100, 1200, "AIR"), (1200, 1300, "FERRY"),
                              (1300, 1400, "GONDOLA"), (1400, 1500, "FUNICULAR")):
        if least <= t < most:
            return mode
    plain = {0: "TRAM", 1: "SUBWAY", 2: "RAIL", 3: "BUS", 4: "FERRY", 5: "CABLE_CAR", 6: "GONDOLA", 7: "FUNICULAR", 11: "BUS", 12: "TRAM"}
    if t not in plain:
        raise ValueError(f"R5 refuses route type {t}")
    return plain[t]


def departure(r: Request) -> dt.datetime:
    return dt.datetime.combine(dt.date.fromisoformat(r.date), dt.time()) + dt.timedelta(seconds=r.time_s)


# --------------------------------------------------------------------------- #
# The comparison
# --------------------------------------------------------------------------- #
PATHS = ("search", "propagation", "query", "threads", "tagged", "points searched", "rows", "gpu", "backward")


def _r5_model():
    """The settings stock R5 can be compared under (``Model.for_engine("r5")``), restored on exit."""
    import contextlib
    import dataclasses

    from . import settings

    @contextlib.contextmanager
    def cm():
        was = settings.current()
        settings._CURRENT[:] = [dataclasses.replace(was, model=was.model.for_engine("r5"))]
        try:
            yield
        finally:
            settings._CURRENT[:] = [was]

    return cm()


def check(folder: Path, paths=PATHS, first: bool = False) -> list[str]:
    """What differs from R5 on a case, stage by stage then path by path, one line each (empty: identical). ``first``:
    stop at the first difference (scripts/parity_faults.py)."""
    import tempfile

    from . import config

    r5 = np.load(folder / "r5.npz")
    out: list[str] = []

    def same(what: str, ours, theirs) -> bool:
        a, b = np.asarray(ours), np.asarray(theirs)
        if a.shape == b.shape and (a == b).all():
            return True
        if a.shape != b.shape:
            out.append(f"{what}: shape {a.shape}, R5 {b.shape}")
        else:
            at = np.argwhere(a != b)
            out.append(f"{what}: {len(at)} of {a.size} differ, first at {tuple(int(x) for x in at[0])}: "
                       f"{a[tuple(at[0])]}, R5 {b[tuple(at[0])]}")
        return False

    with _r5_model(), config.r5_board_wait(), tempfile.TemporaryDirectory() as tmp:
        net = Network(folder)
        for ok in _stages(net, r5, same):
            if first and not ok:
                return out
        for k, r in enumerate(net.requests):
            for ok in _request(net, r5, k, r, Path(tmp) / str(k), same, paths):
                if first and not ok:
                    return out
    return out


def _stages(net: Network, r5, same):
    """The build: streets, timetable, stops, transfers, points."""
    for k in ("from", "to", "lengths_mm", "flags", "fixed_lats", "fixed_lons", "geom_offsets", "geom", "stop_vertex"):
        yield same(f"streets {k}", net.st[k], r5[k])
    yield same("stops", np.array(net.tt.stop_ids), r5["stop_ids"])
    for k in ("pattern_offsets", "pattern_stops", "stop_pattern_offsets", "stop_patterns", "pickup", "dropoff"):
        yield same(f"timetable {k}", net.pats[k], r5[k])
    yield same("timetable route types", net.tt.routes()["route_type"][net.pats["pattern_route"]], r5["pattern_type"])
    yield same("transfer offsets", net.transfers[0], r5["transfer_offsets"])
    yield same("transfers", net.transfers[1], r5["transfers"])
    at = snap_points(net.points)
    splits = net.snapper.find_splits(np.ascontiguousarray(at[:, 0]), np.ascontiguousarray(at[:, 1]), 1600.0)
    yield same(f"more points linked (digest per {SNAPS_EACH})", snap_digests(splits), r5["snaps"])
    yield same("points linked", np.stack([net.link[k] for k in (0, 3, 4, 5)]), r5["link"])
    t = net.table
    rows = np.repeat(np.arange(len(net.points)), np.diff(t["offsets"]))
    o = np.lexsort((t["stops"], rows))
    yield same("egress offsets", t["offsets"], r5["egress_offsets"])
    yield same("egress stops", t["stops"][o], r5["egress_stops"])
    yield same("egress mm", t["costs"][o], r5["egress_costs"])


def _request(net: Network, r5, k: int, r: Request, folder: Path, same, paths):
    """One request's searches, by every path that can answer it."""
    import idf_raptor

    b = net.bundle(r, folder)
    when = departure(r)
    transit, whole = b.transit(when.date()), None
    ours = net.day(when.date(), r.modes)
    run, stops_each = ours["running"], np.diff(net.pats["pattern_offsets"])
    yield same(f"request {k} running", run, r5[f"r{k}_running"])
    yield same(f"request {k} n_trips", ours["n_trips"] * run, r5[f"r{k}_n_trips"])  # R5's: the running patterns only
    ends = np.cumsum(ours["n_trips"] * stops_each)
    for name in ("departures", "arrivals"):
        by_pattern = np.split(ours[name], ends[:-1])
        yield same(f"request {k} {name} (digest per pattern)", digests(by_pattern[p] for p in np.flatnonzero(run)), r5[f"r{k}_{name}"])
    yield same(f"request {k} no_overtaking", ours["no_overtaking"][run], r5[f"r{k}_no_overtaking"][run])

    n, q = len(net.points), b._request(when)
    prop = dict(speed_mm_per_s=b.walk_mm, egress_limit_s=r.max_walk_min * 60, max_travel_time_s=r.max_trip_min * 60)
    pcts = [float(p) for p in r.percentiles]
    link = net.link
    whole = idf_raptor.Egress(*link, net.table["offsets"], net.table["stops"], net.table["costs"])  # not pruned
    want = np.stack([r5[f"r{k}_o{j}_minutes"] for j in range(len(r.origins))])  # (origins, percentiles, points)
    walks = []
    for j, o in enumerate(r.origins):
        at = f"request {k} from point {o}"
        lat, lon = float(net.points[o, 0]), float(net.points[o, 1])
        acc = b.query.access(lat, lon)
        walks.append(acc)
        linked = f"r{k}_o{j}_access" in r5
        yield same(f"{at}: linked", acc is not None, linked)
        if acc is None or not linked:
            continue
        stops, secs, direct, vertex_times, split = acc
        order = np.argsort(stops)
        yield same(f"{at}: access", np.stack([stops[order], secs[order]]), r5[f"r{k}_o{j}_access"])
        if len(stops):
            times = transit.route(stops, secs, **q)
            if "search" in paths:
                yield same(f"{at}: seconds at stops (digest per departure)", digests(times), r5[f"r{k}_o{j}_stops"])
        else:
            times = np.full((r.window_min, transit.n_stops), UNREACHED, np.int32)
        if "propagation" in paths:
            for name, e in (("whole", whole), ("pruned", b.grid)):
                yield same(f"{at}: minutes, {name} table", e.propagate(times, direct, percentiles=pcts, **prop), want[j])
        for name, threads in (("query", 1), ("threads", 4)):
            if name in paths:
                m = b.query.travel_times(transit, lat, lon, from_time=q["from_time"], threads=threads)
                yield same(f"{at}: minutes, {name}", m, want[j][0])
        if "tagged" in paths and len(stops):  # the line colours' search (on every core: IDF_RAPTOR_THREADS)
            t, g = transit.route_tagged(stops, secs, np.arange(len(run), dtype=np.int32), **q)
            m, _ = whole.propagate_tagged(t, g, direct, percentile=pcts[0], **prop)
            yield same(f"{at}: minutes, tagged", m, want[j][0])
        if "points searched" in paths:
            yield same(f"{at}: minutes, points searched", _searched(net, b, times, direct, prop, pcts[0]), want[j][0])
    cells = np.asarray(r.origins, np.int64)
    if "gpu" in paths and idf_raptor.HAS_GPU:
        got = [(j, a) for j, a in enumerate(walks) if a is not None]
        whole.set_gpu_order(np.random.default_rng(k).permutation(n).astype(np.uint32))
        m = idf_raptor.gpu_travel_times(transit, whole, [(a[0], a[1]) for _, a in got], np.stack([a[2] for _, a in got]),
                                        percentiles=pcts[:4], **q, **prop)  # it takes four at most
        yield same(f"request {k}: minutes, gpu", m, want[[j for j, _ in got], :4])
        whole.release_gpu()
        transit.release_gpu()
    b._centres, b._gpu = (net.points[:, 0], net.points[:, 1]), False
    if "rows" in paths:
        m = b.matrix_rows(cells, None, when, workers=2, by_cell=False)
        yield same(f"request {k}: matrix rows", _whole(m), want[:, 0])
    if "backward" in paths and backward_pass():
        from .matrix_pass import NotCovered

        try:
            final, own, doubt = _backward(net, b, when, cells)
        except NotCovered as e:  # allpairs.py then uses the search
            REFUSED.append((net.folder.name, k, str(e)))
            return
        # a matrix holds bytes: 255 where not reached within the trip limit
        r5_bytes = np.where(want[:, 0] >= r.max_trip_min, 255, want[:, 0]).astype(np.uint8)
        IN_DOUBT.append((net.folder.name, k, own.size, len(doubt), int((own != final).sum())))
        yield same(f"request {k}: minutes, backward pass", final, r5_bytes)
        sure = np.ones(own.shape, bool)
        sure[doubt[:, 0], doubt[:, 1]] = False
        yield same(f"request {k}: minutes the backward pass is sure of", np.where(sure, own, r5_bytes), r5_bytes)


REFUSED: list[tuple[str, int, str]] = []  # what the backward pass wouldn't answer: (case, request, why)
IN_DOUBT: list[tuple[str, int, int, int, int]] = []  # what it answered: (case, request, pairs, in doubt, put right by the search)


def backward_pass() -> bool:
    """Whether this engine has the backward pass (ticket #82, matrix_pass.py)."""
    import importlib.util

    return importlib.util.find_spec("idf_transit.matrix_pass") is not None


def _backward(net: Network, b, when: dt.datetime, origins: np.ndarray):
    """``matrix_pass.rows`` between the case's points, taken as the centres of a grid."""
    from types import SimpleNamespace
    from unittest import mock

    from . import bundle, isochrones, matrix_pass

    n = len(net.points)
    axis = lambda i: SimpleNamespace(to_numpy=lambda: net.points[:, i])  # noqa: E731
    grid = SimpleNamespace(geometry=SimpleNamespace(y=axis(0), x=axis(1)))
    with (mock.patch.object(isochrones, "grid_destinations", lambda: grid),
          mock.patch.object(bundle, "_gpu_order", lambda: np.arange(n, dtype=np.uint32))):
        return matrix_pass.rows(b, when, origins, np.arange(n, dtype=np.int64), by_cell=False, threads=2)


def _whole(m: np.ndarray) -> np.ndarray:
    """Minutes as R5 has them, from ours with NaN where not reached."""
    out = np.full(m.shape, UNREACHED, np.int32)
    out[~np.isnan(m)] = m[~np.isnan(m)]
    return out


def _searched(net: Network, b, times, direct, prop: dict, percentile: float) -> np.ndarray:
    """The minutes without an egress table, by a walk from every stop per departure (``WalkGraph.search_minutes``, the web
    version's finer map; fine.search_minutes)."""
    from .fine import stop_envelopes

    fl, fo = net.vertex_fixed
    link = [np.ascontiguousarray(x, np.int32) for x in net.link]
    lat, lon = np.ascontiguousarray(net.points[:, 0]), np.ascontiguousarray(net.points[:, 1])
    env = np.ascontiguousarray(stop_envelopes(fl[net.stop_vertex], fo[net.stop_vertex]))
    return b.walk.search_minutes(np.ascontiguousarray(net.stop_vertex, np.int32), np.ascontiguousarray(net.stop, np.int32), env,
                                 np.empty(0, np.int32), *link, lat, lon, np.ascontiguousarray(times, np.int32), direct,
                                 prop["speed_mm_per_s"], prop["egress_limit_s"], prop["max_travel_time_s"], percentile,
                                 vertex_fixed=(np.ascontiguousarray(fl, np.int32), np.ascontiguousarray(fo, np.int32)))


def main() -> int:
    """``python -m idf_transit.parity [case folder...]``: our answers beside R5's stored ones (default: the short set)."""
    import sys
    import time

    differ = 0
    for folder in [Path(a) for a in sys.argv[1:]] or sorted(p.parent for p in CASES.glob("*/r5.npz")):
        t = time.perf_counter()
        d = check(folder)
        differ += bool(d)
        print(f"{folder.name}: {f'{len(d)} differences' if d else 'identical to R5'}, {time.perf_counter() - t:.1f} s", *d[:20], sep="\n  ")
    for name, rows in (("not covered by the backward pass (searched instead)", REFUSED), ("backward pass", IN_DOUBT)):
        if rows:
            print(f"{name}: {len(rows)} requests", *([] if rows is REFUSED else [
                f"{sum(x[2] for x in rows)} pairs, {sum(x[3] for x in rows)} in doubt, {sum(x[4] for x in rows)} put right by the search"]))
    return int(differ > 0)


if __name__ == "__main__":
    raise SystemExit(main())
