"""Station depth from documents, line by line: download each station's French Wikipedia article and pull out the
passages about depth, levels and access (NOTES.md 2026-12-17, "Station depth").

    uv run python scripts/depth_docs.py 1 [--refresh]

Also downloads Albert Guillaumes' drawing of each station (stations.albertguillaumes.cat, matched by name in the
site's station list, js/dades.js) to data/raw/depth_docs/guillaumes/: exploded 3D views, levels stacked with
exaggerated spacing, used to count the storeys between the street and each platform. "© Albert Guillaumes", no
licence: consulted and credited, never republished.

The stations come from IDFM's GTFS (station_access.line_stops), in line order. Each article "<name> (métro de
Paris)" is fetched once as wikitext (data/raw/depth_docs/wikipedia/, git-ignored) and searched for depth words.
Writes outputs/depth/line_<line>_passages.md for reading: the depth table itself (results/depth/line_<line>.csv)
is filled by hand from those passages, each figure with its source and quote.
"""

from __future__ import annotations

import argparse
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

import pandas as pd

from idf_transit.config import OUTPUTS, RAW, ROOT
from idf_transit.depth_sources import CABLE, RER, line_stops
from idf_transit.depth_sources import wiki_api as _api
from idf_transit.depth_sources import wiki_fetch as fetch
from idf_transit.depth_sources import wiki_text as text_of
from idf_transit.network import read_gtfs

API = "https://fr.wikipedia.org/w/api.php"
UA = "idf-transit-research/0.1 (station depth study)"
CACHE = RAW / "depth_docs" / "wikipedia"
AG = "http://stations.albertguillaumes.cat"
AG_IMG = "http://estacions.albertguillaumes.cat"  # the images' host
AG_CACHE = RAW / "depth_docs" / "guillaumes"
WORDS = re.compile(r"profond|mètres? sous|m sous|sous la chaussée|sous le sol|sous terre|niveau|escalier|escalator|"
                   r"ascenseur|mezzanine|salle des billets|salle d'échanges|ciel ouvert|tranchée|viaduc|aérien|"
                   r"en surface|demi-tranchée|couverture|voûte|tablier|souterrain|\d+(?:,\d+)? ?m(?:ètres)?\b", re.I)
NAMES = {  # GTFS name -> article title, where "<name> (métro de Paris)" isn't it
    "Quatre Septembre": "Quatre-Septembre (métro de Paris)",
    "Montparnasse Bienvenue": "Montparnasse - Bienvenüe (métro de Paris)",
}
AG_NAMES = {  # GTFS name -> the drawing's station name, where they differ beyond spelling
    "Saint-Michel": "Saint-Michel - Notre Dame - Cluny-La Sorbonne",
    "Saint-Michel Notre-Dame": "Saint-Michel - Notre Dame - Cluny-La Sorbonne",
    "Neuilly - Porte Maillot": "Porte Maillot",
}
RER_TITLES = {  # GTFS name -> the RER station's article, where the usual "Gare de ..." title is another station
    "Luxembourg": "Gare du Luxembourg",
    "Gare de Lyon": "Gare de Paris-Gare-de-Lyon",
    "Gare du Nord": "Gare de Paris-Nord",
    "Gare d'Austerlitz": "Gare de Paris-Austerlitz",
    "Aéroport CDG 1 (Terminal 3) - RER": "Gare de l'aéroport Charles-de-Gaulle 1",
    "Aéroport Charles de Gaulle 2 (Terminal 2)": "Gare de l'aéroport Charles-de-Gaulle 2 TGV",
    "Pont du Garigliano - Hôpital Européen G. Pompidou": "Gare du Pont du Garigliano",
}


def search(name: str, refresh: bool, rer: bool = False) -> str | None:
    """The first "... (métro de Paris)" title Wikipedia's search returns for the station's name, or for an RER
    station the first "Gare ..." title (cached, so the choice is recorded)."""
    tag = "rer_" if rer else ""
    f = CACHE / (f"search_{tag}" + urllib.parse.quote(name, safe="") + ".json")
    if f.exists() and not refresh:
        d = json.loads(f.read_text())
    else:
        what = "gare RER" if rer else "métro de Paris"
        q = urllib.parse.urlencode(dict(action="query", list="search", srsearch=f"{name} {what}",
                                        srlimit=10, format="json", formatversion=2))
        d = _api(q)
        f.write_text(json.dumps(d, ensure_ascii=False))
        time.sleep(2.0)
    for r in d["query"]["search"]:
        if (r["title"].startswith("Gare ") if rer else r["title"].endswith("(métro de Paris)")):
            return r["title"]
    return None


