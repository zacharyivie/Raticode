"""No file the repository tracks is one its own .gitignore files say to leave out.

efa098e3 committed the website's 4.7 MB VitePress dependency cache (23 generated files
under website/docs/.vitepress/cache). The next commit fixed the ignore pattern, but a
pattern never untracks a file that is already committed, so the cache stayed on dev.
"""

from __future__ import annotations

from pathlib import Path

from tests.helpers.git import git

ROOT = Path(__file__).resolve().parents[2]

# Raticode commits its decision records on purpose even though `.raticode/*` is ignored.
FORCE_ADDED_ON_PURPOSE = (".raticode/decisions/",)


def test_no_tracked_file_is_one_the_repository_ignores() -> None:
    # The autouse data-dir fixture gives git an empty HOME, so only the repository's own
    # .gitignore files and .git/info/exclude decide, never the developer's global excludes.
    listed = git(ROOT, "ls-files", "-z", "--cached", "--ignored", "--exclude-standard")
    ignored = [
        path for path in listed.split("\0") if path and not path.startswith(FORCE_ADDED_ON_PURPOSE)
    ]
    assert not ignored, (
        "These tracked files match the repository's own ignore rules, so they are "
        "generated or local files that were committed by mistake; remove them with "
        f"`git rm --cached`: {ignored[:20]} ({len(ignored)} in all)"
    )
