from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from gofer.ui import rem_objectives
from gofer.ui.rem_home_models import Recipe
from gofer.ui.rem_home_recall import (
    FOCUSED_THREAD_CHARS,
    NOTICE_CHARS,
    Recall,
    RemRecall,
    ThreadRead,
    brief_recalled,
    history_entry,
    merge_recalled,
    remembered_ids,
    send_once,
    terms,
)
from gofer.ui.rem_home_store import RemHomeStore, encode
from gofer.ui.rem_thread_listing import LINKED_LISTED


def linked_run(store: RemHomeStore, config=None, project=None):
    with store.connect() as db:
        task = store.add_task(
            db,
            Recipe(
                title="YouTube research",
                type="errand",
                prompt="Investigate transcripts",
                project_dir=project,
            ),
        )
        run = store.add_run(db, task, "test-" + task["id"], config or {})
        task["next_occurrence_at"] = None
        store.put(db, "tasks", task)
        run.update(
            state="succeeded", artifacts=[{"path": "/reports/youtube.html", "sha256": "digest"}]
        )
        store.put(db, "runs", run)
        thread = store.get(db, "threads", run["thread_id"])
        store.put(db, "threads", {**thread, "archived": True})
    return run


def test_recall_finds_older_chat_and_archived_thread_report(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    with store.connect() as db:
        store.message(
            db,
            "Fetch YouTube transcripts from subscribed AI channels daily at 6AM",
            role="user",
            identity="old-goal",
        )
    run = linked_run(store)
    store.append_thread(
        run["thread_id"],
        {
            "id": "report",
            "role": "assistant",
            "kind": "final",
            "body": "Use the transcript API. Report: /reports/youtube.html",
        },
    )
    with store.connect() as db:
        for number in range(80):
            store.message(db, f"Unrelated chat {number}")
    result = RemRecall(store, {}).gather(Recall(), "Develop the YouTube tool we discussed earlier")
    assert any(m["id"] == "old-goal" and "6AM" in m["body"] for m in result["history"])
    assert result["threads"][0]["archived"]
    assert result["threads"][0]["messages"][0]["id"] == "report"
    assert result["threads"][0]["artifacts"][0]["path"] == "/reports/youtube.html"
    assert RemRecall(RemHomeStore(tmp_path), {}).gather(Recall(), "YouTube")["threads"]


def test_thread_pagination_preserves_order_and_omits_thoughts(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    run = linked_run(store)
    for number in range(26):
        store.append_thread(
            run["thread_id"],
            {"id": f"m{number}", "role": "assistant", "body": f"Exchange {number}"},
        )
        store.append_thread(
            run["thread_id"],
            {
                "id": f"t{number}",
                "role": "assistant",
                "kind": "thought",
                "body": "Private reasoning",
            },
        )
    reader = RemRecall(store, {})
    page = reader.read_thread(ThreadRead(thread_id=run["thread_id"]), "")
    assert [m["id"] for m in page["messages"]] == [f"m{i}" for i in range(6, 26)]
    assert page["more_before"] == "m6"
    older = reader.read_thread(ThreadRead(thread_id=run["thread_id"], before_message_id="m6"), "")
    assert [m["id"] for m in older["messages"]] == [f"m{i}" for i in range(6)]
    assert older["more_before"] is None
    assert reader.read_thread(
        ThreadRead(thread_id=run["thread_id"], before_message_id="missing"), ""
    )["unavailable"]


@pytest.mark.parametrize("revoked", ["project", "brain", "deleted", "unlinked"])
def test_recall_excludes_revoked_deleted_and_unlinked_workers(tmp_path: Path, revoked: str):
    store = RemHomeStore(tmp_path)
    source = {
        "projects": [{"root": "/private"}],
        "brain": {"enabled": True, "root": "/brain", "brainIds": ["brain-a"]},
    }
    run = linked_run(store, source, "/private")
    config = {**source}
    with store.connect() as db:
        if revoked == "project":
            config["projects"] = []
        elif revoked == "brain":
            config["brain"] = {"enabled": False}
        elif revoked == "deleted":
            task = store.get(db, "tasks", run["task_id"])
            task["deleted_at"] = "today"
            store.put(db, "tasks", task)
        else:
            db.execute("DELETE FROM messages")
    reader = RemRecall(store, config)
    assert reader.read_thread(ThreadRead(thread_id=run["thread_id"]), "")["unavailable"]
    assert reader.index("YouTube", []) == []
    assert not any(m.get("work") for m in reader.history(Recall(), "YouTube"))
    assert reader.read_thread(ThreadRead(thread_id="arbitrary-path-or-id"), "")["unavailable"]


def test_recall_budget_keeps_relevant_old_goal_over_large_recent_messages(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    with store.connect() as db:
        store.message(
            db, "YouTube subscriptions with AI channels at 6AM", role="user", identity="goal"
        )
        for i in range(80):
            store.message(db, "Unrelated text " * 800, identity=f"filler-{i}")
    result = RemRecall(store, {}).gather(Recall(), "YouTube subscriptions")
    assert any(m["id"] == "goal" for m in result["history"])
    assert sum(len(m["body"]) for m in result["history"]) <= 24000
    assert len(encode(result)) < 30000


def test_recall_search_matches_worker_content_and_can_page_chat(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    run = linked_run(store)
    store.append_thread(
        run["thread_id"],
        {
            "id": "finding",
            "role": "assistant",
            "body": "Use captions-service-v2 for authenticated subscriptions",
        },
    )
    with store.connect() as db:
        for i in range(40):
            store.message(db, f"Context {i}", identity=f"chat-{i}")
    result = RemRecall(store, {}).gather(
        Recall(queries=["captions-service-v2"]), "that earlier thing"
    )
    assert result["threads"][0]["messages"][0]["id"] == "finding"
    history = RemRecall(store, {}).history(Recall(before_message_id="chat-20"), "")
    assert "chat-0" in [m["id"] for m in history]


# The request of the 28 Nov large-context review. Its first 12 words that aren't stop
# words were the generic ones below, and "cost" and "accuracy" were cut.
REVIEW_REQUEST = (
    "Review and analyze the current state of how Rem handles large context. Is there "
    "anything worthwhile we could improve from this video report, for huge contexts, "
    "to reduce cost and improve accuracy?"
)
RECORDED_TERMS = [
    "review",
    "analyze",
    "current",
    "state",
    "how",
    "rem",
    "handles",
    "large",
    "context",
    "there",
    "anything",
    "worthwhile",
]


def rarity_chat(store: RemHomeStore) -> tuple[list[str], list[str], list[str]]:
    """A chat where generic words fill most messages and three discuss cost and accuracy.

    Returns the related, generic and newest message IDs. Two linked task threads are
    older than all of them: one whose worker talks about cost, then one whose worker
    uses only the generic words.
    """
    related, generic = [], []
    costs = linked_run(store)
    store.append_thread(
        costs["thread_id"],
        {"id": "costs", "role": "assistant", "body": "Reply cost and answer accuracy findings"},
    )
    vague = linked_run(store)
    store.append_thread(
        vague["thread_id"],
        {"id": "vague", "role": "assistant", "body": "How Rem handles the current state"},
    )
    with store.connect() as db:
        for number in range(3):
            store.message(db, f"Padding {number}")
        for number in range(40):
            if number in (5, 20, 35):
                identity = f"related-{number}"
                related.append(identity)
                store.message(
                    db,
                    "Reduce the cost of each reply and improve answer accuracy",
                    identity=identity,
                )
                continue
            identity = f"generic-{number}"
            generic.append(identity)
            store.message(
                db,
                f"How is Rem doing on the current review {number}? There is anything "
                "large in its state and context.",
                identity=identity,
            )
        newest = [f"newest-{number}" for number in range(8)]
        for identity in newest:
            store.message(db, f"Unrelated chat {identity}", identity=identity)
    return related, generic, newest[-6:]


def test_recall_searches_the_rarest_words_so_generic_words_lose(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    related, generic, newest = rarity_chat(store)
    assert terms(REVIEW_REQUEST) == RECORDED_TERMS
    reader = RemRecall(store, {})
    with store.read() as db:
        weights = reader.rare_words(db, REVIEW_REQUEST)
    kept = list(weights)
    assert len(kept) == 12
    assert {"cost", "accuracy", "reduce", "improve"} <= set(kept)
    assert not {"how", "rem", "current", "state", "there", "anything"} & set(kept)
    # Rarest first, weighing 1; a word in most messages weighs far less.
    assert kept.index("cost") < kept.index("review")
    assert max(weights.values()) == 1 and weights["review"] < weights["cost"] / 2
    ids = [m["id"] for m in reader.history(Recall(), REVIEW_REQUEST)]
    assert set(related) <= set(ids)
    # The six newest messages always come back.
    assert set(newest) <= set(ids)


def test_recall_ranks_messages_and_threads_with_rare_words_above_generic_ones(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    related, generic, newest = rarity_chat(store)
    request = "How is Rem's current cost accuracy?"
    reader = RemRecall(store, {})
    ids = [m["id"] for m in reader.history(Recall(), request)]
    # Each generic message holds three of the words and each related one two, but the
    # two rare ones outweigh them: all three related messages win a place among the
    # eight matches one search keeps.
    assert set(related) <= set(ids)
    assert set(newest) <= set(ids)
    assert len(set(ids) & set(generic)) < len(generic)
    # The thread whose worker talks about cost ranks first and is read first.
    result = reader.gather(Recall(), request)
    read = [t["messages"][0]["id"] for t in result["threads"]]
    assert read == ["costs", "vague"]
    assert [t["relevant"] for t in result["linked_threads"]] == [True, True]


def test_recall_validates_controller_read_requests():
    with pytest.raises(ValueError):
        Recall.model_validate({"threads": [{"thread_id": "id", "path": "/etc/passwd"}]})
    with pytest.raises(ValueError):
        Recall(queries=["query"] * 4)


def test_restart_returns_threads_the_old_completion_policy_archived(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    run = linked_run(store)
    other = linked_run(store)
    with store.connect() as db:
        # The old policy archived finished task threads and stamped archivedAt.
        legacy = store.get(db, "threads", run["thread_id"])
        store.put(db, "threads", {**legacy, "archived": True, "archivedAt": "2026-10-30T00:00:00Z"})
    RemHomeStore(tmp_path)
    with store.read() as db:
        restored = store.get(db, "threads", run["thread_id"])
        untouched = store.get(db, "threads", other["thread_id"])
    assert restored["archived"] is False
    assert "archivedAt" not in restored
    assert untouched["archived"] is True


def test_prompt_lists_the_best_linked_threads_and_the_lookup_and_reads_reach_the_rest(
    tmp_path: Path,
):
    store = RemHomeStore(tmp_path)
    runs = [linked_run(store) for _ in range(LINKED_LISTED + 5)]
    oldest = runs[0]
    with store.connect() as db:
        thread = store.get(db, "threads", oldest["thread_id"])
        store.put(db, "threads", {**thread, "title": "Invoice export audit"})
        # Newer chat, so no task's message is among the latest ones recall always reads.
        for number in range(10):
            store.message(db, f"Unrelated chat {number}")
    reader = RemRecall(store, {})
    result = reader.gather(Recall(), "How did the invoice export go?")
    listed = [t["thread_id"] for t in result["linked_threads"]]
    # The matching thread ranks first however old it is; the rest are the newest.
    assert listed[0] == oldest["thread_id"] and len(listed) == LINKED_LISTED
    assert listed[1:] == [r["thread_id"] for r in reversed(runs[1:])][: LINKED_LISTED - 1]
    assert result["linked_threads_total"] == LINKED_LISTED + 5
    # Every recall read is trimmed the same way, and an unlisted thread reads by ID.
    unlisted = runs[1]["thread_id"]
    assert unlisted not in listed
    paged = reader.gather(Recall(threads=[ThreadRead(thread_id=unlisted)]), "anything")
    assert len(paged["linked_threads"]) == LINKED_LISTED
    assert paged["threads"][0]["thread_id"] == unlisted
    assert "unavailable" not in paged["threads"][0]
    # The threads lookup sees all of them, in brief.
    every = reader.linked_threads()
    assert {t["thread_id"] for t in every} == {r["thread_id"] for r in runs}
    assert set(every[0]) == {
        "thread_id",
        "run_id",
        "task_id",
        "title",
        "project_dir",
        "state",
        "archived",
        "updated_at",
    }
    assert reader.gather(Recall(), "x", include_index=False).keys() == {"history", "threads"}


def self_work_report(store: RemHomeStore, identity: str, titles: list[str]) -> str:
    body = "\n".join(
        [
            "**Self-work report**: 9:00 to 11:00, it stopped.",
            f"{len(titles)} tasks ran.",
            *(f"- Finished: “{title}” (REM-{n}): done" for n, title in enumerate(titles)),
        ]
    )
    with store.connect() as db:
        store.message(
            db, body, identity=identity, kind="self_work_report", self_work_report={"items": []}
        )
    return body


def test_self_work_reports_rank_after_other_matches_and_show_only_their_start(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    titles = [f"Invoice export cleanup step {n} with long detail text" for n in range(60)]
    with store.connect() as db:
        store.message(db, "Make the invoice export faster", role="user", identity="goal")
    # More matching reports than one search keeps, all newer than the real match.
    bodies = {f"report-{n}": self_work_report(store, f"report-{n}", titles) for n in range(10)}
    with store.connect() as db:
        for number in range(10):
            store.message(db, f"Unrelated chat {number}")
    reader = RemRecall(store, {})
    history = reader.history(Recall(), "How is the invoice export going?")
    ids = [m["id"] for m in history]
    assert "goal" in ids
    reports = [m for m in history if m["id"].startswith("report-")]
    # At most two, each cut to its start, and marked so Rem knows to ask for the rest.
    assert 0 < len(reports) <= 2
    for item in reports:
        assert item["self_work_report_cut"] and item["truncated"]
        assert len(item["body"]) == 600
        assert bodies[item["id"]].startswith(item["body"])
    before = sum(len(b) for b in bodies.values())
    assert sum(len(m["body"]) for m in reports) <= 1200 < before
    # The worker's background rereads by ID, so cut reports aren't recorded for it.
    assert "goal" in remembered_ids(history)
    assert not any(i.startswith("report-") for i in remembered_ids(history))
    # Replaying the recorded read, as a delegated worker's background does, stays short.
    replay = reader.history(Recall(message_ids=remembered_ids(history)), "invoice export")
    assert all(m.get("self_work_report_cut") for m in replay if m["id"].startswith("report-"))


def test_self_work_question_and_reads_by_id_or_paging_return_reports_whole(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    titles = [f"Invoice export cleanup step {n} with long detail text" for n in range(60)]
    body = self_work_report(store, "report", titles)
    with store.connect() as db:
        for number in range(10):
            store.message(db, f"Unrelated chat {number}", identity=f"chat-{number}")
    reader = RemRecall(store, {})
    for query, request in [
        ("What did self-work do this morning?", Recall()),
        ("anything", Recall(queries=["selfwork invoice"])),
        ("invoice export", Recall(message_ids=["report"])),
        ("invoice export", Recall(before_message_id="chat-0")),
    ]:
        found = {m["id"]: m for m in reader.history(request, query)}
        assert found["report"]["body"] == body[:6000], (query, request)
        assert "self_work_report_cut" not in found["report"]
    assert reader.referenced("report", "invoice")["body"] == body[:6000]


def test_worker_answer_search_drops_the_objectives_a_self_work_task_carries():
    objectives = {"items": [{"id": "o1", "text": "Reduce token use"}]}
    brief = rem_objectives.brief(objectives)
    assert brief.startswith(rem_objectives.BRIEF_LEAD)
    prompt = f"Speed up the invoice export\n\n{brief}\nWork on one ticket."
    assert rem_objectives.without_brief(prompt) == "Speed up the invoice export"
    assert rem_objectives.without_brief("Plain prompt") == "Plain prompt"


def test_send_once_leaves_out_what_the_prompt_shows_and_keeps_longer_copies():
    shown = {"a": 5, "b": 2}
    threads: set[tuple[str, tuple[str, ...]]] = set()
    page = {"thread_id": "t", "messages": [{"id": "x", "body": "hi"}]}
    recalled = {
        "history": [{"id": "a", "body": "12345"}, {"id": "b", "body": "longer"}],
        "threads": [page],
        "linked_threads": [{"thread_id": "t"}],
    }
    first = send_once(recalled, shown, threads)
    # The history part cut b short, so the whole copy still comes through.
    assert [m["id"] for m in first["history"]] == ["b"]
    assert first["threads"] == [page] and first["linked_threads"] == [{"thread_id": "t"}]
    again = send_once(recalled, shown, threads)
    assert again["history"] == [] and again["threads"] == []
    assert [m["id"] for m in recalled["history"]] == ["a", "b"]


def test_merge_recalled_joins_thread_pages_in_order_and_keeps_longest_messages():
    newer = {
        "thread_id": "t",
        "messages": [{"id": "m3", "body": "c"}, {"id": "m4", "body": "d"}],
        "more_before": "m3",
    }
    older = {
        "thread_id": "t",
        "messages": [{"id": "m1", "body": "a"}, {"id": "m3", "body": "c, longer"}],
        "more_before": None,
    }
    entries = [
        {"history": [{"id": "s", "body": "x"}, {"id": "n", "body": "new"}], "threads": [newer]},
        {"history": [{"id": "n", "body": "newest"}, {"id": "o", "body": "old"}]},
        {"history": [{"id": "n", "body": "new"}], "threads": [older]},
    ]
    merged = merge_recalled(entries, frozenset({"s"}), {"m1": 1, "m3": 3, "m4": 4})
    assert [[m["id"] for m in e["history"]] for e in merged] == [["n"], ["o"]]
    assert merged[0]["history"][0]["body"] == "newest"
    thread = merged[0]["threads"][0]
    assert [m["id"] for m in thread["messages"]] == ["m1", "m3", "m4"]
    assert thread["messages"][1]["body"] == "c, longer" and thread["more_before"] is None
    assert merged[1]["threads"] == []


def test_history_shows_rems_notices_by_their_start_and_each_task_card_by_its_task():
    """The 1 Dec 2026 diet: notices were 84% of the history part and work cards 60%."""
    card = {
        "task_id": "task-1",
        "run_id": "run-1",
        "thread_id": "thread-1",
        "title": "Audit the build",
        "type": "develop",
        "state": "succeeded",
        "needs_user": False,
        "step": "report",
        "tickets": [{"ticket_id": "t1", "key": "REM-1", "title": "Build", "role": "worked"}],
        "self_work": "ticket",
    }
    long = "Finished the audit. " * 40
    update = history_entry(
        {"id": "finished-run-1-0", "role": "rem", "kind": "task_update", "body": long, "work": card}
    )
    assert update["body"] == long[:NOTICE_CHARS] and update["truncated"] is True
    assert update["work"] == {"task_id": "task-1", "state": "succeeded", "needs_user": False}
    assert update["kind"] == "task_update" and update["id"] == "finished-run-1-0"
    started = history_entry({"id": "queued-run-1", "role": "rem", "body": "Started.", "work": card})
    assert started["body"] == "Started." and "truncated" not in started
    # The user's words and Rem's replies stay whole, a reply's card cut the same way.
    said = history_entry({"id": "m1", "role": "user", "body": long})
    assert said["body"] == long and "truncated" not in said
    reply = history_entry({"id": "reply-m1", "role": "rem", "body": long, "work": card})
    assert reply["body"] == long and reply["work"]["task_id"] == "task-1"
    assert brief_recalled({"history": [{"id": "x", "work": card}], "threads": []}) == {
        "history": [{"id": "x", "work": update["work"]}],
        "threads": [],
    }


def test_recall_shows_found_notices_by_their_start_and_ones_read_by_id_whole(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    long = "The zeppelin migration finished with every check passing. " * 20
    with store.connect() as db:
        store.message(db, long, identity="finished-old-0", kind="task_update")
        store.message(db, "Plan the zeppelin migration", role="user", identity="asked")
        for number in range(20):
            store.message(db, f"Unrelated chat {number}", identity=f"later-{number}")
    reader = RemRecall(store, {})
    found = reader.gather(Recall(), "zeppelin", brief_notices=True)["history"]
    notice = next(m for m in found if m["id"] == "finished-old-0")
    assert notice["body"] == long[:NOTICE_CHARS] and notice["truncated"] is True
    assert next(m for m in found if m["id"] == "asked")["body"] == "Plan the zeppelin migration"
    named = reader.gather(Recall(message_ids=["finished-old-0"]), "", brief_notices=True)
    assert next(m for m in named["history"] if m["id"] == "finished-old-0")["body"] == long
    # A worker's background replays the reads in full.
    whole = reader.gather(Recall(), "zeppelin")["history"]
    assert next(m for m in whole if m["id"] == "finished-old-0")["body"] == long


def worker_thread(store: RemHomeStore, title: str, answer: str) -> dict[str, Any]:
    """A finished task's linked thread: Rem's prompt, then the worker's long answer."""
    with store.connect() as db:
        task = store.add_task(
            db, Recipe(title=title, type="research", prompt=f"{title}. " + "Background. " * 400)
        )
        run = store.add_run(db, task, "test-" + task["id"], {})
        run.update(state="succeeded")
        store.put(db, "runs", run)
    store.append_threads(
        run["thread_id"],
        [
            {"id": f"{run['id']}-ask", "role": "user", "sender": "rem", "body": "Prompt. " * 500},
            {"id": f"{run['id']}-old", "role": "assistant", "kind": "final", "body": "Old. " * 900},
            {"id": f"{run['id']}-end", "role": "assistant", "kind": "final", "body": answer},
        ],
    )
    return run


def chat_about(store: RemHomeStore, *runs: dict[str, Any]) -> None:
    with store.connect() as db:
        for number in range(150):
            store.message(db, f"Checked the build and the tests again {number}")
        for run in runs:
            store.message(
                db,
                "Finished.",
                identity=f"finished-{run['id']}-0",
                kind="task_update",
                work={"task_id": run["task_id"], "run_id": run["id"], "state": "succeeded"},
            )


def test_rem_reads_a_worker_thread_on_its_own_only_when_it_bears_on_the_message(
    tmp_path: Path,
) -> None:
    """1 Dec 2026: any rare word read three threads of 12,000 characters on almost every reply."""
    store = RemHomeStore(tmp_path)
    falcon = worker_thread(store, "Falcon telemetry audit", "Falcon telemetry is fine.")
    heron = worker_thread(store, "Heron cache audit", "Heron cache is fine.")
    chat_about(store, falcon, heron)
    reader = RemRecall(store, {})
    # Both threads are linked from the newest messages, which used to be enough.
    plain = reader.gather(Recall(), "Thanks, that's all for the build", focused=True)
    assert plain["threads"] == []
    assert {t["thread_id"] for t in plain["linked_threads"]} == {
        falcon["thread_id"],
        heron["thread_id"],
    }
    # A distinctive word in a thread's title reads that thread: its end, without Rem's prompt.
    named = reader.gather(Recall(), "What did the falcon audit find?", focused=True)
    [thread] = named["threads"]
    assert thread["thread_id"] == falcon["thread_id"]
    ids = [m["id"] for m in thread["messages"]]
    assert ids[-1] == f"{falcon['id']}-end" and f"{falcon['id']}-ask" not in ids
    assert sum(len(m["body"]) for m in thread["messages"]) <= FOCUSED_THREAD_CHARS
    assert thread["more_before"]
    # The message replied to reads its own task's thread, whatever the words.
    replied = reader.gather(
        Recall(message_ids=[f"finished-{heron['id']}-0"]), "Follow up on that", focused=True
    )
    assert [t["thread_id"] for t in replied["threads"]] == [heron["thread_id"]]
    # A thread Rem asks for by ID comes back as before, Rem's prompt included.
    asked = reader.gather(
        Recall(threads=[ThreadRead(thread_id=falcon["thread_id"])]), "falcon", focused=True
    )
    assert f"{falcon['id']}-ask" in [m["id"] for m in asked["threads"][0]["messages"]]
    # A worker's background replays reads unfocused, as before.
    assert reader.gather(Recall(), "Thanks, that's all for the build")["threads"]