def cable_titles(name: str) -> list[str]:
    """The cable car's station articles: "Valenton (téléphérique d'Île-de-France)"."""
    return [f"{name} (téléphérique d'Île-de-France)"]


def rer_titles(name: str) -> list[str]:
    """Usual French Wikipedia titles of an RER station's article (RER_TITLES first)."""
    if name in RER_TITLES:
        return [RER_TITLES[name]]
    base = re.sub(r" \(.*\)", "", name)
    elided = re.match(r"[AEIOUYÉÈÂÎaeiouyéèâî]", base)
    return [f"Gare d'{base}" if elided else f"Gare de {base}", f"Gare de {base}", f"Gare {base}"]


def passages(text: str) -> list[str]:
    text = re.sub(r"<ref[^>]*/>|<ref[^>]*>.*?</ref>", "", text, flags=re.S)
    text = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]*)\]\]", r"\1", text)
    out = []
    for para in text.split("\n"):
        if para.startswith(("{{", "|", "[[Fichier", "[[File", "*")) and "profond" not in para.lower():
            continue
        for s in re.split(r"(?<=[.!?])\s+", para):
            if WORDS.search(s) and len(s) > 25:
                out.append(s.strip())
    return out


def _key(name: str) -> str:
    import unicodedata

    s = re.sub(r"[\W_]+", " ", name)  # punctuation (dashes, apostrophes) to spaces before folding accents
    s = re.sub(r"[\W_]+", " ", s)  # punctuation (dashes, apostrophes) to spaces before folding accents
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    return urllib.request.urlopen(req, timeout=120).read()


def guillaumes(names: list[str], refresh: bool) -> dict[str, str | None]:
    """GTFS name -> the cached drawing's path (None: not drawn). A station drawn with its neighbours ("Châtelet /
    Châtelet - Les Halles / Les Halles") matches any of its names."""
    idx = AG_CACHE / "dades.js"
    if refresh or not idx.exists():
        AG_CACHE.mkdir(parents=True, exist_ok=True)
        idx.write_bytes(_get(f"{AG}/js/dades.js"))
    s = idx.read_text()
    feats = [f["properties"] for f in json.loads(s[s.index("{"):s.rindex("}") + 1])["features"]]
    paris = {}
    for f in feats:
        if f["carpeta"] == "paris":
            for part in re.split(r" / ", f["estació"]):
                paris.setdefault(_key(part), f)
    out = {}
    for n in names:
        f = paris.get(_key(AG_NAMES.get(n, n))) or paris.get(_key(re.sub(r" \(.*\)", "", n)))
        if f is None:
            out[n] = None
            continue
        dst = AG_CACHE / f["url1"]
        if refresh or not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            try:
                dst.write_bytes(_get(f"{AG_IMG}/img/{f['url1']}"))
            except urllib.error.HTTPError as e:
                out[n] = f"{f['url1']}: HTTP {e.code}"
                continue
            time.sleep(1.0)
        out[n] = str(dst.relative_to(RAW.parent.parent)) + f"  (tags: {f['tags'] or '-'})"
    return out


