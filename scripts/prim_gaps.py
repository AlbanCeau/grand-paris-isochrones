"""The largest gaps between the model and IDFM's planner in validate_prim_timed.py's run, with the model
asked for points, as PRIM is, not grid cells.

    uv run python scripts/prim_gaps.py [--date 2026-12-17] [--seed 11] [--pairs 59] [--top 15]

Cached PRIM answers only (no request is sent). For each pair the destination is its point (the
coordinates PRIM was given) with an egress table built for it (fine.egress_table, as the zoomed-in
map's lattice), and the model's time is kept in seconds for every departure minute 08:00-09:59 (the
transit search's own minutes: iteration i leaves at to_time - 60 (i + 1)), so both sides are compared to the
second. The grid cell's time (the live map's, whole minutes: validate_prim_timed's model columns) is shown
beside it. The largest gaps get both itineraries: PRIM's sections, and the model's journey to the cell
at that minute (Bundle.route_to with a one-minute window).
Writes outputs/validation/prim_gaps_<date>.csv.
"""

from __future__ import annotations

import argparse
import datetime as dt

import numpy as np
import pandas as pd

from idf_transit import bundle, fine, prim
from idf_transit.config import OUTPUTS, ROOT

MAX_WALK_MIN = 30
N_MIN = 120  # 08:00-09:59: trips caught after 09:00 too


def trip_s(t: np.ndarray, m: int) -> float:
    """The timed duration (s) of the trip caught leaving at minute m: the time at the latest minute arriving
    at the same second."""
    if not np.isfinite(t[m]):
        return np.nan
    arr, j = m * 60 + t[m], m
    while j + 1 < len(t) and np.isfinite(t[j + 1]) and (j + 1) * 60 + t[j + 1] == arr:
        j += 1
    return float(t[j])


def prim_best(resp: dict) -> dict | None:
    """Earliest arrival (walk-only up to MAX_WALK_MIN), with its sections summed and listed."""
    best = None
    for j in resp.get("journeys", []):
        secs = j.get("sections", [])
        if not any(s.get("type") == "public_transport" for s in secs) and j["duration"] / 60 > MAX_WALK_MIN:
            continue
        arr = dt.datetime.strptime(j["arrival_date_time"], "%Y%m%dT%H%M%S")
        if best is None or arr < best["arr"]:
            legs, walk0, walk1, wait = [], 0, 0, 0
            pt = [k for k, s in enumerate(secs) if s.get("type") == "public_transport"]
            for k, s in enumerate(secs):
                t = s.get("type")
                if t == "public_transport":
                    di = s["display_informations"]
                    legs.append(f"{di.get('code') or di.get('commercial_mode')} {s['from']['name']} "
                                f"{s['departure_date_time'][9:13]}→{s['to']['name']} {s['arrival_date_time'][9:13]}")
                elif t == "waiting":
                    wait += s["duration"]
                elif pt and k < pt[0]:
                    walk0 += s.get("duration", 0)
                elif pt and k > pt[-1]:
                    walk1 += s.get("duration", 0)
            best = {"arr": arr, "dep": dt.datetime.strptime(j["departure_date_time"], "%Y%m%dT%H%M%S"),
                    "legs": legs, "walk_start": walk0 / 60, "walk_end": walk1 / 60, "wait": wait / 60}
    return best


