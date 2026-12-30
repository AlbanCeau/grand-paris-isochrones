"""Live isochrones: click anywhere on the map, get the isochrone back at once.

    idf-transit live [--port 8777]

A small local web server keeps the routing engine warm and answers each click
with the travel time to every 200 m cell, one byte per cell (304 KB). No JVM:
each network answers from its query bundle (bundle module: R5's street
snapping ported to Rust, the walk and transit search and propagation in Rust),
loaded in ~1 s when the network is first chosen, so switching networks is
instant afterwards. For another network the current network's times for the
same click come along, for comparison. The page maps those bytes onto a Web Mercator
canvas through a pixel -> cell index it downloads once, so drawing costs a few
milliseconds and the time cut-off slider is instant.

Listens on 127.0.0.1 only.
"""

from __future__ import annotations

import datetime as dt
import gzip
import json
import logging
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import numpy as np

from .bundle import departure
from .census import load_grid
from .config import UNREACHED
from .settings import map_delays
from .raster import MAX_MINUTES, UNREACHED_BYTE, raster_index  # noqa: F401 (the cap and byte: the page and tests read them here)
from .tab_layers import (CITY_MINUTES, REACH_PARTS, available, fill_layer, markers_layer, needed_layer,
                         onehour_layer, reach_piece, scenario_list)

log = logging.getLogger(__name__)


