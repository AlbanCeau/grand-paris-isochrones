"""Cache keys and artefact paths must not move: five networks' all-pairs matrices
(6.1 GB each), bundles and egress tables are stored under them, and recomputing
them costs hours. These literals are what is on disk (2026-12-06 and 2026-12-11).

The synthetic tests run anywhere; the on-disk ones need the data and check the
keys computed from the real files (no JVM, nothing built).
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import numpy as np
import pytest

from idf_transit import allpairs, config, network

# the networks and matrices of 2026-12-06 (cell centres: IDF_CELLS=centre); the matrices are on disk, packed
NETWORKS_20261206 = {  # scenario: (network file, matrix key)
    "current": ("61b0b1672c06333f6a0a41a324f89782f72cf3fc60263d2ee33eca232d298680", "e24ead27d205bc8c"),
    "l15s": ("959efea9fb12e1720c223516d8013edb6e4dba7027e3e50e4783ee29d7f5a6aa", "fb2a35fd46ae4ea6"),
    "gpe2027": ("ad0bb3a4b2fc502568db61ed351781045b351b4937ab6ed3a9056e4c4555a189", "679445508821118b"),
    "gpe2029": ("18d95a38cf452b066395dfefb95ee565adec1fdaaceb902d99a1461e106ff323", "dbe4f244eb7ec535"),
    "gpe2031": ("94de385afcf1820748465384f1c646f0ca814de314c0fb767779945ecb646a7a", "066084a1d85a3991"),
}
# rebuilt 2026-12-11 (expressways, stair pockets, cells by stop medians: the default model)
NETWORKS = {  # corrected feed v11 (the depths of the old line 11, line 12's extension and Villiers), built on the Mac mini on 2026-12-27 from
    # commit 139f408, run 2026-12-27-139f408 (scripts/matrix_runs.py). Same file and day as feed v10's, before: 917b705f..., 8c5f521e..., c4b5859b..., 144bbc34...
    # Feed v10 (IDFM's, downloaded 2026-12-26) on Tuesday 5 January 2027 (corrections/map_day.csv), recomputed
    # on 2026-12-26, then again without the T12's second evening (full_timetable rule 6), the matrices carried over
    # (scripts/carry_matrices.py). Before: df487ab6..., 7380109a..., b8e52d52..., c3f57289.... IDFM's feed of 2026-12-22 on that day: a16cc93a..., bb234be0..., b9c159e6..., baad8f43... Feed v9's: c475288a...,
    # 9fb0569e..., 93613db3..., 853eeced...
    # l15s: not recomputed, its network and key are feed v9's
    # The later rebuilds' names are in their runs, not here (test_the_networks_and_matrices_in_use_are_the_last_runs)
    "current": ("aac871106b426a2d9f94e8cf93dca74a02a034a1d700f6a10d2c99fda150a031", "4ef003b5c823f276"),
    "l15s": ("0338a81768eb30b8881df2052b1df0686f5e3480b893d1b38c407c45d51c486d", "18e0fa21d4390d29"),
    "gpe2027": ("a1e660d186b6632f4cc03c12cd16f7d6b0eaf6a81e2ff69267061865bdcbce25", "ba813220f1dee89b"),
    "gpe2029": ("859d8dd0d96b8c060aa62b6b2c23fa607d18bd363e0d939803bc4e694603fae1", "90a24db8915ea644"),
    "gpe2031": ("5e452b7b2767980e793bd54051f7f5b26922b0bace5c0bdea665985c0de45fd7", "aee6d5b4bcb1e691"),
}
# the depth networks of 2026-12-17 (corrected feed v1, FEED_VERSION 5): current 8bacfd20.../ac0d644cea6e7a6e,
# l15s 52e6cf66.../e8ffc47ab4105abf, gpe2027 e2b2a027.../908ef3036d33ebf5, gpe2029 1ccde74c.../39f4012e03ca7e10,
# gpe2031 4625dbb6.../fbf253300052a541
DAY = dt.date(2026, 12, 8)
DAY_V9 = dt.date(2026, 12, 22)  # feed v9's representative day (the download day), l15s's still
DAY_V10 = dt.date(2027, 1, 5)  # feed v10's (corrections/map_day.csv)
N_CELLS = 79_722


def _key_dict(network_file: str) -> dict:
    """The settings.json of the stored matrices, as written."""
    return {"network": f"{network_file}.transport_network", "departure": "2026-12-08T08:00:00", "window_min": 60,
            "percentile": 50, "max_minutes": 120, "max_walk_min": 30, "walk_kmh": 4.7988, "transfers": "idfm",
            "service_days": "span", "pathways": True, "cells": N_CELLS}


@pytest.mark.parametrize("scenario", NETWORKS_20261206)
def test_matrix_key_hash(scenario):
    net, key = NETWORKS_20261206[scenario]
    assert allpairs.path_for(_key_dict(net)).name == key


def test_walk_speed_serialises_as_stored():
    assert repr(config.WALK_SPEED_KMH) == "4.7988"


def _synthetic(monkeypatch, networks, day=DAY):
    """Network files, representative day and matrix cells patched: settings() with no data."""
    nets = {s: n for s, (n, _) in networks.items()}
    monkeypatch.setattr(network, "network_file", lambda scenario=None: Path(
        f"/nowhere/{nets[scenario or config.SCENARIO]}.transport_network"))
    monkeypatch.setattr(network, "feed_file", lambda scenario=None: Path(f"/nowhere/{scenario}.zip"))
    monkeypatch.setattr(network, "representative_weekday", lambda gtfs=None, weekday=1: day)
    monkeypatch.setattr(allpairs, "cells", lambda: np.empty(N_CELLS, np.int64))


@pytest.mark.parametrize("scenario", NETWORKS)
def test_settings_reproduce_the_stored_keys(monkeypatch, scenario):
    _synthetic(monkeypatch, NETWORKS, DAY_V9 if scenario == "l15s" else DAY_V10)
    key = allpairs.settings(scenario=scenario)
    assert key.pop("way_in") == "entrances"  # 2026-12-29: the cells left by the stations' ways in (bundle v2). Not in these
    assert allpairs.path_for(key).name == NETWORKS[scenario][1]


@pytest.mark.parametrize("scenario", NETWORKS_20261206)
def test_centre_model_reproduces_the_old_keys(monkeypatch, scenario):
    """IDF_CELLS=centre: the key of the 2026-12-06 matrices, but for the walk all the way that they don't have."""
    import dataclasses

    from idf_transit import settings

    _synthetic(monkeypatch, NETWORKS_20261206)
    s = settings.current()
    monkeypatch.setattr(settings, "current", lambda: dataclasses.replace(
        s, model=dataclasses.replace(s.model, cells="centre")))
    key = allpairs.settings(scenario=scenario)
    assert allpairs.path_for(key).name != NETWORKS_20261206[scenario][1] and key.pop("on_foot") == "whole trip"
    assert allpairs.path_for(key).name == NETWORKS_20261206[scenario][1]


