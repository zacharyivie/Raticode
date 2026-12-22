"""A task's newest run is found through an index, and self-work's ticket check reads less.

``run_task_newest`` is built on ``NEWEST_RUN``'s expression, so SQLite walks it backwards
instead of parsing every run body of a task. Self-work's reconcile decides which watched
tickets move from the runs' own fields, so its read phase leaves each run's config in
``run_internals``.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from gofer.ui.rem_home_store import NEWEST_RUN, RemHomeStore
from gofer.ui.rem_kanban import get_ticket
from tests.unit.test_rem_kanban import BASE, at, ticket
from tests.unit.test_rem_kanban import board as board
from tests.unit.test_ticket_timeline import begin, put_run

NEWEST_QUERY = "SELECT body FROM runs WHERE task=? ORDER BY " + NEWEST_RUN + " LIMIT 1"


def newest_plan(path: Path) -> str:
    db = sqlite3.connect(path)
    try:
        rows = db.execute("EXPLAIN QUERY PLAN " + NEWEST_QUERY, ("task-1",)).fetchall()
    finally:
        db.close()
    return " | ".join(str(row[-1]) for row in rows)


def test_the_newest_run_query_uses_run_task_newest_on_new_and_reopened_stores(
    tmp_path: Path,
) -> None:
    fresh = RemHomeStore(tmp_path / "fresh")
    fresh.close()
    plan = newest_plan(fresh.path)
    assert "run_task_newest" in plan, plan
    # Walking the index gives the order, so no sort of the task's runs is needed.
    assert "TEMP B-TREE" not in plan, plan

    # A store from before the index: opening it again adds the index.
    older = RemHomeStore(tmp_path / "older")
    older.close()
    db = sqlite3.connect(older.path)
    db.execute("DROP INDEX run_task_newest")
    db.commit()
    db.close()
    assert "run_task_newest" not in newest_plan(older.path)
    RemHomeStore(tmp_path / "older").close()
    plan = newest_plan(older.path)
    assert "run_task_newest" in plan and "TEMP B-TREE" not in plan, plan


def test_a_run_body_that_isnt_json_neither_stops_the_index_nor_the_newest_run(
    tmp_path: Path,
) -> None:
    # A damaged body sorts as having no start time, rather than failing the store's
    # opening, the index's writes or the task's newest-run query.
    store = RemHomeStore(tmp_path)
    store.close()
    db = sqlite3.connect(store.path)
    db.execute("DROP INDEX IF EXISTS run_task_newest")
    db.execute("INSERT INTO runs VALUES('bad', 'task-1', 'o-bad', 'failed', '{')")
    db.commit()
    db.close()
    RemHomeStore(tmp_path).close()
    assert "run_task_newest" in newest_plan(store.path)
    good = '{"created_at": "2026-12-01T00:00:00+00:00", "id": "good"}'
    db = sqlite3.connect(store.path)
    try:
        db.execute("INSERT INTO runs VALUES('good', 'task-1', 'o-good', 'succeeded', ?)", (good,))
        db.execute("INSERT INTO runs VALUES('worse', 'task-1', 'o-worse', 'failed', 'x')")
        assert db.execute(NEWEST_QUERY, ("task-1",)).fetchone()[0] == good
    finally:
        db.close()


# Twenty watched tickets: (status before, the run's new fields, the status reconcile gives).
# Waits are timed against ``now``, the self-work clock the test sets.
def run_changes(now: datetime) -> list[tuple[str, dict[str, Any], str]]:
    soon = (now + timedelta(hours=2)).isoformat()
    past = (now - timedelta(hours=2)).isoformat()
    paused = {"state": "paused", "paused": {"by": "user"}}
    waiting = {"state": "queued", "waiting_for": "the nightly build", "not_before": soon}
    failed = {"id": "c", "result": "fail"}
    asks = {"state": "blocked", "needs_user": True, "user_question": "Which?"}
    woke = {"state": "queued", "waiting_for": "the nightly build", "not_before": past}
    cases: list[tuple[str, dict[str, Any], str]] = []
    for before in ("in_review", "blocked"):
        cases += [
            (before, paused, "blocked"),
            (before, {**paused, "paused": {"by": "priority"}}, "blocked"),
            (before, waiting, "blocked"),
            (before, {**waiting, "resume_review": True}, "blocked"),
            (before, woke, "in_progress"),
            (before, {**woke, "resume_review": True}, "in_review"),
            (before, {"state": "executing"}, "in_progress"),
            (before, {"state": "repairing", "criteria": [failed]}, "in_progress"),
            (before, {"state": "succeeded"}, "done"),
            (before, asks, "blocked"),
        ]
    return cases


def watched_board(home: Any, cases: list[tuple[str, dict[str, Any], str]]) -> list[str]:
    """One ticket per case, moved to its status before, then its run changed."""
    titles = [f"Watched {n}" for n in range(len(cases))]
    runs = {}
    for title, (before, _, _) in zip(titles, cases, strict=True):
        current = begin(home, title)
        state = (
            {"state": "verifying", "worker_result": "Done."}
            if before == "in_review"
            else {"state": "blocked", "summary_short": "Stopped", "finished_at": BASE.isoformat()}
        )
        put_run(home, {**current, **state})
        runs[title] = current
    home.self_work.reconcile()
    for title, (before, _, _) in zip(titles, cases, strict=True):
        assert ticket(home, title)["status"] == before
    # A run that finished after its ticket was blocked moves it to Done.
    finished = datetime.now(UTC).isoformat()
    for title, (_, fields, _) in zip(titles, cases, strict=True):
        changed = {**runs[title], "epoch": runs[title]["epoch"] + 1, **fields}
        if fields["state"] == "succeeded":
            changed["finished_at"] = finished
        put_run(home, changed)
    return titles


@contextmanager
def traced_first_read(store: Any, statements: list[str]) -> Iterator[None]:
    """Record the SQL the first ``store.read()`` runs: reconcile's read phase."""
    original = store.read
    calls: list[int] = []

    @contextmanager
    def read() -> Iterator[sqlite3.Connection]:
        with original() as db:
            if calls:
                yield db
                return
            calls.append(1)
            db.set_trace_callback(statements.append)
            try:
                yield db
            finally:
                db.set_trace_callback(None)

    store.read = read
    try:
        yield
    finally:
        del store.read


def test_reconcile_moves_twenty_watched_tickets_without_reading_run_internals(board: Any) -> None:
    home, _, _ = board
    at(home, 60)
    now = BASE + timedelta(minutes=60)
    cases = run_changes(now)
    assert len(cases) == 20
    titles = watched_board(home, cases)
    # What the full run, config and all, said each ticket should become.
    with home.store.read() as db:
        full = {}
        for title in titles:
            raw = get_ticket(db, ticket(home, title)["ticket_id"])
            run = home.self_work._latest_run(db, raw["task_id"])
            # The run's config lives in run_internals, so the full read joins it back.
            assert "config" in run
            full[title] = home.self_work._ticket_change(raw, run) or raw["status"]
    statements: list[str] = []
    with traced_first_read(home.store, statements):
        home.self_work.reconcile()
    newest = [s for s in statements if s.startswith("SELECT body FROM runs WHERE task=")]
    assert len(newest) == 20, statements
    assert not [s for s in statements if "run_internals" in s]
    moved = {title: ticket(home, title)["status"] for title in titles}
    assert moved == full
    assert moved == {title: expected for title, (_, _, expected) in zip(titles, cases, strict=True)}
