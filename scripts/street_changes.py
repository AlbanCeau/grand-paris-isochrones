"""Changes between stations through the streets (the maintainer's rule, NOTES.md 2026-12-22, corrected feed v9):
what the rule does to the changes IDFM declares between two different stations.

    uv run python scripts/street_changes.py [--before FEED] [--after FEED]

BEFORE: the v9 SP1 preview without the rule, AFTER: with it (data/processed/corrected/preview/). Times each change
between stations again with idf_transit.street_changes (the best exit, the walk on the feed's street graph, the
best entrance, the boarding wait), checks that AFTER holds those times, and writes results/transfers/street_changes.json:
how many changes move, the distribution of the change, the biggest moves both ways, and Saint-Michel Notre-Dame's
changes to Châtelet in detail.
"""
from __future__ import annotations

import argparse
import zipfile
from pathlib import Path

import pandas as pd

from idf_transit.config import PROCESSED, SOURCES
from idf_transit.corrections import split_feed, unpadded_caps
from idf_transit.depth import _stop_lines
from idf_transit.results import record
from idf_transit.street_changes import Walker, street_transfers

PREVIEW = PROCESSED / "corrected" / "preview"
SM = "IDFM:monomodalStopPlace:44877"


def _read(feed: Path, name: str) -> pd.DataFrame:
    with zipfile.ZipFile(feed) as zf:
        return pd.read_csv(zf.open(name), dtype=str, keep_default_na=False)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--before", type=Path, default=PREVIEW / "IDFM-corrected-v9-sp1-nostreets-preview-gtfs.zip")
    ap.add_argument("--after", type=Path, default=PREVIEW / "IDFM-corrected-v9-sp1-preview-gtfs.zip")
    a = ap.parse_args()
    stops, pathways, transfers = (_read(a.before, n) for n in ("stops.txt", "pathways.txt", "transfers.txt"))
    walker = Walker()
    split = split_feed(SOURCES["gtfs"].path)  # the corrected build's input: its declared times give the caps
    cap = unpadded_caps(_read(split, "transfers.txt"), set(_stop_lines(split).stop_id))
    _, d = street_transfers(stops, pathways, transfers, walker, cap=cap)
    after = _read(a.after, "transfers.txt")
    held = dict(zip(zip(after.from_stop_id, after.to_stop_id), after.min_transfer_time.astype(int)))
    d["feed_s"] = [held.get((f, t)) for f, t in zip(d.from_stop_id, d.to_stop_id)]
    mismatch = int((d.feed_s != d.after_s).sum())

    names = stops.set_index("stop_id").stop_name
    rail = set(_stop_lines(a.before).stop_id)
    lines = _stop_lines(a.before).groupby("stop_id").line.agg(lambda x: "/".join(sorted(set(x))))
    d["kind"] = ["rail" if f in rail and t in rail else "bus" if f not in rail and t not in rail else "rail-bus"
                 for f, t in zip(d.from_stop_id, d.to_stop_id)]
    d["delta_s"] = d.after_s - d.before_s
    d["capped"] = d.street_s > d.after_s
    d["from"] = [f"{names[x]} {lines.get(x, 'bus')}" for x in d.from_stop_id]
    d["to"] = [f"{names[x]} {lines.get(x, 'bus')}" for x in d.to_stop_id]
    t = d.dropna(subset=["street_s"])

    def dist(x):
        q = x.delta_s
        return {"n": len(x), "moved": int((q != 0).sum()), "shorter": int((q < 0).sum()), "longer": int((q > 0).sum()),
                "capped": int(x.capped.sum()),
                "before_median_s": float(x.before_s.median()), "after_median_s": float(x.after_s.median()),
                "delta_min_s": float(q.min()), "delta_p10_s": float(q.quantile(.1)), "delta_median_s": float(q.median()),
                "delta_p90_s": float(q.quantile(.9)), "delta_max_s": float(q.max())}
    cols = ["from", "to", "kind", "before_s", "street_s", "cap_s", "after_s", "delta_s", "walk_m", "exit", "entrance"]
    sm = t[t.from_stop_id.str.startswith(SM) | t.to_stop_id.str.startswith(SM)]
    sm = sm[[("Châtelet" in x) or ("Châtelet" in y) for x, y in zip(sm["from"], sm["to"])]]
    path = record("transfers/street_changes", {
        "between_stations": len(d), "timed": len(t), "kept_not_linked_or_far": len(d) - len(t),
        "after_feed_mismatches": mismatch, "all": dist(t),
        **{k: dist(g) for k, g in t.groupby("kind")},
    }, tables={"shorter": t.nsmallest(25, "delta_s")[cols], "longer": t.nlargest(25, "delta_s")[cols],
               "rail_shorter": t[t.kind == "rail"].nsmallest(25, "delta_s")[cols],
               "rail_longer": t[t.kind == "rail"].nlargest(25, "delta_s")[cols],
               "capped_most": t.assign(held_s=t.street_s - t.after_s).nlargest(25, "held_s")[cols],
               "saint_michel_chatelet": sm.sort_values(["from", "to"])[cols]},
        before=a.before.name, after=a.after.name, streets=walker.folder.name)
    print(path)
    pd.set_option("display.width", 250)
    print(pd.DataFrame({k: dist(g) for k, g in [("all", t)] + list(t.groupby("kind"))}).T.to_string())
    print(sm[cols].to_string())


if __name__ == "__main__":
    main()
