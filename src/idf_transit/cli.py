"""Command line: ``idf-transit <command>`` (run ``idf-transit -h``)."""

from __future__ import annotations

import argparse
import datetime as dt
import logging
import re
import os
import sys
import time
import unicodedata
from pathlib import Path

from .config import OUTPUTS


def _slug(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "isochrone"


def cmd_download(a):
    from .download import download_all

    download_all(force=a.force, skip_sirene=a.skip_sirene, latest=a.latest)


def cmd_prepare(a):
    from . import layers
    from .census import build_communes, build_grid

    build_communes()
    build_grid()
    layers.build_all()


def cmd_network(a):
    """The routing inputs of the network in use: the cleaned OSM extract and the feed (``bundle`` builds them first
    when missing). ``--find-islands``: record new walking islands, then rebuild the extract without them. ``--r5``:
    R5's network too, the reference of the identity checks (needs Java)."""
    from .network import current_gtfs, osm_path, representative_weekday, write_islands

    t = time.time()
    osm, gtfs = osm_path(), current_gtfs()
    if a.find_islands:
        new = write_islands()
        print(f"{new} new island ways recorded" + (": the extract is rebuilt without them" if new else ""))
        osm = osm_path()
    if a.r5:
        from .network import load_network

        load_network()
    print(f"Ready in {time.time() - t:.0f}s: {osm.name}, {gtfs.name}" + (", R5's network" if a.r5 else "")
          + f"; representative day: {representative_weekday()}")


def cmd_map(a):
    from .webmap import build_map

    print(build_map(a.out))


def cmd_isochrone(a):
    from .isochrones import isochrone_polygons, travel_times
    from .network import representative_weekday
    from .webmap import build_map

    day = dt.date.fromisoformat(a.date) if a.date else representative_weekday()
    departure = dt.datetime.combine(day, dt.time.fromisoformat(a.time))
    thresholds = [int(t) for t in a.thresholds.split(",")]
    origin = (a.lat, a.lon)

    t = time.time()
    tt = travel_times(
        origin,
        departure,
        modes=a.modes.split(","),
        departure_time_window=dt.timedelta(minutes=a.window),
        percentile=a.percentile,
        max_time=dt.timedelta(minutes=max(120, *thresholds)),  # the bundle's trip limit: answered without Java
        max_time_walking=dt.timedelta(minutes=a.max_walk) if a.max_walk else None,
        **{f"{leg}_walk": dt.timedelta(minutes=getattr(a, f"{leg}_walk"))
           for leg in ("access", "egress", "transfer", "direct") if getattr(a, f"{leg}_walk")},
    )
    iso = isochrone_polygons(tt, thresholds, smooth_m=a.smooth)
    print(f"Computed in {time.time() - t:.0f}s\n")
    print(iso[["minutes", "pop_cum", "jobs_cum", "area_km2_cum"]].rename(columns={"minutes": "within_min"}).round(0).to_string(index=False))

    name = a.name or f"{a.lat:.4f}_{a.lon:.4f}"
    stem = OUTPUTS / "isochrones" / f"{_slug(name)}_{departure:%Y%m%d_%H%M}"
    stem.parent.mkdir(parents=True, exist_ok=True)
    iso.to_crs("EPSG:4326").to_file(stem.with_suffix(".geojson"), driver="GeoJSON")
    tt[["cell_id", "travel_time", "pop", "jobs"]].to_parquet(stem.with_suffix(".travel_times.parquet"))
    html = build_map(stem.with_suffix(".html"), iso=iso, tt_grid=tt, origin=origin, title=a.name or "Isochrones")
    print(f"\n→ {html}\n→ {stem.with_suffix('.geojson')}")


def cmd_allpairs(a):
    from . import allpairs

    print(allpairs.compute())


def cmd_bundle(a):
    """Bundles (and their cell tables) of the network in use, or with --all of every network, without a JVM
    (netbuild), up to --jobs N at once (~2.5-4 GB each). --r5: from R5's network instead (the reference, Java)."""
    from concurrent.futures import ThreadPoolExecutor

    from . import bundle, config, scenarios
    from .network import current_gtfs, earlier_feeds, todays_feed

    names = ["current", *scenarios.SCENARIOS] if a.all else [config.SCENARIO]
    if a.all:  # every scenario whose feed exists, in today's version or another (networks are built if missing, in the subprocess)
        names = [n for n in names if n == "current" or todays_feed(n).exists() or earlier_feeds(n)]
    for n in names:  # one at a time, before the jobs: they share the corrected feed
        current_gtfs(n)
    jvm = "8G" if a.jobs > 1 else None  # R5's network (--r5, --r5-grid) peaks at ~7.2 GB: 2 jobs fit in 24 GB, 3 do not

    def one(n):
        if getattr(a, "r5", False):
            bundle.build_in_subprocess(n, a.force, jvm, "--r5")
            bundle.add_cells_in_subprocess(n)
        else:
            bundle.ensure_in_subprocess(n, a.force, jvm)  # the bundle, then the cell tables
        if a.r5_grid:
            bundle.build_in_subprocess(n, False, None, "--r5-grid")  # R5's walking tables: 12 GB cap
        return bundle.path_for(n)

    with ThreadPoolExecutor(max(1, a.jobs)) as pool:
        for path in pool.map(one, names):
            print(path)


def cmd_live(a):
    from .live import serve

    serve(port=a.port, open_browser=not a.no_open)


def cmd_stations(a):
    from . import station_pages

    station_pages.compute()


def cmd_station_access(a):
    from . import station_access, station_foot

    station_access.compute()
    station_foot.compute()  # the foot network around each station, from the current network's bundle


def cmd_station_review(a):
    from . import station_review

    station_review.compute(a.station or None, a.metro)


def cmd_web(a):
    from . import static_site

    out = a.out or static_site.OUT
    if a.check:
        diffs = static_site.check(out)
        for d in diffs:
            print(d)
        print(f"{out}: " + ("out of step with the codebase: idf-transit web" if diffs else "in step with the codebase"))
        raise SystemExit(1 if diffs else 0)
    if a.serve:
        slow = {"rtt_ms": a.rtt, "down_bps": a.down * 1e6, "cpu": a.cpu} if a.slow else None
        static_site.serve(out, a.port, slow)
        return
    static_site.JOBS = a.jobs
    static_site.export(out, a.only, exact=a.exact, full=a.full)


def _prepared() -> bool:
    """Whether ``prepare``'s outputs are all there (it rebuilds them all when run)."""
    from . import layers
    from .config import COMMUNES_IDF, GRID_200M

    return all(f.exists() for f in (COMMUNES_IDF, GRID_200M, layers.DEPARTEMENTS, layers.ROADS, layers.LINES,
                                    layers.LINE_SHAPES, layers.STATIONS))


def cmd_isochrones_live(a):
    """From a fresh clone to the live map in the browser: the data, the grid and map layers, today's network
    and the 2031 Grand Paris Express (``--scenario``: that one instead) with their query bundles, each
    skipped when already there, then the server. The map's menu builds the other networks when first chosen.
    The City, Residents and Jobs tabs stay greyed out until ``idf-transit access-maps``."""
    from . import bundle, config, scenarios
    from .download import download_all

    say = lambda i, msg: print(f"\n[{i}/4] {msg}", flush=True)  # noqa: E731
    say(1, "Data: IDFM timetables, OpenStreetMap, INSEE, Sirene (~900 MB the first time), "
           + ("today's, from each source (IDFM's server can be slow)" if a.latest else
              "the snapshot the published results come from"))
    download_all(latest=a.latest)
    say(2, "Grid and map layers" + (": already built" if _prepared() else " (several minutes, once)"))
    if not _prepared():
        cmd_prepare(a)
    # today's network and the full Grand Paris Express (or the one asked for): the others from the map's menu
    nets = list(dict.fromkeys(["current", config.SCENARIO if config.SCENARIO != "current" else "gpe2031"]))
    for n in nets:
        done = bundle.exists(n) and bundle.has_cells(n)
        say(3, f"Network and query bundle: {scenarios.LABELS.get(n, n)}"
            + (": already built" if done else " (about a minute, once)"))
        bundle.ensure_in_subprocess(n)
    say(4, f"Live map on http://127.0.0.1:{a.port} (Ctrl-C to stop)")
    cmd_live(a)


ACCESS_MINUTES = 5  # on an Apple-silicon laptop: matrix 3 min (2026-12-24, ticket #82), the four cities 1 (2026-12-25, #87)


def cmd_access_maps(a):
    """The City, Residents and Jobs tabs of a network: its all-pairs matrix and reach curves (allpairs), then
    its one-hour cities for each time budget (scripts/one_hour_city.py). Asks first: it is long."""
    import shutil
    import subprocess

    from . import allpairs, config, matrix_pass
    from .config import CACHE, ROOT
    from .settings import activate, current, map_delays
    from .tab_layers import CITY_MINUTES, available

    import dataclasses

    late = map_delays()  # the tabs count the delays (as_run.py), when the map does (--delays)
    activate(model=dataclasses.replace(current().model, delays=late))
    sc = config.SCENARIO
    have = available(sc)
    todo_city = [t for t in CITY_MINUTES if t not in have["city"]]
    if have["reach"] and not todo_city:
        print(f"The access maps and one-hour cities of {sc} are already computed.")
        return
    import idf_raptor

    n = len(allpairs.cells())
    need_gb = n * n / 1e9 * 1.1  # by the search: the matrix uncompressed while it's computed (~1/10 of it after), + curves
    packed = current().runtime.pack
    whole_gb = matrix_pass.room(2 * n, n, 0 if packed else n) / 1e9  # by the backward pass: the rows of the curves' other origins too
    CACHE.mkdir(parents=True, exist_ok=True)
    free_gb = shutil.disk_usage(CACHE).free / 1e9
    gpu = idf_raptor.HAS_GPU and current().runtime.device != "cpu"
    print(f"Access maps and one-hour cities of the {sc} network, "
          f"{'with its delays' if late else 'on the published timetable (the default)'}:\n"
          f"- the travel time between every pair of the {n:,} cells with residents or jobs, the reach curves, then\n"
          f"  the one-hour cities ({', '.join(map(str, todo_city)) or 'done'} min);\n"
          + (f"- about {ACCESS_MINUTES} min with a GPU (measured on an Apple-silicon laptop); without one, it runs on\n"
             f"  the CPU, longer (not measured);\n" if gpu else
             "- on the CPU (this build has no GPU support, or IDF_DEVICE=cpu): longer than with a GPU (not measured);\n")
          + f"- up to {whole_gb:.0f} GB of disk while it runs, ~{need_gb / 9 if packed else need_gb:.1f} GB kept after "
          f"({free_gb:.0f} GB free in {CACHE}; with less than {whole_gb:.0f}, {need_gb:.0f} are enough, but the matrix\n"
          f"  takes about 20 min);\n"
          f"- it can be stopped (Ctrl-C) and run again: the matrix or the cities in progress start over.")
    if free_gb < need_gb:
        sys.exit(f"Not enough free disk: {need_gb:.0f} GB needed, {free_gb:.0f} GB free.")
    if not a.yes and input("Continue? [y/N] ").strip().lower() not in ("y", "yes", "o", "oui"):
        print("Nothing done.")
        return
    if not have["reach"]:
        t = time.time()
        print(allpairs.compute(), f"({(time.time() - t) / 60:.0f} min)", flush=True)
    if todo_city:
        subprocess.run([sys.executable, str(ROOT / "scripts" / "one_hour_city.py"), "--scenario", sc,
                        "--minutes", *map(str, todo_city)], check=True,
                       env={**os.environ, "IDF_DELAYS": "1" if late else "0"})
    print("Done: restart the live map (idf-transit live) and the tabs open.")


def cmd_compare_prim(a):
    from . import compare_prim, config

    if config.SCENARIO != "current":
        sys.exit("PRIM only knows today's network: compare-prim takes no --scenario.")
    compare_prim.run(a.trips, a.seed, a.max_requests, a.dry_run)


def lean_memory() -> None:
    """macOS keeps the large blocks a program frees at hand, gigabytes over a matrix. It reads MallocLargeCache when a process
    starts: this one starts again with 0, unless the variable is set (MallocLargeCache=1 keeps macOS's way). Nothing elsewhere."""
    if sys.platform == "darwin" and "MallocLargeCache" not in os.environ:
        sys.stdout.flush()
        os.execve(sys.executable, [sys.executable, *sys.orig_argv[1:]], {**os.environ, "MallocLargeCache": "0"})


def main(argv=None):
    p = argparse.ArgumentParser(prog="idf-transit", description=__doc__)
    p.add_argument("-v", "--verbose", action="store_true")
    p.add_argument("--workers", type=int, metavar="N", help="threads for a matrix or many origins (default 2, or IDF_WORKERS): "
                   "a matrix takes 4.1 GB of memory with 2, up to 8.5 with 4")
    p.add_argument("--uncompressed", action="store_true", help="write matrices and the networks' stop times as they are, not "
                   "packed (or IDF_PACK=0): 6.4 GB for a matrix instead of 0.4 to 0.6. With allpairs, a packed matrix is unpacked")
    p.add_argument("--scenario", help="the network: current (default, or IDF_SCENARIO), l15s, gpe2027, gpe2029, gpe2031, "
                   "current-stepfree, gpe2031-stepfree")
    d = p.add_mutually_exclusive_group()
    d.add_argument("--delays", action="store_true",
                   help="the optional delays module, not validated: a departure at random on the network as it really "
                   "runs, tabs computed and read with the delays, a delays page (or IDF_MAP_DELAYS=1)")
    d.add_argument("--no-delays", action="store_true",
                   help="the published timetable everywhere, the default (or IDF_MAP_DELAYS=0)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("isochrones-live", help="start here: download and build what the live map needs "
                       "(each step once), then open it in the browser")
    s.add_argument("--port", type=int, default=8777)
    s.add_argument("--no-open", action="store_true", help="don't open a browser tab")
    s.add_argument("--latest", action="store_true",
                   help="today's data from each source, not the snapshot the published results come from")
    s.set_defaults(func=cmd_isochrones_live)

    s = sub.add_parser("access-maps", help="the City, Residents and Jobs tabs of a network: all-pairs matrix and "
                       "one-hour cities (~30 min with a GPU, ~7 GB of disk while it runs; asks first)")
    s.add_argument("--yes", action="store_true", help="don't ask")
    s.set_defaults(func=cmd_access_maps)

    s = sub.add_parser("download", help="download raw datasets into data/raw")
    s.add_argument("--force", action="store_true", help="re-download even if present (to switch between the two)")
    s.add_argument("--latest", action="store_true",
                   help="today's data from each source (default: the snapshot the published results come from)")
    s.add_argument("--skip-sirene", action="store_true")
    s.set_defaults(func=cmd_download)

    s = sub.add_parser("prepare", help="build the 200 m population/jobs grid and map layers")
    s.set_defaults(func=cmd_prepare)

    s = sub.add_parser("network", help="the routing inputs: the cleaned OSM extract and the feed (no Java)")
    s.add_argument("--find-islands", action="store_true",
                   help="record walking islands (cut off from the main network), then rebuild the extract without them")
    s.add_argument("--r5", action="store_true", help="R5's network too, the reference of the identity checks (Java)")
    s.set_defaults(func=cmd_network)

    s = sub.add_parser("map", help="write the interactive data map")
    s.add_argument("--out", type=lambda v: __import__("pathlib").Path(v), default=OUTPUTS / "map.html")
    s.set_defaults(func=cmd_map)

    s = sub.add_parser("isochrone", help="compute isochrones from a point and write an HTML map (from the query "
                                         "bundle; other windows, percentiles, modes, walking limits, dates or "
                                         "thresholds over 120 min go through R5's network: Java)")
    s.add_argument("--lat", type=float, required=True)
    s.add_argument("--lon", type=float, required=True)
    s.add_argument("--name", help="label for the origin (used in title / file name)")
    s.add_argument("--date", help="YYYY-MM-DD (default: the network's day, the data's download day or the nearest weekday)")
    s.add_argument("--time", default="08:00", help="departure time, start of the window (default 08:00)")
    s.add_argument("--window", type=int, default=60, help="departure window in minutes (default 60)")
    s.add_argument("--percentile", type=int, default=50, help="percentile over the window (default 50)")
    s.add_argument("--modes", default="TRANSIT,WALK", help="r5py TransportMode names, comma-separated")
    s.add_argument("--thresholds", default="15,30,45,60,75,90", help="minutes, comma-separated")
    s.add_argument("--max-walk", type=int, help="max walking minutes, every walking leg (default 30)")
    for leg, what in [("access", "to the first stop"), ("egress", "from the last stop"),
                      ("transfer", "between stops"), ("direct", "walking all the way")]:
        s.add_argument(f"--{leg}-walk", type=int, help=f"max walking minutes {what} (overrides --max-walk)")
    s.add_argument("--smooth", type=float, default=100.0, help="polygon smoothing radius in metres")
    s.set_defaults(func=cmd_isochrone)

    s = sub.add_parser("allpairs", help="travel times between all populated cells (~3 min on an Apple-silicon laptop)")
    s.set_defaults(func=cmd_allpairs)

    s = sub.add_parser("bundle", help="write the network's query bundle (no Java, ~30 s per network)")
    s.add_argument("--all", action="store_true", help="every network whose feed is built, one process each")
    s.add_argument("--force", action="store_true", help="rewrite even if present")
    s.add_argument("--jobs", type=int, default=1, help="networks built at once (default 1: RAM, power)")
    s.add_argument("--r5-grid", action="store_true", help="also R5's grid table (IDF_CELLS=centre, identity checks)")
    s.add_argument("--r5", action="store_true", help="from R5's network (Java): the reference the build is checked against")
    s.set_defaults(func=cmd_bundle)

    s = sub.add_parser("live", help="serve the map locally: click anywhere for an instant isochrone")
    s.add_argument("--port", type=int, default=8777)
    s.add_argument("--no-open", action="store_true", help="don't open a browser tab")
    s.set_defaults(func=cmd_live)

    s = sub.add_parser("compare-prim", help="random trips of today's network beside IDFM's journey planner (needs a free "
                       "PRIM key, in .env)")
    s.add_argument("--trips", type=int, default=100, help="one request each (default 100)")
    s.add_argument("--seed", type=int, default=1, help="another number draws other trips (default 1)")
    s.add_argument("--max-requests", type=int, default=100, help="stop before asking PRIM more than this (default 100)")
    s.add_argument("--dry-run", action="store_true", help="draw the trips and say how many requests they need")
    s.set_defaults(func=cmd_compare_prim)

    s = sub.add_parser("stations", help="the GPE station pages' figures (station_pages.py; the networks one at a time)")
    s.set_defaults(func=cmd_stations)

    s = sub.add_parser("station-access", help="the station and line pages' data (station_access.py: platforms, "
                       "depths, entrances, transfers, the foot network around each station)")
    s.set_defaults(func=cmd_station_access)

    s = sub.add_parser("station-review", help="entrance-to-platform walks on OpenStreetMap at every station, for "
                       "the review pages at /revue/ on the local server (station_review.py)")
    s.add_argument("--station", action="append", help="only this station (by its IDFM name), repeatable")
    s.add_argument("--metro", type=int, default=0, help="and this many metro stations drawn at random")
    s.set_defaults(func=cmd_station_review)

    s = sub.add_parser("web", help="export the live map as a static site (isochrones in the browser)")
    s.add_argument("--out", type=Path, help="default: outputs/web")
    s.add_argument("--only", nargs="+", help="networks to include (default: every one with a bundle)")
    s.add_argument("--check", action="store_true", help="is the export in step with the codebase? (exit 1 if not)")
    s.add_argument("--exact", action="store_true",
                   help="round nothing (walk seconds, street coordinates, reach values): for the identity checks")
    s.add_argument("--full", action="store_true",
                   help="redo everything (default: over an earlier export, only the parts whose sources changed)")
    s.add_argument("--jobs", type=int, default=1,
                   help="files compressed at once (default 1: power; 4 makes a first export ~3x faster)")
    s.add_argument("--serve", action="store_true", help="serve the exported folder locally")
    s.add_argument("--port", type=int, default=8778)
    s.add_argument("--slow", action="store_true",
                   help="with --serve: as on a bad connection and an old computer (--rtt, --down, --cpu)")
    s.add_argument("--rtt", type=int, default=200, help="--slow: ping, ms (default 200)")
    s.add_argument("--down", type=float, default=2.0, help="--slow: download, MB/s (default 2)")
    s.add_argument("--cpu", type=float, default=5.0, help="--slow: engine this many times slower (default 5)")
    s.set_defaults(func=cmd_web)

    a = p.parse_args(argv)
    if argv is None and a.cmd in ("access-maps", "allpairs"):
        lean_memory()
    if a.workers is not None:
        from . import settings

        try:
            settings.activate(workers=a.workers)
        except ValueError as e:
            p.error(str(e))
        os.environ["IDF_WORKERS"] = str(a.workers)  # the processes it starts too
    if a.uncompressed:
        from . import settings

        settings.activate(pack=False)
        os.environ["IDF_PACK"] = "0"
    if a.scenario:
        from . import settings

        try:
            settings.activate(a.scenario)
        except ValueError as e:
            p.error(str(e))
    if a.delays or a.no_delays:
        from . import settings

        os.environ["IDF_MAP_DELAYS"] = "1" if a.delays else "0"  # the processes it starts too (one-hour cities, builds)
        settings.activate(map_delays=a.delays)
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO, format="%(asctime)s %(message)s")
    a.func(a)


if __name__ == "__main__":
    sys.exit(main())
