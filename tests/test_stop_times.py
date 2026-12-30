"""stop_times.py: a feed's stop times by whole lines, whatever the size of the pieces read."""

from __future__ import annotations

import io
import zipfile

import numpy as np
import pandas as pd
import pytest

from idf_transit import stop_times

ROWS = [("t1", "a", "é,1", 1), ("t1", "b", "", 2), ("t2", "a", "x", 1), ("t3", "c", "say \"no\"", 1), ("t2", "c", "", 2)]


def _zip(text: str) -> zipfile.ZipFile:
    f = io.BytesIO()
    with zipfile.ZipFile(f, "w") as z:
        z.writestr("stop_times.txt", text)
    return zipfile.ZipFile(f)


@pytest.fixture(params=[1, 7, 40, 1 << 20])
def piece(request, monkeypatch):
    monkeypatch.setattr(stop_times, "PIECE", request.param)


def _text() -> str:
    return pd.DataFrame(ROWS, columns=["trip_id", "stop_id", "stop_headsign", "stop_sequence"]).to_csv(index=False, lineterminator="\n")


def test_columns_and_copy(piece):
    z = _zip(_text())
    (stop, stops), (trip, trips), (seq, seqs) = stop_times.columns(z, "stop_id", "trip_id", "stop_sequence")
    assert [stops[k] for k in stop] == [r[1] for r in ROWS] and stops == ["a", "b", "c"]
    assert [trips[k] for k in trip] == [r[0] for r in ROWS] and trips == ["t1", "t2", "t3"]
    assert [seqs[k] for k in seq] == ["1", "2", "1", "1", "2"], "text, as it is written"
    keep = np.array([True, False, True, True, False])
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as dst:
        stop_times.copy(z, dst, keep, b"t4,a,,1\n")
    pd.testing.assert_frame_equal(stop_times.rows(z, keep), pd.read_csv(io.StringIO(_text()), dtype=str)[keep])
    lines = _text().splitlines(keepends=True)
    assert zipfile.ZipFile(out).read("stop_times.txt").decode() == "".join([lines[0]] + [x for x, k in zip(lines[1:], keep) if k] + ["t4,a,,1\n"])


def test_replace(piece):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as dst:
        stop_times.replace(_zip(_text()), dst, "stop_id", [(0, "new"), (3, "with, comma")])
    want = [(t, {0: "new", 3: "with, comma"}.get(k, s), h, n) for k, (t, s, h, n) in enumerate(ROWS)]
    assert zipfile.ZipFile(out).read("stop_times.txt").decode() == pd.DataFrame(
        want, columns=["trip_id", "stop_id", "stop_headsign", "stop_sequence"]).to_csv(index=False, lineterminator="\n")
    with pytest.raises(ValueError, match="no row 5"), zipfile.ZipFile(io.BytesIO(), "w") as dst:
        stop_times.replace(_zip(_text()), dst, "stop_id", [(5, "x")])


def test_no_last_line_end_and_no_row(piece):
    z = _zip(_text().rstrip("\n"))
    assert b"".join(stop_times.pieces(z)).decode() == _text()
    (trip, trips), = stop_times.columns(_zip("trip_id,stop_id\n"), "trip_id")
    assert len(trip) == 0 and trips == []


def test_wrong_number_of_rows(piece):
    for n in (4, 6):
        with pytest.raises(ValueError), zipfile.ZipFile(io.BytesIO(), "w") as dst:
            stop_times.copy(_zip(_text()), dst, np.ones(n, bool))


def test_a_line_end_inside_a_field_is_refused():
    with pytest.raises(ValueError, match="inside a field"):
        list(stop_times.pieces(_zip('trip_id,stop_headsign\nt1,"two\nlines"\n')))
