"""What the extra changes of the fastest trips save, against trips with fewer (the About page's paragraph on changes).

    uv run --no-sync python scripts/changes_saved.py [--origins 240] [--scenario current] [--record]

Origins drawn by residents (fixed seed), 08:00, show up and go, the median over the hour, from the query bundle, on one core
(about 50 s for 240). Each origin is searched with at most 1, 2, 3 and the model's 8 rides: a trip "needs" three changes where
the minutes of 8 rides are below those of 3 rides. Trips are weighted by the residents of the destination. "At most one
change" is the best trip of 2 rides. With --record: results/trips/changes_saved.json.
"""

from __future__ import annotations

import argparse
import datetime as dt

import numpy as np

from idf_transit import bundle
from idf_transit.census import load_grid
from idf_transit.isochrones import grid_destinations

CAPS = (45, 60, 90, 120)
NONE = 999  # no trip within the model's two hours


def quantiles(x: np.ndarray, w: np.ndarray, at) -> list[int]:
    i = np.argsort(x, kind="stable")
    c = np.cumsum(w[i])
    return [int(x[i][min(np.searchsorted(c, p * c[-1]), len(x) - 1)]) for p in at]


def minutes(scenario: str, n: int, seed: int) -> tuple[dict[int, np.ndarray], np.ndarray]:
    """rides allowed -> minutes (origins, cells), and the cells' residents."""
    pop = load_grid()["pop"].to_numpy(float)
    c = grid_destinations().geometry
    lat, lon = c.y.to_numpy(), c.x.to_numpy()
    b = bundle.Bundle(bundle.path_for(scenario))  # its own, not bundle.load's: its settings change here
    day = dt.datetime.fromisoformat(b.s["day"]).replace(hour=8)
    origins = np.random.default_rng(seed).choice(len(pop), n, p=pop / pop.sum())
    out = {}
    for k in (1, 2, 3, b.s["max_rides"]):
        b.s["max_rides"] = k
        b.query = b.query_with(b.s["max_walk_min"])
        m = np.stack([b.travel_times(lat[i], lon[i], day, threads=1) for i in origins])
        out[k] = np.where(np.isnan(m), NONE, m).astype(int)
    return out, pop


def summary(m: dict[int, np.ndarray], pop: np.ndarray, cap: int) -> dict:
    most = m[max(m)]
    w = np.broadcast_to(pop, most.shape)
    r = (most <= cap) & (w > 0)
    three = r & (most < m[3])
    total, needing = w[r].sum(), w[three].sum()
    row = {"up_to_min": cap, "three_changes_or_more": needing / total, "two_changes": w[r & (most == m[3]) & (m[3] < m[2])].sum() / total}
    for name, k in (("one_change", 2), ("two_changes", 3)):  # of the trips that need three, against the best with fewer
        there = three & (m[k] < NONE)
        gain, g = (m[k] - most)[there], w[there]
        row |= {f"vs_{name}_exists": g.sum() / needing, f"vs_{name}_longer_by_median": quantiles(gain, g, (.5,))[0],
                f"vs_{name}_longer_by_p90": quantiles(gain, g, (.9,))[0],
                f"vs_{name}_5_min_at_most": g[gain <= 5].sum() / needing}
    return row


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--origins", type=int, default=240)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--scenario", default="current")
    ap.add_argument("--record", action="store_true")
    a = ap.parse_args()
    m, pop = minutes(a.scenario, a.origins, a.seed)
    ks = sorted(m)
    assert all((m[y] <= m[x]).all() for x, y in zip(ks, ks[1:])), "more rides allowed can't be slower"
    rows = [summary(m, pop, cap) for cap in CAPS]
    half = a.origins // 2
    halves = [summary({k: v[s] for k, v in m.items()}, pop, 60) for s in (slice(0, half), slice(half, None))]
    for r in rows:
        print({k: round(float(v), 3) for k, v in r.items()})
    print("60 min, each half of the origins:", [{k: round(float(h[k]), 3) for k in ("three_changes_or_more", "vs_one_change_5_min_at_most")} for h in halves])
    if a.record:
        from idf_transit import results

        hour = next(r for r in rows if r["up_to_min"] == 60)
        print(results.record("trips/changes_saved", {f"60min_{k}": v for k, v in hour.items() if k != "up_to_min"},
                             {"by_cap": rows, "60min_each_half": halves}, scenario=a.scenario, origins=a.origins, seed=a.seed))


if __name__ == "__main__":
    main()
