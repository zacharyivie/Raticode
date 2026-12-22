"""The Kanban board: Rem's tickets.

Rem's tickets live in Rem's store. The desktop, the phone and Rem's own decisions share this
module.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

from gofer.core.usage_ledger import empty_usage, merge_usage, run_usage
from gofer.ui import rem_landed_worktrees as landed_worktrees
from gofer.ui import rem_objective_fit as objective_fit
from gofer.ui import rem_objectives as objectives_store
from gofer.ui import rem_ticket_activity as activity
from gofer.ui import rem_ticket_evidence as evidence
from gofer.ui import rem_ticket_review as review
from gofer.ui import rems
from gofer.ui.rem_home_models import RemConflict, TicketRequest, now
from gofer.ui.rem_home_store import RUN_TICKET_ID, RemHomeStore, encode
from gofer.utils.list_text import and_list
from gofer.utils.sql_ids import rows_for_ids

# In review: a Rem ticket's run finished its work and its independent review is checking it.
REM_STATUSES = {"backlog", "todo", "in_progress", "in_review", "blocked", "done", "cancelled"}
PRIORITIES = {"critical": 0, "high": 1, "medium": 2, "low": 3}
TICKET_TYPES = {"research", "maintain", "develop", "errand"}
OPEN_STATUSES = {"backlog", "todo", "in_progress", "in_review", "blocked"}
MAX_THREADS = 16
DEFAULT_SETTINGS: dict[str, Any] = {
    "enabled": True,
    "max_threads": 2,
    "auto_pull_backlog": False,
    # Self-work starts nothing new past these; 0 turns each one off.
    "session_token_limit": 0,
    "daily_token_limit": 0,
    "rate_limit_percent": 0,
    # A share of the weekly allowance of the account self-work runs on, per local day.
    "daily_allowance_percent": 0,
    # The user's choice alone: new self-work ideas become accepted Backlog tickets instead of
    # waiting for approval, for as long as self-work runs.
    "auto_approve_proposals": False,
    # Self-work gets the Rem's own blocked tickets and tasks going again (rem_self_work_retries),
    # only blocks from the last 24 hours. On for every install that never saved it.
    "retry_blocked": True,
    "revision": 0,
}


def stored_settings(db: sqlite3.Connection, store: Any) -> dict[str, Any]:
    """The self-work settings ``store`` holds, with DEFAULT_SETTINGS for any not saved."""
    return {**DEFAULT_SETTINGS, **store.setting(db, "self_work")}


# What one board response may carry, so a phone's reply always fits its message limit.
BOARD_BYTES = 700_000
BOARD_TICKETS = 500
CLOSED_TICKETS = 80
# Up to this many tickets find their runs one by one in the run index instead of reading it all.
FEW_TICKETS = 50
REPORT_ROWS = 2000
# How many tickets one ticket may wait for.
MAX_WAITS = 20
# A board ticket key as written in chat, such as REM-5 or AGE-18: a capital letter, then
# capitals or digits, a dash and a number. Not part of a longer word, path or version
# ("xREM-5", "REM-5a", "a/REM-5", "REM-5.2"). The desktop and phone match the same way
# (frontend/src/lib/ticketMentions.js, mobile TicketMentions.kt).
TICKET_KEY = re.compile(
    r"(?<![A-Za-z0-9_\-/.#@])[A-Z][A-Z0-9]{1,9}-[1-9][0-9]{0,6}(?![A-Za-z0-9_\-]|\.[0-9])"
)
# How many distinct keys one view resolves, and ticket references one run keeps.
INDEX_KEYS = 400
RUN_TICKETS = 40
# Strongest first: a ticket a run created stays "created" if it later worked on it too.
TICKET_ROLES = ("created", "worked", "updated")
_STOP_WORDS = frozenset(
    "a an and add allow build create enable for implement in new of on support the to with".split()
)


def board_enabled(config: dict[str, Any]) -> bool:
    """Whether the desktop shows the global Kanban board; a window that doesn't say means yes.

    With the board off, self-work leaves tickets alone and runs research tasks only.
    """
    return config.get("kanban_board") is not False


class KanbanRefused(ValueError):
    """A request the board won't carry out. ``code`` matches the phone protocol's codes."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def title_words(title: str) -> frozenset[str]:
    words = re.findall(r"[a-z0-9]+", title.casefold())
    return frozenset(w for w in words if w not in _STOP_WORDS) or frozenset(words)


def same_work(left: str, right: str) -> bool:
    """Whether two ticket titles describe the same work, conservatively.

    Only titles that share nearly every meaningful word match, so merging or dropping one
    can't lose a ticket that merely sounds related.
    """
    a, b = title_words(left), title_words(right)
    if not a or not b:
        return False
    if a == b:
        return True
    return len(a | b) >= 3 and len(a & b) / len(a | b) >= 0.8


PRIORITY_POINTS = {"critical": 2, "high": 1, "medium": 0, "low": -1}


def backlog_score(ticket: dict[str, Any]) -> int:
    """Rem's impact and relevance scores, nudged by the user's priority. Highest is pulled first."""
    triage = ticket.get("triage") or {}
    points = PRIORITY_POINTS.get(ticket.get("priority", "medium"), 0)
    return int(triage.get("impact", 0)) + int(triage.get("relevance", 0)) + points


def clean_priority(value: Any) -> str:
    """Accepts the phone's ``urgent`` for the board's ``critical``."""
    priority = "critical" if value == "urgent" else value or "medium"
    if priority not in PRIORITIES:
        raise KanbanRefused("invalid", "Choose a priority of low, medium, high or critical.")
    return str(priority)


def _text(value: Any, limit: int) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def get_ticket(db: sqlite3.Connection, identity: str) -> dict[str, Any]:
    row = db.execute("SELECT body FROM kanban_tickets WHERE id=?", (identity,)).fetchone()
    if row is None:
        raise KanbanRefused("not_found", "This ticket no longer exists.")
    return cast(dict[str, Any], json.loads(row[0]))


def put_ticket(db: sqlite3.Connection, ticket: dict[str, Any]) -> None:
    if ticket["status"] not in REM_STATUSES:
        raise ValueError(f"Unknown ticket status {ticket['status']!r}")
    ticket["updated_at"] = now()
    db.execute(
        "INSERT OR REPLACE INTO kanban_tickets VALUES(?,?,?)",
        (ticket["id"], ticket["status"], encode(ticket)),
    )


def read_tickets(db: sqlite3.Connection, *statuses: str) -> list[dict[str, Any]]:
    if statuses:
        rows = db.execute(
            f"SELECT body FROM kanban_tickets WHERE status IN ({','.join('?' * len(statuses))})",
            statuses,
        )
    else:
        rows = db.execute("SELECT body FROM kanban_tickets")
    return [json.loads(row[0]) for row in rows]


def add_report(db: sqlite3.Connection, kind: str, **body: Any) -> None:
    """Add a line to the running report. Only the newest rows are kept.

    A row an added Rem writes names it (``rems.tag``), so its period report counts only its own.
    """
    cursor = db.execute(
        "INSERT INTO self_work_report(body) VALUES(?)",
        (encode({"kind": kind, "at": now(), **rems.tag(), **body}),),
    )
    if cursor.lastrowid and cursor.lastrowid % 100 == 0:
        db.execute("DELETE FROM self_work_report WHERE seq<=?", (cursor.lastrowid - REPORT_ROWS,))


