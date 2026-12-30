"""A day's stop times packed on disk (idf_transit.timecode) come back exactly.

The engine is handed the same arrays as before the packing: these tests hold that to the byte, on made-up
timetables with the awkward cases (a pattern without trips, one trip, one stop, times past midnight, a vehicle that
waits) and on the files written.
"""

from __future__ import annotations

import hashlib
import io
from pathlib import Path

import numpy as np
import pytest

from idf_transit import bundle, timecode


def _day(seed: int = 0) -> dict:
    """A timetable's arrays as a bundle holds them: patterns of several sizes, some without trips."""
    rng = np.random.default_rng(seed)
    sizes = [(0, 4), (1, 1), (1, 7), (40, 12), (3, 2), (0, 1), (25, 30), (2, 1)]  # (trips, stops) per pattern
    po = np.concatenate([[0], np.cumsum([L for _, L in sizes])]).astype(np.int64)
    nt = np.array([n for n, _ in sizes], np.int64)
    to = np.concatenate([[0], np.cumsum([n * L for n, L in sizes])[:-1]]).astype(np.int64)
    arr, dep = [], []
    for n, L in sizes:
        if not n:
            continue
        start = np.sort(rng.integers(4 * 3600, 27 * 3600, n))[:, None]  # up to 03:00 the day after
        hops = np.cumsum(rng.integers(30, 600, L))[None, :] + rng.integers(-20, 21, (n, L))
        a = start + hops
        arr.append(a.ravel())
        dep.append((a + rng.choice([0, 0, 0, 20, 60, 1380], (n, L))).ravel())
    return {"pattern_offsets": po, "n_trips": nt, "time_offsets": to,
            "arrivals": np.concatenate(arr).astype(np.int32), "departures": np.concatenate(dep).astype(np.int32),
            "running": nt > 0}


def _npy(a: np.ndarray) -> bytes:
    f = io.BytesIO()
    np.save(f, a)
    return f.getvalue()


@pytest.mark.parametrize("seed", range(4))
def test_codes_give_the_times_back(seed):
    t = _day(seed)
    coded = timecode.encode(t)
    back = timecode.decode(t, coded["arrival_codes"], coded["dwell"])
    for k in timecode.PLAIN:
        assert back[k].dtype == np.int32
        assert np.array_equal(back[k], t[k])


def test_saved_day_loads_as_given(tmp_path):
    t = _day()
    timecode.save(tmp_path, **t)
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "arrival_codes.npy.z", "dwell.npy.z", "n_trips.npy", "pattern_offsets.npy", "running.npy", "time_offsets.npy"]
    got = timecode.load(tmp_path)
    assert sorted(got) == sorted(t)
    for k, v in t.items():
        assert got[k].dtype == v.dtype and np.array_equal(got[k], v), k


def test_a_day_saved_uncompressed(tmp_path, monkeypatch):
    """IDF_PACK=0: arrivals.npy and departures.npy as they are, read alike. scripts/pack_timetables.py goes from one to the other."""
    import importlib.util

    from idf_transit import settings

    monkeypatch.setattr(settings, "_CURRENT", [settings.Settings(runtime=settings.Runtime(pack=False))])
    t = _day()
    timecode.save(tmp_path, **t)
    plain = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    assert sorted(plain) == sorted(f"{k}.npy" for k in t) and all(np.array_equal(timecode.load(tmp_path)[k], v) for k, v in t.items())
    spec = importlib.util.spec_from_file_location("pack_timetables", Path(__file__).parents[1] / "scripts" / "pack_timetables.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    script.pack_day(tmp_path, check=False)
    assert timecode.is_packed(tmp_path) and not (tmp_path / "arrivals.npy").exists()
    script.unpack_day(tmp_path)
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == plain and script.unpack_day(tmp_path) == (0, 0)


def test_same_timetable_same_bytes(tmp_path):
    t = _day()
    timecode.save(tmp_path / "a", **t)
    timecode.save(tmp_path / "b", **t)
    for k in timecode.PACKED:
        assert (tmp_path / "a" / f"{k}.npy.z").read_bytes() == (tmp_path / "b" / f"{k}.npy.z").read_bytes()


def test_plain_day_still_loads(tmp_path):
    """A bundle written before the packing, or R5's reference: arrivals.npy and departures.npy as files."""
    t = _day()
    for k, v in t.items():
        np.save(tmp_path / f"{k}.npy", v)
    assert not timecode.is_packed(tmp_path)
    got = timecode.load(tmp_path)
    for k, v in t.items():
        assert np.array_equal(got[k], v), k
    assert timecode.plain_bytes(tmp_path) == {}


def test_digests_are_those_of_the_plain_files(tmp_path):
    """A packed bundle is recorded and compared under the names and digests of the plain one (bundle.digests)."""
    t = _day()
    plain, packed = tmp_path / "plain", tmp_path / "packed"
    (plain / "transit-20270105").mkdir(parents=True)
    for k, v in t.items():
        np.save(plain / "transit-20270105" / f"{k}.npy", v)
    bundle.save_timetable(packed / "transit-20270105", **t)
    for f in (plain, packed):
        (f / "settings.json").write_text("{}")
    assert bundle.digests(packed) == bundle.digests(plain)
    assert bundle.digests(plain)["transit-20270105/arrivals.npy"] == hashlib.sha256(_npy(t["arrivals"])).hexdigest()


def test_times_that_do_not_tile_are_refused():
    t = _day()
    t["time_offsets"] = t["time_offsets"].copy()
    t["time_offsets"][3] += 1
    with pytest.raises(ValueError):
        timecode.encode(t)


def test_other_types_are_refused():
    t = _day()
    t["arrivals"] = t["arrivals"].astype(np.int64)
    with pytest.raises(ValueError):
        timecode.encode(t)
