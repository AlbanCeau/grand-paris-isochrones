"""Station by station, against Paris: how fast can you get around from near each GPE station, today and with the
full GPE, compared with the places inside the périphérique (spatial inequality).

The curve is the straight-line speed by distance band (as in pair_speeds.py --bands), but per origin: for each
populated origin cell o and band b, the mean speed from o to every populated cell of Paris + the petite couronne
(75, 92, 93, 94) at that distance, weighted by the destination's residents (the all-pairs matrix, 08:00-09:00
median; pairs at 0 min or unreached left out). Then:

- Paris: one curve per cell inside the périphérique, on today's network. Per band, the distribution of those
  curves over Paris residents (quartiles, median): "the Paris median" is the median Parisian's speed at that
  distance.
- A station at radius R: the cells whose centres are within R of its point, their curves pooled (origin residents
  x destination residents, as pair_speeds), on today's network and with the GPE. Each band is placed in the Paris
  distribution: the share of Parisians who get around more slowly at that distance (50 = the Paris median).

Stations: those gpe2031 opens with >= --min-activity residents + jobs within 400 m (as pair_speeds.py).

    uv run python scripts/station_vs_paris.py [--radii 400 800 1000 2000] [--min-activity 1000]

Writes results/station_vs_paris/curves.csv (station x radius x network x band), results/station_vs_paris/
paris.csv (the Paris distribution), the figure results/station_vs_paris/curves.png and results/station_vs_paris.json.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

from idf_transit import allpairs, results, scenarios
from idf_transit.areas import BAND_EDGES_KM, ROWS, UNREACHED, areas
from idf_transit.census import load_grid
from idf_transit.census import xy as _xy
from idf_transit.stats import wquantile_mid

OUT = Path("results/station_vs_paris")
SUMMARY_BANDS = ("2-3 km", "3-4 km", "4-5 km", "5-6 km", "6-8 km", "8-10 km", "10-12 km", "12-15 km")


def origin_curves(mx, origins: np.ndarray, dests: np.ndarray, cx, cy, pop) -> tuple[np.ndarray, np.ndarray]:
    """Per origin x band: sum over destinations of pop_d x speed, and of pop_d (reached, > 0 min)."""
    edges = np.array(BAND_EDGES_KM) * 1000
    nb = len(edges) - 1
    S = np.zeros((len(origins), nb))
    W = np.zeros((len(origins), nb))
    order = np.argsort(origins)
    so = origins[order]
    for a in range(0, len(so), ROWS):
        rows = so[a:a + ROWS]
        m = np.asarray(mx.m[rows])[:, dests].astype(float)
        d = np.hypot(cx[rows][:, None] - cx[dests][None], cy[rows][:, None] - cy[dests][None])
        b = np.digitize(d, edges) - 1
        ok = (rows[:, None] != dests[None]) & (b >= 0) & (b < nb) & (m > 0) & (m < UNREACHED)
        w = np.broadcast_to(pop[dests][None], m.shape)
        r = np.broadcast_to(np.arange(len(rows))[:, None], m.shape)
        flat = r[ok] * nb + b[ok]
        s = np.bincount(flat, weights=w[ok] * (d[ok] / 1000) / (m[ok] / 60), minlength=len(rows) * nb)
        ww = np.bincount(flat, weights=w[ok], minlength=len(rows) * nb)
        S[order[a:a + ROWS]] = s.reshape(len(rows), nb)
        W[order[a:a + ROWS]] = ww.reshape(len(rows), nb)
    return S, W


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--radii", type=float, nargs="+", default=[400, 800, 1000, 2000])
    ap.add_argument("--min-activity", type=float, default=1000)
    ap.add_argument("--net", default="gpe2031")
    a = ap.parse_args()
    import shapely

    t0 = time.time()
    g = load_grid()
    order = allpairs.cells()
    pos_of = np.full(len(g), -1)
    pos_of[order] = np.arange(len(order))
    cx = g["x"].to_numpy()[order] + 100.0
    cy = g["y"].to_numpy()[order] + 100.0
    pop = g["pop"].to_numpy()[order].astype(float)

    def populated(cells):
        p = pos_of[cells]
        p = p[p >= 0]
        return np.sort(p[pop[p] > 0])

    ar = areas(g, "current")
    paris = populated(ar["paris_inside_peripherique"][0])
    dests = populated(ar["paris_and_petite_couronne"][0])

    st = scenarios.stations()
    secs = scenarios.sections_for(a.net)
    lines_of: dict[str, set[str]] = {}
    for sec in secs:
        for c in sec.stations:
            lines_of.setdefault(c, set()).add(sec.line)
    codes = sorted(lines_of)
    sx, sy = _xy(st.loc[codes, "lat"].to_numpy(), st.loc[codes, "lon"].to_numpy())
    gx, gy = g["x"].to_numpy() + 100.0, g["y"].to_numpy() + 100.0
    act = (g["pop"].to_numpy() + g["jobs"].to_numpy()).astype(float)
    gtree = shapely.STRtree(shapely.points(gx, gy))
    activity = np.array([act[gtree.query(shapely.Point(x, y), predicate="dwithin", distance=400)].sum()
                         for x, y in zip(sx, sy)])
    kept = activity >= a.min_activity
    codes = [c for c, k in zip(codes, kept) if k]
    sx, sy = sx[kept], sy[kept]
    # station origin cells: populated cells anywhere in the region within the largest radius
    allpop = np.flatnonzero(pop > 0)
    dist = np.hypot(cx[allpop][:, None] - sx[None], cy[allpop][:, None] - sy[None])  # cells x stations
    near = dist.min(1) <= max(a.radii)
    st_cells, st_dist = allpop[near], dist[near]
    origins = np.union1d(paris, st_cells)
    idx = {p: i for i, p in enumerate(origins)}
    pi = np.array([idx[p] for p in paris])
    si = np.array([idx[p] for p in st_cells])
    print(f"{len(codes)} stations, {len(paris)} Paris cells, {len(st_cells)} station cells, "
          f"{len(dests)} destinations", file=sys.stderr)

    bands = [f"{lo:g}-{hi:g} km" for lo, hi in zip(BAND_EDGES_KM[:-1], BAND_EDGES_KM[1:])]
    curves = {}
    for net in ("current", a.net):
        mx = allpairs.Matrix.open(None if net == "current" else net)
        curves[net] = origin_curves(mx, origins if net == "current" else st_cells, dests, cx, cy, pop)
        print(f"{net}: matrix {mx.dir.name}, {time.time() - t0:.0f} s", file=sys.stderr, flush=True)

    # the Paris distribution (today), over residents
    S, W = curves["current"]
    pv = np.where(W[pi] > 0, S[pi] / np.maximum(W[pi], 1e-12), np.nan)
    pw = pop[paris]
    paris_t = pd.DataFrame({"band": bands, **{f"p{int(q * 100)}": [wquantile_mid(pv[:, b], pw, q) for b in range(len(bands))]
                                              for q in (0.1, 0.25, 0.5, 0.75, 0.9)},
                            "mean": [np.nansum(S[pi][:, b] * pw) / np.nansum(W[pi][:, b] * pw) for b in range(len(bands))]})

    def paris_pct(b: int, v: float) -> float:
        ok = np.isfinite(pv[:, b])
        return float(100 * pw[ok][pv[ok, b] < v].sum() / pw[ok].sum()) if np.isfinite(v) else np.nan

    rows = []
    for net, (S, W) in curves.items():
        Ss, Ws = (S[si], W[si]) if net == "current" else (S, W)
        for j, c in enumerate(codes):
            for R in a.radii:
                inr = st_dist[:, j] <= R
                w = pop[st_cells][inr]
                for b, band in enumerate(bands):
                    den = (Ws[inr, b] * w).sum()
                    v = (Ss[inr, b] * w).sum() / den if den > 0 else np.nan
                    rows.append({"code": c, "station": st.loc[c, "name"], "lines": "/".join(sorted(lines_of[c])),
                                 "radius_m": int(R), "network": net, "band": band, "kmh": round(v, 2),
                                 "paris_pct": round(paris_pct(b, v), 1), "residents": float(w.sum())})
    cur = pd.DataFrame(rows)
    OUT.mkdir(parents=True, exist_ok=True)
    cur.to_csv(OUT / "curves.csv", index=False)
    paris_t.round(2).to_csv(OUT / "paris.csv", index=False)

    # summary: mean Paris percentile over the 2-15 km bands, per station x radius x network
    s = (cur[cur.band.isin(SUMMARY_BANDS)].groupby(["code", "station", "lines", "radius_m", "network"])
         ["paris_pct"].mean().unstack(["network", "radius_m"]).round(0))
    s = s.sort_values((a.net, int(min(a.radii))), ascending=False)
    pd.set_option("display.width", 250)
    print(paris_t.round(1).to_string())
    print(s.to_string())
    flat = s.copy()
    flat.columns = [f"{n}_{r}m" for n, r in flat.columns]
    flat = flat.reset_index()
    flat.to_csv(OUT / "summary.csv", index=False)
    plot(cur, paris_t, codes, a, bands)
    results.record("station_vs_paris",
                   {"paris_median_kmh": dict(zip(paris_t.band, paris_t.p50.round(2))),
                    "stations_at_or_above_paris_median": {
                        f"{n}_{int(R)}m": int((flat[f"{n}_{int(R)}m"] >= 50).sum())
                        for n in ("current", a.net) for R in a.radii}},
                   tables={"summary": flat, "paris": paris_t.round(2)}, stations=len(codes),
                   min_activity=a.min_activity, summary_bands=list(SUMMARY_BANDS))
    print(f"{time.time() - t0:.0f} s", file=sys.stderr)


def plot(cur: pd.DataFrame, paris_t: pd.DataFrame, codes, a, bands) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    mid = np.array([(lo + hi) / 2 for lo, hi in zip(BAND_EDGES_KM[:-1], BAND_EDGES_KM[1:])])
    keep = mid <= 17.5
    n = len(codes)
    ncol = 8
    nrow = int(np.ceil(n / ncol))
    fig, axes = plt.subplots(nrow, ncol, figsize=(ncol * 2.4, nrow * 2.0), sharex=True, sharey=True)
    R = int(min(a.radii))
    order = (cur[(cur.radius_m == R) & (cur.network == a.net) & cur.band.isin(SUMMARY_BANDS)]
             .groupby("code")["paris_pct"].mean().sort_values(ascending=False).index)
    for ax, c in zip(axes.flat, order):
        ax.fill_between(mid[keep], paris_t.p25[keep], paris_t.p75[keep], color="#ccc", lw=0)
        ax.plot(mid[keep], paris_t.p50[keep], color="#888", lw=1)
        for net, col in (("current", "#999"), (a.net, "#c03")):
            v = cur[(cur.code == c) & (cur.radius_m == R) & (cur.network == net)].set_index("band").loc[bands, "kmh"]
            ax.plot(mid[keep], v.to_numpy()[keep], color=col, lw=1.4, ls="--" if net == "current" else "-")
        r = cur[cur.code == c].iloc[0]
        ax.set_title(f"{r.station[:22]} ({r.lines})", fontsize=7)
        ax.tick_params(labelsize=6)
    for ax in list(axes.flat)[n:]:
        ax.axis("off")
    fig.suptitle(f"Straight-line speed (km/h) by distance (km), from within {R} m of each GPE station: today (dashed), "
                 f"with the GPE (red); Paris inside the périphérique today: median and quartiles (grey)", fontsize=9)
    fig.tight_layout(rect=(0, 0, 1, 0.97))
    fig.savefig(OUT / "curves.png", dpi=130)


if __name__ == "__main__":
    main()
