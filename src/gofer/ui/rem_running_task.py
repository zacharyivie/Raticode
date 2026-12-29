"""Short messages from a local worker in Rem's chat, bound to one live turn."""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from gofer.ui import rem_auto_mode, rems
from gofer.ui.rem_home_models import CURRENT_RUN, NEEDS_ATTENTION, RemConflict, now
from gofer.ui.rem_screen import HIDDEN
from gofer.utils.instants import stored_instant

if TYPE_CHECKING:
    from gofer.ui.rem_home import RemHome

FREQUENCIES = ("important", "hourly", "stuck", "never")
QUESTION_PREFIX = "task-question-"
# Also checked in Electron before showing a proposal. One space separates literal arguments.
_COMMAND = re.compile(
    r"(?:/[a-zA-Z0-9_./+-]+|[a-zA-Z0-9_+-][a-zA-Z0-9_.+-]*)(?: [a-zA-Z0-9_./:@%+,=-]+)*"
)

GUIDANCE = (
    "\nUse rem_wait.message to send Rem a short important milestone for @You, or, "
    "before reporting a blocker, a question only the user can answer (missing information, "
    "sign-in or file access). Check known decisions first. Give one recommended next step. "
    "Never ask for secrets or routine approvals. For sign-in or file access you may propose "
    "a single simple command in the command field. Only the user can choose to run it. "
    "Keep working on independent steps. A reply steers this turn. If nothing else is possible, "
    "report the blocker. Rem keeps this turn open for an answer for two minutes from the "
    "question or five minutes for a proposed command. A suppressed message never waits."
)

TOOL = {
    "name": "message",
    "description": "Send a milestone or ask for help in Rem chat. No command runs here.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "kind": {"type": "string", "enum": ["important", "question"]},
            "text": {"type": "string", "maxLength": 400},
            "command": {
                "type": "string",
                "maxLength": 180,
                "description": (
                    "Question only. One program with literal arguments separated by single "
                    "spaces. Use absolute file paths. No shell, quotes, escapes or secrets."
                ),
            },
        },
        "required": ["kind", "text"],
        "additionalProperties": False,
    },
    "annotations": {"readOnlyHint": False},
}


def _frequency(home: RemHome, db: sqlite3.Connection) -> str:
    return str(home.store.setting(db, "config").get("running_task_updates", "important"))


def discard_hourly_progress(home: RemHome, db: sqlite3.Connection, config: dict[str, Any]) -> None:
    """A pending milestone belongs only to the uninterrupted hourly setting."""
    if config.get("running_task_updates") == "hourly" or _frequency(home, db) != "hourly":
        return
    # Include paused runs and runs the user can retry. Keep the last delivery
    # time so toggling the setting cannot send another update in the same hour.
    states = CURRENT_RUN | NEEDS_ATTENTION
    db.execute(
        "UPDATE runs SET body=json_remove(body, '$.hourly_progress') "
        f"WHERE state IN ({','.join('?' * len(states))}) "
        "AND json_type(body, '$.hourly_progress') IS NOT NULL",
        sorted(states),
    )


def live(run: dict[str, Any], target: dict[str, Any]) -> bool:
    return (
        run.get("state") in {"executing", "repairing"}
        and run.get("epoch") == target["epoch"]
        and run.get("active_role") == "execute"
        and run.get("active_turn_id") == target["turn_id"]
        and bool(target["turn_id"])
    )


def _post(
    home: RemHome,
    db: sqlite3.Connection,
    run: dict[str, Any],
    text: str,
    *,
    question: bool = False,
    command: str | None = None,
) -> str:
    identity = (QUESTION_PREFIX if question else "") + str(uuid4())
    if question:
        run["running_question"] = identity
    home.store.message(
        db,
        f"@You · {run['recipe']['title']}\n{text}",
        identity=identity,
        rem_id=rems.of(run),
        running_task={
            "run_id": run["id"],
            "turn_id": run["active_turn_id"],
            "thread_id": run["thread_id"],
            "epoch": run["epoch"],
            "question": question,
            **({"command": command} if command else {}),
        },
    )
    home.store.put(db, "runs", run)
    return identity


