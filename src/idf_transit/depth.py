"""One platform depth per stop, from the depth tables (results/depth/, README.md there), for the access rule.

Access (and egress) time through an entrance = IDFM's pathway time + S_PER_M seconds per metre between the street and
the platform (NOTES.md, 2026-12-17, "Access rule"). The depth of a (line, station) is, in order:
1. a depth stated in a document: wiki_values.csv (not the rows marked for review), rer_values.csv; several: median;
2. an estimate from stated facts: estimates.csv;
3. Albert Guillaumes' 3D model of the complex: guillaumes_3d.csv;
4. the flights of stairs read from the drawings: line_<n>.csv, M_PER_FLIGHT each, VIADUCT_M on the line 2 and 6
   viaducts, or the viaduct's height (BD TOPO) elsewhere;
5. the Câble C1: one flight up (its stations board inside a building: cable_c1.csv), an assumption.
Heights above the street count like depths (the climb takes the same time): the vertical time uses the absolute value.
A stop shared by several lines (Châtelet - Les Halles: A, B, D) takes the mean of its lines' depths.

Grand Paris Express stations (the scenarios' own stops): gpe.csv by station and line, else the median of its depths
(GPE_DEFAULT, stated). Their horizontal part, which IDFM has no pathway for yet: H_GPE_S, the median best IDFM
pathway at the line 14 extension stations (results/access/station_access_14.csv).
"""

from __future__ import annotations

import re
import unicodedata
import zipfile
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

from . import stop_times
from .config import PROCESSED, ROOT, WALK_SPEED_M_S

TABLES = ROOT / "results" / "depth"
# Walking inside a station (the user, 2026-12-20): one master knob, the street walking speed. One walks a zigzag,
# STATION_DETOUR times the straight line, at the street speed, and climbs at VERTICAL_RATIO times that speed (set so
# that a metre of height costs 4 s at the reference speed, the rule before). A faster walker is faster inside too.
STATION_DETOUR = 2 ** 0.5
VERTICAL_RATIO = 0.25 / 1.333  # vertical m/s per horizontal m/s
S_PER_M = round(1 / (VERTICAL_RATIO * WALK_SPEED_M_S), 6)  # 4.0 at 1.333 m/s


def station_rule() -> tuple[float, float]:
    """(length / straight line, m/s) of a walk inside a station: the zigzag at the street speed."""
    return STATION_DETOUR, WALK_SPEED_M_S

M_PER_FLIGHT = 3.5  # a flight of stairs in a historic station, about one high-ceilinged floor (the user, 2026-12-21:
# RATP's station guides put most 2-flight stations under 7.5 m, NOTES.md). 6.0 before.
VIADUCT_M = 7.0  # platforms on the line 2 and 6 viaducts above the street: deck underside 5-5.5 m on Street View
# (no clearance sign, so 4.5 m or more, 4.3 m posted under Stalingrad's lower cross-girder), the deck, the platform 1 m
# above the rails (the user's photos, 2026-12-21). Replaces BD TOPO heights and one flight up.
FLOOR_M = 3.0  # "équivalent à N étages" in RATP's station guides: N x 3 m (the user: Liège, four floors, about 12 m)
RER = {"A", "B", "C", "D", "E"}
TRANSILIEN = {"H", "J", "K", "L", "N", "P", "R", "U", "V"}
L14_EXTENSION = {"Saint-Denis - Pleyel", "Mairie de Saint-Ouen", "Saint-Ouen", "Porte de Clichy", "Pont Cardinet",
                 "Maison Blanche", "Hôpital Bicêtre", "Villejuif - Gustave Roussy", "L'Haÿ-les-Roses",
                 "Chevilly-Larue (Marché International)", "Thiais - Orly (Pont de Rungis)", "Aéroport d'Orly"}


def key(name: str) -> str:
    s = re.sub(r"[\W_]+", " ", str(name).replace("’", "'"))
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower().strip()


