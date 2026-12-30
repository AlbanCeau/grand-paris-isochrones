"""Straight-line speed to stations from their catchment (ticket #39): Line 15 South's, and a reference set
(metro 3 stations in Paris).

Origins: the centres of populated cells (>= --min-pop residents) on a 400 m lattice (every other cell each
way, Paris included), within the largest radius of any of the stations. Destinations: the stations' street
entrances, as points; a station is reached at the first of its entrances. Line 15 South: the model's one entrance
per GPE station, at its point (scenarios.platform). Metro 3: the station's entrances in IDFM's feed (stops of
location_type 2 under its parent station with a pathway to a line 3 platform). Per network (its bundle loaded
directly, no live server) the entrances get an egress table like a fine-map tile (fine.egress_table: stops' walks,
station exits), and each origin's exact search (Bundle.route_search, as the map's) is propagated to them
(fine.tile_minutes): median minutes over 08:00-09:00 departures, whether the trip ends on foot or by a train to
that station (then its exit to the street). The entrance-to-platform time is not in the minutes and is reported in
its own column (Line 15 South: scenarios.ACCESS_S; metro 3: the median over the station's entrances of the
quickest pathway to a line 3 platform).

Per station and radius R: speed = straight-line metres (origin cell centre -> station point) / minutes, as
km/h, averaged over the origins within R weighted by residents. Also the ratio form, sum(pop x distance) /
sum(pop x minutes), which gives slow far origins less weight. Origins within NEAR_M of the station are left out.

    uv run python scripts/l15_south_crowfly.py [--set l15s|l3] [--radius 3000 4000] [--min-pop 20]

Writes results/l15_south/crowfly_origins[_l3].csv (minutes from each origin to each station, per network),
results/l15_south/crowfly_stations[_l3].csv (per station and radius) and the headline (results.record).
"""

from __future__ import annotations

import argparse
import sys
import time
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

from idf_transit import bundle, fine, scenarios
from idf_transit.census import grid_index
from idf_transit.config import UNREACHED
from idf_transit.l15_south import grid, xy
from idf_transit.l15_south import stations as l15s_stations

OUT = Path(__file__).parent.parent / "results" / "l15_south"
NEAR_M = 150.0  # an origin this close to a station (its own cell) has no distance to speak of
L3_STATIONS = ["Péreire Levallois", "Opéra", "Arts et Métiers", "Parmentier", "Gambetta"]
SETS = {"l15s": ["current", "l15s"], "l3": ["current"]}


def l15s_targets() -> tuple[pd.DataFrame, list[pd.DataFrame]]:
    st = l15s_stations()[["name", "lat", "lon"]].copy()
    st["entrance_to_platform_min"] = scenarios.ACCESS_S / 60
    st["entrances"] = 1
    return st, [pd.DataFrame({"lat": [r.lat], "lon": [r.lon]}) for r in st.itertuples()]


def l3_targets(names: list[str]) -> tuple[pd.DataFrame, list[pd.DataFrame]]:
    """Metro 3 stations: the parent station's point, its entrances with a way in to a line 3 platform, and the
    median over them of the quickest such pathway (minutes)."""
    from idf_transit.network import gtfs_path, read_gtfs

    r = read_gtfs("routes.txt")
    rid = set(r[(r.route_short_name == "3") & (r.route_type == "1")].route_id)
    t = read_gtfs("trips.txt", usecols=["route_id", "trip_id"])
    tids = set(t[t.route_id.isin(rid)].trip_id)
    plats: set = set()
    with zipfile.ZipFile(gtfs_path()) as zf, zf.open("stop_times.txt") as f:
        for ch in pd.read_csv(f, dtype=str, usecols=["trip_id", "stop_id"], chunksize=2_000_000):
            plats |= set(ch[ch.trip_id.isin(tids)].stop_id)
    s = read_gtfs("stops.txt").set_index("stop_id")
    pw = read_gtfs("pathways.txt")
    parents = s.loc[sorted(plats)].parent_station
    rows, ents = [], []
    for name in names:
        parent = parents[s.loc[parents.to_numpy()].stop_name.to_numpy() == name].iloc[0]
        e = s[(s.parent_station == parent) & (s.location_type == "2")]
        mine = set(parents[parents == parent].index)
        inb = pd.concat([pw[pw.from_stop_id.isin(e.index) & pw.to_stop_id.isin(mine)],
                         pw[(pw.is_bidirectional == "1") & pw.to_stop_id.isin(e.index) & pw.from_stop_id.isin(mine)]
                         .rename(columns={"from_stop_id": "to_stop_id", "to_stop_id": "from_stop_id"})])
        e = e[e.index.isin(inb.from_stop_id)]
        if not len(e):
            raise ValueError(f"{name}: no entrance with a pathway to a line 3 platform")
        quickest = inb.assign(t=inb.traversal_time.astype(float)).groupby("from_stop_id").t.min()
        rows.append({"name": name, "lat": float(s.loc[parent].stop_lat), "lon": float(s.loc[parent].stop_lon),
                     "entrance_to_platform_min": float(quickest.median()) / 60, "entrances": len(e)})
        ents.append(pd.DataFrame({"lat": e.stop_lat.astype(float).to_numpy(), "lon": e.stop_lon.astype(float).to_numpy()}))
    return pd.DataFrame(rows), ents


