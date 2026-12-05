"""The website documents only what Raticode has: Organizations and Swarms were removed."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WEBSITE = ROOT / "website"

# Raticode's own removed features. Other products' words stay allowed: LinkedIn's
# "registered organizations", an OpenAI "provider organization", "your organization's
# install policy", a provider's spend cap, and Docker's own Swarm mode.
REMOVED = [
    re.compile(r"\bOrganizations\b"),
    re.compile(r"\borgani[sz]ation (?:workers?|tickets?|boards?|plugin|employees?)\b", re.I),
    re.compile(r"\bRaticode (?:org|swarm)\b"),
    re.compile(r"\bswarms?\b(?! stack)", re.I),
    re.compile(r"\bTeams & devices\b"),
]


def _pages() -> list[Path]:
    pages = [WEBSITE / "index.md", *sorted((WEBSITE / "docs").rglob("*.md"))]
    pages += sorted((WEBSITE / ".vitepress").glob("*.ts"))
    pages += sorted((WEBSITE / "data").glob("*.ts"))
    return [page for page in pages if "node_modules" not in page.parts]


def test_website_docs_do_not_describe_removed_features() -> None:
    found = []
    for page in _pages():
        for number, line in enumerate(page.read_text(encoding="utf-8").splitlines(), 1):
            for pattern in REMOVED:
                match = pattern.search(line)
                if match:
                    found.append(f"{page.relative_to(ROOT)}:{number}: {match.group(0)!r}")
    assert not found, "Removed features still in the website docs:\n" + "\n".join(found)
