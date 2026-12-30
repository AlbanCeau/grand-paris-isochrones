"""The corrected feed: IDFM's GTFS with this project's sourced corrections (corrections/*.csv, corrections/README.md).

Every correction is a row in a table under corrections/, with its source. ``build(src, dst)`` copies the feed and
applies them, so R5 and the Rust engine read the same corrected file (identity tests stay valid). Not yet used by
the model: it switches to the corrected feed once, together with the transfer rule (NOTES.md, 2026-12-17), after a
preregistration and one rebuild of all networks.

The model uses the corrected feed (``feed_path``, built on first use by ``corrected_feed``) for the network in use
and as the base of every scenario's feed (scenarios.py, step_free.py).

Corrections so far:
- a full timetable (full_timetable.py, the maintainer's decision, NOTES.md 2026-12-22, feed v9): the feed corrected is
  IDFM's with the day's works undone and the lines without January trips put back, from trips of other days.
- a platform per line (SP1, the maintainer's rule, NOTES.md 2026-12-22, ``split``): where IDFM's feed puts lines on
  separate OSM tracks at one stop (Saint-Michel Notre-Dame B and C), each group of lines gets a stop of its own
  (IDFM's id + station_platforms.SPLIT_TAG + its lines), with its stop_times, a copy of the stop's pathways and
  transfers, and changes to the other group timed by the transfer rule. ``build`` works on that split feed.
- entrances.csv: entrances IDFM lists (Accès dataset) that its feed doesn't connect to a station's stop. Each gets
  an entrance -> stop pathway timed by the station walk (depth.station_rule, since v5; IDFM's own rule before, still
  measured by ``idfm_rule``): length = straight
  line x the median ratio of IDFM's pathways, time = length / their median speed. Station depth is not in that
  rule, as in IDFM's own pathways (results/depth/README.md).
- entrance_links_removed.csv: entrance -> stop pathways of IDFM's feed that lead nowhere real (an entrance linked to
  the wrong platform), removed in both directions (``removed_pathways``).
- depth (depth.py, the access rule): every entrance pathway of a stop with a platform depth gets S_PER_M seconds
  per metre added (both directions: the pathways are bidirectional). A stop with a depth but no pathway gets an
  entrance at its own position (CORR:E:<stop_id>) and a pathway of that vertical time alone: reaching it from the
  street then costs the street walk to the stop plus the climb, as through an entrance.
- generated platforms (station_platforms.py, ticket #50): every entrance pathway of a metro or RER stop point with
  a generated platform is timed by IDFM's rule on the straight line to the nearest point of that platform (the
  stretch of OSM track as long as the line's longest train, centred on the stop point), not to the stop point.
  Stop points without a sourced depth get one flight of stairs (depth.access_depths).
- transfers (the user's rule, 2026-12-20): every transfer between two metro or RER stop points with generated
  platforms is re-timed (``rule_transfers``): half the arriving platform's length walked at IDFM's speed (where one
  gets off, on average), then IDFM's rule on the straight line between the nearest points of the two platforms,
  plus 4 s per metre of max(TRANSFER_FLOOR_M, the depth difference) (one flight up and one down at least), plus
  the engine's 60 s boarding wait (engine.BOARD_WAIT_S: transfers.txt times are totals). IDFM's declared times
  are about 2.4 times longer (NOTES.md, 2026-12-20). Other transfers (buses, stops without a generated platform)
  keep IDFM's time less its planner margin (``unpadded_transfers``, corrected feed v9: 2 min, 3 min with a bus).
- lidar_access.csv (the user, 2026-12-21, ticket #58): entrance -> stop pathways whose vertical part the user took
  from a LiDAR HD measure he validated in 3D (lidar_review.py, results/lidar/<station>.json), each way on its own:
  4 s per metre the way climbs and descends (``lidar_pathways``). Such a pathway is split in two one-way pathways.
- changes between stations (street_changes.py, the maintainer's rule for feed v9): every change IDFM declares between
  two different stations (stop areas not joined by a shared entrance) is timed through the streets, half the arriving
  platform (after v9, ticket #80: ``half_platform_s``, nothing at a bus stop), out by the best exit, the shortest walk on the model's street graph, in by the best entrance, plus the boarding wait, capped by
  IDFM's declared time less its planner margin (``unpadded_s``: the streets only shorten a change).
- changes between lines inside a station (street_changes.in_station_transfers, the maintainer, NOTES.md 2026-12-24,
  IS1, ticket #80): the time above (the rule, or what holds in its place) or the way out and back in when that is
  shorter, with half the arriving platform walked as in the rule (``half_platform_s``). Between two platforms of the
  same lines, the time above. Marked in transfers.txt (street_changes.IN_STATION), so that the network build takes that time as it is.
- surface_transfers.csv: changes that go through the street (no corridor between the two stations, Pont Cardinet
  L <-> 14): half the arriving platform (after v9) + exit pathway + IDFM's rule on the straight line from the exit to the entrance + entrance pathway +
  the boarding wait, the best over exits and entrances, both ways.
- the way out (the maintainer, NOTES.md 2026-12-28, feed v12): from a generated platform to the street, half the platform more than the way in
  (``exit_pathways``, as in a change). Done last: the changes above add it themselves.
"""

