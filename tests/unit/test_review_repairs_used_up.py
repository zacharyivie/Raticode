"""A run that used up its two repairs is a real block, not an interrupted review.

Its review finished and its findings are the result. Retrying that review used to hand the
run two fresh repairs, and Auto mode did it three times, so one ticket could block four
times (REM-1238, 2026-12-13). A review a provider error or restart cut short is still
retried, and keeps the repairs it already used.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from gofer.ui import rem_self_work_retries as retries
from gofer.ui.rem_home import RemConflict, RemHome
from gofer.ui.rem_kanban import get_ticket
from tests.unit.test_auto_mode_blocks import runs_of, timeline_titles, wait_until
from tests.unit.test_rem_home import home, recipe  # noqa: F401
from tests.unit.test_rem_kanban import at, set_options, settle, tick, ticket
from tests.unit.test_rem_kanban import board as board
from tests.unit.test_rem_review_findings import finding, folder, start, stored_run, wire
from tests.unit.test_ticket_timeline import begin, put_run

FOUND = "The review found:\n- [blocker, spec] in src/app.py: The export button does nothing."


def test_used_up_repairs_block_with_the_findings_and_no_review_retry(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    blocker = finding("blocker", axis="spec", explanation="The export button does nothing.")
    calls = wire(home, lambda n: [blocker])
    run = start(home, folder(tmp_path))
    assert run["state"] == "blocked", run
    assert len(calls["work"]) == 3 and len(calls["review"]) == 3
    stored = stored_run(home)
    assert stored["repair_count"] == 2
    assert stored["repairs_used_up"] == "review"
    assert "The export button does nothing." in stored["review_feedback"]
    # Not an interrupted review: neither Retry review nor self-work may recheck it.
    assert not home.store.interrupted_review(stored)
    assert home.store.tasks()[0]["last_run"]["review_retryable"] is False
    with pytest.raises(RemConflict, match="interrupted review"):
        home.retry_review(stored["id"], {"request_id": "again"})


def test_a_retried_interrupted_review_keeps_the_repairs_it_used(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    blocker = finding("blocker", axis="spec", explanation="The export button does nothing.")
    calls = wire(home, lambda n: [blocker])
    root = folder(tmp_path)
    home.configure({"provider": "claude_code", "resources": {"shell": True}})
    task = home.create_task({"request_id": "cut", **recipe(root)})["task"]
    run = task["active_run"]
    # Two repairs spent, then the third review was cut short by a provider error.
    home._finish(run["id"], "blocked", "The provider stopped answering.", 0)
    with home.store.connect() as db:
        blocked = home.store.get(db, "runs", run["id"])
        blocked.update(
            worker_result="Implemented and tested.",
            verification_thread_id=blocked["thread_id"],
            blocked_phase="verifying",
            repair_count=2,
        )
        home.store.put(db, "runs", blocked)
    assert home.store.interrupted_review(blocked)
    retried = home.retry_review(run["id"], {"request_id": "resume"})["run"]
    assert retried["state"] == "queued" and retried["repair_count"] == 2
    # The review still finds the blocker: the run blocks without a third repair.
    deadline = datetime.now(UTC).timestamp() + 20
    while stored_run(home)["state"] not in {"blocked", "succeeded"}:
        assert datetime.now(UTC).timestamp() < deadline, stored_run(home)
        home.tick()
    final = stored_run(home)
    assert final["state"] == "blocked", final
    assert calls["work"] == [] and len(calls["review"]) == 1
    assert final["repair_count"] == 2 and final["repairs_used_up"] == "review"


def stored_ticket(rem: Any, title: str) -> dict[str, Any]:
    with rem.store.read() as db:
        found: dict[str, Any] = get_ticket(db, ticket(rem, title)["ticket_id"])
    return found


def blocked_in_review(rem: Any, title: str, **fields: Any) -> dict[str, Any]:
    """A ticket whose run blocked after a review, with ``fields`` on the run."""
    current: dict[str, Any] = begin(rem, title)
    put_run(
        rem,
        {
            **current,
            "state": "blocked",
            "blocked_phase": "verifying",
            "worker_result": "Implemented and tested.",
            "verification_thread_id": current["thread_id"],
            "summary_short": "The review still has blocking findings.",
            "finished_at": datetime.now(UTC).isoformat(),
            **fields,
        },
    )
    rem.self_work.reconcile()
    assert ticket(rem, title)["status"] == "blocked"
    return current


def test_auto_mode_leaves_a_findings_block_blocked_with_the_findings(board):
    rem, _, _ = board
    set_options(rem, auto_approve_proposals=True, confirm_auto_approve=True)
    first = blocked_in_review(
        rem, "Export", repair_count=2, repairs_used_up="review", review_feedback=FOUND
    )
    at(rem, 15)
    for _ in range(5):
        tick(rem)
    # The usual unblocking doesn't recheck the same work or start it over: it leaves the
    # ticket with the findings and uses none of Auto mode's tries.
    found = stored_ticket(rem, "Export")
    assert not found.get("auto_unblocks")
    assert "Still blocked" in timeline_titles(rem, "Export")
    shown = ticket(rem, "Export")["ticket_id"]
    entries = rem.kanban.timeline({"ticket_id": shown, "scope": "rem"})["comments"]
    note = next(e for e in entries if e["title"] == "Still blocked")["body"]
    assert "after the worker's two repairs" in note
    assert "The export button does nothing." in note
    # Before research starts, self-work's retry (rem_self_work_retries) sends those findings
    # back to the same thread once, as a follow-up, instead of a fresh start or a recheck.
    runs = runs_of(rem, "Export")
    assert len(runs) == 1 and runs[0]["thread_id"] == first["thread_id"]
    assert runs[0]["state"] != "blocked"
    assert found["unblock"]["action"] == "retry"
    assert "The export button does nothing." in runs[0]["follow_up_message"]


def test_auto_mode_retries_an_interrupted_review_without_fresh_repairs(
    board, monkeypatch: pytest.MonkeyPatch
):
    rem, _, _ = board
    # Only the usual unblocking here: no retries before research (rem_self_work_retries).
    monkeypatch.setattr(retries, "RETRIES", 0)
    set_options(rem, auto_approve_proposals=True, confirm_auto_approve=True)
    blocked_in_review(
        rem,
        "Resume",
        repair_count=2,
        summary_short="The provider stopped answering.",
        review_feedback="The review found:\n- [blocker, spec]: An earlier finding.",
    )
    at(rem, 15)
    # The cut-short review is retried on the same run, once.
    wait_until(rem, lambda: runs_of(rem, "Resume")[0]["state"] != "blocked")
    assert stored_ticket(rem, "Resume")["auto_unblocks"] == 1
    settle(rem, "Resume")
    runs = runs_of(rem, "Resume")
    assert len(runs) == 1
    run = runs[0]
    # The fake worker's result has no check receipts, so the review sends it back. With its
    # two repairs kept, that ends the run blocked on findings instead of a third repair.
    assert run["state"] == "blocked" and run["repair_count"] == 2, run
    assert run["repairs_used_up"] == "review"
    assert "No completed command receipts" in run["review_feedback"]
    found = stored_ticket(rem, "Resume")
    assert found["status"] == "blocked" and found["auto_unblocks"] == 1
    # Self-work leaves that block with the findings rather than retrying the review again.
    assert found["unblock"]["action"] == "leave"
    assert "No completed command receipts" in found["unblock"]["note"]
