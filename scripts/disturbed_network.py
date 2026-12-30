"""What delays and uneven gaps cost: the same trips on the timetable and on timetables disturbed as a recorded morning was.

    uv run python scripts/trip_details.py --scenario current --area paris_petite_couronne --n 600 --seed 65 --name asrun
    uv run python scripts/disturbed_network.py 2026-12-22 [--trips asrun --draws 8]

Ticket #65. The engine is untouched: it searches a copy of the network's timetable whose times were changed here.

The disturbance, a draw:
- Metro, buses and trams whose feed has no scheduled time: each vehicle is late by one draw for its whole trip, never early
  (exponential: where the feed has a schedule, 2 to 3% start over 30 s early), and a share of the vehicles, the line's missing
  ones, is taken out. The spread is the one that gives the line's observed mean wait at its median stop, the feed's own blur
  added to both. For the metro, the share taken out is then the published one, on average since September 2025 without August
  (results/idfm_punctuality.json: trains run at the peaks against planned, 3-3B and 7-7B one figure): an ordinary day, not
  that morning. Buses and trams with under 80% of their vehicles found take the other lines' median.
- Trains, and buses and trams with a scheduled time: each trip takes the delay, from its start to its end, of a real one of
  about the same time of day (moved by up to 30 min), so late vehicles stay together, or is taken out if that one was
  cancelled. Trains by line, buses in one pool. The late and cancelled ones are drawn more or less often, so that each line of
  trains arrives under 5 min late as often as published (same months, cancelled counted as late: SNCF's definition). RER B (fire
  at Massy-Palaiseau), L and J (strike from 2026-12-14) take the other lines' delays, at their own published rate.
- Metro rides last what they did that morning, where it could be read.
- No metro, tram or train leaves a stop before its time, buses can (the user, from observation, 2026-12-22).

Two riders, leaving every 3 minutes from 8:00 to 8:57:
- "keeps their lines": the trip planned on the timetable (trip_details.py), each time the first vehicle that comes;
- "knows": the engine on the disturbed timetable, the best of what really runs.
The stretched timetable: per line, gaps longer in proportion to the mean wait of the draws, rides to their mean ride, the
excess raised (as_run.py) to cost the second rider what the disturbance costs the first. Writes corrections/as_run.csv.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

from idf_transit import as_run, bundle, fine, metro_feed, results, timecode
from idf_transit.config import ROOT
from idf_transit.metro_feed import CACHE
FUZZ = 25.0  # s, the feed's blur on a passage (realtime_metro.py)
STARTS = np.arange(8 * 3600, 9 * 3600, 180)
WINDOW = (7.25 * 3600, 10.75 * 3600)
NOT_ORDINARY = {"B", "L", "J"}
SPREADS = np.arange(0, 421, 10)


def wait(t: np.ndarray) -> float:
    """Mean wait of a rider coming at a random moment."""
    h = np.diff(np.sort(t))
    return float((h * h).sum() / (2 * h.sum())) if len(h) > 4 and h.sum() > 0 else np.nan


def fit(stops: list[tuple[np.ndarray, np.ndarray, float]], out: float, rng) -> float:
    """The spread of the shifts giving the observed waits: ``stops`` holds (scheduled times, trips, observed wait)."""
    seen = np.median([w for *_, w in stops])
    n = 1 + max(int(k.max()) for _, k, _ in stops)
    draws = [(rng.exponential(size=n), rng.random(n) >= out, [rng.normal(0, FUZZ, len(t)) for t, _, _ in stops])
             for _ in range(12)]
    got = [np.mean([np.median([wait((t + s * z[k] + e)[keep[k]]) for (t, k, _), e in zip(stops, blur)])
                    for z, keep, blur in draws]) for s in SPREADS]
    return float(SPREADS[int(np.argmin(np.abs(np.array(got) - seen)))])


def headway_lines(day: dt.date, rng) -> pd.DataFrame:
    """Lines whose feed has no scheduled time: missing share, spread of the shifts, waits."""
    o = pd.read_parquet(CACHE / f"others_{day:%Y%m%d}.parquet",
                        columns=["type", "lid", "line", "trip", "sid", "aa", "ad", "ea", "ed", "sa", "sd", "now"])
    o = o[o.type.isin(["0", "3"])]
    o = o[~o.lid.isin(o.lid[o.ad.notna() | o.aa.notna()].unique()) & (o.sa != "CANCELLED") & (o.sd != "CANCELLED")]
    mid = pd.Timestamp(day, tz="Europe/Paris")
    sec = lambda c: (pd.to_datetime(c, utc=True, format="ISO8601") - mid).dt.total_seconds()
    o = o.assign(a=sec(o.ed.fillna(o.ea)), now=sec(o.now))
    o = o[o.a.notna() & (o.a - o.now <= 300)]
    m = metro_feed.passages(metro_feed.predictions(day)).assign(type="1")
    t = pd.read_parquet(CACHE / f"timetable_others_{day:%Y%m%d}.parquet", columns=["type", "lid", "line", "trip", "sid", "dp"])
    t = pd.concat([t[t.lid.isin(o.lid.unique())], metro_feed.timetable(day).assign(type="1")])
    cut = lambda d, c: d[d[c].between(*WINDOW)]
    seen = {k: g.a.to_numpy() for k, g in cut(pd.concat([o, m]), "a").groupby(["type", "line", "sid"])}
    rows = []
    for (kind, line), g in cut(t, "dp").groupby(["type", "line"]):
        g = g.assign(k=g.trip.factorize()[0])
        both = [(x.dp.to_numpy(float), x.k.to_numpy(), seen[kind, line, sid]) for sid, x in g.groupby("sid")
                if len(x) > 7 and len(seen.get((kind, line, sid), ())) > 7]
        if len(both) < 3:
            continue
        found = float(np.median([len(s) / len(a) for a, _, s in both]))
        both = both[:: max(1, len(both) // 16)]
        rows.append({"type": kind, "line": line, "found": found, "out": float(np.clip(1 - found, 0, 1)),
                     "wait_tt": np.median([wait(a) for a, *_ in both]), "wait_seen": np.median([wait(s) for *_, s in both]),
                     "spread": fit([(a, k, wait(s)) for a, k, s in both], float(np.clip(1 - found, 0, 1)), rng)})
    d = pd.DataFrame(rows)
    d["read"] = (d.found >= 0.8) | (d.type == "1")
    return d


def published() -> dict[str, float]:
    """IDFM's published figure by line, 0 to 1: the mean of its months, August left out."""
    m = pd.DataFrame(json.loads((ROOT / "results/idfm_punctuality.json").read_text())["tables"]["months"])
    return (m[~m.month.str.endswith("-08")].groupby("line").result.mean() / 100).to_dict()