def entrance_minutes(net: str, ents: list[pd.DataFrame], lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
    """Median minutes (NaN: unreached) from each origin to each station, at its first entrance, on network ``net``."""
    import idf_raptor

    b = bundle.load(net)
    pts = pd.concat(ents, ignore_index=True)
    owner = np.repeat(np.arange(len(ents)), [len(e) for e in ents])
    a = fine.egress_table(b, pts["lat"].to_numpy(), pts["lon"].to_numpy())
    eg = idf_raptor.Egress(*a["link"], a["offsets"], a["stops"], a["costs"])
    dep = bundle.departure(b.day, "08:00")
    out = np.full((len(lat), len(ents)), np.nan, np.float32)
    t0 = time.time()
    for k in range(len(lat)):
        m = fine.tile_minutes(b, [eg], float(lat[k]), float(lon[k]), dep, n=len(pts))[0][0].astype(float)
        m[m >= UNREACHED] = np.nan
        for j in range(len(ents)):
            v = m[owner == j]
            out[k, j] = np.nanmin(v) if np.isfinite(v).any() else np.nan
        if k % 200 == 0:
            print(net, k, f"{time.time() - t0:.0f} s", file=sys.stderr, flush=True)
    return out


def summarise(o: pd.DataFrame, st: pd.DataFrame, radii: list[float], networks: list[str]) -> pd.DataFrame:
    rows = []
    for k, name in enumerate(st["name"]):
        for R in radii:
            d = o[f"d{k}"].to_numpy()
            sel = (d <= R) & (d > NEAR_M)
            row = {"station": name, "radius_m": int(R)}
            for net in networks:
                m = o[f"min{k}_{net}"].to_numpy()
                ok = sel & np.isfinite(m) & (m > 0)
                w, dd, mm = o["pop"].to_numpy()[ok], d[ok], m[ok]
                row[f"unreached_{net}"] = int((sel & ~np.isfinite(m)).sum())
                if not w.sum():
                    row.update({f"kmh_{net}": np.nan, f"kmh_ratio_{net}": np.nan, f"min_{net}": np.nan})
                    continue
                v = dd / 1000 / (mm / 60)
                row[f"kmh_{net}"] = round(float(np.average(v, weights=w)), 2)
                row[f"kmh_ratio_{net}"] = round(float((w * dd).sum() / 1000 / ((w * mm).sum() / 60)), 2)
                row[f"min_{net}"] = round(float(np.average(mm, weights=w)), 1)
            row["entrance_to_platform_min"] = round(float(st["entrance_to_platform_min"].iloc[k]), 1)
            row["entrances"] = int(st["entrances"].iloc[k])
            row["origins"] = int(sel.sum())
            row["pop"] = round(float(o["pop"].to_numpy()[sel].sum()) * 4)  # the lattice holds one cell in four
            if len(networks) > 1:
                row["gain_kmh"] = round(row[f"kmh_{networks[1]}"] - row[f"kmh_{networks[0]}"], 2)
            rows.append(row)
    return pd.DataFrame(rows)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", choices=list(SETS), default="l15s")
    ap.add_argument("--radius", type=float, nargs="+", default=None, help="default: 3000 4000 (l15s), 3000 (l3)")
    ap.add_argument("--min-pop", type=float, default=20)
    ap.add_argument("--limit", type=int, default=0, help="first N origins only (a dry run)")
    a = ap.parse_args()
    radii = a.radius or ([3000, 4000] if a.set == "l15s" else [3000])
    networks = SETS[a.set]
    st, ents = l15s_targets() if a.set == "l15s" else l3_targets(L3_STATIONS)
    print(st.to_string(index=False), file=sys.stderr)
    g = grid()
    sx, sy = np.array([xy(la, lo) for la, lo in zip(st["lat"], st["lon"])]).T
    d = np.hypot(g["cx"].to_numpy()[:, None] - sx, g["cy"].to_numpy()[:, None] - sy)  # cells x stations
    gi = grid_index()
    keep = ((d.min(1) <= max(radii)) & (d.min(1) > NEAR_M) & (g["pop"].to_numpy() >= a.min_pop)
            & (gi.ix % 2 == 0) & (gi.iy % 2 == 0))
    cells = np.flatnonzero(keep)
    if a.limit:
        cells = cells[:a.limit]
    print(f"{len(st)} stations, {len(cells)} origins", file=sys.stderr)
    t0 = time.time()
    lat, lon = g["lat"].to_numpy()[cells], g["lon"].to_numpy()[cells]
    mins = np.stack([entrance_minutes(net, ents, lat, lon) for net in networks], axis=1)  # origin, network, station
    o = pd.DataFrame({"cell": cells, "lat": lat, "lon": lon,
                      "commune": g["commune"].to_numpy()[cells], "pop": g["pop"].to_numpy()[cells]})
    for k in range(len(st)):
        o[f"d{k}"] = d[cells, k].round()
        for n, net in enumerate(networks):
            o[f"min{k}_{net}"] = mins[:, n, k]
    s = summarise(o, st, radii, networks)
    suffix = "" if a.set == "l15s" else f"_{a.set}"
    OUT.mkdir(parents=True, exist_ok=True)
    o.to_csv(OUT / f"crowfly_origins{suffix}.csv", index=False)
    s.to_csv(OUT / f"crowfly_stations{suffix}.csv", index=False)
    print(s.to_string(index=False))
    if not a.limit:
        from idf_transit import results

        wide = s[s["radius_m"] == int(max(radii))]
        head = {f"kmh_{net}_median_station": float(wide[f"kmh_{net}"].median()) for net in networks}
        if "gain_kmh" in wide:
            head["largest_gain"] = wide.nlargest(1, "gain_kmh")[["station", "gain_kmh"]].to_dict(orient="records")[0]
        results.record(f"l15_south/crowfly{suffix}", head, tables={"stations": s}, radius_m=radii, min_pop=a.min_pop,
                       lattice_m=400, dep="08:00-09:00 median", to="the station's first street entrance",
                       stations=st["name"].tolist())
    print(f"{len(cells)} origins, {time.time() - t0:.0f} s", file=sys.stderr)


if __name__ == "__main__":
    main()
