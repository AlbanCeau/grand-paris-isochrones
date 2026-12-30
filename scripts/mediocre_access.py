"""How common is mediocre transit access, and how much does each network fix?

"Mediocre": fewer than ``--threshold`` residents and/or jobs reachable within
``--minutes`` by transit (reach curves of the all-pairs matrices). Residents are
counted where they live, by area (Paris, petite couronne, grande couronne), for
the current network and each scenario, with the residents a scenario lifts
above the line.

    uv run python scripts/mediocre_access.py [--minutes 45] [--threshold 500000] [--scenarios gpe2031]

Writes outputs/mediocre_access/<minutes>min_<threshold>.json. A baseline for
evaluating network upgrades (GPE, tram, bus: baselines/gpe/).
"""

from __future__ import annotations

import argparse
import json
import sys

import numpy as np

from idf_transit import allpairs
from idf_transit.census import load_grid
from idf_transit.config import OUTPUTS

AREAS = {"Paris": ("75",), "Petite couronne": ("92", "93", "94"), "Grande couronne": ("77", "78", "91", "95")}
TESTS = {
    "residents": lambda r, x: r[:, 0] < x,
    "jobs": lambda r, x: r[:, 1] < x,
    "residents_and_jobs_both": lambda r, x: (r[:, 0] < x) & (r[:, 1] < x),
    "residents_plus_jobs": lambda r, x: r.sum(1) < x,
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=int, default=45)
    ap.add_argument("--threshold", type=float, default=500_000)
    ap.add_argument("--scenarios", default="gpe2031")
    a = ap.parse_args()
    g = load_grid()
    c = allpairs.cells()
    pop = g["pop"].to_numpy()[c]
    dep = g["departement"].astype(str).to_numpy()[c]
    names = ["current", *a.scenarios.split(",")]
    reach = {}
    for n in names:
        mx = allpairs.Matrix.open(n)
        if not mx.reach_done.all():
            print(f"{n}: reach curves incomplete (idf-transit --scenario {n} allpairs)")
            return 1
        reach[n] = np.asarray(mx.reach[:, :, a.minutes - 1])  # "< minutes"
    out = {"minutes": a.minutes, "threshold": a.threshold, "tests": {}, "median_resident": {}}
    for test, f in TESTS.items():
        res = {}
        for area, deps in AREAS.items():
            m = np.isin(dep, deps)
            tot = pop[m].sum()
            base = f(reach["current"], a.threshold) & m
            row = {"residents": round(float(tot)), "current": round(float(pop[base].sum()))}
            for n in names[1:]:
                below = f(reach[n], a.threshold) & m
                row[n] = round(float(pop[below].sum()))
                row[f"{n}_lifted"] = round(float(pop[base & ~below].sum()))
            res[area] = row
        out["tests"][test] = res
    for area, deps in AREAS.items():
        m = np.isin(dep, deps)
        med = {}
        for n in names:
            for w, label in ((0, "residents"), (1, "jobs")):
                v = reach[n][m, w]
                o = np.argsort(v)
                cw = np.cumsum(pop[m][o]) / pop[m].sum()
                med[f"{n}_{label}"] = round(float(v[o][np.searchsorted(cw, 0.5)]))
        out["median_resident"][area] = med

    for test, res in out["tests"].items():
        print(f"\nfewer than {a.threshold / 1e3:.0f}k {test.replace('_', ' ')} within {a.minutes} min:")
        for area, row in res.items():
            cols = "   ".join(f"{n} {row[n] / 1e6:.2f} M ({row[n] / row['residents']:.0%})" for n in names)
            lifted = "   ".join(f"lifted by {n} {row[f'{n}_lifted'] / 1e3:.0f}k" for n in names[1:])
            print(f"  {area:16s} {cols}   {lifted}")
    print("\nmedian resident:", json.dumps(out["median_resident"], indent=1))
    d = OUTPUTS / "mediocre_access"
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{a.minutes}min_{int(a.threshold)}.json"
    path.write_text(json.dumps(out, indent=1))
    print(f"-> {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
