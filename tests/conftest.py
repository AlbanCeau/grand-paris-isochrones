"""Shared test setup (ticket #17).

- Fast tests (not ``jvm``) run with the default settings, whatever ``IDF_*``
  the shell exports (only ``IDF_SCENARIO`` is kept), and cannot start a JVM,
  build a feed or a bundle, or compute matrix rows: those raise.
- ``@pytest.mark.needs("grid", "matrices", ...)``: skips when the data is
  absent, saying "missing data" and what makes it, and marks the test ``data``
  (``-m "not jvm and not data"`` runs what stands without ``data/``).
- The header says which data was there, so a green run without it shows.
"""

from __future__ import annotations

import os
from functools import cache
from pathlib import Path

import pytest

REFERENCE = Path(__file__).parent / "data" / "r5_reference_current.npz"
NETWORKS = ("current", "l15s", "gpe2027", "gpe2029", "gpe2031")


DATA = {  # what a test can need, in words, and the command that makes it
    "grid": "the 200 m grid (idf-transit prepare)",
    "gtfs": "IDFM's timetable or the Grand Paris Express files (idf-transit download)",
    "osm": "OpenStreetMap's extract (idf-transit download)",
    "timetable": "the current network's timetable (idf-transit bundle)",
    "bundle": "the current network (idf-transit bundle)",
    "stepfree": "the step-free network (idf-transit --scenario current-stepfree bundle)",
    "feeds": "the 2029 and 2031 timetables (idf-transit --scenario gpe2029 bundle, then gpe2031)",
    "matrices": "the current network's matrix (idf-transit allpairs)",
    "reference": "R5's recorded answers (tests/data/r5_reference_current.npz)",
    "references": "the networks R5 built (scripts/bundle_diff.py, with Java)",
    "stations": "the station pages' data (idf-transit station-access, then stations)",
    "web": "the current network, or cargo and Node",
}


@cache
def _have(what: str) -> bool:
    from idf_transit import allpairs, bundle, config
    from idf_transit import scenarios as sc

    if what == "grid":
        return config.GRID_200M.exists()
    if what == "gtfs":  # the IDFM feed and the SGP files of the GPE scenarios
        return config.SOURCES["gtfs"].path.exists() and (sc.RAW / "gares_shp").exists()
    if what == "osm":
        return config.SOURCES["osm"].path.exists()
    if what == "timetable":
        from idf_transit.network import feed_file

        return feed_file("current").exists()
    if what == "stations":
        return all((config.PROCESSED / f).exists() for f in ("station_access.json", "station_pages.json"))
    if what == "matrices":  # the current network's, for the cell model in use (the golden rows, the keys)
        try:
            return bool(allpairs.Matrix.open("current").done.all())
        except (FileNotFoundError, OSError):
            return False
    if what == "bundle":
        return bundle.exists("current")
    if what == "stepfree":  # the current network's step-free bundle
        return bundle.exists("current-stepfree")
    if what == "feeds":  # the merged GPE feeds
        return all(sc.feed_path(n).exists() for n in ("gpe2029", "gpe2031"))
    if what == "reference":
        return REFERENCE.exists()
    if what == "references":  # #45's R5-built reference bundles (scripts/bundle_diff.py), for the build port
        return (config.CACHE / "reference" / "bundles").exists()
    if what == "web":  # exporting and running the web version: the current bundle, cargo, Node
        import shutil

        return bundle.exists("current") and bool(shutil.which("cargo")) and bool(shutil.which("node"))
    raise ValueError(f"unknown data {what!r}")


def pytest_configure(config):
    config.addinivalue_line("markers", f"needs(*data): skip unless this data is present ({', '.join(DATA)}); also marks the test data")


@pytest.hookimpl(tryfirst=True)  # before -m deselects, so that "not data" sees the marker
def pytest_collection_modifyitems(config, items):
    for item in items:
        for m in item.iter_markers("needs"):
            item.add_marker(pytest.mark.data)
            missing = [w for w in m.args if not _have(w)]
            if missing:
                item.add_marker(pytest.mark.skip(reason=f"missing data: {', '.join(DATA[w] for w in missing)}"))


def pytest_report_header(config):
    from idf_transit import allpairs, bundle

    done = sum((p / "done_rows.npy").exists() for p in allpairs.DIR.glob("*")) if allpairs.DIR.exists() else 0
    bundles = sum(bundle.exists(n) for n in NETWORKS)
    yn = lambda w: "yes" if _have(w) else "NO"
    return (f"data: grid {yn('grid')}, gtfs {yn('gtfs')}, merged feeds {yn('feeds')}, matrices {done}, "
            f"bundles {bundles} of {len(NETWORKS)}, R5 reference {yn('reference')}")


def _refuse(what):
    def f(*a, **k):
        raise RuntimeError(f"a fast test tried to {what}: mark it jvm, or patch it")
    return f


@pytest.fixture(autouse=True)
def fast_test_guard(request, monkeypatch):
    """Default settings and no building in tests not marked jvm."""
    if request.node.get_closest_marker("jvm"):
        yield
        return
    from idf_transit import allpairs, bundle, corrections, jvm, matrix_pass, settings, versions
    from idf_transit import scenarios as sc

    monkeypatch.setattr(settings, "_CURRENT", [settings.Settings(scenario=os.environ.get("IDF_SCENARIO", "current"))])
    monkeypatch.setattr(versions, "_SEEN", {})  # what the timetables are made from, read again in each test
    monkeypatch.setattr(jvm, "setup_java", _refuse("start a JVM"))
    monkeypatch.setattr(bundle, "build", _refuse("build a bundle"))
    monkeypatch.setattr(bundle, "build_in_subprocess", _refuse("build a bundle"))
    ensure, real = allpairs.Matrix.ensure, allpairs.DIR  # before a test points DIR at a tmp folder

    def ensure_elsewhere(self, *a, **k):  # the real matrices: hours of computation, 6.1 GB each
        if real in Path(self.dir).parents:
            raise RuntimeError("a fast test tried to compute rows of a real matrix")
        return ensure(self, *a, **k)

    monkeypatch.setattr(allpairs.Matrix, "ensure", ensure_elsewhere)
    passed = matrix_pass.compute

    def pass_elsewhere(mx, extras):
        if real in Path(mx.dir).parents:
            raise RuntimeError("a fast test tried to compute a real matrix")
        return passed(mx, extras)

    monkeypatch.setattr(matrix_pass, "compute", pass_elsewhere)

    def existing_feed(name, force=False):
        if force or not sc.feed_path(name).exists():
            raise RuntimeError(f"a fast test tried to build the {name} feed")
        return sc.feed_path(name)

    monkeypatch.setattr(sc, "build_feed", existing_feed)

    def existing_corrected():  # a feed built again is another network: the matrices and maps here wouldn't be found
        if not corrections.feed_path().exists():
            raise RuntimeError("a fast test tried to build the corrected feed")
        return corrections.feed_path()

    monkeypatch.setattr(corrections, "corrected_feed", existing_corrected)
    yield
