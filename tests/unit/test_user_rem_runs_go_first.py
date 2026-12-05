"""The user's own Rem runs go first when self-work fills a computer.

While a Rem run the user started waits for a worker, the worker claims record it: every
other start on that computer waits, and the next free worker goes to the user's run.
"""

from __future__ import annotations

from gofer.core.worker_claims import WAIT_SECONDS, WorkerClaims, waiting_reason
from tests.unit.test_rem_kanban import board as board


def test_a_waiting_user_start_lets_only_user_starts_take_a_worker():
    now = [0.0]
    claims = WorkerClaims(clock=lambda: now[0])
    claims.wait("run-1", ["pc-1"], "Fix the login page")
    # Self-work makes way on that computer, not on another.
    assert claims.claim("pc-1", "rem", 4) is None
    assert claims.claim("pc-1", "rem", 4) is None
    other = claims.claim("pc-2", "rem", 4)
    assert other is not None
    # The user's own start goes ahead, and phone turns never wait for it.
    first = claims.claim("pc-1", "rem", 4, first=True)
    phone = claims.claim("pc-1", "phone", 1, own_only=True)
    assert first is not None and phone is not None
    assert claims.waiting(["pc-1"]) == ["Fix the login page"]
    assert claims.waiting(["pc-2"]) == []
    claims.drop_wait("run-1")
    assert claims.claim("pc-1", "rem", 4) is not None


def test_waits_name_the_oldest_first_and_lapse_when_nobody_renews_them():
    now = [0.0]
    claims = WorkerClaims(clock=lambda: now[0])
    claims.wait("a", ["pc-1"], "First")
    now[0] = 5
    claims.wait("b", ["pc-1"], "Second")
    # Renewing keeps a wait's place in line.
    claims.wait("a", ["pc-1"], "First")
    assert claims.waiting() == ["First", "Second"]
    assert claims.waiting_runs() == ["a", "b"]
    assert waiting_reason(claims.waiting()) == (
        "Waiting so your own Rem tasks can start first: “First”, “Second”"
    )
    assert waiting_reason(["A", "B", "C", "D", "E"]).endswith("“A”, “B”, “C” and 2 more")
    # Rem's pass keeps only the runs still waiting.
    claims.keep_waits({"b"})
    assert claims.waiting_runs() == ["b"]
    # A wait Rem's tick stopped renewing lapses, so it can't hold the computer forever.
    now[0] = 5 + WAIT_SECONDS + 1
    assert claims.waiting() == []
    assert claims.claim("pc-1", "rem", 4) is not None
    # A run with no computer it could use waits for nothing here.
    claims.wait("c", [], "Nowhere")
    assert claims.waiting_runs() == []
