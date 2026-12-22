"""When Rem reads the user's unread messages: together, once the user has gone quiet.

A message the user types, here or on their phone, waits unread in the conversation's
``waiting`` list. Rem reads none of them, and no model is asked anything, until
``QUIET_SECONDS`` have passed since the newest one was sent and since the user last
typed or dictated into Rem's message box. Then it reads every unread message at once
(``next_batch``) and marks them read.

Only activity counts as typing: the apps report keystrokes and dictation that is
listening (``RemHome.note_typing``), never focus or a draft left in the box. With no
report for ``TYPING_IDLE_SECONDS`` the user is not typing, and the quiet wait runs on
from their last keystroke.

While Rem waits, the apps count down to the wait's end (``read_due_at``), and Read now
(``RemHome.read_now``) ends the wait at once: every unread message is still read together.
Until Rem reads a message the user can Edit it, which puts the edit in its place and
restarts the wait (``replace_waiting_message``), or Take it back (``RemHome.take_back``).

Messages Raticode sends for the user (a workflow's prompt node, a request queued behind
tasks, a settled plan) were not typed now, so they never wait for quiet and are read alone.
All of this is plain code: the wait never depends on what a model says.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, NamedTuple

from gofer.utils.list_text import and_list

# Rem reads unread messages this long after the newest one and after the last keystroke.
QUIET_SECONDS = 10.0
# No keystroke or dictation report for this long means the user stopped typing.
TYPING_IDLE_SECONDS = 5.0
# The most unread messages Rem reads in one go; the rest are read next.
MAX_BATCH = 20

# What the chat shows, where "Reading your message" shows, while Rem waits.
TYPING_LABEL = "Waiting for you to finish typing"
QUIET_LABEL = "Waiting for more messages"


def waiting_label(typing: bool, names: list[str] | None = None) -> str:
    """The waiting line, naming the Rems the unread messages go to when there are several.

    "Cody is waiting for you to finish typing", "Rem and Cody are waiting for more
    messages"; with only the default Rem it names nobody, as before Rems.
    """
    plain = TYPING_LABEL if typing else QUIET_LABEL
    if not names:
        return plain
    verb = "is" if len(names) == 1 else "are"
    return f"{and_list(names)} {verb} {plain[0].lower()}{plain[1:]}"


def reading_label(count: int) -> str:
    """What the chat shows while Rem reads [count] messages and gathers their context."""
    return "Reading your messages" if count > 1 else "Reading your message"


def reading_state(ids: list[str], owner: str) -> dict[str, Any]:
    """The reply fields that start [owner]'s reply to the messages [ids], oldest first.

    The default Rem's conversation, an added Rem's lane and an extra reply all begin
    their reply with these; ``batch`` lists the messages only when there are several.
    """
    state: dict[str, Any] = {
        "turn_state": "replying",
        "pending": ids[-1],
        "reply_owner": owner,
        "turn_label": reading_label(len(ids)),
    }
    if len(ids) > 1:
        state["batch"] = list(ids)
    return state


def responding_label(count: int) -> str:
    """What the chat shows while the model answers the [count] messages Rem read."""
    return "Responding to your messages" if count > 1 else "Responding to your message"


def typed(entry: dict[str, Any]) -> bool:
    """Whether the user wrote [entry] themselves, here or on their phone."""
    return entry.get("source") in {None, "phone"}


def sent_at(entry: dict[str, Any]) -> float:
    """When [entry] was sent, in seconds since the epoch; 0 when it has no usable time."""
    try:
        return datetime.fromisoformat(str(entry.get("created_at") or "")).timestamp()
    except ValueError:
        return 0.0


@dataclass(frozen=True)
class QuietWait:
    """Whether Rem may read the waiting messages now, and what the chat shows if not."""

    ready: bool
    typing: bool
    # When the wait ends if nothing more is sent or typed (seconds since the epoch).
    due: float

    @property
    def read_due_at(self) -> str | None:
        """When the apps count down to (``conversation.read_due_at``); none while typing.

        While the user types the wait keeps restarting, so the chat shows no countdown.
        """
        return None if self.typing else datetime.fromtimestamp(self.due, UTC).isoformat()


def quiet_wait(
    waiting: list[dict[str, Any]],
    typed_at: float,
    clock: float,
    quiet_seconds: float = QUIET_SECONDS,
) -> QuietWait:
    """The wait for [waiting]'s typed messages at [clock], with the last keystroke at [typed_at].

    Each new message or keystroke restarts the wait of [quiet_seconds]. A keystroke older
    than TYPING_IDLE_SECONDS no longer counts as typing, however long the box keeps focus.
    """
    typing = 0 < typed_at and clock - typed_at < TYPING_IDLE_SECONDS
    last = max([typed_at, *(sent_at(entry) for entry in waiting if typed(entry))])
    due = last + quiet_seconds
    return QuietWait(ready=not typing and clock >= due, typing=typing, due=due)


def next_batch(waiting: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The waiting messages Rem reads together next, oldest first.

    A message Raticode sent for the user is read alone. Otherwise every typed message
    from the start of the list, up to MAX_BATCH, stopping at one that shares the screen:
    its screen goes with the reply to it (the last of the batch), so it ends the batch.
    Phrases said in one live voice session that waited behind a reply are read together
    too, in the order they were said, up to MAX_BATCH.
    """
    if not waiting:
        return []
    session = waiting[0].get("voice_session")
    if waiting[0].get("source") == "voice" and session:
        spoken: list[dict[str, Any]] = []
        for entry in waiting[:MAX_BATCH]:
            if entry.get("source") != "voice" or entry.get("voice_session") != session:
                break
            spoken.append(entry)
        return spoken
    if not typed(waiting[0]):
        return [waiting[0]]
    batch: list[dict[str, Any]] = []
    for entry in waiting:
        if not typed(entry) or len(batch) >= MAX_BATCH:
            break
        batch.append(entry)
        if entry.get("screen_app") or entry.get("screen_capture"):
            break
    return batch


