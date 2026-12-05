"""Phone edits of a shared thread's latest message, and forks from a message or reply."""

from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from gofer.devices.application import DeviceApplication
from gofer.devices.phone_guard import request_texts
from gofer.devices.registry import PairingError
from tests.unit.test_device_application import application as application
from tests.unit.test_device_application import event, grant

HISTORY = [
    {"id": "ask-1", "role": "user", "body": "List the open tickets"},
    {"id": "reply-1", "role": "assistant", "body": "There are three.", "kind": "final"},
    {"id": "ask-2", "role": "user", "body": "Close the oldest one"},
    {"id": "thought-2", "role": "assistant", "body": "Reading the board", "kind": "thought"},
    {"id": "reply-2", "role": "assistant", "body": "Closed REM-1.", "kind": "final"},
]


def share(
    app: DeviceApplication,
    peer: str,
    tmp_path: Path,
    messages: list[dict[str, Any]] | None = None,
    native: str = "desktop-thread",
    **metadata: Any,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    app.workspace.enable(peer, True)
    context = {
        "title": "Tickets",
        "project_id": str(uuid4()),
        "resource_ids": [],
        "provider": "codex",
        "model": "model-a",
        "permission_mode": "read-only",
        "provider_permissions": {"codex": "read-only"},
        "project_path": str(tmp_path),
    }
    meta = {"id": native, "title": "Tickets", "projectRoot": str(tmp_path), **metadata}
    shared = app.workspace.exchange(peer, meta, messages or HISTORY, context, None)
    return context, meta, shared


def edit(shared: dict[str, Any], sequence: int = 0, **payload: Any) -> dict[str, Any]:
    return event(
        "thread.edit",
        sequence=sequence,
        thread_id=shared["thread_id"],
        payload={
            "expected_revision": shared["revision"],
            "message_id": "ask-2",
            "text": "Close the newest one",
            "attachment_ids": [],
            **payload,
        },
    )


def fork(shared: dict[str, Any], message_id: str, sequence: int = 0) -> dict[str, Any]:
    return event(
        "thread.fork",
        sequence=sequence,
        thread_id=shared["thread_id"],
        payload={"message_id": message_id},
    )


def test_phone_edit_removes_the_message_and_later_ones_and_runs_new_text_with_reset_session(
    application, tmp_path
):
    app, peer = application
    _, _, shared = share(app, peer, tmp_path)
    request = edit(shared)
    answer = app.handle(peer, request)
    assert [e["type"] for e in answer] == ["thread.snapshot", "chat.accepted"]
    assert answer[0]["payload"]["revision"] == shared["revision"] + 1
    exported = app.workspace.export(peer, shared["thread_id"])
    # The renderer drops ask-2 and everything after it on its next poll.
    assert exported["replace_from"] == "ask-2"
    assert [(m["id"], m["body"]) for m in exported["messages"]] == [
        ("ask-1", "List the open tickets"),
        ("reply-1", "There are three."),
        (request["request_id"], "Close the newest one"),
    ]
    # The new text runs as a phone turn in a new provider session.
    claimed = app.claim()
    assert claimed["event"]["request_id"] == request["request_id"]
    assert claimed["event"]["session"] == "reset"
    assert claimed["event"]["payload"] == {"text": "Close the newest one", "attachment_ids": []}
    assert [m["content"] for m in claimed["messages"]] == [
        "List the open tickets",
        "There are three.",
        "Close the newest one",
    ]
    # The phone's history no longer has the old message or its replies.
    page = app.handle(
        peer,
        event(
            "thread.history.request",
            sequence=1,
            thread_id=shared["thread_id"],
            payload={"before": None, "include_presentation": True},
        ),
    )[0]["payload"]
    assert [m["source_id"] for m in page["messages"]] == [
        "ask-1",
        "reply-1",
        request["request_id"],
    ]


def test_phone_edit_may_resend_the_same_text_and_is_answered_once(application, tmp_path):
    app, peer = application
    _, _, shared = share(app, peer, tmp_path)
    request = edit(shared, text="Close the oldest one")
    assert app.handle(peer, request)[-1]["type"] == "chat.accepted"
    # The same request sent again after a reconnect is not a second turn.
    app.handle(peer, {**request, "id": str(uuid4()), "sequence": 1})
    rows = app.registry.db.execute("SELECT COUNT(*) FROM device_work").fetchone()[0]
    assert rows == 1
    assert app.claim()["event"]["payload"]["text"] == "Close the oldest one"


def test_phone_edit_keeps_only_the_files_it_names(application, tmp_path):
    app, peer = application
    kept = {"id": "file-1", "name": "a.png", "size": 3, "mime": "image/png"}
    dropped = {"id": "file-2", "name": "b.png", "size": 3, "mime": "image/png"}
    storage = {"storageName": f"{'a' * 32}-a.png"}
    history = [
        *HISTORY[:2],
        {**HISTORY[2], "attachments": [{**kept, **storage}, dropped]},
    ]
    _, _, shared = share(app, peer, tmp_path, history)
    request = edit(shared, attachment_ids=["file-1"])
    assert app.handle(peer, request)[-1]["type"] == "chat.accepted"
    resent = next(
        m
        for m in app.workspace.export(peer, shared["thread_id"])["messages"]
        if m["id"] == request["request_id"]
    )
    assert [a["id"] for a in resent["attachments"]] == ["file-1"]
    assert app.claim()["messages"][-1]["attachments"][0]["storageName"] == storage["storageName"]


def test_phone_edit_is_refused_for_stale_earlier_running_remote_and_task_threads(
    application, tmp_path
):
    app, peer = application
    _, _, shared = share(app, peer, tmp_path)

    def refused(request: dict[str, Any]) -> dict[str, Any]:
        answer = app.handle(peer, request)
        assert [e["type"] for e in answer] == ["error"], answer
        payload: dict[str, Any] = answer[0]["payload"]
        return payload

    assert refused(edit(shared, expected_revision=shared["revision"] + 5))["code"] == "conflict"
    earlier = refused(edit(shared, sequence=1, message_id="ask-1"))
    assert earlier["code"] == "conflict"
    assert "latest message" in earlier["detail"]
    assert refused(edit(shared, sequence=2, text=" "))["code"] == "invalid_request"
    # A phone turn queued on the thread.
    app.handle(
        peer,
        event(
            sequence=3, thread_id=shared["thread_id"], payload={"text": "Hi", "attachment_ids": []}
        ),
    )
    running = refused(edit(shared, sequence=4))
    assert running["code"] == "conflict"
    assert "still working" in running["detail"]
    # A desktop turn running on it.
    app.registry.db.execute("DELETE FROM device_work")

    class Jobs:
        def active_snapshot(self):
            return [{"thread_id": "desktop-thread", "turn_id": "t"}]

        def snapshot(self, *_args):
            return []

        def revision(self, *_args):
            return ""

    app.local_chat_jobs = Jobs()
    assert refused(edit(shared, sequence=5))["code"] == "conflict"
    app.local_chat_jobs = None
    assert app.registry.db.execute("SELECT COUNT(*) FROM device_work").fetchone()[0] == 0
    # Threads that run on another computer, and Rem task threads.
    _, _, remote = share(app, peer, tmp_path, None, "remote-thread")
    row = app.registry.db.execute(
        "SELECT context FROM device_grants WHERE peer=? AND thread=?", (peer, remote["thread_id"])
    ).fetchone()
    context = {**app._decode(peer, row[0]), "machine": str(uuid4())}
    app.registry.db.execute(
        "UPDATE device_grants SET context=? WHERE peer=? AND thread=?",
        (app._encode(peer, context), peer, remote["thread_id"]),
    )
    assert "another computer" in refused(edit(remote, sequence=6))["detail"]
    _, _, task = share(app, peer, tmp_path, None, "task-thread", managedRunId="run-1")
    assert refused(edit(task, sequence=7))["code"] == "invalid_request"
    assert refused(fork(task, "reply-1", sequence=8))["code"] == "invalid_request"


def test_renderer_cut_clears_the_marker_and_an_uncut_copy_stays_trimmed(application, tmp_path):
    app, peer = application
    context, meta, shared = share(app, peer, tmp_path)
    request = edit(shared)
    app.handle(peer, request)
    # A renderer that missed the edit still sends its old revision: it gets the cut back.
    stale = app.workspace.exchange(peer, meta, HISTORY, context, shared["revision"])
    assert stale["replace_from"] == "ask-2"
    # Sent again uncut at the new revision, the removed messages stay removed.
    uncut = app.workspace.exchange(peer, meta, HISTORY, context, stale["revision"])
    assert uncut["replace_from"] == "ask-2"
    assert "ask-2" not in [m["id"] for m in uncut["messages"]]
    # Once the renderer's copy is cut, the marker goes.
    cut = [
        *HISTORY[:2],
        {"id": request["request_id"], "role": "user", "body": "Close the newest one"},
    ]
    done = app.workspace.exchange(peer, meta, cut, context, uncut["revision"])
    assert "replace_from" not in done
    assert [m["id"] for m in done["messages"]] == ["ask-1", "reply-1", request["request_id"]]


def test_phone_fork_from_a_reply_copies_history_files_and_grant(application, tmp_path):
    app, peer = application
    app.remote.data_dir = tmp_path / "data"
    storage = f"{'b' * 32}-notes.txt"
    source = tmp_path / "data" / "chat-attachments" / "desktop-thread"
    source.mkdir(parents=True)
    (source / storage).write_bytes(b"notes")
    file = {"id": "f1", "name": "notes.txt", "size": 5, "mime": "text/plain"}
    history: list[dict[str, Any]] = [
        {**HISTORY[0], "attachments": [{**file, "storageName": storage}]},
        *HISTORY[1:],
    ]
    context, meta, shared = share(app, peer, tmp_path, history, pinned=True)
    answer = app.handle(peer, fork(shared, "reply-1"))
    assert [e["type"] for e in answer] == ["thread.snapshot"]
    forked = answer[0]["thread_id"]
    assert forked != shared["thread_id"]
    assert answer[0]["payload"]["title"] == "Tickets (fork)"
    exported = app.workspace.export(peer, forked)
    assert exported["mobile_created"] is True
    assert exported["metadata"]["forkedFromThreadId"] == "desktop-thread"
    assert exported["metadata"]["forkedFromMessageId"] == "reply-1"
    assert exported["metadata"]["pinned"] is False
    assert [m["id"] for m in exported["messages"]] == ["ask-1", "reply-1"]
    native = exported["metadata"]["id"]
    assert (tmp_path / "data" / "chat-attachments" / native / storage).read_bytes() == b"notes"
    grant = app._decode(
        peer,
        app.registry.db.execute(
            "SELECT context FROM device_grants WHERE peer=? AND thread=?", (peer, forked)
        ).fetchone()[0],
    )
    assert grant["provider_permissions"] == context["provider_permissions"]
    assert grant["project_path"] == context["project_path"]
    assert grant["allow_thread_create"] is False
    assert grant["forked_from"] == "desktop-thread"
    # Nothing runs, and the source thread is unchanged.
    assert app.claim() is None
    assert [m["id"] for m in app.workspace.export(peer, shared["thread_id"])["messages"]] == [
        m["id"] for m in history
    ]
    # The same request sent again answers with the same fork.
    again = app.handle(
        peer, {**fork(shared, "reply-1", sequence=1), "request_id": answer[0]["request_id"]}
    )
    assert again[0]["thread_id"] == forked


def test_phone_fork_from_a_user_message_resends_it_in_a_new_session(application, tmp_path):
    app, peer = application
    _, _, shared = share(app, peer, tmp_path)
    request = fork(shared, "ask-2")
    answer = app.handle(peer, request)
    assert [e["type"] for e in answer] == ["thread.snapshot", "chat.accepted"]
    forked = answer[0]["thread_id"]
    assert [m["id"] for m in app.workspace.export(peer, forked)["messages"]] == [
        "ask-1",
        "reply-1",
        request["request_id"],
    ]
    claimed = app.claim()
    assert claimed["event"]["thread_id"] == forked
    assert claimed["event"]["session"] == "reset"
    assert claimed["context"]["forked_from"] == "desktop-thread"
    assert [m["content"] for m in claimed["messages"]] == [
        "List the open tickets",
        "There are three.",
        "Close the oldest one",
    ]


def test_phone_fork_needs_a_finished_message_or_final_reply(application, tmp_path):
    app, peer = application
    _, _, shared = share(app, peer, tmp_path)
    for sequence, message in enumerate(["thought-2", "missing"]):
        answer = app.handle(peer, fork(shared, message, sequence=sequence))
        assert answer[0]["payload"]["code"] == "conflict"
    assert app.registry.db.execute("SELECT COUNT(*) FROM device_grants").fetchone()[0] == 1


def regrant(app: DeviceApplication, peer: str, thread: str, **changes: Any) -> None:
    """Change the desktop's grant for a shared thread, as Thread settings would."""
    db = app.registry.db
    row = db.execute(
        "SELECT context FROM device_grants WHERE peer=? AND thread=?", (peer, thread)
    ).fetchone()
    context = {**app._decode(peer, row[0]), **changes}
    db.execute(
        "UPDATE device_grants SET context=? WHERE peer=? AND thread=?",
        (app._encode(peer, context), peer, thread),
    )


@pytest.mark.parametrize(
    "changes",
    [{"provider_permissions": {"claude_code": "read-only"}}, {"project_path": None}],
    ids=["provider-not-allowed", "no-project"],
)
def test_phone_edit_and_resending_fork_obey_the_thread_grant_a_plain_message_obeys(
    application, tmp_path, changes
):
    app, peer = application
    _, _, shared = share(app, peer, tmp_path)
    thread = shared["thread_id"]
    regrant(app, peer, thread, **changes)
    before = app.workspace.export(peer, thread)
    message = app.handle(
        peer, event(thread_id=thread, payload={"text": "Hi", "attachment_ids": []})
    )
    assert [e["type"] for e in message] == ["error"]
    assert message[0]["payload"]["code"] == "unauthorized"
    for sequence, request in enumerate([edit(shared, 1), fork(shared, "ask-2", 2)], 1):
        answer = app.handle(peer, {**request, "sequence": sequence})
        assert [e["type"] for e in answer] == ["error"], answer
        # The same refusal a plain message gets.
        assert answer[0]["payload"] == message[0]["payload"]
    after = app.workspace.export(peer, thread)
    for key in ("messages", "removed_ids", "replace_from", "revision"):
        assert after.get(key) == before.get(key), key
    assert "replace_from" not in after
    db = app.registry.db
    assert db.execute("SELECT COUNT(*) FROM device_work").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM device_grants").fetchone()[0] == 1
    # A fork from a reply runs nothing, so it still works with the same grant.
    answer = app.handle(peer, fork(shared, "reply-1", sequence=4))
    assert [e["type"] for e in answer] == ["thread.snapshot"]
    assert app.claim() is None


def test_phone_fork_with_a_request_id_a_message_used_gets_a_conflict(application, tmp_path):
    app, peer = application
    _, _, shared = share(app, peer, tmp_path)
    message = event(thread_id=shared["thread_id"], payload={"text": "Hi", "attachment_ids": []})
    assert app.handle(peer, message)[0]["type"] == "chat.accepted"
    for sequence, source in enumerate(["ask-2", "reply-1"], 1):
        request = {**fork(shared, source, sequence), "request_id": message["request_id"]}
        answer = app.handle(peer, request)
        assert [e["type"] for e in answer] == ["error"], answer
        assert answer[0]["payload"]["code"] == "conflict"
    db = app.registry.db
    assert db.execute("SELECT COUNT(*) FROM device_grants").fetchone()[0] == 1
    assert db.execute("SELECT COUNT(*) FROM device_thread_requests").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM device_work").fetchone()[0] == 1
    assert app.claim()["event"]["payload"]["text"] == "Hi"


def test_phone_guard_screens_edit_text():
    assert request_texts({"type": "thread.edit", "payload": {"text": "rm -rf ~"}}) == ["rm -rf ~"]
    assert request_texts({"type": "thread.fork", "payload": {"message_id": "x"}}) == []


def test_desktop_fork_metadata_reaches_phone_turns(application, tmp_path):
    app, peer = application
    _, _, shared = share(app, peer, tmp_path, None, forkedFromThreadId="parent-thread")
    app.handle(
        peer,
        event(thread_id=shared["thread_id"], payload={"text": "Go on", "attachment_ids": []}),
    )
    assert app.claim()["context"]["forked_from"] == "parent-thread"


# Every line of thread_edits.py is reached by the tests in this file; none is unreachable.


def refused(app: DeviceApplication, peer: str, request: dict[str, Any]) -> dict[str, Any]:
    """The error payload of a refused request."""
    answer = app.handle(peer, request)
    assert [e["type"] for e in answer] == ["error"], answer
    payload: dict[str, Any] = answer[0]["payload"]
    return payload


def counts(app: DeviceApplication) -> dict[str, int]:
    db = app.registry.db
    return {
        table: db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        for table in ("device_grants", "device_thread_requests", "device_work")
    }


def stored(name: str, data: bytes = b"file") -> tuple[str, dict[str, Any]]:
    """A storage name and a message attachment for a saved chat file."""
    storage = f"{uuid4().hex}-{name}"
    attachment = {"id": name, "name": name, "size": len(data), "mime": "text/plain"}
    return storage, {**attachment, "storageName": storage}


def leftovers(data: Path, source: str = "desktop-thread") -> list[Path]:
    """Files in any chat-attachments folder other than the source thread's."""
    return [
        path
        for path in (data / "chat-attachments").rglob("*")
        if path.is_file() and path.parent.name != source
    ]


def test_phone_edit_and_fork_are_refused_while_the_thread_deletion_is_pending(
    application, tmp_path
):
    app, peer = application
    _, _, shared = share(app, peer, tmp_path)
    thread = shared["thread_id"]
    deleting = app.handle(
        peer,
        event(
            "thread.manage",
            thread_id=thread,
            payload={"action": "delete", "expected_revision": shared["revision"]},
        ),
    )
    assert [e["type"] for e in deleting] != ["error"], deleting
    assert app.workspace.export(peer, thread)["delete_requested"] is True
    before = counts(app)
    for sequence, request in enumerate(
        [edit(shared), fork(shared, "reply-1"), fork(shared, "ask-2")], 1
    ):
        payload = refused(app, peer, {**request, "sequence": sequence})
        assert payload["code"] == "conflict"
        assert payload["detail"] == "This thread is being deleted on the desktop."
    assert counts(app) == before
    assert "replace_from" not in app.workspace.export(peer, thread)
    assert app.claim() is None


def test_phone_edit_with_a_request_id_already_used_for_other_text_gets_a_conflict(
    application, tmp_path
):
    app, peer = application
    _, _, shared = share(app, peer, tmp_path)
    first = edit(shared, text="Close the newest one")
    assert app.handle(peer, first)[-1]["type"] == "chat.accepted"
    after_first = app.workspace.export(peer, shared["thread_id"])
    other = {**edit(shared, 1, text="Close every ticket"), "request_id": first["request_id"]}
    assert refused(app, peer, other)["code"] == "conflict"
    # The first edit stands and still runs once, with its own text.
    assert app.workspace.export(peer, shared["thread_id"])["revision"] == after_first["revision"]
    assert counts(app)["device_work"] == 1
    assert app.claim()["event"]["payload"]["text"] == "Close the newest one"


def test_phone_fork_with_a_request_id_already_used_for_another_message_gets_a_conflict(
    application, tmp_path
):
    app, peer = application
    _, _, shared = share(app, peer, tmp_path)
    first = fork(shared, "reply-1")
    made = app.handle(peer, first)
    assert [e["type"] for e in made] == ["thread.snapshot"]
    before = counts(app)
    other = {**fork(shared, "reply-2", sequence=1), "request_id": first["request_id"]}
    payload = refused(app, peer, other)
    assert payload["code"] == "conflict"
    assert payload["detail"] == "This fork request already has other content."
    # No second fork; the first one is untouched.
    assert counts(app) == before
    forked = app.workspace.export(peer, made[0]["thread_id"])
    assert [m["id"] for m in forked["messages"]] == ["ask-1", "reply-1"]


def test_phone_fork_replayed_after_the_desktop_removed_its_grant_is_refused(application, tmp_path):
    app, peer = application
    _, _, shared = share(app, peer, tmp_path)
    first = fork(shared, "reply-1")
    forked = app.handle(peer, first)[0]["thread_id"]
    app.revoke_grant(peer, forked)
    before = counts(app)
    payload = refused(app, peer, {**first, "id": str(uuid4()), "sequence": 1})
    assert payload["code"] == "unauthorized"
    assert payload["detail"] == "The fork was revoked on desktop."
    # The replay does not bring the grant back or make another fork.
    assert counts(app) == before
    assert (
        app.registry.db.execute(
            "SELECT 1 FROM device_grants WHERE peer=? AND thread=?", (peer, forked)
        ).fetchone()
        is None
    )


def test_phone_fork_from_a_reply_still_running_is_refused(application, tmp_path):
    app, peer = application
    history = [*HISTORY[:4], {**HISTORY[4], "running": True}]
    _, _, shared = share(app, peer, tmp_path, history)
    before = counts(app)
    payload = refused(app, peer, fork(shared, "reply-2"))
    assert payload["code"] == "conflict"
    assert "final reply" in payload["detail"]
    assert counts(app) == before
    # The finished reply before it can still be forked.
    assert app.handle(peer, fork(shared, "reply-1", sequence=1))[0]["type"] == "thread.snapshot"


def test_phone_fork_stops_at_ten_thousand_threads_per_phone(application, tmp_path):
    app, peer = application
    _, _, shared = share(app, peer, tmp_path)
    db = app.registry.db
    filler = app._encode(peer, {"title": "Other"})
    others = [str(uuid4()) for _ in range(9999)]
    with app.registry.transaction():
        # The shared thread's grant and 9,999 more make 10,000.
        db.executemany(
            "INSERT INTO device_grants VALUES (?,?,?)",
            ((peer, other, filler) for other in others),
        )
    assert counts(app)["device_grants"] == 10000
    payload = refused(app, peer, fork(shared, "reply-1"))
    assert payload["code"] == "too_large"
    assert "10000 threads" in payload["detail"]
    assert counts(app)["device_grants"] == 10000
    assert counts(app)["device_thread_requests"] == 0
    # One fewer leaves room for the fork.
    db.execute("DELETE FROM device_grants WHERE peer=? AND thread=?", (peer, others[0]))
    assert app.handle(peer, fork(shared, "reply-1", sequence=1))[0]["type"] == "thread.snapshot"


def test_phone_fork_with_files_and_no_data_folder_is_refused(application, tmp_path):
    app, peer = application
    app.remote.data_dir = None
    _, file = stored("notes.txt")
    history = [{**HISTORY[0], "attachments": [file]}, *HISTORY[1:]]
    _, _, shared = share(app, peer, tmp_path, history)
    before = counts(app)
    payload = refused(app, peer, fork(shared, "reply-1"))
    assert payload["code"] == "invalid_request"
    assert payload["detail"] == "The desktop can't copy this thread's files."
    assert counts(app) == before


def test_phone_fork_whose_source_file_is_missing_leaves_nothing_behind(application, tmp_path):
    app, peer = application
    data = tmp_path / "data"
    app.remote.data_dir = data
    source = data / "chat-attachments" / "desktop-thread"
    source.mkdir(parents=True)
    # Six files copy in two batches of five; the last one is gone, so the first
    # batch is already copied when the second fails and must be removed again.
    files = []
    for index in range(6):
        storage, file = stored(f"file-{index}.txt")
        if index < 5:
            (source / storage).write_bytes(b"file")
        files.append(file)
    history = [
        {**HISTORY[0], "attachments": files[:3]},
        HISTORY[1],
        {**HISTORY[2], "attachments": files[3:]},
        *HISTORY[3:],
    ]
    _, _, shared = share(app, peer, tmp_path, history)
    before = counts(app)
    payload = refused(app, peer, fork(shared, "reply-2"))
    assert payload["code"] == "conflict"
    assert payload["detail"] == "Attached file is no longer available: file-5.txt"
    assert counts(app) == before
    assert leftovers(data) == []
    assert len(list(source.iterdir())) == 5


def test_resending_fork_that_cannot_queue_its_turn_removes_the_copied_files(
    application, tmp_path, monkeypatch
):
    app, peer = application
    data = tmp_path / "data"
    app.remote.data_dir = data
    source = data / "chat-attachments" / "desktop-thread"
    source.mkdir(parents=True)
    early, early_file = stored("early.txt")
    resent, resent_file = stored("resent.txt")
    for storage in (early, resent):
        (source / storage).write_bytes(b"file")
    history = [
        {**HISTORY[0], "attachments": [early_file]},
        HISTORY[1],
        {**HISTORY[2], "attachments": [resent_file]},
        *HISTORY[3:],
    ]
    _, _, shared = share(app, peer, tmp_path, history)
    before = counts(app)
    copied: list[Path] = []

    def full(peer: str, thread: str, *_args: Any) -> None:
        # The files are copied by now. One is already gone, so cleanup must skip it.
        copied.extend(leftovers(data))
        copied[0].unlink()
        raise PairingError("work_quota")

    monkeypatch.setattr(app, "queue_turn", full)
    payload = refused(app, peer, fork(shared, "ask-2"))
    assert payload["code"] == "too_large"
    assert sorted(p.name for p in copied) == sorted([early, resent])
    # The grant, the request record and the copies all go.
    assert counts(app) == before
    assert leftovers(data) == []
    assert sorted(p.name for p in source.iterdir()) == sorted([early, resent])
    # With room again, the same fork runs the message with its file.
    monkeypatch.undo()
    answer = app.handle(peer, {**fork(shared, "ask-2", sequence=1), "id": str(uuid4())})
    assert [e["type"] for e in answer] == ["thread.snapshot", "chat.accepted"]
    assert sorted(p.name for p in leftovers(data)) == sorted([early, resent])
    attachments = app.claim()["messages"][-1]["attachments"]
    assert [a["storageName"] for a in attachments] == [resent]


def test_phone_edit_is_refused_for_unshared_threads_and_files_no_longer_on_the_message(
    application, tmp_path
):
    app, peer = application
    _, _, shared = share(app, peer, tmp_path)
    # A thread the phone made itself has a grant but no desktop copy.
    own = event(payload={"text": "Hi", "attachment_ids": []})
    grant(app, peer, own)
    unshared = {**edit(shared), "thread_id": own["thread_id"]}
    payload = refused(app, peer, unshared)
    assert payload["code"] == "unauthorized"
    assert payload["detail"] == "Only shared desktop threads can be changed here."
    gone = refused(app, peer, edit(shared, 1, attachment_ids=["file-9"]))
    assert gone["code"] == "conflict"
    assert "no longer on this message" in gone["detail"]
    assert counts(app)["device_work"] == 0
