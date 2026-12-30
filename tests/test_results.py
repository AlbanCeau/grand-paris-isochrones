"""results/: headline figures committed with the code (record, load, compare)."""

from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd

from idf_transit import results


def test_record_and_load(tmp_path, monkeypatch):
    monkeypatch.setattr(results, "RESULTS", tmp_path)
    p = results.record("x/y", {"a": np.float64(1.23456), "b": np.int64(3), "c": math.nan, "d": {"e": 2.0}},
                       tables={"t": pd.DataFrame({"k": [1, 2]})}, source="test")
    d = json.loads(p.read_text())
    assert p == tmp_path / "x" / "y.json"
    assert d["headline"] == {"a": 1.2346, "b": 3, "c": None, "d": {"e": 2.0}}
    assert d["tables"]["t"] == [{"k": 1}, {"k": 2}] and d["stamp"]["source"] == "test" and d["stamp"]["commit"]
    assert results.load("x/y") == d and results.load("nope") is None


def test_compare_flattens_and_diffs():
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location("c", Path(__file__).parents[1] / "scripts" / "compare_results.py")
    c = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(c)
    rows = c.compare({"headline": {"n": 100, "m": {"x": 2.0}, "s": "a"}},
                     {"headline": {"n": 110, "m": {"x": 2.0}, "s": "b"}})
    assert rows == [("n", "100", "110", "10", "+10.0%"), ("m.x", "2.000", "2.000", "0.000", "+0.0%"),
                    ("s", "a", "b", "≠", "")]
