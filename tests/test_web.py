"""The static web version (static_site, templates/web/, rust wasm feature): the
page's API shim, the version stamp that keeps the site in step with the code,
and the WebAssembly engine against the live map's (ticket #22)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
import pytest

from idf_transit import static_site, webmap



def test_every_api_call_goes_through_the_static_shim():
    """A new /api fetch in map.html that bypasses apiFetch would break the static site only."""
    html = webmap.template()
    assert not re.search(r"(?<!api)fetch\(\s*[\"'`]/api/", html), "use apiFetch for /api calls"
    served = set(re.findall(r'case "(/api/\w+)"', html))
    called = set(re.findall(r'apiFetch\(\s*[\"\'`](/api/\w+)', html)) | {"/api/onehour", "/api/reach"}
    assert called <= served, f"not answered by the static site: {called - served}"


def test_the_static_shim_answers_exactly_the_live_servers_routes():
    from idf_transit import live

    served = set(re.findall(r'case "(/api/\w+)"', webmap.template()))
    assert served == set(live.ROUTES), (f"static only: {served - set(live.ROUTES)}, "
                                        f"live only: {set(live.ROUTES) - served}")


def test_web_array_narrowing():
    a = static_site.web_array(np.array([0, 2**31 - 1], np.int64))
    assert a.dtype == np.int32
    assert static_site.web_array(np.array([2**31], np.int64)).dtype == np.int64
    assert static_site.web_array(np.array([True, False])).tolist() == [1, 0]
    with pytest.raises(TypeError):
        static_site.web_array(np.array([1.0], np.float32))


def test_check_detects_hand_edits_and_code_changes(tmp_path, monkeypatch):
    (tmp_path / "index.html").write_text("page")
    src = tmp_path / "src.js"
    src.write_text("v1")
    monkeypatch.setattr(static_site, "ROOT", tmp_path)
    monkeypatch.setattr(static_site, "SOURCES", ["src.js"])
    out = tmp_path / "site"
    out.mkdir()
    (out / "index.html").write_text("page")
    static_site.write_version(out, [])
    assert static_site.check(out) == []
    (out / "index.html").write_text("edited")
    src.write_text("v2")
    (out / "extra.txt").write_text("x")
    assert static_site.check(out) == ["code: src.js changed", "site: extra.txt added", "site: index.html changed by hand"]
    assert static_site.check(tmp_path / "none")[0].endswith("missing (not exported, or exported before stamps)")


@pytest.mark.needs("web", "grid", "stepfree")
def test_wasm_engine_matches_the_live_map(tmp_path):
    """Export the current network (and its step-free version) afresh, then the
    browser engine in Node against Bundle.travel_times / route_to: identical."""
    import importlib.util

    site = static_site.export(tmp_path / "web", only=["current"], exact=True)  # the rounded export differs, by design
    v = json.loads((site / "version.json").read_text())
    assert v["networks"] == ["current", "current-stepfree"] and static_site.check(site) == []
    spec = importlib.util.spec_from_file_location("wi", Path(__file__).parents[1] / "scripts" / "web_identity.py")
    wi = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wi)
    res = wi.run(site, n=12, seed=7, n_routes=3, fine_every=2)
    assert res["identical"] == res["queries"] == 12, res["differing"]
    assert res["routes_identical"] == res["routes"] > 0, res["routes_differing"]
    assert res["tagged_minutes_identical"] == res["answers_identical"] == 12, res["answers_differing"]
    assert res["fine_identical"] == res["fine_queries"] > 0, res["fine_differing"]


def test_master_orders_keep_every_member_order():
    """web_master.place/align: one common order keeping each network's own
    (ties break by id order), conflicting orders refused."""
    import numpy as np
    import pytest

    from idf_transit.web_master import align, place

    seqs = [list("abcdef"), list("axbcyf"), list("abzcdq"), list("bcd")]
    order, maps = place(seqs, "test")
    for seq, a in zip(seqs, maps):
        assert (np.diff(a) > 0).all()
        assert [order[i] for i in a] == seq
    assert set(order) == set("abcdefxyzq")
    with pytest.raises(ValueError):
        place([list("abc"), list("acb")], "test")  # shared keys in another order
    with pytest.raises(ValueError):
        place([list("axyb"), list("ayxb")], "test")  # extras in conflicting orders
    # repeated keys (stops with the same name and place): matched in order
    seqs = [list("aabba"), list("aba"), list("abba")]
    order, maps = align(seqs, "test")
    for seq, a in zip(seqs, maps):
        assert (np.diff(a) > 0).all() and [order[i] for i in a] == seq
    assert len(order) == 5


def test_master_array_matching_equals_the_reference():
    """web_master.align_ids (edge pairs, in numpy) matches as align does, and unique_rows sorts as
    np.unique(axis=0): random sequences with repeated keys, edits and windows."""
    from idf_transit.web_master import align, align_ids, unique_rows

    rng = np.random.default_rng(57)
    for _ in range(400):
        n_keys = int(rng.choice([3, 40, 3000]))
        base = [int(x) for x in rng.integers(0, n_keys, rng.integers(0, 3000 if n_keys > 100 else 60))]
        seqs = []
        for _ in range(rng.integers(1, 6)):
            s = list(base)
            for _ in range(rng.integers(0, 30)):
                op, i = rng.integers(0, 3), int(rng.integers(0, len(s) + 1))
                if op == 0 and i < len(s):
                    del s[i]
                elif op == 1:
                    s.insert(i, int(rng.integers(0, n_keys + 10)))
                elif i < len(s):
                    s[i] = int(rng.integers(0, n_keys + 10))
            seqs.append(s)
        window = int(rng.choice([1 << 30, 4096, 3, 0]))
        order, maps = align(seqs, "test", window)
        maps2, first, local = align_ids([np.array(s, np.int64) for s in seqs], "test", window)
        assert all(np.array_equal(a, b) for a, b in zip(maps, maps2))
        for m, a in enumerate(maps):  # each common item's first holder
            assert all(first[i] <= m for i in a)
        assert [seqs[f][j] for f, j in zip(first, local)] == order
    for _ in range(100):
        a = rng.integers(0, int(rng.choice([2, 70_000, 1 << 40])), (rng.integers(0, 500), rng.integers(1, 5)))
        u, inv = np.unique(a, axis=0, return_inverse=True)
        u2, inv2 = unique_rows(a)
        assert np.array_equal(u, u2) and np.array_equal(inv.ravel(), inv2)


def test_page_script_parts_assemble_into_one_script():
    page = webmap.template()
    assert "/*__SCRIPT__*/" not in page and page.count("<script>\nconst DATA = /*__DATA__*/null;") == 1
    assert page.rstrip().endswith("</html>")


def test_address_search_on_the_live_page():
    """The isochrone tab's address search (45-address.js): its box and panel, the geocoder, wired into the live tab."""
    html = webmap.template()
    for needle in ('id="addr"', 'id="addr-list"', 'id="addr-dash"', "https://data.geopf.fr/geocodage/search",
                   "function initAddress", "initAddress();", "dashSync();", "dashRender();"):
        assert needle in html, needle
    assert html.index("function initAddress") > html.index("async function liveQuery")  # parts in order


