"""Population and jobs on a canonical 200 m grid (INSEE / ETRS89-LAEA).

Grid
    Every 200 m LAEA cell intersecting Île-de-France, populated or not, so it
    can double as the set of routing destinations. ``cell_id`` follows INSEE's
    convention ``CRS3035RES200mN{y}E{x}`` (lower-left corner, metres).

Population
    INSEE Filosofi 2021 (``ind`` = individuals in fiscal households; excludes
    people living in collective housing such as student residences, care homes
    or prisons, so it totals a few % below the census population).

Jobs
    Census 2023 jobs at place of work, per commune (Paris: per arrondissement),
    spread over geolocated Sirene establishments weighted by their headcount
    bracket. That is a heuristic: it is exact at the commune level and
    plausible inside each commune.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from typing import NamedTuple

import duckdb
import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
import shapely

from .config import (
    COMMUNES_IDF,
    CRS_GRID,
    CRS_LAMBERT93,
    CRS_WGS84,
    GRID_200M,
    GRID_SIZE_M,
    IDF_DEPARTEMENTS,
    SIRENE_IDF,
    SOURCES,
)

log = logging.getLogger(__name__)

# Sirene headcount brackets → representative number of employees.
TRANCHE_EFFECTIFS = {
    "00": 0.0, "01": 1.5, "02": 4.0, "03": 7.5, "11": 15.0, "12": 35.0,
    "21": 75.0, "22": 150.0, "31": 225.0, "32": 375.0, "41": 750.0,
    "42": 1500.0, "51": 3500.0, "52": 7500.0, "53": 12000.0,
}  # fmt: skip
# Establishments without employees (micro-entrepreneurs, liberal professions…)
# still represent some work, but many are registered at a home address.
NON_EMPLOYER_WEIGHT = 0.25
# Activities that are mostly paper entities: property-holding companies (SCI),
# holdings. They get zero weight unless they declare employees.
SHELL_NAF = ("68.20A", "68.20B", "64.20Z", "68.10Z")


def cell_id(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    return np.char.add(
        np.char.add("CRS3035RES200mN", y.astype(np.int64).astype(str)),
        np.char.add("E", x.astype(np.int64).astype(str)),
    )


def snap(v: np.ndarray) -> np.ndarray:
    return (np.floor(np.asarray(v) / GRID_SIZE_M) * GRID_SIZE_M).astype(np.int64)


# --------------------------------------------------------------------------- #
# Administrative boundaries
# --------------------------------------------------------------------------- #
def build_communes() -> gpd.GeoDataFrame:
    src = SOURCES["communes"].path
    deps = ", ".join(f"'{d}'" for d in IDF_DEPARTEMENTS)
    com = pyogrio.read_dataframe(
        f"/vsigzip/{src}", columns=["code", "nom", "departement"], where=f"departement IN ({deps})"
    )
    com = com.to_crs(CRS_GRID)
    COMMUNES_IDF.parent.mkdir(parents=True, exist_ok=True)
    com.to_parquet(COMMUNES_IDF)
    log.info("✓ %d communes → %s", len(com), COMMUNES_IDF.name)
    return com


def load_communes() -> gpd.GeoDataFrame:
    if not COMMUNES_IDF.exists():
        return build_communes()
    return gpd.read_parquet(COMMUNES_IDF)


# --------------------------------------------------------------------------- #
# Grid
# --------------------------------------------------------------------------- #
def empty_grid(region: shapely.Geometry) -> gpd.GeoDataFrame:
    """All 200 m cells intersecting ``region`` (EPSG:3035)."""
    minx, miny, maxx, maxy = region.bounds
    xs = np.arange(snap(minx), maxx, GRID_SIZE_M)
    ys = np.arange(snap(miny), maxy, GRID_SIZE_M)
    X, Y = (a.ravel() for a in np.meshgrid(xs, ys))
    boxes = shapely.box(X, Y, X + GRID_SIZE_M, Y + GRID_SIZE_M)
    shapely.prepare(region)
    keep = shapely.intersects(region, boxes)
    g = gpd.GeoDataFrame(
        {"cell_id": cell_id(X[keep], Y[keep]), "x": X[keep], "y": Y[keep]},
        geometry=boxes[keep],
        crs=CRS_GRID,
    )
    return g


def population(region_bounds_l93: tuple[float, float, float, float]) -> pd.DataFrame:
    path = SOURCES["filosofi"].path.with_suffix("") / "carreaux_200m_met.gpkg"
    cols = ["idcar_200m", "ind", "men", "men_pauv", "ind_snv", "ind_0_17", "ind_65p"]
    ages = ["ind_0_3", "ind_4_5", "ind_6_10", "ind_11_17", "ind_65_79", "ind_80p"]
    df = pyogrio.read_dataframe(
        path,
        columns=cols[:5] + ages,
        bbox=region_bounds_l93,
        read_geometry=False,
    )
    df["ind_0_17"] = df[["ind_0_3", "ind_4_5", "ind_6_10", "ind_11_17"]].sum(axis=1)
    df["ind_65p"] = df[["ind_65_79", "ind_80p"]].sum(axis=1)
    return df[cols].rename(
        columns={
            "idcar_200m": "cell_id",
            "ind": "pop",
            "men": "households",
            "men_pauv": "households_poor",
            "ind_snv": "income_sum",  # sum of standard of living (€/yr), for medians use the doc
            "ind_0_17": "pop_0_17",
            "ind_65p": "pop_65p",
        }
    )


def census_jobs() -> pd.Series:
    """Jobs at place of work (census 2023) by commune / Paris arrondissement."""
    rp = pd.read_parquet(SOURCES["rp_emploi"].path)
    m = (
        rp["GEO_OBJECT"].isin(["COM", "ARM"])
        & (rp["TIME_PERIOD"].astype(str).str[:4] == "2023")
        & (rp["AGE"] == "_T")
        & (rp["EMPFORM"] == "_T")
        & (rp["SEX"] == "_T")
        & (rp["WKTIME"] == "_T")
        & rp["GEO"].astype(str).str[:2].isin(IDF_DEPARTEMENTS)
    )
    s = rp.loc[m].set_index(rp.loc[m, "GEO"].astype(str))["OBS_VALUE"]
    s = s.drop(index=["75056"], errors="ignore")  # Paris = sum of its arrondissements
    return s.groupby(level=0).sum()


def jobs(grid: gpd.GeoDataFrame, communes: gpd.GeoDataFrame) -> pd.Series:
    """Allocate census job totals to cells through Sirene establishments."""
    shell = ", ".join(f"'{n}'" for n in SHELL_NAF)
    est = duckdb.execute(
        f"""
        SELECT code_commune, tranche_effectifs AS tranche, naf, x_l93, y_l93
        FROM '{SIRENE_IDF}'
        WHERE NOT (coalesce(tranche_effectifs, 'NN') IN ('NN', '00') AND naf IN ({shell}))
        """
    ).df()
    w = est["tranche"].map(TRANCHE_EFFECTIFS)
    est["w"] = w.where(w > 0, NON_EMPLOYER_WEIGHT)

    # Locate: Lambert-93 → LAEA → cell
    located = est.dropna(subset=["x_l93", "y_l93"]).copy()
    pts = gpd.GeoSeries(gpd.points_from_xy(located.x_l93, located.y_l93), crs=CRS_LAMBERT93).to_crs(CRS_GRID)
    located["cell_id"] = cell_id(snap(pts.x.values), snap(pts.y.values))

    totals = census_jobs()
    wsum = located.groupby("code_commune")["w"].sum()
    scale = (totals / wsum).replace([np.inf], np.nan)
    located["jobs"] = located["w"] * located["code_commune"].map(scale)

    # Communes with census jobs but no located establishment: put the jobs on
    # the cell containing a point inside the commune.
    missing = totals.index.difference(wsum.index)
    if len(missing):
        com = communes.set_index("code")
        rows = []
        for code in missing:
            # Paris arrondissements are not separate polygons: fall back to Paris
            geom = com.geometry.get(code, com.geometry.get("75056" if code.startswith("751") else code))
            if geom is None:
                log.warning("No geometry for commune %s (%.0f jobs dropped)", code, totals[code])
                continue
            p = geom.representative_point()
            rows.append({"cell_id": cell_id(snap([p.x]), snap([p.y]))[0], "jobs": totals[code]})
        located = pd.concat([located, pd.DataFrame(rows)], ignore_index=True)
        log.info("%d communes had no located establishment → jobs placed at a point inside", len(missing))

    unmatched = located["jobs"].isna().sum()
    if unmatched:
        log.info("%d establishments in communes without census total (ignored)", unmatched)
    by_cell = located.groupby("cell_id")["jobs"].sum()
    outside = by_cell.index.difference(grid["cell_id"])
    if len(outside):
        log.info("%.0f jobs fall in cells outside the region grid (dropped)", by_cell[outside].sum())
    return by_cell


def build_grid() -> gpd.GeoDataFrame:
    communes = load_communes()
    region = shapely.union_all(communes.geometry.values)
    grid = empty_grid(region)
    log.info("Grid: %s cells of %d m", f"{len(grid):,}", GRID_SIZE_M)

    # Commune of each cell (by centroid; cells on the border take the nearest)
    cent = gpd.GeoDataFrame(grid[["cell_id"]], geometry=grid.geometry.centroid, crs=CRS_GRID)
    j = gpd.sjoin_nearest(cent, communes[["code", "departement", "geometry"]], how="left")
    j = j[~j.index.duplicated()]
    grid["commune"] = j["code"].values
    grid["departement"] = j["departement"].values

    region_l93 = gpd.GeoSeries([region], crs=CRS_GRID).to_crs(CRS_LAMBERT93).total_bounds
    pop = population(tuple(region_l93))
    grid = grid.merge(pop, on="cell_id", how="left")
    lost = pop.loc[~pop.cell_id.isin(grid.cell_id), "pop"].sum()
    log.info("Population: %s in grid (%s in bbox cells outside the region)", f"{grid['pop'].sum():,.0f}", f"{lost:,.0f}")

    grid = grid.merge(jobs(grid, communes).rename("jobs"), left_on="cell_id", right_index=True, how="left")
    num = ["pop", "households", "households_poor", "income_sum", "pop_0_17", "pop_65p", "jobs"]
    grid[num] = grid[num].fillna(0.0)
    log.info("Jobs: %s in grid", f"{grid['jobs'].sum():,.0f}")

    GRID_200M.parent.mkdir(parents=True, exist_ok=True)
    grid.to_parquet(GRID_200M)
    log.info("✓ %s", GRID_200M)
    return grid


@lru_cache(maxsize=1)
def load_grid() -> gpd.GeoDataFrame:
    if not GRID_200M.exists():
        return build_grid()
    return gpd.read_parquet(GRID_200M)


class GridIndex(NamedTuple):
    ix: np.ndarray  # column of each cell (load_grid() order), 0 = west
    iy: np.ndarray  # row of each cell, 0 = south
    x0: float  # lower-left corner of the lattice, EPSG:3035
    y0: float


@lru_cache(maxsize=1)
def grid_index() -> GridIndex:
    """Each cell's column and row on the 200 m lattice, from the grid's lower-left corner."""
    b = load_grid().geometry.bounds
    x0, y0 = b.minx.min(), b.miny.min()
    ix = ((b.minx - x0) // GRID_SIZE_M).astype(int).to_numpy()
    iy = ((b.miny - y0) // GRID_SIZE_M).astype(int).to_numpy()
    for a in (ix, iy):
        a.flags.writeable = False  # shared by every caller
    return GridIndex(ix, iy, x0, y0)


@lru_cache(maxsize=1)
def _to_grid_crs():
    import pyproj

    return pyproj.Transformer.from_crs(CRS_WGS84, CRS_GRID, always_xy=True)


def xy(lat, lon):
    """WGS84 latitude, longitude (scalars or arrays) to the grid's EPSG:3035 x, y in metres."""
    return _to_grid_crs().transform(lon, lat)


def cell_at(lat: float, lon: float) -> int | None:
    """The grid cell (load_grid() order) under a point, or None outside the grid."""
    ix, iy, x0, y0 = grid_index()
    x, y = xy(lat, lon)
    hit = np.flatnonzero((ix == int((x - x0) // GRID_SIZE_M)) & (iy == int((y - y0) // GRID_SIZE_M)))
    return int(hit[0]) if len(hit) else None

