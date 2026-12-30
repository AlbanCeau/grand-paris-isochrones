"""Isolate where a step-free network's errors come from: hybrid networks that
take the streets from one network and the timetable from the other (ticket #7).

    uv run python scripts/stepfree_hybrid.py build streets|feed   # one hybrid per process (R5 network, ~2 min, 8 GB)
    uv run python scripts/stepfree_hybrid.py compare

- ``streets``: the step-free OSM extract (step_free.OSM_STEP_FREE) with the full
  IDFM feed; ``feed``: the full OSM extract with the step-free feed. Bundles in
  data/cache/hybrid/<kind>/ (with the stop ids of their network), day pinned to
  the base's.
- compare: cells faster than everyone from Nation, Créteil and Saint-Denis (08:00
  median) for each hybrid and the step-free network; and, for the streets hybrid
  (same feed as everyone: same stop numbers), walks that got shorter once the
  steps were removed, which deleting ways alone cannot do (access from Nation,
  stop-to-stop transfers).

Baseline (2026-12-07, steps deleted from OSM): streets hybrid 1,802 cells / 453k
residents faster from Nation (max 27 min), feed hybrid 535 / 32k (14); from
Nation, 35 access walks shorter (RER A Nation 161 → 137 s); 10,622 transfers
shorter, 830 by more than 100 m (Argenteuil entrance → platform 679 → 50 m).
Writes outputs/validation/stepfree_hybrid.json.
"""

from __future__ import annotations

import datetime as dt
import json
import sys
import zipfile

import numpy as np
import pandas as pd

from idf_transit.config import CACHE, OUTPUTS, SOURCES

HYBRID = CACHE / "hybrid"
DAY = dt.date(2026, 12, 8)
ORIGINS = {"Nation": (48.8483, 2.3958), "Créteil": (48.79, 2.455), "Saint-Denis": (48.936, 2.358)}


def build(kind: str) -> None:
    from idf_transit import (
        network,
        r5_network,
        scenarios,
        settings,
        stations,
        step_free,
    )

    osm = step_free.osm() if kind == "streets" else network.fix_osm()
    feed = SOURCES["gtfs"].path if kind == "streets" else scenarios.build_feed("current-stepfree")
    settings.activate("current")
    def fixed(path):
        return lambda scenario=None: path

    for mod in (network, r5_network, stations):
        for name in ("osm_file", "osm_path", "feed_file", "gtfs_path"):
            if hasattr(mod, name):
                setattr(mod, name, fixed(osm if name.startswith("osm") else feed))
    from idf_transit import bundle

    bundle.representative_weekday = network.representative_weekday = lambda *a, **k: DAY
    out = bundle.build_r5(out=HYBRID / kind, force=True)  # R5's: the extract and feed patched above
    ids = network.stop_index()
    arr = np.array([None] * (max(ids.values()) + 1), dtype=object)
    for k, v in ids.items():
        arr[v] = k
    np.save(out / "stop_ids.npy", arr, allow_pickle=True)
    print("built", out)


def _stop_times(b, la, lo, when):
    """Access (stop -> s) and per-stop arrival by vehicle at one minute, as Bundle.travel_times computes them."""
    from idf_transit.engine import cut_vertex_times, reached_stops, walk_from_split
    from idf_transit.stations import access_through

    s = b.s
    sp = b.split(la, lo)
    lim = min(s["max_trip_min"] * 60, s["max_walk_min"] * 60)
    allt, init = walk_from_split(sp, b.walk, s["walk_speed_mode"], b.off_mm, lim)
    stops, secs = reached_stops(allt, b.stop_vertex, b.stop)
    keep = secs < lim
    stops, secs = stops[keep], secs[keep]
    vt = cut_vertex_times(allt, init, lim)
    if b.entrances is not None:
        te = b.entrances.direct_times(vt, on_street_mm_per_s=b.walk_mm, off_street_mm_per_s=b.off_mm,
                                      origin_split=(sp["edge"], sp["distance0_mm"], sp["distance_to_edge_mm"]))
        stops, secs = access_through(stops, secs, te, b.off_mm, lim, *b.pathways)
    return dict(zip(stops.tolist(), secs.tolist()))


