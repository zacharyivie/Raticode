"""Self-work getting a Rem's own blocked tickets and tasks going again.

Self-work's usual unblocking (``review_blocked``) comes first in each pass: it looks at each of
the Rem's blocked tickets once per block and, from the ticket's records, retries an interrupted
review, follows up in the ticket's thread, starts it again, or leaves it blocked with a comment
saying what it needs. Both paths share one follow-up text, one chat card and one record of the
block on the ticket (``record_unblock``).

Right before self-work would start a research run (a "Find work for …" round for an open
objective, or a usual research angle), ``retry_blocked`` asks plain code, with no model call,
whether this Rem has blocked tasks worth another try (``due``). With none, research starts as
before. With some, each gets a follow-up in its existing thread that says what blocked it, from
the run's result and the review's findings, and asks the worker to fix it and land the change
through the usual worktree, review and landing path. Research then gets the threads left.

What's eligible (``why_not`` names why a task isn't):

- the Rem's own develop or maintain task in one of its projects, whose newest run ended blocked
  or with an unknown outcome, and that runs once (a repeating task's next run comes anyway);
- only while that block began within ``RECENT_BLOCK`` (24 hours, ``block_began``): an older
  one is left as it is, and so is a blocked ticket in ``review_blocked``;
- not a task the user stopped, paused or deleted, and not one waiting for the user's answer
  (auto mode answers questions that don't need a person);
- not a block only the user can clear: a provider down, out of allowance or signed out, a
  provider app that isn't installed, an unapproved worktree setup, a question about an account
  or credentials, or the project's check failing the same way after Rem already got it going;
- a ticket's task only while the ticket is still Blocked on it, advances the open objectives,
  waits for no other ticket, and self-work's usual unblocking already looked at this block and
  left it (``review_blocked``), so the two never act on the same block;
- at most ``RETRIES`` tries per task, or per ticket across its tasks, at least
  ``RETRY_AGAIN_AFTER`` after Rem last got it going by any path (``last_try``), and never
  again once it blocked the same way after a try.

The tries use the same free threads, pace and level of effort as every other start, so a
retry never runs past the thread limit, an allowance hold or a project's share. Each one is
recorded in this Rem's ``self_work_state`` (``RECORDS``) and in the running report.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from gofer.core.provider_groups import provider_label
from gofer.ui import rem_auto_mode as auto_mode
from gofer.ui import rem_decisions as decisions
from gofer.ui import rem_project_checks as project_checks
from gofer.ui import rem_sign_ins as sign_in_waits
from gofer.ui import rem_ticket_activity as activity
from gofer.ui import turn_failures
from gofer.ui.rem_home_models import ACTIVE
from gofer.ui.rem_home_store import NEWEST_RUN, encode
from gofer.ui.rem_kanban import (
    add_report,
    get_ticket,
    link_tickets,
    pending_proposal,
    put_ticket,
    ticket_ref,
)
from gofer.utils.instants import stored_instant

if TYPE_CHECKING:
    from gofer.ui.rem_self_work import SelfWork

log = logging.getLogger(__name__)

# Tries per task (or per ticket, across the tasks it had), and the wait between two.
RETRIES = 2
RETRY_AGAIN_AFTER = timedelta(hours=6)
# Self-work gets a block going again only while it is newer than this (``block_began``). An
# older block is left as it is: not retried, followed up, restarted, deleted or cancelled.
RECENT_BLOCK = timedelta(hours=24)
# Only these tasks change a project, so only their work lands.
LANDING_TYPES = frozenset({"develop", "maintain"})
# A newest run in one of these states ended without finishing its task.
STUCK = ("blocked", "outcome_unknown")
# Provider problems no follow-up can fix: the user signs in, waits or tops up.
MANUAL_CAUSES = frozenset({"usage_limit", "provider_down", "signed_out"})
# Where each Rem keeps its tries, in its self_work_state, and how many it keeps.
RECORDS = "blocked_retries"
KEEP = 500
# In auto mode Rem starts a blocked ticket again on its own up to this many times (each in a
# fresh thread after the first follow-up) before it stops, so nothing loops for ever.
AUTO_MODE_UNBLOCKS = 3

# What a skipped task says in the log, by the reason ``why_not`` returns.
SKIPPED = {
    "not_mine": "another Rem's task",
    "task_off": "you stopped, paused or deleted its task",
    "no_landing": "its task type doesn't land changes",
    "repeats": "it repeats on a schedule",
    "outside_projects": "its project isn't one of this Rem's",
    "paused": "you paused it",
    "wrong_project": "it ran in the wrong project",
    "needs_you": "it waits for your answer",
    "manual": "only you can clear its block, such as a sign-in or a provider that is down",
    "board_off": "the board is off",
    "ticket_moved": "its ticket moved on",
    "off_objective": "its ticket doesn't advance an open objective or waits for another",
    "ticket_review": "self-work's usual unblocking hasn't looked at this block yet",
    "too_old": "it was blocked more than 24 hours ago",
    "used_up": "its tries are used up",
    "cooling": "its last try was too recent",
    "same_block": "it blocked the same way after Rem's last try",
}


def blocker(run: dict[str, Any]) -> tuple[str, str, str]:
    """What blocked a run: a headline, the reason and folded details (block_reason).

    A run whose review still had findings after both repairs says so, rather than the
    general "Task failed" a run without failed checks gets.
    """
    headline, reason, details = activity.block_reason(run)
    if run.get("repairs_used_up") == "review" and not activity.failed_checks(run):
        headline = "Review findings left after two repairs"
    return headline, reason, details


def stuck_runs(db: sqlite3.Connection) -> list[dict[str, Any]]:
    """Every task's newest run, where that run ended blocked or with an unknown outcome."""
    rows = db.execute(
        "SELECT r.body FROM runs r WHERE r.state IN (?, ?) AND r.id = "
        f"(SELECT id FROM runs WHERE task = r.task ORDER BY {NEWEST_RUN} LIMIT 1)",
        STUCK,
    )
    return [json.loads(row[0]) for row in rows]


