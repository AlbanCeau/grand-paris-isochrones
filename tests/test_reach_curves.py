"""idf_raptor.reach_curves (what writes the reach_*.f32 files next to the
matrices) against allpairs.reach_curves, its numpy reference."""

from __future__ import annotations

import idf_raptor
import numpy as np

from idf_transit import allpairs


def test_rust_equals_numpy_reference():
    rng = np.random.default_rng(3)
    M, n = 120, 5000
    minutes = rng.integers(0, M + 1, (200, n))  # M = beyond the cap
    minutes[:, :50] = M - 1  # the last counted minute
    minutes[7] = M  # an origin that reaches nothing
    weights = rng.gamma(0.5, 40.0, (2, n))  # residents, jobs: fractional, heavy-tailed
    weights[:, rng.random(n) < 0.3] = 0.0  # empty cells
    times = np.where(minutes >= M, np.nan, minutes).astype(np.float32)
    times[3, :10] = M + 5  # above the cap but not NaN
    minutes[3, :10] = M
    ref = allpairs.reach_curves(minutes, weights, M)
    got = idf_raptor.reach_curves(times, np.ascontiguousarray(weights), M)
    assert got.shape == ref.shape == (200, 2, M) and got.dtype == np.float32
    # both sum each minute in point order in float64, then the cumulative sum, then cast
    assert np.array_equal(got, ref)
    assert not got[7].any()
    assert (np.diff(got, axis=2) >= 0).all()
    np.testing.assert_allclose(got[:, :, -1], [[w[m < M].sum() for w in weights] for m in minutes], rtol=1e-6)
