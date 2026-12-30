"""Step-free networks (ticket #7): the filtering rules on hand-made rows, and
the names and paths (nothing built)."""

from __future__ import annotations

import zipfile

import pandas as pd
import pytest

from idf_transit import network, scenarios, step_free


def test_way_rules():
    assert step_free.drops_way({"highway": "steps"})
    assert step_free.drops_way({"highway": "steps", "conveying": "yes"})  # escalators
    assert not step_free.drops_way({"highway": "steps", "ramp:wheelchair": "yes"})
    assert not step_free.drops_way({"highway": "steps", "wheelchair": "limited"})
    assert step_free.drops_way({"highway": "footway", "wheelchair": "no"})
    assert not step_free.drops_way({"highway": "footway"}) and not step_free.drops_way({"highway": "elevator"})


def test_stop_rules():
    stops = pd.DataFrame({
        "stop_id": ["S", "S1", "S2", "S3", "E", "U", "GPE:GA01:15", "N"],
        "location_type": ["1", "0", "0", "0", "2", "", "0", "0"],
        "parent_station": ["", "S", "S", "S", "S", "", "", "P"],
        "wheelchair_boarding": ["2", "1", "", "0", "", "", "2", "0"],
    })
    # station kept (children decide); explicit 1 kept; empty and 0 inherit the station's 2;
    # entrance inherits too; unknown without parent kept; GPE always; unknown parent missing kept
    assert step_free.stops_kept(stops).tolist() == [True, True, False, False, False, True, True, True]


def test_stop_rules_by_mode():
    stops = pd.DataFrame({
        "stop_id": ["R1", "R0", "R2", "T2", "B0", "B2", "P", "R3"],
        "location_type": ["0"] * 6 + ["1", "0"],
        "parent_station": [""] * 7 + ["P"],
        "wheelchair_boarding": ["1", "0", "2", "2", "0", "2", "1", "0"],
    })
    modes = pd.Series({"R1": "rail", "R0": "rail", "R2": "rail", "T2": "tram", "B0": "other", "B2": "other",
                       "R3": "rail"})
    # rail: only marked accessible (R3 inherits its station's 1); tram: always; bus: unless marked not
    assert step_free.stops_kept(stops, modes).tolist() == [True, False, False, True, True, False, True, True]


def test_trip_rules():
    routes = pd.DataFrame({"route_id": ["M4", "B1", "R", "T"], "route_type": ["1", "3", "2", "0"]})
    trips = pd.DataFrame({"trip_id": ["m", "b1", "b2", "b0", "r", "GPE:15:x", "t"],
                          "route_id": ["M4", "B1", "B1", "B1", "R", "M4", "T"],
                          "wheelchair_accessible": ["2", "1", "2", "", "2", "2", "2"]})
    # metro: stations decide; bus flagged no: out; unknown: in; rail flagged no: out; GPE: in; tram: always
    assert step_free.trips_kept(trips, routes).tolist() == [True, True, False, True, False, True, True]


def _feed(path, files):
    with zipfile.ZipFile(path, "w") as z:
        for name, df in files.items():
            z.writestr(name, df.to_csv(index=False))


@pytest.mark.needs("osm")  # the entrances without steps
def test_filter_feed(tmp_path):
    src, dst = tmp_path / "in.zip", tmp_path / "out" / "x-gtfs.zip"
    stops = pd.DataFrame({"stop_id": ["a", "b", "c", "d"], "location_type": "0", "parent_station": "",
                          "wheelchair_boarding": ["1", "2", "1", "1"]})
    trips = pd.DataFrame({"route_id": "B", "trip_id": ["t1", "t2", "t3"], "wheelchair_accessible": ["1", "1", "2"]})
    times = pd.DataFrame({"trip_id": ["t1"] * 3 + ["t2"] * 2 + ["t3"] * 2,
                          "stop_id": ["a", "b", "c", "a", "b", "c", "d"], "arrival_time": "08:00:00"})
    _feed(src, {"stops.txt": stops, "trips.txt": trips, "stop_times.txt": times,
                "routes.txt": pd.DataFrame({"route_id": ["B"], "route_type": ["3"]}),
                "transfers.txt": pd.DataFrame({"from_stop_id": ["a", "a"], "to_stop_id": ["b", "c"],
                                               "min_transfer_time": "80", "in_station": "rule", "station_s": "100",
                                               "exit_id": "e", "entrance_id": "e"}),
                "pathways.txt": pd.DataFrame({"pathway_id": ["p"], "from_stop_id": ["b"], "to_stop_id": ["c"]}),
                "agency.txt": pd.DataFrame({"agency_id": ["X"]})})
    out = step_free.filter_feed(src, dst)
    with zipfile.ZipFile(dst) as z:
        rd = lambda n: pd.read_csv(z.open(n), dtype=str, keep_default_na=False)
        assert sorted(z.namelist()) == sorted(["stops.txt", "trips.txt", "stop_times.txt", "routes.txt",
                                               "transfers.txt", "pathways.txt", "agency.txt"])
        assert rd("stops.txt").stop_id.tolist() == ["a", "c", "d"]
        # t1 passes b without stopping; t2 is left with one stop: dropped; t3 flagged no
        assert rd("trips.txt").trip_id.tolist() == ["t1"]
        assert rd("stop_times.txt").stop_id.tolist() == ["a", "c"]
        # the walker's way out and back in (80 s): the change rule's 100 s
        assert rd("transfers.txt").values.tolist() == [["a", "c", "100", "rule", "100", "", ""]]
        assert rd("pathways.txt").empty
    assert out["trips"] == 1 and out["stop_times"] == 2 and out["stops"] == 3


