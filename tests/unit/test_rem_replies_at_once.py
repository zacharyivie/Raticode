"""Rem answers every batch of messages as soon as it is ready, beside its other replies.

A batch read while Rem still answers an earlier one gets a reply of its own at once
(rem_reply_slots) instead of waiting for that reply to finish. Each has its own Cancel,
and each reply shows under the messages it answers whichever finishes first.
"""

from __future__ import annotations

import threading
import time
from typing import Any

import pytest

from gofer.ui import rem_reply_slots as reply_slots
from gofer.ui import rem_unread as unread
from gofer.ui.rem_home import RemHome
from tests.unit.test_rem_home import home as home
from tests.unit.test_rem_home import recipe

CANCELLED = "Cancelled. Tap your request below to send it again."


def wait_for(check: Any, timeout: float = 30) -> None:
    # A deadline, not a wait: it returns as soon as the check passes.
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


class Provider:
    """A chat provider whose answer to each request waits until the test lets it go."""

    def __init__(self, home: RemHome) -> None:
        self.calls: dict[str, tuple[str, threading.Event]] = {}
        self.release: dict[str, threading.Event] = {}
        self.lock = threading.Lock()
        home.generate = self.generate

    def generate(self, prompt: str, config: dict[str, Any], cancel: threading.Event):
        # The newest request in the prompt names which one this call answers: each test
        # message's body is its request's name in capitals.
        name = next(n for n in ("FOURTH", "THIRD", "SECOND", "FIRST") if n in prompt)
        with self.lock:
            self.calls[name] = (prompt, cancel)
            gate = self.release.setdefault(name, threading.Event())
        while not gate.wait(0.01):
            if cancel.is_set():
                raise InterruptedError("stopped")
        return {"reply": f"Answer to {name.lower()}."}

    def let_go(self, name: str) -> None:
        with self.lock:
            self.release.setdefault(name, threading.Event()).set()


def chat(home: RemHome) -> dict[str, Any]:
    return home.store.conversation()


def bodies(home: RemHome) -> list[tuple[str, str]]:
    return [(m["id"], m["body"]) for m in chat(home)["messages"]]


def replies_done(home: RemHome) -> None:
    if home.conversation_worker:
        home.conversation_worker.join(10)
    for thread in list(home.reply_workers.threads.values()):
        thread.join(10)


def test_a_batch_ready_while_rem_replies_is_answered_at_once_beside_it(home: RemHome):
    provider = Provider(home)
    home.submit_message({"request_id": "first", "body": "FIRST"})
    home.tick()
    wait_for(lambda: "FIRST" in provider.calls)

    # The first reply is still being written when the second message is ready.
    home.submit_message({"request_id": "second", "body": "SECOND"})
    home.tick()
    wait_for(lambda: "SECOND" in provider.calls)
    assert "FIRST" not in provider.release or not provider.release["FIRST"].is_set()
    state = chat(home)
    assert state["conversation"]["pending"] == "first"
    assert state["conversation"]["turn_state"] == "replying"
    assert state["waiting"] == []
    # Both apps see the second reply beside the first, with its own Cancel.
    [other] = state["conversation"]["other_replies"]
    assert other["pending"] == "second" and other["turn_state"] == "replying"
    assert other["turn_label"] == unread.responding_label(1)
    # The second reply knows the first message is answered elsewhere, so it won't answer
    # it or start its work again.
    second_prompt = provider.calls["SECOND"][0]
    assert "answered_in_other_replies" in second_prompt
    assert reply_slots.ANSWERED_ELSEWHERE_RULES in second_prompt
    assert "answered_in_other_replies" not in provider.calls["FIRST"][0]

    # The second finishes first; the first is still being written.
    provider.let_go("SECOND")
    wait_for(lambda: ("reply-second", "Answer to second.") in bodies(home))
    assert "reply-first" not in {m for m, _ in bodies(home)}
    provider.let_go("FIRST")
    replies_done(home)
    home.tick()

    messages = {m["id"]: m for m in chat(home)["messages"]}
    assert [m for m, _ in bodies(home)] == ["first", "second", "reply-second", "reply-first"]
    # Each reply shows under the message it answers, whichever finished first.
    assert messages["reply-first"]["reply_root"] == "first"
    assert messages["reply-second"]["reply_root"] == "second"
    # The late reply names the message it answers, as a reply to several does.
    assert messages["reply-first"]["refers_to"] == "first"
    assert "refers_to" not in messages["reply-second"]
    # Both messages show as read, and nothing is left running.
    assert all(messages[m].get("read_at") for m in ("first", "second"))
    state = chat(home)
    assert state["conversation"]["turn_state"] == "idle"
    assert state["conversation"]["processed"] == "first"
    assert state["conversation"]["other_replies"] == []
    with home.store.read() as db:
        assert reply_slots.every(db) == {}