def _reason_text(run: dict[str, Any]) -> str:
    return " ".join(
        str(run.get(key) or "") for key in ("summary_short", "stop_reason", "error_detail")
    )


def fingerprint(run: dict[str, Any]) -> str:
    """Names how a run blocked, so a retry that blocked the same way isn't tried again.

    The headline, the unresolved checks, the provider failure, which repairs ran out and the
    project check's output count; the worker's own wording doesn't, since it changes each time.
    """
    headline = blocker(run)[0]
    body = encode(
        [
            headline,
            sorted(activity.failed_checks(run)),
            turn_failures.failure_cause(_reason_text(run)),
            str(run.get("repairs_used_up") or ""),
            project_checks.failure_signature(run.get("project_check")),
        ]
    )
    return hashlib.sha256(body.encode()).hexdigest()[:16]


def manual_block(run: dict[str, Any]) -> bool:
    """Whether only the user can clear this block, so a follow-up can't help."""
    text = _reason_text(run)
    if turn_failures.failure_cause(text) in MANUAL_CAUSES or turn_failures.CLI_MISSING in text:
        return True
    check = run.get("project_check") or {}
    return isinstance(check, dict) and check.get("setup") == project_checks.UNAPPROVED_SETUP


def record_key(task_id: str, ticket: dict[str, Any] | None) -> str:
    """A ticket's tries count across its tasks; a task without one counts its own."""
    return f"ticket:{ticket['id']}" if ticket else f"task:{task_id}"


def why_not(
    run: dict[str, Any],
    task: dict[str, Any] | None,
    ticket: dict[str, Any] | None,
    record: dict[str, Any] | None,
    clock: datetime,
    *,
    mine: bool,
    usable: set[str],
    auto: bool,
    board: bool,
    startable: set[str],
    signed_out: bool = False,
) -> str:
    """Why a stuck run's task isn't retried now (a ``SKIPPED`` key), or "" when it is due.

    ``signed_out`` says the provider the run used waits for the user's sign-in now.
    """
    if not mine:
        return "not_mine"
    if task is None or task.get("deleted_at") or task.get("state", "enabled") != "enabled":
        return "task_off"
    recipe = run.get("recipe") or task
    if recipe.get("type") not in LANDING_TYPES:
        return "no_landing"
    if (task.get("schedule") or {}).get("kind", "once") != "once":
        return "repeats"
    if recipe.get("project_dir") not in usable:
        return "outside_projects"
    if (run.get("paused") or {}).get("by") == "user":
        return "paused"
    if run.get("wrong_project"):
        return "wrong_project"
    if run.get("needs_user"):
        question = str(run.get("user_question") or run.get("summary_short") or "")
        if isinstance(run.get("decision_request"), dict) or not auto:
            return "needs_you"
        if auto_mode.human_only(question):
            return "manual"
    if signed_out or manual_block(run):
        return "manual"
    if not recent_block(run, ticket, clock):
        return "too_old"
    if ticket is not None:
        if not board:
            return "board_off"
        if (
            ticket["status"] != "blocked"
            or ticket.get("task_id") != run.get("task_id")
            or ticket.get("claim")
            or pending_proposal(ticket)
        ):
            return "ticket_moved"
        if ticket["id"] not in startable:
            return "off_objective"
        looked = ticket.get("unblock") or {}
        if (
            looked.get("episode") != (ticket.get("blocked_at") or "")
            or looked.get("action") != "leave"
        ):
            return "ticket_review"
    if int((record or {}).get("tries") or 0) >= RETRIES:
        return "used_up"
    if record and record.get("blocker") == fingerprint(run):
        return "same_block"
    last = last_try(run, ticket, record)
    if last is not None and clock - last < RETRY_AGAIN_AFTER:
        return "cooling"
    return ""


