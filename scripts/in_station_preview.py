"""A preview of the corrected feed with ticket #80's changes inside a station (NOTES.md 2026-12-24, IS1), against the
v9 feed over every change of transfers.txt: how many move, by how much, and that only two kinds do. Those inside a
station (the pairs of the station pages, found there apart from the feed's marks), and those between two stations from
a stop with a platform, longer by half of it (retimed apart: scripts/street_changes_half_platform.py). In the feed, only
changes between two lines move inside a station, in the engine's table (the v9 bundle's walks with the preview's times, no network built) those of one line as well, that
lose the street floor. Beside it, the way out as first measured, without half the arriving platform, and the same table
for the 2031 network with its published times marked (scenarios.published_marks, in memory: no scenario feed written).

    uv run python scripts/in_station_preview.py     # results/transfers/in_station_preview.json

The feed is built once, from the full timetable v9 was built from, to data/processed/corrected/preview/ (nothing else
is written there, no network is built). Times include the boarding wait where they are the feed's, the engine's are
without it, as the bundle holds them. To run before corrections.VERSION goes past 9: the bundles read are v9's.
"""
from __future__ import annotations

import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

from idf_transit import bundle, corrections, engine, full_timetable, network, scenarios, station_access, street_changes
from idf_transit.config import PROCESSED, WALK_MM_PER_S, board_wait_s
from idf_transit.results import record

V9 = PROCESSED / "corrected" / "IDFM-corrected-v9-gtfs.zip"
PREVIEW = PROCESSED / "corrected" / "preview" / "IDFM-corrected-v9-in-station-preview-gtfs.zip"
KEY = ["from_stop_id", "to_stop_id"]


def table(feed: Path, name: str = "transfers") -> pd.DataFrame:
    with zipfile.ZipFile(feed) as z:
        return pd.read_csv(z.open(f"{name}.txt"), dtype=str, keep_default_na=False)


