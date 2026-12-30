"""Stock R5 against our engine on Île-de-France itself, drawn pairs, for as long as it is left running (ticket #94, on the Mac mini).

    python scripts/parity_region.py run KEEP --until 2026-12-29T00:00 [--threads 6]   # low priority, gives the machine back when asked
    python scripts/parity_region.py again KEEP NETWORK CHUNK [CASE]                   # the same pairs again, from their numbers alone
    python scripts/parity_region.py show KEEP

R5 fits in 8 GB because its walking tables (some 5 GB) are read in one place only, one stop at a time (EgressCostTable): the list
we hand it asks R5's own ``buildOneDistanceTable`` for a stop when it is read, and keeps nothing. No code of R5 is changed.
The two sides share the inputs (streets, feed), the points and the request, nothing else: R5 builds its network, ours is
built by the engine from the same files.

"Out of reach" on both sides says little (nine pairs in ten), and a median in whole minutes hides most of what the search found. So
the search is compared too, before any rounding: the second of arrival at each stop, for each minute of departure ("seconds", those
reached only). Routes are not compared: the search keeps none, those the site shows come from a pass of their own (ticket #83).

A pair is an origin, one of the 304,239 cells, and settings. A chunk is CASES origins that share a day, modes, walking speed and
limit, and differ in the rest. Its network and number draw it again to the last digit (``draw``), so nothing is kept of it. In KEEP:

    chunks.jsonl          a line per chunk: network, number, fingerprint, isochrones, pairs, how many reached, "seconds", "pass" or "FAIL"
    failures.jsonl        a line per isochrone that differs: fingerprint, network, chunk, case, origin, settings, and the pairs
                          (cell, percentile, R5's minutes, ours) and arrivals at the stops (departure, stop, R5's seconds, ours),
                          the first PAIRS of each, the others counted
    builds/FINGERPRINT/   what the two binaries are: digests of the engine, R5's jar, Java, the inputs and this script, the
                          commit, and the files the engine is built from again (lock files, toolchain)
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TURNS = ("current", "gpe2031", "current", "gpe2029", "current", "gpe2027")  # a JVM each, one after the other
TURN = 75 * 60  # s
CASES, SEED, PAIRS, MOST = 32, 20261227, 200, 200
HEAP = "3G"
ROOM = 60e9  # bytes left on the disk, at least
LOCK = Path.home() / "Dev/idf_tests/lock"  # held by the other tests
CELLS = 304_239
MODES = ("RAIL", "SUBWAY", "TRAM", "BUS", "FUNICULAR", "GONDOLA")
BUILD_FILES = ("rust/idf_raptor/Cargo.toml", "rust/idf_raptor/Cargo.lock", "rust/idf_raptor/rust-toolchain.toml",
               "rust/idf_raptor/pyproject.toml", "pyproject.toml", "uv.lock")


def now() -> str:
    return f"{dt.datetime.now():%Y-%m-%d %H:%M:%S}"


# What is compared


def draw(network: str, chunk: int, w: dict) -> list[dict]:
    """A chunk's requests. ``w``: the cells' centres, their residents and jobs, the stops, the feed's days (``world``)."""
    import numpy as np

    rng = np.random.default_rng([SEED, sorted(set(TURNS)).index(network), chunk])
    pick = lambda *xs: xs[int(rng.integers(len(xs)))]  # noqa: E731
    modes = ["TRANSIT"] if rng.random() < 0.7 else [m for m in MODES if rng.random() < 0.5] or [pick(*MODES[:4])]
    shared = dict(date=w["usual"] if rng.random() < 0.4 else pick(*w["days"]), modes=modes,
                  speed_kmh=4.8 if rng.random() < 0.4 else round(float(rng.uniform(2.5, 8)), 2),
                  max_walk_min=30 if rng.random() < 0.4 else int(rng.integers(1, 61)) if rng.random() < 0.5 else int(rng.integers(10, 61)))
    out = []
    for _ in range(CASES):
        r = rng.random()
        if r < 0.15:  # at a stop
            lat, lon = (float(x) for x in w["stops"][int(rng.integers(len(w["stops"])))])
        else:  # anywhere in a cell: one drawn by its residents and jobs, or any
            c = int(np.searchsorted(w["people"], rng.random())) if r < 0.75 else int(rng.integers(len(w["cells"])))
            lat, lon = w["cells"][c] + rng.uniform(-1, 1, 2) * (0.0009, 0.00137)  # 100 m each way
        out.append(shared | dict(
            lat=round(float(lat), 7), lon=round(float(lon), 7),
            time_s=8 * 3600 if rng.random() < 0.2 else (int(rng.integers(6 * 60, 22 * 60)) if rng.random() < 0.75 else int(rng.integers(0, 24 * 60))) * 60
            + (int(rng.integers(60)) if rng.random() < 0.3 else 0),
            window_min=60 if rng.random() < 0.5 else pick(1, 5, 15, 30, 90, 120, int(rng.integers(2, 121))),
            max_trip_min=pick(60, 90, 120, 120, 180, int(rng.integers(10, 241))),
            max_rides=8 if rng.random() < 0.5 else int(rng.integers(1, 13)),
            percentiles=[50] if rng.random() < 0.6 else sorted(int(p) for p in rng.choice(np.arange(1, 100), int(rng.integers(1, 6)), replace=False))))
    return out


