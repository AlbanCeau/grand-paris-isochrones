"""Step-free networks (ticket #7): where can someone who can't use stairs go?

A step-free network is a scenario named ``<base>-stepfree`` (``current-stepfree``,
``gpe2031-stepfree``): the base network's streets, its feed filtered. Rules
(decided by the user, 2026-12-07, NOTES.md):

- **Streets: the base network's**, so stops attach to the same places as for
  everyone. Walks avoid the edges R5 doesn't allow wheelchairs on (``ALLOWS_WHEELCHAIR`` or ``LIMITED_WHEELCHAIR``: steps and escalators unless tagged
  ``wheelchair=yes|limited`` or ``ramp:wheelchair=yes``, ways tagged
  ``wheelchair=no``): the access search, the stop walking tables (egress), the
  walks from station exits. Link edges (stop attachments) stay walkable. Grid
  points and entrances don't attach to the islands that leaves, nor to stairs leading
  only there (``restrict_street_layer``): attached to a stepped passage, a cell had no access.
  Deleting the steps from the OSM extract instead (the first model, ``osm()``,
  kept for scripts/stepfree_hybrid.py) attached platforms to streets on another
  level (too fast) and broke underground interchanges (too slow): PRIM check, NOTES.md.
- **Stops:** ``wheelchair_boarding`` after inheriting the parent station's value when 0 or empty.
  By the modes a stop serves (VERSION 3, the user, 2026-12-21): metro and rail only when IDFM marks
  them accessible (1), trams always, buses and the rest unless marked 2 (unknown counts as
  accessible). Stations (location_type 1) are kept, their children decide. A stop RATP's station
  guides call step-free counts as marked accessible (VERSION 4: Châtelet - Les Halles, Saint-Michel
  Notre-Dame, Val de Fontenay).
- **Entrances (VERSION 2, 2026-12-20):** IDFM marks every entrance unknown, so an entrance whose
  nearest OpenStreetMap entrance within 30 m is tagged ``wheelchair=no`` is dropped
  (``osm_no_entrances``); untagged or unmapped ones stay. A platform left with no entrance goes too, unless
  IDFM rates it accessible (``wheelchair_boarding`` 1): its entrances then stay (Nation's RER A).
  Kept entrances keep the walker's time:
  a lift at the Saint-Maur rule would be faster than the stairs, and step-free is never faster.
- **Trips:** ``wheelchair_accessible`` 2 excluded, except on the metro, where
  stations decide, and on trams (always accessible) (IDFM flags every metro line but 14 as not accessible);
  unknown counts as accessible.
- **GPE:** every GPE stop and trip is step-free.
- **Lifts (ticket #23, the user, 2026-12-08):** a kept stop attached to a pocket of paths
  reachable only by stairs gets its way out: the stairs on the shortest way to the main walking
  network count as step-free (``stop_lifts``), as transfers between kept stops already assume.
- **Transfers: everyone's** walking transfers between kept stops (``with_base_transfers``):
  R5's own, recomputed on the filtered stops, would keep other ones (it keeps the
  closest stop of each pattern), some faster than everyone's. Pathways between
  kept stops keep their times. Both assume a step-free way between accessible
  stops, as IDFM's planner does. A change inside a station keeps the change rule's time: the way out and back in
  some take (corrected feed, IS1) is the walker's, neither its entrances nor its streets known to be step-free.
"""

from __future__ import annotations

import logging
import zipfile
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import pandas as pd

from . import stop_times
from .config import CACHE, PROCESSED, ROOT

log = logging.getLogger(__name__)

