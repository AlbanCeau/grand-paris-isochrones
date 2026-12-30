"""Find the point of maximum accessibility: the origin whose isochrone holds
the most residents within T minutes (30, 45 and 60 by default).

    uv run python scripts/max_accessibility.py [--climbers 12] [--radius 2]

The score (residents within T minutes) changes in steps from cell to cell, so
instead of a gradient this climbs on the 200 m grid:
1. seeds: every rail hub (stations served by 3+ lines) and a 1 km lattice
   over the populated area within 25 km of Paris, scored in GPU batches;
2. hill climb: from the best seeds for each T, score every cell within
   ``radius`` cells (24 for radius 2) and move to the best, until no
   neighbour is better. Each isochrone scores all thresholds at once, and
   scores are cached by cell.
Settings: the isochrone defaults (08:00 representative Tuesday, median over a
60-min window, IDFM transfer times and station entrances). Writes every scored
cell to outputs/accessibility/scores.csv and the winners to best.csv.
"""

from __future__ import annotations

import argparse
import json
import time

import numpy as np
import pandas as pd

from idf_transit import layers, settings
from idf_transit.census import grid_index, load_grid
from idf_transit.config import CRS_GRID, OUTPUTS
from idf_transit.isochrones import grid_destinations, travel_time_matrix

THRESHOLDS = (30, 45, 60)
PARIS = (3_760_000, 2_889_000)  # Châtelet in EPSG:3035, roughly


