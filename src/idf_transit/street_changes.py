"""Changes between stations through the streets (the maintainer, NOTES.md 2026-12-22, "The streets for changes
between stations", corrected feed v9).

A change IDFM declares between two different stations is timed as one goes out and back in: half the arriving
platform (after v9, the maintainer, 2026-12-24: as in the change rule, nothing at a bus stop), out of the first stop by its best exit (the feed's pathway time, platform to entrance), the shortest walk on the model's own street
network (``street_graph``: the streets of a bundle of IDFM's own feed, built from OpenStreetMap before the feed,
each point snapped onto them as the engine links it, ``Snapper.find_splits``, walked by ``WalkGraph.split_walks``
at the walking speed), in by the best
entrance of the second stop (entrance to platform), plus the boarding wait, capped by IDFM's declared time less its
planner margin (the maintainer's cap: the streets only shorten a change). A stop without pathways (a bus stop) is
its own exit and entrance, at no time. The best exit and entrance are the pair with the shortest total.

A station is a complex as the station pages draw them: a stop point with its stop area, stop areas joined by an
entrance they share (station_access).

A change between two lines inside one station (``in_station_transfers``, the maintainer, NOTES.md 2026-12-24, IS1)
takes the station's own time (the change rule, corrections.py) or the way out and back in when that is shorter, both
with half the arriving platform walked (the maintainer, the same day). Between two platforms of the same lines, the
station's own time alone. The feed marks all those changes (``IN_STATION``): the network build takes their time as it
is, never lengthened by the walk through the streets between the two stops (engine.with_idfm_transfers).
"""
from __future__ import annotations

import logging
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

from .config import WALK_SPEED_M_S

log = logging.getLogger(__name__)

LIMIT_MM = 2_000_000  # the engine's walk limit (streets.rs DISTANCE_TABLE_LIMIT_MM): farther, the change keeps its time
BATCH = 2000  # origins per street search (memory)
# The columns the corrected feed adds to transfers.txt, empty but on the changes between two rail stop points of one station:
# where the station's own time comes from ("rule": the change rule, "declared": IDFM's time less its planner margin,
# "surface": corrections/surface_transfers.csv, "published": the Société du Grand Paris's, at a Grand Paris Express
# platform, scenarios.published_marks), that time (s, the boarding wait included), and, when the way out and
# back in is shorter and gives min_transfer_time, its exit and entrance.
IN_STATION = ("in_station", "station_s", "exit_id", "entrance_id")


def stations(stops: pd.DataFrame, pathways: pd.DataFrame) -> dict[str, str]:
    """stop point -> its station: stop areas joined by a shared entrance (station_access's complexes)."""
    kind = dict(zip(stops.stop_id, stops.location_type))
    parent = {}

    def find(x):
        while parent.get(x, x) != x:
            parent[x] = parent.get(parent[x], parent[x])
            x = parent[x]
        return x

    def join(a, b):
        a, b = find(a), find(b)
        if a != b:
            parent[a] = b
    points = [s for s in stops.stop_id if kind[s] in ("0", "")]
    for s, p in zip(stops.stop_id, stops.parent_station):
        if kind[s] in ("0", ""):
            join(s, "A:" + (p or s))
    for a, b in zip(pathways.from_stop_id, pathways.to_stop_id):
        e, s = (a, b) if kind.get(a) == "2" else (b, a)
        if kind.get(e) == "2" and kind.get(s) in ("0", ""):
            join("E:" + e, s)
    return {s: find(s) for s in points}


def doors(stops: pd.DataFrame, pathways: pd.DataFrame) -> tuple[dict, dict]:
    """(stop -> {exit: s}, stop -> {entrance: s}): the pathways' times between each stop point and the entrances."""
    kind = dict(zip(stops.stop_id, stops.location_type))
    out_of, in_to = defaultdict(dict), defaultdict(dict)
    for f, t, s, bi in zip(pathways.from_stop_id, pathways.to_stop_id, pathways.traversal_time.astype(float),
                           pathways.is_bidirectional):
        for x, y, ok in ((f, t, True), (t, f, bi == "1")):
            if not ok:
                continue
            if kind.get(x) == "2" and kind.get(y) in ("0", ""):
                in_to[y][x] = min(s, in_to[y].get(x, 1e9))
            if kind.get(y) == "2" and kind.get(x) in ("0", ""):
                out_of[x][y] = min(s, out_of[x].get(y, 1e9))
    return out_of, in_to