@lru_cache(maxsize=1)
def station_depths() -> pd.DataFrame:
    """line, key, station, depth_m (+ down, - up), source: one row per (line, station), by precedence."""
    rows = []

    def add(line, station, depth, source, rank):
        rows.append(dict(line=str(line), key=key(station), station=station, depth_m=float(depth), source=source,
                         rank=rank))

    w = pd.read_csv(TABLES / "wiki_values.csv", dtype=str)
    w = w[~w.attribution.str.endswith("review") & (w.line != "GPE")]
    for (line, st), g in w.groupby(["line", "station"]):
        add(line, st, g.depth_m.astype(float).median(), "document: wikipedia " + ",".join(sorted(set(g.revision))), 1)
    for r in pd.read_csv(TABLES / "rer_values.csv", dtype=str).itertuples():
        for line in r.lines.split("/"):
            add(line, r.station, r.depth_m, f"document: {r.doc} {r.locator}", 1)
    for r in pd.read_csv(TABLES / "estimates.csv", dtype=str).itertuples():
        shown = getattr(r, "shown", None)
        add(r.line, r.station, r.depth_m, "estimate (estimates.csv)" + (f": {shown}" if shown == shown and shown else ""), 2)
    for r in pd.read_csv(TABLES / "guillaumes_3d.csv", dtype=str).dropna(subset=["depth_m"]).itertuples():
        for st in r.stations.split(" / "):
            add(r.line, st, r.depth_m, f"3D model {r.model}, anchor {r.anchor}", 3)
    for f in sorted(TABLES.glob("line_*.csv")):
        line = f.stem.split("_", 1)[1]
        for r in pd.read_csv(f, dtype=str).itertuples():
            fl = pd.to_numeric(r.flights_best, errors="coerce")
            h = pd.to_numeric(getattr(r, "height_m", None), errors="coerce")
            if r.direction == "up" and line in ("2", "6"):
                d = -VIADUCT_M
            elif r.direction == "up":
                d = -h if h == h else (-M_PER_FLIGHT * fl if fl == fl else None)
            elif r.direction == "level":
                d = 0.0
            else:
                d = M_PER_FLIGHT * fl if fl == fl else None
            if d is not None:
                src = (f"viaduct, lines 2 and 6: {VIADUCT_M:g} m (Street View clearances)" if r.direction == "up"
                       and line in ("2", "6") else "viaduct height (BD TOPO)" if r.direction == "up" and h == h
                       else f"flights ({r.flights_best} {r.direction}) x {M_PER_FLIGHT:g} m")
                add(line, r.station, d, src, 4)
    for r in pd.read_csv(TABLES / "cable_c1.csv", dtype=str).itertuples():
        add("C1", r.station, -M_PER_FLIGHT, "assumed: one flight up (board inside the station building)", 5)
    t = pd.DataFrame(rows).sort_values("rank", kind="stable")  # one rank: the first listed
    return t.drop_duplicates(["line", "key"]).drop(columns="rank").reset_index(drop=True)


def _stop_lines(feed: Path) -> pd.DataFrame:
    """stop_id, stop_name, line: the metro, RER, Transilien and cable lines serving each stop point (one pass,
    cached)."""
    cache = PROCESSED / "depth" / f"stop_lines-{feed.stem}-{int(feed.stat().st_mtime)}-tt.parquet"  # t: Transilien in
    if cache.exists():
        return pd.read_parquet(cache)
    with zipfile.ZipFile(feed) as zf:
        ro = pd.read_csv(zf.open("routes.txt"), dtype=str)
        ro = ro[(ro.route_type == "1") | (ro.route_type == "0") | (ro.route_type == "2") & ro.route_short_name.isin(RER | TRANSILIEN)
                | (ro.route_type == "6") & (ro.route_short_name == "C1")]
        tr = pd.read_csv(zf.open("trips.txt"), dtype=str, usecols=["trip_id", "route_id"]).merge(
            ro[["route_id", "route_short_name"]])
        (trip, trip_ids), (stop, stop_ids) = stop_times.columns(zf, "trip_id", "stop_id")
        line, lines = pd.factorize(tr.set_index("trip_id").route_short_name.reindex(trip_ids))
        on = line[trip] >= 0
        _, first = np.unique(stop[on].astype(np.int64) * len(lines) + line[trip][on], return_index=True)
        first = np.flatnonzero(on)[np.sort(first)]  # each pair once, in the file's order
        seen = pd.DataFrame({"stop_id": np.array(stop_ids, object)[stop[first]], "line": lines[line[trip[first]]]})
        stops = pd.read_csv(zf.open("stops.txt"), dtype=str, usecols=["stop_id", "stop_name"])
    s = seen.merge(stops)
    cache.parent.mkdir(parents=True, exist_ok=True)
    s.to_parquet(cache)
    return s


def stop_depths(feed: Path) -> pd.DataFrame:
    """stop_id, depth_m, lines, source: every stop point of a metro, RER or cable line with a depth."""
    s = _stop_lines(feed).assign(key=lambda d: d.stop_name.map(key))
    m = s.merge(station_depths(), on=["line", "key"])
    return (m.groupby("stop_id").agg(depth_m=("depth_m", "mean"), lines=("line", lambda x: "/".join(sorted(x))),
                                     source=("source", lambda x: " | ".join(sorted(set(x)))))
            .reset_index())


def access_depths(feed: Path) -> pd.DataFrame:
    """stop_depths, plus the rule for every other metro, RER and Transilien stop point (ticket #50):
    one flight of stairs, FLIGHT_M, or BRIDGE_M above the street where OSM has the track mostly on a bridge."""
    from .station_platforms import BRIDGE_M, FLIGHT_M, generated, is_tram, lengths

    d = stop_depths(feed)
    have = set(d.stop_id)
    gen = generated(feed)
    sl = _stop_lines(feed)
    sl = sl[sl.line.isin(lengths().keys()) & ~sl.stop_id.isin(have)]
    rows = []
    for sid, g in sl.groupby("stop_id"):
        up = sid in gen and gen[sid]["raised"]
        if all(is_tram(x) for x in g.line) and not up and not (sid in gen and gen[sid].get("sunk")):
            # a tram at the street (the user, 2026-12-21: tram stops as other rail stops), a flight only in a
            # tunnel or on a bridge in OSM
            rows.append({"stop_id": sid, "depth_m": 0.0, "lines": "/".join(sorted(set(g.line))),
                         "source": "rule: tram at street level"})
            continue
        rows.append({"stop_id": sid, "depth_m": -BRIDGE_M if up else FLIGHT_M, "lines": "/".join(sorted(set(g.line))),
                     "source": "rule: on a bridge in OpenStreetMap" if up else "rule: one flight"})
    out = pd.concat([d, pd.DataFrame(rows, columns=d.columns)], ignore_index=True)
    return bracketed(out, feed)


