"""The "intersection of everyone's isochrones", made usable: for each destination cell,
the time within which a given share of the region's residents can reach it by transit.

The strict intersection (cells within T of every resident) is empty: remote villages are
beyond 120 min of everything. Instead, per destination j, the distribution of inbound
times m[i, j] over origins i weighted by their residents: the median (half of
Île-de-France's residents reach j within that time), the 75th and 90th percentiles,
and the residents who reach j within 30 / 45 / 60 min. One pass over the all-pairs matrix,
row block by row block (a histogram per destination: 121 minutes + unreached).

    uv run python scripts/common_reach.py [--scenario current]

Writes outputs/common_reach/<scenario>.npz (arrays over load_grid() cells, NaN where not
a matrix cell).
"""

from __future__ import annotations

import argparse
import sys
import time

import numpy as np

from idf_transit import allpairs
from idf_transit.census import load_grid
from idf_transit.config import OUTPUTS

BLOCK = 1024
PCTS = (50, 75, 90)
WITHIN = (30, 45, 60)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", default="current")
    a = ap.parse_args()
    g = load_grid()
    mc = allpairs.cells()
    pop = g["pop"].to_numpy(float)[mc]
    mx = allpairs.Matrix.open(a.scenario)
    if not mx.done.all():
        print("matrix incomplete")
        return 1
    n = len(mc)
    hist = np.zeros(n * 256)
    origins = np.flatnonzero(pop > 0)
    t0 = time.perf_counter()
    for k in range(0, len(origins), BLOCK):
        rows = origins[k:k + BLOCK]
        block = np.asarray(mx.m[rows])  # (rows, n) uint8 minutes, 255 = beyond 120
        key = block.astype(np.int64) * n + np.arange(n)[None, :]  # bin = minute * n + destination
        hist += np.bincount(key.ravel(), weights=np.repeat(pop[rows], n), minlength=n * 256)
        print(f"  {min(k + BLOCK, len(origins)):,}/{len(origins):,} origin rows, {time.perf_counter() - t0:.0f} s",
              end="\r", flush=True)
    print()
    h = hist.reshape(256, n)  # [minute, destination]
    cum = np.cumsum(h[:121], axis=0) / pop.sum()  # share of residents reaching j within <= t
    out = {}
    for p in PCTS:
        t = (cum >= p / 100).argmax(axis=0).astype(float)
        t[cum[-1] < p / 100] = np.nan  # not reached by that share within 120 min
        out[f"p{p}_min"] = t
    for w in WITHIN:
        out[f"residents_within_{w}"] = h[:w].sum(axis=0)  # "< w" minutes
    full = {k: np.full(len(g), np.nan) for k in out}
    for k, v in out.items():
        full[k][mc] = v
    d = OUTPUTS / "common_reach"
    d.mkdir(parents=True, exist_ok=True)
    np.savez(d / f"{a.scenario}.npz", **full)
    m = full["p50_min"]
    print(f"median inbound time (half of the region's residents reach the cell): best {np.nanmin(m):.0f} min; "
          f"cells within 40 / 45 / 50 min: {(m <= 40).sum()}, {(m <= 45).sum()}, {(m <= 50).sum()}")
    print(f"-> {d / (a.scenario + '.npz')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
