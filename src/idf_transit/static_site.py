"""The live map as a static site: isochrones computed in the browser.

    idf-transit web [--out outputs/web] [--only current gpe2031 ...]   # export (rounded, see below)
    idf-transit web --exact                                              # unrounded, for the identity checks
    idf-transit web --full                                               # everything, even if only the page changed
    idf-transit web --serve                                              # then open http://127.0.0.1:8778/

The page is the live map's (templates/map.html), with ``LIVE.static`` set: its
``/api/*`` calls go to static files and to a Web Worker (templates/web/) running
idf_raptor compiled to WebAssembly (rust/idf_raptor, feature ``wasm``), which
answers isochrones and hover routes from each network's arrays, as the live
server's bundles do (byte-identical in an ``--exact`` export, scripts/web_identity.py).
No server code: any static host serves the folder.

Files are brotli-compressed (``.brotli``: an extension no host serves with a
Content-Encoding of its own) and decoded by the engine (wasm.rs unbrotli: not
every browser's DecompressionStream reads brotli). The published export rounds
three things to be lighter (ROUNDED, the user's choice, 2026-12-11): walking
seconds from cells to stops to 5 s, street coordinates to ~1 m (where a click
snaps; lengths stay exact), and the reach maps' values on a log scale (±1%).
Since the trip detail (ticket #75), also the shapes of the streets that only it
draws, to 1 m (shapes_file).
``--exact`` rounds nothing.

Layout of the output folder::

    index.html                 the page; page/: its data and MapLibre, out of the HTML (_split_page), and
                               page/tiles.<hash>/: the static layers as vector tiles (vector_tiles.py)
    about.html                 the about page, from methodology.md (webmap.about_html)
    image-enregistree.html     an empty page: its views count the pictures saved (SAVED)
    licences.txt               the notices of the code the engine is translated from (notices)
    retards.html               the delays page (delays_page.py), unless the map doesn't count the delays
                               (settings.map_delays: --no-delays, IDF_MAP_DELAYS=0: no stretch in the
                               networks' manifests either, every departure on the published timetable)
    preview.jpg                the link preview image (og:image; templates/preview.jpg, scripts/preview_image.mjs)
    robots.txt, sitemap.xml    for search engines (SITE)
    gares/                     one page per GPE station (station_pages.py)
    _headers, 404.html         for Cloudflare Pages: the .wasm content type (HEADERS); real 404s
                               for missing files (NOT_FOUND), not the page with a 200
    engine/                    idf_raptor.wasm, engine.js, worker.js
    data/scenarios.json        networks offered, with their step-free versions
    data/index.bin.brotli      pixel -> cell index of the canvas (uint32)
    data/weights.bin.brotli    residents, jobs per cell (float64), for the reach curves
    data/places.bin.brotli     each cell's column then row on the 200 m lattice (uint16), for the walks all the way
    data/lines/<id>.json       a scenario's new lines (no markers: the map no longer draws them)
    data/onehour/<id>.bin.brotli one-hour city layer, + .json (its X-Meta); <id>-45min, -75min, -90min: the others
    data/reach/<id>/<part>.bin.brotli  reach layer, one file per budget (tab_layers.REACH_PARTS), + <id>.json
    net/master/                what the networks share (web_master): street blocks (streets/<block>.brotli,
                               one file each, fetched around a click: Cloudflare Pages ignores byte
                               ranges, so no pack read by range), the pruned
                               egress table, each day's timetable (coded), lines, with member masks
    net/<id>/manifest.json     a network: its member bit, settings, every file's path (relative to net/)
    net/<id>/*.bin.brotli       its own arrays: stops' street vertices, entrances, pathways, id maps
    net/master/detail.stops.bin.brotli, net/<id>/detail.json.brotli  the trip detail's panel's, fetched when it opens
                               (_detail): where the stops and entrances are, station and timetable pages
    net/master/detail.shapes.bin.brotli  with its first walk drawn: the shapes of the streets the blocks give without them
                               (shapes_file)
    version.json               what it was built from (see below)

Keeping the web version in step with the code: nothing in the folder is edited
by hand; ``export`` regenerates it from the codebase, deterministically (same
inputs, same bytes: brotli, the Rust toolchain pinned in
rust/idf_raptor/rust-toolchain.toml). ``version.json`` records the commit, a
hash of every source the site is made from (page template, worker, engine
crate, this exporter), of every network bundle and layer source it includes,
and of every file written. ``idf-transit web --check`` recomputes both and
fails (exit 1) when the code or data changed since the export, or when a file
in the folder was changed: then re-export. An export over an earlier one redoes
only the parts whose sources changed (CODE_PARTS, DATA_PARTS): the page or the
engine in seconds, the layers in seconds, the networks in a minute; any other
source, the networks offered or the rounding redo everything (minutes the first
time); ``--full`` forces it.

Arrays are the bundle's (bundle module), int64 narrowed to int32 where the
values fit, booleans as uint8. Four things make the networks lighter than
their bundles without changing any result: they are slices of one master
network (web_master: shared items stored once, member masks on the others);
the egress table loses the entries that can never give a point its best time
(idf_raptor prune.rs); timetables are coded for compression (departures as dwell,
arrivals as hops minus the previous trip's); and streets come in 1.5 km
blocks, the ones around a click only (query.rs Blocks: the engine asks for
more until its walk stays within loaded blocks).
"""

from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import json
import logging
import shutil
import subprocess
import threading
from pathlib import Path

import numpy as np

from .config import CACHE, OUTPUTS, ROOT
from .settings import map_delays
from .timecode import arrival_codes

log = logging.getLogger(__name__)

OUT = OUTPUTS / "web"
CRATE = ROOT / "rust" / "idf_raptor"
WASM = CRATE / "target" / "wasm32-unknown-unknown" / "release" / "idf_raptor.wasm"
ASSETS = Path(__file__).parent / "templates" / "web"
DTYPES = {np.dtype(np.uint8): "u8", np.dtype(np.int32): "i32", np.dtype(np.int64): "i64", np.dtype(np.float64): "f64",
          np.dtype(np.uint16): "u16"}
I32 = np.iinfo(np.int32)
ROUNDED = {"secs_step": 5, "coord_step": 100, "reach_log": 1.02, "shape_m": 1.0}  # the published export (module docstring)
EXACT = {"secs_step": 1, "coord_step": 1, "reach_log": None, "shape_m": None}
# Hosting rules for Cloudflare Pages (any other host ignores the file): it serves .wasm as text/plain otherwise
HEADERS = ("/engine/*.wasm\n  Content-Type: application/wasm\n"
           # the engine's files go together (worker.js, engine.js and the wasm read each other's layouts): asked for
           # with their version (LIVE.engine, engine_version), so cached for good (Pages' default kept the scripts
           # 4 hours under one name: a new worker.js could run an old engine after a deploy)
           "/engine/*\n  Cache-Control: public, max-age=31536000, immutable\n"
           "/page/*\n  Cache-Control: public, max-age=31536000, immutable\n")  # names change with their content
# Without a 404.html, Pages answers a missing file with index.html and a 200
NOT_FOUND = '<!DOCTYPE html><meta charset="utf-8"><title>404</title><p>Not found. <a href="/">Map</a></p>\n'


WASM_SIMD = CRATE / "target" / "simd" / "wasm32-unknown-unknown" / "release" / "idf_raptor.wasm"


def build_wasm(simd: bool = False) -> Path:
    """cargo build of the engine for the browser (fast when up to date). ``simd``:
    with WebAssembly SIMD (128-bit vectors: propagation ~3x faster; every browser
    since 2021-2023), in its own target folder; worker.js falls back to the plain
    build where SIMD isn't supported. Without cargo (the Mac mini): the build sent with the code, if it is of these sources."""
    import os
    import shutil

    built = WASM_SIMD if simd else WASM
    stamp = built.with_suffix(".sources")
    if shutil.which("cargo") is None:
        if built.exists() and stamp.exists() and stamp.read_text() == crate_sources():
            return built
        raise RuntimeError(f"no cargo here, and no build of this engine for the browser: {built}")
    env = {**os.environ, "RUSTFLAGS": "-C target-feature=+simd128"} if simd else None
    args = ["--target-dir", str(CRATE / "target" / "simd")] if simd else []
    subprocess.run(["cargo", "build", "--release", "--target", "wasm32-unknown-unknown", "--no-default-features",
                    "--features", "wasm", *args], cwd=CRATE, check=True, env=env)
    stamp.write_text(crate_sources())
    return built


