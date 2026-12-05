"""Cancel beside Rem's progress line: stopping a reply Rem is still reading or thinking about."""

from __future__ import annotations

import threading
import time
from typing import Any

import pytest

from gofer.ui.rem_home import RemHome, cancellable_request
from tests.unit.test_rem_home import TIMED_OUT, chat_provider, recipe
from tests.unit.test_rem_home import home as home
from tests.unit.test_rem_home import instant_chat_retries as instant_chat_retries

CANCELLED = "Cancelled. Tap your request below to send it again."


def wait_for(check: Any, timeout: float = 30) -> None:
    # A deadline, not a wait: it returns as soon as the check passes.
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


def replying_in_background(home: RemHome) -> threading.Thread:
    worker = threading.Thread(target=home._reply, daemon=True)
    worker.start()
    return worker


def chat(home: RemHome) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    snapshot = home.store.conversation()
    return snapshot["conversation"], snapshot["messages"]


def test_cancel_while_rem_thinks_stops_the_provider_call_and_frees_the_chat(home: RemHome):
    calls: list[threading.Event] = []
    stopped = threading.Event()

    def generate(prompt, config, cancel):
        calls.append(cancel)
        # A provider that never answers: only Cancel ends this call.
        if cancel.wait(30):
            stopped.set()
            raise InterruptedError("stopped")
        return {"reply": "Too late."}

    home.generate = generate
    home.submit_message({"request_id": "hi", "body": "Summarize the repo"})
    worker = replying_in_background(home)
    wait_for(lambda: calls)
    conversation, _ = chat(home)
    assert conversation["turn_label"] == "Responding to your message"
    assert cancellable_request(conversation) == "hi"

    assert home.cancel_reply({"message_id": "hi"}) == {"cancelled": True, "request_id": "hi"}
    # The chat is free at once, before the provider call has even unwound.
    conversation, messages = chat(home)
    assert conversation["turn_state"] == "idle"
    assert conversation["turn_label"] is None
    assert cancellable_request(conversation) == ""
    # The message stays, with a short note and a suggestion that puts it back in the box.
    assert [m["body"] for m in messages] == ["Summarize the repo", CANCELLED]
    assert messages[-1]["suggestions"] == ["Summarize the repo"]
    assert stopped.wait(10), "the provider call was never told to stop"
    worker.join(10)
    assert not worker.is_alive()
    # One call, no retry and no error message after the note.
    assert len(calls) == 1
    assert [m["body"] for m in chat(home)[1]] == ["Summarize the repo", CANCELLED]


def test_cancel_during_a_retry_wait_ends_the_wait_and_never_asks_again(
    home: RemHome, monkeypatch: pytest.MonkeyPatch
):
    import gofer.ui.rem_home as rem_home_module
    from gofer.ui.rem_home_provider import ProviderFailure

    # A long wait before the retry, so only Cancel can end it within the test.
    monkeypatch.setattr(rem_home_module, "CHAT_TIMEOUT_RETRY_SECONDS", (60, 60))
    chat_provider(home)
    calls: list[str] = []

    def generate(prompt, config, cancel):
        calls.append(prompt)
        raise ProviderFailure("claude_code", TIMED_OUT)

    home.generate = generate
    home.submit_message({"request_id": "hi", "body": "hi"})
    worker = replying_in_background(home)
    notice = "Rem timed out waiting for Claude Code. Retrying (attempt 2 of 3)"
    wait_for(lambda: chat(home)[0].get("turn_label") == notice)
    assert cancellable_request(chat(home)[0]) == "hi"

    started = time.monotonic()
    assert home.cancel_reply({})["cancelled"] is True
    worker.join(10)
    assert not worker.is_alive()
    assert time.monotonic() - started < 10, "the retry wait didn't end at Cancel"
    assert len(calls) == 1
    conversation, messages = chat(home)
    assert conversation["turn_state"] == "idle" and conversation["turn_label"] is None
    assert [m["body"] for m in messages] == ["hi", CANCELLED]


