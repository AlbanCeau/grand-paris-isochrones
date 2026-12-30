"""SP1 (the maintainer's rule, NOTES.md 2026-12-22): a platform per line where IDFM shares one stop between lines on
separate tracks (station_platforms.compare_lines, corrections.split)."""

import io
import zipfile

import pandas as pd
import pytest

from idf_transit import corrections as c
from idf_transit import station_platforms as sp
from idf_transit.config import SOURCES

SAINT_MICHEL = "IDFM:monomodalStopPlace:44877"


def _zip(path, tables: dict[str, str]):
    with zipfile.ZipFile(path, "w") as z:
        for name, text in tables.items():
            z.writestr(name, text)


def _read(path, name):
    with zipfile.ZipFile(path) as z:
        return pd.read_csv(io.BytesIO(z.read(name)), dtype=str, keep_default_na=False)


@pytest.fixture
def feed(tmp_path):
    src = tmp_path / "src.zip"
    _zip(src, {
        "stops.txt": "stop_id,stop_name,stop_lat,stop_lon,location_type,parent_station\n"
                     "S,Gare,48.85,2.34,0,P\nE1,Accès,48.851,2.34,2,P\nM,Métro,48.852,2.34,0,Q\nP,Gare,48.85,2.34,1,\n"
                     "Q,Métro,48.852,2.34,1,\n",
        "pathways.txt": "pathway_id,from_stop_id,to_stop_id,pathway_mode,is_bidirectional,length,traversal_time\n"
                        "W1,E1,S,1,1,100,90\n",
        "transfers.txt": "from_stop_id,to_stop_id,transfer_type,min_transfer_time\nS,M,2,300\nM,S,2,360\n",
        "routes.txt": "route_id,route_short_name,route_type\nRB,B,2\nRC,C,2\nR4,4,1\n",
        "trips.txt": "route_id,service_id,trip_id\nRB,s,b1\nRC,s,c1\nRC,s,c2\nR4,s,m1\n",
        "stop_times.txt": "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
                          "b1,08:00:00,08:00:00,S,1\nc1,08:01:00,08:01:00,S,1\nc2,08:02:00,08:02:00,S,3\n"
                          "c2,08:00:00,08:00:00,X,1\nm1,08:00:00,08:00:00,M,1\n",
        "calendar.txt": "service_id,monday\ns,1\n",
    })
    return src


def test_split_moves_a_line_to_its_own_stop(feed, tmp_path, monkeypatch):
    monkeypatch.setattr(sp, "split_lines", lambda f: {"S": [{"lines": ["B"], "lon": 2.34, "lat": 48.85},
                                                            {"lines": ["C"], "lon": 2.341, "lat": 48.8505}]})
    dst = tmp_path / "dst.zip"
    r = c.split(feed, dst)
    new = "S" + sp.SPLIT_TAG + "C"
    assert r["new"] == {"S": [new]} and r["stop_times_moved"] == 2
    st0, st1 = _read(feed, "stop_times.txt"), _read(dst, "stop_times.txt")
    assert len(st0) == len(st1)  # no stop time lost or added
    trip_line = {"b1": "B", "c1": "C", "c2": "C", "m1": "4"}
    at = st1.assign(line=st1.trip_id.map(trip_line))
    assert set(at[at.stop_id == new].line) == {"C"} and set(at[at.stop_id == "S"].line) == {"B"}
    assert (st1.drop(columns="stop_id") == st0.drop(columns="stop_id")).all().all()  # only the stop ids change
    stops = _read(dst, "stops.txt").set_index("stop_id")
    assert stops.at[new, "parent_station"] == "P" and stops.at[new, "stop_name"] == "Gare"
    assert float(stops.at[new, "stop_lon"]) == pytest.approx(2.341)
    pw = _read(dst, "pathways.txt")
    assert {(a, b) for a, b in zip(pw.from_stop_id, pw.to_stop_id)} == {("E1", "S"), ("E1", new)}
    tr = _read(dst, "transfers.txt")
    pairs = {(a, b): t for a, b, t in zip(tr.from_stop_id, tr.to_stop_id, tr.min_transfer_time)}
    assert {("S", "M"), ("M", "S"), (new, "M"), ("M", new), ("S", new), (new, "S")} == set(pairs)  # none lost
    assert pairs[(new, "M")] == "300" and pairs[("M", new)] == "360"  # IDFM's declared, until the rule re-times
    for name in ("routes.txt", "trips.txt", "calendar.txt"):
        assert _read(dst, name).equals(_read(feed, name))