def crate_sources() -> str:
    """SHA-256 of what the engine is compiled from."""
    import hashlib

    h = hashlib.sha256()
    for f in sorted([*CRATE.glob("Cargo.*"), CRATE / "rust-toolchain.toml", *CRATE.glob("src/**/*.rs")]):
        h.update(f"{f.relative_to(CRATE)}\n".encode() + f.read_bytes())
    return h.hexdigest()


BROTLI = {"quality": 11, "lgwin": 24}
# Compressed bytes by the hash of what was compressed (and how): most files come out the same from one export to the
# next, and brotli at quality 11 (~1 MB/s) is most of a full export's time. Same bytes in, same bytes out, so the
# site is byte-identical with or without it. A full published export drops the entries that neither it nor the last
# exact export, nor the last export of some networks (--only: tests/test_web.py), used (_brotli_prune): they alternate
# (the identity checks read an exact export), and each compresses again almost every file the other doesn't share.
BROTLI_CACHE = CACHE / "web_brotli"
_brotli_used: set[str] = set()


def _brotli(data: bytes) -> bytes:
    import hashlib

    import brotli

    key = hashlib.sha256(repr(sorted(BROTLI.items())).encode() + data).hexdigest()
    _brotli_used.add(key)
    f = BROTLI_CACHE / key[:2] / f"{key}.br"
    if f.exists():
        return f.read_bytes()
    out = brotli.compress(data, **BROTLI)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f"{key}.{threading.get_ident()}.tmp")  # one per thread (_prefetch)
    tmp.write_bytes(out)
    tmp.replace(f)  # whole files only, even if the export stops half-way
    return out


JOBS = 1  # compressions at once (idf-transit web --jobs): one core unless asked (the laptop's power budget)


def _prefetch(datas) -> None:
    """With JOBS > 1, compresses ``datas`` into the cache JOBS at a time (brotli releases the GIL: threads), for the
    export's own calls to find them there. Same bytes: each file is compressed alone, as by _brotli."""
    if JOBS <= 1:
        return
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(JOBS) as pool:
        for _ in pool.map(_brotli, (d for d in datas if d)):
            pass


def _brotli_record(kind: str, whole: bool) -> None:
    """The cache entries an export other than the published one uses (``kind``: exact, only, exact-only), kept for
    _brotli_prune in the cache's used-<kind>.txt: the last whole export's, plus those of the updates since (an update
    compresses only the parts it redoes)."""
    f = BROTLI_CACHE / f"used-{kind}.txt"
    keys = set(_brotli_used)
    if not whole and f.exists():
        keys |= set(f.read_text().split())
    BROTLI_CACHE.mkdir(parents=True, exist_ok=True)
    f.write_text("".join(f"{k}\n" for k in sorted(keys)))


def _brotli_prune() -> None:
    """After a full published export: drop the cached compressions that neither it nor the other exports use (older
    versions of files)."""
    if not BROTLI_CACHE.exists():
        return
    keep = set(_brotli_used)
    for f in BROTLI_CACHE.glob("used-*.txt"):
        keep |= set(f.read_text().split())
    gone = 0
    for f in BROTLI_CACHE.glob("*/*.br"):
        if f.stem not in keep:
            f.unlink()
            gone += 1
    log.info("brotli cache: %d entries used, %d kept for the other exports, %d dropped", len(_brotli_used),
             len(keep - _brotli_used), gone)


