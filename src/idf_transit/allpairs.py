"""Travel times between cells with residents or jobs (~80k x 80k), computed
row by row on demand.

One byte per pair: minutes 0-254, ``UNREACHED`` (255) beyond ``max_minutes``.
Row i holds the times from cell i to every matrix cell (``cells()``
order), so column j holds the times to cell j for the rows computed. Rows go
into a memory-mapped file with a per-row "done" mask, so any subset can be
computed (``Matrix.ensure``) and later runs reuse it. A whole matrix is computed
at once instead, by a backward pass (``matrix_pass``: the same bytes). Alongside, ``reach``
holds for each row the residents and jobs reachable within each minute over
every grid cell (jobs: 20% are in cells without residents), and
``extra_reach`` the same curves from the empty cells next to a matrix cell and
from the rest of Paris and the petite couronne. The cache key covers the
network, the request and the station model.

    uv run idf-transit allpairs      # every row and reach curve: ~3 min, up to 18 GB of disk while it runs
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import shutil
import threading
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from .census import grid_index, load_grid
from .config import CACHE

log = logging.getLogger(__name__)

UNREACHED = 255
CHUNK = 512  # origins per GPU batch
DIR = CACHE / "allpairs"


@lru_cache(maxsize=1)
def cells() -> np.ndarray:
    """Indices (into ``load_grid()``) of the cells with residents or jobs, the
    matrix order (79.7k: 73.0k populated, 6.8k with jobs only)."""
    g = load_grid()
    return np.flatnonzero((g["pop"].to_numpy() > 0) | (g["jobs"].to_numpy() > 0))


@dataclass(frozen=True)
class MatrixSpec:
    """What the matrix's rows are: one object gives both the cache key and the
    arguments its rows are computed with, so the two can't drift apart. ``model``
    is the model the engine actually computes (settings.Settings.effective_model)."""

    model: object  # settings.Model
    departure: dt.datetime
    max_minutes: int = 120
    window_min: int = 60
    percentile: int = 50
    delays: str = ""  # the network with its delays: as_run.version(); "": the published timetable
    walks: str = ""  # step-free walks and links version (step_free.WALKS), "" for everyone's

    @classmethod
    def for_scenario(cls, departure: dt.datetime | None = None, max_minutes: int = 120,
                     scenario: str | None = None, delays: bool | None = None) -> "MatrixSpec":
        """``delays``: with the delays (as_run.py) or not, default the settings' (Model.delays). Builds nothing; the default departure is 08:00 on the representative day
        of that scenario's own feed."""
        from . import network
        from .isochrones import _departure
        from .settings import current

        from . import as_run, config
        from .step_free import WALKS, base, is_step_free

        if departure is None:
            # a step-free network: its base network's day (network.representative_weekday)
            departure = dt.datetime.combine(network.representative_weekday(
                network.feed_file(base(scenario or config.SCENARIO))),
                                            dt.time(8, 0))
        walks = WALKS if is_step_free(scenario or config.SCENARIO) else ""  # the network file doesn't say
        model = current().effective_model()
        late = as_run.version() if (model.delays if delays is None else delays) and model.cells == "stops" else ""
        return cls(model, _departure(departure), max_minutes, walks=walks, delays=late)

    def key(self, network_name: str, n_cells: int) -> dict:
        from . import on_foot

        m = self.model
        return {"network": network_name, "departure": self.departure.isoformat(), "window_min": self.window_min,
                "percentile": self.percentile, "max_minutes": self.max_minutes, "max_walk_min": m.max_walk_min,
                "walk_kmh": m.walk_kmh, "transfers": m.transfers, "service_days": m.service_days,
                "pathways": m.pathways, "cells": n_cells} | ({"walks": self.walks} if self.walks else {}) \
            | ({"cell_model": m.cells} if m.cells != "centre" else {}) \
            | ({"way_in": "entrances"} if m.cells != "centre" and m.pathways else {}) \
            | ({"delays": self.delays} if self.delays else {}) | {"on_foot": on_foot.RULE}

    def routing(self) -> dict:
        """``travel_time_matrix`` keyword arguments (with the departure) for these rows."""
        m = self.model
        return dict(departure=self.departure, departure_time_window=dt.timedelta(minutes=self.window_min),
                    percentile=self.percentile, max_time=dt.timedelta(minutes=self.max_minutes),
                    max_time_walking=dt.timedelta(minutes=min(m.max_walk_min, self.max_minutes)),
                    direct_walk=dt.timedelta(minutes=self.max_minutes),  # on_foot.py's rule
                    speed_walking=m.walk_kmh, transfers=m.transfers, service_days=m.service_days,
                    pathways=m.pathways)


