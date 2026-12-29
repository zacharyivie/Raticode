"""Rem's task list as its clients poll it, built again only when something it shows changed.

The desktop's side pane (``GET /api/rem/tasks``) and the phone's ``rem.home`` poll the task
list every few seconds. Building it reads every task and its recent runs, so a large store
made every poll slow. ``TaskList`` keeps the last build and answers from it while:

- the store's ``tasks`` change count (SQLite triggers on tasks, runs and the self-work
  window schedule) is the one it was built at,
- the board's ticket revision (``RemKanban.ticket_revision``), the objectives' revision and
  each project's Ask Rem progress are the ones it was built at, and
- no time-based wait in it has come due since it was built (``next_due``): a waiting
  task's start time, a scheduled occurrence, a run waiting to retry or asleep, or a label
  such as "7:00 PM today" that reads the clock. A wait already past at the build doesn't
  count; the write that settles it does.

When only the change count moved, ``TaskViews`` reads each task's stamp (``stamps``:
rowids from the indexes) and builds again only the tasks whose rows changed, those whose
view reads other tasks, and those whose runs a new chat message links (a view links its run's
start message). A removed chat message or a wait coming due builds every task. A chat
message edited in place, which no trigger counts, shows when its task is next built. Rem's
chat prompt keeps its own ``TaskViews`` of whole views (``prompt_view``) the same way.

List views leave out each task's prompt; ``GET /api/rem/tasks/{id}`` and the phone's
``rem.task`` read one task with it.

A client that already holds a list asks for its changes (``GET /api/rem/tasks?changes=1``):
``changes`` sends only the tasks that differ from the version it names, with every task's ID
in order, so one run's progress doesn't send and parse the whole list again.

Archived tasks (``rem_task_archive``) stay out of the list and its version: it sends only
how many each Rem has, and ``archived_page`` reads them a page at a time. A task in Done
moving to Archived by age splits the list again (``ages_at``) without building any view.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from gofer.ui import rem_task_archive
from gofer.ui.rem_kanban import task_ticket_keys
from gofer.utils.instants import stored_instant

# How long a list stays good while a label or cost in it reads the clock or outside
# files: waits for a time or the self-work window, and a finished workflow draft's costs.
CLOCK_LABELS_FOR = timedelta(seconds=60)
# How many versions ``changes`` can count from. A window polls every few seconds, so one that
# missed more than this reads the whole list.
VERSIONS_KEPT = 16


def next_due(tasks: list[dict[str, Any]], clock: datetime) -> datetime | None:
    """The first moment after ``clock`` a list built then could read differently with no write.

    None when nothing in it depends on the time. Moments at or before ``clock`` are left
    out: the build already read the list as it is past them, and a wait that came due
    changes the list only through a write, which the change count catches. A run can stay
    queued past its ``not_before`` (a retry, a usage-limit wait, or a woken sleeper
    waiting for a free worker), and keeping that moment would build the list again on
    every poll.
    """
    moments: list[datetime | None] = []
    for task in tasks:
        if task.get("enabled", True):
            moments.append(stored_instant(task.get("next_occurrence_at")))
        run = task.get("active_run") or {}
        moments.append(stored_instant(run.get("not_before")))
        sleep = run.get("sleep")
        if isinstance(sleep, dict):
            moments.append(stored_instant(sleep.get("until")))
        for item in (task.get("dependency") or {}).get("prerequisites") or []:
            if item.get("kind") not in {"time", "self_work"}:
                continue
            # "Waiting until 7:00 PM today": the state and the day's name read the clock.
            moments.append(clock + CLOCK_LABELS_FOR)
            if item.get("state") == "waiting" and item.get("kind") == "time":
                moments.append(stored_instant((task.get("schedule") or {}).get("at")))
        draft = task.get("workflow_draft_result") or {}
        if "task_cost" in draft or "test_cost" in draft:
            # Read from the usage ledger and test results, which no trigger counts.
            moments.append(clock + CLOCK_LABELS_FOR)
    return min(
        (moment for moment in moments if moment is not None and moment > clock), default=None
    )


def stamps(db: sqlite3.Connection) -> dict[str, tuple[int, int, int]]:
    """Each task's row's rowid, run count and newest run's rowid, in the order lists show them.

    Every task and run write replaces the whole row (``RemHomeStore.put``), which gives it a
    new rowid, so an unchanged stamp means the same task row and runs. Read from the tasks'
    and runs' indexes, never their bodies. Tasks list in rowid order, as a plain scan of
    the table returns them (``RemHomeStore.task_list``).
    """
    runs = {
        str(task): (int(count), int(newest))
        for task, count, newest in db.execute(
            "SELECT task, count(*), max(rowid) FROM runs GROUP BY task"
        )
    }
    rows = sorted(
        (int(rowid), str(identity)) for identity, rowid in db.execute("SELECT id, rowid FROM tasks")
    )
    return {identity: (rowid, *runs.get(identity, (0, 0))) for rowid, identity in rows}


def _messages(db: sqlite3.Connection) -> tuple[int, int]:
    """How many chat messages there are and the newest one's ``seq``, from the index."""
    count, newest = db.execute("SELECT count(*), coalesce(max(seq), 0) FROM messages").fetchone()
    return int(count), int(newest)


