"""The live map's tab icon: the Châtelet isochrone within 45 min, coloured by last heavy line
(current network, Tue 08:00), cropped to its core: the disc holding KEEP of its area (the arms along the
lines cut at its rim, or the core is a third of the icon), islands under ISLAND of it dropped.
Writes src/idf_transit/templates/icons/live-{32,64,180}.png.

    uv run python scripts/tab_icon.py
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pyproj
from PIL import Image
from scipy.ndimage import gaussian_filter, label, zoom

from idf_transit import bundle
from idf_transit.census import grid_index

OUT = Path(__file__).resolve().parents[1] / "src" / "idf_transit" / "templates" / "icons"
CHATELET = (48.8606, 2.3470)
HALF, UP, LIMIT, SIGMA = 110, 4, 45, 1.0  # cells either side, upsampling, minutes, smoothing (cells)
WALK = (0xbd, 0xb6, 0xc6)  # walked, or a bus or tram only
SIZES = (32, 64, 180)
KEEP = 0.90  # share of the isochrone's area inside the icon
ISLAND = 0.002  # islands smaller than this share of the area are dropped (specks at 32 px)


def hex_rgb(c: str) -> tuple[int, int, int]:
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def main() -> None:
    b = bundle.load("current")
    tt, tags = b.travel_times_tagged(*CHATELET, bundle.departure(b.day, "08:00"))
    lines = {l["id"]: l for l in b.line_tags(np.where(np.isnan(tt), 0, tags))}
    ix, iy, minx, miny = grid_index()
    T = np.full((iy.max() + 1, ix.max() + 1), 999, np.float32)
    G = np.zeros_like(T, np.int64)
    T[iy, ix] = np.where(np.isnan(tt), 999, tt)
    G[iy, ix] = np.where(np.isnan(tt), 0, tags)
    x, y = pyproj.Transformer.from_crs("EPSG:4326", "EPSG:3035", always_xy=True).transform(CHATELET[1], CHATELET[0])
    cx, cy = int((x - minx) // 200), int((y - miny) // 200)
    sl = (slice(cy - HALF, cy + HALF), slice(cx - HALF, cx + HALF))
    T, G = T[sl], G[sl]
    route = np.where(G >= 2, (G >> 1) - 1, -1)
    classes = sorted(set(route[T <= LIMIT].tolist()))
    palette = np.array([WALK if r < 0 else hex_rgb(lines[r]["color"]) for r in classes], np.uint8)
    inside = gaussian_filter(zoom(np.minimum(T, 90), UP, order=1), SIGMA * UP) <= LIMIT
    score = np.stack([gaussian_filter(zoom((route == r).astype(np.float32), UP, order=0), SIGMA * UP) for r in classes])
    rgba = np.zeros((*inside.shape, 4), np.uint8)
    rgba[..., :3] = palette[score.argmax(axis=0)]
    parts, n = label(inside)
    area = np.bincount(parts.ravel(), minlength=n + 1)
    inside &= area[parts] >= ISLAND * inside.sum()
    rgba[..., 3] = np.where(inside, 255, 0)
    # the smallest disc around the centroid holding KEEP of the area: the icon, the arms cut at its rim
    ys, xs = np.nonzero(inside)
    my, mx = ys.mean(), xs.mean()
    h = float(np.quantile(np.hypot(ys - my, xs - mx), KEEP))
    yy, xx = np.mgrid[:inside.shape[0], :inside.shape[1]]
    disc = np.clip(h - np.hypot(yy - my, xx - mx) + 0.5, 0, 1)  # antialiased rim
    rgba[..., 3] = (inside * disc * 255).astype(np.uint8)
    H = rgba.shape[0]
    sq = Image.fromarray(rgba[::-1]).crop((round(mx - h), round(H - 1 - my - h), round(mx + h), round(H - 1 - my + h)))
    OUT.mkdir(parents=True, exist_ok=True)
    for s in SIZES:
        sq.resize((s, s), Image.LANCZOS).save(OUT / f"live-{s}.png", optimize=True)
        print(OUT / f"live-{s}.png")


if __name__ == "__main__":
    main()
