"""Journeys taken apart: each destination's median journey from one origin, as the map's
hover (Bundle.route_to), split into access walk, first wait, minutes in vehicles by mode,
transfers and egress walk (scripts/journey_anatomy.py, scripts/paris_short_trips.py)."""

from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd

from . import bundle
from .config import UNREACHED

GPE_LINES = {"15", "16", "17", "18"}
MODES = ["GPE", "metro", "RER", "Transilien", "tram", "bus", "other"]
PARTS = ["access walk", "first wait", *MODES, "transfers (walk + wait)", "egress walk"]


def anatomy(b: bundle.Bundle, lat: float, lon: float, departure: dt.datetime, cells: np.ndarray,
            max_minutes: float | None = None) -> pd.DataFrame:
    """Each cell's median journey taken apart; ``max_minutes``: only cells reached faster
    (the others are left out), which saves the slow part, rebuilding the journeys."""
    s = b.s
    stops, secs, direct = b._access(lat, lon)
    access = dict(zip(stops.tolist(), secs.tolist()))
    transit = b.transit(departure.date())
    request = b._request(departure)
    n_it = s["window_min"]
    trip_s, egress_limit = s["max_trip_min"] * 60, s["max_walk_min"] * 60
    st = transit.route(stops, secs, **request)
    modes = b.pattern_modes()
    lines = b._lines()
    pick = int(np.ceil(s["percentiles"][0] / 100 * n_it)) - 1
    per_cell = {}
    for cell in cells:
        e_stops, e_secs = b._egress(int(cell))
        ok = e_secs < egress_limit
        e_stops, e_secs = e_stops[ok], e_secs[ok]
        cand = st[:, e_stops].astype(np.int64) + e_secs
        cand = np.where((st[:, e_stops] < UNREACHED) & (cand < trip_s), cand, UNREACHED)
        pm = np.minimum(cand.min(axis=1, initial=UNREACHED), direct[cell])
        it = int(np.argsort(pm, kind="stable")[pick])
        if max_minutes is not None and pm[it] >= max_minutes * 60:
            continue
        per_cell[int(cell)] = (it, int(pm[it]), e_stops, e_secs)
    rows = []
    by_it: dict[int, list[int]] = {}
    for cell, (it, t, _, _) in per_cell.items():
        by_it.setdefault(it, []).append(cell)
    last = s["max_rides"]
    for it, cs in by_it.items():
        dep_s = request["to_time"] - 60 * (it + 1)
        p = transit.route_paths(stops, secs, departure=dep_s, max_rides=s["max_rides"],
                                max_trip_duration_minutes=s["max_trip_min"], walk_speed_mm_per_s=b.off_mm,
                                max_walk_time_minutes=s["max_walk_min"], board_wait_sec=s["board_wait_sec"])
        for cell in cs:
            _, t, e_stops, e_secs = per_cell[cell]
            row = {"cell": cell, "minutes": None if t >= UNREACHED else t / 60, **{k: 0.0 for k in PARTS}, "rides": 0}
            if t >= UNREACHED:
                rows.append(row)
                continue
            if t == direct[cell]:
                row["access walk"] = t / 60
                rows.append(row)
                continue
            arr = p["nt_time"][last, e_stops].astype(np.int64)
            c2 = np.where((arr < UNREACHED) & (arr - dep_s + e_secs < trip_s), arr - dep_s + e_secs, UNREACHED)
            k = int(np.argmin(c2))
            if c2[k] >= UNREACHED or direct[cell] <= c2[k]:
                row["access walk"] = min(direct[cell], t) / 60
                rows.append(row)
                continue
            stop, r, legs = int(e_stops[k]), last, []
            while True:
                r = int(p["nt_round"][r, stop])
                pat, board = int(p["nt_pattern"][r, stop]), int(p["nt_board"][r, stop])
                legs.append((pat, board, stop, int(p["nt_board_time"][r, stop]), int(p["nt_time"][r, stop])))
                r -= 1
                frm = int(p["bt_from"][r, board])
                if frm == -2:
                    break
                stop = frm if frm >= 0 else board
            legs = legs[::-1]
            acc = access.get(legs[0][1], 0)
            row["access walk"] = acc / 60
            row["first wait"] = (legs[0][3] - dep_s - acc) / 60
            for i, (pat, board, alight, tb, ta) in enumerate(legs):
                m = str(modes[pat])
                name = str(lines["route_name"][int(lines["pattern_route"][pat])]) if lines is not None else ""
                part = "GPE" if m == "metro" and name in GPE_LINES else {
                    "metro": "metro", "rer": "RER", "transilien": "Transilien", "tram": "tram", "bus": "bus"}.get(m, "other")
                row[part] += (ta - tb) / 60
                if i:
                    row["transfers (walk + wait)"] += (tb - legs[i - 1][4]) / 60
            row["egress walk"] = int(e_secs[k]) / 60
            row["rides"] = len(legs)
            row["minutes"] = int(c2[k]) / 60  # this minute's journey (route_to's "exact" when equal to t)
            rows.append(row)
    return pd.DataFrame(rows)