def settings(departure: dt.datetime | None = None, max_minutes: int = 120, scenario: str | None = None,
             delays: bool | None = None) -> dict:
    """The matrix's cache key: network (of ``scenario``, default the one in use),
    request, station model and delays (MatrixSpec). Builds nothing."""
    from . import network

    spec = MatrixSpec.for_scenario(departure, max_minutes, scenario, delays)
    return spec.key(network.network_file(scenario).name, len(cells()))


def path_for(s: dict) -> Path:
    key = hashlib.sha256(json.dumps(s, sort_keys=True).encode()).hexdigest()[:16]
    return DIR / key


def as_bytes(minutes: np.ndarray, max_minutes: int) -> np.ndarray:
    """Whole minutes (NaN: not reached) as a matrix holds them."""
    return np.where(np.isnan(minutes) | (minutes >= max_minutes), UNREACHED, minutes).astype(np.uint8)


def reach_curves(minutes: np.ndarray, weights: np.ndarray, M: int) -> np.ndarray:
    """(origins, 2, M): weight w (residents, jobs) within t + 1 min ("< t + 1"),
    from whole-minute times to every grid cell (M = beyond the cap). The numpy
    reference for ``idf_raptor.reach_curves``, which the computations use."""
    out = np.empty((len(minutes), 2, M), np.float32)
    for b in range(0, len(minutes), 64):  # bounded memory
        mb = minutes[b:b + 64]
        key = (np.arange(len(mb))[:, None] * (M + 1) + mb).ravel()
        for w in range(2):
            counts = np.bincount(key, np.tile(weights[w], len(mb)), minlength=len(mb) * (M + 1))
            out[b:b + 64, w] = counts.reshape(len(mb), M + 1)[:, :M].cumsum(1)
    return out


@lru_cache(maxsize=1)
def empty_neighbours() -> np.ndarray:
    """Grid cells with neither residents nor jobs next to (8-neighbourhood) a
    matrix cell: parks, rail yards, fields between houses (74.6k)."""
    g = load_grid()
    ix, iy, _, _ = grid_index()
    lookup = np.full((iy.max() + 3, ix.max() + 3), -1, np.int64)
    lookup[iy + 1, ix + 1] = np.arange(len(g))
    c = cells()
    near = np.unique(np.concatenate([lookup[iy[c] + 1 + dj, ix[c] + 1 + di]
                                     for di in (-1, 0, 1) for dj in (-1, 0, 1)]))
    in_matrix = np.zeros(len(g), bool)
    in_matrix[c] = True
    return near[(near >= 0) & ~in_matrix[np.maximum(near, 0)]]


PETITE_COURONNE = ("75", "92", "93", "94")


@lru_cache(maxsize=1)
def petite_couronne_rest() -> np.ndarray:
    """Cells of Paris and the petite couronne in neither the matrix nor
    ``empty_neighbours()`` (1.1k: Roissy, Orly, Rungis, large parks), so no
    cell there is left without reach values."""
    g = load_grid()
    pc = g["commune"].astype(str).str[:2].isin(PETITE_COURONNE).to_numpy().copy()
    pc[cells()] = False
    pc[empty_neighbours()] = False
    return np.flatnonzero(pc)


RAIL_NEAR_M = 1000  # cells this close to a heavy-rail station are routed (reach curves), not filled


