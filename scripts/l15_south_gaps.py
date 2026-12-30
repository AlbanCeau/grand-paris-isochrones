"""The gaps in one isochrone of Line 15 South, explained (NOTES.md 2026-12-12, position S3).

From a click at the L15 x M8 crossing (Créteil L'Échat), network gpe2031 (the live server's
/api/tt: median over 08:00-09:00 departures, Tue 2026-12-08), for T = 30, 35, 40, 45 min:

1. the reached cells and three envelopes: (a) "disc": the disc round the origin whose radius is
   the 90th percentile of the crow-fly distance of the residents reached within T; (b) "hull":
   the convex hull of the reached cells' centres; (c) "local": the part of the disc outside Paris
   (département 75), where the named holes are;
2. every unreached cell of an envelope by class: nobody there (no resident, no job), jobs only,
   near miss (reached within T + 5), populated and missed; for the populated ones the median
   journey (/api/route) taken apart (walk + first wait, minutes in vehicles by mode, transfers,
   walk at the end) and a main cause by the rules of ``cause``;
3. the named holes (communes or parts of them): residents missed, causes, example journeys;
4. counterfactuals from the reached rail stations (heavy rail and GPE): a virtual feeder
   (ticket #5: 20 km/h, every 5 min), a bike at 15 km/h, and walking (a consistency check);
5. with --best-minute, the effect of the median over the window: each cell's time at its best
   and worst departure minute and at quartiles (loads the gpe2031 bundle in this process,
   ~1 GB: run it alone), and without a bundle the medians of windows shifted by 10 min.

    cd scripts && uv run python l15_south_gaps.py [--lat 48.7965 --lon 2.4495] [--best-minute]
        [--landuse FILE.parquet] [--map DIR] [--cache DIR] [--no-write]

The live server must run (uv run idf-transit live). Writes results/l15_south/gaps.json (headline
figures), gaps_cells.csv (one row per populated cell of the T = 40 disc or hull missed at 30 min,
with its journey and cause) and gaps_holes.csv (per named hole). --landuse: a cells x class table
(cell, landuse, name) made by l15_south_gaps_landuse.py from OSM, to name what the empty cells are.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import shapely

from idf_transit import scenarios
from idf_transit.bundle import path_for
from idf_transit.config import PROCESSED, WALK_SPEED_M_S
from idf_transit.l15_south import grid, route, tt, xy
from idf_transit.stats import wquantile

OUT = Path(__file__).parent.parent / "results" / "l15_south"
NET, REF = "gpe2031", "current"
TS = (30, 35, 40, 45)
T_MAIN = (30, 35, 40)
NEAR = 5  # near miss: reached within T + NEAR
CELL_KM2 = 0.04
EGRESS_LONG = 10  # min: a walk at the end longer than this, from a rail stop, is a "last mile" miss
RAIL_MARGIN = 15  # min: rail ride alone > T - RAIL_MARGIN is "too far by rail"
HUB_WALK = 5  # min: the journey to a station's cell ends at its own platforms if the walk after is at most this
DETOUR = 1.3  # street distance / crow-fly
FEEDER_KMH, FEEDER_WAIT, FEEDER_WALK = 20.0, 2.5, 2.0
BIKE_KMH, BIKE_PARK = 15.0, 2.0
PARTS = ["walk_wait_first", "l15", "gpe_other", "metro", "rer", "train", "tram", "bus", "transfers", "walk_end"]
RAIL_PARTS = ["l15", "gpe_other", "metro", "rer", "train"]
CAUSES = ["far_rail", "bus_tram", "last_mile_walk", "transfers", "other", "no_journey"]

# The named holes: a commune (INSEE), or a part of one. Vitry is split by the RER C (the line
# through its two stations, Vitry-sur-Seine and Les Ardoines, extended).
RER_C = ((48.8003, 2.4028), (48.7835, 2.4085))  # (lat, lon) of the two Vitry stations
HOLES = {
    "Vitry-sur-Seine, east of the RER C": ("94081", "east"),
    "Vitry-sur-Seine, centre and plateau (west of the RER C)": ("94081", "west"),
    "Alfortville": ("94002", None),
    "Champigny-sur-Marne": ("94017", None),
    "Saint-Maur-des-Fossés": ("94068", None),
    "Choisy-le-Roi": ("94022", None),
    "Maisons-Alfort": ("94046", None),
    "Bonneuil-sur-Marne": ("94011", None),
    "Ivry-sur-Seine": ("94041", None),
    "Thiais": ("94073", None),
    "Créteil": ("94028", None),
    "Villejuif": ("94076", None),
    "Valenton": ("94074", None),
    "Villeneuve-Saint-Georges": ("94078", None),
    "Sucy-en-Brie": ("94071", None),
    "Joinville-le-Pont": ("94042", None),
    "Limeil-Brévannes": ("94044", None),
    "Chennevières-sur-Marne": ("94019", None),
    "Orly": ("94054", None),
}


def hm(s: str) -> int:
    return int(s[:2]) * 60 + int(s[3:])


def cell_at(g: pd.DataFrame) -> dict:
    return {(int(x) // 200, int(y) // 200): i for i, (x, y) in enumerate(zip(g["x"], g["y"]))}


def rail_stations() -> pd.DataFrame:
    """Heavy rail stations of gpe2031: today's metro, RER and Transilien stations, and the GPE's."""
    t = pd.read_parquet(PROCESSED / "transit_stations.parquet")
    t = t[t.main_mode.isin(["metro", "rer", "transilien"])]
    pts = shapely.from_wkb(t.geometry.to_numpy())
    a = pd.DataFrame({"name": t.name.to_numpy(), "lines": ["/".join(x) for x in t.lines], "lat": shapely.get_y(pts),
                      "lon": shapely.get_x(pts), "gpe": False})
    st = scenarios.stations()
    codes = sorted({c for s in scenarios.sections_for(NET) for c in s.stations})
    b = st.loc[codes].reset_index()
    b = pd.DataFrame({"name": b.name, "lines": "GPE", "lat": b.lat, "lon": b.lon, "gpe": True})
    return pd.concat([a, b], ignore_index=True)


def stop_coords() -> dict:
    """Stop name -> (x, y) of every stop with that name (EPSG:3035), from the bundle's files
    (no bundle loaded): to measure a bus ride's crow-fly length from its two stops' names."""
    f = path_for(NET)
    names = np.load(f / "lines" / "stop_name.npy", allow_pickle=True)
    sv, s = np.load(f / "streets" / "stop_vertex.npy"), np.load(f / "streets" / "stop.npy")
    la = np.load(f / "streets" / "fixed_lats.npy", mmap_mode="r")
    lo = np.load(f / "streets" / "fixed_lons.npy", mmap_mode="r")
    ok = sv >= 0
    x, y = xy(np.asarray(la[sv[ok]]) / 1e7, np.asarray(lo[sv[ok]]) / 1e7)
    out: dict = {}
    for n, px, py in zip(names[s[ok]], x, y):
        out.setdefault(str(n), []).append((px, py))
    return {k: np.array(v) for k, v in out.items()}


def leg_part(leg: dict) -> str:
    t, name = leg["type"], leg["line"]
    if t == 1:
        return "l15" if name == "15" else "gpe_other" if name in ("16", "17", "18") else "metro"
    if t == 2:
        return "rer" if name in ("A", "B", "C", "D", "E") else "train"
    return "tram" if t in (0, 5, 6, 7) else "bus"


def take_apart(r: dict, near_xy: tuple[float, float], stops: dict) -> dict:
    """One journey (/api/route) in minutes by part. Board and alight times are whole minutes
    (truncated), so each part is good to about a minute; they sum to the journey's minutes."""
    row = {"minutes": r.get("minutes"), "walk_only": bool(r.get("walk_only")), "rides": len(r.get("legs", [])),
           **{k: 0.0 for k in PARTS}, "legs": "", "first_stop": "", "last_stop": "", "last_part": "",
           "bus_min": 0.0, "bus_km": np.nan, "bus_kmh": np.nan, "bus_wait": np.nan, "bus_line": ""}
    legs = r.get("legs") or []
    if r.get("minutes") is None:
        return row
    if not legs:
        row["walk_end"] = float(r["minutes"])
        row["legs"] = "walk"
        return row
    dep = hm(r["departure"])
    fix = lambda t: t + 1440 if t < dep - 60 else t
    row["walk_wait_first"] = fix(hm(legs[0]["board"])) - dep
    txt, km, bmin, bwait, blines = [], 0.0, 0.0, 0.0, []
    for i, leg in enumerate(legs):
        b, a = fix(hm(leg["board"])), fix(hm(leg["alight"]))
        part = leg_part(leg)
        row[part] += a - b
        gap = b - fix(hm(legs[i - 1]["alight"])) if i else None
        if i:
            row["transfers"] += gap
        txt.append(f"{leg['line']} {leg['from']} {leg['board']} > {leg['to']} {leg['alight']}")
        if part == "bus":
            bmin += a - b
            bwait += gap if i else 0.0
            blines.append(leg["line"])
            p, q = stops.get(leg["from"]), stops.get(leg["to"])
            if p is not None and q is not None:  # the pair of same-named stops closest to each other
                d = np.hypot(p[:, None, 0] - q[None, :, 0], p[:, None, 1] - q[None, :, 1])
                if len(p) * len(q) > 1:  # names repeat across the region: weigh by the distance to the destination
                    d = d + 0.0 * d
                    far = np.hypot(q[:, 0] - near_xy[0], q[:, 1] - near_xy[1])[None, :]
                    d = np.where(far < 12000, d, np.inf)
                km += float(d.min()) / 1000 if np.isfinite(d.min()) else np.nan
    row["walk_end"] = r["minutes"] - (fix(hm(legs[-1]["alight"])) - dep)
    row["legs"] = " | ".join(txt)
    row["first_stop"], row["last_stop"], row["last_part"] = legs[0]["from"], legs[-1]["to"], leg_part(legs[-1])
    if bmin or blines:
        row["bus_min"], row["bus_km"], row["bus_wait"], row["bus_line"] = bmin, km, bwait, "+".join(blines)
        row["bus_kmh"] = km / max(bmin, 1.0) * 60
    return row


