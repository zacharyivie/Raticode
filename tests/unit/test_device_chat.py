import asyncio
import secrets
import threading
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from gofer.core.command_slots import slots_root, validate_settings, write_settings
from gofer.core.worker_claims import WorkerClaims
from gofer.devices.application import DeviceApplication
from gofer.devices.registry import DeviceRegistry
from gofer.ui.chat_jobs import ChatJobs
from gofer.ui.chat_steering import ChatSteering
from gofer.ui.device_chat import DeviceChatBridge


class Work:
    def __init__(self) -> None:
        self.results: list[tuple[str, str, str, str | None]] = []
        self.recorded: list[tuple[str, str, list[dict[str, Any]]]] = []
        self.done = threading.Event()
        self.granted = True

    def record_attachments(self, peer, request_id, attachments):
        self.recorded.append((peer, request_id, attachments))

    def claim(self):
        return None

    def authorized(self, peer, thread):
        return self.granted

    def runnable(self, peer, request_id):
        return self.granted

    def complete(self, peer, request_id, text, error=None):
        self.results.append((peer, request_id, text, error))
        self.done.set()


def request(tmp_path: Path) -> dict[str, Any]:
    return {
        "peer": str(uuid4()),
        "turn_id": str(uuid4()),
        "event": {
            "thread_id": str(uuid4()),
            "request_id": str(uuid4()),
            "payload": {
                "text": "question",
                "permission_mode": "danger-full-access",
                "project_path": "/untrusted",
            },
        },
        "context": {"provider": "codex", "model": "cli-default", "project_path": str(tmp_path)},
        "messages": [
            {"role": "user", "content": "old question"},
            {"role": "assistant", "content": "old answer"},
            {"role": "user", "content": "question"},
        ],
    }


def test_existing_jobs_run_once_with_local_context_and_history(tmp_path):
    captured = []

    async def source(**kwargs):
        captured.append(kwargs)
        yield {"type": "final", "message": {"body": "answer"}}

    work = Work()
    jobs, steering = ChatJobs(tmp_path), ChatSteering(tmp_path)
    bridge = DeviceChatBridge(work, jobs, steering, tmp_path, source=source)
    task = request(tmp_path)
    bridge.dispatch(task)
    assert work.done.wait(5)
    list(jobs.events(task["event"]["thread_id"], task["turn_id"]))
    assert work.results[0][2:] == ("answer", None)
    assert captured[0]["permission_mode"] == "workspace-write"
    assert captured[0]["working_dir"] == tmp_path
    assert captured[0]["messages"][1] == {"role": "assistant", "body": "old answer"}
    bridge.dispatch(task)
    assert len(captured) == 1
    bridge.close()
    jobs.close()
    steering.close()


def test_invalid_policy_and_revocation_never_launch_provider(tmp_path):
    launched = []

    async def source(**kwargs):
        launched.append(kwargs)
        yield {"type": "final", "message": {"body": "should not happen"}}

    for mode, granted in [("invalid-policy", True), ("read-only", False)]:
        work = Work()
        work.granted = granted
        jobs, steering = ChatJobs(tmp_path), ChatSteering(tmp_path)
        bridge = DeviceChatBridge(work, jobs, steering, tmp_path, source=source)
        task = request(tmp_path)
        task["context"]["permission_mode"] = mode
        bridge.dispatch(task)
        assert work.done.wait(5)
        list(jobs.events(task["event"]["thread_id"], task["turn_id"]))
        assert work.results[0][3] == "dispatch_failed"
        bridge.close()
        jobs.close()
        steering.close()
    assert launched == []


async def test_revoking_grant_cancels_running_provider(tmp_path):
    started, cancelled = threading.Event(), threading.Event()

    async def source(**kwargs):
        started.set()
        while not kwargs["cancel_event"].is_set():
            await asyncio.sleep(0.01)
        cancelled.set()
        yield {"type": "stopped"}

    work = Work()
    jobs, steering = ChatJobs(tmp_path), ChatSteering(tmp_path)
    bridge = DeviceChatBridge(work, jobs, steering, tmp_path, source=source)
    task = request(tmp_path)
    bridge.dispatch(task)
    assert await asyncio.to_thread(started.wait, 5)
    runner = asyncio.create_task(bridge.run())
    work.granted = False
    assert await asyncio.to_thread(cancelled.wait, 5)
    assert await asyncio.to_thread(work.done.wait, 5)
    bridge.close()
    await runner
    jobs.close()
    steering.close()


