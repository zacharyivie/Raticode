"""The usage ledger keeps a call's row through a busy database instead of dropping it.

A real second connection holds usage.sqlite3: a long read, which WAL lets a write pass,
and another write past SQLite's own 10 s wait, which the shared retry in
gofer.core.sqlite_busy waits out within the ledger's total wait.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from pathlib import Path

import pytest

from gofer.core import usage_ledger
from gofer.core.usage_ledger import USAGE_SCHEMA, record_invocation, usage_db


def _ledger(tmp_path: Path) -> Path:
    with usage_db(tmp_path):
        pass
    return tmp_path / "usage.sqlite3"


def _saved(path: Path, invocation_id: str) -> bool:
    db = sqlite3.connect(path, timeout=0)
    try:
        row = db.execute("SELECT 1 FROM usage_invocations WHERE id=?", (invocation_id,))
        return row.fetchone() is not None
    finally:
        db.close()


def _record(tmp_path: Path, invocation_id: str) -> None:
    record_invocation(
        invocation_id=invocation_id,
        provider="codex",
        model="gpt-test",
        metadata={"input_tokens": 3, "output_tokens": 4},
        data_dir=tmp_path,
    )


class _Holder:
    """Another connection holding the ledger with ``statement`` until ``seconds`` pass."""

    def __init__(self, path: Path, statement: str, seconds: float) -> None:
        self.db = sqlite3.connect(path, timeout=0, check_same_thread=False)
        self.db.execute(statement)
        if statement == "BEGIN":
            # A deferred transaction takes its read snapshot at its first read.
            self.db.execute("SELECT COUNT(*) FROM usage_invocations").fetchone()
        self.released = threading.Event()
        self.timer = threading.Timer(seconds, self.release)
        self.timer.start()

    def release(self) -> None:
        self.db.rollback()
        self.released.set()

    def close(self) -> None:
        self.timer.cancel()
        if not self.released.is_set():
            self.release()
        self.db.close()


def test_a_call_is_saved_while_another_connection_reads_the_ledger_for_12_s(tmp_path: Path):
    path = _ledger(tmp_path)
    holder = _Holder(path, "BEGIN", 12)
    try:
        assert holder.db.in_transaction
        _record(tmp_path, "inv-during-read")
        # The write didn't wait for the read: WAL lets it commit beside it.
        assert not holder.released.is_set()
        assert _saved(path, "inv-during-read")
    finally:
        holder.close()
    with usage_db(tmp_path) as db:
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_a_call_waits_out_another_write_past_sqlites_own_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # The ledger's whole wait is longer than SQLite's own (10 s and 30 s), so a write
    # held past SQLite's wait is still waited out. Scaled down here to keep the test short.
    assert usage_ledger.USAGE_LOCK_WAIT > usage_ledger.USAGE_BUSY_TIMEOUT
    monkeypatch.setattr(usage_ledger, "USAGE_BUSY_TIMEOUT", 0.2)
    monkeypatch.setattr(usage_ledger, "USAGE_LOCK_WAIT", 5.0)
    path = _ledger(tmp_path)
    holder = _Holder(path, "BEGIN IMMEDIATE", 0.6)
    started = time.monotonic()
    try:
        _record(tmp_path, "inv-after-write")
    finally:
        holder.close()
    # It waited for the other write to end instead of giving up after SQLite's wait.
    assert time.monotonic() - started >= 0.55
    assert holder.released.is_set()
    assert _saved(path, "inv-after-write")


def test_a_call_still_blocked_after_the_whole_wait_is_logged_with_its_invocation_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    path = _ledger(tmp_path)
    monkeypatch.setattr(usage_ledger, "USAGE_BUSY_TIMEOUT", 0.05)
    monkeypatch.setattr(usage_ledger, "USAGE_LOCK_WAIT", 0.4)
    holder = _Holder(path, "BEGIN IMMEDIATE", 30)
    started = time.monotonic()
    try:
        with caplog.at_level(logging.DEBUG, logger="gofer.core.usage_ledger"):
            _record(tmp_path, "inv-held-past-wait")
        elapsed = time.monotonic() - started
    finally:
        holder.close()
    assert 0.3 <= elapsed < 5
    assert not _saved(path, "inv-held-past-wait")
    retries = [r.getMessage() for r in caplog.records if "trying again" in r.getMessage()]
    assert retries and all(m.startswith("the usage ledger is busy") for m in retries)
    [warning] = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert "inv-held-past-wait" in warning
    assert "OperationalError" in warning


def test_an_older_rollback_journal_ledger_switches_to_wal_at_its_next_open(tmp_path: Path):
    path = _ledger(tmp_path)
    db = sqlite3.connect(path)
    db.execute("PRAGMA journal_mode=DELETE")
    db.execute(f"PRAGMA user_version={USAGE_SCHEMA - 1}")
    db.commit()
    db.close()

    _record(tmp_path, "inv-after-upgrade")

    db = sqlite3.connect(path)
    try:
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert db.execute("PRAGMA user_version").fetchone()[0] == USAGE_SCHEMA
    finally:
        db.close()
    assert _saved(path, "inv-after-upgrade")


def test_a_failed_write_is_rolled_back_and_leaves_no_transaction_open(tmp_path: Path):
    path = _ledger(tmp_path)
    with pytest.raises(RuntimeError):
        with usage_db(tmp_path, write=True) as db:
            db.execute("INSERT INTO usage_meta VALUES ('probe', 'x')")
            raise RuntimeError("stop")
    with usage_db(tmp_path) as db:
        assert db.execute("SELECT 1 FROM usage_meta WHERE key='probe'").fetchone() is None
    # Nothing still holds the write lock.
    other = sqlite3.connect(path, timeout=0)
    try:
        other.execute("BEGIN IMMEDIATE")
        other.rollback()
    finally:
        other.close()
