"""The distinct T-minute cities of the region: a set grown from every RER,
Transilien and GPE station (plus the busiest metro-only interchanges), grouped
into distinct sets and mapped.

    IDF_SCENARIO=gpe2031 uv run python scripts/thirty_minute_cities.py [--minutes 30] [--interchanges 10] [--open]

Each seed: the best set of cells all within T minutes of each other both ways
that contains the seed (onehour search: peeling start, local search). Seeds
snap to the nearest cell with residents or jobs; stations on the same cell
count once. Distinct sets: largest first, a set is kept if at most half of its
residents are already in kept sets, otherwise its seed joins the kept set it
overlaps most. Busiest metro interchanges (no ridership data here): metro-only
stations ranked by number of metro lines, then by daily metro departures in the
timetable. Writes outputs/onehour[/<scenario>]/cities_<T>min/ (sets.csv,
seeds.csv, cities_<T>min.png).
"""

from __future__ import annotations

import argparse
import logging
import re
import time
import zipfile

import numpy as np
import pandas as pd

from idf_transit import allpairs, config, onehour, scenarios, settings
from idf_transit.census import grid_index, load_grid
from idf_transit.config import CRS_GRID, SOURCES

PALETTE = ["#1f77b4", "#d62728", "#2ca02c", "#ff7f0e", "#9467bd", "#8c564b", "#e377c2", "#17becf", "#bcbd22",
           "#393b79"]


def is_metro(line: str) -> bool:
    return bool(re.fullmatch(r"\d+B?", str(line)))


def metro_departures(station_ids: list[str]) -> pd.Series:
    """Daily metro departures (representative weekday) at each station (parent stop id)."""
    from idf_transit.network import representative_weekday

    day = representative_weekday().strftime("%Y%m%d")
    wd = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"][representative_weekday().weekday()]
    with zipfile.ZipFile(SOURCES["gtfs"].path) as z:
        rd = lambda n, **k: pd.read_csv(z.open(n), dtype=str, **k)  # noqa: E731
        stops = rd("stops.txt", usecols=["stop_id", "parent_station"])
        child = stops[stops.parent_station.isin(station_ids)].set_index("stop_id").parent_station
        routes = rd("routes.txt", usecols=["route_id", "route_type"])
        cal, cd = rd("calendar.txt"), rd("calendar_dates.txt")
        act = set(cal[(cal.start_date <= day) & (cal.end_date >= day) & (cal[wd] == "1")].service_id)
        act |= set(cd[(cd.date == day) & (cd.exception_type == "1")].service_id)
        act -= set(cd[(cd.date == day) & (cd.exception_type == "2")].service_id)
        trips = rd("trips.txt", usecols=["route_id", "service_id", "trip_id"]).merge(routes)
        metro = set(trips[(trips.route_type == "1") & trips.service_id.isin(act)].trip_id)
        n = pd.Series(0, index=station_ids)
        for c in pd.read_csv(z.open("stop_times.txt"), dtype=str, usecols=["trip_id", "stop_id"], chunksize=3_000_000):
            c = c[c.stop_id.isin(child.index) & c.trip_id.isin(metro)]
            n = n.add(c.stop_id.map(child).value_counts(), fill_value=0)
    return n


