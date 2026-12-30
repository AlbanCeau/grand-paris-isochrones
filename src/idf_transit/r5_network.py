"""The R5 transport network in the JVM: loading and building it, its stop index,
walking islands, and R5's walking tables (dropped and rebuilt to save memory).
Pure paths and feeds (no Java) stay in the network module, which forwards to
this one."""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

from .config import CACHE
from .jvm import import_r5py
from .network import (GTFS_FEEDS, R5PY_CACHE, _file_digest, gtfs_path, network_cache_file,
                      osm_path)

log = logging.getLogger(__name__)


# Memory: R5's walking tables (stop -> street vertex distances, ~5 GB of Java hash
# maps), the egress tables R5 derives from them per point set, and the pattern
# shapes are only needed to build the Rust engine's own copies (cached on disk,
# engine.export_egress) and by the R5 reference functions (identity checks,
# engine="r5"). scrub_java() drops them once the Rust copies exist;
# ensure_distance_tables() rebuilds the walking tables when R5 needs them again
# (Rust, ~10 s). Once a process has needed them, they are kept. IDF_SCRUB=0 keeps
# them all along (settings.Runtime.scrub).
def find_islands(network=None, origin=(48.862041, 2.346202)) -> set[int]:
    """OSM ids of ways whose walkable edges are all cut off from the main walking
    network (one unlimited walk search from ``origin``, Châtelet by default): the
    reference of ``netbuild.find_islands`` (tests/test_islands.py)."""
    import numpy as np

    import_r5py()
    from com.conveyal.r5.profile import ProfileRequest, StreetMode
    from com.conveyal.r5.streets import EdgeStore, StreetRouter

    net = (network or load_network())._transport_network
    sl, es = net.streetLayer, net.streetLayer.edgeStore
    sr = StreetRouter(sl)
    sr.profileRequest = ProfileRequest()
    sr.streetMode = StreetMode.WALK
    sr.quantityToMinimize = StreetRouter.State.RoutingVariable.DURATION_SECONDS
    sr.timeLimitSeconds = 400 * 3600  # no limit in practice
    if not sr.setOrigin(*origin):
        raise RuntimeError("origin not linked to the street network")
    sr.route()
    reached = np.zeros(int(sl.getVertexCount()), bool)
    reached[np.asarray(sr.getReachedVertices().keys(), np.int64)] = True
    fv = np.asarray(es.fromVertices.toArray(), np.int64)  # per edge pair
    tv = np.asarray(es.toVertices.toArray(), np.int64)
    flags = np.asarray(es.flags.toArray(), np.int64)  # per directed edge
    walk = ((flags[0::2] | flags[1::2]) & int(EdgeStore.EdgeFlag.ALLOWS_PEDESTRIAN.flag)) != 0
    osm = np.asarray(es.osmids.toArray(), np.int64)
    connected = reached[fv] | reached[tv]
    return set(np.unique(osm[walk & ~connected]).tolist()) - set(np.unique(osm[walk & connected]).tolist())


@lru_cache(maxsize=1)
def stop_index() -> dict[str, int]:
    """GTFS stop_id -> R5 stop index (R5 prefixes ids with the feed id)."""
    tl = load_network()._transport_network.transitLayer
    out = {}
    for i in range(int(tl.getStopCount())):
        sid = tl.stopIdForIndex.get(i)
        if sid is not None:
            out[str(sid).split(":", 1)[1]] = i
    return out


def load_network(allow_errors: bool = True):
    """The network, loaded once per process (``load_network()`` and
    ``load_network(True)`` must not be two cache entries: two 6 GB networks)."""
    return _load_network(bool(allow_errors))


