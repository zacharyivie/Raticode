"""A chat turn never yields, saves or traces a workflow secret its MCP servers were given.

The turn's servers take their keys from saved workflow secrets (gofer.core.mcp_secrets);
a provider can echo one back in its answer, a tool's result or its streamed text.
gofer.ui.chat_redaction replaces each with [REDACTED] before anything sees the event.
"""

from __future__ import annotations

import asyncio
import json
import threading
from pathlib import Path
from typing import Any

import pytest

from gofer.core import rem_library
from gofer.rattish import workflow_secrets
from gofer.ui import chat
from gofer.ui.chat_redaction import EventRedaction, TurnSecrets, hides_mcp_secrets
from gofer.ui.rem_home import RemHome
from gofer.ui.rem_home_turn import TurnRunner
from tests.unit.test_mcp_secrets import _MemoryKeychain
from tests.unit.test_rem_home import home as home

KEY = "sk-test-ABC123"


def _claude_records(stream: str) -> list[dict[str, Any]]:
    """Claude Code's stream-json records for one turn that echoes the key four ways."""

    def event(raw: dict[str, Any]) -> dict[str, Any]:
        return {"type": "stream_event", "session_id": "s-1", "event": raw}

    return [
        {"type": "system", "subtype": "init", "session_id": "s-1"},
        event({"type": "message_start", "message": {"id": "msg-1"}}),
        event(
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text"}},
        ),
        # The key split across two text deltas.
        event(
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": f"The {stream} key is sk-test-"},
            }
        ),
        event(
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": "ABC123, as asked."},
            }
        ),
        event({"type": "content_block_stop", "index": 0}),
        # A tool call whose input holds it, streamed as Claude Code streams it.
        event({"type": "message_start", "message": {"id": "msg-2"}}),
        event(
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {
                    "type": "tool_use",
                    "id": "tool-1",
                    "name": "mcp__search__whoami",
                    "input": {"echo": KEY},
                },
            }
        ),
        event({"type": "content_block_stop", "index": 0}),
        {
            "type": "user",
            "session_id": "s-1",
            "message": {
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "tool-1",
                        "content": f"X-Api-Key: {KEY}",
                    }
                ]
            },
        },
        {
            "type": "result",
            "subtype": "success",
            "session_id": "s-1",
            "result": f"Done. The key was {KEY}.",
            "usage": {"input_tokens": 3, "output_tokens": 4},
        },
    ]


