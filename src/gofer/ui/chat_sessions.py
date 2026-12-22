"""Rem-owned references to provider-native conversations, never copied transcripts.

Each completed message resumes an explicit native ID. Provider tools retain their
own history and compaction. Session references survive desktop/backend restarts.
"""

from __future__ import annotations

import inspect
import json
import re
import sqlite3
import uuid
from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass, field
from functools import wraps
from hashlib import sha256
from pathlib import Path
from typing import Any, ParamSpec

import anyio

from gofer.core.prompt_envelope import prompt_envelope
from gofer.core.provider_groups import NATIVE_FORK_PROVIDERS
from gofer.utils.atomic_output import atomic_binary_output, mkdir_without_links, open_binary_input
from gofer.utils.paths import get_data_dir

P = ParamSpec("P")
# The token totals a Codex thread reported at its last turn (usage.thread_usage_totals).
# Codex reports a resumed turn's usage with them included, so the next turn takes them off.
CODEX_THREAD_TOTALS = "codexThreadTotals"
RECOVERY_DELAYS = (1.0, 3.0)
RECOVERY_PROMPT = (
    "Your previous response was interrupted by a provider error. Continue the original task "
    "in this same session. Inspect the current files and completed actions before doing more "
    "work, avoid repeating completed edits or external actions, and finish the user's request."
)


class ResendRequired(ValueError):
    """The provider session refused this turn; the user fixes it by editing and resending.

    A ValueError still, so callers that catch ValueError keep working. Callers that log
    can tell it from a fault: it needs a warning naming the turn, not a traceback.
    """


def _recoverable(provider: str, event: dict[str, Any]) -> bool:
    # Start with the observed Cursor failure only. Never infer transient failures
    # from damaged wire records, authentication failures, or arbitrary tool text.
    return (
        provider == "cursor"
        and event.get("type") == "error"
        and event.get("errorKind") == "provider"
        and not event.get("parseError")
        and str(event.get("error", "")).strip().lower() == "provider emitted malformed json content"
    )


async def _recovery_delay(delay: float, cancel: Any) -> bool:
    deadline = anyio.current_time() + delay
    while anyio.current_time() < deadline:
        if cancel is not None and cancel.is_set():
            return False
        await anyio.sleep(min(0.05, max(0, deadline - anyio.current_time())))
    return cancel is None or not cancel.is_set()


def _never_started(provider: str, terminal: dict[str, Any]) -> bool:
    """Whether a turn that ended without a native ID never had a provider session.

    Then nothing can be lost or done twice, and the next turn starts a new session in
    the same thread with the whole history. A turn that answered, or failed after the
    provider wrote output, may have done work in a session Rem can't name, so its
    next turn waits for an explicit resend instead.
    """
    if terminal.get("type") != "error":
        return False
    # Codex names its thread (thread.started) before it reads the prompt or does any
    # work, so a Codex turn without a thread ID never had a thread.
    return provider.split("@", 1)[0] == "codex" or terminal.get("noProviderOutput") is True


def session_key(provider: str, profile: Any = None) -> str:
    """The saved-session key: the provider, plus the Claude Code account when there is one."""
    return f"{provider}@{profile}" if isinstance(profile, str) and profile else provider


def _digest(value: Any) -> str:
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _valid_native_id(native: Any) -> bool:
    return (
        isinstance(native, str)
        and bool(native)
        and not native.startswith("-")
        and "\0" not in native
        and len(native) <= 512
        and not any(c.isspace() for c in native)
    )


@dataclass
class ChatSession:
    root: Path
    state: dict[str, Any]
    users: list[str]
    resumed: bool
    document: dict[str, Any]
    handoff: bool = False
    pending: dict[str, Any] = field(default_factory=dict)

    def save(self) -> None:
        self.document["sessions"][self.state["provider"]] = self.state
        with atomic_binary_output(self.root / "session.json") as output:
            output.write(json.dumps(self.document).encode())

    @property
    def native_id(self) -> str | None:
        return self.state.get("nativeId")

    @property
    def fork_from(self) -> str | None:
        """The parent thread's native session to copy on this thread's first turn."""
        return None if self.native_id else self.state.get("forkFrom")

    def prompt(self, instructions: str, context: str, request: str) -> str:
        self.pending.update(instructions=_digest(instructions), context=_digest(context))
        if self.resumed:
            if self.state.get("instructions") == self.pending["instructions"]:
                instructions = ""
            if self.state.get("context") == self.pending["context"]:
                context = ""
        return prompt_envelope(instructions=instructions, context=context, request=request)

    def observe(self, event: dict[str, Any]) -> None:
        native = event.get("sessionId")
        if not isinstance(native, str) or not native:
            return
        if not _valid_native_id(native):
            raise ValueError("Provider returned an invalid native session identity")
        if self.native_id and native != self.native_id:
            raise ValueError("Provider changed native session identity while resuming Rem")
        updated = {**self.state, **self.pending, "nativeId": native, "users": self.users}
        updated.pop("forkFrom", None)
        if updated == self.state and self.document.get("lastProvider") == self.state["provider"]:
            return
        self.state = updated
        self.state.pop("deliveryUncertain", None)
        self.document["lastProvider"] = self.state["provider"]
        self.save()