def engine_s(scenario: str, feed: Path, t: pd.DataFrame) -> np.ndarray:
    """The seconds the engine counts for each change of ``t`` (the scenario's bundle), nan when it has none."""
    import idf_raptor

    folder = Path(bundle.path_for(scenario))
    arr = lambda k: np.load(sorted(folder.rglob(f"{k}.npy"))[0], mmap_mode="r")  # noqa: E731
    off, tr = arr("street_transfer_offsets"), arr("street_transfers").reshape(-1, 2)
    ix = {s: i for i, s in enumerate(idf_raptor.gtfs_stop_ids(str(feed)))}
    out = np.full(len(t), np.nan)
    for k, (a, b) in enumerate(zip(t.from_stop_id, t.to_stop_id)):
        if a in ix and b in ix:
            seg = tr[off[ix[a]] // 2:off[ix[a] + 1] // 2]
            hit = np.flatnonzero(seg[:, 0] == ix[b])
            if len(hit):
                out[k] = seg[hit[0], 1] / WALK_MM_PER_S
    return out


def engine_table(scenario: str, feed: Path, t: pd.DataFrame) -> tuple[dict, pd.DataFrame]:
    """What the network build does with the times and marks of ``t`` on a v9 bundle's walks (already the longer of the
    feed's time and the streets): the counts, and the walks that move (from, to, now, new, in seconds)."""
    folder = sorted(Path(bundle.path_for(scenario)).glob("transit-*"))[0]
    a = {k: np.load(folder / f"{k}.npy") for k in ("street_transfer_offsets", "street_transfers")}
    idx, own = network._stop_index(str(feed)), (network.stop_index, network.read_gtfs)

    def built(x):
        network.stop_index, network.read_gtfs = lambda: idx, lambda name: x.replace("", np.nan)
        try:
            o = engine.with_idfm_transfers(a)
        finally:
            network.stop_index, network.read_gtfs = own
        assert np.array_equal(o["street_transfer_offsets"], a["street_transfer_offsets"])
        return o["street_transfers"].reshape(-1, 2)
    x = a["street_transfers"].reshape(-1, 2)
    assert np.array_equal(built(table(feed)), x), "the v9 feed doesn't give the v9 bundle back"
    y = built(t)
    assert np.array_equal(x[:, 0], y[:, 0])
    k = np.flatnonzero(x[:, 1] != y[:, 1])
    ids = np.array(list(idx))
    frm = np.repeat(np.arange(len(a["street_transfer_offsets"]) - 1), np.diff(a["street_transfer_offsets"]) // 2)
    m = pd.DataFrame({"from_stop_id": ids[frm[k]], "to_stop_id": ids[x[k, 0]], "now": x[k, 1] / WALK_MM_PER_S,
                      "new": y[k, 1] / WALK_MM_PER_S})
    m["saved"] = m.now - m.new
    marked = set(map(tuple, t[t.in_station.fillna("") != ""][KEY].to_numpy()))
    m["marked"] = [p in marked for p in map(tuple, m[KEY].to_numpy())]
    inside, rest = m[m.marked], m[~m.marked]
    return {"walks": len(x), "inside a station": moves(inside.saved), "the others": moves(rest.saved)}, m


def moves(saved: pd.Series) -> dict:
    """Of the changes that move, by ``saved`` seconds: how many get shorter and longer, and by how much."""
    s, l = saved[saved > 0], -saved[saved < 0]  # noqa: E741
    return {"move": len(s) + len(l), "shorter": len(s), "shorter by over 5 s": int((s > 5).sum()), "shorter by over 60 s": int((s > 60).sum()),
            "seconds saved on those over 5 s": q(s[s > 5]), "longer": len(l), "longer by over 5 s": int((l > 5).sum()),
            "longer by over 60 s": int((l > 60).sum()), "seconds added": q(l)}


def corrections_stop_lines(src: Path) -> pd.Series:
    from idf_transit.depth import _stop_lines

    return _stop_lines(corrections.split_path(src)).stop_id


def q(x) -> dict:
    return {k: round(float(x.quantile(v))) for k, v in (("p25", .25), ("median", .5), ("p75", .75), ("max", 1))} if len(x) else {}


def main() -> None:
    src = full_timetable.path()
    assert V9.with_suffix(".source").read_text().strip() == src.name, "v9 is of another full timetable"
    if not PREVIEW.exists():
        part = PREVIEW.with_suffix(".part")
        corrections.build(src, part)
        part.rename(PREVIEW)

    with zipfile.ZipFile(V9) as a, zipfile.ZipFile(PREVIEW) as b:
        crc = [{i.filename: i.CRC for i in z.infolist()} for z in (a, b)]
    others = sorted(n for n in crc[0].keys() | crc[1].keys() if crc[0].get(n) != crc[1].get(n))
    old, new = table(V9), table(PREVIEW)
    assert old[KEY].equals(new[KEY]) and old.transfer_type.equals(new.transfer_type)
    d = new.assign(before=old.min_transfer_time.astype(int), after=new.min_transfer_time.astype(int))
    d["saved"] = d.before - d.after

    # the pairs the station pages call a change between two lines inside a station
    station, lines = {}, {}
    for s in station_access.data()["stations"]:
        for p in s["platforms"]:
            station[p["id"]], lines[p["id"]] = s["slug"], "/".join(p["lines"])
    page = np.array([a in station and a != b and station[a] == station.get(b) for a, b in zip(d.from_stop_id, d.to_stop_id)])
    marked = (d.in_station != "").to_numpy()
    d["station"], d["from_line"], d["to_line"] = d.from_stop_id.map(station), d.from_stop_id.map(lines), d.to_stop_id.map(lines)
    # between two stations, from a stop of a rail line (found from the feed's own stations and stops)
    st, rail = street_changes.stations(table(V9, "stops"), table(V9, "pathways")), set(corrections_stop_lines(src))
    between_st = np.array([a in rail and st[a] != st[b] for a, b in zip(d.from_stop_id, d.to_stop_id)])
    every = d[marked].copy()
    every["engine_now"] = engine_s("current", V9, every)
    every["engine_new"] = (every.after - board_wait_s()).clip(lower=0)
    every["engine_saved"] = every.engine_now - every.engine_new
    between = every.from_line != every.to_line
    i, one = every[between].copy(), every[~between]
    moved = i[i.saved != 0]

    # the way out for every change between two lines, taken or not, without and with half the arriving platform
    from idf_transit.depth import station_rule
    from idf_transit.station_platforms import generated

    gen, rule = generated(corrections.split_path(src)), station_rule()
    ways = street_changes.out_and_in(table(PREVIEW, "stops"), table(PREVIEW, "pathways"), list(zip(i.from_stop_id, i.to_stop_id)))
    i["rule_s"] = i.station_s.astype(int) - board_wait_s()
    i["out_first"] = [ways.get(k, [np.nan])[0] for k in zip(i.from_stop_id, i.to_stop_id)]
    halves = np.array([corrections.half_platform_s(gen[x], *rule) if x in gen else 0.0 for x in i.from_stop_id])
    i["out_s"], i["out_first"] = i.out_first, i.out_first - halves  # the feed's ways out count it since v12 (corrections.exit_pathways)
    first = i[i.rule_s - i.out_first.round() > 5]

    sf = table(scenarios.feed_path("current-stepfree"))
    kept = set(zip(sf.from_stop_id, sf.to_stop_id))
    # the step-free feed the preview would give (step_free.filter_feed keeps the same stops): every kept change against today's
    m = sf[[*KEY, "min_transfer_time"]].merge(street_changes.without_out_and_in(new), on=KEY, suffixes=("_now", ""))
    assert len(m) == len(sf) == len(sf[KEY].drop_duplicates())
    sfd = m.min_transfer_time_now.astype(int) - m.min_transfer_time.astype(int)
    sfb = np.array([st[a] != st[b] for a, b in zip(m.from_stop_id, m.to_stop_id)])
    sfi = i[[x in kept for x in zip(i.from_stop_id, i.to_stop_id)]]
    gfeed = scenarios.feed_path("gpe2031")
    g = table(gfeed)
    ours = (g.from_stop_id.str.startswith("GPE:") | g.to_stop_id.str.startswith("GPE:")).to_numpy()
    rows = scenarios.published_marks(g[ours].to_dict("records"), scenarios.sgp_transfers())
    gpe = pd.DataFrame(rows).assign(engine_now=engine_s("gpe2031", gfeed, g[ours]))
    gpe["in_station"] = gpe.in_station.fillna("")
    gpe["feed_s"] = (gpe.min_transfer_time.astype(int) - board_wait_s()).clip(lower=0)
    gpe["floor_adds"] = gpe.engine_now - gpe.feed_s
    pub, proj = gpe[gpe.in_station != ""], gpe[gpe.in_station == ""]
    gcounts, _ = engine_table("gpe2031", gfeed, pd.concat([g[~ours].assign(in_station=""), gpe[[*g.columns, "in_station"]]]))
    counts, _ = engine_table("current", V9, new)
    head = {
        "changes in transfers.txt": len(d), "marked inside a station": len(every), "of which between two lines": len(i),
        "marked, the pages' pairs exactly": bool((page == marked).all()),
        "files of the feed that differ": others,
        "feed times that move": int((d.saved != 0).sum()),
        "feed, inside a station": moves(i.saved),
        "feed, inside a station, the 4 of surface_transfers.csv apart": moves(i.saved[i.in_station != "surface"]),
        "feed, between two stations": moves(d.saved[between_st]),
        "feed, neither": int((d.saved != 0).sum() - (i.saved != 0).sum() - (d.saved[between_st] != 0).sum()),
        "out and back in taken": int((every.exit_id != "").sum()),
        "in stations": int(moved.station.nunique()),
        "by where the station's time comes from": i.in_station.value_counts().to_dict(),
        "engine's table": counts,
        "engine: changes between two lines that move by over 5 s": int((i.engine_saved.abs() > 5).sum()),
        "engine: of which longer": int((i.engine_saved < -5).sum()),
        "engine: shorter by over 60 s": int((i.engine_saved > 60).sum()),
        "engine median s: now": round(float(i.engine_now.median())), "engine median s: new": round(float(i.engine_new.median())),
        "engine: seconds saved between two lines, on those over 5 s": q(i.engine_saved[i.engine_saved > 5]),
        "engine median s: rule alone": round(float(i.rule_s.median())),
        "one line, two platforms: changes": len(one), "one line: shorter by over 5 s without the floor": int((one.engine_saved > 5).sum()),
        "one line: seconds saved on those": q(one.engine_saved[one.engine_saved > 5]),
        "first measure, no half platform: shorter than the rule by over 5 s": len(first),
        "first measure: engine median s": round(float(np.fmin(i.rule_s, i.out_first.round()).median())),
        "step-free, current network: changes kept": len(sfi), "step-free: of which out and back in for the walker": int((sfi.exit_id != "").sum()),
        "step-free: the feed's changes between two stations, against today": {"changes": int(sfb.sum()), **moves(sfd[sfb])},
        "step-free: the feed's changes inside a station, against today": {"changes": int((~sfb).sum()), **moves(sfd[~sfb])},
        "GPE 2031: changes of its platforms": len(gpe), "GPE 2031: at a published time": len(pub),
        "GPE 2031: the engine's table, published times as they are": gcounts,
        "GPE 2031: at the project's own time, left as today": len(proj),
        "GPE 2031: of those, lengthened by the floor by over 5 s": int((proj.floor_adds > 5).sum()),
        "GPE 2031: seconds the floor adds on those": q(proj.floor_adds[proj.floor_adds > 5]),
    }
    cols = ["station", "from_line", "to_line", "in_station", "before", "station_s", "after", "engine_now", "engine_new"]
    tables = {"not on the rule": i[i.in_station != "rule"].sort_values(cols[:4])[cols + KEY],
              "ground checks, medians": i[[k in {("chatelet-les-halles", "A", "7"), ("chatelet-les-halles", "4", "B/D"),
                                                 ("gare-de-lyon", "D", "1")} for k in zip(i.station, i.from_line, i.to_line)]]
              .groupby(["station", "from_line", "to_line"])[["engine_now", "rule_s", "out_first", "out_s", "engine_new"]]
              .median().round().reset_index(),
              "GPE 2031, the project's own times": proj[[*KEY, "feed_s", "engine_now", "floor_adds"]],
              "GPE 2031, most lengthened today": pub.sort_values("floor_adds", ascending=False)[
                  [*KEY, "feed_s", "engine_now", "floor_adds"]].head(20),
              "most saved in the feed": moved.sort_values("saved", ascending=False)[cols].head(40)}
    print(record("transfers/in_station_preview", head, tables, v9=V9.name, preview=PREVIEW.name))
    for k, v in head.items():
        print(f"  {k}: {v}")
    for k in ("ground checks, medians", "not on the rule", "GPE 2031, the project's own times"):
        print(tables[k].to_string())


if __name__ == "__main__":
    main()
