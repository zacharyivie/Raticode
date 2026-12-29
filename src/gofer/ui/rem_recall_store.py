"""Tables and triggers that let recall rank linked threads without parsing every reply.

Ranking linked threads (``RemRecall._ranked``) looks for a search's words in each
thread's messages. Read from ``thread_messages`` that meant parsing every row's JSON on
every reply, though almost all rows are a worker's thoughts, which recall skips: on
14 Dec 2026 857,000 rows and 1.4 GB, of which 14,000 rows were not thoughts.
``thread_message_text`` keeps each non-thought message's lowercased text, the same
``lower(json_extract(body, '$.body'))`` the old query matched, so one grouped query
over plain text finds the words for every thread.

SQLite triggers keep the table in step with ``thread_messages`` inside each writer's
own transaction. Stores made before it fill it in small batches in the background
(``backfill``); until the last batch is done, recall uses the old per-thread query, so
which threads it finds never changes. A row whose body isn't strict JSON is kept
unparsed (``parsed`` 0), and its thread uses the old query too.

Even plain text means reading every message for every word on each reply. An FTS5
trigram index over the table (``thread_message_text_trigrams``, external content, no
copy of the text) narrows each word of three or more characters to the messages holding
all of its trigrams, and ``instr`` on those confirms the word. The same triggers keep it
in step, with FTS5's ``'delete'`` command for a message's old text. Stores made before
the index fill it the same way in the background (``index``), after the text table;
until that is done, and for short or common words, ``first_found`` scans as before.

``run_brains`` keeps each run's Second Brain settings, a few hundred bytes that decide
whether recall may read the run's thread. They live in the run's saved config, which on
22 Dec 2026 averaged half a megabyte: reading them from there for every run read 1.2 GB
the first time after Raticode started. Triggers on ``run_internals`` keep it in step and
older runs are filled in the background (``fill_brains``). A run without a row there is
read from its config as before (``run_brain_sql``), so a half-filled table changes nothing.

``changes`` row ``linked`` counts writes that can change which threads are linked from
the chat: any write to ``threads``; chat messages whose task card's run is added, changed
or removed; a run saved under a new ID or task; a task saved under a new ID or with its
``deleted_at`` changed; and a run or task deleted. It alone keys recall's cache of linked
threads, so a worker saving its run's progress, which workers do all the time, leaves the
cache in place. ``RemHomeStore.put`` saves with ``INSERT OR REPLACE`` and
``recursive_triggers`` is off, so a save fires only INSERT triggers, never UPDATE or
DELETE ones: the run and task triggers are BEFORE INSERT, while the stored row can still
be compared with the new one.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from collections.abc import Callable, Collection
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from gofer.ui.rem_home_store import RemHomeStore

logger = logging.getLogger(__name__)

# A message's text as recall matches it, or no row for a thought. ``{row}`` is NEW in a
# trigger and thread_messages in the backfill. CASE keeps json_extract off bodies that
# aren't JSON, so a write never fails here.
_KEPT = """
SELECT {row}.seq, {row}.thread,
    CASE WHEN json_valid({row}.body) THEN lower(json_extract({row}.body, '$.body')) END,
    coalesce(json_valid({row}.body), 0)
{source} WHERE CASE WHEN json_valid({row}.body)
    THEN coalesce(json_extract({row}.body, '$.kind'), '') != 'thought'
    ELSE {row}.body IS NOT NULL END
