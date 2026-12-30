"""Compare headline results (results/*.json) without data or recomputation.

    uv run python scripts/compare_results.py onehour/current-stepfree-firstmodel onehour/current-stepfree
    uv run python scripts/compare_results.py access/current-stepfree@649503e access/current-stepfree
    uv run python scripts/compare_results.py --list

Each argument is a results name, optionally ``@<commit>`` for its version at that
commit (git show). Prints each headline figure for both, the change and the
relative change; nested figures (dicts) are flattened.
"""

from __future__ import annotations

import argparse
import sys

from idf_transit import results


def _flat(d: dict, prefix: str = "") -> dict:
    out = {}
    for k, v in d.items():
        if isinstance(v, dict):
            out |= _flat(v, f"{prefix}{k}.")
        else:
            out[f"{prefix}{k}"] = v
    return out


def _load(spec: str) -> tuple[str, dict]:
    name, _, commit = spec.partition("@")
    r = results.load(name, commit or None)
    if r is None:
        sys.exit(f"no results/{name}.json" + (f" at {commit}" if commit else ""))
    return spec, r


def _fmt(v) -> str:
    if isinstance(v, float):
        return f"{v:,.3f}" if abs(v) < 10 else f"{v:,.0f}"
    if isinstance(v, int):
        return f"{v:,}"
    return "" if v is None else str(v)


def compare(a: dict, b: dict) -> list[tuple]:
    fa, fb = _flat(a["headline"]), _flat(b["headline"])
    rows = []
    for k in list(dict.fromkeys([*fa, *fb])):
        va, vb = fa.get(k), fb.get(k)
        num = isinstance(va, (int, float)) and isinstance(vb, (int, float)) and not isinstance(va, bool)
        change = _fmt(vb - va) if num else ("" if va == vb else "≠")
        rel = f"{(vb - va) / abs(va):+.1%}" if num and va else ""
        rows.append((k, _fmt(va), _fmt(vb), change, rel))
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("a", nargs="?")
    ap.add_argument("b", nargs="?")
    ap.add_argument("--list", action="store_true", help="list the results")
    x = ap.parse_args()
    if x.list or not (x.a and x.b):
        for p in sorted(results.RESULTS.rglob("*.json")):
            print(p.relative_to(results.RESULTS).with_suffix(""))
        return 0
    (na, a), (nb, b) = _load(x.a), _load(x.b)
    rows = [("", na, nb, "change", "")] + compare(a, b)
    w = [max(len(r[i]) for r in rows) for i in range(5)]
    for r in rows:
        print("  ".join(c.ljust(w[i]) if i == 0 else c.rjust(w[i]) for i, c in enumerate(r)))
    for name, r in ((na, a), (nb, b)):
        st = r["stamp"]
        print(f"[{name}] {st.get('script', '')} {' '.join(st.get('argv', []))} @ {st.get('commit', '')} "
              f"{st.get('time', '')} {st.get('source', '')}".rstrip())
    return 0


if __name__ == "__main__":
    sys.exit(main())
