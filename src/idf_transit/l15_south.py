"""The Line 15 South study (results/l15_south/, scripts/l15_south_*.py): its stations, the live server's
isochrones as arrays in grid order, and the split of destinations into "towards Paris",
"same corridor" and "sideways".

The live server must run (uv run idf-transit live): no bundle is loaded here.

    from idf_transit.l15_south import grid, tt, route, direction_class, stations
"""

from __future__ import annotations

import functools
import json
import urllib.parse
import urllib.request

import numpy as np
import pandas as pd
from pyproj import Transformer

from .census import xy

SERVER = "http://127.0.0.1:8777"
CHATELET = (48.862041, 2.346202)  # lat, lon: the centre the "Paris direction" points to
UNREACHED = 255
PARIS, CORRIDOR, SIDEWAYS = 0, 1, 2
CLASS_NAMES = ["paris", "corridor", "sideways"]
_to_ll = Transformer.from_crs(3035, 4326, always_xy=True)


@functools.cache
def grid() -> pd.DataFrame:
    """The 200 m grid in the server's cell order (census.load_grid), with lat/lon of the
    centres (x, y are the lower-left corners in EPSG:3035: checked against the server)."""
    from .census import load_grid

    g = load_grid()
    g = pd.DataFrame({k: g[k].to_numpy() for k in ("cell_id", "x", "y", "commune", "departement", "pop", "jobs")})
    g["cx"], g["cy"] = g["x"] + 100.0, g["y"] + 100.0
    g["lon"], g["lat"] = _to_ll.transform(g["cx"].to_numpy(), g["cy"].to_numpy())
    return g


def stations() -> pd.DataFrame:
    """Line 15 South's stations in line order (scenarios.sections_for("l15s")): code, name, lat, lon."""
    from . import scenarios

    st = scenarios.stations()
    return st.loc[list(scenarios.sections_for("l15s")[0].stations)].reset_index()


def tt(lat: float, lon: float, scenario: str = "gpe2031", ref: str | None = None, dep: str = "08:00"):
    """Median minutes to every cell (float, NaN = unreached), for ``scenario`` and, when
    given, for ``ref`` from the same point: (minutes, ref_minutes | None, meta)."""
    q = {"lat": lat, "lon": lon, "dep": dep, "scenario": scenario, "ref": ref or scenario,
         "baseline": 1 if ref and ref != scenario else 0}
    with urllib.request.urlopen(f"{SERVER}/api/tt?{urllib.parse.urlencode(q)}", timeout=120) as r:
        body, meta = r.read(), json.loads(r.headers["X-Meta"])
    n = len(grid())
    a = np.frombuffer(body, np.uint8).astype(float)
    a[a == UNREACHED] = np.nan
    return a[:n], (a[n:2 * n] if len(a) >= 2 * n else None), meta


def route(lat: float, lon: float, cell: int, scenario: str = "gpe2031", dep: str = "08:00") -> dict:
    """The median journey's legs to a cell (Bundle.route_to through /api/route)."""
    q = {"lat": lat, "lon": lon, "dep": dep, "scenario": scenario, "cell": int(cell)}
    with urllib.request.urlopen(f"{SERVER}/api/route?{urllib.parse.urlencode(q)}", timeout=120) as r:
        return json.loads(r.read())


def direction_class(lat: float, lon: float, corridor_deg: float = 15.0) -> np.ndarray:
    """Each destination cell's class seen from an origin outside Paris:
    PARIS: the cell is in Paris (département 75);
    CORRIDOR: outside Paris, and within ``corridor_deg`` of the origin's bearing as seen
      from Châtelet (the origin's own radial corridor, inwards or outwards: what a radial
      line through the origin serves; the origin's own neighbourhood is in it);
    SIDEWAYS: outside Paris and more than ``corridor_deg`` away around Châtelet (orbital).
    """
    g = grid()
    cx, cy = xy(*CHATELET)
    ox, oy = xy(lat, lon)
    a0 = np.arctan2(oy - cy, ox - cx)
    a = np.arctan2(g["cy"].to_numpy() - cy, g["cx"].to_numpy() - cx)
    d = np.abs((a - a0 + np.pi) % (2 * np.pi) - np.pi)
    out = np.where(d <= np.radians(corridor_deg), CORRIDOR, SIDEWAYS)
    out[g["departement"].to_numpy() == "75"] = PARIS
    return out
