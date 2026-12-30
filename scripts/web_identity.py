"""The web version's engine against the live map's: same minutes, same routes.

    uv run idf-transit web --exact --out outputs/web-exact   # unrounded: the published export rounds
    uv run python scripts/web_identity.py [--site outputs/web-exact] [--n 200] [--seed 0] [--timed | --rider]
                                          [--fine-every 5]
    # the optional delays module only (off by default since 2026-12-23, not among the checks after an engine change):
    uv run idf-transit --delays web --exact --out outputs/web-exact-delays
    uv run python scripts/web_identity.py --real   # its --site: outputs/web-exact-delays

Draws ``n`` queries over the exported networks (origins at populated cells,
jittered, plus fixed awkward ones; departures by day and night; some modes
taken out), runs them natively (``Bundle.travel_times`` and ``route_to``, the
live server's path) and in WebAssembly (scripts/web_identity.mjs, Node), and
compares byte for byte. Routes: a few reached cells per query. The tagged query
(colour by last heavy line): the web engine's minutes must equal the plain ones; its
line tags are compared with ``Bundle.travel_times_tagged``'s by line name (the two
number routes differently), reported as a share of reached cells: journeys of equal
time may differ. ``--timed``: departures timed to the timetable on both sides (Bundle.percentile, wasm.rs
net_set_percentile). ``--rider``: the timed rider on both sides (ticket #60: the live map's and the site's timed
mode, Bundle.travel_times ``rider``, wasm.rs transit_set_planner). ``--real``: the networks with their delays (ticket #65, as_run.py), the
map's departure at random. All of them with the walks all the way (ticket #88: on_foot.py, engine.js walks). The finer map (ticket #25): every
``--fine-every``-th query, two lattice tiles by the click (100 m, 50 m and 25 m in turn), the live server's minutes
(fine.tile_minutes, egress tables) against the web engine's (wasm.rs fine_minutes, engine.js fineMinutes); with
``--rider`` the timed rider's, trip counts and minutes by rank too (engine.fineKeep's inputs); not with ``--timed``
(the server's timed finer map is the rider's). Records results/web/identity.json
(identity_timed.json, identity_rider.json, identity_real.json). Needs an ``--exact`` export and Node
(on the published, rounded one, differences are expected: static_site.ROUNDED).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
FIXED = [  # (lat, lon, why)
    (48.862041, 2.346202, "Châtelet (the live map's warm-up)"),
    (48.8443, 2.3744, "Gare de Lyon: entrances and pathways"),
    (48.6, 1.75, "rural south-west"),
    (49.2, 2.6, "north edge"),
    (48.8335, 2.4300, "Bois de Vincennes"),
    (48.0, 2.0, "outside the region: not linked"),
]
DEPARTURES = ["08:00", "13:30", "18:00", "01:00", "06:15"]
OFFS = [[], [], [], ["bus"], ["metro", "rer"], ["tram", "transilien"]]


def _manifest(site: Path, sc: str) -> dict:
    p = site / "net" / sc / "manifest.json"
    return json.loads(p.read_text()) if p.exists() else {}


def queries(site: Path, n: int, seed: int) -> list[dict]:
    from idf_transit.census import load_grid

    rng = np.random.default_rng(seed)
    ids = [p.name for p in sorted((site / "net").iterdir()) if "member" in _manifest(site, p.name)]
    grid = load_grid()
    pop = grid["pop"].to_numpy(float)
    c = grid.geometry.centroid.to_crs("EPSG:4326")
    cells = rng.choice(len(grid), size=n, p=pop / pop.sum())
    out = []
    for i in range(n):
        if i < len(FIXED):
            lat, lon, _ = FIXED[i]
        else:
            k = cells[i]
            lat, lon = c.y.iloc[k] + rng.uniform(-8e-4, 8e-4), c.x.iloc[k] + rng.uniform(-1.2e-3, 1.2e-3)
        out.append({"scenario": ids[i % len(ids)], "lat": round(float(lat), 6), "lon": round(float(lon), 6),
                    "dep": DEPARTURES[i % len(DEPARTURES)], "off": sorted(OFFS[i % len(OFFS)])})
    return sorted(out, key=lambda q: ids.index(q["scenario"]))  # one network at a time


TIMED = False  # --timed
RIDER = False  # --rider (timed too)
REAL = False  # --real


FINE_STEPS = (100, 50, 25)


def fine_tiles(qs: list[dict], every: int) -> None:
    """Every ``every``-th query gets ``fine``: two lattice tiles by its click (the click's and the next east) and a
    step."""
    from pyproj import Transformer

    from idf_transit.census import grid_index

    if not every or (TIMED and not RIDER):
        return
    _, _, x0, y0 = grid_index()
    to = Transformer.from_crs(4326, 3035, always_xy=True)
    for i, q in enumerate(qs):
        if i % every:
            continue
        x, y = to.transform(q["lon"], q["lat"])
        tx, ty = int((x - x0) // 2000), int((y - y0) // 2000)
        q["fine"] = {"tiles": [[tx, ty], [tx + 1, ty]], "step": FINE_STEPS[(i // every) % len(FINE_STEPS)]}


def native_fine(b, q: dict, dep) -> np.ndarray:
    """The live server's finer map for ``q["fine"]`` (LiveEngine.fine's path): minute bytes, tiles one after the
    other; the timed rider's followed by the trip counts and the minutes by rank 1.. (wasm.rs fine_run's layout)."""
    import idf_raptor

    from idf_transit import fine, on_foot

    f = q["fine"]
    tiles = [tuple(t) for t in f["tiles"]]
    if not hasattr(b, "_identity_fine"):
        b._identity_fine = fine.FineTiles(b)
    egs = b._identity_fine.egress(tiles, f["step"])
    n = fine.tile_size(f["step"]) ** 2
    counts: list | None = [] if RIDER else None
    mins = fine.tile_minutes(b, egs, q["lat"], q["lon"], dep, tuple(q["off"]), n=n, timed=RIDER, counts=counts)[0]
    ranks = [np.require(a, np.uint8, ["C", "W"]) for _, a in counts] if RIDER else [None] * len(mins)
    m = np.concatenate([on_foot.tile(b, e, fine.tile_points(*t, f["step"]), q["lat"], q["lon"],
                                     idf_raptor.minute_bytes(np.ascontiguousarray(x, np.int32)), None, a)
                        for t, e, x, a in zip(tiles, egs, mins, ranks)])
    if not RIDER:
        return m
    return np.concatenate([m, np.concatenate([c for c, _ in counts]), np.concatenate([a[1:] for a in ranks], axis=1).ravel()])


def native(qs: list[dict], n_routes: int, seed: int):
    import idf_raptor

    from idf_transit import as_run, bundle, on_foot
    from idf_transit.census import load_grid
    from idf_transit.raster import MAX_MINUTES, UNREACHED_BYTE

    rng = np.random.default_rng(seed + 1)
    grid = load_grid()
    pop, jobs = grid["pop"].to_numpy(float), grid["jobs"].to_numpy(float)
    bundles, mins, routes, ms, tags, answers, fines = {}, [], [], [], [], [], []
    for q in qs:
        if q["scenario"] not in bundles:
            bundles[q["scenario"]] = b = as_run.bundle(bundle.load(q["scenario"])) if REAL else bundle.load(q["scenario"])
            b._use_gpu = lambda: False  # the CPU path (the GPU's is byte-identical to it, tests/test_engine*)
        b = bundles[q["scenario"]]
        t = dt.time.fromisoformat(q["dep"])
        dep = bundle.departure(b.day, q["dep"])
        q["day"], q["secs"] = f"{dep:%Y%m%d}", t.hour * 3600 + t.minute * 60
        t0 = time.perf_counter()
        tt = b.travel_times(q["lat"], q["lon"], dep, tuple(q["off"]), TIMED, rider=RIDER)
        ms.append((time.perf_counter() - t0) * 1000)
        m = np.where(np.isnan(tt), UNREACHED_BYTE, np.minimum(tt, MAX_MINUTES)).astype(np.uint8)
        mins.append(on_foot.click(b, q["lat"], q["lon"], m))
        reached = np.flatnonzero(m < 255)
        q["cells"] = sorted(int(x) for x in rng.choice(reached, min(n_routes, len(reached)), replace=False)) \
            if len(reached) else []
        routes.append([b.route_to(q["lat"], q["lon"], dep, c, tuple(q["off"]), TIMED, rider=RIDER) for c in q["cells"]])
        if "fine" in q:
            fines.append(native_fine(b, q, dep))
        tt2, g = b.travel_times_tagged(q["lat"], q["lon"], dep, tuple(q["off"]), TIMED, rider=RIDER)
        names = b._lines()["route_name"]
        # the query layer's answer and named routes (LiveEngine.query, .route), against the page's worker's
        whole = np.full(len(tt2), np.iinfo(np.int32).max, np.int32)
        whole[~np.isnan(tt2)] = tt2[~np.isnan(tt2)].astype(np.int32)
        g = np.require(g, np.int32, ["C", "W"])
        whole = on_foot.click(b, q["lat"], q["lon"], idf_raptor.minute_bytes(whole), g)
        tags.append(_tag_names(np.where(whole == UNREACHED_BYTE, 0, g), lambda r: str(names[r])))
        _, meta, _ = idf_raptor.answer(b.lines(), whole, pop, jobs, scenario=q["scenario"],
                                       date=int(q["day"]), secs=q["secs"], off=list(q["off"]), timed=TIMED,
                                       tags=np.ascontiguousarray(g, np.int32))
        answers.append({"meta": json.loads(meta),
                        "routes": [b.route_answer(q["lat"], q["lon"], dep, c, tuple(q["off"]), TIMED, rider=RIDER)
                                   for c in q["cells"]]})
    return mins, routes, ms, tags, answers, fines


def _tag_names(tags: np.ndarray, name) -> np.ndarray:
    """Line tags as comparable strings: "walk", "feeder", or the line's name (+ "+feeder")."""
    out = np.full(len(tags), "walk", object)
    out[tags == 1] = "feeder"
    for t in np.unique(tags[tags >= 2]):
        out[tags == t] = name(int(t >> 1) - 1) + ("+feeder" if t & 1 else "")
    return out


