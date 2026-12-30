"""The live server's page (idf-transit live, the reference) and the web version's (static_site) are one page:
built from the same templates and data, they differ only by LIVE.static (the web version answers /api in the
browser). Anything else that differs is drift."""

import datetime as dt
import re
from types import SimpleNamespace

import pytest


@pytest.mark.needs("grid", "bundle")
def test_live_and_web_pages_are_the_same_page(tmp_path):
    from idf_transit import bundle, live, static_site
    from idf_transit.census import load_grid
    from idf_transit.raster import raster_index

    raster, grid = raster_index(), load_grid()
    engine = SimpleNamespace(pop=grid["pop"].to_numpy(float), jobs=grid["jobs"].to_numpy(float),
                             day=dt.date.fromisoformat(bundle.load("current").s["day"]))
    reference = live.build_page(raster, engine).decode("utf-8")
    static_site._page(tmp_path, raster)
    web = static_site.inline_page(tmp_path)  # its data and MapLibre put back inline (_split_page)
    assert len((tmp_path / "index.html").read_bytes()) < 1_000_000  # the published page itself stays light
    assert "Conveyal LLC" in (tmp_path / "licences.txt").read_text(encoding="utf-8")  # beside the pages, for the engine
    assert 'rel="icon"' in reference and 'rel="icon"' in web  # the same tab icon
    flag = re.compile(r',\s*"static":\s*true')
    assert len(flag.findall(web)) == 1 and not flag.findall(reference)
    assert flag.sub("", web) == reference


@pytest.mark.needs("grid", "bundle")
def test_without_the_delays_both_pages_say_so_and_no_delays_page(tmp_path, monkeypatch):
    """settings.map_delays off (--no-delays): the same page on both sides, LIVE.delays false, and the web version
    has no delays page, in its folder or its sitemap."""
    from idf_transit import bundle, live, settings, static_site
    from idf_transit.census import load_grid
    from idf_transit.raster import raster_index

    monkeypatch.setattr(settings, "_CURRENT", [settings.Settings(map_delays=False)])
    raster, grid = raster_index(), load_grid()
    engine = SimpleNamespace(pop=grid["pop"].to_numpy(float), jobs=grid["jobs"].to_numpy(float),
                             day=dt.date.fromisoformat(bundle.load("current").s["day"]))
    reference = live.build_page(raster, engine).decode("utf-8")
    (tmp_path / "retards.html").write_text("from an export with the delays")
    static_site._page(tmp_path, raster)
    web = static_site.inline_page(tmp_path)
    off = re.compile(r'"delays":\s*false')
    assert len(off.findall(reference)) == 1 and len(off.findall(web)) == 1
    assert re.compile(r',\s*"static":\s*true').sub("", web) == reference
    assert not (tmp_path / "retards.html").exists() and "retards" not in (tmp_path / "sitemap.xml").read_text()
