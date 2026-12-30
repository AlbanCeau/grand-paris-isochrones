"""Per-network query bundles: everything a live isochrone needs, without Java.

A live isochrone used to need the network loaded in R5 (~4 GB, 20-30 s per
network) only to snap the clicked point to a street (``findSplit``) and to
build the request. The walk search, the transit search and the propagation
already run in Rust. A bundle holds the rest, once per network:

- the street graph (walk search) and its geometry (``idf_raptor.Snapper``, R5's
  findSplit ported to Rust), the stop at each street vertex;
- the grid's linkage and egress table (station exits included), the station
  entrances' linkage and the entrance pathways;
- the timetable arrays of the representative day and of the night after it
  (IDFM transfer times and service days as configured);
- the request settings R5 would use (walking speed, limits, window).

    idf-transit bundle --scenario gpe2031      # or: python -m idf_transit.bundle gpe2031

Writing one takes ~10 s and no Java (``netbuild``: the build in Rust, numbered as
R5 numbers it, so the bundle equals the one ``build_r5`` writes from R5's network,
array for array); loading one takes ~1 s. ``Bundle.travel_times`` gives the same minutes as
``isochrones.travel_time_matrix`` with its defaults (scripts/verify_bundle.py).
Files: data/cache/bundles/<scenario>-<network digest>-v<VERSION>/, plain .npy, but a day's stop times, which are
packed (``timecode``: arrival_codes.npy.z and dwell.npy.z for arrivals.npy and departures.npy, exactly).
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import shutil
import threading
import time
from pathlib import Path

import numpy as np

from . import timecode
from .config import CACHE, UNREACHED

log = logging.getLogger(__name__)

BUNDLES = CACHE / "bundles"
VERSION = 2  # 2: the cells' way in apart from their way out (grid/in_*). bump when the contents or the query below change
MODES = ("metro", "rer", "transilien", "tram", "bus")  # the map's modes, which a query can take out
LINK_RADIUS_M = 1600.0  # StreetLayer.LINK_RADIUS_METERS, what StreetRouter.setOrigin uses
TIMED = 0.0  # the percentile asking for a timed departure (propagation.rs TIMED), outside R5's (0, 100]


def route_mode(route_type: int, agency: str, name: str) -> str:
    """The map's mode of a route (MODES, or "other"): the VALs count as metro, RER and Transilien
    by agency, trams with cable trams, aerial lifts and funiculars. (layers._classify, for the
    lines drawn, is another rule: no TER, no bus.)"""
    from .layers import VAL_NAMES

    if route_type == 1 or name in VAL_NAMES:
        return "metro"
    if route_type == 2:
        return "rer" if agency == "RER" else "transilien"
    return "tram" if route_type in (0, 5, 6, 7) else "bus" if route_type == 3 else "other"


def pattern_modes(lines: dict) -> np.ndarray:
    """The map's mode of each pattern (route_mode), from a bundle's lines/ arrays."""
    per_route = np.array([route_mode(int(t), str(a), str(n)) for t, a, n in
                          zip(lines["route_type"], lines["route_agency"], lines["route_name"])])
    return per_route[lines["pattern_route"]]


def departure(day: dt.date, hhmm: str) -> dt.datetime:
    """The departure a time of day stands for on a bundle's representative ``day``: before
    05:00, the night after it (its services plus the day's trips running past midnight,
    see r5_export.SERVICE_DAYS). The rule is the query layer's (answer.rs ``departure``), the browser's too."""
    import idf_raptor

    t = dt.time.fromisoformat(hhmm)
    d = idf_raptor.departure_date(int(f"{day:%Y%m%d}"), t.hour * 3600 + t.minute * 60 + t.second)
    return dt.datetime.combine(dt.date(d // 10000, d // 100 % 100, d % 100), t)


def path_for(scenario: str) -> Path:
    """The bundle folder of a scenario's network (named after the network's digest)."""
    from .network import network_file

    return BUNDLES / f"{scenario}-{network_file(scenario).stem[:16]}-v{VERSION}"


def exists(scenario: str) -> bool:
    """Whether the scenario's bundle is written. False before its inputs exist (a fresh clone: no cleaned
    OSM extract or corrected feed yet, so no network digest to name the folder after)."""
    try:
        return (path_for(scenario) / "settings.json").exists()
    except FileNotFoundError:
        return False


def _siblings(scenario: str) -> list[Path]:
    """This scenario's bundle folders (any network digest or version): not those
    of a scenario whose name merely starts the same (gpe2031 vs gpe2031-tram)."""
    pat = re.compile(rf"^{re.escape(scenario)}-[0-9a-f]{{16}}-v\d+$")
    return [p for p in BUNDLES.glob(f"{scenario}-*") if pat.match(p.name)]


def _model_fields(model) -> dict:
    """The travel model a bundle answers with (settings.Model fields it fixes)."""
    return dict(transfers=model.transfers, service_days=model.service_days, pathways=bool(model.pathways))


# --------------------------------------------------------------------------- #
# Writing: ``build`` (netbuild, no Java), ``build_r5`` (from R5's network, the reference: one process per network)
# --------------------------------------------------------------------------- #
def _save(folder: Path, **arrays) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for k, v in arrays.items():
        np.save(folder / f"{k}.npy", np.ascontiguousarray(v))


def save_timetable(folder: Path, **arrays) -> None:
    """A day's timetable arrays into transit-<date>/, the stop times packed (``timecode.save``)."""
    timecode.save(folder, **arrays)


def digests(folder: Path) -> dict[str, str]:
    """The sha256 of a bundle's files by path relative to the folder, a packed day counted as the arrivals.npy and
    departures.npy it stands for: the same names and digests as a bundle with plain stop times (R5's reference
    bundles, tests/data/engine45/bundles.json)."""
    import hashlib

    folder, out = Path(folder), {}
    for p in sorted(folder.rglob("*")):
        if p.is_file() and not (p.name.endswith(".npy.z") and p.name[:-6] in timecode.PACKED):
            out[str(p.relative_to(folder))] = hashlib.sha256(p.read_bytes()).hexdigest()
    for t in sorted(folder.glob("transit-*")):
        for name, raw in timecode.plain_bytes(t).items():
            out[str((t / name).relative_to(folder))] = hashlib.sha256(raw).hexdigest()
    return dict(sorted(out.items()))


def build(force: bool = False, out: Path | None = None, lap=None) -> Path:
    """Write the bundle of the network in use (``config.SCENARIO``), without a JVM (``netbuild.build``). ``out``:
    write it there instead; then other bundles are left alone. ``lap``: called with each step's name when it ends."""
    from . import config, netbuild

    return netbuild.build(config.SCENARIO, out=out, force=force, lap=lap)


