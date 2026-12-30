"""Station heights measured in IGN's LiDAR HD, checked by the user one station at a time (ticket #58). Local only: the
station pages the local server serves carry a button that measures the station (lidar_station.py) and opens its 3D
view in a window, where the user validates or rejects the measures. Only for stations with a platform in the open air.

A validated station is tagged « mesurée » and its page shows the measured differences. Every other one is
« estimée », rejected ones included. The model's own heights don't change (they follow NOTES.md first).

    GET  /stations/_3d/<slug>.json     {"state": none | queued | running | ready | error, "stage", "share", "table", ...}
    GET  /stations/_3d/<slug>/vue      the 3D view
    POST /stations/_3d/<slug>/mesurer  measure it (one station at a time, the others wait)
    POST /stations/_3d/<slug>          {"verdict": "oui" | "non" | "", "note": "..."}
    POST /stations/_3d/<slug>/quai     {"platform": id, "x", "y", "z"}: "the platform's height is here" (Lambert-93,
                                       NGF), or {"remove": [x, y]}: the mark nearest that point, within 5 m. Answers
                                       as the .json, figures updated (nothing measured again).

    POST /stations/_3d/<slug>/temps    {"entrance", "platform", "way": "in" | "out", "on": true | false}: the
                                       stored access time that way takes its vertical part from the measure (or no
                                       longer). Only from measures the user validated.

The access times so updated (corrections/lidar_access.csv) enter the model with the next corrected feed
(corrections.lidar_pathways): the walk stays the model's, the vertical part is 4 s per metre that the measured way
climbs and descends, or the direct difference where the way isn't known.

A mark (results/lidar/platform_marks.csv) is a platform height the user gave in the 3D view, on the right click: the
platform keeps its place and its slope (lidar_station.heighten).

Verdicts: results/lidar/review.csv. A judged station's measures are kept in results/lidar/<slug>.json, as they were
when judged: a later measure doesn't change them until the user judges again.
"""
from __future__ import annotations

import csv
import datetime as dt
import html
import json
import logging
import os
import subprocess
import sys
import threading
from collections import deque
from pathlib import Path

from .config import ROOT
from .corrections import LIDAR_ACCESS, LIDAR_FIELDS
from .lidar_station import (DIRECTION, MARK_FIELDS, MARKS, OUT, UNDERPASS, VERSION, heighten, marks, open_platforms, view_parts,
                            way_label)

log = logging.getLogger(__name__)
KEPT = ROOT / "results" / "lidar"
REVIEW = KEPT / "review.csv"
FIELDS = ["slug", "station", "verdict", "note", "reviewed_at", "flown", "tiles", "version"]
PREFIX = "stations/_3d/"


# --------------------------------------------------------------------------- #
# Verdicts and tags
# --------------------------------------------------------------------------- #
def verdicts() -> dict[str, dict]:
    if not REVIEW.exists():
        return {}
    with REVIEW.open(newline="", encoding="utf-8") as f:
        return {r["slug"]: r for r in csv.DictReader(f)}


def kept(slug: str) -> dict | None:
    """A judged station's measures."""
    f = KEPT / f"{slug}.json"
    return json.loads(f.read_text()) if f.exists() else None


def measured() -> set[str]:
    """The stations whose measures the user validated."""
    return {k for k, r in verdicts().items() if r["verdict"] == "oui" and (KEPT / f"{k}.json").exists()}


def tag(is_measured: bool) -> str:
    if is_measured:
        return ('<span class="ht me" title="Hauteurs lues dans le LiDAR HD de l\'IGN et vérifiées une par une en 3D">'
                "mesurée</span>")
    return '<span class="ht es" title="Hauteurs estimées ou tirées de documents, pas mesurées sur place">estimée</span>'


def raw(slug: str) -> dict | None:
    """The station's latest measures as measured, from the cache. None: never measured, or by an older version."""
    f = OUT / f"{slug}.json"
    if not f.exists() or not (OUT / f"{slug}.html").exists():
        return None
    m = json.loads(f.read_text())
    return m if m["stamp"].get("version") == VERSION else None


def current(slug: str) -> dict | None:
    """The station's latest measures with the heights the user gave."""
    m = raw(slug)
    return heighten(m, marks(slug)) if m else None


