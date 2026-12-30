"""R5's own computations, the references the Rust engine must reproduce byte for
byte (scripts/verify_fastraptor.py, tests/test_fastraptor.py), and the "r5"
engine of ``isochrones.travel_time_matrix``. They need R5's walking tables, so
each call keeps them for the rest of the process (network.ensure_distance_tables).
"""

from __future__ import annotations

import numpy as np

from .engine import UNREACHED, Access, _r5_search_limit
from .jvm import import_r5py
from .network import ensure_distance_tables, load_network


def access_r5(task, lat: float | None = None, lon: float | None = None, limit_s: int | None = None) -> Access | None:
    """R5's walk access search (TravelTimeComputer, part I, for WALK): the reference.

    ``limit_s`` overrides R5's search time limit (by default
    ``min(maxTripDuration, maxWalkTime)``, or the trip limit without transit).
    R5 keeps states strictly below the limit. Returns None when the origin
    can't be linked to the street network.
    """
    import_r5py()
    from com.conveyal.r5.analyst.scenario import PickupWaitTimes
    from com.conveyal.r5.profile import StreetMode
    from com.conveyal.r5.streets import StreetRouter

    net = load_network()._transport_network
    if lat is not None:
        task.fromLat, task.fromLon = lat, lon
    assert net.streetLayer.getAccessService(task.fromLat, task.fromLon, StreetMode.WALK) == PickupWaitTimes.NO_WAIT_ALL_STOPS
    sr = StreetRouter(net.streetLayer)
    sr.profileRequest = task
    sr.streetMode = StreetMode.WALK
    if not sr.setOrigin(task.fromLat, task.fromLon):
        return None
    sr.timeLimitSeconds = limit_s if limit_s is not None else _r5_search_limit(task, int(task.maxWalkTime))
    sr.quantityToMinimize = StreetRouter.State.RoutingVariable.DURATION_SECONDS
    sr.route()
    reached = sr.getReachedStops()
    vr = sr.getReachedVertices()
    vt = np.full(int(net.streetLayer.getVertexCount()), UNREACHED, np.int32)
    vt[np.asarray(vr.keys(), np.int64)] = np.asarray(vr.values(), np.int32)
    split = sr.getOriginSplit()
    return Access(reached, np.asarray(reached.keys(), np.int32), np.asarray(reached.values(), np.int32), sr,
                  vertex_times=vt, split=(int(split.edge), int(split.distance0_mm), int(split.distanceToEdge_mm)),
                  initial=_initial_states_r5(task))


def _initial_states_r5(task) -> dict[int, int]:
    """Vertex -> seconds of R5's initial states (the two ends of the origin's
    edge), which it records whatever its time limit: a search limited to 1 s
    returns only them (0 would mean no limit)."""
    import_r5py()
    from com.conveyal.r5.profile import StreetMode
    from com.conveyal.r5.streets import StreetRouter

    sr = StreetRouter(load_network()._transport_network.streetLayer)
    sr.profileRequest = task
    sr.streetMode = StreetMode.WALK
    if not sr.setOrigin(task.fromLat, task.fromLon):
        return {}
    sr.timeLimitSeconds = 1
    sr.quantityToMinimize = StreetRouter.State.RoutingVariable.DURATION_SECONDS
    sr.route()
    reached = sr.getReachedVertices()
    return dict(zip(np.asarray(reached.keys()).tolist(), np.asarray(reached.values()).tolist()))


def synthetic_access(stops, seconds) -> Access:
    """Access times not produced by a street search, for testing."""
    import_r5py()
    from gnu.trove.map.hash import TIntIntHashMap

    m = TIntIntHashMap()
    for s, t in zip(stops, seconds):
        m.put(int(s), int(t))
    return Access(m, np.asarray(m.keys(), np.int32), np.asarray(m.values(), np.int32))


def route_r5(task, acc: Access) -> np.ndarray:
    """Reference: R5's own FastRaptorWorker on the same request and access times."""
    import_r5py()
    from com.conveyal.r5.profile import FastRaptorWorker

    tl = load_network()._transport_network.transitLayer
    jmap = acc.jmap if acc.jmap is not None else synthetic_access(acc.stops, acc.seconds).jmap
    result = FastRaptorWorker(tl, task, jmap).route()
    return np.array([np.asarray(row, dtype=np.int32) for row in result], dtype=np.int32).reshape(len(result), -1)


