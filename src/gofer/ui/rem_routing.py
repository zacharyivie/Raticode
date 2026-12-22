"""Which Rem answers each message, and each added Rem's own reply lane.

Raticode's rules decide who answers each message (``rems.py`` holds the word rules).
Rules 1-3 are plain code (``decide``): as the unread messages are read, a message they
give to an added Rem goes straight into its lane (``direct``), with no turn or model call
by the default Rem. The default Rem reads the rest:

1. ``@Name`` in the message, or a message opening with "Name,": that Rem. Several
   names give the message to each of them.
2. A reply (``refers_to``) to a Rem's message: that Rem.
3. Board tickets the message names, all assigned to one added Rem: that Rem.
4. A project the message names that added Rems have: a short routing call to the
   default Rem's chat model picks among them, or keeps it for the default Rem when it is
   a quick question. Without an answer, a quick question stays and work goes to the first.
5. Everything else stays with the default Rem.

A message given to an added Rem goes into that Rem's lane: its own ``conversation@<id>``
setting with the same ``pending``/``processed``/``turn_state`` fields the default Rem's
conversation has, answered on its own thread, so several Rems reply at the same time.
Messages given to a Rem while its lane replies get a reply of their own beside that one
(rem_reply_slots), up to its limit; only past it do they queue for the lane.
The user's message records ``routed_to`` (and ``auto_routed`` when Rem chose), which
the apps show as a small "Auto-routed to NAME" line; the default Rem posts nothing. When
the routing call failed or named no Rem and work went to the first Rem with the project,
it also records ``route_guess``, and the line says Rem couldn't decide. Send to… under the
line hands the message to another Rem (``mark_sent``): it then records ``sent_by_you``.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from collections.abc import Callable, Collection, Mapping, Sequence
from typing import Any

from gofer.ui import rem_objectives as objectives_store
from gofer.ui import rem_unread as unread_chat
from gofer.ui import rems
from gofer.ui.rem_kanban import ticket_keys

log = logging.getLogger(__name__)


def lane_key(rem_id: str) -> str:
    return rems.scoped("conversation", rem_id)


def _enabled(
    db: sqlite3.Connection, store: Any, listed: list[dict[str, Any]]
) -> dict[str, list[str]]:
    return {
        str(item["id"]): list(
            store.setting(db, rems.scoped("self_work_projects", str(item["id"]))).get("projects")
            or []
        )
        for item in listed
    }


def _objectives(
    db: sqlite3.Connection, store: Any, listed: list[dict[str, Any]]
) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for item in listed:
        scoped = rems.ScopedStore(store, str(item["id"]))
        found[str(item["id"])] = [
            str(entry.get("text") or "")
            for entry in objectives_store.open_items(objectives_store.read(db, scoped))
        ][:6]
    return found


def _ticket_owner(db: sqlite3.Connection, text: str) -> str | None:
    """The one added Rem every ticket the message names is assigned to, if any."""
    owners: set[str] = set()
    for key in ticket_keys(text):
        if not key.startswith("REM-"):
            continue
        row = db.execute(
            "SELECT json_extract(body, '$.assignee_rem') FROM kanban_tickets "
            "WHERE json_extract(body, '$.number')=?",
            (int(key.split("-", 1)[1]),),
        ).fetchone()
        if row is not None:
            owners.add(str(row[0] or rems.DEFAULT_ID))
    return owners.pop() if len(owners) == 1 else None


def decide(
    db: sqlite3.Connection,
    store: Any,
    read: list[dict[str, Any]],
    projects: Sequence[Mapping[str, Any]],
    listed: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, tuple[list[str], bool]], dict[str, set[str]]]:
    """Rules 1-3 and 5, in plain code: who answers each of ``read`` without asking a model.

    Returns the routes decided (message id -> (Rem ids, whether Rem chose)) and, for the
    messages only the routing call can place (rule 4), the Rems it may pick from. A
    message already routed when it was read keeps its ``routed_to``.
    """
    listed = rems.everyone(db, store) if listed is None else listed
    if not any(item["id"] != rems.DEFAULT_ID for item in listed):
        return {str(m["id"]): ([rems.DEFAULT_ID], False) for m in read}, {}
    enabled = _enabled(db, store, listed)
    known = {str(item["id"]) for item in listed}
    routes: dict[str, tuple[list[str], bool]] = {}
    undecided: dict[str, set[str]] = {}
    for message in read:
        identity = str(message["id"])
        text = str(message.get("body") or "")
        earlier = [str(i) for i in message.get("routed_to") or [] if str(i) in known]
        if earlier:
            routes[identity] = (earlier, bool(message.get("auto_routed")))
            continue
        # A workflow or queued request goes to the Rem it names, else to Rem.
        if message.get("source") not in {None, "phone"}:
            target = str(message.get("rem_id") or rems.DEFAULT_ID)
            routes[identity] = ([target if target in known else rems.DEFAULT_ID], False)
            continue
        named = rems.mentioned(text, listed)
        if named:
            routes[identity] = (named, False)
            continue
        referred = str(message.get("refers_to") or "")
        if referred:
            row = db.execute(
                "SELECT json_extract(body, '$.rem_id'), json_extract(body, '$.role') "
                "FROM messages WHERE id=?",
                (referred,),
            ).fetchone()
            if row is not None and row[1] != "user" and row[0] in known:
                routes[identity] = ([str(row[0])], False)
                continue
        owner = _ticket_owner(db, text)
        if owner and owner != rems.DEFAULT_ID and owner in known:
            routes[identity] = ([owner], True)
            continue
        roots = rems.named_projects(text, list(projects))
        choices = rems.candidates(roots, enabled, listed) if roots else []
        if choices:
            undecided[identity] = set(choices)
            continue
        routes[identity] = ([rems.DEFAULT_ID], False)
    return routes, undecided


def waiting_for(
    db: sqlite3.Connection,
    store: Any,
    waiting: list[dict[str, Any]],
    projects: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """The Rems the user's unread ``waiting`` messages go to, in the Rems list's order.

    Named for the chat's waiting line: "Cody is waiting for you to finish typing". A
    message only the routing call can place counts for the default Rem, which makes that
    call. Empty with no added Rems, where the line names nobody.
    """
    listed = rems.everyone(db, store)
    if len(listed) < 2:
        return []
    typed = [entry for entry in waiting if unread_chat.typed(entry)]
    routes, undecided = decide(db, store, typed, projects, listed)
    wanted = {target for targets, _ in routes.values() for target in targets}
    if undecided or not wanted:
        wanted.add(rems.DEFAULT_ID)
    return [item for item in listed if str(item["id"]) in wanted]


def route(
    store: Any,
    read: list[dict[str, Any]],
    projects: Sequence[Mapping[str, Any]],
    ask: Callable[[str, str], Mapping[str, Any]] | None,
    guessed: set[str] | None = None,
) -> dict[str, tuple[list[str], bool]]:
    """Who answers each of ``read``: message id -> (Rem ids, whether Rem chose).

    ``ask(system, prompt)`` makes the routing call, only for messages ``decide`` can't
    place; it may raise, and its answer is kept only where it names a Rem that message
    may go to. With no added Rems nothing is asked and every message stays with the
    default Rem. Work the call couldn't place goes to the first Rem with the project it
    names; those messages' ids are added to ``guessed``.
    """
    with store.read() as db:
        listed = rems.everyone(db, store)
        routes, undecided = decide(db, store, read, projects, listed)
        if not undecided:
            return routes
        enabled = _enabled(db, store, listed)
        objectives = _objectives(db, store, listed)
    asked = [m for m in read if str(m["id"]) in undecided]
    picked: dict[str, str] = {}
    if ask is not None:
        try:
            raw = ask(rems.ROUTE_RULES, rems.route_prompt(asked, listed, enabled, objectives))
            picked = rems.read_routes(raw, asked, undecided)
        except Exception as exc:  # noqa: BLE001 - the word rules still route it
            log.warning("Rem's routing call failed; using the word rules: %s", exc)
    for message in asked:
        identity = str(message["id"])
        if identity in picked:
            target = picked[identity]
        elif rems.quick_question(str(message.get("body") or "")):
            target = rems.DEFAULT_ID
        else:
            target = sorted(undecided[identity], key=[str(i["id"]) for i in listed].index)[0]
            if guessed is not None:
                guessed.add(identity)
        routes[identity] = ([target], target != rems.DEFAULT_ID)
    return routes


def mark_routed(
    db: sqlite3.Connection,
    routes: Mapping[str, tuple[list[str], bool]],
    guessed: Collection[str] = (),
) -> None:
    """Record on each user message who it went to, for the apps' small note and filter.

    A message in ``guessed`` went to the first Rem with its project because Rem couldn't
    decide (``route``): it records ``route_guess`` too.
    """
    for identity, (targets, chosen) in routes.items():
        if targets == [rems.DEFAULT_ID] and not chosen:
            continue
        row = db.execute("SELECT body FROM messages WHERE id=?", (identity,)).fetchone()
        if row is None:
            continue
        message = json.loads(row[0])
        message["routed_to"] = targets
        if chosen:
            message["auto_routed"] = True
            if identity in guessed:
                message["route_guess"] = True
        db.execute(
            "UPDATE messages SET body=? WHERE id=?",
            (json.dumps(message, ensure_ascii=False, sort_keys=True), identity),
        )


def mark_sent(db: sqlite3.Connection, message: dict[str, Any], rem_id: str) -> dict[str, Any]:
    """Record that the user sent their read ``message`` to ``rem_id`` with Send to….

    It goes to that Rem alone, and the apps' note says the user sent it, not Rem. Returns
    the message as stored now.
    """
    changed = {k: v for k, v in message.items() if k not in {"auto_routed", "route_guess"}}
    changed.update(routed_to=[rem_id], sent_by_you=True)
    db.execute(
        "UPDATE messages SET body=? WHERE id=?",
        (json.dumps(changed, ensure_ascii=False, sort_keys=True), str(message["id"])),
    )
    return changed


def direct(
    db: sqlite3.Connection,
    store: Any,
    entries: list[dict[str, Any]],
    projects: Sequence[Mapping[str, Any]],
) -> dict[str, tuple[list[str], bool]]:
    """The routes of ``entries`` that go to an added Rem by plain code, read straight to it.

    Used as Rem reads the unread messages: a message such as "@Cody fix the build" goes to
    Cody's lane then, so the default Rem never takes a turn or a model call for it. A
    message only the routing call can place, or one for the default Rem alone, is left out.
    """
    routes, _ = decide(db, store, entries, projects)
    return {
        identity: (targets, chosen)
        for identity, (targets, chosen) in routes.items()
        if any(target != rems.DEFAULT_ID for target in targets)
    }


def give_all(
    db: sqlite3.Connection,
    store: Any,
    routes: Mapping[str, tuple[list[str], bool]],
    owner: str,
) -> dict[str, list[str]]:
    """Hand each routed message to every added Rem it goes to; returns Rem id -> message ids."""
    handed: dict[str, list[str]] = {}
    for identity, (targets, _) in routes.items():
        for target in targets:
            if target != rems.DEFAULT_ID:
                handed.setdefault(target, []).append(identity)
    for target, ids in handed.items():
        give(db, store, target, ids, owner)
    return handed


def give(db: sqlite3.Connection, store: Any, rem_id: str, ids: list[str], owner: str) -> None:
    """Hand messages to an added Rem's lane: answered now, in its lane or beside its reply.

    While the lane replies they get a reply of their own beside it (rem_reply_slots); only
    when that Rem already writes as many replies as it may do they wait for the lane.
    """
    from gofer.ui import rem_reply_slots as reply_slots

    key = lane_key(rem_id)
    lane = store.setting(db, key)
    if lane.get("turn_state") != "replying":
        start(lane, ids, owner)
    elif reply_slots.room(db, store, rem_id):
        reply_slots.start(db, store, ids, owner, rem_id)
        return
    else:
        lane["queued"] = [*(lane.get("queued") or []), *ids]
    store.set_setting(db, key, lane)


def start(lane: dict[str, Any], ids: list[str], owner: str) -> None:
    lane.pop("batch", None)
    lane.update(unread_chat.reading_state(ids, owner), draft_reply=None)


def next_queued(db: sqlite3.Connection, store: Any, rem_id: str, owner: str) -> bool:
    """Start a free lane's queued messages; True when it has something to answer."""
    from gofer.ui import rem_reply_slots as reply_slots

    key = lane_key(rem_id)
    lane = store.setting(db, key)
    queued = [str(i) for i in lane.get("queued") or []]
    if lane.get("turn_state") == "replying" and queued and reply_slots.room(db, store, rem_id):
        # One of its replies finished, so what waited for room is answered beside the lane.
        lane["queued"] = []
        reply_slots.start(db, store, queued, owner, rem_id)
        store.set_setting(db, key, lane)
    if lane.get("turn_state") in {"replying", "resetting"}:
        return bool(lane.get("pending") != lane.get("processed"))
    if not queued:
        return False
    lane["queued"] = []
    start(lane, queued, owner)
    store.set_setting(db, key, lane)
    return True


class LaneWorkers:
    """One reply thread per added Rem's lane, started by the tick."""

    def __init__(self) -> None:
        self.threads: dict[str, threading.Thread] = {}
        self.cancels: dict[str, threading.Event] = {}

    def busy(self, rem_id: str) -> bool:
        thread = self.threads.get(rem_id)
        return bool(thread and thread.is_alive())

    def start(self, rem_id: str, target: Callable[[str], None]) -> None:
        if self.busy(rem_id):
            return
        # A Cancel made before the thread started is kept, so the thread sees it.
        self.cancels.setdefault(rem_id, threading.Event())
        thread = threading.Thread(
            target=target, args=(rem_id,), daemon=True, name=f"rem-lane-{rem_id}"
        )
        self.threads[rem_id] = thread
        thread.start()
