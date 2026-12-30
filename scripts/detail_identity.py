"""The trip detail's panel on the published site beside the local server's (ticket #75): the same journeys, the same walks.

    uv run idf-transit web --exact --out outputs/web-exact   # unrounded: the published export rounds
    uv run python scripts/detail_identity.py [--site outputs/web-exact] [--n 40] [--seed 75] [--low] [--timed] [--record]

``n`` pairs (an origin, a place) over the networks: today's, 2031's and today's without steps, by day and at 01:00, a mode left
out, places with no journey, trips on foot past the 30 minutes of the walks around transit, an origin that isn't linked to the
streets, and the fixed pair of the About page's example. Each is asked to the server's own handlers (live.api_detail,
api_walks) and to the site's own worker (scripts/detail_identity.mjs, Node), as the page asks it: every departure's journey,
then the walks of each different one. The browser's stops and patterns are the networks' common ones (web_master.py): put back
in the network's own numbers, everything else has to be the same, but for the places, given to a millionth of a degree (11 cm).
``--low``: the worker as on a small device. ``--timed``: departures timed to the timetable, the timed rider's trips. Needs an ``--exact`` export and Node."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = (48.83874, 2.31389, 48.87945, 2.38190)  # rue du Cotentin to rue Botzaris: 13 different journeys in the hour at 08:00
UNLINKED = (48.0, 2.0)
KINDS = [("current", "08:00", []), ("gpe2031", "08:00", []), ("current-stepfree", "08:00", []), ("current", "01:00", []),
         ("gpe2031", "08:00", ["metro"]), ("current", "08:00", ["bus"]), ("gpe2031", "01:00", []), ("current", "08:00", [])]
DEGREES = 1.0e-6


def pairs(engine, n: int, seed: int) -> list[dict]:
    """The pairs asked. The places: a third anywhere, the others within what the map reaches, one in six on foot when the
    origin has some (past 30 minutes: ``on foot``)."""
    from idf_transit.census import cell_at, load_grid

    rng = np.random.default_rng(seed)
    pop = load_grid()["pop"].to_numpy(float)
    lat, lon = engine.bundle("current").centres()
    out = [{"scenario": "current", "dep": "08:00", "off": [], "lat": EXAMPLE[0], "lon": EXAMPLE[1], "cell": cell_at(*EXAMPLE[2:])},
           {"scenario": "current", "dep": "08:00", "off": [], "lat": UNLINKED[0], "lon": UNLINKED[1], "cell": cell_at(*EXAMPLE[2:])}]
    for i in range(n - len(out)):
        scenario, dep, off = KINDS[i % len(KINDS)]
        o = int(rng.choice(len(pop), p=pop / pop.sum()))
        at = round(float(lat[o]) + rng.uniform(-8e-4, 8e-4), 6), round(float(lon[o]) + rng.uniform(-1.2e-3, 1.2e-3), 6)
        tags: list = []
        m, _, _ = engine.minutes(scenario, *at, dep, tuple(off), tags)
        walked = np.flatnonzero((m >= 31) & (m < 120) & (tags[0] == 0))
        walked = walked[np.argsort(m[walked])]
        reached = np.flatnonzero(m < 255)
        if i % 6 == 0 and len(walked):
            walks = [c for c in rng.permutation(walked)[:40] if engine.route(scenario, *at, dep, int(c), tuple(off))["walk_only"]]
            cell = int(walks[0]) if walks else int(rng.choice(reached))
        else:
            cell = int(rng.integers(len(pop))) if i % 3 == 0 or not len(reached) else int(rng.choice(reached))
        out.append({"scenario": scenario, "dep": dep, "off": off, "lat": at[0], "lon": at[1], "cell": cell})
    return sorted(out, key=lambda q: q["scenario"])  # one network at a time


def ask(handler, engine, **q) -> dict:
    return json.loads(handler(SimpleNamespace(engine=engine), parse_qs(urlencode(q)))[0])


def differences(a, b, at: str = "") -> list[str]:
    """Where two answers differ: numbers of a place to ``DEGREES``, everything else exactly."""
    if isinstance(a, dict) and isinstance(b, dict):
        return [x for k in sorted(a.keys() | b.keys()) for x in
                ([f"{at}.{k}: only on one side"] if (k in a) != (k in b) else differences(a[k], b[k], f"{at}.{k}"))]
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return [f"{at}: {len(a)} and {len(b)}"]
        return [x for i, (x1, x2) in enumerate(zip(a, b)) for x in differences(x1, x2, f"{at}[{i}]")]
    if isinstance(a, float) and isinstance(b, float):
        return [] if abs(a - b) <= DEGREES else [f"{at}: {a} and {b}"]
    return [] if a == b and type(a) is type(b) else [f"{at}: {a!r} and {b!r}"]


def compare(engine, q: dict, got: dict, own: dict[str, dict[int, int]], timed: bool = False) -> tuple[list[str], dict]:
    """A pair's answers on both sides: the differences, and what was compared."""
    from idf_transit import live

    where = {"lat": f"{q['lat']:.6f}", "lon": f"{q['lon']:.6f}", "cell": q["cell"], "scenario": q["scenario"]}
    want = ask(live.api_detail, engine, **where, dep=q["dep"], off=",".join(q["off"]), timed=int(timed))
    for r in got["routes"]:
        for leg in r["legs"]:
            leg["pattern"] = own["patterns"][leg["pattern"]]
            leg["from_stop"], leg["to_stop"] = own["stops"][leg["from_stop"]], own["stops"][leg["to_stop"]]
    out = differences(want, got["routes"], "detail")
    shown = [r for r in got["routes"] if r.get("map")]
    if shown and (shown[0]["minutes"] if "map_minutes" not in shown[0] else shown[0]["map_minutes"]) != (None if got["minute"] == 255 else got["minute"]):
        out.append(f"the map gives {got['minute']} min, the panel {shown[0]}")
    kinds = {"direct": 0, "access": 0, "egress": 0, "through an entrance": 0, "station links": 0}
    for w in got["walks"]:
        stops = ",".join(f"{own['stops'][a]}-{own['stops'][b]}" for a, b in w["stops"])
        server = ask(live.api_walks, engine, **where, stops=stops)
        for s in server["stops"]:  # a stop's id is only used with its station's page: the browser has it there alone
            for end in ("board", "alight"):
                if s[f"{end}_page"] is None:
                    s[f"{end}_id"] = None
                else:
                    kinds["station links"] += 1
        out += differences(server, w["answer"], f"walks {stops}")
        for k in ("direct", "access", "egress"):
            kinds[k] += k in server
        kinds["through an entrance"] += sum(server.get(k, {}).get("entrance", -1) >= 0 for k in ("access", "egress"))
    return out, {**kinds, "departures": len(want), "journeys": len(got["walks"]),
                 "on foot past 30 min": sum(r["walk_only"] and r["minutes"] >= 30 for r in want if r["minutes"] is not None),
                 "departures that don't arrive": sum(r["minutes"] is None for r in want),
                 "timetable links": sum(leg["timetable"] is not None for r in want for leg in r["legs"])}


