"""Compare local R5 travel times with IDFM's journey planner (PRIM / Navitia).

    uv run python scripts/validate_prim.py   (key from $PRIM_API_KEY or .env) [--date 2026-12-08]

For each destination, both sides measure door-to-door time *including the
initial wait*, sampled over the same departure window:
- R5: per-minute searches over the window → p10 / p50 / p90.
- PRIM: one query every --step minutes; time = earliest arrival − requested
  departure; median over the samples.
PRIM responses are cached in data/cache/prim/ so reruns cost no quota.
"""

from __future__ import annotations

import argparse
import datetime as dt
import statistics
import sys

import geopandas as gpd
import pandas as pd
from shapely.geometry import Point

from idf_transit import prim
from idf_transit.config import OUTPUTS, WALK_SPEED_KMH, import_r5py
from idf_transit.isochrones import MAX_WALK
from idf_transit.network import load_network, representative_weekday

ORIGIN = ("Châtelet – Les Halles", 48.862041, 2.346202)
DESTINATIONS = [
    # name, lat, lon, expected main service
    ("Montreuil – Mairie", 48.8622, 2.4419, "M9"),
    ("Créteil – Préfecture", 48.7797, 2.4592, "M8"),
    ("Saint-Denis – Basilique", 48.9362, 2.3590, "M13"),
    ("La Défense – Grande Arche", 48.8925, 2.2380, "RER A / M1"),
    ("Vitry-sur-Seine – centre", 48.7875, 2.3928, "bus only"),
    ("Versailles – Château RG", 48.8009, 2.1294, "RER C"),
    ("Orly airport T1-2-3", 48.7289, 2.3611, "M14"),
    ("Évry-Courcouronnes", 48.6243, 2.4290, "RER D"),
    ("Cergy – Préfecture", 49.0365, 2.0773, "RER A"),
    ("CDG airport T2", 49.0040, 2.5711, "RER B"),
    ("Marne-la-Vallée – Chessy", 48.8700, 2.7828, "RER A"),
    ("Fontainebleau – Avon", 48.4166, 2.7262, "Transilien R"),
]



def r5_times(departure: dt.datetime, window_min: int) -> pd.DataFrame:
    r5py = import_r5py()
    origins = gpd.GeoDataFrame({"id": ["origin"]}, geometry=[Point(ORIGIN[2], ORIGIN[1])], crs=4326)
    dests = gpd.GeoDataFrame(
        {"id": [f"d{i}" for i in range(len(DESTINATIONS))]}, geometry=[Point(d[2], d[1]) for d in DESTINATIONS], crs=4326
    )
    from idf_transit.network import ensure_distance_tables

    net = load_network()
    ensure_distance_tables()  # R5 computes itself: its walking tables (not stored in the network file)
    ttm = r5py.TravelTimeMatrix(
        net,
        origins=origins,
        destinations=dests,
        departure=departure,
        departure_time_window=dt.timedelta(minutes=window_min),
        percentiles=[10, 50, 90],
        transport_modes=[r5py.TransportMode.TRANSIT, r5py.TransportMode.WALK],
        speed_walking=WALK_SPEED_KMH,
        max_time=dt.timedelta(minutes=180),
        max_time_walking=MAX_WALK,  # same default as the isochrones
    )
    ttm.index = ttm["to_id"].str[1:].astype(int)
    return ttm[["travel_time_p10", "travel_time_p50", "travel_time_p90"]].rename(
        columns=lambda c: "r5_" + c.split("_")[-1]
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help="YYYY-MM-DD (default: representative Tuesday)")
    ap.add_argument("--time", default="08:00")
    ap.add_argument("--window", type=int, default=60)
    ap.add_argument("--step", type=int, default=10, help="PRIM sampling step in minutes")
    a = ap.parse_args()

    day = dt.date.fromisoformat(a.date) if a.date else representative_weekday()
    dep = dt.datetime.combine(day, dt.time.fromisoformat(a.time))
    df = pd.DataFrame(DESTINATIONS, columns=["destination", "lat", "lon", "service"])
    df = df.join(r5_times(dep, a.window))

    key = prim.api_key()
    if key:
        samples = [dep + dt.timedelta(minutes=m) for m in range(0, a.window, a.step)]
        med, lo, hi, routes = [], [], [], []
        for d in DESTINATIONS:
            vals, legs = [], []
            for when in samples:
                best = prim.best_journey(prim.journeys(key, ORIGIN[1:], d[1:3], when), when)
                if best is not None:
                    vals.append(best["minutes"])
                    legs.append(best["route"])
            med.append(statistics.median(vals) if vals else None)
            lo.append(min(vals) if vals else None)
            hi.append(max(vals) if vals else None)
            routes.append(max(set(legs), key=legs.count) if legs else "")
        df["prim_med"], df["prim_min"], df["prim_max"], df["prim_route"] = med, lo, hi, routes
        df["diff_min"] = df["r5_p50"] - df["prim_med"]
        df["diff_pct"] = 100 * df["diff_min"] / df["prim_med"]
    else:
        print("PRIM_API_KEY not set: showing R5 results only.\n", file=sys.stderr)

    out = OUTPUTS / "validation" / f"prim_vs_r5_{dep:%Y%m%d_%H%M}.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out, index=False)
    pd.set_option("display.width", 200)
    print(df.drop(columns=["lat", "lon"]).round(1).to_string(index=False))
    if "diff_min" in df:
        d = df["diff_min"].dropna()
        print(
            f"\nR5 p50 − PRIM median: mean {d.mean():+.1f} min, mean |diff| {d.abs().mean():.1f} min, "
            f"max |diff| {d.abs().max():.0f} min; mean |diff| {df['diff_pct'].abs().mean():.0f}%"
        )
    print(f"\n→ {out}")


if __name__ == "__main__":
    main()
