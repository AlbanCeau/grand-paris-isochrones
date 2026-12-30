"""Identity checks for the Java-free query path (bundle module).

1. findSplit: idf_raptor.Snapper against R5's StreetLayer.findSplit (1600 m,
   WALK) on grid cell centroids, random points over the region and beyond
   (some too far from any street), station entrances and stops, and points
   jittered a few metres around street vertices (ties, segment ends).
2. Isochrones: Bundle.travel_times against isochrones.travel_time_matrix
   (Java path, defaults) from random origins, by day and at night.

    uv run python scripts/verify_bundle.py [--scenario gpe2031] [--origins 40] [--all-cells] [--bundle FOLDER]

``--bundle``: a bundle folder written elsewhere (a build's output, scripts/measure_build.py) instead of the
scenario's. The bundle and R5's network must come from the same street layer: R5 reads the extract without its
park_ride tags (r5_network.r5_osm), as the build in Rust does.

Run when the bundle, the snapping or the engine change (needs the network in R5).
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
import time
from pathlib import Path

import numpy as np


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--scenario")
    p.add_argument("--origins", type=int, default=40, help="isochrone origins per time of day")
    p.add_argument("--points", type=int, default=20000, help="random points for the snapping check")
    p.add_argument("--all-cells", action="store_true", help="snap every grid centroid (304k), not a sample")
    p.add_argument("--bundle", help="this bundle folder instead of the scenario's")
    a = p.parse_args()
    from idf_transit import config, settings

    if a.scenario:
        settings.activate(a.scenario)
    from idf_transit import bundle, isochrones
    from idf_transit.r5_reference import find_splits_r5, isochrone_origins, snap_points

    rng = np.random.default_rng(7)
    if a.bundle:  # R5's pipeline reads its cell tables from the scenario's bundle: this one, for both sides
        folder = Path(a.bundle).resolve()
        if folder.name != bundle.path_for(config.SCENARIO).name:
            p.error(f"--bundle: {folder.name} is not {config.SCENARIO}'s network ({bundle.path_for(config.SCENARIO).name})")
        bundle.BUNDLES = folder.parent
        b = bundle.Bundle(folder)
    else:
        b = bundle.load(config.SCENARIO) if bundle.exists(config.SCENARIO) else bundle.Bundle(bundle.build())

    # ---- 1. findSplit -------------------------------------------------------
    sets = snap_points(rng, n_cells=None if a.all_cells else 30000, n_random=a.points)
    bad = 0
    for name, (la, lo) in sets.items():
        t = time.perf_counter()
        rust = b.snapper.find_splits(np.ascontiguousarray(la, float), np.ascontiguousarray(lo, float))
        t_rust = time.perf_counter() - t
        t = time.perf_counter()
        java = find_splits_r5(la, lo)
        t_java = time.perf_counter() - t
        diff = (rust != java).any(axis=1)
        bad += int(diff.sum())
        print(f"findSplit {name}: {len(la)} points, {int((java[:, 0] < 0).sum())} unlinked, "
              f"{int(diff.sum())} mismatches (Rust {t_rust * 1e3:.0f} ms, R5 {t_java:.1f} s)")
        for i in np.flatnonzero(diff)[:5]:
            print(f"   ({la[i]:.7f}, {lo[i]:.7f}) rust {rust[i].tolist()} r5 {java[i].tolist()}")

    # ---- 2. isochrones ------------------------------------------------------
    origins = isochrone_origins(rng, a.origins // 2, a.origins - a.origins // 2)
    for when in (dt.datetime.combine(b.day, dt.time(8, 0)), dt.datetime.combine(b.day + dt.timedelta(days=1),
                                                                                 dt.time(1, 0))):
        t = time.perf_counter()
        ref = isochrones.travel_time_matrix(origins, when, workers=1, source="r5")
        t_ref = time.perf_counter() - t
        t = time.perf_counter()
        got = np.stack([b.travel_times(la, lo, when) for la, lo in origins])
        t_got = time.perf_counter() - t
        same = (got == ref) | (np.isnan(got) & np.isnan(ref))
        rows = int((~same.all(axis=1)).sum())
        bad += rows
        print(f"isochrones {when:%Y-%m-%d %H:%M}: {len(origins)} origins, {rows} differ, "
              f"{int((~same).sum())} cells (bundle {t_got / len(origins) * 1e3:.0f} ms/origin, "
              f"Java path {t_ref / len(origins) * 1e3:.0f} ms/origin)")
    print("OK: identical" if bad == 0 else f"FAILED: {bad} mismatches")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
