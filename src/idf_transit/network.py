"""Build / load the multimodal R5 transport network (OSM streets + IDFM GTFS)."""

from __future__ import annotations

import csv
import datetime as dt
import logging
import os
import zipfile
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

from .config import CACHE, PROCESSED, ROOT, SOURCES

log = logging.getLogger(__name__)


def gtfs_path(scenario: str | None = None) -> Path:
    """The GTFS feed of a scenario (default: the one in use, ``config.SCENARIO``):
    IDFM's corrected (corrections.py), or the scenario's merged feed (built if missing). ``feed_file`` is the
    same path without building anything."""
    from . import config, corrections

    f = feed_file(scenario)
    if not f.exists():
        away(f)
        if f == corrections.feed_path():
            return corrections.corrected_feed()
        from . import scenarios

        return scenarios.build_feed(scenario or config.SCENARIO)
    return f


def current_gtfs(scenario: str | None = None) -> Path:
    """Today's version of a scenario's feed, built if missing, also where this process goes on with an earlier one (``SERVED``). For
    the commands that build networks only: a new feed is a new network, and its matrices are to compute again."""
    from . import config, corrections, scenarios

    scenario = scenario or config.SCENARIO
    return corrections.corrected_feed() if scenario == "current" else scenarios.build_feed(scenario)


SERVED: dict[str, Path] = {}  # scenario -> an earlier feed of it to go on with, in this process (bundle.keep_built)


# Pure path functions: nothing is built or rebuilt (cache keys, "is it there?").
def feed_file(scenario: str | None = None) -> Path:
    """Where a scenario's GTFS feed is (default: the one in use), built or not: today's version, or the earlier one the
    live server goes on with (``SERVED``)."""
    from . import config

    scenario = scenario or config.SCENARIO
    return SERVED.get(scenario) or todays_feed(scenario)


def todays_feed(scenario: str) -> Path:
    """Where today's version of a scenario's feed is, built or not (versions.py)."""
    from . import corrections, scenarios

    if scenario == "current":  # IDFM's feed with this project's corrections (corrections.py)
        return corrections.feed_path()
    return scenarios.feed_path(scenario)


def earlier_feeds(scenario: str) -> list[Path]:
    """The scenario's feeds of other versions than today's still here, the last built first: where they are, by the record beside each
    (versions.record)."""
    now = todays_feed(scenario)
    found = (now.parent.glob("IDFM-corrected-v*-gtfs.source") if scenario == "current" else
             now.parent.parent.glob(f"{scenario}-v*/{scenario}-v*-gtfs.source"))
    return [f.with_suffix(".zip") for f in sorted(found, key=lambda f: f.stat().st_mtime, reverse=True) if f.with_suffix(".zip") != now]


def stand_in(feed: Path) -> Path:
    """Beside where a timetable would be, what the maps need of one that stays on the Mac mini (scripts/mini_rebuild.sh
    fetch): its digest, which names the network, and its stops in R5's order with their coordinates."""
    return feed.with_name(feed.name + ".stand-in.npz")


def write_stand_in(feed: Path) -> Path:
    ids, ll = feed_stops(feed)
    with stand_in(feed).open("wb") as f:
        np.savez_compressed(f, digest=_file_digest(feed), ids=np.array(ids), ll=ll)
    return stand_in(feed)


def other_than_stand_in(feed: Path) -> bool:
    """Whether a timetable is here and isn't the one its stand-in is of."""
    return feed.exists() and stand_in(feed).exists() and _file_digest(feed) != str(np.load(stand_in(feed))["digest"])


def away(feed: Path) -> None:
    """Raise if a timetable is on the Mac mini only: built again here, it could get another name than the network's."""
    if not feed.exists() and stand_in(feed).exists():
        raise FileNotFoundError(f"{feed.name} stays on the Mac mini. To copy it here, at home: scripts/mini_rebuild.sh timetables")


def feed_stop_ids(feed: Path) -> list[str]:
    """The feed's stops in R5's order (``idf_raptor.gtfs_stop_ids``)."""
    if not feed.exists() and stand_in(feed).exists():
        return np.load(stand_in(feed))["ids"].tolist()
    import idf_raptor

    return list(idf_raptor.gtfs_stop_ids(str(feed)))


