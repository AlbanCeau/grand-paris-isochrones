"""Network scenarios: the IDFM feed plus planned lines (Grand Paris Express).

A scenario is a merged GTFS feed (IDFM's plus the new lines' stops, trips,
transfers and station entrances); everything downstream (R5 network, transfer
times, station entrances, caches) follows ``network.gtfs_path()``, so selecting
a scenario (``IDF_SCENARIO``, ``config.SCENARIO``) is all it takes.

    uv run idf-transit scenario gpe2029      # build the feed (the R5 network follows on first use)
    IDF_SCENARIO=gpe2029 uv run python scripts/one_hour_city.py

GPE phases follow the Société des grands projets calendar (grandparisexpress.fr,
September 2026): 2026 L18 Massy-Palaiseau - CEA Saint-Aubin ("Christ de
Saclay"); 2027 L15 South, L18 to Orly; 2028 L16 to Parc du Blanc-Mesnil, L17 to
Le Bourget Aéroport; 2029 L16 to Noisy-Champs, L17 to Parc des Expositions;
2030 L17 to Le Mesnil-Amelot, L18 to Versailles Chantiers; 2031 L15 West and
East. Snapshots at the end of 2027, 2029 and 2031.

These networks also run the RER E to Mantes-la-Jolie (February 2027, in place of line J's Mantes trains via Poissy:
rer_e module, ticket #73). The 2031 network has the RER E and line P stop at Villiers - Champigny - Bry (new_stops module).

Inputs (SGP open data, Licence Ouverte, data/raw/gpe/): station points (2016),
forecast inter-station run times including dwell (2015), forecast transfer
times to existing lines (2015). Assumptions, all here:
- stations dropped since: Saint-Quentin Université (L18) and CDG T4 (L17,
  deferred); their run times are merged into one segment minus a dwell;
- L15 East has no published run times: estimated from straight-line distance
  with a fit on L15 South and West (time = a + distance / speed);
- headways (HEADWAYS), service from 05:30 to 00:30 every day;
- each GPE platform is reached from the street through an entrance at the
  station point, ``access_s`` each way: the median IDFM pathway at the line 14
  extension stations + 4 s per metre of depth (depth.py; ACCESS_S, a fixed 2 min,
  before FEED_VERSION 5), like IDFM's pathways (stations module);
- transfers to existing lines: SGP's platform-to-platform times, to the IDFM
  platforms of that line within LINK_M of the station; where SGP gives none, the change rule without half a platform, to those
  within RULE_M (``_rule_change_s``, the maintainer, 2026-12-30); between GPE lines at a
  station as SGP gives them; L15's three sections meet with JUNCTION_S. The network build takes SGP's times and the rule's as they
  are (``published_marks``, the maintainer, 2026-12-24, ticket #80), the project's own (JUNCTION_S, SAME_PLATFORM_S,
  Orly 14 <-> 18) at least the walk through the streets.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import os
import re
import threading
import unicodedata
import zipfile
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

from . import stop_times
from .config import DATA, PROCESSED, ROOT

log = logging.getLogger(__name__)

RAW = DATA / "raw" / "gpe"
OUT = PROCESSED / "scenarios"
FEED_VERSION = 12  # 12: the change rule where SGP gives no time, the T11's and T12's times read, the RER E and line P at Villiers - Champigny - Bry in 2031. 11: on corrected feed v12, half the platform on the way out of an existing one by a GPE entrance. 10: on corrected feed v11. 9: on corrected feed v10. 8: on corrected feed v9. bump when the rules below change (rebuilds the feeds); 5: on the corrected feed, depth access;
# 6: lifts first at Saint-Maur - Créteil (corrections/gpe_lifts.csv), its entrance to the RER A (gpe_entrances.csv),
# Pont de Sèvres's north entrance (gpe_extra_entrances.csv); 7: the existing line's entrances lead to the GPE
# platforms it has a transfer with (IDFM's rule, _idfm_entrance_links), and the GPE entrance leads to those
# existing platforms (_entrance_link)

ACCESS_S = 120  # before the access rule (FEED_VERSION < 5): every GPE platform 2 min from the street


def access_s(station: str, route: str) -> int:
    """Street to a GPE platform (the access rule, depth.py): the median IDFM pathway at the line 14 extension
    stations, + 4 s per metre of the platform's depth (gpe.csv, else the median GPE depth), or the lifts' time over
    their shaft where lifts come first (corrections/gpe_lifts.csv)."""
    from .depth import gpe_depth, gpe_vertical_s, h_gpe_s

    return int(round(h_gpe_s())) + gpe_vertical_s(station, gpe_depth(station, route)[0])
JUNCTION_S = 60
SAME_PLATFORM_S = 30  # L16 / L17 share platforms on their common trunk
LINK_M = 600
RULE_M = 300  # a platform this close to a GPE station without a published time is in the same station: the published ones are up to
# 284 m away, the others up to 268 m or from 322 m on, where one walks through the streets (NOTES.md 2026-12-30)
DWELL_S = 30  # removed when two run times are merged across a dropped station
FIRST, LAST = 5 * 3600 + 1800, 24 * 3600 + 1800

# peak headway (s) per line; off-peak and evening derived in _headway
HEADWAYS = {"15": 180, "16": 240, "17": 240, "18": 240}
COLORS = {"15": "B90845", "16": "F3A4BA", "17": "D5C900", "18": "00A88F"}


@dataclass(frozen=True)
class Section:
    route: str  # GTFS route_id suffix, e.g. "15S"
    line: str  # line number ("15")
    stations: tuple[str, ...]  # SGP station codes, in order
    times: tuple[int | None, ...]  # run time to the next station (s), None = estimate
    year: int  # in service by the end of this year
    loop: bool = False  # a ring: stations closed (first == last), trips run round it


L15S = Section("15S", "15", ("GA23", "GA22", "GA21", "GA20", "GA19", "GA18", "GA17", "GA16", "GA15", "GA14", "GA13",
                             "GA12", "GA11", "GA10", "GA09", "GA08"),
               (147, 127, 140, 125, 100, 142, 143, 146, 149, 134, 125, 150, 188, 159, 237), 2027)
L15W = Section("15W", "15", ("GA23", "GA24", "GA25", "GA26", "GA27", "GA28", "GA29", "GA30", "GA31", "GA32", "GA33"),
               (165, 174, 138, 146, 140, 204, 112, 119, 142, 151), 2031)
L15E = Section("15E", "15", ("GA33", "GA64", "GA65", "GA66", "GA67", "GA68", "GA69", "GA70", "GA71", "GA73", "GA74",
                             "GA10"), (None,) * 11, 2031)
# Line 15 complete (2031): a ring through-running at Pont de Sèvres, Champigny Centre
# and Saint-Denis Pleyel (South to Champigny, East to Pleyel, West back to Pont de
# Sèvres), instead of three sections with transfers. IDFM considered alternating
# "ring" and "spiral" services if the South and East branches are interoperable
# (note of Feb. 2019, every 2 min on the loop and 4 min to Noisy-Champs), or spiral
# trains only with a 1:20-2:15 change at Champigny; the SGP proposed dropping
# interoperability in 2018. Kept as a best case (no change anywhere on the loop). The South service
# to Noisy-Champs runs on as in 2029, so 2031 is never worse than 2029 (on the
# shared South stretch the two give a train every 1.5 min at peak, denser than
# realistic: waits there are a little short).
_RING_S = L15S.stations[:14]  # Pont de Sèvres ... Champigny Centre (GA10)
L15R = Section("15R", "15", _RING_S + tuple(reversed(L15E.stations[:-1])) + tuple(reversed(L15W.stations[:-1])),
               L15S.times[:13] + (None,) * 11 + tuple(reversed(L15W.times)), 2031, loop=True)
# L16 and L17: the section open at each phase is built from these by year
L16 = (("GA33", "GA34", "GA01", "GA02", "GA03", "GA04", "GA05", "GA06", "GA07", "GA08"),
       (174, 169, 177, 132, 181, 121, 207, 204, 178), {2028: "GA02", 2029: "GA08"})
L17 = (("GA33", "GA34", "GA01", "GA35", "GA36", "GA37", "GA38", "GA40"),
       (174, 169, 173, 223, 220, 248, 98 + 153 - DWELL_S), {2028: "GA35", 2029: "GA37", 2030: "GA40"})
L18 = (("GA46", "GA47", "GA48", "GA49", "GA50", "GA51", "GA52", "GA53", "GA55", "GA56"),
       (233, 126, 154, 248, 136, 154, 398, 200 + 215 - DWELL_S, 147), {2027: "GA52", 2030: "GA56"})
# L18 opens from the middle (Massy-Palaiseau - CEA Saint-Aubin in 2026, Orly in 2027): by 2027 Orly - CEA


def _grown(route: str, line: str, spec, year: int) -> Section | None:
    stations, times, ends = spec
    reached = [s for y, s in sorted(ends.items()) if y <= year]
    if not reached:
        return None
    n = stations.index(reached[-1]) + 1
    return Section(route, line, stations[:n], times[:n - 1], year)


# name -> calendar year (every section open by then) or a tuple of section routes
SCENARIOS = {"l15s": ("15S",), **{f"gpe{y}": y for y in (2027, 2029, 2031)}}
LABELS = {"current": "Current network", "l15s": "+ Line 15 South only", "gpe2027": "GPE end 2027",
          "gpe2029": "GPE end 2029", "gpe2031": "GPE complete (2031)"}
WHEN = {"current": "Current network", "l15s": "", "gpe2027": "End 2027", "gpe2029": "End 2029", "gpe2031": "2031"}
# the map's networks: today and the calendar's stages (l15s, line 15 South alone, stays a study scenario: the
# scripts and the CLI still route it, the map no longer offers it)
MAP_NETWORKS = ("current", "gpe2027", "gpe2029", "gpe2031")


def new_lines(name: str) -> list[dict]:
    """The new lines a network runs, for the network menu's pictograms: line, part ("South": only line 15's southern
    section; "South only": the network with nothing else), colour, text colour (black where white reads badly:
    line 16's light pink)."""
    from . import linecolours
    from .station_pages import _readable

    if name == "current":
        return []
    routes: dict[str, set] = {}
    for s in sections_for(name):
        routes.setdefault(s.line, set()).add(s.route)
    out = []
    for line in sorted(routes, key=int):
        colour = linecolours.colour(line, f"#{COLORS[line]}")
        part = ("South only" if name == "l15s" else "South") if routes[line] == {"15S"} else ""
        out.append({"line": line, "part": part, "color": colour,
                    "text": _readable(colour, linecolours.text_colour(line, "#FFFFFF"))})
    return out


# step-free networks (step_free module): any network above, filtered
STEP_FREE = [f"{n}-stepfree" for n in ("current", *SCENARIOS)]
LABELS |= {f"{n}-stepfree": f"{LABELS[n]}, step-free" for n in ("current", *SCENARIOS)}


def known(name: str) -> bool:
    return name == "current" or name in SCENARIOS or name in STEP_FREE


def sections_for(name: str) -> list[Section]:
    """The sections of a scenario (SCENARIOS; a step-free network: its base's)."""
    from .step_free import base

    name = base(name)
    if name == "current":
        return []
    spec = SCENARIOS[name]
    if isinstance(spec, tuple):
        return [s for s in sections(2031) if s.route in spec]
    return sections(spec)


def has_rer_e(name: str) -> bool:
    """Whether the RER E runs to Mantes-la-Jolie (rer_e module): the calendar's stages, not line 15 South alone."""
    from .step_free import base

    return isinstance(SCENARIOS.get(base(name)), int)


def rer_e_timetable(name: str) -> int:
    """Which of the RER E's timetables a network runs (rer_e.plan): the 2030 one from the first network after it. It should
    start in December 2029, on conditions, so the end of 2029 keeps 2027's (the maintainer, 2026-12-24)."""
    from .step_free import base

    return 2030 if SCENARIOS[base(name)] >= 2030 else 2027


def lines_geojson(name: str) -> dict:
    """The scenario's new lines for the map: one LineString per section through
    its stations, along the real alignments (gpe_tracks: the SGP's L15 South line
    and OpenStreetMap; straight only where neither connects two stations), and
    the stations as points."""
    return _drawn(_new_lines(name))


def map_lines(name: str) -> dict:
    """See _map_lines; a step-free network is drawn as its base network (the same lines). No lock and no memory:
    the live server serves it through its LayerCache (one build per network), the static export one network at a
    time, and the disk cache is safe to share (a file per version, written whole)."""
    from .step_free import base

    return _map_lines(base(name))


def _map_lines(name: str) -> dict:
    """What the map draws for the scenario: every line, the network's own and the
    new ones, side by side where they share a corridor (linework, computed over all of them together, so
    a GPE line beside an existing one is not drawn over it; pieces away from the new lines keep the
    network's own offsets), and every station on these lines: the network's own (kind "stop") and the new
    ones ("station"). New lines have mode "metro" (the map's Metro layer) and ``gpe``: true
    (drawn as thick as the RER). No new lines (the current network): no features."""
    import hashlib
    import inspect

    import geopandas as gpd

    from . import layers, linework
    from .config import CACHE, CRS_GRID, CRS_WGS84

    new_lines_ = _new_lines(name)
    raw = [f for f in new_lines_["features"] if f["properties"]["kind"] == "line"]
    out = {"type": "FeatureCollection", "features": []}
    # on disk: ~15 s to compute, keyed by what it is drawn from (the drawing code, the shapes, the stations, the new lines)
    h = hashlib.sha256(Path(linework.__file__).read_bytes() + (inspect.getsource(_map_lines) + inspect.getsource(_drawn)).encode())
    if raw:
        layers.load_line_shapes(), layers.load_lines(), layers.load_stations()  # built if missing
        for f in (Path(layers.__file__), layers.LINE_SHAPES, layers.LINES, layers.STATIONS):
            h.update(f.read_bytes())
    h.update(json.dumps(new_lines_, sort_keys=True).encode())
    if has_rer_e(name):
        from . import rer_e

        h.update(Path(rer_e.__file__).read_bytes())
    cached = CACHE / "map_lines" / f"{name}-{h.hexdigest()[:16]}.json"
    if cached.exists():
        return json.loads(cached.read_text())
    if raw:
        fc = lines_geojson(name)
        new = gpd.GeoDataFrame.from_features(raw, crs=CRS_WGS84).to_crs(CRS_GRID)
        new = new.assign(mode="gpe")[["name", "mode", "color", "text_color", "geometry"]]
        own = layers.load_line_shapes()
        if has_rer_e(name):  # drawn to Mantes-la-Jolie
            own = pd.concat([own, rer_e.map_line(own)], ignore_index=True)
        own = own[["name", "mode", "color", "text_color", "geometry"]].to_crs(CRS_GRID)
        drawn = linework.corridor_offsets(pd.concat([own, new], ignore_index=True), layers.MAP_LINE_WIDTHS)
        drawn["geometry"] = drawn.geometry.simplify(2)  # as layers.build_drawn
        # the stations' dots on these lines (linework.station_dots): the network's own ("stop"), then the new ones
        e = {n: ["E"] for stops in rer_e.plan(rer_e_timetable(name)).stops for n in stops} if has_rer_e(name) else {}
        stops = layers.stations_geojson(layers.stations_on(drawn, e))["features"]
        dots = gpd.GeoDataFrame.from_features([f for f in fc["features"] if f["properties"]["kind"] == "station"], crs=CRS_WGS84)
        dots = linework.station_dots(dots.to_crs(CRS_GRID), drawn, lambda r: r.lines.split(" · "), layers.MAP_LINE_WIDTHS)
        for f in stops:
            f["properties"]["kind"] = "stop"
        gpe = drawn["mode"] == "gpe"
        drawn["gpe"] = gpe
        drawn.loc[gpe, "mode"] = "metro"
        drawn["kind"] = "line"
        lines = json.loads(drawn.to_crs(CRS_WGS84).to_json(drop_id=True))["features"]
        for f in lines:  # the network's own lines as the page has them (no gpe flag)
            if not f["properties"]["gpe"]:
                del f["properties"]["gpe"]
        out["features"] = stops + json.loads(dots.to_crs(CRS_WGS84).to_json(drop_id=True))["features"] + lines
    # written whole (a temporary file of its own, renamed: readers see the old state or the new file, never part
    # of it), then earlier versions removed, never this one
    cached.parent.mkdir(parents=True, exist_ok=True)
    tmp = cached.with_name(f"{cached.stem}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(out))
    tmp.replace(cached)
    for old in cached.parent.glob(f"{name}-*.json"):
        if old != cached:
            old.unlink(missing_ok=True)
    return out


def _new_lines(name: str) -> dict:
    """lines_geojson's features before drawing (one LineString per section, the stations where they are)."""
    from . import gpe_tracks, linecolours

    st = stations()
    feats, seen = [], {}
    for sec in sections_for(name) if name != "current" else []:
        coords, sources = gpe_tracks.section_coords(sec.stations)
        feats.append({"type": "Feature", "geometry": {"type": "LineString", "coordinates": coords},
                      "properties": {"kind": "line", "line": sec.line, "section": sec.route,
                                     "straight_segments": sources.count("straight"),
                                     "color": linecolours.colour(sec.line, f"#{COLORS[sec.line]}"),
                                     "text_color": linecolours.text_colour(sec.line, "#FFFFFF"), "name": sec.line}})
        for c in sec.stations:
            seen.setdefault(c, []).append(sec.line)
    opened = {x.code: x.lines for x in stops_opened(name)} if name != "current" else {}  # existing lines that stop there too (new_stops)
    for c, lines in seen.items():
        feats.append({"type": "Feature",
                      "geometry": {"type": "Point", "coordinates": [float(st.loc[c].lon), float(st.loc[c].lat)]},
                      "properties": {"kind": "station", "name": st.loc[c, "name"],
                                     "lines": " · ".join([*sorted(set(lines), key=int), *opened.get(c, ())]),
                                     "color": linecolours.colour(sorted(set(lines), key=int)[0], f"#{COLORS[sorted(set(lines), key=int)[0]]}")}})
    return {"type": "FeatureCollection", "features": feats}


def _drawn(fc: dict) -> dict:
    """The lines side by side where they share a track (linework, the RER's widths: the map draws them in
    the metro layer at the RER's thickness) and the stations on their lines, as the map draws them."""
    import geopandas as gpd

    from . import linework
    from .config import CRS_GRID, CRS_WGS84
    from .layers import MAP_LINE_WIDTHS

    lines = [f for f in fc["features"] if f["properties"]["kind"] == "line"]
    points = [f for f in fc["features"] if f["properties"]["kind"] != "line"]
    if not lines:
        return fc
    lg = gpd.GeoDataFrame.from_features(lines, crs=CRS_WGS84).to_crs(CRS_GRID)
    lg["mode"] = "gpe"
    drawn = linework.corridor_offsets(lg, MAP_LINE_WIDTHS, key="line").drop(columns="mode")
    out = []
    for f in json.loads(drawn.to_crs(CRS_WGS84).to_json(drop_id=True))["features"]:
        out.append(f)
    if points:
        sg = gpd.GeoDataFrame.from_features(points, crs=CRS_WGS84).to_crs(CRS_GRID)
        sg = linework.snap_stations(sg, lg, lambda r: str(r.lines).split(" · "), line_key="line")
        out += json.loads(sg.to_crs(CRS_WGS84).to_json(drop_id=True))["features"]
    return {"type": "FeatureCollection", "features": out}


def onehour_dir(name: str | None = None, minutes: int = 60, delays: bool | None = None) -> Path:
    """Where the one-hour city of a scenario goes (the current network: outputs/onehour);
    other time budgets in a subfolder (outputs/onehour[/<scenario>]/90min). ``delays`` (default the
    settings' Model.delays): with the delays (as_run.py), in outputs/onehour-delays."""
    from . import config, settings

    name = name or config.SCENARIO
    OUTPUTS = config.OUTPUTS
    top = OUTPUTS / ("onehour-delays" if (settings.current().model.delays if delays is None else delays) else "onehour")
    d = top if name == "current" else top / name
    return d if minutes == 60 else d / f"{minutes}min"


def sections(year: int) -> list[Section]:
    out = [s for s in (L15S, L15R) if s.year <= year]
    out += [s for s in (_grown("16", "16", L16, year), _grown("17", "17", L17, year), _grown("18", "18", L18, year))
            if s is not None]
    return out


# ---------------------------------------------------------------- inputs

# SGP open data on data.gouv.fr (Licence Ouverte), fetched on first use
SGP_FILES = {
    "gares_shp.zip": "0b4c886d-a3a6-486d-8500-477d67d710cd",  # "Point de localisation des gares du GPE" (2016)
    "intergares.csv": "0a96c121-24be-4844-8b7c-8510ce6131d8",  # "Temps de parcours intergares prévisionnels" (2015)
    "correspondances.csv": "894a4ee0-aa00-4056-b461-a2cd3d9e98cf",  # "Temps de correspondance prévisionnels" (2015)
}


def ensure_inputs() -> None:
    import requests

    RAW.mkdir(parents=True, exist_ok=True)
    for name, rid in SGP_FILES.items():
        f = RAW / name
        if not f.exists():
            log.info("downloading SGP %s", name)
            r = requests.get(f"https://www.data.gouv.fr/api/1/datasets/r/{rid}", timeout=60,
                             headers={"User-Agent": "idf-transit"})
            r.raise_for_status()
            f.write_bytes(r.content)
    if not (RAW / "gares_shp").exists():
        with zipfile.ZipFile(RAW / "gares_shp.zip") as z:
            z.extractall(RAW / "gares_shp")

def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def stations() -> pd.DataFrame:
    """SGP station points: code, name, lat, lon (WGS84)."""
    import geopandas as gpd

    ensure_inputs()
    shp = next((RAW / "gares_shp").rglob("*.shp"))
    g = gpd.read_file(shp, encoding="cp1252").to_crs(4326)
    return pd.DataFrame({"code": g.CODE, "name": g.LIBELLE.str.replace('"', "", regex=False),
                         "lat": g.geometry.y.round(6), "lon": g.geometry.x.round(6)}).set_index("code")


def _seconds(text: str) -> float | None:
    """'4 min 30' -> 270; '3 min à 4 min' -> 210; 'n.d.' / '-' -> None."""
    if "\n" in str(text).strip():  # one time a line (Orly, 14 <-> 18: 15 s across the platform, 1 min 30 by the mezzanine):
        times = [x for x in map(_seconds, str(text).strip().split("\n")) if x is not None]  # the longest
        return max(times, default=None)
    nums = [int(x) for x in re.findall(r"\d+", str(text).split("secondes")[0])]
    if not nums or "min" not in str(text):
        return None
    if "à" in str(text):  # a range: the middle
        return 60 * (nums[0] + nums[-1]) / 2
    return 60 * nums[0] + (nums[1] if len(nums) > 1 else 0)


def sgp_transfers() -> pd.DataFrame:
    """SGP transfer times: station code, connecting line (as written), seconds."""
    raw = (RAW / "correspondances.csv").read_bytes().decode("cp850").replace("\r\n", "\n").replace("\r", "\n")
    rows = list(csv.reader(io.StringIO(raw), delimiter=";"))
    head = next(i for i, r in enumerate(rows) if r and r[0] == "Ligne")
    out = []
    for r in rows[head + 1:]:
        if len(r) >= 5 and r[1].startswith("GA"):
            out.append((r[1], r[3].strip(), _seconds(r[4]), r[4].strip() == ""))
    df = pd.DataFrame(out, columns=["code", "connection", "seconds", "blank"])
    # a blank time continues the station's previous row (La Défense: one access
    # time from the interchange hub for every line there)
    df.loc[~df.blank, "fill"] = df.loc[~df.blank, "seconds"]
    df["seconds"] = df.groupby("code")["fill"].ffill().where(df.blank, df.seconds)
    return df[["code", "connection", "seconds"]]


def _fit_speed(st: pd.DataFrame) -> tuple[float, float]:
    """time = a + d / v over L15 South and West segments (d: straight line, m)."""
    d, t = [], []
    for s in (L15S, L15W):
        for a, b, x in zip(s.stations, s.stations[1:], s.times):
            d.append(_metres(st, a, b))
            t.append(x)
    slope, a = np.polyfit(d, t, 1)
    return float(a), float(1 / slope)


def _metres(st: pd.DataFrame, a: str, b: str) -> float:
    la, lb = st.loc[a], st.loc[b]
    k = np.cos(np.radians((la.lat + lb.lat) / 2))
    return float(np.hypot((la.lat - lb.lat) * 111_195, (la.lon - lb.lon) * 111_195 * k))


def run_times(sec: Section, st: pd.DataFrame) -> list[int]:
    if all(t is not None for t in sec.times):
        return list(sec.times)
    a, v = _fit_speed(st)
    return [int(round(a + _metres(st, x, y) / v)) if t is None else t
            for x, y, t in zip(sec.stations, sec.stations[1:], sec.times)]


# ---------------------------------------------------------------- the feed

def full_section(sec: Section) -> Section:
    """The complete line a section belongs to (L15 sections are lines of their own)."""
    spec = {"16": L16, "17": L17, "18": L18}.get(sec.route)
    if spec is None:
        return sec
    return Section(sec.route, sec.line, spec[0], spec[1], 2031)


def _offset_on_full_line(full: Section, station: str, direction: int, st: pd.DataFrame) -> int:
    """Run time from the complete line's terminus (direction 0: its first station,
    1: its last) to ``station``."""
    rt = run_times(full, st)
    stations = list(full.stations)
    i = stations.index(station)
    return int(sum(rt[:i]) if direction == 0 else sum(rt[i:]))


def _headway(line: str, t: int) -> int:
    peak = HEADWAYS[line]
    h = t / 3600
    if 7 <= h < 10 or 16 <= h < 20:
        return peak
    if h >= 21 or h < 6.5:
        return max(2 * peak, 480)
    return int(1.5 * peak)


def departures(first: int, last: int, headway) -> list[int]:
    """Departures from ``first`` to ``last`` (seconds), each ``headway(t)`` after the one before (the missing lines of
    the full timetable are laid out the same way, fallback_lines.py)."""
    out, t = [], first
    while t <= last:
        out.append(t)
        t += headway(t)
    return out


def _departures(line: str, offset: int) -> list[int]:
    return departures(FIRST + offset, LAST, lambda t: _headway(line, t))


def _hms(s: int) -> str:
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


LINE_NAMES = {"Métro": 1, "RER": 2, "Transilien": 2, "Tramway": 0}
RENAMED = {"Tram Express Nord": (0, "T11"), "Tram Express Sud": (0, "T12")}  # projects of 2015, under their names of today


def _idfm_platforms(st: pd.DataFrame) -> pd.DataFrame:
    """IDFM boarding stops within LINK_M of each GPE station with the
    (route_type, short name) of the routes serving them."""
    from . import corrections

    zf = zipfile.ZipFile(corrections.corrected_feed())  # IDFM's corrected feed: scenario feeds are built from it

    def read_gtfs(name, **kw):
        return pd.read_csv(zf.open(name), dtype=str, **kw)

    stops = read_gtfs("stops.txt")
    stops = stops[stops.location_type.fillna("0").isin(["0", ""])].copy()
    stops["lat"], stops["lon"] = stops.stop_lat.astype(float), stops.stop_lon.astype(float)
    near = []
    for code, s in st.iterrows():
        k = np.cos(np.radians(s.lat))
        d = np.hypot((stops.lat - s.lat) * 111_195, (stops.lon - s.lon) * 111_195 * k)
        sel = stops[d < LINK_M]
        near += [(code, sid, m, s.lat, s.lon) for sid, m in zip(sel.stop_id, d[d < LINK_M])]
    near = pd.DataFrame(near, columns=["code", "stop_id", "m", "lat", "lon"])  # lat, lon: the GPE station
    routes = read_gtfs("routes.txt")[["route_id", "route_type", "route_short_name"]]
    trips = read_gtfs("trips.txt", usecols=["route_id", "trip_id"]).merge(routes)
    ids = set(near.stop_id)
    (trip, trip_ids), (stop, stop_ids) = stop_times.columns(zf, "trip_id", "stop_id")
    on = np.array([s in ids for s in stop_ids], bool)[stop]
    calls = pd.DataFrame({"trip_id": trip[on], "stop_id": stop[on]}).drop_duplicates()
    calls = calls.assign(trip_id=np.array(trip_ids, object)[calls.trip_id], stop_id=np.array(stop_ids, object)[calls.stop_id])
    served = calls.merge(trips, on="trip_id")[
        ["stop_id", "route_type", "route_short_name"]].drop_duplicates()
    return near.merge(served, on="stop_id")


def _connection_key(text: str) -> tuple[int, str] | None:
    """'Métro 9' -> (1, '9'); 'RER C' -> (2, 'C'); 'Transilien L/U' -> (2, 'L/U');
    'Tramway T6' -> (0, 'T6'); GPE-internal rows -> None. Lines marked "(Projet)"
    in 2015 count where they now run (line 4 at Bagneux, T4, T9): only lines
    found near the station in today's feed are linked."""
    text = text.replace("(Projet)", "").strip()
    if text in RENAMED:
        return RENAMED[text]
    if (m := re.match(r"Ligne (\d+) < > ", text)) and int(m[1]) < 14:  # an existing line beside the new ones: line 11 at Noisy - Champs
        return 1, m[1]
    for word, rtype in LINE_NAMES.items():
        if text.startswith(word):
            return rtype, text[len(word):].strip()
    return None


def _names(text: str) -> list[str]:
    """The lines of a connection's name: 'L/U' -> L, U. 'E / Transilien P' -> E, P."""
    return [n.strip().rsplit(" ", 1)[-1] for n in text.split("/")]


def stops_opened(name: str) -> list:
    """The stations a network opens on existing lines (new_stops): the calendar's stages, not line 15 South alone."""
    from . import new_stops
    from .step_free import base

    year = SCENARIOS.get(base(name))
    return new_stops.opened(year) if isinstance(year, int) else []


def feed_path(name: str) -> Path:
    """Where the merged feed of a scenario goes (``build_feed`` builds it). A
    globally unique file name: r5py links its inputs into one cache folder by
    file name, so two feeds called gtfs.zip would load the same network."""
    from . import versions

    v = f"{name}-v{feed_version(name)}-{versions.version(versions.recipe(name))}"  # step-free: e.g. gpe2031-stepfree-v12s4-0f1e2d3c4b
    return OUT / v / f"{v}-gtfs.zip"


def feed_version(name: str) -> int | str:
    """FEED_VERSION, or FEED_VERSION + 1 for networks with the L15 ring (they changed once more, when L15 became
    through-running: 4 against 3 before the access rule).
    A step-free network: its base's version ("c" + corrections.VERSION for the corrected feed), "s", step_free.VERSION."""
    from . import step_free

    if step_free.is_step_free(name):
        b = step_free.base(name)
        from . import corrections

        return f"{'c' + str(corrections.VERSION) if b == 'current' else feed_version(b)}s{step_free.VERSION}"
    return FEED_VERSION + 1 if any(s.loop for s in sections_for(name)) else FEED_VERSION


def available(name: str) -> bool:
    """Whether a scenario's feed and network (its bundle) are built (nothing is built here)."""
    from . import bundle
    from .network import feed_file, osm_file, stand_in

    if name == "current":
        return True
    feed = feed_file(name)
    return (feed.exists() or stand_in(feed).exists()) and osm_file(name).exists() and bundle.exists(name)


def build_feed(name: str, force: bool = False) -> Path:
    """The merged GTFS feed of a scenario, built if missing. A table or a file that changes gives it another name (``feed_path``), as
    for the corrected feed."""
    from . import corrections, network, new_stops, step_free, versions
    from .depth import access_depths

    if step_free.base(name) != "current":
        ensure_inputs()  # the name follows from them
    out = feed_path(name)
    if not force:
        network.away(out)
    if out.exists() and not force:
        return out
    corrected = corrections.corrected_feed()
    versions.record(out, name)
    if step_free.is_step_free(name):
        b = step_free.base(name)
        src = corrected if b == "current" else build_feed(b)
        step_free.filter_feed(src, out)
        _same_day(src, out)
        return out
    st = stations()
    secs = sections_for(name)
    marked = _marked_feed(corrected)  # after v9: the feeds' transfers.txt says which times the build takes as they are
    stops, trips, times, pathways, transfers = [], [], [], [], []
    used = {}  # station code -> parent stop id

    def platform(code: str, route: str) -> str:
        parent = f"GPE:{code}"
        if code not in used:
            s = st.loc[code]
            used[code] = parent
            stops.append(dict(stop_id=parent, stop_name=s["name"], stop_lat=s.lat, stop_lon=s.lon, location_type="1"))
            stops.append(dict(stop_id=f"GPE:{code}:E", stop_name=f"{s['name']} (accès)", stop_lat=s.lat, stop_lon=s.lon,
                              location_type="2", parent_station=parent))
        sid = f"GPE:{code}:{route}"
        if not any(x["stop_id"] == sid for x in stops):
            s = st.loc[code]
            stops.append(dict(stop_id=sid, stop_name=s["name"], stop_lat=s.lat, stop_lon=s.lon, location_type="0",
                              parent_station=parent))
            for a, b, d in ((f"GPE:{code}:E", sid, "in"), (sid, f"GPE:{code}:E", "out")):
                pathways.append(dict(pathway_id=f"GPE:{code}:{route}:{d}", from_stop_id=a, to_stop_id=b,
                                     pathway_mode="1", is_bidirectional="0", traversal_time=str(access_s(s["name"], route))))
            # the station's other entrances (corrections/gpe_extra_entrances.csv): IDFM's rule on the straight line
            # to the platform, plus the vertical part
            for i, x in enumerate(_extra_entrances().get(code, []), 2):
                e = f"GPE:{code}:E{i}"
                if not any(y["stop_id"] == e for y in stops):
                    stops.append(dict(stop_id=e, stop_name=f"{s['name']} ({x['name']})", stop_lat=x["lat"],
                                      stop_lon=x["lon"], location_type="2", parent_station=parent))
                ratio, speed = _idfm_rule()
                m = ratio * _metres_ll(x["lat"], x["lon"], s.lat, s.lon)
                from .depth import gpe_depth, gpe_vertical_s
                t = round(m / speed) + gpe_vertical_s(s["name"], gpe_depth(s["name"], route)[0])
                for a, b, d in ((e, sid, "in"), (sid, e, "out")):
                    pathways.append(dict(pathway_id=f"GPE:{code}:{route}:E{i}:{d}", from_stop_id=a, to_stop_id=b,
                                         pathway_mode="1", is_bidirectional="0", length=f"{m:.2f}", traversal_time=str(t)))
        return sid

    offsets = {"15": 0, "16": 60, "17": 180, "18": 30}  # L16 / L17 alternate on their trunk
    for sec in secs:
        rt = run_times(sec, st)
        # the ring shares the South service's platforms (same platform at every
        # station, no transfer between them); stops keep the "15S" suffix so the
        # earlier phases' feeds are unchanged
        key = "15S" if sec.loop else sec.route
        full = full_section(sec)
        for direction in (0, 1):
            seq_st = list(sec.stations) if direction == 0 else list(reversed(sec.stations))
            legs = list(rt) if direction == 0 else list(reversed(rt))
            if sec.loop:  # one and a half turns: any trip up to half the ring stays on one train
                half = len(legs) // 2
                seq_st, legs = seq_st + seq_st[1:half + 1], legs + legs[:half]
                shift = 0
            else:
                # Timetables are laid out on the complete line, from its terminus in
                # this direction: a section runs the part of each trip it covers, so a
                # later extension adds stops without moving the times at existing
                # stations (a phase can only improve on the previous one)
                shift = _offset_on_full_line(full, seq_st[0], direction, st)
            plats = [platform(c, key) for c in seq_st]
            for k, dep in enumerate(d + shift for d in _departures(sec.line, offsets[sec.line] + 37 * direction)):
                tid = f"GPE:{sec.route}:{direction}:{k}"
                trips.append(dict(route_id=f"GPE:{sec.route}", service_id="GPE:daily", trip_id=tid,
                                  trip_headsign=("Rocade" if sec.loop else st.loc[seq_st[-1], "name"]),
                                  direction_id=str(direction)))
                t = dep
                for i, plat in enumerate(plats):
                    times.append(dict(trip_id=tid, arrival_time=_hms(t), departure_time=_hms(t), stop_id=plat,
                                      stop_sequence=str(i), pickup_type="0", drop_off_type="0"))
                    if i < len(legs):
                        t += legs[i]

    # transfers: GPE <-> existing lines (SGP times), GPE <-> GPE
    sgp = sgp_transfers()
    near = _idfm_platforms(st.loc[list(used)])
    down = access_depths(_platforms_feed()).set_index("stop_id").depth_m
    gpe_stops = pd.DataFrame([s for s in stops if s["location_type"] == "0"])
    gpe_stops["code"] = gpe_stops.stop_id.str.split(":").str[1]

    # the stations opened on existing lines (new_stops): one more existing platform beside the GPE station, and its way in
    opened = {}
    for x in (x for x in stops_opened(name) if x.code in used):
        s = st.loc[x.code]
        opened[x.stop_id] = p = new_stops.platform(x, s.lat, s.lon)
        stops.append(dict(stop_id=x.stop_id, stop_name=s["name"], stop_lat=p["lat"], stop_lon=p["lon"], location_type="0",
                          parent_station=used[x.code], wheelchair_boarding="1"))
        near = pd.concat([near, pd.DataFrame([dict(code=x.code, stop_id=x.stop_id, m=_metres_ll(s.lat, s.lon, p["lat"], p["lon"]), lat=s.lat, lon=s.lon,
                                                   route_type=new_stops.RAIL, route_short_name=n) for n in x.lines])], ignore_index=True)
        down[x.stop_id] = p["depth"]

    # a GPE station's entrance that also leads to an existing line's platform (corrections/gpe_entrances.csv:
    # Saint-Maur - Créteil's north access to the RER A), timed by IDFM's rule plus that platform's vertical part
    for r in pd.read_csv(ROOT / "corrections" / "gpe_entrances.csv", dtype=str).itertuples():
        if r.station_code in used:
            pathways += _entrance_link(r.station_code, r.stop_id, near, down)

    def link(a: str, b: str, secs_: float, **marks):
        for x, y in ((a, b), (b, a)):
            transfers.append(dict(from_stop_id=x, to_stop_id=y, transfer_type="2", min_transfer_time=str(int(secs_)), **marks))

    if left := left_out(sgp, near, set(used)):
        log.warning("scenario %s: published changes without their line at the station: %s", name,
                    "; ".join(f"{st.loc[c, 'name']}, {x}" for c, x in left))
    for _, r in sgp.dropna().iterrows():
        key = _connection_key(r.connection)
        if key is None or r.code not in used:
            continue
        rtype, names = key
        cand = near[(near.code == r.code) & (near.route_type == str(rtype)) & near.route_short_name.isin(_names(names))]
        for g in gpe_stops[gpe_stops.code == r.code].stop_id:
            for sid in cand.stop_id.unique():
                link(g, sid, r.seconds)
    gpe_internal = {"GA33": 120, "GA08": 60, "GA17": 150, "GA46": 90, "GA34": SAME_PLATFORM_S, "GA01": SAME_PLATFORM_S,
                    "GA23": JUNCTION_S, "GA10": JUNCTION_S}
    for code, s in gpe_internal.items():
        g = list(gpe_stops[gpe_stops.code == code].stop_id)
        for i in range(len(g)):
            for j in range(i + 1, len(g)):
                link(g[i], g[j], s)
    # line 14 at the GPE stations it shares (IDFM's platforms)
    for code, s in (("GA33", 120), ("GA17", 150), ("GA46", 90)):
        m14 = near[(near.code == code) & (near.route_type == "1") & (near.route_short_name == "14")].stop_id.unique()
        for g in gpe_stops[gpe_stops.code == code].stop_id:
            for sid in m14:
                link(g, sid, s)
    # the other platforms of the station: the change rule
    timed = {(t["from_stop_id"], t["to_stop_id"]) for t in transfers}
    beside = near[(near.m <= RULE_M) & near.route_type.isin({str(x) for x in LINE_NAMES.values()})].drop_duplicates(["code", "stop_id"])
    for g, code in zip(gpe_stops.stop_id, gpe_stops.code):
        for r in beside[beside.code == code].itertuples():
            if (g, r.stop_id) not in timed:
                s = _rule_change_s(st.loc[code, "name"], g.split(":")[2], r, down.get(r.stop_id, 0.0))
                link(g, r.stop_id, s, **({"in_station": "rule", "station_s": str(s)} if marked else {}))

    # the existing line's entrances also lead to the GPE platforms it has a transfer with: IDFM's rule on the
    # straight line from the entrance to the GPE platform, plus the GPE vertical part, as every other entrance
    pathways += _idfm_entrance_links(transfers, st)
    # and the GPE station's entrance leads to those IDFM platforms, by the same rule (as gpe_entrances.csv's rows)
    have = {x["pathway_id"] for x in pathways}
    for t in transfers:
        g, sid = t["from_stop_id"], t["to_stop_id"]
        if g.startswith("GPE:") and not sid.startswith("GPE:"):
            code = g.split(":")[1]
            if f"GPE:{code}:{sid}:in" not in have and not near[(near.code == code) & (near.stop_id == sid)].empty:
                new = _entrance_link(code, sid, near, down, opened)
                pathways += new
                have |= {x["pathway_id"] for x in new}

    # one row per pair: the shortest (Massy: RER B and C share platforms)
    transfers = (pd.DataFrame(transfers).assign(t=lambda d: d.min_transfer_time.astype(int)).sort_values("t")
                 .drop_duplicates(["from_stop_id", "to_stop_id"]).drop(columns="t").fillna("").to_dict("records"))
    if marked:
        transfers = published_marks(transfers, sgp)
    routes = [dict(route_id=f"GPE:{s.route}", agency_id="GPE", route_short_name=s.line,
                   route_long_name=f"Ligne {s.line} ({s.route})", route_type="1", route_color=COLORS[s.line])
              for s in secs]
    shapes, drop = [], set()
    if has_rer_e(name):
        from . import rer_e

        with zipfile.ZipFile(corrected) as z:
            change = rer_e.build(z, rer_e_timetable(name))
        trips, times, shapes, drop = trips + change.trips, times + change.stop_times, change.shapes, change.drop
    for x in (x for x in stops_opened(name) if x.stop_id in opened):
        with zipfile.ZipFile(corrected) as z:
            change = new_stops.build(z, x, opened[x.stop_id]["lat"], opened[x.stop_id]["lon"])
        if both := drop & change.drop:
            raise ValueError(f"{len(both)} trips are changed twice: by rer_e and at {x.code}")
        trips, times, drop = trips + change.trips, times + change.stop_times, drop | change.drop
    _write_merged(out, dict(stops=stops, routes=routes, trips=trips, stop_times=times, pathways=pathways,
                            transfers=transfers, **({"shapes": shapes} if shapes else {}),
                            agency=[dict(agency_id="GPE", agency_name="Grand Paris Express (scenario)",
                                         agency_url="https://www.grandparisexpress.fr", agency_timezone="Europe/Paris")]), drop)
    _same_day(corrected, out)
    summary = pd.DataFrame([dict(route=s.route, stations=len(s.stations), minutes=round(sum(run_times(s, st)) / 60, 1))
                            for s in secs])
    log.info("scenario %s: %s; %d trips, %d transfers → %s", name, summary.to_dict("records"), len(trips),
             len(transfers), out)
    return out


def _marked_feed(feed: Path) -> bool:
    """Whether a feed's transfers.txt has the marks of ticket #80 (street_changes.IN_STATION)."""
    with zipfile.ZipFile(feed) as zf, zf.open("transfers.txt") as f:
        return "in_station" in f.readline().decode("utf-8-sig").strip().split(",")


def published_marks(transfers: list[dict], sgp: pd.DataFrame) -> list[dict]:
    """The scenario's transfers with those at a time of SGP's table (``sgp_transfers``) for their station marked
    (street_changes.IN_STATION, "published"): the network build takes it as it is, whatever the walk through today's
    streets. The change rule's come marked as such, the project's own times are not marked. The station pages tell SGP's times the same way."""
    times = {(c, int(s)) for c, s in zip(sgp.code, sgp.seconds) if pd.notna(s)}
    out = []
    for t in transfers:
        gpe = next(x for x in (t["from_stop_id"], t["to_stop_id"]) if x.startswith("GPE:"))
        s = t["min_transfer_time"]
        out.append(t | {"in_station": "published", "station_s": s} if not t.get("in_station") and (gpe.split(":")[1], int(s)) in times else t)
    return out


def left_out(sgp: pd.DataFrame, near: pd.DataFrame, codes: set[str]) -> list[tuple[str, str]]:
    """The published changes with an existing line that a network doesn't make, at its stations ``codes``: (station code, the change and its line), the line not being
    beside the station in the feed. Until 2026-12-30 they went by without a word: that's how the RER E at Villiers - Champigny - Bry was missed.
    Those between the new lines are written in build_feed."""
    here = set(zip(near.code, near.route_type, near.route_short_name))
    out = []
    for r in sgp.dropna().itertuples():
        if r.code not in codes:
            continue
        key = _connection_key(r.connection)
        if key is not None:
            out += [(r.code, f"{r.connection}: {n}") for n in _names(key[1]) if (r.code, str(key[0]), n) not in here]
        elif not r.connection.startswith("Ligne"):  # a name it doesn't know
            out.append((r.code, r.connection))
    return out


def _rule_change_s(station: str, route: str, r, depth: float) -> int:
    """The change between a GPE platform and an existing one (``r``: a row of ``_idfm_platforms``) by the rule of the other changes
    (corrections.rule_transfer_s), without half a platform either way: a GPE station is one point, set anywhere on it (the maintainer,
    NOTES.md 2026-12-30). ``depth``: the existing platform's."""
    from . import new_stops
    from .corrections import TRANSFER_FLOOR_M, board_wait_s
    from .depth import gpe_depth, vertical_s
    from .station_platforms import generated, nearest_any_m

    assert not r.stop_id.startswith(new_stops.PREFIX)  # these come with a published time
    ratio, speed = _idfm_rule()
    gen = generated(_platforms_feed()).get(r.stop_id)
    gap = r.m if gen is None else nearest_any_m(r.lon, r.lat, gen)
    return round(ratio * gap / speed) + vertical_s(max(TRANSFER_FLOOR_M, abs(gpe_depth(station, route)[0] - depth))) + board_wait_s()


def _extra_entrances() -> dict[str, list[dict]]:
    """station code -> its entrances beyond the one at the station (corrections/gpe_extra_entrances.csv)."""
    t = pd.read_csv(ROOT / "corrections" / "gpe_extra_entrances.csv", dtype={"station_code": str})
    out: dict[str, list[dict]] = {}
    for r in t.itertuples():
        out.setdefault(r.station_code, []).append({"name": r.name, "lat": float(r.lat), "lon": float(r.lon)})
    return out


@lru_cache(maxsize=1)
def _idfm_rule() -> tuple[float, float]:
    """(length / straight line, m/s) of a walk inside a station: depth.station_rule (the zigzag at the street speed,
    since corrected feed v5; IDFM's entrance-pathway medians before)."""
    from .depth import station_rule

    return station_rule()


def _metres_ll(la1: float, lo1: float, la2: float, lo2: float) -> float:
    from .corrections import _m

    return _m(la1, lo1, la2, lo2)


def _platforms_feed() -> Path:
    """The timetable the corrected feed draws its platforms and depths from (corrections.build): the full one, with a stop per
    line where lines share one (SP1). In IDFM's own, La Défense's E and L and Massy's B have no platform and no depth."""
    from . import corrections, full_timetable

    return corrections.split_feed(full_timetable.feed())


def _entrance_link(code: str, stop_id: str, near: pd.DataFrame, down: pd.Series, opened: dict[str, dict] | None = None) -> list[dict]:
    """Pathways (in and out) from a GPE station's entrance to an IDFM platform: IDFM's rule on the straight line
    (corrections.idfm_rule) plus the platform's vertical part (``down``: depth.access_depths), and on the way out half
    the generated platform (corrections.exit_pathways), as the corrected feed times its own. ``opened``: the platforms of the
    stations opened on existing lines (new_stops)."""
    from .corrections import half_platform_s
    from .depth import vertical_s
    from .station_platforms import generated, nearest_m

    hit = near[(near.code == code) & (near.stop_id == stop_id)]
    if hit.empty:
        raise ValueError(f"corrections/gpe_entrances.csv: {stop_id} not within {LINK_M} m of {code}")
    ratio, speed = _idfm_rule()
    gen = (opened or {}).get(stop_id) or generated(_platforms_feed()).get(stop_id)
    straight = float(hit.m.iloc[0])
    if gen is not None:  # to the nearest point of the generated platform (ticket #50)
        straight = nearest_m(float(hit.lon.iloc[0]), float(hit.lat.iloc[0]), gen["line"])
    t = round(ratio * straight / speed) + (vertical_s(down[stop_id]) if stop_id in down.index else 0)
    back = t if gen is None else round(t + half_platform_s(gen, ratio, speed))
    e = f"GPE:{code}:E"
    return [dict(pathway_id=f"GPE:{code}:{stop_id}:{d}", from_stop_id=a, to_stop_id=b, pathway_mode="1",
                 is_bidirectional="0", length=f"{ratio * straight:.2f}", traversal_time=str(x))
            for a, b, d, x in ((e, stop_id, "in", t), (stop_id, e, "out", back))]


@lru_cache(maxsize=1)
def _idfm_entrances_of() -> dict[str, list[tuple[str, float, float]]]:
    """IDFM stop -> the entrances (id, lat, lon) with a pathway into it, in the corrected feed."""
    from . import corrections

    with zipfile.ZipFile(corrections.corrected_feed()) as zf:
        stops = pd.read_csv(zf.open("stops.txt"), dtype=str, usecols=["stop_id", "stop_lat", "stop_lon", "location_type"])
        pw = pd.read_csv(zf.open("pathways.txt"), dtype=str, usecols=["from_stop_id", "to_stop_id"])
    ent = stops[stops.location_type == "2"].set_index("stop_id")
    out: dict[str, list] = defaultdict(list)
    for a, b in {(a, b) for a, b in zip(pw.from_stop_id, pw.to_stop_id)} | {(b, a) for a, b in
                                                                            zip(pw.from_stop_id, pw.to_stop_id)}:
        if a in ent.index and b not in ent.index:
            out[b].append((a, float(ent.stop_lat[a]), float(ent.stop_lon[a])))
    return {k: sorted(set(v)) for k, v in out.items()}


def _idfm_entrance_links(transfers: list[dict], st: pd.DataFrame) -> list[dict]:
    """Pathways (in and out) from the entrances of each IDFM platform a GPE platform has a transfer with, to that
    GPE platform: IDFM's rule on the straight line from the entrance to the GPE station, plus its vertical part. The same both
    ways: a GPE station is one point, without a platform to walk half of (the maintainer, NOTES.md 2026-12-28).
    Entrances over LINK_M from the GPE station are left out."""
    from .depth import gpe_depth, gpe_vertical_s

    ratio, speed = _idfm_rule()
    ents = _idfm_entrances_of()
    out, seen = [], set()
    for t in transfers:
        g, sid = t["from_stop_id"], t["to_stop_id"]
        if not g.startswith("GPE:") or sid.startswith("GPE:"):
            continue
        _, code, route = g.split(":")
        s = st.loc[code]
        for e, lat, lon in ents.get(sid, []):
            if (e, g) in seen:
                continue
            seen.add((e, g))
            straight = _metres_ll(lat, lon, s.lat, s.lon)
            if straight > LINK_M:
                continue
            m = ratio * straight
            secs = round(m / speed) + gpe_vertical_s(s["name"], gpe_depth(s["name"], route)[0])
            out += [dict(pathway_id=f"GPE:{code}:{route}:{e}:{d}", from_stop_id=a, to_stop_id=b, pathway_mode="1",
                         is_bidirectional="0", length=f"{m:.2f}", traversal_time=str(secs))
                    for a, b, d in ((e, g, "in"), (g, e, "out"))]
    return out


def _same_day(src: Path, out: Path) -> None:
    """A feed built from ``src`` has its day (network.day_file), where ``src`` records one."""
    from .network import day_file

    if day_file(src).exists():
        day_file(out).write_text(day_file(src).read_text())
    else:
        day_file(out).unlink(missing_ok=True)


def _copy(src, dst, drop: set[str], rows: list[dict], name: str) -> None:
    """A feed's file from one zip to another, line by line (stop_times.txt is a gigabyte), without the rows of the trips
    ``drop`` and with ``rows`` added in the file's own column order."""
    first = src.readline()
    header = next(csv.reader([first.decode("utf-8-sig")]))
    missing = {k for row in rows for k in row} - set(header)
    if missing:
        raise ValueError(f"{name} has no column(s) {sorted(missing)}")
    dst.write(first.removeprefix(b"\xef\xbb\xbf") if rows else first)
    ids, taken, end = {t.encode() for t in drop}, 0, b"\n"
    col = header.index("trip_id") if drop else 0  # the ids up to this column hold no comma nor quote
    while lines := src.readlines(1 << 24):
        end = lines[-1][-1:]
        if ids:
            kept = [x for x in lines if x.split(b",", col + 1)[col].strip(b'"') not in ids]
            taken += len(lines) - len(kept)
            lines = kept
        dst.write(b"".join(lines))
    if drop and not taken:
        raise ValueError(f"none of the trips to take out is in {name}")
    if rows:
        buf = io.StringIO()
        csv.DictWriter(buf, fieldnames=header, extrasaction="ignore", lineterminator="\n").writerows(rows)
        dst.write((b"" if end == b"\n" else b"\n") + buf.getvalue().encode())


def _write_merged(out: Path, extra: dict[str, list[dict]], drop: set[str] = frozenset()) -> None:
    """Copy the IDFM feed without the trips ``drop``, appending rows (in each file's own column order) and a
    daily calendar covering the feed's dates."""
    from . import corrections

    src = corrections.corrected_feed()
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_suffix(".part")
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as zout:
        cal = pd.read_csv(zin.open("calendar.txt"), dtype=str)
        cdates = pd.read_csv(zin.open("calendar_dates.txt"), dtype=str)
        dates = pd.concat([cal.start_date, cal.end_date, cdates.date])
        extra = extra | {"calendar": [dict(service_id="GPE:daily", monday="1", tuesday="1", wednesday="1",
                                           thursday="1", friday="1", saturday="1", sunday="1",
                                           start_date=dates.min(), end_date=dates.max())]}
        for info in zin.infolist():
            name = info.filename.removesuffix(".txt")
            with zin.open(info) as src_file, zout.open(info.filename, "w", force_zip64=True) as dst_file:
                _copy(src_file, dst_file, drop if name in ("trips", "stop_times") else set(), extra.get(name, []), info.filename)
    part.rename(out)
