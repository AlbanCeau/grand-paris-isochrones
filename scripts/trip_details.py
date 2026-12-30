"""Trip details, point to point: a sample of trips with each journey taken apart, leg by leg.

    uv run python scripts/trip_details.py [--scenario gpe2031] [--n 10000] [--seed 17] [--area petite_couronne]
                                          [--dep 08:00] [--name l15_trips]

Points: both ends drawn independently, cell by cell with probability proportional to residents + jobs (the cells
of --area: 92, 93, 94 by default, as scripts/isochrone_symmetry.py), then uniformly within the 200 m cell. A pair
whose ends share a cell, or whose end can't be linked to the streets, is drawn again.

Each trip: leaving at random over the departure window (--dep, 60 min), the median door-to-door time, as the map
gives it (Bundle.route_to). The journey shown is the departure minute whose time is that median, rebuilt from
the engine's path search (as idf_transit.journeys.anatomy), then split:

- access: street walk (origin to the station entrance, or to the stop), station access (entrance to platform,
  the pathway with its depth, scenarios.access_s), first wait;
- rides: line, mode (metro, rer, transilien, tram, bus; GPE lines as mode "gpe"), boarding and alighting stops,
  in-vehicle time;
- transfers: walk between the two stops (the network's transfer times: IDFM declared, else OSM walk + 1 min,
  NOTES.md), then wait;
- egress: station exit (platform to the exit, outbound pathway), street walk to the destination point. The exit
  is the one the destination's own walk reaches first (exit pathway + street walk from that exit: the walk is
  taken as the same both ways, as for the cells' tables).

The destination is a point, not a cell: its egress is a walk from the point itself (access stops and station
exits), not the cells' egress table. The cell-to-cell matrix time of the two cells is kept as a reference.

Writes results/trips/<name>/trips.parquet (one row per trip), legs.parquet (one row per leg, in order: any number
of rides and modes), and records the headline (results.record) as results/<name>.json.
"""

from __future__ import annotations

import argparse
import datetime as dt
import time
from pathlib import Path

import numpy as np
import pandas as pd

from idf_transit import allpairs, bundle, results
from idf_transit.census import load_grid
from idf_transit.config import UNREACHED

AREAS = {"all": None, "paris": ("75",), "petite_couronne": ("92", "93", "94"),
         "paris_petite_couronne": ("75", "92", "93", "94")}
GPE_LINES = {"15", "16", "17", "18"}
HEAVY = {"metro", "rer", "transilien", "gpe"}  # "stations" in the trip summary: rail (tram and bus stops are not)
OUT = Path("results/trips")
M_PER_DEG_LAT = 111_195.0


def crow_m(lat1, lon1, lat2, lon2):
    """Straight-line metres (equirectangular, under 1 m off over the region)."""
    k = np.cos(np.radians((np.asarray(lat1) + np.asarray(lat2)) / 2))
    return np.hypot((np.asarray(lat2) - lat1) * M_PER_DEG_LAT, (np.asarray(lon2) - lon1) * M_PER_DEG_LAT * k)