class Sides:
    """Both engines on one network, in this process."""

    def __init__(self, network: str):
        os.environ.update(IDF_SCENARIO=network, IDF_CELLS="centre", IDF_DEVICE="cpu", IDF_JVM_MEMORY=HEAP)
        import idf_raptor
        import numpy as np

        from idf_transit import config, engine, fine, netbuild, parity, r5_export, r5_network, r5_reference
        from idf_transit.bundle import LINK_RADIUS_M
        from idf_transit.census import load_grid
        from idf_transit.isochrones import grid_destinations
        from idf_transit.network import feed_file, representative_weekday, trips_per_day

        config.r5_board_wait().__enter__()  # R5's 60 s, for the life of the process
        self.np, self.engine, self.r5_export, self.r5_reference, self.r5_network = np, engine, r5_export, r5_reference, r5_network
        # ours, before Java takes its memory
        self.st = st = netbuild.streets(network)
        self.vertex_fixed, self.stop_vertex, self.stop, self.s = (st["fixed_lats"], st["fixed_lons"]), st["stop_vertex"], st["stop"], {}
        self.snapper = idf_raptor.Snapper(st["fixed_lats"], st["fixed_lons"], st["from"], st["to"], st["lengths_mm"], st["flags"],
                                          st["geom_offsets"], st["geom"])
        self.walk = idf_raptor.WalkGraph(st["from"], st["to"], st["lengths_mm"], st["flags"], len(st["fixed_lats"]))
        at = grid_destinations().geometry
        lat, lon = at.y.to_numpy(np.float64), at.x.to_numpy(np.float64)
        edges, d0, d1, dte = netbuild.linkage(self.snapper, lat, lon)
        link = np.stack([edges, *netbuild._ends(edges, st["from"], st["to"]), d0, d1, dte], axis=1)
        self.table = fine.egress_table(self, lat, lon, link)
        self.tt = netbuild.timetable(Path(feed_file(network)))
        self.route_modes = np.array([parity.transit_mode(t) for t in self.tt.routes()["route_type"]])[self.tt.patterns()["pattern_route"]]

        def day(task, service_days="r5"):
            with parity._r5_model():
                a = netbuild.transit(network, int(f"{self.asked['date']:%Y%m%d}"))
            if self.asked["modes"] != ["TRANSIT"]:
                a["running"] = a["running"] & np.isin(self.route_modes, self.asked["modes"])
            return a

        engine._WALK.update(graph=self.walk, stop_vertex=self.stop_vertex, stop=self.stop)
        engine._egress_arrays_cached = lambda pointset, r5=False: self.table
        r5_export.find_split = lambda la, lo: self.snapper.find_split(float(la), float(lo), LINK_RADIUS_M)
        r5_export.export_arrays = day
        # R5
        r5_network.build_distance_tables = self._tables_on_demand
        self.tn = r5_network.load_network()._transport_network
        self.points = r5_export.grid_pointset()
        engine.export_egress(self.points)
        r5_network.ensure_distance_tables()
        g, days = load_grid(), trips_per_day(Path(feed_file(network)))
        people = (g["pop"] + g["jobs"]).to_numpy(np.float64).cumsum()
        self.world = dict(cells=np.stack([lat, lon], axis=1), people=people / people[-1], stops=np.stack(self.tt.stop_coordinates(), axis=1),
                          usual=representative_weekday(), days=[d.date() for d in days[days > 0].index])

    @staticmethod
    def _tables_on_demand(tn, batch: int = 0) -> None:
        import jpype

        tl = tn.transitLayer
        n = int(tl.getStopCount())
        tl.stopToVertexDistanceTables = jpype.JProxy("java.util.List", dict=dict(get=lambda i: tl.buildOneDistanceTable(int(i)), size=lambda: n))

    def ask(self, q: dict):
        """R5's minutes and ours, (percentiles, cells) each, 2**31 - 1 when out of reach."""
        task = self.r5_export.request(
            (q["lat"], q["lon"]), dt.datetime.combine(q["date"], dt.time()) + dt.timedelta(seconds=q["time_s"]), modes=(*q["modes"], "WALK"),
            departure_time_window=dt.timedelta(minutes=q["window_min"]), max_time=dt.timedelta(minutes=q["max_trip_min"]),
            max_time_walking=dt.timedelta(minutes=q["max_walk_min"]), speed_walking=q["speed_kmh"], max_public_transport_rides=q["max_rides"],
            percentiles=tuple(q["percentiles"]))
        return task, self.r5_reference.travel_times_minutes_r5(task, self.points), self.engine.travel_times_minutes(task, self.points)

    def search(self, task):
        """The walk to the stops (stop, seconds), then the seconds at each stop (departures, stops), R5's and ours, each from its own walk."""
        np, none = self.np, (self.np.empty((2, 0), self.np.int32), self.np.empty((0, 0), self.np.int32))
        out = []
        for walk, route in ((self.r5_reference.access_r5, self.r5_reference.route_r5),
                            (self.engine.access, lambda t, a: self.engine.route(self.engine.export_transit(t), t, a))):
            acc = walk(task)
            if acc is None or not len(acc.stops):
                out.append(none)
                continue
            order = np.argsort(acc.stops)
            out.append((np.stack([acc.stops[order], acc.seconds[order]]).astype(np.int32), route(task, acc)))
        return out

    def begin(self, q: dict) -> None:
        """A chunk's day, modes, speed and walking limit: what ours keeps from one request to the next."""
        self.asked = q
        self.engine._TRANSIT.clear()
        self.engine._PRUNED.clear()

    def build_differs(self) -> list[str]:
        """The two networks beside each other, once: streets, stops, lines, changes on foot, and every walk from a stop to a cell."""
        from idf_transit import netbuild
        from idf_transit.parity import network_arrays

        np, out, r5, pats, tl = self.np, [], network_arrays(self.tn), self.tt.patterns(), self.tn.transitLayer

        off, moves = netbuild.transfers(os.environ["IDF_SCENARIO"])
        ours = {k: self.st[k] for k in ("from", "to", "lengths_mm", "flags", "fixed_lats", "fixed_lons", "geom_offsets", "geom")}
        ours |= {k: pats[k] for k in ("pattern_offsets", "pattern_stops", "stop_pattern_offsets", "stop_patterns", "pickup", "dropoff")}
        ours |= {"stop_ids": np.array(self.tt.stop_ids), "transfer_offsets": off, "transfers": moves}
        for k, a in ours.items():
            if not np.array_equal(np.asarray(a), r5[k]):
                out.append(k)
        del r5
        from com.conveyal.r5.profile import StreetMode

        linked = self.tn.linkageCache.getLinkage(self.points, self.tn.streetLayer, StreetMode.WALK)
        table, t = linked.getEgressCostTable(), self.table
        table.destructivelyTransposeForPropagationAsNeeded()
        for k, name in ((0, "edges"), (3, "distances0_mm"), (4, "distances1_mm"), (5, "distancesToEdge_mm")):
            if not np.array_equal(np.asarray(getattr(linked, name), np.int32), t["link"][k]):
                out.append(f"cells linked: {name}")
        bad = 0
        for i in range(len(t["offsets"]) - 1):
            m, a = table.getCostTableForPoint(i), slice(t["offsets"][i], t["offsets"][i + 1])
            if m is None:
                bad += a.stop > a.start
                continue
            s, c, o = np.asarray(m.keys(), np.int32), np.asarray(m.values(), np.int32), np.argsort(t["stops"][a])
            p = np.argsort(s)
            bad += not (np.array_equal(s[p], t["stops"][a][o]) and np.array_equal(c[p], t["costs"][a][o]))
        if bad:
            out.append(f"walks from the stops: {bad} cells")
        self.walks = len(t["stops"])
        return out


