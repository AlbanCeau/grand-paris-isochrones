"""One page per station (/stations/<slug>) and per line (/lignes/<slug>): the metro, RER, Transilien, the Câble C1 and the Grand
Paris Express (2031 network), with what the model knows of getting in and out of each station.

    uv run idf-transit station-access    # the data (DATA, ~2 min: one pass over the timetable)
    uv run idf-transit live              # serves the pages at /stations/ and /lignes/ (read from DATA)

A station is a station complex: the stop points of the lines above whose stop areas share an entrance (IDFM's
pathways: an entrance leading to platforms of two stop areas joins them, Châtelet and Châtelet - Les Halles). A
Grand Paris Express station joins the complex it has its shortest transfer to (the scenario's transfers.txt), else
stands alone.

What a page shows, all from the model's own inputs:
- the platforms (stop points: a metro station has one per direction, an RER station one for both) and their depth
  (depth.py: the depth tables, with each value's kind of source);
- the entrances and, for each, the modelled time to each platform: the corrected feed's pathway (corrections.py),
  that is IDFM's pathway time (the horizontal part) + 4 s per metre of depth (the vertical part, depth.py's
  access rule). An entrance the project added (corrections/entrances.csv) or placed at the platform for want of
  one (CORR:E:...) is marked as such. Grand Paris Express: one access per station, the scenario's (scenarios.py:
  the median line 14 extension pathway + the vertical part);
- the transfers between its lines: the corrected feed's times (transfers.txt), each with its source: the change rule,
  what holds in its place, or the way out and back in with its exit and entrance (street_changes.IN_STATION, from the
  feed after v9). The model takes them as they are, the Grand Paris Express's published times too, but on a feed
  without those marks and for the times the scenario assumes the walk along the streets when it is longer.
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
import zipfile
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

from .config import PROCESSED, SOURCES

log = logging.getLogger(__name__)

DATA = PROCESSED / "station_access.json"
DEPTHS = Path(__file__).resolve().parents[2] / "results" / "depth" / "platforms.csv"
NEAR_M = 300  # a GPE station without a transfer in the scenario joins the complex with a platform this close
RER = {"A", "B", "C", "D", "E"}
TRANSILIEN = {"H", "J", "K", "L", "N", "P", "R", "U", "V"}


def slug(name: str) -> str:
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def _read(zf: zipfile.ZipFile, name: str, **kw) -> pd.DataFrame:
    return pd.read_csv(zf.open(name), dtype=str, keep_default_na=False, **kw)


def _mode(route_type: str, name: str) -> str | None:
    if route_type == "1":
        return "metro"
    if route_type == "2" and name in RER:
        return "rer"
    if route_type == "2" and name in TRANSILIEN:
        return "transilien"
    if route_type == "6" and name == "C1":
        return "cable"
    if route_type == "0":  # trams and the airport VALs, as other rail stops (the user, 2026-12-21)
        return "tram"
    return None


def _patterns(feed: Path, routes: pd.DataFrame) -> pd.DataFrame:
    """line, direction, stops ("|"-joined stop ids, in order), trips: the distinct stop sequences of the lines'
    trips (one pass over stop_times.txt, cached by the feed's name and date)."""
    cache = PROCESSED / "station_access" / f"patterns-{feed.stem}-{int(feed.stat().st_mtime)}-tt.parquet"  # t: Transilien in
    if cache.exists():
        return pd.read_parquet(cache)
    with zipfile.ZipFile(feed) as zf:
        tr = _read(zf, "trips.txt", usecols=["trip_id", "route_id", "direction_id"]).merge(routes[["route_id", "line"]])
        want = set(tr.trip_id)
        parts = []
        for ch in pd.read_csv(zf.open("stop_times.txt"), dtype=str, usecols=["trip_id", "stop_id", "stop_sequence"],
                              chunksize=3_000_000):
            parts.append(ch[ch.trip_id.isin(want)])
    st = pd.concat(parts)
    st["seq"] = st.stop_sequence.astype(int)
    seqs = st.sort_values(["trip_id", "seq"]).groupby("trip_id", sort=False).stop_id.agg("|".join)
    p = (tr.set_index("trip_id").assign(stops=seqs).dropna(subset=["stops"])
         .groupby(["line", "direction_id", "stops"]).size().rename("trips").reset_index()
         .rename(columns={"direction_id": "direction"}))
    cache.parent.mkdir(parents=True, exist_ok=True)
    p.to_parquet(cache)
    return p


class _Union:
    def __init__(self):
        self.up: dict[str, str] = {}

    def find(self, x: str) -> str:
        self.up.setdefault(x, x)
        while self.up[x] != x:
            self.up[x] = self.up[self.up[x]]
            x = self.up[x]
        return x

    def join(self, a: str, b: str) -> None:
        self.up[self.find(a)] = self.find(b)


def _order(patterns: list[tuple[list[str], int]]) -> list[dict]:
    """A line's stations in order: the trunk (its longest pattern), then each branch (the stations other patterns
    add, in their order), named after its far end. ``patterns``: (station keys, trips), one direction."""
    pats = sorted(patterns, key=lambda p: (-len(p[0]), -p[1]))
    trunk = pats[0][0]
    seen, out = set(trunk), [{"branch": None, "stations": list(trunk)}]
    for seq, _ in pats[1:]:
        new = [s for s in seq if s not in seen]
        if new:
            seen.update(new)
            # where the branch leaves the stations already listed (the last one before its first new station)
            i = seq.index(new[0])
            at = next((seq[j] for j in range(i - 1, -1, -1) if seq[j] not in new), None)
            out.append({"branch": new[-1] if seq.index(new[-1]) > i else new[0], "from": at, "stations": new})
    return out


def _depth_refs() -> tuple[pd.DataFrame, dict, dict]:
    """(station_depths, (line, key) -> {"url", "wiki"}, GPE (line, key) -> url): the documents behind each depth,
    from the depth tables (results/depth/: documents.csv lists every file and its URL)."""
    from .depth import TABLES, key, station_depths

    docs = pd.read_csv(TABLES / "documents.csv", dtype=str)
    url_of = {Path(x).name: u for x, u in zip(docs.path, docs.url) if isinstance(u, str) and u.startswith("http")}
    refs: dict[tuple[str, str], dict] = {}
    for f in sorted(TABLES.glob("line_*.csv")):
        line = f.stem.split("_", 1)[1]
        for r in pd.read_csv(f, dtype=str).itertuples():
            refs[(line, key(r.station))] = {"drawing": url_of.get(str(r.drawing)),
                                            "wiki": r.wikipedia_oldid if isinstance(r.wikipedia_oldid, str) else None}
    for r in pd.read_csv(TABLES / "guillaumes_3d.csv", dtype=str).itertuples():
        for st in r.stations.split(" / "):
            refs.setdefault((r.line, key(st)), {})["model"] = url_of.get(f"{r.model}.gltf")
    for r in pd.read_csv(TABLES / "rer_values.csv", dtype=str).itertuples():
        for line in r.lines.split("/"):
            refs.setdefault((line, key(r.station)), {})["doc"] = r.url if isinstance(r.url, str) else None
    g = pd.read_csv(TABLES / "gpe.csv", dtype=str)
    gpe = {(ln.split("/")[0], key(st)): u for ln, st, u in zip(g.line, g.station, g.url) if isinstance(u, str)}
    return station_depths(), refs, gpe


def _marked(r) -> dict:
    """What the corrected feed says of a change inside a station (street_changes.IN_STATION): its
    source on the page and, out and back in, its exit, its entrance and the time without going out ("own"). Nothing
    on a feed without the marks, nor for the other changes."""
    how = getattr(r, "in_station", "")
    if not how:
        return {}
    if r.exit_id:
        return {"src": "out_in", "own": int(r.station_s), "exit": r.exit_id, "entrance": r.entrance_id}
    return {"src": {"rule": "rule", "declared": "idfm", "surface": "street"}[how]}


def wheelchair_marks() -> tuple[set[str], set[str]]:
    """What is published of wheelchairs: the stop points Île-de-France Mobilités or RATP's station guides mark accessible, and
    the lines whose every trip is marked not to be (the T14). Not the metro's trips: all but line 14's are marked so, stations
    decide there, as in step_free.py. The step-free network also takes every tram stop as accessible, the pages don't: 14
    platforms are marked not to be (CDGVAL, four on the T14)."""
    from .network import feed_file
    from .scenarios import build_feed

    with zipfile.ZipFile(build_feed("current-stepfree")) as zf:  # its stops.txt has the guides' marks (filter_feed)
        st = _read(zf, "stops.txt").set_index("stop_id")
    mark = st.wheelchair_boarding.replace("", "0")
    mark = mark.where(mark != "0", st.parent_station.map(mark))  # none of its own: its station's
    with zipfile.ZipFile(feed_file("current")) as zf:
        routes = _read(zf, "routes.txt").set_index("route_id")
        trips = _read(zf, "trips.txt")
    routes = routes[~routes.route_type.isin(["1", "3"])]
    line = trips.route_id.map(routes.route_short_name)
    no = (trips.wheelchair_accessible == "2").groupby(line).all()
    return set(mark.index[mark == "1"]), set(no.index[no])


def mark_wheelchair(stations: list[dict]) -> None:
    """Each platform's "wheelchair": its lines one can take there in a wheelchair (wheelchair_marks). Every Grand Paris
    Express platform, as in step_free.py."""
    ok, off = wheelchair_marks()
    for s in stations:
        for p in s["platforms"]:
            p["wheelchair"] = [x for x in p["lines"] if p["id"] in ok and x not in off]
        for p in (s["gpe"] or {}).get("platforms", []):
            p["wheelchair"] = list(p["lines"])


def compute() -> Path:
    """The stations and lines (DATA)."""
    from . import corrections, new_stops, scenarios
    from .corrections import _m
    from .depth import access_depths, gpe_depth, gpe_lift, gpe_lift_url, gpe_vertical_s, h_gpe_s, vertical_s
    from .station_platforms import SPLIT_TAG, generated

    feed = corrections.corrected_feed()
    with zipfile.ZipFile(feed) as zf:
        stops = _read(zf, "stops.txt")
        pathways = _read(zf, "pathways.txt")
        transfers = _read(zf, "transfers.txt")
        routes = _read(zf, "routes.txt")
    routes["mode"] = [_mode(t, n) for t, n in zip(routes.route_type, routes.route_short_name)]
    routes = routes[routes["mode"].notna()].assign(line=lambda d: d.route_short_name)
    pats = _patterns(feed, routes)
    pos = stops.set_index("stop_id")
    line_info = {r.line: {"mode": r.mode, "colour": "#" + (r.route_color or "666666"),
                          "text": "#" + (r.route_text_color or "FFFFFF")}
                 for r in routes.drop_duplicates("line").itertuples()}

    # the stop points of the lines, and the lines at each (a stop point can serve several: RER B and D)
    sp_lines: dict[str, set] = defaultdict(set)
    for r in pats.itertuples():
        for s in r.stops.split("|"):
            sp_lines[s].add(r.line)
    points = set(sp_lines)

    # the termini each stop point's trips run to (its platform's direction), from the trips through it
    toward: dict[str, Counter] = defaultdict(Counter)
    for r in pats.itertuples():
        seq = r.stops.split("|")
        for s in seq[:-1]:
            toward[s][seq[-1]] += r.trips

    # complexes: a stop point with its stop area, stop areas joined by a shared entrance
    u = _Union()
    for s in points:
        u.join(s, "A:" + (pos.at[s, "parent_station"] or s))
    pw = pathways[pathways.to_stop_id.isin(points) | pathways.from_stop_id.isin(points)]
    kind = pos.location_type
    ent_of = np.where(pw.from_stop_id.map(kind) == "2", pw.from_stop_id, pw.to_stop_id)
    sp_of = np.where(pw.from_stop_id.map(kind) == "2", pw.to_stop_id, pw.from_stop_id)
    for e, s in zip(ent_of, sp_of):
        if s in points and kind.get(e) == "2":
            u.join("E:" + e, s)

    # depths, and the vertical part of each pathway (the access rule)
    split = corrections.split_feed(SOURCES["gtfs"].path)  # IDFM's feed with a stop per line on its own track (SP1)
    dep = access_depths(split).set_index("stop_id")
    gen = generated(split)
    from .depth import key as dkey
    sdep, drefs, gpe_urls = _depth_refs()
    sdep = sdep.set_index(["line", "key"])

    def parts(lines, name):  # each line's depth and its source, with the documents' links
        out = []
        for x in lines:
            k = (x, dkey(name))
            if k in sdep.index:
                r = sdep.loc[k]
                out.append({"line": x, "depth": float(r.depth_m), "source": r.source, **drefs.get(k, {})})
        return out
    vert = {s: vertical_s(d) for s, d in dep.depth_m.items()}
    prev = _prev_times()

    # entrance -> platform times (in: entrance to platform, out: platform to entrance)
    times: dict[tuple[str, str], dict] = {}
    for r, e, s in zip(pw.itertuples(), ent_of, sp_of):
        if s not in points or kind.get(e) != "2":
            continue
        t = int(round(float(r.traversal_time or 0)))
        d = times.setdefault((e, s), {"in": None, "out": None, "m": float(r.length or 0) or None,
                                      # timed by the project (corrections/entrances.csv, IDFM's rule), not by IDFM
                                      "calc": r.pathway_id.startswith("CORR:") and not r.pathway_id.startswith("CORR:CORR:E:")})
        if r.from_stop_id == e or r.is_bidirectional == "1":
            d["in"] = t if d["in"] is None else min(d["in"], t)
        if r.to_stop_id == e or r.is_bidirectional == "1":
            d["out"] = t if d["out"] is None else min(d["out"], t)

    comp: dict[str, list[str]] = defaultdict(list)
    for s in points:
        comp[u.find(s)].append(s)

    def sp_name(s):
        return pos.at[s, "stop_name"]

    stations, station_of = [], {}
    for root, sps in comp.items():
        lines = sorted({x for s in sps for x in sp_lines[s]}, key=_line_key)
        served: dict[str, set] = defaultdict(set)  # each name's weight: the lines its stop points serve
        for s in sps:
            served[sp_name(s)] |= sp_lines[s]
        names = {n: len(ls) for n, ls in served.items()}
        ordered = [n for n, _ in sorted(names.items(), key=lambda kv: (-kv[1], kv[0]))]
        inside = {o: {n for n in ordered if n != o and _key(n) in _key(o)} for o in ordered}
        gone = {n for o, ns in inside.items() if len(ns) >= 2 for n in ns}  # "Châtelet - Les Halles" names both
        kept = []
        for n in ordered:  # a name inside another as served goes ("Javel" in "Javel - André Citroën"), not "Saint-Lazare"
            if n in gone or any(_key(k) == _key(n) for k in kept):
                continue
            if any(_key(n) in _key(o) and _key(n) != _key(o) and names[o] >= names[n] for o in ordered):
                continue
            kept.append(n)
        name = " / ".join(kept)
        ents = sorted({e for (e, s) in times if s in sps})
        plat = []
        for s in sorted(sps, key=lambda s: (_line_key(sorted(sp_lines[s], key=_line_key)[0]), s)):
            ends = [sp_name(t) for t, _ in toward[s].most_common() if t not in sps][:3]
            plat.append({"id": s, "name": sp_name(s), "lines": sorted(sp_lines[s], key=_line_key),
                         "lat": float(pos.at[s, "stop_lat"]), "lon": float(pos.at[s, "stop_lon"]),
                         "toward": list(dict.fromkeys(ends)),
                         "depth": float(dep.depth_m[s]) if s in dep.index else None,
                         "depth_source": dep.source[s] if s in dep.index else None,
                         "depth_parts": parts(sorted(sp_lines[s], key=_line_key), sp_name(s)),
                         "gen": gen[s]["line"] if s in gen else None, "gen_m": gen[s]["length"] if s in gen else None,
                         "osm": gen[s].get("osm") if s in gen else None,  # OSM's mapped platforms (special case)
                         "split": SPLIT_TAG in s})
        entrances = []
        for e in ents:
            row = {"id": e, "name": pos.at[e, "stop_name"], "code": pos.at[e, "stop_code"],
                   "lat": float(pos.at[e, "stop_lat"]), "lon": float(pos.at[e, "stop_lon"]),
                   "kind": "platform" if e.startswith("CORR:E:") else "idfm", "to": {}}
            for p in plat:
                t = times.get((e, p["id"]))
                if t:
                    row["to"][p["id"]] = {"in": t["in"], "out": t["out"], "v": vert.get(p["id"], 0), "m": t["m"],
                                          "calc": t["calc"], "prev": prev.get((e, p["id"]))}
            entrances.append(row)
        st = {"id": root, "name": name, "slug": slug(name), "lines": lines, "platforms": plat,
              "entrances": entrances, "lat": float(np.mean([p["lat"] for p in plat])),
              "lon": float(np.mean([p["lon"] for p in plat])), "transfers": [], "gpe": None}
        stations.append(st)
        for s in sps:
            station_of[s] = st

    # the entrances the project added (corrections/entrances.csv): their pathways' ids start with CORR:
    corr = pathways.pathway_id.str.startswith("CORR:") & ~pathways.from_stop_id.str.startswith("CORR:E:")
    added = set(pathways[corr].from_stop_id) - set(pathways[~corr].from_stop_id) - set(pathways[~corr].to_stop_id)
    for st in stations:
        for e in st["entrances"]:
            if e["kind"] == "idfm" and e["id"] in added:
                e["kind"] = "added"

    # transfers between the lines' stop points: the project's rule between generated platforms (corrections.py),
    # else IDFM's declared minimum times; IDFM's own kept for the review pages' comparison
    with zipfile.ZipFile(SOURCES["gtfs"].path) as zf:
        t0 = _read(zf, "transfers.txt")
    idfm_tr = {(a, b): int(float(x)) for a, b, x in zip(t0.from_stop_id, t0.to_stop_id, t0.min_transfer_time)}
    st_tab = pd.read_csv(corrections.TABLES / "surface_transfers.csv", dtype=str)
    surface = set()  # (station name, lines one side, lines the other), both ways: corrections/surface_transfers.csv
    for r in st_tab.itertuples():
        surface |= {(r.station, frozenset({r.from_line}), frozenset({r.to_line})),
                    (r.station, frozenset({r.to_line}), frozenset({r.from_line}))}
    t = transfers[transfers.from_stop_id.isin(points) & transfers.to_stop_id.isin(points)
                  & (transfers.from_stop_id != transfers.to_stop_id)]
    for r in t.itertuples():
        a, b = station_of[r.from_stop_id], station_of[r.to_stop_id]
        la, lb = sp_lines[r.from_stop_id], sp_lines[r.to_stop_id]
        if la == lb:
            continue
        ruled = r.from_stop_id in gen and r.to_stop_id in gen
        street = (sp_name(r.from_stop_id), frozenset(la), frozenset(lb)) in surface
        a["transfers"].append({"from": r.from_stop_id, "to": r.to_stop_id, "s": int(float(r.min_transfer_time)),
                               "other": None if b is a else b["slug"],
                               "src": "street" if street else "streets" if b is not a else "rule" if ruled else "idfm",
                               "idfm": idfm_tr.get((r.from_stop_id.split(SPLIT_TAG)[0], r.to_stop_id.split(SPLIT_TAG)[0]))}
                              | _marked(r))

    # the Grand Paris Express (2031): its stations, joined to the complex of their shortest transfer
    gfeed = scenarios.build_feed("gpe2031")  # built if missing: no network needed
    with zipfile.ZipFile(gfeed) as zf:
        gstops = _read(zf, "stops.txt")
        groutes = _read(zf, "routes.txt")
        gtrans = _read(zf, "transfers.txt")
        gpw = _read(zf, "pathways.txt")
    opened = {f"GPE:{x.code}": x for x in scenarios.stops_opened("gpe2031")}  # existing lines that open a stop there (new_stops)
    gstops = gstops[gstops.stop_id.str.startswith("GPE:")].set_index("stop_id")
    groutes = groutes[groutes.route_id.str.startswith("GPE:")]
    for r in groutes.drop_duplicates("route_short_name").itertuples():
        line_info[r.route_short_name] = {"mode": "metro", "colour": "#" + r.route_color,
                                         "text": "#" + (r.route_text_color or "FFFFFF"), "gpe": True}
    opens = _gpe_opening()
    sgp = scenarios.sgp_transfers().dropna()
    sgp_s = {(c, int(x)) for c, x in zip(sgp.code, sgp.seconds)}  # a time in SGP's table at that station: theirs
    gtrans = gtrans[gtrans.from_stop_id.str.startswith("GPE:") & gtrans.to_stop_id.isin([*points, *(x.stop_id for x in opened.values())])]
    gin = gpw[gpw.pathway_id.str.endswith(":in") & gpw.from_stop_id.str.startswith("GPE:")]
    main = gin[gin.from_stop_id.str.endswith(":E") & gin.to_stop_id.str.startswith("GPE:")]
    idfm_in = gpw[gpw.pathway_id.str.endswith(":in") & gpw.pathway_id.str.startswith("GPE:")
                  & gpw.from_stop_id.str.startswith("IDFM:")]
    access = {r.to_stop_id: int(float(r.traversal_time)) for r in main.itertuples()}
    back = {(r.to_stop_id, r.from_stop_id): int(float(r.traversal_time))  # (entrance, platform) -> the way out
            for r in gpw[gpw.pathway_id.str.endswith(":out") & gpw.pathway_id.str.startswith("GPE:")].itertuples()}
    # entrances beyond the one at the station, and a GPE entrance leading to an existing line's platform
    # (corrections/gpe_extra_entrances.csv, gpe_entrances.csv): station id -> rows, each with its source
    ROOTC = Path(__file__).resolve().parents[2] / "corrections"
    xsrc = pd.read_csv(ROOTC / "gpe_extra_entrances.csv", dtype=str)
    lsrc = pd.read_csv(ROOTC / "gpe_entrances.csv", dtype=str).set_index(["station_code", "stop_id"])
    links: dict[str, list] = defaultdict(list)
    for r in gin.drop(main.index).itertuples():
        sid_, ent = r.from_stop_id.rsplit(":", 1)[0], r.from_stop_id
        code = sid_.split(":")[1]
        row = {"from": ent, "to": r.to_stop_id, "s": int(float(r.traversal_time)), "m": float(r.length or 0) or None,
               "out": back.get((ent, r.to_stop_id))}
        if ent.endswith(":E"):  # to an existing line
            src = lsrc.loc[(code, r.to_stop_id)] if (code, r.to_stop_id) in lsrc.index else None
            row |= {"kind": "line", "url": None if src is None else src.url}
        else:
            k = int(ent.rsplit(":E", 1)[1]) - 2
            xs = xsrc[xsrc.station_code == code].reset_index(drop=True)
            x = xs.iloc[k]
            row |= {"kind": "entrance", "name": x["name"], "lat": float(x.lat), "lon": float(x.lon), "url": x.url}
        links[sid_].append(row)
    h = int(round(h_gpe_s()))
    gpe_order: dict[str, list] = defaultdict(list)
    for sec in scenarios.sections_for("gpe2031"):
        gpe_order[sec.line].append(([f"GPE:{c}" for c in sec.stations], 1))
    for sid, row in gstops[gstops.location_type == "1"].iterrows():
        plats = gstops[(gstops.parent_station == sid) & (gstops.location_type == "0")]
        by_line: dict[str, list] = defaultdict(list)
        for pid in plats.index:
            by_line[re.match(r"\d+", pid.split(":")[2])[0]].append(pid)
        gplat = []
        for line, pids in sorted(by_line.items(), key=lambda kv: int(kv[0])):
            d, src = gpe_depth(row.stop_name, pids[0].split(":")[2])
            gplat.append({"id": pids[0], "ids": pids, "name": row.stop_name, "lines": [line],
                          "lat": float(row.stop_lat), "lon": float(row.stop_lon), "toward": [],
                          "depth": d, "depth_source": src, "access": access.get(pids[0]),
                          "access_out": back.get((f"{sid}:E", pids[0])), "h": h,
                          "depth_parts": [{"line": line, "depth": d, "source": src,
                                           "doc": gpe_urls.get((line, dkey(row.stop_name)))}],
                          "v": gpe_vertical_s(row.stop_name, d), "opens": opens.get(sid, {}).get(line)})
        if new := opened.get(sid):
            q = new_stops.platform(new, float(row.stop_lat), float(row.stop_lon))
            gplat.append({"id": new.stop_id, "ids": [new.stop_id], "name": row.stop_name, "lines": list(new.lines), "lat": q["lat"], "lon": q["lon"],
                          "toward": [], "depth": q["depth"], "depth_source": "rule: one flight", "gen": q["line"], "gen_m": q["length"],
                          "opens": "gpe2031"})
        tr = gtrans[gtrans.from_stop_id.isin(plats.index)]
        best = tr.assign(s=tr.min_transfer_time.astype(float)).sort_values("s")
        there = [station_of[x] for x in best.to_stop_id if x in station_of]  # not a stop that opens with the station
        host, near_m = (there[0] if there else None), None
        if host is None:  # no transfer in the scenario (the model walks the streets): the nearest complex, if close
            lat, lon = float(row.stop_lat), float(row.stop_lon)
            d, near = min(((_m(lat, lon, p["lat"], p["lon"]), stn) for stn in stations if stn["platforms"]
                           for p in stn["platforms"]), key=lambda x: x[0])
            if d <= NEAR_M:
                host, near_m = near, round(d)
        line_of = {pid: p["id"] for p in gplat for pid in p["ids"]}
        from_idfm: dict[str, dict] = defaultdict(dict)  # IDFM entrance -> GPE platform -> time (scenarios.py)
        for r in idfm_in[idfm_in.to_stop_id.isin(line_of)].itertuples():
            from_idfm[r.from_stop_id][line_of[r.to_stop_id]] = {"s": int(float(r.traversal_time)), "m": float(r.length or 0) or None,
                                                                "out": back.get((r.from_stop_id, r.to_stop_id))}
        best = best.assign(from_stop_id=best.from_stop_id.map(line_of))
        lift = gpe_lift(row.stop_name)
        g = {"id": sid, "name": row.stop_name, "platforms": gplat, "near_m": near_m, "links": links.get(sid, []),
             "from_idfm": dict(from_idfm),
             "lift": {"shaft_m": lift[0], "s": lift[1], "url": gpe_lift_url(row.stop_name)} if lift else None,
             "transfers": [{"from": r.from_stop_id, "to": r.to_stop_id, "s": int(float(r.min_transfer_time)),
                            "other": None if station_of.get(r.to_stop_id, host) is host else station_of[r.to_stop_id]["slug"],
                            "src": "gpe" if r.in_station == "rule" else "sgp" if (sid.split(":")[1], int(float(r.min_transfer_time))) in sgp_s else "project"}
                           for r in best.drop_duplicates(["from_stop_id", "to_stop_id"]).itertuples()]}
        if host is None:
            host = {"id": sid, "name": row.stop_name, "slug": slug(row.stop_name), "lines": [], "platforms": [],
                    "entrances": [], "lat": float(row.stop_lat), "lon": float(row.stop_lon), "transfers": [], "gpe": None}
            stations.append(host)
        host["gpe"] = g
        host["lines"] = host["lines"] + [x for x in dict.fromkeys(x for p in gplat for x in p["lines"]) if x not in host["lines"]]
        for pid in [*plats.index, *([new.stop_id] if new else [])]:
            station_of[pid] = host

    # slugs unique (two complexes of the same name: Saint-Ouen's...), stations sorted by name
    seen = Counter(s["slug"] for s in stations)
    for s in stations:
        if seen[s["slug"]] > 1:
            s["slug"] = f"{s['slug']}-{slug(s['lines'][0])}"
    for st in stations:  # transfer targets by their final slug
        for t in st["transfers"] + (st["gpe"]["transfers"] if st["gpe"] else []):
            if t["other"] is not None:
                t["other"] = station_of[t["to"]]["slug"]
    stations.sort(key=lambda s: slug(s["name"]))
    mark_wheelchair(stations)

    # the lines: their stations in order (direction 0's patterns; the GPE: the scenario's sections)
    lines = {}
    for line, g in pats.groupby("line"):
        d0 = g[g.direction == g.direction.min()]
        seqs = []
        for r in d0.itertuples():
            keys = list(dict.fromkeys(station_of[s]["slug"] for s in r.stops.split("|")))
            seqs.append((keys, r.trips))
        lines[line] = {**line_info[line], "segments": _order(seqs)}
    for line, seqs in gpe_order.items():
        seqs = [([station_of[gstops.index[(gstops.parent_station == s) & (gstops.location_type == "0")][0]]["slug"] for s in seq], n) for seq, n in seqs]
        lines[line] = {**line_info[line], "segments": _order([(list(dict.fromkeys(s)), n) for s, n in seqs])}

    DATA.write_text(json.dumps({"feed": feed.name, "gpe_feed": gfeed.name, "h_gpe_s": h,
                                "in_station": "in_station" in transfers,  # the model takes the changes' times as they are
                                "lines": lines, "stations": stations}, ensure_ascii=False))
    write_depths(stations)
    log.info("✓ %s: %d stations, %d lines", DATA, len(stations), len(lines))
    return DATA


def write_depths(stations: list[dict], path: Path = DEPTHS) -> int:
    """The depth the model takes for every platform, in the repository (results/depth/platforms.csv): the existing lines', then the
    Grand Paris Express's of 2031. Metres below the street, negative above it. How many rows."""
    rows = [(s["name"], " ".join(p["lines"]), net, p["id"], f"{p['depth']:g}", p["depth_source"])
            for s in stations for net, ps in (("current", s["platforms"]), ("gpe2031", (s["gpe"] or {}).get("platforms", [])))
            for p in ps if p["depth"] is not None]
    rows.sort(key=lambda r: (r[2], _line_key(r[1].split()[0]), slug(r[0]), r[3]))
    pd.DataFrame(rows, columns=["station", "lines", "network", "stop_id", "depth_m", "source"]).to_csv(path, index=False)
    return len(rows)


def _key(name: str) -> str:
    return " " + slug(name).replace("-", " ") + " "


def _line_key(x: str):
    m = re.match(r"(\d+)(\D*)", x)
    if x in RER:
        return (1, x, "")
    if x in TRANSILIEN:
        return (1.5, x, "")
    if t := re.match(r"T(\d+)(\D*)$", x):
        return (1.8, f"{int(t[1]):03d}", t[2])
    if m:
        return (0 if int(m[1]) <= 14 else 3, f"{int(m[1]):03d}", m[2])
    return (2, x, "")


LEAFLET_KIND = {"plaquette": "plaquette", "fascicule": "fascicule de la gare", "document": "document"}


@lru_cache(maxsize=1)
def _gpe_leaflets() -> dict[str, list[tuple[str, str]]]:
    """GPE station code -> its SGP documents (kind, url), read for their entrances (results/access/gpe_leaflets.csv)."""
    f = Path(__file__).resolve().parents[2] / "results" / "access" / "gpe_leaflets.csv"
    out: dict[str, list] = defaultdict(list)
    if f.exists():
        for r in pd.read_csv(f, dtype=str).dropna(subset=["url"]).itertuples():
            out[r.code].append((r.kind, r.url))
    return dict(out)


def _gpe_opening() -> dict[str, dict[str, str]]:
    """GPE station id -> line -> the network it opens with (gpe2027, gpe2029, gpe2031), from the GPE pages' data."""
    from .station_pages import FIGURES

    if not FIGURES.exists():
        return {}
    return {s["id"]: s.get("line_opens", {}) for s in json.loads(FIGURES.read_text())["stations"]}


# ---------- the pages ----------

ST, LN = "stations", "lignes"  # their folders: /stations/<slug>, /lignes/<slug>
OPENS = {"gpe2027": "fin 2027", "gpe2029": "fin 2029", "gpe2031": "2031"}
MODE_NAME = {"metro": "Métro", "rer": "RER", "transilien": "Transilien", "cable": "Câble", "tram": "Tramway"}


def line_slug(line: str, info: dict) -> str:
    return ({"rer": "rer-", "transilien": "transilien-", "cable": "cable-", "tram": "tram-"}.get(info["mode"], "metro-")
            + line.lower().replace(" ", "-"))


def line_title(line: str, info: dict) -> str:
    return {"rer": f"RER {line}", "transilien": f"Transilien {line}", "cable": f"Câble {line}",
            "tram": line if line in ("ORLYVAL", "CDG VAL") else f"Tramway {line}"}.get(info["mode"], f"Ligne {line}")


def _mmss(s) -> str:
    if s is None:
        return "—"
    s = int(round(s))
    return f"{s // 60}:{s % 60:02d}"


def _m(d: float) -> str:
    """A length in metres, French style, no sign: 5 m, 7,5 m."""
    return f"{abs(d):.1f}".replace(".", ",").removesuffix(",0") + " m"


def _depth(d, src: str | None = None) -> str:
    """A platform's height to the street, signed (the user, 2026-12-21: « hauteur », not « profondeur », which is
    ambiguous between viaducts and tunnels or trenches): −21 m under the street, +7 m above it, 0 m at street level.
    depth.py's depths count down (negative above the street). ± where the rule doesn't know the side (one flight)."""
    if d is None:
        return "—"
    if src == "rule: one flight":
        return "± " + _m(d)
    return ("−" if d > 0 else "+" if d < 0 else "") + _m(d)


def _a(url: str | None, text: str) -> str:
    return f'<a href="{url}">{text}</a>' if url else text


def _ratp_suffix(p: str) -> tuple[str, str | None]:
    """(the label without depth.bracketed's suffix, that suffix in words): a depth held to the class of RATP's station
    guide, or set by its « équivalent à N étages »."""
    if m := re.match(r"(.+), held to (\S+) m by the (\w+) class of the RATP station guide (\S+) p\. (\d+)$", p):
        cls = {"shallow": "peu profonde", "medium": "moyenne", "deep": "profonde"}.get(m[3], m[3])
        return m[1], (f"ramenée à {_depth(float(m[2]))} par la classe « {cls} » du "
                      f"{_a(m[4] + '#page=' + m[5], 'livret de la RATP (page ' + m[5] + ')')}")
    if m := re.match(r"(.+), (\S+) m: (\d+) floors x (\S+) m in the RATP station guide (\S+) p\. (\d+)$", p):
        return m[1], (f"{_depth(float(m[2]))} : « équivalent à {m[3]} étages » dans le "
                      f"{_a(m[5] + '#page=' + m[6], 'livret de la RATP (page ' + m[6] + ')')}, "
                      f"{m[4].replace('.', ',')} m par étage")
    return p, None


def _one_source(p: str, ref: dict) -> tuple[str, bool]:
    """(« donnée : ... » or « estimation : ... », with links; an estimation?) of one depth.py source label."""
    import html

    from .depth import M_PER_FLIGHT
    from .station_platforms import BRIDGE_M, FLIGHT_M

    p = p.removeprefix("gpe.csv: ")
    base, ratp = _ratp_suffix(p)
    if ratp:
        return f"{_one_source(base, ref)[0]} · {ratp}", True
    if m := re.match(r"viaduct, lines 2 and 6: (\S+) m", p):
        return (f"estimation : viaduc des lignes 2 et 6, quai à {m[1].replace('.', ',')} m au-dessus de la rue "
                "(dessous du tablier à 5 à 5,5 m d'après les gabarits signalés, Street View), règle du projet"), True
    wiki = (f' · Wikipédia (<a href="https://fr.wikipedia.org/w/index.php?oldid={ref["wiki"]}">révision '
            f'{ref["wiki"]}</a>)') if ref.get("wiki") else ""
    if m := re.match(r"document: wikipedia (.+)", p):
        return "donnée : Wikipédia (" + ", ".join(
            f'<a href="https://fr.wikipedia.org/w/index.php?oldid={r}">révision {r}</a>' for r in m[1].split(",")) + ")", False
    if p.startswith("document: "):
        return "donnée : " + _doc(p[10:]), False
    if p == "wikipedia":
        rev = re.search(r"oldid=(\d+)", ref.get("doc") or "")
        return "donnée : Wikipédia" + (f" ({_a(ref['doc'], 'révision ' + rev[1])})" if rev else ""), False
    if p.startswith("sgp"):
        return "donnée : " + _a(ref.get("doc"), "Société des grands projets"), False
    if p.startswith("viaduct"):
        return "donnée : hauteur du viaduc (BD TOPO de l'IGN)", False
    if p.startswith("estimate"):
        if ": " in p:  # the row's own wording (results/depth/estimates.csv, shown)
            return "estimation : " + html.escape(p.split(": ", 1)[1]), True
        return "estimation : à partir de faits publiés (results/depth/estimates.csv)", True
    if m := re.match(r"3D model (\S+), anchor (.+)", p):
        how = m[2].split(": ", 1)[-1]
        if f := re.match(r"line (\S+) flights x (\S+) m", how):
            how = f"les volées de la ligne {f[1]}, {f[2]} m chacune"
        else:
            how = _doc(how)
        return ("estimation : " + _a(ref.get("model"), "modèle 3D d'Albert Guillaumes")
                + f", hauteur calée sur {how}"), True
    if m := re.match(r"flights \((\S+) (down|up|level)\)(?: x (\S+) m)?", p):
        n = m[1]
        drawing = _a(ref.get("drawing"), "dessin d'Albert Guillaumes")
        if m[2] == "level":
            return f"donnée : au niveau de la rue, {drawing}{wiki}", False
        return (f"estimation : {n} volée{'s' if n not in ('1', '1.0') else ''} d'escaliers "
                f"{'vers le bas' if m[2] == 'down' else 'vers le haut'} sur le {drawing}, {(m[3] or str(M_PER_FLIGHT)).replace('.', ',')} m chacune{wiki}"), True
    if p == "rule: one flight":
        return ("estimation : pas de hauteur publiée, une volée d'escaliers comptée "
                f"({_m(FLIGHT_M)}), au-dessus ou au-dessous de la rue, règle du projet"), True
    if p == "rule: tram at street level":
        return ("estimation : tramway au niveau de la rue, règle du projet (une volée s'il est en tunnel dans "
                f"OpenStreetMap, {_m(BRIDGE_M)} au-dessus de la rue sur un pont)"), True
    if p == "rule: on a bridge in OpenStreetMap":
        return ("estimation : pas de hauteur publiée, voie sur un pont dans OpenStreetMap, "
                f"{_m(BRIDGE_M)} au-dessus de la rue comptés, règle du projet"), True
    if p.startswith("assumed"):
        return "estimation : supposé, une volée au-dessus de la rue", True
    if p.startswith("default"):
        return "estimation : pas de valeur publiée, médiane des gares du Grand Paris Express", True
    return html.escape(p), True


def depth_source(src: str | None, parts: list[dict] | None = None) -> tuple[str, bool]:
    """(the source in words, with links; an estimation?) of a platform's depth: line by line when lines that share
    the stop point have their own (``parts``, from compute), else from depth.py's label alone."""
    if not src:
        return "aucune valeur : pas de temps vertical", False
    if parts:
        rows = [(x, *_one_source(x["source"], x)) for x in parts]
        many = len({r[1] for r in rows}) > 1
        text = " · ".join(dict.fromkeys(
            (f"ligne {x['line']} à {_depth(x['depth'])}, " if many else "") + t for x, t, _ in rows))
        ratp = [r for x in src.split(" | ") if (r := _ratp_suffix(x)[1])]  # applied after the lines' parts
        return " · ".join([text, *dict.fromkeys(ratp)]), any(a for _, _, a in rows) or bool(ratp)
    out = [_one_source(x, {}) for x in src.split(" | ")]
    return " · ".join(dict.fromkeys(t for t, _ in out)), any(a for _, a in out)


_CACHE: dict = {}

# the caveat at the top of every station, line and index page (the user's wording, 2026-12-20)
CAVEAT = '<p class="caveat">Temps d\'accès et hauteurs approximatifs : des hypothèses du modèle, pas des références.</p>'
CAVEAT_LONG = ("<p>La disposition interne des stations du réseau d'Île-de-France est parcellaire dans les "
               "données ouvertes. Les temps d'accès et les hauteurs rapportés sur ces pages ne doivent pas être pris "
               "comme des références, mais comme des hypothèses du modèle.</p>")

# the documents results/depth/rer_values.csv cites, by their id there: (title, URL)
DOCS = {"ae_2011_83_les_halles": ("avis de l'Autorité environnementale sur le pôle des Halles (2012)",
                                  "https://www.igedd.developpement-durable.gouv.fr/IMG/pdf/008100-01_avis-delibere_ae_cle12f912.pdf"),
        "ratp_l12_dossier_presse_2022": ("dossier de presse de la RATP sur le prolongement de la ligne 12 (2022)",
                                         "https://www.drieat.ile-de-france.developpement-durable.gouv.fr/IMG/pdf/"
                                         "20220531_ratp__dp_la_ligne_12_rejoint_le_coeur_d_aubervilliers.pdf"),
        "stif_l12_depliant_2015": ("dépliant du prolongement de la ligne 12 (STIF et RATP, 2015)",
                                   "https://www.iledefrance-mobilites.fr/medias/portail-idfm/"
                                   "19e2281a-1188-4bc1-80be-a2aefef70d4a_D%C3%A9pliant-G%C3%A9n%C3%A9rique.pdf")}


def _doc(text: str) -> str:
    """A document id and locator ("ae_2011_83_les_halles p. 4") as its title, linked, and the locator."""
    d, _, loc = text.partition(" ")
    if d in DOCS:
        return _a(DOCS[d][1], DOCS[d][0]) + (f", {loc}" if loc else "")
    import html
    return html.escape(text)

# where the figures come from: published data (linked) or the project's own calculation
IDFM_GTFS = ('<a href="https://data.iledefrance-mobilites.fr/explore/dataset/offre-horaires-tc-gtfs-idfm/">'
             "horaires GTFS d'Île-de-France Mobilités</a>")
SGP_GARES = _a("https://www.data.gouv.fr/fr/datasets/r/0b4c886d-a3a6-486d-8500-477d67d710cd",
               "localisation des gares du Grand Paris Express (Société du Grand Paris, 2016)")
IDFM_ACCES = '<a href="https://data.iledefrance-mobilites.fr/explore/dataset/acces/">accès d\'Île-de-France Mobilités</a>'
SGP_TR = ('<a href="https://www.data.gouv.fr/fr/datasets/r/894a4ee0-aa00-4056-b461-a2cd3d9e98cf">temps de '
          "correspondance prévisionnels de la Société des grands projets (2015)</a>")
WALK_IN = "la marche en station (√2 fois la ligne droite, en zigzag, à la vitesse de marche de la rue, 4,8 km/h)"
def _wait() -> int:
    """config.board_wait_s: every boarding waits this long in the model (ticket #52)."""
    from .config import board_wait_s

    return board_wait_s()


def _wait_fr() -> str:
    w = _wait()
    return {10: "dix secondes", 60: "une minute"}.get(w, f"{w} secondes")


TR_SRC = {"same": "calculé : même point d'arrêt, l'attente de toute montée","street": "calculé : par la rue, règle du projet", "streets": "calculé : par la rue, sur le réseau de rues du modèle", "rule": "calculé : règle du projet", "idfm": "calculé : temps déclaré par Île-de-France Mobilités, sans sa marge",
          "out_in": "calculé : en sortant et en rentrant, plus court que sans sortir", "sgp": "donnée : Société des grands projets",
          "gpe": "calculé : règle du projet, sans demi-quai",
          "project": "supposé par le projet"}


def _cite(items: list[tuple[str, str]]) -> str:
    """The sources under a table: each figure, then « donnée : » (published, linked) or « calculé : » (how)."""
    return ('<dl class="cite">' + "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in items) + "</dl>")


def data() -> dict | None:
    """DATA, read again when it changes; None before ``compute``."""
    if not DATA.exists():
        return None
    t = DATA.stat().st_mtime
    if _CACHE.get("t") != t:
        d = json.loads(DATA.read_text())
        d["by_slug"] = {s["slug"]: s for s in d["stations"]}
        d["walks_in"] = defaultdict(list)  # station slug -> (from station, transfer): declared walks from elsewhere
        for st in d["stations"]:
            for x in st["transfers"]:
                if x["other"] and x.get("src") != "street":
                    d["walks_in"][x["other"]].append((st, x))
        d["page_of"] = {i: st["slug"] for st in d["stations"]
                        for p in st["platforms"] + ((st.get("gpe") or {}).get("platforms") or [])
                        for i in [p["id"], *p.get("ids", [])]}
        _CACHE.update(t=t, d=d)
    return _CACHE["d"]


def page_of(stop_id: str) -> str | None:
    """The page (slug) of the station a stop point belongs to; None: no page (a bus stop, a station outside)."""
    d = data()
    return d["page_of"].get(stop_id) if d else None


def _badge(line: str, info: dict, link: bool = True) -> str:
    from .station_pages import _badge as badge

    b = badge(line, "metro" if info["mode"] == "cable" else info["mode"], info["colour"], info["text"])
    return f'<a class="bl" href="/{LN}/{line_slug(line, info)}">{b}</a>' if link else b


CSS_EXTRA = """
.bl{text-decoration:none}.lines .bl{display:inline-flex}
#map{height:380px;margin:0 0 6px;border:1px solid #000}
.foot{min-height:1.4em;font-size:14px;margin:4px 0}.ln{display:inline-block;width:22px;height:0;border-top:2px solid #7a7a7a;vertical-align:middle;margin:0 5px 0 0}.ln.snap{border-top:2px dotted #000}.was{color:#888;text-decoration:line-through;font-size:.8em;margin-left:5px;font-weight:normal}.gen{display:inline-block;width:22px;height:7px;border-radius:4px;background:#888;opacity:.6;vertical-align:middle;margin:0 5px 0 0}.osmq{display:inline-block;width:22px;height:9px;border:1.5px solid #888;background:rgba(136,136,136,.35);vertical-align:middle;margin:0 5px 0 0}details.walks summary h2{display:inline}details.walks summary{cursor:pointer}.box{display:inline-block;width:18px;height:11px;border:1.5px dashed #b90845;background:rgba(185,8,69,.08);vertical-align:middle;margin:0 5px 0 0}
table.mx td,table.mx th{text-align:center}table.mx td:first-child,table.mx th:first-child{text-align:left}
td.best{font-weight:700}table.tr td:nth-child(2),table.tr th:nth-child(2){text-align:left}
td.dim{color:#777}.n{display:inline-block;min-width:20px;height:20px;line-height:20px;
border-radius:10px;background:#000;color:#fff;font-size:12px;font-weight:700;text-align:center;margin-right:6px;padding:0 3px;
box-sizing:border-box}.n.add{background:#2370cd}.n.pl{background:#888}
dl.cite{font-size:13px;color:#333;margin:4px 0 14px;display:grid;grid-template-columns:max-content 1fr;
gap:2px 10px}dl.cite dt{font-weight:700}dl.cite dd{margin:0}
.trip{border:2px solid #2370cd;padding:6px 10px;margin:0 0 8px;font-size:14px}
.ht.wh{color:#0d47a1;background:#e8f1fb}.caveat{margin:0 0 16px;font-size:14px}.key .k{margin-right:14px}
#q{font:inherit;padding:6px 8px;width:100%;box-sizing:border-box;border:1px solid #000;margin-bottom:10px}
ul.ix{list-style:none;padding:0;columns:2}ul.ix li{break-inside:avoid;margin:0 0 6px}ul.ix .l{margin-right:2px}
th a.sm{font-size:12px;font-weight:normal}td.sm{white-space:normal}td.sm .bl{margin-right:2px}td.sm .l{height:18px;min-width:18px;font-size:10px}
@media(max-width:560px){ul.ix{columns:1}#map{height:300px}}"""


def _head(title: str, desc: str, path: str, map_: bool = False) -> str:
    from .lidar_review import TAG_CSS
    from .station_pages import CSS, SITE

    import html
    e = html.escape
    lib = (f'<link rel="stylesheet" href="/{ST}/maplibre-gl.css"><script src="/{ST}/maplibre-gl.js"></script>'
           if map_ else "")
    return (f'<!DOCTYPE html>\n<html lang="fr"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1"><title>{e(title)}</title>'
            '<link rel="icon" href="/favicon.ico" sizes="32x32 48x48 96x96">'
            f'<meta name="description" content="{e(desc)}"><link rel="canonical" href="{e(SITE + path)}">'
            f"{lib}<style>{CSS}{CSS_EXTRA}{TAG_CSS}</style></head><body><main>")


def wheelchair_lines(s: dict) -> list[str]:
    """The station's lines whose every platform there is accessible to a wheelchair."""
    plats = s["platforms"] + ((s.get("gpe") or {}).get("platforms") or [])
    on = {x: [x in p.get("wheelchair", []) for p in plats if x in p["lines"]] for x in s["lines"]}
    return [x for x, ps in on.items() if ps and all(ps)]


def _wheelchair_tag(s: dict, L: dict) -> str:
    """The tag under a station's title: alone when every line is accessible, else with those that are. Nothing for none."""
    ok = wheelchair_lines(s)
    if not ok:
        return ""
    return (' <span class="ht wh" title="D\'après Île-de-France Mobilités et les guides de stations de la RATP">accessible fauteuil roulant</span>'
            + ("" if len(ok) == len(s["lines"]) else "".join(_badge(x, L[x]) for x in ok)))


PREV = 1  # the corrected feed's version the review pages compare with (before ticket #50's generated platforms)


def _prev_times() -> dict[tuple[str, str], int]:
    """(entrance, stop point) -> the entrance-to-platform time in the corrected feed version PREV, if it is still on
    disk: the review pages show it beside today's (local only)."""
    from . import corrections

    f = corrections.PROCESSED / "corrected" / f"IDFM-corrected-v{PREV}-gtfs.zip"
    if not f.exists():
        return {}
    with zipfile.ZipFile(f) as zf:
        st = _read(zf, "stops.txt")
        pw = _read(zf, "pathways.txt")
    ent = set(st.stop_id[st.location_type == "2"])
    out: dict[tuple[str, str], int] = {}
    for a, b, t, bi in zip(pw.from_stop_id, pw.to_stop_id, pw.traversal_time, pw.is_bidirectional):
        for e, sid in ((a, b),) + (((b, a),) if bi == "1" else ()):
            if e in ent and t:
                k = (e, sid)
                out[k] = min(out.get(k, 10**9), int(round(float(t))))
    return out


FAR_M = 20.0  # a snap farther than this is listed under the map


def _kmh(m_s: float) -> str:
    return f"{m_s * 3.6:.1f}".replace(".", ",")


NAV = f'<nav><a href="/">← Carte</a> · <a href="/{ST}/">Stations</a></nav>'


def _station_page(s: dict, d: dict, compare: bool = False) -> str:
    import html
    e = html.escape
    from . import lidar_review
    from .station_pages import fold

    L = d["lines"]
    g = s.get("gpe")
    plats = s["platforms"] + (g["platforms"] if g else [])
    pname = {p["id"]: p for p in plats}
    lines_now = [x for x in s["lines"] if not L[x].get("gpe")]
    title = f"{s['name']} : accès, hauteur des quais et correspondances"
    desc = (f"Station {s['name']} ({', '.join(line_title(x, L[x]) for x in s['lines'])}) : hauteur de chaque quai par rapport à la rue, "
            f"temps modélisé de chaque accès à chaque quai et temps de correspondance.")
    nav = NAV.removesuffix("</nav>") + "".join(
        f' · <a href="/{LN}/{line_slug(x, L[x])}">{e(line_title(x, L[x]))}</a>' for x in s["lines"]) + "</nav>"
    out = [_head(title, desc, f"{ST}/{s['slug']}", map_=True), nav, f"<h1>{e(s['name'])}</h1>",
           '<p class="lines">' + "".join(_badge(x, L[x]) for x in s["lines"]) + " "
           + lidar_review.tag(s["slug"] in lidar_review.measured()) + _wheelchair_tag(s, L) + "</p>"]

    out.append(CAVEAT)
    more = defaultdict(list, {"": [CAVEAT_LONG]})  # section -> its sources and method, folded at the page's end

    # the map: entrances (numbered) and platforms (their line's colour)
    feats, n_of = [], {}
    for i, en in enumerate(s["entrances"], 1):
        n_of[en["id"]] = i
        feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [en["lon"], en["lat"]]},
                      "properties": {"k": "e", "n": str(i), "name": en["name"], "kind": en["kind"]}})
    gx = [k for k in (g["links"] if g else []) if k["kind"] == "entrance"]
    for i, k in enumerate(gx, len(s["entrances"]) + 1):
        n_of[k["from"]] = i
        feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [k["lon"], k["lat"]]},
                      "properties": {"k": "e", "n": str(i), "name": k["name"], "kind": "added"}})
    for p in plats:
        info = L[p["lines"][0]]
        n = len(p["lines"])
        titles = ", ".join(line_title(x, L[x]) for x in p["lines"])
        one = " : un seul arrêt pour ces lignes dans les données d'Île-de-France Mobilités" if n > 1 else ""
        for poly in p.get("osm") or []:  # OSM's mapped platform (Saint-Michel Notre-Dame, the maintainer's case)
            feats.append({"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [poly]},
                          "properties": {"k": "o", "c": info["colour"],
                                         "name": f"{titles} : quai d'OpenStreetMap"}})
        if p.get("gen") and not p.get("osm"):
            for i, x in enumerate(p["lines"]):  # every line's colour, side by side, on a shared platform
                feats.append({"type": "Feature", "geometry": {"type": "LineString", "coordinates": p["gen"]},
                              "properties": {"k": "g", "c": L[x]["colour"], "w": 7 if n == 1 else 4,
                                             "o": (i - (n - 1) / 2) * 4,
                                             "name": f"{titles} : quai généré, {round(p['gen_m'])} m{one}"}})
        for i, x in enumerate(p["lines"]):  # rings, outer first: every line's colour
            feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [p["lon"], p["lat"]]},
                          "properties": {"k": "p", "c": L[x]["colour"], "r": 7 - 6 * i / n,
                                         "ids": [p["id"], *p.get("ids", [])], "toward": p.get("toward") or [],
                                         "name": f"{titles}{one}"}})
    kinds = {en["kind"] for en in s["entrances"]}
    key, pos = [], ["les quais et les accès d'après les " + IDFM_GTFS + " (fichier stops)"]
    if any(p.get("gen") and not p.get("osm") for p in plats):
        key.append('<span class="gen"></span>quai généré : la voie d\'OpenStreetMap sur la longueur du plus long train '
                   "de la ligne, centrée sur le point du quai. Les temps sont mesurés jusqu'à son point le plus proche")
    if any(p.get("osm") for p in plats):
        key.append('<span class="osmq"></span>quai d\'OpenStreetMap : ici, le quai que la carte dessine le long de la '
                   "voie de chaque ligne remplace le quai généré, à la demande de l'auteur (cette station seulement). "
                   "Les temps sont mesurés jusqu'à son point le plus proche")
    if any(len(p["lines"]) > 1 and p.get("gen") for p in plats):
        key.append("plusieurs couleurs sur un quai : un seul arrêt pour ces lignes dans les données d'Île-de-France "
                   "Mobilités, sur une même voie ou des voies voisines, donc un seul quai dans le modèle")
    if "idfm" in kinds:
        key.append('<span class="n">1</span>accès')
    if "added" in kinds:
        key.append('<span class="n add">1</span>accès ajouté par le projet')
        pos.append("les accès ajoutés d'après les " + IDFM_ACCES)
    if g:
        gnum = len(s["entrances"]) + len(gx) + 1  # the access at the station point, numbered after the others
        pos.append(f"l'accès {gnum} et le quai du Grand Paris Express au même point, celui de la gare dans la "
                   + SGP_GARES)
        n_of[g["id"] + ":E"] = gnum
        key.append('<span class="n add">1</span>accès du Grand Paris Express (l\'un au point de la gare, comme dans '
                   "le modèle)")
    if gx:
        pos.append("ceux du Grand Paris Express d'après les plans de la Société des grands projets (tableau plus haut)")
    if "platform" in kinds:
        key.append('<span class="n pl">1</span>accès placé au quai, faute d\'accès connu')
    from .station_foot import load as foot_load
    foot = foot_load(s["slug"])
    bx = (foot or {}).get("boxes") or []
    foot = foot if foot and foot["ents"] else None
    if g:
        gp = g["platforms"][0]
        feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [gp["lon"], gp["lat"]]},
                      "properties": {"k": "e", "n": str(gnum), "name": f"{g['name']} (Grand Paris Express) : accès à la "
                                     "gare, placé au point de la gare", "kind": "added"}})
    add = " ou ".join(x for x, ok in (("ajouté", "added" in kinds), ("du Grand Paris Express", bool(g))) if ok)
    short = [t for t, ok in [  # the map's key: a few words a symbol, the rest folded
        ('<span class="gen"></span>quai généré', any(p.get("gen") and not p.get("osm") for p in plats)),
        ('<span class="osmq"></span>quai d\'OpenStreetMap', any(p.get("osm") for p in plats)),
        ('<span class="n">1</span>accès', "idfm" in kinds),
        (f'<span class="n add">1</span>accès {add}', bool(add)),
        ('<span class="n pl">1</span>accès placé au quai', "platform" in kinds),
        ('<span class="box"></span>chantier de la gare', bool(bx)),
        ('<span class="ln"></span>chemins piétons', bool(foot)),
        ('<span class="ln snap"></span>raccordement', bool(foot))] if ok]
    out.append('<p id="trip" class="trip" hidden></p><div id="map"></div><p class="key">'
               + " ".join(f'<span class="k">{t}</span>' for t in short) + "</p>")
    more["La carte"].append("<p>" + ". ".join(key) + (". " if key else "")
                            + "Points de couleur : les quais. Positions : " + ", ".join(pos) + ".</p>")
    if bx:
        more["La carte"].append('<p><span class="box"></span>le chantier de la gare du Grand Paris Express dans '
                   + " et ".join(_a(f"https://www.openstreetmap.org/{b['osm']}", "OpenStreetMap") for b in bx)
                   + " : là où seront ses quais, à peu près. Une indication seulement, le modèle ne s'en sert pas.</p>")
    if foot:
        far = [x for x in foot["ents"] if x.get("snap") is None or x["dte"] > FAR_M]
        out.append('<div id="foot" class="foot"></div>')
        more["La carte"].append('<p><span class="ln"></span>les chemins piétons du modèle, ceux d\'OpenStreetMap '
                   "que le réseau de rues d'R5 garde pour la marche. "
                   '<span class="ln snap"></span>le raccordement de chaque accès au chemin le plus proche, comme R5 '
                   "le fait (le plus proche, pas le plus rapide). Cliquer sur un accès montre par où on y arrive "
                   f"depuis le carré de {2 * foot['half_m']:.0f} m autour de lui : le plus court chemin de chaque "
                   f"carrefour, en couleur selon le temps qui reste jusqu'à l'accès, à "
                   f"{_kmh(foot['speed'])} km/h.</p>")
        if far:
            more["La carte"].append('<p>Raccordement à plus de ' + f"{FAR_M:.0f} m : " + ", ".join(
                f"accès {e(x['n'])} ({e(x['name'])}), " + ("aucun chemin à moins de 1 600 m" if x.get("snap") is None
                                                            else f"{x['dte']:.0f} m") for x in far)
                + ". La marche jusqu'au chemin compte à vol d'oiseau.</p>")
    out.append("<script>" + MAP_JS.replace("__FEATURES__", json.dumps({"type": "FeatureCollection", "features": feats},
                                                                      ensure_ascii=False).replace("</", "<\\/"))
               .replace("__FAR__", f"{FAR_M:g}")
               .replace("__BOXES__", json.dumps([r for b in bx for r in b["rings"]]))
               .replace("__OUTS__", json.dumps(_ways(s, n_of), ensure_ascii=False).replace("</", "<\\/"))
               .replace("__FOOT__", json.dumps(foot, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/"))
               + "</script>")

    # the platforms
    out.append("<h2>Les quais</h2><table><tr><th>Quai</th><th>Hauteur</th><th>Temps vertical</th></tr>")
    shown, srcs = {}, defaultdict(list)  # srcs: a height's source -> its platforms
    for p in plats:  # IDFM has two stop points for some platforms (line 4 at Châtelet): one row
        shown.setdefault((tuple(p["lines"]), tuple(p["toward"][:1]), p["depth"]), p)
    for p in shown.values():
        info = L[p["lines"][0]]
        src, approx = depth_source(p["depth_source"], p.get("depth_parts"))
        towards = ((" vers " + " ou ".join(e(t) for t in p["toward"][:2])) if p["toward"] else " (arrivées, terminus)") \
            if info["mode"] in ("metro", "cable") and not info.get("gpe") else ""
        both = " (les deux sens)" if info["mode"] in ("rer", "transilien", "tram") else ""
        when = f" ({OPENS.get(p.get('opens'), '2031')})" if info.get("gpe") or p.get("opens") else ""
        v = p.get("v", None)
        if v is None:
            from .depth import vertical_s
            v = vertical_s(p["depth"]) if p["depth"] is not None else None
        what = f'{"".join(_badge(x, L[x]) for x in p["lines"])}{towards}{both}{when}'
        srcs[src].append(what)
        out.append(f'<tr><td>{what}</td><td>{"≈ " if approx else ""}{_depth(p["depth"], p["depth_source"])}</td>'
                   f"<td>{_mmss(v)}</td></tr>")
    out.append("</table>")
    more["Les quais"].append("".join(f'<p>{", ".join(ps)} : {src}</p>' for src, ps in srcs.items()))
    shared = [p for p in shown.values() if len(p["lines"]) > 1]
    if shared:
        from .station_platforms import SPLIT_M
        apart = [p for p in shared if " | " in (p["depth_source"] or "")]  # lines with depths of their own
        names = " · ".join(", ".join(p["lines"][:-1]) + " et " + p["lines"][-1] for p in shared)
        more["Les quais"].append(f'<p>Lignes {e(names)} : un seul point d\'arrêt dans les données d\'Île-de-France '
                   "Mobilités, et rien dans OpenStreetMap ne place l'une d'elles sur une voie à plus de "
                   f"{SPLIT_M:.0f} m des autres, donc un seul quai dans le modèle"
                   + (", et une seule hauteur, la moyenne de celles de ces lignes. Leurs quais peuvent être à des "
                      "hauteurs différentes" if apart else "") + ".</p>")
    bases = list(dict.fromkeys(p["id"].split(":SP:")[0] for p in plats if p.get("split")))
    for b in bases:  # SP1: IDFM's one stop, split by track
        ls = [x for p in plats if p["id"] == b or p["id"].startswith(b + ":SP:") for x in p["lines"]]
        more["Les quais"].append(f'<p>Lignes {e(", ".join(ls[:-1]) + " et " + ls[-1])} : un seul point d\'arrêt dans les '
                   "données d'Île-de-France Mobilités, mais des voies à part dans OpenStreetMap, donc un quai par "
                   "voie dans le modèle, chacun avec ses temps d'accès et sa hauteur. On change de l'un à l'autre "
                   "selon la règle des correspondances.</p>")
    more["Les quais"].append(_cite([("Hauteur", "donnée publiée ou estimation du projet, la source de chaque quai "
                                    "ci-dessus. Sous la rue −, au-dessus +, ± quand la règle ne sait pas de "
                                    "quel côté. Marquée ≈ : une estimation"),
                      ("Temps vertical", "calculé : 4 secondes par mètre de hauteur, en montée comme en descente, escaliers, escalators et "
                                         "attente comprise. On monte 5,3 fois moins vite qu'on ne marche : à la "
                                         "vitesse de la rue, 4,8 km/h, cela fait 4 secondes par mètre (règle du "
                                         "projet, la même pour toutes les stations)")]))

    out.append(lidar_review.section(s["slug"]))  # a station measured in IGN's LiDAR HD and validated

    # entrance x line: the time from the street to the line's platform
    cols = []  # (lines, platform ids): lines with the same platforms share a column (RER A, B and D at Châtelet)
    for x in lines_now:
        ids = [p["id"] for p in s["platforms"] if x in p["lines"]]
        same = next((c for c in cols if c[1] == ids), None)
        if same:
            same[0].append(x)
        else:
            cols.append(([x], ids))
    if s["entrances"] and cols:
        # the Grand Paris Express's platforms the existing line's entrances lead to (scenarios.py: IDFM's rule)
        fi = (g or {}).get("from_idfm", {})
        gplats = g["platforms"] if g else []
        # the GPE's own accesses: the one at the station point, those of the plans; their times to each platform
        gacc = []  # (entrance id, name, {platform id: {"s", "out", "m", "how"}})
        if g:
            main = {p["id"]: {"s": p["access"], "out": p.get("access_out"), "how": "règle du projet"} for p in gplats}
            for k in g["links"]:
                if k["kind"] == "line":
                    main[k["to"]] = {"s": k["s"], "out": k.get("out"), "m": k["m"], "how": "couloir du plan de la Société des grands "
                                     "projets, marche en station" if k.get("url") else "marche en station sur la ligne droite"}
            for k in gx:
                gacc.append((k["from"], k["name"] + " (Grand Paris Express)",
                             {x["to"]: {"s": x["s"], "out": x.get("out"), "m": x["m"], "how": "plan de la Société des grands projets"}
                              for x in g["links"] if x["from"] == k["from"]}))
            gacc.append((g["id"] + ":E", "à la gare (Grand Paris Express)", main))  # numbered last
        genp = any(p.get("gen") for p in s["platforms"])  # times to the generated platforms (ticket #50)

        def tip_of(p: dict, x: dict, way: str, placed: bool) -> str:
            """What a time to or from an existing platform is made of."""
            towards = ", ".join(p["toward"][:1])
            start = f"vers {towards or 'le quai'}" if way == "in" else f"depuis le quai vers {towards}" if towards else "depuis le quai"
            half = way == "out" and bool(p.get("gen"))
            if placed:  # an access at the platform itself: nothing to walk but the half platform
                walk = f"{_mmss(x[way] - x['v'])} pour la moitié du quai + " if half else ""
            else:
                kind = ("cheminement calculé (" + ("la moitié du quai, puis la " if half else "") + "marche en station"
                        + ((", au quai d'OpenStreetMap" if p.get("osm") else ", au quai généré") if genp and way == "in" else "") + ")"
                        if x.get("calc") or genp else "cheminement IDFM")
                walk = f"{_mmss(x[way] - x['v'])} de {kind}" + (f" ({round(x['m'])} m)" if x["m"] and not half else "") + " + "
            return f"{start} : {_mmss(x[way])}, soit {walk}{_mmss(x['v'])} de vertical calculé"

        def access_table(way: str) -> str:
            """Entrance by line: from the street to the platform ("in"), or from the platform to the street ("out"). The doors
            that don't go that way are left out. "" when none does."""
            of_gpe = "s" if way == "in" else "out"  # the key of a Grand Paris Express access's time
            best = {}
            for xs, ids in cols:
                best[tuple(ids)] = min([x[way] for en in s["entrances"] for pid in ids if (x := en["to"].get(pid)) and x[way] is not None]
                                       + [a[pid][of_gpe] for _, _, a in gacc for pid in ids if pid in a and a[pid][of_gpe] is not None],
                                       default=None)
            gbest = {p["id"]: min([v[p["id"]].get(of_gpe) for v in fi.values() if p["id"] in v and v[p["id"]].get(of_gpe) is not None]
                                  + [a[p["id"]][of_gpe] for _, _, a in gacc if p["id"] in a and a[p["id"]][of_gpe] is not None],
                                  default=None) for p in gplats}
            none = '<td class="dim">—</td>'
            cell = lambda v, top, tip, more="": f'<td{" class=\"best\"" if v == top else ""} title="{e(tip)}">{_mmss(v)}{more}</td>'  # noqa: E731
            rows = []
            for en in s["entrances"]:
                goes = {w: any(x[w] is not None for x in en["to"].values()) for w in ("in", "out")}
                if not goes[way]:
                    continue
                cls = {"added": "n add", "platform": "n pl"}.get(en["kind"], "n")
                name = "à l'emplacement du quai" if en["kind"] == "platform" else e(en["name"])
                only = "" if all(goes.values()) else " (entrée seulement)" if way == "in" else " (sortie seulement)"
                row = [f'<td><span class="{cls}">{n_of[en["id"]]}</span>{name}{only}</td>']
                for _, ids in cols:
                    ts = [(pname[pid], x) for pid in ids if (x := en["to"].get(pid)) and x[way] is not None]
                    if not ts:
                        row.append(none)
                        continue
                    v = [x[way] for _, x in ts]
                    tip = " · ".join(tip_of(p, x, way, en["kind"] == "platform") for p, x in ts)
                    also = f"–{_mmss(max(v))}" if max(v) - min(v) >= 30 else ""
                    if compare and way == "in":  # the review pages: the time before ticket #50, struck through
                        olds = [x["prev"] for _, x in ts if x.get("prev") is not None]
                        if olds and min(olds) != min(v):
                            also += f'<span class="was" title="avant : version {PREV} des données corrigées">{_mmss(min(olds))}</span>'
                            tip += f" · avant : {_mmss(min(olds))}"
                    row.append(cell(min(v), best[tuple(ids)], tip, also))
                for p in gplats:
                    k = fi.get(en["id"], {}).get(p["id"])
                    if k is None or k.get(of_gpe) is None:
                        row.append(none)
                        continue
                    row.append(cell(k[of_gpe], gbest[p["id"]], f"{_mmss(k[of_gpe])}, soit {_mmss(k[of_gpe] - p['v'])} de cheminement "
                                    "calculé (marche en station" + (f", {round(k['m'])} m" if k["m"] else "")
                                    + f") + {_mmss(p['v'])} de vertical calculé"))
                rows.append("<tr>" + "".join(row) + "</tr>")
            for aid, aname, to in gacc:  # the GPE's accesses, in blue
                row = [f'<td><span class="n add">{n_of[aid]}</span>{e(aname)}</td>']
                for ids, top in [(ids, best[tuple(ids)]) for _, ids in cols] + [([p["id"]], gbest[p["id"]]) for p in gplats]:
                    k = next((to[i] for i in ids if i in to), None)
                    if k is None or k[of_gpe] is None:
                        row.append(none)
                        continue
                    row.append(cell(k[of_gpe], top, f"{_mmss(k[of_gpe])}, calculé : {k['how']}"
                                    + (f" ({round(k['m'])} m)" if k.get("m") and way == "in" else "")))
                if any(c != none for c in row[1:]):
                    rows.append("<tr>" + "".join(row) + "</tr>")
            if not rows:
                return ""
            return ('<div class="tw"><table class="mx"><tr><th>Accès</th>'
                    + "".join("<th>" + "".join(_badge(x, L[x]) for x in xs) + "</th>" for xs, _ in cols)
                    + "".join(f"<th>{_badge(p['lines'][0], L[p['lines'][0]])}</th>" for p in gplats) + "</tr>" + "".join(rows) + "</table></div>")

        way_out = access_table("out")
        out.append("<h2>De la rue au quai</h2>" + (access_table("in") or "<p>Aucun accès connu.</p>"))
        if way_out:
            out.append("<h2>Du quai à la rue</h2>" + way_out)
        more["De la rue au quai"].append('<p>Minutes:secondes, de la rue au quai, dans le modèle. Deux valeurs : les deux sens '
                   "de la ligne n'ont pas le même quai. En gras : l'accès le plus rapide. Le détail au survol d'une "
                   "case.</p>")
        if compare:
            more["De la rue au quai"].append('<p>Barré, en gris : le temps d\'avant les quais générés (version '
                       f"{PREV} des données corrigées, au point du quai, sans volée d'escaliers par défaut).</p>")

        kinds = {en["kind"] for en in s["entrances"]}
        calc = any(t.get("calc") for en in s["entrances"] for t in en["to"].values())
        items = [("De la rue au quai", "calculé : le cheminement plus le temps vertical du quai (tableau des quais)")]
        if gplats:
            items.append(("Vers le Grand Paris Express", "calculé : " + WALK_IN + " de l'accès à "
                          "la gare du Grand Paris Express, plus le temps "
                          "vertical de son quai (tableau des quais). Les accès des quais qui ont une correspondance "
                          "avec la gare, à moins de 600 m d'elle"))
        if "idfm" in kinds and any(p.get("gen") for p in s["platforms"]):
            items.append(("Cheminement", "calculé : " + WALK_IN + ", de l'accès "
                                         "au point le plus proche du quai généré"
                                         + (" ou du quai d'OpenStreetMap" if any(p.get("osm") for p in s["platforms"])
                                            else "") + " (carte). Les accès d'après les " + IDFM_GTFS))
        elif "idfm" in kinds:
            items.append(("Cheminement", "donnée : " + IDFM_GTFS + " (fichier pathways), une longueur et un temps "
                                         "par accès et par quai, à plat"))
        if calc:
            items.append(("Cheminements ajoutés", "un accès des données " + IDFM_ACCES
                          + " que leur GTFS ne relie pas à ce quai : cheminement calculé, " + WALK_IN
                          + " (corrections du projet). Au survol : « calculé »"))
        if "platform" in kinds:
            items.append(('<span class="n pl">1</span>Au quai', "calculé : pas d'accès dans les données, le modèle "
                          "marche par la rue jusqu'au quai, puis compte le temps vertical seul"))
        more["De la rue au quai"].append(_cite(items))
        if way_out:
            more["Du quai à la rue"].append(_cite([("Du quai à la rue", "calculé : le temps de la rue au quai, plus la moitié de la "
                "longueur du quai, comme dans une correspondance : on ne descend pas toujours devant la sortie" + (
                    ". Un quai du Grand Paris Express est un point dans le modèle : le même temps dans les deux sens" if gplats else ""))]))
    elif s["platforms"]:
        out.append("<h2>De la rue au quai</h2><p>Aucun accès connu.</p>")
        more["De la rue au quai"].append("<p>Aucun accès dans les données d'Île-de-France Mobilités : le modèle "
                                         "marche jusqu'à l'emplacement du quai par la rue.</p>")

    # the Grand Paris Express's access, modelled
    if g:
        from .depth import vertical_s
        gsec, gsrc = "Grand Paris Express", defaultdict(list)
        out.append("<h2>Grand Paris Express</h2><table><tr><th>Accès</th><th>Vers</th>"
                   "<th>Horizontal</th><th>Vertical</th><th>De la rue au quai</th></tr>")
        for p in (p for p in g["platforms"] if "h" in p):  # an existing line's stop that opens with the station: in the links
            out.append(f'<tr><td><span class="n add">{gnum}</span>à la gare</td>'
                       f"<td>{_badge(p['lines'][0], L[p['lines'][0]])}</td><td>{_mmss(p['h'])}</td>"
                       f"<td>{_mmss(p['v'])}</td><td>{_mmss(p['access'])}</td></tr>")
            gsrc["calculé : règle du projet"].append(f'<span class="n add">{gnum}</span>à la gare')
        for k in g.get("links", []):
            bp = pname.get(k["to"])
            if not bp:
                continue
            vv = (p_v if (p_v := bp.get("v")) is not None else
                  vertical_s(bp["depth"]) if bp.get("depth") is not None else 0)
            name = (f'<span class="n add">{n_of[k["from"]]}</span>{e(k["name"])}' if k["kind"] == "entrance"
                    else f'<span class="n add">{gnum}</span>à la gare, par la correspondance')
            out.append(f"<tr><td>{name}</td><td>{''.join(_badge(x, L[x]) for x in bp['lines'])}</td>"
                       f"<td>{_mmss(k['s'] - vv)}</td><td>{_mmss(vv) if vv else '—'}</td><td>{_mmss(k['s'])}</td></tr>")
            gsrc[_a(k["url"], "plan de la Société des grands projets") if k.get("url") else
                 "calculé : marche en station sur la ligne droite"].append(name)
        out.append("</table>")
        more[gsec].append("".join(f'<p>{", ".join(dict.fromkeys(xs))} : {src}</p>' for src, xs in gsrc.items())
                          + "<p>Les gares du Grand Paris Express n'ont pas encore d'accès dans les "
                   "données. Le modèle en place un à la gare, et ceux que montrent les plans de la Société des grands "
                   "projets.</p>")
        docs = _gpe_leaflets().get(g["id"].split(":")[1], [])
        if docs:
            more[gsec].append('<p>Plans de la gare lus par le projet (Société des grands projets) : '
                       + ", ".join(_a(u, LEAFLET_KIND.get(k, k)) for k, u in docs)
                       + ". Les accès qu'ils montrent sont repris plus haut.</p>")
        lift = g.get("lift")
        if lift:
            sh = f"{lift['shaft_m']:g}".replace(".", ",")
            more[gsec].append(f'<p>Par hypothèse, les ascenseurs permettent de monter ou de descendre les {sh} '
                       f"mètres du puits vertical en {'une minute' if lift['s'] == 60 else _mmss(lift['s'])}. Les mètres restants jusqu'au quai sont "
                       "comptés à la vitesse des escaliers et des escalators.</p>")
        items = [("Horizontal", "calculé : le cheminement médian des stations du prolongement de la ligne 14, dans les "
                  + IDFM_GTFS),
                 ("Vertical", ("hypothèse : le temps des ascenseurs sur la hauteur du puits (" + _a(lift["url"], "le puits et "
                               "ses ascenseurs") + "), puis 4 secondes par mètre jusqu'au quai") if lift else
                  "calculé : 4 secondes par mètre de la hauteur du quai (tableau des quais)"),
                 ("De la rue au quai", "calculé : la somme des deux")]
        if g.get("links"):
            items.append(("Autres accès", "position et liaison : le plan de la gare (ci-dessus). Temps calculé "
                          "par " + WALK_IN + ", plus le temps vertical du quai"))
        more[gsec].append(_cite(items))

    # transfers between lines
    rows, outs = defaultdict(list), defaultdict(list)
    walk = lambda t: t["other"] and t.get("src") != "street"  # noqa: E731  declared walks to other stations
    walks = [t for t in s["transfers"] if walk(t)]  # a section of their own (the maintainer, 2026-12-22)
    for t in [t for t in s["transfers"] if not walk(t)] + (g["transfers"] if g else []):
        a, b = pname.get(t["from"]), t["to"]
        if a is None:
            continue
        bp = pname.get(b)
        if bp is None:  # a platform of another station (the Grand Paris Express's own)
            other = d["by_slug"].get(t["other"]) if t["other"] else None
            bp = next((p for p in other["platforms"] if p["id"] == b), None) if other else None
            if bp is None:
                continue
        for la in a["lines"]:  # a stop point several lines share (RER C and E at Neuilly - Porte Maillot): each line
            for lb in bp["lines"]:
                if la != lb:
                    rows[(la, lb, t["other"])].append((t["s"], t.get("src", "idfm"), t.get("idfm")))
                    if t.get("src") == "out_in":
                        outs[(la, lb)].append(t)
    for p in s["platforms"]:  # lines that share a stop point (J and L at Saint-Lazare): no transfer in the model,
        for la in p["lines"]:  # only the boarding wait, one minute (the user: "ballsy, but doable")
            for lb in p["lines"]:
                if la != lb and not rows.get((la, lb, None)):
                    rows[(la, lb, None)].append((_wait(), "same", None))
    if rows:
        # a double-entry table: from the row's line to the column's (the user, 2026-12-20)
        froms = sorted({la for la, _, _ in rows}, key=_line_key)
        tos = sorted({(lb, other) for _, lb, other in rows}, key=lambda k: (k[1] is not None, _line_key(k[0])))
        head = []
        for lb, other in tos:
            where = ""
            if other:
                o = d["by_slug"][other]
                where = f'<br><a class="sm" href="/{ST}/{other}">{e(o["name"])}</a>'
            head.append(f"<th>{_badge(lb, L[lb])}{where}</th>")
        out.append('<h2>Correspondances</h2><div class="tw"><table class="mx"><tr><th>De \\ vers</th>'
                   + "".join(head) + "</tr>")
        for la in froms:
            row = [f"<td>{_badge(la, L[la])}</td>"]
            for lb, other in tos:
                st_ = rows.get((la, lb, other))
                if not st_:
                    row.append('<td class="dim">—</td>')
                    continue
                ss = [x for x, _, _ in st_]
                src = " · ".join(TR_SRC[k].split(" : ", 1)[-1] for k in dict.fromkeys(k for _, k, _ in st_))
                span = _mmss(min(ss)) + (f"–{_mmss(max(ss))}" if max(ss) - min(ss) >= 15 else "")
                tip = src
                for x, y in dict.fromkeys((t["exit"], t["entrance"]) for t in outs[(la, lb)] if not other):
                    tip += f" · sortie : {_door(x, s, n_of)}, entrée : {_door(y, s, n_of)}"
                olds = [o for x, k, o in st_ if k in ("rule", "idfm", "out_in") and o is not None]
                if compare and olds and (min(olds), max(olds)) != (min(ss), max(ss)):  # IDFM's declared time
                    was = _mmss(min(olds)) + (f"–{_mmss(max(olds))}" if max(olds) - min(olds) >= 15 else "")
                    span += f'<span class="was" title="temps déclaré par Île-de-France Mobilités">{was}</span>'
                    tip += f" · déclaré par Île-de-France Mobilités : {was}"
                row.append(f'<td title="{e(tip)}">{span}</td>')
            out.append("<tr>" + "".join(row) + "</tr>")
        out.append("</table></div>")
        floor = "Le modèle prend ce temps, ou la marche par la rue si elle est plus longue."
        if d.get("in_station"):  # the feed's time stands between the station's lines (ticket #80)
            floor = "Le modèle prend ce temps."
            if any(t.get("src") == "project" for t in (g["transfers"] if g else [])):
                floor += " Quand il est supposé, il prend la marche par la rue si elle est plus longue."
        more["Correspondances"].append("<p>Temps minimum de correspondance, de la ligne de la rangée à celle de la colonne, "
                   f"d'un quai à l'autre (deux valeurs : selon les quais). {floor} La source au survol d'une case.</p>")
        used = {k for st_ in rows.values() for _, k, _ in st_}
        items = []
        if "rule" in used:
            items.append(("Règle du projet", "calculé : la moitié de la longueur du quai d'arrivée (là où l'on descend, "
                          "en moyenne), puis la ligne droite entre les points les plus proches des deux quais générés, "
                          "le tout en zigzag (√2 fois) à la vitesse de marche de la rue, plus 4 secondes par mètre de "
                          "dénivelé, 8 m au "
                          "moins (une volée vers le haut, une vers le bas), plus " + _wait_fr() + " d'attente au quai comme "
                          "à toute montée. Les temps déclarés par Île-de-France Mobilités sont en médiane 2,4 fois "
                          "plus longs"))
        if "same" in used:
            items.append(("Même point d'arrêt", "les deux lignes partagent un point d'arrêt dans les données "
                          "d'Île-de-France Mobilités : pas de correspondance à parcourir dans le modèle, seulement "
                          "les " + _wait_fr() + " d'attente au quai de toute montée. Les quais sont proches, et un voyageur "
                          "habitué y change en moins d'une minute"))
        if "street" in used:
            items.append(("Par la rue", "calculé : pas de couloir entre les deux gares, on sort et on rentre. "
                          + ("La moitié de la longueur du quai d'arrivée, le " if d.get("in_station") else "Le ") +
                          "temps de l'accès de sortie, la marche en station sur la ligne droite jusqu'à l'accès d'entrée, le "
                          "temps de cet accès, plus " + _wait_fr() + " d'attente au quai (corrections/surface_transfers.csv)"))
        if "idfm" in used:
            items.append(("Île-de-France Mobilités", "calculé : le temps minimum déclaré dans les " + IDFM_GTFS
                          + " (fichier transfers), moins la marge que garde son calculateur d'itinéraire, 2 minutes, "
                          "3 avec un bus, plus " + _wait_fr() + " d'attente au quai comme à toute montée"))
        if "out_in" in used:
            items.append(("En sortant", "calculé : sortir de la station et y rentrer prend moins de temps que le trajet "
                          "sans sortir. La moitié de la longueur du quai d'arrivée, le temps de l'accès de sortie, la marche la plus courte sur le réseau de rues du "
                          "modèle, le temps de l'accès d'entrée, plus " + _wait_fr() + " d'attente au quai. Les accès de "
                          "chaque changement sont dans le tableau plus haut"))
        if "sgp" in used:
            items.append(("Société des grands projets", "donnée : " + SGP_TR))
        if "gpe" in used:
            items.append(("Règle du projet, avec le Grand Paris Express", "calculé : pas de temps publié pour cette correspondance. La même règle "
                          "qu'entre deux lignes existantes, sans la moitié de la longueur du quai : ces gares n'ont qu'un point dans le modèle"))
        if "project" in used:
            items.append(("Supposé", "pas de temps publié pour cette correspondance : une valeur fixée par le projet "
                                     "pour le scénario"))
        more["Correspondances"].append(_cite(items))
    out.append(_outs(outs, s, d, n_of))
    out.append(_walks(s, d, walks, e))
    if g and g.get("near_m") is not None and not g["transfers"]:
        more["Correspondances"].append(f"<p>Pas de temps de correspondance prévu entre le Grand Paris Express et les autres "
                   f"lignes de la station : le modèle passe par la rue (quais à {g['near_m']} m à vol d'oiseau).</p>")
    if g:
        from .station_pages import slug as gslug
        out.append(f'<p><a href="/gares/{gslug(g["name"])}">Ce que change le Grand Paris Express depuis la gare '
                   f'{e(g["name"])}</a></p>')
    out.append(f'<p><a class="go" href="/#o={s["lon"]:.5f},{s["lat"]:.5f}&z=12">Ouvrir la carte</a></p>')
    if wheelchair_lines(s):
        more["Fauteuil roulant"].append(
            "<p>Donnée : quais marqués accessibles dans les " + IDFM_GTFS + " ou dans les guides de stations de la RATP. "
            + ("Gares du Grand Paris Express : supposées accessibles. " if g else "")
            + "Les pannes d'ascenseur ne sont pas connues.</p>")
    more["Méthode"].append('<p><a href="/about">À propos</a></p>')
    out.append(fold("".join((f"<h3>{k}</h3>" if k else "") + "".join(v) for k, v in more.items())) + "</main></body></html>\n")
    return "".join(out)


def _door(i: str, s: dict, n_of: dict[str, int]) -> str:
    """An exit or entrance of a change in words: its number on the station's map and its name."""
    en = next((x for x in s["entrances"] if x["id"] == i), None)
    if en is None:
        return "le quai, sans accès connu"
    return f"accès {n_of[i]} (" + ("à l'emplacement du quai" if en["kind"] == "platform" else en["name"]) + ")"


def _ways(s: dict, n_of: dict[str, int]) -> dict[str, dict]:
    """"from|to" -> the change out and back in between two of the station's platforms, for the trip box (MAP_JS): the way
    in words, and the seconds without the boarding wait that way ("s") and without going out ("own")."""
    out = {}
    for t in s["transfers"]:
        if t.get("src") != "out_in":
            continue
        x, y = (d if d.startswith("le ") else "l'" + d for d in (_door(t[k], s, n_of) for k in ("exit", "entrance")))
        way = f"on va jusqu'à {x} et on revient" if t["exit"] == t["entrance"] else f"on sort par {x} et on rentre par {y}"
        out[f"{t['from']}|{t['to']}"] = {"way": way.replace("jusqu'à le ", "jusqu'au "), "s": t["s"] - _wait(),
                                         "own": t["own"] - _wait()}
    return out


def _outs(outs: dict[tuple[str, str], list[dict]], s: dict, d: dict, n_of: dict[str, int]) -> str:
    """The changes between the station's lines that are shorter out and back in, in a folded section: each with its exit,
    its entrance and the time without going out. ``outs``: (from line, to line) -> its transfers of that source."""
    import html

    L, rows = d["lines"], defaultdict(list)
    for (la, lb), ts in outs.items():
        for t in ts:
            rows[(la, lb, t["exit"], t["entrance"])].append(t)
    if not rows:
        return ""

    def span(ss):
        return _mmss(min(ss)) + (f"–{_mmss(max(ss))}" if max(ss) - min(ss) >= 15 else "")
    out = ['<details class="walks"><summary><h2>Changer en sortant de la station</h2></summary><div class="tw"><table><tr>'
           "<th>De</th><th>Vers</th><th>Sortie</th><th>Entrée</th><th>Temps</th><th>Sans sortir</th></tr>"]
    for k in sorted(rows, key=lambda k: (_line_key(k[0]), _line_key(k[1]), n_of.get(k[2], 0), n_of.get(k[3], 0))):
        out.append(f"<tr><td>{_badge(k[0], L[k[0]])}</td><td>{_badge(k[1], L[k[1]])}</td>"
                   + "".join(f"<td>{html.escape(_door(x, s, n_of))}</td>" for x in k[2:])
                   + f"<td>{span([t['s'] for t in rows[k]])}</td><td>{span([t['own'] for t in rows[k]])}</td></tr>")
    out.append('</table></div><p class="note">Entre ces lignes, sortir de la station et y rentrer prend moins de temps '
               "dans le modèle que le trajet sans sortir. Il prend donc ce chemin. Les numéros sont ceux de la carte. Si "
               "la sortie et l'entrée sont le même accès, on va jusqu'à lui et on revient. Temps "
               "approximatifs.</p></details>")
    return "".join(out)


def _walks(s: dict, d: dict, walks: list[dict], e) -> str:
    """The changes Île-de-France Mobilités declares between this station and others (a walk between two stations,
    Saint-Michel Notre-Dame and Châtelet - Les Halles), both ways, in a folded section: the model keeps them."""
    L, by = d["lines"], d["by_slug"]
    rows = defaultdict(list)  # (from line, from station, to line, to station) -> seconds

    def plat(st, pid):
        return next((p for p in st["platforms"] if p["id"] == pid), None)
    for st_a, t in [(s, t) for t in walks] + list(d.get("walks_in", {}).get(s["slug"], [])):
        st_b = by.get(t["other"]) if st_a is s else s
        if st_b is None:
            continue
        pa, pb = plat(st_a, t["from"]), plat(st_b, t["to"])
        if pa is None or pb is None:
            continue
        for la in pa["lines"]:
            for lb in pb["lines"]:
                if la != lb:
                    rows[(la, st_a["slug"], lb, st_b["slug"])].append(t["s"])
    if not rows:
        return ""

    def where(x, slug_):
        name = e(by[slug_]["name"])
        return _badge(x, L[x]) + (f' {name}' if slug_ == s["slug"] else f' <a href="/{ST}/{slug_}">{name}</a>')
    order = sorted(rows, key=lambda k: (k[1] != s["slug"], by[k[3] if k[1] == s["slug"] else k[1]]["name"],
                                        _line_key(k[0]), _line_key(k[2])))
    out = ['<details class="walks"><summary><h2>À pied vers d\'autres gares</h2>'
           "</summary><table><tr><th>De</th><th>Vers</th><th>Temps</th></tr>"]
    for k in order:
        ss = rows[k]
        span = _mmss(min(ss)) + (f"–{_mmss(max(ss))}" if max(ss) - min(ss) >= 15 else "")
        out.append(f"<tr><td>{where(k[0], k[1])}</td><td>{where(k[2], k[3])}</td><td>{span}</td></tr>")
    out.append("</table><p class=\"note\">Île-de-France Mobilités déclare aussi des changements à pied entre des "
               "gares voisines. Le modèle les compte par la rue : " + ("la moitié de la longueur du quai d'arrivée, "
               if d.get("in_station") else "") + "la sortie la plus rapide, la marche la plus courte "
               "sur son réseau de rues, puis l'entrée la plus rapide jusqu'au quai, plus " + _wait_fr() + " d'attente "
               "au quai comme à toute montée, sans dépasser le temps déclaré moins la marge de son calculateur. Les "
               "deux sens, de cette station et vers elle.</p></details>")
    return "".join(out)


MAP_JS = """(() => {
  const data = __FEATURES__, foot = __FOOT__, boxes = __BOXES__, outs = __OUTS__;
  const pts = data.features.flatMap(f => f.geometry.type === "LineString" ? f.geometry.coordinates
    : f.geometry.type === "Polygon" ? f.geometry.coordinates[0] : [f.geometry.coordinates]);
  // ?de=…&a=…&t=… (the map's trip detail, 41-detail.js): what a journey uses here, from one point to the other, each
  // quai:<stop id>, acces:<lon>,<lat> or arret:<lon>,<lat>,<name> (a stop of another station, or a bus stop)
  const asked = new URLSearchParams(location.search), used = ["de", "a"].map(k => {
    const m = /^(quai|acces|arret):(.*)$/.exec(asked.get(k) || "");
    if (!m) return null;
    if (m[1] === "quai") {
      const fs = data.features.filter(f => f.properties.k === "p" && f.properties.ids.includes(m[2])), f = fs[0];
      if (!f) return null;
      const to = f.properties.toward;
      return {k: "quai", id: m[2], ll: f.geometry.coordinates, text: "le quai " + f.properties.name.split(" : ")[0] + (to.length ? " (vers " + to.join(", ") + ")" : "")};
    }
    const [lon, lat, ...name] = m[2].split(","), ll = [+lon, +lat];
    if (!isFinite(ll[0]) || !isFinite(ll[1]) || Math.abs(ll[0]) > 180 || Math.abs(ll[1]) > 90) return null;
    if (m[1] === "arret") return {k: "arret", ll, text: "l'arrêt " + name.join(",")};
    const near = f => Math.hypot((f.geometry.coordinates[0] - ll[0]) * Math.cos(ll[1] * Math.PI / 180), f.geometry.coordinates[1] - ll[1]) * 111320;
    const e = data.features.filter(f => f.properties.k === "e").sort((x, y) => near(x) - near(y))[0];
    return e && near(e) < 3 ? {k: "acces", ll: e.geometry.coordinates, text: "l'accès " + e.properties.n + " (" + e.properties.name + ")"}
      : {k: "acces", ll, text: "un accès absent de cette page"};
  });
  const marks = used.filter(Boolean);
  pts.push(...marks.map(x => x.ll));
  const b = pts.reduce((b, p) => [[Math.min(b[0][0], p[0]), Math.min(b[0][1], p[1])], [Math.max(b[1][0], p[0]), Math.max(b[1][1], p[1])]],
    [[180, 90], [-180, -90]]);
  const map = new maplibregl.Map({container: "map", style: "https://tiles.openfreemap.org/styles/positron",
    bounds: b, fitBoundsOptions: {padding: 50, maxZoom: 17.5}, attributionControl: {compact: true},
    dragRotate: false, pitchWithRotate: false, touchPitch: false, maxPitch: 0});  // north up, no tilt
  map.touchZoomRotate.disableRotation();
  map.keyboard.disableRotation();
  map.addControl(new maplibregl.NavigationControl({showCompass: false}));
  // zoom held between the whole foot network fetched around the station (the user: the widest view shows all of it)
  // and the corridors (zoom 19.25). The wheel over the map never scrolls the page, even at either end (the user)
  const el = map.getContainer();
  const fpts = foot ? foot.edges.flat() : [];
  const fb = fpts.reduce((b, p) => [[Math.min(b[0][0], p[0]), Math.min(b[0][1], p[1])], [Math.max(b[1][0], p[0]), Math.max(b[1][1], p[1])]], b);
  const cam = map.cameraForBounds(fb, {padding: 20});
  map.setMinZoom(Math.min(map.getZoom(), cam ? cam.zoom : map.getZoom() - 2)); map.setMaxZoom(19.25);
  el.addEventListener("wheel", e => e.preventDefault(), {passive: false});
  const fc = features => ({type: "FeatureCollection", features});
  const line = (c, p) => ({type: "Feature", geometry: {type: "LineString", coordinates: c}, properties: p || {}});
  const ents = foot ? Object.fromEntries(foot.ents.map(x => [x.n, x])) : {};
  const info = document.getElementById("foot");
  const mmss = s => Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
  if (marks.length) {
    const box = document.getElementById("trip"), t = asked.get("t"), [a, z] = used;
    const secs = t !== null && /^[0-9]+$/.test(t) ? " Temps compté : " + (marks.some(x => x.k === "acces") ? "environ " : "") + mmss(+t) + "." : "";
    const change = a && z && a.k !== "acces" && z.k !== "acces";
    // out and back in: the way the table's time takes. A step-free trip counts the time without going out (its t is nearer it)
    const o = change && outs[a.id + "|" + z.id], out = o && (t === null || Math.abs(t - o.s) < Math.abs(t - o.own));
    box.textContent = "Votre trajet : " + (a && z ? ("de " + a.text + " à " + z.text).replace("de le ", "du ").replace("à le ", "au ") : marks[0].text) + "." + secs
      + (out ? " C'est le temps de la table des correspondances : " + o.way + ". La liaison est tracée droit."
        : change ? " C'est le temps de la table des correspondances, qui ne dit pas par où l'on passe : la liaison est tracée droit."
        : a && z ? " Le chemin dans la station n'est pas connu : la liaison est tracée droit." : "");
    box.hidden = false;
    box.scrollIntoView({block: "start"});
  }
  function show(n) {
    const x = ents[n];
    const ap = x && x.snap ? x.ap.map(([i, t]) => line(foot.edges[i], {t})) : [];
    map.getSource("ap").setData(fc(ap));
    let sq = [];
    if (x) {
      const [lon, lat] = x.ll, dy = foot.half_m / 111320, dx = dy / Math.cos(lat * Math.PI / 180);
      sq = [line([[lon - dx, lat - dy], [lon + dx, lat - dy], [lon + dx, lat + dy], [lon - dx, lat + dy], [lon - dx, lat - dy]])];
    }
    map.getSource("sq").setData(fc(sq));
    map.setPaintProperty("foot", "line-opacity", x ? 0.35 : 1);
    if (!info) return;
    if (!x) { info.textContent = ""; return; }
    const far = x.ap.length ? Math.max(...x.ap.map(a => a[1])) : 0;
    info.innerHTML = "";
    const b = document.createElement("b"); b.textContent = "Accès " + n + " (" + x.name + ")";
    info.append(b, x.snap ? " : raccordé au chemin le plus proche à " + x.dte.toLocaleString("fr") + " m. " + x.ap.length
      + " tronçons d'approche, le carrefour le plus loin dans le carré à " + mmss(far) + " de marche."
      : " : aucun chemin à moins de 1 600 m, accès injoignable à pied dans le modèle.");
  }
  map.on("load", () => {
    if (boxes.length) {
      map.addSource("box", {type: "geojson", data: fc(boxes.map(r => ({type: "Feature", geometry: {type: "Polygon", coordinates: [r]}, properties: {}})))});
      map.addLayer({id: "box", type: "fill", source: "box", paint: {"fill-color": "#b90845", "fill-opacity": 0.08}});
      map.addLayer({id: "box-l", type: "line", source: "box", paint: {"line-color": "#b90845", "line-width": 1.5, "line-dasharray": [3, 2]}});
    }
    if (foot) {
      map.addSource("foot", {type: "geojson", data: fc(foot.edges.map(c => line(c)))});
      map.addLayer({id: "foot", type: "line", source: "foot", paint: {"line-color": "#7a7a7a", "line-width": 1.2}});
      map.addSource("sq", {type: "geojson", data: fc([])});
      map.addLayer({id: "sq", type: "line", source: "sq", paint: {"line-color": "#000", "line-width": 1, "line-dasharray": [4, 3]}});
      map.addSource("ap", {type: "geojson", data: fc([])});
      map.addLayer({id: "ap", type: "line", source: "ap", layout: {"line-cap": "round"}, paint: {"line-width": 3.5,
        "line-color": ["step", ["get", "t"], "#0b6e4f", 60, "#5aa83c", 120, "#e0b416", 180, "#e8731c", 240, "#c0262d"]}});
      const snaps = foot.ents.filter(x => x.snap);
      map.addSource("snap", {type: "geojson", data: fc(snaps.map(x => line([x.ll, x.snap], {far: x.dte > __FAR__})))});
      map.addLayer({id: "snap", type: "line", source: "snap", paint: {"line-width": 2, "line-dasharray": [1, 1],
        "line-color": ["case", ["get", "far"], "#c0262d", "#000"]}});
      map.addSource("snapp", {type: "geojson", data: fc(snaps.map(x => ({type: "Feature", geometry: {type: "Point", coordinates: x.snap}, properties: {}})))});
      map.addLayer({id: "snapp", type: "circle", source: "snapp", paint: {"circle-radius": 3, "circle-color": "#000"}});
    }
    map.addSource("st", {type: "geojson", data});
    map.addLayer({id: "osmq", type: "fill", source: "st", filter: ["==", ["get", "k"], "o"],
      paint: {"fill-color": ["get", "c"], "fill-opacity": 0.35, "fill-outline-color": ["get", "c"]}});
    map.addLayer({id: "gen", type: "line", source: "st", filter: ["==", ["get", "k"], "g"], layout: {"line-cap": "round"},
      paint: {"line-width": ["get", "w"], "line-offset": ["get", "o"], "line-color": ["get", "c"], "line-opacity": 0.45}});
    map.addLayer({id: "plat", type: "circle", source: "st", filter: ["==", ["get", "k"], "p"],
      paint: {"circle-radius": ["get", "r"], "circle-color": ["get", "c"], "circle-stroke-color": "#fff", "circle-stroke-width": 2}});
    map.addLayer({id: "ent", type: "circle", source: "st", filter: ["==", ["get", "k"], "e"],
      paint: {"circle-radius": 10, "circle-color": ["match", ["get", "kind"], "added", "#2370cd", "platform", "#888", "#000"],
        "circle-stroke-color": "#fff", "circle-stroke-width": 1.5}});
    map.addLayer({id: "ent-n", type: "symbol", source: "st", filter: ["==", ["get", "k"], "e"],
      layout: {"text-field": ["get", "n"], "text-size": 11, "text-font": ["Noto Sans Bold"], "text-allow-overlap": true},
      paint: {"text-color": "#fff"}});
    if (marks.length) {
      const at = marks.map(x => ({type: "Feature", geometry: {type: "Point", coordinates: x.ll}, properties: {}}));
      map.addSource("used", {type: "geojson", data: fc(marks.length > 1 ? [line(marks.map(x => x.ll)), ...at] : at)});
      map.addLayer({id: "used-l", type: "line", source: "used", filter: ["==", ["geometry-type"], "LineString"],
        paint: {"line-color": "#2370cd", "line-width": 3, "line-dasharray": [2, 1.5]}}, "plat");
      map.addLayer({id: "used", type: "circle", source: "used", filter: ["==", ["geometry-type"], "Point"],
        paint: {"circle-radius": 16, "circle-opacity": 0, "circle-stroke-color": "#2370cd", "circle-stroke-width": 3.5}});
    }
    const pop = new maplibregl.Popup({closeButton: false, closeOnClick: false});
    for (const id of ["ent", "plat"]) {
      map.on("mouseenter", id, e => { map.getCanvas().style.cursor = "pointer";
        pop.setLngLat(e.features[0].geometry.coordinates).setText(e.features[0].properties.name).addTo(map); });
      map.on("mouseleave", id, () => { map.getCanvas().style.cursor = ""; pop.remove(); });
    }
    if (foot) {
      map.on("click", e => {
        const hit = map.queryRenderedFeatures(e.point, {layers: ["ent"]});
        const n = hit.length ? hit[0].properties.n : null;
        show(n);
        history.replaceState(null, "", location.pathname + location.search + (n ? "#acces=" + n : ""));
      });
      const m = location.hash.match(/acces=(\\w+)/);
      if (m) show(m[1]);
    }
  });
})();"""


def _line_page(line: str, info: dict, d: dict) -> str:
    import html
    e = html.escape
    from . import lidar_review
    from .station_pages import fold

    L, known = d["lines"], lidar_review.measured()
    t = line_title(line, info)
    when = " (Grand Paris Express)" if info.get("gpe") else ""
    desc = f"{t}{when} : chaque station, la hauteur de ses quais, l'accès le plus rapide de la rue au quai et ses correspondances."
    out = [_head(f"{t}{when} : hauteur des quais et accès", desc, f"{LN}/{line_slug(line, info)}"), NAV,
           f'<h1 class="lines">{_badge(line, info, link=False)} {e(t)}{when}</h1>']
    out += [CAVEAT]
    for sg in info["segments"]:
        if sg["branch"]:
            far, at = d["by_slug"][sg["branch"]]["name"], d["by_slug"].get(sg.get("from") or "", {}).get("name")
            out.append(f"<h3>Branche vers {e(far)}" + (f" (depuis {e(at)})" if at else "") + "</h3>")
        out.append('<div class="tw"><table><tr><th>Station</th><th>Hauteur</th><th>De la rue au quai</th>'
                   f"<th>{'Ouverture' if info.get('gpe') else 'Accès'}</th><th>Correspondances</th></tr>")
        for sl in sg["stations"]:
            s = d["by_slug"][sl]
            g = s.get("gpe")
            ps = [p for p in s["platforms"] + (g["platforms"] if g else []) if line in p["lines"]]
            deps = [p["depth"] for p in ps if p["depth"] is not None]
            approx = any(depth_source(p["depth_source"], p.get("depth_parts"))[1] for p in ps)
            if info.get("gpe"):
                best = min((p["access"] for p in ps if p.get("access") is not None), default=None)
                n_e = OPENS.get(next((p.get("opens") for p in ps if p.get("opens")), None), "2031")
            else:
                ids = {p["id"] for p in ps}
                ts = [tt["in"] for en in s["entrances"] for pid, tt in en["to"].items() if pid in ids and tt["in"] is not None]
                best = min(ts, default=None)
                n_e = str(sum(1 for en in s["entrances"] if ids & set(en["to"])))
            one = {p["depth_source"] for p in ps if p["depth"] is not None} == {"rule: one flight"}
            dep = (("≈ " if approx else "") + _depth(float(np.mean(deps)), "rule: one flight" if one else None)) if deps else "—"
            other = "".join(_badge(x, L[x]) for x in s["lines"] if x != line)
            out.append(f'<tr><td><a href="/{ST}/{sl}">{e(s["name"])}</a></td><td>{dep} {lidar_review.tag(sl in known)}</td><td>{_mmss(best)}</td>'
                       f'<td>{n_e}</td><td class="sm">{other}</td></tr>')
        out.append("</table></div>")
    gpe = info.get("gpe")
    out.append(fold(CAVEAT_LONG + _cite([("Hauteur", "donnée publiée ou estimation du projet, la source de chaque quai sur la page "
                                    "de la station. Sous la rue −, au-dessus +, ± quand la règle ne sait pas de quel "
                                    "côté. Marquée ≈ : une estimation. Plusieurs quais : leur moyenne"),
                      ("De la rue au quai", "calculé, minutes:secondes : " + (
                          "le cheminement médian du prolongement de la ligne 14 plus 4 secondes par mètre de "
                          "hauteur" if gpe else
                          "le cheminement des " + IDFM_GTFS + " plus 4 secondes par mètre de hauteur, par "
                          "l'accès le plus rapide")),
                      ("Ouverture" if gpe else "Accès",
                       "donnée : " + ("calendrier de la Société des grands projets (grandparisexpress.fr)" if gpe else
                                      IDFM_GTFS + ", et " + IDFM_ACCES + " pour les accès ajoutés"))])
               + '<p><a href="/about">À propos</a></p>') + "</main></body></html>\n")
    return "".join(out)


def _index(d: dict) -> str:
    """/stations/: the lines, by mode (each to its page, its stations in order, each to the station's page), and a
    search: the stations whose name matches, shown only while one is typed."""
    import html
    e = html.escape
    from . import lidar_review

    L, known = d["lines"], lidar_review.measured()
    out = [_head("Les stations de métro, RER, Transilien et du Grand Paris Express : accès et hauteur",
                 "Ligne par ligne, chaque station de métro, de RER, de Transilien, du Câble C1 et du Grand Paris Express : la "
                 "hauteur des quais, le temps de chaque accès à chaque quai et les correspondances.", f"{ST}/"), NAV,
           "<h1>Les stations</h1>", CAVEAT,
           '<input id="q" type="search" placeholder="Chercher une station" autocomplete="off">',
           '<ul class="ix" id="res" hidden>']
    for st in d["stations"]:
        out.append(f'<li hidden data-k="{e(slug(st["name"]).replace("-", " "))}">'
                   + "".join(_badge(x, L[x], link=False) for x in st["lines"])
                   + f' <a href="/{ST}/{st["slug"]}">{e(st["name"])}</a> {lidar_review.tag(st["slug"] in known)}</li>')
    out.append('</ul><div id="lines">')
    groups = [("Métro", lambda i: i["mode"] == "metro" and not i.get("gpe")), ("RER", lambda i: i["mode"] == "rer"),
              ("Transilien", lambda i: i["mode"] == "transilien"),
              ("Tramway", lambda i: i["mode"] == "tram"),
              ("Câble", lambda i: i["mode"] == "cable"), ("Grand Paris Express", lambda i: bool(i.get("gpe")))]
    for name, ok in groups:
        ls = sorted((x for x, i in L.items() if ok(i)), key=_line_key)
        out.append(f"<h2>{name}</h2><ul class=\"ix\">")
        for x in ls:
            n = sum(len(sg["stations"]) for sg in L[x]["segments"])
            out.append(f'<li>{_badge(x, L[x], link=False)} <a href="/{LN}/{line_slug(x, L[x])}">'
                       f"{e(line_title(x, L[x]))}</a> · {n} stations</li>")
        out.append("</ul>")
    out.append("</div><script>" + FILTER_JS + "</script></main></body></html>\n")
    return "".join(out)


FILTER_JS = """const q = document.getElementById("q"), res = document.getElementById("res"),
  lines = document.getElementById("lines"), items = [...res.querySelectorAll("li")];
const norm = t => t.normalize("NFKD").replace(/[\\u0300-\\u036f]/g, "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
q.addEventListener("input", () => {
  const v = norm(q.value);
  for (const li of items) li.hidden = !v || !li.dataset.k.includes(v);
  res.hidden = !v; lines.hidden = !!v;
});"""


def pages() -> dict[str, str]:
    """Every page by its address ("stations/": the lines, "lignes/<slug>", "stations/<slug>"); none before compute."""
    d = data()
    if d is None:
        return {}
    out = {f"{ST}/": _index(d)}
    for s in d["stations"]:
        out[f"{ST}/{s['slug']}"] = None  # rendered on demand (serve)
    for x, i in d["lines"].items():
        out[f"{LN}/{line_slug(x, i)}"] = None
    return out


def write(out) -> list[str]:
    """The published pages (the web export): every station and line page into out/stations/ and out/lignes/, as the
    local server shows them but without the review panel and marks (page_review, local only) or the times before
    ticket #50 (compare); with the map library the pages load. Their addresses, for the sitemap."""
    import shutil
    from pathlib import Path

    from .webmap import _vendor

    out = Path(out)
    for folder in (ST, LN):
        shutil.rmtree(out / folder, ignore_errors=True)
    addresses = []
    for path in pages():
        html = page(path)
        if html is None:
            continue
        f = out / (path + "index.html" if path.endswith("/") else path + ".html")
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(html, encoding="utf-8")
        addresses.append(path)
    if addresses:
        for name in ("maplibre-gl.js", "maplibre-gl.css"):
            (out / ST / name).write_text(_vendor(name), encoding="utf-8")
    return addresses


def page(path: str, compare: bool = False) -> str | None:
    """One page by its address (as in ``pages``). compare: the station pages show the times before (local review)."""
    d = data()
    if d is None:
        return None
    if path == f"{ST}/":
        return _index(d)
    if path.startswith(f"{ST}/"):
        s = d["by_slug"].get(path[len(ST) + 1:])
        return _station_page(s, d, compare) if s else None
    if path.startswith(f"{LN}/"):
        want = path[len(LN) + 1:]
        hit = next(((x, i) for x, i in d["lines"].items() if line_slug(x, i) == want), None)
        return _line_page(*hit, d) if hit else None
    return None


def serve(path: str, method: str = "GET", body: bytes = b"") -> tuple[int, bytes, str] | None:
    """The local server's answer under /stations and /lignes: status, body, content type (a redirect's body: its
    location); None: not one of these pages' addresses. Local only: the pages carry the review panel and marks
    (page_review), and POST /stations/_revue/<slug> saves a review. The LiDAR HD button and window are off the pages
    since ticket #58 closed (the user, 2026-12-21): lidar_review.decorate and lidar_review.serve stay, unused."""
    from . import page_review

    path = path.lstrip("/")
    if path == f"{ST}/_revue.json":
        d = data()
        return (200, page_review.summary(d), "application/json") if d else (404, b"", "")
    if path.startswith(f"{ST}/_revue/img/"):
        hit = page_review.image(path.rsplit("/", 1)[1])
        return (200, *hit) if hit else (404, b"", "")
    if path.startswith(f"{ST}/_revue/") and path.endswith("/image"):
        d = data()
        name = method == "POST" and d is not None and page_review.save_image(path.split("/")[-2], body, d)
        return (200, json.dumps({"name": name}).encode(), "application/json") if name else (400, b"", "")
    if path.startswith(f"{ST}/_revue/"):
        d = data()
        ok = method == "POST" and d is not None and page_review.save(path.rsplit("/", 1)[1], body, d)
        return (204, b"", "") if ok else (400, b"", "")
    if path in (ST, LN, f"{LN}/", f"{LN}/index.html"):  # the lines are listed on /stations/
        return 308, f"/{ST}/".encode(), ""
    if path in (f"{ST}/maplibre-gl.js", f"{ST}/maplibre-gl.css"):
        from .webmap import _vendor

        name = path.split("/")[1]
        return 200, _vendor(name).encode(), "text/javascript" if name.endswith(".js") else "text/css"
    if not (path.startswith(f"{ST}/") or path.startswith(f"{LN}/")):
        return None
    path = path.removesuffix(".html").removesuffix("index")
    p = page(path, compare=True)
    if p is None:
        return 404, b"", ""
    slug = path[len(ST) + 1:] if path.startswith(f"{ST}/") and path != f"{ST}/" else None
    st = data()["by_slug"].get(slug) if slug else None
    ll = (st["lat"], st["lon"]) if st else None
    from .station_foot import load

    ents = [(x["n"], x["ll"][1], x["ll"][0], x["name"]) for x in (load(slug) or {}).get("ents", [])] if st else None
    return 200, page_review.decorate(p, slug, ll, ents).encode(), "text/html; charset=utf-8"
