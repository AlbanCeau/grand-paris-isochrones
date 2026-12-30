"""Walks between a station's platforms traced over OpenStreetMap's indoor mapping, against the transfer rule.

    uv run python scripts/traced_changes.py saint-lazare

Extract: every way, relation and tagged node in the station's box (cached in data/cache/traced_changes/).
Graph: OSM's walking lines and stairs, joined by their shared nodes, plus straight walks across each floor drawn as an
area (corridors, halls, platforms, relations with holes included), never through a room of the same floor. Escalators
go one way when OSM says which. A walk keeps off the platforms of other tracks unless that costs over 30 s. Street level is left out. Time: 1.333 m/s, plus 4 s per metre climbed or descended,
stairs rising 0.55 m per metre of run (NOTES.md, the checks at République and Saint-Lazare).
"""
import collections, heapq, itertools, json, math, statistics as st, sys, zipfile
from pathlib import Path

from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union
from shapely.prepared import prep

ROOT = Path(__file__).resolve().parents[1]
PBF = ROOT / "data/raw/osm/ile-de-france-latest.osm.pbf"
SPEED, VERTICAL, RISE = 1.333, 4.0, 0.55
# box: lat0, lat1, lon0, lon1. platforms: OSM platform id -> (line, direction, GTFS stop)
STATIONS = {
    "saint-lazare": dict(
        name="Saint-Lazare", note="The engine puts line 13's platforms about 60 m too far west, away from line 12 and towards lines 3 and 14. "
        "That explains most of the largest gaps. ", box=(48.8728, 48.8785, 2.3215, 2.3295),
        platforms={350327546: ("3", "Levallois"), 350327540: ("3", "Gallieni"),
                   348035133: ("12", "Front Populaire"), 348035134: ("12", "Issy"),
                   348035135: ("13", "Châtillon"), 348035136: ("13", "Saint-Denis"),
                   680572853: ("14", "platform 1"), 680572855: ("14", "platform 2")}),
}


def extract(slug):
    f = ROOT / f"data/cache/traced_changes/{slug}.json"
    if f.exists():
        return json.loads(f.read_text())
    import osmium
    a0, a1, o0, o1 = STATIONS[slug]["box"]
    ways, nodes, rels = {}, {}, []
    for o in osmium.FileProcessor(str(PBF), osmium.osm.NODE | osmium.osm.WAY).with_locations():
        if o.is_node():
            if len(o.tags) and a0 < o.location.lat < a1 and o0 < o.location.lon < o1:
                nodes[o.id] = dict(o.tags)
            continue
        p = [(n.ref, n.lat, n.lon) for n in o.nodes if n.location.valid()]
        if any(a0 < a < a1 and o0 < b < o1 for _, a, b in p):
            ways[o.id] = dict(id=o.id, t=dict(o.tags), p=p, closed=o.is_closed())
    for o in osmium.FileProcessor(str(PBF), osmium.osm.RELATION):
        m = [(x.ref, x.role) for x in o.members if x.type == "w" and x.ref in ways]
        if m:
            rels.append(dict(id=o.id, t=dict(o.tags), m=m, n=len(o.members)))
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(dict(W=list(ways.values()), R=rels, N=nodes)))
    return json.loads(f.read_text())


def levels(t):
    try:
        return sorted({float(x) for x in t.get("level", "").replace(",", ";").split(";") if x.strip()})
    except ValueError:
        return []


