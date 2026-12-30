"""The timetable pages (/horaires/, ticket #70, in French): the timetable the isochrones are computed on, line by line and
stop by stop, as published (the map's default), and with the delays applied when the optional module is on (--delays:
as_run.py, through stretch.rs, the code the map then runs).

The index has the rail lines (metro, RER, train, tram) by mode, then the buses in their own
section, by département, then by number: the département of a line's origin, the first stop of the first timetable on its
page, or of its terminus when the origin is outside Île-de-France. The trains put back in place of works (full_timetable.py) are greyed in the tables. A bus line's page lists the rail stations it connects with: those the engine can transfer to
from one of its stops, from the bundle's transfers (the ones the isochrones take, R5's walks within 1 km and IDFM's
declared transfers), with the shortest walk. The tab icon is linked, not
inlined: 2,000 pages each carrying 65 KB of icons weighed twice the timetables. Published by the web export (write) and served by the local server:
the current network, and the Grand Paris Express's new lines at each of the map's stages (NewLines), whose networks add them and change
nothing else.
"""

from __future__ import annotations

import csv
import datetime as dt
import html
import json
import logging
import os
import re
import zipfile
from collections import defaultdict
from functools import lru_cache

import numpy as np

log = logging.getLogger(__name__)

RAIL = {"metro": "Métro", "rer": "RER", "transilien": "Trains (Transilien et TER)", "tram": "Tramway"}
MODE_NAME = {**{"metro": "Métro", "rer": "RER", "transilien": "Train", "tram": "Tramway"}, "bus": "Bus", "other": "Autre"}
BLOCK_S, MIDDLE_S = 7200.0, 8.5 * 3600  # stretch.rs BLOCK_S, MIDDLE_S
MONTHS = "janvier février mars avril mai juin juillet août septembre octobre novembre décembre".split()
DAYS = "lundi mardi mercredi jeudi vendredi samedi dimanche".split()
CSS = """
  .lines a { display: inline-block; margin: 0 6px 3px 0; }
  .buses { columns: 20em; column-gap: 24px; margin: 4px 0 10px; }
  .buses a { display: flex; gap: 6px; align-items: baseline; break-inside: avoid; margin: 0 0 3px; color: inherit;
             text-decoration: none; }
  .buses a:hover { text-decoration: underline; }
  .buses .chip { flex: none; min-width: 3em; }
  .line { margin: 4px 0; }
  .net b { font-weight: 600; }
  details { margin: 4px 0; }
  summary { cursor: pointer; }
  .chip { display: inline-block; min-width: 1.6em; padding: 0 4px; border-radius: 3px; color: #fff; text-align: center;
          font-weight: 600; font-size: 13px; }
  /* a line's title stays in view: a link from the map's trip detail opens the page far below its top (the user) */
  h1.line-title small { font-size: 14px; font-weight: 400; color: #555; margin-left: 8px; }
  h1.line-title { position: sticky; top: 0; z-index: 2; background: #fafafa; margin: 0 0 12px; padding: 10px 0 8px; border-bottom: 1px solid #ddd; }
  .tt { overflow-x: auto; margin: 6px 0 20px; }
  .tt table { border-collapse: collapse; font-variant-numeric: tabular-nums; font-size: 12.5px; }
  .tt th, .tt td { padding: 2px 5px; border-bottom: 1px solid #eee; white-space: nowrap; text-align: right; }
  .tt th:first-child, .tt td:first-child { text-align: left; position: sticky; left: 0; background: #fff; }
  .tt .late { display: block; color: #b35900; }
  .tt td.now { background: #eef4fc; }
  .tt td.trip { background: #dbe8fb; } .tt td.trip-end { background: #2370cd; color: #fff; font-weight: 600; }
  .tt td.trip-end .late, .tt td.trip-end .off { color: #fff; } .tt td:first-child.trip-stop { background: #dbe8fb; font-weight: 600; }
  .trip-note { border-left: 3px solid #2370cd; padding: 4px 10px; background: #eef4fc; }
  .tt td.back, .back-t { color: #8c8c8c; }
  .late-t { color: #b35900; }
  .legend { border-left: 3px solid #b35900; padding: 4px 10px; background: #fff8f0; }
  .tt .off { display: block; color: #b00; }
  dl { display: grid; grid-template-columns: max-content 1fr; gap: 4px 14px; }
  dt { font-weight: 600; } dd { margin: 0; }
  .gares { border-collapse: collapse; margin: 4px 0; font-variant-numeric: tabular-nums; }
  .gares td { padding: 1px 10px 1px 0; } .gares td:last-child { text-align: right; }
"""


