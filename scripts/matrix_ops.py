"""What a full matrix needs, what it computes, and how long each stage takes (ticket #82).

    uv run --no-sync python scripts/matrix_ops.py engine              # the instrumented engine, built apart (~1 min)
    uv run --no-sync python scripts/matrix_ops.py counts [--record]   # today's engine, counted (~1 min)
    uv run --no-sync python scripts/matrix_ops.py today  [--record]   # today's engine, timed (~1 min)
    uv run --no-sync python scripts/matrix_ops.py check  [--record]   # the backward pass against the search, a sample (~1 min)
    IDF_DATA_DIR=<a copy> uv run --no-sync python scripts/matrix_ops.py build osm|feeds|bundle [--record]   # (~1 to 2 min each)
    IDF_DATA_DIR=<a copy> uv run --no-sync python scripts/matrix_ops.py whole [--record]   # network and matrix (~6 min)
    uv run --no-sync python scripts/matrix_ops.py matrix --into again [--record]   # a whole matrix once more (~3 min)
    uv run --no-sync python scripts/matrix_ops.py compare --dirs allpairs/<key> again/<key> [--record]   # every pair (~1 min)

``--scenario`` (default current, step-free networks too), ``--threads`` (default 4). ``check``: ``--hour`` (default 08:00),
``--delays`` (the network as it runs, as_run.py), ``--origins`` (default 1500, to every cell). Nothing is written in data/.
Only ``whole`` and ``matrix`` run a full matrix (``matrix`` writes it beside
the stored ones, in data/cache/<--into>/): elsewhere origins are drawn with a fixed seed and scaled up.

``rows`` writes the rows of chosen cells by the production path to an .npz: ``minutes`` as a whole matrix holds them
(bytes, 255 not reached), ``passed`` the pass's own before the search put the origins in doubt right, ``in_doubt`` the
pairs listed (rank in ``origins``, rank in ``destinations``). Beside R5's network and walks, which know cell centres only
(the bundle needs its grid_r5/, ``idf-transit bundle --r5-grid``, Java):
    IDF_CELLS=centre uv run --no-sync python scripts/matrix_ops.py rows --cells 1200,3400 --out x.npz
Both sides at the wait the bundle was built with (10 s, the model's). Its change times have that wait taken out when it is
built (engine.with_idfm_transfers), the R5 side takes out the wait in force: IDF_BOARD_WAIT_S=60 on a stored bundle gives
false differences (543,476 on 60 origins). For R5's 60 s, build a bundle under IDF_BOARD_WAIT_S=60 first.

``engine`` compiles the crate with its ``lab`` feature (off by default, so not in the engine that is shipped) into
outputs/lab/, and ``counts`` loads it from there. The counters give the shipped engine's times (checked on every fourth
origin). ``check`` stops on the first pair that differs and that the pass had not listed as in doubt. The results
recorded as ``pass-*`` are the prototype's (lab.rs and this script at commit c5a8686), before it became the engine's
(src/idf_transit/matrix_pass.py).

``build`` and ``whole`` write feeds and bundles, so they refuse to run on the repository's own data/: give a copy (on macOS
``cp -cpR data/raw data/processed <copy>/`` copies nothing until something changes). ``whole`` empties the copy's cache/
and the feeds first, then makes everything again from the raw files.
"""

from __future__ import annotations

import argparse
import datetime as dt
import logging
import os
import re
import resource
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LAB = ROOT / "outputs" / "lab"
SEED = 82
EGRESS_LIMIT_S = 1800
KM_PER_DEGREE = (111.2, 73.2)  # a degree of latitude and of longitude at Paris, km


def build_engine() -> None:
    """The crate with its lab feature, as a Python extension in outputs/lab/ (the project's own stays as it is)."""
    LAB.mkdir(parents=True, exist_ok=True)
    link = ["--", "-C", "link-arg=-undefined", "-C", "link-arg=dynamic_lookup"] if sys.platform == "darwin" else []
    subprocess.run(["cargo", "rustc", "--release", "--lib", "--crate-type", "cdylib", "--features", "lab,gpu,build", *link],
                   cwd=ROOT / "rust" / "idf_raptor", env={**os.environ, "CARGO_TARGET_DIR": str(LAB / "target")}, check=True)
    lib = "libidf_raptor.dylib" if sys.platform == "darwin" else "libidf_raptor.so"
    shutil.copyfile(LAB / "target" / "release" / lib, LAB / "idf_raptor.abi3.so")


