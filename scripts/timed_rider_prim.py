"""TR2 (NOTES.md, 2026-12-21): the timed rider, riding PRIM's own plans on the model's timetable and change times.

    uv run python scripts/timed_rider_prim.py [--date 2027-01-05] [--seed 21] [--pairs 60] [--per-pair 5]

The PRIM answers of scripts/validate_prim_timed.py (cached, no request). For each request, PRIM's best journey is the
plan: its lines, its boarding and alighting stops. It is ridden twice on the day's timetable (the corrected feed's
stop_times, the same trips as the model's network):
- **replica**, PRIM reverse-engineered: PRIM's own walks, and at each change PRIM's margin (results/prim_margins:
  IDFM's declared time for the stop pair as published, else the walk plus 2 min, 2 min at a same stop). Where it
  lands on PRIM's arrival, the ride and the timetable are PRIM's; where not, the gap is the timetable or the rule.
- **timed rider**, the user's rule: leaves the start the model's walk (and the boarding wait) before the planned first
  departure, 3 min earlier if the next trip of that line at that stop is 15 min or more later; at each change, the
  model's change time (the bundle's transfer, which holds IDFM's declared time only where the model uses it, plus
  the boarding wait), then the first trip of the planned line at the planned stop that reaches the planned stop
  (earlier than planned when the change is shorter); the model's walk to the destination.
Each change's PRIM walk is set beside the model's change time without the boarding wait: a pair where one differs
by more than 1 min is set apart (TR2's exception, the user's disagreement on change times).
Writes results/timed_prim/timed_rider_<date>.json (headline and per-pair table) and outputs/validation/
timed_rider_<date>.csv (per request).
"""

from __future__ import annotations

import argparse
import datetime as dt
import zipfile

import numpy as np
import pandas as pd

from idf_transit import bundle, prim, results
from idf_transit.config import OUTPUTS, ROOT, board_wait_s
from idf_transit.network import gtfs_path, stop_index

HOUR = dt.time(8, 0)
MAX_WALK_MIN = 30  # as validate_prim_timed: a walk-only answer longer than this is not PRIM's best
SAME_STOP_S = 120  # PRIM's margin at a same stop (results/prim_margins)
UNDECLARED_MARGIN_S = 120  # PRIM's margin over its walk where IDFM declares nothing (rail and metro, +2 min)
EARLY_S = 180  # the timed rider's margin at the start, before a line whose next trip is 15+ min away
EARLY_HEADWAY_S = 15 * 60
SET_APART_S = 60  # TR2: a change whose PRIM walk and model time differ by more


def _t(s: str) -> dt.datetime:
    return dt.datetime.strptime(s, "%Y%m%dT%H%M%S")


def _sid(x: str) -> str:
    return x.removeprefix("stop_point:")


def best(resp: dict) -> dict | None:
    """PRIM's best journey, as validate_prim_timed chooses it (earliest arrival, long walks only left out)."""
    out = None
    for j in resp.get("journeys", []):
        pt = any(s.get("type") == "public_transport" for s in j.get("sections", []))
        if not pt and j["duration"] / 60 > MAX_WALK_MIN:
            continue
        if out is None or _t(j["arrival_date_time"]) < _t(out["arrival_date_time"]):
            out = j
    return out


def plan(j: dict) -> dict | None:
    """The journey as legs (line, from, to, PRIM's times) and the walks between them; None for a walk."""
    ss = j["sections"]
    pt = [i for i, s in enumerate(ss) if s["type"] == "public_transport"]
    if not pt:
        return None
    legs = []
    for i in pt:
        s = ss[i]
        line = next((x["id"] for x in s.get("links", []) if x["type"] == "line"), None)
        legs.append(dict(route=line.removeprefix("line:") if line else None, code=s["display_informations"].get("code"),
                         frm=_sid(s["from"]["id"]), to=_sid(s["to"]["id"]),
                         dep=_t(s["departure_date_time"]), arr=_t(s["arrival_date_time"])))
    walk = lambda part: sum(s["duration"] for s in part if s["type"] in ("street_network", "transfer", "crow_fly"))  # noqa: E731
    return dict(legs=legs, access_s=walk(ss[:pt[0]]), egress_s=walk(ss[pt[-1] + 1:]),
                change_walk_s=[walk(ss[a + 1:b]) for a, b in zip(pt, pt[1:])],
                dep=_t(j["departure_date_time"]), arr=_t(j["arrival_date_time"]))