"""
_INSERT = "INSERT OR REPLACE INTO thread_message_text(seq, thread, text, parsed)"
_COUNT_LINKED = "UPDATE changes SET counter=counter+1 WHERE name='linked';"
_RUN_ID = "json_extract({row}.body, '$.work.run_id')"

# The trigram index over thread_message_text's text, the vocabulary it reads each
# trigram's message count from, and how far the fill for older messages got.
TRIGRAMS = "thread_message_text_trigrams"
_COUNTS = "thread_message_text_trigram_counts"
_FILL = "thread_message_text_trigrams_fill"


def _indexed(seq: str) -> str:
    """Whether the index holds row ``seq``: the fill did it, or it came after the fill began.

    Rows in between are the fill's, which reads their text when it gets to them.
    """
    return f"({seq} > (SELECT last FROM {_FILL}) OR {seq} <= (SELECT done FROM {_FILL}))"


def _unindex(seq: str) -> str:
    # FTS5's 'delete' needs the text the row was indexed with, so it runs before the
    # text row changes.
    return (
        f"INSERT INTO {TRIGRAMS}({TRIGRAMS}, rowid, text) SELECT 'delete', seq, text "
        f"FROM thread_message_text WHERE seq={seq} AND {_indexed(seq)};"
    )


def _index(seq: str) -> str:
    return (
        f"INSERT INTO {TRIGRAMS}(rowid, text) SELECT seq, text "
        f"FROM thread_message_text WHERE seq={seq} AND {_indexed(seq)};"
    )


_BRAINS_FILL = "run_brains_fill"


def run_brain_sql(runs: str = "runs") -> str:
    """SQL for a run's Second Brain settings; ``runs`` names the runs table or its alias.

    From its body while that still holds its config, then from ``run_brains``, then from
    its whole saved config.
    """
    kept = f"FROM run_brains WHERE run_brains.id={runs}.id"
    return (
        f"COALESCE(json_extract({runs}.body, '$.config.brain'), "
        f"CASE WHEN EXISTS (SELECT 1 {kept}) THEN (SELECT brain {kept}) "
        "ELSE (SELECT json_extract(side.config, '$.brain') FROM run_internals side "
        f"WHERE side.id={runs}.id) END)"
    )


# Config that isn't JSON gets no row, so reading that run fails as it did before.
_KEEP_BRAIN = (
    "DELETE FROM run_brains WHERE id=NEW.id; "
    "INSERT INTO run_brains(id, brain) SELECT NEW.id, json_extract(NEW.config, '$.brain') "
    "WHERE NEW.config IS NULL OR json_valid(NEW.config);"
)

_NEW_TEXT = f"{_INSERT} {_KEPT.format(row='NEW', source='')};"

# Written the way sqlite_schema keeps them, so an older store's triggers are told apart
# and replaced.
TRIGGERS = {
    "thread_message_text_insert": "CREATE TRIGGER thread_message_text_insert AFTER INSERT ON "
    f"thread_messages BEGIN {_unindex('NEW.seq')} {_NEW_TEXT} {_index('NEW.seq')} END",
    "thread_message_text_update": "CREATE TRIGGER thread_message_text_update AFTER UPDATE ON "
    f"thread_messages BEGIN {_unindex('OLD.seq')} "
    "DELETE FROM thread_message_text WHERE seq=OLD.seq; "
    f"{_unindex('NEW.seq')} {_NEW_TEXT} {_index('NEW.seq')} END",
    "thread_message_text_delete": "CREATE TRIGGER thread_message_text_delete AFTER DELETE ON "
    f"thread_messages BEGIN {_unindex('OLD.seq')} "
    "DELETE FROM thread_message_text WHERE seq=OLD.seq; END",
}


def _schema(stale: list[str]) -> str:
    sql = [
        # One transaction: a write between an old trigger's removal and the new one, or
        # before the fills' starting points are set, would be missed.
        "BEGIN IMMEDIATE;",
        "CREATE TABLE IF NOT EXISTS thread_message_text(seq INTEGER PRIMARY KEY, "
        "thread TEXT, text TEXT, parsed INTEGER NOT NULL);",
        "CREATE INDEX IF NOT EXISTS thread_message_text_thread ON thread_message_text(thread);",
        # The few threads with a message that isn't strict JSON, without reading the rest.
        "CREATE INDEX IF NOT EXISTS thread_message_text_unparsed "
        "ON thread_message_text(thread) WHERE parsed=0;",
        "CREATE TABLE IF NOT EXISTS thread_message_text_backfill("
        "id INTEGER PRIMARY KEY CHECK(id=1), done INTEGER NOT NULL, last INTEGER NOT NULL);",
        # detail='none' keeps only which rows hold a trigram: no phrases, a smaller index.
        f"CREATE VIRTUAL TABLE IF NOT EXISTS {TRIGRAMS} USING fts5(text, "
        "content='thread_message_text', content_rowid='seq', tokenize='trigram', "
        "detail='none');",
        f"CREATE VIRTUAL TABLE IF NOT EXISTS {_COUNTS} USING fts5vocab({TRIGRAMS}, row);",
        f"CREATE TABLE IF NOT EXISTS {_FILL}("
        "id INTEGER PRIMARY KEY CHECK(id=1), done INTEGER NOT NULL, last INTEGER NOT NULL);",
    ]
    for name in stale:
        sql += [f"DROP TRIGGER IF EXISTS {name};", f"{TRIGGERS[name]};"]
    sql += [
        # After the triggers: rows written from here on are theirs; the fills cover the
        # rest, and redoing a text row the backfill shares with them gives the same text.
        "INSERT OR IGNORE INTO thread_message_text_backfill "
        "SELECT 1, 0, coalesce(max(seq), 0) FROM thread_messages;",
        f"INSERT OR IGNORE INTO {_FILL} SELECT 1, 0, coalesce(max(seq), 0) FROM thread_messages;",
        "INSERT OR IGNORE INTO changes VALUES('linked', 0);",
        "CREATE TABLE IF NOT EXISTS run_brains(id TEXT PRIMARY KEY, brain TEXT);",
        f"CREATE TABLE IF NOT EXISTS {_BRAINS_FILL}("
        "id INTEGER PRIMARY KEY CHECK(id=1), done INTEGER NOT NULL, last INTEGER NOT NULL);",
        "CREATE TRIGGER IF NOT EXISTS run_brains_insert AFTER INSERT ON run_internals "
        f"BEGIN {_KEEP_BRAIN} END;",
        # Every progress save writes the run's config again, nearly always the same one.
        "CREATE TRIGGER IF NOT EXISTS run_brains_update AFTER UPDATE OF config ON run_internals "
        f"WHEN OLD.config IS NOT NEW.config BEGIN {_KEEP_BRAIN} END;",
        "CREATE TRIGGER IF NOT EXISTS run_brains_delete AFTER DELETE ON run_internals "
        "BEGIN DELETE FROM run_brains WHERE id=OLD.id; END;",
        f"INSERT OR IGNORE INTO {_BRAINS_FILL} "
        "SELECT 1, 0, coalesce(max(rowid), 0) FROM run_internals;",
    ]
    for operation in ("INSERT", "UPDATE", "DELETE"):
        sql.append(
            f"CREATE TRIGGER IF NOT EXISTS threads_{operation.lower()}_linked "
            f"AFTER {operation} ON threads BEGIN {_COUNT_LINKED} END;"
        )
    new, old = _RUN_ID.format(row="NEW"), _RUN_ID.format(row="OLD")
    for operation, when in (
        ("INSERT", f"{new} IS NOT NULL"),
        ("UPDATE", f"{old} IS NOT {new}"),
        ("DELETE", f"{old} IS NOT NULL"),
    ):
        sql.append(
            f"CREATE TRIGGER IF NOT EXISTS messages_{operation.lower()}_linked "
            f"AFTER {operation} ON messages WHEN {when} BEGIN {_COUNT_LINKED} END;"
        )
    # A save under a stored ID with the same task (or deleted_at) keeps the links.
    sql += [
        "CREATE TRIGGER IF NOT EXISTS runs_insert_linked BEFORE INSERT ON runs "
        "WHEN NOT EXISTS (SELECT 1 FROM runs WHERE id=NEW.id AND task IS NEW.task) "
        f"BEGIN {_COUNT_LINKED} END;",
        "CREATE TRIGGER IF NOT EXISTS tasks_insert_linked BEFORE INSERT ON tasks "
        "WHEN NOT EXISTS (SELECT 1 FROM tasks WHERE id=NEW.id AND "
        "json_extract(body, '$.deleted_at') IS json_extract(NEW.body, '$.deleted_at')) "
        f"BEGIN {_COUNT_LINKED} END;",
    ]
    for table in ("runs", "tasks"):
        sql.append(
            f"CREATE TRIGGER IF NOT EXISTS {table}_delete_linked AFTER DELETE ON {table} "
            f"BEGIN {_COUNT_LINKED} END;"
        )
    sql.append("COMMIT;")
    return "\n".join(sql)


def apply_schema(db: sqlite3.Connection) -> None:
    """Make or bring up to date recall's tables, index and triggers.

    Applied by RemHomeStore after the ``changes`` table exists. Commits any open
    transaction first, as ``executescript`` does.
    """
    current = dict(db.execute("SELECT name, sql FROM sqlite_schema WHERE type='trigger'"))
    stale = [name for name, sql in TRIGGERS.items() if current.get(name) != sql]
    db.executescript(_schema(stale))


def forget_all(db: sqlite3.Connection) -> None:
    """Empty the trigram index outright, once every thread message is deleted.

    A deleted message's trigrams stay in the index's pages, marked removed, until a merge
    rewrites them. Clearing history must leave none of them in the file.
    """
    db.execute(f"INSERT INTO {TRIGRAMS}({TRIGRAMS}) VALUES('delete-all')")


# Each backfill batch aims to hold the write lock about this long. The batch size
# follows from the last batch's time, between these bounds.
BATCH_SECONDS = 0.05
BATCH_ROWS = (50, 20000)
# A pause between batches, so other writes get the lock.
BATCH_PAUSE = 0.05
# A word whose rarest trigram is in more than this share of messages narrows them too
# little for the index to beat one scan.
COMMON_SHARE = 0.25


def complete(db: sqlite3.Connection) -> bool:
    """Whether every thread message older than the triggers is in the text table."""
    row = db.execute("SELECT done >= last FROM thread_message_text_backfill").fetchone()
    return bool(row and row[0])


def indexed(db: sqlite3.Connection) -> bool:
    """Whether every text row older than the index's triggers is in the trigram index."""
    row = db.execute(f"SELECT done >= last FROM {_FILL}").fetchone()
    return bool(row and row[0])


