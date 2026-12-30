"""Travel times from an origin to every 200 m cell, isochrone polygons, reach."""

from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

import geopandas as gpd
import numpy as np
from shapely.geometry import Point

from . import settings
from .census import load_grid
from .config import CRS_GRID, CRS_WGS84, WALK_SPEED_KMH
from .network import representative_weekday

log = logging.getLogger(__name__)

DEFAULT_MODES = ("TRANSIT", "WALK")

# Default walking limit for every walking leg (R5's own default; r5py would use
# max_time). Capped at max_time. 90 -> 30 min changes 0.4% of residents' times
# and costs 1.8x less (README, "Walking limits").
MAX_WALK = dt.timedelta(minutes=settings.MAX_WALK_MIN)

# The model and engine options come from the settings module (environment:
# IDF_ENGINE, IDF_DEVICE, IDF_TRANSFERS, IDF_SERVICE_DAYS, IDF_PATHWAYS,
# IDF_WORKERS). Read-only views of them, under their old names:
#
# - ENGINE: "rust", transit search and propagation in Rust (rust/idf_raptor),
#   byte-identical to R5 (scripts/verify_fastraptor.py), ~3x less work per
#   origin; "r5", all R5.
# - DEVICE: transit search and propagation on the GPU (Rust engine only):
#   "auto" when the extension has GPU support and a GPU works, "gpu" required,
#   "cpu" never. Identical results.
# - TRANSFERS (Rust engine): "idfm" applies IDFM's declared minimum transfer
#   times on top of R5's street walks; "r5" is R5's own model. R5's is ~2.2 min
#   per transfer faster than IDFM's planner (README, "Transfer times").
# - SERVICE_DAYS (Rust engine): "span" also uses the previous day's trips
#   running past midnight and the next day's early trips at the query's times
#   (the last metros, the Noctilien night buses listed as 24:00-31:00); "r5"
#   only the query date's (r5_export.SERVICE_DAYS).
# - PATHWAYS (Rust engine): reach station stops through their entrances (GTFS
#   pathways.txt) instead of R5's walk to the platform point; same for egress.
# - WORKERS: origins routed in parallel (2 by default).
_VIEWS = {"ENGINE": lambda s: s.runtime.engine, "DEVICE": lambda s: s.runtime.device,
          "WORKERS": lambda s: s.runtime.workers, "TRANSFERS": lambda s: s.model.transfers,
          "SERVICE_DAYS": lambda s: s.model.service_days, "PATHWAYS": lambda s: s.model.pathways}


def __getattr__(name: str):
    if name in _VIEWS:
        return _VIEWS[name](settings.current())
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


@lru_cache(maxsize=1)
def grid_destinations() -> gpd.GeoDataFrame:
    """Cell centroids in WGS84, the format R5 expects (id + point geometry)."""
    grid = load_grid()
    pts = grid[["cell_id"]].copy()
    pts["geometry"] = grid.geometry.centroid
    return gpd.GeoDataFrame(pts, geometry="geometry", crs=CRS_GRID).to_crs(CRS_WGS84).rename(
        columns={"cell_id": "id"}
    )


def _grid_pointset():
    """The grid as an R5 point set, built once (r5_export.grid_pointset)."""
    from . import r5_export

    return r5_export.grid_pointset()


def _origins_gdf(origins) -> gpd.GeoDataFrame:
    """Accept (lat, lon), a list of them, a shapely Point or a GeoDataFrame."""
    if isinstance(origins, gpd.GeoDataFrame):
        g = origins.to_crs(CRS_WGS84)
        if "id" not in g:
            g = g.assign(id=range(len(g)))
        return g[["id", "geometry"]]
    if isinstance(origins, Point) or isinstance(origins, tuple) and len(origins) == 2 and all(isinstance(v, (int, float)) for v in origins):
        origins = [origins]
    geoms = [o if isinstance(o, Point) else Point(o[1], o[0]) for o in origins]  # (lat, lon) → Point(lon, lat)
    return gpd.GeoDataFrame({"id": range(len(geoms))}, geometry=geoms, crs=CRS_WGS84)


def _station_model(engine: str | None, transfers: str | None, pathways: bool | None) -> tuple[str, bool]:
    """Resolve the transfer and entrance options (defaults, and checks against the engine)."""
    s = settings.current()
    rust = (engine or s.runtime.engine) == "rust"
    transfers = transfers or (s.model.transfers if rust else "r5")
    pathways = (s.model.pathways and rust) if pathways is None else pathways
    if not rust and (transfers != "r5" or pathways):
        raise ValueError("IDFM transfer times and station entrances need engine='rust'")
    return transfers, bool(pathways)


