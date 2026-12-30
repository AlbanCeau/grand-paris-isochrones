"""The station pages' measured heights (lidar_review.py, ticket #58): which stations, verdicts, tags, the process."""

from __future__ import annotations

import html
import json
import re
import subprocess
import sys

import pytest

from idf_transit import lidar_review as lr
from idf_transit import lidar_station as ls
from idf_transit import station_access as sa

data = pytest.mark.skipif(not sa.DATA.exists(), reason="missing data: the stations' (uv run idf-transit station-access)")


def measures(slug: str = "a") -> dict:
    """Two entrances, one platform 10 m long sloping 1 m, one platform under a roof whose height is unknown."""
    row = {"entrance": "e", "n": 1, "name": "r. <A>", "platform": "way/1", "label": "Quai 1", "z0": 9.6}
    return {"tables": {"platforms": [{"platform": "way/1", "label": "Quai 1", "stops": ["IDFM:1"], "z": 10.0, "z_range": [9.5, 10.5],
                                      "how": "drawn", "base": "surface", "edge": [[10, 10, 9.5], [15, 10, 10.0], [20, 10, 10.5]]},
                                     {"platform": "way/2", "label": "Quai 2", "stops": ["IDFM:2"], "z": None, "z_range": None,
                                      "how": "candidate", "base": None, "edge": [[10, 20, None], [20, 20, None]], "why": "sous un toit"}],
                       "entrances": [{"entrance": "e", "n": 1, "name": "r. <A>", "kind": "idfm", "z": 9.6, "xy": [12, 5]}],
                       "access": [{**row, "how": "path", "base_end": 10.0, "net_m": 0.4, "up_m": 4.8, "down_m": 4.4,
                                   "profile": [9.6, 14.4, 10.0], "route": [[0, 0], [5, 5], [15, 10]]},
                                  {**row, "platform": "way/2", "label": "Quai 2", "how": "no path", "base_end": None, "net_m": None,
                                   "up_m": None, "down_m": None}],
                       "not_measured": [{"platform": "way/2", "label": "Quai 2", "why": "sous un toit"}],
                       "tracks": [[[0, 15], [40, 15]]]},  # between the entrance (y < 15) and Quai 2 (y = 20)
            "stamp": {"slug": slug, "version": ls.VERSION, "flown": ["2022-03-14"], "tiles": [{"tile": "0629_6857"}], "time": "t",
                      "box_lambert93": [0, 0, 100, 100]}}


@pytest.fixture
def folders(tmp_path, monkeypatch):
    from idf_transit import corrections

    monkeypatch.setattr(lr, "MARKS", tmp_path / "kept" / "marks.csv")
    monkeypatch.setattr(ls, "MARKS", tmp_path / "kept" / "marks.csv")
    monkeypatch.setattr(lr, "LIDAR_ACCESS", tmp_path / "corrections" / "lidar_access.csv")
    monkeypatch.setattr(corrections, "LIDAR_ACCESS", tmp_path / "corrections" / "lidar_access.csv")
    monkeypatch.setattr(lr, "_model_times", lambda: {("e", "IDFM:1"): {"in": 34, "out": 34, "v": 20}})
    monkeypatch.setattr(lr, "KEPT", tmp_path / "kept")
    monkeypatch.setattr(lr, "REVIEW", tmp_path / "kept" / "review.csv")
    monkeypatch.setattr(lr, "OUT", tmp_path / "cache")
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache" / "a.json").write_text(json.dumps(measures()))
    (tmp_path / "cache" / "a.html").write_text("3D")
    return tmp_path


D = {"by_slug": {"a": {"name": "A"}, "b": {"name": "B"}}}


def test_a_station_is_measured_only_once_validated(folders):
    assert lr.measured() == set() and lr.section("a") == ""
    assert lr.judge("a", b'{"verdict": "oui"}', D)
    assert lr.measured() == {"a"} and "Dénivelés mesurés" in lr.section("a")
    assert lr.judge("a", '{"verdict": "non", "note": "quai refait"}'.encode(), D)
    assert lr.measured() == set() and lr.verdicts()["a"]["note"] == "quai refait"
    assert lr.judge("a", b"{}", D) and lr.verdicts() == {}


def test_no_verdict_without_measures(folders):
    assert not lr.judge("b", b'{"verdict": "oui"}', D)
    assert not lr.judge("a", b'{"verdict": "peut-etre"}', D)
    assert not lr.judge("a", b"[]", D)
    assert not lr.judge("nowhere", b'{"verdict": "oui"}', D)


