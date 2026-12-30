"""What the Rust engine reads out of R5 (JVM): requests, timetables, the street
graph, point-set linkages and egress tables, origin snapping, entrance walks.

Every function here needs the network loaded in R5; the engine module calls them
on a cache miss, the bundle module when writing a bundle. Java is imported inside
the functions, so importing this module starts nothing.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import threading
from functools import lru_cache

import numpy as np

from .config import UNREACHED, WALK_SPEED_KMH
from .jvm import import_r5py
from .network import load_network

LINK_RADIUS_M = 1600.0  # StreetLayer.LINK_RADIUS_METERS, what StreetRouter.setOrigin uses
_LOCK = threading.Lock()


# --------------------------------------------------------------------------- #
# Requests
# --------------------------------------------------------------------------- #
def request(
    origin: tuple[float, float] | None = None,
    departure: dt.datetime | None = None,
    *,
    modes=("TRANSIT", "WALK"),
    departure_time_window: dt.timedelta = dt.timedelta(minutes=60),
    max_time: dt.timedelta = dt.timedelta(minutes=120),
    speed_walking: float = WALK_SPEED_KMH,
    max_public_transport_rides: int = 8,
    max_time_walking: dt.timedelta | None = None,
    percentiles: tuple[int, ...] = (50,),
):
    """The Java AnalysisWorkerTask r5py would send (same as travel_time_matrix)."""
    from shapely.geometry import Point

    from .isochrones import _departure

    kwargs = dict(
        departure=_departure(departure),
        departure_time_window=departure_time_window,
        percentiles=list(percentiles),
        max_time=max_time,
        speed_walking=speed_walking,
        max_public_transport_rides=max_public_transport_rides,
    )
    if max_time_walking is not None:
        kwargs["max_time_walking"] = max_time_walking
    point = Point(origin[1], origin[0]) if origin is not None else None
    return regional_task(point, modes, **kwargs)


def regional_task(point, modes, **kwargs):
    """``r5py.RegionalTask(...)._regional_task``: transport modes by name (r5py.TransportMode)."""
    r5py = import_r5py()
    from r5py.r5.regional_task import RegionalTask

    kwargs["transport_modes"] = [r5py.TransportMode[m] for m in modes]
    return RegionalTask(load_network(), origin=point, destinations=None, **kwargs)._regional_task


def walk_speed_on_street(task) -> float:
    """``task.getSpeedForMode(StreetMode.WALK)`` (m/s, a Java float)."""
    import_r5py()
    from com.conveyal.r5.profile import StreetMode

    return float(task.getSpeedForMode(StreetMode.WALK))


# --------------------------------------------------------------------------- #
# Timetables
# --------------------------------------------------------------------------- #
def _int_list(tlist) -> np.ndarray:
    return np.asarray(tlist.toArray(), dtype=np.int32) if tlist is not None else np.empty(0, np.int32)


def _csr(lists) -> tuple[np.ndarray, np.ndarray]:
    offsets = np.zeros(len(lists) + 1, dtype=np.int64)
    offsets[1:] = np.cumsum([len(x) for x in lists])
    data = np.concatenate(lists).astype(np.int32) if lists else np.empty(0, np.int32)
    return offsets, data


# Service days. "r5": the trips of the query date's services, timed from its
# midnight, as R5 does. GTFS times past midnight (24:00-31:00) belong to the
# previous day's services, so a query at 00:30 sees none of them: IDFM lists the
# last metros, trams and many buses that way (no metro at all at 00:15), and a
# sixth of the Noctilien night buses. "span": also the previous day's trips
# that run past midnight, shifted by -24 h, and the next day's trips that start
# before NEXT_DAY_S, shifted by +24 h (windows across midnight), each merged
# into its pattern in R5's trip order (by first departure). At times where no
# shifted trip can be boarded (most of the day) the result is R5's; where one
# can, it is what R5 would compute with those trips in its timetable.
SERVICE_DAYS = ("r5", "span")
NEXT_DAY_S = 8 * 3600  # next-day trips kept: first departure before 08:00 (32:00 once shifted)
DAY_S = 86400


def _overtakes(dep: np.ndarray) -> bool:
    """R5 FilteredPattern: some trip departs a stop before the previous trip
    (rows = trips in order, columns = stops)."""
    return bool(len(dep) > 1 and (dep[1:] < dep[:-1]).any())


def export_arrays(task, service_days: str = "r5") -> dict[str, np.ndarray | int]:
    """R5's transit data for this request's date and transit modes, as arrays
    (``service_days``: see SERVICE_DAYS)."""
    import_r5py()
    from com.conveyal.r5.transit import PickDropType

    if service_days not in SERVICE_DAYS:
        raise ValueError(f"service_days must be one of {SERVICE_DAYS}")
    tl = load_network()._transport_network.transitLayer
    if tl.hasFrequencies:
        raise NotImplementedError("network has frequency-based trips; only scheduled trips are ported")
    services = tl.getActiveServicesForDate(task.date)
    filtered = tl.filteredPatternCache.get(task.transitModes, services)
    # other days: (filtered patterns, shift in seconds, which of their trips to keep)
    others = []
    if service_days == "span":
        for days, keep in ((-1, lambda d, a: a.max() >= DAY_S), (1, lambda d, a: d.min() < NEXT_DAY_S)):
            f = tl.filteredPatternCache.get(task.transitModes, tl.getActiveServicesForDate(task.date.plusDays(days)))
            others.append((f, days * DAY_S, keep))
    n_stops = int(tl.getStopCount())
    n_patterns = int(tl.tripPatterns.size())
    none = PickDropType.NONE
    from .jvm import bulk

    b = bulk()  # one Java call per pattern instead of one per trip and per stop

    stops, pickup, dropoff = [], [], []
    running = np.zeros(n_patterns, dtype=bool)
    no_overtaking = np.zeros(n_patterns, dtype=bool)
    n_trips = np.zeros(n_patterns, dtype=np.int64)
    time_offsets = np.zeros(n_patterns, dtype=np.int64)
    deps, arrs, total = [], [], 0
    for p in range(n_patterns):
        pattern = tl.tripPatterns.get(p)
        s = np.asarray(pattern.stops, dtype=np.int32)
        stops.append(s)
        if b is not None:
            pickup.append(np.asarray(b.allowed(pattern.pickups), bool))
            dropoff.append(np.asarray(b.allowed(pattern.dropoffs), bool))
        else:
            pickup.append(np.array([x != none for x in pattern.pickups], dtype=bool))
            dropoff.append(np.array([x != none for x in pattern.dropoffs], dtype=bool))
        time_offsets[p] = total

        def trips_of(f):
            fp = f.patterns.get(p)
            if fp is None or not f.runningScheduledPatterns.get(p):
                return None, []
            trips = fp.runningScheduledTrips
            if b is not None:
                n = int(trips.size())
                d = np.asarray(b.times(trips, True), np.int32).reshape(n, len(s))
                a = np.asarray(b.times(trips, False), np.int32).reshape(n, len(s))
                return fp, list(zip(d, a))
            return fp, [(np.asarray(trips.get(t).departures, np.int32), np.asarray(trips.get(t).arrivals, np.int32))
                        for t in range(trips.size())]

        fp, own = trips_of(filtered)
        extra = []
        for f, shift, keep in others:
            extra += [(d + shift, a + shift) for d, a in trips_of(f)[1] if keep(d, a)]
        if not own and not extra:
            continue
        running[p] = True
        if extra:
            merged = own + extra
            first = [d[0] if len(d) else 0 for d, _ in merged]
            order = sorted(range(len(merged)), key=lambda i: first[i])  # stable: same-time trips keep their order
            merged = [merged[i] for i in order]
            no_overtaking[p] = not _overtakes(np.stack([d for d, _ in merged]))
        else:
            merged = own  # R5's own trips, order and flag: R5's result exactly
            no_overtaking[p] = bool(fp.noScheduledOvertaking)
        n_trips[p] = len(merged)
        for d, a in merged:
            deps.append(d)
            arrs.append(a)
        total += int(n_trips[p]) * len(s)

    pattern_offsets, pattern_stops = _csr(stops)
    stop_pattern_offsets, stop_patterns = _csr([_int_list(tl.patternsForStop.get(s)) for s in range(n_stops)])
    street_offsets, street = _csr([_int_list(tl.streetTransfers.get(s)) for s in range(n_stops)])
    gtfs = tl.gtfsTransfers
    gtfs_offsets, gtfs_pairs = _csr([_int_list(gtfs.get(s)) if gtfs.containsKey(s) else np.empty(0, np.int32) for s in range(n_stops)])
    return dict(
        n_stops=n_stops,
        pattern_offsets=pattern_offsets,
        pattern_stops=pattern_stops,
        pickup=np.concatenate(pickup),
        dropoff=np.concatenate(dropoff),
        running=running,
        no_overtaking=no_overtaking,
        n_trips=n_trips,
        time_offsets=time_offsets,
        departures=np.concatenate(deps) if deps else np.empty(0, np.int32),
        arrivals=np.concatenate(arrs) if arrs else np.empty(0, np.int32),
        stop_pattern_offsets=stop_pattern_offsets,
        stop_patterns=stop_patterns,
        street_transfer_offsets=street_offsets,
        street_transfers=street,
        gtfs_transfer_offsets=gtfs_offsets,
        gtfs_transfers=gtfs_pairs,
    )


# --------------------------------------------------------------------------- #
# Streets
# --------------------------------------------------------------------------- #
def _arr(trove) -> np.ndarray:
    return np.asarray(trove.toArray(), np.int32)


def walk_graph_arrays(tn, step_free: bool | None = None) -> tuple:
    """``idf_raptor.WalkGraph`` arguments for an R5 TransportNetwork: from, to,
    lengths_mm, flags, number of vertices. ``step_free`` (default: a step-free
    scenario in use): walking off the edges wheelchairs aren't allowed on
    (step_free.walk_flags), for the walks; snapping keeps R5's flags."""
    from . import config
    from . import step_free as sf

    es = tn.streetLayer.edgeStore
    flags = _arr(es.flags)
    if sf.is_step_free(config.SCENARIO) if step_free is None else step_free:
        flags = sf.walk_flags(flags)
    return (_arr(es.fromVertices), _arr(es.toVertices), _arr(es.lengths_mm), flags,
            int(tn.streetLayer.vertexStore.getVertexCount()))


