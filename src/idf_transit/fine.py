"""Finer isochrones when the live map is zoomed in: travel times to a 50 m lattice of points over
the view, with egress tables built on demand (ticket #25).

The 200 m grid's egress table is R5's (EgressCostTable, built in the JVM, plus the station exits:
stations.egress_table_with_exits). For other points this module builds the same table without
the JVM:

- points linked to the streets as R5 links a point set (idf_raptor Snapper, R5's findSplit);
- each stop's 2 km walk by distance from its street vertex, extended to the points by R5's
  ``distanceToPoint``, for the points strictly inside the stop's envelope (``stop_envelopes``:
  ``GeometryUtils.expandEnvelopeFixed`` and ``FreeFormPointSet.getPointsInEnvelope``), on all cores
  (idf_raptor ``WalkGraph.stop_egress``);
- stops with exit pathways re-costed as the min over their exits (traversal + the walk from the
  exit, R5's ``StreetRouter`` by distance from the exit, ``WalkGraph.split_walks``).

``check_against_grid`` builds the table for the grid's own cell centres and compares it with the
bundle's, which is R5's: entry for entry.

Times: the click's transit search (``Bundle.route_search``, R5's exact one; or the tagged search
for line colours) and its walk-only times, propagated to the points as for the grid.
"""

from __future__ import annotations

import datetime as dt
import logging
import math
import threading
from collections import OrderedDict

import numpy as np

log = logging.getLogger(__name__)

FINE_M = 50  # lattice step: 4 per 200 m cell, aligned with the grid
STEPS_M = (10, 25, 50, 100)  # the lattices served, finer as the map zooms in (the street, 10 m; a district, 100 m)
TILE_CELLS = 10  # a tile is 10 x 10 grid cells (2 km): 40 x 40 points at 50 m, 200 x 200 at 10 m
PER_CELL = 200 // FINE_M
TILE_POINTS = TILE_CELLS * PER_CELL


def tile_size(step_m: int = FINE_M) -> int:
    """Points along a tile's side for a lattice step."""
    if step_m not in STEPS_M:
        raise ValueError(f"lattice step: one of {STEPS_M} m")
    return TILE_CELLS * 200 // step_m
EGRESS_LIMIT_MM = 2_000_000  # R5's walk egress tables (2 km), and the exits' walks
ENVELOPE_M = 2000.0  # EgressCostTable: the stop's envelope expanded by 2000 m for WALK
EARTH_CIRCUMFERENCE_M = 40041438.5  # SphericalDistanceLibrary
# egress tables kept, in points: ~3 KB each (150 tiles of 1,600 points: +740 MB). 480k points: a laptop's zoom-11
# view around Paris at 50 m (~300 tiles), ~1,200 tiles at 100 m, or 12 tiles at 10 m (a zoom-16 view: ~4); ~1.5 GB
CACHE_POINTS = 480_000


def stop_envelopes(fixed_lat: np.ndarray, fixed_lon: np.ndarray) -> np.ndarray:
    """(n, 4) min lat, max lat, min lon, max lon in degrees: R5's stop envelope (its point in fixed
    degrees, expandEnvelopeFixed by 2000 m: offsets truncated to whole fixed units), as
    getPointsInEnvelope compares it (fixed / 1e7)."""
    fy = fixed_lat.astype(np.float64)
    fx = fixed_lon.astype(np.float64)
    deg_lat = ENVELOPE_M / EARTH_CIRCUMFERENCE_M * 360.0
    dy = float(int(deg_lat * 1e7))
    lat = np.abs(fy) / 1e7
    dx = np.trunc(deg_lat / np.cos(np.radians(lat)) * 1e7)
    return np.stack([(fy - dy) / 1e7, (fy + dy) / 1e7, (fx - dx) / 1e7, (fx + dx) / 1e7], axis=1)


