"""Hide the workflow secrets a chat turn's MCP servers got from every event it yields.

A server in Rem's MCP list can take a header or an environment variable from a saved
workflow secret (gofer.core.mcp_secrets). The provider can still echo that value back:
in its answer, a tool's input or result, a trace or an error. ``hides_mcp_secrets``
wraps a turn's event generator so each string in each event goes through the same
redaction the Rattish runtime uses (gofer.utils.redaction), and the thread Raticode
saves, the events the app and the phone get, and the usage ledger only ever see
``[REDACTED]``.

The turn's body yields one ``TurnSecrets`` once it has read the values; the wrapper
keeps it and never passes it on. Streamed text deltas hold back their last characters
until the next delta of the same stream, another event or the turn's end, so a value
split across two deltas is still caught.

The provider's own session files, such as Claude Code's under ``~/.claude/projects``,
are written by the provider and still hold what it saw.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable
from contextlib import aclosing
from dataclasses import dataclass
from functools import wraps
from typing import Any, ParamSpec

from gofer.core.prompt_envelope import AgentResources
from gofer.utils.redaction import redact_text, redact_value, sensitive_forms, sensitive_spans

P = ParamSpec("P")


@dataclass(frozen=True)
class TurnSecrets:
    """The secret values a turn's MCP servers were given. Never leaves the wrapper."""

    values: tuple[str, ...]

    def __repr__(self) -> str:
        return f"TurnSecrets({len(self.values)} values)"


def turn_secrets(resources: AgentResources) -> TurnSecrets:
    """Every header and variable value the turn's kept servers got from workflow secrets."""
    values: list[str] = []
    for server in resources.mcpServers:
        values += server.secret_headers().values()
        values += server.secret_env().values()
    return TurnSecrets(tuple(dict.fromkeys(value for value in values if value)))


class EventRedaction:
    """Redacts one turn's events, holding back each text stream's possibly-split tail."""

    def __init__(self, values: tuple[str, ...]) -> None:
        self._forms = sensitive_forms(values)
        # A form split across deltas starts within this many characters of the end.
        self._tail = max(len(form) for form in self._forms) - 1
        # Per deltaStreamId: the stream's last event and the text held back from it.
        self._held: dict[str, tuple[dict[str, Any], str]] = {}

    def redact(self, value: Any) -> Any:
        """``value`` with every string in it redacted."""
        return redact_value(value, self._forms)

    def events(self, event: dict[str, Any]) -> list[dict[str, Any]]:
        """What to yield for ``event``: redacted, after any text held back before it."""
        stream = event.get("deltaStreamId")
        if event.get("type") == "thought" and stream and isinstance(event.get("text"), str):
            return self._delta(str(stream), event)
        return [*self.flush(), self.redact(event)]

    def flush(self) -> list[dict[str, Any]]:
        """The text every stream held back, each as one last delta of its stream."""
        held, self._held = self._held, {}
        return [self._with_text(event, text) for event, text in held.values() if text]

    def _delta(self, stream: str, event: dict[str, Any]) -> list[dict[str, Any]]:
        _, held = self._held.pop(stream, (event, ""))
        text = held + event["text"]
        cut = max(0, len(text) - self._tail)
        for start, end in sensitive_spans(text, self._forms):
            if start < cut < end:
                # A match that runs past the cut is held whole, to be found again.
                cut = start
                break
        if cut < len(text):
            self._held[stream] = (event, text[cut:])
        return [self._with_text(event, text[:cut])] if cut else []

    def _with_text(self, event: dict[str, Any], text: str) -> dict[str, Any]:
        redacted: dict[str, Any] = self.redact(event)
        return {**redacted, "text": redact_text(text, self._forms)}


def hides_mcp_secrets(
    turn: Callable[P, AsyncGenerator[dict[str, Any] | TurnSecrets, None]],
) -> Callable[P, AsyncGenerator[dict[str, Any], None]]:
    """Wrap a chat turn so no event it yields holds a value its ``TurnSecrets`` named."""

    @wraps(turn)
    async def hidden(*args: P.args, **kwargs: P.kwargs) -> AsyncGenerator[dict[str, Any], None]:
        redaction: EventRedaction | None = None
        try:
            async with aclosing(turn(*args, **kwargs)) as events:
                async for event in events:
                    if isinstance(event, TurnSecrets):
                        redaction = EventRedaction(event.values) if event.values else None
                        continue
                    if redaction is None:
                        yield event
                        continue
                    for item in redaction.events(event):
                        yield item
        except Exception as exc:
            if redaction is not None:
                # An error's message, such as a provider's last words, may quote one too,
                # and so may the errors it was raised from.
                seen: set[int] = set()
                error: BaseException | None = exc
                while error is not None and id(error) not in seen:
                    seen.add(id(error))
                    error.args = tuple(redaction.redact(list(error.args)))
                    error = error.__cause__ or error.__context__
            raise
        if redaction is not None:
            for item in redaction.flush():
                yield item

    return hidden
