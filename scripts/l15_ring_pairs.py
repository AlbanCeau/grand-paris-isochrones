"""Line 15 as a ring: door-to-door minutes between the squares at L15 stations (the all-pairs matrix, 08:00-09:00
median), today and with the full GPE, by the angle between the two stations seen from the ring's centre (mean of
the station points). NOTES.md, 2026-12-13.

    uv run python scripts/l15_ring_pairs.py
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import shapely

from idf_transit import allpairs, results, scenarios
from idf_transit.census import load_grid
from idf_transit.census import xy as _xy


def main() -> None:
    g = load_grid()
    order = allpairs.cells()
    cx = g["x"].to_numpy()[order] + 100.0
    cy = g["y"].to_numpy()[order] + 100.0
    st = scenarios.stations()
    codes = list(dict.fromkeys(c for sec in scenarios.sections_for("gpe2031") if sec.line == "15" for c in sec.stations))
    x, y = _xy(st.loc[codes, "lat"].to_numpy(), st.loc[codes, "lon"].to_numpy())
    pos = shapely.STRtree(shapely.points(cx, cy)).query_nearest(shapely.points(x, y))[1]
    ang = np.degrees(np.arctan2(y - y.mean(), x - x.mean()))
    T = {}
    for net in ("current", "gpe2031"):
        m = np.asarray(allpairs.Matrix.open(None if net == "current" else net).m[np.sort(pos)])
        r = np.argsort(np.argsort(pos))
        T[net] = m[r][:, pos].astype(float)
        T[net][T[net] >= 255] = np.nan
    i, j = np.where(~np.eye(len(codes), dtype=bool))
    sep = np.abs((ang[i] - ang[j] + 180) % 360 - 180)
    km = np.hypot(x[i] - x[j], y[i] - y[j]) / 1000
    d = pd.DataFrame({"a": st.loc[codes, "name"].to_numpy()[i], "b": st.loc[codes, "name"].to_numpy()[j], "sep": sep,
                      "km": km, "today": T["current"][i, j], "gpe": T["gpe2031"][i, j]})
    d["saved"] = d.today - d.gpe
    d["band"] = pd.cut(d.sep, [0, 30, 60, 90, 120, 150, 180])
    t = d.groupby("band", observed=True).agg(pairs=("a", "size"), km=("km", "median"), today=("today", "median"),
                                             gpe=("gpe", "median"), saved=("saved", "median"),
                                             share_saving_5=("saved", lambda s: (s >= 5).mean()),
                                             today_over_60=("today", lambda s: (s > 60).mean()),
                                             gpe_over_60=("gpe", lambda s: (s > 60).mean())).round(2)
    pd.set_option("display.width", 200)
    print(len(codes), "stations")
    print(t.to_string())
    print(d.sort_values("sep").tail(12).round(1).to_string())
    d.round(2).to_csv("results/l15_ring_pairs.csv", index=False)
    t.index = t.index.astype(str)
    results.record("l15_ring_pairs", t.to_dict(orient="index"), tables={"by_angle": t.reset_index()}, stations=len(codes))


if __name__ == "__main__":
    main()
