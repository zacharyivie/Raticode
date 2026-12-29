"""Recall ranks linked threads from plain text and a cached thread list, with the same results.

Ranking parsed every thread message's JSON and every linked run on each reply (134 s
of a 524 s reply on 14 Dec 2026). ``thread_message_text`` and the linked-thread cache
must never change which threads recall finds or how it ranks them.
"""

from __future__ import annotations

import logging
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from gofer.ui import rem_home_recall
from gofer.ui import rem_recall_store as recall_store
from gofer.ui.rem_home import RemHome
from gofer.ui.rem_home_recall import Recall, RemRecall
from gofer.ui.rem_home_store import RemHomeStore
from tests.unit.test_rem_home import home as home
from tests.unit.test_rem_home_recall import linked_run

# Searches mixing ASCII words, words SQLite's ASCII-only lower() leaves alone, and words
# only a thought, a removed message or a rewritten message holds.
SEARCHES = [
    "YouTube transcripts report",
    "café Straße naïve",
    "ÜBERSICHT résumé",
    "private reasoning hidden",
    "rewritten replaced removed",
    "numbers 12345",
]


def old_found(db: sqlite3.Connection, thread: str, words: list[str]) -> tuple[int, ...]:
    """Whether each word is in the thread's messages, as recall read it before."""
    row = db.execute(
        "SELECT "
        + ", ".join("coalesce(max(instr(text, ?) > 0), 0)" for _ in words)
        + " FROM (SELECT lower(json_extract(body, '$.body')) AS text "
        "FROM thread_messages WHERE thread=? AND "
        "coalesce(json_extract(body, '$.kind'), '') != 'thought')",
        [*words, thread],
    ).fetchone()
    return tuple(row)


def assert_same_words(store: RemHomeStore) -> None:
    """The text table finds the same words in every thread as the old query."""
    with store.read() as db:
        assert recall_store.complete(db)
        threads = [row[0] for row in db.execute("SELECT DISTINCT thread FROM thread_messages")]
        for search in SEARCHES:
            words = rem_home_recall.search_words(search)
            # Each word alone, then all together: the first word a thread holds is found.
            for asked in [*([word] for word in words), words]:
                found = recall_store.first_found(db, asked)
                for thread in threads:
                    hits = old_found(db, thread, asked)
                    expected = hits.index(1) if any(hits) else -1
                    assert found.get(thread, -1) == expected, (asked, thread)


def rankings(store: RemHomeStore, config: dict[str, Any] | None = None) -> list[Any]:
    reader = RemRecall(store, config or {})
    return [reader._ranked(search, []) for search in SEARCHES]


