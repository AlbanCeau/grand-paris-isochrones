"""The small networks of ``parity`` in the browser's engine (ticket #83): exported as the site is (static_site, unrounded),
asked in Node by the program the site's own check uses (scripts/web_identity.mjs), set beside stock R5's stored minutes.

    uv run python -m idf_transit.parity_web [case folder...]    # default: the short set. Needs Node; builds the wasm

Plain and coloured by line (``travelTimesTagged``). The browser gives one percentile: a request's first. On the cases of trips
entirely on foot (``parity.on_foot``, ticket #88), the walks all the way too (engine.js ``walks``): the lower of R5's two answers.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

from .config import ROOT, UNREACHED, r5_board_wait
from .parity import CASES, Network, _r5_model, departure
from .raster import MAX_MINUTES

MOST_DEGREES = 2  # a case spans under one


def export(folder: Path, site: Path, scratch: Path) -> tuple[list[dict], list[np.ndarray]]:
    """Every request of a case as a network of the site ``site``: the queries, and R5's minutes for each (a byte, 255: not
    reached)."""
    import brotli

    from . import bundle, census, netbuild, static_site

    queries, want, where = [], [], {}
    one = np.zeros(1, np.int32)
    with (mock.patch.object(bundle, "path_for", lambda i: where[i]), mock.patch.object(static_site, "map_delays", lambda: False),
          mock.patch.object(static_site, "_brotli", lambda data: brotli.compress(data, quality=1)),
          mock.patch.object(static_site, "_prefetch", lambda datas: None),
          mock.patch.object(static_site, "master_planner", lambda m: dict.fromkeys(("offsets", "targets", "secs", "rules"), one)),
          mock.patch.object(census, "grid_index", lambda: (None, None, 0, 0))):
        net, r5 = Network(folder), np.load(folder / "r5.npz")
        # the export cuts the whole rectangle into blocks, an array each: a stop left on another continent makes millions
        lat, lon = (net.st[k].astype(np.int64) for k in ("fixed_lats", "fixed_lons"))
        if max(np.ptp(lat), np.ptp(lon)) > MOST_DEGREES * 1e7:
            raise ValueError(f"{folder.name} spans {np.ptp(lat) / 1e7:.1f} by {np.ptp(lon) / 1e7:.1f} degrees: not exported")
        for k, r in enumerate(net.requests):
            name = f"{folder.name}-{k}"
            where[name] = scratch / name
            net.bundle(r, where[name])
            netbuild.write_lines(net.tt, where[name])
            with mock.patch.object(static_site, "MASTER", f"master-{name}"):
                static_site.export_master([name], site)
            when = departure(r)
            for j, o in enumerate(r.origins):
                queries.append(dict(scenario=name, lat=float(net.points[o, 0]), lon=float(net.points[o, 1]), day=f"{when:%Y%m%d}",
                                    secs=when.hour * 3600 + when.minute * 60 + when.second, off=[], cells=[]))
                m = r5[f"r{k}_o{j}_minutes"][0]
                # the map's byte says 120 at most (answer.rs, minute_byte): R5 lets a walk asked at 120 minutes end a little after
                want.append(np.where(m == UNREACHED, 255, np.minimum(m, MAX_MINUTES)).astype(np.uint8))
                queries[-1]["walks"] = False
                if folder.name.startswith("on-foot-") and k % 2 == 0:  # the next request: the same origins on foot alone
                    foot = r5[f"r{k + 1}_o{j}_minutes"][0]
                    queries.append({**queries[-1], "walks": True})
                    want.append(np.where(foot < MAX_MINUTES, np.minimum(foot, want[-1]), want[-1]).astype(np.uint8))
        (site / "data").mkdir()
        (site / "data" / "places-lat-lon.bin.brotli").write_bytes(brotli.compress(np.asarray(net.points, "<f8").T.tobytes(), quality=1))
        (site / "data" / "weights.bin.brotli").write_bytes(brotli.compress(np.ones((2, 304_239), "<f8").tobytes(), quality=1))
    return queries, want


def check(folder: Path) -> list[str]:
    """What differs from R5 in the browser's engine on a case, one line each (empty: identical). A site per case: the program
    keeps a street block by its number alone, a real site having one street network."""
    from . import static_site

    out = []
    with _r5_model(), r5_board_wait(), tempfile.TemporaryDirectory() as tmp:
        site, scratch = Path(tmp) / "site", Path(tmp) / "bundles"
        site.mkdir()
        queries, want = export(folder, site, scratch)
        static_site._engine(site)
        files = SimpleNamespace(**{k: Path(tmp) / k for k in ("queries", "minutes", "routes", "tagged")})
        files.queries.write_text(json.dumps(queries))
        subprocess.run(["node", ROOT / "scripts" / "web_identity.mjs", site, files.queries, files.minutes, files.routes, files.tagged],
                       check=True, stderr=subprocess.DEVNULL, timeout=120)
        plain, tagged = (np.fromfile(f, np.uint8) for f in (files.minutes, files.tagged))
    at = 0
    for q, w in zip(queries, want):
        n = len(w)
        for kind, m in (("plain", plain[at:at + n]), ("coloured by line", tagged[3 * at:3 * at + n])):  # then two bytes of tags each
            if len(m) != n or (m != w).any():
                bad = np.flatnonzero(m != w) if len(m) == n else []
                first = f", first at {bad[0]}: {m[bad[0]]}, R5 {w[bad[0]]}" if len(bad) else ""
                out.append(f"browser, {q['scenario']} from {q['lat']:.6f},{q['lon']:.6f}{', walks all the way' * q['walks']}, {kind}: {len(bad)} of {n} differ{first}")
        at += n
    return out


def main() -> int:
    import sys
    import time

    t = time.perf_counter()
    folders = [Path(a) for a in sys.argv[1:]] or sorted(p.parent for p in CASES.glob("*/r5.npz"))
    d = [x for f in folders for x in check(f)]
    print(f"{len(folders)} cases in the browser's engine: {len(d) or 'no'} differences, {time.perf_counter() - t:.0f} s", *d[:20], sep="\n  ")
    return int(bool(d))


if __name__ == "__main__":
    raise SystemExit(main())
