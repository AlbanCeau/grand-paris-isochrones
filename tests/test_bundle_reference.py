"""The Java-free query path against stored R5 answers (no JVM, a few seconds).

tests/data/r5_reference_current.npz (scripts/make_test_reference.py) holds, for
the current network: R5's findSplit at about 3,000 points, and the Java path's
minutes to all 304k grid cells from 12 origins at 08:00 and at 01:00 the next
night (span service days), including an origin outside the street network.

It pins today's R5 answers for one network: after a GTFS or network update the
bundle's name changes and this skips until the generator is re-run. It is not
a substitute for scripts/verify_bundle.py when the engine changes.
"""

from __future__ import annotations

import datetime as dt

import numpy as np
import pytest
from conftest import REFERENCE

pytestmark = pytest.mark.needs("bundle", "reference")


@pytest.fixture(scope="module")
def ref():
    from idf_transit import bundle

    z = dict(np.load(REFERENCE))
    if str(z["bundle"]) != bundle.path_for("current").name:
        pytest.skip(f"reference for {z['bundle']}, bundle is {bundle.path_for('current').name}: "
                    "re-run scripts/make_test_reference.py --overwrite")
    return z


@pytest.fixture(scope="module")
def current_bundle():
    from idf_transit import bundle, settings

    with pytest.MonkeyPatch.context() as mp:  # module scope: runs before the per-test settings guard
        mp.setattr(settings, "_CURRENT", [settings.Settings()])
        return bundle.load("current")  # the reference is the Java path at the model's boarding wait (ticket #52)


def test_reference_is_not_trivial(ref):
    m = ref["minutes"]
    assert m.shape[:2] == (2, len(ref["origins"])) and (ref["snap_rows"][:, 0] < 0).any()
    assert (m[:, -2] == 255).all()  # the origin outside the street network
    assert (m[:, :-2] < 255).any(axis=2).all()  # the others reach something
    assert (m[0] != m[1]).any()  # night is not the morning


def test_find_splits_are_r5s(ref, current_bundle):
    got = current_bundle.snapper.find_splits(np.ascontiguousarray(ref["snap_lat"], float),
                                             np.ascontiguousarray(ref["snap_lon"], float))
    bad = np.flatnonzero((got != ref["snap_rows"]).any(axis=1))
    assert not len(bad), f"{len(bad)} points differ, first {bad[:5].tolist()}"


@pytest.mark.parametrize("d", [0, 1], ids=["08:00", "01:00 next day"])
def test_travel_times_are_the_java_paths(ref, current_bundle, d):
    when = dt.datetime.fromisoformat(str(ref["departures"][d]))
    for i, (la, lo) in enumerate(ref["origins"]):
        m = current_bundle.travel_times(float(la), float(lo), when)
        got = np.where(np.isnan(m), 255, m).astype(np.uint8)
        assert (got == ref["minutes"][d, i]).all(), f"origin {i} ({la:.5f}, {lo:.5f}) at {when}"


@pytest.mark.parametrize("d", [0, 1], ids=["08:00", "01:00 next day"])
def test_cpu_click_on_threads_is_the_java_paths(ref, current_bundle, d):
    """The live map's CPU click, its propagation on every core (``threads=0``, ticket #46), gives R5's minutes."""
    when = dt.datetime.fromisoformat(str(ref["departures"][d]))
    gpu, current_bundle._gpu = current_bundle._gpu, False  # the CPU path (Bundle._use_gpu decides once)
    try:
        for i, (la, lo) in enumerate(ref["origins"]):
            m = current_bundle.travel_times(float(la), float(lo), when, threads=0)
            got = np.where(np.isnan(m), 255, m).astype(np.uint8)
            assert (got == ref["minutes"][d, i]).all(), f"origin {i} ({la:.5f}, {lo:.5f}) at {when}"
    finally:
        current_bundle._gpu = gpu
