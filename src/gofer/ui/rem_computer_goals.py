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
  chat;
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
times in a row stall it (``stalled``), since sending it back can't help then; the user tells
Rem to continue. Every report carries the goal's ID and its turn's token, so a report from a
turn that was replaced, stopped or lost changes nothing.

Lines in Rem's chat and what Rem's replies see of the goal (``brief``) are fixed words around
the user's own instruction: nothing RT Computer Use read off the screen reaches Rem's chat.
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
# Only while the goal waits on the user (a step only they can take, a refused step, their
# action limit) or stalled: then its words say what the user must do. A finished, working or
# due goal leaves them out, so ordinary replies aren't decided twice (rem_home._screen_safe).
SAID_STATES = (NEEDS_USER, STALLED)
# Control and invisible formatting characters, which could hide words from the user.
_HIDDEN = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")

_lock = threading.Lock()

# What RT Computer Use's thread is told. Fixed words around the user's instruction: never
# the check's or the screen's words, which a page can write.
KEEP_GOING = (
    "Rem checked your last reply against the user's goal, {goal}, and it isn't finished "
    "yet. Keep going from where you are now, without asking whether to continue. Don't end "
    "your turn until the goal is done. If something only the user can get past is in the "
    "way, such as a sign-in, a payment or a choice only they can make, ask with "
    "computer_ask instead of ending your turn."
)
RESUME = (
    "Rem is picking up the user's goal for you again: {goal}. Look at the screen first to "
    "see where things stand, then keep going from there without asking whether to "
    "continue. Don't end your turn until the goal is done. If something only the user can "
    "get past is in the way, such as a sign-in, a payment or a choice only they can make, "
    "ask with computer_ask instead of ending your turn."
)

