"""The two starter commands (README "Quick start"): isochrones-live runs each step once, in order, then serves;
access-maps says what it will cost and computes nothing unless the user agrees. No data or JVM needed."""
from types import SimpleNamespace

import pytest

from idf_transit import bundle, cli, download, tab_layers


def test_isochrones_live_runs_what_is_missing_then_serves(monkeypatch):
    calls = []
    monkeypatch.setattr(download, "download_all", lambda latest=False: calls.append("download"))
    monkeypatch.setattr(cli, "_prepared", lambda: False)
    monkeypatch.setattr(cli, "cmd_prepare", lambda a: calls.append("prepare"))
    monkeypatch.setattr(bundle, "exists", lambda n: False)
    monkeypatch.setattr(bundle, "ensure_in_subprocess", lambda n: calls.append(("bundle", n)))
    monkeypatch.setattr(cli, "cmd_live", lambda a: calls.append(("live", a.port)))
    cli.cmd_isochrones_live(SimpleNamespace(port=8778, no_open=True, latest=False))
    assert calls == ["download", "prepare", ("bundle", "current"), ("bundle", "gpe2031"), ("live", 8778)]

    calls.clear()
    monkeypatch.setattr(cli, "_prepared", lambda: True)  # a second run: prepare (which rebuilds all) is skipped
    cli.cmd_isochrones_live(SimpleNamespace(port=8777, no_open=True, latest=True))
    assert "prepare" not in calls and calls[-1] == ("live", 8777)


@pytest.fixture
def nothing_computed(monkeypatch):
    from idf_transit import allpairs

    monkeypatch.setattr(tab_layers, "available", lambda sc: {"city": [], "reach": False})
    monkeypatch.setattr(allpairs, "cells", lambda: range(1000))
    monkeypatch.setattr(allpairs, "compute", lambda: pytest.fail("computed without asking"))
    monkeypatch.setattr("subprocess.run", lambda *a, **k: pytest.fail("ran a city without asking"))


def test_access_maps_asks_and_does_nothing_on_no(nothing_computed, monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda prompt: "n")
    cli.cmd_access_maps(SimpleNamespace(yes=False))
    out = capsys.readouterr().out
    assert "GB of disk" in out and "Nothing done" in out


def test_access_maps_says_when_done(monkeypatch, capsys):
    monkeypatch.setattr(tab_layers, "available", lambda sc: {"city": list(tab_layers.CITY_MINUTES), "reach": True})
    monkeypatch.setattr("builtins.input", lambda prompt: pytest.fail("asked although everything is computed"))
    cli.cmd_access_maps(SimpleNamespace(yes=False))
    assert "already computed" in capsys.readouterr().out


def test_both_commands_are_in_the_cli():
    with pytest.raises(SystemExit):
        cli.main(["-h"])


@pytest.mark.needs("timetable")
def test_every_map_network_is_offered_built_or_not(monkeypatch):
    """A fresh clone has only the current network built: the menu still offers the Grand Paris Express stages
    ("built": False, built by the live server when first chosen), and the server accepts them."""
    from idf_transit import live, scenarios

    monkeypatch.setattr(scenarios, "available", lambda n: n == "current")
    offered = tab_layers.scenario_list()
    assert [o["id"] for o in offered] == list(scenarios.MAP_NETWORKS)
    assert [o["built"] for o in offered] == [True] + [False] * (len(offered) - 1)
    assert all(o["stepfree"] and o["stepfree"]["built"] is False for o in offered[1:])
    assert live._scenario({"scenario": ["gpe2031"]}) == "gpe2031"
    with pytest.raises(live.ApiError):
        live._scenario({"scenario": ["nowhere"]})