def _br(path: Path, data: bytes) -> int:
    """Writes ``data`` brotli-compressed (the name ends in .brotli); its size."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_brotli(data))
    return path.stat().st_size


def web_array(a: np.ndarray) -> np.ndarray:
    """The array as the engine reads it: uint8 booleans, int32 when int64 values fit."""
    a = np.asarray(a)
    if a.dtype == bool:
        return a.astype(np.uint8)
    if a.dtype == np.int64 and (a.size == 0 or (a.min() >= I32.min and a.max() <= I32.max)):
        return a.astype(np.int32)
    if a.dtype not in DTYPES:
        raise TypeError(f"unexpected dtype {a.dtype}")
    return np.ascontiguousarray(a).astype(a.dtype.newbyteorder("<"), copy=False)


def _put(folder: Path, name: str, a: np.ndarray) -> dict:
    a = web_array(a)
    size = _br(folder / f"{name}.bin.brotli", a.tobytes())
    return {"dtype": DTYPES[a.dtype], "len": int(a.size), "size": size}


BLOCK_M = 1500  # street block side, metres
BLOCK_MAGIC, BLOCK_VERSION = 0x42464449, 3  # query.rs
PED, LINK, LINKABLE = 1 << 15, 1 << 14, 1 << 20


def _linkable(f0: np.ndarray, f1: np.ndarray) -> np.ndarray:
    """snap.rs linkable(): pairs origins link to."""
    ok = lambda f: ((f & PED) != 0) & ((f & LINKABLE) != 0)  # noqa: E731
    return ((f0 & LINK) == 0) & ok(f0) & ok(f1)


def _group(keys: np.ndarray, vals: np.ndarray, n: int) -> list[np.ndarray]:
    """Unique ``vals`` per key 0..n-1, sorted."""
    kv = np.unique(keys.astype(np.int64) << 32 | vals.astype(np.int64))
    k, v = kv >> 32, (kv & 0xFFFFFFFF).astype(np.int64)
    cuts = np.searchsorted(k, np.arange(n + 1))
    return [v[cuts[i]:cuts[i + 1]] for i in range(n)]


def _deltas(a: np.ndarray) -> np.ndarray:
    return np.diff(a, prepend=0) if len(a) else a


def shapes_file(m, coord_step: int = 1, within_m: float | None = None) -> bytes:
    """The intermediate points of the walkable streets the blocks give without them, the ones no click links to: the trip
    detail draws the walks along them (snap.rs Shapes, which says how they are laid out). ``within_m``: the points that bend
    their street by less are left out."""
    import shapely

    P, la, lo = m.pairs, m.lat.astype(np.int64), m.lon.astype(np.int64)
    go, geom, fl, wf = P["geom_offsets"].astype(np.int64), P["geom"], P["flags"], P["walk_flags"]
    walked = ((wf[0::2] | wf[1::2]) & PED) != 0
    pairs = np.flatnonzero(walked & ~_linkable(fl[0::2], fl[1::2]) & (np.diff(go) > 0))
    n = np.diff(go)[pairs] // 2 + 2  # with both corners
    first = np.cumsum(n) - n
    xy = np.empty((int(n.sum()), 2), np.int64)
    inner = np.ones(len(xy), bool)
    for at, v in ((first, P["from"][pairs]), (first + n - 1, P["to"][pairs])):
        xy[at], inner[at] = np.stack([la[v], lo[v]], 1), False
    at = (np.repeat(go[pairs] - 2 * first, n) + 2 * np.arange(len(xy)) - 2)[inner]  # each point's place in geom
    xy[inner] = np.stack([geom[at], geom[at + 1]], 1)
    if within_m:
        metre = np.array([1, np.cos(np.radians(la.mean() / 1e7))]) * 111_111.111 / 1e7
        lines = shapely.linestrings(xy * metre, indices=np.repeat(np.arange(len(pairs)), n))
        lines = shapely.simplify(lines, within_m, preserve_topology=False)
        xy, n = np.round(shapely.get_coordinates(lines) / metre).astype(np.int64), shapely.get_num_coordinates(lines)
        bent = n > 2
        xy, pairs, n = xy[np.repeat(bent, n)], pairs[bent], n[bent]
        first = np.cumsum(n) - n
        inner = np.ones(len(xy), bool)
        inner[first] = inner[first + n - 1] = False
    step = np.diff((xy + coord_step // 2) // coord_step, axis=0, prepend=0)[inner]
    parts = [[coord_step, len(pairs), len(step)], np.diff(pairs, prepend=0), n - 2, step[:, 0], step[:, 1]]
    return b"".join(np.asarray(x, "<i4").tobytes() for x in parts)


def master_blocks(m, coord_step: int = 1) -> tuple[dict, list[bytes]]:
    """A master network's streets and grid linkages (web_master.Master) cut into
    blocks (query.rs Blocks): the grid, and each block's file (b"" when it has
    no streets).

    A block holds every walkable pair with an end in it, every linkable pair
    whose geometry (segment boxes) meets it, those pairs' vertices, and the grid
    linkages to an edge with an end in it. Format (little-endian i32): header
    (magic, version, block, n vertices, n pairs, n geometry ints, n linkages,
    coordinate step), vertex ids (delta), their fixed lat and lon (relative to the
    block's corner; in units of ``coord_step`` fixed degrees from the corner rounded
    down to a multiple of it, so every block puts a vertex at the same place), pair ids (delta), from and to (indices into the vertices), lengths
    (mm), flags (forward, backward), walk flags (forward, backward), geometry
    ints per pair (linkable pairs only), the geometry (relative to the corner),
    grid point ids (delta), their 6 linkage columns (bundle grid/link0-5),
    then member masks per pair and per linkage."""
    P = m.pairs
    lat, lon = m.lat.astype(np.int64), m.lon.astype(np.int64)
    fr, to, ln, fl, wf = P["from"], P["to"], P["lengths_mm"], P["flags"], P["walk_flags"]
    go, geom = P["geom_offsets"], P["geom"]
    f0, f1 = fl[0::2], fl[1::2]
    linkable = _linkable(f0, f1)
    keep = (((wf[0::2] | wf[1::2]) & PED) != 0) | linkable
    dlat = int(BLOCK_M / 111111.111 * 1e7)
    dlon = int(dlat / 0.66)  # ~48.8° N
    lat0, lon0 = int(lat.min()), int(lon.min())
    nrow, ncol = int((lat.max() - lat0) // dlat + 1), int((lon.max() - lon0) // dlon + 1)
    blk = lambda la, lo: (la - lat0) // dlat * ncol + (lo - lon0) // dlon  # noqa: E731
    vb = blk(lat, lon)
    kept = np.flatnonzero(keep)
    pk, bk = [kept, kept], [vb[fr[kept]], vb[to[kept]]]
    # linkable pairs: every block a segment's box meets
    lk = np.flatnonzero(linkable)
    n_pts = (go[lk + 1] - go[lk]) // 2 + 2
    pair_of_pt = np.repeat(lk, n_pts)
    starts = np.cumsum(n_pts) - n_pts
    plat = np.empty(n_pts.sum(), np.int64)
    plon = np.empty_like(plat)
    plat[starts], plon[starts] = lat[fr[lk]], lon[fr[lk]]
    ends = starts + n_pts - 1
    plat[ends], plon[ends] = lat[to[lk]], lon[to[lk]]
    mid = np.ones(len(plat), bool)
    mid[starts] = mid[ends] = False
    gi = np.concatenate([np.arange(go[p], go[p + 1], 2) for p in lk[n_pts > 2]]) if (n_pts > 2).any() \
        else np.empty(0, np.int64)
    plat[mid], plon[mid] = geom[gi], geom[gi + 1]
    seg = np.ones(len(plat), bool)
    seg[ends] = False  # segment k: point k -> k + 1
    a = np.flatnonzero(seg)
    r0 = (np.minimum(plat[a], plat[a + 1]) - lat0) // dlat
    r1 = (np.maximum(plat[a], plat[a + 1]) - lat0) // dlat
    c0 = (np.minimum(plon[a], plon[a + 1]) - lon0) // dlon
    c1 = (np.maximum(plon[a], plon[a + 1]) - lon0) // dlon
    one = (r0 == r1) & (c0 == c1)
    pk.append(pair_of_pt[a[one]])
    bk.append(r0[one] * ncol + c0[one])
    for i in np.flatnonzero(~one):  # segments over several blocks (few)
        rr, cc = np.meshgrid(np.arange(max(r0[i], 0), min(r1[i], nrow - 1) + 1),
                             np.arange(max(c0[i], 0), min(c1[i], ncol - 1) + 1))
        pk.append(np.full(rr.size, pair_of_pt[a[i]]))
        bk.append((rr * ncol + cc).ravel())
    n = nrow * ncol
    pairs = _group(np.concatenate(bk), np.concatenate(pk), n)
    C = m.cells  # one row per linkage version, sorted by cell
    rows = np.arange(len(C["cell"]))
    links = _group(np.concatenate([vb[C["link1"]], vb[C["link2"]]]), np.concatenate([rows, rows]), n)
    files = []
    for b in range(n):
        p, r = pairs[b], links[b]
        if not len(p) and not len(r):
            files.append(b"")
            continue
        olat, olon = lat0 + (b // ncol) * dlat, lon0 + (b % ncol) * dlon
        olat, olon = olat // coord_step, olon // coord_step  # query.rs add_block
        rnd = lambda x: np.floor_divide(x + coord_step // 2, coord_step)  # noqa: E731 (nearest multiple)
        v = np.unique(np.concatenate([fr[p], to[p]]))
        g_n = np.where(linkable[p], go[p + 1] - go[p], 0)
        g = np.concatenate([geom[go[q]:go[q + 1]] for q in p[g_n > 0]]).astype(np.int64) if (g_n > 0).any() \
            else np.empty(0, np.int64)
        g[0::2] = rnd(g[0::2]) - olat
        g[1::2] = rnd(g[1::2]) - olon
        parts = [[BLOCK_MAGIC, BLOCK_VERSION, b, len(v), len(p), len(g), len(r), coord_step],
                 _deltas(v), rnd(lat[v]) - olat, rnd(lon[v]) - olon, _deltas(p),
                 np.searchsorted(v, fr[p]), np.searchsorted(v, to[p]), ln[p],
                 np.stack([f0[p], f1[p]], 1).ravel(), np.stack([wf[0::2][p], wf[1::2][p]], 1).ravel(),
                 g_n, g, _deltas(C["cell"][r])] + [C[f"link{k}"][r] for k in range(6)] + \
                [P["member"][p], C["member"][r]]
        files.append(b"".join(np.asarray(x, "<i4").tobytes() for x in parts))
    grid = {"lat0": lat0, "lon0": lon0, "dlat": dlat, "dlon": dlon, "nrow": nrow, "ncol": ncol}
    return grid, files


def _u16(a: np.ndarray) -> np.ndarray:
    return a.astype("<u2") if a.min(initial=0) >= 0 and a.max(initial=0) < 1 << 16 else a.astype(np.int32)


def master_egress(m, secs_step: int = 1) -> dict[str, np.ndarray]:
    """The master's pruned egress table (web_master: each member's, idf_raptor
    prune.rs, merged): per point the count, stops (delta-coded, ascending),
    walking seconds and member masks. Seconds are coded for gzip: each minus
    the previous point's for the same stop and rank among that point's entries
    for the stop (neighbouring cells share most stops at similar walks), zigzag,
    in two byte planes (wasm.rs net_build). ``secs_step`` > 1 keeps only the bin of
    that many seconds each falls in, decoded as its middle (ROUNDED; 1 = exact)."""
    E = m.egress
    point, stop = E["point"], E["stop"]
    counts = np.bincount(point, minlength=m.n_points)
    first = np.r_[True, point[1:] != point[:-1]]
    delta = np.where(first, stop, np.diff(stop, prepend=0))
    if delta.min(initial=0) < 0:
        raise ValueError("egress stops not ascending within a point")
    # rounded: the bin of secs_step seconds (wasm.rs decodes its middle). Bins never straddle a minute and
    # minutes are seconds // 60, so a cell's minutes stay exact where its stop times fall on whole bins;
    # rounding to the nearest multiple instead pushed 58-59 s to the next minute, never back (a bias)
    q = E["secs"].astype(np.int64) // secs_step
    same = np.r_[False, (point[1:] == point[:-1]) & (stop[1:] == stop[:-1])]
    run = np.cumsum(~same)  # rank of each entry among its point's entries for the stop
    rank = np.arange(len(point)) - np.flatnonzero(~same)[run - 1]
    if rank.max(initial=0) >= 16:
        raise ValueError("over 16 entries for one stop at one point")
    key = (point << 24 | stop) << 4 | rank  # ascending (entries sorted by point, stop, seconds)
    want = ((point - 1) << 24 | stop) << 4 | rank
    j = np.searchsorted(key, want)
    hit = (point > 0) & (j < len(key)) & (key[np.minimum(j, len(key) - 1)] == want)
    res = q - np.where(hit, q[np.minimum(j, len(key) - 1)], 0)
    z = (res << 1) ^ (res >> 63)
    if z.max(initial=0) >= 1 << 16:
        raise ValueError("egress seconds residuals over 16 bits")
    return {"egress.counts": _u16(counts), "egress.stops": _u16(delta), "egress.secs_lo": (z & 255).astype(np.uint8),
            "egress.secs_hi": (z >> 8).astype(np.uint8), "egress.member": E["member"].astype(np.uint8)}


def encode_transit(t: dict, n_stops: int) -> dict[str, np.ndarray]:
    """A day's timetable (bundle transit-<date>/ arrays) as the web engine
    stages it: arrivals coded (``arrival_codes``), departures as dwell over
    arrivals, transfers as per-stop offsets, delta-coded targets and values
    (wasm.rs transit_build). Master networks add member masks."""
    out = {f"transit.{k}": t[k] for k in ("pattern_offsets", "pattern_stops", "pickup", "dropoff", "running",
                                         "no_overtaking", "n_trips", "time_offsets", "stop_pattern_offsets",
                                         "stop_patterns")}
    out["transit.arrival_codes"] = arrival_codes(t["pattern_offsets"], t["time_offsets"], t["n_trips"], t["arrivals"])
    out["transit.dwell"] = (t["departures"].astype(np.int64) - t["arrivals"]).astype(np.int64)
    for kind in ("street", "gtfs"):
        off, tr = t[f"{kind}_transfer_offsets"], t[f"{kind}_transfers"]
        src = np.repeat(np.arange(n_stops), np.diff(off) // 2)
        tg = tr[0::2].astype(np.int64)
        first = np.r_[True, src[1:] != src[:-1]] if len(src) else np.empty(0, bool)
        out[f"transit.{kind}_offsets"] = off // 2
        out[f"transit.{kind}_targets"] = np.where(first, tg, np.diff(tg, prepend=0)) if len(tg) else tg
        out[f"transit.{kind}_values"] = tr[1::2]
    return out


def encode_master_transit(t: dict, n_stops: int, walk_mm: int) -> dict[str, np.ndarray]:
    """A master network's day (web_master: patterns in common order with their
    members, transfers as (source, target, value, members) rows sorted by
    source) as the web engine stages it (``encode_transit``, plus masks)."""
    out = {f"transit.{k}": t[k] for k in ("pattern_offsets", "pattern_stops", "pickup", "dropoff", "running",
                                         "no_overtaking", "n_trips", "time_offsets", "stop_pattern_offsets",
                                         "stop_patterns", "pattern_member")}
    out["transit.arrival_codes"] = arrival_codes(t["pattern_offsets"], t["time_offsets"], t["n_trips"], t["arrivals"])
    out["transit.dwell"] = (t["departures"].astype(np.int64) - t["arrivals"]).astype(np.int64)
    for kind in ("street", "gtfs"):
        src, tg = t[f"{kind}_src"], t[f"{kind}_targets_abs"]
        first = np.r_[True, src[1:] != src[:-1]] if len(src) else np.empty(0, bool)
        out[f"transit.{kind}_offsets"] = np.concatenate([[0], np.cumsum(np.bincount(src, minlength=n_stops))])
        out[f"transit.{kind}_targets"] = np.where(first, tg, np.diff(tg, prepend=0)) if len(tg) else tg
        if kind == "street":  # whole seconds at the search's walking speed: all the search uses (wasm.rs transfers)
            out["transit.street_secs"] = t["street_values"] // walk_mm
        else:
            out[f"transit.{kind}_values"] = t[f"{kind}_values"]
        out[f"transit.{kind}_member"] = t[f"{kind}_member"]
    return out


def master_planner(m) -> dict[str, np.ndarray]:
    """The timed rider's planner data in the master's stop numbering (rider.py, wasm.rs planner_build): IDFM's
    declared change times as published (the raw feed), every member's stops, as CSR by the stop changed from
    (offsets, targets delta-coded within a stop, seconds; a pair two members number alike kept once, its shortest
    time), and the planner's margins."""
    import idf_raptor
    import pandas as pd

    from . import rider
    from .network import feed_file

    raw = rider.raw_transfers()
    n_stops = len(m.stops)
    pairs = []
    for mem in m.members:
        off, tg, secs = rider.declared(list(idf_raptor.gtfs_stop_ids(str(feed_file(mem.id)))), raw)
        src = np.repeat(np.arange(len(off) - 1), np.diff(off))
        pairs.append(pd.DataFrame({"f": mem.stop_canon[src], "t": mem.stop_canon[tg], "s": secs}))
    t = pd.concat(pairs).groupby(["f", "t"], as_index=False).s.min().sort_values(["f", "t"])
    offsets = np.zeros(n_stops + 1, np.int64)
    np.add.at(offsets, t.f.to_numpy() + 1, 1)
    offsets = np.cumsum(offsets)
    f, tg = t.f.to_numpy(), t.t.to_numpy()
    first = np.r_[True, f[1:] != f[:-1]] if len(f) else np.empty(0, bool)
    return {"offsets": offsets, "targets": np.where(first, tg, np.diff(tg, prepend=0)).astype(np.int32),
            "secs": t.s.to_numpy(np.int32),
            "rules": np.array([rider.UNDECLARED_EXTRA_S, rider.SAME_STOP_S, rider.EARLY_S, rider.EARLY_HEADWAY_S],
                              np.int32)}