SUFFIX = "-stepfree"
VERSION = 4  # bump when the rules change (rebuilds the step-free feeds and OSM extract); 2: entrances OSM marks
# wheelchair=no dropped (osm_no_entrances); 3: rules by mode (metro and rail only when marked accessible, trams always);
# 4: RATP's station guides mark step-free stations IDFM leaves unrated (ratp_booklets)
OSM_STEP_FREE = PROCESSED / "osm_walk_stepfree.osm.pbf"  # unique name: r5py links inputs by file name
# walking islands of the step-free network (cut off once steps are gone: a
# terrace reached only by stairs), left out so cells link to the streets instead
# (``idf-transit --scenario current-stepfree network --find-islands``)
ISLANDS = ROOT / "corrections" / "osm_walk_stepfree_islands.txt"  # in the repo, as network.ISLANDS
METRO = "1"  # GTFS route_type
TRAM, RAIL = "0", "2"
# R5 EdgeStore.EdgeFlag values (checked against the jar, r5-v7.5.1)
ALLOWS_PEDESTRIAN, LINK, ALLOWS_WHEELCHAIR, LIMITED_WHEELCHAIR = 32768, 16384, 262144, 524288
BASE_TRANSFERS = CACHE / "stepfree"  # base networks' walking transfers, by stop id
# version of the step-free walks and links, in every cache key a step-free network's
# file doesn't determine (matrices, egress tables, exit walks): bump when they change.
# 4: grid points not linked to step-free islands (stairs still linkable, entrances as everyone's)
# 5: lifts where kept stops are cut off by stairs (stop_lifts, ticket #23)
# 6: nor to stairs that lead only to islands or other stairs (unlinkable_pairs, the walker's
#    networks too: unlink_stair_pockets); wheelchair=limited walkable
WALKS = "stepfree6"


_LIFTS: dict = {}  # the step-free network's lifts (stop_lifts): {"n_pairs", "pairs": bool per edge pair}


def walk_flags(flags: np.ndarray, lifts: np.ndarray | None = None) -> np.ndarray:
    """R5 edge flags with walking taken off the edges wheelchairs aren't allowed on
    (link edges excepted): what the step-free walks search. ``lifts`` (bool per edge
    pair; default: those ``restrict_street_layer`` found for the network loaded):
    stairs that count as step-free, the way out of a pocket holding a kept stop."""
    # wheelchair=limited counts (best case): R5 gives those edges LIMITED_WHEELCHAIR, never
    # ALLOWS_WHEELCHAIR, so the ramps beside steps tagged so were closed (776 directed edges, e.g. the
    # ramps at 48.8151, 2.3256 in Montrouge; found against Valhalla's wheelchair routes, 2026-12-11)
    no_wheelchair = (flags & (ALLOWS_WHEELCHAIR | LIMITED_WHEELCHAIR)) == 0
    link = (flags & LINK) != 0
    if lifts is None and _LIFTS.get("n_pairs") == len(flags) // 2:
        lifts = _LIFTS["pairs"]
    if lifts is not None:
        no_wheelchair &= ~np.repeat(lifts, 2)
    return np.where(no_wheelchair & ~link, flags & ~ALLOWS_PEDESTRIAN, flags).astype(flags.dtype)


