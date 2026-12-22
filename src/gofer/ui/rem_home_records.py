"""Rem's home's decision record files: read them in and commit the ones a branch lacks.

``RemHome`` builds one ``RecordFiles`` as ``record_writer`` and keeps ``read_records``,
``write_records`` and ``check_records`` as short calls into it. The file format, the
git reads and the commits live in rem_decision_records; this holds what Rem's home
remembers between calls: each record folder's files at a branch tip, what was last read
in, which writes failed and when the background check last ran.

Every write holds ``records_lock``. A changed file waits while a develop or maintain run
in its project is going (``writer_running``), and the background check starts only from
the monitor thread (``monitor_is_current``), so a test that ticks by hand never commits.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from gofer.ui import rem_decision_records as decision_records
from gofer.ui import rem_decisions as decision_book
from gofer.utils.logging import get_logger

if TYPE_CHECKING:
    from gofer.ui.rem_home_store import RemHomeStore

log = get_logger(__name__)

# How often the background check writes waiting decision record files, per project.
RECORD_CHECK_SECONDS = 60.0


class RecordFiles:
    """One Rem's home's decision record files and the background check that writes them."""

    def __init__(
        self,
        store: RemHomeStore,
        writer_running: Callable[[str], bool],
        monitor_is_current: Callable[[], bool],
    ) -> None:
        self.store = store
        # Whether a develop or maintain run in a project hasn't finished yet.
        self.writer_running = writer_running
        # Whether this is the home's monitor thread, the only one that starts the check.
        self.monitor_is_current = monitor_is_current
        # Decision record files per (project, branch, folder), read at a branch tip.
        self.record_files: dict[tuple[str, str, str], tuple[str, dict[str, str]]] = {}
        # The (tip, decision book revision) each record folder was last read in at.
        self.records_read: dict[tuple[str, str, str], tuple[str, int]] = {}
        # Record writes that failed: (folder key, ID) -> (path, text hash, write_state).
        self.record_failures: dict[tuple[tuple[str, str, str], str], tuple[str, str, Any]] = {}
        # When the background check last wrote each project's records (monotonic).
        self.records_checked: dict[str, float] = {}
        self.next_record_check = 0.0
        self.record_check: threading.Thread | None = None
        self.records_lock = threading.Lock()

    def _record_origins(
        self, project: str, branch: str, files: dict[str, str], book: dict[str, Any]
    ) -> tuple[frozenset[str], frozenset[str]]:
        """Which changed record files a Rem run wrote, and which must wait for one to end.

        Only files whose text differs from what Raticode last wrote or read are looked at.
        A file whose last commit on ``branch`` is one of a run's commits (recorded by the
        decision check) came from Rem. One changed by a commit Raticode doesn't know while a
        writer run in the project is still going waits, so a run's change is never read in
        as the user's edit before its commits are recorded.
        """
        key = decision_book.project_key(project)
        known = {
            i.get("record_path"): i.get("record_hash")
            for i in book["items"]
            if i.get("project") == key and i.get("record_path")
        }
        changed = [
            path for path, text in files.items() if known.get(path) != decision_records.digest(text)
        ]
        if not changed:
            return frozenset(), frozenset()
        with self.store.read() as db:
            seen = decision_records.ledger(db, self.store)
        running = self.writer_running(project)
        by_runs: set[str] = set()
        deferred: set[str] = set()
        for path in changed:
            last = (
                decision_records._out(project, "log", "-1", "--format=%H", branch, "--", path) or ""
            ).strip()
            if last in seen["runs"]:
                by_runs.add(path)
            elif running and last not in seen["raticode"]:
                deferred.add(path)
        return frozenset(by_runs), frozenset(deferred)

    def _record_folder(
        self, project: str
    ) -> tuple[tuple[str, str, str], str, str, dict[str, str]] | None:
        """``(key, branch, tip, files)`` for a project's decision record folder.

        The files are read again only when the landing branch's tip moved. None for a
        project with no landing branch decision, no folder or no such branch. Call with
        ``records_lock`` held.
        """
        with self.store.read() as db:
            book = decision_book.read(db, self.store)
        branch = decision_records.branch_of(book, project)
        if not branch or not Path(project).is_dir():
            return None
        folder = decision_records.folder_of(book, project)
        key = (decision_book.project_key(project) or project, branch, folder)
        tip = decision_records._branch_tip(project, branch)
        if tip is None:
            return None
        cached = self.record_files.get(key)
        if cached is not None and cached[0] == tip:
            return key, branch, tip, dict(cached[1])
        read = decision_records.folder_files(project, branch, folder)
        if read is None:
            return None
        self.record_files[key] = (tip, dict(read))
        return key, branch, tip, read

    def read(self, project: str) -> None:
        """Read a project's decision record files on its landing branch into the store.

        Never commits: the Decisions list and its polls call this. Runs only when the
        branch's tip or the decision book changed since the last read (edits committed
        outside Raticode win), so a poll while nothing happens costs one ``rev-parse``.
        """
        with self.records_lock:
            self._read(project)

    def _read(self, project: str) -> tuple[tuple[str, str, str], str, dict[str, str]] | None:
        """``read`` with ``records_lock`` held: ``(key, branch, files)`` or None."""
        found = self._record_folder(project)
        if found is None:
            return None
        key, branch, tip, files = found
        with self.store.read() as db:
            book = decision_book.read(db, self.store)
        if self.records_read.get(key) == (tip, int(book["revision"])):
            return key, branch, files
        by_runs, deferred = self._record_origins(project, branch, files, book)
        with self.store.connect() as db:
            decision_records.sync(
                db,
                self.store,
                project,
                files=files,
                branch=branch,
                by_runs=by_runs,
                deferred=deferred,
            )
            revision = int(decision_book.read(db, self.store)["revision"])
        if deferred:
            # Changed while a writer run is going: read again once it has finished.
            self.records_read.pop(key, None)
        else:
            self.records_read[key] = (tip, revision)
        return key, branch, files

    def write(self, project: str) -> list[dict[str, Any]]:
        """Read a project's record files in, then commit the files the branch lacks.

        One commit per file on the landing branch (rem_decision_records). Runs after the
        user changes a decision, when a run starts, after Rem adds a record in auto mode
        and from the background check (``check``). A write that failed is tried again only
        once the branch's tip or its checkout's git status changed. Does nothing for a
        project with no landing branch decision: its records stay in the store until it
        has one. Returns the writes that couldn't be made, with their reasons.
        """
        failed: list[dict[str, Any]] = []
        with self.records_lock:
            read = self._read(project)
            if read is None:
                return failed
            key, branch, files = read
            with self.store.read() as db:
                book = decision_book.read(db, self.store)
            writes = decision_records.pending_writes(book, project, files)
            state = decision_records.write_state(project, branch) if writes else None
            for write in writes:
                item = next(i for i in book["items"] if i["id"] == write["id"])
                tried = (key, write["id"])
                attempt = (write["path"], decision_records.digest(write["text"]), state)
                if self.record_failures.get(tried) == attempt:
                    # Nothing it depends on changed since it failed: don't try again yet.
                    failed.append({"id": write["id"], "reason": item.get("record_error")})
                    continue
                verb = (
                    "Record"
                    if write["new"]
                    else "Retire"
                    if item.get("retired_at") and item["status"] == "rejected"
                    else "Update"
                )
                outcome = decision_records.commit_file(
                    project,
                    branch,
                    write["path"],
                    write["text"],
                    f"chore: {verb} decision {item['id']}: {item['question'][:100]}\n\n"
                    f" - Written by Raticode from Rem's decisions "
                    f"({decision_records.TO_FILE.get(item['status'], item['status'])})",
                )
                with self.store.connect() as db:
                    decision_records.mark_written(db, self.store, write["id"], write, outcome)
                if outcome.get("ok"):
                    self.record_failures.pop(tried, None)
                    files[write["path"]] = write["text"]
                    self.record_files[key] = (str(outcome["commit"]), dict(files))
                    state = decision_records.write_state(project, branch)
                else:
                    self.record_failures[tried] = attempt
                    failed.append({"id": write["id"], "reason": outcome.get("reason")})
        return failed

    def _record_projects(self) -> list[str]:
        """Projects that have decision records, as the store keys them."""
        with self.store.read() as db:
            book = decision_book.read(db, self.store)
        return sorted(
            {
                str(i["project"])
                for i in book["items"]
                if i.get("project") and decision_records.is_record(i)
            }
        )

    def check(self) -> None:
        """The background check: write each project's waiting record files.

        Runs from the monitor at most once a minute per project, so a record whose
        checkout was dirty lands soon after it's clean without the Decisions list ever
        committing.
        """
        clock = time.monotonic()
        for project in self._record_projects():
            if clock - self.records_checked.get(project, -RECORD_CHECK_SECONDS) < (
                RECORD_CHECK_SECONDS
            ):
                continue
            self.records_checked[project] = clock
            try:
                self.write(project)
            except (OSError, ValueError, sqlite3.Error) as exc:
                log.warning("Couldn't write %s's decision records: %s", project, exc)

    def start_check(self) -> None:
        """Start the background record check when it's due and none is running.

        Only from the monitor thread: a test that ticks by hand never commits behind its
        back.
        """
        if not self.monitor_is_current():
            return
        if time.monotonic() < self.next_record_check:
            return
        if self.record_check is not None and self.record_check.is_alive():
            return
        self.next_record_check = time.monotonic() + RECORD_CHECK_SECONDS
        self.record_check = threading.Thread(
            target=self.check, daemon=True, name="rem-decision-records"
        )
        self.record_check.start()
