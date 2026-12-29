"""The background check when another process is writing the library.

A Rem thread's own process indexes the note it just saved and holds the library's write
lock while it publishes. The desktop's background check finds the same file and used to
wait 30 seconds for the lock, fail with "database is locked", and never refresh that
brain again until Raticode restarted.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from gofer.core.sqlite_busy import database_busy
from gofer.ui import brain_library
from gofer.ui.brain_library import BrainLibrary
from tests.helpers.brain_library import library as library  # noqa: F401 - fixture
from tests.helpers.brain_library import wait_idle, wait_task, write


@pytest.fixture(autouse=True)
def short_wait(monkeypatch) -> None:
    # Not raising, so on code without the short wait the tests fail on what it does.
    monkeypatch.setattr(brain_library, "REFRESH_BUSY_TIMEOUT", 0.2, raising=False)


def opened(library: BrainLibrary, tmp_path: Path) -> tuple[dict[str, Any], Path]:
    root = tmp_path / "brain"
    write(root, "notes.md", "# Notes\n\nThe index preserves exact evidence.\n")
    brain = library.open({"root": str(root)})
    wait_idle(library)
    return brain, root


@contextmanager
def another_writer(library: BrainLibrary) -> Iterator[None]:
    """Another process holding the library's write lock, as a publishing re-index does."""
    other = sqlite3.connect(library.database)
    other.execute("BEGIN IMMEDIATE")
    try:
        yield
    finally:
        other.rollback()
        other.close()


def paths(library: BrainLibrary) -> set[str]:
    return {doc["path"] for doc in library.entities("documents")}


def test_a_locked_library_only_delays_the_background_refresh(library, tmp_path):
    brain, root = opened(library, tmp_path)
    write(root, "new.md", "# New\n")
    with another_writer(library):
        began = time.monotonic()
        with pytest.raises(sqlite3.OperationalError) as caught:
            library._monitor_pass()
        # The library's lock is held meanwhile, so the wait is far under BUSY_TIMEOUT.
        assert time.monotonic() - began < brain_library.BUSY_TIMEOUT / 3
    assert database_busy(caught.value)

    library._monitor_pass()
    wait_idle(library)
    assert "new.md" in paths(library)
    # A refresh asked for by hand starts too.
    assert wait_task(library, library.start_task("index", {"brainId": brain["id"]}))["state"] == (
        "done"
    )


def test_a_locked_library_does_not_stop_the_rest_of_the_pass(library, tmp_path, monkeypatch):
    _, root = opened(library, tmp_path)
    write(root, "new.md", "# New\n")
    checked: list[object] = []
    monkeypatch.setattr(library, "_scheduled_backups", checked.append)
    with another_writer(library), pytest.raises(sqlite3.OperationalError):
        library._monitor_pass()
    assert len(checked) == 1


def test_other_database_errors_still_end_the_pass(library, tmp_path, monkeypatch):
    _, root = opened(library, tmp_path)
    write(root, "new.md", "# New\n")
    checked: list[object] = []
    monkeypatch.setattr(library, "_scheduled_backups", checked.append)

    def broken(*_: Any, **__: Any) -> dict[str, Any]:
        raise sqlite3.OperationalError("no such table: tasks")

    monkeypatch.setattr(library, "start_task", broken)
    with pytest.raises(sqlite3.OperationalError, match="no such table"):
        library._monitor_pass()
    assert not checked


def test_no_second_index_after_the_other_process_indexed_the_file(library, tmp_path):
    brain, root = opened(library, tmp_path)
    write(root, "new.md", "# New\n")
    with another_writer(library), pytest.raises(sqlite3.OperationalError):
        library._monitor_pass()
    tool = BrainLibrary(tmp_path / "app", start=False, recover=False)
    tool.scan(brain["id"])
    tool.close()
    before = len(library.snapshot()["tasks"])
    library._monitor_pass()
    assert len(library.snapshot()["tasks"]) == before


@pytest.mark.parametrize(("passes", "warnings"), [(1, 0), (5, 1)])
def test_the_monitor_warns_only_when_the_library_stays_locked(
    library, monkeypatch, caplog, passes, warnings
):
    left = iter(range(passes))

    def busy() -> None:
        next(left)
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(library, "_monitor_pass", busy)
    waits = iter([False] * passes + [True])
    monkeypatch.setattr(library.stop, "wait", lambda _seconds: next(waits))
    with caplog.at_level(logging.INFO, logger=brain_library.log.name):
        library._monitor()
    logged = [record for record in caplog.records if "background check" in record.getMessage()]
    assert [record.levelno for record in logged].count(logging.WARNING) == warnings
    assert not [record for record in logged if record.levelno > logging.WARNING]
    assert not [record for record in logged if record.exc_info]


def test_publishing_decodes_the_documents_once_under_the_write_lock(library, tmp_path, monkeypatch):
    """The lock is held for as long as the documents take to decode, so once is enough."""
    brain, root = opened(library, tmp_path)
    write(root, "new.md", "# New\n")
    decoded: list[str | None] = []
    entities: Callable[[str, str | None], list[dict[str, Any]]] = library.entities

    def counting(kind: str, brain_id: str | None = None) -> list[dict[str, Any]]:
        if kind == "documents" and getattr(library._reader, "writing", False):
            decoded.append(brain_id)
        return entities(kind, brain_id)

    monkeypatch.setattr(library, "entities", counting)
    library.scan(brain["id"])
    assert decoded == [brain["id"]]
    assert "new.md" in paths(library)


def test_brain_json_is_the_same_from_a_publish_and_a_full_read(library, tmp_path):
    brain, root = opened(library, tmp_path)
    write(root, "a-first.md", "# First\n\nSee [notes](notes.md).\n")
    write(root, "notes.md", "# Notes\n\nEdited.\n")
    library.scan(brain["id"])
    portable = root / ".raticode" / "brain.json"
    published = portable.read_bytes()
    library._portable(brain["id"])
    assert portable.read_bytes() == published


def test_an_unchanged_scan_in_another_process_writes_nothing(library, tmp_path):
    """Every Rem thread that saves a note scans from its own process."""
    brain, root = opened(library, tmp_path)
    targets = [f"target-{number}.md" for number in range(8)]
    for name in targets:
        write(root, name, f"# {name}\n")
    write(root, "links.md", "# Links\n\n" + " ".join(f"[to]({name})" for name in targets) + "\n")
    library.scan(brain["id"])
    links = next(doc for doc in library.entities("documents") if doc["path"] == "links.md")
    assert len(links["cites"]) == len(targets)
    before = library.revision()
    script = (
        "import sys; from pathlib import Path; from gofer.ui.brain_library import BrainLibrary; "
        "library = BrainLibrary(Path(sys.argv[1]), start=False, recover=False); "
        "library.scan(sys.argv[2]); library.close()"
    )
    # Two hash seeds, since each orders a set of IDs its own way.
    for seed in ("1", "2"):
        subprocess.run(
            [sys.executable, "-c", script, str(tmp_path / "app"), brain["id"]],
            env={**os.environ, "PYTHONHASHSEED": seed, "PYTHONPATH": os.pathsep.join(sys.path)},
            check=True,
            timeout=60,
        )
    assert library.revision() == before
