"""Line territories from the main Paris stations: Paris and the petite couronne coloured by the
last heavy line (metro, RER, Transilien) of each cell's fastest journey from the station, as the
live map's "Colour by: Last heavy line" (Bundle.travel_times_tagged, median over the departure
window). Hatched: a bus or tram after that line. Drawn smooth like the live map (each pixel takes
the colour with the largest bilinear weight among its four nearest cell centres).

    uv run python scripts/line_territories.py [--scenario current] [--dep 08:00]

Writes outputs/line_territories/<scenario>/{all.png, <station>.png} and
results/access/line-territories-<scenario>.json (residents of Paris + petite couronne by line).
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.patches import Patch, Rectangle  # noqa: E402

from idf_transit import bundle, layers, results  # noqa: E402
from idf_transit.census import grid_index, load_grid  # noqa: E402
from idf_transit.config import CRS_GRID, OUTPUTS  # noqa: E402

STATIONS = {  # name -> (lat, lon), the station's main concourse
    "Châtelet": (48.862041, 2.346202),
    "Gare du Nord": (48.8809, 2.3553),
    "Saint-Lazare": (48.8763, 2.3253),
    "Montparnasse": (48.8412, 2.3205),
    "Gare de Lyon": (48.8443, 2.3744),
}
AREA = ("75", "92", "93", "94")
HATCH_PX = 7  # stripe period, output pixels (each figure is drawn at its own pixel size: no resampling)
SUPERSAMPLE = 3  # drawn at 3x the output resolution, then averaged: anti-aliased edges and stripes
WALK_RGB, FEEDER_RGB = (205, 205, 205), (125, 125, 125)


def slug(name: str) -> str:
    return "".join(c if c.isalnum() else "-" for c in name.lower().replace("â", "a")).strip("-")


def line_name(d: dict) -> str:
    n, m = d["name"], d["mode"]
    if m == "rer":
        return f"RER {n}"
    if m == "transilien":
        return n if n == "TER" else f"Transilien {n}"
    return f"M{n}" if n[:1].isdigit() else n


def smooth(cat: np.ndarray, x0: float, y0: float, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    """Per output pixel (centres xs, ys in LAEA), the category with the largest bilinear weight
    among the four nearest cell centres of the lattice ``cat`` (row = iy, col = ix; -1 = none)."""
    H, W = cat.shape
    X, Y = np.meshgrid(xs, ys)
    u, v = (X - x0) / 200 - 0.5, (Y - y0) / 200 - 0.5
    i0, j0 = np.floor(u).astype(int), np.floor(v).astype(int)
    fx, fy = u - i0, v - j0

    def at(i, j):
        ok = (i >= 0) & (j >= 0) & (i < W) & (j < H)
        out = np.full(i.shape, -1, cat.dtype)
        out[ok] = cat[j[ok], i[ok]]
        return out

    c = [at(i0, j0), at(i0 + 1, j0), at(i0, j0 + 1), at(i0 + 1, j0 + 1)]
    w = [(1 - fx) * (1 - fy), fx * (1 - fy), (1 - fx) * fy, fx * fy]
    score = [sum(w[k] * (c[k] == c[a]) for k in range(4)) for a in range(4)]
    best = np.argmax(np.stack(score), axis=0)
    return np.choose(best, c)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--scenario", default="current")
    p.add_argument("--dep", default="08:00")
    a = p.parse_args()

    g = load_grid()
    ix, iy, x0, y0 = grid_index()
    dep_code = g["departement"].astype(str).to_numpy()
    area = np.isin(dep_code, AREA)
    pop = g["pop"].to_numpy(float)
    deps = layers.load_departements().to_crs(CRS_GRID)
    deps_area = deps[deps["departement"].astype(str).isin(AREA)]
    lines = layers.load_lines().to_crs(CRS_GRID)
    lines = lines[lines["mode"].isin(["metro", "rer", "transilien"])]
    import geopandas as gpd

    lines = gpd.clip(lines, deps_area.union_all().buffer(300))
    bx0, by0, bx1, by1 = deps_area.total_bounds
    pad = 800
    bx0, by0, bx1, by1 = bx0 - pad, by0 - pad, bx1 + pad, by1 + pad

    b = bundle.load(a.scenario)
    t = dt.time.fromisoformat(a.dep)
    dep = dt.datetime.combine(b.day, t)
    H, W = iy.max() + 1, ix.max() + 1

    per_station, images, palette = {}, {}, {}
    for name, (lat, lon) in STATIONS.items():
        tt, tags = b.travel_times_tagged(lat, lon, dep)
        reached = ~np.isnan(tt)
        tags = np.where(reached, tags, -1)
        info = {d["id"]: d for d in b.line_tags(tags[reached])}
        # display name per tag (routes sharing a name merge), colour per name
        def name_of(tg):
            if tg == 0:
                return "Walking only"
            if tg == 1:
                return "Bus or tram only"
            d = info.get((tg >> 1) - 1)
            return line_name(d) if d else "Other"
        for d in info.values():
            palette.setdefault(line_name(d), d["color"])
        cat = np.full((H, W), -1, np.int32)
        sel = area & reached
        # every reached cell, not only the area's: the image is clipped to the départements' outline, so
        # the colours run right up to it
        cat[iy[reached], ix[reached]] = tags[reached]
        # cells without a route (woods, water, large sites) and lattice gaps: the nearest reached cell's
        # colour, as the live map fills them (on foot from the network)
        from scipy.ndimage import distance_transform_edt

        _, (ny, nx) = distance_transform_edt(cat < 0, return_indices=True)
        cat = cat[ny, nx]
        # residents by line, solid (walk from the line) or hatched (a bus or tram after it)
        share: dict[str, dict[str, float]] = {}
        tot = pop[area].sum()
        for tg in np.unique(tags[sel]):
            m = sel & (tags == tg)
            k = name_of(int(tg))
            e = share.setdefault(k, {"solid": 0.0, "hatched": 0.0})
            e["hatched" if (tg > 1 and tg & 1) else "solid"] += pop[m].sum() / tot
        per_station[name] = {k: {kk: round(vv, 4) for kk, vv in v.items()} for k, v in
                             sorted(share.items(), key=lambda kv: -sum(kv[1].values()))}
        per_station[name]["_unreached_share"] = round(float(pop[area & ~reached].sum() / tot), 4)
        images[name] = (cat, {int(tg): name_of(int(tg)) for tg in np.unique(tags[reached])},
                        {name_of(int(tg)) for tg in np.unique(tags[sel])})
        print(f"{name}: " + ", ".join(f"{k} {100 * sum(v.values()):.0f}%" for k, v in list(per_station[name].items())[:6]
                                      if not k.startswith("_")))

    def rgb_of(label):
        if label == "Walking only":
            return WALK_RGB
        if label in ("Bus or tram only", "Other"):
            return FEEDER_RGB
        h = palette[label]
        return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))

    def render(img_cat, names, ss=1):
        out = np.ones(img_cat.shape + (4,))
        out[..., 3] = 0
        yy, xx = np.indices(img_cat.shape)
        stripe = ((xx + yy) % (HATCH_PX * ss)) < HATCH_PX * ss * 0.42
        for tg, label in names.items():
            m = img_cat == tg
            c = np.array(rgb_of(label)) / 255
            out[m, :3] = c
            out[m, 3] = 1
            if tg > 1 and tg & 1:
                h = m & stripe
                out[h, :3] = c + 0.75 * (1 - c)
        if ss > 1:  # average ss x ss blocks, premultiplied
            h, w = out.shape[0] // ss * ss, out.shape[1] // ss * ss
            o = out[:h, :w]
            pm = np.concatenate([o[..., :3] * o[..., 3:], o[..., 3:]], axis=2)
            pm = pm.reshape(h // ss, ss, w // ss, ss, 4).mean(axis=(1, 3))
            a_ = pm[..., 3:]
            out = np.concatenate([np.where(a_ > 0, pm[..., :3] / np.maximum(a_, 1e-9), 1.0), a_], axis=2)
        return out

    from matplotlib.patches import PathPatch
    from matplotlib.path import Path as MPath

    def outline_patch():
        """The area's outline (exteriors and holes) as a matplotlib patch, for clipping."""
        verts, codes = [], []
        geom = deps_area.union_all()
        for poly in getattr(geom, "geoms", [geom]):
            for ring in [poly.exterior, *poly.interiors]:
                xy = np.asarray(ring.coords)
                verts += xy.tolist()
                codes += [MPath.MOVETO] + [MPath.LINETO] * (len(xy) - 2) + [MPath.CLOSEPOLY]
        return MPath(verts, codes)

    clip_path = outline_patch()

    def draw(ax, name, fig):
        cat, names, _ = images[name]
        ax.set_xlim(bx0, bx1)
        ax.set_ylim(by0, by1)
        ax.set_aspect("equal")
        fig.canvas.draw()
        w_px = ax.get_window_extent().width  # the map's width on the saved image: one output pixel each
        px_m = (bx1 - bx0) / w_px
        n_x, n_y = int(np.ceil(w_px)), int(np.ceil((by1 - by0) / px_m))
        sub = px_m / SUPERSAMPLE
        xs = bx0 + (np.arange(n_x * SUPERSAMPLE) + 0.5) * sub
        ys = by1 - (np.arange(n_y * SUPERSAMPLE) + 0.5) * sub  # north first: image rows
        img = smooth(cat, x0, y0, xs, ys)
        im = ax.imshow(render(img, names, SUPERSAMPLE), extent=(bx0, bx0 + n_x * px_m, by1 - n_y * px_m, by1),
                       interpolation="nearest", zorder=1)
        im.set_clip_path(PathPatch(clip_path, transform=ax.transData, facecolor="none", edgecolor="none"))
        lines.plot(ax=ax, color="white", linewidth=1.6, zorder=2)
        lines.plot(ax=ax, color=lines["color"].fillna("#666666"), linewidth=0.7, zorder=3)
        deps_area.boundary.plot(ax=ax, color="#222222", linewidth=0.8, zorder=4)
        lat, lon = STATIONS[name]
        from pyproj import Transformer

        sx, sy = Transformer.from_crs(4326, CRS_GRID, always_xy=True).transform(lon, lat)
        ax.plot(sx, sy, marker="*", markersize=14, color="black", markeredgecolor="white", markeredgewidth=1.2, zorder=5)
        ax.set_xlim(bx0, bx1)
        ax.set_ylim(by0, by1)
        ax.set_axis_off()
        top = [(k, sum(v.values())) for k, v in per_station[name].items() if not k.startswith("_")][:3]
        ax.set_title(name, fontsize=13, fontweight="bold", loc="left")
        ax.text(0, 1.0, "  ·  ".join(f"{k} {100 * s:.0f}%" for k, s in top), transform=ax.transAxes, fontsize=8.5,
                color="#444", va="bottom", ha="left")

    def legend_handles(labels):
        hs = []
        for lab in labels:
            c = np.array(rgb_of(lab)) / 255
            hs.append(Patch(facecolor=c, edgecolor="none", label=lab))
        return hs

    order_mode = {"M": 0, "R": 1, "T": 2}
    used = sorted({lab for _, _, labs in images.values() for lab in labs} - {"Walking only", "Bus or tram only", "Other"},
                  key=lambda s: (order_mode.get(s[0], 3), len(s), s))
    extra = [lab for lab in ("Bus or tram only", "Walking only") if any(lab in labs for _, _, labs in images.values())]
    out = OUTPUTS / "line_territories" / a.scenario
    out.mkdir(parents=True, exist_ok=True)
    note = (f"Paris and petite couronne, {a.scenario.replace('current', 'current network')}, departure {a.dep} "
            f"(median over the {b.s['window_min']}-min window). Colour: the last metro, RER or Transilien line of the "
            "fastest journey from the station; hatched: a bus or tram after it. % = share of the area's residents.")

    fig, axes = plt.subplots(2, 3, figsize=(18, 12.6), dpi=160)
    fig.subplots_adjust(left=0.01, right=0.99, bottom=0.03, top=0.93, wspace=0.04, hspace=0.12)
    for ax, name in zip(axes.flat, STATIONS):
        draw(ax, name, fig)
    lax = axes.flat[-1]
    lax.set_axis_off()
    hs = legend_handles(used + extra)
    hatch = Rectangle((0, 0), 1, 1, facecolor="#888888", edgecolor="white", hatch="////", linewidth=0,
                      label="hatched: then a bus or tram")
    lax.legend(handles=hs + [hatch], loc="upper left", ncol=2, fontsize=9, frameon=False, title="Last heavy line",
               title_fontsize=10, handlelength=1.4)
    fig.suptitle("Which line takes you there: line territories from the main Paris stations", fontsize=16, x=0.01,
                 ha="left", y=0.995)
    fig.text(0.01, 0.005, note, fontsize=9, color="#444")
    fig.savefig(out / "all.png", dpi=160)  # no layout after drawing: the maps are drawn at these axes' pixel size
    plt.close(fig)

    for name in STATIONS:
        fig, ax = plt.subplots(figsize=(13, 9.4), dpi=200)
        fig.subplots_adjust(left=0.01, right=0.76, bottom=0.05, top=0.94)
        draw(ax, name, fig)
        labs = [lab for lab in used if lab in images[name][2]] + [lab for lab in extra if lab in images[name][2]]
        ax.legend(handles=legend_handles(labs) + [hatch], loc="upper left", bbox_to_anchor=(1.01, 1.0), ncol=1,
                  fontsize=8.5, frameon=False, title="Last heavy line", title_fontsize=9.5, handlelength=1.2)
        fig.text(0.01, 0.005, note, fontsize=7.5, color="#444", wrap=True)
        fig.savefig(out / f"{slug(name)}.png", dpi=200)
        plt.close(fig)

    results.record(f"access/line-territories-{a.scenario}", per_station, scenario=a.scenario, departure=a.dep,
                   stations=STATIONS, area=list(AREA))
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
