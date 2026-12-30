"""The documents some values are read from (PDF), in ``Bibliography/``, out of git.

A script asks for a document by its file name and gets it from whichever folder it is in: the folders can be arranged freely, the
names are kept. ``PLACE`` is where a script puts one it downloads itself."""

from __future__ import annotations

import unicodedata
from fnmatch import fnmatchcase
from pathlib import Path

from .config import ROOT

FOLDER = ROOT / "Bibliography"
PLACE = {"gpe": "Grand Paris Express", "leaflets": "Grand Paris Express/Station leaflets", "rail": "Metro and RER"}


def every(name: str) -> list[Path]:
    """The documents of this file name, or pattern (``*``), in the order of their names."""
    plain = lambda s: unicodedata.normalize("NFC", s)  # noqa: E731 (an accent is one character or two, by where the file was saved)
    return sorted((f for f in FOLDER.rglob("*") if f.is_file() and fnmatchcase(plain(f.name), plain(name))), key=lambda f: plain(f.name))


def find(name: str) -> Path | None:
    """The one document of this name. None: it isn't there."""
    if len(found := every(name)) > 1:
        raise ValueError(f"{name}: {len(found)} documents, one expected: " + ", ".join(str(f.relative_to(FOLDER)) for f in found))
    return found[0] if found else None


def path(name: str, place: str) -> Path:
    """Where this document is, or where to put it when it isn't there yet."""
    return find(name) or FOLDER / PLACE[place] / name