def peak_gb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1e9 if sys.platform == "darwin" else 1e6)


class Case:
    """A scenario's network, its origins and what a row needs."""

    def __init__(self, scenario: str, folder: str | None = None):
        import numpy as np

        from idf_transit import allpairs, bundle
        from idf_transit.isochrones import grid_destinations

        self.b = b = bundle.Bundle(folder) if folder else bundle.load(scenario)
        self.cells, self.origins = allpairs.cells(), allpairs.routed_cells()
        self.n = len(self.cells)
        self.departure = dt.datetime.combine(b.day, dt.time(8))
        self.transit, self.request = b.transit(b.day), b._request(self.departure)
        g = grid_destinations()
        self.lat, self.lon = g.geometry.y.to_numpy(), g.geometry.x.to_numpy()
        self.km = np.hypot((self.lat[self.cells] - 48.8586) * KM_PER_DEGREE[0], (self.lon[self.cells] - 2.3470) * KM_PER_DEGREE[1])
        grid = allpairs.load_grid()
        self.weights = np.ascontiguousarray(np.stack([grid["pop"].to_numpy(float), grid["jobs"].to_numpy(float)])[:, self.cells])


# ---- today's engine, counted -------------------------------------------------------------------------------------
def counts(a) -> tuple[dict, dict]:
    import idf_raptor
    import numpy as np

    c = Case(a.scenario)
    b = c.b
    b._gpu = False
    egress = b._matrix_egress(c.cells, c.transit)
    off, stops, mm = b._leaving_table()
    rng = np.random.default_rng(SEED)
    order = np.argsort(c.km)
    groups = {"random": np.sort(rng.choice(c.n, 256, replace=False)), "dense": order[:4000:40],
              "rural": rng.choice(order[-12000:], 100, replace=False)}
    patterns = int(np.asarray(b.timetable(b.day)["running"]).sum())
    n_stops, minutes_, rounds = c.transit.n_stops, c.request["to_time"] // 60 - c.request["from_time"] // 60, c.request["max_rides"]

    def one(k):
        i, o = k, c.cells[k]
        s = mm[off[o]:off[o + 1]] // b.walk_mm
        near = s < EGRESS_LIMIT_S
        walk = b._access(c.lat[o], c.lon[o])
        if walk is None or not near.any():
            return None
        x, y = stops[off[o]:off[o + 1]][near].astype(np.int32), s[near].astype(np.int32)
        times, q, w = idf_raptor.count_origin(c.transit, egress, x, y, np.ascontiguousarray(walk[2][c.cells]),
                                              speed=b.walk_mm, limit_s=EGRESS_LIMIT_S, **c.request)
        same = i % 4 or np.array_equal(times, np.asarray(c.transit.route(x, y, stop_major=True, **c.request)).ravel())
        return bool(same), q, w

    tables, headline = {"operations": [], "ratios": []}, {}
    for name, rows in groups.items():
        with ThreadPoolExecutor(a.threads) as pool:
            out = [x for x in pool.map(one, rows) if x]
        if not all(x[0] for x in out):
            raise SystemExit("the counted search does not give the engine's times")
        q = {k: float(np.mean([x[1][k] for x in out])) for k in out[0][1]}
        w = {k: float(np.mean([x[2][k] for x in out])) for k in out[0][2]}
        checks = {"merge": n_stops * minutes_ * rounds, "transfers": n_stops * minutes_ * (rounds - 1),
                  "scan": patterns * minutes_ * rounds, "record": n_stops * minutes_}
        for k, v in (q | w).items():
            tables["operations"].append({"group": name, "origins": len(out), "operation": k, "mean": round(v)})
        for stage, done, useful in (
                ("rounds", q["rounds"], q["rounds_lowering"]),
                ("merge, GPU checks", checks["merge"], q["merged_lowering"]),
                ("scan, GPU pattern tests", checks["scan"], q["patterns_lowering"]),
                ("scan, patterns scanned", q["patterns"], q["patterns_lowering"]),
                ("scan, stop visits", q["visits"], q["visits_useful"]),
                ("transfers, GPU stop checks", checks["transfers"], q["sources"]),
                ("transfers relaxed", q["transfers"], q["transfers_lowering"]),
                ("record, GPU checks", checks["record"], q["recorded_new"]),
                ("propagation, table entries", w["entries"], w["entries_winning"]),
                ("propagation, entries of reached stops", w["entries_read"], w["entries_winning"])):
            tables["ratios"].append({"group": name, "stage": stage, "computed": round(done), "useful": round(useful),
                                     "useful_pct": round(100 * useful / done, 3)})
        headline[f"{name}_merge_transfer_useful_pct"] = 100 * (q["merged_lowering"] + q["sources"]) / (checks["merge"] + checks["transfers"])
        headline[f"{name}_scans_useful_pct"] = 100 * q["patterns_lowering"] / q["patterns"]
        headline[f"{name}_entries_useful_pct"] = 100 * w["entries_winning"] / w["entries_read"]
    return headline, tables