class Timetable:
    """The day's trips at a set of stops: for a route and two stops, the trips in departure order."""

    def __init__(self, feed, day: dt.date, stops: set[str], routes: set[str]):
        z = zipfile.ZipFile(feed)
        rd = lambda n, **k: pd.read_csv(z.open(n), dtype=str, **k)  # noqa: E731
        d = day.strftime("%Y%m%d")
        cal, cd = rd("calendar.txt"), rd("calendar_dates.txt")
        on = set(cal[(cal[day.strftime("%A").lower()] == "1") & (cal.start_date <= d) & (cal.end_date >= d)].service_id)
        on |= set(cd[(cd.date == d) & (cd.exception_type == "1")].service_id)
        on -= set(cd[(cd.date == d) & (cd.exception_type == "2")].service_id)
        trips = rd("trips.txt", usecols=["trip_id", "route_id", "service_id"])
        trips = trips[trips.service_id.isin(on) & trips.route_id.isin(routes)][["trip_id", "route_id"]]
        keep = set(trips.trip_id)
        st = pd.concat(ch[ch.stop_id.isin(stops) & ch.trip_id.isin(keep)] for ch in pd.read_csv(
            z.open("stop_times.txt"), dtype=str, chunksize=2_000_000,
            usecols=["trip_id", "stop_id", "stop_sequence", "arrival_time", "departure_time", "pickup_type", "drop_off_type"]))
        sec = lambda c: c.str.split(":", expand=True).astype(float) @ np.array([3600, 60, 1])  # noqa: E731
        st = st.dropna(subset=["departure_time"]).assign(
            seq=lambda x: x.stop_sequence.astype(int), dep=lambda x: sec(x.departure_time), arr=lambda x: sec(x.arrival_time))
        self.st = st.merge(trips, on="trip_id")
        self.midnight = dt.datetime.combine(day, dt.time())
        self._cache: dict = {}

    def runs(self, route: str, frm: str, to: str) -> pd.DataFrame:
        """(dep at frm, arr at to) of the route's trips that serve frm then to, by departure."""
        k = (route, frm, to)
        if k not in self._cache:
            s = self.st[self.st.route_id == route]
            a = s[(s.stop_id == frm) & (s.pickup_type.fillna("0") != "1")][["trip_id", "seq", "dep"]]
            b = s[(s.stop_id == to) & (s.drop_off_type.fillna("0") != "1")][["trip_id", "seq", "arr"]]
            m = a.merge(b, on="trip_id", suffixes=("_a", "_b"))
            self._cache[k] = m[m.seq_a < m.seq_b][["dep", "arr"]].sort_values("dep").reset_index(drop=True)
        return self._cache[k]

    def board(self, leg: dict, ready_s: float) -> tuple[float, float] | None:
        """The first trip of the leg's line leaving its stop at ready_s or later: (dep, arr) seconds after midnight."""
        r = self.runs(leg["route"], leg["frm"], leg["to"])
        i = np.searchsorted(r.dep.to_numpy(), ready_s, side="left")
        return (float(r.dep[i]), float(r.arr[i])) if i < len(r) else None

    def s(self, t: dt.datetime) -> float:
        return (t - self.midnight).total_seconds()


