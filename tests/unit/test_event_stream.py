"""The shared reader that turns a provider's event stream into an AgentResult."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from typing import Any

import pytest

from gofer.subscriptions.event_stream import collect_stream, final_text, stream_result


class Source:
    """An async iterator with ``aclose`` that records whether it was closed."""

    def __init__(self, events: list[dict[str, Any]], error: BaseException | None = None):
        self.events = list(events)
        self.error = error
        self.closed = False

    def __aiter__(self) -> Source:
        return self

    async def __anext__(self) -> dict[str, Any]:
        if self.events:
            return self.events.pop(0)
        if self.error is not None:
            raise self.error
        raise StopAsyncIteration

    async def aclose(self) -> None:
        self.closed = True


class PlainSource:
    """An async iterable without ``aclose``."""

    def __init__(self, events: list[dict[str, Any]]):
        self.events = events

    async def __aiter__(self) -> AsyncIterator[dict[str, Any]]:
        for event in self.events:
            yield event


THOUGHTS = [{"type": "thought", "text": "a"}, {"type": "thought", "text": "b"}]
SESSION = {"type": "session", "sessionId": "s"}
FINAL = {"type": "final", "error": None, "message": {"body": "Done"}, "exitCode": 0}


async def test_thoughts_go_to_callback_and_last_other_event_is_final():
    source = Source([SESSION, THOUGHTS[0], FINAL, THOUGHTS[1]])
    seen: list[str] = []
    final, thoughts = await collect_stream(source, seen.append)
    assert final is FINAL
    assert thoughts == seen == ["a", "b"]
    assert source.closed


async def test_final_types_skip_other_events_and_none_means_no_result():
    final, _ = await collect_stream(Source([SESSION]), final_types={"final", "error"})
    assert final is None
    final, _ = await collect_stream(Source([FINAL, SESSION]), final_types={"final", "error"})
    assert final is FINAL
    final, _ = await collect_stream(Source([FINAL, SESSION]))
    assert final is SESSION


async def test_listed_errors_become_a_failed_final_and_keep_earlier_thoughts():
    source = Source(THOUGHTS, ValueError("connection closed"))
    final, thoughts = await collect_stream(source, errors=(ValueError,))
    assert final == {"error": "connection closed", "exitCode": 1}
    assert thoughts == ["a", "b"]
    assert source.closed


async def test_other_errors_propagate_after_closing():
    source = Source(THOUGHTS, OSError("pipe broke"))
    with pytest.raises(OSError, match="pipe broke"):
        await collect_stream(source, errors=(ValueError,))
    assert source.closed


async def test_callback_error_closes_the_stream():
    source = Source([*THOUGHTS, FINAL])

    def fail(text):
        raise RuntimeError("callback failed")

    with pytest.raises(RuntimeError, match="callback failed"):
        await collect_stream(source, fail)
    assert source.closed


async def test_source_without_aclose_is_read():
    final, thoughts = await collect_stream(PlainSource([*THOUGHTS, FINAL]))
    assert final is FINAL and thoughts == ["a", "b"]


def test_final_text_prefers_body_then_thoughts_then_error():
    assert final_text(FINAL, ["x"]) == "Done"
    blank = {"message": {"body": ""}, "error": "Failed", "exitCode": 1}
    assert final_text(blank, ["x", "y"]) == "xy"
    assert final_text(blank) == "Failed"
    assert final_text({"exitCode": 1}) == ""


def test_stream_result_defaults_and_overrides():
    started = time.monotonic() - 2
    final = {**FINAL, "usage": {"model": "m"}}
    result = stream_result(final, ["a"], started)
    assert result.success and result.output == result.message == "Done"
    assert result.exit_code == 0 and result.thoughts == ["a"] and result.agent_id == ""
    assert result.usage_metadata == {"model": "m"} and result.duration_seconds >= 2
    stopped = stream_result(final, [], started, text="Stopped", success=False, agent_id="Rem")
    assert not stopped.success and stopped.output == "Stopped" and stopped.agent_id == "Rem"
    failed = stream_result({"error": "Boom", "exitCode": 3}, [], started)
    assert not failed.success and failed.output == "Boom" and failed.exit_code == 3
