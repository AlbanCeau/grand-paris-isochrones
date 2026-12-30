"""Golden answers of the live map's Python side, for refactors that must not change them (ticket #28).

    uv run python scripts/live_golden.py record [--part engine|layers|all]
    uv run python scripts/live_golden.py check  [--part engine|layers|all]

engine: SHA-256 of LiveEngine.query (plain, compared with another network, tagged, modes off,
night, an unlinked point), LiveEngine.route on a few reached cells, and LiveEngine.fine, for
current, gpe2031 and current-stepfree. Timing fields of the meta (engine_ms, egress_ms,
routing_ms) are left out. Pinned: IDF_DEVICE=cpu and IDF_RAPTOR_THREADS=8 (the tagged search's
chunks depend on the thread count).

layers: SHA-256 of what the static site writes from the live module (static_site._layers into a
scratch folder, every file) and of the live page (webmap.render_html with the live payload).

No JVM; bundles are loaded on first use and kept (three networks, about 1 GB). Records
tests/data/live_golden.json.
"""

from __future__ import annotations

import os

os.environ["IDF_DEVICE"] = "cpu"
os.environ["IDF_RAPTOR_THREADS"] = "8"

import argparse
import hashlib
import json
import sys
import tempfile
from pathlib import Path

import numpy as np

from idf_transit.config import ROOT

REF = ROOT / "tests" / "data" / "live_golden.json"
TIMING = ("engine_ms", "egress_ms", "routing_ms")

POINTS = {  # (lat, lon)
    "chatelet": (48.862041, 2.346202),
    "creteil": (48.790367, 2.455572),
    "noisy": (48.840300, 2.588000),
    "rambouillet": (48.644000, 1.829000),
    "forest": (48.420000, 2.700000),  # Fontainebleau forest: possibly not linked
}
QUERIES = [  # (point, hhmm, scenario, ref, baseline, off, tagged)
    ("chatelet", "08:00", "current", "current", True, (), False),
    ("chatelet", "08:00", "current", "current", True, (), True),
    ("chatelet", "01:00", "current", "current", True, (), False),
    ("chatelet", "08:00", "current", "current", True, ("metro",), False),
    ("chatelet", "08:00", "current", "current", True, ("bus", "tram"), True),
    ("creteil", "17:30", "current", "current", True, (), False),
    ("noisy", "08:00", "gpe2031", "current", True, (), False),
    ("noisy", "08:00", "gpe2031", "current", True, (), True),
    ("noisy", "08:00", "gpe2031", "current", False, ("rer",), False),
    ("creteil", "23:00", "gpe2031", "current", True, (), False),
    ("rambouillet", "08:00", "current", "current", True, (), False),
    ("forest", "08:00", "current", "current", True, (), False),
    ("chatelet", "08:00", "current-stepfree", "current", True, (), False),
    ("creteil", "08:00", "current-stepfree", "current", True, (), True),
]
ROUTES_PER_QUERY = 3
FINE = [  # (point, hhmm, scenario, off, tagged), the 2 x 2 tiles around the point
    ("chatelet", "08:00", "current", (), False),
    ("chatelet", "08:00", "current", (), True),
    ("creteil", "01:00", "gpe2031", ("bus",), False),
]


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _meta(meta: dict) -> str:
    return _sha(json.dumps({k: v for k, v in meta.items() if k not in TIMING}, sort_keys=True).encode())


