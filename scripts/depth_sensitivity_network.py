"""Depth accuracy over the whole trip: access, exit and changes (the user, 2026-12-21: "Don't forget the exit as well
and the vertical penalty for transfers").

    uv run python scripts/depth_sensitivity_network.py

A depth enters the model three times, all at 4 s per metre (depth.vertical_s): the walk in from an entrance, the walk
out to the street (the cells' egress table), and the rule's height term at a change (max(8 m, the difference), the
corrected feed's re-timed transfers). Each variant scales the depths of one class of platforms (deep: 15 m or more
under the street, shallow metro, RER and Transilien under 15 m) by 0.5, 0.75, 1.25 or 1.5, or every station by its
own random factor in [0.5, 1.5] (3 draws), and changes the three accordingly, in a copy of the current network's
bundle (the egress costs and the day's transfers rewritten, everything else linked). Origins: 200 drawn by residents
and the 59 entrances of scripts/depth_sensitivity.py's stations. 08:00, show up and go. Measured: residents within
30, 45 and 60 min, against the depths as they are. Depths from the page data of the network in use (corrected feed
v8). Not changed: the 4 street changes of corrections/surface_transfers.csv.
Writes results/depth_sensitivity/network.json.
"""

from __future__ import annotations

import datetime as dt
import gc
import json
import os
import shutil
import sys
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

from idf_transit import bundle, results
from idf_transit.census import load_grid
from idf_transit.config import OUTPUTS, PROCESSED, SOURCES
from idf_transit.corrections import TRANSFER_FLOOR_M
from idf_transit.depth import vertical_s
from idf_transit.isochrones import grid_destinations
from idf_transit.network import gtfs_path, stop_index

STATIONS = {  # scripts/depth_sensitivity.py's (scripts don't import one another: tests/test_scripts.py)
    "deep": ["Montreuil - Hôpital", "Pelleport", "Mairie de Saint-Ouen", "Maison Blanche", "Châtelet - Les Halles"],
    "shallow": ["Alésia", "Bourse", "Brochant", "Boucicaut"],
    "transilien": ["Argenteuil", "Bécon les Bruyères", "Bois-le-Roi", "Bessancourt"],
}

FACTORS = [0.5, 0.75, 1.25, 1.5]
DRAWS = 3
LIMITS = [30, 45, 60]
DEEP_M = 15.0
SHADOW = OUTPUTS / "depth_sensitivity" / "shadow"


def platform_classes(d: dict, ids: dict) -> pd.DataFrame:
    rows = []
    for st in d["stations"]:
        for p in st["platforms"]:
            if p["depth"] is None or p["id"] not in ids:
                continue
            modes = {d["lines"][x]["mode"] for x in p["lines"]}
            if p["depth"] >= DEEP_M:
                cls = "deep"
            elif "metro" in modes:
                cls = "shallow_metro"
            elif modes & {"rer", "transilien"}:
                cls = "rer_transilien"
            else:
                cls = "other"
            rows.append(dict(stop=ids[p["id"]], station=st["name"], depth=float(p["depth"]), cls=cls))
    return pd.DataFrame(rows).drop_duplicates("stop")


def rule_pairs(ids: dict) -> pd.DataFrame:
    """The corrected feed's re-timed changes (the rule or the street): stop index pairs."""
    raw = pd.read_csv(zipfile.ZipFile(SOURCES["gtfs"].path).open("transfers.txt"), dtype=str)
    cor = pd.read_csv(zipfile.ZipFile(gtfs_path()).open("transfers.txt"), dtype=str)
    m = cor.merge(raw, on=["from_stop_id", "to_stop_id"], how="left", suffixes=("", "_raw"))
    m = m[(m.min_transfer_time != m.min_transfer_time_raw) & (m.from_stop_id != m.to_stop_id)]
    return pd.DataFrame({"a": m.from_stop_id.map(ids), "b": m.to_stop_id.map(ids)}).dropna().astype(int)


def shadow(src: Path, day: str, costs: np.ndarray, transfers: np.ndarray) -> Path:
    out = SHADOW / src.name
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    for p in src.iterdir():
        if p.name not in ("grid", day):
            os.symlink(p, out / p.name)
    for sub, name, arr in (("grid", "costs.npy", costs), (day, "street_transfers.npy", transfers)):
        (out / sub).mkdir()
        for p in (src / sub).iterdir():
            if p.name != name:
                os.symlink(p, out / sub / p.name)
        np.save(out / sub / name, arr)
    return out


