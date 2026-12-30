"""Check timed departures (Bundle.percentile, propagation.rs timed_pick) against IDFM's journey planner.

    uv run python scripts/validate_prim_timed.py [--pairs 60] [--per-pair 5] [--seed 11] [--date 2026-12-17] [--dry-run]

PRIM (Navitia) answers a request "leave at t" with the earliest arrival and shifts the journey's own
departure to the last moment that still catches it: per request it gives both
- the time when turning up at random at t: arrival - t (the model: its time at minute t), and
- the timed duration of the trip caught: arrival - the journey's departure (the model: the time at the
  latest minute that arrives at the same time, the trip's duration in timed_pick).
Pairs: origins drawn by residents, destinations by residents + jobs among cells the model reaches in
20-90 min (the live map's model, the current network); half of them where timing gains the model 5 min
or more (where it matters), half at random. Each pair is asked at --per-pair minutes spread over
08:00-09:00. Per pair, the hour's two figures from those requests: the median time turning up at random,
and the median over the distinct trips caught (never above the former), the same on both sides.
--date: the day on both sides (PRIM serves only current timetables: the bundle needs that day's
timetable, written as bundle.build writes the day after). At most --budget uncached PRIM requests (default 300). Pairs frozen in
outputs/validation/prim_timed_<date>_seed<s>_n<n>.pairs.csv, results in prim_timed_<date>.csv.
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys

import numpy as np
import pandas as pd

from idf_transit import bundle, prim
from idf_transit.compare_prim import HOUR, choose_pairs, per_minute, prim_times, trip_duration
from idf_transit.config import OUTPUTS, ROOT


def hour_figures(untimed: list[float], trips: list[tuple[float, float]]) -> tuple[float, float]:
    """From a pair's requests: the median time turning up at random, and the median over the distinct
    trips caught ((arrival, duration), deduplicated by arrival), never above the former."""
    u = np.nanmedian(untimed) if not np.all(np.isnan(untimed)) else np.nan
    d = {a: x for a, x in trips if not np.isnan(x)}
    if not d:
        return u, np.nan
    return u, min(u, float(np.median(list(d.values()))))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pairs", type=int, default=60)
    ap.add_argument("--per-pair", type=int, default=5)
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--budget", type=int, default=300, help="most uncached PRIM requests")
    ap.add_argument("--date", help="YYYY-MM-DD (default: the network's day)")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    b = bundle.load("current")
    day = dt.date.fromisoformat(a.date) if a.date else b.day
    frozen = OUTPUTS / "validation" / f"prim_timed_{day:%Y%m%d}_seed{a.seed}_n{a.pairs}.pairs.csv"
    rng = np.random.default_rng(a.seed)
    if frozen.exists():
        df = pd.read_csv(frozen)
    else:
        df = choose_pairs(b, a.pairs, rng, day, gain=True)
        step = 60 // a.per_pair
        df["offset"] = rng.integers(0, step, len(df))
        frozen.parent.mkdir(parents=True, exist_ok=True)
        df.to_csv(frozen, index=False)
    step = 60 // a.per_pair
    start = dt.datetime.combine(day, HOUR)
    reqs = [(i, start + dt.timedelta(minutes=int(r.offset) + step * k)) for i, r in df.iterrows() for k in range(a.per_pair)]
    todo = sum(not prim.is_cached((df.o_lat[i], df.o_lon[i]), (df.d_lat[i], df.d_lon[i]), t) for i, t in reqs)
    print(f"{len(df)} pairs on {day}, {len(reqs)} requests, {todo} not cached yet (budget {a.budget})")
    if a.dry_run:
        return
    if todo > a.budget:
        sys.exit("over the budget: fewer pairs or --per-pair")
    key = prim.api_key()
    if todo and not key:
        sys.exit("PRIM_API_KEY not set")

    rows = []
    for i, r in df.iterrows():
        tm = per_minute(b, r.o_lat, r.o_lon, start, 120)[:, int(r.d_cell)]  # 08:00-09:59: trips caught after 9:00 too
        for k in range(a.per_pair):
            m = int(r.offset) + step * k
            t = start + dt.timedelta(minutes=m)
            try:
                resp = prim.journeys(key, (r.o_lat, r.o_lon), (r.d_lat, r.d_lon), t)
            except Exception as e:  # noqa: BLE001 - one failed request must not lose the others
                print(f"pair {i}: PRIM error {type(e).__name__}: {str(e)[:160]}")
                if "429" in str(e):
                    sys.exit("rate limited: stopping; answers so far are cached")
                continue
            if i == 0 and k == 0 and resp.get("error"):
                print("first answer:", resp["error"])
            p_untimed, p_trip, arrival, route = prim_times(resp, t)
            rows.append({"pair": i, "kind": r.kind, "minute": m, "model_untimed": tm[m], "model_trip": trip_duration(tm, m),
                         "model_arrival": m + tm[m], "prim_untimed": p_untimed, "prim_trip": p_trip,
                         "prim_arrival": (arrival - start).total_seconds() / 60 if arrival else np.nan,
                         "prim_route": route})
        print(f"{i + 1}/{len(df)}", flush=True)
    q = pd.DataFrame(rows)
    out = OUTPUTS / "validation" / f"prim_timed_{day:%Y%m%d}.csv"
    q.to_csv(out, index=False)
    report(df, q)
    print(f"\n→ {out.relative_to(ROOT)}")


def report(df: pd.DataFrame, q: pd.DataFrame):
    pd.set_option("display.width", 200)
    ok = q.dropna(subset=["model_untimed", "prim_untimed", "model_trip", "prim_trip"])
    print(f"\n=== per request: {len(ok)} of {len(q)} with a time on both sides")
    for name, m, p in [("turning up at random", "model_untimed", "prim_untimed"), ("timed (trip caught)", "model_trip", "prim_trip"),
                       ("wait removed by timing", None, None)]:
        d = (ok.model_untimed - ok.model_trip) - (ok.prim_untimed - ok.prim_trip) if m is None else ok[m] - ok[p]
        print(f"{name:24s} model − PRIM: median {d.median():+.1f} min, mean {d.mean():+.1f}, mean |diff| {d.abs().mean():.1f}, "
              f"within ±3: {(d.abs() <= 3).mean():.0%}, ±5: {(d.abs() <= 5).mean():.0%}")
    w_m, w_p = ok.model_untimed - ok.model_trip, ok.prim_untimed - ok.prim_trip
    print(f"wait removed: model median {w_m.median():.1f} min (mean {w_m.mean():.1f}), PRIM median {w_p.median():.1f} "
          f"(mean {w_p.mean():.1f}); correlation {np.corrcoef(w_m, w_p)[0, 1]:.2f}")
    pairs = []
    for i, g in q.groupby("pair"):
        mu, mt = hour_figures(list(g.model_untimed), list(zip(g.model_arrival, g.model_trip)))
        pu, pt = hour_figures(list(g.prim_untimed), list(zip(g.prim_arrival, g.prim_trip)))
        pairs.append({"pair": i, "kind": g.kind.iloc[0], "model_untimed": mu, "model_timed": mt, "prim_untimed": pu,
                      "prim_timed": pt, "hour_untimed": df.model_hour_untimed[i], "hour_timed": df.model_hour_timed[i]})
    pr = pd.DataFrame(pairs).dropna()
    print(f"\n=== per pair (the {q.groupby('pair').size().max()} requests' figures): {len(pr)} pairs")
    for kind, g in [("all", pr), *pr.groupby("kind")]:
        du, dtm = g.model_untimed - g.prim_untimed, g.model_timed - g.prim_timed
        gm, gp = g.model_untimed - g.model_timed, g.prim_untimed - g.prim_timed
        print(f"{kind:8s} n={len(g):3d} | random: model − PRIM median {du.median():+.1f}, |diff| {du.abs().mean():.1f} | "
              f"timed: median {dtm.median():+.1f}, |diff| {dtm.abs().mean():.1f} | gain from timing: model {gm.median():.1f}, "
              f"PRIM {gp.median():.1f} (medians)")
    h = pr.hour_untimed - pr.hour_timed
    print(f"model over the full hour (60 departures): gain from timing median {h.median():.1f} min, "
          f"sampled requests {(pr.model_untimed - pr.model_timed).median():.1f}")
    cols = ["pair", "kind", "minute", "model_untimed", "prim_untimed", "model_trip", "prim_trip", "prim_route"]
    d = (ok.model_trip - ok.prim_trip).abs()
    print("largest timed gaps:\n" + ok.reindex(d.sort_values(ascending=False).index)[cols].head(10).round(1).to_string(index=False))


if __name__ == "__main__":
    main()