def new_ticket(db: sqlite3.Connection, **fields: Any) -> dict[str, Any]:
    highest = db.execute(
        "SELECT MAX(json_extract(body,'$.number')) FROM kanban_tickets"
    ).fetchone()[0]
    ticket = {
        "id": str(uuid4()),
        "number": int(highest or 0) + 1,
        "title": "",
        "description": "",
        "status": "todo",
        "priority": "medium",
        "type": "develop",
        "project_dir": None,
        "done_when": "",
        "created_by": "user",
        "proposal": None,
        "duplicate_of": None,
        "duplicate_restored": False,
        "block_reason": "",
        "blocked_at": None,
        "pulled_from_backlog": False,
        "triage": None,
        "revision": 1,
        "created_at": now(),
        "updated_at": now(),
        "claim": None,
        "task_id": None,
        "run_id": None,
        "thread_id": None,
        "summary": "",
        "attempts": 0,
        "moved_to": None,
        # Rem tickets that must be Done before self-work starts this one.
        "waits_for": [],
        # The Rem that files a ticket gets it unless it names another (assignee_rem).
        **({"assignee_rem": rems.current()} if rems.current() != rems.DEFAULT_ID else {}),
        **fields,
    }
    # A ticket without assignee_rem is the default Rem's.
    if ticket.get("assignee_rem") in {None, rems.DEFAULT_ID}:
        ticket.pop("assignee_rem", None)
    if made_by_rem(ticket):
        # Which Rem filed it, for the first line of its history; the user's tickets say "you".
        ticket.setdefault("created_by_rem", rems.current())
    else:
        ticket.pop("created_by_rem", None)
    return ticket


def made_by_rem(ticket: dict[str, Any]) -> bool:
    """Whether a Rem filed this ticket (from chat or self-work) rather than the user."""
    return ticket.get("created_by") in {"rem", "self_work"}


def ticket_creator(db: sqlite3.Connection, ticket: dict[str, Any]) -> str | None:
    """The ID of the Rem that filed a Rem-made ticket, from what Raticode recorded; else None.

    New tickets keep it in ``created_by_rem``. An older one is read from the self-work run that
    proposed it or the board report's "ticket added" row, which name an added Rem in ``rem_id``
    (a missing ``rem_id`` there means the default Rem). When neither is kept, nobody knows.
    """
    recorded = ticket.get("created_by_rem")
    if isinstance(recorded, str) and recorded:
        return recorded
    run_id = (ticket.get("proposal") or {}).get("run_id")
    if run_id:
        row = db.execute("SELECT body FROM runs WHERE id=?", (str(run_id),)).fetchone()
        if row:
            return str(json.loads(row[0]).get("rem_id") or rems.DEFAULT_ID)
    row = db.execute(
        "SELECT body FROM self_work_report WHERE json_extract(body,'$.kind')='ticket_added' "
        "AND json_extract(body,'$.ticket_id')=? ORDER BY seq LIMIT 1",
        (ticket["id"],),
    ).fetchone()
    if row:
        return str(json.loads(row[0]).get("rem_id") or rems.DEFAULT_ID)
    return None


def creation_entry(
    db: sqlite3.Connection, store: Any, ticket: dict[str, Any], names: dict[str, str]
) -> dict[str, Any]:
    """The first entry of a ticket's history: who created it and which Rem it is assigned to.

    Built from the ticket each time it is read, so every ticket has one, old ones included,
    and it names the Rem the ticket is assigned to now. ``names`` maps each Rem's ID to its
    name; a removed Rem keeps the name it had.
    """
    known = {
        str(key): str(item.get("name") or "")
        for key, item in rems.former(db, store).items()
        if isinstance(item, dict)
    }
    known.update(names)
    owner = str(ticket.get("assignee_rem") or rems.DEFAULT_ID)
    assignee = known.get(owner) or rems.DEFAULT_NAME
    if made_by_rem(ticket):
        creator = ticket_creator(db, ticket)
        who = known.get(creator or "") or "a Rem"
        author, author_name = "rem", (known.get(creator or "") or rems.DEFAULT_NAME)
    else:
        who, author, author_name = "you", "user", "You"
    return {
        "id": f"created-{ticket['id']}",
        "at": ticket.get("created_at") or "",
        "author": author,
        "author_name": author_name,
        "kind": "created",
        "title": f"Ticket created by {who} and assigned to {assignee}.",
        "body": "",
        "details": "",
        "from": "",
        "to": "",
        "checks": [],
        "task_id": "",
        "run_id": "",
        "thread_id": "",
    }


def resolve_assignee(db: sqlite3.Connection, store: Any, value: Any) -> str | None:
    """A Rem's id from the id or name a request gives; None when it names none."""
    text = _text(value, 100).lstrip("@")
    if not text:
        return None
    for item in rems.everyone(db, store):
        if text == item["id"] or text.casefold() == str(item["name"]).casefold():
            return str(item["id"])
    raise KanbanRefused("invalid", f"There's no Rem named {text}.")


def wait_ids(ticket: dict[str, Any]) -> list[str]:
    """The IDs of the Rem tickets this one waits for, in the order they were added."""
    raw = ticket.get("waits_for")
    return [str(i) for i in raw if isinstance(i, str)] if isinstance(raw, list) else []


