"""The QR code on the saved pictures (templates/map/94-qr.js): the link of the map shown (the maintainer, 2026-12-25)."""

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest

DRIVER = Path(__file__).parent / "js" / "qr.mjs"
SITE = "https://transports.albanceau.com/#"
# text: modules a side, SHA-256 of the rows. The Python library qrcode 8 draws the same ones at the same version and level (2026-12-25)
CODES = {
    "a": (21, "2ade26a3126ff85b"),
    SITE + "o=2.34620,48.86204&n=gpe2031&dep=08:30&m=gain&cut=45&c=2.36000,48.85000&z=10.7": (41, "170ea23121a7394f"),
    SITE + "t=jobs&n=current&kind=needed&m=reach&cut=3&c=2.36000,48.85000&z=10.7": (37, "66211c2d27884cb9"),
    "Île-de-France " * 17: (57, "43bacad1026dd925"),
    "x" * 271: (57, "9d68a3af9f84e91d"),
}


def test_the_codes_are_those_of_another_encoder():
    if not shutil.which("node"):
        pytest.skip("needs Node")
    out = subprocess.run(["node", str(DRIVER), json.dumps([*CODES, "x" * 272])], capture_output=True, text=True, check=True).stdout
    *drawn, too_long = [json.loads(x) for x in out.splitlines()]
    for (text, (side, digest)), rows in zip(CODES.items(), drawn, strict=True):
        assert len(rows) == side and {len(r) for r in rows} == {side}, text
        assert hashlib.sha256("\n".join(rows).encode()).hexdigest()[:16] == digest, text
    assert too_long is None  # the picture is saved without a code
