"""Settings: read from the environment in one place, set by entry points only."""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from idf_transit import allpairs, settings
from idf_transit.settings import Model, Runtime, Settings

ROOT = Path(__file__).resolve().parents[1]


def test_defaults_are_todays():
    s = Settings.from_env({})
    assert s.scenario == "current"
    assert s.model == Model("idfm", "span", True, 30, 4.7988)
    assert (s.runtime.engine, s.runtime.device, s.runtime.jvm_memory, s.runtime.scrub) == ("rust", "auto", "12G", True)
    assert s.runtime.workers == 2  # whatever the machine: a matrix fits in 8 GB


def test_environment_parsing():
    s = Settings.from_env({"IDF_SCENARIO": "gpe2031", "IDF_TRANSFERS": "r5", "IDF_SERVICE_DAYS": "r5",
                           "IDF_PATHWAYS": "0", "IDF_ENGINE": "r5", "IDF_DEVICE": "cpu", "IDF_WORKERS": "3",
                           "IDF_JVM_MEMORY": "8G", "IDF_SCRUB": "0"})
    assert s.scenario == "gpe2031"
    assert s.model == Model("r5", "r5", False)
    assert s.runtime == Runtime("r5", "cpu", 3, "8G", False)
    for v in ("false", "no"):
        assert not Settings.from_env({"IDF_PATHWAYS": v}).model.pathways
    with pytest.raises(ValueError):
        Settings.from_env({"IDF_TRANSFERS": "fast"})


def test_the_threads_are_chosen_by_the_variable_the_command_or_the_call(monkeypatch):
    from idf_transit import cli

    monkeypatch.setattr(settings, "_CURRENT", [Settings.from_env({"IDF_WORKERS": "3"})])
    monkeypatch.setenv("IDF_WORKERS", "3")
    assert settings.current().runtime.workers == 3
    seen = []
    monkeypatch.setattr(allpairs, "Matrix", lambda *a: (seen.append(settings.current().runtime.workers), 1 / 0))
    with pytest.raises(ZeroDivisionError):
        allpairs.compute(workers=6)
    assert seen == [6] and settings.current().runtime.workers == 3  # for that matrix only, even when it fails
    with pytest.raises(ZeroDivisionError):
        cli.main(["--workers", "5", "allpairs"])
    assert seen == [6, 5] and os.environ["IDF_WORKERS"] == "5"  # the processes it starts too
    for wrong in (lambda: cli.main(["--workers", "0", "allpairs"]), lambda: Settings.from_env({"IDF_WORKERS": "0"})):
        with pytest.raises((SystemExit, ValueError)):
            wrong()


def test_nothing_is_packed_when_asked(monkeypatch):
    from idf_transit import cli

    assert Settings.from_env({}).runtime.pack and not Settings.from_env({"IDF_PACK": "0"}).runtime.pack
    monkeypatch.setattr(settings, "_CURRENT", [Settings.from_env({})])
    monkeypatch.setenv("IDF_PACK", "1")
    seen = []
    monkeypatch.setattr(allpairs, "compute", lambda: seen.append(settings.current().runtime.pack))
    cli.main(["allpairs"])
    cli.main(["--uncompressed", "--workers", "3", "allpairs"])
    assert seen == [True, False] and os.environ["IDF_PACK"] == "0"  # the processes it starts too
    assert settings.activate(pack=True, workers=4).runtime == Runtime(workers=4)


def test_a_matrix_starts_without_macos_large_cache(monkeypatch):
    """Once, for the commands that compute one, and never over the user's own choice."""
    from idf_transit import cli

    started = []
    monkeypatch.setattr(os, "execve", lambda exe, args, env: started.append((exe, args, env["MallocLargeCache"])))
    monkeypatch.setattr(sys, "orig_argv", ["python", "/bin/idf-transit", "allpairs"])
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.delenv("MallocLargeCache", raising=False)
    cli.lean_memory()
    assert started == [(sys.executable, [sys.executable, "/bin/idf-transit", "allpairs"], "0")]
    for v in ("0", "1"):
        monkeypatch.setenv("MallocLargeCache", v)
        cli.lean_memory()
    monkeypatch.delenv("MallocLargeCache")
    monkeypatch.setattr(sys, "platform", "linux")
    cli.lean_memory()
    assert len(started) == 1


def test_r5_engine_computes_r5_model():
    s = Settings(runtime=Runtime(engine="r5"))
    assert s.effective_model() == Model("r5", "r5", False, cells="centre")  # R5 knows cell centres only
    assert Settings().effective_model() == Model()