def test_onehour_dirs():
    from idf_transit import scenarios

    assert scenarios.onehour_dir("current") == config.OUTPUTS / "onehour"
    assert scenarios.onehour_dir("gpe2031") == config.OUTPUTS / "onehour" / "gpe2031"
    assert scenarios.onehour_dir("gpe2031", 90) == config.OUTPUTS / "onehour" / "gpe2031" / "90min"


# --------------------------------------------------------------------------- #
# On disk (skipped without the data)
# --------------------------------------------------------------------------- #
on_disk = pytest.mark.needs("matrices", "gtfs")


@pytest.fixture
def no_build(monkeypatch):
    """Never rebuild the OSM extract or a feed while computing keys."""
    monkeypatch.setattr(network, "osm_path", lambda scenario=None: network.OSM_FIXED)


@pytest.mark.needs("gtfs", "bundle")
def test_the_networks_and_matrices_in_use_are_the_last_runs(no_build):
    """The names computed from the real files are those the last rebuild was stored under (scripts/matrix_runs.py): a name that moves
    without a rebuild asks for hours of matrices again."""
    import json

    from idf_transit import bundle

    runs = [json.loads(f.read_text()) for f in (config.DATA / "runs").glob("*/run.json")]
    if not runs:
        pytest.skip("missing data: no run stored here (scripts/matrix_runs.py keep)")
    run = max(runs, key=lambda r: r["made"])
    assert {n: (bundle.path_for(n).name, allpairs.path_for(allpairs.settings(scenario=n, delays=False)).name) for n in run["networks"]} == \
        {n: (e["bundle"], e["matrix"]["key"]) for n, e in run["networks"].items()}
    for n, e in run["networks"].items():
        assert e["bundle"] == f"{n}-{network.network_file(n).stem[:16]}-v{bundle.VERSION}"
        assert "stops" in json.loads((bundle.path_for(n) / "settings.json").read_text())["cells"]
        done = allpairs.path_for(allpairs.settings(scenario=n, delays=False)) / "done_rows.npy"
        assert not done.exists() or np.load(done).all()


