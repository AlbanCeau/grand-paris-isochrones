"""The RER E to Mantes-la-Jolie in 2027 (ticket #73, NOTES.md RE1): corrections/rer_e_2027.csv, extracted again from its sources.

    uv run python scripts/rer_e_sources.py           # check the table against the documents
    uv run python scripts/rer_e_sources.py --write   # write it

- Trains an hour and stops: Île-de-France Mobilités, line J committee of 2026-06-26, pages 30 to 32 ("Plan de transport 2027
  RER E / J5"). The pages are pictures: a dot per stop, a column per station. The dots are found by their colour and set
  on the columns by their position. The columns' names (COLUMNS) and the trains an hour (PLANS) are written on the
  picture and read by eye: the page of each is in the table.
- What the text says (QUOTES) is looked for word for word in the two documents.
- Peak hours: the document names the peaks without their hours. Infosyvelines, 2026-12-05, gives them for Houilles.
  The document shows the morning only: the evening is its mirror image, as Infosyvelines says.

The two PDFs are IDFM's (URLS). Its site refuses automated downloads: save them from a browser into Bibliography/, in any folder.
"""

import argparse
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
from PIL import Image
from scipy import ndimage

from idf_transit import documents
from idf_transit.config import ROOT

TABLE = ROOT / "corrections" / "rer_e_2027.csv"
MEDIA = "https://www.iledefrance-mobilites.fr/medias/portail-idfm/"
FILES = {"J": ("P10MBpbwrOdapzAG_*.pdf", MEDIA + "P10MBpbwrOdapzAG_20260626_SupportComit%C3%A9deligneJ_v20260626.pdf"),
         "E": ("H-oaVhdINw8A5S0B_*.pdf", MEDIA + "H-oaVhdINw8A5S0B_Comit%C3%A9ligneRERE24_06_2026.pdf")}
# "Le matin, entre 6h et 9h, Houilles compte 3 RER E par heure vers La Défense et Paris, et 2 par heure dans l'autre sens. Le
# soir, entre 17h et 20h, c'est l'inverse"
ARTICLE = "https://www.infosyvelines.fr/articles/houilles-rer-remplace-ligne-fevrier-2027-qui-change"
QUOTES = [("J", 21, "Les trains J5 Paris St-Lazare-Mantes la Jolie via Poissy sont remplacés par des missions RER E Chelles-Mantes"),
          ("J", 21, "les trains les Mureaux restant exploités par la ligne J (sans changement d’offre)"),
          ("J", 21, "Tous les trains seront directs entre Paris et Mantes"),
          ("J", 29, "3 trains traversant par heure Chelles – Mantes (semi -direct à l’ouest en pointe / omnibus en hors pointe)"),
          ("J", 29, "5 trains par heure Chelles – Nanterre (1 hors pointe)"),
          ("E", 15, "3 trains traversants par heure"),
          ("J", 33, "Un renforcement de l’offre avec 6 trains par heure vers Mantes-la-Jolie"),
          ("J", 26, "22 trains dans le tunnel, 6 trains en pointe à Mantes"),
          ("J", 29, "3 trains par heure PSL • Une desserte PSL – Les Mureaux en pointe"),
          ("J", 29, "assurée en NAT par Ligne J jusqu’à mi 2029"),
          ("E", 17, "La mise en place d’une ligne en recouvrement")]
# rer-eole.fr, "Les points clés du projet", read on 2026-12-24: "La nouvelle Ligne E du RER comprendra une branche Est
# « Chelles-Tournan/ Nanterre la Folie » et une branche Ouest « Mantes-La-Jolie / Rosa Parks » mise en service dans un second
# temps." So the six trains of 2030 run between Mantes and Rosa Parks, over the sixteen that turn at Nanterre.
OVERLAY = "https://www.rer-eole.fr/les-points-cles-du-projet/"
# the columns of the three pictures, west to east, by the names of IDFM's feed where the RER E's Mantes trains can stop
COLUMNS = ["Vernon", "Bonnières", "Rosny-sur-Seine", "Mantes-la-Jolie", "Mantes Station", "Épône - Mézières",
           "Aubergenville Élisabethville", "Les Mureaux", "Les Clairières de Verneuil", "Vernouillet - Verneuil",
           "Villennes-sur-Seine", "Poissy", "Houilles - Carrières-sur-Seine", "Nanterre-La-Folie"]
WEST = COLUMNS[3:13]
# picture (page): trains of the table (name, direction, period, trains an hour as written on the picture)
PLANS = {31: [("peak", "to Paris", "06:00-09:00", 3)], 32: [("counter-peak", "from Paris", "06:00-09:00", 2)],
         30: [("off-peak", "to Paris", "", 3), ("off-peak", "from Paris", "", 3)]}
