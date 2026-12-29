"""Rem's goal for RT Computer Use, kept in Rem's database until it is reached.

When Rem hands the user's words to RT Computer Use (rem_computer_use.hand_over), the newest
instruction becomes RT Computer Use's goal: one record in Rem's settings table (``KEY``),
outside the chat, so it outlives the conversation, a restart and the days a long goal takes.
Whenever RT Computer Use's work on it ends, the desktop reports how (``report``, backend
/api/computer/rem-check):

- the user stopped it (Stop, Esc, a spoken "stop", the thread's Stop, the phone, Rem told
  to stop): the goal is ``stopped`` and nothing starts it again;
- the user paused it or took over its thread: ``paused``, until the user tells Rem to go on;
- the user refused a step, the user's action limit ended the session, or the check finds a
  step only the user can take (a sign-in, a payment): ``needs_user``, with a line in Rem's
  chat whose card says what to do;
- it asked a question or for a permission nobody answered: it asks again later
  (``ASK_WAITS``), never answering for the user;
- its turn ended on its own, hit a session's 30-minute limit, or the transport went
  away (live voice ended without a stop, the app restarted): Rem's chat model checks the
  goal against its last reply (rem_computer_use.check_reply). Done ends it. Not done sends
  it back to work at once, with no limit on how many times;
- its provider ran out of usage: it waits for the reset the error names (or
  ``USAGE_WAIT``); another failure waits longer each time (``WAITS``).

A goal that is due again is started by the backend's tick (``take_due``): in the same thread
when the window still has it, or a new one. Turns that never use the screen ``STALL_TURNS``
times in a row stall it (``stalled``), since sending it back can't help then. Every report
carries the goal's ID and its turn's token, so a report from a turn that was replaced, stopped
or lost changes nothing.

A goal that waits, on the user or for its next turn, goes on when the user presses Continue
on its card or tells Rem to continue (``take_waiting``, rem_computer_use.continue_goal). It
is the same goal, in the same thread, with a new turn: nothing is handed over again.

Lines in Rem's chat and what Rem's replies see of the goal (``brief``) are fixed words around
the user's own instruction: nothing RT Computer Use read off the screen is in them. What the
user must do, or what went wrong, comes from its reply and so from the screen. The line's card
(``card``, the message's ``computer_step``) shows it to the user as plain text, and Rem's
prompts leave the card out (rem_home_recall.excerpt copies only the fields it names).
A card is about one turn's ending: it closes when the next turn starts. When that turn ends
with the same question or failure, the card opens again with no second line; with another, a
new line and card say so; and with nothing to tell the user, it stays closed (``_tell``).
Its last reply on the goal is kept apart (``said``), so that a reply to the user's question
about it can tell them what it said and needs. That reply sees it as untrusted words, like a
shared screen: rem_home decides any work again without them (``_screen_safe``).
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from gofer.core.usage_limits import clock_text, reset_at, usage_limited_text
from gofer.utils.logging import get_logger

log = get_logger(__name__)

KEY = "computer_goal"
MAX_TEXT = 500

# A goal Rem is still working on: a turn runs ("working"), or one starts at ``not_before``.
WORKING, DUE = "working", "due"
ACTIVE = (WORKING, DUE)
DONE, STOPPED, PAUSED, NEEDS_USER, STALLED, REPLACED = (
    "done",
    "stopped",
    "paused",
    "needs_user",
    "stalled",
    "replaced",
)

# How the desktop says RT Computer Use's work on the goal ended.
ENDINGS: tuple[str, ...] = (
    "turn-ended",  # its turn ended on its own, after using the screen
    "idle",  # its turn ended on its own without using the screen
    "limited",  # a session's 30-minute limit ended it
    "steps",  # the user's action limit ended its session: it waits for them
    "lost",  # its thread or live voice went away without the user stopping it
    "stopped",  # the user stopped it
    "paused",  # it ended while the user had control, or the user took over its thread
    "unanswered",  # a question or permission on the bar nobody answered
    "refused",  # the user refused a step
    "failed",  # its turn failed, with the provider's error
)
CHECKED = ("turn-ended", "idle", "limited", "lost")

# Turns in a row that never used the screen before the goal stalls.
STALL_TURNS = 4
# Seconds before the next turn, by how many turns in a row failed or went unchecked. The
# last applies from then on, so a goal keeps trying, once an hour, for as long as it takes.
WAITS = (0, 60, 300, 900, 1800, 3600)
# A turn that never used the screen goes back at once the first time, then waits.
IDLE_WAITS = (0, 0, 120, 600)
# A question nobody answered is asked again after these.
ASK_WAITS = (600, 1800, 3600)
# The provider ran out of usage and its error doesn't say when it resets.
USAGE_WAIT = 1800
# A lost turn is started again after this, so a window that is starting can answer first.
LOST_WAIT = 20
# A working turn nobody heard end for this long is lost, as when the window crashed with the
# backend still up. Well past a session's own 30-minute limit, since taking it over makes the
# real turn's report stale.
LOST_AFTER = 3 * 3600
# When this backend started: a turn that was working before then died with the last one.
BOOT = datetime.now(UTC)
# RT Computer Use's last reply on the goal, kept for Rem's replies (``said``): this much of
# it, for this long after its turn ended, or for any reply under the user's request.
SAID_CHARS = 1500
SAID_FRESH = timedelta(hours=1)
# How much of a step or an error a card shows.
STEP_CHARS = 600
# How much of its reply opens under Rem's line that the goal is done.
DETAILS_CHARS = 4000
# Only while the goal waits on the user (a step only they can take, a refused step, their
# action limit) or stalled: then its words say what the user must do. A finished, working or
# due goal leaves them out, so ordinary replies aren't decided twice (rem_home._screen_safe).
SAID_STATES = (NEEDS_USER, STALLED)
# The user can press Continue on these. A goal waiting for its next turn starts it now.
WAITING = (NEEDS_USER, STALLED, PAUSED, DUE)
# Turns in a row the window couldn't start before Rem says so, so a window that is still
# opening isn't reported.
UNSTARTED_TURNS = 2
# Why Continue on an older card does nothing: the goal has gone on and waits for something else.
MOVED = "moved"
# Control and invisible formatting characters, which could hide words from the user.
_HIDDEN = re.compile(
    r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u00ad\u061c\u180e\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff"
    r"\U000e0000-\U000e007f]"
)
_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
# What the user adds with Continue ("but don't delete the invoices") stays with the goal.
NOTE_CHARS = 400
# After a waiting goal's own words, these make a remark something else than "go on".
_NOT_ON = re.compile(
    r"\b(?:no|not|don['’]?t|never|stop|cancel|instead|forget|wait|quit|except|without)\b"
    r"|n['’]t\b",
    re.IGNORECASE,
)
_MARKUP = re.compile(r"\*\*|`")
# A request's ID in a provider's error: new every time, so it doesn't make the failure another.
_REQUEST_ID = re.compile(r"\b(?:req_\w+|[0-9a-f]{8,}(?:-[0-9a-f]{4,})*)\b", re.IGNORECASE)

_lock = threading.Lock()

# What RT Computer Use's thread is told. Fixed words around the user's instruction: never
# the check's or the screen's words, which a page can write.
KEEP_GOING = (
    "Rem checked your last reply against the user's goal, {goal}, and it isn't finished "
    "yet. Keep going from where you are now, without asking whether to continue. Don't end "
    "your turn until the goal is done. If something only the user can get past is in the "
    "way, such as a sign-in, a payment or a choice only they can make, ask with "
    "computer_ask instead of ending your turn, and name the exact step."
)
RESUME = (
    "Rem is picking up the user's goal for you again: {goal}. Look at the screen first to "
    "see where things stand, then keep going from there without asking whether to "
    "continue. Don't end your turn until the goal is done. If something only the user can "
    "get past is in the way, such as a sign-in, a payment or a choice only they can make, "
    "ask with computer_ask instead of ending your turn, and name the exact step."
)
# The user pressed Continue, or told Rem to go on: the same goal, where it stopped.
CONTINUE = (
    "The user says to go on with their goal: {goal}. {why} Look at the screen first to see "
    "where things stand, then keep going from where you stopped. Don't start over or ask "
    "whether to continue, and don't end your turn until the goal is done. If something only "
    "the user can get past is still in the way, ask with computer_ask and name the exact step."
)
# Why it goes on, by how its last turn ended.
CONTINUE_WHY = {
    "refused": "They refused a step last time; ask again before you take that step.",
    "steps": "Your last session reached their action limit; this one starts a new count.",
    "unanswered": "They're here now to answer the question they missed; ask it again if needed.",
    "paused": "They had taken control and are giving it back.",
    "failed": "Your last turn failed partway.",
}
CONTINUE_STEP = "They took the step you were waiting for."
CONTINUE_NOTE = " They add: {note}"
CONTINUE_EARLIER = " They added before: {note}"

# Rem's lines in its chat, under the user's request. Fixed words only.
LINES = {
    "done": "RT Computer Use finished {goal}.",
    "needs_user": (
        "RT Computer Use needs you to take a step before it can go on with {goal}. Press "
        "Continue when you've done it, and it picks up where it stopped."
    ),
    "refused": (
        "RT Computer Use stopped working on {goal} after you refused a step. Press Continue "
        "to let it go on; it asks again before that step."
    ),
    "steps": (
        "RT Computer Use stopped working on {goal} when it reached your action limit. Press "
        "Continue to give it another session."
    ),
    "paused": (
        "RT Computer Use stopped working on {goal} because you took over. Press Continue "
        "when you want it to go on."
    ),
    "unanswered": (
        "RT Computer Use asked you something on its bar while working on {goal}, and nobody "
        "answered. Press Continue when you're ready, or I'll have it ask again at {at}."
    ),
    "usage": (
        "RT Computer Use ran out of usage while working on {goal}. I'll start it again at "
        "{at}. Press Continue to try now."
    ),
    "failed": (
        "RT Computer Use's turn on {goal} failed. I'll try again at {at}. Press Continue to "
        "try now."
    ),
    "unstarted": (
        "I couldn't start RT Computer Use again on {goal}. I'll keep trying, next at {at}. "
        "Press Continue to try now."
    ),
    "stalled": (
        "RT Computer Use ended {turns} turns in a row on {goal} without using your screen, "
        "so I stopped sending it back. Press Continue to send it back anyway."
    ),
}
# What a card calls the words it shows (``step``). A kind without one shows only Continue.
CARD_LABELS = {
    "needs_user": "What you need to do",
    "refused": "The step you refused",
    "unanswered": "What it asked",
    "usage": "What went wrong",
    "failed": "What went wrong",
    "unstarted": "What went wrong",
    "stalled": "What it said last",
}
# A line that needs the user while they may be in another app also shows as a notification.
NOTICE_TITLES = {
    "needs_user": "RT Computer Use needs you",
    "unanswered": "RT Computer Use needs your answer",
    "steps": "RT Computer Use reached your action limit",
    "stalled": "RT Computer Use is stuck",
}

# What Rem's replies see of the goal's state.
STATES = {
    WORKING: "working on it",
    DUE: "waiting to start its next turn",
    DONE: "finished",
    STOPPED: "stopped by the user",
    PAUSED: "paused by the user; waits for them to say continue",
    NEEDS_USER: "waits on a step only the user can take",
    STALLED: "stalled: its turns stopped using the screen",
    REPLACED: "replaced by newer work",
}


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="seconds")


def _when(text: Any) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(text))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _quoted(text: str) -> str:
    # The quote sits mid-sentence in the lines, so its own full stop goes.
    return f"“{text.rstrip(' .!?;:,') or text}”"


def shown(text: Any) -> str:
    """Words from RT Computer Use, the bar or a provider's error, as a card shows them.

    Plain text on one line: a card never links anywhere, so a link shows as its words.
    """
    words = _MARKUP.sub("", _LINK.sub(r"\1", _HIDDEN.sub("", str(text or ""))))
    words = " ".join(words.split())
    return words if len(words) <= STEP_CHARS else words[: STEP_CHARS - 1].rstrip() + "…"


def shown_details(text: Any) -> str:
    """RT Computer Use's reply as the details of Rem's line that the goal is done.

    It keeps its lines and lists, and no link goes anywhere, as on a card (``shown``).
    """
    words = _LINK.sub(r"\1", _HIDDEN.sub("", _whole(text))).strip()
    return words if len(words) <= DETAILS_CHARS else words[: DETAILS_CHARS - 1].rstrip() + "…"


def _whole(text: Any) -> str:
    """[text] with half a character, which a cut in the window can leave, made savable."""
    return str(text or "").encode("utf-8", "replace").decode("utf-8")


def added(goal: dict[str, Any]) -> str:
    """What the user added to [goal] with Continue, and that they refused a step, as sentences.

    Every later turn gets it, not only the one Continue started.
    """
    note = str(goal.get("note") or "")
    lines = [f"The user added: {_quoted(note)}."] if note else []
    if goal.get("refused_step"):
        lines.append("They refused a step earlier; ask again before you take that step.")
    return " ".join(lines)


def words(goal: dict[str, Any]) -> str:
    """[goal]'s words in ``MAX_TEXT``, for live voice's queue and Rem's check whether it is done.

    Live voice's worker sees only these, so what the user added is in them. A goal too long to fit
    beside that is cut, never what they added.
    """
    text = str(goal.get("text") or "")
    note = str(goal.get("note") or "")
    if goal.get("refused_step"):
        note = f"{note.rstrip(' .')}. " if note else ""
        note += "Ask me again before the step I refused."
    if not note:
        return text
    room = MAX_TEXT - len(note) - 2
    text = text.rstrip(" .") if len(text) <= room else text[: room - 1].rstrip() + "…"
    return f"{text}. {note}"


def clean(text: Any) -> str:
    return " ".join(str(text or "").split())[:MAX_TEXT]


def read(store: Any) -> dict[str, Any]:
    """The goal as saved, or {} when Rem never had one."""
    with store.read() as db:
        return dict(store.setting(db, KEY))


def _change(
    store: Any, change: Callable[[dict[str, Any]], dict[str, Any] | None]
) -> dict[str, Any]:
    """Apply [change] to the saved goal in one write; it returns the new goal or None."""
    with _lock, store.connect() as db:
        goal = dict(store.setting(db, KEY))
        changed = change(goal)
        if changed is not None:
            changed["updated_at"] = _iso(_now())
            store.set_setting(db, KEY, changed)
            return changed
        return goal


def begin(store: Any, text: str, *, request: str = "", rem: str = "") -> dict[str, Any]:
    """Make [text] RT Computer Use's goal, replacing one Rem was working on.

    Returns the new goal; its "previous" holds the goal it replaced, for ``refused``.
    """
    now = _iso(_now())
    goal = {
        "id": uuid4().hex,
        "text": clean(text),
        "request": str(request or ""),
        "rem": str(rem or ""),
        "state": WORKING,
        "turn": uuid4().hex,
        "turn_at": now,
        "created_at": now,
        "via": "",
        "thread": "",
        "turns": 0,
        "idle": 0,
        "failures": 0,
        "asked": 0,
        "not_before": None,
        "ended": "",
    }

    def change(old: dict[str, Any]) -> dict[str, Any]:
        goal["previous"] = {k: v for k, v in old.items() if k != "previous"} or None
        return goal

    saved = _change(store, change)
    log.info("RT Computer Use has a new goal from Rem (%s)", saved["id"])
    return saved


def started(store: Any, goal_id: str, *, via: str, thread: str = "") -> None:
    """The desktop took the goal's turn: through live voice's queue, or a thread it named."""

    def change(goal: dict[str, Any]) -> dict[str, Any] | None:
        if goal.get("id") != goal_id:
            return None
        goal["via"] = via
        if thread:
            goal["thread"] = thread
        for key in ("previous", "before", "unstarted"):
            goal.pop(key, None)
        return goal

    _change(store, change)


def refused(store: Any, goal_id: str) -> None:
    """The desktop didn't take the new goal: the one before it stays as it was.

    A Stop that came meanwhile was for all of RT Computer Use's work, so it ends the earlier
    goal too, unless that one waits on the user, which Stop leaves alone (``stop``).
    """

    def change(goal: dict[str, Any]) -> dict[str, Any] | None:
        if goal.get("id") != goal_id:
            return None
        previous = goal.get("previous")
        if not isinstance(previous, dict) or not previous.get("id"):
            return {}
        if goal.get("state") == STOPPED and previous.get("state") in ACTIVE:
            return {**previous, "state": STOPPED, "ended": goal["ended"], "not_before": None}
        return dict(previous)

    _change(store, change)


def stop(store: Any, why: str = "stopped", *, waiting: bool = False) -> bool:
    """The user stopped RT Computer Use: the goal is never started again. True if one was.

    [waiting] also stops a goal that waits on the user, when they tell Rem to stop it.
    """
    stopped = False
    states = (*ACTIVE, *WAITING) if waiting else ACTIVE

    def change(goal: dict[str, Any]) -> dict[str, Any] | None:
        nonlocal stopped
        if goal.get("state") not in states:
            return None
        stopped = True
        goal.update(state=STOPPED, ended=why[:40], not_before=None)
        return goal

    _change(store, change)
    if stopped:
        log.info("RT Computer Use's goal stopped (%s)", why)
    return stopped


def _wait(waits: tuple[int, ...], count: int) -> int:
    return waits[min(max(count, 0), len(waits) - 1)]


def _tell(goal: dict[str, Any], kind: str, step: str) -> bool:
    """Open [goal]'s card for a turn that ended in [kind] with [step]. True if it needs a line.

    What Rem said last (``told``) isn't said twice: its card opens again, with [step] as the
    words it shows (``live_card``). Anything else gets a card of its own.
    """
    words, told = shown(step), goal.get("told") or {}
    again = told.get("kind") == kind and _same_news(kind, str(told.get("step") or ""), words)
    card = str(told["card"]) if again else f"computer-check-{uuid4().hex}"
    goal.update(card=card, told={"card": card, "kind": kind, "step": words})
    return not again


def _same_news(kind: str, old: str, new: str) -> bool:
    if kind == "usage":
        # Still out of usage, however the error counts down to the reset.
        return True
    if kind in {"failed", "unstarted"}:
        old, new = _REQUEST_ID.sub("", old), _REQUEST_ID.sub("", new)
    return old == new


def report(
    store: Any,
    body: dict[str, Any],
    *,
    check: Callable[[str, str], tuple[bool, str] | None],
    say: Callable[[str, str, dict[str, str] | None, str], None] | None = None,
    now: Callable[[], datetime] = _now,
) -> dict[str, Any]:
    """Settle how RT Computer Use's work on the goal ended, and whether it goes on now.

    [body] has "goal" and "turn" (the goal's ID and turn token the desktop got), "ended"
    (``ENDINGS``), "reply" (its last words), "error" (a failed turn's error), "asked" (the
    question or permission on the bar nobody answered, or the user refused) and "gone"
    (true when what reported it can't go back to work, as when live voice ended: a goal that
    would go on now waits for the tick instead). [check]
    (goal, reply) → (done, the step only the user can take or ""), or None when Rem couldn't
    tell; it runs outside the database lock. [say](text, request, card, identity) posts Rem's
    line in its chat as message [identity], with [card] under it unless the goal is done.

    The answer has "outcome": "continue" with "message" when the same thread or live voice
    goes back to work now; "later" with "until" when the backend's tick starts its next
    turn; "stale" for a goal or turn that is no longer current; otherwise the goal's new
    state, after which nothing starts it again until the user says so. "notice" (title,
    body), when present, is what the desktop shows a user who may be in another app.
    """
    goal_id, turn = str(body.get("goal") or ""), str(body.get("turn") or "")
    ended = str(body.get("ended") or "")
    reply = _whole(body.get("reply")).strip()
    # The live voice session or thread that reported it has ended: it can't go back to work.
    gone = body.get("gone") is True
    error, asked = _whole(body.get("error")), _whole(body.get("asked"))
    saved = read(store)
    if not goal_id or saved.get("id") != goal_id or saved.get("turn") != turn:
        return {"outcome": "stale", "message": ""}
    if saved.get("state") not in ACTIVE:
        return {"outcome": str(saved.get("state") or "stale"), "message": ""}
    verdict: tuple[bool, str] | None = None
    if ended in CHECKED and reply:
        verdict = check(words(saved), reply)
    line = step = ""

    def change(goal: dict[str, Any]) -> dict[str, Any] | None:
        nonlocal line, step
        # Whatever happened while Rem checked (a stop, newer work) counts first.
        if goal.get("id") != goal_id or goal.get("turn") != turn or goal["state"] not in ACTIVE:
            return None
        moment = now()
        goal["turns"] = int(goal.get("turns") or 0) + 1
        goal["ended"] = ended
        # Its own words as the turn ended, for a reply to the user's question about it.
        words = _HIDDEN.sub("", reply).strip()[:SAID_CHARS]
        if words:
            goal["said"] = {"text": words, "at": _iso(moment)}
        else:
            goal.pop("said", None)
        wait: int | None = 0
        if ended == "stopped":
            goal["state"], wait = STOPPED, None
        elif ended == "paused":
            goal["state"], wait, line = PAUSED, None, "paused"
        elif ended == "refused":
            goal["state"], wait, line = NEEDS_USER, None, "refused"
            step = asked
        elif ended == "steps":
            # The action limit is the user's cap on a session: Rem never starts another.
            goal["state"], wait, line = NEEDS_USER, None, "steps"
        elif ended == "unanswered":
            goal["asked"] = int(goal.get("asked") or 0) + 1
            wait = _wait(ASK_WAITS, goal["asked"] - 1)
            line, step = "unanswered", asked
        elif ended == "failed":
            step = error
            if usage_limited_text(error):
                resets = reset_at(error, moment)
                wait = max(60, round((resets - moment).total_seconds())) if resets else USAGE_WAIT
                line = goal["waiting_for"] = "usage"
            else:
                goal["failures"] = int(goal.get("failures") or 0) + 1
                wait = max(60, _wait(WAITS, goal["failures"]))
                line = "failed"
        elif verdict is not None and verdict[0]:
            goal["state"], wait, line = DONE, None, "done"
        elif verdict is not None and verdict[1]:
            goal["state"], wait, line = NEEDS_USER, None, "needs_user"
            step = verdict[1]
        elif ended == "idle":
            goal["idle"] = int(goal.get("idle") or 0) + 1
            if goal["idle"] >= STALL_TURNS:
                goal["state"], wait, line = STALLED, None, "stalled"
                step = reply
            else:
                wait = _wait(IDLE_WAITS, goal["idle"] - 1)
        elif ended == "lost":
            # Nothing is left to go back to work in: the tick starts the next turn.
            wait = LOST_WAIT
        elif verdict is None and ended in {"turn-ended", "idle"}:
            # Rem couldn't check (its own provider failed, or the reply was empty): the next
            # turn waits a little longer each time, so a broken check never spins.
            goal["failures"] = int(goal.get("failures") or 0) + 1
            wait = _wait(WAITS, goal["failures"] - 1)
        else:
            # It got somewhere: a failure or question after this is news again.
            goal.update(idle=0, failures=0)
            goal.pop("told", None)
        if ended in {"turn-ended", "limited"}:
            # It used the screen: it is getting somewhere, so the stall count starts again.
            goal["idle"] = 0
        if ended not in {"failed"}:
            goal.pop("waiting_for", None)
        if ended != "unanswered":
            goal["asked"] = 0
        if wait == 0 and gone:
            # Nothing is left to go back to work in (live voice ended): the tick starts it.
            wait = LOST_WAIT
        if wait is None:
            goal["not_before"] = None
        elif wait == 0:
            goal.update(state=WORKING, turn_at=_iso(moment), not_before=None)
        else:
            goal.update(state=DUE, not_before=_iso(moment + timedelta(seconds=wait)))
        # Only a card about this ending has a working Continue (``live_card``).
        goal.pop("card", None)
        if line and line != "done" and not _tell(goal, line, step):
            line = ""
        return goal

    goal = _change(store, change)
    if goal.get("id") != goal_id or goal.get("turn") != turn:
        return {"outcome": "stale", "message": ""}
    state = str(goal.get("state") or "")
    if line and say is not None:
        _say_line(say, goal, line, step, now())
    notice = _notice(goal, line, step)
    log.info("RT Computer Use's turn on its goal ended (%s): %s", ended, state)
    if state == WORKING:
        return {
            "outcome": "continue",
            "message": _with_added(KEEP_GOING.format(goal=_quoted(str(goal["text"]))), goal),
        }
    if state == DUE:
        return {
            "outcome": "later",
            "message": "",
            "until": goal.get("not_before"),
            **notice,
        }
    return {"outcome": state, "message": "", **notice}


def _say_line(
    say: Callable[[str, str, dict[str, str] | None, str], None],
    goal: dict[str, Any],
    line: str,
    step: str,
    moment: datetime,
) -> None:
    """Post Rem's [line] about [goal], with its card. A line that can't be posted is logged."""
    until = _when(goal.get("not_before"))
    card = (
        None
        if line == "done"
        else {
            "goal": str(goal["id"]),
            "kind": line,
            "label": CARD_LABELS.get(line, ""),
            "step": shown(step),
        }
    )
    try:
        say(
            LINES[line].format(
                goal=_quoted(str(goal["text"])),
                at=clock_text(until, moment) if until else "",
                turns=STALL_TURNS,
            ),
            str(goal.get("request") or ""),
            card,
            str(goal["card"]) if card else f"computer-check-{uuid4().hex}",
        )
    except Exception as exc:  # noqa: BLE001 - the goal's state is saved either way
        log.warning("Rem couldn't post how RT Computer Use's goal went: %s", exc)


def _notice(goal: dict[str, Any], line: str, step: str) -> dict[str, Any]:
    title = NOTICE_TITLES.get(line)
    if not title:
        return {}
    text = shown(step) or f"It stopped working on {_quoted(str(goal['text']))}."
    return {"notice": {"title": title, "body": text[:300]}}


def live_card(goal: dict[str, Any], identity: str, card: dict[str, Any]) -> dict[str, Any]:
    """A chat line's [card] with whether Continue works on it now (``open``), and if it
    doesn't, why (``note``)."""
    same = bool(goal.get("id")) and goal.get("id") == card.get("goal")
    state = goal.get("state")
    if same and goal.get("card") == identity and state in WAITING:
        # The words of its last ending, which can differ from the line's in a request's ID.
        words = (goal.get("told") or {}).get("step", card.get("step"))
        return {**card, "step": words, "open": True, "note": ""}
    if not same:
        note = "This isn't waiting any more."
    elif state == STOPPED:
        note = "You stopped this."
    else:
        note = "RT Computer Use went on."
    return {**card, "open": False, "note": note}


def take_waiting(
    store: Any,
    goal_id: str = "",
    *,
    card: str = "",
    note: str = "",
    stopped: bool = False,
    available: bool = True,
    now: datetime | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """The user says to go on: the waiting goal, marked working with a new turn token.

    With [goal_id], only that goal, and with [card], only while that is its open card: a
    press on an older one, such as from a phone that hasn't caught up, would skip what the
    goal waits for now. [note], what they added, stays with the goal. [stopped] also takes
    one the user stopped, for words they say in chat. Returns (goal, "") or (None, why not):
    "none" when Rem has no such goal any more, "moved" for an older card, else its state,
    "working" for one that already went on. ``not_continued`` puts it back when the window
    can't take the turn. When the window is already known to be unavailable,
    keep the note without opening a turn that could restart on its own.
    """
    moment = now or _now()
    taken: dict[str, Any] | None = None
    why = "none"

    def change(goal: dict[str, Any]) -> dict[str, Any] | None:
        nonlocal taken, why
        if not goal.get("id") or (goal_id and goal["id"] != goal_id):
            return None
        state = str(goal.get("state") or "")
        if state not in WAITING and not (stopped and state == STOPPED):
            why = state
            return None
        if card and goal.get("card") != card:
            why = MOVED
            return None
        kept = ("state", "not_before", "ended", "idle", "failures", "asked", "note")
        shut = ("waiting_for", "card", "told")
        if available:
            goal["before"] = {key: goal[key] for key in (*kept, *shut) if key in goal}
        if note:
            # When there are too many, the start of the oldest goes; the newest stay whole.
            earlier = str(goal.get("note") or "")
            # Said again after the window couldn't go on, it is still one remark.
            again = earlier == note or earlier.endswith(f". {note}")
            joined = f"{earlier.rstrip(' .')}. {note}" if earlier and not again else earlier or note
            goal["note"] = (
                joined if len(joined) <= NOTE_CHARS else "…" + joined[-(NOTE_CHARS - 1) :]
            )
        if not available:
            return goal if note else None
        if goal.get("ended") == "refused":
            goal["refused_step"] = True
        # The user answered the card: it closes, and the same step again is news.
        for key in shut:
            goal.pop(key, None)
        goal.update(
            state=WORKING,
            turn=uuid4().hex,
            turn_at=_iso(moment),
            not_before=None,
            idle=0,
            failures=0,
            asked=0,
        )
        taken = dict(goal)
        return goal

    _change(store, change)
    return (taken, "") if taken is not None else (None, why)


def not_continued(store: Any, goal_id: str, turn: str) -> None:
    """The window couldn't go on with the goal: it waits as it did before Continue.

    What the user added with that Continue stays, so the next one carries it.
    """

    def change(goal: dict[str, Any]) -> dict[str, Any] | None:
        before = goal.get("before")
        if goal.get("id") != goal_id or goal.get("turn") != turn or goal["state"] != WORKING:
            return None
        if not isinstance(before, dict):
            return None
        del goal["before"]
        goal.update({key: value for key, value in before.items() if key != "note"})
        return goal

    _change(store, change)


def same_request(goal: dict[str, Any], text: str) -> str | None:
    """What [text] adds to the [goal] that waits on the user, or None when it is new work.

    Rem can hand a waiting goal's own words over again, with what the user said after them
    ("… I logged in; try again."), instead of continuing it. Only a sentence of its own that
    takes nothing back is such a remark: "Open Firefox and look up flights" or "Delete the
    backups. No, stop." is new work, which replaces the goal.
    """
    if goal.get("state") not in (NEEDS_USER, STALLED, PAUSED):
        return None
    own = str(goal.get("text") or "").rstrip(" .!?;:,")
    if not own or not text.casefold().startswith(own.casefold()):
        return None
    rest = text[len(own) :]
    remark = rest.lstrip(" .!?;:,")
    if not remark:
        return ""
    if not re.match(r"[.!?;]+\s", rest) or _NOT_ON.search(remark):
        return None
    # More than a remark after the same words is a different request.
    return remark if len(remark) <= 80 else None


def take_due(store: Any, now: datetime | None = None) -> dict[str, Any] | None:
    """The goal whose next turn is due, marked working with a new turn token; else None.

    Due means its wait is over, or a working turn died with the last backend or went
    unheard for ``LOST_AFTER``.
    """
    moment = now or _now()
    taken: dict[str, Any] | None = None

    def change(goal: dict[str, Any]) -> dict[str, Any] | None:
        nonlocal taken
        state = goal.get("state")
        if state == DUE:
            until = _when(goal.get("not_before"))
            if until is not None and until > moment:
                return None
        elif state == WORKING:
            began = _when(goal.get("turn_at")) or moment
            lost = began < BOOT and moment >= BOOT + timedelta(seconds=LOST_WAIT)
            if not lost and moment - began < timedelta(seconds=LOST_AFTER):
                return None
        else:
            return None
        # The card closes with the new turn, and opens again if no turn starts
        # (``resume_failed``). A turn that was working had closed it already.
        card = goal.pop("card", None)
        goal["before"] = {"card": card} if card and state == DUE else {}
        goal.update(state=WORKING, turn=uuid4().hex, turn_at=_iso(moment), not_before=None)
        taken = dict(goal)
        return goal

    _change(store, change)
    return taken


def resume_failed(
    store: Any,
    goal_id: str,
    turn: str,
    detail: str = "",
    *,
    say: Callable[[str, str, dict[str, str] | None, str], None] | None = None,
    now: datetime | None = None,
) -> None:
    """The window couldn't take a due turn (closed, busy, off): it waits and tries again.

    From the second time in a row, Rem says so in its chat with the window's reason,
    [detail], once for each reason.
    """
    moment = now or _now()
    tell = False

    def change(goal: dict[str, Any]) -> dict[str, Any] | None:
        nonlocal tell
        if goal.get("id") != goal_id or goal.get("turn") != turn or goal["state"] != WORKING:
            return None
        goal["failures"] = int(goal.get("failures") or 0) + 1
        goal["unstarted"] = int(goal.get("unstarted") or 0) + 1
        wait = max(60, _wait(WAITS, goal["failures"]))
        goal.update(state=DUE, not_before=_iso(moment + timedelta(seconds=wait)))
        goal.update(goal.pop("before", None) or {})
        if goal["unstarted"] >= UNSTARTED_TURNS:
            tell = _tell(goal, "unstarted", detail)
        return goal

    goal = _change(store, change)
    if tell and say is not None:
        _say_line(say, goal, "unstarted", detail, moment)


def resume_message(goal: dict[str, Any]) -> str:
    return _with_added(RESUME.format(goal=_quoted(str(goal.get("text") or ""))), goal)


def _with_added(message: str, goal: dict[str, Any]) -> str:
    return " ".join(filter(None, (message, added(goal))))


def continue_message(goal: dict[str, Any], note: str = "") -> str:
    """What RT Computer Use is told when the user presses Continue or tells Rem to go on.

    [note] is what the user added in chat just now; what they added before comes with it.
    """
    before = goal.get("before") or {}
    why = CONTINUE_WHY.get(str(goal.get("ended") or ""), "")
    earlier = str(before.get("note") or "")
    if not why and before.get("state") == NEEDS_USER:
        why = CONTINUE_STEP
    if note:
        why += CONTINUE_NOTE.format(note=_quoted(note) + ".")
    if earlier and earlier != note:
        why += CONTINUE_EARLIER.format(note=_quoted(earlier) + ".")
    if goal.get("refused_step") and goal.get("ended") != "refused":
        why += " They refused a step earlier; ask again before you take that step."
    text = CONTINUE.format(goal=_quoted(str(goal.get("text") or "")), why=why.strip())
    return " ".join(text.split())


def brief(goal: dict[str, Any]) -> dict[str, Any] | None:
    """What Rem's replies see of the goal: the user's words and fixed words, or None."""
    if not goal.get("id"):
        return None
    state = str(goal.get("state") or "")
    record: dict[str, Any] = {
        "goal": str(goal.get("text") or ""),
        "state": STATES.get(state, state),
        "since": str(goal.get("created_at") or ""),
        "turns": int(goal.get("turns") or 0),
    }
    if goal.get("note"):
        record["user_added"] = str(goal["note"])
    if state == DUE and goal.get("not_before"):
        record["next_turn_at"] = str(goal["not_before"])
        if goal.get("waiting_for") == "usage":
            record["waiting_for"] = "its provider's usage to reset"
    return record


def said(goal: dict[str, Any], *, under: str = "", now: datetime | None = None) -> str:
    """RT Computer Use's own last reply on [goal], for a Rem reply, or "".

    Only while the goal waits on the user or stalled (``SAID_STATES``), and while the words
    are fresh: within ``SAID_FRESH``, or in a reply to a message [under] the user's request
    for the goal. They can quote the screen, so they are untrusted: the caller must keep them
    from starting work.
    """
    words = goal.get("said")
    if not goal.get("id") or goal.get("state") not in SAID_STATES or not isinstance(words, dict):
        return ""
    text = str(words.get("text") or "").strip()
    at = _when(words.get("at"))
    if not text or at is None:
        return ""
    request = str(goal.get("request") or "")
    if (request and under == request) or (now or _now()) - at <= SAID_FRESH:
        return text
    return ""