@lru_cache(maxsize=1)
def _load_network(allow_errors: bool):
    """Return an ``r5py.TransportNetwork``, building it first if needed.

    r5py caches networks under ~/.cache/r5py, named after a hash of the input
    files. On a miss we build it ourselves (``build_network``), with the same R5
    calls as r5py but reusing the parsed GTFS feed, and save it under that name;
    r5py then loads it from its cache in seconds.
    """
    r5py = import_r5py()
    osm, gtfs = r5_osm(osm_path()), gtfs_path()  # the scenario in use, R5's copy of the extract (r5_osm)
    if not network_cache_file(osm, gtfs, allow_errors).exists():
        build_network(osm, gtfs, allow_errors)
        import gc

        import java.lang

        gc.collect()  # the built network's Java objects go before r5py reads the file (one network in the heap)
        java.lang.System.gc()
    for f in (osm, gtfs):
        _check_working_copy(f)
    net = r5py.TransportNetwork(osm, [gtfs], allow_errors=allow_errors)
    from . import config, step_free

    # every network: no point attaches to a stair pocket (walker and step-free attach alike)
    step_free.unlink_stair_pockets(net._transport_network)
    if step_free.is_step_free(config.SCENARIO):
        # the street layer a wheelchair can use, before any point is linked; then R5's stop
        # walking tables over it instead of every street, before any egress table
        step_free.restrict_street_layer(net._transport_network)
        # R5's walking tables over the restricted streets, when R5 needs them (ensure_distance_tables
        # builds them from the step-free walks); a step-free bundle doesn't
        net._transport_network.transitLayer.stopToVertexDistanceTables = None
    return net


def _check_working_copy(path: Path) -> None:
    """r5py hashes and loads a link to each input in its cache folder, named
    after the file only (r5py.util.WorkingCopy). If that link points to another
    file of the same name, r5py would silently load that file's network: remove
    a link to anything else, and refuse a copy that differs."""
    link = R5PY_CACHE / path.name
    if link.is_symlink():
        if link.resolve() != path.resolve():
            log.warning("r5py working copy %s pointed to %s: relinking to %s", link, link.resolve(), path)
            link.unlink()
    elif link.exists() and _file_digest(link) != _file_digest(path):
        raise RuntimeError(f"{link} is a different file than {path}: remove it")


def _parsed_gtfs(gtfs: Path) -> Path:
    """The GTFS feed parsed into R5's MapDB once (~40 s), then reused read-only.
    Same steps as GTFSFeed.writableTempFileFromGtfs, kept on disk."""
    import shutil

    import com.conveyal.gtfs as cg
    import java.io
    import java.util.zip

    st = gtfs.stat()
    folder = GTFS_FEEDS / f"{gtfs.stem}-{st.st_size}-{st.st_mtime_ns}"
    if not (folder / "feed.db").exists():
        part = folder.with_name(folder.name + ".part")
        shutil.rmtree(part, ignore_errors=True)
        part.mkdir(parents=True)
        log.info("Parsing the GTFS feed (once per feed version)…")
        feed = cg.GTFSFeed.newWritableFile(java.io.File(str(part / "feed.db")))
        zf = java.util.zip.ZipFile(str(gtfs))
        feed.loadFromFile(zf, None)
        zf.close()
        feed.close()
        part.rename(folder)
    return folder / "feed.db"


_JAVA = {"scrubbed": False, "reference": False}


def scrub_java() -> None:
    """Drop R5's walking tables, linkage/egress caches and pattern shapes from the
    JVM (see above), then collect so the heap shrinks."""
    from .settings import current

    if not current().runtime.scrub or _JAVA["reference"] or _JAVA["scrubbed"]:
        return
    import java.lang
    from com.conveyal.r5.analyst import LinkageCache

    tn = load_network()._transport_network
    tn.transitLayer.stopToVertexDistanceTables = None
    tn.linkageCache = LinkageCache()
    for p in tn.transitLayer.tripPatterns:
        p.shape = None
    _JAVA["scrubbed"] = True
    java.lang.System.gc()
    log.info("scrubbed R5's walking tables, egress tables and shapes from the JVM")


