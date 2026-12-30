"""Platform depths stated in the French Wikipedia station articles (results/depth/README.md).

    uv run python scripts/wiki_depth.py

Reads every article cached by scripts/depth_docs.py (data/raw/depth_docs/wikipedia/, one revision each) for the
stations listed in outputs/depth/line_<n>_passages.md, and extracts the sentences that state a depth in metres for
platforms, tracks or the station ("Ses quais sont situés à une profondeur de 20 mètres", "les quais de la ligne 14
situés au niveau -7 à 36,7 mètres de profondeur") or a height above the ground for an elevated station (HEIGHT,
stored as a negative depth). Statements about tunnels, shafts, works or other things are left out (EXCLUDE).
Sentences in the future tense (a project) or giving several figures (a comparison) are kept, marked for review. The line: the one the sentence names ("ligne 14", "RER A"), else the article's only line, else
ambiguous (left for review). Each line's own article is read too, for ranges it gives for stations it names
("les quais des stations Pelleport, Saint-Fargeau et Porte des Lilas sont situés entre 19 et 25 mètres": the
midpoint, with the range). Writes results/depth/wiki_values.csv: line, station, depth_m, article, revision,
attribution, quote.
"""

from __future__ import annotations

import re
import urllib.parse

import pandas as pd

from idf_transit.config import OUTPUTS, RAW, ROOT
from idf_transit.depth_sources import wiki_cached as text_of
from idf_transit.depth_sources import wiki_clean as clean
from idf_transit.depth_sources import wiki_fetch, wiki_text

CACHE = RAW / "depth_docs" / "wikipedia"
NUM = r"(\d+(?:[,.]\d+)?)"
STATES = re.compile(  # a depth in metres stated for platforms, tracks or the station
    r"(?:quais?|voies|station|gare|salle des quais|niveau -\d)[^.;]{0,120}?"
    r"(?:à (?:une )?profondeur (?:de )?(?:près de |environ )?" + NUM + r" ?(?:m|mètres)\b"
    r"|à (?:environ |près de |plus de )?" + NUM + r" ?(?:m|mètres) (?:de profondeur|sous (?:terre|le sol|la surface|la "
    r"chaussée|le niveau (?:du sol|de l.entrée|de la rue|de la chaussée))))"
    r"|^(?:Creusée|Établie|Construite|Située|Implantée) à (?:environ |près de )?" + NUM + r" ?(?:m|mètres) "
    r"(?:sous terre|sous le sol|de profondeur)[^.]*\b(?:la station|la gare)",  # "Creusée à 25 mètres sous terre, la station"
    re.I)
HEIGHT = re.compile(  # a height above the ground stated for platforms or an elevated station: a negative depth
    r"(?:quais?|voies|station|gare|viaduc)[^.;]{0,120}?(?:à (?:environ |près de )?" + NUM
    + r" ?(?:m|mètres) (?:de hauteur|au-dessus du sol|au-dessus de la chaussée)|hauteur (?:de |des quais de )?" + NUM
    + r" ?(?:m|mètres))", re.I)
RANGE = re.compile(  # a range for named stations, in a line's article: "les quais des stations ''Pelleport'', ...
    # sont situés entre 19 et 25 mètres sous la surface"
    r"entre " + NUM + r" et " + NUM + r" ?(?:m|mètres) (?:sous (?:la surface|terre|le sol)|de profondeur)", re.I)
INFOBOX = re.compile(r"\|\s*position\s*=\s*-" + NUM + r" ?m\b")  # infobox "position = -20 m"
EXCLUDE = re.compile(r"tunnel|puits|tunnelier|creusement|forage|fouille|parois?|radier|bassin|alcôve|nappe", re.I)
FUTURE = re.compile(r"\b(?:sera|seront|se trouvera|se trouveront|passera|passeront|serait|seraient)\b", re.I)


def articles() -> pd.DataFrame:
    """(line, station, article title, revision) from the passages files."""
    rows = []
    for f in sorted((OUTPUTS / "depth").glob("line_*_passages.md")):
        line = f.stem.split("_")[1]
        st = None
        for x in f.read_text().split("\n"):
            if x.startswith("## "):
                st = x[3:].strip()
            m = re.match(r"https://fr\.wikipedia\.org/wiki/(.+)\?oldid=(\d+)", x)
            if m and st:
                rows.append(dict(line=line, station=st, title=urllib.parse.unquote(m[1]).replace("_", " "),
                                 revision=int(m[2])))
    return pd.DataFrame(rows)


def line_article(line: str) -> str:
    """The line's own French Wikipedia article title."""
    if line in {"A", "B", "C", "D", "E"}:
        return f"Ligne {line} du RER d'Île-de-France"
    if line == "C1":
        return "Ligne 1 du téléphérique d'Île-de-France"
    return f"Ligne {line.replace('B', ' bis')} du métro de Paris"


