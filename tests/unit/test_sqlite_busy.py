"""A write that holds a database past its limit is named while it is still open.

The end-of-write warning names only the line that began the write; these check that the
shared watchdog samples the code the holder runs at the limit, once, that a short write
logs nothing, and that a slow commit is told apart from slow code inside the write.
"""

from __future__ import annotations

import inspect
import logging
import sqlite3
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from gofer.core.sqlite_busy import read_only_store, watch_long_write
from gofer.ui.rem_home_store import RemHomeStore


class _Warnings(logging.Handler):
    """Collects warning messages and releases ``first`` when one arrives."""

    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.messages: list[str] = []
        self.first = threading.Lock()
        self.first.acquire()

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())
        if self.first.locked():
            self.first.release()


@pytest.fixture
def warnings() -> Iterator[_Warnings]:
    handler = _Warnings()
    log = logging.getLogger("gofer.ui.rem_home_store")
    level = log.level
    log.setLevel(logging.WARNING)
    log.addHandler(handler)
    try:
        yield handler
    finally:
        log.removeHandler(handler)
        log.setLevel(level)


def slow_step(db: sqlite3.Connection, warnings: _Warnings) -> None:
    """A step inside a write that keeps the lock until the watchdog has named it."""
    db.execute("INSERT OR REPLACE INTO settings VALUES('probe', '{}')")
    # A lock wait is a C call, so this line is the innermost frame the watchdog sees.
    assert warnings.first.acquire(timeout=30), "no warning while the write was open"


def _wait_line() -> int:
    lines, first = inspect.getsourcelines(slow_step)
    return first + next(i for i, line in enumerate(lines) if "first.acquire" in line)


def test_a_write_open_past_its_limit_is_named_at_the_step_it_is_running(
    tmp_path: Path, warnings: _Warnings
):
    store = RemHomeStore(tmp_path)
    store.slow_write = 0.1
    with store.connect() as db:
        slow_step(db, warnings)
        # One sample per write, however long it stays open.
        time.sleep(0.3)
        assert len(warnings.messages) == 1, warnings.messages
        still_open = warnings.messages[0]
    assert still_open.startswith("A write is still holding Rem's database after ")
    assert f" at test_sqlite_busy.py:{_wait_line()} slow_step <- " in still_open
    assert "test_a_write_open_past_its_limit_is_named_at_the_step_it_is_running" in still_open
    # Only code locations: no SQL from the step.
    assert "INSERT" not in still_open and "probe" not in still_open
    # The end-of-write warning still follows, once the write ends.
    assert len(warnings.messages) == 2
    assert warnings.messages[1].startswith("A write held Rem's database for ")


def test_a_write_shorter_than_its_limit_logs_nothing(tmp_path: Path, warnings: _Warnings):
    store = RemHomeStore(tmp_path)
    store.slow_write = 0.5
    with store.connect() as db:
        store.set_setting(db, "probe", {"ok": True})
    # Past the limit the write is over, so the watchdog has nothing to sample.
    time.sleep(0.8)
    assert warnings.messages == []


class _SlowCommit(sqlite3.Connection):
    """A connection whose commit stalls, as on a disk that is slow to sync."""

    def commit(self) -> None:
        time.sleep(0.3)
        super().commit()


def _slow_commits(monkeypatch: pytest.MonkeyPatch) -> None:
    real = sqlite3.connect
    monkeypatch.setattr(
        sqlite3, "connect", lambda *args, **kwargs: real(*args, factory=_SlowCommit, **kwargs)
    )


def test_a_slow_commit_is_named_as_the_commit(
    tmp_path: Path, warnings: _Warnings, monkeypatch: pytest.MonkeyPatch
):
    store = RemHomeStore(tmp_path)
    store.slow_write = 0.1
    _slow_commits(monkeypatch)
    with store.connect() as db:
        store.set_setting(db, "probe", {"ok": True})
    assert len(warnings.messages) == 2, warnings.messages
    still_open, held = warnings.messages
    assert "still committing" in still_open and " at " in still_open
    assert "still holding" not in still_open
    assert held.startswith("A write held Rem's database for ")
    assert "of it committing)" in held
    # Still only the store's name and code frames: no SQL or data.
    for message in warnings.messages:
        assert "INSERT" not in message and "probe" not in message
    with store.read() as db:
        assert store.setting(db, "probe") == {"ok": True}


def test_slow_code_inside_a_write_is_not_blamed_on_the_commit(
    tmp_path: Path, warnings: _Warnings
):
    store = RemHomeStore(tmp_path)
    store.slow_write = 0.1
    with store.connect() as db:
        store.set_setting(db, "probe", {"ok": True})
        time.sleep(0.3)
    assert len(warnings.messages) == 2, warnings.messages
    still_open, held = warnings.messages
    assert "still holding Rem's database" in still_open
    assert "still committing" not in still_open
    assert held.startswith("A write held Rem's database for ")
    assert "of it committing" not in held


def test_a_failed_write_rolls_back_and_never_commits(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    with pytest.raises(RuntimeError), store.connect() as db:
        store.set_setting(db, "probe", {"ok": True})
        raise RuntimeError("stop")
    with store.read() as db:
        assert store.setting(db, "probe") == {}


def test_another_store_opts_in_through_the_same_helper(tmp_path: Path):
    log = logging.getLogger("tests.unit.test_sqlite_busy.other_store")
    handler = _Warnings()
    log.addHandler(handler)
    log.setLevel(logging.WARNING)
    db = sqlite3.connect(tmp_path / "other.db", isolation_level=None)
    try:
        db.execute("BEGIN IMMEDIATE")
        with watch_long_write(
            limit=0.1,
            name="the other database",
            store_file=__file__,
            store_functions=frozenset(),
            log=log,
        ):
            assert handler.first.acquire(timeout=30)
        db.execute("COMMIT")
    finally:
        db.close()
        log.removeHandler(handler)
    assert len(handler.messages) == 2, handler.messages
    assert "still holding the other database" in handler.messages[0]
    assert "test_another_store_opts_in_through_the_same_helper" in handler.messages[0]
    assert handler.messages[1].startswith("A write held the other database for ")


def test_read_only_store_opens_nothing_when_missing_and_never_writes(tmp_path):
    folder = tmp_path / "a#b?c"
    folder.mkdir()
    path = folder / "store.sqlite3"
    beside = sorted(tmp_path.iterdir())
    assert read_only_store(path, timeout=1) is None
    assert sorted(tmp_path.iterdir()) == beside
    assert list(folder.iterdir()) == []

    with sqlite3.connect(path) as made:
        made.execute("CREATE TABLE notes(text TEXT)")
        made.execute("INSERT INTO notes VALUES('kept')")
    made.close()
    db = read_only_store(path, timeout=1)
    assert db is not None
    try:
        assert db.execute("SELECT text FROM notes").fetchall() == [("kept",)]
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            db.execute("INSERT INTO notes VALUES('lost')")
    finally:
        db.close()
