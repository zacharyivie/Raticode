"""Read the files that send git to another folder, the way git reads them.

A ``.git`` file (a linked worktree's or a submodule's checkout) names the git folder
git uses, and a ``commondir`` names the folder whose config, hooks and objects a linked
worktree's git folder shares. Git takes only a ``.git`` file that starts with exactly
``gitdir: `` on its first line, drops the line ends at the end of the file and stops at
the first NUL, so padding and trailing bytes after a NUL don't change the folder named.
Reading them any other way lets a file git refuses count as a checkout, or one git
follows go unfound.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

# The longest path a ``.git`` file or ``commondir`` is followed to: the system's longest
# path (PATH_MAX). Git can't open a longer one a ``.git`` file names, but it resolves a
# ``commondir`` one folder at a time, so a longer one there refuses the turn.
_POINTER_PATH_LIMIT = 4096
# Git takes a ``.git`` file of up to 1 MiB, line ends after the path included
# (read_gitfile_gently), and reads a ``commondir`` whole at any size. Line ends past the
# path are read up to here, and a ``commondir`` still going refuses the turn.
_POINTER_SCAN_LIMIT = 1 << 20
_POINTER_CHUNK = 64 * 1024
_GITFILE_PREFIX = b"gitdir: "
# Never through a link, never waiting on a pipe, and bytes as written on Windows, which
# has none of the first two.
_OPEN_FLAGS = (
    os.O_RDONLY
    | getattr(os, "O_NOFOLLOW", 0)
    | getattr(os, "O_NONBLOCK", 0)
    | getattr(os, "O_BINARY", 0)
)


class NestedGitPointerUnreadable(ValueError):
    """A nested repository's ``commondir`` that git can follow but Raticode can't read
    within its limits, so the folder it names would go unprotected. The turn is
    refused instead."""


class NestedRepositoryScanTooLarge(NestedGitPointerUnreadable):
    """A turn's folder with more folders than Raticode looks through for nested
    repositories, so one past the limit would go unprotected. The turn is refused."""


def gitfile_folder(dot_git: Path) -> Path | None:
    """The folder the ``.git`` file ``dot_git`` names, or None when git can't use it.

    A relative path is taken from the file's folder, as git takes it. The folder isn't
    looked up or checked to be a repository. None too for a link, a folder or a file
    that can't be read.
    """
    named = pointer_path(read_pointer(dot_git, gitfile=True))
    return dot_git.parent / named if named is not None else None


def read_pointer(path: Path, *, gitfile: bool) -> bytes | None:
    """The path the regular file ``path`` names, read as git reads it, or None when git
    can't use it. Opened without following a link or waiting on a pipe.

    ``gitfile`` is True for a ``.git`` file, which must start ``gitdir: `` and be no
    larger than 1 MiB, and False for a ``commondir``. Git drops the line ends at the end
    of the file and then stops at the first NUL, so the path is what comes before a NUL,
    or the whole file less its trailing CR and LF. Only the start of the file is kept,
    and the line ends after it are read no further than ``_POINTER_SCAN_LIMIT``.

    A ``.git`` file naming a path longer than ``_POINTER_PATH_LIMIT`` is one git can't
    open. A ``commondir`` that long, or with line ends past the scan limit, is one git can
    follow but this can't, so it raises ``NestedGitPointerUnreadable``.
    """
    prefix = _GITFILE_PREFIX if gitfile else b""
    keep = len(prefix) + _POINTER_PATH_LIMIT
    if not hasattr(os, "O_NOFOLLOW") and os.path.islink(path):
        return None
    try:
        fd = os.open(path, _OPEN_FLAGS)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or (gitfile and info.st_size > _POINTER_SCAN_LIMIT):
            return None
        head = _read_bytes(fd, keep + 1)
        end = head.find(b"\0")
        named = head[:end] if end >= 0 else head.rstrip(b"\r\n")
        # A NUL ends the path within what was read, so only a path without one can be
        # longer, or be followed by more line ends than were read.
        rest = "long" if len(named) > keep else "line ends"
        if rest == "line ends" and end < 0 and len(head) > keep:
            rest = _line_ends_left(fd, len(head))
    except OSError:
        return None
    finally:
        os.close(fd)
    if not named.startswith(prefix):
        return None
    if rest == "line ends":
        return named[len(prefix) :]
    if gitfile:
        return None
    if rest == "long":
        raise NestedGitPointerUnreadable(
            f"{path} names a git folder by a path longer than {_POINTER_PATH_LIMIT} bytes, "
            "which git can follow but Raticode can't, so the hooks and config there "
            "couldn't be kept read-only. Shorten or remove that file to run the turn."
        )
    raise NestedGitPointerUnreadable(
        f"{path} is larger than 1 MiB, which git reads but Raticode doesn't, so the hooks "
        "and config of the git folder it names couldn't be kept read-only. Remove the "
        "blank lines at its end to run the turn."
    )


def pointer_path(data: bytes | None) -> Path | None:
    """The path ``read_pointer`` read, or None for none."""
    return Path(os.fsdecode(data)) if data else None


def _read_bytes(fd: int, size: int) -> bytes:
    """Up to ``size`` bytes from the start of ``fd``, fewer only at the end of the file."""
    data = b""
    while len(data) < size:
        chunk = os.read(fd, min(size - len(data), _POINTER_CHUNK))
        if not chunk:
            break
        data += chunk
    return data


def _line_ends_left(fd: int, offset: int) -> str:
    """Whether ``fd`` holds only CR and LF from ``offset`` to its end.

    "line ends" when it does, "long" when another byte comes first, so the path runs
    past the line ends read so far, and "unread" past ``_POINTER_SCAN_LIMIT``.
    """
    while True:
        chunk = os.read(fd, _POINTER_CHUNK)
        if not chunk:
            return "line ends"
        if chunk.strip(b"\r\n"):
            return "long"
        offset += len(chunk)
        if offset > _POINTER_SCAN_LIMIT:
            return "unread"
