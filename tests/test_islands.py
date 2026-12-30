"""The walking islands are R5's (ticket #45, step 12).

``netbuild.find_islands`` (the base street layer in Rust, one walk from Châtelet) against ``r5_network.find_islands``
(R5's StreetRouter) on the same extract: the cleaned extract rebuilt without removing the recorded islands, so that
there are islands to find. R5 reads its copy of it (``r5_network.r5_osm``) into a street layer of its own, in a
scratch folder, with the stair pockets unlinkable as its networks have them once loaded. A JVM, ~3 min.
"""

from __future__ import annotations

import types

import pytest

pytestmark = [pytest.mark.jvm, pytest.mark.needs("gtfs")]


def test_islands_are_r5s(tmp_path, monkeypatch):
    from idf_transit import netbuild, network, r5_network, step_free

    monkeypatch.setattr(network, "ISLANDS", tmp_path / "none.txt")  # keep every island in the extract
    osm = network.fix_osm(dst=tmp_path / "with_islands.osm.pbf", force=True)
    rust = netbuild.find_islands(osm=osm)
    monkeypatch.setattr(r5_network, "STREETS", tmp_path / "streets")  # R5's street layer: scratch
    from idf_transit.jvm import import_r5py

    import_r5py()
    tn = r5_network.street_network(r5_network.r5_osm(osm))
    step_free.unlink_stair_pockets(tn)
    r5 = r5_network.find_islands(types.SimpleNamespace(_transport_network=tn))
    assert rust, "no island found: nothing compared"
    assert rust == r5
