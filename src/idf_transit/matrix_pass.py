"""Every row of a matrix and every reach curve at once, by one backward pass over the timetable (ticket #82).

``allpairs.Matrix.ensure`` searches from each origin (``Bundle.matrix_rows``, R5's algorithm). Here the timetable is read
once per block of 256 destinations, for all the origins together (rust/idf_raptor/src/backward.rs, where the method and
why its minutes are the search's are written). The minutes are the same, byte for byte:

- The pass lists the pairs where its minute may be too low (the limit on rides, a trip overtaken by a later one). The
  search computes them again: from their origins, to the destinations in doubt from any origin (1 in 30).
- What the pass does not cover (backward.rs) is refused: ``compute`` returns False and allpairs uses the search.
- Every matrix is checked while it is written: what is searched again, and the whole rows of ``SAMPLE`` origins drawn at
  random, have to equal the pass's on every pair not in doubt. One pair that differs: nothing is kept, and allpairs uses
  the search.
- Trips entirely on foot come last (on_foot.py, ticket #88), on the finished rows: the pass and the search are compared
  before them. The step has its own check on ``WALKED`` origins drawn at random.

``IDF_MATRICES=search`` (settings.Runtime.matrices) computes everything by the search: the reference to compare with.
"""

from __future__ import annotations

import logging
import os
import shutil
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import NamedTuple

import numpy as np

log = logging.getLogger(__name__)

THREADS = 4  # for ``rows``, a few cells to a few others. A whole matrix takes settings.Runtime.workers
SAMPLE = 1000  # origins drawn at random and searched too, to every destination, as a check
WALKED = 64  # origins drawn at random and walked from to the end, to every cell: the check of on_foot.py
WORTH = 20_000  # origins to compute from which the pass takes less time than the search
SLICE = 24  # blocks between two progress lines
TOGETHER = 1024  # rows read at once from the pass's file (80 MB per thread), in pieces of 256 KB


class Mismatch(RuntimeError):
    """The pass and the search differ on a pair that was not in doubt."""


class NotCovered(RuntimeError):
    """What backward.rs refuses."""


class Searched(NamedTuple):
    """What the search computed: ``minutes[i, j]`` from origin ``origins[i]`` to column ``columns[j]``, both ascending."""

    origins: np.ndarray
    columns: np.ndarray
    minutes: np.ndarray