@on_disk
def test_feed_and_parsed_feed_paths(no_build):
    from idf_transit import scenarios, versions

    for name in scenarios.SCENARIOS:
        v = f"{name}-v{scenarios.feed_version(name)}-{versions.version(versions.recipe(name))}"
        assert scenarios.feed_path(name) == scenarios.OUT / v / f"{v}-gtfs.zip"
    g = network.feed_file("current")  # the corrected IDFM feed (corrections.py), the current network's
    st = g.stat()
    parsed = network.GTFS_FEEDS / f"{g.stem}-{st.st_size}-{st.st_mtime_ns}"
    if not parsed.exists():  # R5's copy, written when R5 reads the feed (r5_network): the networks are built without it
        pytest.skip("R5 hasn't read the feed in use")
    assert (parsed / "feed.db").exists()


@on_disk
def test_exit_walk_cache_key(no_build):
    """The exit walks (R5's street searches from each entrance) are read only by the cells-at-centre egress, R5's
    comparison path: cells by stop medians (the default since 2026-12-11) hold the exits already and never build them.
    So the cache of the feed in use may well be absent: when it's there, it loads."""
    from idf_transit import stations
    from idf_transit.census import load_grid

    path = config.CACHE / "stations" / f"exit_walks_{stations._cache_key(len(load_grid()))}.npz"
    if not path.exists():
        pytest.skip("missing data: no exit walks for this feed: only the cells-at-centre comparison builds them")
    assert {"entrance", "point", "mm"} <= set(np.load(path).files)


def test_an_osm_extract_is_judged_by_contents_not_dates(tmp_path, monkeypatch):
    import os

    monkeypatch.setattr(network, "_DIGESTS", tmp_path / "digests.json")
    raw, islands, dst = (tmp_path / x for x in ("raw.pbf", "islands.txt", "fixed.pbf"))
    stamp = tmp_path / "fixed.pbf.version"

    def write(p, text, t):
        p.write_text(text)
        os.utime(p, (t, t))

    def current(version=5):
        return network.extract_is_current(dst, version, [raw, islands])

    write(raw, "streets", 100)
    write(islands, "1 2", 100)
    assert not current()  # no extract
    write(dst, "fixed", 200)
    assert not current()  # not known what made it
    # today's extracts: only the rules' version. Newer than their inputs: recognised, and what made them written down
    stamp.write_text("5\n")
    assert not current(6) and stamp.read_text() == "5\n"
    assert current() and stamp.read_text() == network.extract_stamp(5, [raw, islands]) != "5\n"
    # the same contents with other dates (a clone, a copy): still current
    write(raw, "streets", 900)
    write(islands, "1 2", 900)
    assert current() and not current(6)
    # other contents with older dates: not
    write(islands, "1 2 3", 50)
    assert not current()
    write(islands, "1 2", 60)
    assert current()
    write(raw, "streetz", 60)
    assert not current()
    # an old extract older than its inputs: made again
    stamp.write_text("5\n")
    write(raw, "streets", 900)
    assert not current() and stamp.read_text() == "5\n"