def build_r5(force: bool = False, out: Path | None = None, lap=None) -> Path:
    """``build`` from R5's network, in this process's JVM: the reference the JVM-free build is checked against
    (ticket #45; scripts/measure_build.py, scripts/bundle_diff.py). ``out``: write it there instead (a check against
    the stored one); then other bundles are left alone. ``lap``: called with each step's name when it ends."""
    from . import config
    from .network import gtfs_path, osm_path

    scenario = config.SCENARIO
    osm_path(), gtfs_path()  # built first if missing (a fresh clone): the folder is named after their digest
    elsewhere = out is not None
    out = Path(out) if elsewhere else path_for(scenario)
    if (out / "settings.json").exists() and not force:
        return out
    from . import engine, isochrones, r5_export, stations, step_free
    from .network import load_network, representative_weekday
    from .settings import current

    tmp = out.with_name(out.name + ".part")
    shutil.rmtree(tmp, ignore_errors=True)
    lap = lap or (lambda name: None)
    net = load_network()._transport_network
    lap("network loaded")
    if not step_free.is_step_free(scenario):  # its step-free networks' transfers, while it is loaded (Q2)
        step_free.export_base_transfers()
        lap("base transfers for step-free")
    day = representative_weekday()
    max_walk = isochrones.MAX_WALK
    task = r5_export.request(None, dt.datetime.combine(day, dt.time(8, 0)), max_time_walking=max_walk)
    # what the query below computes itself
    window_min = int(task.getTimeWindowLengthMinutes())
    if int(task.fromTime) != 8 * 3600 or int(task.toTime) != 8 * 3600 + window_min * 60:
        raise RuntimeError(f"unexpected request times {task.fromTime}..{task.toTime}")
    settings = dict(
        version=VERSION, scenario=scenario, day=day.isoformat(),
        walk_speed=float(task.walkSpeed), walk_speed_mode=r5_export.walk_speed_on_street(task),
        max_walk_min=int(task.maxWalkTime), max_trip_min=int(task.maxTripDurationMinutes),
        max_rides=int(task.maxRides), window_min=window_min, percentiles=[float(p) for p in task.percentiles],
        **_model_fields(current().model),
    )
    if step_free.is_step_free(scenario):
        settings["walks"] = step_free.WALKS
    if not task.hasTransit():
        raise RuntimeError("the request has no transit")

    # streets: walk graph, snapping geometry, stop at each vertex
    log.info("bundle %s: streets", scenario)
    streets = r5_export.street_arrays(net)
    _save(tmp / "streets", **streets)
    settings["n_vertices"] = int(net.streetLayer.vertexStore.getVertexCount())
    del streets
    lap("streets exported")

    # grid and entrances: their linkage (the grid's tables come after: add_cells, add_grid_r5)
    log.info("bundle %s: linkage", scenario)
    # the grid's linkage only (B2 of the 2026-12-11 build review): its tables come after, from
    # add_cells (stop medians, no Java) and, on demand, add_grid_r5 (R5's, from the centres)
    link = r5_export.linkage_arrays(r5_export.grid_pointset())["link"]
    _save(tmp / "grid", **{f"link{i}": x for i, x in enumerate(link)})
    settings["n_points"] = len(link[0])
    settings["cells"] = []
    del link
    lap("grid linked")
    if settings["pathways"]:
        e = r5_export.linkage_arrays(r5_export.entrance_pointset())  # the linkage only (Q3)
        _save(tmp / "entrances", **{f"link{i}": x for i, x in enumerate(e["link"])})
        ent, st, mm, station_stops = stations._inbound_arrays()
        _save(tmp / "pathways", entrance=ent, stop=st, mm=mm, station_stops=station_stops)
        _save_exits(tmp)
        lap("entrances and pathways")

    # timetables: the day and the night after it (the live map's dates)
    for d in (day, day + dt.timedelta(days=1)):
        log.info("bundle %s: timetable of %s", scenario, d)
        t = r5_export.request(None, dt.datetime.combine(d, dt.time(8, 0)), max_time_walking=max_walk)
        arrays = r5_export.export_arrays(t, settings["service_days"])
        if step_free.is_step_free(scenario):
            arrays = step_free.with_base_transfers(arrays, scenario)
        if settings["transfers"] == "idfm":
            arrays = engine.with_idfm_transfers(arrays)
        settings[f"n_stops_{d:%Y%m%d}"] = int(arrays.pop("n_stops"))
        save_timetable(tmp / f"transit-{d:%Y%m%d}", **arrays)
        lap(f"timetable {d:%m-%d}")
    add_lines_r5(tmp)  # names for routes on hover
    lap("lines")
    (tmp / "settings.json").write_text(json.dumps(settings, indent=1))
    shutil.rmtree(out, ignore_errors=True)
    tmp.rename(out)
    for old in [] if elsewhere else _siblings(scenario):  # other versions of this scenario's network
        if old != out:
            shutil.rmtree(old, ignore_errors=True)
    log.info("bundle written: %s", out)
    return out


def has_cells(scenario: str) -> bool:
    """Whether the scenario's bundle has its cell tables by stop medians (``add_cells``)."""
    if not exists(scenario):
        return False
    f = Path(path_for(scenario)) / "settings.json"
    return f.exists() and "stops" in json.loads(f.read_text()).get("cells", [])


def ready(scenario: str) -> bool:
    """Whether the scenario's bundle can be loaded as it is: written, with its cell tables if the model uses them."""
    from .settings import current

    return exists(scenario) and (current().model.cells != "stops" or has_cells(scenario))


def keep_built(names: list[str]) -> list[str]:
    """For the live server (the maintainer, 2026-12-28: "it should just use the previous networks"): when networks of ``names`` aren't
    built for today's version of their timetable (versions.py) but an earlier one is, this process goes on with the last one built, and
    builds nothing. The others go back with them where they can: networks of two versions can't be compared. The matrices and
    curves follow (their key names the network). A network never built is left as it is: built when chosen. Returns the
    networks left behind."""
    from . import network

    network.SERVED.clear()
    missing = [n for n in names if not ready(n)]
    for n in names if missing else []:
        for feed in network.earlier_feeds(n):
            network.SERVED[n] = feed
            if ready(n):
                break
        else:
            network.SERVED.pop(n, None)
    behind = [n for n in missing if n in network.SERVED]
    if not behind:
        network.SERVED.clear()
    return behind


def ensure_in_subprocess(scenario: str, force: bool = False, jvm_memory: str | None = None) -> Path:
    """The scenario's bundle, ready for queries: written if missing (``build``, in its own process), then
    its cell tables if the model uses stop medians and they are missing (``add_cells``, another process,
    no Java). The live server and ``idf-transit bundle`` both go through here: a bundle without its cell
    tables can't be loaded."""
    from .settings import current

    if force or not exists(scenario):
        build_in_subprocess(scenario, force, jvm_memory)
    if current().model.cells == "stops" and (force or not has_cells(scenario)):
        add_cells_in_subprocess(scenario)
    return path_for(scenario)


def build_in_subprocess(scenario: str, force: bool = False, jvm_memory: str | None = None, *flags: str) -> Path:
    """``build`` (or another step: ``flags``, e.g. ``--r5``) for a scenario in a fresh process (one network per
    process); ``jvm_memory``: the JVM heap cap (IDF_JVM_MEMORY) of the steps that use R5."""
    import subprocess
    import sys

    env = os.environ | {"IDF_SCENARIO": scenario} | ({"IDF_JVM_MEMORY": jvm_memory} if jvm_memory else {})
    subprocess.run([sys.executable, "-m", "idf_transit.bundle", scenario, *(["--force"] if force else []), *flags],
                   env=env, check=True)
    return path_for(scenario)


# --------------------------------------------------------------------------- #
# Querying (no Java)
# --------------------------------------------------------------------------- #
def _f32_mm(speed: float) -> int:
    """``(int) (floatSpeed * 1000)`` with Java's float32 arithmetic."""
    return int(np.float32(speed) * np.float32(1000))


_ORDER: dict = {}


def _device() -> str:
    """auto, gpu or cpu (IDF_DEVICE)."""
    from .settings import current

    return current().runtime.device


def _gpu_order() -> np.ndarray:
    if "z" not in _ORDER:
        from .census import load_grid
        from .isochrones import _zorder

        _ORDER["z"] = _zorder(load_grid())
    return _ORDER["z"]


