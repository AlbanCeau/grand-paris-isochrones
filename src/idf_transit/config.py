"""Project-wide paths, constants and data-source definitions."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

# --------------------------------------------------------------------------- #
# Paths
# --------------------------------------------------------------------------- #
ROOT = Path(__file__).resolve().parents[2]
DATA = Path(os.environ.get("IDF_DATA_DIR", ROOT / "data"))
RAW = DATA / "raw"
PROCESSED = DATA / "processed"
# Network scenario: "current" (IDFM's feed) or a planned network (scenarios.SCENARIOS,
# e.g. "gpe2029"). Selects the GTFS feed, hence the R5 network and every cache keyed on it.
# ``config.SCENARIO`` reads settings.current().scenario (IDF_SCENARIO, or what an entry
# point activated with --scenario); set it with settings.activate, never by assignment.
CACHE = DATA / "cache"
OUTPUTS = ROOT / "outputs"

# --------------------------------------------------------------------------- #
# Geography
# --------------------------------------------------------------------------- #
IDF_DEPARTEMENTS = ("75", "77", "78", "91", "92", "93", "94", "95")

# INSEE grids (Filosofi carroyage) are defined in ETRS89-LAEA.
CRS_GRID = "EPSG:3035"
CRS_LAMBERT93 = "EPSG:2154"  # Sirene coordinates (metropolitan France)
CRS_WGS84 = "EPSG:4326"
GRID_SIZE_M = 200

# --------------------------------------------------------------------------- #
# Walking speed: one value for R5 and for IDFM's planner (PRIM), so that both
# use exactly the same speed. PRIM takes m/s (sent as 1.333); r5py takes km/h
# and R5 stores walkSpeed = km/h / 3.6 as a Java float: float32(1.333), and
# (int)(1.333f * 1000) = 1333 mm/s for linking and egress. (4.8 km/h would be
# 1.3333334 m/s in R5 against 1.333 sent to PRIM.)
# --------------------------------------------------------------------------- #
WALK_SPEED_M_S = 1.333
WALK_SPEED_KMH = WALK_SPEED_M_S * 3.6  # 4.7988
# Seconds between reaching a stop and boarding there (ticket #52, the user, 2026-12-21: "make the wait 10 seconds,
# looks more realistic"). R5 waits R5_BOARD_WAIT_S: the checks against R5 run with it (r5_board_wait).
BOARD_WAIT_S = int(os.environ.get("IDF_BOARD_WAIT_S", "10"))
R5_BOARD_WAIT_S = 60  # R5's MINIMUM_BOARD_WAIT_SEC


def board_wait_s() -> int:
    """The boarding wait in force (read at call time: ``r5_board_wait`` switches it)."""
    return BOARD_WAIT_S


class r5_board_wait:  # noqa: N801 - a context manager, used like a function
    """Within: R5's 60 s boarding wait (checks against R5, which cannot change it)."""

    def __enter__(self):
        global BOARD_WAIT_S
        self._was, BOARD_WAIT_S = BOARD_WAIT_S, R5_BOARD_WAIT_S
        self._env = os.environ.get("IDF_BOARD_WAIT_S")
        os.environ["IDF_BOARD_WAIT_S"] = str(R5_BOARD_WAIT_S)  # worker processes started within inherit it
        return self

    def __exit__(self, *exc):
        global BOARD_WAIT_S
        BOARD_WAIT_S = self._was
        if self._env is None:
            os.environ.pop("IDF_BOARD_WAIT_S", None)
        else:
            os.environ["IDF_BOARD_WAIT_S"] = self._env
        return False


WALK_MM_PER_S = 1333  # (int)(1.333f * 1000f), R5's integer speed for linking and egress
UNREACHED = 2**31 - 1  # an unreached time in seconds or minutes (int32 max, R5's and idf_raptor's)

# --------------------------------------------------------------------------- #
# Data sources
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Source:
    key: str
    url: str
    filename: str
    description: str

    @property
    def dir(self) -> Path:
        # Each source in its own directory.
        return RAW / self.key

    @property
    def path(self) -> Path:
        return self.dir / self.filename


SOURCES: dict[str, Source] = {
    s.key: s
    for s in [
        Source(
            "gtfs",
            "https://eu.ftp.opendatasoft.com/stif/GTFS/IDFM-gtfs.zip",
            "IDFM-gtfs.zip",
            "Île-de-France Mobilités GTFS timetables (all modes, ~3 months ahead)",
        ),
        Source(
            "osm",
            "https://download.geofabrik.de/europe/france/ile-de-france-latest.osm.pbf",
            "ile-de-france-latest.osm.pbf",
            "OpenStreetMap extract for Île-de-France (Geofabrik) - walk/bike/car network",
        ),
        Source(
            "filosofi",
            "https://www.insee.fr/fr/statistiques/fichier/8735162/Filosofi2021_carreaux_200m_gpkg.zip",
            "Filosofi2021_carreaux_200m_gpkg.zip",
            "INSEE Filosofi 2021 - population on a 200 m grid (EPSG:3035)",
        ),
        Source(
            "rp_emploi",
            "https://www.insee.fr/fr/statistiques/fichier/9002680/DS_RP_EMPLOI_LT_PRINC_2023.parquet",
            "DS_RP_EMPLOI_LT_PRINC_2023.parquet",
            "INSEE census 2023 - jobs at place of work, by commune / arrondissement",
        ),
        Source(
            "communes",
            "https://etalab-datasets.geo.data.gouv.fr/contours-administratifs/latest/geojson/communes-50m.geojson.gz",
            "communes-50m.geojson.gz",
            "Commune boundaries (Etalab, from IGN Admin Express), used for the region outline",
        ),
    ]
}

# Sirene establishments: we don't download the 2.2 GB national file, DuckDB
# reads only the needed columns over HTTP and keeps Île-de-France rows.
# Dataset page: https://www.data.gouv.fr/datasets/5b7ffc618b4c4169d30727e0/
SIRENE_DATASET_ID = "5b7ffc618b4c4169d30727e0"
SIRENE_RESOURCE_TITLE_PREFIX = "Sirene : Fichier StockEtablissement"

# --------------------------------------------------------------------------- #
# Processed outputs
# --------------------------------------------------------------------------- #
SIRENE_IDF = PROCESSED / "sirene_etablissements_idf.parquet"
COMMUNES_IDF = PROCESSED / "communes_idf.parquet"  # GeoParquet
GRID_200M = PROCESSED / "grid_200m_idf.parquet"  # GeoParquet: pop + jobs per cell

# --------------------------------------------------------------------------- #
# Java / R5: the jvm module (importing it starts nothing)
# --------------------------------------------------------------------------- #
from .jvm import DEFAULT_JAVA_HOME, JVM_OPTIONS, import_r5py, setup_java  # noqa: E402, F401


def __getattr__(name: str):
    """Read-only views of the settings module (config.SCENARIO, DEFAULT_JVM_MEMORY)."""
    if name in ("SCENARIO", "DEFAULT_JVM_MEMORY"):
        from .settings import current

        s = current()
        return s.scenario if name == "SCENARIO" else s.runtime.jvm_memory
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
