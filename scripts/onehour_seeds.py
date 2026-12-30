"""One-hour cities grown from chosen seeds: does every local optimum end up
around Paris, or are there separate one-hour cities?

    IDF_SCENARIO=gpe2031 uv run python scripts/onehour_seeds.py [--seconds 30] [--seed NAME=lat,lon ...]
    uv run python scripts/onehour_seeds.py --scenario gpe2031 --line 15     # every station of a GPE line

Each seed gets the search of scripts/one_hour_city.py (peel and grow starts,
local search), without warm start: the best set containing that seed. The
sets are compared with the reference one-hour city (outputs/onehour[/<scenario>]):
overlap, residents in Paris, population centre. Writes
outputs/onehour[/<scenario>]/seeds/ (one CSV per seed, summary.csv, seeds.png); with --line,
seeds_l<line>/ (and a map of how often each cell is in a station's set).
"""

from __future__ import annotations

import argparse
import dataclasses
import logging
import time

import numpy as np
import pandas as pd

from idf_transit import allpairs, onehour, runs, scenarios, settings
from idf_transit.census import grid_index, load_grid
from idf_transit.config import CRS_GRID

# default seeds: Saint-Denis Pleyel, Arcueil - Cachan, La Défense (SGP station points)
DEFAULT = {"Saint-Denis Pleyel": "GA33", "Arcueil - Cachan": "GA18", "La Défense": "GA28"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", action="append", default=[], help="NAME=lat,lon (default: the three above)")
    ap.add_argument("--seconds", type=float, default=30, help="local search budget per start")
    ap.add_argument("--minutes", type=int, default=onehour.T)
    ap.add_argument("--line", help="every station of this GPE line (GPE 2031 geometry) as a seed, e.g. 15")
    ap.add_argument("--exclude-paris", action="store_true",
                    help="no cell of Paris (75) in any set: what forms around each seed without Paris")
    runs.add_arguments(ap)
    settings.add_arguments(ap)
    a = ap.parse_args()
    settings.from_arguments(a)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")

    if a.line:  # the line's stations, from the scenario geometry
        st = [f for f in scenarios.lines_geojson("gpe2031")["features"]
              if f["properties"]["kind"] == "station" and a.line in f["properties"]["lines"].split()]
        seeds = {}
        for f in st:
            name = f["properties"].get("name") or f["properties"].get("id")
            seeds[name if name not in seeds else f"{name} ({len(seeds)})"] = (f["geometry"]["coordinates"][1],
                                                                              f["geometry"]["coordinates"][0])
        print(f"line {a.line}: {len(seeds)} stations as seeds")
    elif a.seed:
        seeds = {k: tuple(map(float, v.split(","))) for k, v in (s.split("=", 1) for s in a.seed)}
    else:
        st = scenarios.stations()
        seeds = {k: (st.loc[c].lat, st.loc[c].lon) for k, c in DEFAULT.items()}
    T = a.minutes
    mx = allpairs.Matrix.open()
    m, cells = mx.m, allpairs.cells()
    grid = load_grid()
    pop = grid["pop"].to_numpy(float)[cells]
    cen = grid.geometry.centroid
    cx, cy = cen.x.to_numpy()[cells], cen.y.to_numpy()[cells]
    paris = grid["commune"].astype(str).str.startswith("75").to_numpy()[cells]
    base = f"seeds_l{a.line}" if a.line else "seeds"
    out_dir = runs.out_dir(scenarios.onehour_dir() / ((base if T == onehour.T else f"{base}_{T}min")
                                                      + ("_no_paris" if a.exclude_paris else "")), a, "onehour_seeds")
    import geopandas as gpd

    chatelet = gpd.GeoSeries(gpd.points_from_xy([2.3470], [48.8620]), crs=4326).to_crs(CRS_GRID).iloc[0]
    sets, seed_xy = {}, {}
    # the reference: the same search from Châtelet at this cutoff
    # the reference: the same search from Châtelet at this cutoff (not with Paris excluded)
    for name, (lat, lon) in (({} if a.exclude_paris else {"Châtelet (reference)": (48.8620, 2.3470)}) | seeds).items():
        p = gpd.GeoSeries(gpd.points_from_xy([lon], [lat]), crs=4326).to_crs(CRS_GRID).iloc[0]
        s = int(np.argmin(np.hypot(cx - p.x, cy - p.y)))
        seed_xy[name] = (p.x, p.y)
        t = time.perf_counter()
        prob = onehour.Problem.around(m, pop, s, T, ensure=mx.ensure)
        if a.exclude_paris:  # drop Paris from the candidates (the seed, outside Paris, stays)
            out = ~paris[prob.cells]
            prob = dataclasses.replace(prob, cand=prob.cand & out, ball=prob.ball & out)
        best = None
        for start in (onehour.peel(prob), onehour.peel(prob, prob.ball)):
            sel = onehour.improve(prob, start, seconds=a.seconds)
            assert prob.feasible(sel)
            if best is None or prob.population(sel) > prob.population(best):
                best = sel
        sets[name] = prob.cells[best]
        if s not in sets[name]:  # compatible with every candidate by construction: always addable
            sets[name] = np.append(sets[name], s)
        print(f"{name}: {prob.cand.sum()} candidates, {prob.population(best) / 1e6:.3f} M residents "
              f"({time.perf_counter() - t:.0f} s)", flush=True)

    ref_members = sets.get("Châtelet (reference)", next(iter(sets.values())))
    rows = []
    for name, mem in sets.items():
        w = pop[mem]
        both = np.intersect1d(mem, ref_members)
        gx, gy = np.average(cx[mem], weights=w + 1e-9), np.average(cy[mem], weights=w + 1e-9)
        rows.append({"seed": name, "residents_M": round(w.sum() / 1e6, 3), "cells": len(mem),
                     "paris_share": round(float(w[paris[mem]].sum() / w.sum()), 3),
                     "shared_with_reference_M": round(float(pop[both].sum() / 1e6), 3),
                     "share_shared": round(float(pop[both].sum() / w.sum()), 3),
                     "contains_chatelet": bool(np.hypot(cx[mem] - chatelet.x, cy[mem] - chatelet.y).min() < 300),
                     "seed_km_from_chatelet": round(float(np.hypot(seed_xy[name][0] - chatelet.x,
                                                                   seed_xy[name][1] - chatelet.y) / 1000), 1),
                     "centre_km_from_chatelet": round(float(np.hypot(gx - chatelet.x, gy - chatelet.y) / 1000), 1),
                     "centre_km_from_seed": round(float(np.hypot(gx - seed_xy[name][0], gy - seed_xy[name][1]) / 1000), 1),
                     "mean_km_from_own_centre": round(float(np.average(np.hypot(cx[mem] - gx, cy[mem] - gy), weights=w + 1e-9) / 1000), 1)})
        pd.DataFrame({"cell": cells[mem], "pop": w}).to_csv(out_dir / f"{name.split(' (')[0].replace(' ', '_')}.csv",
                                                             index=False)
    summary = pd.DataFrame(rows)
    summary.to_csv(out_dir / "summary.csv", index=False)
    print(summary.to_string(index=False))
    # residents shared by each pair of sets, as a share of the smaller one
    names = list(sets)
    shared = pd.DataFrame([[pop[np.intersect1d(sets[a_], sets[b_])].sum() / min(pop[sets[a_]].sum(), pop[sets[b_]].sum())
                            for b_ in names] for a_ in names], index=names, columns=[n.split(" (")[0] for n in names])
    print("\nresidents shared by each pair (share of the smaller set):")
    print(shared.round(2).to_string())
    if len(sets) <= 4:
        _plot(sets, cells, grid, out_dir / "seeds.png", T)
    else:
        _plot_many(sets, seed_xy, cells, grid, out_dir / "seeds.png", T, a.line)
    from idf_transit import config, results

    if a.line:
        results.record(f"onehour/seeds-l{a.line}-{config.SCENARIO}" + ("" if T == onehour.T else f"-{T}min"),
                       {"seeds": len(summary) - 1, "residents_M_median": float(summary.residents_M[1:].median()),
                        "paris_share_median": float(summary.paris_share[1:].median()),
                        "share_shared_median": float(summary.share_shared[1:].median()),
                        "contains_chatelet": int(summary.contains_chatelet[1:].sum()),
                        "seed_km_median": float(summary.seed_km_from_chatelet[1:].median()),
                        "centre_km_median": float(summary.centre_km_from_chatelet[1:].median())},
                       tables={"seeds": summary})


def _plot(sets, cells, grid, path, T):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from idf_transit import layers

    ix, iy, x0, y0 = grid_index()
    deps = layers.load_departements().to_crs(CRS_GRID)
    ref = sets.get("Châtelet (reference)", np.empty(0, np.int64))  # none with Paris excluded: all orange
    every = cells[np.unique(np.concatenate(list(sets.values())))]
    xs, ys = x0 + 200 * ix[every], y0 + 200 * iy[every]
    zoom = (xs.min() - 5e3, xs.max() + 5e3, ys.min() - 5e3, ys.max() + 5e3)
    fig, axes = plt.subplots(2, 2, figsize=(11, 10), dpi=130)
    for ax in axes.ravel()[len(sets):]:
        ax.set_axis_off()
    for ax, (name, mem) in zip(axes.ravel(), sets.items()):
        img = np.full((iy.max() + 1, ix.max() + 1), np.nan)
        g = cells[mem]
        img[iy[g], ix[g]] = np.where(np.isin(mem, ref), 1, 0)  # 1: also in the reference set
        ext = [x0, x0 + 200 * img.shape[1], y0, y0 + 200 * img.shape[0]]
        ax.imshow(img, origin="lower", extent=ext, cmap=matplotlib.colors.ListedColormap(["#d94801", "#0b6e4f"]),
                  vmin=0, vmax=1, interpolation="nearest")
        deps.boundary.plot(ax=ax, color="#4a4a4a", linewidth=0.5)
        ax.set_xlim(zoom[0], zoom[1])
        ax.set_ylim(zoom[2], zoom[3])
        ax.set_axis_off()
        ax.set_title(name, fontsize=11, loc="left")
    fig.suptitle(f"{T}-minute cities grown from different seeds (green: also in the Châtelet set, orange: not)",
                 fontsize=11)
    fig.tight_layout()
    fig.savefig(path)
    print("→", path)


def _plot_many(sets, seed_xy, cells, grid, path, T, line):
    """Many seeds: how many of the stations' sets each cell is in, the stations marked."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from idf_transit import layers

    ix, iy, x0, y0 = grid_index()
    deps = layers.load_departements().to_crs(CRS_GRID)
    names = [n for n in sets if not n.startswith("Châtelet")]
    count = np.zeros((iy.max() + 1, ix.max() + 1))
    for n in names:
        g = cells[sets[n]]
        count[iy[g], ix[g]] += 1
    count[count == 0] = np.nan
    every = cells[np.unique(np.concatenate([sets[n] for n in names]))]
    xs, ys = x0 + 200 * ix[every], y0 + 200 * iy[every]
    fig, ax = plt.subplots(figsize=(9, 8), dpi=130)
    ext = [x0, x0 + 200 * count.shape[1], y0, y0 + 200 * count.shape[0]]
    im = ax.imshow(count / len(names), origin="lower", extent=ext, cmap="viridis", vmin=0, vmax=1, interpolation="nearest")
    deps.boundary.plot(ax=ax, color="#4a4a4a", linewidth=0.5)
    sx, sy = zip(*(seed_xy[n] for n in names))
    ax.scatter(sx, sy, s=14, c="#ff3b30", edgecolors="white", linewidths=0.6, zorder=3, label=f"line {line} stations (seeds)")
    ax.set_xlim(min(xs.min(), min(sx)) - 4e3, max(xs.max(), max(sx)) + 4e3)
    ax.set_ylim(min(ys.min(), min(sy)) - 4e3, max(ys.max(), max(sy)) + 4e3)
    ax.set_axis_off()
    ax.legend(loc="lower left", fontsize=9)
    fig.colorbar(im, ax=ax, shrink=0.6, label=f"share of the {len(names)} stations' {T}-min cities containing the cell")
    ax.set_title(f"{T}-minute cities containing each line {line} station", fontsize=11, loc="left")
    fig.tight_layout()
    fig.savefig(path)
    print("→", path)


if __name__ == "__main__":
    main()