def feed_stops(feed: Path) -> tuple[list[str], np.ndarray]:
    """The feed's stops in R5's order, and their (lat, lon), NaN where unknown."""
    if not feed.exists() and stand_in(feed).exists():
        z = np.load(stand_in(feed))
        return z["ids"].tolist(), z["ll"]
    ids = feed_stop_ids(feed)
    with zipfile.ZipFile(feed) as z, z.open("stops.txt") as f:
        t = pd.read_csv(f, dtype=str, usecols=["stop_id", "stop_lat", "stop_lon"]).drop_duplicates("stop_id").set_index("stop_id")
    return ids, t.reindex(ids)[["stop_lat", "stop_lon"]].to_numpy(float)


def osm_file(scenario: str | None = None) -> Path:
    """The routing OSM extract (``osm_path`` rebuilds it first when stale); the
    same for step-free networks, whose walks avoid steps instead (step_free)."""
    return OSM_FIXED


def network_file(scenario: str | None = None) -> Path:
    """A scenario's network (default: the one in use) named as r5py names the network of its extract and feed: what
    bundles, matrices and caches are named after. R5 itself builds from its copy of the extract
    (``r5_network.r5_osm``), kept under another name."""
    return network_cache_file(osm_file(scenario), feed_file(scenario))


# Station platforms are often mapped as closed area outlines
# (railway=platform / public_transport=platform). R5 doesn't route across
# areas: it loads the outline as a ring-shaped path that joins the rest of the
# station only at a few nodes, often at the platform ends. A stop (or a grid
# cell) linked to the ring then walks round it: at Chessy, 1.1 km / 14 min to
# leave the RER platform. We keep the rings walkable (they may be the only
# connection between station footways) but make them unlinkable, using R5's own
# rule that edges tagged covered=yes are never linked to (TypeOfEdgeLabeler).
# Pedestrian areas (squares, station forecourts: highway=pedestrian/footway +
# area=yes) have the same problem and get the same treatment.
# Private footpaths (footway/path/steps... with access or foot = private/no,
# e.g. SNCF track-side paths) get the same treatment: R5 walks them, and a cell
# linked to one may be far from any public street along it (next to Dugommier,
# a 15-min walk to a stop instead of 1 min). Private roads of gated estates
# (residential/service) keep linking normally: residents do use them.
# Elevator ways (highway=elevator) are not walkable in R5: retag as footway.
# Expressways (motorroad=yes: "route pour automobiles", the N 118, N 6, N 19 and
# their slip roads) forbid pedestrians, but R5 reads only highway=* and walks them
# when foot isn't tagged: retag foot=no. A cell beside the N 118 near Orsay
# (48.70978, 2.18796) attached to it and walked 1.3 km edges to the next
# interchanges: 308 residents in 120 min, against 217k within 45 min 100 m away.
# Carriageways whose pavements are mapped as their own ways (sidewalk=separate on every side, or
# separate on one and no on the other) aren't walked: people walk the pavements. R5 walks any road
# without foot=no, so a wheelchair rolled down 50 km/h slip roads of Boulevard du Général Kœnig
# (Neuilly) beside a pavement with steps. Roads with a pavement drawn on them (sidewalk=both/left/
# right/yes) or with no information stay walkable, and so do living and pedestrian streets.
OSM_FIXED = PROCESSED / "osm_walk_fixed.osm.pbf"

# Walking islands: groups of walkable ways with no walkable connection to the
# rest of the network (rail yards, estates whose only exits are tagged
# access=private, ...). R5 deletes islands under 40 vertices; bigger ones stay,
# and a grid cell or stop linked to one can only reach the island (origin) or be
# reached from it (destination). find_islands() lists their ways; fix_osm()
# leaves them out, so cells and stops link to the main network instead.
ISLANDS = ROOT / "corrections" / "osm_walk_islands.txt"  # in the repo: a clone builds the same network
FIX_VERSION = 5  # bump when the rules below change: the fixed extract is rebuilt


FOOTPATHS = {"footway", "path", "steps", "pedestrian", "cycleway", "bridleway", "corridor"}


def _is_private_footpath(way) -> bool:
    t = way.tags
    return t.get("highway") in FOOTPATHS and (t.get("access") in ("private", "no") or t.get("foot") in ("private", "no"))


def _is_expressway(way) -> bool:
    """Pedestrians forbidden by law (motorroad=yes) but not tagged so for R5."""
    t = way.tags
    return t.get("motorroad") == "yes" and t.get("foot") not in ("yes", "designated", "permissive", "no")


