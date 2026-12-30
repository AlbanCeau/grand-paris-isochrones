"""The map page in a browser (headless Chrome on the web export): settings changed while an isochrone computes.

A step-free box ticked during the first click's computation showed the current network's isochrone under it, line 3
included (the change re-ran the query from the point drawn, which didn't exist yet: 40-live.js liveRequery)."""

from __future__ import annotations

import json
import shutil
import socket
import subprocess
import threading
from pathlib import Path

import pytest

from idf_transit import static_site

CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
DRIVER = Path(__file__).parent / "js" / "settings_during_query.mjs"
pytestmark = pytest.mark.needs("stepfree")


def _step_free_lines() -> set[str]:
    """The lines the step-free timetable runs (metro 14; 11 and 13 between their accessible stations; Orlyval...):
    what a step-free isochrone may ride. Not metro 3."""
    import zipfile

    import pandas as pd

    from idf_transit import scenarios

    with zipfile.ZipFile(scenarios.feed_path("current-stepfree")) as z:
        routes = pd.read_csv(z.open("routes.txt"), dtype=str, keep_default_na=False)
        trips = pd.read_csv(z.open("trips.txt"), dtype=str, keep_default_na=False, usecols=["route_id"])
    rail = routes.route_type.isin(["0", "1", "2"])  # tram (Orlyval and CDGVAL too), metro, train: the key's lines
    return set(routes.route_short_name[rail & routes.route_id.isin(set(trips.route_id))])


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def page_cases():
    if not (static_site.OUT / "version.json").exists() or not CHROME.exists() or not shutil.which("node"):
        pytest.skip("missing data: the web export (idf-transit web), or Chrome and Node")
    if static_site.check(static_site.OUT):
        pytest.skip("missing data: the web export is not in step with the code (idf-transit web)")
    port = _free_port()
    threading.Thread(target=static_site.serve, args=(static_site.OUT, port), daemon=True).start()
    out = subprocess.run(["node", str(DRIVER), f"http://127.0.0.1:{port}/"], capture_output=True, text=True,
                         timeout=900, check=True).stdout
    return {c["name"]: c for c in map(json.loads, out.splitlines())}


def test_stepfree_ticked_during_the_first_click_draws_the_stepfree_network(page_cases):
    c = page_cases["stepfree_ticked_during_first_click"]
    assert c["during"] == [True], "the box was ticked after the query ended: the case tests nothing"
    assert c["drawn"] == c["wanted"] == "current-stepfree", c
    allowed = _step_free_lines()
    assert "3" not in allowed
    assert set(c["lines"]) <= allowed, f"metro lines that aren't step-free: {set(c['lines']) - allowed}"


def test_network_changed_during_the_first_click_draws_that_network(page_cases):
    c = page_cases["network_changed_during_first_click"]
    assert c["during"] == [True]
    assert c["drawn"] == c["wanted"] == "gpe2031", c


def test_line_colours_chosen_during_the_first_click_get_their_tags(page_cases):
    c = page_cases["line_colours_chosen_during_first_click"]
    assert c["line_mode"] and c["tags"], c


def test_a_setting_changed_during_a_new_click_keeps_the_new_click(page_cases):
    c = page_cases["setting_changed_during_a_new_click"]
    assert c["during"] == [True]
    assert c["drawn"] == c["wanted"] == "current-stepfree", c
    assert c["origin"] == {"lng": 2.32, "lat": 48.84}, f"the previous click came back: {c['origin']}"
    assert set(c["lines"]) <= _step_free_lines(), c["lines"]


# From rue de Lévis: 6,771 cells with the trip count (7,034 on the page, which fills some in), 9,811 without it. 3,894 and 8,825
# before Villiers - Champigny - Bry opened on the RER E and line P (new_stops): their trains beyond it take 100 s more
MOST_CLAMPED = 8500


