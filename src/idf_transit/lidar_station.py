"""One station measured in IGN's LiDAR HD (lidar.py): its platforms in the open air, the climb between each entrance
and each platform, both ways, its bridges, underpasses and stairs, and a 3D view to check them by eye (ticket #58).

    uv run python scripts/lidar_heights.py <slug>        the measures, printed and written with the 3D view

The station pages of the local server run it on a click (lidar_review.py), as a process of its own, so that its memory
goes with it. Out: data/cache/lidar/stations/<slug>.json and .html. A station the user has judged has its measures
copied to results/lidar/<slug>.json. Method and limits: results/lidar/README.md.
"""
from __future__ import annotations

import argparse
import base64
import gzip
import json
import math
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

import numpy as np

from . import lidar
from .config import CACHE, PROCESSED, ROOT, SOURCES
from .results import record

OUT = CACHE / "lidar" / "stations"
MARKS = ROOT / "results" / "lidar" / "platform_marks.csv"  # platform heights the user gave in the 3D view (lidar_review.py)
MARK_FIELDS = ["slug", "platform", "x", "y", "z", "marked_at", "kind", "value"]  # x, y: the point clicked (Lambert-93), z: NGF-IGN69
UNDERPASS = "underpass"  # a mark's kind: the floor of an underpass (else a platform's height)
DIRECTION = "direction"  # a mark's kind: the trains a platform serves (value: direction keys, ";" between them)
NO_GUESS = {"A", "B"}  # lines that run on the right in places (RATP's sections): which platform serves which way isn't guessed
BESIDE_M = 15.0  # the tracks this close to a platform are those it stands beside
VERSION = 7  # bump when the measures or the 3D view change: a station measured before is measured again on a click
MARGIN_M = 60.0  # read this far around the platforms and the entrances
ENTRANCE_M = 250.0  # an entrance farther than this from every platform isn't measured (nor its surroundings read)
OWN_M = 40.0  # a platform drawn in OSM farther than this from the station's generated platforms isn't its own
MAX_POINTS = 2_500_000  # in the 3D view: beyond, plants are thinned
ABOVE_RAIL_M = (0.3, 1.4)  # what a platform's height above its rails can be: outside, it isn't a platform
TRAM_ABOVE_RAIL_M = (0.12, 0.6)
RAIL_RULE_M = 1.0  # platform = rails + 1 m, the project's rule (results/depth/README.md), for one under a roof
RAIL_TAGS = ("rail", "light_rail", "subway", "tram")
ORTHO = "https://data.geopf.fr/wms-r"  # IGN's aerial photograph, to colour the 3D view only
VIEWER = Path(__file__).parent / "templates" / "lidar_viewer.html"


# --------------------------------------------------------------------------- #
# Which platforms are in the open air
# --------------------------------------------------------------------------- #
def in_tunnel(t: dict) -> bool:
    """An OSM track's tags: in a tunnel or covered. A cutting isn't (the laser sees into it)."""
    return t.get("tunnel") not in (None, "no") or t.get("covered") == "yes" or t.get("location") == "underground"


@lru_cache(maxsize=1)
def _tracks():
    import shapely
    from shapely.strtree import STRtree

    from . import station_platforms as sp

    tr = [t for t in sp.data()["tracks"] if len(t["pts"]) > 1]
    k = np.array([sp.M_LAT * math.cos(math.radians(48.85)), sp.M_LAT])
    g = [shapely.linestrings(np.array(t["pts"]) * k) for t in tr]
    return STRtree(g), g, [in_tunnel(t["tags"]) for t in tr], k


def open_platforms(s: dict) -> list[str]:
    """The ids of a station's platforms in the open air: at least half of the generated platform on an OSM track that
    isn't in a tunnel. A platform without a track (the Câble C1, stations outside the OSM extract) isn't."""
    import shapely

    tree, geoms, tunnel, k = _tracks()
    out = []
    for p in s["platforms"]:
        if not p.get("gen"):
            continue
        line = shapely.linestrings(np.array(p["gen"]) * k)
        hidden = 0
        for q in shapely.line_interpolate_point(line, np.linspace(0.05, 0.95, 10), normalized=True):
            near = tree.query(q, predicate="dwithin", distance=2.0)
            if len(near):
                hidden += tunnel[min(near, key=lambda i: geoms[i].distance(q))]
        if hidden <= 5:
            out.append(p["id"])
    return out


def marks(slug: str | None = None) -> list[dict]:
    """The platform heights the user gave by hand: the platform (its id in the measures, empty in the first marks,
    which go to the platform nearest the point), the point clicked and its height."""
    import csv

    if not MARKS.exists():
        return []
    with MARKS.open(newline="", encoding="utf-8") as f:
        rows = [{**r, "platform": r.get("platform") or "", "kind": r.get("kind") or "", "value": r.get("value") or "",
                 "x": float(r["x"]), "y": float(r["y"]),
                 "z": float(r["z"])}
                for r in csv.DictReader(f)]
    return [r for r in rows if slug is None or r["slug"] == slug]


