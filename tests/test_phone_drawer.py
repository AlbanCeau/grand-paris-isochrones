"""The map on a phone, in headless Chrome on the web export: it opens on Paris, its drawer is fully open or fully closed, the Parameters are
the drawer's second page (a swipe to the left, or the button), Share opens the phone's own menu with the link to the map, the isochrone is grey while the next one computes, and on every colour
scale the numbers stand under the edges between the colours (the user, 2026-12-29)."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import threading
from pathlib import Path

import pytest

from idf_transit import static_site

CHROME = Path(os.environ.get("IDF_CHROME", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"))
DRIVER = Path(__file__).parent / "js" / "phone_drawer.mjs"
W, H, HANDLE = 375, 812, 40  # the screen, and the drawer closed (20-map.js SHEET_CLOSED)


@pytest.fixture(scope="module")
def cases():
    if not (static_site.OUT / "version.json").exists() or not CHROME.exists() or not shutil.which("node"):
        pytest.skip("needs the web export (idf-transit web), Chrome and Node")
    if static_site.check(static_site.OUT):
        pytest.skip("the web export is not in step with the code (idf-transit web)")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    threading.Thread(target=static_site.serve, args=(static_site.OUT, port), daemon=True).start()
    out = subprocess.run(["node", str(DRIVER), f"http://127.0.0.1:{port}/"], capture_output=True, text=True, timeout=600, check=True).stdout
    return {c["name"]: c for c in map(json.loads, out.splitlines())}


def of(cases, name):
    c = cases[name]
    assert "error" not in c, c
    assert not c["errors"], c["errors"]
    return c["out"]


def closed(s):
    return not s["open"] and s["drawer"] == s["handle"] == [0, H - HANDLE, W, HANDLE]


def opened(s):  # as tall as what it holds, the handle over its top
    return s["open"] and s["hiddenPx"] == 0 and s["drawer"][1] + s["drawer"][3] == H and s["handle"][1] == s["drawer"][1] and s["drawer"][3] > 300


def on_drawer(s):
    return opened(s) and s["drawer"][0] == 0 and s["drawerSeen"] and s["params"] is None


def on_params(s):  # in the drawer's place, the drawer out of reach, the map's scale still there
    return opened(s) and s["params"] == [0, *s["drawer"][1:]] and not s["drawerSeen"] and s["scaleSeen"]


def test_opens_on_paris_with_the_drawer_closed(cases):
    state, view = of(cases, "opening")
    assert closed(state)
    assert abs(view["paris"][0] - W / 2) < 15 and abs(view["paris"][1] - (H - HANDLE) / 2) < 15, view
    assert view["across"] == pytest.approx(0.373, abs=0.005)  # degrees: 27 km


def test_a_tap_on_the_handle_opens_then_closes(cases):
    first, then = of(cases, "tapped")
    assert on_drawer(first), first
    assert closed(then), then


def test_a_pull_goes_all_the_way(cases):
    up, down, nudged = of(cases, "pulled")
    assert on_drawer(up), up
    assert closed(down), down
    assert on_drawer(nudged), nudged  # 10 px: as it was


def test_the_parameters_are_a_swipe_away(cases):
    left, right, short = of(cases, "swiped")
    assert on_params(left), left
    assert on_drawer(right), right
    assert on_drawer(short), short  # 60 px, slowly: back in place


def test_the_button_and_the_cross_do_the_same(cases):
    there, back = of(cases, "button")
    assert on_params(there), there
    assert on_drawer(back), back


def test_a_slider_keeps_its_own_gesture(cases):
    (s,) = of(cases, "slider")
    assert on_drawer(s) and int(s["cut"]) < 60, s


def test_touching_the_map_closes_the_drawer(cases):
    (s,) = of(cases, "map_touched")
    assert closed(s), s


def test_a_window_widened_then_narrowed(cases):
    wide, phone = of(cases, "widened")
    assert wide == {"params": True, "right": 0, "panel": "visible", "handle": "none"}  # a computer: the column on the right
    assert on_params(phone), phone


def test_share_opens_the_phone_s_own_menu_with_the_link(cases):
    _, shared, _, closed_menu, _, no_menu, with_drawer = of(cases, "shared")
    (given,) = shared["given"]
    assert given["url"] == shared["link"] == shared["bar"] and "#o=2.37440,48.84430&" in given["url"], shared
    assert given["title"] and shared["says"] == "Partager" and shared["others"] == 0, shared
    x, y, w, h = shared["box"]
    assert h >= 40 and x > W / 2 and x + w <= W and y + h < H - HANDLE, shared  # a finger's, on the map
    assert closed_menu["says"] == "Partager" and len(closed_menu["given"]) == 1, closed_menu  # closed without a choice: nothing more
    assert no_menu["says"] in ("Lien copié", "Lien dans la barre d'adresse") and no_menu["bar"] == no_menu["link"], no_menu
    assert with_drawer == "none"  # the drawer open leaves it no room


def test_the_isochrone_is_grey_while_the_next_one_computes(cases):
    (seen,) = of(cases, "stale")
    grey = {k for k, s in seen.items() if s["grey"]}
    assert grey == {"while it computes", "its map, a third asked for", "another hour"}, seen
    assert seen["while it computes"]["chroma"] < 0.8 * seen["just after another"]["chroma"], seen  # the lines keep their colours


def test_the_numbers_stand_between_the_colours(cases):
    (scales,) = of(cases, "scales")
    assert len(scales) == 18
    for name, s in scales.items():
        assert s["places"] == s["colors"] + 1, (name, s)
        assert s["off"] <= 0.5 and s["room"] >= 3, (name, s)
    assert scales["time 60"]["labels"] == ["0", "10", "20", "30", "40", "50", "60"]
    for name in ("pop within reach", "jobs within reach", "density pop", "density jobs"):  # the last colour: that much and over
        assert scales[name]["labels"][-1] == "" and scales[name]["labels"][-2], name