class LiveEngine:
    """Isochrones of every network from its query bundle (bundle module): no
    JVM, no worker processes. A network's bundle is loaded when first used
    (~1 s, ~300 MB) and kept; one missing is written first (~1 min, in a
    separate process that loads the network in R5)."""

    def __init__(self, pop: np.ndarray | None = None, jobs: np.ndarray | None = None, bundles: dict | None = None):
        """``pop``, ``jobs`` (per grid cell; default: the grid's) and ``bundles`` (already loaded,
        by network) are for tests."""
        from concurrent.futures import ThreadPoolExecutor

        if pop is None or jobs is None:
            grid = load_grid()
            pop, jobs = grid["pop"].to_numpy(float), grid["jobs"].to_numpy(float)
        self.pop, self.jobs = pop, jobs
        self.bundles: dict = dict(bundles or {})
        self.lock = threading.Lock()  # guards the dicts below and _prewarm
        self._locks: dict[str, threading.Lock] = {}
        self._fine: dict = {}  # fine.FineTiles by network
        self._prewarm: threading.Timer | None = None
        self.pool = ThreadPoolExecutor(2, thread_name_prefix="ref-network")  # the compared network's search
        self._counts: dict = {}  # the last timed comparison's trip counts on the compared network (query, route)
        self.day = self.bundle("current").day

    def _lock_for(self, key: str) -> threading.Lock:
        with self.lock:
            return self._locks.setdefault(key, threading.Lock())

    def bundle(self, scenario: str):
        from . import as_run, bundle

        if as_run.is_as_run(scenario):  # the network as it really runs, over the loaded one
            own = self.bundle(as_run.base(scenario))
            with self._lock_for(scenario):
                if scenario not in self.bundles:
                    self.bundles[scenario] = as_run.bundle(own)
                return self.bundles[scenario]
        with self._lock_for(scenario):  # one load per network; other networks go on
            if scenario not in self.bundles:
                t = time.perf_counter()
                if not bundle.exists(scenario) or not bundle.has_cells(scenario):
                    log.info("writing the query bundle of %s (once, ~1 min) …", scenario)
                bundle.ensure_in_subprocess(scenario)  # with its cell tables (a bundle without them can't load)
                self.bundles[scenario] = bundle.load(scenario)
                log.info("%s network loaded in %.1f s", scenario, time.perf_counter() - t)
            return self.bundles[scenario]

    def minutes(self, scenario: str, lat: float, lon: float, hhmm: str,
                off: tuple[str, ...] = (), tags: list | None = None,
                cpu: bool = False, timed: bool = False, counts: list | None = None) -> tuple[np.ndarray, float, dt.datetime]:
        """Whole minutes to every cell as bytes (255 = not reachable; answer.rs ``minute_byte``), routing ms,
        departure. Bundle.travel_times (R5's search exactly; on the CPU, every core), or with ``cpu``
        or ``tags`` (a list) the multi-core CPU search (Bundle.travel_times_tagged: the departure
        window in chunks, the same minutes on scripts/engine_regression.py's 2000 origins but not
        guaranteed: a few stops' times can differ); ``tags`` gets each cell's line tag (``query``'s answer
        zeroes the unreached cells'). The walk all the way comes last (on_foot.py). ``timed``: the timed rider
        (Bundle.travel_times ``rider``, ticket #60; on the CPU), with ``counts`` as Bundle.travel_times (not with
        ``tags``: the page clamps those, 40-live.js)."""
        import idf_raptor

        from . import on_foot

        b = self.bundle(scenario)
        dep = departure(b.day, hhmm)
        t0 = time.perf_counter()
        if tags is None and not cpu:
            tt = b.travel_times(lat, lon, dep, off, timed, counts, threads=0, rider=timed)  # a click: all cores
        else:
            tt, g = b.travel_times_tagged(lat, lon, dep, off, timed, rider=timed)
        whole = np.full(len(tt), UNREACHED, np.int32)
        ok = ~np.isnan(tt)
        whole[ok] = tt[ok].astype(np.int32)
        m = idf_raptor.minute_bytes(whole)
        if tags is not None:
            tags.append(np.require(g, np.int32, ["C", "W"]))
        if counts:
            counts[0] = (counts[0][0], np.require(counts[0][1], np.uint8, ["C", "W"]))
        on_foot.click(b, lat, lon, m, tags[-1] if tags is not None else None, counts[0][1] if counts else None)
        ms = (time.perf_counter() - t0) * 1000
        return m, ms, dep

    def route(self, scenario: str, lat: float, lon: float, hhmm: str, cell: int, off: tuple[str, ...] = (),
              timed: bool = False, ref: str | None = None) -> dict:
        """The lines used to reach a grid cell (Bundle.route_to), at the departure
        minute whose time is the median (or with ``timed`` the timed rider's journey, its legs as ridden): for the
        hover box. Timed against ``ref``, the median over as many trips as ``ref`` has (``query``'s counts)."""
        b = self.bundle(scenario)
        dep = departure(b.day, hhmm)
        return b.route_answer(lat, lon, dep, cell, off, timed, self._trips_kept(scenario, lat, lon, hhmm, cell, off, timed, ref), rider=timed)

    def _trips_kept(self, scenario, lat, lon, hhmm, cell: int, off, timed: bool, ref: str | None) -> int:
        """A timed comparison's trip count at a cell on ``ref`` (``query``'s counts), 0 for none."""
        k = self._counts.get((scenario, ref, lat, lon, hhmm, tuple(off))) if timed and ref else None
        return int(k[cell]) if k is not None else 0

    def detail(self, scenario: str, lat: float, lon: float, hhmm: str, cell: int, off: tuple[str, ...] = (),
               timed: bool = False, ref: str | None = None) -> list[dict]:
        """Every departure minute's journey to a grid cell, or with ``timed`` the timed rider's trips (Bundle.detail, ``ref`` as
        ``route``'s): the trip detail panel (ticket #75)."""
        b = self.bundle(scenario)
        out = b.detail(lat, lon, departure(b.day, hhmm), cell, off, timed, self._trips_kept(scenario, lat, lon, hhmm, cell, off, timed, ref))
        from . import as_run, horaires  # each vehicle's timetable page

        page = horaires.pattern_pages(self.bundle(as_run.base(scenario)), self.bundle("current"))
        for r in out:
            for leg in r.get("legs", []):
                leg["timetable"] = page[leg["pattern"]]
        return out

    def query(self, lat: float, lon: float, hhmm: str, scenario: str = "current",
              baseline: bool = True, ref: str = "current", off: tuple[str, ...] = (),
              tagged: bool = False, timed: bool = False) -> tuple[bytes, dict]:
        """One byte per cell; for another network than ``ref`` (the current one,
        or for a step-free network the same network for everyone) and with
        ``baseline``, followed by ``ref``'s bytes for the same click, with its
        reach curves in the meta (``base_reach_pop``/``_jobs``). With ``tagged``, the
        line tags of ``scenario``'s cells come last, uint16 per cell (Bundle.travel_times_tagged),
        and the lines they name in the meta (``lines``). The body and the meta are the query layer's
        (``idf_raptor.answer``, answer.rs: the browser's own code); the server adds its timing."""
        import idf_raptor

        tags = [] if tagged else None
        t0 = time.perf_counter()
        both = baseline and scenario != ref
        keyed = both and timed and not tagged
        ca: list | None = [] if keyed else None  # timed comparison: each network's trip counts (answer.rs keep_timed)
        cb: list | None = [] if keyed else None
        if both:  # the two networks at once, sharing the cores (faster than two GPU searches: ticket #46)
            self.bundle(ref)
            fb = self.pool.submit(self.minutes, ref, lat, lon, hhmm, off, None, False, timed, cb)  # same modes out on both
        m, ms, dep = self.minutes(scenario, lat, lon, hhmm, off, tags, timed=timed, counts=ca)
        mb = fb.result()[0] if both else None
        u8 = lambda a: np.ascontiguousarray(a, np.uint8)  # noqa: E731
        body, meta, kept = idf_raptor.answer(
            self.bundle(scenario).lines(), m, self.pop, self.jobs, scenario=scenario, date=int(f"{dep:%Y%m%d}"),
            secs=dep.hour * 3600 + dep.minute * 60 + dep.second, off=list(off), timed=timed,
            reference=ref if both else None, ref_m=mb, tags=tags[0] if tags else None,
            **(dict(counts=u8(ca[0][0]), ranks=u8(ca[0][1]), ref_counts=u8(cb[0][0])) if keyed else {}))
        if kept is not None:  # the hover routes' (route): the compared network's trip counts
            self._counts = {(scenario, ref, lat, lon, hhmm, tuple(off)): kept}
        meta = json.loads(meta)
        meta["engine_ms"] = round((time.perf_counter() - t0) * 1000 if both else ms, 1)
        self._prewarm_route(scenario, lat, lon, dep, off, timed)
        return body, meta

    def _fine_tiles(self, scenarios: list[str]) -> list:
        """fine.FineTiles of these networks (one, or two for a comparison), sharing the cache budget;
        those of other networks are dropped (~1.5 GB for a view around Paris)."""
        from . import fine

        bs = {sc: self.bundle(sc) for sc in scenarios}  # (outside the lock: loading takes it)
        with self.lock:
            self._fine = {sc: self._fine.get(sc) or fine.FineTiles(bs[sc]) for sc in scenarios}
            for ft in self._fine.values():
                ft.budget = fine.CACHE_POINTS // len(self._fine)
            return [self._fine[sc] for sc in scenarios]

    def fine(self, scenario: str, lat: float, lon: float, hhmm: str, tiles: list[tuple[int, int]],
             off: tuple[str, ...] = (), tagged: bool = False, step_m: int = 50,
             ref: str | None = None, timed: bool = False) -> tuple[bytes, dict]:
        """Travel times to the lattice tiles ``tiles`` (``step_m``: fine.STEPS_M; fine.py, ticket #25): per tile, one
        byte per point (row 0 = south, 255 = not within the limit); with ``ref`` (a comparison) the compared network's
        bytes for the same points next; then with ``tagged`` the line tags, uint16 per point. Egress tables built on
        demand and cached per network. ``timed``: the timed rider (ticket #60), as the 200 m map's; against a
        compared network, this network's median over as many trips as the compared one has (``query``'s
        keep_timed)."""
        from . import fine

        b = self.bundle(scenario)
        dep = departure(b.day, hhmm)
        ref = ref if ref and ref != scenario else None
        nets = [scenario] + ([ref] if ref else [])
        t0 = time.perf_counter()
        fts = self._fine_tiles(nets)
        egs = [ft.egress(tiles, step_m) for ft in fts]
        t1 = time.perf_counter()
        n = fine.tile_size(step_m) ** 2
        keyed = bool(ref) and timed and not tagged  # a timed comparison: each network's trip counts
        ca: list | None = [] if keyed else None
        cb: list | None = [] if keyed else None
        mins, tags = fine.tile_minutes(b, egs[0], lat, lon, dep, off, tagged, n, timed, ca)
        out = [mins]
        if ref:  # same modes out on both, as the 200 m comparison
            out.append(fine.tile_minutes(self.bundle(ref), egs[1], lat, lon, departure(self.bundle(ref).day, hhmm), off,
                                         False, n, timed, cb)[0])
        t2 = time.perf_counter()
        import idf_raptor

        from . import on_foot

        def whole(bundle, egress, minutes, tags=None, counts=None):  # as bytes, the walk all the way last
            tags, counts = tags or [None] * len(minutes), counts or [(None, None)] * len(minutes)
            return [on_foot.tile(bundle, e, fine.tile_points(*xy, step_m), lat, lon,
                                 idf_raptor.minute_bytes(np.ascontiguousarray(m, np.int32)), g, r)
                    for xy, e, m, g, (_, r) in zip(tiles, egress, minutes, tags, counts)]

        own = whole(b, egs[0], mins, tags, ca)
        if keyed:
            own = [idf_raptor.keep_timed(a[1], a[0], c[0]) for a, c in zip(ca, cb)]
        body = b"".join(x.tobytes() for x in own) + b"".join(
            x.tobytes() for ms in out[1:] for x in whole(self.bundle(ref), egs[1], ms))
        meta = {"tiles": [list(x) for x in tiles], "size": fine.tile_size(step_m), "step_m": step_m,
                "egress_ms": round((t1 - t0) * 1000), "routing_ms": round((t2 - t1) * 1000)}
        if ref:
            meta["ref"] = ref
        if tags is not None:
            allt = np.concatenate([np.where(m >= UNREACHED, 0, g) for m, g in zip(mins, tags)])
            body += allt.astype("<u2").tobytes()
            meta["lines"] = b.line_tags(allt)
        return body, meta

    ROUTE_PREWARM_S = 0.3

    def _prewarm_route(self, scenario: str, lat: float, lon: float, dep: dt.datetime, off: tuple[str, ...],
                       timed: bool = False) -> None:
        """The hover box's transit search (Bundle.route_search), started once the click has stayed the
        latest for ROUTE_PREWARM_S (a timer, cancelled by the next click: nothing while following the
        mouse): the first hover then answers at once. Not for a timed click: its hover routes read the timed rider's
        search, which the click kept (Bundle.rider_search), never this one (~70 ms and 13 MB for nothing)."""
        def run():
            try:
                self.bundle(scenario).route_search(lat, lon, dep, off)
            except Exception:  # only a head start: the hover computes it anyway
                log.exception("hover search ahead of time")

        with self.lock:
            if self._prewarm is not None:
                self._prewarm.cancel()
                self._prewarm = None
            if timed:
                return
            self._prewarm = threading.Timer(self.ROUTE_PREWARM_S, run)
            self._prewarm.daemon = True
            self._prewarm.start()