def cause(row, T: int) -> str:
    """The main cause a populated cell is beyond T, in this order (the first that applies):
    far_rail: the ride in metro, GPE, RER and trains alone is over T - 15 min (no local transit
        can bring it within T: 15 min is the least the two ends cost);
    bus_tram: the median journey rides a bus or a tram: local transit exists and is the best
        there is, but the whole is still over T (slow or infrequent: see bus_kmh, bus_wait);
    last_mile_walk: the journey ends at a rail stop followed by a walk of over 10 min: no bus
        beats walking from the station;
    transfers: three rides or more, all by rail;
    other: a rail journey with at most one transfer and a short walk at the end: time lost at
        the start and in the transfer."""
    if row["minutes"] is None or not np.isfinite(row["minutes"]):
        return "no_journey"
    if sum(row[k] for k in RAIL_PARTS) > T - RAIL_MARGIN:
        return "far_rail"
    if row["bus"] > 0 or row["tram"] > 0:
        return "bus_tram"
    if row["walk_end"] > EGRESS_LONG or row["walk_only"]:
        return "last_mile_walk"
    if row["rides"] >= 3:
        return "transfers"
    return "other"


def tally(mask: np.ndarray, pop: np.ndarray, jobs: np.ndarray) -> dict:
    return {"cells": int(mask.sum()), "km2": round(float(mask.sum()) * CELL_KM2, 2),
            "residents": round(float(pop[mask].sum())), "jobs": round(float(jobs[mask].sum()))}