from __future__ import annotations

import csv
import io
import math
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

from . import stop_times
from .config import PROCESSED, ROOT

TABLES = ROOT / "corrections"
VERSION = 12  # 12: the way out of a station counts half the platform (NOTES.md 2026-12-28). 11: the depths of the old line 11, line 12's extension and Villiers, whose platforms slide west (NOTES.md 2026-12-26, 27). 10: changes between lines inside a station, the rule or out and back in (IS1, ticket #80). 9: the full timetable (works undone, missing lines generated, one IDFM feed), the map's day the download day, changes without IDFM's planner margin, changes between stations through the streets (capped), a platform per line where lines share a stop (SP1), Saint-Michel, Pereire, Place des Fêtes, trams as rail stops. 8: the boarding wait in rule and street transfers is config.BOARD_WAIT_S, 10 s (ticket #52). 7: 3.5 m per flight, 7 m line 2 and 6 viaducts, the guides' floors x 3 m. 6: depths held inside RATP's station guide brackets (depth.bracketed). 5: the station walk (zigzag at the street speed). 2: generated platforms and one flight at least (ticket #50). 3: the transfer rule. 4: Transilien
# platforms, surface transfers. Bump when the code of a rule changes. A table that changes needs no bump: the feed's name follows it (versions.py)


def feed_path() -> Path:
    """The corrected feed, built or not (a file name of its own: r5py links its inputs by file name): the rules' number, then the
    version that follows from everything it is made from (versions.recipe)."""
    from . import versions

    return PROCESSED / "corrected" / f"IDFM-corrected-v{VERSION}-{versions.version(versions.recipe('current'))}-gtfs.zip"


def corrected_feed() -> Path:
    """The corrected feed, built if missing from IDFM's timetable without its works (full_timetable.feed, since v9). A table or a
    file that changes gives it another name (``feed_path``): the one before stays, for the networks built on it."""
    from . import full_timetable, versions
    from .network import record_day

    out = feed_path()
    if not out.exists():
        part = out.with_suffix(".part")
        build(full_timetable.feed(), part)
        versions.record(out, "current")
        record_day(out, full_timetable.DAY)  # the map's day, the download day (network.representative_weekday)
        part.rename(out)
    return out


SPLIT_VERSION = 3  # bump when station_platforms.split_lines or split() changes


def split_path(src: Path) -> Path:
    """Where ``src`` with a platform per line goes: named after it, its date and what splits it (versions.split)."""
    from . import versions

    return PROCESSED / "corrected" / "split" / f"{src.stem}-split{SPLIT_VERSION}-{versions.version(versions.split())}-{int(src.stat().st_mtime)}.zip"


def split_feed(src: Path) -> Path:
    """``src`` with a stop per line where IDFM shares one stop between lines on separate tracks (SP1, ``split``),
    built on first use (data/processed/corrected/split/)."""
    out = split_path(src)
    if not out.exists():
        part = out.with_suffix(".part")
        split(src, part)
        part.rename(out)
    return out