def _off(q: dict) -> tuple[str, ...]:
    """Modes taken out of a query (``off=bus,metro``), checked against bundle.MODES."""
    from .bundle import MODES

    off = tuple(m for m in q.get("off", [""])[0].split(",") if m)
    if any(m not in MODES for m in off):
        raise ValueError(f"off: modes are {MODES}")
    return off


def build_page(raster: dict, engine: LiveEngine) -> bytes:
    from . import webmap

    totals = {"pop": engine.pop.sum(), "jobs": engine.jobs.sum()}
    return webmap.live_page(raster, engine.day.isoformat(), totals).encode("utf-8")


class ApiError(Exception):
    """An /api request that cannot be answered: the HTTP status and the message."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class LayerCache:
    """Values built on first request and kept, one build per key at a time (requests are
    served by threads: two first requests for a layer build it once)."""

    def __init__(self):
        self._values: dict = {}
        self._locks: dict[str, threading.Lock] = {}
        self._lock = threading.Lock()

    def get(self, key: str, build):
        """The value of ``key``, from ``build()`` if not kept yet. None (nothing to show yet) is not kept."""
        with self._lock:
            lock = self._locks.setdefault(key, threading.Lock())
        with lock:
            if key in self._values:
                return self._values[key]
            value = build()
            if value is not None:
                self._values[key] = value
            return value


class Live:
    """What the server answers from: the engine, the page, the pixel index and the layers."""

    def __init__(self, engine: LiveEngine, page_gz: bytes, index_gz: bytes, raster: dict | None = None):
        self.engine, self.index_gz, self.raster = engine, index_gz, raster
        self._page_gz, self._page_stamp = page_gz, self._stamp() if raster is not None else None
        self._page_lock = threading.Lock()
        self.layers = LayerCache()

    @staticmethod
    def _stamp() -> tuple:
        from . import webmap

        return tuple(f.stat().st_mtime_ns for f in webmap.page_sources() if f.exists())

    @property
    def page_gz(self) -> bytes:
        """The page; rebuilt (~1 s) when a template, icon or the about text changed since, so the server
        always shows the code as it is (the reference for the web version) without a restart. Python
        changes still need one."""
        if self.raster is not None:
            with self._page_lock:
                stamp = self._stamp()
                if stamp != self._page_stamp:
                    log.info("page sources changed: rebuilding the page")
                    self._page_gz = gzip.compress(build_page(self.raster, self.engine), compresslevel=6)
                    self._page_stamp = stamp
        return self._page_gz


Reply = tuple  # (body, content type, gzipped, extra headers)
JSON = "application/json"
BINARY = "application/octet-stream"


def _meta_header(meta: dict) -> dict:
    return {"X-Meta": json.dumps(meta, separators=(",", ":"))}


def _scenario(q: dict, name: str = "scenario") -> str:
    """The network a query names (404 if there is no such network). One not built yet is built the first
    time it is loaded (LiveEngine.bundle, under a minute: the page asks /api/warm first)."""
    from . import scenarios

    n = q.get(name, ["current"])[0]
    if not scenarios.known(n):
        raise ApiError(404, f"no network for scenario {n!r}")
    return n


def _real(q: dict) -> bool:
    """``real=1``: the networks as they really run (as_run.py), for a departure at random only, and only when the
    map counts the delays (settings.map_delays: the page then never asks)."""
    return q.get("real", ["0"])[0] == "1" and not _timed(q) and map_delays()


def _run(q: dict, name: str = "scenario") -> str:
    """The network a query routes on: ``_scenario``'s, or as it really runs."""
    from . import as_run

    return _scenario(q, name) + (as_run.SUFFIX if _real(q) else "")


