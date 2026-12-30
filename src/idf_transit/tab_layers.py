"""The map tabs' precomputed layers (one-hour city, reach, time to reach, markers, cells outside
the network, bus lines) and the list of networks offered. Served by the live server (live.py,
built on first request) and written once by the static site (static_site.py). The city, the
residents and the jobs are those of the network with its delays (as_run.py, ticket #65): `idf-transit access-maps`,
or on the published timetable when the map doesn't count them (settings.map_delays: --no-delays, IDF_MAP_DELAYS=0)."""

from __future__ import annotations

import json
import threading
from functools import lru_cache

import numpy as np

from .census import grid_index, load_grid
from .config import CRS_GRID, CRS_WGS84
from .raster import MAX_MINUTES
from .settings import map_delays

REACH_STEPS = list(range(5, MAX_MINUTES + 1, 5))  # slider minutes for the reach maps
REACH_UNIT = 1000  # reach values sent in thousands (uint16)
NEAR_MISS_MAX = 15



def bus_lines_geojson() -> str:
    """Bus routes for the map (layers.build_bus_lines), simplified to 30 m: tiled with the other static layers
    (vector_tiles.page_tiles)."""
    import shapely

    from .layers import load_bus_lines

    g = load_bus_lines().to_crs(CRS_GRID)
    g["geometry"] = g.geometry.simplify(30)
    g = g.to_crs(CRS_WGS84)
    g["geometry"] = shapely.set_precision(g.geometry.values, 1e-5)
    return g[["name", "color", "geometry"]].to_json(drop_id=True)


def scenario_list() -> list[dict]:
    """The map's networks (current first), built or not ("built": a network not built yet is built on the
    live server the first time it is chosen, under a minute), and what each tab has for them: one-hour city
    computed, share of cells with reach curves."""
    from . import allpairs, scenarios

    def info(n):
        built = scenarios.available(n)
        f = allpairs.path_for(allpairs.settings(scenario=n, delays=map_delays())) / "reach_done.npy" if built else None  # creates nothing
        return {"id": n, "label": scenarios.LABELS.get(n, n), "built": built,
                "city": (scenarios.onehour_dir(n, delays=map_delays()) / "cells.csv").exists(),
                "reach": round(float(np.load(f).mean()), 3) if f is not None and f.exists() else 0.0}

    out = []
    for n in scenarios.MAP_NETWORKS:
        sf = f"{n}-stepfree"  # its step-free version (a toggle in the page)
        out.append(info(n) | {"stepfree": info(sf) if scenarios.known(sf) else None,
                              "when": scenarios.WHEN.get(n, ""), "lines": scenarios.new_lines(n)})
    return out


CITY_MINUTES = (45, 60, 75, 90)  # the city tab's time budgets (scripts/one_hour_city.py --minutes)


def available(scenario: str = "current") -> dict:
    """Which tabs have their data for a network: the city's time budgets computed (scripts/one_hour_city.py)
    and whether its reach curves exist (idf-transit allpairs). The live page greys out the other tabs;
    ``idf-transit access-maps`` computes both."""
    from . import allpairs, scenarios

    if not scenarios.known(scenario):
        return {"city": [], "reach": False}
    city = [m for m in CITY_MINUTES if (scenarios.onehour_dir(scenario, minutes=m, delays=map_delays()) / "cells.csv").exists()]
    done = allpairs.path_for(allpairs.settings(scenario=scenario, delays=map_delays())) / "reach_done.npy"
    # every row's curve: a matrix stopped part way (resumable) is not one yet, access-maps goes on computing it
    reach = (scenario == "current" or scenarios.available(scenario)) and done.exists() and bool(np.load(done).all())
    return {"city": city, "reach": bool(reach)}


