"""Searching Rem's chat history on the desktop and from a paired phone.

Search matches words in the whole saved chat without a model. A phone holds only the
newest messages, so it asks the desktop to search and to page back to a result.
Isolated data and fake providers only.
"""

import json
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from gofer.ui.rem_chat_search import plain_text, query_terms
from gofer.ui.rem_home_store import LEAD_IN, RemHomeStore
from tests.unit.test_device_desktop_control import alerting_phone
from tests.unit.test_device_desktop_control import application as application
from tests.unit.test_device_desktop_control import home as home
from tests.unit.test_device_desktop_control import phone as phone
from tests.unit.test_rem_kanban import api_server as api_server


def add(store: RemHomeStore, body: str, *, identity: str | None = None, **extra: Any) -> str:
    with store.connect() as db:
        return str(store.message(db, body, identity=identity, **extra)["id"])


def joined(parts: list[dict[str, Any]]) -> str:
    return "".join(p["text"] for p in parts)


def marked(parts: list[dict[str, Any]]) -> list[str]:
    return [p["text"] for p in parts if p["match"]]


@pytest.fixture
def store(tmp_path: Path) -> RemHomeStore:
    return RemHomeStore(tmp_path / "data")


def test_words_match_in_any_case_and_order_newest_first(store):
    add(store, "Please draft the RELEASE notes for Friday.", role="user")
    add(store, "The notes for the release are saved.")
    add(store, "Unrelated chatter about lunch.")
    found = store.search("release NOTES")
    assert found["total"] == 2
    assert [joined(r["snippet"]) for r in found["results"]] == [
        "The notes for the release are saved.",
        "Please draft the RELEASE notes for Friday.",
    ]
    assert marked(found["results"][1]["snippet"]) == ["RELEASE", "notes"]
    assert found["results"][1]["role"] == "user" and found["results"][0]["role"] == "rem"
    # Every word must appear; one missing word means no match.
    assert store.search("release lunch")["total"] == 0


def test_blank_and_oversized_queries(store):
    add(store, "Anything")
    assert store.search("   ") == {
        "query": "",
        "terms": [],
        "total": 0,
        "results": [],
        "next": None,
    }
    assert store.search(None)["total"] == 0
    assert len(query_terms(" ".join(f"w{i}" for i in range(20)))) == 8
    assert len(query_terms("x" * 500)[0]) == 200


def test_task_titles_details_and_file_names_are_searched(store):
    add(
        store,
        "Done.",
        kind="task_update",
        work={"task_id": "t", "run_id": "r", "thread_id": "h", "title": "Audit the Kanban board"},
    )
    add(store, "Here it is.", details="The kanban column was renamed.")
    add(
        store,
        "See attached",
        role="user",
        attachments=[{"id": "a", "name": "Kanban-export.csv", "path": "/secret/x.csv"}],
    )
    found = store.search("kanban")
    assert found["total"] == 3
    where = {r["where"]: r for r in found["results"]}
    assert set(where) == {"task", "details", "file"}
    task = where["task"]
    assert task["kind"] == "task_update"
    assert marked(task["title"]) == ["Kanban"] and joined(task["title"]) == "Audit the Kanban board"
    assert joined(where["file"]["snippet"]) == "Kanban-export.csv"
    # Paths are never searched or returned.
    assert store.search("secret")["total"] == 0


def test_markdown_is_searched_and_shown_as_plain_text(store):
    add(store, "## Plan\n\nSee [the **deploy** guide](/tmp/x.md) and `make deploy`.")
    found = store.search("deploy guide")["results"][0]
    assert joined(found["snippet"]) == "Plan See the deploy guide and make deploy."
    assert marked(found["snippet"]) == ["deploy", "guide", "deploy"]
    assert plain_text("**a**   _b_\n> c") == "a b c"


def test_long_messages_get_a_snippet_around_the_first_match(store):
    words = " ".join(f"word{i}" for i in range(200))
    add(store, f"{words} needle {words}")
    snippet = store.search("NEEDLE")["results"][0]["snippet"]
    text = joined(snippet)
    assert text.startswith("…") and text.endswith("…") and len(text) <= 182
    assert marked(snippet) == ["needle"]
    # The cut falls between words.
    assert text[1:].split(" ")[0].startswith("word")