def ordinary(d: np.ndarray, on_time: float) -> np.ndarray:
    """Real trips ``d`` drawn again so that a share ``on_time`` of them runs and ends under 5 min late, by time of day."""
    late = (d[:, 3] > 0) | (d[:, 2] >= 300)
    w = np.where(late, (1 - on_time) / max(late.sum(), 1), on_time / max((~late).sum(), 1))
    # each trip as many times as its weight says, side by side: late trips stay with their neighbours
    n = np.diff(np.floor(np.r_[0, np.cumsum(w / w.sum() * 4000)] + 0.5)).astype(int)
    return np.repeat(d, n, axis=0)


def delays(day: dt.date) -> dict[str, np.ndarray]:
    """Real trips with a scheduled time: (start, delay at the start, at the end, cancelled), by line for trains,
    "bus" and "tram" for the others."""
    q = pd.read_parquet(CACHE / f"rail_{day:%Y%m%d}.parquet").rename(columns={"c": "cut"})
    q = q.assign(kind=q.line, t=q.ad.fillna(q.aa), real=q.rd.fillna(q.ed).fillna(q.ra).fillna(q.ea))
    o = pd.read_parquet(CACHE / f"others_{day:%Y%m%d}.parquet",
                        columns=["type", "lid", "trip", "aa", "ad", "ea", "ed", "sa", "sd"])
    o = o[o.type.isin(["0", "3"]) & (o.ad.notna() | o.aa.notna())]
    mid = pd.Timestamp(day, tz="Europe/Paris")
    sec = lambda c: (pd.to_datetime(c, utc=True, format="ISO8601") - mid).dt.total_seconds()
    o = o.assign(kind=o.type.map({"0": "tram", "3": "bus"}), t=sec(o.ad.fillna(o.aa)), real=sec(o.ed.fillna(o.ea)),
                 cut=(o.sa == "CANCELLED") | (o.sd == "CANCELLED"), trip=o.lid + o.trip)
    d = pd.concat([x[["kind", "trip", "t", "real", "cut"]] for x in (q, o)])
    d = d[d.t.between(6.5 * 3600, 11 * 3600)].sort_values(["kind", "trip", "t"])
    d["late"] = (d.real - d.t).where(~d.cut)
    g = d.groupby(["kind", "trip"]).agg(t=("t", "first"), a=("late", "first"), b=("late", "last"), cut=("cut", "mean"))
    g = g[(g.cut > 0.5) | (g.a.notna() & g.a.abs().lt(5400) & g.b.abs().lt(5400))].reset_index()
    g["cut"] = g.cut > 0.5
    pick = lambda x: x.sort_values("t")[["t", "a", "b", "cut"]].fillna(0).to_numpy(float)
    out = {k: pick(x) for k, x in g.groupby("kind") if len(x) >= 30 and k not in NOT_ORDINARY}
    out["trains"] = every = pick(g[g.kind.isin(set(out) - {"bus", "tram"})])
    for line, x in published().items():
        if not line.isdigit():
            own = out.get(line, every)
            few = ((own[:, 3] > 0) | (own[:, 2] >= 300)).sum() < 5
            out[line] = ordinary(every if few else own, x)
    return out


