"""PRIM client on hand-written responses: no network, no key, .env never read."""

from __future__ import annotations

import datetime as dt
import json

import pytest

from idf_transit import prim

WHEN = dt.datetime(2026, 12, 8, 8, 0)


def journey(arrival, sections, duration=None, transfers=0):
    return {"arrival_date_time": arrival, "duration": duration or 0, "nb_transfers": transfers, "sections": sections}


def pt(code, secs):
    return {"type": "public_transport", "duration": secs, "display_informations": {"code": code, "commercial_mode": "Bus"}}


def test_best_journey_earliest_arrival_and_parts():
    resp = {"journeys": [
        journey("20261208T084500", [pt("A", 1800)]),
        journey("20261208T083000", [{"type": "street_network", "duration": 300}, {"type": "waiting", "duration": 120},
                                    pt("14", 900), {"type": "transfer", "duration": 60}, pt("", 300),
                                    {"type": "crow_fly", "duration": 30}], transfers=1),
    ]}
    b = prim.best_journey(resp, WHEN)
    assert b["minutes"] == 30 and b["route"] == "14 > Bus" and b["transfers"] == 1
    assert (b["walk_min"], b["wait_min"], b["ride_min"]) == (6.5, 2.0, 20.0) and b["crow_fly"]


def test_walk_only_answers():
    walk = journey("20261208T081500", [{"type": "street_network", "duration": 900}], duration=900)
    resp = {"journeys": [walk, journey("20261208T084000", [pt("A", 600)])]}
    assert prim.best_journey(resp, WHEN)["minutes"] == 40  # excluded by default
    assert prim.best_journey(resp, WHEN, max_walk_only_min=10)["minutes"] == 40  # longer than the limit
    b = prim.best_journey(resp, WHEN, max_walk_only_min=30)
    assert b["minutes"] == 15 and b["route"] == "walk"
    assert prim.best_journey({"journeys": []}, WHEN) is None and prim.best_journey({}, WHEN) is None


def test_params_and_cache_path():
    p = prim._params((48.85, 2.35), (48.9, 2.2), WHEN)
    assert p["from"] == "2.35;48.85" and p["to"] == "2.2;48.9" and p["datetime"] == "20261208T080000"
    assert prim._cache_path(p) == prim._cache_path(dict(reversed(list(p.items()))))  # key order does not matter
    assert prim._cache_path(p) != prim._cache_path(prim._params((48.85, 2.35), (48.9, 2.2), WHEN.replace(hour=9)))


@pytest.fixture
def offline(tmp_path, monkeypatch):
    monkeypatch.setattr(prim, "CACHE", tmp_path)
    monkeypatch.setattr(prim.requests, "get", lambda *a, **k: pytest.fail("PRIM was called"))
    return tmp_path


def test_cached_response_needs_no_key(offline):
    o, d = (48.85, 2.35), (48.9, 2.2)
    path = prim._cache_path(prim._params(o, d, WHEN))
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"journeys": []}))
    assert prim.is_cached(o, d, WHEN) and prim.journeys(None, o, d, WHEN) == {"journeys": []}


def test_uncached_without_key_raises(offline):
    with pytest.raises(RuntimeError, match="not cached"):
        prim.journeys(None, (48.85, 2.35), (48.9, 2.2), WHEN)


def test_wheelchair_param_keeps_old_cache_keys():
    o, d = (48.85, 2.35), (48.9, 2.2)
    assert prim._params(o, d, WHEN) == prim._params(o, d, WHEN, wheelchair=False) and "wheelchair" not in prim._params(o, d, WHEN)
    assert prim._params(o, d, WHEN, wheelchair=True)["wheelchair"] == "true"
    assert prim._cache_path(prim._params(o, d, WHEN, True)) != prim._cache_path(prim._params(o, d, WHEN))