# ?h=HH:MM (the map's departure hour): each timetable scrolled to its first departure from then, that column marked,
# and the index's links carrying the hour on (the user: "opening at the hour of the isochrones")
HOUR_JS = """<script>
(() => {
  const q = new URLSearchParams(location.search), h = q.get("h"), m = /^(\\d{1,2}):(\\d{2})$/.exec(h || "");
  if (!m) return;
  const at = +m[1] * 3600 + +m[2] * 60;
  for (const a of document.querySelectorAll('a[href^="/horaires/"]')) a.href += (a.href.includes("?") ? "&" : "?") + "h=" + h;
  const secs = c => c.dataset.s === undefined ? NaN : +c.dataset.s;  // from the day's midnight (the eve's negative)
  for (const box of document.querySelectorAll(".tt")) {
    const row = box.querySelector("tr");
    if (!row) continue;
    const cells = [...row.children].slice(1), k = cells.findIndex(c => secs(c) >= at);
    if (k < 0) continue;
    for (const tr of box.querySelectorAll("tr")) tr.children[k + 1]?.classList.add("now");
    box.scrollLeft = cells[k].offsetLeft - row.children[0].offsetWidth;
  }
  // &de=<stop>&d=<s>&vers=<stop>&a=<s> (the map's trip detail, 41-detail.js): that very departure, found by its two
  // stops and its two times to the second, marked from one stop to the other
  if (!q.get("d") || !q.get("a")) return;
  const DAY = 86400, same = (x, y) => (((x - y) % DAY) + DAY) % DAY === 0, d = +q.get("d"), a = +q.get("a");
  const hms = s => { s = ((s % DAY) + DAY) % DAY; return `${Math.floor(s / 3600)}:${String(Math.floor(s / 60) % 60).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`; };
  const arrival = c => +(c.dataset.a ?? c.dataset.s), name = tr => tr.children[0].textContent;
  const find = () => {
    for (const box of document.querySelectorAll(".tt")) {
      const rows = [...box.querySelectorAll("tr")];
      for (let i = 0; i < rows.length; i++) if (name(rows[i]) === q.get("de")) for (let c = 1; c < rows[i].children.length; c++) {
        if (!same(secs(rows[i].children[c]), d)) continue;
        const j = rows.findIndex((tr, x) => x > i && name(tr) === q.get("vers") && same(arrival(tr.children[c]), a));
        if (j > 0) return { box, rows, i, j, c };
      }
    }
    return null;
  };
  const hit = find(), note = document.createElement("p"), what = `${q.get("de")} ${hms(d)} → ${q.get("vers")} ${hms(a)}`;
  note.className = "trip-note";
  if (!hit) {
    note.textContent = `Le départ de votre trajet (${what}) n'est pas dans ces tableaux.`;
    document.querySelector("dl")?.after(note);
    return;
  }
  note.textContent = `Le départ de votre trajet : ${what}.`;
  hit.box.before(note);
  document.querySelectorAll(".tt td.now").forEach(c => c.classList.remove("now"));
  for (let r = hit.i; r <= hit.j; r++) hit.rows[r].children[hit.c].classList.add("trip");
  for (const [r, s] of [[hit.i, d], [hit.j, a]]) {
    const cell = hit.rows[r].children[hit.c];
    cell.classList.add("trip-end"); cell.firstChild.textContent = hms(s);
    hit.rows[r].children[0].classList.add("trip-stop");
  }
  const cell = hit.rows[hit.i].children[hit.c];
  hit.box.scrollLeft = cell.offsetLeft - hit.box.clientWidth / 2;
  cell.scrollIntoView({ block: "center", inline: "nearest" });
})();
</script>"""


def _natural(s: str):
    return [(0, int(x), "") if x.isdigit() else (1, 0, x.lower()) for x in re.findall(r"\d+|\D+", s)]


def _date(d: dt.date) -> str:
    return f"{DAYS[d.weekday()]} {d.day} {MONTHS[d.month - 1]} {d.year}"


DATASET = "offre-horaires-tc-gtfs-idfm"  # Île-de-France Mobilités' open data portal


def _source() -> str:
    """The timetable's data: IDFM's dataset, and when its file was downloaded (download.py's record)."""
    from .download import downloaded_at, downloaded_on

    day, at = downloaded_on("gtfs")[0], downloaded_at("gtfs")
    when = f", fichier GTFS téléchargé le {_date(day)}" + (f" à {at.hour} h {at.minute:02d}" if at else "") if day else ""
    return ("Île-de-France Mobilités, jeu de données <a href=\"https://data.iledefrance-mobilites.fr/explore/dataset/"
            f"{DATASET}/\" target=\"_blank\" rel=\"noopener\">{DATASET}</a>{when}")


def _hm(s: int) -> str:
    """H:MM, marked when it falls on the day before (−1) or after (+1)."""
    mark = "" if 0 <= s < 86400 else f"<sup>{'+1' if s >= 86400 else '−1'}</sup>"
    return f"{s // 3600 % 24}:{s // 60 % 60:02d}{mark}"


def _hms(s: int) -> str:
    return f"{s // 3600 % 24}:{s // 60 % 60:02d}:{s % 60:02d}"


@lru_cache(maxsize=1)
def feed_routes() -> dict:
    """The current feed's routes in the bundle's numbering: their route_id and short_name. The order is the parsed
    feed's (~8 s: the trips give it, not routes.txt), so it's kept on disk, one small file per feed."""
    from .config import CACHE
    from .network import _file_digest, feed_file

    feed = feed_file()
    f = CACHE / "route_ids" / f"{_file_digest(feed)}.json"
    if not f.exists():
        import idf_raptor

        r = idf_raptor.Timetable(str(feed)).routes()
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps({k: [str(x) for x in r[k]] for k in ("route_id", "short_name")}))
        tmp.replace(f)
    return json.loads(f.read_text())


def slugs(route_names) -> dict[int, str]:
    """Each route's page name under /horaires/, by its number in the bundle (``route_names``: the bundle's, checked)."""
    r = feed_routes()
    if r["short_name"] != [str(x) for x in route_names]:
        raise ValueError("the bundle's lines/ and its feed disagree: idf-transit bundle --lines")
    return {i: x.split(":")[-1] for i, x in enumerate(r["route_id"])}


