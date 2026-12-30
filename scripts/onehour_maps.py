"""Static maps (PNG) of the one-hour city and of the residents / jobs reachable
from each populated cell. The interactive versions are tabs of `idf-transit live`.

    uv run python scripts/onehour_maps.py [--minutes 30 45 60]

Writes outputs/onehour/one_hour_city.png and reach_{residents,jobs}_{T}min.png
(the reach maps need the reach curves: `uv run idf-transit allpairs`).
"""

from __future__ import annotations

import argparse
import json

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.colors import BoundaryNorm, ListedColormap  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402

from idf_transit import allpairs, layers, scenarios, settings  # noqa: E402
from idf_transit.census import grid_index, load_grid  # noqa: E402
from idf_transit.config import CRS_GRID  # noqa: E402

CITY = [("In the one-hour city", "#0b6e4f"), ("1 min short", "#d94801"), ("2–5 min short", "#fd8d3c"),
        ("6–15 min short", "#fdd0a2"), ("Further out", "#d9d9d9")]
RESIDENTS = (["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"],
             [250e3, 500e3, 1e6, 2e6, 4e6, 7e6])
JOBS = (["#fde3d1", "#fbc4a2", "#f8a273", "#f47f45", "#e0611f", "#b44a14", "#82340d"],
        [100e3, 250e3, 500e3, 1e6, 2e6, 3.5e6])


class Canvas:
    """The 200 m grid as an image (LAEA), with département outlines."""

    def __init__(self):
        self.ix, self.iy, self.x0, self.y0 = grid_index()
        self.shape = (self.iy.max() + 1, self.ix.max() + 1)
        self.deps = layers.load_departements().to_crs(CRS_GRID)

    def image(self, cells: np.ndarray, values: np.ndarray, fill=np.nan) -> np.ndarray:
        a = np.full(self.shape, fill, float)
        a[self.iy[cells], self.ix[cells]] = values
        return a

    def plot(self, a, cmap, norm, title, legend=None, cbar=None, path=None, zoom=None):
        fig, ax = plt.subplots(figsize=(9, 8.2), dpi=150)
        ext = [self.x0, self.x0 + 200 * self.shape[1], self.y0, self.y0 + 200 * self.shape[0]]
        ax.imshow(a, origin="lower", extent=ext, cmap=cmap, norm=norm, interpolation="nearest")
        self.deps.boundary.plot(ax=ax, color="#4a4a4a", linewidth=0.6)
        if zoom:
            ax.set_xlim(zoom[0], zoom[1])
            ax.set_ylim(zoom[2], zoom[3])
        ax.set_axis_off()
        ax.set_title(title, fontsize=12, loc="left")
        if legend:
            ax.legend(handles=legend, loc="lower left", fontsize=8, frameon=True)
        if cbar:
            cb = fig.colorbar(plt.cm.ScalarMappable(norm=norm, cmap=cmap), ax=ax, shrink=0.6, pad=0.01)
            cb.set_ticks(cbar[0], labels=cbar[1])
        fig.tight_layout()
        fig.savefig(path)
        plt.close(fig)
        print("→", path)


def auto_breaks(v: np.ndarray, w: np.ndarray, n_colors: int) -> list[float]:
    """Colour breaks for one travel time: quantiles weighted by residents
    (``w``), so each colour holds the same number of residents, 2 significant
    digits (as the viewer does)."""
    o = np.argsort(v, kind="stable")
    cw = np.cumsum(w[o])
    out = []
    for i in range(1, n_colors):
        x = v[o][min(np.searchsorted(cw, cw[-1] * i / n_colors), len(o) - 1)]
        if x <= 0:
            continue
        p = 10 ** (np.floor(np.log10(x)) - 1)
        b = float(round(x / p) * p)
        if not out or b > out[-1]:
            out.append(b)
    return out


def short(v: float) -> str:
    return f"{v / 1e6:.3g}M" if v >= 1e6 else f"{v / 1e3:.3g}k"


