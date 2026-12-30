"""Check that the Rust search and propagation are byte-identical to R5.

    uv run python scripts/verify_fastraptor.py [--origins 60] [--fuzz 40] [--seed 1] [--workers 6]
    uv run python scripts/verify_fastraptor.py --hard     # hard cases (below)
    IDF_SCENARIO=gpe2031 uv run python scripts/verify_fastraptor.py   # a scenario network (below)

Compared byte for byte:
1. end to end (cases with a real origin): Rust search + Rust propagation vs
   R5's complete TravelTimeComputer (int32 minutes to all 304k grid cells),
   which runs R5's own transit search, so any search difference shows here;
2. transit search: Rust vs R5's FastRaptorWorker on the same request and access
   times (int32 seconds, all departure minutes x all stops), on a sample of the
   real-origin cases (--raptor-sample) and on every random-access case;
3. GPU (if the extension has GPU support): each request's origins in GPU
   batches of up to 64, against the same R5 results.
Cases run in parallel threads (--workers), as R5 runs its own computations.
Cases:
- origins: sampled by population and uniformly over the region, plus a point
  outside the street network;
- parameter sweep: departure times (including past midnight), window length,
  max rides, max trip time, walking speed (float32 rounding), walking limit,
  transit modes, dates (weekend, holidays, first and last day of the feed), all relative to the feed's
  representative Tuesday;
- fuzz: random synthetic access sets (random stops and walk times).
With --hard, other cases instead (fastraptor_identity_hard.json):
- awkward origins: big stations with entrances, airports, islands, parks,
  market and rail land, rural edges, plus a few sampled ones;
- night departures (Noctilien only), windows across midnight, a 180-min
  window (beyond the GPU's 64-minute fast kernel), long time limits;
- extremes: 1 and 12 rides, 2.5 and 8 km/h, 45 and 60 min walks, several
  percentiles at once;
- GPU batches as above.
On a scenario network (IDF_SCENARIO), the question is whether the engine
handles the new lines identically: base cases from every new station and a few
sampled origins, then a few variants (peak and evening, night, short window,
2 rides, slower walking, metro only, rail only), plus a few random-access cases.
Writes outputs/validation/fastraptor_identity.json and exits non-zero on any
mismatch.
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
import time

import numpy as np
import pandas as pd

from idf_transit import config, settings
from idf_transit import fastraptor as fr
from idf_transit.census import load_grid
from idf_transit.config import OUTPUTS
from idf_transit.isochrones import _grid_pointset

try:
    import idf_raptor

    HAS_GPU = bool(idf_raptor.HAS_GPU)
except ImportError:
    HAS_GPU = False

def _feed_days():
    """The feed's representative Tuesday and its first and last service days (cases relative to them survive GTFS
    updates: the 2026-12-08 dates had no service in the 2027-01 feed)."""
    from idf_transit.config import SOURCES
    from idf_transit.network import feed_file, representative_weekday, trips_per_day

    if __name__ != "__main__" and not feed_file().exists():  # imported (tests/test_scripts.py): nothing is built
        return (dt.date(2027, 1, 5),) * 3

    tpd = trips_per_day(SOURCES["gtfs"].path)
    tpd = tpd[tpd > 0]
    return representative_weekday(), tpd.index.min().date(), tpd.index.max().date()


DAY, FIRST_DAY, LAST_DAY = _feed_days()


def _at(days: int, h: int, m: int) -> dt.datetime:
    """h:m, ``days`` after the representative Tuesday (-2: the Sunday before)."""
    return dt.datetime.combine(DAY + dt.timedelta(days=days), dt.time(h, m))


BASE = dict(departure=_at(0, 8, 0), departure_time_window=dt.timedelta(minutes=60),
            max_time=dt.timedelta(minutes=90), max_public_transport_rides=8, speed_walking=4.8)
NON_BUS = ("RAIL", "SUBWAY", "TRAM", "CABLE_CAR", "FUNICULAR", "WALK")


# (lat, lon): places where access, egress or the timetable are unusual
HARD_ORIGINS = {
    "Châtelet-Les Halles": (48.8620, 2.3470), "Gare du Nord": (48.8809, 2.3553),
    "La Défense": (48.8919, 2.2380), "CDG terminal 2": (49.0040, 2.5710), "Orly": (48.7262, 2.3652),
    "Marne-la-Vallée-Chessy": (48.8700, 2.7830), "Île Saint-Louis": (48.8516, 2.3567),
    "Bois de Vincennes": (48.8330, 2.4140), "Dugommier": (48.8390, 2.3893), "Rungis market": (48.7480, 2.3480),
    "Versailles château": (48.8049, 2.1204), "Provins": (48.5600, 3.2990), "Étampes south": (48.4350, 2.1600),
    "Fontainebleau forest": (48.4100, 2.6500), "Gennevilliers port": (48.9380, 2.2850),
}


def hard_cases(sampled: list[tuple[float, float]]) -> list[tuple[str, dict, tuple[float, float]]]:
    origins = list(HARD_ORIGINS.values()) + sampled
    night = dt.timedelta(minutes=180)
    variants = (
        [("hard base", {})]
        + [(f"night {h:02d}:{m:02d}", {"departure": _at(0, h, m), "max_time": night})
           for h, m in [(0, 15), (1, 0), (2, 0), (3, 0), (4, 0)]]
        + [("night Sunday 02:00", {"departure": _at(-2, 2, 0), "max_time": night})]
        + [("across midnight 23:30 +120", {"departure": _at(0, 23, 30), "max_time": night,
                                           "departure_time_window": dt.timedelta(minutes=120)}),
           ("window 180 from 22:00", {"departure": _at(0, 22, 0), "max_time": night,
                                      "departure_time_window": dt.timedelta(minutes=180)}),
           ("max time 240", {"max_time": dt.timedelta(minutes=240)}),
           ("max rides 1", {"max_public_transport_rides": 1}),
           ("max rides 12", {"max_public_transport_rides": 12, "max_time": night}),
           ("walk 2.5 km/h", {"speed_walking": 2.5}), ("walk 8 km/h", {"speed_walking": 8.0}),
           ("max walk 45 min", {"max_time_walking": dt.timedelta(minutes=45)}),
           ("max walk 60 min", {"max_time_walking": dt.timedelta(minutes=60), "max_time": night}),
           ("percentiles 10/50/90", {"percentiles": (10, 50, 90)}),
           ("percentiles 5/25/75/95 at 02:00", {"percentiles": (5, 25, 75, 95), "max_time": night,
                                                "departure": _at(0, 2, 0)})]
    )
    return [(label, over, o) for label, over in variants for o in origins]


def gpu_batches(cases, kept, batch: int = 64) -> list[dict]:
    """Each request's real origins in GPU batches, against their R5 results."""
    ps = _grid_pointset()
    groups: dict[str, list[int]] = {}
    for i, case in enumerate(cases):
        if i in kept:
            groups.setdefault(case[0], []).append(i)
    out = []
    for label, idx in groups.items():
        task0 = kept[idx[0]][0]
        bad, dt_s = [], 0.0
        for s in range(0, len(idx), batch):
            part = idx[s:s + batch]
            preps = [fr.prepare(kept[i][0], ps, kept[i][1], transit_on_gpu=True) for i in part]
            t = time.perf_counter()
            got = fr.travel_times_gpu(preps, task0, ps)
            dt_s += time.perf_counter() - t
            bad += [cases[i][2] for k, i in enumerate(part) if got[k].tobytes() != kept[i][2].tobytes()]
        fr.release_gpu(task0, ps, preps[0])
        out.append({"case": f"GPU batch: {label}", "origins": len(idx), "identical": not bad,
                    "mismatched_origins": bad, "gpu_t": dt_s})
        if bad:
            print(f"GPU batch {label}: {len(idx)} origins, {len(bad)} MISMATCHED", flush=True)
    return out