def ensure_distance_tables(reference: bool = True) -> None:
    """R5's walking tables, rebuilt if scrubbed; called before R5 itself
    propagates or builds egress tables. ``reference``: an R5 reference
    computation, which keeps them (and R5's caches) for the rest of the process."""
    _JAVA["reference"] = _JAVA["reference"] or reference
    tn = load_network()._transport_network
    if tn.transitLayer.stopToVertexDistanceTables is None:  # scrubbed, or never stored (B1)
        log.info("building R5's walking tables for an R5 computation")
        build_distance_tables(tn)
    _JAVA["scrubbed"] = False


def build_distance_tables(tn, batch: int = 4096) -> None:
    """``TransitLayer.buildDistanceTables(None)`` in Rust: each stop's 2 km walk
    search, identical to R5's (verified entry by entry on all 300 M entries),
    ~3 s on all cores instead of ~44 s. Tables go into R5 as the maps its
    ``StreetRouter.getReachedVertices`` makes (no-entry key -1, value MAX_INT)."""
    import idf_raptor
    import jpype
    import numpy as np
    from gnu.trove.map.hash import TIntIntHashMap
    from java.util import ArrayList

    from .r5_export import walk_graph_arrays

    tn.transitLayer.stopToVertexDistanceTables = None  # Q1: never two sets of tables at once
    graph = idf_raptor.WalkGraph(*walk_graph_arrays(tn))
    stop_vertex = np.asarray(tn.transitLayer.streetVertexForStop.toArray(), np.int32)
    JInts = jpype.JArray(jpype.JInt)
    no_entry = []  # TIntIntHash's no-entry fields, set directly: one bulk map build per stop
    for name in ("no_entry_key", "no_entry_value"):
        f = jpype.JClass("gnu.trove.impl.hash.TIntIntHash").class_.getDeclaredField(name)
        f.setAccessible(True)
        no_entry.append(f)
    tables = ArrayList(len(stop_vertex))
    for s in range(0, len(stop_vertex), batch):  # bounded memory
        origins = stop_vertex[s:s + batch]
        off, vertices, mm = graph.distance_tables(origins)
        for i, v in enumerate(origins):
            if v < 0:  # unlinked stop: R5 stores null
                tables.add(None)
                continue
            m = TIntIntHashMap(JInts(vertices[off[i]:off[i + 1]]), JInts(mm[off[i]:off[i + 1]]))
            no_entry[0].setInt(m, -1)
            no_entry[1].setInt(m, 2**31 - 1)
            tables.add(m)
    tn.transitLayer.stopToVertexDistanceTables = tables


def build_network(osm: Path, gtfs: Path, allow_errors: bool = True, lap: _Lap | None = None) -> Path:
    """Build the R5 network exactly as r5py.TransportNetwork does (same calls,
    same order), with the GTFS feed parsed once per version, and save it where
    r5py looks for it. ``lap``: a ``_Lap`` timing its steps (scripts/measure_build.py)."""
    import pickle
    import time

    import_r5py()
    import com.conveyal as cc
    import java.io

    t = time.perf_counter()
    out = network_cache_file(osm, gtfs, allow_errors)
    lap = lap or _Lap()
    feed_db = _parsed_gtfs(gtfs)
    lap("feed parsed")
    log.info("Building the transport network…")
    tn = street_network(osm)  # streets: once per OSM extract (B3, review 2026-12-11)
    lap("streets")
    tn.transitLayer = cc.r5.transit.TransitLayer()
    tn.transitLayer.saveShapes = True
    tn.transitLayer.parentNetwork = tn
    loader = cc.r5.transit.GtfsTransferLoader(
        tn.transitLayer, cc.r5.analyst.cluster.TransportNetworkConfig.TransferConfig.OSM_ONLY)
    feed = cc.gtfs.GTFSFeed.reopenReadOnly(java.io.File(str(feed_db)))
    if feed.errors.size() > 0 and not allow_errors:
        raise RuntimeError(f"GTFS feed has {feed.errors.size()} errors (allow_errors=False)")
    tn.transitLayer.loadFromGtfs(feed, loader)
    feed.close()
    lap("timetables")
    tn.streetLayer.associateStops(tn.transitLayer)
    tn.streetLayer.buildEdgeLists()
    tn.transitLayer.rebuildTransientIndexes()
    lap("stops linked")
    finder = cc.r5.transit.TransferFinder(tn, loader)
    finder.findTransfers()
    finder.findParkRideTransfer()
    lap("transfers")
    # no walking tables in the file (B1): ~80% of it and ~5 GB of heap on every load; built in
    # Rust (~7 s) only when R5 itself needs them (ensure_distance_tables)
    tmp = out.with_suffix(".part")
    cc.r5.kryo.KryoNetworkSerializer.write(tn, java.io.File(str(tmp)))
    tmp.rename(out)
    lap("written")
    with out.with_suffix(".warnings").open("wb") as f:
        pickle.dump([], f)
    log.info("Network built in %.0f s (%s) → %s (%.2f GB)", time.perf_counter() - t, lap.summary(), out.name,
             out.stat().st_size / 1e9)
    return out