def plain(q: dict) -> dict:
    return q | {"date": str(q["date"])}


# What it is compared with


def sha(p: Path) -> str:
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def fingerprint(network: str, keep: Path) -> str:
    """Everything the minutes come from, digested. The first time, what it takes to have the binaries again is put in builds/."""
    import importlib.metadata as im
    import platform

    import idf_raptor

    from idf_transit.config import SCENARIO  # noqa: F401 (the network's own feed)
    from idf_transit.network import R5PY_CACHE, feed_file, osm_path
    from idf_transit.r5_network import r5_osm

    git = lambda *a: subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True).stdout.strip()  # noqa: E731
    so, jar = next(Path(idf_raptor.__file__).parent.glob("*.so")), next(R5PY_CACHE.glob("r5-*.jar"))
    java = dict(x.split("=", 1) for x in (Path(os.environ["JAVA_HOME"]) / "release").read_text().splitlines() if "=" in x)
    rust = sorted(p for p in (ROOT / "rust/idf_raptor").rglob("*") if p.is_file() and "target" not in p.parts)
    what = {
        "network": network, "commit": (ROOT / "COMMIT").read_text().strip() if (ROOT / "COMMIT").exists() else git("describe", "--always", "--dirty"),
        "engine": sha(so), "engine_source": hashlib.sha256("".join(f"{sha(p)}  {p.relative_to(ROOT)}\n" for p in rust).encode()).hexdigest(),
        "engine_built_with": "maturin build --release --locked (the toolchain in rust-toolchain.toml)",
        "r5": jar.name, "r5_sha256": sha(jar), "java": f"{java.get('IMPLEMENTOR', '')} {java['JAVA_VERSION']}".replace('"', "").strip(), "heap": HEAP,
        "streets": sha(Path(osm_path())), "streets_for_r5": sha(Path(r5_osm(osm_path()))), "feed": sha(Path(feed_file(network))),
        "grid": sha(ROOT / "data/processed/grid_200m_idf.parquet"), "script": sha(Path(__file__)), "python": platform.python_version(),
        **{m: im.version(m) for m in ("numpy", "r5py", "jpype1")}, "machine": f"{platform.machine()} {platform.mac_ver()[0]}"}
    text = json.dumps(what, indent=1) + "\n"
    fp = hashlib.sha256(text.encode()).hexdigest()[:12]
    folder = keep / "builds" / fp
    if not folder.exists():
        folder.mkdir(parents=True)
        (folder / "build.json").write_text(text)
        for f in (*BUILD_FILES, str(Path(__file__).relative_to(ROOT))):
            if (ROOT / f).exists():
                (folder / f.replace("/", "__")).write_bytes((ROOT / f).read_bytes())
    return fp


