"""Does being in the one-hour city go with more venues, at equal density?

Venues: the going-out set of scripts/venues.py (OpenStreetMap: bars, pubs, nightclubs,
theatres, cinemas, arts centres, music venues, museums; Sirene: drinking places,
performance venues, cinemas, museums; restaurants left out). Rough estimates:

1. Cells with residents or jobs: share holding at least one venue, in vs out of the
   current one-hour city, raw and within bands of equal residents + jobs (the
   band-weighted ratio compares like with like).
2. Petite couronne (92/93/94) cells: venues per 10k residents and per 10k residents + jobs,
   in vs out of the city, raw and within bands.
3. Petite couronne communes: share of residents inside the city vs venues per 10k
   residents (rank correlation), and a list of communes, with chosen ones marked.
4. A continuous predictor instead of in / out: residents + jobs reachable within 45 min
   (reach curves; residents-weighted mean per commune), and the time to Châtelet.

    uv run python scripts/venue_premium.py [--commune Vanves ...]

Writes outputs/venues/premium.json and communes.csv.
"""

from __future__ import annotations

import argparse
import json
import sys

import numpy as np
import pandas as pd

from idf_transit import scenarios
from idf_transit.census import load_grid
from idf_transit.config import COMMUNES_IDF, OUTPUTS
from idf_transit.venues import banded_ratio, counts, spearman

