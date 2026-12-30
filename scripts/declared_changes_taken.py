"""Which of IDFM's declared changes between two different stations the engine's fastest journeys ever take (NOTES.md,
2026-12-22, "A declared change is never slower than going out and back in", CS1).

    uv run python scripts/declared_changes_taken.py [--times 08:00 12:00 18:00]

Every declared pair of the network's feed (transfers.txt of the corrected feed the bundle is built from) between stops
of two different parent stations, both served by rail, metro or tram (the map's modes metro, RER, Transilien and tram,
buses out), gets trips that would use it: from the stop before its first stop on each pattern arriving there, to the
stop after its second stop on each pattern leaving it, every combination (all directions and branches running on the
bundle's day), none starting or ending in either station of the change (those would go back on themselves). Each
trip is routed by the engine (``Transit.route_paths``, one departure minute, the hover routes' search) from the origin
platform as if a train had just left the rider there: the platform at the departure, and the network's changes from it
at their times (a change at the origin stays open), no street access walk. It ends when a vehicle reaches the
destination's station, on any of its rail platforms, no exit or street walk. So neither access walks nor exits decide
it. The fastest journey's changes are read back from the search's predecessors: the declared change counts as taken
when the journey walks from its first stop to its second and boards there. Otherwise the journey is classed: one ride
(stayed on a train), another change between the same two stations, or changes elsewhere. For CS1's trips (Saint-Michel
Notre-Dame to Châtelet), also the trip forced through the declared change: the fastest arrival at its first stop by a
vehicle, the network's change time, then the fastest from its second stop, against the fastest journey.

Writes results/declared_changes/taken.json (headline, the changes taken, CS1's table) and outputs/declared_changes/
(every trip, parquet). Reads the current bundle (no grid), the corrected feed and IDFM's raw feed (declared times as
published, for reference).
"""
from __future__ import annotations

import argparse
import datetime as dt
import logging
import math
import zipfile
from collections import Counter

import numpy as np
import pandas as pd

from idf_transit import bundle, config, results
from idf_transit.config import OUTPUTS, SOURCES, UNREACHED
from idf_transit.network import read_gtfs

log = logging.getLogger("declared_changes")
HEAVY = ("metro", "rer", "transilien", "tram")
SAINT_MICHEL = ("IDFM:73620", "IDFM:73619")  # Saint-Michel Notre-Dame, Cluny - La Sorbonne (line 10)
CHATELET = ("IDFM:71264",)  # Châtelet - Les Halles
# CS1 (the user): the only changes from Saint-Michel to Châtelet worth taking, from RER C or line 10 to these
CS1_FROM, CS1_TO = {"C", "10"}, {"1", "11", "14", "A"}


def crow_m(lat1, lon1, lat2, lon2) -> float:
    k = math.pi / 180
    x = (lon2 - lon1) * k * math.cos((lat1 + lat2) / 2 * k)
    return 6371000 * math.hypot(x, (lat2 - lat1) * k)


def raw_declared() -> dict[tuple[str, str], int]:
    """IDFM's declared times as published (the raw feed), by (from, to) stop id."""
    with zipfile.ZipFile(SOURCES["gtfs"].path) as zf, zf.open("transfers.txt") as f:
        t = pd.read_csv(f, dtype=str)
    return dict(zip(zip(t.from_stop_id, t.to_stop_id), t.min_transfer_time.astype(int)))


