"""Each board ticket's timeline: what happened to it, in order, and who said what.

Rem's tickets keep their timeline here, in Rem's store.

Status entries are written by the code that moves a ticket, in the same transaction, from the
records that caused the move: the run's state, its stop reason, the question it asks, the
review's checks. Nothing here is made up or written by a model. Moves the user doesn't need
explained (assigning, or leaving Backlog or To do) get no entry.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from gofer.ui.rem_home_models import completion_recap, now
from gofer.ui.rem_home_sleep import asleep
from gofer.utils.instants import stored_instant

# What one entry may hold. Longer text is kept in ``details``, which clients fold away.
BODY_CHARS = 1200
DETAIL_CHARS = 8000
# The newest entries a ticket's timeline shows; older ones stay stored.
TIMELINE_ENTRIES = 200
COMMENT_CHARS = 20_000
# Rem tries to get one of its blocked tickets going on its own at most this many times,
# until the user moves the ticket or follows it up.
AUTO_UNBLOCKS = 1

STATUS_LABELS = {
    "backlog": "Backlog",
    "todo": "To do",
    "in_progress": "In progress",
    "in_review": "In review",
    "blocked": "Blocked",
    "done": "Done",
    "cancelled": "Cancelled",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS kanban_comments(
    seq INTEGER PRIMARY KEY AUTOINCREMENT, ticket TEXT NOT NULL, dedupe TEXT,
    body TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS kanban_comments_ticket ON kanban_comments(ticket, seq);
CREATE UNIQUE INDEX IF NOT EXISTS kanban_comments_dedupe
    ON kanban_comments(ticket, dedupe) WHERE dedupe IS NOT NULL;
"""


def clip(text: Any, limit: int, *, strip: bool = True) -> str:
    """``text`` cut to ``limit`` characters, ending in an ellipsis when it was longer.

    Surrounding white space is trimmed first unless ``strip`` is False.
    """
    value = str(text or "")
    if strip:
        value = value.strip()
    return value if len(value) <= limit else value[: limit - 1].rstrip() + "…"


def split_text(text: Any) -> tuple[str, str]:
    """A short body and, for long text, the whole of it as folded details."""
    value = str(text or "").strip()
    if len(value) <= BODY_CHARS:
        return value, ""
    return completion_recap(value), clip(value, DETAIL_CHARS)


# Rem's tickets -------------------------------------------------------------------------------


def add_comment(
    db: sqlite3.Connection,
    ticket_id: str,
    *,
    author: str,
    body: str,
    kind: str = "comment",
    title: str = "",
    status_from: str = "",
    status_to: str = "",
    details: str = "",
    checks: list[dict[str, Any]] | None = None,
    links: dict[str, Any] | None = None,
    dedupe: str | None = None,
) -> dict[str, Any] | None:
    """Append one entry to a Rem ticket's timeline; returns it, or None when it repeats.

    ``dedupe`` names the event, so the same transition seen again after a restart or by a
    second poll is written once. A status entry that says exactly what the last one said is
    also skipped, so a ticket that keeps hitting the same wall doesn't fill its timeline.
    """
    entry = {
        "id": str(uuid4()),
        "at": now(),
        "author": author,
        "kind": kind,
        "title": clip(title, 200),
        "body": clip(body, COMMENT_CHARS if kind == "comment" else BODY_CHARS),
        "from": status_from,
        "to": status_to,
        "details": clip(details, DETAIL_CHARS),
        "checks": (checks or [])[:30],
        **{k: str(v) for k, v in (links or {}).items() if v},
    }
    if kind == "status":
        last = db.execute(
            "SELECT body FROM kanban_comments WHERE ticket=? ORDER BY seq DESC LIMIT 1",
            (ticket_id,),
        ).fetchone()
        previous = json.loads(last[0]) if last else {}
        if (
            previous.get("kind") == "status"
            and previous.get("to") == status_to
            and previous.get("title") == entry["title"]
            and previous.get("body") == entry["body"]
        ):
            return None
    cursor = db.execute(
        "INSERT OR IGNORE INTO kanban_comments(ticket, dedupe, body) VALUES(?,?,?)",
        (ticket_id, dedupe, json.dumps(entry, sort_keys=True)),
    )
    return entry if cursor.rowcount else None


def read_comments(db: sqlite3.Connection, ticket_id: str) -> tuple[list[dict[str, Any]], int]:
    """A Rem ticket's newest entries, oldest first, and how many older ones were left out."""
    total = int(
        db.execute("SELECT COUNT(*) FROM kanban_comments WHERE ticket=?", (ticket_id,)).fetchone()[
            0
        ]
    )
    rows = db.execute(
        "SELECT body FROM kanban_comments WHERE ticket=? ORDER BY seq DESC LIMIT ?",
        (ticket_id, TIMELINE_ENTRIES),
    ).fetchall()
    return [json.loads(r[0]) for r in reversed(rows)], max(0, total - len(rows))


