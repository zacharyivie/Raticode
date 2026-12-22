"""Rem reads the user's unread messages together, once they have gone quiet (rem_unread).

The wait is plain code: no model is asked anything until every unread message is ready,
which is 10 seconds after the newest message and after the last keystroke or dictation.
A box left focused with a half-typed draft and no keys pressed doesn't count as typing.
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest

from gofer.ui import rem_unread as unread
from gofer.ui.rem_home import RemHome
from tests.unit.test_rem_home import home as home
from tests.unit.test_rem_home import recipe

QUIET = unread.QUIET_SECONDS


def entry(identity: str, at: float, **extra: Any) -> dict[str, Any]:
    from datetime import UTC, datetime

    return {
        "id": identity,
        "body": identity,
        "created_at": datetime.fromtimestamp(at, UTC).isoformat(),
        **extra,
    }


# The wait, on its own -----------------------------------------------------------------


def test_rem_waits_ten_seconds_after_the_newest_message():
    assert unread.QUIET_SECONDS == 10
    waiting = [entry("a", 1000.0), entry("b", 1010.0)]
    assert not unread.quiet_wait(waiting, 0.0, 1010.0 + QUIET - 1).ready
    wait = unread.quiet_wait(waiting, 0.0, 1010.0 + QUIET)
    assert wait.ready and wait.due == 1010.0 + QUIET


def test_typing_keeps_rem_waiting_and_restarts_the_ten_seconds():
    waiting = [entry("a", 1000.0)]
    # Keys pressed 2 seconds ago, long after the message: still typing.
    typing = unread.quiet_wait(waiting, 1100.0, 1102.0)
    assert typing.typing and not typing.ready
    assert unread.waiting_label(typing.typing) == unread.TYPING_LABEL
    # The 10 seconds run from the last keystroke, not from the message.
    assert not unread.quiet_wait(waiting, 1100.0, 1100.0 + QUIET - 1).ready
    assert unread.quiet_wait(waiting, 1100.0, 1100.0 + QUIET).ready


def test_a_focused_box_with_a_half_typed_draft_and_no_keys_is_not_typing():
    # The user typed half a message, then left the box focused and pressed nothing.
    # Focus never reports typing; only the old keystroke does, and it stops counting.
    waiting = [entry("a", 1000.0)]
    last_key = 1005.0
    idle = unread.quiet_wait(waiting, last_key, last_key + unread.TYPING_IDLE_SECONDS)
    assert not idle.typing
    assert unread.waiting_label(idle.typing) == unread.QUIET_LABEL
    # The wait goes on from the last activity and ends, however long the box stays focused.
    assert unread.quiet_wait(waiting, last_key, last_key + QUIET).ready
    assert unread.quiet_wait(waiting, last_key, last_key + 3600).ready


def test_messages_raticode_sends_for_the_user_never_wait_and_are_read_alone():
    workflow = entry("w", 1000.0, source="workflow")
    typed = [entry("a", 1001.0), entry("b", 1002.0, source="phone")]
    assert unread.next_batch([workflow, *typed]) == [workflow]
    assert unread.next_batch([*typed, workflow]) == typed
    # A workflow message sent just now doesn't hold typed messages back either.
    assert unread.quiet_wait([workflow], 0.0, 1000.0).ready


def test_a_shared_screen_ends_the_messages_read_together():
    waiting = [entry("a", 1.0), entry("b", 2.0, screen_capture="shot.png"), entry("c", 3.0)]
    assert [m["id"] for m in unread.next_batch(waiting)] == ["a", "b"]
    many = [entry(f"m{i}", float(i)) for i in range(unread.MAX_BATCH + 3)]
    assert len(unread.next_batch(many)) == unread.MAX_BATCH


def test_every_message_read_gets_exactly_one_reply():
    read = ["a", "b", "c"]
    # Two messages consolidated into one reply, a third answered on its own.
    targets = unread.reply_targets(read, [(["c"], "Quick answer.")])
    assert targets.reply == ["a", "b"]
    assert targets.answers == [(["c"], "Quick answer.")]
    # An answer naming messages Rem didn't read, or ones already answered, keeps its text.
    targets = unread.reply_targets(read, [(["x"], "Lost?"), (["a", "a"], "A."), (["a"], "A2.")])
    assert targets.answers == [(["a"], "A.")]
    assert targets.unplaced == ["Lost?", "A2."]
    assert targets.reply == ["b", "c"]
    # Answers covering everything still leave the reply a message to answer.
    assert unread.reply_targets(["a"], [(["a"], "A.")]).reply == ["a"]
    assert unread.reply_links(["a", "b"]) == {"refers_to": "a", "also_refers_to": ["b"]}
    assert unread.reply_links(["a"]) == {"refers_to": "a"}


# The wait in Rem's chat --------------------------------------------------------------


@pytest.fixture
def waiting_home(home: RemHome) -> RemHome:
    home.quiet_seconds = QUIET
    return home


def sent(home: RemHome) -> float:
    waiting = home.store.conversation()["waiting"]
    return max(unread.sent_at(m) for m in waiting)


def test_the_waiting_line_names_its_rems_only_when_there_are_several() -> None:
    assert unread.waiting_label(False, []) == "Waiting for more messages"
    assert unread.waiting_label(True, ["Pax"]) == "Pax is waiting for you to finish typing"
    assert (
        unread.waiting_label(False, ["Rem", "Pax"]) == "Rem and Pax are waiting for more messages"
    )
    assert (
        unread.waiting_label(True, ["Rem", "Pax", "Juno"])
        == "Rem, Pax and Juno are waiting for you to finish typing"
    )


def test_no_model_is_asked_anything_before_the_messages_are_ready(waiting_home: RemHome):
    home = waiting_home
    calls: list[str] = []

    def generate(prompt: str, config: Any, cancel: Any) -> dict[str, Any]:
        calls.append(prompt)
        return {"reply": "Hi."}

    home.generate = generate
    home.submit_message({"request_id": "one", "body": "Report how this project works"})
    home.submit_message({"request_id": "two", "body": "The Raticode project"})
    for _ in range(3):
        home.tick()
        if home.conversation_worker:
            home.conversation_worker.join(timeout=5)
    state = home.store.conversation()
    assert calls == []
    assert [m["id"] for m in state["waiting"]] == ["one", "two"]
    assert not state["messages"]
    assert state["conversation"]["turn_state"] == "waiting"
    assert state["conversation"]["turn_label"] == unread.QUIET_LABEL
    assert not state["conversation"].get("pending")
    # Nearly 10 seconds later, still nothing.
    home._promote_waiting(clock=sent(home) + QUIET - 1)
    home._reply()
    assert calls == []
    assert home.store.conversation()["conversation"]["turn_state"] == "waiting"


def test_typing_shows_the_waiting_status_and_holds_the_read(waiting_home: RemHome):
    home = waiting_home
    home.submit_message({"request_id": "one", "body": "Fix the login page"})
    message_at = sent(home)
    home.note_typing()
    conversation = home.store.conversation()["conversation"]
    assert conversation["turn_state"] == "waiting"
    assert conversation["turn_label"] == "Waiting for you to finish typing"
    # The keystroke came after the message, so the 10 seconds run from it.
    home.typed_at = message_at + 6
    home._promote_waiting(clock=message_at + QUIET + 1)
    conversation = home.store.conversation()["conversation"]
    assert conversation["turn_state"] == "waiting"
    assert conversation["turn_label"] == unread.QUIET_LABEL
    home._promote_waiting(clock=message_at + 6 + QUIET)
    assert home.store.conversation()["conversation"]["turn_state"] == "replying"


def test_a_focused_box_left_idle_doesnt_hold_rem_back(waiting_home: RemHome):
    home = waiting_home
    # The last keystroke was before the message was sent; the draft still sits in the box.
    home.submit_message({"request_id": "one", "body": "Check the build"})
    message_at = sent(home)
    home.typed_at = message_at - 2
    home._promote_waiting(clock=message_at + QUIET)
    state = home.store.conversation()
    assert state["conversation"]["turn_state"] == "replying"
    assert state["conversation"]["pending"] == "one"


def test_phone_typing_reaches_the_wait_like_desktop_typing(waiting_home: RemHome):
    from gofer.devices.desktop_control import DesktopControl

    home = waiting_home
    home.submit_message({"request_id": "one", "body": "Hello"}, source="phone")
    control = DesktopControl.__new__(DesktopControl)
    control.rem = home
    answer = control._rem_action("phone", "rem.typing", {"dictating": True}, "typing-1")
    assert answer == {"typing": True, "dictating": True}
    assert home.typed_at > 0
    assert home.store.conversation()["conversation"]["turn_label"] == unread.TYPING_LABEL


@contextmanager
def write_held(home: RemHome) -> Iterator[None]:
    """Another connection holds Rem's write lock, as a slow write does.

    Rem's writers give up after a second here, so a ping that waits for the lock fails
    quickly instead of after the usual LOCK_WAIT.
    """
    home.store.busy_timeout = 0.2
    home.store.lock_wait = 1.0
    holder = sqlite3.connect(home.store.path, timeout=0)
    holder.execute("BEGIN IMMEDIATE")
    try:
        yield
    finally:
        holder.rollback()
        holder.close()


def conversation_setting(home: RemHome) -> dict[str, Any]:
    with home.store.read() as db:
        return home.store.setting(db, "conversation")


def test_typing_while_rem_is_idle_never_waits_for_a_slow_write(waiting_home: RemHome):
    home = waiting_home
    before = conversation_setting(home)
    assert before.get("turn_state") == "idle"
    with write_held(home):
        started = time.monotonic()
        assert home.note_typing() == {"typing": True, "dictating": False}
        assert time.monotonic() - started < 0.5
    assert home.typed_at > 0
    assert conversation_setting(home) == before


def test_typing_again_while_rem_waits_never_waits_for_a_slow_write(waiting_home: RemHome):
    home = waiting_home
    home.submit_message({"request_id": "one", "body": "Fix the login page"})
    home.note_typing()
    shown = conversation_setting(home)
    assert shown["turn_label"] == unread.TYPING_LABEL
    # The line says so already: the next keystrokes have nothing to write.
    with write_held(home):
        started = time.monotonic()
        home.note_typing(dictating=True)
        assert time.monotonic() - started < 0.5
    assert conversation_setting(home) == shown


def test_unread_messages_are_read_together_in_one_call_and_marked_read(waiting_home: RemHome):
    home = waiting_home
    prompts: list[str] = []

    def generate(prompt, config, cancel):
        prompts.append(prompt)
        return {
            "reply": "I'll report how the Raticode project works.",
            "tasks": [recipe(title="Report how Raticode works", type="research")],
        }

    home.generate = generate
    home.submit_message({"request_id": "one", "body": "Report how this project works"})
    home.submit_message({"request_id": "two", "body": "The Raticode project"})
    home._promote_waiting(clock=sent(home) + QUIET)
    conversation = home.store.conversation()["conversation"]
    assert conversation["batch"] == ["one", "two"]
    assert conversation["turn_label"] == "Reading your messages"
    home._reply()
    assert len(prompts) == 1
    assert "Report how this project works" in prompts[0] and "The Raticode project" in prompts[0]
    assert unread.READ_TOGETHER_RULES in prompts[0]
    state = home.store.conversation()
    users = [m for m in state["messages"] if m["role"] == "user"]
    assert [m["id"] for m in users] == ["one", "two"]
    assert all(m["read_at"] for m in users)
    # One task for both messages, and its reply banner names both.
    assert len(home.store.tasks()) == 1
    reply = next(m for m in state["messages"] if m.get("work"))
    assert reply["refers_to"] == "one" and reply["also_refers_to"] == ["two"]
    assert state["conversation"]["turn_state"] == "idle"
    # Nothing left unread: Rem stays idle until a new message arrives.
    home.tick()
    assert home.store.conversation()["conversation"]["turn_state"] == "idle"


@pytest.mark.parametrize(
    ("bodies", "reading", "responding"),
    [
        (["Fix the login page"], "Reading your message", "Responding to your message"),
        (
            ["Report how this project works", "The Raticode project"],
            "Reading your messages",
            "Responding to your messages",
        ),
    ],
)
def test_the_status_says_message_or_messages_by_how_many_rem_read(
    waiting_home: RemHome, bodies: list[str], reading: str, responding: str
):
    home = waiting_home
    labels: list[str] = []

    def generate(prompt, config, cancel):
        labels.append(home.store.conversation()["conversation"]["turn_label"])
        return {"reply": "On it."}

    home.generate = generate
    for number, body in enumerate(bodies):
        home.submit_message({"request_id": f"m{number}", "body": body})
    home._promote_waiting(clock=sent(home) + QUIET)
    assert home.store.conversation()["conversation"]["turn_label"] == reading
    home._reply()
    assert labels == [responding]
    assert unread.reading_label(len(bodies)) == reading
    assert unread.responding_label(len(bodies)) == responding


def test_reading_state_for_one_message_has_no_batch() -> None:
    assert unread.reading_state(["m1"], "owner-1") == {
        "turn_state": "replying",
        "pending": "m1",
        "reply_owner": "owner-1",
        "turn_label": "Reading your message",
    }


def test_reading_state_for_three_messages_lists_them_as_a_batch() -> None:
    ids = ["m1", "m2", "m3"]
    state = unread.reading_state(ids, "owner-1")
    assert state == {
        "turn_state": "replying",
        "pending": "m3",
        "reply_owner": "owner-1",
        "turn_label": "Reading your messages",
        "batch": ["m1", "m2", "m3"],
    }
    assert list(state) == ["turn_state", "pending", "reply_owner", "turn_label", "batch"]
    state["batch"].append("m4")
    assert ids == ["m1", "m2", "m3"]


def test_a_message_needing_its_own_answer_gets_a_separate_reply(waiting_home: RemHome):
    home = waiting_home
    seen: list[str] = []

    def generate(prompt, config, cancel):
        seen.append(prompt)
        # Answer with the ID the prompt shows for the second message (a handle for a long one).
        import re

        handles = re.findall(
            r'"body": "What time is it\?", "created_at": "[^"]*", "id": "([^"]+)"', prompt
        )
        assert handles
        return {
            "reply": "Starting the fix.",
            "tasks": [recipe(title="Fix the login page")],
            "answers": [{"to": handles, "reply": "It's noon."}],
        }

    home.generate = generate
    home.submit_message({"request_id": "fix-login-request", "body": "Fix the login page"})
    home.submit_message({"request_id": "what-time-request", "body": "What time is it?"})
    home._promote_waiting(clock=sent(home) + QUIET)
    home._reply()
    messages = home.store.conversation()["messages"]
    answer = next(m for m in messages if m["body"] == "It's noon.")
    assert answer["refers_to"] == "what-time-request" and "also_refers_to" not in answer
    started = next(m for m in messages if m.get("work"))
    assert started["refers_to"] == "fix-login-request" and "also_refers_to" not in started
    # The answer to the later message comes after the reply to the earlier one.
    ids = [m["id"] for m in messages]
    assert ids.index(started["id"]) < ids.index(answer["id"])


def test_messages_left_unread_after_a_read_start_another_round(waiting_home: RemHome):
    home = waiting_home
    prompts: list[str] = []

    def generate(prompt: str, config: Any, cancel: Any) -> dict[str, Any]:
        prompts.append(prompt)
        return {"reply": "Done."}

    home.generate = generate
    home.submit_message({"request_id": "one", "body": "Alpha first message"})
    home._promote_waiting(clock=sent(home) + QUIET)
    # Sent while Rem replies: it waits unread for the next round.
    home.submit_message({"request_id": "two", "body": "Zebra second message"})
    home._reply()
    assert len(prompts) == 1 and "Zebra second" not in prompts[0]
    state = home.store.conversation()
    assert [m["id"] for m in state["waiting"]] == ["two"]
    home._promote_waiting(clock=sent(home) + QUIET)
    home._reply()
    assert len(prompts) == 2 and "Zebra second" in prompts[1]
    assert not home.store.conversation()["waiting"]


def test_cancel_and_edit_still_work_on_messages_read_together(waiting_home: RemHome):
    import threading

    home = waiting_home
    started = threading.Event()

    def slow(prompt, config, cancel):
        started.set()
        cancel.wait(30)
        raise InterruptedError("stopped")

    home.generate = slow
    home.submit_message({"request_id": "one", "body": "Make a report"})
    home.submit_message({"request_id": "two", "body": "About the backend"})
    home._promote_waiting(clock=sent(home) + QUIET)
    worker = threading.Thread(target=home._reply, daemon=True)
    worker.start()
    assert started.wait(10)
    assert home.cancel_reply({"message_id": "two"})["cancelled"]
    worker.join(timeout=10)
    # The newest message can be edited and sent again; its edit replaces it.
    home.generate = lambda prompt, config, cancel: {"reply": "On it."}
    home.submit_message({"request_id": "edit", "body": "About the frontend", "replaces": "two"})
    state = home.store.conversation()
    assert [m["id"] for m in state["waiting"]] == ["edit"]
    stored = home.store.find_message("two") or {}
    assert stored.get("replaced_by") == "edit"


def test_rem_say_waits_for_the_reply_to_messages_read_together():
    from gofer.cli.commands.rem_api import _answered

    state = {"pending": "b", "processed": "x", "waiting": [], "batch": ["a", "b"]}
    # The message was read with a later one, whose reply isn't written yet.
    assert not _answered({"conversation": state}, "a", True)
    state["processed"] = "b"
    assert _answered({"conversation": state}, "a", True)
    assert not _answered({"conversation": {**state, "waiting": ["c"]}}, "c", True)
    # Read while that reply ran, so answered by a reply of its own beside it.
    beside = {"pending": "d", "processed": None, "batch": ["c", "d"]}
    assert not _answered({"conversation": {**state, "other_replies": [beside]}}, "c", True)
    assert _answered({"conversation": {**state, "other_replies": []}}, "c", True)


# The countdown and Read now ------------------------------------------------------------


def test_the_waiting_line_counts_down_to_the_read_but_not_while_typing(waiting_home: RemHome):
    from datetime import datetime

    home = waiting_home
    home.submit_message({"request_id": "one", "body": "Fix the login page"})
    message_at = sent(home)
    home._promote_waiting(clock=message_at + 6)
    conversation = home.store.conversation()["conversation"]
    assert conversation["turn_label"] == unread.QUIET_LABEL
    # The apps count down to this: 10 seconds after the newest message.
    due = datetime.fromisoformat(conversation["read_due_at"]).timestamp()
    assert due == pytest.approx(message_at + QUIET)
    # Typing keeps restarting the wait, so the line shows no countdown.
    home.note_typing()
    conversation = home.store.conversation()["conversation"]
    assert conversation["turn_label"] == unread.TYPING_LABEL
    assert "read_due_at" not in conversation
    # Once read, nothing counts down any more.
    home.typed_at = 0.0
    home._promote_waiting(clock=message_at + QUIET)
    conversation = home.store.conversation()["conversation"]
    assert conversation["turn_state"] == "replying"
    assert "read_due_at" not in conversation


def test_read_now_reads_every_waiting_message_together_at_once(waiting_home: RemHome):
    import time

    home = waiting_home
    prompts: list[str] = []

    def generate(prompt, config, cancel):
        prompts.append(prompt)
        return {"reply": "On it."}

    home.generate = generate
    home.submit_message({"request_id": "one", "body": "Report how this project works"})
    home.submit_message({"request_id": "two", "body": "The Raticode project"})
    home._promote_waiting(clock=sent(home) + 1)
    assert home.store.conversation()["conversation"]["turn_state"] == "waiting"
    # About a second later, long before the 10 seconds end, the user presses Read now. A
    # keystroke just before the press doesn't hold it back either.
    home.typed_at = time.time()
    assert time.time() < sent(home) + QUIET
    answer = home.read_now()
    assert answer == {"read": ["one", "two"]}
    state = home.store.conversation()
    conversation = state["conversation"]
    assert state["waiting"] == []
    assert conversation["turn_state"] == "replying"
    assert conversation["batch"] == ["one", "two"] and conversation["pending"] == "two"
    assert conversation["turn_label"] == "Reading your messages"
    assert "read_due_at" not in conversation
    # One reply reads both, in one model call.
    home._reply()
    assert len(prompts) == 1
    assert "Report how this project works" in prompts[0] and "The Raticode project" in prompts[0]


def test_read_now_while_rem_replies_reads_them_into_a_reply_of_their_own(waiting_home: RemHome):
    home = waiting_home
    home.submit_message({"request_id": "one", "body": "Check the build"})
    home.read_now()
    assert home.store.conversation()["conversation"]["turn_state"] == "replying"
    # Sent while Rem replies to the first: it waits for the user to go quiet...
    home.submit_message({"request_id": "two", "body": "And the tests"})
    home.submit_message({"request_id": "three", "body": "And the docs"})
    home._promote_waiting(clock=sent(home) + 1, others_only=True)
    assert [m["id"] for m in home.store.conversation()["waiting"]] == ["two", "three"]
    # ...and Read now reads them together at once, beside the first reply.
    assert home.read_now() == {"read": ["two", "three"]}
    after = home.store.conversation()
    assert after["waiting"] == []
    assert after["conversation"]["pending"] == "one"
    [other] = after["conversation"]["other_replies"]
    assert other["batch"] == ["two", "three"] and other["pending"] == "three"


def test_read_now_with_nothing_waiting_reads_nothing(waiting_home: RemHome):
    assert waiting_home.read_now() == {"read": []}
    assert waiting_home.store.conversation()["conversation"].get("turn_state") in {None, "idle"}


# Edit and Take back before Rem reads ---------------------------------------------------


def test_an_edit_takes_the_unread_message_s_place_and_restarts_the_wait(waiting_home: RemHome):
    from datetime import datetime

    home = waiting_home
    home.submit_message({"request_id": "one", "body": "Check the build"})
    home.submit_message({"request_id": "two", "body": "And the tests on Linux"})
    home.submit_message({"request_id": "three", "body": "Then report back"})
    first_due = sent(home) + QUIET
    home._promote_waiting(clock=sent(home) + 6)
    assert home.store.conversation()["conversation"]["read_due_at"]
    # Edit under "two": the edit goes in its place, not at the end.
    accepted = home.submit_message(
        {"request_id": "two-edit", "body": "And the tests on macOS", "replaces": "two"}
    )
    assert accepted == {
        "accepted": True,
        "request_id": "two-edit",
        "waiting": True,
        "replaced": "two",
    }
    state = home.store.conversation()
    assert [m["id"] for m in state["waiting"]] == ["one", "two-edit", "three"]
    assert state["waiting"][1]["body"] == "And the tests on macOS"
    assert state["conversation"]["turn_state"] == "waiting"
    # Rem never read the old text, so nothing of it is kept.
    assert home.store.find_message("two", waiting=True) is None
    assert "And the tests on Linux" not in str(state)
    # The quiet wait starts again from the edit.
    edited_at = unread.sent_at(state["waiting"][1])
    assert edited_at >= first_due - QUIET
    home._promote_waiting(clock=edited_at + QUIET - 1)
    conversation = home.store.conversation()["conversation"]
    assert conversation["turn_state"] == "waiting"
    due = datetime.fromisoformat(conversation["read_due_at"]).timestamp()
    assert due == pytest.approx(edited_at + QUIET)
    home._promote_waiting(clock=edited_at + QUIET)
    conversation = home.store.conversation()["conversation"]
    assert conversation["turn_state"] == "replying"
    assert conversation["batch"] == ["one", "two-edit", "three"]


@pytest.mark.parametrize("phone_first", [True, False], ids=["phone-first", "desktop-first"])
def test_only_the_first_edit_of_an_unread_message_is_queued(
    waiting_home: RemHome, phone_first: bool
):
    from gofer.ui.rem_home_models import RemConflict

    home = waiting_home
    home.submit_message({"request_id": "one", "body": "Check the build"})
    desktop = {"request_id": "desktop", "body": "Check Linux", "replaces": "one"}
    phone = {"request_id": "phone", "body": "Check macOS", "replaces": "one"}
    first, late = (phone, desktop) if phone_first else (desktop, phone)
    accepted = home.submit_message(first, source="phone" if phone_first else None)
    assert accepted["replaced"] == "one"
    with pytest.raises(RemConflict, match="already edited or taken back"):
        home.submit_message(late, source=None if phone_first else "phone")
    assert home.submit_message(first, source="phone" if phone_first else None) == accepted
    [queued] = home.store.conversation()["waiting"]
    assert queued["id"] == first["request_id"] and queued["body"] == first["body"]
    assert home.store.find_message(late["request_id"], waiting=True) is None


def test_take_back_removes_an_unread_message_and_hands_it_back(waiting_home: RemHome):
    import time

    from gofer.ui.rem_home_models import RemConflict

    home = waiting_home
    home.submit_message({"request_id": "one", "body": "Delete the old branches"})
    home.submit_message({"request_id": "two", "body": "Check the build"})
    home._promote_waiting(clock=sent(home) + 1)
    taken = home.take_back("one")["taken_back"]
    assert taken["id"] == "one" and taken["body"] == "Delete the old branches"
    state = home.store.conversation()
    assert [m["id"] for m in state["waiting"]] == ["two"]
    assert state["conversation"]["turn_state"] == "waiting"
    assert home.store.find_message("one", waiting=True) is None
    # The last one taken back leaves nothing to wait for: the chat is free again.
    home.take_back("two")
    conversation = home.store.conversation()["conversation"]
    assert conversation["turn_state"] == "idle"
    assert "read_due_at" not in conversation
    # Rem never reads them, however long it waits.
    home._promote_waiting(clock=time.time() + 3600)
    assert not home.store.conversation()["messages"]
    with pytest.raises(RemConflict, match="isn't waiting for Rem any more"):
        home.take_back("one")
    # A message Raticode sent for the user isn't the user's to take back.
    with home.store.connect() as db:
        conversation = home.store.setting(db, "conversation")
        conversation["waiting"] = [{"id": "after-r1", "body": "Next", "source": "after"}]
        home.store.set_setting(db, "conversation", conversation)
    with pytest.raises(ValueError, match="Only a message you wrote"):
        home.take_back("after-r1")


def test_edit_and_take_back_are_refused_once_rem_has_read_the_message(waiting_home: RemHome):
    from gofer.ui.rem_home import ALREADY_READ
    from gofer.ui.rem_home_models import RemConflict

    home = waiting_home
    home.submit_message({"request_id": "one", "body": "Check the build"})
    home.read_now()
    assert home.store.conversation()["conversation"]["pending"] == "one"
    assert ALREADY_READ == "Rem has already read this message. Cancel the reply to change it."
    with pytest.raises(RemConflict) as took:
        home.take_back("one")
    assert str(took.value) == ALREADY_READ
    with pytest.raises(RemConflict) as edited:
        home.submit_message({"request_id": "edit", "body": "Check the tests", "replaces": "one"})
    assert str(edited.value) == ALREADY_READ
    state = home.store.conversation()
    # Nothing changed: the message Rem read stays, and the edit went nowhere.
    assert [m["id"] for m in state["messages"]] == ["one"]
    assert state["waiting"] == []
    assert home.store.find_message("edit", waiting=True) is None