def test_tab_icon_only_where_asked():
    payload = {"live": None}
    assert "rel=\"icon\"" not in webmap.render_html(payload) and "__ICON__" not in webmap.render_html(payload)
    page = webmap.render_html(payload, icon="live")
    assert page.count('rel="icon"') == 2 and 'rel="apple-touch-icon"' in page and "data:image/png;base64," in page


def test_update_redoes_what_a_source_feeds():
    """An update notices every module the networks are read with (a change redoes everything), and a change to the
    Rust crate redoes the networks too (their prune and night rule), not only the engine."""
    from fnmatch import fnmatch

    from idf_transit import static_site as s

    def parts(k):
        return next((t for globs, t in s.CODE_PARTS if any(fnmatch(k, g) for g in globs)), None)

    for m in ("bundle", "rider", "linecolours", "census", "config"):
        k = f"src/idf_transit/{m}.py"
        assert any(fnmatch(k, g) for g in s.SOURCES) and parts(k) is None
    assert "net" in parts("rust/idf_raptor/src/wasm.rs")
    assert parts("src/idf_transit/templates/web/worker.js") == {"engine", "page"}
    # the timetables and the station access pages were in a part but not watched: an export kept the old pages
    for k in ("src/idf_transit/horaires.py", "src/idf_transit/station_access.py", "data/processed/station_access.json"):
        assert parts(k) == {"page", "detail"} and any(fnmatch(k, g) for g in s.SOURCES)  # and the trip detail's links to them
    assert parts("src/idf_transit/fallback_lines.py") == {"page"}


