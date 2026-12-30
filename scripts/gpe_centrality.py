"""Does the Grand Paris Express give any place outside Paris a centrality that matches Paris?

Centrality: the common reach (scripts/common_reach.py) per tile: residents of the region who
reach it within 45 min by transit, and the time within which half of them reach it. For
tiles outside Paris (with residents or jobs), now and with a scenario: how many residents
live in tiles at least as central as the Paris tiles at given percentiles (residents-weighted:
the 10th percentile = Paris's least central tenth), the best tiles outside Paris and the
biggest gains, by commune.

    uv run python scripts/common_reach.py --scenario gpe2031 && uv run python scripts/gpe_centrality.py

Writes outputs/common_reach/gpe_centrality.json.
"""

from __future__ import annotations

import argparse
import json
import sys

import numpy as np
import pandas as pd

from idf_transit import runs
from idf_transit.census import load_grid
from idf_transit.config import COMMUNES_IDF, OUTPUTS
from idf_transit.stats import wquantile


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", default="gpe2031")
    runs.add_arguments(ap)
    a = ap.parse_args()
    out_dir = runs.out_dir(OUTPUTS / "common_reach", a, "gpe_centrality")
    g = load_grid()
    pop, jobs = g["pop"].to_numpy(float), g["jobs"].to_numpy(float)
    dep = g["departement"].astype(str).to_numpy()
    names = pd.read_parquet(COMMUNES_IDF, columns=["code", "nom"]).set_index("code").nom
    com = g["commune"].astype(str).to_numpy()
    nets = {n: np.load(OUTPUTS / "common_reach" / f"{n}.npz") for n in ("current", a.scenario)}
    lived = (pop > 0) | (jobs > 0)
    paris = (dep == "75") & (pop > 0)
    out_p = ~(dep == "75") & lived
    out = {"scenario": a.scenario, "thresholds": {}, "best_outside_paris": {}, "gains": {}}

    for measure, label, better in (("residents_within_45", "residents reaching it within 45 min", "high"),
                                   ("p50_min", "minutes for half the region to reach it", "low")):
        print(f"\n== {label}")
        for n, z in nets.items():
            x = np.nan_to_num(z[measure], nan=0 if better == "high" else 999)
            print(f"  {n:8s} Paris tiles (residents-weighted) p10 {wquantile(x[paris], pop[paris], .1):,.0f}, "
                  f"p25 {wquantile(x[paris], pop[paris], .25):,.0f}, median {wquantile(x[paris], pop[paris], .5):,.0f}")
        for q in (0.1, 0.25, 0.5):
            row = {}
            for n, z in nets.items():
                x = np.nan_to_num(z[measure], nan=0 if better == "high" else 999)
                ref = wquantile(np.nan_to_num(nets["current"][measure], nan=0 if better == "high" else 999)[paris], pop[paris], q)
                m = out_p & ((x >= ref) if better == "high" else (x <= ref))
                row[n] = {"tiles": int(m.sum()), "residents": round(float(pop[m].sum())), "jobs": round(float(jobs[m].sum()))}
            out["thresholds"][f"{measure}_paris_p{int(q * 100)}"] = row
            print(f"  outside Paris, at least as central as Paris's p{int(q * 100)} (today's Paris): " +
                  ", ".join(f"{n} {r['tiles']} tiles, {r['residents'] / 1e3:.0f}k residents, {r['jobs'] / 1e3:.0f}k jobs"
                            for n, r in row.items()))

    # best tiles outside Paris, by commune (residents reaching within 45 min)
    print("\n== communes outside Paris with the most central tile (residents reaching it within 45 min)")
    for n, z in nets.items():
        x = np.nan_to_num(z["residents_within_45"])
        df = pd.DataFrame({"code": com[out_p], "x": x[out_p]}).groupby("code").x.max().sort_values(ascending=False)
        top = [(names.get(c, c), round(v / 1e6, 2)) for c, v in df.head(8).items()]
        out["best_outside_paris"][n] = top
        print(f"  {n:8s} " + ", ".join(f"{c} {v} M" for c, v in top))
    x0, x1 = (np.nan_to_num(nets[n]["residents_within_45"]) for n in ("current", a.scenario))
    d = pd.DataFrame({"code": com[out_p], "gain": (x1 - x0)[out_p], "pop": pop[out_p], "x1": x1[out_p]})
    d["w"] = d.gain * d["pop"]
    by = d.groupby("code").agg(pop=("pop", "sum"), w=("w", "sum"), best_gain=("gain", "max"), best_after=("x1", "max"))
    by = by[by["pop"] >= 5000]
    by["mean_gain"] = by.w / by["pop"]
    by = by.sort_values("mean_gain", ascending=False)
    print("\n== biggest gains (residents-weighted mean, residents reaching the tile within 45 min)")
    for c, r in by.head(10).iterrows():
        print(f"  {names.get(c, c):32s} +{r.mean_gain / 1e6:.2f} M (best tile after: {r.best_after / 1e6:.2f} M)")
    out["gains"] = [(names.get(c, c), round(r.mean_gain), round(r.best_after)) for c, r in by.head(15).iterrows()]
    pm = paris
    print(f"\nParis tiles, residents-weighted median: now {wquantile(x0[pm], pop[pm], .5) / 1e6:.2f} M, "
          f"with {a.scenario} {wquantile(x1[pm], pop[pm], .5) / 1e6:.2f} M")
    (out_dir / "gpe_centrality.json").write_text(json.dumps(out, indent=1, ensure_ascii=False))
    print(f"-> {out_dir / 'gpe_centrality.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
