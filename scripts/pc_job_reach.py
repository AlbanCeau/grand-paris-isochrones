"""Jobs reachable within 30, 45 and 60 min for petite couronne residents, today and with the full GPE, against
the Paris (inside the périphérique) distribution. NOTES.md, 2026-12-13, R1/R2.

    uv run python scripts/pc_job_reach.py
"""

from __future__ import annotations

import numpy as np

from idf_transit import allpairs
from idf_transit.areas import areas, reach
from idf_transit.census import load_grid
from idf_transit.stats import wquantile_mid as wq


def main() -> None:
    g = load_grid()
    order = allpairs.cells()
    pos_of = np.full(len(g), -1)
    pos_of[order] = np.arange(len(order))
    pop = g["pop"].to_numpy()[order].astype(float)
    jobs = g["jobs"].to_numpy()[order].astype(float)
    print("jobs: total region", g.jobs.sum() / 1e6, "in matrix", jobs.sum() / 1e6, "residents", pop.sum() / 1e6)
    ar = areas(g, "current")

    def popd(k):
        p = pos_of[ar[k][0]]
        p = p[p >= 0]
        return np.sort(p[pop[p] > 0])

    P, PC = popd("paris_inside_peripherique"), popd("petite_couronne")
    Rp = reach(allpairs.Matrix.open(None), P, pop, jobs)[:, :, 1]
    Rc = reach(allpairs.Matrix.open(None), PC, pop, jobs)[:, :, 1]
    Rg = reach(allpairs.Matrix.open("gpe2031"), PC, pop, jobs)[:, :, 1]
    Rpg = reach(allpairs.Matrix.open("gpe2031"), P, pop, jobs)[:, :, 1]
    wp, wc = pop[P], pop[PC]
    for k, T in enumerate((30, 45, 60)):
        p10, p25, p50 = (wq(Rp[:, k], wp, q) for q in (0.1, 0.25, 0.5))
        print(f"{T} min jobs: Paris median {p50/1e6:.2f}M (GPE {wq(Rpg[:,k],wp,.5)/1e6:.2f}), "
              f"share of all jobs {p50/jobs.sum():.0%}")
        print(f"   PC median today {wq(Rc[:,k],wc,.5)/1e6:.2f}M -> GPE {wq(Rg[:,k],wc,.5)/1e6:.2f}M; "
              f"mean {np.average(Rc[:,k],weights=wc)/1e6:.2f} -> {np.average(Rg[:,k],weights=wc)/1e6:.2f}")
        for name, thr in (("Paris p10", p10), ("Paris p25", p25), ("Paris median", p50), ("1M jobs", 1e6),
                          ("half of all jobs", jobs.sum() / 2)):
            print(f"   PC residents >= {name} ({thr/1e6:.2f}M): {wc[Rc[:,k]>=thr].sum()/1e6:.2f}M -> "
                  f"{wc[Rg[:,k]>=thr].sum()/1e6:.2f}M of {wc.sum()/1e6:.2f}M; "
                  f"Paris {wp[Rp[:,k]>=thr].sum()/1e6:.2f}M of {wp.sum()/1e6:.2f}M")


if __name__ == "__main__":
    main()