def travel_times_minutes_r5(task, pointset) -> np.ndarray:
    """Reference: R5's complete TravelTimeComputer, (n_percentiles, n_points)
    minutes, unreached = 2**31 - 1 (as ``engine.travel_times_minutes``)."""
    import_r5py()
    from com.conveyal.r5.analyst import TravelTimeComputer

    ensure_distance_tables()
    task.destinationPointSets = [pointset]
    values = TravelTimeComputer(task, load_network()._transport_network).computeTravelTimes().travelTimes.getValues()
    return np.array([np.asarray(v, np.int32) for v in values], np.int32)


# --------------------------------------------------------------------------- #
# Samples for the bundle checks (scripts/verify_bundle.py, the stored reference
# of scripts/make_test_reference.py)
# --------------------------------------------------------------------------- #
def snap_points(rng, n_cells: int | None = 30_000, n_random: int = 20_000, n_vertices: int = 10_000,
                n_on: int = 3000, n_entrances: int | None = None) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """Points for the findSplit check, by kind: grid cell centroids (``n_cells``,
    None = all), random points over the region and beyond (some too far from
    any street), station entrances, points jittered a few metres around street
    vertices (ties, segment ends) and points on vertices."""
    from .isochrones import grid_destinations
    from .stations import entrances

    sl = load_network()._transport_network.streetLayer
    cells = grid_destinations()
    clat, clon = cells.geometry.y.to_numpy(), cells.geometry.x.to_numpy()
    idx = np.arange(len(clat)) if n_cells is None else rng.choice(len(clat), min(n_cells, len(clat)), replace=False)
    lat0, lat1, lon0, lon1 = clat.min() - 0.05, clat.max() + 0.05, clon.min() - 0.08, clon.max() + 0.08
    vlat = np.asarray(sl.vertexStore.fixedLats.toArray()) / 1e7
    vlon = np.asarray(sl.vertexStore.fixedLons.toArray()) / 1e7
    vi = rng.choice(len(vlat), n_vertices, replace=False)
    ent = entrances()
    ei = np.arange(len(ent)) if n_entrances is None else rng.choice(len(ent), min(n_entrances, len(ent)), replace=False)
    return {
        "grid centroids": (clat[idx], clon[idx]),
        "random points": (rng.uniform(lat0, lat1, n_random), rng.uniform(lon0, lon1, n_random)),
        "entrances": (ent.lat.to_numpy()[ei], ent.lon.to_numpy()[ei]),
        "near vertices": (vlat[vi] + rng.normal(0, 2e-5, len(vi)), vlon[vi] + rng.normal(0, 3e-5, len(vi))),
        "on vertices": (vlat[vi[:n_on]], vlon[vi[:n_on]]),
    }


def find_splits_r5(lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
    """R5's StreetLayer.findSplit (1600 m, WALK) at each point: (n, 7) int64
    (edge, seg, vertex0, vertex1, distance0_mm, distance1_mm, distanceToEdge_mm),
    -1 where unlinked; the layout of ``idf_raptor.Snapper.find_splits``."""
    import_r5py()
    from com.conveyal.r5.profile import StreetMode

    sl = load_network()._transport_network.streetLayer
    out = np.full((len(lat), 7), -1, np.int64)
    for i in range(len(lat)):
        s = sl.findSplit(float(lat[i]), float(lon[i]), 1600.0, StreetMode.WALK)
        if s is not None:
            out[i] = [s.edge, s.seg, s.vertex0, s.vertex1, s.distance0_mm, s.distance1_mm, s.distanceToEdge_mm]
    return out


def isochrone_origins(rng, n_populated: int, n_uniform: int) -> list[tuple[float, float]]:
    """Origins for the isochrone check: populated grid cells, then uniform
    points over the region (48.6-49.1 N, 2.0-2.7 E)."""
    from .census import load_grid
    from .isochrones import grid_destinations

    cells = grid_destinations()
    clat, clon = cells.geometry.y.to_numpy(), cells.geometry.x.to_numpy()
    populated = np.flatnonzero((load_grid()["pop"] > 0).to_numpy())
    pick = rng.choice(populated, n_populated, replace=False)
    return [(clat[i], clon[i]) for i in pick] + list(zip(rng.uniform(48.6, 49.1, n_uniform),
                                                         rng.uniform(2.0, 2.7, n_uniform)))
