"""The routing engine: R5's travel time computation ported to Rust (rust/idf_raptor),
fed with R5's data (r5_export) and byte-identical to it (r5_reference;
scripts/verify_fastraptor.py).

For one origin: the walk search from the clicked point (``access``: R5 snaps
the point, the search runs in Rust), the transit search (``route``, or
``route_gpu``/``travel_times_gpu`` for batches on the GPU) over the day's
timetable (``export_transit``), then propagation to every destination point
(``propagate``) through the point set's egress table (``export_egress``).
``prepare`` + ``propagate`` = ``travel_times_minutes``, R5's TravelTimeComputer.
Travel times are in seconds, shape (minutes, stops), row 0 = latest departure
minute, unreached = 2**31 - 1; propagated results are whole minutes.

No Java is imported here: Java objects (requests, point sets) pass through, and
a cache miss asks r5_export (with the network loaded in R5). The bundle module
answers the same queries without any JVM, from arrays saved once
(``walk_from_split`` and the filters below are shared with it).

Only scheduled trips are ported (no frequency-based trips / Monte Carlo
draws). ``export_transit`` refuses networks that have frequencies.
"""

from __future__ import annotations

import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace

import numpy as np

from . import r5_export
from .config import CACHE, UNREACHED, WALK_MM_PER_S  # noqa: F401 (UNREACHED: part of the engine's API)
from .r5_export import DAY_S, NEXT_DAY_S, SERVICE_DAYS  # noqa: F401 (part of the engine's API)

log = logging.getLogger(__name__)

_LOCK = threading.Lock()  # one export at a time when called from parallel threads


def walk_speed_mm_per_s(task) -> int:
    """``(int) (request.walkSpeed * 1000)`` with Java's float32 arithmetic."""
    return _float32_mm(task.walkSpeed)


def _float32_mm(speed_m_per_s: float) -> int:
    """``(int) (floatSpeed * 1000)`` with Java's float32 arithmetic."""
    return int(np.float32(speed_m_per_s) * np.float32(1000))


def _r5_search_limit(task, walk_minutes: int) -> int:
    """TravelTimeComputer's access search limit for a given walking cap."""
    limit = int(task.maxTripDurationMinutes) * 60
    if task.hasTransit():
        limit = min(limit, walk_minutes * 60)
    return limit


# --------------------------------------------------------------------------- #
# Transfer times
# --------------------------------------------------------------------------- #
# "r5": R5's own transfers, a walk along the streets between two stops (plus the
# 1-minute boarding wait every boarding gets). Byte-identical to R5.
# "idfm": also IDFM's declared minimum transfer times (GTFS transfers.txt, 191k
# stop pairs, median 5.7 min), which include corridors, stairs and platform depth
# and are what IDFM's own planner uses. A transfer then takes at least the
# declared time; pairs R5 had not linked are added. Changes between two rail stops
# inside one station take the feed's time exactly (ticket #80). Checked against PRIM in
# scripts/validate_prim_pairs.py.
TRANSFERS = ("r5", "idfm")
# IDFM's times are turned into an equivalent walking distance at the default
# walking speed (config.WALK_MM_PER_S), so they are exact at that speed, scale
# with the walking speed and obey the transfer walking limit.
BOARD_WAIT_S = 60  # R5's MINIMUM_BOARD_WAIT_SEC (config.R5_BOARD_WAIT_S). The model's: config.board_wait_s(), part of
# every transfer time in transfers.txt (ticket #52)


def idfm_transfers():
    """IDFM's transfers.txt as R5 stop indices: from, to, seconds (min_transfer_time), inside (1: a change
    between two rail stops inside one station, marked by the corrected feed, street_changes.IN_STATION. 0 on a feed without
    the mark)."""
    import pandas as pd

    from .network import read_gtfs, stop_index

    t = read_gtfs("transfers.txt")
    t = t[t.transfer_type == "2"]  # 2 = minimum transfer time; the feed has no other kind
    ids = stop_index()
    out = pd.DataFrame({"from": t.from_stop_id.map(ids), "to": t.to_stop_id.map(ids),
                        "seconds": t.min_transfer_time.astype(float),
                        "inside": t.in_station.fillna("").ne("") if "in_station" in t else False})
    return out.dropna().astype(np.int64).query("`from` != `to`")


