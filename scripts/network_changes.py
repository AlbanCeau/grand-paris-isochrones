"""Changes forecast on the network by the end of 2027: do the sources still say it, and the README's tables.

    uv run python scripts/network_changes.py check     # fetch each source again, look for each quote
    uv run python scripts/network_changes.py tables    # rewrite the tables of the README from the CSV files

Ticket #74. The list is in results/network_changes_2027/: changes.csv has one row per change with its main source,
other_sources.csv the other statements on the same change (other dates, run times, the regional plan). Each row has an
exact quote. ``check`` writes check.csv, one row per quote:

    found         the quote is on the page
    not found     the page answers, the quote is gone or changed
    refused       the site turns scripts away (HTTP 401, 403, 418, 429, or its robots.txt), so nothing is known
    error         no answer, or another HTTP code
    no quote      the row has none (a page that could not be read)

One request at a time, PAUSE seconds between two requests to the same site, a generic client name. robots.txt is
followed. After a refusal the site is left alone for the rest of the run. PDF text is read with pdftotext (brew install
poppler). Letters and digits only are compared, so that spaces, line ends and typography don't count. "[…]" in a quote
stands for words left out, and the parts must follow one another.
"""

from __future__ import annotations

import csv
import datetime as dt
import html
import io
import re
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.robotparser
import zipfile
from collections import Counter
from urllib.parse import urlsplit

import requests

from idf_transit.config import ROOT

DIR = ROOT / "results" / "network_changes_2027"
AGENT = "Mozilla/5.0 (compatible; source-check/1.0)"
PAUSE = 3.0
REFUSALS = {401, 403, 418, 429}