def _same(a: dict | None, b: dict | None) -> bool:
    """The same figures (a verdict holds for the figures it saw)."""
    def figures(m: dict) -> str:
        return json.dumps({k: v for k, v in m["tables"].items() if k not in ("tracks", "directions", "platform_ways")},
                          sort_keys=True)

    return bool(a and b) and figures(a) == figures(b)


def judge(slug: str, body: bytes, d: dict) -> bool:
    """Record a verdict (an empty one with no remark: removed), and keep the measures it is about."""
    s = d["by_slug"].get(slug)
    try:
        q = json.loads(body or b"{}")
        v, note = q.get("verdict") or "", (q.get("note") or "").strip()
    except (ValueError, AttributeError):
        return False
    m = current(slug) or kept(slug)
    if s is None or v not in ("", "oui", "non") or m is None or (v == "oui" and not m["tables"]["platforms"]):
        return False
    rows = verdicts()
    if not v and not note:
        rows.pop(slug, None)
    else:
        rows[slug] = {"slug": slug, "station": s["name"], "verdict": v, "note": note,
                      "reviewed_at": dt.datetime.now().isoformat(timespec="seconds"), "flown": " ".join(m["stamp"]["flown"]),
                      "tiles": " ".join(t["tile"] for t in m["stamp"]["tiles"]), "version": m["stamp"]["version"]}
    KEPT.mkdir(parents=True, exist_ok=True)
    if v:
        (KEPT / f"{slug}.json").write_text(json.dumps(m, indent=1, ensure_ascii=False) + "\n")
    tmp = REVIEW.with_suffix(".tmp")
    with tmp.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, FIELDS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows[k] for k in sorted(rows))
    tmp.replace(REVIEW)
    return True


def mark(slug: str, body: bytes) -> bool:
    """Give a platform's height, or take a given height back. False: no such platform in the measures, or the point
    isn't in the station's measured box."""
    m = raw(slug)
    if m is None:
        return False
    try:
        q = json.loads(body or b"{}")
        x0, y0, x1, y1 = m["stamp"]["box_lambert93"]
        rows = marks()
        if "remove" in q:
            x, y = (float(v) for v in q["remove"])
            own = [r for r in rows if r["slug"] == slug and r["kind"] != DIRECTION]
            hit = min(own, key=lambda r: (r["x"] - x) ** 2 + (r["y"] - y) ** 2, default=None)
            if hit is None or (hit["x"] - x) ** 2 + (hit["y"] - y) ** 2 > 25:
                return False
            rows.remove(hit)
        else:
            x, y, z, pid = float(q["x"]), float(q["y"]), float(q["z"]), q.get("platform") or ""
            under, way = q.get("kind") == UNDERPASS, q.get("kind") == DIRECTION
            if not (x0 <= x <= x1 and y0 <= y <= y1) or not -100 < z < 1000 or \
                    (not under and pid not in {p["platform"] for p in m["tables"]["platforms"]}):
                return False
            if way:  # the trains a platform serves: one answer a platform ("guess": back to the guess)
                keys = {o["key"] for o in m["tables"].get("directions", [])}
                value = [v for v in str(q.get("value", "")).split(";") if v]
                rows = [r for r in rows if not (r["slug"] == slug and r["platform"] == pid and r["kind"] == DIRECTION)]
                if value == ["guess"]:
                    return _write_marks(rows)
                if not set(value) <= keys:
                    return False
                rows.append({"slug": slug, "platform": pid, "x": round(x, 2), "y": round(y, 2), "z": round(z, 2),
                             "marked_at": dt.datetime.now().isoformat(timespec="seconds"), "kind": DIRECTION,
                             "value": ";".join(value)})
                return _write_marks(rows)
            if not under:  # one height a platform
                rows = [r for r in rows if not (r["slug"] == slug and r["platform"] == pid and r["kind"] == "")]
            rows.append({"slug": slug, "platform": "" if under else pid, "x": round(x, 2), "y": round(y, 2), "z": round(z, 2),
                         "marked_at": dt.datetime.now().isoformat(timespec="seconds"), "kind": UNDERPASS if under else ""})
    except (ValueError, TypeError, KeyError, AttributeError):
        return False
    return _write_marks(rows)