def block_began(run: dict[str, Any] | None, ticket: dict[str, Any] | None) -> datetime | None:
    """When the current block began, or None when no record says.

    A run that ended blocked or with an unknown outcome blocked when it finished; a retry or
    follow-up clears that time and the run sets it again if it blocks again, so a block that
    came back after a try is a new one (its tries still count, ``why_not``). Without a stuck
    run, the ticket's ``blocked_at`` says when the block began. Never the creation time.
    """
    if run is not None and run.get("state") in STUCK:
        finished = stored_instant(run.get("finished_at"))
        if finished is not None:
            return finished
    return stored_instant((ticket or {}).get("blocked_at"))


def recent_block(
    run: dict[str, Any] | None, ticket: dict[str, Any] | None, clock: datetime
) -> bool:
    """Whether the current block began within ``RECENT_BLOCK``; one with no time is old."""
    began = block_began(run, ticket)
    return began is not None and clock - began < RECENT_BLOCK


def last_try(
    run: dict[str, Any], ticket: dict[str, Any] | None, record: dict[str, Any] | None
) -> datetime | None:
    """When Rem last got this task going on its own, by any path, or None if it never did.

    A retry here, a follow-up the usual unblocking sent (the run's ``resumed`` by Rem), or a
    fresh start it gave the ticket (its run started after ``auto_unblocks`` counted one) all
    count, so a block that came straight back waits out the cooldown.
    """
    times = [stored_instant((record or {}).get("at"))]
    resumed = run.get("resumed") or {}
    if resumed.get("by") == "rem":
        times.append(stored_instant(resumed.get("at")))
    if ticket is not None and int(ticket.get("auto_unblocks") or 0) > 0:
        times.append(stored_instant(run.get("created_at")))
    found = [t for t in times if t is not None]
    return max(found) if found else None


def _ticket_of(db: sqlite3.Connection, run: dict[str, Any]) -> dict[str, Any] | None:
    """The board ticket a run worked on, read now, or None for a task without one."""
    started = run.get("self_work") or {}
    identity = started.get("ticket_id") or next(
        (
            ref.get("ticket_id")
            for ref in run.get("tickets") or []
            if ref.get("role") == "worked" and ref.get("ticket_id")
        ),
        None,
    )
    if not identity:
        return None
    try:
        return get_ticket(db, str(identity))
    except ValueError:
        # Removed from the board: nothing holds the task back but the board is gone.
        return None


def due(
    work: SelfWork,
    startable: list[dict[str, Any]],
    usable: set[str],
    *,
    board: bool,
) -> list[tuple[dict[str, Any], dict[str, Any] | None, str]]:
    """This Rem's blocked tasks due a retry now, oldest block first: (run, ticket, key).

    Plain code over the records: no model call, so a Rem with nothing due spends nothing.
    """
    clock = work.clock()
    allowed = {t["id"] for t in startable}
    auto = work._auto_mode()
    found: list[tuple[dict[str, Any], dict[str, Any] | None, str]] = []
    skipped: dict[str, int] = {}
    with work.store.read() as db:
        records = work.store.setting(db, "self_work_state").get(RECORDS) or {}
        for run in stuck_runs(db):
            if not work._mine(run):
                # Another Rem's: not even counted as skipped.
                continue
            task = work._task(db, run.get("task_id"))
            ticket = _ticket_of(db, run)
            if ticket is not None and not work._mine(ticket):
                continue
            key = record_key(str(run.get("task_id")), ticket)
            reason = why_not(
                run,
                task,
                ticket,
                records.get(key),
                clock,
                mine=True,
                usable=usable,
                auto=auto,
                board=board,
                startable=allowed,
                signed_out=work.home.sign_ins.held(sign_in_waits.failed_provider(run)),
            )
            if not reason and ticket is not None and same_check_failure(ticket, run):
                reason = "manual"
            if reason:
                skipped[reason] = skipped.get(reason, 0) + 1
                continue
            found.append((run, ticket, key))
    if skipped:
        log.debug(
            "Rem self-work left blocked tasks alone: %s",
            ", ".join(f"{n} because {SKIPPED[k]}" for k, n in sorted(skipped.items())),
        )
    found.sort(key=lambda item: str(item[0].get("finished_at") or item[0].get("created_at")))
    return found


