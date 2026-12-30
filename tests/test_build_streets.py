"""The network build links stops into the streets as R5 does (ticket #45, step 3).

``netbuild.streets``: the base street layer (``idf_raptor.osm_streets``, tests/test_build_osm.py) with each network's
stops linked in Rust (``idf_raptor.link_stops``: R5's ``associateStops``), then the flags R5's networks get once
loaded here. On
every network the bundle's streets/ (vertices, edge pairs, lengths, geometry, flags, the step-free walks' flags, the
stop at each vertex) equal the R5-built reference bundles, array for array. A few seconds a network (more for the
step-free ones: their lifts).
"""

from __future__ import annotations

import re

import numpy as np
import pytest

from idf_transit.config import CACHE

REFERENCES = CACHE / "reference" / "bundles"
pytestmark = pytest.mark.needs("references")


def _references() -> list:
    return sorted(REFERENCES.glob("*-v*")) if REFERENCES.exists() else [None]  # skipped: missing data


@pytest.mark.parametrize("folder", _references(), ids=lambda p: p.name if p else "none")
def test_streets_are_r5s(folder):
    from idf_transit import netbuild
    from idf_transit.network import feed_file, network_file

    scenario = re.sub(r"-[0-9a-f]{16}-v\d+$", "", folder.name)
    if not feed_file(scenario).exists():
        pytest.skip(f"missing data: the timetable of {scenario} (idf-transit --scenario {scenario} bundle)")
    if network_file(scenario).stem[:16] not in folder.name:
        pytest.skip(f"{scenario}'s inputs changed since the reference was written")
    got = netbuild.streets(scenario)
    bad = []
    for f in sorted((folder / "streets").glob("*.npy")):
        want, have = np.load(f), np.asarray(got[f.stem])
        if want.dtype != have.dtype or want.shape != have.shape or not np.array_equal(want, have):
            bad.append(f.stem)
    assert not bad, f"{scenario}: {bad}"
