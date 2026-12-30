"""IDFM's transfer times against the access rule (NOTES.md, 2026-12-20, T-R1 to T-R4).

    uv run python scripts/transfer_rule_check.py

Every IDFM transfer between platforms of different metro and RER lines, timed by the access rule: IDFM's
1.2 x the straight line at 0.947 m/s between the nearest points of the two generated platforms (ticket #50), plus
4 s per metre of depth difference (the model's depths: sourced, or the one-flight rule). Information only: the
model keeps its transfer rule. Reads data/processed/station_access.json and IDFM's GTFS. Writes
results/transfers/idfm_vs_rule.csv and prints the predictions' figures.
"""
from __future__ import annotations

import json
import math
import statistics as S
import zipfile
from pathlib import Path

import pandas as pd

from idf_transit.config import PROCESSED, SOURCES
from idf_transit.depth import vertical_s

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "transfers"
DETOUR, SPEED = 1.2, 0.947  # IDFM's rule (scenarios._idfm_rule)
FLOOR_M = 8.0  # the user's floor: one flight up, one flight down, about 8 m in all (2026-12-20)
PEAK = ("07:00:00", "10:00:00")
SLOW_MIN = 15.0  # a platform served less often than this at the peak calls for a margin (the user)


def peak_headways(stops: set[str]) -> dict[str, float]:
    """stop_id -> minutes between departures in its less frequent direction, weekday 7:00-10:00, on the first Tuesday of the feed with service
    (one pass over stop_times.txt)."""
    import datetime as dt

    with zipfile.ZipFile(SOURCES["gtfs"].path) as zf:
        cal = pd.read_csv(zf.open("calendar.txt"), dtype=str)
        cd = pd.read_csv(zf.open("calendar_dates.txt"), dtype=str)
        trips = pd.read_csv(zf.open("trips.txt"), dtype=str, usecols=["trip_id", "service_id", "direction_id"])
        day = dt.datetime.strptime(max(cal.start_date.min(), cd.date.min()), "%Y%m%d").date()
        while day.weekday() != 1:
            day += dt.timedelta(days=1)
        ds = day.strftime("%Y%m%d")
        on = set(cal.service_id[(cal.tuesday == "1") & (cal.start_date <= ds) & (cal.end_date >= ds)])
        on |= set(cd.service_id[(cd.date == ds) & (cd.exception_type == "1")])
        on -= set(cd.service_id[(cd.date == ds) & (cd.exception_type == "2")])
        live = trips[trips.service_id.isin(on)].set_index("trip_id").direction_id
        n: dict[tuple[str, str], int] = {}
        for ch in pd.read_csv(zf.open("stop_times.txt"), dtype=str, usecols=["trip_id", "stop_id", "departure_time"],
                              chunksize=3_000_000):
            ch = ch[ch.stop_id.isin(stops) & ch.trip_id.isin(live.index)
                    & (ch.departure_time >= PEAK[0]) & (ch.departure_time < PEAK[1])]
            ch = ch.assign(d=ch.trip_id.map(live))
            for k, v in ch.groupby(["stop_id", "d"]).size().items():
                n[k] = n.get(k, 0) + int(v)
    print("peak headways on", day)
    out = {}
    for k in stops:  # an RER stop point serves both directions: the less frequent one
        c = [v for (sid, _), v in n.items() if sid == k]
        out[k] = 180.0 / min(c) if c else float("inf")
    return out


