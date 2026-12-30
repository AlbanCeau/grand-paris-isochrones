"""Does the Grand Paris Express go where people are, and how far are people from
rapid transit?

Walking time from every 200 m cell to the nearest station of a set: one walk
search from all the stations at once, on R5's street network (the query bundle:
idf_raptor.Snapper + WalkGraph, R5's walking speed; no JVM). Stations are
reached at their point (no entrance or platform time).

1. GPE catchment: residents and jobs within 20 min of a GPE station, and how many
   of them were not already within 20 min of a metro / RER / Transilien station
   ("new coverage"); per line and per station.
2. Access to rapid transit (metro, RER, Transilien; tram shown apart): residents'
   walking time to the nearest station, now and with the GPE, by area. Walking
   distance (time x 1.333 m/s) stands in for a bike ride (~15 km/h: 4 min per km).

    uv run python scripts/station_catchment.py [--minutes 20]

Writes outputs/gpe_catchment/ (summary.json, stations.csv).
"""

from __future__ import annotations

import argparse
import json
import sys

import numpy as np
import pandas as pd

from idf_transit import bundle, layers, scenarios
from idf_transit.census import load_grid
from idf_transit.config import OUTPUTS, UNREACHED, WALK_SPEED_M_S

LIMIT_S = 90 * 60  # walk searches stop at 90 min
AREAS = {"Paris (75)": ("75",), "Petite couronne (92, 93, 94)": ("92", "93", "94"),
         "Grande couronne": ("77", "78", "91", "95")}


