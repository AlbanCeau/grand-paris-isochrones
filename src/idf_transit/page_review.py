"""The user's review of the station pages, one station at a time: validated or not, and remarks. Local only: the
local servers add the panel to each station page (station_access.serve), the published pages never have it.

Saved in results/station_pages/review.csv (one row per station, committed with the work it leads to), with the
data the page was built from (station_access.json's feeds, the foot network's bundle), so a later change to the
model shows which reviews are older than it.

    GET  /stations/_revue.json         every review, by station slug
    POST /stations/_revue/<slug>       {"verdict": "oui" | "non" | "", "note": "..."}
    POST /stations/_revue/<slug>/image an image pasted in the remarks (its bytes): saved in IMAGES, {"name": ...}
    GET  /stations/_revue/img/<name>   that image

A pasted image is referred to in the remarks as [image: <name>], and shown under them.
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import re

from .config import ROOT

REVIEW = ROOT / "results" / "station_pages" / "review.csv"
IMAGES = REVIEW.parent / "images"
MAX_IMAGE = 20 << 20
KINDS = {b"\x89PNG": ("png", "image/png"), b"\xff\xd8\xff": ("jpg", "image/jpeg"), b"GIF8": ("gif", "image/gif"),
         b"RIFF": ("webp", "image/webp")}
FIELDS = ["slug", "station", "verdict", "note", "reviewed_at", "feed", "gpe_feed", "bundle"]


def reviews() -> dict[str, dict]:
    if not REVIEW.exists():
        return {}
    with REVIEW.open(newline="", encoding="utf-8") as f:
        return {r["slug"]: r for r in csv.DictReader(f)}


def save(slug: str, body: bytes, d: dict) -> bool:
    """Record a station's review (an empty verdict and note: removed). False: not a station, or a bad verdict."""
    s = d["by_slug"].get(slug)
    data = json.loads(body or b"{}")
    v, note = data.get("verdict") or "", (data.get("note") or "").strip()
    if s is None or v not in ("", "oui", "non"):
        return False
    from .station_foot import load

    allr = reviews()
    if not v and not note:
        allr.pop(slug, None)
    else:
        allr[slug] = {"slug": slug, "station": s["name"], "verdict": v, "note": note,
                      "reviewed_at": dt.datetime.now().isoformat(timespec="seconds"), "feed": d.get("feed", ""),
                      "gpe_feed": d.get("gpe_feed", ""), "bundle": (load(slug) or {}).get("bundle", "")}
    REVIEW.parent.mkdir(parents=True, exist_ok=True)
    order = {st["slug"]: i for i, st in enumerate(d["stations"])}
    tmp = REVIEW.with_suffix(".tmp")
    with tmp.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, FIELDS)
        w.writeheader()
        for r in sorted(allr.values(), key=lambda r: order.get(r["slug"], 1 << 30)):
            w.writerow({k: r.get(k, "") for k in FIELDS})
    tmp.replace(REVIEW)
    return True


def _kind(b: bytes) -> tuple[str, str] | None:
    for magic, k in KINDS.items():
        if b.startswith(magic) and (magic != b"RIFF" or b[8:12] == b"WEBP"):
            return k
    return None


def save_image(slug: str, body: bytes, d: dict) -> str | None:
    """Save an image pasted in a station's remarks; its file name (None: not a station, not an image, too big)."""
    k = _kind(body)
    if slug not in d["by_slug"] or k is None or len(body) > MAX_IMAGE:
        return None
    IMAGES.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    n, name = 1, f"{slug}-{stamp}.{k[0]}"
    while (IMAGES / name).exists():
        n += 1
        name = f"{slug}-{stamp}-{n}.{k[0]}"
    (IMAGES / name).write_bytes(body)
    return name


def image(name: str) -> tuple[bytes, str] | None:
    if not re.fullmatch(r"[a-z0-9-]+\.(png|jpg|gif|webp)", name) or not (IMAGES / name).exists():
        return None
    b = (IMAGES / name).read_bytes()
    return b, (_kind(b) or ("", "application/octet-stream"))[1]