# --------------------------------------------------------------------------- #
# The measure
# --------------------------------------------------------------------------- #
def _shapes(osm: dict, pos: dict) -> list[dict]:
    """The platforms OSM draws, as outlines (closed ways, relations) or as lines, those underground left out."""
    from shapely.geometry import LineString, Polygon
    from shapely.ops import polygonize, unary_union

    refs = {w["id"]: w["refs"] for w in osm["ways"]}

    def platform(t: dict) -> bool:
        if t.get("railway") != "platform" and not (t.get("public_transport") == "platform" and any(
                t.get(k) == "yes" for k in ("train", "tram", "light_rail", "subway"))):
            return False
        low = [v for k in ("level", "layer") for v in t.get(k, "0").replace(",", ";").split(";")]
        return not in_tunnel(t) and not all(v.strip().startswith("-") for v in low if v.strip() != "0" or len(low) == 2) \
            if low else True

    out = []
    for w in osm["ways"]:
        if platform(w["tags"]) and len(w["refs"]) > 1:
            pts = [pos[r] for r in w["refs"]]
            closed = w["refs"][0] == w["refs"][-1] and len(pts) > 3
            g = Polygon(pts) if closed else LineString(pts)
            out.append({"id": f"way/{w['id']}", "tags": w["tags"], "g": g if g.is_valid else g.buffer(0), "refs": set(w["refs"])})
    for q in osm["relations"]:
        if platform(q["tags"]):
            g = unary_union(list(polygonize(unary_union([LineString([pos[r] for r in refs[w]]) for w in q["outers"]]))))
            if not g.is_empty:
                out.append({"id": f"relation/{q['id']}", "tags": q["tags"], "g": g, "refs": {r for w in q["outers"] for r in refs[w]}})
    flat = []
    for p in out:  # several outlines under one id: each its own
        parts = [g for g in getattr(p["g"], "geoms", [p["g"]]) if g.geom_type in ("Polygon", "LineString")]
        flat += [{**p, "g": g} for g in parts]
    areas = [p for p in flat if p["g"].geom_type == "Polygon"]
    out = [p for p in flat if p["g"].geom_type != "Polygon"]
    while areas:  # a platform drawn in pieces that touch, without two different numbers: one platform
        p = areas.pop(0)
        while True:
            k = next((k for k, q in enumerate(areas) if q["g"].distance(p["g"]) < 0.5
                      and (not q["tags"].get("ref") or not p["tags"].get("ref") or q["tags"]["ref"] == p["tags"]["ref"])), None)
            if k is None:
                break
            q = areas.pop(k)
            g = unary_union([p["g"].buffer(0.3), q["g"].buffer(0.3)]).buffer(-0.3)
            if g.geom_type != "Polygon":
                out.append(q)
                continue
            p = {"id": f"{p['id']} {q['id']}" if p["id"] != q["id"] else p["id"], "tags": {**q["tags"], **p["tags"]}, "g": g,
                 "refs": p["refs"] | q["refs"]}
        out.append(p)
    return out


def _side(line, p) -> int:
    """1 when a point is on a line's left, −1 on its right."""
    v = line.project(p)
    a, b = (line.interpolate(w) for w in (max(v - 1, 0), min(v + 1, line.length)))
    return 1 if (b.x - a.x) * (p.y - a.y) - (b.y - a.y) * (p.x - a.x) > 0 else -1


def _platforms(osm: dict, pos: dict, cloud: lidar.Cloud, gens: list[dict], box: tuple) -> tuple[list[dict], list[dict]]:
    """The station's platforms in the open air: (measured, not measured with why). OSM's where it draws them, else
    the strips beside the generated platform's track that stand at a platform's height."""
    import shapely
    from shapely.geometry import LineString, Point

    line = {w["id"]: LineString([pos[r] for r in w["refs"]]) for w in osm["ways"]
            if w["tags"].get("railway") in RAIL_TAGS and not in_tunnel(w["tags"]) and len(w["refs"]) > 1}
    tags = {w["id"]: w["tags"] for w in osm["ways"]}
    # tracks drawn in several ways (a bridge, a signal): joined, so that a platform has one track along it
    from shapely.ops import linemerge

    merged = linemerge(list(line.values())) if line else None
    whole = list(getattr(merged, "geoms", [merged])) if merged is not None else []
    done, missed = [], []

    def add(g, name: str, t: dict, refs: set, drawn: bool) -> None:
        near = [x for x in whole if x.distance(g) < 4]
        if not near:
            return
        track = max(near, key=lambda x: x.intersection(g.buffer(4)).length)
        e = shapely.line_locate_point(track, shapely.points(np.array(g.exterior.coords)))
        if e.max() - e.min() < 15:
            return
        if any(g.intersection(p["g"]).area > 0.5 * min(g.area, p["g"].area) for p in done):
            return
        serve = [k for k, q in enumerate(gens) if q["line"].distance(g) < 3.2]
        if not serve:  # the platform across the tracks, or a line whose one stop point stands for all its platforms
            serve = [min(range(len(gens)), key=lambda k: gens[k]["line"].distance(g))]
        base = {"id": name, "ref": t.get("local_ref") or t.get("ref") or "", "name": t.get("name", ""), "drawn": drawn, "g": g, "track": track,
                "refs": refs, "serve": serve, "side": _side(track, g.representative_point()), "lo": float(e.min()),
                "hi": float(e.max()), "off": min(max(track.distance(g), 1.3), 2.0)}
        h = lidar.platform_height(cloud, g, track)
        lo, hi = TRAM_ABOVE_RAIL_M if gens[serve[0]]["modes"] == ["tram"] else ABOVE_RAIL_M
        if h is not None and not lo <= h["above_rail"] <= hi:
            if drawn:
                missed.append({**base, "why": f"à {h['above_rail']:.1f} m des rails".replace(".", ",")
                               if not math.isnan(h["above_rail"]) else "rails non vus"})
            return
        if h is None and drawn:  # under a roof: from its rails, when they are seen
            at, z = lidar.rail_height(cloud, track, float(e.min()), float(e.max()))
            if len(at) >= 3 and not any(x in ("tram",) for x in gens[serve[0]]["modes"]):
                c = np.polyfit(at, z + RAIL_RULE_M, 1)
                f = lambda v: float(np.polyval(c, v))  # noqa: E731
                lo, hi = float(e.min()), float(e.max())
                h = {"coef": c.tolist(), "lo": lo, "hi": hi, "z": f((lo + hi) / 2), "range": sorted([f(lo), f(hi)]), "sd": math.nan,
                     "points": 0, "above_rail": RAIL_RULE_M, "rail": float(np.median(z))}
            else:
                missed.append({**base, "why": "sous un toit"})
                return
        if h is not None:
            done.append({**base, **h})

    inside = shapely.box(*box)
    for p in _shapes(osm, pos):
        g = p["g"]
        if not g.intersects(inside) or min(q["line"].distance(g) for q in gens) > OWN_M:
            continue
        if g.geom_type == "Polygon":
            add(g, p["id"], p["tags"], p["refs"], True)
        elif whole:
            t = min(whole, key=lambda x: x.distance(g))
            v = shapely.line_locate_point(t, shapely.points(np.array(g.coords)))
            if t.distance(g) < 8 and v.max() - v.min() > 5:
                strip = lidar.beside(t, float(v.min()), float(v.max()), _side(t, g.interpolate(0.5, normalized=True)))
                if strip is not None and strip.geom_type == "Polygon":
                    add(strip, p["id"], p["tags"], p["refs"], True)
    for k, q in enumerate(gens):  # a stop point none of OSM's platforms serves: the strips beside its own track
        if any(k in p["serve"] for p in done + missed) or not whole:
            continue
        t = min(whole, key=lambda x: x.distance(q["line"]))
        v = [t.project(Point(c)) for c in q["line"].coords]
        for side in (1, -1):
            strip = lidar.beside(t, min(v), max(v), side)
            if strip is not None and strip.geom_type == "Polygon":
                add(strip, f"track/{'left' if side > 0 else 'right'}/{k}", {}, set(), False)
    return done, missed