def stop_vertex_arrays(tn) -> tuple[np.ndarray, np.ndarray]:
    """(street vertex, stop) of every stop linked to the street network, by stop."""
    m = tn.transitLayer.stopForStreetVertex
    stop_vertex, stop = np.asarray(m.keys(), np.int64), np.asarray(m.values(), np.int32)
    o = np.argsort(stop, kind="stable")
    return stop_vertex[o], stop[o]


def street_arrays(tn) -> dict[str, np.ndarray]:
    """Walk graph, snapping geometry (idf_raptor.Snapper) and stops at vertices,
    as the bundle stores them."""
    import_r5py()
    import java.nio

    from .jvm import bulk

    es, vs = tn.streetLayer.edgeStore, tn.streetLayer.vertexStore
    geoms = es.geometries
    if (b := bulk()) is not None:  # one Java call each (2.3 M geometries: ~12 s one by one)
        lens = np.asarray(b.lengths(geoms), np.int64)
        geom = np.asarray(b.concat(geoms), np.int32)
    else:
        lens = np.fromiter((len(g) for g in geoms), np.int64, count=int(geoms.size()))
        buf = java.nio.IntBuffer.allocate(int(lens.sum()))
        for g in geoms:
            if len(g):
                buf.put(g)
        geom = np.asarray(buf.array(), np.int32)
    geom_offsets = np.zeros(len(lens) + 1, np.int64)
    geom_offsets[1:] = np.cumsum(lens)
    f, t, mm, flags, _ = walk_graph_arrays(tn, step_free=False)  # snapping: R5's flags
    walk = walk_graph_arrays(tn)[3]  # walks: step-free ones for a step-free network
    stop_vertex, stop = stop_vertex_arrays(tn)
    return {"from": f, "to": t, "lengths_mm": mm, "flags": flags, "walk_flags": walk, "fixed_lats": _arr(vs.fixedLats),
            "fixed_lons": _arr(vs.fixedLons), "geom_offsets": geom_offsets, "geom": geom,
            "stop_vertex": stop_vertex, "stop": stop}