GRAPH_VERSION = 1  # bump when what street_graph writes changes
GRAPH_ARRAYS = ("from", "to", "lengths_mm", "flags", "fixed_lats", "fixed_lons", "geom_offsets", "geom")


def graph_path(osm: Path | None = None, gtfs: Path | None = None) -> Path:
    """Where the street graph of the OSM extract (default: the cleaned one in use) with the stops of IDFM's feed
    (default: the downloaded one) is kept, apart from any bundle: data/cache/streets/<their digests>-walk-v<N>/."""
    import hashlib

    from .config import CACHE, SOURCES
    from .network import _file_digest, osm_path

    key = _file_digest(osm or osm_path()) + _file_digest(gtfs or SOURCES["gtfs"].path)
    return CACHE / "streets" / f"{hashlib.sha256(key.encode()).hexdigest()[:16]}-walk-v{GRAPH_VERSION}"


def street_graph(osm: Path | None = None, gtfs: Path | None = None) -> Path:
    """The street graph changes between stations walk on, built if missing (~20 s) from the OSM extract and IDFM's
    feed as downloaded, so that the corrected feed is built before any bundle and doesn't depend on one. It is the
    streets of a bundle of IDFM's own feed, by the bundle's rules (``netbuild.streets``): R5's street layer
    (``netbuild.base_streets``), the feed's stops linked into it (``idf_raptor.link_stops``, R5's
    ``associateStops``), the flags once loaded (``step_free.stair_pocket_flags``).

    The stops matter: R5 links each stop by splitting the street under it, and later points snap onto the pieces,
    so the walks shift a little with the stops linked. On the streets alone, 1,505 of the v9 preview's 99,089 changes
    between stations moved (median 1 s, at most 67 s). With IDFM's stops, the times are those of the bundle of the
    v8 feed (IDFM's stops and one entrance more), change for change (tests/test_street_changes.py). Raises if the
    graph can't be built."""
    import idf_raptor

    from . import netbuild, step_free
    from .config import SOURCES

    try:
        gtfs = gtfs or SOURCES["gtfs"].path
        out = graph_path(osm, gtfs)
        if (out / "flags.npy").exists():
            return out
        tt = idf_raptor.Timetable(str(gtfs))
        lat, lon = tt.stop_coordinates()
        del tt
        b = netbuild.base_streets(osm)
        st = idf_raptor.link_stops(b["fixed_lats"], b["fixed_lons"], b["from"], b["to"], b["lengths_mm"], b["flags"],
                                   b["geom_offsets"], b["geom"], lat, lon)
        st["flags"] = step_free.stair_pocket_flags(st["from"].astype(np.int64), st["to"].astype(np.int64),
                                                   st["flags"])
    except Exception as e:
        raise RuntimeError("changes between stations are timed through the streets, and their street graph could "
                           f"not be built from the OpenStreetMap extract and IDFM's feed ({e}). Run `idf-transit "
                           "download` first.") from e
    import shutil

    from .bundle import _save

    tmp = out.with_name(out.name + ".part")
    shutil.rmtree(tmp, ignore_errors=True)
    _save(tmp, **{k: st[k] for k in GRAPH_ARRAYS})
    tmp.rename(out)
    log.info("street graph for changes between stations: %s", out)
    return out