def test_cancelling_one_reply_leaves_the_other_running(home: RemHome):
    provider = Provider(home)
    home.submit_message({"request_id": "first", "body": "FIRST"})
    home.tick()
    wait_for(lambda: "FIRST" in provider.calls)
    home.submit_message({"request_id": "second", "body": "SECOND"})
    home.tick()
    wait_for(lambda: "SECOND" in provider.calls)

    # Cancel under the second reply stops that one alone.
    assert home.cancel_reply({"message_id": "second"}) == {
        "cancelled": True,
        "request_id": "second",
    }
    assert provider.calls["SECOND"][1].is_set()
    assert not provider.calls["FIRST"][1].is_set()
    state = chat(home)
    assert state["conversation"]["turn_state"] == "replying"
    assert state["conversation"]["pending"] == "first"
    assert state["conversation"]["other_replies"] == []
    assert ("reply-second", CANCELLED) in bodies(home)

    # A third batch then gets a reply of its own, and cancelling the first leaves it alone.
    home.submit_message({"request_id": "third", "body": "THIRD"})
    home.tick()
    wait_for(lambda: "THIRD" in provider.calls)
    assert home.cancel_reply({"message_id": "first"})["cancelled"] is True
    assert provider.calls["FIRST"][1].is_set()
    assert not provider.calls["THIRD"][1].is_set()
    state = chat(home)
    assert state["conversation"]["turn_state"] == "idle"
    assert [r["pending"] for r in state["conversation"]["other_replies"]] == ["third"]

    provider.let_go("THIRD")
    replies_done(home)
    home.tick()
    assert bodies(home) == [
        ("first", "FIRST"),
        ("second", "SECOND"),
        ("reply-second", CANCELLED),
        ("third", "THIRD"),
        ("reply-first", CANCELLED),
        ("reply-third", "Answer to third."),
    ]
    # Neither stopped call wrote an error into the chat after its Cancel.
    assert chat(home)["conversation"]["other_replies"] == []


def held_back(home: RemHome) -> list[str]:
    """Hold back the threads of replies beside the first; return the slots held back.

    Deleting the workers' ``start`` lets them start again on the next tick.
    """
    held: list[str] = []
    home.reply_workers.start = lambda rem_id, target: held.append(rem_id)  # type: ignore[method-assign]
    return held


def test_cancelling_a_reply_before_its_thread_starts_leaves_the_first_running(home: RemHome):
    provider = Provider(home)
    home.submit_message({"request_id": "first", "body": "FIRST"})
    home.tick()
    wait_for(lambda: "FIRST" in provider.calls)
    # The second reply's slot is written, but its thread waits for a later tick.
    held = held_back(home)
    home.submit_message({"request_id": "second", "body": "SECOND"})
    home.tick()
    assert held and "SECOND" not in provider.calls

    assert home.cancel_reply({"message_id": "second"}) == {
        "cancelled": True,
        "request_id": "second",
    }
    assert not provider.calls["FIRST"][1].is_set()
    assert chat(home)["conversation"]["turn_state"] == "replying"

    # The cancelled reply is dropped on the next tick instead of being started.
    del home.reply_workers.start
    home.tick()
    assert home.reply_workers.threads == {} and home.reply_workers.cancels == {}
    provider.let_go("FIRST")
    replies_done(home)
    assert ("reply-first", "Answer to first.") in bodies(home)
    assert ("reply-second", CANCELLED) in bodies(home)
    assert "SECOND" not in provider.calls
    with home.store.read() as db:
        assert reply_slots.every(db) == {}


def test_cancelling_an_added_rems_reply_before_its_thread_starts_leaves_its_first_running(
    home: RemHome,
):
    listing = home.change_rems("add", {"name": "Hamtaro", "instructions": "Security reviews"})
    ham = listing["added"]["id"]
    provider = Provider(home)
    home.submit_message({"request_id": "first", "body": "@Hamtaro FIRST"})
    home.tick()
    wait_for(lambda: "FIRST" in provider.calls)
    held = held_back(home)
    home.submit_message({"request_id": "second", "body": "@Hamtaro SECOND"})
    home.tick()
    assert held and "SECOND" not in provider.calls

    assert home.cancel_reply({"message_id": "second", "rem_id": ham})["cancelled"] is True
    assert not home.lane_workers.cancels[ham].is_set()
    assert not provider.calls["FIRST"][1].is_set()
    assert chat(home)["conversation"]["lanes"][ham]["turn_state"] == "replying"

    del home.reply_workers.start
    home.tick()
    provider.let_go("FIRST")
    for thread in list(home.lane_workers.threads.values()):
        thread.join(10)
    replies_done(home)
    assert [body for _, body in bodies(home)][2:] == [CANCELLED, "Answer to first."]
    assert "SECOND" not in provider.calls
    with home.store.read() as db:
        assert reply_slots.every(db, None) == {}


