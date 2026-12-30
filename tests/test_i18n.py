"""The map page's French (templates/map/00-i18n-fr.js): every text the code marks for translation (tr("…"),
L`…`) and every text of map.html has an entry, with as many values as the English."""

import json
import re
from html.parser import HTMLParser
from pathlib import Path

TEMPLATES = Path(__file__).resolve().parents[1] / "src" / "idf_transit" / "templates"


def page_keys() -> dict:
    """English keys as 00-i18n.js looks them up ("{}" for each value, runs of white space as one space)."""
    import glob
    import os

    keys: dict = {}
    cwd = os.getcwd()
    os.chdir(TEMPLATES)
    try:
        norm = lambda s: re.sub(r"\s+", " ", s)
        def tpl_end(s, i):  # s[i] == '`' ; return index after closing backtick, and the top-level parts
            parts, cur, j = [], "", i + 1
            while j < len(s):
                c = s[j]
                if c == "\\": cur += s[j:j+2]; j += 2; continue
                if c == "`": parts.append(cur); return j + 1, parts
                if s.startswith("${", j):
                    depth, k = 1, j + 2
                    while depth:
                        if s[k] == "`": k, _ = tpl_end(s, k); continue
                        if s[k] in "\"'":
                            q = s[k]; k += 1
                            while s[k] != q: k += 2 if s[k] == "\\" else 1
                            k += 1; continue
                        if s[k] == "{": depth += 1
                        elif s[k] == "}": depth -= 1
                        k += 1
                    parts.append(cur); cur = ""; j = k; continue
                cur += c; j += 1
            raise ValueError("unclosed")
        for f in sorted(glob.glob("map/*.js")):
            if "i18n" in f: continue
            s = open(f).read()
            for m in re.finditer(r"(?<![\w$])L`", s):
                _, parts = tpl_end(s, m.end() - 1)
                k = norm("{}".join(parts).replace("\\`", "`"))
                keys.setdefault(k, f"{f}:{s[:m.start()].count(chr(10)) + 1}")
            for m in re.finditer(r'(?<![\w$])tr\("((?:[^"\\]|\\.)*)"\)', s):
                keys.setdefault(norm(json.loads('"' + m.group(1) + '"')), f"{f}:{s[:m.start()].count(chr(10)) + 1}")
        class P(HTMLParser):
            skip = 0
            def handle_starttag(self, t, a):
                if t in ("script", "style"): self.skip += 1
                for n, v in a:
                    if n in ("title", "placeholder") and v: keys.setdefault(norm(v.strip()), "map.html attr")
            def handle_endtag(self, t):
                if t in ("script", "style"): self.skip -= 1
            def handle_data(self, d):
                if not self.skip and d.strip() and re.search(r"[A-Za-z]", d): keys.setdefault(norm(d.strip()), "map.html")
        P(convert_charrefs=True).feed(open("map.html", encoding="utf-8").read())

    finally:
        os.chdir(cwd)
    return keys


def french() -> dict:
    s = (TEMPLATES / "map" / "00-i18n-fr.js").read_text(encoding="utf-8")
    return json.loads(re.search(r"const FR = (\{.*?\});\n", s, re.S).group(1))


def test_every_text_has_french():
    fr, keys = french(), page_keys()
    assert len(keys) > 200
    missing = [k for k in keys if k not in fr]
    assert not missing, missing


def test_french_takes_the_same_values():
    for k, v in french().items():
        n = k.count("{}")
        got = re.findall(r"\{(\d*)\}", v)
        if any(got):  # numbered: each value at least once, none out of range
            assert {int(x) for x in got} == set(range(n)), (k, v)
        else:
            assert len(got) == n, (k, v)
