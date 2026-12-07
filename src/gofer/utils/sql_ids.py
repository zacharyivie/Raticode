"""Read the rows for a long list of IDs in batches that SQLite accepts."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Iterator, Sequence
from typing import Any

# The fewest bound values any SQLite build allows in one statement.
SQLITE_MAX_PARAMETERS = 999


def rows_for_ids(
    db: sqlite3.Connection,
    sql: str,
    ids: Iterable[Any],
    *,
    before: Sequence[Any] = (),
    after: Sequence[Any] = (),
    batch: int = 500,
) -> Iterator[Any]:
    """The rows ``sql`` returns for ``ids``, read a batch of IDs at a time.

    ``sql`` names the ID list as ``{ids}``, which becomes one ``?`` per ID in the
    batch. ``before`` and ``after`` are bound ahead of and behind each batch's IDs.
    Repeated IDs are asked for once, in the order they first appear. A batch is made
    smaller when needed, so no statement binds more than SQLite's 999 values.
    """
    wanted = list(dict.fromkeys(ids))
    size = max(1, min(batch, SQLITE_MAX_PARAMETERS - len(before) - len(after)))
    for start in range(0, len(wanted), size):
        chunk = wanted[start : start + size]
        statement = sql.replace("{ids}", ",".join("?" * len(chunk)))
        yield from db.execute(statement, (*before, *chunk, *after)).fetchall()
