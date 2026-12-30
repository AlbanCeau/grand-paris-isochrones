"""The margin PRIM leaves at each change, from the PRIM answers already cached (data/cache/prim/, no request).

For every change in every cached journey: the gap between the arriving and the departing vehicle, PRIM's walk (its
transfer sections), the slack (gap - walk), IDFM's declared time for that stop pair (transfers.txt, raw feed), and
for 2027-01-05 the wait to the next trip of the line boarded at that stop (the cost of a miss).
    uv run python scripts/prim_margins.py
Writes results/prim_margins/changes.csv and prints the tables of NOTES.md (2026-12-21, PRIM's margin).
"""
import datetime as dt
import glob
import json
import zipfile

import pandas as pd

from idf_transit.config import ROOT

CACHE = ROOT / "data/cache/prim"
FEED = ROOT / "data/raw/gtfs/IDFM-gtfs.zip"
OUT = ROOT / "results/prim_margins"
DAY = "20270105"
MODE = {"Métro": "metro", "RER": "rail", "Train Transilien": "rail", "TER": "rail", "Tramway": "tram", "Bus": "bus"}


def _t(s):
    return dt.datetime.strptime(s, "%Y%m%dT%H%M%S")


def _sec(hhmmss: str) -> int:
    h, m, s = (int(x) for x in hhmmss.split(":"))
    return h * 3600 + m * 60 + s


def changes() -> pd.DataFrame:
    rows = {}
    for f in glob.glob(str(CACHE / "*.json")):
        try:
            d = json.load(open(f))
        except ValueError:
            continue
        for j in d.get("journeys", []):
            ss = j["sections"]
            pt = [i for i, s in enumerate(ss) if s["type"] == "public_transport"]
            for a, b in zip(pt, pt[1:]):
                A, B, mid = ss[a], ss[b], ss[a + 1:b]
                vj = [next((x["id"] for x in s.get("links", []) if x["type"] == "vehicle_journey"), None) for s in (A, B)]
                rows[(*vj, A["to"]["id"])] = dict(
                    date=A["arrival_date_time"][:8], at=A["to"]["name"],
                    in_mode=MODE.get(A["display_informations"].get("commercial_mode"), "other"),
                    out_mode=MODE.get(B["display_informations"].get("commercial_mode"), "other"),
                    in_line=A["display_informations"].get("code"), out_line=B["display_informations"].get("code"),
                    from_stop_id=A["to"]["id"].replace("stop_point:", ""),
                    to_stop_id=B["from"]["id"].replace("stop_point:", ""),
                    dep=B["departure_date_time"][-6:],
                    gap_s=(_t(B["departure_date_time"]) - _t(A["arrival_date_time"])).total_seconds(),
                    walk_s=sum(s["duration"] for s in mid if s["type"] in ("transfer", "street_network", "crow_fly")))
    c = pd.DataFrame(rows.values())
    c["slack_s"] = c.gap_s - c.walk_s
    z = zipfile.ZipFile(FEED)
    tr = pd.read_csv(z.open("transfers.txt"), dtype={"from_stop_id": str, "to_stop_id": str})
    c = c.merge(tr[["from_stop_id", "to_stop_id", "min_transfer_time"]].rename(columns={"min_transfer_time": "declared_s"}),
                on=["from_stop_id", "to_stop_id"], how="left")
    return c.assign(next_trip_min=_next_trip(c, z))


def _next_trip(c: pd.DataFrame, z: zipfile.ZipFile) -> pd.Series:
    """On DAY: minutes from the departure PRIM boards to the next trip of the same line at the same stop."""
    rd = lambda n, **k: pd.read_csv(z.open(n), dtype=str, **k)  # noqa: E731
    cal, cd = rd("calendar.txt"), rd("calendar_dates.txt")
    wd = dt.datetime.strptime(DAY, "%Y%m%d").strftime("%A").lower()
    on = set(cal[(cal[wd] == "1") & (cal.start_date <= DAY) & (cal.end_date >= DAY)].service_id)
    on |= set(cd[(cd.date == DAY) & (cd.exception_type == "1")].service_id)
    on -= set(cd[(cd.date == DAY) & (cd.exception_type == "2")].service_id)
    trips = rd("trips.txt", usecols=["trip_id", "route_id", "service_id"])
    trips = trips[trips.service_id.isin(on)].merge(rd("routes.txt", usecols=["route_id", "route_short_name"]))
    day = c.date == DAY
    want = set(c.to_stop_id[day])
    st = pd.concat(ch[ch.stop_id.isin(want)] for ch in pd.read_csv(
        z.open("stop_times.txt"), dtype=str, usecols=["trip_id", "stop_id", "departure_time"], chunksize=2_000_000))
    st = st.dropna(subset=["departure_time"]).merge(trips, on="trip_id")
    st["t"] = st.departure_time.map(_sec)
    by = {k: g.t.sort_values().values for k, g in st.groupby(["stop_id", "route_short_name"])}
    out = pd.Series(float("nan"), index=c.index)
    for i in c.index[day]:
        dep = _sec(f"{c.dep[i][:2]}:{c.dep[i][2:4]}:{c.dep[i][4:]}")
        x = by.get((c.to_stop_id[i], str(c.out_line[i])), [])
        nxt = [v for v in x if v > dep + 30]
        out[i] = (nxt[0] - dep) / 60 if nxt else float("nan")
    return out


def main():
    c = changes()
    OUT.mkdir(parents=True, exist_ok=True)
    c.to_csv(OUT / "changes.csv", index=False)
    pd.set_option("display.width", 200)
    print(f"{len(c)} changes, {c.date.nunique()} days")
    c["pair"] = c.in_mode + ">" + c.out_mode
    print("\nslack (gap - PRIM's walk), minutes, by mode pair")
    print((c.assign(m=c.slack_s / 60).groupby("pair").m.describe(percentiles=[.05, .25, .5]).round(2)
           .query("count >= 20").to_string()))
    k = c[c.declared_s.notna()].copy()
    k["pad"] = ((k.declared_s - k.walk_s) / 60).round(1)
    print(f"\ndeclared changes {len(k)}: gap - declared, min {((k.gap_s - k.declared_s) / 60).min():.2f} min")
    print("declared - PRIM's walk (min), by mode pair")
    print(pd.crosstab(k.pair, k.pad).to_string())
    s = c[c.declared_s.isna()]
    print(f"\nundeclared {len(s)} (same stop {(s.from_stop_id == s.to_stop_id).sum()}): "
          f"slack min {s.slack_s.min() / 60:.2f} min")
    d = c[c.next_trip_min.notna()]
    print(f"\n{DAY}: slack by the wait to the next trip of the line boarded (the cost of a miss)")
    print(d.assign(m=d.slack_s / 60, H=pd.cut(d.next_trip_min, [0, 5, 10, 15, 20, 30, 1000]))
          .groupby("H", observed=True).m.describe(percentiles=[.05, .25, .5]).round(2).to_string())
    t = d[(d.next_trip_min >= 15) & (d.slack_s < 150)]
    print("\nslack under 2.5 min with the next trip 15 min or more later")
    print(t[["pair", "in_line", "out_line", "at", "slack_s", "next_trip_min"]].to_string(index=False))


if __name__ == "__main__":
    main()