# One JVM


def write(path: Path, line: dict) -> None:
    with path.open("a") as f:
        f.write(json.dumps(line, separators=(",", ":")) + "\n")


def lines(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text().splitlines() if x.endswith("}")] if path.exists() else []


def compare(sides: Sides, q: dict) -> dict:
    """How much was reached on R5's side, and what differs: minutes at the cells, seconds at the stops."""
    np, far = sides.np, 2**31 - 1
    task, r5, ours = sides.ask(q)
    (walk5, at5), (walk, at) = sides.search(task)
    out = {"reached": int((r5[0] < far).sum()), "seconds": int((at5 < far).sum()), "wrong": {}}
    val = lambda x: None if x == far else int(x)  # noqa: E731
    for what, a, b, name in (("minutes", r5, ours, lambda p, c: (int(c), q["percentiles"][p])), ("walk to the stops", walk5, walk, lambda k, i: (int(k), int(i))),
                             ("seconds at the stops", at5, at, lambda m, i: (int(m), int(i)))):
        if a.shape != b.shape:
            out["wrong"][what] = {"differ": -1, "shapes": [a.shape, b.shape]}
        elif a.tobytes() != b.tobytes():
            d = np.argwhere(a != b)
            out["wrong"][what] = {"differ": len(d), "first": [[*name(i, j), val(a[i, j]), val(b[i, j])] for i, j in d[:PAIRS]]}
    return out