@pytest.mark.parametrize("case", ["timed_gpe_against_current", "timed_gpe_against_current_mobile"])
def test_timed_departures_never_show_slower_than_today(page_cases, case):
    """The median over catchable trips (propagation.rs timed_pick) rose on the 2031 network where new trips arrive
    earlier but take longer: 2,156 cells "slower with the GPE" from rue de Lévis. The engine now takes the median over
    as many trips as the current network has (timed_pick_keep: 18 cells left, where one new trip replaces several),
    and the page clamps those (40-live.js clampTimed), reach counts included. Since the RER E to Mantes takes line J's
    trains (ticket #73) the page also clamps real losses, not shown by the user's decision (2026-12-25): 3,894 cells from
    rue de Lévis, of which about 2% come from the rule. Without the trip count, twice as many."""
    untimed, c = page_cases[case]["during"][-2:]
    assert c["low"] is case.endswith("_mobile"), c  # the phone case reports 4 GB: the low-memory path
    assert not untimed["timed"] and c["timed"] and c["ref"] == "current", (untimed, c)
    for name, low in (("timed_first_click_mobile", True), ("timed_first_click_phone8", False)):
        first = page_cases[name]["during"][-1]
        assert first["clamped"] < MOST_CLAMPED and first["slower"] == 0 and first["low"] is low, (name, first)
    assert c["clamped"] < MOST_CLAMPED, f"{c['clamped']} cells clamped: the engine's trip count (timed_pick_keep) isn't applied"
    assert c["slower"] == 0, c
    # the panel's reach moves with the clamped minutes. The server's and
    # the page's weights differ by a few residents in millions, timed or not (untimed: 23 of 6.4M)
    for r in (untimed, c):
        for k in ("pop60", "jobs60"):
            assert abs(r[k] - r["panel_" + k]) <= 1e-5 * r[k], (untimed, c)


def test_the_line_colours_legend_lists_the_lines_in_view(page_cases):
    """The user, 2026-12-25: the legend shows only the lines in the current view (40-live.js tagsInView)."""
    wide, close = page_cases["legend_lists_the_lines_in_view"]["during"][-2:]
    lines = [r for r in close["rows"] if r in close["all"]]
    assert set(close["shown"]) <= set(lines), close
    assert len(lines) <= len(close["shown"]) + 1, f"lines not in view: {set(lines) - set(close['shown'])}"  # one at the edge
    assert len(close["shown"]) < 15 < len(wide["shown"]) <= len(wide["all"]), (wide, close)


def test_a_comparison_with_today_shows_no_loss(page_cases):
    """The user, 2026-12-25, on the About page: the losses the RER E to Mantes brings aren't shown (40-live.js gainClass,
    slowerThanToday)."""
    c = page_cases["no_loss_against_today"]["during"][-1]
    assert c["ref"] == "current" and c["slower"] > 100, f"no loss to hide: the case tests nothing ({c})"
    assert c["lossColours"] == 0, c
    assert not any(w in c["text"] + c["keys"] for w in ("slower", "plus lent")), c


def test_the_access_maps_show_no_loss_against_today(page_cases):
    """The user, 2026-12-30: the same on the access maps (80-tabs.js reachChange, showNeeded). Fewer jobs around Houilles, or more
    minutes to reach them, stay grey."""
    for c in [x for x in page_cases["no_loss_on_the_access_maps"]["during"] if isinstance(x, dict)]:
        assert c.get("ref") == "current" and c["fewer"] > 100 and c["more"] > 1000, f"nothing to hide: the case tests nothing ({c})"
        assert c["coloured"] == 0 and not any(w in c["text"] for w in ("red", "rouge")), c


def test_every_network_opens_on_the_same_view_without_comparison(page_cases):
    """The user, 2026-12-25: isochrones, access and the city open the same way on every network, a comparison only when
    chosen in the Show menu (80-tabs.js syncModes)."""
    today, future, chosen, back, again = [x for x in page_cases["networks_open_on_the_same_view"]["during"] if isinstance(x, list)]
    plain = ["time", "reach", "city"]
    assert all("gain" in m["offered"] for m in future), "no comparison offered: the case tests nothing"
    assert chosen[0]["shown"] == "gain"
    for menus in (today, future, back, again):
        assert [m["shown"] for m in menus] == plain, menus


def test_the_walks_all_the_way_come_after_the_first_drawing(page_cases):
    """Ticket #88: the map is drawn before the streets of the long walks are fetched, and again if they change a cell. The
    hover box gives the time drawn, before and after, and the finer map waits."""
    for case, low in (("walks_after_the_first_drawing", False), ("walks_after_the_first_drawing_mobile", True)):
        c = page_cases[case]["during"][-1]
        first, second = c["drawings"]
        assert c["low"] is low and (first["walks"], first["again"], first["hover"], first["fine"]) == ("later", False, "&walks=0", False), c
        assert (second["walks"], second["again"], second["hover"], second["fine"]) == (None, True, "", not low), c
        assert c["changed"] > 1000 and c["slower"] == 0, c
        before, after = c["cell"]
        assert c["without"] == [None if before == 255 else before, False] and c["now"] == [after, True], c