def test_non_ascii_quotes_and_backslashes_match_exactly(store):
    add(store, 'Café "quoted" C:\\path ÉCOLE 🎉 done')
    assert store.search("café")["total"] == 1
    assert store.search("école")["total"] == 1
    assert marked(store.search("ÉCOLE")["results"][0]["snippet"]) == ["ÉCOLE"]
    assert store.search('"quoted"')["total"] == 1
    assert store.search("C:\\path")["total"] == 1
    assert store.search("🎉")["total"] == 1
    assert store.search("cafe")["total"] == 0


def test_results_page_back_with_a_count_of_all_matches(store):
    for index in range(7):
        add(store, f"Build {index} passed")
    first = store.search("build", limit=3)
    assert first["total"] == 7 and len(first["results"]) == 3
    assert [joined(r["snippet"]) for r in first["results"]] == [
        "Build 6 passed",
        "Build 5 passed",
        "Build 4 passed",
    ]
    second = store.search("build", limit=3, before=first["next"])
    assert [joined(r["snippet"]) for r in second["results"]][0] == "Build 3 passed"
    last = store.search("build", limit=3, before=second["next"])
    assert len(last["results"]) == 1 and last["next"] is None and last["total"] == 7


def test_the_hidden_duplicate_started_notice_is_not_a_result(store):
    work = {"task_id": "t", "run_id": "run9", "thread_id": "h", "title": "Nightly audit"}
    add(store, "Started Nightly audit.", identity="queued-run9", work=work)
    add(store, "I'll run the Nightly audit now.", work=work)
    found = store.search("nightly audit")
    assert found["total"] == 1
    assert found["results"][0]["id"] != "queued-run9"
    assert "queued-run9" not in {m["id"] for m in store.conversation()["messages"]}


def test_a_zoned_started_notice_with_a_zoneless_reply_is_left_out_of_both_searches(store):
    # Older builds wrote some times without a zone. The chat reads those as UTC, so the
    # notice still repeats its reply, and neither search may stop on comparing them.
    work = {"task_id": "t", "run_id": "run9", "thread_id": "h", "title": "Nightly audit"}
    add(
        store,
        "Started Nightly audit.",
        identity="queued-run9",
        work=work,
        thread_title="Nightly audit",
        created_at="2026-01-02T03:04:05+00:00",
    )
    reply = add(
        store,
        "I'll run the Nightly audit now.",
        work=work,
        thread_title="Nightly audit",
        created_at="2026-01-02T03:04:06",
    )
    add(store, "Back up the nightly logs", identity="backup", role="user")
    add(store, "Backed up.", reply_root="backup")
    found = store.search("nightly audit")
    assert [r["id"] for r in found["results"]] == [reply] and found["total"] == 1
    named = store.search_conversations("nightly", mine=False, rem_id="", before=None)
    assert [c["id"] for c in named["conversation_threads"]] == ["backup"]
    assert "queued-run9" not in {m["id"] for m in store.conversation()["messages"]}


def test_search_stays_fast_on_a_long_history(store):
    with store.connect() as db:
        for index in range(6000):
            store.message(db, f"Routine status update number {index} " + "filler " * 40)
        store.message(db, "The rare zebra finding")
    started = time.perf_counter()
    found = store.search("zebra")
    common = store.search("routine", limit=50)
    took = time.perf_counter() - started
    assert found["total"] == 1 and common["total"] == 6000 and len(common["results"]) == 50
    # Both queries over 6,000 messages; a full parse of every row takes several times longer.
    assert took < 2.5, took


def test_a_page_reaches_back_to_a_result_with_what_led_up_to_it(store):
    ids = [add(store, f"Message {i}") for i in range(100)]
    page = store.page(ids[60], through=ids[20])
    assert page["messages"][0]["id"] == ids[20 - LEAD_IN]
    assert page["messages"][-1]["id"] == ids[59]
    assert page["earlier"] == 20 - LEAD_IN
    plain = store.page(ids[60], limit=5)
    assert [m["id"] for m in plain["messages"]] == ids[55:60] and plain["earlier"] == 55
    assert store.page(ids[0])["messages"] == [] and store.page(ids[0])["earlier"] == 0
    with pytest.raises(KeyError):
        store.page("gone")
    with pytest.raises(KeyError):
        store.page(ids[5], through="gone")


