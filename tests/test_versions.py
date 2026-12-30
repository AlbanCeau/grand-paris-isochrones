"""What the timetables are made from, the versions that follow, and what the live server says is out of date (versions.py)."""

import json
import re
import zipfile
from pathlib import Path

import pytest

from idf_transit import (bundle, config, corrections, depth, fallback_lines, full_timetable, network, new_stops, ratp_booklets, rer_e, scenarios,
                         station_access, station_platforms, step_free, stop_times, street_changes, versions)

NOT_THE_TIMETABLES = {"map_day.csv",  # the day itself is counted
                      "as_run.csv", "osm_walk_stepfree_islands.txt"}  # the delays (as_run.version), the step-free walks' streets


@pytest.fixture
def tables(tmp_path, monkeypatch):
    """The corrections in a folder of their own, to be edited."""
    t = tmp_path / "corrections"
    t.mkdir()
    for f in corrections.TABLES.glob("*.csv"):
        (t / f.name).write_bytes(f.read_bytes())
    monkeypatch.setattr(corrections, "TABLES", t)
    return t


def test_a_table_that_changes_gives_the_networks_that_use_it_another_timetable(tables, monkeypatch):
    monkeypatch.setattr(versions, "_downloaded", lambda name, path: {name: "there"})  # with or without data/ on this machine
    versions._SEEN.clear()
    before = {n: network.feed_file(n) for n in ("current", "gpe2031", "current-stepfree")}
    with (tables / "entrances.csv").open("a") as f:
        f.write("\n")
    assert {n: network.feed_file(n) for n in before} == before  # a process keeps the version it started with
    versions._SEEN.clear()
    assert not {network.feed_file(n) for n in before} & set(before.values())


def test_the_new_lines_tables_leave_todays_network_alone(tmp_path, monkeypatch):
    was = {n: versions.version(versions.recipe(n)) for n in ("current", "gpe2031", "gpe2031-stepfree")}
    monkeypatch.setattr(scenarios, "FEED_VERSION", scenarios.FEED_VERSION + 1)
    versions._SEEN.clear()
    now = {n: versions.version(versions.recipe(n)) for n in was}
    assert now["current"] == was["current"] and now["gpe2031"] != was["gpe2031"] and now["gpe2031-stepfree"] != was["gpe2031-stepfree"]


def test_every_table_the_timetables_code_names_is_counted():
    """A table read but not counted would change without anything being built again."""
    counted = {Path(k).name for n in ("current", "gpe2031", "gpe2031-stepfree") for k in versions.recipe(n)}
    there = {f.name for d in (corrections.TABLES, depth.TABLES, config.ROOT / "results" / "access") for f in d.glob("*.*")}
    code = [corrections, depth, fallback_lines, full_timetable, network, new_stops, ratp_booklets, rer_e, scenarios, station_platforms,
            step_free, street_changes]
    named = {x for m in code for x in re.findall(r'"([\w.]+\.(?:csv|txt))"', Path(m.__file__).read_text())} & there
    assert len(named) > 15 and named - counted - NOT_THE_TIMETABLES == set()
    assert {f.name for f in corrections.TABLES.glob("*.*")} - counted - NOT_THE_TIMETABLES == {"README.md"}  # a new table: here or there


def test_a_download_still_to_come_isnt_remembered(tmp_path, monkeypatch):
    monkeypatch.setattr(network, "_DIGESTS", tmp_path / "digests.json")
    monkeypatch.setattr(full_timetable, "FEED", tmp_path / "IDFM-gtfs.zip")
    before = network.feed_file("current")
    (tmp_path / "IDFM-gtfs.zip").write_bytes(b"feed")
    assert network.feed_file("current") != before


def test_what_changed_in_words():
    was = {"corrections/entrances.csv": "1", "corrections.VERSION": "12", "corrections/lidar_access.csv": versions.ABSENT, "the map's day": "2027-01-05", "x": "1"}
    now = {"corrections/entrances.csv": "2", "corrections.VERSION": "13", "corrections/lidar_access.csv": "3", "the map's day": "2027-01-12"}
    assert versions.changes(was, now) == ["corrections/entrances.csv changed", "corrections.VERSION 12 to 13", "corrections/lidar_access.csv added",
                                          "the map's day 2027-01-05 to 2027-01-12", "x removed"]
    assert versions.changes(now, now) == []


