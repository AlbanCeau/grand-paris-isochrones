"""Packed recordings read as the original answers do, once each (``idf_transit.realtime``)."""

import gzip
import shutil

import pytest

from idf_transit import realtime

pytestmark = pytest.mark.skipif(not shutil.which("zstd"), reason="needs the zstd command")


def test_pack_reads_back_the_same(tmp_path, monkeypatch):
    monkeypatch.setattr(realtime, "FOLDER", tmp_path)
    day = tmp_path / "2027-01-04"
    day.mkdir()
    bodies = {f"{t}.json": (f'{{"t": "{t}", "é": 1}}' * 500).encode() for t in ("235800", "240000", "250000")}
    for name, body in bodies.items():
        (day / f"{name}.gz").write_bytes(gzip.compress(body))
    read = lambda: [x for p in realtime.sources("2027-01-04") for x in realtime.read(p)]  # noqa: E731
    assert read() == list(bodies.items())
    files = sorted(day.glob("*.gz"))
    realtime.pack(files[:2], day / "235800-240000.tar.zst")
    assert read() == list(bodies.items())  # originals still there: not twice
    files[0].unlink(), files[1].unlink()
    assert read() == list(bodies.items())


def test_a_damaged_pack_is_an_error(tmp_path):
    f = tmp_path / "000000.json.gz"
    f.write_bytes(gzip.compress(bytes(range(256)) * 4000))
    out = tmp_path / "000000-000000.tar.zst"
    realtime.pack([f], out)
    out.write_bytes(out.read_bytes()[:-20])
    with pytest.raises(Exception):
        list(realtime.read(out))
