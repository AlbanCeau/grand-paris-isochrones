"""Weighted statistics shared by the analysis scripts (cells weighted by residents or jobs).

Two weighted quantiles, which differ and are not interchangeable:

- ``wquantile``: the lower weighted quantile, a value of the sample: the first value, in
  sorted order, at which the cumulative weight reaches q of the total;
- ``wquantile_mid``: interpolated between the midpoints of each value's weight (each value
  stands at the middle of its own weight), so it can fall between two values.
"""

from __future__ import annotations

import numpy as np


def wquantile(v, w, q: float) -> float:
    """The lower weighted quantile of ``v`` (weights ``w``): NaN when there is no weight.
    NaN values sort last and keep their weight."""
    v, w = np.asarray(v), np.asarray(w)
    o = np.argsort(v, kind="stable")
    c = np.cumsum(w[o])
    if not len(c) or c[-1] <= 0:
        return float("nan")
    return float(v[o][min(np.searchsorted(c, q * c[-1]), len(c) - 1)])  # rounding at q = 1


def wmedian(v, w) -> float:
    """``wquantile`` at 0.5."""
    return wquantile(v, w, 0.5)


def weighted_medians(v: np.ndarray, w: np.ndarray) -> np.ndarray:
    """``wmedian`` of each column of v (cells x columns), weights w per cell."""
    return np.array([wmedian(v[:, j], w) for j in range(v.shape[1])])


def wquantile_mid(v, w, q: float) -> float:
    """The weighted quantile interpolated between the midpoints of the values' weights.
    Values that are not finite and zero weights are left out."""
    v, w = np.asarray(v, float), np.asarray(w, float)
    ok = np.isfinite(v) & (w > 0)
    v, w = v[ok], w[ok]
    i = np.argsort(v)
    c = np.cumsum(w[i]) - 0.5 * w[i]
    return float(np.interp(q * w.sum(), c, v[i]))


def wmean(v, w) -> float:
    """The weighted mean: NaN when there is no weight."""
    v, w = np.asarray(v, float), np.asarray(w, float)
    return float((v * w).sum() / w.sum()) if w.sum() > 0 else float("nan")