class Model:
    """The model's walks and change times, from the current bundle."""

    def __init__(self):
        self.b = bundle.load("current")
        self.ids = stop_index()
        tr = self.b.folder / f"transit-{self.b.day:%Y%m%d}"
        self.off = np.load(tr / "street_transfer_offsets.npy")
        self.flat = np.load(tr / "street_transfers.npy").reshape(-1, 2)
        self.mm = self.b.walk_mm

    def change_s(self, frm: str, to: str) -> float | None:
        """The model's change time without the boarding wait (seconds): 0 at a same stop, None if not linked."""
        if frm == to:
            return 0.0
        a, b = self.ids.get(frm), self.ids.get(to)
        if a is None or b is None:
            return None
        row = self.flat[self.off[a] // 2:self.off[a + 1] // 2]
        hit = row[row[:, 0] == b]
        return float(hit[0, 1]) / self.mm if len(hit) else None

    def access_s(self, lat: float, lon: float, stop: str) -> float | None:
        acc = self.b._access(lat, lon)
        i = self.ids.get(stop)
        if acc is None or i is None:
            return None
        stops, secs = np.asarray(acc[0]), np.asarray(acc[1])
        hit = secs[stops == i]
        return float(hit.min()) if len(hit) else None

    def egress_s(self, cell: int, stop: str) -> float | None:
        stops, secs = self.b._egress(cell)
        i = self.ids.get(stop)
        hit = secs[stops == i] if i is not None else []
        return float(np.min(hit)) if len(hit) else None


def declared(feed) -> dict[tuple[str, str], float]:
    """IDFM's declared change times as published (the raw feed's transfers.txt): PRIM's plan."""
    from idf_transit.config import SOURCES

    t = pd.read_csv(zipfile.ZipFile(SOURCES["gtfs"].path).open("transfers.txt"), dtype=str)
    return {(f, to): float(s) for f, to, s in zip(t.from_stop_id, t.to_stop_id, t.min_transfer_time)}


def ride(p: dict, tt: Timetable, start_s: float, first_ready_s: float, change_s, egress_s: float):
    """Ride the plan's lines: board the first trip of each at or after the ready time. (arrival s, None) or
    (None, why)."""
    ready = first_ready_s
    arr = None
    for k, leg in enumerate(p["legs"]):
        if k:
            c = change_s(k)
            if c is None:
                return None, "no change"
            ready = arr + c
        got = tt.board(leg, ready)
        if got is None:
            return None, "no trip"
        arr = got[1]
    return arr + egress_s, None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="2027-01-05")
    ap.add_argument("--seed", type=int, default=21)
    ap.add_argument("--pairs", type=int, default=60)
    ap.add_argument("--per-pair", type=int, default=5)
    a = ap.parse_args()
    day = dt.date.fromisoformat(a.date)
    pairs = pd.read_csv(OUTPUTS / "validation" / f"prim_timed_{day:%Y%m%d}_seed{a.seed}_n{a.pairs}.pairs.csv")
    step = 60 // a.per_pair
    start = dt.datetime.combine(day, HOUR)

    reqs = []
    for i, r in pairs.iterrows():
        for k in range(a.per_pair):
            m = int(r.offset) + step * k
            j = best(prim.journeys(None, (r.o_lat, r.o_lon), (r.d_lat, r.d_lon), start + dt.timedelta(minutes=m)))
            reqs.append((i, m, j, plan(j) if j else None))
    plans = [p for *_, p in reqs if p]
    stops = {x for p in plans for leg in p["legs"] for x in (leg["frm"], leg["to"])}
    routes = {leg["route"] for p in plans for leg in p["legs"]}
    feed = gtfs_path()
    print(f"{len(reqs)} requests, {len(plans)} with transit, {len(stops)} stops, {len(routes)} lines; reading {feed.name}")
    tt = Timetable(feed, day, stops, routes)
    model = Model()
    dec = declared(feed)
    bw = board_wait_s()

    rows = []
    for i, m, j, p in reqs:
        r = pairs.loc[i]
        row = dict(pair=i, kind=r.kind, minute=m, prim_route=prim._route(j) if j else None)
        if p is None:
            rows.append(row | dict(status="walk" if j else "no answer"))
            continue
        legs = p["legs"]
        row |= dict(prim_trip=(p["arr"] - p["dep"]).total_seconds() / 60, prim_dep=tt.s(p["dep"]) / 60,
                    prim_arr=tt.s(p["arr"]) / 60, n_changes=len(legs) - 1)
        # the changes: PRIM's walk beside the model's time
        model_c = [model.change_s(a_["to"], b_["frm"]) for a_, b_ in zip(legs, legs[1:])]
        diffs = [None if c is None else c - w for c, w in zip(model_c, p["change_walk_s"])]
        row["change_diff_max_s"] = max((abs(d) for d in diffs if d is not None), default=0.0)
        row["changes"] = "; ".join(f"{a_['code']}>{b_['code']} {a_['to']}->{b_['frm']} prim {w:.0f}s model "
                                   + ("none" if c is None else f"{c:.0f}s")
                                   for a_, b_, w, c in zip(legs, legs[1:], p["change_walk_s"], model_c))
        row["set_apart"] = any(d is None or abs(d) > SET_APART_S for d in diffs)

        # replica: PRIM's walks and margins
        def prim_change(k):
            a_, b_ = legs[k - 1], legs[k]
            w = p["change_walk_s"][k - 1]
            if a_["to"] == b_["frm"]:
                return dec.get((a_["to"], b_["frm"]), max(w, 0) + SAME_STOP_S)
            return dec.get((a_["to"], b_["frm"]), w + UNDECLARED_MARGIN_S)
        arr, why = ride(p, tt, tt.s(p["dep"]), tt.s(p["dep"]) + p["access_s"], prim_change, p["egress_s"])
        row["replica_arr"] = None if arr is None else arr / 60
        row["replica_why"] = why

        # the timed rider: the model's walks and change times
        acc = model.access_s(r.o_lat, r.o_lon, legs[0]["frm"])
        egr = model.egress_s(int(r.d_cell), legs[-1]["to"])
        first = tt.board(legs[0], tt.s(legs[0]["dep"]) - 30)  # PRIM's first trip in the timetable
        row["first_trip_found"] = first is not None and abs(first[0] - tt.s(legs[0]["dep"])) <= 60
        if acc is None or egr is None or first is None:
            row["status"] = "model walk missing" if first is not None else "first trip missing"
            rows.append(row)
            continue
        nxt = tt.board(legs[0], first[0] + 1)
        early = EARLY_S if nxt is None or nxt[0] - first[0] >= EARLY_HEADWAY_S else 0
        leave = first[0] - bw - acc - early
        arr, why = ride(p, tt, leave, first[0],
                        lambda k: (None if (c := model_c[k - 1]) is None else c + bw), egr)
        row |= dict(status=why or "ok", model_access_s=acc, prim_access_s=p["access_s"], model_egress_s=egr,
                    prim_egress_s=p["egress_s"], early_s=early, rider_leave=leave / 60,
                    rider_arr=None if arr is None else arr / 60,
                    rider_trip=None if arr is None else (arr - leave) / 60)
        rows.append(row)

    q = pd.DataFrame(rows)
    out = OUTPUTS / "validation" / f"timed_rider_{day:%Y%m%d}.csv"
    q.to_csv(out, index=False)
    report(q, day, a)
    print(f"→ {out.relative_to(ROOT)}")


