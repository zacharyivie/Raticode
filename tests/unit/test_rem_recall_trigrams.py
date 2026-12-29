"""Recall finds its words through a trigram index, with exactly the scan's answers.

``first_found`` read every message's text for every word on each reply. Once the
trigram index over ``thread_message_text`` is filled, a rare word is looked up in it and
confirmed with ``instr`` on the few messages it names; short and common words, and every
word until an older store's index is filled, are still scanned.
"""

from __future__ import annotations

import json
import random
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from gofer.ui import rem_recall_store as recall_store
from gofer.ui.rem_home_store import RemHomeStore

ROWS = 2400
COMMON = ["the", "report", "worker", "branch", "tests", "commit", "review", "update"]
# Each in a few messages only. "zephyr" is the rare six-letter word.
RARE = [
    "zephyr",
    "fifty%off",
    "snake_case_name",
    'said "quoted" twice',
    "Straße",
    "CAFÉ crème",
    "ÜBERSICHT",
]
WORDS = [
    ["a"],
    ["z"],
    ["th"],
    ["ze"],
    ["the"],
    ["zep"],
    ["qqq"],
    ["zephyr"],
    ["zephyrus"],
    ["snake_case"],
    ["e_c"],
    ["fifty%off"],
    ["y%o"],
    ['"quoted"'],
    ['d "q'],
    ["straße"],
    ["café"],
    ["übersicht"],
    ["report"],
    ["worker branch"],
    ["%"],
    ["_"],
    ['"'],
    ["zephyr", "the", "fifty%off", "ze", "missingword", "report"],
]
# The dev branch's triggers, from before the index: they keep the text table only.
OLD_TRIGGERS = [
    """CREATE TRIGGER thread_message_text_insert AFTER INSERT ON thread_messages BEGIN
    INSERT OR REPLACE INTO thread_message_text(seq, thread, text, parsed)
    SELECT NEW.seq, NEW.thread,
        CASE WHEN json_valid(NEW.body) THEN lower(json_extract(NEW.body, '$.body')) END,
        coalesce(json_valid(NEW.body), 0)
    WHERE CASE WHEN json_valid(NEW.body)
        THEN coalesce(json_extract(NEW.body, '$.kind'), '') != 'thought'
        ELSE NEW.body IS NOT NULL END; END""",
    """CREATE TRIGGER thread_message_text_update AFTER UPDATE ON thread_messages BEGIN
    DELETE FROM thread_message_text WHERE seq=OLD.seq;
    INSERT OR REPLACE INTO thread_message_text(seq, thread, text, parsed)
    SELECT NEW.seq, NEW.thread,
        CASE WHEN json_valid(NEW.body) THEN lower(json_extract(NEW.body, '$.body')) END,
        coalesce(json_valid(NEW.body), 0)
    WHERE CASE WHEN json_valid(NEW.body)
        THEN coalesce(json_extract(NEW.body, '$.kind'), '') != 'thought'
        ELSE NEW.body IS NOT NULL END; END""",
    """CREATE TRIGGER thread_message_text_delete AFTER DELETE ON thread_messages BEGIN
    DELETE FROM thread_message_text WHERE seq=OLD.seq; END""",
]


def body(text: Any, kind: str | None = None) -> str:
    entry: dict[str, Any] = {"role": "assistant", "body": text}
    if kind:
        entry["kind"] = kind
    return json.dumps(entry, ensure_ascii=False)