def stop_lifts(frm: np.ndarray, to: np.ndarray, lengths_mm: np.ndarray, flags: np.ndarray, stop_vertices: np.ndarray,
               limit_mm: int = 2_000_000) -> tuple[np.ndarray, dict]:
    """Lifts where kept stops are cut off by stairs (ticket #23, the user's decision
    2026-12-08): for each pocket of the step-free walking network (``wheelchair_islands``)
    that holds a kept stop's street vertex, the edge pairs of the shortest way out to
    the main step-free network over the walker's paths, stairs included. Those pairs
    then count as step-free (``walk_flags``), at their length: as if a lift stood by
    the stairs. Returns (bool per edge pair, counts)."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components, dijkstra

    n = int(max(frm.max(), to.max(), stop_vertices.max(initial=0))) + 1
    wf = walk_flags(flags, np.zeros(len(frm), bool))
    ok = ((wf[0::2] | wf[1::2]) & ALLOWS_PEDESTRIAN) != 0
    _, lab = connected_components(coo_matrix((np.ones(ok.sum()), (frm[ok], to[ok])), (n, n)), directed=False)
    used = np.zeros(n, bool)
    used[frm[ok]] = used[to[ok]] = True
    giant = np.bincount(lab[used]).argmax()
    sv = stop_vertices[stop_vertices >= 0]
    pockets = np.unique(lab[sv][lab[sv] != giant])
    walker = ((flags[0::2] | flags[1::2]) & ALLOWS_PEDESTRIAN) != 0  # the walker's paths, stairs included
    pid = np.flatnonzero(walker)
    g = _undirected_min(frm[pid], to[pid], np.maximum(lengths_mm[pid], 1).astype(float), n)
    pair_of = {}
    for p, a, b, length in zip(pid.tolist(), frm[pid].tolist(), to[pid].tolist(), lengths_mm[pid].tolist()):
        k = (a, b) if a < b else (b, a)
        if k not in pair_of or length < lengths_mm[pair_of[k]]:
            pair_of[k] = p
    is_giant = lab == giant
    lifts = np.zeros(len(frm), bool)
    out = {"pockets": int(len(pockets)), "connected": 0, "too_far": 0, "lift_pairs": 0, "lift_m": 0.0}
    members = {}
    for v in np.flatnonzero(np.isin(lab, pockets)).tolist():
        members.setdefault(int(lab[v]), []).append(v)
    for pk in pockets.tolist():
        src = members[int(pk)]
        dist, pred, source = dijkstra(g, indices=src, min_only=True, limit=limit_mm, return_predecessors=True)
        reach = np.flatnonzero(is_giant & np.isfinite(dist))
        if not len(reach):
            out["too_far"] += 1
            continue
        v = int(reach[np.argmin(dist[reach])])
        while pred[v] >= 0:  # back to the pocket, the pairs on the way become lifts
            u = int(pred[v])
            p = pair_of[(u, v) if u < v else (v, u)]
            if not lifts[p]:
                lifts[p] = True
                out["lift_pairs"] += 1
                out["lift_m"] += lengths_mm[p] / 1000
            v = u
        out["connected"] += 1
    out["lift_m"] = round(out["lift_m"])
    return lifts, out


def _undirected_min(a: np.ndarray, b: np.ndarray, w: np.ndarray, n: int):
    """Symmetric CSR graph, the shortest of parallel edges."""
    from scipy.sparse import csr_matrix

    u, v = np.minimum(a, b), np.maximum(a, b)
    order = np.lexsort((w, v, u))
    u, v, w = u[order], v[order], w[order]
    first = np.r_[True, (u[1:] != u[:-1]) | (v[1:] != v[:-1])]
    u, v, w = u[first], v[first], w[first]
    return csr_matrix((np.r_[w, w], (np.r_[u, v], np.r_[v, u])), (n, n))


def wheelchair_islands(frm: np.ndarray, to: np.ndarray, flags: np.ndarray) -> np.ndarray:
    """Edge pairs (bool per pair) walkable without stairs but cut off from the main
    such network (its largest connected component): terraces, courtyards and
    stepped passages reached only by steps. ``flags``: per directed edge, already
    through ``walk_flags``."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    ok = ((flags[0::2] | flags[1::2]) & ALLOWS_PEDESTRIAN) != 0
    n = int(max(frm.max(), to.max())) + 1
    _, lab = connected_components(coo_matrix((np.ones(ok.sum()), (frm[ok], to[ok])), (n, n)), directed=False)
    used = np.zeros(n, bool)
    used[frm[ok]] = used[to[ok]] = True
    giant = np.bincount(lab[used]).argmax()
    return ok & (lab[frm] != giant)


def unlinkable_pairs(frm: np.ndarray, to: np.ndarray, flags: np.ndarray, lifts: np.ndarray | None = None) -> np.ndarray:
    """Edge pairs (bool per pair) a step-free point must not attach to: the walker's
    edges with neither end on the main step-free network. That is the islands
    (``wheelchair_islands``) and the stairs that lead only to them or to other stairs:
    attached to one, a walk without stairs can't leave its two ends (48.84135, 2.31246,
    a staircase off rue des Volontaires: 1,222 residents, its own cell, at any time).
    Stairs with an end on the main network stay linkable (they are where everyone's
    points attach). ``flags``: R5's, per directed edge; ``lifts``: as ``walk_flags`` (default: the
    network's, if found)."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    wf = walk_flags(flags, lifts)
    ok = ((wf[0::2] | wf[1::2]) & ALLOWS_PEDESTRIAN) != 0
    n = int(max(frm.max(), to.max())) + 1
    _, lab = connected_components(coo_matrix((np.ones(ok.sum()), (frm[ok], to[ok])), (n, n)), directed=False)
    used = np.zeros(n, bool)
    used[frm[ok]] = used[to[ok]] = True
    main = lab == np.bincount(lab[used]).argmax()
    walker = ((flags[0::2] | flags[1::2]) & ALLOWS_PEDESTRIAN) != 0
    return walker & ~main[frm] & ~main[to]


_RESTRICTED: dict = {}  # edges changed in R5's street layer: es, {edge: (original flags, current flags)}
LINKABLE = 1 << 20  # R5 EdgeFlag.LINKABLE: points may attach to the edge


def _record(es, idx: np.ndarray, old: np.ndarray, new: np.ndarray) -> None:
    """Note flag changes made to R5's edge store (the first original of each edge kept)."""
    r = _RESTRICTED.setdefault("edges", {})
    _RESTRICTED["es"] = es
    for i, o, n in zip(idx.tolist(), old.tolist(), new.tolist()):
        r[i] = (r[i][0] if i in r else int(o), int(n))


