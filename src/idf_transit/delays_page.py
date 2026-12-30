"""The delays page (/retards.html, in French): what delays add to a trip, by kind of trip and by line, as modelled by
scripts/disturbed_network.py (results/disturbed_network/<date>.json, the latest; ticket #65)."""

from __future__ import annotations

import datetime as dt
import html
import json
from pathlib import Path

from .config import ROOT

RESULTS = ROOT / "results/disturbed_network"
SITE = "https://transports.albanceau.com/retards"
MONTHS = "janvier février mars avril mai juin juillet août septembre octobre novembre décembre".split()
GROUPS = {"every trip": "Tous les trajets", "metro and trams only": "Métro et tramway seulement",
          "with a train": "Avec un RER ou un Transilien", "with a bus": "Avec un bus"}
MODES = {"metro": "Métro", "rer": "RER", "transilien": "Transilien", "tram": "Tramway"}
CSS = """
  table { border-collapse: collapse; width: 100%; margin: 10px 0 18px; font-variant-numeric: tabular-nums; }
  th, td { text-align: right; padding: 5px 8px; border-bottom: 1px solid #e2e2e2; }
  th { font-size: 12.5px; font-weight: 600; color: #555; vertical-align: bottom; }
  th:first-child, td:first-child { text-align: left; }
  .scroll { overflow-x: auto; }
"""


def latest() -> Path:
    return max(RESULTS.glob("20*.json"))


def duration(minutes: float | None) -> str:
    """To 10 s under 2 min, to the half minute under 10, else to the minute: a model, not a measure."""
    if minutes is None:
        return "–"
    s = abs(minutes) * 60
    s = round(s / 10) * 10 if s < 115 else round(s / 30) * 30 if s < 585 else round(s / 60) * 60
    sign = "−" if minutes < 0 and s else ""
    m, r = divmod(int(s), 60)
    return sign + (f"{m} min {r:02d}" if m and r else f"{m} min" if m else f"{r} s")


def _table(head: list[str], rows: list[list[str]]) -> str:
    cell = lambda tag, xs: "".join(f"<{tag}>{html.escape(x, quote=False)}</{tag}>" for x in xs)
    return (f'<div class="scroll"><table><thead><tr>{cell("th", head)}</tr></thead><tbody>'
            + "".join(f"<tr>{cell('td', r)}</tr>" for r in rows) + "</tbody></table></div>")


def _order(line: str) -> tuple:
    digits = "".join(c for c in line if c.isdigit())
    return (int(digits or 0), line)


