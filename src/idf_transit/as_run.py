"""The network as it really runs (ticket #65): the published timetable, corrected line by line from the recorded live feeds.

A line's gaps get longer and its rides slower, so that a trip costs on average what it costs a rider who keeps their
lines and takes the first vehicle that comes, on timetables disturbed as the recorded mornings were
(scripts/disturbed_network.py, which writes corrections/as_run.csv). It is an average: the bad days are not in it, and a
corrected line stays regular. The new Grand Paris Express lines, driverless, take the mean of the three driverless lines
running today, 1, 4 and 14 (the user, 2026-12-22).

The bundles are untouched: ``bundle`` is the network's own, with other times in its timetable (stretch.rs, the same code in
the browser: static_site exports each pattern's factors). For a departure at random, on the map, the web version and the
City, Residents and Jobs tabs (allpairs, settings.Model.delays): a rider who times theirs plans on the published timetable.
"""

from __future__ import annotations

import copy
import csv
import datetime as dt
import hashlib
import threading
from functools import lru_cache

import numpy as np

from .config import ROOT

SUFFIX = "-asrun"
TABLE = ROOT / "corrections/as_run.csv"
BLOCK = 7200  # s: a line's trips spread from the middle of each two hours of the day (stretch.rs)
DRIVERLESS = ("1", "4", "14")
NEW_LINES = "Grand Paris Express"  # their operator in the scenarios' feeds
RAISE = 2.0  # what the measured excess is multiplied by, metro apart: a longer but regular gap costs less than real ones


def version() -> str:
    """What the corrected times depend on, for cache keys: the table and the rule (1: stretch.rs, blocks of 2 h)."""
    return hashlib.sha256(TABLE.read_bytes() + b"1").hexdigest()[:12]


def is_as_run(name: str) -> bool:
    return name.endswith(SUFFIX)


def base(name: str) -> str:
    return name.removesuffix(SUFFIX)


def raised(mode: np.ndarray, gaps: np.ndarray, ride: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The factors to apply from the measured ones."""
    k = np.where(np.asarray(mode) == "metro", 1.0, RAISE)
    return np.clip(1 + (np.maximum(gaps, 1) - 1) * k, 1, 3), 1 + (ride - 1) * np.where(ride > 1, k, 1)


@lru_cache(maxsize=1)
def table() -> dict[tuple[str, str, str], tuple[float, float]]:
    """(mode, line, operator) -> (gaps, ride), the factors to apply."""
    with TABLE.open(encoding="utf-8") as f:
        return {(r["mode"], r["line"], r["operator"]): (float(r["gaps"]), float(r["ride"])) for r in csv.DictReader(f)}


def new_lines() -> tuple[float, float]:
    """The new lines' factors: the driverless lines' mean, a line absent from the table running as planned."""
    f = [table().get(("metro", n, "RATP"), (1.0, 1.0)) for n in DRIVERLESS]
    return tuple(float(x) for x in np.mean(f, axis=0))


def stretch(a: dict, gaps: np.ndarray, ride: np.ndarray) -> dict:
    """The timetable arrays ``a`` (bundle transit-*/) with each pattern's gaps and rides multiplied (stretch.rs, the
    browser's own code): a trip that no longer runs is a copy of its neighbour."""
    import idf_raptor

    ints = [np.ascontiguousarray(a[k], np.int64) for k in ("pattern_offsets", "n_trips", "time_offsets")]
    times = [np.ascontiguousarray(a[k], np.int32) for k in ("departures", "arrivals")]
    dep, arr, free = idf_raptor.stretch(*ints, *times, np.ascontiguousarray(a["no_overtaking"], bool),
                                        np.ascontiguousarray(gaps, float), np.ascontiguousarray(ride, float))
    return {**a, "departures": dep, "arrivals": arr, "no_overtaking": free}


def factors(b) -> tuple[np.ndarray, np.ndarray]:
    """Each pattern's factors in this network."""
    lines, t = b._lines(), table()
    r = lines["pattern_route"]
    new = new_lines()
    f = [t.get((str(m), str(n), str(g)), new if str(g).startswith(NEW_LINES) else (1.0, 1.0))
         for m, n, g in zip(b.pattern_modes(), lines["route_name"][r], lines["route_agency"][r])]
    return tuple(np.array(f, float).reshape(-1, 2).T)


def bundle(b):
    """The loaded network ``b`` as it really runs: the same streets and tables, shared, its own timetables."""
    c = copy.copy(b)
    c._transit, c._masked = {}, {}
    c._lock, c._route_lock, c._rider_lock = threading.Lock(), threading.Lock(), threading.Lock()
    c._route = c._rider = None
    gaps, ride = factors(b)
    c.timetable = lambda day: stretch(b.timetable(day), gaps, ride)
    return c


def transits(b) -> list:
    """The network's timetables with their delays, for pruning its walking tables: an entry goes only if neither
    these nor the published ones can use it."""
    import idf_raptor

    if b._lines() is None:
        return []
    f = factors(b)
    return [idf_raptor.Transit(n_stops=b.s[f"n_stops_{d:%Y%m%d}"], **stretch(b.timetable(d), *f)) for d in b.dates()]


def captured() -> list[dt.date]:
    """The days the correction was read from."""
    with TABLE.open(encoding="utf-8") as f:
        return sorted({dt.date.fromisoformat(d) for r in csv.DictReader(f) for d in r["days"].split()})