def find_split(lat: float, lon: float) -> dict | None:
    """R5's StreetLayer.findSplit (WALK, LINK_RADIUS_M), as ``idf_raptor.Snapper.find_split``
    returns it; None when no street is near enough."""
    import_r5py()
    from com.conveyal.r5.profile import StreetMode

    sp = load_network()._transport_network.streetLayer.findSplit(float(lat), float(lon), LINK_RADIUS_M,
                                                                  StreetMode.WALK)
    if sp is None:
        return None
    return {"edge": int(sp.edge), "seg": int(sp.seg), "vertex0": int(sp.vertex0), "vertex1": int(sp.vertex1),
            "distance0_mm": int(sp.distance0_mm), "distance1_mm": int(sp.distance1_mm),
            "distance_to_edge_mm": int(sp.distanceToEdge_mm)}


# --------------------------------------------------------------------------- #
# Point sets: linkage and egress tables
# --------------------------------------------------------------------------- #
@lru_cache(maxsize=1)
def grid_pointset():
    """The grid as an R5 point set, built once and reused for every query.

    r5py builds a new Java point set for each TravelTimeMatrix call, and R5
    then links all 304k points to the street network again before routing:
    about 7 s of a 8 s query. R5 caches that linking per point-set object,
    so reusing one object leaves only the routing itself (~1-2 s).
    """
    from .isochrones import grid_destinations

    return _pointset(grid_destinations())


