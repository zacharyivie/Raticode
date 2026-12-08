"""Participants on the Kanban board and the project boundaries of self-work."""

import shutil
from pathlib import Path
from typing import Any

import pytest

from gofer.ui import rems
from gofer.ui.rem_home import RemHome
from gofer.ui.rem_kanban import KanbanRefused, read_tickets
from tests.unit.test_device_application import application as application
from tests.unit.test_device_desktop_control import phone as phone
from tests.unit.test_rem_kanban import (
    add,
    at,
    ranked,
    set_options,
    start_new_session,
    tick,
    ticket,
    ticket_or_none,
    wait_for,
)
from tests.unit.test_rem_kanban import api_server as api_server
from tests.unit.test_rem_kanban import board as board
from tests.unit.test_rem_kanban import linked as linked
from tests.unit.test_rem_kanban import (
    settle as settle_tickets,
)


def participant(home: RemHome, identity: str = "rem") -> Any:
    return next(p for p in home.kanban.board()["participants"] if p["participant_id"] == identity)


# Gives a kanban participant its projects.
def assign(home: RemHome, *roots: Any, identity: str = "rem") -> None:
    home.kanban.set_participant_projects(
        "user",
        {
            "participant_id": identity,
            "projects": [str(root) for root in roots],
            "expected_revision": participant(home, identity)["revision"],
        },
    )


def second_project(home: RemHome, project: Path, name: str = "other") -> Path:
    """Open another project that Rem is not assigned to."""
    folder = project.parent / name
    folder.mkdir()
    with home.store.read() as db:
        projects = list(home.store.setting(db, "config")["projects"])
    home.configure(
        {
            "provider": "codex",
            "model": "cli-default",
            "projects": [*projects, {"root": str(folder), "name": name}],
        }
    )
    return folder


def worker_titles(fake: Any) -> list[str]:
    return [
        c["workflow"]["chatThreadTitle"].removeprefix("Rem task: ")
        for c in fake.calls
        if "independent read-only reviewer" not in c["agent_instructions"]
    ]


# Who is on the board --------------------------------------------------------------


def test_only_the_user_can_change_assignments(board):
    home, _, project = board
    with pytest.raises(KanbanRefused) as refused:
        home.kanban.set_participant_projects(
            "rem", {"participant_id": "rem", "projects": [], "expected_revision": 1}
        )
    assert refused.value.code == "unauthorized"
    assert participant(home)["projects"] == [str(project)]


def test_assignments_check_their_revision_and_only_accept_open_projects(board, tmp_path):
    home, _, project = board
    with pytest.raises(KanbanRefused, match="changed"):
        home.kanban.set_participant_projects(
            "user", {"participant_id": "rem", "projects": [], "expected_revision": 0}
        )
    closed = tmp_path / "closed"
    closed.mkdir()
    with pytest.raises(KanbanRefused, match="open projects"):
        assign(home, project, closed)
    with pytest.raises(KanbanRefused):
        assign(home, project, project)
    assert participant(home)["projects"] == [str(project)]


def test_assignments_survive_a_restart_and_clearing_history(board):
    home, _, project = board
    other = RemHome(
        home.data_dir,
        source=home.source,
        jobs=home.jobs,
        steering=home.steering,
        authorize=lambda c, r: None,
        generate=home.generate,
        start=False,
        quiet_seconds=0,
    )
    assert participant(other)["projects"] == [str(project)]
    conversation = home.store.conversation()["conversation"]
    home.clear_history(
        {"request_id": "reset", "conversation_id": conversation["id"], "confirm": True}
    )
    assert participant(home)["projects"] == [str(project)]


# Rem's self-work --------------------------------------------------------------------


def test_with_no_project_assigned_rem_does_no_self_work(board):
    home, fake, project = board
    add(home, "Waiting")
    assign(home)
    at(home, 15)
    tick(home)
    tick(home)
    assert ticket(home, "Waiting")["status"] == "todo" and not fake.calls
    state = home.self_work.view()["state"]
    assert state["mode"] == "waiting" and "Settings > Rem" in state["detail"]
    assert state["assigned_projects"] == 0 and state["outside_projects"] == 1
    assert ticket(home, "Waiting")["self_work_scope"] == "unassigned"
    assign(home, project)
    at(home, 16)
    tick(home)
    assert ticket(home, "Waiting")["running"]
    settle_tickets(home, "Waiting")


