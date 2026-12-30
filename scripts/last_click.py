"""The last click on the map in a browser (localhost), replayed with the reference engine.

    uv run python scripts/last_click.py [--hover] [--no-replay]

Reads outputs/debug/ (idf_transit/debuglog.py: the page reports each click and
hover route there) and prints where the click was, the settings and what the
panel showed; then recomputes the isochrone natively (Bundle.travel_times, the
live server's path) and compares it with the minutes the browser drew, cell by
cell (and the compared network's when there was one). --hover: the last hover
route, recomputed with Bundle.route_to. The map as drawn: outputs/debug/last_snapshot.png.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys

import numpy as np

from idf_transit.debuglog import DIR


def departure(b, hhmm: str) -> dt.datetime:
    from idf_transit.bundle import departure

    return departure(b.day, hhmm)


def native(scenario: str, lat: float, lon: float, hhmm: str, off: list[str]) -> np.ndarray:
    from idf_transit import bundle
    from idf_transit.raster import MAX_MINUTES, UNREACHED_BYTE

    b = bundle.load(scenario)
    b._use_gpu = lambda: False
    tt = b.travel_times(lat, lon, departure(b, hhmm), tuple(off))
    return np.where(np.isnan(tt), UNREACHED_BYTE, np.minimum(tt, MAX_MINUTES)).astype(np.uint8)


def compare(name: str, shown: np.ndarray, ref: np.ndarray) -> None:
    from idf_transit.census import load_grid

    diff = np.flatnonzero(shown != ref)
    print(f"{name}: {len(diff)} cells differ from the reference engine (of {len(ref)})")
    if len(diff):
        c = load_grid().geometry.iloc[diff[:10]].to_crs(2154).centroid.to_crs(4326)
        for k, p in zip(diff[:10], c):
            print(f"  cell {k} ({p.y:.5f}, {p.x:.5f}): browser {shown[k]}, reference {ref[k]}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hover", action="store_true", help="the last hover route too")
    ap.add_argument("--no-replay", action="store_true", help="only print what the browser reported")
    a = ap.parse_args()
    p = DIR / "last_click.json"
    if not p.exists():
        print(f"no click reported yet ({p}): click on the map served from 127.0.0.1")
        return 1
    c = json.loads(p.read_text())
    m = c.get("meta") or {}
    print(f"click {c['time']} at ({c['lat']}, {c['lon']}), cell {c.get('cell')}  [{c['url']}]")
    print(f"  network {c['scenario']}, departure {c['dep']} ({m.get('departure')}), modes off {c['off'] or 'none'}, "
          f"tab {c['tab']}, showing {c['mode']}" + (f" vs {m.get('ref')}" if m.get("baseline") else ""))
    print("  panel:\n    " + c["panel"].strip().replace("\n", "\n    "))
    print(f"  snapshot: {DIR / 'last_snapshot.png'}")
    if not a.no_replay:
        raw = np.fromfile(DIR / "last_minutes.bin", np.uint8)
        n = len(raw) // (2 if m.get("baseline") else 1)
        compare(c["scenario"], raw[:n], native(c["scenario"], c["lat"], c["lon"], c["dep"], c["off"]))
        if m.get("baseline"):
            compare(m["ref"], raw[n:], native(m["ref"], c["lat"], c["lon"], c["dep"], c["off"]))
    h = DIR / "last_hover.json"
    if a.hover and h.exists():
        from idf_transit import bundle

        v = json.loads(h.read_text())
        print(f"hover {v['time']}: cell {v['cell']} from ({v['origin']['lat']}, {v['origin']['lon']}), "
              f"{v['minutes']} min (compared: {v['base']})")
        print("  card:\n    " + v["card"].strip().replace("\n", "\n    "))
        print("  browser route:", json.dumps(v["route"], ensure_ascii=False))
        if not a.no_replay:
            b = bundle.load(v["scenario"])
            b._use_gpu = lambda: False
            r = b.route_to(v["origin"]["lat"], v["origin"]["lon"], departure(b, v["dep"]), v["cell"], tuple(v["off"]))
            print("  reference route:", json.dumps({k: r[k] for k in ("minutes", "departure", "walk_only", "legs")
                                                   if k in r}, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
