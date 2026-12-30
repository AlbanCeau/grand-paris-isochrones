"""How much does a platform's depth matter to what one reaches from the station? (the user, 2026-12-21)

    uv run python scripts/depth_sensitivity.py

For a few stations (deep, about 20 m, shallow metro, Transilien), from each entrance with an access time: the
model's walk to every stop (the current network, show up and go, 08:00, the median over the hour), then the same with
the station's platform depths scaled by 0.5, 0.75, 1.25 and 1.5. A depth enters the access as 4 s per metre
(depth.vertical_s), so the scaled depth changes the time to that station's platforms by vertical_s(d x f) -
vertical_s(d) and nothing else. Measured: the area and the residents reached within 30, 45 and 60 min. Not in it:
changes made at that station (the transfer rule's height difference) and trips that end there. Depths and stops from
the page data of the network in use (corrected feed v8).
Writes results/depth_sensitivity/stations.json.
"""

from __future__ import annotations

import datetime as dt
import json
import sys

import numpy as np
import pandas as pd

from idf_transit import bundle, results
from idf_transit.census import load_grid
from idf_transit.config import PROCESSED
from idf_transit.depth import vertical_s
from idf_transit.network import stop_index

STATIONS = {
    "deep": ["Montreuil - Hôpital", "Pelleport", "Mairie de Saint-Ouen", "Maison Blanche", "Châtelet - Les Halles"],
    "shallow": ["Alésia", "Bourse", "Brochant", "Boucicaut"],
    "transilien": ["Argenteuil", "Bécon les Bruyères", "Bois-le-Roi", "Bessancourt"],
}
FACTORS = [0.5, 0.75, 1.0, 1.25, 1.5]
LIMITS = [30, 45, 60]
CELL_KM2 = 0.04  # the 200 m grid


def main(data_path: str | None = None):
    d = json.load(open(data_path or PROCESSED / "station_access.json"))
    by_name = {s["name"]: s for s in d["stations"]}
    b = bundle.load("current")
    if not b._use_gpu():
        sys.exit("the batch search here uses the GPU path (bundle.travel_times' own), not available")
    import idf_raptor

    ids = stop_index()
    pop = load_grid()["pop"].to_numpy(float)
    dep = dt.datetime.combine(b.day, dt.time(8, 0))
    transit = b.transit(b.day)
    s = b.s
    prop = dict(speed_mm_per_s=b.walk_mm, egress_limit_s=s["max_walk_min"] * 60,
                max_travel_time_s=s["max_trip_min"] * 60, percentiles=s["percentiles"])
    rows = []
    for kind, names in STATIONS.items():
        for name in names:
            st = by_name[name]
            plats = [(ids[p["id"]], p["depth"]) for p in st["platforms"] if p["depth"] is not None and p["id"] in ids]
            for e in st["entrances"]:
                if not any(v.get("in") is not None for v in e["to"].values()):
                    continue
                acc = b._access(e["lat"], e["lon"])
                if acc is None:
                    continue
                stops, secs, direct = (np.asarray(x) for x in acc)
                base = None
                for f in FACTORS:
                    sec = secs.astype(np.int64).copy()
                    for i, depth in plats:
                        sec[stops == i] += vertical_s(depth * f) - vertical_s(depth)
                    sec = np.maximum(sec, 0).astype(secs.dtype)
                    m = idf_raptor.gpu_travel_times(transit, b.grid, [(stops, sec)], direct[None], **b._request(dep),
                                                    **prop)[0, 0]
                    transit.release_gpu()
                    b.grid.release_gpu()
                    t = np.where(m >= bundle.UNREACHED, np.nan, m).astype(float)
                    if f == 1.0:
                        base = t
                    row = dict(kind=kind, station=name, entrance=e["id"], label=f'{e.get("code") or ""} {e["name"]}', factor=f,
                               depth=float(np.mean([x for _, x in plats])),
                               delta_s=float(np.mean([vertical_s(x * f) - vertical_s(x) for _, x in plats])))
                    for k in LIMITS:
                        row[f"km2_{k}"] = float((t <= k).sum() * CELL_KM2)
                        row[f"res_{k}"] = float(pop[t <= k].sum())
                    rows.append((row, t))
                for row, t in rows[-len(FACTORS):]:
                    both = ~np.isnan(t) & ~np.isnan(base)
                    row["median_cell_change_min"] = float(np.median(t[both] - base[both])) if both.any() else np.nan
    r = pd.DataFrame([x for x, _ in rows])
    for k in LIMITS:
        for c in (f"km2_{k}", f"res_{k}"):
            ref = r[c].where(r.factor == 1.0).groupby([r.station, r.entrance]).transform("max")
            r[c + "_pct"] = 100 * (r[c] / ref - 1)
    out = r.groupby(["kind", "factor"])[[f"res_{k}_pct" for k in LIMITS] + [f"km2_{k}_pct" for k in LIMITS]
                                       + ["delta_s", "median_cell_change_min"]].median().round(2)
    pd.set_option("display.width", 220)
    print(out.to_string())
    per = r[r.factor.isin([0.5, 1.5])].groupby(["kind", "station", "factor"])[
        ["depth", "delta_s", "res_45_pct", "res_60_pct", "km2_45_pct"]].median().round(2)
    print(per.to_string())
    results.record("depth_sensitivity/stations", {
        f"{kind}_{f}_res45_pct_median": float(g.res_45_pct.median())
        for (kind, f), g in r.groupby(["kind", "factor"])}, {"rows": r.round(3), "summary": out.reset_index()},
        stations=STATIONS, factors=FACTORS)


if __name__ == "__main__":
    main(*sys.argv[1:])
