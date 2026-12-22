"""Self-work's usual unblocking and its retries before research share one module.

The blocked-ticket unblocking used to live on SelfWork with its own copies of the follow-up
text, the chat card and the ticket's unblock record. It now sits in rem_self_work_retries
next to the retries, and both paths write each of those through one function, with the same
wording, message identities and report states as before.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from gofer.ui import rem_self_work_retries as retries
from gofer.ui.rem_kanban import get_ticket
from gofer.ui.rem_self_work import UNATTENDED, SelfWork
from tests.unit.test_rem_kanban import add, at, set_options, settle, tick, ticket, wait_for
from tests.unit.test_rem_kanban import board as board
from tests.unit.test_rem_ticket_chat import messages
from tests.unit.test_self_work_blocked_retries import FOUND, report, stored_run, stuck
from tests.unit.test_ticket_timeline import begin, put_run

MOVED = (
    "review_blocked",
    "check_failure",
    "same_check_failure",
    "unblock_plan",
    "findings_left",
    "sign_in_lapse",
    "sign_in_plan",
    "_note_sign_in_wait",
    "_unblock",
    "record_unblock",
)


def failing(**fields: Any) -> dict[str, Any]:
    """A blocked run whose review failed two of its acceptance checks."""
    return stuck(
        recipe={
            "title": "Export",
            "type": "develop",
            "project_dir": "/p",
            "acceptance_criteria": [
                {"id": "a", "description": "The export button saves a file"},
                {"id": "b", "description": "Lint passes"},
            ],
        },
        criteria=[{"id": "a", "result": "fail"}, {"id": "b", "result": "fail"}],
        **fields,
    )


def test_blocked_ticket_unblocking_lives_in_the_retries_module():
    for name in MOVED:
        assert callable(getattr(retries, name)), name
        assert not hasattr(SelfWork, f"_{name.lstrip('_')}"), name
    # Reading tasks and runs stays on SelfWork; both paths use it.
    assert callable(SelfWork._task) and callable(SelfWork._latest_run)


def test_both_follow_ups_share_the_reason_checks_and_closing_lines():
    run = failing(review_feedback="")
    unblock = retries.unblock_follow_up({"block_reason": "Task failed: two checks."}, run)
    assert unblock == (
        "Rem is picking this blocked ticket back up while the user is away. It was blocked "
        "because: Task failed: two checks.\n"
        "Unresolved checks: The export button saves a file; Lint passes\n"
        "Check what this thread already finished, then finish the task if you can. If it "
        "needs the user or something outside this computer, stop and say exactly what is "
        "needed." + UNATTENDED
    )
    # A ticket with no recorded reason still says why it stopped.
    assert "blocked because: It stopped before finishing.\n" in retries.unblock_follow_up(
        {}, stuck(repairs_used_up=None, review_feedback="")
    )
    retry = retries.follow_up(failing(review_feedback=FOUND), 1, auto=False)
    assert retry.startswith("Rem is retrying this blocked task while the user is away (try 1 ")
    assert "Unresolved checks: The export button saves a file; Lint passes\n" in retry
    assert f"The review's findings:\n{FOUND}\n" in retry
    assert retry.endswith(
        "Check what this thread already finished, fix what blocked it, and finish the task "
        "through the usual path: commit in this task's worktree, pass the project's check and "
        "the review, so the change lands on the project's landing branch. If it needs the user "
        "or something outside this computer, such as an account's credentials, stop and say "
        "exactly what is needed." + UNATTENDED
    )


def test_picking_a_blocked_ticket_back_up_sends_the_shared_follow_up_and_card(board):
    home, fake, _ = board
    set_options(home, max_threads=1)
    fake.failing.add("Broken")
    add(home, "Broken")
    at(home, 15)
    tick(home)
    settle(home, "Broken")
    fake.failing.discard("Broken")
    blocked = ticket(home, "Broken")
    assert blocked["status"] == "blocked"
    wait_for(lambda: not tick(home) and ticket(home, "Broken")["status"] != "blocked", 8)
    [card] = [m for m in messages(home) if m["id"].startswith("resumed-")]
    run = stored_run(home, card["work"]["run_id"])
    assert card["id"] == f"resumed-{run['id']}-{run['epoch']}"
    assert card["body"] == (
        f"Picked {blocked['key']} (project: project) back up while you were away, "
        "with a follow-up in its thread."
    )
    message = run["follow_up_message"]
    assert message.startswith("Rem is picking this blocked ticket back up while the user is away")
    assert message.endswith("stop and say exactly what is needed." + UNATTENDED)
    # The usual unblocking counted the try and recorded the follow-up on the ticket.
    with home.store.read() as db:
        raw = get_ticket(db, blocked["ticket_id"])
    assert raw["unblock"]["action"] == "follow_up"
    assert int(raw["auto_unblocks"]) == 1
    settle(home, "Broken")


def test_a_retry_records_its_try_through_record_unblock_without_a_second_report(board):
    rem, _, _ = board
    current = begin(rem, "Export")
    put_run(
        rem,
        {
            **current,
            "state": "blocked",
            "blocked_phase": "verifying",
            "worker_result": "Implemented it.",
            "summary_short": "The review still has blocking findings.",
            "repair_count": 2,
            "repairs_used_up": "review",
            "review_feedback": FOUND,
            "finished_at": datetime.now(UTC).isoformat(),
        },
    )
    rem.self_work.reconcile()
    at(rem, 15)
    tick(rem)
    with rem.store.read() as db:
        raw = get_ticket(db, ticket(rem, "Export")["ticket_id"])
    assert raw["unblock"]["action"] == "retry"
    assert raw["unblock"]["episode"] == raw["blocked_at"]
    # One "unblocked" entry for the retry: the record itself says nothing more.
    unblocked = [
        w
        for w in report(rem)["work_done"]
        if w.get("ticket_id") == raw["id"] and w["state"] == "unblocked"
    ]
    assert len(unblocked) == 1 and unblocked[0]["summary"].startswith("Retry 1 of 2")
    # The chat card names the ticket with its project, once per run start.
    run = stored_run(rem, current["id"])
    [card] = [m for m in messages(rem) if m["id"].startswith("retried-")]
    assert card["id"] == f"retried-{run['id']}-{run['epoch']}"
    assert card["body"].startswith(f"Retried REM-{raw['number']} (project: ")
    assert [t["key"] for t in card["work"]["tickets"]] == [f"REM-{raw['number']}"]