def onehour_layer(scenario: str = "current", minutes: int = 60) -> tuple[bytes, dict] | None:
    """For the one-hour city tab: one byte per grid cell (0 = not populated,
    1 = in the set, 1 + k = k minutes short for k = 1..15, 17 = further out or
    not evaluated), then a float32 per grid cell (residents of the set it
    conflicts with, -1 if none or unknown). Plus the summary (outputs/onehour/,
    or outputs/onehour/<scenario>/; another time budget than 60 min: its <minutes>min/
    subfolder)."""
    import pandas as pd

    from . import scenarios

    if not scenarios.known(scenario):
        return None
    d = scenarios.onehour_dir(scenario, minutes=minutes, delays=map_delays())
    if not (d / "cells.csv").exists():
        return None
    cells = pd.read_csv(d / "cells.csv")
    summary = json.loads((d / "summary.json").read_text())
    n = len(load_grid())
    out = np.zeros(n, np.uint8)
    short = cells.minutes_short.to_numpy()
    v = np.where(cells.in_set, 1, np.where((short >= 1) & (short <= NEAR_MISS_MAX), 1 + short, NEAR_MISS_MAX + 2))
    out[cells.cell.to_numpy()] = v
    conflicting = np.full(n, -1, np.float32)  # residents of the set a near miss is incompatible with
    conflicting[cells.cell.to_numpy()] = cells.conflicting_residents.fillna(-1).to_numpy()
    return out.tobytes() + conflicting.tobytes(), summary


REACH_WHAT = ("pop", "jobs")
REACH_ABSENT = 0xFFFF  # a routed cell without curves yet (a network computed in part: the live server's only)
# A piece of the reach layer (reach_piece): "pop-45", residents within 45 min of each routed cell; "pop-45-outside",
# the same for the cells outside the network
REACH_PARTS = {f"{what}-{t}{o}": (w, s, bool(o)) for o in ("", "-outside") for w, what in enumerate(REACH_WHAT)
               for s, t in enumerate(REACH_STEPS)}
_REACH_LOCK = threading.Lock()  # requests come several at once: a layer is built once


def _reach_dir(scenario: str):
    """The folder of a network's reach curves, None when there are none."""
    from . import allpairs, scenarios

    if not scenarios.known(scenario) or not (scenario == "current" or scenarios.available(scenario)):
        return None
    d = allpairs.path_for(allpairs.settings(scenario=scenario, delays=map_delays()))
    return d if (d / "reach_done.npy").exists() else None


def _reach_base(scenario: str) -> str | None:
    """The network a future one's pieces are differences from: today's, step-free against step-free (at 45 min 13 KB
    instead of 83 for 2031; 77 for a step-free network against the walker's, 72 alone: ticket #86)."""
    from .step_free import SUFFIX

    base = "current" + SUFFIX if scenario.endswith(SUFFIX) else "current"
    return None if scenario == base else base


def reach_layer(scenario: str = "current", log_ratio: float | None = None) -> tuple[np.ndarray, dict] | None:
    """Residents and jobs reachable from each routed cell (allpairs.routed_cells, in grid order: the cells fill_layer
    doesn't list) within each slider step: uint16 thousands [pop|jobs][step][cell], REACH_ABSENT where not computed
    (all are once ``idf-transit allpairs`` has run for the scenario; before that, the rows other computations needed),
    with the metadata. The last few layers read are kept.
    ``log_ratio`` (the static site's rounded export): each value v > 0 as the code round(log(v) / log(r)) + 1 (0 stays
    0), back as round(r ** (code - 1)) thousands (55-reach.js), within ±(r - 1) / 2 of the exact value; "log" in the
    metadata."""
    d, base = _reach_dir(scenario), _reach_base(scenario)
    if d is None:
        return None
    dirs = (d, base and _reach_dir(base))
    stamp = tuple(tuple((f.name, f.stat().st_mtime_ns) for f in sorted(x.glob("reach*_done.npy"))) if x else () for x in dirs)
    with _REACH_LOCK:
        return _reach_table(scenario, log_ratio, stamp)


def _reach_done(scenario: str) -> tuple:
    """A network's reach curves: its matrix's and the cells' beyond it (allpairs.extra_reach) once complete, as
    [(cells, curves, rows done)], and whether every routed cell has its own."""
    from . import allpairs

    mx = allpairs.Matrix.open(scenario, delays=map_delays())
    extra = allpairs.extra_reach(mx)
    sets = [(allpairs.cells(), mx.reach, np.asarray(mx.reach_done))] + [(x.cells, x.reach, x.done) for x in extra if x.done.all()]
    return sets, bool(mx.reach_done.all()) and len(sets) == 1 + len(extra)


