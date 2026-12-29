"""Rem's chat reads its newest window of messages; earlier ones come a page at a time."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

import pytest

import gofer.ui.rem_home_store as store_module
from gofer.ui.rem_chat_replies import THREADS_SETTING
from gofer.ui.rem_home import RemHome
from gofer.ui.rem_home_store import CHAT_WINDOW, RemHomeStore, encode
from tests.unit.test_rem_home import home as home  # noqa: F401 - fixture
from tests.unit.test_rem_home import recipe
from tests.unit.test_rem_home_api import api as api  # noqa: F401 - fixture


def seed(store: RemHomeStore, count: int, *, start: int = 0, **extra: Any) -> None:
    """Store ``count`` chat messages m{start}..., alternating user and Rem, oldest first."""
    rows = [
        (
            f"m{index}",
            encode(
                {
                    "id": f"m{index}",
                    "role": "user" if index % 2 == 0 else "rem",
                    "body": f"Message {index}",
                    "created_at": f"2026-11-01T09:{index // 60 % 60:02d}:{index % 60:02d}+00:00",
                    **extra,
                }
            ),
        )
        for index in range(start, start + count)
    ]
    with store.connect() as db:
        db.executemany("INSERT INTO messages(id, body) VALUES(?,?)", rows)


class CountingJson:
    """The store's ``json`` module, counting how many stored records it parses."""

    def __init__(self) -> None:
        self.parsed = 0

    def __getattr__(self, name: str) -> Any:
        return getattr(json, name)

    def loads(self, *args: Any, **kwargs: Any) -> Any:
        self.parsed += 1
        return json.loads(*args, **kwargs)


def ids(messages: list[dict[str, Any]]) -> list[str]:
    return [message["id"] for message in messages]


def test_late_conversation_read_keeps_new_replies_unread_and_never_moves_back(api):
    request, service = api
    store = service.store
    path = "/api/rem/conversation-threads/ask"
    with store.connect() as db:
        store.message(db, "Any news?", identity="ask", role="user")
        store.message(db, "Checking.", identity="reply-ask")
    [shown] = request("GET", "/api/rem/conversation").json()["conversation_threads"]
    assert shown["latest_id"] == "reply-ask"
    earlier = {"read": True, "read_seq": shown["seq"]}
    with store.connect() as db:
        store.message(db, "Done.", identity="done", refers_to="reply-ask")
    latest = request("POST", path, body=earlier).json()["thread"]
    assert latest["latest_id"] == "done"
    assert latest["seq"] > shown["seq"]
    assert latest["unread"] and latest["for_you"]
    with store.read() as db:
        assert store.setting(db, THREADS_SETTING)["threads"]["ask"]["read_seq"] == shown["seq"]

    current = {"read": True, "read_seq": latest["seq"]}
    assert not request("POST", path, body=current).json()["thread"]["unread"]
    assert not request("POST", path, body=earlier).json()["thread"]["unread"]
    # A delayed read from the older snapshot cannot undo a manual unread on the new one.
    assert request("POST", path, body={"read": False}).json()["thread"]["unread"]
    assert request("POST", path, body=earlier).json()["thread"]["unread"]
    assert not request("POST", path, body=current).json()["thread"]["unread"]


def test_mark_all_read_writes_once_and_lists_once_for_60_conversations(api, monkeypatch):
    request, service = api
    store = service.store
    with store.connect() as db:
        for index in range(60):
            root = f"ask-{index}"
            store.message(db, root, identity=root, role="user")
            for reply in range(10):
                store.message(db, f"Reply {reply}", reply_root=root)
    shown = request("GET", "/api/rem/conversation").json()["conversation_threads"]
    assert len(shown) == 60 and all(t["unread"] for t in shown)
    reads = [{"root_id": t["id"], "read_seq": t["seq"]} for t in shown]
    with store.connect() as db:
        store.message(db, "New reply", reply_root="ask-59")

    statements: list[str] = []
    connect = sqlite3.connect

    def traced(path, *args, **kwargs):
        db = connect(path, *args, **kwargs)
        if Path(path) == store.path:
            db.set_trace_callback(statements.append)
        return db

    monkeypatch.setattr(sqlite3, "connect", traced)
    with patch.object(store, "set_setting", wraps=store.set_setting) as save:
        response = request("POST", "/api/rem/conversation-threads", body={"reads": reads})
    assert response.status == 200, response.json()
    listed = response.json()["conversation_threads"]
    assert len(listed) == 60
    assert [t["id"] for t in listed if t["unread"]] == ["ask-59"]
    assert statements.count("BEGIN IMMEDIATE") == 1
    save.assert_called_once()
    # The query that ranks the newest groups runs once, after the writer commits.
    ranking = [s for s in statements if "GROUP BY root ORDER BY max(seq)" in s]
    assert len(ranking) == 1
    assert statements.index("COMMIT") < statements.index(ranking[0])
    assert sum(s.startswith("SELECT") for s in statements) < 20


