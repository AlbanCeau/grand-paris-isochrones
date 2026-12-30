"""Is the 30-minute cap on every walk still necessary? What it changes and what it costs (ticket #85).

    export IDF_RAPTOR_THREADS=4 IDF_DEVICE=cpu
    uv run --no-sync python scripts/walking_cap.py check                          # the cap at 30 equals the stored network's answer
    uv run --no-sync python scripts/walking_cap.py clicks --where people [--record]   # what other caps change, by kind of walk
    uv run --no-sync python scripts/walking_cap.py journeys --where people [--record] # the journeys behind the changes
    uv run --no-sync python scripts/walking_cap.py tables --metres 2400            # R5's 2 km and 1 km raised: the tables, once
    uv run --no-sync python scripts/walking_cap.py clicks --where people --metres 2400 [--record]
    uv run --no-sync python scripts/walking_cap.py matrix [--record]              # a matrix's pairs, a sample
    uv run --no-sync python scripts/walking_cap.py backward [--record]            # the backward pass without a cap: covered, exact?
    uv run --no-sync python scripts/walking_cap.py city [--record]                # the one-hour city's pairs, a sample of rows
    uv run --no-sync python scripts/walking_cap.py costs [--record]               # a click, a matrix's stages, the streets walked
    uv run --no-sync python scripts/walking_cap.py web --site <a copy of outputs/web> [--record]   # the browser's engine under Node
    uv run --no-sync python scripts/walking_cap.py fill [--record]                # the page's fill against the engine

``--where``: people (cells drawn by residents), edges (the same, over 40 km from Notre-Dame), few_buses (at most 4 trips from
08:00 to 09:00 at the stops within 1 km of the cell), evening (22:30) and night (01:00) (people's cells). ``--scenario``:
current, gpe2031, their step-free versions. No Java, nothing written in data/: the network is the stored one, read under a
folder in outputs/walking_cap/ whose settings.json says 120 minutes. The stored tables are not cut by the cap when they are
written, only when they are loaded (pruning) and at the query, so each kind of walk gets its own limit here:

- first: from the click to the first stop. all_the_way: without transit. change: between two stops. last: from the last stop
  to the cell, with its station's exit. R5's tables stop ``last`` at 2 km and ``change`` at 1 km when a network is built:
  ``tables`` builds them longer.
- "no cap" is 120 minutes, a whole trip's limit.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "outputs" / "walking_cap"
SEED = 85
FAR = 255  # not reached within the trip limit, as a byte
NOTRE_DAME = (48.853, 2.3499)
CAPS = (30, 45, 60, 120)
KINDS = ("first", "all_the_way", "change", "last")
# name: minutes allowed to each kind of walk
CASES = {"30": (30,) * 4, "45": (45,) * 4, "60": (60,) * 4, "none": (120,) * 4,
         "first none": (120, 30, 30, 30), "all_the_way none": (30, 120, 30, 30), "change none": (30, 30, 120, 30),
         "last none": (30, 30, 30, 120), "all_the_way 60": (30, 60, 30, 30)}
FILLED = {"no_cap": "none", "all_60": "60", "all_the_way_60": "all_the_way 60"}  # the page's figures, by case
HOURS = {"evening": "22:30", "night": "01:00"}


class Net:
    """A stored network whose tables keep every walk they hold, whatever its length, and its queries by cap."""

    def __init__(self, scenario: str):
        import numpy as np

        from idf_transit import bundle, settings
        from idf_transit.census import load_grid

        settings.activate(scenario)
        stored = bundle.path_for(scenario)
        wide = OUT / f"{stored.name}-120"
        if not (wide / "settings.json").exists():
            wide.mkdir(parents=True, exist_ok=True)
            for f in stored.iterdir():
                if f.is_dir() and not (wide / f.name).exists():
                    (wide / f.name).symlink_to(f)
            s = json.loads((stored / "settings.json").read_text())
            assert s["max_walk_min"] == 30, s["max_walk_min"]
            (wide / "settings.json").write_text(json.dumps(s | {"max_walk_min": 120}, indent=1))
        self.scenario, self.stored, self.b = scenario, stored, bundle.Bundle(wide)
        g = load_grid()
        self.pop, self.jobs = g["pop"].to_numpy(float), g["jobs"].to_numpy(float)
        c = g.geometry.to_crs(2154).centroid.to_crs(4326)
        self.lat, self.lon = c.y.to_numpy(), c.x.to_numpy()
        self.weights = np.stack([self.pop, self.jobs])
        self.queries = {m: self.query(m) for m in CAPS}

    def query(self, minutes: int, grid=None):
        """The bundle's walk and search (query.rs) with this cap on all its walks."""
        import idf_raptor
        import numpy as np

        b, s = self.b, self.b.s
        return idf_raptor.Query(
            b.snapper, b.walk, grid or b.grid, np.asarray(b.stop_vertex, np.int32), np.asarray(b.stop, np.int32),
            walk_speed_mode=s["walk_speed_mode"], walk_mm=b.walk_mm, off_mm=b.off_mm, max_walk_min=minutes,
            max_trip_min=s["max_trip_min"], max_rides=s["max_rides"], window_min=s["window_min"],
            percentiles=list(s["percentiles"]), board_wait_sec=s["board_wait_sec"], entrances=b.entrances,
            pathways=tuple(np.asarray(a, t) for a, t in zip(b.pathways, (np.int32, np.int32, np.int64, np.int32))))

    def times(self, departure, stops, secs, change_min: int, transit=None):
        """Seconds to every stop, per departure minute, with this cap on the changes."""
        import numpy as np

        from idf_transit.config import UNREACHED

        t = transit or self.b.transit(departure.date())
        if not len(stops):
            return np.full((self.b.s["window_min"], t.n_stops), UNREACHED, np.int32)
        return t.route(stops, secs, **(self.b._request(departure) | {"max_walk_time_minutes": change_min}))

    def minutes(self, stop_times, direct, last_min: int, grid=None):
        """Whole minutes to every cell, as bytes."""
        import numpy as np

        s = self.b.s
        m = (grid or self.b.grid).propagate(stop_times, direct, speed_mm_per_s=self.b.walk_mm, egress_limit_s=last_min * 60,
                                            max_travel_time_s=s["max_trip_min"] * 60, percentiles=s["percentiles"])[0]
        return np.where(m >= s["max_trip_min"], FAR, m).astype(np.uint8)

    def click(self, cell: int, departure, cases: dict, by_cell: bool = False) -> dict:
        """Minutes to every cell from the centre of ``cell``, for each case. ``by_cell``: as a matrix's row, the first walk
        being the cell's row of the stop table (Bundle.matrix_rows)."""
        import numpy as np

        acc = {c: self.queries[c].access(float(self.lat[cell]), float(self.lon[cell]))
               for c in {m for case in cases.values() for m in case[:2]}}
        if acc[30] is None:
            return {}
        if by_cell:
            off, st, sec = self.b.cell_access(np.array([cell]))
        times, out = {}, {}
        for name, (first, direct, change, last) in cases.items():
            if (first, change) not in times:
                a = (st[sec < first * 60], sec[sec < first * 60]) if by_cell else acc[first]
                times[first, change] = self.times(departure, a[0], a[1], change)
            out[name] = self.minutes(times[first, change], acc[direct][2], last)
        return out


