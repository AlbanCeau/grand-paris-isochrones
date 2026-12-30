"""Isochrone polygons traced from a travel-time grid, and reach curves."""

from __future__ import annotations

from collections.abc import Iterable

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely


def _band_raster(tt_grid: gpd.GeoDataFrame, thresholds: list[int]):
    """Per cell, the index of the first threshold it is within (0..n-1),
    or n when unreachable / outside the grid; as a 2-D array (row 0 = south)."""
    xy = tt_grid.geometry.bounds[["minx", "miny"]].to_numpy()
    x0, y0 = xy.min(axis=0)
    size = tt_grid.geometry.iloc[0].bounds[2] - tt_grid.geometry.iloc[0].bounds[0]
    j = np.rint((xy[:, 0] - x0) / size).astype(int)
    i = np.rint((xy[:, 1] - y0) / size).astype(int)
    tt = tt_grid["travel_time"].to_numpy(dtype=float)
    band = np.searchsorted(np.asarray(thresholds, dtype=float), np.nan_to_num(tt, nan=np.inf), side="left")
    raster = np.full((i.max() + 1, j.max() + 1), len(thresholds), dtype=np.uint8)
    raster[i, j] = band
    return raster, x0, y0, size


def isochrone_polygons(
    tt_grid: gpd.GeoDataFrame,
    thresholds: Iterable[int] = (15, 30, 45, 60, 75, 90),
    *,
    smooth_m: float = 100.0,
    min_area_m2: float = 0.0,
    bands: bool = True,
    upsample: int = 4,
) -> gpd.GeoDataFrame:
    """Isochrone polygons traced from the travel-time raster, and who/what is reachable.

    - ``bands=True`` returns disjoint rings (0-15, 15-30, ...), good for maps;
      ``bands=False`` returns nested "within t minutes" areas.
    - ``smooth_m`` closes notches and gaps narrower than 2 x smooth_m, like a
      buffer out then in. Done on the raster for all thresholds at once (a
      grey-level opening of the band index, upsampled to ``upsample`` pixels
      per cell), then traced with marching squares (contourpy), so bands share
      their edges exactly. Pop/job counts come from the cells, not polygons.
    - ``min_area_m2`` drops tiny isolated fragments (0 keeps all of them, which
      is faithful, since transit reach really is patchy around stations).
    """
    from contourpy import FillType, contour_generator
    from scipy import ndimage

    thresholds = sorted(thresholds)
    n = len(thresholds)
    raster, x0, y0, size = _band_raster(tt_grid, thresholds)
    level = np.kron(raster, np.ones((upsample, upsample), dtype=np.uint8))
    px = size / upsample
    r = int(round(smooth_m / px)) if smooth_m else 0
    if r:
        yy, xx = np.mgrid[-r : r + 1, -r : r + 1]
        disk = xx**2 + yy**2 <= r**2
        # closing every set {level <= k} at once = grey opening of `level`
        level = ndimage.grey_opening(np.pad(level, r, constant_values=n), footprint=disk)[r:-r, r:-r]
    level = np.pad(level, 1, constant_values=n).astype(float)  # closed rings at the border
    xs = x0 + px * (np.arange(level.shape[1]) - 0.5)
    ys = y0 + px * (np.arange(level.shape[0]) - 0.5)
    gen = contour_generator(xs, ys, level, fill_type=FillType.OuterOffset)

    def trace(lo: float, hi: float):
        points, offsets = gen.filled(lo, hi)
        polys = []
        for pts, off in zip(points, offsets):
            rings = [pts[a:b] for a, b in zip(off[:-1], off[1:])]
            poly = shapely.Polygon(rings[0], rings[1:])
            if poly.area > min_area_m2:
                polys.append(poly)
        return shapely.MultiPolygon(polys) if polys else shapely.MultiPolygon()

    reach = tt_grid.dropna(subset=["travel_time"])
    cell_km2 = size * size / 1e6
    rows, prev_t = [], 0
    for k, t in enumerate(thresholds):
        cells = reach[reach["travel_time"] <= t]
        row = {
            "minutes": t,
            "pop_cum": cells["pop"].sum(),
            "jobs_cum": cells["jobs"].sum(),
            "area_km2_cum": len(cells) * cell_km2,
        }
        if bands:
            band = cells[cells["travel_time"] > prev_t]
            row.update(
                label=f"{prev_t}–{t} min",
                pop=band["pop"].sum(),
                jobs=band["jobs"].sum(),
                geometry=trace(k - 0.5, k + 0.5),
            )
        else:
            row.update(label=f"≤ {t} min", geometry=trace(-1.0, k + 0.5))
        rows.append(row)
        prev_t = t
    gdf = gpd.GeoDataFrame(rows, geometry="geometry", crs=tt_grid.crs)
    gdf.attrs.update(tt_grid.attrs)
    return gdf


def reach_curve(tt_grid: gpd.GeoDataFrame, step: int = 5) -> pd.DataFrame:
    """Cumulative population / jobs reachable as a function of travel time."""
    df = tt_grid.dropna(subset=["travel_time"])[["travel_time", "pop", "jobs"]]
    tmax = int(df["travel_time"].max()) if len(df) else 0
    ts = range(step, tmax + step, step)
    return pd.DataFrame(
        {
            "minutes": list(ts),
            "pop": [df.loc[df.travel_time <= t, "pop"].sum() for t in ts],
            "jobs": [df.loc[df.travel_time <= t, "jobs"].sum() for t in ts],
        }
    )