def old_rankings(store: RemHomeStore, monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """``rankings`` as if the text table weren't filled in yet: the per-thread query."""
    with monkeypatch.context() as patch:
        patch.setattr(recall_store, "complete", lambda db: False)
        patch.setattr(recall_store, "start_backfill", lambda store: None)
        return rankings(store)


def varied_threads(store: RemHomeStore) -> list[dict[str, Any]]:
    """Linked threads holding thoughts, non-ASCII text, rewrites and removed messages."""
    first, second, third = (linked_run(store) for _ in range(3))
    store.append_threads(
        first["thread_id"],
        [
            {"id": "a1", "role": "assistant", "body": "The YouTube transcripts REPORT is done"},
            {"id": "a2", "role": "assistant", "kind": "thought", "body": "Private reasoning"},
            {"id": "a3", "role": "assistant", "kind": "final", "body": "CAFÉ and Straße"},
            {"id": "a4", "role": "assistant", "body": 12345},
            {"id": "a5", "role": "assistant", "kind": "error"},
        ],
    )
    store.append_threads(
        second["thread_id"],
        [
            {"id": "b1", "role": "user", "body": "naïve café ÜBERSICHT"},
            {"id": "b2", "role": "assistant", "body": "Soon rewritten"},
            {"id": "b3", "role": "assistant", "body": "Soon removed"},
            {"id": "b4", "role": "assistant", "body": "Hidden later"},
        ],
    )
    # A rewrite keeps the entry's place (append_threads' upsert), a thought becomes a
    # reply and a reply becomes a thought.
    store.append_threads(
        second["thread_id"],
        [
            {"id": "b2", "role": "assistant", "body": "Now REWRITTEN text"},
            {"id": "b4", "role": "assistant", "kind": "thought", "body": "Hidden later"},
        ],
    )
    store.append_thread(
        first["thread_id"],
        {"id": "a2", "role": "assistant", "body": "Private reasoning, now shown résumé"},
    )
    with store.connect() as db:
        db.execute("DELETE FROM thread_messages WHERE id='b3'")
    store.append_thread(third["thread_id"], {"id": "c1", "role": "assistant", "body": "Résumé"})
    return [first, second, third]


def test_text_table_finds_the_same_words_and_ranks_the_same_as_the_old_query(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    store = RemHomeStore(tmp_path)
    varied_threads(store)
    assert_same_words(store)
    with store.read() as db:
        texts = dict(db.execute("SELECT seq, text FROM thread_message_text"))
    # Thoughts and removed messages aren't kept; SQLite's lower() is ASCII-only.
    assert "hidden later" not in texts.values()
    assert "private reasoning, now shown résumé" in texts.values()
    assert "soon removed" not in texts.values()
    assert "cafÉ and straße" in texts.values()
    assert rankings(store) == old_rankings(store, monkeypatch)
    assert any(entry["relevant"] for ranked in rankings(store) for entry, _ in ranked)


def test_a_message_that_is_not_json_falls_back_to_the_old_query_for_its_thread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    store = RemHomeStore(tmp_path)
    run = varied_threads(store)[0]
    with store.connect() as db:
        db.execute(
            "INSERT INTO thread_messages(thread,id,body) VALUES(?,?,?)",
            (run["thread_id"], "broken", "not json"),
        )
        found = recall_store.first_found(db, ["youtube"])
    assert found[run["thread_id"]] is None
    # The old query can't parse that thread either: recall fails as it did before.
    with pytest.raises(sqlite3.OperationalError):
        rankings(store)
    with pytest.raises(sqlite3.OperationalError):
        old_rankings(store, monkeypatch)


def make_old_store(tmp_path: Path) -> RemHomeStore:
    """A store whose thread messages were written before the text table existed."""
    store = RemHomeStore(tmp_path)
    varied_threads(store)
    with store.connect() as db:
        for operation in ("insert", "update", "delete"):
            db.execute(f"DROP TRIGGER thread_message_text_{operation}")
        db.execute("DROP TABLE thread_message_text_trigram_counts")
        db.execute("DROP TABLE thread_message_text_trigrams")
        db.execute("DROP TABLE thread_message_text_trigrams_fill")
        db.execute("DROP TABLE thread_message_text")
        db.execute("DROP TABLE thread_message_text_backfill")
    run = linked_run(store)
    store.append_threads(
        run["thread_id"],
        [{"id": f"old{n}", "role": "assistant", "body": f"Old YouTube note {n}"} for n in range(9)],
    )
    return RemHomeStore(tmp_path)


def test_backfill_in_batches_gives_the_same_words_and_ranking_as_the_old_query(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    store = make_old_store(tmp_path)
    expected = old_rankings(store, monkeypatch)
    with store.read() as db:
        assert not recall_store.complete(db)
    # Until the backfill is done, ranking reads the old way and gives the same result.
    monkeypatch.setattr(recall_store, "start_backfill", lambda store: None)
    assert rankings(store) == expected
    batches = 0
    while True:
        finished, held = recall_store.backfill(store, 3)
        batches += 1
        assert held < 1
        if batches == 2:
            # Writes between batches, to rows done and not done yet, are the triggers'.
            store.append_thread(
                linked_run(store)["thread_id"],
                {"id": "new", "role": "assistant", "body": "A new YouTube reply"},
            )
            with store.connect() as db:
                db.execute("DELETE FROM thread_messages WHERE id='old7'")
                db.execute(
                    "UPDATE thread_messages SET body=json_set(body, '$.body', 'Résumé report') "
                    "WHERE id IN ('old0', 'old8')"
                )
        if finished:
            break
    assert batches > 3
    assert_same_words(store)
    assert rankings(store) == old_rankings(store, monkeypatch)


def test_recall_fills_in_an_older_store_in_the_background(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    store = make_old_store(tmp_path)
    expected = old_rankings(store, monkeypatch)
    monkeypatch.setattr(recall_store, "BATCH_ROWS", (2, 4))
    monkeypatch.setattr(recall_store, "BATCH_PAUSE", 0.0)
    assert rankings(store) == expected
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        with store.read() as db:
            if recall_store.complete(db):
                break
        time.sleep(0.05)
    assert_same_words(store)
    assert rankings(store) == expected


def run_monitor_start(home: RemHome) -> None:
    """One tick on the monitor thread, as the first tick after Raticode starts runs."""
    home.monitor = threading.Thread(target=home.tick, name="rem-home")
    home.monitor.start()
    home.monitor.join(timeout=30)
    assert not home.monitor.is_alive()


def join_backfills() -> None:
    for thread in threading.enumerate():
        if thread.name == "rem-thread-text":
            thread.join(timeout=30)
            assert not thread.is_alive()


def test_rem_fills_in_an_older_store_when_it_starts_not_in_a_reply(
    home: RemHome, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(recall_store, "BATCH_PAUSE", 0.0)
    started: list[Path] = []
    real_start = recall_store.start_backfill

    def start(store: RemHomeStore) -> None:
        started.append(store.path)
        real_start(store)

    monkeypatch.setattr(recall_store, "start_backfill", start)
    store = make_old_store(home.data_dir)
    ranked: list[str] = []
    monkeypatch.setattr(RemRecall, "_ranked", lambda self, search, *a: ranked.append(search))
    with store.read() as db:
        assert not recall_store.complete(db)
    # No reply asks recall for anything: the start step alone fills it in.
    run_monitor_start(home)
    join_backfills()
    assert started == [home.store.path]
    assert ranked == []
    with store.read() as db:
        assert recall_store.complete(db)
    assert_same_words(store)


def test_rem_starts_no_backfill_on_a_complete_store(home: RemHome, monkeypatch: pytest.MonkeyPatch):
    started: list[Path] = []
    monkeypatch.setattr(recall_store, "start_backfill", started.append)
    with home.store.read() as db:
        assert recall_store.complete(db)
    run_monitor_start(home)
    assert started == []
    assert not [t for t in threading.enumerate() if t.name == "rem-thread-text"]


def test_a_finished_backfill_logs_its_count_and_time_but_no_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    monkeypatch.setattr(recall_store, "BATCH_ROWS", (2, 4))
    monkeypatch.setattr(recall_store, "BATCH_PAUSE", 0.0)
    store = make_old_store(tmp_path)
    with store.read() as db:
        messages = db.execute("SELECT count(*) FROM thread_messages").fetchone()[0]
        texts = [
            row[0]
            for row in db.execute("SELECT json_extract(body, '$.body') FROM thread_messages")
            if isinstance(row[0], str)
        ]
    with caplog.at_level(logging.INFO, logger=recall_store.__name__):
        recall_store._backfill_all(store)
    lines = [r.getMessage() for r in caplog.records if r.name == recall_store.__name__]
    assert len(lines) == 2, lines
    found = re.fullmatch(r"Filled in recall's thread text for (\d+) messages in [\d.]+ s", lines[0])
    assert found, lines[0]
    assert int(found.group(1)) == messages > 0
    # Then the index: its counts and size, no time and no text.
    indexed = re.fullmatch(r"Indexed recall's thread text: (\d+) messages, (\d+) KB", lines[1])
    assert indexed, lines[1]
    with store.read() as db:
        assert (
            int(indexed.group(1))
            == db.execute("SELECT count(*) FROM thread_message_text").fetchone()[0]
        )
    for line in lines:
        for text in texts:
            assert text not in line and text.lower() not in line


def test_clearing_history_empties_the_text_table(home: RemHome):
    store = home.store
    tmp_path = store.path.parent
    run = linked_run(store)
    store.append_thread(
        run["thread_id"], {"id": "secret", "role": "assistant", "body": "Unforgettable secret"}
    )
    # Trigrams sharing no first letter, so the index keeps each one whole.
    store.append_thread(run["thread_id"], {"id": "code", "role": "assistant", "body": "Qzxqzx"})
    with store.read() as db:
        conversation = store.setting(db, "conversation")
        assert db.execute("SELECT count(*) FROM thread_message_text").fetchone()[0] == 2
        assert b"qzx" in b"".join(
            row[0] for row in db.execute("SELECT block FROM thread_message_text_trigrams_data")
        )
    home.clear_history(
        {"request_id": "clear", "conversation_id": conversation["id"], "confirm": True}
    )
    with store.read() as db:
        assert db.execute("SELECT count(*) FROM thread_message_text").fetchone()[0] == 0
        assert recall_store.filled(db)
        # Its trigrams left the index too, not only the count of rows holding them.
        terms = db.execute("SELECT count(*) FROM thread_message_text_trigram_counts")
        assert terms.fetchone()[0] == 0
    for file in tmp_path.glob(store.path.name + "*"):
        assert b"unforgettable secret" not in file.read_bytes(), file.name
        # Nor in the index's pages, where a delete only marks them removed.
        assert b"qzx" not in file.read_bytes().lower(), file.name


def linked_rows(store: RemHomeStore) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    return RemRecall(store, {})._linked()


def test_linked_threads_are_reused_until_a_write_changes_them(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    run = linked_run(store)
    first = linked_rows(store)
    # Nothing changed: the same rows, not read again. A chat message without a task
    # card and a thread message leave them as they are.
    with store.connect() as db:
        store.message(db, "Unrelated chat")
    store.append_thread(run["thread_id"], {"id": "m", "role": "assistant", "body": "Hi"})
    again = linked_rows(store)
    assert again == first and again[0][0] is first[0][0]

    def changed(write: Any, relinked: bool = True) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        linked_rows(store)
        version = rem_home_recall._linked_cache[store.path][0]
        with store.connect() as db:
            write(db)
        after = linked_rows(store)
        assert (rem_home_recall._linked_cache[store.path][0] != version) is relinked
        # What a fresh read gives.
        rem_home_recall._linked_cache.clear()
        assert linked_rows(store) == after
        return after

    def rename(db: sqlite3.Connection) -> None:
        thread = store.get(db, "threads", run["thread_id"])
        store.put(db, "threads", {**thread, "title": "Renamed"})

    assert changed(rename)[0][0]["title"] == "Renamed"

    def finish(db: sqlite3.Connection) -> None:
        store.put(db, "runs", {**store.get(db, "runs", run["id"]), "state": "failed"})

    # A run saved under its own ID links the same threads: they stay cached, and the
    # run's state still comes back as saved.
    assert changed(finish, relinked=False)[0][1]["state"] == "failed"
    second = linked_run(store)
    assert [t["id"] for t, _ in linked_rows(store)] == [second["thread_id"], run["thread_id"]]

    def unlink(db: sqlite3.Connection) -> None:
        db.execute(
            "DELETE FROM messages WHERE json_extract(body, '$.work.run_id')=?", (second["id"],)
        )

    assert [t["id"] for t, _ in changed(unlink)] == [run["thread_id"]]

    def delete(db: sqlite3.Connection) -> None:
        task = store.get(db, "tasks", run["task_id"])
        store.put(db, "tasks", {**task, "deleted_at": "today"})

    assert changed(delete) == []

    def restore(db: sqlite3.Connection) -> None:
        task = store.get(db, "tasks", run["task_id"])
        store.put(db, "tasks", {**task, "deleted_at": None})

    assert [t["id"] for t, _ in changed(restore)] == [run["thread_id"]]

    def touch_task(db: sqlite3.Connection) -> None:
        task = store.get(db, "tasks", run["task_id"])
        store.put(db, "tasks", {**task, "title": "Retitled"})

    assert [t["id"] for t, _ in changed(touch_task, relinked=False)] == [run["thread_id"]]


def test_linked_threads_follow_deletes_and_new_threads(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    run, other, third = linked_run(store), linked_run(store), linked_run(store)
    assert len(linked_rows(store)) == 3

    def fresh(write: Any) -> list[str]:
        linked_rows(store)
        version = rem_home_recall._linked_cache[store.path][0]
        with store.connect() as db:
            write(db)
        after = linked_rows(store)
        assert rem_home_recall._linked_cache[store.path][0] != version
        rem_home_recall._linked_cache.clear()
        assert linked_rows(store) == after
        return [t["id"] for t, _ in after]

    saved: dict[str, Any] = {}

    def drop_thread(db: sqlite3.Connection) -> None:
        saved.update(store.get(db, "threads", run["thread_id"]))
        db.execute("DELETE FROM threads WHERE id=?", (run["thread_id"],))

    assert fresh(drop_thread) == [third["thread_id"], other["thread_id"]]

    def add_thread(db: sqlite3.Connection) -> None:
        store.put(db, "threads", saved)

    # The thread comes back under a new rowid, so first.
    assert fresh(add_thread) == [run["thread_id"], third["thread_id"], other["thread_id"]]

    def delete_run(db: sqlite3.Connection) -> None:
        db.execute("DELETE FROM runs WHERE id=?", (other["id"],))

    assert fresh(delete_run) == [run["thread_id"], third["thread_id"]]

    def delete_task(db: sqlite3.Connection) -> None:
        db.execute("DELETE FROM tasks WHERE id=?", (third["task_id"],))

    assert fresh(delete_task) == [run["thread_id"]]


def test_a_run_progress_save_reads_no_threads_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    store = RemHomeStore(tmp_path)
    runs = [linked_run(store) for _ in range(50)]
    assert len(linked_rows(store)) == 50
    statements: list[str] = []
    opened = store.read

    def traced() -> Any:
        manager = opened()
        db = manager.__enter__()
        db.set_trace_callback(statements.append)

        class Traced:
            def __enter__(self) -> sqlite3.Connection:
                return db

            def __exit__(self, *exc: Any) -> Any:
                db.set_trace_callback(None)
                return manager.__exit__(*exc)

        return Traced()

    monkeypatch.setattr(store, "read", traced)
    target = runs[17]
    with store.connect() as db:
        saved = store.get(db, "runs", target["id"])
        store.put(db, "runs", {**saved, "state": "verifying", "progress": "Checking"})
    after = linked_rows(store)
    reads = [sql for sql in statements if re.search(r"\bthreads\b", sql)]
    assert statements and reads == []
    states = {run["id"]: run["state"] for _, run in after}
    assert states[target["id"]] == "verifying"
    assert sum(state == "succeeded" for state in states.values()) == 49
    monkeypatch.undo()
    rem_home_recall._linked_cache.clear()
    assert linked_rows(store) == after


def test_cached_linked_threads_still_follow_each_readers_permissions(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    config = {
        "projects": [{"root": "/private"}],
        "brain": {"enabled": True, "root": "/brain", "brainIds": ["brain-a"]},
    }
    run = linked_run(store, config, "/private")
    assert [t["thread_id"] for t in RemRecall(store, config).linked_threads()] == [run["thread_id"]]
    assert RemRecall(store, {}).linked_threads() == []
    narrower = {**config, "brain": {"enabled": True, "root": "/brain", "brainIds": []}}
    assert RemRecall(store, narrower).linked_threads() == []
    assert RemRecall(store, config).gather(Recall(), "YouTube")["linked_threads_total"] == 1
