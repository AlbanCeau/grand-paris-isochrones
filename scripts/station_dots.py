"""How many of the map's station dots are drawn on a line that doesn't stop there.

Lines sharing a corridor are drawn side by side, offset in pixels. This reads what the page draws (the lines and the
stations of its data, as GeoJSON, with their offsets) and, at several zooms, measures in pixels how far each dot's
centre is from the middle of each line drawn near it. Counted:

- nearer to another line: a line that doesn't stop there is nearer than any that does, by more than MARGIN_PX.
- off its lines: more than OFF_PX from the edge of the nearest line that stops there.

    uv run python scripts/station_dots.py [--scenario current gpe2027 gpe2029 gpe2031] [--list 10] [--record]

--record writes results/station_dots.json.
"""

from __future__ import annotations

import argparse
import math

import numpy as np
import shapely

from idf_transit import layers, rer_e, results, scenarios, webmap

ZOOMS = (10, 11.6, 13, 14.5, 16)
MARGIN_PX, OFF_PX = 0.25, 1.0
NEAR_PX = 60.0  # lines farther than this from a dot are left out


def world(coords) -> np.ndarray:
    """lon/lat -> Web Mercator in [0, 1], y down, as the map's pixels (512 x 2^zoom of them)."""
    c = np.asarray(coords, float).reshape(-1, 2)
    s = np.sin(np.radians(c[:, 1]))
    return np.c_[c[:, 0] / 360 + 0.5, 0.5 - 0.25 * np.log((1 + s) / (1 - s)) / math.pi]


def at_zoom(v8, v13, zoom: float):
    """A width or an offset at a zoom, from its values at 8 and 13 (20-map.js: z, LINE_OFFSET)."""
    return v8 + min(max((zoom - 8) / 5, 0), 1) * (v13 - v8)


class Drawn:
    """The lines of the page's data (features), segment by segment."""

    def __init__(self, lines: list[dict]):
        a, b, o, w, names = [], [], [], [], []
        for f in lines:
            p, g = f["properties"], f["geometry"]
            for part in [g["coordinates"]] if g["type"] == "LineString" else g["coordinates"]:
                c = world(part)
                k = np.any(np.diff(c, axis=0) != 0, axis=1)
                a.append(c[:-1][k])
                b.append(c[1:][k])
                o += [(p["o8"], p["o13"])] * int(k.sum())
                w += [layers.MAP_LINE_WIDTHS["gpe" if p.get("gpe") else p["mode"]]] * int(k.sum())
                names += [p["name"]] * int(k.sum())
        self.a, self.b, self.names = np.vstack(a), np.vstack(b), np.array(names)
        self.o, self.w = np.array(o, float), np.array(w, float)
        self.tree = shapely.STRtree(shapely.linestrings(np.stack([self.a, self.b], 1)))

    def around(self, station: dict, zoom: float) -> dict[str, tuple[float, float]]:
        """Each line within NEAR_PX of the station's dot: px to its middle, to its edge (0 on it)."""
        p, k = station["properties"], 512 * 2**zoom
        dot = world(station["geometry"]["coordinates"])[0] * k
        if p.get("o13"):
            dot = dot + at_zoom(np.array(p["o8"], float), np.array(p["o13"], float), zoom)
        i = self.tree.query(shapely.box(*(dot - NEAR_PX) / k, *(dot + NEAR_PX) / k))
        d = (self.b[i] - self.a[i]) * k
        long = np.hypot(*d.T)
        u = d / long[:, None]
        a = self.a[i] * k + at_zoom(*self.o[i].T, zoom)[:, None] * np.c_[-u[:, 1], u[:, 0]]  # line-offset: to the right
        x = np.clip(((dot - a) * u).sum(1), 0, long)
        far = np.hypot(*(a + u * x[:, None] - dot).T)
        out: dict = {}
        for n, m, w in zip(self.names[i].tolist(), far.tolist(), at_zoom(*self.w[i].T, zoom).tolist()):
            out[n] = min(out.get(n, (np.inf, np.inf)), (m, max(0.0, m - w / 2)))
        return out


def measure(lines: list[dict], stations: list[dict], zooms=ZOOMS, more: dict[str, list[str]] | None = None) -> dict:
    """zoom -> the dots nearer to another line, and those off their lines: (name, its lines, px, the other line). ``more``:
    lines that also stop at the stations of a name (the RER E's in the future networks, not in the stations' list)."""
    drawn, out = Drawn(lines), {}
    for z in zooms:
        nearer, off = [], []
        for f in stations:
            p = f["properties"]
            own = {*p["lines"].split(" · "), *(more or {}).get(p["name"], [])}
            around = drawn.around(f, z)
            mine = min((v for n, v in around.items() if n in own), default=(np.inf, np.inf))
            other = min(((v[0], n) for n, v in around.items() if n not in own), default=(np.inf, ""))
            if other[0] < mine[0] - MARGIN_PX:
                nearer.append((p["name"], p["lines"], round(mine[0], 1), other[1]))
            if mine[1] > OFF_PX:
                off.append((p["name"], p["lines"], round(mine[1], 1), ""))
        out[z] = {"nearer": nearer, "off": off}
    return out


def page_data(scenario: str, page: dict) -> tuple[list[dict], list[dict], dict]:
    """What the page draws on a network, from its data (webmap.build_payload) as 80-tabs.js showScenarioLines does: lines,
    stations, and the lines that also stop at some."""
    fs = scenarios.map_lines(scenario)["features"]
    kind = {k: [f for f in fs if f["properties"]["kind"] == k] for k in ("line", "stop", "station")}
    lines, stations = kind["line"] or page["lines"]["features"], (kind["stop"] or page["stations"]["features"]) + kind["station"]
    if not scenarios.has_rer_e(scenario):
        return lines, stations, {}
    return lines, stations, {n: ["E"] for stops in rer_e.plan(scenarios.rer_e_timetable(scenario)).stops for n in stops}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--scenario", nargs="+", default=["current", "gpe2027", "gpe2029", "gpe2031"])
    ap.add_argument("--list", type=int, default=0, help="show this many of each at each zoom")
    ap.add_argument("--record", action="store_true", help="write results/station_dots.json")
    args = ap.parse_args()
    page, headline = webmap.build_payload(live=True), {}
    for sc in args.scenario:
        lines, stations, more = page_data(sc, page)
        print(f"{sc}: {len(stations)} dots")
        headline[f"{sc} dots"] = len(stations)
        for z, r in measure(lines, stations, more=more).items():
            print(f"  zoom {z:>4}: nearer to another line {len(r['nearer'])}, off their lines {len(r['off'])}")
            headline |= {f"{sc} z{z} nearer to another line": len(r["nearer"]), f"{sc} z{z} off its lines": len(r["off"])}
            for k in ("nearer", "off"):
                for x in sorted(r[k], key=lambda x: -x[2])[:args.list]:
                    print("     ", k, *x)
    if args.record:
        print(results.record("station_dots", headline))


if __name__ == "__main__":
    main()
