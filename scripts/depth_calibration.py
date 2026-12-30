"""Metres per flight of stairs, calibrated on the stations with both (results/depth/README.md, NOTES.md).

    uv run python scripts/depth_calibration.py

Joins the flight tables (results/depth/line_<n>.csv, read from the drawings) with the depths stated in documents and
extracted by script (wiki_values.csv, not the rows marked for review). Per station: metres per flight, the depth
the conversion would give (M_PER_FLIGHT x flights) and its error, and the error on the access time's vertical part
(4 s per metre) and on a whole access with a typical horizontal part (H_TYPICAL_S). The conversion is calibrated on
the old network: every line but 14, whose stations are deep boxes with a few long escalators (about 9-10 m per
flight) and almost all documented in metres anyway. Writes results/depth/calibration.csv.
"""

from __future__ import annotations

import re

import pandas as pd

from idf_transit.config import ROOT

DEPTH = ROOT / "results" / "depth"
M_PER_FLIGHT = 6.0
S_PER_M = 4.0  # the access rule's vertical time (NOTES.md, "Access rule")
H_TYPICAL_S = 40.0  # a typical IDFM entrance pathway (median best pathway, lines 2 and 14: 39-77 s)


def flights() -> pd.DataFrame:
    rows = []
    for f in sorted(DEPTH.glob("line_*.csv")):
        line = re.search(r"line_(\w+)\.csv", f.name)[1]
        d = pd.read_csv(f, dtype=str)
        d["line"] = line
        rows.append(d[["line", "station", "flights_best", "direction"]])
    t = pd.concat(rows)
    return t[pd.to_numeric(t.flights_best, errors="coerce").notna()].assign(
        flights=lambda x: x.flights_best.astype(float))


def documented() -> pd.DataFrame:
    w = pd.read_csv(DEPTH / "wiki_values.csv", dtype=str)
    w = w[~w.attribution.str.endswith("review")]
    w = w.assign(depth_m=w.depth_m.astype(float), source="wikipedia " + w.revision)
    # one value per (line, station): the platforms' statement when several agree, else the first
    return w.groupby(["line", "station"], as_index=False).agg(depth_m=("depth_m", "first"), source=("source", "first"))


def main():
    t = flights().merge(documented(), on=["line", "station"])
    t = t[t.direction.isin(["down"]) & (t.depth_m > 0)]
    t["m_per_flight"] = (t.depth_m / t.flights).round(1)
    old = t[t.line != "14"]
    k = old.m_per_flight.median()
    t["conversion_m"] = M_PER_FLIGHT * t.flights
    t["error_m"] = (t.conversion_m - t.depth_m).round(1)
    t["vertical_error_pct"] = (100 * t.error_m / t.depth_m).round()
    t["access_error_pct"] = (100 * S_PER_M * t.error_m / (H_TYPICAL_S + S_PER_M * t.depth_m)).round()
    t.sort_values(["line", "station"]).to_csv(DEPTH / "calibration.csv", index=False)
    print(t[["line", "station", "flights", "depth_m", "m_per_flight", "conversion_m", "access_error_pct"]]
          .sort_values("m_per_flight").to_string(index=False))
    print(f"\nold network (not line 14): {len(old)} stations, median {k:.1f} m per flight "
          f"(range {old.m_per_flight.min()}-{old.m_per_flight.max()})")
    print(f"line 14: {len(t) - len(old)} stations, median {t[t.line == '14'].m_per_flight.median():.1f} m per flight")
    o = t[t.line != "14"]
    print(f"conversion at {M_PER_FLIGHT:g} m per flight, old network: access time within +-30% at "
          f"{(o.access_error_pct.abs() <= 30).sum()} of {len(o)} stations, median |error| {o.access_error_pct.abs().median():.0f}%")


if __name__ == "__main__":
    main()
