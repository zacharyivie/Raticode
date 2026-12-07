"""Batched ID lookups stay within SQLite's 999-value limit and return every match."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from gofer.ui.brain_library import BrainLibrary
from gofer.ui.rem_home_store import RemHomeStore
from gofer.ui.rem_kanban import tickets_by_id
from gofer.utils.sql_ids import SQLITE_MAX_PARAMETERS, rows_for_ids
from tests.helpers.brain_library import library as library  # noqa: F401 - fixture

MANY = 1200


def _limited(db: sqlite3.Connection) -> sqlite3.Connection:
    """Hold the connection to the fewest bound values any SQLite build allows."""
    db.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, SQLITE_MAX_PARAMETERS)
    return db


def test_rows_for_ids_binds_before_and_after_around_each_batch() -> None:
    db = _limited(sqlite3.connect(":memory:"))
    db.execute("CREATE TABLE items(id TEXT, owner TEXT, rank INTEGER)")
    db.executemany(
        "INSERT INTO items VALUES(?,?,?)",
        [(f"i{n}", "me" if n % 2 else "them", n) for n in range(MANY)],
    )
    # 700 values ahead of the IDs leave room for fewer than 500 IDs per batch.
    owners = ["me", *(f"nobody{n}" for n in range(699))]
    ids = [f"i{n}" for n in range(MANY)] + ["i1", "i3", "missing"]
    rows = list(
        rows_for_ids(
            db,
            "SELECT id FROM items WHERE owner IN ("
            + ",".join("?" * len(owners))
            + ") AND id IN ({ids}) AND rank < ?",
            ids,
            before=owners,
            after=(MANY - 1,),
        )
    )
    found = [row[0] for row in rows]
    assert found == [f"i{n}" for n in range(1, MANY - 1, 2)]


def test_tickets_by_id_finds_every_ticket_among_many_ids(tmp_path: Path) -> None:
    store = RemHomeStore(tmp_path)
    with store.connect() as db:
        db.executemany(
            "INSERT INTO kanban_tickets(id, status, body) VALUES(?,?,?)",
            [
                (f"t{n}", "todo", json.dumps({"id": f"t{n}", "title": f"Ticket {n}"}))
                for n in range(MANY)
            ],
        )
    wanted = [f"t{n}" for n in range(MANY)] + ["gone", "t0"]
    with store.read() as db:
        found = tickets_by_id(_limited(db), wanted)
    assert sorted(found) == sorted(f"t{n}" for n in range(MANY))
    assert found["t1199"]["title"] == "Ticket 1199"


def test_library_documents_lookup_finds_every_document_among_many_ids(
    library: BrainLibrary,  # noqa: F811 - fixture
) -> None:
    with library.connect() as db:
        db.executemany(
            "INSERT INTO entities VALUES(?,?,?,?)",
            [
                (
                    "documents",
                    f"d{n}",
                    "brain-a" if n % 3 else "brain-b",
                    json.dumps({"id": f"d{n}", "brainId": "brain-a" if n % 3 else "brain-b"}),
                )
                for n in range(MANY)
            ],
        )
    wanted = [f"d{n}" for n in range(MANY)] + ["gone"]
    everything = {f"d{n}" for n in range(MANY)}
    in_a = {f"d{n}" for n in range(MANY) if n % 3}

    assert set(library.documents(wanted, ["brain-a", "brain-b"])) == everything
    assert set(library.documents(wanted, ["brain-a"])) == in_a
    assert library.document_ids(wanted, ["brain-a", "brain-b"]) == everything
    headers = library.document_headers(["brain-b", "brain-a"], wanted)
    assert set(headers) == everything
    # Brain order first: every brain-b document comes before any brain-a one.
    brains = [header["brainId"] for header in headers.values()]
    assert brains == sorted(brains, key=lambda brain: brain != "brain-b")
