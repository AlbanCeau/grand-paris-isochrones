"""Station entrances (GTFS pathways.txt) for access and egress.

R5 attaches each stop to the street at its platform coordinates and ignores
pathways.txt. IDFM's feed has 5,089 pathways between 2,691 street entrances and
1,500 station stops, each with a traversal time (median 84 s, stairs and
corridors included). With pathways on:

- access: a station stop is reached at the best, over its entrances, of
  (walk from the origin to the entrance + entrance-to-stop time). This replaces
  R5's walk to the platform point for every stop that has an entrance pathway;
- egress: a station stop's walk to each cell is the best, over its exits, of
  (stop-to-exit time + walk from the exit to the cell), replacing R5's egress
  costs from that stop. Walks from exits use R5's street network and linking,
  limited to 2 km like R5's own egress tables.

Pathway direction is respected (352 are exit-only, 28 entrance-only).
Traversal times are stored, like IDFM's transfer times, as an equivalent
walking distance at the default speed (config.WALK_SPEED_M_S): exact at that
speed, scaled otherwise.
Transfers between stops are not routed through entrances (IDFM's declared
transfer times cover stations; see engine.TRANSFERS).
"""

from __future__ import annotations

import hashlib
from functools import lru_cache

import numpy as np
import pandas as pd

from .config import CACHE, UNREACHED, WALK_MM_PER_S
from .network import feed_file, osm_file, read_gtfs, stop_index

EGRESS_LIMIT_MM = 2_000_000  # walks from exits: R5's egress tables stop at 2 km
_VERSION = 2  # bump to invalidate the on-disk egress cache (2: R5 reads the extract without park_ride, #45)


@lru_cache(maxsize=1)
def pathways() -> pd.DataFrame:
    """One row per usable direction: entrance (index into ``entrances()``),
    stop (R5 index), mm (traversal time as distance at the default speed), inbound
    (True: entrance -> stop, used for access; False: stop -> entrance, egress)."""
    ids = stop_index()
    p = read_gtfs("pathways.txt")
    stops = read_gtfs("stops.txt", usecols=["stop_id", "location_type"])
    kind = stops.set_index("stop_id").location_type
    ent = entrances()
    eidx = pd.Series(np.arange(len(ent)), index=ent.entrance_id)
    rows = []
    for r in p.itertuples():
        mm = int(r.traversal_time) * WALK_MM_PER_S
        f, t = kind.get(r.from_stop_id), kind.get(r.to_stop_id)
        if f == "2" and t == "0":
            e, s, dirs = r.from_stop_id, r.to_stop_id, [True] + ([False] if r.is_bidirectional == "1" else [])
        elif f == "0" and t == "2":
            e, s, dirs = r.to_stop_id, r.from_stop_id, [False] + ([True] if r.is_bidirectional == "1" else [])
        else:
            continue  # the feed has no other kind
        if s in ids and e in eidx:
            rows += [(int(eidx[e]), ids[s], mm, d) for d in dirs]
    out = pd.DataFrame(rows, columns=["entrance", "stop", "mm", "inbound"])
    # duplicates (same entrance and stop twice): keep the quickest
    return out.groupby(["entrance", "stop", "inbound"], as_index=False).mm.min()


@lru_cache(maxsize=1)
def entrances() -> pd.DataFrame:
    """Entrances used by pathways: entrance_id, lat, lon (in a fixed order)."""
    p, s = read_gtfs("pathways.txt"), read_gtfs("stops.txt")
    s = s[s.location_type == "2"]
    used = set(p.from_stop_id) | set(p.to_stop_id)
    s = s[s.stop_id.isin(used)].sort_values("stop_id")
    return pd.DataFrame({"entrance_id": s.stop_id.to_numpy(), "lat": s.stop_lat.astype(float).to_numpy(),
                         "lon": s.stop_lon.astype(float).to_numpy()})


def entrance_pointset():
    """Entrances as an R5 point set (r5_export.entrance_pointset)."""
    from . import r5_export

    return r5_export.entrance_pointset()


def access_through_entrances(acc_stops: np.ndarray, acc_seconds: np.ndarray, entrance_seconds: np.ndarray,
                             walk_mm_per_s: int, limit_s: int) -> tuple[np.ndarray, np.ndarray]:
    """Replace access times to stops with entrance pathways by the best
    (walk to entrance + traversal) below ``limit_s``. ``entrance_seconds``: walk
    time from the origin to each entrance (UNREACHED if not reached)."""
    return access_through(acc_stops, acc_seconds, entrance_seconds, walk_mm_per_s, limit_s, *_inbound_arrays())


def access_through(acc_stops, acc_seconds, entrance_seconds, walk_mm_per_s: int, limit_s: int,
                   ent: np.ndarray, stop: np.ndarray, mm: np.ndarray, station_stops: np.ndarray):
    """``access_through_entrances`` with the inbound pathways given (entrance,
    stop, mm per pathway; the stops that have one): no GTFS or R5 needed."""
    t_ent = entrance_seconds[ent].astype(np.int64)
    cand = t_ent + mm // walk_mm_per_s
    ok = (t_ent < UNREACHED) & (cand < limit_s)
    best = np.full(int(stop.max()) + 1, UNREACHED, np.int64)
    np.minimum.at(best, stop[ok], cand[ok])
    new_stops = np.flatnonzero(best < UNREACHED)
    keep = ~np.isin(acc_stops, station_stops)
    stops = np.concatenate([acc_stops[keep], new_stops]).astype(np.int32)
    secs = np.concatenate([acc_seconds[keep], best[new_stops]]).astype(np.int32)
    order = np.argsort(stops, kind="stable")
    return stops[order], secs[order]


