"""The network build, step by step (ticket #45): R5's network from cold caches, then the bundle and its cell tables,
each step timed, recorded in results/engine45/build-<scenario>.json with the commit. ``--rust``: the build without a
JVM (``bundle.build``, ``netbuild``) instead, into results/engine45/build-rust-<scenario>.json.

    uv run python scripts/measure_build.py --scenario current [--rust]
    uv run python scripts/measure_build.py --scenario current-stepfree [--rust]

Isolated, as on a fresh clone: R5's network, the parsed feed, the street layer and R5's copy of the extract
(r5_network.r5_osm, without park_ride tags) go to a scratch folder (XDG_CACHE_HOME for r5py's cache, the street and
feed caches pointed there), so nothing is reused and the networks in use are left alone. R5's jar is linked from the
usual r5py cache. The corrected feed and the cleaned OSM extract are inputs, not timed. As the live server does it
(bundle.ensure_in_subprocess): the network and the bundle in one process (the JVM), the cell tables in another. The
bundle is written to the scratch folder, then compared with the references (tests/data/engine45/bundles.json,
scripts/bundle_diff.py).

``--record``: R5's bundle becomes the reference instead (data/cache/reference/bundles/, nothing timed or compared).
A step-free network takes its base network's walking transfers from ``--transfers`` (default: the scratch folder),
where R5's build of the base network leaves them: record the base networks first, all with the same folder. Then
``scripts/bundle_diff.py --record tests/data/engine45/bundles.json data/cache/reference/bundles/*``.

    for s in current gpe2027 gpe2029 gpe2031 l15s current-stepfree gpe2031-stepfree; do
        uv run python scripts/measure_build.py --scenario $s --record --transfers outputs/reference-transfers; done
"""

from __future__ import annotations

import argparse
import json
import os
import resource
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REFERENCES = ROOT / "tests" / "data" / "engine45" / "bundles.json"


def _peak_gb(who: int) -> float:
    return resource.getrusage(who).ru_maxrss / 2**30  # bytes on macOS


def _isolate(scratch: Path) -> None:
    """r5py's cache in the scratch folder, with R5's jar linked from the usual one. Before any import of the package
    (network.R5PY_CACHE is read at import)."""
    cache = scratch / "xdg" / "r5py"
    cache.mkdir(parents=True, exist_ok=True)
    usual = Path(os.environ["HOME"]) / ".cache" / "r5py"
    for jar in usual.glob("r5-*.jar"):
        if not (cache / jar.name).exists():
            (cache / jar.name).symlink_to(jar)
    os.environ["XDG_CACHE_HOME"] = str(scratch / "xdg")


def stage_build(scenario: str, scratch: Path, out: Path, transfers: Path) -> None:
    """R5's network from cold caches, then the bundle: in this process (one JVM). Laps to out/laps.json."""
    _isolate(scratch)
    t0 = time.perf_counter()
    from idf_transit import bundle, r5_network, settings, step_free
    from idf_transit.jvm import import_r5py
    from idf_transit.network import gtfs_path, network_cache_file, osm_path

    settings.activate(scenario)
    r5_network.STREETS = scratch / "streets"  # cold: built from the extract
    r5_network.GTFS_FEEDS = scratch / "gtfs_feeds"  # cold: parsed from the feed
    step_free.BASE_TRANSFERS = transfers  # a base network's transfers: written by its build, read by its step-free one
    if step_free.is_step_free(scenario) and not step_free.transfers_file(step_free.base(scenario)).exists():
        raise RuntimeError(f"no {step_free.transfers_file(step_free.base(scenario))}: build the base network first, "
                           "with the same --transfers")
    lap = r5_network._Lap()
    lap.laps.append(("imports", time.perf_counter() - t0))
    osm = r5_network.r5_osm(osm_path())
    lap("extract without park_ride (R5's copy)")
    network = network_cache_file(osm, gtfs_path())
    if network.exists():
        raise RuntimeError(f"{network} exists: the scratch folder must start empty")
    import_r5py()
    lap("JVM started")
    r5_network.build_network(osm, gtfs_path(), lap=lap)
    import gc

    import java.lang

    gc.collect()  # as network._load_network does after a build
    java.lang.System.gc()
    bundle.build_r5(force=True, out=out, lap=lap)
    (out.parent / "build.json").write_text(json.dumps({
        "laps": [(n, round(s, 2)) for n, s in lap.laps], "wall_s": round(time.perf_counter() - t0, 2),
        "peak_gb": round(_peak_gb(resource.RUSAGE_SELF), 2),
        "network_gb": round(network.stat().st_size / 1e9, 3)}))


