"""Resumed Codex turns record their own tokens, not the whole thread's.

``codex exec`` counts a turn's usage from zero in each process against the thread's
running total, so ``codex exec resume`` reports every earlier turn of the thread too. The
fake CLI here does the same; Claude Code's resumed turns report only their own usage.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from gofer.core.usage_ledger import usage_db
from gofer.subscriptions.usage import normalize_usage
from gofer.ui import chat

# What each turn of a thread really uses, in order.
TURNS = [
    {"input_tokens": 1000, "cached_input_tokens": 600, "output_tokens": 50,
     "reasoning_output_tokens": 20},
    {"input_tokens": 3000, "cached_input_tokens": 2500, "output_tokens": 70,
     "reasoning_output_tokens": 30},
    {"input_tokens": 5000, "cached_input_tokens": 4800, "output_tokens": 90,
     "reasoning_output_tokens": 40},
]  # fmt: skip


@pytest.fixture
def cli(monkeypatch, tmp_path):
    """Fake codex and claude. Codex reports a resumed thread's totals; Claude its turn's."""
    calls: list[list[str]] = []
    threads: dict[str, list[dict[str, int]]] = {}

    async def validate(*args):
        pass

    async def subprocess(command, **kwargs):
        provider = command[0]
        calls.append(command)
        if provider == "codex":
            if "resume" in command:
                native = command[command.index("resume") + 1]
                history = threads[native]
            elif "fork" in command:
                # A fork copies its parent's history, totals included.
                native = f"codex-{len(threads) + 1}"
                history = list(threads[command[command.index("fork") + 1]])
            else:
                native = f"codex-{len(threads) + 1}"
                history = []
            used = TURNS[len(history) % len(TURNS)]
            history.append(used)
            threads[native] = history
            # A new process: its counter starts at zero, the thread's total doesn't.
            reported = {key: sum(turn[key] for turn in history) for key in used}
            records = [
                {"type": "thread.started", "thread_id": native},
                {"type": "item.completed", "item": {"type": "agent_message", "text": "Done"}},
                {"type": "turn.completed", "usage": reported},
            ]
        else:
            native = (
                command[command.index("--resume") + 1]
                if "--resume" in command
                else command[command.index("--session-id") + 1]
            )
            history = threads.setdefault(native, [])
            used = TURNS[len(history) % len(TURNS)]
            history.append(used)
            records = [
                {
                    "type": "result",
                    "result": "Done",
                    "session_id": native,
                    "usage": {
                        "input_tokens": used["input_tokens"] - used["cached_input_tokens"],
                        "cache_read_input_tokens": used["cached_input_tokens"],
                        "output_tokens": used["output_tokens"],
                    },
                }
            ]
        yield {
            "type": "chunk",
            "stream": "stdout",
            "text": "".join(json.dumps(record) + "\n" for record in records),
        }
        yield {"type": "exit", "returncode": 0}

    monkeypatch.setattr(chat, "validate_provider_selection_async", validate)
    monkeypatch.setattr(chat, "provider_preference", lambda _: {})
    monkeypatch.setattr(chat, "resolve_provider_executable", lambda p: p)
    monkeypatch.setattr(chat, "ensure_local_gofer_cli", lambda _: None)
    monkeypatch.setattr(chat, "with_second_brain", lambda w, *a: w)
    monkeypatch.setattr(chat, "with_report_outputs", lambda w, *a: w)
    monkeypatch.setattr(chat, "stream_subprocess", subprocess)
    (tmp_path / "project").mkdir()
    return calls


async def conversation(
    tmp_path: Path, provider: str, turns: int, thread: str = "thread-a", **kwargs: Any
) -> list[dict[str, Any]]:
    """Run ``turns`` turns in one thread; return each turn's final event."""
    messages: list[dict[str, Any]] = list(kwargs.pop("history", []))
    finals = []
    for index in range(turns):
        messages.append({"role": "user", "body": f"Request {index}"})
        events = [
            event
            async for event in chat.stream_workflow_chat(
                provider,
                "cli-default",
                messages,
                {"projectRoot": str(tmp_path / "project")},
                conversation_id=thread,
                data_dir=tmp_path / "data",
                **(kwargs if index == 0 else {}),
            )
        ]
        assert events[-1]["type"] == "final", events[-1]
        finals.append(events[-1])
        messages.append({"role": "assistant", "body": "Done"})
    return finals


def ledger(tmp_path: Path, thread: str) -> list[dict[str, Any]]:
    with usage_db(tmp_path / "data") as db:
        rows = db.execute(
            "SELECT tokens, partial FROM usage_invocations WHERE thread_id=? ORDER BY rowid",
            (thread,),
        ).fetchall()
    return [{**json.loads(row["tokens"]), "partial": bool(row["partial"])} for row in rows]