def _put_days(folder: Path, days: dict[str, dict[str, np.ndarray]]) -> dict:
    """Each day's staged arrays as files, an array identical to an earlier
    day's stored once: manifest entries {dtype, len, gz, path}."""
    seen: dict[bytes, dict] = {}
    out = {}
    for day, arrays in days.items():
        files = {}
        for k, a in arrays.items():
            w = web_array(a)
            key = k.encode() + w.dtype.str.encode() + w.tobytes()
            if key not in seen:
                name = f"transit-{day}.{k.removeprefix('transit.')}"
                seen[key] = {**_put(folder, name, w), "path": f"{name}.bin.brotli"}
            files[k] = seen[key]
        out[day] = files
    return out


MASTER = "master"  # net/master/: what the networks share


def _rel(entry: dict, folder: str) -> dict:
    return {**entry, "path": f"{folder}/{entry.get('path', '')}"}


def export_stretch(m, base: Path) -> dict | None:
    """The network with its delays (ticket #65), in net/master/: each common pattern's factors (web_master.master_stretch),
    for the manifests' ``stretch``. None when the map doesn't count the delays (settings.map_delays): no file written,
    no ``stretch`` in the manifests, and the engine routes every departure on the published timetable (worker.js
    timetable)."""
    from . import web_master

    if not map_delays():
        return None
    return {k: {**_put(base, f"stretch.{k}", a), "path": f"{MASTER}/stretch.{k}.bin.brotli"}
            for k, a in web_master.master_stretch(m).items()}


