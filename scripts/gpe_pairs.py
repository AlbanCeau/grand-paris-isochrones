"""What the Grand Paris Express does for pairs of places in the petite couronne.

Every ordered pair (i, j) of 200 m cells with residents or jobs in Paris and the
petite couronne (75, 92, 93, 94; ``--no-paris`` for 92-94 only), i != j, is
weighted by
- residents x residents (pop_i * pop_j, time from i to j), or
- residents x jobs (pop_i * jobs_j, time from home i to job j),
and its travel time (median over 08:00-09:00, the all-pairs matrices) is
binned by minute, for the current network and each scenario. Also the time
gained per pair against the current network.

    uv run python scripts/gpe_pairs.py [--no-paris] [--scenarios gpe2027,gpe2029,gpe2031]

Writes outputs/gpe_pairs/<area>.json (histograms and summary); needs each
scenario's complete matrix (``idf-transit --scenario <s> allpairs``).
"""

from __future__ import annotations

import argparse
import json
import sys

import numpy as np

from idf_transit import allpairs
from idf_transit.census import load_grid
from idf_transit.config import OUTPUTS

UNREACHED = allpairs.UNREACHED
ROWS = 1024  # origins per chunk


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--no-paris", action="store_true", help="92, 93, 94 only")
    p.add_argument("--scenarios", default="l15s,gpe2027,gpe2029,gpe2031")
    a = p.parse_args()
    deps = ("92", "93", "94") if a.no_paris else allpairs.PETITE_COURONNE
    area = "pc_without_paris" if a.no_paris else "paris_pc"
    g = load_grid()
    cells = allpairs.cells()
    dep = g["departement"].astype(str).to_numpy()[cells]
    sel = np.flatnonzero(np.isin(dep, deps))  # matrix indices
    pop = g["pop"].to_numpy(float)[cells][sel]
    jobs = g["jobs"].to_numpy(float)[cells][sel]
    print(f"{area}: {len(sel):,} cells, {pop.sum() / 1e6:.2f} M residents, {jobs.sum() / 1e6:.2f} M jobs, "
          f"{len(sel) ** 2 / 1e6:.0f} M pairs")
    names = ["current", *a.scenarios.split(",")]
    mats = {}
    for n in names:
        mx = allpairs.Matrix.open(n)
        if not mx.done[sel].all():
            print(f"{n}: matrix incomplete for this area ({int(mx.done[sel].sum())}/{len(sel)} rows)")
            return 1
        mats[n] = mx
    W = {"pop_pop": pop, "pop_jobs": jobs}  # destination weights; origin weight = pop
    hist = {n: {w: np.zeros(256) for w in W} for n in names}
    gain = {n: {w: np.zeros(512) for w in W} for n in names[1:]}  # index 256 + (current - scenario)
    for r0 in range(0, len(sel), ROWS):
        rows = sel[r0:r0 + ROWS]
        diag = (np.arange(len(rows))[:, None] + r0) == np.arange(len(sel))[None, :]  # i == j
        ts = {n: np.asarray(mats[n].m[rows][:, sel]) for n in names}
        for w, dest in W.items():
            wt = np.outer(pop[r0:r0 + ROWS], dest)
            wt[diag] = 0
            for n in names:
                hist[n][w] += np.bincount(ts[n].ravel(), wt.ravel(), minlength=256)
            for n in names[1:]:
                d = ts["current"].astype(np.int16) - ts[n].astype(np.int16)
                # d = current - scenario; a pair newly within 120 min counts as faster by 255 - t
                gain[n][w] += np.bincount((d + 256).ravel(), wt.ravel(), minlength=512)
        print(f"  {min(r0 + ROWS, len(sel)):,}/{len(sel):,} rows", end="\r", flush=True)
    print()

    out = {"area": area, "departements": list(deps), "cells": int(len(sel)), "residents": pop.sum(),
           "jobs": jobs.sum(), "max_minutes": 120, "weights": {}}
    for w in W:
        summary = {}
        for n in names:
            h = hist[n][w]
            tot = h.sum()
            reach = h[:121]
            mean = (reach * np.arange(121)).sum() / reach.sum()
            cdf = np.cumsum(reach) / tot
            summary[n] = {"mean_min_reached": round(mean, 2), "median_min": int(np.searchsorted(cdf, 0.5)),
                          "share_unreached": round(h[UNREACHED] / tot, 5),
                          **{f"share_within_{t}": round(cdf[t - 1], 4) for t in (30, 45, 60, 90)}}
            if n != "current":
                gh = gain[n][w]
                summary[n]["share_faster"] = round(gh[257:].sum() / tot, 4)
                summary[n]["share_slower"] = round(gh[:256].sum() / tot, 5)
                summary[n]["share_gain_5min_plus"] = round(gh[261:].sum() / tot, 4)
                summary[n]["share_gain_10min_plus"] = round(gh[266:].sum() / tot, 4)
        out["weights"][w] = {"summary": summary,
                             "hist": {n: (hist[n][w][:121] / hist[n][w].sum()).round(7).tolist() + [
                                 round(hist[n][w][UNREACHED] / hist[n][w].sum(), 7)] for n in names},
                             "gain": {n: {"from": -60, "to": 120,
                                          "share": (gain[n][w][256 - 60:256 + 121] / gain[n][w].sum()).round(7).tolist()}
                                      for n in names[1:]}}
    path = OUTPUTS / "gpe_pairs" / f"{area}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=1))
    for w in W:
        print(f"\n{w}:")
        for n, s in out["weights"][w]["summary"].items():
            print(f"  {n:8s} " + " ".join(f"{k}={v}" for k, v in s.items()))
    print(f"\n-> {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