def split(src: Path, dst: Path) -> dict:
    """SP1 (the maintainer's rule, NOTES.md 2026-12-22): copy the feed ``src`` to ``dst`` with each group of lines
    station_platforms.split_lines splits off a shared stop moved to a stop of its own: IDFM's stop id +
    SPLIT_TAG + its lines, same name and parent station, placed where IDFM's point projects on the group's own
    track. Its lines' stop_times move to it. Every pathway of IDFM's stop is copied to it (the station walk then
    times each to its own platform), every transfer too (from, to, or both ends), and the changes between the
    split stops are added (timed later by the transfer rule). Returns {IDFM stop: [new stop ids]}."""
    from .station_platforms import SPLIT_TAG, split_lines

    groups = split_lines(src)
    moved = {}  # (IDFM stop, line) -> new stop
    new_ids = {}
    for sid, gs in groups.items():
        new_ids[sid] = []
        for g in gs[1:]:
            nid = sid + SPLIT_TAG + "-".join(g["lines"])
            new_ids[sid].append((nid, g))
            for x in g["lines"]:
                moved[(sid, x)] = nid
    variants = {sid: [sid] + [n for n, _ in v] for sid, v in new_ids.items()}
    with zipfile.ZipFile(src) as zf:
        def read(name, **kw):
            return pd.read_csv(zf.open(name), dtype=str, keep_default_na=False, **kw)
        stops, pathways, transfers = read("stops.txt"), read("pathways.txt"), read("transfers.txt")
        routes = read("routes.txt", usecols=["route_id", "route_short_name"])
        line_of = read("trips.txt", usecols=["trip_id", "route_id"]).merge(routes).set_index("trip_id").route_short_name
        pos = stops.set_index("stop_id")
        add = []
        for sid, v in new_ids.items():
            for nid, g in v:
                add.append({**pos.loc[sid].to_dict(), "stop_id": nid, "stop_lon": f"{g['lon']:.7f}",
                            "stop_lat": f"{g['lat']:.7f}"})
        stops = pd.concat([stops, pd.DataFrame(add, columns=stops.columns)], ignore_index=True)

        rows = []
        for r in pathways.to_dict("records"):
            rows.append(r)
            for end in ("from_stop_id", "to_stop_id"):
                for nid in variants.get(r[end], [])[1:]:
                    rows.append({**r, end: nid, "pathway_id": r["pathway_id"] + SPLIT_TAG + nid.rsplit(SPLIT_TAG, 1)[1]})
        pathways = pd.DataFrame(rows, columns=pathways.columns)

        rows, seen = [], set()
        for r in transfers.to_dict("records"):
            for a in variants.get(r["from_stop_id"], [r["from_stop_id"]]):
                for b in variants.get(r["to_stop_id"], [r["to_stop_id"]]):
                    rows.append({**r, "from_stop_id": a, "to_stop_id": b})
                    seen.add((a, b))
        for v in variants.values():  # the changes between the split stops, where IDFM declares none
            for a in v:
                for b in v:
                    if a != b and (a, b) not in seen:
                        rows.append({"from_stop_id": a, "to_stop_id": b, "transfer_type": "2", "min_transfer_time": "0"})
        transfers = pd.DataFrame(rows, columns=transfers.columns).fillna("")

        dst.parent.mkdir(parents=True, exist_ok=True)
        n_moved = 0
        with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as out:
            for info in zf.infolist():
                if info.filename in ("pathways.txt", "stops.txt", "transfers.txt"):
                    buf = io.StringIO()
                    {"pathways.txt": pathways, "stops.txt": stops, "transfers.txt": transfers}[info.filename].to_csv(
                        buf, index=False, quoting=csv.QUOTE_MINIMAL)
                    stop_times.put(out, info.filename, buf.getvalue())
                elif info.filename == "stop_times.txt":
                    (stop, ids), (trip, trips) = stop_times.columns(zf, "stop_id", "trip_id")
                    line = line_of.reindex(trips).to_numpy()
                    hit = np.flatnonzero(np.array([x in groups for x in ids], bool)[stop])
                    to = [(int(r), moved.get((ids[stop[r]], line[trip[r]]))) for r in hit]
                    to = [(r, new) for r, new in to if new is not None]
                    stop_times.replace(zf, out, "stop_id", to)
                    n_moved = len(to)
                else:
                    with zf.open(info) as f, out.open(info.filename, "w") as g:
                        while chunk := f.read(1 << 24):
                            g.write(chunk)
    return {"groups": groups, "new": {k: [n for n, _ in v] for k, v in new_ids.items()}, "stop_times_moved": n_moved}


def _m(la1: float, lo1: float, la2: float, lo2: float) -> float:
    x = math.radians(lo2 - lo1) * math.cos(math.radians((la1 + la2) / 2))
    return 6_371_000.0 * math.hypot(x, math.radians(la2 - la1))


def idfm_rule(stops: pd.DataFrame, pathways: pd.DataFrame) -> tuple[float, float]:
    """(length / straight line, metres per second): the medians over IDFM's entrance pathways."""
    pos = stops.set_index("stop_id")[["stop_lat", "stop_lon"]].astype(float)
    p = pathways[pathways.from_stop_id.isin(pos.index) & pathways.to_stop_id.isin(pos.index)]
    a, b = pos.loc[p.from_stop_id].to_numpy(), pos.loc[p.to_stop_id].to_numpy()
    straight = np.array([_m(*x, *y) for x, y in zip(a, b)])
    length, t = p.length.astype(float).to_numpy(), p.traversal_time.astype(float).to_numpy()
    ok = (straight > 5) & (t > 0)
    return float(np.median(length[ok] / straight[ok])), float(np.median(length[ok] / t[ok]))


