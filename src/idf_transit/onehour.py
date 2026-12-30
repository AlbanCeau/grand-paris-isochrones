"""The one-hour city: the most populated set of cells that are all within an
hour of each other, both ways (a maximum-weight clique; see tickets/0002).

Cells i and j are compatible when t(i, j) < T and t(j, i) < T (T = 60 min,
"within T" as everywhere else in the project). Every clique containing a seed
cell lies inside the seed's mutual T-minute isochrone, so a search works on
that candidate set only:

1. ``peel``: start from all candidates, repeatedly drop the cell with the
   smallest population per unit of conflicting population, until no
   conflicts remain;
2. ``grow``: start from the seed's mutual T/2 ball (made feasible by
   peeling), add the most populated compatible cell, repeatedly;
3. ``improve``: local search from either result. It adds compatible cells,
   swaps in an outside cell whose conflicts hold fewer residents (1-for-1 and
   2-for-1), and kicks the set out of local optima by forcing in a cell and
   barring the members it pushed out (tabu) for a while.

Who conflicts with whom is read from the matrix once for all the seeds, and kept
as one bit a pair (idf_raptor's city.rs: ~55k x 55k cells at 90 min, ~0.4 GB).
"""

from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import idf_raptor
import numpy as np

log = logging.getLogger(__name__)

T = 60
THREADS = 4  # the power budget (CONTRIBUTING.md)
READ = 64  # matrix rows read at a time: a block of a compressed matrix (allpairs.PACK_ROWS)


def hub_cells(cx: np.ndarray, cy: np.ndarray) -> dict[int, str]:
    """Matrix index -> name of the rail hubs (stations of 3 lines or more): the cell nearest each (grid CRS
    centroids ``cx``, ``cy``), the first name kept where two share a cell."""
    from . import layers
    from .config import CRS_GRID

    st = layers.load_stations().to_crs(CRS_GRID)
    hubs = st[st["lines"].apply(len) >= 3]
    out: dict[int, str] = {}
    for name, g in zip(hubs.name, hubs.geometry):
        out.setdefault(int(np.argmin(np.hypot(cx - g.x, cy - g.y))), name)
    return out


def mutual_reach(m: np.ndarray, pop: np.ndarray, t: int = T, chunk: int = 512) -> np.ndarray:
    """Residents compatible with each cell (both ways within t), every cell."""
    out = np.empty(len(m))
    for s in range(0, len(m), chunk):
        r = slice(s, s + chunk)
        ok = (m[r] < t) & (m[:, r].T < t)
        out[r] = ok.astype(np.float32) @ pop.astype(np.float32)
    return out


