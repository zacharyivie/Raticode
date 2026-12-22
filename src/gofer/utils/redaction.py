"""Replace secret values, and their encoded copies, with ``[REDACTED]``.

The Rattish runtime hides the secrets a step read from its outputs and errors
(gofer.rattish.runtime), and a chat turn hides the workflow secrets its MCP servers
were given from every event it yields (gofer.ui.chat_redaction). Both use these
functions, so both catch the same encoded forms and merge overlapping matches the same
way.
"""

from __future__ import annotations

import html
import json
import re
import urllib.parse
from collections.abc import Iterable, Mapping
from typing import Any

REDACTED = "[REDACTED]"

_PERCENT_ESCAPE = re.compile(r"%[0-9A-F]{2}")


def sensitive_forms(sensitive_values: Iterable[str]) -> tuple[str, ...]:
    """Each secret as written, plus its URL-encoded, JSON-escaped and HTML-escaped forms.

    A step that puts a secret in a query string (the HTTP step's ``url`` output), in
    JSON text or in HTML records an encoded copy that the raw value would not match.
    URL-encoded forms come with uppercase and lowercase ``%xx`` escapes, since servers
    and libraries write either. A transformation a step makes itself, such as base64
    printed by a shell step, is not covered. Longest first. Not cached, so no secret
    outlives the redaction that needed it.
    """
    forms: set[str] = set()
    for secret in sensitive_values:
        if not secret:
            continue
        forms.add(secret)
        for encoded in (urllib.parse.quote(secret, safe=""), urllib.parse.quote_plus(secret)):
            forms.add(encoded)
            forms.add(_PERCENT_ESCAPE.sub(lambda escape: escape.group().lower(), encoded))
        forms.add(json.dumps(secret)[1:-1])
        forms.add(json.dumps(secret, ensure_ascii=False)[1:-1])
        forms.add(html.escape(secret))
    return tuple(sorted(forms, key=len, reverse=True))


def sensitive_spans(text: str, forms: tuple[str, ...]) -> list[tuple[int, int]]:
    """The ``(start, end)`` spans of ``text`` any form covers, overlapping ones merged.

    Spans of different forms that overlap merge, so two secrets sharing characters
    (``tok-ABCDEF`` and ``ABCDEF-key-99`` in ``tok-ABCDEF-key-99``) make one span.
    """
    spans: list[tuple[int, int]] = []
    for form in forms:
        start = text.find(form)
        while start != -1:
            spans.append((start, start + len(form)))
            start = text.find(form, start + 1)
    if not spans:
        return []
    spans.sort()
    merged = [spans[0]]
    for start, end in spans[1:]:
        last_start, last_end = merged[-1]
        if start < last_end:
            merged[-1] = (last_start, max(last_end, end))
        else:
            merged.append((start, end))
    return merged


def redact_text(text: str, forms: tuple[str, ...]) -> str:
    """Replace every span any form covers with one ``[REDACTED]``, leaving no fragment."""
    merged = sensitive_spans(text, forms)
    if not merged:
        return text
    pieces: list[str] = []
    cursor = 0
    for start, end in merged:
        pieces.append(text[cursor:start])
        pieces.append(REDACTED)
        cursor = end
    pieces.append(text[cursor:])
    return "".join(pieces)


def redact_value(value: Any, forms: tuple[str, ...]) -> Any:
    """``value`` with every string in it, mapping keys included, redacted."""
    if isinstance(value, str):
        return redact_text(value, forms)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        # A secret that is all digits can come back as a JSON number.
        return REDACTED if str(value) in forms else value
    if isinstance(value, list):
        return [redact_value(item, forms) for item in value]
    if isinstance(value, Mapping):
        return {
            redact_value(str(key), forms): redact_value(item, forms) for key, item in value.items()
        }
    return value