# ---- today's engine, timed ---------------------------------------------------------------------------------------
def _stderr(f) -> str:
    """What the engine prints on the process's stderr during ``f()`` (its GPU timings)."""
    with tempfile.TemporaryFile("w+b") as t:
        keep = os.dup(2)
        os.dup2(t.fileno(), 2)
        try:
            f()
        finally:
            os.dup2(keep, 2)
            os.close(keep)
        t.seek(0)
        return t.read().decode()


def today(a) -> tuple[dict, dict]:
    import idf_raptor
    import numpy as np

    c = Case(a.scenario)
    b = c.b
    rng = np.random.default_rng(SEED)
    pick = c.origins[np.sort(rng.choice(len(c.origins), 512, replace=False))]
    b.matrix_rows(pick[:64], c.cells, c.departure)  # tables to the GPU
    ms = []
    for _ in range(3):
        t = time.perf_counter()
        rows = b.matrix_rows(pick, c.cells, c.departure)
        idf_raptor.reach_curves(np.ascontiguousarray(rows, np.float32), c.weights, 120)
        ms.append((time.perf_counter() - t) / len(pick) * 1e3)

    def steps(f) -> dict:
        os.environ["IDF_GPU_STEPS"] = os.environ["IDF_GPU_TIMING"] = "1"
        text = _stderr(f)
        del os.environ["IDF_GPU_STEPS"], os.environ["IDF_GPU_TIMING"]
        got: dict[str, list[float]] = {}
        for line in text.splitlines():
            if line.startswith("gpu steps"):
                for k, v in re.findall(r"(\w+) ([\d.]+) ms/\d+", line):
                    got.setdefault(k, []).append(float(v))
            if line.startswith("gpu propagate"):
                for k, v in re.findall(r"(upload|GPU|read back) ([\d.]+) ms", line):
                    got.setdefault(f"propagation {k}", []).append(float(v))
        return {k: statistics.median(v) for k, v in got.items()}

    real = steps(lambda: b.matrix_rows(pick, c.cells, c.departure))
    nothing = [(np.zeros(1, np.int32), np.array([10**6], np.int32))] * 64  # a stop too far: nothing to search
    direct = np.full((64, c.n), 2**31 - 1, np.int32)
    egress = b._matrix_egress(c.cells, c.transit)

    def empty():
        for _ in range(4):
            idf_raptor.gpu_travel_times(c.transit, egress, nothing, direct, **c.request, speed_mm_per_s=b.walk_mm,
                                        egress_limit_s=EGRESS_LIMIT_S, max_travel_time_s=7200, percentiles=[50.0])

    fixed = steps(empty)
    t = time.perf_counter()
    for o in pick[:48]:
        b._access(c.lat[o], c.lon[o])
    walk_ms = (time.perf_counter() - t) / 48 * 1e3
    per, everyone = statistics.median(ms), len(c.origins)
    batches = everyone / 64
    table = [{"stage": k, "ms_per_64_origins": v, "with_nothing_to_search": fixed.get(k), "all_origins_s": round(v * batches / 1e3, 1)}
             for k, v in real.items()]
    return ({"ms_per_origin": per, "ms_low": min(ms), "ms_high": max(ms), "origins": everyone,
             "all_origins_s": per * everyone / 1e3, "walk_ms_per_origin_one_core": walk_ms,
             "walks_core_s": walk_ms * everyone / 1e3, "load": os.getloadavg()[0]}, {"gpu": table})