def follow_up(run: dict[str, Any], tries: int, *, auto: bool) -> str:
    """The follow-up a retry sends to the task's thread: the blocker and what to do."""
    headline, reason, details = blocker(run)
    findings = str(run.get("review_feedback") or "").strip()
    asked = ""
    if run.get("needs_user") and auto:
        asked = (
            "You stopped to ask the user something. Auto mode is on, so they won't answer: "
            "take the path you'd recommend, say which in your answer, and go on.\n"
        )
    return _follow_up_body(
        f"Rem is retrying this blocked task while the user is away (try {tries} of "
        f"{RETRIES}). It was blocked: {headline}. {reason}",
        run,
        (f"The review's findings:\n{activity.clip(findings, 6000)}\n" if findings else "")
        + (f"Details:\n{activity.clip(details, 3000)}\n" if details and not findings else "")
        + asked,
        todo="fix what blocked it, and finish the task through the usual path: commit in this "
        "task's worktree, pass the project's check and the review, so the change lands on the "
        "project's landing branch.",
        needs="the user or something outside this computer, such as an account's credentials",
    )


def unblock_follow_up(ticket: dict[str, Any], run: dict[str, Any]) -> str:
    """The follow-up the usual unblocking sends to a blocked ticket's thread."""
    reason = ticket.get("block_reason") or "It stopped before finishing."
    return _follow_up_body(
        "Rem is picking this blocked ticket back up while the user is away. It was "
        f"blocked because: {reason}",
        run,
        todo="then finish the task if you can.",
        needs="the user or something outside this computer",
    )


def _follow_up_body(
    opening: str, run: dict[str, Any], extra: str = "", *, todo: str, needs: str
) -> str:
    """A follow-up to a blocked task's thread: why it blocked, its unresolved checks, then
    what to do, and the unattended rules."""
    from gofer.ui.rem_self_work import UNATTENDED  # rem_self_work imports this module

    failed = activity.failed_checks(run)
    return (
        f"{opening}\n"
        + (f"Unresolved checks: {'; '.join(failed)}\n" if failed else "")
        + extra
        + f"Check what this thread already finished, {todo} If it needs {needs}, stop and say "
        "exactly what is needed." + UNATTENDED
    )


def _instruct(work: SelfWork, run: dict[str, Any], request_id: str, body: str, kind: str) -> Any:
    """Send a follow-up to a run's thread; returns the run it started."""
    return work.home.instruct(
        run["thread_id"],
        {"request_id": request_id, "body": body[:20000]},
        notify=False,
        context={"source_message_id": "", "self_work": kind},
    )["run"]


def retry_blocked(
    work: SelfWork,
    free: int,
    config: dict[str, Any],
    startable: list[dict[str, Any]],
    usable: set[str],
    *,
    board: bool,
) -> int:
    """Follow up on this Rem's blocked tasks due a retry, in up to ``free`` threads.

    Called just before self-work starts research; returns how many threads it used. Each
    task's project must have room in its level of effort (``_may_start``).
    """
    if free <= 0:
        return 0
    candidates = due(work, startable, usable, board=board)
    if not candidates:
        return 0
    auto = work._auto_mode()
    started = 0
    retried: list[str] = []
    for run, ticket, key in candidates:
        if started >= free:
            break
        project = (run.get("recipe") or {}).get("project_dir")
        if not work._may_start(project):
            continue
        name = _name(run, ticket)
        if _send(work, run, ticket, key, auto=auto):
            work._took(project)
            started += 1
            retried.append(f"{name} ({blocker(run)[0]})")
    if retried:
        with work.store.connect() as db:
            add_report(
                db,
                "note",
                text=(
                    f"Before starting research, retried {len(retried)} blocked "
                    f"{'task' if len(retried) == 1 else 'tasks'} in their own threads: "
                    + "; ".join(retried[:8])
                    + (f"; and {len(retried) - 8} more" if len(retried) > 8 else "")
                    + "."
                ),
            )
    return started


def _name(run: dict[str, Any], ticket: dict[str, Any] | None) -> str:
    if ticket is not None:
        return f"REM-{ticket['number']}"
    return f"“{str((run.get('recipe') or {}).get('title') or 'Untitled task')[:80]}”"


def _send(
    work: SelfWork,
    run: dict[str, Any],
    ticket: dict[str, Any] | None,
    key: str,
    *,
    auto: bool,
) -> bool:
    """Send one retry's follow-up and record it; False when the follow-up couldn't start."""
    with work.store.read() as db:
        records = work.store.setting(db, "self_work_state").get(RECORDS) or {}
    tries = int((records.get(key) or {}).get("tries") or 0) + 1
    headline, reason, _ = blocker(run)
    note = activity.clip(
        f"Retry {tries} of {RETRIES} before research: Rem followed up in its thread about "
        f"what blocked it. {headline}: {reason}",
        700,
    )
    if ticket is not None:
        # Saved first, so the ticket's move to In progress says why. The failed check's
        # fingerprint stays, so a later block can still tell the check failed the same way.
        record_unblock(work, ticket["id"], None, "retry", note, run, check=None, say=False)
    try:
        followed = _instruct(
            work,
            run,
            f"retry-{key}-{run['id']}-{run.get('epoch', 0)}",
            follow_up(run, tries, auto=auto),
            "retry",
        )
    except (ValueError, KeyError) as exc:
        log.info("Rem self-work couldn't retry blocked task %s: %s", run.get("task_id"), exc)
        _couldnt_start(work, run, ticket, key, tries, str(exc))
        return False
    with work.store.connect() as db:
        _remember(work, db, key, tries, run, headline=headline)
        add_report(
            db,
            "work_done",
            ticket_id=ticket["id"] if ticket else "",
            title=(ticket or {}).get("title") or (run.get("recipe") or {}).get("title") or "",
            state="unblocked",
            summary=note,
            thread_id=run.get("thread_id") or "",
            retry=tries,
        )
        _tell(
            work,
            db,
            followed,
            ticket,
            f"Retried {_card_name(followed, ticket)} while you were away (try {tries} of "
            f"{RETRIES}). It was blocked with “{headline}”, so Rem followed up in its thread to "
            "fix that and land the change.",
            "retried",
        )
    return True


