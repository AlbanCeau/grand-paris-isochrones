"""What counting half the arriving platform does to the changes between two different stations (ticket #80), measured on
the v9 feed before the maintainer's decision to count it (2026-12-24), and since then checked against the preview
feed built with it (scripts/in_station_preview.py).

    uv run python scripts/street_changes_half_platform.py     # results/transfers/street_changes_half_platform.json

On the v9 feed: each change timed again as it was built (checked against the feed), then with the half platform of the
stop one gets off at (corrections.half_platform_s, nothing at a bus stop), under the same cap.
"""
from __future__ import annotations

import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

from idf_transit import bundle, corrections, full_timetable, station_access
from idf_transit.config import PROCESSED, WALK_MM_PER_S, board_wait_s
from idf_transit.depth import _stop_lines, station_rule
from idf_transit.results import record
from idf_transit.station_platforms import generated
from idf_transit.street_changes import out_and_in, stations

V9 = PROCESSED / "corrected" / "IDFM-corrected-v9-gtfs.zip"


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


def q(x) -> dict:
    return {k: round(float(x.quantile(v))) for k, v in (("p25", .25), ("median", .5), ("p75", .75), ("max", 1))} if len(x) else {}


def main() -> None:
    split, wait = corrections.split_path(full_timetable.path()), board_wait_s()
    stops, pathways, t = (table(V9, n) for n in ("stops", "pathways", "transfers"))
    st = stations(stops, pathways)
    d = t[[a != b and a in st and b in st and st[a] != st[b] for a, b in zip(t.from_stop_id, t.to_stop_id)]].copy()
    d["now"] = d.min_transfer_time.astype(int)
    pairs = list(zip(d.from_stop_id, d.to_stop_id))
    ways = out_and_in(stops, pathways, pairs)
    cap = corrections.unpadded_caps(table(split), set(_stop_lines(split).stop_id))
    rule = station_rule()
    half = {s: corrections.half_platform_s(g, *rule) for s, g in generated(split).items()}
    d["street"] = [ways[k][0] + wait if k in ways else np.nan for k in pairs]
    d["cap"] = [cap.get(k, np.inf) for k in pairs]
    d["half"] = d.from_stop_id.map(half).fillna(0.0)
    timed = d[d.street.notna()].copy()
    mismatch = int((np.minimum(timed.street.round(), timed.cap) != timed.now).sum())
    walked = (timed.street + timed.half).round()
    timed["new"], timed["held"] = np.minimum(walked, timed.cap), walked > timed.cap
    timed["held_now"] = timed.street.round() > timed.cap
    timed["added"] = timed.new - timed.now
    timed["engine_now"] = engine_s("current", V9, timed)  # already the longer of the feed's time and the streets
    timed["engine_added"] = (timed.new - wait - timed.engine_now).clip(lower=0)
    rail = timed[timed.half > 0]
    moved = rail[rail.added > 0]
    name, lines = {}, {}
    for s in station_access.data()["stations"]:
        for p in s["platforms"]:
            name[p["id"]], lines[p["id"]] = s["name"], "/".join(p["lines"])
    on = moved[moved.from_stop_id.isin(name) & moved.to_stop_id.isin(name)]
    on = on.assign(**{"from": on.from_stop_id.map(name) + " " + on.from_stop_id.map(lines),
                      "to": on.to_stop_id.map(name) + " " + on.to_stop_id.map(lines)})
    built = table(V9.parent / "preview" / "IDFM-corrected-v9-in-station-preview-gtfs.zip")
    built = dict(zip(zip(built.from_stop_id, built.to_stop_id), built.min_transfer_time.astype(int)))
    kept = d[d.street.isna()]
    off = sum(built[k] != v for k, v in zip(zip(timed.from_stop_id, timed.to_stop_id), timed.new)) + sum(
        built[k] != v for k, v in zip(zip(kept.from_stop_id, kept.to_stop_id), kept.now))
    head = {
        "changes between stations whose time in the preview feed is another": off,
        "changes between stations": len(d), "timed through the streets": len(timed), "of which not as the feed has them": mismatch,
        "from a stop with a platform": len(rail), "of which already held by the cap": int(rail.held_now.sum()),
        "would move": len(moved), "by over 5 s": int((moved.added > 5).sum()), "by over 60 s": int((moved.added > 60).sum()),
        "seconds added": q(moved.added), "of those that move, held by the cap then": int(moved.held.sum()),
        "would move, to a bus stop": int((~moved.to_stop_id.isin(name)).sum()),
        "would move, between two stations of the pages": len(on), "seconds added there": q(on.added),
        "of those, held by the cap then": int(on.held.sum()),
        "engine: would move by over 5 s (the street floor hides the rest)": int((moved.engine_added > 5).sum()),
        "engine: seconds added on those": q(moved.engine_added[moved.engine_added > 5]),
        "engine: of which between two stations of the pages": int((on.engine_added > 5).sum()),
    }
    top = (on.groupby(["from", "to"]).agg(now=("now", "median"), new=("new", "median"), added=("added", "median"),
                                          cap=("cap", "median"), half=("half", "median"), changes=("now", "size"))
           .round().reset_index().sort_values(["added", "from", "to"], ascending=[False, True, True]).head(25))
    print(record("transfers/street_changes_half_platform", head, {"pages' pairs that would move most, medians": top}, feed=V9.name))
    for k, v in head.items():
        print(f"  {k}: {v}")
    print(top.to_string())


if __name__ == "__main__":
    main()