# off (2026-12-11): it leaves holes where the separate pavements aren't joined up (NOTES.md)
SEPARATE_PAVEMENTS_RULE = False
WALKED_CARRIAGEWAYS = {"living_street", "pedestrian", "footway", "path", "steps", "cycleway", "bridleway", "track",
                       "corridor", "platform", "elevator"}


def _pavements_separate(way) -> bool:
    """A road whose pavements are all mapped as separate ways (its carriageway isn't walked)."""
    t = way.tags
    if t.get("highway") in WALKED_CARRIAGEWAYS or t.get("foot") in ("yes", "designated", "permissive", "no"):
        return False
    both = t.get("sidewalk:both") or t.get("sidewalk")
    if both in ("separate",):
        return True
    left, right = t.get("sidewalk:left"), t.get("sidewalk:right")
    if both == "no" and "separate" in (left, right):
        left, right = left or "no", right or "no"
    return "separate" in (left, right) and left in ("separate", "no") and right in ("separate", "no")


def _is_area_ring(way) -> bool:
    """Closed way that R5 would load as a ring-shaped path around an area."""
    tags = way.tags
    platform = (
        tags.get("railway") == "platform"
        or tags.get("public_transport") == "platform"
        or tags.get("highway") == "platform"
    )
    plaza = tags.get("highway") in ("pedestrian", "footway") and tags.get("area") == "yes"
    return (platform or plaza) and len(way.nodes) > 3 and way.nodes[0].ref == way.nodes[-1].ref


# The routing extract leaves out what R5 never reads, so it is smaller and
# faster to write and to load: buildings that aren't routable (the bulk of the
# extract), nodes no kept way uses (except the few tagged ones R5 reads: bike
# share, park and ride), and relations other than turn restrictions.
# osmlib splits streets at nodes shared by any two ways *not tagged building*
# (OSM.writeWay), routable or not, so every other way is kept as is. Nodes
# come back in C++ (BackReferenceWriter) with the ways that use them. Same
# network, checked vertex for vertex and isochrone for isochrone.


def _keep_way(way) -> bool:  # routable for R5
    t = way.tags
    return ("highway" in t or "park_ride" in t or t.get("railway") == "platform"
            or t.get("public_transport") == "platform" or t.get("amenity") == "parking")


def _keep_node(node) -> bool:  # standalone nodes R5 reads
    t = node.tags
    return "park_ride" in t or t.get("amenity") in ("bicycle_rental", "parking")


def extract_stamp(version: int, inputs: list[Path]) -> str:
    """What an OSM extract was made with, for its ``.version`` file: the rules' version, then its inputs' contents."""
    import hashlib

    digests = [_file_digest(p) if p.exists() else "" for p in inputs]
    return f"{version}\n{hashlib.sha256('|'.join(digests).encode()).hexdigest()}\n"


def extract_is_current(dst: Path, version: int, inputs: list[Path]) -> bool:
    """Whether ``dst`` was made by these rules from inputs with these contents, whatever their dates: a new clone, a copy
    or a second download of the same file changes nothing. An extract from before 2026-12-24 has only the version in its
    ``.version``: it is judged by the dates, one last time, and its inputs' contents are written down."""
    stamp = dst.with_name(dst.name + ".version")
    if not dst.exists() or not stamp.exists():
        return False
    was = stamp.read_text()
    if was.split() == [str(version)]:
        if dst.stat().st_mtime <= max(p.stat().st_mtime for p in inputs if p.exists()):
            return False
        stamp.write_text(extract_stamp(version, inputs))
        return True
    return was == extract_stamp(version, inputs)