class Net:
    """The bundle's pieces the trips need: stop positions and names, modes, pathways both ways."""

    def __init__(self, b: bundle.Bundle):
        self.b = b
        n = b.s[f"n_stops_{b.day:%Y%m%d}"]
        fla, flo = (np.load(b.folder / "streets" / f"fixed_{k}.npy") for k in ("lats", "lons"))
        self.lat, self.lon = np.full(n, np.nan), np.full(n, np.nan)
        sv, sp = np.asarray(b.stop_vertex), np.asarray(b.stop)
        ok = (sv >= 0) & (sp < n)
        self.lat[sp[ok]], self.lon[sp[ok]] = fla[sv[ok]] / 1e7, flo[sv[ok]] / 1e7
        lines = b._lines()
        self.route_name, self.pattern_route, self.stop_name = lines["route_name"], lines["pattern_route"], lines["stop_name"]
        pm = b.pattern_modes()
        names = self.route_name[self.pattern_route]
        self.mode = np.where((pm == "metro") & np.isin(names, list(GPE_LINES)), "gpe", pm)
        ld = lambda k: np.load(b.folder / "pathways" / f"{k}.npy")  # noqa: E731
        self.in_ent, self.in_stop, self.in_mm = ld("entrance"), ld("stop"), ld("mm")
        self.out_ent, self.out_stop, self.out_mm = ld("out_entrance"), ld("out_stop"), ld("out_mm")
        self.station_stops = ld("station_stops")
        self.ent_lat, self.ent_lon = (np.load(b.folder / "entrances" / f"{k}.npy") for k in ("lat", "lon"))

    def walk(self, lat, lon):
        """From a point: (access stops, seconds incl. pathways, vertex seconds, split, seconds to each entrance)."""
        b = self.b
        acc = b._access(lat, lon, with_walk=True)
        if acc is None:
            return None
        stops, secs, _, vt, split = acc
        te = np.asarray(b.entrances.direct_times(vt, on_street_mm_per_s=b.walk_mm, off_street_mm_per_s=b.off_mm,
                                                 origin_split=split), np.int64)
        return stops, secs, vt, split, te

    def egress(self, w):
        """A destination's egress: the stops and seconds to the point (station stops through their exits), and per
        station stop the exit used (entrance, pathway seconds)."""
        b, limit = self.b, b_limit(self.b)
        stops, secs, _, _, te = w
        keep = ~np.isin(stops, self.station_stops)
        out = dict(zip(stops[keep].tolist(), secs[keep].tolist()))
        exit_of = {}
        pw_s = self.out_mm // b.off_mm
        cand = te[self.out_ent] + pw_s
        for i in np.flatnonzero((te[self.out_ent] < UNREACHED) & (cand < limit)):
            s, c = int(self.out_stop[i]), int(cand[i])
            if c < out.get(s, UNREACHED):
                out[s] = c
                exit_of[s] = (int(self.out_ent[i]), int(pw_s[i]))
        k = np.fromiter(out.keys(), np.int32, len(out))
        return k, np.fromiter(out.values(), np.int64, len(out)), exit_of

    def entrance_used(self, w, stop, secs):
        """The entrance and pathway seconds of the best way in to a station stop from an origin's walk."""
        te = w[4]
        i = np.flatnonzero(self.in_stop == stop)
        if not len(i):
            return None
        pw_s = self.in_mm[i] // self.b.off_mm
        c = te[self.in_ent[i]] + pw_s
        j = int(np.argmin(c))  # the entrance giving the access time (access_through's minimum)
        return int(self.in_ent[i[j]]), int(pw_s[j])


def b_limit(b) -> int:
    s = b.s
    return min(s["max_trip_min"], s["max_walk_min"]) * 60


