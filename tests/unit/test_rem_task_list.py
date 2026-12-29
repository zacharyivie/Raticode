"""Rem's polled task list is built again only when something it shows changed."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from gofer.ui import rem_task_list
from gofer.ui.rem_home_store import RemHomeStore
from gofer.ui.rem_self_work_windows import SCHEDULE_KEY
from gofer.ui.rem_task_list import CLOCK_LABELS_FOR, VERSIONS_KEPT, TaskList, digest, next_due
from tests.unit.test_rem_home_api import api  # noqa: F401 - the shared API fixture

TASKS = 300
RUNS_PER_TASK = 3


def _count_builds(store: RemHomeStore, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record the ID of every task view the store builds."""
    built: list[str] = []
    view = store.task_view

    def counted(db: Any, task: dict[str, Any], *, summary: bool = False) -> dict[str, Any]:
        built.append(task["id"])
        return view(db, task, summary=summary)

    monkeypatch.setattr(store, "task_view", counted)
    return built


def _fill(store: RemHomeStore, task: dict[str, Any], run: dict[str, Any]) -> None:
    """Copy one real task and its run into a large store, in one transaction."""
    with store.connect() as db:
        for number in range(TASKS):
            copy = {**task, "id": f"bulk-{number}", "prompt": f"Bulk work {number} " + "x" * 2000}
            store.put(db, "tasks", copy)
            for attempt in range(RUNS_PER_TASK):
                store.put(
                    db,
                    "runs",
                    {
                        **run,
                        "id": f"bulk-{number}-run-{attempt}",
                        "task_id": copy["id"],
                        "occurrence": f"bulk-{number}:{attempt}",
                        "state": "succeeded",
                        "worker_traces": [{"type": "tool", "output": "y" * 5000}],
                    },
                )


def test_a_large_task_list_is_built_once_while_nothing_changes(api, monkeypatch):  # noqa: F811
    request, service = api
    created = request(
        "POST",
        "/api/rem/tasks",
        body={
            "request_id": "bulk-seed",
            "title": "Check notes",
            "type": "errand",
            "prompt": "Check the notes folder",
            "schedule": {"kind": "daily", "local_time": "09:00", "timezone": "UTC"},
        },
    ).json()["task"]
    run = request(
        "POST", f"/api/rem/tasks/{created['id']}/run", body={"request_id": "bulk-run"}
    ).json()["run"]
    with service.store.read() as db:
        task_body = service.store.get(db, "tasks", created["id"])
        run_body = service.store.get(db, "runs", run["id"])
    _fill(service.store, task_body, run_body)
    built = _count_builds(service.store, monkeypatch)

    listed = request("GET", "/api/rem/tasks").json()
    assert len(listed["tasks"]) == TASKS + 1
    assert len(built) == TASKS + 1
    # List views leave every prompt out; the task sheet reads one task at a time.
    assert not any("prompt" in task for task in listed["tasks"])
    assert "Bulk work" not in json.dumps(listed)

    # Polls with the version, and without it, answer from the same build.
    for _ in range(20):
        assert request("GET", f"/api/rem/tasks?known={listed['version']}").json() == {
            "unchanged": True,
            "version": listed["version"],
        }
    again = request("GET", "/api/rem/tasks").json()
    assert again == listed
    assert len(built) == TASKS + 1, "no task was built again"

    # One task, with its prompt, reads only that task.
    one = request("GET", "/api/rem/tasks/bulk-7").json()
    assert one["task"]["prompt"].startswith("Bulk work 7 ")
    assert one["task"]["last_run"]["id"] == "bulk-7-run-2"
    assert "worker_traces" not in one["task"]["last_run"]
    assert built[-1] == "bulk-7" and len(built) == TASKS + 2
    assert request("GET", "/api/rem/tasks/no-such-task").status == 404

    # A write to a run is counted by the trigger, so the next poll builds its task again,
    # and only that one.
    service._update(run["id"], phase_label="Second pass")
    changed = request("GET", f"/api/rem/tasks?known={listed['version']}").json()
    assert changed["version"] != listed["version"]
    assert built[TASKS + 2 :] == [created["id"]]
    mine = next(task for task in changed["tasks"] if task["id"] == created["id"])
    assert mine["active_run"]["phase_label"] == "Second pass"

    # A deleted task is gone from both reads.
    deleted = request("DELETE", "/api/rem/tasks/bulk-3?request_id=delete-bulk-3", body=None)
    assert deleted.status == 200, deleted.json()
    assert request("GET", "/api/rem/tasks/bulk-3").status == 404
    assert "bulk-3" not in {task["id"] for task in request("GET", "/api/rem/tasks").json()["tasks"]}


