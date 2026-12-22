"""Remember content versions served by GET /api/rem/threads/{thread_id}."""

from __future__ import annotations

import sqlite3
import threading
from collections import OrderedDict

# One row per thread, including threads written before these triggers existed.
# A fresh token on every write avoids reusing a revision after deletion and recreation.
# Index the run because a worker and its reviewer can both depend on it.
SCHEMA = """
CREATE TABLE IF NOT EXISTS thread_revisions(
    id TEXT PRIMARY KEY, run TEXT, revision BLOB NOT NULL DEFAULT (randomblob(16))
);
CREATE INDEX IF NOT EXISTS thread_revision_run ON thread_revisions(run);

CREATE TRIGGER IF NOT EXISTS thread_revision_insert AFTER INSERT ON threads BEGIN
    INSERT OR REPLACE INTO thread_revisions(id, run)
    VALUES(NEW.id, json_extract(NEW.body, '$.managedRunId'));
END;
CREATE TRIGGER IF NOT EXISTS thread_revision_update AFTER UPDATE ON threads BEGIN
    UPDATE thread_revisions SET id=NEW.id, run=json_extract(NEW.body, '$.managedRunId'),
        revision=randomblob(16) WHERE id=OLD.id;
END;
CREATE TRIGGER IF NOT EXISTS thread_revision_delete AFTER DELETE ON threads BEGIN
    DELETE FROM thread_revisions WHERE id=OLD.id;
END;

CREATE TRIGGER IF NOT EXISTS transcript_insert AFTER INSERT ON thread_messages BEGIN
    UPDATE thread_revisions SET revision=randomblob(16) WHERE id=NEW.thread;
END;
CREATE TRIGGER IF NOT EXISTS transcript_update AFTER UPDATE ON thread_messages BEGIN
    UPDATE thread_revisions SET revision=randomblob(16) WHERE id IN (OLD.thread, NEW.thread);
END;
CREATE TRIGGER IF NOT EXISTS transcript_delete AFTER DELETE ON thread_messages BEGIN
    UPDATE thread_revisions SET revision=randomblob(16) WHERE id=OLD.thread;
END;

CREATE TRIGGER IF NOT EXISTS thread_run_insert AFTER INSERT ON runs BEGIN
    UPDATE thread_revisions SET revision=randomblob(16) WHERE run=NEW.id;
END;
CREATE TRIGGER IF NOT EXISTS thread_run_update AFTER UPDATE ON runs BEGIN
    UPDATE thread_revisions SET revision=randomblob(16) WHERE run IN (OLD.id, NEW.id);
END;
CREATE TRIGGER IF NOT EXISTS thread_run_delete AFTER DELETE ON runs BEGIN
    UPDATE thread_revisions SET revision=randomblob(16) WHERE run=OLD.id;
END;

INSERT INTO thread_revisions(id, run)
SELECT id, json_extract(body, '$.managedRunId') FROM threads
WHERE id NOT IN (SELECT id FROM thread_revisions);
"""


def revision(db: sqlite3.Connection, identity: str) -> bytes | None:
    """None forces a normal read, including the usual 404 for a missing thread."""
    try:
        row = db.execute("SELECT revision FROM thread_revisions WHERE id=?", (identity,)).fetchone()
    except sqlite3.OperationalError:
        return None
    return row[0] if row else None


class ThreadPolls:
    """Only version strings, per backend and access level. Never retain transcripts."""

    def __init__(self) -> None:
        self._versions: OrderedDict[tuple[bytes, bool], str] = OrderedDict()
        self._lock = threading.Lock()

    def unchanged(self, stamp: bytes | None, agent: bool, known: str) -> bool:
        if stamp is None or not known:
            return False
        with self._lock:
            key = (stamp, agent)
            if self._versions.get(key) != known:
                return False
            self._versions.move_to_end(key)
            return True

    def remember(self, stamp: bytes, agent: bool, version: str) -> None:
        with self._lock:
            self._versions[stamp, agent] = version
            if len(self._versions) > 512:
                self._versions.popitem(last=False)
