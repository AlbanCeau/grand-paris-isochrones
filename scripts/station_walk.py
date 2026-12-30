"""A walk through a station, from its outline in OpenStreetMap: entrance to platform, a few hundred paths.

IDFM's entrance pathways are the straight line x 1.2 at 0.94 m/s (ticket #47). This draws another estimate, by
station (STATIONS), from the user's assumptions (2026-12-19):
- the concourses (hall, underpass, footbridge: one walkable area per level) from the station building, the
  indoor areas and corridors and the footways of that level (widened to 5 m). The platforms (level 0) between
  their mapped edges (railway=platform_edge) or as mapped areas.
- the stairs: OSM's steps between two of these levels. A flight's height is its step count x STEP_M when OSM
  gives one (and the station's config says to use it), else the levels it spans x the flight height
  (M_PER_FLIGHT, adjustable on the page). It takes its height x S_PER_M (the access rule's figures, depth.py):
  only its climb counts, not its horizontal length. Stairs and escalators count in both directions.
- the entrances: IDFM's. Each walks in a straight line at street level to its concourse, with the flights the
  config gives it on the way (Saint-Quentin: one down into the hall).
- trains are full length and any point of a platform lets one board (the user, 2026-12-19: Paris platforms
  aren't overbuilt): the time to a platform is to its nearest point. A train may leave from any of the
  entrance's platforms: the page gives each, and their median.
- points spread in every area, joined when the straight line between them stays inside: shortest paths on that
  graph, walked at the reference pedestrian's speed (config.WALK_SPEED_M_S).

uv run python scripts/station_walk.py [slug ...]  ->  outputs/station_walk/<slug>.html
"""

from __future__ import annotations

import json
import math
import statistics
import sys
import zipfile

import numpy as np
import osmium
from shapely import prepared
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import nearest_points, unary_union

from idf_transit.config import OUTPUTS, PROCESSED, RAW, SOURCES, WALK_SPEED_M_S
from idf_transit.depth import M_PER_FLIGHT, S_PER_M

STEP_M = 0.17  # the rise of one step
R_OSM = 0.005  # degrees of latitude around the stop for the extract
SEED, N_AREA, N_PLAT, LINK_M = 7, 320, 70, 12.0

