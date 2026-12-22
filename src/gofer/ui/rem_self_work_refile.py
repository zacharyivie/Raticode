"""Re-rooting: moving a ticket filed under the wrong project to the project its code is in.

Self-work checks the board before it starts anything (rem_self_work's tick). A blocked ticket
moves when its run said its root couldn't hold the work and named files elsewhere; a ticket in
To do or Backlog moves when only another assigned project has the files its text names. The
ranking pass moves a Backlog ticket the same way when its reason says it is in the wrong
project. A ticket only ever moves into one of Rem's assigned projects, and at most
``MAX_REROOTS`` times, so two projects can't trade it back and forth.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from gofer.ui import rem_auto_mode as auto_mode
from gofer.ui import rem_ticket_activity as activity
from gofer.ui.rem_home_models import ACTIVE, now
from gofer.ui.rem_kanban import add_report, get_ticket, put_ticket

if TYPE_CHECKING:
    from gofer.ui.rem_home_store import RemHomeStore

# A ticket moves to another project at most this many times.
MAX_REROOTS = 2
# How many (ticket, revision, run, projects) checks the caller's cache keeps between passes.
FILED_LIMIT = 2000


def refile(
    store: RemHomeStore,
    filed: dict[tuple[Any, ...], bool],
    tickets: list[dict[str, Any]],
    usable: set[str],
    latest_run: Callable[[sqlite3.Connection, str], dict[str, Any] | None],
    *,
    blocked: bool = True,
) -> int:
    """Move tickets filed under the wrong project to the assigned project their code is in.

    ``blocked`` False leaves Blocked tickets where they are: moving one starts it again, and
    with "Retry blocked tasks" off self-work never does that.

    ``filed`` is the caller's cache of checks already made; it is updated in place so a
    ticket isn't checked again until its revision, run or Rem's projects change. Returns how
    many moved.
    """
    moved = 0
    for ticket in tickets:
        if (
            ticket.get("claim")
            or ticket["status"] not in {"blocked", "todo", "backlog"}
            or (ticket["status"] == "blocked" and not blocked)
            or int((ticket.get("rerooted") or {}).get("count") or 0) >= MAX_REROOTS
        ):
            continue
        seen = (ticket["id"], ticket["revision"], ticket.get("run_id"), tuple(sorted(usable)))
        if seen in filed:
            continue
        filed[seen] = True
        # Bounded: the newest checks are enough to skip repeats between passes.
        while len(filed) > FILED_LIMIT:
            filed.pop(next(iter(filed)))
        run = None
        if ticket["status"] == "blocked":
            with store.read() as db:
                run = latest_run(db, ticket["task_id"]) if ticket.get("task_id") else None
            if run is not None and run["state"] in ACTIVE:
                continue
            target = auto_mode.reroot_target(ticket, run, sorted(usable))
        else:
            target = auto_mode.file_under(ticket, sorted(usable))
        if target and target != ticket.get("project_dir"):
            with store.connect() as db:
                moved += move_in(db, ticket["id"], target, run)
    return moved


def move_in(db: sqlite3.Connection, ticket_id: str, target: str, run: dict[str, Any] | None) -> int:
    """Refile one ticket under ``target`` in this transaction, with a timeline entry."""
    ticket = get_ticket(db, ticket_id)
    before = ticket.get("project_dir")
    if ticket.get("claim") or before == target:
        return 0
    count_before = int((ticket.get("rerooted") or {}).get("count") or 0)
    blocked = ticket["status"] == "blocked"
    ticket.update(
        project_dir=target,
        rerooted={
            "from": before,
            "to": target,
            "at": now(),
            "count": count_before + 1,
            "run_id": (run or {}).get("id"),
            # A blocked ticket starts again in a new thread rooted in the new project.
            "pending": blocked,
        },
        # A fresh look at the block, with a fresh allowance of Rem's own retries.
        unblock=None,
        auto_unblocks=0,
        triage=None,
        revision=ticket["revision"] + 1,
    )
    put_ticket(db, ticket)
    activity.add_comment(
        db,
        ticket_id,
        author="rem",
        kind="comment",
        title="Moved to the project its code is in",
        body=(
            f"Moved from {before or 'no project'} to {target}: "
            + (
                "its last run was rooted in a folder that couldn't hold the work. "
                "Rem starts it again in a new thread rooted there."
                if blocked
                else "the files it names are in that project."
            )
        ),
        links=activity.links(run, ticket) if run else None,
        dedupe=f"rerooted:{count_before + 1}:{target}",
    )
    add_report(
        db,
        "note",
        text=f"Moved REM-{ticket['number']} to {Path(target).name}, where its code is.",
    )
    return 1