def fix_osm(src: Path | None = None, dst: Path = OSM_FIXED, force: bool = False) -> Path:
    """Write the slim, fixed copy of the OSM extract used for routing (rules above), unless it is there already."""
    import osmium

    src = src or SOURCES["osm"].path
    if not force and extract_is_current(dst, FIX_VERSION, [src, ISLANDS]):
        return dst
    made_with = extract_stamp(FIX_VERSION, [src, ISLANDS])
    islands = {int(x) for x in ISLANDS.read_text().split()} if ISLANDS.exists() else set()
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".part.osm.pbf")
    n = {"platforms": 0, "plazas": 0, "elevators": 0, "islands": 0, "private": 0, "expressways": 0, "carriageways": 0}
    with osmium.BackReferenceWriter(str(tmp), ref_src=str(src), overwrite=True, remove_tags=False) as w:
        # nodes: the few tagged ones R5 reads on their own (selected in C++); the
        # others come back with the ways that use them
        for node in osmium.FileProcessor(str(src), osmium.osm.NODE).with_filter(
                osmium.filter.KeyFilter("park_ride", "amenity")):
            if _keep_node(node):
                w.add_node(node)
        for obj in osmium.FileProcessor(str(src), osmium.osm.WAY | osmium.osm.RELATION):
            if obj.is_relation():
                # BackReferenceWriter would bring back the members of a relation,
                # including removed island ways: skip restrictions on removed ways
                # (car-only anyway, and R5 can't resolve them without the way)
                if obj.tags.get("type") == "restriction" and not any(
                        m.type == "w" and m.ref in islands for m in obj.members):
                    w.add_relation(obj)
            elif "building" in obj.tags and not _keep_way(obj):
                continue  # neither routable nor counted for intersections
            elif obj.id in islands:
                n["islands"] += 1
            elif _is_area_ring(obj):
                w.add_way(obj.replace(tags=dict(obj.tags) | {"covered": "yes"}))
                plaza = obj.tags.get("area") == "yes" and obj.tags.get("highway") in ("pedestrian", "footway")
                n["plazas" if plaza else "platforms"] += 1
            elif _is_private_footpath(obj):
                w.add_way(obj.replace(tags=dict(obj.tags) | {"covered": "yes"}))
                n["private"] += 1
            elif SEPARATE_PAVEMENTS_RULE and _pavements_separate(obj):
                w.add_way(obj.replace(tags=dict(obj.tags) | {"foot": "no"}))
                n["carriageways"] += 1
            elif _is_expressway(obj):
                w.add_way(obj.replace(tags=dict(obj.tags) | {"foot": "no"}))
                n["expressways"] += 1
            elif obj.tags.get("highway") == "elevator":
                w.add_way(obj.replace(tags=dict(obj.tags) | {"highway": "footway"}))
                n["elevators"] += 1
            else:
                w.add_way(obj)
    tmp.rename(dst)
    dst.with_name(dst.name + ".version").write_text(made_with)
    log.info("Fixed OSM (%.0f MB): unlinkable outlines of %d platforms and %d pedestrian areas; %d elevator ways "
             "walkable; %d ways of walking islands removed; %d private footpaths unlinkable; %d expressway ways and "
             "%d carriageways with separate pavements not walkable", dst.stat().st_size / 1e6, n["platforms"], n["plazas"],
             n["elevators"], n["islands"], n["private"], n["expressways"], n["carriageways"])
    return dst


def osm_path(scenario: str | None = None) -> Path:
    """The OSM extract used for routing (the station-footway fix applied), rebuilt
    first if its inputs' contents changed. Same path as ``osm_file``."""
    return fix_osm()


def read_gtfs(name: str, **kw) -> pd.DataFrame:
    """A table of the GTFS feed, all columns as strings."""
    with zipfile.ZipFile(gtfs_path()) as zf, zf.open(name) as f:
        return pd.read_csv(f, dtype=str, **kw)


def _read_gtfs_table(zf: zipfile.ZipFile, name: str, **kw) -> pd.DataFrame | None:
    if name not in zf.namelist():
        return None
    with zf.open(name) as f:
        return pd.read_csv(f, dtype=str, **kw)


def trips_per_day(gtfs: Path | None = None) -> pd.Series:
    """Number of scheduled trips for every date covered by the GTFS feed."""
    gtfs = gtfs or gtfs_path()
    with zipfile.ZipFile(gtfs) as zf:
        cal = _read_gtfs_table(zf, "calendar.txt")
        cdates = _read_gtfs_table(zf, "calendar_dates.txt")
        trips = _read_gtfs_table(zf, "trips.txt", usecols=["service_id"])
    n_trips = trips["service_id"].value_counts()

    active: dict[pd.Timestamp, set[str]] = {}
    days = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    if cal is not None and len(cal):
        for row in cal.itertuples(index=False):
            dates = pd.date_range(row.start_date, row.end_date)
            mask = [getattr(row, days[d.weekday()]) == "1" for d in dates]
            for d in dates[mask]:
                active.setdefault(d, set()).add(row.service_id)
    if cdates is not None and len(cdates):
        cdates["date"] = pd.to_datetime(cdates["date"], format="%Y%m%d")
        for row in cdates.itertuples(index=False):
            s = active.setdefault(row.date, set())
            if row.exception_type == "1":
                s.add(row.service_id)
            else:
                s.discard(row.service_id)
    counts = {d: int(n_trips.reindex(list(s)).fillna(0).sum()) for d, s in active.items()}
    return pd.Series(counts).sort_index()