class Walker:
    """A street graph (default: ``street_graph``, or a bundle's streets/ folder), a snapper and the walk search."""

    def __init__(self, folder: Path | None = None):
        import idf_raptor

        folder = folder or street_graph()
        self.folder = folder
        ld = lambda k: np.load(folder / f"{k}.npy", mmap_mode="r")  # noqa: E731
        st = {k: ld(k) for k in GRAPH_ARRAYS}
        wf = folder / "walk_flags.npy"
        self.snapper = idf_raptor.Snapper(st["fixed_lats"], st["fixed_lons"], st["from"], st["to"], st["lengths_mm"],
                                          st["flags"], st["geom_offsets"], st["geom"])
        self.walk = idf_raptor.WalkGraph(st["from"], st["to"], st["lengths_mm"],
                                         np.load(wf, mmap_mode="r") if wf.exists() else st["flags"],
                                         len(st["fixed_lats"]))

    def link(self, lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
        from .bundle import LINK_RADIUS_M

        sp = self.snapper.find_splits(np.ascontiguousarray(lat, np.float64), np.ascontiguousarray(lon, np.float64),
                                      LINK_RADIUS_M)
        return sp[:, [0, 2, 3, 4, 5, 6]]

    def walks(self, o_lat, o_lon, p_lat, p_lon, want: dict[int, set[int]]) -> dict[tuple[int, int], int]:
        """(origin, point) -> mm through the streets, for the pairs ``want`` (origin -> points) within LIMIT_MM."""
        ol, pl = self.link(o_lat, o_lon), self.link(p_lat, p_lon)
        pts = (*(np.ascontiguousarray(pl[:, k], np.int32) for k in range(6)),
               np.ascontiguousarray(p_lat, np.float64), np.ascontiguousarray(p_lon, np.float64))
        n = len(p_lat)
        keys = np.unique(np.array([o * n + q for o, qs in want.items() for q in qs], np.int64))
        out = {}
        idx = np.array(sorted(want), np.int64)
        for k in range(0, len(idx), BATCH):
            b = idx[k:k + BATCH]
            o = [np.ascontiguousarray(ol[b, j], np.int32) for j in range(6)]
            q, i, mm = self.walk.split_walks(*o, *pts, limit_mm=LIMIT_MM)
            key = b[i.astype(np.int64)] * n + q.astype(np.int64)
            keep = np.isin(key, keys)
            out.update(zip(zip((key[keep] // n).tolist(), (key[keep] % n).tolist()), mm[keep].tolist()))
        return out


def out_and_in(stops: pd.DataFrame, pathways: pd.DataFrame, pairs: list[tuple[str, str]],
               walker: Walker | None = None) -> dict[tuple[str, str], tuple[float, str, int, str]]:
    """(from, to) -> (seconds without the boarding wait, exit, mm walked, entrance): the quickest way out of the first
    stop, through the streets and into the second, for each pair within LIMIT_MM (the others are left out)."""
    out_of, in_to = doors(stops, pathways)
    exits = {a: (out_of.get(a) or {a: 0.0}) for a in {a for a, _ in pairs}}  # a bus stop: itself, at no time
    ents = {b: (in_to.get(b) or {b: 0.0}) for b in {b for _, b in pairs}}
    o_ids = sorted({x for v in exits.values() for x in v})
    p_ids = sorted({y for v in ents.values() for y in v})
    if not o_ids or not p_ids:
        return {}
    oi, pi = {x: i for i, x in enumerate(o_ids)}, {y: i for i, y in enumerate(p_ids)}
    want = defaultdict(set)
    for a, b in pairs:
        for x in exits[a]:
            want[oi[x]].update(pi[y] for y in ents[b])
    pos = stops.set_index("stop_id")
    lat = lambda ids: pos.loc[ids, "stop_lat"].astype(float).to_numpy()  # noqa: E731
    lon = lambda ids: pos.loc[ids, "stop_lon"].astype(float).to_numpy()  # noqa: E731
    W = (walker or Walker()).walks(lat(o_ids), lon(o_ids), lat(p_ids), lon(p_ids), want)
    out = {}
    for a, b in pairs:
        ways = [(tx + W[oi[x], pi[y]] / 1000 / WALK_SPEED_M_S + ty, x, W[oi[x], pi[y]], y)
                for x, tx in exits[a].items() for y, ty in ents[b].items() if (oi[x], pi[y]) in W]
        if ways:
            out[a, b] = min(ways, key=lambda w: w[0])
    return out


def in_station_transfers(stops: pd.DataFrame, pathways: pd.DataFrame, transfers: pd.DataFrame,
                         lines: dict[str, frozenset], how: dict[tuple[str, str], str], half: dict[str, float],
                         walker: Walker | None = None, board_wait: int | None = None) -> pd.DataFrame:
    """transfers.txt with the ``IN_STATION`` columns, and every change between two lines inside one station
    (``stations``) at the shorter of its time in ``transfers`` and the way out and back in (IS1). ``lines``: the lines
    at each rail stop point, a stop left out is a bus stop and its changes are not touched. Changes between two stop
    points of the same lines are marked and keep their time. ``how``: (from, to) -> where the time in ``transfers``
    comes from, else "rule". ``half``: stop point -> the seconds the change rule counts to walk half its platform when
    one gets off there (corrections.half_platform_s), counted on the way out too. None for a stop without a generated
    platform, whose length isn't known."""
    from .config import board_wait_s

    wait = board_wait_s() if board_wait is None else board_wait
    st_of = stations(stops, pathways)
    t = transfers.assign(**{c: "" for c in IN_STATION})
    hit = [a != b and a in lines and b in lines and a in st_of and st_of[a] == st_of.get(b)
           for a, b in zip(t.from_stop_id, t.to_stop_id)]
    sub = t[np.array(hit, bool)]
    pairs = list(zip(sub.from_stop_id, sub.to_stop_id))
    ways = out_and_in(stops, pathways, [(a, b) for a, b in pairs if lines[a] != lines[b]], walker)
    rows = []
    for (a, b), own in zip(pairs, sub.min_transfer_time):
        own = int(float(own))
        way = ways.get((a, b))
        s = None if way is None else round(half.get(a, 0.0) + way[0] + wait)
        out = s is not None and s < own
        rows.append([str(s if out else own), how.get((a, b), "rule"), str(own), way[1] if out else "", way[3] if out else ""])
    if rows:
        t.loc[sub.index, ["min_transfer_time", *IN_STATION]] = rows
    log.info("changes between rail stops inside a station: %d, %d out and back in", len(rows), sum(bool(r[3]) for r in rows))
    return t


def without_out_and_in(transfers: pd.DataFrame) -> pd.DataFrame:
    """transfers.txt with the changes inside a station at the station's own time, none out and back in: a step-free
    network's (step_free.filter_feed), where neither the way out nor the streets are known to be step-free. A feed
    without the ``IN_STATION`` columns (v9 and before) is left as it is."""
    if "exit_id" not in transfers:
        return transfers
    out = transfers.exit_id != ""
    t = transfers.copy()
    t.loc[out, "min_transfer_time"] = t.station_s[out]
    t.loc[out, ["exit_id", "entrance_id"]] = ""
    return t


def street_transfers(stops: pd.DataFrame, pathways: pd.DataFrame, transfers: pd.DataFrame,
                     walker: Walker | None = None, board_wait: int | None = None,
                     cap: dict[tuple[str, str], int] | None = None,
                     half: dict[str, float] | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(transfers.txt with every change between two stations timed through the streets, the detail of each such
    change: from, to, before_s, street_s, cap_s, after_s, exit, walk_m, entrance). Changes not linked or farther
    than LIMIT_MM keep their time (street_s empty). ``cap``: (from, to) -> the most a change may take (the
    maintainer's cap, NOTES.md 2026-12-22: IDFM's declared time less its planner margin, corrections.unpadded_s):
    the streets only shorten a change. ``half``: stop point -> the seconds to walk half its platform when one gets off
    there (corrections.half_platform_s), in street_s and under the cap. None for a bus stop."""
    from .config import board_wait_s

    wait = board_wait_s() if board_wait is None else board_wait
    st_of = stations(stops, pathways)
    t = transfers
    hit = [(a != b and a in st_of and b in st_of and st_of[a] != st_of[b])
           for a, b in zip(t.from_stop_id, t.to_stop_id)]
    sub = t[np.array(hit, bool)]
    ways = out_and_in(stops, pathways, list(zip(sub.from_stop_id, sub.to_stop_id)), walker)

    rows, new = [], t.min_transfer_time.astype(object)  # a string column is copied at every value written
    for i, a, b, before in zip(sub.index, sub.from_stop_id, sub.to_stop_id, sub.min_transfer_time):
        c = (cap or {}).get((a, b))
        r = {"from_stop_id": a, "to_stop_id": b, "before_s": int(float(before)), "street_s": None, "cap_s": c,
             "after_s": int(float(before))}
        if (a, b) in ways:
            s, x, m, y = ways[a, b]
            s += (half or {}).get(a, 0.0) + wait
            after = round(s) if c is None else min(round(s), int(c))
            new.at[i] = str(after)
            r |= {"street_s": round(s), "after_s": after, "exit": x, "walk_m": round(m / 1000), "entrance": y}
        rows.append(r)
    log.info("streets between stations: %d changes, %d timed", len(rows), sum(r["street_s"] is not None for r in rows))
    return t.assign(min_transfer_time=new.astype(t.min_transfer_time.dtype)), pd.DataFrame(rows)