def page(path: Path | None = None) -> str:
    from .webmap import ABOUT_CSS, icon_links

    path = path or latest()
    d = json.loads(path.read_text(encoding="utf-8"))
    t, day = d["tables"], dt.date.fromisoformat(path.stem)
    when = f"{day.day} {MONTHS[day.month - 1]} {day.year}"
    share = lambda x: "–" if x is None else f"{100 * x:.0f} %"
    values = lambda r: [duration(r["median"]), duration(r["mean"]), duration(r["worst_tenth"]), share(r["over_5_min"])]
    head = ["Médiane", "Moyenne", "1 fois sur 10, au moins", "Plus de 5 min"]

    def trips(rider: str) -> str:
        rows = {r["group"]: r for r in t["riders"] if r["rider"] == rider}
        return _table(["Trajet", *head], [[name, *values(rows[g])] for g, name in GROUPS.items() if g in rows])

    lines = []
    three = lambda r: values(r)[:3]
    for mode, name in MODES.items():
        by = {(r["rider"], r["line"]): r for r in t["line_delays"] if r["mode"] == mode}
        first = {"metro": "Métros en circulation, publié", "tram": None}.get(mode, "Voyageurs à l'heure, publié")
        short = ["médiane", "moyenne", "1 fois sur 10"]
        lines.append(f"<h3>{name}</h3>" + _table(
            ["Ligne", *(f"Au hasard, {x}" for x in short), *(f"Horaire visé, {x}" for x in short), *([first] if first else [])],
            [[n, *three(by["random", n]), *three(by["timed", n]), *([share(by["random", n]["published"])] if first else [])]
             for n in sorted({n for _, n in by}, key=_order)]))
    h = d["headline"]
    title = "Retards"
    return ("<!DOCTYPE html>\n<html lang=\"fr\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
            f"<title>{title} — Isochrones Grand Paris Express · Île-de-France</title>"
            "<meta name=\"description\" content=\"Ce que les retards et les suppressions ajoutent aux trajets en Île-de-France, par type de trajet et par ligne : médiane, moyenne et pire dixième, modélisés.\">"
            f"<link rel=\"canonical\" href=\"{SITE}\">" + icon_links("live")
            + f"<style>{ABOUT_CSS.read_text(encoding='utf-8')}{CSS}</style></head><body><main>"
            "<nav><a href=\"./\">← Retour à la carte</a></nav>\n"
            f"<h1>{title} (travail en cours)</h1>\n"
            "<p>Ce que les retards, les intervalles irréguliers et les suppressions ajoutent à un trajet, par rapport aux horaires "
            "publiés. <b>Ce sont des ordres de grandeur modélisés, pas des mesures.</b> Ils reposent sur la ponctualité publiée par "
            f"Île-de-France Mobilités et sur une seule matinée de flux en direct, le {when}. Un mauvais jour peut être bien pire.</p>\n"
            "<h2>Par type de trajet</h2>\n"
            f"<p>{h['trips']} trajets tirés au hasard à Paris et en petite couronne, entre 8 h et 9 h, de {h['timetable_mean_min']:.0f} minutes "
            "en moyenne. La moyenne dépasse la médiane : la plupart des trajets perdent peu, quelques-uns beaucoup. "
            "La troisième colonne est le pire dixième : une fois sur dix, on perd au moins cela.</p>\n"
            "<h3>En partant au hasard</h3>\n" + trips("random") +
            "<h3>En partant pour un horaire précis</h3>\n"
            "<p>Le voyageur arrive sur le quai juste à temps pour le départ prévu. Il attend moins, mais il a plus à perdre : si un "
            "train manque ou si une correspondance est ratée, il attend le suivant.</p>\n" + trips("timed") +
            "<h2>Par ligne</h2>\n"
            "<p>Ce que les retards ajoutent à un seul trajet en ligne, sans correspondance, entre 8 h et 10 h, attente comprise. À gauche, "
            "pour qui arrive sur le quai au hasard. À droite, pour qui arrive juste à temps pour un départ de l'horaire. "
            "Une valeur négative est du temps gagné : on attrape le train d'avant parce qu'il est en retard, ou le trajet est plus rapide que "
            "prévu. Un zéro veut dire que rien n'a été relevé, pas que la ligne n'est jamais en retard : "
            "la ligne 14, par exemple, ne diffuse que ses horaires. Sur les lignes aux trains rares, les moyennes sont incertaines.</p>\n"
            + "\n".join(lines) +
            "<h2>Comment c'est calculé</h2>\n"
            "<p>Les horaires d'un jour de semaine sont perturbés au hasard, "
            f"{h['draws']} fois, puis chaque trajet est refait sur chaque version. Le voyageur garde les lignes prévues et prend le premier "
            "véhicule qui vient.</p>\n<ul>"
            "<li><b>RER et Transilien</b> : de vrais retards et de vraies suppressions de la matinée, tirés plus ou moins souvent pour que "
            "chaque ligne retrouve sa ponctualité publiée, en moyenne depuis septembre 2025 hors août. Les lignes B, J et L, perturbées "
            "ce matin-là par un incendie et une grève, prennent les retards des autres lignes, à leur propre ponctualité.</li>"
            "<li><b>Métro</b> : la part de métros manquants est celle que publie Île-de-France Mobilités aux heures de pointe. "
            "L'irrégularité vient des attentes relevées ce matin-là.</li>"
            "<li><b>Bus et tramways</b> : d'après la seule matinée relevée, faute de chiffres publiés utilisés ici.</li></ul>\n"
            "<p>Ce qui manque : les incidents qui arrêtent une ligne entière, le reste de la journée, les autres jours. Les chiffres "
            "seront refaits avec d'autres captures.</p>\n"
            "</main></body></html>\n")
