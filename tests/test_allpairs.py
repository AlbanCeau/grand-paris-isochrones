"""Matrix access rules: readers can't create or change anything, and rows are
only computed on the network they belong to. No data needed (tmp folder)."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import numpy as np
import pytest

from idf_transit import allpairs, network


@pytest.fixture
def tmp_matrices(tmp_path, monkeypatch):
    monkeypatch.setattr(allpairs, "DIR", tmp_path)
    monkeypatch.setattr(allpairs, "cells", lambda: np.arange(5))
    from idf_transit.settings import Model

    monkeypatch.setattr(allpairs.MatrixSpec, "for_scenario", classmethod(
        lambda cls, departure=None, max_minutes=120, scenario=None, delays=None: cls(Model(), dt.datetime(2026, 12, 8, 8),
                                                                         max_minutes)))
    monkeypatch.setattr(network, "network_file", lambda scenario=None: Path(f"/x/{scenario or 'active'}.transport_network"))
    return tmp_path


def test_open_missing_creates_nothing(tmp_matrices):
    with pytest.raises(FileNotFoundError, match="allpairs"):
        allpairs.Matrix.open("gpe2031")
    assert not any(tmp_matrices.iterdir())


def test_open_is_read_only(tmp_matrices):
    mx = allpairs.Matrix(max_minutes=3)
    mx.m[:] = 7
    mx.done[:] = True
    np.save(mx.dir / "done_rows.npy", mx.done)
    mx.m.flush()
    del mx
    r = allpairs.Matrix.open(max_minutes=3)
    assert r.readonly and r.m.mode == "r" and (np.asarray(r.m) == 7).all()
    with pytest.raises(ValueError):
        r.m[0, 0] = 1
    r.ensure([0, 1])  # all done: nothing to compute, fine
    r.done[2] = False
    with pytest.raises(RuntimeError, match="read-only"):
        r.ensure([2])


def test_rows_only_on_the_network_in_use(tmp_matrices):
    mx = allpairs.Matrix(scenario="gpe2031")  # writable, but not the active network
    with pytest.raises(RuntimeError, match="wrong network"):
        mx.ensure([0])


def test_extra_reach_read_only_without_files(tmp_matrices):
    mx = allpairs.Matrix()
    del mx
    r = allpairs.Matrix.open()
    extra = allpairs.ExtraReach(r, "neighbours", np.arange(3))
    assert extra.reach is None and not extra.done.any()
    assert not (r.dir / "reach_neighbours.f32").exists()
    with pytest.raises(RuntimeError, match="read-only"):
        extra.compute()


def test_curves_are_read_for_their_own_cells_only(tmp_matrices):
    """The cells near a station follow the timetable, and a matrix can outlive it: curves of other cells are never taken for theirs."""
    def curves(cells, value=None):
        e = allpairs.ExtraReach(allpairs.Matrix(max_minutes=3), "rail", np.array(cells))
        if value is not None:
            e.reach[:], e.done[:] = value, True
            e.reach.flush()
            np.save(e.done_file, e.done)
        return e

    read = lambda cells: allpairs.ExtraReach(allpairs.Matrix.open(max_minutes=3), "rail", np.array(cells))  # noqa: E731
    d = curves([1, 2, 3], 7).done_file.parent
    np.save(d / "done_rows.npy", np.ones(allpairs.Matrix(max_minutes=3).n, bool))
    assert curves([1, 2, 3]).done.all() and read([1, 2, 3]).done.all() and (read([1, 2, 3]).reach == 7).all()
    for other in ([1, 2, 4], [1, 2], [1, 2, 3, 4]):  # as many cells, fewer, more
        assert read(other).reach is None and not read(other).done.any()
    assert read([1, 2, 3]).done.all()  # reading changed nothing
    (d / "reach_rail_cells.npy").unlink()  # from before the list: read as it is, computed again by who writes
    assert read([1, 2, 3]).done.all() and not read([1, 2]).done.any()
    assert not curves([1, 2, 3]).done.any()
    curves([1, 2, 3], 7)
    e = curves([1, 2, 4])
    assert not e.done.any() and (e.reach == 0).all() and np.load(d / "reach_rail_cells.npy").tolist() == [1, 2, 4]


def _matrix_like(n, seed=3):
    """uint8 minutes with the structure of a real matrix: smooth rows, neighbouring rows alike, 255s."""
    rng = np.random.default_rng(seed)
    base = np.cumsum(rng.integers(0, 3, (n, n)), axis=1) % 140
    rows = (base + rng.integers(0, 2, (n, 1))).astype(np.int64)
    rows[rows >= 120] = 255
    rows[rng.random((n, n)) < 0.02] = 0  # a few wraps in the row differences
    return rows.astype(np.uint8)


def test_packed_rows_read_like_the_memory_map(tmp_path, monkeypatch):
    monkeypatch.setattr(allpairs, "PACK_ROWS", 16)  # several blocks, a partial last one
    n = 70
    x = _matrix_like(n)
    allpairs.pack(x, tmp_path / "m.u8z", workers=3)
    p = allpairs.PackedRows(tmp_path / "m.u8z", n)
    assert p.shape == (n, n) and len(p) == n
    assert np.array_equal(np.asarray(p), x)
    for key in (5, np.int64(69), slice(10, 40), slice(None, None, 7), [3, 17, 16, 69, 0], np.array([33, 2]),
                x[:, 0] > 50):
        assert np.array_equal(p[key], x[key]), key
    for key in ((slice(None), [4, 60]), (slice(None), 9), ([1, 50], slice(5, 9)), (np.array([20, 21]), [0, 1])):
        assert np.array_equal(p[key], x[key]), key


def test_compact_replaces_the_plain_matrix(tmp_matrices):
    mx = allpairs.Matrix(max_minutes=3)
    x = _matrix_like(5)
    mx.m[:] = x
    with pytest.raises(RuntimeError, match="missing"):
        mx.compact()  # unfinished: nothing compacted
    mx.done[:] = True
    np.save(mx.dir / "done_rows.npy", mx.done)
    mx.compact()
    assert not (mx.dir / "matrix.u8").exists() and (mx.dir / "matrix.u8z").exists()
    assert np.array_equal(np.asarray(mx.m), x)
    del mx
    r = allpairs.Matrix.open(max_minutes=3)
    assert isinstance(r.m, allpairs.PackedRows) and np.array_equal(r.m[[4, 0]], x[[4, 0]])
    r.ensure([0, 1, 2])  # all done: nothing to compute


def test_a_matrix_is_stored_as_asked(tmp_matrices, monkeypatch):
    """Packed by default, a byte per pair with IDF_PACK=0, either way from the other, and read alike."""
    from idf_transit import settings

    monkeypatch.setattr(settings, "_CURRENT", [settings.Settings()])
    monkeypatch.setattr(allpairs, "PACK_ROWS", 2)
    d, x = _finished(), _matrix_like(5)
    allpairs.pack(x, d / "matrix.u8z")
    names = lambda: {p.name for p in d.glob("matrix*")}  # noqa: E731
    for _ in range(2):  # the second time, nothing to do
        settings.activate(pack=False)
        mx = allpairs.Matrix(max_minutes=3)
        mx.store()
        assert names() == {"matrix.u8"} and (d / "matrix.u8").read_bytes() == x.tobytes() and np.array_equal(np.asarray(mx.m), x)
        r = allpairs.Matrix.open(max_minutes=3)
        assert r.done.all() and np.array_equal(r.m[[4, 0]], x[[4, 0]])
    settings.activate(pack=True)
    allpairs.Matrix(max_minutes=3).store()
    assert names() == {"matrix.u8z", "matrix.idx.npy"} and np.array_equal(np.asarray(allpairs.Matrix.open(max_minutes=3).m), x)
    settings.activate(pack=False)
    monkeypatch.setattr(allpairs.shutil, "disk_usage", lambda d: type("", (), {"free": 24})())
    with pytest.raises(RuntimeError, match="free"):
        allpairs.Matrix(max_minutes=3).store()
    assert names() == {"matrix.u8z", "matrix.idx.npy"}


def _finished(m=5):
    """A finished matrix, packed, with its reach curves."""
    mx = allpairs.Matrix(max_minutes=3)
    mx.m[:] = m
    mx.reach[:] = 11
    mx.done[:] = mx.reach_done[:] = True
    np.save(mx.dir / "done_rows.npy", mx.done)
    np.save(mx.dir / "reach_done.npy", mx.reach_done)
    mx.compact()
    return mx.dir


def test_curves_open_without_their_matrix(tmp_matrices):
    """The matrix left on the machine that computed it: the curves read as before, a row says where it is, and nothing is
    created or computed again unasked."""
    d = _finished()
    whole = np.asarray(allpairs.Matrix.open(max_minutes=3).reach).copy()
    for name in ("matrix.u8z", "matrix.idx.npy"):
        (d / name).rename(d.parent / name)
    files = sorted(p.name for p in d.iterdir())
    r = allpairs.Matrix.open(max_minutes=3)
    assert np.array_equal(r.reach, whole) and r.reach_done.all() and not r.done.any()
    for read in (lambda: r.m[0], lambda: r.m[:, [1]], lambda: np.asarray(r.m), lambda: allpairs.Matrix(max_minutes=3)):
        with pytest.raises(FileNotFoundError, match="mini_rebuild.sh matrix"):
            read()
    with pytest.raises(RuntimeError, match="incomplete"):
        allpairs.load(max_minutes=3)
    assert sorted(p.name for p in d.iterdir()) == files
    for name in ("matrix.idx.npy", "matrix.u8z"):  # copied back on demand: whole again
        (d.parent / name).rename(d / name)
    r = allpairs.Matrix.open(max_minutes=3)
    assert r.done.all() and (np.asarray(r.m) == 5).all()


def test_a_matrix_not_finished_still_needs_its_rows(tmp_matrices):
    """Curves without a matrix open only when every row was done: one stopped half-way is missing, not elsewhere."""
    d = _finished()
    (d / "matrix.u8z").unlink()
    done = np.load(d / "done_rows.npy")
    done[4] = False
    np.save(d / "done_rows.npy", done)
    with pytest.raises(FileNotFoundError, match="no all-pairs matrix"):
        allpairs.Matrix.open(max_minutes=3)
