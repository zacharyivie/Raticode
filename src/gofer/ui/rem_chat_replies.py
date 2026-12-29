"""Rem's chat as conversation threads, the way a Teams channel groups posts and replies.

A message joins a thread, the group of replies under its first message (its root):

- the user's reply joins the thread of the message it replies to (``refers_to``);
- Rem's answer to a request joins the request's thread, so every prompt a Rem answers
  becomes a thread, and its tasks and files show on the outside of it;
- every message about a task (its Started card, a Scheduled card, a restart's notice, an
  update, a follow-up with new instructions, an @You message from its worker while it
  runs) joins the thread the task already has, its first message's, so a task started
  again from a later message still lands there; a new task joins the request it came
  from (``task_origin``). A new task self-work starts has
  neither: it joins the thread of the objective it serves, or its Rem's one thread for
  self-work toward no objective (``self_work_root``), so a busy session lists a few
  threads rather than one per task. The first such card starts that thread, listed with
  no replies until it has some (``STARTS_ALONE``). Any other task with neither, such as
  one started from the board, starts a thread of its own the same way.

A reply to a reply joins the same thread, so each has one root. Each message stores its
root as ``reply_root`` when it is written (``RemHomeStore.message``); older messages get
theirs once (``stamp_existing``). The apps show a root with its replies folded under it:
how many, every task the thread carries and the files its messages link, once each
(``summarize``), and list the threads beside the chat (``conversation_threads``). Both
apps draw them from these fields, so they always agree.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from itertools import islice
from typing import Any

from gofer.ui import rems
from gofer.ui.rem_home_models import ACTIVE, RemConflict

# What a stored message's group needs of an earlier one: its role and its own root.
Known = Callable[[str], "tuple[str, str] | None"]

# The most replies one group sends beyond what the chat already holds, newest kept.
MAX_EXTRA_REPLIES = 200
REPLY_PAGE = 50
# The index can exclude replaced messages. Whether a legacy notice duplicates
# another message depends on the rest of the run, including rows outside a page.
NOT_REPLACED = "json_type(body, '$.replaced_by') IS NOT 'text'"
VISIBLE = (
    f"{NOT_REPLACED} AND CASE WHEN id GLOB 'queued-*' THEN NOT duplicate_notice(body) ELSE 1 END"
)


def answered_request(identity: str, rem_id: str = "") -> str | None:
    """The user request a Rem message answers, read from its ID, or None.

    Rem's reply is ``reply-<request>`` and its files message ``files-<request>``; an added
    Rem's reply ends in ``@<rem id>``. Task cards are found by their run (``run_request``).
    """
    for prefix in ("reply-", "files-"):
        if identity.startswith(prefix):
            request = identity[len(prefix) :]
            if rem_id and request.endswith(f"@{rem_id}"):
                request = request[: -len(rem_id) - 1]
            return request or None
    return None


def run_request(occurrence: Any) -> str | None:
    """The user request a run was started for: its occurrence is ``message:<request>:<n>``."""
    if not isinstance(occurrence, str) or not occurrence.startswith("message:"):
        return None
    request, _, number = occurrence[len("message:") :].rpartition(":")
    return request if request and number.isdigit() else None


def root_of(
    identity: str, role: str, refers_to: Any, request: str | None, known: Known
) -> str | None:
    """The root of the group a message joins by what it answers, or None for a top-level one.

    [request] is the user request a Rem message answers: the answer joins that request's
    group, so a prompt Rem answers becomes a conversation thread. Otherwise [refers_to],
    the message it replies to, decides. [known] gives an earlier message's role and root.
    """
    if role != "user" and request and request != identity:
        target = known(request)
        if target is not None:
            return target[1] or request
    if isinstance(refers_to, str) and refers_to and refers_to != identity:
        target = known(refers_to)
        if target is None:
            # What it replied to is gone: it stays where it is.
            return None
        return target[1] or refers_to
    return None


def task_of(db: sqlite3.Connection, item: dict[str, Any]) -> tuple[str, str]:
    """The IDs of the task and run Rem message [item] is about, each ``""`` when unknown.

    A task card names both. A running task's @You message (``running_task``) names only its
    run: the run's row has the task, and once the run is cleaned up, its cards still do.
    """
    work = item.get("work")
    if isinstance(work, dict) and work.get("task_id"):
        return str(work["task_id"]), str(work.get("run_id") or "")
    running = item.get("running_task")
    run_id = str(running.get("run_id") or "") if isinstance(running, dict) else ""
    if not run_id:
        return "", ""
    row = (
        db.execute("SELECT task FROM runs WHERE id=?", (run_id,)).fetchone()
        or db.execute(
            "SELECT json_extract(body, '$.work.task_id') FROM messages "
            "WHERE json_extract(body, '$.work.run_id')=? ORDER BY seq LIMIT 1",
            (run_id,),
        ).fetchone()
    )
    return str(row[0] or "") if row else "", run_id


def task_origin(
    db: sqlite3.Connection, item: dict[str, Any], before: int | None = None
) -> str | None:
    """The chat message whose thread the task on Rem message [item] belongs to, or None.

    A task keeps one thread: its first message in the chat (not Rem's answer to a request
    that shows its card), so a restart or new instructions from any later message land
    there. A task with no message yet goes with the request it was delegated from
    (``delegation_context``, else the run's ``message:`` occurrence). None for a task with
    neither, such as one self-work starts: its own first card starts a thread. [before]
    limits the first message to messages stored before seq [before].
    """
    if item.get("role") == "user":
        return None
    task_id, run_id = task_of(db, item)
    if not task_id:
        return None
    identity = str(item["id"])
    first = db.execute(
        "SELECT id FROM messages WHERE json_extract(body, '$.work.task_id')=? AND id!=? "
        "AND seq<? AND id NOT LIKE 'reply-%' AND id NOT LIKE 'files-%' ORDER BY seq LIMIT 1",
        (task_id, identity, before if before is not None else 2**62),
    ).fetchone()
    if first:
        return str(first[0])
    occurrence: Any = None
    recipe: Any = None
    if run_id:
        row = db.execute("SELECT occurrence, body FROM runs WHERE id=?", (run_id,)).fetchone()
        if row:
            occurrence = row[0]
            recipe = json.loads(row[1]).get("recipe")
    if not isinstance(recipe, dict):
        row = db.execute("SELECT body FROM tasks WHERE id=?", (task_id,)).fetchone()
        recipe = json.loads(row[0]) if row else {}
    context = recipe.get("delegation_context") if isinstance(recipe, dict) else None
    source = (context or {}).get("source_message_id") if isinstance(context, dict) else None
    for candidate in (source, run_request(occurrence)):
        if isinstance(candidate, str) and candidate and candidate != identity:
            if db.execute("SELECT 1 FROM messages WHERE id=?", (candidate,)).fetchone():
                return candidate
    return None


def resolve(
    db: sqlite3.Connection,
    item: dict[str, Any],
    base: str,
    request: str | None,
    known: Known,
    before: int | None = None,
) -> str | None:
    """The root of the group message [item] joins; [base] is its ID without a Rem's suffix.

    A message about a task joins the task's thread (``task_origin``), unless it is Rem's
    answer to a request, which joins that request's. Anything else joins what it answers
    (``root_of``).
    """
    identity = str(item["id"])
    role = str(item.get("role") or "rem")
    if role != "user" and answered_request(base) is None:
        origin = task_origin(db, item, before)
        if origin:
            root = joined_root(origin, known)
            if root:
                return None if root == identity else root
    root = root_of(identity, role, item.get("refers_to"), request, known)
    return None if root == identity else root


def joined_root(origin: str, known: Known) -> str | None:
    """The root of the group a task message joins when it came from [origin]."""
    target = known(origin)
    return (target[1] or origin) if target is not None else None


def stored_root(db: sqlite3.Connection) -> Known:
    """[known] for ``root_of`` that reads the messages table by ID."""

    def known(identity: str) -> tuple[str, str] | None:
        row = db.execute(
            "SELECT json_extract(body, '$.role'), json_extract(body, '$.reply_root') "
            "FROM messages WHERE id=?",
            (identity,),
        ).fetchone()
        return (str(row[0] or "rem"), str(row[1] or "")) if row else None

    return known


def root_for_new(
    db: sqlite3.Connection, item: dict[str, Any], identity: str | None, request: str | None
) -> str | None:
    """The root of the group the message [item] being written joins."""
    asked = request
    base = identity or ""
    if asked is None and identity:
        asked = answered_request(identity, str(item.get("rem_id") or ""))
        if asked is None and identity.startswith("queued-"):
            row = db.execute(
                "SELECT occurrence FROM runs WHERE id=?", (identity[len("queued-") :],)
            ).fetchone()
            asked = run_request(row[0]) if row else None
    root = resolve(db, item, base, asked, stored_root(db))
    if root is None and asked is None:
        root = voice_root(db, item) or self_work_root(db, item)
    return root


# The live voice session a phrase was said in (RT Computer Use's live voice, talking to Rem).
# Every phrase of one session joins the thread its first phrase started, so talking to Rem
# reads as one conversation, not one per phrase; a new session starts a new one.
VOICE_SESSION = "voice_session"


def voice_root(db: sqlite3.Connection, item: dict[str, Any]) -> str | None:
    """The root of the thread the user's phrase [item] joins: its live voice session's first.

    None for the session's first phrase, which starts the thread, and for any message
    not said in live voice. Found through the ``message_voice_session`` index.
    """
    session = item.get(VOICE_SESSION)
    if item.get("role") != "user" or not isinstance(session, str) or not session:
        return None
    found = db.execute(
        "SELECT id, json_extract(body, '$.reply_root') FROM messages "
        f"WHERE json_extract(body, '$.{VOICE_SESSION}')=? AND id!=? ORDER BY seq LIMIT 1",
        (session, str(item["id"])),
    ).fetchone()
    if found is None:
        return None
    root = str(found[1] or found[0])
    return None if root == str(item["id"]) else root


# Self-work's conversation threads. The first card of each carries the thread's key, the
# objective's ID or its Rem's for work toward none (``self_work_thread``), and its name
# (``THREAD_TITLE``); each later self-work task's first card finds it by that key, through
# the ``message_self_work_thread`` index. Only new cards are grouped this way: threads
# self-work started before stay as they were.
SELF_WORK_THREAD = "self_work_thread"
THREAD_TITLE = "thread_title"
# The name of each Rem's thread for self-work toward no objective, such as a ranking pass.
OTHER_SELF_WORK = "Other self-work"


def self_work_thread(db: sqlite3.Connection, item: dict[str, Any]) -> tuple[str, str] | None:
    """``(key, title)`` of the self-work thread task message [item] goes in, or None.

    None unless its run is one Rem started on its own: a ticket the user moved to In
    progress runs as self-work but is the user's (``origin: "user"``) and keeps its own
    thread. The key is ``objective:<id>`` for the open objective the run serves, titled by
    that objective, else ``other:<rem id>``.
    """
    work = item.get("work")
    if item.get("role") == "user" or not isinstance(work, dict):
        return None
    if not work.get("self_work") or not work.get("run_id"):
        return None
    row = db.execute("SELECT body FROM runs WHERE id=?", (str(work["run_id"]),)).fetchone()
    run = json.loads(row[0]) if row else {}
    started = run.get("self_work")
    if not isinstance(started, dict) or started.get("origin", "self_work") != "self_work":
        return None
    objective = run.get("objective")
    if isinstance(objective, dict) and objective.get("id"):
        text = " ".join(str(objective.get("text") or "").split())
        return f"objective:{objective['id']}", text or "Objective"
    return f"other:{rems.of(run)}", OTHER_SELF_WORK


def self_work_root(db: sqlite3.Connection, item: dict[str, Any]) -> str | None:
    """The root of the self-work thread a new self-work task's first message joins.

    Called only for a message that joins no group otherwise. When its thread has no
    message yet, [item] starts it: it is given the thread's key and name, and None is
    returned, so it stays top level as the thread's root.
    """
    thread = self_work_thread(db, item)
    if thread is None:
        return None
    key, title = thread
    found = db.execute(
        "SELECT id, json_extract(body, '$.reply_root') FROM messages "
        f"WHERE json_extract(body, '$.{SELF_WORK_THREAD}')=? ORDER BY seq LIMIT 1",
        (key,),
    ).fetchone()
    if found is None:
        item[SELF_WORK_THREAD] = key
        item[THREAD_TITLE] = title
        return None
    root = str(found[1] or found[0])
    return None if root == str(item["id"]) else root


# Named anew whenever the rules change, so stored messages are grouped by the newest.
STAMPED_SETTING = "reply_roots_stamped_4"


def stamp_existing(db: sqlite3.Connection) -> int:
    """Give messages written before groups existed their ``reply_root``, oldest first.

    Runs once per data folder. Only IDs and reply links are read, never whole bodies,
    and only messages that join a group are rewritten. A reply stored under a message that
    joins a group only now, such as an answer to an @You question, moves to that group with
    it, so no group is inside another. Returns how many were rewritten.
    """
    runs = {
        str(identity): request
        for identity, occurrence in db.execute(
            "SELECT id, occurrence FROM runs WHERE occurrence LIKE 'message:%'"
        )
        if (request := run_request(occurrence))
    }
    seen: dict[str, tuple[str, str]] = {}
    stamped: list[tuple[str, str]] = []
    for seq, identity, role, refers_to, rem_id, root, work, running in db.execute(
        "SELECT seq, id, json_extract(body, '$.role'), json_extract(body, '$.refers_to'), "
        "json_extract(body, '$.rem_id'), json_extract(body, '$.reply_root'), "
        "json_extract(body, '$.work'), json_extract(body, '$.running_task') "
        "FROM messages ORDER BY seq"
    ).fetchall():
        identity, role = str(identity), str(role or "rem")
        if root is None:
            base = identity
            if rem_id and base.endswith(f"@{rem_id}"):
                base = base[: -len(str(rem_id)) - 1]
            asked = answered_request(base)
            if asked is None and base.startswith("queued-"):
                asked = runs.get(base[len("queued-") :])
            item = {"id": identity, "role": role, "refers_to": refers_to}
            if work:
                item["work"] = json.loads(work)
            if running:
                item["running_task"] = json.loads(running)
            root = resolve(db, item, base, asked, seen.get, before=int(seq))
            if root:
                stamped.append((root, identity))
        elif moved := seen.get(str(root), ("", ""))[1]:
            root = moved
            stamped.append((root, identity))
        seen[identity] = (role, str(root or ""))
    db.executemany("UPDATE messages SET body=json_set(body, '$.reply_root', ?) WHERE id=?", stamped)
    return len(stamped)


def reply_positions(db: sqlite3.Connection, messages: list[dict[str, Any]]) -> None:
    """Mark gaps even when chat history and the newest replies overlap only in part.

    Look up the preceding sequence through the reply index without fetching its body.
    Sequences order pages even if several replies carry the same timestamp.
    """
    replies = {m["id"]: m for m in messages if m.get("reply_root")}
    if not replies:
        return
    for identity, seq, previous in db.execute(
        "SELECT m.id, m.seq, (SELECT seq FROM messages "
        "WHERE json_extract(body, '$.reply_root')=json_extract(m.body, '$.reply_root') "
        f"AND {VISIBLE} AND seq < m.seq ORDER BY seq DESC LIMIT 1) "
        "FROM messages m WHERE m.id IN (SELECT value FROM json_each(?))",
        (json.dumps(list(replies)),),
    ):
        replies[identity].update(reply_seq=seq, previous_reply_seq=previous or 0)


def extras(
    db: sqlite3.Connection,
    messages: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """The roots and replies of the groups [messages] touch that aren't among them.

    The chat sends its newest messages and pages back through the rest, so a group can
    start long before what was sent, or have replies in a page not read yet. Send the
    missing roots and the newest MAX_EXTRA_REPLIES replies per group, oldest first.
    Shown and hidden replies count toward the limit.
    """
    shown = {str(m["id"]) for m in messages}
    roots = {str(m["reply_root"]) for m in messages if m.get("reply_root")} | shown
    if not roots:
        return []
    # Probe message_reply_root backwards for each possible root in one query.
    # Limit the sequence numbers before reading bodies or skipping displayed replies.
    marks = ",".join("(?)" for _ in roots)
    rows = db.execute(
        f"WITH roots(root) AS (VALUES {marks}) "
        "SELECT roots.root, seq, id, body FROM roots JOIN messages ON seq IN ("
        "SELECT seq FROM messages WHERE json_extract(body, '$.reply_root')=roots.root "
        f"ORDER BY seq DESC LIMIT ?) WHERE {VISIBLE}",
        [*sorted(roots), MAX_EXTRA_REPLIES],
    )
    roots_with_replies: set[str] = set()
    wanted: dict[str, tuple[int, dict[str, Any]]] = {}
    for root, seq, identity, body in rows:
        roots_with_replies.add(root)
        if identity not in shown:
            wanted[identity] = (int(seq), json.loads(body))
    for root in roots_with_replies - shown - wanted.keys():
        row = db.execute(
            f"SELECT seq, body FROM messages WHERE id=? AND {VISIBLE}", (root,)
        ).fetchone()
        if row:
            wanted[root] = (int(row[0]), json.loads(row[1]))
    found = [message for _, message in sorted(wanted.values(), key=lambda item: item[0])]
    for message in found:
        message.pop("diagnostic", None)
    return found


def _file_key(item: dict[str, Any]) -> str:
    return os.path.normpath(str(item.get("path") or item.get("href") or item.get("id") or ""))


def _evidence(message: dict[str, Any]) -> Iterable[dict[str, Any]]:
    """Files one Rem message shows: linked in its text, sent with it, or saved reports."""
    if message.get("role") == "user":
        return
    result = message.get("result")
    artifacts = result.get("artifacts") if isinstance(result, dict) else None
    for source in (message.get("linked_files"), message.get("files"), artifacts):
        for item in source if isinstance(source, list) else []:
            if isinstance(item, dict) and (item.get("path") or item.get("href")):
                path = str(item.get("path") or "")
                name = item.get("name") or item.get("title") or os.path.basename(path) or "File"
                yield {**item, "name": str(name)}


def summarize(messages: list[dict[str, Any]], more: list[dict[str, Any]]) -> None:
    """Give each root among [messages] and [more] its ``replies``, in place.

    ``replies`` is ``{count, ids, tasks, files}``: its replies' IDs oldest first, the newest
    card of every task the group carries, the one with the newest card last, and the files
    the root and its replies show, once each, in the order they first appear. Each file's
    ``task_ids`` names the tasks whose messages show it, so the chat can list the files of
    the newest tasks only; a file only Rem's own answers show has none.
    """
    everything = [*more, *messages]
    by_id = {str(m["id"]): m for m in everything}
    groups: dict[str, list[dict[str, Any]]] = {}
    for message in everything:
        root = message.get("reply_root")
        if root and str(root) in by_id:
            groups.setdefault(str(root), []).append(message)
    for root_id, replies in groups.items():
        root = by_id[root_id]
        tasks: dict[str, dict[str, Any]] = {}
        files: dict[str, dict[str, Any]] = {}
        for message in [root, *replies]:
            work = message.get("work")
            task = str(work["task_id"]) if isinstance(work, dict) and work.get("task_id") else ""
            if task and isinstance(work, dict):
                # Moved to the end with its newest card, so the last tasks are the ones
                # most recently heard from; message_id is the card that started it, where
                # a click on the task leads.
                start = tasks.pop(task, {}).get("message_id", message["id"])
                tasks[task] = {**work, "message_id": start}
            for item in _evidence(message):
                entry = files.setdefault(_file_key(item), {**item, "task_ids": []})
                if task and task not in entry["task_ids"]:
                    entry["task_ids"].append(task)
        root["replies"] = {
            "count": len(replies),
            "ids": [str(m["id"]) for m in replies],
            "tasks": list(tasks.values()),
            "files": list(files.values()),
        }


# Conversation threads: each group of replies listed in the side pane beside Rem's chat,
# newest activity first. The user's pins, names and read marks are one setting; a group
# whose newest message came after its read mark, and isn't the user's own, is unread.
THREADS_SETTING = "conversation_threads"
# The most groups listed, beside every pinned one.
MAX_THREADS = 60
TITLE_MAX = 80
# A Rem message showing a task that joined no group, such as the card of a task self-work
# starts: it starts a conversation thread of its own before anyone replies, listed with no
# replies. Read through the reply_root index, which holds only the chat's top-level messages.
STARTS_ALONE = (
    "json_extract(body, '$.reply_root') IS NULL "
    "AND json_extract(body, '$.work.task_id') IS NOT NULL "
    f"AND coalesce(json_extract(body, '$.role'), 'rem') != 'user' AND {VISIBLE}"
)


def _alone(db: sqlite3.Connection, ids: list[str] | None = None, newest: int = 0) -> dict[str, int]:
    """Each message that starts a thread alone (``STARTS_ALONE``) by its seq: those among
    [ids], or else the [newest] ones."""
    if ids is not None:
        if not ids:
            return {}
        places = ",".join("?" * len(ids))
        sql = f"SELECT id, seq FROM messages WHERE {STARTS_ALONE} AND id IN ({places})"
        args: list[Any] = list(ids)
    else:
        sql = f"SELECT id, seq FROM messages WHERE {STARTS_ALONE} ORDER BY seq DESC LIMIT ?"
        args = [newest]
    return {str(identity): int(seq) for identity, seq in db.execute(sql, args)}


def start_threads(db: sqlite3.Connection) -> dict[str, Any]:
    """The setting for a data folder that has none: what is already there counts as read."""
    newest = db.execute("SELECT coalesce(max(seq), 0) FROM messages").fetchone()[0]
    return {"baseline": int(newest), "threads": {}}


def default_title(message: dict[str, Any]) -> str:
    """A group's name until the user renames it: its root's first line, shortened.

    A self-work thread's root carries its own name, such as the objective it serves.
    """
    text = str(message.get(THREAD_TITLE) or message.get("body") or "")
    line = next((part.strip() for part in text.splitlines() if part.strip()), "")
    line = " ".join(line.lstrip("#>*- ").split())
    if not line:
        work = message.get("work")
        line = str(work.get("title") or "") if isinstance(work, dict) else ""
    if len(line) > TITLE_MAX:
        line = line[: TITLE_MAX - 1].rstrip() + "…"
    return line or "Conversation"


def _groups_by_id(db: sqlite3.Connection, ids: list[str]) -> dict[str, tuple[int, int]]:
    """Reply count and newest sequence for each requested thread that still exists."""
    if not ids:
        return {}
    places = ",".join("?" * len(ids))
    rows = db.execute(
        "SELECT json_extract(body, '$.reply_root') AS root, count(*), max(seq) FROM messages "
        f"WHERE root IN ({places}) AND {VISIBLE} GROUP BY root",
        ids,
    )
    groups = {str(root): (int(count), int(seq)) for root, count, seq in rows}
    for identity, seq in _alone(db, [key for key in ids if key not in groups]).items():
        groups[identity] = (0, seq)
    return groups


def _newest_groups(db: sqlite3.Connection) -> dict[str, tuple[int, int]]:
    rows = db.execute(
        "SELECT json_extract(body, '$.reply_root') AS root, count(*), max(seq) FROM messages "
        f"WHERE root IS NOT NULL AND {VISIBLE} GROUP BY root ORDER BY max(seq) DESC LIMIT ?",
        (MAX_THREADS,),
    ).fetchall()
    groups = {str(root): (int(count), int(seq)) for root, count, seq in rows}
    # A task's card that no one has answered yet is a thread too, with no replies, as new
    # as the card. Every thread newer than the oldest listed starts among these newest.
    for identity, seq in _alone(db, newest=MAX_THREADS).items():
        groups.setdefault(identity, (0, seq))
    ranked = sorted(groups, key=lambda key: groups[key][1], reverse=True)
    return {key: groups[key] for key in ranked[:MAX_THREADS]}


@dataclass
class _Summary:
    """Message facts only. Keep no bodies or individual replies between polls."""

    replies: int
    seq: int
    latest_id: str
    latest_by_user: bool
    updated_at: str
    title: str
    rem_id: str
    started_by: str
    involved: bool = False
    speakers: dict[str, None] = field(default_factory=dict)
    tasks: set[str] = field(default_factory=set)


def _summaries(db: sqlite3.Connection, groups: dict[str, tuple[int, int]]) -> dict[str, _Summary]:
    if not groups:
        return {}
    keys = sorted(groups)
    places = ",".join("?" * len(keys))
    roots = {
        str(identity): json.loads(body)
        for identity, body in db.execute(
            f"SELECT id, body FROM messages WHERE id IN ({places}) AND {VISIBLE}", keys
        )
    }
    newest = {
        int(seq): (str(identity), str(role or "rem"), str(created or ""))
        for seq, identity, role, created in db.execute(
            "SELECT seq, id, json_extract(body, '$.role'), json_extract(body, '$.created_at') "
            f"FROM messages WHERE seq IN ({','.join('?' * len(groups))})",
            [seq for _, seq in groups.values()],
        )
    }
    summaries = {}
    for key, (count, seq) in groups.items():
        root = roots.get(key)
        if root is None:
            continue
        latest_id, role, created = newest[seq]
        rem_id = str(root.get("rem_id") or "")
        summaries[key] = _Summary(
            replies=count,
            seq=seq,
            latest_id=latest_id,
            latest_by_user=role == "user",
            updated_at=created or str(root.get("created_at") or ""),
            title=default_title(root),
            rem_id=rem_id,
            started_by="user" if root.get("role") == "user" else rem_id or rems.DEFAULT_ID,
        )
    # Read in sequence order so each Rem keeps the position of its first message.
    for root, identity, role, rem_id, task in db.execute(
        "SELECT json_extract(body, '$.reply_root'), id, json_extract(body, '$.role'), "
        "json_extract(body, '$.rem_id'), json_extract(body, '$.work.task_id') "
        f"FROM messages WHERE (json_extract(body, '$.reply_root') IN ({places}) "
        f"OR id IN ({places})) AND {VISIBLE} ORDER BY seq",
        [*keys, *keys],
    ):
        summary = summaries.get(str(root or identity))
        if summary is None:
            continue
        if task is not None:
            summary.tasks.add(str(task))
        if role == "user":
            summary.involved = True
        else:
            summary.speakers[str(rem_id or rems.DEFAULT_ID)] = None
    return summaries


def _message_counter(db: sqlite3.Connection) -> int:
    return int(db.execute("SELECT counter FROM changes WHERE name='messages'").fetchone()[0])


class ConversationSummaries:
    """One message snapshot per store, shared by desktop and phone readers."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counter = -1
        self._newest: dict[str, _Summary] = {}
        self._older: dict[str, _Summary] = {}

    def read(self, db: sqlite3.Connection, pinned: set[str]) -> dict[str, _Summary]:
        counter = _message_counter(db)
        with self._lock:
            if counter == self._counter:
                newest = self._newest
                older = {key: item for key, item in self._older.items() if key in pinned}
            else:
                newest = _summaries(db, _newest_groups(db))
                older = {}
            # Pinning an older thread only needs that thread's messages. Always return
            # every pin, but keep at most one more page of them between reads.
            missing = sorted(pinned - newest.keys() - older.keys())
            if missing:
                older.update(_summaries(db, _groups_by_id(db, missing)))
            # A writer could roll back and a different write reuse its counter. An
            # older read snapshot must not evict a newer one either.
            if not db.total_changes and counter >= self._counter:
                self._counter = counter
                self._newest = newest
                self._older = dict(islice(older.items(), MAX_THREADS))
            return newest | older


def conversation_threads(
    db: sqlite3.Connection, saved: dict[str, Any], summaries: ConversationSummaries
) -> list[dict[str, Any]]:
    """The groups of replies, newest activity first, as the side pane lists them.

    Each is ``{id, title, renamed, pinned, unread, involved, for_you, running, replies,
    updated_at, seq, latest_id, started_by, rems}``. ``id`` identifies the root message.
    ``latest_id``, ``seq`` and ``updated_at`` describe the same newest message.
    ``involved`` says whether the user wrote the root or any
    reply, ``for_you`` whether it is unread and involved (the pane's For you group),
    ``started_by`` ``"user"`` or the ID of the Rem that wrote the root, and ``rems`` the ID
    of every Rem that wrote in it, in the order each first did.
    [saved] is the ``THREADS_SETTING`` value.
    """
    found = saved.get("threads")
    marks: dict[str, Any] = found if isinstance(found, dict) else {}
    pinned = {
        str(key) for key, mark in marks.items() if isinstance(mark, dict) and mark.get("pinned")
    }
    return _listed_threads(db, saved, summaries.read(db, pinned))


def _listed_threads(
    db: sqlite3.Connection, saved: dict[str, Any], groups: dict[str, _Summary]
) -> list[dict[str, Any]]:
    found = saved.get("threads")
    marks = found if isinstance(found, dict) else {}
    baseline = int(saved.get("baseline") or 0)
    if not groups:
        return []
    # A task with an active run shows the group's spinner.
    busy = {
        str(task)
        for (task,) in db.execute(
            f"SELECT task FROM runs WHERE state IN ({','.join('?' * len(ACTIVE))})",
            sorted(ACTIVE),
        )
    }
    listed: list[dict[str, Any]] = []
    for key, summary in groups.items():
        kept = marks.get(key)
        mark: dict[str, Any] = kept if isinstance(kept, dict) else {}
        read = max(baseline, int(mark.get("read_seq") or 0))
        title = str(mark.get("title") or "")
        unread = bool(mark.get("unread")) or (summary.seq > read and not summary.latest_by_user)
        listed.append(
            {
                "id": key,
                "title": title or summary.title,
                "renamed": bool(title),
                "pinned": bool(mark.get("pinned")),
                "unread": unread,
                "involved": summary.involved,
                "for_you": unread and summary.involved,
                "running": not summary.tasks.isdisjoint(busy),
                "replies": summary.replies,
                "updated_at": summary.updated_at,
                "seq": summary.seq,
                "latest_id": summary.latest_id,
                "rem_id": summary.rem_id,
                "started_by": summary.started_by,
                "rems": list(summary.speakers),
            }
        )
    listed.sort(key=lambda item: int(item["seq"]), reverse=True)
    return listed


@dataclass(frozen=True, slots=True)
class _SearchEntry:
    root: str
    replies: int
    seq: int
    name: str


def _search_index(db: sqlite3.Connection) -> list[_SearchEntry]:
    """Visible activity and case-folded default names, independent of each user's marks.

    Edited requests, their cancelled replies and redundant start notices fail
    ``VISIBLE``, so none can supply a name, activity or a participant.
    """
    # A task card can be both a standalone thread and the root of later replies.
    # Group before applying the cursor so it can't reappear on a later page.
    rows = db.execute(
        f"""
        WITH activity AS (
            SELECT json_extract(body, '$.reply_root') AS root, seq, 1 AS reply
            FROM messages WHERE json_extract(body, '$.reply_root') IS NOT NULL AND {VISIBLE}
            UNION ALL SELECT id, seq, 0 FROM messages WHERE {STARTS_ALONE}
        )
        SELECT root, sum(reply), max(seq) AS newest FROM activity
        GROUP BY root ORDER BY newest DESC
        """
    )
    # Only the compact entries survive a batch. Keep message bodies out of the sort.
    entries = []
    while batch := rows.fetchmany(MAX_THREADS):
        keys = [key for key, _, _ in batch]
        names = {}
        for key, objective, body, task in db.execute(
            "SELECT id, json_extract(body, '$.thread_title'), json_extract(body, '$.body'), "
            "json_extract(body, '$.work.title') FROM messages "
            f"WHERE id IN ({','.join('?' * len(keys))}) AND {VISIBLE}",
            keys,
        ):
            # An objective is searchable beyond the shortened title shown in the list.
            name = objective or default_title({"body": body, "work": {"title": task}})
            names[key] = str(name).casefold()
        for key, count, seq in batch:
            if key in names:
                entries.append(_SearchEntry(key, count, seq, names[key]))
    return entries


class ConversationSearch:
    """One index per store, built on the first search after a message change."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counter = -1
        self._index: list[_SearchEntry] = []

    def read(self, db: sqlite3.Connection) -> list[_SearchEntry]:
        counter = _message_counter(db)
        with self._lock:
            if counter == self._counter:
                return self._index
            index = _search_index(db)
            # Other readers may still be searching the previous snapshot. Replace
            # it as a whole, and never publish an older or uncommitted snapshot.
            if not db.total_changes and counter > self._counter:
                self._counter = counter
                self._index = index
            return index


def search_conversations(
    db: sqlite3.Connection,
    saved: dict[str, Any],
    query: str,
    *,
    index: ConversationSearch,
    mine: bool,
    rem_id: str,
    before: int | None,
    limit: int,
) -> dict[str, Any]:
    """Search names across the saved chat, without changing the recent list or its cache."""
    from gofer.ui.rem_chat_search import query_terms

    terms = [term.casefold() for term in query_terms(query)]
    if not terms:
        return {"conversation_threads": [], "next": None}
    limit = max(1, min(limit, 30))
    marks = saved.get("threads") or {}
    entries = index.read(db)

    def matches() -> Iterator[tuple[str, tuple[int, int]]]:
        for entry in entries:
            if before is not None and entry.seq >= before:
                continue
            # Renames and resets update settings without changing any message.
            mark = marks.get(entry.root)
            title = mark.get("title") if isinstance(mark, dict) else None
            name = str(title).casefold() if title else entry.name
            if all(term in name for term in terms):
                yield entry.root, (entry.replies, entry.seq)

    # Resolve participants only for name matches, in bounded batches. One extra
    # filtered match tells us whether to offer another page.
    candidates = matches()
    found: dict[str, _Summary] = {}
    while batch := dict(islice(candidates, limit + 1)):
        for key, summary in _summaries(db, batch).items():
            if (mine and not summary.involved) or (rem_id and rem_id not in summary.speakers):
                continue
            if len(found) == limit:
                page = _listed_threads(db, saved, found)
                return {"conversation_threads": page, "next": page[-1]["seq"]}
            found[key] = summary
    return {"conversation_threads": _listed_threads(db, saved, found), "next": None}


def _read_seq(value: Any) -> int:
    if type(value) is not int or value < 1:
        raise ValueError("read_seq must be a positive integer")
    return value


def _mark_read(mark: dict[str, Any], through: int, newest: int) -> None:
    # Requests may arrive out of order. Never acknowledge a future reply or
    # clear a manual unread on a newer snapshot.
    mark["read_seq"] = max(int(mark.get("read_seq") or 0), min(through, newest))
    if through >= newest:
        mark.pop("unread", None)


def read_threads(db: sqlite3.Connection, saved: dict[str, Any], reads: Any) -> dict[str, Any]:
    """Mark only the listed threads through their displayed sequences.

    A thread pinned or removed since the list was shown is left alone.
    """
    if not isinstance(reads, list) or not 1 <= len(reads) <= MAX_THREADS:
        raise ValueError(f"Choose between 1 and {MAX_THREADS} conversation threads")
    shown: dict[str, int] = {}
    for item in reads:
        if not isinstance(item, dict) or item.keys() != {"root_id", "read_seq"}:
            raise ValueError("Each conversation read needs a root_id and read_seq")
        root = item["root_id"]
        if not isinstance(root, str) or not 0 < len(root) <= 128 or root in shown:
            raise ValueError("Name each conversation thread once by its first message's ID")
        shown[root] = _read_seq(item["read_seq"])

    marks = dict(saved.get("threads") or {})
    for root, (_, newest) in _groups_by_id(db, list(shown)).items():
        mark = dict(marks.get(root) or {})
        if not mark.get("pinned"):
            _mark_read(mark, shown[root], newest)
            marks[root] = mark
    return {**saved, "threads": marks}


def _rename_thread(
    db: sqlite3.Connection, root: str, mark: dict[str, Any], change: dict[str, Any]
) -> None:
    """Compare the displayed name inside the transaction that writes the marks.

    A reply sequence cannot detect a rename and changes on every new reply.
    """
    title = change.get("title")
    if not isinstance(title, str) or len(title) > 200:
        raise ValueError("A conversation thread's name is text of at most 200 characters")
    title = " ".join(title.split())
    if "expected_title" not in change:  # Older clients
        mark["title"] = title
        return
    expected = change["expected_title"]
    if not isinstance(expected, str) or not 0 < len(expected) <= 200:
        raise ValueError("Supply the conversation name shown before editing")
    # An unchanged draft or a retry after a lost receipt, including a reset.
    current = mark.get("title", "")
    if title == expected or title == current:
        return
    if not current:
        row = db.execute("SELECT body FROM messages WHERE id=?", (root,)).fetchone()
        if row is None:
            raise KeyError(root)
        current = default_title(json.loads(row[0]))
        if title == current:
            return
    if expected != current:
        raise RemConflict(f"The name changed to “{current}”.")
    mark["title"] = title


def change_thread(
    db: sqlite3.Connection, saved: dict[str, Any], root: str, change: dict[str, Any]
) -> dict[str, Any]:
    """[saved] with one group's pin, name or read mark changed, as [change] asks.

    [change] may hold ``pinned`` (bool), ``title`` (text; empty goes back to the default
    name) and ``read`` (bool). A rename can include the original displayed ``expected_title``.
    A read covers the displayed ``read_seq`` or, for older clients,
    the whole thread. Raises ``KeyError`` when [root] starts no group, ``ValueError`` for a
    change it can't make.
    """
    newest = db.execute(
        f"SELECT max(seq) FROM messages WHERE json_extract(body, '$.reply_root')=? AND {VISIBLE}",
        (root,),
    ).fetchone()[0]
    if newest is None:
        # A task's card no one has answered yet: the thread is that card alone.
        newest = _alone(db, [root]).get(root)
    if newest is None:
        raise KeyError(root)
    marks = dict(saved.get("threads") or {})
    mark = dict(marks.get(root) or {})
    if "pinned" in change:
        if not isinstance(change["pinned"], bool):
            raise ValueError("pinned is true or false")
        mark["pinned"] = change["pinned"]
    if "title" in change or "expected_title" in change:
        _rename_thread(db, root, mark, change)
    if "read" in change:
        if not isinstance(change["read"], bool):
            raise ValueError("read is true or false")
        if change["read"]:
            _mark_read(mark, _read_seq(change.get("read_seq", newest)), newest)
        else:
            mark["unread"] = True
    mark = {key: value for key, value in mark.items() if value not in ("", False, None)}
    if mark:
        marks[root] = mark
    else:
        marks.pop(root, None)
    return {**saved, "threads": marks}
