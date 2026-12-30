"""Client for IDFM's journey planner (PRIM / Navitia), with an on-disk cache.

Every response is cached in data/cache/prim/ under a hash of the request
parameters, so reruns cost no quota. The key comes from $PRIM_API_KEY or the
project's git-ignored .env; it is sent as a header and never logged.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import time

import requests

from .config import CACHE, ROOT, WALK_SPEED_M_S

URL = "https://prim.iledefrance-mobilites.fr/marketplace/v2/navitia/journeys"
MIN_INTERVAL_S = 0.4  # between uncached requests: the quota is shared, stay gentle

_last_call = 0.0


def api_key() -> str | None:
    if os.environ.get("PRIM_API_KEY"):
        return os.environ["PRIM_API_KEY"]
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            k, _, v = line.partition("=")
            if k.strip() == "PRIM_API_KEY" and v.strip():
                return v.strip().strip("'\"")
    return None


def _params(origin: tuple[float, float], dest: tuple[float, float], when: dt.datetime,
            wheelchair: bool = False) -> dict:
    extra = {"wheelchair": "true"} if wheelchair else {}  # only when asked: earlier cache keys unchanged
    return extra | {
        "from": f"{origin[1]};{origin[0]}",
        "to": f"{dest[1]};{dest[0]}",
        "datetime": when.strftime("%Y%m%dT%H%M%S"),
        "datetime_represents": "departure",
        "walking_speed": WALK_SPEED_M_S,  # the same speed R5 uses (config)
        "count": 3,
    }


def is_cached(origin, dest, when, wheelchair: bool = False) -> bool:
    return _cache_path(_params(origin, dest, when, wheelchair)).exists()


def _cache_path(params: dict):
    h = hashlib.sha1(json.dumps(params, sort_keys=True).encode()).hexdigest()[:16]
    return CACHE / "prim" / f"{h}.json"


def journeys(key: str | None, origin: tuple[float, float], dest: tuple[float, float], when: dt.datetime,
             wheelchair: bool = False) -> dict:
    """Journeys from origin to dest, both (lat, lon), leaving at ``when``
    (``wheelchair``: Navitia's step-free journeys). Cached responses are
    returned without a key; others need one."""
    global _last_call
    params = _params(origin, dest, when, wheelchair)
    cache = _cache_path(params)
    if cache.exists():
        return json.loads(cache.read_text())
    if not key:
        raise RuntimeError("PRIM_API_KEY not set and the response is not cached")
    wait = MIN_INTERVAL_S - (time.monotonic() - _last_call)
    if wait > 0:
        time.sleep(wait)
    r = requests.get(URL, params=params, headers={"apiKey": key}, timeout=30)
    _last_call = time.monotonic()
    if not (r.status_code == 404 and "error" in r.text):  # Navitia's "no solution" 404 is a valid answer
        r.raise_for_status()
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(r.text)
    return r.json()


def _route(j: dict) -> str:
    legs = [
        s["display_informations"]["code"] or s["display_informations"]["commercial_mode"]
        for s in j.get("sections", [])
        if s.get("type") == "public_transport"
    ]
    return " > ".join(legs) if legs else "walk"


def best_journey(resp: dict, when: dt.datetime, max_walk_only_min: float | None = None) -> dict | None:
    """Earliest arrival among the returned journeys, as minutes after ``when``.

    Walk-only answers count only if they last at most ``max_walk_only_min``
    (the local model's direct-walk limit); None excludes them altogether.
    """
    best = None
    for j in resp.get("journeys", []):
        has_pt = any(s.get("type") == "public_transport" for s in j.get("sections", []))
        if not has_pt and (max_walk_only_min is None or j["duration"] / 60 > max_walk_only_min):
            continue
        arr = dt.datetime.strptime(j["arrival_date_time"], "%Y%m%dT%H%M%S")
        mins = (arr - when).total_seconds() / 60
        if best is None or mins < best["minutes"]:
            secs = {k: 0 for k in ("walk", "wait", "ride")}
            for s in j.get("sections", []):
                t = s.get("type")
                k = "ride" if t == "public_transport" else "wait" if t == "waiting" else "walk"
                secs[k] += s.get("duration", 0)
            best = {
                "minutes": mins,
                "route": _route(j),
                "transfers": j.get("nb_transfers", 0),
                "walk_min": secs["walk"] / 60,
                "wait_min": secs["wait"] / 60,
                "ride_min": secs["ride"] / 60,
                "crow_fly": any(s.get("type") == "crow_fly" for s in j.get("sections", [])),
            }
    return best