def stop_label(q: dict) -> str:
    """A stop point as the window's menu names it: its lines, and its direction when IDFM has one per direction."""
    to = q["toward"][:1] if set(q["modes"]) <= {"metro", "tram"} else []
    return f"Quai {', '.join(q['lines'])}" + (f" vers {to[0]}" if to else "")


def _labels(plats: list[dict], gens: list[dict]) -> None:
    """A name for each platform: its number in OSM, else a letter, where its trains go when IDFM has a stop point for
    each direction (metro, trams), and its lines in a station of several."""
    many = len({tuple(q["lines"]) for q in gens}) > 1
    letters = iter("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
    seen: dict[str, int] = {}
    for p in sorted(plats, key=lambda p: (p["serve"], p["ref"], p["id"])):
        own = [gens[k] for k in p["serve"]]
        ref = p["ref"].replace(";", " et ")
        by_way = all(set(q["modes"]) <= {"metro", "tram"} for q in own)
        to = [t for q in own for t in q["toward"][:1]] if by_way else []
        p["lines"] = sorted({x for q in own for x in q["lines"]})
        if p.get("stop_only"):
            p["label"] = stop_label(own[0])
        else:
            p["label"] = ("Quai" if by_way and to else f"Quai {ref or next(letters, '')}") \
                + (f" vers {' et '.join(dict.fromkeys(to))}" if to else "") + (f" ({', '.join(p['lines'])})" if many else "")
        seen[p["label"]] = seen.get(p["label"], 0) + 1
        if seen[p["label"]] > 1:
            p["label"] += f", {seen[p['label']]}"


def measure(s: dict, modes: dict[str, str], say=lambda stage, share=None: None) -> tuple[dict, lidar.Cloud, dict]:
    """(tables, points, what the 3D view shows besides the platforms and the ways). say(stage, share done or None)
    follows the work. Every platform keeps its base height along it (its surface, else its rails, else none), and every
    way its profile, so that a height the user gives later (heighten) changes the figures without measuring again."""
    import shapely
    from pyproj import Transformer
    from shapely.geometry import LineString, Point

    to_m = Transformer.from_crs(4326, 2154, always_xy=True).transform
    to_deg = Transformer.from_crs(2154, 4326, always_xy=True).transform
    ids = set(open_platforms(s))
    gens = [{"id": p["id"], "line": LineString([to_m(*q) for q in p["gen"]]), "lines": p["lines"], "toward": p["toward"],
             "modes": sorted({modes[x] for x in p["lines"]})} for p in s["platforms"] if p["id"] in ids]
    if not gens:
        raise SystemExit("aucun quai à l'air libre : rien à mesurer")
    ents = [{**e, "n": k, "xy": to_m(e["lon"], e["lat"])} for k, e in enumerate(s["entrances"], 1)]
    ents = [e for e in ents if min(q["line"].distance(Point(e["xy"])) for q in gens) <= ENTRANCE_M]
    xy = np.array([c for q in gens for c in q["line"].coords] + [e["xy"] for e in ents])
    x0, y0 = (math.floor(v) for v in xy.min(0) - MARGIN_M)
    x1, y1 = (math.ceil(v) for v in xy.max(0) + MARGIN_M)
    box = (x0, y0, x1, y1)
    c = [to_deg(x, y) for x in (x0, x1) for y in (y0, y1)]
    ll = (min(p[0] for p in c), min(p[1] for p in c), max(p[0] for p in c), max(p[1] for p in c))

    tiles = lidar.tile_names(*box)
    with ThreadPoolExecutor(1) as pool:  # OSM is read while the tiles come
        job = pool.submit(lidar.osm_cut, SOURCES["osm"].path, ll)
        files = []
        for k, t in enumerate(tiles, 1):
            of = f" ({k} sur {len(tiles)})" if len(tiles) > 1 else ""
            say(f"téléchargement de la dalle IGN {t}{of}", 0.0)
            files.append(lidar.fetch(t, say=lambda a, b, of=of, t=t: say(
                f"téléchargement de la dalle IGN {t}{of} : {a / 1e6:.0f} sur {b / 1e6:.0f} Mo", a / b if b else None)))
        say("lecture d'OpenStreetMap")
        osm = job.result()
    lidar.trim(keep=tuple(files))
    say("lecture des points")
    cloud = lidar.crop(files, *box)
    say(f"mesure sur {len(cloud) / 1e6:.1f} millions de points".replace(".", ","))

    pos = {i: to_m(v[0], v[1]) for i, v in osm["nodes"].items()}
    reader = lidar.Reader(cloud)
    line = {w["id"]: LineString([pos[r] for r in w["refs"]]) for w in osm["ways"] if len(w["refs"]) > 1}
    tags = {w["id"]: w["tags"] for w in osm["ways"]}
    refs = {w["id"]: w["refs"] for w in osm["ways"]}
    rails = [i for i, t in tags.items() if t.get("railway") in RAIL_TAGS and i in line and not in_tunnel(t)]

    plats, missed = _platforms(osm, pos, cloud, gens, box)
    from shapely.ops import linemerge

    ways = [LineString([pos[r] for r in w["refs"]]) for w in osm["ways"]
            if w["tags"].get("railway") in RAIL_TAGS and not in_tunnel(w["tags"]) and len(w["refs"]) > 1]
    merged = linemerge(ways) if ways else None
    whole = list(getattr(merged, "geoms", [merged])) if merged is not None else []
    # the platforms not measured stay, without a height: the user can give theirs (a roof hides it, say), and so does
    # a stop point no platform serves, along its generated platform
    cands = [{**p, "candidate": True} for p in missed]
    for k, q in enumerate(gens):
        if any(k in p["serve"] for p in plats + cands):
            continue
        t = min(whole, key=lambda x: x.distance(q["line"]), default=None)
        t = t if t is not None and t.distance(q["line"]) < 5 else None
        v = [t.project(Point(c)) for c in q["line"].coords] if t is not None else [0.0]
        cands.append({"id": f"stop/{q['id']}", "ref": "", "name": "", "drawn": False, "g": q["line"].buffer(4), "track": t,
                      "refs": set(), "serve": [k], "side": 1, "lo": min(v), "hi": max(v), "off": 0.0, "candidate": True,
                      "stop_only": True, "why": "aucun quai dessiné ni vu"})
    for p in cands:  # their rails, when seen: a height given later follows their slope
        p["coef"] = None
        if p["track"] is not None and p["hi"] - p["lo"] > 10:
            at, z = lidar.rail_height(cloud, p["track"], p["lo"], p["hi"])
            if len(at) >= 3:
                p["coef"] = np.polyfit(at, z, 1).tolist()
    _labels(plats + cands, gens)
    plats.sort(key=lambda p: (p["serve"], p["label"]))
    every = plats + cands

    def base(p: dict, q) -> float | None:
        """The platform's base height at a point: its surface where measured, its rails, or None."""
        if p["coef"] is None:
            return None
        if p["track"] is None:
            return p["z"]
        return float(np.polyval(p["coef"], min(max(p["track"].project(Point(q)), p["lo"]), p["hi"])))

    def outline(p: dict) -> list:
        """The edge people board from, Lambert-93, with the base height of each point (None: unknown)."""
        if p["track"] is None:
            return [[round(c[0], 2), round(c[1], 2), None] for c in p["g"].exterior.coords[:: max(1, len(p["g"].exterior.coords) // 8)]]
        if p.get("stop_only"):
            pts = [p["track"].interpolate(v) for v in np.linspace(p["lo"], p["hi"], max(2, round((p["hi"] - p["lo"]) / 5) + 1))]
            return [[round(c.x, 2), round(c.y, 2), base(p, c)] for c in pts]
        return [[round(a, 2), round(b, 2), None if p["coef"] is None else round(h, 2)] for a, b, h in
                lidar.edge(p["track"], p["lo"], p["hi"], p["side"], p["off"], p["coef"] or [0.0])]

    plat_rows = [{"platform": p["id"], "label": p["label"], "lines": p["lines"], "stops": [gens[k]["id"] for k in p["serve"]],
                  "z": p.get("z"), "z_range": p.get("range"), "length_m": p["hi"] - p["lo"], "rail_z": p.get("rail"),
                  "above_rail_m": p.get("above_rail"), "points": p.get("points", 0), "sd_m": p.get("sd"),
                  "how": "candidate" if p.get("candidate") else "rails" if not p["points"] else "drawn" if p["drawn"] else "beside",
                  "base": None if p["coef"] is None else "rails" if p.get("candidate") else "surface", "edge": outline(p),
                  **({"why": p["why"]} if p.get("candidate") else {})} for p in every]

    # Between the entrances and the platforms
    paths = lidar.Paths(osm, pos, reader, box)
    snap = {e["id"]: paths.attach(e["id"], e["xy"]) for e in ents}
    paths.read()
    covered = defaultdict(set)  # vertex -> the kinds of its segments: one only under cover is no way onto a platform
    for _, a, b, kind in paths.segs:
        covered[a].add(kind)
        covered[b].add(kind)
    goals = []
    for p in every:
        near = {v for v in paths.z if v not in snap and (v in p["refs"] or p["g"].distance(Point(paths.xy[v])) < lidar.ARRIVE_M)}
        if p["coef"] is None:  # no height to check against
            goals.append({v for v in near if v in p["refs"] or covered[v] != {"covered"}})
        else:
            goals.append({v for v in near if abs(paths.z[v] - base(p, paths.xy[v])) < (1.5 if v in p["refs"] else 0.7)
                          or (p.get("candidate") and covered[v] != {"covered"})})
    ent_rows, acc_rows = [], []
    for e in ents:
        k = e["id"]
        z0 = paths.z.get(k) if snap[k] is not None else None
        if z0 is None:
            for r in (1.0, 2.0, 4.0):
                v = reader.at(np.array([e["xy"]]), r)[0]
                if not np.isnan(v):
                    z0 = float(v)
                    break
        here = next((float(v) for r in (1.5, 3.0) if not np.isnan(v := reader.at(np.array([e["xy"]]), r)[0])), z0)
        ent_rows.append({"entrance": k, "n": e["n"], "name": e["name"], "kind": e["kind"], "z": z0, "to_footway_m": snap[k],
                         "xy": [round(e["xy"][0], 2), round(e["xy"][1], 2)], "z_point": here,
                         "joins": [round(c, 2) for c in (paths.xy[k] if snap[k] is not None else e["xy"])]})
        if z0 is None:
            continue
        for p, goal in zip(every, goals):
            row = {"entrance": k, "n": e["n"], "name": e["name"], "platform": p["id"], "label": p["label"], "z0": z0}
            r = paths.route(k, goal) if snap[k] is not None and k in paths.z and goal else None
            far = lidar.DETOUR[0] * p["g"].distance(Point(e["xy"])) + lidar.DETOUR[1]
            if r is not None and r["length"] > far:
                r = None
            if r is None or r["guess"]:
                b = base(p, e["xy"])
                acc_rows.append({**row, "how": "unseen" if r else "no path", "base_end": b, "net_m": None if b is None else b - z0,
                                 "up_m": None, "down_m": None})
                continue
            b = base(p, r["xy"][-1])
            z = r["z"] + ([b] if b is not None else [])
            up, down = lidar.climb(z) if b is not None else (None, None)
            acc_rows.append({**row, "how": "path", "base_end": b, "net_m": None if b is None else z[-1] - z0, "up_m": up,
                             "down_m": down, "path_m": r["length"], "unseen_m": r["unseen"], "ways": r["ways"],
                             "profile": [round(v, 2) for v in r["z"]], "route": [[round(a, 1), round(c, 1)] for a, c in r["xy"]]})

    # Stairs
    def within(i: int) -> bool:
        return all(x0 < pos[r][0] < x1 and y0 < pos[r][1] < y1 for r in refs[i])

    stair_rows = []
    for i, t in tags.items():
        if t.get("highway") != "steps" or i not in paths.tags or not within(i):
            continue
        z = [paths.z.get(refs[i][0]), paths.z.get(refs[i][-1])]
        if None in z:
            continue
        n = t.get("step_count") or t.get("est_step_count")
        stair_rows.append({"way": f"way/{i}", "name": t.get("name", ""), "z_low": min(z), "z_high": max(z),
                           "rise_m": abs(z[1] - z[0]), "length_m": line[i].length, "steps_osm": int(n) if n and n.isdigit() else None})

    # Bridges over tracks and streets, underpasses under tracks
    over_rows, under_rows, marks = [], [], []
    ways = [i for i, t in tags.items() if i in line and (i in rails or t.get("highway") in lidar.FOOT)]
    flat = [j for j in ways if tags[j].get("bridge") in (None, "no") and tags[j].get("tunnel") in (None, "no")]
    for i in ways:
        if tags[i].get("bridge") in (None, "no"):
            continue
        for j in flat:
            if set(refs[i]) & set(refs[j]) or not line[i].intersects(line[j]):
                continue
            if c := lidar.crossing(cloud, reader, line[i], line[j], j in rails):
                over_rows.append({"bridge": f"way/{i}", "carries": tags[i].get("highway") or tags[i]["railway"],
                                  "over": f"way/{j}", "over_what": tags[j].get("name") or tags[j].get("highway") or tags[j]["railway"],
                                  "top_z": c["top"], "below_z": c["below"], "height_m": c["height"], "gap_m": c["gap"]})
                marks.append({"kind": "bridge", "p": [c["xy"][0] - x0, c["xy"][1] - y0], "low": c["below"], "high": c["top"],
                              "rough": c["gap"] > 6 and j not in rails})
    for i in ways:
        if i not in paths.tunnels or i in rails:
            continue
        za, zb = paths.z.get(refs[i][0]), paths.z.get(refs[i][-1])
        if za is None or zb is None or any(paths._guessed(k) for k in paths.unseen if k[0] == i):
            continue
        for j in rails:
            q = line[i].intersection(line[j])
            if q.is_empty:
                continue
            q = q.centroid
            floor = float(np.interp(line[i].project(q), [0, line[i].length], [za, zb]))
            at = line[j].project(q)
            _, rz = lidar.rail_height(cloud, line[j], max(0, at - 10), at + 10)
            if len(rz):
                under_rows.append({"underpass": f"way/{i}", "name": tags[i].get("name", ""), "under": f"way/{j}",
                                   "floor_z": floor, "floor_ends": [za, zb], "rail_z": float(np.median(rz)),
                                   "below_rail_m": float(np.median(rz)) - floor})
                marks.append({"kind": "underpass", "p": [q.x - x0, q.y - y0], "low": floor, "high": float(np.median(rz))})

    man = lidar.manifest()
    tables = {"platforms": plat_rows, "entrances": ent_rows, "access": acc_rows, "stairs": stair_rows, "bridges": over_rows,
              "underpasses": under_rows, "not_measured": [{"platform": p["id"], "label": p["label"], "why": p["why"]} for p in cands],
              # the tracks in the open air, for the underpasses the user marks: which accesses cross them
              "tracks": [[[round(x, 1), round(y, 1)] for x, y in g.coords] for t in whole
                         if not (g := t.simplify(0.5).intersection(shapely.box(*box))).is_empty and g.geom_type == "LineString"]}
    shapes = {"entrances": [{"n": r["n"], "name": r["name"], "z": r["z"], "zq": r["z_point"],
                             "p": [r["joins"][0] - x0, r["joins"][1] - y0], "q": [r["xy"][0] - x0, r["xy"][1] - y0]}
                            for r in ent_rows if r["z"] is not None],  # where IDFM puts it, and where it joins a footway
              "marks": marks}
    facts = {"station": s["name"], "slug": s["slug"], "version": VERSION, "box_lambert93": box, "points": len(cloud),
             "osm": SOURCES["osm"].path.name, "flown": sorted({man[t]["flown_to"] for t in tiles}),
             "tiles": [{k: man[t][k] for k in ("tile", "sha256", "flown_from", "flown_to", "edition")} for t in tiles]}
    return {"tables": tables, "facts": facts}, cloud, shapes


# --------------------------------------------------------------------------- #
# Heights given by hand
# --------------------------------------------------------------------------- #
def heighten(m: dict, hand: list[dict]) -> dict:
    """The measures with the platform heights the user gave (marks): the platform takes the height clicked where it
    was clicked, sloping along it with its surface or its rails as measured (flat when neither is known), and the
    differences and the ways' ups and downs follow. A platform still without a height is left out of the tables.
    An underpass the user marked (its floor): an access whose way the laser doesn't see all of, and whose straight line
    from the entrance to the platform crosses a track, goes down to that floor and up again (crossing)."""
    import copy

    m = copy.deepcopy(m)
    t = m["tables"]
    by = {p["platform"]: p for p in t["platforms"]}
    shift = {}
    unders = [k for k in hand if k.get("kind") == UNDERPASS]
    ways = t.setdefault("platform_ways", {})
    for k in hand:  # the trains a platform serves, as the user says
        if k.get("kind") == DIRECTION and k["platform"] in by:
            ways[k["platform"]] = {"dirs": [v for v in k.get("value", "").split(";") if v], "how": "user"}
    for k in hand:
        if k.get("kind") in (UNDERPASS, DIRECTION):
            continue
        p = by.get(k["platform"])
        if p is None and not k["platform"]:  # a first mark: the platform nearest the point clicked, within 15 m
            p = min((q for q in by.values() if q["edge"]), default=None,
                    key=lambda q: min(math.hypot(e[0] - k["x"], e[1] - k["y"]) for e in q["edge"]))
            if p is not None and min(math.hypot(e[0] - k["x"], e[1] - k["y"]) for e in p["edge"]) > 15:
                p = None
        if p is None or not p["edge"]:
            continue
        e = min(p["edge"], key=lambda e: math.hypot(e[0] - k["x"], e[1] - k["y"]))
        shift[p["platform"]] = (k["z"], None if e[2] is None else k["z"] - e[2])
        p["mark"] = {"x": k["x"], "y": k["y"], "z": k["z"]}

    def at(pid: str, b: float | None) -> float | None:
        if pid not in shift:
            return b
        z, d = shift[pid]
        return z if d is None or b is None else b + d

    for pid in shift:
        p = by[pid]
        p["edge"] = [[x, y, round(at(pid, b), 2)] for x, y, b in p["edge"]]
        zs = [e[2] for e in p["edge"]]
        p.update(z=zs[len(zs) // 2], z_range=[min(zs), max(zs)], measured_how=p["how"], how="marked")
    gone = {pid for pid, p in by.items() if p["how"] == "candidate"}
    t["platforms"] = [p for p in t["platforms"] if p["platform"] not in gone]
    t["not_measured"] = [x for x in t["not_measured"] if x["platform"] in gone]
    rows = []
    for r in t["access"]:
        if r["platform"] in gone:
            continue
        if r["platform"] in shift:
            end = at(r["platform"], r["base_end"])
            r["net_m"] = end - r["z0"]
            if r.get("profile"):
                r["up_m"], r["down_m"] = lidar.climb(r["profile"] + [end])
        rows.append(r)
    t["access"] = rows
    crossing(t, unders)
    m["unders"] = [{"x": k["x"], "y": k["y"], "z": k["z"]} for k in unders]
    return m


def crossing(t: dict, unders: list[dict]) -> None:
    """Underpasses the user marked: an access not seen whole whose entrance is across a track from its platform goes
    down to the floor of the nearest one (to the middle of the straight line) and up again."""
    if not unders or not t.get("tracks"):
        return
    from shapely.geometry import LineString, Point

    tracks = [LineString(c) for c in t["tracks"] if len(c) > 1]
    ents = {e["entrance"]: e for e in t["entrances"]}
    by = {p["platform"]: p for p in t["platforms"]}
    for r in t["access"]:
        e, p = ents.get(r["entrance"]), by.get(r["platform"])
        if r["how"] == "path" or r["net_m"] is None or e is None or p is None or not e.get("xy") or not p["edge"]:
            continue
        a = Point(e["xy"])
        q = min(p["edge"], key=lambda c: a.distance(Point(c[:2])))
        line = LineString([e["xy"], q[:2]])
        if not any(line.crosses(x) or line.intersects(x) for x in tracks):
            continue
        mid = line.interpolate(0.5, normalized=True)
        u = min(unders, key=lambda k: mid.distance(Point(k["x"], k["y"])))
        z0, z1 = r["z0"], r["z0"] + r["net_m"]
        if u["z"] >= min(z0, z1):  # not under both ends: no dip to count
            continue
        r.update(how="underpass", down_m=z0 - u["z"], up_m=z1 - u["z"], under_z=u["z"])


def view_parts(m: dict) -> dict:
    """What the 3D view shows of the platforms, the ways and the user's heights, from the measures (heightened):
    coordinates from the box's corner. And the platforms one may give a height to (the right click)."""
    x0, y0 = m["stamp"]["box_lambert93"][:2]
    t = m["tables"]
    ends = {(r["entrance"], r["platform"]): r for r in t["access"]}
    by = {p["platform"]: p for p in t["platforms"]}
    routes = []
    for r in t["access"]:
        p = by.get(r["platform"])
        if r["how"] != "path" or p is None or r["up_m"] is None:
            continue
        end = r["z0"] + r["net_m"]
        zs, xy = r["profile"] + [end], r["route"] + [r["route"][-1]]
        routes.append({"n": r["n"], "from": r["name"], "to": r["label"], "up": round(r["up_m"], 1), "down": round(r["down_m"], 1),
                       "net": round(r["net_m"], 1), "pts": [[round(a - x0, 2), round(b - y0, 2), z] for (a, b), z in zip(xy, zs)]})
    del ends
    plats = [{"id": p["platform"], "label": p["label"], "z": p["z"], "range": p["z_range"], "roof": p["how"] == "rails",
              "pts": [[x - x0, y - y0, z] for x, y, z in p["edge"]]} for p in t["platforms"]]
    pins = [{"p": [p["mark"]["x"] - x0, p["mark"]["y"] - y0], "z": p["mark"]["z"], "label": p["label"]}
            for p in t["platforms"] if p.get("mark")]
    pins += [{"p": [k["x"] - x0, k["y"] - y0], "z": k["z"], "label": "passage souterrain", "under": True}
             for k in m.get("unders", [])]
    ways = t.get("platform_ways", {})
    for q in plats:
        q["way"] = way_label(t, q["id"])
    choices = [{"id": p["platform"], "label": p["label"], "z": p["z"], "lines": p.get("lines", []),
                "dirs": ways.get(p["platform"], {}).get("dirs", []),
                "edge": [[x - x0, y - y0] for x, y, _ in p["edge"][:: max(1, len(p["edge"]) // 12)]]} for p in t["platforms"]] + \
              [{"id": x["platform"], "label": x["label"], "z": None} for x in t["not_measured"]]
    return {"platforms": plats, "routes": routes, "pins": pins, "choices": choices, "directions": t.get("directions", [])}


def way_label(t: dict, pid: str) -> str:
    """Which trains a platform serves, in words, line by line: "" where its stop point is one way already (metro,
    tram). « sens à préciser » for a line not guessed (A, B) until the user says."""
    w = t.get("platform_ways", {}).get(pid)
    if not w:
        return ""
    names = {o["key"]: o for o in t.get("directions", [])}
    lines = sorted({names[k]["line"] for k in w["dirs"] if k in names} | set(w.get("unknown", [])))
    many = len(lines) > 1
    parts = []
    for x in lines:
        ks = [names[k] for k in w["dirs"] if k in names and names[k]["line"] == x]
        text = "les deux sens" if len(ks) > 1 else "trains " + ks[0]["label"] if ks else \
            "aucun train" if w["how"] == "user" else "sens à préciser"
        parts.append((f"{x} " if many else "") + text)
    guessed = w["how"] == "guess" and w["dirs"]
    return (" · ".join(parts) or "aucun train") + (", deviné" if guessed else "")


# --------------------------------------------------------------------------- #
# What is written
# --------------------------------------------------------------------------- #
def view(path: Path, name: str, cloud: lidar.Cloud, box: tuple, over: dict) -> None:
    """The 3D page: the points (16-bit centimetres, class, intensity), the aerial photograph and the measures."""
    import requests

    x0, y0, x1, y1 = box
    if len(cloud) > MAX_POINTS:  # plants first
        plant = np.isin(cloud.c, (3, 4, 5))
        keep = max(0.05, 1 - (len(cloud) - MAX_POINTS) / max(plant.sum(), 1))
        cloud = cloud.where(~plant | (np.random.default_rng(0).random(len(cloud)) < keep))
    z0 = float(np.floor(np.percentile(cloud.z, 0.01))) - 2
    cloud = cloud.where((cloud.z > z0) & (cloud.z < z0 + 650))
    n, top = len(cloud), max(np.percentile(cloud.i, 98), 1)
    q = np.empty(n * 8, dtype=np.uint8)
    xyz = np.c_[cloud.x - x0, cloud.y - y0, cloud.z - z0]
    q[: n * 6] = np.round(xyz * 100).clip(0, 65535).astype("<u2").reshape(-1).view(np.uint8)
    q[n * 6 : n * 7] = cloud.c
    q[n * 7 :] = (np.sqrt(np.clip(cloud.i / top, 0, 1)) * 255).astype(np.uint8)
    k = min(5.0, 4000 / max(x1 - x0, y1 - y0))  # pixels a metre
    photo = ""
    try:
        r = requests.get(ORTHO, timeout=30, params={
            "SERVICE": "WMS", "VERSION": "1.3.0", "REQUEST": "GetMap", "LAYERS": "ORTHOIMAGERY.ORTHOPHOTOS", "STYLES": "",
            "FORMAT": "image/jpeg", "CRS": "EPSG:2154", "BBOX": f"{x0},{y0},{x1},{y1}", "WIDTH": round((x1 - x0) * k),
            "HEIGHT": round((y1 - y0) * k)})
        if r.ok and r.headers["content-type"] == "image/jpeg":
            photo = base64.b64encode(r.content).decode()
    except requests.RequestException:
        pass  # the page colours by height instead
    data = {"name": name, "n": n, "size": [x1 - x0, y1 - y0], "origin": [x0, y0, z0], "photo": photo, **over}
    import html

    page = VIEWER.read_text().replace("{{NAME}}", html.escape(name))
    page = page.replace("/*DATA*/null", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
    page = page.replace("/*POINTS*/", base64.b64encode(gzip.compress(q.tobytes(), 5)).decode())
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".part")
    tmp.write_text(page)
    tmp.replace(path)


def page(path: Path) -> bytes:
    """A cached 3D page in today's template (the points and figures it holds kept): the view's changes show without
    measuring the stations again."""
    import re

    old = path.read_text()
    data = re.search(r"^const D = (\{.*\});$", old, re.M)
    pts = re.search(r'<script id="pts" type="application/octet-stream">([^<]*)</script>', old)
    if not data or not pts:
        return old.encode()
    import html

    name = json.loads(data.group(1))["name"]
    new = VIEWER.read_text().replace("{{NAME}}", html.escape(name)).replace("/*DATA*/null", data.group(1))
    return new.replace("/*POINTS*/", pts.group(1)).encode()


def directions(s: dict, d: dict, to_m) -> list[dict]:
    """The two ways of each line at the station's stop points that serve both (RER, Transilien: IDFM's metro and tram
    stop points are one a direction already): its termini (IDFM's « toward », those on the line's route), split by the
    side they lie on, and a rough way there, Lambert-93 (dx, dy) of length 1 (platform_ways takes only its sense along
    each platform's track)."""
    by_slug = {x["slug"]: x for x in d["stations"]}
    by_name = {x["name"]: x for x in d["stations"]}
    here = np.array(to_m(s["lon"], s["lat"]))

    def unit(x: dict) -> np.ndarray:
        v = np.array(to_m(x["lon"], x["lat"])) - here
        return v / max(np.hypot(*v), 1e-9)

    out = []
    for p in s["platforms"]:
        lines = [x for x in p["lines"] if d["lines"][x]["mode"] in ("rer", "transilien")]
        for x in lines:
            if any(o["line"] == x for o in out):
                continue
            route = {st for sg in d["lines"][x]["segments"] for st in sg["stations"]}
            near = [st[i + k] for sg in d["lines"][x]["segments"] if s["slug"] in (st := sg["stations"])
                    for i in [st.index(s["slug"])] for k in (-1, 1) if 0 <= i + k < len(st)]
            ends = []
            for t in p["toward"]:
                hit = by_name.get(t) or next((x2 for n2, x2 in by_name.items() if t in n2), None)
                if hit is not None and hit["slug"] != s["slug"] and (hit["slug"] in route or len(p["lines"]) == 1):
                    ends.append((t, hit))
            ref = [unit(by_slug[n]) for n in near[:1]] or [unit(h) for _, h in ends[:1]]
            if not ref:
                continue
            v0 = ref[0]
            for side in (1, -1):
                names = [t for t, h in ends if (unit(h) @ v0 >= 0) == (side > 0)]
                nb = next((by_slug[n] for n in near if (unit(by_slug[n]) @ v0 >= 0) == (side > 0)), None)
                if not names and nb is None:
                    continue
                out.append({"key": f"{x}{'+' if side > 0 else '-'}", "line": x,
                            "label": "vers " + (", ".join(names) if names else nb["name"]),
                            "v": [round(float(c), 4) for c in side * v0]})
    return out


def platform_ways(plats: list[dict], dirs: list[dict], tracks: list) -> dict[str, dict]:
    """Which of the station's directions each platform serves, guessed: trains run on the left on the SNCF's lines, so a
    platform with every track beside it on its right serves the way it faces, with every track on its left the other,
    with tracks on both sides (an island) both. The way is the direction's sense along the platform's own track. Lines A
    and B are not guessed (NO_GUESS), nor a platform without a track beside it: their lines go in "unknown"."""
    from shapely.geometry import LineString, Point
    from shapely.ops import nearest_points

    lines = [LineString(c) for c in tracks if len(c) > 1]
    out = {}
    for p in plats:
        own = [o for o in dirs if o["line"] in p["lines"]]
        if not own or len(p["edge"]) < 2:
            continue
        a, b = np.array(p["edge"][0][:2]), np.array(p["edge"][-1][:2])
        along = (b - a) / max(np.hypot(*(b - a)), 1e-9)
        mid = p["edge"][len(p["edge"]) // 2]
        here = Point(mid[:2])
        near = [nearest_points(t, here)[0] for t in lines if t.distance(here) < BESIDE_M]
        keys, unknown = [], []
        for o in own:
            sense = float(np.array(o["v"]) @ along)
            if o["line"] in NO_GUESS or not near or abs(sense) < 0.2:
                unknown.append(o["line"])
                continue
            v = along * np.sign(sense)
            side = [np.sign(v[0] * (here.y - q.y) - v[1] * (here.x - q.x)) for q in near]  # > 0: the platform on its left
            if all(c > 0 for c in side) or (any(c > 0 for c in side) and any(c < 0 for c in side)):
                keys.append(o["key"])
        out[p["platform"]] = {"dirs": keys, "how": "guess", "unknown": sorted(set(unknown))}
    return out


def run(slug: str, say=lambda stage, share=None: None) -> dict:
    """Measure a station and write its measures and its 3D view in OUT (the heights the user gave applied to the view
    and to what is returned, the file keeping the measures as measured)."""
    d = json.loads((PROCESSED / "station_access.json").read_text())
    s = next((x for x in d["stations"] if x["slug"] == slug), None)
    if s is None:
        raise SystemExit(f"pas de station {slug!r}")
    m, cloud, shapes = measure(s, {k: v["mode"] for k, v in d["lines"].items()}, say)
    from pyproj import Transformer

    m["tables"]["directions"] = directions(s, d, Transformer.from_crs(4326, 2154, always_xy=True).transform)
    m["tables"]["platform_ways"] = platform_ways(m["tables"]["platforms"], m["tables"]["directions"], m["tables"]["tracks"])
    say("vue en 3D")
    hand = heighten({"tables": m["tables"], "stamp": m["facts"]}, marks(slug))
    view(OUT / f"{slug}.html", s["name"], cloud, m["facts"]["box_lambert93"], {**shapes, **view_parts(hand)})
    t = m["tables"]
    seen = [r for r in t["access"] if r["how"] == "path"]
    head = {"platform_z": {r["label"]: r["z"] for r in t["platforms"] if r["z"] is not None}, "pairs": len(t["access"]),
            "pairs_with_a_path": len(seen),
            "climb_max_m": max((max(r["up_m"], r["down_m"]) for r in seen if r["up_m"] is not None), default=None)}
    record(slug, head, t, folder=OUT, **m["facts"])  # last: the station is done
    return heighten(json.loads((OUT / f"{slug}.json").read_text()), marks(slug))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("station", help="slug, as in the station page's address")
    ap.add_argument("--progress", action="store_true", help="one JSON line per step (the local server reads them)")
    a = ap.parse_args()
    last = [None]

    def say(stage: str, share: float | None = None) -> None:
        if a.progress:
            key = (stage.split(" : ")[0], None if share is None else int(share * 50))
            if key != last[0]:
                last[0] = key
                print(json.dumps({"stage": stage, "share": share}, ensure_ascii=False), flush=True)
        elif share is None:
            print(stage, flush=True)

    r = run(a.station, say)
    if a.progress:
        return
    for title, cols in (("platforms", ["label", "how", "z", "z_range", "above_rail_m", "length_m", "points"]), ("not_measured", ["platform", "why"]),
                        ("entrances", ["n", "name", "z", "to_footway_m"]),
                        ("access", ["n", "name", "label", "how", "net_m", "up_m", "down_m", "path_m", "unseen_m"]),
                        ("stairs", ["way", "rise_m", "length_m", "steps_osm"]),
                        ("bridges", ["bridge", "carries", "over_what", "height_m", "gap_m"]),
                        ("underpasses", ["underpass", "under", "floor_z", "below_rail_m"])):
        if r["tables"][title]:
            print(f"\n{title}")
        for row in r["tables"][title]:
            print("  " + "  ".join(f"{c} {row[c]:.2f}" if isinstance(row.get(c), float) else f"{c} {row.get(c)}" for c in cols))
    print(f"\n3D view: {OUT / a.station}.html")


if __name__ == "__main__":
    main()
