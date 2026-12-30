"""Why the jobs and residents beyond 30, 45, 60, 75 min are slow to reach, from one origin
near a typical GPE station: one isochrone, then each destination's median journey taken
apart (access walk, first wait, time in vehicles by mode, transfers, egress walk).

The station: the GPE 2031 station whose 800 m catchment's median jobs curve is closest to
the curve of all catchments together (scripts/access_curves.py's gpe800 area). The origin:
the most populated cell whose centre lies 350-450 m from it.

Journeys as Bundle.route_to (the map's hover): the departure minute whose time is the
median over the window, then that minute's RAPTOR paths; here one route_paths per minute
shared by every cell that uses it.

    uv run python scripts/journey_anatomy.py [--scenario gpe2031] [--station NAME]

Writes outputs/journey_anatomy/<scenario>/<station>/ (cells.csv, bands.csv, anatomy.png) and
results/access/journey-anatomy-<scenario>-<station>.json.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys

import numpy as np
import pandas as pd
from pyproj import Transformer

from idf_transit import allpairs, bundle, results, scenarios
from idf_transit.census import load_grid
from idf_transit.config import OUTPUTS
from idf_transit.journeys import PARTS, anatomy
from idf_transit.stats import weighted_medians

BANDS = [(0, 30), (30, 45), (45, 60), (60, 75), (75, 90), (90, 120)]


def typical_station(scenario: str, g, c: np.ndarray) -> tuple[str, float, float, list]:
    """The GPE station whose catchment's median jobs curve is closest (RMS, 20-90 min) to all catchments'."""
    pop = g["pop"].to_numpy(float)[c]
    gpe = [f for f in scenarios.lines_geojson("gpe2031")["features"] if f["properties"]["kind"] == "station"]
    to = Transformer.from_crs(4326, g.crs, always_xy=True)
    xy = np.array([to.transform(*f["geometry"]["coordinates"]) for f in gpe])
    cen = g.geometry.centroid.to_numpy()[c]
    cx, cy = np.array([p.x for p in cen]), np.array([p.y for p in cen])
    d2 = (cx[:, None] - xy[:, 0]) ** 2 + (cy[:, None] - xy[:, 1]) ** 2
    folder = allpairs.path_for(allpairs.settings(scenario=scenario))
    M = json.loads((folder / "settings.json").read_text())["max_minutes"]
    reach = np.memmap(folder / "reach.f32", np.float32, "r", shape=(len(c), 2, M))
    near = (d2 <= 800 ** 2) & (pop > 0)[:, None]
    allm = np.flatnonzero(near.any(axis=1))
    ref = weighted_medians(np.asarray(reach[allm, 1, :], float), pop[allm])
    rows = []
    for k, f in enumerate(gpe):
        m = np.flatnonzero(near[:, k])
        if pop[m].sum() < 2000:
            continue
        curve = weighted_medians(np.asarray(reach[m, 1, :], float), pop[m])
        rms = float(np.sqrt(np.mean((curve[19:90] - ref[19:90]) ** 2)))
        rows.append((rms, f["properties"]["name"], f["properties"]["lines"], k))
    rows.sort()
    rms, name, lines, k = rows[0]
    return name, *gpe[k]["geometry"]["coordinates"][::-1], rows[:5]


def origin_near(g, lat: float, lon: float) -> tuple[int, float, float, float]:
    """The most populated cell centred 350-450 m from the point: (cell, lat, lon, distance m)."""
    to = Transformer.from_crs(4326, g.crs, always_xy=True)
    x, y = to.transform(lon, lat)
    cen = g.geometry.centroid
    d = np.hypot(cen.x.to_numpy() - x, cen.y.to_numpy() - y)
    ring = np.flatnonzero((d >= 350) & (d <= 450))
    k = int(ring[np.argmax(g["pop"].to_numpy()[ring])])
    ll = g.to_crs(4326).geometry.iloc[k].centroid
    return k, ll.y, ll.x, float(d[k])


GROUPS = {  # stacked in this order, left to right: what every trip pays first, then the ride
    "Walk to the station": (["access walk"], "#9e9e9e"),
    "First wait": (["first wait"], "#c8c8c8"),
    "RER, Transilien": (["RER", "Transilien"], "#257de0"),
    "Metro": (["metro"], "#00b894"),
    "GPE": (["GPE"], "#f47230"),
    "Bus, tram": (["bus", "tram", "other"], "#f2a600"),
    "Transfers (walk + wait)": (["transfers (walk + wait)"], "#6a4ce2"),
    "Walk from the last stop": (["egress walk"], "#7a7a7a"),
}


def plot(bands: pd.DataFrame, station: str, dist: float, path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    b = bands[(bands.weight == "jobs") & (bands.band != "over 120")].iloc[::-1]
    fig, ax = plt.subplots(figsize=(12, 5.2))
    left = np.zeros(len(b))
    for label, (parts, colour) in GROUPS.items():
        v = b[parts].sum(axis=1).to_numpy()
        ax.barh(b.band, v, left=left, color=colour, label=label, edgecolor="white", linewidth=1.5, height=0.7)
        for y, (x0, w) in enumerate(zip(left, v)):
            if w >= 3:
                ax.text(x0 + w / 2, y, f"{w:.0f}", ha="center", va="center", fontsize=9,
                        color="white" if colour not in ("#c8c8c8", "#f2a600") else "#222")
        left += v
    for y, (tot, n) in enumerate(zip(left, b.total)):
        ax.text(tot + 1, y, f"{tot:.0f} min · {n / 1e3:,.0f}k jobs", va="center", fontsize=9)
    ax.set_yticks(range(len(b)), [f"{x} min" for x in b.band])
    ax.set_ylabel("jobs whose median travel time is")
    ax.set_xlabel("minutes, average over the band's jobs (weighted)")
    ax.set_xlim(0, left.max() + 22)
    ax.spines[["top", "right"]].set_visible(False)
    ax.legend(ncol=4, frameon=False, fontsize=9, loc="upper center", bbox_to_anchor=(0.5, -0.14))
    ax.set_title(f"Where the time goes: trips from {dist:.0f} m from {station} (GPE complete, 08:00-09:00, median)",
                 fontsize=11)
    fig.tight_layout()
    fig.savefig(path, dpi=150)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", default="gpe2031")
    ap.add_argument("--station", help="a GPE station name instead of the typical one")
    a = ap.parse_args()
    g = load_grid()
    c = allpairs.cells()
    if a.station:
        f = next(f for f in scenarios.lines_geojson("gpe2031")["features"]
                 if f["properties"]["kind"] == "station" and f["properties"]["name"] == a.station)
        name, slat, slon, top = a.station, *f["geometry"]["coordinates"][::-1], []
    else:
        name, slat, slon, top = typical_station(a.scenario, g, c)
    cell, lat, lon, dist = origin_near(g, slat, slon)
    print(f"station {name} ({slat:.5f}, {slon:.5f}); origin cell {cell} at {dist:.0f} m ({lat:.5f}, {lon:.5f}), "
          f"{g['pop'].iloc[cell]:.0f} residents")
    for r in top:
        print(f"  candidate {r[1]} (L{r[2]}): RMS {r[0] / 1e3:.0f}k jobs")
    b = bundle.load(a.scenario)
    s = json.loads((allpairs.path_for(allpairs.settings(scenario=a.scenario)) / "settings.json").read_text())
    departure = dt.datetime.fromisoformat(s["departure"])
    df = anatomy(b, lat, lon, departure, c)
    df["pop"] = g["pop"].to_numpy(float)[df.cell]
    df["jobs"] = g["jobs"].to_numpy(float)[df.cell]
    slug = "".join(ch if ch.isalnum() else "-" for ch in name.lower()).strip("-")
    out = OUTPUTS / "journey_anatomy" / a.scenario / slug
    out.mkdir(parents=True, exist_ok=True)
    df.to_csv(out / "cells.csv", index=False)
    rows = []
    for lo, hi in BANDS + [(120, None)]:
        m = (df.minutes.isna()) if hi is None else (df.minutes > lo) & (df.minutes <= hi)
        for w in ("jobs", "pop"):
            wt = df.loc[m, w]
            if wt.sum() <= 0:
                continue
            r = {"band": f"{lo}-{hi}" if hi else "over 120", "weight": w, "total": round(wt.sum())}
            if hi is not None:
                r["walk_only_share"] = round(float(wt[df.loc[m, "rides"] == 0].sum() / wt.sum()), 3)
                for p in PARTS + ["rides", "minutes"]:
                    r[p] = round(float((df.loc[m, p] * wt).sum() / wt.sum()), 1)
            rows.append(r)
    bands = pd.DataFrame(rows)
    bands.to_csv(out / "bands.csv", index=False)
    plot(bands, name, dist, out / "anatomy.png")
    print(bands.to_string(index=False))
    results.record(f"access/journey-anatomy-{a.scenario}-{slug}",
                   {"station": name, "origin": [round(lat, 5), round(lon, 5)], "distance_m": round(dist)},
                   tables={"bands": bands}, scenario=a.scenario)
    return 0


if __name__ == "__main__":
    sys.exit(main())
