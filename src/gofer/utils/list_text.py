"""Lists of words as a sentence reads them.

The phone's Rems.kt keeps its own copy of the same rule.
"""

from __future__ import annotations

from collections.abc import Sequence


def and_list(items: Sequence[str]) -> str:
    """``items`` as ``""``, ``"a"``, ``"a and b"`` or ``"a, b and c"``.

    There is no comma before the last "and".
    """
    if len(items) <= 1:
        return "".join(items)
    return f"{', '.join(items[:-1])} and {items[-1]}"