def egress_table(b, lat: np.ndarray, lon: np.ndarray, link: np.ndarray | None = None) -> dict:
    """The egress table (CSR by point: stops, costs mm) and linkage of points (WGS84 doubles), as
    R5 and the bundle build the grid's. ``link``: the points' linkage (n, 6: edge, v0, v1, d0, d1,
    dte) when known (the grid's), else from the Snapper."""
    from .bundle import LINK_RADIUS_M

    if link is None:
        sp = b.snapper.find_splits(np.ascontiguousarray(lat, np.float64), np.ascontiguousarray(lon, np.float64), LINK_RADIUS_M)
        link = sp[:, [0, 2, 3, 4, 5, 6]]
    edge, v0, v1, d0, d1, dte = (np.ascontiguousarray(link[:, k], np.int32) for k in range(6))
    lat = np.ascontiguousarray(lat, np.float64)
    lon = np.ascontiguousarray(lon, np.float64)
    pts = (edge, v0, v1, d0, d1, dte, lat, lon)
    # stops whose envelope can hold a point
    fl, fo = b.vertex_fixed
    sv = b.stop_vertex
    env = stop_envelopes(fl[sv], fo[sv])
    box = (lat.min(), lat.max(), lon.min(), lon.max())
    near = (env[:, 1] > box[0]) & (env[:, 0] < box[1]) & (env[:, 3] > box[2]) & (env[:, 2] < box[3])
    origins = np.ascontiguousarray(sv[near], np.int32)
    stop_ids = np.ascontiguousarray(b.stop[near], np.int32)
    exits, exit_stops = None, np.empty(0, np.int32)
    if b.s.get("pathways"):
        exits, exit_stops = _exits_near(b, box)
    offsets, stops, costs = b.walk.egress_points(origins, stop_ids, np.ascontiguousarray(env[near]), exit_stops, *pts,
                                                 exits=exits, limit_mm=EGRESS_LIMIT_MM)
    return {"link": (edge, v0, v1, d0, d1, dte), "offsets": offsets, "stops": stops, "costs": costs}


_EXITS: dict = {}


def _exit_data(b):
    """Outbound pathways (stop -> entrance, mm) and the entrances' coordinates and linkage, from the
    bundle (``bundle.add_exits`` writes them into an older one)."""
    key = str(b.folder)
    if key not in _EXITS:
        f = b.folder
        if not (f / "pathways" / "out_stop.npy").exists():
            raise FileNotFoundError(f"{f.name} has no exits: uv run python -m idf_transit.bundle {b.s.get('scenario')} --exits")
        link = np.stack([np.load(f / "entrances" / f"link{i}.npy") for i in range(6)], axis=1)
        _EXITS[key] = (np.load(f / "pathways" / "out_entrance.npy").astype(np.int64),
                       np.load(f / "pathways" / "out_stop.npy").astype(np.int64),
                       np.load(f / "pathways" / "out_mm.npy").astype(np.int64),
                       np.load(f / "entrances" / "lat.npy"), np.load(f / "entrances" / "lon.npy"),
                       link.astype(np.int32))
    return _EXITS[key]


def _exits_near(b, box, inbound: bool = False):
    """The exits that can reach points in ``box`` (within the 2 km walk, with a margin), for
    ``WalkGraph.egress_points``: their linkage and, per exit, its stops and traversals (CSR); and every
    stop with an exit pathway (sorted), whose plain costs give way to the exits'
    (stations.egress_table_with_exits). ``inbound``: the entrances and their times to the platforms instead."""
    e_ent, e_stop, e_mm, ent_lat, ent_lon, link = _exit_data(b)
    if inbound:
        e_ent, e_stop, e_mm = (np.asarray(x, np.int64) for x in b.pathways[:3])
    exit_stops = np.unique(e_stop).astype(np.int32)
    margin_lat = 2.2 * ENVELOPE_M / 111_000
    margin_lon = margin_lat / math.cos(math.radians((box[0] + box[1]) / 2))
    near = ((ent_lat > box[0] - margin_lat) & (ent_lat < box[1] + margin_lat) &
            (ent_lon > box[2] - margin_lon) & (ent_lon < box[3] + margin_lon))
    used = np.zeros(len(ent_lat), bool)
    used[e_ent] = True
    sel = np.flatnonzero(near & used)
    order = np.argsort(e_ent, kind="stable")
    ee, es, em = e_ent[order], e_stop[order], e_mm[order]
    lo, hi = np.searchsorted(ee, sel, "left"), np.searchsorted(ee, sel, "right")
    idx = np.concatenate([np.arange(a, z) for a, z in zip(lo, hi)]) if len(sel) else np.empty(0, np.int64)
    offsets = np.concatenate([[0], np.cumsum(hi - lo)]).astype(np.int64)
    L = link[sel]
    exits = (*(np.ascontiguousarray(L[:, k], np.int32) for k in range(6)), offsets,
             np.ascontiguousarray(es[idx], np.int32), np.ascontiguousarray(em[idx], np.int64))
    return exits, exit_stops


