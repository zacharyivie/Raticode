"""A ticket's history begins with who created it and which Rem it is assigned to."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from gofer.ui import rems
from gofer.ui.rem_home import RemHome
from gofer.ui.rem_home_models import TicketRequest
from gofer.ui.rem_kanban import get_ticket, put_ticket
from tests.unit.test_rem_home import home  # noqa: F401

CODY = "Security reviews that create backlog tickets for Rem to fix."


@pytest.fixture
def cody(home: RemHome, tmp_path: Path) -> dict[str, Any]:  # noqa: F811
    """An added Rem whose instructions say its tickets are for Rem, as in the user's report."""
    project = tmp_path / "raticode"
    project.mkdir()
    home.configure({"projects": [{"root": str(project)}]})
    listing = home.change_rems(
        "add", {"name": "Cody", "projects": [str(project)], "instructions": CODY}
    )
    return {"id": listing["added"]["id"], "project": str(project)}


def history(home: RemHome, ticket_id: str) -> list[dict[str, Any]]:  # noqa: F811
    entries: list[dict[str, Any]] = home.kanban.timeline({"ticket_id": ticket_id, "scope": "rem"})[
        "comments"
    ]
    return entries


def first(home: RemHome, ticket_id: str) -> str:  # noqa: F811
    entries = history(home, ticket_id)
    assert entries[0]["kind"] == "created" and entries[0]["id"] == f"created-{ticket_id}"
    return str(entries[0]["title"])


def forget_creator(home: RemHome, ticket_id: str) -> None:  # noqa: F811
    """Make the ticket look like one filed before Raticode recorded its creating Rem."""
    with home.store.connect() as db:
        ticket = get_ticket(db, ticket_id)
        ticket.pop("created_by_rem", None)
        put_ticket(db, ticket)


def test_a_ticket_you_create_says_you_created_it(home: RemHome, cody: dict[str, Any]) -> None:  # noqa: F811
    made = home.kanban.act("user", {"action": "create", "title": "Fix the login"}, "u1")
    ticket = (made or {})["ticket"]
    entries = history(home, ticket["id"])
    assert entries[0]["title"] == "Ticket created by you and assigned to Rem."
    assert entries[0]["author"] == "user" and entries[0]["author_name"] == "You"
    # It is dated when the ticket was created.
    assert entries[0]["at"] == ticket["created_at"]
    given = home.kanban.act(
        "user", {"action": "create", "title": "Audit", "assignee_id": "Cody"}, "u2"
    )
    assert first(home, (given or {})["ticket"]["id"]) == (
        "Ticket created by you and assigned to Cody."
    )
    # A comment comes after it.
    home.kanban.act(
        "user",
        {"action": "comment", "ticket_id": ticket["id"], "body": "Seen twice"},
        "u3",
    )
    assert [e["kind"] for e in history(home, ticket["id"])] == ["created", "comment"]


def test_a_ticket_the_default_rem_creates_names_rem(home: RemHome) -> None:  # noqa: F811
    made = home.kanban.act("rem", {"action": "create", "title": "Tidy the docs"}, "r1")
    ticket = (made or {})["ticket"]
    assert ticket["created_by_rem"] == "rem"
    entries = history(home, ticket["id"])
    assert entries[0]["title"] == "Ticket created by Rem and assigned to Rem."
    assert entries[0]["author"] == "rem" and entries[0]["author_name"] == "Rem"


def test_a_ticket_cody_creates_for_rem_says_so(home: RemHome, cody: dict[str, Any]) -> None:  # noqa: F811
    """The user's example: Cody filed it, its instructions gave it to Rem."""
    with rems.acting_as(cody["id"]):
        _, changed = home.kanban.apply_changes(
            [TicketRequest(action="create", title="Check the token", project_dir=cody["project"])],
            "m-cody",
        )
    chat_ticket = changed[0]["ticket_id"]
    assert first(home, chat_ticket) == "Ticket created by Cody and assigned to Rem."
    assert history(home, chat_ticket)[0]["author_name"] == "Cody"

    # Cody's self-work research files its proposals the same way, with no acting Rem set.
    run = {
        "id": "cody-research",
        "worker_result": "```json\n"
        + json.dumps({"proposals": [{"title": "Sanitize link targets"}], "duplicates": []})
        + "\n```",
    }
    record = {"title": "Security review", "target": cody["project"], "session_id": "s1"}
    with home.store.connect() as db:
        _, created = home.self_work_for(cody["id"])._ingest(db, run, record, {cody["project"]})
    proposed = created[0]["ticket_id"]
    assert first(home, proposed) == "Ticket created by Cody and assigned to Rem."
    # Moving the ticket to another Rem changes who it says it's assigned to, not who made it.
    shown = next(t for t in home.kanban.board()["tickets"] if t["ticket_id"] == proposed)
    home.kanban.act(
        "user",
        {
            "action": "assign",
            "ticket_id": proposed,
            "expected_revision": shown["revision"],
            "assignee_id": cody["id"],
        },
        "a1",
    )
    assert first(home, proposed) == "Ticket created by Cody and assigned to Cody."


def test_older_tickets_read_their_creator_from_stored_records(
    home: RemHome,  # noqa: F811
    cody: dict[str, Any],
) -> None:
    with rems.acting_as(cody["id"]):
        made = home.kanban.act("rem", {"action": "create", "title": "Old Cody ticket"}, "c1")
    chat_ticket = (made or {})["ticket"]["id"]
    forget_creator(home, chat_ticket)
    # The board's "ticket added" row named Cody.
    assert first(home, chat_ticket) == "Ticket created by Cody and assigned to Rem."

    # A self-work proposal names the run that proposed it; the run names its Rem.
    with home.store.connect() as db:
        db.execute(
            "INSERT INTO runs(id, task, occurrence, state, body) VALUES(?,?,?,?,?)",
            (
                "run-old",
                "task-old",
                "occ-old",
                "succeeded",
                json.dumps({"id": "run-old", "rem_id": cody["id"]}),
            ),
        )
        db.execute("DELETE FROM self_work_report")
        ticket = get_ticket(db, chat_ticket)
        ticket.update(created_by="self_work", proposal={"state": "pending", "run_id": "run-old"})
        put_ticket(db, ticket)
    assert first(home, chat_ticket) == "Ticket created by Cody and assigned to Rem."

    # Nothing recorded says which Rem: it doesn't guess.
    with home.store.connect() as db:
        ticket = get_ticket(db, chat_ticket)
        ticket["proposal"] = {"state": "pending"}
        put_ticket(db, ticket)
    assert first(home, chat_ticket) == "Ticket created by a Rem and assigned to Rem."

    # A user's ticket from before needs nothing more: created_by says it was you.
    made = home.kanban.act("user", {"action": "create", "title": "Mine"}, "u9")
    mine = (made or {})["ticket"]["id"]
    forget_creator(home, mine)
    assert first(home, mine) == "Ticket created by you and assigned to Rem."


def test_a_removed_rem_keeps_its_name_as_creator(home: RemHome, cody: dict[str, Any]) -> None:  # noqa: F811
    with rems.acting_as(cody["id"]):
        made = home.kanban.act(
            "rem", {"action": "create", "title": "Cody's own", "assignee_id": "Cody"}, "c2"
        )
    ticket_id = (made or {})["ticket"]["id"]
    assert first(home, ticket_id) == "Ticket created by Cody and assigned to Cody."
    home.change_rems("remove", {}, cody["id"])
    # Its open tickets went back to Rem; the history still says Cody made it.
    assert first(home, ticket_id) == "Ticket created by Cody and assigned to Rem."