def test_split_ids_name_their_stop_and_lines():
    assert sp.split_of(SAINT_MICHEL + sp.SPLIT_TAG + "C") == (SAINT_MICHEL, ["C"])
    assert sp.split_of("IDFM:22137") is None


def test_apart_sees_crossing_platforms_apart():
    a = [(2.3440, 48.8530), (2.3470, 48.8530)]  # about 220 m east-west
    b = [(2.3455, 48.8520), (2.3455, 48.8540)]  # about 220 m north-south, crossing it
    assert sp.apart(a, b) > 100
    assert sp.apart(a, [(x, y + 0.0001) for x, y in a]) == pytest.approx(11.1, abs=0.5)  # side by side, 11 m


@pytest.mark.needs("gtfs")
def test_saint_michel_b_and_c_split_with_c_on_its_own_track():
    cmp = sp.compare_lines(SOURCES["gtfs"].path)
    g = cmp[SAINT_MICHEL]
    assert [x["lines"] for x in g["groups"]] == [["B"], ["C"]]
    T = sp.Tracks()
    for grp in g["groups"]:
        mid = grp["line"][len(grp["line"]) // 2]
        nb = T.nearest(*mid, "rail", grp["lines"], strict=True)
        assert nb is not None and nb[0] < 1.0  # on a track of the line's own OSM route


@pytest.mark.needs("gtfs")
def test_platforms_on_one_track_are_not_split():
    cmp = sp.compare_lines(SOURCES["gtfs"].path)
    by_name = {"Pantin": "IDFM:monomodalStopPlace:43176", "Cergy le Haut": "IDFM:monomodalStopPlace:43104",
               "Saint-Cyr": "IDFM:monomodalStopPlace:46990"}
    for name, sid in by_name.items():
        assert len(cmp[sid]["groups"]) == 1, name


def _split_built() -> bool:
    src = SOURCES["gtfs"].path
    return src.exists() and c.split_path(src).exists()


@pytest.mark.skipif(not _split_built(), reason="missing data: the split feed (corrections.split_feed)")
def test_saint_michel_platforms_are_osm_s_and_the_change_is_ruled():
    split = c.split_path(SOURCES["gtfs"].path)
    gen = sp.generated(split)
    b, cc = gen[SAINT_MICHEL], gen[SAINT_MICHEL + sp.SPLIT_TAG + "C"]
    assert b["lines"] == ["B"] and cc["lines"] == ["C"]
    assert b.get("osm") and cc.get("osm") and not set(map(tuple, map(tuple, b["osm"]))) & set(map(tuple, map(tuple, cc["osm"])))
    from idf_transit.depth import access_depths

    dep = access_depths(split).set_index("stop_id").depth_m
    assert dep[SAINT_MICHEL] == 13.5 and dep[SAINT_MICHEL + sp.SPLIT_TAG + "C"] == 4.5 and dep["IDFM:22137"] == 13.5
    tr = _read(split, "transfers.txt")
    sib = tr[(tr.from_stop_id.str.split(sp.SPLIT_TAG).str[0] == SAINT_MICHEL)
             & (tr.to_stop_id.str.split(sp.SPLIT_TAG).str[0] == SAINT_MICHEL) & (tr.from_stop_id != tr.to_stop_id)]
    assert len(sib) == 2  # B -> C and C -> B, re-timed by the transfer rule in the corrected feed
    ruled = c.rule_transfers(None, None, sib, gen, access_depths(split))
    assert (ruled.min_transfer_time.astype(int) > 60).all()


@pytest.mark.needs("gtfs")
def test_gare_du_nord_splits_by_level():
    """B and D under the street share a platform, H and K at the surface another (the maintainer, 2026-12-22)."""
    g = sp.compare_lines(SOURCES["gtfs"].path)["IDFM:monomodalStopPlace:462394"]
    assert sorted(x["lines"] for x in g["groups"]) == [["B", "D"], ["H", "K"]]
    assert g["under"] == ["B", "D"]


def test_underground_is_most_of_the_stretch():
    assert sp.underground([{"tunnel": "yes"}, {"layer": "-1"}, {}])
    assert not sp.underground([{"tunnel": "yes"}, {}, {"bridge": "yes"}])  # a road bridge over a short stretch
    assert not sp.underground([])