def stage_rust(scenario: str, out: Path) -> None:
    """The build without a JVM (netbuild.build), its steps timed. Laps to out/../build.json."""
    t0 = time.perf_counter()
    from idf_transit import netbuild, r5_network, settings

    settings.activate(scenario)
    lap = r5_network._Lap()
    lap.laps.append(("imports", time.perf_counter() - t0))
    netbuild.build(scenario, out=out, force=True, lap=lap)
    (out.parent / "build.json").write_text(json.dumps({
        "laps": [(n, round(s, 2)) for n, s in lap.laps], "wall_s": round(time.perf_counter() - t0, 2),
        "peak_gb": round(_peak_gb(resource.RUSAGE_SELF), 2)}))


def stage_cells(scenario: str, out: Path) -> None:
    """The cell tables (bundle.add_cells), in their own process as ensure_in_subprocess runs them."""
    from idf_transit import bundle, settings

    settings.activate(scenario)
    t = time.perf_counter()
    bundle.add_cells(out)
    (out.parent / "cells.json").write_text(json.dumps({"s": round(time.perf_counter() - t, 2),
                                                       "peak_gb": round(_peak_gb(resource.RUSAGE_SELF), 2)}))


def _run(stage: str, scenario: str, scratch: Path, out: Path, transfers: Path | None = None) -> dict:
    """A stage in a child process: what it wrote (its laps and peak memory), and its wall time with start-up."""
    t = time.perf_counter()
    more = ["--transfers", str(transfers)] if transfers else []
    subprocess.run([sys.executable, __file__, "--stage", stage, "--scenario", scenario, "--scratch", str(scratch),
                    "--out", str(out), *more], check=True, env=os.environ | {"IDF_SCENARIO": scenario})
    name = "build" if stage == "rust" else stage
    return json.loads((out.parent / f"{name}.json").read_text()) | {"process_s": time.perf_counter() - t}


