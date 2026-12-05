"""Byte counts as people read them.

The frontend's formatBytes (frontend/src/lib/sizeText.js) follows the same rule.
"""

from __future__ import annotations

_UNITS = (("GB", 1024**3), ("MB", 1024**2), ("KB", 1024))


def size_text(size: int) -> str:
    """``size`` bytes as ``20 MB``, ``1.5 KB``, ``1 byte`` or ``312 bytes``.

    Steps are 1024 bytes, with one decimal that is dropped when it is ``.0``.
    """
    for unit, scale in _UNITS:
        if size >= scale:
            number = f"{size / scale:.1f}".removesuffix(".0")
            return f"{number} {unit}"
    return f"{size} byte" + ("" if size == 1 else "s")