def filled(db: sqlite3.Connection) -> bool:
    """Whether the background fill has nothing left to do."""
    row = db.execute(f"SELECT done >= last FROM {_BRAINS_FILL}").fetchone()
    return complete(db) and indexed(db) and bool(row and row[0])


def _trigrams(word: str) -> list[str]:
    return sorted({word[i : i + 3] for i in range(len(word) - 2)})


def _narrows(db: sqlite3.Connection, word: str, messages: int) -> bool:
    """Whether the index finds ``word``'s messages faster than a scan.

    The trigrams' counts only choose the way; either way finds the same messages, so a
    count the vocabulary folds differently from Python's lower() changes nothing else.
    """
    if len(word) < 3 or "\x00" in word:
        return False
    grams = [gram.lower() for gram in _trigrams(word)]
    counts: dict[str, int] = dict(
        db.execute(
            f"SELECT term, doc FROM {_COUNTS} WHERE term IN ({','.join('?' * len(grams))})",
            grams,
        )
    )
    return min(counts.get(gram, 0) for gram in grams) <= messages * COMMON_SHARE


def _holding(db: sqlite3.Connection, word: str, settled: Collection[str]) -> set[str]:
    """The threads not in ``settled`` with a message holding ``word``.

    Read from the messages with all its trigrams. CASE keeps ``instr`` off a settled
    thread's messages, whose text is then never read.
    """
    match = " AND ".join('"' + gram.replace('"', '""') + '"' for gram in _trigrams(word))
    return {
        row[0]
        for row in db.execute(
            f"SELECT DISTINCT text.thread FROM {TRIGRAMS} "
            f"JOIN thread_message_text AS text ON text.seq={TRIGRAMS}.rowid "
            f"WHERE {TRIGRAMS} MATCH ? AND text.thread IS NOT NULL AND "
            "CASE WHEN text.thread IN (SELECT value FROM json_each(?)) THEN 0 "
            "ELSE instr(text.text, ?) > 0 END",
            (match, json.dumps(list(settled)), word),
        )
    }


