"""The stations opened beside the Grand Paris Express's (NOTES.md 2026-12-30): corrections/new_stops.csv, extracted again from its sources.

    uv run python scripts/new_stop_sources.py            # check the table against the documents
    uv run python scripts/new_stop_sources.py --write    # write it

The two PDFs (REGION, REVIEW) go in Bibliography/, in any folder: save them from a browser, the Région's site refuses automated downloads.

A value is read from its quote, and the quote is looked for word for word on its page. The change with line 15 (4 min 30) isn't here:
it is in the Société du Grand Paris's own table (scenarios.sgp_transfers).
"""

import argparse
import re
import subprocess
import sys

import pandas as pd

from idf_transit import documents
from idf_transit.config import ROOT

TABLE = ROOT / "corrections" / "new_stops.csv"
REGION = ("Région Île-de-France, délibération CP 2025-213, 25 September 2025", "https://www.iledefrance.fr/actes/deliberations/CP2025-213DEL.pdf")
REVIEW = ("Contre-expertise de l'évaluation socio-économique du projet de la gare nouvelle de Bry - Villiers - Champigny, Commissariat général à "
          "l'investissement, 6 December 2017",
          "https://info.gouv.fr/upload/media/organization/0001/01/sites_default_files_contenu_piece-jointe_2021_04_rapport_ce_bvc.pdf")
LINES = {"ligne E du RER": "E", "ligne P du Transilien": "P"}
# station, fact, document, page of the PDF, quote, how the value is read from it. "pièce G": the public inquiry's file, Île-de-France
# Mobilités' study. SNCF Réseau's, same page: "une perte de temps de parcours en absolu de 1 mn 32"
FACTS = [
    ("GA09", "lines", REGION, 8, "un nouvel arrêt sur le réseau ferré national (RFN) pour les trains de la ligne E du RER (branches Sud) et ceux de la ligne P du "
     "Transilien (branches sud Provins et Coulommiers)", lambda q: " ".join(v for k, v in LINES.items() if k in q)),
    ("GA09", "opens", REGION, 52, "La mise en service de la gare et de la troisième voie du projet RER E Est+ est prévue pour fin 2030",
     lambda q: re.search(r"fin (20\d\d)", q)[1]),
    ("GA09", "extra_s", REVIEW, 35, "Les utilisateurs des lignes E et P qui passent à BVC sans s’arrêter voient leur temps de parcours augmenter de 1 mn 40 s en "
     "moyenne dans la pièce G", lambda q: str(60 * int((m := re.search(r"(\d+) mn (\d+) s", q))[1]) + int(m[2]))),
]


def table() -> pd.DataFrame:
    text = {}
    for _, url in {REGION, REVIEW}:
        if not (pdf := documents.find(name := url.rsplit("/", 1)[1])):
            sys.exit(f"missing in Bibliography: {name} ({url})")
        text[url] = subprocess.run(["pdftotext", str(pdf), "-"], capture_output=True, text=True, check=True).stdout.split("\f")
    squash = lambda s: re.sub(r"\s+", "", s)  # noqa: E731
    rows = []
    for station, fact, (document, url), page, quote, value in FACTS:
        if squash(quote) not in squash(text[url][page - 1]):
            sys.exit(f"not found on page {page} of {url}: {quote}")
        rows.append((station, fact, value(quote), document, url, page, quote))
    return pd.DataFrame(rows, columns=["station_code", "fact", "value", "document", "url", "page", "quote"])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    t = table()
    if a.write:
        t.to_csv(TABLE, index=False)
        print("written", TABLE.relative_to(ROOT))
    else:
        old = pd.read_csv(TABLE, dtype=str)
        print("the table is as extracted" if old.equals(t.astype(str)) else "DIFFERENT from the table")
    print(t[["station_code", "fact", "value", "page"]].to_string())


if __name__ == "__main__":
    main()