_CACHE: Path | None = None  # --cache: a folder keeping the server's journeys between runs (one file per origin)


def routes_for(lat: float, lon: float, cells) -> list[dict]:
    """The median journeys to ``cells`` (/api/route, one call each, in turn)."""
    f = _CACHE / f"routes_{NET}_{lat:.6f}_{lon:.6f}.json" if _CACHE else None
    known = json.loads(f.read_text()) if f and f.exists() else {}
    new = False
    for c in cells:
        if str(int(c)) not in known:
            known[str(int(c))] = route(lat, lon, int(c), NET)
            new = True
    if f and new:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(known))
    return [known[str(int(c))] for c in cells]


def analyse(lat: float, lon: float, landuse: pd.DataFrame | None = None, routes: bool = True) -> dict:
    g = grid()
    pop, jobs = g["pop"].to_numpy(float), g["jobs"].to_numpy(float)
    cx, cy = g["cx"].to_numpy(), g["cy"].to_numpy()
    paris = g["departement"].to_numpy() == "75"
    m, mref, meta = tt(lat, lon, NET, REF)
    ox, oy = xy(lat, lon)
    d = np.hypot(cx - ox, cy - oy)
    res: dict = {"origin": {"lat": lat, "lon": lon}, "network": NET, "reference": REF,
                 "departure_window": "08:00-09:00, median", "T": {}}
    env: dict = {}
    for T in TS:
        ok = m <= T
        assert round(pop[ok].sum()) == meta["reach_pop"][T], (T, pop[ok].sum(), meta["reach_pop"][T])
        R = wquantile(d[ok], pop[ok], 0.9)
        disc = d <= R
        hull = shapely.convex_hull(shapely.multipoints(np.c_[cx[ok], cy[ok]]))
        near = d <= d[ok].max() + 1
        inh = np.zeros(len(g), bool)
        inh[near] = shapely.intersects_xy(hull, cx[near], cy[near])
        env[T] = {"disc": disc, "hull": inh, "local": disc & ~paris}
        out = {"reached": tally(ok, pop, jobs) | {"server_reach_pop": meta["reach_pop"][T],
                                                 "server_reach_jobs": meta["reach_jobs"][T]},
               "reached_current": tally(mref <= T, pop, jobs), "disc_radius_m": round(R),
               "max_distance_m": round(float(d[ok].max())), "envelopes": {}}
        for name, e in env[T].items():
            un = e & ~ok
            empty = un & (pop == 0) & (jobs == 0)
            nearm = un & (m <= T + NEAR)
            o = {"all": tally(e, pop, jobs), "reached": tally(e & ok, pop, jobs), "unreached": tally(un, pop, jobs),
                 "unreached_empty": tally(empty, pop, jobs),
                 "unreached_jobs_only": tally(un & (pop == 0) & (jobs > 0), pop, jobs),
                 "unreached_populated": tally(un & (pop > 0), pop, jobs),
                 "unreached_near_miss": tally(nearm, pop, jobs),
                 "unreached_near_miss_populated": tally(nearm & (pop > 0), pop, jobs),
                 "reached_only_with_gpe": tally(e & ok & ~(mref <= T), pop, jobs),
                 "share_area_reached": round(float((e & ok).sum() / e.sum()), 3),
                 "share_residents_reached": round(float(pop[e & ok].sum() / pop[e].sum()), 3),
                 "share_unreached_area_empty": round(float(empty.sum() / max(un.sum(), 1)), 3)}
            if landuse is not None:
                lu = landuse.reindex(np.flatnonzero(empty))
                o["unreached_empty_landuse_km2"] = (lu.landuse.fillna("outside the OSM window").value_counts() * CELL_KM2).round(2).to_dict()
                named = lu[lu.name.fillna("") != ""]
                top = (named.groupby(["name", "landuse"]).size() * CELL_KM2).round(2).sort_values(ascending=False).head(15)
                o["unreached_empty_largest_named_km2"] = {f"{n} ({k})": v for (n, k), v in top.items()}
            out["envelopes"][name] = o
        out["rings"] = [{"from_m": a, "to_m": b, "residents": round(float(pop[(d >= a) & (d < b)].sum())),
                         "share_residents_reached": round(float(pop[(d >= a) & (d < b) & ok].sum() / pop[(d >= a) & (d < b)].sum()), 3),
                         "share_residents_reached_current": round(float(pop[(d >= a) & (d < b) & (mref <= T)].sum()
                                                                        / pop[(d >= a) & (d < b)].sum()), 3)}
                        for a, b in ((0, 2000), (2000, 4000), (4000, 6000), (6000, 8000), (8000, 10000), (10000, 12000))]
        res["T"][T] = out
    res["origin"]["cell"] = int(d.argmin())
    res["origin"]["cell_minutes"] = float(m[d.argmin()])
    res["_arrays"] = {"m": m, "mref": mref, "d": d, "env": env}
    if not routes:
        return res

    # --- journeys: every cell with residents or jobs in the T = 40 disc or hull, up to 60 min
    stops = stop_coords()
    union = (env[40]["disc"] | env[40]["hull"]) & ((pop > 0) | (jobs > 0))
    cells = np.flatnonzero(union)
    rows = []
    for c, r in zip(cells, routes_for(lat, lon, cells)):
        row = take_apart(r, (cx[c], cy[c]), stops)
        row["cell"] = int(c)
        rows.append(row)
    j = pd.DataFrame(rows).set_index("cell")
    # the walk to each first stop: the least (board - departure) seen over all journeys boarding there
    acc = j[j.rides > 0].groupby("first_stop").walk_wait_first.min()
    j["walk_first"] = j.first_stop.map(acc).fillna(0.0)
    j["wait_first"] = j.walk_wait_first - j.walk_first
    j["rail_min"] = j[RAIL_PARTS].sum(axis=1)
    fs = j[j.rides > 0].groupby("first_stop").agg(cells=("rides", "size"), walk_min=("walk_first", "first"))
    res["first_stops"] = fs.sort_values("cells", ascending=False).head(6).reset_index().to_dict("records")
    j["tt"] = m[j.index]
    mism = int(((j.minutes.fillna(-1) != j.tt.fillna(-1))).sum())
    res["checks"] = {"route_minutes_differ_from_tt_cells": mism, "cells_routed": len(j)}
    for T in T_MAIN:
        j[f"cause{T}"] = [cause(r, T) if not (r["tt"] <= T) else "" for _, r in j.iterrows()]

    # --- reached rail stations: the time at the platform (the last alighting of the journey to the station's cell;
    # the cell's own time when that journey ends with a walk of over HUB_WALK min, from another station or the origin)
    st = rail_stations()
    sx, sy = xy(st.lat.to_numpy(), st.lon.to_numpy())
    st["x"], st["y"] = sx, sy
    at = cell_at(g)
    st["cell"] = [at.get((int(x) // 200, int(y) // 200), -1) for x, y in zip(sx, sy)]
    st = st[(st.cell >= 0) & (np.hypot(sx - ox, sy - oy) <= res["T"][45]["max_distance_m"] + 2000)].copy()
    st["cell_minutes"] = m[st.cell.to_numpy()]
    st = st[st.cell_minutes <= 50].copy()
    hub, hub_stop, hub_line = [], [], []
    for r in routes_for(lat, lon, st.cell.to_numpy()):
        legs = r.get("legs") or []
        if legs and r["minutes"] - (hm(legs[-1]["alight"]) - hm(r["departure"])) <= HUB_WALK:
            hub.append(hm(legs[-1]["alight"]) - hm(r["departure"]))
            hub_stop.append(legs[-1]["to"])
            hub_line.append(legs[-1]["line"])
        else:  # reached on foot, from the origin or from another station: the time at the station's cell
            hub.append(float(r["minutes"]))
            hub_stop.append("(walk)")
            hub_line.append("")
    st["hub_minutes"], st["hub_stop"], st["hub_line"] = hub, hub_stop, hub_line
    st = st.sort_values("hub_minutes").drop_duplicates(["name", "cell"]).reset_index(drop=True)
    res["stations"] = st

    # --- counterfactuals from the stations, for every routed cell
    dd = np.hypot(cx[j.index.to_numpy()][:, None] - st.x.to_numpy(), cy[j.index.to_numpy()][:, None] - st.y.to_numpy())
    h = st.hub_minutes.to_numpy()[None, :]
    street = DETOUR * dd
    t_feed = h + FEEDER_WAIT + street / (FEEDER_KMH / 3.6) / 60 + FEEDER_WALK
    t_bike = h + BIKE_PARK + street / (BIKE_KMH / 3.6) / 60
    t_walk = h + street / WALK_SPEED_M_S / 60
    for name, t in (("feeder", t_feed), ("bike", t_bike), ("walkcf", t_walk)):
        k = t.argmin(axis=1)
        j[name] = t.min(axis=1)
        j[name + "_station"] = st.name.to_numpy()[k]
    # the walking counterfactual against the model, on the cells reached by rail then a walk: model - counterfactual
    j["pop"] = pop[j.index.to_numpy()]
    rw = j[(j.rides > 0) & (j.bus == 0) & (j.tram == 0) & (j["pop"] > 0) & (j.tt <= 45)]
    resid = (rw.tt - rw.walkcf).to_numpy()
    res["walk_counterfactual_minus_model"] = {
        "cells": len(rw), **{f"p{int(q * 100)}": round(-wquantile(-resid, rw["pop"].to_numpy(), 1 - q), 1) for q in (.1, .25, .5, .75, .9)},
        "note": "model minutes minus (platform + 1.3 x crow-fly walk), residents-weighted, cells reached by rail then walk within 45 min"}
    margin = max(0.0, wquantile(resid, rw["pop"].to_numpy(), 0.75))
    res["counterfactual_margin_min"] = round(margin, 1)
    j["feeder_cautious"] = j.feeder + margin  # the same bias as the walk's upper quartile, added
    j["bike_cautious"] = j.bike + margin
    k = dd.argmin(axis=1)
    j["nearest_station"], j["nearest_station_m"] = st.name.to_numpy()[k], dd.min(axis=1).round()
    j["nearest_station_hub"] = st.hub_minutes.to_numpy()[k]
    j["feeder_nearest"] = (st.hub_minutes.to_numpy()[k] + FEEDER_WAIT + DETOUR * dd.min(axis=1) / (FEEDER_KMH / 3.6) / 60
                           + FEEDER_WALK)

    # --- cells' attributes
    gi = g.loc[j.index]
    for k in ("lat", "lon", "commune", "departement", "pop", "jobs"):
        j[k] = gi[k].to_numpy()
    j["minutes_current"] = mref[j.index]
    j["dist_m"] = d[j.index].round()
    names = pd.read_parquet(PROCESSED / "communes_idf.parquet", columns=["code", "nom"]).set_index("code").nom
    j["commune_name"] = j.commune.map(names)
    (la1, lo1), (la2, lo2) = RER_C
    east = j.lon > lo1 + (j.lat - la1) * (lo2 - lo1) / (la2 - la1)
    j["hole"] = ""
    for hname, (code, side) in HOLES.items():
        sel = (j.commune == code) & (True if side is None else east if side == "east" else ~east)
        j.loc[sel, "hole"] = hname
    for T in TS:
        for name in ("disc", "hull", "local"):
            j[f"in_{name}{T}"] = env[T][name][j.index]
    res["journeys"] = j

    # --- causes, counterfactuals and how reached cells are reached, per T and envelope
    for T in T_MAIN:
        for name in ("disc", "hull", "local"):
            e = j[j[f"in_{name}{T}"]]
            miss = e[~(e.tt <= T) & (e["pop"] > 0)]
            o = res["T"][T]["envelopes"][name]
            tot = miss["pop"].sum()
            by = miss.groupby(f"cause{T}")
            o["causes"] = {c: {"cells": int((miss[f"cause{T}"] == c).sum()),
                               "residents": round(float(miss.loc[miss[f"cause{T}"] == c, "pop"].sum())),
                               "jobs": round(float(miss.loc[miss[f"cause{T}"] == c, "jobs"].sum())),
                               "share_residents": round(float(miss.loc[miss[f"cause{T}"] == c, "pop"].sum() / tot), 3)}
                           for c in CAUSES}
            del by
            w = miss["pop"]
            o["missed_flags_share_residents"] = {  # not exclusive
                "rail_ride_over_T-15": round(float(w[miss.rail_min > T - RAIL_MARGIN].sum() / tot), 3),
                "rides_bus": round(float(w[miss.bus > 0].sum() / tot), 3),
                "rides_tram": round(float(w[miss.tram > 0].sum() / tot), 3),
                "rides_l15": round(float(w[miss.l15 > 0].sum() / tot), 3),
                "3_rides_or_more": round(float(w[miss.rides >= 3].sum() / tot), 3),
                "walk_end_over_10": round(float(w[miss.walk_end > EGRESS_LONG].sum() / tot), 3),
                "near_miss": round(float(w[miss.tt <= T + NEAR].sum() / tot), 3)}
            o["missed_mean_minutes_by_part"] = {c: {p: round(float(np.average(x[p], weights=x["pop"])), 1)
                                                    for p in ["tt", "walk_first", "wait_first", *PARTS[1:]]}
                                                for c, x in miss.groupby(f"cause{T}") if x["pop"].sum() > 0}
            bus = miss[(miss[f"cause{T}"] == "bus_tram") & (miss.bus > 0)]
            if len(bus):
                o["bus_of_missed"] = {
                    "residents": round(float(bus["pop"].sum())),
                    "ride_min_mean": round(float(np.average(bus.bus_min, weights=bus["pop"])), 1),
                    "ride_km_crowfly_mean": round(float(np.average(bus.bus_km.fillna(0), weights=bus["pop"])), 2),
                    "ride_kmh_crowfly_median": round(wquantile(bus.bus_kmh.fillna(0).to_numpy(), bus["pop"].to_numpy(), .5), 1),
                    "wait_before_bus_mean": round(float(np.average(bus.bus_wait, weights=bus["pop"])), 1),
                    "walk_end_mean": round(float(np.average(bus.walk_end, weights=bus["pop"])), 1),
                    "share_bus_is_last_leg": round(float(bus.loc[bus.last_part == "bus", "pop"].sum() / bus["pop"].sum()), 3),
                    "share_no_rail_at_all": round(float(bus.loc[bus.rail_min == 0, "pop"].sum() / bus["pop"].sum()), 3)}
            o["counterfactual"] = {
                k: {"missed_residents": round(float(tot)),
                    "within_T": round(float(w[miss[k] <= T].sum())),
                    "share": round(float(w[miss[k] <= T].sum() / tot), 3),
                    "within_T_by_cause": {c: round(float(w[(miss[k] <= T) & (miss[f"cause{T}"] == c)].sum())) for c in CAUSES}}
                for k in ("feeder", "feeder_cautious", "feeder_nearest", "bike", "bike_cautious", "walkcf")}
            got = e[(e.tt <= T) & (e["pop"] > 0)]
            kind = np.where(got.walk_only, "walk only", np.where((got.bus > 0) | (got.tram > 0), "with a bus or tram", "rail then walk"))
            o["reached_how_residents"] = {k: round(float(got.loc[kind == k, "pop"].sum())) for k in
                                          ("walk only", "rail then walk", "with a bus or tram")}
            new = got[~(got.minutes_current <= T)]
            kind = np.where((new.bus > 0) | (new.tram > 0), "with a bus or tram", "rail then walk")
            o["reached_only_with_gpe_how_residents"] = {k: round(float(new.loc[kind == k, "pop"].sum())) for k in
                                                        ("rail then walk", "with a bus or tram")}
            o["reached_only_with_gpe_rides_l15_residents"] = round(float(new.loc[new.l15 > 0, "pop"].sum()))
            o["reached_walkcf_within_T_share"] = round(float(got.loc[got.walkcf <= T, "pop"].sum() / got["pop"].sum()), 3)
            band = e[(e.tt > T) & (e.tt <= T + NEAR) & (e["pop"] > 0)]
            kind = np.where((band.bus > 0) | (band.tram > 0), "with a bus or tram", "rail then walk")
            o["near_miss_how_residents"] = {k: round(float(band.loc[kind == k, "pop"].sum())) for k in
                                            ("rail then walk", "with a bus or tram")}
    return res


def holes_table(j: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for hname in HOLES:
        h = j[(j.hole == hname) & (j["pop"] > 0)]
        if not len(h):
            continue
        row = {"hole": hname, "residents_in_routed_area": round(h["pop"].sum()), "cells": len(h)}
        for T in T_MAIN:
            miss = h[~(h.tt <= T)]
            row[f"missed{T}"] = round(miss["pop"].sum())
            row[f"missed{T}_share"] = round(miss["pop"].sum() / h["pop"].sum(), 3)
            row[f"missed{T}_current"] = round(h.loc[~(h.minutes_current <= T), "pop"].sum())
            row[f"missed{T}_near"] = round(miss.loc[miss.tt <= T + NEAR, "pop"].sum())
            for c in CAUSES:
                row[f"missed{T}_{c}"] = round(miss.loc[miss[f"cause{T}"] == c, "pop"].sum())
            for k in ("feeder", "feeder_cautious", "feeder_nearest", "bike"):
                row[f"missed{T}_{k}_within"] = round(miss.loc[miss[k] <= T, "pop"].sum())
            if len(miss):
                w = miss["pop"]
                for p in ["tt", "walk_first", "wait_first", *PARTS[1:], "rides"]:
                    row[f"missed{T}_mean_{p}"] = round(float(np.average(miss[p], weights=w)), 1)
        for T in (30, 35):  # the most populated missed cells, and their journeys
            miss = h[~(h.tt <= T)].sort_values("pop", ascending=False).head(5)
            for i, (c, r) in enumerate(miss.iterrows()):
                row[f"example{T}_{i + 1}"] = (
                    f"cell {c} ({r.lat:.4f}, {r.lon:.4f}), {r['pop']:.0f} residents, {r.tt:.0f} min (current "
                    f"{r.minutes_current:.0f}): {r.legs}; walk {r.walk_first:.0f} + wait {r.wait_first:.0f}, transfers "
                    f"{r.transfers:.0f}, walk at the end {r.walk_end:.0f}; cause {r[f'cause{T}']}; bus "
                    f"{r.bus_km:.1f} km in {r.bus_min:.0f} min; nearest station {r.nearest_station} at "
                    f"{r.nearest_station_m:.0f} m (platform {r.nearest_station_hub:.0f} min)")
        rows.append(row)
    return pd.DataFrame(rows)


def shifted_windows(lat: float, lon: float, cells: np.ndarray) -> np.ndarray:
    """The medians of the windows starting 07:30, 07:40 ... 08:30 (cells x 7)."""
    return np.c_[[tt(lat, lon, NET, dep=f"{h:02d}:{mi:02d}")[0][cells]
                  for h, mi in ((7, 30), (7, 40), (7, 50), (8, 0), (8, 10), (8, 20), (8, 30))]].T


def minute_percentiles(lat: float, lon: float) -> np.ndarray:
    """Each cell's minutes at the best minute, quartiles and the worst minute of 08:00-09:00
    (5 x cells, NaN = unreached), from the bundle's own search (CPU): loads the bundle."""
    import datetime as dt

    from idf_transit import bundle
    from idf_transit.config import UNREACHED

    b = bundle.Bundle(path_for(NET), prune=False)
    s = b.s
    dep = dt.datetime.fromisoformat(f"{s['day']}T08:00:00")
    stops, secs, direct = b._access(lat, lon)
    st = b.transit(dep.date()).route(stops, secs, **b._request(dep))
    n = s["window_min"]
    pct = [100 / n, 25.0, 50.0, 75.0, 100.0]
    out = b.grid.propagate(st, direct, speed_mm_per_s=b.walk_mm, egress_limit_s=s["max_walk_min"] * 60,
                           max_travel_time_s=s["max_trip_min"] * 60, percentiles=pct)
    return np.where(out >= UNREACHED, np.nan, out).astype(float)


def window_effect(res: dict, lat: float, lon: float, best: bool) -> dict:
    j = res["journeys"]
    cells = j.index.to_numpy()
    sw = shifted_windows(lat, lon, cells)
    j["min_shifted"] = np.nanmin(np.where(np.isnan(sw), 999, sw), axis=1)
    out: dict = {"shifted_windows": "medians of the 60-min windows starting 07:30 to 08:30 every 10 min"}
    if best:
        p = minute_percentiles(lat, lon)
        chk = p[2][cells]
        out["bundle_median_differs_from_server_cells"] = int((np.nan_to_num(chk, nan=-1) != np.nan_to_num(j.tt.to_numpy(), nan=-1)).sum())
        for k, name in enumerate(("best_minute", "q25", "q50", "q75", "worst_minute")):
            j[name] = p[k][cells]
    for T in T_MAIN:
        o = {}
        for name in ("disc", "local"):
            e = j[j[f"in_{name}{T}"] & (j["pop"] > 0)]
            miss = e[~(e.tt <= T)]
            w = miss["pop"]
            q = {"missed_residents": round(float(w.sum())),
                 "within_T_in_some_shifted_window": round(float(w[miss.min_shifted <= T].sum()))}
            if best:
                q["within_T_at_best_minute"] = round(float(w[miss.best_minute <= T].sum()))
                q["within_T_at_q25"] = round(float(w[miss.q25 <= T].sum()))
                q["within_T_at_best_minute_by_cause"] = {
                    c: round(float(w[(miss.best_minute <= T) & (miss[f"cause{T}"] == c)].sum())) for c in CAUSES}
                q["missed_mean_median_minus_best"] = round(float(np.average((miss.tt - miss.best_minute).fillna(0), weights=w)), 1)
                for c in ("bus_tram", "last_mile_walk", "far_rail"):
                    x = miss[miss[f"cause{T}"] == c]
                    if len(x):
                        q[f"mean_median_minus_best_{c}"] = round(float(np.average((x.tt - x.best_minute).fillna(0), weights=x["pop"])), 1)
                        q[f"mean_worst_minus_best_{c}"] = round(float(np.average((x.worst_minute - x.best_minute).fillna(0), weights=x["pop"])), 1)
                got = e[e.tt <= T]
                q["reached_residents_at_median"] = round(float(got["pop"].sum()))
                q["reached_at_median_but_not_at_worst_minute"] = round(float(got.loc[~(got.worst_minute <= T), "pop"].sum()))
                q["reached_at_median_but_not_at_q75"] = round(float(got.loc[~(got.q75 <= T), "pop"].sum()))
            o[name] = q
        out[T] = o
    return out


def draw(res: dict, folder: Path, T: int = 35) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    g = grid()
    a = res["_arrays"]
    j, st = res["journeys"], res["stations"]
    ox, oy = xy(res["origin"]["lat"], res["origin"]["lon"])
    R = res["T"][T]["disc_radius_m"]
    win = (np.abs(g.cx - ox) <= R + 1500) & (np.abs(g.cy - oy) <= R + 1500)
    pop, jobs = g["pop"].to_numpy(), g["jobs"].to_numpy()
    m = a["m"]
    fig, ax = plt.subplots(figsize=(13, 13))
    X, Y = (g.cx.to_numpy() - ox) / 1000, (g.cy.to_numpy() - oy) / 1000
    s = 9

    def sc(mask, colour, label):
        ax.scatter(X[mask & win], Y[mask & win], s=s, marker="s", c=colour, label=label, linewidths=0)

    sc((m <= T), "#2e7d32", f"reached within {T} min")
    sc(~(m <= T) & (pop == 0) & (jobs == 0), "#e6e6e6", "not reached, nobody there")
    sc(~(m <= T) & (pop == 0) & (jobs > 0), "#c9c2ae", "not reached, jobs only")
    colours = {"far_rail": "#5e35b1", "bus_tram": "#ef6c00", "last_mile_walk": "#c62828", "transfers": "#00838f",
               "other": "#6d4c41", "no_journey": "#000000"}
    labels = {"far_rail": "missed: rail ride alone over T - 15", "bus_tram": "missed: rides a bus or tram, still over T",
              "last_mile_walk": "missed: walk of over 10 min from a rail stop", "transfers": "missed: 3 rail rides or more",
              "other": "missed: other", "no_journey": "missed: no journey"}
    cz = np.full(len(g), "", dtype=object)
    cz[j.index.to_numpy()] = j[f"cause{T}"].to_numpy()
    for c, col in colours.items():
        sc((cz == c) & (pop > 0), col, labels[c])
    out_env = ~(m <= T) & (pop > 0) & (cz == "")
    sc(out_env, "#bdbdbd", "populated, beyond the routed area")
    ax.add_patch(plt.Circle((0, 0), R / 1000, fill=False, color="k", lw=1, ls="--"))
    stw = st[st.hub_minutes <= T]
    ax.scatter((stw.x - ox) / 1000, (stw.y - oy) / 1000, s=14, c="white", edgecolors="k", linewidths=0.7, zorder=5,
               label=f"rail station reached (platform within {T} min)")
    ax.scatter([0], [0], marker="*", s=120, c="yellow", edgecolors="k", zorder=6, label="origin")
    ax.set_aspect("equal")
    ax.set_xlim(-(R + 1500) / 1000, (R + 1500) / 1000)
    ax.set_ylim(-(R + 1500) / 1000, (R + 1500) / 1000)
    ax.set_xlabel("km east of the origin (EPSG:3035)")
    ax.set_ylabel("km north")
    ax.set_title(f"Créteil L'Échat, {NET}, {T} min (median 08:00-09:00): reached cells and the missed ones by cause; "
                 f"dashed: disc of radius {R / 1000:.1f} km (90% of reached residents)", fontsize=10)
    ax.legend(loc="upper left", fontsize=8, framealpha=0.9)
    fig.tight_layout()
    folder.mkdir(parents=True, exist_ok=True)
    fig.savefig(folder / f"gaps_{T}.png", dpi=110)
    plt.close(fig)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--lat", type=float, default=48.7965)
    ap.add_argument("--lon", type=float, default=2.4495)
    ap.add_argument("--best-minute", action="store_true", help="per-minute times from the bundle (loads it: ~1 GB)")
    ap.add_argument("--landuse", help="cells x landuse parquet (l15_south_gaps_landuse.py)")
    ap.add_argument("--map", help="folder for PNG maps")
    ap.add_argument("--no-write", action="store_true")
    ap.add_argument("--cache", help="folder keeping the server's journeys between runs")
    ap.add_argument("--others", default="48.795436,2.449883;48.7990,2.4530;48.7940,2.4455",
                    help="other origins for the robustness table: lat,lon;lat,lon (default: the L15 station's point, "
                         "and two points 350-400 m from the click)")
    a = ap.parse_args()
    global _CACHE
    _CACHE = Path(a.cache) if a.cache else None
    lu = pd.read_parquet(a.landuse).set_index("cell") if a.landuse else None
    res = analyse(a.lat, a.lon, lu)
    j, st = res["journeys"], res["stations"]
    res["window_effect"] = window_effect(res, a.lat, a.lon, a.best_minute)
    holes = holes_table(j)
    res["robustness"] = []
    for o in [x for x in a.others.split(";") if x]:
        la, lo = (float(v) for v in o.split(","))
        r2 = analyse(la, lo)
        row = {"lat": la, "lon": lo, "m_from_main": round(float(np.hypot(*(np.array(xy(la, lo)) - np.array(xy(a.lat, a.lon))))))}
        for T in T_MAIN:
            e = r2["T"][T]["envelopes"]
            row[T] = {"reached_residents": r2["T"][T]["reached"]["residents"], "disc_radius_m": r2["T"][T]["disc_radius_m"],
                      **{f"{n}_{k}": e[n][k] for n in ("disc", "local") for k in
                         ("share_area_reached", "share_residents_reached", "share_unreached_area_empty")},
                      **{f"{n}_causes_share": {c: v["share_residents"] for c, v in e[n]["causes"].items()} for n in ("disc", "local")},
                      **{f"{n}_feeder_share": e[n]["counterfactual"]["feeder"]["share"] for n in ("disc", "local")}}
        res["robustness"].append(row)
    if a.map:
        for T in T_MAIN:
            draw(res, Path(a.map), T)
    res["definitions"] = {
        "disc": "disc round the origin, radius = 90th percentile of crow-fly distance of residents reached within T",
        "hull": "convex hull of the centres of the cells reached within T",
        "local": "the disc without Paris (département 75)",
        "near_miss": f"unreached at T, reached within T + {NEAR}",
        "causes": cause.__doc__,
        "counterfactual": {"feeder": f"min over rail stations (heavy rail, GPE) of platform time + {FEEDER_WAIT} min wait + "
                                     f"{DETOUR} x crow-fly at {FEEDER_KMH:.0f} km/h + {FEEDER_WALK} min walk",
                           "feeder_nearest": "the same from the nearest station only",
                           "cautious": "feeder or bike plus counterfactual_margin_min (the upper quartile of model minus walk counterfactual)",
                           "bike": f"platform time + {BIKE_PARK} min + {DETOUR} x crow-fly at {BIKE_KMH:.0f} km/h",
                           "walkcf": f"platform time + {DETOUR} x crow-fly at {WALK_SPEED_M_S * 3.6:.1f} km/h (consistency check)"}}
    st_out = st[["name", "lines", "gpe", "lat", "lon", "cell", "cell_minutes", "hub_minutes", "hub_stop", "hub_line"]]
    res["stations_reached"] = {T: int((st.hub_minutes <= T).sum()) for T in TS}
    cols = ["lat", "lon", "commune", "commune_name", "hole", "pop", "jobs", "dist_m", "tt", "minutes_current", "cause30", "cause35", "cause40",
            "walk_first", "wait_first", *PARTS[1:], "rides", "legs", "bus_line", "bus_min", "bus_km", "bus_kmh", "bus_wait",
            "nearest_station", "nearest_station_m", "nearest_station_hub", "feeder", "feeder_station", "feeder_cautious", "feeder_nearest", "bike",
            "walkcf", "min_shifted", *(["best_minute", "q25", "q75", "worst_minute"] if a.best_minute else []),
            *[f"in_{n}{T}" for T in T_MAIN for n in ("disc", "hull", "local")]]
    missed = j[~(j.tt <= T_MAIN[0]) & (j["pop"] > 0)][cols].round(2)
    for k in ("_arrays", "journeys", "stations"):
        res.pop(k)
    print(json.dumps(res, indent=1, ensure_ascii=False, default=str))
    if not a.no_write:
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "gaps.json").write_text(json.dumps(res, indent=1, ensure_ascii=False, default=str) + "\n")
        missed.to_csv(OUT / "gaps_cells.csv")
        holes.to_csv(OUT / "gaps_holes.csv", index=False)
        st_out.round(5).to_csv(OUT / "gaps_stations.csv", index=False)
        print(f"wrote {OUT}/gaps.json, gaps_cells.csv ({len(missed)} cells), gaps_holes.csv, gaps_stations.csv", file=sys.stderr)


if __name__ == "__main__":
    main()
