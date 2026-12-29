"""Transactional task, conversation, thread, and execution authority for Rem home."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import time
import weakref
from collections.abc import Callable, Iterator
from collections.abc import Set as AbstractSet
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, cast
from uuid import uuid4

from gofer.core.sqlite_busy import (
    BUSY_TIMEOUT,
    LOCK_WAIT,
    SLOW_WRITE,
    HeldWrite,
    begin,
    begin_read,
    watch_long_write,
)
from gofer.core.sqlite_busy import database_busy as database_busy
from gofer.ui import (
    rem_chat_replies,
    rem_computer_goals,
    rem_reply_slots,
    rem_running_task,
    rem_thread_polls,
    rems,
)
from gofer.ui import rem_task_after as after_tasks
from gofer.ui.rem_commit_records import SCHEMA as COMMIT_RECORDS_SCHEMA
from gofer.ui.rem_home_models import (
    ACTIVE,
    BLOCKS_NEW_RUN,
    CURRENT_RUN,
    NEEDS_ATTENTION,
    Recipe,
    RemConflict,
    Schedule,
    legacy_cron_day_names,
    now,
    saved_schedule,
    worker_config,
)
from gofer.ui.rem_projects import repository_folder
from gofer.ui.rem_recall_store import apply_schema as apply_recall_schema
from gofer.ui.rem_self_work_windows import SCHEDULE_KEY as WINDOW_SCHEDULE_KEY
from gofer.ui.rem_ticket_activity import SCHEMA as TICKET_TIMELINE_SCHEMA
from gofer.ui.rem_ticket_evidence import RUN_TICKET_ID as RUN_TICKET_ID
from gofer.ui.rem_ticket_evidence import SCHEMA as TICKET_EVIDENCE_SCHEMA
from gofer.ui.rem_ticket_evidence import collect_replies
from gofer.ui.rem_verified_work import RUN_FACTS_SCHEMA
from gofer.utils.instants import stored_instant

logger = logging.getLogger(__name__)


def _change_triggers() -> str:
    """Count writes so polls can reuse task lists and conversation summaries.

    ``tasks`` counts writes to tasks and runs, and to the self-work window schedule that
    "after self-work ends" waits read. ``tickets`` counts writes to Rem's board tickets.
    ``messages`` counts chat inserts, edits and deletions, even edits that keep the same seq.
    SQLite runs these inside the writer's own transaction, so no write path can miss one,
    and a reader sees the count that matches the rows in its snapshot.
    """
    sql = [
        "CREATE TABLE IF NOT EXISTS changes(name TEXT PRIMARY KEY, counter INTEGER NOT NULL);",
        "INSERT OR IGNORE INTO changes VALUES('tasks', 0), ('tickets', 0), ('messages', 0);",
    ]
    for table, name in (
        ("tasks", "tasks"),
        ("runs", "tasks"),
        ("kanban_tickets", "tickets"),
        ("messages", "messages"),
    ):
        for operation in ("INSERT", "UPDATE", "DELETE"):
            sql.append(
                f"CREATE TRIGGER IF NOT EXISTS {table}_{operation.lower()}_counted "
                f"AFTER {operation} ON {table} BEGIN "
                f"UPDATE changes SET counter=counter+1 WHERE name='{name}'; END;"
            )
    for operation, row in (("INSERT", "NEW"), ("UPDATE", "NEW"), ("DELETE", "OLD")):
        sql.append(
            f"CREATE TRIGGER IF NOT EXISTS window_schedule_{operation.lower()}_counted "
            f"AFTER {operation} ON settings WHEN {row}.key='{WINDOW_SCHEDULE_KEY}' BEGIN "
            "UPDATE changes SET counter=counter+1 WHERE name='tasks'; END;"
        )
        # Each added Rem's own schedule (self_work_schedule@<id>, rems.scoped). A trigger of
        # its own, so data folders made before Rems kept their own schedules get it too.
        sql.append(
            f"CREATE TRIGGER IF NOT EXISTS rem_window_schedule_{operation.lower()}_counted "
            f"AFTER {operation} ON settings "
            f"WHEN substr({row}.key, 1, {len(WINDOW_SCHEDULE_KEY) + 1})='{WINDOW_SCHEDULE_KEY}@' "
            "BEGIN UPDATE changes SET counter=counter+1 WHERE name='tasks'; END;"
        )
    return "\n".join(sql)


def encode(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def with_author(message: dict[str, Any]) -> dict[str, Any]:
    """Name who wrote a user-role thread message: ``sender`` is "rem" or "user".

    Rem's prompts to a worker have always been saved with ``sender: "rem"``.
    Every other user-role message in a work thread was typed by the human, but
    older ones were saved without a sender, which left readers to infer it.
    """
    if message.get("role") != "user" or message.get("sender") in {"rem", "user"}:
        return message
    return {**message, "sender": "user"}


# ``paused`` is neither running nor finished: the run keeps its thread, provider session and
# worktree and holds no worker until someone resumes it (see ``request_pause``).
PAUSED = "paused"
RUN_STATES = ACTIVE | {"succeeded", "blocked", "cancelled", "failed", "outcome_unknown", PAUSED}
# Finished runs that didn't pass, whose provider app may have changed since the last that did.
FAILED_RUN_STATES = frozenset({"failed", "blocked", "outcome_unknown"})
# What a paused run's worker is told when it picks up again in the same thread.
RESUME_TEXT = (
    "This task was paused and is resuming now in this same thread. The pause stopped your "
    "last turn partway through, so first check what you already did (files, commits, commands "
    "and saved reports) and don't repeat finished actions. Then continue the original task."
)
# Newest run first. Saving a run replaces its row, which gives it a new rowid,
# so rowid order tracks the last update rather than when the run started.
# The run_task_newest index is built on RUN_CREATED_AT. A body that isn't JSON sorts
# as NULL instead of failing the index's writes (as RUN_TICKET_ID does).
RUN_CREATED_AT = "CASE WHEN json_valid(body) THEN json_extract(body, '$.created_at') END"
NEWEST_RUN = RUN_CREATED_AT + " DESC, rowid DESC"
# True for a task whose Switch over was undone while its workflow's trigger is still on
# (rem_task_workflow.settle_switches). The task_switch_undone index holds only those tasks,
# almost always none, and the planner uses it only for this same expression.
SWITCH_UNDONE = (
    "CASE WHEN json_valid(body) THEN json_extract(body, '$.workflow_switch.trigger_off') END = 0"
)
# Run fields only workers, reviewers and Rem's own turns read. Task lists that the
# desktop and phone poll leave them out: traces alone run to hundreds of kilobytes
# per run. SQLite drops them before Python has to parse them.
RUN_INTERNALS = (
    "worker_traces",
    "review_traces",
    "config",
    "recipe",
    "worker_result",
    "review_verdict",
    "previous_success",
    "landing_evidence",
)
SUMMARY_RUN = "json_remove(body, " + ", ".join(f"'$.{key}'" for key in RUN_INTERNALS) + ")"
# Run fields saved in ``run_internals`` beside the run's row, not in its body. They are
# most of a run's size, and every scan of ``runs`` (task lists, recall, self-work's counts)
# had SQLite parse them. ``get`` and ``with_internals`` put them back. A run saved before
# they moved keeps them in its body until ``slim_runs`` moves them.
RUN_SIDE_FIELDS = ("config", "worker_traces", "review_traces")
# Config first: a column is read only as far as the row's data it needs.
RUN_INTERNALS_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS run_internals(id TEXT PRIMARY KEY, config TEXT, "
    "worker_traces TEXT, review_traces TEXT);"
)
# Where ``slim_runs`` has got to: the last rowid it looked at, or done.
SLIM_RUNS_SETTING = "run_internals_moved"
# Runs moved per write. Old bodies average hundreds of kilobytes, so a batch stays a
# short write that other writers barely wait for.
SLIM_BATCH = 20
# The desktop window's list of every thread it has, in a settings row of its own. It was a
# field of ``config`` under the same name until Dec 2026, so every run saved a copy: with
# 3,100 threads that was 828 of a config's 830 KB, which the loop decoded for each run
# under way four times a second.
WORKSPACE_SNAPSHOT = "workspace_snapshot"
# Where ``drop_run_snapshots`` has got to: the oldest ``run_internals`` rowid it looked at,
# or done.
RUN_SNAPSHOTS_SETTING = "run_snapshots_dropped"
# Runs per write. Each row is written again with its traces and SQLite overwrites the
# freed pages, about 2 MB a run, so a larger batch kept other writers waiting for seconds.
SNAPSHOT_BATCH = 4


def with_internals(
    db: sqlite3.Connection, run: dict[str, Any], fields: tuple[str, ...] = RUN_SIDE_FIELDS
) -> dict[str, Any]:
    """``run`` with its ``fields`` from ``run_internals`` put back, as it was saved.

    A field its body still holds wins: only a writer from before the move puts one there,
    and that write is newer than anything in ``run_internals``.
    """
    wanted = [key for key in RUN_SIDE_FIELDS if key in fields and key not in run]
    if not wanted:
        return run
    row = db.execute(
        f"SELECT {', '.join(wanted)} FROM run_internals WHERE id=?", (run["id"],)
    ).fetchone()
    found = {key: json.loads(value) for key, value in zip(wanted, row or ()) if value is not None}
    # Bodies are saved with sorted keys; the merged run keeps that order.
    return dict(sorted({**run, **found}.items())) if found else run


def run_field_sql(path: str, runs: str = "runs") -> str:
    """SQL for the value at JSON ``path`` of a run, such as ``$.config.brain``.

    A path into a ``RUN_SIDE_FIELDS`` field reads the run's body while it still holds the
    field, else ``run_internals``. ``runs`` names the runs table or its alias.
    """
    key, _, rest = path.removeprefix("$.").partition(".")
    plain = f"json_extract({runs}.body, '{path}')"
    if key not in RUN_SIDE_FIELDS:
        return plain
    inner = f"$.{rest}" if rest else "$"
    return (
        f"COALESCE({plain}, (SELECT json_extract(side.{key}, '{inner}') "
        f"FROM run_internals side WHERE side.id={runs}.id))"
    )


def json_truthy(path: str) -> str:
    """SQL that is true where Python would find the JSON value at ``path`` truthy.

    ``json_extract`` gives NULL for a missing key or null, 0 for false, and the text
    ``[]`` or ``{}`` for an empty list or object.
    """
    return f"COALESCE(json_extract(body, '{path}'), 0) NOT IN (0, '', '[]', '{{}}')"


# Tasks that Dismiss all reads (``dismiss_updates``): not deleted, and either still waiting
# for other tasks (``rem_task_after.pending``) or with a newest run that needs attention and
# wasn't dismissed.
DISMISS_CANDIDATES = (
    "SELECT body FROM tasks WHERE NOT "
    + json_truthy("$.deleted_at")
    + " AND ((("
    + json_truthy("$.prerequisites")
    + " OR "
    + json_truthy("$.waits_for")
    + ") AND NOT "
    + json_truthy("$.after_started")
    + ") OR id IN (SELECT newest.task FROM runs newest WHERE newest.state IN ("
    + ",".join(f"'{state}'" for state in sorted(NEEDS_ATTENTION))
    + ") AND COALESCE(json_type(newest.body, '$.acknowledged'), '') != 'true' "
    "AND newest.id = (SELECT id FROM runs WHERE task=newest.task ORDER BY "
    + NEWEST_RUN
    + " LIMIT 1))) ORDER BY rowid"
)

# A finished one-time task leaves task lists, then is removed this long after its run finished.
RETENTION = timedelta(days=30)


def retention(task: dict[str, Any]) -> dict[str, Any]:
    """Whether a task view belongs in task lists, and when cleanup removes it.

    Only a one-time task whose newest run is over, and that needs nothing from
    the user, is finished. Recurring, scheduled and running tasks stay listed
    and are never removed by cleanup.
    """
    run = task.get("last_run") or {}
    finished_at = run.get("finished_at") or ""
    finished = stored_instant(finished_at)
    done = bool(
        (task.get("schedule") or {}).get("kind", "once") == "once"
        and not task.get("next_occurrence_at")
        and not task.get("active_run")
        and finished
        and (
            run.get("state") in {"succeeded", "cancelled"}
            or (run.get("state") in NEEDS_ATTENTION and run.get("acknowledged") is True)
        )
    )
    return {
        "listed": not done,
        "finished_at": finished_at,
        "cleanup_at": (finished + RETENTION).isoformat() if done and finished else "",
    }


def attention(task: dict[str, Any]) -> Literal["update", "needs_you"] | None:
    """How a task view sits in the apps' Needs you / Updates group, or None when it doesn't.

    Mirrors ``taskActivity`` in the desktop's lib/remHome.js and the phone's
    RemTaskStatus. ``update`` is a finished run that stopped, failed or ended unclear
    and that the user hasn't dismissed yet; Dismiss all clears these. ``needs_you`` is a
    run still waiting for the user's answer (``needs_user``), or a task held because a
    task it waits for didn't succeed; those keep showing until the user acts on them.
    """
    if task.get("deleted_at"):
        return None
    active = task.get("active_run")
    if active and active.get("state") in ACTIVE:
        return None
    dependency = task.get("dependency")
    if dependency and task.get("state") != "paused":
        return "needs_you" if dependency.get("state") == "held" else None
    run = task.get("last_run") or {}
    if run.get("state") not in NEEDS_ATTENTION or run.get("acknowledged") is True:
        return None
    return "needs_you" if run.get("needs_user") is True else "update"


def labelled_criteria(criteria: Any, *sources: Any) -> list[dict[str, Any]]:
    """A run's check results, each with the description of the check it answers.

    Runs store only criterion IDs with their results; the words live in the run's
    recipe, which task lists leave out. ``sources`` are criterion lists to look the
    IDs up in, first match first: the run's recipe, an edit waiting to apply, then
    the task's current checks. A check found in none of them keeps no description.
    """
    words: dict[str, str] = {}
    for source in sources:
        for item in source if isinstance(source, list) else []:
            if isinstance(item, dict) and isinstance(item.get("description"), str):
                words.setdefault(str(item.get("id")), item["description"])
    labelled = []
    for item in criteria if isinstance(criteria, list) else []:
        if not isinstance(item, dict):
            continue
        description = words.get(str(item.get("id")))
        labelled.append({**item, "description": description} if description else item)
    return labelled


def duplicate_notices(
    messages: list[dict[str, Any]], db: sqlite3.Connection | None = None
) -> set[str]:
    """Legacy "Started <task>." notices that repeat a reply written with them.

    Earlier builds announced a follow-up's new run and then wrote Rem's reply with
    the same task card in the same moment, so the task showed up twice. The stored
    messages stay; only the redundant notice is left out of the conversation.
    With a database, check the whole run even when a page splits the pair.
    """
    replies: dict[str, list[datetime]] = {}
    for message in messages:
        work = message.get("work") or {}
        written = stored_instant(message.get("created_at"))
        if work.get("run_id") and written and message.get("kind") != "task_update":
            if message.get("id") != f"queued-{work['run_id']}":
                replies.setdefault(str(work["run_id"]), []).append(written)
    duplicates = set()
    for message in messages:
        work = message.get("work") or {}
        run = str(work.get("run_id") or "")
        if not run or message.get("id") != f"queued-{run}":
            continue
        written = stored_instant(message.get("created_at"))
        if not written or message.get("body") != f"Started {work.get('title')}.":
            continue
        if db is not None:
            # Probe message_work_run only for a candidate notice. A long reply's
            # text and attachments need never be decoded to compare timestamps.
            rows = db.execute(
                "SELECT json_extract(body, '$.created_at') FROM messages "
                "WHERE json_extract(body, '$.work.run_id')=? AND id!=? "
                "AND json_extract(body, '$.kind') IS NOT 'task_update'",
                (run, message["id"]),
            )
            replies[run] = [time for (stamp,) in rows if (time := stored_instant(stamp))]
        if any(abs(reply - written) < timedelta(seconds=5) for reply in replies.get(run, [])):
            duplicates.add(str(message["id"]))
    return duplicates


def hidden_messages(messages: list[dict[str, Any]]) -> set[str]:
    """Stored messages the chat leaves out: legacy duplicate notices, and a request the user
    edited and sent again after cancelling Rem's reply, with that reply's cancelled note
    (both carry ``replaced_by``)."""
    return duplicate_notices(messages) | {
        str(m["id"]) for m in messages if isinstance(m.get("replaced_by"), str)
    }


def task_start_message(db: sqlite3.Connection, run: dict[str, Any]) -> str | None:
    """The chat message that started ``run``, which its finished update replies to.

    That is the first message carrying the run's task card that isn't itself an update:
    the ``queued-`` card Rem wrote when the run started, self-work's start notice, or a
    follow-up's own message. A run whose card was never written replies to the request
    it was delegated from, when that is still in the chat. ``None`` when neither is.
    """
    rows = db.execute(
        "SELECT body FROM messages WHERE json_extract(body, '$.work.run_id')=? "
        "ORDER BY seq LIMIT 50",
        (run["id"],),
    ).fetchall()
    messages = [json.loads(row[0]) for row in rows]
    hidden = hidden_messages(messages)
    for message in messages:
        if message.get("kind") != "task_update" and message["id"] not in hidden:
            return str(message["id"])
    source = ((run.get("recipe") or {}).get("delegation_context") or {}).get("source_message_id")
    if isinstance(source, str) and source:
        row = db.execute("SELECT body FROM messages WHERE id=?", (source,)).fetchone()
        if row and not json.loads(row[0]).get("replaced_by"):
            return source
    return None


# A phone's page of earlier chat history: at most this many messages, and this many
# before a search result it opens at.
MAX_PAGE = 400
LEAD_IN = 10
# The newest messages Rem's chat view holds: GET /api/rem/conversation and the phone's
# home screen read only these. Earlier ones come a page at a time from ``page``.
CHAT_WINDOW = 200


def referenced_messages(
    db: sqlite3.Connection, messages: list[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    """``messages`` by ID, plus each message a reply among them refers to, read by ID."""
    known = {m["id"]: m for m in messages}
    wanted = {identity for m in messages for identity in referred(m) if identity not in known}
    for identity in sorted(wanted):
        row = db.execute("SELECT body FROM messages WHERE id=?", (identity,)).fetchone()
        if row:
            known[identity] = json.loads(row[0])
    return known


PREVIEW_LENGTH = 280
_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_MARKUP = re.compile(r"(?m)^\s{0,3}(?:#{1,6}\s+|>\s?|[-*+]\s+|\d+[.)]\s+)|[*_`~]{1,3}")


def reference_preview(message: dict[str, Any] | None, identity: str) -> dict[str, Any]:
    """What a reply shows of the message it refers to: who wrote it, when, and its opening words.

    A message that is no longer in the chat is marked ``unavailable``. Files, phone cards and
    details stay with the original message; only their count and the task title are shown.
    """
    if not message:
        return {"id": identity, "unavailable": True}
    body = _MARKUP.sub("", _LINK.sub(r"\1", str(message.get("body") or "")))
    body = " ".join(body.split())
    if len(body) > PREVIEW_LENGTH:
        body = body[: PREVIEW_LENGTH - 1].rstrip() + "…"
    preview: dict[str, Any] = {
        "id": identity,
        "role": message.get("role") or "rem",
        "body": body,
        "created_at": message.get("created_at") or "",
    }
    if message.get("kind") == "task_update":
        preview["kind"] = "task_update"
    title = (message.get("work") or {}).get("title")
    if isinstance(title, str) and title:
        preview["title"] = title[:160]
    files = len(message.get("attachments") or []) + len(message.get("files") or [])
    if files:
        preview["files"] = files
    return preview


def referred(message: dict[str, Any]) -> list[str]:
    """The IDs of the messages [message] replies to: ``refers_to``, then ``also_refers_to``.

    Rem's reply to several messages it read together refers to each (rem_unread).
    """
    first = message.get("refers_to")
    if not isinstance(first, str):
        return []
    more = message.get("also_refers_to")
    return [first, *(i for i in more if isinstance(i, str))] if isinstance(more, list) else [first]


def with_references(
    messages: list[dict[str, Any]], known: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    """Add each reply's ``referenced`` preview, looked up among ``known`` messages by ID.

    A reply to several messages also gets ``also_referenced``, one preview for each other.
    """
    shown = []
    for m in messages:
        ids = referred(m)
        if not ids:
            shown.append(m)
            continue
        previews = [reference_preview(known.get(i), i) for i in ids]
        extra = {"also_referenced": previews[1:]} if len(previews) > 1 else {}
        shown.append({**m, "referenced": previews[0], **extra})
    return shown


def progress_step(run: dict[str, Any]) -> str:
    """Which of Plan, Work, Check and Report a run is on, or stopped at.

    The state alone can't say: a run goes back to ``queued`` whenever its work is
    already done but has to wait, such as a review retried after a provider
    failure, Retry review, a restart's recovery check or waiting for a proof
    event. Those runs are at Check, not Plan; only a run that never started is.
    Both apps draw their progress steps from this, so they agree.
    """
    state = run.get("state")
    if state == "succeeded":
        return "report"
    if state == PAUSED:
        # Where it was when it paused; it picks up there.
        return str((run.get("paused") or {}).get("step") or "work")
    if state == "queued":
        if run.get("resume_review"):
            return "check"
        return "work" if run.get("started_at") else "plan"
    if state in {"verifying", "repairing"}:
        return "check"
    if state in {"executing", "cancelling"}:
        return "work"
    return "check" if run.get("verification_thread_id") else "work"


def current_cards(db: sqlite3.Connection, messages: list[dict[str, Any]]) -> None:
    """Give each message's task card its run's current state, in place.

    A card is written with the run as it was then, so a "Started" card says
    ``queued``. The apps look the run up in the task list for its live state,
    but a run can be missing from it (a deleted or cleaned-up task, an older run
    of a repeating task), and the card then fell back to its first snapshot and
    showed a finished run as waiting to start. A card whose run is gone keeps
    what it had.
    """
    # Cards posted before a run exists follow the task's newest run, just as
    # workStatus does while the task is listed. Keep their empty run IDs so they
    # don't become start messages or compete with the run's own updates.
    by_run: dict[str, list[dict[str, Any]]] = {}
    by_task: dict[str, list[dict[str, Any]]] = {}
    steps = [m for m in messages if isinstance(m.get("computer_step"), dict)]
    if steps:
        # Whether Continue still works on RT Computer Use's card (rem_computer_goals).
        goal = RemHomeStore.setting(db, rem_computer_goals.KEY)
        for message in steps:
            message["computer_step"] = rem_computer_goals.live_card(
                goal, str(message["id"]), message["computer_step"]
            )
    for message in messages:
        if (target := message.get("running_task")) and target.get("question"):
            # Questions stay bound to their original turn, even after a retry.
            target["open"] = False
            by_run.setdefault(target["run_id"], []).append(message)
            continue
        work = message.get("work")
        if not isinstance(work, dict):
            continue
        if work.get("run_id"):
            by_run.setdefault(str(work["run_id"]), []).append(message)
        elif work.get("task_id"):
            by_task.setdefault(str(work["task_id"]), []).append(message)
    if by_task:
        marks = ",".join("?" * len(by_task))
        for task_id, deleted, run_id in db.execute(
            "SELECT id, json_extract(body, '$.deleted_at'), "
            f"(SELECT id FROM runs WHERE task=tasks.id ORDER BY {NEWEST_RUN} LIMIT 1) "
            f"FROM tasks WHERE id IN ({marks})",
            list(by_task),
        ):
            if run_id:
                by_run.setdefault(run_id, []).extend(by_task[task_id])
            elif deleted:
                for message in by_task[task_id]:
                    message["work"] = {**message["work"], "state": "deleted", "needs_user": False}
    if not by_run:
        return
    marks = ",".join("?" * len(by_run))
    for run_id, snapshot in db.execute(
        "SELECT id, json_object('state', state, 'needs_user', "
        "json_extract(body, '$.needs_user'), 'epoch', json_extract(body, '$.epoch'), "
        "'active_turn_id', json_extract(body, '$.active_turn_id'), "
        "'active_role', json_extract(body, '$.active_role'), "
        "'running_question', json_extract(body, '$.running_question'), 'resume_review', "
        "json_extract(body, '$.resume_review'), 'started_at', "
        "json_extract(body, '$.started_at'), 'verification_thread_id', "
        "json_extract(body, '$.verification_thread_id'), 'paused', "
        f"json_extract(body, '$.paused')) FROM runs WHERE id IN ({marks})",
        list(by_run),
    ):
        run = json.loads(snapshot)
        if isinstance(run.get("paused"), str):
            run["paused"] = json.loads(run["paused"])
        for message in by_run[run_id]:
            if (target := message.get("running_task")) and target.get("question"):
                target["open"] = run.get("running_question") == message[
                    "id"
                ] and rem_running_task.live(run, target)
                continue
            message["work"] = {
                **message["work"],
                "state": run["state"],
                "needs_user": bool(run.get("needs_user")),
                "step": progress_step(run),
            }
            message["work"].pop("paused_by", None)
            if run["state"] == PAUSED:
                message["work"]["paused_by"] = paused_by(run)


def paused_by(run: dict[str, Any]) -> str:
    """Who paused a run: ``user``, or ``priority`` when self-work made way for the user's work."""
    return "priority" if (run.get("paused") or {}).get("by") == "priority" else "user"


