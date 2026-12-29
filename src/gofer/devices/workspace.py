"""Explicit desktop sharing of renderer-owned conversations with paired phones."""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import unicodedata
from collections.abc import Callable
from datetime import UTC, datetime
from functools import wraps
from typing import Any, Concatenate, ParamSpec, TypeVar
from uuid import NAMESPACE_URL, uuid5

from gofer.devices.registry import PairingError

# Each phone's share of desktop thread history. When it is full, older threads make room.
HISTORY_SHARE = 64 * 1024 * 1024
# The parts of a stored thread that lists and polls read. The rest is its messages, up to
# HISTORY_SHARE for one phone.
SUMMARY_FIELDS = ("metadata", "organization", "delete_requested")

_P = ParamSpec("_P")
_R = TypeVar("_R")


def _locked(
    method: Callable[Concatenate[DeviceWorkspace, _P], _R],
) -> Callable[Concatenate[DeviceWorkspace, _P], _R]:
    """Run a read while holding the device database lock.

    The registry's one connection is shared by every thread, and a transaction
    belongs to the connection, so a read without the lock would see another
    thread's uncommitted rows. The lock is reentrant: a call made inside
    ``registry.transaction()`` on the same thread goes straight through.
    """

    @wraps(method)
    def run(self: DeviceWorkspace, /, *args: _P.args, **kwargs: _P.kwargs) -> _R:
        with self.app.registry.lock:
            return method(self, *args, **kwargs)

    run._holds_device_lock = True  # type: ignore[attr-defined]
    return run


def _transacted(
    method: Callable[Concatenate[DeviceWorkspace, _P], _R],
) -> Callable[Concatenate[DeviceWorkspace, _P], _R]:
    """Run a write in its own transaction, or in the caller's when one is open."""

    @wraps(method)
    def run(self: DeviceWorkspace, /, *args: _P.args, **kwargs: _P.kwargs) -> _R:
        with self.app.registry.transaction():
            return method(self, *args, **kwargs)

    run._holds_device_lock = True  # type: ignore[attr-defined]
    return run


def attachments(message: dict[str, Any], *, desktop: bool = False) -> list[dict[str, Any]]:
    """Attachment metadata for phones, or with ``desktop`` the copy the desktop keeps.

    The desktop copy also records the media type under the desktop's own key and
    the saved file name, so later desktop turns can resend the file.
    """
    result = []
    raw = message.get("attachments", [])
    for item in (raw if isinstance(raw, list) else [])[:8]:
        if not isinstance(item, dict):
            continue
        # Desktop messages name the media type "type"; phone uploads say "mime".
        mime = str(item.get("mime") or item.get("type") or "application/octet-stream")[:120]
        storage = str(item.get("storageName", ""))
        entry = {
            "id": str(item.get("id", ""))[:180],
            "name": str(item.get("name", "Attachment"))[:160],
            "size": max(0, min(10485760, int(item.get("size", 0) or 0))),
            "mime": mime,
        }
        if desktop:
            entry["type"] = mime
            if re.fullmatch(r"[0-9a-f]{32}-[^/\\]{1,200}", storage):
                entry["storageName"] = storage
        result.append(entry)
    return result


# Desktop's buildChatItems hides these rows from the visible conversation.
HIDDEN_KINDS = frozenset({"memory", "continuation-context"})


def presentation(message: dict[str, Any], *, bounded: bool = True) -> dict[str, Any]:
    result: dict[str, Any] = {}
    if message.get("kind") in {"thought", "turn-summary", "error", "final", "system"}:
        result["kind"] = message["kind"]
    if isinstance(message.get("groupId"), str):
        result["groupId"] = message["groupId"][:180]
    if isinstance(message.get("running"), bool):
        result["running"] = message["running"]
    for key in ("startedAt", "durationMs"):
        value = message.get(key)
        if isinstance(value, (int, float)) and 0 <= value <= 9007199254740991:
            result[key] = int(value)
    if isinstance(message.get("completedAt"), str):
        result["completedAt"] = message["completedAt"][:80]
    raw = message.get("trace")
    if isinstance(raw, dict):
        trace = {
            key: str(raw[key])[:4000] if bounded else str(raw[key])
            for key in (
                "id",
                "kind",
                "title",
                "detail",
                "body",
                "input",
                "output",
                "category",
                "shell",
                "command",
                "status",
            )
            if raw.get(key) is not None
        }
        # Leave room for text and attachment metadata inside the 45 KB history page.
        while bounded and len(json.dumps(trace).encode()) > 12000:
            key = max(trace, key=lambda k: len(json.dumps(trace[k]).encode()))
            trace[key] = trace[key][: len(trace[key]) // 2]
            result["truncated"] = True
        if bounded and any(len(str(raw.get(key, ""))) > 4000 for key in trace):
            result["truncated"] = True
        result["trace"] = trace
    return result


def wire_id(value: str) -> str:
    return str(uuid5(NAMESPACE_URL, "raticode-desktop-thread:" + value))


BUILTIN_RESOURCES = (
    ("shell", "Commands"),
    ("web", "Web"),
    ("agents", "Subagents"),
    ("browser", "Browser"),
)


def _builtin_resources() -> tuple[tuple[str, str], ...]:
    """The built-in switches, with Computer only while RT Computer Use is on."""
    from gofer.ui.computer_tools import computer_use_enabled

    return (
        (*BUILTIN_RESOURCES, ("computer", "Computer"))
        if computer_use_enabled()
        else BUILTIN_RESOURCES
    )


def _resource_id(kind: str, key: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"raticode-resource:{kind}:{key}"))


def resource_options(context: dict[str, Any]) -> list[dict[str, Any]]:
    """The thread's desktop resources as phone toggles. Paths and commands stay on desktop."""
    from gofer.core.prompt_envelope import AgentResources

    try:
        resources = AgentResources.model_validate(
            (context.get("workflow") or {}).get("remResources") or {}
        )
    except ValueError:
        return []
    options = [
        {
            "id": _resource_id("builtin", key),
            "name": name,
            "kind": "builtin",
            "enabled": bool(getattr(resources, key)),
        }
        for key, name in _builtin_resources()
    ]
    for skill in resources.skills:
        label = skill.path.rstrip("/\\").replace("\\", "/").rsplit("/", 1)[-1] or "Skill"
        options.append(
            {
                "id": _resource_id("skill", skill.path),
                "name": label[:160],
                "kind": "skill",
                "enabled": skill.enabled,
            }
        )
    for server in resources.mcpServers:
        options.append(
            {
                "id": _resource_id("mcp", server.name),
                "name": server.name,
                "kind": "mcp",
                "enabled": server.enabled,
            }
        )
    return options[:32]