def _transfers(b) -> pd.DataFrame:
    d = b.folder / f"transit-{b.day:%Y%m%d}"
    off, flat = np.load(d / "street_transfer_offsets.npy"), np.load(d / "street_transfers.npy").reshape(-1, 2)
    return pd.DataFrame({"a": np.repeat(np.arange(len(off) - 1), np.diff(off) // 2), "b": flat[:, 0], "mm": flat[:, 1]})


def compare() -> None:
    from idf_transit import bundle, settings
    from idf_transit.census import load_grid

    settings.activate("current")
    pop = load_grid()["pop"].to_numpy(float)
    nets = {"everyone": bundle.load("current"), "streets hybrid": bundle.Bundle(HYBRID / "streets"),
            "feed hybrid": bundle.Bundle(HYBRID / "feed"), "step-free": bundle.load("current-stepfree")}
    when = dt.datetime.combine(DAY, dt.time(8, 0))
    out = {"faster_than_everyone": {}}
    for oname, o in ORIGINS.items():
        tt = {k: b.travel_times(*o, when) for k, b in nets.items()}
        ev = tt["everyone"]
        for k in list(nets)[1:]:
            v = tt[k]
            f = (v < ev) | (np.isnan(ev) & ~np.isnan(v))
            both = f & ~np.isnan(ev)
            r = {"cells": int(f.sum()), "residents": round(float(pop[f].sum())),
                 "max_gain_min": float(np.max((ev - v)[both])) if both.any() else 0.0}
            out["faster_than_everyone"].setdefault(k, {})[oname] = r
            print(f"{oname:12s} {k:15s}: {r['cells']:5d} cells, {r['residents']:7,} residents faster (max {r['max_gain_min']:.0f})")
    # same feed: same stop numbers in everyone's network and the streets hybrid
    ev, hy = nets["everyone"], nets["streets hybrid"]
    ids = np.load(HYBRID / "streets" / "stop_ids.npy", allow_pickle=True)
    with zipfile.ZipFile(SOURCES["gtfs"].path) as z:
        names = pd.read_csv(z.open("stops.txt"), dtype=str, keep_default_na=False).set_index("stop_id").stop_name
    ae, ah = _stop_times(ev, *ORIGINS["Nation"], when), _stop_times(hy, *ORIGINS["Nation"], when)
    shorter = {k: (ae[k], v) for k, v in ah.items() if k in ae and v < ae[k]}
    top = sorted(shorter.items(), key=lambda x: x[1][0] - x[1][1], reverse=True)[:5]
    out["access_shorter_from_nation"] = {"count": len(shorter), "examples": [
        f"{names.get(ids[k], ids[k])}: {a} -> {b_} s" for k, (a, b_) in top]}
    m = _transfers(hy).merge(_transfers(ev), on=["a", "b"], suffixes=("_h", "_e"))
    sh = m[m.mm_h < m.mm_e].assign(d=lambda x: x.mm_e - x.mm_h).sort_values("d", ascending=False)
    out["transfers_shorter"] = {"count": len(sh), "by_100m": int((sh.d > 100_000).sum()), "examples": [
        f"{names.get(ids[r.a], ids[r.a])} -> {names.get(ids[r.b], ids[r.b])}: {r.mm_e / 1000:.0f} -> {r.mm_h / 1000:.0f} m"
        for r in sh.head(5).itertuples()]}
    print("access walks shorter without steps (from Nation):", out["access_shorter_from_nation"])
    print("transfers shorter without steps:", out["transfers_shorter"])
    from idf_transit import results

    results.record("stepfree/hybrid", {"transfers_shorter": out["transfers_shorter"]["count"],
                                       "access_shorter_from_nation": out["access_shorter_from_nation"]["count"]},
                   tables={k: [{"network": n, **v} for n, v in d.items()] if k == "faster_than_everyone" else [d]
                           for k, d in out.items()})
    path = OUTPUTS / "validation" / "stepfree_hybrid.json"
    path.write_text(json.dumps(out, indent=1, ensure_ascii=False))
    print("→", path)


if __name__ == "__main__":
    if sys.argv[1:2] == ["build"]:
        build(sys.argv[2])
    elif sys.argv[1:2] == ["compare"]:
        compare()
    else:
        sys.exit(__doc__)