def test_a_page_carries_reply_previews_from_outside_it(store):
    first = add(store, "The original question", role="user")
    for i in range(10):
        add(store, f"Filler {i}")
    reply = add(store, "Answering that", refers_to=first)
    last = add(store, "Newest")
    page = store.page(last, limit=1)
    assert [m["id"] for m in page["messages"]] == [reply]
    assert page["messages"][0]["referenced"]["body"] == "The original question"


def test_desktop_chat_searches_through_its_api(api_server):
    request, service = api_server
    with service.store.connect() as db:
        service.store.message(db, "Remember the Zephyr launch", role="user")
        service.store.message(db, "Zephyr is scheduled.")
    found = request("GET", "/api/rem/search?q=zephyr&limit=1").json()
    assert found["total"] == 2 and len(found["results"]) == 1 and found["next"]
    rest = request("GET", f"/api/rem/search?q=zephyr&before={found['next']}").json()
    assert joined(rest["results"][0]["snippet"]) == "Remember the Zephyr launch"
    assert request("GET", "/api/rem/search?q=zephyr&before=x").status == 400


def test_phone_searches_the_whole_history_and_pages_back_to_a_result(phone, home):
    app, peer, context, send = alerting_phone(phone, home)
    store = home.store
    stored = "/home/someone/.local/data/chat-attachments/orchid.csv"
    target = add(
        store,
        "The quarterly Orchid report is attached",
        role="user",
        attachments=[{"id": "f1", "name": "orchid.csv", "path": stored, "size": 3}],
    )
    for i in range(120):
        add(store, f"Later message {i}")
    shown = send("desktop.read", "rem.home")["value"]
    assert shown["search"] is True and shown["earlier"] > 0
    assert target not in {m["id"] for m in shown["messages"]}

    found = send("desktop.read", "rem.search", {"query": "ORCHID report"})["value"]
    assert found["total"] == 1 and found["results"][0]["id"] == target
    assert marked(found["results"][0]["snippet"]) == ["Orchid", "report"]

    oldest = shown["messages"][0]["id"]
    page = send("desktop.read", "rem.history", {"before": oldest, "through": target})["value"]
    ids = [m["id"] for m in page["messages"]]
    assert target in ids and ids[-1] != oldest
    assert page["earlier"] == 0
    # Messages are shaped as rem.home shapes them: file names only, paths stay here.
    opened = next(m for m in page["messages"] if m["id"] == target)
    assert opened["attachments"] == [{"file_id": "f1", "name": "orchid.csv", "size": 3}]
    assert stored not in json.dumps(page) and stored not in json.dumps(found)

    gone = send("desktop.read", "rem.history", {"before": "no-such-message"})
    assert gone["code"] == "not_found"
    assert send("desktop.read", "rem.history", {})["code"] == "invalid"
    assert send("desktop.read", "rem.search", {"query": "x", "before": "1"})["code"] == "invalid"


def test_phone_search_needs_desktop_control(phone, home):
    app, peer, _, send = phone
    app.desktop.rem = home
    add(home.store, "Secret plans")
    assert send("desktop.read", "rem.search", {"query": "secret"})["code"] == "unauthorized"
    app.desktop.enable(peer, True)
    assert send("desktop.read", "rem.search", {"query": "secret"})["value"]["total"] == 1


