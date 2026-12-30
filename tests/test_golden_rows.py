"""Today's engine must reproduce the stored all-pairs rows of the current network.

- Matrix rows from the bundle (no JVM, a few seconds; what ``allpairs`` computes them with, ticket #45 step 6):
  ``on_foot.rows`` (``Bundle.matrix_rows``, then the walk all the way) at fixed matrix rows equals the stored rows (cells
  by stop medians, the default).
- Bundle path (no JVM, a few seconds): ``bundle.load("current").travel_times``
  at fixed matrix cells equals the stored rows (cells as centres).
- Java path (``jvm``, about a minute): ``isochrones.travel_time_matrix`` at
  fixed matrix cells equals them too. This covers the default model (IDFM
  transfers, station entrances, span service days), which the R5 identity
  checks (R5's own model) don't.

The matrix is opened read-only.
"""

from __future__ import annotations

import datetime as dt
import json

import numpy as np
import pytest

from idf_transit import allpairs

pytestmark = pytest.mark.needs("matrices", "grid")


def _matrix() -> allpairs.Matrix:
    """The matrix of the network and cell model in use (read only; packed or plain)."""
    return allpairs.Matrix.open()


def _rows(n: int) -> np.ndarray:
    """Fixed matrix rows spread over the matrix (same every run)."""
    return np.linspace(0, _matrix().n - 1, n).astype(np.int64)


def _stored(rows: np.ndarray) -> np.ndarray:
    return np.asarray(_matrix().m[rows])


def _as_bytes(full: np.ndarray) -> np.ndarray:
    """Minutes to every grid cell -> the matrix's bytes (255 beyond 120 min)."""
    tc = full[..., allpairs.cells()]
    return np.where(np.isnan(tc) | (tc >= 120), allpairs.UNREACHED, tc).astype(np.uint8)


def _origins(rows: np.ndarray) -> list[tuple[float, float]]:
    from idf_transit.isochrones import grid_destinations

    pts = grid_destinations()
    c = allpairs.cells()[rows]
    return list(zip(pts.geometry.y.to_numpy()[c], pts.geometry.x.to_numpy()[c]))


@pytest.mark.needs("bundle")
def test_bundle_matrix_rows_reproduce_stored_rows():
    from idf_transit import bundle, on_foot
    from idf_transit.settings import current

    if current().model.cells != "stops":
        pytest.skip("matrix rows by stop medians (the default cell model)")
    mx = _matrix()
    rows = _rows(64)
    got = on_foot.rows(bundle.load("current"), mx.spec.departure, allpairs.cells()[rows], allpairs.cells(), mx.max_minutes)
    assert (got == _stored(rows)).all()


@pytest.mark.needs("bundle")
def test_bundle_reproduces_stored_rows():
    from idf_transit import bundle, on_foot
    from idf_transit.settings import current

    if current().model.cells != "centre":
        pytest.skip("a matrix row leaves a cell by its stop medians; the bundle routes from a point (IDF_CELLS=centre)")
    b = bundle.load("current")
    rows = _rows(8)
    got = np.stack([_as_bytes(b.travel_times(la, lo, _matrix().spec.departure)) for la, lo in _origins(rows)])
    got = on_foot.all_the_way(b, got, allpairs.cells()[rows], allpairs.cells())
    assert (got == _stored(rows)).all()


@pytest.mark.jvm
def test_java_path_reproduces_stored_rows():
    from idf_transit import config
    from idf_transit.isochrones import travel_time_matrix

    if config.SCENARIO != "current":
        pytest.skip("the current network only")
    rows = _rows(16)
    trip = dt.timedelta(minutes=120)
    got = _as_bytes(travel_time_matrix(_origins(rows), _matrix().spec.departure, max_time=trip, direct_walk=trip,
                                       origin_cells=allpairs.cells()[rows].tolist(), source="r5"))
    assert (got == _stored(rows)).all()