def _remember(
    work: SelfWork,
    db: sqlite3.Connection,
    key: str,
    tries: int,
    run: dict[str, Any],
    **fields: Any,
) -> None:
    """Record a try in this Rem's self_work_state, keeping the newest ``KEEP``."""
    state = work.store.setting(db, "self_work_state")
    kept: dict[str, Any] = dict(state.get(RECORDS) or {})
    kept[key] = {
        "tries": tries,
        "at": work.clock().isoformat(),
        "blocker": fingerprint(run),
        "task_id": run.get("task_id"),
        **fields,
    }
    # Stored with sorted keys, so the newest are found by when they were tried.
    newest = sorted(kept.items(), key=lambda item: str(item[1].get("at") or ""))
    state[RECORDS] = dict(newest[-KEEP:])
    work.store.set_setting(db, "self_work_state", state)


def _couldnt_start(
    work: SelfWork,
    run: dict[str, Any],
    ticket: dict[str, Any] | None,
    key: str,
    tries: int,
    error: str,
) -> None:
    """A retry whose follow-up couldn't start: say so, and wait out the cooldown.

    It counts as a try, so it isn't attempted again on every research start. A ticket gets
    the usual "Still blocked" record in place of the retry note saved before the follow-up,
    as the usual unblocking writes when its own attempt can't start, so the note never claims
    a follow-up that didn't happen and the block stays one this path can look at again.
    """
    with work.store.connect() as db:
        # No blocker: the task never ran again, so it can't have blocked the same way.
        _remember(work, db, key, tries, run, blocker="", failed=activity.clip(error, 300))
    if ticket is None:
        return
    record_unblock(
        work,
        ticket["id"],
        ticket.get("blocked_at") or "",
        "leave",
        "Rem tried to follow up on this in its thread before research, but the follow-up "
        f"couldn't start: {activity.clip(error, 300)} It needs you to look at it.",
        run,
        check=None,
    )


def _card_name(run: dict[str, Any], ticket: dict[str, Any] | None) -> str:
    """A task's name in Rem's chat: its ticket's key with the project, or its title."""
    from gofer.ui.rem_self_work import ticket_with_project  # rem_self_work imports this module

    if ticket is not None:
        return ticket_with_project(f"REM-{ticket['number']}", ticket)
    return _name(run, None)


def _tell(
    work: SelfWork,
    db: sqlite3.Connection,
    run: dict[str, Any],
    ticket: dict[str, Any] | None,
    text: str,
    kind: str,
) -> None:
    """Show a blocked task Rem got going again in its chat, with the task's card.

    ``kind`` names the message once per run start (``resumed`` or ``retried``).
    """
    identity = f"{kind}-{run['id']}-{run['epoch']}"
    if ticket is not None:
        run = link_tickets(db, work.store, run["id"], [ticket_ref(ticket, "worked")]) or run
    extra: dict[str, Any] = {"self_work": {"kind": "ticket"}}
    if work.batch:
        extra["self_work"]["batch"] = work.batch
    work.store.message(
        db,
        text,
        identity=identity,
        work={**work.store.work(run), "self_work": "ticket"},
        **extra,
    )


# Blocked tickets: self-work's usual unblocking ------------------------------------------


