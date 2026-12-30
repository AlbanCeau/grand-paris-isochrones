"""Map: going-out venues per inhabitant per 200 m tile, with the one-hour city and the
lines 5 and 10 minutes outside it. Same rendering as the interactive map (MapLibre,
CARTO light basemap, commune and département boundaries, same zoom limits).

    uv run python scripts/venue_map.py [--scenario current] [--open]

Venues: scripts/venues.py's going-out set (OpenStreetMap: bars, pubs, nightclubs,
theatres, cinemas, arts centres, music venues, museums; Sirene: drinking places 56.30Z,
performance venues 90.04Z, cinemas 59.14Z, museums 91.02Z; no restaurants). A tile is
coloured by venues per 1,000 residents when it has at least MIN_RES residents; tiles with
venues and fewer residents get their own colour; tiles with residents and no venue are
grey. Optional 1 km smoothing: venues within 1 km / residents within 1 km.
Lines: the one-hour city (outputs/onehour[/<scenario>]/cells.csv: members and empty
neighbours), and the cells at most 5 and 10 minutes short of it (near misses).

Writes outputs/venues/venue_map.html (self-contained; only the basemap tiles are fetched).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys

import numpy as np
import pandas as pd
import pyproj
import shapely

from idf_transit import layers, runs, scenarios
from idf_transit.census import grid_index, load_communes, load_grid
from idf_transit.config import CRS_GRID, CRS_WGS84, OUTPUTS
from idf_transit.venues import counts
from idf_transit.webmap import _geojson, _inline_json, _vendor

MIN_RES = 100
MIN_PART_M2 = 200_000  # 5 / 10 min lines: parts and holes under 0.2 km² (5 tiles) dropped
SMOOTH_M = 1000
BREAKS = [1, 2, 3, 5, 10]  # ~ quartiles and the 90th percentile of tiles with venues (Sirene: 1.6 / 3.0 / 5.4 / 8.3)


def outline(g, mask, min_area: float = 0.0) -> dict:
    """GeoJSON (WGS84) of the outline of a set of 200 m cells; parts and holes smaller
    than ``min_area`` (m²) dropped."""
    b = g.geometry.bounds[mask]
    boxes = shapely.box(b.minx.to_numpy(), b.miny.to_numpy(), b.maxx.to_numpy(), b.maxy.to_numpy())
    u = shapely.unary_union(boxes)
    if min_area:
        parts = [p for p in getattr(u, "geoms", [u]) if p.area >= min_area]
        parts = [shapely.Polygon(p.exterior, [r for r in p.interiors if shapely.Polygon(r).area >= min_area])
                 for p in parts]
        u = shapely.MultiPolygon(parts)
    import geopandas as gpd

    s = gpd.GeoSeries([shapely.boundary(u)], crs=CRS_GRID).to_crs(CRS_WGS84)
    return json.loads(s.to_json())


COMMON = (55, 60, 65)  # contours: half of the region's residents reach the tile within these minutes


def p50_list(keep) -> list:
    f = OUTPUTS / "common_reach" / "current.npz"
    if not f.exists():
        return [None] * len(keep)
    p = np.load(f)["p50_min"][keep]
    return [None if np.isnan(x) else int(x) for x in p]


def common_lines(g) -> dict:
    """Outlines of the tiles that half of the region's residents reach within each COMMON
    time (scripts/common_reach.py), if computed."""
    f = OUTPUTS / "common_reach" / "current.npz"
    if not f.exists():
        return {}
    p50 = np.load(f)["p50_min"]
    return {str(t): outline(g, np.nan_to_num(p50, nan=999) <= t, MIN_PART_M2) for t in COMMON}


def smooth(g, values: dict[str, np.ndarray], radius: float) -> dict[str, np.ndarray]:
    """Sum of each array over the cells whose centres are within ``radius``."""
    ix, iy, _, _ = grid_index()
    r = int(radius // 200)
    offs = [(dx, dy) for dx in range(-r, r + 1) for dy in range(-r, r + 1) if (dx * dx + dy * dy) * 40000 <= radius ** 2]
    out = {}
    for k, v in values.items():
        img = np.zeros((iy.max() + 1 + 2 * r, ix.max() + 1 + 2 * r))
        img[iy + r, ix + r] = v
        acc = np.zeros(len(v))
        for dx, dy in offs:
            acc += img[iy + r + dy, ix + r + dx]
        out[k] = acc
    return out


PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Going-out venues per inhabitant and the one-hour city</title>
<style>/*__MAPLIBRE_CSS__*/</style>
<style>
:root { --surface:#fff; --bg:#f3f2ee; --text:#1f1f1f; --muted:#6b6b6b; --line:#e2e1dc;
  font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; }
html,body { margin:0; height:100%; color:var(--text); }
#map { position:absolute; inset:0; background:var(--bg); }
.panel { position:absolute; top:12px; left:12px; width:300px; max-height:calc(100% - 24px); overflow:auto;
  background:var(--surface); border-radius:10px; box-shadow:0 1px 3px rgba(0,0,0,.12),0 4px 16px rgba(0,0,0,.08);
  padding:14px 16px; font-size:13px; box-sizing:border-box; }
h1 { font-size:15px; margin:0 0 4px; } .sub { color:var(--muted); font-size:12px; margin-bottom:10px; line-height:1.4; }
h2 { font-size:11px; text-transform:uppercase; letter-spacing:.06em; color:var(--muted); margin:14px 0 6px; font-weight:600; }
.row { display:flex; align-items:center; justify-content:space-between; gap:8px; margin:4px 0; }
select { font:inherit; padding:2px 4px; }
.key { display:flex; align-items:center; gap:8px; padding:2px 0; } .key i { width:14px; height:14px; border-radius:3px; flex:none; }
.key .ln { width:22px; height:0; border-top:2.5px solid #111; flex:none; }
table { border-collapse:collapse; width:100%; font-variant-numeric:tabular-nums; font-size:12px; }
td, th { padding:2px 0; text-align:right; } td:first-child, th:first-child { text-align:left; } th { color:var(--muted); font-weight:500; }
.note { color:var(--muted); font-size:11.5px; line-height:1.4; margin-top:8px; }
#info { position:absolute; display:none; pointer-events:none; background:#fff; border-radius:6px; padding:7px 9px;
  box-shadow:0 2px 8px rgba(0,0,0,.18); font-size:12px; font-variant-numeric:tabular-nums; }
#info .k { color:var(--muted); padding-right:8px; }
</style></head><body>
<div id="map"></div>
<div class="panel">
  <h1>Going-out venues per inhabitant</h1>
  <div class="sub">Bars, clubs, theatres, concert and performance venues, cinemas, arts centres, museums
  (restaurants excluded), per 200 m tile, and the current network's one-hour city.</div>
  <div class="row"><span>Source</span><select id="src"><option value="sirene">Sirene establishments</option>
    <option value="osm">OpenStreetMap venues</option><option value="both">Both (sum)</option></select></div>
  <div class="row"><span>Measure</span><select id="measure"><option value="tile">Per tile</option>
    <option value="smooth">1 km neighbourhood</option></select></div>
  <h2>Venues per 1,000 residents</h2>
  <div id="keys"></div>
  <h2>Lines</h2>
  <div class="row"><span>Show</span><select id="lines"><option value="city">One-hour city</option>
    <option value="common">Common reach</option><option value="both">Both</option></select></div>
  <div id="city-keys">
  <div class="key"><span class="ln"></span>One-hour city (all pairs &lt; 60 min both ways)</div>
  <div class="key"><span class="ln" style="border-top:2px dashed #3a3a3a"></span>5 min outside it</div>
  <div class="key"><span class="ln" style="border-top:2px dotted #6b6b6b"></span>10 min outside it</div></div>
  <div id="common-keys" style="display:none">
  <div class="key"><span class="ln" style="border-top-color:#1d4e89"></span>Half the region's residents reach it within 55 min</div>
  <div class="key"><span class="ln" style="border-top:2px dashed #1d4e89"></span>… within 60 min</div>
  <div class="key"><span class="ln" style="border-top:2px dotted #1d4e89"></span>… within 65 min</div></div>
  <div class="note" style="margin-top:2px">Dashed and dotted lines: patches under 0.2 km² left out. Common reach:
    for each tile, the time within which half of Île-de-France's residents can reach it by transit
    (median over 08:00–09:00).</div>
  <label style="display:flex;gap:6px;margin-top:6px"><input type="checkbox" id="rail"> Rail lines</label>
  <h2>Inside vs outside</h2>
  <table id="stats"></table>
  <div class="note" id="method"></div>
</div>
<div id="info"></div>
<script>/*__MAPLIBRE_JS__*/</script>
<script>
const D = /*__DATA__*/null;
const COLORS = ["#fde0dd","#fcc5c0","#fa9fb5","#f768a1","#dd3497","#ae017e","#7a0177"];
const BREAKS = D.breaks;  // venues per 1,000 residents: colour 1 below BREAKS[0], colour 6 at BREAKS[4] or more
const z = (a, b) => ["interpolate", ["linear"], ["zoom"], 8, a, 13, b];
const LINE_WIDTH = { rer: [2, 5], transilien: [1.4, 3.6], metro: [1, 3.6], tram: [0.8, 2.6] };  // as templates/map.html
const FEW = "#5ab4ac", NONE = "#d9d9d9";
const map = new maplibregl.Map({
  container: "map", bounds: [[1.42, 48.10], [3.58, 49.25]],
  fitBoundsOptions: { padding: { top: 20, bottom: 20, left: 330, right: 20 } },
  attributionControl: false, minZoom: 7.9, maxZoom: 12.5,
  bearing: 0, pitch: 0, maxPitch: 0, dragRotate: false, pitchWithRotate: false, touchPitch: false,
  // as the interactive map: plain background (its online basemap is off by default)
  style: { version: 8, sources: {}, layers: [{ id: "bg", type: "background", paint: { "background-color": "#f3f2ee" } }] },
});
map.touchZoomRotate.disableRotation();
map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
map.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "bottom-right");
const n = D.cells.length;
const KEYS = Object.keys(D.cls);  // "<source>_<measure>": class per tile, computed in Python
function features() {
  const f = [];
  for (let k = 0; k < n; k++) {
    const c = D.corners.slice(8 * k, 8 * k + 8), props = {};
    for (const key of KEYS) props[key] = D.cls[key][k];
    f.push({ type: "Feature", id: k, properties: props, geometry: { type: "Polygon",
      coordinates: [[[c[0], c[1]], [c[2], c[3]], [c[4], c[5]], [c[6], c[7]], [c[0], c[1]]]] } });
  }
  return { type: "FeatureCollection", features: f };
}
const src = () => document.getElementById("src").value, measure = () => document.getElementById("measure").value;
function venuesOf(k, s, sm) {
  const pick = a => sm ? D.smooth[a][k] : D[a][k];
  return s === "both" ? pick("osm") + pick("sirene") : pick(s);
}
// classes: 0 residents, no venue; 1..6 colours; 7 venues, few residents; 8 nothing
const fillFor = key => ["match", ["get", key], 0, NONE, 1, COLORS[0], 2, COLORS[1], 3, COLORS[2], 4, COLORS[3],
                        5, COLORS[4], 6, COLORS[5], 7, FEW, "rgba(0,0,0,0)"];
const opacityFor = key => ["match", ["get", key], 0, 0.45, 8, 0, 0.85];
function paint() {
  const key = `${src()}_${measure()}`;
  if (map.getLayer("cells")) {
    map.setPaintProperty("cells", "fill-color", fillFor(key));
    map.setPaintProperty("cells", "fill-opacity", opacityFor(key));
  }
  const sm = measure() === "smooth";
  document.getElementById("keys").innerHTML =
    COLORS.slice(0, BREAKS.length + 1).map((col, i) => `<div class="key"><i style="background:${col}"></i>` +
      (i === 0 ? `under ${BREAKS[0]}` : i < BREAKS.length ? `${BREAKS[i - 1]}–${BREAKS[i]}` : `${BREAKS[i - 1]} or more`) +
      `</div>`).join("") +
    `<div class="key"><i style="background:${FEW}"></i>Venues, under ${D.min_res} residents${sm ? " within 1 km" : ""}</div>` +
    `<div class="key"><i style="background:${NONE}"></i>Residents, no venue</div>`;
  const S = D.stats[src()];
  const row = (label, a) => `<tr><td>${label}</td><td>${a[0].toFixed(1)}</td><td>${a[1].toFixed(1)}</td><td>×${(a[0] / a[1]).toFixed(1)}</td></tr>`;
  document.getElementById("stats").innerHTML = `<tr><th>Venues per 10k residents</th><th>in</th><th>out</th><th></th></tr>` +
    row("Île-de-France", S.region) + row("Petite couronne", S.pc) +
    `<tr><td colspan="4" style="text-align:left;color:var(--muted);padding-top:4px">Venues: ${S.total.toLocaleString("en")};
      ${Math.round(100 * S.share_in)}% inside the city, which has ${Math.round(100 * D.share_res_in)}% of residents.</td></tr>`;
}
map.on("load", () => {
  map.addSource("cells", { type: "geojson", data: features() });
  map.addLayer({ id: "cells", type: "fill", source: "cells",
    paint: { "fill-color": fillFor("sirene_tile"), "fill-opacity": opacityFor("sirene_tile") } });
  // same styles as the interactive map (templates/map.html)
  map.addSource("communes", { type: "geojson", data: D.communes });
  map.addLayer({ id: "communes", type: "line", source: "communes", minzoom: 8.5,
    paint: { "line-color": "#8a8a8a", "line-width": z(0.3, 0.9), "line-opacity": 0.7 } });
  map.addSource("departements", { type: "geojson", data: D.departements });
  map.addLayer({ id: "departements", type: "line", source: "departements",
    paint: { "line-color": "#4a4a4a", "line-width": z(1.1, 2.2) } });
  map.addSource("roads", { type: "geojson", data: D.roads });
  const roadStyle = { primary: ["#bdbdbd", z(0.5, 1.6), 9], trunk: ["#9e9e9e", z(0.9, 2.4), 0], motorway: ["#858585", z(1.1, 3), 0] };
  for (const [c, [color, width, minzoom]] of Object.entries(roadStyle))
    map.addLayer({ id: `roads-${c}`, type: "line", source: "roads", minzoom, filter: ["==", ["get", "class"], c],
      layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-color": color, "line-width": width } });
  map.addSource("rail", { type: "geojson", data: D.rail });
  for (const mode of ["tram", "transilien", "rer", "metro"]) {
    const f = ["==", ["get", "mode"], mode], lay = { "line-cap": "round", "line-join": "round", visibility: "none" };
    map.addLayer({ id: `rail-${mode}-casing`, type: "line", source: "rail", filter: f, layout: lay,
      paint: { "line-color": "#ffffff", "line-width": z(LINE_WIDTH[mode][0] + 2, LINE_WIDTH[mode][1] + 2) } });
    map.addLayer({ id: `rail-${mode}`, type: "line", source: "rail", filter: f, layout: lay,
      paint: { "line-color": ["get", "color"], "line-width": z(...LINE_WIDTH[mode]) } });
  }
  document.getElementById("rail").addEventListener("change", e => {
    for (const mode of ["tram", "transilien", "rer", "metro"]) for (const id of [`rail-${mode}-casing`, `rail-${mode}`])
      map.setLayoutProperty(id, "visibility", e.target.checked ? "visible" : "none");
  });
  const CITY = [["out10", "#6b6b6b", z(0.9, 1.6), [0.8, 1.6]], ["out5", "#3a3a3a", z(1, 1.8), [3, 2]], ["city", "#111", z(1.8, 3), null]];
  for (const [id, color, width, dash] of CITY) {
    map.addSource(id, { type: "geojson", data: D.lines[id] });
    map.addLayer({ id, type: "line", source: id, layout: { "line-join": "round" },
      paint: { "line-color": color, "line-width": width, ...(dash ? { "line-dasharray": dash } : {}) } });
  }
  const COMMON = [["65", [0.8, 1.6]], ["60", [3, 2]], ["55", null]];
  for (const [t, dash] of COMMON) {
    if (!D.common[t]) continue;
    map.addSource(`common${t}`, { type: "geojson", data: D.common[t] });
    map.addLayer({ id: `common${t}`, type: "line", source: `common${t}`, layout: { "line-join": "round", visibility: "none" },
      paint: { "line-color": "#1d4e89", "line-width": t === "55" ? z(1.8, 3) : z(1.1, 2), ...(dash ? { "line-dasharray": dash } : {}) } });
  }
  document.getElementById("lines").addEventListener("change", e => {
    const v = e.target.value, showCity = v !== "common", showCommon = v !== "city";
    for (const [id] of CITY) map.setLayoutProperty(id, "visibility", showCity ? "visible" : "none");
    for (const [t] of COMMON) if (map.getLayer(`common${t}`)) map.setLayoutProperty(`common${t}`, "visibility", showCommon ? "visible" : "none");
    document.getElementById("city-keys").style.display = showCity ? "" : "none";
    document.getElementById("common-keys").style.display = showCommon ? "" : "none";
  });
  paint();
  document.getElementById("src").addEventListener("change", paint);
  document.getElementById("measure").addEventListener("change", paint);
  const info = document.getElementById("info");
  map.on("mousemove", "cells", e => {
    const k = e.features[0].id, sm = measure() === "smooth";
    const v = venuesOf(k, src(), false), r = D.pop[k], vs = venuesOf(k, src(), true), rs = D.smooth.pop[k];
    const ms = D.short[k], where = ms === 0 ? "inside" : ms > 0 && ms <= 15 ? `${ms} min short` : "further out";
    info.innerHTML = `<b>${D.communes_names[D.commune[k]] || ""}</b><table>
      <tr><td class="k">Residents</td><td>${Math.round(r).toLocaleString("en")}</td></tr>
      <tr><td class="k">Venues (OSM / Sirene)</td><td>${D.osm[k]} / ${D.sirene[k]}</td></tr>
      <tr><td class="k">Per 1,000 residents</td><td>${r >= D.min_res ? (1000 * v / r).toFixed(1) : "—"}</td></tr>
      <tr><td class="k">Within 1 km</td><td>${vs} venues, ${Math.round(rs).toLocaleString("en")} residents (${rs > 0 ? (1000 * vs / rs).toFixed(1) : "—"} per 1,000)</td></tr>
      <tr><td class="k">One-hour city</td><td>${where}</td></tr>
      <tr><td class="k">Half the region reaches it in</td><td>${D.p50[k] != null ? D.p50[k] + " min" : "over 120 min"}</td></tr></table>`;
    info.style.display = "block"; info.style.left = (e.point.x + 14) + "px"; info.style.top = (e.point.y + 14) + "px";
  });
  map.on("mouseleave", "cells", () => info.style.display = "none");
  document.getElementById("method").innerHTML = D.method;
  map.once("idle", () => { window.__ready = true; });
});
</script></body></html>
"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", default="current")
    ap.add_argument("--open", action="store_true", help="open in Safari")
    runs.add_arguments(ap)
    a = ap.parse_args()
    out_dir = runs.out_dir(OUTPUTS / "venues", a, "venue_map")
    g = load_grid()
    pop = g["pop"].to_numpy(float)
    dep = g["departement"].astype(str).to_numpy()
    v = counts(g)
    sm = smooth(g, {"pop": pop, "osm": v["osm"].astype(float), "sirene": v["sirene"].astype(float)}, SMOOTH_M)
    cells = pd.read_csv(scenarios.onehour_dir(a.scenario) / "cells.csv")
    short = np.full(len(g), -1, np.int64)  # -1: not evaluated (further out)
    short[cells.cell.to_numpy()] = cells.minutes_short.fillna(-1).astype(int).to_numpy()
    inside = np.zeros(len(g), bool)
    inside[cells[cells.in_set].cell] = True
    short[inside] = 0
    near = lambda t: inside | ((short >= 1) & (short <= t))  # noqa: E731

    keep = np.flatnonzero((pop > 0) | (v["osm"] > 0) | (v["sirene"] > 0))
    b = g.geometry.bounds.iloc[keep]
    tr = pyproj.Transformer.from_crs(CRS_GRID, CRS_WGS84, always_xy=True)
    xs = np.stack([b.minx, b.maxx, b.maxx, b.minx], 1).ravel()
    ys = np.stack([b.miny, b.miny, b.maxy, b.maxy], 1).ravel()
    lon, lat = tr.transform(xs, ys)
    corners = np.round(np.stack([lon, lat], 1).ravel(), 5)

    breaks = BREAKS  # venues per 1,000 residents: colour 1 below the first, ..., colour 6 at the last or more
    cls = {}
    for s in ("osm", "sirene", "both"):
        for meas in ("tile", "smooth"):
            if meas == "tile":
                ven = (v["osm"] + v["sirene"]) if s == "both" else v[s]
                res = pop
            else:
                ven = (sm["osm"] + sm["sirene"]) if s == "both" else sm[s]
                res = sm["pop"]
            ven, res = ven[keep].astype(float), res[keep]
            with np.errstate(divide="ignore", invalid="ignore"):
                x = np.where(res > 0, 1000 * ven / res, np.inf)
            c = 1 + np.searchsorted(breaks, x, side="right")
            c = np.where(res < MIN_RES, 7, c)
            c = np.where(ven <= 0, np.where(res > 0, 0, 8), c)
            cls[f"{s}_{meas}"] = c.astype(int).tolist()

    stats = {}
    for s in ("osm", "sirene", "both"):
        cnt = v["osm"] + v["sirene"] if s == "both" else v[s]
        pc = np.isin(dep, ("92", "93", "94"))
        rate = lambda m: float(cnt[m].sum() / pop[m].sum() * 1e4)  # noqa: E731
        stats[s] = {"region": [rate(inside), rate(~inside)], "pc": [rate(pc & inside), rate(pc & ~inside)],
                    "total": int(cnt.sum()), "share_in": float(cnt[inside].sum() / cnt.sum())}
    com = load_communes()[["code", "nom", "departement", "geometry"]].copy()
    names = dict(zip(com.code, com.nom))
    ccodes = g["commune"].astype(str).to_numpy()[keep]
    uniq, cidx = np.unique(ccodes, return_inverse=True)
    com["geometry"] = com.geometry.simplify(15)
    deps = layers.load_departements()[["departement", "nom", "geometry"]].copy()
    deps["geometry"] = deps.geometry.simplify(25)
    method = (f"Venues from OpenStreetMap (amenity bar, pub, nightclub, theatre, cinema, arts_centre, music_venue; "
              f"tourism museum) and Sirene establishments (NAF 56.30Z, 90.04Z, 59.14Z, 91.02Z), placed in their 200 m tile. "
              f"Tiles with fewer than {MIN_RES} residents are not given a ratio. One-hour city: current network, "
              f"median over 08:00–09:00, Châtelet seed (scripts/one_hour_city.py); 5 / 10 min lines: cells at most "
              f"that many minutes short of every member, both ways. Sirene counts legal establishments (some are "
              f"offices, not venues); OpenStreetMap misses some venues (music venues barely tagged). "
              f"Generated by scripts/venue_map.py.")
    data = {"cells": keep.tolist(), "corners": corners.tolist(), "pop": np.round(pop[keep]).tolist(),
            "osm": v["osm"][keep].tolist(), "sirene": v["sirene"][keep].tolist(),
            "smooth": {k: np.round(x[keep], 1).tolist() for k, x in sm.items()},
            "short": short[keep].tolist(), "commune": cidx.tolist(), "communes_names": [names.get(c, c) for c in uniq],
            "min_res": MIN_RES, "stats": stats, "cls": cls, "breaks": BREAKS, "p50": p50_list(keep), "share_res_in": float(pop[inside].sum() / pop.sum()),
            "lines": {"city": outline(g, inside), "out5": outline(g, near(5), MIN_PART_M2),
                      "out10": outline(g, near(10), MIN_PART_M2)}, "min_part_km2": MIN_PART_M2 / 1e6,
            "common": common_lines(g),
            "roads": _geojson(layers.load_roads()[["class", "geometry"]]),
            "rail": _geojson(layers.load_lines()[["mode", "color", "geometry"]]),
            "communes": _geojson(com), "departements": _geojson(deps), "method": method}
    html = (PAGE.replace("/*__MAPLIBRE_CSS__*/", _vendor("maplibre-gl.css"))
            .replace("/*__MAPLIBRE_JS__*/", _vendor("maplibre-gl.js"))
            .replace("/*__DATA__*/null", _inline_json(data)))
    out = out_dir / "venue_map.html"
    out.write_text(html, encoding="utf-8")
    print(f"{out} ({out.stat().st_size / 1e6:.1f} MB, {len(keep):,} tiles)")
    for s, st in stats.items():
        print(f"  {s}: region in {st['region'][0]:.1f} / out {st['region'][1]:.1f}, PC in {st['pc'][0]:.1f} / "
              f"out {st['pc'][1]:.1f} per 10k residents")
    if a.open:
        subprocess.run(["open", "-a", "Safari", str(out)], check=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
