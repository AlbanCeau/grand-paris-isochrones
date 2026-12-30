"""Is inner Paris better equipped per resident because it has more venues or fewer people?

venues per resident = venues per km² / residents per km². For zones from the common reach
(scripts/common_reach.py: the time within which half of the region's residents reach a
tile) and the rest of Paris / petite couronne / grande couronne: area (tiles with residents
or jobs), residents, jobs and venues per km², venues per 10k residents and per 10k
residents + jobs, and the split of the gap with the petite couronne into its two factors
(log ratios: venue density minus resident density).

    uv run python scripts/venue_density.py

Writes outputs/venues/density.json.
"""

from __future__ import annotations

import json
import sys

import numpy as np

from idf_transit.census import load_grid
from idf_transit.config import OUTPUTS
from idf_transit.venues import counts


def main() -> int:
    g = load_grid()
    pop, jobs = g["pop"].to_numpy(float), g["jobs"].to_numpy(float)
    dep = g["departement"].astype(str).to_numpy()
    v = counts(g)
    ven = (v["osm"] + v["sirene"]).astype(float)
    p50 = np.nan_to_num(np.load(OUTPUTS / "common_reach" / "current.npz")["p50_min"], nan=999)
    lived = (pop > 0) | (jobs > 0)
    paris, pc = dep == "75", np.isin(dep, ("92", "93", "94"))
    zones = {
        "core: half the region within 55 min": p50 <= 55,
        "55-60 min": (p50 > 55) & (p50 <= 60),
        "60-65 min": (p50 > 60) & (p50 <= 65),
        "rest of Paris (beyond 65 min)": paris & (p50 > 65),
        "petite couronne (beyond 65 min)": pc & (p50 > 65),
        "grande couronne": ~paris & ~pc,
    }
    rows = {}
    for name, z in zones.items():
        m = z & lived
        km2 = m.sum() * 0.04
        r = {"km2": round(km2, 1), "residents": round(pop[m].sum()), "jobs": round(jobs[m].sum()),
             "venues": int(ven[m].sum()), "residents_per_km2": pop[m].sum() / km2, "jobs_per_km2": jobs[m].sum() / km2,
             "venues_per_km2": ven[m].sum() / km2, "venues_per_10k_residents": ven[m].sum() / pop[m].sum() * 1e4,
             "venues_per_10k_residents_jobs": ven[m].sum() / (pop[m] + jobs[m]).sum() * 1e4}
        rows[name] = r
    ref = rows["petite couronne (beyond 65 min)"]
    print(f"{'zone':36s}{'km²':>6s}{'res/km²':>9s}{'jobs/km²':>9s}{'venues/km²':>11s}{'per 10k res':>12s}"
          f"{'per 10k res+jobs':>17s}   gap vs petite couronne: venue density x / resident density x")
    for name, r in rows.items():
        vx, rx = r["venues_per_km2"] / ref["venues_per_km2"], r["residents_per_km2"] / ref["residents_per_km2"]
        r["vs_pc_venue_density_x"], r["vs_pc_resident_density_x"] = round(vx, 2), round(rx, 2)
        r["vs_pc_per_resident_x"] = round(vx / rx, 2)
        print(f"{name:36s}{r['km2']:6.0f}{r['residents_per_km2']:9.0f}{r['jobs_per_km2']:9.0f}{r['venues_per_km2']:11.1f}"
              f"{r['venues_per_10k_residents']:12.1f}{r['venues_per_10k_residents_jobs']:17.1f}"
              f"   venues/km² x{vx:5.1f}, residents/km² x{rx:4.2f} -> per resident x{vx / rx:4.1f}")
    # inside inner Paris: the core vs the next ring (the core has fewer residents per km²)
    a, b = rows["core: half the region within 55 min"], rows["55-60 min"]
    vx, rx = a["venues_per_km2"] / b["venues_per_km2"], a["residents_per_km2"] / b["residents_per_km2"]
    share = np.log(vx) / (np.log(vx) - np.log(rx))
    print(f"\ncore vs 55-60 min ring: venues/km² x{vx:.2f}, residents/km² x{rx:.2f} -> per resident x{vx / rx:.2f}: "
          f"{share:.0%} of it from more venues, {1 - share:.0%} from fewer residents (log split)")
    rows["core_vs_ring"] = {"venue_density_x": vx, "resident_density_x": rx, "share_more_venues": share}
    d = OUTPUTS / "venues"
    d.mkdir(parents=True, exist_ok=True)
    (d / "density.json").write_text(json.dumps(rows, indent=1, default=float))
    print(f"-> {d / 'density.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
