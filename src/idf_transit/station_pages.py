"""One page per Grand Paris Express station (web version: /gares/<station>, index /gares/): what the new lines
change from there, in figures and an image, with a link that opens the map on that station's isochrone.

    uv run idf-transit stations          # the figures (FIGURES, ~5 min: the networks one at a time)
    node scripts/station_images.mjs      # the images (IMAGES), from the local export (idf-transit web --serve)
    uv run idf-transit web               # the pages, written by static_site from both

The stations: those the 2031 network serves (its GTFS, GPE:… stops with trips), their lines, and the first network
that serves them (the networks follow the Société des grands projets' calendar: end 2027, end 2029, 2031). The
figures: from the station's point, door to door, median minutes over the 08:00 departure window (the live map's
own: LiveEngine), the residents and jobs within 30, 45 and 60 min and the minutes to a few landmarks, on the
current network, the one the station opens with and the complete 2031 network.
"""

from __future__ import annotations

import csv
import gc
import functools
import hashlib
import html
import io
import json
import logging
import re
import shutil
import unicodedata
import zipfile
from pathlib import Path

import numpy as np

from .config import PROCESSED

log = logging.getLogger(__name__)

FIGURES = PROCESSED / "station_pages.json"
IMAGES = PROCESSED / "station_images"  # <slug>-<network>.jpg, 1200x630 (scripts/station_images.mjs)
FONTS = Path(__file__).parent / "templates" / "fonts"  # Fira Sans (SIL Open Font License, OFL.txt), served at /gares/fonts/
SITE = "https://transports.albanceau.com/"
DIR = "gares"
DEPARTURE = "08:00"
CUT = 45  # the pages' headline cut-off: the image and the map link show the same
MINUTES = (30, 45, 60)
NETWORKS = ["current", "gpe2027", "gpe2029", "gpe2031"]
OPENS = {"gpe2027": "fin 2027", "gpe2029": "fin 2029", "gpe2031": "2031"}  # the calendar the networks follow
class _Feeds:
    """The GPE networks' current scenario feeds (scenarios.feed_path), looked up when read: no version written here."""

    KEYS = ("gpe2027", "gpe2029", "gpe2031")  # in opening order

    def __getitem__(self, key: str) -> Path:
        from . import scenarios

        return scenarios.feed_path(key)

    def __iter__(self):
        return iter(self.KEYS)

    def items(self):
        return ((k, self[k]) for k in self.KEYS)


GTFS = _Feeds()
LANDMARKS = [  # name, lat, lon: where people go (left out of a station's page within 1.5 km of it)
    ("Châtelet – Les Halles", 48.8618, 2.3470),
    ("La Défense", 48.8919, 2.2380),
    ("Saint-Denis Pleyel", 48.9177, 2.3466),
    ("Aéroport d'Orly", 48.7280, 2.3623),
]


def slug(name: str) -> str:
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def _gtfs(path: Path, name: str):
    with zipfile.ZipFile(path) as z:
        yield from csv.DictReader(io.TextIOWrapper(z.open(name), "utf-8-sig"))


def _served(path: Path) -> set[str]:
    """The GPE stations (GPE:GAnn) a network's GTFS has trips stopping at."""
    out = set()
    for r in _gtfs(path, "stop_times.txt"):
        s = r["stop_id"]
        if s.startswith("GPE:GA"):
            out.add(":".join(s.split(":")[:2]))
    return out


def _lines_at(path: Path) -> dict[str, set[str]]:
    """The GPE lines a network's trips serve each GPE station with (GPE:GAnn -> route short names)."""
    routes = {r["route_id"]: r["route_short_name"] for r in _gtfs(path, "routes.txt") if r["route_id"].startswith("GPE:")}
    trip = {r["trip_id"]: routes[r["route_id"]] for r in _gtfs(path, "trips.txt") if r["route_id"] in routes}
    out: dict[str, set[str]] = {}
    for r in _gtfs(path, "stop_times.txt"):
        if (line := trip.get(r["trip_id"])) is not None:
            out.setdefault(":".join(r["stop_id"].split(":")[:2]), set()).add(line)
    return out


def opening_lines(st: list[dict]) -> None:
    """When each of a station's lines first serves it (line_opens: line -> network), and its lines on the network
    it opens with (opens_lines): Noisy - Champs opens end 2027 with line 15, line 16 comes end 2029. In place."""
    at = {n: _lines_at(p) for n, p in GTFS.items()}
    for s in st:
        s["line_opens"] = {x: next(n for n in GTFS if x in at[n].get(s["id"], ())) for x in s["lines"]}
        s["opens_lines"] = [x for x in s["lines"] if s["line_opens"][x] == s["opens"]]