def _power_source() -> str:
    try:
        r = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=10)
        return "battery" if "Battery Power" in r.stdout else "AC" if "AC Power" in r.stdout else "unknown"
    except OSError:
        return "unknown"


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--scenario", default="current")
    p.add_argument("--scratch", type=Path, help="default: outputs/measure_build/<scenario> (emptied first)")
    p.add_argument("--rust", action="store_true", help="the build without a JVM (bundle.build)")
    p.add_argument("--record", action="store_true", help="R5's bundle becomes the reference (data/cache/reference)")
    p.add_argument("--transfers", type=Path, help="base networks' transfers (default: in the scratch folder)")
    p.add_argument("--stage", choices=["build", "rust", "cells"], help=argparse.SUPPRESS)
    p.add_argument("--out", type=Path, help=argparse.SUPPRESS)
    a = p.parse_args()
    if a.stage == "build":
        stage_build(a.scenario, a.scratch, a.out, a.transfers or a.scratch / "stepfree")
        return 0
    if a.stage == "rust":
        stage_rust(a.scenario, a.out)
        return 0
    if a.stage == "cells":
        stage_cells(a.scenario, a.out)
        return 0

    import shutil

    from idf_transit import results, settings
    from idf_transit.bundle import path_for

    if a.record and a.rust:
        p.error("--record: R5's build is the reference, not --rust")
    settings.activate(a.scenario)
    scratch = a.scratch or ROOT / "outputs" / "measure_build" / a.scenario
    shutil.rmtree(scratch, ignore_errors=True)
    scratch.mkdir(parents=True)
    out = scratch / "bundles" / path_for(a.scenario).name  # the reference's name (bundle_diff --hashes)
    power = _power_source()
    transfers = a.transfers.resolve() if a.transfers else None
    built = _run("rust" if a.rust else "build", a.scenario, scratch, out, transfers)
    cells = _run("cells", a.scenario, scratch, out)
    if a.record:
        from idf_transit.config import CACHE

        ref = CACHE / "reference" / "bundles" / out.name
        shutil.rmtree(ref, ignore_errors=True)
        ref.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(out, ref)
        for big in ("xdg", "streets", "gtfs_feeds"):  # R5's network, street layer and parsed feed (GB)
            shutil.rmtree(scratch / big, ignore_errors=True)
        print(f"reference: {ref} ({built['wall_s'] + cells['s']:.0f} s)")
        return 0
    diff = subprocess.run([sys.executable, str(ROOT / "scripts" / "bundle_diff.py"), str(out), "--hashes",
                           str(REFERENCES)], capture_output=True, text=True)
    print(diff.stdout, end="")
    if a.rust:
        steps = [{"step": n, "s": s} for n, s in built["laps"]]
        steps += [{"step": "process start (build)", "s": round(built["process_s"] - built["wall_s"], 2)},
                  {"step": "cell tables", "s": cells["s"]},
                  {"step": "process start (cells)", "s": round(cells["process_s"] - cells["s"], 2)}]
        headline = {"total_s": round(built["process_s"] + cells["process_s"], 1), "build_s": built["wall_s"],
                    "cells_s": cells["s"], "build_process_peak_gb": built["peak_gb"],
                    "cells_process_peak_gb": cells["peak_gb"],
                    "bundle_identical_to_reference": diff.returncode == 0}
        path = results.record(f"engine45/build-rust-{a.scenario}", headline, {"steps": steps}, power=power,
                              differing=[x for x in diff.stdout.splitlines() if ":" in x][:50])
        print(json.dumps(headline, indent=1))
        print(f"-> {path}")
        return 0 if diff.returncode == 0 else 1
    laps = dict(built["laps"])
    network_steps = ("feed parsed", "streets", "timetables", "stops linked", "transfers", "written")
    network_s = sum(laps.get(k, 0) for k in network_steps)
    def part(name: str) -> str:
        if name.startswith("extract without"):
            return "reference"  # R5's copy of the extract, for the reference only
        return "network" if name in network_steps else "startup" if name in ("imports", "JVM started") else "bundle"

    steps = [{"step": n, "s": s, "part": part(n)} for n, s in built["laps"]]
    steps.append({"step": "process start (build)", "s": round(built["process_s"] - built["wall_s"], 2),
                  "part": "startup"})
    steps.append({"step": "cell tables", "s": cells["s"], "part": "cells"})
    steps.append({"step": "process start (cells)", "s": round(cells["process_s"] - cells["s"], 2), "part": "cells"})
    headline = {
        "total_s": round(built["process_s"] + cells["process_s"], 1),
        "network_s": round(network_s, 1),
        "of_which_once_per_extract_s": laps.get("streets"),
        "of_which_once_per_feed_s": laps.get("feed parsed"),
        "bundle_s": round(sum(s["s"] for s in steps if s["part"] == "bundle"), 1),
        "cells_s": cells["s"],
        "jvm_start_s": laps.get("JVM started"),
        "build_process_peak_gb": built["peak_gb"],
        "cells_process_peak_gb": cells["peak_gb"],
        "network_file_gb": built["network_gb"],
        "bundle_identical_to_reference": diff.returncode == 0,
    }
    path = results.record(f"engine45/build-{a.scenario}", headline, {"steps": steps},
                          power=power, differing=[x for x in diff.stdout.splitlines() if ":" in x][:50])
    print(json.dumps(headline, indent=1))
    print(f"-> {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
