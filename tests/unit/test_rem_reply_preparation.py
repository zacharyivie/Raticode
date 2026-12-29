"""How a Rem chat reply prepares its prompt: no writer's lock, and a timed log line.

On 14 Dec 2026 one reply spent 524 s preparing its prompt and 8.8 s in the model. The
reply read its settings through a write transaction, which waits behind every other
writer, and nothing logged which part of the preparation was slow.
"""

from __future__ import annotations

import logging
import re
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import AbstractContextManager
from typing import Any

import pytest

from gofer.ui.rem_home import RemHome
from tests.unit.test_rem_home import home as home


def test_reply_reads_its_settings_without_a_write_transaction(
    home: RemHome, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect = home.store.connect
    replying: list[bool] = []
    asked: list[bool] = []
    # The function that opened each write transaction between the start of the reply
    # and the model call, whatever its name.
    writes_before_the_model: list[str] = []

    def watched(*, write: bool = True) -> AbstractContextManager[Any]:
        if write and replying and not asked:
            writes_before_the_model.append(sys._getframe(1).f_code.co_name)
        return connect(write=write)

    def generate(prompt: str, config: dict[str, Any], cancel: Any) -> dict[str, Any]:
        asked.append(True)
        return {"reply": "Hello.", "tasks": [], "memories": []}

    monkeypatch.setattr(home.store, "connect", watched)
    home.generate = generate
    home.submit_message({"request_id": "settings-read", "body": "How are you?"})
    replying.append(True)
    home._reply()

    assert asked
    # Only the turn label and the draft reply may write before the model answers; the
    # settings are read without one. Never empty, so the watch can't miss every write.
    assert writes_before_the_model
    assert set(writes_before_the_model) == {"_turn_label", "_new_draft"}
    assert home.store.conversation()["messages"][-1]["body"] == "Hello."


@pytest.fixture
def info_logs(caplog: pytest.LogCaptureFixture) -> Iterator[pytest.LogCaptureFixture]:
    with caplog.at_level(logging.INFO, logger="gofer.ui.rem_reply_prompt"):
        yield caplog


def test_reply_logs_how_long_each_part_of_its_preparation_took(
    home: RemHome, info_logs: pytest.LogCaptureFixture
) -> None:
    home.submit_message({"request_id": "timed", "body": "What's running?"})
    home._reply()

    lines = [r.getMessage() for r in info_logs.records if "prepared a reply's prompt" in r.message]
    assert len(lines) == 1, lines
    match = re.fullmatch(
        r"Rem prepared a reply's prompt in [\d.]+ s \((.*)\), side by side [\d.]+ s", lines[0]
    )
    assert match, lines[0]
    steps = dict(part.rsplit(" ", 2)[0:2] for part in match.group(1).split(", "))
    # In the order they were read one after another before they ran side by side.
    assert list(steps) == ["recall", "tasks", "setups", "board", "workspace", "self_work"]
    for seconds in steps.values():
        float(seconds)
    # Times only: the user's words never reach the log.
    assert "running" not in lines[0]


def test_the_reply_reads_its_tasks_while_rem_waits_for_quiet(
    home: RemHome, monkeypatch: pytest.MonkeyPatch
) -> None:
    from gofer.ui import rem_unread as unread

    with home.store.connect() as db:
        home.store.put(db, "tasks", {"id": "listed", "title": "Listed task", "prompt": "x"})
    reads: list[str] = []
    read = home.prompt_tasks.read

    def counted() -> Any:
        reads.append(threading.current_thread().name)
        return read()

    monkeypatch.setattr(home.prompt_tasks, "read", counted)
    home.quiet_seconds = unread.QUIET_SECONDS
    home.submit_message({"request_id": "early", "body": "Hello"})
    sent = max(unread.sent_at(m) for m in home.store.conversation()["waiting"])

    # Still waiting for quiet: nothing is read as a message yet, but the tasks are.
    assert home._promote_waiting(clock=sent + 1) == []
    deadline = time.monotonic() + 30
    while home._preparing or not reads:
        assert time.monotonic() < deadline
        time.sleep(0.05)
    assert reads == ["rem-reply-prepare"]
    # Once per newest waiting message.
    assert home._promote_waiting(clock=sent + 2) == []
    assert reads == ["rem-reply-prepare"]

    # The reply then lists the tasks read back then, as nothing changed since.
    views = home.prompt_tasks.read()
    assert [t["id"] for t in views.tasks] == ["listed"]
    assert home.prompt_tasks.read() is views


def test_the_prompts_kept_task_views_match_a_fresh_read_without_traces_or_config(
    home: RemHome,
) -> None:
    from gofer.ui.rem_home_store import RUN_SIDE_FIELDS

    def put_run(task: str, number: int, state: str = "succeeded") -> None:
        with home.store.connect() as db:
            home.store.put(
                db,
                "runs",
                {
                    "id": f"{task}-run-{number}",
                    "task_id": task,
                    "occurrence": f"{task}:{number}",
                    "state": state,
                    "created_at": f"2026-12-14T00:{number:02d}:00+00:00",
                    "worker_result": "Done.",
                    "config": {"provider": "codex"},
                    "worker_traces": [{"type": "tool", "output": "y" * 5000}],
                },
            )

    def fresh() -> list[dict[str, Any]]:
        views = home.store.tasks()
        for view in views:
            for run in [*view["recent_runs"], view["active_run"], view["last_run"]]:
                for key in RUN_SIDE_FIELDS:
                    (run or {}).pop(key, None)
        return views

    with home.store.connect() as db:
        for name in ("one", "two"):
            home.store.put(db, "tasks", {"id": name, "title": name, "prompt": f"Do {name}"})
    put_run("one", 1)
    put_run("two", 1)
    assert home.prompt_tasks.read().tasks == fresh()
    put_run("two", 2, state="executing")
    with home.store.connect() as db:
        home.store.put(db, "tasks", {"id": "three", "title": "three", "prompt": "Do three"})
    kept = home.prompt_tasks.read().tasks
    assert kept == fresh()
    assert [t["prompt"] for t in kept] == ["Do one", "Do two", "Do three"]


# On 15-22 Dec 2026 a reply spent a median 6.9 s (p90 29.7 s) preparing its prompt, its
# slow reads one after another; spoken phrases waited for the reply before them and only
# then started recall, which took 25-28 s on a session's first phrase.

SESSION = "voice-session-1"


def spoken(home: RemHome, identity: str, body: str, session: str = SESSION) -> None:
    home.submit_message(
        {"request_id": identity, "body": body, "voice": True, "voice_session": session}
    )


def test_the_reply_runs_its_slow_reads_side_by_side(
    home: RemHome, monkeypatch: pytest.MonkeyPatch, info_logs: pytest.LogCaptureFixture
) -> None:
    from gofer.ui.rem_home_recall import RemRecall

    # Each read waits at the barrier for all the others: read one after another, the
    # first would wait alone until the barrier gives up.
    together = threading.Barrier(6, timeout=10)
    threads: set[str] = set()

    def meets(result: Any) -> Any:
        threads.add(threading.current_thread().name)
        together.wait()
        return result

    gather = RemRecall.gather
    read_tasks = home.prompt_tasks.read
    board = home.kanban.for_prompt
    monkeypatch.setattr(RemRecall, "gather", lambda self, *a, **k: meets(gather(self, *a, **k)))
    monkeypatch.setattr(home.prompt_tasks, "read", lambda: meets(read_tasks()))
    monkeypatch.setattr(home.kanban, "for_prompt", lambda: meets(board()))
    monkeypatch.setattr(home, "_worktree_setups", lambda roots: meets([]))
    monkeypatch.setattr(home, "context", lambda query: meets({}))
    self_work = home.self_work_for

    class Listed:
        def __init__(self, inner: Any) -> None:
            self.inner = inner

        def for_prompt(self) -> Any:
            return meets(self.inner.for_prompt())

    monkeypatch.setattr(home, "self_work_for", lambda rem: Listed(self_work(rem)))
    home.submit_message({"request_id": "side-by-side", "body": "What's running?"})
    home._reply()

    assert not together.broken
    assert len(threads) == 6, threads
    assert home.store.conversation()["messages"][-1]["role"] == "rem"
    line = next(
        r.getMessage() for r in info_logs.records if "prepared a reply's prompt" in r.message
    )
    assert ", side by side " in line


def test_reads_made_early_are_used_only_for_the_same_words_in_the_same_session(
    home: RemHome, monkeypatch: pytest.MonkeyPatch
) -> None:
    from concurrent.futures import Future

    from gofer.ui.rem_home_recall import RemRecall
    from gofer.ui.rem_reply_prompt import EarlyReads, voice_read_key

    asked: list[str] = []
    gather = RemRecall.gather

    def counted(self: RemRecall, request: Any, query: str, **kwargs: Any) -> Any:
        asked.append(query)
        return gather(self, request, query, **kwargs)

    monkeypatch.setattr(RemRecall, "gather", counted)
    prompts: list[str] = []

    def generate(prompt: str, config: dict[str, Any], cancel: Any) -> dict[str, Any]:
        prompts.append(prompt)
        return {"reply": "OK.", "tasks": [], "memories": []}

    home.generate = generate

    def early(session: str, words: str) -> EarlyReads:
        reads: Future[dict[str, Any]] = Future()
        reads.set_result(
            {
                "recall": {
                    "history": [],
                    "threads": [],
                    "linked_threads": [],
                    "linked_threads_total": 0,
                },
                "workspace": {"early_marker": words},
            }
        )
        return EarlyReads(key=voice_read_key(session, words), at=time.monotonic(), reads=reads)

    # Read for other words: dropped, and the reply reads recall and the workspace itself.
    home._early_voice = early(SESSION, "open the mail")
    spoken(home, "phrase-1", "open the calendar")
    home._reply()
    assert asked == ["open the calendar"]
    assert "early_marker" not in prompts[-1]
    assert home._early_voice is None

    # The same words in another session: dropped too.
    home._early_voice = early("another-session", "play some music")
    spoken(home, "phrase-2", "play some music")
    home._reply()
    assert asked == ["open the calendar", "play some music"]
    assert "early_marker" not in prompts[-1]

    # The same words in the same session: used, so the reply doesn't read recall again.
    home._early_voice = early(SESSION, "next song")
    spoken(home, "phrase-3", "next song")
    home._reply()
    assert asked == ["open the calendar", "play some music"]
    assert '"early_marker": "next song"' in prompts[-1]


def test_spoken_words_go_on_without_recall_that_runs_over_its_time(
    home: RemHome, monkeypatch: pytest.MonkeyPatch, info_logs: pytest.LogCaptureFixture
) -> None:
    from gofer.ui import rem_reply_prompt
    from gofer.ui.rem_home_recall import RemRecall

    monkeypatch.setattr(rem_reply_prompt, "VOICE_RECALL_SECONDS", 0.2)
    slow = threading.Event()
    gather = RemRecall.gather

    def stuck(self: RemRecall, *args: Any, **kwargs: Any) -> Any:
        slow.wait(10)
        return gather(self, *args, **kwargs)

    monkeypatch.setattr(RemRecall, "gather", stuck)
    try:
        spoken(home, "spoken-slow", "scroll down")
        began = time.monotonic()
        home._reply()
        assert time.monotonic() - began < 5
        assert home.store.conversation()["messages"][-1]["role"] == "rem"
        line = next(
            r.getMessage() for r in info_logs.records if "prepared a reply's prompt" in r.message
        )
        assert line.endswith("; recall over 0 s, left out")
        assert any("without recall" in r.getMessage() for r in info_logs.records)

        # A typed message still waits for recall, however long it takes.
        info_logs.clear()
        home.submit_message({"request_id": "typed-slow", "body": "Hello"})
        threading.Timer(0.5, slow.set).start()
        home._reply()
        line = next(
            r.getMessage() for r in info_logs.records if "prepared a reply's prompt" in r.message
        )
        assert "left out" not in line
    finally:
        slow.set()


def test_a_spoken_phrase_waits_for_the_reply_to_the_one_before_and_reads_early(
    home: RemHome, monkeypatch: pytest.MonkeyPatch
) -> None:
    from gofer.ui import rem_unread as unread
    from gofer.ui.rem_reply_prompt import voice_read_key

    home.quiet_seconds = 0
    contexts: list[str] = []

    def context(query: str) -> dict[str, Any]:
        contexts.append(query)
        return {}

    monkeypatch.setattr(home, "context", context)
    with home.store.connect() as db:
        conversation = home.store.setting(db, "conversation")
        conversation.update(turn_state="replying", pending="phrase-0")
        home.store.set_setting(db, "conversation", conversation)
    # Rem answers this session's phrase 0 now.
    home._voice_answering["phrase-0"] = SESSION
    spoken(home, "phrase-1", "go left")
    spoken(home, "phrase-2", "actually go right")

    # Neither goes beside the reply to phrase 0: they wait, in order, to be read together.
    assert home._promote_waiting() == []
    with home.store.read() as db:
        waiting = home.store.setting(db, "conversation")["waiting"]
    assert [m["id"] for m in waiting] == ["phrase-1", "phrase-2"]
    assert [m["id"] for m in unread.next_batch(waiting)] == ["phrase-1", "phrase-2"]
    early = home._early_voice
    assert early is not None
    assert early.key == voice_read_key(SESSION, "go left\n\nactually go right")
    early.reads.result(timeout=10)
    assert contexts[-1] == "go left\n\nactually go right"

    # Words from another session aren't held for it.
    home._voice_answering["phrase-0"] = "another-session"
    assert home._promote_waiting() == ["phrase-1", "phrase-2"]


def test_words_still_being_heard_are_read_for_before_the_phrase_ends(
    home: RemHome, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Live voice waits about two seconds of silence before a phrase counts as finished.
    Rem uses that time for the reply's slow reads."""
    from gofer.ui.rem_home_recall import RemRecall

    session = "0f9b7c2e-4a51-4f7b-9a43-2b6c1d0e8f11"
    asked: list[str] = []
    gather = RemRecall.gather

    def counted(self: RemRecall, request: Any, query: str, **kwargs: Any) -> Any:
        asked.append(query)
        return gather(self, request, query, **kwargs)

    monkeypatch.setattr(RemRecall, "gather", counted)
    home.generate = lambda *_: {"reply": "OK.", "tasks": [], "memories": []}

    assert home.note_hearing(session, "open my mail") == {"ok": True, "reading": True}
    early = home._early_voice
    assert early is not None
    early.reads.result(timeout=10)
    # Nothing is said, stored or answered yet.
    assert home.store.conversation()["messages"] == []
    # The finished phrase may be written with other punctuation: the same reads serve it.
    spoken(home, "phrase-1", "Open my mail.", session)
    home._reply()
    assert asked == ["open my mail"]

    # Other words: the reply reads for what was said.
    home.note_hearing(session, "close my")
    early = home._early_voice
    assert early is not None
    early.reads.result(timeout=10)
    spoken(home, "phrase-2", "close my browser", session)
    home._reply()
    assert asked == ["open my mail", "close my", "close my browser"]


def test_reading_ahead_runs_once_at_a_time_and_not_behind_a_reply(
    home: RemHome, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = "0f9b7c2e-4a51-4f7b-9a43-2b6c1d0e8f11"
    go = threading.Event()

    def context(query: str) -> dict[str, Any]:
        go.wait(10)
        return {}

    monkeypatch.setattr(home, "context", context)
    assert home.note_hearing(session, "go left")["reading"] is True
    first = home._early_voice
    assert first is not None
    # The words changed while it still reads: no second one beside it.
    assert home.note_hearing(session, "go left at the light")["reading"] is False
    assert home._early_voice is first
    go.set()
    first.reads.result(timeout=10)
    # Behind this session's own reply, the phrase gets its early reads once it waits.
    home._voice_answering["phrase-0"] = session
    assert home.note_hearing(session, "go right")["reading"] is False
    assert home.note_hearing(session, "  ")["reading"] is False
    with pytest.raises(ValueError):
        home.note_hearing("not a session", "go right")


def test_early_reads_carry_the_interruption_and_stop_drops_them(
    home: RemHome, monkeypatch: pytest.MonkeyPatch
) -> None:
    from gofer.ui.rem_reply_prompt import voice_read_key

    session = "0f9b7c2e-4a51-4f7b-9a43-2b6c1d0e8f11"
    monkeypatch.setattr(home, "context", lambda query: {})
    with home.store.connect() as db:
        conversation = home.store.setting(db, "conversation")
        conversation.update(turn_state="replying", pending="phrase-0")
        home.store.set_setting(db, "conversation", conversation)
    home._voice_answering["phrase-0"] = session
    home.submit_message(
        {
            "request_id": "phrase-1",
            "body": "go left",
            "voice": True,
            "voice_session": session,
            "voice_interruption": 2,
        }
    )
    early = home._early_voice
    assert early is not None
    # Heard after the second takeover: reads for the same words before it never fit.
    assert early.key == voice_read_key(session, "go left", 2)
    assert early.key != voice_read_key(session, "go left", 1)
    early.reads.result(timeout=10)
    # Another session's stop leaves them; this session's stop drops them.
    home.note_live_voice("stopped", "1f9b7c2e-4a51-4f7b-9a43-2b6c1d0e8f11")
    assert home._early_voice is early
    home.note_live_voice("stopped", session)
    assert home._early_voice is None
    with pytest.raises(ValueError):
        home.note_live_voice("paused", session)
    with pytest.raises(ValueError):
        home.submit_message({"request_id": "x", "body": "hi", "voice_interruption": 1})
