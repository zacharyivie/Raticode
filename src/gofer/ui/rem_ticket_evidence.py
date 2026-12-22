"""Each board ticket's Evidence: the files its workers linked in their replies.

A worker's reply that links a file (``[name](</full/path>)``) already shows the file as a
tile under the reply (``file_mentions.linked_files``). The same files are gathered here per
ticket, so the work can be reviewed later from the ticket. App code does it all: nothing is
asked of a model, and the workers' instructions don't change.

A Rem ticket's files come from the work threads of the runs that worked on it. They are
gathered as each reply is saved (``RemHomeStore.append_threads``), while the files still
exist. A run moving its ticket (``SelfWork.reconcile``) and reading a ticket that got
replies since the last time gather them again, which also fills in tickets worked on before
this existed. Those two read the runs and their threads on a read snapshot (``gather_rem``)
and save what they found in a short write (``record_rem``), so Rem's database isn't held
while run records and replies are read. A file is kept once per ticket, by path, with the
newest run, reply and time that linked it. The linked-file rules apply: no web addresses,
folders, symlinks, missing files or protected files. A file deleted later stays listed,
marked missing.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gofer.ui.file_mentions import message_linked_files
from gofer.ui.rem_home_models import now

SCHEMA = """
CREATE TABLE IF NOT EXISTS kanban_evidence(
    ticket TEXT NOT NULL, path TEXT NOT NULL, body TEXT NOT NULL, PRIMARY KEY(ticket, path));
CREATE TABLE IF NOT EXISTS kanban_evidence_marks(ticket TEXT PRIMARY KEY, mark TEXT NOT NULL);
"""
# The board ticket a self-work run was started for, as the run_self_work_ticket index keeps
# it. SQLite uses the index only for this exact expression, so queries use this constant.
RUN_TICKET_ID = "CASE WHEN json_valid(body) THEN json_extract(body, '$.self_work.ticket_id') END"
# The most files one ticket keeps; the oldest go first.
EVIDENCE_FILES = 100
# Thread entries that aren't the worker's replies.
_NOT_REPLIES = ("thought", "memory", "continuation-context")


def rem_address(ticket_id: str) -> str:
    return f"rem:{ticket_id}"


def entry_id(path: str) -> str:
    """A file's ID within its ticket's evidence; the phone sends it back to open the file."""
    return hashlib.sha256(path.encode("utf-8", "surrogatepass")).hexdigest()[:20]


def reply_files(
    message: dict[str, Any], data_dir: Path | None, **source: str
) -> list[dict[str, Any]]:
    """The files one reply links to, as evidence entries naming where they came from."""
    return [
        {
            "id": entry_id(item["path"]),
            "name": item["name"],
            "path": item["path"],
            "href": item["href"],
            "size": item["size"],
            "type": item["type"],
            **source,
        }
        for item in message_linked_files(message, data_dir)
    ]


def _mark(db: sqlite3.Connection, address: str) -> str | None:
    row = db.execute("SELECT mark FROM kanban_evidence_marks WHERE ticket=?", (address,)).fetchone()
    return str(row[0]) if row else None


def _record(
    db: sqlite3.Connection, address: str, found: list[dict[str, Any]], mark: str | None
) -> None:
    """Keep each found file once, with the newest reply that linked it, and note ``mark``.

    With no ``mark``, the ticket is read again in full the next time it changes or opens."""
    for item in found:
        row = db.execute(
            "SELECT body FROM kanban_evidence WHERE ticket=? AND path=?", (address, item["path"])
        ).fetchone()
        if row is not None and str(json.loads(row[0]).get("at") or "") > str(item["at"]):
            continue
        db.execute(
            "INSERT OR REPLACE INTO kanban_evidence VALUES(?,?,?)",
            (address, item["path"], json.dumps(item, sort_keys=True)),
        )
    # The oldest go first once a ticket has more than it keeps.
    db.execute(
        "DELETE FROM kanban_evidence WHERE ticket=? AND path NOT IN ("
        "SELECT path FROM kanban_evidence WHERE ticket=? "
        "ORDER BY json_extract(body,'$.at') DESC LIMIT ?)",
        (address, address, EVIDENCE_FILES),
    )
    if mark is not None:
        db.execute("INSERT OR REPLACE INTO kanban_evidence_marks VALUES(?,?)", (address, mark))


def evidence_files(db: sqlite3.Connection, address: str) -> list[dict[str, Any]]:
    """A ticket's evidence, newest first. A file that is gone or no longer a file is ``missing``."""
    rows = db.execute("SELECT body FROM kanban_evidence WHERE ticket=?", (address,)).fetchall()
    items = sorted((json.loads(r[0]) for r in rows), key=lambda i: str(i.get("at") or ""))
    shown = []
    for item in reversed(items):
        try:
            info = os.lstat(item["path"])
        except (OSError, ValueError):
            info = None
        present = info is not None and stat.S_ISREG(info.st_mode)
        shown.append(
            {
                **item,
                "size": info.st_size if info and present else item["size"],
                "missing": not present,
            }
        )
    return shown


