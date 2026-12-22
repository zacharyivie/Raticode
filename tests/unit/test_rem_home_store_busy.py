"""Rem's database, busy with another write, delays its writers without failing them.

These reproduce "database is locked" with a real second connection holding the write lock,
as self-work, worker turns, reviews and the reconciliation loop did on each other.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from gofer.core.sqlite_busy import READ_PROBE
from gofer.ui.rem_home import RemHome
from gofer.ui.rem_home_store import RemHomeStore, database_busy
from gofer.ui.rem_ticket_evidence import collect_replies
from tests.unit.test_rem_home import home as home


def _holder(path: Path) -> sqlite3.Connection:
    """Another connection to the store, holding its write lock until it rolls back."""
    holder = sqlite3.connect(path, timeout=0, check_same_thread=False)
    holder.execute("BEGIN IMMEDIATE")
    return holder


def _exclusive_holder(store: RemHomeStore) -> sqlite3.Connection:
    """Another connection holding the store exclusively, so even reads meet its lock.

    No connection gets an exclusive lock while another one has the log open, so the
    store's idle connection closes first; its reads still open their own connections.
    """
    store.close()
    holder = sqlite3.connect(store.path, timeout=0, check_same_thread=False, isolation_level=None)
    holder.execute("PRAGMA locking_mode=EXCLUSIVE")
    holder.execute("BEGIN EXCLUSIVE")
    return holder


def _busy_reads(monkeypatch: pytest.MonkeyPatch, times: int) -> list[str]:
    """Make the next ``times`` read snapshots fail with "database is locked", as a read
    meeting another connection's lock does at its first statement. Returns the failures."""
    failures: list[str] = []
    real_connect = sqlite3.connect

    class Busy(sqlite3.Connection):
        def execute(self, sql: str, *args: object) -> sqlite3.Cursor:  # type: ignore[override]
            if sql == READ_PROBE and len(failures) < times:
                failures.append(sql)
                raise sqlite3.OperationalError("database is locked")
            return super().execute(sql, *args)  # type: ignore[arg-type]

    def connect(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        return real_connect(*args, factory=Busy, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", connect)
    return failures


def _messages(store: RemHomeStore, thread: str) -> list[str]:
    with store.read() as db:
        return [
            str(row[0])
            for row in db.execute("SELECT id FROM thread_messages WHERE thread=?", (thread,))
        ]


def test_a_write_waits_out_another_write_that_holds_the_lock_past_sqlites_own_wait(
    tmp_path: Path,
):
    store = RemHomeStore(tmp_path)
    # SQLite's own wait is spent long before the other write ends; the retries cover it.
    store.busy_timeout = 0.05
    store.lock_wait = 10
    holder = _holder(store.path)
    threading.Timer(0.5, holder.rollback).start()
    started = time.monotonic()
    try:
        store.append_threads("thread-1", [{"id": "m-1", "role": "assistant", "body": "Hi"}])
    finally:
        holder.close()
    assert time.monotonic() - started >= 0.4
    assert _messages(store, "thread-1") == ["m-1"]


def test_a_write_gives_up_with_database_is_locked_once_its_wait_runs_out(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    store.busy_timeout = 0.05
    store.lock_wait = 0.3
    holder = _holder(store.path)
    try:
        with pytest.raises(sqlite3.OperationalError) as raised:
            store.append_threads("thread-1", [{"id": "m-1", "role": "assistant", "body": "Hi"}])
    finally:
        holder.close()
    assert database_busy(raised.value)
    assert not database_busy(sqlite3.OperationalError("no such table: nothing"))
    assert _messages(store, "thread-1") == []


def test_a_read_whose_first_statement_finds_the_database_locked_twice_still_returns_its_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    store = RemHomeStore(tmp_path)
    store.append_threads("thread-1", [{"id": "m-1", "role": "assistant", "body": "Hi"}])
    store.lock_wait = 10
    failures = _busy_reads(monkeypatch, 2)
    with caplog.at_level(logging.WARNING, logger="gofer.ui.rem_home_store"):
        assert _messages(store, "thread-1") == ["m-1"]
    assert len(failures) == 2
    # A short wait under the slow-read limit is not logged.
    assert not caplog.records


def test_a_read_that_stays_busy_past_its_wait_raises_database_is_locked(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    store.append_threads("thread-1", [{"id": "m-1", "role": "assistant", "body": "Hi"}])
    store.busy_timeout = 0.05
    store.lock_wait = 0.3
    holder = _exclusive_holder(store)
    started = time.monotonic()
    try:
        with pytest.raises(sqlite3.OperationalError, match="database is locked") as raised:
            _messages(store, "thread-1")
    finally:
        holder.close()
    # It kept trying for its whole wait, not just SQLite's own.
    assert time.monotonic() - started >= 0.3
    assert database_busy(raised.value)
    assert _messages(store, "thread-1") == ["m-1"]


def test_a_read_waits_out_an_exclusive_lock_that_ends_within_its_wait(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    store.append_threads("thread-1", [{"id": "m-1", "role": "assistant", "body": "Hi"}])
    store.busy_timeout = 0.05
    store.lock_wait = 10
    holder = _exclusive_holder(store)
    threading.Timer(0.5, holder.close).start()
    started = time.monotonic()
    assert _messages(store, "thread-1") == ["m-1"]
    assert time.monotonic() - started >= 0.4


def test_a_read_that_waited_long_is_logged_with_the_code_that_asked_for_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    store = RemHomeStore(tmp_path)
    store.slow_read = 0.0
    _busy_reads(monkeypatch, 1)
    with caplog.at_level(logging.WARNING, logger="gofer.ui.rem_home_store"):
        _messages(store, "thread-1")
    [warning] = [r.getMessage() for r in caplog.records]
    assert "A read waited" in warning and "Rem's database" in warning
    # The frames start at the code that asked, past the store's own helpers.
    assert warning.split(": ", 1)[1].startswith("test_rem_home_store_busy.py:")
    assert "_messages" in warning
    assert "test_a_read_that_waited_long_is_logged_with_the_code_that_asked_for_it" in warning
    assert "rem_home_store.py" not in warning and "sqlite_busy.py" not in warning


def test_a_long_write_is_logged_with_the_code_that_held_it(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    store = RemHomeStore(tmp_path)
    store.slow_write = 0.0
    with caplog.at_level(logging.WARNING, logger="gofer.ui.rem_home_store"):
        with store.connect() as db:
            store.set_setting(db, "probe", {"ok": True})
        with store.read() as db:
            store.setting(db, "probe")
    warnings = [r.getMessage() for r in caplog.records]
    # One warning, for the write only, naming this test as the code that held it.
    assert len(warnings) == 1
    assert "held Rem's database" in warnings[0]
    assert "test_a_long_write_is_logged_with_the_code_that_held_it" in warnings[0]


def test_a_self_work_pass_that_finds_the_database_busy_is_skipped_without_an_error(
    home: RemHome, caplog: pytest.LogCaptureFixture
):
    """The pass that met the lock is skipped quietly and the next one runs."""
    home.store.busy_timeout = 0.05
    home.store.lock_wait = 0.2
    real = home.self_work.tick
    holder = sqlite3.connect(home.store.path, timeout=0)
    passes: list[str] = []

    def busy() -> None:
        holder.execute("BEGIN IMMEDIATE")
        try:
            real()
        finally:
            holder.rollback()
            passes.append("busy")

    def free() -> None:
        real()
        passes.append("free")

    try:
        with caplog.at_level(logging.DEBUG, logger="gofer"):
            home.self_work.tick = busy  # type: ignore[method-assign]
            home.next_self_work = 0
            home.tick()
            home.self_work.tick = free  # type: ignore[method-assign]
            home.next_self_work = 0
            home.tick()
    finally:
        holder.close()

    assert passes == ["busy", "free"]
    logged = [r.getMessage() for r in caplog.records]
    assert any(m.startswith("Rem self-work skipped a pass") for m in logged), logged
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING or r.exc_info]
    assert not any("recovered" in m for m in logged)


def test_saving_a_reply_reads_only_its_threads_run(tmp_path: Path):
    """Ticket evidence is gathered inside the write that saves a reply, so it must never
    read every run: on a big database that held the lock for over a second per reply."""
    store = RemHomeStore(tmp_path)
    statements: list[str] = []
    reply = {
        "id": "reply-1",
        "role": "assistant",
        "kind": "final",
        "body": f"Done: [log](<{tmp_path / 'check.log'}>)",
    }
    with store.connect() as db:
        db.set_trace_callback(statements.append)
        collect_replies(db, "thread-1", [reply], tmp_path)
        db.set_trace_callback(None)
        reads = [s for s in statements if "runs" in s and s.lstrip().upper().startswith("SELECT")]
        assert reads
        for statement in reads:
            plan = [row[3] for row in db.execute("EXPLAIN QUERY PLAN " + statement)]
            assert not [step for step in plan if step.startswith("SCAN")], (statement, plan)