def _write_marks(rows: list[dict]) -> bool:
    MARKS.parent.mkdir(parents=True, exist_ok=True)
    tmp = MARKS.with_suffix(".tmp")
    with tmp.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, MARK_FIELDS, lineterminator="\n")
        w.writeheader()
        w.writerows({k: r.get(k, "") for k in MARK_FIELDS} for r in sorted(rows, key=lambda r: (r["slug"], r["marked_at"])))
    tmp.replace(MARKS)
    return True


def applied() -> list[dict]:
    if not LIDAR_ACCESS.exists():
        return []
    with LIDAR_ACCESS.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def climb_m(r: dict) -> float:
    """The metres an access climbs and descends: along its way where the laser sees it all, or down to an underpass the
    user marked and up again, else the difference."""
    return r["up_m"] + r["down_m"] if r["how"] in ("path", "underpass") else abs(r["net_m"])


def can_apply(slug: str) -> bool:
    """Times come only from validated measures, the ones kept in results/lidar/."""
    v, k = verdicts().get(slug), kept(slug)
    return bool(v and v["verdict"] == "oui" and _same(k, current(slug)) and all("stops" in p for p in k["tables"]["platforms"]))


def apply(slug: str, body: bytes) -> bool:
    """Take (or give back) an access time's vertical part from the validated measure, one way, for every stop point
    the platform serves."""
    if not can_apply(slug):
        return False
    try:
        q = json.loads(body or b"{}")
        way, on = q["way"], bool(q["on"])
    except (ValueError, KeyError, TypeError):
        return False
    m = kept(slug)
    p = next((p for p in m["tables"]["platforms"] if p["platform"] == q.get("platform")), None)
    r = next((r for r in m["tables"]["access"] if r["entrance"] == q.get("entrance") and p and r["platform"] == p["platform"]
              and r["label"] == p["label"]), None)
    if way not in ("in", "out") or p is None or r is None:
        return False
    rows = [x for x in applied() if not (x["entrance_id"] == r["entrance"] and x["stop_id"] in p["stops"] and x["way"] == way)]
    if on:
        sign = 1 if way == "in" else -1
        up, down = (r["up_m"], r["down_m"]) if way == "in" else (r["down_m"], r["up_m"])
        for sid in p["stops"]:
            rows.append({"entrance_id": r["entrance"], "stop_id": sid, "way": way, "vertical_m": f"{climb_m(r):.2f}",
                         "up_m": "" if up is None else f"{up:.2f}", "down_m": "" if down is None else f"{down:.2f}",
                         "net_m": f"{sign * r['net_m']:.2f}", "how": r["how"], "station": slug, "platform": p["label"],
                         "flown": " ".join(m["stamp"]["flown"]), "measured_at": m["stamp"]["time"],
                         "applied_at": dt.datetime.now().isoformat(timespec="seconds")})
    LIDAR_ACCESS.parent.mkdir(parents=True, exist_ok=True)
    tmp = LIDAR_ACCESS.with_suffix(".tmp")
    with tmp.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, LIDAR_FIELDS, lineterminator="\n")
        w.writeheader()
        w.writerows(sorted(rows, key=lambda x: (x["station"], x["entrance_id"], x["stop_id"], x["way"])))
    tmp.replace(LIDAR_ACCESS)
    return True


# --------------------------------------------------------------------------- #
# Measuring, one station at a time, each in a process of its own
# --------------------------------------------------------------------------- #
_lock = threading.Lock()
_queue: deque[str] = deque()
_jobs: dict[str, dict] = {}  # slug -> {"state", "stage", "share"}
_worker: threading.Thread | None = None


def start(slug: str) -> None:
    global _worker
    with _lock:
        if _jobs.get(slug, {}).get("state") in ("queued", "running"):
            return
        _jobs[slug] = {"state": "queued", "stage": "en attente", "share": None}
        _queue.append(slug)
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_work, daemon=True)
            _worker.start()


def _work() -> None:
    global _worker
    while True:
        with _lock:
            if not _queue:
                _worker = None
                return
            slug = _queue.popleft()
            _jobs[slug] = {"state": "running", "stage": "démarrage", "share": None}
        try:
            _measure(slug)
        except Exception as e:  # noqa: BLE001 - told to the page, the next station goes on
            log.exception("LiDAR HD, %s", slug)
            _jobs[slug] = {"state": "error", "stage": str(e), "share": None}


def _command(slug: str) -> list[str]:
    return [sys.executable, "-P", "-W", "ignore", "-m", "idf_transit.lidar_station", slug, "--progress"]


