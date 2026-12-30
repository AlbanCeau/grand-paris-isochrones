"""Grand Paris Express platform depths, extracted from the documents (methodology.md, "Profondeur des stations").

    uv run python scripts/gpe_depth.py

1. Documents (DOCS): SGP press kits, station leaflets and portfolio, the contractor's press kit, SGP's station web
   pages (scripts/gpe_depth_pages.py caches them). Each PDF is downloaded once into Bibliography/ (the
   portfolio is behind IDFM's Cloudflare check: fetched by hand in a browser, see `manual`).
2. Candidates (results/depth/gpe_values.csv): every depth statement each document makes, found by the patterns in
   PATTERNS, with the document, its page (PDF) or URL (web page), the exact quote, and the station: in a PDF, the
   last station name met before the statement (the station list is SGP's own, gares_shp, plus ALIASES for renamed
   stations); on a station page, the page's own station. Heights above the ground (elevated stations) are negative.
3. Choice (results/depth/gpe.csv): one value per (line, station), from the most recent document that gives one
   (DOCS order is newest first); the others are kept as alternatives with their spread.
"""

from __future__ import annotations

import collections
import re
import subprocess
import urllib.request
from pathlib import Path

import pandas as pd

from idf_transit import documents
from idf_transit.config import RAW, ROOT
from idf_transit.depth_sources import GPE_DOCS as DOCS
from idf_transit.depth_sources import html_text, page_url, wiki_cached, wiki_clean

PAGES = RAW / "depth_docs" / "gpe" / "pages"
UA = "idf-transit-research/0.1 (station depth study)"

NUM = r"(\d+(?:[,.]\d+)?)"
PATTERNS = [  # (regex, sign): sign -1 for a height above the ground
    (re.compile(r"Profondeur des quais(?: de la Ligne (\d+)[^:]*?| de la gare)? ?: ?" + NUM, re.I), 1),
    (re.compile(r"PROFONDEUR DES QUAIS\s+" + NUM + r" ?m"), 1),
    (re.compile(r"HAUTEUR DES QUAIS\s+" + NUM + r" ?m"), -1),
    (re.compile(NUM + r" ?m\s+DE PROFONDEUR"), 1),
    (re.compile(NUM + r" mètres de profondeur de quai"), 1),
    (re.compile(NUM + r" mètres En savoir plus sur [\d,.]+ mètres C.est la profondeur des quais([^.]{0,120})", re.I), 1),
    (re.compile(r"quais (?:du métro )?(?:situés |construits |se situent )?à (?:une profondeur de )?" + NUM
                + r" ?(?:m|mètres)\b(?: de profondeur)?", re.I), 1),
    (re.compile(r"quais de la ligne (\d+)[^,.]{0,30} à " + NUM + r" mètres de profondeur", re.I), 1),
    (re.compile(NUM + r" mètres de hauteur des quais", re.I), -1),
]
ALIASES = {  # names used in the documents -> SGP's station name in gares_shp (the scenarios' names)
    "polytechnique": "Palaiseau", "universite paris saclay": "Orsay - Gif", "christ de saclay": "CEA Saint-Aubin",
    "guyancourt": "Saint-Quentin Est", "mairie de vitry sur seine": "Vitry Centre", "vitry centre": "Vitry Centre",
    "clamart": "Fort d'Issy - Vanves - Clamart", "issy": "Issy RER", "bagneux lucie aubrac": "Bagneux",
    "bagneux m4": "Bagneux", "aulnay val francilia": "Aulnay", "chelles gournay": "Chelles",
    "parc du blanc mesnil": "Le Blanc-Mesnil", "le bourget": "Le Bourget RER", "gonesse": "Triangle de Gonesse",
    "villiers champigny bry": "Bry - Villiers - Champigny", "antonypole wissous centre": "Antonypôle",
    "villejuif gustave roussy": "Villejuif Institut Gustave Roussy", "creteil l echat": "Créteil L'Echat",
    "maison blanche": "Maison Blanche - Paris XIIIe", "saint ouen": "Saint-Ouen RER",
    "thiais orly pont de rungis": "Pont de Rungis", "chevilly larue marche international": "M.I.N. Porte de Thiais",
    "hopital bicetre": "Kremlin-Bicêtre Hôpital", "l hay les roses": "Chevilly Trois Communes",
}