class Network:
    """The bundle's timetable, trip by trip, to disturb and hand back to the engine."""

    def __init__(self, b):
        self.b, self.key = b, f"{b.day:%Y%m%d}"
        self.a = timecode.load(b.folder / f"transit-{self.key}", mmap=False)
        a, lines = self.a, b._lines()
        n, size = a["n_trips"], np.diff(a["pattern_offsets"])
        self.size = size
        self.trip_pattern = np.repeat(np.arange(len(n)), n)
        per_trip = size[self.trip_pattern]
        self.first = a["time_offsets"][self.trip_pattern] + (np.arange(len(per_trip)) - np.repeat(np.cumsum(n) - n, n)) * per_trip
        assert per_trip.sum() == len(a["departures"])
        order = np.argsort(self.first, kind="stable")
        self.trip = np.empty(len(a["departures"]), np.int32)
        self.trip[:] = np.repeat(order, per_trip[order])
        self.start = a["departures"][self.first].astype(float)
        self.ride = np.maximum(a["arrivals"][self.first + per_trip - 1] - self.start, 1.0)
        self.since_d = a["departures"] - self.start[self.trip]
        self.since_a = a["arrivals"] - self.start[self.trip]
        r = lines["pattern_route"]
        self.mode = np.asarray(b.pattern_modes()).astype(str)
        self.rail = self.mode[self.trip_pattern[self.trip]] != "bus"
        self.name, self.agency = lines["route_name"][r].astype(str), lines["route_agency"][r].astype(str)
        self.stop_name = lines["stop_name"]
        self.running = a["running"]
        self._events: dict = {}

    def use(self, dep: np.ndarray | None = None, arr: np.ndarray | None = None) -> None:
        import idf_raptor

        x = dict(self.a)
        if dep is not None:
            x |= {"departures": dep, "arrivals": arr, "no_overtaking": np.zeros_like(x["no_overtaking"])}
        self.b._transit[self.b.day.strftime("%Y%m%d")] = idf_raptor.Transit(n_stops=self.b.s[f"n_stops_{self.key}"], **x)
        self.dep, self.arr = x["departures"], x["arrivals"]

    def times(self, a: np.ndarray, b: np.ndarray, ride: np.ndarray, out: np.ndarray):
        """Departures and arrivals with each trip late by ``a`` at its start and ``b`` more or less at its end, its ride
        times ``ride``; trips ``out`` never leave (time 0: no rider is there yet). Metros, trams and trains
        never leave a stop before their time, buses can (the user, from observation, 2026-12-22)."""
        b = np.maximum(b, a - 0.3 * self.ride)  # a train makes up at most 30% of its ride
        k = ride + (b - a) / self.ride
        f = lambda since: np.where(out[self.trip], 0, np.maximum(
            (self.start + a)[self.trip] + since * k[self.trip], 1)).round().astype(np.int32)
        dep = f(self.since_d)
        return np.where((dep > 0) & self.rail, np.maximum(dep, self.a["departures"]), dep), f(self.since_a)


    def events(self, mode: str, line: str, frm: str, to: str):
        """Where in the times the line's vehicles leave station ``frm`` and reach ``to`` (None: no such ride)."""
        k = (mode, line, frm, to)
        if k not in self._events:
            off, stops, i_, j_ = self.a["pattern_offsets"], self.a["pattern_stops"], [], []
            for p in np.flatnonzero(self.running & (self.mode == mode) & (self.name == line)):
                names = self.stop_name[stops[off[p]:off[p + 1]]]
                up = [s for s in np.flatnonzero(names == frm) if self.a["pickup"][off[p] + s]]
                dn = np.array([s for s in np.flatnonzero(names == to) if self.a["dropoff"][off[p] + s]], int)
                for s in up:
                    if (dn > s).any():
                        at = self.a["time_offsets"][p] + np.arange(self.a["n_trips"][p]) * self.size[p]
                        i_.append(at + s)
                        j_.append(at + dn[dn > s][0])
                        break
            self._events[k] = (np.concatenate(i_), np.concatenate(j_)) if i_ else None
        return self._events[k]