def entrance_pathways(stops: pd.DataFrame, pathways: pd.DataFrame) -> pd.DataFrame:
    """The pathways corrections/entrances.csv adds, in pathways.txt's columns (bidirectional, as IDFM's)."""
    want = pd.read_csv(TABLES / "entrances.csv", dtype=str)
    from .depth import station_rule

    ratio, speed = station_rule()
    pos = stops.set_index("stop_id")[["stop_lat", "stop_lon"]].astype(float)
    have = set(zip(pathways.from_stop_id, pathways.to_stop_id))
    from .station_platforms import SPLIT_TAG

    split = [x for x in stops.stop_id if SPLIT_TAG in x]  # a split line's stop has its IDFM stop's entrances (SP1)
    want = pd.concat([want] + [want[want.stop_id == x.rsplit(SPLIT_TAG, 1)[0]].assign(stop_id=x) for x in split],
                     ignore_index=True)
    rows = []
    for r in want.itertuples():
        if (r.entrance_id, r.stop_id) in have:
            continue  # IDFM has added it since
        missing = [x for x in (r.entrance_id, r.stop_id) if x not in pos.index]
        if missing:
            raise ValueError(f"corrections/entrances.csv: {missing} not in stops.txt")
        length = ratio * _m(*pos.loc[r.entrance_id], *pos.loc[r.stop_id])
        rows.append(dict(pathway_id=f"CORR:{r.entrance_id}:{r.stop_id}", from_stop_id=r.entrance_id,
                         to_stop_id=r.stop_id, pathway_mode="1", is_bidirectional="1", length=f"{length:.2f}",
                         traversal_time=str(round(length / speed))))
    return pd.DataFrame(rows, columns=pathways.columns).fillna("")


def removed_pathways(pathways: pd.DataFrame) -> pd.DataFrame:
    """pathways without the entrance <-> stop links corrections/entrance_links_removed.csv lists (both directions)."""
    from .station_platforms import SPLIT_TAG

    gone = pd.read_csv(TABLES / "entrance_links_removed.csv", dtype=str)
    pairs = set(zip(gone.entrance_id, gone.stop_id)) | set(zip(gone.stop_id, gone.entrance_id))

    def base(x):  # a split line's stop (SP1) loses the links its IDFM stop loses
        return x.rsplit(SPLIT_TAG, 1)[0]
    hit = [(base(a), base(b)) in pairs for a, b in zip(pathways.from_stop_id, pathways.to_stop_id)]
    found = {frozenset(map(base, x)) for x, h in zip(zip(pathways.from_stop_id, pathways.to_stop_id), hit) if h}
    missing = [(e, s) for e, s in zip(gone.entrance_id, gone.stop_id) if frozenset((e, s)) not in found]
    if missing:
        raise ValueError(f"corrections/entrance_links_removed.csv: no pathway for {missing}")
    return pathways[[not h for h in hit]]


def platform_pathways(stops: pd.DataFrame, pathways: pd.DataFrame, gen: dict) -> pd.DataFrame:
    """Every entrance pathway re-timed by the station walk (depth.station_rule) on the straight line from the
    entrance to the nearest point of the stop's generated platform (ticket #50), or to the stop point without one."""
    from .depth import station_rule
    from .station_platforms import nearest_any_m, nearest_m

    ratio, speed = station_rule()
    pos = stops.set_index("stop_id")
    kind = pos.location_type.fillna("0")
    p = pathways.copy()
    for i, r in zip(p.index, p.itertuples()):
        a, b = r.from_stop_id, r.to_stop_id
        e, sid = (a, b) if kind.get(a) == "2" else (b, a)
        if kind.get(e) != "2" or kind.get(sid) == "2" or sid not in pos.index:
            continue
        elon, elat = float(pos.at[e, "stop_lon"]), float(pos.at[e, "stop_lat"])
        length = ratio * (nearest_any_m(elon, elat, gen[sid]) if sid in gen else
                          nearest_m(elon, elat, [(float(pos.at[sid, "stop_lon"]), float(pos.at[sid, "stop_lat"]))]))
        p.at[i, "length"] = f"{length:.2f}"
        p.at[i, "traversal_time"] = str(round(length / speed))
    return p