def test_a_new_measure_leaves_the_judged_one_alone(folders):
    lr.judge("a", b'{"verdict": "oui"}', D)
    m = measures()
    m["tables"]["access"][0]["net_m"] = 9.9
    (folders / "cache" / "a.json").write_text(json.dumps(m))
    assert "9,9" not in lr.section("a") and "9,9" in lr.status("a")["table"] and lr.status("a")["stale"]


def test_the_table_gives_both_ways(monkeypatch):
    monkeypatch.setattr(lr, "applied", lambda: [])
    monkeypatch.setattr(lr, "_model_times", lambda: {})
    t = lr.table(ls.heighten(measures(), []))
    assert "+0,4 m" in t and "↑ 4,8 ↓ 4,4" in t  # entering
    assert "−0,4 m" in t and "↑ 4,4 ↓ 4,8" in t  # leaving
    assert "r. &lt;A&gt;" in t and "<A>" not in t
    assert ";" not in html.unescape(re.sub(r"<[^>]+>", " ", t))  # the site's writing has none


def test_the_process_starts_without_a_fork(folders, monkeypatch):
    """A forked child of a process that has used PROJ crashes on macOS: only posix_spawn is allowed."""
    if not subprocess._USE_POSIX_SPAWN:
        pytest.skip("no posix_spawn here")
    monkeypatch.setattr(subprocess, "_fork_exec", lambda *a: pytest.fail("forked"))
    monkeypatch.setattr(lr, "_command", lambda slug: [sys.executable, "-c", "print('{\"stage\": \"x\", \"share\": null}')"])
    lr._jobs["a"] = {"state": "running"}
    lr._measure("a")
    assert lr.status("a")["state"] == "ready"


def test_a_failure_is_told(folders, monkeypatch):
    monkeypatch.setattr(lr, "_command", lambda slug: [sys.executable, "-c", "raise SystemExit('pas de dalle')"])
    lr._measure("a")
    assert lr._jobs.pop("a") == {"state": "error", "stage": "pas de dalle", "share": None}


@data
def test_only_stations_with_a_platform_in_the_open_air():
    by = sa.data()["by_slug"]
    has = lambda s: bool(ls.open_platforms(by[s]))  # noqa: E731
    assert has("fontenay-le-fleury") and has("bourg-la-reine") and has("stalingrad")  # Stalingrad: line 2, not 5 and 7
    assert not has("abbesses") and not has("chatelet-les-halles")
    assert len(ls.open_platforms(by["stalingrad"])) == 2
    assert lr.serve("stations/_3d/abbesses/mesurer", "POST", b"", sa.data())[0] == 404  # (no longer routed)


@data
def test_no_button_since_the_ticket_closed():
    """Ticket #58 closed (the user, 2026-12-21: "remove the « mesurer et voir en 3D » from the station pages"): the
    pages keep the tag, not the button nor its window."""
    page = sa.serve("/stations/fontenay-le-fleury")[1].decode()
    assert 'id="l3"' not in page and page.count('class="ht ') == 1
    assert sa.serve("/stations/_3d/fontenay-le-fleury.json")[0] == 404
    assert 'id="l3"' not in lr.decorate(sa.page("stations/abbesses"), sa.data()["by_slug"]["abbesses"])  # underground




def test_a_height_given_moves_the_platform_and_its_figures_only():
    m = measures()
    h = ls.heighten(m, [{"platform": "way/1", "x": 15, "y": 11, "z": 10.5}])  # 0.5 m higher where clicked
    p = h["tables"]["platforms"][0]
    assert p["how"] == "marked" and p["z_range"] == [10.0, 11.0]  # its slope kept
    r = h["tables"]["access"][0]
    assert r["net_m"] == pytest.approx(0.9) and r["up_m"] == pytest.approx(5.3) and r["down_m"] == pytest.approx(4.4)
    assert [x["platform"] for x in h["tables"]["platforms"]] == ["way/1"]  # the roofed one: no height yet
    h = ls.heighten(m, [{"platform": "way/2", "x": 12, "y": 20, "z": 12.0}])
    assert h["tables"]["platforms"][1]["z_range"] == [12.0, 12.0] and h["tables"]["access"][1]["net_m"] == pytest.approx(2.4)
    assert h["tables"]["not_measured"] == [] and m["tables"]["platforms"][0]["how"] == "drawn"  # the measures untouched
    old = ls.heighten(m, [{"platform": "", "x": 19, "y": 12, "z": 11.0}])  # a first mark: the nearest platform
    assert old["tables"]["platforms"][0]["how"] == "marked"


