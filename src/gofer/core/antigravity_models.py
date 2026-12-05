"""Antigravity advertises effort variants as native model IDs."""

import re

# The efforts agy takes, lowest first, as `--effort` lists them (agy 1.5.24) and as model
# ID suffixes: `agy models` lists gemini-4-hydrogen-xhigh, and Google's model docs name
# gemini-4-neon-xhigh for Neon's Extra High level.
ANTIGRAVITY_EFFORTS = ("low", "medium", "high", "xhigh", "max")
# How the model picker names each effort; the rest are the effort with a capital.
EFFORT_NAMES = {"xhigh": "Extra High"}
_SUFFIX = re.compile(rf"(.+)-({'|'.join(ANTIGRAVITY_EFFORTS)})")


def split_antigravity_model(model: str) -> tuple[str, str | None]:
    match = _SUFFIX.fullmatch(model)
    return (match[1], match[2]) if match else (model, None)


def effort_name(effort: str) -> str:
    return EFFORT_NAMES.get(effort, effort.title())
