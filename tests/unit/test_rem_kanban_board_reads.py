"""The board reads only the tickets it may show and counts the rest in SQL.

The reference below is the board as it was before: it decoded every ticket ever filed on
each poll. The board must still answer with exactly the same JSON.
"""

import json
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from gofer.ui import rem_kanban, rems
from gofer.ui import rem_objectives as objectives_store
from gofer.ui.rem_home_store import RemHomeStore, encode
from gofer.ui.rem_kanban import (
    OPEN_STATUSES,
    RemKanban,
    _participants,
    new_ticket,
    read_tickets,
    rem_assignment,
    rem_nodes,
    rem_ticket_usage,
    ticket_view,
    tickets_by_id,
    usable_projects,
    wait_ids,
)

BASE = datetime(2026, 12, 1, tzinfo=UTC)


def _newest(ticket: dict[str, Any]) -> str:
    return str(ticket.get("updated_at") or ticket.get("created_at") or "")


def reference_board(kanban: RemKanban) -> dict[str, Any]:
    """RemKanban.board before it read only what it shows (dev 83f9994f), unchanged."""
    with kanban.store.read() as db:
        config = kanban.store.setting(db, "config")
        stored = [
            t for t in read_tickets(db) if (t.get("proposal") or {}).get("state") != "declined"
        ]
        spent = rem_ticket_usage(db, stored, kanban.data_dir)
        shown_ids = {t["id"] for t in stored}
        extra = tickets_by_id(db, (i for t in stored for i in wait_ids(t) if i not in shown_ids))
        nodes = rem_nodes([*stored, *extra.values()])
        everyone = rems.everyone(db, kanban.store)
        names = {str(item["id"]): str(item["name"]) for item in everyone}
        assignments = {
            identity: rem_assignment(db, rems.ScopedStore(kanban.store, identity))
            for identity in names
        }
        usables = {
            identity: usable_projects(config, saved) for identity, saved in assignments.items()
        }
        objectives = {
            identity: objectives_store.read(db, rems.ScopedStore(kanban.store, identity))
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
    opened = sorted((t for t in tickets if t["status"] in OPEN_STATUSES), key=_newest)
    closed = sorted((t for t in tickets if t["status"] not in OPEN_STATUSES), key=_newest)
    shown: list[dict[str, Any]] = []
    used = 0
    for ticket in [*reversed(opened), *list(reversed(closed))[: rem_kanban.CLOSED_TICKETS]]:
        used += len(ticket["description"]) + 700
        used += sum(len(w["title"]) + 120 for w in ticket["waits_for"])
        if used > rem_kanban.BOARD_BYTES or len(shown) >= rem_kanban.BOARD_TICKETS:
            break
        shown.append(ticket)
    counts: dict[str, int] = {}
    for ticket in tickets:
        counts[ticket["status"]] = counts.get(ticket["status"], 0) + 1
    return {
        "tickets": shown,
        **participants,
        "earlier": len(tickets) - len(shown),
        "counts": counts,
    }


def at(minutes: int) -> str:
    return (BASE + timedelta(minutes=minutes)).isoformat()


def file_ticket(db: Any, ticket: dict[str, Any]) -> dict[str, Any]:
    # put_ticket stamps updated_at with now(); these tickets keep the times they were given.
    db.execute(
        "INSERT OR REPLACE INTO kanban_tickets VALUES(?,?,?)",
        (ticket["id"], ticket["status"], encode(ticket)),
    )
    return ticket


@pytest.fixture
def big_board(tmp_path: Path) -> tuple[RemKanban, set[str]]:
    """1,000 done and 30 open tickets, filed in shuffled order, a few declined proposals.

    Done tickets share timestamps in threes, so the newest 80 closed end inside a tie, and some
    have no updated_at. Open tickets wait on old done tickets, a declined proposal and a removed
    one.
    """
    store = RemHomeStore(tmp_path)
    shuffle = random.Random(7)
    plan: list[dict[str, Any]] = []
    for i in range(1000):
        stamp = at(i // 3)
        plan.append(
            {
                "title": f"Done {i}",
                "status": "done",
                "description": "x" * (i % 50),
                "created_at": stamp,
                "updated_at": "" if i % 97 == 0 else stamp,
            }
        )
    for i in range(6):
        plan.append(
            {
                "title": f"Declined {i}",
                "status": "cancelled" if i % 2 else "backlog",
                "created_at": at(5000 + i),
                "updated_at": at(5000 + i),
                "proposal": {"state": "declined", "reason": "No"},
            }
        )
    for i in range(5):
        plan.append(
            {
                "title": f"Cancelled {i}",
                "status": "cancelled",
                "created_at": at(990 + i),
                "updated_at": at(332),
            }
        )
    shuffle.shuffle(plan)
    statuses = sorted(OPEN_STATUSES)
    with store.connect() as db:
        filed = [file_ticket(db, new_ticket(db, **fields)) for fields in plan]
        done = sorted(
            (t for t in filed if t["status"] == "done"), key=lambda t: t["title"]
        )  # "Done 0", "Done 1", "Done 10", ...: old and new alike
        declined = next(t for t in filed if t["title"].startswith("Declined"))
        for i in range(30):
            waits = []
            if i % 4 == 0:
                waits = [done[i]["id"], done[i + 1]["id"]]
            if i == 5:
                waits = [declined["id"]]
            if i == 6:
                waits = [done[3]["id"], "removed-ticket"]
            file_ticket(
                db,
                new_ticket(
                    db,
                    title=f"Open {i}",
                    status=statuses[i % len(statuses)],
                    description="Open work " * (i + 1),
                    created_at=at(400 + i),
                    updated_at=at(400 + (i % 7)),
                    waits_for=waits,
                ),
            )
        targets = {i for t in read_tickets(db, *OPEN_STATUSES) for i in wait_ids(t)}
    return RemKanban(store), targets


def counted_loads(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Every JSON text rem_kanban decodes from now on."""
    decoded: list[Any] = []

    def loads(text: Any, *args: Any, **kwargs: Any) -> Any:
        decoded.append(text)
        return json.loads(text, *args, **kwargs)

    monkeypatch.setattr(rem_kanban, "json", SimpleNamespace(loads=loads, dumps=json.dumps))
    return decoded


@pytest.mark.parametrize(
    "limits",
    [{}, {"BOARD_TICKETS": 20}, {"BOARD_TICKETS": 40}, {"BOARD_BYTES": 30_000}],
    ids=["defaults", "tickets-cap-in-open", "tickets-cap-in-closed", "bytes-cap"],
)
def test_the_board_decodes_only_what_it_may_show_and_answers_as_before(
    big_board, monkeypatch, limits
):
    kanban, targets = big_board
    for name, value in limits.items():
        monkeypatch.setattr(rem_kanban, name, value)
    expected = reference_board(kanban)
    decoded = counted_loads(monkeypatch)

    answer = kanban.board()

    assert json.dumps(answer) == json.dumps(expected)
    assert answer["counts"]["done"] == 1000 and answer["counts"]["cancelled"] == 5
    assert sum(answer["counts"].values()) == answer["earlier"] + len(answer["tickets"]) == 1035
    # Waits on old done tickets still read Done; a wait on a declined proposal names it.
    by_title = {t["title"]: t for t in answer["tickets"]}
    if "Open 5" in by_title:
        assert by_title["Open 5"]["waits_for"][0]["title"].startswith("Declined")
    if "Open 8" in by_title:
        assert [w["status"] for w in by_title["Open 8"]["waits_for"]] == ["done", "done"]
    tickets = [t for t in decoded if '"number"' in str(t)]
    assert len(tickets) <= 30 + rem_kanban.CLOSED_TICKETS + len(targets), len(tickets)
    assert len(decoded) == len(tickets)


def test_a_board_with_only_open_tickets_shows_them_newest_first(tmp_path):
    store = RemHomeStore(tmp_path)
    with store.connect() as db:
        for i in range(3):
            file_ticket(db, new_ticket(db, title=f"T{i}", created_at=at(i), updated_at=at(i)))
    answer = RemKanban(store).board()
    assert [t["title"] for t in answer["tickets"]] == ["T2", "T1", "T0"]
    assert answer["counts"] == {"todo": 3} and answer["earlier"] == 0
    assert json.dumps(answer) == json.dumps(reference_board(RemKanban(store)))
