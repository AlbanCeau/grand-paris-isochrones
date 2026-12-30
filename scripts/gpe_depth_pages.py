"""Grand Paris Express platform depths from SGP's station pages (NOTES.md 2026-12-17, "Station depth").

    uv run python scripts/gpe_depth_pages.py [--refresh]

Fetches every station page listed in grandparisexpress.fr's menu ("/ligne-.../gare-...") once, slowly, cached in
data/raw/depth_docs/gpe/pages/ (git-ignored), plus the station leaflets the pages link (PDF, "Fascicule" or
"Plaquette", in Bibliography/), and writes the sentences about depth, levels and viaducts to outputs/depth/gpe_passages.md. The
depth table (results/depth/gpe.csv) is filled by hand from them, each figure with its source and quote.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

from idf_transit import documents
from idf_transit.config import OUTPUTS, RAW
from idf_transit.depth_sources import html_text as text

BASE = "https://www.grandparisexpress.fr"
UA = "idf-transit-research/0.1 (station depth study)"
CACHE = RAW / "depth_docs" / "gpe" / "pages"
WORDS = re.compile(r"profond|niveaux? (?:souterrain|de profondeur)|\d+ niveaux|mètres sous|m sous terre|aérien|"
                   r"viaduc|en surface|-\d+[,.]\d+ ?m|–\d+[,.]\d+ ?m", re.I)


def get(url: str, dst, refresh: bool) -> bytes | None:
    if dst.exists() and not refresh:
        return dst.read_bytes()
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        b = urllib.request.urlopen(req, timeout=120).read()
    except urllib.error.HTTPError as e:
        print(f"  {url}: HTTP {e.code}")
        return None
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(b)
    time.sleep(2.0)
    return b


def sentences(t: str) -> list[str]:
    out = []
    for s in re.split(r"(?<=[.!?])\s+", t):
        if WORDS.search(s) and 20 < len(s) < 600 and s not in out:
            out.append(s.strip())
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true")
    a = ap.parse_args()
    home = get(f"{BASE}/ligne-15-sud/gare-saint-maur-creteil", CACHE / "index.html", a.refresh).decode("utf-8", "ignore")
    paths = sorted(set(re.findall(r'href="(/ligne-[^"#?]+/gare-[^"#?]+)"', home)))
    print(len(paths), "station pages")
    lines = ["# Grand Paris Express: depth passages from grandparisexpress.fr station pages\n"]
    for p in paths:
        name = p.rsplit("/", 1)[1]
        b = get(BASE + p, CACHE / (name + ".html"), a.refresh)
        if b is None:
            continue
        page = b.decode("utf-8", "ignore")
        lines.append(f"\n## {p}\n\n{BASE}{p}\n")
        lines += [f"- {s}" for s in sentences(text(page))]
        pdfs = sorted(set(u for u in re.findall(r'href="([^"]+\.pdf)"', page)
                          if re.search(r"fascicule|plaquette|gare", u, re.I)))
        for u in pdfs:
            url = urllib.parse.urljoin(BASE, u)
            dst = documents.path(urllib.parse.unquote(url.rsplit("/", 1)[1]), "leaflets")
            if get(url, dst, a.refresh) is None:
                continue
            txt = subprocess.run(["pdftotext", "-raw", str(dst), "-"], capture_output=True, text=True).stdout
            found = [s for s in re.split(r"\n", txt) if WORDS.search(s) and len(s) < 300]
            lines.append(f"\n  PDF {url}")
            lines += [f"  - {s.strip()}" for s in found]
    out = OUTPUTS / "depth"
    out.mkdir(parents=True, exist_ok=True)
    (out / "gpe_passages.md").write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