def test_matrix_key_follows_the_computed_model(monkeypatch):
    """IDF_ENGINE=r5 once wrote R5-model rows under the IDFM-model key."""
    import datetime as dt

    spec = allpairs.MatrixSpec(Model(cells="centre"), dt.datetime(2026, 12, 8, 8))
    net = "61b0b1672c06333f6a0a41a324f89782f72cf3fc60263d2ee33eca232d298680.transport_network"
    # e24ead27d205bc8c until 2026-12-25: trips entirely on foot without the 30-minute limit since (on_foot.py)
    assert allpairs.path_for(spec.key(net, 79_722)).name == "92062fd198262f02"
    stops = allpairs.MatrixSpec(Model(), spec.departure)  # cells by stop medians: their own matrices
    assert allpairs.path_for(stops.key(net, 79_722)).name != "92062fd198262f02"
    r5 = allpairs.MatrixSpec(Model().for_engine("r5"), spec.departure)
    assert allpairs.path_for(r5.key(net, 79_722)).name != "92062fd198262f02"
    k = spec.routing()
    assert (k["transfers"], k["service_days"], k["pathways"]) == ("idfm", "span", True)
    assert k["max_time_walking"] == dt.timedelta(minutes=30) and k["max_time"] == k["direct_walk"] == dt.timedelta(minutes=120)


def test_views_read_the_settings(monkeypatch):
    from idf_transit import config, isochrones

    monkeypatch.setattr(settings, "_CURRENT", [Settings("gpe2029", Model(transfers="r5"), Runtime(workers=2))])
    assert config.SCENARIO == "gpe2029" and isochrones.TRANSFERS == "r5" and isochrones.WORKERS == 2
    from idf_transit.config import SCENARIO  # PEP 562 also serves from-imports

    assert SCENARIO == "gpe2029"


def test_activate(monkeypatch):
    monkeypatch.setattr(settings, "_CURRENT", [Settings()])
    monkeypatch.setattr(settings, "_network_loaded", lambda: None)  # jvm tests may have loaded one
    assert settings.activate("gpe2031").scenario == "gpe2031"
    with pytest.raises(ValueError, match="unknown scenario"):
        settings.activate("atlantis")
    monkeypatch.setattr(settings, "_network_loaded", lambda: "gpe2031")
    with pytest.raises(RuntimeError, match="one network per process"):
        settings.activate("current")
    assert settings.activate("gpe2031").scenario == "gpe2031"  # same network: fine


def _assigned_attributes(tree):
    for n in ast.walk(tree):
        targets = n.targets if isinstance(n, ast.Assign) else [n.target] if isinstance(n, (ast.AugAssign, ast.AnnAssign)) else []
        for t in targets:
            if isinstance(t, ast.Attribute):
                yield t


@pytest.mark.parametrize("path", sorted([*ROOT.glob("src/idf_transit/*.py"), *ROOT.glob("scripts/*.py")]),
                         ids=lambda p: p.name)
def test_nothing_assigns_the_views(path):
    tree = ast.parse(path.read_text())
    views = {"SCENARIO", "DEFAULT_JVM_MEMORY", "ENGINE", "DEVICE", "WORKERS", "TRANSFERS", "SERVICE_DAYS", "PATHWAYS"}
    bad = [f"{ast.unparse(t)} (line {t.lineno})" for t in _assigned_attributes(tree) if t.attr in views]
    assert not bad, f"use settings.activate instead of assigning {bad}"
    # a module-level `from .config import SCENARIO` would freeze the value at import
    for n in tree.body:
        if isinstance(n, ast.ImportFrom) and n.module and n.module.endswith(("config", "isochrones")):
            assert not {a.name for a in n.names} & views, f"{path.name}: import the module, not {views}"


def _run(*args, env=None) -> str:
    import os

    r = subprocess.run([sys.executable, "-c", (
        "import sys\nfrom idf_transit import config, settings\n"
        "import argparse\nap = argparse.ArgumentParser(); settings.add_arguments(ap)\n"
        "settings.from_arguments(ap.parse_args(sys.argv[1:])); print(config.SCENARIO)"), *args],
        capture_output=True, text=True, env=os.environ | (env or {}), timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def test_environment_and_flag():
    assert _run(env={"IDF_SCENARIO": "gpe2031"}) == "gpe2031"
    assert _run("--scenario", "l15s", env={"IDF_SCENARIO": "gpe2031"}) == "l15s"
    assert _run(env={"IDF_SCENARIO": "current"}) == "current"


def test_cells_count_unchanged():
    from idf_transit.config import GRID_200M

    if not GRID_200M.exists():
        pytest.skip("missing data: the 200 m grid (idf-transit prepare)")
    assert len(allpairs.cells()) == 79_722 and np.all(np.diff(allpairs.cells()) > 0)


def test_fast_tier_ignores_the_shell_settings():
    """An `export IDF_ENGINE=r5` left in a terminal must not look like moved cache keys."""
    env = {**os.environ, "IDF_ENGINE": "r5", "IDF_TRANSFERS": "r5", "IDF_PATHWAYS": "0"}
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                        "tests/test_cache_keys.py::test_settings_reproduce_the_stored_keys"],
                       cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout[-2000:]