def stations() -> list[dict]:
    """The 2031 network's GPE stations: id, name, lat, lon, lines (route short names), opens (first network)."""
    stops = {r["stop_id"]: r for r in _gtfs(GTFS["gpe2031"], "stops.txt")}
    routes = {r["route_id"]: r["route_short_name"] for r in _gtfs(GTFS["gpe2031"], "routes.txt") if r["route_id"].startswith("GPE:")}
    trip_route = {r["trip_id"]: r["route_id"] for r in _gtfs(GTFS["gpe2031"], "trips.txt") if r["route_id"] in routes}
    lines: dict[str, set] = {}
    for r in _gtfs(GTFS["gpe2031"], "stop_times.txt"):
        if r["trip_id"] in trip_route:
            lines.setdefault(":".join(r["stop_id"].split(":")[:2]), set()).add(routes[trip_route[r["trip_id"]]])
    served = {n: _served(p) for n, p in GTFS.items()}
    colours = {r["route_short_name"]: ("#" + r["route_color"], "#" + (r["route_text_color"] or "FFFFFF"))
               for r in _gtfs(GTFS["gpe2031"], "routes.txt") if r["route_id"].startswith("GPE:")}
    out = []
    for sid, ls in lines.items():
        st = stops[sid]
        out.append({"id": sid, "name": st["stop_name"], "slug": slug(st["stop_name"]),
                    "lat": float(st["stop_lat"]), "lon": float(st["stop_lon"]),
                    "lines": sorted(ls, key=lambda x: int(re.sub(r"\D", "", x) or 0)),
                    "opens": next(n for n in GTFS if sid in served[n]),
                    "line_colours": {x: colours.get(x, ("#666666", "#FFFFFF")) for x in ls}})
    out = sorted(out, key=lambda s: (s["lines"][0], s["name"]))
    _connections(out, stops)
    opening_lines(out)
    return out


CONNECT_M = 250  # an existing rail or tram station this close to a GPE station is in connection with it
MODE_RANK = {"metro": 0, "rer": 1, "transilien": 2, "tram": 3}


def _natural(name: str):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", name)]


def _connections(st: list[dict], stops: dict) -> None:
    """Each station's connections (s["connects"]: [{name, mode, colour, text}], metro, RER, Transilien, tram): the
    lines at the existing stops the 2031 network has transfers to (transfers.txt: GPE:… to IDFM:… stops) and of
    those within CONNECT_M of the station (the lines' colours: the map's line layer), and the lines that open a stop
    there (new_stops)."""
    import pyproj
    import shapely

    from .config import CRS_GRID, CRS_WGS84
    from .layers import load_lines, load_stations
    from .scenarios import _idfm_platforms, stops_opened
    from .scenarios import stations as gpe_stations

    opened = {f"GPE:{x.code}": x.lines for x in stops_opened("gpe2031")}
    info = {r.name: (r.mode, r.color, r.text_color) for r in load_lines().drop_duplicates(["name", "mode"]).itertuples()}
    cur = load_stations().to_crs(CRS_GRID)
    tree = shapely.STRtree(cur.geometry.values)
    tf = pyproj.Transformer.from_crs(CRS_WGS84, CRS_GRID, always_xy=True)
    codes = {s["id"].split(":")[1] for s in st}
    at: dict[str, set] = {}  # existing stop -> its lines
    for r in _idfm_platforms(gpe_stations().loc[sorted(codes)]).itertuples():
        at.setdefault(r.stop_id, set()).add(r.route_short_name)
    to: dict[str, set] = {}
    for r in _gtfs(GTFS["gpe2031"], "transfers.txt"):
        a, b = r["from_stop_id"], r["to_stop_id"]
        if a.startswith("GPE:GA") and b in at:
            to.setdefault(":".join(a.split(":")[:2]), set()).update(at[b])
    for s in st:
        names = {*opened.get(s["id"], ()), *to.get(s["id"], ())}
        for i in tree.query(shapely.Point(*tf.transform(s["lon"], s["lat"])), predicate="dwithin", distance=CONNECT_M):
            names.update(cur.iloc[int(i)]["lines"])
        s["connects"] = sorted(({"name": n, "mode": info[n][0], "colour": info[n][1], "text": info[n][2]}
                                for n in names if n in info and n not in s["lines"]),
                               key=lambda c: (MODE_RANK.get(c["mode"], 9), _natural(c["name"])))


