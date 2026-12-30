"""Access times from the street to the platforms of metro lines, as IDFM's pathways give them (NOTES.md 2026-12-17,
"Station depth: no open source").

    uv run python scripts/station_access.py [--lines 14 2]

The model's access time to a platform is the street walk to an entrance plus the pathway's traversal time
(stations.pathways). Per station: the best entrance to either platform, the best to the other one, the number of
entrances and the best pathway's length. IDFM's pathways are synthetic (1.2 x straight line at 0.95 m/s, no stairs),
so depth is invisible. Writes results/access/station_access_<line>.csv, stations in line order.
"""

from __future__ import annotations

import argparse

import pandas as pd

from idf_transit.config import ROOT
from idf_transit.depth_sources import line_stops
from idf_transit.network import read_gtfs


def inbound_pathways() -> pd.DataFrame:
    """entrance -> stop pathways (both directions of bidirectional ones): stop, sec, m."""
    p = read_gtfs("pathways.txt")
    kind = read_gtfs("stops.txt", usecols=["stop_id", "location_type"]).set_index("stop_id").location_type
    fk, tk = p.from_stop_id.map(kind), p.to_stop_id.map(kind)
    a = p[(fk == "2") & (tk == "0")].assign(stop=lambda d: d.to_stop_id)
    b = p[(fk == "0") & (tk == "2") & (p.is_bidirectional == "1")].assign(stop=lambda d: d.from_stop_id)
    x = pd.concat([a, b])
    return x.assign(sec=pd.to_numeric(x.traversal_time), m=pd.to_numeric(x.length)).dropna(subset=["sec"])


def table(st: pd.DataFrame, inb: pd.DataFrame, names: pd.Series, line: str) -> pd.DataFrame:
    m = st[st.line == line].assign(station=lambda d: d.stop_id.map(names))
    longest = m.groupby("trip_id").size().idxmax()
    order = m[m.trip_id == longest].sort_values("stop_sequence").station.drop_duplicates().tolist()
    rows = []
    for name, g in m.groupby("station"):
        per = []
        for sid in g.stop_id.unique():
            x = inb[inb.stop == sid]
            per.append((x.sec.min(), x.loc[x.sec.idxmin(), "m"], len(x)) if len(x) else (None, None, 0))
        best = [v for v in per if v[0] is not None]
        rows.append(dict(line=line, station=name, platforms=len(per), entrances=max(v[2] for v in per),
                         best_s=min(v[0] for v in best) if best else None,
                         other_platform_s=max(v[0] for v in best) if len(best) > 1 else None,
                         best_length_m=min(v[1] for v in best) if best else None))
    df = pd.DataFrame(rows)
    df["order"] = df.station.map({n: i for i, n in enumerate(order)})
    return df.sort_values("order").drop(columns="order")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lines", nargs="+", default=["14", "2"])
    a = ap.parse_args()
    st = line_stops(a.lines)
    names = read_gtfs("stops.txt", usecols=["stop_id", "stop_name"]).set_index("stop_id").stop_name
    inb = inbound_pathways()
    out = ROOT / "results" / "access"
    out.mkdir(parents=True, exist_ok=True)
    for line in a.lines:
        df = table(st, inb, names, line)
        df.to_csv(out / f"station_access_{line}.csv", index=False)
        print(f"line {line} (median best {df.best_s.median():.0f} s)")
        print(df.to_string(index=False), end="\n\n")


if __name__ == "__main__":
    main()
