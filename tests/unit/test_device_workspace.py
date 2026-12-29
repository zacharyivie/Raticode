"""Shared renderer history, phone context revisions, pagination and revocation."""

from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from gofer.devices.application import DeviceApplication
from gofer.devices.registry import PairingError
from gofer.devices.workspace import wire_id
from tests.unit.test_device_application import application as application
from tests.unit.test_device_application import event
from tests.unit.test_device_pairing import registry as registry


def share(
    app: DeviceApplication, peer: str, tmp_path: Path, native: str = "desktop-thread"
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    app.workspace.enable(peer, True)
    context = {
        "title": "Shared project",
        "project_id": str(uuid4()),
        "resource_ids": [],
        "provider": "codex",
        "model": "model-a",
        "permission_mode": "read-only",
        "provider_permissions": {"codex": "read-only", "claude_code": "plan"},
        "project_path": str(tmp_path),
    }
    meta = {
        "id": native,
        "title": context["title"],
        "provider": "codex",
        "model": "model-a",
        "projectRoot": str(tmp_path),
    }
    result = app.workspace.exchange(
        peer,
        meta,
        [{"id": "old-message", "role": "user", "body": "Existing desktop history"}],
        context,
        None,
    )
    return context, meta, result


def test_disabled_sharing_and_revocation_survive_renderer_refresh(application, tmp_path):
    app, peer = application
    app.workspace.enable(peer, False)
    with pytest.raises(PairingError, match="sharing_disabled"):
        app.workspace.exchange(peer, {"id": "native"}, [], {}, None)
    context, meta, shared = share(app, peer, tmp_path)
    thread = shared["thread_id"]
    assert thread == wire_id(meta["id"])
    assert app.authorized(peer, thread)
    app.revoke_grant(peer, thread)
    assert app.workspace.exchange(peer, meta, [], context, shared["revision"]) == {"revoked": True}
    assert not app.authorized(peer, thread)


def test_one_oversized_thread_is_named_apart_from_a_full_phone(application, tmp_path, monkeypatch):
    """The desktop pauses sharing with a full phone, but only skips a thread that is too long."""
    app, peer = application
    app.workspace.enable(peer, True)
    meta = {"id": "long", "title": "Long", "projectRoot": str(tmp_path)}
    many = [{"id": f"m{i}", "role": "user", "body": "x"} for i in range(10001)]
    with pytest.raises(PairingError, match="^workspace_thread_too_large$"):
        app.workspace.exchange(peer, meta, many, {}, None)
    real = app.workspace.app._encode
    monkeypatch.setattr(
        app.workspace.app, "_encode", lambda *args: real(*args) + b"\0" * (64 * 1024 * 1024)
    )
    with pytest.raises(PairingError, match="^workspace_history_quota$"):
        app.workspace.exchange(peer, {**meta, "id": "small"}, [], {}, None)


def test_a_full_phone_makes_room_with_its_oldest_unpinned_threads(application, tmp_path):
    """New threads reach a full phone; archived threads leave first, then the oldest."""
    from gofer.devices.workspace import HISTORY_SHARE

    app, peer = application
    context, _, _ = share(app, peer, tmp_path, "template")
    # Each thread holds about 8 MB, so eight fill the phone's 64 MB and a ninth doesn't fit.
    body = "x" * 8_300_000

    def send(
        native: str, updated: str, group: str = "active", running: frozenset[str] = frozenset()
    ) -> dict[str, Any]:
        meta = {
            "id": native,
            "title": native,
            "projectRoot": str(tmp_path),
            "updatedAt": updated,
            "pinned": group == "pinned",
            "archived": group == "archived",
            "mobileGroup": group,
        }
        message = [{"id": f"{native}-1", "role": "user", "body": body}]
        result: dict[str, Any] = app.workspace.exchange(peer, meta, message, context, None, running)
        return result

    def stored(native: str) -> bool:
        return app.workspace.value(peer, wire_id(native)) is not None

    # A thread started on the phone, made to look like the oldest archived one.
    created = app.handle(
        peer,
        event(
            "thread.create",
            thread_id=None,
            payload={
                "title": "Phone thread",
                "template_thread_id": wire_id("template"),
                **{k: context[k] for k in ("project_id", "resource_ids", "provider", "model")},
            },
        ),
    )[0]
    phone_thread = created["thread_id"]
    with app.registry.transaction():
        value = app.workspace.value(peer, phone_thread)
        value["metadata"].update(updatedAt="2025-01-01", archived=True, mobileGroup="archived")
        app.workspace.put(peer, phone_thread, value)
    send("pinned", "2025-01-01", "pinned")
    send("archived-older", "2026-06-01", "archived")
    send("archived-newer", "2026-09-01", "archived")
    send("active-oldest", "2026-01-01")
    for index in range(4):
        send(f"active-{index}", f"2026-10-0{index + 1}")
    used = app.registry.db.execute(
        "SELECT SUM(LENGTH(value)) FROM device_workspace_threads WHERE peer=?", (peer,)
    ).fetchone()[0]
    assert HISTORY_SHARE == 64 * 1024 * 1024
    assert used + len(body) > HISTORY_SHARE, "The phone's 64 MB is full"

    result = send("new", "2026-11-30")
    assert result["thread_id"] == wire_id("new") and stored("new")
    # The least recently updated archived thread went, though an active thread is older.
    assert result["removed_threads"] == ["archived-older"]
    assert not stored("archived-older") and not app.authorized(peer, wire_id("archived-older"))
    assert stored("active-oldest") and stored("archived-newer")
    # Pinned threads and threads started on the phone always stay.
    assert stored("pinned") and app.workspace.value(peer, phone_thread) is not None
    assert app.authorized(peer, phone_thread)

    # A thread with a turn running stays too, so the oldest active threads go next: the
    # template, never updated, then the oldest one. The phone's thread made from it stays.
    result = send("newer", "2026-11-30T12:00", running=frozenset({"archived-newer"}))
    assert result["removed_threads"] == ["template", "active-oldest"]
    assert stored("archived-newer")
    assert app.authorized(peer, phone_thread)

    # Unchanged, a thread taken out can't push newer threads out, so it waits.
    with pytest.raises(PairingError, match="^workspace_history_quota$"):
        send("archived-older", "2026-06-01", "archived")
    # Updated and newer again, it comes back: it was never denied.
    back = send("archived-older", "2026-12-01")
    assert "revoked" not in back
    assert back["thread_id"] == wire_id("archived-older") and stored("archived-older")
    assert app.authorized(peer, wire_id("archived-older"))
    assert back["removed_threads"] == ["archived-newer"]
    assert len(app.workspace.messages(peer, wire_id("archived-older"))[0]["body"]) == len(body)


def test_phone_changes_model_without_changing_project_history_or_native_id(application, tmp_path):
    app, peer = application
    context, meta, shared = share(app, peer, tmp_path)
    app.workspace.providers = [{"id": "codex", "models": ["model-a", "model-b"]}]
    payload = {
        "expected_revision": shared["revision"],
        "project_id": context["project_id"],
        "resource_ids": [],
        "provider": "codex",
        "model": "model-b",
    }
    changed = app.handle(
        peer, event("thread.context.update", thread_id=shared["thread_id"], payload=payload)
    )[0]
    assert changed["type"] == "thread.snapshot"
    assert changed["payload"]["revision"] == 2
    exported = app.workspace.export(peer, shared["thread_id"])
    assert exported["metadata"]["id"] == meta["id"]
    assert exported["metadata"]["model"] == "model-b"
    assert exported["messages"][0]["body"] == "Existing desktop history"
    stale = app.workspace.exchange(peer, meta, [], context, 1)
    assert stale["revision"] == 2
    rejected = app.handle(
        peer,
        event("thread.context.update", sequence=1, thread_id=shared["thread_id"], payload=payload),
    )[0]
    assert rejected["payload"]["code"] == "conflict"


def test_shared_history_reaches_dispatch_and_reply_is_mirrored_once(application, tmp_path):
    app, peer = application
    _, _, shared = share(app, peer, tmp_path)
    request = event(
        thread_id=shared["thread_id"], payload={"text": "Continue", "attachment_ids": []}
    )
    app.handle(peer, request)
    claim = app.claim()
    assert claim["context"]["desktop_thread_id"] == "desktop-thread"
    assert [m["content"] for m in claim["messages"]] == ["Existing desktop history", "Continue"]
    app.complete(peer, request["request_id"], "Reply from Rem")
    assert [m["body"] for m in app.workspace.export(peer, shared["thread_id"])["messages"]] == [
        "Existing desktop history",
        "Continue",
        "Reply from Rem",
    ]
    page = app.handle(
        peer,
        event(
            "thread.history.request",
            sequence=1,
            thread_id=shared["thread_id"],
            payload={"before": None, "limit": 2},
        ),
    )[0]
    assert page["payload"]["has_more"]
    assert [m["text"] for m in page["payload"]["messages"]] == ["Continue", "Reply from Rem"]
    reply = next(e for e in app.pending(peer) if e["type"] == "chat.message")
    assert reply["payload"]["message_id"] == page["payload"]["messages"][-1]["id"]


def test_phone_creation_is_exported_to_desktop(application, tmp_path):
    app, peer = application
    context, meta, shared = share(app, peer, tmp_path)
    created = app.handle(
        peer,
        event(
            "thread.create",
            thread_id=None,
            payload={
                "title": "Phone thread",
                "template_thread_id": shared["thread_id"],
                **{k: context[k] for k in ("project_id", "resource_ids", "provider", "model")},
            },
        ),
    )[0]
    assert created["type"] == "thread.snapshot"
    result = app.workspace.export(peer, created["thread_id"])
    assert result["metadata"]["id"] != meta["id"]
    assert result["metadata"]["title"] == "Phone thread"
    assert result["metadata"]["projectRoot"] == str(tmp_path)


def test_thread_pagination_covers_more_than_one_hundred(application):
    app, peer = application
    for n in range(105):
        app.authorize(
            peer, str(uuid4()), {"title": str(n), "provider": "codex", "model": "model-a"}
        )
    seen: list[str] = []
    offset = 0
    for sequence in range(3):
        result = app.handle(
            peer,
            event(
                "sync.request",
                sequence=sequence,
                thread_id=None,
                payload={
                    "after_sequence": None,
                    "limit": 100,
                    "include_connection": True,
                    "threads_offset": offset,
                },
            ),
        )[-1]["payload"]
        seen.extend(t["thread_id"] for t in result["threads"])
        offset = result["next_threads_offset"]
    assert offset is None
    assert len(set(seen)) == 105


def test_queued_future_message_is_not_dispatched_as_part_of_current_turn(application, tmp_path):
    app, peer = application
    _, _, shared = share(app, peer, tmp_path)
    first = event(thread_id=shared["thread_id"], payload={"text": "First", "attachment_ids": []})
    second = event(
        sequence=1, thread_id=shared["thread_id"], payload={"text": "Second", "attachment_ids": []}
    )
    app.handle(peer, first)
    app.handle(peer, second)
    assert [m["content"] for m in app.claim()["messages"]] == ["Existing desktop history", "First"]


def test_desktop_history_edits_and_deletions_are_not_resurrected(application, tmp_path):
    app, peer = application
    context, meta, shared = share(app, peer, tmp_path)
    request = event(thread_id=shared["thread_id"])
    app.handle(peer, request)
    app.claim()
    app.complete(peer, request["request_id"], "Phone reply")
    complete = app.workspace.export(peer, shared["thread_id"])
    edited = [{"id": request["request_id"], "role": "user", "body": "Edited on desktop"}]
    result = app.workspace.exchange(peer, meta, edited, context, complete["revision"])
    assert result["messages"] == [{**edited[0], "origin": "phone"}]
    assert app.workspace.export(peer, shared["thread_id"])["messages"] == [
        {**edited[0], "origin": "phone"}
    ]


def test_desktop_deletion_revokes_and_removes_the_mirror(application, tmp_path):
    app, peer = application
    _, _, shared = share(app, peer, tmp_path)
    app.workspace.remove(peer, shared["thread_id"])
    assert not app.authorized(peer, shared["thread_id"])
    assert app.workspace.value(peer, shared["thread_id"]) is None


def test_attachment_metadata_survives_transfer_removal_and_renderer_round_trip(
    application, tmp_path
):
    import base64
    import hashlib

    app, peer = application
    context, meta, shared = share(app, peer, tmp_path)
    thread = shared["thread_id"]
    identifier = str(uuid4())
    data = b"# Attached on phone\n"
    app.files.offer(
        peer,
        thread,
        {
            "file_id": identifier,
            "name": "README.md",
            "mime": "text/markdown",
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "expires_at": int(app.registry.clock()) + 3600,
        },
    )
    app.files.receive(
        peer,
        thread,
        {
            "file_id": identifier,
            "offset": 0,
            "eof": True,
            "data": base64.urlsafe_b64encode(data).rstrip(b"=").decode(),
        },
    )
    request = event(thread_id=thread, payload={"text": "", "attachment_ids": [identifier]})
    app.handle(peer, request)
    expected = [
        {
            "id": identifier,
            "name": "README.md",
            "size": len(data),
            "mime": "text/markdown",
            "type": "text/markdown",
        }
    ]
    app.files.cancel(peer, thread, identifier)
    exported = app.workspace.export(peer, thread)
    user = next(m for m in exported["messages"] if m["id"] == request["request_id"])
    assert user["attachments"] == expected
    assert user["origin"] == "phone"
    app.workspace.exchange(peer, meta, exported["messages"], context, exported["revision"])
    rich = app.handle(
        peer,
        event(
            "thread.history.request",
            sequence=1,
            thread_id=thread,
            payload={"before": None, "include_presentation": True},
        ),
    )[0]["payload"]
    # Phones get only the fields their protocol allows.
    assert next(m for m in rich["messages"] if m["id"] == request["request_id"])["attachments"] == [
        {key: value for key, value in expected[0].items() if key != "type"}
    ]
    assert "README.md" not in str(
        app.registry.db.execute("SELECT value FROM device_message_attachments").fetchone()[0]
    )


def test_saved_phone_attachment_reaches_desktop_and_later_turns(application, tmp_path):
    import base64
    import hashlib

    app, peer = application
    context, meta, shared = share(app, peer, tmp_path)
    thread = shared["thread_id"]
    identifier = str(uuid4())
    data = b"png bytes"
    app.files.offer(
        peer,
        thread,
        {
            "file_id": identifier,
            "name": "photo.png",
            "mime": "image/png",
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "expires_at": int(app.registry.clock()) + 3600,
        },
    )
    app.files.receive(
        peer,
        thread,
        {
            "file_id": identifier,
            "offset": 0,
            "eof": True,
            "data": base64.urlsafe_b64encode(data).rstrip(b"=").decode(),
        },
    )
    request = event(thread_id=thread, payload={"text": "see photo", "attachment_ids": [identifier]})
    app.handle(peer, request)
    storage = f"{'a' * 32}-photo.png"
    saved = {
        "id": identifier,
        "name": "photo.png",
        "size": len(data),
        "mime": "image/png",
        "type": "image/png",
        "storageName": storage,
    }
    app.record_attachments(peer, request["request_id"], [saved])
    # The phone's own copy expires; the desktop keeps the saved file's name.
    app.files.cancel(peer, thread, identifier)
    exported = app.workspace.export(peer, thread)
    user = next(m for m in exported["messages"] if m["id"] == request["request_id"])
    assert user["attachments"] == [saved]
    # The desktop publishes the thread back without losing the file name.
    app.workspace.exchange(peer, meta, exported["messages"], context, exported["revision"])
    again = app.workspace.export(peer, thread)
    assert next(m for m in again["messages"] if m["id"] == request["request_id"])[
        "attachments"
    ] == [saved]
    # Once that turn has run, the next turn's history carries the saved file.
    with app.registry.transaction():
        app.registry.db.execute(
            "UPDATE device_work SET state='completed' WHERE request=?", (request["request_id"],)
        )
    history = app.history(peer, thread)
    assert next(m for m in history if m["content"] == "see photo")["attachments"] == [saved]


@pytest.mark.parametrize("role", ["controller", "desktop"])
def test_new_phone_sync_default_waits_for_ack_and_survives_restart(tmp_path, role):
    from gofer.devices.registry import DeviceRegistry
    from gofer.devices.storage import Identity
    from tests.helpers.stand_ins import MemorySecrets

    store = MemorySecrets()
    registry = DeviceRegistry(tmp_path, store, initialize=True)
    identity = Identity.create()
    peer, pin = identity.device_id, identity.pin
    app = DeviceApplication(registry)
    registry.propose(peer, pin, role, registry.clock() + 300)
    assert app.workspace.enabled() == []
    with pytest.raises(PairingError, match="identity_changed"):
        registry.confirm(peer, "0" * 64)
    assert registry.db.execute("SELECT COUNT(*) FROM device_workspace_peers").fetchone()[0] == 0
    registry.confirm(peer, pin.hex())
    assert app.workspace.enabled() == []
    registry.close()
    registry = DeviceRegistry(tmp_path, store)
    app = DeviceApplication(registry)
    ack = {"type": "session.ready_ack", "device_id": peer, "trust_revision": 1}
    registry.acknowledge(peer, pin, role, ack)
    assert app.workspace.enabled() == ([peer] if role == "controller" else [])
    if role == "controller":
        app.workspace.enable(peer, False)
        registry.close()
        registry = DeviceRegistry(tmp_path, store)
        app = DeviceApplication(registry)
        registry.acknowledge(peer, pin, role, ack)
        assert app.workspace.enabled() == []
        app.workspace.enable(peer, True)
        registry.revoke(peer)
        assert app.workspace.enabled() == []
        app.remove_peer(peer, revoked_only=True)
        registry.propose(peer, pin, role, registry.clock() + 300)
        registry.confirm(peer, pin.hex())
        registry.acknowledge(peer, pin, role, ack)
        assert app.workspace.enabled() == [peer]
    registry.close()


def test_confirmation_rolls_back_sync_default_with_trust(registry):
    from gofer.devices.storage import Identity

    identity = Identity.create()
    peer = identity.device_id
    registry.propose(peer, identity.pin, "controller", registry.clock() + 300)
    registry.db.execute("""CREATE TRIGGER fail_sync BEFORE INSERT ON device_workspace_peers
        BEGIN SELECT RAISE(ABORT, 'simulated storage failure'); END""")
    import sqlite3

    with pytest.raises(sqlite3.IntegrityError):
        registry.confirm(peer, identity.pin.hex())
    assert registry.list()[0]["state"] == "pending"
    assert registry.trusted_pins() == frozenset()


def test_phone_organization_is_revisioned_and_preserves_context(application, tmp_path):
    app, peer = application
    context, meta, shared = share(app, peer, tmp_path)
    thread = shared["thread_id"]
    for sequence, (action, group) in enumerate(
        [("pin", "pinned"), ("unpin", "active"), ("archive", "archived"), ("restore", "active")]
    ):
        changed = app.handle(
            peer,
            event(
                "thread.manage",
                sequence=sequence,
                thread_id=thread,
                payload={"action": action, "expected_revision": sequence + 1},
            ),
        )[0]
        assert changed["payload"]["group"] == group
        assert changed["payload"]["revision"] == sequence + 2
        remote = app.workspace.export(peer, thread)
        assert remote["organization_modified"]
        assert remote["metadata"]["id"] == meta["id"]
        assert remote["metadata"]["projectRoot"] == meta["projectRoot"]
        assert remote["messages"][0]["body"] == "Existing desktop history"
    stale = app.handle(
        peer,
        event(
            "thread.manage",
            sequence=4,
            thread_id=thread,
            payload={"action": "delete", "expected_revision": 1},
        ),
    )[0]
    assert stale["payload"]["code"] == "conflict"
    assert not app.workspace.export(peer, thread)["delete_requested"]
    assert app.workspace.exchange(peer, meta, [], context, 1)["revision"] == 5


def test_phone_read_state_reaches_the_desktop_and_archiving_marks_read(application, tmp_path):
    app, peer = application
    context, meta, shared = share(app, peer, tmp_path)
    thread = shared["thread_id"]
    # The desktop says this thread finished while the user was away.
    app.workspace.exchange(peer, {**meta, "unread": True, "pinned": True}, [], context, 1)

    def manage(sequence: int, action: str, revision: int) -> dict[str, Any]:
        reply: dict[str, Any] = app.handle(
            peer,
            event(
                "thread.manage",
                sequence=sequence,
                thread_id=thread,
                payload={"action": action, "expected_revision": revision},
            ),
        )[0]
        return reply

    read = manage(0, "read", 2)
    assert read["type"] == "thread.snapshot"
    assert read["payload"]["group"] == "pinned", "Reading leaves the thread where it is"
    assert read["payload"]["revision"] == 2, "Read state doesn't change the thread's revision"
    remote = app.workspace.export(peer, thread)
    assert remote["organization_modified"]
    assert remote["metadata"]["unread"] is False and remote["metadata"]["readAt"]
    assert remote["metadata"]["pinned"] is True
    assert app.workspace.details(peer, thread, context, activity=True)["unread"] is False
    # A read change made from an older view of the thread still applies.
    assert manage(1, "unread", 1)["payload"]["group"] == "pinned"
    assert app.workspace.export(peer, thread)["metadata"]["unread"] is True
    archived = manage(2, "archive", 2)
    assert archived["payload"]["group"] == "archived"
    remote = app.workspace.export(peer, thread)["metadata"]
    assert (remote["archived"], remote["unread"]) == (True, False), "Archiving marks it read"
    assert remote["readAt"]
    # Restoring keeps the read state the phone set.
    assert archived["payload"]["revision"] == 3
    manage(3, "restore", 3)
    remote = app.workspace.export(peer, thread)["metadata"]
    assert (remote["archived"], remote["unread"]) == (False, False)


def test_phone_delete_permanently_asks_the_desktop_to_purge_the_archive(application, tmp_path):
    app, peer = application
    context, meta, shared = share(app, peer, tmp_path)
    thread = shared["thread_id"]
    assert not app.workspace.export(peer, thread)["purge_requested"]
    request = event(
        "thread.manage",
        thread_id=thread,
        payload={"action": "delete_permanently", "expected_revision": 1},
    )
    response = app.handle(peer, request)[0]
    assert response["payload"]["delete_pending"]
    exported = app.workspace.export(peer, thread)
    assert exported["delete_requested"] and exported["purge_requested"]
    assert app.workspace.exchange(peer, meta, [], context, 2)["purge_requested"]


def test_phone_plain_delete_keeps_the_archive_copy(application, tmp_path):
    app, peer = application
    _context, _meta, shared = share(app, peer, tmp_path)
    thread = shared["thread_id"]
    request = event(
        "thread.manage", thread_id=thread, payload={"action": "delete", "expected_revision": 1}
    )
    app.handle(peer, request)
    exported = app.workspace.export(peer, thread)
    assert exported["delete_requested"] and not exported["purge_requested"]


def test_phone_delete_waits_for_renderer_and_blocks_new_work(application, tmp_path):
    app, peer = application
    context, meta, shared = share(app, peer, tmp_path)
    thread = shared["thread_id"]
    request = event(
        "thread.manage", thread_id=thread, payload={"action": "delete", "expected_revision": 1}
    )
    response = app.handle(peer, request)[0]
    assert response["payload"]["delete_pending"]
    app.handle(peer, request)  # exact reconnect replay is harmless
    assert app.workspace.export(peer, thread)["revision"] == 2
    assert app.workspace.exchange(peer, meta, [], context, 2)["delete_requested"]
    assert app.workspace.export(peer, thread)["messages"]
    blocked = app.handle(peer, event(sequence=1, thread_id=thread))[0]
    assert blocked["type"] == "error"
    app.workspace.remove(peer, thread)  # local renderer acknowledged durable archive and deletion
    assert not app.authorized(peer, thread)
    assert app.workspace.exchange(peer, meta, [], context, 2) == {"revoked": True}


def test_ungranted_phone_cannot_organize_a_thread(application):
    app, peer = application
    result = app.handle(
        peer,
        event(
            "thread.manage",
            thread_id=str(uuid4()),
            payload={"action": "pin", "expected_revision": 1},
        ),
    )[0]
    assert result["payload"]["code"] == "unauthorized"


# Each phone settings change a scoped (non-parity) grant refuses: the payload's changes
# from the shared thread's own settings, and the detail the phone shows.
SCOPED_REFUSALS: dict[str, tuple[dict[str, Any], str]] = {
    "set_resources": (
        {"set_resources": True},
        "This conversation uses a scoped desktop grant.",
    ),
    "stale_resource_ids": (
        {"resource_ids": ["00000000-0000-4000-8000-000000000201"]},
        "Refresh this thread's resource selection on desktop.",
    ),
    "model_not_on_desktop": (
        {"model": "model-gone"},
        "This model is unavailable on desktop.",
    ),
    "provider_without_permission": (
        {"provider": "gemini", "model": "gemini-model"},
        "Allow this provider on desktop first.",
    ),
    "effort_not_offered": (
        {"effort": "high"},
        "This effort is unavailable for the selected model.",
    ),
    "permission_mode_change": (
        {"permission_mode": "workspace-write"},
        "This conversation uses a scoped desktop grant.",
    ),
    "project_change": (
        {"project_id": "00000000-0000-4000-8000-000000000301"},
        "This project is no longer open on desktop. Refresh and choose again.",
    ),
    "account_not_on_desktop": (
        {"account": "work"},
        "This account is no longer on desktop. Refresh and choose again.",
    ),
}


@pytest.mark.parametrize("case", SCOPED_REFUSALS)
def test_phone_thread_settings_refusals_name_their_reason(application, tmp_path, case):
    """A refused thread.context.update leaves the grant and the phone's copy as they were."""
    app, peer = application
    context, _, shared = share(app, peer, tmp_path)
    app.workspace.providers = [
        {"id": "codex", "models": ["model-a"], "efforts": {"model-a": ["low"]}},
        {"id": "gemini", "models": ["gemini-model"]},
    ]
    # No accounts are saved in this data folder, so any named account is gone.
    app.remote.data_dir = tmp_path
    changes, detail = SCOPED_REFUSALS[case]
    payload = {
        "expected_revision": shared["revision"],
        "project_id": context["project_id"],
        "resource_ids": [],
        "provider": "codex",
        "model": "model-a",
        **changes,
    }
    thread = shared["thread_id"]
    before = app.registry.db.execute(
        "SELECT context FROM device_grants WHERE peer=? AND thread=?", (peer, thread)
    ).fetchone()[0]

    result = app.handle(peer, event("thread.context.update", thread_id=thread, payload=payload))[0]

    assert result["type"] == "error"
    assert result["payload"]["code"] == "invalid_request"
    assert result["payload"]["detail"] == detail
    after = app.registry.db.execute(
        "SELECT context FROM device_grants WHERE peer=? AND thread=?", (peer, thread)
    ).fetchone()[0]
    assert after == before
    assert app.workspace.value(peer, thread)["revision"] == shared["revision"]


def test_scoped_permission_change_on_desktop_revokes_the_phones_child_threads(
    application, tmp_path
):
    """A scoped thread's new permission mode ends its phone-made threads' grants, not its own."""
    app, peer = application
    context, meta, shared = share(app, peer, tmp_path)
    parent = shared["thread_id"]
    created = app.handle(
        peer,
        event(
            "thread.create",
            thread_id=None,
            payload={
                "title": "Phone thread",
                "template_thread_id": parent,
                **{k: context[k] for k in ("project_id", "resource_ids", "provider", "model")},
            },
        ),
    )[0]
    child = created["thread_id"]

    def grant(thread: str) -> dict[str, Any] | None:
        row = app.registry.db.execute(
            "SELECT context FROM device_grants WHERE peer=? AND thread=?", (peer, thread)
        ).fetchone()
        return None if row is None else app._decode(peer, row[0])

    made = grant(child)
    assert made is not None and made["parent_thread"] == parent
    # Exchanging the same settings again keeps both grants.
    unchanged = app.workspace.exchange(peer, meta, [], context, shared["revision"])
    assert grant(child) is not None
    changed = {**context, "permission_mode": "workspace-write"}
    app.workspace.exchange(peer, meta, [], changed, unchanged["revision"])

    assert grant(child) is None
    assert not app.authorized(peer, child)
    kept = grant(parent)
    assert kept is not None and kept["permission_mode"] == "workspace-write"
    assert app.authorized(peer, parent)


def test_scope_context_needs_a_desktop_parity_grant_and_an_open_project(application):
    app, _ = application
    with pytest.raises(ValueError, match="^desktop_scope_required$"):
        app.workspace.scope_context({"projects": [{"id": "p"}]}, None)
    with pytest.raises(ValueError, match="^open_project_required$"):
        app.workspace.scope_context({"desktop_parity": True, "projects": []}, None)


def test_selecting_a_project_on_a_revoked_thread_is_refused(application, tmp_path):
    app, peer = application
    _, _, shared = share(app, peer, tmp_path)
    thread = shared["thread_id"]
    app.revoke_grant(peer, thread)
    with pytest.raises(ValueError, match="^thread_revoked$"):
        app.workspace.select_project(peer, thread, str(tmp_path))


def test_new_phone_thread_uses_first_eight_words_once(application, tmp_path):
    app, peer = application
    context, _, shared = share(app, peer, tmp_path)
    created = app.handle(
        peer,
        event(
            "thread.create",
            thread_id=None,
            payload={
                "title": "New thread",
                "template_thread_id": shared["thread_id"],
                **{k: context[k] for k in ("project_id", "resource_ids", "provider", "model")},
            },
        ),
    )[0]
    thread = created["thread_id"]
    request = event(
        sequence=1,
        thread_id=thread,
        payload={
            "text": "  One two three four five six seven eight nine ten  ",
            "attachment_ids": [],
        },
    )
    app.handle(peer, request)
    app.handle(peer, request)
    remote = app.workspace.export(peer, thread)
    assert remote["metadata"]["title"] == "One two three four five six seven eight..."
    assert remote["title_modified"]
    assert remote["revision"] == 2
    app.handle(
        peer,
        event(
            sequence=2, thread_id=thread, payload={"text": "Second message", "attachment_ids": []}
        ),
    )
    assert app.workspace.export(peer, thread)["metadata"]["title"] == remote["metadata"]["title"]


class LockCheckedConnection:
    """The shared device connection, noting each statement run without the device lock."""

    def __init__(self, db: Any, lock: Any) -> None:
        self.db, self.lock = db, lock
        self.unlocked: list[str] = []

    def __getattr__(self, name: str) -> Any:
        attribute = getattr(self.db, name)
        if name not in {"execute", "executemany", "executescript"}:
            return attribute

        def checked(sql: str, *args: Any) -> Any:
            # _is_owned: the calling thread holds the RLock, not merely some thread.
            if not self.lock._is_owned():
                self.unlocked.append(" ".join(sql.split())[:80])
            return attribute(sql, *args)

        return checked


def test_every_workspace_method_holds_the_device_lock_on_the_connection(application, tmp_path):
    """No workspace call reads or writes the shared connection while another thread could."""
    import inspect

    from gofer.devices.workspace import DeviceWorkspace

    for name, member in vars(DeviceWorkspace).items():
        function = getattr(member, "__func__", member)
        if name != "__init__" and callable(function) and "self.db" in inspect.getsource(function):
            assert getattr(function, "_holds_device_lock", False), name

    app, peer = application
    context, meta, shared = share(app, peer, tmp_path)
    thread = shared["thread_id"]
    workspace = app.workspace
    checked = LockCheckedConnection(workspace.db, app.registry.lock)
    workspace.db = checked
    assert workspace.enabled() == [peer]
    value = workspace.value(peer, thread)
    assert value is not None
    assert workspace.put(peer, thread, value) == []
    assert workspace._make_room(peer, thread, value, 0, frozenset()) == []
    workspace.sync_token(peer, thread)
    workspace.local_turns(peer, thread)
    workspace.desktop_messages(peer, thread)
    workspace.messages(peer, thread, for_dispatch=True, through_request="missing")
    assert workspace.export(peer, thread)["thread_id"] == thread
    workspace.taken_out(peer)
    workspace.name_from_message(peer, thread, "A title")
    workspace.catalog(peer, fingerprints=True)
    workspace.handle(peer, event("catalog.request", thread_id=None, payload={}))
    assert workspace.search(peer, {"query": "Existing"})["results"]
    stored = workspace.app._decode(
        peer,
        app.registry.db.execute(
            "SELECT context FROM device_grants WHERE peer=? AND thread=?", (peer, thread)
        ).fetchone()[0],
    )
    assert workspace.busy(peer, thread, stored) is False
    workspace.snapshot(peer, thread, stored)
    with pytest.raises(ValueError, match="project_not_open"):
        workspace.select_project(peer, thread, str(tmp_path))
    workspace.exchange(peer, meta, [], context, workspace.export(peer, thread)["revision"])
    workspace.deny(peer, "other-thread")
    workspace.remove(peer, thread)
    workspace.enable(peer, False)
    assert checked.unlocked == []


def test_a_workspace_call_waits_out_another_threads_transaction(application, tmp_path):
    """A phone request can't read or write inside a transaction another thread rolls back."""
    import threading

    app, peer = application
    _, _, shared = share(app, peer, tmp_path)
    thread = shared["thread_id"]
    registry = app.registry
    held, finished = threading.Event(), threading.Event()
    seen: dict[str, Any] = {}

    def rolls_back() -> None:
        try:
            with registry.transaction():
                registry.db.execute("DELETE FROM device_workspace_peers")
                held.set()
                # Without the lock the other thread finishes in here, inside this transaction.
                seen["finished_inside"] = finished.wait(0.5)
                raise RuntimeError("roll back")
        except RuntimeError:
            pass

    def reads_and_denies() -> None:
        held.wait(5)
        seen["enabled"] = app.workspace.enabled()
        app.workspace.deny(peer, thread)
        finished.set()

    workers = [threading.Thread(target=rolls_back), threading.Thread(target=reads_and_denies)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(10)
    assert held.is_set() and finished.is_set()
    assert seen["finished_inside"] is False, "the call ran inside the other thread's transaction"
    assert seen["enabled"] == [peer], "the call saw a row the other thread never committed"
    assert registry.db.execute(
        "SELECT 1 FROM device_workspace_denied WHERE peer=? AND thread=?", (peer, thread)
    ).fetchone(), "the deny was rolled back with the other thread's transaction"


def test_unchanged_threads_are_not_decrypted_again_for_polls_and_syncs(
    application, tmp_path, monkeypatch
):
    """The window and the phone ask about every shared thread every 5 seconds."""
    app, peer = application
    shared = [share(app, peer, tmp_path, f"thread-{i}")[2] for i in range(60)]
    tokens = {t["thread_id"]: app.workspace.sync_token(peer, t["thread_id"]) for t in shared}
    whole: list[str] = []
    details: list[str] = []
    value, described = app.workspace.value, app.workspace.details

    def counted_value(peer: str, thread: str) -> Any:
        whole.append(thread)
        return value(peer, thread)

    def counted_details(peer: str, thread: str, *args: Any, **kwargs: Any) -> Any:
        details.append(thread)
        return described(peer, thread, *args, **kwargs)

    monkeypatch.setattr(app.workspace, "value", counted_value)
    monkeypatch.setattr(app.workspace, "details", counted_details)
    for thread, token in tokens.items():
        assert app.workspace.sync_token(peer, thread) == token

    def sync(sequence: int, offset: int) -> Any:
        payload = {
            "after_sequence": None,
            "limit": 100,
            "include_thread_details": True,
            "threads_offset": offset,
        }
        return app.handle(peer, event("sync.request", sequence, thread_id=None, payload=payload))[
            -1
        ]["payload"]

    first = sync(1, 0)
    assert len(details) == len(first["threads"]) == first["next_threads_offset"] == 50
    second = sync(2, 50)
    assert second["next_threads_offset"] is None
    assert details == [t["thread_id"] for t in first["threads"] + second["threads"]]
    assert sorted(details) == sorted(tokens)
    assert whole == []

    context, meta, _ = share(app, peer, tmp_path, "thread-0")
    whole.clear()
    changed = shared[0]["thread_id"]
    app.workspace.exchange(peer, {**meta, "pinned": True}, [], context, 1)
    whole.clear()
    assert app.workspace.details(peer, changed, context)["group"] == "pinned"
    assert app.workspace.sync_token(peer, changed) != tokens[changed]
    assert set(whole) <= {changed}


def test_a_thread_summary_follows_rolled_back_and_removed_copies(application, tmp_path):
    app, peer = application
    _, _, shared = share(app, peer, tmp_path)
    thread = shared["thread_id"]
    value = app.workspace.value(peer, thread)

    def store(title: str) -> None:
        app.workspace.put(
            peer, thread, {**value, "metadata": {**value["metadata"], "title": title}}
        )

    def title() -> Any:
        return app.workspace.summary(peer, thread)["metadata"]["title"]

    with pytest.raises(RuntimeError), app.registry.transaction():
        store("Undone")
        assert title() == "Undone"
        raise RuntimeError("rolled back")
    assert title() == "Shared project"
    # The same version number as the copy that was rolled back, with other contents.
    store("Kept")
    assert title() == "Kept"
    app.workspace.remove(peer, thread)
    assert app.workspace.summary(peer, thread) is None
    assert app.workspace._summaries[peer] == {}
    app.workspace.forget_peer(peer)
    assert app.workspace._summaries == {}