class Station:
    def __init__(self, slug):
        self.slug, self.cfg = slug, STATIONS[slug]
        d = extract(slug)
        a0, a1, o0, o1 = self.cfg["box"]
        self.la, self.lo = (a0 + a1) / 2, (o0 + o1) / 2
        self.ways = {w["id"]: w for w in d["W"]}
        self.nodes = {int(k): v for k, v in d["N"].items()}
        self.shapes = [dict(id=w["id"], t=w["t"], rings=[w["p"]]) for w in d["W"] if w["closed"] and len(w["p"]) > 3]
        for r in d["R"]:
            outer = [self.ways[i] for i, ro in r["m"] if ro == "outer"]
            if r["t"].get("type") == "multipolygon" and len(outer) == 1 and outer[0]["closed"]:
                self.shapes.append(dict(id=r["id"], t=r["t"], rings=[outer[0]["p"]] + [
                    self.ways[i]["p"] for i, ro in r["m"] if ro == "inner" and self.ways[i]["closed"]]))
            elif r["t"].get("indoor") or r["t"].get("railway") == "platform":
                print("relation not read", r["id"], r["t"].get("name"), len(outer), "outer ways")
        self.xy, self.z, self.edges = {}, {}, []
        self.lines(); self.floors_(); self.join()

    def X(self, p):
        return ((p[2] - self.lo) * 111195 * math.cos(math.radians(self.la)), (p[1] - self.la) * 111195)

    def link(self, u, v, kind, climb=0.0, oneway=False, wid=0):
        self.edges.append((u, v, math.dist(self.xy[u], self.xy[v]), climb, kind, oneway, wid))

    def lines(self):
        """OSM's own walking lines below the street."""
        self.walk = []
        for w in self.ways.values():
            t, l = w["t"], levels(w["t"])
            if t.get("highway") not in ("footway", "steps", "corridor") or w["closed"] and t.get("area") == "yes":
                continue
            if not l or max(l) > 0 or min(l) >= 0 and t["highway"] != "steps" or l == [0.0]:
                continue
            self.walk.append(w)
        # a point of a lift shaft is one OSM node on every floor: nodes are kept apart by floor, so no walk takes a lift
        at = collections.defaultdict(set)
        for w in self.walk:
            if w["t"]["highway"] != "steps" and len(levels(w["t"])) == 1:
                for p in w["p"]:
                    at[p[0]].add(levels(w["t"])[0])
        onfloor = collections.defaultdict(set)
        for s in self.shapes:
            l = levels(s["t"])
            if len(l) == 1 and (s["t"].get("indoor") in ("corridor", "area") or s["t"].get("railway") == "platform"):
                for r in s["rings"]:
                    for p in r:
                        onfloor[p[0]].add(l[0])
        self.guess = []

        def ends_of(w):
            """the floors a stair joins at its two ends: what touches each end, then the incline"""
            l, a, b = levels(w["t"]), w["p"][0][0], w["p"][-1][0]
            lo, hi = l[0], l[-1]
            if lo == hi:
                return lo, hi
            up = (hi in at[b]) + (lo in at[a]) + .5 * (hi in onfloor[b]) + .5 * (lo in onfloor[a])
            down = (hi in at[a]) + (lo in at[b]) + .5 * (hi in onfloor[a]) + .5 * (lo in onfloor[b])
            if up == down:
                inc = w["t"].get("incline")
                if inc not in ("up", "down"):
                    self.guess.append(w["id"])
                return (hi, lo) if inc == "down" else (lo, hi)
            return (lo, hi) if up > down else (hi, lo)

        def node(p, l):
            k = f"n{p[0]}@{l:g}"
            self.xy[k], self.z[k] = self.X(p), l
            return k
        for w in self.walk:
            steps, c = w["t"]["highway"] == "steps", w["t"].get("conveying")
            if not steps and len(levels(w["t"])) != 1:
                self.guess.append(w["id"]); continue
            za, zb = ends_of(w) if steps else (levels(w["t"])[0],) * 2
            n = len(w["p"]) - 1
            K = [node(p, za + (zb - za) * i / n) for i, p in enumerate(w["p"])]
            for u, v in zip(K, K[1:]):
                if c == "backward":
                    u, v = v, u
                self.link(u, v, ("escalator" if c and c != "no" else "stairs") if steps else "walk",
                          RISE * math.dist(self.xy[u], self.xy[v]) if steps else 0, c in ("forward", "backward"), w["id"])

    def floors_(self):
        self.floors, self.rooms, self.flights = [], collections.defaultdict(list), []
        for s in self.shapes:
            t, l = s["t"], levels(s["t"])
            if not l or max(l) > 0:
                continue
            s["poly"] = Polygon([self.X(p) for p in s["rings"][0]], [[self.X(p) for p in r] for r in s["rings"][1:]]).buffer(0)
            s["ids"] = {p[0] for r in s["rings"] for p in r}
            kind = t.get("indoor")
            plat = t.get("railway") == "platform" or t.get("public_transport") == "platform"
            if t.get("stairs") == "yes" or t.get("room") == "stairs" or t.get("building:part") == "verticalpassage":
                if len(l) >= 2:
                    self.flights.append(s)
                elif l[0] < 0:  # a few steps within one floor
                    s["l"], s["plat"] = l[0], False
                    self.floors.append(s)
            elif kind == "room":
                for v in l:
                    self.rooms[v].append(s)
            elif len(l) == 1 and l[0] < 0 and (kind in ("corridor", "area") or plat):
                s["l"], s["plat"] = l[0], plat
                self.floors.append(s)

    def join(self):
        steps = [w for w in self.walk if w["t"]["highway"] == "steps"]
        ends = []
        for s in self.flights:  # stairs drawn as an area only
            if any(s["poly"].buffer(.5).contains(LineString([self.X(p) for p in w["p"]]).interpolate(.5, normalized=True)) for w in steps):
                continue
            l = levels(s["t"])
            if max(l) >= 0:
                continue
            q = list(s["poly"].minimum_rotated_rectangle.exterior.coords)
            i = 0 if math.dist(q[0], q[1]) <= math.dist(q[1], q[2]) else 1
            mid = lambda a, b: ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            E = mid(q[i], q[i + 1]), mid(q[i + 2], q[(i + 3) % 4])
            near = lambda p, v: min([f["poly"].distance(Point(p)) for f in self.floors if f["l"] == v] or [99])
            if near(E[0], l[0]) + near(E[1], l[-1]) > near(E[1], l[0]) + near(E[0], l[-1]):
                E = E[::-1]
            b, t = f"s{s['id']}b", f"s{s['id']}t"
            self.xy[b], self.xy[t], self.z[b], self.z[t] = E[0], E[1], l[0], l[-1]
            self.link(b, t, "areastairs", RISE * math.dist(*E), False, s["id"])
            ends += [b, t]
        flat = set(self.xy) - set(ends)
        byid = {q["id"]: q for q in self.flights}
        self.xy_of = {p[0]: self.X(p) for q in self.flights for r in q["rings"] for p in r}
        self.touch, self.stops = collections.Counter(), {}
        for f in self.floors:
            holes = unary_union([r["poly"].buffer(-.3) for r in self.rooms[f["l"]]]) if self.rooms[f["l"]] else None
            free = f["poly"].buffer(.4)
            if holes is not None:
                free = free.difference(holes)
            free = prep(free)
            N = []
            for r in f["rings"]:
                for p in r[:-1]:
                    k = f"v{p[0]}@{f['id']}"
                    self.xy[k], self.z[k] = self.X(p), f["l"]
                    N.append(k)
            N += [k for k in flat if abs(self.z[k] - f["l"]) < .3 and free.covers(Point(self.xy[k]))]
            for k in ends:
                if self.z[k] != f["l"]:
                    continue
                both = byid[int(k[1:-1])]["ids"] & f["ids"]
                if f["poly"].distance(Point(self.xy[k])) < 1.5:
                    N.append(k); self.touch[k] += 1
                elif both:
                    self.touch[k] += 1
                    for n in both:
                        self.xy[f"v{n}@{f['id']}"], self.z[f"v{n}@{f['id']}"] = self.xy_of[n], f["l"]
                        self.link(k, f"v{n}@{f['id']}", "floor", 0, False, f["id"])
            if f["id"] in self.cfg["platforms"]:
                N += self.platform(f)
            for a, b in itertools.combinations(dict.fromkeys(N), 2):
                if a in ends or b in ends or free.covers(LineString([self.xy[a], self.xy[b]])):
                    self.link(a, b, "plat" if f["plat"] else "floor", 0, False, f["id"])
        for f, g in itertools.combinations(self.floors, 2):
            if f["l"] == g["l"] and len(f["ids"] & g["ids"]) >= 2:
                for n in f["ids"] & g["ids"]:
                    self.link(f"v{n}@{f['id']}", f"v{n}@{g['id']}", "floor")
        for a, b in itertools.combinations(ends, 2):  # two flights meeting on a landing between floors
            if a[:-1] != b[:-1] and self.z[a] == self.z[b] and byid[int(a[1:-1])]["ids"] & byid[int(b[1:-1])]["ids"] and not (self.touch[a] or self.touch[b]):
                self.link(a, b, "floor"); self.touch[a] += 1; self.touch[b] += 1
        self.abut = []
        for f, g in itertools.combinations(self.floors, 2):  # floors drawn edge to edge without a shared point
            if f["l"] == g["l"] and len(f["ids"] & g["ids"]) < 2 and f["poly"].distance(g["poly"]) < .3:
                o = f["poly"].buffer(.3).intersection(g["poly"].buffer(.3))
                o = max(getattr(o, "geoms", [o]), key=lambda q: q.area)
                x0, y0, x1, y1 = o.bounds
                if math.hypot(x1 - x0, y1 - y0) < 1.5:
                    continue
                m = o.representative_point(); k = f"a{f['id']}-{g['id']}"
                self.xy[k], self.z[k] = (m.x, m.y), f["l"]; self.abut.append((f["id"], g["id"], round(math.hypot(x1 - x0, y1 - y0), 1)))
                for h in (f, g):
                    free = prep(h["poly"].buffer(.5))
                    for n in [q for q in self.xy if self.z[q] == h["l"] and (str(q).endswith(f"@{h['id']}") or str(q).startswith(f"p{h['id']}:"))]:
                        if free.covers(LineString([self.xy[k], self.xy[n]])):
                            self.link(k, n, "floor", 0, False, h["id"])
        self.loose = [k for k in ends if not self.touch[k]]

    def platform(self, f):
        """points every 2 m along the middle of the drawn platform: where a rider can get off or board"""
        q = list(f["poly"].minimum_rotated_rectangle.exterior.coords)
        i = 0 if math.dist(q[0], q[1]) >= math.dist(q[1], q[2]) else 1
        a, b, c = q[i], q[i + 1], q[(i + 2) % 4 if i + 2 < 5 else 0]
        L = math.dist(a, b); n = int(L // 2); out = []
        for j in range(n + 1):
            t = (j + .5) / (n + 1); p = [a[k] + (b[k] - a[k]) * t for k in (0, 1)]
            cut = f["poly"].intersection(LineString([p, [p[k] + c[k] - b[k] for k in (0, 1)]]))
            if cut.is_empty:
                continue
            cut = max(getattr(cut, "geoms", [cut]), key=lambda g: g.length)
            m = cut.interpolate(.5, normalized=True)
            k = f"p{f['id']}:{j}"; self.xy[k], self.z[k] = (m.x, m.y), f["l"]; out.append(k)
        self.stops[f["id"]] = out
        return out

    def graph(self, skip=()):
        g = collections.defaultdict(list)
        for u, v, l, c, k, one, i in self.edges:  # searched from the destination: g[v] holds the walks u to v
            if i in skip:
                continue
            g[v].append((u, l, c, k, i))
            if not one:
                g[u].append((v, l, c, k, i))
        return g

    def walks(self, g, a, b):
        """time and path from every point of platform a to the nearest boarding point of platform b"""
        D = {k: 0.0 for k in self.stops[b]}; pv = {}; h = [(0.0, k) for k in self.stops[b]]
        heapq.heapify(h)
        h = [(d, str(k), k) for d, k in h]; heapq.heapify(h)
        while h:
            d, _, u = heapq.heappop(h)
            if d > D[u] + 1e-9:
                continue
            for v, l, c, k, i in g[u]:
                n = d + l / SPEED + VERTICAL * c
                if n < D.get(v, 1e18) - 1e-9:
                    D[v] = n; pv[v] = (u, l, c, k, i); heapq.heappush(h, (n, str(v), v))
        out = []
        for s in self.stops[a]:
            if s in D:
                p, k = [], s
                while k in pv:
                    p.append((k,) + pv[k]); k = pv[k][0]
                out.append((D[s], s, p))
        return sorted(out, key=lambda x: (x[0], x[1]))


def rules(s):
    """the transfer rule (corrected platforms, v9) and IDFM's declared walk between the station's stops"""
    import pandas as pd
    from idf_transit import corrections as c
    from idf_transit.config import SOURCES
    from idf_transit.depth import access_depths, station_rule
    from idf_transit.station_platforms import generated
    src = SOURCES["gtfs"].path
    z = zipfile.ZipFile(src); g = generated(src); ratio, speed = station_rule()
    dep = access_depths(src); D = dict(zip(dep.stop_id, dep.depth_m.astype(float)))
    stops = pd.read_csv(z.open("stops.txt"), dtype=str).set_index("stop_id")
    tr = pd.read_csv(z.open("transfers.txt"), dtype=str)
    a0, a1, o0, o1 = s.cfg["box"]
    near = {}
    for i, v in g.items():
        if i in stops.index and a0 < float(stops.stop_lat[i]) < a1 and o0 < float(stops.stop_lon[i]) < o1 and stops.stop_name[i] == s.cfg["name"]:
            near[i] = LineString([s.X((0, y, x)) for x, y in v["line"]])
    dec = {(a, b): float(t) for a, b, t in zip(tr.from_stop_id, tr.to_stop_id, tr.min_transfer_time) if a in near and b in near}
    ln = {i: "/".join(map(str, g[i]["lines"])) for i in near}
    return near, ln, dec, lambda a, b: c.rule_transfer_s(g[a], g[b], D.get(a, 0), D.get(b, 0), ratio, speed) - c.board_wait_s(), D, {i: float(g[i]["length"]) for i in near}


def compare(s):
    """every change traced, beside the rule and IDFM's walk"""
    near, ln, dec, rule, D, L = rules(s)
    P, g, stop = s.cfg["platforms"], s.graph(), {}
    poly = {f["id"]: f["poly"] for f in s.floors}
    for line in {l for l, _ in P.values()}:  # the two platforms of a line share out its two stops, nearest first
        ids = [i for i in near if line in ln[i].split("/")]
        pl = [p for p in P if P[p][0] == line]
        best = min(itertools.permutations(ids, len(pl)), key=lambda q: sum(near[i].hausdorff_distance(poly[p]) for i, p in zip(q, pl)))
        stop.update(zip(pl, best))
    out = []
    for a, b in itertools.permutations(P, 2):
        if P[a][0] == P[b][0]:
            continue
        # never along a platform that is neither the one left nor the one sought, unless keeping off it costs over 30 s
        w, off = s.walks(g, a, b), s.walks(s.graph(skip=set(P) - {a, b}), a, b); i, j = stop[a], stop[b]
        mean = lambda x: st.mean(y[0] for y in x)
        if off and mean(off) <= mean(w) + 30:
            w = off
        other = any(e[5] in set(P) - {a, b} for x in w for e in x[2])
        m = [sum(e[2] for e in p) for _, _, p in w]
        own = []  # metres along the arriving platform before leaving it
        for _, _, p in w:
            d = 0
            for e in p:
                if e[4] != "plat" or e[5] != a:
                    break
                d += e[2]
            own.append(d)
        t = st.mean(x[0] for x in w); mid = min(w, key=lambda x: abs(x[0] - t))
        half = L[i] / 2 * 2 ** .5
        out.append(dict(a=a, b=b, t=t, m=st.mean(m), mn=min(m), mx=max(m), own=st.mean(own), half=half, length=L[i],
                        rule=rule(i, j), prim=dec[i, j] - 120 if (i, j) in dec else None, paths=[w[0], mid, w[-1]], stops=(i, j), other=other))
    return out


def placement(s, R):
    """how far the engine's generated platform is from the one OSM draws, centre to centre"""
    near = rules(s)[0]; stop = {r["a"]: r["stops"][0] for r in R}
    poly = {f["id"]: f["poly"] for f in s.floors}
    return [dict(platform=" ".join(v), stop=stop[p], shift_m=round(poly[p].centroid.distance(near[stop[p]].interpolate(.5, normalized=True))))
            for p, v in s.cfg["platforms"].items()]


def summary(s, R):
    d = [r["rule"] - r["t"] for r in R]; q = [r["prim"] - r["t"] for r in R if r["prim"]]
    by = collections.defaultdict(list)
    for r, x in zip(R, d):
        by["-".join(sorted((s.cfg["platforms"][r["a"]][0], s.cfg["platforms"][r["b"]][0]), key=int))].append(x)
    plat = [(r["half"] - r["own"]) / SPEED for r in R]
    return dict(changes=len(R), rule_minus_traced_median_s=round(st.median(d), 1), within_30_s=sum(abs(x) <= 30 for x in d),
                shorter_by_more=sum(x < -30 for x in d), longer_by_more=sum(x > 30 for x in d),
                idfm_walk_minus_traced_median_s=round(st.median(q), 1) if q else None, idfm_pairs=len(q),
                platform_part_median_s=round(st.median(plat), 1), rest_median_s=round(st.median(x - y for x, y in zip(d, plat)), 1),
                platform_walk_share=round(st.median(r["own"] / r["length"] for r in R), 2),
                platform_walk_m=round(st.median(r["own"] for r in R)), platform_rule_m=round(st.median(r["half"] for r in R)),
                longest_mean_m=round(max(r["m"] for r in R)), longest_m=round(max(r["mx"] for r in R)),
                by_lines={k: round(st.median(v)) for k, v in sorted(by.items())})


def page(s, R, S):
    P = s.cfg["platforms"]; order = list(P)
    box = unary_union([f["poly"] for f in s.floors if f["id"] in P]).envelope.buffer(35)
    x0, y0, x1, y1 = box.bounds
    r1 = lambda v: round(v, 1)
    z = lambda l: r1(4 * l)
    ring = lambda q, l: [[r1(x), r1(y), z(l)] for x, y in q[:-1]]
    areas = []
    for f in s.floors:
        if f["poly"].intersects(box):
            q = f["poly"] if f["poly"].geom_type == "Polygon" else max(f["poly"].geoms, key=lambda g: g.area)
            o = dict(k="c", lv=f["l"], w=1, p=ring(list(q.exterior.coords), f["l"]), h=[ring(list(r.coords), f["l"]) for r in q.interiors])
            if f["id"] in P:
                o |= dict(k="p", line=P[f["id"]][0], to=P[f["id"]][1])
            areas.append(o)
    lines = []
    for u, v, l, c, k, one, i in s.edges:
        if k in ("stairs", "escalator", "areastairs") and box.intersects(Point(s.xy[u])):
            a, b = (u, v) if s.z[u] <= s.z[v] else (v, u); (ax, ay), (bx, by) = s.xy[a], s.xy[b]
            n = math.hypot(bx - ax, by - ay) or 1; w = 1.1; ox, oy = -(by - ay) / n * w, (bx - ax) / n * w
            areas.append(dict(k="s", w=1, lv=s.z[b], lo=s.z[a], p=[[r1(ax + ox), r1(ay + oy), z(s.z[a])], [r1(bx + ox), r1(by + oy), z(s.z[b])],
                                                                  [r1(bx - ox), r1(by - oy), z(s.z[b])], [r1(ax - ox), r1(ay - oy), z(s.z[a])]]))
        elif k == "walk" and box.intersects(Point(s.xy[u])):
            lines.append([[r1(s.xy[n][0]), r1(s.xy[n][1]), z(s.z[n]), s.z[n]] for n in (u, v)])
    K = dict(plat="p", walk="w", floor="w", stairs="s", areastairs="s", escalator="e")
    routes = []
    for r in R:
        ps = []
        for t, n, p in r["paths"]:
            q = [[r1(s.xy[n][0]), r1(s.xy[n][1]), z(s.z[n])]]
            q += [[r1(s.xy[e[1]][0]), r1(s.xy[e[1]][1]), z(s.z[e[1]]), K[e[4]], r1(e[2])] for e in p]
            ps.append(dict(t=round(t), m=round(sum(e[2] for e in p)), q=q))
        routes.append(dict(a=order.index(r["a"]), b=order.index(r["b"]), t=round(r["t"]), m=round(r["m"]), mn=round(r["mn"]), mx=round(r["mx"]),
                           v9=round(r["rule"]), prim=round(r["prim"]) if r["prim"] else None, inf=0, paths=ps))
    lv = sorted({math.ceil(a["lv"]) for a in areas if a["lv"] <= -1}, reverse=True)
    at = collections.defaultdict(list)
    for f in s.floors:
        if f["id"] in P and P[f["id"]][0] not in at[f["l"]]:
            at[f["l"]].append(P[f["id"]][0])
    names = [[v, f"−{-v}" + (f" line{'s' * (len(at[v]) > 1)} {', '.join(at[v])}" if at[v] else "")] for v in lv]
    word = lambda v: "too long" if v > 0 else "too short"
    split = s.cfg.get("note", "") + (f"The rule counts half the platform times 1.41, about {S['platform_rule_m']} m, where the traced walk covers about {S['platform_walk_m']} m of platform: "
             f"some {abs(S['platform_part_median_s']):.0f} seconds {word(S['platform_part_median_s'])}. For the corridors and stairs, it is some "
             f"{abs(S['rest_median_s']):.0f} seconds {word(S['rest_median_s'])}.")
    W, H = x1 - x0, y1 - y0
    data = dict(plats=[list(P[i]) for i in order], areas=areas, lines=lines, infer=[], dang=[], routes=routes, levels=lv, floors=names, split=split,
                start=[2, 5], span=[r1(W * 1.05), r1(H * 1.25)], midz=10, stretch=2.2, top=max(280, max(max(r["t"], r["v9"]) for r in routes) + 20),
                home=dict(yaw=.25, tilt=.8, zoom=1.05, cx=r1((x0 + x1) / 2), cy=r1((y0 + y1) / 2)))
    t = (ROOT / "scripts/traced_changes.html").read_text().replace("/*NAME*/", s.cfg["name"]).replace("/*N*/", str(len(R)))
    f = ROOT / f"outputs/traced_changes/{s.slug}.html"; f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(t.replace("/*DATA*/", json.dumps(data, separators=(",", ":"), ensure_ascii=False)))
    return f


if __name__ == "__main__":
    s = Station(sys.argv[1])
    print(len(s.walk), "walking lines", len(s.floors), "floors", len(s.flights), "stairs areas; loose stair ends", s.loose, "unsure floor", s.guess)
    R = compare(s); S = summary(s, R)
    print(json.dumps(S, indent=1, ensure_ascii=False))
    for r in sorted(R, key=lambda r: r["rule"] - r["t"]):
        a, b = (s.cfg["platforms"][r[k]] for k in "ab")
        print(f"{' '.join(a):18} -> {' '.join(b):18} traced {r['t']:4.0f} s {r['m']:4.0f} m ({r['mn']:.0f}-{r['mx']:.0f}) | rule {r['rule']:4.0f} ({r['rule'] - r['t']:+.0f}) | IDFM walk {r['prim']} | {r['stops']}{' along another platform' if r['other'] else ''}")
    from idf_transit.results import record
    P = s.cfg["platforms"]
    record(f"traced_changes/{s.slug}", S, {"changes": [dict(change=f"{' '.join(P[r['a']])} -> {' '.join(P[r['b']])}", traced_s=round(r["t"]), traced_m=round(r["m"]),
                                                         rule_s=round(r["rule"]), idfm_walk_s=r["prim"]) for r in R],
                                          "platforms": placement(s, R)})
    print(page(s, R, S))
