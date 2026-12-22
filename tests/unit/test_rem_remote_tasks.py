"""Rem tasks handed between paired desktops (gofer.ui.rem_remote_tasks), from both ends.

The full two-desktop runs live in tests/unit/test_device_fleet.py. These use one real
RemHome and a stand-in device service, so each refusal and lost-pairing path runs on
its own: a handed-over task the sender may no longer run here is stopped before it
starts, and a stand-in whose desktop is gone says so instead of waiting forever.
"""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

import pytest

from gofer.devices.control import DeviceControl
from gofer.devices.phone_guard import DESKTOP_LOCKED_DETAIL
from gofer.devices.registry import PairingError
from gofer.ui.rem_remote_tasks import locked_refusal, locked_wait, offline_reason
from tests.unit.test_device_fleet import Researcher, close_rem, rem_on, run_body
from tests.unit.test_rem_home import force_run

DESK = "Desk B"


class Registry:
    """The device registry as ``_paired`` reads it: one row per paired desktop."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.rows: dict[str, dict[str, Any]] = {}

    def _row(self, device_id: str) -> dict[str, Any]:
        if device_id not in self.rows:
            raise PairingError("unknown_device")
        return self.rows[device_id]


class Application:
    """The receiving desktop's device application: handed-over tasks and their replies."""

    def __init__(self) -> None:
        self.name = "Desk A"
        self.items: list[dict[str, Any]] = []
        self.finished: list[dict[str, Any]] = []
        self.started: list[tuple[str, str, str]] = []
        self.waiting: list[tuple[str, str, str]] = []
        # Requests whose result can't be delivered, as when the sender was forgotten.
        self.unreachable: set[str] = set()

    def rem_tasks(self) -> list[dict[str, Any]]:
        return list(self.items)

    def finish_rem_task(
        self, peer: str, request: str, state: str, text: str = "", **fields: Any
    ) -> None:
        if request in self.unreachable:
            raise PairingError("unknown_device")
        self.finished.append(
            {"peer": peer, "request": request, "state": state, "text": text, **fields}
        )

    def rem_task_started(self, peer: str, request: str, run_id: str) -> None:
        self.started.append((peer, request, run_id))

    def rem_task_waiting(self, peer: str, request: str, reason: str) -> None:
        self.waiting.append((peer, request, reason))


class Fleet:
    """The device service: every action fails as one to a desktop it can't reach."""

    def __init__(self) -> None:
        self.application = Application()
        self.registry = Registry()
        self.actions: list[dict[str, Any]] = []
        # The journal's answer to work_status, or None to fail it as unreachable.
        self.status: dict[str, Any] | None = None

    def action(self, body: dict[str, Any]) -> dict[str, Any]:
        self.actions.append(body)
        if body["action"] == "work_status" and self.status is not None:
            return dict(self.status)
        raise PairingError("device_unreachable")


