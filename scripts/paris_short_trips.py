"""How Parisians reach what lies under 20 minutes: on foot, or by which mode.

For a random sample of populated Paris cells (origins), each destination cell reached in
under ``--minutes`` (median over 08:00-09:00) is classed by its median journey (as the map's
hover, Bundle.route_to): walk only, or by the mode with the most minutes in vehicles
(metro, RER, Transilien, tram, bus, GPE). Residents and jobs of those destinations are
summed per class, then averaged over origins weighted by their residents.

    uv run python scripts/paris_short_trips.py [--scenario current] [--minutes 20] [--sample 400]

Writes results/access/paris-short-trips-<scenario>.json.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time

import numpy as np
import pandas as pd

from idf_transit import allpairs, bundle, results
from idf_transit.census import load_grid
from idf_transit.journeys import MODES, anatomy
RADIUS_M = 8000  # destinations considered: 20 min at the fastest RER (~65 km/h) after the walks stays inside
WORKERS = 6  # processes, each with its own copy of the network (~1 GB)

_w: dict = {}


def _init(scenario: str, minutes: int) -> None:
    """A worker: the network, the grid and the journey breakdown, loaded once."""
    g = load_grid()
    cen = g.geometry.centroid
    ll = cen.to_crs(4326)
    s = json.loads((allpairs.path_for(allpairs.settings(scenario=scenario)) / "settings.json").read_text())
    _w.update(b=bundle.load(scenario), c=allpairs.cells(), minutes=minutes,
              cx=cen.x.to_numpy(), cy=cen.y.to_numpy(), lat=ll.y.to_numpy(), lon=ll.x.to_numpy(),
              pop=g["pop"].to_numpy(float), jobs=g["jobs"].to_numpy(float),
              departure=dt.datetime.fromisoformat(s["departure"]))


def _one(o: int) -> dict:
    w = _w
    c = w["c"]
    near = c[np.hypot(w["cx"][c] - w["cx"][o], w["cy"][c] - w["cy"][o]) < RADIUS_M]
    df = anatomy(w["b"], w["lat"][o], w["lon"][o], w["departure"], near, max_minutes=w["minutes"])
    df = df[df.minutes.notna() & (df.minutes < w["minutes"])]
    k = classify(df)
    row = {"origin": int(o), "weight": w["pop"][o]}
    for name, arr in (("residents", w["pop"]), ("jobs", w["jobs"])):
        v = arr[df.cell.to_numpy()]
        for cl in ["walk only", *MODES]:
            row[f"{name}|{cl}"] = float(v[(k == cl).to_numpy()].sum())
    return row


def classify(df: pd.DataFrame) -> pd.Series:
    ride = df[MODES]
    main = ride.idxmax(axis=1)
    return main.where(df.rides > 0, "walk only")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", default="current")
    ap.add_argument("--minutes", type=int, default=20)
    ap.add_argument("--sample", type=int, default=400)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--workers", type=int, default=WORKERS)
    a = ap.parse_args()
    from concurrent.futures import ProcessPoolExecutor

    g = load_grid()
    c = allpairs.cells()
    pop = g["pop"].to_numpy(float)
    dep = g["departement"].astype(str).to_numpy()
    paris = c[(dep[c] == "75") & (pop[c] > 0)]
    origins = np.random.default_rng(a.seed).choice(paris, size=min(a.sample, len(paris)), replace=False)
    classes = ["walk only", *MODES]
    rows, t0 = [], time.perf_counter()
    with ProcessPoolExecutor(a.workers, initializer=_init, initargs=(a.scenario, a.minutes)) as ex:
        for i, row in enumerate(ex.map(_one, origins.tolist(), chunksize=4)):
            rows.append(row)
            if (i + 1) % 50 == 0:
                print(f"{i + 1}/{len(origins)} origins, {time.perf_counter() - t0:.0f} s", flush=True)
    d = pd.DataFrame(rows)
    wt = d.weight / d.weight.sum()
    head, table = {"origins": len(d), "minutes": a.minutes, "scenario": a.scenario}, []
    for w in ("residents", "jobs"):
        tot = sum((d[f"{w}|{cl}"] * wt).sum() for cl in classes)
        head[f"{w}_reached_mean"] = round(tot)
        for cl in classes:
            v = (d[f"{w}|{cl}"] * wt).sum()
            table.append({"what": w, "class": cl, "mean_reached": round(v), "share": round(v / tot, 3)})
    t = pd.DataFrame(table)
    print(t.to_string(index=False))
    print(results.record(f"access/paris-short-trips-{a.scenario}", head, tables={"by_class": t}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
