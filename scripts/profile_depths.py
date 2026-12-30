"""Platform depths of the old line 11 (Châtelet to Porte des Lilas) from the line's 1935 profile.

    uv run python scripts/profile_depths.py

Fauconnier, "L'équipement de la ligne n° 11", Revue générale des chemins de fer, May 1935, Fig. 2 (PDF p. 6, URL in
results/depth/documents.csv). results/depth/profile_1935_line_11.csv holds what is read by eye on the scan, per station:
the rail's level ("Ordonnées du rail"), the street's levels around it ("Ordonnées du terrain") as metres from the
station's middle:level, west to east, the distances scaled from the figure, and the printed slope that leads to the
rail's level, checked here. Second check: the tallest escalator at the station (the article's table, PDF p. 18) rises less than the depth.

A platform's depth is the street's level - the rail's - RAIL_M (the platform above the rail, assumed). The street slopes along
some stations: its level is taken where IDFM's entrances to line 11 stand (each held to the platform's length), the median of them.
Prints the depths, both ends of the platform, and writes the line 11 rows of results/depth/estimates.csv.
"""

from __future__ import annotations

import csv
import json
import math
import re

import numpy as np

from idf_transit.config import PROCESSED, ROOT
from idf_transit.depth import key

TABLES = ROOT / "results" / "depth"
READ = TABLES / "profile_1935_line_11.csv"
RAIL_M = 1.0  # the platform above the rail, as on the viaducts (depth.VIADUCT_M)
HALF_M = 37.5  # half a platform
SOURCE = ("Fauconnier, L'équipement de la ligne n° 11, Revue générale des chemins de fer, May 1935, Fig. 2 (profil en long, "
          "PDF p. 6), read in results/depth/profile_1935_line_11.csv")


def readings() -> list[dict]:
    """The table's rows, each rail level checked against its printed slope."""
    rows = []
    with open(READ, encoding="utf-8") as h:
        for r in csv.DictReader(h):
            a, sign, length, slope = re.match(r"([\d.]+) ([+-]) ([\d.]+) x ([\d.]+)‰", r["checks"]).groups()
            rail = float(a) + (1 if sign == "+" else -1) * float(length) * float(slope) / 1000
            if abs(rail - float(r["rail_m"])) > 0.011:
                raise ValueError(f"{r['station']}: {rail:.2f} by the slope, {r['rail_m']} read")
            row = {"station": r["station"], "rail": float(r["rail_m"]),
                   "marks": [tuple(map(float, x.split(":"))) for x in r["marks"].split()]}
            if r["escalator_m"] and float(r["escalator_m"]) >= max(depth(row, -HALF_M), depth(row, HALF_M)):
                raise ValueError(f"{r['station']}: an escalator of {r['escalator_m']} m is taller than the depth")
            rows.append(row)
    return rows


def depth(row: dict, x: float) -> float:
    """The platform's depth under the street x metres east of the station's middle, x held to the platform."""
    xs, zs = zip(*row["marks"])
    return float(np.interp(max(-HALF_M, min(HALF_M, x)), xs, zs)) - row["rail"] - RAIL_M


def entrances(names: list[str]) -> dict[str, list[tuple[float, str]]]:
    """station -> [(metres east along the line from the middle of its line 11 platforms, entrance number)]."""
    d = json.loads((PROCESSED / "station_access.json").read_text())["stations"]
    at = {key(p["name"]): s for s in (d if isinstance(d, list) else d.values()) for p in s["platforms"] if "11" in p["lines"]}
    lon_m = 111_320 * math.cos(math.radians(48.87))

    def xy(lon, lat):
        return np.array([lon * lon_m, lat * 111_320])
    plats = {n: [p for p in at[key(n)]["platforms"] if "11" in p["lines"] and p.get("gen")] for n in names}
    mid = {n: np.mean([(xy(*p["gen"][0]) + xy(*p["gen"][-1])) / 2 for p in ps], axis=0) for n, ps in plats.items()}
    out = {}
    for i, n in enumerate(names):
        g = plats[n][0]["gen"]
        u = xy(*g[-1]) - xy(*g[0])
        u /= np.hypot(*u)
        if np.dot(u, mid[names[min(i + 1, len(names) - 1)]] - mid[names[max(i - 1, 0)]]) < 0:  # towards Les Lilas
            u = -u
        ids = {p["id"] for p in plats[n]}
        out[n] = [(float(np.dot(xy(e["lon"], e["lat"]) - mid[n], u)), e["code"]) for e in at[key(n)]["entrances"]
                  if ids & e["to"].keys()]
    return out


def main():
    rows = readings()
    doors = entrances([r["station"] for r in rows])
    path = TABLES / "estimates.csv"
    raw = path.read_text(encoding="utf-8")
    with open(path, encoding="utf-8", newline="") as h:
        table = list(csv.DictReader(h))
    fields = list(table[0])
    before = {r["station"]: r["depth_m"] for r in table if r["line"] == "11"}
    new = []
    for r in rows:
        ends = [depth(r, x) for x in (-HALF_M, 0, HALF_M)]
        d = round(float(np.median([depth(r, x) for x, _ in doors[r["station"]]])), 1)
        print(f"{r['station']:16s} {d:5.1f} m (was {before.get(r['station'], '-')})  west {ends[0]:.1f}, middle {ends[1]:.1f}, "
              f"east {ends[2]:.1f}  entrances at {sorted(round(x) for x, _ in doors[r['station']])}")
        rail = f"{d + RAIL_M:.1f}".replace(".", ",")
        new.append({"line": "11", "station": r["station"], "depth_m": d,
                    "method": f"street - rail {r['rail']:.2f} m - {RAIL_M:g} m from the rail to the platform",
                    "inputs": SOURCE, "status": "scripts/profile_depths.py, from figures read by eye on the scan",
                    "assumptions": "the street where IDFM's entrances to line 11 stand (their median), the platform 1 m above the rail",
                    "shown": f"quai à environ {str(d).replace('.', ',')} m sous la rue, d'après le profil en long de la ligne "
                             f"publié en 1935 (rail à {rail} m, quai 1 m plus haut)"})
    names = {r["station"] for r in rows}
    keep = [r for r in table if not (r["line"] == "11" and r["station"] in names)]
    with open(path, "w", encoding="utf-8", newline="") as h:
        w = csv.DictWriter(h, fields, lineterminator="\r\n" if "\r\n" in raw else "\n")
        w.writeheader()
        w.writerows(keep + new)


if __name__ == "__main__":
    main()
