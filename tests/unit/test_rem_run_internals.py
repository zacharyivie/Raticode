"""Runs keep their traces and config in ``run_internals``, so their bodies stay small.

Every scan of Rem's runs had SQLite parse each whole body, and traces and the copied
config made those average hundreds of kilobytes. Readers that need them get them back
(``RemHomeStore.get``, ``with_internals``); runs saved before the move keep them in their
bodies until ``slim_runs`` moves them, and read the same meanwhile.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from gofer.ui.rem_home import RemHome
from gofer.ui.rem_home_models import Recipe
from gofer.ui.rem_home_recall import RemRecall
from gofer.ui.rem_home_store import (
    RETENTION,
    RUN_SIDE_FIELDS,
    SLIM_RUNS_SETTING,
    RemHomeStore,
    encode,
    run_field_sql,
    with_internals,
)
from tests.unit.test_rem_home import home as home
from tests.unit.test_rem_home import recipe
from tests.unit.test_rem_home_retention import FINISHED, add

CONFIG = {
    "provider": "codex",
    "model": "gpt-5",
    "projects": [{"root": "/work/app", "name": "App"}],
    "brain": {"enabled": True, "root": "/brain", "brainIds": ["b1"]},
    "resources": {"skills": None},
}
TRACES = [{"id": "t1", "category": "shell", "command": "pytest", "phase": "call"}]
REVIEW = [{"id": "r1", "category": "read", "phase": "result"}]


def full_run(store: RemHomeStore, title: str = "Audit") -> dict[str, Any]:
    """A run that holds every side field, saved the current way."""
    with store.connect() as db:
        task = store.add_task(db, Recipe.model_validate(recipe(title=title)))
        task["next_occurrence_at"] = None
        store.put(db, "tasks", task)
        run = store.add_run(db, task, f"test:{task['id']}", CONFIG)
        run.update(state="succeeded", worker_traces=TRACES, review_traces=REVIEW)
        store.put(db, "runs", run)
    return run


def saved_body(store: RemHomeStore, identity: str) -> dict[str, Any]:
    with store.read() as db:
        row = db.execute("SELECT body FROM runs WHERE id=?", (identity,)).fetchone()
    return dict(json.loads(row[0]))


def old_format(store: RemHomeStore, run: dict[str, Any]) -> None:
    """Save ``run`` as a store from before ``run_internals`` did: all of it in its body."""
    with store.connect() as db:
        db.execute("DELETE FROM run_internals WHERE id=?", (run["id"],))
        db.execute("UPDATE runs SET body=? WHERE id=?", (encode(run), run["id"]))


def test_saved_run_body_leaves_out_side_fields_and_get_puts_them_back(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    run = full_run(store)

    body = saved_body(store, run["id"])
    assert not set(RUN_SIDE_FIELDS) & set(body)
    with store.read() as db:
        side = db.execute(
            "SELECT config, worker_traces, review_traces FROM run_internals WHERE id=?",
            (run["id"],),
        ).fetchone()
        assert [json.loads(value) for value in side] == [run["config"], TRACES, REVIEW]
        got = store.get(db, "runs", run["id"])
    assert got == run
    # Same key order as a body saved whole, so payloads serialize the same.
    assert list(got) == sorted(got)


def test_a_run_read_without_side_fields_and_saved_again_keeps_them(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    run = full_run(store)
    slim = saved_body(store, run["id"])
    slim["summary_short"] = "Checked"
    with store.connect() as db:
        store.put(db, "runs", slim)
        got = store.get(db, "runs", run["id"])
    assert got == {**run, "summary_short": "Checked"}


def test_old_and_new_runs_read_the_same(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    new, old = full_run(store, "New"), full_run(store, "Old")
    old_format(store, old)
    assert set(RUN_SIDE_FIELDS) <= set(saved_body(store, old["id"]))

    with store.read() as db:
        assert store.get(db, "runs", new["id"]) == new
        assert store.get(db, "runs", old["id"]) == old
        for run in (new, old):
            # SQL readers find a side field wherever it is kept.
            brain, traces = db.execute(
                f"SELECT {run_field_sql('$.config.brain')}, {run_field_sql('$.worker_traces')} "
                "FROM runs WHERE id=?",
                (run["id"],),
            ).fetchone()
            assert json.loads(brain) == CONFIG["brain"]
            assert json.loads(traces) == TRACES
    views = {view["title"]: view for view in store.tasks()}
    assert views["New"]["last_run"]["worker_traces"] == TRACES
    assert views["Old"]["last_run"]["config"] == CONFIG
    summaries = {view["title"]: view for view in store.task_list()[1]}
    assert not set(RUN_SIDE_FIELDS) & set(summaries["New"]["last_run"])
    assert not set(RUN_SIDE_FIELDS) & set(summaries["Old"]["last_run"])


def test_slim_runs_moves_old_runs_in_batches_and_keeps_every_run_the_same(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    runs = [full_run(store, f"Task {n}") for n in range(5)]
    for run in runs[:4]:
        old_format(store, run)
    facts = "SELECT * FROM run_review_facts ORDER BY id"
    with store.read() as db:
        rowids = dict(db.execute("SELECT id, rowid FROM runs").fetchall())
        # Settings › Usage reads these, kept by triggers that the move's UPDATE fires too.
        review_facts = db.execute(facts).fetchall()

    batches = 0
    while store.slim_runs(limit=2):
        batches += 1
        assert batches < 10
    assert batches == 3
    assert store.slim_runs(limit=2) is False

    with store.read() as db:
        assert store.setting(db, SLIM_RUNS_SETTING)["done"] is True
        # An UPDATE in place: runs saved at the same moment keep their order.
        assert dict(db.execute("SELECT id, rowid FROM runs").fetchall()) == rowids
        assert db.execute(facts).fetchall() == review_facts
        for run in runs:
            assert not set(RUN_SIDE_FIELDS) & set(saved_body(store, run["id"]))
            assert store.get(db, "runs", run["id"]) == run


def test_slim_runs_leaves_a_run_saved_since_its_snapshot_as_saved(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    run = full_run(store)
    old_format(store, run)
    newer = {**run, "summary_short": "Saved by a worker", "worker_traces": [*TRACES, *REVIEW]}
    original = store.connect
    saved: list[bool] = []

    @contextmanager
    def connect(*, write: bool = True) -> Iterator[sqlite3.Connection]:
        # A worker saves the run after slim_runs' snapshot found it, before its write.
        if write and not saved:
            saved.append(True)
            with original() as db:
                store.put(db, "runs", newer)
        with original(write=write) as db:
            yield db

    store.connect = connect  # type: ignore[method-assign]
    store.slim_runs()
    store.connect = original  # type: ignore[method-assign]
    assert saved
    with store.read() as db:
        assert store.get(db, "runs", run["id"]) == newer


def test_removing_an_expired_task_removes_its_runs_side_rows(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    task = add(store, "Old report", worker_traces=TRACES)
    with store.read() as db:
        assert db.execute("SELECT 1 FROM run_internals WHERE id=?", (task["run"]["id"],)).fetchone()

    store.cleanup(FINISHED + RETENTION)

    with store.read() as db:
        assert db.execute("SELECT COUNT(*) FROM run_internals").fetchone()[0] == 0


def test_running_a_paused_task_again_refreshes_its_saved_config(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    run = full_run(store)
    run.update(
        state="paused",
        paused={"by": "user", "at": datetime.now(UTC).isoformat(), "resume": "continue"},
    )
    with store.connect() as db:
        store.put(db, "runs", run)
        store.set_setting(db, "config", {"projects": [{"root": "/other"}], "brain": {}})

    # The newest run is read raw; a resume rewrites its config's projects and brain.
    store.mutate_task(run["task_id"], {"request_id": "run-again"}, "run")

    with store.read() as db:
        resumed = store.get(db, "runs", run["id"])
    assert resumed["state"] == "queued"
    assert resumed["config"] == {**CONFIG, "projects": [{"root": "/other"}], "brain": {}}
    assert resumed["worker_traces"] == TRACES


def test_recall_checks_a_moved_config_before_reading_a_linked_thread(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    run = full_run(store)
    with store.connect() as db:
        store.message(db, "Done", work=store.work(run), kind="task_update")
    with store.read() as db:
        merged = with_internals(db, saved_body(store, run["id"]), ("config",))
    assert merged["config"] == CONFIG and "worker_traces" not in merged

    # Second Brain is now off, so the run's reports in it are off limits.
    recall = RemRecall(store, {"projects": CONFIG["projects"], "brain": {}})
    assert recall.linked_threads() == []
    allowed = RemRecall(store, {"projects": CONFIG["projects"], "brain": CONFIG["brain"]})
    assert [item["run_id"] for item in allowed.linked_threads()] == [run["id"]]


def test_rem_moves_old_runs_until_none_is_left(home: RemHome):
    run = full_run(home.store)
    old_format(home.store, run)

    home.slim_runs()

    assert not set(RUN_SIDE_FIELDS) & set(saved_body(home.store, run["id"]))
    with home.store.read() as db:
        assert home.store.get(db, "runs", run["id"]) == run