def gpe_articles(refresh: bool) -> None:
    """Every station on SGP's list (gares_shp): its "<name> (métro de Paris)" article, else the first one Wikipedia's
    search returns (recorded). Passages in outputs/depth/line_GPE_passages.md, for scripts/wiki_depth.py."""
    from idf_transit import scenarios

    out = OUTPUTS / "depth"
    out.mkdir(parents=True, exist_ok=True)
    lines = ["# Grand Paris Express stations: depth passages from French Wikipedia\n"]
    for name in sorted(scenarios.stations().name):
        title, text, rev = text_of(fetch(f"{name} (métro de Paris)", refresh))
        if rev is None:
            found = search(name, refresh)
            if found:
                title, text, rev = text_of(fetch(found, refresh))
        url = "https://fr.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_"))
        lines.append(f"\n## {name}\n\n{url}?oldid={rev}\n" if rev else f"\n## {name}\n\nNO ARTICLE\n")
        lines += [f"- {s}" for s in passages(text)]
        print(f"{name}: {title} {'missing' if rev is None else len(text)}")
    (out / "line_GPE_passages.md").write_text("\n".join(lines) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("line")
    ap.add_argument("--refresh", action="store_true")
    a = ap.parse_args()
    if a.line == "GPE":  # the Grand Paris Express stations on SGP's list, unopened ones included
        return gpe_articles(a.refresh)
    st = line_stops([a.line])
    names = read_gtfs("stops.txt", usecols=["stop_id", "stop_name"]).set_index("stop_id").stop_name
    # the longest trip's stations in order, then every other branch's (line 7 to Villejuif, line 13 to Asnières)
    trips = st.sort_values("stop_sequence").groupby("trip_id").stop_id.apply(lambda x: list(x.map(names)))
    order = []
    for seq in sorted(trips, key=len, reverse=True):
        order += [n for n in seq if n not in order]
    rer = a.line in RER
    if rer:  # only the underground stations (scripts/rer_underground.py), on every branch
        u = pd.read_csv(ROOT / "results" / "depth" / "rer_underground.csv")
        under = u[(u.line == a.line) & (u.underground == True)].station
        order = [n for n in dict.fromkeys(st.stop_id.map(names)) if n in set(under)]
    out = OUTPUTS / "depth"
    out.mkdir(parents=True, exist_ok=True)
    lines = [f"# Line {a.line}: depth passages from French Wikipedia\n"]
    cable = a.line in CABLE
    if cable:  # the line's own article too: it describes the stations (heights, lifts)
        t0, x0, r0 = text_of(fetch("Ligne 1 du téléphérique d'Île-de-France", a.refresh))
        url0 = "https://fr.wikipedia.org/wiki/" + urllib.parse.quote(t0.replace(" ", "_"))
        lines.append(f"\n## (line article)\n\n{url0}?oldid={r0}\n")
        lines += [f"- {s}" for s in passages(x0)]
    for name in order:
        if rer or cable:
            title, text, rev = "", "", None
            for t in (cable_titles(name) if cable else rer_titles(name)):
                title, text, rev = text_of(fetch(t, a.refresh))
                if rev is not None:
                    break
            if rev is None and rer:
                found = search(name, a.refresh, rer=True)
                if found:
                    title, text, rev = text_of(fetch(found, a.refresh))
            url = "https://fr.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_"))
            lines.append(f"\n## {name}\n\n{url}?oldid={rev}\n" if rev else f"\n## {name}\n\nNO ARTICLE\n")
            lines += [f"- {s}" for s in passages(text)]
            print(f"{name}: {title} {'missing' if rev is None else len(text)}")
            continue
        title, text, rev = text_of(fetch(NAMES.get(name, f"{name} (métro de Paris)"), a.refresh))
        if rev is None and "(" in name:  # "Saint-Paul (Le Marais)": the article drops the parenthesis
            title, text, rev = text_of(fetch(re.sub(r" \(.*\)", "", name) + " (métro de Paris)", a.refresh))
        if rev is None:  # spelled differently: Wikipedia's search, first "(métro de Paris)" title (recorded)
            found = search(name, a.refresh)
            if found:
                title, text, rev = text_of(fetch(found, a.refresh))
        url = "https://fr.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_"))
        lines.append(f"\n## {name}\n\n{url}?oldid={rev}\n" if rev else f"\n## {name}\n\nNO ARTICLE: {title}\n")
        lines += [f"- {s}" for s in passages(text)]
        print(f"{name}: {title} {'missing' if rev is None else len(text)}")
    (out / f"line_{a.line}_passages.md").write_text("\n".join(lines) + "\n")
    for n, f in guillaumes(order, a.refresh).items():
        print(f"drawing  {n}: {f or 'NOT DRAWN'}")


if __name__ == "__main__":
    main()
