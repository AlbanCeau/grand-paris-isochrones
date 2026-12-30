"""RER and metro platform depths stated in documents, extracted with page and quote (results/depth/README.md).

    uv run python scripts/rer_depth.py

Each document in DOCS is downloaded once into Bibliography/ (idf_transit.documents) and searched page by page with its own
pattern (``rx``), which names the fields it reads: the street's and the platform's elevations, or the ``depth``. Writes results/depth/rer_values.csv: line(s), station, depth in
metres below the street, levels below the street where stated, document, page, quote, URL.
"""

from __future__ import annotations

import re
import subprocess
import urllib.request
from pathlib import Path

import pandas as pd

from idf_transit import documents
from idf_transit.config import ROOT
from idf_transit.depth_sources import RER_DOCS as DOCS

UA = "idf-transit-research/0.1 (station depth study)"


def _f(x: str) -> float:
    return float(x.replace(",", "."))


def _pages(pdf: Path) -> list[str]:
    n = int(re.search(r"Pages:\s+(\d+)", subprocess.run(["pdfinfo", str(pdf)], capture_output=True, text=True).stdout)[1])
    return [subprocess.run(["pdftotext", "-raw", "-f", str(p), "-l", str(p), str(pdf), "-"], capture_output=True,
                           text=True).stdout for p in range(1, n + 1)]


def main():
    rows = []
    for d in DOCS:
        f = documents.path(d["file"], "rail")
        if not f.exists():
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(urllib.request.urlopen(urllib.request.Request(d["url"], headers={"User-Agent": UA}),
                                                 timeout=300).read())
        for p, text in enumerate(_pages(f), start=1):
            flat = re.sub(r"\s+", " ", text).replace("lignesA", "lignes A")  # pdftotext drops a space here
            for m in re.finditer(d["rx"], flat):
                g = m.groupdict()
                lines = [d["line"]] if "line" in d else re.findall(r"[A-E]", g["lines"])
                depth = _f(g["depth"]) if "depth" in g else round(_f(g["street"]) - _f(g["platform"]), 2)
                rows.append(dict(lines="/".join(lines), station=d["station"],
                                 depth_m=depth,
                                 levels_below_street=int(g["levels"]) if g.get("levels") else None,
                                 doc=d["id"], date=d["date"], locator=f"p. {p}", quote=m.group(0), url=d["url"]))
    v = pd.DataFrame(rows).astype({"levels_below_street": "Int64"})
    v.to_csv(ROOT / "results" / "depth" / "rer_values.csv", index=False)
    print(v[["lines", "station", "depth_m", "levels_below_street", "doc", "locator"]].to_string(index=False))


if __name__ == "__main__":
    main()
