"""Trips made entirely on foot, without the 30-minute limit of the walks around transit (ticket #88).

``all_the_way`` is a last step on finished minutes, from many origins (rust/idf_raptor/src/on_foot.rs: why it can come
last, and which walks it skips). It is separate on purpose: ``Bundle.matrix_rows``, the backward pass and the comparisons
with stock R5 give the minutes before it. ``searched``: the same minutes without skipping anything. The map's clicks take
it too: ``click``, ``tile`` (the finer map), ``to_cell`` (a journey), as the browser's engine does (wasm.rs ``on_foot``).
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import numpy as np

RULE = "whole trip"  # in the matrices' key (allpairs.MatrixSpec): a trip on foot is limited as any trip. "" before 2026-12-25

_LOCK = threading.Lock()


def all_the_way(b, minutes: np.ndarray, origins: np.ndarray, cells: np.ndarray) -> np.ndarray:
    """``minutes`` (uint8, a row per origin, a column per cell, 255 not reached) with the walk all the way where it takes
    fewer. ``origins`` and ``cells``: the grid's (``load_grid`` indices), walked from and to at their centres. On bundle
    ``b``. The array given is changed when it can be written, and returned. One core a call, from any number of threads."""
    lat, lon = b.centres()
    at = np.asarray(origins, np.int64)
    return from_points(b, minutes, lat[at], lon[at], cells)


def from_points(b, minutes: np.ndarray, lat: np.ndarray, lon: np.ndarray, cells: np.ndarray) -> np.ndarray:
    """``all_the_way`` from any points."""
    rows = np.require(minutes, np.uint8, ["C", "W"])
    _places(b, cells).faster_on_foot(np.ascontiguousarray(lat), np.ascontiguousarray(lon), rows)
    return rows


def searched(b, minutes: np.ndarray, origins: np.ndarray, cells: np.ndarray, threads: int = 1) -> np.ndarray:
    """What ``all_the_way`` has to give, the long way: a walk searched to the trip's limit from each origin, to every cell
    (``Query.walks_to``), then the lower of the two. ``minutes`` is left as it is."""
    lat, lon = b.centres()
    at, max_trip = np.asarray(origins, np.int64), b.s["max_trip_min"]
    off, to, walk, _ = b.query_with(max_trip).walks_to(lat[at], lon[at], np.asarray(cells, np.int64), threads)
    out, row = minutes.copy(), np.repeat(np.arange(len(at)), np.diff(off))
    trip = walk < max_trip  # the last stretch, after the search's limit, can take a walk over it
    out[row[trip], to[trip]] = np.minimum(out[row[trip], to[trip]], walk[trip])
    return out


class Wrong(RuntimeError):
    """The step doesn't give what it has to."""


def rows(b, departure, origins: np.ndarray, cells: np.ndarray, max_minutes: int, threads: int = 4) -> np.ndarray:
    """The search's rows (matrix_pass.search) gone through the step, one origin checked."""
    from .matrix_pass import search

    return finished(b, search(b, departure, origins, cells, max_minutes), origins, cells, 1, threads)


def finished(b, minutes: np.ndarray, origins: np.ndarray, cells: np.ndarray, sample: int = 16, threads: int = 4) -> np.ndarray:
    """``all_the_way`` on whole rows, ``sample`` origins checked, over a few threads."""
    last = checked(b, origins, cells, sample)
    with ThreadPoolExecutor(threads) as pool:
        return np.concatenate(list(pool.map(lambda a: last(minutes[a:a + 64], a), range(0, len(origins), 64))))


def checked(b, origins: np.ndarray, cells: np.ndarray, sample: int):
    """``all_the_way`` for rows that come in pieces: a function of a piece and its first row's rank in ``origins``. Wrong
    unless the rows of ``sample`` origins drawn at random are ``searched``'s (about 6 ms each)."""
    some = np.sort(np.random.default_rng().choice(len(origins), min(sample, len(origins)), replace=False))

    def last(minutes: np.ndarray, first: int) -> np.ndarray:
        here = origins[first:first + len(minutes)]
        at = some[slice(*np.searchsorted(some, [first, first + len(minutes)]))] - first
        before = minutes[at]  # a copy
        out = all_the_way(b, minutes, here, cells)
        if len(at) and (out[at] != (want := searched(b, before, here[at], cells))).any():
            i, j = np.argwhere(out[at] != want)[0]
            raise Wrong(f"walking all the way from cell {here[at[i]]} to {cells[j]}: {out[at[i], j]} min by the step, "
                        f"{want[i, j]} by the whole search")
        return out

    return last


def click(b, lat: float, lon: float, m: np.ndarray, tags: np.ndarray | None = None, ranks: np.ndarray | None = None) -> np.ndarray:
    """A click's minutes to every grid cell (uint8, 255 not reached) with the walk all the way where it takes fewer: changed in
    place and returned, with ``tags`` (0: on foot) and a timed map's minutes by rank (``Bundle.travel_times`` ``counts``)."""
    return _sooner(_places(b, _every_cell(b)), lat, lon, m, tags, ranks)


def tile(b, egress, points: tuple[np.ndarray, np.ndarray], lat: float, lon: float, m: np.ndarray, tags: np.ndarray | None = None,
         ranks: np.ndarray | None = None) -> np.ndarray:
    """``click`` for a tile of the finer map: its ``points`` (latitudes, longitudes), linked to the streets as ``egress``."""
    import idf_raptor

    return _sooner(idf_raptor.Places(b.query, np.arange(len(m)), *points, links=egress), lat, lon, m, tags, ranks)


def to_cell(b, lat: float, lon: float, cell: int, minutes: int | None = None) -> int | None:
    """The walk from a point all the way to a grid cell, in seconds, if it takes fewer whole minutes than ``minutes`` (None: than
    the trip's limit). None otherwise, and for a walk within the limit around transit when ``minutes`` count it already."""
    import idf_raptor

    la, lo = (x[[cell]] for x in b.centres())
    at, secs = idf_raptor.Places(b.query, np.array([cell], np.int64), la, lo).sooner(
        lat, lon, np.array([255 if minutes is None else min(minutes, 254)], np.uint8))
    return int(secs[0]) if len(at) else None


def _sooner(places, lat, lon, m, tags, ranks):
    at, secs = places.sooner(float(lat), float(lon), m)
    m[at] = secs // 60
    if tags is not None:
        tags[at] = 0
    if ranks is not None:
        ranks[:, at] = np.minimum(ranks[:, at], m[at])
    return m


def _every_cell(b) -> np.ndarray:
    if "_all_cells" not in b.__dict__:
        b._all_cells = np.arange(b.s["n_points"])
    return b._all_cells


def _places(b, cells: np.ndarray):
    """``cells`` as the walks' ends (idf_raptor.Places), the last ones kept with the bundle."""
    import idf_raptor

    cells = np.asarray(cells, np.int64)
    lat, lon = b.centres()
    with _LOCK:
        kept = b.__dict__.get("_places")
        if kept is None or kept[0] is not b.query or not (kept[1] is cells or np.array_equal(kept[1], cells)):
            kept = b._places = (b.query, cells, idf_raptor.Places(b.query, cells, lat[cells], lon[cells]))
        return kept[2]
