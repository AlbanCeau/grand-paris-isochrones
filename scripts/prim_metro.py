"""All-metro trips, the model against IDFM's planner, second by second: where the difference lies.

    uv run python scripts/prim_metro.py [--pairs 100] [--date 2027-01-05] [--seed 31] [--dry-run]

One PRIM request a pair (cached, at most --pairs new ones). Origins drawn by residents, destinations by residents +
jobs, a departure minute in 08:00-08:59, kept when the model's own journey rides the metro only: a quarter without
a change, half with one, a quarter with two or more. Kept on the model's route, so the sample can lean towards trips the
model finds fast: the split below is read on trips where both ride the same lines between the same stations.
There, model - PRIM = first boarding + rides + changes (alighting to boarding, waits included) + last walk.
Exploratory (the user, 2026-12-21: "my engine is also something like 5-10% faster on some routes that are 100% metro").
Writes outputs/validation/prim_metro_<date>.csv and results/timed_prim/prim_metro_<date>.json.
"""

from __future__ import annotations

import argparse
import datetime as dt

import numpy as np
import pandas as pd

from idf_transit import bundle, fine, prim
from idf_transit.census import load_grid
from idf_transit.config import OUTPUTS
from idf_transit.isochrones import grid_destinations
from idf_transit.results import record


SHARE = {0: 0.25, 1: 0.5, 2: 0.25}


def model_legs(b, acc, when, st, cell):
    """The model's legs to ``cell`` leaving at ``when`` (as prim_gaps.model_route), None when it walks."""
    s0 = b.s
    w = when.hour * 3600 + when.minute * 60
    stops, secs, direct = acc
    if st[0].min() >= 2**31 - 1:
        return None
    m, dep, walk_only, _, legs = b.query.route_to(b.transit(when.date()), stops, secs, int(direct[cell]), st,
                                                  from_time=w + 60 - s0["window_min"] * 60, cell=int(cell))
    return None if walk_only or not legs else [(p, x, y, tb - w, ta - w) for p, x, y, tb, ta in legs]


def search(b, acc, when):
    s0 = b.s
    b.s = dict(s0, window_min=1)
    try:
        return b.transit(when.date()).route(acc[0], acc[1], **b._request(when))
    finally:
        b.s = s0


def choose(b, n, rng, day):
    g, pts = load_grid(), grid_destinations()
    lat, lon = pts.geometry.y.to_numpy(), pts.geometry.x.to_numpy()
    inner = g["departement"].astype(str).isin(["75", "92", "93", "94"]).to_numpy()  # where the metro runs
    po = np.where(inner, g["pop"], 0).astype(float)
    pd_ = np.where(inner, g["pop"] + g["jobs"], 0).astype(float)
    names, want = b.lines(), {k: round(n * s) for k, s in SHARE.items()}
    want[1] = n - want[0] - want[2]
    rows = []
    for o in rng.choice(len(g), 3000, replace=False, p=po / po.sum()):
        if not any(want.values()):
            break
        acc = b._access(lat[o], lon[o])
        if acc is None or not len(acc[0]):
            continue
        minute = int(rng.integers(0, 60))
        when = dt.datetime.combine(day, dt.time(8, minute))
        st = search(b, acc, when)
        for d in rng.choice(len(g), 12, p=pd_ / pd_.sum()):
            legs = model_legs(b, acc, when, st, d) if d != o else None
            if not legs or any(names.leg(x)["type"] != 1 for x in legs):
                continue
            k = min(len(legs) - 1, 2)
            if want[k]:
                want[k] -= 1
                rows.append({"o_cell": int(o), "d_cell": int(d), "minute": minute, "o_lat": round(lat[o], 6),
                             "o_lon": round(lon[o], 6), "d_lat": round(lat[d], 6), "d_lon": round(lon[d], 6)})
                break
    return pd.DataFrame(rows)