def _km(a, b) -> float:
    return float(np.hypot((a[1] - b[1]) * 73.2, (a[0] - b[0]) * 111.2))  # lon, lat at 48.8°


def compute() -> Path:
    """The figures of every station (FIGURES): the networks one at a time (each bundle ~300 MB, dropped after)."""
    from . import bundle
    from .census import cell_at
    from .live import LiveEngine

    st = stations()
    eng = LiveEngine()
    marks = [(n, cell_at(la, lo), (la, lo)) for n, la, lo in LANDMARKS]
    for s in st:
        s["reach"], s["to"] = {}, {}
    for net in NETWORKS:
        for s in st:
            m, _, _ = eng.minutes(net, s["lat"], s["lon"], DEPARTURE)
            ok = m <= 120
            t = m[ok]
            s["reach"][net] = {str(k): {"pop": round(float(eng.pop[ok][t <= k].sum())),
                                        "jobs": round(float(eng.jobs[ok][t <= k].sum()))} for k in MINUTES}
            s["to"][net] = {n: (int(m[c]) if c is not None and m[c] <= 120 else None) for n, c, ll in marks
                            if _km(ll, (s["lat"], s["lon"])) >= 1.5}
        log.info("%s: %d stations", net, len(st))
        eng.bundles.pop(net, None)  # one network in memory at a time
        gc.collect()
    FIGURES.parent.mkdir(parents=True, exist_ok=True)
    FIGURES.write_text(json.dumps({"departure": DEPARTURE, "networks": {n: bundle.path_for(n).name for n in NETWORKS},
                                   "stations": st}, ensure_ascii=False, indent=1))
    log.info("✓ %s: %d stations", FIGURES, len(st))
    return FIGURES


# ---------- the pages ----------

def _n(v: float) -> str:  # 1 234 567 -> "1,23 M", 45 600 -> "45 600"
    if v >= 1e6:
        return f"{v / 1e6:.2f}".replace(".", ",") + " M"
    return f"{round(v, -2):,.0f}".replace(",", "\u00a0")  # a plain no-break space (the narrow one vanished in some fonts)


LOW_BASE = 5000  # fewer residents or jobs than this today (a station in fields): no ratio, it would mean nothing


def _pct(a: float, b: float) -> str:  # " (+32 %)"; " (×10,4)" from five times as many; " (—)" from almost none
    if a < LOW_BASE:
        return " (—)"
    if b >= 5 * a:
        return f" (×{b / a:.1f})".replace(".", ",")
    p = 100 * (b - a) / a
    return f" ({'+' if p >= 0 else '−'}{abs(p):.0f} %)"


def _lines(ls: list[str]) -> str:  # "ligne 15", "lignes 16 et 17"
    return f"ligne {ls[0]}" if len(ls) == 1 else "lignes " + ", ".join(ls[:-1]) + " et " + ls[-1]


def _of(ls: list[str]) -> str:  # "de la ligne 15", "des lignes 16 et 17"
    return ("de la " if len(ls) == 1 else "des ") + _lines(ls)


MODE_LABEL = {"metro": "Métro", "rer": "RER", "transilien": "Train", "tram": "Tram"}