def _linked_since(db: sqlite3.Connection, seen: tuple[int, int]) -> set[str] | None:
    """The tasks whose runs the chat messages written since ``seen`` (``_messages``) link.

    None when a message was also removed, so a view's start message may be gone.
    """
    count, newest = _messages(db)
    added = db.execute("SELECT count(*) FROM messages WHERE seq > ?", (seen[1],)).fetchone()[0]
    if (count, newest) != seen and count != seen[0] + int(added):
        return None
    return {
        str(task)
        for (task,) in db.execute(
            "SELECT DISTINCT r.task FROM messages m JOIN runs r "
            "ON r.id=json_extract(m.body, '$.work.run_id') WHERE m.seq > ?",
            (seen[1],),
        )
    }


def _reads_other_tasks(view: dict[str, Any]) -> bool:
    """Whether a task's view reads rows besides its own: the tasks it waits for and the
    self-work window (rem_task_after), or its workflow draft or source (rem_task_workflow)."""
    return bool(
        "dependency" in view or view.get("workflow_draft") or view.get("workflow_draft_for")
    )


def digest(value: Any) -> str:
    """A short content digest of ``value``, the same for equal JSON."""
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()[:32]


@dataclass
class Built:
    """One build of the list, and what it was built from."""

    counter: int
    due: datetime | None
    # The tasks lists show: every task but the archived ones.
    tasks: list[dict[str, Any]]
    # Ticket keys the tasks name.
    keys: list[str]
    # Bumped on every build, so callers can cache what they derive from ``tasks``.
    token: int
    tickets_at: int = -1
    tickets: dict[str, dict[str, Any]] = field(default_factory=dict)
    objectives_at: int = -1
    # Each project's Ask Rem progress as last built, which changes without a new revision.
    asking: Any = None
    objectives: dict[str, Any] = field(default_factory=dict)
    version: str = ""
    # The views it was built from (TaskViews), which the next poll compares.
    read: Views | None = None
    # Archived tasks newest first, and when the next task in Done moves there by age.
    archived: list[dict[str, Any]] = field(default_factory=list)
    ages_at: datetime | None = None
    # How many archived tasks each Rem has, by Rem id.
    archived_counts: dict[str, int] = field(default_factory=dict)
    # Each listed task's content digest, by task ID, once ``view`` needed them.
    digests: dict[str, str] | None = None


def list_view(store: Any, db: sqlite3.Connection, task: dict[str, Any]) -> dict[str, Any]:
    """A task's view in the list: its summary, without its prompt."""
    view: dict[str, Any] = store.task_view(db, task, summary=True)
    view.pop("prompt", None)
    return view