PC = ("92", "93", "94")
EXAMPLES = ["Vanves", "Malakoff", "Boulogne-Billancourt", "Le Pré-Saint-Gervais", "Montreuil", "Aubervilliers",
            "Montrouge", "Pantin"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--commune", action="append", help="communes to mark (default: the eight examples)")
    a = ap.parse_args()
    marked = a.commune or EXAMPLES
    g = load_grid()
    pop, jobs = g["pop"].to_numpy(float), g["jobs"].to_numpy(float)
    dep = g["departement"].astype(str).to_numpy()
    cells = pd.read_csv(scenarios.onehour_dir("current") / "cells.csv")
    city = np.zeros(len(g), bool)
    city[cells[cells.in_set].cell] = True
    v = counts(g)
    out = {"cells": {}, "petite_couronne": {}}

    # 1. all cells with residents or jobs
    lived = (pop > 0) | (jobs > 0)
    size = (pop + jobs)[lived]
    print("1. Cells with residents or jobs: share holding a venue (in the one-hour city vs outside)")
    for src, cnt in v.items():
        has = (cnt[lived] > 0).astype(float)
        r_raw, r_band, pin, pout = banded_ratio(has, city[lived], size)
        out["cells"][src] = {"share_in": round(pin, 4), "share_out": round(pout, 4), "ratio_raw": round(r_raw, 2),
                             "ratio_equal_density": round(r_band, 2)}
        print(f"  {src:7s} in {pin:6.1%}  out {pout:6.1%}   x{r_raw:.1f} raw, x{r_band:.1f} at equal residents + jobs")

    # 2. petite couronne cells
    pc = np.isin(dep, PC) & lived
    print("\n2. Petite couronne cells: venues per 10k residents / per 10k residents + jobs (in vs out of the city)")
    for src, cnt in v.items():
        res = {}
        for label, denom in (("per_10k_residents", pop), ("per_10k_residents_jobs", pop + jobs)):
            m = pc & (denom > 0)
            rate_in = cnt[m & city].sum() / denom[m & city].sum() * 1e4
            rate_out = cnt[m & ~city].sum() / denom[m & ~city].sum() * 1e4
            # equal density: rate per cell weighted by its denominator, within bands of residents + jobs
            per = cnt[m] / denom[m]
            _, r_band, _, _ = banded_ratio(per, city[m], (pop + jobs)[m], weights=denom[m])
            res[label] = {"in": round(rate_in, 2), "out": round(rate_out, 2), "ratio_raw": round(rate_in / rate_out, 2),
                          "ratio_equal_density": round(r_band, 2)}
        out["petite_couronne"][src] = res
        r = res["per_10k_residents"]
        rj = res["per_10k_residents_jobs"]
        print(f"  {src:7s} per 10k residents: in {r['in']:5.1f}  out {r['out']:5.1f}  x{r['ratio_raw']:.1f} "
              f"(x{r['ratio_equal_density']:.1f} at equal density) | per 10k residents + jobs: "
              f"in {rj['in']:5.1f} out {rj['out']:5.1f} x{rj['ratio_raw']:.1f} (x{rj['ratio_equal_density']:.1f})")
    pcm = np.isin(dep, PC)
    print(f"  petite couronne residents inside the city: {pop[pcm & city].sum() / 1e6:.2f} M of "
          f"{pop[pcm].sum() / 1e6:.2f} M")

    # 3. communes
    names = pd.read_parquet(COMMUNES_IDF, columns=["code", "nom"]).set_index("code").nom
    com = g["commune"].astype(str).to_numpy()
    df = pd.DataFrame({"code": com, "pop": pop, "jobs": jobs, "in_city_pop": pop * city,
                       "osm": v["osm"], "sirene": v["sirene"]})[pcm]
    t = df.groupby("code").sum()
    t = t[t["pop"] >= 5000]
    t["name"] = names.reindex(t.index).to_numpy()
    t["share_in_city"] = t.in_city_pop / t["pop"]
    t["jobs_per_resident"] = t.jobs / t["pop"]
    for src in v:
        t[f"{src}_per_10k"] = t[src] / t["pop"] * 1e4
    t = t.sort_values("share_in_city", ascending=False)
    print(f"\n3. Petite couronne communes (>= 5k residents, {len(t)}): rank correlation with the share of "
          f"residents in the one-hour city")
    for src in v:
        rho = spearman(t.share_in_city, t[f"{src}_per_10k"])
        rho_j = spearman(t.jobs_per_resident, t[f"{src}_per_10k"])
        out["petite_couronne"][src]["communes_spearman_share_in_city"] = round(rho, 2)
        out["petite_couronne"][src]["communes_spearman_jobs_per_resident"] = round(rho_j, 2)
        print(f"  {src:7s} venues per 10k residents: rho {rho:+.2f} with share in city, "
              f"{rho_j:+.2f} with jobs per resident")
    inside = t.share_in_city >= 0.5
    for src in v:
        a_, b_ = t.loc[inside, src].sum() / t.loc[inside, "pop"].sum() * 1e4, \
                 t.loc[~inside, src].sum() / t.loc[~inside, "pop"].sum() * 1e4
        print(f"  {src:7s} communes mostly in the city ({inside.sum()}): {a_:.1f} per 10k residents; "
              f"others ({(~inside).sum()}): {b_:.1f}  (x{a_ / b_:.1f})")
    # 4. continuous predictors: reach within 45 min, time to Châtelet (from the matrix)
    from idf_transit import allpairs

    mx = allpairs.Matrix.open("current")
    mc = allpairs.cells()
    reach45 = np.zeros(len(g))
    reach45[mc] = np.asarray(mx.reach[:, :, 44]).sum(1)  # residents + jobs within 45 min
    chat = int(np.argmin(np.hypot(g.geometry.centroid.x.to_numpy()[mc] - 3760453, g.geometry.centroid.y.to_numpy()[mc] - 2890122)))
    to_chat = np.full(len(g), np.nan)
    to_chat[mc] = np.asarray(mx.m[:, chat], float)  # minutes from each cell to Châtelet (255 = beyond 120)
    df4 = pd.DataFrame({"code": com, "pop": pop, "r": reach45 * pop, "t": np.nan_to_num(to_chat) * pop})[pcm]
    t4 = df4.groupby("code").sum()
    t["reach45_M"] = (t4.r / t4["pop"]).reindex(t.index) / 1e6
    t["min_to_chatelet"] = (t4.t / t4["pop"]).reindex(t.index)
    print("\n4. Continuous predictors (communes): rank correlation with venues per 10k residents")
    for src in v:
        rr, rt = spearman(t.reach45_M, t[f"{src}_per_10k"]), spearman(-t.min_to_chatelet, t[f"{src}_per_10k"])
        out["petite_couronne"][src]["communes_spearman_reach45"] = round(rr, 2)
        out["petite_couronne"][src]["communes_spearman_closeness_chatelet"] = round(rt, 2)
        print(f"  {src:7s} rho {rr:+.2f} with residents + jobs within 45 min, {rt:+.2f} with closeness to Châtelet "
              f"(share in city: {out['petite_couronne'][src]['communes_spearman_share_in_city']:+.2f})")
    show = t[t.name.isin(marked)]
    cols = ["name", "pop", "share_in_city", "reach45_M", "min_to_chatelet", "jobs_per_resident", "osm", "osm_per_10k",
            "sirene", "sirene_per_10k"]
    print("\nMarked communes:")
    print(show[cols].to_string(index=False, float_format=lambda x: f"{x:.2f}"))
    print(f"\nPetite couronne average: osm {t.osm.sum() / t['pop'].sum() * 1e4:.1f}, "
          f"sirene {t.sirene.sum() / t['pop'].sum() * 1e4:.1f} per 10k residents")
    d = OUTPUTS / "venues"
    d.mkdir(parents=True, exist_ok=True)
    t.to_csv(d / "communes.csv")
    (d / "premium.json").write_text(json.dumps(out, indent=1))
    print(f"-> {d}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
