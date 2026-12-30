"""Generated platforms: a stop point misplaced along its track gets its platform slid along that track
(corrections/platform_shifts.csv)."""

import math

import pytest

from idf_transit import station_platforms as sp

LAT = 48.85
M_LON = sp.M_LAT * math.cos(math.radians(LAT))


@pytest.fixture
def tracks(monkeypatch):
    """One metro track: 500 m due east, then a bend to the north-east."""
    pts = [(2.30, LAT), (2.30 + 500 / M_LON, LAT), (2.30 + 800 / M_LON, LAT + 300 / sp.M_LAT)]
    monkeypatch.setattr(sp, "data", lambda: {"platforms": [], "tracks": [
        {"id": 1, "kind": "subway", "pts": pts, "nodes": [1, 2, 3], "tags": {}, "lines": ["2"]}]})
    return sp.Tracks(LAT)


def test_a_platform_slides_along_its_track(tracks):
    lon = 2.30 + 300 / M_LON  # the stop point, 5 m off the track
    x, y = tracks.slid(lon, LAT + 5 / sp.M_LAT, "subway", 75, "west", ["2"])
    assert (x - 2.30) * M_LON == pytest.approx(225, abs=0.1) and y == pytest.approx(LAT)
    x, y = tracks.slid(2.30 + 450 / M_LON, LAT, "subway", 150, "east", ["2"])  # 50 m to the bend, 100 m round it
    assert (x - 2.30) * M_LON == pytest.approx(500 + 100 / math.sqrt(2), abs=0.1)
    assert (y - LAT) * sp.M_LAT == pytest.approx(100 / math.sqrt(2), abs=0.1)
    assert tracks.slid(2.40, LAT, "subway", 75, "west", ["2"]) is None  # no track there


def test_the_shifts_are_villiers_alone():
    """Special cases are the maintainer's decision: Villiers' two lines, one train length west."""
    assert sp.shifts() == dict.fromkeys(("IDFM:22106", "IDFM:462988", "IDFM:22027", "IDFM:462987"), (1.0, "west"))