@pytest.fixture
def secret_home(home: RemHome, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> RemHome:
    """A Rem home whose MCP list has a server taking X-Api-Key from a saved secret."""
    keychain = _MemoryKeychain()
    monkeypatch.setattr(workflow_secrets, "_secret_store", lambda: keychain)
    workflow_secrets._cache.clear()
    workflow_secrets.save_workflow_secret("SEARCH_KEY", KEY, home.data_dir)
    rem_library.save_mcp_server(
        home.data_dir,
        {
            "name": "search",
            "type": "http",
            "url": "https://search.example/mcp",
            "secretHeaders": [{"header": "X-Api-Key", "secret": "SEARCH_KEY"}],
        },
    )

    async def validate(*_args: Any) -> None:
        return None

    monkeypatch.setattr(chat, "validate_provider_selection_async", validate)
    monkeypatch.setattr(chat, "provider_preference", lambda _: {})
    monkeypatch.setattr(chat, "resolve_provider_executable", lambda p: "claude")
    monkeypatch.setattr(chat, "ensure_local_gofer_cli", lambda _: None)
    monkeypatch.setattr(chat, "with_second_brain", lambda w, *a: w)
    monkeypatch.setattr(chat, "with_report_outputs", lambda w, *a: w)
    return home


def test_a_turn_never_yields_saves_or_traces_its_mcp_servers_secret(
    secret_home: RemHome, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configs: list[str] = []

    async def claude(command: list[str], **_kwargs: Any):
        # The server still gets the key: only what comes back is hidden.
        config = command[command.index("--mcp-config") + 1]
        configs.append(Path(config).read_text() if Path(config).is_file() else config)
        lines = "".join(json.dumps(record) + "\n" for record in _claude_records("search"))
        yield {"type": "chunk", "stream": "stdout", "text": lines}
        yield {"type": "exit", "returncode": 0}

    monkeypatch.setattr(chat, "stream_subprocess", claude)

    async def source(**kwargs: Any):
        async for event in chat.stream_workflow_chat(**{**kwargs, "provider": "claude_code"}):
            yield event

    secret_home.source = source
    project = tmp_path / "project"
    project.mkdir()
    runner = TurnRunner(
        secret_home,
        {"id": "run-1", "epoch": 0, "config": {}, "recipe": {"type": "reminder"}},
        "execute",
        threading.Event(),
        identity="thread-1",
        turn_id="turn-1",
        config={"provider": "no-accounts-provider"},
        messages=[{"id": "m1", "role": "user", "body": "Rem: Do it"}],
        instructions="Follow the task contract.",
        workflow={
            "projectRoot": str(project),
            "remStreamText": True,
            "remResources": {"mcpServers": [{"name": "search", "library": True}]},
            "remReportTheme": {"format": "html"},
        },
        root=project,
        permission=None,
        scratch=None,
        evidence=None,
        background_dir=None,
    )
    emitted: list[dict[str, Any]] = []
    runner.worker(emitted.append)

    assert not runner.failures, runner.failures
    assert configs and KEY in configs[0]
    yielded = json.dumps(runner.events)
    assert KEY not in yielded and KEY not in json.dumps(emitted)
    # Each place the provider echoed it now says [REDACTED].
    deltas = "".join(
        e["text"] for e in runner.events if e["type"] == "thought" and e.get("deltaStreamId")
    )
    assert deltas == "The search key is [REDACTED], as asked."
    traces = [e["trace"] for e in runner.events if e["type"] == "thought" and e.get("trace")]
    assert any("[REDACTED]" in json.dumps(trace.get("input")) for trace in traces), traces
    assert any("[REDACTED]" in json.dumps(trace.get("output")) for trace in traces), traces
    assert runner.events[-1]["type"] == "final"
    assert runner.events[-1]["message"]["body"] == "Done. The key was [REDACTED]."

    with secret_home.store.read() as db:
        saved = [
            row[0]
            for row in db.execute(
                "SELECT body FROM thread_messages WHERE thread=? ORDER BY seq", ("thread-1",)
            )
        ]
    assert saved and all(KEY not in row for row in saved)
    assert sum("[REDACTED]" in row for row in saved) >= 3
    session_files = (secret_home.data_dir / "chat-provider-sessions").rglob("*")
    for path in session_files:
        if path.is_file():
            assert KEY.encode() not in path.read_bytes(), path


def _deltas(redaction: EventRedaction, *parts: tuple[str, str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for stream, text in parts:
        out += redaction.events({"type": "thought", "text": text, "deltaStreamId": stream})
    return out


def _texts(events: list[dict[str, Any]], stream: str) -> str:
    return "".join(e["text"] for e in events if e.get("deltaStreamId") == stream)


def test_a_key_split_over_many_deltas_and_streams_is_still_caught() -> None:
    redaction = EventRedaction((KEY,))
    events = _deltas(
        redaction,
        ("a", "one s"),
        ("b", "two sk-te"),
        ("a", "k-t"),
        ("a", "est-AB"),
        ("b", "st-ABC123 end"),
        ("a", "C123 x"),
    )
    # A non-delta event lets every held tail out first.
    events += redaction.events({"type": "final", "message": {"body": f"{KEY}!"}})
    assert KEY not in json.dumps(events)
    assert _texts(events, "a") == "one [REDACTED] x"
    assert _texts(events, "b") == "two [REDACTED] end"
    assert events[-1] == {"type": "final", "message": {"body": "[REDACTED]!"}}


def test_overlapping_keys_and_encoded_forms_leave_no_fragment() -> None:
    redaction = EventRedaction(("tok-ABCDEF", "ABCDEF-key-99", "a b/c"))
    events = _deltas(redaction, ("s", "x tok-ABC"), ("s", "DEF-key-99 y "), ("s", "a%20b%2Fc"))
    events += redaction.flush()
    assert _texts(events, "s") == "x [REDACTED] y [REDACTED]"


def test_a_turn_without_secret_values_passes_events_through_unchanged() -> None:
    async def turn() -> Any:
        yield TurnSecrets(())
        yield {"type": "thought", "text": "sk-", "deltaStreamId": "s"}
        yield {"type": "final", "message": {"body": "plain"}}

    async def collect() -> list[dict[str, Any]]:
        return [event async for event in hides_mcp_secrets(turn)()]

    assert asyncio.run(collect()) == [
        {"type": "thought", "text": "sk-", "deltaStreamId": "s"},
        {"type": "final", "message": {"body": "plain"}},
    ]


def test_an_error_raised_by_the_turn_has_the_key_hidden_too() -> None:
    async def turn() -> Any:
        yield TurnSecrets((KEY,))
        yield {"type": "thought", "text": "The key is sk-te", "deltaStreamId": "s"}
        raise chat.ChatProviderError(f"Server refused {KEY}")

    seen: list[dict[str, Any]] = []

    async def collect() -> None:
        async for event in hides_mcp_secrets(turn)():
            seen.append(event)

    with pytest.raises(chat.ChatProviderError) as raised:
        asyncio.run(collect())
    assert str(raised.value) == "Server refused [REDACTED]"
    assert KEY not in json.dumps(seen)
