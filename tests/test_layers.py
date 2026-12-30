"""The map's lines and stations follow the timetable (layers.load_dated): made again when it changed, left alone otherwise."""

import csv
import io
import json
import zipfile

import geopandas as gpd
import pytest
from shapely.geometry import Point

from idf_transit import layers, network, versions


@pytest.fixture
def layer(tmp_path, monkeypatch):
    """A layer and what it is made from today: ``made`` counts the times it is made, ``again`` is another process."""
    today, made, path = {"layers.VERSION": "1", "IDFM's timetable": "a"}, [], tmp_path / "transit_stations.parquet"
    monkeypatch.setattr(versions, "map_layers", lambda: dict(today))
    monkeypatch.setattr(layers, "_READ", set())
    monkeypatch.setattr(network, "SERVED", {})

    def build():
        made.append(today["IDFM's timetable"])
        layers._put(gpd.GeoDataFrame({"name": [made[-1]]}, geometry=[Point(2, 48)], crs=4326), path, dict(today))

    def load(again=True):
        if again:
            layers._READ.clear()
        return layers.load_dated(path, build)["name"][0]

    return today, made, load, path


def test_a_new_timetable_makes_the_layer_again(layer):
    today, made, load, path = layer
    assert [load(), load()] == ["a", "a"] and made == ["a"]  # another process, the same file: nothing to do
    today["IDFM's timetable"] = "b"
    assert load(again=False) == "a"  # a process keeps what it has read
    assert [load(), load()] == ["b", "b"] and made == ["a", "b"]
    today["layers.VERSION"] = "2"
    load()
    assert len(made) == 3 and sorted(p.name for p in path.parent.iterdir()) == ["transit_stations.parquet", "transit_stations.source"]


def test_a_layer_from_before_the_record_is_made_again(layer):
    _, made, load, path = layer
    load()
    path.with_suffix(".source").unlink()
    load()
    assert len(made) == 2


def test_the_live_map_with_earlier_networks_keeps_its_lines(layer, monkeypatch):
    today, made, load, _ = layer
    load()
    today["IDFM's timetable"] = "b"
    monkeypatch.setattr(network, "SERVED", {"current": "an earlier timetable"})
    assert load() == "a" and made == ["a"]


def test_without_idfms_file_the_layer_there_stays(layer):
    today, made, load, _ = layer
    load()
    today["IDFM's timetable"] = versions.MISSING
    assert load() == "a" and made == ["a"]


def test_the_drawing_follows_the_lines(tmp_path, monkeypatch):
    """The lines made again are drawn again in the same call: the drawing used to be compared with the lines of before."""
    calls = []
    for name in ("LINES", "STATIONS", "LINES_DRAWN", "STATIONS_DRAWN"):
        monkeypatch.setattr(layers, name, tmp_path / name)
    (tmp_path / "LINES_DRAWN").write_text("old")
    monkeypatch.setattr(layers, "load_lines", lambda: (tmp_path / "LINES").write_text("new"))
    monkeypatch.setattr(layers, "load_stations", lambda: None)
    monkeypatch.setattr(layers, "build_drawn", lambda: calls.append("drawn"))
    monkeypatch.setattr(layers.gpd, "read_parquet", lambda f: None)
    import os

    os.utime(tmp_path / "LINES_DRAWN", (1, 1))
    layers.load_lines_drawn()
    assert calls == ["drawn"]


@pytest.mark.needs("bundle", "gtfs")
def test_the_map_has_every_line_and_station_the_model_runs():
    """Against the current network's own timetable: its metros, trains and trams, and the stations they stop at."""
    with zipfile.ZipFile(network.feed_file("current")) as z:
        table = lambda n: csv.DictReader(io.TextIOWrapper(z.open(n), "utf-8-sig"))  # noqa: E731
        agency = {r["agency_id"]: r["agency_name"] for r in table("agency.txt")}
        kind = {r["route_id"]: layers._classify(r | {"agency_name": agency.get(r["agency_id"])}) for r in table("routes.txt")}
        run = {t["route_id"] for t in table("trips.txt") if kind[t["route_id"]]}
    lines = layers.load_lines()
    assert len(run) > 40 and run == set(lines.route_id)
    assert {n for names in layers.load_stations()["lines"] for n in names} == set(lines.name)
    assert json.loads(layers.STATIONS.with_suffix(".source").read_text()) == versions.map_layers()