def _restored_trips(feed) -> list[tuple[str, tuple[int, ...], tuple[int, ...]]]:
    """The trains full_timetable.py put back in place of works: their route_id, stops (the bundle's numbers) and
    departures, in seconds of the map's day (the night after it: past 24:00). Its own trips only: a service it only
    marked ("...:full-timetable-<day>") is a trip it took out, and the generated lines say so on their pages."""
    import idf_raptor
    import pandas as pd

    from .full_timetable import SERVICE

    shift = {SERVICE: 0, f"{SERVICE}-night": 86400}
    mark, rows = SERVICE.encode() + b":", []
    with zipfile.ZipFile(feed) as z:
        trips = pd.read_csv(z.open("trips.txt"), dtype=str, usecols=["route_id", "service_id", "trip_id"])
        trips = trips[trips.service_id.isin(shift)].set_index("trip_id")
        with z.open("stop_times.txt") as f:  # 1.2 GB: only its lines of these trips are parsed (0.7 s)
            head, tail = next(csv.reader([f.readline().decode("utf-8-sig")])), b""
            while block := f.read(1 << 24):
                block = tail + block
                cut = block.rfind(b"\n") + 1
                block, tail = block[:cut], block[cut:]
                if mark in block:
                    rows += [x.decode() for x in block.split(b"\n") if x.startswith(mark)]
            if tail.startswith(mark):
                rows.append(tail.decode())
    number = {s: i for i, s in enumerate(idf_raptor.gtfs_stop_ids(str(feed)))}
    calls = defaultdict(list)
    for x in csv.DictReader(rows, fieldnames=head):
        if x["trip_id"] in trips.index and x["departure_time"]:
            h, m, s = map(int, x["departure_time"].split(":"))
            calls[x["trip_id"]].append((int(x["stop_sequence"]), number[x["stop_id"]], h * 3600 + m * 60 + s))
    out = []
    for t, c in calls.items():
        c.sort()
        late = shift[trips.service_id[t]]
        out.append((trips.route_id[t], tuple(s for _, s, _ in c), tuple(d + late for *_, d in c)))
    return out