def test_cancel_after_the_reply_arrived_changes_nothing(home: RemHome):
    home.generate = lambda prompt, config, cancel: {"reply": "Hi."}
    home.submit_message({"request_id": "hi", "body": "hi"})
    home._reply()
    before = chat(home)
    assert home.cancel_reply({"message_id": "hi"}) == {"cancelled": False, "request_id": "hi"}
    assert home.cancel_reply({}) == {"cancelled": False, "request_id": None}
    assert chat(home) == before
    assert [m["body"] for m in before[1]] == ["hi", "Hi."]


def test_cancel_once_rem_acts_on_its_reply_leaves_the_task_it_starts(home: RemHome, tmp_path: Any):
    home.generate = lambda prompt, config, cancel: {
        "reply": "Starting it.",
        "tasks": [recipe(tmp_path)],
    }
    tried: list[dict[str, Any]] = []
    acting = home._start_acting

    def start_acting(pending: str) -> None:
        acting(pending)
        # The user's Cancel arrives just as Rem starts the task.
        tried.append(home.cancel_reply({"message_id": pending}))

    home._start_acting = start_acting  # type: ignore[method-assign]
    home.submit_message({"request_id": "build", "body": "Build it"})
    home._reply()
    assert tried == [{"cancelled": False, "request_id": "build"}]
    _, messages = chat(home)
    assert messages[-1]["body"] == "Starting it."
    assert CANCELLED not in [m["body"] for m in messages]
    assert [t["title"] for t in home.store.tasks()] == ["Check the feature"]


def test_cancel_names_the_message_it_means(home: RemHome):
    """A Cancel tapped for one message never stops the reply to a newer one."""
    calls: list[threading.Event] = []

    def generate(prompt, config, cancel):
        calls.append(cancel)
        cancel.wait(30)
        raise InterruptedError("stopped")

    home.generate = generate
    home.submit_message({"request_id": "second", "body": "second"})
    worker = replying_in_background(home)
    wait_for(lambda: calls)
    assert home.cancel_reply({"message_id": "first"}) == {
        "cancelled": False,
        "request_id": "first",
    }
    assert not calls[0].is_set()
    assert chat(home)[0]["turn_state"] == "replying"
    with pytest.raises(ValueError):
        home.cancel_reply({"message_id": 5})
    assert home.cancel_reply({"message_id": "second"})["cancelled"] is True
    worker.join(10)
    assert not worker.is_alive()


def test_a_cancelled_reply_never_writes_into_the_next_message(home: RemHome):
    """The stopped call may still stream text or reach a retry; the next turn stays clean."""
    calls: list[threading.Event] = []
    release = threading.Event()

    def generate(prompt, config, cancel):
        calls.append(cancel)
        if len(calls) == 1:
            release.wait(30)
            # Late output from the cancelled call, after the user sent something new.
            home._turn_label("Reading earlier messages")
            home._drafting.sink("Half a stale reply")
            raise InterruptedError("stopped")
        return {"reply": "Fresh answer."}

    home.generate = generate
    home.submit_message({"request_id": "old", "body": "old question"})
    worker = replying_in_background(home)
    wait_for(lambda: calls)
    assert home.cancel_reply({"message_id": "old"})["cancelled"] is True
    # The chat is free, so the next message starts a reply of its own at once.
    assert home.submit_message({"request_id": "new", "body": "new question"}) == {
        "accepted": True,
        "request_id": "new",
    }
    release.set()
    worker.join(10)
    assert not worker.is_alive()
    conversation, _ = chat(home)
    assert conversation["pending"] == "new"
    assert conversation["turn_label"] == "Reading your message"
    assert not conversation.get("draft_reply")
    # Rem's tick starts the next reply, with a cancel of its own, once the old one ended.
    home.tick()
    assert home.conversation_worker is not None
    home.conversation_worker.join(10)
    _, messages = chat(home)
    assert [m["body"] for m in messages] == [
        "old question",
        CANCELLED,
        "new question",
        "Fresh answer.",
    ]