class _Lap:
    """Seconds per build step (Q4: where a build's time goes)."""

    def __init__(self):
        import time

        self.t, self.laps = time.perf_counter(), []

    def __call__(self, name: str) -> None:
        import time

        now = time.perf_counter()
        self.laps.append((name, now - self.t))
        self.t = now

    def summary(self) -> str:
        return ", ".join(f"{n} {s:.0f} s" for n, s in self.laps)


STREETS = CACHE / "streets"
STREETS_VERSION = 1  # bump when the street layer's build changes


def r5_osm_file(osm: Path) -> Path:
    """Where ``r5_osm`` keeps R5's copy of ``osm`` (written or not)."""
    return STREETS / f"{_file_digest(osm)[:16]}-no-park-ride.osm.pbf"


def r5_osm(osm: Path) -> Path:
    """The extract as R5 reads it: ``osm`` with its ``park_ride`` tags removed, the objects kept (they count for
    intersections). No park-and-ride in the street network (ticket #45, settled 2026-12-19: it serves car access
    only): the Rust build ignores the tags, R5 would link the car parks into the streets. Every R5 network is built
    from this copy, so that R5 stays the reference of the Rust build vertex for vertex. Written once per extract
    next to the street layers (~17 s)."""
    out = r5_osm_file(osm)
    if out.exists():
        return out
    import osmium

    STREETS.mkdir(parents=True, exist_ok=True)
    part = out.with_name(out.name + ".part.osm.pbf")
    n = 0
    with osmium.SimpleWriter(str(part), overwrite=True) as w:
        for o in osmium.FileProcessor(str(osm)):
            if "park_ride" in o.tags:
                n += 1
                w.add(o.replace(tags={k: v for k, v in o.tags if k != "park_ride"}))
            else:
                w.add(o)
    for old in STREETS.glob("*-no-park-ride.osm.pbf"):  # one extract at a time
        old.unlink()
    part.rename(out)
    log.info("%s without park_ride tags (%d objects) -> %s", osm.name, n, out.name)
    return out