@lru_cache(maxsize=4)  # 15 MB each
def _reach_table(scenario: str, log_ratio: float | None, stamp: tuple) -> tuple[np.ndarray, dict] | None:
    """reach_layer's, once for a state of the files (``stamp``)."""
    (sets, whole), routed = _reach_done(scenario), np.flatnonzero(_outside()["inside"])
    done = sets[0][2]
    if not done.any():
        return None
    steps = np.array(REACH_STEPS) - 1  # reach[:, :, t] counts "< t + 1"
    table = np.full((2, len(steps), len(routed)), REACH_ABSENT, np.uint16)
    for cells, reach, ok in sets:
        rows = np.flatnonzero(ok)
        v = np.round(np.asarray(reach[rows])[:, :, steps] / REACH_UNIT).clip(0, REACH_ABSENT - 1)
        if log_ratio:
            v = np.where(v > 0, np.round(np.log(np.maximum(v, 1)) / np.log(log_ratio)) + 1, 0)
        table[:, :, np.searchsorted(routed, cells[rows])] = v.astype(np.uint16).transpose(1, 2, 0)
    table.setflags(write=False)
    base = _reach_base(scenario)
    if not (whole and base and _reach_dir(base) and _reach_done(base)[1]):
        base = None
    return table, {"n": len(routed), "steps": REACH_STEPS, "unit": REACH_UNIT, "scenario": scenario, "base": base,
                   "coverage": round(float(done.mean()), 3), "matrix_cells": int(len(done)),
                   **({"log": log_ratio} if log_ratio else {})}


def _reach_outside(table: np.ndarray, w: int, s: int, log_ratio: float | None) -> np.ndarray:
    """Thousands reachable from each cell outside the network within step ``s``: its nearest routed cell's within the
    step less the walk, linear between steps (uint16; the same figures as 55-reach.js reachOutside)."""
    from math import floor

    o, steps = _outside(), np.array(REACH_STEPS)
    k, t = o["near_routed"], steps[s] - o["walk"] / 10
    j = np.maximum(np.searchsorted(steps, t) - 1, 0)  # the last step before t
    code = table[w]
    top = int(code[code != REACH_ABSENT].max(initial=0))
    val = np.array([0] + [floor(log_ratio ** c + 0.5) for c in range(top)] if log_ratio else range(top + 1), np.float64)
    at = lambda i: val[np.minimum(code[i, k], top)]  # noqa: E731
    lo, hi = at(j), at(np.minimum(j + 1, s))
    v = np.where(t <= 0, 0, np.where(t <= steps[0], at(0) * t / steps[0], lo + (t - steps[j]) / 5 * (hi - lo)))
    return np.where(code[0, k] == REACH_ABSENT, REACH_ABSENT, np.floor(v + 0.5)).astype(np.uint16)


def reach_piece(scenario: str, part: str, log_ratio: float | None = None) -> tuple[bytes, dict] | None:
    """One piece of a network's reach layer (REACH_PARTS), what the page asks for one at a time (55-reach.js, ticket
    #86): uint16 per cell, the low bytes then the high ones (15 % smaller once compressed), minus the same piece of
    the metadata's "base" when there is one (modulo 2**16). The routed cells' are reach_layer's values or codes. The
    outside cells' are plain thousands: the page works them out itself once it has the shorter steps, and asks for
    them only before that."""
    layer = reach_layer(scenario, log_ratio)
    if layer is None:
        return None
    w, s, outside = REACH_PARTS[part]
    cut = lambda table: _reach_outside(table, w, s, log_ratio) if outside else table[w, s]  # noqa: E731
    v, meta = cut(layer[0]), layer[1]
    if meta["base"]:
        v = v - cut(reach_layer(meta["base"], log_ratio)[0])
    return v.astype("<u2").view(np.uint8).reshape(-1, 2).T.tobytes(), meta


@lru_cache(maxsize=1)
def _intramuros_cells() -> np.ndarray:
    """Grid cells whose centre lies inside the périphérique (scripts/paris_inaccessibility.py's ring)."""
    import shapely
    from shapely.ops import polygonize, unary_union

    from . import layers

    roads = layers.load_roads().to_crs(CRS_GRID)
    ring = roads[roads["name"].fillna("").str.contains("Périphérique")]
    polys = sorted(polygonize(unary_union(ring.geometry.buffer(30)).boundary), key=lambda p: -p.area)
    inside = next(p for p in polys if p.area < 120e6)
    cen = load_grid().geometry.centroid
    return shapely.contains_xy(inside, cen.x.to_numpy(), cen.y.to_numpy())