def find_file(db: sqlite3.Connection, address: str, identity: str) -> dict[str, Any] | None:
    """One of a ticket's evidence files by its ID, or None."""
    for row in db.execute("SELECT body FROM kanban_evidence WHERE ticket=?", (address,)):
        item = json.loads(row[0])
        if item.get("id") == identity:
            return dict(item)
    return None


# Rem's tickets ------------------------------------------------------------------------------


def _rem_mark(db: sqlite3.Connection, ticket: dict[str, Any]) -> str:
    """Changes when the ticket's current run or its thread gets a new entry."""
    thread = str(ticket.get("thread_id") or "")
    last = db.execute(
        "SELECT COALESCE(MAX(seq), 0) FROM thread_messages WHERE thread=?", (thread,)
    ).fetchone()[0]
    return f"{ticket.get('run_id') or ''}:{thread}:{last}"


def _named_runs(db: sqlite3.Connection, ticket: dict[str, Any]) -> tuple[set[str], set[str]]:
    """The run and task IDs a ticket itself names: its run now, its claim, and the runs its
    timeline's status entries point to."""
    claim = ticket.get("claim") or {}
    runs = {str(ticket.get("run_id") or ""), str(claim.get("run_id") or "")}
    tasks = {str(ticket.get("task_id") or ""), str(claim.get("task_id") or "")}
    for run_id, task_id in db.execute(
        "SELECT json_extract(body,'$.run_id'), json_extract(body,'$.task_id') "
        "FROM kanban_comments WHERE ticket=?",
        (ticket["id"],),
    ):
        runs.add(str(run_id or ""))
        tasks.add(str(task_id or ""))
    return runs - {""}, tasks - {""}


def _ticket_runs(db: sqlite3.Connection, ticket: dict[str, Any]) -> list[dict[str, Any]]:
    """The runs that worked on a ticket: one per self-work attempt, and the runs it names.

    Every lookup is by key: the runs the ticket and its timeline name, the self-work runs
    started for it (the ``run_self_work_ticket`` index), and the runs of its tasks, which
    hold the follow-ups and review retries that say they worked on it. None reads every
    run's record."""
    identity = ticket["id"]
    named, tasks = _named_runs(db, ticket)
    marks = ",".join("?" * len(named))
    task_marks = ",".join("?" * len(tasks))
    found: dict[str, dict[str, Any]] = {}
    for query, args in (
        (f"SELECT body FROM runs WHERE id IN ({marks})", named),
        (f"SELECT body FROM runs WHERE {RUN_TICKET_ID}=?", {identity}),
        (f"SELECT body FROM runs WHERE task IN ({task_marks})", tasks),
    ):
        if not args:
            continue
        for (body,) in db.execute(query, tuple(args)):
            run = json.loads(body)
            worked = any(
                isinstance(ref, dict)
                and ref.get("ticket_id") == identity
                and ref.get("role") == "worked"
                for ref in run.get("tickets") or []
            )
            if (
                run.get("id") in named
                or (run.get("self_work") or {}).get("ticket_id") == identity
                or worked
            ):
                found[str(run.get("id") or "")] = run
    return list(found.values())


def _run_files(
    db: sqlite3.Connection, run: dict[str, Any], data_dir: Path | None
) -> list[dict[str, Any]]:
    """Files the replies in one run's work thread link to."""
    thread = str(run.get("thread_id") or "")
    if not thread:
        return []
    fallback = str(run.get("finished_at") or run.get("started_at") or now())
    found: list[dict[str, Any]] = []
    for (body,) in db.execute(
        "SELECT body FROM thread_messages WHERE thread=? "
        "AND json_extract(body,'$.role')='assistant' "
        "AND COALESCE(json_extract(body,'$.kind'),'') NOT IN "
        f"({','.join('?' * len(_NOT_REPLIES))}) "
        "ORDER BY seq",
        (thread, *_NOT_REPLIES),
    ):
        message = json.loads(body)
        found += reply_files(
            message,
            data_dir,
            at=str(message.get("completedAt") or message.get("at") or fallback),
            run_id=str(run.get("id") or ""),
            thread_id=thread,
            message_id=str(message.get("id") or ""),
            author="Reviewer" if message.get("worker_role") == "verify" else "Worker",
        )
    return found


def _reply(message: dict[str, Any]) -> bool:
    """Whether a thread entry is a worker's reply that may link a file."""
    text = f"{message.get('body') or ''}{message.get('details') or ''}"
    return (
        message.get("role") == "assistant"
        and str(message.get("kind") or "") not in _NOT_REPLIES
        and "](" in text
    )


