"""Spot checks of interchanges against IDFM's journey planner: trips chosen to change lines at a given
interchange, asked of PRIM and of the model, with each change's times on both sides.

    IDF_DATA_DIR=data/check-20261217 IDF_DAY=2026-12-17 uv run python scripts/prim_transfers.py [--set nation] [--at 08:10 08:40]

--set: a list of trips below (SETS). For a station's set (STATION), also every line pair's minimum change in
the model, from its data: the stops each line uses there, IDFM's declared time between them (transfers.txt),
and the change the model allows (its transfer walk, or nothing within one stop, + R5's 1-min margin).

Origin and destination: the mean position of the stops of a station served by a line (IDFM's file).
Per change: PRIM's transfer walk (its "transfer" section) and the time from arriving on one line to leaving
on the next; the model's minimum change there (the street transfer walk, IDFM's declared time when longer,
nothing within one stop, plus R5's 1-min boarding margin) and the same arrival-to-departure time, from the
model's journey to the destination's cell (Bundle.route_to's search, one minute). One PRIM request per trip.
Writes outputs/validation/prim_transfers_<date>.csv.
"""

from __future__ import annotations

import argparse
import datetime as dt

import numpy as np
import pandas as pd

from idf_transit import bundle, prim
from idf_transit.config import OUTPUTS

# (interchange tested, origin station, its line, destination station, its line)
SPOT = [
    ("République 3 → 5", "Temple", "3", "Jacques Bonsergent", "5"),
    ("République 8 → 11", "Filles du Calvaire", "8", "Goncourt", "11"),
    ("Pont Cardinet 14 → L", "Mairie de Saint-Ouen", "14", "Clichy - Levallois", "L"),
    ("Pont Cardinet L → 14", "Clichy - Levallois", "L", "Mairie de Saint-Ouen", "14"),
    ("La Défense L → E", "Suresnes Mont Valérien", "L", "Rosa Parks", "E"),
    ("La Défense 1 → L", "Esplanade de la Défense", "1", "Puteaux", "L"),
    ("La Défense A → U", "Nanterre - Préfecture", "A", "Puteaux", "U"),
    ("Havre-Caumartin 9 → Haussmann Saint-Lazare E", "Saint-Augustin", "9", "Rosa Parks", "E"),
    ("Haussmann Saint-Lazare E → Havre-Caumartin 9", "Rosa Parks", "E", "Saint-Philippe-du-Roule", "9"),
    ("Opéra 8 → Havre-Caumartin 9", "Opéra", "8", "Saint-Philippe-du-Roule", "9"),
    ("Auber A → Havre-Caumartin 9", "Charles de Gaulle - Étoile", "A", "Saint-Augustin", "9"),
    ("Montparnasse 4 → N", "Vavin", "4", "Clamart", "N"),
    ("Montparnasse 12 → N", "Pasteur", "12", "Vanves - Malakoff", "N"),
]
# Nation (metro 1, 2, 6, 9, RER A): every change both ways, from two stations up one line to two down the
# other, on opposite sides of Nation where a line has two (1: Saint-Mandé east, Reuilly-Diderot west; 9:
# Maraîchers east, Charonne west; A: Vincennes east), so that nothing shorter than the change competes
_N = {"1": ("Saint-Mandé", "Reuilly - Diderot"), "2": ("Alexandre Dumas", "Alexandre Dumas"), "6": ("Bel-Air", "Bel-Air"),
      "9": ("Maraîchers", "Charonne"), "A": ("Vincennes", "Vincennes")}
_EAST = {"1": True, "9": True, "A": True}  # the first station of _N is east of Nation
NATION = []
for x in _N:
    for y in _N:
        if x != y:
            # origin east and destination west when both lines have both sides, else the first of each
            o = _N[x][0]
            d = _N[y][1] if (x in _EAST and y in _EAST and _N[y][1] != _N[y][0]) else _N[y][0]
            if x == "A" and y in ("1", "9"):
                d = _N[y][1]
            if y == "A" and x in ("1", "9"):
                o = _N[x][1]
            NATION.append((f"Nation {x} → {y}", o, x, d, y))
