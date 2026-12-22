"""Website pages show workflow placeholders such as ``{{name}}`` as written.

VitePress compiles every page as a Vue template, so ``{{`` outside a fenced code block is a
Vue expression, even inside inline code. ``{{name}}`` then renders as an empty code span,
and ``{{...}}`` isn't a valid expression, so the whole website build fails. Text that shows
a placeholder goes inside ``<span v-pre>`` (or a ``::: v-pre`` block), as the MCP tool and
editor pages do.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WEBSITE = ROOT / "website"

FENCE = re.compile(r"^\s*(```|~~~)")
V_PRE_SPAN = re.compile(r"<(\w+)[^>]*\bv-pre\b[^>]*>.*?</\1>")
V_PRE_BLOCK = re.compile(r"^\s*:::\s*v-pre\b")
BLOCK_END = re.compile(r"^\s*:::\s*$")


def _pages() -> list[Path]:
    pages = [WEBSITE / "index.md", *sorted((WEBSITE / "docs").rglob("*.md"))]
    return [page for page in pages if "node_modules" not in page.parts]


def unescaped_placeholders(text: str) -> list[tuple[int, str]]:
    """Lines (1-based) of ``text`` where ``{{`` would reach Vue: outside fenced code,
    ``::: v-pre`` blocks and elements marked ``v-pre``."""
    found = []
    fence = ""
    v_pre = False
    for number, line in enumerate(text.splitlines(), 1):
        opening = FENCE.match(line)
        if fence:
            if opening and opening.group(1) == fence:
                fence = ""
            continue
        if opening:
            fence = opening.group(1)
            continue
        if v_pre:
            v_pre = not BLOCK_END.match(line)
            continue
        if V_PRE_BLOCK.match(line):
            v_pre = True
            continue
        if "{{" in V_PRE_SPAN.sub("", line):
            found.append((number, line.strip()))
    return found


def test_the_check_finds_placeholders_vue_would_read() -> None:
    page = "\n".join(
        [
            "Use `{{name}}` here.",
            "Shown: <span v-pre>`{{name}}`</span>.",
            "```yaml",
            "prompt: '{{topic}}'",
            "```",
            "::: v-pre",
            "A {{block}} kept as written.",
            ":::",
            "Prose {{...}} too.",
        ]
    )
    assert [number for number, _ in unescaped_placeholders(page)] == [1, 9]


def test_no_website_page_hands_a_placeholder_to_vue() -> None:
    found = [
        f"{page.relative_to(ROOT)}:{number}: {line[:120]}"
        for page in _pages()
        for number, line in unescaped_placeholders(page.read_text(encoding="utf-8"))
    ]
    assert not found, (
        "Wrap these placeholders in <span v-pre>…</span>; Vue reads {{ as an expression, "
        "so they render empty or break the website build:\n" + "\n".join(found)
    )
