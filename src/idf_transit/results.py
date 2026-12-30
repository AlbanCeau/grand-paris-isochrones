"""Headline results, committed with the code that produced them.

Each analysis run writes ``results/<name>.json``: its headline figures, small
tables (lists of records) and a stamp (script, arguments, scenario, commit,
time). The folder is in git, so any two versions compare without the data or a
recomputation: ``scripts/compare_results.py <name> --since <commit>``.

Keep it small: figures a sentence of NOTES.md would quote, tables of tens of
rows. Bulky outputs stay in outputs/ (regenerable, not committed).
"""

from __future__ import annotations

import datetime as dt
import json
import math
import subprocess
import sys
from pathlib import Path

from .config import ROOT

RESULTS = ROOT / "results"


def _commit() -> str:
    try:
        out = subprocess.run(["git", "-C", str(ROOT), "describe", "--always", "--dirty"], capture_output=True,
                             text=True, check=False, timeout=10)
        return out.stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _clean(x):
    """JSON-safe: numpy scalars to Python, NaN to None, rounded floats."""
    if isinstance(x, dict):
        return {str(k): _clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_clean(v) for v in x]
    if hasattr(x, "item") and not isinstance(x, (str, bytes)):  # numpy scalar
        x = x.item()
    if isinstance(x, float):
        return None if math.isnan(x) else round(x, 4)
    return x


def record(name: str, headline: dict, tables: dict | None = None, folder: Path | None = None, **stamp) -> Path:
    """Write results/<name>.json (``name`` may contain "/": a subfolder; another ``folder`` for results not kept yet). ``tables``:
    name -> list of records or a pandas DataFrame. ``stamp``: extra run facts
    (scenario, arguments...)."""
    from . import config

    out = {"name": name, "headline": _clean(headline), "tables": {}, "stamp": {
        "script": Path(sys.argv[0]).name if sys.argv and sys.argv[0] else "",
        "argv": sys.argv[1:], "scenario": config.SCENARIO, "commit": _commit(),
        "time": dt.datetime.now().isoformat(timespec="seconds"), **_clean(stamp)}}
    for k, t in (tables or {}).items():
        out["tables"][k] = _clean(t.to_dict("records") if hasattr(t, "to_dict") else t)
    path = (folder or RESULTS) / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n")
    return path


def load(name: str, commit: str | None = None) -> dict | None:
    """results/<name>.json, now or at a commit (git show); None if absent."""
    if commit is None:
        p = RESULTS / f"{name}.json"
        return json.loads(p.read_text()) if p.exists() else None
    r = subprocess.run(["git", "-C", str(ROOT), "show", f"{commit}:results/{name}.json"], capture_output=True,
                       text=True, check=False)
    return json.loads(r.stdout) if r.returncode == 0 else None


def onehour_headline(summary: dict) -> dict:
    """The one-hour city's headline from its summary.json (scripts/one_hour_city.py)."""
    keys = ("minutes", "residents", "share", "jobs", "cells", "cells_populated", "cells_jobs_only",
            "cells_empty_neighbours", "best_seed", "near_miss_residents")
    h = {k: summary[k] for k in keys if k in summary}
    h["network"] = summary.get("settings", {}).get("network", "")[:16]
    return h


def onehour_name(scenario: str, minutes: int = 60) -> str:
    return f"onehour/{scenario}" + ("" if minutes == 60 else f"-{minutes}min")