# Châtelet - Les Halles and Gare du Nord: per line, the stations a change is tested from or to (one per side,
# beyond the stations shared with another of the interchange's lines); per change the origin and destination
# farthest apart are taken (``auto_trips``), so that no walk or other line is shorter than changing
SIDES = {
    "chatelet": {"A": ["Auber", "Vincennes"], "B": ["La Plaine Stade de France", "Luxembourg"],
                 "D": ["Stade de France Saint-Denis", "Maisons-Alfort - Alfortville"], "1": ["Tuileries", "Saint-Paul (Le Marais)"],
                 "4": ["Étienne Marcel", "Cité"], "7": ["Pont Neuf", "Pont Marie (Cité des Arts)"], "11": ["Rambuteau"], "14": ["Pyramides"]},
    "gare_du_nord": {"B": ["La Plaine Stade de France", "Luxembourg"],
                     "D": ["Stade de France Saint-Denis", "Maisons-Alfort - Alfortville"], "E": ["Pantin", "Haussmann Saint-Lazare"],
                     "H": ["Épinay - Villetaneuse"], "K": ["Compans"], "4": ["Château Rouge", "Château d'Eau"],
                     "5": ["Laumière", "Jacques Bonsergent"]},
}
# the interchange's stop names in the model, per set (a station's lines may stop under several names)
STATION_NAMES = {"chatelet": ("Châtelet - Les Halles", ["Châtelet - Les Halles", "Châtelet", "Les Halles"]),
                 "gare_du_nord": ("Gare du Nord", ["Gare du Nord", "Magenta"])}
SETS = {"spot": (SPOT, None), "nation": (NATION, ("Nation", ["Nation"], list(_N))),
        **{k: (None, (STATION_NAMES[k][0], STATION_NAMES[k][1], list(v))) for k, v in SIDES.items()}}


def auto_trips(label: str, sides: dict) -> list:
    """Every ordered line pair: the origin (on the first line) and destination (on the second) farthest apart."""
    st = stations([(None, n, l, n, l) for l, ns in sides.items() for n in ns])
    km = lambda a, b: np.hypot(a[0] - b[0], (a[1] - b[1]) * np.cos(np.radians(a[0]))) * 111.2
    out = []
    for x, xs in sides.items():
        for y, ys in sides.items():
            if x != y:
                o, d = max(((o, d) for o in xs for d in ys), key=lambda od: km(st[(od[0], x)], st[(od[1], y)]))
                out.append((f"{label} {x} → {y}", o, x, d, y))
    return out


def stations(trips) -> dict:
    """(station name, line) -> (lat, lon) for both ends of each trip (stations.station_points)."""
    from idf_transit.stations import station_points

    return station_points({(s, l) for _, a, la, b, lb in trips for s, l in ((a, la), (b, lb))})


def prim_changes(resp: dict) -> tuple[list[str], list[dict], float]:
    """PRIM's earliest-arrival journey: its legs, and per change the transfer walk and arrival → departure."""
    best = None
    for j in resp.get("journeys", []):
        if best is None or j["arrival_date_time"] < best["arrival_date_time"]:
            best = j
    if best is None:
        return [], [], np.nan
    t = lambda s: dt.datetime.strptime(s, "%Y%m%dT%H%M%S")
    secs = best["sections"]
    pts = [k for k, s in enumerate(secs) if s.get("type") == "public_transport"]
    legs = [f"{secs[k]['display_informations'].get('code')} {secs[k]['from']['name'].split(' (')[0]}→"
            f"{secs[k]['to']['name'].split(' (')[0]}" for k in pts]
    changes = []
    for a, b in zip(pts, pts[1:]):
        walk = sum(s.get("duration", 0) for s in secs[a + 1:b] if s.get("type") in ("transfer", "street_network"))
        gap = (t(secs[b]["departure_date_time"]) - t(secs[a]["arrival_date_time"])).total_seconds()
        changes.append({"at": f"{secs[a]['to']['name'].split(' (')[0]} → {secs[b]['from']['name'].split(' (')[0]}",
                        "lines": f"{secs[a]['display_informations'].get('code')} → {secs[b]['display_informations'].get('code')}",
                        "walk_min": walk / 60, "gap_min": gap / 60})
    return legs, changes, (t(best["arrival_date_time"]) - t(best["requested_date_time"])).total_seconds() / 60


