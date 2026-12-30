"""Checks of the access rule (NOTES.md 2026-12-17, D1-D4): the same figures on a matrix computed before it.

    uv run python scripts/access_rule_checks.py onehour <scenario> <matrix dir> [--warm-start S]
    uv run python scripts/access_rule_checks.py reach <old matrix dir> <new matrix dir>
    uv run python scripts/access_rule_checks.py prim <old prim_timed csv> <new prim_timed csv>

onehour: scripts/one_hour_city.py on a cached matrix (data/cache/allpairs/<dir>) instead of the network
in use's; cells and summary in outputs/onehour/predepth/<scenario>, headline in results/onehour/<name>-predepth.
The pre-depth matrices (stop medians, 2026-12-11): current b92ec5340123459b, gpe2031 c947fdc4bdcecac2,
current-stepfree 6cd47727c603ceb6, gpe2031-stepfree f0540c93d3bfaea8 (cache key: network digest in
their settings json).

reach: residents within 30, 45 and 60 min of five hubs' cells, both matrices (D3) → results/depth/reach_hubs.csv.

prim: model - PRIM (turning up at random) per request, before and after, by the depth of PRIM's first boarding
and last alighting station on the line ridden there (depth.station_depths(), the deepest of the two; legs from
results/timed_prim/prim_gaps_20261217_feed20261217.csv) (D4) → results/depth/prim_by_end_depth.csv.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd


def _old_matrix(mdir: str) -> None:
    """Open the cached matrix ``mdir`` read only (Matrix rewrites settings.json otherwise, naming the network in use)."""
    from idf_transit import allpairs

    allpairs.path_for = lambda s: allpairs.DIR / mdir
    init = allpairs.Matrix.__init__
    if not getattr(init, "_readonly", False):
        def ro(self, *a, **k):
            init(self, *a, **{**k, "readonly": True})
        ro._readonly = True
        allpairs.Matrix.__init__ = ro


HUBS = ["Châtelet - Les Halles", "Nation", "Charles de Gaulle - Étoile", "La Défense", "Denfert-Rochereau"]
LEG = re.compile(r"^(\S+) (.+?) \(.*?\) \d{4}→(.+?) \(.*?\) \d{4}$")
DEEP_M = 20


def onehour(scenario: str, mdir: str, rest: list[str]) -> None:
    from idf_transit import allpairs, config, results, scenarios

    _old_matrix(mdir)

    def out_dir(name=None, minutes=60):
        d = config.OUTPUTS / "onehour" / "predepth" / (name or scenario) / str(minutes)
        d.mkdir(parents=True, exist_ok=True)
        return d

    scenarios.onehour_dir = out_dir
    name = results.onehour_name
    results.onehour_name = lambda sc, T: name(sc, T) + "-predepth"
    import runpy

    sys.argv = ["one_hour_city.py", "--scenario", scenario, *rest]
    runpy.run_path(str(Path(__file__).parent / "one_hour_city.py"), run_name="__main__")  # the script, on that matrix
    # the headline names the network in use: name the matrix's own
    import json

    meta = json.loads(next((allpairs.DIR / mdir).glob("*.json")).read_text())
    rec = Path("results") / f"{results.onehour_name(scenario, 60)}.json"
    r = json.loads(rec.read_text())
    r["headline"]["network"] = meta["network"][:16]
    r["stamp"]["matrix"] = mdir
    rec.write_text(json.dumps(r, indent=1, ensure_ascii=False) + "\n")


def reach(old: str, new: str) -> None:
    from idf_transit import allpairs
    from idf_transit.census import load_grid
    from idf_transit.onehour import hub_cells

    cells = allpairs.cells()
    grid = load_grid()
    pop = grid["pop"].to_numpy(float)[cells]
    hubs = hub_cells(grid.geometry.centroid.x.to_numpy()[cells], grid.geometry.centroid.y.to_numpy()[cells])
    rows = []
    for label, d in (("before", old), ("after", new)):
        _old_matrix(d)
        mx = allpairs.Matrix(max_minutes=120)
        for h in HUBS:
            row = np.asarray(mx.m[next(c for c, n in hubs.items() if n == h)])
            rows += [{"hub": h, "minutes": T, "matrix": d, "when": label, "residents": pop[row < T].sum()}
                     for T in (30, 45, 60)]
        del mx
    t = pd.DataFrame(rows).pivot_table(index=["hub", "minutes"], columns="when", values="residents").reset_index()
    t["change"] = (t.after / t.before - 1).round(4)
    out = Path("results/depth/reach_hubs.csv")
    t.round(0).to_csv(out, index=False)
    print(t.to_string(index=False), f"\n→ {out}")


def prim(old_csv: str, new_csv: str) -> None:
    from idf_transit import depth

    deep = {(r.line, r.key): r.depth_m for r in depth.station_depths().itertuples()}

    def end_depth(route) -> float:
        legs = [m for m in (LEG.match(x.strip()) for x in str(route).split(" | ")) if m]
        if not legs:
            return np.nan
        ends = [(legs[0].group(1), legs[0].group(2)), (legs[-1].group(1), legs[-1].group(3))]
        ds = [deep[(ln, depth.key(n))] for ln, n in ends if (ln, depth.key(n)) in deep]
        return max(ds) if ds else np.nan

    legs = pd.read_csv("results/timed_prim/prim_gaps_20261217_feed20261217.csv")[["pair", "minute", "prim_route"]]
    legs["end_depth"] = legs.prim_route.map(end_depth)
    m = (pd.read_csv(old_csv).merge(pd.read_csv(new_csv), on=["pair", "minute"], suffixes=("_old", "_new"))
         .merge(legs, on=["pair", "minute"], how="left"))
    m["diff_old"] = m.model_untimed_old - m.prim_untimed_old
    m["diff_new"] = m.model_untimed_new - m.prim_untimed_new
    m["model_change"] = m.model_untimed_new - m.model_untimed_old
    m = m.dropna(subset=["diff_old", "diff_new"])
    m["group"] = np.where(m.end_depth > DEEP_M, f"deep end (>{DEEP_M} m)",
                          np.where(m.end_depth.notna(), f"metro/RER end <={DEEP_M} m", "no metro/RER end"))
    g = m.groupby("group").agg(n=("model_change", "size"), model_change_median=("model_change", "median"),
                               model_change_mean=("model_change", "mean"), diff_before_median=("diff_old", "median"),
                               diff_after_median=("diff_new", "median"))
    g["median_diff_moved"] = g.diff_after_median - g.diff_before_median
    out = Path("results/depth/prim_by_end_depth.csv")
    g.round(2).to_csv(out)
    print(g.round(2).to_string(), f"\nall: median diff {m.diff_old.median():.2f} → {m.diff_new.median():.2f}\n→ {out}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("check", choices=["onehour", "reach", "prim"])
    ap.add_argument("a")
    ap.add_argument("b")
    a, rest = ap.parse_known_args()
    {"onehour": lambda: onehour(a.a, a.b, rest), "reach": lambda: reach(a.a, a.b), "prim": lambda: prim(a.a, a.b)}[a.check]()


if __name__ == "__main__":
    main()