def model_route(b, o_lat, o_lon, when: dt.datetime, cell: int) -> dict:
    """The model's journey to grid cell ``cell`` leaving at ``when``: a one-minute search, then query.rs
    route_to (which reads the window's latest minute, to_time - 60, from the bundle's 60-minute window:
    from_time is set so that this minute is ``when``)."""
    acc = b._access(o_lat, o_lon)
    if acc is None:
        return {"minutes": None, "legs": [], "walk_only": False}
    stops, secs, direct = acc
    transit = b.transit(when.date())
    s0 = b.s
    b.s = dict(s0, window_min=1)
    try:
        st = transit.route(stops, secs, **b._request(when)) if len(stops) else None
    finally:
        b.s = s0
    if st is None:
        return {"minutes": None, "legs": [], "walk_only": True}
    w = when.hour * 3600 + when.minute * 60
    minutes, dep_s, walk_only, exact, legs = b.query.route_to(transit, stops, secs, int(direct[cell]), st,
                                                              from_time=w + 60 - s0["window_min"] * 60, cell=int(cell))
    assert dep_s == w, (dep_s, w)
    L = b._lines()
    hm = lambda t: f"{t // 3600:02d}{t // 60 % 60:02d}"
    out = []
    for pat, board, stop, tb, ta in legs:
        ri = int(L["pattern_route"][pat])
        out.append({"line": str(L["route_name"][ri]), "from": str(L["stop_name"][board]), "board": hm(tb),
                    "to": str(L["stop_name"][stop]), "alight": hm(ta)})
    return {"minutes": minutes, "legs": out, "walk_only": walk_only}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="2026-12-17")
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--pairs", type=int, default=59)
    ap.add_argument("--top", type=int, default=15)
    ap.add_argument("--tag", default="", help="suffix of the output file (another network: IDF_DATA_DIR)")
    a = ap.parse_args()
    day = dt.date.fromisoformat(a.date)
    start = dt.datetime.combine(day, dt.time(8, 0))
    pairs = pd.read_csv(OUTPUTS / "validation" / f"prim_timed_{day:%Y%m%d}_seed{a.seed}_n{a.pairs}.pairs.csv")
    cells = pd.read_csv(OUTPUTS / "validation" / f"prim_timed_{day:%Y%m%d}.csv")
    b = bundle.load("current")
    eg = fine.egress_table(b, pairs.d_lat.to_numpy(float), pairs.d_lon.to_numpy(float))
    rows, series = [], {}
    for i, r in pairs.iterrows():
        o = eg["offsets"]
        one = {"link": tuple(x[i:i + 1] for x in eg["link"]), "offsets": np.array([0, o[i + 1] - o[i]], np.int64),
               "stops": eg["stops"][o[i]:o[i + 1]], "costs": eg["costs"][o[i]:o[i + 1]]}
        t = fine.point_series(b, one, r.o_lat, r.o_lon, start, N_MIN)
        series[i] = t
        for _, q in cells[cells.pair == i].iterrows():
            m = int(q.minute)
            when = start + dt.timedelta(minutes=m)
            p = prim_best(prim.journeys(None, (r.o_lat, r.o_lon), (r.d_lat, r.d_lon), when))
            rows.append({"pair": i, "minute": m, "kind": r.kind,
                         "point_untimed": t[m] / 60 if np.isfinite(t[m]) else np.nan, "point_trip": trip_s(t, m) / 60,
                         "cell_untimed": q.model_untimed, "cell_trip": q.model_trip,
                         "prim_untimed": (p["arr"] - when).total_seconds() / 60 if p else np.nan,
                         "prim_trip": (p["arr"] - p["dep"]).total_seconds() / 60 if p else np.nan,
                         "prim_walk_start": p["walk_start"] if p else np.nan, "prim_walk_end": p["walk_end"] if p else np.nan,
                         "prim_route": " | ".join(p["legs"]) if p else "none"})
    df = pd.DataFrame(rows)
    out = OUTPUTS / "validation" / f"prim_gaps_{day:%Y%m%d}{a.tag}.csv"
    df.to_csv(out, index=False)
    ok = df.dropna(subset=["point_untimed", "prim_untimed", "cell_untimed"])
    print(f"{len(ok)} requests with a time on all sides")
    for name, col in [("cell (whole minutes)", "cell_untimed"), ("point (seconds)", "point_untimed")]:
        d = ok[col] - ok.prim_untimed
        print(f"{name:22s} − PRIM, at random: median {d.median():+.2f}, mean {d.mean():+.2f}, mean |d| {d.abs().mean():.2f}, "
              f"median |d| {d.abs().median():.2f}, p90 |d| {d.abs().quantile(.9):.1f}, within ±1: {(d.abs() <= 1).mean():.0%}, "
              f"±3: {(d.abs() <= 3).mean():.0%}")
    for name, col in [("cell (whole minutes)", "cell_trip"), ("point (seconds)", "point_trip")]:
        d = (ok[col] - ok.prim_trip).dropna()
        print(f"{name:22s} − PRIM, timed:     median {d.median():+.2f}, mean {d.mean():+.2f}, mean |d| {d.abs().mean():.2f}, "
              f"median |d| {d.abs().median():.2f}, p90 |d| {d.abs().quantile(.9):.1f}")
    cp = (ok.cell_untimed - ok.point_untimed)
    print(f"cell − point: median {cp.median():+.2f}, mean |d| {cp.abs().mean():.2f}, p90 |d| {cp.abs().quantile(.9):.1f}")
    pd.set_option("display.width", 250)
    pd.set_option("display.max_colwidth", 200)
    d = (ok.point_untimed - ok.prim_untimed)
    print("\nlargest gaps (point, at random):")
    for k in d.abs().sort_values(ascending=False).index[:a.top]:
        q = ok.loc[k]
        r = pairs.loc[q.pair]
        when = start + dt.timedelta(minutes=int(q.minute))
        mr = model_route(b, r.o_lat, r.o_lon, when, int(r.d_cell))
        legs = " | ".join(f"{g.get('line')} {g.get('from')} {g['board']}→{g.get('to')} {g['alight']}" for g in mr["legs"])
        if mr.get("walk_only"):
            legs = "walk"
        print(f"pair {q.pair} {when:%H:%M} ({r.o_lat:.5f},{r.o_lon:.5f})→({r.d_lat:.5f},{r.d_lon:.5f}): "
              f"model {q.point_untimed:.1f} (cell {q.cell_untimed:.0f}) PRIM {q.prim_untimed:.1f} → {q.point_untimed - q.prim_untimed:+.1f}")
        print(f"   PRIM : walk {q.prim_walk_start:.1f} | {q.prim_route} | walk {q.prim_walk_end:.1f}")
        print(f"   model: {legs} (cell {mr['minutes']} min)")
    print(f"\n→ {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