def _scanned(
    db: sqlite3.Connection, words: list[str], settled: Collection[str]
) -> list[tuple[str, int]]:
    """Threads not in ``settled`` holding any of ``words``, with the first one each holds."""
    first = " ".join(f"WHEN instr(text, ?) > 0 THEN {i}" for i in range(len(words)))
    return [
        (row[0], row[1])
        for row in db.execute(
            f"SELECT thread, min(CASE {first} END) AS first FROM thread_message_text "
            "WHERE thread IS NOT NULL AND thread NOT IN (SELECT value FROM json_each(?)) "
            "GROUP BY thread HAVING first IS NOT NULL",
            (*words, json.dumps(list(settled))),
        )
    ]


def first_found(db: sqlite3.Connection, words: list[str]) -> dict[str, int | None]:
    """The place in ``words`` of the first one each thread's non-thought messages hold.

    Threads holding none are left out. A word is found as a substring of the lowercased
    text, as the old query found it. A thread with a message that couldn't be parsed maps
    to None: ask the old query. ``words`` go from the one that counts most to the one that
    counts least, and only a thread's best word scores, so once a thread has one its
    messages aren't searched for later words. Once the trigram index is filled, words it
    narrows well are looked up there first and one scan finds the rest.
    """
    if not words:
        return {}
    narrow: list[int] = []
    if indexed(db):
        messages = db.execute("SELECT count(*) FROM thread_message_text").fetchone()[0]
        narrow = [i for i, word in enumerate(words) if _narrows(db, word, messages)]
    best: dict[str, int] = {}
    for i in narrow:
        best.update((thread, i) for thread in _holding(db, words[i], best))
    wide = [i for i in range(len(words)) if i not in narrow]
    if wide:
        settled = [thread for thread, i in best.items() if i < wide[0]]
        for thread, at in _scanned(db, [words[i] for i in wide], settled):
            best[thread] = min(best.get(thread, len(words)), wide[at])
    found: dict[str, int | None] = dict(best)
    for (thread,) in db.execute(
        "SELECT DISTINCT thread FROM thread_message_text WHERE parsed=0 AND thread IS NOT NULL"
    ):
        found[thread] = None
    return found


