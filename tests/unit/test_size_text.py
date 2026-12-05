"""The one byte-count formatter every Python caller uses."""

from __future__ import annotations

import pytest

from gofer.utils.size_text import size_text


@pytest.mark.parametrize(
    ("size", "text"),
    [
        (0, "0 bytes"),
        (1, "1 byte"),
        (1023, "1023 bytes"),
        (1024, "1 KB"),
        (1025, "1 KB"),
        (1536, "1.5 KB"),
        (20 * 1024**2, "20 MB"),
        (3 * 1024**3, "3 GB"),
    ],
)
def test_size_text_steps_by_1024_and_drops_a_trailing_point_zero(size: int, text: str) -> None:
    assert size_text(size) == text
