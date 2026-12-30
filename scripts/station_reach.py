"""Station by station, against Paris: residents and jobs reachable within 30, 45 and 60 minutes from near each GPE
station (today and with the full GPE) and each RER station of the petite couronne (today), compared with the
places inside the périphérique today (spatial inequality; preregistered in NOTES.md, R1).

Reach of a cell: the residents (jobs) of every cell its row of the all-pairs matrix reaches within T minutes
(08:00-09:00 median; itself included). A station at radius R: the residents-weighted mean reach of the populated
cells within R of its point. Each is placed in the distribution of Paris residents (inside the périphérique,
today): paris_pct = the share of Parisians who reach less (50 = the Paris median).

GPE stations: those gpe2031 opens with >= --min-activity residents + jobs within 400 m. RER stations: the parent
stations of the RER A-E platforms whose point is in a cell of 92, 93 or 94.

    uv run python scripts/station_reach.py [--radii 400 800 1000 2000]

Writes results/station_reach/{stations,communes,paris}.csv and results/station_reach.json.
"""

from __future__ import annotations

import argparse
import sys
import time
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

from idf_transit import allpairs, results, scenarios
from idf_transit.areas import BUDGETS, areas, reach
from idf_transit.census import load_grid
from idf_transit.census import xy as _xy

OUT = Path("results/station_reach")
RER = ("A", "B", "C", "D", "E")