def fill_messages(store: RemHomeStore, rows: int = ROWS, seed: int = 7) -> None:
    """``rows`` thread messages over 30 threads, a NULL thread and one named "None"."""
    chance = random.Random(seed)
    threads: list[str | None] = [*(f"thread-{n:02}" for n in range(30)), None, "None"]
    with store.connect() as db:
        for n in range(rows):
            words = chance.choices(COMMON, k=12)
            words += ["".join(chance.choices("abcdefghijklmnopqrstuvwxy", k=5)) for _ in range(4)]
            if n % 300 == 17:
                words.append(RARE[(n // 300) % len(RARE)])
            if n % 400 == 5:
                words.append("zephyr")
            kind = "thought" if n % 9 == 0 else None
            text: Any = " ".join(words).capitalize()
            if n % 250 == 3:
                text = n
            db.execute(
                "INSERT INTO thread_messages(thread, id, body) VALUES(?, ?, ?)",
                (threads[n % len(threads)], f"m{n}", body(text, kind)),
            )
        # A message that isn't JSON: its thread maps to None.
        db.execute(
            "INSERT INTO thread_messages(thread, id, body) VALUES('thread-04', 'broken', 'zephyr')"
        )


def edit_messages(store: RemHomeStore, seed: int) -> None:
    """Rewrite, hide, show and remove messages, some holding the rare words."""
    chance = random.Random(seed)
    with store.connect() as db:
        seqs = [row[0] for row in db.execute("SELECT seq FROM thread_messages WHERE id!='broken'")]
        for seq in chance.sample(seqs, 40):
            text = f"Rewritten {chance.choice(RARE)} {chance.choice(COMMON)}"
            kind = chance.choice([None, None, "thought", "final"])
            db.execute("UPDATE thread_messages SET body=? WHERE seq=?", (body(text, kind), seq))
        for seq in chance.sample(seqs, 25):
            db.execute("DELETE FROM thread_messages WHERE seq=?", (seq,))
        db.execute(
            "INSERT INTO thread_messages(thread, id, body) VALUES(?, ?, ?)",
            ("thread-new", f"new{seed}", body("A new zephyr and fifty%off")),
        )
        db.execute(
            "UPDATE thread_messages SET body=json_set(body, '$.body', 'Zephyr moved') "
            "WHERE id IN ('m1', 'm2')"
        )


@contextmanager
def statements(db: sqlite3.Connection) -> Iterator[list[str]]:
    seen: list[str] = []
    db.set_trace_callback(seen.append)
    try:
        yield seen
    finally:
        db.set_trace_callback(None)


def scan(db: sqlite3.Connection, words: list[str]) -> dict[str, int | None]:
    """``first_found`` the old way: every word looked for in every message."""
    found = ", ".join("coalesce(max(instr(text, ?) > 0), 0)" for _ in words)
    rows = db.execute(
        f"SELECT thread, min(parsed), {found} FROM thread_message_text "
        "WHERE thread IS NOT NULL GROUP BY thread",
        words,
    ).fetchall()
    return {
        row[0]: tuple(row[2:]).index(1) if row[1] else None
        for row in rows
        if any(row[2:]) or not row[1]
    }


def looked_up(db: sqlite3.Connection, words: list[str]) -> bool:
    """Whether ``first_found`` asked the index rather than only scanning."""
    with statements(db) as seen:
        recall_store.first_found(db, words)
    # Lines starting "--" are FTS5's own statements, the vocabulary's among them.
    return any(" MATCH " in sql and not sql.startswith("--") for sql in seen)


def steps(db: sqlite3.Connection, read: Callable[[], Any]) -> int:
    """The SQLite virtual machine steps ``read`` takes, the index's own queries included."""
    count = [0]

    def step() -> int:
        count[0] += 1
        return 0

    db.set_progress_handler(step, 1)
    try:
        read()
    finally:
        db.set_progress_handler(None, 1)
    return count[0]


def assert_same_as_scan(store: RemHomeStore) -> None:
    with store.read() as db:
        assert db.execute("SELECT count(*) FROM thread_message_text").fetchone()[0] >= 2000
        for words in WORDS:
            assert recall_store.first_found(db, words) == scan(db, words), words
    with store.connect() as db:
        # The index matches the text table row for row.
        db.execute(
            f"INSERT INTO {recall_store.TRIGRAMS}({recall_store.TRIGRAMS}, rank) "
            "VALUES('integrity-check', 1)"
        )


def make_unindexed_store(tmp_path: Path) -> RemHomeStore:
    """A store from before the index: a whole text table and the dev branch's triggers."""
    store = RemHomeStore(tmp_path)
    fill_messages(store)
    with store.connect() as db:
        for name in recall_store.TRIGGERS:
            db.execute(f"DROP TRIGGER {name}")
        db.execute("DROP TABLE thread_message_text_trigram_counts")
        db.execute(f"DROP TABLE {recall_store.TRIGRAMS}")
        db.execute("DROP TABLE thread_message_text_trigrams_fill")
        for trigger in OLD_TRIGGERS:
            db.execute(trigger)
    # Written by the old triggers: in the text table, not in any index.
    store.append_thread("thread-old", {"id": "old", "role": "assistant", "body": "Late zephyr"})
    return RemHomeStore(tmp_path)


def test_the_index_finds_the_same_words_as_the_scan_before_and_after_edits(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    fill_messages(store)
    with store.read() as db:
        assert recall_store.indexed(db)
        found = recall_store.first_found(db, ["zephyr"])
        # Threads holding it, and the unparsed thread. Threads without it are left out.
        assert found["thread-04"] is None
        assert {at for at in found.values() if at is not None} == {0}
        assert len(found) < 30
        # Rare and missing words of three or more letters are looked up; shorter ones
        # and those whose every trigram is in over a quarter of messages are scanned.
        assert looked_up(db, ["zephyr"]) and looked_up(db, ["fifty%off"])
        assert looked_up(db, ['"quoted"']) and looked_up(db, ["snake_case"])
        assert looked_up(db, ["qqq"])
        assert not looked_up(db, ["ze"]) and not looked_up(db, ["the"])
        assert not looked_up(db, ["report"])
    assert_same_as_scan(store)
    edit_messages(store, seed=1)
    assert_same_as_scan(store)
    edit_messages(store, seed=2)
    assert_same_as_scan(store)


def test_the_index_takes_a_tenth_of_the_scans_steps_for_a_rare_word(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    fill_messages(store)
    with store.read() as db:
        words = ["zephyr"]
        assert recall_store.first_found(db, words) == scan(db, words)
        indexed = steps(db, lambda: recall_store.first_found(db, words))
        scanned = steps(db, lambda: scan(db, words))
    assert indexed * 10 <= scanned, (indexed, scanned)


def test_an_older_store_scans_until_its_index_is_filled_in_batches(tmp_path: Path):
    store = make_unindexed_store(tmp_path)
    with store.read() as db:
        # Its triggers are replaced; the index waits for the background fill.
        triggers = dict(db.execute("SELECT name, sql FROM sqlite_schema WHERE type='trigger'"))
        assert all(triggers[name] == sql for name, sql in recall_store.TRIGGERS.items())
        assert recall_store.complete(db) and not recall_store.indexed(db)
        assert not recall_store.filled(db)
        words = ["zephyr"]
        assert not looked_up(db, words)
        assert recall_store.first_found(db, words) == scan(db, words)
        unfilled = steps(db, lambda: recall_store.first_found(db, words))
        scanned = steps(db, lambda: scan(db, words))
    # Every message is read, not a few.
    assert unfilled * 2 > scanned
    batches = 0
    while True:
        finished, held = recall_store.index(store, 500)
        batches += 1
        assert held < 1
        if batches == 2:
            # Writes to rows indexed and not indexed yet, and new rows, between batches.
            edit_messages(store, seed=3)
        if not finished:
            with store.read() as db:
                assert not looked_up(db, words)
        else:
            break
    assert batches > 3
    with store.read() as db:
        assert recall_store.filled(db)
        assert looked_up(db, words)
        indexed = steps(db, lambda: recall_store.first_found(db, words))
        scanned = steps(db, lambda: scan(db, words))
    assert indexed * 10 <= scanned, (indexed, scanned)
    assert_same_as_scan(store)
    edit_messages(store, seed=4)
    assert_same_as_scan(store)


def test_the_index_waits_for_the_text_table(tmp_path: Path):
    store = make_unindexed_store(tmp_path)
    with store.connect() as db:
        db.execute("UPDATE thread_message_text_backfill SET done=0, last=1")
    assert recall_store.index(store, 500)[0] is False
    with store.read() as db:
        assert db.execute("SELECT done FROM thread_message_text_trigrams_fill").fetchone()[0] == 0


def test_opening_a_current_store_changes_no_schema(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    with store.read() as db:
        version = db.execute("PRAGMA schema_version").fetchone()[0]
    store = RemHomeStore(tmp_path)
    with store.read() as db:
        assert db.execute("PRAGMA schema_version").fetchone()[0] == version
