"""The network build without a JVM (ticket #45): a scenario's GTFS feed and the OSM extract to what a bundle holds,
in Rust (``idf_raptor``'s build module), numbered as R5 numbers it so that the bundle equals the one written from
R5's network, array for array (scripts/bundle_diff.py):
- the street layer (``idf_raptor.osm_streets``: ``StreetLayer.loadFromOsm``, without park-and-ride: R5, the
  reference, reads the extract without its ``park_ride`` tags, ``r5_network.r5_osm``),
- the timetable (``idf_raptor.Timetable``: gtfs-lib and ``TransitLayer.loadFromGtfs``),
- the stops linked into the streets (``idf_raptor.link_stops``: ``StreetLayer.associateStops``), then the flag
  changes R5's networks get when loaded here (``step_free.stair_pocket_flags``, ``restricted_flags``),
- the walking transfers (``idf_raptor.find_transfers``: ``TransferFinder.findTransfers``), and a day's transit
  arrays with them (``transit``: as ``r5_export.export_arrays``, then the step-free and IDFM transfer rules).
"""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)


@lru_cache(maxsize=2)
def timetable(feed: Path):
    """The feed loaded as R5 loads it (a few seconds)."""
    import idf_raptor

    return idf_raptor.Timetable(str(feed))


@lru_cache(maxsize=1)
def base_streets(osm: Path | None = None) -> dict[str, np.ndarray]:
    """The street layer of the OSM extract before any stop is linked (``idf_raptor.osm_streets``, ~2 s): R5's
    ``loadFromOsm`` without park-and-ride, the arrays ``r5_network.export_base_streets`` exports of R5's."""
    import idf_raptor

    from .network import osm_path

    osm = osm or osm_path()
    d = idf_raptor.osm_streets(str(osm))
    c = d.pop("counts")
    log.info("streets of %s: %d vertices, %d edge pairs (%d routable ways of %d; islands: %s vertices for cars, "
             "walking, cycling)", osm.name, len(d["fixed_lats"]), len(d["from"]), c["routable_ways"], c["ways"],
             "/".join(map(str, c["pruned_vertices"])))
    return d


CHATELET = (48.862041, 2.346202)


def find_islands(origin: tuple[float, float] = CHATELET, osm: Path | None = None) -> set[int]:
    """OSM ids of ways whose walkable edges are all cut off from the main walking network, as
    ``r5_network.find_islands`` finds them on R5's network (tests/test_islands.py): one unlimited walk from
    ``origin`` (Châtelet), from both ends of the street it links to (findSplit, walking, with the stair pockets
    unlinkable as R5's networks have them once loaded), along every edge walkers may take. Stops don't matter: R5
    never takes two link edges in a row, so a stop joins no two streets. ``osm``: default the extract in use."""
    import idf_raptor
    from scipy.sparse import csr_matrix
    from scipy.sparse.csgraph import breadth_first_order

    from . import step_free

    st = base_streets(osm)
    frm, to = st["from"].astype(np.int64), st["to"].astype(np.int64)
    flags = step_free.stair_pocket_flags(st["from"], st["to"], st["flags"])
    snapper = idf_raptor.Snapper(st["fixed_lats"], st["fixed_lons"], st["from"], st["to"], st["lengths_mm"], flags,
                                 st["geom_offsets"], st["geom"])
    split = snapper.find_split(*origin)
    if split is None:
        raise RuntimeError("the origin isn't linked to the street network")
    walks = (flags & step_free.ALLOWS_PEDESTRIAN) != 0  # per directed edge: forward, backward
    a, b = np.concatenate([frm, to]), np.concatenate([to, frm])
    w = np.concatenate([walks[0::2], walks[1::2]])
    n = len(st["fixed_lats"])
    graph = csr_matrix((np.ones(int(w.sum()), np.int8), (a[w], b[w])), shape=(n, n))
    reached = np.zeros(n, bool)
    for v in (split["vertex0"], split["vertex1"]):
        reached[breadth_first_order(graph, int(v), directed=True, return_predecessors=False)] = True
    walk = walks[0::2] | walks[1::2]
    connected = reached[frm] | reached[to]
    osm = st["osmids"]
    return set(np.unique(osm[walk & ~connected]).tolist()) - set(np.unique(osm[walk & connected]).tolist())