def ranges(line: str, stations: list[str]) -> list[dict]:
    """Ranges stated in the line's article for stations it names in italics (''Pelleport'')."""
    # fetches and caches the article (one revision), as scripts/depth_docs.py does for the station articles
    title, text, rev = wiki_text(wiki_fetch(line_article(line), False))
    if rev is None:
        return []
    out = []
    keys = {_k(st): st for st in stations}
    for s in re.split(r"(?<=[.!?])\s+|\n", clean(text)):
        for m in RANGE.finditer(s):
            lo, hi = (float(x.replace(",", ".")) for x in m.groups())
            for name in re.findall(r"''([^']+)''", s[:m.start()]):
                st = keys.get(_k(name))
                if st:
                    out.append(dict(line=line, station=st, depth_m=round((lo + hi) / 2, 1), depth_min_m=lo,
                                    depth_max_m=hi, article=title, revision=rev,
                                    attribution="line article names the station (range: midpoint)",
                                    quote=s.strip()[:400]))
    return out


def _k(s: str) -> str:
    import unicodedata

    s = re.sub(r"[\W_]+", " ", s)
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower().strip()


def _named_lines(sentence: str) -> list[str]:
    """The lines a sentence names, in order ("la ligne 14", "RER A", "lignes 14 et 15")."""
    found = []
    for m in re.finditer(r"(?:[Ll]ignes? |RER )((?:\d+(?: ?bis)?|[A-E])(?:(?:, | et )(?:\d+|[A-E]))*)\b", sentence):
        for x in re.findall(r"\d+(?: ?bis)?|[A-E]", m[1]):
            x = x.replace(" bis", "B").replace("bis", "B").upper()
            if x not in found:
                found.append(x)
    return found


def main():
    a = articles()
    rows = []
    for title, g in a.groupby("title"):
        got = text_of(title)
        if got is None:
            continue
        text, rev = got
        lines_here = sorted(set(g.line) - {"GPE"}) or ["GPE"]  # an open station's lines, else the GPE list's
        heads: dict[int, list[str]] = {}  # heading level -> the lines it names ("==== Ligne 14 ====")
        section: list[str] = []  # the lines of the nearest heading that names one (a subsection inherits)
        for s in re.split(r"(?<=[.!?])\s+|\n", clean(text)):
            h = re.match(r"\s*(=+)[^=]+=+\s*$", s)
            if h:
                level = len(h[1])
                heads = {k: v for k, v in heads.items() if k < level}
                heads[level] = [x for x in _named_lines(s) if x in set(lines_here)]
                named_heads = [v for k, v in sorted(heads.items()) if v]
                section = named_heads[-1] if named_heads else []
                continue
            if EXCLUDE.search(s):  # a sentence about works, tunnels or shafts ("parois moulées ... 73 mètres")
                continue
            found = [(m, 1) for m in STATES.finditer(s.replace("profondeur de -", "profondeur de "))]
            found += [(m, 1) for m in INFOBOX.finditer(s)]
            found += [(m, -1) for m in HEIGHT.finditer(s) if not EXCLUDE.search(m.group(0)) and not re.search(
                r"pylône|plafond|façade|bâtiment|arbre|tour\b|passerelle", s, re.I)]  # the sentence's subject
            # every metre figure in the sentence: a second one means a comparison or another line ("Abbesses dont
            # les quais sont à 36 m, alors que ceux de la ligne 14 ... 36,7 m")
            depths = set(re.findall(NUM + r" ?(?:m|mètres)\b", s))
            for m, sign in found:
                d = sign * float(next(x for x in m.groups() if x).replace(",", "."))
                named = _named_lines(s)
                if FUTURE.search(s) and lines_here != ["GPE"]:  # a project in an open station's article: not this line
                    targets, how = [named[0] if named else "?"], "future tense: review"
                elif len(depths) > 1 and not named:
                    targets, how = ["/".join(lines_here)], "several depths in the sentence: review"
                elif named:  # the sentence's first named line is its subject
                    targets, how = [named[0]], "sentence names the line"
                elif len(lines_here) == 1:
                    targets, how = lines_here, "article's only line"
                elif len(section) == 1:
                    targets, how = section, "section heading names the line"
                else:
                    targets, how = ["/".join(lines_here)], "ambiguous: review"
                if len(depths) > 1 and named and not re.match(
                        r"(?:Les |Ses |La |Le )?(?:quais|voies|station)[^.]*?ligne " + re.escape(named[0]), s.strip()):
                    how = "several depths in the sentence: review"
                for line in targets:
                    st = g[g.line == line].station.iloc[0] if line in set(g.line) else g.station.iloc[0]
                    rows.append(dict(line=line, station=st, depth_m=d, article=title, revision=rev,
                                     attribution=how, quote=s.strip()[:400]))
    for line, g in a.groupby("line"):
        rows += ranges(line, sorted(set(g.station)))
    v = pd.DataFrame(rows).drop_duplicates(["line", "station", "depth_m", "quote"])
    v.to_csv(ROOT / "results" / "depth" / "wiki_values.csv", index=False)
    print(f"{len(v)} statements from {v.article.nunique()} articles; "
          f"{v.attribution.str.endswith('review').sum()} to review")
    print(v[["line", "station", "depth_m", "attribution"]].to_string(index=False))


if __name__ == "__main__":
    main()
