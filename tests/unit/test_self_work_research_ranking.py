"""Research scores the tickets it files, so a ranking run doesn't judge them again.

A research proposal with impact and relevance is stored as a current ranking of its ticket,
tied to the ticket's fingerprint and lasting TRIAGE_FOR. Tickets the user files, research
tickets without scores, edited tickets and expired rankings still go to a ranking run.
"""

import json
from typing import Any

from gofer.ui.rem_home import RemHome
from gofer.ui.rem_kanban import get_ticket
from gofer.ui.rem_self_work import (
    PROPOSAL_FORMAT,
    TRIAGE_FOR,
    read_research,
    ticket_fingerprint,
)
from tests.unit.test_rem_kanban import (
    add,
    at,
    set_options,
    settle,
    tick,
    ticket,
    ticket_or_none,
    wait_for,
)
from tests.unit.test_rem_kanban import board as board
from tests.unit.test_self_work_auto_approve import turn_on

RANK = "Rank the backlog for project"
RESEARCH = "Research new features for project"


def scored(title: str, **scores: Any) -> str:
    body = {
        "proposals": [
            {
                "title": title,
                "description": f"Build {title}",
                "why": f"Users asked for {title}",
                **scores,
            }
        ],
        "duplicates": [],
    }
    return f"Findings.\n```json\n{json.dumps(body)}\n```"


def activity(home: RemHome) -> list[str]:
    return [item["title"] for item in home.self_work.view()["state"]["activity"]]


def quiet(home: RemHome) -> bool:
    return not tick(home) and not home.self_work.view()["state"]["active_threads"]


def stored(home: RemHome, title: str) -> dict[str, Any]:
    with home.store.read() as db:
        found: dict[str, Any] = get_ticket(db, ticket(home, title)["ticket_id"])
    return found


def calls_titled(fake: Any, title: str) -> list[dict[str, Any]]:
    return [
        c
        for c in fake.calls
        if c["workflow"]["chatThreadTitle"] == f"Rem task: {title}"
        and "independent read-only reviewer" not in c["agent_instructions"]
    ]


def filed(home: RemHome, fake: Any, title: str, **scores: Any) -> dict[str, Any]:
    """Let auto-approved research file one ticket, then wait for self-work to go quiet."""
    turn_on(home)
    set_options(home, max_threads=1)
    fake.answers[RESEARCH] = scored(title, **scores)
    at(home, 15)
    wait_for(lambda: not tick(home) and ticket_or_none(home, title) is not None, 8)
    wait_for(lambda: quiet(home), 8)
    return stored(home, title)


# Reading the scores ----------------------------------------------------------------


def test_the_proposal_format_asks_for_impact_and_relevance():
    text = " ".join(PROPOSAL_FORMAT.split())
    assert '"impact":3,"relevance":4' in text
    assert "whole numbers from 1 to 5" in text


def test_research_scores_are_read_and_a_bad_one_is_left_out_without_losing_the_proposal():
    result = read_research(scored("Voice shortcuts", impact=4, relevance=5))
    assert result is not None
    assert (result.proposals[0].impact, result.proposals[0].relevance) == (4, 5)
    result = read_research(scored("Voice shortcuts", impact=6, relevance=5))
    assert result is not None and result.proposals[0].title == "Voice shortcuts"
    assert result.proposals[0].impact is None and result.proposals[0].relevance == 5
    assert "impact" in result.repaired[0]["reason"]


# Filing a scored ticket ----------------------------------------------------------------


def test_a_scored_research_ticket_is_ranked_when_filed_and_pulled_without_a_ranking_run(board):
    home, fake, _ = board
    created = filed(home, fake, "Voice shortcuts", impact=4, relevance=5)
    triage = created["triage"]
    assert (triage["impact"], triage["relevance"], triage["skip"]) == (4, 5, False)
    assert triage["by"] == "research" and triage["reason"] == "Users asked for Voice shortcuts"
    assert triage["fingerprint"] == ticket_fingerprint(created)
    assert home.self_work._ranked(created)
    assert not home.self_work._due_for_ranking({}, created["project_dir"], [created])
    assert ticket(home, "Voice shortcuts")["backlog_score"] == 9
    set_options(home, auto_pull_backlog=True)
    settle(home, "Voice shortcuts", states=("done",))
    assert calls_titled(fake, "Voice shortcuts")
    assert not calls_titled(fake, RANK)


def test_a_research_ticket_without_scores_still_goes_to_a_ranking_run(board):
    home, fake, _ = board
    created = filed(home, fake, "Voice shortcuts")
    assert not created.get("triage")
    fake.hold.clear()
    set_options(home, auto_pull_backlog=True)
    tick(home)
    assert activity(home) == [RANK]
    fake.hold.set()


def test_a_user_ticket_is_still_ranked_and_the_scored_research_ticket_isnt_offered(board):
    home, fake, _ = board
    filed(home, fake, "Voice shortcuts", impact=4, relevance=4)
    add(home, "Fix data loss", status="backlog")
    fake.hold.clear()
    set_options(home, auto_pull_backlog=True)
    tick(home)
    assert activity(home) == [RANK]
    fake.hold.set()
    wait_for(lambda: quiet(home), 8)
    prompts = [c["agent_instructions"] for c in calls_titled(fake, RANK)]
    assert prompts and "Fix data loss" in prompts[0]
    assert "Voice shortcuts" not in prompts[0]


# When the stored ranking stops counting ---------------------------------------------


def test_an_edited_research_ticket_goes_to_a_ranking_run(board):
    home, fake, _ = board
    created = filed(home, fake, "Voice shortcuts", impact=4, relevance=4)
    home.kanban.edit(
        "user",
        {
            "ticket_id": created["id"],
            "expected_revision": ticket(home, "Voice shortcuts")["revision"],
            "description": "Hands-free control of the board",
        },
    )
    assert not home.self_work._ranked(stored(home, "Voice shortcuts"))
    fake.hold.clear()
    set_options(home, auto_pull_backlog=True)
    tick(home)
    assert activity(home) == [RANK]
    fake.hold.set()


def test_a_research_ranking_older_than_triage_for_goes_to_a_ranking_run(board):
    home, fake, _ = board
    created = filed(home, fake, "Voice shortcuts", impact=4, relevance=4)
    at(home, 15 + TRIAGE_FOR.total_seconds() / 60 - 1)
    assert home.self_work._ranked(created)
    at(home, 15 + TRIAGE_FOR.total_seconds() / 60 + 1)
    assert not home.self_work._ranked(created)
    fake.hold.clear()
    set_options(home, auto_pull_backlog=True)
    tick(home)
    assert RANK in activity(home)
    fake.hold.set()
