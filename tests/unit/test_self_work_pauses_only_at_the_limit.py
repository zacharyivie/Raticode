"""A task of the user's pauses self-work only when the threads or workers are full.

Pace to reset holding new starts, or a busy computer holding them back for CPU load, makes
no running self-work pause: the user's task takes a free thread next to it. At the thread
limit, each task of the user's still pauses exactly one self-work run, the lowest priority
first. Fake providers, fake computer readings and isolated data only.
"""

from __future__ import annotations

import time
from typing import Any

from gofer.ui.rem_home import RemHome
from tests.unit.test_rem_kanban import add, at, set_options, tick
from tests.unit.test_rem_kanban import board as board
from tests.unit.test_rem_pause_resume import git_project, reply_to, run_of, start_task, until
from tests.unit.test_rem_placement import Clock, FakeComputers
from tests.unit.test_self_work_computer_room import share
from tests.unit.test_self_work_preemption import (
    fill,
    paused_titles,
    running_titles,
    settle_ticks,
)


def passes(home: RemHome, clock: Clock, condition: Any, timeout: float = 10) -> None:
    """Tick Rem's loop, a second apart on the placement clock, until ``condition`` holds."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        tick(home)
        clock.now += 1.1
        if condition():
            return
        time.sleep(0.01)
    raise AssertionError("Timed out")


FOUR = [("Crit", "critical"), ("High", "high"), ("Med", "medium"), ("Low", "low")]


def pace_holds(home: Any) -> bool:
    """Pace to reset is on and lets no new self-work start (no allowance reading yet)."""
    paced = home.self_work.view()["state"]["allowance_pace"]
    return bool(paced["mode"] == "pace" and paced["starts"] == 0)


def test_a_user_task_under_the_thread_limit_pauses_nothing_while_pace_holds_new_starts(board):
    home, fake, project = board
    # Self-work keeps four threads busy, then pacing holds new starts; the limit is 8.
    fill(home, fake, project, FOUR, 4)
    set_options(home, max_threads=8, allowance_mode="pace")
    assert home.self_work.limit(home.self_work.view()["settings"]) == 8
    settle_ticks(home, 3)
    assert pace_holds(home)
    mine = start_task(home, "Mine")
    until(home, lambda: run_of(home, mine["id"])["state"] == "executing")
    settle_ticks(home)
    # Five of eight threads run: the user's task took a free one, nothing made way.
    assert paused_titles(home) == set()
    assert running_titles(home) == {"Crit", "High", "Med", "Low"}
    assert fake.working() == 5
    assert home.self_work.view()["state"]["paused_for_you"] == 0
    assert not [m for m in home.store.conversation()["messages"] if m["body"].startswith("Paused ")]
    fake.hold.set()


def test_at_the_thread_limit_a_user_task_pauses_exactly_the_lowest_priority_run(board):
    home, fake, project = board
    fill(home, fake, project, FOUR, 4)
    set_options(home, allowance_mode="pace")
    settle_ticks(home, 3)
    assert pace_holds(home)
    mine = start_task(home, "Mine")
    until(home, lambda: run_of(home, mine["id"])["state"] == "executing")
    until(home, lambda: paused_titles(home) == {"Low"})
    settle_ticks(home)
    # Four of four threads were busy: one task of the user's, one pause, the lowest first.
    assert paused_titles(home) == {"Low"}
    assert running_titles(home) == {"Crit", "High", "Med"}
    notes = [m for m in home.store.conversation()["messages"] if m["body"].startswith("Paused ")]
    assert [m["body"].split()[1] for m in notes] == ["1"]
    fake.hold.set()


class BusyComputers(FakeComputers):
    """This computer's reading with a CPU pressure the test sets (None: idle)."""

    cpu: float | None = None

    def read(self) -> dict[str, Any]:
        view = super().read()
        view["computers"][0]["cpu_pressure"] = self.cpu
        return view


def test_cpu_load_alone_makes_a_user_task_wait_without_pausing_self_work(board):
    home, fake, project = board
    git_project(project)
    fake.hold.clear()
    clock = Clock()
    # A worker limit of 4 on this computer, nothing else running on it.
    computers = BusyComputers(others=0, limit=4)
    share(home, computers, clock, project, workers=4)
    claims = computers.claims
    set_options(home, max_threads=2)
    add(home, "Alpha")
    add(home, "Beta")
    at(home, 15)
    passes(home, clock, lambda: fake.working() == 2)
    reply_to(home, "back", "I'm back")
    # Room for the user's task under self-work's limit and the computer's worker limit.
    set_options(home, max_threads=3)
    # CPU load holds every new start back on this computer: its room is 0 of 2 free workers.
    computers.cpu = 90.0
    # Rem's placement reads the computers afresh, so the user's task meets the load.
    home.placement.ask()
    clock.now += 1.1
    home.placement.refresh()
    busy = home.placement.snapshot(4)
    assert busy is not None and busy.room() == 0
    mine = start_task(home, "Fix the login page")
    passes(home, clock, lambda: bool(claims.waiting()))
    for _ in range(5):
        passes(home, clock, lambda: True)
    # The user's task waits out the load; no self-work run paused to make room.
    assert paused_titles(home) == set()
    assert running_titles(home) == {"Alpha", "Beta"}
    assert run_of(home, mine["id"])["state"] == "queued"
    assert claims.running("pc-1")["rem"] == 2
    # The load eases: the user's task starts on a free worker, next to both.
    computers.cpu = None
    passes(home, clock, lambda: run_of(home, mine["id"])["state"] == "executing")
    passes(home, clock, lambda: fake.working() == 3)
    assert paused_titles(home) == set()
    assert running_titles(home) == {"Alpha", "Beta"}
    fake.hold.set()