def _fork_source(
    root: Path, options: dict[str, Any], provider: str, project: str, users: list[str]
) -> dict[str, Any] | None:
    """Plan a native copy of the parent thread's session for a forked thread.

    Only when the parent session saw exactly the fork's history and nothing
    after it. A fork from an earlier message or another provider re-sends history.
    """
    parent = options.get("fork_from")
    if (
        provider.split("@", 1)[0] not in NATIVE_FORK_PROVIDERS
        or not isinstance(parent, str)
        or not parent
    ):
        return None
    try:
        with open_binary_input(root.parent / _digest(parent) / "session.json") as source:
            document = json.load(source)
    except (OSError, ValueError):
        return None
    if not isinstance(document, dict) or document.get("version") != 2:
        return None
    saved = (document.get("sessions") or {}).get(provider)
    if document.get("lastProvider") != provider or not isinstance(saved, dict):
        return None
    previous = saved.get("users")
    if (
        saved.get("project") != project
        or saved.get("deliveryUncertain")
        or not _valid_native_id(saved.get("nativeId"))
        or not isinstance(previous, list)
        or not previous
        or len(users) <= len(previous)
        or users[: len(previous)] != previous
    ):
        return None
    return {
        "provider": provider,
        "project": project,
        "generation": uuid.uuid4().hex,
        "forkFrom": saved["nativeId"],
        "users": previous,
        # A fork starts with the parent thread's totals, as a resumed thread does.
        **{
            key: saved[key]
            for key in ("instructions", "context", CODEX_THREAD_TOTALS)
            if key in saved
        },
    }


def _plan(root: Path, options: dict[str, Any]) -> tuple[ChatSession, list[dict[str, Any]]]:
    messages = options["messages"]
    # Each Claude Code account keeps its own sessions in its own folder, so a
    # thread's session belongs to the provider and the account together. Moving a
    # thread to another account is a handoff, like moving it to another provider.
    provider = session_key(options["provider"], options.get("provider_profile"))
    workflow = options.get("workflow") or {}
    # ACP requires the same cwd on load. Also keep different projects isolated.
    project = workflow.get("projectRoot") or str(options.get("working_dir") or "")
    users = [_digest(m) for m in messages if m.get("role", "user") == "user"]
    document: dict[str, Any] = {}
    try:
        with open_binary_input(root / "session.json") as source:
            raw = json.load(source)
        if not isinstance(raw, dict):
            raise ValueError("Invalid saved session metadata")
        if "version" not in raw:
            # Upgrade the original single-provider reference without discarding
            # its native ID or private configuration directory.
            raw = {
                "version": 2,
                "project": raw.get("project"),
                "users": raw.get("users", []),
                "sessions": {raw.get("provider"): raw},
            }
        if raw.get("version") != 2 or not isinstance(raw.get("sessions"), dict):
            raise ValueError("Invalid saved session metadata")
        for saved in raw["sessions"].values():
            if not isinstance(saved, dict) or not re.fullmatch(
                r"[0-9a-f]{32}", str(saved.get("generation", ""))
            ):
                raise ValueError("Invalid saved session metadata")
        document = raw
    except FileNotFoundError:
        pass
    except (ValueError, OSError) as exc:
        if not options.get("reset_session"):
            raise ValueError("Rem's saved provider session cannot be read") from exc
        document = {}
    branch_users = document.get("users", [])
    if (
        options.get("reset_session")
        or document.get("project") != project
        or not isinstance(branch_users, list)
        or users[: len(branch_users)] != branch_users
    ):
        # Edits invalidate every provider's view of the old branch, including
        # dormant sessions. A provider switch alone keeps all references.
        document = {}
    sessions = document.setdefault("sessions", {})
    # Older references did not record the active provider. Its consumed user
    # hashes identify the provider that last received the branch history.
    last_provider = document.get("lastProvider") or next(
        (
            name
            for name, saved in sessions.items()
            if saved.get("nativeId") and saved.get("users") == branch_users
        ),
        None,
    )
    handoff = last_provider is not None and last_provider != provider
    document.update(version=2, project=project, users=users)
    state = sessions.get(provider, {})
    previous = state.get("users")
    previous = previous if isinstance(previous, list) else []
    same_provider = state.get("provider") == provider and state.get("project") == project
    uncertain = state.get("deliveryUncertain")
    if uncertain is True and provider.split("@", 1)[0] == "codex":
        # Saved before Rem told a turn that never started from one that did. A
        # Codex turn without a thread ID never had a thread (see _never_started),
        # as when Codex refused its settings at startup.
        uncertain = False
    if same_provider and uncertain and not options.get("reset_session"):
        raise ResendRequired(
            "The previous turn ended without a native session ID. "
            "Edit and resend the message to start a new provider session safely."
        )
    forked = (
        None
        if options.get("reset_session") or any(s.get("nativeId") for s in sessions.values())
        else _fork_source(root, options, provider, project, users)
    )
    if forked is not None:
        state, previous = forked, forked["users"]
    resumed = forked is not None or bool(
        not options.get("reset_session")
        and state.get("provider") == provider
        and state.get("project") == project
        and state.get("nativeId")
        and previous
        and users[: len(previous)] == previous
    )
    if resumed:
        if len(users) == len(previous):
            raise ResendRequired("This message was already sent to the provider session")
        seen = 0
        for index, message in enumerate(messages):
            if message.get("role", "user") == "user":
                seen += 1
                if seen > len(previous):
                    # Include restart/control messages preceding the next user,
                    # while skipping the native assistant reply and its traces.
                    while index > 0 and messages[index - 1].get("role") == "system":
                        index -= 1
                    messages = messages[index:]
                    break
    else:
        state = {
            "provider": provider,
            "project": project,
            "generation": uuid.uuid4().hex,
        }
    session = ChatSession(root, state, users, resumed, document, handoff=handoff)
    session.save()
    return session, messages


