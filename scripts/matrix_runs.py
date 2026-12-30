"""The rebuilds of the matrices, one run each: what is kept of them for good, and a matrix made again from its run's id.

The rule (the maintainer, 2026-12-29): "on old matrices, only the build scripts should be kept, no point in keeping the full
matrices and networks. Only the packed timetables, commit number for the code and scripts, should take megs, not gigs". Only
the latest matrices are kept, and each can be "rebuilt on demand from a simple run id" (2026-12-27).

    python scripts/matrix_runs.py keep                 # after a rebuild: store the run, delete the matrices it replaces
    python scripts/matrix_runs.py list
    python scripts/matrix_runs.py restore 2026-12-27-139f408 gpe2031       # the matrix again: ~8 min on the Mac mini

A run is a rebuild of the networks from one commit and one timetable file. data/runs/<id>/run.json names, for each network:

- what makes its matrix again: both days' timetables, the stations' entrances and pathways, the lines;
- the SHA-256 of every file of the network, of the matrix's rows, of its reach curves and its one-hour cities (four time
  budgets): what says that a matrix made again, or a copy, is the run's.

The files are in data/runs/files/, packed without loss, each named after its content's SHA-256: one that didn't change since an
earlier run isn't stored again. The street extract and the grid of residents and jobs are there too, once for all runs. The
stops, the times between them and the stations are in data/runs/stops.zip, one file for all runs (src/idf_transit/run_stops.py): the
files it makes byte for byte aren't stored, and the run's own code finds the empty cells near a station from it.
The streets and the cells' tables (nine tenths of a network) aren't: ``restore`` computes them from those, with the run's
own code (its commit), and checks them against the SHA-256.

``keep`` first makes each network again that way and compares it file by file. Only then are the matrices of earlier runs
deleted: a matrix no run names is never touched, only listed. The curves and cities that runs stored before 2026-12-29 go too.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

# This code's own copy, by its path: `remake` runs with the package of the run's commit, which may be from before the stop file.
_spec = importlib.util.spec_from_file_location("run_stops", Path(__file__).resolve().parents[1] / "src" / "idf_transit" / "run_stops.py")
run_stops = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(run_stops)

NETWORKS = ("current", "gpe2027", "gpe2029", "gpe2031", "current-stepfree", "gpe2027-stepfree", "gpe2029-stepfree",
            "gpe2031-stepfree")
BUDGETS = (45, 60, 75, 90)  # minutes, tab_layers.CITY_MINUTES
CITY = ("cells.csv", "runs.csv", "summary.json")
COMPUTED = ("streets", "grid")  # a network's folders made again by restore, not stored
THREADS = int(os.environ.get("IDF_WORKERS", 2))  # as settings.Runtime.workers


# --------------------------------------------------------------------------- #
# Files, packed without loss and named after their content
# --------------------------------------------------------------------------- #
def layout(name: str, raw: bytes) -> tuple[int, int]:
    """(bytes per value, where the values start) of a file: numbers pack better sorted by byte."""
    if name.endswith(".f32"):
        return 4, 0
    if name.endswith(".npy"):
        import io

        f = io.BytesIO(raw)
        version = np.lib.format.read_magic(f)
        _, _, dtype = (np.lib.format.read_array_header_1_0 if version == (1, 0) else np.lib.format.read_array_header_2_0)(f)
        width = {"U": 4}.get(dtype.kind, dtype.itemsize)
        if not dtype.hasobject and width in (2, 4, 8):
            return width, f.tell()
    return 1, 0


def pack(name: str, raw: bytes) -> bytes:
    """``raw`` packed: a line that says how, then the smallest of: as it is, deflated, its values deflated byte by byte
    (all first bytes, all second ones...), the same on each value's difference with the one before."""
    width, at = layout(name, raw)
    ways = {"none": raw, "plain": zlib.compress(raw, 6)}
    if width > 1:
        v = np.frombuffer(raw, f"<u{width}", offset=at)
        for how, x in (("bytes", v), ("steps", np.diff(v, prepend=v.dtype.type(0)))):
            ways[how] = zlib.compress(raw[:at] + x.view(np.uint8).reshape(-1, width).T.tobytes(), 6)
    how = min(ways, key=lambda k: len(ways[k]))
    return json.dumps({"how": how, "width": width, "at": at}).encode() + b"\n" + ways[how]


