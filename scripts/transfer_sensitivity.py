"""Change times and what one reaches (the user, 2026-12-21: "Now let's run the same analysis for transfer times").

    uv run python scripts/transfer_sensitivity.py

The current network's changes as the bundle holds them (the walk in force, the boarding wait apart), in three
classes: the rule's re-timed metro, RER and Transilien changes (the corrected feed's times that differ from IDFM's),
IDFM's declared times in force (the corrected feed's equal to IDFM's: bus changes, stops without a generated platform),
and the street walks between nearby stops (R5's, every other entry). One class scaled at a time by 0.5, 0.75, 1.25 and
1.5, every change by its own random factor in [0.5, 1.5] (3 draws), and every change plus a random offset in
[-3, +3] min, at least 0 (3 draws, the user), in a copy of the bundle (the day's transfers
rewritten, everything else linked). 200 origins drawn by residents (depth_sensitivity_network's), 08:00, show up and go.
Residents within 30, 45 and 60 min and the mean trip, against the times as they are.
Writes results/transfer_sensitivity/network.json.
"""

from __future__ import annotations

import datetime as dt
import gc
import os
import shutil
import sys
import zipfile

import numpy as np
import pandas as pd

from idf_transit import bundle, results
from idf_transit.census import load_grid
from idf_transit.config import OUTPUTS, SOURCES, board_wait_s
from idf_transit.isochrones import grid_destinations
from idf_transit.network import gtfs_path, stop_index

FACTORS = [0.5, 0.75, 1.25, 1.5]
DRAWS = 3
LIMITS = [30, 45, 60]
SHADOW = OUTPUTS / "transfer_sensitivity" / "shadow"


def classes(ids: dict, t_from: np.ndarray, t_flat: np.ndarray, mm: int) -> np.ndarray:
    """Per bundle entry: "rule", "declared" or "street"."""
    raw = pd.read_csv(zipfile.ZipFile(SOURCES["gtfs"].path).open("transfers.txt"), dtype=str)
    cor = pd.read_csv(zipfile.ZipFile(gtfs_path()).open("transfers.txt"), dtype=str)
    m = cor.merge(raw, on=["from_stop_id", "to_stop_id"], how="left", suffixes=("", "_raw"))
    m = m[m.from_stop_id != m.to_stop_id]
    m["a"], m["b"] = m.from_stop_id.map(ids), m.to_stop_id.map(ids)
    m = m.dropna(subset=["a", "b"]).astype({"a": int, "b": int})
    m["cls"] = np.where(m.min_transfer_time == m.min_transfer_time_raw, "declared", "rule")
    m["feed_mm"] = (m.min_transfer_time.astype(float) - board_wait_s()).clip(lower=0) * mm
    e = pd.DataFrame({"a": t_from, "b": t_flat[:, 0], "mm": t_flat[:, 1]}).merge(
        m[["a", "b", "cls", "feed_mm"]], on=["a", "b"], how="left")
    # a feed time counts where it is the one in force (not the street walk, longer)
    feed = e.cls.notna() & (np.abs(e.mm - e.feed_mm.round()) <= 2)
    return np.where(feed, e.cls, "street")


def shadow(src, day: str, transfers: np.ndarray):
    out = SHADOW / src.name
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    for p in src.iterdir():
        if p.name != day:
            os.symlink(p, out / p.name)
    (out / day).mkdir()
    for p in (src / day).iterdir():
        if p.name != "street_transfers.npy":
            os.symlink(p, out / day / p.name)
    np.save(out / day / "street_transfers.npy", transfers)
    return out


