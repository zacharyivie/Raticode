"""Slow reads in Rem's database never hold the write lock, so other writes don't wait.

Recall, the scheduler's ``due`` and ``cleanup`` passes and lease recovery each read
many tasks, runs or thread messages. On a large database that took 6-30 s, and doing
it inside a write transaction made every other write wait ("A write held Rem's database
for 19.9 s"). These tests hold or watch the write lock while each of them runs.
"""

from __future__ import annotations

import sqlite3
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from gofer.ui.rem_home import RemHome
from gofer.ui.rem_home_recall import Recall, RemRecall
from gofer.ui.rem_home_store import (
    RETENTION,
    RUN_INTERNALS,
    RUN_STATES,
    RemHomeStore,
    retention,
)
from tests.unit.test_rem_home import home as home
from tests.unit.test_rem_home import recipe
from tests.unit.test_rem_home_recall import linked_run
from tests.unit.test_rem_home_retention import FINISHED, add


@contextmanager
def write_lock_held(store: RemHomeStore) -> Iterator[None]:
    """Another connection holds Rem's write lock until the block ends."""
    holder = sqlite3.connect(store.path, isolation_level=None)
    try:
        holder.execute("BEGIN IMMEDIATE")
        yield
        holder.execute("ROLLBACK")
    finally:
        holder.close()


def impatient(store: RemHomeStore) -> RemHomeStore:
    """The same store, giving up on a held write lock after a fraction of a second."""
    store.busy_timeout = 0.05
    store.lock_wait = 0.3
    return store


