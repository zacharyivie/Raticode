"""Turn a provider's event stream into one AgentResult.

ACP, Antigravity, the other CLIs and Second Brain's native research all read the same
event shape: ``thought`` events carry streamed text, and the last other event (``final``
or ``error``) holds the answer, error, exit code and usage. Each caller keeps its own
rule for the parts that differ, such as which errors become a failed result or what
counts as success.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterable, Callable, Collection, Iterable
from typing import Any

from gofer.core.agent import AgentResult


async def collect_stream(
    source: AsyncIterable[dict[str, Any]],
    on_thought: Callable[[str], None] | None = None,
    *,
    final_types: Collection[str] | None = None,
    errors: tuple[type[BaseException], ...] = (),
) -> tuple[dict[str, Any] | None, list[str]]:
    """Read ``source`` to the end and return its last result event and its thoughts.

    Thought texts go to ``on_thought`` as they arrive. The last other event is the
    result, or only the last one whose type is in ``final_types`` when that is given;
    ``None`` when there was none. An exception of a type in ``errors`` ends reading and
    becomes ``{"error": str(exc), "exitCode": 1}``; any other exception propagates.
    The stream is always closed (``aclose`` when it has one), even when reading fails.
    """
    final: dict[str, Any] | None = None
    thoughts: list[str] = []
    try:
        async for event in source:
            kind = event.get("type")
            if kind == "thought":
                thoughts.append(event["text"])
                if on_thought is not None:
                    on_thought(event["text"])
            elif final_types is None or kind in final_types:
                final = event
    except errors as exc:
        final = {"error": str(exc), "exitCode": 1}
    finally:
        close = getattr(source, "aclose", None)
        if close is not None:
            await close()
    return final, thoughts


def final_text(final: dict[str, Any], thoughts: Iterable[str] = ()) -> str:
    """The answer body, else the joined ``thoughts``, else the error, else empty."""
    return str(
        (final.get("message") or {}).get("body") or "".join(thoughts) or final.get("error") or ""
    )


def stream_result(
    final: dict[str, Any],
    thoughts: list[str],
    started: float,
    *,
    text: str | None = None,
    success: bool | None = None,
    agent_id: str = "",
) -> AgentResult:
    """Build the AgentResult for a finished stream that started at ``started``.

    ``final`` must carry ``exitCode``. ``text`` defaults to :func:`final_text` without
    thoughts and ``success`` to "the final event has no error".
    """
    output = final_text(final) if text is None else text
    return AgentResult(
        agent_id=agent_id,
        success=not final.get("error") if success is None else success,
        output=output,
        message=output,
        exit_code=final["exitCode"],
        duration_seconds=time.monotonic() - started,
        thoughts=thoughts,
        usage_metadata=final.get("usage", {}),
    )
