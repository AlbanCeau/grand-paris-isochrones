"""What using the map costs, in headless Chrome on the web export (the user, 2026-12-30: "There's nothing I hate more than a website that
makes my laptop hot"): the pointer moved over the map draws none of it again, and the finer map (several seconds of a whole core after each
click) is computed only when asked for."""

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
DRIVER = Path(__file__).parent / "js" / "page_use.mjs"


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
    out = subprocess.run(["node", str(DRIVER), f"http://127.0.0.1:{port}/"], capture_output=True, text=True, timeout=300, check=True).stdout
    return {c["name"]: c for c in map(json.loads, out.splitlines())}


def of(cases, name):
    c = cases[name]
    assert "error" not in c, c
    assert not c["errors"], c["errors"]
    return c["out"]


def on_its_cell(s):
    return s["shown"] and s["mark"] == pytest.approx(s["cell"], abs=1)


@pytest.mark.parametrize("map_", ["no isochrone", "isochrone"])
def test_the_pointer_moving_draws_no_map(cases, map_):
    s = of(cases, "hover")[map_]
    assert s["cells"] > 5, s  # it did go from cell to cell
    assert s["frames"] == 0, s
    assert s["at"]["hovered"] == s["under"], s  # the last move is read
    assert on_its_cell(s["at"]), s


def test_the_panel_gives_the_cell_s_time(cases):
    s = of(cases, "hover")["isochrone"]["at"]
    assert s["panel"] and str(s["minutes"]) in s["text"], s


def test_the_colours_hide_the_mark_as_they_would_a_layer_under_them(cases):
    out = of(cases, "hover")
    assert out["no isochrone"]["at"]["dark"] == pytest.approx(0.25)
    assert 0.02 < out["isochrone"]["at"]["dark"] < 0.15, out["isochrone"]


def test_the_mark_follows_the_map_and_goes_with_the_pointer(cases):
    out = of(cases, "hover")
    assert on_its_cell(out["moved"]), out["moved"]
    assert not out["left"]["shown"] and not out["left"]["panel"], out["left"]
    assert out["back"]["panel"] and on_its_cell(out["back"]), out["back"]


def test_the_map_at_rest_after_a_zoom_is_whole(cases):
    """The former zoom's station dots, larger, stayed over the new ones until the map was drawn again: the pointer's moves hid it."""
    out = of(cases, "zoomed")
    assert out["dots"] > 10 and out["same"], out


def test_the_finer_map_is_computed_only_when_asked_for(cases):
    out = of(cases, "finer")
    assert out["standard"] == {"shown": False, "asked": 0, "level": "0"}
    assert out["detailed"]["shown"] and out["detailed"]["asked"] > 0, out["detailed"]
    assert not out["again"]["shown"], out["again"]