def review_blocked(
    work: SelfWork, blocked: list[dict[str, Any]], slots: int, config: dict[str, Any]
) -> int:
    """Look at each of Rem's blocked tickets once per block; returns threads started.

    From the ticket's records, Rem either gets it going through the usual task paths
    (retrying an interrupted review, following up in its thread, or starting it again
    when nothing is left to resume) or leaves it blocked with a comment saying what it
    needs. Each block is looked at once, and Rem gets a ticket going by itself at most
    ``AUTO_UNBLOCKS`` times until the user moves it, so nothing retries in a loop. A block
    that began more than ``RECENT_BLOCK`` ago is left as it is, with nothing written.

    A block that is only its provider's sign-in running out is looked at again while
    its free restart for that lapse is unused, even after Rem left it: one left before
    Rem waited for sign-ins, or after its tries ran out on the sign-in, waits for the
    sign-in and restarts once like a new one.
    """
    from gofer.ui.rem_self_work import work_order  # rem_self_work imports this module

    started = 0
    for ticket in sorted(blocked, key=work_order):
        episode = ticket.get("blocked_at") or ""
        if pending_proposal(ticket):
            continue
        looked = (ticket.get("unblock") or {}).get("episode") == episode
        reason = str(ticket.get("block_reason") or "")
        if looked and turn_failures.failure_cause(reason) != "signed_out":
            continue
        with work.store.read() as db:
            run = work._latest_run(db, ticket["task_id"]) if ticket.get("task_id") else None
            task = work._task(db, ticket.get("task_id"))
        if not recent_block(run, ticket, work.clock()):
            # Blocked more than a day ago: left as it is, with nothing written.
            continue
        if looked and not sign_in_lapse(work, ticket, run):
            continue
        action, note = unblock_plan(work, ticket, run, task, config)
        if looked and action not in {"wait", "restart"}:
            # Something else still keeps it blocked, such as a stopped or deleted task:
            # it was already left with that said, so nothing is written again.
            continue
        if action == "wait":
            # Its run is still going, or its provider's sign-in ran out; the ticket
            # moves when the run does, or once the sign-in works.
            if note:
                _note_sign_in_wait(work, ticket, note, run)
            continue
        if action != "leave" and started >= slots:
            break
        # Its project holds its share of the threads: looked at again when one frees.
        if action != "leave" and not work._may_start(ticket.get("project_dir")):
            continue
        failure = check_failure(ticket, run)
        done = action != "leave" and _unblock(work, ticket, run, action, note, config)
        if done:
            work._took(ticket.get("project_dir"))
        if action != "leave" and not done:
            action, note = (
                "leave",
                (
                    "Rem tried to get this going again, but it couldn't start. "
                    "It needs you to look at it."
                ),
            )
        started += int(done)
        record_unblock(work, ticket["id"], episode, action, note, run, check=failure)
    return started


def check_failure(ticket: dict[str, Any], run: dict[str, Any] | None) -> str:
    """The fingerprint of the failed project check that blocked this ticket, or ""."""
    if run is None or not str(ticket.get("block_reason") or "").startswith(project_checks.GAVE_UP):
        return ""
    return project_checks.failure_signature(run.get("project_check"))


def same_check_failure(ticket: dict[str, Any], run: dict[str, Any] | None) -> str:
    """Why starting a ticket again can't help, when its check failed the same way twice.

    The fingerprint Rem saved when it last got the ticket going matches this block's:
    the follow-up or fresh start changed the work, but not what the check printed. So
    another attempt, thread or worktree would only fail the same way again.
    """
    failure = check_failure(ticket, run)
    if not failure or (ticket.get("unblock") or {}).get("check") != failure:
        return ""
    check = (run or {}).get("project_check") or {}
    unapproved = check.get("setup") == project_checks.UNAPPROVED_SETUP
    return (
        "The project's check failed the same way again after Rem got this going, so "
        "starting it over wouldn't help: the failure doesn't change with the work. "
        + (
            "The project's worktree setup isn't approved yet, so the check ran without "
            "the packages it links. Approve the setup in Raticode, then move this ticket "
            "to To do. "
            if unapproved
            else "It needs a fix outside this ticket, such as a package the check's "
            "fresh worktree doesn't have or a failure already on the landing branch. "
            "Move it to To do once that's fixed. "
        )
        + str(ticket.get("block_reason") or "")
    )


