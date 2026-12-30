"""The corrected feed's added entrance pathways follow the station walk (depth.station_rule: the zigzag at the
street speed, since corrected feed v5), and IDFM's own rule is still measured on its feed (corrections.py)."""

import pandas as pd
import pytest

from idf_transit import corrections as c


def _feed():
    stops = pd.DataFrame({"stop_id": ["S", "E1", "E2", "X"], "stop_lat": ["48.86", "48.8609", "48.8618", "48.87"],
                          "stop_lon": ["2.35", "2.35", "2.35", "2.35"]})
    # one IDFM pathway E1 -> S: 100 m straight line, 120 m long, 127 s
    pathways = pd.DataFrame({"pathway_id": ["P1"], "from_stop_id": ["E1"], "to_stop_id": ["S"], "pathway_mode": ["1"],
                             "is_bidirectional": ["1"], "length": ["120.0"], "traversal_time": ["127"]})
    return stops, pathways


def test_idfm_rule_is_measured_on_the_feed():
    ratio, speed = c.idfm_rule(*_feed())
    assert ratio == pytest.approx(1.2, rel=0.01)
    assert speed == pytest.approx(120 / 127, rel=0.001)


def test_added_pathway_uses_the_rule(monkeypatch, tmp_path):
    (tmp_path / "entrances.csv").write_text("stop_id,entrance_id,entrance_name,source,reason\nS,E2,two,src,why\nS,E1,one,src,why\n")
    monkeypatch.setattr(c, "TABLES", tmp_path)
    added = c.entrance_pathways(*_feed())
    assert list(added.from_stop_id) == ["E2"]  # E1 -> S is already in the feed
    from idf_transit.depth import station_rule

    ratio, speed = station_rule()
    assert float(added.length[0]) == pytest.approx(200 * ratio, rel=0.01)  # 200 m straight x the station detour
    assert int(added.traversal_time[0]) == round(float(added.length[0]) / speed)


def test_unknown_stop_is_an_error(monkeypatch, tmp_path):
    (tmp_path / "entrances.csv").write_text("stop_id,entrance_id,entrance_name,source,reason\nS,NOPE,x,src,why\n")
    monkeypatch.setattr(c, "TABLES", tmp_path)
    with pytest.raises(ValueError):
        c.entrance_pathways(*_feed())


def test_removed_links_go_both_ways(monkeypatch, tmp_path):
    (tmp_path / "entrance_links_removed.csv").write_text("stop_id,entrance_id,entrance_name,source,reason\nS,E1,one,src,why\n")
    monkeypatch.setattr(c, "TABLES", tmp_path)
    _, pathways = _feed()
    back = pathways.assign(pathway_id="P2", from_stop_id="S", to_stop_id="E1")
    assert c.removed_pathways(pd.concat([pathways, back], ignore_index=True)).empty


def test_removing_a_missing_link_is_an_error(monkeypatch, tmp_path):
    (tmp_path / "entrance_links_removed.csv").write_text("stop_id,entrance_id,entrance_name,source,reason\nS,E2,two,src,why\n")
    monkeypatch.setattr(c, "TABLES", tmp_path)
    with pytest.raises(ValueError):
        c.removed_pathways(_feed()[1])


def test_declared_changes_lose_the_planner_margin():
    from idf_transit.config import board_wait_s

    declared = pd.DataFrame({"from_stop_id": ["R1", "R1", "B", "R1", "R2"], "to_stop_id": ["R2", "B", "R1", "R1", "R1"],
                             "transfer_type": "2", "min_transfer_time": ["300", "300", "100", "120", "400"]})
    t = declared.copy()
    t.loc[4, "min_transfer_time"] = "250"  # re-timed by the rule: kept
    out = c.unpadded_transfers(t, declared, {"R1", "R2"})
    w = board_wait_s()
    assert list(out.min_transfer_time.astype(int)) == [180 + w, 120 + w, 0 + w, 120, 250]


def test_a_surface_change_counts_half_the_arriving_platform(monkeypatch, tmp_path):
    from idf_transit.config import board_wait_s

    (tmp_path / "surface_transfers.csv").write_text("station,from_line,to_line,reason,source\nPont,L,14,why,src\n")
    monkeypatch.setattr(c, "TABLES", tmp_path)
    stops = pd.DataFrame({"stop_id": ["L", "M", "E", "F"], "stop_lat": ["48.86", "48.86", "48.86", "48.86"], "stop_lon": ["2.35"] * 4,
                          "location_type": ["0", "0", "2", "2"]})
    pathways = pd.DataFrame({"from_stop_id": ["E", "F"], "to_stop_id": ["L", "M"], "traversal_time": ["30", "50"], "is_bidirectional": "1"})
    transfers = pd.DataFrame({"from_stop_id": ["L", "M"], "to_stop_id": ["M", "L"], "min_transfer_time": "900"})
    lines = pd.DataFrame({"stop_id": ["L", "M"], "stop_name": "Pont", "line": ["L", "14"]})
    t = c.surface_transfers(stops, pathways, transfers, lines, (1.4, 1.3), {"L": 100.0})
    assert t.min_transfer_time.astype(int).tolist() == [180 + board_wait_s(), 80 + board_wait_s()]  # from L: its half platform


def test_the_way_out_counts_half_the_platform():
    cols = ["pathway_id", "from_stop_id", "to_stop_id", "is_bidirectional", "traversal_time"]
    p = pd.DataFrame([["a", "E", "P", "1", "30"], ["b", "P", "F", "0", "20"], ["c", "F", "P", "0", "25"], ["d", "E", "C1", "1", "40"]], columns=cols)
    out = c.exit_pathways(p, {"P": 40.4})
    assert out.pathway_id.is_unique and set(out[out.pathway_id != "d"].is_bidirectional) == {"0"}
    t = {(r.from_stop_id, r.to_stop_id): r.traversal_time for r in out.itertuples()}
    assert t == {("E", "P"): "30", ("P", "E"): "70", ("P", "F"): "60", ("F", "P"): "25", ("E", "C1"): "40"}
    assert out.set_index("pathway_id").is_bidirectional["d"] == "1"  # no generated platform (the Câble C1): untouched
