"""Check the isochrones against IDFM's journey planner on random cell pairs.

    uv run python scripts/validate_prim_pairs.py [--pairs 200] [--seed 7] [--dry-run]

Each pair is one PRIM query, compared like for like with the local model:
- origin: a 200 m cell drawn by residents; destination: a cell drawn by
  residents + jobs, both at the cell centroids the isochrones use;
- pairs are stratified by the local median travel time (07:30-08:30), with
  most of them near 60 min, where the one-hour-city decision is made;
- departure: a random minute in 07:30-08:30. The local time is computed for
  that exact minute (1-minute window, initial wait included), and PRIM's is
  earliest arrival - requested departure. Walk-only PRIM answers count up to
  the local direct-walk limit (30 min);
- the local time is computed with three station models (MODELS): R5's own
  ("r5"), IDFM's declared transfer times ("idfm"), and those plus station
  entrances from pathways.txt ("idfm_pw"). Pairs are always chosen with R5's
  model, so they, and the cached PRIM answers, stay the same whatever the default.
PRIM responses are cached (data/cache/prim/), so reruns cost no quota;
--dry-run prints how many queries are not cached yet and stops. The pairs are
drawn once and frozen in outputs/validation/prim_pairs_<date>_seed<s>_n<n>.pairs.csv.
Writes outputs/validation/prim_pairs_<date>.csv.
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys

import numpy as np
import pandas as pd

from idf_transit import prim
from idf_transit.census import load_grid
from idf_transit.config import OUTPUTS
from idf_transit.isochrones import MAX_WALK, grid_destinations, travel_time_matrix
from idf_transit.network import representative_weekday

# (low, high) local median minutes -> number of pairs, out of 200
BANDS = {(0, 30): 15, (30, 45): 25, (45, 55): 35, (55, 65): 50, (65, 75): 35, (75, 90): 25, (90, 120): 15}
MAX = dt.timedelta(minutes=120)
# station models compared: name -> (transfers, pathways)
MODELS = {"r5": ("r5", False), "idfm": ("idfm", False), "idfm_pw": ("idfm", True)}


def choose_pairs(n: int, start: dt.datetime, rng: np.random.Generator) -> pd.DataFrame:
    grid = load_grid()
    pts = grid_destinations()
    lat, lon = pts.geometry.y.to_numpy(), pts.geometry.x.to_numpy()
    pop, w_dest = grid["pop"].to_numpy(float), (grid["pop"] + grid["jobs"]).to_numpy(float)
    targets = [b for b, k in BANDS.items() for _ in range(round(k * n / 200))][:n]
    rng.shuffle(targets)
    origins = rng.choice(len(grid), len(targets), replace=False, p=pop / pop.sum())
    rows = []
    for c in range(0, len(origins), 64):
        chunk = origins[c:c + 64]
        tt = travel_time_matrix([(lat[i], lon[i]) for i in chunk], start, max_time=MAX, transfers="r5",
                                pathways=False)
        for k, o in enumerate(chunk):
            lo, hi = targets[c + k]
            ok = (tt[k] >= lo) & (tt[k] < hi) & (w_dest > 0)
            if not ok.any():
                continue
            p = np.where(ok, w_dest, 0)
            d = rng.choice(len(grid), p=p / p.sum())
            rows.append({"band": f"{lo}-{hi}", "o_cell": int(o), "d_cell": int(d),
                         "o_lat": round(lat[o], 6), "o_lon": round(lon[o], 6),
                         "d_lat": round(lat[d], 6), "d_lon": round(lon[d], 6),
                         "local_p50_window": tt[k, d]})
    df = pd.DataFrame(rows)
    df["departure"] = [start + dt.timedelta(minutes=int(m)) for m in rng.integers(0, 60, len(df))]
    df["crow_km"] = [_km(r.o_lat, r.o_lon, r.d_lat, r.d_lon) for r in df.itertuples()]
    return df


def _km(lat1, lon1, lat2, lon2) -> float:
    x = np.radians(lon2 - lon1) * np.cos(np.radians((lat1 + lat2) / 2))
    return float(6371 * np.hypot(x, np.radians(lat2 - lat1)))


def local_exact(df: pd.DataFrame, transfers: str, pathways: bool) -> list[float]:
    """Local travel time for each pair's exact departure minute (cells in grid order)."""
    out = []
    for r in df.itertuples():
        tt = travel_time_matrix([(r.o_lat, r.o_lon)], r.departure, transfers=transfers, pathways=pathways,
                                departure_time_window=dt.timedelta(minutes=1), max_time=dt.timedelta(minutes=180))
        out.append(tt[0, r.d_cell])
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pairs", type=int, default=200)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--date", help="YYYY-MM-DD (default: representative Tuesday)")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    day = dt.date.fromisoformat(a.date) if a.date else representative_weekday()
    start = dt.datetime.combine(day, dt.time(7, 30))
    # The pairs are drawn once and frozen in a file, so later model changes
    # (which move the local times used to stratify) never cost new PRIM queries.
    frozen = OUTPUTS / "validation" / f"prim_pairs_{day:%Y%m%d}_seed{a.seed}_n{a.pairs}.pairs.csv"
    if frozen.exists():
        df = pd.read_csv(frozen, parse_dates=["departure"])
        df["departure"] = df.departure.dt.to_pydatetime()
    else:
        df = choose_pairs(a.pairs, start, np.random.default_rng(a.seed))
        frozen.parent.mkdir(parents=True, exist_ok=True)
        df.to_csv(frozen, index=False)
    todo = sum(not prim.is_cached((r.o_lat, r.o_lon), (r.d_lat, r.d_lon), r.departure) for r in df.itertuples())
    print(f"{len(df)} pairs on {day}, {todo} PRIM queries not cached yet")
    if a.dry_run:
        print(df.band.value_counts().sort_index().to_string())
        return
    key = prim.api_key()
    if todo and not key:
        sys.exit("PRIM_API_KEY not set")

    for t in MODELS:
        df[f"local_{t}"] = local_exact(df, *MODELS[t])
    best = []
    for n, r in enumerate(df.itertuples(), 1):
        try:
            resp = prim.journeys(key, (r.o_lat, r.o_lon), (r.d_lat, r.d_lon), r.departure)
        except Exception as e:  # noqa: BLE001 - one failed query must not lose the others
            print(f"pair {n}: PRIM error {type(e).__name__}: {str(e)[:120]}")
            if "429" in str(e):
                print("rate limited: stopping; rerun later, answers so far are cached")
                break
            best.append(None)
            continue
        best.append(prim.best_journey(resp, r.departure, max_walk_only_min=MAX_WALK.total_seconds() / 60)
                    or {"minutes": np.nan, "route": resp.get("error", {}).get("id", "no journey")})
        if n % 25 == 0:
            print(f"{n}/{len(df)}", flush=True)
    df = df.iloc[:len(best)].copy()
    prim_cols = pd.DataFrame([b or {"minutes": np.nan, "route": "error"} for b in best], index=df.index)
    df = df.join(prim_cols.add_prefix("prim_"))
    for t in MODELS:
        df[f"diff_{t}"] = df[f"local_{t}"] - df["prim_minutes"]  # local minus PRIM

    out = OUTPUTS / "validation" / f"prim_pairs_{day:%Y%m%d}.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out, index=False)
    for t in MODELS:
        report(df, t)
    print(f"\n→ {out}")