def test_triggers_count_every_write_task_lists_read(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    start = store.change_counts()
    with store.connect() as db:
        store.put(db, "tasks", {"id": "t1", "title": "One"})
    with store.connect() as db:
        # Writes that skip put() are counted too.
        db.execute("UPDATE tasks SET body=json_set(body,'$.title','Two') WHERE id='t1'")
        db.execute(
            "INSERT INTO runs VALUES('r1','t1','o1','queued',?)",
            (json.dumps({"id": "r1", "task_id": "t1"}),),
        )
        db.execute("DELETE FROM runs WHERE id='r1'")
    after_tasks = store.change_counts()
    assert after_tasks["tasks"] == start["tasks"] + 4
    assert after_tasks["tickets"] == start["tickets"]

    # Chat state lives in settings too and changes all the time; it isn't counted.
    with store.connect() as db:
        store.set_setting(db, "conversation", {"id": "c", "turn_state": "replying"})
    assert store.change_counts() == after_tasks
    # The self-work window schedule decides "after self-work ends" waits, so it is.
    with store.connect() as db:
        store.set_setting(db, SCHEDULE_KEY, {"windows": [], "history": []})
    assert store.change_counts()["tasks"] == after_tasks["tasks"] + 1

    with store.connect() as db:
        db.execute("INSERT INTO kanban_tickets VALUES('k1','todo','{}')")
    assert store.change_counts()["tickets"] == after_tasks["tickets"] + 1

    # Opening the store again keeps its count and adds no second set of triggers.
    counted = store.change_counts()
    reopened = RemHomeStore(tmp_path)
    assert reopened.change_counts() == counted
    with reopened.connect() as db:
        reopened.put(db, "tasks", {"id": "t2", "title": "Three"})
    assert reopened.change_counts()["tasks"] == counted["tasks"] + 1


class _Board:
    """A board whose ticket revision and lookups the test controls."""

    def __init__(self) -> None:
        self.revision = 0
        self.resolved = 0

    def ticket_revision(self) -> int:
        return self.revision

    def resolve(self, keys: list[str]) -> dict[str, Any]:
        self.resolved += 1
        return {"REM-1": {"key": "REM-1", "status": f"todo-{self.revision}"}}


def test_tickets_and_objectives_change_the_version_without_building_tasks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    store = RemHomeStore(tmp_path)
    with store.connect() as db:
        store.put(db, "tasks", {"id": "t1", "title": "One", "schedule": {"kind": "once"}})
    built = _count_builds(store, monkeypatch)
    board = _Board()
    objectives = {"revision": 1, "items": []}
    listed = TaskList(store, board, lambda: dict(objectives))

    first, version = listed.view()
    assert len(built) == 1 and board.resolved == 1
    assert listed.view()[1] == version and len(built) == 1 and board.resolved == 1

    board.revision = 1
    second, changed = listed.view()
    assert changed != version and second["tickets"]["REM-1"]["status"] == "todo-1"
    assert len(built) == 1 and board.resolved == 2

    objectives.update(revision=2, items=[{"id": "o1", "text": "Faster lists"}])
    third, newest = listed.view()
    assert newest != changed and third["objectives"]["items"][0]["text"] == "Faster lists"
    assert len(built) == 1


def test_a_poll_with_changes_sends_only_the_tasks_that_changed(api):  # noqa: F811
    request, service = api
    store = service.store
    with store.connect() as db:
        for number in range(40):
            store.put(
                db,
                "tasks",
                {"id": f"t{number}", "title": f"Task {number}", "schedule": {"kind": "daily"}},
            )
    for number in range(40):
        _put_run(store, f"t{number}", 1)

    def poll(known: str) -> dict[str, Any]:
        headers = {"X-Gofer-Known": known} if known else {}
        answer: dict[str, Any] = request("GET", "/api/rem/tasks?changes=1", headers=headers).json()
        return answer

    def applied(held: list[dict[str, Any]], answer: dict[str, Any]) -> list[dict[str, Any]]:
        by_id = {task["id"]: task for task in [*held, *answer["changed"]]}
        return [by_id[identity] for identity in answer["order"]]

    first = poll("")
    assert len(first["tasks"]) == 40 and "changed" not in first, "nothing held: the whole list"
    assert poll(first["version"]) == {"unchanged": True, "version": first["version"]}

    # A run's progress sends its task alone, and applying it gives the whole list.
    _put_run(store, "t7", 2, state="executing", phase_label="Running checks")
    second = poll(first["version"])
    assert "tasks" not in second and second["base"] == first["version"]
    assert [task["id"] for task in second["changed"]] == ["t7"]
    assert second["changed"][0]["active_run"]["phase_label"] == "Running checks"
    whole = request("GET", "/api/rem/tasks").json()
    assert applied(first["tasks"], second) == whole["tasks"]
    assert second["version"] == whole["version"]
    assert {key: second[key] for key in ("tickets", "objectives", "archived")} == {
        key: whole[key] for key in ("tickets", "objectives", "archived")
    }
    assert len(json.dumps(second)) < len(json.dumps(whole)) / 5

    # A client some versions behind gets everything since then: an edit, a new task and a
    # deleted one.
    with store.connect() as db:
        store.put(db, "tasks", {**store.get(db, "tasks", "t3"), "title": "Renamed"})
        store.put(db, "tasks", {"id": "new", "title": "New", "schedule": {"kind": "daily"}})
        db.execute("DELETE FROM runs WHERE task='t5'")
        db.execute("DELETE FROM tasks WHERE id='t5'")
    third = poll(first["version"])
    assert {task["id"] for task in third["changed"]} == {"t3", "t7", "new"}
    assert "t5" not in third["order"]
    assert applied(first["tasks"], third) == request("GET", "/api/rem/tasks").json()["tasks"]

    # A version the backend doesn't know, as after it restarts, gets the whole list; so does a
    # client that doesn't ask for changes.
    assert "tasks" in poll("gone")
    plain = request("GET", "/api/rem/tasks", headers={"X-Gofer-Known": first["version"]}).json()
    assert "tasks" in plain and "changed" not in plain


def test_a_change_digests_and_resolves_only_what_moved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    store = RemHomeStore(tmp_path)
    with store.connect() as db:
        for number in range(30):
            store.put(db, "tasks", {"id": f"t{number}", "title": f"Task {number}"})
    board = _Board()
    listed = TaskList(store, board, lambda: {"revision": 0})
    _, version = listed.view()
    digested: list[Any] = []

    def counted(value: Any) -> str:
        digested.append(value)
        return digest(value)

    monkeypatch.setattr(rem_task_list, "digest", counted)
    with store.connect() as db:
        store.put(db, "tasks", {**store.get(db, "tasks", "t4"), "title": "Renamed"})
    changes = listed.changes(version)
    assert changes is not None and [task["id"] for task in changes["changed"]] == ["t4"]
    # The changed task and the list's own version, whose tasks are digests already.
    assert len(digested) == 2 and digested[0]["id"] == "t4"
    assert board.resolved == 1, "the same tickets aren't read again"

    # Only the newest versions are kept.
    for number in range(VERSIONS_KEPT):
        with store.connect() as db:
            store.put(db, "tasks", {**store.get(db, "tasks", "t4"), "title": f"Edit {number}"})
        listed.view()
    assert listed.changes(version) is None


def test_a_time_based_wait_coming_due_builds_the_list_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    store = RemHomeStore(tmp_path)
    clock = datetime(2026, 11, 17, 12, tzinfo=UTC)
    with store.connect() as db:
        store.put(
            db,
            "tasks",
            {
                "id": "daily",
                "title": "Daily",
                "enabled": True,
                "schedule": {"kind": "daily"},
                "next_occurrence_at": (clock + timedelta(minutes=10)).isoformat(),
            },
        )
    built = _count_builds(store, monkeypatch)
    now = [clock]
    listed = TaskList(store, _Board(), lambda: {"revision": 0}, clock=lambda: now[0])
    listed.tasks()
    now[0] = clock + timedelta(minutes=9)
    listed.tasks()
    assert len(built) == 1, "nothing came due yet"
    now[0] = clock + timedelta(minutes=10)
    listed.tasks()
    assert len(built) == 2, "the scheduled occurrence came due"


def test_a_queued_run_past_its_wait_is_built_once_until_a_write(tmp_path: Path):
    """A retry, usage-limit wait or woken sleeper can sit queued past its not_before while
    every worker is busy. That moment is behind the build, so polls reuse it."""
    store = RemHomeStore(tmp_path)
    clock = datetime(2026, 11, 17, 12, tzinfo=UTC)
    with store.connect() as db:
        store.put(db, "tasks", {"id": "t1", "title": "Retry", "schedule": {"kind": "once"}})
        store.put(
            db,
            "runs",
            {
                "id": "r1",
                "task_id": "t1",
                "occurrence": "t1:once",
                "state": "queued",
                "not_before": (clock - timedelta(minutes=5)).isoformat(),
                "sleep": {"until": (clock - timedelta(minutes=5)).isoformat()},
            },
        )
    now = [clock]
    listed = TaskList(store, _Board(), lambda: {"revision": 0}, clock=lambda: now[0])
    first = listed.tasks()
    assert first.tasks[0]["active_run"]["id"] == "r1", "the queued run is shown"
    assert first.due is None
    for minutes in range(1, 6):
        now[0] = clock + timedelta(minutes=minutes)
        assert listed.tasks() is first
    assert listed.builds == 1, "a wait already past doesn't build the list on every poll"

    # The write that starts the run is counted, so the next poll builds again.
    with store.connect() as db:
        run = store.get(db, "runs", "r1")
        store.put(db, "runs", {**run, "state": "executing"})
    again = listed.tasks()
    assert listed.builds == 2
    assert again.tasks[0]["active_run"]["state"] == "executing"


def _put_run(
    store: RemHomeStore, task: str, number: int, state: str = "succeeded", **fields: Any
) -> None:
    with store.connect() as db:
        store.put(
            db,
            "runs",
            {
                "id": f"{task}-run-{number}",
                "task_id": task,
                "occurrence": f"{task}:{number}",
                "state": state,
                "created_at": f"2026-11-17T12:{number:02d}:00+00:00",
                **fields,
            },
        )


def test_only_changed_tasks_are_built_again_and_the_list_matches_a_full_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    store = RemHomeStore(tmp_path)
    with store.connect() as db:
        for number in range(5):
            store.put(db, "tasks", {"id": f"t{number}", "title": f"Task {number}", "prompt": "x"})
        # Waits for t0: its view reads t0's runs, so it is built again on every change.
        store.put(
            db, "tasks", {"id": "after", "title": "After", "prerequisites": [{"task_id": "t0"}]}
        )
    for number in range(5):
        _put_run(store, f"t{number}", 1)
    built = _count_builds(store, monkeypatch)
    listed = TaskList(store, _Board(), lambda: {"revision": 0})

    def check(rebuilt: set[str]) -> list[dict[str, Any]]:
        built.clear()
        tasks = listed.tasks().tasks
        assert set(built) == rebuilt
        built.clear()
        assert tasks == store.task_list()[1], "the same list a full build reads"
        return tasks

    assert [t["id"] for t in check({"t0", "t1", "t2", "t3", "t4", "after"})] == [
        "t0",
        "t1",
        "t2",
        "t3",
        "t4",
        "after",
    ]
    assert check(set()) == listed.tasks().tasks

    # One task changed: it moves to the end, as a full build's scan reads it.
    with store.connect() as db:
        store.put(db, "tasks", {**store.get(db, "tasks", "t2"), "title": "Renamed"})
    tasks = check({"t2", "after"})
    assert [t["id"] for t in tasks][-1] == "t2" and tasks[-1]["title"] == "Renamed"

    # A new run on the task "after" waits for.
    _put_run(store, "t0", 2, state="executing")
    tasks = check({"t0", "after"})
    first = next(t for t in tasks if t["id"] == "t0")
    assert first["active_run"]["id"] == "t0-run-2"
    waiting = next(t for t in tasks if t["id"] == "after")
    assert waiting["dependency"]["state"] == "waiting"

    # A deleted task drops out; a removed one too; a new one is added.
    with store.connect() as db:
        store.put(db, "tasks", {**store.get(db, "tasks", "t3"), "deleted_at": "2026-11-17"})
    assert "t3" not in {t["id"] for t in check({"after"})}
    with store.connect() as db:
        db.execute("DELETE FROM runs WHERE task='t4'")
        db.execute("DELETE FROM tasks WHERE id='t4'")
    assert "t4" not in {t["id"] for t in check({"after"})}
    with store.connect() as db:
        store.put(db, "tasks", {"id": "t5", "title": "New"})
    assert [t["id"] for t in check({"t5", "after"})][-1] == "t5"

    # A new chat message builds again only the tasks whose runs it links: a view links its
    # run's start message.
    with store.connect() as db:
        db.execute("INSERT INTO messages(id, body) VALUES('m1', '{\"id\": \"m1\"}')")
        store.put(db, "tasks", {**store.get(db, "tasks", "t1"), "title": "Again"})
    check({"t1", "after"})
    card = '{"id": "m2", "role": "rem", "work": {"run_id": "t2-run-1"}}'
    with store.connect() as db:
        db.execute("INSERT INTO messages(id, body) VALUES('m2', ?)", (card,))
        store.put(db, "tasks", {**store.get(db, "tasks", "t1"), "title": "Once more"})
    tasks = check({"t1", "t2", "after"})
    assert next(t for t in tasks if t["id"] == "t2")["message_id"] == "m2"

    # A removed chat message builds every task: a start message may be gone.
    with store.connect() as db:
        db.execute("DELETE FROM messages WHERE id='m2'")
        store.put(db, "tasks", {**store.get(db, "tasks", "t1"), "title": "Last"})
    tasks = check({"t0", "t1", "t2", "t5", "after"})
    assert "message_id" not in next(t for t in tasks if t["id"] == "t2")


def test_next_due_names_the_first_moment_a_list_reads_differently():
    clock = datetime(2026, 11, 17, 12, tzinfo=UTC)
    soon, later = clock + timedelta(seconds=30), clock + timedelta(hours=2)
    assert next_due([{"id": "plain", "schedule": {"kind": "once"}}], clock) is None
    # A paused task's next occurrence doesn't start anything.
    assert next_due([{"enabled": False, "next_occurrence_at": soon.isoformat()}], clock) is None
    assert next_due([{"active_run": {"not_before": soon.isoformat()}}], clock) == soon
    assert next_due([{"active_run": {"sleep": {"until": later.isoformat()}}}], clock) == later
    # Moments at or before the build's clock are behind it: only a write changes the list.
    past = clock - timedelta(minutes=1)
    assert next_due([{"active_run": {"not_before": past.isoformat()}}], clock) is None
    assert next_due([{"active_run": {"not_before": clock.isoformat()}}], clock) is None
    assert (
        next_due(
            [
                {"next_occurrence_at": past.isoformat()},
                {"active_run": {"not_before": later.isoformat()}},
            ],
            clock,
        )
        == later
    )

    def waiting(at: datetime, kind: str = "time") -> dict[str, Any]:
        return {
            "schedule": {"kind": "once", "at": at.isoformat()},
            "dependency": {"prerequisites": [{"kind": kind, "state": "waiting"}]},
        }

    # A wait for a time comes due then, and its "today" label is read again each minute.
    assert next_due([waiting(soon)], clock) == soon
    assert next_due([waiting(later)], clock) == clock + CLOCK_LABELS_FOR
    assert next_due([waiting(later, "self_work")], clock) == clock + CLOCK_LABELS_FOR
    # A finished workflow draft's costs come from files no trigger counts.
    drafted = {"workflow_draft_result": {"status": "ready", "task_cost": {}}}
    assert next_due([drafted], clock) == clock + CLOCK_LABELS_FOR
