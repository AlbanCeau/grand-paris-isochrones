"""Download raw datasets into data/raw/<source>/.

Two choices (``download_all(latest=...)``, ``idf-transit download [--latest]``):

- **the snapshot** (default): the files the published results were computed from (snapshot.json), from the
  repository's GitHub release, each checked against its SHA-256. A clone then builds the same networks and
  figures. A file the release can't give comes from its original source instead, with a warning.
- **the latest data**: today's files from each source (IDFM, Geofabrik, INSEE, Etalab, Sirene). Results
  then differ from the published ones, by however much the data has changed.

Where each file came from is recorded in data/raw/sources.json, and when (``downloaded``: the snapshot's date, or the day
of a download from the source, with the file's size). IDFM's feed's date is the map's day (network.map_day). Interrupted
downloads resume.
"""

from __future__ import annotations

import hashlib
import json
import logging
import zipfile
from datetime import date, datetime
from pathlib import Path

import requests
from tqdm import tqdm

from .config import IDF_DEPARTEMENTS, RAW, SIRENE_DATASET_ID, SIRENE_IDF, SIRENE_RESOURCE_TITLE_PREFIX, SOURCES

log = logging.getLogger(__name__)

USER_AGENT = "idf-transit/0.1 (open-data research script)"


def fetch(url: str, dest: Path, force: bool = False, sha256: str | None = None) -> Path:
    """Stream ``url`` to ``dest`` (skipped if present, atomic rename at the end). An interrupted download
    (``.part`` left over) resumes where it stopped when the server allows it. ``sha256``: the file must
    have it (ValueError otherwise, and the partial file goes)."""
    if dest.exists() and not force:
        log.info("✓ %s already present", dest.name)
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    have = tmp.stat().st_size if tmp.exists() and not force else 0
    headers = {"User-Agent": USER_AGENT} | ({"Range": f"bytes={have}-"} if have else {})
    with requests.get(url, stream=True, timeout=60, headers=headers) as r:
        r.raise_for_status()
        if have and r.status_code != 206:  # the server ignores ranges: from the start
            have = 0
        total = int(r.headers.get("content-length", 0)) + have or None
        if have:
            log.info("resuming %s at %.0f MB", dest.name, have / 1e6)
        with open(tmp, "ab" if have else "wb") as f, \
                tqdm(total=total, initial=have, unit="B", unit_scale=True, desc=dest.name) as bar:
            for chunk in r.iter_content(chunk_size=1 << 20):
                f.write(chunk)
                bar.update(len(chunk))
    if sha256 and _sha256(tmp) != sha256:
        tmp.unlink()
        raise ValueError(f"{dest.name}: not the expected file (SHA-256 differs)")
    tmp.rename(dest)
    return dest


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while b := f.read(1 << 22):
            h.update(b)
    return h.hexdigest()


def unzip(path: Path) -> Path:
    """Extract a zip next to itself (into <name>/), refusing path traversal."""
    out = path.with_suffix("")
    if out.exists():
        return out
    with zipfile.ZipFile(path) as z:
        for m in z.namelist():
            target = (out / m).resolve()
            if not target.is_relative_to(out.resolve()):
                raise ValueError(f"Unsafe path in archive: {m}")
        z.extractall(out)
    return out


def sirene_parquet_url() -> str:
    """Resolve the URL of the latest StockEtablissement parquet via data.gouv API."""
    r = requests.get(
        f"https://www.data.gouv.fr/api/1/datasets/{SIRENE_DATASET_ID}/",
        timeout=30,
        headers={"User-Agent": USER_AGENT},
    )
    r.raise_for_status()
    for res in r.json()["resources"]:
        if res["title"].startswith(SIRENE_RESOURCE_TITLE_PREFIX) and res["format"] == "parquet":
            return res["url"]
    raise RuntimeError("Could not find the StockEtablissement parquet resource")


def download_sirene_idf(force: bool = False) -> Path:
    """Extract active Île-de-France establishments from the national Sirene stock.

    DuckDB issues HTTP range requests, so only the selected columns are
    transferred (a few hundred MB instead of 2.2 GB). No SIRET: nothing uses it, and with the
    coordinates it would point at sole traders' homes (the snapshot leaves it out too).
    """
    import duckdb

    if SIRENE_IDF.exists() and not force:
        log.info("✓ %s already present", SIRENE_IDF.name)
        return SIRENE_IDF
    url = sirene_parquet_url()
    log.info("Extracting IDF establishments from %s", url)
    SIRENE_IDF.parent.mkdir(parents=True, exist_ok=True)
    deps = ", ".join(f"'{d}'" for d in IDF_DEPARTEMENTS)
    con = duckdb.connect()
    con.sql("INSTALL httpfs; LOAD httpfs;")
    con.sql(
        f"""
        COPY (
            SELECT
                codeCommuneEtablissement            AS code_commune,
                trancheEffectifsEtablissement       AS tranche_effectifs,
                anneeEffectifsEtablissement         AS annee_effectifs,
                caractereEmployeurEtablissement     AS employeur,
                activitePrincipaleEtablissement     AS naf,
                etablissementSiege                  AS siege,
                TRY_CAST(coordonneeLambertAbscisseEtablissement AS DOUBLE) AS x_l93,
                TRY_CAST(coordonneeLambertOrdonneeEtablissement AS DOUBLE) AS y_l93
            FROM read_parquet('{url}')
            WHERE etatAdministratifEtablissement = 'A'
              AND substr(codeCommuneEtablissement, 1, 2) IN ({deps})
        ) TO '{SIRENE_IDF}' (FORMAT parquet)
        """
    )
    n = con.execute(f"SELECT count(*) FROM '{SIRENE_IDF}'").fetchall()[0][0]
    log.info("✓ %s establishments written to %s", f"{n:,}", SIRENE_IDF)
    return SIRENE_IDF