@contextmanager
def islands_walkable():
    """R5's street layer with its original flags back (walkable islands, linkable stair pockets),
    for linking station entrances: an entrance mapped on a path reached only by stairs must
    stay there (unusable step-free), not move to the nearest street (cells do move: their
    homes have a door on some street). No-op when nothing was changed."""
    r = _RESTRICTED.get("edges")
    if not r:
        yield
        return
    es = _RESTRICTED["es"]
    for i, (o, _) in r.items():
        es.flags.set(i, o)
    try:
        yield
    finally:
        for i, (_, n) in r.items():
            es.flags.set(i, n)


def unlink_stair_pockets(tn) -> dict:
    """No point attaches to a stair pocket, on every network (the walker's as the step-free
    one's): edges with neither end on the main step-free network (``unlinkable_pairs``, without
    lifts, so every network of a base gets the same set) lose R5's LINKABLE flag; walking on
    them is unchanged. Walker and step-free points then attach to the same edges, and since every
    step-free edge is a walker edge, no step-free trip beats the walker's (the user's rule,
    2026-12-11; before, 6 of 3,000 home points broke it, the walker sitting on a staircase
    leading away). Stops keep their links; entrances are linked with the original flags."""
    es = tn.streetLayer.edgeStore
    flags = np.asarray(es.flags.toArray(), np.int32)
    frm, to = np.asarray(es.fromVertices.toArray(), np.int64), np.asarray(es.toVertices.toArray(), np.int64)
    new = stair_pocket_flags(frm, to, flags)
    changed = np.flatnonzero(new != flags)
    for i in changed.tolist():
        es.flags.set(i, int(new[i]))
    _record(es, changed, flags[changed], new[changed])
    out = {"unlinked_edges": int(len(changed))}
    log.info("stair pockets unlinked: %s", out)
    return out


def restrict_street_layer(tn) -> dict:
    """Take walking off the islands of R5's street layer (in memory): the paths a
    wheelchair can't leave once stairs are out (``wheelchair_islands``: terraces,
    courtyards, stepped passages). A grid point or entrance attached to one had no
    step-free access at all (holes on the map); R5 now links it to the main network.
    Stairs themselves stay linkable, so points attach where they do for everyone:
    taking them out too sent cells to the next nearest path, often an underground
    corridor or platform (a shortcut on another level, up to 31 min faster than
    everyone). Walks avoid stairs anyway (``walk_flags``); stops keep their links;
    entrances are linked with the islands back (``islands_walkable``)."""
    es = tn.streetLayer.edgeStore
    flags = np.asarray(es.flags.toArray(), np.int32)
    frm, to = np.asarray(es.fromVertices.toArray(), np.int64), np.asarray(es.toVertices.toArray(), np.int64)
    lengths = np.asarray(es.lengths_mm.toArray(), np.int64)
    stop_vertices = np.asarray(tn.transitLayer.streetVertexForStop.toArray(), np.int64)
    new, lifts, info = restricted_flags(frm, to, lengths, flags, stop_vertices)
    _LIFTS.update(n_pairs=len(frm), pairs=lifts)
    log.info("step-free lifts where kept stops are cut off by stairs: %s", info["lifts"])
    changed = np.flatnonzero(new != flags)
    for i in changed.tolist():
        es.flags.set(i, int(new[i]))
    _record(es, changed, flags[changed], new[changed])
    out = {"edges_without_walking": int(len(changed)), "island_edges": info["island_edges"], "lifts": info["lifts"]}
    log.info("step-free street layer: %s", out)
    return out