def apply_resource_selection(context: dict[str, Any], selected: list[str]) -> dict[str, Any]:
    """Turn existing desktop resources on or off. A phone cannot add a path or command."""
    from gofer.core.prompt_envelope import AgentResources

    options = resource_options(context)
    known = {o["id"] for o in options}
    if any(identifier not in known for identifier in selected):
        raise ValueError("This resource is no longer on desktop. Refresh and choose again.")
    chosen = set(selected)
    workflow = dict(context.get("workflow") or {})
    resources = AgentResources.model_validate(workflow.get("remResources") or {}).model_dump()
    for key, _ in _builtin_resources():
        resources[key] = _resource_id("builtin", key) in chosen
    for skill in resources["skills"]:
        identifier = _resource_id("skill", skill["path"])
        if identifier in known:
            skill["enabled"] = identifier in chosen
    for server in resources["mcpServers"]:
        identifier = _resource_id("mcp", server["name"])
        if identifier in known:
            server["enabled"] = identifier in chosen
    workflow["remResources"] = resources
    return {**context, "workflow": workflow}


class DeviceWorkspace:
    def __init__(self, application: Any) -> None:
        self.app = application
        self.db = application.registry.db
        # Every method that reads or writes self.db holds application.registry.lock
        # (_locked or _transacted), since all threads share this one connection.
        with application.registry.lock:
            self.db.executescript("""
              CREATE TABLE IF NOT EXISTS device_workspace_threads (
                peer TEXT NOT NULL, thread TEXT NOT NULL, value BLOB NOT NULL,
                PRIMARY KEY(peer,thread));
              CREATE TABLE IF NOT EXISTS device_workspace_versions (
                peer TEXT NOT NULL, thread TEXT NOT NULL, version INTEGER NOT NULL,
                PRIMARY KEY(peer,thread));
              CREATE TABLE IF NOT EXISTS device_workspace_denied (
                peer TEXT NOT NULL, thread TEXT NOT NULL, PRIMARY KEY(peer,thread));
            """)
        self.providers: list[dict[str, Any]] = []
        # The backend reads provider capabilities itself, so model choices work
        # even before the desktop window has synced since a restart.
        self.provider_source: Callable[[], list[dict[str, Any]]] | None = None
        self._providers_read = 0.0
        self._providers_reading = threading.Lock()
        # Each stored thread's place in the room order, by peer, checked against its
        # version, so a full share isn't decrypted whole on every exchange.
        self._room_cache: dict[str, dict[str, tuple[Any, Any, Any]]] = {}
        # Each stored thread's SUMMARY_FIELDS, by peer, with the nonce they were read under.
        self._summaries: dict[str, dict[str, tuple[bytes, dict[str, Any]]]] = {}
        # Threads taken out for room, until the desktop's next exchange or poll hears it.
        self._taken_out: dict[str, list[str]] = {}

    def refresh_providers(self) -> threading.Thread | None:
        """Read provider capabilities on a worker thread; device sessions never wait for it.

        Capability checks can probe local CLIs and must not run on the device event loop.
        """
        source = self.provider_source
        if source is None or (self.providers and time.monotonic() - self._providers_read < 60):
            return None
        if not self._providers_reading.acquire(blocking=False):
            return None

        def read() -> None:
            try:
                self.providers = source()
                self._providers_read = time.monotonic()
            except Exception:  # noqa: BLE001 - keep the last catalog; retry on the next request.
                pass
            finally:
                self._providers_reading.release()

        worker = threading.Thread(target=read, name="device-provider-catalog", daemon=True)
        worker.start()
        return worker

    @_locked
    def enabled(self) -> list[str]:
        return [
            r[0]
            for r in self.db.execute(
                "SELECT w.peer FROM device_workspace_peers w JOIN peers p ON p.device_id=w.peer "
                "WHERE p.state='active'"
            )
        ]

    @_transacted
    def enable(self, peer: str, enabled: bool) -> None:
        self.app._trusted(peer)
        if self.app.registry._row(peer)["role"] != "controller":
            raise PairingError("phone_required")
        if enabled:
            self.db.execute("INSERT OR IGNORE INTO device_workspace_peers VALUES (?)", (peer,))
        else:
            self.db.execute("DELETE FROM device_workspace_peers WHERE peer=?", (peer,))
            for row in self.db.execute(
                "SELECT thread FROM device_workspace_threads WHERE peer=?", (peer,)
            ).fetchall():
                self.app._revoke_thread_tree(peer, row[0])
            self.db.execute("DELETE FROM device_workspace_threads WHERE peer=?", (peer,))
            # Without workspace sharing the phone can't control the desktop either.
            self.app.live.revoke(peer)

    @_transacted
    def deny(self, peer: str, thread: str) -> None:
        self.db.execute(
            "INSERT OR IGNORE INTO device_workspace_denied VALUES (?,?)", (peer, thread)
        )

    @_locked
    def value(self, peer: str, thread: str) -> dict[str, Any] | None:
        row = self.db.execute(
            "SELECT value FROM device_workspace_threads WHERE peer=? AND thread=?", (peer, thread)
        ).fetchone()
        return self.app._decode(peer, row[0]) if row else None

    @_locked
    def summary(self, peer: str, thread: str) -> dict[str, Any] | None:
        """A stored thread's ``SUMMARY_FIELDS``, or None. Callers must not change it.

        The desktop window and the phone each ask about every shared thread every few
        seconds. A thread is only decrypted and decoded again once its stored copy
        changes: each write encrypts under a new random nonce, the first 12 bytes, so
        the same nonce is the same copy, also after a rolled-back transaction.
        """
        kept = self._summaries.setdefault(peer, {})
        row = self.db.execute(
            "SELECT substr(value,1,12) FROM device_workspace_threads WHERE peer=? AND thread=?",
            (peer, thread),
        ).fetchone()
        if row is None:
            kept.pop(thread, None)
            return None
        if thread not in kept or kept[thread][0] != row[0]:
            stored = self.value(peer, thread) or {}
            kept[thread] = (row[0], {key: stored[key] for key in SUMMARY_FIELDS if key in stored})
        return kept[thread][1]

    @_locked
    def forget_peer(self, peer: str) -> None:
        """Drop what is kept in memory about an unpaired phone's threads."""
        for kept in (self._room_cache, self._summaries, self._taken_out):
            kept.pop(peer, None)

    @_transacted
    def put(
        self,
        peer: str,
        thread: str,
        value: dict[str, Any],
        *,
        running: frozenset[str] = frozenset(),
    ) -> list[str]:
        """Store a thread in the phone's share, making room for it when the share is full.

        Returns the desktop IDs of threads taken out for room. ``running`` names
        desktop threads whose turns run in the window, which are never taken out.
        """
        encoded = self.app._encode(peer, value)
        used = self.db.execute(
            "SELECT COALESCE(SUM(LENGTH(value)),0) FROM device_workspace_threads "
            "WHERE peer=? AND thread<>?",
            (peer, thread),
        ).fetchone()[0]
        removed = []
        if used + len(encoded) > HISTORY_SHARE:
            removed = self._make_room(
                peer, thread, value, used + len(encoded) - HISTORY_SHARE, running
            )
        self.db.execute(
            "INSERT OR REPLACE INTO device_workspace_threads VALUES (?,?,?)",
            (peer, thread, encoded),
        )
        self.db.execute(
            "INSERT INTO device_workspace_versions VALUES (?,?,1) ON CONFLICT(peer,thread) "
            "DO UPDATE SET version=version+1",
            (peer, thread),
        )
        return removed

    @staticmethod
    def _room_order(thread: str, value: dict[str, Any]) -> tuple[int, str, str] | None:
        """Where a stored thread stands when the phone's share needs room, oldest first.

        Archived threads go before active ones, each least recently updated first.
        None means the thread always stays: it is pinned or the phone started it.
        """
        meta = {**value.get("metadata", {}), **value.get("organization", {})}
        group = meta.get(
            "mobileGroup",
            "pinned" if meta.get("pinned") else "archived" if meta.get("archived") else "active",
        )
        native = meta.get("id")
        # Only threads this desktop shared by exchange; a paired desktop's own runs stay too.
        shared = isinstance(native, str) and wire_id(native) == thread
        if group == "pinned" or value.get("mobile_created") or not shared:
            return None
        return (0 if group == "archived" else 1, str(meta.get("updatedAt") or ""), thread)

    @_transacted
    def _make_room(
        self,
        peer: str,
        thread: str,
        value: dict[str, Any],
        needed: int,
        running: frozenset[str],
    ) -> list[str]:
        """Take older threads out of the phone's share until ``needed`` bytes are free.

        A thread only makes room by taking out threads that stand below it, so a
        thread taken out can't come straight back and push out another. Nothing is
        taken out unless enough room can be made. A thread taken out loses the
        phone's access and its stored copy, but is not denied, so a later exchange
        brings it back. The desktop's own copy is never touched.
        """
        jobs = self.app.local_chat_jobs
        busy_natives = set(running) | (
            {t["thread_id"] for t in jobs.active_snapshot()} if jobs else set()
        )
        busy_threads = {
            row[0]
            for row in self.db.execute(
                "SELECT DISTINCT thread FROM device_work WHERE peer=? "
                "AND state IN ('accepted','running','cancel_requested')",
                (peer,),
            )
        }

        def stays(order: tuple[int, str, str] | None, native: Any) -> bool:
            return order is None or native in busy_natives or order[2] in busy_threads

        incoming = self._room_order(thread, value)
        incoming_native = value.get("metadata", {}).get("id")
        cache = self._room_cache.setdefault(peer, {})
        seen = set()
        candidates = []
        for other, size, version in self.db.execute(
            "SELECT t.thread, LENGTH(t.value), v.version FROM device_workspace_threads t "
            "LEFT JOIN device_workspace_versions v ON v.peer=t.peer AND v.thread=t.thread "
            "WHERE t.peer=? AND t.thread<>?",
            (peer, thread),
        ).fetchall():
            seen.add(other)
            # Each put bumps the version, so a cached order is current while it matches.
            if cache.get(other, (None,))[0] != version:
                stored = self.value(peer, other) or {}
                cache[other] = (
                    version,
                    self._room_order(other, stored),
                    stored.get("metadata", {}).get("id"),
                )
            _, order, native = cache[other]
            if stays(order, native):
                continue
            if stays(incoming, incoming_native) or order < incoming:
                candidates.append((order, other, size, native))
        for other in set(cache) - seen:
            del cache[other]
        candidates.sort()
        chosen, freed = [], 0
        for _, other, size, native in candidates:
            if freed >= needed:
                break
            chosen.append((other, native))
            freed += size
        if freed < needed:
            raise PairingError("workspace_history_quota")
        for other, _ in chosen:
            # Only this thread's own grant: threads the phone started from it stay.
            self.db.execute("DELETE FROM device_grants WHERE peer=? AND thread=?", (peer, other))
            self.db.execute(
                "DELETE FROM device_workspace_threads WHERE peer=? AND thread=?", (peer, other)
            )
            cache.pop(other, None)
        removed = [native for _, native in chosen]
        self._taken_out.setdefault(peer, []).extend(removed)
        return removed

    @_locked
    def taken_out(self, peer: str) -> list[str]:
        """Desktop IDs of threads taken out for room since the desktop last asked."""
        return self._taken_out.pop(peer, [])

    @_locked
    def sync_token(self, peer: str, thread: str) -> str:
        version = self.db.execute(
            "SELECT version FROM device_workspace_versions WHERE peer=? AND thread=?",
            (peer, thread),
        ).fetchone()
        last = self.db.execute(
            "SELECT COALESCE(MAX(rowid),0) FROM device_work WHERE peer=? AND thread=?",
            (peer, thread),
        ).fetchone()[0]
        grant = self.db.execute(
            "SELECT 1 FROM device_grants WHERE peer=? AND thread=?", (peer, thread)
        ).fetchone()
        turns = self.local_turns(peer, thread)
        journal = hashlib.sha256(json.dumps(turns).encode()).hexdigest()
        return f"{version[0] if version else 0}:{last}:{bool(grant)}:{journal}"

    @_locked
    def local_turns(self, peer: str, thread: str) -> list[dict[str, Any]]:
        native = (self.summary(peer, thread) or {}).get("metadata", {}).get("id")
        jobs = self.app.local_chat_jobs
        return [
            {
                "request": row["request"],
                "turn": row["turn"],
                "state": row["state"],
                "revision": jobs.revision(native, row["turn"]) if jobs and native else "",
            }
            for row in self.db.execute(
                "SELECT request,turn,state FROM device_work WHERE peer=? AND thread=? "
                "ORDER BY rowid DESC",
                (peer, thread),
            ).fetchall()[::-1]
        ]

    @_locked
    def desktop_messages(self, peer: str, thread: str) -> list[dict[str, Any]]:
        from gofer.ui.device_transcript import project_device_turn

        messages = self.messages(peer, thread)
        value = self.value(peer, thread)
        native = (value or {}).get("metadata", {}).get("id")
        jobs = self.app.local_chat_jobs
        for turn in self.local_turns(peer, thread):
            request = turn["request"]
            for index, message in enumerate(messages):
                if message["id"] == request:
                    messages[index] = {**message, "origin": "phone"}
            if not jobs or not native or not any(m["id"] == request for m in messages):
                continue
            events = jobs.snapshot(native, turn["turn"])
            projected = [
                m
                for m in project_device_turn(request, events, turn["state"])
                if m["id"] not in set((value or {}).get("removed_ids", []))
            ]
            if not projected:
                continue
            replacements = {m["id"] for m in projected}
            messages = [m for m in messages if m["id"] not in replacements]
            index = next(
                (i + 1 for i, m in enumerate(messages) if m["id"] == request), len(messages)
            )
            messages[index:index] = projected
        return messages

    @_transacted
    def exchange(
        self,
        peer: str,
        metadata: dict[str, Any],
        messages: list[dict[str, Any]],
        context: dict[str, Any],
        revision: int | None,
        running: frozenset[str] = frozenset(),
    ) -> dict[str, Any]:
        """Local authenticated API only. Project path grants are checked by the server.

        ``running`` names the desktop threads running in the window, which stay on
        the phone when it needs room. The answer's ``removed_threads`` names threads
        taken out for room, which the window sends again once they change.
        """
        self.app._trusted(peer)
        if peer not in self.enabled():
            raise PairingError("workspace_sharing_disabled")
        native = metadata.get("id")
        if not isinstance(native, str) or not native or len(native) > 160:
            raise PairingError("invalid_desktop_thread")
        thread = wire_id(native)
        if self.db.execute(
            "SELECT 1 FROM device_workspace_denied WHERE peer=? AND thread=?", (peer, thread)
        ).fetchone():
            return {"revoked": True}
        old = self.value(peer, thread)
        if old and (old.get("delete_requested") or revision != old["revision"]):
            return self.export(peer, thread)
        if len(messages) > 10000 or len(json.dumps(messages).encode()) > 8 * 1024 * 1024:
            # One thread over its own limit, which must not pause the phone's other threads.
            raise PairingError("workspace_thread_too_large")
        clean = []
        for index, message in enumerate(messages):
            if message.get("role") not in {"user", "assistant", "system"} or not isinstance(
                message.get("body"), str
            ):
                continue
            clean.append(
                {
                    "id": str(message.get("id", f"legacy-{index}"))[:160],
                    "role": message["role"],
                    "body": message["body"],
                    **presentation(message, bounded=False),
                    # Kept so phone history can leave it out; never sent to the phone.
                    **({"kind": message["kind"]} if message.get("kind") in HIDDEN_KINDS else {}),
                    **(
                        {"attachments": attachments(message, desktop=True)}
                        if message.get("attachments")
                        else {}
                    ),
                }
            )
        context = {
            **context,
            "desktop_thread_id": native,
            "allow_thread_create": bool(context.get("project_path")),
            "revision": (old or {}).get("revision", 0) + 1,
        }
        forked = metadata.get("forkedFromThreadId")
        if isinstance(forked, str) and 0 < len(forked) <= 160:
            # Phone turns in a fork copy the parent's provider session, as the
            # desktop's own turns do, until the fork has a session of its own.
            context["forked_from"] = forked
        current = self.db.execute(
            "SELECT context FROM device_grants WHERE peer=? AND thread=?", (peer, thread)
        ).fetchone()
        if current:
            previous = self.app._decode(peer, current[0])
            if previous.get("parent_thread"):
                context["parent_thread"] = previous["parent_thread"]
                context["allow_thread_create"] = False
            changed = any(
                previous.get(k) != context.get(k)
                for k in ("project_path", "permission_mode", "workflow", "project_identity")
            )
            if changed and not context.get("desktop_parity"):
                self.app._revoke_thread_tree(peer, thread)
        self.db.execute(
            "INSERT OR REPLACE INTO device_grants VALUES (?,?,?)",
            (peer, thread, self.app._encode(peer, context)),
        )
        sent = {m["id"] for m in clean}
        removed = set((old or {}).get("removed_ids", []))
        # A phone edit cut the thread at replace_from. Until the renderer's copy no
        # longer has that message, the messages the edit removed stay removed.
        cut = (old or {}).get("replace_from")
        kept_cut = cut in sent
        value = {
            "metadata": metadata,
            "messages": clean,
            "revision": context["revision"],
            "removed_ids": sorted(
                ((removed | {m["id"] for m in (old or {}).get("messages", [])}) - sent)
                | (removed & sent if kept_cut else set())
            ),
        }
        if kept_cut:
            value["replace_from"] = cut
        self.put(peer, thread, value, running=running)
        result = self.export(peer, thread)
        taken = self.taken_out(peer)
        return {**result, "removed_threads": taken} if taken else result

    @_transacted
    def remove(self, peer: str, thread: str) -> None:
        self.app._trusted(peer)
        if peer not in self.enabled():
            raise PairingError("workspace_sharing_disabled")
        if self.value(peer, thread) is not None:
            self.deny(peer, thread)
            self.app._revoke_thread_tree(peer, thread)
            self.db.execute(
                "DELETE FROM device_workspace_threads WHERE peer=? AND thread=?", (peer, thread)
            )

    @_locked
    def export(self, peer: str, thread: str) -> dict[str, Any]:
        value = self.value(peer, thread)
        if value is None:
            return {}
        grant = self.db.execute(
            "SELECT context FROM device_grants WHERE peer=? AND thread=?", (peer, thread)
        ).fetchone()
        if grant is None:
            return {"revoked": True}
        context = self.app._decode(peer, grant[0])
        return {
            "thread_id": thread,
            "sync_token": self.sync_token(peer, thread),
            "mobile_created": value.get("mobile_created", False),
            "revision": value["revision"],
            "base_metadata": value["metadata"],
            "context_modified": value.get("context_modified", False),
            "organization_modified": bool(value.get("organization")),
            "title_modified": "auto_title" in value,
            "delete_requested": value.get("delete_requested", False),
            "purge_requested": value.get("purge_requested", False),
            # A phone edit replaced the thread from this message: the renderer drops it
            # and every later message before merging these.
            **({"replace_from": value["replace_from"]} if value.get("replace_from") else {}),
            "metadata": {
                **value["metadata"],
                **value.get("organization", {}),
                **({"title": value["auto_title"]} if "auto_title" in value else {}),
                "provider": context["provider"],
                "model": context["model"],
                **(
                    {
                        "effort": context.get("effort"),
                        "permissionsByProvider": context.get("provider_permissions", {}),
                        "accountsByProvider": context.get("provider_accounts", {}),
                        "projectRoot": context.get("project_path")
                        if context.get("project_id")
                        else "",
                        "projectName": context.get("project_name", "Global")
                        if context.get("project_id")
                        else "Global",
                        "scopeMode": context.get("scope_mode", "project"),
                        **(
                            {"resources": (context.get("workflow") or {}).get("remResources")}
                            if value.get("resources_modified")
                            else {}
                        ),
                    }
                    if context.get("desktop_parity")
                    else {}
                ),
            },
            "messages": self.desktop_messages(peer, thread),
            "active_turn": next(
                (t["turn"] for t in self.local_turns(peer, thread) if t["state"] == "running"), None
            ),
            "running": any(
                t["state"] in {"accepted", "running", "cancel_requested"}
                for t in self.local_turns(peer, thread)
            ),
        }

    @_locked
    def messages(
        self,
        peer: str,
        thread: str,
        *,
        for_dispatch: bool = False,
        through_request: str | None = None,
    ) -> list[dict[str, Any]]:
        value = self.value(peer, thread)
        removed = set((value or {}).get("removed_ids", []))
        if for_dispatch:
            removed.update(
                row[0]
                for row in self.db.execute(
                    "SELECT request FROM device_work WHERE peer=? AND thread=? "
                    "AND state='accepted'",
                    (peer, thread),
                )
            )
        if through_request is not None:
            future = [
                row[0]
                for row in self.db.execute(
                    "SELECT request FROM device_work WHERE peer=? AND thread=? AND rowid > "
                    "(SELECT rowid FROM device_work WHERE peer=? AND request=?)",
                    (peer, thread, peer, through_request),
                )
            ]
            removed.update(future)
            removed.update("reply-" + identifier for identifier in future)
        result = {m["id"]: m for m in (value or {}).get("messages", []) if m["id"] not in removed}
        for row in self.db.execute(
            "SELECT request,event,state FROM device_work WHERE peer=? AND thread=? ORDER BY rowid",
            (peer, thread),
        ):
            if for_dispatch and row["state"] == "accepted":
                continue
            event = self.app._decode(peer, row["event"])
            identifier = row["request"]
            if identifier not in removed:
                result.setdefault(
                    identifier,
                    {"id": identifier, "role": "user", "body": event["payload"].get("text", "")},
                )
            if identifier in result:
                stored = self.db.execute(
                    "SELECT value FROM device_message_attachments WHERE peer=? AND request=?",
                    (peer, identifier),
                ).fetchone()
                if stored:
                    result[identifier] = {**result[identifier], **self.app._decode(peer, stored[0])}
                elif event["payload"].get("attachment_ids") and not result[identifier].get(
                    "attachments"
                ):
                    # Upgrade older accepted turns while their verified offers still exist.
                    recovered = []
                    for file_id in event["payload"]["attachment_ids"]:
                        try:
                            offer = self.app.files.metadata(peer, thread, file_id)
                            recovered.append(
                                {
                                    "id": file_id,
                                    "name": offer["name"],
                                    "size": offer["size"],
                                    "mime": offer["mime"],
                                }
                            )
                        except PairingError:
                            recovered.append(
                                {
                                    "id": file_id,
                                    "name": "Attachment",
                                    "size": 0,
                                    "mime": "application/octet-stream",
                                }
                            )
                    result[identifier] = {**result[identifier], "attachments": recovered}
            answer = self.db.execute(
                "SELECT result FROM device_transcript WHERE peer=? AND request=?",
                (peer, identifier),
            ).fetchone()
            if answer and "reply-" + identifier not in removed:
                result.setdefault(
                    "reply-" + identifier,
                    {
                        "id": "reply-" + identifier,
                        "role": "assistant",
                        "body": self.app._decode(peer, answer[0])["text"],
                    },
                )
        return [
            message
            for message in result.values()
            if not for_dispatch or message.get("kind") not in {"thought", "turn-summary", "error"}
        ]

    @_transacted
    def name_from_message(self, peer: str, thread: str, text: str) -> None:
        value = self.value(peer, thread)
        if not text.strip():
            return
        if not value or value.get("auto_title") or value["metadata"].get("title") != "New thread":
            return
        trimmed = text.strip()
        title = " ".join(trimmed.split()[:8])
        title = (title + "..." if len(title) < len(trimmed) else title) or "New thread"
        value["auto_title"] = title[:160]
        value["revision"] += 1
        self.put(peer, thread, value)
        row = self.db.execute(
            "SELECT context FROM device_grants WHERE peer=? AND thread=?", (peer, thread)
        ).fetchone()
        context = self.app._decode(peer, row[0])
        context.update(title=title[:160], revision=value["revision"])
        self.db.execute(
            "UPDATE device_grants SET context=? WHERE peer=? AND thread=?",
            (self.app._encode(peer, context), peer, thread),
        )

    @_locked
    def catalog(self, peer: str, fingerprints: bool = False) -> dict[str, Any]:
        """The projects and providers this peer's grants cover; never a path.

        With ``fingerprints`` (a paired desktop asks, gofer.devices.application) each
        project also has its repository fingerprint, or null when its folder isn't a
        git repository, and the providers are only those the grants allow. A project
        whose folder is still being read has no fingerprint field yet. Phones never
        ask, so their answer keeps the shared schema.
        """
        from gofer.core import repository_fingerprint

        self.refresh_providers()
        projects: dict[str, dict[str, Any]] = {}
        roots: dict[str, str] = {}
        allowed: set[str] = set()
        for row in self.db.execute("SELECT context FROM device_grants WHERE peer=?", (peer,)):
            context = self.app._decode(peer, row[0])
            for project in context.get("projects", []):
                projects[project["id"]] = {"id": project["id"], "name": project["name"][:160]}
                if project.get("root"):
                    roots[project["id"]] = project["root"]
            if context.get("project_id"):
                projects[context["project_id"]] = {
                    "id": context["project_id"],
                    "name": context.get("project_name", context.get("title", "Project"))[:160],
                }
                if context.get("project_path"):
                    roots[context["project_id"]] = context["project_path"]
            permissions = context.get("provider_permissions")
            if isinstance(permissions, dict):
                allowed.update(str(p) for p in permissions)
            elif context.get("provider"):
                allowed.add(str(context["provider"]))
        listed = list(projects.values())[:100]
        providers = self.providers
        if fingerprints:
            for project in listed:
                value = repository_fingerprint.known(roots.get(project["id"]))
                if value != repository_fingerprint.PENDING:
                    project["fingerprint"] = value
            capable = {p["id"]: p for p in self.providers}
            providers = [capable.get(p, {"id": p, "models": []}) for p in sorted(allowed)][:32]
        return {
            "revision": 1,
            "projects": listed,
            "resources": [],
            "providers": providers,
        }

    @_transacted
    def handle(self, peer: str, event: dict[str, Any]) -> list[dict[str, Any]] | None:
        kind, payload, thread = event["type"], event["payload"], event["thread_id"]
        if kind == "catalog.request":
            # Only desktops ask for fingerprints; a phone's answer keeps the shared schema.
            asked = (
                payload.get("fingerprints") is True
                and self.app.registry._row(peer)["role"] == "desktop"
            )
            snapshot = self.catalog(peer, fingerprints=asked)
            return [self.app._emit(peer, event, "catalog.snapshot", snapshot)]
        if kind == "thread.search.request":
            return [
                self.app._emit(peer, event, "thread.search.snapshot", self.search(peer, payload))
            ]
        if kind not in {
            "thread.history.request",
            "thread.context.update",
            "thread.manage",
            "thread.edit",
            "thread.fork",
        }:
            return None
        row = self.db.execute(
            "SELECT context FROM device_grants WHERE peer=? AND thread=?", (peer, thread)
        ).fetchone()

        def reject(code: str, detail: str) -> list[dict[str, Any]]:
            return [
                self.app._emit(
                    peer, event, "error", {"code": code, "retryable": False, "detail": detail}
                )
            ]

        if row is None:
            return reject("unauthorized", "Thread access was revoked on desktop.")
        context = self.app._decode(peer, row[0])
        if kind in {"thread.edit", "thread.fork"}:
            from gofer.devices import thread_edits

            return (thread_edits.edit if kind == "thread.edit" else thread_edits.fork)(
                self, peer, event, context
            )
        if kind == "thread.history.request":
            # Split long messages deterministically. Pages remain under the TLS record bound.
            parts = []
            rich = payload.get("include_presentation", False)
            history = self.desktop_messages(peer, thread) if rich else self.messages(peer, thread)
            # Hidden context (compaction memory, continuation notes) stays in the stored copy
            # for providers but is not part of the conversation, as on the desktop. Leaving it
            # out before paging keeps page indexes stable and keeps it from splitting thoughts.
            history = [m for m in history if m.get("kind") not in HIDDEN_KINDS]
            for message in history:
                body = message["body"]
                for offset in range(0, max(1, len(body)), 4000):
                    parts.append(
                        {
                            "id": message["id"]
                            if message["role"] == "user" and offset == 0
                            else str(
                                uuid5(
                                    NAMESPACE_URL,
                                    "raticode-message:" + message["id"] + ":" + str(offset),
                                )
                            ),
                            "role": message["role"],
                            "text": body[offset : offset + 4000],
                            **(
                                {
                                    "source_id": message["id"],
                                    "offset": offset,
                                    "presentation": presentation(message),
                                    "attachments": attachments(message) if offset == 0 else [],
                                }
                                if rich
                                else {}
                            ),
                        }
                    )
            end = min(
                payload.get("before") if payload.get("before") is not None else len(parts),
                len(parts),
            )
            if payload.get("message_id"):
                target = next(
                    (i for i, part in enumerate(parts) if part["id"] == payload["message_id"]), None
                )
                if target is not None:
                    end = target + 1
            start = end
            used = 0
            while start > 0 and end - start < payload.get("limit", 40):
                size = len(json.dumps(parts[start - 1]).encode())
                if used + size > 45000:
                    break
                used += size
                start -= 1
            return [
                self.app._emit(
                    peer,
                    event,
                    "thread.history.snapshot",
                    {
                        "messages": parts[start:end],
                        "before": start,
                        "has_more": start > 0,
                        **({"total": len(parts)} if rich else {}),
                        **(
                            {
                                "resources": resource_options(context),
                                "resource_ids": self.enabled_resources(context),
                            }
                            if rich and context.get("desktop_parity")
                            else {}
                        ),
                    },
                )
            ]
        # Read state never conflicts with settings or placement, so marking a thread
        # read or unread neither needs the current revision nor changes it.
        reading = kind == "thread.manage" and payload["action"] in {"read", "unread"}
        if not reading and payload["expected_revision"] != context.get("revision", 1):
            return reject("conflict", "Thread settings changed. Refresh and choose again.")
        previous_context = context
        value = self.value(peer, thread)
        if value and value.get("delete_requested"):
            return reject(
                "conflict", "Deletion is waiting for the desktop archive. Try again shortly."
            )
        if kind == "thread.manage":
            if not value or peer not in self.enabled():
                return reject("unauthorized", "Only shared desktop threads can be organized here.")
            action = payload["action"]
            stamp = datetime.fromtimestamp(self.app.registry.clock(), UTC).isoformat()
            previous = value.get("organization", {})
            # Read state is kept apart from placement so either change leaves the other.
            read_state = {k: previous[k] for k in ("unread", "readAt") if k in previous}
            if action in {"delete", "delete_permanently"}:
                value["delete_requested"] = True
                # The desktop also removes the thread's conversation archive copy.
                if action == "delete_permanently":
                    value["purge_requested"] = True
            elif reading:
                read_state = (
                    {"unread": False, "readAt": stamp} if action == "read" else {"unread": True}
                )
                placement = {k: v for k, v in previous.items() if k not in ("unread", "readAt")}
                value["organization"] = {**placement, **read_state}
            else:
                if action == "archive":
                    # Archiving is a decision about the thread, so it counts as reading it.
                    read_state = {"unread": False, "readAt": stamp}
                value["organization"] = {
                    "pinned": action == "pin",
                    "archived": action == "archive",
                    "mobileGroup": "pinned"
                    if action == "pin"
                    else "archived"
                    if action == "archive"
                    else "active",
                    "updatedAt": stamp,
                    **read_state,
                }
            if not reading:
                context = {**context, "revision": context.get("revision", 1) + 1}
            value["revision"] = context.get("revision", 1)
            self.put(peer, thread, value)
        else:
            try:
                context = self.configure_context(context, payload)
            except (ValueError, OSError) as exc:
                return reject("invalid_request", str(exc))
        self.db.execute(
            "INSERT OR REPLACE INTO device_grants VALUES (?,?,?)",
            (peer, thread, self.app._encode(peer, context)),
        )
        value = self.value(peer, thread)
        if value:
            changed = (
                kind == "thread.context.update"
                and payload.get("set_resources") is True
                and sorted(payload["resource_ids"])
                != sorted(self.enabled_resources(previous_context))
            )
            if changed:
                value["resources_modified"] = True
            value["revision"] = context["revision"]
            if kind == "thread.context.update":
                value["context_modified"] = True
            self.put(peer, thread, value)
        return [
            self.app._emit(peer, event, "thread.snapshot", self.snapshot(peer, thread, context))
        ]

    def snapshot(self, peer: str, thread: str, context: dict[str, Any]) -> dict[str, Any]:
        """A thread.snapshot payload for a change the phone asked for."""
        result = {
            k: context.get(k, [] if k == "resource_ids" else None)
            for k in ("title", "project_id", "resource_ids", "provider", "model", "revision")
        }
        result.update(self.details(peer, thread, context, resources=True))
        return result

    @_locked
    def busy(self, peer: str, thread: str, context: dict[str, Any]) -> bool:
        """Whether a phone turn is queued or running here, or a desktop turn runs on it."""
        if self.db.execute(
            "SELECT 1 FROM device_work WHERE peer=? AND thread=? "
            "AND state IN ('accepted','running','cancel_requested') LIMIT 1",
            (peer, thread),
        ).fetchone():
            return True
        jobs = self.app.local_chat_jobs
        return bool(jobs) and any(
            t["thread_id"] == context.get("desktop_thread_id") for t in jobs.active_snapshot()
        )

    @staticmethod
    def enabled_resources(context: dict[str, Any]) -> list[str]:
        if not context.get("desktop_parity"):
            return list(context.get("resource_ids", []))
        return [o["id"] for o in resource_options(context) if o["enabled"]]

    def configure_context(self, context: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        # Older phones always send their last resource IDs. Only an explicit choice
        # changes resources, so a stale list can never turn tools off.
        if payload.get("set_resources"):
            if not context.get("desktop_parity"):
                raise ValueError("This conversation uses a scoped desktop grant.")
            context = apply_resource_selection(context, payload["resource_ids"])
        elif not context.get("desktop_parity") and payload["resource_ids"] != context.get(
            "resource_ids", []
        ):
            raise ValueError("Refresh this thread's resource selection on desktop.")
        if payload["project_id"] != context.get("project_id") or (
            payload["project_id"] is None
            and context.get("desktop_parity")
            and context.get("scope_mode") != "global"
        ):
            try:
                context = self.scope_context(context, payload["project_id"])
            except (ValueError, OSError):
                raise ValueError(
                    "This project is no longer open on desktop. Refresh and choose again."
                )
        provider, model = payload["provider"], payload["model"]
        self.refresh_providers()
        if not any(p["id"] == provider and model in p["models"] for p in self.providers) and (
            provider,
            model,
        ) != (context["provider"], context["model"]):
            raise ValueError("This model is unavailable on desktop.")
        permissions = context.get(
            "provider_permissions", {context["provider"]: context.get("permission_mode")}
        )
        if provider not in permissions:
            raise ValueError("Allow this provider on desktop first.")
        effort = payload.get("effort", context.get("effort"))
        if (
            "effort" in payload
            and effort not in (None, "", "cli-default")
            and (effort, provider, model)
            != (context.get("effort"), context["provider"], context["model"])
        ):
            capability = next((p for p in self.providers if p["id"] == provider), {})
            if effort not in capability.get("efforts", {}).get(model, []):
                raise ValueError("This effort is unavailable for the selected model.")
        mode = payload.get("permission_mode", permissions[provider])
        if mode != permissions[provider]:
            from gofer.core.provider_permissions import provider_permission_args

            if not context.get("desktop_parity"):
                raise ValueError("This conversation uses a scoped desktop grant.")
            try:
                provider_permission_args(provider, mode)
            except ValueError:
                raise ValueError("This provider does not support that permission mode.")
        permissions = {**permissions, provider: mode}
        accounts = dict(context.get("provider_accounts") or {})
        if "account" in payload:
            # The phone's Account menu: "" follows Rem's setting, "@default" is the
            # default sign-in, anything else names one of the provider's accounts.
            accounts = self.thread_account_choice(
                accounts, provider, payload["account"], getattr(self.app.remote, "data_dir", None)
            )
        context = {
            **context,
            "provider_accounts": accounts,
            "provider_permissions": permissions,
            "effort": effort,
            "provider": provider,
            "model": model,
            "permission_mode": permissions[provider],
            "revision": context.get("revision", 1) + 1,
        }
        return context

    @staticmethod
    def thread_account_choice(
        accounts: dict[str, str], provider: str, choice: Any, data_dir: Any = None
    ) -> dict[str, str]:
        from gofer.core.provider_accounts import NEEDS_SIGN_IN, account_status, list_accounts
        from gofer.ui.rem_provider_accounts import DEFAULT_SIGN_IN, valid_thread_choice

        if not valid_thread_choice(choice):
            raise ValueError("Choose an account from the list.")
        if choice in {"", DEFAULT_SIGN_IN}:
            pass
        else:
            found = list_accounts(data_dir, provider).get(choice)
            if found is None:
                raise ValueError("This account is no longer on desktop. Refresh and choose again.")
            if account_status(found, data_dir=data_dir).get("state") == NEEDS_SIGN_IN:
                raise ValueError("Sign in to this account on desktop first.")
        accounts = {k: v for k, v in accounts.items() if k != provider}
        if choice:
            accounts[provider] = choice
        return accounts

    @_locked
    def details(
        self,
        peer: str,
        thread: str,
        context: dict[str, Any],
        *,
        resources: bool = False,
        activity: bool = False,
    ) -> dict[str, Any]:
        stored = self.summary(peer, thread)
        value = stored or {}
        meta = {**value.get("metadata", {}), **value.get("organization", {})}
        running = self.busy(peer, thread, context)
        return {
            **(
                {
                    **({"resources": resource_options(context)} if resources else {}),
                    "resource_ids": self.enabled_resources(context),
                }
                if context.get("desktop_parity")
                else {}
            ),
            "can_manage": stored is not None and peer in self.enabled(),
            "delete_pending": value.get("delete_requested", False),
            "effort": context.get("effort") or "",
            "permission_mode": context.get("permission_mode") or "",
            "running": running,
            "group": meta.get(
                "mobileGroup",
                "pinned"
                if meta.get("pinned")
                else "archived"
                if meta.get("archived")
                else "active",
            ),
            "updated_at": str(meta.get("updatedAt") or "")[:80],
            # Only phones that ask receive these; older phones reject unknown fields.
            **(
                {
                    "unread": meta.get("unread") is True,
                    "read_at": str(meta.get("readAt") or "")[:80],
                }
                if activity
                else {}
            ),
        }

    def scope_context(self, context: dict[str, Any], identifier: str | None) -> dict[str, Any]:
        from gofer.ui.device_chat import validate_context

        if not context.get("desktop_parity"):
            raise ValueError("desktop_scope_required")
        projects = context.get("projects", [])
        selected = next((p for p in projects if p["id"] == identifier), None)
        if identifier is not None and selected is None:
            raise ValueError("project_not_open")
        selected = selected or next(iter(projects), None)
        if selected is None:
            raise ValueError("open_project_required")
        workflow = dict(context.get("workflow") or {})
        workflow["remThreads"] = {**workflow.get("remThreads", {}), "global": identifier is None}
        return validate_context(
            {
                **context,
                "project_id": identifier,
                "project_path": selected["root"],
                "project_identity": selected["identity"],
                "project_name": selected["name"] if identifier else "Global",
                "scope_mode": "project" if identifier else "global",
                "workflow": workflow,
            }
        )

    @_transacted
    def select_project(self, peer: str, thread: str, root: str) -> None:
        row = self.db.execute(
            "SELECT context FROM device_grants WHERE peer=? AND thread=?", (peer, thread)
        ).fetchone()
        if row is None:
            raise ValueError("thread_revoked")
        context = self.app._decode(peer, row[0])
        identifier = next((p["id"] for p in context.get("projects", []) if p["root"] == root), None)
        if identifier is None:
            raise ValueError("project_not_open")
        context = self.scope_context(context, identifier)
        context["revision"] = context.get("revision", 1) + 1
        self.db.execute(
            "UPDATE device_grants SET context=? WHERE peer=? AND thread=?",
            (self.app._encode(peer, context), peer, thread),
        )
        value = self.value(peer, thread)
        if value:
            value.update(revision=context["revision"], context_modified=True)
            self.put(peer, thread, value)

    @_locked
    def search(self, peer: str, payload: dict[str, Any]) -> dict[str, Any]:
        def normalize(text: str) -> str:
            return unicodedata.normalize("NFKC", text).lower()

        needle = normalize(payload["query"]).strip()
        matches = []
        if needle:
            for row in self.db.execute(
                "SELECT thread,context FROM device_grants WHERE peer=?", (peer,)
            ):
                context = self.app._decode(peer, row["context"])
                title = context.get("title", "Remote Rem")
                match = (
                    {
                        "thread_id": row["thread"],
                        "title": title,
                        "snippet": "Title match",
                        "message_id": None,
                    }
                    if needle in normalize(title)
                    else None
                )
                for message in self.messages(peer, row["thread"]):
                    body = message["body"]
                    position = normalize(body).find(needle)
                    if position >= 0:
                        offset = position // 4000 * 4000
                        identifier = (
                            message["id"]
                            if message["role"] == "user" and offset == 0
                            else str(
                                uuid5(
                                    NAMESPACE_URL,
                                    "raticode-message:" + message["id"] + ":" + str(offset),
                                )
                            )
                        )
                        match = {
                            "thread_id": row["thread"],
                            "title": title,
                            "snippet": body[max(0, position - 45) : position + len(needle) + 100][
                                :500
                            ],
                            "message_id": identifier,
                        }
                        break
                if match:
                    value = self.value(peer, row["thread"]) or {}
                    matches.append((str(value.get("metadata", {}).get("updatedAt", "")), match))
        matches.sort(key=lambda item: item[0], reverse=True)
        offset = payload.get("offset", 0)
        page = [m for _, m in matches[offset : offset + 30]]
        return {
            "query": payload["query"],
            "offset": offset,
            "results": page,
            "has_more": len(matches) > offset + len(page),
        }