def _readable(bg: str, fg: str) -> str:
    """The text colour on a line's colour: the timetable's, unless too faint on it (line 16: white on light pink),
    then black or white, whichever reads best (WCAG contrast)."""
    def lum(c):
        c = c.lstrip("#")
        v = [int(c[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        v = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in v]
        return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]

    def ratio(a, b):
        la, lb = sorted((lum(a), lum(b)), reverse=True)
        return (la + 0.05) / (lb + 0.05)

    try:
        if ratio(bg, fg) >= 3:
            return fg
        return "#000000" if ratio(bg, "#000000") >= ratio(bg, "#FFFFFF") else "#FFFFFF"
    except ValueError:
        return fg


def _badge(name: str, mode: str, colour: str, text: str) -> str:
    """A line's pictogram, Île-de-France Mobilités style (drawn in CSS: no image of theirs): metro and RER a roundel,
    Transilien a rounded square, tram its name between two bars of the line's colour."""
    e = html.escape
    if mode == "tram":
        return f'<span class="l tram" style="border-color:{e(colour)}" title="Tram {e(name)}">{e(name)}</span>'
    shape = "sq" if mode == "transilien" else "rd"
    text = _readable(colour, text)
    return (f'<span class="l {shape}" style="background:{e(colour)};color:{e(text)}" '
            f'title="{MODE_LABEL.get(mode, "")} {e(name)}">{e(name)}</span>')


def _badges(s: dict) -> str:
    """The pictograms of the lines serving the station: its own, then its connections, by mode."""
    own = "".join(_badge(x, "metro", *s["line_colours"][x]) for x in s["lines"])
    order = {m: i for i, m in enumerate(MODE_LABEL)}
    conn = "".join(_badge(c["name"], c["mode"], c["colour"], c["text"])
                   for c in sorted(s.get("connects", []), key=lambda c: order.get(c["mode"], 9)))
    return f'<p class="lines">{own}{conn}</p>'


def _when(net: str) -> str:  # a table header: without or with the new lines
    gpe = '<span class="lg">Grand Paris Express</span><span class="sh">GPE</span>'  # the short form on phones
    return ("Sans " if net not in GTFS else "Avec ") + gpe


CSS = (FONTS / "fira-sans.css").read_text().replace("url(fonts/", f"url(/{DIR}/fonts/") + """body{font:16px/1.55 "Fira Sans",system-ui,-apple-system,Segoe UI,Roboto,sans-serif;font-variant-numeric:tabular-nums;color:#000;background:#f3f2ee;margin:0}
main{max-width:760px;margin:0 auto;padding:20px 18px 48px;background:#fff;min-height:100vh}
main>*{margin:0 0 12px}h2{margin-top:30px}
nav{font-size:14px}a{color:#2370cd}
h1{font-size:26px;line-height:1.25;margin-top:8px}h2{font-size:19px;line-height:1.3}
img{width:100%;height:auto;display:block}
.cap,.key{font-size:13px}.go{display:block}
table{border-collapse:collapse;width:100%;font-size:15px}th,td{padding:6px 8px;text-align:right;
border:1px solid #000;white-space:nowrap}th:first-child,td:first-child{text-align:left;white-space:normal}
th{font-weight:600;vertical-align:bottom;white-space:normal!important;line-height:1.3}
.key span{white-space:nowrap}.key i{display:inline-block;width:12px;height:12px;border-radius:3px;margin:0 4px 0 10px;
vertical-align:-1px}.note{font-size:14px}
.lead{font-size:17px}table.head{font-size:17px}
.lines{display:flex;flex-wrap:wrap;align-items:center;gap:6px}
tr.g th:first-child{font-size:16px}td.m{padding-left:16px}
.l{display:inline-flex;align-items:center;justify-content:center;font:700 14px/1 system-ui,-apple-system,sans-serif;
height:26px;min-width:26px;box-sizing:border-box;padding:0 5px;white-space:nowrap}
.l.rd{border-radius:13px}.l.sq{border-radius:6px}.l.tram{background:#fff;color:#000;border-top:4px solid;
border-bottom:4px solid;height:26px;padding:0 3px;font-size:13px}
td .l,h2 .l{height:20px;min-width:20px;font-size:11px;padding:0 4px;margin-left:3px}td .l.tram{border-top-width:3px;border-bottom-width:3px}
h2 .l{height:24px;min-width:24px;font-size:13px;margin:0 6px 0 0;vertical-align:2px}td.st{white-space:normal}td.st a{margin-right:2px}
.sb{font:inherit;font-weight:600;color:inherit;background:none;border:0;padding:0;cursor:pointer;text-align:inherit;
text-decoration:underline dotted 1px;text-underline-offset:3px}.sb[data-dir=down]::after{content:" ▾"}.sb[data-dir=up]::after{content:" ▴"}.own .l{margin:0 4px 0 0}
h3{font-size:16px;margin-top:18px}.tl .l{margin:0 3px 0 0}.tl{margin-right:8px}h2 .tl .l{vertical-align:2px}
.more{margin-top:30px;font-size:13px}.more summary{cursor:pointer;font-size:14px}.more h3{font-size:14px}.more .l{height:18px;min-width:18px;font-size:10px;padding:0 4px}
.tw{overflow-x:auto}.tw table{margin:0}.sh{display:none}main{overflow-wrap:break-word}
@media(max-width:560px){body{font-size:15px}main{padding:14px 12px 40px}h1{font-size:22px}h2{font-size:17px;margin-top:24px}
.lead,table.head{font-size:15px}table{font-size:14px}th,td{padding:4px 5px}.lg{display:none}.sh{display:inline}
td.m{padding-left:8px}.key i{margin-left:6px}
table.ix{font-size:13px}.ix th,.ix td{padding:4px 3px}.ix td .l{margin-left:2px}}"""


def fold(body: str) -> str:
    """The page's sources and method, all in one closed line at its end: the page itself holds next to no text."""
    return f'<details class="more"><summary>Sources et méthode</summary>{body}</details>'


GAIN_KEY = [("#00592a", "≥ 30 min"), ("#238b45", "20–29"), ("#41ab5d", "15–19"), ("#74c476", "10–14"),
            ("#a1d99b", "5–9"), ("#c7e9c0", "1–4 min plus rapide")]


def _ld(obj: dict) -> str:  # schema.org data for search engines (safe inside <script>)
    return '<script type="application/ld+json">' + json.dumps(obj, ensure_ascii=False).replace("</", "<\\/") + "</script>"


def _crumbs(*items: tuple[str, str]) -> dict:  # the trail search results show: Carte > Gares > the station
    return {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": i + 1, "name": n, "item": u} for i, (n, u) in enumerate(items)]}


def _head(title: str, desc: str, url: str, image: str | None) -> str:
    e = html.escape
    img = (f'<meta property="og:image" content="{e(image)}"><meta property="og:image:width" content="1200">'
           f'<meta property="og:image:height" content="630"><meta name="twitter:card" content="summary_large_image">'
           if image else "")
    return (f'<!DOCTYPE html>\n<html lang="fr"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1"><title>{e(title)}</title>'
            '<link rel="icon" href="/favicon.ico" sizes="32x32 48x48 96x96"><link rel="apple-touch-icon" href="/apple-touch-icon.png">'
            f'<meta name="description" content="{e(desc)}"><link rel="canonical" href="{e(url)}">'
            f'<meta property="og:type" content="article"><meta property="og:locale" content="fr_FR">'
            f'<meta property="og:site_name" content="Isochrones Grand Paris Express"><meta property="og:title" content="{e(title)}">'
            f'<meta property="og:description" content="{e(desc)}"><meta property="og:url" content="{e(url)}">{img}'
            f'<link rel="preload" href="/{DIR}/fonts/fira-sans-400-latin.woff2" as="font" type="font/woff2" crossorigin>'
            f"<style>{CSS}</style></head><body><main>")


TRANCHES = ["gpe2027", "gpe2029", "gpe2031"]  # the calendar's stages, as the map's network menu offers them


def _tranches(s: dict) -> list[str]:  # the stages a station is open at: from its opening on
    return TRANCHES[TRANCHES.index(s["opens"]):]


@functools.cache
def _tranche_lines(net: str) -> str:
    """A stage's new lines as pictograms, as in the map's network menu: [15] Sud [18]."""
    from .scenarios import new_lines

    return "".join(_badge(x["line"], "metro", x["color"], x["text"]) + (" Sud " if x["part"] == "South" else "")
                   for x in new_lines(net))


def _tranche(net: str) -> str:  # a stage's heading: its lines, then its date ("[15] Sud [18] Fin 2027")
    return f'<span class="tl">{_tranche_lines(net)}</span>{OPENS[net].capitalize()}'


def _img(s: dict, net: str) -> str:
    return f"{s['slug']}-{net}.jpg"


@functools.lru_cache(maxsize=None)
def _mark(f: Path, changed: int, size: int) -> str:  # noqa: ARG001 (a file written again is read again)
    return hashlib.sha256(f.read_bytes()).hexdigest()[:10]


def _src(s: dict, net: str) -> str:
    """An image's address under /gares/img/. It changes with the image: browsers keep these for hours (the maintainer, 2026-12-30)."""
    f = IMAGES / _img(s, net)
    return f"{f.name}?v={_mark(f, f.stat().st_mtime_ns, f.stat().st_size)}"


def _page(s: dict) -> str:
    e = html.escape
    opening = s.get("opens_lines") or s["lines"]  # the lines the station opens with (figures before: all its lines)
    open_net, nets = s["opens"], _tranches(s)
    cols = ["current", *nets]  # today, then every stage from the station's opening on (each its whole network)
    head = {"current": _when("current"), **{n: OPENS[n].capitalize() for n in nets}}
    r = s["reach"]
    j45, j45o = r["current"]["45"]["jobs"], r[open_net]["45"]["jobs"]
    url = f"{SITE}{DIR}/{s['slug']}"
    lines = _lines(s["lines"])
    title = f"{s['name']} ({lines}) : temps de parcours avec le Grand Paris Express"
    to = s["to"]
    both = [k for k in to["current"] if to["current"][k] is not None and to["gpe2031"].get(k) is not None]  # the landmark gaining most, in the snippet
    best = max(both, key=lambda k: to["current"][k] - to["gpe2031"][k], default=None)
    times = f"Vers {best} : {to['current'][best]} min aujourd'hui, {to['gpe2031'][best]} min en 2031. " if best else ""
    desc = (f"Temps de parcours en transports en commun depuis la gare {s['name']}, aujourd'hui et avec le Grand Paris "
            f"Express. {times}En 45 minutes : {_n(j45)} emplois aujourd'hui, {_n(j45o)} à l'ouverture {_of(opening)} "
            f"({OPENS[open_net]}).")
    imgs = [n for n in nets if (IMAGES / _img(s, n)).exists()]
    preview = f"{SITE}{DIR}/img/{_src(s, imgs[0])}" if imgs else None  # the opening's (the link preview)
    station = {"@context": "https://schema.org", "@type": "TrainStation", "name": f"Gare {s['name']} (Grand Paris Express)",
               "description": desc, "url": url, "geo": {"@type": "GeoCoordinates", "latitude": s["lat"], "longitude": s["lon"]},
               **({"image": preview} if preview else {})}
    out = [_head(title, desc, url, preview),
           _ld(station), _ld(_crumbs(("Carte", SITE), ("Gares", f"{SITE}{DIR}/"), (s["name"], url))),
           f'<nav><a href="/">← Carte</a> · <a href="/{DIR}/">Liste des gares</a></nav>',
           f"<h1>{e(s['name'])}</h1>",
           _badges(s),
           f'<p class="lead">À moins de {CUT} minutes en transports en commun</p>',
           '<table class="head"><tr><th></th>' + "".join(f"<th>{head[c]}</th>" for c in cols) + "</tr>"]
    for what, key in (("Emplois", "jobs"), ("Habitants", "pop")):
        v = {c: r[c]["45"][key] for c in cols}
        out.append(f"<tr><td>{what}</td>" + "".join(f"<td>{_n(v[c])}</td>" for c in cols) + "</tr>"
                   '<tr><td class="m">Gain</td><td></td>' +
                   "".join(f"<td>{_pct(v['current'], v[c]).strip(' ()')}</td>" for c in nets) + "</tr>")
    out.append("</table>")
    more = []
    if imgs:
        key = '<p class="key">' + " ".join(f'<span><i style="background:{c}"></i>{t}</span>' for c, t in GAIN_KEY) + "</p>"
        for n in imgs:
            link = f"/#o={s['lon']:.5f},{s['lat']:.5f}&n={n}&m=gain&cut={CUT}&z=10.6"
            out += [f'<h3>{_tranche(n)}</h3>',
                    f'<img src="img/{_src(s, n)}" width="1200" height="630" alt="Temps gagné en transports en commun '
                    f'depuis la gare {e(s["name"])}, {OPENS[n]} par rapport à aujourd\'hui">',
                    key,  # each image's colours right under it
                    f'<a class="go" href="{e(link)}">Ouvrir la carte</a>']
        more.append(f'<p>Images : temps gagné depuis la gare jusqu\'au point d\'arrivée, sur le réseau de chaque étape par '
                   f"rapport au réseau actuel, pour les lieux à moins de {CUT} minutes sur l'un ou l'autre. Ceux qui "
                   f"passent sous les {CUT} minutes sont colorés selon le temps gagné.</p>")
    out.append("<h2>Habitants et emplois accessibles</h2><table>")
    for what, key in (("Emplois", "jobs"), ("Habitants", "pop")):
        out.append(f'<tr class="g"><th>{what}</th>' + "".join(f"<th>{head[c]}</th>" for c in cols) + "</tr>")
        for k in MINUTES:
            out.append(f'<tr><td class="m">à {k} min</td>' + "".join(f"<td>{_n(r[c][str(k)][key])}</td>" for c in cols) + "</tr>")
    out.append("</table>")
    if to["current"]:
        out.append("<h2>Temps de parcours</h2><table><tr><th>Vers</th>" + "".join(f"<th>{head[c]}</th>" for c in cols) + "</tr>")
        for name in to["current"]:
            out.append(f"<tr><td>{e(name)}</td>" + "".join(
                f"<td>{to[c][name]} min</td>" if to[c].get(name) is not None else "<td>—</td>" for c in cols) + "</tr>")
        out.append("</table>")
    more.append('<p>Chaque étape avec tout le réseau du Grand Paris Express ouvert à cette date. '
               "Depuis la gare jusqu'au point d'arrivée : marche, attente et correspondances "
               "comprises, médiane sur les départs entre 8 h et 9 h un jour de semaine, d'après les horaires "
               "d'Île-de-France Mobilités, pour les nouvelles lignes horaires synthétiques à partir des temps de "
               "parcours, fréquences et correspondances prévus. Les habitants et les emplois sont ceux d'aujourd'hui dans tous les cas : les "
               "logements et emplois qui viendront autour des nouvelles gares ne sont pas comptés. Méthode et sources : "
               "<a href=\"/about\">à propos</a>.</p>")
    out.append(fold("".join(more)) + "</main></body></html>\n")
    return "".join(out)


def _index(st: list[dict]) -> str:
    e = html.escape
    title = "Les gares du Grand Paris Express : ce que change chaque nouvelle ligne"
    desc = ("Pour chacune des gares du Grand Paris Express, les habitants et emplois accessibles en transports en "
            "commun aujourd'hui et à chaque étape de l'ouverture des lignes, et l'isochrone depuis la gare.")
    out = [_head(title, desc, f"{SITE}{DIR}/", f"{SITE}preview.jpg"),
           _ld(_crumbs(("Carte", SITE), ("Gares", f"{SITE}{DIR}/"))),
           '<nav><a href="/">← Carte</a></nav>', "<h1>Les gares du Grand Paris Express</h1>",
           f'<p class="lead">Emplois à moins de {CUT} minutes en transports en commun</p>']
    for net in TRANCHES:
        ss = [s for s in st if TRANCHES.index(s["opens"]) <= TRANCHES.index(net)]
        sort = lambda k, label: f'<th><button type="button" class="sb" data-k="{k}">{label}</button></th>'
        out.append(f"<h2>{_tranche(net)}</h2>"
                   f'<table class="ix"><tr>{sort(0, "Gare")}{sort(1, _when("current"))}{sort(2, _when(net))}'
                   f'{sort(3, "Gain")}</tr>')
        for s in _by_line(ss, net):
            j, jo = s["reach"]["current"][str(CUT)]["jobs"], s["reach"][net][str(CUT)]["jobs"]
            own = "".join(_badge(x, "metro", *s["line_colours"][x])
                          for x, n in s["line_opens"].items() if TRANCHES.index(n) <= TRANCHES.index(net))
            conn = "".join(_badge(c["name"], c["mode"], c["colour"], c["text"]) for c in s.get("connects", []))
            ratio = f"{jo / j:.4f}" if j >= LOW_BASE else ""  # no ratio from almost nothing: last, whichever way
            out.append(f'<tr><td class="st"><span class="own">{own}</span><a href="{s["slug"]}">{e(s["name"])}</a>{conn}</td>'
                       f'<td data-v="{j:.0f}">{_n(j)}</td><td data-v="{jo:.0f}">{_n(jo)}</td>'
                       f'<td data-v="{ratio}">{_pct(j, jo).strip(" ()")}</td></tr>')
        out.append("</table>")
    out.append(fold(
        f"<p>{len(st)} gares des lignes 15, 16, 17 et 18. Pour chaque étape, les gares ouvertes à cette date et les emplois "
        f"à moins de {CUT} minutes de chacune, depuis la gare jusqu'au point d'arrivée, aujourd'hui et avec tout le réseau "
        "ouvert à cette date.</p><p>Les trajets partent de l'emplacement de la gare, "
               "aujourd'hui comme demain : là où il n'y a presque rien autour aujourd'hui, l'écart n'a pas de sens et "
               "n'est pas donné (—). Au-delà de cinq fois plus, il est donné en multiple (×10,4). Méthode et sources : "
               '<a href="/about">à propos</a>.</p>'))
    out.append(f"<script>{SORT_JS}</script></main></body></html>\n")
    return "".join(out)


# The index's tables sorted by a column on a click on its header (largest first, again: smallest first), the
# stations' line order back on "Gare". Rows without a value (no ratio from almost nothing) stay last.
SORT_JS = """for (const t of document.querySelectorAll("table.ix")) {
  const body = t.tBodies[0], rows = [...body.rows].slice(1);
  rows.forEach((r, i) => r.dataset.i = i);
  t.addEventListener("click", e => {
    const b = e.target.closest(".sb");
    if (!b) return;
    const k = +b.dataset.k, down = k && b.dataset.dir !== "down";
    for (const x of t.querySelectorAll(".sb")) { delete x.dataset.dir; x.parentNode.removeAttribute("aria-sort"); }
    if (k) { b.dataset.dir = down ? "down" : "up"; b.parentNode.setAttribute("aria-sort", down ? "descending" : "ascending"); }
    const v = r => { const s = r.cells[k].dataset.v; return s === "" ? null : +s; };
    const sorted = k ? rows.slice().sort((a, c) => { const x = v(a), y = v(c);
      return x === null ? (y === null ? 0 : 1) : y === null ? -1 : down ? y - x : x - y; })
      : rows.slice().sort((a, c) => a.dataset.i - c.dataset.i);
    for (const r of sorted) body.append(r);
  });
}"""


def _by_line(ss: list[dict], net: str) -> list[dict]:
    """A stage's stations, line by line (each station under its first line open at that date), along each line."""
    by: dict[str, list] = {}
    for s in ss:
        first = next(x for x, n in s["line_opens"].items() if TRANCHES.index(n) <= TRANCHES.index(net))
        by.setdefault(first, []).append(s)
    return [s for line in sorted(by, key=int) for s in _along(by[line])]


def _along(ss: list[dict]) -> list[dict]:
    """Stations along their line: nearest neighbour from the one farthest from their mean."""
    pts = np.array([[s["lon"] * 0.66, s["lat"]] for s in ss])
    left = list(range(len(ss)))
    k = int(np.argmax(np.hypot(*(pts - pts.mean(0)).T)))
    order = [k]
    left.remove(k)
    while left:
        k = min(left, key=lambda i: np.hypot(*(pts[i] - pts[order[-1]])))
        order.append(k)
        left.remove(k)
    return [ss[i] for i in order]


def pages() -> dict[str, str]:
    """Every page, by its address under the site's root ("gares/", "gares/<slug>"), from FIGURES (none without
    it): written by the export (write), served as they are by the local server (serve)."""
    if not FIGURES.exists():
        return {}
    st = json.loads(FIGURES.read_text())["stations"]
    out = {f"{DIR}/": _index(st)}
    for s in st:
        out[f"{DIR}/{s['slug']}"] = _page(s)
    # tables scroll sideways inside the page rather than widening it (phones)
    return {k: v.replace("<table", '<div class="tw"><table').replace("</table>", "</table></div>") for k, v in out.items()}


def write(out: Path) -> list[str]:
    """The pages into out/gares/ (<slug>.html, index.html: Cloudflare Pages serves them at /gares/<slug> and
    /gares/) with the images there are; their addresses (for the sitemap)."""
    d = out / DIR
    shutil.rmtree(d, ignore_errors=True)
    ps = pages()
    if not ps:
        return []
    (d / "img").mkdir(parents=True)
    for img in IMAGES.glob("*.jpg"):
        shutil.copyfile(img, d / "img" / img.name)
    shutil.copytree(FONTS, d / "fonts", ignore=shutil.ignore_patterns("*.css"))
    for path, page in ps.items():
        (out / (path + "index.html" if path.endswith("/") else path + ".html")).write_text(page, encoding="utf-8")
    return list(ps)


def serve(path: str) -> tuple[int, bytes, str] | None:
    """The local server's answer for an address under /gares (as Cloudflare Pages answers the export): status,
    body, content type (a redirect's body: its location); None: not a station page's address."""
    path = path.lstrip("/")
    if path == DIR:
        return 308, f"/{DIR}/".encode(), ""
    if path.startswith(f"{DIR}/img/") and path.endswith(".jpg"):
        f = IMAGES / path[len(f"{DIR}/img/"):]
        return (200, f.read_bytes(), "image/jpeg") if f.is_file() and f.parent == IMAGES else (404, b"", "")
    if path.startswith(f"{DIR}/fonts/") and path.endswith(".woff2"):
        f = FONTS / path[len(f"{DIR}/fonts/"):]
        return (200, f.read_bytes(), "font/woff2") if f.is_file() and f.parent == FONTS else (404, b"", "")
    if not path.startswith(f"{DIR}/"):
        return None
    page = pages().get(path.removesuffix(".html").removesuffix("index"))
    return (200, page.encode(), "text/html; charset=utf-8") if page else (404, b"", "")