def test_messages_still_wait_for_quiet_and_are_read_together_while_rem_replies(home: RemHome):
    provider = Provider(home)
    home.submit_message({"request_id": "first", "body": "FIRST"})
    home.tick()
    wait_for(lambda: "FIRST" in provider.calls)
    home.quiet_seconds = unread.QUIET_SECONDS
    home.submit_message({"request_id": "second", "body": "SECOND part one"})
    home.submit_message({"request_id": "more", "body": "and part two"})
    sent = max(unread.sent_at(m) for m in chat(home)["waiting"])
    # Before the user goes quiet the messages wait, unread, and nothing new starts.
    assert home._promote_waiting(clock=sent + 1, others_only=True) == []
    assert [m["id"] for m in chat(home)["waiting"]] == ["second", "more"]
    assert chat(home)["conversation"]["other_replies"] == []
    # Once quiet, both are read together into one reply beside the first.
    assert home._promote_waiting(clock=sent + unread.QUIET_SECONDS, others_only=True) == [
        "second",
        "more",
    ]
    [other] = chat(home)["conversation"]["other_replies"]
    assert other["batch"] == ["second", "more"] and other["pending"] == "more"
    assert other["turn_label"] == unread.reading_label(2)
    home.tick()
    wait_for(lambda: "SECOND" in provider.calls)
    provider.let_go("SECOND")
    provider.let_go("FIRST")
    replies_done(home)
    messages = {m["id"]: m for m in chat(home)["messages"]}
    reply = messages["reply-more"]
    assert reply["refers_to"] == "second" and reply["also_refers_to"] == ["more"]