# The rules for a reply to several messages read together, sent with that request only.
READ_TOGETHER_RULES = (
    "current_request.messages are several messages the user sent one after another, "
    "oldest first, read together now. Read them as one turn: a later message can finish or "
    "correct an earlier one ('Report how this project works', then 'The Raticode project', "
    "is one request: report how the Raticode project works). Decide what they need "
    "together: one task can serve several messages, one message can need several tasks, "
    "and a message may need only a short answer. reply answers every message not in "
    "answers and goes with every task and change. A message that needs its own separate "
    "answer goes in answers as {to:[message handles], reply} instead; each posts as its own "
    "message. Answer each message once. For these messages the JSON also has answers:[]."
)


def read_together(messages: list[dict[str, Any]]) -> dict[str, Any]:
    """What a reply's prompt shows of several messages Rem read together, oldest first."""
    shown: list[dict[str, Any]] = []
    for message in messages:
        entry: dict[str, Any] = {
            "id": message["id"],
            "body": str(message.get("body") or ""),
            "created_at": str(message.get("created_at") or ""),
        }
        if message.get("refers_to"):
            entry["refers_to"] = message["refers_to"]
        files = [str(a.get("name") or "") for a in message.get("attachments") or []]
        if files:
            entry["files"] = files
        if message.get("source") == "phone":
            entry["from_phone"] = True
        if message.get("source") == "voice":
            # Said aloud in live voice: Rem tidies what speech recognition heard.
            entry["from_voice"] = True
        shown.append(entry)
    return {"id": messages[-1]["id"], "messages": shown}


class ReplyTargets(NamedTuple):
    """Which of the messages read together each reply answers, oldest message first."""

    # The decision's reply, which also carries its tasks and changes.
    reply: list[str]
    # Separate replies: the messages each answers and its text.
    answers: list[tuple[list[str], str]]
    # Text of answers that named none of the messages read, kept for the reply.
    unplaced: list[str]


def reply_targets(read: list[str], answers: list[tuple[list[str], str]]) -> ReplyTargets:
    """Turn a decision's answers into replies to the messages Rem [read].

    Plain code, whatever the model wrote: only messages read count, each is answered
    once, and every message read gets a reply. An answer naming none of them keeps its
    text for the reply. The reply answers every message no answer took, or else the
    newest message.
    """
    order = {identity: index for index, identity in enumerate(read)}
    taken: set[str] = set()
    placed: list[tuple[list[str], str]] = []
    unplaced: list[str] = []
    for to, text in answers:
        mine = sorted({i for i in to if i in order and i not in taken}, key=order.__getitem__)
        if not mine:
            unplaced.append(text)
            continue
        taken.update(mine)
        placed.append((mine, text))
    rest = [i for i in read if i not in taken]
    return ReplyTargets(rest or read[-1:], placed, unplaced)


def reply_links(targets: list[str]) -> dict[str, Any]:
    """The reply banner fields of a message that answers [targets]."""
    if not targets:
        return {}
    return {
        "refers_to": targets[0],
        **({"also_refers_to": targets[1:]} if len(targets) > 1 else {}),
    }
