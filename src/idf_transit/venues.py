"""Going-out venues (bars, concert halls, theatres, cinemas, museums...) on the 200 m grid.

Two sources:
- OpenStreetMap (the Île-de-France extract): amenity bar, pub, nightclub, theatre,
  cinema, arts_centre, music_venue, concert_hall; tourism museum (nodes and the
  centroids of ways, cached in data/processed/osm_venues.parquet);
- Sirene establishments by NAF code (``SIRENE_KINDS``; the going-out set,
  ``GOING_OUT_SIRENE``, leaves restaurants out).

Used by scripts/venues.py, venue_premium.py, venue_density.py and venue_map.py.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .census import grid_index
from .config import CRS_GRID, PROCESSED, SIRENE_IDF, SOURCES

OSM_KINDS = {"bar": "bar", "pub": "bar", "nightclub": "nightclub", "theatre": "theatre", "cinema": "cinema",
             "arts_centre": "arts centre", "music_venue": "music venue", "concert_hall": "music venue"}
SIRENE_KINDS = {"56.30Z": "drinking places (56.30Z)", "90.04Z": "performance venues (90.04Z)",
                "59.14Z": "cinemas (59.14Z)", "91.02Z": "museums (91.02Z)", "56.10A": "restaurants (56.10A)"}
GOING_OUT_SIRENE = ["56.30Z", "90.04Z", "59.14Z", "91.02Z"]
OSM_CACHE = PROCESSED / "osm_venues.parquet"


def osm_venues() -> pd.DataFrame:
    """OpenStreetMap venues: kind, lat, lon, name (cached)."""
    if OSM_CACHE.exists():
        return pd.read_parquet(OSM_CACHE)
    import osmium

    rows = []

    class H(osmium.SimpleHandler):
        def kind(self, tags):
            a = tags.get("amenity")
            if a in OSM_KINDS:
                return OSM_KINDS[a]
            if tags.get("tourism") == "museum":
                return "museum"
            return None

        def node(self, n):
            k = self.kind(n.tags)
            if k and n.location.valid():
                rows.append((k, n.location.lat, n.location.lon, n.tags.get("name", "")))

        def way(self, w):
            k = self.kind(w.tags)
            if k:
                pts = [(nd.lat, nd.lon) for nd in w.nodes if nd.location.valid()]
                if pts:
                    la, lo = np.mean(pts, axis=0)
                    rows.append((k, la, lo, w.tags.get("name", "")))

    H().apply_file(str(SOURCES["osm"].path), locations=True)
    df = pd.DataFrame(rows, columns=["kind", "lat", "lon", "name"])
    df.to_parquet(OSM_CACHE)
    return df


def sirene_venues(kinds) -> pd.DataFrame:
    """Sirene establishments with one of the NAF codes: naf, x_l93, y_l93."""
    sir = pd.read_parquet(SIRENE_IDF, columns=["naf", "x_l93", "y_l93"])
    return sir[sir.naf.isin(kinds)].dropna()


def cell_of(g, x, y) -> np.ndarray:
    """Grid index of the 200 m cell under each EPSG:3035 point, -1 outside the grid.
    ``g`` is ``load_grid()``."""
    ix, iy, minx, miny = grid_index()
    if len(ix) != len(g):
        raise ValueError("cell_of takes load_grid()")
    lookup = np.full((iy.max() + 1, ix.max() + 1), -1, np.int64)
    lookup[iy, ix] = np.arange(len(g))
    i, j = np.floor((x - minx) / 200).astype(np.int64), np.floor((y - miny) / 200).astype(np.int64)
    ok = (i >= 0) & (j >= 0) & (i < lookup.shape[1]) & (j < lookup.shape[0])
    out = np.full(len(x), -1, np.int64)
    out[ok] = lookup[j[ok], i[ok]]
    return out


def counts(g) -> dict[str, np.ndarray]:
    """Going-out venues per grid cell, by source ("osm", "sirene")."""
    import pyproj

    n = len(g)
    to_grid = pyproj.Transformer.from_crs("EPSG:4326", CRS_GRID, always_xy=True)
    osm = osm_venues()
    c = cell_of(g, *to_grid.transform(osm.lon.to_numpy(), osm.lat.to_numpy()))
    out = {"osm": np.bincount(c[c >= 0], minlength=n)}
    sir = sirene_venues(GOING_OUT_SIRENE)
    l93 = pyproj.Transformer.from_crs("EPSG:2154", CRS_GRID, always_xy=True)
    c = cell_of(g, *l93.transform(sir.x_l93.to_numpy(), sir.y_l93.to_numpy()))
    out["sirene"] = np.bincount(c[c >= 0], minlength=n)
    return out


def banded_ratio(value, inside, size, weights=None, bands=10) -> tuple[float, float, float, float]:
    """Mean of ``value`` inside / outside, raw and within quantile bands of ``size``
    (band-weighted: each band weighs as its cells inside; bands with no cell outside
    skipped). Returns (raw ratio, banded ratio, mean inside, mean outside)."""
    w = np.ones(len(value)) if weights is None else weights
    raw = (np.average(value[inside], weights=w[inside]), np.average(value[~inside], weights=w[~inside]))
    edges = np.unique(np.quantile(size, np.linspace(0, 1, bands + 1)))
    b = np.clip(np.searchsorted(edges, size, side="right") - 1, 0, len(edges) - 2)
    num = den = 0.0
    for k in range(len(edges) - 1):
        i, o = inside & (b == k), ~inside & (b == k)
        if i.sum() == 0 or o.sum() == 0 or w[o].sum() == 0:
            continue
        vi, vo = np.average(value[i], weights=w[i]), np.average(value[o], weights=w[o])
        num += w[i].sum() * vi
        den += w[i].sum() * vo
    return raw[0] / raw[1] if raw[1] else np.inf, num / den if den else np.inf, raw[0], raw[1]


def spearman(x, y) -> float:
    rx, ry = pd.Series(x).rank().to_numpy(), pd.Series(y).rank().to_numpy()
    return float(np.corrcoef(rx, ry)[0, 1])