async def test_dispatch_recovers_after_transient_claim_failure(tmp_path):
    class IntermittentWork(Work):
        attempts = 0

        def claim(self, **_kinds):
            self.attempts += 1
            if self.attempts == 1:
                raise OSError("temporary storage failure")
            self.done.set()
            return None

    work = IntermittentWork()
    jobs, steering = ChatJobs(tmp_path), ChatSteering(tmp_path)
    bridge = DeviceChatBridge(work, jobs, steering, tmp_path)
    runner = asyncio.create_task(bridge.run())
    assert await asyncio.to_thread(work.done.wait, 5)
    assert work.attempts >= 2
    bridge.close()
    await runner
    jobs.close()
    steering.close()


def test_phone_attachment_is_saved_with_the_desktop_thread(tmp_path):
    captured = []
    desktop_thread = "desktop-thread"

    async def source(**kwargs):
        captured.append(kwargs)
        assert "raticode_attachment" in kwargs["messages"][-1]["body"]
        yield {"type": "final", "message": {"body": "File read"}}

    work = Work()
    jobs, steering = ChatJobs(tmp_path), ChatSteering(tmp_path)
    bridge = DeviceChatBridge(work, jobs, steering, tmp_path, source=source)
    task = request(tmp_path)
    task["context"]["desktop_thread_id"] = desktop_thread
    task["attachments"] = [
        {"id": "phone-file", "name": "sample.txt", "mime": "text/plain", "data": b"sample"}
    ]
    bridge.dispatch(task)
    assert work.done.wait(5)
    list(jobs.events(desktop_thread, task["turn_id"]))
    assert captured
    assert work.results[0][2:] == ("File read", None)
    # The file outlives the turn, under the desktop thread, so later desktop
    # turns that resend this message can still read it.
    files = list((tmp_path / "chat-attachments" / desktop_thread).iterdir())
    assert [path.read_bytes() for path in files] == [b"sample"]
    ((peer, request_id, saved),) = work.recorded
    assert (peer, request_id) == (task["peer"], task["event"]["request_id"])
    assert saved == [
        {
            "id": "phone-file",
            "name": "sample.txt",
            "size": 6,
            "type": "text/plain",
            "mime": "text/plain",
            "storageName": files[0].name,
        }
    ]
    bridge.close()
    jobs.close()
    steering.close()


def test_earlier_phone_attachments_reach_later_turns(tmp_path):
    from gofer.ui.chat_media import store_chat_attachments

    captured = []

    async def source(**kwargs):
        captured.append(kwargs)
        yield {"type": "final", "message": {"body": "ok"}}

    thread = "desktop-thread"
    stored = store_chat_attachments(
        {"threadId": thread, "files": [{"name": "photo.png", "type": "image/png", "data": ""}]},
        tmp_path,
    )["attachments"]
    work = Work()
    jobs, steering = ChatJobs(tmp_path), ChatSteering(tmp_path)
    bridge = DeviceChatBridge(work, jobs, steering, tmp_path, source=source)
    task = request(tmp_path)
    task["context"]["desktop_thread_id"] = thread
    task["messages"] = [
        {"role": "user", "content": "look at this", "attachments": stored},
        {"role": "user", "content": "lost", "attachments": [{"name": "gone.png"}]},
        {"role": "assistant", "content": "seen"},
        {"role": "user", "content": "what was in the photo?"},
    ]
    bridge.dispatch(task)
    assert work.done.wait(5)
    list(jobs.events(thread, task["turn_id"]))
    first, lost = captured[0]["messages"][:2]
    assert (
        f'path="{tmp_path / "chat-attachments" / thread / stored[0]["storageName"]}"'
        in (first["body"])
    )
    assert "[Attachment no longer available: gone.png]" in lost["body"]
    bridge.close()
    jobs.close()
    steering.close()


def test_fleet_permission_requires_an_explicit_boolean(tmp_path):
    import pytest

    from gofer.ui.device_chat import validate_context

    context = request(tmp_path)["context"]
    for value in ("true", "false", 1, None):
        with pytest.raises(ValueError, match="invalid_fleet_permission"):
            validate_context({**context, "fleet_execute": value})
    assert validate_context({**context, "fleet_execute": True})["fleet_execute"] is True
    assert validate_context({**context, "fleet_execute": False})["fleet_execute"] is False


@pytest.mark.parametrize("provider", ["cursor", "copilot", "opencode"])
def test_additional_remote_providers_keep_existing_default_policy(tmp_path, provider):
    from gofer.ui.device_chat import validate_context

    context = request(tmp_path)["context"]
    assert (
        validate_context({**context, "provider": provider, "permission_mode": "default"})[
            "provider"
        ]
        == provider
    )
    with pytest.raises(ValueError, match="unsupported_provider_permission"):
        validate_context({**context, "provider": provider, "permission_mode": "danger-full-access"})


