"""Java stays in the jvm and r5_* modules, and importing anything starts no JVM.

A stray top-level Java import would start a 12 GB-heap JVM inside the live
server (which answers from bundles, without Java).
"""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

PKG = Path(__file__).resolve().parents[1] / "src" / "idf_transit"
MODULES = sorted(p for p in PKG.glob("*.py") if p.name != "__init__.py")
JAVA = ("r5py", "com", "java", "jpype", "gnu")


def _java_imports(path: Path) -> list[str]:
    out = []
    for n in ast.walk(ast.parse(path.read_text())):
        names = [a.name for a in n.names] if isinstance(n, ast.Import) else \
            [n.module] if isinstance(n, ast.ImportFrom) and n.module and n.level == 0 else []
        out += [f"{x} (line {n.lineno})" for x in names if x.split(".")[0] in JAVA]
    return out


@pytest.mark.parametrize("path", MODULES, ids=lambda p: p.name)
def test_java_only_in_jvm_modules(path):
    if path.name == "jvm.py" or path.name.startswith("r5_"):
        return
    assert not _java_imports(path), f"{path.name} imports Java: move it to jvm.py or an r5_* module"


def test_importing_starts_no_jvm():
    names = [p.stem for p in MODULES]
    code = (f"import importlib, sys\nfor n in {names!r}:\n    importlib.import_module('idf_transit.' + n)\n"
            "bad = [m for m in ('r5py', 'jpype') if m in sys.modules]\nsys.exit(f'JVM started: {bad}' if bad else 0)\n")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-2000:]


def test_facade_names_are_the_engines():
    from idf_transit import engine, fastraptor

    assert fastraptor._TRANSIT is engine._TRANSIT and fastraptor._EGRESS is engine._EGRESS
    assert fastraptor.prepare is engine.prepare and fastraptor.Access is engine.Access


def test_network_loads_once_whatever_the_call(monkeypatch):
    """network.load_network() passes allow_errors on: a second lru_cache entry
    would load a second 6 GB network (it did, once, and ran out of heap)."""
    from functools import lru_cache

    from idf_transit import network, r5_network

    @lru_cache(maxsize=1)
    def fake(allow_errors):
        return object()

    monkeypatch.setattr(r5_network, "_load_network", fake)
    first = r5_network.load_network()
    assert network.load_network() is first and network.load_network(True) is first
    assert r5_network.load_network(allow_errors=True) is first and fake.cache_info().currsize == 1