@lru_cache(maxsize=1)
def rail_near() -> np.ndarray:
    """Cells within RAIL_NEAR_M (straight line, cell centre) of a metro, RER or Transilien
    station or a Grand Paris Express 2031 station, and in none of the other sets (1.9k):
    "inside the network" even with nobody living there, so routed rather than filled."""
    from pyproj import Transformer
    from scipy.spatial import cKDTree

    from . import layers, scenarios

    g = load_grid()
    cen = g.geometry.centroid
    st = layers.load_stations()
    rail = st[st["modes"].apply(lambda m: bool({"metro", "rer", "transilien"} & set(m)))].to_crs(g.crs)
    gpe = [f["geometry"]["coordinates"] for f in scenarios.lines_geojson("gpe2031")["features"]
           if f["properties"]["kind"] == "station"]
    gx, gy = Transformer.from_crs(4326, g.crs, always_xy=True).transform([p[0] for p in gpe], [p[1] for p in gpe])
    d, _ = cKDTree(np.c_[np.r_[rail.geometry.x.to_numpy(), gx], np.r_[rail.geometry.y.to_numpy(), gy]]).query(
        np.c_[cen.x.to_numpy(), cen.y.to_numpy()])
    near = d <= RAIL_NEAR_M
    for other in (cells(), empty_neighbours(), petite_couronne_rest()):
        near[other] = False
    return np.flatnonzero(near)


def routed_cells() -> np.ndarray:
    """Every cell with reach curves once complete (the matrix, then extra_reach's sets, in that order)."""
    return np.concatenate([cells(), empty_neighbours(), petite_couronne_rest(), rail_near()])


LISTED = {"rail"}  # sets of cells that follow the timetable, when a matrix can outlive it: written beside their curves


class ExtraReach:
    """Reach curves (no matrix rows) from cells outside the matrix:
    resumable, per chunk. Curves of other cells than ``extra`` (LISTED) aren't read, and are computed again."""

    def __init__(self, mx: "Matrix", name: str, extra: np.ndarray):
        self.mx, self.cells = mx, extra
        k = len(self.cells)
        f = mx.dir / f"reach_{name}.f32"
        self.done_file = mx.dir / f"reach_{name}_done.npy"
        cells_file = mx.dir / f"reach_{name}_cells.npy"
        if name in LISTED and f.exists():
            if cells_file.exists():
                ours = np.array_equal(np.load(cells_file), extra)
            else:  # from before the list (2026-12-29): read as it is, computed again by who can
                ours = mx.readonly and f.stat().st_size == k * 2 * mx.max_minutes * 4
            if not ours and mx.readonly:
                self.reach, self.done = None, np.zeros(k, bool)
                return
            if not ours:
                for old in (self.done_file, cells_file, f):
                    old.unlink(missing_ok=True)
        if name in LISTED and not mx.readonly and not cells_file.exists():
            np.save(cells_file, extra)
        if mx.readonly:  # nothing created: reach is None until computed
            self.reach = np.memmap(f, np.float32, "r", shape=(k, 2, mx.max_minutes)) if f.exists() else None
            self.done = np.load(self.done_file) if self.done_file.exists() and f.exists() else np.zeros(k, bool)
            return
        self.reach = np.memmap(f, np.float32, "r+" if f.exists() else "w+", shape=(k, 2, mx.max_minutes))
        self.done = np.load(self.done_file) if self.done_file.exists() else np.zeros(k, bool)

    def compute(self) -> None:
        import idf_raptor

        self.mx._check_writable()

        from . import matrix_pass, on_foot
        from .isochrones import grid_destinations, travel_time_matrix

        grid = load_grid()
        dest = cells()  # every cell with residents or jobs: the only ones the curves weigh
        weights = np.ascontiguousarray(np.stack([grid["pop"].to_numpy(float), grid["jobs"].to_numpy(float)])[:, dest])
        M = self.mx.max_minutes
        pts = grid_destinations()
        lat, lon = pts.geometry.y.to_numpy()[self.cells], pts.geometry.x.to_numpy()[self.cells]
        todo = np.flatnonzero(~self.done)
        t0 = time.perf_counter()
        b = self.mx._bundle()  # the matrix's rule: from the bundle when it holds what the rows need, else from R5
        for s in range(0, len(todo), CHUNK):
            r = todo[s:s + CHUNK]
            # destinations: the cells with residents or jobs (the reach curves weigh only them)
            if b is not None:
                full = on_foot.rows(b, self.mx.spec.departure, self.cells[r], dest, M)
            else:
                full = as_bytes(travel_time_matrix(list(zip(lat[r], lon[r])), origin_cells=self.cells[r].tolist(),
                                                   destinations=dest, **self.mx.spec.routing(), source="r5"), M)
            self.reach[r] = idf_raptor.reach_curves_u8(full, weights, M, matrix_pass.THREADS)
            self.reach.flush()
            self.done[r] = True
            np.save(self.done_file, self.done)
            el = time.perf_counter() - t0
            log.info("extra reach: %d/%d, %.0f s, ~%.0f s left", s + len(r), len(todo), el,
                     el / (s + len(r)) * (len(todo) - s - len(r)))
        if b is not None:
            b.release_matrix_gpu()