def main(argv=None) -> None:
    import idf_raptor

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--times", nargs="+", default=["08:00", "12:00", "18:00"])
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")

    folder = bundle.path_for(config.SCENARIO)
    b = bundle.Bundle(folder, grid=False)
    s, day = b.s, b.day
    tag = f"{day:%Y%m%d}"
    sub = folder / f"transit-{tag}"
    A = {k: np.load(sub / f"{k}.npy") for k in ("pattern_offsets", "pattern_stops", "pickup", "dropoff", "running",
                                                  "street_transfer_offsets", "street_transfers")}
    L = b._lines()
    modes = b.pattern_modes()
    route_name = np.array([str(x) for x in L["route_name"]])
    proute = np.asarray(L["pattern_route"])
    stop_name = np.array([str(x) for x in L["stop_name"]])
    from idf_transit.network import feed_file

    ids = list(idf_raptor.gtfs_stop_ids(str(feed_file(config.SCENARIO))))
    n = s[f"n_stops_{tag}"]
    assert len(ids) == n, (len(ids), n)
    idx = {sid: i for i, sid in enumerate(ids)}

    # patterns running on the day, rail modes: previous and next stops of each stop
    off, ps, pick, drop, run = A["pattern_offsets"], A["pattern_stops"], A["pickup"], A["dropoff"], A["running"]
    before: dict[int, set[tuple[int, int]]] = {}  # stop -> {(origin stop, pattern)} arriving there
    after: dict[int, set[tuple[int, int]]] = {}  # stop -> {(destination stop, pattern)} leaving it
    for p in range(len(off) - 1):
        if not run[p] or modes[p] not in HEAVY:
            continue
        a, e = int(off[p]), int(off[p + 1])
        for i in range(a, e):
            st = int(ps[i])
            if drop[i]:
                j = next((j for j in range(i - 1, a - 1, -1) if pick[j]), None)
                if j is not None:
                    before.setdefault(st, set()).add((int(ps[j]), p))
            if pick[i]:
                j = next((j for j in range(i + 1, e) if drop[j]), None)
                if j is not None:
                    after.setdefault(st, set()).add((int(ps[j]), p))
    rail = set(before) | set(after)

    # declared pairs between two different stations, both rail stops
    stops = read_gtfs("stops.txt")
    parent = dict(zip(stops.stop_id, stops.parent_station))
    lat = dict(zip(stops.stop_id, stops.stop_lat.astype(float)))
    lon = dict(zip(stops.stop_id, stops.stop_lon.astype(float)))
    pname = dict(zip(stops.stop_id, stops.stop_name))
    tr = read_gtfs("transfers.txt")
    n_declared = len(tr)
    tr = tr[tr.from_stop_id.map(parent) != tr.to_stop_id.map(parent)]
    n_between = len(tr)
    tr = tr[tr.from_stop_id.map(idx).isin(rail) & tr.to_stop_id.map(idx).isin(rail)].copy()
    raw = raw_declared()
    tr["a"], tr["b"] = tr.from_stop_id.map(idx).astype(int), tr.to_stop_id.map(idx).astype(int)
    log.info("%d declared pairs, %d between stations, %d between rail stops", n_declared, n_between, len(tr))

    # the network's transfer time for each (seconds of walking at the off-street speed, then the board wait)
    so, sx = A["street_transfer_offsets"], A["street_transfers"].reshape(-1, 2)

    def net_s(a: int, bb: int) -> float:
        seg = sx[so[a] // 2:so[a + 1] // 2]
        k = np.searchsorted(seg[:, 0], bb)
        return float(seg[k, 1]) / b.off_mm if k < len(seg) and seg[k, 0] == bb else float("nan")

    def lines_of(pats) -> str:
        return "/".join(sorted({route_name[proute[p]] for p in pats}))

    # the trips (none starting or ending in either station of the change: those would go back on themselves)
    pid = {i: parent.get(sid, "") for i, sid in enumerate(ids)}
    station_rail: dict[str, list[int]] = {}  # parent station -> its rail stops
    for st in sorted(rail):
        station_rail.setdefault(pid[st], []).append(st)
    tests = []
    for r in tr.itertuples():
        a, bb = r.a, r.b
        origins: dict[int, set[int]] = {}
        for o, p in before.get(a, ()):
            origins.setdefault(o, set()).add(p)
        dests: dict[int, set[int]] = {}
        for d, p in after.get(bb, ()):
            dests.setdefault(d, set()).add(p)
        for o, opats in origins.items():
            for d, dpats in dests.items():
                if {pid[o], pid[d]} & {pid[a], pid[bb]} or o == d:  # back where it started: a change within a station
                    continue
                tests.append((a, bb, o, d, lines_of(opats), lines_of(dpats)))
    T = pd.DataFrame(tests, columns=["a", "b", "origin", "dest", "in_line", "out_line"])
    no_trip = tr[~tr.set_index(["a", "b"]).index.isin(T.set_index(["a", "b"]).index)]
    untestable = Counter("first stop never arrived at" if a not in before else "second stop never left" if bb not in after
                         else "only trips back into its stations" for a, bb in zip(no_trip.a, no_trip.b))
    log.info("%d trips from %d origins", len(T), T.origin.nunique())

    rows = []
    last = s["max_rides"]
    req = dict(max_rides=s["max_rides"], max_trip_duration_minutes=s["max_trip_min"], walk_speed_mm_per_s=b.off_mm,
               max_walk_time_minutes=s["max_walk_min"], board_wait_sec=s["board_wait_sec"])
    by_origin = T.groupby("origin")
    max_walk_mm = b.off_mm * s["max_walk_min"] * 60

    def access(o: int) -> tuple[np.ndarray, np.ndarray]:
        """The origin platform as if a train had just left the rider there: the platform at 0 s, and the network's
        changes from it (its transfers, at their times), so a change at the origin stays open. No street access walk."""
        seg = sx[so[o] // 2:so[o + 1] // 2]
        seg = seg[seg[:, 1] < max_walk_mm]
        return (np.r_[o, seg[:, 0]].astype(np.int32), np.r_[0, seg[:, 1] // b.off_mm].astype(np.int32))

    for hhmm in args.times:
        dep = bundle.departure(day, hhmm)
        transit = b.transit(dep.date())
        dep_s = dep.hour * 3600 + dep.minute * 60
        for k, (o, grp) in enumerate(by_origin):
            if k % 500 == 0:
                log.info("%s: origin %d of %d", hhmm, k, len(by_origin))
            p = transit.route_paths(*access(o), departure=dep_s, **req)
            nt_time, nt_round, nt_pat, nt_board = p["nt_time"], p["nt_round"], p["nt_pattern"], p["nt_board"]
            bt_from = p["bt_from"]
            for t in grp.itertuples():
                # the destination: its station reached by a vehicle, on any of its rail platforms
                there = np.array(station_rail.get(pid[t.dest], [t.dest]))
                k_best = int(np.argmin(nt_time[last, there]))
                arr = int(nt_time[last, there[k_best]])
                row = {"time": hhmm, "a": t.a, "b": t.b, "origin": t.origin, "dest": t.dest, "in_line": t.in_line,
                       "out_line": t.out_line}
                if arr >= UNREACHED:
                    rows.append(row | {"outcome": "unreached"})
                    continue
                stop, r, rides, changes = int(there[k_best]), last, [], []
                while True:
                    r = int(nt_round[r, stop])
                    pat, board = int(nt_pat[r, stop]), int(nt_board[r, stop])
                    rides.append(route_name[proute[pat]])
                    r -= 1
                    frm = int(bt_from[r, board])
                    if frm == -2:
                        break
                    walk_from = frm if frm >= 0 else board
                    changes.append((walk_from, board))
                    stop = walk_from
                rides, changes = rides[::-1], changes[::-1]
                if (t.a, t.b) in changes:
                    outcome = "taken"
                elif not changes:
                    outcome = "one ride"
                elif any({pid[x], pid[y]} == {pid[t.a], pid[t.b]} and pid[x] != pid[y] for x, y in changes):
                    outcome = "other change between the same stations"
                else:
                    outcome = "changes elsewhere"
                where = " | ".join(f"{stop_name[x]}>{stop_name[y]}" if pid[x] != pid[y] else stop_name[x]
                                   for x, y in changes)
                forced = None
                if pid[t.a] in SAINT_MICHEL and pid[t.b] in CHATELET and nt_time[last, t.a] < UNREACHED:
                    at_b = int(nt_time[last, t.a] + net_s(t.a, t.b))
                    q = transit.route_paths(np.array([t.b], np.int32), np.array([0], np.int32), departure=at_b, **req)
                    f = int(q["nt_time"][last, there].min())
                    forced = None if f >= UNREACHED else (f - dep_s) / 60
                rows.append(row | {"outcome": outcome, "minutes": (arr - dep_s) / 60, "rides": " > ".join(rides),
                                   "changes_at": where, "forced_minutes": forced})
    R = pd.DataFrame(rows)
    sid = np.array(ids)
    for c in ("a", "b", "origin", "dest"):
        R[c + "_name"] = stop_name[R[c].to_numpy()]
    R["a_id"], R["b_id"] = sid[R.a.to_numpy()], sid[R.b.to_numpy()]
    R["a_parent"], R["b_parent"] = R.a_id.map(parent), R.b_id.map(parent)
    out_dir = OUTPUTS / "declared_changes"
    out_dir.mkdir(parents=True, exist_ok=True)
    R.to_parquet(out_dir / f"trips_{tag}.parquet")

    # per declared change
    tr = tr.set_index(["a", "b"])
    g = R.groupby(["a", "b"])
    C = pd.DataFrame({"trips": g.size(), "taken": g.outcome.apply(lambda x: int((x == "taken").sum()))})
    C["a_id"] = sid[C.index.get_level_values(0)]
    C["b_id"] = sid[C.index.get_level_values(1)]
    C["a_name"] = C.a_id.map(pname)
    C["b_name"] = C.b_id.map(pname)
    C["feed_s"] = tr.min_transfer_time.astype(int).reindex(C.index).to_numpy()
    C["idfm_s"] = [raw.get((x, y)) for x, y in zip(C.a_id, C.b_id)]
    C["network_s"] = [round(net_s(a, bb) + s["board_wait_sec"], 1) for a, bb in C.index]
    C["crow_m"] = [round(crow_m(lat[x], lon[x], lat[y], lon[y])) for x, y in zip(C.a_id, C.b_id)]
    lines_in = R.groupby(["a", "b"]).in_line.agg(lambda x: "/".join(sorted(set("/".join(x).split("/")))))
    lines_out = R.groupby(["a", "b"]).out_line.agg(lambda x: "/".join(sorted(set("/".join(x).split("/")))))
    C["in_line"], C["out_line"] = lines_in, lines_out
    taken = C[C.taken > 0].copy()
    taken["taken_by_time"] = [dict(Counter(R[(R.a == a) & (R.b == bb) & (R.outcome == "taken")].time))
                              for a, bb in taken.index]
    taken["line_pairs"] = [dict(Counter(zip(*[R[(R.a == a) & (R.b == bb) & (R.outcome == "taken")][c] for c in
                                             ("in_line", "out_line")])).most_common())
                           for a, bb in taken.index]
    taken["line_pairs"] = taken.line_pairs.apply(lambda d: {f"{k[0]}>{k[1]}": v for k, v in d.items()})
    taken = taken.sort_values("feed_s", ascending=False)
    # by pair of stations (both directions apart): changes declared, tested, taken, and the line pairs taken
    C["a_station"] = C.a_id.map(parent)
    C["b_station"] = C.b_id.map(parent)
    tk_trips = R[R.outcome == "taken"].assign(pair=lambda x: x.in_line + ">" + x.out_line)
    lp = tk_trips.groupby(["a_parent", "b_parent"]).pair.agg(lambda x: dict(Counter(x).most_common()))
    stations = C.groupby(["a_station", "b_station"]).agg(
        a_name=("a_name", "first"), b_name=("b_name", "first"), changes=("taken", "size"),
        changes_taken=("taken", lambda x: int((x > 0).sum())), trips_taken=("taken", "sum"),
        longest_taken_s=("feed_s", "max")).reset_index()
    stations["longest_taken_s"] = [int(C[(C.a_station == a) & (C.b_station == bb) & (C.taken > 0)].feed_s.max())
                                   if c else None for a, bb, c in zip(stations.a_station, stations.b_station,
                                                                      stations.changes_taken)]
    stations["line_pairs_taken"] = [lp.get((a, bb), {}) for a, bb in zip(stations.a_station, stations.b_station)]
    stations = stations.sort_values(["changes_taken", "trips_taken"], ascending=False)
    taken.reset_index(drop=True).to_csv(out_dir / f"taken_{tag}.csv", index=False)

    # CS1: Saint-Michel Notre-Dame and Cluny - La Sorbonne to Châtelet - Les Halles, and back
    R["excess"] = R.forced_minutes - R.minutes

    def cs1(frm, to):
        X = R[R.a_parent.isin(frm) & R.b_parent.isin(to)]
        t = X.groupby(["a_name", "in_line", "b_name", "out_line"]).agg(
            trips=("outcome", "size"), taken=("outcome", lambda x: int((x == "taken").sum())),
            one_ride=("outcome", lambda x: int((x == "one ride").sum())),
            other_same=("outcome", lambda x: int((x == "other change between the same stations").sum())),
            elsewhere=("outcome", lambda x: int((x == "changes elsewhere").sum())),
            forced_over_fastest_min=("excess", "median"),
            unreached=("outcome", lambda x: int((x == "unreached").sum()))).reset_index()
        return X, t

    X1, cs1_table = cs1(SAINT_MICHEL, CHATELET)
    X2, cs1_back = cs1(CHATELET, SAINT_MICHEL)
    tk = X1[X1.outcome == "taken"]
    pairs = Counter((i, o) for ins, outs in zip(tk.in_line, tk.out_line)
                    for i in ins.split("/") for o in outs.split("/"))
    # a taken trip counts against CS1 when none of its line pairs is one CS1 allows
    against = tk[[not any(i in CS1_FROM and o in CS1_TO for i in ins.split("/") for o in outs.split("/"))
                  for ins, outs in zip(tk.in_line, tk.out_line)]]
    allowed_taken = sorted({(i, o) for i, o in pairs if i in CS1_FROM and o in CS1_TO})
    log.info("CS1 taken line pairs: %s", dict(pairs))

    tested = len(C)
    n_taken = int((C.taken > 0).sum())
    outcomes = R.outcome.value_counts().to_dict()
    head = {
        "day": str(day), "times": args.times,
        "declared_pairs": n_declared, "between_stations": n_between, "between_rail_stops": len(tr),
        "tested": tested, "untestable": len(tr) - tested, "untestable_why": dict(untestable), "trips": int(len(T)), "routed": int(len(R)),
        "taken_changes": n_taken, "taken_share": n_taken / tested,
        "station_pairs_tested": int(len(stations)), "station_pairs_taken": int((stations.changes_taken > 0).sum()),
        "taken_trips": int(outcomes.get("taken", 0)), "trip_outcomes": outcomes,
        "taken_feed_s_median": float(taken.feed_s.median()) if len(taken) else None,
        "tested_feed_s_median": float(C.feed_s.median()),
        "cs1_changes": int(len(X1.groupby(["a", "b"]))), "cs1_trips": int(len(X1)),
        "cs1_taken_trips": int(len(tk)), "cs1_taken_line_pairs": {f"{i}>{o}": v for (i, o), v in pairs.items()},
        "cs1_against_trips": int(len(against)), "cs1_allowed_pairs_taken": [f"{i}>{o}" for i, o in allowed_taken],
        "cs1_back_taken_trips": int((X2.outcome == "taken").sum()), "cs1_back_trips": int(len(X2)),
        "cs1_back_outcomes": X2.outcome.value_counts().to_dict(),
        "cs1_outcomes": X1.outcome.value_counts().to_dict(),
        "cs1_instead_changes": X1[X1.outcome != "taken"].changes_at.fillna("").value_counts().head(12).to_dict(),
        "cs1_rides_when_taken": tk.rides.value_counts().to_dict(),
    }
    cols = ["a_name", "in_line", "b_name", "out_line", "taken", "trips", "feed_s", "idfm_s", "network_s", "crow_m",
            "taken_by_time", "line_pairs", "a_id", "b_id"]
    top_instead = (R[R.outcome != "taken"].groupby("outcome").size().to_dict())
    head["instead"] = top_instead
    results.record("declared_changes/taken", head,
                   {"taken": taken[cols].reset_index(drop=True), "stations": stations[stations.changes_taken > 0],
                    "cs1": cs1_table, "cs1_back": cs1_back})
    print(pd.Series(head).to_string())
    print(cs1_table.to_string())
    print(taken[cols[:10]].head(40).to_string())


if __name__ == "__main__":
    main()