def city_map(cv: Canvas, out):
    c = pd.read_csv(out / "cells.csv")
    s = json.loads((out / "summary.json").read_text())
    k = c.minutes_short.to_numpy()
    cls = np.select([c.in_set, k == 1, (k >= 2) & (k <= 5), (k >= 6) & (k <= 15)], [0, 1, 2, 3], 4)
    a = cv.image(c.cell.to_numpy(), cls)
    cmap = ListedColormap([col for _, col in CITY])
    norm = BoundaryNorm(np.arange(-0.5, 5), cmap.N)
    nm = s["near_miss_residents"]
    labels = [f"{CITY[0][0]}: {s['residents'] / 1e6:.2f}M residents ({s['share']:.0%}), {s['jobs'] / 1e6:.2f}M jobs",
              f"{CITY[1][0]}: {nm['1-1 min'] / 1e3:.0f}k residents", f"{CITY[2][0]}: {nm['2-5 min'] / 1e3:.0f}k",
              f"{CITY[3][0]}: {nm['6-15 min'] / 1e6:.2f}M", CITY[4][0]]
    legend = [Patch(color=col, label=lab) for (_, col), lab in zip(CITY, labels)]
    inside = c.cell[c.in_set].to_numpy()
    xs, ys = cv.x0 + 200 * cv.ix[inside], cv.y0 + 200 * cv.iy[inside]
    zoom = (xs.min() - 12e3, xs.max() + 12e3, ys.min() - 12e3, ys.max() + 12e3)
    label = s.get("scenario_label") or "Current network"
    cv.plot(a, cmap, norm, f"The one-hour city ({label}): every pair of cells within {s['minutes']} min by transit, "
            "both ways\n"
            "(median, 08:00–09:00, representative Tuesday; 200 m cells)", legend=legend,
            path=out / "one_hour_city.png", zoom=zoom)


def reach_maps(cv: Canvas, minutes, out):
    mx = allpairs.Matrix.open()
    if not mx.reach_done.all():
        print(f"reach curves incomplete ({mx.reach_done.sum()}/{mx.n}): run `idf-transit allpairs` for the reach maps")
        return
    cells, reach = allpairs.cells(), np.asarray(mx.reach)
    for extra in allpairs.extra_reach(mx):  # empty neighbours, rest of the petite couronne
        if extra.done.all():
            cells, reach = np.concatenate([cells, extra.cells]), np.concatenate([reach, np.asarray(extra.reach)])
        else:
            print(f"{extra.done_file.name}: incomplete, run `idf-transit allpairs`")
    pop_of = load_grid()["pop"].to_numpy(float)
    for w, (name, (colors, _)) in enumerate((("residents", RESIDENTS), ("jobs", JOBS))):
        cmap = ListedColormap(colors)
        for T in minutes:
            v = reach[:, w, T - 1]
            bounds = [0, *auto_breaks(v, pop_of[cells], len(colors)), 1e9]
            cmap = ListedColormap(colors[:len(bounds) - 1])
            norm = BoundaryNorm(bounds, cmap.N)
            a = cv.image(cells, v)
            ticks = bounds[:-1]
            cv.plot(a, cmap, norm, f"{name.capitalize()} reachable within {T} min by transit\n"
                    "(from each 200 m cell with residents or jobs and the cells next to them, median over 08:00–09:00)",
                    cbar=(ticks, [short(t) if t else "0" for t in ticks]), path=out / f"reach_{name}_{T}min.png")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=int, nargs="+", default=[30, 45, 60])
    settings.add_arguments(ap)
    a = ap.parse_args()
    settings.from_arguments(a)
    out = scenarios.onehour_dir()  # outputs/onehour, or outputs/onehour/<scenario>
    cv = Canvas()
    city_map(cv, out)
    reach_maps(cv, a.minutes, out)


if __name__ == "__main__":
    main()
