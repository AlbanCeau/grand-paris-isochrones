"""The map's cell raster, shared by the live server and the static site: the Web Mercator
canvas over the 200 m grid (pixel -> cell index), the lattice fit of the page's smooth drawing,
and the encoding of minutes as one byte per cell."""

from __future__ import annotations

import numpy as np
import pyproj

from .census import grid_index, load_grid
from .config import CRS_GRID, CRS_WGS84

PIXEL_M = 100  # ground size of a canvas pixel (cells are 200 m)
MAX_MINUTES = 120  # routing limit; 255 = not reachable within it
UNREACHED_BYTE = 255


def raster_index(pixel_m: float = PIXEL_M) -> dict:
    """Web Mercator canvas over the grid: for each pixel (row 0 = north), the
    index of the 200 m cell under its centre in ``load_grid()`` order, or
    n_cells when there is none."""
    grid = load_grid()
    b = grid.geometry.bounds
    ix, iy, minx, miny = grid_index()
    n = len(grid)
    lookup = np.full((iy.max() + 1, ix.max() + 1), n, np.uint32)
    lookup[iy, ix] = np.arange(n, dtype=np.uint32)

    to_merc = pyproj.Transformer.from_crs(CRS_GRID, "EPSG:3857", always_xy=True)
    to_laea = pyproj.Transformer.from_crs("EPSG:3857", CRS_GRID, always_xy=True)
    to_ll = pyproj.Transformer.from_crs("EPSG:3857", CRS_WGS84, always_xy=True)
    maxx, maxy = b.maxx.max(), b.maxy.max()
    edge = np.linspace(0, 1, 200)
    ex = np.r_[minx + edge * (maxx - minx), np.full(200, maxx), maxx - edge * (maxx - minx), np.full(200, minx)]
    ey = np.r_[np.full(200, miny), miny + edge * (maxy - miny), np.full(200, maxy), maxy - edge * (maxy - miny)]
    mx, my = to_merc.transform(ex, ey)
    x0, x1, y0, y1 = mx.min(), mx.max(), my.min(), my.max()
    lat_c = np.radians(48.85)
    px = pixel_m / np.cos(lat_c)  # mercator metres per pixel at IDF's latitude
    width, height = int(np.ceil((x1 - x0) / px)), int(np.ceil((y1 - y0) / px))
    x1, y0 = x0 + width * px, y1 - height * px
    cx = x0 + (np.arange(width) + 0.5) * px
    cy = y1 - (np.arange(height) + 0.5) * px
    X, Y = np.meshgrid(cx, cy)
    E, N = to_laea.transform(X.ravel(), Y.ravel())
    i = np.floor((E - minx) / 200).astype(np.int64)
    j = np.floor((N - miny) / 200).astype(np.int64)
    inside = (i >= 0) & (j >= 0) & (i < lookup.shape[1]) & (j < lookup.shape[0])
    index = np.full(len(E), n, np.uint32)
    index[inside] = lookup[j[inside], i[inside]]
    (w_lon, e_lon), (s_lat, n_lat) = to_ll.transform([x0, x1], [y0, y1])
    return {"index": index, "width": width, "height": height, "n_cells": n,
            "corners": [[w_lon, n_lat], [e_lon, n_lat], [e_lon, s_lat], [w_lon, s_lat]],
            "lattice": lattice_fit(minx, miny, lookup.shape[1], lookup.shape[0], (x0, x1, y0, y1))}


LATTICE_DEGREE = 4


def lattice_fit(minx: float, miny: float, lw: int, lh: int, merc_box: tuple) -> dict:
    """For the page's smooth drawing (a WebGL shader): the 200 m lattice position of a point
    from its MapLibre world coordinates (Web Mercator, 0..1, y down), as a polynomial in
    coordinates normalised to -1..1 over the raster: u, v such that cell (ix, iy)'s centre is
    at (ix, iy). Least squares on a 200 x 200 sample; ``err_m``: its largest error, metres."""
    to_laea = pyproj.Transformer.from_crs("EPSG:3857", CRS_GRID, always_xy=True)
    x0, x1, y0, y1 = merc_box
    C = 2 * np.pi * 6378137.0
    wx = lambda X: X / C + 0.5  # mercator metres -> world units
    wy = lambda Y: 0.5 - Y / C
    ax, bx = (wx(x0) + wx(x1)) / 2, (wx(x1) - wx(x0)) / 2
    ay, by = (wy(y0) + wy(y1)) / 2, (wy(y0) - wy(y1)) / 2
    g = np.linspace(-1, 1, 200)
    NX, NY = np.meshgrid(g, g)
    X, Y = (NX.ravel() * bx + ax - 0.5) * C, (0.5 - (NY.ravel() * by + ay)) * C
    E, N = to_laea.transform(X, Y)
    u, v = (E - minx) / 200 - 0.5, (N - miny) / 200 - 0.5
    terms = [(i, j) for i in range(LATTICE_DEGREE + 1) for j in range(LATTICE_DEGREE + 1 - i)]
    A = np.stack([NX.ravel() ** i * NY.ravel() ** j for i, j in terms], axis=1)
    cu = np.linalg.lstsq(A, u, rcond=None)[0]
    cv = np.linalg.lstsq(A, v, rcond=None)[0]
    err = 200 * max(np.abs(A @ cu - u).max(), np.abs(A @ cv - v).max())
    return {"center": [ax, ay], "half": [bx, by], "terms": terms, "cu": cu.tolist(), "cv": cv.tolist(),
            "width": int(lw), "height": int(lh), "err_m": round(float(err), 3)}
