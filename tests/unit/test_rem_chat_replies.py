"""Replies in Rem's chat group under the message they reply to (rem_chat_replies)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from gofer.ui import rem_chat_replies
from gofer.ui.chat_jobs import ChatJobs
from gofer.ui.chat_steering import ChatSteering
from gofer.ui.rem_home import RemHome
from gofer.ui.rem_home_store import RemHomeStore


def roots(store: RemHomeStore) -> dict[str, str | None]:
    with store.read() as db:
        return {
            str(identity): root
            for identity, root in db.execute(
                "SELECT id, json_extract(body, '$.reply_root') FROM messages ORDER BY seq"
            )
        }


def add_run(store: RemHomeStore, db: Any, run_id: str, occurrence: str) -> None:
    db.execute(
        "INSERT INTO runs(id, task, occurrence, state, body) VALUES(?,?,?,?,?)",
        (run_id, "task-1", occurrence, "queued", json.dumps({"id": run_id})),
    )


def test_a_reply_its_answers_and_a_task_update_join_the_root_message(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    with store.connect() as db:
        store.message(db, "Here is the plan.", identity="reply-ask")
        store.message(
            db, "Can you also fix the login?", identity="u2", role="user", refers_to="reply-ask"
        )
        # Rem's answer to that reply, its task card and its files all go with it.
        store.message(db, "On it.", identity="reply-u2")
        add_run(store, db, "run-1", "message:u2:0")
        store.message(
            db,
            "Started Fix the login.",
            identity="queued-run-1",
            work={"task_id": "t", "run_id": "run-1"},
        )
        store.message(db, "Here is the file.", identity="files-u2")
        # The task's update replies to its card, which is already a reply: same root.
        store.message(
            db, "Fixed.", identity="finished-run-1-0", kind="task_update", refers_to="queued-run-1"
        )
        # A reply to a reply joins the first message's replies.
        store.message(db, "Thanks!", identity="u3", role="user", refers_to="finished-run-1-0")
        store.message(db, "You're welcome.", identity="reply-u3", rem_id="cody")
    assert roots(store) == {
        "reply-ask": None,
        "u2": "reply-ask",
        "reply-u2": "reply-ask",
        "queued-run-1": "reply-ask",
        "files-u2": "reply-ask",
        "finished-run-1-0": "reply-ask",
        "u3": "reply-ask",
        "reply-u3@cody": "reply-ask",
    }
    # A phone opening the group's files reads its replies by its first message alone.
    assert [m["id"] for m in store.group_replies("reply-ask", roles=("rem",))] == [
        "reply-u2",
        "queued-run-1",
        "files-u2",
        "finished-run-1-0",
        "reply-u3@cody",
    ]
    assert [m["id"] for m in store.group_replies("reply-ask")][1] == "reply-u2"
    assert store.group_replies("reply-u2") == []


def test_a_prompt_rem_answers_becomes_a_conversation_thread(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    with store.connect() as db:
        store.message(db, "Fix the build", identity="u1", role="user")
        store.message(db, "And the docs", identity="u2", role="user")
        # Read together: the answer's banners name both; it joins the request it answers.
        store.message(db, "Both done.", identity="reply-u2", refers_to="u1", also_refers_to=["u2"])
        # A reply to something no longer stored stays where it is.
        store.message(db, "What about this?", identity="u3", role="user", refers_to="gone")
    assert roots(store) == {"u1": None, "u2": None, "reply-u2": "u2", "u3": None}


def test_every_task_message_joins_the_request_the_task_came_from(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    with store.connect() as db:
        store.message(db, "Fix the build", identity="u1", role="user")
        store.message(db, "On it.", identity="reply-u1")
        add_run(store, db, "run-1", "message:u1:0")
        work = {"task_id": "task-1", "run_id": "run-1"}
        store.message(db, "Started Fix the build.", identity="queued-run-1", work=work)
        # The notice after a restart names no message, yet goes with the task's request.
        store.message(
            db,
            "I’m checking the saved thread and results so I can pick up where it stopped.",
            identity="recovery-run-1-1",
            kind="task_update",
            work=work,
        )
        store.message(db, "Fixed.", identity="finished-run-1-1", kind="task_update", work=work)
        # Rem's answer to another prompt goes in that prompt's thread, even showing the card.
        store.message(db, "Is it done?", identity="u2", role="user")
        store.message(db, "Still running.", identity="reply-u2", work=work)
        # Started again from that later prompt: the task's own thread gets the message.
        store.message(
            db,
            "Started again with new instructions.",
            identity="restarted-run-1-2-u2",
            kind="task_update",
            work=work,
        )
    assert roots(store) == {
        "u1": None,
        "reply-u1": "u1",
        "queued-run-1": "u1",
        "recovery-run-1-1": "u1",
        "finished-run-1-1": "u1",
        "u2": None,
        "reply-u2": "u2",
        "restarted-run-1-2-u2": "u1",
    }


def test_a_task_with_no_request_groups_under_the_card_that_started_its_run(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    with store.connect() as db:
        add_run(store, db, "run-9", "ticket:REM-9:1")
        work = {"task_id": "task-1", "run_id": "run-9"}
        # Its own start notice has nothing to go with: it stays top level, as before.
        store.message(db, "Started REM-9.", identity="queued-run-9", work=work)
        store.message(db, "filler", identity="filler")
        store.message(
            db,
            "Checking where it stopped.",
            identity="recovery-run-9-1",
            kind="task_update",
            work=work,
        )
        # A task card with no run and no request stays top level too.
        store.message(db, "Held.", identity="held-x", work={"task_id": "other", "run_id": ""})
    assert roots(store) == {
        "queued-run-9": None,
        "filler": None,
        "recovery-run-9-1": "queued-run-9",
        "held-x": None,
    }


def test_messages_from_before_groups_join_them_once(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    with store.connect() as db:
        rows: list[dict[str, Any]] = [
            {"id": "queued-run-3", "role": "rem", "body": "Started.", "work": {"run_id": "run-3"}},
            {"id": "finished-run-3-0", "role": "rem", "body": "Done.", "refers_to": "queued-run-3"},
            {"id": "u5", "role": "user", "body": "Why?", "refers_to": "finished-run-3-0"},
            {"id": "reply-u5@cody", "role": "rem", "rem_id": "cody", "body": "Because."},
            {"id": "u6", "role": "user", "body": "Plain question"},
            {"id": "reply-u6", "role": "rem", "body": "Plain answer"},
        ]
        for row in rows:
            db.execute("INSERT INTO messages(id, body) VALUES(?, ?)", (row["id"], json.dumps(row)))
        assert rem_chat_replies.stamp_existing(db) == 4
    assert roots(store) == {
        "queued-run-3": None,
        "finished-run-3-0": "queued-run-3",
        "u5": "queued-run-3",
        "reply-u5@cody": "queued-run-3",
        "u6": None,
        "reply-u6": "u6",
    }
    # A data folder already stamped isn't read again when the store opens.
    with store.connect() as db:
        db.execute("UPDATE messages SET body=json_remove(body, '$.reply_root') WHERE id='u5'")
    RemHomeStore(tmp_path)
    assert roots(store)["u5"] is None


def test_the_window_brings_whole_groups_and_roots_sum_up_tasks_and_files(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    report = tmp_path / "report.html"
    report.write_text("<p>ok</p>")
    with store.connect() as db:
        store.message(
            db,
            "Started.",
            identity="queued-run-4",
            work={"task_id": "t4", "run_id": "run-4", "state": "queued"},
        )
        for number in range(5):
            store.message(db, f"filler {number}")
        store.message(
            db,
            f"Checked it: [report]({report}).",
            identity="finished-run-4-0",
            refers_to="queued-run-4",
            work={"task_id": "t4", "run_id": "run-4", "state": "blocked"},
            files=[{"name": "report.html", "path": str(report)}],
        )
        store.message(db, "Retry it", identity="u7", role="user", refers_to="queued-run-4")
        store.message(
            db,
            "Started it again.",
            identity="reply-u7",
            work={"task_id": "t4", "run_id": "run-5", "state": "executing"},
        )
        store.message(
            db,
            f"Done: [report]({report}).",
            identity="finished-run-5-0",
            refers_to="reply-u7",
            work={"task_id": "t4", "run_id": "run-5", "state": "succeeded"},
        )
    window = store.conversation(limit=3)["messages"]
    assert [m["id"] for m in window] == ["u7", "reply-u7", "finished-run-5-0"]
    extras = store.reply_extras(window)
    # The root and the reply before the window come along, oldest first.
    assert [m["id"] for m in extras] == ["queued-run-4", "finished-run-4-0"]
    from gofer.ui.file_mentions import with_file_mentions

    window, extras = with_file_mentions(window), with_file_mentions(extras)
    rem_chat_replies.summarize(window, extras)
    summary = extras[0]["replies"]
    assert summary["count"] == 4
    assert summary["ids"] == ["finished-run-4-0", "u7", "reply-u7", "finished-run-5-0"]
    # One entry per task, its newest card, leading to the card that started it.
    assert [(t["task_id"], t["state"], t["message_id"]) for t in summary["tasks"]] == [
        ("t4", "succeeded", "queued-run-4")
    ]
    # The report was sent and linked twice; it is listed once.
    assert [f["path"] for f in summary["files"]] == [str(report)]
    assert all("replies" not in m for m in window)


def test_an_unread_reply_shows_in_its_group_before_rem_reads_it(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    with store.connect() as db:
        store.message(db, "Started.", identity="card")
        conversation = store.setting(db, "conversation")
        conversation["waiting"] = [{"id": "u8", "body": "And this?", "refers_to": "card"}]
        store.set_setting(db, "conversation", conversation)
    assert store.conversation()["waiting"][0]["reply_root"] == "card"


@pytest.fixture
def home(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("gofer.core.command_slots.memory_hold", lambda: None)
    data = tmp_path_factory.mktemp("rem-data")

    async def source(**_kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        yield {"type": "final", "message": {"body": "Done."}}

    instance = RemHome(
        data,
        source=source,
        jobs=ChatJobs(data),
        steering=ChatSteering(data),
        authorize=lambda c, r: None,
        generate=lambda p, c, e: {"reply": "Hello.", "tasks": [], "memories": []},
        start=False,
        quiet_seconds=0,
    )
    instance.configure({"provider": "codex", "model": "cli-default"})
    yield instance
    instance.close()
    instance.jobs.close()
    instance.steering.close()


def task(title: str, **patch: Any) -> dict[str, Any]:
    return {
        "title": title,
        "type": "research",
        "prompt": f"Do {title}",
        "schedule": {"kind": "once", "timezone": "UTC"},
        "acceptance_criteria": [],
        **patch,
    }


def test_several_new_tasks_each_get_their_own_message(home: RemHome):
    later = {"kind": "once", "timezone": "UTC", "at": "2099-01-01T09:00:00Z"}
    home.generate = lambda p, c, e: {
        "reply": "I'm starting two tasks and scheduling one.",
        "tasks": [task("First"), task("Second"), task("Third", schedule=later)],
    }
    home.submit_message({"request_id": "ask-three", "body": "Do three things"})
    home._reply()
    messages = [m for m in home.store.conversation()["messages"] if m["role"] != "user"]
    # The reply stands alone; each task follows in its own message with its card.
    assert messages[0]["id"] == "reply-ask-three"
    assert messages[0]["body"] == "I'm starting two tasks and scheduling one."
    assert "work" not in messages[0]
    cards = [(m["body"], m["work"]["title"]) for m in messages[1:]]
    assert cards == [
        ("Started First.", "First"),
        ("Started Second.", "Second"),
        ("Scheduled Third.", "Third"),
    ]
    # The answer and every card go in the request's thread, which shows the tasks outside.
    assert {m.get("reply_root") for m in messages} == {"ask-three"}


def test_one_new_task_keeps_the_reply_on_its_card_in_the_requests_replies(home: RemHome):
    home.generate = lambda p, c, e: {"reply": "Starting it.", "tasks": [task("Only")]}
    home.submit_message({"request_id": "ask-one", "body": "Do one thing"})
    home._reply()
    rem = [m for m in home.store.conversation()["messages"] if m["role"] != "user"]
    assert [(m["body"], m["work"]["title"], m.get("reply_root")) for m in rem] == [
        ("Starting it.", "Only", "ask-one")
    ]


def test_rems_answer_to_a_reply_and_its_tasks_join_the_replies(home: RemHome):
    with home.store.connect() as db:
        home.store.message(db, "Audit done.", identity="audit")
    home.generate = lambda p, c, e: {
        "reply": "Fixing both.",
        "tasks": [task("Fix A"), task("Fix B")],
    }
    home.submit_message(
        {"request_id": "fix-them", "body": "Fix what it found", "refers_to": "audit"}
    )
    home._reply()
    joined = {m["id"]: m.get("reply_root") for m in home.store.conversation()["messages"]}
    assert joined.pop("audit") is None
    assert set(joined.values()) == {"audit"}
    assert len(joined) == 4  # the user's reply, Rem's reply and one card for each task


def test_conversation_threads_list_newest_activity_first_with_pins_names_and_read_marks(
    tmp_path: Path,
):
    store = RemHomeStore(tmp_path)
    with store.connect() as db:
        store.message(db, "Old answer", identity="r0")
        store.message(db, "Why?", identity="u0", role="user", refers_to="r0")
        store.message(db, "Because.", identity="reply-u0")
        # As when a data folder from before this list opens: what it holds starts read.
        db.execute("DELETE FROM settings WHERE key=?", (rem_chat_replies.THREADS_SETTING,))
    RemHomeStore(tmp_path)
    with store.connect() as db:
        store.message(db, "## Fix the login\n\nIt fails on Safari.", identity="u1", role="user")
        add_run(store, db, "run-1", "message:u1:0")
        store.message(
            db,
            "Started Fix the login.",
            identity="queued-run-1",
            work={"task_id": "task-1", "run_id": "run-1"},
        )
        store.message(db, "Here's a release plan.", identity="p2")
        store.message(db, "Move it a week", identity="u2", role="user", refers_to="p2")
        store.message(db, "Moved.", identity="reply-u2")
    listed = store.conversation()["conversation_threads"]
    assert [(t["id"], t["title"], t["replies"], t["unread"], t["running"]) for t in listed] == [
        ("p2", "Here's a release plan.", 2, True, False),
        ("u1", "Fix the login", 1, True, True),
        ("r0", "Old answer", 2, False, False),
    ]
    # A new message in an older thread moves it to the top; the user's own doesn't make it
    # unread.
    with store.connect() as db:
        store.message(db, "And the docs?", identity="u3", role="user", refers_to="r0")
    listed = store.conversation()["conversation_threads"]
    assert [t["id"] for t in listed] == ["r0", "p2", "u1"]
    assert listed[0]["unread"] is False
    renamed = store.change_conversation_thread("u1", {"title": "  Login  bug ", "pinned": True})
    assert (renamed["title"], renamed["renamed"], renamed["pinned"]) == ("Login bug", True, True)
    assert store.change_conversation_thread("u1", {"read": True})["unread"] is False
    assert store.change_conversation_thread("r0", {"read": False})["unread"] is True
    # An empty name goes back to the first message's words.
    assert store.change_conversation_thread("u1", {"title": ""})["title"] == "Fix the login"
    with pytest.raises(KeyError):
        store.change_conversation_thread("u3", {"pinned": True})
    with pytest.raises(ValueError):
        store.change_conversation_thread("u1", {"pinned": "yes"})
    # A reply after the read mark makes it unread again.
    with store.connect() as db:
        store.message(db, "Fixed.", identity="f1", refers_to="queued-run-1")
    [login] = [t for t in store.conversation()["conversation_threads"] if t["id"] == "u1"]
    assert login["unread"] is True


def test_a_self_work_card_no_one_answered_yet_is_a_conversation_thread_with_no_replies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    store = RemHomeStore(tmp_path)
    with store.connect() as db:
        store.message(db, "Here's a release plan.", identity="p1")
        store.message(db, "Ship it", identity="u1", role="user", refers_to="p1")
        # Self-work starts a task with no request: its card starts a thread alone.
        add_run(store, db, "run-9", "ticket:REM-9:1")
        store.message(
            db,
            "Started “Audit the dev branch” while you were away.",
            identity="queued-run-9",
            work={"task_id": "task-1", "run_id": "run-9"},
            rem_id="cody",
        )
        # A line with no task, or a message of yours no one answered, starts none.
        store.message(db, "Self-work is on.", identity="note")
        store.message(db, "Anyone there?", identity="u2", role="user")
    listed = store.conversation()["conversation_threads"]
    assert [
        (t["id"], t["replies"], t["unread"], t["running"], t["started_by"], t["rems"])
        for t in listed
    ] == [
        ("queued-run-9", 0, True, True, "cody", ["cody"]),
        ("p1", 1, False, False, "rem", ["rem"]),
    ]
    assert listed[0]["title"] == "Started “Audit the dev branch” while you were away."
    # It pins, renames and marks read like any other.
    changed = store.change_conversation_thread(
        "queued-run-9", {"pinned": True, "title": "Dev audit", "read": True}
    )
    assert (changed["pinned"], changed["title"], changed["unread"], changed["replies"]) == (
        True,
        "Dev audit",
        False,
        0,
    )
    with pytest.raises(KeyError):
        store.change_conversation_thread("note", {"pinned": True})
    # A pinned one stays listed however many threads come after it; an unpinned one past
    # the limit drops off like any other.
    monkeypatch.setattr(rem_chat_replies, "MAX_THREADS", 1)
    with store.connect() as db:
        store.message(db, "Started REM-10.", identity="queued-10", work={"task_id": "t10"})
        store.message(db, "Started REM-11.", identity="queued-11", work={"task_id": "t11"})
    assert [t["id"] for t in store.conversation()["conversation_threads"]] == [
        "queued-11",
        "queued-run-9",
    ]
    # Its first reply counts.
    with store.connect() as db:
        store.message(db, "What did it find?", identity="u3", role="user", refers_to="queued-run-9")
    [audit] = [t for t in store.conversation()["conversation_threads"] if t["id"] == "queued-run-9"]
    assert audit["replies"] == 1


def test_conversation_threads_name_who_started_them_and_every_rem_that_wrote_in_them(
    tmp_path: Path,
):
    store = RemHomeStore(tmp_path)
    with store.connect() as db:
        # Your message, answered by Rem, then by Cody, then by Rem again.
        store.message(db, "Fix the login", identity="u1", role="user")
        store.message(db, "On it.", identity="reply-u1")
        store.message(db, "I'll check Safari.", identity="reply-u1", rem_id="cody")
        store.message(db, "Done", identity="u1b", role="user", refers_to="reply-u1")
        store.message(db, "Thanks.", identity="reply-u1b")
        # A thread Cody started, which only you answered so far.
        store.message(db, "Self-work found a flaky test.", identity="sw1", rem_id="cody")
        store.message(db, "Skip it", identity="u2", role="user", refers_to="sw1")
        # One the default Rem started.
        store.message(db, "Here's the plan.", identity="p1")
        store.message(db, "Go", identity="u3", role="user", refers_to="p1")
    threads = {t["id"]: t for t in store.conversation()["conversation_threads"]}
    assert (threads["u1"]["started_by"], threads["u1"]["rems"]) == ("user", ["rem", "cody"])
    assert (threads["sw1"]["started_by"], threads["sw1"]["rems"]) == ("cody", ["cody"])
    assert (threads["p1"]["started_by"], threads["p1"]["rems"]) == ("rem", ["rem"])


def test_unread_threads_you_started_or_replied_in_are_for_you_and_come_back_there_after_read(
    tmp_path: Path,
):
    store = RemHomeStore(tmp_path)
    with store.connect() as db:
        # One you started, which Rem answered.
        store.message(db, "Fix the login", identity="u1", role="user")
        store.message(db, "On it.", identity="reply-u1")
        # One Rem started that you replied in, and Rem answered you.
        store.message(db, "Here's a release plan.", identity="p1")
        store.message(db, "Move it a week", identity="u2", role="user", refers_to="p1")
        store.message(db, "Moved.", identity="reply-u2")
        # A self-work card no one answered, and a thread only Rems wrote in.
        store.message(db, "Started REM-9.", identity="queued-9", work={"task_id": "t9"})
        store.message(db, "Audit done.", identity="a1", rem_id="cody")
        store.message(db, "Two flaky tests.", identity="a2", refers_to="a1")

    def listed() -> dict[str, tuple[bool, bool, bool]]:
        return {
            t["id"]: (t["unread"], t["involved"], t["for_you"])
            for t in store.conversation()["conversation_threads"]
        }

    assert listed() == {
        "u1": (True, True, True),
        "p1": (True, True, True),
        "queued-9": (True, False, False),
        "a1": (True, False, False),
    }
    # Read, it goes to Read like any other; so does Mark all read's mark on each.
    for root in ("u1", "p1", "queued-9", "a1"):
        changed = store.change_conversation_thread(root, {"read": True})
        assert (changed["unread"], changed["for_you"]) == (False, False)
    assert {key: value[2] for key, value in listed().items()} == dict.fromkeys(
        ("u1", "p1", "queued-9", "a1"), False
    )
    # New activity in a thread you took part in brings it back to For you, not Unread; in
    # one you never wrote in, to Unread.
    with store.connect() as db:
        store.message(db, "Fixed on Safari too.", identity="f1", refers_to="reply-u1")
        store.message(db, "Moved again.", identity="f2", refers_to="p1", rem_id="cody")
        store.message(db, "Fixed one.", identity="f3", refers_to="a1")
    now = listed()
    assert (now["u1"], now["p1"], now["a1"]) == (
        (True, True, True),
        (True, True, True),
        (True, False, False),
    )
    # Your first reply in a thread makes it yours: Rem's answer to it lands in For you.
    with store.connect() as db:
        store.message(db, "Which ones?", identity="u3", role="user", refers_to="a1")
    assert listed()["a1"] == (False, True, False)
    with store.connect() as db:
        store.message(db, "These two.", identity="f4", refers_to="a1")
    assert listed()["a1"] == (True, True, True)
    # Mark as unread puts a thread you took part in back in For you too.
    store.change_conversation_thread("u1", {"read": True})
    assert store.change_conversation_thread("u1", {"read": False})["for_you"] is True
    assert store.change_conversation_thread("queued-9", {"read": False})["for_you"] is False


def test_starting_an_old_task_again_from_a_new_prompt_posts_in_the_tasks_own_thread(
    home: RemHome,
):
    home.generate = lambda p, c, e: {"reply": "Starting it.", "tasks": [task("Fix login")]}
    home.submit_message({"request_id": "ask-1", "body": "Fix the login"})
    home._reply()
    [listed] = home.store.conversation()["messages"][1:]
    task_id = listed["work"]["task_id"]
    home.generate = lambda p, c, e: {
        "reply": "I'll add that to the login fix.",
        "tasks": [],
        "controls": [{"task_id": task_id, "action": "follow_up", "message": "Also cover Safari."}],
    }
    home.submit_message({"request_id": "ask-2", "body": "Make sure Safari works too"})
    home._reply()
    messages = home.store.conversation()["messages"]
    by_id = {m["id"]: m for m in messages}
    # The answer goes in the new prompt's thread; the task's thread says it started again.
    assert by_id["reply-ask-2"]["reply_root"] == "ask-2"
    [again] = [m for m in messages if m["id"].startswith("restarted-")]
    assert again["reply_root"] == "ask-1"
    assert again["work"]["task_id"] == task_id
    threads = {t["id"]: t for t in home.store.conversation()["conversation_threads"]}
    assert threads["ask-1"]["unread"] is True and threads["ask-1"]["running"] is True
    assert list(threads)[0] == "ask-1"
    # You asked for that task, so its restart brings its thread back to For you, read or not.
    assert threads["ask-1"]["for_you"] is True
    home.store.change_conversation_thread("ask-1", {"read": True})
    home.generate = lambda p, c, e: {
        "reply": "Adding that too.",
        "tasks": [],
        "controls": [{"task_id": task_id, "action": "follow_up", "message": "And Firefox."}],
    }
    home.submit_message({"request_id": "ask-3", "body": "Firefox as well"})
    home._reply()
    threads = {t["id"]: t for t in home.store.conversation()["conversation_threads"]}
    assert (threads["ask-1"]["unread"], threads["ask-1"]["for_you"]) == (True, True)


def test_finding_a_tasks_thread_reads_an_index_not_the_whole_chat(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    with store.connect() as db:
        for number in range(3000):
            work = {"task_id": f"task-{number % 50}", "run_id": f"run-{number}"}
            store.message(db, f"Update {number}", identity=f"m{number}", work=work)
    # Every task's messages after its first one go in that first one's thread.
    assert roots(store)["m2950"] == "m0"
    with store.connect() as db:
        plan = " ".join(
            str(row[-1])
            for row in db.execute(
                "EXPLAIN QUERY PLAN SELECT id FROM messages "
                "WHERE json_extract(body, '$.work.task_id')=? AND id!=? AND seq<? "
                "AND id NOT LIKE 'reply-%' AND id NOT LIKE 'files-%' ORDER BY seq LIMIT 1",
                ("task-1", "x", 10**9),
            )
        )
        assert "message_work_task" in plan
        # Grouping a store from before threads existed reads the index too: done once, fast.
        db.execute("UPDATE messages SET body=json_remove(body, '$.reply_root')")
        assert rem_chat_replies.stamp_existing(db) == 2950