def extra_reach(mx: "Matrix") -> list[ExtraReach]:
    """The reach maps' cells beyond the matrix: empty cells next to a cell with
    residents or jobs (the one-hour city's rule), then the rest of Paris and
    the petite couronne, then the cells near a heavy-rail station (rail_near)."""
    return [ExtraReach(mx, "neighbours", empty_neighbours()), ExtraReach(mx, "petite_couronne", petite_couronne_rest()),
            ExtraReach(mx, "rail", rail_near())]


PACK_ROWS = 64  # rows per compressed block: a row read decompresses ~5 MB
PACK_LEVEL = 4  # zlib: 11x on a real matrix, 7 % more than level 6 in a third of the time (ticket #82)


class PackedRows:
    """A finished matrix, compressed (``Matrix.compact``): blocks of PACK_ROWS rows, the first row as
    is and each next one as its bytewise difference to the previous one (uint8, wrapping: exact),
    zlib. Read like the memory map it replaces: ``m[i]``, ``m[rows]``, ``m[a:b]``, ``m[rows, cols]``,
    ``m[:, cols]`` (one pass over all blocks), ``np.asarray(m)``. Read only."""

    def __init__(self, path: Path, n: int):
        self.path, self.n, self.shape, self.dtype, self.mode = path, n, (n, n), np.dtype(np.uint8), "r"
        self.offsets = np.load(path.with_suffix(".idx.npy"))
        self._cache: dict[int, np.ndarray] = {}
        self._lock = threading.Lock()

    def __len__(self) -> int:
        return self.n

    def block(self, k: int) -> np.ndarray:
        with self._lock:
            hit = self._cache.get(k)
        if hit is not None:
            return hit
        x = self._read(k)
        with self._lock:
            if len(self._cache) >= 8:
                self._cache.pop(next(iter(self._cache)))
            self._cache[k] = x
        return x

    def _read(self, k: int) -> np.ndarray:
        import zlib

        with self.path.open("rb") as f:
            f.seek(int(self.offsets[k]))
            raw = f.read(int(self.offsets[k + 1] - self.offsets[k]))
        rows = min(PACK_ROWS, self.n - k * PACK_ROWS)
        x = np.frombuffer(zlib.decompress(raw), np.uint8).reshape(rows, self.n)
        return np.cumsum(x, axis=0, dtype=np.uint8)  # undo the row differences (wrapping sums)

    def _blocks(self, ks, take):
        """``take(k, block)`` for each block in ``ks``, decompressed on several threads (zlib releases
        the GIL; a few blocks fit the cache, many don't)."""
        from concurrent.futures import ThreadPoolExecutor

        ks = [int(k) for k in ks]
        if len(ks) <= 2:
            for k in ks:
                take(k, self.block(k))
            return
        with ThreadPoolExecutor(8) as pool:
            for k, b in zip(ks, pool.map(self._decompress, ks)):
                take(k, b)

    def _decompress(self, k: int) -> np.ndarray:
        with self._lock:
            hit = self._cache.get(k)
        return hit if hit is not None else self._read(k)

    def _rows(self, rows) -> np.ndarray:
        rows = np.asarray(rows, np.int64)
        out = np.empty((len(rows), self.n), np.uint8)
        blocks = rows // PACK_ROWS

        def take(k, b):
            sel = blocks == k
            out[sel] = b[rows[sel] - k * PACK_ROWS]

        self._blocks(np.unique(blocks), take)
        return out

    def __getitem__(self, key):
        cols = slice(None)
        if isinstance(key, tuple):
            key, cols = key
        if isinstance(key, (int, np.integer)):
            return self._rows([int(key)])[0][cols]
        if isinstance(key, slice):
            rows = np.arange(self.n)[key]
            if key == slice(None) and not (isinstance(cols, slice) and cols == slice(None)):
                # a few columns of every row: block by block, never the whole matrix in memory
                parts = {}
                self._blocks(range(len(self.offsets) - 1), lambda k, b: parts.__setitem__(k, b[:, cols]))
                return np.concatenate([parts[k] for k in sorted(parts)])
        else:
            rows = np.asarray(key)
            if rows.dtype == bool:
                rows = np.flatnonzero(rows)
            if not isinstance(cols, (slice, int, np.integer)):  # two index arrays: paired, as NumPy does
                c = np.asarray(cols)
                r = np.broadcast_to(rows, np.broadcast_shapes(rows.shape, c.shape))
                return self._rows(r.ravel()).reshape(r.shape + (self.n,))[
                    (*np.indices(r.shape), np.broadcast_to(c, r.shape))]
        return self._rows(rows)[:, cols]

    def __array__(self, dtype=None, copy=None):
        x = self._rows(np.arange(self.n))
        return x if dtype is None else x.astype(dtype)

    def flush(self) -> None:
        pass