def read_conflicts(m: np.ndarray, cells: np.ndarray, t: int, also=None) -> np.ndarray:
    """Which of ``cells`` (matrix indices, ascending) are not within t of each other, both ways: a bit matrix (city.rs).
    Each of their rows is read once: ``also(a, rows)`` gets them too, from the a-th cell on, in any order."""
    bits = np.empty((len(cells), -(-len(cells) // 64)), np.uint64)
    cols = cells.astype(np.uint32)
    starts = np.flatnonzero(np.diff(cells // READ, prepend=-1))

    def read(a, z):
        rows = np.ascontiguousarray(m[cells[a:z]])
        bits[a:z] = idf_raptor.city_within(rows, cols, t)
        if also is not None:
            also(a, rows)

    with ThreadPoolExecutor(THREADS) as pool:
        list(pool.map(read, starts, [*starts[1:], len(cells)]))
    idf_raptor.city_conflicts(bits)
    return bits


@dataclass
class Problem:
    """A seed's search. Sets of cells are masks over ``cells``, which several seeds share."""

    cells: np.ndarray  # matrix indices
    pop: np.ndarray  # their residents
    bits: np.ndarray  # their conflicts (read_conflicts), none of a cell with itself
    cand: np.ndarray  # the seed's candidates: the cells within t of it, both ways
    ball: np.ndarray  # those within t // 2
    t: int = T

    @classmethod
    def of_seeds(cls, m: np.ndarray, pop: np.ndarray, seeds, t: int = T, ensure=None) -> list[Problem]:
        """The problem of each seed. Reads only the rows of the seeds and of the cells they reach within t (``ensure``: a
        callback that computes rows, e.g. ``allpairs.Matrix.ensure``), once each."""
        if ensure:
            ensure(seeds)
        out = np.stack([m[s] for s in seeds])
        cells = np.flatnonzero((out < t).any(0))
        if ensure:
            ensure(cells)
        out, back = out[:, cells], np.empty((len(seeds), len(cells)), np.uint8)

        def to_seeds(a, rows):
            back[:, a:a + len(rows)] = rows[:, seeds].T

        bits = read_conflicts(m, cells, t, to_seeds)
        worst, people = np.maximum(out, back), pop[cells].astype(np.float64)
        return [cls(cells, people, bits, w < t, w < t // 2, t) for w in worst]

    @classmethod
    def around(cls, m: np.ndarray, pop: np.ndarray, seed: int, t: int = T, ensure=None) -> Problem:
        return cls.of_seeds(m, pop, [seed], t, ensure)[0]

    def population(self, sel: np.ndarray) -> float:
        return float(self.pop[sel].sum())

    def conflicts(self, j: int) -> np.ndarray:
        """The mask of the cells j conflicts with."""
        return np.unpackbits(self.bits[j].view(np.uint8), count=len(self.pop), bitorder="little").view(bool)

    def weigh(self, weights: np.ndarray, rows: np.ndarray) -> np.ndarray:
        """For every cell of the mask ``rows``, the sum of ``weights`` over the cells it conflicts with (0 for the others)."""
        return idf_raptor.city_weigh(self.bits, weights.astype(np.float64), rows, THREADS)

    def feasible(self, sel: np.ndarray) -> bool:
        return not self.weigh(sel, sel).any()


def peel(p: Problem, sel: np.ndarray | None = None) -> np.ndarray:
    """Greedy removal, from the candidates or from ``sel``, until no conflicts remain: each time, the cell with the
    fewest residents per resident of the set it conflicts with."""
    sel = (p.cand if sel is None else sel).copy()
    sel[idf_raptor.city_peel(p.bits, p.pop, p.weigh(np.where(sel, p.pop, 0.0), sel))] = False
    return sel


@dataclass
class State:
    """A feasible set, the candidates out of it and, for each, how many
    members it conflicts with and the sum of their indices (which names the
    member when there is exactly one)."""

    p: Problem
    sel: np.ndarray
    out: np.ndarray = field(init=False)
    cnt: np.ndarray = field(init=False)
    idsum: np.ndarray = field(init=False)
    people: float = field(init=False)  # its residents

    def __post_init__(self):
        self.out = self.p.cand & ~self.sel
        self.cnt = self.p.weigh(self.sel, self.p.cand).astype(np.int32)
        self.idsum = self.p.weigh(np.where(self.sel, np.arange(len(self.sel)), 0), self.p.cand).astype(np.int64)
        self.people = self.p.population(self.sel)

    def add(self, j: int):
        self.sel[j], self.out[j] = True, False
        self.people += self.p.pop[j]
        row = self.p.conflicts(j)
        self.cnt += row
        self.idsum += row * j

    def remove(self, i: int):
        self.sel[i], self.out[i] = False, True
        self.people -= self.p.pop[i]
        row = self.p.conflicts(i)
        self.cnt -= row
        self.idsum -= row * i

    def members_in_conflict(self, j: int) -> np.ndarray:
        return np.flatnonzero(self.p.conflicts(j) & self.sel)


def allowed(outside: np.ndarray, tabu: np.ndarray, it: int) -> np.ndarray:
    """The indices of the mask ``outside`` that are not barred at iteration ``it``."""
    idx = np.flatnonzero(outside)
    return idx[tabu[idx] <= it]


def fill(s: State, tabu: np.ndarray, it: int = 0) -> None:
    """Add the most populated compatible cell, until none is left."""
    free = allowed(s.out & (s.cnt == 0), tabu, it)
    while len(free):
        s.add(free[np.argmax(s.p.pop[free])])
        free = free[s.out[free] & (s.cnt[free] == 0)]  # an addition frees nobody


def best_swap(s: State, tabu: np.ndarray, it: int, top: int = 300) -> tuple[float, int, np.ndarray] | None:
    """Best improving swap: an outside cell in for its 1 or 2 conflicting members."""
    pop = s.p.pop
    best = None
    one = allowed(s.out & (s.cnt == 1), tabu, it)
    if len(one):
        gain = pop[one] - pop[s.idsum[one]]
        k = np.argmax(gain)
        if gain[k] > 0:
            best = (float(gain[k]), int(one[k]), s.idsum[one[k]:one[k] + 1].astype(np.int64))
    two = allowed(s.out & (s.cnt == 2), tabu, it)
    for j in two[np.argsort(-pop[two])[:top]]:
        if pop[j] <= (best[0] if best else 0):
            break  # no cell from here on can gain more
        mem = s.members_in_conflict(j)
        gain = pop[j] - pop[mem].sum()
        if gain > 0 and (best is None or gain > best[0]):
            best = (float(gain), int(j), mem)
    return best


def improve(p: Problem, sel: np.ndarray, seconds: float = 60, tenure: int = 15, kick_max: int = 3,
            stall: int = 400, rng: np.random.Generator | None = None) -> np.ndarray:
    """Local search with swaps, tabu and kicks; returns the best feasible set seen."""
    rng = rng or np.random.default_rng(0)
    s = State(p, sel.copy())
    tabu = np.zeros(len(p.pop), np.int64)  # iteration until which a cell may not re-enter
    fill(s, tabu)
    best, best_pop = s.sel.copy(), s.people
    t0, it, since = time.perf_counter(), 0, 0
    while time.perf_counter() - t0 < seconds and since < stall:
        it += 1
        mv = best_swap(s, tabu, it)
        if mv is not None:
            _, j, mem = mv
            for i in mem:
                s.remove(int(i))
                tabu[i] = it + tenure
            s.add(j)
        else:  # kick: force in an outside cell with few conflicts, weighted by residents
            out = allowed(s.out & (s.cnt >= 1) & (s.cnt <= kick_max), tabu, it)
            if len(out) == 0:
                out = allowed(s.out, tabu, it)
            if len(out) == 0:  # everything outside is barred: lift the bars
                tabu[:] = 0
                continue
            w = (p.pop[out] + 1e-3) / np.maximum(s.cnt[out], 1)  # jobs-only cells: tiny weight
            j = int(rng.choice(out, p=w / w.sum()))
            for i in s.members_in_conflict(j):
                s.remove(int(i))
                tabu[i] = it + tenure + int(rng.integers(0, tenure))
            s.add(j)
        fill(s, tabu, it)
        if s.people > best_pop + 0.5:
            best, best_pop, since = s.sel.copy(), s.people, 0
        else:
            since += 1
    log.info("improve: %d iterations in %.0f s, best %.0f", it, time.perf_counter() - t0, best_pop)
    return best


def near_misses(m: np.ndarray, p: Problem, sel: np.ndarray, all_pop: np.ndarray,
                among: np.ndarray | None = None) -> dict:
    """Cells outside the set: how many minutes short (worst pair, either way)
    and how many residents of the set they're incompatible with. ``among``:
    the cells to consider, the set's included (their rows must be computed;
    default all); others get -1."""
    among = np.arange(len(m)) if among is None else np.asarray(among)
    mem = p.cells[sel]
    inside = np.isin(among, mem)
    assert inside.sum() == len(mem)
    to, back = np.empty(len(among), np.uint8), []  # the worst time to a member, and from one (a part of the members each)

    def worst(a, rows):
        to[a:a + len(rows)] = rows[:, mem].max(1)
        if (here := inside[a:a + len(rows)]).any():
            back.append(rows[here].max(0)[among])

    bits = read_conflicts(m, among, p.t, worst)
    lost = idf_raptor.city_weigh(bits, np.where(inside, all_pop[among], 0.0), ~inside, THREADS)
    short, conf = np.full(len(m), -1, np.int32), np.full(len(m), np.nan)
    short[among], conf[among] = np.maximum(to, np.max(back, axis=0)).astype(np.int32) - (p.t - 1), lost
    short[mem], conf[mem] = 0, 0
    return {"minutes_short": short, "conflicting_residents": conf}