class Secrets:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def get(self, account: str) -> str | None:
        return self.values.get(account)

    def put(self, account: str, value: str) -> None:
        self.values[account] = value


def paired(registry: DeviceRegistry, role: str) -> str:
    """A trusted peer: ``desktop`` for another desktop, ``controller`` for a phone."""
    peer, pin = str(uuid4()), secrets.token_bytes(32)
    registry.propose(peer, pin, "controller", registry.clock() + 300)
    registry.confirm(peer, pin.hex())
    registry.acknowledge(
        peer,
        pin,
        "controller",
        {"type": "session.ready_ack", "device_id": peer, "trust_revision": 1},
    )
    registry.db.execute("UPDATE peers SET role=? WHERE device_id=?", (role, peer))
    return peer


def submit(app: DeviceApplication, peer: str, project: Path, kind: str) -> dict[str, Any]:
    """A granted thread on this desktop and one request in it from ``peer``."""
    thread, project_id = str(uuid4()), str(uuid4())
    app.authorize(
        peer,
        thread,
        {
            "provider": "codex",
            "model": "cli-default",
            "project_id": project_id,
            "project_path": str(project),
        },
    )
    event: dict[str, Any] = {
        "version": 2,
        "id": str(uuid4()),
        "thread_id": thread,
        "request_id": str(uuid4()),
        "sequence": 0,
        "type": kind,
        "payload": {"text": "Run the checks", "attachment_ids": []},
    }
    if kind == "job.submit":
        event["payload"] = {
            "job_id": event["request_id"],
            "target_device_id": app.registry.identity.device_id,
            "project_id": project_id,
            "resource_ids": [],
            "intent": "Run the checks",
            "expected_policy_revision": 1,
        }
    app.handle(peer, event)
    return event


def work_state(app: DeviceApplication, event: dict[str, Any]) -> str:
    row = app.registry.db.execute(
        "SELECT state FROM device_work WHERE request=?", (event["request_id"],)
    ).fetchone()
    return str(row[0])


class Busy:
    """A provider that keeps each turn running until released."""

    def __init__(self) -> None:
        self.release = threading.Event()
        self.started: list[str] = []

    async def __call__(self, **kwargs: Any):
        self.started.append(kwargs["messages"][-1]["body"])
        while not self.release.is_set():
            await asyncio.sleep(0.01)
        yield {"type": "final", "message": {"body": "done"}}


@pytest.fixture
def full_desktop(tmp_path: Path):
    """This desktop with a worker limit of 2 and two Rem workers claimed."""
    write_settings(slots_root(tmp_path), validate_settings({"maxWorkers": 2}))
    registry = DeviceRegistry(tmp_path / "devices", Secrets(), initialize=True)
    app = DeviceApplication(registry)
    app.name = "Workstation"
    provider = Busy()
    jobs, steering = ChatJobs(tmp_path), ChatSteering(tmp_path)
    bridge = DeviceChatBridge(app, jobs, steering, tmp_path, source=provider)
    bridge.claims = WorkerClaims()
    bridge.computer_id = lambda: "pc-1"
    rem = [bridge.claims.claim("pc-1", "rem", 2) for _ in range(2)]
    assert all(rem)
    try:
        yield app, bridge, provider, rem
    finally:
        provider.release.set()
        bridge.close()
        deadline = time.monotonic() + 5
        while bridge.claims.held(consumer="phone") and time.monotonic() < deadline:
            time.sleep(0.01)
        jobs.close()
        steering.close()
        registry.close()


def until(condition: Any, timeout: float = 5) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if value := condition():
            return value
        time.sleep(0.01)
    raise AssertionError("condition not met")


def test_an_organization_job_queued_before_the_removal_fails_with_the_reason(
    full_desktop, tmp_path
):
    """Work a removed organization sent from another desktop never starts here."""
    from gofer.devices.application import RETIRED_JOB

    app, bridge, provider, rem = full_desktop
    desktop = paired(app.registry, "desktop")
    job = submit(app, desktop, tmp_path, "job.submit")
    # Queued by an older Raticode, before job.submit lost its organization field.
    old = {
        **job,
        "payload": {
            **job["payload"],
            "organization": {"organizationId": "org-1", "taskId": "t-1", "parentRunId": "r"},
        },
    }
    app.registry.db.execute(
        "UPDATE device_work SET event=? WHERE request=?",
        (app._encode(desktop, old), job["request_id"]),
    )
    rem[0].release()
    assert app.claim() is None
    assert work_state(app, job) == "failed"
    assert provider.started == []
    told = [
        e["payload"]
        for e in app.pending(desktop)
        if e["type"] == "job.status" and e["request_id"] == job["request_id"]
    ]
    assert told[-1]["state"] == "failed" and told[-1]["detail"] == RETIRED_JOB


