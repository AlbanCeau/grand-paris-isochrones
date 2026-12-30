"""Straight-line speed over all pairs of places within an area (ticket #39): the 45-minute, one-hour and
75-minute cities, Paris, the petite couronne (92, 93, 94) and both together.

For every ordered pair (i, j) of distinct populated cells in the area: speed = straight-line distance between the
cell centres / the median minutes from i to j (the all-pairs matrix: 08:00-09:00 median, the network in use),
weighted by pop_i x pop_j. Two forms: the mean of the pairs' speeds, and sum(w x distance) / sum(w x minutes)
(slow pairs weigh less). Pairs at 0 minutes (neighbours in one stop's catchment) and unreached pairs are counted and
left out. The cities' cells are outputs/onehour[/<T>min]/cells.csv (in_set), as published; pairs over their time
budget on the matrix read here are counted (the cities may come from an earlier model).

    uv run python scripts/pair_speeds.py [--scenario current]
    uv run python scripts/pair_speeds.py --bands current gpe2031

``--bands``: the mean speed by straight-line distance band instead (Paris inside the périphérique, on the first network; the petite couronne on each), to compare areas at equal distance: longer pairs ride faster lines.

    uv run python scripts/pair_speeds.py --near-stations gpe2031 [--radii 2000 1000 800 400]

``--near-stations``: the same bands on that network, for petite couronne pairs whose both ends are within each
radius of one of its GPE stations (scenarios.sections_for: every station the network opens), next to the whole
petite couronne. ``--min-activity N``: only stations with at least N residents + jobs in the cells within 400 m
of their point (stations in areas not developed yet left out). ``--access``: two more rows, the minutes from the
cells to the stations' street entrances (the model's one entrance at the station point): on foot (a street
search from each entrance, no limit under WALK_LIMIT_MM) and by transit (each cell's exact search on the
network, 08:00-09:00 median, propagated to the entrances as a fine-map tile; walking included when it is quicker,
so the two are equal where walking is best). Per radius: per station the residents-weighted mean over the cells
within the radius, then the mean over stations; for the petite couronne, each cell to its quickest station. The
entrance-to-platform time (scenarios.ACCESS_S) is not included. Cached in data/cache/station_access/.

Writes results/pair_speeds[_<scenario>].json, results/pair_speeds_bands.json or
results/pair_speeds_near_<scenario>.json (results.record).
"""

from __future__ import annotations

import argparse
import sys
import time

import numpy as np
import pandas as pd

from idf_transit import allpairs, results, scenarios
from idf_transit.areas import BAND_EDGES_KM, ROWS, UNREACHED, areas
from idf_transit.census import load_grid
from idf_transit.census import xy as _xy


def pair_speeds(mx, pos: np.ndarray, cx: np.ndarray, cy: np.ndarray, pop: np.ndarray, budget: int | None) -> dict:
    """``pos``: matrix positions of the area's populated cells; cx, cy, pop: per matrix position."""
    sw = swv = swd = swm = 0.0
    n_pairs = zero = unreached = over = 0
    cols = np.sort(pos)
    for a in range(0, len(cols), ROWS):
        rows = cols[a:a + ROWS]
        m = np.asarray(mx.m[rows])[:, cols].astype(np.int32)  # rows x cols minutes
        d = np.hypot(cx[rows][:, None] - cx[cols][None], cy[rows][:, None] - cy[cols][None])
        w = pop[rows][:, None] * pop[cols][None]
        off = rows[:, None] != cols[None]
        un = off & (m >= UNREACHED)
        z = off & (m == 0)
        ok = off & ~un & ~z
        unreached += int(un.sum())
        zero += int(z.sum())
        if budget is not None:
            over += int((ok & (m > budget)).sum())
        n_pairs += int(ok.sum())
        wk, dk, mk = w[ok], d[ok], m[ok]
        sw += wk.sum()
        swv += (wk * (dk / 1000) / (mk / 60)).sum()
        swd += (wk * dk).sum()
        swm += (wk * mk).sum()
    return {"cells": int(len(cols)), "pairs": n_pairs, "kmh_mean": round(swv / sw, 2),
            "kmh_ratio": round(swd / 1000 / (swm / 60), 2), "km_mean": round(swd / sw / 1000, 2),
            "min_mean": round(swm / sw, 1), "pairs_zero_min": zero, "pairs_unreached": unreached,
            **({"pairs_over_budget": over, "share_over_budget": round(over / max(n_pairs, 1), 4)} if budget else {})}


