"""Owner-only files: the rule ``--token-file`` and the headless secrets folder check,
and the writers that make files only this account can read (mode 600)."""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path


def private_file_problem(info: os.stat_result, *, secret: bool) -> str | None:
    """Why a file fails the owner-only rule, or None when it passes.

    The file must be a regular file that belongs to this account. Other accounts may not
    change it, and for a ``secret`` they may not read it either (mode 600 or 400).
    Windows has no such modes, so nothing is checked there.
    """
    if sys.platform == "win32":
        return None
    if not stat.S_ISREG(info.st_mode):
        return "must be a regular file"
    if info.st_uid != os.getuid():
        return "belongs to another account"
    if info.st_mode & (0o077 if secret else 0o022):
        needed = "600" if secret else "go-w"
        return f"is open to other accounts; run chmod {needed} on it"
    return None


def write_private_text(path: Path, text: str) -> None:
    """Write [text] to [path], readable only by this account (0600), never via a symlink.

    An older file at [path] is replaced in place, and its mode is set to 0600 too.
    """
    _write(path, text, os.O_TRUNC)


def create_private_text(path: Path, text: str) -> None:
    """Write [text] to a new file only this account can read (0600).

    Raises FileExistsError when anything, a symlink included, is already at [path].
    """
    _write(path, text, os.O_EXCL)


def _write(path: Path, text: str, mode_flag: int) -> None:
    flags = os.O_WRONLY | os.O_CREAT | mode_flag | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        if sys.platform != "win32":
            os.fchmod(handle.fileno(), 0o600)
        handle.write(text.encode("utf-8"))
