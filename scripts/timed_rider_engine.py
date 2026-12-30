"""The engine's timed rider (ticket #60) against PRIM's timed trips and the prototype (scripts/timed_rider_prim.py).

    uv run python scripts/timed_rider_engine.py [--date 2027-01-05] [--seed 21] [--pairs 60] [--per-pair 5]

A check, not a preregistered test. The pairs and PRIM's answers of scripts/validate_prim_timed.py, cached (no
request: ``prim.journeys(None, ...)`` reads the cache only). Per request (a pair, a departure minute m after 08:00):
- PRIM's timed trip: its best journey's arrival less its own departure (as validate_prim_timed and the prototype);
- the engine's timed rider: its plan from the origin at minute m (the planner's best to the destination cell), ridden;
  the trip it rides takes the time at the latest minute riding to the same arrival, plus that plan's early margin
  (rider.rs: the trips the timed map's median is over);
- the prototype's rider on PRIM's own plan (outputs/validation/timed_rider_<date>.csv), where it rode.
Per pair as the prototype: the median of the gaps over the distinct trips PRIM caught (by PRIM's arrival).
Writes results/timed_prim/timed_rider_engine_<date>.json and outputs/validation/timed_rider_engine_<date>.csv.
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys

import numpy as np
import pandas as pd

from idf_transit import bundle, prim, results
from idf_transit.config import OUTPUTS, ROOT, UNREACHED

HOUR = dt.time(8, 0)
WINDOW_MIN = 120  # 08:00-09:59: trips caught after 09:00 too (validate_prim_timed)
MAX_WALK_MIN = 30  # as validate_prim_timed and the prototype: a walk-only answer longer than this is not PRIM's best


def _t(s: str) -> dt.datetime:
    return dt.datetime.strptime(s, "%Y%m%dT%H%M%S")


def best(resp: dict) -> dict | None:
    """PRIM's best journey, as validate_prim_timed and the prototype choose it (earliest arrival, long walks only
    left out)."""
    out = None
    for j in resp.get("journeys", []):
        pt = any(s.get("type") == "public_transport" for s in j.get("sections", []))
        if not pt and j["duration"] / 60 > MAX_WALK_MIN:
            continue
        if out is None or _t(j["arrival_date_time"]) < _t(out["arrival_date_time"]):
            out = j
    return out


def rider_trips(secs: np.ndarray, walk: np.ndarray, early: np.ndarray, early_s: int) -> np.ndarray:
    """Per departure minute (earliest first), the trip the rider rides from it: the time at the latest minute riding to
    the same arrival, plus that minute's early margin; the walk all the way as it is. NaN where not reached."""
    n = len(secs)
    out = np.full(n, np.nan)
    for m in range(n):
        if secs[m] >= UNREACHED:
            continue
        if walk[m]:
            out[m] = secs[m]
            continue
        arr, j = m * 60 + secs[m], m
        while j + 1 < n and secs[j + 1] < UNREACHED and not walk[j + 1] and (j + 1) * 60 + secs[j + 1] == arr:
            j += 1
        out[m] = secs[j] + (early_s if early[j] else 0)
    return out / 60


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="2027-01-05")
    ap.add_argument("--seed", type=int, default=21)
    ap.add_argument("--pairs", type=int, default=60)
    ap.add_argument("--per-pair", type=int, default=5)
    a = ap.parse_args()
    day = dt.date.fromisoformat(a.date)
    pairs = pd.read_csv(OUTPUTS / "validation" / f"prim_timed_{day:%Y%m%d}_seed{a.seed}_n{a.pairs}.pairs.csv")
    proto = pd.read_csv(OUTPUTS / "validation" / f"timed_rider_{day:%Y%m%d}.csv")
    step = 60 // a.per_pair
    start = dt.datetime.combine(day, HOUR)
    b = bundle.load("current")
    if b.day != day:
        sys.exit(f"the bundle's day is {b.day}, the PRIM answers' {day}")
    transit = b.transit(day)
    planner = b.planner()
    early_s = planner.rules[2]
    lines = b.lines()
    rows = []
    for i, r in pairs.iterrows():
        rd = b.query.rider(transit, planner, float(r.o_lat), float(r.o_lon), from_time=8 * 3600, window_min=WINDOW_MIN)
        if rd is None:
            continue
        secs, walk, early = b.query.rider_point(transit, rd, int(r.d_cell))
        secs, walk, early = secs[::-1], walk[::-1], early[::-1]  # earliest first
        trips = rider_trips(secs, walk, early, early_s)
        for k in range(a.per_pair):
            m = int(r.offset) + step * k
            j = best(prim.journeys(None, (r.o_lat, r.o_lon), (r.d_lat, r.d_lon), start + dt.timedelta(minutes=m)))
            pt = any(s.get("type") == "public_transport" for s in j.get("sections", [])) if j else False
            arr = dt.datetime.strptime(j["arrival_date_time"], "%Y%m%dT%H%M%S") if j else None
            dep = dt.datetime.strptime(j["departure_date_time"], "%Y%m%dT%H%M%S") if j else None
            # the engine's plan at that minute, its lines (a one-minute window: the rider's journey of minute m)
            one = b.query.rider(transit, planner, float(r.o_lat), float(r.o_lon), from_time=8 * 3600 + 60 * m,
                                window_min=1)
            legs = b.query.rider_route(transit, planner, one, int(r.d_cell))[4] if one is not None else []
            route = " > ".join(lines.leg(tuple(int(x) for x in leg))["line"] for leg in legs) or "walk"
            rows.append({"pair": i, "kind": r.kind, "minute": m, "prim_route": prim._route(j) if j else None,
                         "engine_route": route,
                         "prim_transit": pt, "prim_trip": (arr - dep).total_seconds() / 60 if j else np.nan,
                         "prim_arr": (arr - start).total_seconds() / 60 if j else np.nan,
                         "engine_trip": trips[m], "engine_untimed": secs[m] / 60 if secs[m] < UNREACHED else np.nan,
                         "engine_walk": bool(walk[m]), "engine_early": bool(early[m])})
        del rd
    q = pd.DataFrame(rows)
    q = q.merge(proto[["pair", "minute", "status", "rider_trip"]].rename(columns={"rider_trip": "proto_trip",
                                                                                   "status": "proto_status"}),
                on=["pair", "minute"], how="left")
    out = OUTPUTS / "validation" / f"timed_rider_engine_{day:%Y%m%d}.csv"
    q.to_csv(out, index=False)
    report(q, day, a)
    print(f"→ {out.relative_to(ROOT)}")


