"""cli.cmd_bundle --all --jobs N: up to N networks at once (each builds its own street layer, ~2 s), with an
8 GB JVM cap for R5's builds, and every network gets its cell tables (no subprocess run here)."""
import threading
import time
from types import SimpleNamespace

import pytest

from idf_transit import bundle, cli, scenarios


@pytest.mark.needs("timetable")
def test_networks_in_parallel_with_a_jvm_cap(monkeypatch):
    calls, active, peak = [], [0], [0]
    lock = threading.Lock()
    names = ["l15s", "gpe2027", "gpe2029"]
    monkeypatch.setattr(scenarios, "SCENARIOS", {n: None for n in names})
    monkeypatch.setattr(scenarios, "feed_path", lambda n: SimpleNamespace(exists=lambda: True))
    monkeypatch.setattr(bundle, "exists", lambda n: False)
    monkeypatch.setattr(bundle, "path_for", lambda n: n)

    def build(n, force=False, jvm=None, *flags):
        with lock:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
            calls.append(("build", n, jvm, flags))
        time.sleep(0.05)
        with lock:
            active[0] -= 1

    monkeypatch.setattr(bundle, "build_in_subprocess", build)
    monkeypatch.setattr(bundle, "add_cells_in_subprocess", lambda n: calls.append(("cells", n, None, ())))
    cli.cmd_bundle(SimpleNamespace(all=True, force=True, jobs=2, r5_grid=False))
    builds = [c for c in calls if c[0] == "build"]
    assert {c[1] for c in builds} == {"current", *names}
    assert all(c[2] == "8G" for c in builds)  # capped when several run at once
    assert peak[0] == 2  # two at once, never more
    assert {c[1] for c in calls if c[0] == "cells"} == {"current", *names}


@pytest.mark.needs("timetable")
def test_one_job_keeps_the_default_heap(monkeypatch):
    calls = []
    monkeypatch.setattr(bundle, "exists", lambda n: False)
    monkeypatch.setattr(bundle, "path_for", lambda n: n)
    monkeypatch.setattr(bundle, "build_in_subprocess", lambda n, force=False, jvm=None, *f: calls.append((n, jvm, f)))
    monkeypatch.setattr(bundle, "add_cells_in_subprocess", lambda n: None)
    cli.cmd_bundle(SimpleNamespace(all=False, force=True, jobs=1, r5_grid=True))
    assert calls[0][1] is None and calls[-1][2] == ("--r5-grid",)


def test_a_bundle_is_never_left_without_its_cell_tables(monkeypatch, tmp_path):
    """The live server builds a missing bundle through bundle.ensure_in_subprocess, like `idf-transit bundle`:
    the R5 part, then the cell tables (a bundle without them can't load: found by the starter-guide run,
    2026-12-18); a bundle missing only its tables gets them; a complete one starts no process."""
    import json

    from idf_transit import live

    calls = []
    folder = tmp_path / "current"
    monkeypatch.setattr(bundle, "path_for", lambda n: folder)

    def build(n, force=False, jvm=None, *flags):
        calls.append(("build", n))
        folder.mkdir(exist_ok=True)
        (folder / "settings.json").write_text(json.dumps({"cells": []}))

    def cells(n):
        calls.append(("cells", n))
        (folder / "settings.json").write_text(json.dumps({"cells": ["stops"]}))

    monkeypatch.setattr(bundle, "build_in_subprocess", build)
    monkeypatch.setattr(bundle, "add_cells_in_subprocess", cells)
    monkeypatch.setattr(bundle, "load", lambda n: SimpleNamespace(day=None))
    eng = live.LiveEngine.__new__(live.LiveEngine)
    eng.bundles, eng._locks, eng.lock = {}, {}, threading.Lock()
    eng.bundle("current")
    assert calls == [("build", "current"), ("cells", "current")]
    (folder / "settings.json").write_text(json.dumps({"cells": []}))  # built by an older live server
    calls.clear()
    bundle.ensure_in_subprocess("current")
    assert calls == [("cells", "current")]
    calls.clear()
    bundle.ensure_in_subprocess("current")
    assert calls == []


def test_a_fresh_clone_has_no_bundle_yet(monkeypatch):
    """Before the cleaned OSM extract and the corrected feed exist, there is no network digest to name the bundle
    after: exists and has_cells say no instead of failing (isochrones-live on a fresh clone, 2026-12-18)."""
    from idf_transit import network

    def no_inputs(scenario=None):
        raise FileNotFoundError("data/processed/osm_walk_fixed.osm.pbf")

    monkeypatch.setattr(network, "network_file", no_inputs)
    assert not bundle.exists("current") and not bundle.has_cells("current")


def test_the_live_server_keeps_the_previous_networks_together(monkeypatch, tmp_path):
    """A new version of the timetables without its networks: the server goes on with the earlier ones, all of the same
    version, and builds nothing. A network without an earlier one is left as it is."""
    from idf_transit import network

    built = {"current-v11", "gpe2031-v11", "gpe2031-v12"}
    monkeypatch.setattr(network, "SERVED", {})
    monkeypatch.setattr(network, "earlier_feeds", lambda n: [tmp_path / f"{n}-v{v}" for v in (11, 10)] if n != "l15s" else [])
    monkeypatch.setattr(bundle, "ready", lambda n: network.SERVED.get(n, tmp_path / f"{n}-v12").name in built)
    assert bundle.keep_built(["current", "gpe2031", "l15s"]) == ["current"]
    assert {n: f.name for n, f in network.SERVED.items()} == {"current": "current-v11", "gpe2031": "gpe2031-v11"}
    built.add("current-v12")
    assert bundle.keep_built(["current", "gpe2031", "l15s"]) == [] and network.SERVED == {}  # all built: today's version


def test_the_last_built_earlier_timetable_comes_first(monkeypatch, tmp_path):
    import os

    from idf_transit import network

    built = ["gpe2031-v9", "gpe2031-v12-ffffffffff", "gpe2031-stepfree-v11s4", "gpe2031-v11", "gpe2031-v12-0000000000"]
    for i, v in enumerate(built):
        (tmp_path / v).mkdir()
        f = tmp_path / v / f"{v}-gtfs.source"
        f.touch()
        os.utime(f, (i, i))
    monkeypatch.setattr(scenarios, "feed_path", lambda n: tmp_path / f"{n}-v12-0000000000" / f"{n}-v12-0000000000-gtfs.zip")
    assert [f.name for f in network.earlier_feeds("gpe2031")] == [f"{v}-gtfs.zip" for v in ("gpe2031-v11", "gpe2031-v12-ffffffffff", "gpe2031-v9")]