def ran_at(task: dict[str, Any]) -> str:
    """When a task last ran: its newest run's start or finish, or its creation time."""
    times = [
        moment
        for run in (task.get("active_run"), task.get("last_run"))
        for key in ("created_at", "finished_at")
        if run and (moment := stored_instant(run.get(key)))
    ]
    created = stored_instant(task.get("created_at"))
    if not times:
        return created.astimezone(UTC).isoformat() if created else ""
    return max(times).astimezone(UTC).isoformat()


# The latest stretches each run spent stopped, kept so held thread time can leave them out.
GAPS_KEPT = 20


def note_gap(run: dict[str, Any], since: Any) -> None:
    """Record that ``run`` held no thread from ``since`` (when it stopped) until now.

    Called as a paused, blocked or finished run starts again in the same run, so
    self-work's record of thread time held per project (rem_self_work_effort.held_minutes)
    leaves the stopped stretch out.
    """
    if isinstance(since, str) and since:
        kept = list(run.get("gaps") or [])[-(GAPS_KEPT - 1) :]
        run["gaps"] = [*kept, {"from": since, "to": now()}]


def matches_self_work_pass(run: dict[str, Any], record: dict[str, Any]) -> bool:
    """A follow-up can keep the run ID while changing the project or task type."""
    recipe = run.get("pending_recipe") or run["recipe"]
    return bool(
        record["run_id"] == run["id"]
        and recipe["type"] == "research"
        and recipe.get("project_dir") == record["target"]
    )


def begin_cycle(
    run: dict[str, Any],
    kind: Literal["work", "review", "recover"],
    *,
    config: dict[str, Any] | None = None,
    bump_epoch: bool = True,
) -> dict[str, Any]:
    """Requeue a run with one consistent reset of every per-attempt field.

    ``work`` starts a fresh worker turn, ``review`` rechecks the saved result,
    and ``recover`` inspects saved progress after a restart. Every requeue path
    uses this helper so stale budgets, flags or verdicts cannot leak into the
    next attempt. Callers add kind-specific inputs such as a follow-up message.
    """
    if config is not None:
        for key in ("projects", "brain"):
            run["config"][key] = config.get(key, [] if key == "projects" else {})
    # A finished, blocked or stopped run starting again held no thread since it ended.
    note_gap(run, run.get("finished_at"))
    run.update(
        state="queued",
        epoch=run["epoch"] + int(bump_epoch),
        finished_at=None,
        summary_short="",
        finish_recap="",
        acknowledged=False,
        needs_user=False,
        user_question="",
        stop_reason=None,
        error_detail=None,
        # Set only by a block that spent the run's repairs; any new attempt clears it.
        repairs_used_up=None,
        unresolved_fingerprint=None,
        last_save_error=None,
        review_refresh_count=0,
        review_receipt_retry=False,
        review_format_retry=False,
        # The screenshot review's one more review (RemHome._acceptance).
        ui_review_again=False,
        transient_retries=0,
        usage_limit_waits=0,
        sign_in_waits=0,
        model_waits=0,
        not_before=None,
        waiting_reason=None,
        # A paired desktop offered while the run waited for room; placed again from scratch.
        suggestion=None,
        waiting_for=None,
        proof_waits=0,
        # The last review's notes belong to the result it reviewed; the next one sets them.
        review_notes=[],
        # A worker's sleep (rem_home_sleep) belongs to one stretch of work; a follow-up,
        # edit, retry or recovery starts with no sleep pending and a fresh wait budget.
        pending_sleep=None,
        sleep=None,
    )
    run["criteria"] = [
        {"id": c["id"], "result": "unknown"} for c in run["recipe"]["acceptance_criteria"]
    ]
    # Saved reports stay hash-bound evidence for the next attempt, so a
    # follow-up, retried review or recovery doesn't demand the same report
    # again. A missing or changed file still fails validation, and saves that
    # landed after their grant was revoked stay superseded.
    for artifact in run.get("artifacts", []):
        if not artifact.get("superseded"):
            artifact["epoch"] = run["epoch"]
    if kind == "work":
        run.update(
            repair_count=0,
            review_rounds=0,
            evidence_resends=0,
            review_feedback="",
            resume_review=False,
            recovery_inspection=False,
            phase_label=None,
        )
        for key in ("conversation_round", "conversation_follow_up"):
            run.pop(key, None)
    elif kind == "review":
        # Rechecking the same saved result keeps the repairs it already used: a review cut
        # short by a provider error or restart is not a fresh budget for more send-backs.
        run.update(resume_review=True, phase_label="Checking the work")
    else:
        run.update(
            resume_review=True,
            review_recovered=True,
            reset_review_session=True,
            phase_label="Checking saved progress",
        )
    return run


