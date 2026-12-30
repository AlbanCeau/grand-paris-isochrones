"""The station and line pages (station_access.py): the line order and, with the data built, every page."""

import html
import re

import pytest

from idf_transit import station_access as sa


def test_line_order_lists_a_branch_after_the_trunk():
    trunk = (["a", "b", "c", "d"], 10)
    branch = (["a", "b", "x", "y"], 5)
    segs = sa._order([branch, trunk])
    assert segs[0]["stations"] == ["a", "b", "c", "d"]
    assert segs[1] == {"branch": "y", "from": "b", "stations": ["x", "y"]}


def test_depth_sources_in_words():
    assert sa.depth_source("flights (2 down) x 6 m") == (
        "estimation : 2 volées d'escaliers vers le bas sur le dessin d'Albert Guillaumes, 6 m chacune", True)
    words, approx = sa.depth_source("document: wikipedia 241286263")
    assert "oldid=241286263" in words and not approx
    words, approx = sa.depth_source("document: ratp_l12_dossier_presse_2022 p. 5")
    assert "dossier de presse de la RATP" in words and words.endswith(", p. 5") and not approx


def test_a_stated_depth_wins_over_the_flights():
    """Aimé Césaire: 22 m in two documents, 2 flights on the drawing (7 m). The newest document is the one cited."""
    from idf_transit.depth import station_depths
    from idf_transit.depth_sources import RER_DOCS

    d = station_depths().set_index(["line", "key"]).loc[("12", "aime cesaire")]
    assert d.depth_m == 22 and d.source == "document: ratp_l12_dossier_presse_2022 p. 5"
    assert {x["id"] for x in RER_DOCS} <= set(sa.DOCS)  # every document has its words on the station pages


def test_the_old_line_11_comes_from_its_profile():
    """Every reading of the 1935 profile passes its two checks (slope, escalators), and its twelve depths are the model's."""
    import importlib.util
    from pathlib import Path

    from idf_transit.depth import key, station_depths

    f = Path(__file__).parents[1] / "scripts" / "profile_depths.py"
    spec = importlib.util.spec_from_file_location("profile_depths", f)
    p = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(p)
    rows, d = p.readings(), station_depths().set_index(["line", "key"]).depth_m
    assert len(rows) == 12
    for r in rows:
        ends = p.depth(r, -p.HALF_M), p.depth(r, 0), p.depth(r, p.HALF_M)
        assert min(ends) - 0.1 <= d[("11", key(r["station"]))] <= max(ends) + 0.1, r["station"]
    assert d[("11", "belleville")] > d[("2", "belleville")]  # line 11 passes under line 2


def test_a_change_s_source_comes_from_the_feed_s_marks():
    from types import SimpleNamespace as R

    assert sa._marked(R(min_transfer_time="80")) == {}  # v9 and before
    assert sa._marked(R(in_station="")) == {}
    assert sa._marked(R(in_station="declared", station_s="100", exit_id="", entrance_id="")) == {"src": "idfm"}
    assert sa._marked(R(in_station="rule", station_s="100", exit_id="E1", entrance_id="E2")) == {
        "src": "out_in", "own": 100, "exit": "E1", "entrance": "E2"}


def test_changes_out_and_back_in_name_their_exit_and_entrance():
    s = {"entrances": [{"id": "E1", "name": "rue <A>", "kind": "idfm"}, {"id": "E2", "name": "x", "kind": "platform"}]}
    d = {"lines": {x: {"mode": "metro", "colour": "#000000", "text": "#FFFFFF"} for x in ("1", "2")}}
    t = {"s": 80, "own": 100, "exit": "E1", "entrance": "E2"}
    page = sa._outs({("1", "2"): [t, t | {"s": 97}]}, s, d, {"E1": 1, "E2": 2})
    assert "accès 1 (rue &lt;A&gt;)" in page and "accès 2 (à l&#x27;emplacement du quai)" in page
    assert "<td>1:20–1:37</td><td>1:40</td>" in page and ";" not in html.unescape(re.sub(r"<[^>]+>", " ", page))
    assert sa._outs({}, s, d, {}) == ""


def test_the_trip_box_says_the_way_out_and_back_in():
    s = {"entrances": [{"id": "E1", "name": "rue A", "kind": "idfm"}, {"id": "E2", "name": "x", "kind": "platform"}]}
    t = {"from": "P", "to": "Q", "s": 80, "own": 100, "src": "out_in", "exit": "E1", "entrance": "E2"}
    s["transfers"] = [t, t | {"to": "R", "entrance": "E1"}, t | {"to": "S", "src": "rule"}]
    ways, w = sa._ways(s, {"E1": 1, "E2": 2}), sa._wait()
    assert ways == {
        "P|Q": {"way": "on sort par l'accès 1 (rue A) et on rentre par l'accès 2 (à l'emplacement du quai)", "s": 80 - w, "own": 100 - w},
        "P|R": {"way": "on va jusqu'à l'accès 1 (rue A) et on revient", "s": 80 - w, "own": 100 - w}}