def markers_layer(scenario: str = "current") -> dict | None:
    """The map's accessibility markers for one network, from its reach curves (populated cells):
    the most accessible point (most residents within 45 min), the same outside Paris, and the least
    accessible place in Paris intra-muros (fewest residents within 30 min; cells with 50+ residents
    and 5+ such neighbours, ranked by the median of the cell and its 8 neighbours, as
    scripts/paris_inaccessibility.py). GeoJSON, as webmap.markers_payload."""
    from . import allpairs, layers, scenarios

    if not scenarios.known(scenario) or not (scenario == "current" or scenarios.available(scenario)):
        return None
    folder = allpairs.path_for(allpairs.settings(scenario=scenario, delays=map_delays()))
    if not (folder / "reach_done.npy").exists() or not np.load(folder / "reach_done.npy").all():
        return None
    mx = allpairs.Matrix.open(scenario, delays=map_delays())
    g = load_grid()
    c = allpairs.cells()
    r = {T: np.asarray(mx.reach[:, 0, T - 1], float) for T in (30, 45, 60)}
    j45 = np.asarray(mx.reach[:, 1, 44], float)
    pop = g["pop"].to_numpy(float)[c]
    tot = float(g["pop"].sum())
    dep = g["departement"].astype(str).to_numpy()[c]
    ll = g.geometry.centroid.to_crs(CRS_WGS84)
    lat, lon = ll.y.to_numpy()[c], ll.x.to_numpy()[c]
    label = scenarios.LABELS.get(scenario, scenario)

    def best(mask, name):
        k = int(np.flatnonzero(mask)[np.argmax(r[45][mask])])
        return {"kind": "best", "name": f"{name} ({label})", "lat": round(lat[k], 6), "lon": round(lon[k], 6),
                "lines": [f"{r[T][k] / 1e6:.2f} M residents ({100 * r[T][k] / tot:.0f}%) within {T} min" for T in (30, 45, 60)]
                + [f"{j45[k] / 1e6:.2f} M jobs within 45 min", "most residents within 45 min, among populated cells"]}

    out = [best(pop > 0, "Most accessible point"), best((pop > 0) & (dep != "75"), "Most accessible point outside Paris")]
    intra = _intramuros_cells()[c] & (pop >= 50) & (r[30] > 0)
    ix, iy, _, _ = grid_index()
    pos = {(int(ix[cc]), int(iy[cc])): k for k, cc in enumerate(c) if intra[k]}
    nb_med, n_nb = np.full(len(c), np.inf), np.zeros(len(c), int)
    for (x, y), k in pos.items():
        vals = [r[30][pos[(x + dx, y + dy)]] for dx in (-1, 0, 1) for dy in (-1, 0, 1) if (x + dx, y + dy) in pos]
        n_nb[k] = len(vals) - 1
        nb_med[k] = np.median(vals)
    ok = intra & (n_nb >= 5)
    k = int(np.flatnonzero(ok)[np.argmin(nb_med[ok])])
    st = layers.load_stations().to_crs(CRS_GRID)
    cen = g.geometry.centroid.iloc[c[k]]
    dist = np.hypot(st.geometry.x.to_numpy() - cen.x, st.geometry.y.to_numpy() - cen.y)
    near = ", ".join(f"{st.name.iloc[i]} {dist[i]:.0f} m" for i in dist.argsort()[:2])
    out.append({"kind": "worst", "name": f"Least accessible place in Paris (intra-muros, {label})",
                "lat": round(lat[k], 6), "lon": round(lon[k], 6),
                "lines": [f"{r[30][k] / 1e3:.0f}k residents within 30 min (Paris median {np.median(r[30][ok]) / 1e3:.0f}k)",
                          f"{r[45][k] / 1e6:.2f} M within 45 min", f"nearest stations: {near}",
                          "ranked by the median of the cell and its 8 neighbours"]})
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [m["lon"], m["lat"]]},
         "properties": {"kind": m["kind"], "name": m["name"], "lines": " | ".join(m["lines"])}} for m in out]}


DIFFUSE_KMH = 3.0  # cells outside the network: reached from the nearest routed cell on foot, across country


