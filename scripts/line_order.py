"""How often the map swaps lines drawn side by side, against what their ends require (ticket #79).

For each pair of lines and each stretch they share (one within NEAR_M of the other, in the same direction, gaps up to
GAP pieces bridged), the drawn side of one from the other is read every 40 m, at several zooms: where the line's trace
passes, plus its offset in pixels (which weighs more zoomed out). The stretch is followed on both ways until the two
lines are NEAR_M apart, or one of them ends.

- swaps: how many times the side changes along it.
- needed: 1 if the lines come from one side and leave on the other, 0 if they leave on the side they came from or if
  one of them ends there (its side is free).

The stretches come from the lines' strokes before any drawing (linework's _one_stroke), so two versions of the drawing
are measured on the same ones. Also: how far the drawn traces are from those strokes, how much the offsets slide, the
largest step and the number of pieces.

    uv run python scripts/line_order.py [--scenario current gpe2031] [--list 20] [--json out.json] [--record]

--record writes results/line_order.json (the figures, and the stretches that swap more than needed).
"""

from __future__ import annotations

import argparse
import json

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from idf_transit import layers, linework, results, scenarios
from idf_transit.config import CRS_GRID, CRS_WGS84

ZOOMS = (10, 11.6, 13, 14.5, 16)
NEAR_M = 70.0  # a shared stretch: as close as the drawing puts lines side by side
ANGLE_DEG = 20.0
GAP = 12  # pieces of 40 m
MIN_PIECES = 3
OUT = 25  # pieces followed beyond the stretch, until the lines are NEAR_M apart
FAINT_PX = 0.5  # closer than this, neither side


def m_per_px(zoom: float) -> float:
    return 40075016.7 * np.cos(np.radians(48.86)) / (512 * 2**zoom)


def drawn_input(scenario: str) -> gpd.GeoDataFrame:
    """What the page's drawing starts from: layers.build_drawn, scenarios._map_lines."""
    cols = ["name", "mode", "color", "text_color", "geometry"]
    own = layers.load_line_shapes()[cols].to_crs(CRS_GRID)
    if scenario == "current":
        return linework.trim_to_stations(own, layers.load_stations().to_crs(CRS_GRID), lambda r: list(r.lines))
    raw = [f for f in scenarios._new_lines(scenario)["features"] if f["properties"]["kind"] == "line"]
    new = gpd.GeoDataFrame.from_features(raw, crs=CRS_WGS84).to_crs(CRS_GRID).assign(mode="gpe")[cols]
    return pd.concat([own, new], ignore_index=True)


def strokes(lines: gpd.GeoDataFrame):
    """The lines cut into pieces, each drawn once (as corridor_offsets starts): pieces, their line's number, ids."""
    lines = lines.reset_index(drop=True)
    no = lines.groupby(["name", "mode"], sort=False).ngroup().to_numpy()
    ids = lines.groupby(["name", "mode"], sort=False).first().index.tolist()
    geoms, line_of, part_of = [], [], []
    for i in range(len(ids)):
        parts = [p for g in lines.geometry[no == i] for p in getattr(g, "geoms", [g])]
        for part in sorted(parts, key=lambda q: -q.length):
            if part.length < 1:
                continue
            cuts = np.linspace(0, part.length, max(1, int(np.ceil(part.length / linework.PIECE_M))) + 1)
            for a, b in zip(cuts[:-1], cuts[1:]):
                seg = shapely.ops.substring(part, a, b)
                if seg.geom_type == "LineString" and seg.length > 0:
                    geoms.append(seg), line_of.append(i), part_of.append(id(part))
    keep, out = linework._one_stroke(np.array(geoms, dtype=object), np.array(line_of), np.array(part_of))
    return out[keep], np.array(line_of)[keep], ids


class Drawn:
    """One line as drawn: its rows (trace, offsets), and where it passes beside a point."""

    def __init__(self, rows: gpd.GeoDataFrame):
        self.g = rows.geometry.values
        self.tree = shapely.STRtree(self.g)
        self.o8, self.o13 = rows["o8"].to_numpy(), rows["o13"].to_numpy()

    def across(self, at: np.ndarray, u: np.ndarray, zooms) -> np.ndarray:
        """Metres to the right of the points ``at`` (looking along ``u``) where the line is drawn, per zoom."""
        pts = shapely.points(at)
        k = self.tree.nearest(pts)
        g = self.g[k]
        s = shapely.line_locate_point(g, pts)
        q = shapely.get_coordinates(shapely.line_interpolate_point(g, s))
        a = shapely.get_coordinates(shapely.line_interpolate_point(g, np.maximum(s - 5, 0)))
        b = shapely.get_coordinates(shapely.line_interpolate_point(g, np.minimum(s + 5, shapely.length(g))))
        t = (b - a) / np.maximum(np.hypot(*(b - a).T), 1e-9)[:, None]
        n = np.c_[t[:, 1], -t[:, 0]]  # right of the drawing direction
        cos = (t * u).sum(1)
        out = []
        for z in zooms:
            f = np.clip((z - 8) / 5, 0, 1)
            p = q + n * ((self.o8[k] + f * (self.o13[k] - self.o8[k])) * m_per_px(z))[:, None] - at
            mu = np.where(np.abs(cos) > 0.8, -(p * u).sum(1) / np.where(np.abs(cos) > 0.8, cos, 1), 0.0)
            p = p + t * np.clip(mu, -40, 40)[:, None]  # along the line to the point's own cross-section
            out.append(p[:, 0] * u[:, 1] - p[:, 1] * u[:, 0])
        return np.array(out)