def test_conversation_search_reuses_names_and_activity_for_10000_threads(
    store: RemHomeStore, monkeypatch: pytest.MonkeyPatch
):
    with store.connect() as db:
        db.executemany(
            "INSERT INTO messages(id, body) VALUES(?1, json_object("
            "'id', ?1, 'body', 'Project ' || ?1, 'work', json_object('task_id', ?1)))",
            ((str(i),) for i in range(10_000)),
        )
    store.change_conversation_thread("0", {"title": "Oldest project"})
    statements: list[str] = []
    read = store.read

    @contextmanager
    def traced() -> Iterator[sqlite3.Connection]:
        with read() as db:
            db.set_trace_callback(statements.append)
            yield db

    monkeypatch.setattr(store, "read", traced)

    def search(query: str, before: int | None = None) -> dict[str, Any]:
        return store.search_conversations(query, mine=False, rem_id="", before=before)

    def history_reads() -> int:
        # Building the index groups all activity and reads every name. The bounded
        # reads for matched threads also test VISIBLE, so $.replaced_by alone isn't one.
        return sum(1 for sql in statements if "GROUP BY root" in sql or "$.thread_title" in sql)

    [oldest] = search("oldest")["conversation_threads"]
    assert oldest["id"] == "0" and oldest["renamed"]
    assert history_reads()
    statements.clear()
    assert search("missing")["conversation_threads"] == []
    assert history_reads() == 0
    assert not any("FROM messages" in sql for sql in statements)

    store.change_conversation_thread("0", {"title": "Archived project"})
    statements.clear()
    assert not search("oldest")["conversation_threads"]
    assert search("archived")["conversation_threads"][0]["id"] == "0"
    first = search("project")
    second = search("project", first["next"])
    assert [t["id"] for page in (first, second) for t in page["conversation_threads"]] == [
        str(i) for i in range(9999, 9939, -1)
    ]
    assert history_reads() == 0


def test_conversation_search_follows_replies_and_edits_from_another_connection(store: RemHomeStore):
    other = RemHomeStore(store.path.parent)
    add(store, "Project one", identity="one", work={"task_id": "one"})
    add(store, "Project two", identity="two", work={"task_id": "two"})

    def matches(mine: bool = False) -> list[dict[str, Any]]:
        page = store.search_conversations("project", mine=mine, rem_id="rem", before=None)
        return list(page["conversation_threads"])

    assert [t["id"] for t in matches()] == ["two", "one"]
    add(other, "Later", identity="later", role="user", reply_root="one")
    assert [t["id"] for t in matches()] == ["one", "two"]
    [thread] = matches(mine=True)
    assert thread["latest_id"] == "later" and thread["replies"] == 1
    with other.connect() as db:
        db.execute(
            "UPDATE messages SET body=json_set(body, '$.replaced_by', 'edit') WHERE id='later'"
        )
    assert matches(mine=True) == []
    assert [t["latest_id"] for t in matches()] == ["two", "one"]
    with other.connect() as db:
        db.execute("DELETE FROM messages WHERE id='two'")
    assert [t["id"] for t in matches()] == ["one"]


def test_desktop_and_phone_page_the_same_filtered_conversations(api_server, phone):
    request, service = api_server
    _, _, _, send = alerting_phone(phone, service)
    store = service.store
    with store.connect() as db:
        for i in range(60):
            root = f"plan-{i}"
            store.message(db, "Plan", identity=root, work={"task_id": root}, rem_id="astra")
            store.message(db, "Comment", role="user", reply_root=root)
        # Neither a different Rem nor a hidden user reply qualifies for both filters.
        store.message(db, "Plan", identity="other", role="user")
        store.message(db, "Comment", reply_root="other")
        store.message(db, "Plan", identity="removed", work={"task_id": "t"}, rem_id="astra")
        store.message(db, "Old", role="user", reply_root="removed", replaced_by="edit")
        store.message(db, "Hidden", reply_root="plan-0", replaced_by="edit")

    path = "/api/rem/search?scope=conversations&q=plan&mine=1&rem_id=astra"
    params = {"scope": "conversations", "query": "plan", "mine": True, "rem_id": "astra"}
    for newest in (59, 29):
        desktop = request("GET", path).json()
        mobile = send("desktop.read", "rem.search", params)["value"]
        assert desktop["next"] == mobile["next"]
        for page in (desktop, mobile):
            assert [t["id"] for t in page["conversation_threads"]] == [
                f"plan-{i}" for i in range(newest, newest - 30, -1)
            ]
        if newest == 59:
            assert desktop["next"] == desktop["conversation_threads"][-1]["seq"]
            path += f"&before={desktop['next']}"
            params["before"] = desktop["next"]
        else:
            assert desktop["next"] is None


