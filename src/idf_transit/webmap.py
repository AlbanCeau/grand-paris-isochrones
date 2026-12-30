"""The interactive HTML map (MapLibre GL): the static map (build_map) and the live map's page (live_page).

The static map works offline from ``file://``: the MapLibre library and every
layer are embedded. Only the optional background basemap fetches tiles. The
live map's page fetches its static layers as vector tiles too (vector_tiles.py).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import geopandas as gpd
import numpy as np
import pyproj
import requests

from . import layers, vector_tiles
from .census import load_communes, load_grid
from .config import CACHE, CRS_GRID, CRS_WGS84, OUTPUTS, ROOT

log = logging.getLogger(__name__)

MAPLIBRE_VERSION = "5.24.1"
VENDOR = CACHE / "vendor"
TEMPLATE = Path(__file__).parent / "templates" / "map.html"
SCRIPT_PARTS = Path(__file__).parent / "templates" / "map"  # the page's script, in name order (one global scope)

# Polynomial (E, N) → (lon, lat) fit used client-side to place grid cells.
POLY_DEG = 3
E0, N0, SCALE = 3_770_000.0, 2_870_000.0, 1e5


def _vendor(name: str) -> str:
    path = VENDOR / f"{MAPLIBRE_VERSION}-{name}"
    if not path.exists():
        VENDOR.mkdir(parents=True, exist_ok=True)
        url = f"https://unpkg.com/maplibre-gl@{MAPLIBRE_VERSION}/dist/{name}"
        r = requests.get(url, timeout=60)
        r.raise_for_status()
        path.write_bytes(r.content)
    return path.read_text(encoding="utf-8")


def _poly_terms(e: np.ndarray, n: np.ndarray) -> np.ndarray:
    return np.column_stack([e**i * n**j for i in range(POLY_DEG + 1) for j in range(POLY_DEG + 1 - i)])


def _fit_projection(bounds) -> dict:
    """Least-squares cubic from LAEA metres to lon/lat (≈10 cm error over IDF)."""
    minx, miny, maxx, maxy = bounds
    E, N = (a.ravel() for a in np.meshgrid(np.linspace(minx, maxx, 80), np.linspace(miny, maxy, 80)))
    lon, lat = pyproj.Transformer.from_crs(CRS_GRID, CRS_WGS84, always_xy=True).transform(E, N)
    A = _poly_terms((E - E0) / SCALE, (N - N0) / SCALE)
    clon, *_ = np.linalg.lstsq(A, lon, rcond=None)
    clat, *_ = np.linalg.lstsq(A, lat, rcond=None)
    return {"deg": POLY_DEG, "e0": E0, "n0": N0, "scale": SCALE, "lon": clon.tolist(), "lat": clat.tolist()}


def _geojson(gdf: gpd.GeoDataFrame, precision: int = 5) -> dict:
    gdf = gdf.to_crs(CRS_WGS84)
    gdf["geometry"] = gdf.geometry.set_precision(10**-precision)
    return json.loads(gdf.to_json(drop_id=True))


def grid_payload(tt_grid: gpd.GeoDataFrame | None = None, live: bool = False) -> dict:
    grid = load_grid()
    communes = load_communes()
    keep = ((grid["pop"] > 0) | (grid["jobs"] >= 0.5)).to_numpy()
    g = grid[keep]
    names = communes.set_index("code")["nom"]
    codes = sorted(g["commune"].dropna().unique())
    code_idx = {c: i for i, c in enumerate(codes)}
    x0, y0 = int(g.x.min()), int(g.y.min())
    return {
        "size": 200,
        "x0": x0,
        "y0": y0,
        "i": ((g.x - x0) // 200).astype(int).tolist(),
        "j": ((g.y - y0) // 200).astype(int).tolist(),
        "pop": g["pop"].round().astype(int).tolist(),
        "jobs": g["jobs"].round().astype(int).tolist(),
        "com": g["commune"].map(code_idx).fillna(-1).astype(int).tolist(),
        "communes": [names.get(c, c) for c in codes],
        "proj": _fit_projection(grid.total_bounds),
        "totals": {"pop": float(grid["pop"].sum()), "jobs": float(grid["jobs"].sum())},
        # Travel time (min) per cell when an isochrone is shown, -1 = unreachable
        "tt": (
            tt_grid.set_index("cell_id")["travel_time"].reindex(g["cell_id"]).fillna(-1).astype(int).tolist()
            if tt_grid is not None
            else None
        ),
        # live page: each cell's index in load_grid() order (live travel times are in that order)
        "cell": np.flatnonzero(keep).tolist() if live else None,
    }


def isochrone_payload(iso: gpd.GeoDataFrame, origin: tuple[float, float] | None, title: str | None) -> dict:
    iso = iso.copy()
    iso["geometry"] = iso.geometry.simplify(20)
    cols = ["minutes", "label", "pop", "jobs", "pop_cum", "jobs_cum", "geometry"]
    return {
        "bands": _geojson(iso[cols]),
        "origin": [origin[1], origin[0]] if origin else None,  # lon, lat
        "title": title or "Isochrones",
        "meta": dict(iso.attrs),
    }


def build_payload(
    iso: gpd.GeoDataFrame | None = None,
    tt_grid: gpd.GeoDataFrame | None = None,
    origin: tuple[float, float] | None = None,
    title: str | None = None,
    live: bool = False,
) -> dict:
    """The page's data (DATA). The live map's (``live``) has its static layers as vector tiles (vector_tiles.py,
    DATA.tiles), the static map's (build_map: a file that opens without a server) as GeoJSON."""
    static = static_layers()
    lines = layers.load_lines()[["name", "mode", "color", "text_color", "geometry"]]
    drawn = layers.load_lines_drawn()  # side by side where they share a corridor (linework)

    return {
        "grid": grid_payload(tt_grid, live),
        "isochrones": isochrone_payload(iso, origin, title) if iso is not None else None,
        **({"tiles": vector_tiles.page_tiles(static)} if live else static),
        "lines": _geojson(drawn),
        "stations": layers.stations_geojson(layers.load_stations_drawn()),  # on their lines
        "line_colors": lines.drop(columns="geometry").to_dict(orient="records"),
        "markers": markers_payload(),
    }


