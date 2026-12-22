"""Done keeps the last week's finished tasks; older and archived ones are Archived tasks."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from gofer.ui import rem_task_archive
from gofer.ui.rem_home_store import RemHomeStore
from gofer.ui.rem_task_list import TaskList
from tests.unit.test_rem_home_api import api  # noqa: F401 - the shared API fixture

CLOCK = datetime(2026, 12, 17, 12, tzinfo=UTC)


class _Board:
    def ticket_revision(self) -> int:
        return 0

    def resolve(self, keys: list[str]) -> dict[str, Any]:
        return {}


def _finished(db: Any, store: RemHomeStore, identity: str, ended: datetime, **task: Any) -> None:
    """A one-time task whose only run succeeded at ``ended``."""
    store.put(
        db,
        "tasks",
        {
            "id": identity,
            "title": f"Task {identity}",
            "type": "research",
            "revision": 1,
            "state": "enabled",
            "schedule": {"kind": "once"},
            "created_at": (ended - timedelta(minutes=5)).isoformat(),
            **task,
        },
    )
    store.put(
        db,
        "runs",
        {
            "id": f"{identity}-run",
            "task_id": identity,
            "occurrence": f"{identity}:1",
            "state": "succeeded",
            "created_at": (ended - timedelta(minutes=5)).isoformat(),
            "finished_at": ended.isoformat(),
        },
    )


def _count_builds(store: RemHomeStore, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    built: list[str] = []
    view = store.task_view

    def counted(db: Any, task: dict[str, Any], *, summary: bool = False) -> dict[str, Any]:
        built.append(task["id"])
        return view(db, task, summary=summary)

    monkeypatch.setattr(store, "task_view", counted)
    return built


def test_finished_mirrors_the_done_group():
    done = {"last_run": {"state": "succeeded", "finished_at": CLOCK.isoformat()}}
    assert rem_task_archive.finished(done)
    assert not rem_task_archive.finished({})
    assert not rem_task_archive.finished({**done, "active_run": {"state": "executing"}})
    assert not rem_task_archive.finished({**done, "next_occurrence_at": CLOCK.isoformat()})
    assert not rem_task_archive.finished({**done, "state": "paused"})
    assert not rem_task_archive.finished({**done, "dependency": {"state": "waiting"}})
    failed = {"last_run": {"state": "failed"}}
    assert not rem_task_archive.finished(failed), "an update to dismiss is under Needs you"
    assert rem_task_archive.finished({"last_run": {"state": "failed", "acknowledged": True}})
    assert not rem_task_archive.finished({"last_run": {"state": "paused"}})


def test_done_keeps_the_last_week_and_archived_tasks_page_newest_first(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    with store.connect() as db:
        for days in range(1, 15):
            _finished(db, store, f"d{days}", CLOCK - timedelta(days=days, minutes=1))
        _finished(db, store, "cody-old", CLOCK - timedelta(days=20), rem_id="cody")
    listed = TaskList(store, _Board(), lambda: {"revision": 0}, clock=lambda: CLOCK)

    view, _version = listed.view()
    # Done is the tasks that finished within the last 7 days; nothing older is sent.
    assert sorted(task["id"] for task in view["tasks"]) == [f"d{days}" for days in range(1, 7)]
    assert view["archived"] == {"counts": {"rem": 8, "cody": 1}}

    first = listed.archived_page(limit=3)
    assert first["total"] == 9
    assert [task["id"] for task in first["tasks"]] == ["d7", "d8", "d9"]
    assert {task["archived_by"] for task in first["tasks"]} == {"age"}
    second = listed.archived_page(offset=3, limit=10)
    assert [task["id"] for task in second["tasks"]] == [
        "d10",
        "d11",
        "d12",
        "d13",
        "d14",
        "cody-old",
    ]
    mine = listed.archived_page(rem_id="cody")
    assert [task["id"] for task in mine["tasks"]] == ["cody-old"] and mine["total"] == 1
    # The page's copies carry archived_by; the list's own views stay as built.
    assert "archived_by" not in listed.tasks().archived[0]
    with pytest.raises(ValueError):
        listed.archived_page(limit=0)


def test_a_task_moves_to_archived_by_age_without_building_any_view(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    store = RemHomeStore(tmp_path)
    with store.connect() as db:
        _finished(db, store, "recent", CLOCK - timedelta(days=6, hours=23))
        _finished(db, store, "newer", CLOCK - timedelta(days=1))
    built = _count_builds(store, monkeypatch)
    now = [CLOCK]
    listed = TaskList(store, _Board(), lambda: {"revision": 0}, clock=lambda: now[0])
    first, version = listed.view()
    assert {task["id"] for task in first["tasks"]} == {"recent", "newer"}
    assert len(built) == 2

    now[0] = CLOCK + timedelta(minutes=59)
    assert listed.view()[1] == version, "nothing aged out yet"
    now[0] = CLOCK + timedelta(hours=1)
    aged, changed = listed.view()
    assert changed != version
    assert [task["id"] for task in aged["tasks"]] == ["newer"]
    assert aged["archived"] == {"counts": {"rem": 1}}
    assert len(built) == 2, "aging only splits the list again"


def test_archive_moves_done_to_archived_and_back_without_deleting(api):  # noqa: F811
    request, service = api
    store = service.store
    clock = datetime.now(UTC)
    with store.connect() as db:
        for number in range(5):
            _finished(db, store, f"t{number}", clock - timedelta(hours=number + 1))
        _finished(db, store, "old", clock - timedelta(days=10))
        store.put(db, "tasks", {"id": "busy", "title": "Busy", "schedule": {"kind": "once"}})
        store.put(
            db,
            "runs",
            {
                "id": "busy-run",
                "task_id": "busy",
                "occurrence": "busy:1",
                "state": "executing",
                "created_at": clock.isoformat(),
            },
        )
    listed = request("GET", "/api/rem/tasks").json()
    assert {task["id"] for task in listed["tasks"]} == {"t0", "t1", "t2", "t3", "t4", "busy"}
    assert listed["archived"] == {"counts": {"rem": 1}}

    body = {"request_id": "archive-1", "task_ids": ["t0", "t1", "t2", "busy", "missing"]}
    archived = request("POST", "/api/rem/tasks/archive", body=body)
    assert archived.status == 200, archived.json()
    assert archived.json() == {"archived": ["t0", "t1", "t2"], "count": 3, "skipped": 2}
    # The same request_id answers with the first result and changes nothing more.
    assert request("POST", "/api/rem/tasks/archive", body=body).json() == archived.json()

    after = request("GET", "/api/rem/tasks").json()
    assert {task["id"] for task in after["tasks"]} == {"t3", "t4", "busy"}
    assert after["archived"] == {"counts": {"rem": 4}}
    page = request("GET", "/api/rem/tasks?archived=1&limit=10").json()
    assert [task["id"] for task in page["tasks"]] == ["t0", "t1", "t2", "old"]
    assert [task["archived_by"] for task in page["tasks"]] == ["user", "user", "user", "age"]
    # Nothing was deleted: each task, its revision and its run are still there.
    one = request("GET", "/api/rem/tasks/t1").json()["task"]
    assert one["revision"] == 1 and one["last_run"]["id"] == "t1-run" and one["archived_at"]

    # Archive all, without task_ids, takes the rest of Done; the running task stays.
    rest = request("POST", "/api/rem/tasks/archive", body={"request_id": "archive-all"}).json()
    assert sorted(rest["archived"]) == ["t3", "t4"] and rest["skipped"] == 0
    assert [task["id"] for task in request("GET", "/api/rem/tasks").json()["tasks"]] == ["busy"]

    # Move back to Done clears the mark; an old task stays archived by age.
    back = request(
        "POST",
        "/api/rem/tasks/archive",
        body={"request_id": "restore-1", "task_ids": ["t0", "t3", "old"], "archived": False},
    ).json()
    assert back == {"restored": ["t0", "t3"], "count": 2, "skipped": 0}
    shown = {task["id"] for task in request("GET", "/api/rem/tasks").json()["tasks"]}
    assert shown == {"t0", "t3", "busy"}
    refused = request(
        "POST", "/api/rem/tasks/archive", body={"request_id": "restore-all", "archived": False}
    )
    assert refused.status == 400

    # An archived task that runs again comes back to Done once that run finishes.
    with store.connect() as db:
        store.put(
            db,
            "runs",
            {
                "id": "t1-run-2",
                "task_id": "t1",
                "occurrence": "t1:2",
                "state": "succeeded",
                "created_at": (datetime.now(UTC) + timedelta(seconds=1)).isoformat(),
                "finished_at": (datetime.now(UTC) + timedelta(seconds=2)).isoformat(),
            },
        )
    assert "t1" in {task["id"] for task in request("GET", "/api/rem/tasks").json()["tasks"]}


def test_thousands_of_finished_tasks_poll_as_a_count(
    api,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
):
    """2,500 finished tasks, as on the computer that asked for this: a poll sends only the
    last week's and counts the rest, and reading archived tasks builds no view again."""
    request, service = api
    store = service.store
    clock = datetime.now(UTC)
    with store.connect() as db:
        for number in range(2500):
            # About 70 a day, newest first: the last week holds 7 * 70 of them.
            _finished(db, store, f"f{number}", clock - timedelta(minutes=20 * number + 10))
    started = time.perf_counter()
    listed = request("GET", "/api/rem/tasks").json()
    first_seconds = time.perf_counter() - started
    week = sum(1 for number in range(2500) if 20 * number + 10 < 7 * 24 * 60)
    assert len(listed["tasks"]) == week
    assert listed["archived"] == {"counts": {"rem": 2500 - week}}
    built = _count_builds(store, monkeypatch)
    started = time.perf_counter()
    for _ in range(10):
        again = request("GET", f"/api/rem/tasks?known={listed['version']}").json()
        assert again == {"unchanged": True, "version": listed["version"]}
        page = request("GET", "/api/rem/tasks?archived=1&offset=0&limit=50").json()
        assert len(page["tasks"]) == 50 and page["total"] == 2500 - week
    polls_seconds = (time.perf_counter() - started) / 10
    assert built == [], "polls and archived pages answer from the cached build"
    print(
        f"first read {first_seconds:.2f}s, {len(json.dumps(listed)) // 1024} KiB; "
        f"poll + archived page {polls_seconds * 1000:.0f} ms"
    )
