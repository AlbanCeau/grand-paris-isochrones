"""Where does a suburban resident's reach come from: the core or the arcs around them?

For every origin cell in the petite couronne (92/93/94), residents reachable within
--minutes by transit, split by destination: Paris, and the rest of the region (the
"arcs"); now and with a scenario; residents-weighted over origins. Also the relative gain
per origin and how much of it comes from each part.

    uv run python scripts/reach_split.py [--minutes 45] [--scenario gpe2031]

Writes outputs/common_reach/reach_split.json.
"""

from __future__ import annotations

import argparse
import json
import sys

import numpy as np

from idf_transit import allpairs, runs
from idf_transit.census import load_grid
from idf_transit.config import OUTPUTS


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=int, default=45)
    ap.add_argument("--scenario", default="gpe2031")
    runs.add_arguments(ap)
    a = ap.parse_args()
    out_dir = runs.out_dir(OUTPUTS / "common_reach", a, "reach_split")
    g = load_grid()
    mc = allpairs.cells()
    pop = g["pop"].to_numpy(float)[mc]
    dep = g["departement"].astype(str).to_numpy()[mc]
    paris = dep == "75"
    origins = np.flatnonzero(np.isin(dep, ("92", "93", "94")) & (pop > 0))
    res = {}
    for n in ("current", a.scenario):
        mx = allpairs.Matrix.open(n)
        core, arcs = np.zeros(len(origins)), np.zeros(len(origins))
        for k in range(0, len(origins), 2048):
            r = origins[k:k + 2048]
            within = np.asarray(mx.m[r]) < a.minutes
            core[k:k + 2048] = within[:, paris] @ pop[paris]
            arcs[k:k + 2048] = within[:, ~paris] @ pop[~paris]
        res[n] = (core, arcs)
    w = pop[origins]
    (c0, a0), (c1, a1) = res["current"], res[a.scenario]
    t0, t1 = c0 + a0, c1 + a1
    mean = lambda x: float(np.average(x, weights=w))  # noqa: E731
    gain = t1 - t0
    rel = np.where(t0 > 0, gain / np.maximum(t0, 1), np.nan)
    out = {"minutes": a.minutes, "scenario": a.scenario, "origins": int(len(origins)), "residents": float(w.sum()),
           "paris_population": float(pop[paris].sum()),
           "mean_reach_now": {"paris": mean(c0), "rest": mean(a0), "total": mean(t0)},
           "mean_reach_scenario": {"paris": mean(c1), "rest": mean(a1), "total": mean(t1)},
           "mean_gain": {"paris": mean(c1 - c0), "rest": mean(a1 - a0), "total": mean(gain)},
           "share_of_reach_from_paris_now": mean(c0) / mean(t0),
           "share_of_residents_reaching_half_of_paris_now": float(w[c0 >= pop[paris].sum() / 2].sum() / w.sum()),
           "relative_gain_quantiles": {f"p{q}": float(np.nanquantile(rel, q / 100)) for q in (25, 50, 75, 90)},
           "share_of_residents_gaining_50pct_or_more": float(w[rel >= 0.5].sum() / w.sum()),
           "max_rest_reach_scenario": float(a1.max())}
    m0, m1, mg = out["mean_reach_now"], out["mean_reach_scenario"], out["mean_gain"]
    print(f"Petite couronne residents ({w.sum() / 1e6:.2f} M), residents reachable within {a.minutes} min, mean:")
    print(f"  now:  Paris {m0['paris'] / 1e6:.2f} M + rest {m0['rest'] / 1e6:.2f} M = {m0['total'] / 1e6:.2f} M "
          f"({out['share_of_reach_from_paris_now']:.0%} from Paris)")
    print(f"  {a.scenario}: Paris {m1['paris'] / 1e6:.2f} M + rest {m1['rest'] / 1e6:.2f} M = {m1['total'] / 1e6:.2f} M")
    print(f"  gain: Paris +{mg['paris'] / 1e6:.2f} M, rest +{mg['rest'] / 1e6:.2f} M, total +{mg['total'] / 1e6:.2f} M "
          f"(+{mg['total'] / m0['total']:.0%}); {mg['rest'] / mg['total']:.0%} of the gain from outside Paris")
    print(f"  relative gain per resident: median +{out['relative_gain_quantiles']['p50']:.0%}, p75 "
          f"+{out['relative_gain_quantiles']['p75']:.0%}, p90 +{out['relative_gain_quantiles']['p90']:.0%}; "
          f"{out['share_of_residents_gaining_50pct_or_more']:.0%} of residents gain 50% or more")
    print(f"  {out['share_of_residents_reaching_half_of_paris_now']:.0%} of them already reach half of Paris's "
          f"{pop[paris].sum() / 1e6:.2f} M residents within {a.minutes} min; the largest non-Paris reach of any "
          f"origin with {a.scenario}: {a1.max() / 1e6:.2f} M")
    (out_dir / "reach_split.json").write_text(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