def classes(net: Network, h: pd.DataFrame) -> tuple[np.ndarray, pd.DataFrame]:
    """Each pattern's row of the headway table (-1: it follows real trips' delays), and the table completed."""
    med = h[h.read].groupby("type")[["out", "spread", "found"]].median()
    full = [h[h.read]]
    for k, name in (("0", "tram"), ("3", "bus")):
        full.append(pd.DataFrame([{"type": k, "line": "other", "out": med.loc[k].out, "spread": med.loc[k].spread, "read": False}]))
    table = pd.concat(full, ignore_index=True)
    run, metro = published(), table.type == "1"
    table.loc[metro, "out"] = [1 - run[n.rstrip("B")] for n in table.line[metro]]
    at = {(r.type, r.line): i for i, r in enumerate(table.itertuples())}
    unread = {(r.type, r.line) for r in h[~h.read].itertuples()}
    # a bus line's number is used by several operators: those with most of their lines in the feed without scheduled times
    known = set(h.line[h.type == "3"])
    bus = pd.DataFrame({"ag": net.agency, "name": net.name})[(net.mode == "bus") & net.running].drop_duplicates()
    share = bus.name.isin(known).groupby(bus.ag).mean()
    size = bus.groupby("ag").size()
    ours = set(share.index[(share > 0.6) & (size >= 5)])
    print("bus operators read by their waits:", {k: (int(size[k]), round(float(share[k]), 2)) for k in ours})
    kind = {"metro": "1", "tram": "0", "bus": "3"}
    row = np.full(len(net.mode), -1)
    for p, (m, n, g) in enumerate(zip(net.mode, net.name, net.agency)):
        k = kind.get(m)
        if k is None or (k == "3" and g not in ours):
            continue
        row[p] = at.get((k, n), at[k, "other"] if (k, n) in unread and k != "1" or k == "3" else -1)
    return row, table


def draw(net: Network, row, table, real, ride_factor, rng, part: str):
    """One disturbed timetable. ``part``: "all", or one of "metro gaps", "metro missing", "metro rides",
    "trains late", "trains cancelled", "buses and trams"."""
    p = net.trip_pattern
    n = len(p)
    a, b, out, ride = np.zeros(n), np.zeros(n), np.zeros(n, bool), np.ones(n)
    mode, r = net.mode[p], row[p]
    metro, rail = mode == "metro", np.isin(mode, ["rer", "transilien"])
    on = lambda x: part in ("all", x)
    head = r >= 0
    z, u = rng.exponential(size=n), rng.random(n)  # late, never early
    spread, gone = table.spread.to_numpy()[r], table.out.to_numpy()[r]
    for who, gaps, missing in ((metro, on("metro gaps"), on("metro missing")),
                               (head & ~metro, on("buses and trams"), on("buses and trams"))):
        if gaps:
            a = np.where(who & head, z * spread, a)
        if missing:
            out |= who & head & (u < gone)
    b = a.copy()
    if on("metro rides"):
        for line, f in ride_factor.items():
            ride[metro & (net.name[p] == line)] = f
    follow = ~head & ~metro & ~np.isin(net.name[p], ["C1", "FUN"])  # the cable car and the funicular: as planned
    keys = np.where(rail, np.where(np.isin(net.name[p], list(real)), net.name[p], "trains"), np.where(mode == "tram", "tram", "bus"))
    for k in np.unique(keys[follow]):
        w = np.flatnonzero(follow & (keys == k))
        is_rail = k not in ("bus", "tram")
        late, cut = on("trains late" if is_rail else "buses and trams"), on("trains cancelled" if is_rail else "buses and trams")
        if not (late or cut):
            continue
        d = real[k if k in real else "bus"]
        t = np.clip(net.start[w] + rng.uniform(-1800, 1800), d[0, 0], d[-1, 0])
        i = np.searchsorted(d[:, 0], t)
        i = np.clip(i + (rng.integers(-25, 26, len(w)) if not is_rail else 0), 0, len(d) - 1)
        gone_ = d[i, 3] > 0
        if late:
            a[w], b[w] = np.where(gone_, 0, d[i, 1]), np.where(gone_, 0, d[i, 2])
        if cut:
            out[w] = gone_
    return net.times(a, b, ride, out)


def plans(net: Network, name: str) -> dict[int, dict]:
    """The trips of trip_details.py: walks, and for each ride the vehicles that make it."""
    legs = pd.read_parquet(ROOT / f"results/trips/{name}/legs.parquet").rename(columns={"from": "frm"})
    out = {}
    for tid, g in legs.sort_values(["trip", "seq"]).groupby("trip"):
        walk, rides, ok = 0, [], True
        for x in g.itertuples():
            if x.kind == "ride":
                e = net.events(x.mode, x.line, x.frm, x.to)
                ok &= e is not None
                rides.append((walk, e, x.mode, x.line))
                walk = 0
            elif "wait" not in x.kind:
                walk += x.end_s - x.start_s
        if ok and rides:
            out[tid] = {"rides": rides, "end": walk}
    return out


def keeps(net: Network, plan: dict, board: int) -> np.ndarray:
    """Seconds, for each start, of the rider who keeps the planned lines and takes the first vehicle that comes."""
    t = STARTS.astype(float)
    for walk, (i, j), *_ in plan["rides"]:
        d, a = net.dep[i], net.arr[j]
        o = np.argsort(d, kind="stable")
        d, a = np.append(d[o], 10**7), np.append(a[o], 10**9)
        t = a[np.minimum(np.searchsorted(d, t + walk + board, side="right"), len(d) - 1)].astype(float)
    t = t + plan["end"] - STARTS
    return np.where(t < 4 * 3600, t, np.nan)