def main():
    ids = stop_index()
    b0 = bundle.load("current")
    src, day = b0.folder, f"transit-{b0.day:%Y%m%d}"
    if not b0._use_gpu():
        sys.exit("the batch search here uses the GPU path, not available")
    import idf_raptor

    mm = b0.walk_mm
    t_off = np.load(src / day / "street_transfer_offsets.npy")
    t_flat = np.load(src / day / "street_transfers.npy").reshape(-1, 2)
    t_from = np.repeat(np.arange(len(t_off) - 1), np.diff(t_off) // 2)
    cls = classes(ids, t_from, t_flat, mm)
    secs = t_flat[:, 1] / mm
    print({c: f"{(cls == c).sum()} changes, median {np.median(secs[cls == c]):.0f} s" for c in ("rule", "declared", "street")})

    pop = load_grid()["pop"].to_numpy(float)
    pts = grid_destinations()
    o = np.random.default_rng(5).choice(len(pop), 200, replace=False, p=pop / pop.sum())
    origins = [(pts.geometry.y.iloc[i], pts.geometry.x.iloc[i]) for i in o]
    accs = [b0._access(lat, lon) for lat, lon in origins]
    dep = dt.datetime.combine(b0.day, dt.time(8, 0))
    s = b0.s
    prop = dict(speed_mm_per_s=mm, egress_limit_s=s["max_walk_min"] * 60, max_travel_time_s=s["max_trip_min"] * 60,
                percentiles=s["percentiles"])

    def run(b):
        transit = b.transit(b.day)
        out = []
        for acc in accs:
            if acc is None:
                out.append(None)
                continue
            stops, sec, direct = (np.asarray(x) for x in acc)
            m = idf_raptor.gpu_travel_times(transit, b.grid, [(stops, sec)], direct[None], **b._request(dep), **prop)[0, 0]
            transit.release_gpu()
            b.grid.release_gpu()
            out.append(np.where(m >= bundle.UNREACHED, np.nan, m).astype(np.float32))
        return out

    base = run(b0)
    del b0
    gc.collect()
    variants = [(f"{c} x{f}", np.where(cls == c, f, 1.0)) for c in ("rule", "declared", "street") for f in FACTORS]
    for k in range(DRAWS):
        variants.append((f"random draw {k}", np.random.default_rng(200 + k).uniform(0.5, 1.5, len(cls))))
    for k in range(DRAWS):  # every change plus or minus up to 3 min, at least instant (the user)
        variants.append((f"random ±3 min draw {k}", np.random.default_rng(300 + k).uniform(-180, 180, len(cls))))
    rows = []
    for name, fac in variants:
        tf = t_flat.copy()
        if name.startswith("random ±3 min"):
            tf[:, 1] = np.maximum(np.round(t_flat[:, 1] + fac * mm), 0).astype(t_flat.dtype)
        else:
            tf[:, 1] = np.round(t_flat[:, 1] * fac).astype(t_flat.dtype)
        b = bundle.Bundle(shadow(src, day, tf.ravel()))
        res = run(b)
        del b
        gc.collect()
        print(name, flush=True)
        for t0, t1 in zip(base, res):
            if t0 is None:
                continue
            row = dict(variant=name)
            for lim in LIMITS:
                r0, r1 = pop[t0 <= lim].sum(), pop[t1 <= lim].sum()
                row[f"res_{lim}_pct"] = 100 * (r1 / r0 - 1) if r0 else np.nan
            both = ~np.isnan(t0) & ~np.isnan(t1)
            w = pop[both]
            row["mean_min"] = float(np.average(t1[both] - t0[both], weights=w)) if w.sum() else np.nan
            rows.append(row)
    shutil.rmtree(SHADOW, ignore_errors=True)
    r = pd.DataFrame(rows)
    summ = (r.groupby("variant")[[f"res_{k}_pct" for k in LIMITS] + ["mean_min"]]
            .agg(["median", lambda x: x.abs().quantile(0.9)]).round(2))
    summ.columns = [f"{a}_{'median' if b == 'median' else 'p90abs'}" for a, b in summ.columns]
    pd.set_option("display.width", 250)
    print(summ.to_string())
    results.record("transfer_sensitivity/network", {
        "changes": {c: int((cls == c).sum()) for c in ("rule", "declared", "street")},
        "median_s": {c: float(np.median(secs[cls == c])) for c in ("rule", "declared", "street")}},
        {"rows": r.round(3), "summary": summ.reset_index()}, factors=FACTORS, draws=DRAWS)


if __name__ == "__main__":
    main()
