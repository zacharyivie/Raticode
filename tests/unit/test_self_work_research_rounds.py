"""Self-work keeps its threads busy through a long session by researching in rounds.

Regression for 13 Nov 2026: in a self-work window that ran for hours, the user's messages never
ended the session, so research ran once per project and angle and self-work then sat at one
thread "out of work" until the window ended. Now a new round starts an hour after the last one
began, as long as the last round found something new. Fake providers and isolated data only.
"""

import json
from pathlib import Path
from typing import Any

from gofer.ui import rems
from gofer.ui.rem_home import RemHome
from tests.unit.test_rem_kanban import at, research_run, set_options, tick, wait_for
from tests.unit.test_rem_kanban import board as board
from tests.unit.test_rem_pause_resume import reply_to
from tests.unit.test_rem_self_work_windows import Clock, decide
from tests.unit.test_self_work_fill import quiet, worker_titles

ANGLES = (
    "Research new features for project",
    "Research reliability problems in project",
    "Research speed and upkeep in project",
    "Research design and module depth in project",
)


def ideas(*titles: str) -> str:
    body = ",".join(f'{{"title":"{t}","description":"d","why":"w"}}' for t in titles)
    return 'Done.\n```json\n{"proposals":[' + body + '],"duplicates":[]}\n```'


def research_runs(fake: Any) -> list[str]:
    return [t for t in worker_titles(fake) if t.startswith("Research")]


def detail(home: RemHome) -> str:
    return str(home.self_work.view()["state"]["detail"])


def notes(home: RemHome) -> list[str]:
    return [n["text"] for n in home.self_work.view()["report"]["notes"]]


def window(home: RemHome, clock: Clock) -> None:
    """Self-work on for eight hours, starting at once: the user's messages don't end it."""
    set_options(home, enabled=False, max_threads=4)
    decide(
        home,
        "window",
        "enable self-work until 5 PM",
        {"action": "schedule", "end": {"at": clock.at(hours=8)}},
    )


def test_a_long_window_researches_again_after_an_hour_instead_of_running_dry(board):
    home, fake, _ = board
    clock = Clock(home)
    for number, title in enumerate(ANGLES):
        fake.answers[title] = ideas(f"Idea {number} a")
    window(home, clock)
    clock.to(minutes=1)
    tick(home)
    wait_for(lambda: quiet(home), 8)
    assert len(research_runs(fake)) == 4
    assert detail(home).startswith("Out of work for now")
    # The user is around and chatting: in a window that doesn't end the session.
    reply_to(home, "chat", "How's it going?")
    clock.to(minutes=31)
    for _ in range(5):
        tick(home)
    assert len(research_runs(fake)) == 4, "a new round waits an hour after the last began"
    # An hour after the first round began, a new round fills the threads again.
    for number, title in enumerate(ANGLES):
        fake.answers[title] = ideas(f"Idea {number} b")
    clock.to(minutes=62)
    tick(home)
    wait_for(lambda: quiet(home), 8)
    assert len(research_runs(fake)) == 8
    assert any(n.startswith("Started research round 2") for n in notes(home))
    # Each round is its own run, never the earlier round's run again.
    with home.store.read() as db:
        occurrences = [
            row[0]
            for row in db.execute("SELECT occurrence FROM runs WHERE occurrence LIKE 'research:%'")
        ]
    assert len(occurrences) == len(set(occurrences)) == 8


def test_a_round_that_finds_nothing_new_ends_research_for_the_session(board):
    home, fake, _ = board
    clock = Clock(home)
    for number, title in enumerate(ANGLES):
        fake.answers[title] = ideas(f"Only idea {number}")
    window(home, clock)
    clock.to(minutes=1)
    tick(home)
    wait_for(lambda: quiet(home), 8)
    # Round two finds the same ideas again, so it adds nothing new.
    clock.to(minutes=62)
    tick(home)
    wait_for(lambda: quiet(home), 8)
    assert len(research_runs(fake)) == 8
    clock.to(hours=3)
    for _ in range(5):
        tick(home)
    # No third round: research would only repeat itself.
    assert len(research_runs(fake)) == 8
    assert "found nothing new" in detail(home)
    # The note says how many ideas wait for the user, since only they can unlock that work.
    assert "4 ideas wait for your approval" in detail(home)


