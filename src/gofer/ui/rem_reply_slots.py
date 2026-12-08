"""Every Rem answers each batch of messages as soon as it is ready, beside its other replies.

A Rem's first reply lives in its conversation setting: ``conversation`` for the default
Rem, ``conversation@<id>`` for an added Rem's lane (rem_routing), with ``pending``,
``processed``, ``turn_state`` and the rest. A batch of unread messages that is ready to be
read while that reply runs (rem_unread: the user went quiet, or pressed Read now) no
longer waits for it: it gets a reply of its own, a ``<conversation key>+<id>`` setting
with the same fields and the Rem's ``rem_id``, answered on its own thread with its own
Cancel. So several replies run at once, each to its own messages, and each posts as
``reply-<request>`` (``reply-<request>@<id>`` for an added Rem), which the apps show under
the messages it answers (rem_chat_replies) whichever finishes first.

Each reply writes only its own setting; everything they share (memories, tickets, tasks,
decisions) is changed inside the store's write transactions, which read again before
writing. A reply is told which earlier messages another reply is answering right now,
so it doesn't answer them or start their work a second time.

Each Rem writes at most ``MAX_REPLIES`` replies at once, its first included; a batch
ready beyond that waits for one of them to finish, as every batch did before.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any
from uuid import uuid4

from gofer.ui import rem_unread as unread_chat
from gofer.ui import rems
from gofer.ui.rem_home_models import now

# The most replies one Rem writes at once, its first reply included.
MAX_REPLIES = 5
# What the apps and phones are shown of each extra reply.
SHOWN = (
    "turn_state",
    "turn_label",
    "pending",
    "processed",
    "acting_on",
    "draft_reply",
    "draft_attempt",
    "batch",
)

# A reply is told these earlier messages are being answered by another of its replies.
ANSWERED_ELSEWHERE_RULES = (
    "current_request.answered_in_other_replies.message_ids are earlier messages in history "
    "that another of your replies is answering at this moment. Don't answer them, start "
    "their work or repeat their changes; read them only as context for current_request."
)


def first_key(rem_id: str = rems.DEFAULT_ID) -> str:
    """The settings key of ``rem_id``'s first reply: its conversation (rem_routing.lane_key)."""
    return rems.scoped("conversation", rem_id)


def key(slot: str, rem_id: str = rems.DEFAULT_ID) -> str:
    """The settings key of ``rem_id``'s extra reply ``slot``."""
    return f"{first_key(rem_id)}+{slot}"


def every(
    db: sqlite3.Connection, rem_id: str | None = rems.DEFAULT_ID
) -> dict[str, dict[str, Any]]:
    """Each extra reply of ``rem_id`` (of every Rem for None) by its ID, oldest first.

    "," sorts right after "+", so one Rem's keys lie between ``<key>+`` and ``<key>,`` and
    are read by the index. Rem IDs never hold "+".
    """
    if rem_id is None:
        rows = db.execute(
            "SELECT key, body FROM settings WHERE key GLOB 'conversation+*' "
            "OR key GLOB 'conversation@*+*'"
        ).fetchall()
    else:
        start = first_key(rem_id)
        rows = db.execute(
            "SELECT key, body FROM settings WHERE key > ? AND key < ?", (f"{start}+", f"{start},")
        ).fetchall()
    found = {
        str(name).rpartition("+")[2]: {"rem_id": rems.DEFAULT_ID, **json.loads(body)}
        for name, body in rows
    }
    return dict(sorted(found.items(), key=lambda item: str(item[1].get("started_at") or "")))


def unsettled(state: dict[str, Any]) -> bool:
    """Whether a reply still has a request to answer."""
    return bool(state.get("pending")) and state.get("pending") != state.get("processed")


def replying(conversation: dict[str, Any], extra: dict[str, dict[str, Any]]) -> int:
    """How many replies run now: the first one and each extra reply still answering."""
    first = conversation.get("turn_state") == "replying" and unsettled(conversation)
    return int(first) + sum(1 for state in extra.values() if unsettled(state))


def start(
    db: sqlite3.Connection,
    store: Any,
    ids: list[str],
    owner: str,
    rem_id: str = rems.DEFAULT_ID,
) -> str:
    """Begin ``rem_id``'s extra reply to the messages ``ids`` (stored read), oldest first."""
    slot = uuid4().hex[:12]
    state: dict[str, Any] = {
        "id": slot,
        "rem_id": rem_id,
        "started_at": now(),
        "turn_state": "replying",
        "pending": ids[-1],
        "reply_owner": owner,
        "turn_label": unread_chat.reading_label(len(ids)),
    }
    if len(ids) > 1:
        state["batch"] = list(ids)
    store.set_setting(db, key(slot, rem_id), state)
    return slot


def room(db: sqlite3.Connection, store: Any, rem_id: str = rems.DEFAULT_ID) -> bool:
    """Whether ``rem_id`` may start another reply beside those it writes now."""
    first = store.setting(db, first_key(rem_id))
    return replying(first, every(db, rem_id)) < MAX_REPLIES


def holding(db: sqlite3.Connection, request: str, rem_id: str = rems.DEFAULT_ID) -> str | None:
    """``rem_id``'s extra reply answering ``request``, or None."""
    for slot, state in every(db, rem_id).items():
        if state.get("pending") == request:
            return slot
    return None


def overtaken(db: sqlite3.Connection, request: str) -> bool:
    """Whether Rem read any of the user's messages after ``request``.

    Its reply then lands after them, so it names the messages it answers, as a reply to
    several messages read together does.
    """
    row = db.execute(
        "SELECT 1 FROM messages WHERE seq > (SELECT seq FROM messages WHERE id=?) "
        "AND json_extract(body, '$.role')='user' LIMIT 1",
        (request,),
    ).fetchone()
    return row is not None


def drop(db: sqlite3.Connection, slot: str, rem_id: str = rems.DEFAULT_ID) -> None:
    db.execute("DELETE FROM settings WHERE key=?", (key(slot, rem_id),))


def being_answered(
    conversation: dict[str, Any], extra: dict[str, dict[str, Any]], mine: str
) -> list[str]:
    """The messages the replies other than the one answering ``mine`` are answering now."""
    ids: list[str] = []
    for state in [conversation, *extra.values()]:
        if not unsettled(state) or state.get("pending") == mine:
            continue
        ids.extend(str(i) for i in state.get("batch") or [state["pending"]])
    return ids


def shown(extra: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """The extra replies still answering, oldest first, as the apps show them."""
    return [
        {"id": slot, "rem_id": state["rem_id"], **{field: state.get(field) for field in SHOWN}}
        for slot, state in extra.items()
        if state.get("turn_state") == "replying" and unsettled(state)
    ]