def _batch(store: RemHomeStore, rows: int, fill: str, source: str, copy: str) -> tuple[bool, float]:
    """Copy up to ``rows`` more of ``source``'s older rows with ``copy``, in one short write.

    ``fill`` holds how far it got (``done``) and where the triggers took over (``last``);
    ``copy`` takes the batch's bounds. Returns whether the fill is complete and how long
    the write held the lock.
    """
    with store.connect() as db:
        began = time.monotonic()
        done, last = db.execute(f"SELECT done, last FROM {fill}").fetchone()
        if done >= last:
            return True, time.monotonic() - began
        # The index reads the text table, which must be whole first.
        if source == "thread_message_text" and not complete(db):
            return False, time.monotonic() - began
        end = db.execute(
            f"SELECT seq FROM {source} WHERE seq>? AND seq<=? ORDER BY seq LIMIT 1 OFFSET ?",
            (done, last, rows - 1),
        ).fetchone()
        upto = end[0] if end else last
        db.execute(copy, (done, upto))
        db.execute(f"UPDATE {fill} SET done=?", (upto,))
        return upto >= last, time.monotonic() - began


def backfill(store: RemHomeStore, rows: int) -> tuple[bool, float]:
    """Copy the text of up to ``rows`` more older thread messages in one short write."""
    copy = (
        f"{_INSERT} {_KEPT.format(row='thread_messages', source='FROM thread_messages')} "
        "AND thread_messages.seq>? AND thread_messages.seq<=?"
    )
    return _batch(store, rows, "thread_message_text_backfill", "thread_messages", copy)


def index(store: RemHomeStore, rows: int) -> tuple[bool, float]:
    """Add up to ``rows`` more older messages' text to the trigram index in one short write.

    Does nothing until the text table is complete: the rows it copies must be there.
    """
    copy = (
        f"INSERT INTO {TRIGRAMS}(rowid, text) SELECT seq, text FROM thread_message_text "
        "WHERE seq>? AND seq<=?"
    )
    return _batch(store, rows, _FILL, "thread_message_text", copy)