def bracketed(depths: pd.DataFrame, feed: Path) -> pd.DataFrame:
    """Depths held inside RATP's station guide brackets (ratp_booklets: under 6 m, 6 to 7.5 m, over 7.5 m from the
    street to the platform): a depth outside goes to the nearest bound, its sign kept, the source saying so."""
    from .ratp_booklets import matched

    b = matched(feed)
    b = b[b.depth_class != ""].drop_duplicates("stop_id").set_index("stop_id")
    if b.empty:
        return depths
    out = depths.copy()
    for i, r in out[out.stop_id.isin(b.index)].iterrows():
        g = b.loc[r.stop_id]
        lo, hi = float(g.depth_min_m), (float(g.depth_max_m) if g.depth_max_m == g.depth_max_m else None)
        a = abs(r.depth_m)
        to = lo if a < lo else hi if hi is not None and a > hi else None
        if g.floors == g.floors and g.floors:  # "équivalent à N étages": the guide's own figure
            to = max(lo, FLOOR_M * float(g.floors))
            out.at[i, "depth_m"] = to if r.depth_m >= 0 else -to
            out.at[i, "source"] = f"{r.source}, {to:g} m: {int(g.floors)} floors x {FLOOR_M:g} m in the {g.source}"
            continue
        if to is not None:
            out.at[i, "depth_m"] = to if r.depth_m >= 0 else -to
            out.at[i, "source"] = f"{r.source}, held to {to:g} m by the {g.depth_class} class of the {g.source}"
    return out


@lru_cache(maxsize=1)
def _gpe() -> pd.DataFrame:
    g = pd.read_csv(TABLES / "gpe.csv", dtype=str)
    return g.assign(depth=g.platform_depth_m.astype(float), key=g.station.map(key),
                    line=g.line.str.split("/").str[0])


def gpe_default() -> float:
    """The median Grand Paris Express platform depth (below the street), for stations without one."""
    g = _gpe()
    return float(g[g.depth > 0].depth.median())


def gpe_depth(station: str, route: str) -> tuple[float, str]:
    """(depth, source) of a Grand Paris Express platform: the scenario's route ("15S", "16", "18") and SGP's name."""
    g = _gpe()
    line = re.match(r"\d+", route)[0]
    hit = g[(g.key == key(station)) & (g.line == line)]
    if len(hit):
        return float(hit.depth.iloc[0]), f"gpe.csv: {hit.source.iloc[0]}"
    return gpe_default(), "default: median Grand Paris Express depth"


def h_gpe_s() -> float:
    """The horizontal part for a Grand Paris Express entrance: the median best IDFM pathway at the line 14
    extension stations."""
    a = pd.read_csv(ROOT / "results" / "access" / "station_access_14.csv")
    return float(a[a.station.isin(L14_EXTENSION)].best_s.median())


def vertical_s(depth_m: float) -> int:
    return int(round(S_PER_M * abs(depth_m)))


@lru_cache(maxsize=1)
def _gpe_lifts() -> dict[str, tuple[float, float]]:
    """station key -> (shaft_m, lift_s): Grand Paris Express stations reached by lifts first (corrections/gpe_lifts.csv)."""
    t = pd.read_csv(ROOT / "corrections" / "gpe_lifts.csv", dtype=str)
    return {key(r.station): (float(r.shaft_m), float(r.lift_s)) for r in t.itertuples()}


def gpe_lift(station: str) -> tuple[float, float] | None:
    """(shaft_m, lift_s) if the station's lifts are its main way down, else None."""
    return _gpe_lifts().get(key(station))


def gpe_lift_url(station: str) -> str | None:
    t = pd.read_csv(ROOT / "corrections" / "gpe_lifts.csv", dtype=str)
    hit = t[t.station.map(key) == key(station)]
    return hit.url.iloc[0] if len(hit) else None


def gpe_vertical_s(station: str, depth_m: float) -> int:
    """The vertical part at a Grand Paris Express station: the lifts' time over their shaft and S_PER_M for the rest
    (corrections/gpe_lifts.csv), else S_PER_M for the whole depth."""
    lift = gpe_lift(station)
    if lift is None:
        return vertical_s(depth_m)
    shaft, t = lift
    return int(round(t + S_PER_M * max(0.0, abs(depth_m) - shaft)))