STATIONS = {
    "saint-quentin-en-yvelines": {
        "name": "Saint-Quentin en Yvelines - Montigny-le-Bretonneux", "stop": "IDFM:monomodalStopPlace:461504",
        # the hall (the station building is underground) and the underpass under the tracks
        "areas": {"-1": {"ids": [246165306], "indoor": True, "foot": True, "anchor": [246165306]}},
        "platforms": [{"name": "Quai voies 2b et A", "short": "2b, A", "edges": ("2b", "A")},
                      {"name": "Quai voies B et 1B", "short": "B, 1B", "edges": ("B", "1B")},
                      {"name": "Quai voies 1 et 2", "short": "1, 2", "way": 87823541}],
        "count_steps": False,  # the user's assumption: two flights, each the access rule's flight
        "entrance": {"default": {"area": "-1", "flights": [{"levels": 1}]}},
        "intro": "La salle est souterraine, sous le parvis, et un passage passe sous les voies. Deux volées "
                 "d'escaliers : on descend de la rue dans la salle, on remonte du passage au quai.",
    },
    "saint-cloud": {
        "name": "Saint-Cloud", "stop": "IDFM:monomodalStopPlace:43196",
        # the hall and the footbridge over the tracks (level 1), the tunnel from rue Dailly (level -1)
        "areas": {"1": {"ids": [655247215, 1002630285, 655247214, 655247217], "indoor": False, "foot": True,
                        "anchor": [655247215]},
                  "-1": {"ids": [655247199, 655247195], "indoor": False, "foot": True, "anchor": [655247199]}},
        "platforms": [{"name": "Quai voies A et 1", "short": "A, 1", "way": 655247207}, {"name": "Quai voies B et 2", "short": "B, 2", "way": 655247211}],
        "count_steps": True,
        "entrance": {
            # av. Pozzo di Borgo: the stairs of rue Alexandre Coutureau (40 steps) up to the hall
            "IDFM:StopPlaceEntrance:50170213": {"area": "1", "flights": [{"way": 264081206}]},
            # rue Dailly: level with the tunnel
            "IDFM:StopPlaceEntrance:50170781": {"area": "-1", "flights": []},
        },
        "intro": "La salle est au niveau de la rue, au-dessus de la tranchée, et une passerelle passe au-dessus "
                 "des voies : on descend de la passerelle au quai. De la rue Dailly, un tunnel mène à une tour "
                 "d'escaliers qui monte à la salle. Les hauteurs viennent du nombre de marches dans "
                 "OpenStreetMap, à 17 cm la marche, quand il est connu.",
    },
    "pont-cardinet": {
        "name": "Pont Cardinet", "stop": ["IDFM:monomodalStopPlace:45493", "IDFM:480286", "IDFM:480340"],
        # Transilien L: the hall at street level (0), the platform below (-1). Line 14: corridors at -1 and -1.5
        # from its two entrances, its two side platforms at -2 (mapped as lines)
        "areas": {"0": {"ids": [421800231, 995537803], "indoor": True, "foot": True, "anchor": [421800231]},
                  "-1": {"ids": [], "indoor": False, "foot": True, "anchor_way": [885949361, 885949357], "foot_r": 260},
                  "-1.5": {"ids": [], "indoor": False, "foot": True, "anchor_way": [886683578, 886683599],
                           "foot_r": 260}},
        "platforms": [{"name": "Quai de la ligne L", "short": "L", "way": 421800241, "level": -1, "line": "L"},
                      {"name": "Ligne 14 vers Olympiades", "short": "14 vers Olympiades", "way": 886683588, "level": -2, "line": "14", "width": 4},
                      {"name": "Ligne 14 vers Mairie de Saint-Ouen", "short": "14 vers Saint-Ouen",
                       "way": 886683589, "level": -2, "line": "14",
                       "width": 4}],
        "fix_levels": {886683596: "-1.5;-2", 886683598: "-1.5;-2"},  # tagged "-1.5;2"
        "count_steps": True,
        "entrance": {
            "IDFM:StopPlaceEntrance:50170774": {"area": "0", "flights": [], "to": "L"},
            "IDFM:StopPlaceEntrance:50170247": {"area": "0", "flights": [], "to": "L"},
            # line 14: the long stairs from the street (94 and 63 steps) down to the corridors
            "IDFM:StopPlaceEntrance:50148886": {"area": "-1", "flights": [{"way": 885949360}], "to": "14"},
            "IDFM:StopPlaceEntrance:50148654": {"area": "-1", "flights": [{"way": 893351713}], "to": "14"},
        },
        "intro": "Deux gares en une. Ligne L : la salle est au niveau de la rue, le quai en dessous. Ligne 14 : un "
                 "long escalier depuis la rue, des couloirs, puis deux volées jusqu'aux quais. Chaque accès va aux "
                 "quais de sa ligne, comme dans les données d'Île-de-France Mobilités. Les hauteurs viennent du "
                 "nombre de marches dans OpenStreetMap, à 17 cm la marche, quand il est connu.",
    },
}


def extract(slug: str, lat: float, lon: float) -> dict:
    """Nodes, ways (with tags) around the stop, from the regional extract (three passes, cached)."""
    cache = PROCESSED / "station_walk" / f"osm-{slug}.json"
    if cache.exists():
        return json.loads(cache.read_text())
    pbf = str(RAW / "osm" / "ile-de-france-latest.osm.pbf")
    s, n, w, e = lat - R_OSM, lat + R_OSM, lon - 1.5 * R_OSM, lon + 1.5 * R_OSM
    nodes: dict[int, tuple] = {}
    ways: list[dict] = []

    class Nodes(osmium.SimpleHandler):
        def node(self, x):
            if s < x.location.lat < n and w < x.location.lon < e:
                nodes[x.id] = (x.location.lon, x.location.lat)

    class Ways(osmium.SimpleHandler):
        def way(self, x):
            refs = [r.ref for r in x.nodes]
            if any(r in nodes for r in refs):
                ways.append({"id": x.id, "nodes": refs, "tags": dict(x.tags)})

    Nodes().apply_file(pbf)
    Ways().apply_file(pbf)
    need = {r for x in ways for r in x["nodes"] if r not in nodes}

    class More(osmium.SimpleHandler):
        def node(self, x):
            if x.id in need:
                nodes[x.id] = (x.location.lon, x.location.lat)

    More().apply_file(pbf)
    d = {"nodes": {str(k): v for k, v in nodes.items()}, "ways": ways}
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(d))
    return d