def _own_names(q: dict, meta: dict) -> dict:
    """The answer's meta with the page's names for its networks, and ``real`` when they are as they really run."""
    if not _real(q):
        return meta
    from . import as_run

    return meta | {k: as_run.base(meta[k]) for k in ("scenario", "ref") if isinstance(meta.get(k), str)} | {"real": True}


def _not_yet(key: str):
    raise ApiError(404, f"{key}: not computed yet")


def api_scenarios(live: Live, q: dict) -> Reply:
    return json.dumps(scenario_list()).encode(), JSON, False, None


def api_scenario_lines(live: Live, q: dict) -> Reply:
    from . import scenarios

    from .step_free import base

    sc = base(_scenario(q))  # a step-free network: its base network's lines
    return live.layers.get(f"scenario_lines|{sc}", lambda: json.dumps(scenarios.map_lines(sc)).encode()), JSON, False, None


def api_warm(live: Live, q: dict) -> Reply:
    """Returns once the network's bundle is loaded."""
    scenario = _scenario(q)
    t = time.perf_counter()
    try:
        live.engine.bundle(scenario)
    except Exception as e:
        log.exception("loading %s", scenario)
        raise ApiError(502, f"loading the network: {e}") from e
    return json.dumps({"ready": True, "s": round(time.perf_counter() - t, 1)}).encode(), JSON, False, None


