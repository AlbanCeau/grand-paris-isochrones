"""The trip detail's panel on the published site (ticket #75), in headless Chrome: a right click, a link, a phone's card and a
long press open it, and its links lead to pages the site has. What it shows beside the local server's:
scripts/detail_identity.py."""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

from idf_transit import static_site

from test_page_queries import CHROME, _free_port

DRIVER = Path(__file__).parent / "js" / "detail_online.mjs"
pytestmark = pytest.mark.needs("stepfree")
PANEL = {"detail", "journey"}


@pytest.fixture(scope="module")
def cases():
    if not (static_site.OUT / "version.json").exists() or not CHROME.exists() or not shutil.which("node"):
        pytest.skip("missing data: the web export (idf-transit web), or Chrome and Node")
    if static_site.check(static_site.OUT):
        pytest.skip("missing data: the web export is not in step with the code (idf-transit web)")
    port = _free_port()
    threading.Thread(target=static_site.serve, args=(static_site.OUT, port), daemon=True).start()
    out = subprocess.run(["node", str(DRIVER), f"http://127.0.0.1:{port}/"], capture_output=True, text=True, timeout=600, check=True).stdout
    return {c["name"]: c for c in map(json.loads, out.splitlines())}


def _is_the_maps(r: dict) -> None:
    """An hour of departures, one of them marked, whose minutes are the map's for the place."""
    assert r["n"] == 60 and r["first"] == r["departure"][11:16], r
    assert r["shown"] == [r["map"]], r
    assert r["vehicles"] and "&d=" in r["hash"], r


@pytest.mark.parametrize("case", ["right_click", "link", "phone_card", "phone_long_press"])
def test_the_panel_opens_on_the_published_site(cases, case):
    """It was the local server's only: no menu, no button on the card, a link's place left out."""
    c = cases[case]
    assert c.get("menu", True) and c.get("card", True), c
    assert c["reads"], c
    for r in c["reads"]:
        _is_the_maps(r)
    assert not c["errors"], c["errors"]
    if "before" in c:
        assert not PANEL & set(c["before"]["asked"]), "a click asks nothing for the panel until it opens"


@pytest.mark.parametrize("case", ["timed", "timed_stepfree"])
def test_departures_timed_to_the_timetable_have_their_own_list(cases, case):
    """The timed rider's trips, the map's own among them. Compared with today's network too, where the map takes its median over as many
    trips as that one has. On wheels, no walking figure."""
    c = cases[case]
    [r] = c["reads"]
    assert r["timed"] and 1 < r["n"] < 60 and r["shown"] == [r["map"]] and str(r["map"]) in r["says"], r
    assert "&timed=1" in r["hash"] and "&d=" in r["hash"], r
    assert (r["wheels"] > 0) == (case == "timed_stepfree") and not c["errors"], c


@pytest.mark.parametrize("case", ["right_click", "link", "phone_card"])
def test_an_opened_departure_has_its_walks_and_links_the_site_answers(cases, case):
    c = cases[case]
    assert c["drawn"] and len(c["walks"]) == 2 and min(c["walks"]) > 2, c  # along the streets, not from end to end
    kinds = {x["to"].split("/")[0] for x in c["links"]}
    assert kinds == {"stations", "horaires"}, c["links"]
    assert all(x["ok"] for x in c["links"]), [x for x in c["links"] if not x["ok"]]
    assert c["graph"] == {"marked": True, "pointed": True, "still": True, "left": True}, c["graph"]


def test_the_panel_follows_the_departure_and_the_network(cases):
    c = cases["right_click"]
    assert [(r["scenario"], r["departure"][11:16]) for r in c["reads"]] == [("current", "08:00"), ("current", "18:00"), ("gpe2031", "18:00")]


@pytest.mark.parametrize("case", ["right_click", "phone_card"])
def test_closed_the_panel_asks_nothing_more(cases, case):
    closed = cases[case]["closed"]
    assert closed["hidden"] and closed["minis"] == 0 and "&d=" not in closed["hash"], closed
    assert not PANEL & set(closed["asked"]), "closed, a new click asks nothing for it"