def seed_named_conversations(store: RemHomeStore) -> None:
    with store.connect() as db:
        store.message(db, "Draft the outline", identity="draft", role="user")
        store.message(db, "Ready", identity="done", reply_root="draft", rem_id="astra")
        store.message(
            db,
            "Started",
            identity="objective",
            rem_id="astra",
            work={"task_id": "one"},
            thread_title="Lighthouse survey",
        )
        store.message(
            db, "Checking", identity="other", thread_title="Lighthouse map", work={"task_id": "two"}
        )
        store.message(db, "Looks good", role="user", reply_root="other")
        store.message(db, "First line", identity="plain", role="user")
        store.message(db, "The hidden phrase", reply_root="plain", rem_id="astra")
        for i in range(90):
            store.message(db, f"Recent {i}", work={"task_id": f"recent-{i}"})
    store.change_conversation_thread("draft", {"title": "North Lighthouse"})
    store.change_conversation_thread("plain", {"pinned": True, "read": False})


def test_conversation_name_search_filters_before_paging_beyond_recent_threads(api_server):
    request, service = api_server
    store = service.store
    seed_named_conversations(store)
    recent = store.conversation()["conversation_threads"]
    assert len(recent) == 61 and {t["id"] for t in recent}.isdisjoint(
        {"draft", "objective", "other"}
    )
    assert store.search("lighthouse")["results"] == []

    def search(options: str = "", query: str = "LIGHTHouse") -> Any:
        return request("GET", f"/api/rem/search?scope=conversations&q={query}{options}").json()

    def ids(options: str = "", query: str = "LIGHTHouse") -> list[str]:
        return [row["id"] for row in search(options, query)["conversation_threads"]]

    assert ids() == ["other", "objective", "draft"]
    assert ids("&mine=1") == ["other", "draft"]
    assert ids("&rem_id=astra") == ["objective", "draft"]
    assert ids("&mine=1&rem_id=astra&limit=1") == ["draft"]
    assert ids(query="first") == ["plain"]
    assert ids(query="survey+LIGHT") == ["objective"]
    assert ids(query="") == []
    assert ids(query="hidden") == ids(query="outline") == []
    first = search("&limit=1&rem_id=astra")
    assert first["conversation_threads"][0]["title"] == "Lighthouse survey"
    second = search(f"&limit=1&rem_id=astra&before={first['next']}")
    [match] = second["conversation_threads"]
    assert second["next"] is None and match["title"] == "North Lighthouse"
    assert match["latest_id"] == "done" and not match["pinned"]
    assert len(ids("&limit=999", "Recent")) == 30
    opened = request("GET", f"/api/rem/conversation-threads/{match['id']}").json()
    assert [m["id"] for m in opened["messages"]] == ["draft", "done"]
    assert store.conversation()["conversation_threads"] == recent
    with store.connect() as db:
        for i in range(65):
            store.message(db, "Lighthouse", work={"task_id": f"also-{i}"})
    assert ids("&mine=1&rem_id=astra") == ["draft"]
    store.change_conversation_thread("draft", {"title": ""})
    assert ids("&mine=1&rem_id=astra") == []
    assert ids(query="outline") == ["draft"]


def test_phone_searches_saved_conversation_names_and_opens_only_the_match(phone, home):
    _, _, _, send = alerting_phone(phone, home)
    seed_named_conversations(home.store)
    recent = send("desktop.read", "rem.home")["value"]
    assert recent["conversation_search"]
    assert "draft" not in {t["id"] for t in recent["conversation_threads"]}
    params = {"scope": "conversations", "query": "lighthouse", "rem_id": "astra"}
    found = send("desktop.read", "rem.search", params)["value"]
    assert [t["id"] for t in found["conversation_threads"]] == ["objective", "draft"]
    mine = send("desktop.read", "rem.search", {**params, "mine": True})["value"]
    [match] = mine["conversation_threads"]
    assert match["title"] == "North Lighthouse" and match["latest_id"] == "done"
    page = send("desktop.read", "rem.history", {"root_id": match["id"]})["value"]
    assert [m["id"] for m in page["messages"]] == ["draft", "done"]
    assert (
        send("desktop.read", "rem.home")["value"]["conversation_threads"]
        == recent["conversation_threads"]
    )
    first = send("desktop.read", "rem.search", {"scope": "conversations", "query": "Recent"})[
        "value"
    ]
    assert len(first["conversation_threads"]) == 30
    rest = send(
        "desktop.read",
        "rem.search",
        {"scope": "conversations", "query": "Recent", "before": first["next"]},
    )["value"]
    assert rest["conversation_threads"][0]["title"] == "Recent 59"