def tickets_by_id(db: sqlite3.Connection, ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    """Rem's tickets with these IDs; IDs of tickets that no longer exist are left out."""
    found: dict[str, dict[str, Any]] = {}
    for row in rows_for_ids(db, "SELECT body FROM kanban_tickets WHERE id IN ({ids})", ids):
        ticket = json.loads(row[0])
        found[ticket["id"]] = ticket
    return found


def unmet_waits(ticket: dict[str, Any], by_id: dict[str, dict[str, Any]]) -> list[str]:
    """The tickets this one still waits for: every listed ticket that isn't Done."""
    return [i for i in wait_ids(ticket) if (by_id.get(i) or {}).get("status") != "done"]


def held_by_waits(db: sqlite3.Connection, tickets: list[dict[str, Any]]) -> set[str]:
    """IDs of the tickets in ``tickets`` that still wait for another ticket to be Done."""
    by_id = tickets_by_id(db, (i for t in tickets for i in wait_ids(t)))
    return {t["id"] for t in tickets if unmet_waits(t, by_id)}


def rem_nodes(tickets: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Rem's tickets as the waits code reads them: key, title, status and what each waits for."""
    return {
        t["id"]: {
            "key": f"REM-{t['number']}",
            "title": str(t.get("title") or ""),
            "status": t["status"],
            "waits": wait_ids(t),
        }
        for t in tickets
    }


def waits_view(
    waits: list[str], nodes: dict[str, dict[str, Any]]
) -> tuple[list[dict[str, Any]], bool, str]:
    """What a ticket waits for as the board shows it: the list, whether it still waits,
    and a notice when one of them was cancelled, so the user decides what happens next."""
    listed = []
    for identity in waits:
        other = nodes.get(identity)
        listed.append(
            {
                "ticket_id": identity,
                "key": other["key"] if other else "",
                "title": other["title"][:200] if other else "A removed ticket",
                "status": other["status"] if other else "removed",
            }
        )
    gone = [w for w in listed if w["status"] in {"cancelled", "removed"}]
    notice = ""
    if gone:
        names = [f"{w['key']} “{w['title']}”" if w["key"] else w["title"] for w in gone]
        subject = and_list(names)
        kinds = {w["status"] for w in gone}
        how = (
            "cancelled"
            if kinds == {"cancelled"}
            else "removed"
            if kinds == {"removed"}
            else "cancelled or removed"
        )
        notice = (
            f"{subject} {'was' if len(gone) == 1 else 'were'} {how}, so this ticket won't start "
            "on its own. Remove "
            + ("it" if len(gone) == 1 else "them")
            + " from Waits for, or cancel or start this ticket yourself."
        )
    return listed, any(w["status"] != "done" for w in listed), notice


def choose_waits(
    nodes: dict[str, dict[str, Any]],
    identity: str | None,
    raw: Any,
    *,
    keep: Iterable[str] = (),
    where: str = "Rem's",
) -> list[str]:
    """The ticket IDs a request names for ``waits_for``, checked against one board's tickets.

    Each entry is a ticket ID or its key, such as REM-4. It can't wait for itself, for a
    cancelled ticket (unless it already did, in ``keep``) or in a loop.
    """
    if not isinstance(raw, list) or not all(isinstance(r, str) for r in raw):
        raise KanbanRefused("invalid", "Choose the tickets this one waits for.")
    if len(raw) > MAX_WAITS:
        raise KanbanRefused("invalid", f"A ticket can wait for at most {MAX_WAITS} tickets.")
    by_key = {n["key"]: i for i, n in nodes.items() if n["key"]}
    kept = set(keep)
    chosen: list[str] = []
    for entry in raw:
        name = entry.strip()
        target = name if name in nodes else by_key.get(name.upper())
        if target is None:
            raise KanbanRefused(
                "not_found",
                f"{name} isn't one of {where} tickets."
                if TICKET_KEY.fullmatch(name.upper())
                else "A ticket it waits for no longer exists.",
            )
        if target == identity:
            raise KanbanRefused("invalid", "A ticket can't wait for itself.")
        if nodes[target]["status"] == "cancelled" and target not in kept:
            raise KanbanRefused(
                "invalid",
                f"{nodes[target]['key'] or 'That ticket'} is cancelled. Restore it before a "
                "ticket waits for it.",
            )
        if target not in chosen:
            chosen.append(target)
    if identity:
        graph = {i: n["waits"] for i, n in nodes.items()}
        graph[identity] = chosen
        loop = _wait_loop(graph, identity)
        if loop:
            path = " → ".join(nodes[i]["key"] or nodes[i]["title"][:60] for i in loop if i in nodes)
            raise KanbanRefused("invalid", f"Tickets can't wait for each other in a loop: {path}.")
    return chosen


def resolve_waits(
    db: sqlite3.Connection, identity: str | None, raw: Any, keep: Iterable[str] = ()
) -> list[str]:
    """``choose_waits`` for one of Rem's tickets, against Rem's board."""
    return choose_waits(rem_nodes(read_tickets(db)), identity, raw, keep=keep)


def note_waiters(db: sqlite3.Connection, ticket: dict[str, Any]) -> None:
    """Tell the tickets that wait for ``ticket``, on their timelines, that it was cancelled.

    They stay where they are: the user decides whether to drop the link or the ticket.
    """
    key = f"REM-{ticket['number']}"
    for waiter in read_tickets(db, *OPEN_STATUSES):
        if ticket["id"] in wait_ids(waiter):
            activity.add_comment(
                db,
                waiter["id"],
                author="system",
                kind="status",
                title=f"{key}, which this waits for, was cancelled",
                body=(
                    f"{key} “{ticket['title']}” was cancelled. Self-work won't start this ticket "
                    "until you remove it from Waits for, or you start or cancel this one."
                ),
                dedupe=f"wait-cancelled:{ticket['id']}:{ticket['revision']}",
            )


def move_waiters(db: sqlite3.Connection, duplicate: dict[str, Any], kept: dict[str, Any]) -> None:
    """Point tickets that waited for a merged duplicate at the ticket it was merged into.

    A ticket that would then wait for itself, or wait in a loop, keeps its link to the
    cancelled duplicate and gets the usual cancelled notice instead.
    """
    from_key, to_key = f"REM-{duplicate['number']}", f"REM-{kept['number']}"
    stranded = False
    for waiter in read_tickets(db, *OPEN_STATUSES):
        waits = wait_ids(waiter)
        if duplicate["id"] not in waits:
            continue
        moved = [kept["id"] if i == duplicate["id"] else i for i in waits]
        moved = list(dict.fromkeys(moved))
        graph = {i: n["waits"] for i, n in rem_nodes(read_tickets(db)).items()}
        graph[waiter["id"]] = moved
        if waiter["id"] == kept["id"] or _wait_loop(graph, waiter["id"]):
            stranded = True
            continue
        waiter.update(waits_for=moved, revision=waiter["revision"] + 1)
        put_ticket(db, waiter)
        activity.add_comment(
            db,
            waiter["id"],
            author="system",
            kind="status",
            title=f"Now waits for {to_key} instead of {from_key}",
            body=(
                f"{from_key} was closed as a duplicate of {to_key} “{kept['title']}”, so this "
                f"ticket now waits for {to_key}."
            ),
            dedupe=f"wait-moved:{duplicate['id']}:{kept['id']}",
        )
    if stranded:
        note_waiters(db, duplicate)


def _wait_loop(graph: dict[str, list[str]], start: str) -> list[str]:
    """A path from ``start`` back to itself through what tickets wait for, or []."""
    stack: list[tuple[str, list[str]]] = [(start, [start])]
    seen: set[str] = set()
    while stack:
        node, path = stack.pop()
        for following in graph.get(node, []):
            if following == start:
                return [*path, start]
            if following not in seen:
                seen.add(following)
                stack.append((following, [*path, following]))
    return []


def ticket_keys(text: Any) -> list[str]:
    """Ticket keys written in ``text``, first mention first, each once."""
    if not isinstance(text, str) or "-" not in text:
        return []
    return list(dict.fromkeys(TICKET_KEY.findall(text)))


def ticket_ref(ticket: dict[str, Any], role: str) -> dict[str, Any]:
    """How a run remembers one of Rem's tickets it touched; the title is kept for history."""
    return {
        "ticket_id": ticket["id"],
        "key": f"REM-{ticket['number']}",
        "title": str(ticket.get("title") or "")[:200],
        "scope": "rem",
        "role": role,
    }


def merge_refs(
    existing: Any, added: list[dict[str, Any]], limit: int = RUN_TICKETS
) -> list[dict[str, Any]]:
    """``existing`` references plus ``added``, one per ticket, keeping the strongest role."""
    merged: dict[str, dict[str, Any]] = {}
    for ref in [*(existing if isinstance(existing, list) else []), *added]:
        if not isinstance(ref, dict) or not ref.get("ticket_id") or not ref.get("key"):
            continue
        identity = str(ref["ticket_id"])
        role = ref.get("role") if ref.get("role") in TICKET_ROLES else "updated"
        earlier = merged.get(identity)
        if earlier is not None and TICKET_ROLES.index(earlier["role"]) < TICKET_ROLES.index(role):
            role = earlier["role"]
        merged[identity] = {**(earlier or {}), **ref, "role": role}
    return list(merged.values())[:limit]


def link_tickets(
    db: sqlite3.Connection, store: RemHomeStore, run_id: str, refs: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """Record on a run the tickets it created or worked on, so its card can list them."""
    row = db.execute("SELECT body FROM runs WHERE id=?", (run_id,)).fetchone()
    if row is None or not refs:
        return json.loads(row[0]) if row else None
    run = cast(dict[str, Any], json.loads(row[0]))
    run["tickets"] = merge_refs(run.get("tickets"), refs)
    store.put(db, "runs", run)
    return run


def message_ticket_keys(messages: list[dict[str, Any]]) -> list[str]:
    """Keys mentioned in chat messages and on their task cards, newest messages first."""
    keys: dict[str, None] = {}
    for message in reversed(messages):
        for text in (message.get("body"), message.get("details")):
            keys.update(dict.fromkeys(ticket_keys(text)))
        for ref in (message.get("work") or {}).get("tickets") or []:
            if isinstance(ref, dict) and isinstance(ref.get("key"), str):
                keys[ref["key"]] = None
        if len(keys) >= INDEX_KEYS:
            break
    return list(keys)[:INDEX_KEYS]


def task_ticket_keys(tasks: list[dict[str, Any]]) -> list[str]:
    """Keys of the tickets that tasks' recent runs created or worked on."""
    keys: dict[str, None] = {}
    for task in tasks:
        for run in task.get("recent_runs") or []:
            for ref in run.get("tickets") or []:
                if isinstance(ref, dict) and isinstance(ref.get("key"), str):
                    keys[ref["key"]] = None
    return list(keys)[:INDEX_KEYS]


def pending_proposal(ticket: dict[str, Any]) -> bool:
    """Whether a proposal is open and waiting for the user. A merged duplicate isn't."""
    return (ticket.get("proposal") or {}).get("state") == "pending" and (
        ticket["status"] != "cancelled"
    )


def auto_approved(ticket: dict[str, Any]) -> bool:
    """Whether self-work approved this ticket itself, with auto-approval on, not the user."""
    proposal = ticket.get("proposal") or {}
    return proposal.get("state") == "approved" and proposal.get("by") == "self_work"


def rem_assignment(
    db: sqlite3.Connection, store: RemHomeStore | rems.ScopedStore
) -> dict[str, Any]:
    """The projects the user assigned to Rem for self-work, with their revision."""
    saved = store.setting(db, "self_work_projects")
    return {"projects": list(saved.get("projects", [])), "revision": int(saved.get("revision", 0))}


def open_project_roots(config: dict[str, Any]) -> list[str]:
    return [p["root"] for p in config.get("projects", []) if isinstance(p, dict) and p.get("root")]


def usable_projects(config: dict[str, Any], assignment: dict[str, Any]) -> set[str]:
    """Where Rem may work on its own: assigned, open in Raticode, and still on disk."""
    opened = set(open_project_roots(config))
    return {r for r in assignment["projects"] if r in opened and Path(r).is_dir()}


def self_work_scope(ticket: dict[str, Any], assignment: dict[str, Any], usable: set[str]) -> str:
    """Why self-work can or can't take this ticket."""
    root = ticket.get("project_dir")
    if not root:
        return "no_project"
    if root in usable:
        return "assigned"
    return "unavailable" if root in assignment["projects"] else "unassigned"


def _participants(
    config: dict[str, Any],
    everyone: list[dict[str, Any]],
    assignments: dict[str, dict[str, Any]],
    usables: dict[str, set[str]],
) -> dict[str, Any]:
    """The board's participants (every Rem and its projects) and the projects they name."""
    open_roots = open_project_roots(config)
    participants = [
        {
            "participant_id": str(item["id"]),
            "kind": "rem",
            "name": str(item["name"]),
            **rems.picture_fields(item),
            "title": "Default Rem" if item["id"] == rems.DEFAULT_ID else "Rem",
            "paused": False,
            "projects": assignments[str(item["id"])]["projects"],
            "assignable": open_roots,
            "unavailable": [
                r
                for r in assignments[str(item["id"])]["projects"]
                if r not in usables[str(item["id"])]
            ],
            "revision": assignments[str(item["id"])]["revision"],
        }
        for item in everyone
    ]
    known = list(dict.fromkeys([*open_roots, *(r for p in participants for r in p["projects"])]))
    projects = [
        {"root": root, "name": Path(root).name, "available": Path(root).is_dir()} for root in known
    ]
    return {"participants": participants, "projects": projects}


def rem_ticket_usage(
    db: sqlite3.Connection, tickets: list[dict[str, Any]], data_dir: Path
) -> dict[str, dict[str, Any]]:
    """Each ticket's model use: every call its runs made, by ticket ID.

    A ticket's runs are the ones started for it, one per attempt, and the run it names now.
    The store's partial index ``run_self_work_ticket`` answers this query; without it,
    SQLite parsed every run's whole body (over a second on a store of a few GB). A few
    tickets look up their own runs in it, so one ticket's view doesn't read every run's.
    """
    wanted = {t["id"] for t in tickets}
    runs: dict[str, set[str]] = {}
    if len(wanted) <= FEW_TICKETS:
        marks = ",".join("?" * len(wanted))
        rows = db.execute(
            f"SELECT id, {RUN_TICKET_ID} FROM runs WHERE {RUN_TICKET_ID} IN ({marks})",
            sorted(wanted),
        )
    else:
        rows = db.execute(f"SELECT id, {RUN_TICKET_ID} FROM runs WHERE {RUN_TICKET_ID} IS NOT NULL")
    for run_id, ticket_id in rows:
        if ticket_id in wanted:
            runs.setdefault(ticket_id, set()).add(run_id)
    for ticket in tickets:
        if ticket.get("run_id"):
            runs.setdefault(ticket["id"], set()).add(ticket["run_id"])
    used = run_usage({r for ids in runs.values() for r in ids}, data_dir)
    return {
        identity: merge_usage(*(used[r] for r in ids if r in used))
        for identity, ids in runs.items()
    }


def ticket_view(
    ticket: dict[str, Any],
    assignment: dict[str, Any] | None = None,
    usable: set[str] | None = None,
    usage: dict[str, Any] | None = None,
    nodes: dict[str, dict[str, Any]] | None = None,
    objectives: dict[str, Any] | None = None,
    names: dict[str, str] | None = None,
) -> dict[str, Any]:
    root = ticket.get("project_dir")
    owner = str(ticket.get("assignee_rem") or rems.DEFAULT_ID)
    waits, waiting, wait_notice = waits_view(wait_ids(ticket), nodes or {})
    fit = objective_fit.view(ticket, objectives or {"revision": 0, "items": []})
    return {
        "ticket_id": ticket["id"],
        "scope": "rem",
        "key": f"REM-{ticket['number']}",
        "title": ticket["title"],
        "description": ticket["description"][:4000],
        # Its finish line: one review check per line.
        "done_when": str(ticket.get("done_when") or "")[:1000],
        "status": ticket["status"],
        "priority": ticket["priority"],
        # Each Rem is its own assignee; a ticket without one is the default Rem's.
        "assignee_id": owner,
        "assignee_rem": owner,
        "assignee": (names or {}).get(owner, rems.DEFAULT_NAME),
        "proposed": pending_proposal(ticket),
        # Self-work approved it on its own; the user hasn't looked at it.
        "auto_approved": auto_approved(ticket),
        "proposal_reason": (ticket.get("proposal") or {}).get("reason", ""),
        # The paired desktop whose self-work pass proposed it (Run there), or "".
        "proposed_on": str(
            ((ticket.get("proposal") or {}).get("computer") or {}).get("name") or ""
        ),
        "duplicate_of": ticket.get("duplicate_of") or "",
        "created_by": ticket.get("created_by", ""),
        "created_at": ticket["created_at"],
        "updated_at": ticket["updated_at"],
        "revision": ticket["revision"],
        # A paused run keeps its claim but isn't running; "paused" says who paused it.
        "running": bool(ticket.get("claim")) and not ticket.get("paused"),
        "paused": str((ticket.get("paused") or {}).get("by") or ""),
        "block_reason": ticket.get("block_reason", ""),
        # Decisions in force it contradicts: self-work won't start it until the user changes
        # the ticket or a decision (rem_decision_guard).
        "violates_decisions": list((ticket.get("violates_decisions") or {}).get("ids") or []),
        "violation_reason": str((ticket.get("violates_decisions") or {}).get("reason") or ""),
        # Labels such as Guardrail, for a ticket a guardrail retro proposed.
        "tags": [str(tag) for tag in ticket.get("tags") or [] if isinstance(tag, str)][:5],
        "summary": ticket.get("summary", ""),
        "type": ticket.get("type", "develop"),
        "project_dir": root,
        "project": Path(root).name if root else "",
        # How Rem ranked it for the next pull, and why it was left out, if it was.
        "backlog_score": backlog_score(ticket),
        "skip_reason": (ticket.get("triage") or {}).get("reason", "")
        if (ticket.get("triage") or {}).get("skip")
        else "",
        "self_work_scope": self_work_scope(ticket, assignment or {"projects": []}, usable or set()),
        "run_id": ticket.get("run_id") or "",
        "thread_id": ticket.get("thread_id") or "",
        # Tokens its runs used; calls a provider didn't report count as unknown.
        "usage": usage or empty_usage(),
        "branch": "",
        "landed": bool(ticket.get("landed")),
        # The Rem tickets this one waits for; self-work skips it while any isn't Done.
        "waits_for": waits,
        "waiting": waiting,
        "wait_notice": wait_notice,
        # The self-work objective it advances, or why self-work leaves it while objectives
        # are open.
        "objective": fit["objective"],
        "objective_left": fit["objective_left"],
    }


# The board leaves declined proposals out.
_NOT_DECLINED = "json_extract(body,'$.proposal.state') IS NOT 'declined'"
# Newest change first: updated_at, else created_at. Of tickets changed at the same moment the
# one written last comes first, as when the board sorted every ticket in table order and
# reversed the list.
_NEWEST_FIRST = (
    "COALESCE(NULLIF(json_extract(body,'$.updated_at'),''),"
    "NULLIF(json_extract(body,'$.created_at'),''),'') DESC, rowid DESC"
)


def _board_tickets(
    db: sqlite3.Connection, where: str, values: Iterable[Any], limit: int
) -> list[dict[str, Any]]:
    """The newest ``limit`` tickets the board shows that match ``where``, newest first."""
    rows = db.execute(
        f"SELECT body FROM kanban_tickets WHERE {where} AND {_NOT_DECLINED} "
        f"ORDER BY {_NEWEST_FIRST} LIMIT ?",
        (*values, limit),
    )
    return [json.loads(row[0]) for row in rows]


class RemKanban:
    def __init__(
        self,
        store: RemHomeStore,
        *,
        start: Callable[[str, str], None] | None = None,
        resume: Callable[[str, str], Any] | None = None,
        follow_up: Callable[[str, str, str], Any] | None = None,
    ) -> None:
        self.store = store
        # Where the usage ledger lives, beside Rem's store.
        self.data_dir = store.path.parent
        # Starts a ticket's run now (the self-work engine); given the ticket ID and actor.
        self.start = start
        # Resumes a ticket's paused run in its thread; given the run ID and actor.
        self.resume = resume
        # Sends the user's request for changes to a ticket's thread: thread, body, request ID.
        self.follow_up = follow_up

    # Ticket keys in chat ----------------------------------------------------------

    def resolve(self, keys: Iterable[str]) -> dict[str, dict[str, Any]]:
        """The tickets that ``keys`` name on the board right now, by key.

        Only keys of tickets that exist are returned, with their current title and status,
        so a renamed ticket shows its new title and a deleted or declined one drops out.
        """
        wanted = [k for k in dict.fromkeys(keys) if isinstance(k, str) and TICKET_KEY.fullmatch(k)]
        wanted = wanted[:INDEX_KEYS]
        found: dict[str, dict[str, Any]] = {}
        numbers = [int(k[4:]) for k in wanted if k.startswith("REM-")]
        if numbers:
            with self.store.read() as db:
                rows = db.execute(
                    "SELECT body FROM kanban_tickets WHERE json_extract(body,'$.number') IN "
                    f"({','.join('?' * len(numbers))})",
                    numbers,
                ).fetchall()
            for row in rows:
                ticket = json.loads(row[0])
                if (ticket.get("proposal") or {}).get("state") == "declined":
                    continue
                key = f"REM-{ticket['number']}"
                root = ticket.get("project_dir")
                found[key] = {
                    "ticket_id": ticket["id"],
                    "key": key,
                    "title": str(ticket.get("title") or "")[:200],
                    "status": ticket["status"],
                    "scope": "rem",
                    "proposed": pending_proposal(ticket),
                    # The project it is assigned to, which task cards show beside it.
                    "project": Path(root).name if root else "",
                }
        return found

    def ticket_revision(self) -> int:
        """Changes when a ticket ``resolve`` could return changes, counted by SQLite triggers."""
        return int(self.store.change_counts()["tickets"])

    # Views ---------------------------------------------------------------------

    def board(self) -> dict[str, Any]:
        """Open tickets and the newest closed ones, with how many of each status there are.

        The phone and desktop ask for this every few seconds, so only the tickets it may show
        are read and decoded; the rest are counted in SQL.
        """
        with self.store.read() as db:
            config = self.store.setting(db, "config")
            open_marks = ",".join("?" * len(OPEN_STATUSES))
            statuses = sorted(OPEN_STATUSES)
            stored = [
                *_board_tickets(db, f"status IN ({open_marks})", statuses, BOARD_TICKETS),
                *_board_tickets(db, f"status NOT IN ({open_marks})", statuses, CLOSED_TICKETS),
            ]
            # In the order each status first appears in the table, as the counts always were.
            counts: dict[str, int] = {
                status: count
                for status, count, _ in db.execute(
                    "SELECT status, count(*), min(rowid) FROM kanban_tickets "
                    f"WHERE {_NOT_DECLINED} GROUP BY status ORDER BY 3"
                )
            }
            spent = rem_ticket_usage(db, stored, self.data_dir)
            # The tickets these wait for may be older, closed or declined, so not read above.
            read_ids = {t["id"] for t in stored}
            extra = tickets_by_id(db, (i for t in stored for i in wait_ids(t) if i not in read_ids))
            nodes = rem_nodes([*stored, *extra.values()])
            everyone = rems.everyone(db, self.store)
            names = {str(item["id"]): str(item["name"]) for item in everyone}
            # Each Rem's own projects and objectives decide what its self-work may take.
            assignments = {
                identity: rem_assignment(db, rems.ScopedStore(self.store, identity))
                for identity in names
            }
            usables = {
                identity: usable_projects(config, saved) for identity, saved in assignments.items()
            }
            objectives = {
                identity: objectives_store.read(db, rems.ScopedStore(self.store, identity))
                for identity in names
            }
            tickets = []
            for t in stored:
                owner = str(t.get("assignee_rem") or rems.DEFAULT_ID)
                if owner not in names:
                    owner = rems.DEFAULT_ID
                tickets.append(
                    ticket_view(
                        t,
                        assignments[owner],
                        usables[owner],
                        spent.get(t["id"]),
                        nodes,
                        objectives[owner],
                        names,
                    )
                )
        participants = _participants(config, everyone, assignments, usables)
        shown: list[dict[str, Any]] = []
        used = 0
        for ticket in tickets:
            used += len(ticket["description"]) + 700
            used += sum(len(w["title"]) + 120 for w in ticket["waits_for"])
            if used > BOARD_BYTES or len(shown) >= BOARD_TICKETS:
                break
            shown.append(ticket)
        return {
            "tickets": shown,
            **participants,
            "earlier": sum(counts.values()) - len(shown),
            "counts": counts,
        }

    def ticket(self, identity: str) -> dict[str, Any] | None:
        """One ticket as ``board`` shows it, or None when the board leaves it out (declined).

        A change to one ticket answers with this instead of the whole board. It reads that
        ticket, the tickets it waits for and its own runs, so it takes as long on a board of
        a thousand tickets as on one of ten.
        """
        with self.store.read() as db:
            stored = get_ticket(db, identity)
            if (stored.get("proposal") or {}).get("state") == "declined":
                return None
            config = self.store.setting(db, "config")
            names = {str(item["id"]): str(item["name"]) for item in rems.everyone(db, self.store)}
            owner = str(stored.get("assignee_rem") or rems.DEFAULT_ID)
            if owner not in names:
                owner = rems.DEFAULT_ID
            scoped = rems.ScopedStore(self.store, owner)
            assignment = rem_assignment(db, scoped)
            objectives = objectives_store.read(db, scoped)
            nodes = rem_nodes([stored, *tickets_by_id(db, wait_ids(stored)).values()])
            spent = rem_ticket_usage(db, [stored], self.data_dir)
        return ticket_view(
            stored,
            assignment,
            usable_projects(config, assignment),
            spent.get(identity),
            nodes,
            objectives,
            names,
        )

    def participants(self) -> dict[str, Any]:
        """The board's Rems and projects without its tickets, for Settings > Rem.

        Reading the tickets and what their runs used takes the time on a big board; the
        settings need only who works where, so they ask for this and show at once.
        """
        with self.store.read() as db:
            config = self.store.setting(db, "config")
            everyone = rems.everyone(db, self.store)
            assignments = {
                str(item["id"]): rem_assignment(db, rems.ScopedStore(self.store, str(item["id"])))
                for item in everyone
            }
        usables = {
            identity: usable_projects(config, saved) for identity, saved in assignments.items()
        }
        return _participants(config, everyone, assignments, usables)

    def for_prompt(self) -> dict[str, Any]:
        """The board as Rem's chat sees it, so it can name real tickets."""
        board = self.board()
        return {
            "tickets": [
                {
                    **{
                        k: t[k]
                        for k in (
                            "ticket_id",
                            "key",
                            "title",
                            "status",
                            "priority",
                            "assignee",
                            "revision",
                            "proposed",
                        )
                    },
                    **(
                        {"waits_for": [w["key"] or w["ticket_id"] for w in t["waits_for"]]}
                        if t["waits_for"]
                        else {}
                    ),
                }
                for t in board["tickets"]
                if t["status"] in OPEN_STATUSES
            ][:120],
            "counts": board["counts"],
            # Set by the user on the board. Self-work stays inside these; requests may not.
            "your_self_work_projects": [
                Path(root).name for root in board["participants"][0]["projects"]
            ],
        }

    def set_participant_projects(self, actor: str, payload: dict[str, Any]) -> None:
        """Replace a participant's self-work projects. Only the user decides this."""
        if actor != "user":
            raise KanbanRefused("unauthorized", "Only you can assign projects.")
        identity = _text(payload.get("participant_id"), 300)
        revision = self._revision(payload)
        roots = payload.get("projects")
        if not isinstance(roots, list) or not all(isinstance(r, str) for r in roots):
            raise KanbanRefused("invalid", "Choose projects.")
        if len(roots) > 100 or len(set(roots)) != len(roots):
            raise KanbanRefused("invalid", "Choose each project once, at most 100.")
        with self.store.connect() as db:
            if identity not in rems.ids(db, self.store):
                raise KanbanRefused("not_found", "That participant isn't available.")
            # Each Rem keeps its own projects (rems.ScopedStore).
            scoped = rems.ScopedStore(self.store, identity)
            saved = rem_assignment(db, scoped)
            if saved["revision"] != revision:
                raise KanbanRefused(
                    "conflict", "These assignments changed. Check them and try again."
                )
            opened = open_project_roots(self.store.setting(db, "config"))
            if set(roots) - set(saved["projects"]) - set(opened):
                raise KanbanRefused("invalid", "Rem can only be given open projects.")
            scoped.set_setting(
                db, "self_work_projects", {"projects": roots, "revision": revision + 1}
            )

    # Changes --------------------------------------------------------------------

    def act(self, actor: str, payload: dict[str, Any], request_id: str) -> dict[str, Any] | None:
        """Carry out one board request from the desktop, a phone or Rem."""
        action = payload.get("action")
        if action == "create":
            return self.create(actor, payload, request_id)
        elif action == "edit":
            self.edit(actor, payload)
        elif action == "move":
            self.move(actor, payload)
        elif action == "assign":
            self.assign(actor, payload, request_id)
        elif action in {"approve", "decline"}:
            self.decide(actor, payload, str(action))
        elif action == "comment":
            self.comment(actor, payload, request_id)
        elif action == "land":
            return self.land(actor, payload)
        elif action == "request_changes":
            self.request_changes(actor, payload, request_id)
        else:
            raise KanbanRefused("invalid", "Unknown ticket action.")
        return None

    @staticmethod
    def _ticket_id(payload: dict[str, Any]) -> str:
        identity = _text(payload.get("ticket_id"), 128)
        if not identity:
            raise KanbanRefused("invalid", "Choose a ticket.")
        return identity

    @staticmethod
    def _revision(payload: dict[str, Any]) -> int:
        revision = payload.get("expected_revision")
        if type(revision) is not int:
            raise KanbanRefused("invalid", "Refresh the board before changing this ticket.")
        return revision

    @staticmethod
    def _check_revision(ticket: dict[str, Any], revision: int) -> None:
        if ticket["revision"] != revision:
            raise KanbanRefused("conflict", "This ticket changed. Check it and try again.")

    def create(self, actor: str, payload: dict[str, Any], request_id: str) -> dict[str, Any]:
        title = _text(payload.get("title"), 500)
        if not title:
            raise KanbanRefused("invalid", "Give the ticket a title.")
        description = _text(payload.get("description"), 100_000)
        priority = clean_priority(payload.get("priority"))
        status = payload.get("status") or "todo"
        if status not in {"backlog", "todo"}:
            raise KanbanRefused("invalid", "New tickets start in Backlog or To do.")
        kind = payload.get("type") or "develop"
        if kind not in TICKET_TYPES:
            raise KanbanRefused("invalid", "Choose a kind of work this ticket needs.")
        project = payload.get("project_dir")
        if project is not None and not isinstance(project, str):
            raise KanbanRefused("invalid", "Choose an open project.")

        def operation(db: sqlite3.Connection) -> dict[str, Any]:
            waits = resolve_waits(db, None, payload.get("waits_for") or [])
            assignee = resolve_assignee(db, self.store, payload.get("assignee_id"))
            if assignee is None and actor == "rem":
                # A Rem's ticket with no assignee goes where its instructions or the
                # project say, and only otherwise to the Rem that filed it.
                assignee = rems.ticket_owner(db, self.store, rems.current(), project or None)
            given = {} if assignee is None else {"assignee_rem": assignee}
            ticket = new_ticket(
                db,
                **given,
                waits_for=waits,
                title=title,
                description=description,
                status=status,
                priority=priority,
                type=kind,
                project_dir=project or None,
                done_when=_text(payload.get("done_when"), 1000),
                created_by=actor,
            )
            put_ticket(db, ticket)
            if actor == "rem":
                add_report(
                    db,
                    "ticket_added",
                    ticket_id=ticket["id"],
                    title=title,
                    scope="rem",
                    proposed=False,
                )
            return {"ticket": ticket}

        fingerprint = {k: v for k, v in payload.items() if k not in {"request_id", "action"}} | {
            "request_id": request_id
        }
        return self.store.command("kanban.create", fingerprint, operation)

    def edit(self, actor: str, payload: dict[str, Any]) -> None:
        identity, revision = self._ticket_id(payload), self._revision(payload)
        changes: dict[str, Any] = {}
        if "title" in payload:
            changes["title"] = _text(payload["title"], 500)
            if not changes["title"]:
                raise KanbanRefused("invalid", "Give the ticket a title.")
        if "description" in payload:
            changes["description"] = _text(payload["description"], 100_000)
        if "priority" in payload:
            changes["priority"] = clean_priority(payload["priority"])
        if "project_dir" in payload:
            project = payload["project_dir"]
            if project is not None and not isinstance(project, str):
                raise KanbanRefused("invalid", "Choose an open project.")
            changes["project_dir"] = project or None
        if "type" in payload:
            if payload["type"] not in TICKET_TYPES:
                raise KanbanRefused("invalid", "Choose a kind of work this ticket needs.")
            changes["type"] = payload["type"]
        if "done_when" in payload:
            changes["done_when"] = _text(payload["done_when"], 1000)
        with self.store.connect() as db:
            ticket = get_ticket(db, identity)
            self._check_revision(ticket, revision)
            if "waits_for" in payload:
                changes["waits_for"] = resolve_waits(
                    db, identity, payload["waits_for"] or [], keep=wait_ids(ticket)
                )
            # What a ticket waits for only decides when self-work starts it, so it can change
            # while the ticket runs; its plan can't.
            if ticket.get("claim") and changes.keys() - {"waits_for"}:
                raise KanbanRefused("conflict", "Stop this ticket's run before editing its plan.")
            if changes.keys() & {"title", "description", "project_dir"}:
                ticket["triage"] = None
            ticket.update(changes, revision=ticket["revision"] + 1)
            put_ticket(db, ticket)

    def move(self, actor: str, payload: dict[str, Any]) -> None:
        identity, revision = self._ticket_id(payload), self._revision(payload)
        column = payload.get("column")
        target = "in_progress" if column == "running" else column
        if target not in {"backlog", "todo", "in_progress", "done", "cancelled"}:
            raise KanbanRefused("invalid", "Choose a column for this ticket.")
        with self.store.connect() as db:
            ticket = get_ticket(db, identity)
            self._check_revision(ticket, revision)
            proposal = (ticket.get("proposal") or {}).get("state")
            # A merged proposal can come back to Backlog, where it still needs approval.
            if proposal == "pending" and (ticket["status"] != "cancelled" or target != "backlog"):
                raise KanbanRefused("invalid", "Approve this ticket before moving it.")
            if proposal == "declined" and actor != "user":
                raise KanbanRefused(
                    "unauthorized", "You declined this ticket, so Rem can't move it."
                )
            paused_run = (ticket.get("claim") or {}).get("run_id") if ticket.get("paused") else None
            if paused_run and target == "in_progress" and actor == "user" and self.resume:
                resume_run = paused_run
            elif paused_run:
                raise KanbanRefused(
                    "conflict",
                    "This ticket's task is paused. Move it to In progress to resume it, or stop "
                    "its run first.",
                )
            elif ticket.get("claim"):
                raise KanbanRefused(
                    "conflict", "This ticket is running. Stop its run or wait for it to finish."
                )
            else:
                resume_run = None
            if resume_run:
                pass  # The run resumes below, outside this transaction; the ticket follows it.
            elif target == "in_progress":
                if ticket["status"] not in {"backlog", "todo"}:
                    raise KanbanRefused("invalid", "Move it back to To do before starting it.")
            else:
                if target == "done" and actor != "user":
                    raise KanbanRefused("unauthorized", "Only you can mark a ticket done by hand.")
                if ticket["status"] != target:
                    before = ticket["status"]
                    duplicate = ticket.get("duplicate_of")
                    ticket.update(
                        # Moved by hand: it no longer follows its last run, and Rem may
                        # try to get it going on its own again.
                        sync=None,
                        unblock=None,
                        auto_unblocks=0,
                        status=target,
                        block_reason="",
                        blocked_at=None,
                        duplicate_of=None,
                        # Bringing back a merged ticket says it isn't a duplicate, for good.
                        duplicate_restored=bool(
                            ticket.get("duplicate_of") or ticket.get("duplicate_restored")
                        ),
                        # A moved ticket starts over; its last run no longer speaks for it.
                        task_id=None,
                        run_id=None,
                        pulled_from_backlog=False,
                        triage=None,
                        # Checked against the decisions again before self-work starts it.
                        violates_decisions=None,
                        revision=ticket["revision"] + 1,
                        summary="Marked done by you."
                        if target == "done"
                        else ""
                        if ticket.get("duplicate_of")
                        else ticket["summary"],
                    )
                    put_ticket(db, ticket)
                    if target == "cancelled":
                        note_waiters(db, ticket)
                    who = "you" if actor == "user" else "Rem"
                    activity.note_move(
                        db,
                        ticket,
                        before,
                        author="user" if actor == "user" else "rem",
                        title=(
                            "Marked done by hand"
                            if target == "done"
                            else "Cancelled"
                            if target == "cancelled"
                            else "Restored from a merge"
                            if duplicate
                            else f"Moved to {activity.STATUS_LABELS[target]}"
                        ),
                        body=f"Moved by {who}."
                        if target != "done"
                        else "Marked done by you without a verified run.",
                    )
                return
        if resume_run and self.resume:
            # Moving a paused ticket to In progress resumes the same run in its thread.
            self.resume(resume_run, actor)
            return
        if self.start is None:
            raise KanbanRefused("unavailable", "Rem can't start work right now.")
        self.start(identity, actor)

    def assign(self, actor: str, payload: dict[str, Any], request_id: str) -> None:
        """Give a ticket that isn't running to another Rem: by you, or a Rem you asked."""
        identity, revision = self._ticket_id(payload), self._revision(payload)
        with self.store.connect() as db:
            target = resolve_assignee(db, self.store, payload.get("assignee_id"))
            if target is None:
                raise KanbanRefused("invalid", "Choose a Rem for that ticket.")
            ticket = get_ticket(db, identity)
            self._check_revision(ticket, revision)
            if ticket.get("claim") or ticket["status"] in {"in_progress", "in_review"}:
                raise KanbanRefused(
                    "conflict", "That ticket is being worked on. Give it away once it stops."
                )
            if str(ticket.get("assignee_rem") or rems.DEFAULT_ID) == target:
                return
            ticket.pop("assignee_rem", None)
            if target != rems.DEFAULT_ID:
                ticket["assignee_rem"] = target
            ticket.update(revision=ticket["revision"] + 1, updated_at=now())
            put_ticket(db, ticket)

    def decide(self, actor: str, payload: dict[str, Any], action: str) -> None:
        if actor != "user":
            raise KanbanRefused("unauthorized", "Only you can approve or decline proposals.")
        identity, revision = self._ticket_id(payload), self._revision(payload)
        with self.store.connect() as db:
            ticket = get_ticket(db, identity)
            self._check_revision(ticket, revision)
            if not pending_proposal(ticket):
                raise KanbanRefused("invalid", "This ticket isn't waiting for approval.")
            proposal = dict(ticket["proposal"])
            if action == "approve":
                proposal.update(state="approved", decided_at=now())
                # Approving is what moves an idea from Backlog to To do.
                ticket.update(proposal=proposal, status="todo", revision=ticket["revision"] + 1)
            else:
                proposal.update(
                    state="declined", decided_at=now(), decline=_text(payload.get("reason"), 1000)
                )
                ticket.update(
                    proposal=proposal, status="cancelled", revision=ticket["revision"] + 1
                )
                activity.add_comment(
                    db,
                    identity,
                    author="user",
                    kind="status",
                    title="Cancelled: proposal declined",
                    body=proposal.get("decline") or "Declined by you.",
                    status_from="backlog",
                    status_to="cancelled",
                )
            put_ticket(db, ticket)
            if action != "approve":
                note_waiters(db, ticket)

    def comment(self, actor: str, payload: dict[str, Any], request_id: str) -> None:
        """Add a comment to a ticket's timeline: the user's, or Rem's."""
        body = _text(payload.get("body"), activity.COMMENT_CHARS)
        if not body:
            raise KanbanRefused("invalid", "Write a comment.")
        identity = self._ticket_id(payload)
        with self.store.connect() as db:
            get_ticket(db, identity)
            activity.add_comment(
                db,
                identity,
                author="user" if actor == "user" else "rem",
                body=body,
                dedupe=f"request:{request_id}",
            )

    # Review and land ---------------------------------------------------------------

    def _ticket_run(self, ticket: dict[str, Any]) -> dict[str, Any] | None:
        if not ticket.get("run_id"):
            return None
        with self.store.read() as db:
            try:
                return self.store.get(db, "runs", ticket["run_id"])
            except KeyError:
                return None

    def patch(self, payload: dict[str, Any]) -> dict[str, Any]:
        """A ticket's full patch, where it lands and whether it merges cleanly; a read."""
        identity = self._ticket_id(payload)
        with self.store.read() as db:
            ticket = get_ticket(db, identity)
        try:
            result = review.read_rem_patch(self._ticket_run(ticket), payload.get("branch"))
        except review.ReviewRefused as exc:
            raise KanbanRefused(exc.code, str(exc)) from None
        return {**result, "landed": ticket.get("landed")}

    def land(self, actor: str, payload: dict[str, Any]) -> dict[str, Any]:
        """The user's Accept: land the ticket's branch in its base, after a clean check."""
        if actor != "user":
            raise KanbanRefused("unauthorized", review.ONLY_YOU)
        identity, revision = self._ticket_id(payload), self._revision(payload)
        note = _text(payload.get("note"), 4000)
        with self.store.read() as db:
            ticket = get_ticket(db, identity)
        self._check_revision(ticket, revision)
        if ticket.get("claim") or ticket["status"] in {"in_progress", "in_review"}:
            raise KanbanRefused("conflict", "Wait for the ticket's run to finish first.")
        if ticket["status"] == "cancelled":
            raise KanbanRefused("invalid", "Restore this ticket before accepting it.")
        run = self._ticket_run(ticket)
        try:
            result = review.land_rem(run, payload, ticket["title"])
        except review.ReviewRefused as exc:
            raise KanbanRefused(exc.code, str(exc)) from None
        if not result["landed"]:
            return result
        cleaned = None
        source = next((s for s in review.run_sources(run) if s["branch"] == result["branch"]), None)
        if run is not None and source is not None:
            # The branch is in its base now; its worktree and branch go unless still needed.
            cleaned = landed_worktrees.after_landing(self.store, run, source, result["baseBranch"])
        with self.store.connect() as db:
            if run is not None and cleaned is not None:
                landed_run = self.store.get(db, "runs", run["id"])
                landed_run["worktree_cleanups"] = landed_worktrees.recorded(landed_run, cleaned)
                self.store.put(db, "runs", landed_run)
            current = get_ticket(db, identity)
            before = current["status"]
            record = {key: result[key] for key in ("branch", "baseBranch", "commit", "how")}
            current.update(landed={**record, "at": now()}, revision=current["revision"] + 1)
            if before != "done":
                current.update(
                    status="done",
                    block_reason="",
                    blocked_at=None,
                    # Accepted by hand: this state of its run no longer moves the ticket.
                    sync=activity.sync_key(run),
                    summary=current.get("summary") or "Accepted by you.",
                )
            put_ticket(db, current)
            body = review.landed_note(result) + (f"\n\n{note}" if note else "")
            if before != "done":
                activity.note_move(
                    db, current, before, author="user", title="Accepted and landed", body=body
                )
            else:
                activity.add_comment(db, identity, author="user", body=body)
        return result

    def request_changes(self, actor: str, payload: dict[str, Any], request_id: str) -> None:
        """Send the user's line comments, or a rebase request, back to the same worker."""
        if actor != "user":
            raise KanbanRefused("unauthorized", "Only you can request changes from the patch.")
        identity, revision = self._ticket_id(payload), self._revision(payload)
        try:
            body = review.change_request(payload)
        except review.ReviewRefused as exc:
            raise KanbanRefused(exc.code, str(exc)) from None
        with self.store.read() as db:
            ticket = get_ticket(db, identity)
        self._check_revision(ticket, revision)
        if ticket.get("claim") and not ticket.get("paused"):
            raise KanbanRefused("conflict", "This ticket is running. Wait for it to finish.")
        if not ticket.get("thread_id") or self.follow_up is None:
            raise KanbanRefused("invalid", "This ticket has no worker thread to send changes to.")
        try:
            self.follow_up(ticket["thread_id"], body, request_id)
        except (ValueError, RemConflict) as exc:
            raise KanbanRefused("conflict", str(exc)) from None
        with self.store.connect() as db:
            activity.add_comment(
                db,
                identity,
                author="user",
                title="Requested changes",
                body=body,
                dedupe=f"request:{request_id}",
            )

    def timeline(self, payload: dict[str, Any]) -> dict[str, Any]:
        """One ticket's timeline, oldest first, with the ticket as the board shows it now."""
        identity = self._ticket_id(payload)
        # Replies saved since the ticket last moved, or before Raticode kept evidence.
        evidence.collect_rem_tickets(self.store, [identity], self.data_dir)
        with self.store.read() as db:
            ticket = get_ticket(db, identity)
            config = self.store.setting(db, "config")
            names = {str(item["id"]): str(item["name"]) for item in rems.everyone(db, self.store)}
            owner = str(ticket.get("assignee_rem") or rems.DEFAULT_ID)
            scoped = rems.ScopedStore(self.store, owner if owner in names else rems.DEFAULT_ID)
            assignment = rem_assignment(db, scoped)
            entries, earlier = activity.read_comments(db, identity)
            used = rem_ticket_usage(db, [ticket], self.data_dir).get(identity)
            waited = rem_nodes(tickets_by_id(db, wait_ids(ticket)).values())
            objectives = objectives_store.read(db, scoped)
            files = evidence.evidence_files(db, evidence.rem_address(identity))
            creation = creation_entry(db, self.store, ticket, names)
        return {
            "ticket": ticket_view(
                ticket,
                assignment,
                usable_projects(config, assignment),
                used,
                waited,
                objectives,
                names,
            ),
            # It begins with who created the ticket and who it is assigned to.
            "comments": [creation, *(activity.rem_comment(e) for e in entries)],
            "earlier": earlier,
            "can_comment": True,
            # The files its workers linked in their replies, newest first.
            "evidence_files": files,
        }

    def evidence_file(
        self, payload: dict[str, Any], identity: str
    ) -> tuple[dict[str, Any], list[str]] | None:
        """One file of a ticket's evidence by its ID, and the ticket's own folders, or None.

        A phone opens an evidence tile with this, so it can only name a file the ticket's
        workers linked.
        """
        ticket_id = self._ticket_id(payload)
        roots: list[str] = []
        address = evidence.rem_address(ticket_id)
        with self.store.read() as db:
            found = evidence.find_file(db, address, identity)
        return None if found is None else (found, roots)

    def apply_changes(
        self, tickets: list[TicketRequest], request: str
    ) -> tuple[str, list[dict[str, Any]]]:
        """Carry out Rem's ticket requests: what to tell the user, and the tickets changed.

        Each one succeeds or fails alone and is keyed by the chat request, so answering
        the same message again after a crash can't add a ticket twice. The reply names
        each ticket by its key, which chat shows as a pill with the ticket's title.
        A ``waits_for`` entry ``#N`` names the Nth ticket of this same list, so a slice can
        wait for one filed just before it; it becomes that ticket's key once it is added.
        """
        lines = []
        refs: list[dict[str, Any]] = []
        keys: dict[int, str] = {}
        for index, ticket in enumerate(tickets):
            if ticket.waits_for:
                try:
                    ticket = ticket.model_copy(
                        update={"waits_for": _batch_waits(ticket.waits_for, keys, index + 1)}
                    )
                except ValueError as exc:
                    lines.append(f"Couldn't update the board for “{ticket.label()}”: {exc}")
                    continue
            payload = ticket.model_dump(exclude_none=True)
            try:
                result = self.act("rem", payload, f"rem-ticket-{request}-{index}")
            except (ValueError, RemConflict) as exc:
                lines.append(f"Couldn't update the board for “{ticket.label()}”: {exc}")
                continue
            ref = self._changed(ticket, result)
            lines.append(ticket.done_text(self._whose(result), (ref or {}).get("key", "")))
            if ref:
                refs.append(ref)
                if ref.get("key"):
                    keys[index + 1] = str(ref["key"])
        return "\n".join(lines), refs

    def _whose(self, result: dict[str, Any] | None) -> str:
        """Whose column a new ticket went to, as the reply says it: "my" or "Rem's"."""
        created = (result or {}).get("ticket")
        owner = str((created or {}).get("assignee_rem") or rems.DEFAULT_ID)
        if not isinstance(created, dict) or owner == rems.current():
            return "my"
        with self.store.read() as db:
            found = rems.find(db, self.store, owner)
        return f"{found['name']}'s" if found else "my"

    def _changed(
        self, ticket: TicketRequest, result: dict[str, Any] | None
    ) -> dict[str, Any] | None:
        """A reference to the ticket a request created or changed, when it can be found."""
        role = "created" if ticket.action == "create" else "updated"
        created = (result or {}).get("ticket")
        if isinstance(created, dict):
            return ticket_ref(created, role)
        try:
            with self.store.read() as db:
                return ticket_ref(get_ticket(db, str(ticket.ticket_id or "")), role)
        except KanbanRefused:
            return None


_BATCH_REF = re.compile(r"^#(\d{1,2})$")


def _batch_waits(waits: list[str], keys: dict[int, str], position: int) -> list[str]:
    """``waits_for`` with each ``#N`` replaced by the key of the Nth ticket added just now.

    Raises ValueError when ``#N`` names this ticket, a later one, or one that wasn't added.
    """
    resolved: list[str] = []
    for entry in waits:
        match = _BATCH_REF.match(entry.strip())
        if match is None:
            resolved.append(entry)
            continue
        number = int(match.group(1))
        if number >= position:
            raise ValueError(f"It waits for {entry}, which comes after it in the same list.")
        if number not in keys:
            raise ValueError(f"It waits for {entry}, which wasn't added.")
        resolved.append(keys[number])
    return resolved