def test_the_shapes_apart_are_those_the_blocks_leave_out():
    """The site's street blocks give a street's intermediate points when a click can link to it. The other walkable ones'
    are in a file apart, for the walks the trip detail draws: without it they were drawn straight from corner to corner."""
    from types import SimpleNamespace

    from idf_transit import static_site as s

    walk, link = s.PED, s.PED | s.LINKABLE
    lat = np.array([488_000_000, 488_010_000])
    lon = np.array([23_000_000, 23_000_000])
    # four streets from corner 0 to corner 1: one to link to, a tunnel with a bend, one bent by 7 cm, one not walkable
    bends = [[488_005_000, 23_001_000], [488_002_000, 23_004_000, 488_008_000, 23_004_100], [488_005_000, 23_000_010], [488_005_000, 23_009_000]]
    flags = np.repeat([link, walk, walk, 0], 2)
    m = SimpleNamespace(lat=lat, lon=lon, pairs={
        "from": np.zeros(4, np.int64), "to": np.ones(4, np.int64), "geom_offsets": np.cumsum([0, *map(len, bends)]),
        "geom": np.concatenate(bends), "flags": flags, "walk_flags": flags})

    def read(blob):
        unit, n, k, *rest = np.frombuffer(blob, "<i4").tolist()
        pairs, counts = np.cumsum(rest[:n]).tolist(), rest[n:2 * n]
        steps = np.array(rest[2 * n:]).reshape(2, k)
        ends = np.cumsum([0, *counts])
        return {p: (np.cumsum(steps[:, a:z], 1).T * unit + [lat[0], lon[0]]).ravel().tolist() for p, a, z in zip(pairs, ends, ends[1:])}

    assert read(s.shapes_file(m)) == {1: bends[1], 2: bends[2]}
    rounded = read(s.shapes_file(m, s.ROUNDED["coord_step"], s.ROUNDED["shape_m"]))
    assert rounded == {1: [488_002_000, 23_004_000, 488_008_000, 23_004_100]}


def test_the_site_credits_the_engine_it_is_translated_from():
    """Conveyal R5 named on the map and the About page, and licences.txt with the notices that go with the engine."""
    from idf_transit import static_site as s
    from idf_transit import webmap

    link = "https://github.com/conveyal/r5"
    assert link in webmap.TEMPLATE.read_text(encoding="utf-8")
    about = webmap.about_html()
    assert f'<a href="{link}">Conveyal R5</a>' in about and f'<a href="{s.SITE}licences.txt">licences.txt</a>' in about
    text = s.notices()
    for notice in ("Copyright (c) 2020-2025 Conveyal LLC", "The above copyright notice and this permission notice shall be included",
                   "Copyright (c) 2015, Conveyal", "TERMS AND CONDITIONS FOR USE, REPRODUCTION, AND DISTRIBUTION"):
        assert notice in text


