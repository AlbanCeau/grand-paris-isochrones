"""The link to a map (Share, and the QR code of a saved picture), in headless Chrome on the web export: opened in a fresh page, it shows
the same map on every tab (templates/map/96-export.js mapLink, 98-link.js openLink. Ticket #24). And the links already made
(data/saved_links.json) open the map they were made from, for good: the format is frozen (tests/test_link_format.py)."""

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
DRIVER = Path(__file__).parent / "js" / "share_link.mjs"
SAVED = json.loads((Path(__file__).parent / "data" / "saved_links.json").read_text(encoding="utf-8"))["links"]
CASES = ("gain_2031", "stepfree_timed_lines", "hidden_lines_squares", "city", "residents", "jobs_needed", "bad_values")
pytestmark = pytest.mark.needs("stepfree")


@pytest.fixture(scope="module")
def links():
    if not (static_site.OUT / "version.json").exists() or not CHROME.exists() or not shutil.which("node"):
        pytest.skip("missing data: the web export (idf-transit web), or Chrome and Node")
    if static_site.check(static_site.OUT):
        pytest.skip("missing data: the web export is not in step with the code (idf-transit web)")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    threading.Thread(target=static_site.serve, args=(static_site.OUT, port), daemon=True).start()
    out = subprocess.run(["node", str(DRIVER), f"http://127.0.0.1:{port}/"], capture_output=True, text=True, timeout=600, check=True).stdout
    return {c["name"]: c for c in map(json.loads, out.splitlines())}


@pytest.mark.parametrize("case", CASES)
def test_a_link_opens_the_map_it_was_made_from(links, case):
    c = links[case]
    assert "error" not in c, c
    assert c["opened"] == c["set"]
    assert len(c["link"]) <= 271  # what a QR code of the saved picture holds (94-qr.js)


@pytest.mark.parametrize("name", SAVED)
def test_a_link_already_made_opens_the_same_map(links, name):
    c = links[name]
    assert "error" not in c, c
    assert c["opened"] == SAVED[name].get("opens", SAVED[name]["link"]), "a saved picture's QR code opens another map (98-link.js)"
