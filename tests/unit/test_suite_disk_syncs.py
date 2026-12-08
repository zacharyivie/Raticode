"""The backend suite's writes don't wait for the disk (tests/conftest.py).

Every SQLite commit and atomic file write waited for an fsync, which was most of the
suite's time on a busy btrfs disk; nothing a test checks survives a power cut anyway.
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

import pytest


def test_sqlite_connections_skip_disk_syncs_unless_the_code_asks(tmp_path: Path) -> None:
    db = sqlite3.connect(tmp_path / "store.sqlite3")
    try:
        assert db.execute("PRAGMA synchronous").fetchone()[0] == 0
        # Code that sets its own level, such as the device registry's FULL, keeps it.
        db.execute("PRAGMA synchronous=FULL")
        assert db.execute("PRAGMA synchronous").fetchone()[0] == 2
    finally:
        db.close()


def test_a_file_that_is_not_a_database_still_fails_at_its_first_statement(
    tmp_path: Path,
) -> None:
    path = tmp_path / "notes.sqlite3"
    path.write_bytes(b"not a database, just text that is long enough to have a header" * 4)
    db = sqlite3.connect(path)
    try:
        with pytest.raises(sqlite3.DatabaseError):
            db.execute("SELECT name FROM sqlite_master").fetchall()
    finally:
        db.close()


def test_fsync_returns_without_touching_the_disk() -> None:
    # The real fsync refuses a descriptor that isn't open.
    assert os.fsync(-1) is None  # type: ignore[func-returns-value]
