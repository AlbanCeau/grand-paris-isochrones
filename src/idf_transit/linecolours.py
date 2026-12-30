"""Line colours as Île-de-France Mobilités publishes them (its line reference, "référentiel des lignes":
colourweb_hexa, textcolourweb_hexa), where the data the map is built from differs.

- IDFM's GTFS feed: every metro, RER, Transilien, tram and cable line matches the reference (checked
  2026-12-10), except T13 (8D653D in the feed).
- The GPE lines: the scenario feeds carry the Société du Grand Paris's colours (scenarios.COLORS, kept:
  they are part of the networks' files, so of the matrices' keys). IDFM's reference has line 18 only;
  15 is listed with a grey placeholder, 16 and 17 not at all: their SGP colours stay until IDFM
  publishes its own.

Applied where the map reads colours: the lines drawn (layers), the scenario lines, the line tags and
journeys (bundle.lines), the web version's lines (web_master).
"""

from __future__ import annotations

OFFICIAL = {  # short name -> (colour, text colour), without '#'
    "T13": ("6E491E", "FFFFFF"),
    "18": ("00A092", "FFFFFF"),
}


def colour(name, colour: str) -> str:
    """The colour to show for a line (``colour`` as the data has it, with or without '#', kept as given)."""
    o = OFFICIAL.get(str(name))
    if o is None:
        return colour
    return ("#" if str(colour).startswith("#") else "") + o[0]


def text_colour(name, text: str) -> str:
    o = OFFICIAL.get(str(name))
    if o is None:
        return text
    return ("#" if str(text).startswith("#") else "") + o[1]
