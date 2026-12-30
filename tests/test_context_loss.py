"""The map after a lost WebGL context (ticket #64), in headless Chrome on the web export.

A phone's browser drops the page's GPU context (memory pressure, the tab in the background) and gives it back.
MapLibre rebuilt its own layers but not ours: the smoothed isochrone vanished, and its next upload went into one of
MapLibre's textures, so the place names turned to black bars. scripts/webgl_context_loss.mjs forces a loss and a
restore in each drawing (smooth, squares, line colours, the finer map, a click during the loss) and compares the map's pixels before and after,
then a loss never restored, whose message must offer a reload that keeps the view and the click."""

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

CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
DRIVER = Path(__file__).resolve().parents[1] / "scripts" / "webgl_context_loss.mjs"
# another export than outputs/web (a worktree's: idf-transit web --only current --out ...)
OUT = Path(os.environ.get("IDF_WEB_EXPORT", static_site.OUT))


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def url():
    if not (OUT / "version.json").exists() or not CHROME.exists() or not shutil.which("node"):
        pytest.skip("missing data: the web export (idf-transit web), or Chrome and Node")
    if static_site.check(OUT):
        pytest.skip("missing data: the web export is not in step with the code (idf-transit web)")
    port = _free_port()
    threading.Thread(target=static_site.serve, args=(OUT, port), daemon=True).start()
    return f"http://127.0.0.1:{port}/"


def _run(url: str, *flags: str) -> list[dict]:
    r = subprocess.run(["node", str(DRIVER), url, "", *flags], capture_output=True, text=True, timeout=900)
    rows = [json.loads(line) for line in r.stdout.splitlines() if line.startswith("{")]
    assert r.returncode == 0, rows or r.stderr[-2000:]
    return [x for x in rows if "case" in x]


def test_the_map_comes_back_after_a_lost_context(url):
    rows = _run(url)
    assert {r["case"] for r in rows} == {"smooth", "squares", "lines", "click-during-loss", "fine"}, rows
    for r in rows:
        assert r["ok"] and r["smoothLayers"] == 4, r


def test_a_context_never_restored_offers_a_reload_that_keeps_the_click(url):
    (r,) = _run(url, "--never")
    assert r["message"] and r["reloaded"]["drawn"], r