def main() -> None:
    from idf_transit import live, results, static_site

    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--site", type=Path, default=ROOT / "outputs" / "web-exact")
    p.add_argument("--n", type=int, default=40)
    p.add_argument("--seed", type=int, default=75)
    p.add_argument("--low", action="store_true")
    p.add_argument("--timed", action="store_true")
    p.add_argument("--record", action="store_true")
    a = p.parse_args()
    engine = live.LiveEngine()
    for sc in dict.fromkeys(k[0] for k in KINDS):
        engine.bundle(sc)._gpu = False
    qs = pairs(engine, a.n, a.seed)
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "pairs.json").write_text(json.dumps(qs))
        subprocess.run(["node", str(ROOT / "scripts" / "detail_identity.mjs"), str(a.site), f"{d}/pairs.json", f"{d}/out.json"], check=True,
                       env={**os.environ, **({"LOW": "1"} if a.low else {}), **({"TIMED": "1"} if a.timed else {})}, stdout=subprocess.DEVNULL)
        got = json.loads((Path(d) / "out.json").read_text())
    own = {sc: {k: {int(c): i for i, c in enumerate(v)} for k, v in static_site.own_maps(a.site, sc).items()} for sc in {q["scenario"] for q in qs}}
    wrong, seen, rows = 0, {}, []
    for q, g in zip(qs, got):
        diff, what = compare(engine, q, g, own[q["scenario"]], a.timed)
        for k, v in what.items():
            seen[k] = seen.get(k, 0) + v
        wrong += bool(diff)
        rows.append({**q, "minute": g["minute"], "journeys": what["journeys"], "differences": len(diff), "click_ms": round(g["click_ms"]),
                     "panel_ms": round(g["detail_ms"]), "panel_kb": round(g["detail_kb"]),
                     "walks_ms": [round(w["ms"]) for w in g["walks"]], "walks_kb": round(sum(w["kb"] for w in g["walks"]))})
        print(q["scenario"], q["dep"], q["off"], q["lat"], q["lon"], q["cell"], "min", g["minute"], "journeys", what["journeys"],
              f"click {g['click_ms']:.0f} ms, panel {g['detail_ms']:.0f} ({g['detail_kb']:.0f} kB), again {g['again_ms']:.0f}, walks",
              [f"{w['ms']:.0f} ms {w['kb']:.0f} kB" for w in g["walks"]][:4], "OK" if not diff else diff[:4], flush=True)
    head = {"pairs": len(qs), "pairs that differ": wrong, **seen}
    print(json.dumps(head))
    if a.record:
        results.record("web/detail" + ("_low" if a.low else ""), head, {"pairs": rows})
    sys.exit(bool(wrong))


if __name__ == "__main__":
    main()
