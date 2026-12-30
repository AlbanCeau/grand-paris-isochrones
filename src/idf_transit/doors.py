"""Cells reached through their doors (prototype; the user's idea, 2026-12-11, NOTES.md).

Today a 200 m cell is its centre, attached to the nearest walkable edge: a centre that lands on a
staircase leading only to stairs, or beside an expressway, reaches (and is reached by) almost
nobody. Here a cell is the points people live on instead:

- **Sample points:** the cell's 25 m lattice (64 points) linked to the streets as R5 links points,
  those within ``MAX_DTE_M`` of a street (homes, not the middle of a park); all of them if none is.
- **Doors:** the street vertices in the cell and at the ends of its points' edges.
- **A door's cost:** the median walking distance from it to the cell's points (Rust
  ``WalkGraph.door_medians``, on the network's walk graph: step-free walks for a step-free network).
  A door in a pocket has a huge or infinite median.
- **Arriving:** min over doors of (arrival at the door + its median). Per stop, the cell's egress
  cost is min over doors (stop to door + median): one table per cell, as today, so propagation costs
  the same. Stops' tables to the door vertices come from ``fine.egress_table`` (R5's distance
  tables and station exits).
- **Leaving:** one walk search from all doors at once, each starting at its median.

``compare`` measures the change against today's centres on a box of destination cells.
"""

from __future__ import annotations

import logging
import time

import numpy as np

log = logging.getLogger(__name__)

STEP_M = 25  # sample lattice inside a 200 m cell: 8 x 8 points
MAX_DTE_M = 100  # points further than this from any street aren't homes (parks, fields, rail yards)
MEDIAN_LIMIT_MM = 2_000_000


def _lattice(cells_xy: np.ndarray, step: int = STEP_M) -> tuple[np.ndarray, np.ndarray]:
    """WGS84 (lat, lon) of each cell's lattice points, cell by cell (cells_xy: lower-left corners, LAEA)."""
    import pyproj

    from .config import CRS_GRID, CRS_WGS84

    k = 200 // step
    off = (np.arange(k) + 0.5) * step
    ox, oy = np.meshgrid(off, off)
    x = (cells_xy[:, :1] + ox.ravel()[None]).ravel()
    y = (cells_xy[:, 1:] + oy.ravel()[None]).ravel()
    lon, lat = pyproj.Transformer.from_crs(CRS_GRID, CRS_WGS84, always_xy=True).transform(x, y)
    return np.asarray(lat), np.asarray(lon)


