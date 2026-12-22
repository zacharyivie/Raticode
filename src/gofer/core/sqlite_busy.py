"""Waiting out a SQLite database that another connection is writing.

SQLite's own busy wait doesn't queue writers fairly: under steady writes one connection can
lose every turn until its timeout ends. Stores that share a database across threads and
processes start each write transaction through ``begin``, which tries again with jittered
pauses until ``lock_wait`` runs out. A write wrapped in ``watch_long_write`` that holds the
lock past ``SLOW_WRITE`` is logged twice: once while it is still open, naming the code its
thread runs at that moment, and once when it ends, naming the code that began it. A store
that marks when its commit starts (``HeldWrite.committing_since``) gets both lines told
apart: the open one says the write is still committing, and the end one says how much of
the hold was the commit, so a disk stall isn't blamed on the code that began the write.
Only file:line and function names are logged, never SQL or values.

A deferred BEGIN takes no lock, so a read meets another connection's lock at its first
statement instead. Reads start through ``begin_read``, which runs BEGIN and one one-row
read under the same retry and logs a read that waited past ``SLOW_WRITE``.

Only starting a transaction is ever retried. Nothing has run in it yet, so trying again is
always safe; statements inside a transaction are never retried here.

Readers that must never write to or create a store open it with ``read_only_store``.
"""

from __future__ import annotations

import heapq
import itertools
import logging
import random
import sqlite3
import sys
import threading
import time
from collections.abc import Callable, Iterator
from collections.abc import Set as AbstractSet
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import FrameType

logger = logging.getLogger(__name__)

# How long SQLite waits for another writer on each try.
BUSY_TIMEOUT = 15.0
# How long a write waits in all before "database is locked" reaches its caller.
LOCK_WAIT = 45.0
# A write holding the lock longer than this is logged, naming its code.
SLOW_WRITE = 5.0
# The end-of-write warning says how much of the hold was the commit when that part took
# longer than this, or than the write's own limit when that is shorter.
SLOW_COMMIT = 0.5
# The one-row read that takes a read transaction's snapshot. Every database has a schema
# table, even an empty one.
READ_PROBE = "SELECT 1 FROM sqlite_master LIMIT 1"


def database_busy(exc: BaseException) -> bool:
    """Whether ``exc`` is SQLite saying another connection holds the lock (it passes)."""
    if not isinstance(exc, sqlite3.OperationalError):
        return False
    code = getattr(exc, "sqlite_errorcode", None)
    if isinstance(code, int) and code & 0xFF in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
        return True
    return str(exc).startswith(("database is locked", "database table is locked"))


def read_only_store(path: Path, timeout: float) -> sqlite3.Connection | None:
    """Open ``path`` read-only, so a reader never takes a write lock or creates the file.

    None when there is no file. The file URI percent-encodes the path, so a folder named
    with ``#`` or ``?`` opens this file and not a cut-off path SQLite would create.
    SQLite's errors reach the caller.
    """
    if not path.is_file():
        return None
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=timeout)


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
    _start_waiting(db, lambda: db.execute(statement), lock_wait=lock_wait, name=name, log=log)


def begin_read(
    db: sqlite3.Connection,
    *,
    lock_wait: float = LOCK_WAIT,
    limit: float = SLOW_WRITE,
    name: str = "the database",
    store_file: str = "",
    store_functions: AbstractSet[str] = frozenset(),
    log: logging.Logger = logger,
) -> None:
    """Start a read and take its snapshot, waiting out a lock the way ``begin`` does.

    BEGIN and the one-row ``READ_PROBE`` run together under the retry, so the read's own
    statements start on a snapshot already taken. A read that waited over ``limit`` seconds
    is logged once, naming the code that asked for it; ``store_file`` and
    ``store_functions`` are as for ``log_long_write``.
    """

    def start() -> None:
        db.execute("BEGIN")
        db.execute(READ_PROBE).fetchone()

    began = time.monotonic()
    _start_waiting(db, start, lock_wait=lock_wait, name=name, log=log)
    waited = time.monotonic() - began
    if waited > limit:
        log.warning(
            "A read waited %.1f s for another connection to release %s: %s",
            waited,
            name,
            _named_frames(sys._getframe(1), store_file, store_functions),
        )


def _start_waiting(
    db: sqlite3.Connection,
    start: Callable[[], object],
    *,
    lock_wait: float,
    name: str,
    log: logging.Logger,
) -> None:
    """Run ``start`` until it gets past another connection's lock or ``lock_wait`` runs
    out, rolling back what a busy try opened and pausing with jittered backoff between."""
    deadline = time.monotonic() + lock_wait
    attempt = 0
    while True:
        try:
            start()
            return
        except sqlite3.OperationalError as exc:
            if db.in_transaction:
                db.rollback()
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
    committing: float = 0.0,
    name: str,
    store_file: str,
    store_functions: AbstractSet[str],
    log: logging.Logger = logger,
) -> None:
    """Warn when a write held ``name`` over ``limit`` seconds, naming the code that held it.

    ``committing`` is how many of those seconds the commit took; the warning says so when
    that part is over ``SLOW_COMMIT``, or over ``limit`` when that is shorter.
    ``store_file`` and ``store_functions`` are the store's own connection helpers, left out
    of the named code with this module and ``contextlib``.
    """
    if held <= limit:
        return
    commit_note = ""
    if committing > (min(SLOW_COMMIT, limit) if limit > 0 else SLOW_COMMIT):
        commit_note = f" ({committing:.1f} s of it committing)"
    log.warning(
        "A write held %s for %.1f s%s, so other writes waited: %s",
        name,
        held,
        commit_note,
        _holder(store_file, store_functions),
    )