def stop_map(stop_vertex: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(street vertex, stop) by stop, as the bundle stores R5's ``stopForStreetVertex``: built by putting every stop
    under its vertex, so the unlinked ones (-1) share one key and the last of them stays (R5 v7.5,
    ``TransitLayer.rebuildTransientIndexes``)."""
    keep = np.ones(len(stop_vertex), bool)
    unlinked = np.flatnonzero(stop_vertex < 0)
    keep[unlinked[:-1]] = False
    stops = np.flatnonzero(keep)
    return stop_vertex[stops].astype(np.int64), stops.astype(np.int32)


def streets(scenario: str) -> dict[str, np.ndarray]:
    """The bundle's streets/ for a scenario: the base layer with its stops linked, its flags as R5's network has them
    once loaded (stair pockets not linkable; on a step-free network, walking off the islands), the step-free walks'
    flags, and the stop at each street vertex."""
    from . import step_free

    linked = _linked(scenario)
    frm, to = linked["from"].astype(np.int64), linked["to"].astype(np.int64)
    flags = step_free.stair_pocket_flags(frm, to, linked["flags"])
    walk = flags
    if step_free.is_step_free(scenario):
        flags, lifts, info = step_free.restricted_flags(frm, to, linked["lengths_mm"].astype(np.int64), flags,
                                                        linked["stop_vertex"].astype(np.int64))
        log.info("step-free street layer of %s: %s", scenario, info)
        walk = step_free.walk_flags(flags, lifts)
    stop_vertex, stop = stop_map(linked["stop_vertex"])
    return {"from": linked["from"], "to": linked["to"], "lengths_mm": linked["lengths_mm"], "flags": flags,
            "walk_flags": walk, "fixed_lats": linked["fixed_lats"], "fixed_lons": linked["fixed_lons"],
            "geom_offsets": linked["geom_offsets"], "geom": linked["geom"], "stop_vertex": stop_vertex, "stop": stop}


BUNDLE_STREETS = ("from", "to", "lengths_mm", "flags", "walk_flags", "fixed_lats", "fixed_lons", "geom_offsets",
                  "geom", "stop_vertex", "stop")


@lru_cache(maxsize=2)
def _linked(scenario: str) -> dict[str, np.ndarray]:
    """The streets with the stops linked, R5's flags as they are while the network is built (before the stair
    pockets and the step-free islands), and each stop's vertex: what the transfers walk on."""
    import idf_raptor

    from .network import feed_file

    lat, lon = timetable(Path(feed_file(scenario))).stop_coordinates()
    b = base_streets()
    return idf_raptor.link_stops(b["fixed_lats"], b["fixed_lons"], b["from"], b["to"], b["lengths_mm"], b["flags"],
                                 b["geom_offsets"], b["geom"], lat, lon)


def transfers(scenario: str) -> tuple[np.ndarray, np.ndarray]:
    """R5's walking transfers of a scenario's network (``TransferFinder.findTransfers``, on the streets as built):
    per stop (offsets, two entries per transfer) its (target stop, mm) pairs, sorted by target."""
    import idf_raptor

    from .network import feed_file

    tt = timetable(Path(feed_file(scenario)))
    pats = tt.patterns()
    s = _linked(scenario)
    return idf_raptor.find_transfers(s["from"], s["to"], s["lengths_mm"], s["flags"], len(s["fixed_lats"]),
                                     s["stop_vertex"], pats["stop_pattern_offsets"], pats["stop_patterns"])