# ---- tiles of the lattice -------------------------------------------------
def tile_points(tx: int, ty: int, step_m: int = FINE_M):
    """Tile (tx, ty)'s points: LAEA centres of the lattice (``step_m``), row 0 = south, and WGS84."""
    import pyproj

    from .census import grid_index
    from .config import CRS_GRID, CRS_WGS84

    _, _, x0, y0 = grid_index()
    n = tile_size(step_m)
    i = np.arange(n)
    xs = x0 + (tx * n + i + 0.5) * step_m
    ys = y0 + (ty * n + i + 0.5) * step_m
    X, Y = np.meshgrid(xs, ys)
    lon, lat = pyproj.Transformer.from_crs(CRS_GRID, CRS_WGS84, always_xy=True).transform(X.ravel(), Y.ravel())
    return np.asarray(lat), np.asarray(lon)


class FineTiles:
    """Egress tables of lattice tiles (per step), built on demand and kept for the last ``budget`` points."""

    def __init__(self, b):
        self.b = b
        self.cache: OrderedDict = OrderedDict()  # (step, tx, ty) -> Egress
        self.points = 0
        self.budget = CACHE_POINTS  # points kept (shared with another network's in a comparison)
        self.lock = threading.Lock()

    def egress(self, tiles: list[tuple[int, int]], step_m: int = FINE_M):
        """idf_raptor.Egress per tile, the missing ones built together (one walk per stop)."""
        import idf_raptor

        size = tile_size(step_m)
        n = size * size
        keys = [(step_m, *t) for t in tiles]
        with self.lock:
            missing = [k for k in keys if k not in self.cache]
            if missing:
                pts = [tile_points(tx, ty, step_m) for _, tx, ty in missing]
                lat = np.concatenate([p[0] for p in pts])
                lon = np.concatenate([p[1] for p in pts])
                a = egress_table(self.b, lat, lon)
                for k, key in enumerate(missing):
                    lo, hi = k * n, (k + 1) * n
                    o = a["offsets"][lo:hi + 1]
                    self.cache[key] = idf_raptor.Egress(*(x[lo:hi] for x in a["link"]), o - o[0],
                                                        a["stops"][o[0]:o[-1]], a["costs"][o[0]:o[-1]])
                    self.points += n
            for k in keys:
                self.cache.move_to_end(k)
            wanted = set(keys)
            while self.points > max(self.budget, n * len(keys)) and next(iter(self.cache)) not in wanted:
                (st, _, _), _ = self.cache.popitem(last=False)
                self.points -= tile_size(st) ** 2
            return [self.cache[k] for k in keys]


def check_against_grid(b, cells: np.ndarray) -> dict:
    """The table built here for grid cell centres against the bundle's (R5's): per cell, the same
    (stop, cost) pairs? Built from the cells' own linkage, then from the Snapper's."""
    from .isochrones import grid_destinations

    g = grid_destinations()
    lat = g.geometry.y.to_numpy()[cells]
    lon = g.geometry.x.to_numpy()[cells]
    link = np.stack([np.load(b.folder / "grid" / f"link{i}.npy")[cells] for i in range(6)], axis=1)
    t = b.folder / ("grid_r5" if (b.folder / "grid_r5").exists() else "grid")  # R5's (the cell centres')
    off = np.load(t / "offsets.npy")
    stops = np.load(t / "stops.npy", mmap_mode="r")
    costs = np.load(t / "costs.npy", mmap_mode="r")
    out = {}
    for name, lk in (("grid linkage", link), ("snapper linkage", None)):
        a = egress_table(b, lat, lon, lk)
        bad = []
        for k, c in enumerate(cells):
            want = sorted(zip(stops[off[c]:off[c + 1]].tolist(), costs[off[c]:off[c + 1]].tolist()))
            got = sorted(zip(a["stops"][a["offsets"][k]:a["offsets"][k + 1]].tolist(),
                             a["costs"][a["offsets"][k]:a["offsets"][k + 1]].tolist()))
            if want != got:
                bad.append(int(c))
        out[name] = {"cells": len(cells), "identical": len(cells) - len(bad), "differing": bad[:10]}
        if lk is not None:
            out["linkage_identical"] = int((np.stack(a["link"], axis=1) == link).all(axis=1).sum())
    return out