def api_available(live: Live, q: dict) -> Reply:
    """Which tabs have their data for the network (tab_layers.available): the page greys out the others."""
    return json.dumps(available(q.get("scenario", ["current"])[0])).encode(), JSON, False, None


def _tab_layer(kind: str):
    def handler(live: Live, q: dict) -> Reply:
        scenario = q.get("scenario", ["current"])[0]
        minutes = int(q.get("minutes", ["60"])[0]) if kind == "onehour" else 60
        if minutes not in CITY_MINUTES:
            raise ApiError(400, f"minutes: one of {CITY_MINUTES}")
        key = f"{kind}:{scenario}:{minutes}"

        def build():
            built = onehour_layer(scenario, minutes) if kind == "onehour" else needed_layer(scenario)
            return None if built is None else (gzip.compress(built[0], compresslevel=6), built[1])

        value = live.layers.get(key, build)
        if value is None:
            _not_yet(key)
        body, meta = value
        return body, BINARY, True, _meta_header(meta)

    return handler


def api_reach(live: Live, q: dict) -> Reply:
    """One piece of a network's reach layer (tab_layers.reach_piece), as the web version's files."""
    scenario, part = (q.get(k, [d])[0] for k, d in (("scenario", "current"), ("part", "")))
    if part not in REACH_PARTS:
        raise ApiError(400, f"part: {part!r}, not one of tab_layers.REACH_PARTS")
    piece = reach_piece(scenario, part)
    if piece is None:
        _not_yet(f"reach:{scenario}")
    return piece[0], BINARY, False, _meta_header(piece[1])


