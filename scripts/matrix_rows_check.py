"""All-pairs rows from a bundle against the stored (published) matrix: the check that a network build changes no
travel time (ticket #45). ``--bundle``: a bundle folder written elsewhere (a build's output, scripts/measure_build.py),
default the scenario's. Rows spread evenly over the matrix; each must equal the stored row, byte for byte.

    uv run python scripts/matrix_rows_check.py --scenario current-stepfree --bundle outputs/check45/<name> [--rows 512]
"""

from __future__ import annotations

import argparse
import sys
import time

import numpy as np


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--scenario", default="current")
    p.add_argument("--bundle", help="a bundle folder (default: the scenario's)")
    p.add_argument("--rows", type=int, default=512)
    a = p.parse_args()
    from idf_transit import allpairs, bundle, settings

    settings.activate(a.scenario)
    mx = allpairs.Matrix.open()
    cells = allpairs.cells()
    rows = np.linspace(0, mx.n - 1, a.rows).astype(np.int64)
    if not np.asarray(mx.done)[rows].all():
        print(f"the stored matrix of {a.scenario} lacks some of these rows")
        return 2
    b = bundle.Bundle(a.bundle or bundle.path_for(a.scenario))
    t, bad, cells_bad = time.perf_counter(), 0, 0
    for s in range(0, len(rows), 512):
        r = rows[s:s + 512]
        got = b.matrix_rows(cells[r], cells, mx.spec.departure)
        m = np.where(np.isnan(got) | (got >= mx.max_minutes), allpairs.UNREACHED, got).astype(np.uint8)
        diff = m != np.asarray(mx.m[r])
        bad += int(diff.any(axis=1).sum())
        cells_bad += int(diff.sum())
    el = time.perf_counter() - t
    print(f"{a.scenario}: {len(rows) - bad}/{len(rows)} rows identical to the stored matrix, {cells_bad} cells differ "
          f"({el:.0f} s, {el / len(rows) * 1000:.1f} ms a row)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