def seed_stations(n_interchanges: int) -> pd.DataFrame:
    """name, lat, lon, kind for every RER / Transilien / GPE station and the
    busiest metro-only interchanges."""
    from idf_transit import layers

    st = layers.load_stations()
    modes = st.modes.apply(set)
    rail = st[modes.apply(lambda m: bool(m & {"rer", "transilien"}))]
    out = [pd.DataFrame({"name": rail.name, "lat": rail.geometry.y, "lon": rail.geometry.x,
                         "kind": np.where(rail.modes.apply(lambda m: "rer" in m), "RER", "Transilien")})]
    if config.SCENARIO != "current":
        sg = scenarios.stations()
        codes = sorted({c for s in scenarios.sections_for(config.SCENARIO) for c in s.stations})
        out.append(pd.DataFrame({"name": sg.loc[codes, "name"].to_numpy(), "lat": sg.loc[codes, "lat"].to_numpy(),
                                 "lon": sg.loc[codes, "lon"].to_numpy(), "kind": "GPE"}))
    if n_interchanges:
        mo = st[modes.apply(lambda m: m <= {"metro", "tram"} and "metro" in m)].copy()
        mo["metro_lines"] = mo.lines.apply(lambda ls: sum(is_metro(x) for x in ls))
        mo = mo[mo.metro_lines >= 2]
        mo["departures"] = metro_departures(list(mo.station_id)).reindex(mo.station_id).to_numpy()
        top = mo.sort_values(["metro_lines", "departures"], ascending=False).head(n_interchanges)
        print("busiest metro-only interchanges:", ", ".join(f"{r.name} ({r.metro_lines} lines, {int(r.departures)} dep.)"
                                                           for r in top.itertuples()))
        out.append(pd.DataFrame({"name": top.name, "lat": top.geometry.y, "lon": top.geometry.x, "kind": "Metro"}))
    return pd.concat(out, ignore_index=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=int, default=30)
    ap.add_argument("--interchanges", type=int, default=10)
    ap.add_argument("--overlap", type=float, default=0.5, help="a set is distinct below this share of shared residents")
    ap.add_argument("--open", action="store_true", help="open the PNG (macOS Preview)")
    ap.add_argument("--replot", action="store_true", help="only redraw the map from the saved CSVs")
    settings.add_arguments(ap)
    a = ap.parse_args()
    settings.from_arguments(a)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("idf_transit.onehour").setLevel(logging.WARNING)
    T = a.minutes
    import geopandas as gpd

    if a.replot:
        out = scenarios.onehour_dir() / f"cities_{T}min"
        cells, grid = allpairs.cells(), load_grid()
        owner = np.full(len(cells), -1)
        c = pd.read_csv(out / "cells.csv")
        owner[np.searchsorted(cells, c.cell.to_numpy())] = c.set.to_numpy()
        path = out / f"cities_{T}min.png"
        plot(owner, pd.read_csv(out / "sets.csv"), pd.read_csv(out / "seeds.csv"), cells, grid, path, T)
        if a.open:
            import subprocess

            subprocess.run(["open", "-a", "Preview", str(path)])
        return
    mx = allpairs.Matrix()
    m, cells = mx.m, allpairs.cells()
    grid = load_grid()
    pop = grid["pop"].to_numpy(float)[cells]
    cen = grid.geometry.centroid
    cx, cy = cen.x.to_numpy()[cells], cen.y.to_numpy()[cells]

    seeds = seed_stations(a.interchanges)
    pts = gpd.GeoSeries(gpd.points_from_xy(seeds.lon, seeds.lat), crs=4326).to_crs(CRS_GRID)
    seeds["cell"] = [int(np.argmin(np.hypot(cx - p.x, cy - p.y))) for p in pts]
    seeds = seeds.drop_duplicates("cell").reset_index(drop=True)
    print(f"{len(seeds)} seeds ({seeds.kind.value_counts().to_dict()}) on the {config.SCENARIO} network, T = {T} min")

    # rows: every seed, then every cell a seed reaches within T (candidates need their rows)
    t0 = time.perf_counter()
    mx.ensure(seeds.cell.to_numpy())
    reach = np.unique(np.concatenate([np.flatnonzero(m[s] < T) for s in seeds.cell]))
    mx.ensure(reach)
    print(f"rows ready: {len(reach)} cells within {T} min of a seed ({time.perf_counter() - t0:.0f} s)")

    sets = []
    t0 = time.perf_counter()
    for r in seeds.itertuples():
        p = onehour.Problem.around(m, pop, r.cell, T)
        sel = onehour.improve(p, onehour.peel(p), seconds=5)
        mem = p.cells[sel]
        if r.cell not in mem:  # compatible with every candidate: always addable
            mem = np.append(mem, r.cell)
        sets.append(mem)
    print(f"{len(sets)} searches in {time.perf_counter() - t0:.0f} s")

    # distinct sets, largest first
    res = np.array([pop[s].sum() for s in sets])
    order = np.argsort(-res, kind="stable")
    owner = np.full(len(cells), -1)  # kept set each cell belongs to (the largest one)
    kept, cluster = [], np.full(len(seeds), -1)
    for i in order:
        s = sets[i]
        taken = owner[s]
        shared = pop[s][taken >= 0].sum() / max(res[i], 1)
        if shared <= a.overlap:
            k = len(kept)
            kept.append(i)
            owner[s[taken < 0]] = k
            cluster[i] = k
        else:  # joins the kept set it overlaps most
            ks, w = np.unique(taken[taken >= 0], return_counts=True)
            cluster[i] = ks[np.argmax(w)]
    seeds["residents"] = res.round()
    seeds["set"] = cluster
    out = scenarios.onehour_dir() / f"cities_{T}min"
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for k, i in enumerate(kept):
        s = sets[i]
        w = pop[s]
        rows.append({"set": k, "seed": seeds.name[i], "kind": seeds.kind[i], "residents": round(res[i]),
                     "cells": len(s), "seeds_in_set": int((cluster == k).sum()),
                     "x": float(np.average(cx[s], weights=w + 1e-9)), "y": float(np.average(cy[s], weights=w + 1e-9))})
    sets_df = pd.DataFrame(rows)
    sets_df.to_csv(out / "sets.csv", index=False)
    seeds.to_csv(out / "seeds.csv", index=False)
    pd.DataFrame({"cell": cells[owner >= 0], "set": owner[owner >= 0]}).to_csv(out / "cells.csv", index=False)
    print(f"{len(kept)} distinct {T}-minute cities; largest:")
    print(sets_df.head(15)[["seed", "kind", "residents", "cells", "seeds_in_set"]].to_string(index=False))
    path = out / f"cities_{T}min.png"
    plot(owner, sets_df, seeds, cells, grid, path, T)
    if a.open:
        import subprocess

        subprocess.run(["open", "-a", "Preview", str(path)])