# ---- the backward pass against the search -------------------------------------------------------------------------
def check(a) -> tuple[dict, dict]:
    """The pass from origins drawn at random to every cell, each pair compared with the search's."""
    import idf_raptor
    import numpy as np

    from idf_transit import as_run, matrix_pass

    c = Case(a.scenario, a.bundle)
    b = as_run.bundle(c.b) if a.delays else c.b
    departure = dt.datetime.combine(b.day, dt.time.fromisoformat(a.hour))
    by_cell = b.cells != "centre"
    origins = np.sort(np.random.default_rng(SEED).choice(c.origins, a.origins, replace=False))
    boardings, unsafe = idf_raptor.Backward(b.transit(b.day), **b._request(departure), egress_limit_s=EGRESS_LIMIT_S,
                                            egress_mm_per_s=b.walk_mm).n_boardings()
    with tempfile.TemporaryFile() as passed:
        t = time.perf_counter()
        order, doubt = matrix_pass.run(b, departure, 50, origins, c.cells, passed, a.threads, by_cell=by_cell)
        took = time.perf_counter() - t
        t = time.perf_counter()
        want = np.concatenate([matrix_pass.search(b, departure, origins[k:k + 512], c.cells, 120, by_cell)
                               for k in range(0, len(origins), 512)])
        search_s = time.perf_counter() - t
        everyone = matrix_pass.Searched(np.arange(len(origins)), np.arange(c.n), want)
        got = matrix_pass.Rows(passed, len(origins), order, doubt[:0], [], idf_raptor.Backward.BLOCK)
        rows = matrix_pass.Rows(passed, len(origins), order, doubt, [everyone], idf_raptor.Backward.BLOCK)
        reached, lower, new = 0, [], 0
        for k in range(0, len(origins), 64):  # rows raises Mismatch on a pair that differs and was not in doubt
            x, y = got[k:k + 64].astype(int), rows[k:k + 64].astype(int)
            reached += int((y < 255).sum())
            both = (x != y) & (y < 255)
            lower.append((y - x)[both])
            new += int(((x < 255) & (y == 255)).sum())
    lower = np.concatenate(lower)
    head = {"scenario": a.scenario, "departure": f"{departure:%Y-%m-%d %H:%M}", "delays": bool(a.delays), "cells": b.cells,
            "board_wait_sec": b.s["board_wait_sec"], "origins": len(origins),
            "pairs": len(origins) * c.n, "reached": reached, "differ_and_not_in_doubt": 0, "in_doubt": len(doubt),
            "set_aside_origins": len(np.unique(doubt[:, 0])), "differ_and_in_doubt": len(lower) + new, "reached_only_by_the_pass": new,
            "largest_difference_min": int(lower.max(initial=0)), "boardings": boardings, "unsafe_boardings": unsafe,
            "pass_s": took, "search_s": search_s, "load": os.getloadavg()[0]}
    return head, {"differences": [{"minutes_earlier_than_the_search": int(k), "pairs": int(v)} for k, v in zip(*np.unique(lower, return_counts=True))]}


# ---- chosen rows, to set beside another engine's -----------------------------------------------------------------
def rows(a) -> tuple[dict, dict]:
    """The production path's rows from the cells ``--cells`` to every cell of the matrix, written to ``--out``."""
    import numpy as np

    from idf_transit import matrix_pass

    c = Case(a.scenario, a.bundle)
    b, departure = c.b, dt.datetime.combine(c.b.day, dt.time.fromisoformat(a.hour))
    if a.cells:
        origins = np.array([int(x) for x in a.cells.split(",")])
    else:
        origins = np.sort(np.random.default_rng(SEED).choice(c.cells, a.origins, replace=False))
    minutes, passed, doubt = matrix_pass.rows(b, departure, origins, c.cells, by_cell=b.cells != "centre", threads=a.threads)
    np.savez_compressed(a.out, origins=origins, destinations=c.cells, minutes=minutes, passed=passed, in_doubt=doubt,
                        departure=departure.isoformat(), bundle=b.folder.name, cells=b.cells, board_wait_sec=b.s["board_wait_sec"])
    return {"out": a.out, "bundle": b.folder.name, "cells": b.cells, "board_wait_sec": b.s["board_wait_sec"], "departure": f"{departure}",
            "origins": len(origins), "pairs": minutes.size, "reached": int((minutes < 255).sum()), "in_doubt": len(doubt),
            "set_aside_origins": len(np.unique(doubt[:, 0])), "put_right_by_the_search": int((minutes != passed).sum())}, {}


