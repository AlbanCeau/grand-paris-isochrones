"""Access as a function of the time budget, by area of residence: the median
resident's reachable residents and jobs within T minutes (T = 1..120), for
residents of Paris, of the petite couronne (92, 93, 94), and of cells within
800 m (straight line, cell centre) of a Grand Paris Express station (the 2031
stations, the same area for every network). Population-weighted median over
the area's populated cells, from the reach curves stored next to each matrix
(no routing).

    uv run python scripts/access_curves.py [--scenarios current gpe2031 current-stepfree gpe2031-stepfree]

Writes results/access/curves.json (every 15 min) and outputs/access_curves/
(curves.csv, every minute; curves.png).
"""

from __future__ import annotations

import argparse
import json
import sys

import numpy as np
import pandas as pd
from pyproj import Transformer

from idf_transit import allpairs, results, scenarios
from idf_transit.census import load_grid
from idf_transit.config import OUTPUTS
from idf_transit.stats import weighted_medians

GPE_RADIUS_M = 800
AREAS = {"paris": "Paris", "petite_couronne": "Petite couronne (92, 93, 94)",
         "gpe800": f"Within {GPE_RADIUS_M} m of a GPE station"}
WHAT = {0: "residents", 1: "jobs"}


def area_masks(g, c: np.ndarray) -> dict[str, np.ndarray]:
    dep = g["departement"].astype(str).to_numpy()[c]
    gpe = [f for f in scenarios.lines_geojson("gpe2031")["features"] if f["properties"]["kind"] == "station"]
    to3035 = Transformer.from_crs(4326, 3035, always_xy=True)
    sx, sy = to3035.transform([f["geometry"]["coordinates"][0] for f in gpe],
                              [f["geometry"]["coordinates"][1] for f in gpe])
    cen = g.geometry.centroid.to_numpy()[c]
    cx, cy = np.array([p.x for p in cen]), np.array([p.y for p in cen])
    d2 = np.full(len(c), np.inf)
    for x, y in zip(sx, sy):
        d2 = np.minimum(d2, (cx - x) ** 2 + (cy - y) ** 2)
    print(f"{len(gpe)} GPE stations")
    return {"paris": dep == "75", "petite_couronne": np.isin(dep, ("92", "93", "94")),
            "gpe800": d2 <= GPE_RADIUS_M ** 2}


