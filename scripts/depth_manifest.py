"""The documents behind the station depth tables, pinned (results/depth/README.md).

    uv run python scripts/depth_manifest.py

Lists every file in data/raw/depth_docs/, and the PDFs in Bibliography/ (by name, their folders can change: "Bibliography/**/name"),
with where it came from (URL, Wikipedia revision), its size, SHA-256 and the date it was retrieved (the file's modification time), in results/depth/documents.csv. Another reader fetching
the same URLs (Wikipedia: the same revision ids) can check they hold the same bytes before redoing the extraction
or the drawing readings.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import unicodedata
import urllib.parse
from pathlib import Path

import pandas as pd

from idf_transit import documents
from idf_transit.config import RAW, ROOT
from idf_transit.depth_sources import GPE_DOCS, RER_DOCS

DOCS = RAW / "depth_docs"
CONSULTED = {  # read while searching, no value taken from them (the station pages give newer figures)
    "sgp_l15est_dossierinfo_2016.pdf": "https://www.leperreux94.fr/ckfinder/userfiles/files/SGP_L15Est_DossierInfo-EXE-160510.pdf",
    "epaps_dp_ligne18_2018.pdf": "https://dialogue.epaps.fr/wp-content/uploads/2018/12/Dossier-de-presse-Ligne-18.pdf",
    "epaps_plaquette_ligne18_2021.pdf": "https://epa-paris-saclay.fr/wp-content/uploads/2021/08/210416_Q3_PLAQUETTE_LIGNE18_EXE-WEB.pdf",
    "pvm_plaquette_noisy_champs.pdf": "https://www.agglo-pvm.fr/fileadmin/Pratique/Travaux/Grand_Paris_Express/Plaquette_gare_Noisy_Champs.pdf",
    "sgp_mag2_l16.pdf": "https://www.grandparisexpress.fr/sites/default/files/2024-03/37826%20SGP%20MAG%202_L16_web.pdf",
    "sgp_157428.pdf": "https://www.grandparisexpress.fr/sites/default/files/2023-02/157428-lrtq0d0mip.pdf",
}

READ = {  # figures read by eye, the values in results/depth/estimates.csv
    "rgcf_1935_05_ligne_11.pdf": ("rgcf_1935_ligne_11", "https://jonroma.net/media/signaling/articles/rgcf/Re"
                                  "vue%20ge%CC%81ne%CC%81rale%20des%20chemins%20de%20fer.%20Chemin%20de%20fe"
                                  "r%20me%CC%81tropolitain%20de%20Paris.%20L%27e%CC%81quipement%20de%20la%20li"
                                  "gne%20n%C2%B0%2011%20de%20la%20Place%20du%20Cha%CC%82telet%20a%CC%80%20la%20Porte%20des%20Lilas.%20FAUCONNIER.%201935-05.pdf"),
}


def origin(f: Path) -> tuple[str, str]:
    """(kind, URL) of a cached document."""
    if f.suffix == ".pdf":
        return pdf_origin(f)
    rel = f.relative_to(DOCS).as_posix()
    if rel.startswith("wikipedia/"):
        if f.name.startswith("search_"):
            return "wikipedia search", "https://fr.wikipedia.org/w/api.php?action=query&list=search&srsearch=" + \
                urllib.parse.quote(urllib.parse.unquote(f.stem[7:]) + " métro de Paris")
        d = json.loads(f.read_text())
        p = d["query"]["pages"][0]
        if p.get("missing"):
            return "wikipedia (missing)", ""
        return "wikipedia revision", f"https://fr.wikipedia.org/w/index.php?oldid={p['revisions'][0]['revid']}"
    if rel.startswith("guillaumes/"):
        if f.name == "dades.js":
            return "drawings index", "http://stations.albertguillaumes.cat/js/dades.js"
        if rel.startswith("guillaumes/3d/"):
            return "3D model", "http://stations.albertguillaumes.cat/3d/" + f.name
        return "drawing", "http://estacions.albertguillaumes.cat/img/" + rel.split("/", 1)[1]
    if rel.startswith("gpe/pages/"):
        from idf_transit.depth_sources import page_url

        return "SGP station page", page_url(f)
    return "derived", ""


def pdf_origin(f: Path) -> tuple[str, str]:
    """(kind, URL) of a PDF in Bibliography/."""
    name = unicodedata.normalize("NFC", f.name)
    for d in [*RER_DOCS, *GPE_DOCS]:
        if d.get("file") == name:
            return d["id"], d["url"]
    if name in READ:
        return READ[name]
    if name in CONSULTED:
        return "consulted, no value used", CONSULTED[name]
    return "SGP leaflet", "https://www.grandparisexpress.fr/ (linked from the station page): " + name


def pdfs() -> list[Path]:
    """Those the depth tables rest on, and SGP's station leaflets. The rest of Bibliography/ has nothing to do with depths."""
    named = [f for n in dict.fromkeys([*(d["file"] for d in [*RER_DOCS, *GPE_DOCS] if d.get("file")), *READ, *CONSULTED]) if (f := documents.find(n))]
    leaflets = [f for f in (documents.FOLDER / documents.PLACE["leaflets"]).glob("*.pdf") if f not in named]
    return sorted([*named, *leaflets], key=lambda f: f.name)


def main():
    rows = []
    for f in [*pdfs(), *sorted(DOCS.rglob("*"))]:
        if not f.is_file() or f.suffix == ".txt":  # .txt: pdftotext output, derived
            continue
        kind, url = origin(f)
        b = f.read_bytes()
        path = f"Bibliography/**/{f.name}" if f.suffix == ".pdf" else f.relative_to(RAW.parent.parent).as_posix()
        rows.append(dict(path=path, kind=kind, url=url, bytes=len(b),
                         sha256=hashlib.sha256(b).hexdigest(),
                         retrieved=dt.datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m-%d")))
    m = pd.DataFrame(rows)
    m.to_csv(ROOT / "results" / "depth" / "documents.csv", index=False)
    print(m.kind.value_counts().to_string())


if __name__ == "__main__":
    main()
