"""Rem's chat as conversation threads, the way a Teams channel groups posts and replies.

A message joins a thread, the group of replies under its first message (its root):

- the user's reply joins the thread of the message it replies to (``refers_to``);
- Rem's answer to a request joins the request's thread, so every prompt a Rem answers
  becomes a thread, and its tasks and files show on the outside of it;
- every message about a task (its Started card, a Scheduled card, a restart's notice, an
  update, a follow-up with new instructions) joins the thread the task already has, its
  first message's, so a task started again from a later message still lands there; a new
  task joins the request it came from (``task_origin``). Only a task with neither, such
  as one self-work starts, starts a thread of its own, listed with no replies until it
  has some (``STARTS_ALONE``).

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
from collections.abc import Callable, Iterable
from typing import Any

from gofer.ui import rems

# What a stored message's group needs of an earlier one: its role and its own root.
Known = Callable[[str], "tuple[str, str] | None"]

# The most replies one group sends beyond what the chat already holds, newest kept.
MAX_EXTRA_REPLIES = 200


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
    work = item.get("work")
    if item.get("role") == "user" or not isinstance(work, dict) or not work.get("task_id"):
        return None
    identity = str(item["id"])
    task_id = str(work["task_id"])
    first = db.execute(
        "SELECT id FROM messages WHERE json_extract(body, '$.work.task_id')=? AND id!=? "
        "AND seq<? AND id NOT LIKE 'reply-%' AND id NOT LIKE 'files-%' ORDER BY seq LIMIT 1",
        (task_id, identity, before if before is not None else 2**62),
    ).fetchone()
    if first:
        return str(first[0])
    run_id = str(work.get("run_id") or "")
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
    return resolve(db, item, base, asked, stored_root(db))


# Named anew whenever the rules change, so stored messages are grouped by the newest.
STAMPED_SETTING = "reply_roots_stamped_3"


def stamp_existing(db: sqlite3.Connection) -> int:
    """Give messages written before groups existed their ``reply_root``, oldest first.

    Runs once per data folder. Only IDs and reply links are read, never whole bodies,
    and only messages that join a group are rewritten. Returns how many were.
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
    for seq, identity, role, refers_to, rem_id, root, work in db.execute(
        "SELECT seq, id, json_extract(body, '$.role'), json_extract(body, '$.refers_to'), "
        "json_extract(body, '$.rem_id'), json_extract(body, '$.reply_root'), "
        "json_extract(body, '$.work') FROM messages ORDER BY seq"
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
            root = resolve(db, item, base, asked, seen.get, before=int(seq))
            if root:
                stamped.append((root, identity))
        seen[identity] = (role, str(root or ""))
    db.executemany("UPDATE messages SET body=json_set(body, '$.reply_root', ?) WHERE id=?", stamped)
    return len(stamped)


def extras(
    db: sqlite3.Connection,
    messages: list[dict[str, Any]],
    hidden: Callable[[list[dict[str, Any]]], set[str]],
) -> list[dict[str, Any]]:
    """The roots and replies of the groups [messages] touch that aren't among them.

    The chat sends its newest messages and pages back through the rest, so a group can
    start long before what was sent, or have replies in a page not read yet. These come
    with it, oldest first, so every group the chat shows is whole. [hidden] names the
    stored messages the chat leaves out.
    """
    shown = {str(m["id"]) for m in messages}
    roots = {str(m["reply_root"]) for m in messages if m.get("reply_root")} | shown
    if not roots:
        return []
    marks = ",".join("?" * len(roots))
    rows = db.execute(
        "SELECT seq, body FROM messages WHERE json_extract(body, '$.reply_root') IN "
        f"({marks}) ORDER BY seq",
        sorted(roots),
    ).fetchall()
    members: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    for seq, body in rows:
        message = json.loads(body)
        members.setdefault(str(message["reply_root"]), []).append((int(seq), message))
    wanted: dict[str, tuple[int, dict[str, Any]]] = {}
    for root, items in members.items():
        for seq, message in items[-MAX_EXTRA_REPLIES:]:
            if message["id"] not in shown:
                wanted[message["id"]] = (seq, message)
        if root not in shown and root not in wanted:
            row = db.execute("SELECT seq, body FROM messages WHERE id=?", (root,)).fetchone()
            if row:
                wanted[root] = (int(row[0]), json.loads(row[1]))
    found = [message for _, message in sorted(wanted.values(), key=lambda item: item[0])]
    for message in found:
        message.pop("diagnostic", None)
    gone = hidden(found)
    return [m for m in found if m["id"] not in gone]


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
    card of every task the group carries (the root's own first), and the files the root and
    its replies show, once each, in the order they first appear.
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
            if isinstance(work, dict) and work.get("task_id"):
                key = str(work["task_id"])
                # Kept where the task first shows, with its newest card; message_id is the
                # card that started it, where a click on the task leads.
                start = tasks.get(key, {}).get("message_id", message["id"])
                tasks[key] = {**work, "message_id": start}
            for item in _evidence(message):
                files.setdefault(_file_key(item), item)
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
# A task in one of these states shows the group's spinner.
RUNNING_STATES = ("queued", "executing", "verifying", "repairing", "cancelling")
# A Rem message showing a task that joined no group, such as the card of a task self-work
# starts: it starts a conversation thread of its own before anyone replies, listed with no
# replies. Read through the reply_root index, which holds only the chat's top-level messages.
STARTS_ALONE = (
    "json_extract(body, '$.reply_root') IS NULL "
    "AND json_extract(body, '$.work.task_id') IS NOT NULL "
    "AND coalesce(json_extract(body, '$.role'), 'rem') != 'user'"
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
    """A group's name until the user renames it: its root's first line, shortened."""
    text = str(message.get("body") or "")
    line = next((part.strip() for part in text.splitlines() if part.strip()), "")
    line = " ".join(line.lstrip("#>*- ").split())
    if not line:
        work = message.get("work")
        line = str(work.get("title") or "") if isinstance(work, dict) else ""
    if len(line) > TITLE_MAX:
        line = line[: TITLE_MAX - 1].rstrip() + "…"
    return line or "Conversation"


def conversation_threads(db: sqlite3.Connection, saved: dict[str, Any]) -> list[dict[str, Any]]:
    """The groups of replies, newest activity first, as the side pane lists them.

    Each is ``{id, title, renamed, pinned, unread, involved, for_you, running, replies,
    updated_at, seq, started_by, rems}``: ``id`` is its root message, ``seq`` and
    ``updated_at`` its newest message's, ``involved`` whether the user wrote its root or any
    reply, ``for_you`` whether it is unread and involved (the pane's For you group),
    ``started_by`` ``"user"`` or the ID of the Rem that wrote the root, and ``rems`` the ID
    of every Rem that wrote in it, in the order each first did.
    [saved] is the ``THREADS_SETTING`` value.
    """
    found = saved.get("threads")
    marks: dict[str, Any] = found if isinstance(found, dict) else {}
    baseline = int(saved.get("baseline") or 0)
    rows = db.execute(
        "SELECT json_extract(body, '$.reply_root') AS root, count(*), max(seq) FROM messages "
        "WHERE root IS NOT NULL GROUP BY root ORDER BY max(seq) DESC LIMIT ?",
        (MAX_THREADS,),
    ).fetchall()
    groups = {str(root): (int(count), int(seq)) for root, count, seq in rows}
    # A task's card that no one has answered yet is a thread too, with no replies, as new
    # as the card. Every thread newer than the oldest listed starts among these newest.
    for identity, seq in _alone(db, newest=MAX_THREADS).items():
        groups.setdefault(identity, (0, seq))
    pinned = {
        str(key) for key, mark in marks.items() if isinstance(mark, dict) and mark.get("pinned")
    }
    ranked = sorted(groups, key=lambda key: groups[key][1], reverse=True)
    groups = {key: groups[key] for key in ranked[:MAX_THREADS] if key not in pinned} | {
        key: groups[key] for key in ranked if key in pinned
    }
    missing = sorted(key for key in pinned if key not in groups)
    if missing:
        marks_sql = ",".join("?" * len(missing))
        for root, count, seq in db.execute(
            "SELECT json_extract(body, '$.reply_root') AS root, count(*), max(seq) FROM messages "
            f"WHERE root IN ({marks_sql}) GROUP BY root",
            missing,
        ):
            groups[str(root)] = (int(count), int(seq))
        for identity, seq in _alone(db, [key for key in missing if key not in groups]).items():
            groups[identity] = (0, seq)
    if not groups:
        return []
    keys = sorted(groups)
    places = ",".join("?" * len(keys))
    roots = {
        str(identity): json.loads(body)
        for identity, body in db.execute(
            f"SELECT id, body FROM messages WHERE id IN ({places})", keys
        )
    }
    newest = {
        int(seq): (str(role or "rem"), str(created or ""))
        for seq, role, created in db.execute(
            "SELECT seq, json_extract(body, '$.role'), json_extract(body, '$.created_at') "
            f"FROM messages WHERE seq IN ({','.join('?' * len(groups))})",
            [seq for _, seq in groups.values()],
        )
    }
    busy = {
        str(task)
        for (task,) in db.execute(
            f"SELECT task FROM runs WHERE state IN ({','.join('?' * len(RUNNING_STATES))})",
            RUNNING_STATES,
        )
    }
    running: set[str] = set()
    # The groups the user started or wrote in: unread, they go in For you.
    involved: set[str] = set()
    # Every Rem that wrote in each group, in the order each first wrote there.
    speakers: dict[str, dict[str, None]] = {}
    for root, identity, role, rem_id, task in db.execute(
        "SELECT json_extract(body, '$.reply_root'), id, json_extract(body, '$.role'), "
        "json_extract(body, '$.rem_id'), json_extract(body, '$.work.task_id') "
        f"FROM messages WHERE json_extract(body, '$.reply_root') IN ({places}) "
        f"OR id IN ({places}) ORDER BY seq",
        [*keys, *keys],
    ):
        key = str(root or identity)
        if task is not None and str(task) in busy:
            running.add(key)
        if role == "user":
            involved.add(key)
        else:
            speakers.setdefault(key, {})[str(rem_id or rems.DEFAULT_ID)] = None
    listed: list[dict[str, Any]] = []
    for key, (count, seq) in groups.items():
        root = roots.get(key)
        if root is None:
            continue
        kept = marks.get(key)
        mark: dict[str, Any] = kept if isinstance(kept, dict) else {}
        role, created = newest.get(seq, ("rem", ""))
        read = max(baseline, int(mark.get("read_seq") or 0))
        title = str(mark.get("title") or "")
        unread = bool(mark.get("unread")) or (seq > read and role != "user")
        listed.append(
            {
                "id": key,
                "title": title or default_title(root),
                "renamed": bool(title),
                "pinned": bool(mark.get("pinned")),
                "unread": unread,
                # The user started it or replied in it. Unread, it is listed in For you, above
                # Unread; read, in Read like any other; new activity brings it back to For you.
                "involved": key in involved,
                "for_you": unread and key in involved,
                "running": key in running,
                "replies": count,
                "updated_at": created or str(root.get("created_at") or ""),
                "seq": seq,
                "rem_id": str(root.get("rem_id") or ""),
                # Who wrote its first message: "user", or the Rem that did.
                "started_by": "user"
                if root.get("role") == "user"
                else str(root.get("rem_id") or rems.DEFAULT_ID),
                "rems": list(speakers.get(key, {})),
            }
        )
    listed.sort(key=lambda item: int(item["seq"]), reverse=True)
    return listed


def change_thread(
    db: sqlite3.Connection, saved: dict[str, Any], root: str, change: dict[str, Any]
) -> dict[str, Any]:
    """[saved] with one group's pin, name or read mark changed, as [change] asks.

    [change] may hold ``pinned`` (bool), ``title`` (text; empty goes back to the default
    name) and ``read`` (bool: read marks everything in it so far, unread marks it until it
    is read again). Raises ``KeyError`` when [root] starts no group, ``ValueError`` for a
    change it can't make.
    """
    newest = db.execute(
        "SELECT max(seq) FROM messages WHERE json_extract(body, '$.reply_root')=?", (root,)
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
    if "title" in change:
        title = change["title"]
        if not isinstance(title, str) or len(title) > 200:
            raise ValueError("A conversation thread's name is text of at most 200 characters")
        mark["title"] = " ".join(title.split())
    if "read" in change:
        if not isinstance(change["read"], bool):
            raise ValueError("read is true or false")
        if change["read"]:
            mark["read_seq"] = int(newest)
            mark.pop("unread", None)
        else:
            mark["unread"] = True
    mark = {key: value for key, value in mark.items() if value not in ("", False, None)}
    if mark:
        marks[root] = mark
    else:
        marks.pop(root, None)
    return {**saved, "threads": marks}
