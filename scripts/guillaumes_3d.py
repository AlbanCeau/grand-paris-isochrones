"""Platform depths read from Albert Guillaumes' 3D station models (results/depth/README.md).

    uv run python scripts/guillaumes_3d.py

Albert Guillaumes publishes glTF models of 12 Paris station complexes (17 stations: the Opéra - Auber model covers
six), extruded in Blender from his plans, in metres, without the vertical exaggeration of his PNG drawings. Each is
downloaded once (data/raw/depth_docs/guillaumes/3d/, listed in the site's dades.js, "3d" field). "© Albert
Guillaumes", no licence: read for facts (heights), credited, never republished.

Per model:
- Tracks: the long coloured strips (TRACK_M or more), each matched to the nearest official line colour (GTFS
  route_color, sRGB) among the metro and RER lines serving the station (GTFS stops within NEAR_M), within MAX_DIST.
  The model's colours are linear (glTF): converted to sRGB first.
- Platform level: the rail strip's height + PLATFORM_ABOVE_RAIL_M (platforms stand about 1 m above the rails).
- The street level is NOT reliably in the models: in an exploded view the entrances are drawn rising to their labels,
  so their tops vary (Châtelet: 3, 2, 1, -1) and the halls below gather more pieces than the street. Only the height
  differences between the lines of one complex are used. Strips within SURFACE_M of the entrances' highest top are
  surface pieces in a line's colour, not tracks: dropped.
- Anchor, per model: a line whose depth a document states (results/depth/rer_values.csv, wiki_values.csv), else the
  shallowest metro line of the model at its flights x M_PER_FLIGHT (results/depth/line_<n>.csv). Each other line's depth =
  the anchor's depth + the difference of their rail heights.
Writes results/depth/guillaumes_3d.csv: rail heights, the anchor, the depths, and the flight-count depth beside it.
"""

from __future__ import annotations

import collections
import json
from pathlib import Path

import numpy as np
import pandas as pd

from idf_transit.config import RAW, ROOT
from idf_transit.network import read_gtfs

G3D = RAW / "depth_docs" / "guillaumes" / "3d"
TRACK_M = 60.0
NEAR_M = 400.0
MAX_DIST = 60.0  # RGB distance to the line's colour
PLATFORM_ABOVE_RAIL_M = 1.0
SURFACE_M = 3.0
NOT_TRACKS = {  # (model, line) colour matches that are not tracks, with the reason
    ("auber", "9"): "strips at +6.5, at the entrances' level (most stairs end at 7.0): surface pieces in a line 9-like colour",
}
from idf_transit.depth import M_PER_FLIGHT  # one value for every flight count (depth.py)
BEIGE = np.array([242, 225, 213])  # stairs


def _srgb(c):
    return np.array([12.92 * x if x <= 0.0031308 else 1.055 * x ** (1 / 2.4) - 0.055 for x in c[:3]]) * 255


def pieces(path: Path) -> list[dict]:
    """Every mesh primitive: height range (node translation + the mesh's own bounds), length, colour (sRGB)."""
    g = json.loads(path.read_text())
    out = []
    for n in g["nodes"]:
        if "mesh" not in n:
            continue
        t, sc = n.get("translation", [0, 0, 0]), n.get("scale", [1, 1, 1])
        for pr in g["meshes"][n["mesh"]]["primitives"]:
            a = g["accessors"][pr["attributes"]["POSITION"]]
            m = pr.get("material")
            c = g["materials"][m].get("pbrMetallicRoughness", {}).get("baseColorFactor") if m is not None else None
            out.append(dict(ymin=t[1] + a["min"][1] * sc[1], ymax=t[1] + a["max"][1] * sc[1],
                            length=max((a["max"][0] - a["min"][0]) * sc[0], (a["max"][2] - a["min"][2]) * sc[2]),
                            colour=_srgb(c) if c else None))
    return out


def stairs_top(ps: list[dict]) -> float:
    return max(p["ymax"] for p in ps if p["colour"] is not None and np.linalg.norm(p["colour"] - BEIGE) < 15)


def _key(x: str) -> str:
    import re
    import unicodedata

    x = re.sub(r"[\W_]+", " ", x)
    return unicodedata.normalize("NFKD", x).encode("ascii", "ignore").decode().lower().strip()