def test_phone_turn_still_starts_on_a_full_desktop_and_is_counted(full_desktop, tmp_path):
    app, bridge, provider, rem = full_desktop
    phone = paired(app.registry, "controller")
    turn = submit(app, phone, tmp_path, "chat.submit")
    # Your own turn waits only for your other turns, not for Rem's workers.
    assert bridge._tick()
    until(lambda: provider.started)
    assert work_state(app, turn) == "running"
    assert bridge.claims.running("pc-1") == {"rem": 2, "phone": 1}
    assert {"kind": "phone", "label": "phone turn"} in bridge.claims.running_work("pc-1")
    assert bridge.running() == 1
    provider.release.set()
    until(lambda: work_state(app, turn) == "completed")
    until(lambda: bridge.running() == 0)


@pytest.fixture
def idle_desktop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """This desktop with room for work, counting worker claims."""
    write_settings(slots_root(tmp_path), validate_settings({"maxWorkers": 4}))
    registry = DeviceRegistry(tmp_path / "devices", Secrets(), initialize=True)
    app = DeviceApplication(registry)
    provider = Busy()
    jobs, steering = ChatJobs(tmp_path), ChatSteering(tmp_path)
    bridge = DeviceChatBridge(app, jobs, steering, tmp_path, source=provider)
    bridge.claims = WorkerClaims()
    bridge.computer_id = lambda: "pc-1"
    calls: dict[str, list[Any]] = {"claim": []}
    claim = bridge.claims.claim

    def counted_claim(*args: Any, **kwargs: Any) -> Any:
        calls["claim"].append(args)
        return claim(*args, **kwargs)

    monkeypatch.setattr(bridge.claims, "claim", counted_claim)
    try:
        yield app, bridge, provider, calls
    finally:
        provider.release.set()
        bridge.close()
        deadline = time.monotonic() + 5
        while bridge.claims.held("pc-1") and time.monotonic() < deadline:
            time.sleep(0.01)
        jobs.close()
        steering.close()
        registry.close()


def test_empty_ticks_never_take_a_worker(idle_desktop):
    app, bridge, provider, calls = idle_desktop
    assert not any(bridge._tick() for _ in range(20))
    # No worker was claimed, even for a moment.
    assert calls == {"claim": []}
    assert bridge.claims.held("pc-1") == 0
    assert provider.started == []


