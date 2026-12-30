"""GPE track geometry for display (ticket #19), on synthetic tracks: no OSM needed."""

from __future__ import annotations

import pytest

from idf_transit import gpe_tracks as g

# about 7.3 km per 0.1° of longitude, 11.1 km per 0.1° of latitude near Paris
A, B, C = (2.30, 48.80), (2.35, 48.80), (2.40, 48.80)


def test_gpe_ways():
    assert g.is_gpe_way({"railway": "construction", "construction": "subway", "name": "Ligne 17"})
    assert g.is_gpe_way({"railway": "subway", "name": "Ligne 15 Sud du Grand Paris Express"})
    assert g.is_gpe_way({"railway": "proposed", "proposed": "subway", "name": "Métro 16"})
    assert g.is_gpe_way({"railway": "construction", "construction": "subway"})  # unnamed metro works
    assert not g.is_gpe_way({"railway": "subway", "name": "Métro 13"})
    assert not g.is_gpe_way({"railway": "proposed", "proposed": "subway", "name": "Prolongement de la ligne 10"})
    assert g.is_gpe_way({"railway": "construction", "construction": "tram", "name": "Ligne 15"})  # named: kept


def test_path_follows_the_track_across_a_mapping_gap():
    # a bent track A -> (north) -> C, mapped as two ways with a 20 m gap, and no node near B's station
    bend = (2.35, 48.81)
    gap = (bend[0] + 0.0002, bend[1])  # ~15 m east
    graph = g.Graph([[A, bend], [gap, C]])
    pts, length = graph.path(A, C)
    assert pts[0] == pytest.approx(A) and pts[-1] == pytest.approx(C)
    assert any(abs(lat - 48.81) < 1e-9 for _, lat in pts)  # through the bend, not straight
    assert 7000 < length < 8500  # two ~3.8 km legs


def test_station_too_far_or_no_track():
    graph = g.Graph([[A, B]])
    assert graph.path(A, (2.35, 48.85)) is None  # 5.5 km from the track
    assert g.Graph([[A, B], [(2.38, 48.80), C]]).path(A, C) is None  # a 2 km gap is not a mapping gap


def test_kml_axis_only(tmp_path):
    kml = tmp_path / "x.kml"
    kml.write_text("<kml><Placemark><SimpleData name=\"niv_type\">Axe ligne</SimpleData>"
                   "<coordinates>2.3,48.8,0 2.31,48.81,0</coordinates></Placemark>"
                   "<Placemark><SimpleData name=\"niv_type\">Arrière gare</SimpleData>"
                   "<coordinates>2.3,48.8 2.29,48.79</coordinates></Placemark></kml>")
    assert g.kml_lines(kml) == [[(2.3, 48.8), (2.31, 48.81)]]


def test_section_coords_joins_and_reverses(monkeypatch):
    monkeypatch.setattr(g, "segments", lambda: {"X|Y": {"coords": [[0, 0], [1, 1], [2, 2]], "source": "osm"},
                                                "Z|Y": {"coords": [[4, 4], [3, 3], [2, 2]], "source": "straight"}})
    coords, sources = g.section_coords(("X", "Y", "Z"))
    assert coords == [[0, 0], [1, 1], [2, 2], [3, 3], [4, 4]] and sources == ["osm", "straight"]
