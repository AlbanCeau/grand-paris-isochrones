"""The street layer is R5's (ticket #45, step 11).

``idf_raptor.osm_streets`` (``StreetLayer.loadFromOsm`` in Rust, without park-and-ride) of the OSM extract in use:
its vertices, edge pairs, lengths, OSM ids, geometry and flags equal R5's street layer of the extract without its
park_ride tags (``r5_network.r5_osm``), as ``r5_network.export_base_streets`` exports it, array for array. ~3 s.
"""

from __future__ import annotations

import numpy as np
import pytest

pytestmark = pytest.mark.needs("references")


def test_streets_are_r5s():
    import idf_raptor

    from idf_transit.network import osm_path
    from idf_transit.r5_network import base_streets_file, r5_osm_file

    osm = osm_path()
    copy = r5_osm_file(osm)
    if not copy.exists() or not base_streets_file(copy).exists():
        pytest.skip("missing data: R5's street layer of the extract isn't exported (r5_network.export_base_streets(): a JVM)")
    got = idf_raptor.osm_streets(str(osm))
    counts = got.pop("counts")
    assert counts["missing_nodes"] == 0
    with np.load(base_streets_file(copy)) as z:
        want = {k: z[k] for k in z.files}
    assert sorted(got) == sorted(want)
    bad = [k for k in want if want[k].dtype != got[k].dtype or not np.array_equal(want[k], got[k])]
    assert not bad