def test_work_a_paired_desktop_sends_runs_under_handed_over_limits(tmp_path):
    """Limits come from who sent the work, its kind and the grant, not a sender's field.

    A job.submit (sent by the other desktop's fleet tools) and a chat.submit on a project
    grant both run unattended. A phone turn and a thread the desktop runs here through
    Run threads from this desktop keep their grant.
    """
    from gofer.devices.application import host_template

    captured: dict[str, dict[str, Any]] = {}

    async def source(**kwargs):
        captured[kwargs["messages"][-1]["body"]] = kwargs
        yield {"type": "final", "message": {"body": "done"}}

    project = tmp_path / "project"
    project.mkdir()
    brain = {"enabled": True, "root": str(tmp_path / "brain")}
    resources = {"shell": True, "web": True, "agents": True, "browser": True, "mcpServers": []}
    grant = {
        "provider": "claude_code",
        "model": "cli-default",
        "project_path": str(project),
        "workflow": {"remSecondBrain": brain, "remResources": resources},
    }
    registry = DeviceRegistry(tmp_path / "devices", Secrets(), initialize=True)
    app = DeviceApplication(registry)
    desktop, phone = paired(registry, "desktop"), paired(registry, "controller")
    jobs, steering = ChatJobs(tmp_path / "jobs"), ChatSteering(tmp_path / "jobs")
    bridge = DeviceChatBridge(app, jobs, steering, tmp_path, source=source)
    sequence = iter(range(1000))

    def event(thread: str, kind: str, text: str, project_id: str) -> dict[str, Any]:
        payload: dict[str, Any] = {"text": text, "attachment_ids": []}
        if kind == "job.submit":
            payload = {
                "job_id": "",
                "target_device_id": app.registry.identity.device_id,
                "project_id": project_id,
                "resource_ids": [],
                "intent": text,
                "expected_policy_revision": 1,
            }
        request_id = str(uuid4())
        if kind == "job.submit":
            payload["job_id"] = request_id
        return {
            "version": 2,
            "id": str(uuid4()),
            "thread_id": thread,
            "request_id": request_id,
            "sequence": next(sequence),
            "type": kind,
            "payload": payload,
        }

    def run(peer: str, thread: str, kind: str, text: str, project_id: str) -> dict[str, Any]:
        sent = event(thread, kind, text, project_id)
        app.handle(peer, sent)
        claimed = app.claim()
        assert claimed is not None and claimed["event"]["request_id"] == sent["request_id"]
        bridge.dispatch(claimed)
        # The turn's job ends before the next one starts on the same thread.
        list(jobs.events(thread, claimed["turn_id"]))
        assert work_state(app, sent) == "completed"
        return captured[text]

    def limited(turn: dict[str, Any]) -> None:
        workflow = turn["workflow"]
        assert workflow["remBlockGitPush"] is True
        assert workflow["remUnattended"] is True
        assert workflow["remManagedTask"]["limitDataFolder"] is True
        assert workflow["remManagedTask"]["claudeSandbox"] is True
        assert "remSecondBrain" not in workflow
        assert workflow["remResources"]["agents"] is False
        assert "Rem on a paired desktop sent this work" in turn["agent_instructions"]
        assert "Nobody is watching this run" in turn["agent_instructions"]

    def kept(turn: dict[str, Any]) -> None:
        workflow = turn["workflow"]
        assert workflow["remSecondBrain"] == brain
        assert workflow["remResources"] == resources
        assert "remManagedTask" not in workflow
        assert "remBlockGitPush" not in workflow
        assert "remUnattended" not in workflow
        assert "agent_instructions" not in turn

    try:
        # A project grant to the other desktop: its fleet job and its chat are limited.
        granted, project_id = str(uuid4()), str(uuid4())
        app.authorize(desktop, granted, {**grant, "project_id": project_id})
        limited(run(desktop, granted, "job.submit", "Fleet job", project_id))
        limited(run(desktop, granted, "chat.submit", "Desktop chat", project_id))

        # The same grant to a phone keeps its tools and Second Brain.
        phone_thread = str(uuid4())
        app.authorize(phone, phone_thread, {**grant, "project_id": project_id})
        kept(run(phone, phone_thread, "chat.submit", "Phone chat", project_id))

        # A thread the desktop runs here through Run threads from this desktop keeps them.
        app.enable_hosting(desktop, True)
        app.host_template(desktop, {**grant, "project_id": project_id})
        created = app.handle(
            desktop,
            {
                "version": 2,
                "id": str(uuid4()),
                "thread_id": None,
                "request_id": str(uuid4()),
                "sequence": next(sequence),
                "type": "thread.create",
                "payload": {
                    "title": "Remote thread",
                    "project_id": project_id,
                    "resource_ids": [],
                    "provider": "claude_code",
                    "model": "cli-default",
                    "template_thread_id": host_template(desktop),
                },
            },
        )
        hosted = next(e["thread_id"] for e in created if e["type"] == "thread.snapshot")
        kept(run(desktop, hosted, "chat.submit", "Hosted chat", project_id))
    finally:
        bridge.close()
        jobs.close()
        steering.close()
        registry.close()


def test_phone_edit_resets_the_session_and_a_fork_copies_its_parent(tmp_path):
    """An edit's turn starts a new provider session; a fork's turn names its parent."""
    captured = []

    async def source(**kwargs):
        captured.append(kwargs)
        yield {"type": "final", "message": {"body": "answer"}}

    work = Work()
    jobs, steering = ChatJobs(tmp_path), ChatSteering(tmp_path)
    bridge = DeviceChatBridge(work, jobs, steering, tmp_path, source=source)
    edited = request(tmp_path)
    edited["event"]["session"] = "reset"
    edited["context"]["forked_from"] = "parent-thread"
    bridge.dispatch(edited)
    assert work.done.wait(5)
    list(jobs.events(edited["event"]["thread_id"], edited["turn_id"]))
    assert captured[0]["reset_session"] is True
    assert captured[0]["fork_from"] == "parent-thread"
    work.done.clear()
    plain = request(tmp_path)
    bridge.dispatch(plain)
    assert work.done.wait(5)
    list(jobs.events(plain["event"]["thread_id"], plain["turn_id"]))
    assert "reset_session" not in captured[1] and "fork_from" not in captured[1]
    bridge.close()
    jobs.close()
    steering.close()
