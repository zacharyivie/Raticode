"""Run fields kept between reads rely on every run write giving the row a new rowid."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from gofer.ui.rem_home_store import RemHomeStore
from gofer.ui.rem_run_fields import RunFields


def _run(identity: str, state: str = "queued", **fields: Any) -> dict[str, Any]:
    return {
        "id": identity,
        "task_id": "t1",
        "occurrence": f"o-{identity}",
        "state": state,
        **fields,
    }


def test_every_run_write_moves_the_row_and_only_moved_rows_are_read(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    with store.connect() as db:
        for identity in ("a", "b", "c"):
            store.put(db, "runs", _run(identity, note=identity))
    read: list[str] = []

    def convert(identity: str, columns: tuple[Any, ...]) -> str | None:
        read.append(identity)
        # Runs without a note are left out.
        return str(columns[0]) if columns[0] is not None else None

    fields = RunFields("json_extract(body, '$.note')", convert)
    with store.read() as db:
        assert fields.read(db, store.path) == {"a": "a", "b": "b", "c": "c"}
        rowids = dict(db.execute("SELECT id, rowid FROM runs").fetchall())
    assert sorted(read) == ["a", "b", "c"]

    # Saving the newest run again still gives it a new rowid (INSERT OR REPLACE): an upsert
    # that kept it would leave every kept read stale.
    with store.connect() as db:
        store.put(db, "runs", _run("c", "executing", note="changed"))
        store.put(db, "runs", _run("a", "executing"))
    with store.read() as db:
        moved = dict(db.execute("SELECT id, rowid FROM runs").fetchall())
    assert moved["c"] != rowids["c"] and moved["a"] != rowids["a"]

    read.clear()
    with store.read() as db:
        # In rowid order, as a scan of the table lists them; "a" lost its note.
        assert list(fields.read(db, store.path).items()) == [("b", "b"), ("c", "changed")]
    assert sorted(read) == ["a", "c"]
    read.clear()
    with store.read() as db:
        assert fields.read(db, store.path) == {"b": "b", "c": "changed"}
        # Without a file to keep it for, every run is read afresh.
        assert fields.read(db, None) == {"b": "b", "c": "changed"}
    assert sorted(read) == ["a", "b", "c"]