def expected(turn: dict[str, int]) -> dict[str, Any]:
    return {
        "input_tokens": turn["input_tokens"],
        "cache_read_tokens": turn["cached_input_tokens"],
        "output_tokens": turn["output_tokens"],
        "total_tokens": turn["input_tokens"] + turn["output_tokens"],
        "partial": False,
    }


async def test_successive_resumed_codex_turns_record_each_turns_own_tokens(cli, tmp_path):
    finals = await conversation(tmp_path, "codex", 3)

    assert [c.count("resume") for c in cli] == [0, 1, 1]
    rows = ledger(tmp_path, "thread-a")
    assert rows == [
        {**expected(turn), "reasoning_tokens": turn["reasoning_output_tokens"]} for turn in TURNS
    ]
    # Each turn's reply shows its own share too, not the thread's running total.
    assert [final["usage"]["input_tokens"] for final in finals] == [1000, 3000, 5000]
    assert [final["usage"]["reasoning_tokens"] for final in finals] == [20, 30, 40]
    assert sum(row["input_tokens"] for row in rows) == 9000


async def test_claude_code_resumed_turns_are_recorded_as_reported(cli, tmp_path):
    await conversation(tmp_path, "claude_code", 3)

    assert [c.count("--resume") for c in cli] == [0, 1, 1]
    assert ledger(tmp_path, "thread-a") == [expected(turn) for turn in TURNS]


async def test_new_codex_threads_are_recorded_as_reported(cli, tmp_path):
    await conversation(tmp_path, "codex", 1, thread="thread-a")
    await conversation(tmp_path, "codex", 1, thread="thread-b")

    assert ledger(tmp_path, "thread-a") == ledger(tmp_path, "thread-b")
    assert ledger(tmp_path, "thread-a")[0]["input_tokens"] == TURNS[0]["input_tokens"]


async def test_resumed_codex_turn_without_saved_totals_is_partial(cli, tmp_path):
    """A thread whose last turn ran before totals were kept can't tell its turns apart."""
    from gofer.ui.chat_sessions import CODEX_THREAD_TOTALS

    await conversation(tmp_path, "codex", 1)
    (state,) = (tmp_path / "data/chat-provider-sessions").glob("*/session.json")
    document = json.loads(state.read_text())
    session = document["sessions"]["codex"]
    assert session[CODEX_THREAD_TOTALS]["input_tokens"] == 1000
    del session[CODEX_THREAD_TOTALS]
    state.write_text(json.dumps(document))

    messages = [
        {"role": "user", "body": "Request 0"},
        {"role": "assistant", "body": "Done"},
        {"role": "user", "body": "Request 1"},
    ]
    events = [
        e
        async for e in chat.stream_workflow_chat(
            "codex",
            "cli-default",
            messages,
            {"projectRoot": str(tmp_path / "project")},
            conversation_id="thread-a",
            data_dir=tmp_path / "data",
        )
    ]
    assert events[-1]["type"] == "final"
    assert ledger(tmp_path, "thread-a")[1] == {"partial": True}
    # The next turn has this one's totals to take off again.
    session = json.loads(state.read_text())["sessions"]["codex"]
    assert session[CODEX_THREAD_TOTALS]["input_tokens"] == 4000


async def test_forked_codex_thread_takes_off_its_parents_totals(cli, tmp_path):
    await conversation(tmp_path, "codex", 2, thread="thread-a")
    history = [
        {"role": "user", "body": "Request 0"},
        {"role": "assistant", "body": "Done"},
        {"role": "user", "body": "Request 1"},
        {"role": "assistant", "body": "Done"},
    ]

    await conversation(
        tmp_path, "codex", 2, thread="thread-b", history=history, fork_from="thread-a"
    )

    assert "fork" in cli[2] and "resume" in cli[3]
    assert [row["input_tokens"] for row in ledger(tmp_path, "thread-b")] == [5000, 1000]


def test_resumed_turn_usage_subtracts_the_last_totals():
    from gofer.subscriptions.usage import resumed_turn_usage

    previous = normalize_usage("codex", {"input_tokens": 1000, "output_tokens": 50})
    reported = normalize_usage(
        "codex", {"input_tokens": 4000, "output_tokens": 120, "reasoning_output_tokens": 30}
    )

    assert resumed_turn_usage(reported, previous) == {
        "input_tokens": 3000,
        "output_tokens": 70,
        "total_tokens": 3070,
        "reasoning_tokens": 30,
        "source": "provider_metadata",
    }
    # A count that went down started over, so the report is already the turn's own.
    assert resumed_turn_usage(previous, reported) == previous
    assert resumed_turn_usage(reported, None) == {
        "source": "provider_metadata",
        "partial": True,
    }
    assert resumed_turn_usage({}, previous) == {}