def _tiles(lat: float, lon: float) -> list[tuple[int, int]]:
    import pyproj

    from idf_transit import fine
    from idf_transit.census import grid_index
    from idf_transit.config import CRS_GRID, CRS_WGS84

    _, _, x0, y0 = grid_index()
    x, y = pyproj.Transformer.from_crs(CRS_WGS84, CRS_GRID, always_xy=True).transform(lon, lat)
    tm = fine.TILE_POINTS * fine.FINE_M
    tx, ty = int((x - x0) // tm), int((y - y0) // tm)
    return [(tx, ty), (tx + 1, ty), (tx, ty + 1), (tx + 1, ty + 1)]


def engine_part() -> dict:
    from idf_transit import live

    e = live.LiveEngine()
    out = {}
    for pt, hhmm, sc, ref, base, off, tagged in QUERIES:
        lat, lon = POINTS[pt]
        key = f"query {pt} {hhmm} {sc} ref={ref} baseline={int(base)} off={','.join(off)} tagged={int(tagged)}"
        body, meta = e.query(lat, lon, hhmm, sc, baseline=base, ref=ref, off=off, tagged=tagged)
        out[key] = {"body": _sha(body), "meta": _meta(meta)}
        if tagged:
            continue
        m = np.frombuffer(body[: len(e.pop)], np.uint8)  # the network's own minutes come first
        reached = np.flatnonzero((m > 0) & (m <= live.MAX_MINUTES))
        for cell in reached[np.linspace(0, len(reached) - 1, ROUTES_PER_QUERY).astype(int)] if len(reached) else []:
            r = e.route(sc, lat, lon, hhmm, int(cell), off)
            out[f"route {pt} {hhmm} {sc} off={','.join(off)} cell={cell}"] = _sha(json.dumps(r, sort_keys=True).encode())
    for pt, hhmm, sc, off, tagged in FINE:
        lat, lon = POINTS[pt]
        body, meta = e.fine(sc, lat, lon, hhmm, _tiles(lat, lon), off, tagged)
        out[f"fine {pt} {hhmm} {sc} off={','.join(off)} tagged={int(tagged)}"] = {"body": _sha(body), "meta": _meta(meta)}
    return out


def layers_part() -> dict:
    from idf_transit import bundle, live, static_site, webmap

    ids = [i for i in ("current", "gpe2031", "current-stepfree") if bundle.exists(i)]
    out = {}
    with tempfile.TemporaryDirectory() as tmp:
        raster = static_site._layers(Path(tmp), ids)
        for f in sorted(Path(tmp).rglob("*")):
            if f.is_file():
                data, name = f.read_bytes(), str(f.relative_to(tmp))
                if f.suffix == ".brotli":  # decoded: the golden is of the content, not of its compression
                    import brotli

                    data, name = brotli.decompress(data), name.removesuffix(".brotli")
                out[f"layer {name}"] = _sha(data)
    payload = webmap.build_payload(live=True)
    payload["live"] = {"width": raster["width"], "height": raster["height"], "corners": raster["corners"],
                       "lattice": raster["lattice"], "n_cells": raster["n_cells"], "max_minutes": live.MAX_MINUTES,
                       "day": "2026-12-08", "totals": {"pop": 1.0, "jobs": 1.0}}
    out["page"] = _sha(webmap.render_html(payload).encode())
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("action", choices=("record", "check"))
    ap.add_argument("--part", choices=("engine", "layers", "all"), default="all")
    a = ap.parse_args(argv)
    parts = ("engine", "layers") if a.part == "all" else (a.part,)
    now = {p: (engine_part() if p == "engine" else layers_part()) for p in parts}
    if a.action == "record":
        old = json.loads(REF.read_text()) if REF.exists() else {}
        REF.parent.mkdir(parents=True, exist_ok=True)
        REF.write_text(json.dumps(old | now, indent=1, sort_keys=True) + "\n")
        print(f"recorded {sum(map(len, now.values()))} answers in {REF.relative_to(ROOT)}")
        return 0
    ref = json.loads(REF.read_text())
    bad = 0
    for p in parts:
        for k in sorted(set(ref[p]) | set(now[p])):
            if ref[p].get(k) != now[p].get(k):
                bad += 1
                print(f"DIFFERS  {p}: {k}")
        print(f"{p}: {len(now[p]) - sum(1 for k in now[p] if ref[p].get(k) != now[p][k])}/{len(ref[p])} identical")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
