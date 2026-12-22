"""The provider relay and history compaction helpers that stream_workflow_chat uses."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import aclosing
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from gofer.core.resources import ResourceLimits
from gofer.subscriptions.acp_transport import AcpTransportError
from gofer.ui import chat
from gofer.ui.chat import ChatProviderError


class _Source:
    """A provider stream that records whether it was closed."""

    def __init__(self, events: list[dict[str, Any]], error: Exception | None = None) -> None:
        self.events = events
        self.error = error
        self.closed = False

    def __aiter__(self) -> AsyncIterator[dict[str, Any]]:
        return self._run()

    async def _run(self) -> AsyncIterator[dict[str, Any]]:
        for event in self.events:
            yield event
        if self.error is not None:
            raise self.error

    async def aclose(self) -> None:
        self.closed = True


def _turn(**values: Any) -> Any:
    defaults: dict[str, Any] = {
        "provider": "gemini",
        "model": "m1",
        "effort": "high",
        "write_limit": None,
        "grant_files": [],
    }
    return cast(Any, SimpleNamespace(**{**defaults, **values}))


@pytest.mark.asyncio
async def test_relay_stamps_events_and_adds_metadata_only_at_the_end() -> None:
    source = _Source(
        [
            {"type": "thought", "text": "a"},
            {"type": "final", "message": {"body": "done"}, "provider": "other"},
        ]
    )
    calls: list[str] = []

    def metadata() -> dict[str, Any]:
        calls.append("metadata")
        return {"usage": {"output_tokens": 3}, "sessionId": "from-metadata"}

    events = [
        event
        async for event in chat._relay_provider_events(
            source,
            _turn(),
            metadata,
            errors=(ValueError,),
            adjust=lambda event: {**event, "seen": True},
        )
    ]

    assert events == [
        {
            "type": "thought",
            "text": "a",
            "seen": True,
            "provider": "gemini",
            "model": "m1",
            "effort": "high",
        },
        {
            "usage": {"output_tokens": 3},
            "sessionId": "from-metadata",
            "type": "final",
            "message": {"body": "done"},
            "seen": True,
            "provider": "gemini",
            "model": "m1",
            "effort": "high",
        },
    ]
    assert calls == ["metadata"]
    assert source.closed


@pytest.mark.asyncio
async def test_relay_converts_only_the_given_errors_and_closes_its_source() -> None:
    source = _Source([], AcpTransportError("Grok closed the connection"))
    with pytest.raises(ChatProviderError, match="Grok closed the connection") as raised:
        async for _ in chat._relay_provider_events(
            source, _turn(), dict, errors=(ValueError, OSError, AcpTransportError)
        ):
            pass
    assert isinstance(raised.value.__cause__, AcpTransportError)
    assert source.closed

    other = _Source([], AcpTransportError("not listed"))
    with pytest.raises(AcpTransportError):
        async for _ in chat._relay_provider_events(other, _turn(), dict, errors=(OSError,)):
            pass
    assert other.closed


@pytest.mark.asyncio
async def test_closing_an_acp_turn_early_closes_its_provider_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _Source([{"type": "thought", "text": "a"}, {"type": "thought", "text": "b"}])
    monkeypatch.setattr(chat, "stream_acp", lambda *args, **kwargs: source)
    tracker = SimpleNamespace(closed=0)
    tracker.close = lambda: setattr(tracker, "closed", tracker.closed + 1)
    turn = _turn(
        prompt="hi",
        native_id=None,
        session_dir=None,
        cwd=Path("."),
        permission_mode=None,
        binary_path="grok",
        image_paths=[],
        resources=None,
        env=None,
        account_env={},
        cancel_event=None,
        max_output_bytes=None,
        second_brain_cli_path=None,
        hidden=[],
    )

    async with aclosing(chat._stream_acp_turn(turn, [], dict, cast(Any, tracker))) as events:
        first = await anext(events)

    assert first["text"] == "a"
    assert source.closed
    assert tracker.closed == 1


@pytest.mark.asyncio
async def test_antigravity_turn_names_the_sign_in_only_when_write_limited(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    error = "keyring: org.freedesktop.secrets was not provided"
    monkeypatch.setattr(
        chat,
        "stream_antigravity",
        lambda *args, **kwargs: _Source([{"type": "error", "error": error}]),
    )
    tracker = cast(Any, SimpleNamespace(close=lambda: None))
    base: dict[str, Any] = {
        "provider": "antigravity",
        "prompt": "hi",
        "native_id": None,
        "session_dir": None,
        "cwd": Path("."),
        "permission_mode": None,
        "binary_path": "agy",
        "resources": None,
        "env": None,
        "cancel_event": None,
        "max_output_bytes": None,
        "second_brain_cli_path": None,
        "hidden": [],
    }

    plain = [e async for e in chat._stream_antigravity_turn(_turn(**base), [], dict, tracker)]
    limited = [
        e
        async for e in chat._stream_antigravity_turn(
            _turn(**base, write_limit=object()), [], dict, tracker
        )
    ]

    assert plain[0]["error"] == error
    assert limited[0]["error"].startswith(chat.SIGN_IN_BLOCKED)
    assert limited[0]["provider"] == "antigravity"


def _compaction_kwargs(tmp_path: Path) -> dict[str, Any]:
    return {
        "provider": "claude_code",
        "model": "m1",
        "effort": None,
        "limits": ResourceLimits(),
        "binary_path": "claude",
        "data_dir": tmp_path,
        "working_dir": tmp_path,
        "cancel_event": None,
        "scope": {"run_id": None, "thread_id": "t1"},
        "workflow": None,
        "gofer_cli_path": None,
        "agent_instructions": None,
    }


@pytest.mark.asyncio
async def test_compact_for_turn_leaves_a_resumed_session_alone(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def never(**kwargs: Any) -> Any:
        raise AssertionError("compaction ran")

    monkeypatch.setattr(chat, "_compact_chat_messages_if_needed", never)
    messages = [{"role": "user", "body": "a"}, {"role": "assistant", "body": "b"}]
    session = cast(Any, SimpleNamespace(handoff=False, resumed=True))

    result = await chat._compact_for_turn(messages, session, **_compaction_kwargs(tmp_path))

    assert result == (messages, False)


@pytest.mark.asyncio
async def test_compact_for_turn_summarizes_a_fresh_thread_whole(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: list[dict[str, Any]] = []

    async def compact(**kwargs: Any) -> Any:
        seen.append(kwargs)
        return [{"role": "user", "body": "summary"}], True

    monkeypatch.setattr(chat, "_compact_chat_messages_if_needed", compact)
    messages = [{"role": "user", "body": "a"}, {"role": "user", "body": "b"}]

    result = await chat._compact_for_turn(messages, None, **_compaction_kwargs(tmp_path))

    assert result == ([{"role": "user", "body": "summary"}], True)
    assert seen[0]["messages"] == messages
    assert seen[0]["scope"] == {"run_id": None, "thread_id": "t1"}
    assert "token_budget" not in seen[0]


@pytest.mark.asyncio
async def test_compact_for_turn_keeps_the_handoff_request_verbatim(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: list[dict[str, Any]] = []

    async def compact(**kwargs: Any) -> Any:
        seen.append(kwargs)
        return [{"role": "assistant", "body": "summary"}], True

    monkeypatch.setattr(chat, "_compact_chat_messages_if_needed", compact)
    monkeypatch.setattr(chat, "build_chat_prompt", lambda **kwargs: "x" * 400)
    request = [{"role": "user", "body": "now"}, {"role": "assistant", "body": "partial"}]
    messages = [{"role": "user", "body": "old"}, {"role": "assistant", "body": "reply"}, *request]
    session = cast(Any, SimpleNamespace(handoff=True, resumed=True))

    result = await chat._compact_for_turn(messages, session, **_compaction_kwargs(tmp_path))

    assert result == ([{"role": "assistant", "body": "summary"}, *request], True)
    assert seen[0]["messages"] == messages[:2]
    assert seen[0]["token_budget"] == chat.handoff_token_budget("claude_code", "m1")
    assert seen[0]["additional_tokens"] == chat.estimate_tokens("x" * 400)


@pytest.mark.parametrize(
    ("provider", "native_id", "fork_from", "claude_session", "expected"),
    [
        ("codex", "n1", None, None, ["codex", "exec", "resume", "n1", "-"]),
        ("codex", None, "p1", None, ["codex", "exec", "fork", "p1", "-"]),
        ("opencode", "n1", None, None, ["codex", "exec", "--session", "n1", "--", "-"]),
        ("opencode", None, "p1", None, ["codex", "exec", "--session", "p1", "--fork", "--", "-"]),
        (
            "claude_code",
            None,
            "p1",
            "c1",
            ["codex", "exec", "--", "-", "--resume", "p1", "--fork-session", "--session-id", "c1"],
        ),
        ("claude_code", None, None, "c1", ["codex", "exec", "--", "-", "--session-id", "c1"]),
        ("copilot", "n1", None, None, ["codex", "exec", "--", "-", "--session-id", "n1"]),
    ],
)
def test_session_args_resume_fork_or_name_the_session(
    provider: str,
    native_id: str | None,
    fork_from: str | None,
    claude_session: str | None,
    expected: list[str],
) -> None:
    # OpenCode's options go before "--"; Codex's subcommand goes before the last argument.
    command = ["codex", "exec", "-"] if provider == "codex" else ["codex", "exec", "--", "-"]

    chat._add_session_args(command, provider, native_id, fork_from, claude_session, True)

    assert command == expected


def test_session_args_leave_a_copilot_turn_without_a_session_alone() -> None:
    command = ["copilot", "-p", "hi"]

    chat._add_session_args(command, "copilot", None, None, None, False)

    assert command == ["copilot", "-p", "hi"]
