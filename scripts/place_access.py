"""How (in)accessible is a place, and how long is a commute to it, against the rest of the region.

    uv run python scripts/place_access.py --place 48.7110,2.1700 --name Saclay \\
        --origin 48.8584,2.3470 --origin-name Châtelet [--scenario current] [--record saclay]

For the place's 200 m cell, from the all-pairs reach curves (allpairs, median over the 60-min window):
- residents and jobs reachable within 30, 45, 60 and 90 min, and its rank among the region's residents
  (population-weighted: the share of residents of populated cells whose cell reaches fewer);
- the same rank among residents living at a similar distance from Notre-Dame (--ring, km either side).
For the commute (query bundle): door-to-door minutes origin -> place at --time and back at --back, the
journeys (hover routes), the share of the region's jobs the origin reaches faster than the place, and
the same to every populated cell within --near km of the place (the job's exact spot unknown).
With --record NAME: results/access/NAME.json.
"""

from __future__ import annotations

import argparse
import sys

import numpy as np

from idf_transit import allpairs, bundle, census, results
from idf_transit.census import load_grid
from idf_transit.census import xy as _xy

NOTRE_DAME = (48.8530, 2.3499)
TIMES = (30, 45, 60, 90)


def latlon(s: str) -> tuple[float, float]:
    la, lo = s.split(",")
    return float(la), float(lo)


def cell_at(lat: float, lon: float) -> int:
    """The grid cell (load_grid order) under a point."""
    c = census.cell_at(lat, lon)
    if c is None:
        raise ValueError(f"({lat}, {lon}) is outside the grid")
    return c


def weighted_rank(values: np.ndarray, weights: np.ndarray, v: float) -> float:
    """Share of the weight whose value is below v (ties: half), 0..1."""
    w = weights.sum()
    return float((weights[values < v].sum() + 0.5 * weights[values == v].sum()) / w)


def hm(s: int) -> str:
    return f"{s // 3600 % 24:02d}:{s // 60 % 60:02d}"


def legs_text(r: dict) -> str:
    if r["minutes"] is None:
        return "not reachable"
    if r.get("walk_only"):
        return "walk all the way"
    return " > ".join(f"{leg.get('line', '?')} {leg.get('from', '')} {hm(leg['board'])} -> {leg.get('to', '')} "
                      f"{hm(leg['alight'])}" for leg in r["legs"])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--place", type=latlon, required=True)
    ap.add_argument("--name", default="the place")
    ap.add_argument("--origin", type=latlon)
    ap.add_argument("--origin-name", default="the origin")
    ap.add_argument("--scenario", default="current")
    ap.add_argument("--time", default="08:00")
    ap.add_argument("--back", default="17:30")
    ap.add_argument("--ring", type=float, default=7.5, help="km either side of the place's distance from Notre-Dame")
    ap.add_argument("--near", type=float, default=1.5, help="km around the place for the commute's spread")
    ap.add_argument("--record", help="results/access/<NAME>.json")
    a = ap.parse_args(argv)

    g = load_grid()
    pop, jobs = g["pop"].to_numpy(float), g["jobs"].to_numpy(float)
    cen = g.geometry.centroid
    cx, cy = cen.x.to_numpy(), cen.y.to_numpy()
    place = cell_at(*a.place)
    nx, ny = _xy(*NOTRE_DAME)
    dist_km = np.hypot(cx - nx, cy - ny) / 1000
    out: dict = {"place": a.name, "scenario": a.scenario, "place_cell": place, "place_km_from_notre_dame": dist_km[place]}

    # ---- the place's own access (reach curves of populated cells)
    mx = allpairs.Matrix.open(a.scenario)
    rows = allpairs.cells()
    k = int(np.flatnonzero(rows == place)[0]) if place in set(rows.tolist()) else None
    if k is None:
        print(f"{a.name}: its cell has no reach curve (no residents or jobs)")
        return 1
    w = pop[rows]
    populated = w > 0
    ring = populated & (np.abs(dist_km[rows] - dist_km[place]) <= a.ring)
    print(f"{a.name} (cell {place}, {dist_km[place]:.1f} km from Notre-Dame), {a.scenario}:")
    for T in TIMES:
        for wi, what in ((0, "residents"), (1, "jobs")):
            vals = np.asarray(mx.reach[:, wi, T - 1], float)
            v = vals[k]
            r_all = weighted_rank(vals[populated], w[populated], v)
            r_ring = weighted_rank(vals[ring], w[ring], v)
            out[f"{what}_within_{T}"] = v
            out[f"{what}_within_{T}_rank_region"] = r_all
            out[f"{what}_within_{T}_rank_ring"] = r_ring
            print(f"  {what:9s} within {T:2d} min: {v:>10,.0f}   fewer than {100 * (1 - r_all):5.1f}% of the region's "
                  f"residents reach, {100 * (1 - r_ring):5.1f}% of those {dist_km[place] - a.ring:.0f}-"
                  f"{dist_km[place] + a.ring:.0f} km out")
    out["ring_residents"] = w[ring].sum()

    # ---- the commute
    if a.origin:
        b = bundle.load(a.scenario)
        dep = bundle.departure(b.day, a.time)
        tt = b.travel_times(*a.origin, dep)
        t_place = tt[place]
        reached_jobs = np.where(np.isnan(tt), np.inf, tt)
        job_rank = weighted_rank(reached_jobs, jobs, float(t_place) if not np.isnan(t_place) else np.inf)
        near = np.flatnonzero((np.hypot(cx - cx[place], cy - cy[place]) <= a.near * 1000) & ((pop > 0) | (jobs > 0)))
        tn = tt[near]
        r_go = b.route_to(*a.origin, dep, place)
        back = bundle.departure(b.day, a.back)
        tt_back = b.travel_times(*a.place, back)
        orig_cell = cell_at(*a.origin)
        r_back = b.route_to(*a.place, back, orig_cell)
        out |= {"origin": a.origin_name, "go_departure": a.time, "go_minutes": t_place, "go_journey": legs_text(r_go),
                "go_slower_than_share_of_jobs": job_rank, "near_km": a.near, "near_cells": len(near),
                "near_minutes_min": np.nanmin(tn), "near_minutes_median": np.nanmedian(tn), "near_minutes_max": np.nanmax(tn),
                "back_departure": a.back, "back_minutes": tt_back[orig_cell], "back_journey": legs_text(r_back)}
        print(f"\n{a.origin_name} -> {a.name}, leaving at {a.time} (median over the hour): {t_place:.0f} min")
        print(f"  journey at the median departure ({r_go.get('departure')}): {legs_text(r_go)}")
        print(f"  {100 * job_rank:.1f}% of the region's jobs are nearer in time from {a.origin_name}")
        print(f"  cells with residents or jobs within {a.near} km of {a.name} ({len(near)}): "
              f"{np.nanmin(tn):.0f} / {np.nanmedian(tn):.0f} / {np.nanmax(tn):.0f} min (min / median / max)")
        print(f"{a.name} -> {a.origin_name}, leaving at {a.back}: {tt_back[orig_cell]:.0f} min")
        print(f"  journey at the median departure ({r_back.get('departure')}): {legs_text(r_back)}")
    if a.record:
        results.record(f"access/{a.record}", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