def _key(s: str) -> str:
    import unicodedata

    s = re.sub(r"[\W_]+", " ", s)  # punctuation (dashes, apostrophes) to spaces before folding accents
    s = re.sub(r"[\W_]+", " ", s)  # punctuation (dashes, apostrophes) to spaces before folding accents
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def station_names() -> dict[str, str]:
    """key -> SGP name: SGP's stations (gares_shp) and the aliases."""
    from idf_transit import scenarios

    names = {_key(n): n for n in scenarios.stations().name}
    names.update(ALIASES)
    return names


def _station_at(text: str, pos: int, names: dict[str, str], carry: str | None, upper: bool = False) -> str | None:
    """The station named last before ``pos`` (the name ending last; the longest of names ending together: "Pont de
    Bondy" over "Bondy"), else ``carry``. ``upper``: only names written in capitals (a PDF's headings)."""
    t = text[:pos]
    if upper:
        t = " ".join(re.findall(r"[A-ZÀ-Ý0-9][A-ZÀ-Ý0-9'’ –\-]{3,}", t))
    t = " " + _key(t) + " "
    best, end = carry, (-1, 0)
    for k, n in names.items():
        i = t.rfind(" " + k + " ")
        if i >= 0 and (i + len(k), len(k)) > end:
            best, end = n, (i + len(k), len(k))
    return best


def _page_station(page: str, names: dict[str, str]) -> str | None:
    """The station whose name the page writes most often as a whole heading in capitals ("ANTONYPOLE", "GARE
    BÉCON-LES-BRUYÈRES"), None if none. Whole headings only: "PALAISEAU" inside "MASSY – PALAISEAU" doesn't count.
    The whole page counts: a PDF's text order can put a figure before its heading."""
    counts = collections.Counter()
    for x in page.split("\n"):  # each line of the page's text: a heading is a whole line in capitals
        if not (x.strip() and x == x.upper() and re.search(r"[A-Z]", x)):
            continue
        k = re.sub(r"^(?:\d+ )?gare ", "", _key(x))  # "4 GARE LES GRÉSILLONS"
        if k in names:
            counts[names[k]] += 1
    return max(counts, key=lambda n: (counts[n], len(n))) if counts else None


def _toc(pages: list[str], names: dict[str, str]) -> dict[int, str]:
    """page -> station from a table of contents ("PONT DE SÈVRES ....... 11"): each station from its page on."""
    starts = []
    for line in "\n".join(pages[:4]).split("\n"):
        m = re.match(r"(.+?)\s*\.{4,}\s*(\d+)\s*$", line)
        if m:
            st = names.get(_key(m[1]))
            starts.append((int(m[2]), st))
    out, cur = {}, None
    for p in range(1, len(pages) + 1):
        for start, st in starts:
            if start == p:
                cur = st
        out[p] = cur
    return out


def _pages(pdf: Path) -> list[str]:
    n = int(re.search(r"Pages:\s+(\d+)", subprocess.run(["pdfinfo", str(pdf)], capture_output=True, text=True).stdout)[1])
    return [subprocess.run(["pdftotext", "-raw", "-f", str(p), "-l", str(p), str(pdf), "-"], capture_output=True,
                           text=True).stdout for p in range(1, n + 1)]


def _fetch(doc: dict) -> Path:
    f = documents.path(doc["file"], "leaflets" if doc["id"].endswith("_leaflet") else "gpe")
    if not f.exists():
        if doc.get("manual"):
            raise SystemExit(f"{doc['id']}: {doc['manual']} ({doc['url']}) -> {f}")
        f.parent.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(doc["url"], headers={"User-Agent": UA})
        f.write_bytes(urllib.request.urlopen(req, timeout=300).read())
    return f