WALK_LIMIT_MM = 8_000_000  # 8 km on foot


def station_access(net: str, st_lat: np.ndarray, st_lon: np.ndarray, lat: np.ndarray, lon: np.ndarray) -> dict:
    """Minutes from each cell (lat, lon) to each station entrance: walk (float, NaN beyond WALK_LIMIT_MM) and
    transit (median minutes, NaN unreached; at most the walk). Cached on disk by inputs."""
    import hashlib

    from idf_transit import bundle, fine
    from idf_transit.bundle import LINK_RADIUS_M
    from idf_transit.config import CACHE, UNREACHED

    h = hashlib.sha256(np.concatenate([st_lat, st_lon, lat, lon]).tobytes() + net.encode()).hexdigest()[:16]
    f = CACHE / "station_access" / f"{net}-{h}.npz"
    if f.exists():
        z = np.load(f)
        return {"walk": z["walk"], "transit": z["transit"]}
    b = bundle.load(net)
    # on foot: one street search from each entrance (walking is symmetric on the street graph)
    o = b.snapper.find_splits(np.ascontiguousarray(st_lat, np.float64), np.ascontiguousarray(st_lon, np.float64),
                              LINK_RADIUS_M)
    p = b.snapper.find_splits(np.ascontiguousarray(lat, np.float64), np.ascontiguousarray(lon, np.float64), LINK_RADIUS_M)
    oc = [np.ascontiguousarray(o[:, k], np.int32) for k in (0, 2, 3, 4, 5, 6)]
    pc = [np.ascontiguousarray(p[:, k], np.int32) for k in (0, 2, 3, 4, 5, 6)]
    pt, og, mm = b.walk.split_walks(*oc, *pc, np.ascontiguousarray(lat, np.float64), np.ascontiguousarray(lon, np.float64),
                                    limit_mm=WALK_LIMIT_MM)
    walk = np.full((len(lat), len(st_lat)), np.nan)
    np.fmin.at(walk, (pt.astype(np.int64), og.astype(np.int64)), mm / b.walk_mm / 60.0)
    # by transit: the cell's search propagated to the entrances
    import idf_raptor

    a = fine.egress_table(b, st_lat, st_lon)
    eg = idf_raptor.Egress(*a["link"], a["offsets"], a["stops"], a["costs"])
    dep = bundle.departure(b.day, "08:00")
    transit = np.full_like(walk, np.nan)
    t0 = time.time()
    for k in range(len(lat)):
        m = fine.tile_minutes(b, [eg], float(lat[k]), float(lon[k]), dep, n=len(st_lat))[0][0].astype(float)
        m[m >= UNREACHED] = np.nan
        transit[k] = m
        if k % 500 == 0:
            print(f"access {k}/{len(lat)} {time.time() - t0:.0f} s", file=sys.stderr, flush=True)
    transit = np.fmin(transit, walk)
    f.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(f, walk=walk, transit=transit)
    return {"walk": walk, "transit": transit}


