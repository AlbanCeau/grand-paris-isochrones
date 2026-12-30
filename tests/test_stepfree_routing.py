"""Step-free routing against what must hold (ticket #7): no JVM, the bundles.

Each test would have failed on the first step-free model (steps deleted from
the OSM extract, 2026-12-07), which attached platforms to streets on another
level and broke underground interchanges:
- dominance: a step-free network is never faster than the same network for
  everyone (it was, for 2,498 cells from three origins, by up to 31 min);
- PRIM: on 50 pathological pairs (tests/data/prim_stepfree_reference.csv, IDFM's
  planner with and without ``wheelchair=true``, 08:00 Tue 2027-01-05, first taken on 2026-12-08), our times
  stay near PRIM's (step-free was 9 min too fast on groups A and B), step-free with PRIM's margins at changes;
- structure: a step-free bundle keeps everyone's streets and snapping, and its
  walks drop only the edges R5 bans wheelchairs from.
Group C (from step-free metro stations to buses) differs by design: our rules
count unknown accessibility as accessible and let stations decide on the metro;
IDFM's planner is strict (with strict rules our median is -0.1 min).
"""

from __future__ import annotations

import datetime as dt
from functools import cache
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from idf_transit import step_free

pytestmark = pytest.mark.needs("bundle", "stepfree")
REFERENCE = Path(__file__).parent / "data" / "prim_stepfree_reference.csv"
DEPARTURE = dt.datetime(2027, 1, 5, 8, 0)  # the reference was taken again on 2027-01-05 (GTFS update)
NO_TIME = 2**16 - 1  # rider.rs: a stop the plan doesn't reach
ORIGINS = {"Nation": (48.8483, 2.3958), "Créteil": (48.79, 2.455), "Saint-Denis": (48.936, 2.358)}


@cache
def _bundles(one_minute: bool):
    from idf_transit import bundle, settings

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(settings, "_CURRENT", [settings.Settings()])
        out = []
        for name in ("current", "current-stepfree"):
            b = bundle.load(name)
            if one_minute:
                b.s = dict(b.s, window_min=1)
            out.append(b)
    return tuple(out)


@cache
def _relinked() -> np.ndarray:
    """Cells some of whose points attach elsewhere step-free. Walker and step-free points attach
    alike (step_free.unlink_stair_pockets), except in pockets a step-free network gives a lift to
    (stop_lifts, ticket #23): linkable step-free, not for the walker, so step-free can be faster
    there. With the centre model a cell is its centre; with stop medians (settings.Model.cells) it
    is its sample points, and any one attached elsewhere counts (1 cell from the three origins, by
    2 min, 2026-12-11; 84 cells, up to 31 min, on 2026-12-07)."""
    from idf_transit import doors
    from idf_transit.census import load_grid
    from idf_transit.isochrones import grid_destinations
    from idf_transit.settings import current

    ev, sf = _bundles(False)
    if current().model.cells == "centre":
        pts = grid_destinations()
        out = []
        for la, lo in zip(pts.geometry.y.to_numpy(), pts.geometry.x.to_numpy()):
            a, b = ev.split(la, lo), sf.split(la, lo)
            out.append(a is not None and b is not None and a["edge"] != b["edge"])
        return np.array(out)
    cells = np.arange(len(load_grid()))
    a, b = doors.samples(ev, cells, doors=False), doors.samples(sf, cells, doors=False)
    if not np.array_equal(a["point_offsets"], b["point_offsets"]):  # points kept differ: compare per cell
        out = np.zeros(len(cells), bool)
        for c in range(len(cells)):
            ra, rb = slice(a["point_offsets"][c], a["point_offsets"][c + 1]), slice(b["point_offsets"][c], b["point_offsets"][c + 1])
            out[c] = not (np.array_equal(a["v0"][ra], b["v0"][rb]) and np.array_equal(a["v1"][ra], b["v1"][rb])
                          and np.array_equal(a["d0"][ra], b["d0"][rb]))
        return out
    moved = (a["v0"] != b["v0"]) | (a["v1"] != b["v1"]) | (a["d0"] != b["d0"])
    return np.bincount(a["point_cell"], moved, len(cells)) > 0


