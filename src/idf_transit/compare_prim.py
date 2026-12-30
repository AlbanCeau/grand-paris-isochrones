"""The model beside IDFM's journey planner (PRIM) on random trips of today's network: ``idf-transit compare-prim``.

A trip goes from a cell drawn by residents to a cell drawn by residents and jobs, 20 to 90 min away in the model, and leaves at a random
minute from 8:00 to 8:59 of the network's day. One request each. Two times are compared, both to the earliest arrival:

- **leaving at that minute**, the wait included,
- **the trip itself**, for a rider who leaves home at the last moment: from the departure PRIM gives, and in the model from the latest
  minute that arrives at the same time.

The model counts whole minutes. PRIM is a reference, not the truth: it has its own walks and margins at each change (methodology.md), so
a gap shows where to look, not who is wrong. The trips drawn are kept, and PRIM's answers too (data/cache/prim/): after a change to the
model, the same trips are compared again without a request. None of it is in the repository.

``scripts/validate_prim_timed.py`` asks several minutes of each pair, half of them where leaving on time gains most. It shares this code.
"""

from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from . import bundle, prim
from .config import OUTPUTS, ROOT

MAX_WALK_MIN = 30  # a trip entirely on foot longer than this isn't PRIM's best: the model's limit on a walk
HOUR = dt.time(8, 0)
KEY = "a free key from https://prim.iledefrance-mobilites.fr, in the file .env at the root of the repository: PRIM_API_KEY=..."


def per_minute(b, lat: float, lon: float, start: dt.datetime, n: int) -> np.ndarray:
    """(n, cells) whole minutes for departures at start + 0..n-1 min (a 1-minute window each:
    R5's per-minute times, as the window's iterations), NaN unreached."""
    s0 = b.s
    b.s = dict(s0, window_min=1)
    try:
        return np.stack([b.travel_times(lat, lon, start + dt.timedelta(minutes=k)) for k in range(n)])
    finally:
        b.s = s0


def trip_duration(t: np.ndarray, k: int) -> float:
    """The timed duration of the trip caught leaving at minute k: the time at the latest minute
    arriving at the same (whole) minute. ``t``: one cell's per-minute times."""
    if np.isnan(t[k]):
        return np.nan
    arr, j = k + t[k], k
    while j + 1 < len(t) and not np.isnan(t[j + 1]) and j + 1 + t[j + 1] == arr:
        j += 1
    return t[j]


def model_times(b, lat: float, lon: float, cell: int, when: dt.datetime, most: int = 60) -> tuple[float, float]:
    """(leaving at ``when``, the trip itself), as ``trip_duration`` over the next ``most`` minutes, computed only as far as needed."""
    t = [per_minute(b, lat, lon, when, 1)[0, cell]]
    while not np.isnan(t[-1]) and len(t) - 1 + t[-1] == t[0] and len(t) < most:
        t.append(per_minute(b, lat, lon, when + dt.timedelta(minutes=len(t)), 1)[0, cell])
    return t[0], trip_duration(np.array(t), 0)


def prim_times(answer: dict, when: dt.datetime) -> tuple[float, float, dt.datetime | None, str]:
    """(leaving at ``when``, the trip itself, the arrival, the lines) of PRIM's earliest arrival. NaN without one."""
    best = None
    for j in answer.get("journeys", []):
        rides = any(s.get("type") == "public_transport" for s in j.get("sections", []))
        if not rides and j["duration"] / 60 > MAX_WALK_MIN:
            continue
        arrival = dt.datetime.strptime(j["arrival_date_time"], "%Y%m%dT%H%M%S")
        if best is None or arrival < best[0]:
            best = (arrival, dt.datetime.strptime(j["departure_date_time"], "%Y%m%dT%H%M%S"), prim._route(j))
    if not best:
        return np.nan, np.nan, None, answer.get("error", {}).get("id", "none")
    return (best[0] - when).total_seconds() / 60, (best[0] - best[1]).total_seconds() / 60, best[0], best[2]


def choose_pairs(b, n: int, rng: np.random.Generator, day: dt.date, gain: bool = False) -> pd.DataFrame:
    """Origins by residents, destinations by residents + jobs among the cells 20 to 90 min away.
    ``gain``: every other pair where timing the departure gains the model 5 min or more."""
    from .census import load_grid
    from .isochrones import grid_destinations

    grid = load_grid()
    pop, w = grid["pop"].to_numpy(float), (grid["pop"] + grid["jobs"]).to_numpy(float)
    pts = grid_destinations()
    lat, lon = pts.geometry.y.to_numpy(), pts.geometry.x.to_numpy()
    dep = dt.datetime.combine(day, HOUR)
    rows = []
    for o in rng.choice(len(grid), min(4 * n, int((pop > 0).sum())), replace=False, p=pop / pop.sum()):
        if len(rows) == n:
            break
        med = b.travel_times(lat[o], lon[o], dep)
        ok = (med >= 20) & (med <= 90) & (w > 0)
        kind = {}
        if gain:
            timed = b.travel_times(lat[o], lon[o], dep, timed=True)
            kind = {"kind": "gain>=5" if len(rows) % 2 == 0 else "random"}
            if len(rows) % 2 == 0:
                ok &= med - timed >= 5
        if not ok.any():
            continue
        p = np.where(ok, w, 0)
        d = rng.choice(len(grid), p=p / p.sum())
        rows.append(kind | {"o_cell": int(o), "d_cell": int(d),
                            "o_lat": round(lat[o], 6), "o_lon": round(lon[o], 6),
                            "d_lat": round(lat[d], 6), "d_lon": round(lon[d], 6), "model_hour_untimed": float(med[d])}
                    | ({"model_hour_timed": float(timed[d])} if gain else {}))
    return pd.DataFrame(rows)