class Rows:
    """Origins' rows (minutes to the matrix's columns, uint8) from what the pass and the search wrote: ``rows[a:b]``.
    What was searched replaces the pass's, once compared with it."""

    last = None  # a last step on rows read, once compared: a function of them and a (on_foot.checked)

    def __init__(self, passed, n_origins: int, order: np.ndarray, doubt: np.ndarray, searched: list[Searched], block: int):
        self.passed, self.searched, self.doubt = passed.fileno(), searched, doubt
        self.n_origins, self.n, self.block = n_origins, len(order), block
        self.shape = (n_origins, self.n)
        self.where = np.empty(self.n, np.int64)  # a column's place in the pass's order
        self.where[order] = np.arange(self.n)
        self.changed: list[int] = []  # pairs the search put right, per read
        self.held = threading.local()  # per thread, the rows it last read from the file, and the first one's number

    def _raw(self, a: int, z: int) -> np.ndarray:
        """The pass's rows a to z, by its blocks. The file has a row in 312 pieces of 256 bytes, far apart: so a thread
        reads ``TOGETHER`` rows at once, and those it asks for next come from there."""
        first, raw = getattr(self.held, "rows", (0, np.empty((0, 0, 0), np.uint8)))
        if not first <= a <= z <= first + raw.shape[1]:
            first, m = a, max(z - a, min(TOGETHER, self.n_origins - a))
            raw = np.empty((-(-self.n // self.block), m, self.block), np.uint8)
            for b in range(len(raw)):
                _read(self.passed, raw[b], (b * self.n_origins + a) * self.block)
            self.held.rows = first, raw
        return raw[:, a - first:z - first]

    def __getitem__(self, rows: slice) -> np.ndarray:
        a, z, step = rows.indices(self.n_origins)
        assert step == 1
        raw = self._raw(a, z)
        # by columns, then turned back: np.take leaves Python's lock, and the rows come out one after the other in memory
        out = np.ascontiguousarray(raw.transpose(0, 2, 1).reshape(-1, z - a).take(self.where, axis=0).T)
        o, p = self.doubt[slice(*np.searchsorted(self.doubt[:, 0], [a, z]))].T
        for s in self.searched:
            i, j = np.searchsorted(s.origins, [a, z])
            if j == i or len(s.columns) == 0:
                continue
            here, at = s.minutes[i:j], np.ix_(s.origins[i:j] - a, s.columns)
            was = out[at]
            differ = here != was
            sure = differ.copy()
            x, y = np.searchsorted(s.origins[i:j], o), np.searchsorted(s.columns, p)
            has = (s.origins[i:j].take(x, mode="clip") == o) & (s.columns.take(y, mode="clip") == p)
            sure[x[has], y[has]] = False
            if (wrong := sure | (here < was)).any():
                x, y = np.argwhere(wrong)[0]
                raise Mismatch(f"origin {s.origins[i + x]}, column {s.columns[y]}: {was[x, y]} by the pass, {here[x, y]} by "
                               f"the search ({int(wrong.sum())} pairs of {j - i} origins)")
            self.changed.append(int(differ.sum()))
            out[at] = here
        return out if self.last is None else self.last(out, a)


def _read(fd: int, into: np.ndarray, at: int) -> None:
    view = memoryview(into).cast("B")
    while len(view):
        n = os.preadv(fd, [view], at)
        if n == 0:
            raise OSError("a matrix's temporary file is shorter than written")
        view, at = view[n:], at + n


def room(origins: int, n: int, plain: int = 0) -> int:
    """Bytes of disk a run takes at most, temporary files included: the pass's rows, the equivalent of 30,000 searched (under
    500 on ``gpe2031``), the packed matrix, or its ``plain`` rows."""
    return (origins + 30_000 + plain) * n + 2 * 10**9


def compute(mx, extras: list) -> bool:
    """Every row and curve of ``mx`` (allpairs.Matrix) not complete, and of ``extras`` (allpairs.ExtraReach), written as
    allpairs writes them, the matrix packed unless the settings say not to. False when the pass can't (the reason is logged): nothing is changed then."""
    from .allpairs import PackedRows
    from .settings import current

    b = mx._bundle()
    if b is None:
        log.info("matrix by the search: the network's bundle can't compute it")
        return False
    mx._check_writable()
    whole = not (mx.done.all() and mx.reach_done.all())
    if whole and isinstance(mx.m, PackedRows):
        raise RuntimeError(f"{mx.dir.name}: packed, but not complete")
    sets = [e for e in extras if not e.done.all()]
    need = room(mx.n * whole + sum(len(e.cells) for e in sets), mx.n, 0 if current().runtime.pack else mx.n * whole)
    if (free := shutil.disk_usage(mx.dir).free) < need:
        log.warning("matrix by the search: %.0f GB free on the disk, the backward pass needs %.0f", free / 1e9, need / 1e9)
        return False
    t0 = time.perf_counter()
    try:
        with tempfile.TemporaryFile(dir=mx.dir) as passed, tempfile.TemporaryFile(dir=mx.dir) as searched, \
                tempfile.TemporaryFile(dir=mx.dir) as checked:
            _compute(mx, whole, sets, b, passed, searched, checked)
    except NotCovered as e:
        log.warning("matrix by the search: %s", e)
        return False
    except Mismatch as e:
        log.error("THE BACKWARD PASS IS WRONG on %s, nothing of it is kept, the search computes the matrix: %s", mx.dir.name, e)
        return False
    finally:
        b.release_matrix_gpu()
    mx.seconds += time.perf_counter() - t0
    mx.computed += mx.n * whole
    return True


class _Laps:
    """Seconds per step, for the log."""

    def __init__(self):
        self.t, self.laps = time.perf_counter(), []

    def __call__(self, name: str) -> None:
        now = time.perf_counter()
        self.laps.append(f"{name} {now - self.t:.0f} s")
        self.t = now

    def __str__(self) -> str:
        return ", ".join(self.laps)


def run(b, departure, percentile: float, origins: np.ndarray, dest: np.ndarray, out, threads: int = THREADS,
        blocks=None, by_cell: bool = True) -> tuple[np.ndarray, np.ndarray]:
    """The pass from the grid cells ``origins`` to ``dest`` on bundle ``b``, its minutes written to the open file ``out``
    (``Rows`` reads them). Returned: the order of the destinations there, and the pairs in doubt (rank in origins, rank in
    dest), sorted. ``blocks``: only these of its blocks (a check on a sample). ``by_cell``: ``Bundle.matrix_rows``'.
    NotCovered when it can't."""
    import idf_raptor

    order, s = _together(dest), b.s
    transit = b.transit(departure.date())
    request = b._request(departure)
    try:
        p = idf_raptor.Backward(transit, **request, egress_limit_s=s["max_walk_min"] * 60, egress_mm_per_s=b.walk_mm)
        access = b.cell_access(origins) if by_cell else b.centre_access(origins, threads)
        og = p.origins(*access, *b.cell_walks(origins, dest[order], threads), _together(origins), threads)
    except ValueError as e:
        raise NotCovered(str(e)) from e
    egress = b._matrix_egress(dest[order], transit)
    blocks = list(range(-(-len(dest) // p.BLOCK))) if blocks is None else [int(k) for k in blocks]
    log.info("backward pass: %d origins, %d blocks of destinations, %d threads", len(origins), len(blocks), threads)
    minutes = (request["to_time"] - request["from_time"]) // 60
    rank = int(np.ceil(percentile / 100 * minutes) - 1)  # propagation.rs, percentile_index
    doubt, took = [], {}
    t = time.perf_counter()
    for k in range(0, len(blocks), SLICE):
        pairs, counts = p.run(egress, og, blocks[k:k + SLICE], rank, out.fileno(), threads)
        doubt.append(pairs)
        took = {c: took.get(c, 0) + v for c, v in counts.items()}
        did, el = min(k + SLICE, len(blocks)), time.perf_counter() - t
        log.info("backward pass: %d/%d blocks, %.0f s, ~%.0f s left", did, len(blocks), el, el / did * (len(blocks) - did))
    log.info("backward pass: %s", ", ".join(f"{c} {v:.0f}" for c, v in took.items()))
    doubt = np.concatenate(doubt)
    doubt[:, 1] = order[doubt[:, 1]]
    return order, doubt[np.lexsort((doubt[:, 1], doubt[:, 0]))]


def _together(cells: np.ndarray) -> np.ndarray:
    """An order of ``cells`` that keeps neighbours together (Z-order): their labels are alike, and still in the
    processor's caches from one origin to the next (a third less time, ticket #82)."""
    from .bundle import _gpu_order
    from .engine import _sub_order

    return _sub_order(_gpu_order(), cells).astype(np.int64)


def search(b, departure, origins: np.ndarray, dest: np.ndarray, max_minutes: int, by_cell: bool = True) -> np.ndarray:
    """The search's rows, as the matrix's bytes."""
    from .allpairs import as_bytes

    return as_bytes(b.matrix_rows(origins, dest, departure, by_cell=by_cell), max_minutes)


def _searched(b, departure, cells: np.ndarray, dest: np.ndarray, origins: np.ndarray, columns: np.ndarray, max_minutes: int, file,
              by_cell: bool = True) -> Searched:
    """The search from ``cells[origins]`` to ``dest[columns]``, its minutes in the open file ``file``."""
    from .allpairs import CHUNK

    if len(origins) == 0 or len(columns) == 0:
        return Searched(origins, columns, np.zeros((len(origins), len(columns)), np.uint8))
    out = np.memmap(file, np.uint8, "w+", shape=(len(origins), len(columns)))
    for k in range(0, len(origins), CHUNK):
        out[k:k + CHUNK] = search(b, departure, cells[origins[k:k + CHUNK]], dest[columns], max_minutes, by_cell)
        log.info("search: %d/%d origins, %d destinations", min(k + CHUNK, len(origins)), len(origins), len(columns))
    return Searched(origins, columns, out)


def rows(b, departure, origins: np.ndarray, dest: np.ndarray, by_cell: bool = True,
         threads: int = THREADS) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """A few origins' rows by the production path, to set beside another engine's (R5's own on a bundle of cell centres,
    ``by_cell=False``): as a whole matrix holds them (bytes, the pairs in doubt searched), the pass's own before that, and
    the pairs in doubt (rank in origins, rank in dest). Mismatch as for a whole matrix."""
    import idf_raptor

    percentile, M = b.s["percentiles"][0], b.s["max_trip_min"]
    with tempfile.TemporaryFile() as passed, tempfile.TemporaryFile() as file:
        order, doubt = run(b, departure, percentile, origins, dest, passed, threads, by_cell=by_cell)
        again = _searched(b, departure, origins, dest, *map(np.unique, doubt.T), M, file, by_cell)

        def read(doubt, searched):
            r = Rows(passed, len(origins), order, doubt, searched, idf_raptor.Backward.BLOCK)
            return np.concatenate([r[a:a + 64] for a in range(0, len(origins), 64)])

        return read(doubt, [again]), read(doubt[:0], []), doubt


def _weights(cells: np.ndarray) -> np.ndarray:
    """The residents and jobs of ``cells``, (2, cells): what the reach curves add up."""
    from .census import load_grid

    grid = load_grid()
    return np.ascontiguousarray(np.stack([grid["pop"].to_numpy(float), grid["jobs"].to_numpy(float)])[:, cells])


def _compute(mx, whole: bool, sets: list, b, passed, searched, checked) -> None:
    import idf_raptor

    from . import on_foot
    from .allpairs import PACK_ROWS, cells, pack
    from .settings import current

    threads = current().runtime.workers
    dest, M = cells(), mx.max_minutes
    origins = np.concatenate([dest] * whole + [e.cells for e in sets])
    lap = _Laps()
    order, doubt = run(b, mx.spec.departure, mx.spec.percentile, origins, dest, passed, threads)
    lap("pass")

    aside, columns = map(np.unique, doubt.T)
    sample = np.sort(np.random.default_rng().choice(len(origins), min(SAMPLE, len(origins)), replace=False))
    log.info("%d pairs in doubt: %d origins by the search, to %d destinations. %d origins as a check, to all", len(doubt), len(aside),
             len(columns), len(sample))
    found = [_searched(b, mx.spec.departure, origins, dest, o, c, M, f)
             for o, c, f in ((aside, columns, searched), (sample, np.arange(len(dest)), checked))]
    b.release_matrix_gpu()
    lap("search")

    weights = _weights(dest)
    rows = Rows(passed, len(origins), order, doubt, found, idf_raptor.Backward.BLOCK)
    rows.last = on_foot.checked(b, origins, dest, WALKED)
    curves = np.empty((len(origins), 2, M), np.float32)

    def curve(a: int, x: np.ndarray) -> None:
        curves[a:a + len(x)] = idf_raptor.reach_curves_u8(x, weights, M, 1)

    def only_curves(a: int) -> None:
        for i in range(a, min(a + TOGETHER, len(origins)), PACK_ROWS):
            curve(i, rows[i:i + PACK_ROWS])

    # every row is read once and checked by Rows (Mismatch) before a file of the matrix changes: pack keeps its own last
    start = mx.n * whole
    with ThreadPoolExecutor(threads) as pool:
        list(pool.map(only_curves, range(start, len(origins), TOGETHER)))
    packed = current().runtime.pack
    if whole and packed:
        pack(rows, mx.dir / "matrix.u8z", threads, also=curve, together=TOGETHER // PACK_ROWS)
    elif whole:
        def plain(a: int) -> None:
            for i in range(a, min(a + TOGETHER, mx.n), PACK_ROWS):
                x = rows[i:min(i + PACK_ROWS, mx.n)]
                mx.m[i:i + len(x)] = x
                curve(i, x)

        with ThreadPoolExecutor(threads) as pool:
            list(pool.map(plain, range(0, mx.n, TOGETHER)))
    lap("rows and curves")
    at = start
    for e in sets:
        e.reach[:] = curves[at:at + len(e.cells)]
        e.reach.flush()
        e.done[:] = True
        np.save(e.done_file, e.done)
        at += len(e.cells)
    if whole:
        mx._finish(curves[:mx.n], packed)
    lap("files")
    log.info("matrix %s by the backward pass: %s. %d pairs of %d put right by the search", mx.dir.name, lap, sum(rows.changed),
             len(origins) * len(dest))