def stair_pocket_flags(frm: np.ndarray, to: np.ndarray, flags: np.ndarray) -> np.ndarray:
    """``unlink_stair_pockets`` on arrays (per edge pair its ends, per directed edge R5's flags): the flags with
    LINKABLE taken off the stair pockets, link edges excepted."""
    pocket = np.repeat(unlinkable_pairs(frm, to, flags, np.zeros(len(frm), bool)), 2) & ((flags & LINK) == 0)
    return np.where(pocket, flags & ~LINKABLE, flags).astype(np.int32)


def restricted_flags(frm: np.ndarray, to: np.ndarray, lengths_mm: np.ndarray, flags: np.ndarray,
                     stop_vertices: np.ndarray) -> tuple[np.ndarray, np.ndarray, dict]:
    """``restrict_street_layer`` on arrays: (the flags with walking taken off the step-free islands, link edges
    excepted; the lifts, bool per edge pair; {"lifts": their counts, "island_edges"}). ``stop_vertices``: each
    stop's street vertex (-1: none); the lifts come first (ticket #23): a pocket holding a kept stop gets its way
    out, then isn't an island."""
    lifts, lift_counts = stop_lifts(frm, to, lengths_mm, flags, stop_vertices)
    islands = np.repeat(unlinkable_pairs(frm, to, flags, lifts), 2) & ((flags & LINK) == 0)
    new = np.where(islands, flags & ~ALLOWS_PEDESTRIAN, flags).astype(np.int32)
    return new, lifts, {"lifts": lift_counts, "island_edges": int(islands.sum())}


def is_step_free(name: str | None) -> bool:
    return bool(name) and name.endswith(SUFFIX)


def base(name: str) -> str:
    """The network a step-free scenario filters (itself for any other)."""
    return name.removesuffix(SUFFIX)


# --------------------------------------------------------------------------- #
# Streets
# --------------------------------------------------------------------------- #
def drops_way(tags) -> bool:
    """Whether a way is out of reach without steps (``tags``: a mapping)."""
    if tags.get("wheelchair") == "no":
        return True
    if tags.get("highway") == "steps":
        return not (tags.get("wheelchair") in ("yes", "limited") or tags.get("ramp:wheelchair") == "yes")
    return False


def osm(force: bool = False) -> Path:
    """The step-free OSM extract: network.fix_osm's, without the ways above
    (rebuilt when its contents or VERSION change, network.extract_is_current)."""
    import osmium

    from .network import extract_is_current, extract_stamp, fix_osm

    src = fix_osm()
    dst = OSM_STEP_FREE
    if not force and extract_is_current(dst, VERSION, [src, ISLANDS]):
        return dst
    made_with = extract_stamp(VERSION, [src, ISLANDS])
    islands = {int(x) for x in ISLANDS.read_text().split()} if ISLANDS.exists() else set()
    dropped, n_steps = set(islands), 0
    for w in osmium.FileProcessor(str(src), osmium.osm.WAY):
        if drops_way(w.tags):
            dropped.add(w.id)
            n_steps += 1
    tmp = dst.with_name(dst.name + ".part.osm.pbf")
    with osmium.SimpleWriter(str(tmp), overwrite=True) as out:
        for obj in osmium.FileProcessor(str(src)):
            if obj.is_way() and obj.id in dropped:
                continue
            if obj.is_relation() and any(m.type == "w" and m.ref in dropped for m in obj.members):
                continue  # a restriction on a removed way (R5 can't resolve it)
            out.add(obj)
    tmp.rename(dst)
    dst.with_name(dst.name + ".version").write_text(made_with)
    log.info("Step-free OSM (%.0f MB): %d ways removed (steps without ramp, wheelchair=no), %d island ways",
             dst.stat().st_size / 1e6, n_steps, len(islands))
    return dst