def plot(df: pd.DataFrame, names: list[str], path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    colour = {"current": "#257de0", "gpe2031": "#f47230"}
    fig, axes = plt.subplots(2, 3, figsize=(15, 8.5), sharex=True, sharey="row")
    for r, what in WHAT.items():
        for k, (area, title) in enumerate(AREAS.items()):
            ax = axes[r, k]
            for n in names:
                base = n.removesuffix("-stepfree")
                s = df[(df.area == area) & (df.scenario == n)]
                ax.plot(s.minutes, s[what] / 1e6, color=colour.get(base, "#666"), lw=2,
                        ls="--" if n.endswith("stepfree") else "-", label=scenarios.LABELS.get(n, n))
            ax.grid(color="#e4e4e4", lw=0.8)
            ax.spines[["top", "right"]].set_visible(False)
            ax.set_xticks(range(0, 121, 15))
            if r == 0:
                res = df[(df.area == area)].residents_in_area.iloc[0]
                ax.set_title(f"{title}\n{res / 1e6:.2f} M residents", fontsize=11)
            if k == 0:
                ax.set_ylabel(f"{what} reachable, median resident (millions)")
            if r == 1:
                ax.set_xlabel("time budget (min)")
    axes[0, 0].legend(frameon=False, fontsize=9)
    fig.suptitle("Residents and jobs reachable by public transport and walking, by place of residence\n"
                 "population-weighted median over the area's residents; weekday departures 08:00–09:00, median travel time over the hour",
                 fontsize=12)
    fig.tight_layout()
    fig.savefig(path, dpi=150)


def plot_compare(df: pd.DataFrame, path, kind: str = "linear", before: str = "current", after: str = "gpe2031") -> None:
    """Walker only, residents (left) and jobs (right): the three areas (colour), today dotted and
    GPE complete solid in the same panel, to see whether the GPE closes the gap with Paris.
    kind: "linear" or "log" (reach within T, y on that scale), or "needed" (axes swapped: minutes the
    median resident needs to reach N, N on a log scale; reach is monotone in T for every cell, so the
    weighted median of "minutes to reach N" is the first T at which the median reach is >= N)."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.ticker
    from matplotlib.lines import Line2D

    colour = {"paris": "#00b894", "gpe800": "#f47230", "petite_couronne": "#257de0"}
    short = {"paris": "Paris", "petite_couronne": "Petite couronne (92, 93, 94)",
             "gpe800": f"≤ {GPE_RADIUS_M} m of a GPE station"}
    style = {before: dict(ls=(0, (1, 1.6)), lw=2.4), after: dict(ls="-", lw=2.4)}
    fmt = matplotlib.ticker.FuncFormatter(lambda v, _: f"{v / 1e6:g} M" if v >= 1e6 else f"{v / 1e3:g} k")
    fig, axes = plt.subplots(1, 2, figsize=(14, 7.2))
    for ax, what in zip(axes, WHAT.values()):
        top = df[df.scenario.isin((before, after))][what].max()
        for area in colour:
            for n in (before, after):
                s = df[(df.area == area) & (df.scenario == n)].sort_values("minutes")
                v, t = s[what].to_numpy(), s.minutes.to_numpy()
                if kind == "needed":
                    levels = np.geomspace(1e4, top * 0.98, 400)
                    k = np.searchsorted(np.maximum.accumulate(v), levels)  # first T with median >= level
                    ok = k < len(t)
                    ax.step(levels[ok], t[k[ok]], where="post", color=colour[area], **style[n])
                else:
                    ax.plot(t, v if kind == "log" else v / 1e6, color=colour[area], **style[n])
        ax.grid(color="#e4e4e4", lw=0.8)
        ax.spines[["top", "right"]].set_visible(False)
        if kind == "needed":
            ax.set_xscale("log")
            ax.xaxis.set_major_formatter(fmt)
            ax.set_xlim(1e4, top)
            ax.set_ylim(0, 120)
            ax.set_yticks(range(0, 121, 15))
            ax.grid(which="minor", axis="x", color="#f2f2f2", lw=0.6)
            ax.set_xlabel(f"{what} to reach (log scale)")
            ax.set_ylabel("minutes needed, median resident")
            ax.set_title(f"Time to reach N {what}", fontsize=13, fontweight="bold")
        else:
            ax.set_xticks(range(0, 121, 15))
            ax.set_xlim(0, 120)
            ax.set_xlabel("time budget (min)")
            if kind == "log":
                ax.set_yscale("log")
                ax.set_ylim(1e3, 7e7)  # headroom above the data for the legend
                ax.yaxis.set_major_formatter(fmt)
                ax.set_ylabel(f"{what} reachable, median resident")
            else:
                ax.set_ylim(0, top / 1e6 * 1.3)  # headroom above the data for the legend
                ax.set_ylabel(f"{what} reachable, median resident (millions)")
            ax.set_title(f"{what.capitalize()} reachable", fontsize=13, fontweight="bold")
    areas = [Line2D([], [], color=c, lw=2.4, label=short[a]) for a, c in colour.items()]
    nets = [Line2D([], [], color="#444", label="Today", **style[before]),
            Line2D([], [], color="#444", label="Grand Paris Express complete", **style[after])]
    blank = Line2D([], [], color="none", label=" ")
    # two columns, filled column by column: line styles (networks) first, then colours (areas)
    axes[0].legend(handles=[*nets, blank, *areas], ncol=2, frameon=False, fontsize=10, loc="upper left",
                   handlelength=3, columnspacing=2.5)
    fig.suptitle(("Time needed to reach N residents or jobs" if kind == "needed" else "Residents and jobs reachable") +
                 " by public transport and walking, by place of residence: today (dotted), GPE complete (solid)\n"
                 "population-weighted median over the area's residents; weekday departures 08:00–09:00, "
                 "median travel time over the hour", fontsize=11)
    fig.tight_layout()
    fig.savefig(path, dpi=150)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenarios", nargs="+", default=["current", "gpe2031", "current-stepfree", "gpe2031-stepfree"])
    a = ap.parse_args()
    g = load_grid()
    c = allpairs.cells()
    pop = g["pop"].to_numpy(float)[c]
    masks = {k: m & (pop > 0) for k, m in area_masks(g, c).items()}
    rows = []
    for n in a.scenarios:
        folder = allpairs.path_for(allpairs.settings(scenario=n))
        s = json.loads((folder / "settings.json").read_text())
        M = s["max_minutes"]
        if not np.load(folder / "reach_done.npy").all():
            raise SystemExit(f"{n}: reach curves incomplete")
        reach = np.memmap(folder / "reach.f32", np.float32, "r", shape=(len(c), 2, M))
        for area, m in masks.items():
            idx = np.flatnonzero(m)
            med = {what: weighted_medians(np.asarray(reach[idx, w, :], float), pop[idx]) for w, what in WHAT.items()}
            for T in range(1, M + 1):
                rows.append({"scenario": n, "area": area, "minutes": T, "residents_in_area": round(pop[idx].sum()),
                             "residents": round(med["residents"][T - 1]), "jobs": round(med["jobs"][T - 1])})
        print(n, "done")
    df = pd.DataFrame(rows)
    out = OUTPUTS / "access_curves"
    out.mkdir(parents=True, exist_ok=True)
    df.to_csv(out / "curves.csv", index=False)
    plot(df, a.scenarios, out / "curves.png")
    if {"current", "gpe2031"} <= set(a.scenarios):
        plot_compare(df, out / "compare.png")
        plot_compare(df, out / "compare_log.png", kind="log")
        plot_compare(df, out / "time_needed.png", kind="needed")
    every15 = df[df.minutes % 15 == 0]
    head = {f"{r.scenario}|{r.area}|{r.minutes}": {"residents": r.residents, "jobs": r.jobs}
            for r in every15[every15.minutes.isin((30, 45, 60))].itertuples()}
    path = results.record("access/curves", head, tables={"every_15_min": every15},
                          areas={k: int(m.sum()) for k, m in masks.items()})
    print(every15[every15.minutes.isin((30, 45, 60, 90))].to_string(index=False))
    print("→", path, out / "curves.png")
    return 0


if __name__ == "__main__":
    sys.exit(main())