def test_todos_outside_rems_projects_wait_and_hold_nothing_back(board):
    home, fake, project = board
    other = second_project(home, project)
    add(home, "Elsewhere", project_dir=str(other))
    add(home, "No folder", project_dir=None)
    add(home, "Inside")
    at(home, 15)
    tick(home)
    settle_tickets(home, "Inside")
    assert ticket(home, "Inside")["status"] == "done"
    for title, scope in (("Elsewhere", "unassigned"), ("No folder", "no_project")):
        current = ticket(home, title)
        assert current["status"] == "todo" and not current["running"]
        assert current["self_work_scope"] == scope
    # With the assigned project's to-dos done, research goes on there and only there.
    wait_for(lambda: not tick(home) and not home.self_work.view()["state"]["active_threads"], 8)
    research = [t for t in worker_titles(fake) if "Research" in t]
    assert len(research) == 4 and all(
        t.endswith(" in project") or " for project" in t for t in research
    )
    assert "Elsewhere" not in worker_titles(fake) and "No folder" not in worker_titles(fake)


def test_auto_pull_takes_backlog_only_from_assigned_projects(board):
    home, fake, project = board
    other = second_project(home, project)
    set_options(home, auto_pull_backlog=True)
    add(home, "Pull me", status="backlog")
    ranked(home, "Pull me")
    add(home, "Not mine", status="backlog", project_dir=str(other))
    at(home, 15)
    tick(home)
    settle_tickets(home, "Pull me")
    assert ticket(home, "Not mine")["status"] == "backlog"
    assert "Not mine" not in worker_titles(fake)


def test_research_and_its_board_stay_inside_the_assigned_project(board):
    home, fake, project = board
    other = second_project(home, project)
    add(home, "Secret plan", project_dir=str(other), status="backlog")
    add(home, "Visible plan", status="backlog")
    at(home, 15)
    tick(home)
    wait_for(lambda: not tick(home) and not home.self_work.view()["state"]["active_threads"], 8)
    research = [
        c
        for c in fake.calls
        if "Research" in c["workflow"]["chatThreadTitle"]
        and "independent read-only reviewer" not in c["agent_instructions"]
    ]
    assert research and all(c["workflow"]["projectName"] == "project" for c in research)
    for call in research:
        # The task's prompt reaches the worker in its instructions.
        prompt = call["agent_instructions"] + " ".join(str(m["body"]) for m in call["messages"])
        assert "Visible plan" in prompt and "Secret plan" not in prompt


def test_duplicates_are_only_merged_within_one_assigned_project(board):
    home, _, project = board
    other = second_project(home, project)
    add(home, "Dark mode", status="backlog")
    add(home, "Support dark mode", status="backlog", project_dir=str(other))
    add(home, "Dark theme toggle", status="backlog", project_dir=str(other))
    add(home, "Add dark theme toggle", status="backlog", project_dir=str(other))
    at(home, 15)
    tick(home)
    assert ticket(home, "Support dark mode")["status"] == "backlog"
    assert ticket(home, "Add dark theme toggle")["status"] == "backlog"
    assign(home, project, other)
    start_new_session(home, 20)
    # Now both are in scope: the same title in different projects is still separate work.
    assert ticket(home, "Support dark mode")["status"] == "backlog"
    assert ticket(home, "Add dark theme toggle")["status"] == "cancelled"


def test_an_assigned_project_that_is_gone_is_skipped_not_started(board):
    home, fake, project = board
    other = second_project(home, project)
    assign(home, project, other)
    add(home, "In gone", project_dir=str(other))
    shutil.rmtree(other)
    at(home, 15)
    tick(home)
    tick(home)
    assert ticket(home, "In gone")["status"] == "todo"
    assert ticket(home, "In gone")["self_work_scope"] == "unavailable"
    assert "In gone" not in worker_titles(fake)
    assert participant(home)["unavailable"] == [str(other)]


def test_a_project_closed_in_raticode_stops_counting(board):
    home, fake, project = board
    other = second_project(home, project)
    assign(home, project, other)
    add(home, "In closed", project_dir=str(other))
    home.configure(
        {
            "provider": "codex",
            "model": "cli-default",
            "projects": [{"root": str(project), "name": "project"}],
        }
    )
    at(home, 15)
    tick(home)
    tick(home)
    assert ticket(home, "In closed")["self_work_scope"] == "unavailable"
    assert "In closed" not in worker_titles(fake)


def test_taking_a_project_away_stops_self_started_work_only(board):
    home, fake, project = board
    fake.hold.clear()
    other = second_project(home, project)
    add(home, "Asked for", project_dir=str(other))
    asked = ticket(home, "Asked for")
    home.kanban.move(
        "user",
        {
            "ticket_id": asked["ticket_id"],
            "expected_revision": asked["revision"],
            "column": "in_progress",
        },
    )
    add(home, "On its own")
    at(home, 15)
    tick(home)
    assert ticket(home, "On its own")["running"] and ticket(home, "Asked for")["running"]
    assign(home)
    fake.hold.set()
    settle_tickets(home, "On its own", "Asked for")
    stopped = ticket(home, "On its own")
    assert stopped["status"] == "blocked" and "no longer assigned" in stopped["block_reason"]
    assert ticket(home, "Asked for")["status"] == "done"