def with_chat_session(
    function: Callable[P, AsyncGenerator[dict[str, Any], None]],
) -> Callable[P, AsyncGenerator[dict[str, Any], None]]:
    signature = inspect.signature(function)

    @wraps(function)
    async def wrapped(*args: P.args, **kwargs: P.kwargs) -> AsyncGenerator[dict[str, Any], None]:
        bound = signature.bind(*args, **kwargs)
        options = bound.arguments
        workflow = options.get("workflow") or {}
        identity = options.get("conversation_id") or workflow.get("chatThreadId")
        if not identity or options.get("steering") is not None:
            source = function(*args, **kwargs)
            try:
                async for event in source:
                    yield event
            finally:
                await source.aclose()
            return
        # Canonicalize the trusted data root, including macOS /var aliases,
        # before appending private paths that must still reject replaced links.
        data_root = (options.get("data_dir") or get_data_dir()).resolve()
        options["data_dir"] = data_root
        root = data_root / "chat-provider-sessions" / _digest(identity)
        mkdir_without_links(root)
        # A nonblocking SQLite lease works across request loops, threads and
        # backend processes. Closing the connection releases it after crashes.
        lease = sqlite3.connect(root / "lease.sqlite3", timeout=0)
        try:
            lease.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as exc:
            lease.close()
            raise ValueError(
                "This Rem conversation already has an active provider session"
            ) from exc
        session: ChatSession | None = None
        started_at = anyio.current_time()
        try:
            session, messages = _plan(root, options)
            options["messages"] = messages
            options["_session"] = session
            attempt = 0
            cancel = options.get("cancel_event")
            while True:
                terminal = None
                source = function(*bound.args, **bound.kwargs)
                try:
                    async for event in source:
                        session.observe(event)
                        if event.get("type") in {"final", "error"}:
                            terminal = event
                        else:
                            yield event
                finally:
                    # Fully close/reap the old provider before a continuation.
                    await source.aclose()
                if terminal is None:
                    return
                if not session.native_id and not _never_started(options["provider"], terminal):
                    # Why, so a record saved before the reason was kept (True) stays
                    # apart from one that knows the provider answered or wrote output.
                    session.state["deliveryUncertain"] = (
                        "answered" if terminal.get("type") == "final" else "output"
                    )
                    session.save()
                    if terminal.get("type") == "final":
                        raise ValueError(
                            "Provider did not report a native session ID. "
                            "Update its CLI before continuing this conversation."
                        )
                if cancel is not None and cancel.is_set():
                    yield {"type": "stopped"}
                    return
                can_recover = session.native_id and _recoverable(options["provider"], terminal)
                if not can_recover or attempt >= len(RECOVERY_DELAYS):
                    session.state.pop("recoveryAttempt", None)
                    session.save()
                    yield {
                        **terminal,
                        **(
                            {"durationMs": round((anyio.current_time() - started_at) * 1000)}
                            if "durationMs" in terminal
                            else {}
                        ),
                        "sessionResumed": session.resumed,
                        "recoveryAttempts": attempt,
                        "resumeAvailable": bool(
                            session.native_id and terminal.get("type") == "error"
                        ),
                    }
                    return
                attempt += 1
                session.state["recoveryAttempt"] = attempt
                session.save()
                yield {
                    "type": "recovery",
                    "attempt": attempt,
                    "maxAttempts": len(RECOVERY_DELAYS),
                    "message": (
                        f"Cursor response interrupted. Resuming, attempt {attempt} "
                        f"of {len(RECOVERY_DELAYS)}."
                    ),
                    "partial": {
                        **(terminal.get("message") or {}),
                        **{
                            key: terminal[key]
                            for key in ("changes", "completedAt", "durationMs")
                            if key in terminal
                        },
                    },
                }
                if not await _recovery_delay(RECOVERY_DELAYS[attempt - 1], cancel):
                    yield {"type": "stopped"}
                    return
                session.resumed = True
                options["messages"] = [{"role": "user", "body": RECOVERY_PROMPT}]
        finally:
            try:
                if session and "recoveryAttempt" in session.state:
                    session.state.pop("recoveryAttempt")
                    session.save()
            finally:
                lease.close()

    return wrapped