def main() -> None:
    from shapely.geometry import LineString, Point

    d = json.load(open(PROCESSED / "station_access.json"))
    plat, station = {}, {}
    for s in d["stations"]:
        for p in s["platforms"]:
            if not p["id"].startswith("GPE"):
                plat[p["id"]] = p
                station[p["id"]] = s
    cos = math.cos(math.radians(48.85))

    def geom(p):
        if p.get("gen"):
            return LineString([(x * 111_320 * cos, y * 111_320) for x, y in p["gen"]])
        return Point(p["lon"] * 111_320 * cos, p["lat"] * 111_320)

    with zipfile.ZipFile(SOURCES["gtfs"].path) as zf:
        tr = pd.read_csv(zf.open("transfers.txt"), dtype=str)
    tr = tr[tr.from_stop_id.isin(plat) & tr.to_stop_id.isin(plat) & (tr.from_stop_id != tr.to_stop_id)]
    rows = []
    for a, b, t in zip(tr.from_stop_id, tr.to_stop_id, tr.min_transfer_time.astype(float)):
        pa, pb = plat[a], plat[b]
        if pa["lines"] == pb["lines"]:
            continue
        dist = geom(pa).distance(geom(pb))
        v = vertical_s((pa["depth"] or 0) - (pb["depth"] or 0))
        rule = round(DETOUR * dist / SPEED) + v
        floor = round(DETOUR * dist / SPEED) + vertical_s(max(FLOOR_M, abs((pa["depth"] or 0) - (pb["depth"] or 0))))
        s = station[a]
        rows.append({"station": s["slug"], "lines_at_station": len(s["lines"]), "from": a,
                     "from_lines": " ".join(pa["lines"]), "to": b, "to_lines": " ".join(pb["lines"]),
                     "idfm_s": int(t), "nearest_m": round(dist, 1), "vertical_s": v, "rule_s": rule,
                     "ratio": round(t / max(rule, 1), 2), "floor_s": floor, "floor_ratio": round(t / floor, 2)})
    df = pd.DataFrame(rows)
    hw = peak_headways(set(df["to"]))
    df["to_headway_min"] = df["to"].map(hw).round(1)
    OUT.mkdir(parents=True, exist_ok=True)
    df.to_csv(OUT / "idfm_vs_rule.csv", index=False)

    r = df.ratio
    print(f"{len(df)} transfers at {df.station.nunique()} stations")
    print(f"IDFM median {df.idfm_s.median():.0f} s, rule median {df.rule_s.median():.0f} s")
    print(f"T-R1 median ratio {r.median():.2f}  (quartiles {r.quantile(.25):.2f} - {r.quantile(.75):.2f})")
    print(f"T-R2 share with IDFM over twice the rule: {(r > 2).mean():.0%}")
    st = df.groupby("station").agg(n=("lines_at_station", "first"), ratio=("ratio", "median"))
    big, two = st[st.n >= 5].ratio, st[st.n == 2].ratio
    print(f"T-R3 station median ratio: 5+ lines {big.median():.2f} ({len(big)} stations), "
          f"2 lines {two.median():.2f} ({len(two)} stations)")
    j = df[(df.station == "jussieu")]
    print(f"T-R4 Jussieu: rule {S.median(j.rule_s):.0f} s (range {j.rule_s.min()}-{j.rule_s.max()}), "
          f"IDFM {j.idfm_s.min()}-{j.idfm_s.max()} s")
    print("rule under 60 s:", (df.rule_s < 60).mean().round(2), "| rule over IDFM:", (df.rule_s > df.idfm_s).sum())
    for name in ("palais-royal-musee-du-louvre", "la-motte-picquet-grenelle", "chatelet", "chatelet-les-halles",
                 "republique", "montparnasse-bienvenue", "opera"):
        x = df[df.station == name]
        if len(x):
            print(f"  {name:30s} IDFM {x.idfm_s.median():4.0f}  rule {x.rule_s.median():4.0f}  ratio {x.ratio.median():.2f}")
    f = df.floor_ratio
    print(f"T-F1 floor rule: median {df.floor_s.median():.0f} s, median ratio {f.median():.2f} "
          f"(quartiles {f.quantile(.25):.2f} - {f.quantile(.75):.2f})")
    print(f"T-F2 floor rule over IDFM: {(df.floor_s > df.idfm_s).mean():.1%} ({(df.floor_s > df.idfm_s).sum()})")
    slow = df.to_headway_min > SLOW_MIN
    print(f"T-F3 transfers to a platform served less often than every {SLOW_MIN:.0f} min at the peak: "
          f"{slow.mean():.1%} ({slow.sum()}, {df[slow].station.nunique()} stations)")
    print("   ", df[slow].groupby("to_lines").size().to_dict())
    for name in ("jussieu", "palais-royal-musee-du-louvre", "la-motte-picquet-grenelle", "republique",
                 "bonne-nouvelle", "chatelet-les-halles", "montparnasse-bienvenue"):
        x = df[df.station == name]
        print(f"  {name:30s} IDFM {x.idfm_s.median():4.0f}  floor rule {x.floor_s.median():4.0f} "
              f"(range {x.floor_s.min()}-{x.floor_s.max()})")
    worst = st.sort_values("ratio")
    print("lowest ratios:", worst.head(5).ratio.round(2).to_dict())
    print("highest ratios:", worst.tail(5).ratio.round(2).to_dict())


if __name__ == "__main__":
    main()
