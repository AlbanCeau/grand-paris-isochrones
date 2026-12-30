"""The network build's transit arrays are R5's (ticket #45, step 4).

``netbuild.transit``: the Rust timetable's patterns and day, the walking transfers found in Rust
(``idf_raptor.find_transfers``: R5's ``TransferFinder``, Trove's iteration order included where it breaks ties), a
step-free network's taken from its base network, then IDFM's transfer times. On every network, both days'
transit-<date>/ equal the R5-built reference bundles, array for array, and so does the stop count.
"""

from __future__ import annotations

import json
import re

import numpy as np
import pytest

from idf_transit.config import CACHE

REFERENCES = CACHE / "reference" / "bundles"
pytestmark = pytest.mark.needs("references")


def _references() -> list:
    return sorted(REFERENCES.glob("*-v*")) if REFERENCES.exists() else [None]  # skipped: missing data


@pytest.mark.parametrize("folder", _references(), ids=lambda p: p.name if p else "none")
def test_transit_is_r5s(folder):
    from idf_transit import netbuild, settings
    from idf_transit.network import feed_file, network_file

    scenario = re.sub(r"-[0-9a-f]{16}-v\d+$", "", folder.name)
    if not feed_file(scenario).exists():
        pytest.skip(f"missing data: the timetable of {scenario} (idf-transit --scenario {scenario} bundle)")
    if network_file(scenario).stem[:16] not in folder.name:
        pytest.skip(f"{scenario}'s inputs changed since the reference was written")
    settings.activate(scenario)
    meta = json.loads((folder / "settings.json").read_text())
    bad = []
    for t in sorted(folder.glob("transit-*")):
        day = t.name[len("transit-"):]
        got = netbuild.transit(scenario, int(day))
        if got.pop("n_stops") != meta[f"n_stops_{day}"]:
            bad.append(f"{day}/n_stops")
        for f in sorted(t.glob("*.npy")):
            want, have = np.load(f), np.asarray(got[f.stem])
            if want.dtype != have.dtype or want.shape != have.shape or not np.array_equal(want, have):
                bad.append(f"{day}/{f.stem}")
    assert not bad, f"{scenario}: {bad}"