def test_the_same_tables_make_the_same_archive(tmp_path, monkeypatch):
    import time

    made = []
    for at in (1798295083, 1798379905):
        monkeypatch.setattr(time, "time", lambda at=at: at)
        monkeypatch.setattr(time, "localtime", lambda s=None, at=at, real=time.gmtime: real(at))
        with zipfile.ZipFile(tmp_path / "x.zip", "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z:
            stop_times.put(z, "stops.txt", "stop_id\na\n" * 100)
        made.append((tmp_path / "x.zip").read_bytes())
    assert made[0] == made[1] and zipfile.ZipFile(tmp_path / "x.zip").infolist()[0].compress_type == zipfile.ZIP_DEFLATED


def test_no_timetable_is_written_with_the_time():
    """zipfile.writestr(name, ...) stores the time of day: stop_times.put doesn't."""
    for m in (corrections, full_timetable, scenarios, step_free):
        assert ".writestr(" not in Path(m.__file__).read_text(), m.__name__


def test_the_tracks_are_read_again_with_another_extract(tmp_path, monkeypatch):
    import dataclasses

    osm, scans = tmp_path / "osm" / "x.osm.pbf", []
    osm.parent.mkdir()
    monkeypatch.setattr(network, "_DIGESTS", tmp_path / "digests.json")
    monkeypatch.setattr(config, "RAW", tmp_path)
    monkeypatch.setitem(config.SOURCES, "osm", dataclasses.replace(config.SOURCES["osm"], filename="x.osm.pbf"))
    monkeypatch.setattr(station_platforms, "CACHE", tmp_path / "tracks.pkl")
    monkeypatch.setattr(station_platforms, "_scan", lambda: scans.append(1) or {"tracks": len(scans)})
    data = station_platforms.data.__wrapped__
    osm.write_bytes(b"4 December")
    assert data() == data() == {"tracks": 1}
    osm.write_bytes(b"22 December, longer")
    assert data() == data() == {"tracks": 2}
    osm.unlink()
    assert data() == {"tracks": 2}  # no extract here: the tracks as they are


@pytest.fixture
def map_of(tmp_path, monkeypatch):
    """Two networks on earlier timetables, their cities and station pages: what ``out_of_date`` reads."""
    feeds = {n: tmp_path / f"{n}-v12-a-gtfs.zip" for n in ("current", "gpe2031")}
    for n, f in feeds.items():
        f.with_suffix(".source").write_text(json.dumps({"corrected": "a", "made_from": {"corrections/entrances.csv": "1"}}))
        city = tmp_path / "onehour" / n / "summary.json"
        city.parent.mkdir(parents=True)
        city.write_text(json.dumps({"settings": {"network": f"{n}.transport_network"}}))
    pages = tmp_path / "station_access.json"
    pages.write_text(json.dumps({"feed": feeds["current"].name, "gpe_feed": feeds["gpe2031"].name}))
    monkeypatch.setattr(network, "feed_file", lambda n=None: feeds[n])
    monkeypatch.setattr(network, "network_file", lambda n=None: Path(f"{n}.transport_network"))
    monkeypatch.setattr(versions, "recipe", lambda n: {"corrections/entrances.csv": "2"})
    monkeypatch.setattr(scenarios, "onehour_dir", lambda n, minutes=60, delays=None: tmp_path / "onehour" / (n if minutes == 60 else "none"))
    monkeypatch.setattr(bundle, "exists", lambda n: True)
    monkeypatch.setattr(bundle, "path_for", lambda n: Path(f"{n}-0-v1"))
    monkeypatch.setattr(station_access, "DATA", pages)
    monkeypatch.setattr(config, "DATA", tmp_path)
    return tmp_path


def test_the_server_says_what_changed(map_of):
    names = ["current", "gpe2031"]
    assert versions.out_of_date(names, []) == []
    said, = versions.out_of_date(names, names)
    assert "out of date: corrections/entrances.csv changed." in said and "(current, gpe2031)" in said


def test_a_network_from_before_the_versions_says_so(map_of, monkeypatch):
    (map_of / "current-v12-a-gtfs.source").write_text("IDFM-full-8d46a6ab7d-gtfs.zip\n")
    monkeypatch.setattr(network, "todays_feed", lambda n: Path(f"{n}-v13-b-gtfs.zip"))
    said, _ = versions.out_of_date(["current", "gpe2031"], ["current"])
    assert "current-v12-a is now current-v13-b, and networks this old don't say what changed" in said


def test_networks_of_two_versions_cities_and_pages_of_another(map_of):
    f = map_of / "gpe2031-v12-a-gtfs.source"
    f.write_text(f.read_text().replace('"a"', '"b"'))
    city = map_of / "onehour" / "gpe2031" / "summary.json"
    city.write_text(json.dumps({"settings": {"network": "earlier.transport_network"}}))
    (map_of / "station_access.json").write_text(json.dumps({"feed": "other-gtfs.zip", "gpe_feed": "gpe2031-v12-a-gtfs.zip"}))
    said = versions.out_of_date(["current", "gpe2031"], [])
    assert len(said) == 3 and "aren't all of the same" in said[0] and "gpe2031 60 min" in said[1] and "other-gtfs.zip" in said[2]


def test_a_city_carried_over_with_its_matrix_is_the_networks(map_of):
    """scripts/carry_matrices.py: its summary names the earlier build, the stored run says it is this network's."""
    import hashlib

    city = map_of / "onehour" / "current" / "summary.json"
    city.write_text(json.dumps({"settings": {"network": "earlier.transport_network"}}))
    run = map_of / "runs" / "2026-12-28-0000000" / "run.json"
    run.parent.mkdir(parents=True)
    run.write_text(json.dumps({"networks": {"current": {"bundle": "current-0-v1", "cities": {
        "60": {"summary.json": hashlib.sha256(city.read_bytes()).hexdigest()}}}}}))
    assert versions.out_of_date(["current"], []) == []