def report(q: pd.DataFrame, day: dt.date, a) -> None:
    t = q[q.prim_trip.notna()]
    rep = t[t.replica_arr.notna()]
    d = rep.replica_arr - rep.prim_arr
    head = {"requests": len(q), "with_transit": len(t),
            "replica_rides": len(rep), "replica_exact_share": float((d.abs() < 0.5).mean()),
            "replica_within_2min_share": float((d.abs() <= 2).mean()), "replica_median_gap_min": float(d.median())}
    print(f"\n{len(q)} requests, {len(t)} with transit. Replica (PRIM's walks and margins on the timetable): "
          f"{len(rep)} ridden, arrival as PRIM's in {(d.abs() < 0.5).mean():.0%}, within 2 min "
          f"{(d.abs() <= 2).mean():.0%}, median {d.median():+.1f} min")
    ok = t[t.status == "ok"].copy()
    ok["gap"] = ok.rider_trip - ok.prim_trip
    print(f"timed rider: {len(ok)} ridden ({t.status.value_counts().to_dict()})")
    # per pair: the median over the distinct trips PRIM caught (by PRIM's arrival), as validate_prim_timed
    per = (ok.drop_duplicates(["pair", "prim_arr"]).groupby("pair")
           .agg(kind=("kind", "first"), gap=("gap", "median"), rider=("rider_trip", "median"), prim=("prim_trip", "median"),
                set_apart=("set_apart", "any"), route=("prim_route", "first")))
    # a pair set apart if any of its requests' changes is
    per["set_apart"] = ok.groupby("pair").set_apart.any().reindex(per.index)
    kept, apart = per[~per.set_apart], per[per.set_apart]
    mabs = float(kept.gap.abs().median()) if len(kept) else float("nan")
    verdict = "right" if mabs < 2 else "wrong"
    print(f"per pair: {len(per)} pairs, {len(apart)} set apart (a change differing by > 1 min), {len(kept)} kept")
    print(f"TR2 on the kept pairs: median |gap| {mabs:.2f} min (median gap {kept.gap.median():+.2f}) -> {verdict}")
    print(f"set apart, for the record: median |gap| {apart.gap.abs().median():.2f}, median gap {apart.gap.median():+.2f}")
    print(f"all pairs: median |gap| {per.gap.abs().median():.2f}, median gap {per.gap.median():+.2f}")
    print(f"per request: median gap {ok.gap.median():+.2f}, faster than PRIM in {(ok.gap < 0).mean():.0%}, "
          f"start margin used in {(ok.early_s > 0).mean():.0%}")
    head |= {"pairs": len(per), "pairs_set_apart": len(apart), "pairs_kept": len(kept),
             "tr2_median_abs_gap_min": mabs, "tr2_median_gap_min": float(kept.gap.median()), "tr2": verdict,
             "set_apart_median_abs_gap_min": float(apart.gap.abs().median()),
             "all_pairs_median_abs_gap_min": float(per.gap.abs().median()),
             "request_median_gap_min": float(ok.gap.median())}
    pd.set_option("display.width", 220)
    print("\nset apart:\n" + ok[ok.set_apart][["pair", "minute", "prim_route", "changes"]]
          .drop_duplicates("pair").to_string(index=False, max_colwidth=120))
    results.record(f"timed_prim/timed_rider_{day:%Y%m%d}", head,
                   {"pairs": per.reset_index().round(2)}, date=str(day), seed=a.seed)


if __name__ == "__main__":
    main()