def colouring(owner: np.ndarray, cells: np.ndarray, grid, n: int) -> np.ndarray:
    """Colour index per kept set, neighbouring sets (cells within 400 m) different."""
    gi = grid_index()
    ix, iy = gi.ix[cells], gi.iy[cells]
    img = np.full((iy.max() + 5, ix.max() + 5), -1)
    img[iy + 2, ix + 2] = owner
    adj = [set() for _ in range(n)]
    for dy in range(-2, 3):
        for dx in range(-2, 3):
            a_ = img[2:-2, 2:-2]
            b_ = img[2 + dy:img.shape[0] - 2 + dy, 2 + dx:img.shape[1] - 2 + dx]
            ok = (a_ >= 0) & (b_ >= 0) & (a_ != b_)
            for u, v in zip(a_[ok], b_[ok]):
                adj[u].add(v)
    col = np.full(n, -1)
    for k in range(n):  # largest first: they get the first colours
        used = {col[v] for v in adj[k] if col[v] >= 0}
        col[k] = next(c for c in range(len(PALETTE) * 4) if c not in used) % len(PALETTE)
    return col


def plot(owner, sets_df, seeds, cells, grid, path, T):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.patheffects as pe
    import matplotlib.pyplot as plt
    from matplotlib.colors import ListedColormap

    from idf_transit import layers

    n = len(sets_df)
    col = colouring(owner, cells, grid, n)
    ix, iy, x0, y0 = grid_index()
    img = np.full((iy.max() + 1, ix.max() + 1), np.nan)
    inside = owner >= 0
    img[iy[cells[inside]], ix[cells[inside]]] = col[owner[inside]]
    ext = [x0, x0 + 200 * img.shape[1], y0, y0 + 200 * img.shape[0]]
    lines = layers.load_lines().to_crs(CRS_GRID)
    rail = lines[lines["mode"].isin(["rer", "transilien", "metro"])]
    deps = layers.load_departements().to_crs(CRS_GRID)
    cen = grid.geometry.centroid
    gx, gy = cen.x.to_numpy()[cells[seeds.cell]], cen.y.to_numpy()[cells[seeds.cell]]
    # zoom: Paris and the petite couronne (Châtelet ± 16 km)
    px, py = 3760500, 2889500
    zoom = (px - 16e3, px + 16e3, py - 13e3, py + 13e3)
    fig, (ax, az) = plt.subplots(1, 2, figsize=(22, 10.5), dpi=150, gridspec_kw={"width_ratios": [1.08, 1]})
    for axis, lim, min_res, fs in ((ax, None, 30_000, 6), (az, zoom, 20_000, 7)):
        rail.plot(ax=axis, color="#c8c8c8", linewidth=0.5 if lim is None else 0.8, zorder=1)
        axis.imshow(img, origin="lower", extent=ext, cmap=ListedColormap(PALETTE), vmin=-0.5,
                    vmax=len(PALETTE) - 0.5, interpolation="nearest", zorder=2, alpha=0.9)
        deps.boundary.plot(ax=axis, color="#4a4a4a", linewidth=0.6, zorder=3)
        axis.scatter(gx, gy, s=8 if lim is None else 16,
                     c=[PALETTE[col[k]] if k >= 0 else "#000" for k in seeds.set], edgecolors="#111",
                     linewidths=0.4, zorder=4)
        in_zoom = (sets_df.x > zoom[0]) & (sets_df.x < zoom[1]) & (sets_df.y > zoom[2]) & (sets_df.y < zoom[3])
        lab = sets_df[(sets_df.residents >= min_res) & (in_zoom if lim is not None else ~in_zoom)]
        for r in lab.itertuples():
            axis.text(r.x, r.y, f"{r.seed}\n{r.residents / 1e3:.0f}k", fontsize=fs, ha="center", va="center",
                      zorder=5, path_effects=[pe.withStroke(linewidth=2, foreground="white")])
        lim = lim or ext
        axis.set_xlim(lim[0], lim[1])
        axis.set_ylim(lim[2], lim[3])
        axis.set_axis_off()
    from matplotlib.patches import Rectangle

    ax.add_patch(Rectangle((zoom[0], zoom[2]), zoom[1] - zoom[0], zoom[3] - zoom[2], fill=False, ec="#333",
                           lw=0.8, ls="--", zorder=6))
    ax.set_title(f"The distinct {T}-minute cities of Île-de-France ({config.SCENARIO} network): {n} sets grown from "
                 f"{len(seeds)} station seeds (RER, Transilien, GPE, busiest metro interchanges)\n"
                 f"Every pair of 200 m cells in a set within {T} min by transit, both ways (median 08:00–09:00). "
                 f"Colours only separate neighbouring sets; dots: seeds, coloured by the set they ended in; "
                 f"labels: seed and residents", fontsize=10, loc="left")
    az.set_title("Paris and the petite couronne", fontsize=10, loc="left")
    fig.tight_layout(rect=(0, 0, 1, 0.96))  # room for the two-line title
    fig.savefig(path)
    print("→", path)


if __name__ == "__main__":
    main()
