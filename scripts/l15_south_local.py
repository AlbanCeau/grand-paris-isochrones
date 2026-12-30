"""Line 15 South, position S2: local connectivity beyond walking distance of the stations, and
the feeders (buses, trams) that carry it.

Needs the live server (uv run idf-transit live); no bundle or matrix is loaded here. Stages, each
writing its tables to results/l15_south/ (names starting with local_), in this order:

    uv run python scripts/l15_south_local.py access     # today's time from each L15S station to every cell
    uv run python scripts/l15_south_local.py forward    # the other way, from the lattice origins (asymmetry)
    uv run python scripts/l15_south_local.py feeders    # journeys before boarding line 15 (l15s network)
    uv run python scripts/l15_south_local.py elsewhere  # coarse origins 3.5-10 km from the line
    uv run python scripts/l15_south_local.py report     # all tables and local.json (no server needed)
    uv run python scripts/l15_south_local.py all

Definitions (all here):
- minutes to a platform: the model's median time (08:00-09:00, Tue 2026-12-08) on TODAY's network
  from the station's point to the cell (measured station -> cell; "forward" checks cell -> station),
  plus the station's street-to-platform time (scenarios.ACCESS_S = 120 s). Three variants per
  station: walking only (all modes off), walking + bus + tram (metro, RER, Transilien off), any means.
  Times are whole minutes (the server's); walking-only searches stop at ~30 min.
- sheds (a cell's best station is the one with the least any-means time):
  walk: walking is the best or within WALK_TOL_MIN of it; bus/tram: a bus or tram is faster than
  walking by more than that and at least as fast as rail; rail: metro/RER/Transilien is faster
  still; none: more than NONE_MIN to a platform by any means.
- gains: residents (or jobs) reached within T minutes on l15s (or gpe2031) minus on current, from
  results/l15_south/origins_reach.npz (l15_south_origins.py: 943 origins on a 400 m lattice).
- population represented by an origin: the residents of the band's cells (within 3.5 km crow-fly of
  a station, outside Paris) whose nearest lattice origin it is (within REPRESENT_M).
- virtual feeder (an upper bound, inferred, not a model run): 3 min walk to a stop + 2.5 min wait
  + crow-fly x 1.3 at 20 km/h + 2 min to the platform; bike: 2 min to park + crow-fly x 1.3 at
  15 km/h + 2 min. Reach is transferred with the measured curve of gain against minutes to a platform.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

from idf_transit.l15_south import SERVER, SIDEWAYS, direction_class, grid, route, tt, xy
from idf_transit.l15_south import stations as l15s_stations
from idf_transit.stats import wmean, wmedian

OUT = Path(__file__).parent.parent / "results" / "l15_south"
PLATFORM_MIN = 2  # scenarios.ACCESS_S = 120 s, street to platform at every GPE station
WALK_TOL_MIN = 1  # a bus must beat walking by more than this to make a bus-shed
NONE_MIN = 20
BAND_M = 3500
ACCESS_M = 7000  # access times are kept for cells within this crow-fly distance of a station
REPRESENT_M = 450
DETOUR = 1.3
WALK_KMH, FEEDER_KMH, BIKE_KMH = 4.8, 20.0, 15.0
FEEDER_FIXED_MIN = 3 + 2.5 + PLATFORM_MIN  # walk to the stop, half a 5-min headway, platform
BIKE_FIXED_MIN = 2 + PLATFORM_MIN
RAIL_OFF = "metro,rer,transilien"
ALL_OFF = "metro,rer,transilien,tram,bus"
SECTORS = ["N", "ENE", "ESE", "S", "WSW", "WNW"]  # 60 degrees each, centred on 0, 60, ... 300


def tt_off(lat: float, lon: float, scenario: str, off: str = "") -> np.ndarray:
    """idf_transit.l15_south.tt with modes taken out (/api/tt's off=): minutes, NaN = unreached."""
    q = {"lat": lat, "lon": lon, "dep": "08:00", "scenario": scenario, "ref": scenario, "baseline": 0, "off": off}
    with urllib.request.urlopen(f"{SERVER}/api/tt?{urllib.parse.urlencode(q)}", timeout=120) as r:
        a = np.frombuffer(r.read(), np.uint8)
    return a[:len(grid())]


def station_xy(st: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    sx, sy = np.array([xy(la, lo) for la, lo in zip(st["lat"], st["lon"])]).T
    return sx, sy


def crow(st: pd.DataFrame, cells: np.ndarray | None = None) -> np.ndarray:
    """Crow-fly metres [cell, station]."""
    g = grid()
    sx, sy = station_xy(st)
    cx, cy = g["cx"].to_numpy(), g["cy"].to_numpy()
    if cells is not None:
        cx, cy = cx[cells], cy[cells]
    return np.hypot(cx[:, None] - sx, cy[:, None] - sy)


# ---------------------------------------------------------------- access (server)

def stage_access() -> None:
    st = l15s_stations()
    d = crow(st)
    cells = np.flatnonzero(d.min(1) <= ACCESS_M)
    t = np.full((len(st), 3, len(cells)), 255, np.uint8)
    for k, s in st.iterrows():
        for j, off in enumerate(("", RAIL_OFF, ALL_OFF)):
            t[k, j] = tt_off(s.lat, s.lon, "current", off)[cells]
        print(s["name"], [int((t[k, j] <= 18).sum()) for j in range(3)], file=sys.stderr, flush=True)
    np.savez_compressed(OUT / "local_access.npz", cells=cells, t=t, stations=st["name"].to_numpy(str),
                        variants=["any", "bus_tram_walk", "walk"])
    print(f"wrote local_access.npz ({len(cells)} cells x {len(st)} stations x 3)")


def stage_forward() -> None:
    """The other way: from each lattice origin's point to the cells holding the stations, on current
    (any means, and walking only): the asymmetry of 'travel is roughly symmetric'."""
    st = l15s_stations()
    g = grid()
    o = pd.read_csv(OUT / "origins.csv", usecols=["cell", "lat", "lon"])
    d = crow(st)
    scell = d.argmin(0)  # the cell holding each station
    assert (d.min(0) < 150).all()
    fwd = np.full((len(o), 2, len(st)), 255, np.uint8)
    for k, r in o.iterrows():
        fwd[k, 0] = tt_off(r.lat, r.lon, "current")[scell]
        fwd[k, 1] = tt_off(r.lat, r.lon, "current", ALL_OFF)[scell]
        if k % 200 == 0:
            print(k, file=sys.stderr, flush=True)
    np.savez_compressed(OUT / "local_forward.npz", cells=o["cell"].to_numpy(), fwd=fwd, station_cells=scell)
    print("wrote local_forward.npz")


# ---------------------------------------------------------------- shared tables (no server)

def minutes(a: np.ndarray) -> np.ndarray:
    a = a.astype(float)
    a[a == 255] = np.nan
    return a


def access_table() -> pd.DataFrame:
    """Every cell within ACCESS_M of a station: minutes to a platform on today's network (walking,
    walking + bus + tram, any means; each the best over the 16 stations), the best station, the shed."""
    g = grid()
    st = l15s_stations()
    A = np.load(OUT / "local_access.npz")
    cells, t = A["cells"], minutes(A["t"]) + PLATFORM_MIN
    d = crow(st, cells)
    inf = np.where(np.isnan(t), 999.0, t)
    best = (inf[:, 0] + d.T / 1e6).argmin(0)  # ties: the nearer station
    k = np.arange(len(cells))
    df = pd.DataFrame({"cell": cells, "pop": g["pop"].to_numpy()[cells], "jobs": g["jobs"].to_numpy()[cells],
                       "commune": g["commune"].to_numpy()[cells], "departement": g["departement"].to_numpy()[cells],
                       "any_min": inf[:, 0].min(0), "bustram_min": inf[:, 1].min(0), "walk_min": inf[:, 2].min(0),
                       "station": st["name"].to_numpy()[best], "station_k": best, "station_m": d[k, best].round(),
                       "near_k": d.argmin(1), "near_m": d.min(1).round()})
    df["shed"] = np.select([df.any_min > NONE_MIN, df.walk_min <= df.any_min + WALK_TOL_MIN,
                            df.bustram_min <= df.any_min], ["none", "walk", "bus_tram"], "rail")
    sx, sy = station_xy(st)
    cx, cy = g["cx"].to_numpy()[cells], g["cy"].to_numpy()[cells]
    bearing = np.degrees(np.arctan2(cx - sx[df.near_k], cy - sy[df.near_k])) % 360
    df["sector"] = np.array(SECTORS)[(np.round(bearing / 60) % 6).astype(int)]
    df["near_station"] = st["name"].to_numpy()[df.near_k]
    return df


def commune_names() -> dict:
    import pyarrow.parquet as pq

    from idf_transit.config import PROCESSED
    t = pq.read_table(PROCESSED / "communes_idf.parquet", columns=["code", "nom"]).to_pandas()
    return dict(zip(t["code"].astype(str), t["nom"]))


GAIN_T = (20, 25, 30, 35, 40, 45)


def origins_table() -> pd.DataFrame:
    """The lattice origins with their access (access_table), the population they stand for, and
    their gains: g_{side|all}_{pop|jobs}_{T}_{l15s|gpe2031} = reach on that network minus on current."""
    g = grid()
    acc = access_table().set_index("cell")
    o = pd.read_csv(OUT / "origins.csv", usecols=["cell", "lat", "lon", "pop", "jobs"])
    Z = np.load(OUT / "origins_reach.npz")
    assert (Z["cells"] == o["cell"].to_numpy()).all() and list(Z["networks"]) == ["current", "l15s", "gpe2031"]
    reach = Z["reach"].astype(float)
    for c in ("commune", "any_min", "bustram_min", "walk_min", "station", "station_m", "shed", "near_station", "near_m", "sector"):
        o[c] = acc.loc[o["cell"], c].to_numpy()
    names = commune_names()
    o["commune_name"] = [names.get(str(c), str(c)) for c in o["commune"]]
    # the band's residents each origin stands for
    band = acc[(acc.near_m <= BAND_M) & (acc.departement != "75") & (acc["pop"] > 0)]
    bx, by = g["cx"].to_numpy()[band.index], g["cy"].to_numpy()[band.index]
    ox, oy = g["cx"].to_numpy()[o["cell"]], g["cy"].to_numpy()[o["cell"]]
    rep = np.zeros(len(o))
    lost = 0.0
    for i0 in range(0, len(band), 2000):
        dd = np.hypot(bx[i0:i0 + 2000, None] - ox, by[i0:i0 + 2000, None] - oy)
        j, m = dd.argmin(1), dd.min(1)
        p = band["pop"].to_numpy()[i0:i0 + 2000]
        np.add.at(rep, j[m <= REPRESENT_M], p[m <= REPRESENT_M])
        lost += p[m > REPRESENT_M].sum()
    o["pop_rep"] = rep
    o.attrs["band_pop"], o.attrs["unrepresented_pop"] = float(band["pop"].sum()), float(lost)
    F = np.load(OUT / "local_forward.npz")
    assert (F["cells"] == o["cell"].to_numpy()).all()
    f = minutes(F["fwd"]) + PLATFORM_MIN
    o["fwd_any_min"] = np.where(np.isnan(f[:, 0]), 999.0, f[:, 0]).min(1)
    o["fwd_walk_min"] = np.where(np.isnan(f[:, 1]), 999.0, f[:, 1]).min(1)
    for T in GAIN_T:
        for n, net in ((1, "l15s"), (2, "gpe2031")):
            for w, wn in enumerate(("pop", "jobs")):
                o[f"g_side_{wn}_{T}_{net}"] = reach[:, n, SIDEWAYS, w, T] - reach[:, 0, SIDEWAYS, w, T]
                o[f"g_all_{wn}_{T}_{net}"] = reach[:, n, :, w, T].sum(1) - reach[:, 0, :, w, T].sum(1)
        for w, wn in enumerate(("pop", "jobs")):
            o[f"cur_side_{wn}_{T}"] = reach[:, 0, SIDEWAYS, w, T]
            o[f"cur_all_{wn}_{T}"] = reach[:, 0, :, w, T].sum(1)
    return o


# ---------------------------------------------------------------- feeders (server)

def gtfs_stops() -> pd.DataFrame:
    from idf_transit import network
    with zipfile.ZipFile(network.gtfs_path("l15s")) as z, z.open("stops.txt") as f:
        s = pd.read_csv(f, usecols=["stop_name", "stop_lat", "stop_lon"]).dropna()
    s["x"], s["y"] = xy(s["stop_lat"].to_numpy(), s["stop_lon"].to_numpy())
    return s


def hm(s: str) -> int:
    return int(s[:2]) * 60 + int(s[3:])


def stage_feeders(n_dest: int = 8, T: int = 40) -> None:
    """For every lattice origin more than 10 min walk from a platform: the n_dest most populated
    sideways cells that enter its T-minute set with line 15 South, and the median journey to each on
    l15s, taken apart before the first line 15 leg. Writes local_feeder_journeys.csv."""
    g = grid()
    pop = g["pop"].to_numpy()
    o = origins_table()
    stops = gtfs_stops()
    by_name = {n: d[["x", "y"]].to_numpy() for n, d in stops.groupby("stop_name")}
    st = l15s_stations()
    sx, sy = station_xy(st)

    def near(name: str, x: float, y: float):
        p = by_name.get(name)
        if p is None:
            return None
        return p[np.hypot(p[:, 0] - x, p[:, 1] - y).argmin()]

    rows = []
    sel = o[o.walk_min > 10]
    t0 = time.time()
    for n, (k, r) in enumerate(sel.iterrows()):
        cur = minutes(tt_off(r.lat, r.lon, "current"))
        new = minutes(tt_off(r.lat, r.lon, "l15s"))
        cls = direction_class(r.lat, r.lon)
        cand = np.flatnonzero((new <= T) & ~(cur <= T) & (cls == SIDEWAYS) & (pop > 0))
        cand = cand[np.argsort(-pop[cand])][:n_dest]
        ox, oy = xy(r.lat, r.lon)
        for c in cand:
            j = route(r.lat, r.lon, int(c), "l15s")
            legs = j.get("legs", [])
            i15 = next((i for i, l in enumerate(legs) if l.get("line") == "15" and l.get("type") == 1), None)
            row = {"cell": int(r.cell), "dest": int(c), "dest_pop": pop[c], "minutes": j.get("minutes"),
                   "minutes_current": cur[c], "departure": j.get("departure"), "uses_l15": i15 is not None}
            if i15 is not None:
                pre, l15 = legs[:i15], legs[i15]
                dep = hm(j["departure"])
                fix = lambda t, ref: t + 1440 if t < ref - 720 else t
                board15 = fix(hm(l15["board"]), dep)
                k15 = int(np.argmin([0 if n_ == l15["from"] else 1 for n_ in st["name"]]))
                row |= {"l15_station": l15["from"], "l15_to": l15["to"], "door_to_l15_min": board15 - dep,
                        "n_pre": len(pre), "pre_lines": "+".join(l["line"] for l in pre),
                        "pre_types": "+".join(str(l["type"]) for l in pre),
                        "origin_station_m": round(float(np.hypot(ox - sx[k15], oy - sy[k15])))}
                if pre:
                    first, last = pre[0], pre[-1]
                    b0, a1 = fix(hm(first["board"]), dep), fix(hm(last["alight"]), dep)
                    ride = sum(fix(hm(l["alight"]), dep) - fix(hm(l["board"]), dep) for l in pre)
                    row |= {"feeder": last["line"], "feeder_type": last["type"], "first_from": first["from"],
                            "last_to": last["to"], "pre_board_min": b0 - dep, "ride_min": ride,
                            "between_min": (a1 - b0) - ride, "to_l15_min": board15 - a1}
                    p0, p1 = near(first["from"], ox, oy), near(last["to"], sx[k15], sy[k15])
                    if p0 is not None and p1 is not None:
                        row |= {"walk_to_stop_m": round(float(np.hypot(p0[0] - ox, p0[1] - oy))),
                                "ride_crow_m": round(float(np.hypot(p0[0] - p1[0], p0[1] - p1[1])))}
                else:
                    row |= {"feeder": "walk", "feeder_type": -1}
            rows.append(row)
        if n % 100 == 0:
            print(n, len(sel), f"{time.time() - t0:.0f} s", file=sys.stderr, flush=True)
    pd.DataFrame(rows).to_csv(OUT / "local_feeder_journeys.csv", index=False)
    print(f"wrote local_feeder_journeys.csv ({len(rows)} journeys from {len(sel)} origins)")


# ---------------------------------------------------------------- elsewhere (server)

ELSE_MIN_M, ELSE_MAX_M, ELSE_BLOCK, ELSE_BLOCK_POP = 3500, 12000, 10, 3000


def stage_elsewhere() -> None:
    """Coarse origins outside the lattice: in each 2 km block (ELSE_BLOCK cells) with at least
    ELSE_BLOCK_POP residents between 3.5 and 12 km (crow-fly) of a Line 15 South station, outside
    Paris, the most populated cell's centre. Reach by class within 20..45 min on the three networks.
    Writes local_elsewhere.csv."""
    from idf_transit import layers
    from idf_transit.census import grid_index

    g, gi, st = grid(), grid_index(), l15s_stations()
    d = crow(st)
    near, dist = d.argmin(1), d.min(1)
    pop, jobs = g["pop"].to_numpy(), g["jobs"].to_numpy()
    ring = (dist > ELSE_MIN_M) & (dist <= ELSE_MAX_M) & (g["departement"].to_numpy() != "75")
    blk = (gi.ix // ELSE_BLOCK) * 100000 + (gi.iy // ELSE_BLOCK)
    t = pd.DataFrame({"cell": np.flatnonzero(ring), "blk": blk[ring], "pop": pop[ring]})
    bp = t.groupby("blk")["pop"].sum()
    t = t.sort_values("pop", ascending=False).drop_duplicates("blk")
    t["block_pop"] = bp.loc[t["blk"]].to_numpy()
    t = t[t.block_pop >= ELSE_BLOCK_POP].sort_values("cell")
    cells = t["cell"].to_numpy()
    rail = layers.load_stations()
    rail = rail[rail["main_mode"].isin(["metro", "rer", "transilien", "tram"])]
    rx, ry = xy(rail.geometry.y.to_numpy(), rail.geometry.x.to_numpy())
    names = commune_names()
    rows = []
    for n, c in enumerate(cells):
        lat, lon = float(g["lat"][c]), float(g["lon"][c])
        cls = direction_class(lat, lon)
        m31, mcur, _ = tt(lat, lon, "gpe2031", "current")
        ms, _, _ = tt(lat, lon, "l15s")
        dr = np.hypot(rx - g["cx"][c], ry - g["cy"][c])
        j = dr.argmin()
        row = {"cell": c, "lat": lat, "lon": lon, "commune": names.get(str(g["commune"][c]), g["commune"][c]),
               "block_pop": t["block_pop"].iloc[n], "l15s_station": st["name"][near[c]], "l15s_station_km": round(dist[c] / 1000, 1),
               "rail_station": rail["name"].iloc[j], "rail_lines": "/".join(rail["lines"].iloc[j]), "rail_station_m": round(dr[j])}
        for net, m in (("current", mcur), ("l15s", ms), ("gpe2031", m31)):
            for T in (20, 25, 30, 35, 40, 45):
                ok = m <= T
                row[f"side_pop_{T}_{net}"] = pop[ok & (cls == SIDEWAYS)].sum()
                row[f"all_pop_{T}_{net}"] = pop[ok].sum()
                row[f"all_jobs_{T}_{net}"] = jobs[ok].sum()
        rows.append(row)
        if n % 50 == 0:
            print(n, len(cells), file=sys.stderr, flush=True)
    pd.DataFrame(rows).to_csv(OUT / "local_elsewhere.csv", index=False)
    print(f"wrote local_elsewhere.csv ({len(rows)} origins)")


# ---------------------------------------------------------------- report (no server)


MEASURES = [f"g_{c}_{w}_{T}_{net}" for net in ("l15s", "gpe2031") for c in ("side", "all") for w in ("pop", "jobs")
            for T in (30, 35, 40, 45)]
HEAD = ["g_side_pop_35_l15s", "g_side_pop_40_l15s", "g_all_pop_40_l15s", "g_all_jobs_40_l15s",
        "g_side_pop_40_gpe2031", "g_all_pop_40_gpe2031"]
ACCESS_BINS = [0, 6, 8, 10, 12, 14, 16, 18, 20, 22, 24, 26, 28, 30, 35, 200]


def by_group(o: pd.DataFrame, key, cols=MEASURES) -> pd.DataFrame:
    rows = []
    for k, d in o.groupby(key, observed=True):
        w = d["pop_rep"]
        lab = lambda v: f"{v.left:g}-{v.right:g}" if isinstance(v, pd.Interval) else str(v)
        rows.append({"group": " | ".join(lab(v) for v in k) if isinstance(k, tuple) else lab(k), "origins": len(d), "residents_represented": round(w.sum()),
                     "any_min": round(wmean(d["any_min"].clip(upper=60), w), 1),
                     "walk_min_median": wmedian(d["walk_min"], w)}
                    | {c: round(wmean(d[c], w)) for c in cols} | {f"median_{c}": round(wmedian(d[c], w)) for c in HEAD})
    return pd.DataFrame(rows)


def decay_curve(o: pd.DataFrame, col: str):
    """Mean gain (weighted by residents represented) against minutes to a platform, made
    non-increasing; a function minutes -> gain (linear between bin means, flat outside)."""
    b = pd.cut(o["any_min"], ACCESS_BINS)
    xs, ys = [], []
    for _, d in o.groupby(b, observed=True):
        xs.append(wmean(d["any_min"].clip(upper=45), d["pop_rep"]))
        ys.append(wmean(d[col], d["pop_rep"]))
    ys = np.minimum.accumulate(np.array(ys))
    xs = np.array(xs)
    return (lambda a: np.interp(a, xs, ys)), xs, ys


def stage_report() -> None:
    g = grid()
    st = l15s_stations()
    o = origins_table()
    acc = access_table()
    H: dict = {"networks": "l15s (current + Line 15 South) and gpe2031 against current; today's buses in all",
               "window": "median over departures 08:00-09:00, Tue 2026-12-08",
               "rules": {"platform_min": PLATFORM_MIN, "walk_tolerance_min": WALK_TOL_MIN, "none_beyond_min": NONE_MIN,
                         "band_m": BAND_M, "represent_m": REPRESENT_M}}
    W = o["pop_rep"]
    H["population"] = {"origins": len(o), "band_residents": round(o.attrs["band_pop"]),
                       "represented": round(W.sum()), "unrepresented": round(o.attrs["unrepresented_pop"]),
                       "origin_cells_residents": round(o["pop"].sum())}

    # 0. the PI's first look (crow-fly rings, weighted by the origin cells' own residents)
    ring = pd.cut(o["near_m"], [0, 500, 1000, 1500, 2000, 2500, 3500])
    H["check_crowfly_rings_side_pop_35_l15s"] = {str(k): round(wmean(d["g_side_pop_35_l15s"], d["pop"]))
                                                 for k, d in o.groupby(ring, observed=True)}

    # 1a. asymmetry: station -> cell (used) against origin point -> the station's cell
    ok = (o.any_min < 900) & (o.fwd_any_min < 900)
    dif = (o.fwd_any_min - o.any_min)[ok]
    okw = (o.walk_min < 900) & (o.fwd_walk_min < 900)
    difw = (o.fwd_walk_min - o.walk_min)[okw]
    H["asymmetry_forward_minus_reverse_min"] = {
        "any_means": {"n": int(ok.sum()), "mean": round(dif.mean(), 2), "median": float(dif.median()),
                      "abs_p50": float(dif.abs().median()), "abs_p90": float(dif.abs().quantile(.9)),
                      "within_2_min_share": round(float((dif.abs() <= 2).mean()), 3)},
        "walking": {"n": int(okw.sum()), "mean": round(difw.mean(), 2), "abs_p50": float(difw.abs().median()),
                    "abs_p90": float(difw.abs().quantile(.9)), "within_2_min_share": round(float((difw.abs() <= 2).mean()), 3)}}

    # 1b. gains by shed, by minutes to a platform (any means; walking), and the shares of the total gain
    o["access_bin"] = pd.cut(o["any_min"], ACCESS_BINS)
    o["walk_bin"] = pd.cut(o["walk_min"], [0, 6, 8, 10, 12, 15, 20, 25, 33, 2000],
                           labels=["<=6", "6-8", "8-10", "10-12", "12-15", "15-20", "20-25", "25-33", ">33 (not walkable in 31 min)"])
    o["fwd_bin"] = pd.cut(o["fwd_any_min"], ACCESS_BINS)
    by_group(o, "shed").to_csv(OUT / "local_gain_by_shed.csv", index=False)
    by_group(o, "access_bin").to_csv(OUT / "local_gain_by_access.csv", index=False)
    by_group(o, "walk_bin").to_csv(OUT / "local_gain_by_walk.csv", index=False)
    by_group(o, "fwd_bin").to_csv(OUT / "local_gain_by_access_forward.csv", index=False)
    o["access_bin4"] = pd.cut(o["any_min"], [0, 10, 12, 14, 16, 18, 20])
    by_group(o[o.any_min <= 20], ["access_bin4", "shed"], HEAD).to_csv(OUT / "local_gain_by_shed_access.csv", index=False)
    groups = {"within 5 min of a platform (any means)": o.any_min <= 5, "within 10 min": o.any_min <= 10,
              "within 15 min": o.any_min <= 15, "within 20 min": o.any_min <= 20, "beyond 20 min": o.any_min > 20,
              "walk <= 10 min": o.walk_min <= 10, "walk <= 15 min": o.walk_min <= 15, "walk <= 20 min": o.walk_min <= 20,
              "walk > 10 min": o.walk_min > 10, "walk > 15 min": o.walk_min > 15, "walk > 20 min": o.walk_min > 20,
              "forward: within 10 min": o.fwd_any_min <= 10, "forward: within 15 min": o.fwd_any_min <= 15,
              "forward: within 20 min": o.fwd_any_min <= 20,
              "shed walk": o.shed == "walk", "shed bus_tram": o.shed == "bus_tram", "shed rail": o.shed == "rail",
              "shed none": o.shed == "none"}
    rows = []
    for name, m in groups.items():
        rows.append({"group": name, "origins": int(m.sum()), "residents_share": round(W[m].sum() / W.sum(), 4)}
                    | {f"share_{c}": round(float((o[c] * W)[m].sum() / (o[c] * W).sum()), 4) for c in HEAD})
    shares = pd.DataFrame(rows)
    shares.to_csv(OUT / "local_gain_shares.csv", index=False)
    H["gain_shares"] = {r["group"]: {"residents": r["residents_share"], "side_pop_35_l15s": r["share_g_side_pop_35_l15s"],
                                     "all_pop_40_l15s": r["share_g_all_pop_40_l15s"],
                                     "all_pop_40_gpe2031": r["share_g_all_pop_40_gpe2031"]} for r in rows}
    H["gain_by_shed"] = {r["group"]: {"origins": r["origins"], "residents": r["residents_represented"], "any_min": r["any_min"],
                                      **{c: r[c] for c in HEAD}} for r in by_group(o, "shed").to_dict("records")}

    # 1c. the S2 test: large changes beyond walking distance
    core = o.walk_min <= 10
    tests = {}
    for c, cur in (("g_side_pop_35_l15s", "cur_side_pop_35"), ("g_side_pop_40_l15s", "cur_side_pop_40"),
                   ("g_all_pop_40_l15s", "cur_all_pop_40"), ("g_all_pop_30_l15s", "cur_all_pop_30"),
                   ("g_side_pop_40_gpe2031", "cur_side_pop_40"), ("g_all_pop_40_gpe2031", "cur_all_pop_40")):
        y = wmedian(o[c][core], W[core])
        large = {"at least the walk-shed median": o[c] >= y, "at least half of it": o[c] >= y / 2,
                 "at least a quarter of it": o[c] >= y / 4,
                 "reach doubled (and >= 25,000 residents more)": (o[c] >= o[cur]) & (o[c] >= 25000)}
        t = {"yardstick_walk10_median_gain": round(y), "residents_walk_le10": round(W[core].sum()),
             "residents_walk_gt10": round(W[o.walk_min > 10].sum()), "residents_walk_gt15": round(W[o.walk_min > 15].sum())}
        for name, m in large.items():
            t[name] = {"residents_all": round(W[m].sum()),
                       "residents_walk_gt10": round(W[m & (o.walk_min > 10)].sum()),
                       "residents_walk_gt15": round(W[m & (o.walk_min > 15)].sum()),
                       "residents_walk_gt20": round(W[m & (o.walk_min > 20)].sum()),
                       "of_them_bus_tram_shed": round(W[m & (o.walk_min > 15) & (o.shed == "bus_tram")].sum()),
                       "of_them_rail_shed": round(W[m & (o.walk_min > 15) & (o.shed == "rail")].sum()),
                       "of_them_walk_shed": round(W[m & (o.walk_min > 15) & (o.shed == "walk")].sum()),
                       "share_of_walk_gt10": round(W[m & (o.walk_min > 10)].sum() / W[o.walk_min > 10].sum(), 3),
                       "share_of_walk_gt15": round(W[m & (o.walk_min > 15)].sum() / W[o.walk_min > 15].sum(), 3)}
        tests[c] = t
    H["s2_test"] = tests

    cols = ["cell", "lat", "lon", "commune", "commune_name", "pop", "jobs", "pop_rep", "station", "station_m", "near_station",
            "near_m", "sector", "walk_min", "bustram_min", "any_min", "fwd_any_min", "fwd_walk_min", "shed"]
    o[cols + [c for c in o.columns if c.startswith(("g_", "cur_"))]].round(1).to_csv(OUT / "local_origins.csv", index=False)

    # 2a. stations: residents by minutes to the platform, by walking, + bus/tram, + rail (today's network).
    A = np.load(OUT / "local_access.npz")
    t = minutes(A["t"]) + PLATFORM_MIN
    pop = g["pop"].to_numpy()[A["cells"]]
    rows = []
    for k, name in enumerate(st["name"]):
        r = {"station": name}
        for v, vn in enumerate(("any", "bustram", "walk")):
            for T in (10, 15, 20):
                r[f"res_{vn}_{T}"] = round(pop[t[k, v] <= T].sum())
        r["bustram_over_walk_15"] = round(r["res_bustram_15"] / r["res_walk_15"], 2)
        r["bustram_over_walk_20"] = round(r["res_bustram_20"] / r["res_walk_20"], 2)
        r["any_over_walk_20"] = round(r["res_any_20"] / r["res_walk_20"], 2)
        r["added_by_bustram_20"] = r["res_bustram_20"] - r["res_walk_20"]
        r["added_by_rail_20"] = r["res_any_20"] - r["res_bustram_20"]
        mine = acc[(acc.station_k == k) & (acc.any_min <= NONE_MIN)]
        for sh in ("walk", "bus_tram", "rail"):
            r[f"shed_{sh}_res"] = round(mine["pop"][mine.shed == sh].sum())
        band = acc[(acc.near_k == k) & (acc.near_m <= BAND_M) & (acc.departement != "75")]
        r["band_res"] = round(band["pop"].sum())
        r["band_res_beyond_20"] = round(band["pop"][band.any_min > 20].sum())
        rows.append(r)
    stations = pd.DataFrame(rows)
    stations.to_csv(OUT / "local_stations.csv", index=False)
    tot = stations.drop(columns="station").sum()
    H["stations_sum_overlapping"] = {c: int(tot[c]) for c in stations.columns if c.startswith("res_")}
    band = acc[(acc.near_m <= BAND_M) & (acc.departement != "75")]
    bp = band["pop"]
    H["band_access_today"] = {
        "residents": round(bp.sum()),
        **{f"walk_le_{T}": round(bp[band.walk_min <= T].sum()) for T in (10, 15, 20)},
        **{f"bustram_le_{T}": round(bp[band.bustram_min <= T].sum()) for T in (10, 15, 20)},
        **{f"any_le_{T}": round(bp[band.any_min <= T].sum()) for T in (10, 15, 20)},
        **{f"shed_{sh}": round(bp[band.shed == sh].sum()) for sh in ("walk", "bus_tram", "rail", "none")}}

    # 2b. feeders: the legs before line 15 on the journeys to newly reached sideways places (40 min)
    jf = OUT / "local_feeder_journeys.csv"
    if jf.exists():
        J = pd.read_csv(jf)
        J = J.merge(o[["cell", "pop_rep", "walk_min", "any_min", "shed", "near_station", "sector", "g_side_pop_40_l15s",
                       "commune_name"]], on="cell")
        J["w"] = J["pop_rep"] / J.groupby("cell")["dest"].transform("count")
        per_origin = J.groupby("cell").first()
        q75 = per_origin["g_side_pop_40_l15s"].quantile(.75)
        J["top_quartile"] = J["g_side_pop_40_l15s"] >= q75
        J["feeder"] = J["feeder"].fillna("no line 15 leg")
        one = J["n_pre"] == 1
        J["ride_kmh_crow"] = np.where(one & (J["ride_min"] > 0), J["ride_crow_m"] / 1000 / (J["ride_min"] / 60), np.nan)
        J["walk_to_stop_min"] = J["walk_to_stop_m"] * DETOUR / (WALK_KMH * 1000 / 60)
        J["wait_est_min"] = (J["pre_board_min"] - J["walk_to_stop_min"]).clip(lower=0)
        J["door_kmh_crow"] = J["origin_station_m"] / 1000 / (J["door_to_l15_min"] / 60)
        out = []
        for setname, d0 in (("all origins beyond a 10-min walk", J), ("top quartile of sideways gain", J[J.top_quartile])):
            for (fd,), d in d0.groupby(["feeder"]):
                stn = d.groupby("l15_station")["w"].sum().sort_values(ascending=False)
                out.append({"set": setname, "feeder": fd, "mode": {0: "tram", 1: "metro", 2: "rail", 3: "bus", -1: "walk"}.get(
                                d["feeder_type"].iloc[0] if d["feeder_type"].notna().any() else None, ""),
                            "residents": round(d["w"].sum()), "origins": d["cell"].nunique(), "journeys": len(d),
                            "stations": "; ".join(f"{n} ({v:.0f})" for n, v in stn.head(3).items()),
                            "ride_min": round(wmean(d["ride_min"].fillna(0), d["w"]), 1),
                            "pre_board_min": round(wmean(d["pre_board_min"].fillna(0), d["w"]), 1),
                            "wait_est_min": round(float(d["wait_est_min"].mean()), 1),
                            "to_l15_min": round(wmean(d["to_l15_min"].fillna(0), d["w"]), 1),
                            "door_to_l15_min": round(wmean(d["door_to_l15_min"].fillna(0), d["w"]), 1),
                            "origin_station_km": round(wmean(d["origin_station_m"].fillna(0), d["w"]) / 1000, 2),
                            "ride_kmh_crow": round(float(d["ride_kmh_crow"].median()), 1),
                            "door_kmh_crow": round(float(d["door_kmh_crow"].median()), 1)})
        F = pd.DataFrame(out).sort_values(["set", "residents"], ascending=[True, False])
        F.to_csv(OUT / "local_feeders.csv", index=False)
        modes = lambda d: {k: round(v) for k, v in d.groupby(d["feeder_type"].map(
            {0: "tram", 1: "metro", 2: "rail", 3: "bus", -1: "walk"}).fillna("no line 15 leg"))["w"].sum().items()}
        H["feeders"] = {"origins_beyond_10_min_walk": int((o.walk_min > 10).sum()),
                        "origins_with_new_sideways_cells_40": int(J["cell"].nunique()),
                        "top_quartile_threshold_side_pop_40": round(q75),
                        "residents_by_approach_all": modes(J), "residents_by_approach_top_quartile": modes(J[J.top_quartile]),
                        "top_lines_all": F[F.set.str.startswith("all")].head(15)[["feeder", "mode", "residents", "stations", "ride_min", "wait_est_min", "ride_kmh_crow"]].to_dict("records"),
                        "top_lines_top_quartile": F[F.set.str.startswith("top")].head(15)[["feeder", "mode", "residents", "stations", "ride_min", "wait_est_min", "ride_kmh_crow"]].to_dict("records")}
        bus = J[J["feeder_type"].isin([0, 3])]
        H["feeders"]["bus_tram_feeder_medians"] = {
            "journeys": len(bus), "ride_min": float(bus["ride_min"].median()), "pre_board_min": float(bus["pre_board_min"].median()),
            "wait_est_min": round(float(bus["wait_est_min"].median()), 1), "to_l15_min": float(bus["to_l15_min"].median()),
            "door_to_l15_min": float(bus["door_to_l15_min"].median()), "ride_kmh_crow": round(float(bus["ride_kmh_crow"].median()), 1),
            "door_kmh_crow": round(float(bus["door_kmh_crow"].median()), 1)}
        # per station: how the gaining origins beyond a 10-min walk reach it
        fs = []
        for name, d in J[J.uses_l15].groupby("l15_station"):
            m = modes(d)
            lines = d[d["feeder_type"].isin([0, 3])].groupby("feeder")["w"].sum().sort_values(ascending=False)
            fs.append({"l15_station": name, "residents": round(d["w"].sum())} | {f"by_{k}": m.get(k, 0) for k in ("walk", "bus", "tram", "metro", "rail")}
                      | {"lines": "; ".join(f"{n} ({v:.0f})" for n, v in lines.head(5).items())})
        pd.DataFrame(fs).to_csv(OUT / "local_feeder_stations.csv", index=False)
        J.round(2).to_csv(OUT / "local_feeder_journeys_annotated.csv", index=False)

    # 3a. short trips: reach within 20, 25, 30 min from the lattice
    short = {}
    for T in (20, 25, 30):
        for c in ("all_pop", "all_jobs", "side_pop"):
            gcol, ccol = f"g_{c}_{T}_l15s", f"cur_{c}_{T}"
            big = (o[gcol] >= 0.25 * o[ccol]) & (o[gcol] >= 10000)
            short[f"{c}_{T}"] = {
                "mean_gain": round(wmean(o[gcol], W)), "mean_current": round(wmean(o[ccol], W)),
                "relative": round(wmean(o[gcol], W) / wmean(o[ccol], W), 4),
                "share_of_gain_walk_le10": round(float((o[gcol] * W)[o.walk_min <= 10].sum() / max((o[gcol] * W).sum(), 1)), 3),
                "share_of_gain_walk_le15": round(float((o[gcol] * W)[o.walk_min <= 15].sum() / max((o[gcol] * W).sum(), 1)), 3),
                "residents_gain_25pct_and_10k": round(W[big].sum()),
                "of_them_walk_gt10": round(W[big & (o.walk_min > 10)].sum()),
                "of_them_walk_gt15": round(W[big & (o.walk_min > 15)].sum())}
    H["short_trips_l15s"] = short
    rows = []
    for (code, name), d in o.groupby(["commune", "commune_name"]):
        w = d["pop_rep"]
        r = {"commune": code, "name": name, "origins": len(d), "residents_represented": round(w.sum()),
             "walk_le10_share": round(w[d.walk_min <= 10].sum() / max(w.sum(), 1), 2), "any_min": round(wmean(d["any_min"].clip(upper=60), w), 1)}
        for T in (20, 25, 30):
            r[f"all_pop_{T}_current"] = round(wmean(d[f"cur_all_pop_{T}"], w))
            r[f"all_pop_{T}_gain"] = round(wmean(d[f"g_all_pop_{T}_l15s"], w))
            r[f"side_pop_{T}_gain"] = round(wmean(d[f"g_side_pop_{T}_l15s"], w))
        r["all_pop_30_rel"] = round(r["all_pop_30_gain"] / max(r["all_pop_30_current"], 1), 3)
        far = d[d.walk_min > 10]
        r["beyond10_all_pop_30_gain"] = round(wmean(far["g_all_pop_30_l15s"], far["pop_rep"])) if len(far) and far["pop_rep"].sum() else 0
        rows.append(r)
    pd.DataFrame(rows).sort_values("all_pop_30_gain", ascending=False).to_csv(OUT / "local_short_trips_communes.csv", index=False)
    far = o[o.walk_min > 10].sort_values("g_all_pop_30_l15s", ascending=False).head(60)
    far[["cell", "lat", "lon", "commune_name", "near_station", "near_m", "sector", "walk_min", "any_min", "shed", "pop_rep",
         "cur_all_pop_30", "g_all_pop_30_l15s", "g_side_pop_30_l15s", "g_all_pop_25_l15s", "g_all_pop_20_l15s"]].round(0).to_csv(
        OUT / "local_short_trips_places.csv", index=False)

    # 3b. elsewhere: 3.5-12 km from the line
    ef = OUT / "local_elsewhere.csv"
    if ef.exists():
        E = pd.read_csv(ef)
        yard = tests["g_side_pop_40_l15s"]["yardstick_walk10_median_gain"]
        for net in ("l15s", "gpe2031"):
            for T in (30, 35, 40):
                E[f"g_side_pop_{T}_{net}"] = E[f"side_pop_{T}_{net}"] - E[f"side_pop_{T}_current"]
                E[f"g_all_pop_{T}_{net}"] = E[f"all_pop_{T}_{net}"] - E[f"all_pop_{T}_current"]
        E["big_l15s"] = (E["g_all_pop_40_l15s"] >= 50000) & (E["g_all_pop_40_l15s"] >= 0.1 * E["all_pop_40_current"])
        E["big_gpe2031"] = (E["g_all_pop_40_gpe2031"] >= 50000) & (E["g_all_pop_40_gpe2031"] >= 0.1 * E["all_pop_40_current"])
        keep = ["cell", "lat", "lon", "commune", "block_pop", "l15s_station", "l15s_station_km", "rail_station", "rail_lines",
                "rail_station_m", "all_pop_30_current", "all_pop_40_current", "side_pop_40_current"] + [
            c for c in E.columns if c.startswith("g_")] + ["big_l15s", "big_gpe2031"]
        E[keep].sort_values("g_all_pop_40_l15s", ascending=False).to_csv(OUT / "local_elsewhere_gains.csv", index=False)
        bp_ = E["block_pop"]
        H["elsewhere"] = {
            "origins": len(E), "block_residents": round(bp_.sum()), "rule_big": "all-class residents within 40 min: +50,000 and +10%",
            "walkshed_yardstick_side_pop_40": yard,
            **{f"mean_g_{c}_{T}_{net}": round(wmean(E[f"g_{c}_{T}_{net}"], bp_)) for net in ("l15s", "gpe2031")
               for c in ("side_pop", "all_pop") for T in (30, 40)},
            "big_l15s": {"origins": int(E.big_l15s.sum()), "block_residents": round(bp_[E.big_l15s].sum())},
            "big_gpe2031": {"origins": int(E.big_gpe2031.sum()), "block_residents": round(bp_[E.big_gpe2031].sum())},
            "side_ge_yardstick_l15s": {"origins": int((E.g_side_pop_40_l15s >= yard).sum()),
                                       "block_residents": round(bp_[E.g_side_pop_40_l15s >= yard].sum())},
            "side_ge_half_yardstick_l15s": {"origins": int((E.g_side_pop_40_l15s >= yard / 2).sum()),
                                            "block_residents": round(bp_[E.g_side_pop_40_l15s >= yard / 2].sum())},
            "top_l15s": E.sort_values("g_all_pop_40_l15s", ascending=False).head(15)[
                ["commune", "rail_station", "rail_lines", "rail_station_m", "l15s_station", "l15s_station_km", "all_pop_40_current",
                 "g_all_pop_40_l15s", "g_side_pop_40_l15s", "g_all_pop_30_l15s", "g_all_pop_40_gpe2031"]].to_dict("records")}

    # 4. the virtual feeder and the bike: an upper bound by transfer, not a model run
    c = band[band["pop"] > 0].copy()
    c["today"] = c["any_min"].clip(upper=120)
    km = c["near_m"] * DETOUR / 1000
    c["feeder"] = np.minimum(c["today"], FEEDER_FIXED_MIN + km / FEEDER_KMH * 60)
    c["bike"] = np.minimum(c["today"], BIKE_FIXED_MIN + km / BIKE_KMH * 60)
    c["walk_formula"] = PLATFORM_MIN + km / WALK_KMH * 60
    vf: dict = {"band_residents": round(c["pop"].sum()),
                "formula_check_walk": {"note": "model walking minutes minus crow-fly x 1.3 at 4.8 km/h + 2, cells walkable in the model",
                                       "mean": round(float((c.walk_min - c.walk_formula)[c.walk_min < 900].mean()), 2),
                                       "median": round(float((c.walk_min - c.walk_formula)[c.walk_min < 900].median()), 2)}}
    curves = {}
    curve_rows = None
    for col in ("g_side_pop_35_l15s", "g_side_pop_40_l15s", "g_all_pop_40_l15s", "g_all_jobs_40_l15s", "g_all_pop_40_gpe2031"):
        f, xs, ys = decay_curve(o, col)
        curves[col] = f
        curve_rows = pd.DataFrame({"any_min": xs.round(1)}) if curve_rows is None else curve_rows
        curve_rows[col] = ys.round()
    curve_rows.to_csv(OUT / "local_decay_curve.csv", index=False)
    # half-life of the gain in minutes to a platform (log-linear fit between 6 and 24 min)
    xs, ys = curve_rows["any_min"].to_numpy(), curve_rows["g_side_pop_35_l15s"].to_numpy()
    m = (xs >= 5) & (xs <= 24) & (ys > 0)
    slope = np.polyfit(xs[m], np.log(ys[m]), 1)[0]
    H["decay_half_life_min_side_pop_35"] = round(float(-np.log(2) / slope), 2)
    xs2, ys2 = curve_rows["any_min"].to_numpy(), curve_rows["g_all_pop_40_l15s"].to_numpy()
    m2 = (xs2 >= 5) & (xs2 <= 24) & (ys2 > 0)
    H["decay_half_life_min_all_pop_40"] = round(float(-np.log(2) / np.polyfit(xs2[m2], np.log(ys2[m2]), 1)[0]), 2)
    for mode in ("today", "feeder", "bike"):
        vf[mode] = {f"residents_within_{T}": round(c["pop"][c[mode] <= T].sum()) for T in (10, 15, 20)}
        vf[mode]["mean_min"] = round(wmean(c[mode], c["pop"]), 1)
        vf[mode]["median_min"] = wmedian(c[mode], c["pop"])
    for mode in ("feeder", "bike"):
        sv = c["today"] - c[mode]
        c[f"save_{mode}"] = sv
        vf[mode] |= {"mean_saving_min": round(wmean(sv, c["pop"]), 1),
                     "residents_saving_ge_5": round(c["pop"][sv >= 5].sum()), "residents_saving_ge_10": round(c["pop"][sv >= 10].sum())}
        for col, f in curves.items():
            c[f"est_{mode}_{col}"] = f(c[mode]) - f(c["today"])
            vf[mode][f"est_mean_{col}"] = round(wmean(c[f"est_{mode}_{col}"], c["pop"]))
    for col, f in curves.items():
        vf.setdefault("today_curve_mean", {})[col] = round(wmean(f(c["today"]), c["pop"]))
        vf.setdefault("lattice_measured_mean", {})[col] = round(wmean(o[col], W))
    # sensitivity: slower and less frequent feeders (FNAUT: 14.9 km/h for RATP suburban buses, 2019)
    sens = []
    for kmh, headway in ((20, 5), (20, 10), (15, 5), (15, 10), (12, 10)):
        t_ = np.minimum(c["today"], 3 + headway / 2 + PLATFORM_MIN + km / kmh * 60)
        sens.append({"kmh": kmh, "headway_min": headway, "mean_min": round(wmean(t_, c["pop"]), 1),
                     "mean_saving_min": round(wmean(c["today"] - t_, c["pop"]), 1),
                     **{f"residents_within_{T}": round(c["pop"][t_ <= T].sum()) for T in (10, 15, 20)},
                     "residents_saving_ge_5": round(c["pop"][c["today"] - t_ >= 5].sum()),
                     **{f"est_mean_{col}": round(wmean(curves[col](t_) - curves[col](c["today"]), c["pop"]))
                        for col in ("g_side_pop_35_l15s", "g_side_pop_40_l15s", "g_all_pop_40_l15s")}})
    vf["sensitivity"] = sens
    pd.DataFrame(sens).to_csv(OUT / "local_virtual_feeder_sensitivity.csv", index=False)
    H["virtual_feeder"] = vf
    rows = []
    for (name, sec), d in c.groupby(["near_station", "sector"]):
        p = d["pop"]
        big = d.save_feeder >= 5
        r = {"station": name, "sector": sec, "residents": round(p.sum()), "residents_saving_ge_5": round(p[big].sum()),
             "today_min": round(wmean(d["today"], p), 1), "feeder_min": round(wmean(d["feeder"], p), 1),
             "bike_min": round(wmean(d["bike"], p), 1), "mean_saving_min": round(wmean(d["save_feeder"], p), 1),
             "crow_km_of_savers": round(wmean(d["near_m"][big], p[big]) / 1000, 2) if p[big].sum() else np.nan,
             "today_shed_bus_tram_res": round(p[d.shed == "bus_tram"].sum()), "today_beyond_20_res": round(p[d.today > 20].sum())}
        for col in ("g_side_pop_40_l15s", "g_all_pop_40_l15s"):
            r[f"est_feeder_{col}_sum_M"] = round(float((d[f"est_feeder_{col}"] * p).sum() / 1e6), 1)  # million resident x residents
            r[f"est_feeder_{col}_per_resident"] = round(wmean(d[f"est_feeder_{col}"], p))
            r[f"est_bike_{col}_per_resident"] = round(wmean(d[f"est_bike_{col}"], p))
        if jf.exists():
            jj = J[(J.near_station == name) & (J.sector == sec) & J["feeder_type"].isin([0, 3])]
            if len(jj):
                top = jj.groupby("feeder")["w"].sum().sort_values(ascending=False)
                r |= {"today_lines": "; ".join(f"{n} ({v:.0f})" for n, v in top.head(4).items()),
                      "today_ride_min": float(jj["ride_min"].median()), "today_wait_est_min": round(float(jj["wait_est_min"].median()), 1),
                      "today_ride_kmh_crow": round(float(jj["ride_kmh_crow"].median()), 1),
                      "today_door_to_l15_min": float(jj["door_to_l15_min"].median())}
        rows.append(r)
    V = pd.DataFrame(rows)
    V.sort_values("residents_saving_ge_5", ascending=False).to_csv(OUT / "local_virtual_feeder.csv", index=False)
    show = ["station", "sector", "residents", "residents_saving_ge_5", "today_min", "feeder_min", "mean_saving_min",
            "est_feeder_g_all_pop_40_l15s_per_resident", "est_feeder_g_all_pop_40_l15s_sum_M"] + (
        ["today_lines", "today_ride_kmh_crow", "today_wait_est_min"] if "today_lines" in V else [])
    H["virtual_feeder"]["top10_by_residents_saving_ge_5"] = V.sort_values("residents_saving_ge_5", ascending=False).head(10)[show].to_dict("records")
    H["virtual_feeder"]["top10_by_estimated_reach"] = V.sort_values("est_feeder_g_all_pop_40_l15s_sum_M", ascending=False).head(10)[show].to_dict("records")
    bs = V.groupby("station")[["residents", "residents_saving_ge_5", "est_feeder_g_all_pop_40_l15s_sum_M"]].sum().sort_values(
        "residents_saving_ge_5", ascending=False)
    H["virtual_feeder"]["by_station"] = bs.round(1).reset_index().to_dict("records")
    c[["cell", "pop", "near_station", "near_m", "sector", "shed", "walk_min", "bustram_min", "today", "feeder", "bike",
       "est_feeder_g_all_pop_40_l15s", "est_bike_g_all_pop_40_l15s"]].round(1).to_csv(OUT / "local_cells.csv", index=False)

    (OUT / "local.json").write_text(json.dumps(H, indent=1, ensure_ascii=False, default=float))
    print(f"wrote {OUT}/local.json and the local_*.csv tables")




if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("stage", choices=["access", "forward", "feeders", "elsewhere", "report", "all"])
    a = ap.parse_args()
    stages = ["access", "forward", "feeders", "elsewhere", "report"] if a.stage == "all" else [a.stage]
    for s in stages:
        globals()[f"stage_{s}"]()
