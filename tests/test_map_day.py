"""The map's day is the day IDFM's feed was downloaded, the nearest weekday on a weekend (NOTES.md 2026-12-22). Feeds
built before keep the day they had."""

import csv
import datetime as dt
import json
import os
import zipfile

import pytest

from idf_transit import download, network, scenarios


@pytest.fixture
def raw(tmp_path, monkeypatch):
    """IDFM's feed and the download record, in a temporary folder."""
    f = tmp_path / "IDFM-gtfs.zip"
    f.write_bytes(b"x" * 100)
    monkeypatch.setattr(download, "RECORD", tmp_path / "sources.json")
    monkeypatch.setattr(download, "_dest", lambda source: f)
    monkeypatch.setattr(network, "_feed_stamp", lambda: (str(f), f.stat().st_size, f.stat().st_mtime_ns))
    monkeypatch.setattr(network, "MAP_DAYS", tmp_path / "map_day.csv")
    network.MAP_DAYS.write_text("feed_downloaded,day,reason,source\n")
    monkeypatch.delenv("IDF_DAY", raising=False)
    network._map_day.cache_clear()
    yield f
    network._map_day.cache_clear()


def _record(raw, day, size=None, origin="latest (x)"):
    download.RECORD.write_text(json.dumps({"gtfs": origin, "downloaded": {"gtfs": {
        "date": day, "bytes": raw.stat().st_size if size is None else size}}}))


@pytest.mark.parametrize("day, expected", [("2026-12-22", "2026-12-22"),   # a Tuesday: itself
                                           ("2026-12-19", "2026-12-18"),   # Saturday: the Friday before
                                           ("2026-12-20", "2026-12-21"),   # Sunday: the Monday after
                                           ("2026-12-25", "2026-12-25")])  # a public holiday is a weekday
def test_the_download_day_or_the_nearest_weekday(raw, day, expected):
    _record(raw, day)
    assert network.map_day() == dt.date.fromisoformat(expected)


@pytest.mark.parametrize("download, expected", [("2026-12-14", "2026-12-14"),   # before any choice: the rule
                                                ("2026-12-15", "2026-12-16"), ("2026-12-18", "2026-12-16"),   # kept
                                                ("2026-12-21", "2026-12-29"), ("2027-01-03", "2026-12-29")])  # until the next
def test_a_chosen_day_is_kept_until_another_is_chosen(raw, download, expected):
    """NOTES.md 2026-12-26 and 27."""
    with network.MAP_DAYS.open("a") as f:
        f.write("2026-12-15,2026-12-16,a fire,x\n2026-12-21,2026-12-29,another,x\n")
    _record(raw, download)
    assert network.map_day() == dt.date.fromisoformat(expected)


def test_the_table_of_chosen_days():
    """The feed downloaded on 2026-12-26 is used on Tuesday 5 January 2027. Every row: a weekday, a reason, a source."""
    with (network.ROOT / "corrections" / "map_day.csv").open(newline="", encoding="utf-8") as f:
        rows = {r["feed_downloaded"]: r for r in csv.DictReader(f)}
    assert rows["2026-12-26"]["day"] == "2027-01-05"
    assert all(dt.date.fromisoformat(r["day"]).weekday() < 5 and r["reason"] and r["source"] for r in rows.values())


def test_no_record_the_files_own_date(raw, caplog):
    t = dt.datetime(2026, 12, 20, 18, 35).timestamp()  # a Sunday
    os.utime(raw, (t, t))
    with caplog.at_level("WARNING"):
        assert network.map_day() == dt.date(2026, 12, 21)
    assert "own date" in caplog.text


def test_a_record_of_another_file_is_not_trusted(raw):
    _record(raw, "2026-12-04", size=1)  # the file was replaced by hand since
    t = dt.datetime(2026, 12, 22, 9).timestamp()
    os.utime(raw, (t, t))
    assert network.map_day() == dt.date(2026, 12, 22)


def test_the_snapshot_gives_its_date(raw, monkeypatch):
    monkeypatch.setattr(download, "SNAPSHOT", {"tag": "data-x", "taken": "2026-12-04",
                                               "files": [{"source": "gtfs", "bytes": 100, "sha256": ""}]})
    download.RECORD.write_text(json.dumps({"gtfs": "snapshot"}))  # recorded before the dates were
    assert network.map_day() == dt.date(2026, 12, 4)


def test_idf_day_fixes_it(raw, monkeypatch):
    _record(raw, "2026-12-22")
    monkeypatch.setenv("IDF_DAY", "2027-01-05")
    assert network.map_day() == dt.date(2027, 1, 5)


def _feed(path):
    """A feed whose busiest Tuesday is 2026-12-08 (the 22nd has its service removed)."""
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("calendar.txt", "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
                                   "WK,1,1,1,1,1,0,0,20261201,20261231\nX,0,1,0,0,0,0,0,20261208,20261208\n")
        z.writestr("calendar_dates.txt", "service_id,date,exception_type\nWK,20261222,2\n")
        z.writestr("trips.txt", "route_id,service_id,trip_id\nR,WK,t1\nR,X,t2\n")
    return path


def test_a_feed_built_before_keeps_its_day(tmp_path, monkeypatch):
    """No day recorded beside it: the busiest Tuesday, as when it was built, whatever the download day."""
    monkeypatch.delenv("IDF_DAY", raising=False)
    monkeypatch.setattr(network, "map_day", lambda: dt.date(2026, 12, 22))
    network.representative_weekday.cache_clear()
    old = _feed(tmp_path / "old-gtfs.zip")
    assert network.representative_weekday(old) == dt.date(2026, 12, 8)
    network.representative_weekday.cache_clear()


def test_a_feed_built_now_has_the_download_day_and_passes_it_on(tmp_path, monkeypatch):
    monkeypatch.delenv("IDF_DAY", raising=False)
    network.representative_weekday.cache_clear()
    new, gpe = _feed(tmp_path / "new-gtfs.zip"), _feed(tmp_path / "gpe-gtfs.zip")
    network.record_day(new, dt.date(2026, 12, 22))
    scenarios._same_day(new, gpe)  # a scenario's feed, merged from it
    assert network.representative_weekday(new) == network.representative_weekday(gpe) == dt.date(2026, 12, 22)
    network.day_file(new).unlink()
    scenarios._same_day(new, gpe)  # built from a feed without a day: none either
    network.representative_weekday.cache_clear()
    assert network.representative_weekday(gpe) == dt.date(2026, 12, 8)
    network.representative_weekday.cache_clear()


def test_a_download_records_its_date(tmp_path, monkeypatch):
    f = tmp_path / "IDFM-gtfs.zip"
    f.write_bytes(b"y" * 7)
    monkeypatch.setattr(download, "_dest", lambda source: f)
    record = {}
    download._record_date(record, "gtfs", "latest (2026-12-22)")
    assert record["downloaded"]["gtfs"] == {"date": "2026-12-22", "bytes": 7}
    download._record_date(record, "osm", "earlier download")  # nothing known: nothing recorded
    assert "osm" not in record["downloaded"]