# Rem's lines in its chat, under the user's request. Fixed words only.
LINES = {
    "done": "RT Computer Use finished {goal}.",
    "needs_user": (
        "RT Computer Use stopped before finishing {goal}: the next step is one only you can "
        "take. Ask me what it needs, or read its thread. Tell me when to continue."
    ),
    "refused": (
        "RT Computer Use stopped working on {goal} after you refused a step. Tell me when to "
        "continue."
    ),
    "steps": (
        "RT Computer Use stopped working on {goal} when it reached your action limit. Tell "
        "me when to continue."
    ),
    "unanswered": (
        "RT Computer Use needs your answer on its bar to keep working on {goal}. I'll ask "
        "again at {at}. Tell me to stop if you want it to end."
    ),
    "usage": (
        "RT Computer Use ran out of usage while working on {goal}. I'll start it again at {at}."
    ),
    "failed": "RT Computer Use's turn on {goal} failed. I'll try again at {at}.",
    "stalled": (
        "RT Computer Use ended {turns} turns in a row on {goal} without using your screen, "
        "so I stopped sending it back. Tell me to continue and I'll hand it over again."
    ),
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
        goal.pop("previous", None)
        return goal

    _change(store, change)


def refused(store: Any, goal_id: str) -> None:
    """The desktop didn't take the new goal: the one before it stays as it was."""

    def change(goal: dict[str, Any]) -> dict[str, Any] | None:
        if goal.get("id") != goal_id:
            return None
        previous = goal.get("previous")
        return dict(previous) if isinstance(previous, dict) and previous.get("id") else {}

    _change(store, change)


def stop(store: Any, why: str = "stopped") -> bool:
    """The user stopped RT Computer Use: the goal is never started again. True if one was."""
    stopped = False

    def change(goal: dict[str, Any]) -> dict[str, Any] | None:
        nonlocal stopped
        if goal.get("state") not in ACTIVE:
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


def report(
    store: Any,
    body: dict[str, Any],
    *,
    check: Callable[[str, str], tuple[bool, bool] | None],
    say: Callable[[str, str], None] | None = None,
    now: Callable[[], datetime] = _now,
) -> dict[str, Any]:
    """Settle how RT Computer Use's work on the goal ended, and whether it goes on now.

    [body] has "goal" and "turn" (the goal's ID and turn token the desktop got), "ended"
    (``ENDINGS``), "reply" (its last words), "error" (a failed turn's error) and "gone"
    (true when what reported it can't go back to work, as when live voice ended: a goal that
    would go on now waits for the tick instead). [check]
    (goal, reply) → (done, needs_user), or None when Rem couldn't tell; it runs outside the
    database lock. [say](text, request) posts Rem's line in its chat.

    The answer has "outcome": "continue" with "message" when the same thread or live voice
    goes back to work now; "later" with "until" when the backend's tick starts its next
    turn; "stale" for a goal or turn that is no longer current; otherwise the goal's new
    state, after which nothing starts it again until the user says so.
    """
    goal_id, turn = str(body.get("goal") or ""), str(body.get("turn") or "")
    ended = str(body.get("ended") or "")
    reply = str(body.get("reply") or "").strip()
    # The live voice session or thread that reported it has ended: it can't go back to work.
    gone = body.get("gone") is True
    error = str(body.get("error") or "")
    saved = read(store)
    if not goal_id or saved.get("id") != goal_id or saved.get("turn") != turn:
        return {"outcome": "stale", "message": ""}
    if saved.get("state") not in ACTIVE:
        return {"outcome": str(saved.get("state") or "stale"), "message": ""}
    verdict: tuple[bool, bool] | None = None
    if ended in CHECKED and reply:
        verdict = check(str(saved["text"]), reply)
    line = ""

    def change(goal: dict[str, Any]) -> dict[str, Any] | None:
        nonlocal line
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
            goal["state"], wait = PAUSED, None
        elif ended == "refused":
            goal["state"], wait, line = NEEDS_USER, None, "refused"
        elif ended == "steps":
            # The action limit is the user's cap on a session: Rem never starts another.
            goal["state"], wait, line = NEEDS_USER, None, "steps"
        elif ended == "unanswered":
            goal["asked"] = int(goal.get("asked") or 0) + 1
            wait = _wait(ASK_WAITS, goal["asked"] - 1)
            line = "unanswered" if goal["asked"] == 1 else ""
        elif ended == "failed":
            if usage_limited_text(error):
                resets = reset_at(error, moment)
                wait = max(60, round((resets - moment).total_seconds())) if resets else USAGE_WAIT
                line = "usage" if goal.get("waiting_for") != "usage" else ""
                goal["waiting_for"] = "usage"
            else:
                goal["failures"] = int(goal.get("failures") or 0) + 1
                wait = max(60, _wait(WAITS, goal["failures"]))
                line = "failed" if goal["failures"] == 1 else ""
        elif verdict is not None and verdict[0]:
            goal["state"], wait, line = DONE, None, "done"
        elif verdict is not None and verdict[1]:
            goal["state"], wait, line = NEEDS_USER, None, "needs_user"
        elif ended == "idle":
            goal["idle"] = int(goal.get("idle") or 0) + 1
            if goal["idle"] >= STALL_TURNS:
                goal["state"], wait, line = STALLED, None, "stalled"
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
            goal.update(idle=0, failures=0)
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
        return goal

    goal = _change(store, change)
    if goal.get("id") != goal_id or goal.get("turn") != turn:
        return {"outcome": "stale", "message": ""}
    state = str(goal.get("state") or "")
    if line and say is not None:
        until = _when(goal.get("not_before"))
        try:
            say(
                LINES[line].format(
                    goal=_quoted(str(goal["text"])),
                    at=clock_text(until, now()) if until else "",
                    turns=STALL_TURNS,
                ),
                str(goal.get("request") or ""),
            )
        except Exception as exc:  # noqa: BLE001 - the answer still goes back
            log.warning("Rem couldn't post how RT Computer Use's goal went: %s", exc)
    log.info("RT Computer Use's turn on its goal ended (%s): %s", ended, state)
    if state == WORKING:
        return {
            "outcome": "continue",
            "message": KEEP_GOING.format(goal=_quoted(str(goal["text"]))),
        }
    if state == DUE:
        return {"outcome": "later", "message": "", "until": goal.get("not_before")}
    return {"outcome": state, "message": ""}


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
        goal.update(state=WORKING, turn=uuid4().hex, turn_at=_iso(moment), not_before=None)
        taken = dict(goal)
        return goal

    _change(store, change)
    return taken


def resume_failed(store: Any, goal_id: str, turn: str, now: datetime | None = None) -> None:
    """The window couldn't take a due turn (closed, busy, off): it waits and tries again."""
    moment = now or _now()

    def change(goal: dict[str, Any]) -> dict[str, Any] | None:
        if goal.get("id") != goal_id or goal.get("turn") != turn or goal["state"] != WORKING:
            return None
        goal["failures"] = int(goal.get("failures") or 0) + 1
        wait = max(60, _wait(WAITS, goal["failures"]))
        goal.update(state=DUE, not_before=_iso(moment + timedelta(seconds=wait)))
        return goal

    _change(store, change)


def resume_message(goal: dict[str, Any]) -> str:
    return RESUME.format(goal=_quoted(str(goal.get("text") or "")))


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