def tile_minutes(b, tiles_eg: list, lat: float, lon: float, departure, off: tuple[str, ...] = (),
                 tagged: bool = False, n: int = TILE_POINTS * TILE_POINTS,
                 timed: bool = False, counts: list | None = None) -> tuple[list[np.ndarray], list[np.ndarray] | None]:
    """Whole minutes (UNREACHED kept) to each tile's points for a click, and with ``tagged`` their
    line tags: the click's transit search (``Bundle.route_search``, exact; the tagged search for line
    colours, as the 200 m map's) and its walk, propagated with each tile's egress table. ``n``: points per tile.
    ``timed``: the timed rider (ticket #60), as the 200 m map's timed mode (``Bundle.travel_times`` ``rider``): the
    click's rider search (``Bundle.rider_search``) read at the points (``Egress.rider_minutes``); then ``counts`` (a
    list) gets per tile (trip counts, minutes by rank), for a comparison (live.py, ``idf_raptor.keep_timed``)."""
    from .config import UNREACHED

    acc = b._access(lat, lon, with_walk=True)
    if acc is None:
        if counts is not None:
            counts.extend((np.zeros(n, np.uint8), np.full((8, n), 255, np.uint8)) for _ in tiles_eg)
        return [np.full(n, UNREACHED, np.int32) for _ in tiles_eg], ([np.zeros(n, np.int32) for _ in tiles_eg]
                                                                      if tagged else None)
    stops, secs, _, vertex_times, split = acc
    s = b.s
    prop = dict(speed_mm_per_s=b.walk_mm, egress_limit_s=s["max_walk_min"] * 60, max_travel_time_s=s["max_trip_min"] * 60)
    if timed:
        r = b.rider_search(lat, lon, departure, off, tagged=tagged)
        if r is None:  # (not linked: _access says so first)
            return tile_minutes(b, tiles_eg, 0.0, 0.0, departure, off, tagged, n, timed, counts)
        mins, tags = [], []
        for e in tiles_eg:
            direct = e.direct_times(vertex_times, on_street_mm_per_s=b.walk_mm, off_street_mm_per_s=b.off_mm,
                                    origin_split=split)
            if tagged:
                m, g = e.rider_minutes_tagged(b.planner(), r, direct, **prop)
                tags.append(g)
            else:
                alts, c = e.rider_minutes(b.planner(), r, direct, **prop)
                m = np.where(alts[0] == 255, UNREACHED, alts[0].astype(np.int32))
                if counts is not None:
                    counts.append((c, alts))
            mins.append(m)
        return mins, (tags if tagged else None)
    if tagged:
        transit = b.transit(departure.date(), off)
        if len(stops):
            st, sg = transit.route_tagged(stops, secs, b.pattern_tags(), **b._request(departure))
        else:
            st = np.full((s["window_min"], transit.n_stops), UNREACHED, np.int32)
            sg = np.zeros_like(st)
    else:
        st = b.route_search(lat, lon, departure, off, acc[:3])
        sg = np.zeros_like(st)
    mins, tags = [], []
    for e in tiles_eg:
        direct = e.direct_times(vertex_times, on_street_mm_per_s=b.walk_mm, off_street_mm_per_s=b.off_mm,
                                origin_split=split)
        m, g = e.propagate_tagged(st, sg, direct, **prop, percentile=b.percentile())
        mins.append(m)
        tags.append(g)
    return mins, (tags if tagged else None)