def test_waiting_proposals_still_stop_new_rounds_while_auto_approval_is_off(board):
    home, fake, _ = board
    clock = Clock(home)
    # Five ideas from each angle: 20 waiting, past the 12 that stop research.
    for number, title in enumerate(ANGLES):
        fake.answers[title] = ideas(*(f"Idea {number}-{i}" for i in range(5)))
    window(home, clock)
    clock.to(minutes=1)
    tick(home)
    wait_for(lambda: quiet(home), 8)
    clock.to(hours=2)
    for _ in range(5):
        tick(home)
    assert len(research_runs(fake)) == 4
    assert detail(home).startswith("Stopped researching")


FEATURES = "Research new features for project"


def juno(home: RemHome, project: Path, *, with_project: bool) -> str:
    """Juno, a second Rem working in another project, and in Rem's too when asked."""
    other = project.parent / "other"
    other.mkdir()
    home.configure(
        {
            "projects": [
                {"root": str(project), "name": "project"},
                {"root": str(other), "name": "other"},
            ]
        }
    )
    projects = [str(other), *([str(project)] if with_project else [])]
    return str(home.change_rems("add", {"name": "Juno", "projects": projects})["added"]["id"])


def research_naming(home: RemHome, fake: Any, assignee: str) -> dict[str, Any]:
    """Rem researches its project and proposes a ticket naming ``assignee``; the ticket."""
    proposal = {"title": "Pin the updater", "description": "d", "why": "w", "assignee_id": assignee}
    fake.answers[FEATURES] = (
        "Done.\n```json\n" + json.dumps({"proposals": [proposal], "duplicates": []}) + "\n```"
    )
    at(home, 15)
    tick(home)

    def filed() -> dict[str, Any] | None:
        with home.store.read() as db:
            for (body,) in db.execute("SELECT body FROM kanban_tickets"):
                ticket = json.loads(body)
                if ticket["title"] == "Pin the updater":
                    # A ticket without assignee_rem is the default Rem's.
                    return {"assignee_rem": rems.DEFAULT_ID, **ticket}
        return None

    wait_for(lambda: not tick(home) and filed() is not None, 8)
    return filed() or {}


def test_a_proposal_naming_a_rem_without_the_project_goes_to_the_usual_owner(board):
    """Research reads web pages, so injected text could name which Rem gets a ticket and its
    description. A named Rem that doesn't work in the project is dropped and recorded."""
    home, fake, project = board
    other = juno(home, project, with_project=False)
    ticket = research_naming(home, fake, other)
    with home.store.read() as db:
        usual = rems.ticket_owner(db, home.store, "rem", str(project))
    assert ticket["project_dir"] == str(project)
    assert ticket["assignee_rem"] == usual != other
    run = research_run(home, FEATURES)
    assert run is not None
    repaired = run["repaired_proposals"]
    assert [(r["title"], r["dropped_assignee"]) for r in repaired] == [("Pin the updater", other)]
    assert repaired[0]["reason"] == ("assignee_id: Juno doesn't work in project; given to Rem")
    assert any(
        n.startswith("Used the proposal “Pin the updater” only in part: assignee_id: Juno")
        for n in notes(home)
    )


def test_a_proposal_naming_a_rem_with_the_project_still_goes_to_that_rem(board):
    home, fake, project = board
    other = juno(home, project, with_project=True)
    ticket = research_naming(home, fake, "Juno")
    assert ticket["assignee_rem"] == other
    run = research_run(home, FEATURES)
    assert run is not None
    assert not run.get("repaired_proposals")
