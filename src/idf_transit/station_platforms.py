"""Generated platforms (ticket #50).

A platform is the stretch of OpenStreetMap track, as long as the longest train its line runs, centred on IDFM's
stop point projected onto the nearest track. Access is measured to the nearest point of that stretch. This module
reads the tracks and OSM's mapped platforms (for the check), and draws the stretches.
"""
from __future__ import annotations

import math
import pickle
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

from .config import PROCESSED

CACHE = PROCESSED / "station_access" / "tracks-lines-tram.pkl"  # with each way's lines (OSM route relations)
SCAN_VERSION = 1  # bump when what _scan keeps changes
KEEP = ("bridge", "tunnel", "embankment", "cutting", "layer", "level", "location", "covered")
SKIP_SERVICE = {"yard", "siding", "spur"}
TERMINUS_M = 800.0  # how far along the track a terminus's stop point may be from where the track stops
SNAP_M = 60.0  # a stop point farther than this from any track of its kind gets no generated platform
SPLIT_SNAP_M = 100.0  # SP1: how far from IDFM's point a line's own track may be (the stops IDFM shares between lines
# are the big stations, their point often in the middle of the complex: Gare de Lyon's R track is 36 m away, A's 64 m)
M_LAT = 111_320.0


def _ref(r: str) -> str:
    """An OSM route's ref as the feed's line name: "7bis" -> "7B", "RER A" -> "A"."""
    import re

    r = re.sub(r"^(RER|M|Métro|Metro|Ligne)\s+", "", r.strip(), flags=re.I)
    return r.upper().replace("BIS", "B").replace(" ", "")


def _scan() -> dict:
    import osmium

    from .config import SOURCES

    tracks, plats, way_lines = [], [], defaultdict(set)
    fp = (osmium.FileProcessor(str(SOURCES["osm"].path), osmium.osm.NODE | osmium.osm.WAY | osmium.osm.RELATION)
          .with_locations()
          .with_filter(osmium.filter.EntityFilter(osmium.osm.WAY | osmium.osm.RELATION))
          .with_filter(osmium.filter.KeyFilter("railway", "public_transport", "route")))
    for o in fp:
        t = dict(o.tags)
        if o.is_relation():  # the line's route: its ways carry the line (generated platforms on their own line's track)
            if t.get("type") == "route" and t.get("route") in ("subway", "train", "light_rail", "tram") and t.get("ref"):
                for m in o.members:
                    if m.type == "w":
                        way_lines[m.ref].add(_ref(t["ref"]))
            continue
        w = o
        try:
            pts = [(n.lon, n.lat) for n in w.nodes]
            ids = [n.ref for n in w.nodes]
        except osmium.InvalidLocationError:
            continue
        r = t.get("railway")
        if r in ("rail", "subway", "light_rail", "tram") and t.get("service") not in SKIP_SERVICE:
            tracks.append({"id": w.id, "kind": {"subway": "subway", "tram": "tram"}.get(r, "rail"), "pts": pts, "nodes": ids,
                           "tags": {k: t[k] for k in KEEP if k in t}})
        elif r == "platform" or (t.get("public_transport") == "platform" and (t.get("train") == "yes" or
                                                                              t.get("subway") == "yes")):
            plats.append({"id": w.id, "pts": pts, "area": t.get("area") == "yes" or ids[0] == ids[-1]})
    for tr in tracks:
        tr["lines"] = sorted(way_lines.get(tr["id"], ()))
    return {"tracks": tracks, "platforms": plats}


@lru_cache(maxsize=1)
def data() -> dict:
    """The tracks and platforms of the OSM extract in use, kept on disk and read again when the extract changes. (Until 2026-12-28 they
    weren't: feeds v9 to v12 have the tracks of the extract of 4 December.)"""
    from .config import SOURCES
    from .network import extract_is_current, extract_stamp

    osm = [SOURCES["osm"].path]
    if not CACHE.exists() or osm[0].exists() and not extract_is_current(CACHE, SCAN_VERSION, osm):
        d, stamp = _scan(), extract_stamp(SCAN_VERSION, osm)
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        with open(CACHE, "wb") as fh:
            pickle.dump(d, fh)
        CACHE.with_name(CACHE.name + ".version").write_text(stamp)
    with open(CACHE, "rb") as fh:
        return pickle.load(fh)