def test_the_map_is_drawn_once_when_no_walk_is_sooner(page_cases):
    c = page_cases["no_walks_from_the_middle"]["during"][-1]
    assert len(c["drawings"]) == 1 and c["state"] in (None, "in") and c["now"] == [c["cell"][1], False], c


def test_a_new_click_drops_the_walks_of_the_last(page_cases):
    c = page_cases["a_click_during_the_walks"]
    assert c["origin"] == {"lng": 2.4, "lat": 48.863}, c
    assert [d["lng"] for d in c["during"][-1]["drawings"]][0] == 3.2994 and c["during"][-1]["state"] in (None, "in"), c


def test_a_panel_opened_or_closed_leaves_the_map_where_it_was(page_cases):
    """The trip detail and the parameters take their column from the map's width. MapLibre keeps the centre of a map
    that is resized: closing the detail slid everything by 180 px (20-map.js mapRoom)."""
    start, *after = page_cases["panels_leave_the_map_still"]["during"]
    assert [round(start["width"] - w["width"]) for w in after] == [360, 640, 280, 0], "a panel didn't open or close"
    for w in after:
        assert abs(w["x"] - start["x"]) < 1 and abs(w["y"] - start["y"]) < 1, (start, w)


def test_the_corner_names_the_sources_and_the_timetables_day(page_cases):
    """The user, 2026-12-26: "little info panel lacking some info here", "and the date of the timetables used there" (20-map.js
    cornerCredits). On loading the base map's credits alone, ours with the first click, all put away with the second."""
    load, asked, away = [x for x in page_cases["the_corner_names_the_sources"]["during"] if isinstance(x, list)]
    base, ours, day = asked
    assert "OpenStreetMap" in load[0] and not load[1], load
    assert "OpenStreetMap" in base and all(w in ours for w in ("Île-de-France Mobilités", "INSEE", "IGN", "Conveyal R5")), asked
    assert day[:4] in ours and str(int(day[8:])) in ours, asked
    assert away[:2] == ["", ""], away


def test_the_corner_says_which_timetables_are_generated(page_cases):
    """The user, 2026-12-26: "horaires pour les lignes actuelles basés sur ceux publiés pour le 22 Décembre 2026, horaires synthétiques pour la
    ligne 15": the lines of the network shown (20-map.js cornerCredits)."""
    today, future = [x[1] for x in page_cases["the_corner_names_the_generated_lines"]["during"] if isinstance(x, list)]
    assert "synth" not in today and "synth" in future and "15, 16, 17, 18" in future and "RER E" in future, (today, future)


def test_the_arrows_are_explained_the_first_time_only(page_cases):
    """The user, 2026-12-26: "the first display of another network (use the cache to determine it) deserves a hint" (80-tabs.js turnsHint)."""
    today, other, compared, back = [x for x in page_cases["the_arrows_are_explained_once"]["during"] if isinstance(x, dict)]
    assert today["hint"] == [] and today["seen"] is None, today
    assert len(other["hint"]) == 1 and other["seen"] == "1" and other["mode"] == "time", other
    assert compared["hint"] == [] and compared["mode"] == "gain", compared
    assert back["hint"] == [] and back["mode"] == "time", back
    alone, = [x for x in page_cases["the_arrows_are_explained_without_an_isochrone"]["during"] if isinstance(x, dict)]
    assert len(alone["hint"]) == 1, alone


def test_a_tablet_held_upright_keeps_its_networks_in_reach(page_cases):
    """Beside the trip panel the 2029 and 2031 buttons were under the view's menu, and the Parameters left 160 px of map (2026-12-26)."""
    panel, params = [x for x in page_cases["a_tablet_keeps_its_networks_in_reach"]["during"] if isinstance(x, dict)]
    assert panel["open"] and panel["gap"] > 0 and not panel["params"], panel
    assert params["open"] and params["gap"] > 0 and params["params"] and params["map"] >= 400, params
