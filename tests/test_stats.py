"""idf_transit.stats gives the same numbers as the copies the scripts had before (2026-12-18), on random
samples with ties, zero weights and integer weights: moving them changed no result."""

from __future__ import annotations

import numpy as np
import pytest

from idf_transit import stats


# The scripts' former copies, verbatim but for the names.
def lower_cumshare(v, w, q):  # gpe_centrality.wq
    o = np.argsort(v)
    c = np.cumsum(w[o]) / w.sum()
    return float(v[o][np.searchsorted(c, q)])


def lower_cumshare_clamped(v, w, q):  # l15_south_sideways.wquant
    v, w = np.asarray(v, float), np.asarray(w, float)
    o = np.argsort(v, kind="stable")
    c = np.cumsum(w[o]) / w.sum()
    return float(v[o][min(np.searchsorted(c, q), len(v) - 1)])


def lower_cumsum(v, w, q):  # l15_south_gaps.wquantile
    o = np.argsort(v, kind="stable")
    c = np.cumsum(w[o])
    return float(v[o][np.searchsorted(c, q * c[-1])])


def median_unstable(v, w):  # east_west.wmedian
    o = np.argsort(v)
    c = np.cumsum(w[o])
    return float(v[o][np.searchsorted(c, c[-1] / 2)]) if len(v) and c[-1] > 0 else float("nan")


def median_halfsum(x, w):  # l15_south_local.wmedian
    x, w = np.asarray(x, float), np.asarray(w, float)
    if w.sum() <= 0:
        return float("nan")
    k = np.argsort(x)
    return float(x[k][np.searchsorted(np.cumsum(w[k]), w.sum() / 2)])


def column_medians(v, w):  # access_curves / journey_anatomy.weighted_medians
    out = np.empty(v.shape[1])
    for j in range(v.shape[1]):
        o = np.argsort(v[:, j], kind="stable")
        c = np.cumsum(w[o])
        out[j] = v[o[np.searchsorted(c, c[-1] / 2)], j]
    return out


def mid(v, w, q):  # station_vs_paris.wquantile (pc_job_reach.wq without the filter)
    ok = np.isfinite(v) & (w > 0)
    v, w = v[ok], w[ok]
    i = np.argsort(v)
    c = np.cumsum(w[i]) - 0.5 * w[i]
    return float(np.interp(q * w.sum(), c, v[i]))


def samples(n=300):
    rng = np.random.default_rng(18122026)
    for k in range(n):
        size = int(rng.integers(1, 400))
        v = rng.integers(0, 30 if k % 2 else 1000, size).astype(float)  # many ties on odd k
        w = rng.integers(0, 50, size).astype(float) if k % 3 else rng.random(size) * 1000
        w[rng.random(size) < 0.2] = 0
        if w.sum() == 0:
            w[0] = 1.0
        yield v, w


QS = (0.1, 0.25, 0.5, 0.75, 0.9)


def test_lower_quantile_matches_the_former_copies():
    for v, w in samples():
        for q in QS:
            got = stats.wquantile(v, w, q)
            assert got == lower_cumsum(v, w, q) == lower_cumshare(v, w, q) == lower_cumshare_clamped(v, w, q)
        assert stats.wmedian(v, w) == median_unstable(v, w) == median_halfsum(v, w)


def test_column_medians_match():
    rng = np.random.default_rng(1)
    for v, w in samples(50):
        m = np.stack([v, rng.permutation(v), np.round(v / 7)], 1)
        np.testing.assert_array_equal(stats.weighted_medians(m, w), column_medians(m, w))


def test_mid_quantile_matches():
    for v, w in samples():
        v = v.copy()
        v[:: 17] = np.nan
        if not (np.isfinite(v) & (w > 0)).any():
            continue
        for q in QS:
            assert stats.wquantile_mid(v, w, q) == mid(v, w, q)


def test_edges():
    assert np.isnan(stats.wquantile([], [], 0.5))
    assert np.isnan(stats.wmedian([1.0, 2.0], [0.0, 0.0]))
    assert stats.wquantile([1.0, 2.0, 3.0], [1.0, 1.0, 1.0], 1.0) == 3.0
    assert np.isnan(stats.wmean([1.0], [0.0]))
    assert stats.wmean([1.0, 3.0], [1.0, 3.0]) == pytest.approx(2.5)
