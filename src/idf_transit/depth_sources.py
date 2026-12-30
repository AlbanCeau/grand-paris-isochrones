"""Shared helpers of the station depth scripts (scripts/depth_docs.py, wiki_depth.py, gpe_depth.py, rer_depth.py,
station_access.py and those that read their outputs): each line's stop points, the French Wikipedia cache, the
page-to-text of SGP's station pages and the document lists. Scripts don't import each other (tests/test_scripts.py),
so what several of them use lives here."""

from __future__ import annotations

import html
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

import pandas as pd

from .config import RAW
from .network import gtfs_path, read_gtfs

RER = {"A", "B", "C", "D", "E"}
CABLE = {"C1"}  # the Câble C1 aerial lift (route type 6)


def line_stops(lines: list[str]) -> pd.DataFrame:
    """line, stop_id, stop_sequence, trip_id: each line's stop points, from one pass over stop_times. Metro lines
    by number (route type 1), RER lines by letter (route type 2), the cable car C1 (route type 6)."""
    ro = read_gtfs("routes.txt")
    ro = ro[(ro.route_type == "1") & ro.route_short_name.isin(set(lines) - RER - CABLE)
            | (ro.route_type == "2") & ro.route_short_name.isin(set(lines) & RER)
            | (ro.route_type == "6") & ro.route_short_name.isin(set(lines) & CABLE)]
    tr = read_gtfs("trips.txt", usecols=["trip_id", "route_id"]).merge(ro[["route_id", "route_short_name"]])
    line_of = tr.set_index("trip_id").route_short_name
    out = []
    with zipfile.ZipFile(gtfs_path()) as zf, zf.open("stop_times.txt") as f:
        for ch in pd.read_csv(f, dtype=str, usecols=["trip_id", "stop_id", "stop_sequence"], chunksize=2_000_000):
            ch = ch[ch.trip_id.isin(line_of.index)]
            out.append(ch.assign(line=ch.trip_id.map(line_of)))
    st = pd.concat(out)
    st["stop_sequence"] = st.stop_sequence.astype(int)
    return st


# --- French Wikipedia, one revision per article cached in data/raw/depth_docs/wikipedia/ -----------------------

WIKI_API = "https://fr.wikipedia.org/w/api.php"
UA = "idf-transit-research/0.1 (station depth study)"
WIKI_CACHE = RAW / "depth_docs" / "wikipedia"


def wiki_api(query: str) -> dict:
    """One Wikipedia API call, waiting and retrying when asked to slow down (HTTP 429)."""
    req = urllib.request.Request(f"{WIKI_API}?{query}", headers={"User-Agent": UA})
    for attempt in range(6):
        try:
            return json.loads(urllib.request.urlopen(req, timeout=60).read())
        except urllib.error.HTTPError as e:
            if e.code != 429 or attempt == 5:
                raise
            time.sleep(int(e.headers.get("Retry-After") or 0) or 10 * (attempt + 1))
    raise RuntimeError("unreachable")


def wiki_fetch(title: str, refresh: bool) -> dict:
    """The article's API answer (wikitext of its current revision), from the cache unless ``refresh``."""
    f = WIKI_CACHE / (urllib.parse.quote(title, safe="") + ".json")
    if f.exists() and not refresh:
        return json.loads(f.read_text())
    q = urllib.parse.urlencode(dict(action="query", titles=title, prop="revisions", rvprop="content|ids|timestamp",
                                    rvslots="main", redirects=1, format="json", formatversion=2))
    d = wiki_api(q)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(d, ensure_ascii=False))
    time.sleep(2.0)
    return d


def wiki_text(d: dict) -> tuple[str, str, int | None]:
    """title, wikitext, revision of an API answer (revision None when the article is missing)."""
    p = d["query"]["pages"][0]
    if p.get("missing"):
        return p["title"], "", None
    r = p["revisions"][0]
    return p["title"], r["slots"]["main"]["content"], r["revid"]


def wiki_cached(title: str) -> tuple[str, int] | None:
    """wikitext, revision of a cached article, None when not cached or missing (no download)."""
    f = WIKI_CACHE / (urllib.parse.quote(title, safe="") + ".json")
    if not f.exists():
        return None
    p = json.loads(f.read_text())["query"]["pages"][0]
    if p.get("missing"):
        return None
    r = p["revisions"][0]
    return r["slots"]["main"]["content"], r["revid"]