def measure(lines: gpd.GeoDataFrame, drawn: gpd.GeoDataFrame, zooms=ZOOMS) -> tuple[pd.DataFrame, dict]:
    pieces, line_of, ids = strokes(lines)
    order = sorted(range(len(ids)), key=lambda i: (linework.MODE_ORDER.get(ids[i][1], 9), linework._natural(ids[i][0]), i))
    rank = np.empty(len(ids), int)
    rank[order] = np.arange(len(ids))
    mid = shapely.get_coordinates(shapely.line_interpolate_point(pieces, 0.5, normalized=True))
    d = shapely.get_coordinates(shapely.get_point(pieces, -1)) - shapely.get_coordinates(shapely.get_point(pieces, 0))
    u = d / np.maximum(np.hypot(*d.T), 1e-9)[:, None]
    of = {tuple(k): Drawn(g) for k, g in drawn.groupby(["name", "mode"])}
    # each line's strokes: their pieces, and which of their ends are the line's own (not a branch joining it)
    trees = {i: (shapely.STRtree(pieces[line_of == i]), np.flatnonzero(line_of == i)) for i in range(len(ids))}
    chains = linework._chains(pieces, line_of)
    chain_of = np.empty(len(pieces), int)
    for c, ch in enumerate(chains):
        chain_of[list(ch)] = c
    ends = {}  # line -> the points where it ends
    for ch in chains:
        for p, e in ((ch[0], 0), (ch[-1], -1)):
            pt = shapely.get_point(pieces[p], e)
            tree, on = trees[line_of[p]]
            other = on[tree.query(pt, predicate="dwithin", distance=1.0)]
            if not any(q != p and abs(q - p) > 1 for q in other):
                ends.setdefault(line_of[p], []).append(shapely.get_coordinates(pt)[0])

    def beside(idx, l):
        """The line l's nearest stroke piece from each piece of idx: metres to the right, distance, same direction."""
        tree, on = trees[l]
        at = shapely.points(mid[idx])
        q = on[tree.nearest(at)]
        v = shapely.get_coordinates(shapely.line_interpolate_point(pieces[q], shapely.line_locate_point(pieces[q], at))) - mid[idx]
        par = np.abs((u[q] * u[idx]).sum(1)) > np.cos(np.radians(ANGLE_DEG))
        e = np.array(ends.get(l, np.empty((0, 2)))).reshape(-1, 2)
        end = np.array([len(e) and np.hypot(*(e - (mid[i] + w)).T).min() < 25 for i, w in zip(idx, v)], bool)
        return v[:, 0] * u[idx, 1] - v[:, 1] * u[idx, 0], np.hypot(*v.T), par, end

    rows = []
    for ch in chains:
        idx = np.array(ch)
        a = line_of[idx[0]]
        qi, qj = shapely.STRtree(shapely.points(mid[idx])).query(pieces, predicate="dwithin", distance=NEAR_M)
        for l in sorted({line_of[i] for i in qi if rank[line_of[i]] > rank[a]}):
            r, dist, par, l_ends = beside(idx, l)
            on = np.flatnonzero((dist <= NEAR_M) & par)
            if not len(on):
                continue
            for run in np.split(on, np.flatnonzero(np.diff(on) > GAP) + 1):
                if len(run) < MIN_PIECES:
                    continue
                lo, hi = int(run[0]), int(run[-1])
                side = []
                for step in (-1, 1):  # on until the lines are apart, or one ends
                    k, free = (lo, False) if step < 0 else (hi, False)
                    for _ in range(OUT):
                        if l_ends[k]:
                            free = True
                            break
                        if dist[k] > NEAR_M:
                            break
                        if not 0 <= k + step < len(idx):
                            free = True
                            break
                        k += step
                    side.append(0 if free else np.sign(r[k]))
                    lo, hi = (k, hi) if step < 0 else (lo, k)
                rng = idx[lo:hi + 1]
                ya = of[ids[a]].across(mid[rng], u[rng], zooms)
                yb = of[ids[l]].across(mid[rng], u[rng], zooms)
                row = {"a": ids[a][0], "b": ids[l][0], "modes": f"{ids[a][1]}/{ids[l][1]}", "km": len(rng) * linework.PIECE_M / 1000,
                       "needed": int(side[0] * side[1] < 0)}
                for z, gap in zip(zooms, yb - ya):
                    s = np.sign(gap)[np.abs(gap) > FAINT_PX * m_per_px(z)]
                    at = rng[np.abs(gap) > FAINT_PX * m_per_px(z)]
                    flips = np.flatnonzero(np.diff(s) != 0)
                    row[f"z{z}"] = len(flips)
                    row[f"at{z}"] = [tuple(np.round(mid[at[f]]).astype(int).tolist()) for f in flips]
                c = shapely.get_coordinates(gpd.GeoSeries([shapely.Point(mid[rng[len(rng) // 2]])], crs=CRS_GRID).to_crs(CRS_WGS84).iloc[0])[0]
                row["lat"], row["lon"] = round(float(c[1]), 4), round(float(c[0]), 4)
                rows.append(row)
    t = pd.DataFrame(rows)
    # the traces: how far from the strokes, how much the offsets move
    far = []
    for i, k in enumerate(ids):
        g = of[tuple(k)].g
        pts = shapely.line_interpolate_point(g, 0.5, normalized=True)
        tree, on = trees[i]
        far.append(np.c_[shapely.distance(pts, pieces[on[tree.nearest(pts)]]), shapely.length(g)])
    far = np.vstack(far)
    same = (drawn["name"].to_numpy()[1:] == drawn["name"].to_numpy()[:-1]) & shapely.dwithin(
        shapely.get_point(drawn.geometry.values[:-1], -1), shapely.get_point(drawn.geometry.values[1:], 0), 0.01)
    step = np.abs(np.diff(drawn["o13"].to_numpy()))[same]
    info = {"pieces": len(drawn), "slides_px": round(float(step.sum()), 1), "largest_step_px": round(float(step.max()), 2),
            "off_trace_max_m": round(float(far[:, 0].max()), 1),
            "km_off_trace_over_12_m": round(float(far[far[:, 0] > 12, 1].sum() / 1000), 1),
            "km_off_trace_over_30_m": round(float(far[far[:, 0] > 30, 1].sum() / 1000), 1)}
    return t, info


def summary(t: pd.DataFrame, info: dict, zooms=ZOOMS) -> dict:
    out = {"shared_stretches": len(t), "needed": int(t["needed"].sum()), **info}
    for z in zooms:
        extra = (t[f"z{z}"] - t["needed"]).clip(lower=0)
        out[f"z{z}"] = {"swaps": int(t[f"z{z}"].sum()), "beyond_needed": int(extra.sum()), "stretches_beyond": int((extra > 0).sum())}
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--scenario", nargs="+", default=["current", "gpe2031"])
    ap.add_argument("--list", type=int, default=0, help="show this many stretches with the most swaps beyond what is needed")
    ap.add_argument("--json", help="write the figures and every stretch here")
    ap.add_argument("--record", action="store_true", help="write results/line_order.json")
    args = ap.parse_args()
    res, headline, tables = {}, {}, {}
    for sc in args.scenario:
        lines = drawn_input(sc)
        t, info = measure(lines, linework.corridor_offsets(lines, layers.MAP_LINE_WIDTHS))
        s = summary(t, info)
        print(sc, json.dumps({k: v for k, v in s.items() if not isinstance(v, dict)}))
        for z in ZOOMS:
            print(f"  zoom {z:>4}: {s[f'z{z}']}")
        beyond = sum((t[f"z{z}"] - t["needed"]).clip(lower=0) for z in ZOOMS)
        cols = ["a", "b", "modes", "km", "needed", *[f"z{z}" for z in ZOOMS], "lat", "lon"]
        tables[sc] = t.assign(beyond=beyond)[beyond > 0].sort_values("beyond", ascending=False)[cols]
        for k, v in s.items():
            headline |= {f"{sc} {k} {n}": x for n, x in v.items()} if isinstance(v, dict) else {f"{sc} {k}": v}
        if args.list:
            print(tables[sc].head(args.list).to_string(index=False))
        res[sc] = {"summary": s, "stretches": t.to_dict("records")}
    if args.record:
        print(results.record("line_order", headline, tables))
    if args.json:
        with open(args.json, "w") as f:
            json.dump(res, f, default=lambda x: x.item() if hasattr(x, "item") else str(x))


if __name__ == "__main__":
    main()