def _run_tickets(db: sqlite3.Connection, run: dict[str, Any]) -> set[str]:
    """Rem's tickets a run works on: the one self-work started it for, the ones it says it
    worked on, and any ticket that names it as its run now."""
    found = {str((run.get("self_work") or {}).get("ticket_id") or "")}
    found |= {
        str(ref.get("ticket_id") or "")
        for ref in run.get("tickets") or []
        if isinstance(ref, dict) and ref.get("role") == "worked"
    }
    found |= {
        str(row[0])
        for row in db.execute(
            "SELECT id FROM kanban_tickets WHERE json_extract(body,'$.run_id')=?",
            (run.get("id") or "",),
        )
    }
    return found - {""}


def collect_replies(
    db: sqlite3.Connection, thread: str, messages: list[dict[str, Any]], data_dir: Path | None
) -> None:
    """Add the files replies just saved in a work thread link to the tickets its run works on.

    This runs as each reply is saved, while the files still exist, so one deleted before
    anyone opens the ticket stays listed, marked missing.
    """
    replies = [m for m in messages if isinstance(m, dict) and _reply(m)]
    if not replies:
        return
    # The run writing a work thread is the one it names as managed: each run that takes
    # the thread over names itself (provision_thread). Looked up by key, as this runs
    # inside the write saving the replies; reading every run's record there held Rem's
    # database for seconds and made other writes fail with "database is locked".
    for (body,) in db.execute(
        "SELECT r.body FROM threads t JOIN runs r ON r.id = json_extract(t.body,'$.managedRunId') "
        "WHERE t.id=? AND json_valid(r.body) AND ? IN (json_extract(r.body,'$.thread_id'), "
        "json_extract(r.body,'$.verification_thread_id'))",
        (thread, thread),
    ):
        run = json.loads(body)
        tickets = _run_tickets(db, run)
        if not tickets:
            continue
        fallback = now()
        found = [
            item
            for message in replies
            for item in reply_files(
                message,
                data_dir,
                at=str(message.get("completedAt") or message.get("at") or fallback),
                run_id=str(run.get("id") or ""),
                thread_id=thread,
                message_id=str(message.get("id") or ""),
                author="Reviewer" if message.get("worker_role") == "verify" else "Worker",
            )
        ]
        for ticket_id in tickets:
            _record(db, rem_address(ticket_id), found, None)


@dataclass(frozen=True)
class Gathered:
    """A Rem ticket's evidence as read on a snapshot, waiting to be saved."""

    address: str
    # What the ticket's runs looked like when read, and what was saved for it then.
    mark: str
    known: str | None
    files: list[dict[str, Any]]


def gather_rem(
    db: sqlite3.Connection, ticket: dict[str, Any], data_dir: Path | None
) -> Gathered | None:
    """Read a Rem ticket's evidence from its runs' replies, or None when nothing was added.

    The first time, every run that worked on it is read; after that, only its current run,
    as an earlier run's thread no longer changes once the ticket moves on. This only reads,
    so it runs on a read snapshot, and ``record_rem`` saves what it found in a short write.
    """
    address = rem_address(ticket["id"])
    mark = _rem_mark(db, ticket)
    known = _mark(db, address)
    if known == mark:
        return None
    if known is None:
        runs = _ticket_runs(db, ticket)
    else:
        row = db.execute(
            "SELECT body FROM runs WHERE id=?", (ticket.get("run_id") or "",)
        ).fetchone()
        runs = [json.loads(row[0])] if row else []
    files = [f for run in runs for f in _run_files(db, run, data_dir)]
    return Gathered(address, mark, known, files)


def record_rem(db: sqlite3.Connection, gathered: Gathered) -> None:
    """Save what ``gather_rem`` found, unless the ticket's evidence already has it.

    Another reader may have saved the ticket since the snapshot: its files are kept with
    these, and its mark stays, so the next read gathers whatever is newer again."""
    stored = _mark(db, gathered.address)
    if stored == gathered.mark:
        return
    mark = gathered.mark if stored == gathered.known else None
    _record(db, gathered.address, gathered.files, mark)


def collect_rem(db: sqlite3.Connection, ticket: dict[str, Any], data_dir: Path | None) -> None:
    """Gather a Rem ticket's evidence and save it on one connection."""
    gathered = gather_rem(db, ticket, data_dir)
    if gathered is not None:
        record_rem(db, gathered)


def collect_rem_tickets(store: Any, ticket_ids: list[str], data_dir: Path | None) -> None:
    """Gather Rem tickets' evidence on a read snapshot, then save what changed in one short
    write, so no run's record or thread is read while the write lock is held."""
    if not ticket_ids:
        return
    with store.read() as db:
        found = []
        for identity in ticket_ids:
            row = db.execute("SELECT body FROM kanban_tickets WHERE id=?", (identity,)).fetchone()
            if row is not None:
                found.append(gather_rem(db, json.loads(row[0]), data_dir))
    gathered = [item for item in found if item is not None]
    if not gathered:
        return
    with store.connect() as db:
        for item in gathered:
            record_rem(db, item)