def prim_changes(net: Network, p: dict) -> None:
    """Each plan's change times as PRIM counts them (rider.py): IDFM's declared time, the shortest between the line's
    stops there, else the walk plus 2 min, 2 min at a same stop."""
    from idf_transit import rider

    import idf_raptor
    from idf_transit.network import feed_file

    ids = list(idf_raptor.gtfs_stop_ids(str(feed_file(net.b.s["scenario"]))))
    offs, to, secs = rider.declared(ids)
    said = {(f, int(t)): int(s) for f in range(len(ids)) for t, s in zip(to[offs[f]:offs[f + 1]], secs[offs[f]:offs[f + 1]])}
    start, stops = net.a["pattern_offsets"], net.a["pattern_stops"]
    at = lambda e: set(stops[start[net.trip_pattern[net.trip[e]]] + e - net.first[net.trip[e]]].tolist())
    for plan in p.values():
        r, plan["prim"] = plan["rides"], [0]
        for (_, (_, off), *_), (walk, (on, _), *_) in zip(r, r[1:]):
            a, b = at(off), at(on)
            known = [said[x, y] for x in a for y in b if (x, y) in said]
            plan["prim"].append(rider.SAME_STOP_S if a & b and walk == 0 else min(known) if known
                                else walk + rider.UNDECLARED_EXTRA_S)


def follow(net: Network, plan: dict, ready: np.ndarray, changes: list, board: int) -> np.ndarray:
    """Arrival at the door of a rider on the first platform from ``ready`` on, the first vehicle each time."""
    x = ready.astype(float)
    for n, (_, (i, j), *_) in enumerate(plan["rides"]):
        o = np.argsort(net.dep[i], kind="stable")
        d, a = np.append(net.dep[i][o], 10**7), np.append(net.arr[j][o], 10**9)
        x = a[np.minimum(np.searchsorted(d, x + (changes[n] if n else 0) + board, side="right"), len(d) - 1)].astype(float)
    return x + plan["end"]


def spread(late: np.ndarray) -> dict:
    """Minutes added: the median, the average, and what the worst tenth of the departures loses at least."""
    x = late[np.isfinite(late)]
    return {"median": np.median(x), "mean": x.mean(), "worst_tenth": np.percentile(x, 90), "over_5_min": (x > 5).mean()}


def riders(net: Network, p: dict, groups: dict, base, draws, board: int) -> pd.DataFrame:
    """The delays page's trips: minutes added for the rider who leaves at random, and for the one on the first platform just
    in time for a departure of the timetable, between 8:00 and 9:00. Both keep their lines, the first vehicle each time."""
    net.use(*base)
    ready = {}
    for t, v in p.items():
        d, w = np.unique(net.dep[v["rides"][0][1][0]]), v["rides"][0][0]
        ready[t] = d[(d - w >= STARTS[0]) & (d - w < 9 * 3600)] - board - 1.0
    changes = {t: [w for w, *_ in v["rides"]] for t, v in p.items()}

    def go():
        x = {("random", t): keeps(net, v, board) for t, v in p.items()}
        return x | {("timed", t): follow(net, v, ready[t], changes[t], board) for t, v in p.items() if len(ready[t])}

    then, late = go(), {}
    for d in draws:
        net.use(*d)
        for k, x in go().items():
            late.setdefault(k, []).append((x - then[k]) / 60)
    late = {k: np.where(np.abs(x := np.concatenate(v)) < 180, x, np.nan) for k, v in late.items()}
    # a trip counts once, however many departures it has
    rng = np.random.default_rng(1)
    even = {k: rng.choice(v, 160) for k, v in late.items()}
    return pd.DataFrame([{"rider": r, "group": g, "trips": len(c), **spread(np.concatenate([even[k] for k in c]))}
                         for r in ("random", "timed") for g, ids in groups.items() if g != "searched again"
                         if (c := [(r, t) for t in ids if (r, t) in even])])


def by_line(net: Network, base, draws, board: int, seed: int) -> pd.DataFrame:
    """Minutes added to one ride on each rail line, 80 rides at random on it, the first vehicle that comes: for a rider who
    comes at any minute from 8:00 to 10:00, and for one on the platform just in time for a departure of the timetable. Catching
    the train before, because it is late, is time gained and counts (the user, 2026-12-22)."""
    rng = np.random.default_rng(seed)
    off, stops, n = net.a["pattern_offsets"], net.a["pattern_stops"], net.a["n_trips"]
    rides = {}
    for mode in ("metro", "rer", "transilien", "tram"):
        for line in sorted(set(net.name[net.running & (net.mode == mode)]) - {"ORLYVAL", "CDG VAL", "TER", "V", "C1", "FUN"}):
            ps = np.flatnonzero(net.running & (net.mode == mode) & (net.name == line) & (net.size > 2))
            for p in rng.choice(ps, 80, p=n[ps] / n[ps].sum()):
                i, j = sorted(rng.choice(net.size[p], 2, replace=False))
                names = net.stop_name[stops[off[p] + np.array([i, j])]]
                if (e := net.events(mode, line, *names)) is not None:
                    d = np.unique(net.a["departures"][e[0]])
                    d = d[(d >= 8 * 3600) & (d < 10 * 3600)] - board - 1.0
                    rides.setdefault((mode, line), []).append({"rides": [(0, e)], "end": 0, "ready": d})

    any_minute = np.arange(8 * 3600, 10 * 3600, 60.0)

    def go():
        return {(r, *k): np.concatenate([follow(net, v, any_minute if r == "random" else v["ready"], [0], board) for v in vs])
                for k, vs in rides.items() for r in ("random", "timed")}

    net.use(*base)
    then, late = go(), {}
    for d in draws:
        net.use(*d)
        for k, x in go().items():
            late.setdefault(k, []).append((x - then[k]) / 60)
    run = published()
    return pd.DataFrame([{"rider": r, "mode": m, "line": k,
                          "published": run.get(k if m != "metro" else k.rstrip("B"), np.nan) if m != "tram" else np.nan,
                          **spread(np.where(np.abs(x := np.concatenate(v)) < 180, x, np.nan))}
                         for (r, m, k), v in late.items()])