def test_a_saved_picture_has_its_credits_and_is_counted(tmp_path):
    """The picture's credits are the panel's, by the id 96-export.js reads: moved in the page, they had left the pictures.
    And the empty page whose views count the pictures saved is on the site."""
    import re

    from idf_transit import static_site as s
    from idf_transit import webmap

    page = webmap.TEMPLATE.read_text(encoding="utf-8")
    export = (webmap.SCRIPT_PARTS / "96-export.js").read_text(encoding="utf-8")
    sources = re.search(r'<div class="note" id="sources">(.*?)</div>', page, re.S).group(1)
    assert 'getElementById("sources")' in export and "contact@albanceau.com" in export
    for credit in ("INSEE Filosofi 2021", "INSEE census 2023", "© OpenStreetMap contributors (ODbL)", "Conveyal R5", "SGP stations", "RER E",
                   "Contient des informations de", "Mobilités</a>"):
        assert credit in sources
    assert "LIVE.version" in export
    if (s.ROOT / ".git").exists():  # an archive of the repository has no commit to name
        assert re.fullmatch(r"\d{4}\.\d\d\.\d\d \([0-9a-f]{7,}\+?\)", webmap.site_version())
    s._hosting(tmp_path)
    asked = re.search(r'f\.src = "/([^"]+)"', export).group(1)
    assert "noindex" in (tmp_path / f"{asked}.html").read_text(encoding="utf-8")


@pytest.mark.needs("grid", "bundle", "stations")
def test_station_pages_read_only_watched_files(tmp_path):
    """Every file of the repository the station pages are written from is one an update looks at (_inputs)."""
    import subprocess
    import sys

    code = """
import json, os, sys
from pathlib import Path
from idf_transit import static_site as s, station_access, station_pages
root, seen = str(s.ROOT) + os.sep, set()
def opened(event, args):
    if event == "open" and isinstance(args[0], (str, os.PathLike)) and not (args[2] & (os.O_WRONLY | os.O_RDWR)):
        p = os.path.abspath(os.fspath(args[0]))
        if p.startswith(root):
            seen.add(p[len(root):])
sys.addaudithook(opened)
station_pages.write(Path(sys.argv[1]))
station_access.write(Path(sys.argv[1]))
print(json.dumps(sorted(seen)))
"""
    r = subprocess.run([sys.executable, "-c", code, str(tmp_path)], capture_output=True, text=True, check=True)
    read = [k for k in json.loads(r.stdout.splitlines()[-1]) if not k.endswith((".py", ".pyc"))]
    assert len(read) > 100, "the pages weren't written: the test sees nothing"
    # caches hold nothing of their own (MapLibre's version is in webmap.py), a bundle is in the data stamps
    from fnmatch import fnmatch

    missed = [k for k in read if not k.startswith(("data/cache/", ".venv/"))
              and not any(fnmatch(k, g) for g in static_site.SOURCES)]
    assert not missed, missed[:10]


def test_the_local_site_serves_pages_without_their_extension(tmp_path):
    """``web --serve`` answers /about with about.html, as Cloudflare Pages does: the pages link to each other so."""
    import socket
    import threading
    import time
    import urllib.error
    import urllib.request

    from idf_transit import static_site

    for f, text in {"index.html": "map", "about.html": "about", "horaires/index.html": "lines", "horaires/C1.html": "C1"}.items():
        (tmp_path / f).parent.mkdir(exist_ok=True)
        (tmp_path / f).write_text(text)
    with socket.socket() as so:
        so.bind(("127.0.0.1", 0))
        port = so.getsockname()[1]
    threading.Thread(target=static_site.serve, args=(tmp_path, port), daemon=True).start()

    def get(path):
        for _ in range(50):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as r:
                    return r.status, r.read().decode()
            except urllib.error.HTTPError as e:
                return e.code, None
            except urllib.error.URLError:
                time.sleep(0.1)

    assert get("/") == (200, "map")
    assert get("/about") == get("/about.html") == (200, "about")
    assert get("/horaires/C1") == get("/horaires/C1?h=08:00") == (200, "C1")
    assert get("/horaires/") == get("/horaires") == (200, "lines")
    assert get("/nothing")[0] == get("/horaires/C2")[0] == get("/about/")[0] == 404
