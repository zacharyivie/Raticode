"""Editing a shared thread's latest message and forking a thread, from a phone.

DeviceWorkspace routes ``thread.edit`` and ``thread.fork`` here. Both work on the copy
of the desktop thread the renderer shares. An edit removes the edited message and
everything after it, then runs the new text as a phone turn in a new provider session;
the renderer cuts its own copy at ``replace_from`` when it next polls. A fork creates a
phone-created thread holding the history through a message, with the source thread's
grant and its own copies of the attachments.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from gofer.devices.registry import PairingError

if TYPE_CHECKING:
    from gofer.devices.workspace import DeviceWorkspace

Answer = list[dict[str, Any]]

REMOTE_THREAD = "Edit and fork aren't available for threads that run on another computer."
TASK_THREAD = "Rem task threads can't be edited or forked from the phone."


def _reject(
    workspace: DeviceWorkspace, peer: str, event: dict[str, Any], code: str, detail: str
) -> Answer:
    error: dict[str, Any] = workspace.app._emit(
        peer, event, "error", {"code": code, "retryable": False, "detail": detail}
    )
    return [error]


def _refusal(
    workspace: DeviceWorkspace,
    peer: str,
    event: dict[str, Any],
    context: dict[str, Any],
    value: dict[str, Any] | None,
) -> Answer | None:
    """The refusal for a thread neither action works on, or None."""
    if not value or not context.get("desktop_thread_id") or peer not in workspace.enabled():
        return _reject(
            workspace,
            peer,
            event,
            "unauthorized",
            "Only shared desktop threads can be changed here.",
        )
    if value.get("delete_requested"):
        return _reject(
            workspace, peer, event, "conflict", "This thread is being deleted on the desktop."
        )
    if context.get("machine"):
        return _reject(workspace, peer, event, "invalid_request", REMOTE_THREAD)
    if value.get("metadata", {}).get("managedRunId"):
        return _reject(workspace, peer, event, "invalid_request", TASK_THREAD)
    return None


def _is_user(message: dict[str, Any]) -> bool:
    return message.get("role") == "user" and not message.get("kind")


def _forkable(message: dict[str, Any]) -> bool:
    """A user message or a final reply that isn't running, as on the desktop."""
    if message.get("running"):
        return False
    return _is_user(message) or (
        message.get("role") == "assistant" and message.get("kind") in (None, "final")
    )


def edit(
    workspace: DeviceWorkspace, peer: str, event: dict[str, Any], context: dict[str, Any]
) -> Answer:
    """Replace the latest user message and everything after it, and run the new text."""
    app, db, thread, payload = workspace.app, workspace.db, event["thread_id"], event["payload"]
    request = event["request_id"]
    previous = db.execute(
        "SELECT event FROM device_work WHERE peer=? AND request=?", (peer, request)
    ).fetchone()
    if previous is not None:
        # The same edit sent again, from a phone that didn't see the answer.
        if app._decode(peer, previous[0]).get("sent") != {
            "type": event["type"],
            "payload": payload,
        }:
            raise PairingError("request_id_conflict")
        pending: Answer = app.pending(peer)
        return pending
    value = workspace.value(peer, event["thread_id"])
    refused = _refusal(workspace, peer, event, context, value)
    if refused is not None or value is None:
        return refused or []
    # The new text runs as a turn, so the thread must allow one, as a plain message must.
    unrunnable = app.turn_refusal(peer, event)
    if unrunnable is not None:
        return [unrunnable]
    if payload["expected_revision"] != context.get("revision", 1):
        return _reject(
            workspace, peer, event, "conflict", "This thread changed. Refresh it and edit again."
        )
    if workspace.busy(peer, thread, context):
        return _reject(
            workspace,
            peer,
            event,
            "conflict",
            "Rem is still working in this thread. Wait for it to finish, or stop it, then edit.",
        )
    messages = workspace.desktop_messages(peer, thread)
    latest = next((i for i in range(len(messages) - 1, -1, -1) if _is_user(messages[i])), None)
    if latest is None or messages[latest]["id"] != payload["message_id"]:
        return _reject(
            workspace,
            peer,
            event,
            "conflict",
            "Only your latest message can be edited. Refresh the thread and try again.",
        )
    original = messages[latest]
    attachments = [
        item
        for item in original.get("attachments", [])
        if isinstance(item, dict) and item.get("id") in payload["attachment_ids"]
    ]
    if len(attachments) != len(payload["attachment_ids"]):
        return _reject(
            workspace,
            peer,
            event,
            "conflict",
            "A file is no longer on this message. Refresh the thread and edit again.",
        )
    if not payload["text"].strip() and not attachments:
        return _reject(workspace, peer, event, "invalid_request", "Type a message or keep a file.")
    value["removed_ids"] = sorted(
        set(value.get("removed_ids", [])) | {m["id"] for m in messages[latest:]}
    )
    # The renderer cuts its copy here on its next poll; see exchange().
    value["replace_from"] = original["id"]
    context = {**context, "revision": context.get("revision", 1) + 1}
    value["revision"] = context["revision"]
    workspace.put(peer, thread, value)
    db.execute(
        "UPDATE device_grants SET context=? WHERE peer=? AND thread=?",
        (app._encode(peer, context), peer, thread),
    )
    app.queue_turn(peer, thread, event, payload["text"], "reset")
    if attachments:
        app.store_message_attachments(peer, request, attachments)
    return [
        app._emit(peer, event, "thread.snapshot", workspace.snapshot(peer, thread, context)),
        app._emit(peer, event, "chat.accepted", {"message_id": request}),
    ]