def review_order(d: dict) -> list[str]:
    """The stations line by line, each line's in geographic order along it (its segments, branches after the trunk),
    lines as the index lists them (metro, RER, Transilien, tram, cable, Grand Paris Express), each station once, at
    its first line (the user, 2026-12-21); stations on no line's segments last, alphabetically."""
    from .station_access import _line_key

    L = d["lines"]
    groups = ("metro", "rer", "transilien", "tram", "cable")
    rank = lambda x: (bool(L[x].get("gpe")), groups.index(L[x]["mode"]) if L[x]["mode"] in groups else 9,  # noqa: E731
                      _line_key(x))
    out = {}
    for x in sorted(L, key=rank):
        for sg in L[x]["segments"]:
            for sl in sg["stations"]:
                out.setdefault(sl, None)
    for st in d["stations"]:
        out.setdefault(st["slug"], None)
    return list(out)


def summary(d: dict) -> bytes:
    """Every review, and the stations in the index's order (for "the next one to review")."""
    return json.dumps({"reviews": {k: {"verdict": r["verdict"], "note": r["note"], "at": r["reviewed_at"]}
                                   for k, r in reviews().items()},
                       "order": review_order(d),
                       "names": {s["slug"]: s["name"] for s in d["stations"]}}, ensure_ascii=False).encode()


PANEL = """<section class="rv" id="rv" data-slug="__SLUG__">
<div class="rv-top"><b>Revue de la page</b>
<button type="button" data-v="oui">Validée</button><button type="button" data-v="non">À revoir</button>
<span class="rv-st"></span>
<span class="rv-gm">Google Maps : <a href="https://www.google.com/maps/@?api=1&amp;map_action=map&amp;center=__LL__&amp;zoom=18" target="_blank" rel="noopener">plan</a>
· <a href="https://www.google.com/maps/@?api=1&amp;map_action=map&amp;center=__LL__&amp;zoom=18&amp;basemap=satellite" target="_blank" rel="noopener">satellite</a></span></div>
__SV__
<textarea rows="3" placeholder="Remarques : ce qui ne va pas sur cette page, ce qu'il faudrait vérifier. Coller ou déposer une image pour l'ajouter."></textarea>
<div class="rv-img"></div>
<div class="rv-nav"><span class="rv-n"></span> <a class="rv-next" hidden>station suivante à revoir →</a></div>
</section>"""

CSS = """.rv{border:2px solid #2370cd;border-radius:6px;padding:8px 10px;margin:10px 0;background:#f4f8fd}
.rv-top{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.rv button{font:inherit;padding:4px 12px;border-radius:5px;
border:1px solid #888;background:#fff;cursor:pointer}.rv button.on[data-v=oui]{background:#2e7d32;color:#fff;border-color:#2e7d32}
.rv button.on[data-v=non]{background:#c62828;color:#fff;border-color:#c62828}.rv textarea{width:100%;box-sizing:border-box;
font:inherit;margin-top:6px}.rv-st,.rv-n{color:#555;font-size:13px}.rv-gm{margin-left:auto;font-size:13px}.rv-sv{font-size:13px;margin-top:4px}
.rv-sv a{display:inline-block;min-width:20px;padding:0 4px;margin:1px;border:1px solid #2370cd;border-radius:10px;text-align:center;text-decoration:none}.rv-mark{font-weight:700;margin-left:4px}
.rv-img{display:flex;gap:6px;flex-wrap:wrap;margin-top:4px}.rv-img img{height:90px;border:1px solid #bbb;border-radius:3px}
.rv-mark.oui{color:#2e7d32}.rv-mark.non{color:#c62828}.rv-mark.note{color:#ef6c00}"""

