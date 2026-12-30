"""Access headline of a network: residents and jobs reachable within 30, 45 and
60 min from each populated cell, for the median and average resident, from the
reach curves stored next to its matrix (no routing, no JVM).

    uv run python scripts/access_summary.py [--scenario current-stepfree] [--matrix data/cache/allpairs/<key>]

``--matrix``: any matrix folder (an older model's, still on disk), labelled
with ``--label``. Writes results/access/<scenario or label>.json.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

from idf_transit import allpairs, results, settings
from idf_transit.census import load_grid
from idf_transit.stats import wmedian

MINUTES = (30, 45, 60)


def summary(folder: Path) -> dict:
    s = json.loads((folder / "settings.json").read_text())
    n, M = s["cells"], s["max_minutes"]
    if not (folder / "reach_done.npy").exists() or not np.load(folder / "reach_done.npy").all():
        raise SystemExit(f"{folder}: reach curves incomplete (idf-transit allpairs)")
    reach = np.memmap(folder / "reach.f32", np.float32, "r", shape=(n, 2, M))
    pop = load_grid()["pop"].to_numpy(float)[allpairs.cells()]
    out = {"network": s["network"][:16], "cells": n, "residents": round(float(pop.sum()))}
    for T in MINUTES:
        for w, name in ((0, "residents"), (1, "jobs")):
            v = np.asarray(reach[:, w, T - 1], float)
            out[f"{name}_{T}min_median"] = round(wmedian(v, pop))
            out[f"{name}_{T}min_mean"] = round(float((v * pop).sum() / pop.sum()))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--matrix", type=Path, help="a matrix folder instead of the scenario's")
    ap.add_argument("--label", help="results name for --matrix")
    settings.add_arguments(ap)
    a = ap.parse_args()
    s = settings.from_arguments(a)
    folder = a.matrix or allpairs.path_for(allpairs.settings(scenario=s.scenario))
    h = summary(folder)
    name = a.label or s.scenario
    path = results.record(f"access/{name}", h, matrix=folder.name)
    for k, v in h.items():
        print(f"{k:28s} {v:>12,}" if isinstance(v, int) else f"{k:28s} {v}")
    print("→", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