def same_route(a: dict, w: dict, maps: dict) -> bool:
    """A native route_to dict against the engine's (engine.js Engine.route), the
    native ids mapped to the master network's."""
    dep = a.get("departure")
    if a["minutes"] != w["minutes"] or bool(a.get("walk_only")) != w["walkOnly"] or a.get("exact") != w.get("exact"):
        return False
    if dep is not None and dep != f"{w['departure'] // 3600:02d}:{w['departure'] // 60 % 60:02d}":
        return False
    P, S = maps["patterns"], maps["stops"]
    legs = [(int(P[x["pattern"]]), int(S[x["from_stop"]]), int(S[x["to_stop"]]), x["board"], x["alight"])
            for x in a["legs"]]
    return legs == [(x["pattern"], x["board"], x["alight"], x["boardTime"], x["alightTime"]) for x in w["legs"]]


def run(site: Path, n: int, seed: int = 0, n_routes: int = 4, fine_every: int = 5) -> dict:
    from idf_transit import static_site

    qs = queries(site, n, seed)
    fine_tiles(qs, fine_every)
    mins, routes, ms, ntags, nanswers, nfines = native(qs, n_routes, seed)
    with tempfile.TemporaryDirectory() as tmp:
        qp, op, rp, tp, ap, fp = (Path(tmp) / x for x in ("q.json", "out.bin", "routes.json", "tagged.bin", "answers.json",
                                                          "fine.bin"))
        qp.write_text(json.dumps(qs))
        r = subprocess.run(["node", str(ROOT / "scripts" / "web_identity.mjs"), str(site), str(qp), str(op), str(rp),
                            str(tp), str(ap), str(fp)], capture_output=True, text=True,
                           env={**__import__("os").environ, **({"TIMED": "1"} if TIMED else {}),
                                **({"RIDER": "1"} if RIDER else {}), **({"REAL": "1"} if REAL else {})})
        if r.returncode:
            raise RuntimeError(r.stderr)
        web = np.fromfile(op, np.uint8).reshape(len(qs), -1)
        wroutes = json.loads(rp.read_text())
        raw = np.fromfile(tp, np.uint8).reshape(len(qs), -1)
        wanswers = json.loads(ap.read_text())
        wfine = np.fromfile(fp, np.uint8) if fp.exists() else np.empty(0, np.uint8)
    fine_qs = [q for q in qs if "fine" in q]
    fine_bad, at = [], 0
    for q, m in zip(fine_qs, nfines):
        w = wfine[at:at + len(m)]
        at += len(m)
        if not np.array_equal(w, m):
            fine_bad.append({"query": q, "bytes_differing": int((w != m).sum()) if len(w) == len(m) else -1})
    fine_points = int(sum(len(m) for m in nfines) // (9 if RIDER else 1))
    fine_reached = int(sum((m[:len(m) // (9 if RIDER else 1)] < 255).sum() for m in nfines))
    n_cells = web.shape[1]
    wmins = raw[:, :n_cells]
    wtags = raw[:, n_cells:].copy().view("<u2")
    import brotli

    master = {sc: json.loads(brotli.decompress((site / "net" / _manifest(site, sc)["lines"]).read_bytes()))["route_name"]
              for sc in {q["scenario"] for q in qs}}
    tag_same = tag_total = 0
    for i, q in enumerate(qs):
        ok = mins[i] < 255
        w = _tag_names(wtags[i].astype(np.int64), lambda r, L=master[q["scenario"]]: str(L[r]))
        tag_same += int((w[ok] == ntags[i][ok]).sum())
        tag_total += int(ok.sum())
    tagged_bad = [i for i in range(len(qs)) if not np.array_equal(wmins[i], mins[i])]
    bad = [i for i, m in enumerate(mins) if not np.array_equal(m, web[i])]
    pairs = [(a, w) for ra, rw in zip(routes, wroutes) for a, w in zip(ra, rw)]
    maps = {sc: static_site.own_maps(site, sc) for sc in {q["scenario"] for q in qs}}
    bad_routes = [(i, j) for i, (ra, rw) in enumerate(zip(routes, wroutes)) for j, (a, w) in enumerate(zip(ra, rw))
                  if not same_route(a, w, maps[qs[i]["scenario"]])]
    # the query layer from both callers: reach curves equal, the lines named alike (the two number routes
    # differently, the browser's master network merging routes of one name, type and colour: compared as sets of
    # name, colour, mode), the named routes equal
    def named(meta):
        return sorted({(x["name"], x["color"], x["mode"]) for x in meta.get("lines", [])})

    def what(a, w):  # what differs between two answers
        out = [k for k in ("reach_pop", "reach_jobs", "departure", "off", "timed") if a["meta"][k] != w["meta"][k]]
        return out + (["lines"] if named(a["meta"]) != named(w["meta"]) else []) \
            + (["routes"] if a["routes"] != w["routes"] else [])

    answers_bad = [i for i, (a, w) in enumerate(zip(nanswers, wanswers)) if what(a, w)]
    if answers_bad:  # for a look: outputs/web_identity_answers.json
        (ROOT / "outputs" / "web_identity_answers.json").write_text(json.dumps(
            [{"query": qs[i], "differs": what(nanswers[i], wanswers[i]), "native": nanswers[i], "web": wanswers[i]}
             for i in answers_bad], indent=1))
    return {"queries": len(qs), "identical": len(qs) - len(bad), "differing": [qs[i] for i in bad][:10],
            "answers_identical": len(qs) - len(answers_bad),
            "answers_differing": [{"query": qs[i], "native": nanswers[i], "web": wanswers[i]} for i in answers_bad[:3]],
            "cells_differing": int(sum((mins[i] != web[i]).sum() for i in bad)),
            "routes": len(pairs), "routes_identical": len(pairs) - len(bad_routes),
            "routes_differing": [{"query": qs[i], "cell": qs[i]["cells"][j], "native": routes[i][j], "web": wroutes[i][j]}
                                 for i, j in bad_routes[:5]],
            "native_ms_median": float(np.median(ms)), "node_log": r.stderr.strip().splitlines(),
            "fine_queries": len(fine_qs), "fine_identical": len(fine_qs) - len(fine_bad), "fine_points": fine_points,
            "fine_reached": fine_reached, "fine_differing": fine_bad[:5],
            "tagged_minutes_identical": len(qs) - len(tagged_bad),
            "tags_same_share": round(tag_same / max(tag_total, 1), 5)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", type=Path, default=None,
                    help="the --exact export (default outputs/web-exact, with --real outputs/web-exact-delays)")
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--timed", action="store_true", help="departures timed to the timetable on both sides")
    ap.add_argument("--rider", action="store_true", help="the timed rider on both sides (ticket #60)")
    ap.add_argument("--real", action="store_true", help="the networks with their delays on both sides (ticket #65)")
    ap.add_argument("--fine-every", type=int, default=5, help="the finer map compared every n-th query (0: never)")
    a = ap.parse_args()
    global TIMED, RIDER, REAL
    TIMED, RIDER, REAL = a.timed or a.rider, a.rider, a.real
    if REAL and TIMED:
        ap.error("--real: a timed departure rides the published timetable")
    # --real compares the delays module: the export must hold the delayed timetables (made with --delays, off by
    # default): on the default export, the browser rides the published timetable and most queries differ
    a.site = a.site or ROOT / "outputs" / ("web-exact-delays" if REAL else "web-exact")
    if not a.site.exists():
        ap.error(f"{a.site}: export it first (uv run idf-transit {'--delays ' if REAL else ''}web --exact --out {a.site})")
    res = run(a.site, a.n, a.seed, fine_every=a.fine_every)
    for line in res["node_log"]:
        print("node:", line)
    print(f"isochrones identical: {res['identical']}/{res['queries']} (cells differing: {res['cells_differing']})")
    print(f"routes identical:     {res['routes_identical']}/{res['routes']}")
    print(f"native median {res['native_ms_median']:.0f} ms")
    print(f"tagged minutes identical: {res['tagged_minutes_identical']}/{res['queries']}; "
          f"line tags as native on {100 * res['tags_same_share']:.2f}% of reached cells")
    print(f"answers (reach curves, lines named, named routes) identical: {res['answers_identical']}/{res['queries']}")
    if res["fine_queries"]:
        print(f"finer maps identical: {res['fine_identical']}/{res['fine_queries']} "
              f"({res['fine_points']} points, {res['fine_reached']} reached{', with trip counts and ranks' if RIDER else ''})")
    for d in res["fine_differing"][:3]:
        print("  finer map differs:", json.dumps(d)[:400])
    for d in res["answers_differing"][:2]:
        print("  answer differs:", json.dumps(d)[:800])
    for d in res["differing"][:3]:
        print("  differs:", d)
    for d in res["routes_differing"][:3]:
        print("  route differs:", json.dumps(d)[:600])
    from idf_transit import results

    v = json.loads((a.site / "version.json").read_text())
    results.record("web/identity_rider" if a.rider else "web/identity_timed" if a.timed else "web/identity_real" if a.real else "web/identity", {k: res[k] for k in ("queries", "identical", "cells_differing", "routes",
                                                         "routes_identical", "tagged_minutes_identical",
                                                         "tags_same_share", "answers_identical", "fine_queries",
                                                         "fine_identical", "fine_points", "fine_reached")},
                   site_commit=v["commit"], networks=v["networks"], seed=a.seed)
    return 0 if res["identical"] == res["queries"] and res["routes_identical"] == res["routes"] \
        and res["tagged_minutes_identical"] == res["queries"] and res["answers_identical"] == res["queries"] \
        and res["fine_identical"] == res["fine_queries"] else 1


if __name__ == "__main__":
    sys.exit(main())
