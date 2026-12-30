"""download.py: the snapshot by default (checked against its SHA-256), today's file from its source when the
snapshot can't give it or with latest=True, a record of where each file came from, and resumed downloads.
A fake server: no network."""
import hashlib
import json

import pytest
import requests

from idf_transit import config, download


class FakeResponse:
    def __init__(self, body: bytes, status: int = 200, headers: dict | None = None):
        self.body, self.status_code, self.headers = body, status, headers or {"content-length": str(len(body))}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}")

    def iter_content(self, chunk_size):
        for i in range(0, len(self.body), chunk_size):
            yield self.body[i:i + chunk_size]


@pytest.fixture
def world(tmp_path, monkeypatch):
    """Two sources and Sirene; ``served``: url -> bytes (missing: 404); ``asked``: the urls requested."""
    snap = {"a": b"snapshot of a" * 100, "b": b"snapshot of b" * 100, "sirene": b"snapshot of sirene"}
    files = [{"name": f"{k}.bin", "source": k, "bytes": len(v), "sha256": hashlib.sha256(v).hexdigest()}
             for k, v in snap.items()]
    monkeypatch.setattr(download, "SNAPSHOT", {"repo": "x/y", "tag": "data-test", "taken": "2026-12-04", "files": files})
    monkeypatch.setattr(config, "RAW", tmp_path / "raw")
    monkeypatch.setattr(download, "SOURCES", {k: config.Source(k, f"https://origin/{k}", f"{k}.bin", k) for k in "ab"})
    monkeypatch.setattr(download, "SIRENE_IDF", tmp_path / "processed" / "sirene.parquet")
    monkeypatch.setattr(download, "RECORD", tmp_path / "raw" / "sources.json")

    def sirene_latest(force=False):
        download.SIRENE_IDF.parent.mkdir(parents=True, exist_ok=True)
        download.SIRENE_IDF.write_bytes(b"today's sirene")

    monkeypatch.setattr(download, "download_sirene_idf", sirene_latest)
    served = {download.snapshot_url(f"{k}.bin"): v for k, v in snap.items()}
    served |= {f"https://origin/{k}": f"today's {k}".encode() for k in "ab"}
    asked = []

    def get(url, stream=True, timeout=60, headers=None):
        asked.append((url, (headers or {}).get("Range")))
        if url not in served:
            return FakeResponse(b"", 404)
        body, rng = served[url], (headers or {}).get("Range")
        if rng:
            start = int(rng.split("=")[1].rstrip("-"))
            return FakeResponse(body[start:], 206)
        return FakeResponse(body)

    monkeypatch.setattr(download.requests, "get", get)
    return {"snap": snap, "served": served, "asked": asked, "tmp": tmp_path}


def test_snapshot_by_default(world):
    rec = download.download_all()
    assert rec == {"a": "snapshot", "b": "snapshot", "sirene": "snapshot"}
    assert (config.RAW / "a" / "a.bin").read_bytes() == world["snap"]["a"]
    stored = json.loads(download.RECORD.read_text())
    assert {k: v for k, v in stored.items() if k != "downloaded"} == rec
    assert stored["downloaded"]["a"] == {"date": "2026-12-04", "bytes": len(world["snap"]["a"])}  # the snapshot's date
    assert all(u.startswith("https://github.com/x/y/releases/download/data-test/") for u, _ in world["asked"])


def test_a_file_the_snapshot_cant_give_comes_from_its_source(world, caplog):
    del world["served"][download.snapshot_url("b.bin")]  # e.g. a private repository: 404
    world["served"][download.snapshot_url("sirene.bin")] = b"tampered"  # wrong SHA-256
    rec = download.download_all()
    assert rec["a"] == "snapshot" and rec["b"].startswith("latest (") and rec["sirene"].startswith("latest (")
    assert (config.RAW / "b" / "b.bin").read_bytes() == b"today's b"
    assert not list(config.RAW.rglob("*.part"))  # the tampered file went
    assert "may differ from the published ones" in caplog.text


def test_latest_never_asks_the_snapshot(world):
    rec = download.download_all(latest=True)
    assert all(v.startswith("latest (") for v in rec.values())
    when = json.loads(download.RECORD.read_text())["downloaded"]
    assert {v["date"] for v in when.values()} == {rec["a"][8:18]}  # today's
    assert not any("releases" in u for u, _ in world["asked"])


def test_a_file_already_there_is_kept_and_recognised(world):
    download.download_all()
    world["asked"].clear()
    download.RECORD.unlink()  # an install from before the record: the file's hash says what it is
    assert download.download_all() == {"a": "snapshot", "b": "snapshot", "sirene": "snapshot"}
    assert world["asked"] == []


def test_an_interrupted_download_resumes(world):
    body = world["snap"]["a"]
    part = config.RAW / "a" / "a.bin.part"
    part.parent.mkdir(parents=True)
    part.write_bytes(body[:500])
    download.download_all()
    assert (config.RAW / "a" / "a.bin").read_bytes() == body
    assert (download.snapshot_url("a.bin"), "bytes=500-") in world["asked"]