def unpack(packed: bytes) -> bytes:
    line, _, body = packed.partition(b"\n")
    s = json.loads(line)
    if s["how"] == "none":
        return body
    raw = zlib.decompress(body)
    if s["how"] == "plain":
        return raw
    at, width = s["at"], s["width"]
    v = np.ascontiguousarray(np.frombuffer(raw, np.uint8, offset=at).reshape(width, -1).T).view(f"<u{width}").ravel()
    if s["how"] == "steps":
        v = np.cumsum(v, dtype=v.dtype)  # wrapping sums: exact
    return raw[:at] + v.tobytes()


class Store:
    """data/runs/files/: ``put`` a file, ``get`` its bytes back from its SHA-256."""

    def __init__(self, folder: Path):
        self.folder, self.added, self._lock = Path(folder), 0, threading.Lock()

    def path(self, sha: str) -> Path:
        return self.folder / sha[:2] / sha

    def put(self, name: str, raw: bytes) -> str:
        sha = hashlib.sha256(raw).hexdigest()
        dst = self.path(sha)
        if not dst.exists():
            packed = pack(name, raw)
            if unpack(packed) != raw:
                raise RuntimeError(f"{name} doesn't come back from its packed form")
            dst.parent.mkdir(parents=True, exist_ok=True)
            part = dst.with_name(f"{sha}.{os.getpid()}-{threading.get_ident()}.part")
            part.write_bytes(packed)
            with self._lock:  # two files of one content may come together
                self.added += 0 if dst.exists() else len(packed)
                part.rename(dst)
        return sha

    def get(self, sha: str) -> bytes:
        raw = unpack(self.path(sha).read_bytes())
        if hashlib.sha256(raw).hexdigest() != sha:
            raise RuntimeError(f"{self.path(sha)}: damaged, its content isn't what its name says")
        return raw

    def put_files(self, folder: Path, names) -> dict[str, str]:
        names = sorted(names)
        with ThreadPoolExecutor(THREADS) as pool:
            return dict(zip(names, pool.map(lambda n: self.put(n, (folder / n).read_bytes()), names)))

    def write(self, files: dict[str, str], folder: Path) -> None:
        for name, sha in files.items():
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_bytes(self.get(sha))


def files_of(folder: Path) -> list[str]:
    return sorted(str(f.relative_to(folder)) for f in folder.rglob("*") if f.is_file() and f.name != ".DS_Store")