def main(data_path: str | None = None):
    d = json.load(open(data_path or PROCESSED / "station_access.json"))
    ids = stop_index()
    plat = platform_classes(d, ids)
    pairs = rule_pairs(ids)
    b0 = bundle.load("current")
    src, day = b0.folder, f"transit-{b0.day:%Y%m%d}"
    if not b0._use_gpu():
        sys.exit("the batch search here uses the GPU path, not available")
    import idf_raptor

    gtab = src / (b0.grid_table or "grid")
    g_stops, g_costs = np.load(gtab / "stops.npy"), np.load(gtab / "costs.npy")
    t_off = np.load(src / day / "street_transfer_offsets.npy")
    t_flat = np.load(src / day / "street_transfers.npy").reshape(-1, 2)
    t_from = np.repeat(np.arange(len(t_off) - 1), np.diff(t_off) // 2)
    mm = b0.walk_mm
    from idf_transit.config import board_wait_s

    # the changes in force by the rule: the bundle's entry equals the corrected feed's time less the wait
    key = pd.DataFrame({"a": t_from, "b": t_flat[:, 0], "i": np.arange(len(t_flat))}).merge(pairs)
    depth_of = dict(zip(plat.stop, plat.depth))
    key = key[key.a.isin(depth_of) & key.b.isin(depth_of)]
    print(f"{len(plat)} platforms with a depth ({plat.cls.value_counts().to_dict()}), {len(key)} rule changes between them")

    pop = load_grid()["pop"].to_numpy(float)
    pts = grid_destinations()
    rng = np.random.default_rng(5)
    o = rng.choice(len(pop), 200, replace=False, p=pop / pop.sum())
    origins = [("resident", f"cell {i}", pts.geometry.y.iloc[i], pts.geometry.x.iloc[i]) for i in o]
    by_name = {s["name"]: s for s in d["stations"]}
    for kind, names in STATIONS.items():
        for n in names:
            for e in by_name[n]["entrances"]:
                if any(v.get("in") is not None for v in e["to"].values()):
                    origins.append((f"entrance {kind}", f"{n} {e['id']}", e["lat"], e["lon"]))
    accs = [b0._access(lat, lon) for *_, lat, lon in origins]
    dep = dt.datetime.combine(b0.day, dt.time(8, 0))
    s = b0.s
    prop = dict(speed_mm_per_s=mm, egress_limit_s=s["max_walk_min"] * 60, max_travel_time_s=s["max_trip_min"] * 60,
                percentiles=s["percentiles"])

    def run(b, delta: dict) -> list[np.ndarray]:
        transit = b.transit(b.day)
        out = []
        for acc in accs:
            if acc is None:
                out.append(None)
                continue
            stops, secs, direct = (np.asarray(x) for x in acc)
            sec = secs.astype(np.int64) + delta[stops]
            m = idf_raptor.gpu_travel_times(transit, b.grid, [(stops, np.maximum(sec, 0).astype(secs.dtype))],
                                            direct[None], **b._request(dep), **prop)[0, 0]
            transit.release_gpu()
            b.grid.release_gpu()
            out.append(np.where(m >= bundle.UNREACHED, np.nan, m).astype(np.float32))
        return out

    n_stops = int(max(g_stops.max(), t_from.max(), max(depth_of))) + 1
    base = run(b0, np.zeros(n_stops, np.int64))
    del b0
    gc.collect()

    variants = [(f"{cls} x{f}", {st: f for st in plat.stop[plat.cls == cls]}) for cls in
                ("deep", "shallow_metro", "rer_transilien") for f in FACTORS]
    stations = plat.station.unique()
    for k in range(DRAWS):
        fs = dict(zip(stations, np.random.default_rng(100 + k).uniform(0.5, 1.5, len(stations))))
        variants.append((f"random draw {k}", dict(zip(plat.stop, plat.station.map(fs)))))

    rows = []
    for name, fac in variants:
        delta = np.zeros(n_stops, np.int64)
        for st, f in fac.items():
            delta[st] = vertical_s(depth_of[st] * f) - vertical_s(depth_of[st])
        costs = np.maximum(g_costs.astype(np.int64) + delta[g_stops] * mm, 0).astype(g_costs.dtype)
        tf = t_flat.copy()
        ch = 0
        for a, b_, i in zip(key.a, key.b, key.i):
            fa, fb = fac.get(a, 1.0), fac.get(b_, 1.0)
            da, db = depth_of[a], depth_of[b_]
            dt_ = (vertical_s(max(TRANSFER_FLOOR_M, abs(fa * da - fb * db)))
                   - vertical_s(max(TRANSFER_FLOOR_M, abs(da - db))))
            if dt_:
                tf[i, 1] = max(int(tf[i, 1]) + dt_ * mm, 0)
                ch += 1
        sh = shadow(src, day, costs, tf.ravel().astype(t_flat.dtype))
        b = bundle.Bundle(sh)
        res = run(b, delta)
        del b
        gc.collect()
        dvals = delta[list(fac)]
        print(f"{name}: {len(fac)} platforms, access/exit change median {np.median(dvals):+.0f} s, "
              f"{ch} changes re-timed", flush=True)
        for (okind, oname, *_), t0, t1 in zip(origins, base, res):
            if t0 is None:
                continue
            row = dict(variant=name, origin_kind=okind, origin=oname)
            for lim in LIMITS:
                r0, r1 = pop[t0 <= lim].sum(), pop[t1 <= lim].sum()
                row[f"res_{lim}_pct"] = 100 * (r1 / r0 - 1) if r0 else np.nan
            both = ~np.isnan(t0) & ~np.isnan(t1)
            w = pop[both]
            row["mean_min"] = float(np.average(t1[both] - t0[both], weights=w)) if w.sum() else np.nan
            rows.append(row)
    shutil.rmtree(SHADOW, ignore_errors=True)
    r = pd.DataFrame(rows)
    r["origin_group"] = np.where(r.origin_kind == "resident", "resident", "entrance")
    summ = (r.groupby(["variant", "origin_group"])[[f"res_{k}_pct" for k in LIMITS] + ["mean_min"]]
            .agg(["median", lambda x: x.abs().quantile(0.9)]).round(2))
    summ.columns = [f"{a}_{'median' if b == 'median' else 'p90abs'}" for a, b in summ.columns]
    pd.set_option("display.width", 250)
    print(summ.to_string())
    results.record("depth_sensitivity/network", {}, {"rows": r.round(3), "summary": summ.reset_index()},
                   factors=FACTORS, draws=DRAWS, deep_m=DEEP_M)


if __name__ == "__main__":
    main(*sys.argv[1:])