@dataclass(frozen=True)
class DueRead:
    """What ``due``'s last full read of the tasks found, so later ticks can skip it.

    ``counter`` is the ``tasks`` change count read first in that snapshot, ``earliest``
    the soonest ``next_occurrence_at`` among enabled tasks, and ``waiting`` the tasks
    still waiting on prerequisites. While the count stays the same and the clock is
    before ``earliest``, no task's body changed and none came due.
    """

    counter: int
    earliest: datetime | None
    waiting: tuple[str, ...]


@dataclass
class CleanupPlan:
    """An expired task's rows, found on a read snapshot so its removal deletes them by key."""

    task: str
    runs: list[str]
    threads: list[str]
    receipts: list[tuple[int, str | None]] = field(default_factory=list)
    events: list[int] = field(default_factory=list)

    def identities(self) -> list[str]:
        """What a receipt or event that copies this task mentions."""
        return [self.task, *self.runs, *self.threads]


class RemHomeStore:
    def __init__(self, data_dir: Path) -> None:
        data_dir.mkdir(parents=True, exist_ok=True)
        self.path = data_dir / "rem-home.sqlite3"
        self.thread_polls = rem_thread_polls.ThreadPolls()
        self._due_read: DueRead | None = None
        self._conversation_summaries = rem_chat_replies.ConversationSummaries()
        self._conversation_search = rem_chat_replies.ConversationSearch()
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS revisions(task TEXT, revision INTEGER, body TEXT,
                    PRIMARY KEY(task, revision));
                CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, task TEXT NOT NULL,
                    occurrence TEXT UNIQUE NOT NULL, state TEXT NOT NULL, body TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS run_task ON runs(task);
                CREATE INDEX IF NOT EXISTS run_state ON runs(state);
                CREATE TABLE IF NOT EXISTS messages(seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    id TEXT UNIQUE NOT NULL, body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS threads(id TEXT PRIMARY KEY, body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS thread_messages(seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    thread TEXT, id TEXT UNIQUE, body TEXT);
                CREATE INDEX IF NOT EXISTS thread_message_thread ON thread_messages(thread, seq);
                CREATE INDEX IF NOT EXISTS message_work_run
                    ON messages(json_extract(body, '$.work.run_id'));
                CREATE INDEX IF NOT EXISTS message_reply_root
                    ON messages(json_extract(body, '$.reply_root'));
                -- A task's first message, found for every task message written
                -- (rem_chat_replies.task_origin), so writes never scan the chat.
                CREATE INDEX IF NOT EXISTS message_work_task
                    ON messages(json_extract(body, '$.work.task_id'));
                CREATE TABLE IF NOT EXISTS receipts(id TEXT PRIMARY KEY,
                    fingerprint TEXT, body TEXT);
                CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT, body TEXT, at TEXT);
                CREATE TABLE IF NOT EXISTS lease(id INTEGER PRIMARY KEY CHECK(id=1),
                    owner TEXT, expires REAL);
                CREATE TABLE IF NOT EXISTS outbox(id TEXT PRIMARY KEY, run TEXT NOT NULL,
                    body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS kanban_tickets(id TEXT PRIMARY KEY,
                    status TEXT NOT NULL, body TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS kanban_status ON kanban_tickets(status);
                CREATE TABLE IF NOT EXISTS self_work_report(
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, body TEXT NOT NULL);
                PRAGMA user_version=1;
            """)
            self._separate_snapshot(db)
            # The board's usage per ticket finds a ticket's runs here instead of parsing every
            # run's body. A run whose body isn't JSON is left out rather than failing writes.
            db.execute(
                f"CREATE INDEX IF NOT EXISTS run_self_work_ticket ON runs({RUN_TICKET_ID}) "
                f"WHERE {RUN_TICKET_ID} IS NOT NULL"
            )
            # A task's newest run: SQLite walks this backwards for ORDER BY NEWEST_RUN instead
            # of parsing every run body of the task. The planner uses it only while its
            # expression is NEWEST_RUN's, so both come from RUN_CREATED_AT.
            db.execute(
                f"CREATE INDEX IF NOT EXISTS run_task_newest ON runs(task, {RUN_CREATED_AT})"
            )
            # Rem's loop asks for these four times a second, which parsed every task's body.
            db.execute(
                f"CREATE INDEX IF NOT EXISTS task_switch_undone ON tasks(id) WHERE {SWITCH_UNDONE}"
            )
            # The first card of each self-work conversation thread, found for every new
            # self-work task (rem_chat_replies.self_work_root); only those cards are in it.
            marked = f"json_extract(body, '$.{rem_chat_replies.SELF_WORK_THREAD}')"
            db.execute(
                f"CREATE INDEX IF NOT EXISTS message_self_work_thread ON messages({marked}) "
                f"WHERE {marked} IS NOT NULL"
            )
            # The first phrase of each live voice session, found for every later phrase
            # (rem_chat_replies.voice_root); only phrases said in live voice are in it.
            voiced = f"json_extract(body, '$.{rem_chat_replies.VOICE_SESSION}')"
            db.execute(
                f"CREATE INDEX IF NOT EXISTS message_voice_session ON messages({voiced}) "
                f"WHERE {voiced} IS NOT NULL"
            )
            # Seek the previous reply without scanning messages that were replaced.
            db.execute(
                "CREATE INDEX IF NOT EXISTS message_visible_reply "
                "ON messages(json_extract(body, '$.reply_root')) "
                f"WHERE {rem_chat_replies.NOT_REPLACED}"
            )
            # Each board ticket's timeline of status changes and comments.
            db.executescript(TICKET_TIMELINE_SCHEMA)
            # The files each ticket's workers linked in their replies.
            db.executescript(TICKET_EVIDENCE_SCHEMA)
            # The Rem that made each commit of its tasks' work (rem_commit_records).
            db.executescript(COMMIT_RECORDS_SCHEMA)
            # The run fields Settings › Usage › Verified work reads, so it never parses
            # every run's body (rem_verified_work). The first open of an older store fills it.
            db.executescript(RUN_FACTS_SCHEMA)
            # Each run's traces and config (RUN_SIDE_FIELDS).
            db.executescript(RUN_INTERNALS_SCHEMA)
            db.executescript(_change_triggers())
            db.executescript(rem_thread_polls.SCHEMA)
            # Thread messages' text, its trigram index and linked-thread counts for recall
            # (rem_recall_store).
            apply_recall_schema(db)
            if not self.setting(db, "conversation"):
                self.set_setting(db, "conversation", {"id": str(uuid4()), "turn_state": "idle"})
            self.restore_completed_threads(db)
            self.name_cron_weekdays(db)
            if not self.setting(db, rem_chat_replies.STAMPED_SETTING):
                # Messages from before replies were grouped join their groups once.
                rem_chat_replies.stamp_existing(db)
                self.set_setting(db, rem_chat_replies.STAMPED_SETTING, {"done": True})
            if not self.setting(db, "waiting_task_cards"):
                self.restore_waiting_cards(db)
                self.set_setting(db, "waiting_task_cards", {"done": True})
            if not self.setting(db, rem_chat_replies.THREADS_SETTING):
                # Conversation threads start read: only later activity shows as unread.
                self.set_setting(
                    db, rem_chat_replies.THREADS_SETTING, rem_chat_replies.start_threads(db)
                )
        # A store a test or a one-off caller drops still lets go of its file, which
        # Windows can't delete while it is open. The callback holds no reference to self,
        # and only its first call, from close() or the collector, closes the connection.
        self._idle_finalizer = weakref.finalize(self, self._open_idle().close)

    def _open_idle(self) -> sqlite3.Connection:
        """A connection kept open, idle, for the store's life.

        SQLite checkpoints the whole log and deletes it whenever the last connection
        to the database closes. Every ``connect`` closes its connection, so without
        this one each read that happened to be the only one open paid for a full
        checkpoint while other reads waited on it. It never holds a transaction, so
        checkpoints, ``VACUUM`` and writers on other connections never wait for it.
        """
        idle = sqlite3.connect(self.path, timeout=self.busy_timeout, check_same_thread=False)
        try:
            self.limit_journal(idle)
            # SQLite opens the log and its shared memory on the first read, not on connect.
            # Reading every row ends the statement, so no read transaction stays open.
            idle.execute("SELECT count(*) FROM sqlite_master").fetchall()
        except BaseException:
            idle.close()
            raise
        return idle

    def close(self) -> None:
        """Close the idle connection; the last one to close checkpoints the log.

        ``connect`` and ``read`` keep working afterwards, each with its own connection.
        """
        self._idle_finalizer()

    # A log that grew during a long read is cut back to this size after the next reset,
    # instead of keeping its largest size on disk.
    journal_limit = 64 * 1024 * 1024

    def limit_journal(self, db: sqlite3.Connection) -> None:
        db.execute(f"PRAGMA journal_size_limit={int(self.journal_limit)}").fetchall()

    def restore_waiting_cards(self, db: sqlite3.Connection) -> None:
        """Link older replies to tasks still waiting without a card, once on upgrade."""
        # Later edits can change the request. Only the first revision names the
        # message that created the task.
        rows = db.execute(
            "SELECT t.body, r.body FROM tasks t JOIN revisions r ON r.task=t.id AND r.revision=1 "
            "WHERE (json_extract(t.body, '$.prerequisites') IS NOT NULL "
            "OR json_extract(t.body, '$.waits_for') IS NOT NULL) "
            "AND json_extract(t.body, '$.after_started') IS NULL "
            "AND json_extract(t.body, '$.deleted_at') IS NULL "
            "AND json_extract(r.body, '$.delegation_context.source_message_id') IS NOT NULL "
        )
        waiting: dict[str, list[dict[str, Any]]] = {}
        for current, original in rows:
            task, first = json.loads(current), json.loads(original)
            if not after_tasks.pending(task) or not after_tasks.pending(first):
                continue
            source = first["delegation_context"]["source_message_id"]
            waiting.setdefault(source, []).append(task)
        # The Rem that answered can assign a task to another Rem. Older tasks
        # don't record the author, so only a single answer is unambiguous.
        known = rem_chat_replies.stored_root(db)
        for source, tasks in waiting.items():
            root = rem_chat_replies.joined_root(source, known)
            if not root or len(tasks) != 1:
                continue
            replies = [
                identity
                for identity, author in db.execute(
                    "SELECT id, json_extract(body, '$.rem_id') FROM messages "
                    "WHERE json_extract(body, '$.reply_root')=? AND id GLOB 'reply-*' "
                    "AND json_extract(body, '$.role')='rem'",
                    (root,),
                )
                if rem_chat_replies.answered_request(identity, author) == source
            ]
            if len(replies) != 1:
                continue
            task = tasks[0]
            db.execute(
                "UPDATE messages SET body=json_set(body, '$.work', json(?)) "
                "WHERE id=? AND json_type(body, '$.work') IS NULL "
                "AND NOT EXISTS (SELECT 1 FROM messages "
                "WHERE json_extract(body, '$.work.task_id')=?)",
                (encode(self.work_before_run(task)), replies[0], task["id"]),
            )

    def name_cron_weekdays(self, db: sqlite3.Connection) -> None:
        """Store day names in cron schedules saved with numbered weekdays, on the same days."""
        for row in db.execute("SELECT body FROM tasks").fetchall():
            task = json.loads(row[0])
            if legacy_cron_day_names(task.get("schedule") or {}):
                # A new revision, so an editor still showing the numbered text reloads
                # instead of saving it back, where it would now mean other days.
                task["revision"] += 1
                self.put(db, "tasks", task)
                db.execute(
                    "INSERT OR REPLACE INTO revisions VALUES(?,?,?)",
                    (task["id"], task["revision"], encode(task)),
                )

    # How long SQLite waits for another writer on each try, and how long a transaction
    # waits in all before "database is locked" reaches its caller (see gofer.core.sqlite_busy).
    busy_timeout = BUSY_TIMEOUT
    lock_wait = LOCK_WAIT
    # A write holding the lock longer than this is logged, naming its code.
    slow_write = SLOW_WRITE
    # A read that waited longer than this for another connection's lock is logged too.
    slow_read = SLOW_WRITE

    @contextmanager
    def connect(self, *, write: bool = True) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=self.busy_timeout)
        db.row_factory = sqlite3.Row
        db.create_function(
            "duplicate_notice", 1, lambda body: bool(duplicate_notices([json.loads(body)], db))
        )
        plumbing = {"connect", "read"}
        try:
            db.execute("PRAGMA foreign_keys=ON")
            self.limit_journal(db)
            # Writers reserve the database up front so read-modify-write stays
            # atomic. Pure reads use a deferred snapshot and never block writers; the
            # snapshot is taken here, so a busy database is waited out before it.
            if write:
                begin(db, lock_wait=self.lock_wait, name="Rem's database", log=logger)
            else:
                begin_read(
                    db,
                    lock_wait=self.lock_wait,
                    limit=self.slow_read,
                    name="Rem's database",
                    store_file=__file__,
                    store_functions=plumbing,
                    log=logger,
                )
            watch: AbstractContextManager[HeldWrite | None] = (
                watch_long_write(
                    limit=self.slow_write,
                    name="Rem's database",
                    store_file=__file__,
                    store_functions=plumbing,
                    log=logger,
                )
                if write
                else nullcontext()
            )
            # The watch closes after the commit, so a slow commit counts too, and is told
            # apart from the write's own code by the time marked right before it.
            with watch as held:
                try:
                    yield db
                except BaseException:
                    db.rollback()
                    raise
                if held is not None:
                    held.committing_since = time.monotonic()
                db.commit()
        finally:
            db.close()

    def read(self) -> AbstractContextManager[sqlite3.Connection]:
        """A read-only snapshot. Never write through it; use ``connect`` instead."""
        return self.connect(write=False)

    @staticmethod
    def setting(db: sqlite3.Connection, key: str) -> dict[str, Any]:
        row = db.execute("SELECT body FROM settings WHERE key=?", (key,)).fetchone()
        return cast(dict[str, Any], json.loads(row[0])) if row else {}

    @staticmethod
    def set_setting(db: sqlite3.Connection, key: str, value: dict[str, Any]) -> None:
        db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, encode(value)))

    def workspace_snapshot(self) -> dict[str, Any]:
        """The desktop window's threads, as it last sent them."""
        with self.read() as db:
            return self.setting(db, WORKSPACE_SNAPSHOT)

    @staticmethod
    def _separate_snapshot(db: sqlite3.Connection) -> None:
        """Move the window's threads out of a ``config`` an earlier version saved."""
        held = f"CASE WHEN json_valid(body) THEN json_type(body, '$.{WORKSPACE_SNAPSHOT}') END"
        db.execute(
            "INSERT OR REPLACE INTO settings "
            f"SELECT '{WORKSPACE_SNAPSHOT}', json_extract(body, '$.{WORKSPACE_SNAPSHOT}') "
            f"FROM settings WHERE key='config' AND {held}='object'"
        )
        db.execute(
            f"UPDATE settings SET body=json_remove(body, '$.{WORKSPACE_SNAPSHOT}') "
            f"WHERE key='config' AND {held} IS NOT NULL"
        )

    @staticmethod
    def get(db: sqlite3.Connection, table: str, identity: str) -> dict[str, Any]:
        if table not in {"tasks", "runs", "threads"}:
            raise ValueError("Invalid table")
        row = db.execute(f"SELECT body FROM {table} WHERE id=?", (identity,)).fetchone()
        if row is None:
            raise KeyError(identity)
        item = cast(dict[str, Any], json.loads(row[0]))
        return with_internals(db, item) if table == "runs" else item

    @staticmethod
    def put(db: sqlite3.Connection, table: str, item: dict[str, Any]) -> None:
        if table == "runs":
            if item["state"] not in RUN_STATES:
                raise ValueError(f"Unknown run state {item['state']!r}")
            db.execute(
                "INSERT OR REPLACE INTO runs VALUES(?,?,?,?,?)",
                (
                    item["id"],
                    item["task_id"],
                    item["occurrence"],
                    item["state"],
                    RemHomeStore.slim_body(db, item),
                ),
            )
        elif table in {"tasks", "threads"}:
            db.execute(f"INSERT OR REPLACE INTO {table} VALUES(?,?)", (item["id"], encode(item)))
        else:
            raise ValueError("Invalid table")

    @staticmethod
    def slim_body(db: sqlite3.Connection, run: dict[str, Any]) -> str:
        """Save ``run``'s ``RUN_SIDE_FIELDS`` in ``run_internals``; returns its body without them.

        A field the run doesn't carry keeps its saved value. No run ever drops one, so a
        run read without them (a raw ``SELECT body``) and saved again loses nothing. The
        config is saved without the window's threads, which an older run may still carry.
        """
        config = run.get("config")
        if isinstance(config, dict) and WORKSPACE_SNAPSHOT in config:
            slim = {key: value for key, value in config.items() if key != WORKSPACE_SNAPSHOT}
            run = {**run, "config": slim}
        side = [encode(run[key]) if key in run else None for key in RUN_SIDE_FIELDS]
        if any(value is not None for value in side):
            kept = ", ".join(f"{key}=COALESCE(excluded.{key}, {key})" for key in RUN_SIDE_FIELDS)
            db.execute(
                f"INSERT INTO run_internals(id, {', '.join(RUN_SIDE_FIELDS)}) VALUES(?,?,?,?) "
                f"ON CONFLICT(id) DO UPDATE SET {kept}",
                (run["id"], *side),
            )
        return encode({key: value for key, value in run.items() if key not in RUN_SIDE_FIELDS})

    def slim_runs(self, limit: int = SLIM_BATCH) -> bool:
        """Move one batch of older runs' side fields out of their bodies; False once all are.

        Runs saved before ``run_internals`` keep traces and config in their bodies. Each
        batch is found on a read snapshot and moved in a short write of its own that reads
        each run again, so a worker saving the run meanwhile loses nothing. The rowid it
        got to is saved, so a restart carries on; runs saved since are slim already.
        """
        held = " OR ".join(f"json_type(body, '$.{key}') IS NOT NULL" for key in RUN_SIDE_FIELDS)
        with self.read() as db:
            progress = self.setting(db, SLIM_RUNS_SETTING)
            if progress.get("done"):
                return False
            rows = db.execute(
                f"SELECT rowid, id, CASE WHEN json_valid(body) THEN {held} END FROM runs "
                "WHERE rowid>? ORDER BY rowid LIMIT ?",
                (int(progress.get("after") or 0), limit),
            ).fetchall()
        with self.connect() as db:
            for _, identity, holds in rows:
                if not holds:
                    continue
                row = db.execute("SELECT body FROM runs WHERE id=?", (identity,)).fetchone()
                run = json.loads(row[0]) if row else {}
                if any(key in run for key in RUN_SIDE_FIELDS):
                    # An UPDATE keeps the rowid, which orders runs saved at the same moment.
                    db.execute(
                        "UPDATE runs SET body=? WHERE id=?", (self.slim_body(db, run), identity)
                    )
            self.set_setting(
                db,
                SLIM_RUNS_SETTING,
                {"after": rows[-1][0]} if rows else {"done": True, "at": now()},
            )
        return bool(rows)

    def drop_run_snapshots(self, limit: int = SNAPSHOT_BATCH) -> bool:
        """Drop the window's threads from one batch of older runs' configs; False once done.

        Nothing reads a run's copy: Rem's prompts and lookups use the current list. Newest
        runs go first, since the loop watches those. A run saved meanwhile is saved without
        them (``slim_body``), so none is missed. The rowid it got to is saved, so a restart
        carries on.
        """
        held = (
            f"CASE WHEN json_valid(config) THEN json_type(config, '$.{WORKSPACE_SNAPSHOT}') "
            "END IS NOT NULL"
        )
        with self.read() as db:
            progress = self.setting(db, RUN_SNAPSHOTS_SETTING)
            if progress.get("done"):
                return False
            before = progress.get("before")
            rows = db.execute(
                f"SELECT rowid, {held} FROM run_internals WHERE ? IS NULL OR rowid<? "
                "ORDER BY rowid DESC LIMIT ?",
                (before, before, limit),
            ).fetchall()
        with self.connect() as db:
            for rowid, holds in rows:
                if holds:
                    db.execute(
                        "UPDATE run_internals "
                        f"SET config=json_remove(config, '$.{WORKSPACE_SNAPSHOT}') "
                        f"WHERE rowid=? AND {held}",
                        (rowid,),
                    )
            self.set_setting(
                db,
                RUN_SNAPSHOTS_SETTING,
                {"before": rows[-1][0]} if rows else {"done": True, "at": now()},
            )
        return bool(rows)

    @staticmethod
    def event(db: sqlite3.Connection, kind: str, payload: dict[str, Any]) -> None:
        db.execute("INSERT INTO events(kind,body,at) VALUES(?,?,?)", (kind, encode(payload), now()))

    def command(
        self,
        key: str,
        payload: dict[str, Any],
        operation: Callable[[sqlite3.Connection], dict[str, Any]],
        *,
        db: sqlite3.Connection | None = None,
    ) -> dict[str, Any]:
        """Run an idempotent command, optionally inside a caller's transaction.

        Passing ``db`` lets several commands commit or roll back together.
        """
        identity = payload.get("request_id")
        if not isinstance(identity, str) or not identity.strip() or len(identity) > 128:
            raise ValueError("Supply a request_id of at most 128 characters")
        fingerprint = hashlib.sha256(encode([key, payload]).encode()).hexdigest()

        def run(db: sqlite3.Connection) -> dict[str, Any]:
            if self.setting(db, "conversation").get("turn_state") == "resetting":
                raise RemConflict("Rem is clearing its history; try again shortly")
            receipt = db.execute("SELECT * FROM receipts WHERE id=?", (identity,)).fetchone()
            if receipt:
                if receipt["fingerprint"] != fingerprint:
                    raise RemConflict("This request_id was already used for another command")
                return cast(dict[str, Any], json.loads(receipt["body"]))
            result = operation(db)
            db.execute(
                "INSERT INTO receipts VALUES(?,?,?)", (identity, fingerprint, encode(result))
            )
            self.event(db, key, {"request_id": identity})
            return result

        if db is not None:
            return run(db)
        with self.connect() as connection:
            return run(connection)

    def message(
        self,
        db: sqlite3.Connection,
        body: str,
        *,
        identity: str | None = None,
        role: str = "rem",
        request: str | None = None,
        **extra: Any,
    ) -> dict[str, Any]:
        """Store one chat message; [request] names the user request a Rem message answers.

        Without it, the request is read from the ID (``rem_chat_replies.answered_request``).
        The message joins the replies of the message it answers, if any (``reply_root``).
        """
        item = {
            "id": identity or str(uuid4()),
            "role": role,
            "body": body,
            "created_at": now(),
            **extra,
        }
        if role != "user" and "rem_id" not in item:
            # A task's card or update names the Rem whose task it is; any other reply or
            # line the Rem this thread acts for (rems.current).
            work = item.get("work")
            owner = work.get("rem_id") if isinstance(work, dict) else None
            item.update(rems.tag(str(owner)) if owner else rems.tag())
        if item.get("rem_id") == rems.DEFAULT_ID:
            item.pop("rem_id")
        if "reply_root" not in item:
            root = rem_chat_replies.root_for_new(db, item, identity, request)
            if root:
                item["reply_root"] = root
        if item.get("rem_id") and str(item["id"]).startswith(("reply-", "files-")) and identity:
            # Two Rems can answer the same message; each reply keeps its own ID.
            item["id"] = f"{item['id']}@{item['rem_id']}"
        inserted = db.execute(
            "INSERT OR IGNORE INTO messages(id,body) VALUES(?,?)", (item["id"], encode(item))
        )
        if inserted.rowcount:
            self.event(db, "conversation.message", {"message_id": item["id"], "role": role})
        return item

    def add_task(
        self, db: sqlite3.Connection, recipe: Recipe, *, context: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        task = {
            **recipe.model_dump(),
            "id": str(uuid4()),
            "revision": 1,
            "state": "enabled",
            "enabled": True,
            "created_at": now(),
            "schedule_revision": 1,
        }
        if context:
            task["delegation_context"] = context
        # The Rem that made the task owns it and its runs (rems.current). An added Rem
        # works only in its own projects: a task it makes elsewhere goes to a Rem that has
        # the project, or to the default Rem.
        if "rem_id" not in task:
            task.update(rems.tag(rems.owner_for(db, self, rems.current(), task.get("project_dir"))))
        clock = datetime.now(UTC)
        task["next_occurrence_at"] = recipe.schedule.next(clock, initial=True)
        if recipe.after:
            task["prerequisites"] = after_tasks.resolve(db, task["id"], recipe.after, clock)
        waits = after_tasks.conditions(db, task, clock)
        if waits:
            task["waits_for"] = waits
        if after_tasks.pending(task):
            # The gate in due() starts it; a requested time only delays that further.
            task["next_occurrence_at"] = None
        self.put(db, "tasks", task)
        db.execute("INSERT INTO revisions VALUES(?,?,?)", (task["id"], 1, encode(task)))
        return task

    @staticmethod
    def starts_now(recipe: Recipe) -> bool:
        """A one-time task for now with nothing to wait for starts as it is created."""
        return (
            recipe.schedule.kind == "once"
            and not recipe.schedule.at
            and not recipe.after
            and not recipe.after_running
            and not recipe.after_self_work
        )

    def add_run(
        self,
        db: sqlite3.Connection,
        task: dict[str, Any],
        occurrence: str,
        config: dict[str, Any],
        *,
        acknowledgement: str | None = None,
        thread_id: str | None = None,
        scheduled_for: str | None = None,
        announce: bool = True,
        message_extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Queue a task's next run; ``announce=False`` when the caller writes its own card."""
        # A paused run is still this task's current run: nothing new starts beside it.
        active = db.execute(
            f"SELECT body FROM runs WHERE task=? AND state IN ({','.join('?' * len(CURRENT_RUN))})",
            (task["id"], *sorted(CURRENT_RUN)),
        ).fetchone()
        if active:
            return with_internals(db, json.loads(active[0]))
        uncertain = db.execute(
            "SELECT body FROM runs WHERE task=? AND state='outcome_unknown' "
            "ORDER BY " + NEWEST_RUN + " LIMIT 1",
            (task["id"],),
        ).fetchone()
        if uncertain and not occurrence.startswith("manual:"):
            return with_internals(db, json.loads(uncertain[0]))
        known = db.execute("SELECT body FROM runs WHERE occurrence=?", (occurrence,)).fetchone()
        if known:
            return with_internals(db, json.loads(known[0]))
        if not thread_id:
            previous = db.execute(
                "SELECT body FROM runs WHERE task=? ORDER BY " + NEWEST_RUN + " LIMIT 1",
                (task["id"],),
            ).fetchone()
            if previous:
                saved = json.loads(previous[0])
                if saved["recipe"].get("project_dir") == task.get("project_dir"):
                    thread_id = saved["thread_id"]
        owner = rems.of(task)
        if owner != rems.DEFAULT_ID:
            # An added Rem's task works with that Rem's own models and accounts.
            config = rems.config_for(config, self.setting(db, rems.scoped("config", owner)))
        run = {
            **rems.tag(owner),
            "id": str(uuid4()),
            "task_id": task["id"],
            "occurrence": occurrence,
            "state": "queued",
            "epoch": 0,
            "recipe": task,
            "config": config,
            "created_at": now(),
            "thread_id": thread_id or str(uuid4()),
            "repair_count": 0,
            "review_rounds": 0,
            "criteria": [{"id": c["id"], "result": "unknown"} for c in task["acceptance_criteria"]],
            "scheduled_for": scheduled_for,
            "previous_success": self.previous_success(db, task["id"]),
        }
        self.put(db, "runs", run)
        self.provision_thread(db, run, "execute")
        if announce:
            self.message(
                db,
                acknowledgement or f"Started {task['title']}.",
                identity=f"queued-{run['id']}",
                rem_id=owner,
                work=self.work(run),
                **(message_extra or {}),
            )
        self.event(db, "run.queued", {"run_id": run["id"]})
        return run

    @staticmethod
    def previous_success(db: sqlite3.Connection, task_id: str) -> dict[str, Any] | None:
        """What the task's last accepted run covered, so the next one can pick up after it.

        Failed or stopped runs don't count: the next run's window starts at the
        last accepted occurrence, so nothing falls into a gap.
        """
        row = db.execute(
            "SELECT body FROM runs WHERE task=? AND state='succeeded' ORDER BY "
            + NEWEST_RUN
            + " LIMIT 1",
            (task_id,),
        ).fetchone()
        if not row:
            return None
        run = json.loads(row[0])
        return {
            "run_id": run["id"],
            "for": run.get("scheduled_for") or run["created_at"],
            "finished_at": run.get("finished_at"),
            "summary": run.get("summary_short") or "",
            "reports": [
                a["path"]
                for a in run.get("artifacts", [])
                if a.get("epoch") == run["epoch"] and not a.get("superseded") and a.get("path")
            ],
        }

    @classmethod
    def provider_version_changes(
        cls, db: sqlite3.Connection, run: dict[str, Any]
    ) -> list[dict[str, str]]:
        """Provider apps whose version differs from the task's last passing run's.

        Only a run that failed needs it. The last passing run is the one recorded
        when this run started, so a later success never counts. Runs saved before
        turns were recorded have no versions and give no changes.
        """
        from gofer.core.provider_versions import version_changes, versions_used

        if run.get("state") not in FAILED_RUN_STATES or not run.get("turns"):
            return []
        passing_id = (run.get("previous_success") or {}).get("run_id")
        if not passing_id:
            return []
        try:
            passing = cls.get(db, "runs", str(passing_id))
        except KeyError:
            return []
        return version_changes(
            versions_used(run.get("turns") or []), versions_used(passing.get("turns") or [])
        )

    @staticmethod
    def work_before_run(task: dict[str, Any]) -> dict[str, Any]:
        """A card with no run yet follows the task until its first run starts."""
        return {
            **rems.tag(rems.of(task)),
            "task_id": task["id"],
            "run_id": "",
            "thread_id": "",
            "title": task["title"],
            "type": task["type"],
            "state": "waiting" if after_tasks.pending(task) else "queued",
        }

    @staticmethod
    def work(run: dict[str, Any]) -> dict[str, Any]:
        """A message's task card. It keeps the run's tickets so history outlives the task."""
        card = {
            **rems.tag(rems.of(run)),
            "task_id": run["task_id"],
            "run_id": run["id"],
            "thread_id": run["thread_id"],
            "title": run["recipe"]["title"],
            "type": run["recipe"]["type"],
            "state": run["state"],
            "needs_user": run.get("needs_user", False),
            "step": progress_step(run),
        }
        if run.get("tickets"):
            card["tickets"] = run["tickets"]
        # The question this run brings the user, with Rem's recommendation (rem_decisions);
        # the chat card shows Use this and Change while it waits.
        if run.get("decision_request"):
            card["decision"] = run["decision_request"]
        if run["state"] == PAUSED:
            card["paused_by"] = paused_by(run)
        # Work Rem started on its own (or for a ticket moved to In progress). Its phone
        # alerts come from the self-work report, so chat updates don't alert twice.
        if run.get("self_work"):
            card["self_work"] = str(run["self_work"].get("kind") or "ticket")
        return card

    def provision_thread(self, db: sqlite3.Connection, run: dict[str, Any], role: str) -> str:
        identity = run["thread_id"]
        recipe = run["recipe"]
        config = worker_config(run["config"], recipe)
        project: dict[str, Any] = next(
            (p for p in config.get("projects", []) if p["root"] == recipe.get("project_dir")), {}
        )
        existing = db.execute("SELECT body FROM threads WHERE id=?", (identity,)).fetchone()
        previous = json.loads(existing[0]) if existing else {}
        thread = {
            **previous,
            "id": identity,
            "title": recipe["title"],
            "projectRoot": recipe.get("project_dir") or "",
            "scopeMode": "project" if recipe.get("project_dir") else "global",
            "projectName": project.get("name")
            or (Path(recipe["project_dir"]).name if recipe.get("project_dir") else "Rem task"),
            "provider": config.get("provider", "codex"),
            "model": config.get("model", "cli-default"),
            "effort": config.get("effort", ""),
            "resources": config.get("resources", {}),
            "managedRunId": run["id"],
            "managedRole": "execute",
            "updatedAt": now(),
            "createdAt": previous.get("createdAt") or now(),
            "archived": False,
        }
        thread.pop("archivedAt", None)
        self.put(db, "threads", thread)
        return str(identity)

    def restore_completed_threads(self, db: sqlite3.Connection) -> None:
        """Undo the old policy that archived task threads when their run succeeded.

        Finished task threads now stay in the thread list as unread until the user
        opens them. Only that policy set ``archivedAt``, so threads the user archived
        themselves on the desktop are not affected; the desktop owns those.
        """
        rows = db.execute(
            "SELECT body FROM threads WHERE json_extract(body, '$.archivedAt') IS NOT NULL"
        ).fetchall()
        for row in rows:
            thread = json.loads(row[0])
            thread.pop("archivedAt", None)
            thread["archived"] = False
            self.put(db, "threads", thread)

    def task_view(
        self,
        db: sqlite3.Connection,
        task: dict[str, Any],
        *,
        summary: bool = False,
        internals: bool = True,
    ) -> dict[str, Any]:
        """A task with its newest runs. ``summary`` leaves out ``RUN_INTERNALS``; without
        ``internals`` whole runs come without their ``RUN_SIDE_FIELDS``, which no list or
        chat prompt shows."""
        runs = []
        for body, checked in db.execute(
            f"SELECT {SUMMARY_RUN if summary else 'body'}, "
            "json_extract(body, '$.recipe.acceptance_criteria') FROM runs WHERE task=? "
            "ORDER BY " + NEWEST_RUN + " LIMIT 20",
            (task["id"],),
        ):
            run = json.loads(body)
            if not summary and internals:
                run = with_internals(db, run)
            if "criteria" in run:
                run["criteria"] = labelled_criteria(
                    run["criteria"],
                    json.loads(checked) if checked else None,
                    (run.get("pending_recipe") or {}).get("acceptance_criteria"),
                    task.get("acceptance_criteria"),
                )
            run["step"] = progress_step(run)
            runs.append(run)
        active = next((r for r in runs if r["state"] in ACTIVE), None)
        if runs and not active:
            # Retry review is offered only where retry_review would accept it.
            latest = runs[0]
            if summary and latest["state"] in {"blocked", "cancelled"}:
                # The check reads the worker result and recipe, which summaries leave out.
                latest = self.get(db, "runs", latest["id"])
            runs[0]["review_retryable"] = bool(
                self.interrupted_review(latest)
                and latest["recipe"].get("revision") == task.get("revision")
                and not task.get("deleted_at")
            )
        view = {
            **task,
            "active_run": active,
            "last_run": runs[0] if runs else None,
            "recent_runs": runs,
        }
        if runs:
            # The chat message that started its newest run: a click on the task in the side
            # pane scrolls the chat there.
            start = task_start_message(db, runs[0])
            if start:
                view["message_id"] = start
        if after_tasks.pending(task) and not task.get("deleted_at"):
            # Waiting for other tasks: why, and where each of them stands.
            view["dependency"] = after_tasks.evaluate(db, task)
        # Make it a workflow: the menu offer on a repeating task, and the drafting task's
        # verdict, cost comparison and switch (rem_task_workflow).
        from gofer.ui import rem_task_workflow

        view.update(rem_task_workflow.views(db, task, self.path.parent))
        return view

    def conversation(self, limit: int = CHAT_WINDOW) -> dict[str, Any]:
        """The newest ``limit`` chat messages, oldest first, and what Rem holds back.

        Only that window is read, newest first by ``seq``, however long the chat is.
        ``earlier`` counts the stored messages before it; ``page`` reads them. Legacy
        duplicate notices are left out and replies carry their ``referenced`` preview,
        looked up by ID when the message they answer is older than the window.
        """
        with self.read() as db:
            rows = db.execute(
                f"SELECT seq, body, {rem_chat_replies.VISIBLE} FROM messages "
                "ORDER BY seq DESC LIMIT ?",
                (max(0, limit),),
            ).fetchall()
            messages = [json.loads(body) for _, body, visible in reversed(rows) if visible]
            # Counting reads only the sequence index, never the message bodies.
            earlier = int(
                db.execute(
                    "SELECT COUNT(*) FROM messages WHERE seq < ?",
                    (rows[-1][0] if rows else 2**63 - 1,),
                ).fetchone()[0]
            )
            for message in messages:
                # A failed reply's diagnostic (the decision that failed) stays in this
                # database for tracing; the apps and Rem's own prompts never need it.
                message.pop("diagnostic", None)
            conversation = self.setting(db, "conversation")
            waiting = [
                {**item, "role": "user", "request_id": item["id"], "waiting": True}
                for item in conversation.get("waiting") or []
            ]
            for item in waiting:
                # A reply Rem hasn't read yet already shows with the replies it joins.
                root = rem_chat_replies.root_for_new(db, item, None, None)
                if root:
                    item["reply_root"] = root
            known = referenced_messages(db, [*messages, *waiting])
            current_cards(db, messages)
            lanes = {
                str(item["id"]): {
                    key: lane.get(key)
                    for key in (
                        "turn_state",
                        "turn_label",
                        "pending",
                        "processed",
                        "acting_on",
                        "draft_reply",
                        "draft_attempt",
                    )
                }
                for item in rems.added(db, self)
                if (lane := self.setting(db, rems.scoped("conversation", str(item["id"]))))
            }
            return {
                # Waiting messages are listed below, once.
                # read_due_at only counts down while Rem waits to read (rem_unread).
                "conversation": {
                    **{
                        k: v
                        for k, v in conversation.items()
                        if k != "waiting"
                        and (k != "read_due_at" or conversation.get("turn_state") == "waiting")
                    },
                    # Each added Rem's own reply, beside the default Rem's (rem_routing).
                    "lanes": lanes,
                    # Each Rem's replies to batches read while its first reply ran, oldest
                    # first, each with its rem_id and its own Cancel (rem_reply_slots).
                    "other_replies": rem_reply_slots.shown(rem_reply_slots.every(db, None)),
                },
                "messages": with_references(messages, known),
                "earlier": earlier,
                # Every Rem's name and picture, and removed Rems' kept ones.
                "rems": rems.everyone(db, self),
                "rems_former": rems.former(db, self),
                # Messages sent while Rem was replying. They join messages when Rem
                # starts on them, so Rem's history never holds one it hasn't reached.
                "waiting": with_references(waiting, known),
                # The groups of replies, newest activity first (rem_chat_replies).
                "conversation_threads": self.conversation_threads(db),
            }

    def _thread_marks(self, db: sqlite3.Connection) -> dict[str, Any]:
        return self.setting(db, rem_chat_replies.THREADS_SETTING) or rem_chat_replies.start_threads(
            db
        )

    def conversation_threads(self, db: sqlite3.Connection) -> list[dict[str, Any]]:
        return rem_chat_replies.conversation_threads(
            db, self._thread_marks(db), self._conversation_summaries
        )

    def search_conversations(
        self, query: str, *, mine: bool, rem_id: str, before: int | None, limit: int = 30
    ) -> dict[str, Any]:
        with self.read() as db:
            return rem_chat_replies.search_conversations(
                db,
                self._thread_marks(db),
                query,
                index=self._conversation_search,
                mine=mine,
                rem_id=rem_id,
                before=before,
                limit=limit,
            )

    def mark_conversation_threads_read(self, reads: Any) -> None:
        """Save one set of read marks. Each client lists the threads after this commits."""
        with self.connect() as db:
            changed = rem_chat_replies.read_threads(db, self._thread_marks(db), reads)
            self.set_setting(db, rem_chat_replies.THREADS_SETTING, changed)

    def change_conversation_thread(self, root: str, change: dict[str, Any]) -> dict[str, Any]:
        """Pin, rename or mark read one conversation thread (``rem_chat_replies.change_thread``).

        Returns the thread as the side pane lists it. Raises ``KeyError`` when [root] starts
        no thread, ``ValueError`` for a change it can't make.
        """
        if not isinstance(root, str) or not 0 < len(root) <= 128:
            raise ValueError("Name a conversation thread by its first message's ID")
        with self.connect() as db:
            saved = self._thread_marks(db)
            changed = rem_chat_replies.change_thread(db, saved, root, change)
            listed = rem_chat_replies.conversation_threads(
                db, changed, self._conversation_summaries
            )
            if changed != saved:
                self.set_setting(db, rem_chat_replies.THREADS_SETTING, changed)
        return next(
            (item for item in listed if item["id"] == root),
            {"id": root, **(changed["threads"].get(root) or {})},
        )

    def find_message(self, identity: str, *, waiting: bool = False) -> dict[str, Any] | None:
        """One chat message by ID, as stored, or ``None``.

        With ``waiting``, a message sent while Rem was replying counts too, shaped as
        ``conversation()`` lists it. The whole chat is never read.
        """
        with self.read() as db:
            row = db.execute("SELECT body FROM messages WHERE id=?", (identity,)).fetchone()
            if row is not None:
                message = cast(dict[str, Any], json.loads(row[0]))
                message.pop("diagnostic", None)
                return message
            if not waiting:
                return None
            held = self.setting(db, "conversation").get("waiting") or []
        item = next((m for m in held if isinstance(m, dict) and m.get("id") == identity), None)
        if item is None:
            return None
        return {**item, "role": "user", "request_id": item["id"], "waiting": True}

    def group_replies(self, root: str, *, roles: tuple[str, ...] = ()) -> list[dict[str, Any]]:
        """The stored replies in the group [root] starts, oldest first, optionally only
        from ``roles``. An indexed read; the rest of the chat is never read."""
        with self.read() as db:
            rows = db.execute(
                "SELECT body FROM messages WHERE json_extract(body, '$.reply_root')=? ORDER BY seq",
                (root,),
            ).fetchall()
        replies = []
        for (body,) in rows:
            message = cast(dict[str, Any], json.loads(body))
            if roles and message.get("role") not in roles:
                continue
            message.pop("diagnostic", None)
            replies.append(message)
        return replies

    def tail(self, limit: int, *, roles: tuple[str, ...] = ()) -> list[dict[str, Any]]:
        """The newest ``limit`` stored messages, oldest first, optionally only from ``roles``.

        A plain read for callers that need the end of the chat, not what the apps show:
        no task-card states and no reply previews. Legacy duplicate notices stay out.
        """
        query = "SELECT body FROM messages"
        params: list[Any] = []
        if roles:
            query += " WHERE json_extract(body, '$.role') IN (" + ",".join("?" * len(roles)) + ")"
            params.extend(roles)
        with self.read() as db:
            rows = db.execute(
                query + " ORDER BY seq DESC LIMIT ?", (*params, max(0, limit))
            ).fetchall()
        messages = [json.loads(row[0]) for row in reversed(rows)]
        for message in messages:
            message.pop("diagnostic", None)
        hidden = hidden_messages(messages)
        return [m for m in messages if m["id"] not in hidden]

    def latest_card_task(self, tasks: AbstractSet[str]) -> str | None:
        """The task of the newest chat message whose card is for one of ``tasks``.

        Reads back from the newest message and stops at the first match.
        """
        if not tasks:
            return None
        with self.read() as db:
            for (task,) in db.execute(
                "SELECT json_extract(body, '$.work.task_id') FROM messages "
                "WHERE json_extract(body, '$.work.task_id') IS NOT NULL ORDER BY seq DESC"
            ):
                if task in tasks:
                    return str(task)
        return None

    def messages_after(self, after: int, limit: int = 300) -> dict[str, Any]:
        """Conversation messages stored after sequence ``after``, oldest first, for phone alerts.

        ``seq`` never changes once a message is stored, so it is the phone's cursor; ``last``
        is the last position read. Legacy duplicate notices are left out, as in
        ``conversation()``. Also returns the latest question asked at or before ``after`` and,
        for task updates, the message that started each task, so the caller can tell which
        requests were its own.
        """
        with self.read() as db:
            latest = int(db.execute("SELECT COALESCE(MAX(seq), 0) FROM messages").fetchone()[0])
            rows = db.execute(
                "SELECT seq, body FROM messages WHERE seq > ? ORDER BY seq LIMIT ?", (after, limit)
            ).fetchall()
            asked = db.execute(
                "SELECT id FROM messages WHERE seq <= ? AND json_extract(body, '$.role') = 'user' "
                "ORDER BY seq DESC LIMIT 1",
                (after,),
            ).fetchone()
            messages = [{**json.loads(body), "seq": int(seq)} for seq, body in rows]
            last = messages[-1]["seq"] if messages else after
            hidden = hidden_messages(messages)
            messages = [m for m in messages if m["id"] not in hidden]
            sources: dict[str, str | None] = {}
            for message in messages:
                task = (message.get("work") or {}).get("task_id")
                if message.get("kind") != "task_update" or not task or task in sources:
                    continue
                row = db.execute("SELECT body FROM tasks WHERE id=?", (task,)).fetchone()
                context = (json.loads(row[0]).get("delegation_context") or {}) if row else {}
                sources[task] = context.get("source_message_id")
        return {
            "latest": latest,
            "last": last,
            "messages": messages,
            "asked": asked[0] if asked else None,
            "sources": sources,
        }

    def search(self, query: Any, *, before: int | None = None, limit: int = 50) -> dict[str, Any]:
        """Messages in the whole saved chat matching ``query``; see ``rem_chat_search``."""
        from gofer.ui.rem_chat_search import search_messages

        with self.read() as db:
            return search_messages(db, query, before=before, limit=limit)

    def page(self, before: str, *, through: str | None = None, limit: int = 40) -> dict[str, Any]:
        """Messages stored just before message ``before``, oldest first, for earlier chat history.

        Both apps page back through Rem's chat with it: the phone's ``rem.history`` and
        the desktop's GET /api/rem/history.

        With ``through``, the page reaches back to that message and ``LEAD_IN`` more, so a
        search result opens with what led up to it, up to ``MAX_PAGE`` messages. ``earlier``
        counts the messages still before the page. Legacy duplicate notices are left out,
        as in ``conversation()``, and replies carry their ``referenced`` preview.
        Raises ``KeyError`` for a message that is no longer stored, such as after a clear.
        """
        with self.read() as db:
            start = db.execute("SELECT seq FROM messages WHERE id=?", (before,)).fetchone()
            if start is None:
                raise KeyError(before)
            count = max(1, min(limit, MAX_PAGE))
            if through:
                target = db.execute("SELECT seq FROM messages WHERE id=?", (through,)).fetchone()
                if target is None:
                    raise KeyError(through)
                between = db.execute(
                    "SELECT COUNT(*) FROM messages WHERE seq >= ? AND seq < ?",
                    (target[0], start[0]),
                ).fetchone()[0]
                count = max(count, min(int(between) + LEAD_IN, MAX_PAGE))
            rows = db.execute(
                f"SELECT seq, body, {rem_chat_replies.VISIBLE} FROM messages "
                "WHERE seq < ? ORDER BY seq DESC LIMIT ?",
                (start[0], count),
            ).fetchall()
            messages = [json.loads(body) for _, body, visible in reversed(rows) if visible]
            oldest = rows[-1][0] if rows else start[0]
            earlier = int(
                db.execute("SELECT COUNT(*) FROM messages WHERE seq < ?", (oldest,)).fetchone()[0]
            )
            known = referenced_messages(db, messages)
            current_cards(db, messages)
        for message in messages:
            message.pop("diagnostic", None)
        return {
            "messages": with_references(messages, known),
            "earlier": earlier,
        }

    def reply_extras(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The roots and replies of the groups [messages] touch, from outside them.

        Sent with the chat window and each earlier page (``rem_chat_replies.extras``), as
        the chat shows them: current task cards and reply previews.
        """
        with self.read() as db:
            found = rem_chat_replies.extras(db, messages)
            rem_chat_replies.reply_positions(db, [*messages, *found])
            if not found:
                return []
            known = referenced_messages(db, found)
            current_cards(db, found)
        return with_references(found, known)

    def conversation_thread(
        self, root: str, *, before: str = "", limit: int = -1
    ) -> list[dict[str, Any]]:
        """A conversation's first message followed by up to limit replies, oldest first.

        A page ends just before a reply in this same conversation. The unpaged store
        read keeps its original meaning. The apps always request a bounded page.
        """
        with self.read() as db:
            row = db.execute(
                f"SELECT body FROM messages WHERE id=? AND {rem_chat_replies.VISIBLE}", (root,)
            ).fetchone()
            if row is None:
                raise KeyError(root)
            end = 2**63 - 1
            if before:
                cursor = db.execute(
                    "SELECT seq FROM messages WHERE id=? AND json_extract(body, '$.reply_root')=? "
                    f"AND {rem_chat_replies.VISIBLE}",
                    (before, root),
                ).fetchone()
                if cursor is None:
                    raise KeyError(before)
                end = cursor[0]
            replies = db.execute(
                "SELECT body FROM messages WHERE json_extract(body, '$.reply_root')=? "
                f"AND {rem_chat_replies.VISIBLE} AND seq < ? ORDER BY seq DESC LIMIT ?",
                (root, end, limit),
            ).fetchall()
            messages = [json.loads(row[0]), *(json.loads(body) for (body,) in reversed(replies))]
            for message in messages:
                message.pop("diagnostic", None)
            if limit > 0:
                rem_chat_replies.reply_positions(db, messages[1:])
            known = referenced_messages(db, messages)
            current_cards(db, messages)
        return with_references(messages, known)

    def conversation_page(
        self, root: str, before: str = "", *, count_earlier: bool = False
    ) -> dict[str, Any]:
        """The next page of this thread alone, shared by desktop and phone."""
        messages = self.conversation_thread(root, before=before, limit=rem_chat_replies.REPLY_PAGE)
        more = len(messages) > 1 and bool(messages[1]["previous_reply_seq"])
        page = {"messages": messages, "has_more": more}
        if count_earlier and more:
            # Phones with name search use this count to offer the next page.
            with self.read() as db:
                page["earlier"] = db.execute(
                    "SELECT count(*) FROM messages WHERE json_extract(body, '$.reply_root')=? "
                    f"AND {rem_chat_replies.VISIBLE} AND seq < ?",
                    (root, messages[1]["reply_seq"]),
                ).fetchone()[0]
        return page

    def transcript(self, identity: str, limit: int = 600) -> list[dict[str, Any]]:
        """A task thread's latest transcript entries, oldest first."""
        if not identity:
            return []
        with self.read() as db:
            rows = db.execute(
                "SELECT body FROM thread_messages WHERE thread=? ORDER BY seq DESC LIMIT ?",
                (identity, limit),
            ).fetchall()
        return [with_author(json.loads(row[0])) for row in reversed(rows)]

    def thread_ids(self) -> list[str]:
        with self.read() as db:
            return [row[0] for row in db.execute("SELECT id FROM threads")]

    def tasks(self, *, summary: bool = False) -> list[dict[str, Any]]:
        """Tasks with their recent runs; ``summary`` leaves out ``RUN_INTERNALS``."""
        with self.read() as db:
            return self._task_views(db, summary=summary)

    def recent_task_titles(self, limit: int) -> list[str]:
        """The titles of the ``limit`` tasks changed last, newest first.

        Reads no runs: on a store with 2,375 tasks, sorting the views ``tasks`` builds for
        the same titles took about 1.8 s of CPU, and voice tidying waited for it each round.
        """
        with self.read() as db:
            rows = db.execute(
                "SELECT json_extract(body,'$.title') FROM tasks "
                "WHERE COALESCE(json_extract(body,'$.deleted_at'),'')='' "
                "ORDER BY COALESCE(NULLIF(json_extract(body,'$.updated_at'),''),"
                "json_extract(body,'$.created_at'),'') DESC, rowid LIMIT ?",
                (max(0, limit),),
            ).fetchall()
        return [str(title) for (title,) in rows if title]

    def _task_views(self, db: sqlite3.Connection, *, summary: bool) -> list[dict[str, Any]]:
        return [
            self.task_view(db, task, summary=summary)
            for row in db.execute("SELECT body FROM tasks")
            if not (task := json.loads(row[0])).get("deleted_at")
        ]

    @staticmethod
    def _counts(db: sqlite3.Connection) -> dict[str, int]:
        return {name: int(counter) for name, counter in db.execute("SELECT * FROM changes")}

    def change_counts(self) -> dict[str, int]:
        """How many writes task lists (``tasks``) and board tickets (``tickets``) have seen.

        SQLite triggers count them (``_change_triggers``). Equal counts mean nothing a
        task list shows was written since, apart from what depends on the time.
        """
        with self.read() as db:
            return self._counts(db)

    def task_list(self) -> tuple[int, list[dict[str, Any]]]:
        """Every task's summary view for lists, without its prompt, and the ``tasks`` count.

        Both come from one snapshot, so the count names exactly the rows that were read.
        """
        with self.read() as db:
            counter = self._counts(db)["tasks"]
            views = self._task_views(db, summary=True)
        for view in views:
            view.pop("prompt", None)
        return counter, views

    def task_detail(self, identity: str, *, summary: bool = False) -> dict[str, Any]:
        """One task's view with its prompt; KeyError when it doesn't exist or was deleted."""
        with self.read() as db:
            task = self.get(db, "tasks", identity)
            if task.get("deleted_at"):
                raise KeyError(identity)
            return self.task_view(db, task, summary=summary)

    def cleanup(
        self,
        clock: datetime,
        *,
        busy_runs: AbstractSet[str] = frozenset(),
        busy_threads: AbstractSet[str] = frozenset(),
    ) -> list[str]:
        """Remove finished one-time tasks once their retention ends; return removed thread IDs.

        The task, its revisions, runs, work threads, transcripts, receipts and
        events go. Conversation messages keep their links to the task and thread.
        Runs or threads a worker still holds, and results not yet delivered, wait.

        Finding those tasks, their work threads and the receipts and events that
        mention them reads whole tables, so it uses a read snapshot that never makes
        writes wait. Each task found is checked again by key and removed in a short
        write of its own that deletes only the rows the snapshot found. A row written
        after the snapshot that mentions the task stays until the next pass.
        """

        def expired(db: sqlite3.Connection, task: dict[str, Any], *, summary: bool) -> bool:
            kept = retention(self.task_view(db, task, summary=summary))
            due = stored_instant(kept["cleanup_at"])
            return not kept["listed"] and due is not None and due <= clock

        with self.read() as db:
            # Summaries keep every field retention reads and leave the large ones out.
            tasks = [json.loads(row[0]) for row in db.execute("SELECT body FROM tasks").fetchall()]
            found = [task["id"] for task in tasks if expired(db, task, summary=True)]
            plans = [plan for task_id in found if (plan := self._cleanup_plan(db, task_id))]
            self._cleanup_mentions(db, plans)
        removed: list[str] = []
        for plan in plans:
            with self.connect() as db:
                row = db.execute("SELECT body FROM tasks WHERE id=?", (plan.task,)).fetchone()
                if row is None:
                    continue
                task = json.loads(row[0])
                if not expired(db, task, summary=False):
                    continue
                runs = [
                    json.loads(r[0])
                    for r in db.execute(
                        "SELECT body FROM runs WHERE task=? ORDER BY " + NEWEST_RUN, (task["id"],)
                    )
                ]
                run_ids = sorted(r["id"] for r in runs)
                threads = plan.threads
                # A run added since the snapshot may have a thread it didn't see: the
                # next pass looks again.
                if run_ids != plan.runs or not {r["thread_id"] for r in runs} <= set(threads):
                    continue
                marks = ",".join("?" * len(run_ids))
                if (
                    any(r["state"] in ACTIVE for r in runs)
                    or not busy_runs.isdisjoint(run_ids)
                    or not busy_threads.isdisjoint(threads)
                    or db.execute(
                        f"SELECT 1 FROM outbox WHERE run IN ({marks})", run_ids
                    ).fetchone()
                ):
                    continue
                shared = ",".join("?" * len(threads))
                db.execute(f"DELETE FROM thread_messages WHERE thread IN ({shared})", threads)
                db.execute(f"DELETE FROM threads WHERE id IN ({shared})", threads)
                # Chat cards read their run's state when served. The run is going, so
                # each card keeps its final state; otherwise it would fall back to the
                # "Started" snapshot and show finished work as waiting to start.
                for index, run in enumerate(runs):
                    # Cards from before the first run keep the newest result too.
                    db.execute(
                        "UPDATE messages SET body=json_set(body, '$.work.state', ?, "
                        "'$.work.needs_user', json(?), '$.work.step', ?) "
                        "WHERE json_extract(body, '$.work.run_id')=? "
                        "OR (json_extract(body, '$.work.task_id')=? "
                        "AND coalesce(json_extract(body, '$.work.run_id'), '')='')",
                        (
                            run["state"],
                            "true" if run.get("needs_user") else "false",
                            progress_step(run),
                            run["id"],
                            task["id"] if index == 0 else None,
                        ),
                    )
                db.execute(f"DELETE FROM runs WHERE id IN ({marks})", run_ids)
                db.execute(f"DELETE FROM run_internals WHERE id IN ({marks})", run_ids)
                db.execute("DELETE FROM revisions WHERE task=?", (task["id"],))
                db.execute("DELETE FROM tasks WHERE id=?", (task["id"],))
                # Saved command results and activity entries copy the task's recipe and runs.
                # A receipt's rowid can be reused, so its ID must still match too.
                db.executemany("DELETE FROM receipts WHERE rowid=? AND id IS ?", plan.receipts)
                db.executemany("DELETE FROM events WHERE seq=?", [(s,) for s in plan.events])
                self.event(db, "task.cleaned", {"task_id": task["id"]})
                removed.extend(threads)
        return removed

    @staticmethod
    def _cleanup_plan(db: sqlite3.Connection, task_id: str) -> CleanupPlan | None:
        """What removing an expired task deletes, read from ``cleanup``'s snapshot.

        None when another task's run uses one of its threads: that never happens, but
        such a thread is never deleted.
        """
        runs = [
            json.loads(r[0]) for r in db.execute("SELECT body FROM runs WHERE task=?", (task_id,))
        ]
        run_ids = sorted(r["id"] for r in runs)
        marks = ",".join("?" * len(run_ids))
        threads = sorted(
            {r["thread_id"] for r in runs}
            | {
                t[0]
                for t in db.execute(
                    "SELECT id FROM threads WHERE json_extract(body, '$.managedRunId') "
                    f"IN ({marks})",
                    run_ids,
                )
            }
        )
        shared = ",".join("?" * len(threads))
        if db.execute(
            f"SELECT 1 FROM runs WHERE task!=? AND json_extract(body, '$.thread_id') IN ({shared})",
            (task_id, *threads),
        ).fetchone():
            return None
        return CleanupPlan(task_id, run_ids, threads)

    @staticmethod
    def _cleanup_mentions(db: sqlite3.Connection, plans: list[CleanupPlan]) -> None:
        """Add the receipts and events that mention each plan's task, runs or threads.

        One pass over each table finds the rows that mention any of them; only those
        few rows are then matched to their tasks.
        """
        # An empty ID would match every row.
        named = {plan.task: [i for i in plan.identities() if i] for plan in plans}
        identities = sorted({i for ids in named.values() for i in ids})
        if not identities:
            return
        for table in ("receipts", "events"):
            key = "id" if table == "receipts" else "seq"
            rows = db.execute(
                f"SELECT rowid, {key}, body FROM {table} WHERE EXISTS "
                f"(SELECT 1 FROM json_each(?) WHERE instr({table}.body, value) > 0)",
                (json.dumps(identities),),
            ).fetchall()
            for plan in plans:
                for rowid, identity, body in rows:
                    if any(i in body for i in named[plan.task]):
                        if table == "receipts":
                            plan.receipts.append((rowid, identity))
                        else:
                            plan.events.append(identity)

    def mutate_task(
        self,
        identity: str,
        payload: dict[str, Any],
        action: str,
        *,
        context: dict[str, Any] | None = None,
        db: sqlite3.Connection | None = None,
    ) -> dict[str, Any]:
        def operation(db: sqlite3.Connection) -> dict[str, Any]:
            task = self.get(db, "tasks", identity)
            if task.get("deleted_at"):
                raise KeyError(identity)
            config = self.setting(db, "config")
            if action == "run":
                previous = db.execute(
                    "SELECT body FROM runs WHERE task=? ORDER BY " + NEWEST_RUN + " LIMIT 1",
                    (identity,),
                ).fetchone()
                # Whole: a resume or retried review refreshes the run's saved config.
                old_run = with_internals(db, json.loads(previous[0])) if previous else {}
                run = (
                    # Run on a paused task picks the paused run back up in its thread.
                    self.resume_paused(db, old_run, config, by="user")
                    if old_run.get("state") == PAUSED
                    else self.queue_review(db, old_run, config)
                    if self.interrupted_review(old_run)
                    and old_run["recipe"].get("revision") == task["revision"]
                    else self.add_run(db, task, f"manual:{payload['request_id']}", config)
                )
                if after_tasks.pending(task):
                    # Starting it by hand settles the start condition for good.
                    after_tasks.release(task, "started_by_user", run["id"])
                    self.put(db, "tasks", task)
                    self.event(db, "task.after_released", {"task_id": identity})
                return {"task": self.task_view(db, task), "run": run}
            if action == "edit":
                if payload.get("expected_revision") != task["revision"]:
                    raise RemConflict("This task changed; reload before saving")
                allowed = set(Recipe.model_fields) | {
                    "request_id",
                    "expected_revision",
                    "apply_to",
                    "enabled",
                    "rem_id",
                }
                if set(payload) - allowed:
                    raise ValueError("Unknown task fields")
                if payload.get("apply_to", "current_and_future") not in {
                    "current_and_future",
                    "future",
                }:
                    raise ValueError("Invalid apply_to")
                fields = {
                    k: payload.get(k, task.get(k))
                    for k in Recipe.model_fields
                    if k in payload or k in task
                }
                task.update(
                    Recipe.model_validate(fields, context=saved_schedule(task)).model_dump()
                )
                if "prompt" in payload:
                    # An edited goal replaces any follow-ups folded into the old one.
                    task.pop("base_prompt", None)
                    task.pop("follow_ups", None)
                if context:
                    task["delegation_context"] = context
                if "rem_id" in payload:
                    # The Rem that owns it from its next run: its models, accounts and name.
                    owner = rems.task_owner(db, self, payload["rem_id"])
                    task.pop("rem_id", None)
                    task.update(owner)
                if "enabled" in payload:
                    if not isinstance(payload["enabled"], bool):
                        raise ValueError("enabled must be boolean")
                    task["enabled"] = payload["enabled"]
                    task["state"] = "enabled" if task["enabled"] else "paused"
                conditions = {"after", "after_running", "after_self_work"} & set(payload)
                if conditions:
                    if task.get("after_started"):
                        raise RemConflict(
                            "This task already started, so what it waits for is fixed"
                        )
                    if (
                        not after_tasks.pending(task)
                        and db.execute("SELECT 1 FROM runs WHERE task=?", (identity,)).fetchone()
                    ):
                        raise RemConflict("This task already ran, so it can't wait for another")
                    clock = datetime.now(UTC)
                    if "after" in payload:
                        task["prerequisites"] = after_tasks.resolve(
                            db, identity, task["after"], clock
                        )
                    if {"after_running", "after_self_work"} & conditions:
                        # Re-pinned now: "what's running" means what runs at this change.
                        task.pop("waits_for", None)
                        waits = after_tasks.conditions(db, task, clock)
                        if waits:
                            task["waits_for"] = waits
                if (
                    "schedule" in payload
                    or payload.get("enabled") is True
                    or (conditions and not after_tasks.pending(task))
                ):
                    task["schedule_revision"] += 1
                    task["next_occurrence_at"] = Schedule.saved(task["schedule"]).next(
                        datetime.now(UTC), initial=True
                    )
                if after_tasks.pending(task):
                    task["next_occurrence_at"] = None
            elif action == "pause":
                if not isinstance(payload.get("cancel_current", False), bool):
                    raise ValueError("cancel_current must be boolean")
                task.update(enabled=False, state="paused")
            elif action == "delete":
                task.update(enabled=False, state="deleted", deleted_at=now())
            else:
                raise ValueError("Unknown task action")
            task["revision"] += 1
            self.put(db, "tasks", task)
            db.execute(
                "INSERT INTO revisions VALUES(?,?,?)", (identity, task["revision"], encode(task))
            )
            for row in db.execute("SELECT body FROM runs WHERE task=?", (identity,)).fetchall():
                run = json.loads(row[0])
                if run["state"] not in ACTIVE:
                    continue
                stop = action == "delete" or (action == "pause" and payload.get("cancel_current"))
                update = (
                    action == "edit"
                    and payload.get("apply_to") != "future"
                    and any(
                        key in payload
                        for key in (
                            "prompt",
                            "type",
                            "project_dir",
                            "acceptance_criteria",
                            "execution_mode",
                            "conversation_turns",
                        )
                    )
                )
                if stop or update:
                    run["epoch"] += 1
                    run["state"] = "cancelling" if stop else run["state"]
                    if update:
                        run["pending_recipe"] = task
                        run["criteria"] = [
                            {"id": c["id"], "result": "unknown"}
                            for c in task["acceptance_criteria"]
                        ]
                    self.put(db, "runs", run)
                elif action == "edit" and "project_dir" in payload:
                    # Saved for future runs only: this run keeps its own project.
                    run["project_revision"] = task["revision"]
                    self.put(db, "runs", run)
            return {"task": self.task_view(db, task)}

        return self.command(f"task.{action}:{identity}", payload, operation, db=db)

    def edited_project(
        self, db: sqlite3.Connection, run: dict[str, Any], task: dict[str, Any]
    ) -> str | None:
        """The project its task was given after a stopped run took its own, or None.

        A run works from the recipe it started with. An edit of the task reaches a running
        run but not a stopped one, which would otherwise continue in the old folder, or be
        refused for it, although the task's settings show the new project.
        """
        current = task.get("project_dir")
        if not current or current == run["recipe"].get("project_dir"):
            return None
        since = run.get("project_revision") or run["recipe"].get("revision")
        row = db.execute(
            "SELECT json_extract(body, '$.project_dir') FROM revisions WHERE task=? AND revision=?",
            (task["id"], since),
        ).fetchone()
        return str(current) if row and row[0] != current else None

    def start_in_project(self, db: sqlite3.Connection, run: dict[str, Any], previous: Any) -> None:
        """Give a run whose project changed from ``previous`` a new thread in the new one.

        A worktree and the branches noted at its start stay with it only within one
        repository; its branch keeps the work either way.
        """
        repository = repository_folder(previous) if previous else None
        if repository is None or repository != repository_folder(
            run["recipe"].get("project_dir") or ""
        ):
            for key in (
                "worktree",
                "worktree_failed",
                "worktree_removed_from",
                "worktree_setup",
                "branch_tips",
                "landing_branch",
                "landing_off",
            ):
                run.pop(key, None)
        run["thread_id"] = str(uuid4())
        run.pop("verification_thread_id", None)
        self.provision_thread(db, run, "execute")

    @staticmethod
    def interrupted_review(run: dict[str, Any]) -> bool:
        """Whether a review stopped partway, so rechecking the saved result can finish it.

        A run that blocked because its repairs were used up finished its review: the
        findings are its result, and reviewing the same work again can't change them.
        """
        return bool(
            run.get("state") in {"blocked", "cancelled"}
            and run.get("worker_result")
            and run.get("verification_thread_id")
            and run.get("blocked_phase", "verifying") == "verifying"
            and not run.get("repairs_used_up")
        )

    def self_work_key(self, db: sqlite3.Connection, run: dict[str, Any]) -> str:
        """The self-work state that tracks ``run``'s passes.

        A removed Rem's self-work no longer reconciles, and its objectives and tasks went
        to the default Rem (``rems.remove``), so a retry of its research reports there.
        """
        owner = rems.of(run)
        if owner not in rems.ids(db, self):
            owner = rems.DEFAULT_ID
        return rems.scoped("self_work_state", owner)

    def has_self_work_pass(self, db: sqlite3.Connection, run: dict[str, Any]) -> bool:
        """Whether a Rem will post the outcome when it reconciles its passes."""
        state = self.setting(db, self.self_work_key(db, run))
        return any(matches_self_work_pass(run, record) for record in state.get("passes") or [])

    def restore_self_work_pass(self, db: sqlite3.Connection, run: dict[str, Any]) -> None:
        """Return a retried run to its Rem's list of passes in the same write as the retry."""
        record = run.pop("self_work_pass", None)
        if not record or not matches_self_work_pass(run, record):
            return
        key = self.self_work_key(db, run)
        state = self.setting(db, key)
        state.setdefault("passes", []).append(record)
        self.set_setting(db, key, state)

    def refuse_busy_task(self, db: sqlite3.Connection, run: dict[str, Any]) -> None:
        """Refuse to restart ``run`` while another run of its task is active or uncertain."""
        busy = db.execute(
            "SELECT id FROM runs WHERE task=? AND id!=? AND state IN "
            f"({','.join('?' * len(BLOCKS_NEW_RUN))})",
            (run["task_id"], run["id"], *sorted(BLOCKS_NEW_RUN)),
        ).fetchone()
        if busy:
            raise RemConflict("This task already has an active or uncertain run")

    def queue_review(
        self, db: sqlite3.Connection, run: dict[str, Any], config: dict[str, Any]
    ) -> dict[str, Any]:
        self.refuse_busy_task(db, run)
        begin_cycle(run, "review", config=config)
        self.restore_self_work_pass(db, run)
        self.put(db, "runs", run)
        self.event(db, "run.review_retried", {"run_id": run["id"]})
        return run

    def mutate_run(
        self,
        identity: str,
        payload: dict[str, Any],
        action: str,
        *,
        db: sqlite3.Connection | None = None,
    ) -> dict[str, Any]:
        def operation(db: sqlite3.Connection) -> dict[str, Any]:
            run = self.get(db, "runs", identity)
            if action == "cancel":
                if run["state"] in ACTIVE or run["state"] == PAUSED:
                    # Stopping wins over a pause still settling, and ends a paused run.
                    run.pop("pausing", None)
                    run.update(state="cancelling", epoch=run["epoch"] + 1)
            elif action == "pause":
                self.request_pause(run, by="user")
            elif action == "acknowledge":
                if run["state"] not in NEEDS_ATTENTION:
                    raise RemConflict("Only an attention item can be dismissed")
                run["acknowledged"] = True
            else:
                raise ValueError("Unknown run action")
            self.put(db, "runs", run)
            return {"run": run}

        return self.command(f"run.{action}:{identity}", payload, operation, db=db)

    def dismiss_updates(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Dismiss every task update at once, as Dismiss on each would.

        Each update's run is marked ``acknowledged`` and nothing else changes: no task or
        run is stopped, deleted or edited. A one-time task whose update is dismissed then
        leaves task lists like it does after a single Dismiss (``retention``). Runs still
        waiting for the user's answer and held tasks are left as they are and counted in
        ``needs_you``. ``run_ids``, when given, limits this to the updates the caller
        showed, so one that arrives after the user pressed the button stays.
        """
        shown = payload.get("run_ids")
        if shown is not None and (
            not isinstance(shown, list)
            or len(shown) > 1000
            or not all(isinstance(item, str) and 0 < len(item) <= 128 for item in shown)
        ):
            raise ValueError("run_ids must be a list of run IDs")
        only = set(shown) if shown is not None else None

        def operation(db: sqlite3.Connection) -> dict[str, Any]:
            dismissed: list[dict[str, Any]] = []
            needs_you = 0
            # Only a task waiting for others, or one whose newest run needs attention and
            # wasn't dismissed, can be placed by ``attention``. SQLite picks them, so tasks
            # the user already dismissed, old failures under a newer success and deleted
            # tasks are never decoded or viewed while this holds the write lock.
            for row in db.execute(DISMISS_CANDIDATES).fetchall():
                task = json.loads(row[0])
                view = self.task_view(db, task, summary=True)
                kind = attention(view)
                if kind == "needs_you":
                    needs_you += 1
                if kind != "update":
                    continue
                run_id = view["last_run"]["id"]
                if only is not None and run_id not in only:
                    continue
                run = self.get(db, "runs", run_id)
                run["acknowledged"] = True
                self.put(db, "runs", run)
                dismissed.append(
                    {"task_id": task["id"], "run_id": run_id, "title": task.get("title", "")}
                )
            return {"dismissed": dismissed, "count": len(dismissed), "needs_you": needs_you}

        return self.command("runs.dismiss_updates", payload, operation)

    @staticmethod
    def request_pause(run: dict[str, Any], *, by: str, reason: str = "") -> bool:
        """Ask a running run to pause; returns whether this changed anything.

        The run stops like a Stop would: its turn ends and its worker lets go. Instead of
        finishing, it then settles as ``paused`` (``settle_pause``) with its thread, provider
        session and worktree kept. A run already paused, or pausing, stays as it is.
        """
        if run["state"] == PAUSED or run.get("pausing"):
            return False
        if run.get("remote"):
            raise RemConflict(
                "A task running on another computer can be stopped, not paused: its work is there"
            )
        if run["state"] not in ACTIVE or run["state"] == "cancelling":
            raise RemConflict("Only a task that is running or waiting to start can be paused")
        run["pausing"] = {
            "by": by,
            "at": now(),
            "from_state": run["state"],
            "step": progress_step(run),
            "reason": reason[:500],
        }
        run.update(state="cancelling", epoch=run["epoch"] + 1)
        return True

    def settle_pause(self, db: sqlite3.Connection, run: dict[str, Any]) -> dict[str, Any]:
        """Turn a stopped run that was asked to pause into a ``paused`` one.

        ``resume`` records how it picks up again: ``queue`` puts back a run that hadn't
        started, ``review`` checks a finished worker result again, and ``continue`` sends a
        new turn into the same thread. Nothing here releases the run's worktree.
        """
        pausing = run.pop("pausing")
        started = pausing.get("from_state") != "queued"
        resume = (
            "queue"
            if not started
            else "review"
            if run.get("worker_result") and pausing.get("from_state") == "verifying"
            else "continue"
        )
        run.update(
            state=PAUSED,
            paused={**pausing, "resume": resume},
            active_turn_id=None,
            active_thread_id=None,
            waiting_reason=None,
            suggestion=None,
            phase_label=None,
        )
        self.put(db, "runs", run)
        self.event(db, "run.paused", {"run_id": run["id"], "by": pausing.get("by")})
        return run

    def resume_paused(
        self, db: sqlite3.Connection, run: dict[str, Any], config: dict[str, Any], *, by: str
    ) -> dict[str, Any]:
        """Queue a paused run again: the same run, thread and worktree, never a new run."""
        if run["state"] != PAUSED:
            if run["state"] in ACTIVE:
                return run
            raise RemConflict("Only a paused task can be resumed")
        task = self.get(db, "tasks", run["task_id"])
        if task.get("deleted_at"):
            raise RemConflict("This task was deleted")
        paused = run.pop("paused", None) or {}
        note_gap(run, paused.get("at"))
        how = paused.get("resume") or "continue"
        previous = run["recipe"].get("project_dir")
        moved = self.edited_project(db, run, task)
        if moved:
            run["recipe"]["project_dir"] = moved
            run["project_revision"] = task["revision"]
            if how == "review":
                # The result it was reviewing is in the old project.
                how = "continue"
        feedback = str(run.get("review_feedback") or "").strip()
        if how == "queue":
            run.update(state="queued", epoch=run["epoch"] + 1)
        elif how == "review":
            begin_cycle(run, "review", config=config)
            # The review it was in stopped partway; a fresh one starts from the saved result.
            run["reset_review_session"] = True
        else:
            begin_cycle(run, "work", config=config)
            run["follow_up_message"] = RESUME_TEXT + (
                "\nThe review had asked for these changes when it paused:\n" + feedback
                if feedback and paused.get("from_state") == "repairing"
                else ""
            )
        run["resumed"] = {"at": now(), "by": by, "from": how}
        if moved:
            self.start_in_project(db, run, previous)
        self.put(db, "runs", run)
        self.event(db, "run.resumed", {"run_id": run["id"], "by": by})
        return run

    def due(self, clock: datetime) -> None:
        """Start the tasks that are due and the waiting tasks whose prerequisites are met.

        Rem's loop calls this four times a second and almost always nothing is due, so
        the tasks are read on a snapshot and the write lock is taken only when one is
        due or waiting. Those are read again inside the write before anything starts.
        Every task's body is decoded only when the ``tasks`` change count moved or the
        earliest next occurrence was reached since the last full read (``DueRead``);
        otherwise only the tasks that read found waiting are checked again.
        """
        with self.read() as db:
            # Read before the rows, so a write between the two only reads once more.
            counter = self._counts(db)["tasks"]
            last = self._due_read
            if (
                last is not None
                and last.counter == counter
                and (last.earliest is None or clock < last.earliest)
            ):
                found = list(last.waiting)
            else:
                found, waiting = [], []
                earliest: datetime | None = None
                for task_id, body in db.execute("SELECT id, body FROM tasks"):
                    task = json.loads(body)
                    if after_tasks.pending(task):
                        found.append(task_id)
                        waiting.append(task_id)
                        continue
                    at = task.get("next_occurrence_at")
                    if not (task["enabled"] and at):
                        continue
                    when = datetime.fromisoformat(at)
                    if when <= clock:
                        found.append(task_id)
                    # Tasks due now count too: one that fails to start (its write rolls
                    # back, so the count stays) is read again on the next tick.
                    earliest = when if earliest is None else min(earliest, when)
                self._due_read = DueRead(counter, earliest, tuple(waiting))
        if not found:
            return
        with self.connect() as db:
            config = self.setting(db, "config")
            for task_id in found:
                row = db.execute("SELECT body FROM tasks WHERE id=?", (task_id,)).fetchone()
                if row is None:
                    continue
                task = json.loads(row[0])
                if after_tasks.pending(task):
                    self.start_after(db, task, clock, config)
                    continue
                at = task.get("next_occurrence_at")
                if not task["enabled"] or not at or datetime.fromisoformat(at) > clock:
                    continue
                try:
                    schedule = Schedule.saved(task["schedule"])
                except ValueError as exc:
                    # Only this task stops: the other due tasks in this pass still run.
                    logger.warning(
                        "Rem task %s has a schedule that can't be read, so it stopped: %s",
                        task["id"],
                        exc,
                    )
                    task["next_occurrence_at"] = None
                    self.put(db, "tasks", task)
                    continue
                occurrence = f"{task['id']}:{task['schedule_revision']}:{at}"
                run = self.add_run(db, task, occurrence, config, scheduled_for=at)
                # A one-time request for a file at a later time still answers that
                # request; repeating schedules never send files on their own.
                source = (task.get("delegation_context") or {}).get("source_message_id")
                if (
                    task.get("send_files")
                    and task["schedule"].get("kind") == "once"
                    and source
                    and run["occurrence"] == occurrence
                ):
                    run["deliver_files_to"] = source
                    self.put(db, "runs", run)
                task["next_occurrence_at"] = schedule.next(clock)
                self.put(db, "tasks", task)

    def start_after(
        self, db: sqlite3.Connection, task: dict[str, Any], clock: datetime, config: dict[str, Any]
    ) -> None:
        """Start a waiting task once its prerequisites succeeded, or say once why it is held.

        Runs under Rem's lease inside ``due``'s transaction. The run's occurrence is
        fixed per task and the task is marked started in the same commit, so a restart
        or a second backend never starts it twice.
        """
        if not task.get("enabled", True) or task.get("deleted_at"):
            return
        status = after_tasks.evaluate(db, task, clock=clock)
        if status["state"] == "held":
            body, identity = after_tasks.hold_notice(task, status)
            if not db.execute("SELECT 1 FROM messages WHERE id=?", (identity,)).fetchone():
                # A task card with no run yet: "held" alerts like work that needs you.
                self.message(
                    db,
                    body,
                    identity=identity,
                    kind="task_update",
                    work={**self.work_before_run(task), "state": "held", "needs_user": True},
                )
                self.event(db, "task.after_held", {"task_id": task["id"]})
            return
        if status["state"] != "met":
            return
        not_before = (task.get("schedule") or {}).get("at")
        if not_before and datetime.fromisoformat(not_before) > clock:
            return
        occurrence = f"after:{task['id']}"
        run = self.add_run(
            db,
            task,
            occurrence,
            config,
            acknowledgement=after_tasks.started_text(task, status),
        )
        if run["occurrence"] == occurrence and "after_results" not in run:
            run["after_results"] = after_tasks.results(db, status)
            source = (task.get("delegation_context") or {}).get("source_message_id")
            if task.get("send_files") and source:
                run["deliver_files_to"] = source
            self.put(db, "runs", run)
        after_tasks.release(task, "prerequisites", run["id"])
        task["next_occurrence_at"] = None
        self.put(db, "tasks", task)
        self.event(db, "task.after_started", {"task_id": task["id"], "run_id": run["id"]})

    def thread(self, identity: str) -> dict[str, Any]:
        with self.read() as db:
            return self.read_thread(db, identity)

    def read_thread(self, db: sqlite3.Connection, identity: str) -> dict[str, Any]:
        thread = self.get(db, "threads", identity)
        messages = [
            with_author(json.loads(r[0]))
            for r in db.execute(
                "SELECT body FROM thread_messages WHERE thread=? ORDER BY seq", (identity,)
            )
        ]
        run = self.get(db, "runs", thread["managedRunId"])
        return {
            "metadata": thread,
            "messages": messages,
            "running": (
                run["state"] in ACTIVE - {"queued"} and run.get("active_thread_id") == identity
            ),
            "activeTurn": (
                run.get("active_turn_id") if run.get("active_thread_id") == identity else None
            ),
        }

    def thread_runs(self, identity: str) -> list[str]:
        """IDs of the runs whose worker writes the work thread ``identity``."""
        with self.read() as db:
            return [
                str(row[0])
                for row in db.execute(
                    "SELECT id FROM runs WHERE json_valid(body) "
                    "AND json_extract(body, '$.thread_id')=?",
                    (identity,),
                )
            ]

    def append_thread(self, identity: str, message: dict[str, Any]) -> None:
        self.append_threads(identity, [message])

    def append_threads(self, identity: str, messages: list[dict[str, Any]]) -> None:
        """Write a batch of transcript entries in one transaction.

        Rewriting an entry keeps its place. REPLACE would delete and reinsert it
        with a new seq, moving it to the end of what the UI and models read.
        """
        if not messages:
            return
        with self.connect() as db:
            db.executemany(
                "INSERT INTO thread_messages(thread,id,body) VALUES(?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET body=excluded.body",
                [(identity, message["id"], encode(message)) for message in messages],
            )
            # Files a worker's reply links go on its ticket's Evidence while they exist.
            try:
                collect_replies(db, identity, messages, self.path.parent)
            except (sqlite3.Error, ValueError, TypeError, KeyError, OSError):
                logger.exception("TICKET_EVIDENCE_FAILED thread=%s", identity)

    @staticmethod
    def enqueue_outcome(db: sqlite3.Connection, run: dict[str, Any], **outcome: Any) -> str:
        """Record a finished run's chat update for delivery after the state commits."""
        identity = f"finished-{run['id']}-{run['epoch']}"
        db.execute(
            "INSERT OR IGNORE INTO outbox VALUES(?,?,?)",
            (identity, run["id"], encode({"run": run, **outcome})),
        )
        return identity

    def outbox(self) -> list[dict[str, Any]]:
        with self.read() as db:
            return [
                {"id": r["id"], "run_id": r["run"], **json.loads(r["body"])}
                for r in db.execute("SELECT * FROM outbox ORDER BY rowid")
            ]

    def events(self, after: int) -> list[dict[str, Any]]:
        with self.read() as db:
            return [
                dict(r) | {"body": json.loads(r["body"])}
                for r in db.execute(
                    "SELECT * FROM events WHERE seq>? ORDER BY seq LIMIT 500", (after,)
                )
            ]