# --------------------------------------------------------------------------- #
# Feed
# --------------------------------------------------------------------------- #
def stops_kept(stops: pd.DataFrame, modes: pd.Series | None = None) -> pd.Series:
    """Boolean per stop: step-free (strings as read with dtype=str, keep_default_na=False). ``modes``: stop_id ->
    "tram", "rail" (metro, RER, Transilien) or anything else (``stop_modes``): rail only when marked accessible, trams
    always, the rest unless marked not accessible."""
    wb = stops.wheelchair_boarding.where(stops.wheelchair_boarding != "", "0")
    parent = stops.set_index("stop_id").wheelchair_boarding.replace("", "0")
    wb = wb.where(wb != "0", stops.parent_station.map(parent).fillna("0"))
    gpe = stops.stop_id.str.startswith("GPE:")
    wb = wb.where(~gpe, "1")
    keep = wb != "2"
    if modes is not None:
        m = stops.stop_id.map(modes).fillna("")
        keep = keep.where(m != "rail", wb == "1") | (m == "tram")
    return (stops.location_type == "1") | keep | gpe


def stop_modes(calls, trips: pd.DataFrame, routes: pd.DataFrame) -> pd.Series:
    """stop_id -> "tram" if a tram calls there, else "rail" if a metro or train does, else "other". ``calls``: the feed's
    trip_id and stop_id (stop_times.columns)."""
    kind = trips.route_id.map(routes.set_index("route_id").route_type.map(lambda t: 2 if t == TRAM else int(t in (METRO, RAIL))))
    kind.index = trips.trip_id
    (trip, trip_ids), (stop, stop_ids) = calls
    kind = kind.reindex(trip_ids).fillna(0).to_numpy(int)[trip]
    best = np.zeros(len(stop_ids), int)
    for k in (1, 2):
        best[stop[kind == k]] = k
    return pd.Series(np.array(["other", "rail", "tram"], object)[best], index=stop_ids, dtype=object)


ENTRANCE_SNAP_M = 30  # an IDFM entrance takes the wheelchair tag of the nearest OSM entrance within this


def osm_entrances() -> pd.DataFrame:
    """Metro and rail entrances in OpenStreetMap (railway=subway_entrance or train_station_entrance): id, lat, lon,
    wheelchair tag ("" when untagged). Cached by the extract's size and time."""
    import osmium

    from .config import SOURCES

    src = SOURCES["osm"].path
    st = src.stat()
    out = CACHE / "stepfree" / f"osm_entrances-{st.st_size}-{int(st.st_mtime)}.parquet"
    if out.exists():
        return pd.read_parquet(out)
    rows = [dict(id=o.id, lat=o.location.lat, lon=o.location.lon, wheelchair=o.tags.get("wheelchair", ""))
            for o in osmium.FileProcessor(str(src), osmium.osm.NODE).with_filter(osmium.filter.KeyFilter("railway"))
            if o.tags.get("railway") in ("subway_entrance", "train_station_entrance")]
    d = pd.DataFrame(rows, columns=["id", "lat", "lon", "wheelchair"])
    out.parent.mkdir(parents=True, exist_ok=True)
    d.to_parquet(out.with_suffix(".part"))
    out.with_suffix(".part").rename(out)
    return d


def osm_no_entrances(stops: pd.DataFrame) -> set[str]:
    """IDFM entrances (location_type 2, not GPE) whose nearest OSM entrance within ENTRANCE_SNAP_M is tagged
    wheelchair=no. Untagged or unmapped entrances stay (unknown counts as accessible)."""
    e = stops[(stops.location_type == "2") & ~stops.stop_id.str.startswith("GPE:")]
    osm = osm_entrances()
    if e.empty or osm.empty:
        return set()
    lat0 = np.radians(48.85)
    xy = np.c_[osm.lon.to_numpy() * np.cos(lat0), osm.lat.to_numpy()] * 111_320
    q = np.c_[e.stop_lon.astype(float).to_numpy() * np.cos(lat0), e.stop_lat.astype(float).to_numpy()] * 111_320
    from scipy.spatial import cKDTree

    d, j = cKDTree(xy).query(q)
    no = (d <= ENTRANCE_SNAP_M) & (osm.wheelchair.to_numpy()[j] == "no")
    return set(e.stop_id.to_numpy()[no])