SNAPSHOT = json.loads((Path(__file__).parent / "snapshot.json").read_text())
RECORD = RAW / "sources.json"  # where each file came from


def snapshot_url(name: str) -> str:
    return f"https://github.com/{SNAPSHOT['repo']}/releases/download/{SNAPSHOT['tag']}/{name}"


def _dest(source: str) -> Path:
    return SIRENE_IDF if source == "sirene" else SOURCES[source].path


def _origin(source: str, latest: bool, force: bool, known: str | None = None) -> str:
    """Download one source's file (the snapshot's, or with ``latest`` today's); where it came from.
    ``known``: what the record says of a file already there (not hashed again)."""
    dest = _dest(source)
    snap = next(f for f in SNAPSHOT["files"] if f["source"] == source)
    if dest.exists() and not force:
        log.info("✓ %s already present", dest.name)
        return known or ("snapshot" if _sha256(dest) == snap["sha256"] else "earlier download")
    if not latest:
        try:
            fetch(snapshot_url(snap["name"]), dest, force=force, sha256=snap["sha256"])
            return "snapshot"
        except (requests.RequestException, ValueError) as e:
            log.warning("%s: the snapshot (%s) failed (%s): today's file from its source instead",
                        dest.name, SNAPSHOT["tag"], e)
    if source == "sirene":
        download_sirene_idf(force=force)
    else:
        fetch(SOURCES[source].url, dest, force=force)
    return f"latest ({date.today().isoformat()})"


def downloaded_on(source: str) -> tuple[date | None, str]:
    """When ``source``'s file was downloaded, from the record (data/raw/sources.json), and how that is known. None
    where the record doesn't say, or says of another file (another size: replaced by hand)."""
    dest = _dest(source)
    if not dest.exists():
        return None, f"no {dest.name}"
    record = json.loads(RECORD.read_text()) if RECORD.exists() else {}
    size = dest.stat().st_size
    when = record.get("downloaded", {}).get(source)
    if when and when.get("bytes") == size:
        return date.fromisoformat(when["date"]), f"recorded in {RECORD.name}"
    snap = next((f for f in SNAPSHOT["files"] if f["source"] == source), None)
    if record.get(source) == "snapshot" and snap and snap["bytes"] == size and SNAPSHOT.get("taken"):  # recorded before the dates were
        return date.fromisoformat(SNAPSHOT["taken"]), f"the snapshot {SNAPSHOT['tag']}"
    origin = record.get(source, "")
    if origin.startswith("latest (") and not when:
        return date.fromisoformat(origin[8:18]), f"recorded in {RECORD.name}"
    return None, f"{RECORD.name} doesn't record this {dest.name}"


def downloaded_at(source: str) -> datetime | None:
    """The moment ``source``'s file was downloaded: the recorded time, else the file's own when it is of the recorded
    day (downloads before the times were recorded). None: only the date is known, if that (a snapshot, an unknown file)."""
    day, _ = downloaded_on(source)
    if day is None:
        return None
    record = json.loads(RECORD.read_text()) if RECORD.exists() else {}
    if not record.get(source, "").startswith("latest ("):
        return None
    when = record.get("downloaded", {}).get(source, {})
    if when.get("time"):
        return datetime.fromisoformat(f"{when['date']}T{when['time']}")
    own = datetime.fromtimestamp(_dest(source).stat().st_mtime)
    return own if own.date() == day else None


def _record_date(record: dict, source: str, origin: str) -> None:
    """The download's date and the file's size, beside where it came from."""
    day = SNAPSHOT.get("taken") if origin == "snapshot" else origin[8:18] if origin.startswith("latest (") else None
    if day:
        record.setdefault("downloaded", {})[source] = {"date": day, "bytes": _dest(source).stat().st_size}
        own = datetime.fromtimestamp(_dest(source).stat().st_mtime)  # written as the download ended
        if origin != "snapshot" and own.date().isoformat() == day:
            record["downloaded"][source]["time"] = own.strftime("%H:%M:%S")


def download_all(force: bool = False, skip_sirene: bool = False, latest: bool = False) -> dict:
    """Every input file: the snapshot's (default) or, with ``latest``, today's (module docstring). Returns
    and records (data/raw/sources.json) where each one came from, and records when (``downloaded``)."""
    record = json.loads(RECORD.read_text()) if RECORD.exists() else {}
    what = "today's data from each source" if latest else f"the data snapshot {SNAPSHOT['tag']}"
    log.info("Downloading %s", what)
    for source in [*SOURCES, *([] if skip_sirene else ["sirene"])]:
        log.info("→ %s", source if source == "sirene" else f"{source}: {SOURCES[source].description}")
        fresh = force or not _dest(source).exists()
        record[source] = _origin(source, latest, force, record.get(source))
        if fresh:  # a file already there: its date stays what was recorded (downloaded_on checks its size)
            _record_date(record, source, record[source])
        RECORD.parent.mkdir(parents=True, exist_ok=True)
        RECORD.write_text(json.dumps(record, indent=1) + "\n")
        src = SOURCES.get(source)
        if src and src.path.suffix == ".zip" and src.key != "gtfs":  # r5py reads GTFS zips directly
            unzip(src.path)
    others = {k: v for k, v in record.items() if k != "downloaded" and v != "snapshot"}
    if others and not latest:
        log.warning("Not from the snapshot %s, so results may differ from the published ones: %s",
                    SNAPSHOT["tag"], ", ".join(f"{k} ({v})" for k, v in others.items()))
    return {k: v for k, v in record.items() if k != "downloaded"}
