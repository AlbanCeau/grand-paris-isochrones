"""Contact sheets of phone screenshots: the numbered PNGs of a folder, three side by side, each resized to a width.

    uv run python scripts/phone_sheets.py <folder> [width, default 400]

Writes <folder>/sheets/NN_<a>+<b>+<c>.png.
"""

from __future__ import annotations

import glob
import os
import sys

from PIL import Image


def main() -> None:
    src, w = sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 400
    fs = sorted(glob.glob(src + "/[0-9]*.png"))
    os.makedirs(src + "/sheets", exist_ok=True)
    for i in range(0, len(fs), 3):
        ims = [Image.open(f) for f in fs[i:i + 3]]
        ims = [im.resize((w, int(im.height * w / im.width)), Image.LANCZOS) for im in ims]
        out = Image.new("RGB", (w * 3 + 20, max(im.height for im in ims)), "white")
        for k, im in enumerate(ims):
            out.paste(im, (k * (w + 10), 0))
        out.save(f"{src}/sheets/{i // 3:02d}_" + "+".join(os.path.basename(f)[:2] for f in fs[i:i + 3]) + ".png")


if __name__ == "__main__":
    main()