class Scorer:
    def __init__(self):
        grid = load_grid()
        b = grid.geometry.bounds
        self.ix, self.iy, _, _ = grid_index()
        self.cell_at = {(i, j): k for k, (i, j) in enumerate(zip(self.ix, self.iy))}
        self.cx, self.cy = ((b.minx + b.maxx) / 2).to_numpy(), ((b.miny + b.maxy) / 2).to_numpy()
        pts = grid_destinations()
        self.lat, self.lon = pts.geometry.y.to_numpy(), pts.geometry.x.to_numpy()
        self.pop = grid["pop"].to_numpy(float)
        self.allowed = np.ones(len(grid), bool)  # cells the search may use
        self.jobs = grid["jobs"].to_numpy(float)
        self.cache: dict[int, dict] = {}
        self.isochrones = 0
        self.seconds = 0.0

    def score(self, cells) -> None:
        todo = sorted({int(c) for c in cells} - self.cache.keys())
        if not todo:
            return
        t = time.perf_counter()
        for s in range(0, len(todo), 512):  # bounded memory: 512 x 304k floats
            chunk = todo[s:s + 512]
            tt = travel_time_matrix([(self.lat[c], self.lon[c]) for c in chunk])
            tt = np.nan_to_num(tt, nan=1e9)
            for c, row in zip(chunk, tt):
                self.cache[c] = {f"pop{T}": float(self.pop[row < T].sum()) for T in THRESHOLDS} | \
                                {f"jobs{T}": float(self.jobs[row < T].sum()) for T in THRESHOLDS}
        self.isochrones += len(todo)
        self.seconds += time.perf_counter() - t

    def neighbours(self, c: int, radius: int) -> list[int]:
        i, j = self.ix[c], self.iy[c]
        cells = [self.cell_at[(i + di, j + dj)] for di in range(-radius, radius + 1)
                 for dj in range(-radius, radius + 1) if (di or dj) and (i + di, j + dj) in self.cell_at]
        return [c for c in cells if self.allowed[c]]

    def cell_of(self, x: float, y: float) -> int | None:
        return self.cell_at.get((int((x - self.cx.min() + 100) // 200), int((y - self.cy.min() + 100) // 200)))


def seeds(sc: Scorer) -> dict[int, str]:
    st = layers.load_stations().to_crs(CRS_GRID)
    hubs = st[st["lines"].apply(len) >= 3]
    out = {}
    for name, p in zip(hubs.name, hubs.geometry):
        c = sc.cell_of(p.x, p.y)
        if c is not None and sc.allowed[c]:
            out[c] = f"hub: {name}"
    near = np.hypot(sc.cx - PARIS[0], sc.cy - PARIS[1]) < 25_000
    lattice = np.flatnonzero(near & (sc.ix % 5 == 2) & (sc.iy % 5 == 2) & (sc.pop > 0) & sc.allowed)
    for c in lattice:
        out.setdefault(int(c), "1 km lattice")
    return out


def climb(sc: Scorer, start: list[int], key: str, radius: int) -> list[tuple[int, int, list[int]]]:
    """Parallel hill climbs (one batch per step). Returns (start, end, path) per climber."""
    current = {s: s for s in start}
    path = {s: [s] for s in start}
    active = set(start)
    while active:
        sc.score([n for s in active for n in sc.neighbours(current[s], radius)])
        for s in list(active):
            c = current[s]
            best = max(sc.neighbours(c, radius), key=lambda n: sc.cache[n][key])
            if sc.cache[best][key] > sc.cache[c][key]:
                current[s] = best
                path[s].append(best)
            else:
                active.discard(s)
    return [(s, current[s], path[s]) for s in start]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--climbers", type=int, default=12, help="best seeds climbed per threshold")
    ap.add_argument("--radius", type=int, default=2, help="neighbourhood in cells (2 = 24 neighbours)")
    ap.add_argument("--outside-paris", action="store_true", help="search only outside the city of Paris")
    settings.add_arguments(ap)
    a = ap.parse_args()
    settings.from_arguments(a)

    sc = Scorer()
    tag = ""
    if a.outside_paris:
        sc.allowed = ~load_grid()["commune"].astype(str).str.startswith("75").to_numpy()
        tag = "_outside_paris"
    total = sc.pop.sum()
    sd = seeds(sc)
    print(f"{len(sd)} seeds ({sum(v.startswith('hub') for v in sd.values())} rail hubs + 1 km lattice)")
    sc.score(sd)
    print(f"seeds scored: {sc.isochrones} isochrones in {sc.seconds:.0f} s ({1000 * sc.seconds / sc.isochrones:.1f} ms each)")

    best_rows = []
    for T in THRESHOLDS:
        key = f"pop{T}"
        ranked = sorted(sd, key=lambda c: -sc.cache[c][key])
        print(f"\n=== {T} min: best seeds")
        for c in ranked[:5]:
            print(f"  {sc.cache[c][key] / 1e6:6.2f} M  {sd[c]}  ({sc.lat[c]:.5f}, {sc.lon[c]:.5f})")
        n0 = sc.isochrones
        results = climb(sc, ranked[:a.climbers], key, a.radius)
        results.sort(key=lambda r: -sc.cache[r[1]][key])
        print(f"  climbed {a.climbers} seeds, {sc.isochrones - n0} more isochrones:")
        for s, e, p in results[:5]:
            print(f"  {sc.cache[s][key] / 1e6:6.2f} M -> {sc.cache[e][key] / 1e6:6.2f} M in {len(p) - 1} steps "
                  f"from {sd[s]}, ends at ({sc.lat[e]:.5f}, {sc.lon[e]:.5f})")
        s, e, p = results[0]
        best_rows.append({"minutes": T, "lat": round(sc.lat[e], 6), "lon": round(sc.lon[e], 6), "cell": e,
                          "residents": round(sc.cache[e][key]), "share": sc.cache[e][key] / total,
                          "jobs": round(sc.cache[e][f"jobs{T}"]), "seed": sd[s], "seed_residents": round(sc.cache[s][key]),
                          "steps": len(p) - 1, "best_hub": max((c for c in sd if sd[c].startswith("hub")),
                                                               key=lambda c: sc.cache[c][key]),
                          })
    out = OUTPUTS / "accessibility"
    out.mkdir(parents=True, exist_ok=True)
    scores = pd.DataFrame.from_dict(sc.cache, orient="index")
    scores.insert(0, "lat", sc.lat[scores.index]); scores.insert(1, "lon", sc.lon[scores.index])
    scores.index.name = "cell"
    scores.to_csv(out / f"scores{tag}.csv")
    best = pd.DataFrame(best_rows)
    best["best_hub_name"] = best.best_hub.map(sd).str.removeprefix("hub: ")
    best["best_hub_residents"] = [round(sc.cache[h][f"pop{T}"]) for h, T in zip(best.best_hub, best.minutes)]
    best.to_csv(out / f"best{tag}.csv", index=False)
    markers = []  # one marker per winning cell, shown on the map
    for _, rows in best.groupby("cell", sort=False):
        r0 = rows.iloc[0]
        markers.append({"kind": "best", "name": "Most accessible point" + (" outside Paris" if tag else ""),
                        "lat": float(r0.lat), "lon": float(r0.lon),
                        "lines": [f"{r.residents / 1e6:.2f} M residents ({r.share:.0%}) within {r.minutes} min"
                                  for r in rows.itertuples()] + [f"{r0.steps} climbing steps from the {r0.seed.removeprefix('hub: ')} seed"]})
    (out / f"markers_best{tag}.json").write_text(json.dumps(markers, ensure_ascii=False, indent=1))
    print(f"\n{sc.isochrones} isochrones in {sc.seconds:.0f} s overall")
    print(best[["minutes", "lat", "lon", "residents", "share", "jobs", "seed", "steps", "best_hub_name",
                "best_hub_residents"]].to_string(index=False, formatters={"share": "{:.1%}".format}))
    print(f"\n→ {out / f'best{tag}.csv'}, {out / f'scores{tag}.csv'}")


if __name__ == "__main__":
    main()