def _shown(path: Path) -> str:
    return f"{path.relative_to(ROOT)}" if path.is_relative_to(ROOT) else f"{path}"


def _ask(key: str | None, r, when: dt.datetime) -> dict | None:
    """PRIM's answer. None if this request alone failed. Stops where the next ones would fail too: what is answered is kept."""
    ends = (r.o_lat, r.o_lon), (r.d_lat, r.d_lon)
    try:
        answer = prim.journeys(key, *ends, when)
    except requests.RequestException as e:
        code = e.response.status_code if e.response is not None else None
        if code in (401, 403):
            sys.exit(f"PRIM refuses the key (HTTP {code}). It takes {KEY}")
        if code == 429:
            sys.exit("PRIM's quota is used up. The answers so far are kept: run the same command again tomorrow.")
        print(f"trip {r.Index + 1}: no answer from PRIM ({code or type(e).__name__})")
        return None
    if answer.get("error", {}).get("id") == "date_out_of_bounds":
        prim._cache_path(prim._params(*ends, when)).unlink(missing_ok=True)  # true today only
        sys.exit(f"PRIM has no timetable for {when:%Y-%m-%d}, the network's day: it answers for the coming weeks only.\n"
                 "To compare on today's data: idf-transit download --latest, then idf-transit bundle.")
    return answer


def run(trips: int = 100, seed: int = 1, most: int = 100, dry_run: bool = False) -> pd.DataFrame | None:
    """The command: the trips drawn or read again, PRIM asked for those it hasn't answered, the comparison printed and written."""
    if not bundle.exists("current"):
        sys.exit("Today's network isn't built yet: idf-transit isochrones-live, or idf-transit bundle.")
    b = bundle.load("current")
    out = OUTPUTS / "validation" / f"compare_prim_{b.day:%Y%m%d}_seed{seed}_n{trips}.csv"
    drawn = out.with_suffix(".trips.csv")
    if drawn.exists():
        df = pd.read_csv(drawn)
    else:
        rng = np.random.default_rng(seed)
        print(f"Drawing {trips} trips...", flush=True)
        df = choose_pairs(b, trips, rng, b.day)
        df["minute"] = rng.integers(0, 60, len(df))
        drawn.parent.mkdir(parents=True, exist_ok=True)
        df.to_csv(drawn, index=False)
    start = dt.datetime.combine(b.day, HOUR)
    at = [start + dt.timedelta(minutes=int(m)) for m in df.minute]
    todo = sum(not prim.is_cached((r.o_lat, r.o_lon), (r.d_lat, r.d_lon), t) for r, t in zip(df.itertuples(), at, strict=True))
    print(f"{len(df)} trips on {b.day}, {todo} requests to PRIM, {len(df) - todo} already answered.", flush=True)
    if dry_run:
        return None
    if todo > most:
        sys.exit(f"More than {most} requests: fewer --trips, or a higher --max-requests.")
    key = prim.api_key()
    if todo and not key:
        sys.exit(f"PRIM asks for a key: {KEY}")
    rows = []
    for r, t in zip(df.itertuples(), at, strict=True):
        if (answer := _ask(key, r, t)) is None:
            continue
        leaving, trip, _, route = prim_times(answer, t)
        model = model_times(b, r.o_lat, r.o_lon, int(r.d_cell), t)
        rows.append({"trip": r.Index + 1, "from": f"{r.o_lat:.5f}, {r.o_lon:.5f}", "to": f"{r.d_lat:.5f}, {r.d_lon:.5f}", "leaves": f"{t:%H:%M}",
                     "model": model[0], "prim": leaving, "model_trip": model[1], "prim_trip": trip, "prim_route": route})
        if len(rows) % 10 == 0:
            print(f"{len(rows)}/{len(df)}", flush=True)
    q = pd.DataFrame(rows)
    q.to_csv(out, index=False)
    print(report(q))
    print(f"\nEvery trip: {_shown(out)}")
    return q


def report(q: pd.DataFrame) -> str:
    """The gaps, model less PRIM, and the largest."""
    ok = q.dropna(subset=["model", "prim", "model_trip", "prim_trip"]) if len(q) else q
    if not len(ok):
        return "\nNo trip with a time on both sides."
    lines = [f"\n{len(ok)} trips of {len(q)} with a time on both sides. Model less PRIM, in minutes: under 0, the model is faster.\n",
             f"{'':24}{'median':>8}{'average gap':>13}{'within 3 min':>14}{'within 5 min':>14}"]
    for name, m, p in (("leaving at that minute", "model", "prim"), ("the trip itself", "model_trip", "prim_trip")):
        d = ok[m] - ok[p]
        lines.append(f"{name:24}{d.median():>+8.1f}{d.abs().mean():>13.1f}{(d.abs() <= 3).mean():>14.0%}{(d.abs() <= 5).mean():>14.0%}")
    big = ok.assign(gap=(ok.model - ok.prim).round(1)).sort_values("gap", key=abs, ascending=False).head(10)
    lines += ["\nThe largest gaps, leaving at that minute:",
              big[["trip", "from", "to", "leaves", "model", "prim", "gap", "prim_route"]].round(1).to_string(index=False)]
    return "\n".join(lines)