def known_depths() -> dict[tuple[str, str], tuple[float, str]]:
    """(line, station key) -> (depth, source) from the documents' tables."""
    out = {}
    r = pd.read_csv(ROOT / "results" / "depth" / "rer_values.csv", dtype=str)
    for x in r.itertuples():
        for l in x.lines.split("/"):
            out[(l, _key(x.station))] = (float(x.depth_m), f"{x.doc} {x.locator}")
    w = pd.read_csv(ROOT / "results" / "depth" / "wiki_values.csv", dtype=str)
    for x in w[~w.attribution.str.endswith("review")].itertuples():
        out.setdefault((x.line, _key(x.station)), (float(x.depth_m), f"wikipedia {x.revision}"))
    return out


def flights(line: str, names: list[str]) -> float | None:
    f = ROOT / "results" / "depth" / f"line_{line}.csv"
    if not f.exists():
        return None
    t = pd.read_csv(f, dtype=str)
    keys = [_key(n) for n in names]
    for r in t.itertuples():
        if _key(r.station) in keys and str(r.flights_best) not in ("", "nan") and r.direction == "down":
            return float(r.flights_best)
    return None


def line_colours() -> dict[str, np.ndarray]:
    r = read_gtfs("routes.txt")
    r = r[r.route_type.isin(["1", "2"]) & r.route_short_name.isin(
        [str(i) for i in range(1, 15)] + ["3B", "7B", "A", "B", "C", "D", "E"])]
    return {row.route_short_name: np.array([int(row.route_color[i:i + 2], 16) for i in (0, 2, 4)])
            for row in r.drop_duplicates("route_short_name").itertuples()}


def lines_near(lat: float, lon: float) -> set[str]:
    """Metro and RER lines with a stop within NEAR_M (one pass over the GTFS is too slow: the stations' file)."""
    s = pd.read_parquet(ROOT / "data" / "processed" / "transit_stations.parquet")
    import shapely

    pts = shapely.from_wkb(s.geometry)
    x, y = shapely.get_x(pts), shapely.get_y(pts)
    k = np.cos(np.radians(lat))
    d = 111_195 * np.hypot((x - lon) * k, y - lat)
    out = set()
    for ls in s.lines[d < NEAR_M]:
        out |= {str(v).replace("RER ", "") for v in ls}
    return out


def main():
    idx = (G3D.parent / "dades.js").read_text()
    feats = [f["properties"] for f in json.loads(idx[idx.index("{"):idx.rindex("}") + 1])["features"]]
    models = collections.defaultdict(list)
    for f in feats:
        if f["carpeta"] == "paris" and f.get("3d"):
            models[f["3d"]].append(f)
    colours = line_colours()
    known = known_depths()
    rows = []
    for model, fs in sorted(models.items()):
        ps = pieces(G3D / f"{model}.gltf")
        surface = stairs_top(ps) - SURFACE_M
        names = [n for f in fs for n in f["estació"].split(" / ")]
        lat, lon = np.mean([f["y"] for f in fs]), np.mean([f["x"] for f in fs])
        serving = lines_near(lat, lon) & set(colours)
        found = collections.defaultdict(list)
        for p in ps:
            if p["colour"] is None or p["length"] < TRACK_M or p["ymax"] > surface:
                continue
            d = {l: float(np.linalg.norm(p["colour"] - colours[l])) for l in serving}
            if d:
                l = min(d, key=d.get)
                if d[l] <= MAX_DIST:
                    found[l].append((p["ymin"] + p["ymax"]) / 2)
        rails = {l: float(np.median(ys)) for l, ys in found.items() if (model, l) not in NOT_TRACKS}
        # anchor: a documented depth, else the shallowest metro line by its flights
        anchor = None
        for l in rails:
            for n in names:
                if (l, _key(n)) in known:
                    anchor = (l, *known[(l, _key(n))])
        if anchor is None:
            metro = sorted((l for l in rails if l[0].isdigit() and flights(l, names)), key=lambda l: -rails[l])
            if metro:
                anchor = (metro[0], M_PER_FLIGHT * flights(metro[0], names), f"line {metro[0]} flights x {M_PER_FLIGHT:g} m")
        for l, rail in sorted(rails.items()):
            fl = flights(l, names)
            rows.append(dict(model=model, stations=" / ".join(names), line=l, rail_y=round(rail, 2),
                             n_strips=len(found[l]), anchor=f"{anchor[0]}: {anchor[2]}" if anchor else "",
                             depth_m=round(anchor[1] + rails[anchor[0]] - rail, 1) if anchor else None,
                             flights=fl, flights_depth_m=M_PER_FLIGHT * fl if fl else None))
    t = pd.DataFrame(rows)
    t.to_csv(ROOT / "results" / "depth" / "guillaumes_3d.csv", index=False)
    print(t.drop(columns="stations").to_string(index=False))


if __name__ == "__main__":
    main()