def nearest_weekday(day: dt.date) -> dt.date:
    """``day``, or on a weekend the nearest weekday: Saturday the Friday before, Sunday the Monday after."""
    return day - dt.timedelta(1) if day.weekday() == 5 else day + dt.timedelta(1) if day.weekday() == 6 else day


def map_day() -> dt.date:
    """The map's day for a network built now (NOTES.md 2026-12-22, "The map's day is the timetable's download day"):
    the day IDFM's feed was downloaded (download.downloaded_on: the snapshot's date, or the day of a download from
    IDFM), the nearest weekday on a weekend, or the day the maintainer chose (corrections/map_day.csv), kept for that
    download and every later one until another is chosen (NOTES.md 2026-12-26 and 27). Not recorded (a file put there by hand, or downloaded before the
    dates were recorded): the file's own date, with a warning. ``IDF_DAY`` (YYYY-MM-DD) fixes the day."""
    if os.environ.get("IDF_DAY"):
        return dt.date.fromisoformat(os.environ["IDF_DAY"])
    stamp = _feed_stamp()
    if stamp is None:  # nothing downloaded yet: nothing to build either
        return nearest_weekday(dt.date.today())
    return _map_day(*stamp)


def _feed_stamp() -> tuple[str, int, int] | None:
    raw = SOURCES["gtfs"].path
    if not raw.exists():
        return None
    st = raw.stat()
    return str(raw), st.st_size, st.st_mtime_ns


MAP_DAYS = ROOT / "corrections" / "map_day.csv"  # the day chosen, from the download it is given for on


@lru_cache(maxsize=4)
def _map_day(raw: str, size: int, mtime_ns: int) -> dt.date:
    from .download import downloaded_on

    day, how = downloaded_on("gtfs")
    if day is None:
        day = dt.datetime.fromtimestamp(mtime_ns / 1e9).date()
        log.warning("The map's day from %s's own date, %s (%s): `idf-transit download` records it", Path(raw).name, day, how)
    with MAP_DAYS.open(newline="", encoding="utf-8") as f:
        chosen = max((r for r in csv.DictReader(f) if r["feed_downloaded"] <= day.isoformat()),
                     key=lambda r: r["feed_downloaded"], default=None)
    out = dt.date.fromisoformat(chosen["day"]) if chosen else nearest_weekday(day)
    log.info("The map's day: %s (IDFM's feed downloaded on %s, %s%s)", out, day, how,
             f", another day chosen: {chosen['reason']}" if chosen else "")
    return out


def day_file(gtfs: Path) -> Path:
    """Where a feed built by the model (corrected, scenario, step-free) records its map's day."""
    return gtfs.with_name(gtfs.name.removesuffix(".zip") + ".day")


def record_day(gtfs: Path, day: dt.date) -> None:
    day_file(gtfs).write_text(day.isoformat() + "\n")


@lru_cache(maxsize=8)
def representative_weekday(gtfs: Path | None = None, weekday: int = 1) -> dt.date:
    """The day a network is built and queried on. Default feed: the scenario in use's, a step-free network its base
    network's (so both are compared on the same day). A feed built since the download-day rule records its day
    beside it (``day_file``, ``map_day`` when it was built). A feed built before keeps the day it had: the given
    weekday (default Tuesday) with the most scheduled trips (``busiest_weekday``), so nothing built moves. ``IDF_DAY``
    (YYYY-MM-DD) fixes the day instead."""
    if os.environ.get("IDF_DAY"):  # a fixed day (a validation network: the day PRIM was asked about)
        return dt.date.fromisoformat(os.environ["IDF_DAY"])
    if gtfs is None:
        from . import config, step_free

        gtfs = gtfs_path(step_free.base(config.SCENARIO))
    if day_file(Path(gtfs)).exists():
        return dt.date.fromisoformat(day_file(Path(gtfs)).read_text().strip())
    return busiest_weekday(gtfs, weekday)