def test_batch_reads_keep_hidden_pinned_and_newer_marks_and_reject_invalid_batches(api):
    request, service = api
    store = service.store
    path = "/api/rem/conversation-threads"
    with store.connect() as db:
        for root in ("visible", "hidden", "pinned", "newer"):
            store.message(db, root, identity=root, work={"task_id": root})
    shown = request("GET", "/api/rem/conversation").json()["conversation_threads"]
    reads = [{"root_id": t["id"], "read_seq": t["seq"]} for t in shown if t["id"] != "hidden"]
    store.change_conversation_thread("pinned", {"pinned": True})
    store.change_conversation_thread("visible", {"title": "Keep my title", "read": False})
    with store.connect() as db:
        store.message(db, "Another reply", reply_root="newer")
    latest = store.change_conversation_thread("newer", {"read": True})
    store.change_conversation_thread("newer", {"read": False})

    assert request("POST", path, body={"reads": reads}, authenticated=False).status == 401
    for invalid in (
        [],
        reads * 21,
        reads + reads,
        [*reads, {"root_id": "x"}],
        [*reads, {"root_id": "x", "read_seq": True}],
    ):
        assert request("POST", path, body={"reads": invalid}).status == 400
    assert all(t["unread"] for t in store.conversation()["conversation_threads"])

    response = request("POST", path, body={"reads": reads})
    listed = {t["id"]: t for t in response.json()["conversation_threads"]}
    assert listed["visible"]["title"] == "Keep my title" and not listed["visible"]["unread"]
    assert listed["hidden"]["unread"] and listed["pinned"]["unread"] and listed["newer"]["unread"]
    with store.read() as db:
        marks = store.setting(db, THREADS_SETTING)["threads"]
    assert "hidden" not in marks and marks["pinned"] == {"pinned": True}
    assert marks["newer"] == {"read_seq": latest["seq"], "unread": True}


def test_a_poll_at_10000_messages_reads_only_the_newest_window(api, monkeypatch):
    request, service = api
    seed(service.store, 10_000)
    counter = CountingJson()
    monkeypatch.setattr(store_module, "json", counter)

    polled = request("GET", "/api/rem/conversation").json()

    assert ids(polled["messages"]) == [f"m{i}" for i in range(10_000 - CHAT_WINDOW, 10_000)]
    assert polled["earlier"] == 10_000 - CHAT_WINDOW
    # The window, plus a few settings rows; never the 9,800 messages before it.
    assert counter.parsed <= CHAT_WINDOW + 10
    # A poll that changes nothing reads the same window and answers "unchanged".
    counter.parsed = 0
    again = request("GET", "/api/rem/conversation", headers={"X-Gofer-Known": polled["version"]})
    assert again.json()["unchanged"] is True
    assert counter.parsed <= CHAT_WINDOW + 10


def test_the_version_follows_the_window(api):
    request, service = api
    seed(service.store, 300)
    first = request("GET", "/api/rem/conversation").json()
    assert first["earlier"] == 100

    def poll(version: str) -> dict[str, Any]:
        answer = request("GET", "/api/rem/conversation", headers={"X-Gofer-Known": version})
        return cast(dict[str, Any], answer.json())

    # A message in the window changes: the version changes and the new text is sent.
    with service.store.connect() as db:
        db.execute("UPDATE messages SET body=json_set(body, '$.body', 'Edited') WHERE id='m100'")
    changed = poll(first["version"])
    assert "unchanged" not in changed and changed["version"] != first["version"]
    assert changed["messages"][0]["body"] == "Edited"

    # The version covers only what is sent: a change before the window isn't polled for.
    with service.store.connect() as db:
        db.execute("UPDATE messages SET body=json_set(body, '$.body', 'Edited') WHERE id='m5'")
    assert poll(changed["version"])["unchanged"] is True

    # A new message moves the window on by one.
    seed(service.store, 1, start=300)
    moved = poll(changed["version"])
    assert moved["earlier"] == 101 and ids(moved["messages"])[-1] == "m300"
    assert ids(moved["messages"])[0] == "m101"