def _measure(slug: str) -> None:
    # No cwd and close_fds=False: Python then starts it with posix_spawn, not fork. In a process that has used PROJ,
    # as the live server has, a forked child crashes on macOS before it starts (PROJ closes its database in it).
    # Python's own files don't leak: they are opened non-inheritable.
    p = subprocess.Popen(_command(slug), close_fds=False, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    err: deque[str] = deque(maxlen=20)
    drain = threading.Thread(target=lambda: err.extend(p.stderr), daemon=True)
    drain.start()
    for x in p.stdout:
        try:
            _jobs[slug] = {"state": "running", **json.loads(x)}
        except ValueError:
            continue
    code = p.wait()
    drain.join(5)
    if code == 0 and current(slug):
        _jobs.pop(slug, None)
        return
    last = next((x.strip() for x in reversed(err) if x.strip()), f"arrêt sans message, code {code}")
    log.warning("LiDAR HD, %s: %s", slug, "".join(err))
    _jobs[slug] = {"state": "error", "stage": last[:300], "share": None}


def status(slug: str) -> dict:
    j, v = _jobs.get(slug), verdicts().get(slug)
    out = {"verdict": {"verdict": v["verdict"], "note": v["note"], "at": v["reviewed_at"]} if v else None}
    if j:
        return {**out, **j}
    m = current(slug)
    if m is None:
        return {**out, "state": "none"}
    stale = bool(v and not _same(kept(slug), m))  # measured again, or a height given, since the verdict
    ok = can_apply(slug)
    return {**out, "state": "ready", "table": table(m, True, ok), "facts": facts(m), "can": bool(m["tables"]["platforms"]),
            "stale": stale, "apply": ok, "view": view_parts(m)}


# --------------------------------------------------------------------------- #
# The table: entrances by platforms, both ways
# --------------------------------------------------------------------------- #
def _num(v: float, sign: bool = False) -> str:
    t = f"{abs(v):.1f}".replace(".", ",")
    return ("" if t == "0,0" or not sign else "+" if v > 0 else "−") + t


def _span(z: list[float]) -> str:
    a, b = _num(min(z)), _num(max(z))
    return f"{a} m" if a == b else f"{a} à {b} m"


def _mmss(s: int) -> str:
    return f"{s // 60}:{s % 60:02d}"


def _model_times() -> dict[tuple[str, str], dict]:
    """(entrance, stop point) -> the model's stored times ("in", "out", and "v", their vertical part)."""
    from .station_access import data

    d = data() or {"stations": []}
    return {(e["id"], sid): t for s in d["stations"] for e in s["entrances"] for sid, t in e["to"].items()}


def _cell(r: dict | None, out: bool, p: dict | None = None, times: dict | None = None, done: dict | None = None,
          live: bool = False) -> str:
    """One entrance and one platform, going in, or out: the difference in height, what the way climbs and descends
    where the laser sees it all, and the access time: the stored one, the one the measure gives, and (live) the button
    that updates it."""
    from .depth import vertical_s

    if r is None:
        return '<td class="dim">—</td>'
    net = -r["net_m"] if out else r["net_m"]
    attr, way = "", ""
    if r["how"] == "underpass":  # down to its floor, then up: entering from the entrance, leaving from the platform
        first, then = (r["up_m"], r["down_m"]) if out else (r["down_m"], r["up_m"])
        attr = f' title="Par le passage souterrain marqué, son sol à {_num(r["under_z"])} m"'
        way = f"<br><small><b>↓ {_num(first)} ↑ {_num(then)}, par le passage</b></small>"
    elif r["how"] != "path":
        why = ("un souterrain ou un escalier que le laser ne voit pas" if r["how"] == "unseen" else
               "pas de chemin continu dans OpenStreetMap")
        attr = f' title="Différence directe : {why}"'
    else:
        up, down = (r["down_m"], r["up_m"]) if out else (r["up_m"], r["down_m"])
        way = f'<br><small>↑ {_num(up)} ↓ {_num(down)}</small>' if up >= 0.05 or down >= 0.05 else "<br><small>de plain-pied</small>"
    key = "out" if out else "in"
    attr += f' data-k="{html.escape(r["entrance"] + "|" + r["platform"] + "|" + key, quote=True)}"'
    t = next((times[(r["entrance"], sid)] for sid in (p or {}).get("stops", []) if (r["entrance"], sid) in (times or {})), None)
    if t is None or t.get(key) is None:
        return f"<td{attr}>{_num(net, True)} m{way}</td>"
    new = t[key] - t["v"] + vertical_s(climb_m(r))
    on = bool(done) and any((r["entrance"], sid, key) in done and done[(r["entrance"], sid, key)] == p["label"] for sid in p["stops"])
    time = (f'<br><small class="l3-tm{" on" if on else ""}" title="Temps de l\'accès au quai dans le modèle, puis avec la '
            f'hauteur mesurée (4 secondes par mètre)">{_mmss(t[key])} → {_mmss(new)}{" ✓" if on else ""}</small>')
    if live:
        time += (f'<br><button type="button" class="l3-ap" data-e="{html.escape(r["entrance"], quote=True)}" '
                 f'data-p="{html.escape(p["platform"], quote=True)}" data-w="{key}" aria-pressed="{str(on).lower()}">'
                 f'{"temps mis à jour" if on else "mettre à jour"}</button>')
    return f"<td{attr}>{_num(net, True)} m{way}{time}</td>"


def table(m: dict, live: bool = False, editable: bool = False) -> str:
    """The measured differences in height between each entrance and each platform, entering and leaving, and the
    access times. live: the window's (a cell shows its way in the 3D view). editable: with the buttons that update the
    stored times (validated measures only)."""
    e = html.escape
    t = m["tables"]
    plats = t["platforms"]
    if not plats:
        return ("<p>Aucun quai mesuré : le laser n'en voit pas la surface (un toit, ou une station construite après le vol).</p>")
    by = {(r["entrance"], r["platform"], r["label"]): r for r in t["access"]}
    times = _model_times()
    done = {(x["entrance_id"], x["stop_id"], x["way"]): x["platform"] for x in applied() if x["station"] == m["stamp"]["slug"]}
    out = ['<div class="tw"><table class="mx lh"><tr><th rowspan="2">Accès</th>']
    out += [f'<th colspan="2">{e(p["label"])}<br><small>{_span(p["z_range"])}'
            f'{", sous un toit, d’après les rails" if p["how"] == "rails" else ", hauteur donnée à la main" if p["how"] == "marked" else ""}'
            + (f"<br>{e(w)}" if (w := way_label(t, p["platform"])) else "")
            + "</small></th>" for p in plats]
    out.append("</tr><tr>" + "<th>entrer</th><th>sortir</th>" * len(plats) + "</tr>")
    for x in t["entrances"]:
        name = "à l'emplacement du quai" if x["kind"] == "platform" else e(x["name"])
        z = f'<br><small>{_num(x["z"])} m</small>' if x["z"] is not None else "<br><small>non vu</small>"
        row = [f'<td><span class="n">{x["n"]}</span>{name}{z}</td>']
        for p in plats:
            r = by.get((x["entrance"], p["platform"], p["label"]))
            pair = _cell(r, False, p, times, done, editable) + _cell(r, True, p, times, done, editable)
            if live and r and r["how"] == "path":
                pair = pair.replace("<td", f'<td class="l3-go" data-n="{x["n"]}" data-to="{e(p["label"], quote=True)}"')
            row.append(pair)
        out.append("<tr>" + "".join(row) + "</tr>")
    out.append("</table></div>")
    return "".join(out)


def _date(iso: str) -> str:
    return dt.date.fromisoformat(iso).strftime("%d/%m/%Y")


def facts(m: dict) -> str:
    q = " et ".join(_date(x) for x in m["stamp"]["flown"])
    bad = m["tables"]["not_measured"]
    return (f"Vol du {q}." + (f" {len(bad)} quai{'s' if len(bad) > 1 else ''} non mesuré{'s' if len(bad) > 1 else ''} : "
                              + ", ".join(dict.fromkeys(b["why"] for b in bad)) + "." if bad else ""))


def section(slug: str) -> str:
    """A validated station's page: the measured differences."""
    if slug not in measured():
        return ""
    m = kept(slug)
    return ('<h2>Dénivelés mesurés</h2>' + table(m)
            + '<p class="note">La différence de hauteur entre l\'accès et le quai, en entrant puis en sortant. Dessous, ce '
            "que le chemin monte (↑) et descend (↓), quand il est connu et que le laser le voit, puis le temps de l'accès "
            "au quai dans le modèle et celui que donne la hauteur mesurée, à 4 secondes par mètre (✓ : le temps est mis "
            "à jour, il entre dans le modèle avec la prochaine version des données corrigées). Sous le nom de chaque quai "
            "et de chaque accès, son altitude. " + facts(m) + " Mesuré dans les nuages de points LiDAR HD de l'IGN, à "
            "10 cm près environ, le long des chemins d'OpenStreetMap, et vérifié en 3D. Les temps de cette page suivent "
            "encore les hauteurs du tableau des quais.</p>")


# --------------------------------------------------------------------------- #
# On the page
# --------------------------------------------------------------------------- #
BUTTON = """<section class="l3" id="l3" data-slug="__SLUG__"><button type="button">Mesurer et voir en 3D</button>
<span class="l3-st"></span></section>
<dialog class="l3-d" id="l3d" aria-label="__NAME__ en 3D"><header><b>__NAME__</b> <span class="l3-f"></span>
<button type="button" data-v="oui">Valider</button><button type="button" data-v="non">Rejeter</button>
<input type="text" placeholder="Remarque" aria-label="Remarque"><span class="l3-s" role="status"></span>
<button type="button" class="l3-re" title="Télécharger et mesurer à nouveau">Refaire</button>
<button type="button" class="l3-x" aria-label="Fermer">✕</button></header>
<div class="l3-w"><div class="l3-p"><p></p><progress max="1"></progress></div><iframe title="La gare en 3D" hidden></iframe>
<div class="l3-t" hidden></div></div></dialog>"""

CSS = """.l3{margin:10px 0;display:flex;gap:10px;align-items:center;flex-wrap:wrap}.l3 button,.l3-d button{font:inherit;padding:4px 12px;
border:1px solid #888;border-radius:5px;background:#fff;color:#000;cursor:pointer}.l3 button{border-color:#2370cd;color:#2370cd;font-weight:700}
.l3-st,.l3-f,.l3-s{color:#555;font-size:13px}.l3-d{margin:auto;width:96vw;height:94vh;max-width:none;max-height:none;padding:0;border:1px solid #000;border-radius:8px;overflow:hidden}
.l3-d[open]{display:flex;flex-direction:column}.l3-d::backdrop{background:#000a}.l3-d header{display:flex;gap:8px;align-items:center;flex-wrap:wrap;
padding:8px 12px;border-bottom:1px solid #000}.l3-d header input{font:inherit;padding:4px 8px;flex:1 1 160px;min-width:120px;border:1px solid #888;border-radius:5px}
.l3-d button.on[data-v=oui]{background:#2e7d32;color:#fff;border-color:#2e7d32}.l3-d button.on[data-v=non]{background:#c62828;color:#fff;border-color:#c62828}
.l3-d button:disabled{opacity:.45;cursor:default}.l3-w{flex:1;display:flex;flex-direction:column;min-height:0}.l3-w iframe{flex:1;border:0;min-height:0;width:100%}
.l3-t{max-height:34%;overflow:auto;padding:6px 12px;border-top:1px solid #000}.l3-t table{margin:0}.l3-t [hidden],.l3-w [hidden]{display:none}
.l3-p{margin:auto;text-align:center;width:min(460px,90%)}.l3-p[hidden]{display:none}.l3-p progress{width:100%}.l3-ap{font-size:12px!important;padding:1px 8px!important;margin-top:3px}.l3-ap[aria-pressed=true]{background:#2e7d32!important;color:#fff!important;border-color:#2e7d32!important}
.l3-tm.on{color:#1b5e20;font-weight:700}.l3-t td.l3-new{animation:l3new 2.4s ease-out}
@keyframes l3new{0%,35%{background:#ffe08a}100%{background:transparent}}.l3-go{cursor:pointer}.l3-go:hover{background:#fff3df}"""

TAG_CSS = """.ht{display:inline-block;font-size:12px;font-weight:700;line-height:1.5;padding:0 7px;border-radius:9px;border:1px solid;vertical-align:middle;white-space:nowrap}
.ht.me{color:#1b5e20;background:#e8f5e9}.ht.es{color:#555;background:#f3f3f3;font-weight:400}table.lh small{color:#555;font-weight:400}table.mx.lh tr:nth-child(2) th{text-align:center}"""

JS = r"""(() => {
  const box = document.getElementById("l3"), dlg = document.getElementById("l3d");
  if (!box) return;
  const U = "/stations/_3d/" + box.dataset.slug, $ = s => dlg.querySelector(s), open = box.querySelector("button"), st = box.querySelector("span");
  const frame = $("iframe"), wait = $(".l3-p"), tab = $(".l3-t"), note = $("input"), said = $(".l3-s"), votes = [...dlg.querySelectorAll("[data-v]")];
  let verdict = "", before = "", shown = false, timer = 0, asked = false, stale = false;
  const words = v => v === "oui" ? "Mesures validées." : v === "non" ? "Mesures rejetées." : "";
  const paint = () => { for (const b of votes) { b.classList.toggle("on", b.dataset.v === verdict); b.setAttribute("aria-pressed", b.dataset.v === verdict); } };
  const get = () => fetch(U + ".json").then(r => { if (!r.ok) throw r; return r.json(); });
  const allow = (on, yes = on) => { for (const b of votes) b.disabled = b.dataset.v === "oui" ? !yes : !on; note.disabled = !on; $(".l3-re").disabled = !on; };
  const run = () => { asked = true; return fetch(U + "/mesurer", {method: "POST"}).then(r => { if (!r.ok) throw r; tick(); }).catch(lost); };
  const lost = () => { wait.hidden = false; $(".l3-p p").textContent = "Le serveur local ne répond pas."; $("progress").hidden = true; };
  const tick = () => { clearTimeout(timer); get().then(s => {
      if (!dlg.open) return;
      if (s.state === "ready") {
        wait.hidden = true; allow(true, s.can); stale = s.stale;
        if (stale) said.textContent = "Mesures changées depuis le verdict : valider ou rejeter à nouveau.";
        if (!shown) { shown = true; frame.src = U + "/vue?" + Date.now(); frame.hidden = tab.hidden = false; tab.innerHTML = s.table; $(".l3-f").textContent = s.facts; }
        return;
      }
      frame.hidden = tab.hidden = true; wait.hidden = false; allow(false);
      if (s.state === "error") { $("progress").hidden = true; $(".l3-p p").textContent = "La mesure a échoué : " + s.stage; $(".l3-re").disabled = false; return; }
      if (s.state === "none" && !asked) { run(); return; }
      const p = $("progress"); p.hidden = false; if (s.share == null) p.removeAttribute("value"); else p.value = s.share;
      const t = s.stage || "démarrage"; $(".l3-p p").textContent = t[0].toUpperCase() + t.slice(1) + "…";
      timer = setTimeout(tick, 500);
    }).catch(lost); };
  const save = () => fetch(U, {method: "POST", body: JSON.stringify({verdict, note: note.value})})
    .then(r => { if (!r.ok) throw r; said.textContent = "Enregistré."; st.textContent = words(verdict); return get(); })
    .then(s => { if (s && s.table) tab.innerHTML = s.table; })
    .catch(() => { said.textContent = "Non enregistré."; });
  open.addEventListener("click", () => { dlg.showModal(); allow(false); tick(); });
  for (const b of votes) b.addEventListener("click", () => { verdict = verdict === b.dataset.v && !stale ? "" : b.dataset.v; stale = false; paint(); save(); });
  // the 3D view's right click: a platform's height, an underpass, or a mark taken back (nothing measured again)
  window.l3Mark = q => fetch(U + "/quai", {method: "POST", body: JSON.stringify(q)}).then(r => { if (!r.ok) throw r; return r.json(); })
    .then(s => { const was = cells(); show(s);
      if (q.kind === "direction") { said.textContent = q.value === "guess" ? "Départs : retour à l'estimation." : "Départs enregistrés."; return; }
      const n = changed(was), what = q.remove ? "Repère retiré" : q.kind === "underpass" ? "Passage souterrain enregistré" : "Hauteur enregistrée";
      const ways = s.table.split("par le passage").length - 1;
      said.textContent = what + (n ? ` : ${n} case${n > 1 ? "s" : ""} du tableau ${n > 1 ? "changent" : "change"}` : " : rien ne change dans le tableau")
        + (q.kind === "underpass" ? ` (${ways / 2} accès par un passage)` : "") + "."; })
    .catch(() => { said.textContent = q.kind === "underpass" ? "Passage non enregistré." : "Hauteur non enregistrée."; });
  // the cells before a change, then those that changed, lit up a moment
  const cells = () => new Map([...tab.querySelectorAll("td[data-k]")].map(td => [td.dataset.k, td.innerText]));
  const changed = was => { let n = 0; for (const td of tab.querySelectorAll("td[data-k]")) if (was.get(td.dataset.k) !== td.innerText) { td.classList.add("l3-new"); n++; } return n; };
  // the figures and the view, from a status: the heights given apply without measuring again
  const show = s => { tab.innerHTML = s.table; stale = s.stale; allow(true, s.can);
    if (stale) setTimeout(() => { said.textContent += " Mesures changées depuis le verdict : valider ou rejeter à nouveau."; });
    try { if (s.view && frame.contentWindow.update) frame.contentWindow.update(s.view); } catch (e) { /* the view isn't up yet */ } };
  frame.addEventListener("load", () => get().then(s => { if (s.state === "ready") { const t = setInterval(() => { try {
    if (frame.contentWindow.update) { clearInterval(t); frame.contentWindow.update(s.view); } } catch (e) { clearInterval(t); } }, 200); } }));
  let t = 0; note.addEventListener("input", () => { clearTimeout(t); said.textContent = "…"; t = setTimeout(save, 700); });
  $(".l3-re").addEventListener("click", () => { shown = false; frame.removeAttribute("src"); frame.hidden = tab.hidden = true; wait.hidden = false; run(); });
  $(".l3-x").addEventListener("click", () => dlg.close());
  dlg.addEventListener("close", () => { clearTimeout(timer); if (verdict !== before) location.reload(); });
  tab.addEventListener("click", e => { const b = e.target.closest(".l3-ap"); if (!b) return; e.stopPropagation(); b.disabled = true;
    fetch(U + "/temps", {method: "POST", body: JSON.stringify({entrance: b.dataset.e, platform: b.dataset.p, way: b.dataset.w, on: b.getAttribute("aria-pressed") !== "true"})})
      .then(r => { if (!r.ok) throw r; return get(); }).then(s => { tab.innerHTML = s.table; said.textContent = "Temps enregistré."; })
      .catch(() => { b.disabled = false; said.textContent = "Temps non enregistré : valider d'abord les mesures."; }); }, true);
  tab.addEventListener("click", e => { const c = e.target.closest(".l3-go"); if (c && frame.contentWindow.showRoute) frame.contentWindow.showRoute(+c.dataset.n, c.dataset.to); });
  get().then(s => { if (s.verdict) { verdict = before = s.verdict.verdict; note.value = s.verdict.note; st.textContent = words(verdict); paint(); }
    if (s.state === "ready") open.textContent = "Voir en 3D"; }).catch(() => {});
})();"""


def decorate(page: str, s: dict) -> str:
    """A station page with the button and its window, when a platform is in the open air."""
    if not open_platforms(s):
        return page
    b = BUTTON.replace("__SLUG__", s["slug"]).replace("__NAME__", html.escape(s["name"], quote=True))
    return (page.replace('<p class="lead">', b + '<p class="lead">', 1).replace("</style>", CSS + "</style>", 1)
            .replace("</main>", "<script>" + JS + "</script></main>", 1))


def serve(path: str, method: str, body: bytes, d: dict | None) -> tuple[int, bytes, str]:
    """The answers under /stations/_3d/ (path without its first slash)."""
    rest = path[len(PREFIX):]
    slug = rest.removesuffix(".json").split("/")[0]
    s = (d or {}).get("by_slug", {}).get(slug)
    if s is None or not open_platforms(s):
        return 404, b"", ""
    if method == "POST":
        if rest == f"{slug}/mesurer":
            start(slug)
            return 204, b"", ""
        if rest == f"{slug}/temps":
            return (204, b"", "") if apply(slug, body) else (400, b"", "")
        if rest == f"{slug}/quai":
            return (200, json.dumps(status(slug), ensure_ascii=False).encode(), "application/json") if mark(slug, body) \
                else (400, b"", "")
        return (204, b"", "") if rest == slug and judge(slug, body, d) else (400, b"", "")
    if rest == f"{slug}.json":
        return 200, json.dumps(status(slug), ensure_ascii=False).encode(), "application/json"
    if rest == f"{slug}/vue" and raw(slug):
        from .lidar_station import page

        return 200, page(OUT / f"{slug}.html"), "text/html; charset=utf-8"
    return 404, b"", ""
