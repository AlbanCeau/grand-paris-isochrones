"""Output folders of the analysis scripts: a manifest per run, and no silent overwrite.

    ap = argparse.ArgumentParser()
    ...
    runs.add_arguments(ap)              # --out DIR, --overwrite
    a = ap.parse_args()
    d = runs.out_dir(OUTPUTS / "venues", a, "venues")

``out_dir`` returns ``--out`` or the default folder, after writing
``run.<script>.json`` there (arguments, network scenario, git commit, time). If
that file already records a run of the same script with other arguments (or
another network), it refuses: the outputs would overwrite those of a different
run (a Paris-seed run once replaced the southern seed maps). Pass ``--out`` to
write elsewhere or ``--overwrite`` to replace them. A folder without a manifest
(written before manifests existed) is taken as is.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
from pathlib import Path

from .config import ROOT

_OWN = ("out", "overwrite")


def add_arguments(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--out", type=Path, help="output folder (default: the script's usual one)")
    ap.add_argument("--overwrite", action="store_true",
                    help="replace outputs written by a run with other arguments")


def _commit() -> str | None:
    try:
        r = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True,
                           timeout=5)
        dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT,
                               capture_output=True, text=True, timeout=5).stdout.strip()
        return r.stdout.strip() + ("+dirty" if dirty else "") if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def _jsonable(v):
    if isinstance(v, Path):
        return str(v)
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    return v


def out_dir(default: Path, args: argparse.Namespace, script: str, **extra) -> Path:
    """The run's output folder (``args.out`` or ``default``), created, with its
    manifest written; refuses to overwrite another run's outputs (module docstring).
    ``extra``: more values that make two runs different (e.g. a matrix key)."""
    from . import config

    d = Path(getattr(args, "out", None) or default)
    run = {"args": {k: _jsonable(v) for k, v in sorted(vars(args).items()) if k not in _OWN},
           "scenario": config.SCENARIO, **{k: _jsonable(v) for k, v in extra.items()}}
    manifest = d / f"run.{script}.json"
    if manifest.exists() and not getattr(args, "overwrite", False):
        old = json.loads(manifest.read_text())
        old_run = {k: old.get(k) for k in run}
        if old_run != run:
            diff = {k: (old_run[k], run[k]) for k in run if old_run[k] != run[k]}
            raise SystemExit(f"{d} holds the outputs of another {script} run ({manifest.name}): {diff}.\n"
                             f"Use --out DIR to write elsewhere, or --overwrite to replace them.")
    d.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps({"script": script, **run, "commit": _commit(),
                                    "time": dt.datetime.now().isoformat(timespec="seconds")}, indent=1,
                                   ensure_ascii=False))
    return d