def idfm_entrances(stop: str) -> tuple[tuple[float, float], list[dict]]:
    """The stop point's position and its entrances with IDFM's pathway (length, time), from IDFM's feed."""
    import pandas as pd
    with zipfile.ZipFile(SOURCES["gtfs"].path) as z:
        st = pd.read_csv(z.open("stops.txt"), dtype=str).set_index("stop_id")
        pw = pd.read_csv(z.open("pathways.txt"), dtype=str)
    stops = [stop] if isinstance(stop, str) else stop
    pw = pw[pw.to_stop_id.isin(stops)].sort_values("traversal_time", key=lambda s: s.astype(float))
    pw = pw.drop_duplicates("from_stop_id")  # an entrance to both directions' stop points: the shorter
    ents = [{"id": r.from_stop_id, "name": st.at[r.from_stop_id, "stop_name"],
             "lat": float(st.at[r.from_stop_id, "stop_lat"]), "lon": float(st.at[r.from_stop_id, "stop_lon"]),
             "idfm_m": float(r.length), "idfm_s": float(r.traversal_time)} for r in pw.itertuples()]
    ents.sort(key=lambda x: x["id"])  # the station page's order (by IDFM id)
    return (float(st.at[stops[0], "stop_lat"]), float(st.at[stops[0], "stop_lon"])), ents


def _levels(tag: str) -> list[float]:
    try:
        return [float(x) for x in tag.split(";")]
    except ValueError:
        return []