@pytest.fixture
def rem(tmp_path: Path):
    project = tmp_path / "Raticode"
    project.mkdir()
    fleet = Fleet()
    home = rem_on(cast(DeviceControl, fleet), tmp_path / "rem", project, Researcher())
    created: list[dict[str, Any]] = []
    real_create = home.create_task

    def create_task(payload: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        created.append(payload)
        return cast(dict[str, Any], real_create(payload, **kwargs))

    home.create_task = create_task
    try:
        yield home, fleet, project, created
    finally:
        close_rem(home)


def item(project: Path, **patch: Any) -> dict[str, Any]:
    """A task another desktop handed over, as the device application lists it."""
    return {
        "peer": str(uuid4()),
        "peer_name": "Desk C",
        "request": str(uuid4()),
        "run_id": None,
        "state": "queued",
        "authorized": True,
        "root": str(project),
        "task": {
            "run_id": str(uuid4()),
            "type": "research",
            "execution_mode": "work",
            "title": "Find the slowdown",
            "prompt": "Why did startup slow down?",
            "checks": [],
        },
        **patch,
    }


def own_run(home: Any, project: Path, request: str = "own") -> dict[str, Any]:
    run = home.create_task(
        {
            "request_id": request,
            "title": "Find the slowdown",
            "type": "research",
            "prompt": "Why did startup slow down?",
            "project_dir": str(project),
        }
    )["task"]["active_run"]
    return dict(run)


def stand_in(home: Any, project: Path, state: str = "executing") -> dict[str, Any]:
    """A run this computer handed to Desk B, already sent there."""
    run = own_run(home, project, request="pin")
    handle = {
        "computer_id": str(uuid4()),
        "computer_name": DESK,
        "request_id": str(uuid4()),
        "thread_id": str(uuid4()),
        "project_id": str(uuid4()),
        "provider": "codex",
        "sent": True,
    }
    force_run(home, run["id"], state=state, remote=handle)
    return run_body(home, run["id"])


# The receiving desktop -----------------------------------------------------------------


@pytest.mark.parametrize(
    "patch", [{"authorized": False}, {"state": "cancelled"}], ids=["grant-lost", "stopped"]
)
def test_a_task_the_sender_may_not_run_here_is_stopped_before_it_starts(rem, patch):
    home, fleet, project, created = rem
    handed = item(project, **patch)
    home.remote.receive_one(fleet.application, handed)
    [finished] = fleet.application.finished
    assert finished["state"] == "cancelled"
    assert finished["detail"] == "Stopped before it started on Desk A"
    assert (finished["peer"], finished["request"]) == (handed["peer"], handed["request"])
    assert created == [] and fleet.application.started == []
    with home.store.read() as db:
        assert db.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0


def test_a_task_for_a_project_no_longer_shared_is_refused(rem):
    home, fleet, project, created = rem
    home.remote.receive_one(fleet.application, item(project, root=""))
    [finished] = fleet.application.finished
    assert finished["state"] == "rejected"
    assert finished["detail"] == "Desk A couldn't start it: that project is no longer shared"
    assert created == [] and fleet.application.started == []


def test_an_authorized_task_starts_as_this_desktops_own_pinned_task(rem):
    home, fleet, project, created = rem
    handed = item(project)
    handed["task"]["checks"] = [{"id": "answer", "description": "Name the causes"}]
    home.remote.receive_one(fleet.application, handed)
    [(peer, request, run_id)] = fleet.application.started
    assert (peer, request) == (handed["peer"], handed["request"])
    run = run_body(home, run_id)
    assert run["remote_origin"]["computer_id"] == handed["peer"]
    assert run["recipe"]["computer"] == home.computer_id()
    [check] = run["recipe"]["acceptance_criteria"]
    assert check["authored_by"] != "user"
    assert fleet.application.finished == []


def test_a_task_whose_run_is_gone_is_finished_as_failed(rem):
    home, fleet, project, _ = rem
    home.remote.receive_one(fleet.application, item(project, run_id=str(uuid4())))
    [finished] = fleet.application.finished
    assert finished["state"] == "failed"
    assert finished["detail"] == "The task's run is gone on Desk A"


def test_a_paused_run_whose_sender_lost_the_grant_is_stopped(rem):
    home, fleet, project, _ = rem
    run = own_run(home, project)
    force_run(home, run["id"], state="paused")
    handed = item(project, run_id=run["id"], state="running", authorized=False)
    home.remote.receive_one(fleet.application, handed)
    after = run_body(home, run["id"])
    assert after["state"] == "cancelling" and after["epoch"] == run["epoch"] + 1
    with home.store.read() as db:
        receipt = db.execute(
            "SELECT id FROM receipts WHERE id=?", (f"remote-stop:{handed['request']}",)
        ).fetchone()
    assert receipt is not None
    # The next pass sees it already stopping and asks nothing again.
    home.remote.receive_one(fleet.application, handed)
    assert run_body(home, run["id"])["epoch"] == after["epoch"]
    assert fleet.application.finished == []


def test_a_queued_run_tells_the_sender_why_it_waits(rem):
    home, fleet, project, _ = rem
    run = own_run(home, project)
    force_run(home, run["id"], waiting_reason="Waiting for a free worker")
    handed = item(project, run_id=run["id"], state="running")
    home.remote.receive_one(fleet.application, handed)
    assert fleet.application.waiting == [
        (handed["peer"], handed["request"], "Waiting for a free worker")
    ]


def test_a_locked_senders_tasks_wait_here_until_the_user_unlocks_it(rem):
    """A desktop the guard locked (phone_guard) gets no new task started here, and its
    task already queued for a worker waits too; the sender is told why."""
    home, fleet, project, created = rem
    application = fleet.application
    queued = item(project, locked=True)
    home.remote.receive_one(application, queued)
    assert created == [] and application.started == [] and application.finished == []
    assert application.waiting == [(queued["peer"], queued["request"], locked_wait("Desk A"))]

    # Accepted before the lock: its run here waits for a worker, and now for the Unlock.
    run = own_run(home, project)
    origin = {"computer_id": queued["peer"], "computer_name": "Desk C", "request_id": "r"}
    force_run(home, run["id"], state="queued", remote_origin=origin)
    held = item(project, peer=queued["peer"], run_id=run["id"], state="running", locked=True)
    application.items = [held]
    application.waiting.clear()
    home.tick()
    after = run_body(home, run["id"])
    assert after["state"] == "queued"
    assert after["waiting_reason"] == (
        "Waiting until you unlock Desk C in Settings > Devices > Paired devices: it sent a "
        "request this computer flagged as suspicious"
    )
    # The sender is told why (the real application sends each reason once).
    assert set(application.waiting) == {(held["peer"], held["request"], locked_wait("Desk A"))}

    # The user's Unlock lets it start.
    application.items = [{**held, "locked": False}]
    end = time.monotonic() + 15
    while run_body(home, run["id"])["state"] == "queued" and time.monotonic() < end:
        home.tick()
        time.sleep(0.05)
    assert run_body(home, run["id"])["state"] != "queued"


def test_an_undeliverable_result_is_logged_and_the_next_task_still_goes(rem, caplog):
    home, fleet, project, _ = rem
    forgotten = item(project, authorized=False)
    next_one = item(project, authorized=False)
    fleet.application.items = [forgotten, next_one]
    fleet.application.unreachable.add(forgotten["request"])
    with caplog.at_level(logging.INFO, logger="gofer.ui.rem_remote_tasks"):
        home.remote.receive()
    assert [f["request"] for f in fleet.application.finished] == [next_one["request"]]
    assert "A handed-over Rem task's result wasn't delivered: unknown_device" in caplog.text


# This computer: the stand-in ---------------------------------------------------------


def test_a_stand_in_for_a_paired_desktop_that_is_offline_waits_for_it(rem):
    home, fleet, project, _ = rem
    run = stand_in(home, project)
    computer = run["remote"]["computer_id"]
    fleet.registry.rows[computer] = {"state": "active"}
    home.placement.view = {"computers": [{"id": computer, "state": "offline"}]}
    home.remote.follow()
    after = run_body(home, run["id"])
    assert after["state"] == "executing"
    assert after["waiting_reason"] == offline_reason(DESK)


def test_a_stand_in_for_a_paired_desktop_that_is_online_says_what_failed(rem):
    home, fleet, project, _ = rem
    run = stand_in(home, project)
    computer = run["remote"]["computer_id"]
    fleet.registry.rows[computer] = {"state": "active"}
    home.placement.view = {"computers": [{"id": computer, "state": "online"}]}
    home.remote.follow()
    assert run_body(home, run["id"])["waiting_reason"] == (
        f"Waiting to reach {DESK} (device_unreachable)"
    )


def test_a_stand_in_for_an_unpaired_desktop_asks_to_stop_or_pair_again(rem):
    home, _, project, _ = rem
    run = stand_in(home, project)
    home.remote.follow()
    after = run_body(home, run["id"])
    assert after["state"] == "executing"
    assert after["waiting_reason"] == (
        f"{DESK} is no longer paired with this computer; stop this run, or pair it again"
    )


def test_stopping_a_stand_in_for_an_unpaired_desktop_stops_it_here(rem):
    home, _, project, _ = rem
    run = stand_in(home, project, state="cancelling")
    home.remote.follow()
    after = run_body(home, run["id"])
    assert after["state"] == "cancelled"
    assert after["summary_short"] == (
        f"Stopped here. {DESK} is no longer paired with this computer, so "
        "it may still be running there."
    )


def test_a_stop_that_cannot_reach_an_unpaired_desktop_stops_the_run_here(rem):
    home, fleet, project, _ = rem
    run = stand_in(home, project, state="cancelling")
    fleet.status = {"state": "running", "request_id": run["remote"]["request_id"], "events": []}
    home.remote.follow()
    assert [a["action"] for a in fleet.actions] == ["work_status", "cancel_work"]
    after = run_body(home, run["id"])
    assert after["state"] == "cancelled"
    assert after["summary_short"] == (
        f"Stopped here. {DESK} couldn't be told to stop it (device_unreachable), so it may "
        "still be running there."
    )


def test_a_stop_that_cannot_reach_a_paired_desktop_is_sent_again(rem):
    home, fleet, project, _ = rem
    run = stand_in(home, project, state="cancelling")
    computer = run["remote"]["computer_id"]
    fleet.registry.rows[computer] = {"state": "active"}
    fleet.status = {"state": "running", "request_id": run["remote"]["request_id"], "events": []}
    home.remote.follow()
    home.remote.follow()
    assert [a["action"] for a in fleet.actions].count("cancel_work") == 2
    after = run_body(home, run["id"])
    assert after["state"] == "cancelling" and not after["remote"].get("cancel_sent")
    assert after["waiting_reason"] == f"Waiting to reach {DESK} (device_unreachable)"


def test_a_stop_before_the_task_was_sent_stops_it_here_and_sends_nothing(rem):
    home, fleet, project, _ = rem
    run = stand_in(home, project, state="cancelling")
    force_run(home, run["id"], remote={**run["remote"], "sent": False})
    home.remote.follow()
    assert fleet.actions == []
    after = run_body(home, run["id"])
    assert after["state"] == "cancelled"
    assert after["summary_short"] == "Stopped the current run."


def test_a_task_too_long_to_send_fails_with_the_reason_instead_of_sending(rem):
    from gofer.devices.job_extensions import REM_TASK_PROMPT

    home, fleet, project, _ = rem
    run = stand_in(home, project)
    force_run(home, run["id"], remote={**run["remote"], "sent": False})
    with home.store.connect() as db:
        body = home.store.get(db, "runs", run["id"])
        body["recipe"]["prompt"] = "é" * REM_TASK_PROMPT
        home.store.put(db, "runs", body)
    fleet.status = {"state": "unknown", "request_id": run["remote"]["request_id"], "events": []}
    home.remote.follow()
    assert [a["action"] for a in fleet.actions] == ["work_status"]
    after = run_body(home, run["id"])
    assert after["state"] == "failed"
    assert after["summary_short"].startswith(
        f"This task can't run on {DESK}: Its prompt and checks"
    )


@pytest.mark.parametrize(
    ("recipe", "reason"),
    [
        ({"prompt": "x" * 40001}, "Its prompt has 40,001 characters, and at most 40,000"),
        (
            {"acceptance_criteria": [{"id": str(n), "description": "ok"} for n in range(21)]},
            "Another computer takes at most 20 checks of up to 1,000 characters each",
        ),
        (
            {"acceptance_criteria": [{"id": "long", "description": "x" * 1001}]},
            "Another computer takes at most 20 checks",
        ),
    ],
    ids=["prompt", "check-count", "check-length"],
)
def test_a_task_past_the_send_limits_is_refused_with_its_limit(rem, recipe, reason):
    home, *_ = rem
    run = {
        "id": "run",
        "recipe": {"title": "Find the slowdown", "type": "research", "prompt": "Why?", **recipe},
    }
    with pytest.raises(ValueError, match=reason):
        home.remote.task_payload(run)


def ended(state: str, detail: str = "") -> dict[str, Any]:
    payload = {"state": state, "detail": detail, "usage": {"provider": "claude_code"}}
    return {"state": state, "events": [{"type": "job.status", "payload": payload}]}


@pytest.mark.parametrize(
    ("reported", "state", "summary"),
    [
        (ended("cancelled"), "cancelled", f"Stopped on {DESK}."),
        (
            ended("rejected", "Hosting is off"),
            "failed",
            f"{DESK} refused this task: Hosting is off",
        ),
        (
            ended("failed", "No provider"),
            "failed",
            f"{DESK} couldn't finish this task: No provider",
        ),
        (
            ended("outcome_unknown"),
            "failed",
            f"{DESK} couldn't finish this task: it reported no reason",
        ),
    ],
    ids=["stopped-there", "refused", "failed", "no-reason"],
)
def test_a_stand_in_settles_with_what_its_desktop_reported(rem, reported, state, summary):
    from gofer.core.usage_ledger import run_summary

    home, fleet, project, _ = rem
    run = stand_in(home, project)
    fleet.status = {"request_id": run["remote"]["request_id"], **reported}
    home.remote.follow()
    after = run_body(home, run["id"])
    assert (after["state"], after["summary_short"]) == (state, summary)
    assert after["remote"]["result"]["state"] == reported["state"]
    # This computer keeps one usage row for it, with the provider that ran it there.
    assert run_summary(run["id"], home.data_dir)["provider"] == "claude_code"


@pytest.mark.parametrize(
    ("detail", "summary"),
    [
        (DESKTOP_LOCKED_DETAIL, locked_refusal(DESK)),
        ("No room", f"{DESK} couldn't finish this task: No room"),
    ],
    ids=["locked", "other"],
)
def test_a_stand_in_refused_before_it_queued_there_says_why(rem, detail, summary):
    home, fleet, project, _ = rem
    run = stand_in(home, project)
    refused = {"code": "unauthorized", "retryable": False, "detail": detail}
    fleet.status = {
        "request_id": run["remote"]["request_id"],
        "state": "failed",
        "events": [{"type": "error", "payload": refused}],
    }
    home.remote.follow()
    after = run_body(home, run["id"])
    assert (after["state"], after["summary_short"]) == ("failed", summary)


def test_a_failed_pass_is_logged_once_and_its_recovery_once(rem, caplog):
    home, fleet, *_ = rem
    application = fleet.application

    def unreadable() -> list[dict[str, Any]]:
        raise OSError("disk gone")

    application.rem_tasks = unreadable  # type: ignore[method-assign]
    with caplog.at_level(logging.INFO, logger="gofer.ui.rem_remote_tasks"):
        home.remote.tick()
        home.remote.tick()
        assert home.remote.error == "disk gone"
        del application.rem_tasks
        home.remote.tick()
    assert home.remote.error is None
    messages = [r.getMessage() for r in caplog.records]
    assert messages == [
        "Couldn't follow Rem tasks on paired desktops: disk gone",
        "Rem tasks on paired desktops are followed again",
    ]
