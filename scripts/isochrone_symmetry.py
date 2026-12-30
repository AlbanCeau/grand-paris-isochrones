"""Isochrones from a point against isochrones to a point (NOTES.md 2026-12-17, S1-S3).

    uv run python scripts/isochrone_symmetry.py [--scenario current] [--n 100] [--seed 17] [--area all|paris|petite_couronne]

Points: --n matrix cells drawn without replacement, probability proportional to residents. For each, its row
of the all-pairs matrix (times from it, leaving at random 08:00-09:00, median) against its column (times to it
from every cell, each origin leaving at random 08:00-09:00): the request flipped, not an "arrive by" search.
Per point: residents within 30, 45, 60 min both ways; the residents-weighted overlap (Jaccard) of the two
isochrones; per destination with residents or jobs, |from - to| in minutes (unreached: the matrix cap).
--area: draw only among the cells of those departments (75; 92, 93, 94); destinations stay the whole region.
Writes results/symmetry/<scenario>[-<area>].json (headline, per-point table) and results/symmetry/<scenario>_points.csv.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from idf_transit import allpairs, results
from idf_transit.census import load_grid

TS = (30, 45, 60)
AREAS = {"all": None, "paris": ("75",), "petite_couronne": ("92", "93", "94")}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", default="current")
    ap.add_argument("--n", type=int, default=100)
    ap.add_argument("--seed", type=int, default=17)
    ap.add_argument("--area", choices=list(AREAS), default="all")
    a = ap.parse_args()

    mx = allpairs.Matrix.open(a.scenario)
    cells = allpairs.cells()
    grid = load_grid()
    pop = grid["pop"].to_numpy(float)[cells]
    lat, lon = grid.geometry.centroid.to_crs(4326).y.to_numpy()[cells], grid.geometry.centroid.to_crs(4326).x.to_numpy()[cells]
    rng = np.random.default_rng(a.seed)
    w = pop.copy()
    if AREAS[a.area]:
        w[~np.isin(grid["departement"].astype(str).to_numpy()[cells], AREAS[a.area])] = 0
    pts = np.sort(rng.choice(len(cells), a.n, replace=False, p=w / w.sum()))
    name = a.scenario + ("" if a.area == "all" else f"-{a.area}")

    out = np.asarray(mx.m[pts]).astype(np.int16)  # (n, cells): from each point
    inn = np.asarray(mx.m[:, pts]).T.astype(np.int16)  # (n, cells): to each point
    rows = []
    for k, c in enumerate(pts):
        o, i = out[k], inn[k]
        r = {"cell": int(cells[c]), "lat": round(lat[c], 5), "lon": round(lon[c], 5), "residents_here": pop[c]}
        for T in TS:
            ro, ri = pop[o < T].sum(), pop[i < T].sum()
            both, either = pop[(o < T) & (i < T)].sum(), pop[(o < T) | (i < T)].sum()
            r |= {f"from_{T}": ro, f"to_{T}": ri, f"change_{T}": (ri / ro - 1) if ro else np.nan,
                  f"jaccard_{T}": both / either if either else np.nan}
        near = (o < 90) | (i < 90)  # destinations within 90 min one way or the other
        d = np.abs(o[near] - i[near])
        w = pop[near]
        r |= {"median_abs_diff": float(np.median(d)), "mean_abs_diff_residents": float((d * w).sum() / w.sum()),
              "share_within_5": float((d <= 5).mean()), "share_over_10": float((d > 10).mean()),
              "corr": float(np.corrcoef(o[near], i[near])[0, 1])}
        rows.append(r)
    t = pd.DataFrame(rows)

    def q(col):
        return {"median": t[col].median(), "p10": t[col].quantile(0.1), "p90": t[col].quantile(0.9)}

    for T in TS:
        t[f"abs_change_{T}"] = t[f"change_{T}"].abs()
    head = {"points": a.n, "seed": a.seed, "points_within_5pct_45": int((t.abs_change_45 < 0.05).sum()),
            **{f"abs_change_{T}": q(f"abs_change_{T}") for T in TS},
            **{f"to_minus_from_{T}_median": t[f"change_{T}"].median() for T in TS},
            "jaccard_45": q("jaccard_45"), "jaccard_60": q("jaccard_60"),
            "median_abs_diff": q("median_abs_diff"), "share_over_10": q("share_over_10"), "corr": q("corr")}
    Path("results/symmetry").mkdir(parents=True, exist_ok=True)
    t.to_csv(f"results/symmetry/{name}_points.csv", index=False, float_format="%.4f")
    results.record(f"symmetry/{name}", head, scenario=a.scenario, argv=f"--n {a.n} --seed {a.seed} --area {a.area}")

    pd.set_option("display.width", 200)
    print(f"{a.n} points ({name}), residents within T: to − from, relative")
    for T in TS:
        c = t[f"change_{T}"]
        print(f"  {T} min: median {c.median():+.1%}, |change| median {c.abs().median():.1%}, p90 {c.abs().quantile(.9):.1%}, "
              f"within 5%: {(c.abs() < .05).sum()}, Jaccard median {t[f'jaccard_{T}'].median():.3f} (p10 {t[f'jaccard_{T}'].quantile(.1):.3f})")
    print(f"per pair |from − to| (destinations within 90 min either way): median of medians {t.median_abs_diff.median():.1f} min, "
          f"share > 10 min median {t.share_over_10.median():.1%} (p90 {t.share_over_10.quantile(.9):.1%}), corr median {t["corr"].median():.3f}")
    worst = t.reindex(t.change_45.abs().sort_values(ascending=False).index).head(10)
    print("\nlargest 45-min gaps:")
    print(worst[["cell", "lat", "lon", "from_45", "to_45", "change_45", "jaccard_45", "median_abs_diff", "share_over_10"]]
          .round(3).to_string(index=False))


if __name__ == "__main__":
    main()