def transit(scenario: str, date: int) -> dict:
    """The bundle's transit-<date>/ arrays (and ``n_stops``) of a scenario, ``date`` as yyyymmdd: the patterns and the
    day's trips (service days as the model says), R5's transfers (a step-free network: its base network's, between
    the stops it kept), then IDFM's transfer times if the model uses them."""
    from . import engine, step_free
    from .network import feed_file
    from .settings import current

    model = current().model
    tt = timetable(Path(feed_file(scenario)))
    pats = tt.patterns()
    arrays = {k: pats[k] for k in ("pattern_offsets", "pattern_stops", "pickup", "dropoff", "stop_pattern_offsets",
                                   "stop_patterns")}
    arrays.update(tt.day(int(date), model.service_days == "span"))
    n = len(tt.stop_ids)
    arrays["n_stops"] = n
    if step_free.is_step_free(scenario):
        base = step_free.base(scenario)
        off, packed = transfers(base)
        ids = np.array(timetable(Path(feed_file(base))).stop_ids)
        p = packed.reshape(-1, 2)
        frm = np.repeat(np.arange(len(off) - 1), np.diff(off) // 2)
        arrays = step_free.with_transfers_by_id(arrays | {"street_transfer_offsets": np.zeros(n + 1, np.int64)},
                                                ids[frm], ids[p[:, 0]], p[:, 1].astype(np.int32),
                                                {sid: i for i, sid in enumerate(tt.stop_ids)})
    else:
        off, packed = transfers(scenario)
        arrays["street_transfer_offsets"], arrays["street_transfers"] = off, packed
    arrays["gtfs_transfer_offsets"] = np.zeros(n + 1, np.int64)  # R5 loads no GTFS transfers (OSM_ONLY)
    arrays["gtfs_transfers"] = np.empty(0, np.int32)
    if model.transfers == "idfm":
        arrays = engine.with_idfm_transfers(arrays)
    return arrays


# --------------------------------------------------------------------------- #
# The bundle
# --------------------------------------------------------------------------- #
def request_settings() -> dict:
    """What R5's request says, as ``bundle.build`` reads it off r5py's task (no JVM): the walking speed as a Java
    float (r5py sets ``walkSpeed = km/h / 3.6``), the limits, the window, the percentile."""
    from . import isochrones
    from .config import WALK_SPEED_KMH

    speed = float(np.float32(WALK_SPEED_KMH / 3.6))
    return dict(walk_speed=speed, walk_speed_mode=speed, max_walk_min=int(isochrones.MAX_WALK.total_seconds() // 60),
                max_trip_min=120, max_rides=8, window_min=60, percentiles=[50.0])


def linkage(snapper, lat: np.ndarray, lon: np.ndarray) -> tuple:
    """Points linked to the streets as R5's ``LinkedPointSet`` does (``findSplit``, WALK, 1600 m), as the bundle stores
    them (``r5_export.linkage_arrays``): edge (-1: not linked), the vertices at its two ends, distances along it from
    each end and to it (0 when not linked, R5's array default)."""
    from .bundle import LINK_RADIUS_M

    sp = snapper.find_splits(np.ascontiguousarray(lat, np.float64), np.ascontiguousarray(lon, np.float64),
                             LINK_RADIUS_M)
    edges = sp[:, 0].astype(np.int32)
    unlinked = edges < 0
    d0, d1, dte = (np.where(unlinked, 0, sp[:, k]).astype(np.int32) for k in (4, 5, 6))
    return edges, d0, d1, dte


def _ends(edges: np.ndarray, frm: np.ndarray, to: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """``r5_export.linkage_arrays``' vertices of each linked edge (an unlinked point gets pair 0's, backwards, as
    there)."""
    pair, backward = np.maximum(edges, 0) >> 1, (edges & 1).astype(bool)
    return (np.where(backward, to[pair], frm[pair]).astype(np.int32),
            np.where(backward, frm[pair], to[pair]).astype(np.int32))


def build(scenario: str | None = None, out: Path | None = None, force: bool = False, lap=None) -> Path:
    """Write a scenario's bundle without a JVM (default: the one in use), as ``bundle.build`` writes it from R5's
    network: streets, the grid's and the entrances' linkage, pathways and exits, two days' timetables, lines,
    settings. ``out``: write it there (other bundles left alone). Then ``bundle.add_cells`` adds the cell tables, as
    after ``bundle.build``. ``lap``: called with each step's name when it ends."""
    import datetime as dt
    import json
    import shutil

    import idf_raptor

    from . import bundle, config, stations, step_free
    from .isochrones import grid_destinations
    from .network import feed_file, gtfs_path, osm_path, representative_weekday
    from .settings import current

    scenario = scenario or config.SCENARIO
    if scenario != config.SCENARIO:
        raise ValueError(f"activate {scenario} first (settings.activate): the feed tables read the scenario in use")
    osm_path(), gtfs_path()  # built first if missing (a fresh clone): the folder is named after their digest
    elsewhere = out is not None
    out = Path(out) if elsewhere else bundle.path_for(scenario)
    if (out / "settings.json").exists() and not force:
        return out
    lap = lap or (lambda name: None)
    tmp = out.with_name(out.name + ".part")
    shutil.rmtree(tmp, ignore_errors=True)
    day = representative_weekday()
    settings = dict(version=bundle.VERSION, scenario=scenario, day=day.isoformat(), **request_settings(),
                    **bundle._model_fields(current().model))
    if step_free.is_step_free(scenario):
        settings["walks"] = step_free.WALKS
    tt = timetable(Path(feed_file(scenario)))
    lap("timetable")

    st = streets(scenario)
    lap("streets")
    bundle._save(tmp / "streets", **{k: st[k] for k in BUNDLE_STREETS})
    settings["n_vertices"] = len(st["fixed_lats"])

    snapper = idf_raptor.Snapper(st["fixed_lats"], st["fixed_lons"], st["from"], st["to"], st["lengths_mm"],
                                 st["flags"], st["geom_offsets"], st["geom"])
    pts = grid_destinations()
    edges, d0, d1, dte = linkage(snapper, pts.geometry.y.to_numpy(), pts.geometry.x.to_numpy())
    v0, v1 = _ends(edges, st["from"], st["to"])
    bundle._save(tmp / "grid", **{f"link{i}": x for i, x in enumerate((edges, v0, v1, d0, d1, dte))})
    settings["n_points"] = len(edges)
    settings["cells"] = []
    del snapper, pts
    lap("grid linked")
    if settings["pathways"]:
        # entrances: linked with the flags as built (stair pockets and step-free islands linkable, as
        # step_free.islands_walkable restores them for R5)
        raw = _linked(scenario)
        snapper = idf_raptor.Snapper(raw["fixed_lats"], raw["fixed_lons"], raw["from"], raw["to"], raw["lengths_mm"],
                                     raw["flags"], raw["geom_offsets"], raw["geom"])
        ent = stations.entrances()
        edges, d0, d1, dte = linkage(snapper, ent.lat.to_numpy(np.float64), ent.lon.to_numpy(np.float64))
        v0, v1 = _ends(edges, st["from"], st["to"])
        bundle._save(tmp / "entrances", **{f"link{i}": x for i, x in enumerate((edges, v0, v1, d0, d1, dte))})
        e, s, mm, station_stops = stations._inbound_arrays()
        bundle._save(tmp / "pathways", entrance=e, stop=s, mm=mm, station_stops=station_stops)
        bundle._save_exits(tmp)
        del snapper
        lap("entrances and pathways")
    del st

    for d in (day, day + dt.timedelta(days=1)):
        arrays = transit(scenario, int(f"{d:%Y%m%d}"))
        settings[f"n_stops_{d:%Y%m%d}"] = int(arrays.pop("n_stops"))
        bundle.save_timetable(tmp / f"transit-{d:%Y%m%d}", **arrays)
        lap(f"timetable {d:%m-%d}")

    write_lines(tt, tmp)
    lap("lines")
    (tmp / "settings.json").write_text(json.dumps(settings, indent=1))
    shutil.rmtree(out, ignore_errors=True)
    tmp.rename(out)
    for old in [] if elsewhere else bundle._siblings(scenario):  # other versions of this scenario's network
        if old != out:
            shutil.rmtree(old, ignore_errors=True)
    log.info("bundle written: %s", out)
    return out


def write_lines(tt, folder: Path) -> None:
    """lines/ as ``bundle.add_lines_r5`` writes it from R5's transit layer: each pattern's route, the routes' names
    (short, else long, else id), GTFS types, colours and agencies, the stops' names (Java nulls become "", or "None"
    for a stop name, as there)."""
    from .bundle import _save

    r = tt.routes()
    pats = tt.patterns()
    name = np.array([s or long or i for s, long, i in zip(r["short_name"], r["long_name"], r["route_id"])],
                    dtype=object)
    _save(folder / "lines", pattern_route=pats["pattern_route"], route_type=r["route_type"])
    for k, v in (("route_name", name), ("route_color", np.array([c or "" for c in r["color"]], dtype=object)),
                 ("route_agency", np.array([a or "" for a in r["agency_name"]], dtype=object)),
                 ("stop_name", np.array([str(n) for n in tt.stop_names], dtype=object))):
        np.save(folder / "lines" / f"{k}.npy", v, allow_pickle=True)
