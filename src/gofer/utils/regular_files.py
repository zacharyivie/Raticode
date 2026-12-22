"""Read a file from a folder a turn can write, without following a link or waiting on a FIFO.

A turn may leave a link, a FIFO or a device where Raticode expects a file. A link as the
last part of the path is refused (O_NOFOLLOW), a FIFO or device opens without waiting for
a writer (O_NONBLOCK) and is then refused, and every check runs on the open descriptor,
so nothing can be swapped in between the check and the read.

Folders whose files have stricter rules keep their own readers: ``secrets_folder``
(ownership and mode), ``git_pointer`` (git's own reading rules) and
``atomic_output.open_binary_input`` (no link anywhere in the path).
"""

from __future__ import annotations

import os
import stat

StrPath = str | os.PathLike[str]


def _flags() -> int:
    # Read here, not at import, and each through getattr: Windows lacks O_NOFOLLOW,
    # O_NONBLOCK and O_CLOEXEC, and only Windows has O_BINARY.
    return (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_BINARY", 0)
    )


def open_regular(
    path: StrPath, *, limit: int | None = None, dir_fd: int | None = None
) -> int | None:
    """A read descriptor on ``path`` when it is a regular file of at most ``limit`` bytes.

    None when it is missing, a link, a FIFO, a device, a folder, larger than ``limit`` or
    can't be opened. With ``dir_fd``, ``path`` is a name inside that open folder. The
    caller closes the descriptor.
    """
    try:
        fd = os.open(path, _flags(), dir_fd=dir_fd)
    except (OSError, ValueError):
        return None
    try:
        info = os.fstat(fd)
        if stat.S_ISREG(info.st_mode) and (limit is None or info.st_size <= limit):
            return fd
    except OSError:
        pass
    os.close(fd)
    return None


def read_regular(path: StrPath, limit: int) -> bytes | None:
    """At most ``limit + 1`` bytes of the regular file ``path``, or None.

    None for anything ``open_regular`` refuses, a file larger than ``limit`` included. A
    file that grows past ``limit`` after it was checked comes back with ``limit + 1``
    bytes, so a caller can tell it is oversized.
    """
    fd = open_regular(path, limit=limit)
    if fd is None:
        return None
    try:
        with os.fdopen(fd, "rb") as handle:
            return handle.read(max(limit, 0) + 1)
    except OSError:
        return None
