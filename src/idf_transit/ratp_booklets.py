"""RATP's station guides matched to the feed's stops (corrections/ratp_booklets.csv, scripts/ratp_booklets.py).

``matched(feed)``: one row per stop point of a booklet station, on the booklet's line: stop_id, line, station,
step_free, depth_class, depth_min_m, depth_max_m, source (booklet URL and page). Used by the depth table (depth bracket,
depth.access_depths) and by the step-free network (a booklet that says step-free overrides IDFM's rating).
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from pathlib import Path

import pandas as pd

from .config import ROOT

TABLE = ROOT / "corrections" / "ratp_booklets.csv"


def norm(name: str) -> str:
    """A station name for matching: dashes, apostrophes and accents out, "St" spelt out."""
    x = re.sub(r"[–—\-'’.,()]", " ", name)
    x = unicodedata.normalize("NFKD", x).encode("ascii", "ignore").decode().lower()
    x = re.sub(r"\bst\b", "saint", x)
    x = re.sub(r"\bste\b", "sainte", x)
    return re.sub(r"\s+", " ", x).strip()


@lru_cache(maxsize=4)
def matched(feed: Path) -> pd.DataFrame:
    from .depth import _stop_lines

    cols = ["stop_id", "line", "station", "step_free", "depth_class", "floors", "depth_min_m", "depth_max_m", "source"]
    if not TABLE.exists():
        return pd.DataFrame(columns=cols)
    b = pd.read_csv(TABLE, dtype={"line": str})
    sl = _stop_lines(feed)
    sl = sl.assign(n=sl.stop_name.fillna("").map(norm))
    rows = []
    for r in b.itertuples():
        n = norm(r.station)
        on = sl[sl.line == r.line]
        hit = on[on.n == n]
        if hit.empty:  # a longer or shorter official name ("Porte Dauphine (Maréchal de Lattre de Tassigny)")
            hit = on[on.n.str.startswith(n + " ") | on.n.str.endswith(" " + n) | on.n.map(lambda m: n.startswith(m + " "))]
        for sid in hit.stop_id.unique():
            rows.append({"stop_id": sid, "line": r.line, "station": r.station, "step_free": bool(r.step_free),
                         "depth_class": r.depth_class if isinstance(r.depth_class, str) else "",
                         "floors": r.floors,
                         "depth_min_m": r.depth_min_m, "depth_max_m": r.depth_max_m,
                         "source": f"RATP station guide {r.source} p. {r.pdf_page}"})
    return pd.DataFrame(rows, columns=cols)