TARGETS = np.arange(9 * 3600, 10 * 3600 + 1, 300)


def targets(net: Network, p: dict, base, draws, board: int) -> pd.DataFrame:
    """A rider who has to be there at a given time: late and early arrivals, planned with the model's changes, with
    PRIM's, and with the model's less a flat margin worth as much on average (NOTES.md, PAD4 and PAD5)."""
    prim_changes(net, p)
    net.use(*base)
    changing = {t: v for t, v in p.items() if len(v["rides"]) > 1}
    legs, ready = {}, {}
    for t, v in changing.items():
        ready[t] = np.unique(net.dep[v["rides"][0][1][0]]) - board - 1.0
        legs[t] = {"model": follow(net, v, ready[t], [w for w, *_ in v["rides"]], board),
                   # PRIM's change time counts from the arrival to the departure, boarding included
                   "prim": follow(net, v, ready[t], [c - board - 1 for c in v["prim"]], board)}

    def pick(t, how, margin=0.0):
        """The last departure planned to arrive in time, per target (-1: none)."""
        a = legs[t][how]
        return np.array([w[-1] if len(w := np.flatnonzero(a <= g - margin)) else -1 for g in TARGETS])

    def leaves(how, margin=0.0):
        return np.concatenate([np.where((k := pick(t, how, margin)) >= 0, ready[t][k], np.nan) for t in changing])

    earlier = lambda how, m=0.0: float(np.nanmean(leaves("model") - leaves(how, m)))  # noqa: E731
    want, lo, hi = earlier("prim"), 0.0, 1800.0
    for _ in range(12):  # the flat margin that leaves as early on average
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if earlier("model", mid) < want else (lo, mid)
    ways = {"model": ("model", 0.0), "prim": ("prim", 0.0), "flat": ("model", hi)}
    picked = {(t, w): pick(t, *how) for t in changing for w, how in ways.items()}
    got = {w: [] for w in ways}
    for d in draws:
        net.use(*d)
        for t, v in changing.items():
            real = follow(net, v, ready[t], [w for w, *_ in v["rides"]], board)
            for w in ways:
                k = picked[t, w]
                late = np.where(k >= 0, real[k] - TARGETS, np.nan)
                got[w].append(np.where(late < 3 * 3600, late, np.nan) / 60)
    rows = []
    for w, x in got.items():
        x = np.concatenate(x)
        x = x[np.isfinite(x)]
        rows.append({"planned with": w, "trips": len(changing), "leaves earlier": earlier(*ways[w]) / 60,
                     "late over 1 min": (x > 1).mean(), "late over 5": (x > 5).mean(), "late over 10": (x > 10).mean(),
                     "minutes late, on average": np.maximum(x, 0).mean(), "minutes early, on average": np.maximum(-x, 0).mean(),
                     "95 in 100 by": np.percentile(x, 95), "spread": x.std()})
    return pd.DataFrame(rows)