def _value(m: re.Match) -> tuple[str | None, float]:
    """(line named in the match, depth) from a pattern match: the number is the last numeric group."""
    groups = [g for g in m.groups() if g is not None]
    nums = [g for g in groups if re.fullmatch(r"\d+(?:[,.]\d+)?", g)]
    line = None
    lm = re.search(r"ligne (\d+)", m.group(0), re.I)
    if lm:
        line = lm[1]
    if len(nums) >= 2 and line and nums[0] == line:
        nums = nums[1:]
    return line, float(nums[-1].replace(",", "."))


def from_pdf(doc: dict, names: dict[str, str]) -> list[dict]:
    """A PDF's statements. Station: the document's own (a station leaflet), else its table of contents (``toc``),
    else the station the page names most in capitals (its heading), else the previous page's."""
    pages = _pages(_fetch(doc))
    toc = _toc(pages, names) if doc.get("attribution") == "toc" else {}
    rows, carry = [], None
    for p, text in enumerate(pages, start=1):
        flat = re.sub(r"\s+", " ", text)
        for rx, sign in PATTERNS:
            for m in rx.finditer(flat):
                line, d = _value(m)
                st = doc.get("station") or toc.get(p) or _page_station(text, names) or carry
                rows.append(dict(doc=doc["id"], date=doc["date"], line=line or doc["line"], station=st,
                                 depth_m=sign * d, locator=f"p. {p}", quote=m.group(0).strip(), url=doc["url"]))
        carry = _page_station(text, names) or carry
    return rows


def _closest(words: set[str], names: dict[str, str]) -> tuple[str, float]:
    """The name whose words best match ``words`` (Jaccard), and the score."""
    best = max(names, key=lambda k: len(words & set(k.split())) / len(words | set(k.split())))
    return names[best], len(words & set(best.split())) / len(words | set(best.split()))


def from_pages(doc: dict, names: dict[str, str]) -> list[dict]:
    """SGP's station pages: the page's station from its address (gare-<slug>); a statement naming another station
    ("... en gare Nogent - Le Perreux" on Bondy's page) is flagged and left out."""
    rows = []
    for f in sorted(PAGES.glob("gare-*.html")):
        slug = f.stem[5:]
        st, _ = _closest(set(_key(slug.replace("-", " ")).split()), names)
        flat = html_text(f.read_text(errors="ignore"))  # the same page-to-text as scripts/gpe_depth_pages.py
        for rx, sign in PATTERNS:
            for m in rx.finditer(flat):
                line, d = _value(m)
                q = m.group(0).strip()
                g = re.search(r"gare (?:du |de la |de )?([^.]+?)\s*$", q)
                flag = ""
                if g:
                    other, score = _closest(set(_key(g[1]).split()), names)
                    if score >= 0.5 and other != st:
                        flag = f"quote names {other}"
                rows.append(dict(doc=doc["id"], date=doc["date"], line=line, station=st, depth_m=sign * d,
                                 locator=f"gare-{slug}", quote=q, url=page_url(f),
                                 flag=flag))
    return rows


SAME_LEVEL = re.compile(r"voies des lignes ((?:\d+(?:, | et ))+\d+) sont situées au même niveau", re.I)