def test_a_height_is_given_and_taken_back_without_measuring_again(folders, monkeypatch):
    monkeypatch.setattr(lr, "start", lambda slug: pytest.fail("measured again"))
    (folders / "cache" / "a.json").write_text(json.dumps(measures()))
    assert lr.mark("a", b'{"platform": "way/2", "x": 12, "y": 20, "z": 12}')
    assert lr.mark("a", b'{"platform": "way/2", "x": 13, "y": 20, "z": 12.5}')  # one height a platform
    assert [k["z"] for k in ls.marks("a")] == [12.5]
    st = lr.status("a")
    assert "Quai 2" in st["table"] and st["view"]["pins"][0]["z"] == 12.5 and len(st["view"]["choices"]) == 2
    assert not lr.mark("a", b'{"platform": "way/9", "x": 12, "y": 20, "z": 12}')  # not one of its platforms
    assert not lr.mark("a", b'{"platform": "way/2", "x": 500, "y": 20, "z": 12}')  # outside what was measured
    assert not lr.mark("a", b'{"remove": [60, 60]}')
    assert lr.mark("a", b'{"remove": [13, 21]}') and ls.marks("a") == []


def test_access_times_from_validated_measures_only(folders):
    from idf_transit import corrections

    body = b'{"entrance": "e", "platform": "way/1", "way": "in", "on": true}'
    assert not lr.apply("a", body)  # not validated
    assert lr.judge("a", b'{"verdict": "oui"}', D)
    t = lr.status("a")["table"]
    assert "0:34 → 0:51" in t and 'data-w="out"' in t  # 34 s less 20 of vertical, plus 4 s a metre of 9.2 m (37)
    assert lr.apply("a", body)
    assert corrections.lidar_access() == {("e", "IDFM:1", "in"): 9.2}
    assert "temps mis à jour" in lr.status("a")["table"]
    assert lr.apply("a", body.replace(b"true", b"false")) and corrections.lidar_access() == {}


def test_the_feed_splits_a_pathway_measured_one_way():
    import pandas as pd

    from idf_transit import corrections

    cols = ["pathway_id", "from_stop_id", "to_stop_id", "pathway_mode", "is_bidirectional", "length", "traversal_time"]
    walked = pd.DataFrame([["p1", "E1", "S1", "1", "1", "20", "30"], ["p2", "S2", "E2", "1", "1", "10", "15"],
                           ["p3", "E3", "S1", "1", "1", "5", "8"]], columns=cols)
    depths = pd.DataFrame({"stop_id": ["S1", "S2"], "depth_m": [5.0, -5.0]})
    timed = walked.assign(traversal_time=["50", "35", "28"])  # the walk plus 20 s of the depth
    out = corrections.lidar_pathways(timed, walked, depths, {("E1", "S1", "in"): 4.7, ("E2", "S2", "out"): 9.2})
    got = {(r.from_stop_id, r.to_stop_id): (r.traversal_time, r.is_bidirectional) for r in out.itertuples()}
    assert got[("E1", "S1")] == ("49", "0") and got[("S1", "E1")] == ("50", "0")  # in measured, out still the depth
    assert got[("S2", "E2")] == ("52", "0") and got[("E2", "S2")] == ("35", "0")
    assert got[("E3", "S1")] == ("28", "1")  # not measured: untouched
    assert corrections.lidar_pathways(timed, walked, depths, {}) is timed


def test_a_cached_view_takes_todays_template(tmp_path):
    """The view's own changes show on stations measured before (their points and figures kept)."""
    old = ls.VIEWER.read_text().replace("{{NAME}}", "A").replace("/*DATA*/null", '{"name": "A", "n": 1}')
    f = tmp_path / "a.html"
    f.write_text(old.replace("/*POINTS*/", "QUJD").replace("function recentre", "function gone"))
    page = ls.page(f).decode()
    assert "function recentre" in page and 'const D = {"name": "A", "n": 1};' in page and ">QUJD</script>" in page


