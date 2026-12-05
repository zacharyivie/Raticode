"""Waiting out a SQLite database that another connection is writing.

SQLite's own busy wait doesn't queue writers fairly: under steady writes one connection can
lose every turn until its timeout ends. Stores that share a database across threads and
processes start each write transaction through ``begin``, which tries again with jittered
pauses until ``lock_wait`` runs out, and log a write that held the lock too long with
``log_long_write`` so the code that made the others wait is named.

Only starting a transaction is ever retried. Nothing has run in it yet, so trying again is
always safe; statements inside a transaction are never retried here.
"""

from __future__ import annotations

import logging
import random
import sqlite3
import sys
import time
from collections.abc import Set as AbstractSet
from pathlib import Path
from types import FrameType

logger = logging.getLogger(__name__)

# How long SQLite waits for another writer on each try.
BUSY_TIMEOUT = 15.0
# How long a write waits in all before "database is locked" reaches its caller.
LOCK_WAIT = 45.0
# A write holding the lock longer than this is logged, naming its code.
SLOW_WRITE = 5.0


def database_busy(exc: BaseException) -> bool:
    """Whether ``exc`` is SQLite saying another connection holds the lock (it passes)."""
    if not isinstance(exc, sqlite3.OperationalError):
        return False
    code = getattr(exc, "sqlite_errorcode", None)
    if isinstance(code, int) and code & 0xFF in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
        return True
    return str(exc).startswith(("database is locked", "database table is locked"))


def begin(
    db: sqlite3.Connection,
    statement: str = "BEGIN IMMEDIATE",
    *,
    lock_wait: float = LOCK_WAIT,
    name: str = "the database",
    log: logging.Logger = logger,
) -> None:
    """Start a transaction, trying again with jittered backoff while another write holds
    the lock, for up to ``lock_wait`` seconds in all. ``name`` is the database in the log."""
    deadline = time.monotonic() + lock_wait
    attempt = 0
    while True:
        try:
            db.execute(statement)
            return
        except sqlite3.OperationalError as exc:
            if not database_busy(exc) or time.monotonic() >= deadline:
                raise
            attempt += 1
            pause = min(2.0, 0.05 * 2**attempt) * random.uniform(0.5, 1.0)
            log.debug("%s is busy; trying again in %.2f s", name, pause)
            time.sleep(min(pause, max(0.0, deadline - time.monotonic())))


def log_long_write(
    held: float,
    *,
    limit: float = SLOW_WRITE,
    name: str,
    store_file: str,
    store_functions: AbstractSet[str],
    log: logging.Logger = logger,
) -> None:
    """Warn when a write held ``name`` over ``limit`` seconds, naming the code that held it.

    ``store_file`` and ``store_functions`` are the store's own connection helpers, left out
    of the named code with this module and ``contextlib``.
    """
    if held <= limit:
        return
    log.warning(
        "A write held %s for %.1f s, so other writes waited: %s",
        name,
        held,
        _holder(store_file, store_functions),
    )


def _holder(store_file: str, store_functions: AbstractSet[str]) -> str:
    """The code that held the write ending now: its first three frames past the plumbing."""
    frames: list[str] = []
    frame: FrameType | None = sys._getframe(1)
    while frame is not None and len(frames) < 3:
        name, code = frame.f_code.co_filename, frame.f_code.co_name
        plumbing = (
            name == __file__
            or name.endswith("contextlib.py")
            or (name == store_file and code in store_functions)
        )
        if not plumbing:
            frames.append(f"{Path(name).name}:{frame.f_lineno} {code}")
        frame = frame.f_back
    return " <- ".join(frames) or "unknown"