def build(slug: str) -> None:
    cfg = STATIONS[slug]
    (lat0, lon0), ents = idfm_entrances(cfg["stop"])
    osm = extract(slug, lat0, lon0)
    kx, ky = 111_320 * math.cos(math.radians(lat0)), 110_540

    def xy(lon, lat):
        return ((lon - lon0) * kx, (lat - lat0) * ky)

    N = {int(k): xy(*v) for k, v in osm["nodes"].items()}

    def pts(w):
        return [N[r] for r in w["nodes"] if r in N]

    near = [w for w in osm["ways"] if len(pts(w)) >= 2 and min(math.hypot(*p) for p in pts(w)) < 260]
    by_id = {w["id"]: w for w in near}

    # the concourses: one walkable area per level
    areas = {}
    for lv, a in cfg["areas"].items():
        parts = [Polygon(pts(by_id[i])).buffer(0) for i in a["ids"]]
        for w in near:
            t, p = w["tags"], pts(w)
            if w["id"] in a["ids"] or t.get("level", "") != lv:
                continue
            if a["indoor"] and t.get("indoor") in ("area", "corridor", "level") and p[0] == p[-1] and len(p) > 3:
                parts.append(Polygon(p).buffer(0))
            elif a["foot"] and t.get("highway") in ("footway", "pedestrian") and \
                    min(math.hypot(*q) for q in p) < a.get("foot_r", 120):
                parts.append(LineString(p).buffer(2.5))
        g = unary_union(parts)
        if g.geom_type == "MultiPolygon":  # the parts around the anchors
            anchor = unary_union([Polygon(pts(by_id[i])).buffer(0) for i in a.get("anchor", [])]
                                 + [LineString(pts(by_id[i])) for i in a.get("anchor_way", [])])
            g = unary_union([x for x in g.geoms if x.distance(anchor) < 3])
        areas[lv] = g.buffer(0.5).buffer(-0.5)

    # the platforms (level 0)
    edges = {}
    for w in near:
        t = w["tags"]
        if t.get("railway") == "platform_edge":
            for k in (t.get("ref"), t.get("name", "").replace("Voie ", "")):
                if k:
                    edges[k] = pts(w)
    plats = []
    for c in cfg["platforms"]:
        if "edges" in c:
            ea, eb = edges[c["edges"][0]], edges[c["edges"][1]]
            if math.dist(ea[0], eb[0]) > math.dist(ea[0], eb[-1]):
                eb = eb[::-1]
            poly = Polygon(ea + eb[::-1]).buffer(0)
        elif "width" in c:  # a platform mapped as a line
            poly = LineString(pts(by_id[c["way"]])).buffer(c["width"] / 2, cap_style="flat")
        else:
            poly = Polygon(pts(by_id[c["way"]])).buffer(0)
        plats.append({"name": c["name"], "short": c["short"], "poly": poly, "level": float(c.get("level", 0)),
                      "line": c.get("line")})

    def steps_h(t):
        n = t.get("step_count") or t.get("est_step_count")
        return round(int(n) * STEP_M, 2) if cfg["count_steps"] and n and n.isdigit() else None

    # the regions a stair can join: the areas by level, the platforms at level 0
    regions = {f"a{lv}": (float(lv), g) for lv, g in areas.items()}
    regions |= {f"p{i}": (p["level"], p["poly"]) for i, p in enumerate(plats)}
    stairs = []
    for w in near:
        t, p = w["tags"], pts(w)
        lv = _levels(cfg.get("fix_levels", {}).get(w["id"], t.get("level", "")))
        if t.get("highway") != "steps" or len(lv) != 2 or lv[0] == lv[1]:
            continue
        best = None
        for ra, (la, ga) in regions.items():
            for rb, (lb, gb) in regions.items():
                if {la, lb} != set(lv) or ra == rb:
                    continue
                d = ga.distance(Point(p[0])) + gb.distance(Point(p[-1]))
                if best is None or d < best[0]:
                    best = (d, ra, rb, ga, gb)
        if best is None or best[0] > 12:  # escalator feet can lie a few metres from the mapped area
            continue
        _, ra, rb, ga, gb = best
        qa = nearest_points(ga.buffer(-0.5), Point(p[0]))[0]
        qb = nearest_points(gb.buffer(-0.5), Point(p[-1]))[0]
        stairs.append({"id": w["id"], "ends": (ra, rb), "pts": ((qa.x, qa.y), (qb.x, qb.y)), "h": steps_h(t),
                       "levels": abs(lv[0] - lv[1]), "esc": bool(t.get("conveying")), "pair": frozenset(lv)})
    for s in stairs:  # an escalator without a count: the counted stairs between the same levels
        if s["h"] is None:
            hs = [o["h"] for o in stairs if o["pair"] == s["pair"] and o["h"] is not None]
            s["h"] = statistics.median(hs) if hs else None

    # nodes: points in every region, stair ends, entrance landings
    rng = np.random.default_rng(SEED)

    def spread(poly, n, gap):
        out, pp = [], prepared.prep(poly)
        x0, y0, x1, y1 = poly.bounds
        tries = 0
        while len(out) < n and tries < 200_000:
            tries += 1
            q = (rng.uniform(x0, x1), rng.uniform(y0, y1))
            if pp.contains(Point(q)) and all(math.dist(q, o) >= gap for o in out[-400:]):
                out.append(q)
        return out

    nodes, region = [], []

    def add(q, r):
        nodes.append((round(q[0], 2), round(q[1], 2)))
        region.append(r)
        return len(nodes) - 1

    total = sum(g.area for g in areas.values())
    for lv, g in areas.items():
        for q in spread(g.buffer(-0.6), max(20, round(N_AREA * g.area / total)), 2.2):
            add(q, f"a{lv}")
    for i, pl in enumerate(plats):
        for q in spread(pl["poly"].buffer(-0.6), N_PLAT, 3.0):
            add(q, f"p{i}")
    st_edges = [(add(s["pts"][0], s["ends"][0]), add(s["pts"][1], s["ends"][1]), s["h"], s["levels"], s["esc"])
                for s in stairs]
    entr = []
    for e in ents:
        ec = cfg["entrance"].get(e["id"], cfg["entrance"].get("default"))
        g = areas[ec["area"]]
        p = Point(xy(e["lon"], e["lat"]))
        land = p if g.contains(p) else nearest_points(g.buffer(-0.6), p)[0]
        e["street_m"] = round(p.distance(land), 1)
        e["xy"] = (round(p.x, 2), round(p.y, 2))
        e["flights"] = [{"h": steps_h(by_id[f["way"]]["tags"]), "levels": 1} if "way" in f
                        else {"h": None, "levels": f["levels"]} for f in ec["flights"]]
        e["to"] = ec.get("to")
        entr.append(add((land.x, land.y), f"a{ec['area']}"))

    # links: points of the same region within LINK_M, when the straight line stays inside
    prep = {r: prepared.prep(g.buffer(0.3)) for r, (_, g) in regions.items()}
    P = np.array(nodes)
    links = []
    for i in range(len(nodes)):
        d = np.hypot(*(P[i + 1:] - P[i]).T)
        for j in np.nonzero(d < LINK_M)[0] + i + 1:
            if region[i] == region[j] and prep[region[i]].contains(LineString([nodes[i], nodes[j]])):
                links.append((i, int(j), round(float(d[j - i - 1]), 2)))

    def ring(g):
        gs = g.geoms if hasattr(g, "geoms") else [g]
        return [[[round(x, 1), round(y, 1)] for x, y in p.exterior.coords] for p in gs]

    own = {i for a in cfg["areas"].values() for i in a["ids"]}
    bg = {"rail": [], "street": [], "bldg": []}
    for w in near:
        t, p = w["tags"], [[round(x, 1), round(y, 1)] for x, y in pts(w)]
        if t.get("railway") == "rail":
            bg["rail"].append(p)
        elif "building" in t and w["id"] not in own:
            bg["bldg"].append(p)
        elif t.get("highway") and t.get("level", "0") in ("0", "") and t.get("layer", "0") in ("0", ""):
            bg["street"].append(p)
    data = {"nodes": nodes, "links": links, "stairs": st_edges, "entr": entr,
            "plat_of": [int(r[1:]) if r.startswith("p") else -1 for r in region],
            "ents": [{k: e[k] for k in ("name", "idfm_m", "idfm_s", "street_m", "xy", "flights", "to")} for e in ents],
            "areas": [{"level": lv, "ring": ring(g)} for lv, g in sorted(areas.items(), key=lambda kv: float(kv[0]))],
            "plats": [{"name": p["name"], "short": p["short"], "line": p["line"], "ring": ring(p["poly"])}
                      for p in plats], "bg": bg,
            "walk": WALK_SPEED_M_S, "flight_m": M_PER_FLIGHT, "s_per_m": S_PER_M, "n_plats": len(plats)}
    out = OUTPUTS / "station_walk" / f"{slug}.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(PAGE.replace("__DATA__", json.dumps(data, separators=(",", ":"))).replace("__NAME__", cfg["name"])
                   .replace("__INTRO__", cfg["intro"]))
    counted = sum(1 for s in stairs if s["h"] is not None)
    print(f"{slug}: {len(nodes)} points, {len(links)} links, {len(stairs)} stairs ({counted} with a height), "
          f"{len(plats)} platforms -> {out}")


