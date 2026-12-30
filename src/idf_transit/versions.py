"""What each timetable is made from, and the version that follows from it.

The maintainer, 2026-12-28: "files (timetables, station access data, stops locations) that automatically iterate the version number if
they are changed and signal trip times are stale, while matrices and network should also carry that fingerprint".

- **A timetable's version** is a digest of everything it is made from (``recipe``): IDFM's file, OpenStreetMap's extract, the map's day,
  the tables of corrections/ and results/, and the rules' own numbers. It is in the timetable's name, so a table that changes asks for
  another timetable, and the one before stays where it is. The rules written in the code keep a number raised by hand (corrections.VERSION,
  scenarios.FEED_VERSION, ...): a digest of the code would make everything out of date at each comment.
- **A network** is named after its timetable's and streets' bytes (network.network_cache_file), and a timetable holds no date of writing
  (stop_times.put): a change without effect on the timetable gives the same network, and nothing after it is out of date.
- **The map's lines and stations** follow the full timetable (``map_layers``): layers.load makes them again when it changed.
- **Left out**: the RER E's track to Houilles (rer_e.TRACK), read once from OpenStreetMap, which only draws the line.
- **Matrices, cities and station pages** name the network or the timetable they were made on. ``out_of_date`` compares, builds nothing,
  and says which file changed: the ``.source`` file beside each timetable keeps its recipe (``record``).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

ABSENT = "absent"  # a table that isn't there: no works list for the day, no LiDAR measure
MISSING = "missing"  # a downloaded file that isn't there yet

_SEEN: dict[str, dict[str, str]] = {}  # network -> its recipe: a process keeps the one it started with, whatever changes while it runs


def _tables(*paths: Path) -> dict[str, str]:
    """The project's own tables by name: the digest of their contents."""
    from .config import ROOT

    return {str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else p.name:
            hashlib.sha256(p.read_bytes()).hexdigest()[:16] if p.exists() else ABSENT for p in paths}


def _downloaded(name: str, path: Path) -> dict[str, str]:
    """A downloaded file: the digest of its contents, known again by its size and date (network._file_digest)."""
    from .network import _file_digest

    return {name: _file_digest(path)[:16] if path.exists() else MISSING}


def full() -> dict[str, str]:
    """The full timetable's (full_timetable.build)."""
    from . import full_timetable as ft

    return {"the map's day": str(ft.DAY), "full_timetable.VERSION": str(ft.VERSION), **_downloaded("IDFM's timetable", ft.FEED),
            **_tables(ft.WORKS, ft.FALLBACK)}


def map_layers() -> dict[str, str]:
    """The map's lines, stations and bus routes (layers.build_transit, build_bus_lines): of the full timetable, so the lines the
    model runs, those IDFM's file has no trip for at the moment included."""
    from . import layers

    return {"layers.VERSION": str(layers.VERSION), **full()}


def split() -> dict[str, str]:
    """What gives lines that share a stop a platform each (corrections.split), beside the timetable it is done on."""
    from . import corrections, station_platforms as sp
    from .config import SOURCES

    return {"corrections.SPLIT_VERSION": str(corrections.SPLIT_VERSION), "station_platforms.SCAN_VERSION": str(sp.SCAN_VERSION),
            **_downloaded("OpenStreetMap's extract", SOURCES["osm"].path), **_tables(sp.LENGTHS, sp.SHIFTS)}


def corrected() -> dict[str, str]:
    """The corrected timetable's (corrections.build): the current network's."""
    from . import corrections, depth, network, ratp_booklets, street_changes

    c, d = corrections.TABLES, depth.TABLES
    return {**full(), **split(), "corrections.VERSION": str(corrections.VERSION), "network.FIX_VERSION": str(network.FIX_VERSION),
            "street_changes.GRAPH_VERSION": str(street_changes.GRAPH_VERSION),
            **_tables(c / "entrances.csv", c / "entrance_links_removed.csv", c / "surface_transfers.csv", corrections.LIDAR_ACCESS,
                      ratp_booklets.TABLE, network.ISLANDS, *(d / f"{x}.csv" for x in ("wiki_values", "rer_values", "estimates", "guillaumes_3d", "cable_c1")),
                      *sorted(d.glob("line_*.csv")))}


def scenario(name: str) -> dict[str, str]:
    """A network's with the new lines (scenarios.build_feed), or without steps (step_free.filter_feed)."""
    from . import depth, new_stops, rer_e, scenarios, step_free
    from .config import ROOT

    if step_free.is_step_free(name):
        return {**_recipe(step_free.base(name)), "step_free.VERSION": str(step_free.VERSION)}
    c = ROOT / "corrections"
    out = {**corrected(), "scenarios.FEED_VERSION": str(scenarios.FEED_VERSION),
           **_tables(c / "gpe_entrances.csv", c / "gpe_extra_entrances.csv", c / "gpe_lifts.csv", depth.TABLES / "gpe.csv",
                     ROOT / "results" / "access" / "station_access_14.csv")}
    for f in scenarios.SGP_FILES:
        out |= _downloaded(f"the Société des grands projets' {f}", scenarios.RAW / f)
    return out | (_tables(rer_e.TABLE) if scenarios.has_rer_e(name) else {}) | (_tables(new_stops.TABLE) if scenarios.stops_opened(name) else {})


