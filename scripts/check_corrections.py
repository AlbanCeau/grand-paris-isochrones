"""Do the hand-checked correction tables still match a feed? Run on a new download before rebuilding (ticket #68).

    uv run python scripts/check_corrections.py [FEED] [--against OLD]   # default FEED: data/raw/gtfs/
    (--against: only what fails on FEED and not on OLD, e.g. the feed the corrections were made on)

Checks, against the feed's stops.txt, routes.txt and pathways.txt:
- corrections/entrances.csv and entrance_links_removed.csv: the stop and the entrance exist (entrance_links_removed: and
  the pathway it removes is still there, else the row is moot),
- corrections/gpe_entrances.csv: the existing stop the GPE station joins exists,
- corrections/as_run.csv: each line (mode, name) has a route in the feed,
- corrections/surface_transfers.csv: both lines run at a stop of that station,
- corrections/works/<day>.csv (every day listed): the route exists,
- results/station_pages/review.csv: the reviewed station's page still exists (station_access's slugs),
- the station names of results/depth/estimates.csv and corrections/ratp_booklets.csv: a stop of that name on that line.
Prints what is missing and exits 1 if anything is. Reads only.
"""

import csv
import sys
import zipfile
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
MODES = {"0": "tram", "1": "metro", "2": "rail", "3": "bus", "6": "cable", "7": "funicular"}
AS_RUN_MODES = {"metro": "metro", "rer": "rail", "transilien": "rail", "train": "rail", "tram": "tram", "bus": "bus"}


def rows(name: str) -> list[dict]:
    with open(ROOT / name, newline="") as f:
        return list(csv.DictReader(f))


def table(z: zipfile.ZipFile, name: str, cols: list[str]) -> pd.DataFrame:
    return pd.read_csv(z.open(name), dtype=str, usecols=cols)


def norm(s: str) -> str:
    import unicodedata

    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return "".join(c for c in s if c.isalnum())


def misses(feed: Path) -> list[str]:
    z = zipfile.ZipFile(feed)
    stops = table(z, "stops.txt", ["stop_id", "stop_name", "parent_station"])
    routes = table(z, "routes.txt", ["route_id", "route_short_name", "route_type"])
    paths = table(z, "pathways.txt", ["from_stop_id", "to_stop_id"])
    ids = set(stops.stop_id)
    pairs = set(zip(paths.from_stop_id, paths.to_stop_id)) | set(zip(paths.to_stop_id, paths.from_stop_id))
    routes = routes.assign(mode=routes.route_type.map(MODES))
    lines = set(zip(routes["mode"], routes.route_short_name.fillna("")))
    names = {norm(n) for n in stops.stop_name.fillna("")}
    bad: list[str] = []

    for r in rows("corrections/entrances.csv"):
        for k in ("stop_id", "entrance_id"):
            if r[k] not in ids:
                bad.append(f"entrances.csv: {k} {r[k]} ({r['entrance_name']}) not in the feed")
    for r in rows("corrections/entrance_links_removed.csv"):
        for k in ("stop_id", "entrance_id"):
            if r[k] not in ids:
                bad.append(f"entrance_links_removed.csv: {k} {r[k]} ({r['entrance_name']}) not in the feed")
        if (r["stop_id"], r["entrance_id"]) not in pairs:
            bad.append(f"entrance_links_removed.csv: no pathway {r['stop_id']} <-> {r['entrance_id']} left to remove")
    for r in rows("corrections/gpe_entrances.csv"):
        if r["stop_id"] not in ids:
            bad.append(f"gpe_entrances.csv: stop {r['stop_id']} ({r['station']}) not in the feed")
    for r in rows("corrections/as_run.csv"):
        mode = AS_RUN_MODES.get(r["mode"], r["mode"])
        if (mode, r["line"]) not in lines:
            bad.append(f"as_run.csv: no {r['mode']} line {r['line']} ({r['operator']}) in the feed")
    for f in sorted((ROOT / "corrections" / "works").glob("*.csv")):
        for r in rows(f"corrections/works/{f.name}"):
            if r["route_id"] not in set(routes.route_id):
                bad.append(f"works/{f.name}: route {r['route_id']} ({r['line']}) not in the feed")
    for r in rows("corrections/surface_transfers.csv"):
        if norm(r["station"]) not in names:
            bad.append(f"surface_transfers.csv: no stop named {r['station']}")
    for name, col in (("results/depth/estimates.csv", "station"), ("corrections/ratp_booklets.csv", "station")):
        for r in rows(name):
            if norm(r[col]) not in names:
                bad.append(f"{Path(name).name}: no stop named {r[col]} (line {r.get('line', '')})")

    data = ROOT / "data" / "processed" / "station_access.json"
    if data.exists():
        import json

        slugs = {s["slug"] for s in json.loads(data.read_text())["stations"]}
        for r in rows("results/station_pages/review.csv"):
            if r["slug"] not in slugs:
                bad.append(f"review.csv: station page {r['slug']} gone (from {data.name}, rebuild it on this feed first)")

    print(f"{feed}: {len(stops):,} stops, {len(routes):,} routes, {len(paths):,} pathways")
    return bad


def main(argv: list[str]) -> int:
    import argparse

    p = argparse.ArgumentParser()
    p.add_argument("feed", nargs="?", default=ROOT / "data" / "raw" / "gtfs" / "IDFM-gtfs.zip", type=Path)
    p.add_argument("--against", type=Path, help="report only what fails on FEED and not on this feed")
    a = p.parse_args(argv)
    bad = misses(a.feed)
    if a.against:
        old = set(misses(a.against))
        known = [b for b in bad if b in old]
        bad = [b for b in bad if b not in old]
        if known:
            print(f"  ({len(known)} already failing on {a.against.name}, not counted)")
    for b in bad:
        print("  missing:", b)
    print("OK: every correction matches" if not bad else f"{len(bad)} corrections don't match")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
