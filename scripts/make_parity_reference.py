"""Stock R5's answers on the small networks of ``idf_transit.parity`` (ticket #83), stored beside their inputs.

    uv run python scripts/make_parity_reference.py --draw 1 2 3 --into <folder>     # draw cases (no Java)
    uv run python scripts/make_parity_reference.py <case folder>...                 # R5's answers: r5.npz in each
    uv run python scripts/make_parity_reference.py --region <folder> --heap 12G     # Île-de-France, drawn and answered

R5 builds each network as r5py does (``r5py.TransportNetwork``: R5's own walking tables too), then loads it from its cache,
in one JVM of 2 GB, about a second per case. Loading matters: R5 then files its streets anew, and links a few points
otherwise than on the network it has just built. Every later use of a network, r5py's and ours (r5_network), is a loaded one.
Nothing of ours runs on R5's side. r5py's cache is $XDG_CACHE_HOME, or a temporary folder of this process, with R5's jar
copied in, and the network if R5 has built it before: never ~/.cache/r5py itself, whose links other work relies on.

r5.npz holds, as R5 has them: the streets with the stops linked, the patterns and transfers, each day's trips, the points'
linkage and egress table, and per request and origin the stops reached on foot, the seconds at every stop
(FastRaptorWorker) and the minutes at every point (TravelTimeComputer). ``meta`` says which R5, r5py, Java and inputs.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

import numpy as np


USUAL = Path.home() / ".cache" / "r5py"  # r5py's own: read, never written


def _isolate(folder: Path) -> Path:
    """r5py's cache in $XDG_CACHE_HOME, else in ``folder``, with R5's jar copied in. Before r5py and idf_transit.network
    are imported."""
    folder = Path(os.environ.get("XDG_CACHE_HOME") or folder)
    cache = folder / "r5py"
    if cache.resolve() == USUAL.resolve():
        sys.exit(f"{cache} is shared: set XDG_CACHE_HOME to another folder, or leave it out")
    cache.mkdir(parents=True, exist_ok=True)
    for jar in USUAL.glob("r5-*.jar"):
        if not (cache / jar.name).exists():
            shutil.copy2(jar, cache / jar.name)
    os.environ["XDG_CACHE_HOME"] = str(folder)
    return cache


def day_arrays(tl, task) -> dict[str, np.ndarray]:
    """The trips running for a request, by pattern (R5's FilteredPatterns)."""
    from idf_transit.parity import _csr, digests

    f = tl.filteredPatternCache.get(task.transitModes, tl.getActiveServicesForDate(task.date))
    n = int(tl.tripPatterns.size())
    running, no_overtaking, trips = np.zeros(n, bool), np.zeros(n, bool), np.zeros(n, np.int64)
    deps, arrs = [], []
    for p in range(n):
        fp = f.patterns.get(p)
        if fp is None or not f.runningScheduledPatterns.get(p):
            continue
        running[p], no_overtaking[p], trips[p] = True, bool(fp.noScheduledOvertaking), int(fp.runningScheduledTrips.size())
        ts = list(fp.runningScheduledTrips)
        deps.append(np.concatenate([np.asarray(t.departures, np.int32) for t in ts] + [np.empty(0, np.int32)]))
        arrs.append(np.concatenate([np.asarray(t.arrivals, np.int32) for t in ts] + [np.empty(0, np.int32)]))
    return dict(running=running, no_overtaking=no_overtaking, n_trips=trips, departures=digests(deps), arrivals=digests(arrs))


def answer(folder: Path, scratch: Path, meta: dict) -> dict[str, np.ndarray]:
    """Everything R5 says about a case."""
    import geopandas as gpd
    import r5py
    from com.conveyal.r5.analyst import TravelTimeComputer
    from com.conveyal.r5.profile import FastRaptorWorker, StreetMode
    from com.conveyal.r5.streets import StreetRouter
    from r5py.r5.regional_task import RegionalTask
    from shapely.geometry import Point

    from idf_transit import network, parity
    from idf_transit.parity import network_arrays

    points, requests = parity.read_case(folder)
    # r5py links its inputs into its cache by file name alone: a name per case and run
    key = f"{folder.name}-{time.time_ns()}"
    osm, gtfs = scratch / f"{key}.osm.pbf", scratch / f"{key}.zip"
    shutil.copy2(folder / "streets.osm.pbf", osm)
    shutil.copy2(folder / "feed.zip", gtfs)
    built = network.network_cache_file(osm, gtfs)
    usual = USUAL / built.name
    if usual.exists():  # R5 built it for something else: a copy of its file
        shutil.copyfile(usual, built)
    else:
        r5py.TransportNetwork(osm, [gtfs], allow_errors=True)  # built, and saved in r5py's cache
    net = r5py.TransportNetwork(osm, [gtfs], allow_errors=True)  # loaded from there
    tn = net._transport_network
    if tn.transitLayer.stopToVertexDistanceTables is None:  # r5_network leaves them out of its files
        tn.transitLayer.buildDistanceTables(None)
    tl, sl = tn.transitLayer, tn.streetLayer
    out = network_arrays(tn)

    dest = gpd.GeoDataFrame({"id": range(len(points))}, geometry=[Point(lon, lat) for lat, lon in points], crs="EPSG:4326")
    pointset = None
    for k, r in enumerate(requests):
        task = RegionalTask(
            net, origin=Point(0, 0), destinations=dest if pointset is None else None, departure=parity.departure(r),
            departure_time_window=dt.timedelta(minutes=r.window_min), percentiles=list(r.percentiles),
            transport_modes=[r5py.TransportMode[m] for m in r.modes] + [r5py.TransportMode.WALK],
            max_time=dt.timedelta(minutes=r.max_trip_min), max_time_walking=dt.timedelta(minutes=r.max_walk_min),
            speed_walking=r.speed_kmh, max_public_transport_rides=r.max_rides)._regional_task
        # r5py raises the trip limit to the walking limit when that one is longer: both as the case says
        task.maxTripDurationMinutes, task.maxWalkTime = r.max_trip_min, r.max_walk_min
        if pointset is None:
            pointset = task.destinationPointSets[0]
        task.destinationPointSets = [pointset]
        out |= {f"r{k}_{n}": v for n, v in day_arrays(tl, task).items()}
        for j, o in enumerate(r.origins):
            task.fromLat, task.fromLon = float(points[o, 0]), float(points[o, 1])
            values = TravelTimeComputer(task, tn).computeTravelTimes().travelTimes.getValues()
            out[f"r{k}_o{j}_minutes"] = np.array([np.asarray(v, np.int32) for v in values], np.int32)
            # the same search again, for the seconds inside it (TravelTimeComputer, WALK)
            sr = StreetRouter(sl)
            sr.profileRequest, sr.streetMode = task, StreetMode.WALK
            if not sr.setOrigin(task.fromLat, task.fromLon):
                continue
            sr.timeLimitSeconds = min(r.max_trip_min * 60, int(task.getMaxTimeSeconds(StreetMode.WALK)))
            sr.quantityToMinimize = StreetRouter.State.RoutingVariable.DURATION_SECONDS
            sr.route()
            reached = sr.getReachedStops()
            stops, secs = np.asarray(reached.keys(), np.int32), np.asarray(reached.values(), np.int32)
            order = np.argsort(stops)
            out[f"r{k}_o{j}_access"] = np.stack([stops[order], secs[order]])
            if len(stops):
                times = FastRaptorWorker(tl, task, reached).route()
                out[f"r{k}_o{j}_stops"] = parity.digests(np.asarray(x, np.int32) for x in times)

    at = parity.snap_points(points)
    splits = np.full((len(at), 7), -1, np.int64)
    for i, (lat, lon) in enumerate(at.tolist()):
        s = sl.findSplit(lat, lon, 1600.0, StreetMode.WALK)
        if s is not None:
            splits[i] = [s.edge, s.seg, s.vertex0, s.vertex1, s.distance0_mm, s.distance1_mm, s.distanceToEdge_mm]
    out["snaps"] = parity.snap_digests(splits)
    linked = tn.linkageCache.getLinkage(pointset, sl, StreetMode.WALK)
    table = linked.getEgressCostTable()
    table.destructivelyTransposeForPropagationAsNeeded()
    out["link"] = np.stack([np.asarray(x, np.int32) for x in (linked.edges, linked.distances0_mm, linked.distances1_mm,
                                                              linked.distancesToEdge_mm)])
    rows = []
    for i in range(len(points)):
        m = table.getCostTableForPoint(i)
        s = np.asarray(m.keys(), np.int32) if m is not None else np.empty(0, np.int32)
        c = np.asarray(m.values(), np.int32) if m is not None else np.empty(0, np.int32)
        o = np.argsort(s)
        rows.append((s[o], c[o]))
    out["egress_offsets"], out["egress_stops"] = parity._csr([s for s, _ in rows])
    out["egress_costs"] = parity._csr([c for _, c in rows])[1]
    digest = {f: hashlib.sha256((folder / f).read_bytes()).hexdigest() for f in ("streets.osm.pbf", "feed.zip", "case.json")}
    out["meta"] = np.array(json.dumps({**meta, "inputs": digest}))
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cases", nargs="*", type=Path, help="case folders to answer")
    ap.add_argument("--draw", nargs="*", type=int, default=[], help="seeds to draw first")
    ap.add_argument("--into", type=Path, help="where --draw writes its cases (seed-<n>); without --draw, the four built by hand")
    ap.add_argument("--region", type=Path, help="draw Île-de-France's case here and answer it (8 to 10 min, a 12 GB heap)")
    ap.add_argument("--heap", default="2G")
    a = ap.parse_args()
    from idf_transit import parity

    for seed in a.draw:
        parity.write_case(a.into / f"seed-{seed:03d}", *parity.draw(seed), note=f"parity.draw({seed})")
    if a.into and not a.draw:
        for f in (parity.stop_without_street, parity.edge_of_no_length, parity.limits, parity.pruning):
            parity.write_case(a.into / f.__name__.replace("_", "-"), *f(), note=f"parity.{f.__name__}()")
    if not a.cases and not a.region:
        return
    with tempfile.TemporaryDirectory(prefix="parity-r5-") as tmp:
        scratch = Path(tmp)
        cache = _isolate(scratch / "xdg")
        from idf_transit import jvm, network

        if network.R5PY_CACHE.resolve() != cache.resolve():
            sys.exit(f"idf_transit.network was imported before the cache moved: {network.R5PY_CACHE}")
        if a.region:
            parity.region(a.region)
            a.cases.append(a.region)
        t0 = time.perf_counter()
        r5py = jvm.import_r5py(a.heap)
        from r5py.util.config import Config

        if Path(Config().CACHE_DIR).resolve() != cache.resolve():
            sys.exit(f"r5py's cache is {Config().CACHE_DIR}, not {cache}")
        import java.lang

        jar = next(cache.glob("r5-*.jar"))
        meta = {"r5": jar.name, "r5_sha256": hashlib.sha256(jar.read_bytes()).hexdigest(), "r5py": r5py.__version__,
                "java": str(java.lang.System.getProperty("java.version")),
                "made": dt.date.today().isoformat(), "by": "scripts/make_parity_reference.py"}
        print(f"JVM {a.heap}: {time.perf_counter() - t0:.1f} s", flush=True)
        for folder in a.cases:
            t = time.perf_counter()
            out = answer(folder, scratch, meta)
            np.savez_compressed(folder / "r5.npz", **out)
            n = [int((v < 2**31 - 1).sum()) for key, v in out.items() if key.endswith("_minutes")]
            print(f"{folder.name}: {len(out['stop_ids'])} stops, {len(out['from'])} edges, {len(n)} searches, "
                  f"{sum(n) / max(1, len(n)):.0f} values reached each, {(folder / 'r5.npz').stat().st_size / 1e3:.0f} KB, "
                  f"{time.perf_counter() - t:.1f} s", flush=True)


if __name__ == "__main__":
    main()