def trips_kept(trips: pd.DataFrame, routes: pd.DataFrame) -> pd.Series:
    """Boolean per trip: step-free (metro: always, stations decide. trams: always)."""
    route_type = trips.route_id.map(routes.set_index("route_id").route_type)
    return ((trips.wheelchair_accessible != "2") | route_type.isin([METRO, TRAM])
            | trips.trip_id.str.startswith("GPE:"))


def _read(z: zipfile.ZipFile, name: str, **kw) -> pd.DataFrame:
    return pd.read_csv(z.open(name), dtype=str, keep_default_na=False, **kw)


def _write(zout: zipfile.ZipFile, name: str, df: pd.DataFrame) -> None:
    stop_times.put(zout, name, df.to_csv(index=False, lineterminator="\n"))


def filter_feed(src: Path, dst: Path) -> dict:
    """Write the step-free copy of a GTFS feed; returns what was kept."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    part = dst.with_suffix(".part")
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as zout:
        stops, trips, routes = _read(zin, "stops.txt"), _read(zin, "trips.txt"), _read(zin, "routes.txt")
        stops = stops.assign(wheelchair_boarding=stops.wheelchair_boarding.where(
            ~stops.stop_id.str.startswith("GPE:"), "1"))
        from .street_changes import without_out_and_in
        from .ratp_booklets import matched  # RATP's station guides: step-free there overrides IDFM (VERSION 4)

        guide = matched(src) if "route_short_name" in routes.columns else None  # lines named: the real feeds
        rated = set(guide.stop_id[guide.step_free]) if guide is not None else set()
        stops = stops.assign(wheelchair_boarding=stops.wheelchair_boarding.where(~stops.stop_id.isin(rated), "1"))
        trips = trips.assign(wheelchair_accessible=trips.wheelchair_accessible.where(
            ~trips.trip_id.str.startswith("GPE:"), "1"))
        no_entrances = osm_no_entrances(stops)  # OSM says wheelchair=no: no way in (VERSION 2)
        calls = stop_times.columns(zin, "trip_id", "stop_id")
        modes = stop_modes(calls, trips, routes)  # rules by mode (VERSION 3)
        ok_stops = set(stops.stop_id[stops_kept(stops, modes)]) - no_entrances
        # a platform all of whose entrances went has no way in: without pathways it would link to the street at
        # its own point, with no access time at all
        pw = _read(zin, "pathways.txt")
        ent = set(stops.stop_id[stops.location_type == "2"])
        inbound = pw[pw.from_stop_id.isin(ent)]
        left = set(inbound.to_stop_id[inbound.from_stop_id.isin(ok_stops)])
        shut = set(inbound.to_stop_id) - left
        # unless IDFM rates the platform accessible: its lift is then likely a way OSM maps apart from the tagged
        # entrances (Nation's RER A), so its entrances stay, at the walker's time
        rated = set(stops.stop_id[stops.wheelchair_boarding == "1"])
        reopened = shut & rated & ok_stops
        ok_stops |= set(inbound.from_stop_id[inbound.to_stop_id.isin(reopened)])
        shut -= reopened
        ok_stops -= shut
        ok_trips = set(trips.trip_id[trips_kept(trips, routes)])
        (trip, trip_ids), (stop, stop_ids) = calls
        kept = np.array([x in ok_trips for x in trip_ids], bool)[trip] & np.array([x in ok_stops for x in stop_ids], bool)[stop]
        # trips left with fewer than two stops go too
        two = np.bincount(trip[kept], minlength=len(trip_ids)) >= 2
        ok_trips = {x for x, ok in zip(trip_ids, two) if ok}
        kept &= two[trip]
        stop_times.copy(zin, zout, kept)
        _write(zout, "stops.txt", stops[stops.stop_id.isin(ok_stops)])
        _write(zout, "trips.txt", trips[trips.trip_id.isin(ok_trips)])
        for name in ("transfers.txt", "pathways.txt"):
            t = _read(zin, name)
            if name == "transfers.txt":
                t = without_out_and_in(t)  # inside a station: the change rule, not the walker's way out and back in
            _write(zout, name, t[t.from_stop_id.isin(ok_stops) & t.to_stop_id.isin(ok_stops)])
        for info in zin.infolist():
            if info.filename not in ("stops.txt", "trips.txt", "stop_times.txt", "transfers.txt", "pathways.txt"):
                stop_times.put(zout, info.filename, zin.read(info))
    part.rename(dst)
    boarding = stops.location_type.isin(["0", ""])
    out = {"stops": int(stops.stop_id[boarding].isin(ok_stops).sum()), "stops_of": int(boarding.sum()),
           "trips": len(ok_trips), "trips_of": len(trips), "stop_times": int(kept.sum()),
           "entrances_dropped": len(no_entrances),
           "platforms_shut": len(shut),
           "platforms_reopened": len(reopened)}
    log.info("step-free feed %s: %s", dst.name, out)
    return out


# --------------------------------------------------------------------------- #
# Transfers: everyone's, between kept stops
# --------------------------------------------------------------------------- #
def transfers_file(base_name: str) -> Path:
    from .network import network_file

    # v2: R5's networks read the extract without its park_ride tags (r5_network.r5_osm, #45): same transfers,
    # another order within a stop
    return BASE_TRANSFERS / f"transfers_{network_file(base_name).stem[:16]}-v2.npz"


def export_base_transfers() -> Path:
    """The walking transfers of the network in use (a base network), by stop id:
    from_id, to_id, mm (R5's, before IDFM's times). Needs the network in R5."""
    from . import config
    from .network import load_network, stop_index

    if is_step_free(config.SCENARIO):
        raise RuntimeError("export the base network's transfers, not a step-free one's")
    out = transfers_file(config.SCENARIO)
    if out.exists():
        return out
    from .r5_export import _csr, _int_list

    tl = load_network()._transport_network.transitLayer
    off, flat = _csr([_int_list(tl.streetTransfers.get(s)) for s in range(int(tl.getStopCount()))])
    flat = flat.reshape(-1, 2)
    ids = {v: k for k, v in stop_index().items()}
    frm = np.repeat(np.arange(len(off) - 1), np.diff(off) // 2)
    out.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out, from_id=np.array([ids.get(i, "") for i in frm]),
                        to_id=np.array([ids.get(int(i), "") for i in flat[:, 0]]), mm=flat[:, 1].astype(np.int32))
    log.info("transfers of %s: %d → %s", config.SCENARIO, len(frm), out)
    return out


def ensure_base_transfers(name: str) -> Path:
    """The base network's transfers file, written first in a subprocess (one R5 network per process)."""
    import subprocess
    import sys

    path = transfers_file(base(name))
    if not path.exists():
        subprocess.run([sys.executable, "-m", "idf_transit.step_free", "transfers", base(name)], check=True)
    return path