def test_another_rems_tick_leaves_self_work_in_a_project_it_lacks(board):
    home, fake, project = board
    fake.hold.clear()
    other = second_project(home, project)
    assign(home, project, other)
    with home.store.connect() as db:
        cody = rems.add(db, home.store, {"name": "Cody", "projects": [str(project)]})["id"]
    add(home, "Only Rem's", project_dir=str(other))
    at(home, 15)
    tick(home)
    started = ticket(home, "Only Rem's")
    assert started["running"]
    with home.store.read() as db:
        stored = next(t for t in read_tickets(db) if t["title"] == "Only Rem's")
    run_id = stored["claim"]["run_id"]
    with home.store.read() as db:
        before = home.store.get(db, "runs", run_id)

    def unchanged() -> None:
        with home.store.read() as db:
            run = home.store.get(db, "runs", run_id)
        # A worker that started meanwhile moves the run from queued to executing on its own,
        # sooner or later depending on the computer's load; that is the run going on.
        assert run["state"] in {"queued", "executing"}, run["state"]
        assert run["epoch"] == before["epoch"]
        assert "no longer assigned" not in str(run.get("stop_reason") or "")

    # Cody has only the first project; its pass must not end the default Rem's work.
    home.self_work_for(cody).tick()
    unchanged()
    # Nor can Cody stop the default Rem's run by naming it.
    home.self_work_for(cody)._stop_run(run_id)
    unchanged()
    tick(home)
    kept = ticket(home, "Only Rem's")
    assert kept["status"] == "in_progress" and kept["running"]
    # Taking the project away from the default Rem still ends it.
    assign(home, project)
    fake.hold.set()
    settle_tickets(home, "Only Rem's")
    stopped = ticket(home, "Only Rem's")
    assert stopped["status"] == "blocked" and "no longer assigned" in stopped["block_reason"]


def test_a_project_taken_away_just_before_the_claim_is_refused(board):
    home, _, _ = board
    created = add(home, "Race")
    with home.store.read() as db:
        config = home.store.setting(db, "config")
    assign(home)
    assert home.self_work._begin_ticket(created["id"], config) is False
    assert ticket(home, "Race")["status"] == "todo"


def test_research_results_are_discarded_if_the_project_was_taken_away(board):
    from tests.unit.test_rem_kanban import PROPOSAL

    home, fake, project = board
    fake.hold.clear()
    set_options(home, max_threads=1)
    fake.answers["Research new features for project"] = PROPOSAL
    at(home, 15)
    tick(home)
    assert home.self_work.view()["state"]["active_threads"] == 1
    with home.store.read() as db:
        record = home.store.setting(db, "self_work_state")["passes"][0]
    # The run finishes before the boundary check can stop it.
    assert home._finish(record["run_id"], "succeeded", "Done")
    with home.store.connect() as db:
        run = home.store.get(db, "runs", record["run_id"])
        run["worker_result"] = PROPOSAL
        home.store.put(db, "runs", run)
    assign(home)
    home.self_work.reconcile()
    fake.hold.set()
    assert ticket_or_none(home, "Voice shortcuts") is None
    notes = [n["text"] for n in home.self_work.view()["report"]["notes"]]
    assert any("no longer assigned" in n for n in notes)


def test_a_research_worker_cannot_touch_tickets_in_another_project(board):
    home, fake, project = board
    other = second_project(home, project)
    home_ticket = add(home, "Mine", status="backlog")
    outside = add(home, "Theirs", status="backlog", project_dir=str(other))
    from gofer.ui.rem_kanban import put_ticket

    with home.store.connect() as db:
        put_ticket(
            db,
            {
                **outside,
                "created_by": "self_work",
                "proposal": {"state": "pending"},
                "revision": 1,
            },
        )
    fake.answers["Research new features for project"] = (
        '```json\n{"proposals":[],"duplicates":['
        f'{{"ticket_id":"{outside["id"]}","duplicate_of":"{home_ticket["id"]}","reason":"Same"}}'
        "]}\n```"
    )
    at(home, 15)
    tick(home)
    wait_for(lambda: not tick(home) and not home.self_work.view()["state"]["active_threads"], 8)
    assert ticket(home, "Theirs")["status"] == "backlog"


