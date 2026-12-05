"""A Rem's round picture shows the rat's face in the middle of its circle.

RemPicture.jsx draws one picture inside a circle, scaled by the ``.rem-picture img`` rule in
RemHome.css and centred. These tests work out which part of the picture the circle shows,
key out the dark background the way RemPicture's filter does, and check where the head is.
"""

from __future__ import annotations

import re
from pathlib import Path

from PIL import Image

FRONTEND = Path(__file__).resolve().parents[2] / "frontend" / "src"
COMPONENT = FRONTEND / "components" / "RemPicture.jsx"
STYLES = FRONTEND / "components" / "RemHome.css"


def _picture_path() -> Path:
    source = COMPONENT.read_text(encoding="utf-8")
    found = re.search(r'^import \w+ from "(\.\./assets/[^"]+\.png)";', source, re.MULTILINE)
    assert found, "RemPicture.jsx imports its picture"
    return (COMPONENT.parent / found.group(1)).resolve()


def _picture_rule() -> str:
    rule = re.search(r"\.rem-picture img \{([^}]*)\}", STYLES.read_text(encoding="utf-8"))
    assert rule, "RemHome.css styles the picture inside .rem-picture"
    return rule.group(1)


def _zoom() -> float:
    """How many times the circle's width the picture is drawn (``width: 135%`` is 1.35)."""
    width = re.search(r"(?:^|;)\s*width:\s*([\d.]+)%", _picture_rule())
    return float(width.group(1)) / 100 if width else 1.0


def _shown() -> Image.Image:
    """The square of the picture the circle shows: the centred 1/zoom of it."""
    picture = Image.open(_picture_path()).convert("RGB")
    side = picture.width / _zoom()
    left = (picture.width - side) / 2
    top = (picture.height - side) / 2
    box = (round(left), round(top), round(left + side), round(top + side))
    return picture.crop(box).resize((128, 128))


def _foreground(image: Image.Image) -> list[list[bool]]:
    # RemPicture's feColorMatrix: alpha = 10.625 * (r + g + b) - 3.75, so the near-black
    # backdrop drops out and the circle's own colour shows behind the rat.
    pixels = image.load()
    assert pixels is not None
    return [
        [10.625 * sum(pixels[x, y]) / 255 - 3.75 > 0.5 for x in range(image.width)]
        for y in range(image.height)
    ]


def test_rem_picture_shows_the_whole_head_centred_in_its_circle() -> None:
    shown = _shown()
    mask = _foreground(shown)
    size = shown.width
    # The head is what fills the top three fifths of the circle; columns need a few pixels so
    # the thin whiskers don't count.
    head_rows = mask[: int(size * 0.6)]
    columns = [x for x in range(size) if sum(row[x] for row in head_rows) >= 4]
    rows = [y for y, row in enumerate(mask) if sum(row) >= 4]
    assert columns and rows, "the rat shows in the circle"
    middle = (columns[0] + columns[-1] + 1) / 2 / size
    top = rows[0] / size
    spans = f"the head spans {columns[0]}-{columns[-1]} of {size}"
    assert abs(middle - 0.5) <= 0.05, f"{spans}: off-centre at {middle:.2f}"
    assert 0.05 <= top <= 0.25, f"the ears start {top:.2f} of the way down: cut off or sunk low"


def test_rem_picture_fills_the_circle_at_any_size() -> None:
    # The picture is drawn at the circle's own size, so every size of avatar frames the face
    # the same way; it is never stretched out of square.
    picture = Image.open(_picture_path())
    assert picture.width == picture.height
    assert _zoom() == 1.0
    assert "object-position" not in _picture_rule()
