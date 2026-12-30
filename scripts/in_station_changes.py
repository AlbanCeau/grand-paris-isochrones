"""Changes between lines inside one station (NOTES.md 2026-12-24, IS1): the rule's time (the feed's), the time the
engine counts (the bundle's: the longer of the rule and R5's walk through the streets between the stops), and the way
out and back in (street_changes.py: the best exit, the walk on the model's streets, the best entrance).

    uv run python scripts/in_station_changes.py     # results/transfers/in_station_changes.json; no network rebuilt

Every time without the boarding wait, which every boarding gets. The first measure (2026-12-24): the way out starts at
the platform's point nearest the exit, without the half platform the rule walks. With it, as the feed has it since:
scripts/in_station_preview.py.
"""
from __future__ import annotations

import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

from idf_transit import bundle, station_access, street_changes
from idf_transit.config import board_wait_s
from idf_transit.network import feed_file
from idf_transit.results import record


def main() -> None:
    import idf_raptor

    feed, folder = Path(feed_file("current")), Path(bundle.path_for("current"))
    with zipfile.ZipFile(feed) as zf:
        stops, pathways, transfers = (pd.read_csv(zf.open(f"{n}.txt"), dtype=str, keep_default_na=False)
                                      for n in ("stops", "pathways", "transfers"))
    station, lines = {}, {}
    for s in station_access.data()["stations"]:
        for p in s["platforms"]:
            station[p["id"]], lines[p["id"]] = s["slug"], "/".join(p["lines"])
    a, b = transfers.from_stop_id, transfers.to_stop_id
    t = transfers[[x in station and y in station and station[x] == station[y] and lines[x] != lines[y]
                   for x, y in zip(a, b)]].reset_index(drop=True)
    # every stop its own station: street_transfers times the pairs inside a station as it does those between two
    own = street_changes.stations
    street_changes.stations = lambda st, pw: {i: i for i in st.stop_id}
    try:
        _, d = street_changes.street_transfers(stops, pathways, t, board_wait=0)
    finally:
        street_changes.stations = own
    ix = {s: i for i, s in enumerate(idf_raptor.gtfs_stop_ids(str(feed)))}
    arr = lambda k: np.load(next(folder.rglob(f"{k}.npy")), mmap_mode="r")  # noqa: E731
    off, tr = arr("street_transfer_offsets"), arr("street_transfers").reshape(-1, 2)
    from idf_transit.config import WALK_MM_PER_S

    def engine(x, y):
        seg = tr[off[ix[x]] // 2:off[ix[x] + 1] // 2]
        k = np.flatnonzero(seg[:, 0] == ix[y])
        return seg[k[0], 1] / WALK_MM_PER_S if len(k) else np.nan

    if "in_station" in t:  # a feed after v9 (ticket #80): its time may be the way out's, the rule's is beside it
        d["before_s"] = t.station_s.astype(int).to_numpy()
    d["rule"] = (d.before_s - board_wait_s()).clip(lower=0).astype(float)
    d["engine"] = [engine(x, y) for x, y in zip(d.from_stop_id, d.to_stop_id)]
    d["out_in"] = d.street_s.astype(float)
    d["new"] = np.fmin(d.rule, d.out_in)
    d["station"], d["from_line"], d["to_line"] = d.from_stop_id.map(station), d.from_stop_id.map(lines), d.to_stop_id.map(lines)
    d["gain"] = d.rule - d.out_in
    short = d[d.gain > 5]
    q = lambda x: {k: round(float(x.quantile(v))) for k, v in (("p25", .25), ("median", .5), ("p75", .75), ("max", 1))}  # noqa: E731
    head = {"changes": len(d), "timed out and back in": int(d.out_in.notna().sum()),
            "out and back in shorter than the rule by over 5 s": len(short), "in stations": int(short.station.nunique()),
            "by over 60 s": int((d.gain > 60).sum()), "seconds saved on those": q(short.gain) if len(short) else {},
            "engine longer than the rule by over 5 s": int((d.engine - d.rule > 5).sum()),
            "median s: engine now": round(float(d.engine.median())), "median s: rule": round(float(d.rule.median())),
            "median s: proposal": round(float(d.new.median())),
            "changes shortened by over 60 s against the engine now": int((d.engine - d.new > 60).sum())}
    cols = ["station", "from_line", "to_line", "rule", "engine", "out_in", "new", "walk_m"]
    top = short.sort_values("gain", ascending=False)[cols].head(40)
    ch = d[d.station == "chatelet-les-halles"].groupby(["from_line", "to_line"])[["rule", "engine", "out_in", "new"]].median().round().reset_index()
    print(record("transfers/in_station_changes", head, {"most shortened out and back in": top, "chatelet-les-halles": ch}))
    for k, v in head.items():
        print(f"  {k}: {v}")
    print(top.groupby(["station", "from_line", "to_line"])[["rule", "engine", "out_in", "walk_m"]].median().round().head(25).to_string())
    print(ch[(ch.engine - ch.rule > 5) | (ch.out_in < ch.rule)].to_string())


if __name__ == "__main__":
    main()
