"""The engine against stock R5's stored answers on small networks built to be difficult (ticket #83). No Java, no data/.

Each folder of tests/data/parity holds a network (streets, timetable, points and requests) and what stock R5 answers on it
at each stage (r5.npz, scripts/make_parity_reference.py). ``parity.check`` builds the network with our engine and compares
the streets, the timetable, the links, the changes, the walks, the seconds at stops, then the minutes by every path. The
cases were chosen by the deliberate faults they catch (scripts/parity_faults.py).
"""

from __future__ import annotations

import hashlib
import json
import shutil

import numpy as np
import pytest

from idf_transit import parity

CASES = sorted(p for p in parity.CASES.glob("*") if (p / "r5.npz").exists())


@pytest.mark.parametrize("folder", CASES, ids=lambda p: p.name)
def test_same_as_r5(folder):
    assert parity.check(folder) == []


@pytest.mark.parametrize("folder", CASES, ids=lambda p: p.name)
def test_browser_same_as_r5(folder):
    """The same minutes from the browser's engine, in Node (a few seconds a case, more the first time: cargo builds it)."""
    from idf_transit import parity_web, static_site

    if not shutil.which("node") or not static_site.WASM_SIMD.exists():
        pytest.skip("needs Node, and the browser's engine built once (python -m idf_transit.parity_web)")
    assert parity_web.check(folder) == []


@pytest.mark.parametrize("folder", CASES, ids=lambda p: p.name)
def test_r5_answered_these_inputs(folder):
    """The stored answers are stock R5's, for the inputs beside them, and not trivial."""
    with np.load(folder / "r5.npz") as z:
        meta = json.loads(str(z["meta"]))
        minutes = [z[k] for k in z.files if k.endswith("_minutes")]
    assert meta["r5"] == "r5-v7.5.1-r5py-all.jar"
    assert meta["r5_sha256"] == "d50be106cadd7b636cfc0e209052767d7df570629f79fdf98ecd5cf5d2d89be7"
    for name, digest in meta["inputs"].items():
        assert hashlib.sha256((folder / name).read_bytes()).hexdigest() == digest, name
    reached = [(m < 2**31 - 1).any() for m in minutes]
    assert sum(reached) > len(reached) / 2