def seed_replaced_conversation(home: Any) -> None:
    store = home.store
    with store.connect() as db:
        store.message(db, "Draw the map", identity="keep", role="user")
        store.message(db, "Here", identity="map", reply_root="keep")
    store.change_conversation_thread("keep", {"title": "Juniper map"})
    home.submit_message({"request_id": "old", "body": "Write a plan"})
    assert home.cancel_reply({"message_id": "old"})["cancelled"]
    store.change_conversation_thread("old", {"title": "Juniper"})
    assert home.submit_message(
        {"request_id": "new", "body": "Write an outline", "replaces": "old"}
    )["accepted"]
    with pytest.raises(KeyError):
        store.conversation_thread("old")
    with store.connect() as db:
        work = {"run_id": "run", "task_id": "task", "title": "Checklist"}
        store.message(
            db, "Started Checklist.", identity="queued-run", work=work, thread_title="Juniper"
        )
        store.message(db, "Details", reply_root="queued-run", work=work)
        store.message(db, "Discarded", role="user", reply_root="keep", replaced_by="edited")
        store.message(db, "Cancelled", rem_id="astra", reply_root="keep", replaced_by="edited")
        for i in range(92):
            store.message(db, "Newer", work={"task_id": str(i)})
    with pytest.raises(KeyError):
        store.conversation_thread("queued-run")


def test_name_search_skips_replaced_and_hidden_conversations_before_paging(api_server):
    request, service = api_server
    seed_replaced_conversation(service)
    path = "/api/rem/search?scope=conversations&q=juniper&limit=1"
    for filters in ("", "&mine=1&rem_id=rem"):
        result = request("GET", path + filters).json()
        [match] = result["conversation_threads"]
        assert match["id"] == "keep" and result["next"] is None
        assert match["latest_id"] == "map" and match["replies"] == 1
        assert match["rems"] == ["rem"]


def test_phone_name_search_excludes_edited_cancelled_requests(phone, home):
    _, _, _, send = alerting_phone(phone, home)
    seed_replaced_conversation(home)
    for filters in ({}, {"mine": True, "rem_id": "rem"}):
        params = {"scope": "conversations", "query": "juniper", **filters}
        result = send("desktop.read", "rem.search", params)["value"]
        [match] = result["conversation_threads"]
        assert match["id"] == "keep" and result["next"] is None
        assert match["latest_id"] == "map" and match["replies"] == 1
        assert match["rems"] == ["rem"]


def test_phone_conversation_history_pages_every_reply_without_other_threads(phone, home):
    _, _, _, send = alerting_phone(phone, home)
    with home.store.connect() as db:
        home.store.message(db, "Request", identity="root", role="user")
        for i in range(120):
            home.store.message(db, "x" * 7000, identity=f"note-{i}", reply_root="root")
            home.store.message(db, "Other", identity=f"other-{i}")
    params = {"root_id": "root"}
    ids: list[str] = []
    while True:
        page = send("desktop.read", "rem.history", params)["value"]
        root, *replies = page["messages"]
        assert root["id"] == "root" and replies
        if not ids:
            assert page["earlier"] > 0
        ids = [m["id"] for m in replies] + ids
        assert page["earlier"] == 120 - len(ids)
        if not page["earlier"]:
            break
        params["before"] = ids[0]
    assert ids == [f"note-{i}" for i in range(120)]
    params["before"] = "other-1"
    assert send("desktop.read", "rem.history", params)["code"] == "not_found"