def static_layers() -> dict:
    """The map's layers that never change, as GeoJSON: communes, départements (simplified to 15 and 25 m), major
    roads."""
    communes = load_communes()[["code", "nom", "departement", "geometry"]].copy()
    communes["geometry"] = communes.geometry.simplify(15)
    deps = layers.load_departements()[["departement", "nom", "geometry"]].copy()
    deps["geometry"] = deps.geometry.simplify(25)
    roads = layers.load_roads()[["class", "name", "geometry"]]
    return {"communes": _geojson(communes), "departements": _geojson(deps), "roads": _geojson(roads)}


def markers_payload() -> dict:
    """Points written by the accessibility scripts (outputs/accessibility/markers_*.json),
    as GeoJSON: kind (best / worst / suspect), name, lines of text."""
    feats = []
    for f in sorted((OUTPUTS / "accessibility").glob("markers_*.json")):
        for m in json.loads(f.read_text(encoding="utf-8")):
            feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [m["lon"], m["lat"]]},
                          "properties": {"kind": m["kind"], "name": m["name"], "lines": " | ".join(m["lines"])}})
    return {"type": "FeatureCollection", "features": feats}


def _inline_json(obj) -> str:
    # Safe inside <script>: no closing tag sequences. In ASCII (accents as \u escapes): the web version's data
    # file (static_site._split_page) is a script of ~5 MB, and its ten or so accented characters made the browser
    # hold the whole source as two-byte text (~5 MB more on a 2 GB tablet, ticket #41).
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=True).replace("</", "<\\/")


def template() -> str:
    """The page (templates/map.html) with its script assembled from templates/map/*.js, in name
    order: plain concatenation into the one inline script, so the parts share a global scope."""
    script = "".join(p.read_text(encoding="utf-8") for p in sorted(SCRIPT_PARTS.glob("*.js")))
    page = TEMPLATE.read_text(encoding="utf-8")
    if page.count("/*__SCRIPT__*/\n") != 1:
        raise ValueError(f"{TEMPLATE}: needs one /*__SCRIPT__*/ line")
    return page.replace("/*__SCRIPT__*/\n", script)


ICONS = Path(__file__).parent / "templates" / "icons"  # scripts/tab_icon.py


