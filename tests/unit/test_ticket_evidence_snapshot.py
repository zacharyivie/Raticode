"""A ticket's Evidence is read on a snapshot and saved in a short write.

Gathering it used to run inside the write that moved the ticket: it read every run's record
(a text match on each body) and the work thread's replies while Rem's database was held.
"""

import json
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from gofer.ui import rem_ticket_evidence as evidence
from tests.unit.test_device_application import application as application
from tests.unit.test_device_desktop_control import phone as phone
from tests.unit.test_rem_kanban import board as board
from tests.unit.test_rem_kanban import ticket
from tests.unit.test_ticket_timeline import begin, latest_run, put_run


def reply_linking(path: Path, identity: str) -> dict[str, Any]:
    return {
        "id": identity,
        "role": "assistant",
        "kind": "final",
        "worker_role": "execute",
        "completedAt": "2026-12-11T10:00:00+00:00",
        "body": f"Done: [log](<{path}>)",
    }


@contextmanager
def traced_writes(home: Any) -> Iterator[list[str]]:
    """Every statement run on this thread inside one of Rem's write transactions."""
    statements: list[str] = []
    store = home.store
    connect = store.connect
    caller = threading.get_ident()

    @contextmanager
    def watched(*, write: bool = True) -> Iterator[sqlite3.Connection]:
        with connect(write=write) as db:
            traced = write and threading.get_ident() == caller
            if traced:
                db.set_trace_callback(statements.append)
            try:
                yield db
            finally:
                if traced:
                    db.set_trace_callback(None)

    store.connect = watched
    try:
        yield statements
    finally:
        del store.connect


def stored(home: Any, title: str) -> list[str]:
    address = evidence.rem_address(ticket(home, title)["ticket_id"])
    with home.store.read() as db:
        return [f["name"] for f in evidence.evidence_files(db, address)]


def test_moving_a_fresh_ticket_to_review_reads_no_run_bodies_or_replies_in_its_write(board):
    home, _, project = board
    current = begin(home, "Traced")
    log = project / "check.log"
    log.write_text("1 passed\n")
    # A reply saved while the run works; its evidence was never gathered for the ticket.
    home.store.append_thread(current["thread_id"], reply_linking(log, "reply-1"))
    with home.store.connect() as db:
        db.execute("DELETE FROM kanban_evidence")
        db.execute("DELETE FROM kanban_evidence_marks")
    put_run(home, {**current, "state": "verifying", "worker_result": "All tests pass."})

    with traced_writes(home) as statements:
        home.self_work.reconcile()

    assert ticket(home, "Traced")["status"] == "in_review"
    # The ticket moved, and its evidence was still gathered: after the write, not in it.
    assert stored(home, "Traced") == ["check.log"]
    assert statements
    assert not [s for s in statements if "thread_messages" in s]
    runs = [s for s in statements if " runs" in s and s.lstrip().upper().startswith("SELECT")]
    assert not [s for s in runs if "instr(" in s or "self_work.ticket_id" in s], runs
    with home.store.read() as db:
        for statement in runs:
            plan = [row[3] for row in db.execute("EXPLAIN QUERY PLAN " + statement)]
            # Each is one keyed lookup: a run by its ID, or a task's newest run.
            assert [step for step in plan if "runs" in step] and not [
                step for step in plan if step.startswith("SCAN")
            ], (statement, plan)


def test_a_tickets_runs_are_found_by_key_without_reading_every_run(board):
    home, _, project = board
    first = begin(home, "Keyed")
    log = project / "follow-up.log"
    log.write_text("ok\n")
    # A follow-up in the ticket's thread is a new run of the same task that says it worked
    # on the ticket; the ticket itself doesn't name it.
    follow_up = {
        **first,
        "id": "follow-up-run",
        "occurrence": "follow-up",
        "thread_id": "follow-up-thread",
        "self_work": {},
        "tickets": [{"ticket_id": ticket(home, "Keyed")["ticket_id"], "role": "worked"}],
    }
    put_run(home, follow_up)
    home.store.append_thread("follow-up-thread", reply_linking(log, "reply-2"))
    # Another run whose text happens to mention the ticket's ID doesn't count.
    stray = {
        **first,
        "id": "stray",
        "occurrence": "stray",
        "task_id": "other-task",
        "self_work": {},
        "tickets": [],
    }
    stray["note"] = ticket(home, "Keyed")["ticket_id"]
    put_run(home, stray)
    found = ticket(home, "Keyed")
    statements: list[str] = []
    with home.store.read() as db:
        current = json.loads(
            db.execute(
                "SELECT body FROM kanban_tickets WHERE id=?", (found["ticket_id"],)
            ).fetchone()[0]
        )
        db.set_trace_callback(statements.append)
        runs = {run["id"] for run in evidence._ticket_runs(db, current)}
        db.set_trace_callback(None)
        for statement in statements:
            plan = [row[3] for row in db.execute("EXPLAIN QUERY PLAN " + statement)]
            assert not [step for step in plan if step.startswith("SCAN")], (statement, plan)
    assert runs == {first["id"], "follow-up-run"}
    assert latest_run(home, "Keyed")["id"] == first["id"]


def test_a_mark_saved_by_another_reader_since_the_snapshot_is_kept(board):
    home, _, project = board
    current = begin(home, "Raced")
    log = project / "raced.log"
    log.write_text("ok\n")
    home.store.append_thread(current["thread_id"], reply_linking(log, "reply-3"))
    identity = ticket(home, "Raced")["ticket_id"]
    address = evidence.rem_address(identity)
    with home.store.connect() as db:
        db.execute("DELETE FROM kanban_evidence")
        db.execute("DELETE FROM kanban_evidence_marks")
    with home.store.read() as db:
        row = db.execute("SELECT body FROM kanban_tickets WHERE id=?", (identity,)).fetchone()
        gathered = evidence.gather_rem(db, json.loads(row[0]), home.data_dir)
    assert gathered is not None and gathered.known is None
    # Someone else saved a newer mark meanwhile: the files are added, their mark stays.
    with home.store.connect() as db:
        db.execute("INSERT INTO kanban_evidence_marks VALUES(?,?)", (address, "newer"))
        evidence.record_rem(db, gathered)
        mark = db.execute(
            "SELECT mark FROM kanban_evidence_marks WHERE ticket=?", (address,)
        ).fetchone()[0]
    assert mark == "newer"
    assert stored(home, "Raced") == ["raced.log"]
    # Saved once: the same snapshot saved again changes nothing.
    with home.store.connect() as db:
        db.execute("DELETE FROM kanban_evidence_marks")
        evidence.record_rem(db, gathered)
        assert evidence.gather_rem(db, json.loads(row[0]), home.data_dir) is None