def test_names_and_paths(monkeypatch):
    assert step_free.is_step_free("gpe2031-stepfree") and not step_free.is_step_free("gpe2031")
    assert step_free.base("current-stepfree") == "current"
    assert scenarios.known("current-stepfree") and not scenarios.known("current-stepfree-stepfree")
    from idf_transit import corrections

    # on the corrected feed (IDFM's feed with the corrections), its version: c<corrections.VERSION>
    assert scenarios.feed_version("current-stepfree") == f"c{corrections.VERSION}s{step_free.VERSION}"
    assert scenarios.feed_version("gpe2031-stepfree") == f"{scenarios.feed_version('gpe2031')}s{step_free.VERSION}"
    assert scenarios.sections_for("gpe2031-stepfree") == scenarios.sections_for("gpe2031")
    assert scenarios.sections_for("current-stepfree") == []
    for n in ("current", "gpe2031", "current-stepfree"):  # step-free networks: the base streets
        assert network.osm_file(n) == network.OSM_FIXED
    assert network.feed_file("current-stepfree") == scenarios.feed_path("current-stepfree")
    with pytest.raises(ValueError):
        from idf_transit import settings
        settings.activate("nowhere-stepfree")


def test_step_free_matrix_uses_its_base_networks_day(monkeypatch):
    """The filtered feed's busiest Tuesday may differ (2026-12-15 for current-stepfree):
    a step-free matrix is computed on its base network's day, with or without a scenario."""
    import datetime as dt

    from idf_transit import allpairs, settings

    asked = []
    monkeypatch.setattr(network, "representative_weekday", lambda gtfs=None, weekday=1: asked.append(gtfs) or dt.date(2026, 12, 8))
    monkeypatch.setattr(settings, "_CURRENT", [settings.Settings(scenario="gpe2031-stepfree")])
    assert allpairs.MatrixSpec.for_scenario().departure == dt.datetime(2026, 12, 8, 8)
    allpairs.MatrixSpec.for_scenario(scenario="current-stepfree")
    assert asked == [network.feed_file("gpe2031"), network.feed_file("current")]


def test_walk_flags():
    import numpy as np

    W, L, C = step_free.ALLOWS_PEDESTRIAN, step_free.LINK, step_free.ALLOWS_WHEELCHAIR
    flags = np.array([W | C, W, W | L, 0, W | 64], np.int32)  # street, steps, link edge, car only, stairs flag only
    assert step_free.walk_flags(flags).tolist() == [W | C, 0, W | L, 0, 64]


def test_with_base_transfers(monkeypatch, tmp_path):
    import numpy as np

    from idf_transit import network

    path = tmp_path / "t.npz"
    np.savez(path, from_id=np.array(["a", "a", "b", "x"]), to_id=np.array(["b", "c", "a", "a"]),
             mm=np.array([100, 200, 100, 50], np.int32))
    monkeypatch.setattr(step_free, "ensure_base_transfers", lambda name: path)
    monkeypatch.setattr(network, "stop_index", lambda: {"a": 0, "b": 2, "c": 1})  # "x" was filtered out
    out = step_free.with_base_transfers({"street_transfer_offsets": np.zeros(4, np.int64),
                                         "street_transfers": np.empty(0, np.int32)}, "current-stepfree")
    assert out["street_transfer_offsets"].tolist() == [0, 4, 4, 6]
    assert out["street_transfers"].reshape(-1, 2).tolist() == [[1, 200], [2, 100], [0, 100]]