def digests(folder: Path, names=None) -> dict[str, str]:
    """The SHA-256 of a folder's files, or of those named."""
    def one(name):
        with (folder / name).open("rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest()

    names = files_of(folder) if names is None else sorted(names)
    with ThreadPoolExecutor(THREADS) as pool:
        return dict(zip(names, pool.map(one, names)))


def rows_file(matrix: Path) -> Path:
    """A matrix's rows: packed, or as they are (IDF_PACK=0)."""
    return matrix / "matrix.u8" if (matrix / "matrix.u8").exists() else matrix / "matrix.u8z"


def rows_digest(matrix: Path, n: int) -> str:
    """SHA-256 of a matrix's rows, one byte per pair, however its file is packed."""
    from idf_transit.allpairs import PACK_ROWS, PackedRows

    if matrix.suffix == ".u8":
        with matrix.open("rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest()
    rows, h = PackedRows(matrix, n), hashlib.sha256()
    with ThreadPoolExecutor(THREADS) as pool:
        blocks = range(-(-n // PACK_ROWS))
        for a in range(0, len(blocks), 4 * THREADS):  # a few blocks at a time in memory
            for block in pool.map(rows._read, blocks[a:a + 4 * THREADS]):
                h.update(np.ascontiguousarray(block))
    return h.hexdigest()


# --------------------------------------------------------------------------- #
# The runs
# --------------------------------------------------------------------------- #
def runs(folder: Path) -> list[dict]:
    """Every run kept, oldest first."""
    return sorted((json.loads(f.read_text()) for f in folder.glob("*/run.json")), key=lambda r: r["made"])


def find(folder: Path, name: str) -> dict:
    found = [r for r in runs(folder) if r["id"].startswith(name)]
    exact = [r for r in found if r["id"] == name]
    if len(exact or found) != 1:
        raise SystemExit(f"{len(found)} runs named {name}: " + (", ".join(r["id"] for r in found or runs(folder)) or "none kept yet"))
    return (exact or found)[0]


def new_id(folder: Path, day: dt.date, commit: str) -> str:
    """The day it was kept and its commit, then -2, -3... for another run of the same ones (another timetable file)."""
    first = f"{day}-{commit[:7]}"
    taken = {r["id"] for r in runs(folder)}
    return next(i for i in [first] + [f"{first}-{k}" for k in range(2, 1000)] if i not in taken)


def latest(kept: list[dict]) -> dict[str, dict]:
    """Each network as its last run has it."""
    return {n: e for r in kept for n, e in r["networks"].items()}  # the last one wins: oldest first


def stale(kept: list[dict]) -> set[str]:
    """The matrices (their folders' names) a later run replaced, network by network. One still in use for any network
    isn't there: a rebuild that changes nothing keeps its matrix."""
    return {e["matrix"]["key"] for r in kept for e in r["networks"].values()} - {e["matrix"]["key"] for e in latest(kept).values()}


def recipe(run: dict, stops: run_stops.Stops) -> set[str]:
    """The stored files that make a run again, with the stop file."""
    found = {run[k] for k in ("streets", "grid", "rail") if k in run} | {s for e in run["networks"].values() for s in (e.get("stops"), *e.get("inputs", {}).values()) if s}
    return found - stops.makes(run["id"]) - ({run["rail"]} if "rail" in run and stops.stations_of(run["id"]) is not None else set())


def stop_file(folder: Path) -> run_stops.Stops:
    return run_stops.Stops.read(folder / "stops.zip")


def near_stations(stations: list[tuple]) -> np.ndarray:
    """The empty cells near a station, by the code in use (allpairs.rail_near), from a run's stations."""
    import geopandas as gpd

    from idf_transit import allpairs, layers, scenarios

    name, lat, lon, modes = zip(*stations)
    here = gpd.GeoDataFrame({"name": name, "modes": [m.split() for m in modes]}, geometry=gpd.points_from_xy(lon, lat), crs=4326)
    new = np.array([m == "gpe" for m in modes])
    points = [{"geometry": {"coordinates": [p.x, p.y]}, "properties": {"kind": "station"}} for p in here[new].geometry]
    before = layers.load_stations, scenarios.lines_geojson
    try:
        layers.load_stations, scenarios.lines_geojson = lambda: here[~new], lambda scenario: {"features": points}
        return allpairs.rail_near.__wrapped__()
    finally:
        layers.load_stations, scenarios.lines_geojson = before


def stations_now() -> list[tuple]:
    """What allpairs.rail_near reads: the map's stations, and the Grand Paris Express's of 2031."""
    from idf_transit import layers, scenarios

    out = [(r.name_, r.geometry.y, r.geometry.x, " ".join(r.modes)) for r in layers.load_stations().rename(columns={"name": "name_"}).itertuples()]
    new = [f for f in scenarios.lines_geojson("gpe2031")["features"] if f["properties"]["kind"] == "station"]
    return out + [(f["properties"].get("name", ""), *map(float, f["geometry"]["coordinates"][1::-1]), "gpe") for f in new]


def results(run: dict) -> set[str]:
    """A run's curves and cities: stored until 2026-12-29, only named since."""
    return {s for e in run["networks"].values() for d in (e.get("curves", {}), *e.get("cities", {}).values()) for s in d.values()}


def clean(folder: Path, allpairs_dir: Path, bundles_dir: Path) -> list[str]:
    """Delete the stale matrices, the networks they were of (as a build deletes a network's earlier folder), the curves and
    cities stored with the runs, the files the stop file makes, and what ``restore`` made. A matrix no run names stays. The names
    of the matrices deleted."""
    kept, gone, stops = runs(folder), [], stop_file(folder)
    store, freed = Store(folder / "files"), 0
    known = set().union(*map(results, kept), *(recipe(r, run_stops.Stops()) for r in kept))
    useless = [f for f in map(store.path, known - set().union(*(recipe(r, stops) for r in kept))) if f.exists()]
    if useless:
        stops.check()
    for f in useless:
        freed += f.stat().st_size
        f.unlink()
    if freed:
        print(f"deleted: {freed / 1e6:.0f} MB of curves, cities, stops and changes stored with the runs")
    old = stale(kept)
    named = {e["matrix"]["key"] for r in kept for e in r["networks"].values()}
    for name in sorted({e["bundle"] for r in kept for e in r["networks"].values()} - {e["bundle"] for e in latest(kept).values()}):
        if (bundles_dir / name).exists():
            shutil.rmtree(bundles_dir / name)
            print(f"deleted: network {name}, replaced by a later run")
    for d in sorted(p for p in allpairs_dir.glob("*") if (p / "settings.json").exists()):
        if d.name in old:
            shutil.rmtree(d)
            gone.append(d.name)
            print(f"deleted: matrix {d.name}, replaced by a later run")
        elif d.name not in named:
            print(f"left alone: matrix {d.name}, in no run")
    if (folder / "restored").exists():
        shutil.rmtree(folder / "restored")
        print("deleted: the matrices restored on demand")
    return gone


def commit_of(given: str | None) -> str:
    if given:
        return given
    from idf_transit.results import _commit

    c = _commit()
    if c == "unknown" or c.endswith("-dirty"):
        raise SystemExit(f"the code's commit is {c!r}: a run is made again from its commit, so commit first (or give --commit, "
                         "the one the networks and matrices were built from)")
    return c.rsplit("-g", 1)[-1]


def engine() -> str:
    """SHA-256 of the compiled engine in use."""
    import idf_raptor

    so = next(Path(idf_raptor.__file__).parent.glob("*.so"))
    return hashlib.file_digest(so.open("rb"), "sha256").hexdigest()


def city_of(folder: Path, minutes: int, m, cells: np.ndarray, settings: dict) -> bool:
    """Whether a city is of the matrix ``m``: made from it, or from an earlier build of the network whose matrix was carried
    over to this one (scripts/carry_matrices.py). Then its cells are still all within ``minutes`` of each other, both ways."""
    import pandas as pd

    made = json.loads((folder / "summary.json").read_text())["settings"]
    if made == settings:
        return True
    if made | {"network": settings["network"]} != settings:
        return False
    c = pd.read_csv(folder / "cells.csv")
    inside = np.flatnonzero(np.isin(cells, c.cell[c.in_set & (c.kind != "empty neighbour")]))
    ok = len(inside) > 0 and int(np.asarray(m[inside])[:, inside].max()) < minutes
    print(f"{folder}: made on an earlier build of the network, its {len(inside)} cells {'are' if ok else 'are NOT'} within {minutes} min here")
    return ok


def stop_rows(folder: Path, feed: Path, day: str) -> list[tuple]:
    """A network's stops in its own order, as the stop file has them (run_stops.STOP). ``day``: its folder of the day's timetable."""
    import csv
    import io
    import zipfile

    from idf_transit import bundle, netbuild
    from idf_transit.network import feed_stop_ids

    ids, (lat, lon) = feed_stop_ids(feed), netbuild.timetable(feed).stop_coordinates()
    netbuild.timetable.cache_clear()
    with zipfile.ZipFile(feed) as z, z.open("stops.txt") as f:
        said = {r["stop_id"]: r for r in csv.DictReader(io.TextIOWrapper(f, "utf-8-sig"))}
    names = np.load(folder / "lines" / "stop_name.npy", allow_pickle=True)
    if not len(ids) == len(lat) == len(names):
        raise SystemExit(f"{folder.name}: {len(names)} stops, {len(ids)} in {feed.name}")
    modes = served(bundle, folder, day, len(ids))
    return [(i, str(n), float(a), float(o), said[i].get("parent_station") or "", said[i].get("wheelchair_boarding") or "", m)
            for i, n, a, o, m in zip(ids, names, lat, lon, modes)]


def served(bundle, folder: Path, day: str, n: int) -> list[str]:
    """The modes that serve each stop of a network on ``day``, as "metro rer"."""
    lines = {k: np.load(folder / "lines" / f"{k}.npy", allow_pickle=True) for k in ("route_type", "route_agency", "route_name", "pattern_route")}
    of, at = bundle.pattern_modes(lines), np.load(folder / day / "pattern_offsets.npy")
    modes, stop = np.repeat(of, np.diff(at)), np.load(folder / day / "pattern_stops.npy")
    out = [""] * n
    for s, m in sorted(set(zip(stop.tolist(), modes.tolist()))):
        out[s] = f"{out[s]} {m}".strip()
    return out


def network_entry(store: Store, stops: run_stops.Stops, run: str, scenario: str) -> dict:
    """What a run keeps of a network. Raises when a part is missing, or a city isn't of this matrix."""
    from idf_transit import allpairs, bundle, scenarios
    from idf_transit.network import feed_file

    folder = bundle.path_for(scenario)
    mx = allpairs.Matrix.open(scenario, delays=False)
    s = json.loads((mx.dir / "settings.json").read_text())
    if not (mx.done.all() and mx.reach_done.all() and rows_file(mx.dir).exists()):
        raise SystemExit(f"{scenario}: its matrix isn't finished")
    curves = [f.name for f in mx.dir.glob("reach*")]
    if any(not np.load(mx.dir / c).all() for c in curves if c.endswith("_done.npy")):
        raise SystemExit(f"{scenario}: some reach curves are missing")
    out = {"bundle": folder.name, "files": digests(folder)}
    cities = {}
    for minutes in BUDGETS:
        d = scenarios.onehour_dir(scenario, minutes=minutes, delays=False)
        if not (d / "summary.json").exists() or not city_of(d, minutes, mx.m, allpairs.cells(), s):
            raise SystemExit(f"{scenario}: its {minutes} min city is missing, or of another matrix")
        cities[str(minutes)] = digests(d, CITY)
    day = f"transit-{day_of(folder):%Y%m%d}"
    rows = stop_rows(folder, Path(feed_file(scenario)), day)
    made = stops.add(run, scenario, rows, *(np.load(folder / day / f"street_transfer{k}.npy") for k in ("_offsets", "s")))
    inputs = {f: d for f, d in out["files"].items() if f.split("/")[0] not in COMPUTED}
    whole = [f for f, d in inputs.items() if d not in stops.makes(run)]
    if missed := [f for f in whole if f.split("/")[-1] in made]:
        print(f"{scenario}: stored whole, the stop file doesn't make them: {', '.join(missed)}")
    store.put_files(folder, whole)
    return out | {
        "inputs": inputs, "stops": run_stops.sha(made["stops.npy"]),
        "matrix": {"key": mx.dir.name, "settings": s, "rows_sha256": rows_digest(rows_file(mx.dir), mx.n)},
        "curves": digests(mx.dir, curves), "cities": cities}


def day_of(folder: Path) -> dt.date:
    return dt.date.fromisoformat(json.loads((folder / "settings.json").read_text())["day"])


def keep(folder: Path, networks, given_commit: str | None) -> dict:
    from idf_transit import allpairs, config, network

    commit = commit_of(given_commit)
    keys = {n: allpairs.path_for(allpairs.settings(scenario=n, delays=False)).name for n in networks}
    for r in runs(folder):
        if {n: e["matrix"]["key"] for n, e in r["networks"].items()} == keys:
            print(f"{r['id']}: these matrices are already kept, nothing new")
            return r
    store = Store(folder / "files")
    feed = config.SOURCES["gtfs"].path
    record = json.loads((config.RAW / "sources.json").read_text())
    run = {"id": new_id(folder, dt.date.today(), commit), "commit": commit, "made": dt.datetime.now().isoformat(timespec="seconds"),
           "timetable": record.get("downloaded", {}).get("gtfs", {}) | {"sha256": hashlib.file_digest(feed.open("rb"), "sha256").hexdigest(),
                                                                                "feed_time": int(feed.stat().st_mtime)},
           "streets": store.put("osm.pbf", network.osm_path().read_bytes()),
           "grid": store.put("grid.parquet", config.GRID_200M.read_bytes()), "rail": run_stops.sha(run_stops.npy(allpairs.rail_near())), "engine": engine(), "networks": {}}
    stops = stop_file(folder).only({r["id"] for r in runs(folder)})
    before = (folder / "stops.zip").stat().st_size if (folder / "stops.zip").exists() else 0
    stops.add_stations(run["id"], stations_now())
    for n in networks:
        at = store.added
        run["networks"][n] = network_entry(store, stops, run["id"], n)
        print(f"{n}: stored, {(store.added - at) / 1e6:.1f} MB", flush=True)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:  # made again before anything is deleted
        draft = Path(tmp) / "draft.json"  # not a run yet
        draft.write_text(json.dumps(run))
        stops.write(Path(tmp) / "stops.zip")
        for n in networks:
            child(folder, draft, n, Path(tmp) / "data", config.ROOT, matrix=False)
            shutil.rmtree(Path(tmp) / "data")
        (Path(tmp) / "stops.zip").replace(folder / "stops.zip")
    dst = folder / run["id"]
    dst.mkdir()
    (dst / "run.json").write_text(json.dumps(run, indent=1))
    print(f"kept: run {run['id']}, {store.added / 1e6:.1f} MB more in {store.folder}, "
          f"{((folder / 'stops.zip').stat().st_size - before) / 1e6:.2f} MB in stops.zip")
    return run


# --------------------------------------------------------------------------- #
# A network and its matrix made again
# --------------------------------------------------------------------------- #
def code_of(folder: Path, commit: str, given: Path | None) -> Path:
    """The run's own code: ``given``, this one if it is of that commit, or the commit taken from git into data/runs/code/."""
    from idf_transit.config import ROOT
    from idf_transit.results import _commit

    if given:
        return given.resolve()
    if _commit().rsplit("-g", 1)[-1] == commit:
        return ROOT
    out = folder / "code" / commit
    if not out.exists():
        part = out.with_name(out.name + ".part")
        shutil.rmtree(part, ignore_errors=True)
        part.mkdir(parents=True)
        tar = subprocess.run(["git", "-C", str(ROOT), "archive", "--format=tar", commit], stdout=subprocess.PIPE)
        if tar.returncode:
            raise SystemExit(f"commit {commit} isn't in {ROOT}'s history: give the folder of its code with --code")
        subprocess.run(["tar", "xf", "-", "-C", str(part)], input=tar.stdout, check=True)
        part.rename(out)
    return out


def child(folder: Path, run_file: Path, scenario: str, data: Path, code: Path, matrix: bool) -> None:
    """``remake`` in a process of its own, with the run's code and a data folder that holds nothing else."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("IDF_") or k in ("IDF_WORKERS", "IDF_DEVICE")} | {
        "PYTHONPATH": str(code / "src"), "IDF_DATA_DIR": str(data), "IDF_SCENARIO": scenario}
    subprocess.run([sys.executable, str(Path(__file__).resolve()), "--runs", str(folder), "remake", str(run_file), scenario,
                    *(["--matrix"] if matrix else [])], env=env, check=True)


def remake(folder: Path, run: dict, stops: run_stops.Stops, scenario: str, matrix: bool) -> None:
    """The network of a run, then its matrix, in IDF_DATA_DIR, from what the run kept: the same files, the same minutes, or
    it fails. As ``netbuild.build`` and ``bundle.add_cells`` make them, the timetable file replaced by what was read from it."""
    import io

    import idf_raptor

    from idf_transit import allpairs, bundle, config, matrix_pass, netbuild, network, settings
    from idf_transit.isochrones import grid_destinations

    store, e = Store(folder / "files"), run["networks"][scenario]
    settings.activate(scenario=scenario)
    config.GRID_200M.parent.mkdir(parents=True, exist_ok=True)
    config.GRID_200M.write_bytes(store.get(run["grid"]))
    osm = config.PROCESSED / "streets.osm.pbf"
    osm.write_bytes(store.get(run["streets"]))
    s = e["matrix"]["settings"]
    network.network_file = lambda scenario=None: Path(s["network"])  # named after the timetable file, which isn't there

    out = bundle.BUNDLES / e["bundle"]
    made = {run_stops.sha(raw): raw for raw in stops.files(run["id"], scenario).values()} if stops.version(run["id"], scenario) is not None else {}
    store.write({f: d for f, d in e["inputs"].items() if d not in made}, out)
    for f, d in e["inputs"].items():
        if d in made:
            (out / f).parent.mkdir(parents=True, exist_ok=True)
            (out / f).write_bytes(made[d])
    st = json.loads((out / "settings.json").read_text())
    (out / "settings.json").write_text(json.dumps(st | {"cells": []}, indent=1))  # add_cells puts them back
    lat, lon = np.load(io.BytesIO(made.get(e["stops"]) or store.get(e["stops"])))
    b = netbuild.base_streets(osm)
    linked = idf_raptor.link_stops(b["fixed_lats"], b["fixed_lons"], b["from"], b["to"], b["lengths_mm"], b["flags"],
                                   b["geom_offsets"], b["geom"], np.ascontiguousarray(lat), np.ascontiguousarray(lon))
    del b
    netbuild.base_streets.cache_clear()
    netbuild._linked = lambda scenario: linked
    x = netbuild.streets(scenario)
    bundle._save(out / "streets", **{k: x[k] for k in netbuild.BUNDLE_STREETS})
    snapper = idf_raptor.Snapper(x["fixed_lats"], x["fixed_lons"], x["from"], x["to"], x["lengths_mm"], x["flags"],
                                 x["geom_offsets"], x["geom"])
    pts = grid_destinations()
    edges, d0, d1, dte = netbuild.linkage(snapper, pts.geometry.y.to_numpy(), pts.geometry.x.to_numpy())
    bundle._save(out / "grid", **{f"link{i}": v for i, v in enumerate((edges, *netbuild._ends(edges, x["from"], x["to"]), d0, d1, dte))})
    del x, linked, snapper, pts, netbuild._linked
    bundle.add_cells(out)
    got = digests(out)
    differ = sorted(f for f in got.keys() | e["files"].keys() if got.get(f) != e["files"].get(f))
    if differ:
        raise SystemExit(f"{scenario}: the network made again differs from the run's: {', '.join(differ)}")
    print(f"{scenario}: the network is the run's, {len(got)} files of {len(got)}", flush=True)
    stations, near = stops.stations_of(run["id"]), None
    if stations is not None:
        near = near_stations(stations)
        if "rail" in run and run_stops.sha(run_stops.npy(near)) != run["rail"]:
            raise SystemExit(f"{scenario}: {len(near)} empty cells near a station, not the run's")
        print(f"{scenario}: {len(near):,} empty cells near a station, {'as in the run' if 'rail' in run else 'the run has no list to compare'}", flush=True)
    elif "rail" in run:
        near = np.load(io.BytesIO(store.get(run["rail"])))
    if not matrix:
        return

    mx = allpairs.Matrix(dt.datetime.fromisoformat(s["departure"]), s["max_minutes"])
    if json.loads((mx.dir / "settings.json").read_text()) != s:
        raise SystemExit(f"{scenario}: this code would compute another matrix than the run's")
    # the curves of the cells outside the matrix
    extras = [allpairs.ExtraReach(mx, "neighbours", allpairs.empty_neighbours()), allpairs.ExtraReach(mx, "petite_couronne", allpairs.petite_couronne_rest())]
    if near is not None:
        extras.append(allpairs.ExtraReach(mx, "rail", near))
    if not matrix_pass.compute(mx, extras):
        mx.ensure(np.arange(mx.n), reach=True)
        for x in extras:
            x.compute()
        mx.compact()
    same, got = rows_digest(rows_file(mx.dir), mx.n) == e["matrix"]["rows_sha256"], digests(mx.dir)
    curves = [f for f, s in e["curves"].items() if got.get(f) != s and (near is not None or not f.startswith("reach_rail"))]
    if curves or not same:
        raise SystemExit(f"{scenario}: the matrix made again is NOT the run's (rows {'the same' if same else 'differ'}, curves that "
                         f"differ: {', '.join(curves) or 'none'}): {mx.dir}")
    print(f"{scenario}: the matrix is the run's, {mx.n * mx.n:,} pairs, and its curves{'' if near is not None else ', without the empty cells near a station'}: "
          f"{mx.dir}", flush=True)


def restore(folder: Path, name: str, networks, code: Path | None) -> None:
    run = find(folder, name)
    code = code_of(folder, run["commit"], code)
    if engine() != run["engine"]:
        print("the compiled engine isn't the run's file: the same minutes if its Rust code didn't change since, checked at the end")
    for n in networks or run["networks"]:
        if n not in run["networks"]:
            raise SystemExit(f"run {run['id']} has no network {n}: {', '.join(run['networks'])}")
        data = folder / "restored" / run["id"]
        for old in (data / "cache" / "bundles" / run["networks"][n]["bundle"], data / "cache" / "allpairs" / run["networks"][n]["matrix"]["key"]):
            shutil.rmtree(old, ignore_errors=True)  # one stopped half-way
        child(folder, folder / run["id"] / "run.json", n, data, code, matrix=True)


def check(folder: Path, name: str) -> None:
    """Whether a run copied to this machine is whole, and is what the maps here will open: its networks, curves and cities.
    Its matrices may be elsewhere."""
    from idf_transit import allpairs, bundle, scenarios

    run, wrong = find(folder, name), []
    for n, e in run["networks"].items():
        d, curves = bundle.BUNDLES / e["bundle"], allpairs.DIR / e["matrix"]["key"]
        got = digests(curves) if curves.exists() else {}
        cities = {t: digests(scenarios.onehour_dir(n, minutes=int(t), delays=False)) for t in e["cities"]}
        parts = {"network": d.exists() and digests(d) == e["files"], "curves": e["curves"].items() <= got.items(),
                 "cities": all(c.items() <= cities[t].items() for t, c in e["cities"].items()),
                 "name": bundle.path_for(n) == d and allpairs.path_for(allpairs.settings(scenario=n, delays=False)) == curves}
        wrong += [f"{n}: {what}" for what, ok in parts.items() if not ok]
        print(f"{n}: {'whole' if all(parts.values()) else 'NOT the run'}, its matrix {'here' if {'matrix.u8z', 'matrix.u8'} & got.keys() else 'elsewhere'}", flush=True)
    if wrong:
        raise SystemExit("not the run's (name: the maps here look for another one): " + ", ".join(wrong))


def show(folder: Path, allpairs_dir: Path) -> None:
    for r in runs(folder):
        have = [n for n, e in r["networks"].items() if rows_file(allpairs_dir / e["matrix"]["key"]).exists()]
        print(f"{r['id']:24} kept {r['made'][:16].replace('T', ' ')}, timetable of {r['timetable'].get('date', '?')}, "
              f"{len(r['networks'])} networks, matrices on the disk: {len(have)}")
    size = sum(f.stat().st_size for f in (*(folder / "files").rglob("*"), folder / "stops.zip") if f.is_file())
    print(f"{size / 1e9:.2f} GB for all the runs")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs", type=Path, help="where the runs are (default: data/runs)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("keep", help="store the run of the matrices in use, then delete those it replaces")
    p.add_argument("networks", nargs="*", default=NETWORKS)
    p.add_argument("--commit", help="the commit they were built from (default: this code's)")
    sub.add_parser("list", help="the runs kept")
    sub.add_parser("clean", help="delete the matrices a later run replaced, and those restored on demand")
    p = sub.add_parser("restore", help="make a run's matrices again, into data/runs/restored/<id>/")
    p.add_argument("run", help="its id, or the start of it")
    p.add_argument("networks", nargs="*", help="default: all of them")
    p.add_argument("--code", type=Path, help="the folder of the run's code, where there is no git")
    p = sub.add_parser("check", help="whether a run copied here is whole, and the one the maps open")
    p.add_argument("run")
    p = sub.add_parser("key", help="the name of a network's matrix folder in data/cache/allpairs, from its last run")
    p.add_argument("network")
    p = sub.add_parser("remake")  # restore's and keep's own process
    p.add_argument("run")
    p.add_argument("network")
    p.add_argument("--matrix", action="store_true")
    a = ap.parse_args(argv)

    from idf_transit import allpairs, bundle, config

    folder = (a.runs or config.DATA / "runs").resolve()
    folder.mkdir(parents=True, exist_ok=True)
    if a.cmd == "keep":
        keep(folder, a.networks, a.commit)
        clean(folder, allpairs.DIR, bundle.BUNDLES)
    elif a.cmd == "clean":
        clean(folder, allpairs.DIR, bundle.BUNDLES)
    elif a.cmd == "check":
        check(folder, a.run)
    elif a.cmd == "key":
        print(latest(runs(folder))[a.network]["matrix"]["key"])
    elif a.cmd == "list":
        show(folder, allpairs.DIR)
    elif a.cmd == "restore":
        restore(folder, a.run, a.networks, a.code)
    else:
        run = Path(a.run)  # keep's draft has its stop file beside it
        stops = run.parent / "stops.zip" if (run.parent / "stops.zip").exists() else folder / "stops.zip"
        remake(folder, json.loads(run.read_text()), run_stops.Stops.read(stops), a.network, a.matrix)


if __name__ == "__main__":
    main()
