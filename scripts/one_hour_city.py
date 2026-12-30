"""The one-hour city: the most populated set of cells all within an hour of
each other, both ways (see idf_transit.onehour and tickets/0002).

    uv run python scripts/one_hour_city.py [--seeds 6] [--seconds 60] [--minutes 60] [--margin 15] [--max-minutes 120]
    uv run python scripts/one_hour_city.py --minutes 45 60 75 90     # the network opened once, step 4 done once for all

Travel times come from the all-pairs matrix, computed row by row as needed
(idf_transit.allpairs.Matrix) and reused by later runs:
1. seeds: rail hubs (3+ lines), snapped to the nearest populated cell, ranked
   by residents reached within T; the best ones at least 3 km apart;
2. the rows of the cells the seeds reach within T, and which of them conflict;
   per seed (the candidates are the cells that reach it back), two starts
   (peeling the candidates, growing the T/2 ball), each improved by local
   search;
3. near misses: cells within T + margin of the best seed, how many minutes
   short and how many residents of the set they conflict with;
4. empty neighbours: cells with neither residents nor jobs (not in the
   matrix) next to a member, added if within T of every member both ways;
   the others are kept as near misses (minutes short), not left blank.
Cells with jobs but no residents are matrix cells: they can join the set
(zero residents, so they never change the residents objective).
Writes outputs/onehour/ (outputs/onehour/<scenario>/ with IDF_SCENARIO, e.g. gpe2031;
a subfolder <T>min for another time budget, e.g. --minutes 90).
"""

from __future__ import annotations

import argparse
import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

from idf_transit import allpairs, config, onehour, scenarios, settings
from idf_transit.census import grid_index, load_grid
from idf_transit.isochrones import grid_destinations


def empty_neighbours(members: np.ndarray, grid) -> np.ndarray:
    """Grid cells next to (8-neighbourhood) a member that have neither residents
    nor jobs, so are not in the matrix: parks, rail yards, water."""
    ix, iy, _, _ = grid_index()
    lookup = np.full((iy.max() + 3, ix.max() + 3), -1, np.int64)
    lookup[iy + 1, ix + 1] = np.arange(len(grid))
    near = {int(lookup[iy[k] + 1 + dj, ix[k] + 1 + di]) for k in members for di in (-1, 0, 1) for dj in (-1, 0, 1)}
    near.discard(-1)
    near = np.array(sorted(near), np.int64)
    empty = (grid["pop"].to_numpy()[near] <= 0) & (grid["jobs"].to_numpy()[near] <= 0)
    return near[empty]


def times_between(a: np.ndarray, b: np.ndarray, mx) -> np.ndarray:
    """Minutes (bytes, allpairs.UNREACHED) from the centres of the grid cells ``a`` to the cells ``b``. By the backward pass
    (matrix_pass.rows), or by a search from each cell of ``a`` (the same minutes) where the pass can't, with
    IDF_MATRICES=search, or on R5's network when the bundle doesn't hold what the matrix asks for (allpairs.Matrix._bundle).
    Trips entirely on foot come last (on_foot.py), as in the matrix: ``travel_time_matrix`` has them itself."""
    from idf_transit import matrix_pass, on_foot
    from idf_transit.isochrones import travel_time_matrix

    bundle = mx._bundle()
    if bundle is not None and settings.current().runtime.matrices == "pass":
        try:
            return on_foot.finished(bundle, matrix_pass.rows(bundle, mx.spec.departure, a, b, by_cell=False)[0], a, b)
        except (matrix_pass.NotCovered, matrix_pass.Mismatch) as e:
            logging.error("empty neighbouring cells by the search, the backward pass can't: %s", e)
    out = []
    for s in range(0, len(a), allpairs.CHUNK):
        if bundle is not None:
            out.append(matrix_pass.search(bundle, mx.spec.departure, a[s:s + allpairs.CHUNK], b, mx.max_minutes, by_cell=False))
        else:
            pts = grid_destinations().geometry.iloc[a[s:s + allpairs.CHUNK]]
            tt = travel_time_matrix(list(zip(pts.y, pts.x)))[:, b]
            out.append(np.where(np.isnan(tt), allpairs.UNREACHED, tt).astype(np.uint8))
    return on_foot.finished(bundle, np.concatenate(out), a, b) if bundle is not None else np.concatenate(out)


