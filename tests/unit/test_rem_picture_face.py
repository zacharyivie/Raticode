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


PHONE_MAIN = Path(__file__).resolve().parents[2] / "mobile" / "android" / "app" / "src" / "main"
PHONE_PICTURE = PHONE_MAIN / "res" / "drawable-nodpi" / "rem_picture.png"
PHONE_PEOPLE = PHONE_MAIN / "java" / "dev" / "raticode" / "mobile" / "ui" / "RemPeople.kt"


def test_phone_shows_the_desktops_picture_with_its_background_keyed_out() -> None:
    # The phone's RemPicture draws res/drawable-nodpi/rem_picture.png, not a stand-in icon: the
    # desktop's own picture, the same crop, with the dark backdrop already see-through (Compose has
    # no feColorMatrix), so the circle's colour shows behind the rat as on the desktop.
    assert "R.drawable.rem_picture" in PHONE_PEOPLE.read_text(encoding="utf-8")
    phone = Image.open(PHONE_PICTURE).convert("RGBA")
    assert phone.width == phone.height >= 128
    desktop = Image.open(_picture_path()).convert("RGB")
    keyed = [[a > 127 for a in row] for row in _rows(phone.resize((128, 128)).getchannel("A"))]
    # Resampling moves a few edge pixels; anything more is another crop or another key.
    differ = sum(
        phone_px != desktop_px
        for phone_row, desktop_row in zip(keyed, _foreground(desktop), strict=True)
        for phone_px, desktop_px in zip(phone_row, desktop_row, strict=True)
    )
    assert differ <= 0.03 * 128 * 128, f"{differ} pixels differ from the desktop's keyed picture"
    # The head is centred in the phone's circle the same way as in the desktop's.
    head_rows = keyed[: int(128 * 0.6)]
    columns = [x for x in range(128) if sum(row[x] for row in head_rows) >= 4]
    rows = [y for y, row in enumerate(keyed) if sum(row) >= 4]
    middle = (columns[0] + columns[-1] + 1) / 2 / 128
    assert abs(middle - 0.5) <= 0.05, f"the phone's head is off-centre at {middle:.2f}"
    top = rows[0] / 128
    assert 0.05 <= top <= 0.25, f"the phone's ears start {top:.2f} of the way down"
    # Every corner, outside the rat, is see-through.
    alpha = _rows(phone.getchannel("A"))
    for x, y in ((0, 0), (phone.width - 1, 0)):
        assert alpha[y][x] == 0, f"corner {x},{y} isn't keyed out"


def _rows(channel: Image.Image) -> list[list[int]]:
    pixels = channel.load()
    assert pixels is not None
    return [[int(pixels[x, y]) for x in range(channel.width)] for y in range(channel.height)]
