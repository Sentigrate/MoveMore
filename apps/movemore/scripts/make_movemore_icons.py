"""Render the approved MoveMore two-shoe SVG into app and blog assets.

    uv run python scripts/make_movemore_icons.py

The shared vector source is design/movemore/shoes-mark.svg, traced from the
approved logo-concept-v2-shoes.png. Phone screenshots are deliberately untouched.
"""

from __future__ import annotations

import re
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "design/movemore/shoes-mark.svg"
OUT = ROOT / "src/movemore/static/movemore"
NAVY = (8, 17, 72)


def icon(size: int, rounded: bool) -> Image.Image:
    """Rasterise the shared polygon paths at 4× size for smooth small icons."""
    scale = size * 4
    tile = Image.new("RGBA", (scale, scale), (0, 0, 0, 0))
    draw = ImageDraw.Draw(tile)
    if rounded:
        draw.rounded_rectangle((0, 0, scale - 1, scale - 1), radius=scale * 0.22, fill=NAVY)
    else:
        draw.rectangle((0, 0, scale, scale), fill=NAVY)
    svg = ET.parse(SOURCE).getroot()
    left, top, width, height = map(float, svg.attrib["viewBox"].split())
    # Generous margins keep both shoes clear of app-icon masks.
    for path in svg.findall("{http://www.w3.org/2000/svg}path"):
        numbers = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", path.attrib["d"])]
        points = [
            (scale * (0.12 + 0.76 * (x - left) / width), scale * (0.12 + 0.76 * (y - top) / height))
            for x, y in zip(numbers[::2], numbers[1::2], strict=True)
        ]
        draw.polygon(points, fill=path.attrib["fill"])
    return tile.resize((size, size), Image.Resampling.LANCZOS)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(SOURCE, OUT / "movemore-mark.svg")
    icon(192, rounded=False).save(OUT / "icon-192.png")
    icon(512, rounded=False).save(OUT / "icon-512.png")
    icon(180, rounded=False).convert("RGB").save(OUT / "apple-touch-icon.png")
    icon(64, rounded=True).save(OUT / "favicon.png")


if __name__ == "__main__":
    main()
