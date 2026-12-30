"""The web export's speed, stage by stage (ticket #57): one export, timed.

    uv run python scripts/web_export_speed.py OUT [--exact] [--full] [--jobs N] [--cold] [--touch SOURCE] [--record LABEL]

Each stage of ``static_site.export`` is wrapped in a timer: the master network (``web_master.build`` and its steps),
the street blocks, the layers, the engine, the page, the hashes of ``version.json``. Every brotli compression is
counted (a cache hit compresses nothing). ``--cold``: an empty brotli cache (a temporary folder, removed after), as a
first export. ``--touch SOURCE``: the folder's stamp is told that SOURCE (a source file, or a data key such as
``onehour/current``) changed, so that an update redoes what it feeds without editing anything. ``--record LABEL``: the
run goes into results/web/export_speed.json under LABEL (wall and CPU time, peak memory, compressions, the stages),
other labels kept. ``--commit``: the code's commit, for an older version of idf_transit put first on PYTHONPATH. Peak memory is the process's largest resident set (getrusage). Export into a folder of your own,
not the one a server is serving.
"""

from __future__ import annotations

import argparse
import functools
import json
import logging
import resource
import shutil
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = "web/export_speed"
STAGES = {  # module: functions timed
    "static_site": ["export_master", "master_egress", "master_blocks", "encode_master_transit", "master_planner",
                    "_put_days", "_layers", "_hosting", "_engine", "_page", "_update_plan", "_outputs",
                    "write_version", "_brotli_prune"],
    "web_master": ["build", "_members", "_stops", "_patterns", "_vertices", "_pairs", "_cells", "_egress"],
    "tab_layers": ["fill_layer", "onehour_layer", "reach_piece", "needed_layer"],
    "webmap": ["live_page"],
    "station_pages": ["write"],
    "vector_tiles": ["copy"],
}


def peak_gb() -> float:
    import sys

    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return r / 1e9 if sys.platform == "darwin" else r * 1024 / 1e9  # bytes on macOS, KiB on Linux


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("out", type=Path)
    ap.add_argument("--exact", action="store_true")
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("--cold", action="store_true", help="an empty brotli cache, as a first export")
    ap.add_argument("--touch", help="a source or data key the stamp is told changed")
    ap.add_argument("--record", metavar="LABEL", help="keep the run in results/web/export_speed.json")
    ap.add_argument("--commit", help="the code's commit, when idf_transit is imported from another tree (PYTHONPATH)")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    import importlib

    import brotli

    from idf_transit import static_site

    timed: dict[str, list[float]] = {}

    def wrap(mod, name):
        f = getattr(mod, name)

        @functools.wraps(f)
        def g(*args, **kw):
            t = time.perf_counter()
            try:
                return f(*args, **kw)
            finally:
                timed.setdefault(f"{mod.__name__.split('.')[-1]}.{name}", []).append(time.perf_counter() - t)
        setattr(mod, name, g)

    for m, names in STAGES.items():
        mod = importlib.import_module(f"idf_transit.{m}")
        for n in names:
            wrap(mod, n)
    compress, packed = brotli.compress, {"files": 0, "mb_in": 0.0}

    def counted(data, **kw):
        packed["files"] += 1
        packed["mb_in"] += len(data) / 1e6
        return compress(data, **kw)
    brotli.compress = counted

    if a.touch:
        p = a.out / "version.json"
        v = json.loads(p.read_text())
        part = "code" if a.touch in v["inputs"]["code"] else "data"
        v["inputs"][part][a.touch] = "touched"
        p.write_text(json.dumps(v, indent=1) + "\n")
    static_site.JOBS = a.jobs
    cold = Path(tempfile.mkdtemp(prefix="web_brotli_")) if a.cold else None
    if cold:
        static_site.BROTLI_CACHE = cold
    t0, c0 = time.perf_counter(), time.process_time()
    try:
        static_site.export(a.out, exact=a.exact, full=a.full)
    finally:
        if cold:
            shutil.rmtree(cold)
    run = {"label": a.record or "", "wall_s": time.perf_counter() - t0, "cpu_s": time.process_time() - c0,
           "peak_rss_gb": peak_gb(), "brotli_files": packed["files"], "brotli_mb_in": packed["mb_in"],
           "exact": a.exact, "full": a.full, "cold": a.cold, "jobs": a.jobs, "touch": a.touch or ""}
    stages = sorted(((k, sum(v), len(v)) for k, v in timed.items()), key=lambda x: -x[1])
    print(f"\n{run['wall_s']:.1f} s wall, {run['cpu_s']:.1f} s CPU, peak {run['peak_rss_gb']:.1f} GB, "
          f"{packed['files']} files compressed ({packed['mb_in']:.0f} MB)")
    for k, s, n in stages:
        if s >= 0.05:
            print(f"  {k:34s} {s:7.1f} s" + (f"  ({n} calls)" if n > 1 else ""))
    if a.record:
        from idf_transit import results

        old = json.loads((results.RESULTS / f"{NAME}.json").read_text()) if (results.RESULTS / f"{NAME}.json").exists() \
            else {"tables": {"runs": [], "stages": []}}
        runs = [r for r in old["tables"]["runs"] if r["label"] != a.record] + [{**run, "commit": a.commit or results._commit()}]
        rows = [r for r in old["tables"]["stages"] if r["label"] != a.record] + \
               [{"label": a.record, "stage": k, "wall_s": s, "calls": n} for k, s, n in stages if s >= 0.05]
        results.record(NAME, {r["label"]: round(r["wall_s"], 1) for r in runs}, {"runs": runs, "stages": rows})


if __name__ == "__main__":
    main()
