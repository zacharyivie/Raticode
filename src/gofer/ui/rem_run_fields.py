"""A few fields of every stored run, kept between reads so only runs written since are read.

Reading even one field of a run makes SQLite parse its whole JSON body, and run bodies run
to hundreds of kilobytes, so reading every run takes seconds to tens of seconds on a large
store. Decoding what comes back holds Python's GIL, which stalls every other backend thread,
Rem's chat reply among them. A ``RunFields`` keeps what it last read, per store file, and
reads again:

- nothing while the store's ``tasks`` change count (SQLite triggers on runs) is the one it
  read at;
- otherwise only the runs whose ``rowid`` changed. Every run write replaces the whole row
  (``INSERT OR REPLACE`` in ``RemHomeStore.put``), which gives it a new rowid, and the
  (id, rowid) pairs come from the primary key's index without touching any body.

Runs gone from the store drop out. Values come back in rowid order: the order a plain scan
of the table returns its runs in, so callers that add up or list them see the same order.
"""

from __future__ import annotations

import sqlite3
import threading
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Generic, TypeVar

T = TypeVar("T")

# Store files kept at once: one in the app, more only in tests.
STORES_KEPT = 8
# Runs read per query, well below SQLite's limit on bound values.
CHUNK = 500


def tasks_count(db: sqlite3.Connection) -> int | None:
    """The store's ``tasks`` change count in ``db``'s snapshot; None in a store without one."""
    try:
        row = db.execute("SELECT counter FROM changes WHERE name='tasks'").fetchone()
    except sqlite3.OperationalError:
        return None
    return int(row[0]) if row else None


@dataclass
class _Read:
    """What one store's last read found."""

    counter: int | None = None
    # Every run's rowid at that read, kept or not.
    stamps: dict[str, int] = field(default_factory=dict)
    # Kept runs' values by ID, in rowid order.
    values: dict[str, Any] = field(default_factory=dict)


class RunFields(Generic[T]):
    """``columns`` (SQL over ``runs``) of every run, turned into values by ``convert``.

    ``convert`` gets a run's ID and its columns, and returns None to leave the run out.
    """

    def __init__(self, columns: str, convert: Callable[[str, tuple[Any, ...]], T | None]):
        self.columns = columns
        self.convert = convert
        self._reads: OrderedDict[str, _Read] = OrderedDict()
        # One read at a time, so two callers never parse the same bodies twice.
        self._lock = threading.Lock()

    def read(self, db: sqlite3.Connection, store: Path | None) -> dict[str, T]:
        """Each kept run's value by ID, in rowid order, as ``db`` sees the runs.

        ``store`` names the file to keep the read for. Pass it only for a read-only
        snapshot: a write transaction's rows may be rolled back after the read is kept.
        None reads every run afresh and keeps nothing.
        """
        if store is None:
            found = _Read()
            self._refresh(db, found)
            return found.values
        key = str(store)
        with self._lock:
            seen = self._reads.pop(key, None) or _Read()
            self._reads[key] = seen
            while len(self._reads) > STORES_KEPT:
                self._reads.popitem(last=False)
            # Read first, so the runs read next are never older than the count kept.
            counter = tasks_count(db)
            if counter is None or counter != seen.counter:
                self._refresh(db, seen)
                seen.counter = counter
            return dict(seen.values)

    def _refresh(self, db: sqlite3.Connection, seen: _Read) -> None:
        stamps = {
            str(identity): int(rowid)
            for identity, rowid in db.execute("SELECT id, rowid FROM runs")
        }
        stale = [
            identity for identity, rowid in stamps.items() if seen.stamps.get(identity) != rowid
        ]
        fresh: dict[str, tuple[int, T | None]] = {}
        for start in range(0, len(stale), CHUNK):
            chunk = stale[start : start + CHUNK]
            for identity, rowid, *columns in db.execute(
                f"SELECT id, rowid, {self.columns} FROM runs "
                f"WHERE id IN ({','.join('?' * len(chunk))})",
                chunk,
            ):
                fresh[str(identity)] = (int(rowid), self.convert(str(identity), tuple(columns)))
        kept: dict[str, int] = {}
        listed: list[tuple[int, str, T]] = []
        for identity, rowid in stamps.items():
            if identity in fresh:
                rowid, value = fresh[identity]
            elif seen.stamps.get(identity) != rowid:
                # Removed between the two reads (outside a snapshot).
                continue
            else:
                value = seen.values.get(identity)
            kept[identity] = rowid
            if value is not None:
                listed.append((rowid, identity, value))
        listed.sort(key=lambda item: item[0])
        seen.stamps = kept
        seen.values = {identity: value for _, identity, value in listed}