@lru_cache(maxsize=1)
def entrance_pointset():
    """Station entrances as an R5 point set (linked to the street network like the grid)."""
    import geopandas as gpd

    from .stations import entrances

    ent = entrances()
    return _pointset(gpd.GeoDataFrame({"id": ent.entrance_id}, geometry=gpd.points_from_xy(ent.lon, ent.lat),
                                      crs="EPSG:4326"))


def _pointset(points):
    import_r5py()  # before any r5py import: it sets the JVM heap
    from r5py.r5.regional_task import RegionalTask

    task = RegionalTask(load_network(), origin=None, destinations=None)
    task.destinations = points
    return task._regional_task.destinationPointSets[0]


def pointset_key(pointset) -> str:
    """A fingerprint of an R5 point set: size, envelope and a strided sample of
    its points (all of them below 20k)."""
    import hashlib

    n = int(pointset.featureCount())
    step = 1 if n < 20_000 else n // 20_000
    idx = list(range(0, n, step)) + [n - 1]
    env = pointset.getWgsEnvelope()
    parts = [n, env.getMinX(), env.getMinY(), env.getMaxX(), env.getMaxY()]
    parts += [round(float(pointset.getLat(i)), 7) for i in idx] + [round(float(pointset.getLon(i)), 7) for i in idx]
    return hashlib.sha1(repr(parts).encode()).hexdigest()[:16]


def egress_arrays(pointset) -> dict:
    """A point set's WALK linkage and egress cost table, as R5's PerTargetPropagater
    reads them (R5 builds the table from its walking tables: ensure them first)."""
    import_r5py()
    from com.conveyal.r5.profile import StreetMode
    from com.conveyal.r5.streets import StreetRouter

    RoutingVariable = StreetRouter.State.RoutingVariable

    from . import step_free

    net = load_network()._transport_network
    # entrances: linked as for everyone (a step-free network's islands, step_free.islands_walkable)
    entrances = pointset is entrance_pointset()
    with step_free.islands_walkable() if entrances else contextlib.nullcontext():
        linked = net.linkageCache.getLinkage(pointset, net.streetLayer, StreetMode.WALK)
        table = linked.getEgressCostTable()
    if table.linkageCostUnit != RoutingVariable.DISTANCE_MILLIMETERS or table.egressStopDelaysSeconds is not None:
        raise NotImplementedError("only distance-based egress tables without pick-up delays are ported")
    table.destructivelyTransposeForPropagationAsNeeded()  # as PerTargetPropagater does

    edges = np.asarray(linked.edges, dtype=np.int32)
    es = net.streetLayer.edgeStore
    fv = np.asarray(es.fromVertices.toArray(), dtype=np.int32)
    tv = np.asarray(es.toVertices.toArray(), dtype=np.int32)
    pair, backward = np.maximum(edges, 0) >> 1, (edges & 1).astype(bool)
    v0 = np.where(backward, tv[pair], fv[pair])  # EdgeStore.Edge.getFromVertex
    v1 = np.where(backward, fv[pair], tv[pair])
    stops, costs = [], []
    for i in range(len(edges)):
        m = table.getCostTableForPoint(i)
        stops.append(np.asarray(m.keys(), np.int32) if m is not None else np.empty(0, np.int32))
        costs.append(np.asarray(m.values(), np.int32) if m is not None else np.empty(0, np.int32))
    offsets, table_stops = _csr(stops)
    link = (edges, v0.astype(np.int32), v1.astype(np.int32),
            np.asarray(linked.distances0_mm, np.int32), np.asarray(linked.distances1_mm, np.int32),
            np.asarray(linked.distancesToEdge_mm, np.int32))
    return {"link": link, "offsets": offsets, "stops": table_stops, "costs": np.concatenate(costs).astype(np.int32)}


