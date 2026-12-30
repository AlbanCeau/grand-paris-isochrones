"""The stop file of the runs kept (idf_transit.run_stops): a network's files come back byte for byte, a row is written once whatever
the runs that have it, and nothing of an earlier run is lost when stops come, go, move or come back."""

from __future__ import annotations

import csv
import io
import json
import zipfile
from pathlib import Path

import numpy as np
import pytest

from idf_transit import run_stops


@pytest.fixture(scope="module")
def rs():
    return run_stops


RNG = np.random.default_rng(11)
ALL = {f"IDFM:{k}": (["Châtelet", 'Place "Monge"', "Parking, Px", ""][k % 4], 48 + RNG.random(), 2 + RNG.random(), f"IDFM:{k // 3}", str(k % 3), "bus")
       for k in RNG.permutation(5000)[:300]}


def network(stops: dict, off: int = 0) -> tuple[list[tuple], np.ndarray, np.ndarray]:
    """A network as its files have it: stops by id, each with changes to those that come near it in the alphabet."""
    ids = sorted(stops)
    key = [sum(map(ord, i)) for i in ids]
    near = [[j for j in range(max(0, i - 3), min(len(ids), i + 3)) if j != i and (key[i] * key[j]) % 5] for i in range(len(ids))]
    mm = lambda i, j: (sum(map(ord, ids[i])) * 7919 + sum(map(ord, ids[j])) + int(stops[ids[i]][1] * 1e6)) % 1_900_000 + off  # noqa: E731
    return ([(i, *stops[i]) for i in ids], np.r_[0, np.cumsum([2 * len(x) for x in near])].astype(np.int64),
            np.array([x for i, js in enumerate(near) for j in js for x in (j, mm(i, j))], np.int32))


def files(rs, stops, offsets, transfers) -> dict[str, bytes]:
    """What the networks' own code writes (netbuild.write_lines, np.save)."""
    names = np.array([str(bytes(s[1], "utf8"), "utf8") for s in stops], dtype=object)
    return {"stops.npy": rs.npy(np.stack([np.array([s[2] for s in stops]), np.array([s[3] for s in stops])])), "stop_name.npy": rs.npy(names),
            "street_transfer_offsets.npy": rs.npy(offsets), "street_transfers.npy": rs.npy(transfers)}


@pytest.fixture(scope="module")
def history():
    """Four runs of two networks: stops go and come, one moves, then comes back where it was."""
    first = dict(ALL)
    gone = {k: v for i, (k, v) in enumerate(first.items()) if i not in (4, 90, 200)} | {"IDFM:77777": ("Neuf", 48.5, 2.5, "", "1", "tram")}
    moved = gone | {"IDFM:77777": ("Neuf", 48.6, 2.5, "", "1", "tram")}
    more = {"GPE:18:Orly": ("Orly", 48.7, 2.4, "", "1", "metro")}
    return {f"r{k}": {"current": network(x), "gpe2031": network(x | more)} for k, x in enumerate((first, gone, moved, gone))}


@pytest.fixture
def kept(rs, history, tmp_path):
    path = tmp_path / "stops.zip"
    for run, networks in history.items():  # one run at a time, the file read again in between
        s = rs.Stops.read(path)
        s.add_stations(run, [("Châtelet", 48.86, 2.35, "metro rer"), ("Orly", 48.7, 2.4, "gpe")][: 1 if run == "r0" else 2])
        for n, x in networks.items():
            assert s.add(run, n, *x) == files(rs, *x)
        s.write(path)
    return path


def test_every_run_comes_back_byte_for_byte(rs, history, kept):
    s = rs.Stops.read(kept)
    for run, networks in history.items():
        for n, x in networks.items():
            assert s.files(run, n) == files(rs, *x) and s.stops_of(run, n) == x[0]
            assert {rs.sha(raw) for raw in files(rs, *x).values()} <= s.makes(run)
    assert [len(s.stations_of(r)) for r in history] == [1, 2, 2, 2] and s.stations_of("r9") is None
    s.check()


def test_a_row_is_written_once(rs, history, kept):
    with zipfile.ZipFile(kept) as z:
        stops = list(csv.reader(io.StringIO(z.read("stops.csv").decode())))[1:]
        sets, changes = json.loads(z.read("sets.json")), len(np.load(io.BytesIO(z.read("changes/mm.npy"))))
    assert len(stops) == len({s for networks in history.values() for x in networks.values() for s in x[0]}) == 303
    first = len(history["r0"]["current"][2]) // 2
    assert first <= changes < 1.2 * first  # four runs of two networks: only those around the stops that changed are written again
    spans = {s[0]: sets["stops"][int(s[-1])] for s in stops if s[3] != "2.5" or s[2] == "48.5"}
    assert spans["IDFM:77777"] == {n: [["r1", "r1"], ["r3", "r3"]] for n in ("current", "gpe2031")}  # it came back where it was
    assert spans["GPE:18:Orly"] == {"gpe2031": [["r0", "r3"]]}


def test_the_same_run_again_adds_next_to_nothing(rs, history, kept):
    before = kept.stat().st_size
    s = rs.Stops.read(kept)
    for n, x in history["r3"].items():
        s.add("r4", n, *x)
    s.write(kept)
    assert kept.stat().st_size - before < 900


def test_a_run_stopped_before_its_end_leaves_nothing(rs, history, kept):
    s = rs.Stops.read(kept).only({"r0", "r2", "r3"})
    s.write(kept)
    s = rs.Stops.read(kept)
    assert {v["run"] for v in s.versions} == {"r0", "r2", "r3"} and s.stations_of("r2") and s.version("r1", "current") is None
    for run in ("r0", "r2", "r3"):
        for n, x in history[run].items():
            assert s.files(run, n) == files(rs, *x)


def test_a_file_that_doesnt_give_a_run_back_replaces_nothing(rs, history, kept):
    before = kept.read_bytes()
    s = rs.Stops.read(kept)
    s.changes[5] += np.uint64(1)
    with pytest.raises(RuntimeError, match="don't come back"):
        s.write(kept)
    assert kept.read_bytes() == before


def test_what_the_file_cant_make_is_said_by_its_digest(rs, history):
    """Stops in another order than their ids': the files differ, and matrix_runs stores the network's own."""
    stops, offsets, transfers = history["r0"]["current"]
    s = rs.Stops()
    made = s.add("r0", "current", stops[::-1], offsets, transfers)
    assert made["stops.npy"] != files(rs, stops[::-1], offsets, transfers)["stops.npy"]


def test_a_run_isnt_added_twice(rs, history):
    s = rs.Stops()
    s.add("r0", "current", *history["r0"]["current"])
    with pytest.raises(ValueError, match="already there"):
        s.add("r0", "current", *history["r0"]["current"])