def _departure(departure) -> dt.datetime:
    if departure is None:
        return dt.datetime.combine(representative_weekday(), dt.time(8, 0))
    if isinstance(departure, str):
        return dt.datetime.fromisoformat(departure)
    return departure


def travel_time_matrix(
    origins,
    departure: dt.datetime | str | None = None,
    *,
    modes: Sequence[str] = DEFAULT_MODES,
    departure_time_window: dt.timedelta = dt.timedelta(minutes=60),
    percentile: int = 50,
    max_time: dt.timedelta = dt.timedelta(minutes=120),
    max_time_walking: dt.timedelta | None = None,
    speed_walking: float = WALK_SPEED_KMH,
    max_public_transport_rides: int = 8,
    workers: int | None = None,
    engine: str | None = None,
    access_walk: dt.timedelta | None = None,
    egress_walk: dt.timedelta | None = None,
    transfer_walk: dt.timedelta | None = None,
    direct_walk: dt.timedelta | None = None,
    device: str | None = None,
    transfers: str | None = None,
    service_days: str | None = None,
    pathways: bool | None = None,
    origin_cells: Sequence[int] | None = None,
    destinations: np.ndarray | None = None,
    source: str = "auto",
) -> np.ndarray:
    """Travel time in minutes from each origin to every grid cell.

    Returns an array of shape (n_origins, n_cells), cells in ``load_grid()``
    order, NaN when unreachable within ``max_time``. Origins are routed in
    parallel threads (``workers``, default ``WORKERS``).

    ``engine`` (default ``ENGINE``): "rust" runs the transit search and the
    propagation to cells in Rust, fed with R5's data and R5's walk search;
    "r5" runs everything in R5. Both give byte-identical results.

    Walking caps: ``max_time_walking`` (default ``MAX_WALK`` = 30 min, capped
    at ``max_time``) for the walks to, from and between stops. Walking all the
    way is limited by ``max_time`` only (on_foot.py), but with ``source="r5"``
    or engine="r5": there every walk has R5's one cap. With the Rust engine
    each leg can have its own: ``access_walk`` (to the first stop),
    ``egress_walk`` (from the last stop), ``transfer_walk`` (between stops)
    and ``direct_walk`` (walking all the way). Whole minutes.

    ``device`` (default ``DEVICE``, "auto"): with the Rust engine, run the
    transit search and propagation on the GPU ("gpu"), the CPU ("cpu"), or the
    GPU when available ("auto"). Identical results; worker threads run the walk
    searches while the GPU processes the previous batch.

    ``transfers`` (default ``TRANSFERS``, "idfm"; always "r5" with engine="r5"):
    "idfm" makes each transfer take at least IDFM's declared minimum transfer
    time (GTFS transfers.txt), "r5" uses R5's street walk only.
    ``pathways`` (default ``PATHWAYS``, True; always False with engine="r5"):
    reach station stops through their entrances (GTFS pathways.txt).
    ``service_days`` (default ``SERVICE_DAYS``, "span"; always "r5" with
    engine="r5"): "span" also uses the trips of the days before and after that
    run at the query's times (after midnight, IDFM lists the last metros and
    many night buses under the previous day).

    ``destinations`` (the matrices): only those grid cells (``load_grid`` indices), returned in that
    order, shape (n_origins, len(destinations)): the same minutes as the full rows there.
    ``origin_cells`` (the matrices): each origin is that grid cell (``load_grid`` order), leaving
    by its stop medians when the cell model is "stops" (settings.Model.cells).

    ``source``: "auto" answers the request the network's bundle was written for
    (the defaults: transit and walking, its window, percentile, trip and walking
    limits, walking speed and model, a departure on one of its two days, cells by
    stop medians) from the bundle, without a JVM (``_bundle_answering``; the same
    minutes: ``Bundle.travel_times`` and ``matrix_rows`` are checked against R5's
    network), and any other from R5's network; "r5" always from R5's network, the
    harness of the identity checks: the same request as r5py's TravelTimeMatrix,
    reusing one destination point set (see _grid_pointset), ~1 s an origin
    instead of ~8 s.
    """
    kwargs = dict(
        departure=_departure(departure),
        departure_time_window=departure_time_window,
        percentiles=[percentile],
        max_time=max_time,
        speed_walking=speed_walking,
        max_public_transport_rides=max_public_transport_rides,
    )
    if max_time_walking is None:
        max_time_walking = min(MAX_WALK, max_time)  # r5py would raise max_time to match
    kwargs["max_time_walking"] = max_time_walking
    points = list(_origins_gdf(origins).geometry)

    cur = settings.current()
    engine = engine or cur.runtime.engine
    transfers, pathways = _station_model(engine, transfers, pathways)
    service_days = service_days or (cur.model.service_days if engine == "rust" else "r5")
    if engine != "rust" and service_days != "r5":
        raise ValueError("service_days='span' needs engine='rust'")
    if direct_walk is None and engine == "rust" and source == "auto":
        direct_walk = max_time
    legs = dict(access=access_walk, egress=egress_walk, transfer=transfer_walk, direct=direct_walk)
    if source not in ("auto", "r5"):
        raise ValueError(f"source must be 'auto' or 'r5', not {source!r}")
    if source == "auto" and engine == "rust" and tuple(modes) == DEFAULT_MODES:
        b = _bundle_answering(kwargs["departure"], departure_time_window, percentile, max_time, max_time_walking,
                              speed_walking, max_public_transport_rides, transfers, pathways, service_days, legs)
        if b is not None:
            return _from_bundle(b, points, kwargs["departure"], workers or cur.runtime.workers, origin_cells,
                                destinations, whole_walk=direct_walk == max_time)
    from . import engine as eng
    from . import r5_export

    pointset = _grid_pointset()
    limits = None
    if any(v is not None for v in legs.values()):
        if engine != "rust":
            raise ValueError("separate walking limits need engine='rust'")
        default = max_time_walking
        minutes = {k: int((v if v is not None else default).total_seconds() // 60) for k, v in legs.items()}
        if max(minutes.values()) > int(max_time.total_seconds() // 60):
            raise ValueError("walking limits can't exceed max_time")
    if engine == "rust" and any(v is not None for v in legs.values()):
        limits = eng.WalkLimits(**minutes)

    # One Java request per origin (requests are mutable, threads can't share
    # one), cloned from a template: building each through r5py costs ~2 ms of
    # Python per origin (it checks the date against every GTFS service), and
    # much more under thread contention.
    n_dest = load_grid().shape[0] if destinations is None else len(destinations)
    if destinations is not None and engine != "rust":
        raise ValueError("destinations need engine='rust'")
    if not points:
        return np.empty((0, n_dest), np.float32)
    template = r5_export.regional_task(points[0], modes, **kwargs)
    template.destinationPointSets = [pointset]

    def new_task(point):
        task = template.clone()
        task.fromLat, task.fromLon = float(point.y), float(point.x)
        return task

    cell_of = dict(zip(map(id, points), origin_cells)) if origin_cells is not None else {}
    if origin_cells is not None and len(origin_cells) != len(points):
        raise ValueError("origin_cells and origins differ in length")

    def route(point) -> np.ndarray:
        request = new_task(point)
        if engine == "rust":
            minutes = eng.travel_times_minutes(request, pointset, limits=limits, transfers=transfers,
                                               pathways=pathways, service_days=service_days,
                                               origin_cell=cell_of.get(id(point)),
                                               destinations=destinations)[0].astype(float)
        elif engine == "r5":
            from .r5_reference import travel_times_minutes_r5

            minutes = travel_times_minutes_r5(request, pointset)[0].astype(float)
        else:
            raise ValueError(f"unknown engine {engine!r}")
        minutes[minutes >= np.iinfo(np.int32).max] = np.nan  # R5's "unreachable"
        return minutes

    workers = min(workers or cur.runtime.workers, len(points))
    if engine == "rust" and eng.use_gpu(device or cur.runtime.device, pointset):

        def prepare(point):
            task = new_task(point)
            return task, eng.prepare(task, pointset, limits=limits, transit_on_gpu=True, transfers=transfers,
                                     pathways=pathways, service_days=service_days, origin_cell=cell_of.get(id(point)),
                                     destinations=destinations)

        return eng.gpu_pipeline(points, prepare, pointset, max(1, workers), n_dest)
    if workers <= 1:
        return np.stack([route(p) for p in points]).astype(np.float32)
    with ThreadPoolExecutor(workers) as pool:
        return np.stack(list(pool.map(route, points))).astype(np.float32)


@lru_cache(maxsize=1)
def _bundle(scenario: str):
    """The scenario's bundle, written first if missing (``bundle.ensure_in_subprocess``)."""
    from . import bundle

    return bundle.Bundle(bundle.ensure_in_subprocess(scenario))


def _bundle_answering(departure: dt.datetime, window: dt.timedelta, percentile: int, max_time: dt.timedelta,
                      max_walk: dt.timedelta, speed_kmh: float, max_rides: int, transfers: str, pathways: bool,
                      service_days: str, legs: dict):
    """The network's bundle if it answers this request (transit and walking, the Rust engine) as R5's request
    pipeline would: the request it was written for, its model, the departure on one of its days, the cells by stop
    medians, one walking limit but for walking all the way (it, or the trip's). None otherwise."""
    from . import config

    if settings.current().model.cells != "stops" or any(v is not None for k, v in legs.items() if k != "direct") \
            or legs["direct"] not in (max_time, max_walk):
        return None
    b = _bundle(config.SCENARIO)
    s = b.s

    def minutes(td: dt.timedelta) -> float:
        return td.total_seconds() / 60

    same = (minutes(window) == s["window_min"] and s["percentiles"] == [float(percentile)]
            and minutes(max_time) == s["max_trip_min"] and minutes(max_walk) == s["max_walk_min"]
            and abs(speed_kmh / 3.6 - s["walk_speed"]) < 1e-6 and max_rides == s["max_rides"]
            and (transfers, bool(pathways), service_days) == (s["transfers"], s["pathways"], s["service_days"])
            and f"n_stops_{departure:%Y%m%d}" in s)
    return b if same else None


def _from_bundle(b, points, departure: dt.datetime, workers: int, origin_cells, destinations, whole_walk: bool) -> np.ndarray:
    """``travel_time_matrix`` from the bundle: each point as the live map's click (``Bundle.travel_times``), or each
    origin cell as the matrices' rows (``Bundle.matrix_rows``). ``whole_walk``: then the walk all the way (on_foot.py)."""
    from . import on_foot
    from .allpairs import UNREACHED, as_bytes

    def last(m: np.ndarray) -> np.ndarray:
        if not whole_walk:
            return m.astype(np.float32)
        cells = np.arange(b.s["n_points"]) if destinations is None else destinations
        m = on_foot.from_points(b, as_bytes(m, b.s["max_trip_min"]), *np.array([(p.y, p.x) for p in points]).T, cells)
        return np.where(m == UNREACHED, np.nan, m).astype(np.float32)

    n = b.s["n_points"] if destinations is None else len(destinations)
    if origin_cells is not None and len(origin_cells) != len(points):
        raise ValueError("origin_cells and origins differ in length")
    if not points:
        return np.empty((0, n), np.float32)
    if origin_cells is not None:
        return last(b.matrix_rows(np.asarray(origin_cells, np.int64), destinations, departure, workers))

    def one(p) -> np.ndarray:
        m = b.travel_times(float(p.y), float(p.x), departure)
        return m if destinations is None else m[destinations]

    with ThreadPoolExecutor(max(1, min(workers, len(points)))) as pool:
        return last(np.stack(list(pool.map(one, points))))


def _zorder(grid: gpd.GeoDataFrame) -> np.ndarray:
    """Permutation visiting the 200 m cells along a Z-order (Morton) curve."""
    from .census import grid_index

    if len(grid) != len(load_grid()):
        raise ValueError("_zorder takes load_grid()")
    gi = grid_index()
    i, j = gi.iy.astype(np.uint64), gi.ix.astype(np.uint64)

    def spread(v):
        v = v & np.uint64(0xFFFF)
        for shift, mask in ((8, 0x00FF00FF), (4, 0x0F0F0F0F), (2, 0x33333333), (1, 0x55555555)):
            v = (v | (v << np.uint64(shift))) & np.uint64(mask)
        return v

    return np.argsort(spread(j) | (spread(i) << np.uint64(1)), kind="stable").astype(np.uint32)


def travel_times(origins, departure: dt.datetime | str | None = None, **kwargs) -> gpd.GeoDataFrame:
    """Minimum (over origins) travel time in minutes to every grid cell.

    ``departure`` defaults to 08:00 on the network's day (network.representative_weekday).
    With a ``departure_time_window``, R5 runs one search per minute in the
    window and returns the requested percentile, so the result does not hinge
    on catching one specific train. Other keyword arguments: see
    ``travel_time_matrix``.

    Returns the grid (polygons in EPSG:3035, pop, jobs) plus ``travel_time``
    (NaN when unreachable within ``max_time``).
    """
    departure = _departure(departure)
    times = travel_time_matrix(origins, departure, **kwargs)
    with np.errstate(all="ignore"):
        best = np.fmin.reduce(times, axis=0)
    out = load_grid().assign(travel_time=best)  # point set is in grid order
    window = kwargs.get("departure_time_window", dt.timedelta(minutes=60))
    out.attrs.update(
        departure=departure.isoformat(),
        modes=list(kwargs.get("modes", DEFAULT_MODES)),
        window_min=window.total_seconds() / 60,
        percentile=kwargs.get("percentile", 50),
    )
    out.attrs["transfers"], out.attrs["pathways"] = _station_model(
        kwargs.get("engine"), kwargs.get("transfers"), kwargs.get("pathways"))
    return out


# Polygons and reach curves (polygons module), kept here for the README's API.
from .polygons import _band_raster, isochrone_polygons, reach_curve  # noqa: E402, F401
