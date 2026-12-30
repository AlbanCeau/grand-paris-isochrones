"""RATP's station guides ("Guide des stations pour tous", livrets par station, Mission Accessibilité, 2022): what each
station page says about step-free access and depth, one row per station, with its booklet and page.

    uv run python scripts/ratp_booklets.py

Input: the PDFs in Bibliography/ (idf_transit.documents), under their names on RATP's asset server
(https://assets-web.bonjour-ratp.fr/<file name>). The server refuses scripts (a bot check), so they are downloaded by
hand in a browser. Found for metro lines 1, 2, 4, 6, 8, 9, 10, 12, 14 and RER A and B (2026-12-21). None was found
for lines 3, 3 bis, 5, 7, 7 bis, 11 and 13 (the user: likely lines with no step-free station).

Each PDF page is one station, as a list of captioned icons. Read from the captions (the booklets' own glossary):
- ``wheelchair_lifts``: "Ascenseurs personnes en fauteuil" (lifts left first to wheelchair users), as opposed to plain
  "Ascenseurs" (lifts a wheelchair can't use, ``other_lifts``);
- ``level_platform``: "Accès de plain-pied au quai";
- ``train``: "autonomous" ("Accès en toute autonomie au train"), "agent" ("Accès au train avec l'aide d'un agent", the
  ramp), "level" ("Accès au train de plain-pied"), or "";
- ``stairs``: "stairs" (only stairs) or "escalators" (stairs and escalators);
- ``depth_class``: "shallow" ("peu profonde": under 6 m from the street to the platform), "medium" ("de moyenne
  profondeur": 6 to 7.5 m), "deep" ("très profonde": over 7.5 m), or "" (not given, as at most stations with
  escalators), ``floors``: the "équivalent à N étages" some deep stations give;
- ``step_free``: wheelchair lifts or level access to the platform, and a way onto the train.

Writes corrections/ratp_booklets.csv.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pandas as pd

from idf_transit import documents

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "corrections" / "ratp_booklets.csv"
URL = "https://assets-web.bonjour-ratp.fr/"
DEPTH_M = {"shallow": (0.0, 6.0), "medium": (6.0, 7.5), "deep": (7.5, None)}  # the booklets' glossary


def line_of(name: str) -> str:
    m = re.match(r"(?:Site_)?(RER_[AB]|L\d+)_Livret", name)
    if not m:
        raise ValueError(f"not a station booklet: {name}")
    return m.group(1).replace("RER_", "").lstrip("L")


def pages(pdf: Path) -> list[str]:
    n = int(re.search(r"Pages:\s+(\d+)", subprocess.run(["pdfinfo", str(pdf)], capture_output=True, text=True,
                                                         check=True).stdout).group(1))
    return [subprocess.run(["pdftotext", "-f", str(p), "-l", str(p), str(pdf), "-"], capture_output=True, text=True,
                           check=True).stdout for p in range(1, n + 1)]


def station(text: str) -> dict | None:
    """One station page, or None for the cover, contents and glossary pages."""
    lines = [x.strip() for x in text.splitlines() if x.strip()]
    head = next((i for i, x in enumerate(lines) if x in ("Dans la station", "Dans la gare")), None)
    if head is None or head == 0 or "Comprendre les icônes" in text:
        return None
    name = re.split(r" (?:Branche|Fourche|Tronçon) ", " ".join(x for x in lines[:head] if not x.startswith("seulement vers")))[0]
    # RER pages add the branch, line 10's one-way stations their direction (their name is then only at the foot)
    if not name:
        name = next(x for x in reversed(lines) if not x.isdigit() and not x.startswith("vers "))
    name = re.sub(r" Terminus$", "", name.replace("\ue167", "–"))  # line 13: a dash glyph in the font's private area
    flat = " ".join(lines)
    wheel = "Ascenseurs personnes en fauteuil" in flat or "Ascenseur personnes en fauteuil" in flat
    other = bool(re.search(r"Ascenseurs?(?! personnes en fauteuil)\b", flat.replace("Ascenseurs personnes en fauteuil", "")
                           .replace("Ascenseur personnes en fauteuil", "")))
    train = ("autonomous" if "autonomie au train" in flat else "agent" if re.search(r"Accès au train avec l.aide", flat)
             else "level" if re.search(r"Accès au train,? de plain-pied", flat) else "")
    level = "Accès de plain-pied au quai" in flat
    depth = ("deep" if "très profonde" in flat else "medium" if "moyenne profondeur" in flat
             else "shallow" if "peu profonde" in flat else "")
    floors = re.search(r"équivalent à (?:environ )?(\d+) étages", flat)
    stairs = "escalators" if "Escaliers et escalators" in flat else "stairs" if "Escaliers" in flat else ""
    name = re.sub(r" Sur le quai$", "", name)  # a caption caught under the name on some pages
    return {"station": name, "wheelchair_lifts": wheel, "other_lifts": other, "level_platform": level, "train": train,
            "stairs": stairs, "depth_class": depth, "floors": int(floors.group(1)) if floors else None,
            "step_free": (wheel or level) and bool(train)}


def main() -> None:
    rows = []
    for pdf in documents.every("*Livret_Par_Station*.pdf"):
        line = line_of(pdf.name)
        for p, text in enumerate(pages(pdf), 1):
            s = station(text)
            if s:
                rows.append({"line": line, **s, "source": URL + pdf.name, "pdf_page": p})
    df = pd.DataFrame(rows)
    lo = df.depth_class.map(lambda c: DEPTH_M.get(c, (None, None))[0])
    hi = df.depth_class.map(lambda c: DEPTH_M.get(c, (None, None))[1])
    df.insert(df.columns.get_loc("floors") + 1, "depth_min_m", lo)
    df.insert(df.columns.get_loc("depth_min_m") + 1, "depth_max_m", hi)
    df.to_csv(OUT, index=False)
    print(f"{len(df)} stations from {df.line.nunique()} booklets -> {OUT.relative_to(ROOT)}")
    print(df.groupby("line").agg(stations=("station", "size"), step_free=("step_free", "sum"),
                                 depth_given=("depth_class", lambda x: (x != "").sum())).to_string())


if __name__ == "__main__":
    main()
