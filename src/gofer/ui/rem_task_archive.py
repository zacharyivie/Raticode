"""Done and Archived tasks in Rem's task list.

The side pane's Done group lists tasks that finished within the last week, newest first.
Every older finished task, and every finished task the user archived, is in Archived tasks
instead. Archived tasks stay out of the polled task list (``rem_task_list``), which sends
only how many there are; the side pane reads them a page at a time when the user opens the
group (``GET /api/rem/tasks?archived=1``).

Archiving stores ``archived_at`` on the task and changes nothing else: no task, run or
thread is deleted, and Move back to Done (``archived: false``) clears it. A task archived
before its newest run finished counts as finished again, so a task that runs again after
being archived comes back to Done when that run ends.

"Finished" mirrors ``taskActivity``'s ``done`` kind in the desktop's lib/remHome.js and the
phone's RemTaskStatus: no run going, not waiting for other tasks, no update to dismiss,
not paused, nothing scheduled, and at least one run.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from typing import Any

from gofer.ui.rem_home_models import ACTIVE, NEEDS_ATTENTION, now
from gofer.ui.rem_home_store import NEWEST_RUN
from gofer.ui.rem_task_after import pending
from gofer.utils.instants import stored_instant

# How long a finished task stays in Done before it moves to Archived tasks by itself.
DONE_FOR = timedelta(days=7)
# The most tasks one archive request names, and the most one Archived page holds.
MOST_TASKS = 5000
MOST_PER_PAGE = 200


def finished(view: dict[str, Any]) -> bool:
    """Whether a task view sits in the Done group (``taskActivity`` kind ``done``)."""
    if view.get("deleted_at"):
        return False
    active = view.get("active_run")
    if active and active.get("state") in ACTIVE:
        return False
    if view.get("dependency") and view.get("state") != "paused":
        return False
    last = view.get("last_run")
    if not last:
        return False
    if last.get("state") in NEEDS_ATTENTION and not last.get("acknowledged"):
        return False
    if last.get("state") == "paused" or view.get("state") == "paused":
        return False
    return not view.get("next_occurrence_at")


def finished_at(view: dict[str, Any]) -> datetime | None:
    """When a finished task's newest run ended, or None when its run never says."""
    last = view.get("last_run") or {}
    return stored_instant(last.get("finished_at"))


def archived_by(view: dict[str, Any], clock: datetime) -> str:
    """Why a task is in Archived tasks: ``user`` (archived after its newest run ended),
    ``age`` (finished more than ``DONE_FOR`` ago), or "" when it isn't archived."""
    if not finished(view):
        return ""
    ended = finished_at(view)
    archived = stored_instant(view.get("archived_at"))
    if archived is not None and (ended is None or archived >= ended):
        return "user"
    if ended is not None and ended <= clock - DONE_FOR:
        return "age"
    return ""


def split(
    tasks: list[dict[str, Any]], clock: datetime
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], datetime | None]:
    """The tasks the list shows, the archived ones newest first, and when the next task
    in Done moves to Archived by age (None when none will without a write)."""
    shown: list[dict[str, Any]] = []
    archived: list[tuple[datetime | None, dict[str, Any]]] = []
    ages_at: datetime | None = None
    for view in tasks:
        if archived_by(view, clock):
            archived.append((finished_at(view), view))
            continue
        shown.append(view)
        ended = finished_at(view) if finished(view) else None
        if ended is not None:
            moment = ended + DONE_FOR
            ages_at = moment if ages_at is None else min(ages_at, moment)
    archived.sort(key=lambda item: item[0].timestamp() if item[0] else 0.0, reverse=True)
    return shown, [view for _, view in archived], ages_at


def counts(archived: list[dict[str, Any]]) -> dict[str, int]:
    """How many archived tasks each Rem has, by Rem id."""
    found: dict[str, int] = {}
    for view in archived:
        rem = str(view.get("rem_id") or "rem")
        found[rem] = found.get(rem, 0) + 1
    return found