def test_history_pages_back_to_the_first_message(api):
    request, service = api
    seed(service.store, 250)
    window = request("GET", "/api/rem/conversation").json()
    assert window["earlier"] == 50 and window["messages"][0]["id"] == "m50"

    def history(query: str) -> dict[str, Any]:
        answer = request("GET", f"/api/rem/history?{query}")
        assert answer.status == 200, answer.json()
        return cast(dict[str, Any], answer.json())

    page = history("before=m50")
    assert ids(page["messages"]) == [f"m{i}" for i in range(10, 50)] and page["earlier"] == 10
    assert page["tickets"] == {}
    last = history("before=m10")
    assert ids(last["messages"]) == [f"m{i}" for i in range(10)] and last["earlier"] == 0
    assert history("before=m0") == {"messages": [], "earlier": 0, "tickets": {}, "reply_extras": []}
    assert ids(history("before=m50&limit=5")["messages"]) == [f"m{i}" for i in range(45, 50)]
    # A search result far back: the page reaches it and the messages that led up to it.
    found = history("before=m50&through=m30&limit=5")
    assert ids(found["messages"])[0] == "m20" and found["earlier"] == 20
    # Never less than a normal page.
    assert ids(history("before=m50&through=m45")["messages"])[0] == "m10"

    assert request("GET", "/api/rem/history?before=gone").status == 404
    assert request("GET", "/api/rem/history?before=m50&through=gone").status == 404
    assert request("GET", "/api/rem/history").status == 400
    assert request("GET", "/api/rem/history?before=m50&limit=x").status == 400
    assert request("GET", "/api/rem/history?before=m50", authenticated=False).status == 401


def test_a_conversation_thread_reads_by_its_first_message_without_paging(api, monkeypatch):
    request, service = api
    seed(service.store, 250)
    # m2 starts a conversation thread long before the window; its replies are spread
    # through the chat, one inside the window.
    with service.store.connect() as db:
        db.execute(
            "UPDATE messages SET body=json_set(body, '$.reply_root', 'm2', '$.refers_to', 'm2') "
            "WHERE id IN ('m7', 'm40', 'm240')"
        )
    counter = CountingJson()
    monkeypatch.setattr(store_module, "json", counter)
    answer = request("GET", "/api/rem/conversation-threads/m2")
    assert answer.status == 200, answer.json()
    thread = answer.json()
    # Only the thread's own messages are parsed: no page of the chat is read.
    assert counter.parsed < 20
    assert ids(thread["messages"]) == ["m2", "m7", "m40", "m240"]
    assert thread["messages"][0]["replies"]["count"] == 3
    assert thread["messages"][0]["replies"]["ids"] == ["m7", "m40", "m240"]
    assert thread["messages"][1]["referenced"]["body"] == "Message 2"
    assert thread["tickets"] == {}

    # A thread with no replies yet is its first message alone.
    assert ids(request("GET", "/api/rem/conversation-threads/m3").json()["messages"]) == ["m3"]
    assert request("GET", "/api/rem/conversation-threads/gone").status == 404
    assert request("GET", f"/api/rem/conversation-threads/{'x' * 129}").status == 400
    assert request("GET", "/api/rem/conversation-threads/m2", authenticated=False).status == 401


def test_file_links_and_ticket_pills_cover_the_window_and_each_page(api, tmp_path):
    request, service = api
    report = str(tmp_path / "old-report.html")
    Path(report).write_text("<p>Report</p>")
    seed(service.store, 1, body=f"Saved {report}", role="rem")
    seed(service.store, 250, start=1)
    window = request("GET", "/api/rem/conversation").json()
    assert all("file_mentions" not in message for message in window["messages"])
    page = request("GET", "/api/rem/history?before=m10").json()
    assert page["messages"][0]["id"] == "m0"
    assert [m["text"] for m in page["messages"][0]["file_mentions"]] == [report]


def test_waiting_messages_and_replies_to_older_messages(api):
    request, service = api
    seed(service.store, 250)
    with service.store.connect() as db:
        db.execute("UPDATE messages SET body=json_set(body, '$.refers_to', 'm0') WHERE id='m249'")
        conversation = service.store.setting(db, "conversation")
        conversation["waiting"] = [
            {"id": "w1", "body": "And this?", "created_at": "2026-11-02T09:00:00+00:00"},
            {"id": "w2", "body": "About that", "refers_to": "m1", "created_at": "t"},
        ]
        service.store.set_setting(db, "conversation", conversation)

    polled = request("GET", "/api/rem/conversation").json()
    # Waiting messages come on top of the window; they don't push stored ones out.
    assert len(polled["messages"]) == CHAT_WINDOW and polled["earlier"] == 50
    assert [(m["id"], m["waiting"]) for m in polled["waiting"]] == [("w1", True), ("w2", True)]
    # A reply quotes a message from before the window, read by its ID.
    assert polled["messages"][-1]["referenced"]["body"] == "Message 0"
    assert polled["waiting"][1]["referenced"]["body"] == "Message 1"

    store = service.store
    assert store.find_message("m0")["body"] == "Message 0"
    assert store.find_message("w1") is None
    assert store.find_message("w1", waiting=True) == {
        "id": "w1",
        "body": "And this?",
        "created_at": "2026-11-02T09:00:00+00:00",
        "role": "user",
        "request_id": "w1",
        "waiting": True,
    }
    assert store.find_message("missing", waiting=True) is None
    assert ids(store.tail(3)) == ["m247", "m248", "m249"]
    assert ids(store.tail(2, roles=("user",))) == ["m246", "m248"]


