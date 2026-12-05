"""Short handles for the long IDs in Rem's chat prompt, and back again.

A task, run, thread, ticket or memory ID is a UUID, which a model reads as about 28
tokens; a handle such as ``T7`` is about 4. On 1 Dec 2026 a chat prompt held a median
of 262 UUIDs in its history alone. One chat reply (``ReplyPrompt``) gives each ID it
shows a handle the first time it writes it, the same one every time after, and turns
every handle in the model's answer back into the ID before Raticode reads it: controls,
new tasks' ``after``, tickets, memory changes and the reads it asks for. A handle the
reply never gave out stays as written, so an invented one is refused like an unknown ID.

The handle's letter says what it names, from the field that holds it: ``T`` a task,
``R`` a run, ``H`` a thread, ``K`` a ticket, ``M`` a memory, ``C`` a chat or thread
message and ``X`` anything else. Chat message IDs aren't UUIDs (``finished-<run>-0``,
``rem-msg-...``), so they are shortened by their field instead.
"""

from __future__ import annotations

import re
from typing import Any

UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
# The kind of ID a field holds, by the field's name.
FIELD_KINDS = {
    "task_id": "T",
    "after": "T",
    "run_id": "R",
    "thread_id": "H",
    "verification_thread_id": "H",
    "ticket_id": "K",
}
# The kind of an "id" field, by the name of the field holding its record or list.
RECORD_KINDS = {
    "tasks": "T",
    "task": "T",
    "last_run": "R",
    "active_run": "R",
    "runs": "R",
    "run": "R",
    "threads": "H",
    "tickets": "K",
    "ticket": "K",
    "memories": "M",
}
# Fields that hold chat or thread message IDs, whatever their form.
MESSAGE_FIELDS = frozenset(
    {"refers_to", "also_refers_to", "before_message_id", "more_before", "message_ids"}
)
# Records whose own "id" is a chat or thread message's.
MESSAGE_RECORDS = frozenset({"history", "messages", "replying_to", "current_request"})
# Message IDs this short or shorter gain nothing from a handle.
SHORT_ID = 8


class IdHandles:
    """One prompt's handles: each ID's handle and each handle's ID."""

    def __init__(self) -> None:
        self._handle: dict[str, str] = {}
        self._id: dict[str, str] = {}
        self._count: dict[str, int] = {}

    def _kind(self, value: str, field: str | None, record: str | None) -> str | None:
        if field in MESSAGE_FIELDS or (field == "id" and record in MESSAGE_RECORDS):
            return "C" if len(value) > SHORT_ID else None
        if not UUID.match(value):
            return None
        if field == "id":
            return RECORD_KINDS.get(record or "", "X")
        return FIELD_KINDS.get(field or "", "X")

    def handle(self, value: str, kind: str = "X") -> str:
        """[value]'s handle, given out now if it has none yet."""
        known = self._handle.get(value)
        if known is not None:
            return known
        number = self._count.get(kind, 0) + 1
        self._count[kind] = number
        made = f"{kind}{number}"
        self._handle[value] = made
        self._id[made] = value
        return made

    def shorten(self, value: Any, field: str | None = None, record: str | None = None) -> Any:
        """A copy of [value] with each ID it holds as its handle.

        [field] is the name of the field holding [value] and [record] the name of the
        field holding the record [value] is in; a list passes its own field name on to
        its items. Keys and other text stay as they are.
        """
        if isinstance(value, dict):
            return value.__class__(
                (key, self.shorten(item, key, field)) for key, item in value.items()
            )
        if isinstance(value, list | tuple):
            return [self.shorten(item, field, record) for item in value]
        if isinstance(value, str):
            kind = self._kind(value, field, record)
            return self.handle(value, kind) if kind else value
        return value

    def restore(self, value: Any) -> Any:
        """A copy of [value] with every string that is one of these handles as its ID."""
        if isinstance(value, dict):
            return {key: self.restore(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self.restore(item) for item in value]
        if isinstance(value, str):
            return self._id.get(value.strip(), value)
        return value


RULES = (
    "IDs in these records are short handles: T for a task, R a run, H a thread, K a "
    "ticket, M a memory, C a chat or thread message, X anything else (T7, K12). Copy a "
    "handle exactly wherever an ID goes, in controls, after, tickets, memory_changes, "
    "recall and lookups; Raticode turns it back into the full ID. A handle means "
    "something only in this request: never show one to the user or write one into a "
    "task prompt or a message to a worker; name the task, ticket or thread instead."
)