def walk_to_nearest(b: bundle.Bundle, lats, lons) -> np.ndarray:
    """Seconds from each grid cell to the nearest of the points (walking), UNREACHED beyond LIMIT_S."""
    s = b.s
    speed = np.float32(s["walk_speed_mode"])
    seeds = {}
    for la, lo in zip(lats, lons):
        sp = b.split(la, lo)
        if sp is None:
            continue
        off = sp["distance_to_edge_mm"] // b.off_mm
        for v, d in ((sp["vertex0"], sp["distance0_mm"]), (sp["vertex1"], sp["distance1_mm"])):
            t = off + int(np.float32(d // 1000) / speed)
            seeds[v] = min(t, seeds.get(v, t))
    vt = b.walk.walk_times(list(seeds.items()), float(speed), LIMIT_S)
    return b.grid.direct_times(vt, on_street_mm_per_s=b.walk_mm, off_street_mm_per_s=b.off_mm)


def nearest_station(b: bundle.Bundle, lats, lons, limit_s: int) -> np.ndarray:
    """For each cell, the index of the nearest station (by walking) within limit_s, -1 if none:
    one search per station, keeping the best (fine for ~60 stations)."""
    best_t = np.full(b.s["n_points"], UNREACHED, np.int64)
    best = np.full(b.s["n_points"], -1, np.int64)
    for k, (la, lo) in enumerate(zip(lats, lons)):
        t = walk_to_nearest(b, [la], [lo]).astype(np.int64)
        better = (t < best_t) & (t < limit_s)
        best_t[better], best[better] = t[better], k
    return best


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=int, default=20, help="catchment: walking minutes to a station")
    a = ap.parse_args()
    lim = a.minutes * 60
    g = load_grid()
    pop, jobs = g["pop"].to_numpy(float), g["jobs"].to_numpy(float)
    dep = g["departement"].astype(str).to_numpy()
    b = bundle.load("current")  # streets are the same in every scenario

    st = layers.load_stations()
    lat_lon = lambda df: (df.geometry.y.to_numpy(), df.geometry.x.to_numpy())  # noqa: E731
    rapid = st[st["modes"].apply(lambda m: bool({"metro", "rer", "transilien"} & set(m)))]
    tram = st[st["modes"].apply(lambda m: "tram" in m)]
    gpe = [f for f in scenarios.lines_geojson("gpe2031")["features"] if f["properties"]["kind"] == "station"]
    g_lat = np.array([f["geometry"]["coordinates"][1] for f in gpe])
    g_lon = np.array([f["geometry"]["coordinates"][0] for f in gpe])
    g_name = [f["properties"]["name"] for f in gpe]
    g_lines = [f["properties"]["lines"] for f in gpe]
    print(f"{len(rapid)} metro/RER/Transilien stations, {len(tram)} tram stops, {len(gpe)} GPE stations")

    t_rapid = walk_to_nearest(b, *lat_lon(rapid))
    t_tram = walk_to_nearest(b, *lat_lon(tram))
    t_gpe = walk_to_nearest(b, g_lat, g_lon)
    t_with = np.minimum(t_rapid, t_gpe)

    # 1. GPE catchment
    in_gpe, in_rapid = t_gpe < lim, t_rapid < lim
    new = in_gpe & ~in_rapid
    new_any = in_gpe & ~in_rapid & ~(t_tram < lim)
    tot = lambda m: {"residents": round(float(pop[m].sum())), "jobs": round(float(jobs[m].sum()))}  # noqa: E731
    summary = {"minutes": a.minutes, "gpe_catchment": tot(in_gpe), "gpe_catchment_new_vs_rapid": tot(new),
               "gpe_catchment_new_vs_rapid_and_tram": tot(new_any), "rapid_catchment_now": tot(in_rapid),
               "rapid_catchment_with_gpe": tot(t_with < lim)}
    lines = {}
    for line in ("15", "16", "17", "18"):
        ks = [k for k, l in enumerate(g_lines) if line in l.split()]
        t_line = walk_to_nearest(b, g_lat[ks], g_lon[ks])
        m = t_line < lim
        lines[line] = {"stations": len(ks), **tot(m), "new_vs_rapid": tot(m & ~in_rapid)}
    summary["by_line"] = lines
    owner = nearest_station(b, g_lat, g_lon, lim)  # each cell counted once, at its nearest GPE station
    rows = []
    for k, name in enumerate(g_name):
        m = owner == k
        rows.append({"station": name, "lines": g_lines[k], "residents": round(pop[m].sum()), "jobs": round(jobs[m].sum()),
                     "residents_new": round(pop[m & ~in_rapid].sum()), "jobs_new": round(jobs[m & ~in_rapid].sum())})
    stations = pd.DataFrame(rows).sort_values("residents", ascending=False)

    # 2. access to rapid transit, residents by area
    access = {}
    for area, deps in AREAS.items():
        m = np.isin(dep, deps) & (pop > 0)
        w = pop[m]
        out = {"residents": round(w.sum())}
        for label, t in (("now", t_rapid), ("with_gpe", t_with), ("tram_now", t_tram)):
            tm = np.where(t[m] == UNREACHED, LIMIT_S, t[m]) / 60
            o = np.argsort(tm)
            cw = np.cumsum(w[o]) / w.sum()
            q = lambda p: round(float(tm[o][np.searchsorted(cw, p)]), 1)  # noqa: E731
            out[label] = {"median_min": q(0.5), "p75_min": q(0.75), "p90_min": q(0.9),
                          "median_km": round(q(0.5) * 60 * WALK_SPEED_M_S / 1000, 2),
                          **{f"share_within_{x}min": round(float(w[tm < x].sum() / w.sum()), 3) for x in (5, 10, 15, 20, 30)}}
        access[area] = out
    summary["access_to_rapid_transit"] = access

    d = OUTPUTS / "gpe_catchment"
    d.mkdir(parents=True, exist_ok=True)
    (d / "summary.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False))
    stations.to_csv(d / "stations.csv", index=False)
    print(json.dumps(summary, indent=1, ensure_ascii=False))
    print(stations.head(12).to_string(index=False))
    print("...")
    print(stations.tail(8).to_string(index=False))
    print(f"-> {d}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