def unblock_plan(
    work: SelfWork,
    ticket: dict[str, Any],
    run: dict[str, Any] | None,
    task: dict[str, Any] | None,
    config: dict[str, Any],
) -> tuple[str, str]:
    """What Rem can do about one blocked ticket, from its records, and what to say."""
    auto = work._auto_mode()
    limit = AUTO_MODE_UNBLOCKS if auto else activity.AUTO_UNBLOCKS
    tried = int(ticket.get("auto_unblocks") or 0) >= limit
    if run is not None and run["state"] in ACTIVE:
        return "wait", ""
    moved = ticket.get("rerooted") or {}
    if moved.get("to") == ticket.get("project_dir") and moved.get("pending"):
        # Its last run was rooted in the wrong project. Start it fresh in the new one;
        # the old thread can't write there, so nothing goes back to it.
        return "restart", (
            f"Rem started it again in a new thread rooted in {moved['to']}, where its code is."
        )
    if (
        run is not None
        and run.get("needs_user")
        and auto
        and not tried
        and not auto_mode.human_only(str(run.get("user_question") or ""))
    ):
        # Auto mode: a request to review, confirm or run something isn't the user's job.
        return "restart", (
            "Auto mode is on, so Rem doesn't wait for your review or confirmation. "
            "It started the ticket again and records anything it can't verify here."
        )
    if run is not None and run.get("needs_user"):
        if isinstance(run.get("decision_request"), dict):
            # The question with Rem's recommendation; Use this or Change on its card
            # sends the answer back to this ticket's thread (rem_decisions).
            return "leave", activity.split_text(decisions.waiting_text(run["decision_request"]))[0]
        question = str(run.get("user_question") or run.get("summary_short") or "")
        return "leave", activity.split_text(
            "It needs your answer before it can go on: " + question
        )[0]
    if run is not None and run["state"] == "cancelled":
        return "leave", (
            "You stopped this task, so Rem won't restart it on its own. Move it to To do, "
            "or reply in its thread, to run it again."
        )
    if task is not None and task.get("deleted_at"):
        return "leave", "Its task was deleted. Move the ticket to To do to start it fresh."
    signed_out = sign_in_plan(work, ticket, run, limit)
    if signed_out is not None:
        return signed_out
    same = same_check_failure(ticket, run)
    if same:
        return "leave", same
    findings = findings_left(run)
    if findings:
        return "leave", findings
    if tried and auto:
        return "leave", (
            f"Rem started this again {limit} times on its own and it blocked each time: "
            + (ticket.get("block_reason") or "no reason was recorded")
            + " Rem stops here so it doesn't loop. Move it to To do to try again."
        )
    if tried:
        return "leave", (
            "Rem already got this going again once on its own and it blocked again: "
            + (ticket.get("block_reason") or "no reason was recorded")
            + " It needs you to look at it, or to move it to To do to try again."
        )
    if run is None and ticket.get("task_id"):
        return "leave", (
            "The record of its last run was removed, so Rem can't tell what it finished. "
            "Move it to To do to start it again."
        )
    if run is None:
        try:
            work.home.authorize(config, work._recipe(ticket).model_dump())
        except ValueError as exc:
            return "leave", f"It still can't start: {exc}"
        return "restart", "Rem started it again: what kept it from starting no longer applies."
    if work.store.interrupted_review(run):
        return "retry_review", "Rem retried the interrupted review of the saved work."
    if auto and int(ticket.get("auto_unblocks") or 0) >= 1:
        # The follow-up in the same thread didn't get it through; a fresh thread does
        # better than sending the same findings back again.
        return "restart", "Rem started it again in a new thread with a fresh start."
    if run["state"] == "outcome_unknown":
        return "follow_up", (
            "Rem followed up in its thread to check what the timed-out run finished."
        )
    failed = activity.failed_checks(run)
    return "follow_up", (
        "Rem followed up in its thread about the unresolved checks: " + "; ".join(failed[:4])
        if failed
        else "Rem followed up in its thread to work around what stopped it."
    )


def findings_left(run: dict[str, Any] | None) -> str:
    """Why a run the reviewer blocked after its two repairs stays blocked, or "".

    The review finished and its findings are the result, so this isn't an interrupted
    review: checking the same work again, or starting over with two fresh repairs, would
    only loop. Rem leaves it blocked, even in auto mode, and lists what the review found.
    """
    if run is None or run.get("repairs_used_up") != "review":
        return ""
    findings = str(run.get("review_feedback") or "").strip()
    failed = activity.failed_checks(run)
    return (
        "The review still found problems after the worker's two repairs, so Rem left this "
        "blocked instead of checking the same work again. Fix what it found, or move the "
        "ticket to To do to start it over."
        + (f"\n\nUnresolved checks: {'; '.join(failed)}" if failed else "")
        + (
            "\n\n" + activity.clip(findings, activity.DETAIL_CHARS)
            if findings
            else "\n\nThe review recorded no findings."
        )
    )


def sign_in_lapse(work: SelfWork, ticket: dict[str, Any], run: dict[str, Any] | None) -> str:
    """The sign-in lapse a ticket blocked only for may still restart it for free, or "".

    Its last run stopped because its provider's sign-in ran out or was refused. Rem
    restarts it once per lapse without counting toward its tries: the provider's mark
    names the lapse, or the block itself once a call that answered cleared the mark. A
    ticket that blocks on the sign-in again in the same lapse counts as usual, so a
    sign-in check and a provider that disagree can't restart it forever.
    """
    reason = str(ticket.get("block_reason") or "")
    if run is None or turn_failures.failure_cause(reason) != "signed_out":
        return ""
    provider = sign_in_waits.failed_provider(run)
    lapse = work.home.sign_ins.lapse(provider) or str(ticket.get("blocked_at") or "")
    return "" if ticket.get("sign_in_restart") == lapse else lapse


