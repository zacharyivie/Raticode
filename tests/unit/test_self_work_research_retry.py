"""A retry uses the same run, even after self-work reported its first failure."""

from typing import Any

import pytest

from gofer.ui import rems
from gofer.ui.rem_home import RemHome
from gofer.ui.rem_kanban import read_tickets
from tests.unit.test_rem_kanban import add, tick, wait_for
from tests.unit.test_rem_kanban import board as board
from tests.unit.test_rem_pause_resume import run_of
from tests.unit.test_self_work_auto_approve import ideas


def research(home: RemHome, project: str, owner: str, *, board_on: bool = True) -> dict[str, Any]:
    work = home.self_work_for(owner)
    with rems.acting_as(owner):
        goal = work.change_objectives({"action": "add", "text": "Improve picture editing"})
        angle = "objective:" + goal["items"][0]["id"]
        work._begin_session()
        with work.store.read() as db:
            config = work.store.setting(db, "config")
        assert work._begin_research(project, angle, config, [], board=board_on)
        with work.store.read() as db:
            (record,) = work.store.setting(db, "self_work_state")["passes"]
        work._end_session()
    return dict(record)


def test_retried_research_files_proposals_once_for_the_original_rem(board):
    home, fake, project = board
    owner = home.change_rems("add", {"name": "Astra", "projects": [str(project)]})["added"]["id"]
    work = home.self_work_for(owner)
    record = research(home, str(project), owner)
    run_id = record["run_id"]
    for index, reason in enumerate(["Unknown configuration field", "Missing session ID"]):
        assert home._finish(run_id, "blocked", reason)
        work.reconcile()
        with work.store.read() as db:
            assert not work.store.setting(db, "self_work_state")["passes"]
        # A follow-up can come from outside the Rem that started the research.
        retry = home.instruct(
            record["thread_id"], {"request_id": f"retry-{index}", "body": "Retry"}
        )
        assert retry["run"]["id"] == run_id

    add(home, "Edit ear shapes", status="backlog")
    fake.answers[record["title"]] = ideas("Edit ear shapes", "Preview picture colors")
    wait_for(lambda: not tick(home) and run_of(home, run_id)["state"] == "succeeded")
    work.reconcile()
    work.reconcile()
    with home.store.read() as db:
        tickets = read_tickets(db)
        run = home.store.get(db, "runs", run_id)
    assert sorted(t["title"] for t in tickets) == ["Edit ear shapes", "Preview picture colors"]
    ticket = next(t for t in tickets if t["title"] == "Preview picture colors")
    assert ticket["assignee_rem"] == ticket["created_by_rem"] == owner
    assert ticket["objective_id"] == record["objective"]
    assert ticket["proposal"]["round"] == record["session_id"]
    assert ticket["proposal"]["run_id"] == run_id
    assert ticket["proposal"]["state"] == "pending"
    assert [ref["ticket_id"] for ref in run["tickets"]] == [ticket["id"]]
    updates = [
        m for m in home.store.conversation()["messages"] if m["id"] == f"finished-{run_id}-2"
    ]
    assert len(updates) == 1 and updates[0]["work"]["tickets"] == run["tickets"]


def test_retry_review_keeps_the_board_choice_from_the_start_of_research(board):
    home, _, project = board
    record = research(home, str(project), "rem", board_on=False)
    run_id = record["run_id"]
    home._update(
        run_id,
        state="verifying",
        worker_result=ideas("Preview picture colors"),
        verification_thread_id="interrupted-review",
    )
    assert home._finish(run_id, "cancelled", "Review stopped")
    home.self_work.reconcile()
    home.retry_review(run_id, {"request_id": "review-again"})
    assert home._finish(run_id, "succeeded", "Reviewed")
    home.self_work.reconcile()
    assert not home.kanban.board()["tickets"]
    update = next(
        m for m in home.store.conversation()["messages"] if m["id"] == f"finished-{run_id}-1"
    )
    assert "Preview picture colors" in update["body"]


@pytest.mark.parametrize("change", ["same", "project", "type"])
def test_concurrent_retry_keeps_only_matching_research(board, monkeypatch, change):
    home, _, project = board
    record = research(home, str(project), "rem")
    run_id = record["run_id"]
    assert home._finish(run_id, "blocked", "Provider stopped")
    connect = home.store.connect
    patch = {}
    if change == "project":
        other = project.parent / "other"
        other.mkdir()
        patch["project_dir"] = str(other)
    elif change == "type":
        patch["type"] = "errand"

    def retry_before_write(*, write=True):
        if write:
            monkeypatch.setattr(home.store, "connect", connect)
            home.instruct(
                record["thread_id"],
                {"request_id": "resume", "body": "Continue"},
                recipe_patch=patch,
            )
        return connect(write=write)

    monkeypatch.setattr(home.store, "connect", retry_before_write)
    home.self_work.reconcile()
    home._update(run_id, worker_result=ideas("Preview picture colors"))
    assert home._finish(run_id, "succeeded", "Reviewed")
    home.self_work.reconcile()
    titles = [t["title"] for t in home.kanban.board()["tickets"]]
    if change == "same":
        assert titles == ["Preview picture colors"]
        assert not home.store.outbox()
    else:
        assert not titles
        assert [entry["run_id"] for entry in home.store.outbox()] == [run_id]


def test_retry_after_its_rem_is_removed_reports_to_the_default_rem(board):
    home, _, project = board
    owner = home.change_rems("add", {"name": "Astra", "projects": [str(project)]})["added"]["id"]
    record = research(home, str(project), owner)
    run_id = record["run_id"]
    assert home._finish(run_id, "blocked", "Missing session ID")
    home.self_work_for(owner).reconcile()
    home.change_rems("remove", {}, owner)

    retry = home.instruct(record["thread_id"], {"request_id": "after-removal", "body": "Retry"})
    assert retry["run"]["id"] == run_id
    with home.store.read() as db:
        # Nothing reconciles a removed Rem's own state, so the retry never goes there.
        assert not home.store.setting(db, rems.scoped("self_work_state", owner))
    home._update(run_id, worker_result=ideas("Preview picture colors"))
    assert home._finish(run_id, "succeeded", "Reviewed")
    home.self_work.reconcile()
    home.self_work.reconcile()

    with home.store.read() as db:
        (ticket,) = read_tickets(db)
        run = home.store.get(db, "runs", run_id)
    assert ticket["title"] == "Preview picture colors"
    # The removed Rem's tickets and objectives went to the default Rem; so does this one.
    assert ticket.get("assignee_rem", rems.DEFAULT_ID) == rems.DEFAULT_ID
    assert ticket["objective_id"] == record["objective"]
    assert ticket["proposal"]["run_id"] == run_id
    assert [ref["ticket_id"] for ref in run["tickets"]] == [ticket["id"]]
    updates = [
        m
        for m in home.store.conversation()["messages"]
        if m["id"].startswith(f"finished-{run_id}-") and m["id"] != f"finished-{run_id}-0"
    ]
    assert len(updates) == 1 and updates[0]["work"]["tickets"] == run["tickets"]
    with home.store.read() as db:
        assert not home.store.setting(db, "self_work_state").get("passes")