def fill_brains(store: RemHomeStore, rows: int) -> tuple[bool, float]:
    """Keep the Second Brain settings of up to ``rows`` more older runs in ``run_brains``.

    Their configs are read on a snapshot, before the short write, so nobody waits for
    that read. A run saved in between has the trigger's row already, which stays. Returns
    whether the fill is complete and how long the batch took.
    """
    began = time.monotonic()
    with store.read() as db:
        done, last = db.execute(f"SELECT done, last FROM {_BRAINS_FILL}").fetchone()
        found = db.execute(
            "SELECT rowid, id, config IS NULL OR json_valid(config), "
            "CASE WHEN json_valid(config) THEN json_extract(config, '$.brain') END "
            "FROM run_internals WHERE rowid>? AND rowid<=? ORDER BY rowid LIMIT ?",
            (done, last, rows),
        ).fetchall()
    upto = found[-1][0] if len(found) == rows else last
    if done < last:
        with store.connect() as db:
            db.executemany(
                "INSERT OR IGNORE INTO run_brains(id, brain) SELECT ?, ? "
                "WHERE EXISTS (SELECT 1 FROM run_internals WHERE id=?)",
                [(run, brain, run) for _, run, readable, brain in found if readable],
            )
            db.execute(f"UPDATE {_BRAINS_FILL} SET done=max(done, ?)", (upto,))
    return upto >= last, time.monotonic() - began


_backfilling: set[Path] = set()
_backfilling_lock = threading.Lock()


def start_backfill(store: RemHomeStore) -> None:
    """Fill in recall's tables and index in the background, once at a time per database."""
    with _backfilling_lock:
        if store.path in _backfilling:
            return
        _backfilling.add(store.path)
    threading.Thread(
        target=_backfill_all, args=(store,), daemon=True, name="rem-thread-text"
    ).start()


def _left(store: RemHomeStore, fill: str, source: str, key: str = "seq") -> int | None:
    """How many of ``source``'s rows ``fill`` has still to copy, or None when it's done."""
    with store.read() as db:
        done, last = db.execute(f"SELECT done, last FROM {fill}").fetchone()
        if done >= last:
            return None
        return int(
            db.execute(
                f"SELECT count(*) FROM {source} WHERE {key}>? AND {key}<=?", (done, last)
            ).fetchone()[0]
        )


def _batches(store: RemHomeStore, step: Callable[[RemHomeStore, int], tuple[bool, float]]) -> None:
    rows = BATCH_ROWS[0]
    while True:
        finished, held = step(store, rows)
        if finished:
            return
        # Grow or shrink the next batch toward BATCH_SECONDS, at most doubling.
        scaled = rows * min(2.0, BATCH_SECONDS / max(held, 0.001))
        rows = max(BATCH_ROWS[0], min(BATCH_ROWS[1], int(scaled)))
        time.sleep(BATCH_PAUSE)


def _backfill_all(store: RemHomeStore) -> None:
    try:
        began = time.monotonic()
        # First: until it's done, the first recall after a start reads every run's config.
        left = _left(store, _BRAINS_FILL, "run_internals", "rowid")
        if left is not None:
            _batches(store, fill_brains)
            logger.info(
                "Kept the Second Brain settings of %d runs for recall in %.1f s",
                left,
                time.monotonic() - began,
            )
        began = time.monotonic()
        left = _left(store, "thread_message_text_backfill", "thread_messages")
        if left is not None:
            _batches(store, backfill)
            # Counts and time only: never a message's text.
            logger.info(
                "Filled in recall's thread text for %d messages in %.1f s",
                left,
                time.monotonic() - began,
            )
        left = _left(store, _FILL, "thread_message_text")
        if left is not None:
            _batches(store, index)
            with store.read() as db:
                size = db.execute(
                    f"SELECT coalesce(sum(length(block)), 0) FROM {TRIGRAMS}_data"
                ).fetchone()[0]
            # Counts and size only.
            logger.info(
                "Indexed recall's thread text: %d messages, %d KB", left, round(size / 1024)
            )
    except (sqlite3.Error, OSError) as exc:
        # The next reply's recall starts it again.
        logger.warning("Couldn't fill in recall's thread text: %s", exc)
    finally:
        with _backfilling_lock:
            _backfilling.discard(store.path)


def linked_count(db: sqlite3.Connection) -> int | None:
    """The count that changes with every write that can change the linked threads.

    Read on the snapshot the threads are read on. None: no count, so don't cache.
    """
    row = db.execute("SELECT counter FROM changes WHERE name='linked'").fetchone()
    return None if row is None else int(row[0])