def export_master(ids: list[str], out: Path, rounding: dict = EXACT) -> dict:
    """net/master/ and net/<id>/: the networks as slices of one master network
    (web_master), as the web engine loads them (wasm.rs net_build, transit_build).

    net/master/: the street blocks (streets/<block>.brotli, one file per non-empty block; their
    cumulative sizes in streets.index.bin.brotli, which says which blocks are empty),
    the pruned egress table, each day's timetable, lines (names for hover routes)
    and each pattern's mode, with member masks. net/<id>/: the network's manifest
    (its member bit, settings, every file's path relative to net/), its stops'
    street vertices, station entrances and pathways in the common numbering, and
    the maps from its own stop and pattern ids to the common ones (tests).
    ``rounding``: ROUNDED or EXACT (module docstring)."""
    import idf_raptor

    from . import web_master
    from .bundle import _f32_mm

    secs_step = rounding["secs_step"]
    m = web_master.build(ids)
    speeds = {_f32_mm(mem.s["walk_speed"]) for mem in m.members}
    if len(speeds) != 1:
        raise ValueError(f"members walk at different speeds: {speeds}")
    walk_mm = speeds.pop()
    base = out / "net" / MASTER
    shutil.rmtree(base, ignore_errors=True)
    egress = master_egress(m, secs_step)
    grid, blocks = master_blocks(m, rounding["coord_step"])
    n_stops = len(m.stops)
    days = {d: encode_master_transit(t, n_stops, walk_mm) for d, t in m.transit.items()}
    planner_arrays = master_planner(m)
    own_arrays = {mem.id: web_master.member_arrays(mem) for mem in m.members}
    _prefetch([web_array(a).tobytes() for a in (*egress.values(), *planner_arrays.values(),
                                                *(a for d in days.values() for a in d.values()),
                                                *(a for o in own_arrays.values() for a in o.values()))] + blocks)
    shared: dict = {}
    for k, a in egress.items():
        shared[k] = {**_put(base, k, a), "path": f"{MASTER}/{k}.bin.brotli"}
    gz = [_brotli(x) if x else b"" for x in blocks]
    offsets = np.concatenate([[0], np.cumsum([len(x) for x in gz])]).astype("<u4")  # sizes: which blocks are empty
    (base / "streets").mkdir(parents=True)
    for b, x in enumerate(gz):  # one file per block: static hosts don't all serve byte ranges (Cloudflare Pages doesn't)
        if x:
            (base / "streets" / f"{b}.brotli").write_bytes(x)
    _br(base / "streets.index.bin.brotli", offsets.tobytes())
    transit = {day: {"n_stops": n_stops, "files": {k: _rel(f, MASTER) for k, f in files.items()}}
               for day, files in _put_days(base, days).items()}
    lines, modes = web_master.master_lines(m)
    _br(base / "lines.json.brotli", json.dumps(lines, ensure_ascii=False, separators=(",", ":")).encode())
    from . import bundle

    mode_index = np.array([bundle.MODES.index(x) if x in bundle.MODES else 255 for x in modes], np.uint8)
    shared["pattern_mode"] = {**_put(base, "pattern_mode", mode_index), "path": f"{MASTER}/pattern_mode.bin.brotli"}
    _br(base / "detail.shapes.bin.brotli", shapes_file(m, rounding["coord_step"], rounding["shape_m"]))  # the trip detail's walks
    planner = {k: {**_put(base, f"planner.{k}", a), "path": f"{MASTER}/planner.{k}.bin.brotli"}
               for k, a in planner_arrays.items()}  # the timed rider's (ticket #60), loaded at the first timed click
    stretch = export_stretch(m, base)
    from .census import grid_index

    _, _, gx0, gy0 = grid_index()
    net = {"n_vertices": len(m.lat), "n_pairs": len(m.pairs["from"]), "n_points": m.n_points, "grid": grid,
           "secs_step": secs_step, "transfer_mm_per_s": walk_mm,
           "lattice_origin": [float(gx0), float(gy0)],  # the 200 m grid's lower-left corner, EPSG:3035 (the finer map's tiles)
           "blocks": f"{MASTER}/streets/", "index": f"{MASTER}/streets.index.bin.brotli"}
    for i, mem in enumerate(m.members):
        folder = out / "net" / mem.id
        shutil.rmtree(folder, ignore_errors=True)
        own = {}
        for k, a in own_arrays[mem.id].items():
            own[k] = {**_put(folder, k, a), "path": f"{mem.id}/{k}.bin.brotli"}
        # the night rule is the engine's (answer.rs departure); kept in the manifest for workers cached before it was
        NIGHT_END = f"{idf_raptor.NIGHT_END_S // 3600:02d}:{idf_raptor.NIGHT_END_S // 60 % 60:02d}"
        maps = {}
        for k, a in (("stops", mem.stop_canon), ("patterns", mem.pattern_canon)):
            maps[k] = {**_put(folder, f"map.{k}", a.astype(np.int32)), "path": f"{mem.id}/map.{k}.bin.brotli"}
        manifest = {"version": 5, "scenario": mem.id, "member": i, "master": MASTER, "settings": mem.s,
                    "files": {**own, **shared}, "net": net, "transit": transit, "night_end": NIGHT_END,
                    "lines": f"{MASTER}/lines.json.brotli", "maps": maps, "planner": planner,
                    **({"stretch": stretch} if stretch is not None else {})}
        (folder / "manifest.json").write_text(json.dumps(manifest, indent=1))
    size = sum(f.stat().st_size for f in base.rglob("*") if f.is_file())
    log.info("net/%s: %.0f MB (streets %.0f MB in %d block files) for %d networks", MASTER, size / 1e6,
             offsets[-1] / 1e6, sum(1 for x in gz if x), len(ids))
    return net


def own_maps(site: Path, sc: str) -> dict[str, np.ndarray]:
    """A network's own stops and patterns -> their common numbers on an exported site (export_master)."""
    import brotli

    return {k: np.frombuffer(brotli.decompress((site / "net" / sc / f"map.{k}.bin.brotli").read_bytes()), "<i4")
            for k in ("stops", "patterns")}


def _detail(out: Path) -> None:
    """What the trip detail's panel shows beside the engine's answers (ticket #75), fetched when it opens (worker.js panel):
    where the stops and the entrances are, each stop's station page, each pattern's timetable page. By the common numbers the
    networks' manifests map theirs to. Degrees in millionths for the stops (11 cm), in ten-millionths for the entrances."""
    from . import bundle, horaires
    from .station_access import page_of

    net = out / "net"
    ids = [p.parent.name for p in sorted(net.glob("*/manifest.json"))]
    current = bundle.Bundle(bundle.path_for("current"), grid=False)
    common = np.zeros((2, 0), np.int64)  # where each common stop is, in the first network that has it
    known = np.zeros(0, bool)
    for i in sorted(ids, key=lambda i: i != "current"):
        b = current if i == "current" else bundle.Bundle(bundle.path_for(i), grid=False)
        stops, patterns = own_maps(out, i).values()
        at = np.round(b._stop_ll().T * 1e6)
        if np.isnan(at).any():
            raise ValueError(f"{i}: stops without coordinates in the feed")
        at = at.astype(np.int64)
        if (more := stops.max() + 1 - len(known)) > 0:
            common, known = np.pad(common, ((0, 0), (0, more))), np.pad(known, (0, more))
        new = ~known[stops]
        common[:, stops[new]], known[stops] = at[:, new], True
        elsewhere = np.flatnonzero((common[:, stops] != at).any(0))
        pages: dict[str, list[int]] = {}
        for p, page in zip(patterns.tolist(), horaires.pattern_pages(b, current)):
            if page is not None:
                pages.setdefault(page, []).append(p)
        ent = b._entrances() if b.entrances is not None else {"lat": np.zeros(0), "lon": np.zeros(0)}
        _br(net / i / "detail.json.brotli", json.dumps({
            "entrances": [np.round(np.asarray(ent[k]) * 1e7).astype(np.int64).tolist() for k in ("lat", "lon")],
            "stops": {int(stops[s]): at[:, s].tolist() for s in elsewhere},
            "stations": {int(stops[s]): [x, page] for s, x in enumerate(b._stop_ids) if (page := page_of(x))},
            "timetables": pages}, separators=(",", ":")).encode())
    _br(net / MASTER / "detail.stops.bin.brotli", common.astype("<i4").tobytes())


def places_file() -> bytes:
    """Each cell's column then row on the 200 m lattice (uint16), as the browser's engine places the cells (engine.js setPlaces)."""
    from .census import grid_index

    ix, iy, *_ = grid_index()
    return np.stack([ix, iy]).astype("<u2").tobytes()


def _layers(out: Path, ids: list[str], rounding: dict = EXACT) -> None:
    """Static versions of the live server's /api layers."""
    from . import raster as rst
    from . import scenarios, tab_layers
    from .census import load_grid

    data = out / "data"
    raster = rst.raster_index()
    index = raster["index"].astype("<u4").tobytes()
    grid = load_grid()
    w = np.stack([grid["pop"].to_numpy(float), grid["jobs"].to_numpy(float)]).astype("<f8").tobytes()
    places = places_file()
    fill, fill_meta = tab_layers.fill_layer()  # cells outside the network: filled from the nearest inside cell
    built = {}
    for sc in ids:
        layers = [("onehour", sc, lambda s=sc: tab_layers.onehour_layer(s))]  # each city time budget: <sc>-<T>min
        layers += [("onehour", f"{sc}-{t}min", lambda s=sc, t=t: tab_layers.onehour_layer(s, t))
                   for t in tab_layers.CITY_MINUTES if t != 60]
        layers += [("needed", sc, lambda s=sc: tab_layers.needed_layer(s))]
        built[sc] = [(kind, name, fn()) for kind, name, fn in layers]
    _prefetch([index, w, places, fill] + [b[0] for layers in built.values() for _, _, b in layers if b is not None])
    _br(data / "index.bin.brotli", index)
    _br(data / "weights.bin.brotli", w)
    _br(data / "places.bin.brotli", places)
    _br(data / "fill.bin.brotli", fill)
    (data / "fill.json").write_text(json.dumps(fill_meta))
    for sc in ids:
        (data / "lines").mkdir(parents=True, exist_ok=True)
        (data / "lines" / f"{sc}.json").write_text(json.dumps(scenarios.map_lines(sc)))
        for kind, name, b in built[sc]:
            if b is None:
                continue
            _br(data / kind / f"{name}.bin.brotli", b[0])
            (data / kind / f"{name}.json").write_text(json.dumps(b[1], separators=(",", ":")))
        _reach(data / "reach", sc, rounding["reach_log"])
    return raster


def _reach(folder: Path, sc: str, log_ratio: float | None) -> None:
    """A network's reach layer in pieces, one file each: the page fetches what it shows first (55-reach.js)."""
    from . import tab_layers

    layer = tab_layers.reach_layer(sc, log_ratio)
    if layer is None:
        return
    pieces = {part: tab_layers.reach_piece(sc, part, log_ratio)[0] for part in tab_layers.REACH_PARTS}  # ~30 MB
    _prefetch(pieces.values())
    for part, body in pieces.items():
        _br(folder / sc / f"{part}.bin.brotli", body)
    (folder / f"{sc}.json").write_text(json.dumps(layer[1], separators=(",", ":")))


