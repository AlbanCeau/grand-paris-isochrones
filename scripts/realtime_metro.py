"""Rebuild the metro's trains from a recording of PRIM's real-time feed, and set them beside the day's timetable.

    uv run python scripts/realtime_metro.py 2026-12-22 [--start 7.25 --end 10.75]      # hours

Ticket #61. The metro's feed gives predictions only, never a scheduled time and never an observed one, and its journey
ids are not the GTFS ones. So no delay of a train can be read: what compares is trains per stop, headways, the wait of
a rider coming at random, and ride times between the same stations.

A passage is the last prediction seen for a train at a stop. An id whose time at a stop jumps on by over 4 min, its
earlier passage being due, is split in two trains. Passages a few seconds apart are kept: on line 9 they are always two
consecutive ids, so two trains running close, blurred. An id can still stand for two trains at once: a line where under COUNTED of the timetable's trains are found is
flagged, its headways say more about the feed than about the line. So is a line whose predictions hardly ever change: it
repeats its timetable (line 14).

The predictions are cached in data/cache/realtime/. Results: results/realtime_metro/<date>.json.
"""

from __future__ import annotations

import argparse
import datetime as dt

import numpy as np
import pandas as pd

from idf_transit import results
from idf_transit.metro_feed import passages, predictions, timetable

COUNTED = 0.85  # share of the timetable's trains found, under which a line is flagged
FUZZ = 25.0  # s, spread of a passage time: the misfit between neighbouring stations, 17 to 33 s by line (2026-12-22)


def waits(d: pd.DataFrame, a: float, b: float) -> pd.DataFrame:
    """Per line, the median stop: trains, headway, and the wait of a rider coming at a random moment."""
    rows = []
    for (line, sid), g in d[d.a.between(a, b)].groupby(["line", "sid"]):
        t = np.sort(g.a.to_numpy())
        if len(t) < 7:
            continue
        x = np.arange(t[0] + 1, t[-1], 10.0)
        w = t[np.searchsorted(t, x)] - x
        rows.append((line, sid, len(t), np.median(np.diff(t)), w.mean(), np.percentile(w, 95)))
    return pd.DataFrame(rows, columns=["line", "sid", "trains", "headway", "wait", "wait95"]).set_index(["line", "sid"])


def near(v: np.ndarray, w: np.ndarray) -> np.ndarray:
    """From each time of ``v`` to the nearest of ``w`` (sorted), in seconds."""
    i = np.clip(np.searchsorted(w, v), 1, len(w) - 1)
    return np.minimum(abs(w[i] - v), abs(w[i - 1] - v))


def rides(o: pd.DataFrame, t: pd.DataFrame, n: int, a: float, b: float) -> pd.DataFrame:
    """Ride between stations ``n`` apart, a row per pair: the shift that best lays the passages at one on those at the
    other. The ids are not used: they slide from a train to another, and make long rides look up to 16% too fast."""
    q = t.sort_values(["line", "trip", "seq"])
    g = q.groupby(["line", "trip"])
    q = q.assign(to=g.sid.shift(-n), r=g.a.shift(-n) - q.a).dropna(subset=["to"])
    q = q[q.a.between(a, b)].groupby(["line", "sid", "to"]).r.agg(timetable="median", k="size").query("k > 40")
    at = {k: np.sort(x.to_numpy()) for k, x in o.groupby(["line", "sid"]).a}
    rows = []
    for (line, x, y), tt in q.timetable.items():
        v, w = at.get((line, x), np.array([])), at.get((line, y), np.array([]))
        v = v[(v >= a) & (v <= b)]
        if len(v) < 15 or len(w) < 15:
            continue
        shifts = np.arange(0.6 * tt, 1.6 * tt, 3.0)
        off = np.array([np.minimum(near(v + z, w), 90).mean() for z in shifts])
        rival = off[abs(shifts - shifts[off.argmin()]) > 50]
        rows.append((line, x, y, shifts[off.argmin()], tt, off.min(), rival.min() if len(rival) else np.nan))
    return pd.DataFrame(rows, columns=["line", "sid", "to", "seen", "timetable", "misfit", "rival"])


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("date", type=dt.date.fromisoformat)
    p.add_argument("--start", type=float, default=7.25)
    p.add_argument("--end", type=float, default=10.75)
    x = p.parse_args()
    a, b = x.start * 3600, x.end * 3600
    calls = predictions(x.date)
    o, t = passages(calls), timetable(x.date)
    fuzzy = t.assign(a=t.a + np.random.default_rng(1).normal(0, FUZZ, len(t)))
    w = waits(o, a, b).join(waits(t, a, b), how="inner", rsuffix="_tt").join(
        waits(fuzzy, a, b)[["wait", "wait95"]], rsuffix="_fuzz").groupby("line").median()
    s = rides(o, t, 3, a, b).groupby("line").agg(seen=("seen", "sum"), timetable=("timetable", "sum"),
                                                 misfit=("misfit", "median"), rival=("rival", "median"))
    w["found"] = w.trains / w.trains_tt
    w["ride_pct"] = 100 * (s.seen / s.timetable - 1)
    w["ride_clear"] = s.rival - s.misfit >= 8  # else another shift fits about as well
    c = calls.sort_values(["line", "trip", "sid", "now"])
    w["unchanged"] = (c.groupby(["line", "trip", "sid"]).t.diff().abs().dropna() < 1).groupby(c.line).mean()
    w["note"] = np.where(w.unchanged > 0.9, "copies the timetable", np.where(w.found < COUNTED, "trains missing", ""))
    ok = w[w.note == ""]
    rode = ok[ok.ride_clear.eq(True)]
    head = {"lines": len(w), "usable_lines": len(ok), "median_trains_found": ok.found.median(),
            "median_extra_wait_s": (ok.wait - ok.wait_tt).median(),
            "median_extra_wait_beyond_fuzz_s": (ok.wait - ok.wait_fuzz).median(),
            "median_extra_wait95_s": (ok.wait95 - ok.wait95_tt).median(),
            "median_extra_wait95_beyond_fuzz_s": (ok.wait95 - ok.wait95_fuzz).median(),
            "ride_lines": len(rode), "median_ride_pct": rode.ride_pct.median(),
            "min_ride_pct": rode.ride_pct.min(), "max_ride_pct": rode.ride_pct.max()}
    w = w.loc[sorted(w.index, key=lambda n: (int(n.rstrip("B")), n))]
    print(w.assign(found=100 * w.found, unchanged=100 * w.unchanged).round(0).to_string())
    print({k: round(float(v), 2) for k, v in head.items()})
    results.record(f"realtime_metro/{x.date}", head, {"lines": w.reset_index()}, window_h=[x.start, x.end])


if __name__ == "__main__":
    main()