def test_explicit_requests_work_without_an_assignment(board):
    home, _, project = board
    assign(home)
    add(home, "Do this now", project_dir=str(project))
    created = ticket(home, "Do this now")
    home.kanban.move(
        "user",
        {
            "ticket_id": created["ticket_id"],
            "expected_revision": created["revision"],
            "column": "in_progress",
        },
    )
    assert ticket(home, "Do this now")["running"]
    settle_tickets(home, "Do this now")
    assert ticket(home, "Do this now")["status"] == "done"


def test_a_full_set_of_outside_proposals_does_not_block_new_ones(board):
    from tests.unit.test_rem_kanban import PROPOSAL, add_proposal

    home, fake, project = board
    other = second_project(home, project)
    for number in range(12):
        add_proposal(home, f"Outside idea {number} unique{number}", project_dir=str(other))
    fake.answers["Research new features for project"] = PROPOSAL
    at(home, 15)
    tick(home)
    wait_for(lambda: not tick(home) and ticket_or_none(home, "Voice shortcuts") is not None, 8)
    assert ticket(home, "Voice shortcuts")["proposed"] is True


# The phone's interface and the desktop's ----------------------------------------------


def catalog_id(send: Any) -> str:
    return str(send("desktop.read", "overview")["value"]["projects"][0]["project_id"])


def link_project(home: RemHome, app: Any, peer: str, name: str = "") -> tuple[str, str]:
    """The phone's first catalog project, opened and assignable in Rem."""
    catalog = app.desktop.projects(peer)
    key, project = next(iter(catalog.items()))
    with home.store.read() as db:
        projects = list(home.store.setting(db, "config")["projects"])
    home.configure(
        {
            "provider": "codex",
            "model": "cli-default",
            "projects": [*projects, {"root": project["root"], "name": project["name"]}],
        }
    )
    return key, project["root"]


def test_phone_sees_participants_without_any_folder_paths(linked):
    app, peer, _, send, home, _ = linked
    assert send("desktop.read", "overview")["value"]["kanban_participants"] is True
    key, root = link_project(home, app, peer)
    value = send("desktop.read", "kanban.board")["value"]
    people = {p["participant_id"]: p for p in value["participants"]}
    assert key in people["rem"]["assignable"]
    # Rem's assigned test project isn't in this phone's catalog, so it's only counted.
    assert people["rem"]["projects"] == [] and people["rem"]["hidden_projects"] == 1
    assert all("root" not in p for p in value["projects"])
    assert any(p["project_id"] == key for p in value["projects"])
    assert home.data_dir.name not in str(value) and root not in str(value)


def test_phone_changes_assignments_and_keeps_projects_it_cannot_see(linked):
    app, peer, _, send, home, _ = linked
    key, root = link_project(home, app, peer)
    before = participant(home)["projects"]
    changed = send(
        "desktop.action",
        "kanban.participant",
        {"participant_id": "rem", "projects": [key], "expected_revision": 1},
    )
    assert changed["ok"], changed
    assert set(participant(home)["projects"]) == {root, *before}
    assert (
        send(
            "desktop.action",
            "kanban.participant",
            {"participant_id": "rem", "projects": [], "expected_revision": 1},
        )["code"]
        == "conflict"
    )
    assert (
        send(
            "desktop.action",
            "kanban.participant",
            {"participant_id": "rem", "projects": ["nope"], "expected_revision": 2},
        )["code"]
        == "invalid"
    )
    assert (
        send(
            "desktop.action",
            "kanban.participant",
            {"participant_id": "ghost", "projects": [], "expected_revision": 2},
        )["code"]
        == "not_found"
    )


def test_phone_ticket_reports_its_project_id(linked):
    app, peer, _, send, home, _ = linked
    key, root = link_project(home, app, peer)
    add(home, "Phone project", project_dir=root)
    value = send("desktop.read", "kanban.board")["value"]
    item = next(t for t in value["tickets"] if t["title"] == "Phone project")
    assert item["project_id"] == key and "project_dir" not in item


def test_phone_needs_its_device_permission_for_assignments(linked):
    app, peer, _, send, _, _ = linked
    app.desktop.enable(peer, False)
    assert (
        send("desktop.action", "kanban.participant", {"participant_id": "rem"})["code"]
        == "unauthorized"
    )


def test_desktop_route_requires_authentication_and_reports_conflicts(api_server):
    request, service = api_server
    body = {"participant_id": "rem", "projects": [], "expected_revision": 0}
    assert (
        request("POST", "/api/rem/kanban/participant", authenticated=False, body=body).status == 401
    )
    assert request("POST", "/api/rem/kanban/participant", body=body).status == 200
    conflict = request("POST", "/api/rem/kanban/participant", body=body)
    assert conflict.status == 409 and conflict.json()["code"] == "conflict"