# The page a saved picture opens unseen (96-export.js, exportCounted): its views in the host's count of visits are the
# pictures saved. Not in the sitemap, not for search engines.
SAVED = ('<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8"><meta name="robots" content="noindex">'
         "<title>Image enregistrée</title></head><body></body></html>\n")


def _hosting(out: Path) -> None:
    (out / "_headers").write_text(HEADERS)
    (out / "404.html").write_text(NOT_FOUND)
    (out / "image-enregistree.html").write_text(SAVED, encoding="utf-8")


def _engine(out: Path) -> None:
    eng = out / "engine"
    eng.mkdir(exist_ok=True)
    shutil.copy(build_wasm(), eng / "idf_raptor.wasm")
    shutil.copy(build_wasm(simd=True), eng / "idf_raptor.simd.wasm")
    for p in ASSETS.glob("*.js"):
        shutil.copy(p, eng / p.name)


def _page(out: Path, raster: dict | None = None) -> None:
    from . import bundle, station_pages, vector_tiles, webmap
    from . import raster as rst
    from .census import load_grid

    raster = raster or rst.raster_index()
    grid = load_grid()
    totals = {"pop": grid["pop"].sum(), "jobs": grid["jobs"].sum()}
    day = json.loads((bundle.path_for("current") / "settings.json").read_text())["day"]  # Bundle.s's, not loaded (2 s)
    page = webmap.live_page(raster, day, totals, static=True, engine=engine_version(out))
    (out / "index.html").write_text(_split_page(page, out), encoding="utf-8")
    vector_tiles.copy(page, out / PAGE_DIR)  # the static layers' tiles the page asks for
    (out / "about.html").write_text(webmap.about_html(), encoding="utf-8")
    (out / "licences.txt").write_text(notices(), encoding="utf-8")
    if map_delays():  # the delays page: only when the map counts them
        from . import delays_page

        (out / "retards.html").write_text(delays_page.page(), encoding="utf-8")
    else:
        (out / "retards.html").unlink(missing_ok=True)  # from an export with the delays
    shutil.copyfile(PREVIEW, out / "preview.jpg")  # the link preview (og:image)
    for name, (data, _) in webmap.site_icons().items():  # the tab icon at the root: /favicon.ico for all
        (out / name).write_bytes(data)
    stations = station_pages.write(out)  # /gares/: one page per GPE station (once its figures are computed)
    from . import station_access

    stations += station_access.write(out)  # /stations/, /lignes/: every station's access and changes, no review panel
    from . import horaires

    stations += horaires.write(out)  # /horaires/: the modelled timetables, opened at the map's hour (?h=)
    # the sitemap's lastmod: the last commit's day (when the pages last changed; a rebuild alone changes nothing)
    today = subprocess.run(["git", "-C", str(ROOT), "log", "-1", "--format=%cs"], capture_output=True, text=True).stdout.strip() \
        or dt.date.today().isoformat()
    (out / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {SITE}sitemap.xml\n")
    (out / "sitemap.xml").write_text('<?xml version="1.0" encoding="UTF-8"?>\n'
                                     '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' +
                                     "".join(f"  <url><loc>{SITE}{p}</loc><lastmod>{today}</lastmod></url>\n"
                                             for p in ("", "about", *(["retards"] if map_delays() else []), *stations)) +
                                     "</urlset>\n")


def notices() -> str:
    """licences.txt: THIRD-PARTY.md, then the licences it points to. The engine the site hands out holds code translated
    from Conveyal R5 and others, whose licences ask that their notices go with it. The About page links to it."""
    return "\n\n".join(f"{'=' * 78}\n{f}\n{'=' * 78}\n\n{(ROOT / f).read_text(encoding='utf-8').strip()}" for f in NOTICES) + "\n"


def engine_version(out: Path) -> str | None:
    """The engine's files' version (their content): in their URLs (LIVE.engine, worker.js), so a page always runs
    the engine it was exported with. None without an engine (a page alone: tests)."""
    if not (out / "engine").is_dir():
        return None
    h = hashlib.sha256()
    for p in sorted((out / "engine").iterdir()):
        h.update(p.name.encode() + p.read_bytes())
    return h.hexdigest()[:12]


PAGE_DIR = "page"  # the page's big blocks as files: named by version or content, cached for good (HEADERS)
DATA_HEAD = "<script>\nconst DATA = "  # the app's script opens with its data (templates/map/00-data.js)


def _split_page(page: str, out: Path) -> str:
    """The page with its big inline blocks moved to their own files in out/page/: MapLibre's script and
    style (6.8 MB of HTML, almost all of it the data, became ~0.3 MB: search engines read a light page,
    and visitors cache the rest). Plain <script src> in the same places run in the same order, and
    top-level declarations are shared between classic scripts: the app is unchanged (inline_page undoes it)."""
    from . import webmap

    d = out / PAGE_DIR
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True, exist_ok=True)  # a Finder window may have written a .DS_Store in it meanwhile
    v = webmap.MAPLIBRE_VERSION

    def swap(page: str, old: str, new: str) -> str:
        if page.count(old) != 1:
            raise ValueError(f"page: expected one {old[:40]!r}")
        return page.replace(old, new)

    for kind, ext in (("style", "css"), ("script", "js")):
        body = webmap._vendor(f"maplibre-gl.{ext}")
        name = f"maplibre-gl.{v}.{ext}"
        (d / name).write_text(body, encoding="utf-8")
        tag = f'<link rel="stylesheet" href="{PAGE_DIR}/{name}">' if kind == "style" else \
              f'<script src="{PAGE_DIR}/{name}"></script>'
        page = swap(page, f"<{kind}>{body}</{kind}>", tag)
    i = page.index(DATA_HEAD)
    j = page.index(";\n", i) + 2  # the data is one line of JSON (no newline in it)
    data = page[i + len("<script>\n"):j]
    name = f"data.{hashlib.sha256(data.encode()).hexdigest()[:12]}.js"
    (d / name).write_text(data, encoding="utf-8")
    return page[:i] + f'<script src="{PAGE_DIR}/{name}"></script>\n<script>\n' + page[j:]


def inline_page(out: Path) -> str:
    """out/index.html with the files _split_page made put back inline: the page as live_page built it."""
    import re

    page = (out / "index.html").read_text(encoding="utf-8")
    read = lambda name: (out / PAGE_DIR / name).read_text(encoding="utf-8")  # noqa: E731
    page = re.sub(rf'<script src="{PAGE_DIR}/(data\.\w+\.js)"></script>\n<script>\n',
                  lambda m: "<script>\n" + read(m.group(1)), page)
    page = re.sub(rf'<link rel="stylesheet" href="{PAGE_DIR}/([^"]+\.css)">', lambda m: f"<style>{read(m.group(1))}</style>", page)
    return re.sub(rf'<script src="{PAGE_DIR}/(maplibre[^"]+\.js)"></script>', lambda m: f"<script>{read(m.group(1))}</script>", page)


PREVIEW = Path(__file__).parent / "templates" / "preview.jpg"  # scripts/preview_image.mjs
SITE = "https://transports.albanceau.com/"  # the published address (robots.txt, sitemap.xml; the page's canonical link)
# (Pages serves about.html at /about: /about.html answers with a redirect, which search engines report as an error)
NOTICES = ["THIRD-PARTY.md", "licenses/Apache-2.0.txt", "src/idf_transit/templates/fonts/source-sans-3-LICENSE.md",
           "src/idf_transit/templates/fonts/OFL.txt"]  # licences.txt
PAGE_SOURCES = [
    *NOTICES[:2],  # (the fonts' are under fonts/*)
    "src/idf_transit/webmap.py", "src/idf_transit/vector_tiles.py", "src/idf_transit/templates/map.html",
    "src/idf_transit/templates/map/*.js", "src/idf_transit/templates/about.css", "src/idf_transit/templates/fonts/*",
    "src/idf_transit/templates/icons/*.png", "src/idf_transit/templates/preview.jpg", "methodology.md",
    "src/idf_transit/snapshot.json", "data/raw/sources.json", "corrections/map_day.csv",  # the map's day, the feed's date
    "outputs/accessibility/markers_*.json",
    # /gares/
    "src/idf_transit/station_pages.py", "data/processed/station_pages.json", "data/processed/station_images/*.jpg",
    # /stations/, /lignes/
    "src/idf_transit/station_access.py", "data/processed/station_access.json", "src/idf_transit/station_foot.py",
    "data/processed/station_access/foot/*.json", "src/idf_transit/depth.py", "results/access/gpe_leaflets.csv",
    "src/idf_transit/lidar_review.py", "src/idf_transit/lidar_station.py", "results/lidar/*.json", "results/lidar/review.csv",
    # /horaires/
    "src/idf_transit/horaires.py", "src/idf_transit/fallback_lines.py", "corrections/fallback_lines.csv",
    "src/idf_transit/full_timetable.py", "data/processed/departements_idf.parquet",
    # /retards
    "src/idf_transit/delays_page.py", "results/disturbed_network/*.json"]
