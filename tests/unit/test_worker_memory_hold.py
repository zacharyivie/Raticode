"""Every start on a computer waits while it's short of memory, not only Rem tasks.

With 0.9 GB free and one worker already running, every other start stays waiting
with the reason Rem tasks show, "Waiting for free memory (0.9 GB available)". With no
worker running the first one starts, whatever the memory. Phone turns and your own
remote-thread turns are never held.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from gofer.core import command_slots
from gofer.core.worker_claims import PHONE, REM, WorkerClaims
from tests.unit.test_device_chat import full_desktop as full_desktop

# Read when pytest collects this file, before the suite's fixture pins the hold off.
REAL_MEMORY_HOLD = command_slots.memory_hold
HELD = "Waiting for free memory (0.9 GB available)"


@pytest.fixture
def low_memory(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """This computer has 0.9 GB free; set ``[0]`` to change it."""
    free = [int(0.9 * 1024**3)]
    # The suite pins the hold off for host independence; this reads it for real.
    monkeypatch.setattr(command_slots, "memory_hold", REAL_MEMORY_HOLD)
    monkeypatch.setattr(command_slots, "swap_blocked", lambda: None)
    monkeypatch.setattr(command_slots, "memory_available_bytes", lambda: free[0])
    return free


def test_the_claims_hold_every_start_but_the_first_and_your_own_turns(low_memory) -> None:
    claims = WorkerClaims()
    # The first worker on a computer always starts.
    assert claims.held_back("pc-1") is None
    first = claims.claim("pc-1", REM, 4)
    assert first is not None
    assert claims.held_back("pc-1") == HELD
    # Every other start waits, the user's own Rem task too.
    assert claims.claim("pc-1", REM, 4) is None
    assert claims.claim("pc-1", REM, 4, first=True) is None
    # Phone turns and your own remote-thread turns are never held.
    phone = claims.claim("pc-1", PHONE, 4, own_only=True)
    assert phone is not None
    own = claims.record("pc-1", PHONE)
    assert claims.running("pc-1") == {"rem": 1, "phone": 2}
    # Memory frees up: the next start goes ahead.
    low_memory[0] = 8 * 1024**3
    assert claims.held_back("pc-1") is None
    assert claims.claim("pc-1", REM, 4) is not None
    for claim in (first, phone, own):
        claim.release()


def test_a_rem_task_and_a_phone_turn_share_one_memory_hold(tmp_path: Path, low_memory) -> None:
    """Rem's placement reads the same hold, so its waiting run shows the same reason."""
    from gofer.ui.rem_placement import RemPlacement

    placement = RemPlacement(tmp_path)
    worker = placement.claims.record("this", PHONE)
    try:
        snapshot = placement.snapshot(4)
        assert snapshot is not None
        assert snapshot.room() == 0
        placed = snapshot.place()
        assert placed.wait and placed.reason == HELD
        assert snapshot.full() == HELD
    finally:
        worker.release()
    snapshot = placement.snapshot(4)
    assert snapshot is not None and snapshot.room() == 4