def _holder(store_file: str, store_functions: AbstractSet[str]) -> str:
    """The code that held the write ending now: its first three frames past the plumbing."""
    return _named_frames(sys._getframe(1), store_file, store_functions)


def _named_frames(
    frame: FrameType | None, store_file: str, store_functions: AbstractSet[str]
) -> str:
    """The first three frames from ``frame`` outward that aren't this module, ``contextlib``
    or the store's own connection helpers, as ``file:line function`` joined by ``<-``."""
    frames: list[str] = []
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


@dataclass(eq=False)
class HeldWrite:
    """What ``watch_long_write`` yields: the store sets ``committing_since`` (a
    ``time.monotonic()`` reading) right before it commits, so the warnings can tell a slow
    commit from slow code inside the write."""

    committing_since: float | None = None


@contextmanager
def watch_long_write(
    *,
    limit: float = SLOW_WRITE,
    name: str,
    store_file: str,
    store_functions: AbstractSet[str],
    log: logging.Logger = logger,
) -> Iterator[HeldWrite]:
    """Wrap a write that already holds the lock, so one that runs past ``limit`` seconds is
    logged while it is still open, naming the code its thread runs then, and again when it
    ends through ``log_long_write``. Arguments are as for ``log_long_write``. A store that
    commits inside the block sets ``committing_since`` on the yielded ``HeldWrite`` first.

    One shared timer thread watches every open write. A ``limit`` of 0 or less logs each
    write when it ends and arms no watch, since a sample taken at once names nothing slow.
    """
    began = time.monotonic()
    held = HeldWrite()
    watch = None
    if limit > 0:
        watch = _Watch(
            thread=threading.get_ident(),
            began=began,
            write=held,
            name=name,
            store_file=store_file,
            store_functions=store_functions,
            log=log,
        )
        _watchdog.arm(watch, began + limit)
    try:
        yield held
    finally:
        if watch is not None:
            _watchdog.disarm(watch)
        ended = time.monotonic()
        committing_since = held.committing_since
        log_long_write(
            ended - began,
            limit=limit,
            committing=0.0 if committing_since is None else ended - committing_since,
            name=name,
            store_file=store_file,
            store_functions=store_functions,
            log=log,
        )


@dataclass(eq=False)
class _Watch:
    """One open write the watchdog samples if it is still open at its deadline."""

    thread: int
    began: float
    write: HeldWrite
    name: str
    store_file: str
    store_functions: AbstractSet[str]
    log: logging.Logger
    open: bool = field(default=True)


class _Watchdog:
    """The one thread that samples writes still open past their limit, started on first use.

    A write that ends only marks its watch closed; the entry leaves the queue at its
    deadline, or at once when no write is open, so the queue stays as small as the writes
    open in the last ``limit`` seconds.
    """

    def __init__(self) -> None:
        self._lock = threading.Condition()
        self._queue: list[tuple[float, int, _Watch]] = []
        self._order = itertools.count()
        self._open = 0
        self._thread: threading.Thread | None = None

    def arm(self, watch: _Watch, deadline: float) -> None:
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(
                    target=self._run, name="sqlite-long-write-watch", daemon=True
                )
                self._thread.start()
            self._open += 1
            heapq.heappush(self._queue, (deadline, next(self._order), watch))
            if self._queue[0][2] is watch:
                self._lock.notify()

    def disarm(self, watch: _Watch) -> None:
        with self._lock:
            if not watch.open:
                return
            watch.open = False
            self._open -= 1
            if not self._open:
                self._queue.clear()

    def _run(self) -> None:
        while True:
            with self._lock:
                while not self._queue:
                    self._lock.wait()
                deadline, _, watch = self._queue[0]
                wait = deadline - time.monotonic()
                if wait > 0:
                    self._lock.wait(wait)
                    continue
                heapq.heappop(self._queue)
                if not watch.open:
                    continue
                # Sampled under the lock, so the write can't end and its thread move on
                # to unrelated code before the stack is read.
                frame = sys._current_frames().get(watch.thread)
                held = time.monotonic() - watch.began
                committing = watch.write.committing_since is not None
                code = _named_frames(frame, watch.store_file, watch.store_functions)
                del frame
            try:
                watch.log.warning(
                    (
                        "A write to %s is still committing after %.1f s at %s, "
                        "so other writes wait"
                        if committing
                        else "A write is still holding %s after %.1f s at %s, "
                        "so other writes wait"
                    ),
                    watch.name,
                    held,
                    code,
                )
            except Exception:  # A failing log handler must not stop the watchdog.
                logger.debug("Couldn't log a long write", exc_info=True)


_watchdog = _Watchdog()