def prompt_view(store: Any, db: sqlite3.Connection, task: dict[str, Any]) -> dict[str, Any]:
    """A task's view in Rem's chat prompt: its prompt and whole runs, without the traces and
    config a run keeps beside its row, which no part of the prompt reads."""
    view: dict[str, Any] = store.task_view(db, task, internals=False)
    return view


@dataclass
class Views:
    """One read of every task's view, and what it was read from."""

    counter: int
    due: datetime | None
    tasks: list[dict[str, Any]]
    # Each task's stamp (``stamps``) and view as built, None for a deleted task, and the
    # chat's messages then (``_messages``): the next read reuses views whose rows didn't
    # change.
    stamps: dict[str, tuple[int, int, int]]
    views: dict[str, dict[str, Any] | None]
    messages: tuple[int, int]


class TaskViews:
    """Every task's view, kept between reads and built again only where its rows changed.

    ``view_of(store, db, task)`` builds one task's view. Views are shared between readers,
    which must not change them.
    """

    def __init__(
        self,
        store: Any,
        view_of: Callable[[Any, sqlite3.Connection, dict[str, Any]], dict[str, Any]],
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.store, self.view_of, self.clock = store, view_of, clock
        self._read: Views | None = None
        # One build at a time; a reader arriving during a build then reads that build.
        self._lock = threading.Lock()

    def read(self) -> Views:
        """Every task's view as it is now, built again only where the count or clock says."""
        with self._lock:
            last = self._read
            clock = self.clock()
            # Read before the rows, so a write between the two only builds once more.
            counter = self.store.change_counts()["tasks"]
            timely = last is not None and (last.due is None or clock < last.due)
            if last is not None and timely and last.counter == counter:
                return last
            with self.store.read() as db:
                # One snapshot: the stamps and views name the same rows.
                found = stamps(db)
                messages = _messages(db)
                linked = _linked_since(db, last.messages) if last is not None and timely else None
                views: dict[str, dict[str, Any] | None] = {}
                for identity, stamp in found.items():
                    old = last.views.get(identity) if linked is not None and last else None
                    if (
                        last is not None
                        and linked is not None
                        and identity not in linked
                        and last.stamps.get(identity) == stamp
                        and not (old and _reads_other_tasks(old))
                    ):
                        views[identity] = old
                        continue
                    row = db.execute("SELECT body FROM tasks WHERE id=?", (identity,)).fetchone()
                    task = json.loads(row[0]) if row else {"deleted_at": "gone"}
                    views[identity] = (
                        None if task.get("deleted_at") else self.view_of(self.store, db, task)
                    )
            tasks = [view for view in views.values() if view is not None]
            self._read = Views(counter, next_due(tasks, clock), tasks, found, views, messages)
            return self._read


class TaskList:
    """The cached task list ``GET /api/rem/tasks`` and the phone's Rem reads share."""

    def __init__(
        self,
        store: Any,
        kanban: Any,
        objectives: Callable[[], dict[str, Any]],
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.store = store
        self.kanban = kanban
        self.objectives = objectives
        self.clock = clock
        self.builds = 0
        self._built: Built | None = None
        self.views = TaskViews(store, list_view, clock)
        # Each view as last digested, so only the views built again are digested again.
        self._digested: dict[str, tuple[dict[str, Any], str]] = {}
        # The task digests of the newest versions sent, oldest first (``changes``).
        self._versions: dict[str, dict[str, str]] = {}
        # One build at a time; a poll arriving during a build then reads that build.
        self._lock = threading.Lock()

    def tasks(self) -> Built:
        """The tasks as they are now, built again only when the count or the clock says so.

        Tickets and objectives aren't filled in here; ``view`` adds them.
        """
        with self._lock:
            return self._tasks()

    def _tasks(self) -> Built:
        read = self.views.read()
        clock = self.clock()
        built = self._built
        if (
            built is not None
            and built.read is read
            and (built.ages_at is None or clock < built.ages_at)
        ):
            return built
        shown, archived, ages_at = rem_task_archive.split(read.tasks, clock)
        self.builds += 1
        self._built = Built(
            counter=read.counter,
            due=read.due,
            tasks=shown,
            keys=task_ticket_keys(shown),
            token=self.builds,
            read=read,
            archived=archived,
            ages_at=ages_at,
            archived_counts=rem_task_archive.counts(archived),
        )
        if built is not None and built.keys == self._built.keys:
            # The same tickets as the last build named: ``view`` reads them again only once
            # the board's ticket revision moves.
            self._built.tickets, self._built.tickets_at = built.tickets, built.tickets_at
        return self._built

    def archived_page(
        self, *, offset: int = 0, limit: int = 50, rem_id: str | None = None
    ) -> dict[str, Any]:
        """One page of archived tasks, newest first, with their tickets and the total."""
        with self._lock:
            built = self._tasks()
        tasks, total = rem_task_archive.page(
            built.archived, self.clock(), offset=offset, limit=limit, rem_id=rem_id
        )
        return {
            "tasks": tasks,
            "total": total,
            "tickets": self.kanban.resolve(task_ticket_keys(tasks)),
        }

    def view(self) -> tuple[dict[str, Any], str]:
        """The side pane's list: tasks, their tickets and the objectives, with its version."""
        with self._lock:
            result, built = self._view()
            return result, built.version

    def changes(self, known: str) -> dict[str, Any] | None:
        """What turns the list a client holds at version ``known`` into the list now.

        ``changed`` has the tasks that differ, ``order`` every listed task's ID in order (one
        that is missing left the list) and ``base`` is ``known``. The rest is as in ``view``.
        None when that version isn't kept any more; the client then reads the whole list.
        """
        with self._lock:
            result, built = self._view()
            held = self._versions.get(known)
            if held is None:
                return None
            digests = built.digests or {}
            rest = {key: value for key, value in result.items() if key != "tasks"}
            return {
                **rest,
                "base": known,
                "changed": [
                    task for task in built.tasks if held.get(task["id"]) != digests[task["id"]]
                ],
                "order": [task["id"] for task in built.tasks],
                "version": built.version,
            }

    def _digests(self, tasks: list[dict[str, Any]]) -> dict[str, str]:
        """Each task's digest. ``TaskViews`` keeps an unchanged task's view as the same object."""
        kept: dict[str, tuple[dict[str, Any], str]] = {}
        for task in tasks:
            old = self._digested.get(task["id"])
            kept[task["id"]] = old if old and old[0] is task else (task, digest(task))
        self._digested = kept
        return {identity: found for identity, (_, found) in kept.items()}

    def _view(self) -> tuple[dict[str, Any], Built]:
        built = self._tasks()
        stale = not built.version
        tickets_at = self.kanban.ticket_revision()
        if tickets_at != built.tickets_at:
            built.tickets = self.kanban.resolve(built.keys)
            built.tickets_at = tickets_at
            stale = True
        objectives = self.objectives()
        if (
            objectives.get("revision") != built.objectives_at
            or objectives.get("asking") != built.asking
        ):
            built.objectives = objectives
            built.objectives_at = int(objectives.get("revision") or 0)
            built.asking = objectives.get("asking")
            stale = True
        result = {
            "tasks": built.tasks,
            "tickets": built.tickets,
            "objectives": built.objectives,
            # How many tasks each Rem has in Archived tasks, by Rem id.
            "archived": {"counts": built.archived_counts},
        }
        if stale:
            if built.digests is None:
                built.digests = self._digests(built.tasks)
            built.version = digest(
                {
                    **result,
                    "tasks": [[task["id"], built.digests[task["id"]]] for task in built.tasks],
                }
            )
            # The version may be one sent before; it is the newest again.
            self._versions.pop(built.version, None)
            self._versions[built.version] = built.digests
            while len(self._versions) > VERSIONS_KEPT:
                del self._versions[next(iter(self._versions))]
        return result, built