def _xy(lon, lat, lat0):
    return (lon * M_LAT * math.cos(math.radians(lat0)), lat * M_LAT)


class Tracks:
    """Track segments in a local metric frame, with a node graph for walking along the track."""

    def __init__(self, lat0: float = 48.85):
        self.lat0 = lat0
        d = data()
        self.pos = {}  # node -> (x, y)
        self.adj = defaultdict(set)  # node -> neighbour nodes
        self.seg_tags = {}  # (a, b) sorted -> (kind, tags, way id)
        self.seg_lines = {}  # (a, b) sorted -> the lines whose OSM routes use that way
        self.cells = defaultdict(list)  # 200 m cell -> segments (a, b)
        for t in d["tracks"]:
            for (lon, lat), n in zip(t["pts"], t["nodes"]):
                self.pos[n] = _xy(lon, lat, lat0)
            for a, b in zip(t["nodes"], t["nodes"][1:]):
                if a == b:
                    continue
                self.adj[a].add(b)
                self.adj[b].add(a)
                k = (a, b) if a < b else (b, a)
                self.seg_tags[k] = (t["kind"], t["tags"], t["id"])
                self.seg_lines[k] = set(t.get("lines", ()))
                (x0, y0), (x1, y1) = self.pos[a], self.pos[b]
                for cx in range(int(min(x0, x1) // 200), int(max(x0, x1) // 200) + 1):
                    for cy in range(int(min(y0, y1) // 200), int(max(y0, y1) // 200) + 1):
                        self.cells[(cx, cy)].append(k)

    def nearest(self, lon, lat, kind, lines=(), strict=False):
        """(distance m, segment, t along it, projected point) of the nearest track of that kind that no other line's
        OSM route uses (Place des Fêtes: line 11's stop point is nearer line 7 bis's track; OSM's routes tag only
        part of some lines' tracks, so untagged tracks stay candidates), else of any track of that kind.
        strict: only the tracks OSM's routes of these lines use (a platform per line, SP1), None if none within
        SPLIT_SNAP_M."""
        if strict:
            own = self._nearest(lon, lat, kind, set(lines), strict=True)
            return own if own is not None and own[0] <= SPLIT_SNAP_M else None
        if lines:
            own = self._nearest(lon, lat, kind, set(lines))
            if own is not None and own[0] <= SNAP_M:
                return own
        return self._nearest(lon, lat, kind, None)

    def _nearest(self, lon, lat, kind, lines, strict=False):
        kinds = {kind} if isinstance(kind, str) else set(kind)  # trams: tram tracks, or rail ones (T11, T12, T13)
        x, y = _xy(lon, lat, self.lat0)
        best = None
        cx, cy = int(x // 200), int(y // 200)
        for i in (-1, 0, 1):
            for j in (-1, 0, 1):
                for k in self.cells.get((cx + i, cy + j), ()):
                    if self.seg_tags[k][0] not in kinds or (lines is not None and self.seg_lines[k]
                                                         and not self.seg_lines[k] & lines):
                        continue
                    if strict and not self.seg_lines[k] & lines:  # untagged tracks too
                        continue
                    (x0, y0), (x1, y1) = self.pos[k[0]], self.pos[k[1]]
                    dx, dy = x1 - x0, y1 - y0
                    L2 = dx * dx + dy * dy or 1e-9
                    t = max(0.0, min(1.0, ((x - x0) * dx + (y - y0) * dy) / L2))
                    px, py = x0 + t * dx, y0 + t * dy
                    dd = math.hypot(x - px, y - py)
                    if best is None or dd < best[0]:
                        best = (dd, k, t, (px, py))
        return best

    def _walk(self, frm, to, dist):
        """Walk dist metres from node frm through node to, taking the straightest continuation at forks.
        Returns the points passed and the segments covered."""
        pts, segs = [], []
        prev, cur = frm, to
        p0 = self.pos[frm]
        left = dist
        while True:
            pc = self.pos[cur]
            L = math.hypot(pc[0] - p0[0], pc[1] - p0[1])
            segs.append((prev, cur) if prev < cur else (cur, prev))
            if L >= left:
                f = left / L if L else 0
                pts.append((p0[0] + f * (pc[0] - p0[0]), p0[1] + f * (pc[1] - p0[1])))
                return pts, segs, 0.0
            pts.append(pc)
            left -= L
            hx, hy = pc[0] - p0[0], pc[1] - p0[1]
            nxt = None
            for n in self.adj[cur]:
                if n == prev:
                    continue
                q = self.pos[n]
                vx, vy = q[0] - pc[0], q[1] - pc[1]
                c = (hx * vx + hy * vy) / ((math.hypot(hx, hy) * math.hypot(vx, vy)) or 1e-9)
                if c > 0.7 and (nxt is None or c > nxt[0]):  # turns sharper than ~45° are not the same track
                    nxt = (c, n)
            if nxt is None:
                return pts, segs, left  # track ends: the platform is shorter on this side
            prev, cur, p0 = cur, nxt[1], pc

    def platform(self, lon, lat, kind, length, terminus=False, lines=(), strict=False):
        """The generated platform: dict with the snap distance, the line in (lon, lat) and its segments' tags,
        or None if no track of that kind is within SNAP_M. terminus: every train of the stop's lines starts or
        ends there, so the platform runs back from where the track stops (within TERMINUS_M), not around the
        stop point. strict: on a track of these lines' own OSM routes only (nearest)."""
        nb = self.nearest(lon, lat, kind, lines, strict=strict)
        if nb is None or nb[0] > (SPLIT_SNAP_M if strict else SNAP_M):
            return None
        dd, (a, b), t, (px, py) = nb
        pa, pb = self.pos[a], self.pos[b]
        seg = math.hypot(pb[0] - pa[0], pb[1] - pa[1])
        if terminus and (end := self._to_end(px, py, a, b, t, seg)) is not None:
            path, segs, e = end
            line = _last(path, length)
            cos = math.cos(math.radians(self.lat0))
            return {"snap_m": dd, "short_m": max(0.0, length - e), "terminus_m": e,
                    "line": [(x / (M_LAT * cos), y / M_LAT) for x, y in line],
                    "tags": [self.seg_tags[x][1] for x in segs], "ways": sorted({self.seg_tags[x][2] for x in segs})}
        half = length / 2
        # towards b from the projection, then towards a
        fb, sb, lb = self._walk_from(px, py, a, b, half, seg * (1 - t))
        fa, sa, la = self._walk_from(px, py, b, a, half, seg * t)
        line = list(reversed(fa)) + [(px, py)] + fb
        segs = set(sa) | set(sb) | {(a, b)}
        cos = math.cos(math.radians(self.lat0))
        return {"snap_m": dd, "short_m": la + lb,
                "line": [(x / (M_LAT * cos), y / M_LAT) for x, y in line],
                "tags": [self.seg_tags[s][1] for s in segs], "ways": sorted({self.seg_tags[s][2] for s in segs})}

    def slid(self, lon, lat, kind, dist, toward, lines=(), strict=False):
        """The point ``dist`` metres along the track from the stop point's projection, on its ``toward`` side ("west" or
        "east"), or None without a track: where a platform is centred when IDFM's point is misplaced (SHIFTS)."""
        p = self.platform(lon, lat, kind, 2 * dist, lines=lines, strict=strict)
        if p is None:
            return None
        return {"west": min, "east": max}[toward](p["line"][0], p["line"][-1])

    def _to_end(self, px, py, a, b, t, seg):
        """The nearer track end from the projection, within TERMINUS_M: (path from the projection to the end,
        segments, distance), or None."""
        best = None
        for back, ahead, to_ahead in ((a, b, seg * (1 - t)), (b, a, seg * t)):
            pts, segs, left = self._walk_from(px, py, back, ahead, TERMINUS_M, to_ahead)
            if left > 0:
                e = TERMINUS_M - left
                if best is None or e < best[2]:
                    best = ([(px, py)] + pts, set(segs) | {(a, b) if a < b else (b, a)}, e)
        return best

    def _walk_from(self, px, py, back, ahead, dist, to_ahead):
        """From a point on segment back-ahead, dist metres towards ahead and beyond."""
        if to_ahead >= dist:
            pa = self.pos[ahead]
            f = dist / to_ahead if to_ahead else 0
            return [(px + f * (pa[0] - px), py + f * (pa[1] - py))], [], 0.0
        pts, segs, left = self._walk(back, ahead, dist + (math.hypot(self.pos[ahead][0] - self.pos[back][0],
                                                                       self.pos[ahead][1] - self.pos[back][1])
                                                            - to_ahead))
        return pts, segs, left


def _last(path, length):
    """The last ``length`` metres of a polyline (all of it if shorter)."""
    out, left = [path[-1]], length
    for (x0, y0), (x1, y1) in zip(reversed(path[1:]), reversed(path[:-1])):
        L = math.hypot(x1 - x0, y1 - y0)
        if L >= left:
            f = left / L if L else 0
            out.append((x0 + f * (x1 - x0), y0 + f * (y1 - y0)))
            break
        out.append((x1, y1))
        left -= L
    return out[::-1]


def nearest_m(lon, lat, line, lat0=48.85) -> float:
    """Straight-line distance in metres from a point to a (lon, lat) polyline."""
    x, y = _xy(lon, lat, lat0)
    best = float("inf")
    pts = [_xy(a, b, lat0) for a, b in line]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        dx, dy = x1 - x0, y1 - y0
        L2 = dx * dx + dy * dy or 1e-9
        t = max(0.0, min(1.0, ((x - x0) * dx + (y - y0) * dy) / L2))
        best = min(best, math.hypot(x - x0 - t * dx, y - y0 - t * dy))
    return best if len(pts) > 1 else math.hypot(x - pts[0][0], y - pts[0][1])


# --- the rule (ticket #50): generated platforms for the corrected feed -------------------------------------------

LENGTHS = Path(__file__).resolve().parents[2] / "corrections" / "train_lengths.csv"
SHIFTS = LENGTHS.with_name("platform_shifts.csv")  # stop points IDFM misplaces along their track (Villiers)
RER = {"A", "B", "C", "D", "E"}


def is_tram(line: str) -> bool:
    """A tram line (T1 to T14) or an airport VAL (route_type 0 in IDFM's feed)."""
    return line[:1] == "T" and line[1:2].isdigit() or line in ("ORLYVAL", "CDG VAL")


TRANSILIEN = {"H", "J", "K", "L", "N", "P", "R", "U", "V"}
FLIGHT_M = 5.0  # one flight of stairs at least where no depth is sourced (people don't cross the tracks)
BRIDGE_M = 5.0  # where most of the generated platform is on a bridge or an embankment in OSM: the road clearance
# a bridge must leave, about 5 m (the user, 2026-12-21: "the minimum required to respect road clearance"). Was 8 m.


def lengths() -> dict[str, float]:
    import csv

    with open(LENGTHS) as fh:
        return {r["line"]: float(r["length_m"]) for r in csv.DictReader(fh)}


def shifts() -> dict[str, tuple[float, str]]:
    """stop_id -> (train lengths, "west" or "east"): how far along the track its platform is from IDFM's point."""
    import csv

    with open(SHIFTS, encoding="utf-8") as fh:
        return {r["stop_id"]: (float(r["train_lengths"]), r["toward"]) for r in csv.DictReader(fh)}


def layer(t: dict) -> int:
    try:
        return int(str(t.get("layer", "0")).split(";")[0])
    except ValueError:
        return 0


def raised_share(tags: list[dict]) -> tuple[int, int]:
    """(segments on a bridge or embankment or above ground, in a tunnel or cutting or below ground)."""
    up = sum(1 for t in tags if t.get("bridge") or t.get("embankment") or layer(t) > 0)
    down = sum(1 for t in tags if t.get("tunnel") or t.get("cutting") or layer(t) < 0)
    return up, down


def termini(feed: Path) -> set[str]:
    """Stop points where every metro, RER and Transilien trip through them starts or ends (one pass over
    stop_times.txt, cached)."""
    import zipfile

    import numpy as np
    import pandas as pd

    from . import stop_times
    from .config import PROCESSED

    cache = PROCESSED / "station_access" / f"termini-{feed.stem}-{int(feed.stat().st_mtime)}.parquet"
    if cache.exists():
        return set(pd.read_parquet(cache).stop_id)
    with zipfile.ZipFile(feed) as zf:
        ro = pd.read_csv(zf.open("routes.txt"), dtype=str)
        ro = ro[ro.route_short_name.isin(lengths().keys()) & ro.route_type.isin(["1", "2"])]
        tr = set(pd.read_csv(zf.open("trips.txt"), dtype=str, usecols=["trip_id", "route_id"])
                 .merge(ro[["route_id"]]).trip_id)
        (trip, trips), (stop, stops), (seq, seqs) = stop_times.columns(zf, "trip_id", "stop_id", "stop_sequence")
    on = np.array([x in tr for x in trips], bool)[trip]
    st = pd.DataFrame({"trip_id": trip[on], "stop_id": np.array(stops, object)[stop[on]], "seq": np.array(seqs, int)[seq[on]]})
    g = st.groupby("trip_id").seq
    st["end"] = (st.seq == g.transform("min")) | (st.seq == g.transform("max"))
    by = st.groupby("stop_id").end.all()
    out = pd.DataFrame({"stop_id": sorted(by.index[by])})
    cache.parent.mkdir(parents=True, exist_ok=True)
    out.to_parquet(cache)
    return set(out.stop_id)


SPLIT_M = 18.0  # SP1: lines of one IDFM stop whose own platforms are farther apart than this are split
SPLIT_TAG = ":SP:"  # a split line's stop id: IDFM's stop id + SPLIT_TAG + its lines ("-" joined)
# The maintainer's special case (2026-12-22, NOTES.md SP1: "just for this stop"): at Saint-Michel Notre-Dame, B's
# and C's platforms are the platforms OpenStreetMap maps beside each line's track, not generated stretches
OSM_PLATFORM_STATIONS = {"saint michel notre dame": {"B", "C"}}
OSM_BESIDE_M = 20.0  # an OSM platform is beside a line's track when half its stretch at least is this close to it
OSM_BESIDE_SHARE = 0.5


def _kind(lines) -> str | tuple:
    return ("rail" if set(lines) & (RER | TRANSILIEN) else ("tram", "rail") if all(is_tram(x) for x in lines)
            else "subway")


def split_of(stop_id: str) -> tuple[str, list[str]] | None:
    """(IDFM's stop id, the lines) of a split line's stop (SP1), else None."""
    if SPLIT_TAG not in stop_id:
        return None
    base, lines = stop_id.rsplit(SPLIT_TAG, 1)
    return base, lines.split("-")


def _metric(line, lat0=48.85):
    from shapely.geometry import LineString

    return LineString([_xy(x, y, lat0) for x, y in line])


def underground(tags: list[dict]) -> bool:
    """A stretch mostly under the street in OSM: in a tunnel, on a negative layer, or located underground (SP1:
    two lines, one under the street and one not, are on platforms apart whatever the distance, Gare du Nord)."""
    under = sum(1 for t in tags if t.get("tunnel") or layer(t) < 0 or t.get("location") == "underground")
    return 2 * under > len(tags) > 0


def apart(a: list, b: list) -> float:
    """How far apart two platforms are (SP1): the farthest point of the shorter stretch from the longer, metres
    ((lon, lat) polylines). Two stretches side by side give the gap between their tracks, two that cross at
    different levels (Saint-Michel B and C) half their length."""
    la, lb = _metric(a), _metric(b)
    if la.length > lb.length:
        la, lb = lb, la
    return max(lb.distance(la.interpolate(i / 20 * la.length)) for i in range(21))


def split_lines(feed: Path) -> dict[str, list[dict]]:
    """The stops compare_lines splits: IDFM stop -> its groups (the first keeps IDFM's stop)."""
    return {s: c["groups"] for s, c in compare_lines(feed).items() if len(c["groups"]) > 1}


@lru_cache(maxsize=2)
def compare_lines(feed: Path) -> dict[str, dict]:
    """SP1 (the maintainer's rule, NOTES.md 2026-12-22): IDFM stop -> its groups of lines when the lines of one
    stop run on separate tracks, each group {"lines", "lon", "lat", "line", "apart"}: lines whose own platforms
    (the generated stretch on a track of the line's own OSM routes, nearest IDFM's point) share an OSM way or are
    within SPLIT_M of each other go together (step by step), then each group is cut in two by level: the lines
    under the street (underground), the others. The first group keeps IDFM's stop (the group with the platform
    nearest IDFM's point), with the lines that have no track of their own routes within SPLIT_SNAP_M (not
    compared). Every stop with two lines or more: {"groups", "gaps": {"A/B": metres apart}, "loose": [lines]}.
    split_lines: the stops with two groups or more."""
    import zipfile

    import pandas as pd

    from .depth import _stop_lines

    L = lengths()
    sl = _stop_lines(feed)
    with zipfile.ZipFile(feed) as zf:
        st = pd.read_csv(zf.open("stops.txt"), dtype=str, usecols=["stop_id", "stop_lat", "stop_lon"]).set_index("stop_id")
    T = Tracks()
    out = {}
    for sid, g in sl.groupby("stop_id"):
        lines = sorted({x for x in g.line if x in L})
        if len(lines) < 2 or sid not in st.index or split_of(sid):
            continue
        lon, lat = float(st.at[sid, "stop_lon"]), float(st.at[sid, "stop_lat"])
        kind = _kind(lines)
        own, loose = {}, []
        for x in lines:
            nb = T.nearest(lon, lat, kind, [x], strict=True)
            p = T.platform(lon, lat, kind, L[x], lines=[x], strict=True) if nb else None
            if p is None:
                loose.append(x)
            else:
                own[x] = (p, nb)
        parent = {x: x for x in own}

        def find(x):
            while parent[x] != x:
                x = parent[x]
            return x
        gaps, levels = {}, {}
        xs = sorted(own)
        for i, a in enumerate(xs):
            for b in xs[i + 1:]:
                pa, pb = own[a][0], own[b][0]
                d = apart(pa["line"], pb["line"])
                gaps[(a, b)] = d
                if underground(pa["tags"]) != underground(pb["tags"]):
                    levels[(a, b)] = True
                if set(pa["ways"]) & set(pb["ways"]) or d <= SPLIT_M:
                    parent[find(a)] = find(b)
        groups = {}
        for x in xs:  # then each group cut in two by level: under the street, or not (Gare du Nord: B and D under,
            # H and K at the surface, all within SPLIT_M of one another)
            groups.setdefault((find(x), underground(own[x][0]["tags"])), []).append(x)
        gs = sorted(groups.values(), key=lambda ls: (min(own[x][1][0] for x in ls), ls)) or [[]]
        res = []
        for i, ls in enumerate(gs):
            if not ls:  # no line has a track of its own near: one group, IDFM's
                res.append({"lines": sorted(loose), "apart": {}})
                continue
            near = min(ls, key=lambda x: own[x][1][0])
            px, py = own[near][1][3]
            cos = math.cos(math.radians(T.lat0))
            res.append({"lines": sorted(ls + (loose if i == 0 else [])), "lon": px / (M_LAT * cos), "lat": py / M_LAT,
                        "line": own[near][0]["line"],
                        "apart": {f"{a}/{b}": round(d, 1) for (a, b), d in gaps.items() if (a in ls) != (b in ls)}})
        out[sid] = {"groups": res, "gaps": {f"{a}/{b}": round(d, 1) for (a, b), d in gaps.items()},
                    "loose": loose, "levels": sorted(f"{a}/{b}" for a, b in levels),
                    "under": sorted(x for x in own if underground(own[x][0]["tags"]))}
    return out


def _osm_platforms(stretch: list) -> list[list]:
    """The platforms OSM maps beside a stretch of track (OSM_BESIDE_M, OSM_BESIDE_SHARE): their outlines or
    lines, (lon, lat)."""
    from shapely.geometry import Polygon

    s = _metric(stretch)
    out = []
    for q in data()["platforms"]:
        if nearest_m(*stretch[0], q["pts"]) > 1000:
            continue
        g = Polygon([_xy(x, y, 48.85) for x, y in q["pts"]]) if q["area"] and len(q["pts"]) > 3 else _metric(q["pts"])
        if s.intersection(g.buffer(OSM_BESIDE_M)).length >= OSM_BESIDE_SHARE * s.length:
            out.append([(round(x, 7), round(y, 7)) for x, y in q["pts"]])
    return out


def shapes(g: dict) -> list[list]:
    """The (lon, lat) polylines access is measured to: OSM's mapped platforms where the platform is OSM's (the
    special case), else the generated stretch."""
    return g.get("osm") or [g["line"]]


def nearest_any_m(lon, lat, g: dict) -> float:
    return min(nearest_m(lon, lat, x) for x in shapes(g))


@lru_cache(maxsize=2)
def generated(feed: Path) -> dict[str, dict]:
    """stop_id -> {"line": [(lon, lat)], "length", "lines", "snap_m", "raised"}: the generated platform of each
    metro, RER and Transilien stop point of the feed (IDFM's stop ids), when a track of its kind is within SNAP_M.
    A split line's stop (SP1, split_lines) gets its platform on a track of its own OSM routes. At the stations of
    OSM_PLATFORM_STATIONS, "osm": the outlines of OSM's platforms beside the line's track (access is measured to
    them, shapes). A stop of SHIFTS has its platform slid along the track."""
    import zipfile

    import pandas as pd

    from .depth import _stop_lines
    from .depth import key as dkey

    L = lengths()
    sl = _stop_lines(feed)
    with zipfile.ZipFile(feed) as zf:
        st = pd.read_csv(zf.open("stops.txt"), dtype=str,
                         usecols=["stop_id", "stop_name", "stop_lat", "stop_lon"]).set_index("stop_id")
        pw = pd.read_csv(zf.open("pathways.txt"), dtype=str, usecols=["from_stop_id", "to_stop_id"])
    ents = defaultdict(set)  # stop -> its entrances (either end of a pathway)
    for a, b in zip(pw.from_stop_id, pw.to_stop_id):
        ents[a].add(b)
        ents[b].add(a)
    T = Tracks()
    ends = termini(feed)
    moved = shifts()
    if missing := moved.keys() - set(st.index):
        raise ValueError(f"corrections/platform_shifts.csv: no stop {sorted(missing)}")
    was_split = {x[0] for s in st.index if (x := split_of(s))}  # IDFM stops some of whose lines were split off
    out = {}
    for sid, g in sl.groupby("stop_id"):
        lines = sorted({x for x in g.line if x in L})
        if not lines or sid not in st.index:
            continue
        lon, lat = float(st.at[sid, "stop_lon"]), float(st.at[sid, "stop_lat"])
        kind = _kind(lines)
        strict = split_of(sid) is not None or sid in was_split  # on the lines' own tracks, as split_lines compared
        length = max(L[x] for x in lines)
        if sid in moved:
            trains, toward = moved[sid]
            lon, lat = T.slid(lon, lat, kind, trains * length, toward, lines, strict) or (lon, lat)
        p = None
        if sid in ends and kind == "rail":  # an RER or Transilien terminus (metro termini have tail tracks):
            # the platform runs back from where the track stops, if that is nearer its entrances (median) than
            # IDFM's point (Montparnasse: the N's point is 350 m out on the tracks, the trains stop in the hall)
            q = T.platform(lon, lat, kind, length, terminus=True, lines=lines, strict=strict)
            near = [(float(st.at[e, "stop_lon"]), float(st.at[e, "stop_lat"])) for e in ents[sid] if e in st.index]
            if q and q.get("terminus_m") is not None and near:
                tip = q["line"][-1]
                med = lambda pt: sorted(nearest_m(x, y, [pt]) for x, y in near)[len(near) // 2]  # noqa: E731
                if med(tip) < med((lon, lat)):
                    p = q
        p = p or T.platform(lon, lat, kind, length, lines=lines, strict=strict)
        if p is None and strict and sid in was_split:  # the lines left at IDFM's stop may have no own track near
            p = T.platform(lon, lat, kind, length, lines=lines)
        if p is None:
            continue
        up, down = raised_share(p["tags"])
        out[sid] = {"line": [(round(x, 7), round(y, 7)) for x, y in p["line"]], "length": max(L[x] for x in lines),
                    "lines": lines, "snap_m": p["snap_m"], "raised": 2 * up >= len(p["tags"]) > 0,
                    "sunk": 2 * down >= len(p["tags"]) > 0,
                    "terminus_m": p.get("terminus_m")}
        special = OSM_PLATFORM_STATIONS.get(dkey(st.at[sid, "stop_name"]))
        if special and len(lines) == 1 and lines[0] in special and (osm := _osm_platforms(out[sid]["line"])):
            out[sid]["osm"] = osm
    return out