def origins(net: Net, where: str, n: int):
    """``n`` cells drawn by residents, with replacement."""
    import numpy as np

    rng, pop = np.random.default_rng(SEED), net.pop.copy()
    if where == "edges":
        km = np.hypot((net.lat - NOTRE_DAME[0]) * 111.2, (net.lon - NOTRE_DAME[1]) * 73.2)
        pop[km <= 40] = 0
    if where != "few_buses":
        return rng.choice(len(pop), n, p=pop / pop.sum())
    drawn = rng.choice(len(pop), 40 * n, p=pop / pop.sum())
    return drawn[trips_near(net, drawn) <= 4][:n]


def trips_near(net: Net, cells, metres: int = 1000):
    """Trips leaving from 08:00 to 09:00 any stop within ``metres`` of each cell (its row of the stop table)."""
    import numpy as np
    from scipy.sparse import csr_matrix

    b, t = net.b, net.b.timetable(net.b.day)
    rows, cols = [], []
    po, first = t["pattern_offsets"], np.r_[0, np.cumsum(t["n_trips"])]
    for p in np.flatnonzero(t["running"]):
        k, n = po[p + 1] - po[p], t["n_trips"][p]
        a = t["time_offsets"][p]
        d = np.asarray(t["departures"][a:a + n * k]).reshape(n, k)
        trip, at = np.nonzero((d >= 8 * 3600) & (d < 9 * 3600) & (t["pickup"][po[p]:po[p + 1]] > 0))
        rows.append(t["pattern_stops"][po[p]:po[p + 1]][at])
        cols.append(first[p] + trip)
    rows, cols = np.concatenate(rows), np.concatenate(cols)
    stop_trip = csr_matrix((np.ones(len(rows), np.int32), (rows, cols)), shape=(len(t["stop_pattern_offsets"]) - 1, first[-1]))
    off, stops, costs = b._cell_table()
    out = np.empty(len(cells), np.int64)
    for i, c in enumerate(cells):
        s = stops[off[c]:off[c + 1]][costs[off[c]:off[c + 1]] <= metres * 1000]
        out[i] = np.count_nonzero(np.asarray(stop_trip[s].sum(0))) if len(s) else 0
    return out


def compare(net: Net, m0, m1) -> dict:
    """What another cap changes for one origin, in residents (and jobs) of the region."""
    import numpy as np

    pop, total = net.pop, net.pop.sum()
    a, b = m0.astype(int), m1.astype(int)
    ch = a != b
    saved = np.where(a == FAR, 0, a - b)
    new = ch & (a == FAR)
    r = {"changed": pop[ch].sum() / total, "changed_jobs": net.jobs[ch].sum() / net.jobs.sum(), "cells": int(ch.sum()),
         "later": float(pop[b > a].sum()), "new": pop[new].sum() / total, "saved_min": float((pop * saved)[ch & ~new].sum() / total)}
    for k, (lo, hi) in {"under_5": (1, 5), "5_to_9": (5, 10), "10_or_more": (10, 999)}.items():
        r[k] = pop[ch & ~new & (saved >= lo) & (saved < hi)].sum() / total
    for t in (30, 45, 60, 90):
        r[f"residents_{t}"], r[f"residents_{t}_base"] = pop[b <= t].sum(), pop[a <= t].sum()
        r[f"jobs_{t}"], r[f"jobs_{t}_base"] = net.jobs[b <= t].sum(), net.jobs[a <= t].sum()
    r["reached"], r["reached_base"] = pop[b < FAR].sum(), pop[a < FAR].sum()
    return r


