"""Station spacing: median straight-line distance between consecutive stations of the GPE (gpe2031 sections),
the metro and RER A-E (every distinct consecutive pair of parent stations on any trip, express patterns included;
"inside Paris" = pair midpoint within 5 km of the centre). NOTES.md, 2026-12-13, R2.

    uv run python scripts/gpe_spacing.py
"""

from __future__ import annotations

import zipfile

import numpy as np
import pandas as pd

from idf_transit import scenarios
from idf_transit.network import gtfs_path, read_gtfs


def hav(a, b, c, d):
    a, b, c, d = map(np.radians, (a, b, c, d))
    return 2 * 6371000 * np.arcsin(np.sqrt(np.sin((c - a) / 2) ** 2 + np.cos(a) * np.cos(c) * np.sin((d - b) / 2) ** 2))


def main() -> None:
    st = scenarios.stations()
    d = []
    for sec in scenarios.sections_for("gpe2031"):
        s = st.loc[list(sec.stations)]
        d += list(hav(s.lat.values[:-1], s.lon.values[:-1], s.lat.values[1:], s.lon.values[1:]))
    print("GPE", len(d), "median", round(np.median(d)), "mean", round(np.mean(d)))
    r = read_gtfs("routes.txt")
    grp = {"metro": r[r.route_type == "1"], "RER": r[(r.route_type == "2") & r.route_short_name.isin(list("ABCDE"))]}
    t = read_gtfs("trips.txt", usecols=["route_id", "trip_id"])
    s = read_gtfs("stops.txt").set_index("stop_id")
    par = s.parent_station.where(s.parent_station.fillna("") != "", s.index.to_series())
    for k, rr in grp.items():
        tids = set(t[t.route_id.isin(rr.route_id)].trip_id)  # all trips; keep distinct station pairs
        rows = []
        with zipfile.ZipFile(gtfs_path("current")) as zf, zf.open("stop_times.txt") as f:
            for ch in pd.read_csv(f, dtype=str, usecols=["trip_id", "stop_id", "stop_sequence"], chunksize=2_000_000):
                rows.append(ch[ch.trip_id.isin(tids)])
        x = pd.concat(rows)
        x["seq"] = x.stop_sequence.astype(int)
        x = x.sort_values(["trip_id", "seq"])
        x["p"] = par.loc[x.stop_id].values
        x["np"] = x.groupby("trip_id").p.shift(-1)
        pr = x.dropna(subset=["np"])[["p", "np"]]
        pr = pd.DataFrame(np.sort(pr.values, 1), columns=["a", "b"]).drop_duplicates()
        pr = pr[pr.a != pr.b]
        alat, alon = s.loc[pr.a].stop_lat.astype(float).values, s.loc[pr.a].stop_lon.astype(float).values
        blat, blon = s.loc[pr.b].stop_lat.astype(float).values, s.loc[pr.b].stop_lon.astype(float).values
        dd = hav(alat, alon, blat, blon)
        paris = np.hypot(((alat + blat) / 2 - 48.8566) * 111, ((alon + blon) / 2 - 2.3522) * 73) < 5
        print(k, len(dd), "median", round(np.median(dd)), "| ~inside Paris", round(np.median(dd[paris])), "| outside",
              round(np.median(dd[~paris])) if (~paris).any() else "")


if __name__ == "__main__":
    main()