def search_minutes(b, tiles: list[tuple[int, int]], lat: float, lon: float, departure, off: tuple[str, ...] = (),
                   step_m: int = FINE_M, timed: bool = False) -> list[np.ndarray]:
    """``tile_minutes``' minutes (untagged) without egress tables, the web version's way (wasm.rs
    fine_minutes): idf_raptor ``WalkGraph.search_minutes``, one walk search from every stop per
    departure minute, on one thread. The same minutes; a check of the web engine's algorithm. ``timed``: the timed
    rider's (the planner's times searched, the rider's read at the points), as ``tile_minutes``."""
    import idf_raptor

    from .bundle import LINK_RADIUS_M
    from .config import UNREACHED

    s = b.s
    n = tile_size(step_m) ** 2
    pts = [tile_points(tx, ty, step_m) for tx, ty in tiles]
    la = np.ascontiguousarray(np.concatenate([p[0] for p in pts]))
    lo = np.ascontiguousarray(np.concatenate([p[1] for p in pts]))
    acc = b._access(lat, lon, with_walk=True)
    if acc is None:
        return [np.full(n, UNREACHED, np.int32) for _ in tiles]
    sp = b.snapper.find_splits(la, lo, LINK_RADIUS_M)
    link = [np.ascontiguousarray(sp[:, k], np.int32) for k in (0, 2, 3, 4, 5, 6)]
    fl, fo = b.vertex_fixed
    sv = b.stop_vertex
    env = stop_envelopes(fl[sv], fo[sv])
    box = (la.min(), la.max(), lo.min(), lo.max())
    near = (env[:, 1] > box[0]) & (env[:, 0] < box[1]) & (env[:, 3] > box[2]) & (env[:, 2] < box[3])
    exits, exit_stops = _exits_near(b, box) if s.get("pathways") else (None, np.empty(0, np.int32))
    rider = dict()
    if timed:
        r = b.rider_search(lat, lon, departure, off)
        st = r.planned()
        rider = dict(ridden=np.ascontiguousarray(r.ridden(), np.int32), early_s=b.planner().rules[2])
    else:
        st = b.route_search(lat, lon, departure, off, acc[:3])
    eg = idf_raptor.Egress(*link, np.zeros(len(la) + 1, np.int64), np.empty(0, np.int32), np.empty(0, np.int32))
    direct = eg.direct_times(acc[3], on_street_mm_per_s=b.walk_mm, off_street_mm_per_s=b.off_mm, origin_split=acc[4])
    m = b.walk.search_minutes(np.ascontiguousarray(sv[near], np.int32), np.ascontiguousarray(b.stop[near], np.int32),
                              np.ascontiguousarray(env[near]), exit_stops, *link, la, lo, np.ascontiguousarray(st, np.int32),
                              np.ascontiguousarray(direct, np.int32), b.walk_mm, s["max_walk_min"] * 60, s["max_trip_min"] * 60,
                              s["percentiles"][0], exits=exits,
                              vertex_fixed=(np.ascontiguousarray(fl, np.int32), np.ascontiguousarray(fo, np.int32)),
                              **rider)
    if timed:
        m = np.where(m[0][0] == 255, UNREACHED, m[0][0].astype(np.int32))
    return [m[k * n:(k + 1) * n] for k in range(len(tiles))]


def point_series(b, eg: dict, o_lat: float, o_lon: float, start: dt.datetime, n: int = 120) -> np.ndarray:
    """Seconds from (o_lat, o_lon) to the egress table's one point for departures start + 0..n-1 min
    (np.inf unreached), as PerTargetPropagater computes each minute before the percentiles."""
    import idf_raptor

    from .config import UNREACHED

    out = np.full(n, np.inf)
    acc = b._access(o_lat, o_lon, with_walk=True)
    if acc is None:
        return out
    stops, secs, _, vertex_times, split = acc
    e = idf_raptor.Egress(*eg["link"], eg["offsets"], eg["stops"], eg["costs"])
    direct = int(e.direct_times(vertex_times, on_street_mm_per_s=b.walk_mm, off_street_mm_per_s=b.off_mm,
                                origin_split=split)[0])
    s = b.s
    req = b._request(start)
    req["to_time"] = req["from_time"] + n * 60
    transit = b.transit(start.date())
    st = transit.route(stops, secs, **req) if len(stops) else np.full((n, transit.n_stops), UNREACHED, np.int32)
    es = eg["stops"].astype(int)
    esec = eg["costs"].astype(np.int64) // b.walk_mm
    ok = esec < s["max_walk_min"] * 60
    es, esec = es[ok], esec[ok]
    max_s = s["max_trip_min"] * 60
    for i in range(n):
        t = st[i, es].astype(np.int64)
        cand = np.where(t < UNREACHED, t + esec, np.iinfo(np.int64).max)
        cand = cand[cand < max_s]
        best = min(int(cand.min()) if len(cand) else UNREACHED, direct)
        out[n - 1 - i] = best if best < UNREACHED else np.inf  # ascending departure minutes
    return out