def _recipe(name: str) -> dict[str, str]:
    return corrected() if name == "current" else scenario(name)


def recipe(name: str) -> dict[str, str]:
    """Everything a network's timetable is made from today, by name: a file's digest, a rule's number or a day."""
    if name not in _SEEN:
        r = _recipe(name)
        if MISSING in r.values():  # downloaded later, maybe by this process
            return r
        _SEEN[name] = r
    return dict(_SEEN[name])


def version(r: dict[str, str]) -> str:
    return hashlib.sha256(json.dumps(r, sort_keys=True).encode()).hexdigest()[:10]


def record(feed: Path, name: str) -> None:
    """Beside a timetable about to be written: what it is made from."""
    feed.parent.mkdir(parents=True, exist_ok=True)
    feed.with_suffix(".source").write_text(json.dumps({"corrected": version(recipe("current")), "made_from": recipe(name)}, indent=1) + "\n")


def recorded(feed: Path) -> dict | None:
    """``record``'s, None for a timetable from before it (2026-12-28: its ``.source`` only names the full timetable under it)."""
    f = feed.with_suffix(".source")
    if not f.exists() or not f.read_text().startswith("{"):
        return None
    return json.loads(f.read_text())


def changes(was: dict[str, str], now: dict[str, str]) -> list[str]:
    """What differs between two recipes, in words."""
    out = []
    for k in [*now, *(k for k in was if k not in now)]:
        a, b = was.get(k), now.get(k)
        if a == b:
            continue
        if k.endswith("VERSION") or k == "the map's day":
            out.append(f"{k} {a or 'none'} to {b or 'none'}")
        else:
            out.append(f"{k} {'added' if a in (None, ABSENT) else 'removed' if b in (None, ABSENT) else 'changed'}")
    return out


def out_of_date(names: list[str], behind: list[str]) -> list[str]:
    """What the map shows that isn't of today's files and rules, a sentence each. ``behind``: the networks that go on with an earlier
    timetable (bundle.keep_built). Reads names and small files only."""
    from .network import feed_file, todays_feed

    out = []
    if behind:
        why: dict[str, None] = {}
        for n in behind:
            if r := recorded(feed_file(n)):
                why |= dict.fromkeys(changes(r["made_from"], recipe(n)))
            elif not why:  # one is enough: they go together
                was, now = (f.name.removesuffix("-gtfs.zip") for f in (feed_file(n), todays_feed(n)))
                why[f"{was} is now {now}, and networks this old don't say what changed"] = None
        out.append(f"The trip times are out of date: {', '.join(why)}. The map goes on with the previous networks "
                   f"({', '.join(behind)}). Nothing is built here: `idf-transit --scenario NAME bundle` does.")
    if len({(recorded(feed_file(n)) or {}).get("corrected") for n in names if feed_file(n).with_suffix(".source").exists()}) > 1:
        out.append("The networks aren't all of the same corrected timetable: comparing two of them mixes both changes.")
    if cities := [f"{n} {t} min" for n in names for t in _other_cities(n)]:
        out.append(f"One-hour cities of another network than the map's: {', '.join(cities)}. `idf-transit --scenario NAME access-maps` computes them again.")
    if pages := _other_pages():
        out.append(f"The station pages are of {pages}, not the map's timetables." + ("" if behind else " `idf-transit station-access` makes them again."))
    return out


def _other_cities(name: str) -> list[int]:
    """The time budgets whose one-hour city was made on another network than the one in use. A city carried over with its matrix
    (scripts/carry_matrices.py) names the earlier build: it is this network's when a stored run says so (scripts/matrix_runs.py)."""
    from . import bundle, scenarios
    from .config import DATA
    from .network import network_file
    from .settings import map_delays
    from .tab_layers import CITY_MINUTES

    out = []
    for t in CITY_MINUTES:
        f = scenarios.onehour_dir(name, minutes=t, delays=map_delays()) / "summary.json"
        if not f.exists() or not bundle.exists(name):
            continue
        body = f.read_bytes()
        if json.loads(body).get("settings", {}).get("network") == network_file(name).name:
            continue
        sha, folder = hashlib.sha256(body).hexdigest(), bundle.path_for(name).name
        runs = (json.loads(r.read_text())["networks"].get(name, {}) for r in (DATA / "runs").glob("*/run.json"))
        if not any(e.get("bundle") == folder and e["cities"].get(str(t), {}).get("summary.json") == sha for e in runs):
            out.append(t)
    return out


def _other_pages() -> str:
    """The timetables the station pages were made from, when they aren't the map's."""
    from . import station_access
    from .network import feed_file

    if not station_access.DATA.exists():
        return ""
    d = json.loads(station_access.DATA.read_text())
    return " and ".join(d[k] for k, n in (("feed", "current"), ("gpe_feed", "gpe2031")) if d.get(k) and d[k] != feed_file(n).name)