def samples(b, cells: np.ndarray, step: int = STEP_M, doors: bool = True) -> dict:
    """Sample points and doors of grid cells ``cells`` (indices in load_grid order), as CSR by cell.
    ``doors=False``: the points only (all stop medians need)."""
    import pyproj

    from .bundle import LINK_RADIUS_M
    from .census import load_grid
    from .config import CRS_GRID, CRS_WGS84

    g = load_grid()
    xy = g[["x", "y"]].to_numpy()[cells]
    lat, lon = _lattice(xy, step)
    sp = b.snapper.find_splits(lat, lon, LINK_RADIUS_M)  # edge, seg, v0, v1, d0, d1, dte
    per = (200 // step) ** 2
    linked = sp[:, 0] >= 0
    near = linked & (sp[:, 6] <= MAX_DTE_M * 1000)
    cell_of = np.repeat(np.arange(len(cells)), per)
    any_near = np.bincount(cell_of, near, len(cells)) > 0
    keep = np.where(any_near[cell_of], near, linked)
    pts = sp[keep]
    p_off = np.r_[0, np.cumsum(np.bincount(cell_of[keep], minlength=len(cells)))].astype(np.int64)
    out = {"cells": cells, "point_offsets": p_off, "lat": lat[keep], "lon": lon[keep],
           "point_cell": cell_of[keep].astype(np.uint32), "v0": pts[:, 2].astype(np.int32),
           "v1": pts[:, 3].astype(np.int32), "d0": pts[:, 4].astype(np.int32), "d1": pts[:, 5].astype(np.int32),
           "dte": pts[:, 6].astype(np.int32)}
    if not doors:
        return out
    # doors: vertices inside the cell, and the points' edge ends
    vlat, vlon = (a / 1e7 for a in b.vertex_fixed)
    x0, y0 = xy[:, 0].min(), xy[:, 1].min()
    x1, y1 = xy[:, 0].max() + 200, xy[:, 1].max() + 200
    tr = pyproj.Transformer.from_crs(CRS_WGS84, CRS_GRID, always_xy=True)
    lon0, lat0 = tr.transform(x0, y0, direction="INVERSE")
    lon1, lat1 = tr.transform(x1, y1, direction="INVERSE")
    box = np.flatnonzero((vlat > min(lat0, lat1) - 0.01) & (vlat < max(lat0, lat1) + 0.01)
                         & (vlon > min(lon0, lon1) - 0.01) & (vlon < max(lon0, lon1) + 0.01))
    vx, vy = tr.transform(vlon[box], vlat[box])
    key = {(int(a), int(c)): i for i, (a, c) in enumerate(xy // 200)}
    vcell = np.array([key.get((int(a), int(c)), -1) for a, c in zip(vx // 200, vy // 200)], np.int64)
    inside = vcell >= 0
    walk_ok = np.zeros(len(vlat), bool)  # vertices with a walkable edge: the walk graph's
    st = {k: np.load(b.folder / "streets" / f"{k}.npy") for k in ("from", "to", "flags")}
    wfp = b.folder / "streets" / "walk_flags.npy"  # step-free walks (base networks: the flags)
    st["walk_flags"] = np.load(wfp) if wfp.exists() else st["flags"]
    from .step_free import ALLOWS_PEDESTRIAN as P

    w = ((st["walk_flags"][0::2] | st["walk_flags"][1::2]) & P) != 0
    walk_ok[st["from"][w]] = walk_ok[st["to"][w]] = True
    dc = np.r_[vcell[inside], cell_of[keep], cell_of[keep]]
    dv = np.r_[box[inside], pts[:, 2], pts[:, 3]]
    ok = walk_ok[dv]
    pairs = np.unique(np.stack([dc[ok], dv[ok]], 1), axis=0)
    d_off = np.r_[0, np.cumsum(np.bincount(pairs[:, 0], minlength=len(cells)))].astype(np.int64)
    return {"cells": cells, "point_offsets": p_off, "lat": lat[keep], "lon": lon[keep],
            "point_cell": cell_of[keep].astype(np.uint32), "v0": pts[:, 2].astype(np.int32), "v1": pts[:, 3].astype(np.int32),
            "d0": pts[:, 4].astype(np.int32), "d1": pts[:, 5].astype(np.int32), "dte": pts[:, 6].astype(np.int32),
            "door_offsets": d_off, "doors": pairs[:, 1].astype(np.int32), "door_cell": pairs[:, 0].astype(np.int64)}


def medians(b, s: dict) -> np.ndarray:
    """Each door's median walking distance (mm) to its cell's points (int32 max: cut off)."""
    return b.walk.door_medians(s["point_offsets"], s["v0"], s["v1"], s["d0"], s["d1"], s["dte"],
                               s["door_offsets"], s["doors"], MEDIAN_LIMIT_MM)


def egress(b, s: dict, med: np.ndarray) -> dict:
    """Per cell, (stops, costs mm): min over its doors of (stop to door + door's median), in one Rust
    pass (``WalkGraph.door_egress``): R5's 2 km stop searches and envelopes, station exits as
    ``fine.egress_table`` takes them."""
    from . import fine

    ok = med < np.iinfo(np.int32).max
    dv = np.ascontiguousarray(s["doors"][ok], np.int32)
    dlat, dlon = (np.ascontiguousarray(a[dv] / 1e7, np.float64) for a in b.vertex_fixed)
    fl, fo = b.vertex_fixed
    sv = b.stop_vertex
    env = fine.stop_envelopes(fl[sv], fo[sv])
    box = (dlat.min(), dlat.max(), dlon.min(), dlon.max())
    near = (env[:, 1] > box[0]) & (env[:, 0] < box[1]) & (env[:, 3] > box[2]) & (env[:, 2] < box[3])
    exits, exit_stops = (None, np.empty(0, np.int32))
    if b.s.get("pathways"):
        exits, exit_stops = fine._exits_near(b, box)
    off, st, cost = b.walk.door_egress(
        np.ascontiguousarray(sv[near], np.int32), np.ascontiguousarray(b.stop[near], np.int32),
        np.ascontiguousarray(env[near]), exit_stops, dv, dlat, dlon,
        np.ascontiguousarray(s["door_cell"][ok], np.uint32), np.ascontiguousarray(med[ok], np.int32),
        len(s["cells"]), exits=exits, limit_mm=fine.EGRESS_LIMIT_MM)
    return {"offsets": off, "stops": st, "costs": cost}


def egress_object(e: dict, n: int):
    """An ``idf_raptor.Egress`` over the cells (no linkage: direct walks are given)."""
    import idf_raptor

    neg = np.full(n, -1, np.int32)
    z = np.zeros(n, np.int32)
    return idf_raptor.Egress(neg, neg, neg, z, z, z, e["offsets"], e["stops"], e["costs"])


def access(b, s: dict, med: np.ndarray, cell_pos: int):
    """Leaving cell ``cell_pos`` (index into s["cells"]): (stops, seconds, vertex seconds), the walk
    from all its doors at once, each starting at its median walk."""
    from .config import UNREACHED

    a, z = s["door_offsets"][cell_pos], s["door_offsets"][cell_pos + 1]
    d, m = s["doors"][a:z], med[a:z]
    ok = m < np.iinfo(np.int32).max
    if not ok.any():
        return None
    seeds = [(int(v), int(x // b.walk_mm)) for v, x in zip(d[ok], m[ok])]
    limit = b.s["max_walk_min"] * 60
    vt = b.walk.walk_times(seeds, b.s["walk_speed_mode"], limit)
    at = np.where(b.stop_vertex >= 0, vt[b.stop_vertex], UNREACHED)  # -1: a stop without a street
    r = (at != UNREACHED) & (at < limit)
    stops, secs = b.stop[r].astype(np.int32), at[r].astype(np.int32)
    if b.entrances is not None:  # stations entered through their entrances (query.rs access_through)
        te = np.asarray(b.entrances.direct_times(vt, on_street_mm_per_s=b.walk_mm, off_street_mm_per_s=b.off_mm),
                        np.int64)
        ent, stp, mm, station_stops = b.pathways
        cand = te[ent] + mm // b.off_mm
        ok_ = (te[ent] < UNREACHED) & (cand < limit)
        best = np.full(int(stp.max()) + 1, UNREACHED, np.int64)
        np.minimum.at(best, stp[ok_], cand[ok_])
        keep = ~np.isin(stops, station_stops)
        via = np.flatnonzero(best < UNREACHED)
        stops = np.r_[stops[keep], via].astype(np.int32)
        secs = np.r_[secs[keep], best[via]].astype(np.int32)
        o = np.argsort(stops, kind="stable")
        stops, secs = stops[o], secs[o]
    return stops, secs, vt


def minutes(b, s: dict, med: np.ndarray, eg, transit, acc, departure) -> np.ndarray:
    """Whole minutes to the sample's cells (UNREACHED kept), the doors model both ends."""
    from .config import UNREACHED

    stops, secs, vt = acc
    st = b.transit(departure.date()).route(stops, secs, **b._request(departure)) if len(stops) else \
        np.full((b.s["window_min"], transit.n_stops), UNREACHED, np.int32)
    # walking all the way: min over the destination's doors of (walk to the door + its median)
    ok = med < np.iinfo(np.int32).max
    t = np.where(ok & (vt[s["doors"]] != UNREACHED), vt[s["doors"]].astype(np.int64) + med // b.walk_mm, 2**31 - 1)
    direct = np.full(len(s["cells"]), 2**31 - 1, np.int64)
    np.minimum.at(direct, s["door_cell"], t)
    direct = np.where(direct > b.s["max_walk_min"] * 60, UNREACHED, direct).astype(np.int32)
    p = eg.propagate(st, direct, speed_mm_per_s=b.walk_mm, egress_limit_s=b.s["max_walk_min"] * 60,
                     max_travel_time_s=b.s["max_trip_min"] * 60, percentiles=b.s["percentiles"])
    return p[0]


def timed(f, *a, **k):
    t = time.perf_counter()
    out = f(*a, **k)
    return out, time.perf_counter() - t


# ---- stop medians: per (stop, cell), the median walk from the stop to the cell's points ----------
def stop_egress(b, s: dict) -> dict:
    """Per cell, (stops, costs mm): the median over the cell's points of the walk from the stop
    (Rust ``WalkGraph.stop_medians``; stops, envelopes and exits as ``fine.egress_table``). Leaving the cell, a stop on
    the street costs the same (walking on the streets is symmetric), a station doesn't: ``stop_access``."""
    return _stop_table(b, s, np.ones(len(b.stop), bool), inbound=False)


def stop_access(b, s: dict) -> dict:
    """``stop_egress`` the other way, for the stops with a way through a station only (``station_stops``): the median walk
    from the cell's points to an entrance, then its time to the platform. The way out isn't that time: it counts half the
    platform (corrections.exit_pathways), and some doors only let out. A stop with ways out and none in is walked to from
    the street, as from a click (stations.access_through)."""
    return _stop_table(b, s, np.isin(b.stop, station_stops(b)), inbound=True)


def station_stops(b) -> np.ndarray:
    """The stops with a pathway to or from the street, sorted."""
    return np.union1d(np.load(b.folder / "pathways" / "out_stop.npy"), b.pathways[3]).astype(np.int32)


def leaving(offsets: np.ndarray, stops: np.ndarray, costs: np.ndarray, station: np.ndarray, inward: tuple) -> tuple:
    """The whole table to leave the cells by: ``stop_egress``' (offsets, stops, costs), its entries of the stops ``station``
    replaced by ``inward``, those of ``stop_access``. Stops ascending in a cell."""
    n = len(offsets) - 1
    size = int(max(x.max(initial=0) for x in (stops, inward[1], station))) + 1
    of_station = np.zeros(size, bool)
    of_station[station] = True
    keep = ~of_station[stops]
    cell = np.concatenate([np.repeat(np.arange(n), np.diff(offsets))[keep], np.repeat(np.arange(n), np.diff(inward[0]))])
    stop, cost = np.concatenate([stops[keep], inward[1]]), np.concatenate([costs[keep], inward[2]])
    order = np.argsort(cell * size + stop, kind="stable")  # two sorted runs
    return np.r_[0, np.cumsum(np.bincount(cell, minlength=n))].astype(np.int64), stop[order], cost[order]


def _stop_table(b, s: dict, which: np.ndarray, inbound: bool) -> dict:
    """``which``: the stops of ``b.stop`` searched from. ``inbound``: through the entrances, else the exits."""
    from . import fine

    fl, fo = b.vertex_fixed
    sv = b.stop_vertex
    env = fine.stop_envelopes(fl[sv], fo[sv])
    box = (s["lat"].min(), s["lat"].max(), s["lon"].min(), s["lon"].max())
    near = which & (env[:, 1] > box[0]) & (env[:, 0] < box[1]) & (env[:, 3] > box[2]) & (env[:, 2] < box[3])
    exits, exit_stops = (None, np.empty(0, np.int32))
    if b.s.get("pathways"):
        exits, exit_stops = fine._exits_near(b, box, inbound)
    c = lambda a, t=np.int32: np.ascontiguousarray(a, t)  # noqa: E731
    off, st, cost = b.walk.stop_medians(
        c(sv[near]), c(b.stop[near]), np.ascontiguousarray(env[near]), exit_stops,
        c(s["v0"]), c(s["v1"]), c(s["d0"]), c(s["d1"]), c(s["dte"]), c(s["lat"], np.float64), c(s["lon"], np.float64),
        c(s["point_cell"], np.uint32), c(np.diff(s["point_offsets"]), np.uint32),
        exits=exits, limit_mm=fine.EGRESS_LIMIT_MM)
    return {"offsets": off, "stops": st, "costs": cost}


def stop_walk(b, stop: int, cell: int) -> dict | None:
    """The grid's table entry for a stop and a cell, with the walk it is the length of (the trip detail): the table
    build's own search with its trace (Rust ``doors::stop_median_walk``), to the cell's sample point at the median. mm: the
    entry; station_mm: its part from the platform to the exit taken, ``entrance`` (index in the bundle's entrances, -1:
    from the street); coords: the streets walked, (lat, lon), from the exit or the stop to the point. None: no entry."""
    from . import fine

    s = samples(b, np.array([cell]), doors=False)
    at = np.flatnonzero(b.stop == stop)
    if not len(s["lat"]) or not len(at):
        return None
    fl, fo = b.vertex_fixed
    v = b.stop_vertex[at[:1]]
    exits, ways = None, np.empty(0, np.int64)
    if b.s.get("pathways"):
        e_ent, e_stop, e_mm, ent_lat, ent_lon, link = fine._exit_data(b)
        ways = np.flatnonzero(e_stop == stop)  # the stop's own ways out
        if len(ways):
            exits = (np.ascontiguousarray(link[e_ent[ways]]), np.ascontiguousarray(e_mm[ways]))
    c = lambda k, t=np.int32: np.ascontiguousarray(s[k], t)  # noqa: E731
    w = b.walk.stop_median_walk(int(v[0]), tuple(map(float, fine.stop_envelopes(fl[v], fo[v])[0])), c("v0"), c("v1"), c("d0"),
                                c("d1"), c("dte"), c("lat", np.float64), c("lon", np.float64),
                                (np.ascontiguousarray(fl, np.int32), np.ascontiguousarray(fo, np.int32)), exits=exits,
                                limit_mm=fine.EGRESS_LIMIT_MM)
    if w is None:
        return None
    mm, way, station_mm, point, path = w
    door = -1 if way is None else int(e_ent[ways[way]])
    coords = b.query.walk_end(path, (float(s["lat"][point]), float(s["lon"][point])),
                              None if way is None else (float(ent_lat[door]), float(ent_lon[door])))
    return {"mm": mm, "station_mm": station_mm, "entrance": door, "coords": coords}


def _point_times(b, s: dict, vt: np.ndarray) -> np.ndarray:
    """Seconds to every sample point from vertex times (inf: not reached)."""
    from .config import UNREACHED

    t0 = np.where(vt[s["v0"]] == UNREACHED, np.inf, vt[s["v0"]] + s["d0"] / b.walk_mm)
    t1 = np.where(vt[s["v1"]] == UNREACHED, np.inf, vt[s["v1"]] + s["d1"] / b.walk_mm)
    return np.minimum(t0, t1) + s["dte"] / b.off_mm


def _cell_medians(s: dict, t: np.ndarray) -> np.ndarray:
    """Per cell, the median of its points' values (inf counts)."""
    n = len(s["cells"])
    out = np.full(n, np.inf)
    cell = s["point_cell"]
    o = np.lexsort((t, cell))
    tc = t[o]
    off = s["point_offsets"]
    for i in range(n):  # cells are contiguous in point order
        k = off[i + 1] - off[i]
        if k:
            out[i] = tc[off[i] + (k + 1) // 2 - 1]
    return out


def minutes_stopmed(b, s: dict, eg, e: dict, origin: tuple[np.ndarray, np.ndarray, dict], departure) -> np.ndarray:
    """Whole minutes to the sample's cells by stop medians. ``origin``: (access stops, seconds, origin
    sample) - its walking-all-the-way start is its most central point."""
    from .config import UNREACHED

    stops, secs, so = origin
    st = b.transit(departure.date()).route(stops, secs, **b._request(departure)) if len(stops) else \
        np.full((b.s["window_min"], b.transit(departure.date()).n_stops), UNREACHED, np.int32)
    # walking all the way: from the origin's point nearest its centre, median over the destination's points
    k = int(np.argmin((so["lat"] - so["lat"].mean()) ** 2 + ((so["lon"] - so["lon"].mean()) * 0.66) ** 2))
    seeds = [(int(so["v0"][k]), int((so["d0"][k] + so["dte"][k]) // b.walk_mm)),
             (int(so["v1"][k]), int((so["d1"][k] + so["dte"][k]) // b.walk_mm))]
    limit = b.s["max_walk_min"] * 60
    vt = b.walk.walk_times(seeds, b.s["walk_speed_mode"], limit)
    direct = _cell_medians(s, _point_times(b, s, vt))
    direct = np.where(direct > limit, UNREACHED, direct).astype(np.int32)
    p = eg.propagate(st, direct, speed_mm_per_s=b.walk_mm, egress_limit_s=b.s["max_walk_min"] * 60,
                     max_travel_time_s=b.s["max_trip_min"] * 60, percentiles=b.s["percentiles"])
    return p[0]