def direct_s(b, vt, split: dict) -> int:
    """Walk all the way: the origin's vertex seconds evaluated at the destination's split (LinkedPointSet.eval)."""
    best = UNREACHED
    for v, d in ((split["vertex0"], split["distance0_mm"]), (split["vertex1"], split["distance1_mm"])):
        if vt[v] < UNREACHED:
            best = min(best, int(vt[v]) + int(d // b.walk_mm))
    return best + int(split["distance_to_edge_mm"] // b.off_mm) if best < UNREACHED else UNREACHED


def draw_points(n: int, rng, area, cells_w=None):
    g = load_grid()
    w = (g["pop"].to_numpy(float) + g["jobs"].to_numpy(float))
    if AREAS[area]:
        w[~np.isin(g["departement"].astype(str).to_numpy(), AREAS[area])] = 0
    c = rng.choice(len(g), n, p=w / w.sum())
    b = g.geometry.bounds.to_numpy()[c]
    x = b[:, 0] + rng.random(n) * (b[:, 2] - b[:, 0])
    y = b[:, 1] + rng.random(n) * (b[:, 3] - b[:, 1])
    import geopandas as gpd
    p = gpd.GeoSeries(gpd.points_from_xy(x, y), crs=g.crs).to_crs(4326)
    return c, p.y.to_numpy(), p.x.to_numpy()


def trip(net: Net, o, d, departure: dt.datetime, tid: int):
    """One trip: (summary row, leg rows), or None when it can't be routed."""
    b, s = net.b, net.b.s
    (olat, olon), (dlat, dlon) = o, d
    wo, wd = net.walk(olat, olon), net.walk(dlat, dlon)
    if wo is None or wd is None:
        return None
    a_stops, a_secs = wo[0], wo[1]
    dsplit = b.split(dlat, dlon)
    direct = direct_s(b, wo[2], dsplit)
    e_stops, e_secs, exit_of = net.egress(wd)
    trip_s = s["max_trip_min"] * 60
    st = b.route_search(olat, olon, departure, acc=wo[:3])
    cand = st[:, e_stops].astype(np.int64) + e_secs if len(e_stops) else np.full((len(st), 1), UNREACHED)
    if len(e_stops):
        cand = np.where((st[:, e_stops] < UNREACHED) & (cand < trip_s), cand, UNREACHED)
    pm = np.minimum(cand.min(axis=1, initial=UNREACHED), direct)
    pick = int(np.ceil(s["percentiles"][0] / 100 * len(pm))) - 1
    it = int(np.argsort(pm, kind="stable")[pick])
    t = int(pm[it])
    req = b._request(departure)
    dep_s = req["to_time"] - 60 * (it + 1)  # row 0: the latest minute
    row = {"trip": tid, "o_lat": olat, "o_lon": olon, "d_lat": dlat, "d_lon": dlon,
           "crow_m": float(crow_m(olat, olon, dlat, dlon)), "departure": f"{dep_s // 3600:02d}:{dep_s // 60 % 60:02d}",
           "minutes": None if t >= UNREACHED else t / 60, "walk_only": False, "rides": 0}
    legs = []

    def leg(kind, t0, t1, mode="walk", line="", frm=None, to=None, flat=None, flon=None, tlat=None, tlon=None, **kw):
        legs.append({"trip": tid, "seq": len(legs), "kind": kind, "mode": mode, "line": line,
                     "from": frm, "to": to, "start_s": t0, "end_s": t1, "minutes": (t1 - t0) / 60,
                     "from_lat": flat, "from_lon": flon, "to_lat": tlat, "to_lon": tlon,
                     "crow_m": float(crow_m(flat, flon, tlat, tlon)) if flat is not None and tlat is not None else np.nan, **kw})

    if t >= UNREACHED:
        return row, legs
    p = b.transit(departure.date()).route_paths(a_stops, a_secs, departure=dep_s, max_rides=s["max_rides"],
                                                max_trip_duration_minutes=s["max_trip_min"], walk_speed_mm_per_s=b.off_mm,
                                                max_walk_time_minutes=s["max_walk_min"])
    last = s["max_rides"]
    arr = p["nt_time"][last, e_stops].astype(np.int64) if len(e_stops) else np.array([UNREACHED])
    c2 = np.where((arr < UNREACHED) & (arr - dep_s + e_secs < trip_s), arr - dep_s + e_secs, UNREACHED) if len(e_stops) else arr
    k = int(np.argmin(c2))
    if c2[k] >= UNREACHED or direct <= c2[k]:
        row["walk_only"] = True
        row["minutes"] = direct / 60
        leg("walk", dep_s, dep_s + direct, flat=olat, flon=olon, tlat=dlat, tlon=dlon)
        return row, legs
    stop, r, rides = int(e_stops[k]), last, []
    while True:
        r = int(p["nt_round"][r, stop])
        pat, board = int(p["nt_pattern"][r, stop]), int(p["nt_board"][r, stop])
        rides.append([pat, board, stop, int(p["nt_board_time"][r, stop]), int(p["nt_time"][r, stop]), None])
        r -= 1
        frm = int(p["bt_from"][r, board])
        if frm == -2:
            break
        # reached the boarding stop by a transfer walk from frm (-1: the stop itself, no walk)
        walk_from = frm if frm >= 0 else board
        rides[-1][5] = (walk_from, int(p["nt_time"][r, walk_from]), int(p["bt_time"][r, board]))
        stop = walk_from
    rides = rides[::-1]
    S = lambda x: str(net.stop_name[x])  # noqa: E731
    # access: street walk, station access (pathway), first wait
    b0 = rides[0][1]
    acc_s = int(a_secs[np.searchsorted(a_stops, b0)]) if b0 in set(a_stops.tolist()) else 0
    ent = net.entrance_used(wo, b0, acc_s) if b0 in set(net.station_stops.tolist()) else None
    if ent:
        e, pw = ent
        leg("access_street", dep_s, dep_s + acc_s - pw, flat=olat, flon=olon, tlat=net.ent_lat[e], tlon=net.ent_lon[e], to=S(b0) + " (entrance)")
        leg("access_station", dep_s + acc_s - pw, dep_s + acc_s, frm=S(b0) + " (entrance)", to=S(b0),
            flat=net.ent_lat[e], flon=net.ent_lon[e], tlat=net.lat[b0], tlon=net.lon[b0])
    else:
        leg("access_street", dep_s, dep_s + acc_s, flat=olat, flon=olon, to=S(b0), tlat=net.lat[b0], tlon=net.lon[b0])
    leg("wait", dep_s + acc_s, rides[0][3], mode="wait", frm=S(b0), to=S(b0))
    for i, (pat, board, alight, tb, ta, xfer) in enumerate(rides):
        if i:
            frm_stop, t_from, t_at = xfer
            leg("transfer_walk", t_from, t_at, frm=S(frm_stop), to=S(board), flat=net.lat[frm_stop],
                flon=net.lon[frm_stop], tlat=net.lat[board], tlon=net.lon[board], same_stop=frm_stop == board)
            leg("transfer_wait", t_at, tb, mode="wait", frm=S(board), to=S(board))
        line = str(net.route_name[int(net.pattern_route[pat])])
        leg("ride", tb, ta, mode=str(net.mode[pat]), line=line, frm=S(board), to=S(alight),
            flat=net.lat[board], flon=net.lon[board], tlat=net.lat[alight], tlon=net.lon[alight])
    # egress: station exit, street walk
    sN, tN = rides[-1][2], rides[-1][4]
    eg = int(e_secs[k])
    if sN in exit_of:
        e, pw = exit_of[sN]
        leg("egress_station", tN, tN + pw, frm=S(sN), to=S(sN) + " (exit)", flat=net.lat[sN], flon=net.lon[sN],
            tlat=net.ent_lat[e], tlon=net.ent_lon[e])
        leg("egress_street", tN + pw, tN + eg, frm=S(sN) + " (exit)", flat=net.ent_lat[e], flon=net.ent_lon[e], tlat=dlat, tlon=dlon)
    else:
        leg("egress_street", tN, tN + eg, frm=S(sN), flat=net.lat[sN], flon=net.lon[sN], tlat=dlat, tlon=dlon)
    row["minutes"] = (tN + eg - dep_s) / 60  # this minute's journey (the median's, to the second)
    row["rides"] = len(rides)
    return row, legs


def summarise(trips: pd.DataFrame, legs: pd.DataFrame) -> pd.DataFrame:
    """Per trip: minutes by part and by mode, the chain of modes, and the first and last rail stations."""
    L = legs.copy()
    part = L.kind.where(L.kind != "ride", "ride_" + L["mode"])
    by = L.pivot_table(index="trip", columns=part, values="minutes", aggfunc="sum", fill_value=0.0)
    by.columns = [f"min_{c}" for c in by.columns]
    rides = L[L.kind == "ride"]
    chain = rides.groupby("trip").apply(lambda r: ">".join(np.where(r["mode"].isin(["bus", "tram"]), r["mode"],
                                                                     r["mode"] + ":" + r["line"])), include_groups=False)
    out = trips.set_index("trip").join(by).assign(chain=chain)
    out["uses_l15"] = rides.assign(l15=(rides["mode"] == "gpe") & (rides.line == "15")).groupby("trip").l15.any()
    out["uses_l15"] = out["uses_l15"].fillna(False).astype(bool)
    heavy = rides[rides["mode"].isin(HEAVY)]
    first, lastr = heavy.groupby("trip").head(1).set_index("trip"), heavy.groupby("trip").tail(1).set_index("trip")
    out["first_station"], out["last_station"] = first["from"], lastr["to"]
    out["origin_to_first_station_m"] = crow_m(out.o_lat, out.o_lon, first.from_lat.reindex(out.index), first.from_lon.reindex(out.index))
    out["last_station_to_dest_m"] = crow_m(lastr.to_lat.reindex(out.index), lastr.to_lon.reindex(out.index), out.d_lat, out.d_lon)
    t0 = L.groupby("trip").start_s.min()
    t1 = L.groupby("trip").end_s.max()
    out["min_to_first_station"] = (first.start_s - t0.reindex(first.index)) / 60  # departure to boarding (waits included)
    out["min_from_last_station"] = (t1.reindex(lastr.index) - lastr.end_s) / 60  # alighting to the door
    before = L.merge(first[["start_s"]].rename(columns={"start_s": "t_first"}), left_on="trip", right_index=True)
    after = L.merge(lastr[["end_s"]].rename(columns={"end_s": "t_last"}), left_on="trip", right_index=True)
    mode_set = lambda df: df.groupby("trip")["mode"].agg(lambda m: "+".join(dict.fromkeys(x for x in m if x != "wait")))  # noqa: E731
    out["modes_to_first_station"] = mode_set(before[before.end_s <= before.t_first])
    out["modes_from_last_station"] = mode_set(after[after.start_s >= after.t_last])
    return out.reset_index()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", default="gpe2031")
    ap.add_argument("--n", type=int, default=10_000)
    ap.add_argument("--seed", type=int, default=17)
    ap.add_argument("--area", choices=list(AREAS), default="petite_couronne")
    ap.add_argument("--dep", default="08:00")
    ap.add_argument("--name", default=None)
    a = ap.parse_args()
    name = a.name or f"trips_{a.scenario}_{a.area}"
    b = bundle.load(a.scenario)
    net = Net(b)
    h, m = map(int, a.dep.split(":"))
    departure = dt.datetime.combine(b.day, dt.time(h, m))
    rng = np.random.default_rng(a.seed)
    try:
        mx, mcells = allpairs.Matrix.open(a.scenario), allpairs.cells()
    except FileNotFoundError as e:  # only the reference column needs it
        print(f"matrix_minutes left empty: {e}")
        mx, mcells = None, []
    mpos = {int(c): i for i, c in enumerate(mcells)}
    rows, legs, t0, drawn = [], [], time.perf_counter(), 0
    while len(rows) < a.n:
        k = 2 * (a.n - len(rows))
        oc, olat, olon = draw_points(k, rng, a.area)
        dc, dlat, dlon = draw_points(k, rng, a.area)
        for i in range(k):
            if len(rows) >= a.n:
                break
            drawn += 1
            if oc[i] == dc[i]:
                continue
            r = trip(net, (olat[i], olon[i]), (dlat[i], dlon[i]), departure, len(rows))
            if r is None:
                continue
            row, lg = r
            row |= {"o_cell": int(oc[i]), "d_cell": int(dc[i])}
            mo, md = mpos.get(int(oc[i])), mpos.get(int(dc[i]))
            row["matrix_minutes"] = (float(np.asarray(mx.m[mo:mo + 1])[0, md]) if mo is not None and md is not None
                                     else np.nan)
            rows.append(row)
            legs += lg
            if len(rows) % 500 == 0:
                print(f"{len(rows)} trips, {time.perf_counter() - t0:.0f} s", flush=True)
    trips, legs = pd.DataFrame(rows), pd.DataFrame(legs)
    trips.loc[trips.matrix_minutes >= 255, "matrix_minutes"] = np.nan
    out = summarise(trips, legs)
    d = OUT / name
    d.mkdir(parents=True, exist_ok=True)
    out.to_parquet(d / "trips.parquet", index=False)
    legs.to_parquet(d / "legs.parquet", index=False)
    l15 = out[out.uses_l15]
    headline = {"trips": len(out), "drawn": drawn, "reached": int(out.minutes.notna().sum()),
                "walk_only": int(out.walk_only.sum()), "uses_l15": int(out.uses_l15.sum()),
                "share_l15": float(out.uses_l15.mean()),
                "median_minutes": float(out.minutes.median()), "median_minutes_l15": float(l15.minutes.median()),
                "median_abs_vs_matrix": float((out.minutes - out.matrix_minutes).abs().median())}
    results.record(name, headline, scenario=a.scenario, area=a.area, n=a.n, seed=a.seed, dep=a.dep,
                   weights="residents + jobs, both ends", points="uniform within the cell")
    print(headline)


if __name__ == "__main__":
    main()
