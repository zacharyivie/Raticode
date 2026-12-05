"""Skip a test that needs a Unix socket where this process can't make one.

Raticode's Claude sandbox for unattended turns (and other seccomp filters) refuses
``socket(AF_UNIX)`` with EPERM, so a test that binds one would fail there for a reason
that has nothing to do with the code it checks. On a normal desktop these tests run.
"""

from __future__ import annotations

import os
import socket
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest


def unix_socket_refusal() -> str | None:
    """Why this process can't make a Unix socket, or None when it can."""
    if not hasattr(socket, "AF_UNIX"):
        return "this platform has no Unix sockets"
    try:
        socket.socket(socket.AF_UNIX, socket.SOCK_STREAM).close()
    except OSError as exc:
        return f"this sandbox refuses to make a Unix socket ({exc})"
    return None


def skip_without_unix_sockets() -> None:
    """Skip the running test, naming the refusal, when Unix sockets can't be made."""
    reason = unix_socket_refusal()
    if reason is not None:
        pytest.skip(reason)


def socket_file(path: Path) -> Path:
    """Make a Unix socket file at ``path`` that nothing listens on, or skip the test.

    ``mknod`` makes one without ``socket()``, which works inside sandboxes that refuse
    Unix sockets; elsewhere (macOS asks for root) the socket is bound and closed. The
    name is bound from its own folder, so a long path stays within the socket name limit.
    """
    try:
        os.mknod(path, stat.S_IFSOCK | 0o600)
        return path
    except (AttributeError, OSError):
        pass
    skip_without_unix_sockets()
    with listening_socket(path):
        pass
    return path


@contextmanager
def listening_socket(path: Path) -> Iterator[socket.socket]:
    """A Unix socket listening at ``path``, bound by its short name from its folder."""
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    before = os.getcwd()
    try:
        os.chdir(path.parent)
        server.bind(path.name)
    finally:
        os.chdir(before)
    server.listen(4)
    try:
        yield server
    finally:
        server.close()