@lru_cache(maxsize=1)
def _inbound_arrays():
    inb = pathways().query("inbound")
    return (inb.entrance.to_numpy(), inb.stop.to_numpy(), inb.mm.to_numpy(np.int64),
            np.sort(inb.stop.unique()).astype(np.int32))


def _cache_key(n_points: int) -> str:
    from . import config, step_free

    parts = [str(_VERSION), str(n_points)]
    if step_free.is_step_free(config.SCENARIO):  # wheelchair walks (keys of other networks unchanged)
        parts.append(step_free.WALKS)
    for p in (feed_file(), osm_file()):
        st = p.stat()
        parts += [p.name, str(st.st_size), str(int(st.st_mtime))]
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:16]


def exit_walks(grid_egress, n_points: int) -> pd.DataFrame:
    """Walking distance (mm) from each entrance to every cell within 2 km:
    entrance, point, mm. R5 street searches by distance from each entrance,
    turned into cell distances with the grid's own linkage. Cached on disk."""
    path = CACHE / "stations" / f"exit_walks_{_cache_key(n_points)}.npz"
    if path.exists():
        z = np.load(path)
        return pd.DataFrame({"entrance": z["entrance"], "point": z["point"], "mm": z["mm"]})
    from . import r5_export
    from .settings import current

    ent = entrances()
    done = r5_export.entrance_walks(ent.lat.to_numpy(), ent.lon.to_numpy(), grid_egress, EGRESS_LIMIT_MM,
                                    current().runtime.workers)
    cols = {k: [r[i] for r in done] for i, k in enumerate(("entrance", "point", "mm"))}
    out = {k: np.concatenate(v) if v else np.empty(0, np.int32) for k, v in cols.items()}
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez(path, **out)
    return pd.DataFrame(out)


def egress_table_with_exits(offsets: np.ndarray, stops: np.ndarray, costs: np.ndarray, grid_egress,
                            n_points: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The grid's egress table (CSR by point: stops, costs in mm) with every stop
    that has an exit pathway re-costed as min over exits (traversal + exit walk)."""
    pw = pathways()
    out_pw = pw[~pw.inbound]
    walks = exit_walks(grid_egress, n_points)
    m = out_pw.merge(walks, on="entrance", suffixes=("_t", "_w"))
    m["cost"] = m.mm_t.astype(np.int64) + m.mm_w
    new = m.groupby(["point", "stop"], as_index=False).cost.min()
    point = np.repeat(np.arange(n_points), np.diff(offsets))
    old = pd.DataFrame({"point": point, "stop": stops, "cost": costs.astype(np.int64)})
    old = old[~old.stop.isin(out_pw.stop.unique())]
    t = pd.concat([old, new], ignore_index=True).sort_values(["point", "stop"], kind="stable")
    if t.cost.max() >= 2**31:
        raise OverflowError("egress cost does not fit in int32")
    new_offsets = np.zeros(n_points + 1, np.int64)
    new_offsets[1:] = np.cumsum(np.bincount(t.point, minlength=n_points))
    return new_offsets, t.stop.to_numpy(np.int32), t.cost.to_numpy(np.int32)


def station_points(want) -> dict:
    """(station name, line) -> (lat, lon) for each pair in ``want``: the mean of the stops of that name served by
    the line (metro and RER/train routes of IDFM's feed, as published)."""
    import zipfile

    from .config import RAW

    z = zipfile.ZipFile(RAW / "gtfs" / "IDFM-gtfs.zip")
    want = set(want)
    routes = pd.read_csv(z.open("routes.txt"), dtype=str, usecols=["route_id", "route_short_name", "route_type"])
    routes = routes[routes.route_type.isin(["1", "2"]) & routes.route_short_name.isin({l for _, l in want})]
    stops = pd.read_csv(z.open("stops.txt"), dtype=str, usecols=["stop_id", "stop_name", "stop_lat", "stop_lon"])
    names = {s for s, _ in want}
    cand = set(stops[stops.stop_name.isin(names)].stop_id)
    rows = []
    all_trips = pd.read_csv(z.open("trips.txt"), dtype=str, usecols=["route_id", "trip_id"]).merge(routes, on="route_id")
    line_of = all_trips.set_index("trip_id").route_short_name
    for ch in pd.read_csv(z.open("stop_times.txt"), dtype=str, usecols=["trip_id", "stop_id"], chunksize=5_000_000):
        ch = ch[ch.stop_id.isin(cand) & ch.trip_id.isin(line_of.index)]
        rows.append(ch.assign(line=ch.trip_id.map(line_of))[["stop_id", "line"]].drop_duplicates())
    sl = pd.concat(rows).drop_duplicates().merge(stops, on="stop_id")
    out = {}
    for s, l in want:
        x = sl[(sl.stop_name == s) & (sl.line == l)]
        if x.empty:
            raise ValueError(f"no stop {s!r} on line {l} in the file")
        out[(s, l)] = (x.stop_lat.astype(float).mean(), x.stop_lon.astype(float).mean())
    return out