def load(name: str) -> list[dict]:
    with open(DIR / name, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def squash(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).lower()
    return "".join(c for c in s if c.isalnum())


def contains(text: str, quote: str) -> bool:
    """``text`` is squashed already."""
    at = 0
    for part in quote.split("[…]"):
        p = squash(part)
        i = text.find(p, at)
        if i < 0:
            return False
        at = i + len(p)
    return True


def page_text(raw: bytes) -> list[str]:
    """The text of a page, a PDF or a Word file. A PDF is read twice, by columns and by reading order."""
    if b"%PDF-" in raw[:1024]:
        with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
            f.write(raw)
            f.flush()
            return [subprocess.run(["pdftotext", *o, f.name, "-"], capture_output=True, text=True, check=True).stdout
                    for o in (["-layout"], ["-raw"])]
    if raw[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            return [html.unescape(re.sub(r"<[^>]+>", "", z.read("word/document.xml").decode("utf-8")))]
    s = raw.decode("utf-8", "replace")
    s = re.sub(r"<(script|style|noscript)\b.*?</\1>", " ", s, flags=re.S | re.I)
    return [html.unescape(re.sub(r"<[^>]+>", " ", s))]


class Fetcher:
    def __init__(self) -> None:
        self.http = requests.Session()
        self.http.headers["User-Agent"] = AGENT
        self.last: dict[str, float] = {}
        self.robots: dict[str, urllib.robotparser.RobotFileParser] = {}
        self.closed: dict[str, str] = {}

    def _get(self, url: str) -> requests.Response:
        host = urlsplit(url).netloc
        wait = PAUSE - (time.monotonic() - self.last.get(host, -PAUSE))
        if wait > 0:
            time.sleep(wait)
        try:
            return self.http.get(url, timeout=120)
        finally:
            self.last[host] = time.monotonic()

    def _page(self, url: str) -> tuple[int, bytes]:
        """A site that leaves out an intermediate certificate fails in Python. curl checks it with the system's store."""
        try:
            r = self._get(url)
            return r.status_code, r.content
        except requests.exceptions.SSLError:
            time.sleep(PAUSE)
            out = subprocess.run(["curl", "-sSL", "--compressed", "-m", "120", "-A", AGENT, "-w", "%{http_code}", url],
                                 capture_output=True, check=True).stdout
            return int(out[-3:]), out[:-3]

    def _allowed(self, url: str) -> bool:
        u = urlsplit(url)
        if u.netloc not in self.robots:
            rp = urllib.robotparser.RobotFileParser()
            code, raw = self._page(f"{u.scheme}://{u.netloc}/robots.txt")
            rp.parse(raw.decode("utf-8", "replace").splitlines() if code == 200 else [])
            self.robots[u.netloc] = rp
        return self.robots[u.netloc].can_fetch("source-check", url)

    def fetch(self, url: str) -> tuple[str, str, list[str]]:
        """(status, detail, squashed texts), status "" when the page was read."""
        host = urlsplit(url).netloc
        if host in self.closed:
            return "refused", self.closed[host], []
        try:
            if not self._allowed(url):
                return "refused", "robots.txt", []
            code, raw = self._page(url)
            if code in REFUSALS:
                self.closed[host] = f"HTTP {code}"
                return "refused", self.closed[host], []
            if code != 200:
                return "error", f"HTTP {code}", []
            return "", "HTTP 200", [squash(t) for t in page_text(raw)]
        except (requests.RequestException, subprocess.CalledProcessError, zipfile.BadZipFile, KeyError) as e:
            return "error", type(e).__name__, []


def check() -> int:
    quotes = [(r["id"], "main", r) for r in load("changes.csv")]
    quotes += [(r["id"], r["role"], r) for r in load("other_sources.csv")]
    urls = list(dict.fromkeys(r["url"] for _, _, r in quotes))
    get, pages = Fetcher(), {}
    for i, u in enumerate(urls, 1):
        pages[u] = get.fetch(u)
        print(f"{i}/{len(urls)} {pages[u][0] or 'read':8} {pages[u][1]:12} {u[:110]}", flush=True)
    out = []
    for id_, role, r in quotes:
        status, detail, texts = pages[r["url"]]
        if not status:
            status = ("no quote" if not r["quote"] else
                      "found" if any(contains(t, r["quote"]) for t in texts) else "not found")
        out.append({"id": id_, "role": role, "status": status, "detail": detail,
                    "checked_on": dt.date.today().isoformat(), "url": r["url"]})
    with open(DIR / "check.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, list(out[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(out)
    print(dict(Counter(r["status"] for r in out)), f"{len(out)} quotes, {len(urls)} pages")
    for r in out:
        if r["status"] not in ("found", "refused"):
            print(r["id"], r["role"], r["status"], r["detail"], r["url"])
    return int(any(r["status"] in ("not found", "error") for r in out))


# the README's tables: (marker, rows, columns)
COMING = lambda r: r["part"] == "A" and not r["group"].startswith("Already")
TABLES = {
    "coming": (COMING, {"": "id", "Line": "line", "Change": "change", "Date as published": "date_published",
                        "By end 2027": "by_end_2027", "Confidence": "confidence", "In the feed": "in_feed",
                        "22 Dec. release": "in_press_release_22_dec", "Source": "source"}),
    "running": (lambda r: r["part"] == "A" and not COMING(r),
                {"": "id", "Line": "line", "Change": "change", "Since": "date_published", "In the feed": "in_feed",
                 "What the feed shows": "feed_check", "Source": "source"}),
    "later": (lambda r: r["part"] == "L", {"": "id", "Line": "line", "Change": "change", "From, to": "from_to",
                                           "Date as published": "date_published", "Status": "status",
                                           "Source": "source"}),
    "metro": (lambda r: r["part"] == "B" and r["group"].startswith("Metro"),
              {"": "id", "Line": "line", "From, to": "from_to", "In the SDRIF-E (no., page)": "sdrif_e",
               "Date": "date_published", "Status": "status", "Source": "source"}),
    "rail": (lambda r: r["part"] == "B" and r["group"].startswith("RER"),
             {"": "id", "Line": "line", "Change": "change", "In the SDRIF-E (no., page)": "sdrif_e",
              "Date": "date_published", "Status": "status", "Source": "source"}),
}


def tables() -> int:
    rows = load("changes.csv")
    readme = DIR / "README.md"
    text = readme.read_text(encoding="utf-8")
    for name, (keep, cols) in TABLES.items():
        lines = ["| " + " | ".join(cols) + " |", "|" + " --- |" * len(cols)]
        for r in filter(keep, rows):
            r = r | {"source": f"[{r['publisher'].split(' (')[0]}, {r['source_date']}]({r['url']})",
                     "change": r["change"] if r["change"] else r["from_to"],
                     "from_to": r["from_to"] or r["change"]}
            lines.append("| " + " | ".join(r[c].replace("|", "/") for c in cols.values()) + " |")
        a, b = f"<!-- table {name} -->", f"<!-- end {name} -->"
        if a not in text or b not in text:
            raise SystemExit(f"README.md has no place for the table {name}")
        text = text[: text.index(a) + len(a)] + "\n" + "\n".join(lines) + "\n" + text[text.index(b):]
    readme.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    commands = {"check": check, "tables": tables}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        raise SystemExit(__doc__)
    raise SystemExit(commands[sys.argv[1]]())