def page(
    archived: list[dict[str, Any]],
    clock: datetime,
    *,
    offset: int = 0,
    limit: int = 50,
    rem_id: str | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """One page of archived tasks, newest first, each with ``archived_by``, and the total.

    ``rem_id`` keeps only that Rem's tasks. The views are copies; the list's own stay as
    they were built.
    """
    if offset < 0 or not 0 < limit <= MOST_PER_PAGE:
        raise ValueError(f"Ask for 1 to {MOST_PER_PAGE} archived tasks from offset 0 or later")
    mine = (
        archived
        if rem_id is None
        else [view for view in archived if str(view.get("rem_id") or "rem") == rem_id]
    )
    return [
        {**view, "archived_by": archived_by(view, clock)} for view in mine[offset : offset + limit]
    ], len(mine)


def _light_view(db: sqlite3.Connection, task: dict[str, Any]) -> dict[str, Any]:
    """As much of a task's view as ``finished`` and ``archived_by`` read, from the task's
    row and its newest run's state, dismissal and end alone.

    Archiving holds the write lock, so it never builds whole views (``task_view``), which
    read 20 runs, the start message and workflow drafts for each task.
    """
    row = db.execute(
        "SELECT state, json_extract(body, '$.acknowledged'), json_extract(body, '$.finished_at')"
        " FROM runs WHERE task=? ORDER BY " + NEWEST_RUN + " LIMIT 1",
        (task["id"],),
    ).fetchone()
    view = dict(task)
    view.pop("dependency", None)
    if pending(task) and not task.get("deleted_at"):
        view["dependency"] = {"state": "waiting"}
    run = None
    if row is not None:
        run = {"state": row[0], "acknowledged": bool(row[1]), "finished_at": row[2]}
    view["last_run"] = run
    view["active_run"] = run if run and run["state"] in ACTIVE else None
    return view


def archive(store: Any, payload: dict[str, Any]) -> dict[str, Any]:
    """Archive finished tasks, or with ``archived: false`` move them back to Done.

    ``task_ids`` names the tasks; without it, archiving takes every task in Done now.
    Only finished tasks are archived, so one that started again meanwhile stays where it
    is and is counted in ``skipped``. Only ``archived_at`` changes: the task keeps its
    revision, runs and threads.
    """
    names = payload.get("task_ids")
    if names is not None and (
        not isinstance(names, list)
        or len(names) > MOST_TASKS
        or not all(isinstance(item, str) and 0 < len(item) <= 128 for item in names)
    ):
        raise ValueError(f"task_ids must be a list of at most {MOST_TASKS} task IDs")
    hide = payload.get("archived", True)
    if not isinstance(hide, bool):
        raise ValueError("archived must be true or false")
    if names is None and not hide:
        raise ValueError("Name the tasks to move back to Done in task_ids")

    def operation(db: sqlite3.Connection) -> dict[str, Any]:
        stamp = now()
        clock = stored_instant(stamp)
        assert clock is not None
        if names is None:
            rows = db.execute("SELECT id FROM tasks ORDER BY rowid").fetchall()
            wanted = [str(row[0]) for row in rows]
        else:
            wanted = list(dict.fromkeys(names))
        changed: list[str] = []
        skipped = 0
        for identity in wanted:
            try:
                task = store.get(db, "tasks", identity)
            except KeyError:
                skipped += names is not None
                continue
            view = _light_view(db, task)
            if not finished(view):
                skipped += names is not None
                continue
            if hide:
                if archived_by(view, clock):
                    continue
                task["archived_at"] = stamp
            else:
                if "archived_at" not in task:
                    continue
                task.pop("archived_at")
            store.put(db, "tasks", task)
            changed.append(identity)
        return {
            "archived" if hide else "restored": changed,
            "count": len(changed),
            "skipped": skipped,
        }

    return dict(store.command("tasks.archive", payload, operation))
