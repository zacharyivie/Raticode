"""Ending self-work's period holds Rem's database write lock only for the write.

The tick that ends a period reports what self-work did, read from every self-work run
record; on a large store that read took 12-15 s while holding the write lock, so every
other write waited. The report is now built on a read snapshot first, and a period that
has ended is never ended again on later ticks, by this Rem or another one.
"""

from __future__ import annotations

import logging
import sqlite3
import time
from datetime import timedelta
from typing import Any

import pytest

from gofer.ui import rem_self_work_stop as stops
from gofer.ui import rem_self_work_windows as windows
from gofer.ui import rems
from gofer.ui.rem_home import RemHome
from gofer.utils.instants import stored_instant
from tests.unit.test_rem_home import home as home
from tests.unit.test_rem_kanban import set_options
from tests.unit.test_rem_self_work_windows import Clock

# A large store's read of its run records; any write held this long would be logged.
SLOW_READ = 0.6
LOCK_LIMIT = 0.5


def self_work_run(identity: str, created_at: str) -> dict[str, Any]:
    """A run self-work started, with a worker trace as large as real ones get."""
    return {
        "id": identity,
        "task_id": f"task-{identity}",
        "occurrence": identity,
        "state": "succeeded",
        "recipe": {"title": f"Task {identity}"},
        "self_work": {"kind": "task"},
        "created_at": created_at,
        "finished_at": created_at,
        "finish_recap": f"{identity} is done.",
        "tickets": [{"ticket_id": f"t-{identity}", "key": "REM-1", "role": "worked"}],
        "objective": {"text": "Keep the store quick"},
        "worker_traces": [{"text": "x" * 200_000}],
    }


def writer_waits(home: RemHome) -> bool:
    """Whether another write would have to wait for the lock right now."""
    other = sqlite3.connect(home.store.path, timeout=0)
    try:
        other.execute("BEGIN IMMEDIATE")
        other.rollback()
        return False
    except sqlite3.OperationalError:
        return True
    finally:
        other.close()


@pytest.fixture
def builds(home: RemHome, monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """Each report build, as whether a write was waiting on it; each one reads slowly."""
    seen: list[bool] = []
    build = windows.build_report

    def slow_build(db: sqlite3.Connection, *args: Any) -> dict[str, Any]:
        seen.append(writer_waits(home))
        time.sleep(SLOW_READ)
        return build(db, *args)

    monkeypatch.setattr(windows, "build_report", slow_build)
    # Rem's own guard: a write holding the lock longer than this is logged.
    monkeypatch.setattr(home.store, "slow_write", LOCK_LIMIT)
    return seen


def long_writes(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if "held Rem's database" in r.getMessage()]


def reports(home: RemHome) -> list[dict[str, Any]]:
    return [m for m in home.store.conversation()["messages"] if m.get("kind") == "self_work_report"]


def test_repeated_ticks_end_a_period_once_and_hold_the_write_lock_briefly(
    home: RemHome, builds: list[bool], caplog: pytest.LogCaptureFixture
):
    clock = Clock(home)
    set_options(home, enabled=False)
    started = clock.now() - timedelta(hours=1)
    with home.store.connect() as db:
        for number in range(3):
            identity = f"run-{number}"
            home.store.put(
                db,
                "runs",
                self_work_run(identity, (started + timedelta(minutes=number)).isoformat()),
            )
        windows.begin_period(db, started)
    # Turning self-work off above ended a period of its own: only the ticks count here.
    builds.clear()
    caplog.set_level(logging.WARNING, logger="gofer.ui.rem_home_store")
    caplog.clear()
    # Self-work is off with a period running: the first tick ends it, later ones find none.
    for _ in range(4):
        clock.to(minutes=clock.offset.total_seconds() / 60 + 1)
        home.self_work.tick()
    # The report was built once, while other writes could go ahead, and no write waited.
    assert builds == [False]
    assert long_writes(caplog) == []
    (report,) = reports(home)
    items = report["self_work_report"]["items"]
    assert [i["run_id"] for i in items] == ["run-0", "run-1", "run-2"]
    assert items[0] == {
        "task_id": "task-run-0",
        "run_id": "run-0",
        "thread_id": "",
        "title": "Task run-0",
        "kind": "task",
        "outcome": "finished",
        "tickets": [{"ticket_id": "t-run-0", "key": "REM-1", "role": "worked"}],
    }
    with home.store.read() as db:
        schedule = windows.read(db)
    assert "period" not in schedule
    assert schedule["last_period"]["message_id"] == report["id"]


def test_another_rem_left_off_never_ends_the_period_of_a_rem_that_is_on(
    home: RemHome, builds: list[bool], caplog: pytest.LogCaptureFixture
):
    """Each Rem has its own period: one that is off doesn't end another's every tick."""
    Clock(home)
    with home.store.connect() as db:
        added = rems.add(db, home.store, {"name": "Pax"})["id"]
    set_options(home, enabled=True)
    pax = home.self_work_for(added)
    caplog.set_level(logging.WARNING, logger="gofer.ui.rem_home_store")
    for _ in range(4):
        home.self_work.tick()
        pax.tick()
    with home.store.read() as db:
        period = windows.read(db).get("period")
        with rems.acting_as(added):
            assert "period" not in windows.read(db)
    assert period is not None
    assert builds == [] and reports(home) == [] and long_writes(caplog) == []


def running_period(home: RemHome, clock: Clock) -> None:
    """Self-work on, with three finished runs in the period a tick has just begun."""
    set_options(home, enabled=True)
    home.self_work.tick()
    with home.store.read() as db:
        started = stored_instant(windows.read(db)["period"]["started_at"])
    assert started is not None
    with home.store.connect() as db:
        for number in range(3):
            moment = started + timedelta(seconds=number + 1)
            home.store.put(db, "runs", self_work_run(f"run-{number}", moment.isoformat()))
    clock.to(minutes=5)


def test_turning_self_work_off_reads_its_report_before_the_write(
    home: RemHome, builds: list[bool], caplog: pytest.LogCaptureFixture
):
    clock = Clock(home)
    running_period(home, clock)
    builds.clear()
    caplog.set_level(logging.WARNING, logger="gofer.ui.rem_home_store")
    caplog.clear()
    set_options(home, enabled=False)
    assert builds == [False] and long_writes(caplog) == []
    (report,) = reports(home)
    assert report["self_work_report"]["ended_by"] == "user"
    assert [i["run_id"] for i in report["self_work_report"]["items"]] == [
        "run-0",
        "run-1",
        "run-2",
    ]


def test_a_stop_condition_met_reads_its_report_before_the_write(
    home: RemHome, builds: list[bool], caplog: pytest.LogCaptureFixture
):
    clock = Clock(home)
    running_period(home, clock)
    home.self_work.change_stop({"condition": "REM-1 is done"})
    with rems.acting_as(rems.DEFAULT_ID), home.store.read() as db:
        revision = int(stops.read(db)["revision"])
    builds.clear()
    caplog.set_level(logging.WARNING, logger="gofer.ui.rem_home_store")
    caplog.clear()
    home.self_work._finish_judge(
        revision, {}, [], stops.Judgment(met=True, evidence="REM-1 is Done.")
    )
    assert builds == [False] and long_writes(caplog) == []
    (report,) = reports(home)
    assert report["self_work_report"]["ended_by"] == stops.ENDED_BY_CONDITION
    assert home.self_work.view()["settings"]["enabled"] is False