def sign_in_plan(
    work: SelfWork, ticket: dict[str, Any], run: dict[str, Any] | None, limit: int
) -> tuple[str, str] | None:
    """Wait, or restart once, for a ticket blocked only by its provider's sign-in."""
    if run is None or not sign_in_lapse(work, ticket, run):
        return None
    provider = sign_in_waits.failed_provider(run)
    name = provider_label(provider)
    if work.home.sign_ins.held(provider):
        return "wait", (
            f"{sign_in_waits.wait_label(provider)}. Its last run stopped because "
            f"{name}'s sign-in ran out, so Rem starts it again once the sign-in works, "
            "if that's within 24 hours of the block. "
            f"Waiting doesn't count toward Rem's {limit} tries."
        )
    return "restart", (
        f"Rem waited for the {name} sign-in to work again, then started this in a new "
        f"thread. The wait for the sign-in didn't count toward Rem's {limit} tries."
    )


def _note_sign_in_wait(
    work: SelfWork, ticket: dict[str, Any], note: str, run: dict[str, Any] | None
) -> None:
    """Say once per block, on the ticket's timeline, that it waits for the sign-in."""
    with work.store.connect() as db:
        activity.add_comment(
            db,
            ticket["id"],
            author="rem",
            kind="comment",
            title="Waiting for the sign-in",
            body=note,
            links=activity.links(run, ticket),
            dedupe=f"sign-in-wait:{ticket.get('blocked_at') or ''}",
        )


def _unblock(
    work: SelfWork,
    ticket: dict[str, Any],
    run: dict[str, Any] | None,
    action: str,
    note: str,
    config: dict[str, Any],
) -> bool:
    """Carry out one unblocking step through the task's usual path."""
    # Recorded first, so the ticket's move to In progress can say why.
    record_unblock(
        work,
        ticket["id"],
        ticket.get("blocked_at") or "",
        action,
        note,
        run,
        count=True,
        check=check_failure(ticket, run),
        sign_in=sign_in_lapse(work, ticket, run) if action == "restart" else "",
    )
    try:
        if action == "restart":
            return work._begin_ticket(ticket["id"], config, unblocking=True)
        assert run is not None
        request_id = f"unblock-{ticket['id']}-{run['epoch']}"
        if action == "retry_review":
            resumed = work.home.retry_review(run["id"], {"request_id": request_id})["run"]
            how = "by checking its work again"
        else:
            resumed = _instruct(work, run, request_id, unblock_follow_up(ticket, run), "unblock")
            how = "with a follow-up in its thread"
        with work.store.connect() as db:
            _tell(
                work,
                db,
                resumed,
                ticket,
                f"Picked {_card_name(resumed, ticket)} back up while you were away, {how}.",
                "resumed",
            )
        return True
    except (ValueError, KeyError) as exc:
        log.info("Rem self-work couldn't unblock %s: %s", ticket["id"], exc)
        return False


def record_unblock(
    work: SelfWork,
    ticket_id: str,
    episode: str | None,
    action: str,
    note: str,
    run: dict[str, Any] | None,
    *,
    count: bool = False,
    check: str | None = "",
    sign_in: str = "",
    say: bool = True,
) -> None:
    """Remember that this block was looked at, and say what came of it.

    ``episode`` None means the block the ticket is in now. ``check`` is the fingerprint of
    the failed project check that blocked it, so the next block can tell whether getting it
    going changed anything; None keeps the one already saved. ``sign_in`` names the sign-in
    lapse a restart was free for: it is saved in place of a counted try (``count``). A
    counted try, or a record saved with ``say`` off, says nothing: the path that gets the
    ticket going says what came of it.
    """
    with work.store.connect() as db:
        ticket = get_ticket(db, ticket_id)
        previous = ticket.get("unblock") or {}
        if episode is None:
            episode = ticket.get("blocked_at") or ""
        if check is None:
            check = str(previous.get("check") or "")
        ticket["unblock"] = {
            "episode": episode,
            "action": action,
            "note": note,
            "at": work.clock().isoformat(),
        }
        if check:
            ticket["unblock"]["check"] = check
        if count:
            if sign_in:
                ticket["sign_in_restart"] = sign_in
            else:
                ticket["auto_unblocks"] = int(ticket.get("auto_unblocks") or 0) + 1
        put_ticket(db, ticket)
        if count or not say:
            return
        if action != "leave" or (
            previous.get("episode") == episode and previous.get("action") == "leave"
        ):
            if action != "leave":
                add_report(
                    db,
                    "work_done",
                    ticket_id=ticket_id,
                    title=ticket["title"],
                    state="unblocked",
                    summary=note[:700],
                    thread_id=ticket.get("thread_id") or "",
                )
            return
        activity.add_comment(
            db,
            ticket_id,
            author="rem",
            kind="comment",
            title="Still blocked",
            body=note,
            links=activity.links(run, ticket),
            dedupe=f"still-blocked:{episode}",
        )
        add_report(
            db,
            "work_done",
            ticket_id=ticket_id,
            title=ticket["title"],
            state="still_blocked",
            summary=note[:700],
            thread_id=ticket.get("thread_id") or "",
        )