def line_factors(net: Network, base, draws) -> pd.DataFrame:
    """Per line: mean wait and mean ride of the draws over the timetable's, at the line's stops, 7:30 to 10:30."""
    line = np.array([f"{m}|{n}|{g}" for m, n, g in zip(net.mode, net.name, net.agency)])
    code, names = pd.factorize(line)
    offs = net.a["pattern_offsets"]
    ev_p = net.trip_pattern[net.trip]
    pos = np.arange(len(ev_p)) - net.first[net.trip]
    stop = net.a["pattern_stops"][offs[ev_p] + pos]
    last = pos == net.size[ev_p] - 1
    keep = net.running[ev_p] & ~last
    key = code[ev_p].astype(np.int64) * 10**6 + stop
    uk, ki = np.unique(key[keep], return_inverse=True)
    per_trip = net.first + net.size[net.trip_pattern] - 1

    def measure(dep, arr):
        t = dep[keep]
        w = (t > 7.5 * 3600) & (t < 10.5 * 3600)
        o = np.lexsort((t[w], ki[w]))
        k, x = ki[w][o], t[w][o].astype(float)
        h, same = np.diff(x), k[1:] == k[:-1]
        num, den = (np.bincount(k[1:][same], v[same], len(uk)) for v in (h * h / 2, h))
        ride = arr[per_trip] - dep[net.first]
        ok = (dep[net.first] > 7.5 * 3600) & (dep[net.first] < 10.5 * 3600) & net.running[net.trip_pattern]
        c = code[net.trip_pattern][ok]
        return num, den, np.bincount(c, ride[ok], len(names)), np.bincount(c, minlength=len(names))

    b0 = measure(*base)
    acc = [measure(*d) for d in draws]
    owner = (uk // 10**6).astype(int)
    w0 = np.divide(b0[0], b0[1], out=np.full(len(uk), np.nan), where=b0[1] > 0)
    w1 = np.divide(sum(x[0] for x in acc), sum(x[1] for x in acc), out=np.full(len(uk), np.nan), where=sum(x[1] for x in acc) > 0)
    ok = np.isfinite(w0) & np.isfinite(w1) & (w0 > 0)
    f = np.bincount(owner[ok], w1[ok], len(names)) / np.maximum(np.bincount(owner[ok], w0[ok], len(names)), 1e-9)
    mean = lambda x: np.divide(x[0], x[1], out=np.full(len(names), np.nan), where=x[1] > 0)
    r = mean((sum(x[2] for x in acc), sum(x[3] for x in acc))) / mean((b0[2], b0[3]))
    d = pd.DataFrame({"line": names, "gaps": f, "ride": r, "trips": b0[3]})
    d.loc[(d.trips < 6) | ~np.isfinite(d.gaps) | (d.gaps <= 0), "gaps"] = 1.0
    d["ride"] = d.ride.where(np.isfinite(d.ride), 1.0)
    d["gaps"] = d.gaps.clip(1.0, 2.0)
    net.code = code
    return d


def corrected(net: Network, f: pd.DataFrame) -> tuple[np.ndarray, np.ndarray, pd.DataFrame]:
    """The network as it really runs (as_run.py), and its table: the factors to apply, per line."""
    f = f.assign(**dict(zip(["mode", "name", "agency"], np.array(f.line.str.split("|").to_list()).T)))
    gaps, ride = as_run.raised(f["mode"].to_numpy(), f.gaps.to_numpy(), f.ride.to_numpy())
    f = f.assign(use_gaps=gaps.round(4), use_ride=ride.round(4))
    a = as_run.stretch(net.a, f.use_gaps.to_numpy()[net.code], f.use_ride.to_numpy()[net.code])
    return a["departures"], a["arrivals"], f


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("date", type=dt.date.fromisoformat)
    ap.add_argument("--trips", default="asrun")
    ap.add_argument("--draws", type=int, default=8)
    ap.add_argument("--knows", type=int, default=100, help="trips searched again for the rider who knows")
    ap.add_argument("--seed", type=int, default=65)
    x = ap.parse_args()
    rng = np.random.default_rng(x.seed)
    clock = time.perf_counter()
    said = lambda m: print(f"[{time.perf_counter() - clock:4.0f} s] {m}", flush=True)
    h = headway_lines(x.date, rng)
    real = delays(x.date)
    said("fitted")
    print(h[h.type != "3"].round(2).to_string(index=False))
    print(h[(h.type == "3") & h.read][["found", "wait_tt", "wait_seen", "spread"]].describe().round(2).to_string())
    print({k: (len(v), round(v[:, 3].mean(), 3), round(np.median(v[v[:, 3] == 0, 1])), round(v[v[:, 3] == 0, 2].mean()))
           for k, v in real.items()}, "(trips, cancelled, median delay at the start, mean at the end)")
    got = json.loads((ROOT / f"results/realtime_metro/{x.date}.json").read_text())["tables"]["lines"]
    ride_factor = {r["line"]: 1 + r["ride_pct"] / 100 for r in got if r["ride_clear"] and not r["note"]}
    b = bundle.load("current")
    net = Network(b)
    row, table = classes(net, h)
    p = plans(net, x.trips)
    ends = pd.read_parquet(ROOT / f"results/trips/{x.trips}/trips.parquet").set_index("trip")
    who = list(p)[: x.knows]
    eg = {t: fine.egress_table(b, ends.loc[[t], "d_lat"].to_numpy(), ends.loc[[t], "d_lon"].to_numpy()) for t in who}
    start = dt.datetime.combine(b.day, dt.time(8, 0))
    board = b.s["board_wait_sec"]

    def run(knows: bool):
        k = {t: keeps(net, v, board) for t, v in p.items()}
        one = lambda t: fine.point_series(b, eg[t], *ends.loc[t, ["o_lat", "o_lon"]], start, 60)[::3]
        with ThreadPoolExecutor(3) as pool:
            s = {t: np.where(np.isfinite(v), v, np.nan) for t, v in zip(who, pool.map(one, who))} if knows else {}
        return pd.DataFrame(k), pd.DataFrame(s)

    net.use()
    base = (net.dep, net.arr)
    k0, s0 = run(True)
    said(f"{len(p)} trips on the timetable, {len(who)} for the rider who knows")
    uses = lambda m: [t for t, v in p.items() if any(r[2] in m for r in v["rides"])]
    groups = {"every trip": list(p), "with the metro": uses({"metro"}), "metro and trams only":
              [t for t, v in p.items() if all(r[2] in ("metro", "tram") for r in v["rides"])],
              "with a train": uses({"rer", "transilien"}), "with a bus": uses({"bus"}), "searched again": who}
    rows, kept, full = [], [], []

    def add(name, n, rider, now, then):
        for g, ids in groups.items():
            c = [t for t in ids if t in now.columns]
            d = (now[c] - then[c]).to_numpy() / 60
            v = d[np.isfinite(d)]
            rows.append({"network": name, "draw": n, "rider": rider, "group": g, "trips": len(c), "mean": v.mean(),
                         "median": np.median(v), "p95": np.percentile(v, 95), "over5": (v > 5).mean(),
                         "stranded": float((np.isnan(now[c].to_numpy()) & np.isfinite(then[c].to_numpy())).mean())})

    for part in ("all", "metro gaps", "metro missing", "metro rides", "trains late", "trains cancelled", "buses and trams"):
        for n in range(x.draws):
            t = draw(net, row, table, real, ride_factor, np.random.default_rng([x.seed, n]), part)
            net.use(*t)
            k, s = run(part == "all")
            add(part, n, "keeps", k, k0)
            if part == "all":
                add(part, n, "knows", s, s0)
                kept.append(t)
                full.append(k)
        said(part)
    f = line_factors(net, base, kept)
    due = targets(net, p, base, kept, board)
    print(due.round(3).T.to_string())
    said("targets")
    trips = riders(net, p, groups, base, kept, board)
    lines = by_line(net, base, kept, board, x.seed)
    print(trips.round(2).to_string(index=False))
    print(lines.round(2).to_string(index=False))
    said("delays page")
    dep, arr, f = corrected(net, f)
    net.use(dep, arr)
    k, s = run(True)
    add("stretched", 0, "keeps", k, k0)
    add("stretched", 0, "knows", s, s0)
    r = pd.DataFrame(rows)
    out = r.groupby(["network", "rider", "group"], sort=False).agg(
        trips=("trips", "first"), mean=("mean", "mean"), sd=("mean", "std"), median=("median", "mean"), p95=("p95", "mean"),
        over5=("over5", "mean"), stranded=("stranded", "mean")).reset_index()
    print(out.round(2).to_string(index=False))
    # each trip's own safe time: over every draw and start
    every = pd.concat(full)
    safe = pd.DataFrame({"timetable_mean": k0.mean(), "timetable_p95": k0.quantile(0.95), "real_mean": every.mean(),
                         "real_p95": every.quantile(0.95), "stretched_p95": k.quantile(0.95)}) / 60
    on = f[(f.use_gaps != 1) | (f.use_ride != 1)]
    on = on.assign(days=str(x.date)).sort_values(["mode", "name", "agency"])
    on[["mode", "name", "agency", "use_gaps", "use_ride", "days"]].set_axis(
        ["mode", "line", "operator", "gaps", "ride", "days"], axis=1).to_csv(as_run.TABLE, index=False)
    big = f[f["mode"].isin(["metro", "rer", "transilien", "tram"])]
    print(big.sort_values(["mode", "gaps"])[["mode", "name", "gaps", "ride", "trips"]].round(3).to_string(index=False))
    pick = lambda n, w, g, c="mean": float(out[(out.network == n) & (out.rider == w) & (out.group == g)][c].iloc[0])
    head = {"trips": len(p), "draws": x.draws, "timetable_mean_min": float(np.nanmean(k0.to_numpy()) / 60),
            "keeps_mean": pick("all", "keeps", "every trip"), "knows_mean": pick("all", "knows", "every trip"),
            "metro_irregular_on_metro_trips_s": 60 * (pick("metro gaps", "keeps", "with the metro")
                                                       + pick("metro missing", "keeps", "with the metro")),
            "stretched_keeps_mean": pick("stretched", "keeps", "every trip"),
            "stretched_knows_mean": pick("stretched", "knows", "every trip"), **safe.median().to_dict()}
    print({k: round(v, 2) for k, v in head.items()})
    results.record(f"disturbed_network/{x.date}", head, {
        "costs": out, "targets": due, "riders": trips, "line_delays": lines, "lines": big[["mode", "name", "gaps", "ride", "trips"]], "fit": h[h.type != "3"].drop(columns="read"),
        "bus_modes": f[f["mode"] == "bus"][["gaps", "ride"]].describe().reset_index()})


if __name__ == "__main__":
    main()