def summary(rows: list[dict]) -> dict:
    """Means over the origins of one case, with intervals from resampling them (95%)."""
    import numpy as np

    rng = np.random.default_rng(1)
    pick = rng.integers(0, len(rows), (2000, len(rows)))
    v = {k: np.array([r[k] for r in rows], float) for k in rows[0] if k not in ("origin", "case")}
    band = lambda x: [float(q) for q in np.percentile(x[pick].mean(1), [2.5, 97.5])]  # noqa: E731
    out = {"origins": len(rows), "changed_pct": 100 * v["changed"].mean(), "changed_pct_95": [100 * q for q in band(v["changed"])],
           "changed_pct_worst_5pct_of_origins": 100 * float(np.percentile(v["changed"], 95)),
           "origins_with_a_change_pct": 100 * float((v["changed"] > 0).mean()),
           "changed_jobs_pct": 100 * v["changed_jobs"].mean(), "newly_reached_pct": 100 * v["new"].mean(),
           "later_residents": v["later"].sum(), "mean_minutes_saved_per_resident": v["saved_min"].mean()}
    w = v["changed"].sum()
    for k in ("under_5", "5_to_9", "10_or_more", "new"):
        out[f"of_changes_{k}_pct"] = 100 * v[k].sum() / w if w else 0.0
    for t in (30, 45, 60, 90):
        d, base = v[f"residents_{t}"] - v[f"residents_{t}_base"], v[f"residents_{t}_base"]
        rel = 100 * d / np.maximum(base, 1)
        out[f"residents_{t}_pct"] = 100 * d.sum() / base.sum()
        out[f"jobs_{t}_pct"] = 100 * (v[f"jobs_{t}"] - v[f"jobs_{t}_base"]).sum() / v[f"jobs_{t}_base"].sum()
        if t == 60:
            boot = 100 * d[pick].sum(1) / base[pick].sum(1)
            out |= {"residents_60_pct_95": [float(q) for q in np.percentile(boot, [2.5, 97.5])],
                    "residents_60_pct_p95_of_origins": float(np.percentile(rel, 95)), "residents_60_pct_max": float(rel.max()),
                    "residents_60_mean_gain": d.mean()}
    out["reached_120_pct"] = 100 * (v["reached"] - v["reached_base"]).sum() / v["reached_base"].sum()
    return out


def departure_of(net: Net, where: str, hour: str | None):
    from idf_transit.bundle import departure

    return departure(net.b.day, hour or HOURS.get(where, "08:00"))


