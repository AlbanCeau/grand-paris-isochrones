"""The bundle written without a JVM is R5's (ticket #45, step 5).

``bundle.build`` (``netbuild.build``) then ``bundle.add_cells``, into a temporary folder, for the current network:
every file equals the R5-built reference bundle's (tests/data/engine45/bundles.json), settings.json included. The
other networks: ``scripts/measure_build.py --rust --scenario <name>`` (the same check, timed). ~30 s.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

REF = Path(__file__).parent / "data" / "engine45" / "bundles.json"
pytestmark = pytest.mark.needs("references")


def test_current_bundle_is_r5s(tmp_path, monkeypatch):
    from idf_transit import bundle, netbuild, settings

    settings.activate("current")
    name = bundle.path_for("current").name
    recorded = json.loads(REF.read_text())["bundles"]
    if name not in recorded:
        pytest.skip(f"{name}: the current network's inputs changed since the references were recorded")
    out = netbuild.build("current", out=tmp_path / name, force=True)
    bundle.add_cells(out)
    have = bundle.digests(out)  # the packed stop times as the arrivals.npy and departures.npy they stand for
    want = recorded[name]
    assert sorted(have) == sorted(want)
    assert [k for k in want if have[k] != want[k]] == []
