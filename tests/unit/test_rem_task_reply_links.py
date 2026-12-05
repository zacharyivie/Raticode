"""A task's update replies to the message that started it, and a cancelled request can be edited."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, cast

import pytest

from gofer.ui.rem_home import RemHome
from gofer.ui.rem_home_models import RemConflict
from gofer.ui.rem_home_store import task_start_message
from gofer.ui.rem_self_work import ticket_with_project
from tests.unit.test_rem_home import home as home
from tests.unit.test_rem_home import recipe


def _messages(home: RemHome) -> list[dict[str, Any]]:
    return cast(list[dict[str, Any]], home.store.conversation()["messages"])


def _stored(home: RemHome, identity: str) -> dict[str, Any]:
    """A message as stored, including one the chat leaves out."""
    message = home.store.find_message(identity)
    assert message is not None
    return message


def _message(home: RemHome, identity: str) -> dict[str, Any]:
    return next(m for m in _messages(home) if m["id"] == identity)


def test_a_finished_task_update_replies_to_the_message_that_started_it(
    home: RemHome, tmp_path: Path
):
    task = home.create_task({"request_id": "create", **recipe(tmp_path)})["task"]
    run = task["active_run"]
    with home.store.connect() as db:
        # Other chat in between: the update still replies to the task's own start.
        home.store.message(db, "What else is running?", identity="other", role="user")
        home.store.message(db, "Nothing else.", identity="reply-other")
    assert home._finish(run["id"], "succeeded", "The audit is ready.", epoch=run["epoch"])
    home.deliver_outcomes()
    update = _messages(home)[-1]
    assert update["kind"] == "task_update"
    assert update["refers_to"] == f"queued-{run['id']}"
    # Both apps get the usual reply preview, so the quote shows and jumps to the start.
    assert update["referenced"]["id"] == f"queued-{run['id']}"
    assert update["referenced"]["role"] == "rem"
    assert update["referenced"]["title"] == task["title"]


def test_a_repaired_runs_later_update_replies_to_the_same_start(home: RemHome, tmp_path: Path):
    task = home.create_task({"request_id": "create", **recipe(tmp_path)})["task"]
    run = task["active_run"]
    with home.store.connect() as db:
        stored = home.store.get(db, "runs", run["id"])
        # A later update of the run (its next epoch) is not where it started.
        home.store.message(
            db,
            "Blocked.",
            identity=f"finished-{run['id']}-0",
            kind="task_update",
            work=home.store.work(stored),
        )
        assert task_start_message(db, {**stored, "epoch": 1}) == f"queued-{run['id']}"


def test_a_run_without_its_own_card_replies_to_its_first_card_or_its_request(
    home: RemHome, tmp_path: Path
):
    task = home.create_task({"request_id": "create", **recipe(tmp_path)})["task"]
    run = task["active_run"]
    with home.store.connect() as db:
        stored = home.store.get(db, "runs", run["id"])
        db.execute("DELETE FROM messages WHERE id=?", (f"queued-{run['id']}",))
        home.store.message(db, "Please audit it.", identity="asked", role="user")
        # Without any card, the request it was delegated from.
        delegated = {
            **stored,
            "recipe": {**stored["recipe"], "delegation_context": {"source_message_id": "asked"}},
        }
        assert task_start_message(db, delegated) == "asked"
        # A follow-up's own message carrying the run's card comes first.
        home.store.message(
            db, "Follow up on it.", identity="follow-up", work=home.store.work(stored)
        )
        assert task_start_message(db, delegated) == "follow-up"
        # Nothing to reply to: no link.
        db.execute("DELETE FROM messages WHERE id IN ('asked','follow-up')")
        assert task_start_message(db, delegated) is None


def test_a_self_work_outcome_replies_to_its_start_notice(home: RemHome, tmp_path: Path):
    task = home.create_task({"request_id": "create", **recipe(tmp_path)})["task"]
    run = task["active_run"]
    with home.store.connect() as db:
        stored = home.store.get(db, "runs", run["id"])
        home.self_work._post_outcome(db, {**stored, "state": "succeeded"}, "Ranked 4 tickets.")
    update = _message(home, f"finished-{run['id']}-{run['epoch']}")
    assert update["refers_to"] == f"queued-{run['id']}"
    assert update["referenced"]["id"] == f"queued-{run['id']}"


def _answer(home: RemHome) -> None:
    """Answer the pending request as the tick does: each reply gets a fresh Cancel."""
    home.conversation_cancel = threading.Event()
    home._reply()


def _cancelled(home: RemHome, identity: str, body: str) -> None:
    home.submit_message({"request_id": identity, "body": body})
    assert home.cancel_reply({"message_id": identity})["cancelled"] is True


def test_editing_the_cancelled_request_replaces_it_and_starts_a_new_reply(home: RemHome):
    home.generate = lambda prompt, config, cancel: {"reply": "Here is the summary."}
    with home.store.connect() as db:
        home.store.message(db, "The deploy failed.", identity="rem-1")
    home.submit_message({"request_id": "ask", "body": "Summarize the repo", "refers_to": "rem-1"})
    assert home.cancel_reply({"message_id": "ask"})["cancelled"] is True
    assert [m["id"] for m in _messages(home)][-2:] == ["ask", "reply-ask"]

    accepted = home.submit_message(
        {
            "request_id": "ask-2",
            "body": "Summarize the frontend",
            "refers_to": "rem-1",
            "replaces": "ask",
        }
    )
    assert accepted["accepted"] is True
    shown = _messages(home)
    # The edit takes the request's place; the request and its "Cancelled." note leave the chat.
    assert [m["id"] for m in shown] == ["rem-1", "ask-2"]
    assert shown[-1]["replaces"] == "ask" and shown[-1]["refers_to"] == "rem-1"
    assert home.store.conversation()["conversation"]["pending"] == "ask-2"
    # Both stay stored, marked, and search leaves them out too.
    assert _stored(home, "ask")["replaced_by"] == "ask-2"
    assert _stored(home, "reply-ask")["replaced_by"] == "ask-2"
    assert home.store.search("repo")["results"] == []
    # The edit is answered as a new request.
    _answer(home)
    assert _messages(home)[-1]["body"] == "Here is the summary."


def test_only_the_last_cancelled_request_can_be_replaced(home: RemHome):
    home.generate = lambda prompt, config, cancel: {"reply": "Done."}
    # A request Rem read and answered can't be replaced: the edit is refused, and nothing changes.
    home.submit_message({"request_id": "answered", "body": "Hi"})
    home._reply()
    with pytest.raises(RemConflict, match="Rem has already read this message"):
        home.submit_message({"request_id": "new-1", "body": "Hello", "replaces": "answered"})
    assert "replaced_by" not in _stored(home, "answered")
    assert home.store.find_message("new-1", waiting=True) is None
    # A cancelled request with a later message after it can't be replaced either.
    _cancelled(home, "old", "First try")
    home.submit_message({"request_id": "later", "body": "Something else"})
    _answer(home)
    home.submit_message({"request_id": "new-2", "body": "Second try", "replaces": "old"})
    assert "replaced_by" not in _stored(home, "old")
    assert [m["id"] for m in _messages(home)][-4:] == ["reply-old", "later", "reply-later", "new-2"]


def test_self_work_start_notices_name_the_tickets_project():
    assert ticket_with_project("REM-3", {"project_dir": "/work/Raticode"}) == (
        "REM-3 (project: Raticode)"
    )
    assert ticket_with_project("REM-4", {"project_dir": None}) == "REM-4 (no project)"