def send(home: RemHome, run: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    text, kind, command = args.get("text"), args.get("kind"), args.get("command")
    if (
        set(args) - {"kind", "text", "command"}
        or kind not in ("important", "question")
        or not isinstance(text, str)
        or not text.strip()
        or len(text) > 400
    ):
        raise ValueError("Send an important update or question of at most 400 characters.")
    if "command" in args and (
        kind != "question"
        or not isinstance(command, str)
        or len(command) > 180
        or not _COMMAND.fullmatch(command)
    ):
        raise ValueError("Propose one simple command of up to 180 characters with a question.")
    # Hidden and direction-changing characters could make the text beside a proposed command
    # read as something else.
    text = " ".join(HIDDEN.sub("", " ".join(text.split())).split())
    if not text:
        raise ValueError("Send a message with visible text.")
    with home.store.connect() as db:
        current = home.store.get(db, "runs", run["id"])
        if not live(current, {"epoch": run["epoch"], "turn_id": run.get("active_turn_id")}):
            raise ValueError("This worker turn has ended.")
        frequency = _frequency(home, db)
        if frequency == "never" or (frequency == "stuck" and kind != "question"):
            return {"sent": False, "reason": "Suppressed by the user's settings."}
        if (
            kind == "question"
            and (current.get("self_work") or {}).get("kind") == "ticket"
            and rem_auto_mode.on(home.store.setting(db, rems.scoped("self_work", rems.of(current))))
            and not rem_auto_mode.human_only(text)
        ):
            return {"sent": False, "reason": "Auto mode leaves routine decisions to Rem."}
        if kind == "important":
            if frequency == "hourly":
                current["hourly_progress"] = text
                home.store.put(db, "runs", current)
                return {"sent": False, "reason": "Saved for the hourly update."}
            last = stored_instant(current.get("last_milestone"))
            if last and datetime.now(UTC) - last < timedelta(minutes=5):
                return {"sent": False, "reason": "Rem just sent a milestone."}
            current["last_milestone"] = now()
        elif current.get("running_question"):
            raise ValueError("A question is already waiting for the user.")
        identity = _post(home, db, current, text, question=kind == "question", command=command)
        return {"sent": True, "message_id": identity}


def hourly(home: RemHome, run: dict[str, Any], at: datetime) -> None:
    """The monitor sends at most one update per hour, even without a tool call."""

    def due(item: dict[str, Any]) -> bool:
        since = stored_instant(item.get("last_hourly") or item.get("started_at"))
        return bool(
            since
            and at - since >= timedelta(hours=1)
            and item.get("state") in {"executing", "repairing", "verifying"}
            and item.get("active_turn_id")
            and not item.get("remote_origin")
            and item["recipe"].get("execution_mode") != "conversation"
        )

    if not due(run):
        return
    with home.store.connect() as db:
        current = home.store.get(db, "runs", run["id"])
        if not due(current) or _frequency(home, db) != "hourly":
            return
        current["last_hourly"] = at.isoformat()
        status = {
            "executing": "Work is still in progress.",
            "repairing": "The worker is addressing review findings.",
            "verifying": "The reviewer is checking the result.",
        }
        _post(home, db, current, current.pop("hourly_progress", None) or status[current["state"]])


def _question(
    home: RemHome, db: sqlite3.Connection, identity: str
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    if not identity.startswith(QUESTION_PREFIX):
        return None
    row = db.execute("SELECT body FROM messages WHERE id=?", (identity,)).fetchone()
    message = json.loads(row[0]) if row else {}
    target = message.get("running_task") or {}
    if not target.get("question"):
        # A reply or command result can arrive after the user cleared the chat.
        # Never let it become a new instruction for Rem.
        raise RemConflict("This question has closed. Send a follow-up in the task's thread.")
    try:
        run = home.store.get(db, "runs", target["run_id"])
    except KeyError:
        run = {}
    if not live(run, target) or run.get("running_question") != identity:
        raise RemConflict("This question has closed. Send a follow-up in the task's thread.")
    return message, run


def claim_command(home: RemHome, identity: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Consume one proposal atomically. This endpoint cannot execute anything."""
    with home.store.connect() as db:
        question = _question(home, db, identity)
        if question:
            message, run = question
            home.authorize(home.store.setting(db, "config"), run["recipe"])
            target = message["running_task"]
            if (
                target.get("command")
                and payload == {"command": target["command"]}
                and not target.get("claimed")
                and _frequency(home, db) != "never"
                and home.steering.active_turn(run["thread_id"], target["turn_id"])
            ):
                target["claimed"] = True
                db.execute("UPDATE messages SET body=? WHERE id=?", (json.dumps(message), identity))
                return {"claimed": True}
        raise RemConflict("This command is unavailable, has changed or was already used.")


def answer(home: RemHome, db: sqlite3.Connection, entry: dict[str, Any]) -> dict[str, Any] | None:
    question = _question(home, db, entry["refers_to"])
    if not question:
        return None
    message, run = question
    if entry.get("attachments") or entry.get("screen_app") or entry.get("screen_capture"):
        raise ValueError("Reply to a running task with text only.")
    home.authorize(home.store.setting(db, "config"), run["recipe"])
    identity = message["id"]
    body = entry["body"]
    thread = run["thread_id"]
    home.store.message(
        db,
        body,
        identity=entry["id"],
        role="user",
        refers_to=identity,
        request_id=entry["id"],
        read_at=now(),
        routed_to=[rems.of(run)],
        **({"source": entry["source"]} if entry.get("source") else {}),
    )
    db.execute(
        "INSERT INTO thread_messages(thread,id,body) VALUES(?,?,?)",
        (
            thread,
            identity,
            json.dumps(
                {
                    "id": identity,
                    "role": "user",
                    "sender": "user",
                    "body": body,
                    "createdAt": entry["created_at"],
                }
            ),
        ),
    )
    run.pop("running_question")
    run.pop("pending_sleep", None)
    home.store.put(db, "runs", run)
    message["running_task"]["answered"] = True
    db.execute("UPDATE messages SET body=? WHERE id=?", (json.dumps(message), identity))
    # A provider without a resumable session may have only the task prompt.
    # Include what it asked so even a short answer has its context.
    asked = message["body"].partition("\n")[2]
    if command := message["running_task"].get("command"):
        asked += f" (proposed command: {command})"
    home.steering.steer(
        {
            "conversationId": thread,
            "turnId": message["running_task"]["turn_id"],
            "requestId": identity,
            "text": (
                f"Your earlier question (context only): {json.dumps(asked, ensure_ascii=False)}\n"
                f"User reply: {body}"
            ),
        }
    )
    return {"accepted": True, "request_id": entry["id"], "thread_id": thread}