@pytest.mark.parametrize("origin", ORIGINS)
def test_step_free_is_never_faster(origin):
    ev, sf = _bundles(False)
    when = _day(ev)  # the networks' own day: the map's day moves with each download (network.map_day)
    e, s = ev.travel_times(*ORIGINS[origin], when), sf.travel_times(*ORIGINS[origin], when)
    same = ~_relinked()
    assert not (np.isnan(e) & ~np.isnan(s) & same).any(), "cells reached step-free only"
    faster = (s < e) & same
    # residue: trips regrouped into other R5 patterns once stops are removed, by a minute (4 cells, 2026-12-07)
    assert faster.sum() <= 10 and (e - s)[faster].max(initial=0) <= 1, f"{faster.sum()} cells faster step-free"
    assert ((s < e) & ~same).sum() <= 60  # relinked cells: a few tens per origin
    assert (s > e).sum() > 1000  # and the comparison is not trivially equal


def _day(b) -> dt.datetime:
    """08:00 on the bundle's day (its settings.json)."""
    return dt.datetime.combine(dt.date.fromisoformat(b.s["day"]), dt.time(8))


@pytest.fixture(scope="module")
def prim():
    ev, sf = _bundles(True)
    if _day(ev) != DEPARTURE:  # PRIM's answers are for DEPARTURE's day: on another day the timetables differ
        pytest.skip(f"PRIM's reference is for {DEPARTURE:%Y-%m-%d}, the networks run on {_day(ev):%Y-%m-%d}")
    d = pd.read_csv(REFERENCE)
    for name, b in (("everyone", ev), ("stepfree", sf)):
        times = {}
        d[f"local_{name}"] = [float(times.setdefault((r.o_lat, r.o_lon), b.travel_times(r.o_lat, r.o_lon, DEPARTURE))[r.d_cell])
                              for r in d.itertuples()]
    d["g"] = d.group.str[0]
    return d


# Pairs where the access rule (4 s per metre of platform depth, corrections.py) makes the model miss a connection
# by seconds and wait an hour for the next train: Maison Blanche (line 14, 21 m) reaches Gare de Lyon 13 s too late for
# the R train to Livry-sur-Seine, Olympiades the same way. A timetable edge, not a routing error (the user,
# 2026-12-17: "13 seconds than miss a train is negligible"). Destination cells.
MISSED_BY_SECONDS = {74724, 74113}


def test_everyone_matches_prim(prim):
    prim = prim[~prim.d_cell.isin(MISSED_BY_SECONDS)]
    err = prim.local_everyone - prim.prim_everyone
    assert abs(err.median()) <= 1.5 and err.abs().mean() <= 6
    for g, e in err.groupby(prim.g):
        assert e.abs().mean() <= 8, f"group {g}: mean error {e.abs().mean():.1f} min"


def test_step_free_never_faster_on_pathological_pairs(prim):
    # relinked destinations excepted (_relinked): on 4 pairs there, PRIM's time is closer to step-free's
    relinked = _relinked()[prim.d_cell.to_numpy()]
    assert not ((prim.local_stepfree < prim.local_everyone - 1) & ~relinked).any()