def long_tables(net: Net, metres: int) -> tuple:
    """``tables``' longer walks: (the cells' table, pruned, the timetable of the day)."""
    import idf_raptor
    import numpy as np

    b, f = net.b, OUT / f"{net.stored.name}-{metres}m"
    ld = lambda k: np.load(f / f"{k}.npy")  # noqa: E731
    link = [np.load(net.stored / "grid" / f"link{i}.npy") for i in range(6)]
    day = b.timetable(b.day) | {k: ld(k) for k in ("street_transfer_offsets", "street_transfers")}
    transit = idf_raptor.Transit(n_stops=b.s[f"n_stops_{b.day:%Y%m%d}"], **day)
    grid = idf_raptor.Egress.pruned_from(*link, ld("offsets"), ld("stops"), ld("costs"), [transit], walk_mm=b.walk_mm,
                                         limit_s=metres * 1000 // b.walk_mm + 1)
    return grid, transit


def clicks(a) -> tuple[dict, dict]:
    import numpy as np

    net = Net(a.scenario)
    dep = departure_of(net, a.where, a.hour)
    cells = origins(net, a.where, a.origins)
    long = long_tables(net, a.metres) if a.metres else None

    def one(i: int):
        cell = int(cells[i])
        got = net.click(cell, dep, {k: CASES[k] for k in ("30",)} if long else CASES)
        if not got:
            return None
        if long:  # the 30-minute cap everywhere, R5's 2 km and 1 km raised
            acc = net.queries[30].access(float(net.lat[cell]), float(net.lon[cell]))
            plain, longer = net.times(dep, acc[0], acc[1], 30), net.times(dep, acc[0], acc[1], 30, long[1])
            cap = a.metres * 1000 // net.b.walk_mm // 60  # 2.4 km: 30 min
            got["last"] = net.minutes(plain, acc[2], cap, long[0])
            got["change"] = net.minutes(longer, acc[2], 30)
            got["last and change"] = net.minutes(longer, acc[2], cap, long[0])
        rows = {k: compare(net, got["30"], m) | {"origin": cell} for k, m in got.items() if k != "30"}
        if long:
            return rows, None
        # a few changed cells, drawn by residents, for ``journeys``
        w = np.where(got["30"] != got["none"], net.pop, 0)
        rng = np.random.default_rng([SEED, i])
        pick = rng.choice(len(w), 4, p=w / w.sum()) if w.sum() else []
        return rows, [(cell, int(c), int(got["30"][c]), int(got["none"][c]), w.sum() / 4) for c in pick]

    t = time.perf_counter()
    with ThreadPoolExecutor(a.threads) as pool:
        done = [r for r in pool.map(one, range(len(cells))) if r]
    took = time.perf_counter() - t
    table = [{"case": k} | summary([r[0][k] for r in done]) for k in done[0][0]]
    OUT.mkdir(parents=True, exist_ok=True)
    if not long:
        np.save(OUT / f"pairs-{a.scenario}-{a.where}.npy", np.array([p for r in done for p in r[1]], float))
    for r in table:
        print(f"{r['case']:18s} changed {r['changed_pct']:.3f}% [{r['changed_pct_95'][0]:.3f} {r['changed_pct_95'][1]:.3f}] "
              f"p95 {r['changed_pct_worst_5pct_of_origins']:.2f}%  60 min {r['residents_60_pct']:+.4f}% (p95 {r['residents_60_pct_p95_of_origins']:.3f} "
              f"max {r['residents_60_pct_max']:.2f})  of changes <5 {r['of_changes_under_5_pct']:.0f} 5-9 {r['of_changes_5_to_9_pct']:.0f} "
              f"10+ {r['of_changes_10_or_more_pct']:.0f} new {r['of_changes_new_pct']:.0f}  later {r['later_residents']:.0f}")
    main_case = table[-1] if long else next(r for r in table if r["case"] == "none")
    head = {"where": a.where, "departure": f"{dep:%Y-%m-%d %H:%M}", "origins": len(done), "not_linked": len(cells) - len(done),
            "metres": a.metres, "seconds": took} | {k: main_case[k] for k in ("changed_pct", "changed_pct_95", "residents_60_pct",
                                                                             "residents_60_pct_p95_of_origins")}
    return head, {"cases": table}


def check(a) -> tuple[dict, dict]:
    """The cases at 30 against the stored network as it is, and R5's rule that a longer limit never slows anything."""
    import numpy as np

    from idf_transit import bundle

    net = Net(a.scenario)
    b = bundle.Bundle(net.stored)
    differ, n = {"click": 0, "matrix": 0}, 0
    cells = origins(net, "people", a.origins)
    for hour in ("08:00", "01:00"):
        dep = departure_of(net, "people", hour)
        for c in cells:
            got = net.click(int(c), dep, {"30": CASES["30"]})
            if not got:
                continue
            want = b.travel_times(float(net.lat[c]), float(net.lon[c]), dep, threads=1)
            differ["click"] += int((np.where(np.isnan(want), FAR, want).astype(np.uint8) != got["30"]).sum())
            row = net.click(int(c), dep, {"30": CASES["30"]}, by_cell=True)["30"]
            want = b.matrix_rows(np.array([c]), None, dep)[0]
            differ["matrix"] += int((np.where(np.isnan(want), FAR, want).astype(np.uint8) != row).sum())
            n += 1
    print(f"{n} origins, minutes that differ from the stored network's own answer: {differ}")
    return {"origins": n, "differ": differ}, {}


def journeys(a) -> tuple[dict, dict]:
    """The journeys behind ``clicks``' changes without a cap: their longest walk, and the capped journey they replace."""
    import numpy as np
    import pandas as pd
    import geopandas as gpd

    from idf_transit.census import load_communes, load_grid

    net = Net(a.scenario)
    dep = departure_of(net, a.where, a.hour)
    pairs = np.load(OUT / f"pairs-{a.scenario}-{a.where}.npy")
    com = load_communes()
    name_col = next(c for c in ("name", "nom", "libelle") if c in com.columns)
    pts = gpd.GeoDataFrame(geometry=load_grid().geometry.centroid).to_crs(com.crs)
    used = np.unique(pairs[:, :2].astype(int))
    place = gpd.sjoin(pts.iloc[used], com[[name_col, "geometry"]], predicate="within")[name_col]
    place = place[~place.index.duplicated()].to_dict()
    transit = net.b.transit(dep.date())
    fmt = lambda s: f"{int(s) // 3600:02d}:{int(s) // 60 % 60:02d}"  # noqa: E731

    def trip(cell: int, dest: int, cap: int):
        q = net.queries[cap]
        acc = q.access(float(net.lat[cell]), float(net.lon[cell]))
        st = net.times(dep, acc[0], acc[1], cap)
        m, dep_s, walk_only, _, legs, parts, egress_s, *_ = q.route_to(
            transit, acc[0], acc[1], int(acc[2][dest]), st, from_time=net.b._request(dep)["from_time"], cell=dest, parts=True)
        if m is None:
            return None
        if walk_only:
            return {"minutes": m, "first": 0.0, "all": m, "change": 0.0, "last": 0.0, "wait": 0.0, "rides": 0, "text": f"walk {m} min"}
        lines = net.b.lines()
        named = [json.loads(json.dumps(lines.leg(tuple(leg)))) for leg in legs]
        walks = [p[0] / 60 for p in parts]
        text = f"leave {fmt(dep_s)}" + "".join(
            f", walk {w:.0f} min to {x['from']}, wait {p[1] / 60:.0f}, {x['type']} {x['line']} to {x['to']} ({p[2] / 60:.0f} min)"
            for w, p, x in zip(walks, parts, named)) + f", walk {egress_s / 60:.0f} min"
        return {"minutes": m, "first": walks[0], "all": 0.0, "change": max(walks[1:], default=0.0), "last": egress_s / 60,
                "wait": sum(p[1] for p in parts) / 60, "rides": len(legs), "text": text}

    def one(p):
        cell, dest, m0, m1, w = int(p[0]), int(p[1]), int(p[2]), int(p[3]), p[4]
        old, new = trip(cell, dest, 30), trip(cell, dest, 120)
        km = float(np.hypot((net.lat[cell] - net.lat[dest]) * 111.2, (net.lon[cell] - net.lon[dest]) * 73.2))
        return {"from": place.get(cell, "?"), "to": place.get(dest, "?"), "from_cell": cell, "to_cell": dest, "km": km, "with_cap": m0,
                "without": m1, "weight": w, "first_walk": new["first"], "all_the_way": new["all"], "change_walk": new["change"],
                "last_walk": new["last"], "old_first_walk": old["first"] if old else None, "old_wait": old["wait"] if old else None,
                "old_rides": old["rides"] if old else None, "rides": new["rides"], "journey": new["text"],
                "with_the_cap": old["text"] if old else "not reached within 120 min"}

    with ThreadPoolExecutor(a.threads) as pool:
        d = pd.DataFrame(pool.map(one, pairs))
    d.to_parquet(OUT / f"journeys-{a.scenario}-{a.where}.parquet")
    w = d.weight / d.weight.sum()
    longest = d[["first_walk", "all_the_way", "change_walk", "last_walk"]].max(axis=1)
    kind = np.where(d.all_the_way > 0, "all the way", np.where(d.first_walk >= 30, "to the first stop", "under 30 min, by another way"))
    bands = pd.cut(longest, [0, 30, 35, 45, 60, 120], right=False, labels=["under 30", "30-35", "35-45", "45-60", "60 or more"])
    head = {"where": a.where, "departure": f"{dep:%Y-%m-%d %H:%M}", "journeys": len(d), "longest_walk_median_min": wmedian(longest, w),
            "saved_median_min": wmedian((d.with_cap - d.without)[d.with_cap < FAR], w[d.with_cap < FAR]),
            "minutes_median": wmedian(d.without, w)}
    tables = {"longest_walk_pct": [{"band": str(k), "pct": 100 * w[bands == k].sum()} for k in bands.cat.categories],
              "kind_pct": [{"kind": k, "pct": 100 * w[kind == k].sum()} for k in np.unique(kind)]}
    print(json.dumps(head | tables, indent=1, ensure_ascii=False, default=float))
    rng = np.random.default_rng(SEED)
    for i in rng.choice(len(d), min(a.show, len(d)), replace=False, p=w):
        r = d.iloc[i]
        print(f"\n{r['from']} -> {r['to']}, {r.km:.1f} km ({r.from_cell} {r.to_cell}): {r.with_cap if r.with_cap < FAR else '-'} -> {r.without} min\n"
              f"  without: {r.journey}\n  with:    {r.with_the_cap}")
    return head, tables


def wmedian(x, w) -> float:
    import numpy as np

    x, w = np.asarray(x, float), np.asarray(w, float)
    if not len(x):
        return float("nan")
    o = np.argsort(x)
    return float(x[o][np.searchsorted(np.cumsum(w[o]), w.sum() / 2)])


def tables(a) -> tuple[dict, dict]:
    """The cells' table and the changes built with ``--metres`` where R5 stops at 2 km and 1 km."""
    import idf_raptor
    import numpy as np

    from idf_transit import bundle, engine, fine, netbuild

    net = Net(a.scenario)
    b, f = net.b, OUT / f"{net.stored.name}-{a.metres}m"
    f.mkdir(parents=True, exist_ok=True)
    fine.EGRESS_LIMIT_MM, fine.ENVELOPE_M = a.metres * 1000, float(a.metres)
    t = time.perf_counter()
    e = bundle.cell_tables(b)
    cells_s = time.perf_counter() - t
    for k in ("offsets", "stops", "costs"):
        np.save(f / f"{k}.npy", np.ascontiguousarray(e[k]))
    tt = netbuild.timetable(Path(netbuild_feed(a.scenario)))
    pats, s = tt.patterns(), netbuild._linked(a.scenario)
    t = time.perf_counter()
    off, packed = idf_raptor.find_transfers(s["from"], s["to"], s["lengths_mm"], s["flags"], len(s["fixed_lats"]), s["stop_vertex"],
                                            pats["stop_pattern_offsets"], pats["stop_patterns"], a.metres * 1000)
    changes_s = time.perf_counter() - t
    got = engine.with_idfm_transfers({"street_transfer_offsets": off, "street_transfers": packed})
    for k in ("street_transfer_offsets", "street_transfers"):
        np.save(f / f"{k}.npy", np.ascontiguousarray(got[k]))
    stored = b.timetable(b.day)
    head = {"metres": a.metres, "cells_table_entries": len(e["stops"]), "stored_entries": len(np.load(net.stored / "grid" / "stops.npy")),
            "cells_table_s": cells_s, "changes": len(got["street_transfers"]) // 2, "stored_changes": len(stored["street_transfers"]) // 2,
            "changes_s": changes_s}
    print(json.dumps(head, indent=1))
    return head, {}


def netbuild_feed(scenario: str) -> str:
    from idf_transit.network import feed_file

    return str(feed_file(scenario))


def matrix(a) -> tuple[dict, dict]:
    """A matrix's rows (cells leave by their row of the stop table) for other caps, from cells drawn evenly, as a matrix holds
    them, to every cell with residents or jobs."""
    import numpy as np

    from idf_transit import allpairs

    net = Net(a.scenario)
    dep = departure_of(net, "people", a.hour)
    dest = allpairs.cells()
    cells = np.sort(np.random.default_rng(SEED).choice(dest, a.origins, replace=False))
    cases = {k: CASES[k] for k in ("30", "60", "none", "all_the_way none", "change none", "last none", "first none")}

    def one(cell):
        got = net.click(int(cell), dep, cases, by_cell=True)
        if not got:
            return None
        base = got["30"][dest]
        return {k: (int((m[dest] != base).sum()), int((base < FAR).sum()), int(((m[dest] <= 60) & (base > 60)).sum()),
                    int((base <= 60).sum()), compare(net, got["30"], m)) for k, m in got.items() if k != "30"}

    with ThreadPoolExecutor(a.threads) as pool:
        done = [r for r in pool.map(one, cells) if r]
    table = []
    for k in done[0]:
        x = np.array([r[k][:4] for r in done], float)
        table.append({"case": k, "pairs_changed_pct": 100 * x[:, 0].sum() / (len(done) * len(dest)),
                      "pairs_newly_within_60_pct": 100 * x[:, 2].sum() / x[:, 3].sum()} |
                     {q: v for q, v in summary([r[k][4] for r in done]).items() if q in (
                         "changed_pct", "residents_60_pct", "residents_60_pct_p95_of_origins", "jobs_60_pct")})
        print(table[-1])
    return {"origins": len(done), "destinations": len(dest), "departure": f"{dep:%Y-%m-%d %H:%M}"}, {"cases": table}


def backward(a) -> tuple[dict, dict]:
    """The backward pass without a cap, against the search, on every pair of a sample of rows: does it stay exact?"""
    import numpy as np

    from idf_transit import allpairs, matrix_pass

    net = Net(a.scenario)
    dep, dest = departure_of(net, "people", None), allpairs.cells()
    rows = np.sort(np.random.default_rng(SEED).choice(dest, a.origins, replace=False))
    try:
        final, _, doubt = matrix_pass.rows(net.b, dep, rows, dest, threads=a.threads)
    except matrix_pass.NotCovered as e:  # a walk of 120 min is the whole trip
        head = {"cap": 120, "origins": len(rows), "covered": False, "why": str(e)}
        print(head)
        return head, {}
    with ThreadPoolExecutor(a.threads) as pool:
        parts = np.array_split(rows, a.threads)
        want = np.concatenate(list(pool.map(lambda r: matrix_pass.search(net.b, dep, r, dest, 120), parts)))
    head = {"cap": 120, "origins": len(rows), "pairs": int(want.size), "in_doubt": len(doubt), "differ": int((final != want).sum())}
    print(head)
    return head, {}


def city(a) -> tuple[dict, dict]:
    """The one-hour city (outputs/onehour/cells.csv, every pair within 60 min) without a cap: rows drawn among its cells, and
    the cells outside it that are over 60 min from some of them with the cap and from none without."""
    import numpy as np
    import pandas as pd

    from idf_transit import allpairs

    net = Net(a.scenario)
    dep, dest = departure_of(net, "people", None), allpairs.cells()
    d = pd.read_csv(ROOT / "outputs" / "onehour" / "cells.csv")
    inside = d.cell[d.in_set].to_numpy()
    rows = np.random.default_rng(SEED).choice(inside, min(a.origins, len(inside)), replace=False)

    def one(cell):
        got = net.click(int(cell), dep, {k: CASES[k] for k in ("30", "none")}, by_cell=True)
        return np.stack([got[k][dest] > 60 for k in ("30", "none")]) if got else np.zeros((2, len(dest)), bool)

    with ThreadPoolExecutor(a.threads) as pool:
        over = sum(x.astype(np.int64) for x in pool.map(one, rows))
    within, out = np.isin(dest, inside), ~np.isin(dest, inside)
    free = out & (over[0] > 0) & (over[1] == 0)
    head = {"city_cells": len(inside), "rows": len(rows), "pairs_inside_over_60_with_the_cap": int(over[0][within].sum()),
            "pairs_to_outside_over_60": int(over[0][out].sum()), "of_them_within_60_without_a_cap": int((over[0] - over[1])[out].sum()),
            "outside_cells_that_lose_every_conflict": int(free.sum()), "their_residents": float(net.pop[dest][free].sum())}
    print(json.dumps(head, indent=1))
    return head, {}


def costs(a) -> tuple[dict, dict]:
    """A click at four places by cap (medians, one core, then the propagation on ``--threads``), the walks of a matrix, and
    the backward pass on a few blocks. Alone on the machine."""
    import tempfile

    import idf_raptor
    import numpy as np

    from idf_transit import allpairs, matrix_pass

    # scripts/engine_speed.py's origins
    origins = {"Châtelet": (48.8586, 2.3470), "Massy": (48.7247, 2.2596), "Cergy": (49.0364, 2.0761), "Provins": (48.5589, 3.2994)}
    net = Net(a.scenario)
    b = net.b
    dep = departure_of(net, "people", None)
    tr, ft = b.transit(b.day), b._request(dep)["from_time"]
    ms = lambda f: statistics.median(_time(f) for _ in range(a.runs)) * 1e3  # noqa: E731
    rows = []
    for name, (lat, lon) in origins.items():
        for cap in CAPS:
            q = net.queries[cap]
            stops, secs, direct, vt, _ = q.access(lat, lon)
            req = b._request(dep) | {"max_walk_time_minutes": cap}
            rows.append({"origin": name, "cap": cap, "walk_ms": ms(lambda: q.access(lat, lon)),
                         "search_ms": ms(lambda: tr.route(stops, secs, stop_major=True, **req)),
                         "click_ms": ms(lambda: q.travel_times(tr, lat, lon, from_time=ft)),
                         "click_threads_ms": ms(lambda: q.travel_times(tr, lat, lon, from_time=ft, threads=a.threads)),
                         "first_stops": len(stops), "street_vertices": int((vt < cap * 60).sum())})
            print("  ".join(f"{k} {v:.1f}" if isinstance(v, float) else f"{k} {v}" for k, v in rows[-1].items()), flush=True)
    dest = allpairs.cells()
    some = np.sort(np.random.default_rng(SEED).choice(dest, 2000, replace=False))
    stages = []
    for cap in CAPS:
        b.s["max_walk_min"], b.query = cap, net.queries[cap]
        b.__dict__.pop("_matrix_egress_cache", None)  # pruned for the last cap
        walks = _time(lambda: b.cell_walks(some, dest, a.threads))
        with tempfile.TemporaryFile() as f:
            p = idf_raptor.Backward(tr, **b._request(dep), egress_limit_s=cap * 60, egress_mm_per_s=b.walk_mm)
            order = matrix_pass._together(dest)
            access = b.cell_access(dest)
            # walks all the way of no origin: they are timed apart, above
            none = (np.zeros(len(dest) + 1, np.int64), np.zeros(0, np.int32), np.zeros(0, np.uint8), np.ones(len(dest), bool))
            og = p.origins(*access, *none, matrix_pass._together(dest), a.threads)
            eg = b._matrix_egress(dest[order], tr)
            blocks = list(range(0, -(-len(dest) // p.BLOCK), 25))
            took = statistics.median(_time(lambda: p.run(eg, og, blocks, 29, f.fileno(), a.threads)) for _ in range(3))
        n_blocks = -(-len(dest) // p.BLOCK)
        stages.append({"cap": cap, "walks_all_the_way_s": walks * len(dest) / len(some), "pass_s": took * n_blocks / len(blocks),
                       "first_walks": int(access[0][-1]), "blocks_timed": len(blocks), "blocks": n_blocks})
        print(stages[-1], flush=True)
    c = {r["cap"]: r for r in rows if r["origin"] == "Châtelet"}
    head = {"runs": a.runs, "threads": a.threads, "load": os.getloadavg()[0]} | {
        f"chatelet_{cap}_ms": c[cap]["click_threads_ms"] for cap in CAPS}
    return head, {"clicks": rows, "matrix_scaled_from_a_sample": stages}


def _time(f) -> float:
    t = time.perf_counter()
    f()
    return time.perf_counter() - t


def fill(a) -> tuple[dict, dict]:
    """The page's fill (50-fill.js: an unreached cell takes its best neighbour's time and a walk across country) against the
    engine without a cap, on the residents' cells the cap leaves unreached. And the residents within 30 to 90 min as the page
    counts them, filled cells included, with and without the cap."""
    import numpy as np
    from scipy.sparse import csr_matrix
    from scipy.sparse.csgraph import dijkstra

    from idf_transit.census import grid_index
    from idf_transit.tab_layers import DIFFUSE_KMH

    net = Net(a.scenario)
    dep = departure_of(net, a.where, a.hour)
    ix, iy, _, _ = grid_index()
    ix, iy = np.asarray(ix), np.asarray(iy)
    n, step = len(ix), 200 / (DIFFUSE_KMH * 1000 / 60)
    lookup = np.full((iy.max() + 2, ix.max() + 2), -1, np.int64)
    lookup[iy, ix] = np.arange(n)
    r, c, w = [], [], []
    for dx, dy, k in ((1, 0, 1), (0, 1, 1), (1, 1, 2**0.5), (-1, 1, 2**0.5)):
        to = np.where(ix + dx >= 0, lookup[iy + dy, ix + dx], -1)
        ok = to >= 0
        r += [np.flatnonzero(ok), to[ok]]
        c += [to[ok], np.flatnonzero(ok)]
        w += [np.full(2 * ok.sum(), k * step)]
    r, c, w = map(np.concatenate, (r, c, w))

    def page(m):
        """The minutes the page shows (50-fill.js fillUnreached): reached cells keep theirs, the others are walked to."""
        far = m == FAR
        if (~far).sum() < 20 or not far.any():  # CUT_OFF_CELLS: not filled
            return m.astype(float)
        keep, at = far[c], np.flatnonzero(~far)
        g = csr_matrix((np.r_[w[keep], m[at] + 1e-9], (np.r_[r[keep], np.full(len(at), n)], np.r_[c[keep], at])), shape=(n + 1, n + 1))
        t = np.ceil(dijkstra(g, indices=n, limit=121)[:n] - 1e-6)
        return np.where(far, np.where(t < 120, t, FAR), m)

    def one(cell):
        m = net.click(int(cell), dep, {k: CASES[k] for k in ("30", "none", "60", "all_the_way 60")})
        if not m:
            return None
        e, x, pop = page(m["30"]), m["none"].astype(float), net.pop
        live = (m["30"] == FAR) & (pop > 0)
        both = live & (x < FAR)
        shown = {"cap": e} | {k: page(m[c]) for k, c in FILLED.items()}
        return {"unreached": pop[live].sum(), "engine_reaches": pop[both].sum(), "page_fills": pop[live & (e < FAR)].sum(),
                "within_5": pop[both & (np.abs(e - x) <= 5)].sum(), "page_sooner_by_over_5": pop[both & (e < x - 5)].sum(),
                "page_later_by_over_5": pop[both & (e > x + 5)].sum(), "cells_unreached": int((m["30"] == FAR).sum()),
                "cells_unreached_none": int((m["none"] == FAR).sum())} | {
                f"{k}_{t}": pop[v <= t].sum() for t in (30, 45, 60, 90) for k, v in shown.items()}

    with ThreadPoolExecutor(a.threads) as pool:
        got = [q for q in pool.map(one, origins(net, a.where, a.origins)) if q]
    v = {k: np.array([q[k] for q in got], float) for k in got[0]}
    head = {"where": a.where, "origins": len(got), "departure": f"{dep:%Y-%m-%d %H:%M}"} | {
        k: float(x.mean()) for k, x in v.items() if k.rsplit("_", 1)[0] not in ("cap", *FILLED)}
    head["within_5_pct"] = 100 * v["within_5"].sum() / max(v["engine_reaches"].sum(), 1e-9)
    table = []
    for k in FILLED:
        for t in (30, 45, 60, 90):
            d, base = v[f"{k}_{t}"] - v[f"cap_{t}"], v[f"cap_{t}"]
            rel = 100 * d / np.maximum(base, 1)
            table.append({"case": k, "minutes": t, "page_residents_pct": 100 * d.sum() / base.sum(), "p5_of_origins": np.percentile(rel, 5),
                          "p95_of_origins": np.percentile(rel, 95), "max": rel.max(), "origins_over_1_pct": 100 * (np.abs(rel) > 1).mean()})
    print(json.dumps(head, indent=1), *table, sep="\n")
    return head, {"page": table}


def web(a) -> tuple[dict, dict]:
    """The browser's engine under Node on a copy of the exported site, its cap changed: times, street files fetched, memory."""
    from idf_transit.census import load_grid

    if not a.site or Path(a.site).resolve() == (ROOT / "outputs" / "web").resolve():
        raise SystemExit("--site: a copy of outputs/web")
    import numpy as np

    site, g = Path(a.site), load_grid()
    pop = g["pop"].to_numpy(float)
    c = g.geometry.to_crs(2154).centroid.to_crs(4326)
    cells = np.random.default_rng(SEED).choice(len(pop), a.origins, p=pop / pop.sum())
    pts = [[48.8586, 2.3470]] + [[round(float(c.y.iloc[i]), 6), round(float(c.x.iloc[i]), 6)] for i in cells]
    (OUT / "points.json").write_text(json.dumps(pts))
    rows = []
    for cap in CAPS:
        r = subprocess.run(["node", str(ROOT / "scripts" / "walking_cap_web.mjs"), str(site), str(cap)], capture_output=True, text=True,
                           env={**os.environ, "POINTS": str(OUT / "points.json")})
        if r.returncode:
            raise RuntimeError(r.stderr)
        rows.append({"cap": cap} | json.loads(r.stdout.strip().splitlines()[-1]))
        print(rows[-1], flush=True)
    return {"clicks": len(pts)} | kept_entries(a) | {f"streets_mb_median_{r['cap']}": r["streets_mb_median"] for r in rows}, {"caps": rows}


def kept_entries(a) -> dict:
    """The cells' table the site ships (pruned for both days, as published), by cap: its entries."""
    import idf_raptor
    import numpy as np

    from idf_transit import bundle

    f = bundle.path_for(a.scenario)
    b = bundle.Bundle(f, grid=False)
    table = idf_raptor.Egress(*(np.load(f / "grid" / f"{k}.npy") for k in (*(f"link{i}" for i in range(6)), "offsets", "stops", "costs")))
    days = [b.transit(d) for d in b.dates()]
    out = {f"table_entries_{cap}": int(table.prune_mask(days, walk_mm=b.walk_mm, limit_s=cap * 60).sum()) for cap in CAPS}
    print(out)
    return out


def main() -> int:
    sys.modules["r5py"] = None  # no Java
    p = argparse.ArgumentParser()
    p.add_argument("what", choices=["check", "clicks", "journeys", "tables", "matrix", "backward", "city", "costs", "web", "fill"])
    p.add_argument("--scenario", default="current")
    p.add_argument("--where", default="people", choices=["people", "edges", "few_buses", "evening", "night"])
    p.add_argument("--hour")
    p.add_argument("--origins", type=int, default=400)
    p.add_argument("--metres", type=int)
    p.add_argument("--threads", type=int, default=4)
    p.add_argument("--runs", type=int, default=7)
    p.add_argument("--show", type=int, default=12)
    p.add_argument("--site")
    p.add_argument("--record", action="store_true")
    a = p.parse_args()
    os.environ.setdefault("IDF_RAPTOR_THREADS", str(a.threads))
    os.environ.setdefault("IDF_DEVICE", "cpu")
    head, tabs = globals()[a.what](a)
    if a.record:
        from idf_transit import results

        name = f"walking_cap/{a.what}-{a.scenario}" + (f"-{a.where}" if a.what in ("clicks", "journeys", "fill") else "") + (
            f"-{a.metres}m" if a.metres else "")
        print("->", results.record(name, head, tabs))
    return 0


if __name__ == "__main__":
    sys.exit(main())
