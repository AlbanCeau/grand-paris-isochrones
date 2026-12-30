"""Which modes the fastest route needs, by time budget: of the residents and jobs a resident
reaches within T (T = 5..60 min), the share whose median journey uses the metro, the bus,
the RER or Transilien, the tram (or the GPE), or is walked all the way.

A journey counts for every mode it rides: metro + RER counts for both, metro + walking for the
metro only; "walking only" is a journey with no ride. So shares can add up to more than 100%.
Journeys as the map's hover (Bundle.route_to, idf_transit.journeys.anatomy). Origins: a random
sample of populated cells of the area; shares are ratios of means over origins weighted by
their residents.

    uv run python scripts/modes_by_time.py [--area paris|petite_couronne] [--scenario current]
                                           [--sample 400] [--workers 6]

Writes outputs/modes_by_time/<scenario>-<area>.{csv,png} and
results/access/modes-by-time-<scenario>-<area>.json.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time

import numpy as np
import pandas as pd

from idf_transit import allpairs, bundle, results, scenarios
from idf_transit.census import load_grid
from idf_transit.config import OUTPUTS
from idf_transit.journeys import anatomy

T_MAX = 60
AREAS = {"paris": ("75",), "petite_couronne": ("92", "93", "94")}
RADIUS_M = 45000  # 60 min at the fastest RER after the walks stays inside
CLASSES = {  # label -> journey columns (minutes in vehicles) that put a journey in the class
    "Metro": ["metro"], "Bus": ["bus"], "RER / Transilien": ["RER", "Transilien"], "Tram": ["tram"], "GPE": ["GPE"],
}
COLOURS = {"Walking only": "#7a7a7a", "Metro": "#00b894", "Bus": "#f2a600", "RER / Transilien": "#257de0",
           "Tram": "#ee7fac", "GPE": "#f47230"}

_w: dict = {}


def _init(scenario: str) -> None:
    g = load_grid()
    cen = g.geometry.centroid
    ll = cen.to_crs(4326)
    s = json.loads((allpairs.path_for(allpairs.settings(scenario=scenario)) / "settings.json").read_text())
    _w.update(b=bundle.load(scenario), c=allpairs.cells(), cx=cen.x.to_numpy(), cy=cen.y.to_numpy(),
              lat=ll.y.to_numpy(), lon=ll.x.to_numpy(), pop=g["pop"].to_numpy(float),
              jobs=g["jobs"].to_numpy(float), departure=dt.datetime.fromisoformat(s["departure"]))


def _one(o: int) -> dict:
    """Per class and weight: residents / jobs reached within T, for T = 1..T_MAX (index T - 1)."""
    w = _w
    c = w["c"]
    near = c[np.hypot(w["cx"][c] - w["cx"][o], w["cy"][c] - w["cy"][o]) < RADIUS_M]
    df = anatomy(w["b"], w["lat"][o], w["lon"][o], w["departure"], near, max_minutes=T_MAX)
    df = df[df.minutes.notna() & (df.minutes < T_MAX)]
    m = np.floor(df.minutes.to_numpy()).astype(int)  # within T: minutes < T, i.e. floor <= T - 1
    masks = {"All": np.ones(len(df), bool), "Walking only": (df.rides == 0).to_numpy()}
    for label, cols in CLASSES.items():
        masks[label] = (df[cols].sum(axis=1) > 0).to_numpy()
    out = {"origin": int(o), "weight": w["pop"][o]}
    for name, arr in (("residents", w["pop"]), ("jobs", w["jobs"])):
        v = arr[df.cell.to_numpy()]
        for label, mk in masks.items():
            out[(name, label)] = np.cumsum(np.bincount(m[mk], v[mk], minlength=T_MAX)[:T_MAX])
    return out


def plot(shares: pd.DataFrame, title: str, path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(1, 2, figsize=(13, 5.6), sharey=True)
    for ax, what in zip(axes, ("residents", "jobs")):
        s = shares[shares.what == what]
        for label, colour in COLOURS.items():
            v = s[s["class"] == label].sort_values("minutes")
            if v.share.max() < 0.005:
                continue
            ax.plot(v.minutes, 100 * v.share, color=colour, lw=2.4, label=label)
            y = 100 * v.share.iloc[-1]
            ax.annotate(f"{label} {y:.0f}%", (v.minutes.iloc[-1], y), xytext=(4, 0), textcoords="offset points",
                        va="center", fontsize=9, color="#333")
        ax.set_xlim(5, T_MAX + 14)
        ax.set_xticks(range(5, T_MAX + 1, 5))
        ax.set_ylim(0, 100)
        ax.grid(color="#e4e4e4", lw=0.8)
        ax.spines[["top", "right"]].set_visible(False)
        ax.set_xlabel("time budget (min)")
        ax.set_title(f"{what.capitalize()} reached within the budget", fontsize=12, fontweight="bold")
    axes[0].set_ylabel("share needing the mode (%)")
    axes[0].legend(frameon=False, fontsize=9, loc="center right", bbox_to_anchor=(1.0, 0.62))
    fig.suptitle(title, fontsize=11)
    fig.tight_layout()
    fig.savefig(path, dpi=150)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--area", choices=list(AREAS), default="paris")
    ap.add_argument("--scenario", default="current")
    ap.add_argument("--sample", type=int, default=400)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args()
    from concurrent.futures import ProcessPoolExecutor

    g = load_grid()
    c = allpairs.cells()
    pop = g["pop"].to_numpy(float)
    dep = g["departement"].astype(str).to_numpy()
    pool = c[np.isin(dep[c], AREAS[a.area]) & (pop[c] > 0)]
    origins = np.random.default_rng(a.seed).choice(pool, size=min(a.sample, len(pool)), replace=False)
    rows, t0 = [], time.perf_counter()
    with ProcessPoolExecutor(a.workers, initializer=_init, initargs=(a.scenario,)) as ex:
        for i, row in enumerate(ex.map(_one, origins.tolist(), chunksize=2)):
            rows.append(row)
            if (i + 1) % 50 == 0:
                print(f"{i + 1}/{len(origins)} origins, {time.perf_counter() - t0:.0f} s", flush=True)
    wt = np.array([r["weight"] for r in rows])
    wt = wt / wt.sum()
    table = []
    for what in ("residents", "jobs"):
        total = sum(w * r[(what, "All")] for w, r in zip(wt, rows))
        for label in ["Walking only", *CLASSES]:
            v = sum(w * r[(what, label)] for w, r in zip(wt, rows))
            for T in range(5, T_MAX + 1):
                table.append({"what": what, "class": label, "minutes": T, "reached": round(float(v[T - 1])),
                              "share": round(float(v[T - 1] / total[T - 1]), 4) if total[T - 1] > 0 else 0.0})
    shares = pd.DataFrame(table)
    out = OUTPUTS / "modes_by_time"
    out.mkdir(parents=True, exist_ok=True)
    name = f"{a.scenario}-{a.area}"
    shares.to_csv(out / f"{name}.csv", index=False)
    area = {"paris": "Paris residents", "petite_couronne": "petite couronne residents (92, 93, 94)"}[a.area]
    plot(shares, f"Which modes the fastest route needs, {area}, {scenarios.LABELS.get(a.scenario, a.scenario).lower()}\n"
         "a journey counts for every mode it rides (metro + RER in both); weekday 08:00-09:00, median journey; "
         f"{len(rows)} origins weighted by residents", out / f"{name}.png")
    pick = shares[shares.minutes.isin((10, 20, 30, 45, 60))]
    print(pick.pivot_table(index=["what", "class"], columns="minutes", values="share").round(2).to_string())
    head = {f"{r.what}|{r['class']}|{r.minutes}": r.share for _, r in pick.iterrows()}
    print(results.record(f"access/modes-by-time-{name}", head, tables={"shares": pick}, origins=len(rows)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
