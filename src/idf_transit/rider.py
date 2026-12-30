"""The timed rider's planner (ticket #60; the user's rule, NOTES.md 2026-12-21, "An adaptive margin at changes").

Two riders. The show up and go rider is the model (R5's search, unchanged). The timed rider plans like IDFM's trip
planner (PRIM), then follows the plan's stops with the model's own change times, taking between two planned stops
the first vehicle of any line to reach the next one (rust/idf_raptor/src/rider.rs; the user's refinement, NOTES.md
2026-12-21 "The timed rider en route"). Its planner needs what the model's network doesn't carry:

- **IDFM's declared change times as published**: the raw feed's transfers.txt (``config.SOURCES["gtfs"]``, not the
  corrected feed, whose times are re-timed by the transfer rule and have the planner's margin taken out:
  ``corrections.unpadded_transfers``). ``declared`` reads them again from the file each time.
- **The planner's margins**, measured on PRIM's answers (results/prim_margins, NOTES.md 2026-12-21 "What margin PRIM
  does apply"): 2 min at a same stop (469 changes, never less), the walk plus 2 min where IDFM declares nothing
  (every rail change: declared time = PRIM's walk + 2 min, 1,853 of 1,853). The start margin is the user's decision
  (3 min early when the first line's next trip is 15 min or more away).
"""

from __future__ import annotations

import zipfile

import numpy as np
import pandas as pd

SAME_STOP_S = 120  # PRIM at a same stop (results/prim_margins: 2 min at least, 469 changes)
UNDECLARED_EXTRA_S = 120  # PRIM over its walk where IDFM declares nothing (the rail changes' + 2 min)
EARLY_S = 180  # the user (2026-12-21): "apply a flat 3 minutes margin to anyone walking to a stop there"
EARLY_HEADWAY_S = 15 * 60  # "there": the next vehicle to the planned stop 15 min or more after the planned one


def raw_transfers() -> pd.DataFrame:
    """The raw feed's transfers.txt (IDFM's declared change times as published): from_stop_id, to_stop_id,
    seconds."""
    from .config import SOURCES

    with zipfile.ZipFile(SOURCES["gtfs"].path) as z:
        t = pd.read_csv(z.open("transfers.txt"), dtype=str)
    t = t[t.transfer_type == "2"]  # 2 = minimum transfer time; the feed has no other kind
    return pd.DataFrame({"from": t.from_stop_id, "to": t.to_stop_id, "seconds": t.min_transfer_time.astype(float)})


def declared(stop_ids: list[str], raw: pd.DataFrame | None = None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """IDFM's declared change times between a network's stops (``stop_ids``: its stops in its own order), as the
    planner reads them: CSR by the stop changed from (offsets, targets ascending, whole seconds). Pairs with a stop
    the network doesn't have, and a stop to itself (the same-stop margin applies there), are left out; a pair
    declared twice keeps its shortest time."""
    raw = raw_transfers() if raw is None else raw
    index = {s: i for i, s in enumerate(stop_ids)}
    t = pd.DataFrame({"f": raw["from"].map(index), "t": raw["to"].map(index), "s": raw["seconds"]}).dropna()
    t = t.astype({"f": np.int64, "t": np.int64})
    t = t[t.f != t.t].groupby(["f", "t"], as_index=False).s.min().sort_values(["f", "t"])
    offsets = np.zeros(len(stop_ids) + 1, np.int64)
    np.add.at(offsets, t.f.to_numpy() + 1, 1)
    return np.cumsum(offsets), t.t.to_numpy(np.int32), np.round(t.s.to_numpy()).astype(np.int32)


def planner(n_stops: int, stop_ids: list[str], raw: pd.DataFrame | None = None):
    """``idf_raptor.Planner`` for a network: its stops' ids (in order)."""
    import idf_raptor

    if len(stop_ids) != n_stops:
        raise ValueError(f"{len(stop_ids)} stop ids for {n_stops} stops")
    off, tg, secs = declared(stop_ids, raw)
    return idf_raptor.Planner(n_stops, off, tg, secs, undeclared_extra_s=UNDECLARED_EXTRA_S, same_stop_s=SAME_STOP_S,
                              early_s=EARLY_S, early_headway_s=EARLY_HEADWAY_S)