def report(df: pd.DataFrame, model: str):
    pd.set_option("display.width", 220)
    local, diff = f"local_{model}", f"diff_{model}"
    ok = df.dropna(subset=[local, "prim_minutes"])
    d = ok[diff]
    print(f"\n=== {model} (transfers, pathways = {MODELS[model]}): {len(ok)} pairs compared ({len(df) - len(ok)} without a time on one side)")
    print(f"local − PRIM: mean {d.mean():+.1f} min, median {d.median():+.1f}, mean |diff| {d.abs().mean():.1f}, "
          f"p90 |diff| {d.abs().quantile(.9):.0f}, max |diff| {d.abs().max():.0f}; "
          f"mean |diff| {(d.abs() / ok.prim_minutes).mean():.0%}")
    print(f"within ±3 min: {(d.abs() <= 3).mean():.0%}, ±5: {(d.abs() <= 5).mean():.0%}, ±10: {(d.abs() <= 10).mean():.0%}")
    by = ok.groupby("band", sort=False)[diff].agg(n="size", mean="mean", mae=lambda x: x.abs().mean(),
                                                   p90=lambda x: x.abs().quantile(.9))
    print("by local median band (R5 transfers):\n" + by.loc[[f"{lo}-{hi}" for lo, hi in BANDS if f"{lo}-{hi}" in by.index]]
          .round(1).to_string())
    tr = ok.groupby("prim_transfers")[diff].agg(n="size", mean="mean", mae=lambda x: x.abs().mean())
    print("by PRIM transfers:\n" + tr.round(1).to_string())
    near = ok[(ok.prim_minutes >= 45) & (ok.prim_minutes < 75)]
    under, over = (near[local] < 60) & (near.prim_minutes >= 60), (near[local] >= 60) & (near.prim_minutes < 60)
    print(f"same side of 60 min (pairs PRIM puts at 45-75 min): {1 - (under | over).mean():.0%} of {len(near)} "
          f"(local under / PRIM over: {under.sum()}, local over / PRIM under: {over.sum()})")
    cols = ["band", "o_lat", "o_lon", "d_lat", "d_lon", "departure", "crow_km", local, "prim_minutes",
            diff, "prim_route", "prim_walk_min", "prim_wait_min"]
    print("largest gaps:\n" + ok.reindex(d.abs().sort_values(ascending=False).index)[cols].head(8)
          .round(1).to_string(index=False))


if __name__ == "__main__":
    main()
