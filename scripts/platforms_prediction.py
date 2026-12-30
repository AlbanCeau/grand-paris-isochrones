"""P-PL1 / P-PL2 (NOTES.md, 2026-12-20): score the generated platforms against the user's remarks.

    uv run python scripts/platforms_prediction.py

Reads results/platforms/access.csv. Targets are those preregistered in NOTES.md.
"""
import csv
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# station: (line, target seconds or a direction, stairs asked)
T = {
    "issy-val-de-seine": ("C", "down", True), "ivry-sur-seine": ("C", "stairs", True),
    "joinville-le-pont": ("A", "down", True), "juvisy": ("D", "down", True), "la-borne-blanche": ("D", 30, False),
    "la-croix-de-berny": ("B", 40, False), "la-ferte-alais": ("D", 60, False), "la-hacquiniere": ("B", 60, False),
    "la-norville-saint-germain-les-arpajon": ("C", 60, False), "la-plaine-stade-de-france": ("B", 70, False),
    "la-varenne-chennevieres": ("A", 60, False), "laplace": ("B", 81, False), "le-blanc-mesnil-b": ("B", 45, False),
    "le-bourget": ("B", "transfer", False), "le-bras-de-fer": ("D", 60, False), "le-chenay-gagny": ("E", 65, False),
    "le-guichet": ("B", 60, False), "le-mee": ("D", 60, False), "le-parc-de-saint-maur": ("A", 75, False),
    "le-raincy-villemomble-montfermeil": ("E", "down", True), "le-vert-de-maisons": ("D", 60, False),
    "le-vesinet-centre": ("A", 52, False), "les-baconnets": ("B", 60, False),
    "les-boullereaux-champigny": ("E", "up", True), "les-gresillons": ("C", 60, False), "les-noues": ("D", 60, False),
    "les-yvris-noisy-le-grand": ("E", 52, False), "lognes": ("A", "stairs", True), "louvres": ("D", "up", True),
    "lozere": ("B", "stairs", True), "luxembourg": ("B", 70, False), "maisons-alfort-alfortville": ("D", 52, False),
}


def main() -> None:
    rows = list(csv.DictReader(open(ROOT / "results" / "platforms" / "access.csv")))
    fixed = 0
    for st, (line, tgt, stairs) in T.items():
        r = [x for x in rows if x["station"] == st and line in x["lines"].split() and x["kind"] == "idfm"]
        old = statistics.median(float(x["old_s"]) for x in r)
        new = statistics.median(float(x["new_s"]) for x in r)
        v = max(float(x["v_s"]) for x in r)
        if tgt == "transfer":
            ok = False
        elif tgt == "down":
            ok = new <= old - 15 and v > 0
        elif tgt == "up":
            ok = new >= old + 15 and v > 0
        elif tgt == "stairs":
            ok = v > 0
        else:
            ok = abs(new - tgt) <= max(20, 0.25 * tgt)
        fixed += ok
        print(f"{st:40s} {line} target {str(tgt):9s} old {old:5.0f} new {new:5.0f} v {v:3.0f} {'FIXED' if ok else '-'}")
    print(f"fixed {fixed} of {len(T)} ({fixed / len(T):.0%})")


if __name__ == "__main__":
    main()