def test_recall_gather_reads_a_snapshot_so_a_concurrent_write_never_waits(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    run = linked_run(store)
    store.append_thread(
        run["thread_id"],
        {"id": "report", "role": "assistant", "body": "The transcript report is done"},
    )
    with store.connect() as db:
        store.message(db, "Fetch the YouTube transcripts", role="user", identity="goal")

    # Opened first: opening a store writes its schema, at the usual patience.
    writer = impatient(RemHomeStore(tmp_path))
    reader = RemRecall(store, {})
    rare_words = reader.rare_words
    inside, release = threading.Semaphore(0), threading.Semaphore(0)
    callers: list[str] = []

    def paused(db: Any, query: str) -> dict[str, float]:
        # Chat history and the thread index each hold their transaction open here,
        # while they weigh the words they search for.
        callers.append(sys._getframe(1).f_code.co_name)
        inside.release()
        assert release.acquire(timeout=10)
        return rare_words(db, query)

    reader.rare_words = paused  # type: ignore[method-assign]
    result: dict[str, Any] = {}

    def gather() -> None:
        try:
            result["gathered"] = reader.gather(Recall(), "YouTube transcripts")
        except BaseException as exc:  # pragma: no cover - reported below
            result["error"] = exc

    worker = threading.Thread(target=gather)
    worker.start()
    waits: list[float] = []
    try:
        for _ in range(2):
            assert inside.acquire(timeout=10), "recall never weighed its words"
            began = time.monotonic()
            try:
                with writer.connect() as db:
                    writer.message(db, f"Written during {callers[-1]}", identity=callers[-1])
            finally:
                waits.append(time.monotonic() - began)
                release.release()
    finally:
        release.release()
        worker.join(10)
    assert "error" not in result, result.get("error")
    # The thread index is ranked in RemRecall._ranked, which index and gather share.
    assert callers == ["history", "_ranked"]
    assert max(waits) < 0.25, waits
    assert result["gathered"]["linked_threads"][0]["thread_id"] == run["thread_id"]


def test_recall_gather_takes_no_write_transaction(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    run = linked_run(store)
    store.append_thread(run["thread_id"], {"id": "m", "role": "assistant", "body": "YouTube"})
    connect = store.connect
    writes: list[bool] = []

    def recording(*, write: bool = True) -> Any:
        writes.append(write)
        return connect(write=write)

    store.connect = recording  # type: ignore[method-assign]
    gathered = RemRecall(store, {}).gather(Recall(), "YouTube")
    assert gathered["threads"][0]["thread_id"] == run["thread_id"]
    assert writes and not any(writes)


def test_linked_thread_listing_is_unchanged_by_reading_only_the_fields_it_needs(
    tmp_path: Path,
):
    store = RemHomeStore(tmp_path)
    config = {
        "projects": [{"root": "/private"}],
        "brain": {"enabled": True, "root": "/brain", "brainIds": ["brain-a"]},
    }
    run = linked_run(store, config, "/private")
    listed = RemRecall(store, config).linked_threads()
    assert [(t["thread_id"], t["run_id"], t["task_id"]) for t in listed] == [
        (run["thread_id"], run["id"], run["task_id"])
    ]
    assert listed[0]["project_dir"] == "/private"
    assert listed[0]["state"] == "succeeded"
    # The saved brain settings still decide access: a narrower brain hides the thread.
    narrower = {**config, "brain": {"enabled": True, "root": "/brain", "brainIds": []}}
    assert RemRecall(store, narrower).linked_threads() == []


def test_due_takes_no_write_lock_when_nothing_is_due(home: RemHome, tmp_path: Path):
    schedule = {"kind": "daily", "local_time": "09:00", "timezone": "UTC"}
    home.create_task({"request_id": "daily", **recipe(tmp_path, schedule=schedule)})
    store = impatient(home.store)
    with write_lock_held(store):
        store.due(datetime.now(UTC))


def test_due_starts_only_enabled_tasks_whose_time_came(home: RemHome, tmp_path: Path):
    schedule = {"kind": "daily", "local_time": "09:00", "timezone": "UTC"}
    due = home.create_task({"request_id": "due", **recipe(tmp_path, schedule=schedule)})["task"]
    off = home.create_task({"request_id": "off", **recipe(tmp_path, schedule=schedule)})["task"]
    with home.store.connect() as db:
        task = home.store.get(db, "tasks", off["id"])
        home.store.put(db, "tasks", {**task, "enabled": False})
    clock = datetime.now(UTC) + timedelta(days=2)
    home.store.due(clock)
    home.store.due(clock)
    with home.store.read() as db:
        started = [row[0] for row in db.execute("SELECT task FROM runs")]
    assert started == [due["id"]]
    saved = {t["id"]: t for t in home.store.tasks()}
    assert datetime.fromisoformat(saved[due["id"]]["next_occurrence_at"]) > clock
    assert saved[off["id"]]["next_occurrence_at"] == off["next_occurrence_at"]


def test_cleanup_takes_no_write_lock_when_nothing_has_expired(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    add(store, "Done once")
    add(store, "Daily", schedule={"kind": "daily", "timezone": "UTC"})
    impatient(store)
    with write_lock_held(store):
        assert store.cleanup(FINISHED + RETENTION - timedelta(seconds=1)) == []


def test_cleanup_summary_and_full_task_views_give_the_same_retention(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    internals = {
        "worker_traces": [{"id": "t", "output": "x" * 1000}],
        "review_traces": [{"id": "r"}],
        "worker_result": "Did it",
        "review_verdict": {"criteria": []},
        "previous_success": {"run_id": "earlier"},
    }
    review = {"verification_thread_id": "review-thread", "summary_short": "Stopped"}
    tasks = [
        add(store, "Done once", **internals),
        add(store, "Stopped once", state="cancelled", **internals, **review),
        add(store, "Dismissed", state="failed", acknowledged=True, **internals),
        add(store, "Blocked dismissed", state="blocked", acknowledged=True, **internals, **review),
        add(store, "Needs you", state="blocked", needs_user=True, **internals),
        add(store, "Unsure", state="outcome_unknown", **internals),
        add(store, "Running", state="executing", **internals),
        add(store, "Daily", schedule={"kind": "daily", "timezone": "UTC"}, **internals),
        add(store, "Not run yet", state=None),
        add(store, "Unfinished", finished=None, **internals),
    ]
    with store.read() as db:
        for task in tasks:
            body = store.get(db, "tasks", task["id"])
            summary = retention(store.task_view(db, body, summary=True))
            full = retention(store.task_view(db, body, summary=False))
            assert summary == full, task["title"]
    # Removing them reads the summaries first, then the full views: both agree.
    removed = store.cleanup(FINISHED + RETENTION)
    assert len(removed) == 4


class Recorded(dict[str, Any]):
    """A run that records which of its fields were read."""

    def __init__(self, fields: dict[str, Any], read: set[str]) -> None:
        super().__init__(fields)
        self.read = read

    def get(self, key: str, default: Any = None) -> Any:
        self.read.add(key)
        return super().get(key, default)

    def __getitem__(self, key: str) -> Any:
        self.read.add(key)
        return super().__getitem__(key)


def test_retention_reads_no_run_field_that_summaries_leave_out():
    read: set[str] = set()
    run = Recorded(
        {"state": "succeeded", "finished_at": FINISHED.isoformat(), "acknowledged": True}, read
    )
    for state in ("succeeded", "blocked"):
        run["state"] = state
        retention({"schedule": {"kind": "once"}, "last_run": run, "active_run": None})
    assert read
    assert read.isdisjoint(RUN_INTERNALS)


OLD_SNAPSHOT_FAILURE = "The project changed during review. Run it again for fresh checks."


def test_recovery_changes_runs_in_the_same_states_as_before(home: RemHome, tmp_path: Path):
    """Recovery reads only the states it can change, and still changes every one of them."""
    before: dict[str, dict[str, Any]] = {}
    for state in sorted(RUN_STATES):
        task = home.create_task({"request_id": state, **recipe(tmp_path)})["task"]
        with home.store.connect() as db:
            run = home.store.get(db, "runs", task["active_run"]["id"])
            # Every field any recovery branch checks, so only the state decides.
            run.update(
                state=state,
                summary_short=OLD_SNAPSHOT_FAILURE,
                worker_result="Implemented and tested.",
                verification_thread_id=run["thread_id"],
            )
            home.store.put(db, "runs", run)
        before[run["id"]] = run
    home._recover()
    with home.store.read() as db:
        after = {run_id: home.store.get(db, "runs", run_id) for run_id in before}
    changed = {before[run_id]["state"] for run_id in before if after[run_id] != before[run_id]}
    assert changed == {"executing", "verifying", "repairing", "blocked"}


@pytest.mark.parametrize("state", ["executing", "blocked"])
def test_recovery_still_recovers_after_a_restart(home: RemHome, tmp_path: Path, state: str):
    task = home.create_task({"request_id": "create", **recipe(tmp_path)})["task"]
    with home.store.connect() as db:
        run = home.store.get(db, "runs", task["active_run"]["id"])
        run.update(
            state=state,
            summary_short=OLD_SNAPSHOT_FAILURE,
            worker_result="Implemented and tested.",
            verification_thread_id=run["thread_id"],
        )
        home.store.put(db, "runs", run)
    home._recover()
    recovered = home.store.tasks()[0]["last_run"]
    assert recovered["state"] == "queued"
    assert recovered["epoch"] == run["epoch"] + 1