def icon_links(name: str) -> str:
    """<link> tags for a tab icon (templates/icons/<name>-<size>.png), inlined as data URIs."""
    import base64

    def uri(size: int) -> str:
        return "data:image/png;base64," + base64.b64encode((ICONS / f"{name}-{size}.png").read_bytes()).decode()

    return (f'<link rel="icon" type="image/png" sizes="32x32" href="{uri(32)}">\n'
            f'<link rel="icon" type="image/png" sizes="64x64" href="{uri(64)}">\n'
            f'<link rel="apple-touch-icon" href="{uri(180)}">')


def site_icons(name: str = "live") -> dict[str, tuple[bytes, str]]:
    """The tab icon as files at the site's root, for every page and what reads no page (search results ask
    /favicon.ico; they want a multiple of 48 px): path -> (bytes, content type). Written by the export, served by
    the local server, linked by the station pages."""
    import struct

    pngs = [(s, (ICONS / f"{name}-{s}.png").read_bytes()) for s in (32, 48, 96)]
    head, body, at = struct.pack("<HHH", 0, 1, len(pngs)), b"", 6 + 16 * len(pngs)
    for s, png in pngs:  # an .ico holding PNGs (every browser since IE Vista reads them)
        head += struct.pack("<BBBBHHII", s, s, 0, 0, 1, 32, len(png), at + len(body))
        body += png
    return {"favicon.ico": (head + body, "image/x-icon"),
            "apple-touch-icon.png": ((ICONS / f"{name}-180.png").read_bytes(), "image/png")}


FONTS = Path(__file__).parent / "templates" / "fonts"
# Source Sans 3 (Adobe, SIL Open Font License: fonts/source-sans-3-LICENSE.md), its Latin subset as Google Fonts cuts
# it (French whole), one variable file for every weight: inlined, so the page needs no font request (local and web)
FONT_RANGE = "U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+02C6, U+02DA, U+02DC, U+0304, U+0308, U+0329, U+2000-206F, U+20AC, U+2122, U+2191, U+2193, U+2212, U+2215, U+FEFF, U+FFFD"


def _font_css() -> str:
    import base64

    data = base64.b64encode((FONTS / "source-sans-3-latin.woff2").read_bytes()).decode()
    return ('@font-face{font-family:"Source Sans 3";font-style:normal;font-weight:200 900;font-display:swap;'
            f'src:url(data:font/woff2;base64,{data}) format("woff2");unicode-range:{FONT_RANGE}}}')


def render_html(payload: dict, icon: str | None = None) -> str:
    """The map page with MapLibre and the payload inlined; ``icon``: a tab icon (icon_links), else the
    browser's default."""
    return (
        template()
        .replace("<!--__ICON__-->\n", icon_links(icon) + "\n" if icon else "")
        .replace("/*__MAPLIBRE_CSS__*/", _vendor("maplibre-gl.css"))
        .replace("/*__FONT_CSS__*/", _font_css())
        .replace("/*__MAPLIBRE_JS__*/", _vendor("maplibre-gl.js"))
        .replace("/*__DATA__*/null", _inline_json(payload))
    )


def site_version() -> str | None:
    """The version a saved picture names: the day and the commit of the code the page is made from ("2026.12.25 (70f168a)"),
    with a + when the site's sources hold changes not committed yet. None without git."""
    import subprocess

    def git(*args: str) -> str:
        r = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, check=False, timeout=10)
        return r.stdout.strip() if r.returncode == 0 else ""
    try:
        day, _, commit = git("log", "-1", "--format=%cs %h", "--abbrev=7").partition(" ")
        changed = git("status", "--porcelain", "--untracked-files=no", "--", "src", "rust", "corrections", "methodology.md")
    except (OSError, subprocess.SubprocessError):
        return None
    return f"{day.replace('-', '.')} ({commit}{'+' if changed else ''})" if commit else None


def live_page(raster: dict, day: str, totals: dict, static: bool = False, engine: str | None = None) -> str:
    """The live map page, the same for the live server (idf-transit live, the reference) and the web version
    (static_site): only ``static`` differs (LIVE.static: /api answered in the browser), and the web version's
    ``engine`` (LIVE.engine: its files' version, in their URLs: worker.js). Both get the same tab icon, and both
    learn from the settings whether the map counts the delays (LIVE.delays: false when it doesn't)."""
    from .raster import MAX_MINUTES
    from .settings import map_delays

    payload = build_payload(live=True)
    payload["live"] = {
        "width": raster["width"], "height": raster["height"], "corners": raster["corners"],
        "lattice": raster["lattice"],
        "n_cells": raster["n_cells"], "max_minutes": MAX_MINUTES, "day": day,
        "totals": {"pop": float(totals["pop"]), "jobs": float(totals["jobs"])},
        **({"static": True} if static else {}),
        **({"engine": engine} if engine else {}),
        **({"version": version} if (version := site_version()) else {}),  # on the pictures saved (96-export.js)
        # the map on the published timetable (settings.map_delays off: --no-delays): no delays asked for, none
        # mentioned, no link to the delays page. Absent when they are counted (the default)
        **({} if map_delays() else {"delays": False}),
    }
    return render_html(payload, icon="live")  # scripts/tab_icon.py