ENGINE_SOURCES = ["src/idf_transit/templates/web/*.js", "rust/idf_raptor/src/*.rs", "rust/idf_raptor/Cargo.toml",
                  "rust/idf_raptor/Cargo.lock", "rust/idf_raptor/rust-toolchain.toml"]
LAYER_SOURCES = ["src/idf_transit/raster.py", "src/idf_transit/tab_layers.py", "src/idf_transit/layers.py",
                 "src/idf_transit/linework.py", "src/idf_transit/scenarios.py", "src/idf_transit/gpe_tracks.py",
                 "data/processed/scenarios/gpe_tracks-*.json", "data/processed/transit_line_shapes.parquet",
                 "data/processed/transit_lines.parquet", "data/processed/transit_stations.parquet", "data/processed/bus_lines.parquet"]
NET_SOURCES = ["src/idf_transit/web_master.py"]
DETAIL_SOURCES = ["src/idf_transit/station_access.py", "data/processed/station_access.json", "src/idf_transit/horaires.py"]
# The parts of the site an export over an earlier one redoes when one of their sources changed (export's update):
# net (net/: export_master, a minute), detail (the trip detail's files in net/, with it or alone, seconds), layers (data/:
# _layers, seconds), engine (engine/), page (the rest), with what each source feeds. The page reads the layers' modules
# (the raster, the bus lines) and names the engine's version (LIVE.engine). Any other source (this module), the networks or the rounding changed: everything is redone.
# The Rust crate also feeds the networks (their prune and night rule, web_master.export_master): its sources redo them
# too. The modules the networks are read with (STAMP_ONLY) belong to no part: a change to one redoes everything.
CODE_PARTS = [(DETAIL_SOURCES, {"page", "detail"}), (PAGE_SOURCES, {"page"}), (ENGINE_SOURCES[:1], {"engine", "page"}),
              (ENGINE_SOURCES[1:], {"engine", "page", "net"}), (LAYER_SOURCES, {"layers", "page"}),
              (NET_SOURCES, {"net"})]
# In no part, so a change redoes everything: this module, the delays, and what the networks are read with (bundles, the
# timed rider, line colours, residents, paths).
STAMP_ONLY = ["src/idf_transit/static_site.py", "src/idf_transit/as_run.py", "corrections/as_run.csv",
              "src/idf_transit/bundle.py", "src/idf_transit/rider.py", "src/idf_transit/linecolours.py",
              "src/idf_transit/census.py", "src/idf_transit/config.py"]
# What the site is made from, relative to the repo (globs). Made of the lists above, never written out again: files
# listed in a part only (the timetables, the station access pages) changed without an export noticing.
SOURCES = list(dict.fromkeys(g for globs, _ in CODE_PARTS for g in globs)) + STAMP_ONLY
# Data (_inputs): a bundle feeds the networks, the layers' list of networks and the page (its day); the one-hour
# city and reach layers, the layers. Other data: everything.
DATA_PARTS = [("bundle/", {"net", "layers", "page"}), ("onehour/", {"layers", "page"}), ("reach/", {"layers", "page"})]


def _update_plan(out: Path, ids: list[str], rounding: dict) -> set[str] | None:
    """What an update of ``out`` must redo (parts of CODE_PARTS, possibly none), or None for a full export:
    no stamp, other networks or rounding, a source outside the parts changed, or a file changed by hand."""
    from fnmatch import fnmatch

    p = out / "version.json"
    if not p.exists():
        return None
    v = json.loads(p.read_text())
    if v["networks"] != ids or v["rounding"] != rounding or v.get("delays", True) != map_delays():
        return None
    now = _inputs(ids)
    if _outputs(out) != v["files"]:
        return None
    todo = set()
    old, new = v["inputs"]["data"], now["data"]
    for k in set(old) | set(new):
        if old.get(k) == new.get(k):
            continue
        parts = next((t for prefix, t in DATA_PARTS if k.startswith(prefix)), None)
        if parts is None:
            return None
        todo |= parts
    old, new = v["inputs"]["code"], now["code"]
    for k in set(old) | set(new):
        if old.get(k) == new.get(k):
            continue
        parts = next((t for globs, t in CODE_PARTS if any(fnmatch(k, g) for g in globs)), None)
        if parts is None:
            return None
        todo |= parts
    return todo


def export(out: Path = OUT, only: list[str] | None = None, exact: bool = False, full: bool = False) -> Path:
    """Write the static site (see the module docstring). ``only``: the networks
    to include (default: every network with a bundle; step-free versions with
    their base network). ``exact``: round nothing (EXACT, for the identity
    checks); default ROUNDED, the published version."""
    from . import bundle, layers, tab_layers

    layers.refresh()  # the timetable's, before what changed is looked for
    offered = tab_layers.scenario_list()  # networks with a built network, current first
    if only:
        offered = [o for o in offered if o["id"] in only or o["id"] == "current"]
    for o in offered:
        if o["stepfree"] and not bundle.exists(o["stepfree"]["id"]):
            o["stepfree"] = None
    offered = [o for o in offered if bundle.exists(o["id"])]
    ids = [o["id"] for o in offered] + [o["stepfree"]["id"] for o in offered if o["stepfree"]]
    log.info("networks: %s", ", ".join(ids))
    rounding = EXACT if exact else ROUNDED
    _brotli_used.clear()
    todo = None if full else _update_plan(out, ids, rounding)
    whole = todo is None
    if not whole:  # only some parts changed: the page or the engine in seconds, the networks in a minute
        log.info("update: %s", ", ".join(sorted(todo)) or "nothing changed")
        if (out / "_headers").read_text() != HEADERS:  # the hosting rules (HEADERS) changed with the code
            todo.add("hosting")
    else:
        out.mkdir(parents=True, exist_ok=True)
        shutil.rmtree(out / "engine", ignore_errors=True)  # rewritten whole: nothing left from an older export
        todo = {"net", "detail", "layers", "hosting", "engine", "page"}
    if todo:
        todo.add("page")  # it names the site's version (webmap.site_version), which any change moves
    raster = None
    if "net" in todo:
        export_master(ids, out, rounding)
        for stale in sorted((out / "net").iterdir()):  # networks no longer offered
            if stale.name not in ids and stale.name != MASTER:  # a stray file too (a Finder .DS_Store)
                shutil.rmtree(stale) if stale.is_dir() and not stale.is_symlink() else stale.unlink()
    if todo & {"net", "detail"}:
        _detail(out)
    if "layers" in todo:
        shutil.rmtree(out / "data", ignore_errors=True)  # rewritten whole: nothing left from an older export
        (out / "data").mkdir()
        (out / "data" / "scenarios.json").write_text(json.dumps(offered))
        raster = _layers(out, ids, rounding)
    if "hosting" in todo:
        _hosting(out)
    if "engine" in todo:
        _engine(out)
    if "page" in todo:
        _page(out, raster)
    if todo:
        write_version(out, ids, rounding)
    if exact or only:  # the published export's own entries are this run's
        _brotli_record("-".join(k for k, on in (("exact", exact), ("only", only)) if on), whole)
    if not whole:
        return out
    if not exact and not only:  # the published export: keep its files' entries and the exact export's
        _brotli_prune()
    total = sum(f.stat().st_size for f in out.rglob("*") if f.is_file())
    log.info("✓ %s: %.0f MB", out, total / 1e6)
    return out


def _sha(path: Path) -> str:
    import hashlib

    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def _inputs(ids: list[str]) -> dict:
    """Hashes of what an export of ``ids`` reads: code, bundles, layer sources."""
    from . import allpairs, bundle, scenarios

    code = {str(p.relative_to(ROOT)): _sha(p) for g in SOURCES for p in sorted(ROOT.glob(g))}
    data = {}
    for sc in ids:
        b = bundle.path_for(sc)
        data[f"bundle/{sc}"] = f"{b.name}:{_sha(b / 'settings.json')}"
        city = scenarios.onehour_dir(sc, delays=map_delays())
        for f in [city / "cells.csv", *sorted(city.glob("*min/cells.csv"))]:  # 60 min, then the other time budgets
            if f.exists():
                data[f"onehour/{sc}" + ("" if f.parent == city else f"/{f.parent.name}")] = _sha(f)
        done = allpairs.path_for(allpairs.settings(scenario=sc, delays=map_delays())) / "reach_done.npy"
        if done.exists():
            data[f"reach/{sc}"] = f"{done.parent.name}:{_sha(done)}"
    return {"code": code, "data": data}