def prim_journey(resp, when):
    """PRIM's earliest arrival by transit: legs (line, stations, seconds after ``when``), arrival, shown walks."""
    T = lambda s: (dt.datetime.strptime(s, "%Y%m%dT%H%M%S") - when).total_seconds()
    js = [j for j in resp.get("journeys", []) if any(s["type"] == "public_transport" for s in j["sections"])]
    if not js:
        return None
    j = min(js, key=lambda x: x["arrival_date_time"])
    pt = [k for k, s in enumerate(j["sections"]) if s["type"] == "public_transport"]
    S = j["sections"]
    legs = [{"line": S[k]["display_informations"]["code"], "metro": S[k]["display_informations"]["commercial_mode"] == "Métro",
             "from": S[k]["from"]["name"].split(" (")[0], "to": S[k]["to"]["name"].split(" (")[0],
             "board": T(S[k]["departure_date_time"]), "alight": T(S[k]["arrival_date_time"])} for k in pt]
    walks = [sum(s["duration"] for s in S[x + 1:y] if s["type"] != "waiting") for x, y in zip(pt, pt[1:])]
    return {"arr": T(j["arrival_date_time"]), "legs": legs, "walks": walks,
            "start_walk": sum(s["duration"] for s in S[:pt[0]] if s["type"] != "waiting")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pairs", type=int, default=100)
    ap.add_argument("--date", default="2027-01-05")
    ap.add_argument("--seed", type=int, default=31)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    day = dt.date.fromisoformat(a.date)
    b = bundle.load("current")
    frozen = OUTPUTS / "validation" / f"prim_metro_{day:%Y%m%d}_seed{a.seed}_n{a.pairs}.pairs.csv"
    if frozen.exists():
        df = pd.read_csv(frozen)
    else:
        df = choose(b, a.pairs, np.random.default_rng(a.seed), day)
        df.to_csv(frozen, index=False)
    whens = [dt.datetime.combine(day, dt.time(8, int(m))) for m in df.minute]
    new = sum(not prim.is_cached((r.o_lat, r.o_lon), (r.d_lat, r.d_lon), w) for r, w in zip(df.itertuples(), whens))
    print(f"{len(df)} pairs, {new} new requests")
    if a.dry_run or new > a.pairs:
        return
    key, names, rows = prim.api_key(), b.lines(), []
    eg = fine.egress_table(b, df.d_lat.to_numpy(float), df.d_lon.to_numpy(float))
    for i, (r, when) in enumerate(zip(df.itertuples(), whens)):
        p = prim_journey(prim.journeys(key, (r.o_lat, r.o_lon), (r.d_lat, r.d_lon), when), when)
        o = eg["offsets"]
        one = {"link": tuple(x[i:i + 1] for x in eg["link"]), "offsets": np.array([0, o[i + 1] - o[i]], np.int64),
               "stops": eg["stops"][o[i]:o[i + 1]], "costs": eg["costs"][o[i]:o[i + 1]]}
        total = float(fine.point_series(b, one, r.o_lat, r.o_lon, when, 1)[0])
        acc = b._access(r.o_lat, r.o_lon)
        m = [names.leg(x) | {"b": x[3], "a": x[4]} for x in model_legs(b, acc, when, search(b, acc, when), r.d_cell)]
        row = {"pair": i, "minute": r.minute, "changes": len(m) - 1, "model_s": total,
               "model_route": " > ".join(f"{x['line']} {x['from']}-{x['to']}" for x in m)}
        if p:
            row |= {"prim_s": p["arr"], "prim_metro": all(x["metro"] for x in p["legs"]),
                    "prim_route": " > ".join(f"{x['line']} {x['from']}-{x['to']}" for x in p["legs"])}
            L = p["legs"]
            row["same"] = row["prim_metro"] and [(str(x["line"]), x["from"], x["to"]) for x in m] == \
                [(x["line"], x["from"], x["to"]) for x in L]
            if row["same"]:
                row |= {"d_board": m[0]["b"] - L[0]["board"],
                        "d_ride": sum(x["a"] - x["b"] for x in m) - sum(x["alight"] - x["board"] for x in L),
                        "d_change": sum(y["b"] - x["a"] for x, y in zip(m, m[1:])) -
                        sum(y["board"] - x["alight"] for x, y in zip(L, L[1:])),
                        "d_end": (total - m[-1]["a"]) - (p["arr"] - L[-1]["alight"]),
                        "prim_change_walk": sum(p["walks"]), "prim_start_walk": p["start_walk"]}
        rows.append(row)
    out = pd.DataFrame(rows)
    out.to_csv(OUTPUTS / "validation" / f"prim_metro_{day:%Y%m%d}.csv", index=False)
    ok = out[np.isfinite(out.model_s) & out.prim_s.notna()].copy()
    ok["gap"], ok["pct"] = (ok.model_s - ok.prim_s) / 60, 100 * (ok.model_s / ok.prim_s - 1)
    met = ok[ok.prim_metro == True]  # noqa: E712
    same = ok[ok.same == True]  # noqa: E712
    k = lambda d: d.changes.clip(upper=2)
    t1 = met.groupby(k(met)).agg(n=("gap", "size"), model=("model_s", lambda x: x.median() / 60), gap=("gap", "median"),
                                 gap_mean=("gap", "mean"), pct=("pct", "median")).round(2)
    parts = ["d_board", "d_ride", "d_change", "d_end"]
    t2 = same.groupby(k(same)).agg(n=("gap", "size"), gap_mean=("gap", "mean"), pct=("pct", "median"),
                                   **{c: (c, lambda x: x.mean() / 60) for c in parts}).round(2)
    print(f"{len(ok)} compared, PRIM all metro too: {len(met)}, same lines and stations: {len(same)}")
    print("all metro on both sides\n", t1, "\n\nsame lines and stations (mean minutes)\n", t2, sep="")
    print("rides identical to the second:", int((same.d_ride == 0).sum()), "of", len(same))
    print("different routes: median gap", round(met[met.same != True].gap.median(), 2), "n", int((met.same != True).sum()))  # noqa: E712
    record(f"timed_prim/prim_metro_{day:%Y%m%d}",
           {"compared": len(ok), "both_metro": len(met), "same_route": len(same),
            "rides_identical": int((same.d_ride == 0).sum()), "median_gap_min": round(float(met.gap.median()), 2),
            "median_gap_pct": round(float(met.pct.median()), 1)},
           tables={"both_metro": t1.reset_index().to_dict("records"), "same_route": t2.reset_index().to_dict("records")})


if __name__ == "__main__":
    main()