TRANSFER_FLOOR_M = 8.0  # one flight up, one flight down (the user, 2026-12-20)
def board_wait_s() -> int:
    """config.board_wait_s: transfers.txt times include the engine's boarding wait (ticket #52)."""
    from .config import board_wait_s as w

    return w()


def half_platform_s(a: dict, ratio: float, speed: float) -> float:
    """Half the generated platform one gets off at, walked as a zigzag: the first term of ``rule_transfer_s``."""
    return ratio * a["length"] / 2 / speed


def rule_transfer_s(a: dict, b: dict, depth_a: float, depth_b: float, ratio: float, speed: float) -> int:
    """The transfer rule from generated platform a to b (station_platforms.generated entries), in seconds: half the
    arriving platform, then the straight line between the platforms, both walked as a zigzag (ratio)."""
    from shapely.geometry import LineString

    from .depth import vertical_s
    from .station_platforms import M_LAT, shapes

    c = math.cos(math.radians(48.85))
    gap = min(LineString([(x * M_LAT * c, y * M_LAT) for x, y in pa]).distance(
              LineString([(x * M_LAT * c, y * M_LAT) for x, y in pb])) for pa in shapes(a) for pb in shapes(b))
    walk = ratio * (a["length"] / 2 + gap) / speed
    return round(walk) + vertical_s(max(TRANSFER_FLOOR_M, abs(depth_a - depth_b))) + board_wait_s()


def rule_transfers(stops: pd.DataFrame, pathways: pd.DataFrame, transfers: pd.DataFrame, gen: dict,
                   depths: pd.DataFrame) -> pd.DataFrame:
    """transfers.txt with every transfer between two stop points with generated platforms re-timed by the rule."""
    from .depth import station_rule

    ratio, speed = station_rule()
    dep = dict(zip(depths.stop_id, depths.depth_m.astype(float)))
    t = transfers.copy()
    hit = t.from_stop_id.isin(gen.keys()) & t.to_stop_id.isin(gen.keys()) & (t.from_stop_id != t.to_stop_id)
    t.loc[hit, "min_transfer_time"] = [
        str(rule_transfer_s(gen[a], gen[b], dep.get(a, 0.0), dep.get(b, 0.0), ratio, speed))
        for a, b in zip(t.from_stop_id[hit], t.to_stop_id[hit])]
    return t


PLANNER_MARGIN_S = 120  # IDFM's declared time = PRIM's walk + 2 min between rail, metro, tram and cable stops
PLANNER_MARGIN_BUS_S = 180  # + 3 min with a bus (most bus changes: results/prim_margins, NOTES.md 2026-12-21)


def unpadded_transfers(transfers: pd.DataFrame, declared: pd.DataFrame, rail_stops: set[str]) -> pd.DataFrame:
    """transfers.txt with IDFM's planner margin taken out of the declared times the model still uses (the user,
    2026-12-21: "let's delete the time penalty for changes"): every change left as IDFM declares it (not re-timed by
    the rule) becomes the walk, the declared time less PLANNER_MARGIN_S (PLANNER_MARGIN_BUS_S when one end is not a
    rail stop: a bus), at least 0, plus the boarding wait. The engine still takes the street walk where it is longer
    (engine.with_idfm_transfers). ``declared``: the raw feed's transfers.txt. ``rail_stops``: the stop points of
    metro, RER, Transilien, tram and cable lines (depth._stop_lines)."""
    t = transfers.copy()
    raw = dict(zip(zip(declared.from_stop_id, declared.to_stop_id), declared.min_transfer_time))
    same = [raw.get((a, b)) == x for a, b, x in zip(t.from_stop_id, t.to_stop_id, t.min_transfer_time)]
    hit = pd.Series(same, index=t.index) & (t.from_stop_id != t.to_stop_id)
    rail = t.from_stop_id.isin(rail_stops) & t.to_stop_id.isin(rail_stops)
    t.loc[hit, "min_transfer_time"] = [str(unpadded_s(x, r)) for x, r in
                                       zip(t.min_transfer_time[hit].astype(float), rail[hit])]
    return t


def unpadded_s(declared_s: float, rail: bool) -> int:
    """IDFM's declared time less its planner margin (PLANNER_MARGIN_S between rail stops, PLANNER_MARGIN_BUS_S with
    a bus), at least 0, plus the boarding wait."""
    margin = PLANNER_MARGIN_S if rail else PLANNER_MARGIN_BUS_S
    return int(round(max(float(declared_s) - margin, 0.0))) + board_wait_s()


