"""Worst trips within the petite couronne (92, 93, 94), today and with the full GPE (NOTES.md, R3).

For each populated petite couronne cell, over the trips to the other populated petite couronne cells (all-pairs
matrix, 08:00-09:00 median; unreached = over 120 min, counted as 121): the 99th (near-worst), 90th and 50th
percentiles weighted by the destinations' residents. The strict worst trip is not used: every cell has some
petite couronne destination over 120 min (isolated cells). Maps (today, GPE, minutes saved) of the 99th and 90th.

    uv run python scripts/pc_worst_trips.py

Writes results/pc_worst_trips/{cells.csv,map_p90.png,map_p99.png} and results/pc_worst_trips.json.
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from idf_transit import allpairs, results
from idf_transit.areas import ROWS, UNREACHED, areas
from idf_transit.census import load_grid

OUT = Path("results/pc_worst_trips")
CAP = 121


def per_origin(mx, pc, pop):
    w = pop[pc]
    out = np.zeros((len(pc), 3))
    for a in range(0, len(pc), ROWS):
        rows = pc[a:a + ROWS]
        m = np.asarray(mx.m[rows])[:, pc].astype(np.int16)
        m[m >= UNREACHED] = CAP
        m[rows[:, None] == pc[None]] = -1  # self: left out
        # weighted percentiles via histogram over minutes 0..CAP
        h = np.zeros((len(rows), CAP + 2))
        r = np.broadcast_to(np.arange(len(rows))[:, None], m.shape)
        ok = m >= 0
        np.add.at(h, (r[ok], m[ok]), np.broadcast_to(w[None], m.shape)[ok])
        c = np.cumsum(h, 1) / h.sum(1, keepdims=True)
        out[a:a + ROWS, 0] = (c < 0.99).sum(1)
        out[a:a + ROWS, 1] = (c < 0.9).sum(1)
        out[a:a + ROWS, 2] = (c < 0.5).sum(1)
    return out


def main():
    g = load_grid()
    order = allpairs.cells()
    pos_of = np.full(len(g), -1)
    pos_of[order] = np.arange(len(order))
    pop = g["pop"].to_numpy()[order].astype(float)
    p = pos_of[areas(g, "current")["petite_couronne"][0]]
    p = p[p >= 0]
    pc = np.sort(p[pop[p] > 0])
    res = {}
    for net in ("current", "gpe2031"):
        res[net] = per_origin(allpairs.Matrix.open(None if net == "current" else net), pc, pop)
        print(net, file=sys.stderr, flush=True)
    gi = order[pc]
    d = pd.DataFrame({"cell": gi, "x": g["x"].to_numpy()[gi] + 100, "y": g["y"].to_numpy()[gi] + 100,
                      "dept": g["departement"].astype(str).to_numpy()[gi], "pop": pop[pc]})
    for net, r in res.items():
        d[f"p99_{net}"], d[f"p90_{net}"], d[f"p50_{net}"] = r.T
    OUT.mkdir(parents=True, exist_ok=True)
    d.to_csv(OUT / "cells.csv", index=False)

    def wq(v, q):
        i = np.argsort(v)
        c = np.cumsum(d["pop"].to_numpy()[i])
        return float(v[i][np.searchsorted(c, q * c[-1])])

    head = {}
    for k in ("p50", "p90", "p99"):
        for net in ("current", "gpe2031"):
            v = d[f"{k}_{net}"].to_numpy()
            head[f"{k}_{net}"] = {"median_resident": wq(v, 0.5), "worst_decile_resident": wq(v, 0.9),
                                  "best_decile_resident": wq(v, 0.1), "mean": round(float(np.average(v, weights=d["pop"])), 1)}
        sv = (d[f"{k}_current"] - d[f"{k}_gpe2031"]).to_numpy()
        head[f"{k}_saved"] = {"median_resident": wq(sv, 0.5), "p10": wq(sv, 0.1), "p90": wq(sv, 0.9),
                              "share_saving_10": round(float(d["pop"][sv >= 10].sum() / d["pop"].sum()), 3)}
    for k in ("p99", "p90"):
        head[f"residents_{k}_over_90_min"] = {net: round(float(d["pop"][d[f"{k}_{net}"] > 90].sum()) / 1e6, 2)
                                              for net in ("current", "gpe2031")}
    print(pd.DataFrame(head).T.to_string())
    results.record("pc_worst_trips", head, cells=len(d))
    plot(d)


def plot(d):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from idf_transit import layers

    try:
        r = layers.load_roads()
        ring = r[r["name"] == "Boulevard Périphérique Intérieur"].to_crs(3035)
    except Exception:
        ring = None
    for k, lo, hi in (("p90", 40, 110), ("p99", 60, 121)):
        fig, axes = plt.subplots(1, 3, figsize=(18, 6.4))
        for ax, col, title, cmap, vmin, vmax in (
                (axes[0], f"{k}_current", "Today", "magma_r", lo, hi),
                (axes[1], f"{k}_gpe2031", "Full GPE (2031)", "magma_r", lo, hi),
                (axes[2], None, "Minutes saved", "viridis", 0, 30)):
            v = d[col] if col else d[f"{k}_current"] - d[f"{k}_gpe2031"]
            sc = ax.scatter(d.x, d.y, c=v, s=1.6, marker="s", cmap=cmap, vmin=vmin, vmax=vmax, lw=0)
            if ring is not None:
                ring.plot(ax=ax, color="k", lw=0.6)
            ax.set_title(title)
            ax.set_aspect("equal")
            ax.axis("off")
            fig.colorbar(sc, ax=ax, shrink=0.7, label="min")
        what = "90th percentile" if k == "p90" else "99th percentile (near-worst)"
        fig.suptitle(f"Petite couronne: {what} trip time to the rest of the petite couronne (residents), 08:00-09:00"
                     + (" (121 = over 120 min)" if k == "p99" else ""))
        fig.tight_layout()
        fig.savefig(OUT / f"map_{k}.png", dpi=110)
        plt.close(fig)


if __name__ == "__main__":
    main()
