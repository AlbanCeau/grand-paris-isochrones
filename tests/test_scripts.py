"""Every script imports cleanly, without the JVM, and only from the package
(no script imports another one: shared code lives in src/idf_transit)."""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = sorted((Path(__file__).resolve().parents[1] / "scripts").glob("*.py"))


def test_scripts_import_without_the_jvm():
    code = (
        "import runpy, sys\n"
        f"for p in {[str(p) for p in SCRIPTS]!r}:\n"
        "    runpy.run_path(p, run_name='not_main')\n"
        "bad = [m for m in ('r5py', 'jpype') if m in sys.modules]\n"
        "sys.exit(f'started the JVM: {bad}' if bad else 0)\n"
    )
    # -P: don't put the current folder (or scripts/) on sys.path
    r = subprocess.run([sys.executable, "-P", "-c", code], capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr[-3000:]


@pytest.mark.parametrize("path", SCRIPTS, ids=lambda p: p.name)
def test_no_script_imports_another(path):
    names = {p.stem for p in SCRIPTS}
    tree = ast.parse(path.read_text())
    imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imported |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert not imported & names, f"{path.name} imports {imported & names}: move the shared code to the package"


@pytest.mark.parametrize("path", SCRIPTS, ids=lambda p: p.name)
def test_main_guard(path):
    assert 'if __name__ == "__main__":' in path.read_text()