_HASHED: dict[str, tuple[tuple, str]] = {}  # path -> (its stat, its hash): an update hashes the folder twice


def _outputs(out: Path) -> dict:
    """Every file's hash but version.json's, by path relative to ``out``, in path order. A file this process
    already hashed and that hasn't changed since (same inode, size and modification time) isn't read again."""
    import os

    files = []
    for top, _, names in os.walk(out):
        rel = os.path.relpath(top, out)
        # a Finder window open on the folder writes .DS_Store files at any time: not the site's, never counted
        files += [(n if rel == "." else f"{rel}/{n}", os.path.join(top, n)) for n in names if n != ".DS_Store"]
    files.sort(key=lambda f: f[0].split("/"))  # as sorted Paths
    hashes = {}
    for k, f in files:
        if os.path.basename(f) == "version.json" or not os.path.isfile(f):
            continue
        st = os.stat(f)
        stamp = (st.st_ino, st.st_size, st.st_mtime_ns)
        seen = _HASHED.get(f)
        if seen is None or seen[0] != stamp:
            seen = _HASHED[f] = (stamp, _sha(Path(f)))
        hashes[k] = seen[1]
    return hashes


def write_version(out: Path, ids: list[str], rounding: dict = EXACT) -> dict:
    from .results import _commit

    v = {"commit": _commit(), "networks": ids, "rounding": rounding, "inputs": _inputs(ids), "files": _outputs(out),
         **({} if map_delays() else {"delays": False})}  # --no-delays: the published timetable only
    (out / "version.json").write_text(json.dumps(v, indent=1) + "\n")
    return v


def check(out: Path = OUT) -> list[str]:
    """Differences between the folder and what an export from the codebase now
    would give (empty: in step)."""
    p = out / "version.json"
    if not p.exists():
        return [f"{p}: missing (not exported, or exported before stamps)"]
    v = json.loads(p.read_text())
    now = _inputs(v["networks"])
    diffs = [] if v.get("delays", True) == map_delays() else \
        [f"delays: exported {'with' if v.get('delays', True) else 'without'}, now {'with' if map_delays() else 'without'}"]
    for part in ("code", "data"):
        old, new = v["inputs"][part], now[part]
        for k in sorted(set(old) | set(new)):
            if old.get(k) != new.get(k):
                diffs.append(f"{part}: {k} " + ("added" if k not in old else "removed" if k not in new else "changed"))
    files = _outputs(out)
    for k in sorted(set(v["files"]) | set(files)):
        if v["files"].get(k) != files.get(k):
            diffs.append(f"site: {k} " + ("added" if k not in v["files"] else "missing" if k not in files
                                           else "changed by hand"))
    return diffs


SLOW_CPU_JS = """
// --- added by idf-transit web --serve --slow: each call into the engine is followed
// by busy time, so the engine runs as on a CPU %(cpu)g times slower (an old laptop)
function slowExports(x, k) {
  const out = {};
  for (const [name, f] of Object.entries(x)) {
    out[name] = typeof f !== "function" ? f : (...a) => {
      const t = performance.now(), r = f(...a), until = performance.now() + (performance.now() - t) * (k - 1);
      while (performance.now() < until) {}
      return r;
    };
  }
  return out;
}
"""


def serve(out: Path = OUT, port: int = 8778, slow: dict | None = None) -> None:
    """A plain static server for the folder (what any static host does,
    single byte ranges included, though the site no longer needs them).

    ``slow``: emulate a bad connection and an old computer, to see the site as
    such a visitor does: {"rtt_ms": each response waits one round trip,
    "down_bps": all responses share this many bytes a second, "cpu": the
    engine (engine.js, served modified) runs this many times slower}. The
    page's own work (parsing, drawing) isn't slowed: use Chrome's CPU
    throttling for it."""
    import functools
    import re
    import threading
    import time as _time
    from http import HTTPStatus
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

    pace = {"next": 0.0, "lock": threading.Lock()}
    TEXT = {".html", ".js", ".json", ".css", ".svg"}
    gz_cache: dict = {}

    def paced_write(outputfile, data: bytes) -> None:  # the shared downlink
        for i in range(0, len(data), 1 << 14):
            chunk = data[i:i + (1 << 14)]
            with pace["lock"]:
                start = max(_time.monotonic(), pace["next"])
                pace["next"] = start + len(chunk) / slow["down_bps"]
                done = pace["next"]
            _time.sleep(max(0.0, done - _time.monotonic()))
            outputfile.write(chunk)

    class Handler(SimpleHTTPRequestHandler):
        extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".wasm": "application/wasm",
                          ".js": "text/javascript"}

        def end_headers(self):  # revalidated at each visit but the versioned files (HEADERS): a device testing an
            if not self.path.startswith((f"/{PAGE_DIR}/", "/engine/")):  # export never runs an older copy of part of it
                self.send_header("Cache-Control", "no-cache")
            super().end_headers()

        def translate_path(self, path):  # /about is about.html, as Cloudflare Pages serves it (the pages link so)
            p = Path(super().translate_path(path))
            page = p.with_name(p.name + ".html")
            return str(page if not p.exists() and page.is_file() else p) + ("/" if path.split("?")[0].endswith("/") else "")

        def do_POST(self):  # the page's reports of what it showed (debuglog); not part of the site
            from . import debuglog

            n = int(self.headers.get("Content-Length") or 0)
            ok = debuglog.receive(self.path.split("?")[0], self.rfile.read(n))
            self.send_response(204 if ok else 404)
            self.end_headers()

        def send_head(self):
            if slow:
                _time.sleep(slow["rtt_ms"] / 1000)  # the request's round trip
                if self.path.split("?")[0] == "/engine/engine.js":
                    js = (out / "engine" / "engine.js").read_text()
                    js = js.replace("constructor(x) { this.x = x; }",
                                    f"constructor(x) {{ this.x = slowExports(x, {slow['cpu']}); }}")
                    body = (js + SLOW_CPU_JS % slow).encode()
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "text/javascript")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    import io

                    return io.BytesIO(body)
            m = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range", ""))
            path = Path(self.translate_path(self.path))
            if path.is_dir():
                path = path / "index.html"
            if not m and path.suffix in TEXT and path.is_file() and "gzip" in self.headers.get("Accept-Encoding", ""):
                # text compressed on the fly, as static hosts do (GitHub Pages, Cloudflare)
                key = (str(path), path.stat().st_mtime_ns)
                if key not in gz_cache:
                    gz_cache[key] = gzip.compress(path.read_bytes(), compresslevel=6, mtime=0)
                body = gz_cache[key]
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", self.guess_type(str(path)))
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                import io

                return io.BytesIO(body)
            if not m or not path.is_file():
                return super().send_head()
            size = path.stat().st_size
            start, end = int(m[1]), min(int(m[2]) if m[2] else size - 1, size - 1)
            if start > end:
                self.send_error(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                return None
            f = open(path, "rb")  # noqa: SIM115 (closed by copyfile's caller)
            f.seek(start)
            self.send_response(HTTPStatus.PARTIAL_CONTENT)
            self.send_header("Content-Type", self.guess_type(str(path)))
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Content-Length", str(end - start + 1))
            self.send_header("Accept-Ranges", "bytes")
            self.end_headers()
            self._left = end - start + 1
            return f

        def copyfile(self, source, outputfile):
            left = getattr(self, "_left", None)
            self._left = None
            write = (lambda d: paced_write(outputfile, d)) if slow else outputfile.write
            while left is None or left > 0:
                chunk = source.read(1 << 16 if left is None else min(left, 1 << 16))
                if not chunk:
                    break
                write(chunk)
                if left is not None:
                    left -= len(chunk)

    handler = functools.partial(Handler, directory=str(out))

    class Server(ThreadingHTTPServer):
        request_queue_size = 128  # tiles come in bursts: with Python's 5, Chrome's connections were reset (live.Server)

    server = Server(("127.0.0.1", port), handler)
    how = f" as on a slow connection and computer ({slow['rtt_ms']} ms ping, {slow['down_bps'] / 1e6:g} MB/s, " \
          f"engine {slow['cpu']:g}x slower)" if slow else ""
    print(f"Static web version at http://127.0.0.1:{port}/{how}  (Ctrl-C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
