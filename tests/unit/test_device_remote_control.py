"""Background phone use: bounded polling records, resource toggles and approvals."""

from typing import Any

import pytest

from gofer.core.approvals import ApprovalRequest, ApprovalStore
from gofer.devices.workspace import resource_options
from tests.unit.test_device_application import application as application
from tests.unit.test_device_application import event
from tests.unit.test_device_parity import parity


def request(kind: str, sequence: int, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    return event(kind, sequence, thread_id=None, payload=payload or {})


def test_polling_requests_never_exhaust_the_lifetime_inbox(application, monkeypatch):
    from gofer.devices import application as module

    app, peer = application
    monkeypatch.setattr(module, "RECENT_READS", 5)
    first = request("catalog.request", 0)
    app.handle(peer, first)
    for sequence in range(1, 20):
        app.handle(peer, request("catalog.request", sequence))
    db = app.registry.db
    assert db.execute("SELECT COUNT(*) FROM device_inbox WHERE peer=?", (peer,)).fetchone()[0] == 0
    assert (
        db.execute("SELECT COUNT(*) FROM device_inbox_reads WHERE peer=?", (peer,)).fetchone()[0]
        == 5
    )
    # A recent duplicate is still recognized, and a reused sequence still conflicts.
    duplicate = request("catalog.request", 20)
    app.handle(peer, duplicate)
    replies = "SELECT COUNT(*) FROM device_outbox WHERE peer=?"
    before = db.execute(replies, (peer,)).fetchone()[0]
    app.handle(peer, duplicate)
    assert db.execute(replies, (peer,)).fetchone()[0] == before
    reused = request("catalog.request", 20)
    [refusal] = app.handle(peer, reused)
    assert refusal["type"] == "error" and refusal["request_id"] == reused["request_id"]
    assert refusal["payload"]["code"] == "conflict"


def test_resources_change_only_on_explicit_phone_choice(application, tmp_path):
    app, peer = application
    context, meta, shared, _ = parity(app, peer, tmp_path)
    thread = shared["thread_id"]
    options = {o["name"]: o for o in resource_options(context)}
    assert options["Commands"]["enabled"] and not options["Browser"]["enabled"]
    enabled = sorted(o["id"] for o in options.values() if o["enabled"])
    history = app.handle(
        peer,
        event(
            "thread.history.request",
            1,
            thread_id=thread,
            payload={"before": None, "include_presentation": True},
        ),
    )[-1]["payload"]
    assert sorted(history["resource_ids"]) == enabled
    base = {"project_id": context["project_id"], "provider": "codex", "model": "model-a"}
    # An older phone resends a stale list without the flag; nothing changes.
    stale = app.handle(
        peer,
        event(
            "thread.context.update",
            2,
            thread_id=thread,
            payload={**base, "expected_revision": 1, "resource_ids": []},
        ),
    )[-1]
    assert stale["type"] == "thread.snapshot"
    assert sorted(stale["payload"]["resource_ids"]) == enabled
    assert "resources" not in app.workspace.export(peer, thread)["metadata"] or (
        app.workspace.export(peer, thread)["metadata"]["resources"] == meta["resources"]
    )
    chosen = [options["Commands"]["id"], options["Browser"]["id"]]
    changed = app.handle(
        peer,
        event(
            "thread.context.update",
            3,
            thread_id=thread,
            payload={**base, "expected_revision": 2, "resource_ids": chosen, "set_resources": True},
        ),
    )[-1]
    assert changed["type"] == "thread.snapshot"
    assert sorted(changed["payload"]["resource_ids"]) == sorted(chosen)
    resources = app.workspace.export(peer, thread)["metadata"]["resources"]
    assert resources["shell"] and resources["browser"]
    assert not resources["web"] and not resources["agents"]
    unknown = app.handle(
        peer,
        event(
            "thread.context.update",
            4,
            thread_id=thread,
            payload={
                **base,
                "expected_revision": 3,
                "resource_ids": ["00000000-0000-4000-8000-000000000999"],
                "set_resources": True,
            },
        ),
    )[-1]
    assert unknown["type"] == "error"


def test_provider_catalog_does_not_need_the_desktop_window(application):
    app, peer = application
    calls = []

    def providers() -> list[dict[str, Any]]:
        calls.append(1)
        return [{"id": "codex", "models": ["model-a"]}]

    app.workspace.provider_source = providers
    worker = app.workspace.refresh_providers()
    assert worker is not None
    worker.join(5)
    assert app.workspace.catalog(peer)["providers"] == [{"id": "codex", "models": ["model-a"]}]
    assert app.workspace.refresh_providers() is None
    assert len(calls) == 1


def test_provider_catalog_failure_never_breaks_a_device_session(application):
    app, peer = application

    def failing() -> list[dict[str, Any]]:
        raise RuntimeError("cannot run inside the device event loop")

    app.workspace.provider_source = failing
    app.workspace.providers = []
    worker = app.workspace.refresh_providers()
    assert worker is not None
    worker.join(5)
    reply = app.handle(peer, request("catalog.request", 0))[-1]
    assert reply["type"] == "catalog.snapshot" and reply["payload"]["providers"] == []


def test_approvals_need_desktop_opt_in(application, tmp_path):
    app, peer = application
    remote = app.remote
    remote.data_dir = tmp_path / "data"
    decided: list[tuple[Any, ...]] = []
    remote.decide_workflow = lambda *args, **kwargs: decided.append((args, kwargs))
    ApprovalStore(remote.data_dir).create_or_update(
        ApprovalRequest(workflow_id="deploy", run_id="run1", node_id="gate", message="Ship it?")
    )
    sequence = iter(range(10, 100))

    def send(kind: str, payload: dict[str, Any]) -> dict[str, Any]:
        response: dict[str, Any] = app.handle(peer, request(kind, next(sequence), payload))[-1]
        return response

    locked = send("approval.request", {})
    assert locked["payload"] == {"remote_allowed": False, "approvals": []}
    refused = send(
        "approval.resolve",
        {
            "approval_id": "00000000-0000-4000-8000-000000000007",
            "action_digest": "0" * 64,
            "decision": "approve",
        },
    )
    assert refused["type"] == "error" and refused["payload"]["code"] == "unauthorized"

    remote.enable(peer, True)
    snapshot = send("approval.request", {})["payload"]
    assert snapshot["remote_allowed"]
    [workflow] = snapshot["approvals"]
    assert workflow["source"] == "workflow" and workflow["summary"] == "Ship it?"
    stale = send(
        "approval.resolve",
        {"approval_id": workflow["approval_id"], "action_digest": "0" * 64, "decision": "approve"},
    )
    assert stale["type"] == "error" and decided == []
    send(
        "approval.resolve",
        {
            "approval_id": workflow["approval_id"],
            "action_digest": workflow["action_digest"],
            "decision": "approve",
        },
    )
    assert decided[0][0][:4] == ("deploy", "run1", "gate", "approved")
    assert decided[0][1]["decided_by"] == "phone"


@pytest.mark.parametrize(
    ("kind", "payload"),
    [
        ("swarm.request", {"swarm_id": None}),
        ("swarm.control", {"swarm_id": "00000000-0000-4000-8000-000000000006", "action": "pause"}),
        ("swarm.message", {"swarm_id": "00000000-0000-4000-8000-000000000006", "body": "Hi"}),
    ],
)
def test_an_older_phones_swarm_requests_are_answered_unsupported(application, kind, payload):
    # Swarms were removed. A phone on an older release can still ask for them; it gets
    # the answer every desktop gives a request it doesn't know, and the session goes on.
    app, peer = application
    app.remote.enable(peer, True)
    [reply] = app.handle(peer, request(kind, 10, payload))
    assert reply["type"] == "error" and reply["payload"]["code"] == "unsupported"
    assert app.handle(peer, request("approval.request", 11))[-1]["type"] == "approval.snapshot"


def test_phone_sees_approval_options_only_when_it_asks(application, tmp_path):
    app, peer = application
    remote = app.remote
    remote.data_dir = tmp_path / "data"
    decided: list[tuple[Any, ...]] = []
    remote.decide_workflow = lambda *args, **kwargs: decided.append((args, kwargs))
    store = ApprovalStore(remote.data_dir)
    store.create_or_update(
        ApprovalRequest(workflow_id="deploy", run_id="run1", node_id="plain", message="Ship it?")
    )
    store.create_or_update(
        ApprovalRequest(
            workflow_id="deploy",
            run_id="run1",
            node_id="channel",
            message="Which channel?",
            options=["Stable", "Beta", "Cancel"],
            reject_options=["Cancel"],
            reply_mode="optional",
        )
    )
    store.create_or_update(
        ApprovalRequest(
            workflow_id="deploy",
            run_id="run1",
            node_id="why",
            message="Why ship today?",
            reply_mode="required",
        )
    )
    remote.enable(peer, True)
    sequence = iter(range(10, 100))

    def send(kind: str, payload: dict[str, Any]) -> dict[str, Any]:
        response: dict[str, Any] = app.handle(peer, request(kind, next(sequence), payload))[-1]
        return response

    # An older phone rejects unknown fields: it gets plain items only, without the gates
    # it couldn't answer, and the snapshot still matches the strict schema.
    old = send("approval.request", {})["payload"]["approvals"]
    assert [item["summary"] for item in old] == ["Ship it?"]
    assert "options" not in old[0] and "reply" not in old[0]

    new = {
        item["summary"]: item
        for item in send("approval.request", {"include_choices": True})["payload"]["approvals"]
    }
    assert set(new) == {"Ship it?", "Which channel?", "Why ship today?"}
    channel = new["Which channel?"]
    assert channel["options"] == ["Stable", "Beta", "Cancel"]
    assert channel["reply"] == "optional"
    assert new["Why ship today?"]["reply"] == "required"
    assert "options" not in new["Ship it?"] and "reply" not in new["Ship it?"]
    # Plain gates keep the digest an older phone was given.
    assert new["Ship it?"]["action_digest"] == old[0]["action_digest"]

    unanswered = send(
        "approval.resolve",
        {
            "approval_id": channel["approval_id"],
            "action_digest": channel["action_digest"],
            "decision": "approve",
        },
    )
    assert unanswered["type"] == "error" and decided == []
    after = send(
        "approval.resolve",
        {
            "approval_id": channel["approval_id"],
            "action_digest": channel["action_digest"],
            "decision": "approve",
            "choice": "Beta",
            "instruction": "Internal testers only",
        },
    )
    # The snapshot after an answer keeps this phone's choice of fields.
    assert any("options" in item for item in after["payload"]["approvals"])
    args, kwargs = decided[0]
    assert args[:3] == ("deploy", "run1", "channel")
    assert kwargs["choice"] == "Beta"
    assert kwargs["reply"] == "Internal testers only" and kwargs["notes"] == ""

    plain = new["Ship it?"]
    send(
        "approval.resolve",
        {
            "approval_id": plain["approval_id"],
            "action_digest": plain["action_digest"],
            "decision": "approve",
            "instruction": "Looks good",
        },
    )
    assert decided[1][1]["notes"] == "Looks good" and decided[1][1]["reply"] == ""


def test_phone_sees_what_each_answer_runs_next_only_when_it_asks(application, tmp_path):
    app, peer = application
    remote = app.remote
    remote.data_dir = tmp_path / "data"
    store = ApprovalStore(remote.data_dir)
    next_steps: list[dict[str, Any]] = [
        {"answer": "approve", "runs": ["publish"], "mayRun": ["notify"]},
        {"answer": "reject", "runs": [], "mayRun": []},
        {"answer": "timeout", "runs": ["record"], "mayRun": []},
    ]
    store.create_or_update(
        ApprovalRequest(
            workflow_id="deploy",
            run_id="run1",
            node_id="plain",
            message="Ship it?",
            next_steps=next_steps,
        )
    )
    remote.enable(peer, True)

    # An older phone rejects unknown fields, so it never gets the list.
    [old] = app.handle(peer, request("approval.request", 10, {}))[-1]["payload"]["approvals"]
    assert "next" not in old
    [mid] = app.handle(peer, request("approval.request", 11, {"include_choices": True}))[-1][
        "payload"
    ]["approvals"]
    assert "next" not in mid

    reply = app.handle(
        peer, request("approval.request", 12, {"include_choices": True, "include_next": True})
    )[-1]
    [item] = reply["payload"]["approvals"]
    assert item["next"] == [
        {"answer": "approve", "runs": ["publish"], "may_run": ["notify"]},
        {"answer": "reject", "runs": [], "may_run": []},
        {"answer": "timeout", "runs": ["record"], "may_run": []},
    ]
    # The list doesn't change what the phone must confirm.
    assert item["action_digest"] == old["action_digest"]