def wiki_clean(text: str) -> str:
    """Wikitext to plain sentences: references dropped, links and {{unité|36,7|mètres}} templates read."""
    t = re.sub(r"<ref[^>]*/>|<ref[^>]*>.*?</ref>", "", text, flags=re.S)
    t = re.sub(r"\{\{\s*[Uu]nité\s*\|\s*([\d,. ]+?)\s*\|\s*([^}|]+?)\s*\}\}", r"\1 \2", t)
    t = re.sub(r"\{\{\s*[Uu]nité\s*\|\s*([^}|]+?)\s*\}\}", r"\1", t)
    t = re.sub(r"\{\{\s*(?:nobr|Nobr|nombre|date-?|Date-?)\s*\|([^}]*)\}\}", lambda m: m[1].replace("|", " "), t)
    t = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]*)\]\]", r"\1", t)
    t = t.replace("&nbsp;", " ").replace(" ", " ")
    return t


def html_text(page: str) -> str:
    """An HTML page (SGP's station pages) as one line of text: scripts and styles dropped, tags as spaces."""
    t = re.sub(r"<script.*?</script>|<style.*?</style>", "", page, flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", t)))


# --- documents read for depths: RER (scripts/rer_depth.py), Grand Paris Express (scripts/gpe_depth.py) ---------

RER_DOCS = [
    dict(id="ae_2011_83_les_halles", date="2012-02-08", file="ae_008100_les_halles.pdf",
         url="https://www.igedd.developpement-durable.gouv.fr/IMG/pdf/008100-01_avis-delibere_ae_cle12f912.pdf",
         title="Autorité environnementale, avis délibéré n° Ae 2011-83 (CGEDD 008100-01), radiers drainants et "
               "ouvrages souterrains de la station Châtelet-les-Halles",
         station="Châtelet - Les Halles",
         # "six niveaux, numérotés de 0 en surface (+35 NGF) jusqu'à -5 pour la salle des quais des lignes A, B et D
         # du RER (+12,50 NGF)": street and platform elevations (NGF), the platforms' level number
         rx=r"numérotés de 0 en surface \(\+(?P<street>[\d,]+) NGF.*?jusqu.à -(?P<levels>\d+) pour la salle des quais "
            r"des lignes ?(?P<lines>[A-E](?:, ?[A-E])*(?: et [A-E])?) du RER \(\+(?P<platform>[\d,]+) NGF\)"),
    # metro, the depth stated as such ("depth"), newest document first (depth.station_depths takes the first)
    dict(id="ratp_l12_dossier_presse_2022", date="2022-05-31", file="ratp_l12_dossier_presse_2022.pdf", line="12",
         url="https://www.drieat.ile-de-france.developpement-durable.gouv.fr/IMG/pdf/"
             "20220531_ratp__dp_la_ligne_12_rejoint_le_coeur_d_aubervilliers.pdf",
         title="RATP, dossier de presse, La ligne 12 rejoint le centre-ville d'Aubervilliers",
         station="Aimé Césaire",  # the figures of "Zoom sur la station Aimé Césaire"
         rx=r"5 500 m² de surface de plancher (?P<depth>\d+) mètres de profondeur"),
    dict(id="stif_l12_depliant_2015", date="2015-05-13", file="Dépliant-Générique_ligne_12.pdf", line="12",
         url="https://www.iledefrance-mobilites.fr/medias/portail-idfm/"
             "19e2281a-1188-4bc1-80be-a2aefef70d4a_D%C3%A9pliant-G%C3%A9n%C3%A9rique.pdf",
         title="STIF (Île-de-France Mobilités) et RATP, dépliant du prolongement de la ligne 12 à Aubervilliers",
         station="Aimé Césaire",  # pdftotext runs the drawing's figures together: "de 120 22 mètres deprofondeur"
         rx=r"Aimé Césaire \d+ voyageurs ?attendus par ?jour de 120 (?P<depth>\d+) mètres de ?profondeur"),
    dict(id="stif_l12_depliant_2015", date="2015-05-13", file="Dépliant-Générique_ligne_12.pdf", line="12",
         url="https://www.iledefrance-mobilites.fr/medias/portail-idfm/"
             "19e2281a-1188-4bc1-80be-a2aefef70d4a_D%C3%A9pliant-G%C3%A9n%C3%A9rique.pdf",
         title="STIF (Île-de-France Mobilités) et RATP, dépliant du prolongement de la ligne 12 à Aubervilliers",
         station="Mairie d'Aubervilliers",  # the figures of its drawing: 220 m long, 20 m deep
         rx=r"220 (?P<depth>\d+) mètres de ?profondeur"),
]

# newest first: the choice takes the first document that states a value for a (line, station)
GPE_DOCS = [
    dict(id="sgp_station_pages", date="2026-12-17", kind="pages", line=None,
         url="https://www.grandparisexpress.fr/<ligne>/<gare> (retrieved by scripts/gpe_depth_pages.py)",
         title="Société des grands projets, station web pages"),
    dict(id="wikipedia", date="2026-12-17", kind="wikipedia", line=None,
         url="https://fr.wikipedia.org/w/index.php?oldid=<revision> (results/depth/wiki_values.csv)",
         title="French Wikipedia station articles (scripts/wiki_depth.py, one revision each)"),
    dict(id="sgp_l15o_nlf_leaflet", date="2025-06-25", kind="pdf", line="15", file="250625_L15O_NLF_FasciculeA5_Gare_BDpap.pdf",
         url="https://www.grandparisexpress.fr/sites/default/files/2026-01/250625_L15O_NLF_FasciculeA5_Gare_BDpap.pdf",
         title="SGP, gare Nanterre La Folie, fascicule", station="Nanterre La Folie"),
    dict(id="sgp_l15o_def_leaflet", date="2025-06-25", kind="pdf", line="15", file="250625_L15O_DEF_FasciculeGareA5_BDpap.pdf",
         url="https://www.grandparisexpress.fr/sites/default/files/2025-07/250625_L15O_DEF_FasciculeGareA5_BDpap.pdf",
         title="SGP, gare La Défense, fascicule", station="La Défense"),
    dict(id="sgp_l15o_rsm_leaflet", date="2025-01-23", kind="pdf", line="15", file="250123_L15O_RSM_Fascicule A5_gare_EXE PAP.pdf",
         url="https://www.grandparisexpress.fr/sites/default/files/2025-12/250123_L15O_RSM_Fascicule%20A5_gare_EXE%20PAP.pdf",
         title="SGP, gare Rueil - Suresnes Mont-Valérien, fascicule", station="Rueil - Suresnes Mont-Valérien"),
    dict(id="nge_l15o_press_kit", date="2024-05-30", kind="pdf", line="15", file="nge_dp_marche_ligne15ouest.pdf",
         url="https://www.nge.fr/app/uploads/2024/05/DP_MARCHE_LIGNE15OUEST.pdf",
         title="NGE, Webuild, Equans, dossier de presse, marché ligne 15 Ouest"),
    dict(id="sgp_l18_portfolio", date="2021-01-01", kind="pdf", line="18", file="SGP_PORTFOLIO-DES-GARES L18_2021.pdf",
         url="https://www.iledefrance-mobilites.fr/medias/portail-idfm/1c442d6f-3321-4a0f-b89f-37192e1efb41_SGP_PORTFOLIO-DES-GARES+L18_2021.pdf",
         title="SGP, portfolio des gares, ligne 18 (2021)",
         manual="behind IDFM's Cloudflare check: to download in a browser"),
    dict(id="sgp_l15s_press_kit", date="2017-03-01", kind="pdf", line="15", file="sgp_75220.pdf",
         url="https://media-mediatheque.sgp.fr/medias/domain12814/media499/75220-1ja4i42cxr.pdf",
         title="SGP, La Ligne 15 Sud, dossier de presse (mars 2017)", attribution="toc"),
]


def page_url(f) -> str:
    """A cached SGP station page's address, from its canonical link (the path holds the line: /ligne-15-sud/...)."""
    m = re.search(r'<link rel="canonical" href="([^"]+)"', Path(f).read_text(errors="ignore"))
    return m[1] if m else f"https://www.grandparisexpress.fr/{Path(f).stem}"