def _with_prims_margins(b, lat: float, lon: float, cells) -> np.ndarray:
    """Whole minutes to cells, leaving at DEPARTURE on the same network, with PRIM's margins at changes (rider.py: IDFM's
    declared times as published, the walk + 2 min where it declares none, 2 min at a same stop). NaN: not reached."""
    acc = b._access(lat, lon)
    r = b.query.rider(b.transit(DEPARTURE.date()), b.planner(), lat, lon, from_time=DEPARTURE.hour * 3600, window_min=1)
    at = np.asarray(r.planned()).reshape(-1).astype(np.int64)  # seconds to each stop
    out = []
    for c in cells:
        stops, walk = b._egress(int(c))
        near = (at[stops] < NO_TIME) & (walk <= b.s["max_walk_min"] * 60)
        t = min([int(acc[2][c]), *(at[stops] + walk)[near]])
        out.append(t // 60 if t <= b.s["max_trip_min"] * 60 else np.nan)
    return np.array(out, float)


# With PRIM's margins since 2026-12-29 (NOTES.md): the model rides without them, by the maintainer's decision, so its own
# times are ahead of PRIM's by several minutes and said little about step-free access. The limits didn't move. A's was
# 4 min before 2026-12-21.
@pytest.mark.parametrize("group,median,mean", [("A", 6, 11), ("B", 4, 10), ("D", 3, 4)])
def test_step_free_matches_prim(prim, group, median, mean):
    d = prim[prim.g == group].copy()
    for name, b in zip(("everyone", "stepfree"), _bundles(True)):
        for (lat, lon), x in d.groupby(["o_lat", "o_lon"]):
            d.loc[x.index, f"local_{name}"] = _with_prims_margins(b, lat, lon, x.d_cell)
    err = (d.local_stepfree - d.prim_stepfree).dropna()
    assert abs(err.median()) <= median and err.abs().mean() <= mean, \
        f"group {group}: median {err.median():+.1f}, mean |err| {err.abs().mean():.1f}"
    # the loss for stairs is PRIM's: none on A and B (accessible routes anyway), ~35 min on D. Since the access rule
    # (platform depth), everyone's times at D's deep line 4 and 12 stations are 1-7 min longer than PRIM's (PRIM uses
    # IDFM's flat pathways), so the model's loss is smaller by about as much: 8 min allowed.
    loss_local, loss_prim = (d.local_stepfree - d.local_everyone).median(), (d.prim_stepfree - d.prim_everyone).median()
    assert abs(loss_local - loss_prim) <= 8, f"loss {loss_local:+.1f} vs PRIM {loss_prim:+.1f}"


def test_step_free_bundle_keeps_everyones_streets():
    """Same OSM streets: R5 numbers the OSM vertices first, then splits edges to
    attach stops (fewer stops step-free, so the arrays differ after that)."""
    ev, sf = _bundles(False)
    for k in ("fixed_lats", "fixed_lons"):
        a, b = (np.load(x.folder / "streets" / f"{k}.npy") for x in (ev, sf))
        n = min(len(a), len(b))
        diff = np.flatnonzero(a[:n] != b[:n])
        prefix = diff[0] if len(diff) else n
        assert prefix >= 0.95 * n, f"streets/{k}: only {prefix} of {n} vertices shared: not everyone's streets"
    # links (flags): everyone's but the step-free islands (step_free.restrict_street_layer); walks
    # (walk_flags): no edge wheelchairs aren't allowed on, link edges excepted
    flags = np.load(sf.folder / "streets" / "flags.npy")
    walk = np.load(sf.folder / "streets" / "walk_flags.npy")
    # ... and lifts (step_free.stop_lifts, ticket #23): a few hundred stair pairs on the way out of
    # pockets holding kept stops count as step-free
    no_lifts = step_free.walk_flags(flags, np.zeros(len(flags) // 2, bool))
    lifted = ((walk & ~no_lifts) & step_free.ALLOWS_PEDESTRIAN).reshape(-1, 2).any(1)
    assert 0 < lifted.sum() < 2000, f"{lifted.sum()} lifted pairs"
    assert not (flags.reshape(-1, 2)[lifted] & step_free.ALLOWS_WHEELCHAIR).all(1).any(), "a lift where wheelchairs could go"
    assert np.array_equal(walk, step_free.walk_flags(flags, lifted))
    W, L = step_free.ALLOWS_PEDESTRIAN, step_free.LINK
    base = np.load(ev.folder / "streets" / "flags.npy")
    n = min(len(base), len(flags))
    islands = (base[:n] & W) & ~flags[:n]
    assert 5_000 < np.count_nonzero(islands) < 40_000  # islands only: stairs stay linkable
    assert 40_000 < np.count_nonzero((flags & W) & ~walk) < 60_000  # the steps (46.8k directed edges), wheelchair=no
    frm, to = (np.load(sf.folder / "streets" / f"{k}.npy") for k in ("from", "to"))
    link = ((walk[0::2] | walk[1::2]) & L) != 0  # stop attachments stay walkable, even inside an island
    assert not (step_free.wheelchair_islands(frm, to, walk) & ~link).any()  # no street walkable off the main network


@pytest.mark.needs("gtfs")
def test_cache_keys_separate_step_free_walks(monkeypatch):
    from idf_transit import settings, stations

    monkeypatch.setattr(settings, "_CURRENT", [settings.Settings(scenario="current-stepfree")])
    sf = stations._cache_key(304_239)
    monkeypatch.setattr(stations, "feed_file", lambda scenario=None: step_free_feed())
    monkeypatch.setattr(settings, "_CURRENT", [settings.Settings(scenario="current")])
    assert stations._cache_key(304_239) != sf  # same files, other walks


def step_free_feed():
    from idf_transit import scenarios

    return scenarios.feed_path("current-stepfree")