PAGE = r"""<!DOCTYPE html>
<html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__NAME__ : la marche de l'entrée au quai</title>
<style>
body{font:15px/1.45 system-ui,sans-serif;margin:0;color:#222;background:#fafaf8}
main{max-width:1100px;margin:auto;padding:16px}
h1{font-size:22px;margin:.2em 0}
.lay{display:flex;gap:18px;flex-wrap:wrap}
svg{background:#fff;border:1px solid #ddd;flex:1 1 620px;max-width:720px;height:auto}
.side{flex:1 1 320px}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
td,th{padding:4px 6px;border-bottom:1px solid #eee;text-align:right}
td:first-child,th:first-child{text-align:left}
tr.e{cursor:pointer} tr.e:hover,tr.on{background:#fff3c4}
.k{display:inline-block;width:18px;height:18px;border-radius:50%;background:#000;color:#fff;text-align:center;font-size:12px;line-height:18px;font-weight:700}
label{display:block;margin:8px 0 2px} input[type=range]{width:100%}
.note{color:#555;font-size:13px}
</style></head><body><main>
<h1>__NAME__ : la marche de l'entrée au quai</h1>
<p class="note">Une autre estimation que celle d'Île-de-France Mobilités (la ligne droite × 1,2 à 0,94 m/s) : des chemins
tracés d'après les contours d'OpenStreetMap. __INTRO__ Les trains ont toute la longueur du quai : on monte dès qu'on
y pose le pied, le temps d'un quai est celui de son point le plus proche. Un train peut partir de n'importe quel quai
de la ligne : chaque quai, et la médiane. Cliquer un accès montre ses chemins.</p>
<div class="lay">
<svg id="v" viewBox="0 0 10 10"></svg>
<div class="side">
<table id="t"></table>
<p class="note">IDFM : le cheminement déclaré (sans profondeur ici). Quais : de l'accès au point le plus proche de
chaque quai, escaliers compris, au pas du piéton de référence.</p>
<label>Hauteur d'une volée (sans nombre de marches connu) : <b id="hv"></b> m</label><input id="h" type="range" min="2" max="8" step="0.5">
<label>Secondes par mètre de hauteur : <b id="sv"></b></label><input id="s" type="range" min="1" max="6" step="0.5">
<label>Marche : <b id="wv"></b> m/s</label><input id="w" type="range" min="0.8" max="1.6" step="0.01">
<p class="note">Valeurs du modèle : 6 m par volée, 4 s/m (une volée : 24 s), 1,333 m/s. Une volée compte pour son temps
vertical seul. En rouge les escaliers, en orange les escaliers mécaniques.</p>
</div></div>
<p class="note">Contours et escaliers © les contributeurs d'OpenStreetMap. Accès et cheminements : Île-de-France Mobilités.</p>
</main>
<script>
const D = __DATA__;
const svg = document.getElementById("v"), NS = "http://www.w3.org/2000/svg";
const all = D.nodes.concat(D.ents.map(e => e.xy));
let x0 = Math.min(...all.map(p => p[0])) - 25, x1 = Math.max(...all.map(p => p[0])) + 25;
let y0 = Math.min(...all.map(p => p[1])) - 25, y1 = Math.max(...all.map(p => p[1])) + 25;
svg.setAttribute("viewBox", `${x0} ${-y1} ${x1 - x0} ${y1 - y0}`);
const el = (tag, at, parent = svg) => { const e = document.createElementNS(NS, tag);
  for (const k in at) e.setAttribute(k, at[k]); parent.appendChild(e); return e; };
const path = ps => ps.map((p, i) => (i ? "L" : "M") + p[0] + " " + (-p[1])).join("");
for (const p of D.bg.street) el("path", {d: path(p), stroke: "#ddd", "stroke-width": 1.2, fill: "none"});
for (const p of D.bg.bldg) el("path", {d: path(p), stroke: "#ccc", "stroke-width": .5, fill: "#f2f2f2"});
for (const p of D.bg.rail) el("path", {d: path(p), stroke: "#999", "stroke-width": .5, fill: "none"});
for (const p of D.plats) for (const r of p.ring) el("path", {d: path(r) + "Z", fill: "#cfe8c8", stroke: "#5a9e4b", "stroke-width": .4});
for (const a of D.areas) for (const r of a.ring) el("path", {d: path(r) + "Z", fill: +a.level > 0 ? "#dbe7f5" : "#fbeed6",
  "fill-opacity": .85, stroke: +a.level > 0 ? "#6f93c0" : "#d9a441", "stroke-width": .4});
const N = D.nodes, adj = N.map(() => []);
const net = el("g", {stroke: "#a98", "stroke-width": .15, opacity: .5});
for (const [a, b, d] of D.links) { adj[a].push([b, d, -1]); adj[b].push([a, d, -1]);
  el("line", {x1: N[a][0], y1: -N[a][1], x2: N[b][0], y2: -N[b][1]}, net); }
D.stairs.forEach(([a, b, h, lv, esc], i) => { adj[a].push([b, 0, i]); adj[b].push([a, 0, i]);
  el("line", {x1: N[a][0], y1: -N[a][1], x2: N[b][0], y2: -N[b][1], stroke: esc ? "#e67e22" : "#c0392b", "stroke-width": 1.6}); });
const tree = el("g", {stroke: "#1565c0", "stroke-width": .9, fill: "none", opacity: .9});
const ends = el("g", {fill: "#1565c0"});
D.ents.forEach((e, i) => { const l = N[D.entr[i]];
  el("line", {x1: e.xy[0], y1: -e.xy[1], x2: l[0], y2: -l[1], stroke: "#000", "stroke-width": .6, "stroke-dasharray": "1.5 1"});
  const g = el("g", {style: "cursor:pointer"}); g.onclick = () => pick(i);
  el("circle", {cx: e.xy[0], cy: -e.xy[1], r: 4, fill: "#000", stroke: "#fff", "stroke-width": .8}, g);
  const t = el("text", {x: e.xy[0], y: -e.xy[1] + 1.6, "font-size": 4.4, "text-anchor": "middle", fill: "#fff", "font-weight": 700}, g);
  t.textContent = i + 1; });
const H = document.getElementById("h"), S = document.getElementById("s"), W = document.getElementById("w");
H.value = D.flight_m; S.value = D.s_per_m; W.value = D.walk;
const climb = (h, lv) => (h ?? lv * +H.value) * +S.value;  // a flight: its height (steps, else levels x flight) x s/m
function dijkstra(src, walk) {
  const st = D.stairs.map(([a, b, h, lv]) => climb(h, lv));
  const dist = new Float64Array(N.length).fill(Infinity), prev = new Int32Array(N.length).fill(-1), done = new Uint8Array(N.length);
  dist[src] = 0;
  for (;;) { let u = -1, m = Infinity;  // a few hundred points: a plain scan is enough
    for (let i = 0; i < N.length; i++) if (!done[i] && dist[i] < m) { m = dist[i]; u = i; }
    if (u < 0) break; done[u] = 1;
    for (const [v, d, s] of adj[u]) { const c = m + (s >= 0 ? st[s] : d / walk);
      if (c < dist[v]) { dist[v] = c; prev[v] = u; } } }
  return {dist, prev};
}
const mmss = s => isFinite(s) ? Math.floor(s / 60) + ":" + String(Math.round(s % 60)).padStart(2, "0") : "—";
const med = a => { const b = [...a].sort((x, y) => x - y), n = b.length; return n % 2 ? b[(n - 1) / 2] : (b[n / 2 - 1] + b[n / 2]) / 2; };
let cur = 0, runs = [];
function run() {
  const walk = +W.value;
  document.getElementById("hv").textContent = (+H.value).toLocaleString("fr");
  document.getElementById("sv").textContent = (+S.value).toLocaleString("fr");
  document.getElementById("wv").textContent = (+W.value).toLocaleString("fr");
  const t = document.getElementById("t");
  t.innerHTML = "<tr><th>Accès</th><th>IDFM</th>" + D.plats.map(p => `<th>Quai ${p.short}</th>`).join("") +
    (D.plats.length > 1 ? "<th>Médiane</th>" : "") + "</tr>";
  runs = D.ents.map((e, i) => { const r = dijkstra(D.entr[i], walk);
    const pre = e.street_m / walk + e.flights.reduce((s, f) => s + climb(f.h, f.levels), 0);  // street walk, flights
    r.at = D.plats.map((p, k) => { if (e.to && p.line !== e.to) return -1;  // the entrance's line only
      let best = -1; D.plat_of.forEach((q, v) => { if (q === k && (best < 0 || r.dist[v] < r.dist[best])) best = v; });
      return best; });
    r.times = r.at.map(v => v < 0 ? NaN : pre + r.dist[v]); return r; });
  D.ents.forEach((e, i) => { const ts = runs[i].times.filter(isFinite);
    const row = t.insertRow(); row.className = "e" + (i === cur ? " on" : ""); row.onclick = () => pick(i);
    row.innerHTML = `<td><span class="k">${i + 1}</span> ${e.name}</td><td>${mmss(e.idfm_s)}</td>` +
      runs[i].times.map(x => `<td>${mmss(x)}</td>`).join("") + (D.plats.length > 1 ? `<td><b>${mmss(med(ts))}</b></td>` : ""); });
  draw();
}
function draw() {
  tree.innerHTML = ""; ends.innerHTML = "";
  const {prev, at} = runs[cur], seen = new Set(), mine = at.filter(v => v >= 0);
  for (const v of mine) el("circle", {cx: N[v][0], cy: -N[v][1], r: 1.6}, ends);
  for (const b of mine) for (let v = b; prev[v] >= 0 && !seen.has(v); v = prev[v]) { seen.add(v); const u = prev[v];
    el("line", {x1: N[u][0], y1: -N[u][1], x2: N[v][0], y2: -N[v][1]}, tree); }
  [...document.getElementById("t").rows].slice(1).forEach((r, i) => r.classList.toggle("on", i === cur));
}
function pick(i) { cur = i; draw(); }
for (const x of [H, S, W]) x.oninput = run;
run();
</script></body></html>
"""

if __name__ == "__main__":
    for s in sys.argv[1:] or list(STATIONS):
        build(s)
