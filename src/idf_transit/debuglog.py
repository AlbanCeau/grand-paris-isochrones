"""What the map last showed in the browser, for pointing at anomalies.

On localhost the page (templates/map.html, ``debugPost``) reports each click
and hover route to the server it came from (the live server or the static
site's): POST /__debug/<kind>. Both servers hand those requests to ``receive``,
which keeps them in outputs/debug/:

    events.jsonl        every click and hover, in order
    last_click.json     the last click: position, network, departure, modes
                        taken out, tab, panel text, the server's meta
    last_minutes.bin    the minutes it drew (one byte per cell, then the
                        compared network's when there is one)
    last_snapshot.png   the map canvas after drawing
    last_hover.json     the last hover route shown

``scripts/last_click.py`` recomputes the last click with the reference engine
and compares.
"""

from __future__ import annotations

import json
import time

from .config import OUTPUTS

DIR = OUTPUTS / "debug"
KINDS = {"click": "last_click.json", "hover": "last_hover.json", "minutes": "last_minutes.bin",
         "snapshot": "last_snapshot.png"}
MAX_BYTES = 8 << 20


def receive(path: str, body: bytes) -> bool:
    """Stores a /__debug/<kind> POST; False if the path isn't one."""
    kind = path.removeprefix("/__debug/")
    if not path.startswith("/__debug/") or kind not in KINDS or len(body) > MAX_BYTES:
        return False
    DIR.mkdir(parents=True, exist_ok=True)
    (DIR / KINDS[kind]).write_bytes(body)
    if kind in ("click", "hover"):
        with open(DIR / "events.jsonl", "a") as f:
            f.write(json.dumps({"kind": kind, "received": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                **json.loads(body)}) + "\n")
    return True