def per_pair(t: pd.DataFrame, col: str) -> pd.Series:
    """The prototype's pair figure: the median gap over the distinct trips PRIM caught (by its arrival)."""
    return t.drop_duplicates(["pair", "prim_arr"]).groupby("pair")[col].median()


def report(q: pd.DataFrame, day: dt.date, a) -> None:
    t = q[q.prim_transit & q.prim_trip.notna() & q.engine_trip.notna()].copy()
    t["gap"] = t.engine_trip - t.prim_trip
    pr = per_pair(t, "gap")
    print(f"{len(q)} requests, {len(t)} with transit in PRIM's answer and a time from the engine's rider")
    print(f"engine rider - PRIM, per request: median {t.gap.median():+.2f} min, median |gap| {t.gap.abs().median():.2f}, "
          f"faster in {(t.gap < 0).mean():.0%}, within 2 min {(t.gap.abs() <= 2).mean():.0%}")
    print(f"engine rider - PRIM, per pair ({len(pr)}): median {pr.median():+.2f}, median |gap| {pr.abs().median():.2f}")
    both = t[t.proto_status.eq("ok") & t.proto_trip.notna()].copy()
    both["proto_gap"] = both.proto_trip - both.prim_trip
    both["vs_proto"] = both.engine_trip - both.proto_trip
    pp = per_pair(both, "proto_gap")
    pe = per_pair(both, "gap")
    print(f"where the prototype rode ({len(both)} requests, {len(pp)} pairs): prototype - PRIM per request median "
          f"{both.proto_gap.median():+.2f} (|gap| {both.proto_gap.abs().median():.2f}), per pair {pp.median():+.2f} "
          f"(|gap| {pp.abs().median():.2f}); engine on the same requests: per request {both.gap.median():+.2f} "
          f"(|gap| {both.gap.abs().median():.2f}), per pair {pe.median():+.2f} (|gap| {pe.abs().median():.2f})")
    print(f"engine - prototype, per request: median {both.vs_proto.median():+.2f}, median |diff| "
          f"{both.vs_proto.abs().median():.2f}, equal within 0.5 min {(both.vs_proto.abs() < 0.5).mean():.0%}, "
          f"within 2 min {(both.vs_proto.abs() <= 2).mean():.0%}")
    print(f"the engine's plans: walk all the way {t.engine_walk.mean():.0%}, early margin {t.engine_early.mean():.0%}")
    same = both[both.engine_route == both.prim_route]
    print(f"the engine planned PRIM's lines in {len(same)} of {len(both)} requests: engine - prototype there, median "
          f"{same.vs_proto.median():+.2f}, median |diff| {same.vs_proto.abs().median():.2f}, equal within 0.5 min "
          f"{(same.vs_proto.abs() < 0.5).mean():.0%}; engine - PRIM median {same.gap.median():+.2f} "
          f"(|gap| {same.gap.abs().median():.2f})")
    head = {"requests": len(q), "compared": len(t), "request_median_gap_min": float(t.gap.median()),
            "request_median_abs_gap_min": float(t.gap.abs().median()), "request_faster_share": float((t.gap < 0).mean()),
            "pairs": len(pr), "pair_median_gap_min": float(pr.median()), "pair_median_abs_gap_min": float(pr.abs().median()),
            "with_prototype": len(both), "prototype_request_median_gap_min": float(both.proto_gap.median()),
            "prototype_request_median_abs_gap_min": float(both.proto_gap.abs().median()),
            "prototype_pair_median_gap_min": float(pp.median()), "prototype_pair_median_abs_gap_min": float(pp.abs().median()),
            "engine_same_requests_median_gap_min": float(both.gap.median()),
            "engine_same_requests_median_abs_gap_min": float(both.gap.abs().median()),
            "engine_minus_prototype_median_min": float(both.vs_proto.median()),
            "engine_minus_prototype_median_abs_min": float(both.vs_proto.abs().median()),
            "engine_equals_prototype_share": float((both.vs_proto.abs() < 0.5).mean()),
            "same_lines_as_prim": len(same), "same_lines_engine_minus_prototype_median_abs_min":
                float(same.vs_proto.abs().median()), "same_lines_engine_equals_prototype_share":
                float((same.vs_proto.abs() < 0.5).mean()), "same_lines_engine_median_abs_gap_min":
                float(same.gap.abs().median())}
    cols = ["pair", "minute", "prim_route", "engine_route", "prim_trip", "engine_trip", "proto_trip"]
    pd.set_option("display.width", 200)
    print("largest engine - PRIM gaps:\n" + t.reindex(t.gap.abs().sort_values(ascending=False).index)[cols]
          .head(10).round(1).to_string(index=False))
    table = pd.DataFrame({"engine_gap": pr, "prototype_gap": pp}).reset_index().round(2)
    results.record(f"timed_prim/timed_rider_engine_{day:%Y%m%d}", head, {"pairs": table}, date=str(day), seed=a.seed)


if __name__ == "__main__":
    main()