def test_clear_finds_the_conversation_of_a_long_chat(home: RemHome):
    seed(home.store, 500)
    snapshot = home.store.conversation()
    assert len(snapshot["messages"]) == CHAT_WINDOW
    cleared = home.clear_history(
        {
            "request_id": "clear",
            "conversation_id": snapshot["conversation"]["id"],
            "confirm": True,
        }
    )
    assert cleared["conversation"]["id"] != snapshot["conversation"]["id"]
    assert home.store.conversation() == {
        "conversation": {**cleared["conversation"], "lanes": {}, "other_replies": []},
        "messages": [],
        "earlier": 0,
        "rems": [{"id": "rem", "name": "Rem", "picture": "rem", "default": True}],
        "rems_former": {},
        "waiting": [],
        "conversation_threads": [],
    }


def test_rems_reply_reads_the_end_of_a_long_chat(home: RemHome, monkeypatch):
    seed(home.store, 10_000)
    prompts: list[str] = []

    def generate(prompt, config, cancel):
        prompts.append(prompt)
        return {"reply": "Here.", "tasks": [], "memories": []}

    home.generate = generate
    home.submit_message({"request_id": "latest", "body": "What did we decide?"})
    counter = CountingJson()
    monkeypatch.setattr(store_module, "json", counter)
    home._reply()

    assert len(prompts) == 1
    assert '"current_request": {"body": "What did we decide?"' in prompts[0]
    assert '"m9999"' in prompts[0] and '"m9000"' not in prompts[0]
    # The request by ID and the last messages; never all 10,000.
    assert counter.parsed < 500
    assert home.store.conversation(2)["messages"][-1]["body"] == "Here."


def test_continue_finds_a_task_whose_card_is_before_the_window(home: RemHome, tmp_path: Path):
    task = home.create_task({"request_id": "create", **recipe(tmp_path)})["task"]
    run = task["active_run"]
    home._finish(run["id"], "cancelled", "Stopped the current run.", 0)
    seed(home.store, CHAT_WINDOW + 50, start=0)
    assert task["id"] not in json.dumps(home.store.conversation()["messages"])

    home.generate = lambda prompt, config, cancel: {
        "reply": "New task",
        "tasks": [recipe(tmp_path)],
    }
    home.submit_message({"request_id": "continue", "body": "continue working that."})
    home._reply()
    current = home.store.tasks()
    assert len(current) == 1
    assert current[0]["active_run"]["id"] == run["id"]


@pytest.mark.parametrize("limit", [0, 1, CHAT_WINDOW])
def test_an_empty_chat_has_nothing_earlier(home: RemHome, limit: int):
    snapshot = home.store.conversation(limit)
    assert snapshot["messages"] == [] and snapshot["earlier"] == 0
    assert home.store.tail(limit) == []
    assert home.store.latest_card_task({"anything"}) is None


def test_partial_conversation_pages_reach_all_205_visible_replies(api):
    request, service = api
    store = service.store
    path = "/api/rem/conversation-threads/plan"
    with store.connect() as db:
        store.message(db, "The plan", identity="plan", role="user")
        for n in range(1, 206):
            if n in (1, 6):
                store.message(db, "Old", identity=f"old{n}", refers_to="plan", replaced_by=f"r{n}")
            store.message(db, str(n), identity=f"r{n}", refers_to="plan", diagnostic="private")
        store.message(db, "Other thread", identity="other")

    window = request("GET", "/api/rem/conversation").json()
    [thread] = window["conversation_threads"]
    assert thread["replies"] == 205
    held = window["reply_extras"] + window["messages"]
    replies = [m for m in held if m.get("reply_root") == "plan"]
    assert ids(replies) == [f"r{n}" for n in range(6, 206)]
    assert replies[0]["previous_reply_seq"] > 0
    page = request("GET", path + "?before=r6").json()
    assert ids(page["messages"]) == ["plan", "r1", "r2", "r3", "r4", "r5"]
    assert not page["has_more"]
    assert page["messages"][-1]["reply_seq"] == replies[0]["previous_reply_seq"]
    assert request("GET", path + "?before=other").status == 404

    # Opening without any cached messages also walks only this thread in bounded pages.
    seen: list[str] = []
    while True:
        page = request("GET", path + (f"?before={seen[0]}" if seen else "")).json()
        assert page["messages"][0]["id"] == "plan"
        assert 1 < len(page["messages"]) <= 51
        assert all("diagnostic" not in m for m in page["messages"])
        seen = ids(page["messages"][1:]) + seen
        assert len(seen) <= 205
        if not page["has_more"]:
            break
    assert seen == [f"r{n}" for n in range(1, 206)]