def api_markers(live: Live, q: dict) -> Reply:
    scenario = q.get("scenario", ["current"])[0]
    key = f"markers:{scenario}"
    body = live.layers.get(key, lambda: None if (m := markers_layer(scenario)) is None else json.dumps(m).encode())
    if body is None:
        _not_yet(key)
    return body, JSON, False, None


def api_fill(live: Live, q: dict) -> Reply:
    def build():
        body, meta = fill_layer()
        return gzip.compress(body, compresslevel=6), meta

    body, meta = live.layers.get("fill", build)
    return body, BINARY, True, _meta_header(meta)


def api_route(live: Live, q: dict) -> Reply:
    try:
        scenario = _run(q)
        r = live.engine.route(scenario, float(q["lat"][0]), float(q["lon"][0]), q.get("dep", ["08:00"])[0],
                              int(q["cell"][0]), _off(q), _timed(q), _run(q, "ref") if "ref" in q else None)
    except ApiError:
        raise
    except (KeyError, ValueError) as e:
        raise ApiError(400, str(e)) from e
    except Exception as e:
        log.exception("route")
        raise ApiError(502, f"route: {e}") from e
    return json.dumps(r).encode(), JSON, False, None


def api_walks(live: Live, q: dict) -> Reply:
    """One journey's walks for the trip detail (ticket #75): its legs' stops as ?stops=from-to,from-to..."""
    try:
        b = live.engine.bundle(_run(q))
        # a journey on foot has no stops (an empty value, which the query string drops)
        legs = [dict(zip(("from_stop", "to_stop"), map(int, x.split("-")))) for x in q.get("stops", [""])[0].split(",") if x]
        r = b.detail_walks(float(q["lat"][0]), float(q["lon"][0]), int(q["cell"][0]), legs)
        from .station_access import page_of  # each stop's station page, where the panel shows what the journey uses

        for x in r["stops"]:
            x["board_page"], x["alight_page"] = page_of(x["board_id"]), page_of(x["alight_id"])
    except (KeyError, ValueError) as e:
        raise ApiError(400, str(e)) from e
    except Exception as e:
        log.exception("walks")
        raise ApiError(502, f"walks: {e}") from e
    return json.dumps(r).encode(), JSON, False, None


def api_detail(live: Live, q: dict) -> Reply:
    """The trip detail panel (ticket #75): every departure minute's journey to a cell, or the timed rider's trips, latest departure
    first."""
    try:
        r = live.engine.detail(_run(q), float(q["lat"][0]), float(q["lon"][0]), q.get("dep", ["08:00"])[0],
                               int(q["cell"][0]), _off(q), _timed(q), _run(q, "ref") if "ref" in q else None)
    except ApiError:
        raise
    except (KeyError, ValueError) as e:
        raise ApiError(400, str(e)) from e
    except Exception as e:
        log.exception("detail")
        raise ApiError(502, f"detail: {e}") from e
    return json.dumps(r).encode(), JSON, False, None


FINE_MAX_TILES = 450  # per request (the page asks for at most 400: those within the cut-off, nearest the click first)


