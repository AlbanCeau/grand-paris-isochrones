"""Store R5's answers for the fast bundle test (tests/test_bundle_reference.py).

On the current network, with a fixed seed:
- findSplit: R5's StreetLayer.findSplit at about 3,000 points (grid centroids,
  random points over the region and beyond, entrances, points around and on
  street vertices), seven integers each, -1 where unlinked;
- isochrones: the Java path (isochrones.travel_time_matrix, defaults) from 12
  origins (6 populated cells, 4 uniform points, 1 outside the street network,
  Châtelet) at 08:00 on the representative day and 01:00 the next night,
  whole minutes to every grid cell (uint8, 255 = not reached).

    uv run python scripts/make_test_reference.py [--overwrite]

Starts a JVM (about 2 min). Re-run after a GTFS or network update (the test
skips until then), or when the engine's answers were meant to change.
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
import time
from pathlib import Path

import numpy as np

OUT = Path(__file__).resolve().parents[1] / "tests" / "data" / "r5_reference_current.npz"
OUTSIDE = (48.0, 4.5)  # far beyond the OSM extract
CHATELET = (48.8619, 2.3469)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--overwrite", action="store_true", help="replace the stored reference")
    a = p.parse_args()
    if OUT.exists() and not a.overwrite:
        sys.exit(f"{OUT} exists: pass --overwrite to replace it (the fast test's reference changes)")
    from idf_transit import bundle, isochrones, settings
    from idf_transit.network import representative_weekday
    from idf_transit.r5_reference import find_splits_r5, isochrone_origins, snap_points

    settings.activate("current")
    rng = np.random.default_rng(17)
    t0 = time.perf_counter()
    sets = snap_points(rng, n_cells=1000, n_random=800, n_vertices=600, n_on=300, n_entrances=300)
    lat = np.concatenate([la for la, _ in sets.values()])
    lon = np.concatenate([lo for _, lo in sets.values()])
    splits = find_splits_r5(lat, lon)
    print(f"findSplit: {len(lat)} points, {int((splits[:, 0] < 0).sum())} unlinked ({time.perf_counter() - t0:.0f} s)")

    origins = isochrone_origins(rng, 6, 4) + [OUTSIDE, CHATELET]
    day = representative_weekday()
    departures = [dt.datetime.combine(day, dt.time(8, 0)), dt.datetime.combine(day + dt.timedelta(days=1), dt.time(1))]
    minutes = []
    for when in departures:
        m = isochrones.travel_time_matrix(origins, when, workers=1, source="r5")
        minutes.append(np.where(np.isnan(m), 255, m).astype(np.uint8))
        print(f"isochrones {when:%Y-%m-%d %H:%M}: {len(origins)} origins ({time.perf_counter() - t0:.0f} s)")
    minutes = np.stack(minutes)  # (departures, origins, cells)
    assert (minutes[:, len(origins) - 2] == 255).all(), "the outside origin reached something"
    np.savez_compressed(OUT, bundle=bundle.path_for("current").name, snap_lat=lat, snap_lon=lon, snap_rows=splits,
                        origins=np.array(origins), departures=np.array([d.isoformat() for d in departures]),
                        minutes=minutes)
    print(f"wrote {OUT} ({OUT.stat().st_size / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