def unpadded_caps(declared: pd.DataFrame, rail_stops: set[str]) -> dict[tuple[str, str], int]:
    """(from, to) -> unpadded_s of each declared change: the cap of a change through the streets (the maintainer,
    NOTES.md 2026-12-22)."""
    return {(a, b): unpadded_s(x, a in rail_stops and b in rail_stops)
            for a, b, x in zip(declared.from_stop_id, declared.to_stop_id, declared.min_transfer_time.astype(float))}


def surface_transfers(stops: pd.DataFrame, pathways: pd.DataFrame, transfers: pd.DataFrame,
                      stop_lines: pd.DataFrame, rule: tuple[float, float], half: dict[str, float]) -> pd.DataFrame:
    """transfers.txt with the changes of surface_transfers.csv timed through the street (both ways), with ``half`` the
    platform one gets off at (stop point -> seconds, ``half_platform_s``). rule: the station walk's (ratio, speed), depth.station_rule (the street between two entrances is walked the same way)."""
    from .depth import key

    want = pd.read_csv(TABLES / "surface_transfers.csv", dtype=str)
    ratio, speed = rule
    pos = stops.set_index("stop_id")
    kind = pos.location_type.fillna("0")
    out_of, in_to = {}, {}  # stop -> {entrance: seconds}
    for a, b, t, bi in zip(pathways.from_stop_id, pathways.to_stop_id, pathways.traversal_time.astype(float),
                           pathways.is_bidirectional):
        for x, y, ok in ((a, b, True), (b, a, bi == "1")):
            if not ok:
                continue
            if kind.get(x) == "2" and kind.get(y) != "2":
                in_to.setdefault(y, {})[x] = min(t, in_to.get(y, {}).get(x, 1e9))
            if kind.get(y) == "2" and kind.get(x) != "2":
                out_of.setdefault(x, {})[y] = min(t, out_of.get(x, {}).get(y, 1e9))

    def ll(i):
        return float(pos.at[i, "stop_lat"]), float(pos.at[i, "stop_lon"])

    def street(a, b):
        return min((ta + ratio * _m(*ll(x), *ll(y)) / speed + tb, x, y)
                   for x, ta in out_of.get(a, {}).items() for y, tb in in_to.get(b, {}).items())

    t = transfers.copy()
    sl = stop_lines.assign(k=stop_lines.stop_name.map(key))
    for r in want.itertuples():
        side = [set(sl.stop_id[(sl.k == key(r.station)) & (sl.line == x)]) for x in (r.from_line, r.to_line)]
        if not all(side):
            raise ValueError(f"corrections/surface_transfers.csv: no stop for {r.station} {r.from_line}/{r.to_line}")
        done = 0
        for a_side, b_side in ((side[0], side[1]), (side[1], side[0])):
            hit = t.from_stop_id.isin(a_side) & t.to_stop_id.isin(b_side)
            for i in t.index[hit]:
                secs, _, _ = street(t.at[i, "from_stop_id"], t.at[i, "to_stop_id"])
                t.at[i, "min_transfer_time"] = str(round(secs + half.get(t.at[i, "from_stop_id"], 0.0)) + board_wait_s())
                done += 1
        if not done:
            raise ValueError(f"corrections/surface_transfers.csv: no transfer in the feed for {r.station}")
    return t


def depth_pathways(stops: pd.DataFrame, pathways: pd.DataFrame, depths: pd.DataFrame) -> tuple[pd.DataFrame, ...]:
    """(pathways with the vertical time added, entrances to add, pathways to add): the access rule (depth.py)."""
    from .depth import vertical_s

    v = dict(zip(depths.stop_id, depths.depth_m.map(vertical_s)))
    kind = stops.set_index("stop_id").location_type.fillna("0")
    p = pathways.copy()
    stop_end = p.to_stop_id.where(p.to_stop_id.isin(v.keys()), p.from_stop_id)
    other = p.from_stop_id.where(stop_end == p.to_stop_id, p.to_stop_id)
    hit = stop_end.isin(v.keys()) & (other.map(kind) == "2")
    p.loc[hit, "traversal_time"] = (p.loc[hit, "traversal_time"].astype(float).round().astype(int)
                                    + stop_end[hit].map(v)).astype(str)
    reached = set(stop_end[hit])
    pos = stops.set_index("stop_id")
    new_e, new_p = [], []
    for sid, sec in v.items():
        if sid in reached or sid not in pos.index:
            continue
        e = f"CORR:E:{sid}"
        new_e.append(dict(stop_id=e, stop_name=f"{pos.at[sid, 'stop_name']} (accès)", stop_lat=pos.at[sid, "stop_lat"],
                          stop_lon=pos.at[sid, "stop_lon"], location_type="2",
                          parent_station=pos.at[sid, "parent_station"] if "parent_station" in pos else ""))
        new_p.append(dict(pathway_id=f"CORR:{e}:{sid}", from_stop_id=e, to_stop_id=sid, pathway_mode="1",
                          is_bidirectional="1", length="0", traversal_time=str(sec)))
    return p, pd.DataFrame(new_e).reindex(columns=stops.columns).fillna(""), \
        pd.DataFrame(new_p).reindex(columns=pathways.columns).fillna("")