def api_fine(live: Live, q: dict) -> Reply:
    try:
        tiles = [tuple(int(v) for v in x.split(".")) for x in q["tiles"][0].split(",") if x]
        if not tiles or len(tiles) > FINE_MAX_TILES or any(len(x) != 2 for x in tiles):
            raise ValueError(f"tiles: 1 to {FINE_MAX_TILES} 'tx.ty'")
        body, meta = live.engine.fine(_run(q), float(q["lat"][0]), float(q["lon"][0]),
                                      q.get("dep", ["08:00"])[0], tiles, _off(q), q.get("tags", ["0"])[0] == "1",
                                      int(q.get("step", ["50"])[0]), _run(q, "ref") if "ref" in q else None,
                                      _timed(q))
    except ApiError:
        raise
    except (KeyError, ValueError) as e:
        raise ApiError(400, str(e)) from e
    except (LookupError, FileNotFoundError) as e:
        raise ApiError(404, str(e)) from e
    except Exception as e:
        log.exception("fine")
        raise ApiError(502, f"fine: {e}") from e
    return body, BINARY, False, _meta_header(_own_names(q, meta))


def _timed(q: dict) -> bool:
    """``timed=1``: a departure timed to the timetable (Bundle.percentile), not R5's median over the window."""
    return q.get("timed", ["0"])[0] == "1"


def api_tt(live: Live, q: dict) -> Reply:
    try:
        lat, lon = float(q["lat"][0]), float(q["lon"][0])
        hhmm = q.get("dep", ["08:00"])[0]
        dt.time.fromisoformat(hhmm)
        scenario, ref = _run(q), _run(q, "ref")
        body, meta = live.engine.query(lat, lon, hhmm, scenario, baseline=q.get("baseline", ["1"])[0] != "0",
                                       ref=ref, off=_off(q), tagged=q.get("tags", ["0"])[0] == "1", timed=_timed(q))
    except ApiError:
        raise
    except (KeyError, ValueError) as e:
        raise ApiError(400, str(e)) from e
    except Exception as e:  # a bundle that failed to load or build
        log.exception("isochrone")
        raise ApiError(502, f"isochrone: {e}") from e
    return body, BINARY, False, _meta_header(_own_names(q, meta))


# Every /api path the page calls. The static site answers the same paths from files (map.html's
# apiFetch switch; tests/test_web.py checks the two lists are the same).
ROUTES = {
    "/api/index": lambda live, q: (live.index_gz, BINARY, True, None),
    "/api/scenarios": api_scenarios,
    "/api/scenario_lines": api_scenario_lines,
    "/api/warm": api_warm,
    "/api/available": api_available,
    "/api/onehour": _tab_layer("onehour"),
    "/api/reach": api_reach,
    "/api/needed": _tab_layer("needed"),
    "/api/markers": api_markers,
    "/api/fill": api_fill,
    "/api/route": api_route,
    "/api/detail": api_detail,
    "/api/walks": api_walks,
    "/api/fine": api_fine,
    "/api/tt": api_tt,
}


class Server(ThreadingHTTPServer):
    # the map's tiles are asked for in bursts (vector_tiles.py): with Python's listen queue of 5, Chrome's connections
    # were reset (net::ERR_CONNECTION_RESET, a dozen tiles missing in a few views); static_site.serve too
    request_queue_size = 128