# ---- everything, from the raw files -------------------------------------------------------------------------------
def whole(a) -> tuple[dict, dict]:
    """The network and its whole matrix, as `idf-transit allpairs` makes them, stage by stage, nothing kept from before."""
    from idf_transit import config

    if (ROOT / "data").resolve() == Path(config.DATA).resolve():
        raise SystemExit("whole builds everything again: set IDF_DATA_DIR to a copy of data/ (see the top of this file)")
    from idf_transit import allpairs, bundle, corrections, full_timetable, network, settings

    settings.activate(a.scenario)
    processed = Path(config.DATA) / "processed"
    for old in ("full", "corrected", "scenarios"):
        shutil.rmtree(processed / old, ignore_errors=True)
    for old in processed.glob("osm_walk_*"):
        old.unlink()
    shutil.rmtree(config.CACHE, ignore_errors=True)
    out, start = [], time.perf_counter()

    def stage(name, f):
        t = time.perf_counter()
        r = f()
        out.append({"stage": name, "s": round(time.perf_counter() - t, 1), "load": round(os.getloadavg()[0], 1)})
        print(out[-1], flush=True)
        return r

    stage("streets extract", network.osm_path)
    stage("full timetable", full_timetable.feed)
    stage("corrected feed", corrections.corrected_feed)
    stage("scenario feed", network.gtfs_path)
    stage("network and cells to stops", lambda: bundle.ensure_in_subprocess(a.scenario))
    log = _Lines()
    folder = stage("matrix and reach curves", allpairs.compute)
    children = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / (1e9 if sys.platform == "darwin" else 1e6)
    return {"s": time.perf_counter() - start, "network": network.network_file(a.scenario).name[:16], "matrix": folder.name,
            "peak_gb": peak_gb(), "peak_gb_of_its_subprocesses": children}, {"stages": out, "log": log.lines}


# ---- a whole matrix, and two of them compared --------------------------------------------------------------------
class _Lines(logging.Handler):
    """The production path's own log lines (stages, origins searched again), kept for the results."""

    def __init__(self):
        super().__init__(logging.INFO)
        self.lines = []
        for name in ("idf_transit.matrix_pass", "idf_transit.allpairs"):
            logging.getLogger(name).setLevel(logging.INFO)
            logging.getLogger(name).addHandler(self)

    def emit(self, r):
        line = r.getMessage()
        print(f"{time.strftime('%H:%M:%S')} {line}", flush=True)
        if " left" not in line and not line.startswith("search: "):  # the progress
            self.lines.append({"line": line})


def matrix(a) -> tuple[dict, dict]:
    """The scenario's whole matrix again, by IDF_MATRICES (pass or search), into data/cache/<--into>/, the stored one unread."""
    from idf_transit import allpairs, config, settings

    if not a.into or a.into == "allpairs":
        raise SystemExit("--into: a folder of data/cache/ other than allpairs, where the stored matrices are")
    settings.activate(a.scenario)
    allpairs.DIR = Path(config.CACHE) / a.into
    log, t = _Lines(), time.perf_counter()
    folder = allpairs.compute()
    return {"s": time.perf_counter() - t, "matrices": settings.current().runtime.matrices, "matrix": folder.name, "peak_gb": peak_gb(),
            "load": round(os.getloadavg()[0], 1)}, {"log": log.lines}


def compare(a) -> tuple[dict, dict]:
    """Every pair and every reach curve of two finished matrices, ``--dirs`` relative to data/cache/."""
    import json

    import numpy as np

    from idf_transit import allpairs, config

    A, B = (Path(config.CACHE) / x for x in a.dirs)
    for x in (A, B):
        if not (np.load(x / "done_rows.npy").all() and np.load(x / "reach_done.npy").all()):
            raise SystemExit(f"{x}: not complete")
    n = len(allpairs.cells())
    ra, rb = (allpairs.PackedRows(x / "matrix.u8z", n) for x in (A, B))

    def chunk(k):
        x, y = ra._read(k), rb._read(k)
        d = np.abs(x.astype(np.int16) - y)
        return x.size, int((d != 0).sum()), int((x < y).sum()), int((x != 255).sum()), int(d.max())

    with ThreadPoolExecutor(a.threads) as pool:
        r = np.array(list(pool.map(chunk, range(len(ra.offsets) - 1))), np.int64)
    curves = []
    for f in ("reach", "reach_neighbours", "reach_petite_couronne", "reach_rail"):
        x, y = (np.fromfile(d / f"{f}.f32", np.uint32) for d in (A, B))
        curves.append({"curve": f, "values": len(x), "differ": int((x != y).sum()) if len(x) == len(y) else "not the same length"})
    same = json.loads((A / "settings.json").read_text()) == json.loads((B / "settings.json").read_text())
    return {"a": a.dirs[0], "b": a.dirs[1], "same_settings": same, "pairs": int(r[:, 0].sum()), "differ": int(r[:, 1].sum()),
            "a_lower": int(r[:, 2].sum()), "reached": int(r[:, 3].sum()), "worst_min": int(r[:, 4].max())}, {"curves": curves}


