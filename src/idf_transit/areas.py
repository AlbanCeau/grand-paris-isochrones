"""Areas and reach on the all-pairs matrix (allpairs.Matrix), shared by the pair and reach studies
(scripts/pair_speeds.py, station_reach.py, station_vs_paris.py, pc_job_reach.py, pc_worst_trips.py,
workplace_moves.py, l15_ring_pairs.py)."""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import scenarios
from .allpairs import UNREACHED  # noqa: F401  (minutes byte of an unreached pair)

ROWS = 1000  # matrix rows read at once (80 MB)
BAND_EDGES_KM = (0.5, 1, 2, 3, 4, 5, 6, 8, 10, 12, 15, 20, 25, 30)  # straight-line distance bands
BUDGETS = (30, 45, 60)  # minutes, for reach()


def inside_peripherique(g: pd.DataFrame) -> np.ndarray:
    """Grid cells whose centres are inside the Boulevard Périphérique (its inner carriageway in the roads layer,
    polygonized: 84 km²): Paris without the Bois de Boulogne and the Bois de Vincennes, whose few residents make
    département 75 18 km across."""
    import shapely

    from . import layers

    r = layers.load_roads()
    ring = shapely.ops.unary_union(list(r[r["name"] == "Boulevard Périphérique Intérieur"].to_crs(3035).geometry))
    poly = max(shapely.get_parts(shapely.polygonize(shapely.get_parts(ring))), key=lambda q: q.area)
    pts = shapely.points(g["x"].to_numpy() + 100.0, g["y"].to_numpy() + 100.0)
    return np.flatnonzero(shapely.contains(poly, pts))


def areas(g: pd.DataFrame, scenario: str) -> dict[str, tuple[np.ndarray, int | None]]:
    """Area -> (grid cell indices, time budget in minutes or None)."""
    dep = g["departement"].astype(str).to_numpy()
    out = {}
    for T in (45, 60, 75):
        c = pd.read_csv(scenarios.onehour_dir(scenario, T) / "cells.csv")
        out[f"city_{T}"] = (c.loc[c.in_set, "cell"].to_numpy(), T)
    out["paris"] = (np.flatnonzero(dep == "75"), None)
    out["paris_inside_peripherique"] = (inside_peripherique(g), None)
    out["petite_couronne"] = (np.flatnonzero(np.isin(dep, ["92", "93", "94"])), None)
    out["paris_and_petite_couronne"] = (np.flatnonzero(np.isin(dep, ["75", "92", "93", "94"])), None)
    return out


def reach(mx, origins: np.ndarray, pop: np.ndarray, jobs: np.ndarray, budgets=BUDGETS) -> np.ndarray:
    """Residents and jobs each origin (matrix rows) reaches within each budget: origins x budgets x
    {residents, jobs}. ``pop``, ``jobs``: per matrix position."""
    out = np.zeros((len(origins), len(budgets), 2))
    pj = np.stack([pop, jobs], 1).astype(np.float32)
    n = ROWS // 2
    for a in range(0, len(origins), n):
        m = np.asarray(mx.m[origins[a:a + n]])
        for k, T in enumerate(budgets):
            out[a:a + n, k] = (m <= T).astype(np.float32) @ pj
    return out