def serve(port: int = 8777, open_browser: bool = True) -> None:
    ready: dict = {}  # "live" once warm; requests before that get 503

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # quiet
            log.debug(fmt, *args)

        def _send(self, body: bytes, ctype: str, gz: bool = False, extra: dict | None = None):
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            if gz:
                self.send_header("Content-Encoding", "gzip")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):  # the page's reports of what it showed (debuglog), localhost only
            from . import debuglog

            n = int(self.headers.get("Content-Length") or 0)
            if urlparse(self.path).path.startswith("/stations/_revue/"):  # a station page's review (page_review.py)
                from . import station_access

                r = station_access.serve(urlparse(self.path).path, "POST", self.rfile.read(n)) or (404, b"", "")
                self.send_response(r[0])
                if r[2]:
                    self.send_header("Content-Type", r[2])
                self.send_header("Content-Length", str(len(r[1])))
                self.end_headers()
                self.wfile.write(r[1])
                return
            if urlparse(self.path).path.startswith("/revue/"):  # a verdict from the review pages (station_review.py)
                from . import station_review

                status, _, _ = station_review.serve(urlparse(self.path).path, "POST", self.rfile.read(n))
                self.send_response(status)
                self.end_headers()
                return
            ok = debuglog.receive(urlparse(self.path).path, self.rfile.read(n))
            self.send_response(204 if ok else 404)
            self.end_headers()

        def do_GET(self):
            live = ready.get("live")
            if live is None:
                self.send_error(503, "warming up, retry in a few seconds")
                return
            u = urlparse(self.path)
            if u.path in ("/", "/index.html"):
                self._send(live.page_gz, "text/html; charset=utf-8", gz=True)
                return
            if u.path.lstrip("/") in ("favicon.ico", "apple-touch-icon.png"):  # the tab icon, as on the web version
                from . import webmap

                body, ctype = webmap.site_icons()[u.path.lstrip("/")]
                self._send(body, ctype, False)
                return
            if u.path == "/gares" or u.path.startswith("/gares/"):  # the station pages, as on the web version
                from . import station_pages

                status, body, ctype = station_pages.serve(u.path)
                if status == 308:
                    self.send_response(308)
                    self.send_header("Location", body.decode())
                    self.end_headers()
                elif status != 200:
                    self.send_error(status)
                else:
                    self._send(body, ctype, False)
                return
            if u.path.split("/")[1] in ("stations", "lignes"):  # station and line pages (station_access.py), local only for now
                from . import station_access

                status, body, ctype = station_access.serve(u.path)
                if status == 308:
                    self.send_response(308)
                    self.send_header("Location", body.decode())
                    self.end_headers()
                elif status != 200:
                    self.send_error(status)
                else:
                    self._send(body, ctype, False)
                return
            if u.path == "/horaires" or u.path.startswith("/horaires/"):  # the timetable pages (horaires.py), local only
                from . import horaires

                status, body, ctype = horaires.serve(u.path)
                if status != 200:
                    self.send_error(status)
                else:
                    self._send(body, ctype, False)
                return
            if u.path == "/revue" or u.path.startswith("/revue/"):  # the access review (station_review.py), local only
                from . import station_review

                status, body, ctype = station_review.serve(u.path)
                if status == 308:
                    self.send_response(308)
                    self.send_header("Location", body.decode())
                    self.end_headers()
                elif status != 200:
                    self.send_error(status, body.decode() if body else None)
                else:
                    self._send(body, ctype, False)
                return
            if u.path.startswith("/page/tiles."):  # the static layers' vector tiles, at the web version's address
                from . import vector_tiles

                body = vector_tiles.read(u.path)
                if body is None:
                    self.send_error(404)
                else:
                    self._send(body, "application/x-protobuf", False)
                return
            if u.path in ("/about.html", "/about"):  # read on each request: edits to methodology.md show on reload
                from .webmap import about_html
                self._send(about_html().encode(), "text/html; charset=utf-8", False)  # (rendered per request)
                return
            if u.path in ("/retards.html", "/retards") and map_delays():  # the delays page, from its results
                from . import delays_page

                self._send(delays_page.page().encode(), "text/html; charset=utf-8", False)
                return
            handler = ROUTES.get(u.path)
            if handler is None:
                self.send_error(404)
                return
            try:
                body, ctype, gz, extra = handler(live, parse_qs(u.query))
            except ApiError as e:
                self.send_error(e.status, str(e))
                return
            self._send(body, ctype, gz, extra)

    server = Server(("127.0.0.1", port), Handler)  # fails now if the port is taken
    t = time.perf_counter()
    log.info("preparing the pixel index …")
    raster = raster_index()
    index_gz = gzip.compress(raster["index"].tobytes(), compresslevel=6)
    from . import bundle, scenarios, versions

    nets = [n for m in scenarios.MAP_NETWORKS for n in (m, f"{m}-stepfree") if scenarios.known(n)]
    for note in versions.out_of_date(nets, bundle.keep_built(nets)):
        log.warning(note)
    engine = LiveEngine()
    log.info("warming up the engine (current network's bundle) …")
    engine.query(48.862041, 2.346202, "08:00")
    engine.query(48.862041, 2.346202, "01:00")  # the night's timetable (next day's date)
    ready["live"] = Live(engine, gzip.compress(build_page(raster, engine), compresslevel=6), index_gz, raster)
    log.info("ready in %.0f s", time.perf_counter() - t)
    url = f"http://127.0.0.1:{port}/"
    print(f"Live isochrones at {url}  (Ctrl-C to stop)", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