def fork(
    workspace: DeviceWorkspace, peer: str, event: dict[str, Any], context: dict[str, Any]
) -> Answer:
    """A new thread with the history through a message, made from this thread's grant."""
    from gofer.devices.workspace import wire_id

    app, db, source, payload = workspace.app, workspace.db, event["thread_id"], event["payload"]
    digest = hashlib.sha256(
        json.dumps({"thread": source, "payload": payload}, sort_keys=True).encode()
    ).hexdigest()
    previous = db.execute(
        "SELECT digest,thread FROM device_thread_requests WHERE peer=? AND request=?",
        (peer, event["request_id"]),
    ).fetchone()
    if previous is not None:
        if previous["digest"] != digest:
            return _reject(
                workspace, peer, event, "conflict", "This fork request already has other content."
            )
        made = db.execute(
            "SELECT context FROM device_grants WHERE peer=? AND thread=?",
            (peer, previous["thread"]),
        ).fetchone()
        if made is None:
            return _reject(
                workspace, peer, event, "unauthorized", "The fork was revoked on desktop."
            )
        forked = previous["thread"]
        return [
            app._emit(
                peer,
                {**event, "thread_id": forked},
                "thread.snapshot",
                workspace.snapshot(peer, forked, app._decode(peer, made[0])),
            )
        ]
    if db.execute(
        "SELECT 1 FROM device_work WHERE peer=? AND request=?", (peer, event["request_id"])
    ).fetchone():
        # Another request (a message or an edit) already used this ID.
        return _reject(
            workspace, peer, event, "conflict", "This fork request already has other content."
        )
    value = workspace.value(peer, event["thread_id"])
    refused = _refusal(workspace, peer, event, context, value)
    if refused is not None or value is None:
        return refused or []
    messages = workspace.desktop_messages(peer, source)
    index = next((i for i, m in enumerate(messages) if m["id"] == payload["message_id"]), None)
    if index is None or not _forkable(messages[index]):
        return _reject(
            workspace,
            peer,
            event,
            "conflict",
            "Fork from your message or from Rem's final reply. Refresh the thread and try again.",
        )
    if (
        db.execute("SELECT COUNT(*) FROM device_grants WHERE peer=?", (peer,)).fetchone()[0]
        >= 10000
    ):
        return _reject(
            workspace, peer, event, "too_large", "The desktop allows up to 10000 threads per phone."
        )
    resend = messages[index] if _is_user(messages[index]) else None
    if resend:
        # The fork runs the message again under this thread's grant.
        unrunnable = app.turn_refusal(peer, event)
        if unrunnable is not None:
            return [unrunnable]
    # Everything through the message, as the desktop copies it; a resent message goes
    # again as the fork's first turn.
    copied = [
        {**message, "running": False} for message in messages[: index if resend else index + 1]
    ]
    parent = context["desktop_thread_id"]
    native = str(uuid4())
    thread = wire_id(native)
    saved = [
        item
        for message in [*copied, *([resend] if resend else [])]
        for item in message.get("attachments", [])
        if isinstance(item, dict) and item.get("storageName")
    ]
    copies: list[Path] = []
    if saved:
        data_dir = getattr(app.remote, "data_dir", None)
        if data_dir is None:
            return _reject(
                workspace,
                peer,
                event,
                "invalid_request",
                "The desktop can't copy this thread's files.",
            )
        copied_files = _copy_attachments(Path(data_dir), parent, native, saved)
        if isinstance(copied_files, str):
            return _reject(workspace, peer, event, "conflict", copied_files)
        copies = copied_files
    try:
        stamp = datetime.fromtimestamp(app.registry.clock(), UTC).isoformat()
        base = str(context.get("title") or value["metadata"].get("title") or "Thread")
        title = f"{base[:153]} (fork)"
        metadata = {
            **value["metadata"],
            "id": native,
            "title": title,
            "archived": False,
            "pinned": False,
            "mobileGroup": "active",
            "createdAt": stamp,
            "updatedAt": stamp,
            "forkedFromThreadId": parent,
            "forkedFromMessageId": payload["message_id"],
        }
        workspace.put(
            peer,
            thread,
            {"metadata": metadata, "messages": copied, "revision": 1, "mobile_created": True},
        )
        # The parent's grant, so the fork never has more permission than it.
        grant = {
            **context,
            "desktop_thread_id": native,
            "title": title,
            "revision": 1,
            "allow_thread_create": False,
            # The bridge passes it as fork_from until the fork has its own session.
            "forked_from": parent,
        }
        db.execute(
            "INSERT INTO device_grants VALUES (?,?,?)", (peer, thread, app._encode(peer, grant))
        )
        db.execute(
            "INSERT INTO device_thread_requests VALUES (?,?,?,?)",
            (peer, event["request_id"], digest, thread),
        )
        if resend:
            app.queue_turn(peer, thread, event, resend["body"], "reset")
            kept = [i for i in resend.get("attachments", []) if isinstance(i, dict)]
            if kept:
                app.store_message_attachments(peer, event["request_id"], kept)
    except PairingError:
        # The transaction rolls back; the copied files go with it.
        _remove(copies)
        raise
    forked = {**event, "thread_id": thread}
    answer = [app._emit(peer, forked, "thread.snapshot", workspace.snapshot(peer, thread, grant))]
    if resend:
        answer.append(app._emit(peer, forked, "chat.accepted", {"message_id": event["request_id"]}))
    return answer


def _copy_attachments(
    data_dir: Path, parent: str, native: str, attachments: list[dict[str, Any]]
) -> list[Path] | str:
    """Copy the fork's attachment files into its own folder, or say why they couldn't be."""
    from gofer.ui.chat_media import (
        CHAT_ATTACHMENT_MAX_COUNT,
        ChatMediaError,
        attachment_thread_dir,
        copy_chat_attachments,
    )

    unique = list({item["storageName"]: item for item in attachments}.values())
    done: list[Path] = []
    try:
        target = attachment_thread_dir(data_dir.resolve(), native)
        for start in range(0, len(unique), CHAT_ATTACHMENT_MAX_COUNT):
            batch = unique[start : start + CHAT_ATTACHMENT_MAX_COUNT]
            copy_chat_attachments(
                {"sourceThreadId": parent, "threadId": native, "attachments": batch}, data_dir
            )
            done.extend(target / item["storageName"] for item in batch)
    except ChatMediaError as exc:
        _remove(done)
        return str(exc) or "The thread's files could not be copied. Try again."
    return done


def _remove(paths: list[Path]) -> None:
    from gofer.utils.atomic_output import unlink_without_links

    for path in paths:
        try:
            unlink_without_links(path)
        except OSError:
            pass