# on a station page: the panel's buttons and remarks, saved as they change; on every page: each station link marked
JS = r"""(() => {
  const S = "/stations/_revue";
  const mark = (a, r) => { if (!r) return; const m = document.createElement("span");
    m.className = "rv-mark " + (r.verdict || "note"); m.textContent = r.verdict === "oui" ? "✓" : r.verdict === "non" ? "✗" : "•";
    m.title = (r.verdict === "oui" ? "validée" : r.verdict === "non" ? "à revoir" : "remarque") + (r.note ? " : " + r.note : "");
    a.after(m); };
  fetch(S + ".json").then(r => r.json()).then(all => {
    const R = all.reviews;
    for (const a of document.querySelectorAll('main a[href^="/stations/"]')) {
      const sl = a.getAttribute("href").slice(10);
      if (sl && !a.closest(".rv") && !a.closest("nav")) mark(a, R[sl]);
    }
    const rv = document.getElementById("rv");
    if (!rv) return;
    const slug = rv.dataset.slug, ta = rv.querySelector("textarea"), st = rv.querySelector(".rv-st");
    const btns = [...rv.querySelectorAll("button")];
    let verdict = (R[slug] || {}).verdict || "";
    ta.value = (R[slug] || {}).note || "";
    const show = () => { for (const b of btns) b.classList.toggle("on", b.dataset.v === verdict); };
    const nav = () => {
      const done = Object.keys(R).length, n = all.order.length;
      rv.querySelector(".rv-n").textContent = done + " stations revues sur " + n + ".";
      const i = all.order.indexOf(slug);
      const next = [...all.order.slice(i + 1), ...all.order.slice(0, i)].find(s => !R[s]);
      const a = rv.querySelector(".rv-next");
      if (next) { a.href = "/stations/" + next; a.textContent = "station suivante à revoir : " + all.names[next] + " →"; a.hidden = false; }
      else a.hidden = true;
    };
    const save = () => fetch(S + "/" + slug, {method: "POST", body: JSON.stringify({verdict, note: ta.value})})
      .then(r => { if (!r.ok) throw r; st.textContent = "enregistré à " + new Date().toLocaleTimeString("fr");
        if (verdict || ta.value.trim()) R[slug] = {verdict, note: ta.value}; else delete R[slug]; nav(); })
      .catch(() => { st.textContent = "non enregistré, le serveur local répond-il ?"; });
    const imgs = rv.querySelector(".rv-img");
    const thumbs = () => { imgs.innerHTML = "";
      for (const m of ta.value.matchAll(/\[image: ([a-z0-9-]+\.(?:png|jpg|gif|webp))\]/g)) {
        const a = document.createElement("a"), i = document.createElement("img");
        a.href = i.src = S + "/img/" + m[1]; a.target = "_blank"; a.title = m[1]; a.append(i); imgs.append(a); } };
    const upload = files => { for (const f of files) {
      if (!f.type.startsWith("image/")) continue;
      st.textContent = "envoi de l'image…";
      fetch(S + "/" + slug + "/image", {method: "POST", body: f}).then(r => { if (!r.ok) throw r; return r.json(); })
        .then(j => { const at = ta.selectionStart ?? ta.value.length, ref = "[image: " + j.name + "]";
          ta.value = ta.value.slice(0, at) + (at && ta.value[at - 1] !== "\n" ? "\n" : "") + ref + "\n" + ta.value.slice(at);
          thumbs(); save(); })
        .catch(() => { st.textContent = "image non enregistrée (format ou taille)"; }); } };
    ta.addEventListener("paste", e => { const fs = [...e.clipboardData.files].filter(f => f.type.startsWith("image/"));
      if (fs.length) { e.preventDefault(); upload(fs); } });
    ta.addEventListener("dragover", e => e.preventDefault());
    ta.addEventListener("drop", e => { const fs = [...e.dataTransfer.files].filter(f => f.type.startsWith("image/"));
      if (fs.length) { e.preventDefault(); upload(fs); } });
    for (const b of btns) b.addEventListener("click", () => { verdict = verdict === b.dataset.v ? "" : b.dataset.v; show(); save(); });
    let t;
    ta.addEventListener("input", () => { clearTimeout(t); st.textContent = "…"; thumbs(); t = setTimeout(save, 700); });
    if (R[slug]) st.textContent = "revue le " + new Date(R[slug].at).toLocaleString("fr");
    show(); nav(); thumbs();
  });
})();"""


SV = "https://www.google.com/maps/@?api=1&amp;map_action=pano&amp;viewpoint={:.6f},{:.6f}"


def decorate(html: str, slug: str | None, ll: tuple[float, float] | None = None,
             entrances: list[tuple[str, float, float, str]] | None = None) -> str:
    """A page as the local server serves it: the panel under a station's title (with Google Maps at the station's
    point ``ll``, lat and lon, and Street View at each entrance: number, lat, lon, name), the marks on every page."""
    import html as h

    if slug:
        sv = ('<div class="rv-sv">Street View aux accès : ' + " ".join(
            f'<a href="{SV.format(la, lo)}" target="_blank" rel="noopener" title="{h.escape(name)}">{h.escape(n)}</a>'
            for n, la, lo, name in entrances) + "</div>") if entrances else ""
        panel = (PANEL.replace("__SLUG__", slug).replace("__LL__", f"{ll[0]:.6f},{ll[1]:.6f}" if ll else "")
                 .replace("__SV__", sv))
        if not ll:
            panel = re.sub(r'<span class="rv-gm">.*?</span>', "", panel, flags=re.S)
        html = html.replace("</h1>", "</h1>" + panel, 1)
    return html.replace("</style>", CSS + "</style>", 1).replace("</main>", "<script>" + JS + "</script></main>", 1)
