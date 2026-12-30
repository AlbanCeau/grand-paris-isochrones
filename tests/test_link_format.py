"""The format of the links to a map is frozen (the user, 2026-12-26: "pin the link format so no linkrot occurs on the image download"):
a saved picture carries one as a QR code. This holds what those links can say against the page's sources, without a browser, so a
renamed menu value, a retired network or a changed default fails here first. tests/test_share_link.py opens links already made.

When a test fails, the links already out are about to open another map. Don't edit the expected values: keep the old meaning readable in
templates/map/98-link.js (LINK_NOW for a value replaced), then add to the lists here."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from idf_transit import scenarios, static_site, tab_layers

TEMPLATES = Path(__file__).resolve().parents[1] / "src" / "idf_transit" / "templates"
PAGE = (TEMPLATES / "map.html").read_text(encoding="utf-8")
JS = {p.name: p.read_text(encoding="utf-8") for p in (TEMPLATES / "map").glob("*.js")}
READER, WRITER = JS["98-link.js"], JS["96-export.js"]
LINKS = json.loads((Path(__file__).parent / "data" / "saved_links.json").read_text(encoding="utf-8"))["links"]

# format 1, as the links made from 2026-12-26 on say it: never shorten these lists
KEYS = "o t n sf dep m cut col timed den min kind off hide sq c z".split()
VALUES = {
    "n": ["current", "gpe2027", "gpe2029", "gpe2031"],
    "t": ["city", "pop", "jobs"],
    "m": ["time", "reach", "city", "gain", "pct", "lost", "lostpct"],
    "col": ["time", "line", "speed"], "den": ["pop", "jobs"], "min": ["45", "60", "75", "90"], "kind": ["within", "needed"],
    "off": ["live", "isochrones", "bus", "metro", "rer", "transilien", "tram", "stations", "departements", "communes", "roads", "basemap"],
}
LEVELS = ([10e3, 25e3, 50e3, 100e3, 250e3, 500e3, 1e6, 2e6, 3e6, 5e6, 7e6, 9e6],
          [10e3, 25e3, 50e3, 100e3, 250e3, 500e3, 1e6, 1.5e6, 2e6, 3e6, 4e6, 5e6])


def _options(menu: str) -> list[str]:
    return re.findall(r'<option value="([^"]+)"', re.search(rf'<select[^>]*id="{menu}">(.*?)</select>', PAGE, re.S).group(1))


def _offered() -> dict[str, list[str]]:
    modes = re.search(r"function syncModes\(\).*?\n}\n", JS["80-tabs.js"], re.S).group(0)
    return {"n": list(scenarios.MAP_NETWORKS), "t": re.findall(r'data-tab="(\w+)"', PAGE), "m": re.findall(r'\["(\w+)", (?:tr\(|L`)', modes),
            "col": _options("live-color"), "den": re.findall(r'name="density" value="(\w+)"', PAGE), "min": _options("city-minutes"),
            "kind": _options("reach-kind"), "off": re.findall(r'data-group="(\w+)"', PAGE)}


def _replaced() -> dict[str, str]:
    return dict(re.findall(r'\["(\w+=[^"]+)", "([^"]+)"\]', re.search(r"const LINK_NOW = new Map\((.*?)\);", READER, re.S).group(1)))


@pytest.mark.parametrize("key", VALUES)
def test_every_value_a_link_can_say_still_opens(key):
    offered, now = _offered()[key], _replaced()
    lost = [v for v in VALUES[key] if v not in offered and now.get(f"{key}={v}") not in offered]
    assert not lost, f"links made with {key}={lost} no longer open: name their successor in 98-link.js LINK_NOW"


def test_the_keys_are_read_and_no_other_is_written():
    read = set(re.findall(r'h\.(?:get|has)\("(\w+)"\)|pt\("(\w+)"\)', READER))
    read = {a or b for a, b in read}
    assert set(KEYS) <= read, f"no longer read: {set(KEYS) - read}"
    written = set(re.findall(r'add\("(\w+)"', WRITER.split("function mapLink")[1].split("\n}\n")[0]))
    assert written <= set(KEYS), f"new keys {written - set(KEYS)}: add them to KEYS, with a link to tests/data/saved_links.json"


def test_what_a_link_leaves_out_is_still_the_default():
    """A link doesn't say what is as the page opens: colours by time, at random, no density, every layer on, smooth."""
    assert _options("live-color")[0] == "time" and 'id="live-color">' in PAGE and "selected" not in PAGE.split('id="live-color">')[1].split("</select>")[0]
    boxes = {m[1] or m[2]: "checked" in m[0] for m in re.finditer(r'<input[^>]*type="checkbox"[^>]*?(?:data-group="(\w+)"|id="([\w-]+)")[^>]*>', PAGE)}
    assert all(boxes[g] for g in VALUES["off"]), {g: boxes[g] for g in VALUES["off"]}
    assert boxes["smooth"] and boxes["modes-off"] and not boxes["live-timed"] and not boxes["stepfree"], boxes
    assert re.search(r'name="density" value="none" checked', PAGE)


def test_numbers_and_places_are_read_as_before():
    assert tuple(map(list, tab_layers.NEEDED_LEVELS)) == LEVELS, "a link names a level by its rank (kind=needed&cut=3): the old ranks must open the same number"
    low, high, step = map(int, re.search(r'id="live-cut" min="(\d+)" max="(\d+)" step="(\d+)"', PAGE).groups())
    assert low <= 15 and high >= 120 and 5 % step == 0
    low, high, step = map(int, re.search(r'id="reach-cut" min="(\d+)" max="(\d+)" step="(\d+)"', PAGE).groups())
    assert low <= 5 and high >= 120 and 5 % step == 0
    w, s, e, n = json.loads(re.search(r"LINK_BOUNDS = (\[[^\]]+\])", READER).group(1))
    assert w <= 1.2 and s <= 48.0 and e >= 3.7 and n >= 49.3
    assert 'i < 48; i++' in JS["40-live.js"], "the departures: every half hour of the day, HH:MM"


def test_the_address_stays():
    """The QR code of a picture: https://transports.albanceau.com/#…, the map at the site's root."""
    assert 'EXPORT_SITE = "transports.albanceau.com"' in WRITER and "mapLink(`https://${EXPORT_SITE}/`)" in WRITER
    assert static_site.SITE == "https://transports.albanceau.com/"


def test_the_links_already_made_use_the_format():
    for name, c in LINKS.items():
        said = dict(p.split("=", 1) for p in c["link"].lstrip("#").split("&"))
        assert set(said) <= set(KEYS), name
        for k in VALUES.keys() & said.keys():
            assert set(said[k].split(",")) <= set(VALUES[k]), (name, k, said[k])