def linkage_arrays(pointset) -> dict:
    """A point set's WALK linkage only (``egress_arrays``' "link"), without R5's egress cost table:
    no walking tables needed (the bundle's entrances, Q3 of the 2026-12-11 build review)."""
    import_r5py()
    from com.conveyal.r5.profile import StreetMode

    from . import step_free

    net = load_network()._transport_network
    entrances = pointset is entrance_pointset()
    with step_free.islands_walkable() if entrances else contextlib.nullcontext():
        linked = net.linkageCache.getLinkage(pointset, net.streetLayer, StreetMode.WALK)
    edges = np.asarray(linked.edges, dtype=np.int32)
    es = net.streetLayer.edgeStore
    fv = np.asarray(es.fromVertices.toArray(), dtype=np.int32)
    tv = np.asarray(es.toVertices.toArray(), dtype=np.int32)
    pair, backward = np.maximum(edges, 0) >> 1, (edges & 1).astype(bool)
    v0 = np.where(backward, tv[pair], fv[pair])
    v1 = np.where(backward, fv[pair], tv[pair])
    return {"link": (edges, v0.astype(np.int32), v1.astype(np.int32), np.asarray(linked.distances0_mm, np.int32),
                     np.asarray(linked.distances1_mm, np.int32), np.asarray(linked.distancesToEdge_mm, np.int32))}


def drop_linkage_cache() -> None:
    """Forget R5's linkages (and the egress tables they keep): rebuilt if R5 needs them."""
    import_r5py()
    from com.conveyal.r5.analyst import LinkageCache

    load_network()._transport_network.linkageCache = LinkageCache()


# --------------------------------------------------------------------------- #
# Walks from station entrances (stations.exit_walks)
# --------------------------------------------------------------------------- #
def entrance_walks(lats, lons, grid_egress, limit_mm: int, workers: int) -> list[tuple]:
    """For each entrance, R5's street search by distance (up to ``limit_mm``) turned
    into distances to every grid point with the grid's own linkage: (entrance,
    points, mm) per linked entrance."""
    import_r5py()
    from . import config, step_free

    with step_free.islands_walkable():  # entrances linked as for everyone (step-free islands)
        return _entrance_walks(lats, lons, grid_egress, limit_mm, workers, step_free.is_step_free(config.SCENARIO))


def _entrance_walks(lats, lons, grid_egress, limit_mm, workers, wheelchair):
    from concurrent.futures import ThreadPoolExecutor

    from com.conveyal.r5.profile import StreetMode
    from com.conveyal.r5.streets import StreetRouter

    net = load_network()._transport_network
    task = request(None)
    task.wheelchair = wheelchair  # R5's wheelchair walks (ALLOWS_WHEELCHAIR edges)
    n_vertices = int(net.streetLayer.getVertexCount())

    def walk(e: int):
        sr = StreetRouter(net.streetLayer)
        sr.profileRequest = task
        sr.streetMode = StreetMode.WALK
        sr.quantityToMinimize = StreetRouter.State.RoutingVariable.DISTANCE_MILLIMETERS
        sr.distanceLimitMeters = limit_mm // 1000
        if not sr.setOrigin(float(lats[e]), float(lons[e])):
            return None  # entrance not near any street
        sr.route()
        reached = sr.getReachedVertices()
        vd = np.full(n_vertices, UNREACHED, np.int32)
        vd[np.asarray(reached.keys(), np.int64)] = np.asarray(reached.values(), np.int32)
        split = sr.getOriginSplit()
        # timeToPoint with speeds of 1 mm/s gives distances in mm
        d = grid_egress.direct_times(vd, on_street_mm_per_s=1, off_street_mm_per_s=1,
                                     origin_split=(int(split.edge), int(split.distance0_mm),
                                                   int(split.distanceToEdge_mm)))
        pts = np.flatnonzero(d <= limit_mm)
        return np.full(len(pts), e, np.int32), pts.astype(np.int32), d[pts].astype(np.int32)

    with ThreadPoolExecutor(workers) as pool:  # R5 searches run in Java threads
        return [r for r in pool.map(walk, range(len(lats))) if r is not None]