def model_changes(b, o, d_cell: int, when: dt.datetime) -> tuple[list[str], list[dict], float]:
    """The model's journey to cell ``d_cell`` leaving at ``when``: legs, and per change its minimum (transfer walk,
    or nothing within one stop, + 60 s) and arrival → departure."""
    acc = b._access(*o)
    stops, secs, direct = acc
    tr = b.transit(when.date())
    s0 = b.s
    b.s = dict(s0, window_min=1)
    try:
        st = tr.route(stops, secs, **b._request(when))
    finally:
        b.s = s0
    w = when.hour * 3600 + when.minute * 60
    minutes, dep_s, walk_only, exact, legs = b.query.route_to(tr, stops, secs, int(direct[d_cell]), st,
                                                              from_time=w + 60 - s0["window_min"] * 60, cell=int(d_cell))
    L = b._lines()
    arr = {k: np.load(b.folder / f"transit-{when:%Y%m%d}" / f"{k}.npy") for k in ("street_transfer_offsets", "street_transfers")}
    off, flat = arr["street_transfer_offsets"], arr["street_transfers"].reshape(-1, 2)
    name = lambda pat: str(L["route_name"][L["pattern_route"][pat]])
    out_legs = [f"{name(p)} {L['stop_name'][bd]}→{L['stop_name'][sp]}" for p, bd, sp, _, _ in legs]
    changes = []
    for (p1, _, s1, _, ta), (p2, b2, _, tb, _) in zip(legs, legs[1:]):
        if s1 == b2:
            walk = 0.0
        else:
            seg = flat[off[s1] // 2: off[s1 + 1] // 2]
            hit = seg[seg[:, 0] == b2]
            walk = hit[0, 1] / b.walk_mm if len(hit) else np.nan
        changes.append({"at": f"{L['stop_name'][s1]} → {L['stop_name'][b2]}" + (" (one stop)" if s1 == b2 else ""),
                        "lines": f"{name(p1)} → {name(p2)}", "min_min": (walk + 60) / 60, "gap_min": (tb - ta) / 60})
    return out_legs, changes, (minutes if minutes is not None else np.nan)


def station_table(b, name: str, names_: list[str], lines: list[str], day: dt.date) -> pd.DataFrame:
    """Per ordered line pair at station ``name`` (its stops named ``names``): the stops each line uses there (model indices), IDFM's declared
    time between them, and the model's minimum change (transfer walk or 0 within one stop, + 60 s)."""
    from idf_transit.network import read_gtfs, stop_index

    L = b._lines()
    T = {k: np.load(b.folder / f"transit-{day:%Y%m%d}" / f"{k}.npy")
         for k in ("pattern_offsets", "pattern_stops", "street_transfer_offsets", "street_transfers")}
    po, ps = T["pattern_offsets"], T["pattern_stops"]
    names = np.asarray(L["stop_name"]).astype(str)
    want_names = set(names_)
    route = np.asarray(L["route_name"]).astype(str)[np.asarray(L["pattern_route"])]
    at = {l: set() for l in lines}
    for p in range(len(po) - 1):
        if route[p] in at:
            for s in ps[po[p]:po[p + 1]]:
                if names[s] in want_names:
                    at[route[p]].add(int(s))
    idx = stop_index()
    gid = {v: k for k, v in idx.items()}
    tr = read_gtfs("transfers.txt")
    decl = {(idx.get(f), idx.get(t)): float(m) for f, t, m in zip(tr.from_stop_id, tr.to_stop_id, tr.min_transfer_time)}
    off, flat = T["street_transfer_offsets"], T["street_transfers"].reshape(-1, 2)
    rows = []
    for x in lines:
        for y in lines:
            if x == y:
                continue
            best = None
            for sx in at[x]:
                seg = flat[off[sx] // 2: off[sx + 1] // 2]
                for sy in at[y]:
                    if sx == sy:
                        walk, src = 0.0, "one stop"
                    else:
                        hit = seg[seg[:, 0] == sy]
                        if not len(hit):
                            continue
                        walk = hit[0, 1] / b.walk_mm
                        src = "declared" if (sx, sy) in decl else "street walk"
                    c = (walk + 60, sx, sy, src, decl.get((sx, sy)))
                    best = c if best is None or c[0] < best[0] else best
            rows.append({"change": f"{x} → {y}", "stops": f"{','.join(gid.get(s, str(s)) for s in sorted(at[x]))} → "
                                                          f"{','.join(gid.get(s, str(s)) for s in sorted(at[y]))}",
                         "model_min": best[0] / 60 if best else np.nan, "source": best[3] if best else "no transfer",
                         "declared_min": (best[4] / 60 if best and best[4] else np.nan)})
    return pd.DataFrame(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", default="spot", choices=list(SETS))
    ap.add_argument("--at", nargs="+", default=["08:10"])
    ap.add_argument("--date", default="2026-12-17")
    a = ap.parse_args()
    day = dt.date.fromisoformat(a.date)
    TRIPS, station = SETS[a.set]
    if TRIPS is None:
        TRIPS = auto_trips(station[0], SIDES[a.set])
    b = bundle.load("current")
    if station:
        tab = station_table(b, station[0], station[1], station[2], day)
        pd.set_option("display.width", 220)
        print(f"model's minimum change at {station[0]} ({day}): walk + 1 min margin")
        print(tab.round(1).to_string(index=False))
        tab.to_csv(OUTPUTS / "validation" / f"model_transfers_{a.set}_{day:%Y%m%d}.csv", index=False)
    st = stations(TRIPS)
    whens = [dt.datetime.combine(day, dt.time.fromisoformat(t)) for t in a.at]
    todo = sum(not prim.is_cached(st[(o, lo)], st[(d, ld)], w) for _, o, lo, d, ld in TRIPS for w in whens)
    print(f"{len(TRIPS)} trips x {len(whens)} departures, {todo} PRIM requests to send")
    key = prim.api_key()
    from idf_transit.isochrones import grid_destinations

    pts = grid_destinations()
    glat, glon = pts.geometry.y.to_numpy(), pts.geometry.x.to_numpy()
    rows = []
    for label, o, lo, d, ld, when in ((*t, w) for t in TRIPS for w in whens):
        po, pd_ = st[(o, lo)], st[(d, ld)]
        cell = int(np.argmin((glat - pd_[0]) ** 2 + ((glon - pd_[1]) * np.cos(np.radians(pd_[0]))) ** 2))
        p_legs, p_ch, p_min = prim_changes(prim.journeys(key, po, pd_, when))
        m_legs, m_ch, m_min = model_changes(b, po, cell, when)
        print(f"\n=== {label}: {o} ({lo}) → {d} ({ld}), {when:%H:%M}")
        print(f"  PRIM  {p_min:5.1f} min: {' | '.join(p_legs)}")
        for c in p_ch:
            print(f"        change {c['lines']:10s} at {c['at']}: walk {c['walk_min']:.1f}, arrival → departure {c['gap_min']:.1f}")
            rows.append({"test": label, "at_time": f"{when:%H:%M}", "side": "PRIM", **c, "trip_min": p_min})
        print(f"  model {m_min:5.0f} min: {' | '.join(m_legs)}")
        for c in m_ch:
            print(f"        change {c['lines']:10s} at {c['at']}: minimum {c['min_min']:.1f}, arrival → departure {c['gap_min']:.1f}")
            rows.append({"test": label, "at_time": f"{when:%H:%M}", "side": "model", **c, "trip_min": m_min})
    out = OUTPUTS / "validation" / f"prim_transfers_{a.set}_{day:%Y%m%d}.csv"
    pd.DataFrame(rows).to_csv(out, index=False)
    print(f"\n→ {out}")


if __name__ == "__main__":
    main()