EVENING = {("peak", "to Paris"): ("peak", "from Paris"), ("counter-peak", "from Paris"): ("counter-peak", "to Paris")}
ORANGE, GREEN = (237, 114, 49), (0, 176, 80)


def text(pdf: Path, page: int) -> str:
    t = subprocess.run(["pdftotext", "-f", str(page), "-l", str(page), str(pdf), "-"], capture_output=True, text=True, check=True).stdout
    return re.sub(r"\s+", " ", t)


def dots(im: np.ndarray, colour, tol: int = 40) -> list[tuple[float, float]]:
    """The centres (x, y) of the round marks of a colour, about 15 pixels wide at 130 dpi."""
    lab, n = ndimage.label((np.abs(im.astype(int) - colour).max(axis=2) <= tol))
    out = []
    for s in ndimage.find_objects(lab):
        h, w = s[0].stop - s[0].start, s[1].stop - s[1].start
        if 11 <= h <= 20 and 11 <= w <= 20:
            out.append(((s[1].start + s[1].stop) / 2, (s[0].start + s[0].stop) / 2))
    return sorted(out)


def stops_of(pdf: Path, page: int) -> list[str]:
    """The stations west of Nanterre where the Mantes trains stop, from the picture of a page."""
    with tempfile.TemporaryDirectory() as d:
        subprocess.run(["pdftoppm", "-r", "130", "-f", str(page), "-l", str(page), "-png", str(pdf), f"{d}/p"], check=True)
        im = np.asarray(Image.open(next(Path(d).glob("p*.png"))).convert("RGB"))
    found = dots(im, ORANGE)
    top = min(y for _, y in found)
    row = [x for x, y in found if y - top < 8]  # the Mantes trains: the picture's first row
    first = min(x for x, y in dots(im, GREEN) if y > top)  # Vernon, the first column
    pitch = np.median(np.diff(row))
    at = [(x - first) / pitch for x in row]
    assert max(abs(a - round(a)) for a in at) < 0.3, (page, at)
    names = [COLUMNS[round(a)] for a in at if round(a) < len(COLUMNS)]
    assert names[0] == "Mantes-la-Jolie" and names[-1] == "Nanterre-La-Folie", names
    return names[:-1]


def table() -> pd.DataFrame:
    pdfs = {}
    for k, (pattern, url) in FILES.items():
        if not (pdf := documents.find(pattern)):
            sys.exit(f"missing in Bibliography: {pattern} ({url})")
        pdfs[k] = pdf
    squash = lambda s: re.sub(r"[\s-]+", "", s)
    for k, page, quote in QUOTES:
        if squash(quote) not in squash(text(pdfs[k], page)):
            sys.exit(f"not found on page {page} of {pdfs[k].name}: {quote}")
    rows = []
    for page, trains in PLANS.items():
        stops = " > ".join(stops_of(pdfs["J"], page))
        for kind, direction, hours, n in trains:
            src = f"IDFM, comité de ligne J, 2026-06-26, p. {page} (picture)"
            rows.append((kind, direction, hours, n, stops, src, FILES["J"][1]))
            if (kind, direction) in EVENING:
                k2, d2 = EVENING[kind, direction]
                rows.append((k2, d2, "17:00-20:00", n, stops, src + ", mirrored for the evening (Infosyvelines, 2026-12-05)", ARTICLE))
    rows = [(2027, "Chelles - Gournay", *r) for r in rows]
    # from the 2030 timetable: six at the peaks. The stops are not published: half with the peak trains' of 2027, half at every
    # stop, in place of line J's Les Mureaux trains (the maintainer, 2026-12-24). The rest of the day: as in 2027.
    every = next(r[6] for r in rows if r[2] == "off-peak")
    src = "IDFM, comité de ligne J, 2026-06-26, p. 33 (6 trains an hour). Stops: an assumption"
    for r in [r for r in rows if r[0] == 2027]:
        if r[2] == "peak":
            rows += [(2030, "Rosa Parks", "peak", r[3], r[4], 3, stops, src, OVERLAY) for stops in (r[6], every)]
        else:
            rows.append((2030, *r[1:7], r[7] + ". Kept from 2027", r[8]))
    return pd.DataFrame(rows, columns=["timetable", "east_end", "train", "direction", "hours_at_houilles", "trains_per_hour",
                                       "stops_west_to_east", "source", "url"])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    t = table()
    if a.write:
        t.to_csv(TABLE, index=False)
        print("written", TABLE.relative_to(ROOT))
    else:
        old = pd.read_csv(TABLE, keep_default_na=False)
        print("the table is as extracted" if old.astype(str).equals(t.astype(str)) else "DIFFERENT from the table")
    print(t.drop(columns=["source", "url"]).to_string())


if __name__ == "__main__":
    main()
