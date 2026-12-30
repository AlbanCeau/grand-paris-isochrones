"""The map's delays switch (settings.map_delays): an optional module, off by default (the user, 2026-12-23),
``--delays`` or IDF_MAP_DELAYS=1 turn it on, ``--no-delays`` or IDF_MAP_DELAYS=0 off.
Off, the map routes on the published timetable: the live server answers no ``real`` request, the page asks none,
the web export carries no network with its delays (no ``stretch``), and there is no delays page."""

import json

import numpy as np
import pytest

from idf_transit import settings


@pytest.fixture
def delays(monkeypatch):
    """Set the switch for one test (the settings as the process starts them, but for it)."""
    monkeypatch.delenv("IDF_MAP_DELAYS", raising=False)

    def set_(on: bool) -> None:
        monkeypatch.setattr(settings, "_CURRENT", [settings.Settings(map_delays=on)])

    return set_


def test_the_map_counts_no_delays_by_default(monkeypatch):
    assert not settings.Settings().map_delays and not settings.Settings.from_env({}).map_delays
    for off in ("0", "false", "no"):
        assert not settings.Settings.from_env({"IDF_MAP_DELAYS": off}).map_delays
    for on in ("1", "true", "yes"):
        assert settings.Settings.from_env({"IDF_MAP_DELAYS": on}).map_delays
    # not a model setting: no cache key moves with it
    assert settings.Settings.from_env({"IDF_MAP_DELAYS": "0"}).model == settings.Settings().model


def test_no_delays_on_the_command_line(monkeypatch, delays):
    from idf_transit import cli

    delays(True)
    seen = []
    monkeypatch.setattr(cli, "cmd_web", lambda a: seen.append(settings.map_delays()))
    cli.main(["web", "--check"])
    monkeypatch.setenv("IDF_MAP_DELAYS", "1")  # restored after the test, as main sets it for the processes it starts
    cli.main(["--no-delays", "web", "--check"])
    import os

    assert os.environ["IDF_MAP_DELAYS"] == "0"  # the processes it starts (one-hour cities) too
    cli.main(["--delays", "web", "--check"])
    assert seen == [True, False, True]
    assert os.environ["IDF_MAP_DELAYS"] == "1"
    with pytest.raises(SystemExit):  # one or the other
        cli.main(["--delays", "--no-delays", "web", "--check"])


def test_switched_off_the_live_server_answers_no_real_request(delays):
    from idf_transit import live

    q = {"real": ["1"], "scenario": ["current"]}
    delays(True)
    assert live._real(q) and live._run(q) == "current-asrun"
    delays(False)
    assert not live._real(q) and live._run(q) == "current"
    assert live._own_names(q, {"scenario": "current"}) == {"scenario": "current"}


def test_switched_off_the_page_asks_for_no_delays(monkeypatch, delays):
    from idf_transit import webmap

    monkeypatch.setattr(webmap, "build_payload", lambda live: {})
    monkeypatch.setattr(webmap, "render_html", lambda payload, icon: payload)
    raster = {"width": 1, "height": 1, "corners": [], "lattice": [], "n_cells": 1}
    delays(True)
    assert "delays" not in webmap.live_page(raster, "2026-12-22", {"pop": 1, "jobs": 1})["live"]  # the page as before
    delays(False)
    assert webmap.live_page(raster, "2026-12-22", {"pop": 1, "jobs": 1})["live"]["delays"] is False
    # and the page's script reads it: no real=1 asked, no delays page linked, no "Delays counted" said
    from pathlib import Path

    js = Path(webmap.__file__).parent / "templates" / "map"
    live_js = (js / "40-live.js").read_text(encoding="utf-8")
    assert "const delaysOn = () => LIVE.delays !== false;" in live_js
    assert "const realOn = () => delaysOn() && !timedOn();" in live_js
    assert "DATA.live.delays !== false" in (js / "00-i18n.js").read_text(encoding="utf-8")
    assert 'tr("Delays counted, on average.")' not in (js / "80-tabs.js").read_text(encoding="utf-8")


def test_switched_off_the_export_has_no_network_with_delays(monkeypatch, tmp_path, delays):
    from idf_transit import static_site, web_master

    monkeypatch.setattr(web_master, "master_stretch", lambda m: {"gaps": np.ones(3, np.int32)})
    delays(True)
    on = static_site.export_stretch(None, tmp_path / "on")
    assert list(on) == ["gaps"] and (tmp_path / "on" / "stretch.gaps.bin.brotli").exists()
    delays(False)
    monkeypatch.setattr(web_master, "master_stretch", lambda m: pytest.fail("no delays: nothing to export"))
    assert static_site.export_stretch(None, tmp_path / "off") is None
    assert not (tmp_path / "off").exists()


def test_switching_redoes_the_whole_export(tmp_path, monkeypatch, delays):
    """An export with the delays isn't updated into one without: it is redone whole, and ``check`` says why."""
    from idf_transit import static_site

    monkeypatch.setattr(static_site, "_inputs", lambda ids: {"code": {}, "data": {}})
    monkeypatch.setattr(static_site, "_outputs", lambda out: {})
    out = tmp_path / "web"
    out.mkdir()
    delays(True)
    v = static_site.write_version(out, ["current"])
    assert "delays" not in v and static_site._update_plan(out, ["current"], static_site.EXACT) == set()
    delays(False)
    assert static_site._update_plan(out, ["current"], static_site.EXACT) is None
    assert static_site.check(out) == ["delays: exported with, now without"]
    assert json.loads((out / "version.json").read_text()).get("delays", True)