def worst_pairs(asked: list[tuple[np.ndarray, np.ndarray]], mx) -> list[np.ndarray]:
    """For each (empty cells, members) of ``asked``, each empty cell's worst travel time to or from any member, in minutes
    (999: not reachable within the cap). All computed at once: a city's members are mostly those of a larger budget's too."""
    empty, members = (np.unique(np.concatenate(x)) for x in zip(*asked))
    to, back = times_between(empty, members, mx), times_between(members, empty, mx)
    if (bundle := mx._bundle()) is not None:
        bundle.release_matrix_gpu()
    out = []
    for e, m in asked:
        i, j = np.searchsorted(empty, e), np.searchsorted(members, m)
        worst = np.maximum(to[np.ix_(i, j)].max(1), back[np.ix_(j, i)].max(0))
        out.append(np.where(worst == allpairs.UNREACHED, 999.0, worst))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=6)
    ap.add_argument("--seconds", type=float, default=60, help="local search budget per start")
    ap.add_argument("--minutes", type=int, nargs="+", default=[onehour.T], help="the time budget, or several")
    ap.add_argument("--margin", type=int, default=15, help="near misses: cells within T + margin of the best seed")
    ap.add_argument("--max-minutes", type=int, default=120, help="travel time cap of the matrix (its own cache)")
    ap.add_argument("--warm-start", metavar="SCENARIO",
                    help="also start from that scenario's set (e.g. current for gpe2027): on a network where no "
                         "time is longer, it stays feasible, so the result can't be smaller")
    settings.add_arguments(ap)
    a = ap.parse_args()
    settings.from_arguments(a)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    if max(a.minutes) + a.margin > a.max_minutes:
        ap.error("--minutes + --margin can't exceed --max-minutes")
    t_start = time.perf_counter()
    mx = allpairs.Matrix(max_minutes=a.max_minutes)
    grid = load_grid()
    found = [search(T, a, mx, grid) for T in a.minutes]
    asked = [(empty_neighbours(f["members"], grid), f["members"]) for f in found]
    t = time.perf_counter()
    worst = worst_pairs(asked, mx)
    print(f"empty neighbouring cells, their times to and from every member: {time.perf_counter() - t:.0f} s")
    for T, f, (near, _), w in zip(a.minutes, found, asked, worst):
        write(T, a, mx, grid, f, near, w, t_start)


def search(T: int, a, mx: allpairs.Matrix, grid) -> dict:
    """The city within ``T`` minutes, its near misses and its runs, without the empty neighbours."""
    computed, row_seconds = mx.computed, mx.seconds
    m, cells = mx.m, allpairs.cells()
    pop = grid["pop"].to_numpy(float)[cells]
    centre = grid.geometry.centroid
    cx, cy = centre.x.to_numpy()[cells], centre.y.to_numpy()[cells]
    print(f"{mx.n} cells ({(pop > 0).sum()} populated), {pop.sum() / 1e6:.2f} M residents; {mx.done.sum()} rows already computed")

    hubs = onehour.hub_cells(cx, cy)
    h = np.array(sorted(hubs))
    mx.ensure(h)
    out_reach = (m[h] < T).astype(np.float32) @ pop.astype(np.float32)
    seeds = []
    for c in h[np.argsort(-out_reach)]:
        if all(np.hypot(cx[c] - cx[s], cy[c] - cy[s]) > 3000 for s in seeds):
            seeds.append(int(c))
        if len(seeds) == a.seeds:
            break
    print(f"{len(h)} rail hubs; seeds: " + ", ".join(f"{hubs[s]} ({out_reach[h == s][0] / 1e6:.2f} M)" for s in seeds))

    warm = None
    if a.warm_start:
        prev = pd.read_csv(scenarios.onehour_dir(a.warm_start, minutes=T) / "cells.csv")
        prev = prev[prev.in_set & (prev.kind != "empty neighbour")].cell.to_numpy()
        warm = np.flatnonzero(np.isin(cells, prev))  # matrix indices
        print(f"warm start: {len(warm)} cells of the {a.warm_start} one-hour city")
    runs, best = [], (0.0, None, None, None)
    t = time.perf_counter()
    problems = onehour.Problem.of_seeds(m, pop, seeds, T, ensure=mx.ensure)
    print(f"{len(problems[0].cells)} cells within {T} min of a seed, conflicts read in {time.perf_counter() - t:.1f} s")
    with ThreadPoolExecutor(onehour.THREADS) as pool:
        peeled = list(pool.map(onehour.peel, [p for p in problems for _ in range(2)], [x for p in problems for x in (p.cand, p.ball)]))
    for k, (s, p) in enumerate(zip(seeds, problems)):
        b = p.ball
        starts = [("peel", peeled[2 * k]), ("grow", peeled[2 * k + 1])]
        if warm is not None:
            w = p.cand & np.isin(p.cells, warm)
            if w.any() and p.feasible(w):  # members outside this seed's candidates are left out
                starts.append(("warm", w))
        for name, start in starts:
            t1 = time.perf_counter()
            sel = onehour.improve(p, start, seconds=a.seconds)
            assert p.feasible(sel)
            runs.append({"seed": hubs[s], "candidates": int(p.cand.sum()), "candidates_M": p.population(p.cand) / 1e6,
                         "start": name, "start_M": p.population(start) / 1e6, "final_M": p.population(sel) / 1e6,
                         "cells": int(sel.sum()), "ball_M": p.population(b) / 1e6, "ball_feasible": p.feasible(b),
                         "seconds": round(time.perf_counter() - t1)})
            print(runs[-1], flush=True)
            if p.population(sel) > best[0]:
                best = (p.population(sel), p, sel, s)

    pbest, p, sel, s = best
    members = p.cells[sel]
    among = np.flatnonzero(m[s] < T + a.margin)
    mx.ensure(among)
    nm = onehour.near_misses(m, p, sel, pop, among)
    return {"members": cells[members], "residents": pbest, "seed": hubs[s], "runs": runs, **nm,
            "computed": mx.computed - computed, "row_seconds": mx.seconds - row_seconds}


