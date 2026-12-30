"""Non-regression check for the CPU engine: isochrones from a fixed random sample of origins,
recorded once and compared after an engine change.

Origins: a seeded random sample of routed cells (allpairs.cells()), departures at 08:00 for
three quarters of them and at a random hour of the day (06:00-23:00, or 01:00 for the night)
for the rest. Each isochrone is Bundle.travel_times on the CPU (IDF_DEVICE=cpu), as one byte
per grid cell (minutes, 255 = unreached).

    uv run python scripts/engine_regression.py record [--scenario current] [--points 2000]
    uv run python scripts/engine_regression.py check  [--scenario current] [--tagged] [--bundle FOLDER]
    (IDF_CELLS=centre: the cell centres, R5's model; the default "stops" records to <scenario>-cells-stops)

record writes tests/data/engine_regression/<scenario>.json (per origin: cell, departure,
SHA-256 of the bytes, cells reached, sum of minutes) and the bytes themselves, zlib per origin,
to outputs/engine_regression/<scenario>.npz for diagnosing a difference. check recomputes and
reports every origin whose bytes differ (cells that changed, largest change). --tagged checks
the multi-core path the live map uses (Bundle.travel_times_tagged) against the same record.
--bundle checks a bundle folder written elsewhere (a build's output, scripts/measure_build.py)
instead of the scenario's.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import zlib
from concurrent.futures import ProcessPoolExecutor

os.environ["IDF_DEVICE"] = "cpu"

import numpy as np

from idf_transit.config import OUTPUTS, ROOT

REF = ROOT / "tests" / "data" / "engine_regression"
RAW = OUTPUTS / "engine_regression"
SEED = 20261209

_w: dict = {}


def _init(scenario: str, tagged: bool = False, folder: str | None = None) -> None:
    from idf_transit import bundle
    from idf_transit.census import load_grid

    g = load_grid()
    ll = g.geometry.centroid.to_crs(4326)
    b = bundle.Bundle(folder) if folder else bundle.load(scenario)
    _w.update(b=b, lat=ll.y.to_numpy(), lon=ll.x.to_numpy(), tagged=tagged)


def _one(job: tuple[int, str]) -> tuple[bytes, dict]:
    cell, hhmm = job
    b = _w["b"]
    from idf_transit.bundle import departure

    dep = departure(b.day, hhmm)  # the live map's night rule (05:00; was 04:00 here, same record)
    f = b.travel_times_tagged if _w["tagged"] else b.travel_times
    tt = f(float(_w["lat"][cell]), float(_w["lon"][cell]), dep)
    if _w["tagged"]:
        tt = tt[0]
    m = np.where(np.isnan(tt), 255, np.minimum(tt, 254)).astype(np.uint8)
    ok = m < 255
    return m.tobytes(), {"cell": int(cell), "dep": hhmm, "sha256": hashlib.sha256(m.tobytes()).hexdigest(),
                         "reached": int(ok.sum()), "sum": int(m[ok].astype(np.int64).sum())}


def sample(n: int) -> list[tuple[int, str]]:
    from idf_transit import allpairs

    rng = np.random.default_rng(SEED)
    cells = rng.choice(allpairs.cells(), n, replace=False)
    hours = [f"{h:02d}:00" for h in range(6, 24)] + ["01:00"]
    deps = ["08:00" if rng.random() < 0.75 else hours[rng.integers(len(hours))] for _ in range(n)]
    return list(zip(cells.tolist(), deps))


def run(scenario: str, jobs: list[tuple[int, str]], workers: int, tagged: bool = False, folder: str | None = None):
    with ProcessPoolExecutor(workers, initializer=_init, initargs=(scenario, tagged, folder)) as ex:
        yield from ex.map(_one, jobs, chunksize=8)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=["record", "check"])
    p.add_argument("--scenario", default="current")
    p.add_argument("--points", type=int, default=2000)
    p.add_argument("--workers", type=int, default=6)
    p.add_argument("--tagged", action="store_true", help="check the multi-core tagged path (uses all cores per worker)")
    p.add_argument("--bundle", help="check: this bundle folder instead of the scenario's")
    a = p.parse_args()
    if a.bundle and a.mode == "record":
        p.error("--bundle: check only (the record is the scenario's)")
    from idf_transit.settings import current

    name = a.scenario + ("" if current().model.cells == "centre" else f"-cells-{current().model.cells}")  # IDF_CELLS
    ref_path = REF / f"{name}.json"
    t0 = time.perf_counter()
    if a.mode == "record":
        jobs = sample(a.points)
        recs, raw = [], []
        for i, (m, r) in enumerate(run(a.scenario, jobs, a.workers)):
            recs.append(r)
            raw.append(zlib.compress(m, 6))
            if (i + 1) % 200 == 0:
                print(f"{i + 1}/{len(jobs)}  {time.perf_counter() - t0:.0f} s", flush=True)
        REF.mkdir(parents=True, exist_ok=True)
        RAW.mkdir(parents=True, exist_ok=True)
        ref_path.write_text(json.dumps({"scenario": a.scenario, "seed": SEED, "device": "cpu", "origins": recs},
                                       indent=0) + "\n")
        lens = np.array([len(x) for x in raw])
        np.savez(RAW / f"{name}.npz", blob=np.frombuffer(b"".join(raw), np.uint8),
                 offsets=np.r_[0, lens.cumsum()])
        print(f"recorded {len(recs)} origins in {time.perf_counter() - t0:.0f} s -> {ref_path}")
        return 0
    ref = json.loads(ref_path.read_text())["origins"]
    raw_path = RAW / f"{name}.npz"
    raw = np.load(raw_path) if raw_path.exists() else None
    bad = 0
    jobs = [(o["cell"], o["dep"]) for o in ref]
    for i, (m, r) in enumerate(run(a.scenario, jobs, a.workers, a.tagged, a.bundle)):
        if r["sha256"] == ref[i]["sha256"]:
            continue
        bad += 1
        line = f"origin {i} (cell {r['cell']}, {r['dep']}): reached {ref[i]['reached']} -> {r['reached']}"
        if raw is not None:
            o = raw["offsets"]
            old = np.frombuffer(zlib.decompress(raw["blob"][o[i]:o[i + 1]].tobytes()), np.uint8)
            new = np.frombuffer(m, np.uint8)
            d = old.astype(int) - new.astype(int)
            line += f", {int((d != 0).sum())} cells differ, largest {int(np.abs(d).max())} min"
        print(line, flush=True)
    print(f"{len(ref) - bad}/{len(ref)} origins identical ({time.perf_counter() - t0:.0f} s)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