class Bundle:
    """One network's query engine, loaded from its bundle (no JVM)."""

    def __init__(self, folder: Path | str, cells: str | None = None, grid: bool = True, prune: bool | None = None):
        import idf_raptor

        folder = Path(folder)
        self.folder = folder
        self.s = s = json.loads((folder / "settings.json").read_text())
        from .config import board_wait_s

        s["board_wait_sec"] = board_wait_s()  # the model's (ticket #52), not stored: R5's 60 within config.r5_board_wait
        if s["version"] != VERSION:
            raise ValueError(f"{folder}: bundle version {s['version']}, expected {VERSION}")
        from .settings import current

        want = _model_fields(current().model)
        have = {k: s[k] for k in want}
        if have != want:
            raise ValueError(f"{folder.name} answers with {have}, but the settings ask for {want} "
                             f"(IDF_TRANSFERS / IDF_SERVICE_DAYS / IDF_PATHWAYS)")
        from . import step_free

        if step_free.is_step_free(s.get("scenario")) and s.get("walks") != step_free.WALKS:
            raise ValueError(f"{folder.name}: step-free walks {s.get('walks')!r}, expected {step_free.WALKS!r}: "
                             f"idf-transit --scenario {s['scenario']} bundle --force")
        # the grid's egress table: by stop medians (grid/) or R5's, from the cell centres (grid_r5/)
        self.cells = cells or current().model.cells
        has = s.get("cells", ["centre"])
        if grid and self.cells not in has:
            flag = "--cells" if self.cells == "stops" else "--r5-grid"
            raise ValueError(f"{folder.name} has no {self.cells!r} cell tables: python -m idf_transit.bundle "
                             f"{s['scenario']} {flag}")
        table_dir = "grid_r5" if self.cells == "centre" and (folder / "grid_r5").exists() else "grid"
        self.day = dt.date.fromisoformat(s["day"])
        ld = lambda sub, k: np.load(folder / sub / f"{k}.npy")  # noqa: E731
        # arrays only handed to the Rust objects, which copy them: mapped from their files rather than read into
        # memory first (a load's peak, ticket #46). Not for arrays kept here (a file rewritten under a mapping)
        mm = lambda sub, k: np.load(folder / sub / f"{k}.npy", mmap_mode="r")  # noqa: E731
        st = {k: mm("streets", k) for k in ("from", "to", "lengths_mm", "flags", "geom_offsets", "geom")}
        st.update({k: ld("streets", k) for k in ("fixed_lats", "fixed_lons", "stop_vertex", "stop")})
        walk_flags = folder / "streets" / "walk_flags.npy"  # step-free walks (older bundles: the flags)
        st["walk_flags"] = mm("streets", "walk_flags") if walk_flags.exists() else st["flags"]
        self.snapper = idf_raptor.Snapper(st["fixed_lats"], st["fixed_lons"], st["from"], st["to"], st["lengths_mm"],
                                          st["flags"], st["geom_offsets"], st["geom"])
        self.walk = idf_raptor.WalkGraph(st["from"], st["to"], st["lengths_mm"], st["walk_flags"], s["n_vertices"])
        self.stop_vertex, self.stop = st["stop_vertex"], st["stop"]
        self.vertex_fixed = (st["fixed_lats"], st["fixed_lons"])  # R5's fixed-point degrees (fine.py: stop envelopes)
        del st
        self.grid_table = table_dir if grid else None
        self.grid = None
        if grid:
            arrays = [mm("grid", f"link{i}") for i in range(6)] + [mm(table_dir, k) for k in ("offsets", "stops", "costs")]
            if prune if prune is not None else current().runtime.prune:
                # entries that can never give a cell its best time on either day's timetable, as published or with its delays (as_run.py), with any
                # modes taken out (prune.rs): gone, same minutes, tags and hover routes; ~half the table.
                # Read from the mapped files, only the kept entries copied
                from . import as_run

                self.grid = idf_raptor.Egress.pruned_from(*arrays,
                                                          [self._load_transit(d) for d in self.dates()] + as_run.transits(self),
                                                          walk_mm=_f32_mm(s["walk_speed_mode"]),
                                                          limit_s=s["max_walk_min"] * 60)
            else:
                self.grid = idf_raptor.Egress(*arrays)
            del arrays
        self.entrances = None
        if s["pathways"]:
            link = [mm("entrances", f"link{i}") for i in range(6)]
            self.entrances = idf_raptor.Egress(*link, np.zeros(len(link[0]) + 1, np.int64), np.empty(0, np.int32),
                                               np.empty(0, np.int32))
            self.pathways = tuple(ld("pathways", k) for k in ("entrance", "stop", "mm", "station_stops"))
        self.walk_mm = _f32_mm(s["walk_speed_mode"])  # on-street speed (getSpeedForMode)
        self.off_mm = _f32_mm(s["walk_speed"])  # off-street speed (request.walkSpeed)
        # the walk from an origin and the hover route: query.rs, the browser's own code, over the objects above
        self.query = self.query_with(s["max_walk_min"]) if grid else None
        self.__dict__.setdefault("_transit", {})
        self._lock = threading.Lock()
        self._gpu = None  # decided on first query
        self._route_lock = threading.Lock()  # route_search: one search at a time, its result kept
        self._route: tuple | None = None  # (key, stop times) of the last route_search
        self._rider_lock = threading.Lock()  # rider_search: the same for the timed rider
        self._rider: tuple | None = None  # (key, tagged, idf_raptor.Rider) of the last rider_search

    @property
    def query(self):
        """The query layer (query.rs) for the window in ``self.s``, one kept per window: a caller that narrows it
        (``b.s = dict(b.s, window_min=1)``, one departure minute) gets that window on the CPU too, as on the GPU. None
        without a grid."""
        w = self.s["window_min"]
        if w not in self._queries and self.grid is not None:
            self._queries[w] = self.query_with(self.s["max_walk_min"])
        return self._queries.get(w)

    @query.setter
    def query(self, q) -> None:
        self._queries = {self.s["window_min"]: q}

    def query_with(self, max_walk_min: int):
        """``idf_raptor.Query`` over this bundle's objects, its walks under ``max_walk_min`` minutes."""
        import idf_raptor

        s = self.s
        return idf_raptor.Query(
            self.snapper, self.walk, self.grid, np.asarray(self.stop_vertex, np.int32), np.asarray(self.stop, np.int32),
            walk_speed_mode=s["walk_speed_mode"], walk_mm=self.walk_mm, off_mm=self.off_mm,
            max_walk_min=max_walk_min, max_trip_min=s["max_trip_min"], max_rides=s["max_rides"],
            window_min=s["window_min"], percentiles=list(s["percentiles"]), board_wait_sec=s["board_wait_sec"],
            **({"entrances": self.entrances,
                "pathways": tuple(np.asarray(a, t) for a, t in zip(self.pathways, (np.int32, np.int32, np.int64, np.int32)))}
               if self.entrances is not None else {}))

    # ---- data --------------------------------------------------------------
    def dates(self) -> list[dt.date]:
        return sorted(dt.datetime.strptime(p.name[8:], "%Y%m%d").date() for p in self.folder.glob("transit-*"))

    def timetable(self, date: dt.date) -> dict:
        """The day's timetable arrays, from the files (copied by Transit), the stop times unpacked
        (``timecode.load``). as_run.bundle hands others."""
        sub = self.folder / f"transit-{date:%Y%m%d}"
        if not sub.exists():
            raise KeyError(f"no timetable for {date} in {self.folder.name} (has {self.dates()})")
        return timecode.load(sub)

    def transit(self, date: dt.date, off: tuple[str, ...] = ()):
        """The day's timetable; ``off``: modes taken out (MODES), their patterns not
        running (a copy, the last few kept)."""
        import idf_raptor

        if off:
            key = (f"{date:%Y%m%d}", tuple(sorted(off)))
            with self._lock:
                masked = self.__dict__.setdefault("_masked", {})
                if key not in masked:
                    arrays = self.timetable(date)
                    arrays["running"] = arrays["running"] & ~np.isin(self.pattern_modes(), list(off))
                    if len(masked) >= 3:
                        masked.pop(next(iter(masked)))
                    masked[key] = idf_raptor.Transit(n_stops=self.s[f"n_stops_{key[0]}"], **arrays)
                return masked[key]
        with self._lock:
            return self._load_transit(date)

    def _load_transit(self, date: dt.date):
        """The day's full timetable, loaded once (callers hold the lock, or are in __init__)."""
        import idf_raptor

        key = f"{date:%Y%m%d}"
        cache = self.__dict__.setdefault("_transit", {})
        if key not in cache:
            cache[key] = idf_raptor.Transit(n_stops=self.s[f"n_stops_{key}"], **self.timetable(date))
        return cache[key]

    def _use_gpu(self) -> bool:
        if self._gpu is None:
            import idf_raptor

            device = _device()
            self._gpu = device != "cpu" and idf_raptor.HAS_GPU
            if self._gpu:
                try:
                    self.grid.set_gpu_order(_gpu_order())
                except Exception as e:  # noqa: BLE001
                    if device == "gpu":
                        raise
                    log.warning("GPU unavailable, propagating on the CPU: %s", e)
                    self._gpu = False
        return self._gpu

    # ---- query -------------------------------------------------------------
    def split(self, lat: float, lon: float) -> dict | None:
        return self.snapper.find_split(float(lat), float(lon), LINK_RADIUS_M)

    def _access(self, lat: float, lon: float, with_walk: bool = False):
        """(access stops, seconds, walk-only seconds to every point) from an origin, as
        engine.access + engine.prepare compute them (query.rs's walk, through ``self.query``);
        None if not linked. ``with_walk``: also the walk's vertex seconds and the origin's split
        (fine.py)."""
        acc = self.query.access(float(lat), float(lon))
        if acc is None:
            return None
        return acc if with_walk else acc[:3]

    def _request(self, departure: dt.datetime) -> dict:
        s = self.s
        from_time = departure.hour * 3600 + departure.minute * 60 + departure.second
        return dict(from_time=from_time, to_time=from_time + s["window_min"] * 60, max_rides=s["max_rides"],
                    max_trip_duration_minutes=s["max_trip_min"], walk_speed_mm_per_s=self.off_mm,
                    max_walk_time_minutes=s["max_walk_min"], board_wait_sec=s["board_wait_sec"])

    def pattern_modes(self) -> np.ndarray:
        """The map's mode of each pattern (MODES, or "other"), from lines/."""
        if not hasattr(self, "_pattern_modes"):
            lines = self._lines()
            if lines is None:
                raise ValueError(f"{self.folder.name} has no lines/: idf-transit --scenario <name> bundle --lines")
            self._pattern_modes = pattern_modes(lines)
        return self._pattern_modes

    # ---- the timed rider (rider.py, rust/idf_raptor/src/rider.rs; ticket #60) ----------------------------------
    def planner(self):
        """The timed rider's planner for this network (``rider.planner``): IDFM's declared change times as
        published, in this network's stop numbering. Built once (~0.2 s)."""
        with self._lock:
            if "_planner" not in self.__dict__:
                from . import rider
                from .network import feed_file, feed_stop_ids

                ids = feed_stop_ids(feed_file(self.s["scenario"]))
                self._planner = rider.planner(self.s[f"n_stops_{self.day:%Y%m%d}"], ids)
            return self._planner

    def rider_search(self, lat: float, lon: float, departure: dt.datetime, off: tuple[str, ...] = (),
                     tagged: bool = False):
        """The timed rider's search for a click (``idf_raptor.Query.rider``), kept for the next call with the same
        click (the map, then its hover routes), as ``route_search``. None when the origin isn't linked. ``tagged``:
        with the plans' line tags (``travel_times_tagged``)."""
        key = (lat, lon, departure, tuple(sorted(off)), self.s["window_min"])
        with self._rider_lock:
            if self._rider is None or self._rider[0] != key or (tagged and not self._rider[1]):
                self._rider = None  # the last click's times freed before this search
                transit = self.transit(departure.date(), off)
                r = self.query.rider(transit, self.planner(), float(lat), float(lon),
                                     from_time=self._request(departure)["from_time"],
                                     pattern_tags=self.pattern_tags() if tagged else None)
                self._rider = (key, tagged, r)
            return self._rider[2]

    def travel_times(self, lat: float, lon: float, departure: dt.datetime, off: tuple[str, ...] = (),
                     timed: bool = False, counts: list | None = None, threads: int = 1,
                     rider: bool = False) -> np.ndarray:
        """Minutes to every grid cell (float32, NaN = not reached within the
        trip limit), as ``isochrones.travel_time_matrix([(lat, lon)], departure)``
        with its defaults computes them (engine.prepare, step by step). With ``timed``, a departure
        timed to the timetable instead of R5's median over the window (``TIMED``, on the CPU); then ``counts`` (a list)
        gets (trip counts per cell, minutes by rank: uint8 (8, cells), 255 not reached, propagation.rs
        ``propagate_timed_by_stop``), for a comparison (live.py ``keep_timed``). ``threads``: the CPU propagation's
        threads (0: the machine's, at most 8), for the live map's clicks only: batches of origins keep one core each
        (the power budget, ticket #46). A click (``threads=0``) runs on the CPU, faster than the GPU for one origin,
        unless IDF_DEVICE=gpu asks for it. ``rider`` (with ``timed``): the timed rider (``rider_search``, ticket #60), the
        live map's timed mode, instead of the timed pick over the show up and go rider's minutes."""
        s = self.s
        transit = self.transit(departure.date(), off)
        request = self._request(departure)

        def unlinked():  # not linked: R5 returns all unreached
            if counts is not None:
                counts.append((np.zeros(s["n_points"], np.uint8), np.full((8, s["n_points"]), 255, np.uint8)))
            return np.full(s["n_points"], np.nan, np.float32)

        if timed and rider:
            r = self.rider_search(lat, lon, departure, off)
            if r is None:
                return unlinked()
            alts, c = self.query.rider_minutes(transit, self.planner(), r)
            if counts is not None:
                counts.append((c, alts))
            minutes = np.where(alts[0] == 255, UNREACHED, alts[0].astype(np.int32))
        elif not timed and not (threads == 0 and _device() == "auto") and self._use_gpu():
            import idf_raptor

            acc = self._access(lat, lon)
            if acc is None:
                return unlinked()
            stops, secs, direct = acc
            prop = dict(speed_mm_per_s=self.walk_mm, egress_limit_s=s["max_walk_min"] * 60,
                        max_travel_time_s=s["max_trip_min"] * 60, percentiles=s["percentiles"])
            with self._lock:  # one GPU search per network at a time (shared buffers)
                minutes = idf_raptor.gpu_travel_times(transit, self.grid, [(stops, secs)], direct[None], **request,
                                                      **prop)[0, 0]
                transit.release_gpu()
                self.grid.release_gpu()
        else:  # the browser's code path (query.rs: walk, search, propagation in one call)
            r = self.query.travel_times(transit, lat, lon, from_time=request["from_time"], timed=timed, threads=threads)
            if r is None:
                return unlinked()
            if timed:
                alts, c = r
                minutes = np.where(alts[0] == 255, UNREACHED, alts[0].astype(np.int32))
                if counts is not None:
                    counts.append((c, alts))
            else:
                minutes = r
        return np.where(minutes >= UNREACHED, np.nan, minutes).astype(np.float32)

    def _cell_table(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """The grid's table as written (offsets, stops, costs mm), unpruned (pruning keeps what can give a cell its best
        arrival): how each cell is reached. Loaded once."""
        with self._lock:
            if "_table" not in self.__dict__:
                t = self.folder / (self.grid_table or "grid")
                self._table = tuple(np.load(t / f"{k}.npy") for k in ("offsets", "stops", "costs"))
            return self._table

    def _leaving_table(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """How each cell is left, as ``_cell_table`` (stop medians): the same but for the stations, entered by their entrances
        (doors.stop_access, grid/in_*). Made once."""
        from . import doors

        table = self._cell_table()
        if not self.s["pathways"]:
            return table
        with self._lock:
            if "_leaving" not in self.__dict__:
                inward = tuple(np.load(self.folder / "grid" / f"in_{k}.npy") for k in ("offsets", "stops", "costs"))
                self._leaving = doors.leaving(*table, doors.station_stops(self), inward)
            return self._leaving

    def _matrix_egress(self, destinations: np.ndarray, transit):
        """The grid's egress to ``destinations`` only (their rows, in their order), pruned for ``transit``
        (engine.pruned_egress: the same minutes), in the GPU's order. The last one kept."""
        import hashlib

        import idf_raptor

        key = (hashlib.sha1(np.asarray(destinations, np.int64).tobytes()).hexdigest(), id(transit))
        hit = self.__dict__.get("_matrix_egress_cache")
        if hit is not None and hit[0] == key and hit[1] is transit:
            return hit[2]
        off, stops, costs = self._cell_table()
        d = np.asarray(destinations, np.int64)
        k = (off[d + 1] - off[d]).astype(np.int64)
        rows = np.repeat(off[d], k) + (np.arange(k.sum()) - np.repeat(np.cumsum(k) - k, k))
        link = tuple(np.ascontiguousarray(np.load(self.folder / "grid" / f"link{i}.npy")[d]) for i in range(6))
        sub_off = np.r_[0, np.cumsum(k)].astype(np.int64)
        sub = idf_raptor.Egress(*link, sub_off, np.ascontiguousarray(stops[rows]), np.ascontiguousarray(costs[rows]))
        s = self.s
        keep = sub.prune_mask([transit], walk_mm=self.walk_mm, limit_s=s["max_walk_min"] * 60)
        point = np.repeat(np.arange(len(d)), k)[keep]
        sub = idf_raptor.Egress(*link, np.r_[0, np.cumsum(np.bincount(point, minlength=len(d)))].astype(np.int64),
                                np.ascontiguousarray(stops[rows][keep]), np.ascontiguousarray(costs[rows][keep]))
        if self._use_gpu():
            from .engine import _sub_order

            sub.set_gpu_order(_sub_order(_gpu_order(), d))
        self._matrix_egress_cache = (key, transit, sub)
        return sub

    def centres(self) -> tuple[np.ndarray, np.ndarray]:
        """The latitudes and longitudes of the grid's centres, read once (20 ms from the geometries)."""
        from .isochrones import grid_destinations

        if "_centres" not in self.__dict__:
            g = grid_destinations()
            self._centres = (g.geometry.y.to_numpy(), g.geometry.x.to_numpy())
        return self._centres

    def matrix_rows(self, origins: np.ndarray, destinations: np.ndarray | None, departure: dt.datetime,
                    workers: int | None = None, by_cell: bool = True) -> np.ndarray:
        """Minutes from the grid cells ``origins`` to the cells ``destinations`` (``load_grid`` indices; None: every
        grid point), as the all-pairs matrices' rows (allpairs; engine.prepare with an ``origin_cell``): transit
        leaves by the origin cell's row of ``_leaving_table`` (stop medians, stations by their entrances), walking all the way
        from its centre; an origin whose centre isn't linked to the streets reaches nothing (R5). ``by_cell=False``:
        transit leaves by the walk from the centre instead, as ``travel_times`` from that point
        (``isochrones.travel_time_matrix`` without ``origin_cells``), always so with the "centre" cells. float32 (origins, destinations), NaN when not
        reached within the trip limit. As engine.gpu_pipeline: the walks in ``workers`` threads (default
        settings.Runtime.workers), two batches ahead of the GPU, ``GPU_BATCH`` origins per GPU call; the CPU without
        a GPU."""
        from concurrent.futures import ThreadPoolExecutor

        import idf_raptor

        from .engine import GPU_BATCH
        from .settings import current

        s = self.s
        pts = self.centres()
        by_cell = by_cell and self.cells != "centre"
        off, stops, costs = self._leaving_table() if by_cell else (None,) * 3
        access_limit_s = min(s["max_trip_min"], s["max_walk_min"]) * 60  # engine._r5_search_limit
        transit = self.transit(departure.date())
        if destinations is None:
            egress, d = self.grid, None
            self._use_gpu()  # sets the grid's GPU order
        else:
            egress = self._matrix_egress(destinations, transit)
            d = np.asarray(destinations, np.int64)
        origins = np.asarray(origins, np.int64)
        request = self._request(departure)
        prop = dict(speed_mm_per_s=self.walk_mm, egress_limit_s=s["max_walk_min"] * 60,
                    max_travel_time_s=s["max_trip_min"] * 60, percentiles=s["percentiles"])

        def prepare(c: int):
            acc = self._access(pts[0][c], pts[1][c])
            if acc is None:
                return None
            direct = np.ascontiguousarray(acc[2] if d is None else acc[2][d])
            if not by_cell:
                return acc[0], acc[1], direct
            a, z = int(off[c]), int(off[c + 1])
            secs = costs[a:z] // self.walk_mm
            keep = secs < access_limit_s
            return stops[a:z][keep].astype(np.int32), secs[keep].astype(np.int32), direct

        n_dest = s["n_points"] if d is None else len(d)
        out = np.full((len(origins), n_dest), UNREACHED, np.int32)
        gpu = self._use_gpu()
        with ThreadPoolExecutor(max(1, workers or current().runtime.workers)) as pool:
            pending = [pool.submit(prepare, c) for c in origins[:2 * GPU_BATCH]]
            submitted = len(pending)
            for start in range(0, len(origins), GPU_BATCH):
                batch = [f.result() for f in pending[:GPU_BATCH]]
                pending = pending[GPU_BATCH:]
                more = origins[submitted:submitted + GPU_BATCH]
                pending += [pool.submit(prepare, c) for c in more]
                submitted += len(more)
                linked = [(start + i, r) for i, r in enumerate(batch) if r is not None]
                if not linked:
                    continue
                if gpu:
                    with self._lock:  # buffers stay on the GPU for the next batch (release_matrix_gpu)
                        out[[i for i, _ in linked]] = idf_raptor.gpu_travel_times(
                            transit, egress, [(r[0], r[1]) for _, r in linked], np.stack([r[2] for _, r in linked]),
                            **request, **prop)[:, 0]
                else:
                    for i, (st, sec, direct) in linked:
                        times = (np.full((s["window_min"], transit.n_stops), UNREACHED, np.int32) if len(st) == 0
                                 else transit.route(st, sec, **request))
                        out[i] = egress.propagate(times, direct, **prop)[0]
        return np.where(out >= UNREACHED, np.nan, out).astype(np.float32)

    def cell_access(self, origins: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """The stops each cell of ``origins`` leaves by and the seconds to them, by ``matrix_rows``' rule (its row of
        ``_leaving_table``): (offsets, stops, seconds). For the backward pass (matrix_pass), which checks them against
        ``matrix_rows``."""
        if self.cells == "centre":
            return self.centre_access(origins)
        off, stops, costs = self._leaving_table()
        k = (off[origins + 1] - off[origins]).astype(np.int64)
        at = np.repeat(off[origins], k) + (np.arange(k.sum()) - np.repeat(np.cumsum(k) - k, k))
        secs = costs[at] // self.walk_mm
        keep = secs < min(self.s["max_trip_min"], self.s["max_walk_min"]) * 60
        n = np.bincount(np.repeat(np.arange(len(origins)), k)[keep], minlength=len(origins))
        return np.r_[0, np.cumsum(n)].astype(np.int64), stops[at][keep].astype(np.int32), secs[keep].astype(np.int32)

    def centre_access(self, origins: np.ndarray, threads: int = 1) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """``cell_access`` for ``matrix_rows(by_cell=False)``: the stops walked to from each cell's centre (R5's)."""
        from .isochrones import grid_destinations

        g = grid_destinations().geometry
        return self.query.stops_from(*(np.ascontiguousarray(x.to_numpy()[origins]) for x in (g.y, g.x)), threads)

    def cell_walks(self, origins: np.ndarray, destinations: np.ndarray, threads: int):
        """The walks from the centres of ``origins`` all the way to ``destinations``, ``matrix_rows``' direct times in
        whole minutes for the cells reached only: (offsets, ranks in destinations, minutes, whether each origin is
        linked to the streets)."""
        from .isochrones import grid_destinations

        g = grid_destinations().geometry
        lat, lon = (np.ascontiguousarray(x.to_numpy()[origins]) for x in (g.y, g.x))
        return self.query.walks_to(lat, lon, np.asarray(destinations, np.int64), threads)

    def release_matrix_gpu(self) -> None:
        """Free the GPU buffers ``matrix_rows`` kept (its egress table and the day's timetable)."""
        hit = self.__dict__.pop("_matrix_egress_cache", None)
        if hit is not None and self._gpu:
            hit[2].release_gpu()
            hit[1].release_gpu()

    HEAVY_MODES = ("metro", "rer", "transilien", "tram")  # rail modes: "last rail mode" (trams since 2026-12-14)

    def lines(self):
        """The network's lines in the query layer (``idf_raptor.Lines``, answer.rs, the browser's own code): per
        pattern its route and mode, per route its name, type and colour, per stop its name."""
        if "_lines_obj" not in self.__dict__:
            import idf_raptor

            L = self._lines()
            if L is None:
                raise ValueError(f"{self.folder.name} has no lines/: idf-transit --scenario {self.s['scenario']} bundle "
                                 "--lines")
            index = {m: i for i, m in enumerate(MODES)}
            mode = np.array([index.get(m, 255) for m in self.pattern_modes()], np.uint8)
            self._lines_obj = idf_raptor.Lines(
                np.asarray(L["pattern_route"], np.int32), mode, [str(x) for x in L["route_name"]],
                np.asarray(L["route_type"], np.int32), [str(x) if x else "" for x in L["route_color"]],
                [str(x) for x in L["stop_name"]])
        return self._lines_obj

    def pattern_tags(self) -> np.ndarray:
        """Per pattern, for ``travel_times_tagged``: the route's index (lines/) for a rail
        mode (metro, the GPE and the VALs included, RER, Transilien, tram and cable), -1 for the rest (buses)."""
        return self.lines().pattern_tags()

    def travel_times_tagged(self, lat: float, lon: float, departure: dt.datetime,
                            off: tuple[str, ...] = (), timed: bool = False,
                            rider: bool = False) -> tuple[np.ndarray, np.ndarray]:
        """``travel_times`` (same minutes, on the CPU) and, per cell, the tag of the journey
        that gives the median: 0 walked all the way, else ``(route + 1) << 1 | feeder`` with
        route the last rail line ridden (-1 for none: a bus only, tag 1) and feeder
        set when a bus was ridden after it (``line_tags`` decodes). ``rider``: as ``travel_times``."""
        s = self.s
        if timed and rider:
            r = self.rider_search(lat, lon, departure, off, tagged=True)
            if r is None:
                return np.full(s["n_points"], np.nan, np.float32), np.zeros(s["n_points"], np.int32)
            minutes, tags = self.query.rider_minutes_tagged(self.transit(departure.date(), off), self.planner(), r)
            return np.where(minutes >= UNREACHED, np.nan, minutes).astype(np.float32), tags
        acc = self._access(lat, lon)
        if acc is None:
            return np.full(s["n_points"], np.nan, np.float32), np.zeros(s["n_points"], np.int32)
        stops, secs, direct = acc
        transit = self.transit(departure.date(), off)
        request = self._request(departure)
        if len(stops) == 0:
            shape = (s["window_min"], transit.n_stops)
            stop_times, stop_tags = np.full(shape, UNREACHED, np.int32), np.zeros(shape, np.int32)
        else:
            stop_times, stop_tags = transit.route_tagged(stops, secs, self.pattern_tags(), **request)
        minutes, tags = self.grid.propagate_tagged(stop_times, stop_tags, direct, speed_mm_per_s=self.walk_mm,
                                                   egress_limit_s=s["max_walk_min"] * 60,
                                                   max_travel_time_s=s["max_trip_min"] * 60,
                                                   percentile=self.percentile(timed))
        return np.where(minutes >= UNREACHED, np.nan, minutes).astype(np.float32), tags

    def percentile(self, timed: bool = False) -> float:
        """The reduction over the window: R5's percentile (the median), or ``TIMED``: the traveller
        times their departure to the timetable (propagation.rs ``timed_pick``: the median over the
        trips that can be caught, each caught at its latest departure minute, never above the median)."""
        return TIMED if timed else float(self.s["percentiles"][0])

    def line_tags(self, tags: np.ndarray) -> list[dict]:
        """The heavy lines among ``tags``: per route index, its name, colour and mode (``Lines.line_tags``)."""
        return self.lines().line_tags(np.ascontiguousarray(tags, np.int32))

    # ---- routes (live map hover) --------------------------------------------
    def _lines(self):
        """Per pattern: route short name, GTFS route_type, colour; per stop: name
        (lines/, written by ``netbuild.write_lines``); None for an older bundle."""
        if not hasattr(self, "_lines_cache"):
            d = self.folder / "lines"
            self._lines_cache = None if not (d / "pattern_route.npy").exists() else {
                k: np.load(d / f"{k}.npy", allow_pickle=True)
                for k in ("pattern_route", "route_name", "route_type", "route_color", "route_agency", "stop_name")}
            if self._lines_cache is not None:  # IDFM's colours where the feed differs (linecolours)
                from . import linecolours

                L = self._lines_cache
                L["route_color"] = np.array([linecolours.colour(n, c) for n, c in zip(L["route_name"], L["route_color"])],
                                            dtype=L["route_color"].dtype if L["route_color"].dtype == object else object)
        return self._lines_cache

    def _egress(self, cell: int) -> tuple[np.ndarray, np.ndarray]:
        """The egress table's stops and walking seconds for one grid point."""
        if not hasattr(self, "_egress_mm"):
            self._egress_mm = {k: np.load(self.folder / "grid" / f"{k}.npy", mmap_mode="r")
                               for k in ("offsets", "stops", "costs")}
        e = self._egress_mm
        a, b = int(e["offsets"][cell]), int(e["offsets"][cell + 1])
        return np.asarray(e["stops"][a:b]), np.asarray(e["costs"][a:b]) // self.walk_mm

    def route_search(self, lat: float, lon: float, departure: dt.datetime, off: tuple[str, ...] = (), acc=None) -> np.ndarray:
        """The transit search ``route_to`` reads (R5's, exact), kept for the next call with the same
        click: hovering one isochrone costs one search (the live map starts it after a click).
        Thread-safe: concurrent calls for one click run one search."""
        key = (lat, lon, departure, tuple(sorted(off)), self.s["window_min"])
        with self._route_lock:
            if self._route is None or self._route[0] != key:
                acc = acc if acc is not None else self._access(lat, lon)
                transit = self.transit(departure.date(), off)
                n_it = self.s["window_min"]
                times = (transit.route(acc[0], acc[1], **self._request(departure)) if acc is not None and len(acc[0])
                         else np.full((n_it, transit.n_stops), UNREACHED, np.int32))
                self._route = (key, times)
            return self._route[1]

    def _route_raw(self, lat: float, lon: float, departure: dt.datetime, cell: int, off: tuple[str, ...] = (),
                   timed: bool = False, keep: int = 0, rider: bool = False):
        """query.rs ``route_to`` for a click: (minutes or None, departure second, walk_only, exact or None, legs as
        (pattern, boarding stop, alighting stop, board time, alight time)); None when the origin isn't linked.
        ``rider`` (with ``timed``): the timed rider's journey (query.rs ``rider_route``), its legs as ridden. On foot all the
        way when that takes fewer minutes (on_foot.py; the browser's ``Network::or_on_foot``)."""
        from . import on_foot

        r = self._around_transit(lat, lon, departure, cell, off, timed, keep, rider)
        walk = on_foot.to_cell(self, lat, lon, int(cell), r[0]) if r is not None else None
        return r if walk is None else (walk // 60, r[1], True, None, [], [], None, [], None)

    def _around_transit(self, lat, lon, departure, cell, off, timed, keep, rider):
        """``_route_raw`` before the walk all the way."""
        if timed and rider:
            r = self.rider_search(lat, lon, departure, off)
            if r is None:
                return None
            return self.query.rider_route(self.transit(departure.date(), off), self.planner(), r, int(cell), int(keep),
                                          parts=True)
        acc = self._access(lat, lon)
        if acc is None:
            return None
        stops, secs, direct = acc
        transit = self.transit(departure.date(), off)
        st = self.route_search(lat, lon, departure, off, acc)
        from_time = self._request(departure)["from_time"]
        return self.query.route_to(transit, stops, secs, int(direct[cell]), st, from_time=from_time, cell=int(cell),
                                   percentile=self.percentile(timed), keep=int(keep), parts=True)

    def route_to(self, lat: float, lon: float, departure: dt.datetime, cell: int, off: tuple[str, ...] = (),
                 timed: bool = False, keep: int = 0, rider: bool = False) -> dict:
        """How the median time to a grid cell is reached: the departure minute whose time is the
        median over the window (as ``travel_times``), then that minute's journey (query.rs's
        ``route_to``, the browser's own code). Returns minutes, the departure, walk_only, exact
        (when not walking all the way), and the legs (line, mode, colour, from, to, times, and the pattern and stops
        they come from). ``keep``: timed, the compared network's trip count to the cell (``travel_times``' counts, 0:
        alone). The page's form: ``route_answer``."""
        r = self._route_raw(lat, lon, departure, cell, off, timed, keep, rider)
        if r is None:
            return {"minutes": None, "legs": []}
        minutes, dep_s, walk_only, exact, legs, parts, egress_s, *_ = r  # (what is amiss: route_answer, detail)
        out = {"minutes": minutes, "departure": f"{dep_s // 3600:02d}:{dep_s // 60 % 60:02d}", "walk_only": walk_only,
               "legs": []}
        if exact is not None:
            out["exact"] = exact
        lines = self.lines() if self._lines() is not None else None
        if parts and egress_s is not None:
            out["egress_s"] = egress_s
        for i, (pat, board, stop, t_board, t_alight) in enumerate(legs):
            leg = {"pattern": pat, "from_stop": board, "to_stop": stop, "board": t_board, "alight": t_alight}
            if parts:
                leg |= dict(zip(("walk_s", "wait_s", "ride_s"), parts[i]))
            if lines is not None:
                named = lines.leg((pat, board, stop, t_board, t_alight))
                leg |= {k: named[k] for k in ("line", "type", "color", "from", "to")}
            out["legs"].append(leg)
        return out

    def route_answer(self, lat: float, lon: float, departure: dt.datetime, cell: int, off: tuple[str, ...] = (),
                     timed: bool = False, keep: int = 0, rider: bool = False) -> dict:
        """``route_to`` as the hover box reads it (``Lines.route``, answer.rs, the browser's own code): minutes
        (None: not reached), departure "HH:MM", walk_only, exact when known, legs {line, type, color, from, to,
        board, alight}, and what is amiss, if anything (``detail``)."""
        r = self._route_raw(lat, lon, departure, cell, off, timed, keep, rider)
        if r is None:  # not linked: the departure asked, no legs
            r = (None, self._request(departure)["from_time"], False, None, [], [], None)
        return json.loads(self.lines().route(*r))

    def _stop_ll(self) -> np.ndarray:
        """(lat, lon) per stop index (stops.txt of this network's feed, by its stop order), NaN where unknown. Not the
        feed of the network in use: each network numbers its stops its own way."""
        ll = self.__dict__.get("_stop_lls")
        if ll is None:
            from .network import feed_file, feed_stops

            self._stop_ids, ll = feed_stops(feed_file(self.s["scenario"]))
            self._stop_lls = ll
        return ll

    def detail_walks(self, lat: float, lon: float, cell: int, legs: list[dict]) -> dict:
        """What the engine walks in one journey of the trip detail (ticket #75: observability, read from the engine,
        not computed again): the access walk from the click to the first stop (query.rs access_leg: the engine's own
        search, its trace, its entrance), or on foot all the way (direct_leg: on_foot.rs), with the engine's seconds; each stop's
        position; the walk at the end (``egress``): the egress table's time, looked up, with the walk the table's build
        found for it, to the cell's sample point at the median (doors.stop_walk; none with R5's table, IDF_CELLS=centre).
        Coordinates [lon, lat]."""
        from . import doors

        q, ll = self.query, self._stop_ll()
        pt = lambda i: None if np.isnan(ll[i][0]) else [float(ll[i][1]), float(ll[i][0])]
        flip = lambda cs: [[lo, la] for la, lo in cs]
        out = {"stops": [{"board": pt(l["from_stop"]), "alight": pt(l["to_stop"]),
                          "board_id": self._stop_ids[l["from_stop"]], "alight_id": self._stop_ids[l["to_stop"]]} for l in legs]}
        if not legs:
            d = q.walk_direct(lat, lon, int(cell), tuple(float(x[cell]) for x in self.centres()))
            if d:
                out["direct"] = {"coords": flip(d[0]), "total_s": d[1]}
            return out
        w = q.walk_access(lat, lon, int(legs[0]["from_stop"]))
        if w:
            coords = flip(w[0])
            if w[4] >= 0:  # through the entrance the engine took: it ends there, then the pathway to the platform
                ent = self._entrances()
                coords.append([float(ent["lon"][w[4]]), float(ent["lat"][w[4]])])
            out["access"] = {"coords": coords, "total_s": w[1], "street_s": w[2], "station_s": w[3], "entrance": w[4]}
        e = doors.stop_walk(self, int(legs[-1]["to_stop"]), int(cell)) if self.cells == "stops" else None
        if e and e["coords"]:
            total, station = e["mm"] // self.walk_mm, e["station_mm"] // self.walk_mm  # the propagation's division
            out["egress"] = {"coords": flip(e["coords"]), "total_s": total, "street_s": total - station, "station_s": station,
                             "entrance": e["entrance"]}
        return out

    def _entrances(self) -> dict:
        """The stations' entrances' coordinates (the bundle's, in the pathways' entrance order)."""
        e = self.__dict__.get("_ent")
        if e is None:
            f = Path(self.folder)
            e = self._ent = {"lat": np.load(f / "entrances" / "lat.npy"), "lon": np.load(f / "entrances" / "lon.npy")}
        return e

    def detail(self, lat: float, lon: float, departure: dt.datetime, cell: int, off: tuple[str, ...] = (), timed: bool = False,
               keep: int = 0) -> list[dict]:
        """Every departure minute's journey to a grid cell (query.rs ``routes_all``, the trip detail panel, ticket #75),
        latest departure first, each as the hover box reads its one (``route_answer``): minutes, departure, walk_only,
        exact, egress_s, legs {line, type, color, from, to, board, alight, walk_s, wait_s, ride_s}, and the legs' pattern, stops
        (from_stop, to_stop: the transit's indices, for their walks) and times to the second (board_s, alight_s), all of it
        written by the engine (answer.rs ``detail_json``, the browser's own code). ``counted_s``: the seconds the map counts for
        the departure. ``map`` on the one whose time the map shows: the
        median, the departures that don't arrive counted as longest. When something is amiss (answer.rs
        ``route_json``): ``map_minutes``, the time the map counts for a departure whose journey takes another (``exact``
        false), and on a leg ``walk_issue`` ("not_found", or "cut" with ``walk_full_s``). [] when the origin isn't
        linked. ``timed``: the timed rider's trips instead (query.rs ``rider_routes``), each counted once as on the map, ``map``
        on the hover's own (``route_answer`` with ``rider`` and the same ``keep``), with ``at_random`` when it is none of them.
        [] when there is none."""
        from . import on_foot

        if timed:
            r = self.rider_search(lat, lon, departure, off)
            if r is None:
                return []
            shown = self._around_transit(lat, lon, departure, cell, off, True, keep, True)
            return json.loads(self.query.rider_detail(self.transit(departure.date(), off), self.planner(), r, int(cell), self.lines(),
                                                      int(keep), on_foot.to_cell(self, lat, lon, int(cell), shown[0])))
        acc = self._access(lat, lon)
        if acc is None:
            return []
        stops, secs, direct = acc
        transit = self.transit(departure.date(), off)
        st = self.route_search(lat, lon, departure, off, acc)
        from_time = self._request(departure)["from_time"]
        # the walk all the way, whatever its length (on_foot.py): it counts at every departure minute it is the faster
        walk = on_foot.to_cell(self, lat, lon, int(cell))
        direct = min(int(direct[cell]), UNREACHED if walk is None else walk)
        return json.loads(self.query.routes_all(transit, stops, secs, direct, st, self.lines(), from_time=from_time, cell=int(cell)))

def add_lines(folder: Path | None = None) -> Path:
    """Write lines/ into a bundle (default: the network in use's), for a bundle written before it held them: the
    route of each pattern (name, GTFS type, colour) and stop names, for ``Bundle.route_to``. No Java
    (``netbuild.write_lines``, from the feed)."""
    from . import config, netbuild
    from .network import feed_file

    folder = Path(folder) if folder else path_for(config.SCENARIO)
    netbuild.write_lines(netbuild.timetable(Path(feed_file())), folder)
    log.info("lines of %s written", config.SCENARIO)
    return folder


def add_lines_r5(folder: Path | None = None) -> Path:
    """``add_lines`` from R5's transit layer (``build_r5``: the reference ``netbuild.write_lines`` is checked
    against). Needs the network in R5."""
    from . import config
    from .network import load_network

    scenario = config.SCENARIO
    folder = Path(folder) if folder else path_for(scenario)
    tl = load_network()._transport_network.transitLayer
    routes = list(tl.routes)
    pattern_route = np.array([int(p.routeIndex) for p in tl.tripPatterns], np.int32)
    name = np.array([str(r.route_short_name or r.route_long_name or r.route_id) for r in routes], dtype=object)
    rtype = np.array([int(r.route_type) for r in routes], np.int32)
    color = np.array([str(r.color or "") for r in routes], dtype=object)
    agency = np.array([str(r.agency_name or "") for r in routes], dtype=object)
    stop_name = np.array([str(x) for x in tl.stopNames], dtype=object)
    _save(folder / "lines", pattern_route=pattern_route, route_type=rtype)
    for k, v in (("route_name", name), ("route_color", color), ("route_agency", agency), ("stop_name", stop_name)):
        np.save(folder / "lines" / f"{k}.npy", v, allow_pickle=True)
    log.info("lines of %s: %d patterns, %d routes", scenario, len(pattern_route), len(routes))
    return folder


def _save_exits(folder: Path) -> None:
    """The exits (outbound pathways: stop -> entrance, mm) and the entrances' coordinates, for egress
    tables built on demand (fine.py) without R5's stop index."""
    from . import stations

    pw = stations.pathways()
    out = pw[~pw.inbound]
    ent = stations.entrances()
    _save(folder / "pathways", out_entrance=out.entrance.to_numpy(np.int32), out_stop=out.stop.to_numpy(np.int32),
          out_mm=out.mm.to_numpy(np.int64))
    _save(folder / "entrances", lat=ent.lat.to_numpy(np.float64), lon=ent.lon.to_numpy(np.float64))


def add_exits(folder: Path | None = None) -> Path:
    """Write the exits into a bundle built before they were part of it (``_save_exits``). No Java."""
    from . import config

    folder = Path(folder) if folder else path_for(config.SCENARIO)
    if json.loads((folder / "settings.json").read_text()).get("pathways"):
        _save_exits(folder)
        log.info("exits of %s written", config.SCENARIO)
    return folder


def add_cells(folder: Path | None = None) -> Path:
    """The grid's egress table by stop medians (settings.Model.cells "stops", doors.stop_egress):
    R5's table (from the cell centres) moves to grid_r5/, the stop medians take grid/, with the ways into the stations
    apart (doors.stop_access: in_offsets, in_stops, in_costs). No Java (~15 s, ~2.5 GB): run it in its own process after
    ``build``."""
    import idf_raptor

    from . import config

    folder = Path(folder) if folder else path_for(config.SCENARIO)
    sf = folder / "settings.json"
    st = json.loads(sf.read_text())
    if "stops" in st.get("cells", ["centre"]):
        return folder
    r5 = folder / "grid_r5"
    if not r5.exists() and (folder / "grid" / "offsets.npy").exists():  # a bundle from before B2: R5's table
        tmp = folder / "grid_r5.part"
        tmp.mkdir(exist_ok=True)
        for k in ("offsets", "stops", "costs"):
            shutil.copy(folder / "grid" / f"{k}.npy", tmp / f"{k}.npy")
        tmp.rename(r5)
        st["cells"] = sorted(set(st.get("cells", ["centre"])) | {"centre"})
    b = Bundle(folder, grid=False)
    t = time.perf_counter()
    e = cell_tables(b)
    links = (np.load(folder / "grid" / f"link{i}.npy", mmap_mode="r") for i in range(6))
    b.grid = idf_raptor.Egress(*links, e["offsets"], e["stops"], e["costs"])
    b.query = b.query_with(b.s["max_walk_min"])  # opened without its grid, a bundle has no walk: the check makes one
    check_stops_without_street(b, e["stops"])
    _save(folder / "grid", **e)
    st["cells"] = sorted(set(st.get("cells", [])) | {"stops"})
    sf.write_text(json.dumps(st, indent=1))
    log.info("cell tables of %s: %d entries, %.0f s", folder.name, len(e["stops"]), time.perf_counter() - t)
    return folder


def check_stops_without_street(b: Bundle, table_stops: np.ndarray) -> np.ndarray:
    """After each network build: no walk may lead to a stop too far from any street (vertex -1), unless through its
    station's entrances. Neither the cells' table (``table_stops``: the stops it names) nor a walk from the network's
    last vertex, which -1 once stood for (ticket #83). Raises otherwise. The stops without a street, as indices."""
    lost = b.stop[b.stop_vertex < 0]
    by_street = np.setdiff1d(lost, b.pathways[3]) if b.entrances is not None else lost
    wrong = np.intersect1d(by_street, table_stops)
    lat, lon = (a[-1] / 1e7 for a in b.vertex_fixed)
    acc = b._access(lat, lon) if len(by_street) else None
    if acc is not None:
        wrong = np.union1d(wrong, np.intersect1d(by_street, acc[0]))
    if len(wrong):
        raise RuntimeError(f"{b.folder.name}: walks lead to stops without a street: {wrong[:10].tolist()} (R5 skips them)")
    if len(lost):
        log.info("%s: %d stop(s) without a street, no walk leads there: %s", b.folder.name, len(lost), lost[:10].tolist())
    return lost


def add_grid_r5(folder: Path | None = None) -> Path:
    """R5's egress table of the grid, from the cell centres, into grid_r5/ (IDF_CELLS=centre and
    the identity checks; not built by default, B2). Needs the network in R5 (its walking tables,
    ~10 GB): run it in its own process."""
    from . import config, engine, r5_export, stations

    folder = Path(folder) if folder else path_for(config.SCENARIO)
    sf = folder / "settings.json"
    st = json.loads(sf.read_text())
    if "centre" in st.get("cells", []) and (folder / "grid_r5").exists():
        return folder
    import idf_raptor

    a = engine._egress_arrays_cached(r5_export.grid_pointset(), r5=True)
    for i, x in enumerate(a["link"]):  # the same linkage as the bundle's
        if not np.array_equal(x, np.load(folder / "grid" / f"link{i}.npy")):
            raise RuntimeError(f"{folder.name}: R5's grid linkage differs from the bundle's (link{i})")
    offsets, stops, costs = a["offsets"], a["stops"], a["costs"]
    if st["pathways"]:
        plain = idf_raptor.Egress(*a["link"], offsets, stops, costs)
        offsets, stops, costs = stations.egress_table_with_exits(offsets, stops, costs, plain, len(a["link"][0]))
    _save(folder / "grid_r5", offsets=offsets, stops=stops, costs=costs)
    st["cells"] = sorted(set(st.get("cells", [])) | {"centre"})
    sf.write_text(json.dumps(st, indent=1))
    log.info("R5's grid table of %s: %d entries", folder.name, len(stops))
    return folder


def cell_tables(b: Bundle, band_rows: int = 25) -> dict:
    """The grid's stop-median tables, to reach the cells (offsets, stops, costs) and, where the network has pathways, to enter
    the stations from them (in_*). The sample points are built in bands of ``band_rows`` grid rows
    (5 km: Python's intermediates stay small, Q7 of the 2026-12-11 build review), then one pass over
    all of them, so each stop's 2 km walk runs once: per band, a stop was searched in every band its
    envelope touched, 4.4 times on average (l15s, 2026-12-18). A cell's entries depend on its own
    points and the stops' whole walks only, so the table is the same (checked byte for byte)."""
    from . import doors
    from .census import grid_index

    iy = grid_index().iy
    n = b.s["n_points"]
    keys = ("lat", "lon", "v0", "v1", "d0", "d1", "dte")
    parts, point_cell, per_cell, bands = {k: [] for k in keys}, [], [], []
    for band in np.unique(iy // band_rows):
        cells = np.flatnonzero(iy // band_rows == band)
        s = doors.samples(b, cells, doors=False)
        for k in keys:
            parts[k].append(s[k])
        point_cell.append(s["point_cell"].astype(np.int64) + sum(len(c) for c in bands))
        per_cell.append(np.diff(s["point_offsets"]))
        bands.append(cells)
    cells = np.concatenate(bands)
    s = {k: np.concatenate(parts.pop(k)) for k in keys}
    s.update(cells=cells, point_cell=np.concatenate(point_cell).astype(np.uint32),
             point_offsets=np.r_[0, np.cumsum(np.concatenate(per_cell))].astype(np.int64))
    del point_cell, per_cell
    found = {"": doors.stop_egress(b, s)} | ({"in_": doors.stop_access(b, s)} if b.s["pathways"] else {})
    del s
    out = {}
    for way, e in found.items():
        counts = np.zeros(n, np.int64)
        counts[cells] = np.diff(e["offsets"])
        offsets = np.r_[0, np.cumsum(counts)].astype(np.int64)
        k = np.diff(e["offsets"])
        dest = np.repeat(offsets[cells], k) + (np.arange(e["offsets"][-1]) - np.repeat(e["offsets"][:-1], k))
        stops, costs = np.empty(offsets[-1], np.int32), np.empty(offsets[-1], np.int32)
        stops[dest], costs[dest] = e["stops"], e["costs"]
        out |= {f"{way}offsets": offsets, f"{way}stops": stops, f"{way}costs": costs}
    return out


def add_cells_in_subprocess(scenario: str) -> Path:
    """``add_cells`` in a fresh process (no R5 network held alongside)."""
    import subprocess
    import sys

    env = os.environ | {"IDF_SCENARIO": scenario}
    subprocess.run([sys.executable, "-m", "idf_transit.bundle", scenario, "--cells"], env=env, check=True)
    return path_for(scenario)


def load(scenario: str) -> Bundle:
    return Bundle(path_for(scenario))


def main(argv=None) -> None:
    import argparse

    p = argparse.ArgumentParser(description="write a network's query bundle (no Java; --r5, --r5-grid: Java)")
    p.add_argument("scenario", nargs="?", help="default: IDF_SCENARIO or current")
    p.add_argument("--force", action="store_true")
    p.add_argument("--lines", action="store_true", help="only add lines/ (routes on hover) to the existing bundle")
    p.add_argument("--exits", action="store_true", help="only add the station exits (finer isochrones) to it")
    p.add_argument("--cells", action="store_true", help="only add the cell tables by stop medians (no Java)")
    p.add_argument("--r5-grid", action="store_true", help="only add R5's grid table, from the centres (Java)")
    p.add_argument("--r5", action="store_true", help="write it from R5's network (Java): the reference build")
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [bundle] %(message)s")
    from . import settings

    if a.scenario:
        settings.activate(a.scenario)
    print(add_lines() if a.lines else add_exits() if a.exits else add_cells() if a.cells
          else add_grid_r5() if a.r5_grid else build_r5(force=a.force) if a.r5 else build(force=a.force))


if __name__ == "__main__":
    main()