class RowsAway:
    """The rows of a finished matrix that isn't on this machine: its reach curves are (``Matrix``), so what reads only those
    works. Reading a row says where the matrix can come from."""

    def __init__(self, folder: Path, n: int, scenario: str | None):
        self.shape, self.dtype, self.mode = (n, n), np.dtype(np.uint8), "r"
        name = scenario or "NAME"
        self.why = (f"{folder}: the reach curves of {scenario or 'the network in use'} are here, not its matrix. Copy it from the "
                    f"Mac mini (scripts/mini_rebuild.sh matrix {name}), or delete this folder and compute it again "
                    f"(idf-transit --scenario {name} allpairs)")

    def _raise(self, *_, **__):
        raise FileNotFoundError(self.why)

    __getitem__ = __array__ = __len__ = _raise


def pack(src, dst: Path, workers: int = 8, also=None, together: int = 1) -> None:
    """Write ``src``'s first n rows, n its columns (uint8, read as ``src[a:b]``), as PackedRows blocks to ``dst`` (+ its
    .idx.npy), checking every block decompresses to the original before the file is kept. ``also(a, rows)``: called
    with each block read, from its row a. ``together``: blocks a thread takes one after the other."""
    import zlib
    from concurrent.futures import ThreadPoolExecutor

    n = src.shape[1]

    def one(k):
        x = np.ascontiguousarray(src[k * PACK_ROWS:min((k + 1) * PACK_ROWS, n)])
        if also is not None:
            also(k * PACK_ROWS, x)
        d = np.empty_like(x)
        d[0] = x[0]
        np.subtract(x[1:], x[:-1], out=d[1:])
        c = zlib.compress(d, PACK_LEVEL)
        back = np.frombuffer(zlib.decompress(c), np.uint8).reshape(x.shape)
        # the first row, then each from the one before: the sums a reader makes (PackedRows._read), without making them all
        if not (np.array_equal(back[0], x[0]) and np.array_equal(back[1:] + x[:-1], x[1:])):
            raise RuntimeError(f"block {k} doesn't round-trip")
        return c

    n_blocks = -(-n // PACK_ROWS)
    part = dst.with_name(dst.name + ".part")
    offsets = [0]
    try:
        with part.open("wb") as f, ThreadPoolExecutor(workers) as pool:
            for cs in pool.map(lambda k: [one(i) for i in range(k, min(k + together, n_blocks))], range(0, n_blocks, together)):
                for c in cs:  # in order
                    f.write(c)
                    offsets.append(offsets[-1] + len(c))
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    np.save(dst.with_suffix(".idx.npy"), np.asarray(offsets, np.int64))
    part.rename(dst)


class Matrix:
    """The matrix file with its per-row done mask. ``m`` is the (n, n)
    memmap: read only rows that are done (``ensure`` them first).

    ``Matrix(...)`` opens it for computing (creating the files if needed);
    ``Matrix.open(...)`` for reading only: memory maps in mode "r", nothing is
    created, and a missing matrix raises FileNotFoundError. One whose rows only are missing (left on the machine that computed
    them) opens for its reach curves: ``done`` is then False everywhere, and ``m`` raises when read (``RowsAway``)."""

    def __init__(self, departure: dt.datetime | None = None, max_minutes: int = 120, scenario: str | None = None,
                 *, readonly: bool = False, delays: bool | None = None):
        """``scenario``: another network's matrix (default: the one in use); only
        the network in use can compute rows (``ensure`` checks)."""
        self.departure, self.max_minutes, self.readonly = departure, max_minutes, readonly
        self.scenario = scenario
        from . import config, network

        self.spec = MatrixSpec.for_scenario(departure, max_minutes, scenario, delays)
        s = self.spec.key(network.network_file(scenario).name, len(cells()))
        self.network = s["network"]
        self.dir = path_for(s)
        self.n = n = len(cells())
        f, rf = self.dir / "matrix.u8", self.dir / "reach.f32"
        packed = self.dir / "matrix.u8z"
        # finished, then its rows left on the machine that computed them (scripts/mini_rebuild.sh): the curves are all here
        away = not f.exists() and not packed.exists() and rf.exists() and bool(self._load_done().all())
        if readonly:
            if not f.exists() and not packed.exists() and not away:
                raise FileNotFoundError(f"no all-pairs matrix for {scenario or 'the network in use'} ({self.dir}): "
                                        f"run `idf-transit --scenario {scenario or 'NAME'} allpairs`")
            mode = "r"
        elif away:
            raise FileNotFoundError(RowsAway(self.dir, n, scenario or config.SCENARIO).why)  # not computed again unasked
        else:
            self.dir.mkdir(parents=True, exist_ok=True)
            (self.dir / "settings.json").write_text(json.dumps(s, indent=1))
            mode = "r+" if f.exists() else "w+"
            if packed.exists() and not f.exists() and not self._load_done().all():
                packed.unlink()  # a whole matrix stopped before its last step (_finish): computed again
        # compacted (matrix.u8z, read only: a finished matrix) or plain (memory map, rows written)
        self.m = RowsAway(self.dir, n, scenario or config.SCENARIO) if away else \
            PackedRows(packed, n) if packed.exists() and not f.exists() else np.memmap(f, np.uint8, mode, shape=(n, n))
        self.done = np.zeros(n, bool) if away else self._load_done()
        # reach curves: residents and jobs reachable within each minute, over
        # every grid cell (not only populated ones: 20% of jobs are elsewhere)
        rmode = "r" if readonly else ("r+" if rf.exists() else "w+")
        self.reach = np.memmap(rf, np.float32, rmode, shape=(n, 2, max_minutes)) if rf.exists() or not readonly else None
        rd = self.dir / "reach_done.npy"
        self.reach_done = np.load(rd) if rd.exists() and self.reach is not None else np.zeros(n, bool)
        self._lock = threading.Lock()  # one computation at a time
        self.seconds, self.computed = 0.0, 0

    def store(self) -> Path:
        """A finished matrix as the settings ask for it (``Runtime.pack``): ``compact``, or ``expand``."""
        from .settings import current

        return self.compact() if current().runtime.pack else self.expand()

    def expand(self) -> Path:
        """A finished matrix into matrix.u8: a byte per pair, row after row, n x n. The packed file goes once they are all there."""
        dst = self.dir / "matrix.u8"
        if not isinstance(self.m, PackedRows):
            return dst
        room = shutil.disk_usage(self.dir).free
        if room < self.n * self.n:
            raise RuntimeError(f"{self.dir.name}: {self.n * self.n / 1e9:.1f} GB needed to unpack it, {room / 1e9:.1f} free")
        part = dst.with_name(dst.name + ".part")
        with part.open("wb") as f:
            for a in range(0, self.n, PACK_ROWS):
                f.write(self.m[a:a + PACK_ROWS])
        part.rename(dst)  # read rather than the packed one from here
        for name in ("matrix.u8z", "matrix.idx.npy"):
            (self.dir / name).unlink()
        self.m = np.memmap(dst, np.uint8, "r", shape=(self.n, self.n))
        log.info("matrix %s: %.1f GB, as it is", self.dir.name, self.n * self.n / 1e9)
        return dst

    def compact(self) -> Path:
        """A finished matrix into matrix.u8z (PackedRows, ~12x smaller, checked block by block), then
        the plain file goes. Rows can't be computed into it afterwards (they're all done)."""
        if isinstance(self.m, PackedRows):
            return self.m.path
        if not self.done.all():
            raise RuntimeError(f"{self.dir.name}: {int((~self.done).sum())} rows missing, nothing compacted")
        self.m.flush()
        dst = self.dir / "matrix.u8z"
        t = time.perf_counter()
        pack(self.m, dst)
        raw = self.dir / "matrix.u8"
        size = raw.stat().st_size
        del self.m
        raw.unlink()
        self.m = PackedRows(dst, self.n)
        log.info("matrix %s compacted: %.2f GB -> %.2f GB in %.0f s", self.dir.name, size / 1e9,
                 dst.stat().st_size / 1e9, time.perf_counter() - t)
        return dst

    def _finish(self, curves: np.ndarray, packed: bool = True) -> None:
        """Every row is in matrix.u8z and every curve in ``curves`` (matrix_pass): they replace the plain file. Not
        ``packed``: every row is in the plain file. The rows are marked done last. Stopped before that, the next
        ``Matrix(...)`` starts again from nothing."""
        self.reach[:] = curves
        self.reach.flush()
        if packed:
            del self.m
            (self.dir / "matrix.u8").unlink(missing_ok=True)
        else:
            self.m.flush()
        self.done[:] = self.reach_done[:] = True
        np.save(self.dir / "reach_done.npy", self.reach_done)
        np.save(self.dir / "done_rows.npy", self.done)
        if packed:
            self.m = PackedRows(self.dir / "matrix.u8z", self.n)

    @classmethod
    def open(cls, scenario: str | None = None, departure: dt.datetime | None = None,
             max_minutes: int = 120, delays: bool | None = None) -> "Matrix":
        """A matrix for reading only (see the class docstring)."""
        return cls(departure, max_minutes, scenario, readonly=True, delays=delays)

    def _check_writable(self) -> None:
        """Rows can be computed only in a writable matrix of the network in use."""
        from .network import network_file

        if self.readonly:
            raise RuntimeError(f"{self.dir.name} was opened read-only (Matrix.open): rows are missing, "
                               f"run `idf-transit --scenario {self.scenario or 'NAME'} allpairs`")
        if network_file().name != self.network:
            raise RuntimeError(f"matrix of {self.network}, but the network in use is {network_file().name}: "
                               f"rows would be computed on the wrong network (select it with --scenario)")

    def _load_done(self) -> np.ndarray:
        rows = self.dir / "done_rows.npy"
        if rows.exists():
            return np.load(rows)
        done = np.zeros(self.n, bool)
        chunks = self.dir / "done.npy"  # older format: one flag per CHUNK rows
        if chunks.exists():
            done[:] = np.repeat(np.load(chunks), CHUNK)[:self.n]
        return done

    def _bundle(self):
        """The network's bundle, when it can compute these rows: cells by stop medians and the request the bundle
        was written for (its trip and walking limits, window, percentile, walking speed). None otherwise: the rows
        then come from R5's network (the JVM path, ``isochrones.travel_time_matrix``), the R5 identity harness."""
        from . import as_run, bundle, config
        from .config import WALK_SPEED_KMH

        spec, m = self.spec, self.spec.model
        if m.cells != "stops":
            return None
        b = self.__dict__.get("_bundle_obj")
        if b is None:
            b = bundle.Bundle(bundle.ensure_in_subprocess(config.SCENARIO))
            b = self._bundle_obj = as_run.bundle(b) if spec.delays else b
        s = b.s
        same = (spec.max_minutes == s["max_trip_min"] and spec.window_min == s["window_min"]
                and float(spec.percentile) in s["percentiles"] and len(s["percentiles"]) == 1
                and min(m.max_walk_min, spec.max_minutes) == s["max_walk_min"] and m.walk_kmh == WALK_SPEED_KMH)
        return b if same else None

    def ensure(self, rows, reach: bool = False) -> None:
        """Compute the rows (matrix indices) not done yet; with ``reach``, also
        those whose reach curves are missing (each computation fills both). From the network's bundle (no JVM)
        when it holds what the rows need (``_bundle``), else from R5's network."""
        import idf_raptor

        from . import matrix_pass, on_foot
        from .isochrones import grid_destinations, travel_time_matrix

        with self._lock:
            todo = np.unique(np.asarray(rows, np.int64))
            todo = todo[~self.done[todo] | (reach & ~self.reach_done[todo])]
            if len(todo) == 0:
                return
            self._check_writable()
            c = cells()
            grid = load_grid()
            # destinations: the cells with residents or jobs, i.e. the matrix's columns (c), which are all
            # the reach curves weigh: the other cells are never computed
            weights = np.ascontiguousarray(np.stack([grid["pop"].to_numpy(float), grid["jobs"].to_numpy(float)])[:, c])
            M = self.max_minutes
            pts = grid_destinations()
            lat, lon = pts.geometry.y.to_numpy()[c], pts.geometry.x.to_numpy()[c]
            t0 = time.perf_counter()
            b = self._bundle()
            if b is None and self.spec.delays:
                raise RuntimeError("rows with the delays (as_run.py) come from the network's bundle only")
            log.info("matrix rows from %s", "the bundle" if b is not None else "R5's network (JVM)")
            for s in range(0, len(todo), CHUNK):
                r = todo[s:s + CHUNK]
                if b is not None:
                    full = on_foot.rows(b, self.spec.departure, c[r], c, M)
                else:
                    full = as_bytes(travel_time_matrix(list(zip(lat[r], lon[r])), origin_cells=c[r].tolist(), destinations=c,
                                                       **self.spec.routing(), source="r5"), M)
                self.m[r] = full  # already the matrix's columns
                self.reach[r] = idf_raptor.reach_curves_u8(full, weights, M, matrix_pass.THREADS)
                self.m.flush()
                self.reach.flush()
                self.done[r] = True
                self.reach_done[r] = True
                np.save(self.dir / "done_rows.npy", self.done)
                np.save(self.dir / "reach_done.npy", self.reach_done)
                el = time.perf_counter() - t0
                log.info("rows: %d/%d computed, %.0f s, ~%.0f s left (%d of %d rows done overall)",
                         s + len(r), len(todo), el, el / (s + len(r)) * (len(todo) - s - len(r)),
                         self.done.sum(), self.n)
            if b is not None:
                b.release_matrix_gpu()
            self.seconds += time.perf_counter() - t0
            self.computed += len(todo)


def compute(departure: dt.datetime | None = None, max_minutes: int = 120, workers: int | None = None) -> Path:
    """Every row and reach curve, and the extra cells' reach curves. By the backward pass (matrix_pass) when enough are
    missing for it to be faster, else, or when it can't, by the search from each origin (resumable). The same bytes.
    ``workers``: threads, for this matrix only (default: settings.Runtime.workers). From Python on a Mac with little memory, start
    it with MallocLargeCache=0, as the commands do (cli.lean_memory)."""
    from . import matrix_pass
    from .settings import activate, current

    if workers is not None:
        before = current().runtime.workers
        activate(workers=workers)
        try:
            return compute(departure, max_minutes)
        finally:
            activate(workers=before)
    mx = Matrix(departure, max_minutes)
    extras = extra_reach(mx)
    missing = int((~(mx.done & mx.reach_done)).sum()) + sum(int((~e.done).sum()) for e in extras)
    if current().runtime.matrices == "pass" and missing >= matrix_pass.WORTH and matrix_pass.compute(mx, extras):
        mx.store()  # a matrix already there may be stored the other way
        return mx.dir
    mx.ensure(np.arange(mx.n), reach=True)
    for extra in extras:
        extra.compute()
    mx.store()
    return mx.dir


def load(departure: dt.datetime | None = None, max_minutes: int = 120) -> np.ndarray:
    """The complete matrix, memory-mapped read-only."""
    mx = Matrix.open(None, departure, max_minutes)
    if not mx.done.all():
        raise RuntimeError(f"all-pairs matrix incomplete ({mx.done.sum()}/{mx.n} rows): run compute()")
    return mx.m