def work(keep: Path, network: str, threads: int, seconds: float, chunks: int | None) -> int:
    from concurrent.futures import ThreadPoolExecutor

    t0 = time.monotonic()
    sides = Sides(network)
    fp = fingerprint(network, keep)
    done = [r for r in lines(keep / "chunks.jsonl") if r["network"] == network]
    print(now(), network, fp, f"ready in {time.monotonic() - t0:.0f} s", flush=True)
    if not chunks and not any(r["chunk"] == "build" and r["build"] == fp for r in done):  # not in a trial: it takes 3 min
        t = time.monotonic()
        differs = sides.build_differs()
        write(keep / "chunks.jsonl", {"network": network, "chunk": "build", "build": fp, "walks": sides.walks, "s": round(time.monotonic() - t),
                                      "result": "FAIL" if differs else "pass"})
        if differs:
            write(keep / "failures.jsonl", {"build": fp, "network": network, "chunk": "build", "differs": differs})
        print(now(), network, "networks beside each other:", differs or "pass", flush=True)
    n = max([r["chunk"] for r in done if r["chunk"] != "build"], default=-1) + 1
    last = n + chunks if chunks else None
    with ThreadPoolExecutor(threads) as pool:
        while time.monotonic() - t0 < seconds and (last is None or n < last):
            if len(lines(keep / "failures.jsonl")) >= MOST:
                print(now(), "too many failures: something is wrong everywhere", flush=True)
                return 3
            t, qs = time.monotonic(), draw(network, n, sides.world)
            sides.begin(qs[0])
            got = [compare(sides, qs[0]), *pool.map(lambda q: compare(sides, q), qs[1:])]  # the first alone: it prepares the day
            for k, (q, g) in enumerate(zip(qs, got)):
                if g["wrong"]:
                    same = compare(sides, q)["wrong"] == g["wrong"]
                    write(keep / "failures.jsonl", {"build": fp, "network": network, "chunk": n, "case": k, **plain(q),
                                                    "again": "the same" if same else "not the same", **g["wrong"]})
            wrong = sum(1 for g in got if g["wrong"])
            write(keep / "chunks.jsonl", {"network": network, "chunk": n, "build": fp, "isochrones": len(qs), "pairs": len(qs) * CELLS,
                                          "reached": sum(g["reached"] for g in got), "seconds": sum(g["seconds"] for g in got), "s": round(time.monotonic() - t), "result": f"FAIL {wrong}" if wrong else "pass"})
            n += 1
    return 0


# The machine's other work first


def busy() -> str | None:
    t = dt.datetime.now().time()
    if dt.time(2, 57) <= t < dt.time(3, 3):
        return "the night's rebuild is about to start"
    for what in ("mini_rebuild", "mini_tablet", "mini_test"):
        if subprocess.run(["pgrep", "-f", rf"^[^ ]*bash [^ ]*{what}\.sh here"], capture_output=True).returncode == 0:
            return what
    if subprocess.run(["pgrep", "-f", r"^[^ ]*python[^ ]* scripts/parity_loop\.py run"], capture_output=True).returncode == 0:
        return "parity_loop"
    if LOCK.exists() and subprocess.run(["lockf", "-s", "-k", "-t", "0", str(LOCK), "true"], capture_output=True).returncode:
        return "another test"
    if shutil.disk_usage(ROOT).free < ROOM:
        return "disk space"
    return None


def pressed() -> bool:
    level = subprocess.run(["sysctl", "-n", "kern.memorystatus_vm_pressure_level"], capture_output=True, text=True).stdout.strip()
    return level.isdigit() and int(level) > 1


