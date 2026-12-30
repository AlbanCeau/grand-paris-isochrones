"""The rebuilds kept (scripts/matrix_runs.py): files come back byte for byte, one content is stored once, and only the
matrices a later run replaced are deleted. A real network and matrix made again: ``keep`` and ``restore`` check it
themselves, on the machine that has them."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest


@pytest.fixture(scope="module")
def mr():
    spec = importlib.util.spec_from_file_location("matrix_runs", Path(__file__).parents[1] / "scripts" / "matrix_runs.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _npy(a) -> bytes:
    f = io.BytesIO()
    np.save(f, a, allow_pickle=True)
    return f.getvalue()


RNG = np.random.default_rng(3)
FILES = {
    "steps.npy": _npy(np.cumsum(RNG.integers(0, 9, 50_000)).astype(np.int64)),
    "wraps.npy": _npy(RNG.integers(-2**31, 2**31, 5_001, dtype=np.int64).astype(np.int32)),
    "table.npy": _npy(RNG.random((40, 7, 3))),
    "columns.npy": _npy(np.asfortranarray(RNG.integers(0, 99, (30, 4)))),
    "small.npy": _npy(np.array([True, False, True])),
    "short.npy": _npy(RNG.integers(0, 500, 777).astype(np.int16)),
    "empty.npy": _npy(np.empty(0, np.int32)),
    "names.npy": _npy(np.array(["Châtelet", "Belleville"])),
    "objects.npy": _npy(np.array(["7bis", ""], dtype=object)),
    "reach.f32": np.cumsum(RNG.random((50, 2, 120)) * 900, axis=2).astype(np.float32).tobytes(),
    "nan.f32": np.array([np.nan, -0.0, np.inf, 1e-40], np.float32).tobytes(),
    "arrival_codes.npy.z": RNG.bytes(3_000),
    "settings.json": b'{\n "day": "2027-01-05"\n}',
    "nothing.csv": b"",
}


@pytest.mark.parametrize("name", FILES)
def test_a_file_comes_back_byte_for_byte(mr, name):
    packed = mr.pack(name, FILES[name])
    assert mr.unpack(packed) == FILES[name]
    assert len(packed) < len(FILES[name]) + 80


def test_numbers_pack_better_than_as_they_are(mr):
    import zlib

    for name in ("steps.npy", "reach.f32"):
        assert len(mr.pack(name, FILES[name])) < 0.95 * len(zlib.compress(FILES[name], 6)), name


def test_one_content_is_stored_once(mr, tmp_path):
    (tmp_path / "a").mkdir()
    for k in range(12):  # together, on several threads
        (tmp_path / "a" / f"link{k}.npy").write_bytes(FILES["steps.npy"])
    s = mr.Store(tmp_path / "files")
    names = s.put_files(tmp_path / "a", mr.files_of(tmp_path / "a"))
    stored = [f for f in (tmp_path / "files").rglob("*") if f.is_file()]
    assert len(names) == 12 and len(set(names.values())) == len(stored) == 1
    assert s.added == stored[0].stat().st_size
    s.write(names, tmp_path / "back")
    assert mr.digests(tmp_path / "back") == mr.digests(tmp_path / "a")


def test_a_damaged_file_is_refused(mr, tmp_path):
    s = mr.Store(tmp_path)
    good, other = s.put("reach.f32", FILES["reach.f32"]), s.put("nan.f32", FILES["nan.f32"])
    s.path(good).write_bytes(s.path(other).read_bytes())
    with pytest.raises(RuntimeError, match="damaged"):
        s.get(good)


def _run(folder: Path, name: str, made: str, **keys) -> dict:
    r = {"id": name, "made": made, "networks": {n.replace("_", "-"): {"bundle": f"{n}-of-{k}", "matrix": {"key": k}} for n, k in keys.items()}}
    (folder / name).mkdir(parents=True)
    (folder / name / "run.json").write_text(json.dumps(r))
    return r


def _matrix(folder: Path, key: str) -> None:
    (folder / key).mkdir(parents=True)
    (folder / key / "settings.json").write_text("{}")
    (folder / key / "matrix.u8z").write_bytes(b"x")


def test_only_the_matrices_a_later_run_replaced_are_deleted(mr, tmp_path):
    runs, matrices = tmp_path / "runs", tmp_path / "allpairs"
    _run(runs, "2027-01-02-bbbbbbb", "2027-01-02T04:00", current="c1", gpe2031="g2")
    _run(runs, "2027-01-01-aaaaaaa", "2027-01-01T04:00", current="c1", gpe2031="g1", current_stepfree="s1")
    for key in ("c1", "g1", "g2", "s1", "nobody"):
        _matrix(matrices, key)
    (matrices / "loose.txt").write_text("")
    networks = tmp_path / "bundles"
    for name in ("current-of-c1", "gpe2031-of-g1", "gpe2031-of-g2", "l15s-of-nobody"):
        (networks / name).mkdir(parents=True)
    (runs / "restored" / "2027-01-01-aaaaaaa").mkdir(parents=True)
    # c1: unchanged, so still in use. s1: the second run didn't build that network. nobody: in no run
    assert mr.clean(runs, matrices, networks) == ["g1"]
    assert sorted(d.name for d in matrices.iterdir()) == ["c1", "g2", "loose.txt", "nobody", "s1"]
    assert sorted(d.name for d in networks.iterdir()) == ["current-of-c1", "gpe2031-of-g2", "l15s-of-nobody"]
    assert not (runs / "restored").exists() and len(mr.runs(runs)) == 2
    assert mr.clean(runs, matrices, networks) == []


def test_a_run_keeps_what_makes_it_again_and_not_its_results(mr, tmp_path):
    """The curves and cities that runs stored before 2026-12-29 go. A content that is also in a recipe stays, as does a file no run names."""
    store, sha = mr.Store(tmp_path / "files"), {}
    for k in ("streets", "grid", "rail", "stops", "patterns", "curve", "city", "both", "nobody"):
        sha[k] = store.put(k, k.encode())
    e = {"bundle": "current-of-c1", "matrix": {"key": "c1"}, "stops": sha["stops"], "inputs": {"patterns.npy": sha["patterns"], "x.npy": sha["both"]},
         "curves": {"reach.f32": sha["curve"], "reach_done.npy": sha["both"]}, "cities": {"60": {"cells.csv": sha["city"]}}}
    (tmp_path / "r1").mkdir()
    (tmp_path / "r1" / "run.json").write_text(json.dumps({"id": "r1", "made": "2026-12-27T16:00", "streets": sha["streets"], "grid": sha["grid"], "rail": sha["rail"], "networks": {"current": e}}))
    mr.clean(tmp_path, tmp_path / "allpairs", tmp_path / "bundles")
    assert {k for k in sha if store.path(sha[k]).exists()} == {"streets", "grid", "rail", "stops", "patterns", "both", "nobody"}
    assert mr.runs(tmp_path)[0]["networks"]["current"] == e  # still named: what a copy or a matrix made again is checked against


def test_an_older_commits_package_has_no_stop_file(tmp_path):
    """`remake` runs this script on the package of the run's commit: it brings its own run_stops."""
    (tmp_path / "idf_transit").mkdir()
    (tmp_path / "idf_transit" / "__init__.py").write_text("")
    script = Path(__file__).parents[1] / "scripts" / "matrix_runs.py"
    code = f"import runpy; m = runpy.run_path({str(script)!r}); import idf_transit; print(idf_transit.__file__, m['run_stops'].__file__)"
    out = subprocess.run([sys.executable, "-c", code], env={**os.environ, "PYTHONPATH": str(tmp_path)}, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr[-2000:]
    old, own = out.stdout.split()
    assert old == str(tmp_path / "idf_transit" / "__init__.py") and own == str(script.parents[1] / "src" / "idf_transit" / "run_stops.py")


def test_what_the_stop_file_makes_isnt_stored(mr, tmp_path):
    """Its files go from the store, the list of cells near a station with them, and a run it doesn't have keeps its own."""
    store, stops = mr.Store(tmp_path / "files"), mr.run_stops.Stops()
    rows = [("a", "Châtelet", 48.1, 2.1, "", "1", "metro"), ("b", "Orly", 48.2, 2.2, "", "", "bus")]
    made = stops.add("r1", "current", rows, np.array([0, 2, 4]), np.array([1, 500, 0, 700], np.int32))
    stops.add_stations("r1", [("Châtelet", 48.1, 2.1, "metro")])
    old = mr.run_stops.Stops().add("r0", "current", [(i, f"{n} (old)", la + 1, *x) for i, n, la, *x in rows], np.array([0, 2, 4]), np.array([1, 501, 0, 701], np.int32))
    for r, had in (("r0", old), ("r1", made)):
        sha = {k: store.put(k, raw) for k, raw in (had | {k: f"{r} {k}".encode() for k in ("rail", "n_trips")}).items()}
        (tmp_path / r).mkdir()
        (tmp_path / r / "run.json").write_text(json.dumps({"id": r, "made": f"2026-12-2{r}", "rail": sha["rail"], "networks": {"current": {
            "bundle": f"b-{r}", "matrix": {"key": r}, "stops": sha["stops.npy"], "inputs": {
                "lines/stop_name.npy": sha["stop_name.npy"], "transit/street_transfers.npy": sha["street_transfers.npy"], "transit/n_trips.npy": sha["n_trips"]}}}}))
    stops.write(tmp_path / "stops.zip")
    mr.clean(tmp_path, tmp_path / "allpairs", tmp_path / "bundles")
    left = {f.name for f in (tmp_path / "files").rglob("*") if f.is_file()}
    h = mr.run_stops.sha
    assert {h(old[k]) for k in ("stops.npy", "stop_name.npy", "street_transfers.npy")} | {h(b"r0 rail"), h(b"r0 n_trips"), h(b"r1 n_trips")} <= left
    assert not left & ({h(raw) for k, raw in made.items() if k != "street_transfer_offsets.npy"} | {h(b"r1 rail")})


def test_going_back_to_an_earlier_network_keeps_its_matrix(mr, tmp_path):
    for k, key in enumerate(("m1", "m2", "m1")):
        _run(tmp_path, f"r{k}", f"2027-01-0{k + 1}T04:00", current=key)
    assert mr.stale(mr.runs(tmp_path)) == {"m2"}


def test_a_run_is_named_after_its_day_and_commit(mr, tmp_path):
    import datetime as dt

    day, commit = dt.date(2026, 12, 27), "139f408abcdef"
    assert mr.new_id(tmp_path, day, commit) == "2026-12-27-139f408"
    _run(tmp_path, "2026-12-27-139f408", "2026-12-27T16:00")
    assert mr.new_id(tmp_path, day, commit) == "2026-12-27-139f408-2"
    _run(tmp_path, "2026-12-27-139f408-2", "2026-12-27T18:00")
    assert mr.find(tmp_path, "2026-12-27-139f408")["made"].endswith("16:00")  # a whole id, though another starts with it
    with pytest.raises(SystemExit):
        mr.find(tmp_path, "2026-12-27")
    with pytest.raises(SystemExit):
        mr.find(tmp_path, "2025")


@pytest.mark.parametrize("said", ["139f408-dirty", "v1.0-3-g139f408-dirty", "unknown"])
def test_code_not_committed_makes_no_run(mr, monkeypatch, said):
    from idf_transit import results

    monkeypatch.setattr(results, "_commit", lambda: said)
    with pytest.raises(SystemExit, match="commit first"):
        mr.commit_of(None)
    assert mr.commit_of("139f408") == "139f408"
    monkeypatch.setattr(results, "_commit", lambda: "v1.0-3-g139f408")
    assert mr.commit_of(None) == "139f408"


def test_the_rows_digest_is_of_the_minutes_not_of_their_packing(mr, tmp_path, monkeypatch):
    import hashlib

    from idf_transit import allpairs

    n = 5 * allpairs.PACK_ROWS + 7
    m = RNG.integers(0, 121, (n, n), dtype=np.uint8)
    want = hashlib.sha256(m.tobytes()).hexdigest()
    for level in (1, 9):
        monkeypatch.setattr(allpairs, "PACK_LEVEL", level)
        allpairs.pack(m, tmp_path / "matrix.u8z")
        assert mr.rows_digest(tmp_path / "matrix.u8z", n) == want


def test_a_city_must_be_of_the_matrix_kept(mr, tmp_path):
    import pandas as pd

    cells, now = np.array([3, 8, 9, 40]), {"network": "new", "max_minutes": 120}
    m = np.array([[0, 59, 70, 5], [59, 0, 10, 59], [70, 10, 0, 80], [5, 59, 80, 0]], np.uint8)
    pd.DataFrame({"cell": [3, 8, 9, 40, 41], "kind": ["residents"] * 3 + ["jobs only", "empty neighbour"],
                  "in_set": [True, True, False, True, True]}).to_csv(tmp_path / "cells.csv", index=False)

    def city(**made):
        (tmp_path / "summary.json").write_text(json.dumps({"settings": now | made}))
        return mr.city_of(tmp_path, 60, m, cells, now)

    assert city()
    assert city(network="old")  # carried over: still a city here
    assert not city(network="old", max_minutes=90)  # another request
    m[3, 1] = 60  # one way is enough to break it
    assert not city(network="old")