def page_sources() -> list[Path]:
    """The files the live page is made from (map.html, its script parts, the icons, the about text): the live
    server rebuilds its page when one changes."""
    return [TEMPLATE, *sorted(SCRIPT_PARTS.glob("*.js")), *sorted(ICONS.glob("*.png")), ABOUT, ABOUT_CSS]


ABOUT = ROOT / "methodology.md"  # the about page's text (French), edited by hand

ABOUT_CSS = Path(__file__).parent / "templates" / "about.css"  # the about page's style (read per page)


def _md_inline(t: str) -> str:
    import html
    import re

    t = html.escape(t, quote=False)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r'<a href="\2">\1</a>', t)
    return re.sub(r"(?<![\"'>])(https?://[^\s<)]+)", r'<a href="\1">\1</a>', t)


def about_html(text: str | None = None) -> str:
    """The about page from methodology.md: a small Markdown subset (## and ### headings, - lists,
    **bold**, links, paragraphs; the first paragraph before any heading is the dedication, and
    the paragraphs after it open the "À propos" section)."""
    text = ABOUT.read_text(encoding="utf-8") if text is None else text
    out, top, para, items, seen_heading = [], [], [], [], False

    def flush():
        nonlocal para, items
        if para:
            if seen_heading or top:
                out.append(f"<p>{_md_inline(' '.join(para))}</p>")
            else:  # the dedication: above the page's title
                top.append(f'<p class="dedication">{_md_inline(" ".join(para))}</p>')
        if items:
            out.append("<ul>" + "".join(f"<li>{_md_inline(i)}</li>" for i in items) + "</ul>")
        para, items = [], []

    for line in text.splitlines():
        line = line.rstrip()
        if line.startswith("#"):
            flush()
            level = min(len(line) - len(line.lstrip("#")), 3)
            out.append(f"<h{level}>{_md_inline(line.lstrip('#').strip())}</h{level}>")
            seen_heading = True
        elif line.startswith("- "):
            if para:
                flush()
            items.append(line[2:].strip())
        elif not line.strip():
            flush()
        elif items:
            items[-1] += " " + line.strip()
        else:
            para.append(line.strip())
    flush()
    return ("<!DOCTYPE html>\n<html lang=\"fr\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
            "<title>À propos — Isochrones Grand Paris Express · Île-de-France</title>"
            "<meta name=\"description\" content=\"Sources, méthode et hypothèses des isochrones du Grand Paris Express : horaires IDFM, OpenStreetMap, INSEE, temps de parcours prévisionnels.\">"
            "<link rel=\"canonical\" href=\"https://transports.albanceau.com/about\">"
            + icon_links("live") +
            f"<style>{ABOUT_CSS.read_text(encoding='utf-8')}</style></head><body><main>"
            "<nav><a href=\"./\">← Retour à la carte</a></nav>\n" + "\n".join(top) + "<h1>À propos</h1>\n"
            + "\n".join(out) + "\n</main></body></html>\n")


def build_map(
    out: Path | None = None,
    *,
    iso: gpd.GeoDataFrame | None = None,
    tt_grid: gpd.GeoDataFrame | None = None,
    origin: tuple[float, float] | None = None,
    title: str | None = None,
) -> Path:
    """Write the interactive map. Pass ``iso`` (from ``isochrone_polygons``,
    bands=True), plus optionally the ``tt_grid`` it came from and the
    ``origin`` (lat, lon), to overlay isochrones with a reach table."""
    out = out or OUTPUTS / "map.html"
    html = render_html(build_payload(iso, tt_grid, origin, title))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    log.info("✓ %s (%.1f MB)", out, out.stat().st_size / 1e6)
    return out