def from_wikipedia(doc: dict, names: dict[str, str]) -> list[dict]:
    """Depths scripts/wiki_depth.py extracted (not those marked for review) at Grand Paris Express stations (SGP's
    station list). When the article says the lines' tracks share one level ("Les six voies des lignes 14, 15, 16 et
    17 sont situées au même niveau"), the depth holds for each of them, with that sentence as the quote."""
    w = pd.read_csv(ROOT / "results" / "depth" / "wiki_values.csv", dtype=str)
    w = w[~w.attribution.str.endswith("review")]
    rows = []
    page_lines = {}  # SGP station -> its lines, from the station pages' menu (/ligne-14-15/gare-...)
    for slug, ls in lines_of_pages().items():
        page_lines[_closest(set(_key(slug[5:].replace("-", " ")).split()), names)[0]] = ls
    for r in w.itertuples():
        st = names.get(_key(r.station))
        if st is None:
            continue
        if r.line == "GPE":  # an unopened station's own article: the line it names, else its lines on SGP's site
            named = re.findall(r"ligne (\d+)", r.quote, re.I)
            targets = named[:1] or page_lines.get(st, [])
            for line in targets:
                rows.append(dict(doc=doc["id"], date=doc["date"], line=line, station=st, depth_m=float(r.depth_m),
                                 locator=f"{r.article}, revision {r.revision}", quote=r.quote,
                                 url=f"https://fr.wikipedia.org/w/index.php?oldid={r.revision}"))
            continue
        url = f"https://fr.wikipedia.org/w/index.php?oldid={r.revision}"
        rows.append(dict(doc=doc["id"], date=doc["date"], line=r.line, station=st, depth_m=float(r.depth_m),
                         locator=f"{r.article}, revision {r.revision}", quote=r.quote, url=url))
        got = wiki_cached(r.article)
        for m in SAME_LEVEL.finditer(wiki_clean(got[0]) if got else ""):
            for line in re.findall(r"\d+", m[1]):
                if line != r.line:
                    rows.append(dict(doc=doc["id"], date=doc["date"], line=line, station=st, depth_m=float(r.depth_m),
                                     locator=f"{r.article}, revision {r.revision}",
                                     quote=f"{r.quote} / {m.group(0)}", url=url))
    return rows


def lines_of_pages() -> dict[str, list[str]]:
    """gare-<slug> -> the lines in its menu path (/ligne-14-15/gare-...), from the cached index page."""
    idx = (PAGES / "index.html").read_text(errors="ignore")
    out = {}
    for path in set(re.findall(r'href="/ligne-([^"/]+)/(gare-[^"#?]+)"', idx)):
        out[path[1]] = re.findall(r"\d+", path[0])
    return out


def main():
    names = station_names()
    rows = []
    for doc in DOCS:
        if doc["kind"] == "pages":
            rows += from_pages(doc, names)
        elif doc["kind"] == "wikipedia":
            rows += from_wikipedia(doc, names)
        else:
            rows += from_pdf(doc, names)
    v = pd.DataFrame(rows)
    v["flag"] = v.get("flag", "").fillna("")
    # a station page names no line when its station has one GPE line: take it from the menu path
    lp = lines_of_pages()
    miss = v.line.isna() & v.locator.str.startswith("gare-")
    v.loc[miss, "line"] = v.loc[miss, "locator"].map(lambda g: "/".join(lp.get(g, [])) or None)
    v = v.drop_duplicates(["doc", "line", "station", "depth_m", "locator"])
    out = ROOT / "results" / "depth"
    v.sort_values(["station", "line", "date"], ascending=[True, True, False]).to_csv(out / "gpe_values.csv", index=False)

    ok = v[(v.flag == "") & v.station.notna() & v.line.notna()]
    chosen = []
    for (line, st), g in ok.groupby(["line", "station"], sort=True):
        g = g.assign(order=g.doc.map({d["id"]: i for i, d in enumerate(DOCS)})).sort_values("order")
        best = g.iloc[0]
        others = g[g.doc != best.doc]
        chosen.append(dict(line=line, station=st, platform_depth_m=best.depth_m, source=best.doc, locator=best.locator,
                           quote=best.quote, url=best.url, n_sources=g.doc.nunique(),
                           other_values=";".join(f"{r.depth_m:g} ({r.doc})" for r in others.itertuples()),
                           spread_m=round(g.depth_m.max() - g.depth_m.min(), 1)))
    c = pd.DataFrame(chosen)
    c = c[c.line.astype(str).str.split("/").str[0].isin(["14", "15", "16", "17", "18"])]  # Grand Paris Express lines only
    c.to_csv(out / "gpe.csv", index=False)
    print(f"{len(v)} candidate values from {v.doc.nunique()} documents, {len(c)} (line, station) chosen, "
          f"{(c.spread_m > 2).sum()} with sources more than 2 m apart, {(v.flag != '').sum()} flagged")
    print(c[["line", "station", "platform_depth_m", "source", "other_values"]].to_string(index=False))
    if (v.flag != "").any():
        print(v[v.flag != ""][["station", "depth_m", "quote", "flag"]].to_string(index=False))


if __name__ == "__main__":
    main()