def with_idfm_transfers(arrays: dict) -> dict:
    """Street transfers lengthened to IDFM's minimum transfer times (see TRANSFERS). A change between two rail stops
    inside one station takes the feed's time as it is, shorter than the street walk or not (ticket #80)."""
    import pandas as pd

    off, flat = arrays["street_transfer_offsets"], arrays["street_transfers"].reshape(-1, 2)
    r5 = pd.DataFrame({"from": np.repeat(np.arange(len(off) - 1), np.diff(off) // 2),
                       "to": flat[:, 0].astype(np.int64), "mm": flat[:, 1].astype(np.int64)})
    idfm = idfm_transfers()
    from .config import board_wait_s

    idfm["idfm_mm"] = np.maximum(idfm.seconds - board_wait_s(), 0) * WALK_MM_PER_S
    m = r5.merge(idfm[["from", "to", "idfm_mm", "inside"]], on=["from", "to"], how="outer")
    m["mm"] = np.where(m.inside == 1, m.idfm_mm, np.fmax(m.mm, m.idfm_mm)).astype(np.int64)
    m = m.sort_values(["from", "to"], kind="stable")
    counts = np.bincount(m["from"], minlength=len(off) - 1) * 2
    offsets = np.zeros(len(off), np.int64)
    offsets[1:] = np.cumsum(counts)
    if m.mm.max() >= 2**31:
        raise OverflowError("transfer distance does not fit in int32")
    return arrays | {"street_transfer_offsets": offsets,
                     "street_transfers": np.c_[m.to, m.mm].astype(np.int32).ravel()}


_TRANSIT: dict[tuple, object] = {}


def export_transit(task, transfers: str = "r5", service_days: str = "r5"):
    """``idf_raptor.Transit`` for the task's date and transit modes (cached).
    ``transfers``: "r5" (R5's own, the default) or "idfm" (see TRANSFERS).
    ``service_days``: "r5" (the default) or "span" (see r5_export.SERVICE_DAYS)."""
    import idf_raptor

    if transfers not in TRANSFERS:
        raise ValueError(f"transfers must be one of {TRANSFERS}")
    key = (str(task.date), tuple(sorted(str(m) for m in task.transitModes)), transfers, service_days)
    with _LOCK:
        if key not in _TRANSIT:
            arrays = r5_export.export_arrays(task, service_days)
            from . import config, step_free

            if step_free.is_step_free(config.SCENARIO):  # everyone's walking transfers between kept stops
                arrays = step_free.with_base_transfers(arrays, config.SCENARIO)
            if transfers == "idfm":
                arrays = with_idfm_transfers(arrays)
            _TRANSIT[key] = idf_raptor.Transit(**arrays)
        return _TRANSIT[key]


# --------------------------------------------------------------------------- #
# The walk from the origin (R5's StreetRouter, ported)
# --------------------------------------------------------------------------- #
@dataclass
class Access:
    """Walk times from the origin to transit stops, from the street search."""

    jmap: object  # Java TIntIntMap as R5 passes it to FastRaptorWorker (None: built when needed)
    stops: np.ndarray
    seconds: np.ndarray
    router: object = None  # R5 StreetRouter after routing (access_r5 only)
    vertex_times: np.ndarray | None = None  # seconds to every street vertex (Rust search)
    split: tuple | None = None  # origin split: (edge, distance0_mm, distanceToEdge_mm)
    initial: dict | None = None  # the search's initial states, vertex -> seconds


def walk_from_split(split: dict, graph, on_street_speed: float, off_street_mm_per_s: int,
                    limit_s: int) -> tuple[np.ndarray, dict[int, int]]:
    """R5's StreetRouter from a snapped origin (``split``, as r5_export.find_split
    or idf_raptor.Snapper give it): the off-street walk to the edge in whole
    seconds, then along the edge to each end in whole metres and float32
    arithmetic, truncated; then the walk search (``graph``: idf_raptor.WalkGraph)
    below ``limit_s``. Returns seconds to every vertex and the initial states."""
    speed = np.float32(on_street_speed)
    off = split["distance_to_edge_mm"] // off_street_mm_per_s
    t1 = off + int(np.float32(split["distance1_mm"] // 1000) / speed)
    t0 = off + int(np.float32(split["distance0_mm"] // 1000) / speed)
    v0, v1 = split["vertex0"], split["vertex1"]
    initial = {v0: t0}
    initial[v1] = min(t1, initial.get(v1, t1))
    times = graph.walk_times([(v1, t1), (v0, t0)], float(speed), int(limit_s) if limit_s > 0 else 2**31 - 1)
    return times, initial


def reached_stops(vertex_times: np.ndarray, stop_vertex: np.ndarray, stop: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(stops, seconds) reached by a walk search (stops at their street vertex; -1, a stop without a street: never)."""
    at_stops = np.where(stop_vertex >= 0, vertex_times[stop_vertex], UNREACHED)
    reached = at_stops != UNREACHED
    return stop[reached], at_stops[reached]


def cut_vertex_times(vertex_times: np.ndarray, initial: dict[int, int], limit_s: int) -> np.ndarray:
    """A wider search's vertex times as R5's search limited to ``limit_s`` gives
    them: strictly below the limit, except that R5 keeps its two initial states
    (the ends of the origin's edge) whatever the limit, and times cells from them."""
    out = np.where(vertex_times < limit_s, vertex_times, UNREACHED).astype(np.int32)
    if (vertex_times != UNREACHED).sum() != (out != UNREACHED).sum():
        for v, t in initial.items():
            if out[v] == UNREACHED:
                out[v] = t
    return out


_WALK: dict = {}


def _walk_graph():
    """The Rust walk graph and the stop at each street vertex (built once)."""
    import idf_raptor

    from .network import load_network

    with _LOCK:
        if not _WALK:
            net = load_network()._transport_network
            _WALK["graph"] = idf_raptor.WalkGraph(*r5_export.walk_graph_arrays(net))
            _WALK["stop_vertex"], _WALK["stop"] = r5_export.stop_vertex_arrays(net)
        return _WALK


def access(task, lat: float | None = None, lon: float | None = None, limit_s: int | None = None) -> Access | None:
    """The walk access search in Rust (``streets::walk_times``), identical to
    ``r5_reference.access_r5``: R5 still finds the origin's point on its edge
    (findSplit), the search itself and the stop lookup run in Rust and numpy.

    ``limit_s`` overrides the search time limit (as in ``access_r5``). Returns
    None when the origin can't be linked to the street network."""
    if lat is not None:
        task.fromLat, task.fromLon = lat, lon
    split = r5_export.find_split(task.fromLat, task.fromLon)
    if split is None:
        return None
    w = _walk_graph()
    if limit_s is None:
        limit_s = _r5_search_limit(task, int(task.maxWalkTime))
    vt, initial = walk_from_split(split, w["graph"], r5_export.walk_speed_on_street(task), walk_speed_mm_per_s(task),
                                  limit_s)
    stops, secs = reached_stops(vt, w["stop_vertex"], w["stop"])
    return Access(None, stops, secs, vertex_times=vt,
                  split=(split["edge"], split["distance0_mm"], split["distance_to_edge_mm"]), initial=initial)


@dataclass(frozen=True)
class WalkLimits:
    """Separate walking caps in minutes. R5 uses one (``maxWalkTime``) for all.

    - access: origin to the first stop
    - egress: last stop to the destination cell
    - transfer: stop to stop between rides
    - direct: walking all the way, without transit
    With all four equal to R5's ``maxWalkTime`` the result is identical to R5.
    Note that R5's precomputed tables also cap egress at 2 km and transfers at
    1 km of walking, whatever the limits here.
    """

    access: int
    egress: int
    transfer: int
    direct: int

    @classmethod
    def uniform(cls, minutes: int) -> WalkLimits:
        return cls(minutes, minutes, minutes, minutes)


# --------------------------------------------------------------------------- #
# Transit search
# --------------------------------------------------------------------------- #
def route(transit, task, acc: Access, transfer_walk_minutes: int | None = None, stop_major: bool = False) -> np.ndarray:
    """The Rust port: travel times (s) to every stop, shape (minutes, stops),
    or (stops, minutes) with ``stop_major`` (what GPU propagation reads).
    ``transfer_walk_minutes`` overrides ``task.maxWalkTime`` for transfers."""
    return transit.route(
        acc.stops,
        acc.seconds,
        from_time=int(task.fromTime),
        to_time=int(task.toTime),
        max_rides=int(task.maxRides),
        max_trip_duration_minutes=int(task.maxTripDurationMinutes),
        walk_speed_mm_per_s=walk_speed_mm_per_s(task),
        max_walk_time_minutes=int(task.maxWalkTime) if transfer_walk_minutes is None else transfer_walk_minutes,
        board_wait_sec=_board_wait(),
        stop_major=stop_major,
    )


def route_gpu(transit, task, accs: list[Access], transfer_walk_minutes: int | None = None) -> np.ndarray:
    """GPU transit search for several origins sharing ``task``'s parameters:
    (origins, stops, minutes) seconds, identical to ``route(..., stop_major=True)``."""
    return transit.route_gpu(
        [(a.stops, a.seconds) for a in accs],
        from_time=int(task.fromTime),
        to_time=int(task.toTime),
        max_rides=int(task.maxRides),
        max_trip_duration_minutes=int(task.maxTripDurationMinutes),
        walk_speed_mm_per_s=walk_speed_mm_per_s(task),
        max_walk_time_minutes=int(task.maxWalkTime) if transfer_walk_minutes is None else transfer_walk_minutes,
        board_wait_sec=_board_wait(),
    )


def _board_wait() -> int:
    from .config import board_wait_s

    return board_wait_s()


# --------------------------------------------------------------------------- #
# Propagation to destination points (R5 PerTargetPropagater + TravelTimeReducer)
# --------------------------------------------------------------------------- #
_GPU_ORDER: dict[int, np.ndarray] = {}
_EGRESS: dict[tuple, object] = {}


def export_egress(pointset, pathways: bool = False):
    """``idf_raptor.Egress`` for an R5 point set: its WALK linkage and egress
    cost table, as R5's PerTargetPropagater reads them (~5 s, cached per point set).
    ``pathways=True``: stops with exit pathways walk from their exits instead
    (stations.egress_table_with_exits; not R5's result any more)."""
    import idf_raptor

    from .network import scrub_java

    key = (int(pointset.hashCode()), pathways)
    with _LOCK:
        if key not in _EGRESS:
            a = _egress_arrays_cached(pointset)  # from disk: the numpy copy is dropped once Rust has it
            table = (a["offsets"], a["stops"], a["costs"])
            if a.get("cells"):  # stop medians: the exits are in them already, and cells leave by their own (a["leaving"])
                _CELL_TABLE[key[0]] = a["leaving"]
            elif pathways:
                from . import stations

                if (key[0], False) not in _EGRESS:
                    _EGRESS[(key[0], False)] = idf_raptor.Egress(*a["link"], *table)
                table = stations.egress_table_with_exits(*table, _EGRESS[(key[0], False)], len(a["link"][0]))
            _EGRESS[key] = idf_raptor.Egress(*a["link"], *table)
            _TABLES[key] = (a["link"], table)  # for pruned copies (pruned_egress)
            if key[0] in _GPU_ORDER:
                _EGRESS[key].set_gpu_order(_GPU_ORDER[key[0]])
            del a, table
            scrub_java()  # the Rust tables exist: R5's own copies can go (settings.Runtime.scrub)
        return _EGRESS[key]


_CELL_TABLE: dict = {}  # point set hash -> (offsets, stops, costs mm) to leave the grid's cells by, by stop medians
_TABLES: dict = {}  # export_egress key -> (link, (offsets, stops, costs)) it was built from
_PRUNED: dict = {}  # (export_egress key, id(transit), walk_mm, limit_s) -> (transit, pruned Egress)


def _sub_order(order: np.ndarray, destinations: np.ndarray) -> np.ndarray:
    """The GPU visiting order restricted to ``destinations`` (positions in it)."""
    rank = np.empty(len(order), np.int64)
    rank[order] = np.arange(len(order))
    return np.argsort(rank[destinations], kind="stable").astype(order.dtype)


def pruned_egress(pointset, pathways: bool, transit, walk_mm: int, egress_limit_s: int,
                  destinations: np.ndarray | None = None):
    """``export_egress`` restricted to ``destinations`` (grid indices, kept in that order: the matrices
    need only the cells with residents or jobs) and without the entries that can never give a point
    its best time on ``transit`` (prune.rs: same minutes, same tags and hover routes, for any modes
    taken out) when settings.Runtime.prune. ``export_egress`` itself when neither applies. Cached per
    timetable and destination set."""
    import hashlib

    import idf_raptor

    from .settings import current

    egress = export_egress(pointset, pathways)
    prune = current().runtime.prune and transit is not None
    if not prune and destinations is None:
        return egress
    base = (int(pointset.hashCode()), pathways)
    dkey = None if destinations is None else hashlib.sha1(np.asarray(destinations, np.int64).tobytes()).hexdigest()
    key = (base, id(transit) if prune else None, walk_mm, egress_limit_s, dkey)
    with _LOCK:
        hit = _PRUNED.get(key)
        if hit is not None and hit[0] is (transit if prune else None):
            return hit[1]
        link, (off, stops, costs) = _TABLES[base]
        if destinations is not None:  # the destinations' rows, in their order
            d = np.asarray(destinations, np.int64)
            k = (off[d + 1] - off[d]).astype(np.int64)
            rows = np.repeat(off[d], k) + (np.arange(k.sum()) - np.repeat(np.cumsum(k) - k, k))
            link = tuple(np.ascontiguousarray(x[d]) for x in link)
            off = np.r_[0, np.cumsum(k)].astype(np.int64)
            stops, costs = stops[rows], costs[rows]
        sub = idf_raptor.Egress(*link, off, np.ascontiguousarray(stops), np.ascontiguousarray(costs))
        n_all = len(off) - 1
        if prune:
            keep = sub.prune_mask([transit], walk_mm=walk_mm, limit_s=egress_limit_s)
            point = np.repeat(np.arange(len(off) - 1), np.diff(off))[keep]
            new_off = np.r_[0, np.cumsum(np.bincount(point, minlength=len(off) - 1))].astype(np.int64)
            sub = idf_raptor.Egress(*link, new_off, np.ascontiguousarray(stops[keep]),
                                    np.ascontiguousarray(costs[keep]))
            log.info("egress table pruned: %d of %d entries kept (%.0f%%), %d points", keep.sum(), len(keep),
                     100 * keep.mean(), n_all)
        if base[0] in _GPU_ORDER:
            o = _GPU_ORDER[base[0]]
            sub.set_gpu_order(o if destinations is None else _sub_order(o, np.asarray(destinations, np.int64)))
        for k_ in [k_ for k_ in _PRUNED if k_[0] == base and k_[4] == dkey]:  # one timetable's copy (GPU memory)
            _PRUNED.pop(k_)
        _PRUNED[key] = (transit if prune else None, sub, None if destinations is None else np.asarray(destinations, np.int64))
        return sub


def grid_cells_table() -> dict | None:
    """The grid's egress table by stop medians (settings.Model.cells "stops"): the bundle's grid/,
    which ``bundle.add_cells`` writes (doors.stop_egress). None for the "centre" model."""
    from . import bundle, config
    from .settings import current

    if current().model.cells != "stops":
        return None
    folder = bundle.path_for(config.SCENARIO)
    st = json.loads((folder / "settings.json").read_text()) if (folder / "settings.json").exists() else {}
    if "stops" not in st.get("cells", []):
        raise FileNotFoundError(f"{folder.name}: no cell tables by stop medians: idf-transit --scenario "
                                f"{config.SCENARIO} bundle (IDF_CELLS=centre for the centres)")
    g = folder / "grid"
    return {"link": tuple(np.load(g / f"link{i}.npy") for i in range(6)), "offsets": np.load(g / "offsets.npy"),
            "stops": np.load(g / "stops.npy"), "costs": np.load(g / "costs.npy"), "cells": True,
            "leaving": bundle.Bundle(folder, grid=False)._leaving_table()}


def cell_access(pointset, cell: int, limit_s: int, walk_mm: int) -> tuple[np.ndarray, np.ndarray]:
    """Leaving grid cell ``cell`` by stop medians: its row of the table (stations by their
    entrances, Bundle._leaving_table), the stops within ``limit_s``."""
    off, stops, costs = _CELL_TABLE[int(pointset.hashCode())]
    a, z = int(off[cell]), int(off[cell + 1])
    secs = costs[a:z] // walk_mm
    keep = secs < limit_s
    return stops[a:z][keep].astype(np.int32), secs[keep].astype(np.int32)


EGRESS_CACHE = CACHE / "egress"
# bump when r5_export.egress_arrays or the linking rules change (the network file doesn't say):
# 2: no linking to stair pockets on any network (step_free.unlink_stair_pockets, 2026-12-11)
# 3: R5's networks read the extract without its park_ride tags (r5_network.r5_osm, #45, 2026-12-19)
EGRESS_VERSION = 3
_PS_KEYS: dict[int, str] = {}


def _egress_arrays_cached(pointset, r5: bool = False) -> dict:
    """``r5_export.egress_arrays``, saved under data/cache/egress/ per network and
    point set: later processes load it (~0.3 s) and never make R5 build its own
    egress tables."""
    from .network import ensure_distance_tables, network_file, reference_used

    h = int(pointset.hashCode())
    if not r5 and h == int(r5_export.grid_pointset().hashCode()):  # r5: R5's own table (the bundle's grid_r5/)
        cells = grid_cells_table()
        if cells is not None:
            return cells
    if h not in _PS_KEYS:
        _PS_KEYS[h] = r5_export.pointset_key(pointset)
    from . import config, step_free

    walks = f"-{step_free.WALKS}" if step_free.is_step_free(config.SCENARIO) else ""  # same network, other walks
    f = EGRESS_CACHE / f"{network_file().stem[:16]}-{_PS_KEYS[h]}{walks}-v{EGRESS_VERSION}.npz"
    if f.exists():
        z = np.load(f)
        return {"link": tuple(z[f"link{i}"] for i in range(6)), "offsets": z["offsets"], "stops": z["stops"],
                "costs": z["costs"]}
    ensure_distance_tables(reference=False)  # R5 builds the egress table from its walking tables
    a = r5_export.egress_arrays(pointset)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".part.npz")
    np.savez(tmp, offsets=a["offsets"], stops=a["stops"], costs=a["costs"], **{f"link{i}": x for i, x in enumerate(a["link"])})
    tmp.rename(f)
    # R5's linkage keeps the egress table it built: drop it (rebuilt if R5 needs it)
    if not reference_used():
        r5_export.drop_linkage_cache()
    return a


def set_gpu_order(pointset, order: np.ndarray) -> None:
    """GPU processing order of the points, for every egress table of this point set."""
    with _LOCK:
        _GPU_ORDER[int(pointset.hashCode())] = order
        for (h, _), egress in _EGRESS.items():
            if h == int(pointset.hashCode()):
                egress.set_gpu_order(order)
        for ((h, _), *_), (_, egress, dest) in _PRUNED.items():
            if h == int(pointset.hashCode()):
                egress.set_gpu_order(order if dest is None else _sub_order(order, dest))


@dataclass
class Prepared:
    """Everything propagation needs for one origin (None fields: origin not linked)."""

    stop_times: np.ndarray | None  # seconds: (minutes, stops), or (stops, minutes) if stop_major
    direct: np.ndarray | None  # (points,) seconds, street-only
    speed_mm_per_s: int
    egress_limit_s: int
    max_travel_time_s: int
    percentiles: list[float]
    stop_major: bool = False
    # with transit_on_gpu: the access stops/seconds and transit request, search not run yet
    access_stops: np.ndarray | None = None
    access_seconds: np.ndarray | None = None
    request: dict | None = None
    transfers: str = "r5"
    pathways: bool = False
    service_days: str = "r5"
    transit: object = None  # the timetable searched (pruned_egress prunes against it)
    destinations: np.ndarray | None = None  # grid points propagated to (None: all); direct holds only them


def prepare(task, pointset, acc: Access | None = None, limits: WalkLimits | None = None,
            stop_major: bool = False, transit_on_gpu: bool = False, transfers: str = "r5",
            pathways: bool = False, service_days: str = "r5", origin_cell: int | None = None,
            destinations: np.ndarray | None = None) -> Prepared:
    """Walk search, walk-only times and transit search (Rust) for one origin.
    ``stop_major``: lay out stop times for GPU propagation. ``transit_on_gpu``:
    stop before the transit search, which ``travel_times_gpu`` runs on the GPU.
    ``transfers="idfm"`` / ``pathways=True``: IDFM's transfer times and station
    entrances (see TRANSFERS and the stations module); either one departs from R5.
    ``service_days="span"``: also the trips of the days before and after that run
    at the query's times (see r5_export.SERVICE_DAYS). ``origin_cell``: the origin is that grid
    cell (cells by stop medians): transit from its row of the table; walking all the way from
    its centre, as before. ``destinations``: propagate to those grid points only (``direct`` and
    the results hold them, in that order)."""
    egress = export_egress(pointset)
    limits = limits or WalkLimits.uniform(int(task.maxWalkTime))
    walk_mm = _float32_mm(r5_export.walk_speed_on_street(task))
    out = Prepared(None, None, walk_mm, limits.egress * 60,  # R5: request.getMaxTimeSeconds(WALK)
                   int(task.maxTripDurationMinutes) * 60, [float(p) for p in task.percentiles], stop_major,
                   transfers=transfers, pathways=pathways, service_days=service_days)
    if destinations is not None:  # set first: an origin not linked keeps it too (its batch's table)
        out.destinations = np.asarray(destinations, np.int64)
    if transit_on_gpu:
        out.request = dict(
            from_time=int(task.fromTime), to_time=int(task.toTime), max_rides=int(task.maxRides),
            max_trip_duration_minutes=int(task.maxTripDurationMinutes),
            walk_speed_mm_per_s=walk_speed_mm_per_s(task), max_walk_time_minutes=limits.transfer,
            board_wait_sec=_board_wait(),
        )
    access_limit_s = _r5_search_limit(task, limits.access)
    direct_limit_s = _r5_search_limit(task, limits.direct)
    if acc is None:
        # one search out to the larger cap, then each leg keeps what is below its own cap
        acc = access(task, limit_s=max(access_limit_s, direct_limit_s))
    if acc is None:  # origin not linked to the street network: R5 returns all unreached
        return out
    keep = acc.seconds < access_limit_s
    if not keep.all():
        acc = replace(acc, jmap=None, stops=acc.stops[keep], seconds=acc.seconds[keep])
    all_times = acc.vertex_times
    vertex_times = cut_vertex_times(all_times, acc.initial, direct_limit_s)
    split = acc.split
    if origin_cell is not None and int(pointset.hashCode()) in _CELL_TABLE:
        c_stops, c_secs = cell_access(pointset, origin_cell, access_limit_s, walk_mm)
        acc = replace(acc, jmap=None, stops=c_stops, seconds=c_secs)
    elif pathways:
        from . import stations

        # Walk times to entrances. The vertex times above are cut at the direct-walk
        # limit; when that is at least the access limit, reusing them is exact:
        # any time they add is >= the access limit, and is filtered out below.
        if direct_limit_s >= access_limit_s:
            vt_access = vertex_times
        else:
            vt_access = np.where(all_times < access_limit_s, all_times, UNREACHED).astype(np.int32)
        to_entrance = export_egress(r5_export.entrance_pointset()).direct_times(
            vt_access, on_street_mm_per_s=walk_mm, off_street_mm_per_s=walk_speed_mm_per_s(task),
            origin_split=split)
        a_stops, a_secs = stations.access_through_entrances(acc.stops, acc.seconds, to_entrance,
                                                            walk_speed_mm_per_s(task), access_limit_s)
        acc = replace(acc, jmap=None, stops=a_stops, seconds=a_secs)
    out.direct = egress.direct_times(
        vertex_times,
        on_street_mm_per_s=walk_mm,
        off_street_mm_per_s=walk_speed_mm_per_s(task),
        origin_split=split,
    )
    if destinations is not None:
        out.direct = np.ascontiguousarray(out.direct[out.destinations])
    transit = export_transit(task, transfers, service_days)
    out.transit = transit
    if transit_on_gpu:
        no_transit = task.transitModes.isEmpty() or len(acc.stops) == 0
        out.access_stops = np.empty(0, np.int32) if no_transit else acc.stops
        out.access_seconds = np.empty(0, np.int32) if no_transit else acc.seconds
        return out
    if task.transitModes.isEmpty() or len(acc.stops) == 0:
        # R5 skips transit and records the direct times; propagating "no transit" is identical.
        n_min = int(task.getTimeWindowLengthMinutes())
        shape = (transit.n_stops, n_min) if stop_major else (n_min, transit.n_stops)
        out.stop_times = np.full(shape, UNREACHED, np.int32)
    else:
        out.stop_times = route(transit, task, acc, transfer_walk_minutes=limits.transfer, stop_major=stop_major)
    return out


def propagate(prep: Prepared, pointset) -> np.ndarray:
    """CPU propagation: (n_percentiles, n_points) minutes."""
    egress = pruned_egress(pointset, prep.pathways, prep.transit, prep.speed_mm_per_s, prep.egress_limit_s,
                           prep.destinations)
    if prep.direct is None:
        return np.full((len(prep.percentiles), egress.n_points), UNREACHED, np.int32)
    stop_times = np.ascontiguousarray(prep.stop_times.T) if prep.stop_major else prep.stop_times
    return egress.propagate(stop_times, prep.direct, speed_mm_per_s=prep.speed_mm_per_s,
                            egress_limit_s=prep.egress_limit_s, max_travel_time_s=prep.max_travel_time_s,
                            percentiles=prep.percentiles)


def propagate_gpu(preps: list[Prepared], pointset) -> np.ndarray:
    """GPU propagation for a batch of origins sharing request parameters:
    (n_origins, n_percentiles, n_points) minutes, identical to ``propagate``.
    Fastest with ``prepare(..., stop_major=True)``."""
    p0 = preps[0]
    egress = pruned_egress(pointset, p0.pathways, p0.transit, p0.speed_mm_per_s, p0.egress_limit_s, p0.destinations)
    out = np.full((len(preps), len(p0.percentiles), egress.n_points), UNREACHED, np.int32)
    linked = [i for i, p in enumerate(preps) if p.direct is not None]
    for p in preps:
        if (p.speed_mm_per_s, p.egress_limit_s, p.max_travel_time_s, p.percentiles, p.pathways, p.transit) != \
                (p0.speed_mm_per_s, p0.egress_limit_s, p0.max_travel_time_s, p0.percentiles, p0.pathways, p0.transit):
            raise ValueError("a GPU batch must share walking speed, limits and percentiles")
    if linked:
        out[linked] = egress.propagate_gpu(
            np.stack([preps[i].stop_times if preps[i].stop_major else preps[i].stop_times.T for i in linked]),
            np.stack([preps[i].direct for i in linked]),
            speed_mm_per_s=p0.speed_mm_per_s, egress_limit_s=p0.egress_limit_s,
            max_travel_time_s=p0.max_travel_time_s, percentiles=p0.percentiles,
        )
    return out


def release_gpu(task, pointset, prep: Prepared) -> None:
    """Free the GPU buffers kept between batches of ``travel_times_gpu`` calls
    (search state, stop times, results; ~2.5 GB for 64 origins). The timetable
    and egress table stay on the GPU."""
    transit = export_transit(task, prep.transfers, prep.service_days)
    transit.release_gpu()
    pruned_egress(pointset, prep.pathways, transit, prep.speed_mm_per_s, prep.egress_limit_s,
                  prep.destinations).release_gpu()


def travel_times_gpu(preps: list[Prepared], task, pointset) -> np.ndarray:
    """Transit search and propagation on the GPU for origins prepared with
    ``transit_on_gpu=True`` and sharing ``task``'s parameters. Stop times stay on
    the GPU. Returns (origins, percentiles, points) minutes, identical to
    ``propagate(prepare(...))`` per origin."""
    import idf_raptor

    p0 = preps[0]
    transit = export_transit(task, p0.transfers, p0.service_days)
    egress = pruned_egress(pointset, p0.pathways, transit, p0.speed_mm_per_s, p0.egress_limit_s, p0.destinations)
    out = np.full((len(preps), len(p0.percentiles), egress.n_points), UNREACHED, np.int32)
    linked = [i for i, p in enumerate(preps) if p.direct is not None]
    for p in preps:
        if p.request is None:
            raise ValueError("prepare with transit_on_gpu=True")
        if (p.request, p.speed_mm_per_s, p.egress_limit_s, p.max_travel_time_s, p.percentiles, p.transfers, p.pathways,
                p.service_days) != \
                (p0.request, p0.speed_mm_per_s, p0.egress_limit_s, p0.max_travel_time_s, p0.percentiles, p0.transfers,
                 p0.pathways, p0.service_days):
            raise ValueError("a GPU batch must share request parameters")
    if linked:
        out[linked] = idf_raptor.gpu_travel_times(
            transit, egress,
            [(preps[i].access_stops, preps[i].access_seconds) for i in linked],
            np.stack([preps[i].direct for i in linked]),
            **p0.request,
            speed_mm_per_s=p0.speed_mm_per_s, egress_limit_s=p0.egress_limit_s,
            max_travel_time_s=p0.max_travel_time_s, percentiles=p0.percentiles,
        )
    return out


def travel_times_minutes(task, pointset, acc: Access | None = None, limits: WalkLimits | None = None,
                         transfers: str = "r5", pathways: bool = False, service_days: str = "r5",
                         origin_cell: int | None = None, destinations: np.ndarray | None = None) -> np.ndarray:
    """R5's TravelTimeComputer result for a WALK + transit request, computed with
    the Rust search and propagation: travel time percentiles in whole minutes,
    shape (n_percentiles, n_points), unreached = 2**31 - 1.

    R5 still snaps the origin and supplies the network data.
    ``limits`` sets separate walking caps (default: R5's single ``maxWalkTime``,
    which gives R5's exact result). ``acc``, if given, must come from a search
    with the matching limit. ``transfers="idfm"`` uses IDFM's transfer times
    (not R5's result any more; see TRANSFERS); ``pathways=True`` routes station
    access and egress through entrances (stations module).
    """
    return propagate(prepare(task, pointset, acc, limits, transfers=transfers, pathways=pathways,
                             service_days=service_days, origin_cell=origin_cell, destinations=destinations), pointset)


# --------------------------------------------------------------------------- #
# Many origins: walk searches in threads, transit and propagation on the GPU
# --------------------------------------------------------------------------- #
GPU_BATCH = 64  # origins per GPU call; each needs ~20 MB of GPU memory
_GPU_STATE: dict[str, object] = {}


def use_gpu(device: str, pointset) -> bool:
    """Whether to propagate on the GPU; sets the Z-order on first use."""
    if device == "cpu":
        return False
    if device not in ("gpu", "auto"):
        raise ValueError(f"unknown device {device!r}")
    try:
        import idf_raptor

        from .census import load_grid
        from .isochrones import _zorder

        if not idf_raptor.HAS_GPU:
            raise RuntimeError("idf_raptor was built without GPU support")
        if "ok" not in _GPU_STATE:
            set_gpu_order(pointset, _zorder(load_grid()))
            _GPU_STATE["ok"] = True
        return True
    except Exception as e:  # noqa: BLE001
        if device == "gpu":
            raise
        log.warning("GPU unavailable, propagating on the CPU: %s", e)
        return False


def gpu_pipeline(points, prepare_one, pointset, workers: int, n_points: int) -> np.ndarray:
    """Walk searches in worker threads (``prepare_one(point) -> (task, Prepared)``);
    transit search and propagation on the GPU for finished batches (stop times
    stay on the GPU). At most two batches of prepared origins are held in memory.
    Returns (origins, points) minutes, NaN = unreached."""
    n = len(points)
    out = np.empty((n, n_points), dtype=np.float32)  # whole minutes: exact, half of float64
    with ThreadPoolExecutor(workers) as pool:
        pending = [pool.submit(prepare_one, p) for p in points[: 2 * GPU_BATCH]]
        submitted = len(pending)
        for start in range(0, n, GPU_BATCH):
            batch = [f.result() for f in pending[:GPU_BATCH]]
            pending = pending[GPU_BATCH:]
            more = points[submitted : submitted + GPU_BATCH]
            pending += [pool.submit(prepare_one, p) for p in more]
            submitted += len(more)
            task = batch[0][0]
            minutes = travel_times_gpu([p for _, p in batch], task, pointset)[:, 0, :]
            out[start : start + len(batch)] = np.where(minutes >= UNREACHED, np.nan, minutes)
            prep = batch[0][1]
    # free the GPU's per-batch buffers (kept across this call's batches)
    release_gpu(task, pointset, prep)
    return out