def busiest_weekday(gtfs: Path, weekday: int = 1) -> dt.date:
    """The rule before the download day: the given weekday (default Tuesday) with the most scheduled trips, which
    avoids public and school holidays."""
    tpd = trips_per_day(gtfs)
    candidates = tpd[tpd.index.day_of_week == weekday]
    if candidates.empty:
        raise ValueError("No such weekday in the GTFS feed")
    best = candidates.idxmax()
    log.info("Representative day: %s (%s trips)", best.date(), f"{candidates.max():,}")
    return best.date()


GTFS_FEEDS = CACHE / "gtfs_feeds"  # parsed GTFS feeds (R5 MapDB), reused across network builds
# r5py's cache folder (r5py.util.config.Config.CACHE_DIR), computed here: importing
# r5py starts the JVM, which must not happen before import_r5py sets its heap size
R5PY_CACHE = Path(os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_CACHE_HOME")
                  or Path(os.environ["HOME"]) / ".cache") / "r5py"
_DIGESTS = CACHE / "file_digests.json"


def _file_digest(path: Path) -> str:
    """r5py's FileDigest of a file (blake2s of its bytes, r5py.util.file_digest),
    memoised by size and modification time. Doesn't import r5py (see R5PY_CACHE)."""
    import hashlib
    import json

    if not path.exists() and stand_in(path).exists():
        return str(np.load(stand_in(path))["digest"])
    known = json.loads(_DIGESTS.read_text()) if _DIGESTS.exists() else {}
    st = path.stat()
    key = f"{path.resolve()}|{st.st_size}|{st.st_mtime_ns}"
    if key not in known:
        with path.open("rb") as f:
            known[key] = hashlib.file_digest(f, "blake2s").hexdigest()
        _DIGESTS.parent.mkdir(parents=True, exist_ok=True)
        _DIGESTS.write_text(json.dumps(known, indent=0))
    return known[key]


def network_cache_file(osm: Path, gtfs: Path, allow_errors: bool = True) -> Path:
    """Where r5py looks for this network (r5py.TransportNetwork's digest)."""
    import hashlib

    digest = hashlib.sha256((_file_digest(osm) + _file_digest(gtfs) + f"{allow_errors}").encode()).hexdigest()
    return R5PY_CACHE / f"{digest}.transport_network"


# --------------------------------------------------------------------------- #
# The R5 network itself (r5_network module, loaded on first call)
# --------------------------------------------------------------------------- #
def load_network(allow_errors: bool = True):
    """The ``r5py.TransportNetwork`` of the scenario in use, built first if needed
    (r5_network.load_network)."""
    from . import r5_network

    return r5_network.load_network(allow_errors)


def stop_index() -> dict[str, int]:
    """GTFS stop_id -> R5 stop index, for the network in use: its feed's stops in R5's order, read from stops.txt
    alone, no JVM (``idf_raptor.gtfs_stop_ids``; the same as R5's own, ``r5_network.stop_index``, on every network:
    tests/test_build_timetable.py)."""
    return _stop_index(str(gtfs_path()))


@lru_cache(maxsize=4)
def _stop_index(feed: str) -> dict[str, int]:
    import idf_raptor

    return {sid: i for i, sid in enumerate(idf_raptor.gtfs_stop_ids(feed))}


def ensure_distance_tables(reference: bool = True) -> None:
    from . import r5_network

    r5_network.ensure_distance_tables(reference)


def scrub_java() -> None:
    from . import r5_network

    r5_network.scrub_java()


def reference_used() -> bool:
    """Whether an R5 reference computation ran in this process (R5's caches kept)."""
    import sys

    m = sys.modules.get("idf_transit.r5_network")
    return bool(m and m._JAVA["reference"])


def write_islands() -> int:
    """Find walking islands in the extract in use (``netbuild.find_islands``) and record them for ``fix_osm``, which
    then rebuilds the extract without them (``osm_path``). Returns how many are new."""
    from . import netbuild

    ways = netbuild.find_islands()
    known = {int(x) for x in ISLANDS.read_text().split()} if ISLANDS.exists() else set()
    if ways - known or not ISLANDS.exists():  # rewriting it unchanged would make the OSM extract look stale
        ISLANDS.parent.mkdir(parents=True, exist_ok=True)
        ISLANDS.write_text("\n".join(map(str, sorted(ways | known))) + "\n")
    log.info("%d island ways recorded in %s (%d new)", len(ways | known), ISLANDS, len(ways - known))
    return len(ways - known)