@pytest.mark.skipif(not sa.DATA.exists(), reason="missing data: the stations' (uv run idf-transit station-access)")
def test_every_page_renders():
    d = sa.data()
    for path in sa.pages():
        page = sa.page(path)
        assert page and page.startswith("<!DOCTYPE html>"), path
        text = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<(script|style)\b.*?</\1>", "", page, flags=re.S)))
        assert ";" not in text, (path, text[max(0, text.find(";") - 80):text.find(";") + 20])  # the site's writing has none
        seen = re.sub(r"<details.*?</details>", "", page, flags=re.S)  # what is read without opening anything
        assert "approximatifs" in seen, path
    slugs = [s["slug"] for s in d["stations"]]
    assert len(slugs) == len(set(slugs))
    ch = d["by_slug"]["chatelet-les-halles"]
    assert {"1", "4", "7", "11", "14", "A", "B", "D"} <= set(ch["lines"])


@pytest.mark.skipif(not sa.DATA.exists(), reason="missing data: the stations' (uv run idf-transit station-access)")
def test_a_table_each_way_between_the_street_and_the_platform():
    """The doors that let in are in the first, those that let out in the second, each with its own times."""
    d, only = sa.data(), 0
    for s in d["stations"]:
        page = sa._station_page(s, d)
        for way, title in (("in", "De la rue au quai"), ("out", "Du quai à la rue")):
            doors = [i for i, en in enumerate(s["entrances"], 1) if any(t[way] is not None for t in en["to"].values())]
            if not doors:
                continue
            table = page.split(f"<h2>{title}</h2>")[1].split("</table>")[0]
            assert [int(x) for x in re.findall(r'<tr><td><span class="n[^"]*">(\d+)</span>', table)][:len(doors)] == doors, (s["name"], title)
            for i in doors if len(s["lines"]) == 1 and not s["gpe"] else []:
                t = min(t[way] for t in s["entrances"][i - 1]["to"].values() if t[way] is not None)
                assert f">{sa._mmss(t)}" in re.search(rf'<tr><td><span class="n[^"]*">{i}</span>.*?</tr>', table)[0], (s["name"], title, i)
            only += "(sortie seulement)" in table
            assert "(sortie)" not in table and ("sortie seulement" not in table or way == "out")
    assert only > 50


def test_the_wheelchair_tag_names_the_lines_when_not_all_are():
    """Accessible: every platform of the line at the station. Alone for the whole station, with the lines for a part, nothing
    for none. A station of data from before the marks has no tag."""
    L = {x: {"mode": "metro", "colour": "#000000", "text": "#FFFFFF"} for x in ("6", "14", "15")}
    on = lambda line, ok: {"lines": [line], "wheelchair": [line] if ok else []}  # noqa: E731
    s = {"lines": ["6", "14"], "gpe": None, "platforms": [on("6", True), on("6", False), on("14", True), on("14", True)]}
    assert sa.wheelchair_lines(s) == ["14"]
    tag = sa._wheelchair_tag(s, L)
    assert "accessible fauteuil roulant" in tag and "metro-14" in tag and "metro-6" not in tag
    s["platforms"][1]["wheelchair"] = ["6"]
    assert sa._wheelchair_tag(s, L).endswith("accessible fauteuil roulant</span>")
    gpe = {"lines": ["6", "15"], "platforms": [on("6", False)], "gpe": {"platforms": [on("15", True)]}}
    assert sa.wheelchair_lines(gpe) == ["15"]
    assert sa._wheelchair_tag({"lines": ["6"], "gpe": None, "platforms": [on("6", False)]}, L) == ""
    assert sa._wheelchair_tag({"lines": ["6"], "gpe": None, "platforms": [{"lines": ["6"]}]}, L) == ""


@pytest.mark.needs("feeds")
@pytest.mark.skipif(not sa.DATA.exists(), reason="missing data: the stations' (uv run idf-transit station-access)")
def test_the_wheelchair_tag_follows_the_published_marks_not_the_models():
    """The model takes every tram stop as accessible. The pages keep to what is published: CDGVAL's platforms and the T14's
    trains are marked not to be."""
    import json

    stations = json.loads(sa.DATA.read_text())["stations"]
    sa.mark_wheelchair(stations)
    lines = {s["slug"]: sa.wheelchair_lines(s) for s in stations}
    assert not any({"CDG VAL", "T14"} & set(x) for x in lines.values())
    assert "14" in lines["chatelet-les-halles"] and "4" not in lines["chatelet-les-halles"]
    assert lines["bolivar"] == []


def test_the_depths_are_written_with_their_source(tmp_path):
    plat = {"id": "S1", "lines": ["12"], "depth": 20.0, "depth_source": "document: x"}
    gpe = {"platforms": [{"id": "GPE:1:15S", "lines": ["15"], "depth": -7.5, "depth_source": "gpe.csv: y"}]}
    s = [{"name": "Été", "platforms": [plat, plat | {"id": "S2", "depth": None}], "gpe": gpe}, {"name": "Autre", "platforms": [], "gpe": None}]
    assert sa.write_depths(s, tmp_path / "d.csv") == 2  # a platform without a depth isn't listed
    assert (tmp_path / "d.csv").read_text().splitlines()[1:] == ["Été,12,current,S1,20,document: x", "Été,15,gpe2031,GPE:1:15S,-7.5,gpe.csv: y"]