def test_rem_writes_at_most_a_few_replies_at_once(home: RemHome, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(reply_slots, "MAX_REPLIES", 2)
    provider = Provider(home)
    home.submit_message({"request_id": "first", "body": "FIRST"})
    home.tick()
    wait_for(lambda: "FIRST" in provider.calls)
    home.submit_message({"request_id": "second", "body": "SECOND"})
    home.tick()
    wait_for(lambda: "SECOND" in provider.calls)
    # A third batch waits, unread, while two replies run.
    home.submit_message({"request_id": "third", "body": "THIRD"})
    home.tick()
    assert [m["id"] for m in chat(home)["waiting"]] == ["third"]
    assert "THIRD" not in provider.calls
    # Once one of them is done, it is read.
    provider.let_go("SECOND")
    wait_for(lambda: not home.reply_workers.busy(next(iter(home.reply_workers.threads))))
    home.tick()
    home.tick()
    wait_for(lambda: "THIRD" in provider.calls)
    provider.let_go("FIRST")
    provider.let_go("THIRD")
    replies_done(home)
    assert ("reply-third", "Answer to third.") in bodies(home)


def test_a_reply_another_backend_left_is_answered_by_the_next(home: RemHome):
    home.generate = lambda prompt, config, cancel: {"reply": "Picked up."}
    home.submit_message({"request_id": "first", "body": "FIRST"})
    with home.store.connect() as db:
        home.store.message(db, "SECOND", identity="second", role="user", request_id="second")
        slot = reply_slots.start(db, home.store, ["second"], "another-backend")
    home._recover()
    with home.store.read() as db:
        assert reply_slots.every(db)[slot]["reply_owner"] == home.owner
    home._start_other_replies()
    replies_done(home)
    assert ("reply-second", "Picked up.") in bodies(home)
    home._start_other_replies()
    with home.store.read() as db:
        assert reply_slots.every(db) == {}


def test_two_replies_at_once_keep_every_task_and_memory_they_make(home: RemHome, tmp_path: Any):
    gates = {"FIRST": threading.Event(), "SECOND": threading.Event()}
    started: list[str] = []

    def generate(prompt, config, cancel):
        name = "SECOND" if "SECOND" in prompt else "FIRST"
        started.append(name)
        gates[name].wait(10)
        task = recipe(tmp_path)
        task["title"] = f"Task for {name.lower()}"
        return {
            "reply": f"Starting {name.lower()}.",
            "tasks": [task],
            "memories": [f"The user asked about {name.lower()}."],
        }

    home.generate = generate
    home.submit_message({"request_id": "first", "body": "FIRST"})
    home.tick()
    wait_for(lambda: "FIRST" in started)
    home.submit_message({"request_id": "second", "body": "SECOND"})
    home.tick()
    wait_for(lambda: "SECOND" in started)
    # Both act on their decisions at the same moment.
    gates["SECOND"].set()
    gates["FIRST"].set()
    replies_done(home)
    titles = sorted(t["title"] for t in home.store.tasks())
    assert titles == ["Task for first", "Task for second"]
    with home.store.read() as db:
        remembered = [m["text"] for m in home.store.setting(db, "memories").values()]
    assert sorted(remembered) == ["The user asked about first.", "The user asked about second."]


def test_rem_say_waits_for_the_reply_beside_the_first_to_its_own_message(home: RemHome):
    from gofer.cli.commands.rem_api import _answered
    from gofer.ui.rem_notices import messages_page

    provider = Provider(home)
    home.submit_message({"request_id": "first", "body": "FIRST"})
    home.tick()
    wait_for(lambda: "FIRST" in provider.calls)
    home.submit_message({"request_id": "second", "body": "SECOND"})
    home.tick()
    wait_for(lambda: "SECOND" in provider.calls)
    # The page a script follows names the reply beside the first, so `rem say --wait`
    # keeps waiting for the reply to its own message.
    page = messages_page(home.store, {})
    assert [r["pending"] for r in page["conversation"]["other_replies"]] == ["second"]
    assert not _answered(page, "second", True)
    provider.let_go("SECOND")
    provider.let_go("FIRST")
    replies_done(home)
    assert _answered(messages_page(home.store, {}), "second", True)


def test_an_added_rem_answers_a_second_batch_beside_its_running_reply(home: RemHome, tmp_path: Any):
    """ "@Hamtaro …" sent while Hamtaro still replies is answered at once beside that reply,
    with its own Cancel, exactly as the default Rem's batches are."""
    listing = home.change_rems("add", {"name": "Hamtaro", "instructions": "Security reviews"})
    ham = listing["added"]["id"]
    provider = Provider(home)
    home.submit_message({"request_id": "first", "body": "@Hamtaro FIRST"})
    home.tick()
    wait_for(lambda: "FIRST" in provider.calls)
    home.submit_message({"request_id": "second", "body": "@Hamtaro SECOND"})
    home.tick()
    wait_for(lambda: "SECOND" in provider.calls)
    state = chat(home)
    assert state["conversation"]["lanes"][ham]["pending"] == "first"
    [other] = state["conversation"]["other_replies"]
    assert other["rem_id"] == ham and other["pending"] == "second"
    with home.store.read() as db:
        assert reply_slots.every(db) == {}
        assert list(reply_slots.every(db, ham)) == [other["id"]]
    # Hamtaro's second reply knows its first message is answered elsewhere.
    assert "answered_in_other_replies" in provider.calls["SECOND"][0]
    # Cancel under the second stops it alone; Hamtaro's first goes on.
    assert home.cancel_reply({"message_id": "second", "rem_id": ham})["cancelled"] is True
    assert provider.calls["SECOND"][1].is_set()
    assert not provider.calls["FIRST"][1].is_set()
    assert chat(home)["conversation"]["lanes"][ham]["turn_state"] == "replying"
    provider.let_go("FIRST")
    replies_done(home)
    for thread in list(home.lane_workers.threads.values()):
        thread.join(10)
    home.tick()
    bodies_now = [body for _, body in bodies(home)]
    assert "Answer to first." in bodies_now and CANCELLED in bodies_now
    with home.store.read() as db:
        assert reply_slots.every(db, None) == {}
    # Removing Hamtaro takes its replies beside its first with it.
    home.submit_message({"request_id": "third", "body": "@Hamtaro THIRD"})
    home.tick()
    wait_for(lambda: "THIRD" in provider.calls)
    home.submit_message({"request_id": "fourth", "body": "@Hamtaro FOURTH"})
    home.tick()
    with home.store.read() as db:
        assert len(reply_slots.every(db, ham)) == 1
    home.change_rems("remove", {}, ham)
    with home.store.read() as db:
        assert reply_slots.every(db, None) == {}
    provider.let_go("THIRD")
    provider.let_go("FOURTH")
    replies_done(home)
    for thread in list(home.lane_workers.threads.values()):
        thread.join(10)