def street_network(osm: Path):
    """A TransportNetwork holding only R5's street layer of ``osm`` (read into an OSM mapdb,
    ``loadFromOsm``, ``indexStreets``), built once per extract and saved (Kryo): every network of
    that extract (current, the GPE stages, step-free) starts from it instead of re-reading the OSM
    (single-threaded, ~30-45 s). Stops split its edges afterwards, per network. ``osm``: R5's copy
    of the extract (``r5_osm``)."""
    import tempfile

    import com.conveyal as cc
    import java.io

    f = STREETS / f"{_file_digest(osm)[:16]}-v{STREETS_VERSION}.kryo"
    if f.exists():
        tn = cc.r5.kryo.KryoNetworkSerializer.read(java.io.File(str(f)))
        tn.scenarioId = "r5py"
        tn.streetLayer.parentNetwork = tn
        return tn
    tn = cc.r5.transit.TransportNetwork()
    tn.scenarioId = "r5py"
    with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
        osm_db = cc.osmlib.OSM(str(Path(tmp) / "osm.mapdb"))
        osm_db.intersectionDetection = True
        osm_db.readFromFile(str(osm))
        tn.streetLayer = cc.r5.streets.StreetLayer()
        tn.streetLayer.parentNetwork = tn
        tn.streetLayer.loadFromOsm(osm_db)
        tn.streetLayer.indexStreets()
        osm_db.close()
    tn.transitLayer = cc.r5.transit.TransitLayer()
    tn.transitLayer.parentNetwork = tn
    STREETS.mkdir(parents=True, exist_ok=True)
    for old in STREETS.glob("*.kryo"):  # one extract at a time
        old.unlink()
    part = f.with_suffix(".part")
    cc.r5.kryo.KryoNetworkSerializer.write(tn, java.io.File(str(part)))
    part.rename(f)
    log.info("street layer of %s saved (%.2f GB)", osm.name, f.stat().st_size / 1e9)
    # the build goes on from the saved copy, as later builds will: one path for every network
    tn = cc.r5.kryo.KryoNetworkSerializer.read(java.io.File(str(f)))
    tn.scenarioId = "r5py"
    tn.streetLayer.parentNetwork = tn
    return tn


def base_streets_file(osm: Path) -> Path:
    """Where ``export_base_streets`` keeps an extract's street layer as arrays."""
    return STREETS / f"{_file_digest(osm)[:16]}-v{STREETS_VERSION}-arrays.npz"


def export_base_streets(osm: Path | None = None) -> Path:
    """R5's street layer of an OSM extract before any stop is linked (``street_network``), as arrays: the reference
    of the Rust street layer (``idf_raptor.osm_streets``, tests/test_build_osm.py). ``osm``: default R5's copy of the
    extract in use (``r5_osm``). Once per extract, needs the JVM. Vertices: ``fixed_lats``, ``fixed_lons``; per edge
    pair: ``from``, ``to``, ``lengths_mm``, ``osmids``, geometry as ``geom_offsets``/``geom`` (fixed lat, lon); per
    directed edge: ``flags``."""
    import numpy as np

    osm = osm or r5_osm(osm_path())
    out = base_streets_file(osm)
    if out.exists():
        return out
    import_r5py()
    from .jvm import bulk

    tn = street_network(osm)
    es, vs = tn.streetLayer.edgeStore, tn.streetLayer.vertexStore
    b = bulk()
    lens = np.asarray(b.lengths(es.geometries), np.int64)
    arrays = {
        "fixed_lats": np.asarray(vs.fixedLats.toArray(), np.int32), "fixed_lons": np.asarray(vs.fixedLons.toArray(), np.int32),
        "from": np.asarray(es.fromVertices.toArray(), np.int32), "to": np.asarray(es.toVertices.toArray(), np.int32),
        "lengths_mm": np.asarray(es.lengths_mm.toArray(), np.int32), "osmids": np.asarray(es.osmids.toArray(), np.int64),
        "flags": np.asarray(es.flags.toArray(), np.int32),
        "geom_offsets": np.r_[0, np.cumsum(lens)].astype(np.int64), "geom": np.asarray(b.concat(es.geometries), np.int32),
    }
    part = out.with_name(out.name + ".part.npz")
    np.savez(part, **arrays)
    part.rename(out)
    log.info("base streets of %s: %d vertices, %d edge pairs -> %s", osm.name, len(arrays["fixed_lats"]),
             len(arrays["from"]), out.name)
    return out