LIDAR_ACCESS = TABLES / "lidar_access.csv"
LIDAR_FIELDS = ["entrance_id", "stop_id", "way", "vertical_m", "up_m", "down_m", "net_m", "how", "station", "platform",
                "flown", "measured_at", "applied_at"]


def lidar_access(path: Path | None = None) -> dict[tuple[str, str, str], float]:
    """(entrance, stop, "in" or "out") -> the metres climbed and descended that way, measured in LiDAR HD."""
    path = path or LIDAR_ACCESS
    if not path.exists():
        return {}
    t = pd.read_csv(path, dtype=str, keep_default_na=False)
    return {(r.entrance_id, r.stop_id, r.way): float(r.vertical_m) for r in t.itertuples()}


def lidar_pathways(pathways: pd.DataFrame, walked: pd.DataFrame, depths: pd.DataFrame,
                   measured: dict[tuple[str, str, str], float]) -> pd.DataFrame:
    """The entrance pathways with a measured vertical part (lidar_access.csv): the walk (``walked``, before the
    depth's vertical time) plus 4 s per metre measured, each way. A two-way pathway with one becomes two one-way
    pathways (the second's id ends in ":out" or ":in"). The ways not measured keep the depth's vertical time."""
    from .depth import vertical_s

    if not measured:
        return pathways
    keys = {(e, s) for e, s, _ in measured}
    v = dict(zip(depths.stop_id, depths.depth_m.map(vertical_s)))
    walk = dict(zip(walked.pathway_id, walked.traversal_time))
    rows = []
    for r in pathways.to_dict("records"):
        a, b = r["from_stop_id"], r["to_stop_id"]
        e, s = (a, b) if (a, b) in keys else (b, a) if (b, a) in keys else (None, None)
        if e is None or r["pathway_id"] not in walk:
            rows.append(r)
            continue
        base = int(round(float(walk[r["pathway_id"]] or 0)))

        def t(way: str) -> str:
            m = measured.get((e, s, way))
            return str(base + (vertical_s(m) if m is not None else v.get(s, 0)))

        here = "in" if a == e else "out"  # the way the row goes
        rows.append({**r, "traversal_time": t(here), "is_bidirectional": "0"})
        if r["is_bidirectional"] == "1":
            back = "out" if here == "in" else "in"
            rows.append({**r, "pathway_id": f"{r['pathway_id']}:{back}", "from_stop_id": b, "to_stop_id": a,
                         "traversal_time": t(back), "is_bidirectional": "0"})
    return pd.DataFrame(rows, columns=pathways.columns)


def exit_pathways(pathways: pd.DataFrame, half: dict[str, float]) -> pd.DataFrame:
    """The pathways with ``half`` (stop -> the seconds to walk half its platform, ``half_platform_s``) added to every way out of these
    stops, none to the ways in. A two-way pathway becomes two one-way ones, as in ``lidar_pathways``. For the feed only,
    after the changes are timed: they add it to a pathway's way out themselves."""
    rows = []
    for r in pathways.to_dict("records"):
        a, b = r["from_stop_id"], r["to_stop_id"]
        t = lambda s: str(int(round(float(r["traversal_time"] or 0) + half[s])))  # noqa: E731, B023
        two = r["is_bidirectional"] == "1"
        if a in half:
            rows.append({**r, "traversal_time": t(a), "is_bidirectional": "0"})
            if two:
                rows.append({**r, "pathway_id": f"{r['pathway_id']}:in", "from_stop_id": b, "to_stop_id": a, "is_bidirectional": "0"})
        elif b in half and two:
            rows += [{**r, "is_bidirectional": "0"},
                     {**r, "pathway_id": f"{r['pathway_id']}:out", "from_stop_id": b, "to_stop_id": a, "traversal_time": t(b),
                      "is_bidirectional": "0"}]
        else:
            rows.append(r)
    return pd.DataFrame(rows, columns=pathways.columns)