def rer_stations() -> pd.DataFrame:
    """Parent stations of RER A-E platforms: name, lat, lon, lines."""
    from idf_transit.network import gtfs_path, read_gtfs

    r = read_gtfs("routes.txt")
    r = r[(r.route_type == "2") & r.route_short_name.isin(RER)]
    t = read_gtfs("trips.txt", usecols=["route_id", "trip_id"])
    line_of_trip = t[t.route_id.isin(set(r.route_id))].set_index("trip_id").route_id.map(
        r.set_index("route_id").route_short_name)
    pairs = []
    with zipfile.ZipFile(gtfs_path("current")) as zf, zf.open("stop_times.txt") as f:
        for ch in pd.read_csv(f, dtype=str, usecols=["trip_id", "stop_id"], chunksize=2_000_000):
            ch = ch[ch.trip_id.isin(line_of_trip.index)]
            pairs.append(pd.DataFrame({"stop_id": ch.stop_id, "line": line_of_trip.loc[ch.trip_id].to_numpy()})
                         .drop_duplicates())
    p = pd.concat(pairs).drop_duplicates()
    s = read_gtfs("stops.txt").set_index("stop_id")
    p["parent"] = s.loc[p.stop_id, "parent_station"].to_numpy()
    p = p[p.parent.notna() & (p.parent != "")]
    out = p.groupby("parent").line.agg(lambda x: "/".join(sorted(set(x)))).to_frame("lines")
    out["name"] = s.loc[out.index, "stop_name"].to_numpy()
    out["lat"] = s.loc[out.index, "stop_lat"].astype(float).to_numpy()
    out["lon"] = s.loc[out.index, "stop_lon"].astype(float).to_numpy()
    return out.reset_index(names="code")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--radii", type=float, nargs="+", default=[400, 800, 1000, 2000])
    ap.add_argument("--min-activity", type=float, default=1000)
    ap.add_argument("--net", default="gpe2031")
    a = ap.parse_args()
    import shapely

    t0 = time.time()
    g = load_grid()
    order = allpairs.cells()
    pos_of = np.full(len(g), -1)
    pos_of[order] = np.arange(len(order))
    cx = g["x"].to_numpy()[order] + 100.0
    cy = g["y"].to_numpy()[order] + 100.0
    pop = g["pop"].to_numpy()[order].astype(float)
    jobs = g["jobs"].to_numpy()[order].astype(float)
    commune = g["commune"].astype(str).to_numpy()[order]
    dep = g["departement"].astype(str).to_numpy()[order]

    def populated(cells):
        p = pos_of[cells]
        p = p[p >= 0]
        return np.sort(p[pop[p] > 0])

    ar = areas(g, "current")
    paris = populated(ar["paris_inside_peripherique"][0])

    # stations: GPE (kept as in pair_speeds) and RER in the petite couronne
    st = scenarios.stations()
    lines_of: dict[str, set[str]] = {}
    for sec in scenarios.sections_for(a.net):
        for c in sec.stations:
            lines_of.setdefault(c, set()).add(sec.line)
    gcodes = sorted(lines_of)
    gx, gy = _xy(st.loc[gcodes, "lat"].to_numpy(), st.loc[gcodes, "lon"].to_numpy())
    G = pd.DataFrame({"code": gcodes, "name": st.loc[gcodes, "name"].to_numpy(),
                      "lines": ["/".join(sorted(lines_of[c])) for c in gcodes], "x": gx, "y": gy, "kind": "GPE"})
    rer = rer_stations()
    rx, ry = _xy(rer.lat.to_numpy(), rer.lon.to_numpy())
    rer = rer.assign(x=rx, y=ry, kind="RER")
    cell_tree = shapely.STRtree(shapely.points(cx, cy))
    near = cell_tree.query_nearest(shapely.points(rer.x, rer.y))[1]
    rer = rer[np.isin(dep[near], ["92", "93", "94"])]
    S = pd.concat([G, rer[G.columns]], ignore_index=True)
    act = pop + jobs
    S["activity_400m"] = [act[cell_tree.query(shapely.Point(x, y), predicate="dwithin", distance=400)].sum()
                          for x, y in zip(S.x, S.y)]
    S["dept"] = dep[cell_tree.query_nearest(shapely.points(S.x, S.y))[1]]
    S = S[(S.kind == "RER") | (S.activity_400m >= a.min_activity)].reset_index(drop=True)
    print(f"{(S.kind == 'GPE').sum()} GPE stations, {(S.kind == 'RER').sum()} RER stations in the petite couronne",
          file=sys.stderr)

    allpop = np.flatnonzero(pop > 0)
    dist = np.hypot(cx[allpop][:, None] - S.x.to_numpy()[None], cy[allpop][:, None] - S.y.to_numpy()[None])
    nearc = dist.min(1) <= max(a.radii)
    st_cells, st_dist = allpop[nearc], dist[nearc]
    pc_all = populated(ar["paris_and_petite_couronne"][0])
    origins = np.union1d(np.union1d(paris, st_cells), pc_all)
    ix = np.searchsorted(origins, st_cells)

    mxc = allpairs.Matrix.open(None)
    Rc = reach(mxc, origins, pop, jobs)
    print(f"current: {mxc.dir.name}, {time.time() - t0:.0f} s", file=sys.stderr, flush=True)
    gpe_cells = st_cells[(st_dist[:, (S.kind == "GPE").to_numpy()] <= max(a.radii)).any(1)]
    mxg = allpairs.Matrix.open(a.net)
    Rg_part = reach(mxg, gpe_cells, pop, jobs)
    Rg = np.full((len(st_cells), len(BUDGETS), 2), np.nan)
    Rg[np.searchsorted(st_cells, gpe_cells)] = Rg_part
    print(f"{a.net}: {mxg.dir.name}, {time.time() - t0:.0f} s", file=sys.stderr, flush=True)

    # the Paris distribution today
    pi = np.searchsorted(origins, paris)
    pw = pop[paris]
    P = Rc[pi]

    def pct(k: int, q: int, v: float) -> float:
        return float(100 * pw[P[:, k, q] < v].sum() / pw.sum()) if np.isfinite(v) else np.nan

    def wq(v, w, q):
        i = np.argsort(v)
        c = np.cumsum(w[i]) - 0.5 * w[i]
        return float(np.interp(q * w.sum(), c, v[i]))

    what = ("residents", "jobs")
    paris_t = pd.DataFrame([{"budget_min": T, "measure": what[q],
                             **{f"p{int(x * 100)}": wq(P[:, k, q], pw, x) for x in (0.1, 0.25, 0.5, 0.75, 0.9)}}
                            for k, T in enumerate(BUDGETS) for q in range(2)])

    rows = []
    for j, s in S.iterrows():
        for R in a.radii:
            inr = st_dist[:, j] <= R
            w = pop[st_cells][inr]
            if w.sum() == 0:
                continue
            for net, M in (("current", Rc[ix]), (a.net, Rg)):
                if s.kind == "RER" and net != "current":
                    continue
                v = np.einsum("i,ikq->kq", w, M[inr]) / w.sum()
                for k, T in enumerate(BUDGETS):
                    for q in range(2):
                        rows.append({"kind": s.kind, "code": s.code, "station": s["name"], "lines": s.lines,
                                     "dept": s.dept, "radius_m": int(R), "network": net, "budget_min": T,
                                     "measure": what[q], "reach": round(float(v[k, q])),
                                     "paris_pct": round(pct(k, q, v[k, q]), 1), "residents": float(w.sum())})
    out = pd.DataFrame(rows)

    # communes / arrondissements of Paris and the petite couronne, today
    oc = commune[origins]
    crow = []
    for c in np.unique(oc[np.isin(dep[origins], ["75", "92", "93", "94"])]):
        sel = np.flatnonzero(oc == c)
        w = pop[origins[sel]]
        if w.sum() < 1000:
            continue
        for k, T in enumerate(BUDGETS):
            for q in range(2):
                med = wq(Rc[sel, k, q], w, 0.5)
                crow.append({"commune": c, "budget_min": T, "measure": what[q], "median_reach": round(med),
                             "paris_pct_of_median": round(pct(k, q, med), 1), "residents": float(w.sum())})
    com = pd.DataFrame(crow)

    OUT.mkdir(parents=True, exist_ok=True)
    out.to_csv(OUT / "stations.csv", index=False)
    com.to_csv(OUT / "communes.csv", index=False)
    paris_t.round(0).to_csv(OUT / "paris.csv", index=False)
    pd.set_option("display.width", 250)
    print(paris_t.round(0).to_string())

    # R1: Vincennes against the 20th, today
    r1 = {}
    for k, T in enumerate(BUDGETS):
        for q in range(2):
            vi = np.flatnonzero(oc == "94080")
            ve = np.flatnonzero(oc == "75120")
            vmed = wq(Rc[vi, k, q], pop[origins[vi]], 0.5)
            w20 = pop[origins[ve]]
            r1[f"{T}min_{what[q]}"] = {"vincennes_median": round(vmed), "20e_median": round(wq(Rc[ve, k, q], w20, 0.5)),
                                       "share_of_20e_below_vincennes_median":
                                           round(float(w20[Rc[ve, k, q] < vmed].sum() / w20.sum()), 3)}
    print(pd.DataFrame(r1).T.to_string())
    head = {"R1_vincennes_vs_20e": r1,
            "at_or_above_paris_median": {
                f"{kind}_{net}_{T}min_{m}_{R}m": int(((out.kind == kind) & (out.network == net) & (out.budget_min == T)
                                                       & (out.measure == m) & (out.radius_m == R)
                                                       & (out.paris_pct >= 50)).sum())
                for kind, net in (("GPE", "current"), ("GPE", a.net), ("RER", "current"))
                for T in BUDGETS for m in what for R in map(int, a.radii)},
            "paris_median": {f"{r.budget_min}min_{r.measure}": round(r.p50) for r in paris_t.itertuples()}}
    results.record("station_reach", head, tables={"paris": paris_t.round(0)}, matrices=[mxc.dir.name, mxg.dir.name],
                   gpe_stations=int((S.kind == "GPE").sum()), rer_stations=int((S.kind == "RER").sum()),
                   min_activity=a.min_activity)
    print(f"{time.time() - t0:.0f} s", file=sys.stderr)


if __name__ == "__main__":
    main()