def with_base_transfers(arrays: dict, name: str) -> dict:
    """Transit arrays of a step-free network with its base network's walking
    transfers between the stops it kept, in place of R5's own."""
    from .network import stop_index

    z = np.load(ensure_base_transfers(name))
    return with_transfers_by_id(arrays, z["from_id"], z["to_id"], z["mm"], stop_index())


def with_transfers_by_id(arrays: dict, from_id: np.ndarray, to_id: np.ndarray, mm: np.ndarray,
                         idx: dict[str, int]) -> dict:
    """``with_base_transfers`` from the base network's transfers by stop id and this network's stop index."""
    a = pd.Series(from_id).map(idx)
    b = pd.Series(to_id).map(idx)
    keep = a.notna() & b.notna()
    t = pd.DataFrame({"from": a[keep].astype(np.int64), "to": b[keep].astype(np.int64),
                      "mm": mm[keep.to_numpy()]}).sort_values(["from", "to"], kind="stable")
    n = len(arrays["street_transfer_offsets"]) - 1
    offsets = np.zeros(n + 1, np.int64)
    offsets[1:] = np.cumsum(np.bincount(t["from"], minlength=n) * 2)
    log.info("step-free transfers: %d of the base network's %d", len(t), len(a))
    return arrays | {"street_transfer_offsets": offsets,
                     "street_transfers": np.c_[t["to"], t["mm"]].astype(np.int32).ravel()}


if __name__ == "__main__":
    import sys

    if sys.argv[1:2] == ["transfers"]:
        from . import settings

        settings.activate(sys.argv[2])
        print(export_base_transfers())
