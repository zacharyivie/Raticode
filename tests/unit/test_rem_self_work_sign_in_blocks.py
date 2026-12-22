"""Self-work and tickets blocked only because their provider's sign-in ran out.

Auto mode gets a blocked ticket going at most AUTO_MODE_UNBLOCKS times. A ticket whose
run stopped because the provider refused its sign-in can't pass until the user signs in,
so trying it again then only used those tries up. Self-work leaves it waiting while the
provider is marked signed out, and restarts it once per lapse when the sign-in works,
without counting that restart.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from gofer.ui import turn_failures
from gofer.ui.rem_kanban import get_ticket, put_ticket
from gofer.ui.rem_self_work import AUTO_MODE_UNBLOCKS
from tests.unit.test_auto_mode_blocks import runs_of, timeline_titles, wait_until
from tests.unit.test_rem_kanban import at, set_options, tick, ticket
from tests.unit.test_rem_kanban import board as board
from tests.unit.test_ticket_timeline import begin, put_run

# Claude Code's words on 11 Dec 2026, as rem_home blocks a run with them.
SIGNED_OUT = (
    f"{turn_failures.PROVIDER_FAILED} Failed to authenticate: this login reached its time "
    "limit and cannot be renewed. Run `claude auth login` to sign in again."
)
OTHER = f"{turn_failures.PROVIDER_FAILED} API Error: 400 invalid_request"


def test_only_a_provider_failure_that_names_the_sign_in_is_a_signed_out_cause() -> None:
    assert turn_failures.failure_cause(SIGNED_OUT) == "signed_out"
    assert turn_failures.failure_cause(OTHER) == "provider_error"
    # A run stopped after the sign-in check and the provider kept disagreeing.
    disputed = (
        "Claude Code's sign-in check says it is signed in, but the task still failed to sign "
        "in after 3 waits. Sign in again in Settings > Providers > Claude Code, then ask me "
        "to continue. Failed to authenticate"
    )
    assert turn_failures.failure_cause(disputed) == "signed_out"
    # A task's own words about a login aren't the provider signing out.
    assert turn_failures.failure_cause("The login page returns 401 after the change.") == ""


def blocked_by(home: Any, title: str, summary: str, *, provider: str, tries: int) -> None:
    """A ticket whose run on ``provider`` blocked with ``summary`` after ``tries`` restarts."""
    current = begin(home, title)
    put_run(
        home,
        {
            **current,
            "recipe": {**current["recipe"], "provider": provider},
            "state": "blocked",
            "summary_short": summary,
            "finished_at": datetime.now(UTC).isoformat(),
        },
    )
    home.self_work.reconcile()
    found = ticket(home, title)
    assert found["status"] == "blocked" and found["block_reason"] == summary
    with home.store.connect() as db:
        raw = get_ticket(db, found["ticket_id"])
        raw["auto_unblocks"] = tries
        put_ticket(db, raw)


def raw_ticket(home: Any, title: str) -> dict[str, Any]:
    with home.store.read() as db:
        return get_ticket(db, ticket(home, title)["ticket_id"])


def moved_note(home: Any, title: str) -> str:
    found = ticket(home, title)
    entries = home.kanban.timeline({"ticket_id": found["ticket_id"], "scope": "rem"})["comments"]
    return str(next(e["body"] for e in entries if e["title"].startswith("Moved to In progress")))


def test_a_ticket_blocked_by_the_sign_in_waits_then_restarts_once_without_a_try(board):
    home, _, _ = board
    set_options(home, auto_approve_proposals=True, confirm_auto_approve=True)
    # Their runs used Claude Code, whose sign-in ran out; self-work's own provider works.
    blocked_by(home, "Waits", SIGNED_OUT, provider="claude_code", tries=0)
    blocked_by(home, "Used up", SIGNED_OUT, provider="claude_code", tries=AUTO_MODE_UNBLOCKS)
    blocked_by(home, "Other", OTHER, provider="claude_code", tries=AUTO_MODE_UNBLOCKS)
    home.sign_ins.mark("claude_code", "")
    at(home, 15)
    for _ in range(4):
        tick(home)
    # While it is signed out: no follow-up and no restart, and no try used.
    for title, tries in (("Waits", 0), ("Used up", AUTO_MODE_UNBLOCKS)):
        raw = raw_ticket(home, title)
        assert raw["status"] == "blocked" and len(runs_of(home, title)) == 1
        assert int(raw.get("auto_unblocks") or 0) == tries
        assert not raw.get("unblock")
        assert "Waiting for the sign-in" in timeline_titles(home, title)
        assert "Still blocked" not in timeline_titles(home, title)
    # Another provider error still stops at Auto mode's tries.
    other = raw_ticket(home, "Other")
    assert other["status"] == "blocked" and len(runs_of(home, "Other")) == 1
    assert other["unblock"]["action"] == "leave"
    assert "Still blocked" in timeline_titles(home, "Other")
    # The sign-in check finds Claude Code signed in: both restart once, in a new thread.
    home.sign_ins._checked("claude_code", True)
    wait_until(home, lambda: all(len(runs_of(home, t)) >= 2 for t in ("Waits", "Used up")))
    for title, tries in (("Waits", 0), ("Used up", AUTO_MODE_UNBLOCKS)):
        first, second = runs_of(home, title)[:2]
        assert second["thread_id"] != first["thread_id"]
        raw = raw_ticket(home, title)
        assert int(raw.get("auto_unblocks") or 0) == tries
        assert raw["unblock"]["action"] == "restart"
        assert "waited for the Claude Code sign-in" in moved_note(home, title)
    assert len(runs_of(home, "Other")) == 1


def test_a_second_sign_in_block_in_the_same_lapse_counts_as_usual(board):
    home, _, _ = board
    set_options(home, auto_approve_proposals=True, confirm_auto_approve=True)
    blocked_by(home, "Again", SIGNED_OUT, provider="claude_code", tries=AUTO_MODE_UNBLOCKS)
    home.sign_ins.mark("claude_code", "")
    home.sign_ins._checked("claude_code", True)
    # Its free restart for this lapse is used: a check and a provider that disagree
    # can't restart it forever.
    with home.store.connect() as db:
        raw = get_ticket(db, ticket(home, "Again")["ticket_id"])
        raw["sign_in_restart"] = home.sign_ins.lapse("claude_code")
        put_ticket(db, raw)
    at(home, 15)
    for _ in range(4):
        tick(home)
    raw = raw_ticket(home, "Again")
    assert raw["status"] == "blocked" and len(runs_of(home, "Again")) == 1
    assert raw["unblock"]["action"] == "leave"
    assert f"{AUTO_MODE_UNBLOCKS} times on its own" in raw["unblock"]["note"]


def left_before(home: Any, title: str) -> None:
    """Self-work already looked at this block and left it, as it did before sign-in waits."""
    with home.store.connect() as db:
        raw = get_ticket(db, ticket(home, title)["ticket_id"])
        raw["unblock"] = {"episode": raw["blocked_at"], "action": "leave", "note": "Left."}
        put_ticket(db, raw)


def test_a_sign_in_block_rem_already_left_waits_then_restarts_once(board):
    home, _, _ = board
    set_options(home, auto_approve_proposals=True, confirm_auto_approve=True)
    blocked_by(home, "Left", SIGNED_OUT, provider="claude_code", tries=AUTO_MODE_UNBLOCKS)
    blocked_by(home, "Other left", OTHER, provider="claude_code", tries=AUTO_MODE_UNBLOCKS)
    left_before(home, "Left")
    left_before(home, "Other left")
    other = raw_ticket(home, "Other left")
    home.sign_ins.mark("claude_code", "")
    at(home, 15)
    for _ in range(4):
        tick(home)
    # Looked at again: it waits for the sign-in, with no try used and no restart yet.
    raw = raw_ticket(home, "Left")
    assert raw["status"] == "blocked" and len(runs_of(home, "Left")) == 1
    assert int(raw["auto_unblocks"]) == AUTO_MODE_UNBLOCKS
    assert raw["unblock"]["action"] == "leave"
    assert "Waiting for the sign-in" in timeline_titles(home, "Left")
    # A block left for another reason isn't looked at again, or written to.
    assert raw_ticket(home, "Other left")["revision"] == other["revision"]
    # The sign-in works: it restarts once in a new thread, still without a try.
    home.sign_ins._checked("claude_code", True)
    wait_until(home, lambda: len(runs_of(home, "Left")) >= 2)
    first, second = runs_of(home, "Left")[:2]
    assert second["thread_id"] != first["thread_id"]
    raw = raw_ticket(home, "Left")
    assert int(raw["auto_unblocks"]) == AUTO_MODE_UNBLOCKS
    assert raw["unblock"]["action"] == "restart" and raw["sign_in_restart"]
    assert "waited for the Claude Code sign-in" in moved_note(home, "Left")
    for _ in range(4):
        tick(home)
    assert len(runs_of(home, "Left")) == 2
    assert len(runs_of(home, "Other left")) == 1
