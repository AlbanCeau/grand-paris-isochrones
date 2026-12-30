"""Speed and accuracy of the web version's variants, for slow machines (ticket #22).

    uv run python scripts/web_speed.py [--variant name=site[:step] ...] [--slow 5]

Each variant is an exported site (``idf-transit web --out``, lossy ones with
IDF_WEB_SECS_STEP / IDF_WEB_PRUNE_TOL) and a step between departures searched
(seconds; 60 = exact). For each: the engine's time per click in WebAssembly
(Node, this machine; ``--slow`` multiplies for an old one), the first visit's
download (page, one network, one day's timetable), and the error against the
exact site's minutes on the same clicks (40: 14 fixed, 26 drawn by population).
Records results/web/speed.json.
"""

from __future__ import annotations

import argparse
import gzip
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
EXACT = ROOT / "outputs" / "web"
FIXED = [[48.862041, 2.346202], [48.8443, 2.3744], [48.8738, 2.2950], [48.8167, 2.5146], [48.9362, 2.3574],
         [48.7905, 2.4495], [48.75, 2.30], [48.95, 2.55], [48.65, 2.35], [48.80, 2.10], [48.6, 1.75], [49.05, 2.07],
         [48.9, 2.25], [48.7, 2.45]]
STREETS_MB = 0.52  # streets around a first click, median, population-weighted (results/web/download.json)


def points(n_random: int = 26, seed: int = 11) -> list:
    from idf_transit.census import load_grid

    g = load_grid()
    pop = g["pop"].to_numpy(float)
    c = g.geometry.to_crs(2154).centroid.to_crs(4326)
    k = np.random.default_rng(seed).choice(len(g), n_random, p=pop / pop.sum())
    return FIXED + [[round(float(c.y.iloc[i]), 6), round(float(c.x.iloc[i]), 6)] for i in k]


def first_visit_mb(site: Path) -> dict:
    """What a first visit downloads before its first isochrone: the page (gzipped, as hosts
    serve it), its data, the engine, the current network and its 08:00 timetable."""
    net = site / "net"
    m = json.loads((net / "current" / "manifest.json").read_text())
    day = sorted(m["transit"])[0]
    size = lambda p: (net / p).stat().st_size  # noqa: E731
    network = sum(size(f["path"]) for f in m["files"].values()) + size(m["lines"]) + size(m["net"]["index"])
    egress = sum(size(f["path"]) for k, f in m["files"].items() if k.startswith("egress"))
    timetable = sum(size(f["path"]) for f in m["transit"][day]["files"].values())
    page = sum(len(gzip.compress(f.read_bytes(), 6)) for f in [site / "index.html", *(site / "page").glob("*")]) + sum(
        (site / "data" / f).stat().st_size for f in ("index.bin.brotli", "weights.bin.brotli")) + \
        (site / "engine" / "idf_raptor.simd.wasm").stat().st_size
    return {"page_mb": page / 1e6, "network_mb": network / 1e6, "egress_mb": egress / 1e6, "timetable_mb": timetable / 1e6,
            "total_mb": (page + network + timetable) / 1e6 + STREETS_MB}


def run(site: Path, step: int, pts_file: Path, out: Path) -> dict:
    import os

    r = subprocess.run(["node", str(ROOT / "scripts" / "web_bench.mjs"), str(site), "", str(out)],
                       env={**os.environ, "POINTS": str(pts_file), "STEP": str(step)}, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(r.stderr)
    return json.loads(r.stdout.strip().splitlines()[-1])


def error(ref: np.ndarray, var: np.ndarray, pop: np.ndarray) -> dict:
    ref, var = ref.astype(int), var.astype(int)
    either, both = (ref < 255) | (var < 255), (ref < 255) & (var < 255)
    d = np.abs(ref - var)[both]
    r45 = lambda m: ((m <= 45) * pop).sum(1)  # noqa: E731
    rel = np.abs(r45(var) - r45(ref)) / np.maximum(r45(ref), 1)
    return {"cells_changed": float((ref != var)[either].mean()), "mean_abs_min": float(d.mean()),
            "p95_abs_min": float(np.percentile(d, 95)), "p99_abs_min": float(np.percentile(d, 99)), "max_abs_min": int(d.max()),
            "reach_flips": float(((ref < 255) != (var < 255)).sum() / either.sum()),
            "residents_45min_err_median": float(np.median(rel)), "residents_45min_err_max": float(rel.max())}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--variant", nargs="*", default=[], help="name=site[:step]")
    ap.add_argument("--slow", type=float, default=5.0, help="an old machine is this many times slower")
    a = ap.parse_args()
    from idf_transit.census import load_grid

    pop = load_grid()["pop"].to_numpy(float)
    variants = [("exact", EXACT, 60)]
    for v in a.variant:
        name, rest = v.split("=", 1)
        site, _, step = rest.partition(":")
        variants.append((name, Path(site), int(step or 60)))
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        pf = Path(tmp) / "points.json"
        pf.write_text(json.dumps(points()))
        ref = None
        for name, site, step in variants:
            out = Path(tmp) / f"{name}.bin"
            t = run(site, step, pf, out)
            mins = np.fromfile(out, np.uint8).reshape(-1, len(pop))
            ref = mins if ref is None else ref
            row = {"variant": name, "step_s": step, **first_visit_mb(site), **t, **error(ref, mins, pop)}
            rows.append(row)
            print(f"{name:12s} first visit {row['total_mb']:5.1f} MB (egress {row['egress_mb']:4.1f})  "
                  f"click {t['median_ms']['total']:4d} ms median, {t['max_total_ms']:4d} max (x{a.slow:g}: "
                  f"{a.slow * t['median_ms']['total'] / 1000:.2f} s)  build {t['network_build_ms']} ms  |  "
                  f"changed {row['cells_changed']:.0%}, mean {row['mean_abs_min']:.2f} min, p95 {row['p95_abs_min']:.0f}, "
                  f"max {row['max_abs_min']}, residents@45 {row['residents_45min_err_median']:.1%}", flush=True)
    from idf_transit import results

    results.record("web/speed", {"variants": rows}, clicks=len(points()), slow_factor=a.slow)
    return 0


if __name__ == "__main__":
    sys.exit(main())