class Data:
    """The current network's timetable of the map's day, published and with its delays, and what the pages group it by."""

    def __init__(self):
        from . import as_run, bundle, fallback_lines
        from .config import WALK_MM_PER_S
        from .network import feed_file, map_day
        from .settings import map_delays

        self.day = map_day()
        b = bundle.Bundle(bundle.path_for("current"), grid=False)
        self.published = b.timetable(self.day)
        L = b._lines()
        self.names, self.agency, self.colour = L["route_name"], L["route_agency"], L["route_color"]
        self.pattern_route, self.stop_name = np.asarray(L["pattern_route"]), L["stop_name"]
        self.pattern_mode = b.pattern_modes()
        self.delays = map_delays()
        gaps, ride = as_run.factors(b)
        self.factors = gaps, ride
        self.delayed = as_run.stretch(self.published, gaps, ride) if self.delays else None
        self.measured = as_run.table()
        self.days = as_run.captured()
        self.route_id = feed_routes()["route_id"]
        self.slug = slugs(self.names)
        self.by_slug = {s: i for i, s in self.slug.items()}
        po = self.published["pattern_offsets"]
        stops = self.published["pattern_stops"]
        self.patterns = defaultdict(list)  # route -> its patterns
        for p, r in enumerate(self.pattern_route):
            self.patterns[int(r)].append(p)
        self.mode = {r: str(self.pattern_mode[ps[0]]) for r, ps in self.patterns.items()}
        stop_routes = defaultdict(set)
        for p, r in enumerate(self.pattern_route):
            for s in stops[po[p]:po[p + 1]]:
                stop_routes[int(s)].add(int(r))
        self.stations = self._stations()
        # the rail stations each bus line connects with: the engine's own transfers (the bundle's, the ones the
        # isochrones take), from one of its stops to a platform there, with the shortest walk of each
        self.bus_stations = defaultdict(dict)  # bus route -> {station name: (walk seconds, rail routes)}
        off, flat = self.published["street_transfer_offsets"], self.published["street_transfers"].reshape(-1, 2)
        bus_of = {s: [r for r in rs if self.mode[r] == "bus"] for s, rs in stop_routes.items()}
        rail_of = {s: [r for r in rs if self.mode[r] in RAIL] for s, rs in stop_routes.items()}
        for a in range(len(off) - 1):
            buses = bus_of.get(a)
            if not buses:
                continue
            for c, mm in flat[off[a] // 2:off[a + 1] // 2]:
                rails = rail_of.get(int(c))
                if not rails:
                    continue
                sec, name = int(mm) / WALK_MM_PER_S, str(self.stop_name[c])
                for bus in buses:
                    old = self.bus_stations[bus].get(name)
                    self.bus_stations[bus][name] = (min(sec, old[0]) if old else sec, (old[1] if old else set()) | set(rails))
        # where a line's timetable comes from beyond the published one
        self.generated = set(fallback_lines.read().route_id)
        self.restored = self._find_restored(_restored_trips(feed_file()))
        self.departement = self._departements(b._stop_ll())

    def _stations(self) -> dict[int, list[str]]:
        """The stations of each rail line, in the order of its longest pattern, the others' stops slotted after theirs."""
        po, stops, out = self.published["pattern_offsets"], self.published["pattern_stops"], {}
        for r, ps in self.patterns.items():
            if self.mode[r] not in RAIL:
                continue
            order: list[str] = []
            for p in sorted(ps, key=lambda p: -(po[p + 1] - po[p])):
                prev = None
                for s in stops[po[p]:po[p + 1]]:
                    n = str(self.stop_name[s])
                    if n not in order:
                        order.insert(order.index(prev) + 1 if prev is not None else len(order), n)
                    prev = n
            out[r] = order
        return out

    def tables(self, r: int) -> list[int]:
        """The line's patterns with a departure that day, in the order of its page: the most departures first."""
        n = self.published["n_trips"]
        return sorted((p for p in self.patterns[r] if int(n[p])), key=lambda p: (-int(n[p]), p))

    def times(self, p: int, what: str = "departures") -> np.ndarray:
        """The pattern's published times that day: a row per trip, a column per stop."""
        pub = self.published
        n, ln = int(pub["n_trips"][p]), int(pub["pattern_offsets"][p + 1] - pub["pattern_offsets"][p])
        base = int(pub["time_offsets"][p])
        return np.asarray(pub[what][base:base + n * ln]).reshape(n, ln)

    def ends(self, r: int) -> tuple[int, int]:
        """The line's origin and terminus: the first and last stops of the first timetable on its page."""
        po, p = self.published["pattern_offsets"], self.tables(r)[0]
        return int(self.published["pattern_stops"][po[p]]), int(self.published["pattern_stops"][po[p + 1] - 1])

    def _find_restored(self, trips) -> dict[int, set[int]]:
        """Pattern -> its trips (rows of ``times``) that were put back in place of works."""
        po, stops = self.published["pattern_offsets"], self.published["pattern_stops"]
        want = {(self.by_slug[r.split(":")[-1]], s, d) for r, s, d in trips}
        out, found = defaultdict(set), set()
        for r in {r for r, _, _ in want}:
            for p in self.tables(r):
                s = tuple(int(x) for x in stops[po[p]:po[p + 1]])
                for t, row in enumerate(self.times(p)):
                    k = (r, s, tuple(int(x) for x in row))
                    if k in want:
                        out[p].add(t)
                        found.add(k)
        if len(found) < len(want):
            log.warning("%d of the %d trains put back in place of works are not in the tables", len(want - found), len(want))
        return dict(out)

    def _departements(self, stop_ll: np.ndarray) -> dict[int, str]:
        """Each bus line's département: its origin's, or its terminus's when the origin is outside Île-de-France ("" when
        both are). Lines without a departure that day: none."""
        import geopandas as gpd

        from .layers import load_departements

        rs = [r for r, m in self.mode.items() if m == "bus" and self.tables(r)]
        deps = load_departements()
        self.departement_name = dict(zip(deps.departement, deps.nom))
        out = dict.fromkeys(rs, "")
        for end in (1, 0):  # the terminus, then the origin over it
            ll = stop_ll[[self.ends(r)[end] for r in rs]]
            at = gpd.GeoSeries(gpd.points_from_xy(ll[:, 1], ll[:, 0]), crs=4326).to_crs(deps.crs)
            for code, shape in zip(deps.departement, deps.geometry):
                out.update((rs[i], code) for i in np.flatnonzero(at.within(shape)))
        return out

    # ---- pieces ------------------------------------------------------------------------------------------------------
    def chip(self, r: int) -> str:
        c = str(self.colour[r] or "777777")
        span = f"<span class=\"chip\" style=\"background:#{html.escape(c)}\">{html.escape(str(self.names[r]))}</span>"
        return f"<a href=\"/horaires/{self.slug[r]}\">{span}</a>"

    def bus(self, r: int) -> str:
        """A bus line in the index: its number, its origin and its terminus (its network on hover, and for the search)."""
        a, z = (html.escape(str(self.stop_name[s])) for s in self.ends(r))
        return self.chip(r).replace("<a ", f"<a title=\"{html.escape(str(self.agency[r]))}\" ", 1).replace("</a>", f"{a} → {z}</a>")

    def sorted_routes(self, rs) -> list[int]:
        return sorted(rs, key=lambda r: (_natural(str(self.names[r])), str(self.agency[r])))


class NewLines(Data):
    """The Grand Paris Express lines a future network adds, with their generated timetable (scenarios.py): what a line's
    page reads, on that network's bundle. Its other lines are the current network's, on their own pages."""

    def __init__(self, scenario: str):
        from . import as_run, bundle, scenarios
        from .network import map_day
        from .settings import map_delays

        self.scenario, self.day = scenario, map_day()
        b = bundle.Bundle(bundle.path_for(scenario), grid=False)
        self.published = b.timetable(self.day)
        L = b._lines()
        self.names, self.agency, self.colour = L["route_name"], L["route_agency"], L["route_color"]
        self.pattern_route, self.stop_name = np.asarray(L["pattern_route"]), L["stop_name"]
        self.pattern_mode = b.pattern_modes()
        self.delays = map_delays()
        self.factors = as_run.factors(b)
        self.delayed = as_run.stretch(self.published, *self.factors) if self.delays else None
        self.measured = {}
        self.patterns = defaultdict(list)
        for p, r in enumerate(self.pattern_route):
            if str(self.agency[r]).startswith(as_run.NEW_LINES):
                self.patterns[int(r)].append(p)
        self.mode = {r: str(self.pattern_mode[ps[0]]) for r, ps in self.patterns.items()}
        self.stations = self._stations()
        # which section of the line each route is (line 15 has two in 2031: the ring and the South service)
        self.section = {}
        for r in self.patterns:
            ring = len(self.stations[r]) < max(int(self.published["pattern_offsets"][p + 1] - self.published["pattern_offsets"][p])
                                               for p in self.patterns[r])
            hits = [x for x in scenarios.sections_for(scenario) if x.line == str(self.names[r]) and x.loop == ring]
            if len(hits) != 1:
                raise ValueError(f"{scenario}: line {self.names[r]} matches {len(hits)} sections")
            self.section[r] = hits[0]
        self.slug = {r: f"{scenario}-{x.route}" for r, x in self.section.items()}
        self.by_slug = {s: r for r, s in self.slug.items()}
        self.route_id = {r: f"GPE:{x.route}" for r, x in self.section.items()}
        self.generated, self.restored, self.bus_stations = set(), {}, {}

    def route(self, r: int) -> str:
        """The line in words: its ends, or the ring."""
        st = self.stations[r]
        return "la rocade complète" if self.section[r].loop else f"{st[0]} – {st[-1]}"


def stages() -> list[str]:
    """The map's future networks that are built."""
    from . import bundle
    from .scenarios import MAP_NETWORKS

    return [s for s in MAP_NETWORKS if s != "current" and bundle.exists(s)]


STAGE = {"gpe2027": "fin 2027", "gpe2029": "fin 2029", "gpe2031": "2031"}


@lru_cache(maxsize=1)
def data() -> Data:
    return Data()


@lru_cache(maxsize=None)
def new_lines(scenario: str) -> NewLines:
    return NewLines(scenario)


def pages_of(scenario: str, lines) -> dict[int, str]:
    """Each route's page, by its number in the bundle of ``scenario`` (``lines``: that bundle's lines/): the trip detail's
    links. A future network has its new lines first, then the current network's, in the same order (checked)."""
    if scenario == "current":
        return slugs(lines["route_name"])
    if scenario not in stages():  # the step-free networks: their own numbering
        return {}
    new = new_lines(scenario).slug
    n = len(new)
    if sorted(new) != list(range(n)):
        return new
    try:
        return {**new, **{n + i: x for i, x in slugs(lines["route_name"][n:]).items()}}
    except ValueError:
        return new


@lru_cache(maxsize=None)
def pattern_pages(b, current) -> list[str | None]:
    """Each pattern's timetable page, by its number in the bundle ``b``: the trip detail's links. None where the page doesn't
    hold the pattern's trains, those of a line a future network runs otherwise than today (the RER E and line J around the
    branch to Mantes): the pages are the current network's, its bundle ``current``."""
    scenario, lines = b.s["scenario"], b._lines()
    slug = pages_of(scenario, lines)
    pages = [slug.get(int(r)) for r in lines["pattern_route"]]
    if scenario == "current" or not slug:
        return pages
    today = defaultdict(set)
    for _, stops, trains in _trains(current, pattern_pages(current, current)):
        today[stops] |= trains
    own = set(new_lines(scenario).slug.values())
    for p, stops, trains in _trains(b, [None if x in own else x for x in pages]):
        if not trains <= today[stops]:
            pages[p] = None
    return pages


def _trains(b, pages: list[str | None]):
    """Per pattern with a page: its number, that page with the stops' names, and its trains of the map's day, each its times."""
    from .network import map_day

    t, names = b.timetable(map_day()), b._lines()["stop_name"]
    for p, page in enumerate(pages):
        if page is None:
            continue
        a, z, n, o = (int(x) for x in (t["pattern_offsets"][p], t["pattern_offsets"][p + 1], t["n_trips"][p], t["time_offsets"][p]))
        size = n * (z - a)
        times = np.concatenate([t[k][o:o + size].reshape(n, z - a) for k in ("departures", "arrivals")], axis=1)
        yield p, (page, *(str(names[s]) for s in t["pattern_stops"][a:z])), {x.tobytes() for x in times}


def _every(line: str) -> str:
    """The trains of a new line, in words (scenarios._headway)."""
    from .scenarios import _headway

    def t(h: float) -> str:
        m, s = divmod(_headway(line, int(h * 3600)), 60)
        return f"{m} min" + (f" {s}" if s else "")
    return f"toutes les {t(8)} de 7 h à 10 h et de 16 h à 20 h, {t(6)} avant 6 h 30 et après 21 h, {t(12)} le reste du temps"


def _page(title: str, body: str) -> str:
    from .webmap import ABOUT_CSS

    return ("<!DOCTYPE html>\n<html lang=\"fr\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
            f"<title>{html.escape(title)} — Isochrones Grand Paris Express · Île-de-France</title>"
            "<link rel=\"icon\" href=\"/favicon.ico\" sizes=\"32x32 48x48 96x96\">"
            "<link rel=\"apple-touch-icon\" href=\"/apple-touch-icon.png\">"
            + f"<style>{ABOUT_CSS.read_text(encoding='utf-8')}{CSS}</style></head><body><main>" + body
            + "</main>" + HOUR_JS + "</body></html>\n")


def index_html() -> str:
    d = data()
    out = ["<nav><a href=\"/\">← Retour à la carte</a></nav>\n<h1>Horaires</h1>\n",
           f"<p>Les horaires sur lesquels la carte calcule ses temps de trajet : ceux du {_date(d.day)}, ligne par ligne et "
           "arrêt par arrêt. " + ("En noir, l'horaire publié par Île-de-France Mobilités. En orange, ce que le modèle suppose "
           "qui circule vraiment, avec les retards et les suppressions comptés en moyenne : une estimation, pas une mesure. "
           if d.delays else "L'horaire publié par Île-de-France Mobilités, sans retards : la carte est construite sans eux. ")
           + "Les lignes ferrées sont rangées par mode, les bus par département, puis par numéro. "
           "La page de chaque bus donne les gares qu'il dessert."
           + (" Les horaires des lignes nouvelles du Grand Paris Express sont générés." if stages() else "") + "</p>\n"
           + f"<p>Données : {_source()}.</p>\n"
           "<p><input type=\"search\" id=\"find\" placeholder=\"Chercher une ligne (38, RER B, T3a…)\" "
           "autocomplete=\"off\" style=\"font:inherit;padding:6px 8px;width:100%;max-width:360px;box-sizing:border-box\"></p>\n"]
    new = [(s, new_lines(s)) for s in stages()]
    if new:
        out.append("<h2>Métro : Grand Paris Express</h2>\n<p>Les lignes nouvelles de chaque étape de la carte. Le reste du réseau y "
                   "garde les horaires d'aujourd'hui.</p>\n")
        for s, g in new:
            for r in sorted(g.patterns, key=lambda r: (_natural(str(g.names[r])), not g.section[r].loop)):
                out.append(f"<div class=\"line\">{g.chip(r)} {STAGE[s]} · {html.escape(g.route(r))} · {len(g.stations[r])} gares</div>\n")
    for mode, title in RAIL.items():
        rails = d.sorted_routes(r for r in d.stations if d.mode[r] == mode)
        if not rails:
            continue
        out.append(f"<h2>{title}</h2>\n")
        for r in rails:
            out.append(f"<div class=\"line\">{d.chip(r)} {html.escape(str(d.agency[r]))} · {len(d.stations[r])} gares</div>\n")
    n = d.published["n_trips"]
    idle = {r for r, ps in d.patterns.items() if not any(int(n[p]) for p in ps)}  # no departure that day: not in the map
    by_dep = defaultdict(list)
    for r, dep in d.departement.items():
        by_dep[dep].append(r)
    n_idle = sum(d.mode[r] == "bus" for r in idle)
    out.append(f"<h2>Bus</h2>\n<p>{f'{len(d.departement):,}'.replace(',', chr(0x202f))} lignes, rangées dans le département "
               "de leur origine, le premier arrêt du premier horaire de leur page, ou de leur terminus quand l'origine est "
               f"hors d'Île-de-France. {n_idle} autres "
               "lignes n'ont aucun départ ce jour-là : elles ne comptent pas dans la carte et ne sont pas "
               "listées.</p>\n")
    for dep in sorted(by_dep, key=lambda x: (x == "", x)):  # both ends outside the region: last
        rs = sorted(by_dep[dep], key=lambda r: (_natural(str(d.names[r])), str(d.stop_name[d.ends(r)[0]]).lower()))
        title = f"{d.departement_name[dep]} ({dep})" if dep else "Hors d'Île-de-France"
        out.append(f"<details class=\"net\"><summary><b>{html.escape(title)}</b> · {len(rs)} ligne{'s' if len(rs) > 1 else ''}</summary>"
                   f"<div class=\"buses\">{''.join(d.bus(r) for r in rs)}</div></details>\n")
    others = [r for r, m in d.mode.items() if m == "other"]
    if others:
        out.append("<h2>Autres</h2>\n<div class=\"lines\">" + "".join(d.chip(r) for r in d.sorted_routes(others))
                   + "</div>\n")
    out.append(FIND_JS)
    return _page("Horaires", "".join(out))


# the index's search: the lines whose number matches, or from three letters their origin, terminus or network, their
# sections opened, the others hidden
FIND_JS = """<script>
(() => {
  const box = document.getElementById("find");
  if (!box) return;
  const norm = t => t.normalize("NFD").replace(/[\\u0300-\\u036f]/g, "").toLowerCase().trim();
  const MODES = { rer: "RER", bus: "Bus", tram: "Tramway", t: "Tramway", metro: "Métro", m: "Métro", train: "Trains" };
  const sections = [...document.querySelectorAll("main h2")].map(h => {
    const items = [];
    for (let n = h.nextElementSibling; n && n.tagName !== "H2"; n = n.nextElementSibling) if (n.matches("details, .line")) items.push(n);
    return { h, items };
  });
  const show = (a, on) => { a.style.display = on ? "" : "none"; };
  box.addEventListener("input", () => {
    let q = norm(box.value), mode = null;
    const m = /^(rer|bus|tram|metro|train|m|t)\\s+(.+)$/.exec(q) || /^(rer)(.+)$/.exec(q);
    if (m && MODES[m[1]]) { mode = MODES[m[1]]; q = m[2].trim(); }
    if (!q) { for (const s of sections) { s.h.hidden = false; for (const d of s.items) { d.hidden = false; d.open = false; d.querySelectorAll("a").forEach(a => show(a, true)); } } return; }
    const inMode = s => !mode || s.h.textContent.startsWith(mode);
    const chips = s => s.items.flatMap(d => [...d.querySelectorAll(".buses a, .line a")].map(a => ({ a, d, name: norm(a.querySelector(".chip").textContent) })));
    const all = sections.filter(inMode).flatMap(chips);
    const exact = all.filter(x => x.name === q);
    const about = a => q.length > 2 && norm(a.textContent + " " + a.title).includes(q);
    const hits = new Set((exact.length ? exact : all.filter(x => x.name.startsWith(q) || about(x.a))).map(x => x.a));
    for (const s of sections) {
      let shown = false;
      for (const d of s.items) {
        const net = inMode(s) && q.length > 2 && norm((d.querySelector("summary") || d).textContent).includes(q);  // a département, a rail network by its name
        let any = net;
        for (const a of d.querySelectorAll(".buses a, .line a")) {
          const on = net || hits.has(a) || !!a.closest(".line");
          show(a, on); any = any || hits.has(a);
        }
        d.hidden = !any; d.open = any; shown = shown || any;
      }
      s.h.hidden = !shown;
    }
  });
})();
</script>"""


def _factor(x: float) -> str:
    return f"× {x:.3f}".replace(".", ",")


def _new_line(d: NewLines, r: int) -> str:
    """What a new line's page says of its timetable: generated, how, and its other stages."""
    x = d.section[r]
    out = [f"<dt>Réseau</dt><dd>Grand Paris Express, {html.escape(d.route(r))}, tel que la carte le suppose : "
           f"{STAGE[d.scenario]}.</dd>",
           "<dt>Horaire</dt><dd>Généré, le même tous les jours : aucun horaire n'est encore publié pour cette ligne. Un train "
           f"{_every(x.line)}, premiers et derniers départs vers 5 h 30 et 0 h 30. Ces fréquences sont des hypothèses de ce "
           "projet.</dd>",
           "<dt>Trajets</dt><dd>" + ("Les temps entre gares sont ceux prévus par la Société des grands projets."
                                     if None not in x.times else
                                     "Les temps entre gares sont ceux prévus par la Société des grands projets, sauf sur la partie "
                                     "est, où ils sont estimés d'après les distances.") + "</dd>"]
    if x.loop:
        out.append("<dt>Rocade</dt><dd>Dans le modèle, chaque train fait un tour et demi depuis Pont de Sèvres, pour qu'aucun "
                   "trajet ne demande de changer en chemin. Une gare du second passage apparaît donc deux fois dans le "
                   "tableau, et les trains y passent presque deux fois plus souvent dans ce sens. C'est une hypothèse favorable : l'exploitation prévue n'est pas forcément celle-là.</dd>")
    others = [(s, g, q) for s in stages() for g in [new_lines(s)] for q in g.patterns
              if g.section[q].line == x.line and (s, g.section[q].route) != (d.scenario, x.route)]
    if others:
        out.append("<dt>Voir aussi</dt><dd>" + " · ".join(
            f"<a href=\"/horaires/{g.slug[q]}\">{STAGE[s]}, {html.escape(g.route(q))}</a>" for s, g, q in others) + "</dd>")
    return "".join(out)


def line_html(slug: str) -> str | None:
    from . import as_run

    d = next((g for s in stages() if slug.startswith(f"{s}-") for g in [new_lines(s)]), None) or data()
    r = d.by_slug.get(slug)
    if r is None:
        return None
    new = isinstance(d, NewLines)
    name, agency, mode = str(d.names[r]), str(d.agency[r]), d.mode[r]
    ps = d.patterns[r]
    pub = d.published
    po, stops, n_trips = pub["pattern_offsets"], pub["pattern_stops"], pub["n_trips"]
    out = ["<nav><a href=\"/horaires/\">← Tous les horaires</a></nav>\n",
           f"<h1 class=\"line-title\">{d.chip(r)} {MODE_NAME.get(mode, mode)} {html.escape(name)}{f', {STAGE[d.scenario]}' if new else ''}"
           f"<small>{'horaire généré' if new or d.route_id[r] in d.generated else f'horaire du {_date(d.day)}'}</small></h1>\n<dl>"]
    if new:
        out.append(_new_line(d, r))
    else:
        out.append(f"<dt>Réseau</dt><dd>{html.escape(agency)}</dd>"
                   f"<dt>Horaire</dt><dd>Celui du {_date(d.day)} et de la nuit qui suit.</dd>"
                   f"<dt>Données</dt><dd>{_source()}.</dd>")
    rid = d.route_id[r]
    if rid in d.generated:
        out.append("<dt>Origine</dt><dd>Aucun horaire publié dans les deux semaines : horaires générés comme ceux du Grand "
                   "Paris Express, à partir de son dernier jour de semaine ordinaire. Les passages sont réguliers.</dd>")
    back = sum(len(d.restored.get(p, ())) for p in ps)
    if back:
        out.append(f"<dt>Travaux</dt><dd>{back} train{'s rétablis' if back > 1 else ' rétabli'} à la place de travaux, <span class=\"back-t\">en "
                   "gris</span> dans les tableaux (voir <a href=\"/about\">À propos</a>).</dd>")
    gaps, ride = (float(x[ps[0]]) for x in d.factors)
    if d.delays:
        key = (mode, name, agency)
        if key in d.measured:  # the table holds the factors as applied (disturbed_network.py raises them before)
            out.append(f"<dt>Retards</dt><dd>Intervalles {_factor(gaps)}, temps de parcours {_factor(ride)}, "
                       f"d'après la capture du {', '.join(f'{x.day} {MONTHS[x.month - 1]}' for x in d.days)} et la "
                       "ponctualité publiée (voir <a href=\"/about\">À propos</a>).</dd>")
        elif agency.startswith(as_run.NEW_LINES):
            out.append(f"<dt>Retards</dt><dd>La moyenne des lignes 1, 4 et 14 : intervalles {_factor(gaps)}, "
                       f"temps de parcours {_factor(ride)}.</dd>")
        else:
            out.append("<dt>Retards</dt><dd>Aucune correction : la ligne suit son horaire publié.</dd>")
    else:
        out.append("<dt>Retards</dt><dd>Non comptés : la carte est construite sans eux.</dd>")
    if mode == "bus" and d.bus_stations.get(r):
        at = d.bus_stations[r]
        rows = "".join(f"<tr><td>{html.escape(st)}</td><td>{''.join(d.chip(x) for x in d.sorted_routes(at[st][1]))}</td>"
                       f"<td>{max(1, round(at[st][0] / 60))} min</td></tr>"
                       for st in sorted(at, key=lambda st: (at[st][0], st.lower())))
        out.append(f"<dt>Gares</dt><dd><details><summary>{len(at)} gare{'s' if len(at) > 1 else ''} où changer à pied, "
                   "avec la marche la plus courte depuis un arrêt de la ligne (environ)</summary>"
                   f"<table class=\"gares\">{rows}</table></details></dd>")
    total = sum(int(n_trips[p]) for p in ps)
    out.append(f"<dt>Départs</dt><dd>{total} sur {len(ps)} parcours.</dd></dl>\n")
    late = d.delays and (gaps != 1 or ride != 1)
    if late:
        out.append("<p class=\"legend\"><b>En noir, l'horaire publié</b> par Île-de-France Mobilités. <b class=\"late-t\">En "
                   "orange, ce que le modèle suppose qui circule vraiment</b> : les mêmes départs, décalés pour coûter en "
                   "moyenne ce que coûtent à cette ligne ses retards et ses suppressions. « Retiré par le modèle » : le modèle "
                   "remplace des passages irréguliers par moins de passages réguliers, qui coûtent autant d'attente en "
                   "moyenne. Un départ retiré n'est pas un bus supprimé : ce jour-là, il peut passer, mais en retard ou "
                   "collé au précédent. L'orange n'est affiché que quand il diffère du noir. Ce sont des estimations, pas des "
                   "mesures : un jour donné, les trains et les bus ne passent pas forcément à ces heures-là. La carte calcule sur "
                   "l'orange pour un départ au hasard et dans les onglets Ville, Habitants et Emplois, sur le noir pour un "
                   "départ calé sur l'horaire.</p>\n")
    elif d.delays:
        out.append("<p class=\"legend\">L'horaire publié par Île-de-France Mobilités. Sans correction pour cette ligne, le "
                   "modèle suppose qu'elle circule comme publié.</p>\n")
    out.append("<p>+1 marque une heure de la nuit suivante, −1 un départ de la veille. Les heures sont arrondies à la minute "
               "inférieure : le survol d'une case donne les secondes.</p>\n")
    for p in d.tables(r):
        n, ln, base = int(n_trips[p]), int(po[p + 1] - po[p]), int(pub["time_offsets"][p])
        sp = stops[po[p]:po[p + 1]]
        dep, arr, back = d.times(p), d.times(p, "arrivals"), d.restored.get(p, ())
        late = None
        if d.delayed is not None and (d.factors[0][p] != 1 or d.factors[1][p] != 1):
            late = np.asarray(d.delayed["departures"][base:base + n * ln]).reshape(n, ln)
        off = np.zeros(n, bool)
        if late is not None:  # stretch.rs's rule: a trip whose start leaves its two-hour block no longer runs
            start = dep[:, 0].astype(float)
            middle = MIDDLE_S + np.round((start - MIDDLE_S) / BLOCK_S) * BLOCK_S
            off = np.abs((start - middle) * d.factors[0][p]) > BLOCK_S / 2
        head = (f"<h3>{html.escape(str(d.stop_name[sp[0]]))} → {html.escape(str(d.stop_name[sp[-1]]))}, "
                f"{n} départ{'s' if n > 1 else ''}" + (f", dont {len(back)} rétabli{'s' if len(back) > 1 else ''}" if back else "")
                + (f", dont {off.sum()} retiré{'s' if off.sum() > 1 else ''} par le modèle" if off.any() else "")
                + "</h3>\n")
        rows = []
        for k, s in enumerate(sp):
            cells = []
            for t in range(n):
                x = int(arr[t, k] if k == ln - 1 else dep[t, k])
                c = _hm(x)
                if off[t]:
                    c += "<span class=\"off\">retiré par le modèle</span>"
                elif late is not None:
                    y = int(late[t, k])
                    if y // 60 != x // 60:
                        c += f"<span class=\"late\" title=\"{_hms(y)}\">{_hm(y)}</span>"
                cells.append(f"<td{' class="back"' if t in back else ''} title=\"{_hms(x)}{', rétabli' if t in back else ''}\" data-s=\"{x}\"{f' data-a="{int(arr[t, k])}"' if arr[t, k] != x else ''}>{c}</td>")
            rows.append(f"<tr><td>{html.escape(str(d.stop_name[s]))}</td>{''.join(cells)}</tr>")
        out.append(head + f"<div class=\"tt\"><table>{''.join(rows)}</table></div>\n")
    return _page(f"Horaires {MODE_NAME.get(mode, mode)} {name}", "".join(out))


def write(out) -> list[str]:
    """The published pages (the web export): the index and every line's timetable into out/horaires/. Their
    addresses, for the sitemap."""
    import shutil
    from pathlib import Path

    d = Path(out) / "horaires"
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True)
    (d / "index.html").write_text(index_html(), encoding="utf-8")
    addresses = ["horaires/"]
    for slug in [*(x for s in stages() for x in new_lines(s).by_slug), *data().by_slug]:
        html = line_html(slug)
        if html:
            (d / f"{slug}.html").write_text(html, encoding="utf-8")
            addresses.append(f"horaires/{slug}")
    return addresses


def serve(path: str) -> tuple[int, bytes, str]:
    """The local server's answer under /horaires: status, body (a redirect's: its location), content type."""
    path = path.strip("/")
    if path == "horaires":
        return 200, index_html().encode(), "text/html; charset=utf-8"
    body = line_html(path.split("/", 1)[1])
    return (200, body.encode(), "text/html; charset=utf-8") if body else (404, b"", "")