def links(run: dict[str, Any] | None, ticket: dict[str, Any] | None = None) -> dict[str, Any]:
    """The task, run and thread a status entry points to."""
    source = run or {}
    fallback = ticket or {}
    return {
        "task_id": source.get("task_id") or fallback.get("task_id") or "",
        "run_id": source.get("id") or fallback.get("run_id") or "",
        "thread_id": source.get("thread_id") or fallback.get("thread_id") or "",
    }


def run_checks(run: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The run's acceptance checks as its review last judged them, by name."""
    if not run:
        return []
    names = {
        c.get("id"): str(c.get("description") or "")
        for c in (run.get("recipe") or {}).get("acceptance_criteria") or []
    }
    checks = []
    for criterion in run.get("criteria") or []:
        name = names.get(criterion.get("id"))
        if name:
            checks.append({"name": clip(name, 300), "result": str(criterion.get("result") or "")})
    return checks


def failed_checks(run: dict[str, Any] | None) -> list[str]:
    return [c["name"] for c in run_checks(run) if c["result"] == "fail"]


# What a run says about its ticket ---------------------------------------------------------------


def run_phase(run: dict[str, Any] | None, at: datetime | None = None) -> str:
    """Where a ticket's run is, in the board's terms.

    ``settling`` is a run being stopped: the ticket waits for the outcome rather than moving
    twice. ``waiting`` is finished work whose proof is a future event the review waits for.
    """
    if run is None:
        return "missing"
    state = run.get("state")
    if state == "cancelling":
        return "settling"
    if state == "paused":
        return "paused"
    if state == "queued":
        until = stored_instant(run.get("not_before"))
        if run.get("waiting_for") and until and until > (at or datetime.now(UTC)):
            return "waiting"
        return "review" if run.get("resume_review") else "working"
    if state in {"executing", "repairing"}:
        return "working"
    if state == "verifying":
        return "review"
    if state == "succeeded":
        return "done"
    if state == "blocked":
        return "needs_user" if run.get("needs_user") else "failed"
    if state == "cancelled":
        return "stopped"
    if state == "outcome_unknown":
        return "unknown"
    return "failed"


PHASE_STATUS = {
    "working": "in_progress",
    "review": "in_review",
    "waiting": "blocked",
    # Paused keeps the ticket out of Done and off the "needs you" list; its comment says why.
    "paused": "blocked",
    "done": "done",
    "needs_user": "blocked",
    "failed": "blocked",
    "stopped": "blocked",
    "unknown": "blocked",
    "missing": "blocked",
}


def target_status(
    ticket: dict[str, Any], run: dict[str, Any] | None, at: datetime | None = None
) -> str | None:
    """The column a ticket following its run belongs in now, or None to leave it.

    Only a run that finished after a block can mark a blocked ticket done, so an older
    result never clears a newer problem.
    """
    phase = run_phase(run, at)
    if phase == "settling":
        return None
    target = PHASE_STATUS[phase]
    if ticket["status"] == "blocked" and target == "done" and run is not None:
        finished, blocked = (
            stored_instant(run.get("finished_at")),
            stored_instant(ticket.get("blocked_at")),
        )
        if not finished or (blocked is not None and finished <= blocked):
            return None
    if ticket["status"] == "blocked" and phase == "missing":
        return None
    return target


def sync_key(run: dict[str, Any] | None, at: datetime | None = None) -> str:
    """Names one state of one run, so a status change for it is applied and noted once."""
    if run is None:
        return "missing"
    return f"{run.get('id')}:{run.get('epoch', 0)}:{run_phase(run, at)}"


def block_reason(run: dict[str, Any] | None, at: datetime | None = None) -> tuple[str, str, str]:
    """Why a run leaves its ticket blocked: a headline, the reason and folded details."""
    phase = run_phase(run, at)
    if run is None:
        return "Task record removed", "The record of this ticket's run was removed.", ""
    summary = str(run.get("summary_short") or "").strip()
    if phase == "waiting" and asleep(run):
        # A worker's sleep (rem_home_sleep). Its next check time changes with every sleep,
        # so it stays out of the entry: one entry covers every sleep of this stretch of work.
        awaited = str(run.get("waiting_for") or "an outside event")
        return (
            "Sleeping",
            f"The worker is waiting for {awaited}. Rem wakes it in the same thread to check "
            "again; it holds no worker meanwhile.",
            "",
        )
    if phase == "waiting":
        awaited = str(run.get("waiting_for") or "an outside event")
        return (
            "Waiting",
            f"The work is done and the review is waiting for {awaited} before checking again.",
            "",
        )
    if phase == "paused":
        if (run.get("paused") or {}).get("by") == "priority":
            return (
                "Paused for your work",
                "Paused so your own work could run first. Rem resumes it in the same thread "
                "as soon as a thread is free again.",
                "",
            )
        return (
            "Paused",
            "Paused by you. Resume the task to continue in the same thread.",
            "",
        )
    if phase == "needs_user":
        question = str(run.get("user_question") or summary or "The task needs your decision.")
        body, details = split_text(question)
        return "Waiting for your answer", body, details
    if phase == "stopped":
        return "Task stopped", "The task was stopped before it finished.", ""
    if phase == "unknown":
        body, details = split_text(summary or "The run timed out.")
        return "Outcome unknown", f"The run stopped without a known outcome. {body}", details
    failed = failed_checks(run)
    if failed:
        body = "The review left these checks unresolved: " + "; ".join(failed[:6])
        if len(failed) > 6:
            body += f"; and {len(failed) - 6} more"
        return "Review checks failed", body, clip(run.get("review_feedback"), DETAIL_CHARS)
    stop = str(run.get("stop_reason") or "")
    if stop:
        return "Task stopped", stop, ""
    body, details = split_text(summary or "The task couldn't finish.")
    return "Task failed", body, details


def transition_entry(
    ticket: dict[str, Any],
    target: str,
    run: dict[str, Any] | None,
    *,
    resumed_by: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """The status entry for a ticket that follows its run from its status to ``target``.

    Returns ``title``, ``body``, ``details`` and ``checks`` taken from the run's records.
    ``resumed_by`` says what Rem did to get a blocked ticket going, when it did.
    """
    before = ticket["status"]
    if target == "blocked":
        headline, body, details = block_reason(run, at)
        return {
            "title": f"Blocked: {headline.lower()}" if headline else "Blocked",
            "body": body,
            "details": details,
            "checks": run_checks(run) if headline == "Review checks failed" else [],
        }
    if target == "in_progress":
        if before == "in_review":
            failed = failed_checks(run)
            body = (
                "The review asked for changes to: " + "; ".join(failed[:6])
                if failed
                else "The review asked for changes, so the worker is fixing them."
            )
            return {
                "title": "Moved back to In progress: changes requested",
                "body": body,
                "details": clip((run or {}).get("review_feedback"), DETAIL_CHARS),
                "checks": run_checks(run),
            }
        same_run = run is not None and run.get("id") == ticket.get("run_id")
        woke = same_run and before == "blocked" and isinstance((run or {}).get("sleep"), dict)
        why = resumed_by or (
            "The worker woke from its sleep and is checking again in its thread."
            if woke
            else "The task resumed in its thread."
            if same_run
            else "The task was run again."
        )
        return {
            "title": "Moved to In progress: task " + ("resumed" if same_run else "retried"),
            "body": why,
            "details": "",
            "checks": [],
        }
    if target == "in_review":
        result = str((run or {}).get("worker_result") or "").strip()
        body, details = split_text(result or "The worker finished; the review is checking it.")
        return {
            "title": "Work complete, moved to In review",
            "body": body,
            "details": details,
            "checks": [],
        }
    if target == "done":
        verdict = str((run or {}).get("summary_short") or "").strip()
        # Auto mode accepts what only a person or another machine could prove, and says so.
        unverified = str((run or {}).get("unverified") or "").strip()
        return {
            "title": "Verified complete, moved to Done",
            "body": (verdict or "The independent review accepted the work.")
            + (f" {unverified}" if unverified else ""),
            "details": unverified,
            "checks": run_checks(run),
        }
    return {"title": f"Moved to {STATUS_LABELS.get(target, target)}", "body": "", "details": ""}


def note_move(
    db: sqlite3.Connection,
    ticket: dict[str, Any],
    before: str,
    *,
    author: str,
    title: str,
    body: str = "",
    run: dict[str, Any] | None = None,
    dedupe: str | None = None,
    details: str = "",
    checks: list[dict[str, Any]] | None = None,
) -> None:
    """Note a status change of a Rem ticket, unless it only left Backlog or To do."""
    if before == ticket["status"] or (
        before in {"backlog", "todo"} and ticket["status"] in {"backlog", "todo", "in_progress"}
    ):
        return
    add_comment(
        db,
        ticket["id"],
        author=author,
        kind="status",
        title=title,
        body=body,
        details=details,
        checks=checks,
        status_from=before,
        status_to=ticket["status"],
        links=links(run, ticket),
        dedupe=dedupe,
    )


def rem_comment(entry: dict[str, Any]) -> dict[str, Any]:
    """A stored Rem ticket entry as clients see it."""
    author = str(entry.get("author") or "system")
    return {
        "id": entry.get("id") or "",
        "at": entry.get("at") or "",
        "author": author if author in {"user", "rem", "system"} else "system",
        "author_name": {"user": "You", "rem": "Rem"}.get(author, "Raticode"),
        "kind": entry.get("kind") or "comment",
        "title": entry.get("title") or "",
        "body": entry.get("body") or "",
        "details": entry.get("details") or "",
        "from": entry.get("from") or "",
        "to": entry.get("to") or "",
        "checks": [
            {"name": str(c.get("name") or ""), "result": str(c.get("result") or "")}
            for c in entry.get("checks") or []
            if isinstance(c, dict)
        ],
        "task_id": entry.get("task_id") or "",
        "run_id": entry.get("run_id") or "",
        "thread_id": entry.get("thread_id") or "",
    }
