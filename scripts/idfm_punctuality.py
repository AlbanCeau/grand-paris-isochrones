"""IDFM's monthly punctuality by line, from its web pages saved as PDF, beside SNCF's open data.

    uv run python scripts/idfm_punctuality.py

Ticket #65. IDFM publishes the table at https://www.iledefrance-mobilites.fr/qualite-service/ponctualite, not as open data, and
the site turns scripts away: the pages are saved by hand, in Bibliography/ (out of git), under the name the browser gives them.
Read with pdftotext (brew install poppler). The month is the one printed in the page.

What it measures, as IDFM words it there. Metro: "si le nombre de métros en circulation aux heures de pointe correspond au
nombre prévu", so neither gaps nor waits. RER and trains: "la part des voyageurs arrivant à leur destination à l'heure ou
avec moins de 5 minutes de retard". Lines 3-3B and 7-7B are one figure.

SNCF's figures (ponctualite-mensuelle-transilien, open data) check the reading. Results: results/idfm_punctuality.json.
"""

from __future__ import annotations

import re
import subprocess

import pandas as pd
import requests

from idf_transit import documents, results

SNCF = "https://ressources.data.sncf.com/api/explore/v2.1/catalog/datasets/ponctualite-mensuelle-transilien/exports/json"
MONTHS = ["Janvier", "Février", "Mars", "Avril", "Mai", "Juin", "Juillet", "Août", "Septembre", "Octobre", "Novembre",
          "Décembre"]
METRO = [str(k) for k in range(1, 15)]
LINES = METRO + list("ABCDEHJKLNPRUV")
NUM = r"(\d+(?:,\d+)?)"


def read(path) -> tuple[str, pd.DataFrame]:
    text = subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True, text=True, check=True).stdout
    m = re.search(rf"\b({'|'.join(MONTHS)}) (20\d\d)\b", text, re.I)
    month = f"{m[2]}-{[x.lower() for x in MONTHS].index(m[1].lower()) + 1:02d}"
    rows = []
    # a line's name, its gap to the target, its result, then the target on the next line
    for x in re.finditer(rf"(?:Ligne|RER) (\w+)(?: - \d+B)?\s+([+-]?\d+(?:,\d+)?)\s+{NUM}\s*%\s+Objectif\s*:\s*{NUM}\s*%", text):
        f = lambda s: float(s.replace(",", "."))
        rows.append((month, x[1], f(x[3]), f(x[4]), f(x[2])))
    return month, pd.DataFrame(rows, columns=["month", "line", "result", "target", "gap"])


def main() -> None:
    files = documents.every("Ponctualit*r*gularit*.pdf")
    d = {}
    for f in files:
        month, t = read(f)
        if month in d:
            print(f"{month} twice, second one left out: {f.name}")
            continue
        named = re.search(r"(\d\d)(20\d\d)\.pdf$", f.name)
        if named and month != f"{named[2]}-{named[1]}":
            print(f"{f.name}: the page says {month}")
        off = t[(t.result - t.target - t.gap).abs() > 0.011]
        if len(off) or t.line.duplicated().any() or not set(METRO) <= set(t.line):
            print(f"{month}: to check, {len(t)} lines, gaps that don't add up: {off.line.tolist()}, "
                  f"metro lines absent: {sorted(set(METRO) - set(t.line), key=int)}")
        d[month] = t
    t = pd.concat(d.values()).sort_values("month")
    s = pd.DataFrame(requests.get(SNCF, params={"where": f'date>="{t.month.min()}"'}, timeout=60).json())
    s = s.rename(columns={"date": "month", "ligne": "line", "taux_de_ponctualite": "sncf"})[["month", "line", "sncf"]]
    t = t.merge(s, on=["month", "line"], how="left")
    t["line"] = pd.Categorical(t.line, LINES, ordered=True)
    t = t.sort_values(["line", "month"])
    t["met"] = t.result >= t.target
    print(t.pivot(index="line", columns="month", values="result").round(1).to_string(na_rep=""))
    g = t.groupby("line", observed=True)
    a = g.agg(months=("result", "size"), mean=("result", "mean"), low=("result", "min"), high=("result", "max"),
              met=("met", "sum"), target=("target", "last"), sncf=("sncf", "mean")).reset_index()
    a["sncf_max_diff"] = a.line.map((t.result - t.sncf).abs().groupby(t.line, observed=True).max()).astype(float)
    print(a.round(2).to_string(index=False))
    metro = t[t.line.isin(METRO)]
    results.record("idfm_punctuality", {"months": len(d), "first": min(d), "last": max(d), "figures": len(t),
                                        "metro_mean": metro.result.mean(),
                                        "metro_full_marks": float((metro.result >= 100).mean())},
                   {"lines": a.astype({"line": str}),
                    "months": t.astype({"line": str})[["month", "line", "result", "target", "sncf"]]})


if __name__ == "__main__":
    main()
