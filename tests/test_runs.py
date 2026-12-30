"""Run manifests: a script refuses to overwrite another run's outputs."""

from __future__ import annotations

import argparse
import json

import pytest

from idf_transit import runs


def parse(*argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=int, default=45)
    ap.add_argument("--seed", action="append", default=[])
    runs.add_arguments(ap)
    return ap.parse_args(list(argv))


def test_same_args_rerun_and_manifest(tmp_path):
    d = runs.out_dir(tmp_path / "x", parse(), "demo")
    m = json.loads((d / "run.demo.json").read_text())
    assert m["args"] == {"minutes": 45, "seed": []} and m["script"] == "demo" and "scenario" in m
    assert runs.out_dir(tmp_path / "x", parse(), "demo") == d


def test_other_args_refused_unless_out_or_overwrite(tmp_path):
    runs.out_dir(tmp_path / "x", parse(), "demo")
    with pytest.raises(SystemExit, match="another demo run"):
        runs.out_dir(tmp_path / "x", parse("--seed", "Paris=48.8,2.3"), "demo")
    other = runs.out_dir(tmp_path / "x", parse("--seed", "P=1,2", "--out", str(tmp_path / "y")), "demo")
    assert other == tmp_path / "y"
    runs.out_dir(tmp_path / "x", parse("--minutes", "60", "--overwrite"), "demo")
    assert json.loads((tmp_path / "x" / "run.demo.json").read_text())["args"]["minutes"] == 60


def test_other_scripts_share_a_folder(tmp_path):
    runs.out_dir(tmp_path, parse(), "a")
    runs.out_dir(tmp_path, parse("--minutes", "60"), "b")  # different script: no conflict


def test_folder_without_manifest_is_taken(tmp_path):
    (tmp_path / "old.csv").write_text("x")
    assert runs.out_dir(tmp_path, parse("--minutes", "90"), "demo") == tmp_path
