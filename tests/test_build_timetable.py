"""The network build's timetable is R5's (ticket #45, step 2).

``idf_raptor.Timetable`` reads a GTFS feed as R5's gtfs-lib does and loads it as ``TransitLayer.loadFromGtfs``
does. On every network, its patterns, both days' trips (service days "span") and the lines equal the R5-built
reference bundles (data/cache/reference/bundles, step 0), array for array. About 10 s a network.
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


def _scenario(folder) -> str:
    return re.sub(r"-[0-9a-f]{16}-v\d+$", "", folder.name)


@pytest.mark.parametrize("folder", _references(), ids=lambda p: p.name if p else "none")
def test_timetable_is_r5s(folder):
    import idf_raptor

    from idf_transit.network import feed_file, network_file

    scenario = _scenario(folder)
    if not feed_file(scenario).exists():
        pytest.skip(f"missing data: the timetable of {scenario} (idf-transit --scenario {scenario} bundle)")
    if network_file(scenario).stem[:16] not in folder.name:
        pytest.skip(f"{scenario}'s inputs changed since the reference was written")
    settings = json.loads((folder / "settings.json").read_text())
    assert settings["service_days"] == "span"
    tt = idf_raptor.Timetable(str(feed_file(scenario)))
    pats = tt.patterns()
    bad = []

    def check(name, got, want):
        got = np.asarray(got)
        if got.dtype != want.dtype or got.shape != want.shape or not np.array_equal(got, want):
            bad.append(name)

    for day in sorted(p.name[len("transit-"):] for p in folder.glob("transit-*")):
        t = folder / f"transit-{day}"
        for k in ("pattern_offsets", "pattern_stops", "pickup", "dropoff", "stop_pattern_offsets", "stop_patterns"):
            check(f"{day}/{k}", pats[k], np.load(t / f"{k}.npy"))
        for k, v in tt.day(int(day), True).items():
            check(f"{day}/{k}", v, np.load(t / f"{k}.npy"))
    lines = folder / "lines"
    r = tt.routes()
    check("pattern_route", pats["pattern_route"], np.load(lines / "pattern_route.npy"))
    check("route_type", r["route_type"], np.load(lines / "route_type.npy"))
    # bundle.add_lines: Java nulls through Python's `or` and str()
    names = [s or long or i for s, long, i in zip(r["short_name"], r["long_name"], r["route_id"])]
    for k, v in (("route_name", names), ("route_color", [c or "" for c in r["color"]]),
                 ("route_agency", [a or "" for a in r["agency_name"]]), ("stop_name", [str(n) for n in tt.stop_names])):
        check(k, np.array(v, dtype=object), np.load(lines / f"{k}.npy", allow_pickle=True))
    assert not bad, f"{scenario}: {bad}"