def band_speeds(mx, pos: np.ndarray, cx: np.ndarray, cy: np.ndarray, pop: np.ndarray) -> pd.DataFrame:
    """Per distance band: mean speed (pop x pop weights), pairs, share of the weight unreached (left out)."""
    edges = np.array(BAND_EDGES_KM) * 1000
    nb = len(edges) - 1
    sw, sv, sn, su = np.zeros(nb), np.zeros(nb), np.zeros(nb), np.zeros(nb)
    pos = np.sort(pos)
    for a in range(0, len(pos), ROWS):
        rows = pos[a:a + ROWS]
        m = np.asarray(mx.m[rows])[:, pos].astype(float)
        d = np.hypot(cx[rows][:, None] - cx[pos][None], cy[rows][:, None] - cy[pos][None])
        w = pop[rows][:, None] * pop[pos][None]
        b = np.digitize(d, edges) - 1
        inb = (rows[:, None] != pos[None]) & (b >= 0) & (b < nb)
        ok = inb & (m < UNREACHED) & (m > 0)
        un = inb & (m >= UNREACHED)
        np.add.at(sw, b[ok], w[ok])
        np.add.at(sv, b[ok], w[ok] * (d[ok] / 1000) / (m[ok] / 60))
        np.add.at(sn, b[ok], 1)
        np.add.at(su, b[un], w[un])
    return pd.DataFrame({"band": [f"{edges[i] / 1000:g}-{edges[i + 1] / 1000:g} km" for i in range(nb)],
                         "kmh": np.where(sw > 0, sv / np.maximum(sw, 1e-12), np.nan).round(2), "pairs": sn.astype(int),
                         "unreached_share": (su / np.maximum(sw + su, 1e-12)).round(3)})


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", default="current")
    ap.add_argument("--bands", nargs="+", metavar="SCENARIO", help="speeds by distance band on these networks")
    ap.add_argument("--near-stations", metavar="SCENARIO", help="bands near that network's GPE stations")
    ap.add_argument("--radii", type=float, nargs="+", default=[2000, 1000, 800, 400])
    ap.add_argument("--min-activity", type=float, default=0, help="residents + jobs within 400 m of a kept station")
    ap.add_argument("--access", action="store_true", help="add the access rows (walk, transit) to the stations")
    a = ap.parse_args()
    g = load_grid()
    order = allpairs.cells()  # matrix position -> grid index
    pos_of = np.full(len(g), -1)
    pos_of[order] = np.arange(len(order))
    cx = g["x"].to_numpy()[order] + 100.0
    cy = g["y"].to_numpy()[order] + 100.0
    pop = g["pop"].to_numpy()[order].astype(float)
    if a.near_stations:
        import shapely

        net = a.near_stations
        st = scenarios.stations()
        codes = sorted({c for sec in scenarios.sections_for(net) for c in sec.stations})
        sx, sy = _xy(st.loc[codes, "lat"].to_numpy(), st.loc[codes, "lon"].to_numpy())
        # residents + jobs in the cells (all of them, jobs-only included) within 400 m of each station
        gx, gy = g["x"].to_numpy() + 100.0, g["y"].to_numpy() + 100.0
        act = (g["pop"].to_numpy() + g["jobs"].to_numpy()).astype(float)
        gtree = shapely.STRtree(shapely.points(gx, gy))
        activity = np.array([act[gtree.query(shapely.Point(x, y), predicate="dwithin", distance=400)].sum()
                             for x, y in zip(sx, sy)])
        kept = activity >= a.min_activity
        dropped = [st.loc[c, "name"] for c, k in zip(codes, kept) if not k]
        codes = [c for c, k in zip(codes, kept) if k]
        sx, sy = sx[kept], sy[kept]
        print(f"{len(codes)} stations kept, {len(dropped)} left out: {dropped}", file=sys.stderr)
        pc = pos_of[areas(g, "current")["petite_couronne"][0]]
        pc = pc[(pc >= 0)]
        pc = pc[pop[pc] > 0]
        d = np.hypot(cx[pc][:, None] - sx[None], cy[pc][:, None] - sy[None])  # cells x stations
        dmin = d.min(1)
        mx = allpairs.Matrix.open(net)
        print(f"{net}: {len(codes)} stations, matrix {mx.dir.name}", file=sys.stderr)
        names = [f"within_{R:g}m" for R in a.radii] + ["petite_couronne"]
        sels = [pc[dmin <= R] for R in a.radii] + [pc]
        cols, sizes = {}, {}
        for name, sel in zip(names, sels):
            cols[name] = band_speeds(mx, sel, cx, cy, pop)
            sizes[name] = {"cells": int(len(sel)), "residents": float(pop[sel].sum())}
        t = pd.concat({k: v.set_index("band") for k, v in cols.items()}, axis=1)
        kmh = pd.DataFrame({k: v.set_index("band")["kmh"] for k, v in cols.items()})
        access = None
        if a.access:
            from pyproj import Transformer

            lon_c, lat_c = Transformer.from_crs(3035, 4326, always_xy=True).transform(cx[pc], cy[pc])
            acc = station_access(net, st.loc[codes, "lat"].to_numpy(), st.loc[codes, "lon"].to_numpy(),
                                 np.asarray(lat_c), np.asarray(lon_c))
            rows = {}
            for mode in ("walk", "transit"):
                m = acc[mode]
                row = {}
                for name, R in zip(names, list(a.radii) + [None]):
                    if R is None:  # each cell to its quickest station
                        best = np.nanmin(np.where(np.isfinite(m), m, np.inf), axis=1)
                        ok = np.isfinite(best)
                        row[name] = float(np.average(best[ok], weights=pop[pc][ok]))
                        continue
                    per = []
                    for j in range(len(codes)):
                        inr = (d[:, j] <= R) & np.isfinite(m[:, j]) & (pop[pc] > 0)
                        if inr.any():
                            per.append(np.average(m[inr, j], weights=pop[pc][inr]))
                    row[name] = float(np.mean(per))
                rows[f"{mode}_to_station_min"] = row
            access = pd.DataFrame(rows).T.round(1)
            unreached = {mode: int((~np.isfinite(acc[mode][d <= max(a.radii)])).sum()) for mode in ("walk", "transit")}
            print(access.to_string(), "\nunreached (cell, station) within the largest radius:", unreached)
        print(t.to_string())
        print(kmh.to_string())
        print(sizes)
        flat = t.copy()
        flat.columns = [f"{a_}_{b_}" for a_, b_ in flat.columns]
        tables = {"bands": flat.reset_index()}
        head = {k: dict(zip(v["band"], v["kmh"])) for k, v in cols.items()}
        if access is not None:
            tables["access"] = access.reset_index(names="row")
            head["access_min"] = access.to_dict()
        tag = f"_min{a.min_activity:g}" if a.min_activity else ""
        results.record(f"pair_speeds_near_{net}{tag}", head, tables=tables, matrix=mx.dir.name, stations=len(codes),
                       stations_left_out=dropped, min_activity=a.min_activity, sizes=sizes)
        return
    if a.bands:
        ar = areas(g, "current")
        sel = {}
        for name in ("paris_inside_peripherique", "petite_couronne"):
            pos = pos_of[ar[name][0]]
            pos = pos[pos >= 0]
            sel[name] = pos[pop[pos] > 0]
        cols, mats = {}, {}
        for k, net in enumerate(a.bands):
            mx = allpairs.Matrix.open(None if net == "current" else net)
            mats[net] = mx.dir.name
            print(f"{net}: matrix {mx.dir.name}", file=sys.stderr)
            for name in (("paris_inside_peripherique",) if k == 0 else ()) + ("petite_couronne",):
                cols[f"{name}_{net}"] = band_speeds(mx, sel[name], cx, cy, pop)
        t = pd.concat({k: v.set_index("band") for k, v in cols.items()}, axis=1)
        print(t.to_string())
        flat = t.copy()
        flat.columns = [f"{a_}_{b_}" for a_, b_ in flat.columns]
        results.record("pair_speeds_bands", {k: dict(zip(v["band"], v["kmh"])) for k, v in cols.items()},
                       tables={"bands": flat.reset_index()}, matrices=mats)
        return
    mx = allpairs.Matrix.open(None if a.scenario == "current" else a.scenario)
    print(f"matrix {mx.dir.name} ({mx.network[:10]})", file=sys.stderr)
    out = {}
    for name, (cells, budget) in areas(g, a.scenario).items():
        t0 = time.time()
        pos = pos_of[cells]
        pos = pos[(pos >= 0)]
        pos = pos[pop[pos] > 0]
        out[name] = pair_speeds(mx, pos, cx, cy, pop, budget)
        print(name, out[name], f"{time.time() - t0:.0f} s", file=sys.stderr, flush=True)
    table = pd.DataFrame(out).T
    print(table.to_string())
    suffix = "" if a.scenario == "current" else f"_{a.scenario}"
    results.record(f"pair_speeds{suffix}", {k: {"kmh_mean": v["kmh_mean"], "kmh_ratio": v["kmh_ratio"]} for k, v in out.items()},
                   tables={"areas": table.reset_index(names="area")}, matrix=mx.dir.name, network=mx.network[:16])


if __name__ == "__main__":
    main()