def write(T: int, a, mx: allpairs.Matrix, grid, f: dict, near: np.ndarray, worst: np.ndarray, t_start: float) -> None:
    """The city ``f`` (``search``) and its empty neighbours (``near``, their ``worst`` times) in the budget's folder."""
    out, cells, runs, short, pbest = scenarios.onehour_dir(minutes=T), allpairs.cells(), f["runs"], f["minutes_short"], f["residents"]
    pop, jobs = grid["pop"].to_numpy(float)[cells], grid["jobs"].to_numpy(float)[cells]
    gpts = grid_destinations().geometry
    lat, lon = gpts.y.to_numpy()[cells], gpts.x.to_numpy()[cells]
    inside = np.isin(cells, f["members"])
    out.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(runs).to_csv(out / "runs.csv", index=False)
    fillers, missed = near[worst < T], near[worst >= T]
    missed_short = (worst[worst >= T] - (T - 1)).astype(int)
    print(f"empty neighbouring cells: {len(fillers)} of {len(near)} within {T} min of every member, both ways")
    kind = np.where(pop > 0, "residents", "jobs only")
    table = pd.concat([
        pd.DataFrame({"cell": cells, "kind": kind, "lat": lat.round(6), "lon": lon.round(6), "pop": pop, "jobs": jobs,
                      "in_set": inside, "minutes_short": short, "conflicting_residents": f["conflicting_residents"].round()}),
        pd.DataFrame({"cell": fillers, "kind": "empty neighbour", "lat": gpts.y.to_numpy()[fillers].round(6),
                      "lon": gpts.x.to_numpy()[fillers].round(6), "pop": 0.0, "jobs": 0.0, "in_set": True,
                      "minutes_short": 0, "conflicting_residents": 0.0}),
        # tested and too far: shown as near misses rather than left blank
        pd.DataFrame({"cell": missed, "kind": "empty neighbour", "lat": gpts.y.to_numpy()[missed].round(6),
                      "lon": gpts.x.to_numpy()[missed].round(6), "pop": 0.0, "jobs": 0.0, "in_set": False,
                      "minutes_short": missed_short, "conflicting_residents": np.nan}),
    ])
    table.to_csv(out / "cells.csv", index=False)
    summary = {"minutes": T, "residents": pbest, "share": pbest / pop.sum(), "jobs": float(jobs[inside].sum()),
               "cells": int(inside.sum() + len(fillers)), "cells_populated": int((pop[inside] > 0).sum()),
               "cells_jobs_only": int((pop[inside] <= 0).sum()), "cells_empty_neighbours": int(len(fillers)),
               "best_seed": f["seed"], "settings": allpairs.settings(max_minutes=a.max_minutes),
               "scenario": config.SCENARIO, "scenario_label": scenarios.LABELS.get(config.SCENARIO, config.SCENARIO),
               "rows_computed_this_run": f["computed"], "row_seconds": round(f["row_seconds"]),
               "total_seconds": round(time.perf_counter() - t_start),  # the run's, its other budgets included
               "near_miss_residents": {f"{lo}-{hi} min": float(pop[(short >= lo) & (short <= hi)].sum())
                                       for lo, hi in ((1, 1), (2, 5), (6, 15))}}
    (out / "summary.json").write_text(json.dumps(summary, indent=1))
    from idf_transit import results

    results.record(results.onehour_name(config.SCENARIO, T) + ("_delays" if settings.current().model.delays else ""), results.onehour_headline(summary),
                   tables={"starts": pd.DataFrame(runs)})
    print(pd.DataFrame(runs).to_string(index=False, float_format="{:.3f}".format))
    print(f"\nbest: {pbest / 1e6:.3f} M residents ({summary['share']:.1%}), {int(inside.sum())} cells, "
          f"{summary['jobs'] / 1e6:.2f} M jobs ({summary['cells_jobs_only']} jobs-only cells), "
          f"+{len(fillers)} empty neighbours, from the {f['seed']} seed")
    print("near misses (residents): " + ", ".join(f"{k}: {v / 1e3:.0f}k" for k, v in summary["near_miss_residents"].items()))
    print(f"{f['computed']} rows computed in {f['row_seconds']:.0f} s; total {summary['total_seconds']} s → {out}")


if __name__ == "__main__":
    main()