def run(keep: Path, until: dt.datetime, threads: int) -> int:
    keep.mkdir(parents=True, exist_ok=True)
    os.nice(19 - os.nice(0))
    stop, child, log, said, turn = threading.Event(), None, keep.parent / "run.log", None, len(lines(keep / "chunks.jsonl")) and 1

    def say(*a):
        with log.open("a") as f:
            print(now(), *a, file=f)

    def end(p):
        os.killpg(p.pid, signal.SIGKILL)  # what is under way is drawn again from its number
        p.wait()

    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    say("started, until", until, "with", threads, "threads")
    short, tight, began = 0, 0, 0.0
    while not stop.is_set() and dt.datetime.now() < until:
        why = "asked to pause" if (keep.parent / "pause").exists() else busy()
        tight = tight + 1 if pressed() else 0
        why = why or ("memory" if tight >= 6 else None)
        if why:
            if child:
                end(child)
                child, turn = None, turn + (time.monotonic() - began > TURN / 2)  # cut short: the same network again
            if why != said:
                say("waiting:", why)
            said = why
            stop.wait(60 if why == "memory" else 10)
            continue
        if child is None:
            network, said, began = TURNS[turn % len(TURNS)], None, time.monotonic()
            say("turn:", network)
            if ROOT.parent == keep.parent:  # the runner's own copy: the feeds R5 has read, 760 MB each, are of no use once its networks are built
                shutil.rmtree(ROOT / "data/cache/gtfs_feeds", ignore_errors=True)
            out = (keep.parent / "work.log").open("w")  # the last turn's only
            child = subprocess.Popen([sys.executable, __file__, "work", str(keep), network, "--threads", str(threads), "--seconds", str(TURN)],
                                     stdout=out, stderr=out, start_new_session=True)
        elif child.poll() is not None:
            code, child, turn = child.returncode, None, turn + 1
            say("ended:", code)
            short = short + 1 if code or time.monotonic() - began < 60 else 0
            if code == 3 or short >= 5:
                say("stopped: it fails each time, see work.log")
                return 1
        stop.wait(10)
    if child:
        end(child)
    say("finished")
    return 0


def show(keep: Path) -> None:
    rows, bad = lines(keep / "chunks.jsonl"), lines(keep / "failures.jsonl")
    for key in dict.fromkeys((r["network"], r["build"]) for r in rows):
        mine = [r for r in rows if (r["network"], r["build"]) == key]
        c, b = [r for r in mine if r["chunk"] != "build"], [r for r in mine if r["chunk"] == "build"]
        iso, s = sum(r["isochrones"] for r in c), sum(r["s"] for r in c)
        print(f"{key[0]:8s} {key[1]}  networks compared: {b[0]['result'] if b else 'not yet'} | {len(c)} chunks, {iso:,} isochrones, {sum(r['pairs'] for r in c):,} pairs, "
              f"{sum(r['reached'] for r in c):,} reached, {sum(r.get('seconds', 0) for r in c):,} seconds at the stops, {sum(r['result'] != 'pass' for r in c)} chunks failed" + (f", {iso / s * 3600:,.0f} isochrones an hour" if s else ""))
    print(f"total {sum(r.get('reached', 0) for r in rows):,} minutes and {sum(r.get('seconds', 0) for r in rows):,} seconds reached, of {sum(r.get('pairs', 0) for r in rows):,} pairs, {len(bad)} failures written, {sum(f.stat().st_size for f in keep.rglob('*') if f.is_file()):,} bytes kept")


def again(keep: Path, network: str, chunk: int, case: int | None) -> int:
    sides, wrong = Sides(network), 0
    print("fingerprint now:", fingerprint(network, keep))
    qs = draw(network, chunk, sides.world)
    sides.begin(qs[0])
    for k, q in enumerate(qs):
        if case in (None, k):
            g = compare(sides, q)
            wrong += bool(g["wrong"])
            print(k, json.dumps(plain(q)), f"{g['reached']} cells reached, {g['seconds']} seconds at the stops,",
                  json.dumps(g["wrong"])[:600] if g["wrong"] else "identical", flush=True)
    return int(wrong > 0)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="do", required=True)
    for name in ("run", "work", "again", "show"):
        p = sub.add_parser(name)
        p.add_argument("keep", type=Path)
        if name in ("work", "again"):
            p.add_argument("network", choices=sorted(set(TURNS)))
        if name in ("run", "work"):
            p.add_argument("--threads", type=int, default=6)
        if name == "run":
            p.add_argument("--until", type=dt.datetime.fromisoformat, required=True)
        if name == "work":
            p.add_argument("--seconds", type=float, default=TURN)
            p.add_argument("--chunks", type=int, help="a trial: this many, and the networks not compared")
        if name == "again":
            p.add_argument("chunk", type=int)
            p.add_argument("case", type=int, nargs="?")
    a = ap.parse_args()
    a.keep = a.keep.resolve()
    if a.do == "run":
        return run(a.keep, a.until, a.threads)
    if a.do == "work":
        return work(a.keep, a.network, a.threads, a.seconds, a.chunks)
    if a.do == "again":
        return again(a.keep, a.network, a.chunk, a.case)
    show(a.keep)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
