"""Generated platforms (ticket #50): draw each metro and RER platform along the OSM track, measure the entrances
to it, and compare with the current access times and with OSM's mapped platforms.

    uv run python scripts/generated_platforms.py

Reads corrections/train_lengths.csv (line, length_m, source) and data/processed/station_access.json.
Writes results/platforms/generated.csv (one row per platform) and results/platforms/access.csv (one row per
entrance and platform: current time, new horizontal and vertical parts, distance to OSM's platform if mapped).
"""
from __future__ import annotations

import csv
import json
import math
from pathlib import Path

from idf_transit import station_platforms as sp
from idf_transit.config import PROCESSED
from idf_transit.depth import vertical_s

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "platforms"
FLIGHT_M, BRIDGE_M = sp.FLIGHT_M, sp.BRIDGE_M
DETOUR, SPEED = 1.2, 0.947  # IDFM's rule (scenarios._idfm_rule)
OSM_NEAR_M = 30.0  # an OSM platform this close to the generated one is taken as the same platform


def _lengths() -> dict[str, float]:
    with open(ROOT / "corrections" / "train_lengths.csv") as fh:
        return {r["line"]: float(r["length_m"]) for r in csv.DictReader(fh)}


def _osm_platforms():
    from shapely.geometry import LineString, Polygon

    out = []
    for p in sp.data()["platforms"]:
        pts = p["pts"]
        if len(pts) < 2:
            continue
        g = Polygon(pts) if p["area"] and len(pts) >= 4 else LineString(pts)
        out.append((p["id"], g if g.is_valid else g.buffer(0)))
    return out


def main() -> None:
    from shapely.geometry import LineString, Point
    import numpy as np
    import shapely
    from shapely.strtree import STRtree

    L = _lengths()
    st = json.load(open(PROCESSED / "station_access.json"))["stations"]
    T = sp.Tracks()
    osm = _osm_platforms()
    cos = math.cos(math.radians(48.85))

    def deg_m(lon, lat):  # local metres, for shapely distances
        return lon * sp.M_LAT * cos, lat * sp.M_LAT

    osm_m = [(i, shapely.transform(g, lambda a: np.column_stack(deg_m(a[:, 0], a[:, 1])))) for i, g in osm]
    tree = STRtree([g for _, g in osm_m])

    OUT.mkdir(parents=True, exist_ok=True)
    gen_rows, acc_rows = [], []
    for s in st:
        for p in s["platforms"]:
            if p["id"].startswith("GPE"):
                continue
            lines = [x for x in p["lines"] if x in L]
            if not lines:
                continue
            length = max(L[x] for x in lines)
            kind = "rail" if set(lines) & set("ABCDE") else "subway"
            g = T.platform(p["lon"], p["lat"], kind, length)
            line_m = LineString([deg_m(*xy) for xy in g["line"]]) if g else None
            match = None
            if line_m is not None:
                c = [(osm_m[i][1].distance(line_m), osm_m[i][0], osm_m[i][1]) for i in tree.query(line_m.buffer(OSM_NEAR_M))]
                c = [x for x in c if x[0] <= OSM_NEAR_M]
                match = min(c, key=lambda x: x[0]) if c else None
            tags = g["tags"] if g else []
            raised, sunk = sp.raised_share(tags)
            gen_rows.append({"station": s["slug"], "platform": p["id"], "lines": " ".join(lines), "length_m": length,
                             "snap_m": round(g["snap_m"], 1) if g else "", "short_m": round(g["short_m"], 1) if g else "",
                             "segments": len(tags), "raised": raised, "sunk": sunk,
                             "depth_m": p["depth"] if p["depth"] is not None else "",
                             "osm_platform": f"way/{match[1]}" if match else "",
                             "line": json.dumps([[round(x, 6), round(y, 6)] for x, y in g["line"]]) if g else ""})
            for e in s["entrances"]:
                t = e["to"].get(p["id"])
                if t is None:
                    continue
                pt = deg_m(e["lon"], e["lat"])
                old_d = sp.nearest_m(e["lon"], e["lat"], [(p["lon"], p["lat"])])
                new_d = line_m.distance(Point(pt)) if line_m is not None else old_d
                osm_d = match[2].distance(Point(pt)) if match else None
                v = t["v"] if p["depth"] is not None else vertical_s(BRIDGE_M if 2 * raised >= len(tags) > 0 else FLIGHT_M)
                acc_rows.append({"station": s["slug"], "entrance": e["id"], "code": e.get("code") or "",
                                 "entrance_name": e["name"], "platform": p["id"], "lines": " ".join(lines),
                                 "kind": e["kind"], "old_s": t["in"] if t["in"] is not None else round(DETOUR * old_d / SPEED + t["v"]),
                                 "old_m": round(old_d, 1), "new_m": round(new_d, 1),
                                 "osm_m": round(osm_d, 1) if osm_d is not None else "",
                                 "h_s": round(DETOUR * new_d / SPEED), "v_s": v,
                                 "new_s": round(DETOUR * new_d / SPEED) + v})
    for name, rows in (("generated.csv", gen_rows), ("access.csv", acc_rows)):
        with open(OUT / name, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    print(len(gen_rows), "platforms,", sum(1 for r in gen_rows if r["snap_m"] == ""), "without a track,",
          sum(1 for r in gen_rows if r["osm_platform"]), "matched to an OSM platform,", len(acc_rows), "access rows")


if __name__ == "__main__":
    main()
