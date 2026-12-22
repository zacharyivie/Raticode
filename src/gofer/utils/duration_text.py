"""Short lengths of time as people read them.

The frontend's formatRunTime (frontend/src/lib/durationText.js) follows the same rule.
"""

from __future__ import annotations


def format_run_time(seconds: float) -> str:
    """A length of time as people read it: ``45 s``, ``12 min``, ``6 h`` or ``7 h 12 min``.

    Whole seconds below a minute, minutes and seconds below an hour, and hours and minutes
    above that; a part that is zero is left out.
    """
    whole = max(0, int(seconds))
    if whole < 60:
        return f"{whole} s"
    if whole < 3600:
        minutes, rest = divmod(whole, 60)
        return f"{minutes} min" + (f" {rest} s" if rest else "")
    hours, rest = divmod(whole, 3600)
    return f"{hours} h" + (f" {rest // 60} min" if rest // 60 else "")
