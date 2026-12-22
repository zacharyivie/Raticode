"""Remove Co-authored-by lines from a commit message, and nothing else.

Standard library only: git runs ``Raticode git-hook commit-msg FILE`` for every
commit, and ``Raticode git-hook pre-push REMOTE URL`` for every push, while
Settings > Rem > Remove Co-authored-by lines is on, so this module has to load fast.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

# A git trailer starts at the first column: the token, optional spaces, then a colon.
# Indented lines and lines that only mention the words later on are body text.
_CO_AUTHOR_LINE = re.compile(r"co-authored-by[ \t]*:", re.IGNORECASE)


def is_co_author_line(line: str) -> bool:
    return _CO_AUTHOR_LINE.match(line) is not None


def strip_co_author_lines(message: str) -> str:
    """``message`` without its Co-authored-by lines; every other character is kept.

    Lines are split on ``\\n`` only, so ``\\r\\n`` endings and other characters
    survive as they were. When a removed line was among the message's last lines,
    the blank lines left at the end are trimmed too, keeping the final newline if
    the message had one. A message with nothing but those lines becomes empty.
    """
    lines = message.split("\n")
    kept = [line for line in lines if not is_co_author_line(line)]
    if len(kept) == len(lines):
        return message
    # The last line that is neither blank nor removed; everything after it was blank
    # lines and Co-authored-by lines.
    last = max(
        (i for i, line in enumerate(lines) if line.strip() and not is_co_author_line(line)),
        default=-1,
    )
    if last < 0:
        return ""
    if not any(is_co_author_line(line) for line in lines[last + 1 :]):
        return "\n".join(kept)
    body = [line for line in lines[: last + 1] if not is_co_author_line(line)]
    return "\n".join(body) + ("\n" if message.endswith("\n") else "")


def strip_file(path: Path) -> bool:
    """Rewrite the message file without Co-authored-by lines. True when it changed."""
    raw = path.read_bytes()
    # surrogateescape keeps bytes that aren't UTF-8 exactly as they were.
    text = raw.decode("utf-8", errors="surrogateescape")
    cleaned = strip_co_author_lines(text)
    if cleaned == text:
        return False
    path.write_bytes(cleaned.encode("utf-8", errors="surrogateescape"))
    return True


def has_co_author_line(message: str) -> bool:
    return any(is_co_author_line(line) for line in message.split("\n"))


_NO_COMMIT = re.compile(r"0+")
# Pushed commits named in the refusal; the rest are counted.
_SHOWN = 10


def pushed_co_author_commits(updates: str, git: str = "git") -> list[tuple[str, str]]:
    """(commit, subject) of each commit a push would send that has a Co-authored-by line.

    ``updates`` is what git gives a pre-push hook on stdin: one ``LOCAL_REF LOCAL_OID
    REMOTE_REF REMOTE_OID`` line per ref. A commit counts as sent when neither the ref's
    old commit on the remote nor any remote-tracking branch already has it. Raises
    ``OSError`` when git can't list them.
    """
    tips: list[str] = []
    known: list[str] = []
    for line in updates.splitlines():
        parts = line.split()
        if len(parts) != 4 or _NO_COMMIT.fullmatch(parts[1]):
            continue  # A deleted ref sends nothing.
        tips.append(parts[1])
        if not _NO_COMMIT.fullmatch(parts[3]):
            known.append(parts[3])
    if not tips:
        return []
    listed = subprocess.run(
        # --ignore-missing: the remote's old commit may not be in this repository.
        [git, "log", "-z", "--format=%H%n%B", "--ignore-missing", *tips, "--not", *known]
        + ["--remotes"],
        capture_output=True,
        check=False,
    )
    if listed.returncode != 0:
        raise OSError(listed.stderr.decode("utf-8", errors="replace").strip() or "git log failed")
    found: list[tuple[str, str]] = []
    for record in listed.stdout.decode("utf-8", errors="surrogateescape").split("\0"):
        commit, _, message = record.strip("\n").partition("\n")
        if commit and has_co_author_line(message):
            found.append((commit, message.strip().split("\n", 1)[0]))
    return found


def _pre_push(updates: str) -> int:
    try:
        found = pushed_co_author_commits(updates)
    except OSError as exc:
        print(
            f"Raticode stopped this push: it couldn't check the pushed commits for "
            f"Co-authored-by lines: {exc}",
            file=sys.stderr,
        )
        return 1
    if not found:
        return 0
    shown = "\n".join(f"  {commit[:12]} {subject}" for commit, subject in found[:_SHOWN])
    more = f"\n  and {len(found) - _SHOWN} more" if len(found) > _SHOWN else ""
    print(
        "Raticode stopped this push: Settings > Rem > Remove Co-authored-by lines is on, "
        f"and {len(found)} pushed commit(s) still have a Co-authored-by line:\n"
        f"{shown}{more}\n"
        "Reword them without that line (for example with git commit --amend or "
        "git rebase -i), then push again.",
        file=sys.stderr,
    )
    return 1


def hook_main(argv: list[str]) -> int:
    """``Raticode git-hook commit-msg FILE`` and ``Raticode git-hook pre-push REMOTE URL``.

    commit-msg removes the lines. A message file it can't read or write stops the
    commit (exit 1), so a commit never goes through unchecked while the setting is on.
    pre-push stops a push that would send a commit still holding one: commits made
    with ``git commit-tree``, ``cherry-pick``, ``rebase`` or ``--no-verify`` never ran
    commit-msg.
    """
    if len(argv) == 3 and argv[0] == "pre-push":
        return _pre_push(sys.stdin.read())
    if len(argv) != 2 or argv[0] != "commit-msg":
        print(
            "usage: Raticode git-hook commit-msg MESSAGE_FILE\n"
            "       Raticode git-hook pre-push REMOTE URL",
            file=sys.stderr,
        )
        return 2
    try:
        strip_file(Path(argv[1]))
    except OSError as exc:
        print(
            f"Raticode couldn't remove Co-authored-by lines from {argv[1]}: {exc}",
            file=sys.stderr,
        )
        return 1
    return 0