def test_an_underpass_counts_down_and_up_for_an_access_across_the_tracks():
    m = measures()
    floor = {"kind": ls.UNDERPASS, "platform": "", "x": 12, "y": 15, "z": 5.6}
    h = ls.heighten(m, [{"platform": "way/2", "x": 12, "y": 20, "z": 9.6}, floor])  # Quai 2, across the track, level
    r = h["tables"]["access"][1]
    assert r["how"] == "underpass" and r["down_m"] == pytest.approx(4.0) and r["up_m"] == pytest.approx(4.0)
    assert lr.climb_m(r) == pytest.approx(8.0)  # twice its depth, not the 0 m between the two ends
    assert h["tables"]["access"][0]["how"] == "path"  # seen whole: the laser's own ups and downs
    t = lr.table(h)
    assert "↓ 4,0 ↑ 4,0, par le passage" in t
    same_side = ls.heighten(m, [{"platform": "way/2", "x": 12, "y": 20, "z": 9.6},
                                {**floor, "z": 12.0}])  # a floor above the ends: nothing to count
    assert same_side["tables"]["access"][1]["how"] == "no path"
    v = ls.view_parts(h)
    assert any(p.get("under") for p in v["pins"])


def test_an_underpass_is_marked_and_taken_back(folders):
    (folders / "cache" / "a.json").write_text(json.dumps(measures()))
    assert lr.mark("a", b'{"kind": "underpass", "x": 12, "y": 15, "z": 5.6}')
    assert lr.mark("a", b'{"platform": "way/2", "x": 12, "y": 20, "z": 9.6}')
    assert [k["kind"] for k in ls.marks("a")] == ["underpass", ""]
    assert "par le passage" in lr.status("a")["table"]
    assert lr.mark("a", b'{"remove": [12, 15]}') and [k["kind"] for k in ls.marks("a")] == [""]


def test_which_platform_serves_which_way_is_guessed_from_the_running_side():
    """Two tracks east to west, a platform north of them, one south, one between (an island). Trains to the east run on
    the north track (on the left), so the north platform serves the east."""
    tracks = [[[0, 0], [100, 0]], [[0, 4], [100, 4]]]
    edge = lambda y: [[10, y, 1.0], [50, y, 1.0], [90, y, 1.0]]  # noqa: E731
    plats = [{"platform": "n", "lines": ["N"], "edge": edge(7)}, {"platform": "s", "lines": ["N"], "edge": edge(-3)},
             {"platform": "i", "lines": ["N"], "edge": edge(2)}, {"platform": "a", "lines": ["A"], "edge": edge(7)}]
    dirs = [{"key": "N+", "line": "N", "label": "vers Paris", "v": [1, 0.1]}, {"key": "N-", "line": "N", "label": "vers Dreux", "v": [-1, 0]},
            {"key": "A+", "line": "A", "label": "vers Cergy", "v": [1, 0]}, {"key": "A-", "line": "A", "label": "vers Boissy", "v": [-1, 0]}]
    w = ls.platform_ways(plats, dirs, tracks)
    assert w["n"]["dirs"] == ["N+"] and w["s"]["dirs"] == ["N-"] and w["i"]["dirs"] == ["N+", "N-"]
    assert w["a"] == {"dirs": [], "how": "guess", "unknown": ["A"]}  # RER A runs on the right in places: not guessed
    t = {"directions": dirs, "platform_ways": w}
    assert ls.way_label(t, "n") == "trains vers Paris, deviné" and ls.way_label(t, "i") == "les deux sens, deviné"
    assert ls.way_label(t, "a") == "sens à préciser"


def test_the_user_says_which_trains_leave_from_a_platform(folders):
    m = measures()
    m["tables"]["directions"] = [{"key": "N+", "line": "N", "label": "vers Paris", "v": [1, 0]},
                                 {"key": "N-", "line": "N", "label": "vers Dreux", "v": [-1, 0]}]
    m["tables"]["platform_ways"] = {"way/1": {"dirs": ["N+"], "how": "guess", "unknown": []}}
    (folders / "cache" / "a.json").write_text(json.dumps(m))
    assert lr.judge("a", b'{"verdict": "oui"}', D)
    assert "trains vers Paris, deviné" in lr.status("a")["table"]
    assert lr.mark("a", b'{"kind": "direction", "platform": "way/1", "value": "N-", "x": 15, "y": 10, "z": 10}')
    st = lr.status("a")
    assert "trains vers Dreux<" in st["table"] and not st["stale"]  # a direction isn't a height: the verdict holds
    assert not lr.mark("a", b'{"kind": "direction", "platform": "way/1", "value": "X+", "x": 15, "y": 10, "z": 10}')
    assert lr.mark("a", b'{"remove": [15, 10]}') is False  # "remove" takes heights and underpasses only
    assert lr.mark("a", b'{"kind": "direction", "platform": "way/1", "value": "guess", "x": 15, "y": 10, "z": 10}')
    assert "trains vers Paris, deviné" in lr.status("a")["table"] and ls.marks("a") == []