# ---- the network build -------------------------------------------------------------------------------------------
def build(a) -> tuple[dict, dict]:
    from idf_transit import config

    if (ROOT / "data").resolve() == Path(config.DATA).resolve():
        raise SystemExit("build writes feeds and bundles: set IDF_DATA_DIR to a copy of data/ (see the top of this file)")
    from idf_transit import bundle, corrections, full_timetable, netbuild, network, settings

    out, processed = [], Path(config.DATA) / "processed"

    def stage(name, f):
        t, cpu = time.perf_counter(), time.process_time()
        r = f()
        out.append({"stage": name, "s": time.perf_counter() - t, "cpu_s": time.process_time() - cpu, "load": os.getloadavg()[0]})
        print(out[-1], flush=True)
        return r

    if a.what == "osm":
        stage("streets extract", lambda: network.fix_osm(force=True))
    elif a.what == "feeds":
        for folder in ("full", "corrected"):
            shutil.rmtree(processed / folder, ignore_errors=True)
        stage("full timetable", full_timetable.feed)
        stage("corrected feed", corrections.corrected_feed)
    else:
        settings.activate(a.scenario)
        if a.scenario != "current":
            shutil.rmtree(processed / "scenarios", ignore_errors=True)
        stage("scenario feed", network.gtfs_path)
        folder = Path(tempfile.mkdtemp(prefix="matrix_ops_"))
        stage("network", lambda: netbuild.build(a.scenario, out=folder / "bundle", force=True))
        b = stage("bundle opened", lambda: bundle.Bundle(folder / "bundle", grid=False))
        stage("cells to stops", lambda: bundle.cell_tables(b))
        shutil.rmtree(folder)
    return {"s": sum(x["s"] for x in out), "peak_gb": peak_gb()}, {"stages": out}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("part", choices=("engine", "counts", "today", "check", "rows", "build", "whole", "matrix", "compare"))
    ap.add_argument("what", nargs="?", default="bundle", choices=("osm", "feeds", "bundle"), help="build: which part")
    ap.add_argument("--scenario", default="current")
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--hour", default="08:00", help="check: the departure, HH:MM on the network's day")
    ap.add_argument("--delays", action="store_true", help="check: the network with its delays")
    ap.add_argument("--origins", type=int, default=1500, help="check, rows: how many, drawn at random")
    ap.add_argument("--bundle", help="check, rows: a bundle folder instead of the scenario's")
    ap.add_argument("--cells", help="rows: the origin cells, ranks in load_grid() separated by commas, instead of --origins")
    ap.add_argument("--out", default="rows.npz", help="rows: the file to write")
    ap.add_argument("--into", help="matrix: the folder of data/cache/ to write it in")
    ap.add_argument("--dirs", nargs=2, metavar="DIR", help="compare: two matrices, relative to data/cache/")
    ap.add_argument("--record", action="store_true", help="write results/matrix_ops/")
    a = ap.parse_args()
    if a.part == "engine":
        build_engine()
        return 0
    if a.part == "counts":
        if not (LAB / "idf_raptor.abi3.so").exists():
            raise SystemExit("run `scripts/matrix_ops.py engine` first")
        sys.path.insert(0, str(LAB))
    head, tables = {"counts": counts, "today": today, "check": check, "rows": rows, "build": build, "whole": whole,
                    "matrix": matrix, "compare": compare}[a.part](a)
    for k, v in head.items():
        print(f"{k}: {v:.4g}" if isinstance(v, float) else f"{k}: {v}")
    for k, t in tables.items():
        print(k)
        for r in t:
            print("  ", r)
    if a.record:
        from idf_transit.results import record

        name = f"{a.part}-{a.what}" if a.part == "build" else a.part
        if a.part == "check":
            name += ("-centre" if head["cells"] == "centre" else "") + ("-delays" if a.delays else "") + (f"-{a.hour.replace(':', '')}" if a.hour != "08:00" else "")
        if a.part == "matrix":
            name += f"-{head['matrices']}"
        print(record(f"matrix_ops/{name}-{a.scenario}", head, tables))
    return 0


if __name__ == "__main__":
    sys.exit(main())
