"""Compare our travel times with vanilla R5 (r5py out of the box) on random
pairs of populated cells.

    uv run python scripts/compare_vanilla_r5.py vanilla   # r5py on the raw OSM extract
    uv run python scripts/compare_vanilla_r5.py ours      # our default model
    uv run python scripts/compare_vanilla_r5.py report

Vanilla: r5py.TransportNetwork on the raw OSM extract and the GTFS feed, and
r5py.TravelTimeMatrix. Ours: the fixed OSM extract, the Rust engine, IDFM
transfer times and station entrances. Both use the same request: 08:00 on the
representative Tuesday, median over a 60-min window, 30-min walking limit,
4.8 km/h. Each part runs in its own process (two 2 GB networks).
Each origin is routed to all 1000 destinations, so the comparison covers the
1000 drawn pairs and the full 1000 x 1000 matrix.
"""

from __future__ import annotations

import sys
import time

import numpy as np
import pandas as pd

from idf_transit.census import load_grid
from idf_transit.config import OUTPUTS
from idf_transit.isochrones import (
    MAX_WALK, WALK_SPEED_KMH, _departure, grid_destinations, travel_time_matrix,
)

N, SEED = 1000, 11
OUT = OUTPUTS / "validation"
PAIRS = OUT / f"vanilla_pairs_seed{SEED}_n{N}.csv"
RAW_OSM = "data/raw/osm/ile-de-france-latest.osm.pbf"


def pairs() -> pd.DataFrame:
    if PAIRS.exists():
        return pd.read_csv(PAIRS)
    grid, pts = load_grid(), grid_destinations()
    rng = np.random.default_rng(SEED)
    populated = np.flatnonzero(grid["pop"].to_numpy() > 0)
    o, d = rng.choice(populated, N, replace=False), rng.choice(populated, N, replace=False)
    df = pd.DataFrame({"o": o, "d": d,
                       "o_lat": pts.geometry.y.to_numpy()[o], "o_lon": pts.geometry.x.to_numpy()[o],
                       "d_lat": pts.geometry.y.to_numpy()[d], "d_lon": pts.geometry.x.to_numpy()[d]})
    OUT.mkdir(parents=True, exist_ok=True)
    df.to_csv(PAIRS, index=False)
    return df


def vanilla(p: pd.DataFrame) -> np.ndarray:
    import geopandas as gpd
    import r5py

    from idf_transit.network import gtfs_path

    t = time.perf_counter()
    net = r5py.TransportNetwork(RAW_OSM, [str(gtfs_path())])
    print(f"vanilla network ready in {time.perf_counter() - t:.0f} s")
    # distinct ids: r5py sets the time to 0 when an origin and a destination share an id
    pt = lambda lat, lon, first: gpd.GeoDataFrame({"id": range(first, first + N)},  # noqa: E731
                                                  geometry=gpd.points_from_xy(lon, lat), crs=4326)
    t = time.perf_counter()
    ttm = r5py.TravelTimeMatrix(
        net, origins=pt(p.o_lat, p.o_lon, 0), destinations=pt(p.d_lat, p.d_lon, N),
        departure=_departure(None), departure_time_window=pd.Timedelta(minutes=60), percentiles=[50],
        transport_modes=[r5py.TransportMode.TRANSIT, r5py.TransportMode.WALK],
        max_time=pd.Timedelta(minutes=120), max_time_walking=MAX_WALK, speed_walking=WALK_SPEED_KMH,
        max_public_transport_rides=8,
    )
    print(f"vanilla matrix in {time.perf_counter() - t:.0f} s")
    m = np.full((N, N), np.nan)
    m[ttm.from_id.to_numpy(), ttm.to_id.to_numpy() - N] = ttm.travel_time.to_numpy(float)
    return m


def ours(p: pd.DataFrame) -> np.ndarray:
    t = time.perf_counter()
    m = np.vstack([travel_time_matrix(list(zip(p.o_lat[s:s + 200], p.o_lon[s:s + 200])))[:, p.d.to_numpy()]
                   for s in range(0, N, 200)])
    print(f"our matrix in {time.perf_counter() - t:.0f} s")
    return m


def report(p: pd.DataFrame) -> None:
    v, o = np.load(OUT / "vanilla_matrix.npy"), np.load(OUT / "ours_matrix.npy")
    for name, (a, b) in {"1000 pairs": (np.diag(v), np.diag(o)), "1000 x 1000": (v.ravel(), o.ravel())}.items():
        both = ~np.isnan(a) & ~np.isnan(b)
        d = b[both] - a[both]
        print(f"\n=== {name}: {both.sum()} reached by both, {(np.isnan(a) & ~np.isnan(b)).sum()} only by ours, "
              f"{(~np.isnan(a) & np.isnan(b)).sum()} only by vanilla, {(np.isnan(a) & np.isnan(b)).sum()} by neither")
        print(f"ours - vanilla (min): mean {d.mean():+.2f}, median {np.median(d):+.0f}, MAE {np.abs(d).mean():.2f}, "
              f"p5 {np.percentile(d, 5):+.0f}, p95 {np.percentile(d, 95):+.0f}, min {d.min():+.0f}, max {d.max():+.0f}")
        print(f"identical {np.mean(d == 0):.1%}, within 2 min {np.mean(np.abs(d) <= 2):.1%}, "
              f"within 5 min {np.mean(np.abs(d) <= 5):.1%}; same side of 60 min "
              f"{np.mean((a[both] < 60) == (b[both] < 60)):.1%}")
    a, b = np.diag(v), np.diag(o)
    df = p.assign(vanilla=a, ours=b, diff=b - a)
    df.to_csv(OUT / "vanilla_pairs_result.csv", index=False)
    big = df.reindex(df["diff"].abs().sort_values(ascending=False).index).head(12)
    print("\nlargest differences (pairs):")
    print(big[["o_lat", "o_lon", "d_lat", "d_lon", "vanilla", "ours", "diff"]].round(5).to_string(index=False))


def main():
    part = sys.argv[1] if len(sys.argv) > 1 else "report"
    p = pairs()
    if part in ("vanilla", "ours"):
        m = vanilla(p) if part == "vanilla" else ours(p)
        np.save(OUT / f"{part}_matrix.npy", m)
    else:
        report(p)


if __name__ == "__main__":
    main()
