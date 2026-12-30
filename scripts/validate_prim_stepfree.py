"""Pathological cases against IDFM's journey planner (PRIM), the reference.

    uv run python scripts/validate_prim_stepfree.py [--dry-run] [--date YYYY-MM-DD]

50 origin-destination pairs, each queried twice (standard and Navitia's
``wheelchair=true``): 100 PRIM requests at most, cached (data/cache/prim/).
Departure 08:00 on the networks' day (--date: PRIM answers only on current
timetables; first taken on Tue 2026-12-08, again on Tue 2027-01-05 after the
GTFS update); the local times are computed for that exact minute (1-minute window) from the bundles of ``current`` (everyone) and
``current-stepfree``. Pairs, chosen to break the model:

- A (15): the step-free network is faster than everyone's (impossible in
  reality: the anomaly of ticket #7), from Nation, Créteil and Saint-Denis;
- B (10): cells that get faster for everyone once the steps are removed from
  the streets (hybrid network, ``--hybrid``): everyone's time may be too slow;
- C (25): origins at the step-free stations of the partly accessible metro
  lines 4, 12, 11 (and fully accessible 14), round-robin, 3 stations each,
  destinations with a large step-free loss, i.e. metro <-> bus transfers
  (lines 4 and 12 have no stop flagged accessible: none drawn);
- D (7): the extension stations of lines 4 and 12, built with lifts but
  flagged not accessible by IDFM: does IDFM's own planner route wheelchair
  users from them? Destinations reached within 40 min for everyone.

The pairs are frozen in outputs/validation/prim_stepfree_pairs.csv (delete to
redraw). Writes outputs/validation/prim_stepfree.csv.

Baseline (2026-12-07, step-free streets = OSM without steps), local - PRIM, median
(mean absolute): everyone A +0.3 (5.3), B -1.5 (6.1), C -0.7 (4.1), D +0.4 (2.1);
step-free A -8.9 (12.7), B -9.1 (12.5), C -12.0 (26.4), D -2.3 (2.7). Step-free
faster than everyone: local 25 of the 25 A and B pairs, PRIM none.
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

from idf_transit import bundle, prim, settings
from idf_transit.census import load_grid
from idf_transit.config import OUTPUTS, SOURCES
from idf_transit.isochrones import grid_destinations

DEPARTURE = dt.datetime(2026, 12, 8, 8, 0)  # main() sets it from --date (default: the networks' day)
OUT = OUTPUTS / "validation"
PAIRS = OUT / "prim_stepfree_pairs.csv"
ORIGINS = {"Nation": (48.8483, 2.3958), "Créteil": (48.79, 2.455), "Saint-Denis": (48.936, 2.358)}
PARTIAL_METRO = ("4", "11", "12", "14")
EXTENSIONS = {"Bagneux - Lucie Aubrac": 2, "Barbara": 1, "Mairie de Montrouge": 1, "Mairie d'Aubervilliers": 2,
              "Aimé Césaire": 1}  # lines 4 and 12, opened 2013-2022: pairs from each
WALK_ONLY_MAX = 30


def _one_minute(b: bundle.Bundle) -> bundle.Bundle:
    b.s = dict(b.s, window_min=1)
    b._gpu = False
    return b


def _spread(cells: np.ndarray, x: np.ndarray, y: np.ndarray, n: int, min_m: float = 1500) -> list[int]:
    """Up to n cells in the given order, at least min_m apart."""
    out = []
    for c in cells:
        if all(np.hypot(x[c] - x[o], y[c] - y[o]) >= min_m for o in out):
            out.append(int(c))
        if len(out) == n:
            break
    return out


def accessible_partial_metro_stations() -> pd.DataFrame:
    """Step-free stops (wheelchair_boarding 1) served by metro lines 4, 11, 12, 14."""
    z = zipfile.ZipFile(SOURCES["gtfs"].path)
    rd = lambda n, **k: pd.read_csv(z.open(n), dtype=str, keep_default_na=False, **k)
    routes = rd("routes.txt")
    routes = routes[(routes.route_type == "1") & routes.route_short_name.isin(PARTIAL_METRO)]
    trips = rd("trips.txt", usecols=["route_id", "trip_id"]).merge(routes[["route_id", "route_short_name"]])
    tid = set(trips.trip_id)
    served = pd.concat(c[c.trip_id.isin(tid)] for c in rd("stop_times.txt", usecols=["trip_id", "stop_id"],
                                                         chunksize=3_000_000))
    served = served.merge(trips[["trip_id", "route_short_name"]]).drop_duplicates(["stop_id", "route_short_name"])
    stops = rd("stops.txt").set_index("stop_id")
    s = served.join(stops[["stop_name", "stop_lat", "stop_lon", "wheelchair_boarding"]], on="stop_id")
    return s[s.wheelchair_boarding == "1"].drop_duplicates("stop_name")


def choose(hybrid: Path | None) -> pd.DataFrame:
    settings.activate("current")
    pts = grid_destinations()
    lat, lon = pts.geometry.y.to_numpy(), pts.geometry.x.to_numpy()
    g = load_grid()
    pop = g["pop"].to_numpy(float)
    cx, cy = g.geometry.centroid.x.to_numpy(), g.geometry.centroid.y.to_numpy()
    ev, sf = _one_minute(bundle.load("current")), _one_minute(bundle.load("current-stepfree"))
    hy = _one_minute(bundle.Bundle(hybrid)) if hybrid else None
    rows = []

    def add(group, oname, o, dcell):
        rows.append(dict(group=group, origin=oname, o_lat=o[0], o_lon=o[1], d_cell=dcell,
                         d_lat=lat[dcell], d_lon=lon[dcell]))

    for oname, o in ORIGINS.items():
        e, s = ev.travel_times(*o, DEPARTURE), sf.travel_times(*o, DEPARTURE)
        gain = np.where((pop > 0) & ~np.isnan(e) & ~np.isnan(s), e - s, -np.inf)
        for c in _spread(np.argsort(-gain)[:2000], cx, cy, 5):
            if gain[c] > 0:
                add("A step-free faster", oname, o, c)
        if hy is not None and oname != "Saint-Denis":
            h = hy.travel_times(*o, DEPARTURE)
            gain = np.where((pop > 0) & ~np.isnan(e) & ~np.isnan(h), e - h, -np.inf)
            for c in _spread(np.argsort(-gain)[:2000], cx, cy, 5):
                if gain[c] > 0:
                    add("B everyone faster without steps", oname, o, c)
    st = accessible_partial_metro_stations().sample(frac=1, random_state=7)
    # round-robin over the lines, the partly accessible ones first (14 is fully accessible), 3 stations each
    order = [r for k in range(3) for line in ("4", "12", "11", "14")
             for r in list(st[st.route_short_name == line].itertuples())[k:k + 1]]
    n_c = 0
    for r in order:
        o = (float(r.stop_lat), float(r.stop_lon))
        e, s = ev.travel_times(*o, DEPARTURE), sf.travel_times(*o, DEPARTURE)
        loss = np.where((pop > 0) & (e < 60) & (s < 120), s - e, -np.inf)  # reachable step-free, much slower
        for c in _spread(np.argsort(-loss)[:3000], cx, cy, 3, 3000):
            if loss[c] >= 15 and n_c < 25:
                add(f"C metro {r.route_short_name} step-free station", r.stop_name, o, c)
                n_c += 1
        if n_c >= 25:
            break
    stops = pd.read_csv(zipfile.ZipFile(SOURCES["gtfs"].path).open("stops.txt"), dtype=str, keep_default_na=False)
    for name, n in EXTENSIONS.items():
        r = stops[(stops.stop_name == name) & (stops.location_type.isin(["0", ""]))].iloc[0]
        o = (float(r.stop_lat), float(r.stop_lon))
        e, s = ev.travel_times(*o, DEPARTURE), sf.travel_times(*o, DEPARTURE)
        loss = np.where((pop > 0) & (e < 40) & (s < 120), s - e, -np.inf)
        for c in _spread(np.argsort(-loss)[:3000], cx, cy, n, 3000):
            add("D metro 4/12 extension (flagged not accessible)", name, o, c)
    df = pd.DataFrame(rows)
    OUT.mkdir(parents=True, exist_ok=True)
    df.to_csv(PAIRS, index=False)
    return df


def local_times(df: pd.DataFrame) -> pd.DataFrame:
    settings.activate("current")
    nets = {"everyone": _one_minute(bundle.load("current")), "stepfree": _one_minute(bundle.load("current-stepfree"))}
    for k, b in nets.items():
        cache = {}
        vals = []
        for r in df.itertuples():
            key = (r.o_lat, r.o_lon)
            if key not in cache:
                cache[key] = b.travel_times(r.o_lat, r.o_lon, DEPARTURE)
            vals.append(float(cache[key][r.d_cell]))
        df[f"local_{k}"] = vals
    return df


def group_summary(df: pd.DataFrame) -> list[dict]:
    """Per group and network: local - PRIM (median, mean absolute), and the step-free loss."""
    out = []
    for g, d in df.groupby(df.group.str[0]):
        for k in ("everyone", "stepfree"):
            err = d[f"local_{k}"] - d[f"prim_{k}"]
            out.append({"group": g, "network": k, "pairs": len(d), "median": err.median(), "mean_abs": err.abs().mean(),
                        "local_slower_10": int((err > 10).sum()), "local_faster_10": int((err < -10).sum()),
                        "prim_no_answer": int(d[f"prim_{k}"].isna().sum())})
        out.append({"group": g, "network": "loss", "pairs": len(d),
                    "local_median": (d.local_stepfree - d.local_everyone).median(),
                    "prim_median": (d.prim_stepfree - d.prim_everyone).median(),
                    "stepfree_faster_local": int((d.local_stepfree < d.local_everyone).sum())})
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="count the uncached PRIM queries and stop")
    ap.add_argument("--hybrid", type=Path, help="bundle with step-free streets and the full feed (group B)")
    ap.add_argument("--date", help="YYYY-MM-DD, a day of the networks' timetable (default: their day)")
    a = ap.parse_args()
    global DEPARTURE
    day = dt.date.fromisoformat(a.date) if a.date else bundle.load("current").day
    DEPARTURE = dt.datetime.combine(day, dt.time(8, 0))
    df = pd.read_csv(PAIRS) if PAIRS.exists() else choose(a.hybrid)
    queries = [(r, w) for r in df.itertuples() for w in (False, True)]
    todo = sum(not prim.is_cached((r.o_lat, r.o_lon), (r.d_lat, r.d_lon), DEPARTURE, w) for r, w in queries)
    print(f"{len(df)} pairs ({df.group.str[0].value_counts().to_dict()}), {len(queries)} queries, {todo} not cached")
    if a.dry_run:
        return 0
    if len(queries) > 100:
        sys.exit("more than 100 queries: the budget is 100")
    key = prim.api_key()
    df = local_times(df)
    for w, col in ((False, "prim_everyone"), (True, "prim_stepfree")):
        best = []
        for r in df.itertuples():
            resp = prim.journeys(key, (r.o_lat, r.o_lon), (r.d_lat, r.d_lon), DEPARTURE, wheelchair=w)
            best.append(prim.best_journey(resp, DEPARTURE, max_walk_only_min=WALK_ONLY_MAX) or {})
        df[col] = [b.get("minutes", np.nan) for b in best]
        df[col + "_route"] = [b.get("route", "") for b in best]
        df[col + "_transfers"] = [b.get("transfers", np.nan) for b in best]
        df[col + "_walk"] = [b.get("walk_min", np.nan) for b in best]
    df.to_csv(OUT / "prim_stepfree.csv", index=False)
    from idf_transit import results

    summary = group_summary(df)
    results.record("stepfree/prim_check", {f"{r['group']}_{r['network']}_median": r["median"] for r in summary
                                           if "median" in r},
                   tables={"groups": summary, "pairs": df[[c for c in df.columns if not c.endswith("_walk")]]})
    for g, d in df.groupby(df.group.str[0]):
        print(f"--- group {g} ({len(d)} pairs)")
        for k in ("everyone", "stepfree"):
            err = d[f"local_{k}"] - d[f"prim_{k}"]
            print(f"  {k:9s}: local - PRIM median {err.median():+.1f} min, mean |err| {err.abs().mean():.1f}, "
                  f"local slower by >10 min: {int((err > 10).sum())}, faster by >10: {int((err < -10).sum())}, "
                  f"PRIM no answer: {int(d[f'prim_{k}'].isna().sum())}")
        lp, pp = d.local_stepfree - d.local_everyone, d.prim_stepfree - d.prim_everyone
        print(f"  step-free loss: local median {lp.median():+.1f}, PRIM median {pp.median():+.1f}; "
              f"step-free faster than everyone: local {int((lp < 0).sum())}, PRIM {int((pp < 0).sum())}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
