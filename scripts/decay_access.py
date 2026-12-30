"""GPE gains with travel-time decay instead of a cut-off: each reachable resident or job is
weighted by f(t), how willing people are to make a t-minute trip, so long trips count little.

A(origin) = sum over t of f(t) x (people first reachable at t minutes), from the reach curves
(minute steps up to 120). Decay shapes: exponential exp(-t / tau) for tau = 15, 25, 40 min,
and a logistic halving at 45 min (slope 8 min). Residents-weighted mean over origins, now and
with a scenario; to be calibrated later on observed commutes (INSEE MOBPRO, ticket #12).

    uv run python scripts/decay_access.py [--scenario gpe2031]

Writes outputs/common_reach/decay_access.json.
"""

from __future__ import annotations

import argparse
import json
import sys

import numpy as np

from idf_transit import allpairs, runs
from idf_transit.census import load_grid
from idf_transit.config import OUTPUTS

T = np.arange(1, 121)  # reach[:, :, t - 1] = within t minutes ("< t")
SHAPES = {f"exp tau={tau}": np.exp(-(T - 0.5) / tau) for tau in (15, 25, 40)}
SHAPES["logistic half at 45 min"] = 1 / (1 + np.exp((T - 0.5 - 45) / 8))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", default="gpe2031")
    runs.add_arguments(ap)
    a = ap.parse_args()
    out_dir = runs.out_dir(OUTPUTS / "common_reach", a, "decay_access")
    g = load_grid()
    mc = allpairs.cells()
    pop = g["pop"].to_numpy(float)[mc]
    dep = g["departement"].astype(str).to_numpy()[mc]
    R = {n: np.asarray(allpairs.Matrix.open(n).reach) for n in ("current", a.scenario)}
    out = {}
    for area, m in (("Île-de-France", pop > 0), ("Petite couronne", np.isin(dep, ("92", "93", "94")) & (pop > 0)),
                    ("Paris", (dep == "75") & (pop > 0)), ("Grande couronne", ~np.isin(dep, ("75", "92", "93", "94")) & (pop > 0))):
        w = pop[m]
        out[area] = {}
        for k, what in ((0, "residents"), (1, "jobs")):
            for name, f in SHAPES.items():
                vals = {}
                for n, r in R.items():
                    new = np.diff(r[m, k, :], axis=1, prepend=0)  # people first reached at each minute
                    vals[n] = float(np.average(new @ f, weights=w))
                gain = vals[a.scenario] - vals["current"]
                out[area][f"{what}, {name}"] = {"now": vals["current"], "scenario": vals[a.scenario], "gain": gain,
                                                "relative": gain / vals["current"]}
    for area, rows in out.items():
        print(f"\n{area}: average resident, decay-weighted access (now -> {a.scenario}, gain)")
        for key, r in rows.items():
            print(f"  {key:36s} {r['now'] / 1e3:8.0f}k -> {r['scenario'] / 1e3:8.0f}k   +{r['gain'] / 1e3:6.0f}k (+{r['relative']:.1%})")
    (out_dir / "decay_access.json").write_text(json.dumps(out, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
