"""SP1 (the maintainer's rule, NOTES.md 2026-12-22): a platform per line where IDFM shares one stop between lines
on separate tracks. Measures which shared stops split and what it does to the entrance-to-platform times.

    uv run python scripts/sp1_platforms.py [--before FEED] [--after FEED]

FEED defaults: the v9 preview feeds (data/processed/corrected/preview/), before (no split) and after (built with
SP1). Writes results/platforms/sp1.json: every stop IDFM shares between lines (split or not, with how far apart
their own platforms are), and for each line of a split stop its entrance-to-platform times, before and after
(min, median, max over its entrances, seconds), and the transfers at Saint-Michel Notre-Dame.
"""
from __future__ import annotations

import argparse
import statistics
import zipfile
from pathlib import Path

import pandas as pd

from idf_transit import station_platforms as sp
from idf_transit.config import PROCESSED, SOURCES
from idf_transit.depth import _stop_lines
from idf_transit.results import record

PREVIEW = PROCESSED / "corrected" / "preview"


def _read(feed: Path, name: str) -> pd.DataFrame:
    with zipfile.ZipFile(feed) as zf:
        return pd.read_csv(zf.open(name), dtype=str, keep_default_na=False)


def entry_times(feed: Path) -> dict[tuple[str, str], int]:
    """(entrance, stop) -> the shortest pathway time from the entrance to the stop."""
    st = _read(feed, "stops.txt").set_index("stop_id").location_type
    pw = _read(feed, "pathways.txt")
    out = {}
    for a, b, t, bi in zip(pw.from_stop_id, pw.to_stop_id, pw.traversal_time, pw.is_bidirectional):
        for e, s, ok in ((a, b, True), (b, a, bi == "1")):
            if ok and st.get(e) == "2" and st.get(s) != "2":
                out[(e, s)] = min(int(round(float(t))), out.get((e, s), 10 ** 9))
    return out


def stats(xs: list[int]) -> dict:
    return {"n": len(xs), "min": min(xs), "median": statistics.median(xs), "max": max(xs)} if xs else {"n": 0}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--before", type=Path, default=PREVIEW / "IDFM-corrected-v9-preview-gtfs.zip")
    ap.add_argument("--after", type=Path, default=PREVIEW / "IDFM-corrected-v9-sp1-preview-gtfs.zip")
    a = ap.parse_args()
    raw = SOURCES["gtfs"].path
    compared = sp.compare_lines(raw)
    groups = {k: c["groups"] for k, c in compared.items() if len(c["groups"]) > 1}
    L = sp.lengths()
    names = _read(raw, "stops.txt").set_index("stop_id").stop_name
    sl = _stop_lines(raw)
    shared = {s: sorted({x for x in g.line if x in L}) for s, g in sl.groupby("stop_id")}
    shared = {s: ls for s, ls in shared.items() if len(ls) > 1}

    after_lines = _stop_lines(a.after)
    line_stop = {(s.split(sp.SPLIT_TAG)[0], x): s for s, x in zip(after_lines.stop_id, after_lines.line)}
    t0, t1 = entry_times(a.before), entry_times(a.after)

    stops, changes = [], []
    for s, ls in sorted(shared.items(), key=lambda kv: names[kv[0]]):
        gs = groups.get(s)
        c = compared.get(s, {"groups": [], "gaps": {}, "loose": ls})
        stops.append({"stop_id": s, "station": names[s], "lines": "/".join(ls), "split": bool(gs),
                      "groups": " | ".join("/".join(g["lines"]) for g in c["groups"]),
                      "apart_m": c["gaps"], "no_own_track": "/".join(c["loose"])})
        if not gs:
            continue
        for x in ls:
            new = line_stop.get((s, x), s)
            ents = sorted({e for (e, q) in t0 if q == s} | {e for (e, q) in t1 if q == new})
            before = [t0[(e, s)] for e in ents if (e, s) in t0]
            after = [t1[(e, new)] for e in ents if (e, new) in t1]
            delta = [t1[(e, new)] - t0[(e, s)] for e in ents if (e, s) in t0 and (e, new) in t1]
            changes.append({"station": names[s], "line": x, "stop_after": new,
                            **{f"before_{k}": v for k, v in stats(before).items()},
                            **{f"after_{k}": v for k, v in stats(after).items()},
                            **{f"delta_{k}": v for k, v in stats(delta).items()}})

    sm = [s for s in names.index if names[s] in ("Saint-Michel Notre-Dame", "Saint-Michel")]
    tr0, tr1 = _read(a.before, "transfers.txt"), _read(a.after, "transfers.txt")
    rail = set(_stop_lines(a.after).stop_id)
    line_of = after_lines.groupby("stop_id").line.agg(lambda x: "/".join(sorted(set(x))))

    def at_sm(t):
        base = t.from_stop_id.str.split(sp.SPLIT_TAG).str[0]
        to_base = t.to_stop_id.str.split(sp.SPLIT_TAG).str[0]
        return t[(base.isin(sm) | to_base.isin(sm)) & t.from_stop_id.isin(rail) & t.to_stop_id.isin(rail)
                 & (t.from_stop_id != t.to_stop_id)]
    m = at_sm(tr1).merge(at_sm(tr0), on=["from_stop_id", "to_stop_id"], how="outer", suffixes=("", "_before"))
    sm_tr = [{"from": f"{names[r.from_stop_id.split(sp.SPLIT_TAG)[0]]} {line_of.get(r.from_stop_id, '?')} ({r.from_stop_id})",
              "to": f"{names[r.to_stop_id.split(sp.SPLIT_TAG)[0]]} {line_of.get(r.to_stop_id, '?')} ({r.to_stop_id})",
              "before_s": r.min_transfer_time_before or None, "after_s": r.min_transfer_time or None}
             for r in m.itertuples()]

    split = [s for s in stops if s["split"]]
    path = record("platforms/sp1", {
        "shared_stops": len(stops), "split": len(split),
        "split_stations": [f"{s['station']} ({s['groups']})" for s in split],
        "split_m": sp.SPLIT_M, "split_snap_m": sp.SPLIT_SNAP_M,
        "lines_moved": sum(1 for c in changes if c["stop_after"] != next(s["stop_id"] for s in stops
                                                                           if s["station"] == c["station"])),
    }, tables={"stops": stops, "access": changes, "saint_michel_transfers": sm_tr},
        before=a.before.name, after=a.after.name)
    print(path)
    pd.set_option("display.width", 250)
    print(pd.DataFrame(changes).to_string())
    print(pd.DataFrame(sm_tr).to_string())


if __name__ == "__main__":
    main()
