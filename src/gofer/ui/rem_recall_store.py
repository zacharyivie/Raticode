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
until that is done, and for short or common words, ``words_found`` scans as before.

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

import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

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
    return complete(db) and indexed(db)


def _scanned(db: sqlite3.Connection, words: list[str]) -> list[Any]:
    """Each thread, whether all its messages parsed, and whether any holds each word."""
    found = "".join(", coalesce(max(instr(text, ?) > 0), 0)" for _ in words)
    return db.execute(
        f"SELECT thread, min(parsed){found} FROM thread_message_text GROUP BY thread", words
    ).fetchall()


def scan(db: sqlite3.Connection, words: list[str]) -> dict[str, tuple[int, ...] | None]:
    """``words_found`` by reading every message's text."""
    return {str(row[0]): tuple(row[2:]) if row[1] else None for row in _scanned(db, words)}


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


def _holding(db: sqlite3.Connection, word: str) -> set[str | None]:
    """The threads with a message holding ``word``, from the messages with all its trigrams."""
    match = " AND ".join('"' + gram.replace('"', '""') + '"' for gram in _trigrams(word))
    return {
        row[0]
        for row in db.execute(
            f"SELECT DISTINCT text.thread FROM {TRIGRAMS} "
            f"JOIN thread_message_text AS text ON text.seq={TRIGRAMS}.rowid "
            f"WHERE {TRIGRAMS} MATCH ? AND instr(text.text, ?) > 0",
            (match, word),
        )
    }


# Each thread once, a seek per thread instead of a read per message. NULL comes first,
# as GROUP BY puts it.
_THREADS = """
WITH RECURSIVE threads(thread) AS (
    SELECT min(thread) FROM thread_message_text
    UNION ALL
    SELECT (SELECT min(thread) FROM thread_message_text WHERE thread > threads.thread)
    FROM threads WHERE threads.thread IS NOT NULL
)
SELECT NULL WHERE EXISTS (SELECT 1 FROM thread_message_text WHERE thread IS NULL)
UNION ALL
SELECT thread FROM threads WHERE thread IS NOT NULL
"""


def words_found(db: sqlite3.Connection, words: list[str]) -> dict[str, tuple[int, ...] | None]:
    """For each thread with messages, whether any non-thought message holds each word.

    A word is found as a substring of the lowercased text, as the old query found it.
    A thread holding a message that couldn't be parsed maps to None: ask the old query.
    Once the trigram index is filled, words it narrows well are looked up there; the
    rest, or every word until then, are found in one scan. The answer is the scan's.
    """
    if not words or not indexed(db):
        return scan(db, words)
    messages = db.execute("SELECT count(*) FROM thread_message_text").fetchone()[0]
    narrow = [i for i, word in enumerate(words) if _narrows(db, word, messages)]
    if not narrow:
        return scan(db, words)
    wide = [i for i in range(len(words)) if i not in narrow]
    threads: list[tuple[str | None, bool, dict[int, int]]]
    if wide:
        threads = [
            (row[0], bool(row[1]), dict(zip(wide, row[2:], strict=True)))
            for row in _scanned(db, [words[i] for i in wide])
        ]
    else:
        unparsed = {
            row[0]
            for row in db.execute("SELECT DISTINCT thread FROM thread_message_text WHERE parsed=0")
        }
        threads = [(row[0], row[0] not in unparsed, {}) for row in db.execute(_THREADS)]
    holding = {i: _holding(db, words[i]) for i in narrow}
    return {
        str(thread): tuple(
            scanned[i] if i in scanned else int(thread in holding[i]) for i in range(len(words))
        )
        if parsed
        else None
        for thread, parsed, scanned in threads
    }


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


_backfilling: set[Path] = set()
_backfilling_lock = threading.Lock()


def start_backfill(store: RemHomeStore) -> None:
    """Fill in the text table, then the index, in the background, once at a time per database."""
    with _backfilling_lock:
        if store.path in _backfilling:
            return
        _backfilling.add(store.path)
    threading.Thread(
        target=_backfill_all, args=(store,), daemon=True, name="rem-thread-text"
    ).start()


def _left(store: RemHomeStore, fill: str, source: str) -> int | None:
    """How many of ``source``'s rows ``fill`` has still to copy, or None when it's done."""
    with store.read() as db:
        done, last = db.execute(f"SELECT done, last FROM {fill}").fetchone()
        if done >= last:
            return None
        return int(
            db.execute(
                f"SELECT count(*) FROM {source} WHERE seq>? AND seq<=?", (done, last)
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