def sample_origins(n: int, seed: int) -> list[tuple[float, float]]:
    g = load_grid()
    rng = np.random.default_rng(seed)
    w = g["pop"].to_numpy() + g["jobs"].to_numpy()
    by_pop = rng.choice(len(g), n // 2, replace=False, p=w / w.sum())
    uniform = rng.choice(len(g), n - n // 2, replace=False)
    pts = g.geometry.iloc[np.r_[by_pop, uniform]].centroid.to_crs(4326)
    return [(round(p.y, 6), round(p.x, 6)) for p in pts]


def sweep(origins: list[tuple[float, float]]) -> list[tuple[str, dict, tuple[float, float]]]:
    """(label, request overrides, origin) for every case."""
    cases = [("base", {}, o) for o in origins]
    cases.append(("base: outside the street network", {}, (49.6, 0.5)))  # in the Channel
    few = origins[:8]
    variants = (
        [(f"departure {h:02d}:{m:02d}", {"departure": _at(0, h, m)})
         for h, m in [(4, 30), (5, 0), (6, 30), (12, 0), (17, 30), (22, 30), (23, 50)]]
        + [(f"window {w} min", {"departure_time_window": dt.timedelta(minutes=w)}) for w in (1, 5, 15, 120)]
        + [(f"max rides {r}", {"max_public_transport_rides": r}) for r in (1, 2, 3, 4)]
        + [(f"max time {t} min", {"max_time": dt.timedelta(minutes=t)}) for t in (30, 60, 120, 180)]
        + [(f"walk {v} km/h", {"speed_walking": v}) for v in (3.6, 4.0, 4.5, 5.0, 6.0)]
        + [(f"max walk {t} min", {"max_time_walking": dt.timedelta(minutes=t)}) for t in (5, 10, 20)]
        + [(f"modes {'+'.join(m)}", {"modes": m}) for m in
           [("SUBWAY", "WALK"), ("RAIL", "WALK"), ("BUS", "WALK"), ("TRAM", "WALK"), NON_BUS]]
        + [(f"date {d}", {"departure": dt.datetime.combine(d, dt.time(8, 0))})
           for d in _dated()]
    )
    for label, over in variants:
        cases += [(label, over, o) for o in few]
    return cases


def _dated() -> list[dt.date]:
    """First and last day of the feed, the Saturday and Sunday before the Tuesday, Christmas and New Year's Day when
    the feed runs them."""
    days = [FIRST_DAY, DAY - dt.timedelta(days=3), DAY - dt.timedelta(days=2), LAST_DAY]
    for y in {FIRST_DAY.year, LAST_DAY.year}:
        days += [d for d in (dt.date(y, 12, 25), dt.date(y, 1, 1)) if FIRST_DAY <= d <= LAST_DAY]
    return sorted(set(days))


def scenario_cases(new: list[tuple[float, float]], sampled: list[tuple[float, float]]):
    """A new network: base from every new station and a few sampled origins,
    then a few variants on four new stations and two sampled origins."""
    cases = [("base", {}, o) for o in new + sampled]
    few = new[::max(1, len(new) // 4)][:4] + sampled[:2]
    d = lambda h, m: _at(0, h, m)  # noqa: E731
    variants = [("departure 07:00", {"departure": d(7, 0)}), ("departure 18:30", {"departure": d(18, 30)}),
                ("departure 23:40", {"departure": d(23, 40)}),
                ("window 15 min", {"departure_time_window": dt.timedelta(minutes=15)}),
                ("max rides 2", {"max_public_transport_rides": 2}), ("walk 4.0 km/h", {"speed_walking": 4.0}),
                ("modes SUBWAY+WALK", {"modes": ("SUBWAY", "WALK")}), ("modes RAIL+WALK", {"modes": ("RAIL", "WALK")})]
    for label, over in variants:
        cases += [(label, over, o) for o in few]
    return cases


def run_case(over: dict, origin, synthetic=None, raptor: bool = True) -> tuple[dict, list | None]:
    """One case; also returns (task, access, R5 result) for the GPU batches."""
    kw = BASE | over
    task = fr.request(origin, **kw)
    transit = fr.export_transit(task)
    res, keep = {}, None
    if synthetic is not None:
        acc = fr.synthetic_access(*synthetic)
    else:
        acc = fr.access(task)
        res |= end_to_end(task, acc)
        ref = res.pop("_ref")
        if acc is not None and len(acc.stops) > 0:
            keep = [task, acc, ref]
        if acc is None or len(acc.stops) == 0:
            res["status"] = "no origin link" if acc is None else "no stop reached"
            res["identical"] = res["e2e_identical"]
            return res, keep
        if not raptor:  # the end-to-end comparison covers the search
            res |= {"status": "routed", "identical": res["e2e_identical"], "access_stops": int(len(acc.stops))}
            return res, keep
    t = time.perf_counter(); ref = fr.route_r5(task, acc); t_r5 = time.perf_counter() - t
    t = time.perf_counter(); out = fr.route(transit, task, acc); t_rs = time.perf_counter() - t
    same = ref.shape == out.shape and ref.dtype == out.dtype and ref.tobytes() == out.tobytes()
    res |= {"status": "routed", "raptor_identical": bool(same), "shape": list(ref.shape),
            "access_stops": int(len(acc.stops)), "reached_stop_values": int((ref != fr.UNREACHED).sum()),
            "t_r5": t_r5, "t_rust": t_rs}
    res["identical"] = bool(same) and res.get("e2e_identical", True)
    if not same and ref.shape == out.shape:
        diff = np.argwhere(ref != out)
        res["n_diff"] = int(len(diff))
        res["first_diff"] = [int(x) for x in diff[0]] + [int(ref[tuple(diff[0])]), int(out[tuple(diff[0])])]
    return res, keep


def end_to_end(task, acc) -> dict:
    """Full pipeline: Rust search + propagation vs R5's TravelTimeComputer."""
    ps = _grid_pointset()
    t = time.perf_counter(); ref = fr.travel_times_minutes_r5(task, ps); t_r5 = time.perf_counter() - t
    t = time.perf_counter(); got = fr.travel_times_minutes(task, ps, acc); t_rs = time.perf_counter() - t
    same = ref.shape == got.shape and ref.dtype == got.dtype and ref.tobytes() == got.tobytes()
    out = {"e2e_identical": bool(same), "e2e_reached_cells": int((ref != fr.UNREACHED).sum()),
           "e2e_t_r5": t_r5, "e2e_t_rust": t_rs, "_ref": ref}
    if not same and ref.shape == got.shape:
        d = np.argwhere(ref != got)
        out["e2e_n_diff"] = int(len(d))
        out["e2e_first_diff"] = [int(x) for x in d[0]] + [int(ref[tuple(d[0])]), int(got[tuple(d[0])])]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--origins", type=int, default=60)
    ap.add_argument("--fuzz", type=int, default=40)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--hard", action="store_true", help="the hard cases instead (see above)")
    ap.add_argument("--workers", type=int, default=6, help="cases computed in parallel")
    ap.add_argument("--raptor-sample", type=float, default=0.15,
                    help="share of real-origin cases also compared at the transit-search level")
    settings.add_arguments(ap)
    a = ap.parse_args()
    settings.from_arguments(a)

    origins = sample_origins(a.origins, a.seed)
    if a.hard:
        cases = hard_cases(origins[:6])
        a.fuzz = 0
    elif config.SCENARIO != "current":
        # the new stations, 150 m off the station point so that the walk to the
        # platform is part of the case
        from idf_transit import scenarios

        st = scenarios.stations()
        codes = sorted({c for sec in scenarios.sections_for(config.SCENARIO) for c in sec.stations})
        new = [(round(st.loc[c].lat + 0.00135, 6), round(st.loc[c].lon, 6)) for c in codes]
        cases = scenario_cases(new, origins[:8])
        a.fuzz = min(a.fuzz, 4)
        print(f"scenario {config.SCENARIO}: {len(new)} new stations")
    else:
        cases = sweep(origins)
    rng = np.random.default_rng(a.seed + 1)
    n_stops = fr.export_transit(fr.request(None, **BASE)).n_stops
    for i in range(a.fuzz):
        max_min = int(rng.choice([30, 60, 90, 120]))
        over = {"max_time": dt.timedelta(minutes=max_min),
                "max_public_transport_rides": int(rng.integers(1, 9)),
                "departure_time_window": dt.timedelta(minutes=int(rng.choice([1, 10, 60]))),
                "departure": _at(0, int(rng.integers(5, 23)), int(rng.integers(0, 60)))}
        k = int(rng.choice([1, 10, 100, 1000, 5000]))
        stops = rng.choice(n_stops, k, replace=False)
        secs = rng.integers(0, max_min * 60, k)  # below the trip limit, as R5 requires
        cases.append((f"fuzz {i}: {k} random access stops", over, (48.86, 2.35), (stops, secs)))

    sample = np.random.default_rng(a.seed + 2).random(len(cases)) < a.raptor_sample
    t0 = time.perf_counter()

    def one(n: int):
        label, over, origin = cases[n][:3]
        synthetic = cases[n][3] if len(cases[n]) > 3 else None
        res, keep = run_case(over, origin, synthetic, raptor=bool(sample[n]) or synthetic is not None)
        if not res["identical"]:
            print(f"[{n + 1}/{len(cases)}] {label} {origin}: {res.get('status')} MISMATCH", flush=True)
        return {"case": label, "origin": origin, **res}, keep

    from concurrent.futures import ThreadPoolExecutor

    first = one(0)  # serially: loads the network, egress tables and R5's walking tables
    with ThreadPoolExecutor(max(1, a.workers)) as pool:
        results = [first] + list(pool.map(one, range(1, len(cases))))
    rows = [r for r, _ in results]
    kept = {n: k for n, (_, k) in enumerate(results) if k is not None} if HAS_GPU else {}
    print(f"{len(cases)} cases in {time.perf_counter() - t0:.0f} s ({a.workers} workers)", flush=True)
    batches = gpu_batches(cases, kept) if kept else []
    kept.clear()
    df = pd.DataFrame(rows)
    raptor = df[df.raptor_identical.notna()] if "raptor_identical" in df else df.iloc[:0]
    e2e = df[df.e2e_identical.notna()]
    print(f"\n{len(df)} cases, {int((~df.identical).sum())} with a mismatch")
    print(f"1. end to end: {len(e2e)} cases, {int((~e2e.e2e_identical.astype(bool)).sum())} mismatches, "
          f"{len(e2e) * 304239:,} cell values ({int(e2e.e2e_reached_cells.sum()):,} reached); "
          f"median {e2e.e2e_t_r5.median():.3f}s R5 vs {e2e.e2e_t_rust.median():.3f}s Rust")
    if len(raptor):
        print(f"2. transit search: {len(raptor)} cases, {int((~raptor.raptor_identical.astype(bool)).sum())} "
              f"mismatches, {int(raptor['shape'].map(np.prod).sum()):,} values "
              f"({int(raptor.reached_stop_values.sum()):,} reached)")
    if batches:
        print(f"3. GPU: {len(batches)} requests, {sum(b['origins'] for b in batches)} origins in batches, "
              f"{sum(not b['identical'] for b in batches)} with a mismatch against R5")
    print(f"total {time.perf_counter() - t0:.0f} s")
    summary = df.groupby(df.case.str.replace(r" \d+:.*$| \d.*$", "", regex=True))["identical"].agg(["size", "all"])
    print(summary.to_string())
    suffix = ("_hard" if a.hard else "") + ("" if config.SCENARIO == "current" else f"_{config.SCENARIO}")
    out = OUTPUTS / "validation" / f"fastraptor_identity{suffix}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(pd.concat([df, pd.DataFrame(batches)]).to_json(orient="records", indent=1))
    print(f"\n→ {out}")
    sys.exit(0 if df.identical.all() and all(b["identical"] for b in batches) else 1)


if __name__ == "__main__":
    from idf_transit.config import r5_board_wait

    with r5_board_wait():  # against R5: its 60 s boarding wait (ticket #52)
        main()