def fill_layer() -> tuple[bytes, dict]:
    """Which cells are inside the network and how the others are filled (the same for every network).
    Inside: the cells with reach curves (allpairs.routed_cells: residents or jobs, their neighbours, the
    rest of the petite couronne, within 1 km of a heavy-rail station). Every other cell takes the values
    of its nearest inside cell (straight line), DIFFUSE_KMH away: reach within T is that cell's reach
    within T - walk, time to reach N its time + walk. Also the 200 m lattice, for the page to fill the
    cells an isochrone leaves unreached (R5 caps each walk at 30 min) the same way.
    Body: uint16 column then row of every grid cell (load_grid() order); then for the outside cells:
    uint32 cell, uint32 nearest inside cell, uint16 walk in tenths of a minute."""
    o = _outside()
    body = (o["ix"].astype(np.uint16).tobytes() + o["iy"].astype(np.uint16).tobytes() + o["out"].astype(np.uint32).tobytes() +
            o["near"].astype(np.uint32).tobytes() + o["walk"].tobytes())
    return body, {"n_cells": len(o["ix"]), "width": int(o["ix"].max() + 1), "height": int(o["iy"].max() + 1),
                  "n_out": len(o["out"]), "kmh": DIFFUSE_KMH}


@lru_cache(maxsize=1)
def _outside() -> dict:
    """fill_layer's arrays: the grid's columns and rows, the cells inside, those outside, each one's nearest inside
    cell (in the grid, and among the inside cells) and the walk from it (uint16 tenths of a minute)."""
    from scipy.ndimage import distance_transform_edt

    from . import allpairs

    ix, iy, _, _ = grid_index()
    inside = np.zeros(len(ix), bool)
    inside[allpairs.routed_cells()] = True
    H, W = iy.max() + 1, ix.max() + 1
    lookup = np.full((H, W), -1, np.int64)
    lookup[iy, ix] = np.arange(len(ix))
    src = np.zeros((H, W), bool)
    src[iy[inside], ix[inside]] = True
    dist, (sy, sx) = distance_transform_edt(~src, return_indices=True)
    out = np.flatnonzero(~inside)
    near = lookup[sy[iy[out], ix[out]], sx[iy[out], ix[out]]]
    walk = dist[iy[out], ix[out]] * 200 / (DIFFUSE_KMH * 1000 / 60)  # minutes
    return {"ix": ix, "iy": iy, "inside": inside, "out": out, "near": near,
            "near_routed": np.searchsorted(np.flatnonzero(inside), near),
            "walk": np.round(walk * 10).clip(0, 65535).astype(np.uint16)}


# "Time to reach" levels of the reach tabs (residents, jobs): the slider's stops
NEEDED_LEVELS = ([10e3, 25e3, 50e3, 100e3, 250e3, 500e3, 1e6, 2e6, 3e6, 5e6, 7e6, 9e6],
                 [10e3, 25e3, 50e3, 100e3, 250e3, 500e3, 1e6, 1.5e6, 2e6, 3e6, 4e6, 5e6])


def needed_layer(scenario: str = "current") -> tuple[bytes, dict] | None:
    """For the reach tabs' "time to reach" mode (the reverse of reach_layer): whole minutes
    from each cell until N residents or jobs are reachable, for each level of NEEDED_LEVELS,
    from the per-minute reach curves (first T with reach within T >= N; 255 = not within
    MAX_MINUTES). uint32 grid index per cell, then uint8 minutes laid out [pop|jobs][level][cell].
    Same cells as reach_layer (the matrix's, then the others'); complete curves only."""
    from . import allpairs, scenarios

    if not scenarios.known(scenario) or not (scenario == "current" or scenarios.available(scenario)):
        return None
    if not (allpairs.path_for(allpairs.settings(scenario=scenario, delays=map_delays())) / "reach_done.npy").exists():
        return None
    mx = allpairs.Matrix.open(scenario, delays=map_delays())
    if not np.asarray(mx.reach_done).all():
        return None
    c, curves = [allpairs.cells()], [mx.reach]
    for extra in allpairs.extra_reach(mx):
        if extra.done.all():
            c.append(extra.cells)
            curves.append(extra.reach)
    L = len(NEEDED_LEVELS[0])
    parts = []
    for w in range(2):
        for level in NEEDED_LEVELS[w]:
            mins = []
            for r in curves:  # reach[:, w, t]: within t + 1 min, non-decreasing in t
                t = (np.asarray(r[:, w, :]) < level).sum(axis=1)
                mins.append(np.where(t >= r.shape[2], 255, t + 1).astype(np.uint8))
            parts.append(np.concatenate(mins))
    c = np.concatenate(c).astype(np.uint32)
    body = c.tobytes() + np.concatenate(parts).tobytes()
    return body, {"n": len(c), "levels": [list(map(int, x)) for x in NEEDED_LEVELS], "n_levels": L,
                  "max_minutes": int(mx.max_minutes), "scenario": scenario}
