"""Rem's ``due`` pass skips decoding every task while nothing was written or came due."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any

import pytest

from gofer.ui.rem_home import RemHome
from gofer.ui.rem_home_store import RemHomeStore
from tests.unit.test_rem_home import home as home
from tests.unit.test_rem_task_after import after, later, run_with, runs

FULL_READ = "SELECT id, body FROM tasks"
AT = datetime.fromisoformat("2099-01-01T09:00:00+00:00")


def traced(store: RemHomeStore, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every statement the store's connections run from now on."""
    statements: list[str] = []
    connect = store.connect

    @contextmanager
    def watched(*, write: bool = True) -> Iterator[sqlite3.Connection]:
        with connect(write=write) as db:
            db.set_trace_callback(statements.append)
            yield db

    monkeypatch.setattr(store, "connect", watched)
    return statements


def full_reads(statements: list[str]) -> int:
    return sum(statement.strip() == FULL_READ for statement in statements)


def test_ticks_with_nothing_written_or_due_read_the_tasks_once(
    home: RemHome, monkeypatch: pytest.MonkeyPatch
):
    task = later(home, "Audit")
    statements = traced(home.store, monkeypatch)
    clock = AT - timedelta(hours=1)
    for tick in range(8):
        home.store.due(clock + timedelta(seconds=tick))
    assert full_reads(statements) == 1

    with home.store.connect() as db:
        saved = home.store.get(db, "tasks", task["id"])
        saved["title"] = "Audit again"
        home.store.put(db, "tasks", saved)
    home.store.due(clock + timedelta(seconds=9))
    assert full_reads(statements) == 2
    home.store.due(clock + timedelta(seconds=10))
    assert full_reads(statements) == 2
    assert runs(home.store, task["id"]) == []


def test_a_task_starts_on_the_first_tick_after_its_time(
    home: RemHome, monkeypatch: pytest.MonkeyPatch
):
    task = later(home, "Audit")
    statements = traced(home.store, monkeypatch)
    home.store.due(AT - timedelta(seconds=1))
    home.store.due(AT - timedelta(milliseconds=250))
    assert full_reads(statements) == 1
    assert runs(home.store, task["id"]) == []

    home.store.due(AT)
    assert full_reads(statements) == 2
    (started,) = runs(home.store, task["id"])
    assert started["scheduled_for"] == AT.isoformat()


def test_a_task_that_failed_to_start_is_tried_again_next_tick(
    home: RemHome, monkeypatch: pytest.MonkeyPatch
):
    task = later(home, "Audit")
    home.store.due(AT - timedelta(seconds=1))
    add_run = home.store.add_run
    calls: list[str] = []

    def failing_once(*args: Any, **kwargs: Any) -> dict[str, Any]:
        calls.append("add_run")
        if len(calls) == 1:
            raise RuntimeError("disk hiccup")
        return add_run(*args, **kwargs)

    monkeypatch.setattr(home.store, "add_run", failing_once)
    with pytest.raises(RuntimeError):
        home.store.due(AT)
    # The failed write rolled back, so the count is the same as the last full read.
    home.store.due(AT + timedelta(seconds=1))
    assert len(runs(home.store, task["id"])) == 1


def test_a_waiting_task_starts_on_the_tick_after_its_prerequisite_succeeds(
    home: RemHome, monkeypatch: pytest.MonkeyPatch
):
    audit = later(home, "Audit")
    fix = after(home, "Fix", audit["id"])
    statements = traced(home.store, monkeypatch)
    clock = AT - timedelta(hours=1)
    home.store.due(clock)
    home.store.due(clock + timedelta(seconds=1))
    assert runs(home.store, fix["id"]) == []

    run_with(home, audit["id"], "succeeded")
    home.store.due(clock + timedelta(seconds=2))
    (started,) = runs(home.store, fix["id"])
    assert started["occurrence"] == f"after:{fix['id']}"
    assert full_reads(statements) == 2