def build(src: Path, dst: Path) -> dict:
    """Copy the feed ``src`` to ``dst`` with the corrections applied. Returns what was added."""
    from .depth import access_depths
    from .station_platforms import SPLIT_TAG, generated

    src = split_feed(src)  # SP1: a stop per line where lines of one stop run on separate tracks
    with zipfile.ZipFile(src) as zf:
        stops = pd.read_csv(zf.open("stops.txt"), dtype=str, keep_default_na=False)
        pathways = pd.read_csv(zf.open("pathways.txt"), dtype=str, keep_default_na=False)
        from .depth import station_rule

        rule = station_rule()
        pathways = removed_pathways(pathways)
        added = entrance_pathways(stops, pathways)
        timed = platform_pathways(stops, pd.concat([pathways, added], ignore_index=True), generated(src))
        depths = access_depths(src)
        declared = pd.read_csv(zf.open("transfers.txt"), dtype=str, keep_default_na=False)
        transfers = rule_transfers(stops, pathways, declared, generated(src), depths)
        sib = [(a, b) for a, b in zip(declared.from_stop_id, declared.to_stop_id) if a != b and SPLIT_TAG in a + b
               and a.split(SPLIT_TAG)[0] == b.split(SPLIT_TAG)[0]]
        if missing := [x for x in sib if not set(x) <= generated(src).keys()]:
            raise ValueError(f"SP1: changes between split stops without a platform for the transfer rule: {missing}")
        pathways, new_stops, new_pathways = depth_pathways(stops, timed, depths)
        pathways = lidar_pathways(pathways, timed, depths, lidar_access())
        stops = pd.concat([stops, new_stops])
        pathways = pd.concat([pathways, new_pathways])
        from .depth import _stop_lines

        transfers = unpadded_transfers(transfers, declared, set(_stop_lines(src).stop_id))
        how = {(a, b): "declared" for a, b in zip(transfers.from_stop_id, transfers.to_stop_id)
               if not {a, b} <= generated(src).keys()}
        before, half = transfers, {s: half_platform_s(g, *rule) for s, g in generated(src).items()}
        transfers = surface_transfers(stops, pathways, transfers, _stop_lines(src), rule, half)
        hit = before.min_transfer_time != transfers.min_transfer_time
        how |= dict.fromkeys(zip(transfers.from_stop_id[hit], transfers.to_stop_id[hit]), "surface")
        transfers, streets = street_changes(stops, pathways, transfers,
                                            unpadded_caps(declared, set(_stop_lines(src).stop_id)), half)
        transfers = in_station_changes(stops, pathways, transfers, _stop_lines(src), how, half)
        pathways = exit_pathways(pathways, half)  # last: the changes count it themselves
        dst.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as out:
            for info in zf.infolist():
                if info.filename in ("pathways.txt", "stops.txt", "transfers.txt"):
                    buf = io.StringIO()
                    {"pathways.txt": pathways, "stops.txt": stops, "transfers.txt": transfers}[info.filename].to_csv(
                        buf, index=False, quoting=csv.QUOTE_MINIMAL)
                    stop_times.put(out, info.filename, buf.getvalue())
                else:
                    with zf.open(info) as f, out.open(info.filename, "w") as g:
                        while chunk := f.read(1 << 24):
                            g.write(chunk)
    return {"pathways": added, "depth_entrances": new_stops, "depth_pathways": new_pathways, "depths": depths,
            "streets": streets}


def street_changes(stops: pd.DataFrame, pathways: pd.DataFrame, transfers: pd.DataFrame,
                   cap: dict[tuple[str, str], int] | None = None, half: dict[str, float] | None = None):
    """(transfers, detail) with the changes between two stations timed through the streets (street_changes.py,
    the maintainer's rule for feed v9), on the streets of a bundle of IDFM's own feed (``street_changes.street_graph``,
    built from OpenStreetMap first if missing): the feed doesn't depend on a bundle. Raises if they can't be built."""
    from .street_changes import Walker, street_transfers

    return street_transfers(stops, pathways, transfers, Walker(), cap=cap, half=half)


def in_station_changes(stops: pd.DataFrame, pathways: pd.DataFrame, transfers: pd.DataFrame, stop_lines: pd.DataFrame,
                       how: dict[tuple[str, str], str], half: dict[str, float]) -> pd.DataFrame:
    """transfers.txt with the changes between two lines inside a station at the rule's time or out and back in, the
    shorter, those between two platforms of the same lines at the rule's, all marked (street_changes.in_station_transfers), on the same streets as ``street_changes``."""
    from .street_changes import Walker, in_station_transfers

    lines = {s: frozenset(x) for s, x in stop_lines.groupby("stop_id").line}
    return in_station_transfers(stops, pathways, transfers, lines, how, half, Walker())
