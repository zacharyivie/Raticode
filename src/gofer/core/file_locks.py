"""One blocking lock across threads and processes, held on a lock file.

Callers that read, change and rewrite a shared file (the app, the CLI and a running
workflow can all do it at once) hold this around the whole change. The lock file is
opened without following a symlink, so a link planted at its path can't make
Raticode create or truncate a file somewhere else.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl


@contextmanager
def exclusive_file_lock(path: Path) -> Iterator[None]:
    """Hold an exclusive lock on ``path``, waiting for any other holder.

    Creates the parent folder and the lock file (mode 0600) when missing. Raises
    ``OSError`` when the file can't be opened, including when ``path`` is a symlink.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags, 0o600)
    try:
        if sys.platform == "win32":
            msvcrt.locking(descriptor, msvcrt.LK_LOCK, 1)
        else:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if sys.platform == "win32":
                os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
    finally:
        os.close(descriptor)
