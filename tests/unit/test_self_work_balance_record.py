"""Self-work's record of how it split its effort between Rem's projects.

"Has it actually been 50/50?" once took a research run of 2.44M input tokens to work out
numbers Raticode already stores. Rem's chat now sees, per project and for the current
self-work period, the thread-minutes its runs held, the runs it started and the tokens they
used, so it answers from the record.
"""

import json
from datetime import datetime, timedelta
from typing import Any

from gofer.core.usage_ledger import record_invocation, run_usage, usage_db
from gofer.ui import rem_self_work_effort as effort
from gofer.ui import rem_self_work_windows as windows
from gofer.ui.rem_home import RemHome
from gofer.ui.rem_home_models import ACTIVE
from gofer.ui.rem_home_store import begin_cycle
from gofer.ui.rem_kanban import stored_settings
from gofer.ui.rem_self_work import BALANCE_RUNS, self_started
from gofer.utils.instants import stored_instant
from tests.unit.test_rem_kanban import BASE, at
from tests.unit.test_rem_kanban import board as board
from tests.unit.test_self_work_project_effort import trading_project


def minute(offset: float) -> str:
    return (BASE + timedelta(minutes=offset)).isoformat()


def put_run(home: RemHome, identity: str, root: str, origin: str = "self_work", **fields: Any):
    run = {
        "id": identity,
        "task_id": f"task-{identity}",
        "occurrence": f"occ-{identity}",
        "thread_id": f"thread-{identity}",
        "epoch": 0,
        "recipe": {"title": identity, "project_dir": root, "acceptance_criteria": []},
        "self_work": {"origin": origin, "kind": "ticket", "target": root},
        **fields,
    }
    with home.store.connect() as db:
        home.store.put(db, "runs", run)


def call(home: RemHome, identity: str, run_id: str, offset: float, **tokens: Any) -> None:
    """A model call the ledger recorded for ``run_id`` at BASE + ``offset`` minutes."""
    record_invocation(
        invocation_id=identity,
        provider="claude_code",
        metadata=tokens,
        data_dir=home.data_dir,
        run_id=run_id,
    )
    with usage_db(home.data_dir) as db:
        db.execute(
            "UPDATE usage_invocations SET observed_at=? WHERE id=?", (minute(offset), identity)
        )


def test_the_self_work_record_lists_each_projects_threads_runs_and_tokens(board):
    home, _, project = board
    raticode, trading = str(project), trading_project(home, project)
    # The period started at BASE; it is now two hours in.
    with home.store.connect() as db:
        windows.begin_period(db, BASE)
    at(home, 120)

    # Raticode: one run from before the period that ended 30 minutes in, and one started
    # 40 minutes in that paused from 60 to 80 for the user's work and finished at 100.
    put_run(home, "r1", raticode, state="succeeded", created_at=minute(-30), finished_at=minute(30))
    put_run(
        home,
        "r2",
        raticode,
        state="succeeded",
        created_at=minute(40),
        finished_at=minute(100),
        gaps=[{"from": minute(60), "to": minute(80)}],
        resumed={"at": minute(80), "by": "rem", "from": "continue"},
    )
    # agent-trading: one run from 20 minutes in that paused at 110 and still waits, and one
    # from 10 minutes in that paused at 30 and that the user resumed at 50, so it is theirs
    # from then on.
    put_run(home, "t1", trading, state="paused", created_at=minute(20), paused={"at": minute(110)})
    put_run(
        home,
        "t2",
        trading,
        state="succeeded",
        created_at=minute(10),
        finished_at=minute(110),
        gaps=[{"from": minute(30), "to": minute(50)}],
        resumed={"at": minute(50), "by": "user", "from": "continue"},
    )
    # Not self-work's: a ticket the user started, and a run that ended before the period.
    put_run(home, "u1", trading, origin="user", state="succeeded", created_at=minute(5))
    put_run(
        home, "old", raticode, state="succeeded", created_at=minute(-90), finished_at=minute(-60)
    )

    call(home, "c1", "r1", -10, input_tokens=90, output_tokens=10)  # before the period
    call(home, "c2", "r1", 10, input_tokens=1000, output_tokens=200)
    call(home, "c3", "r2", 70, total_tokens=500, input_tokens=450, output_tokens=50)
    call(home, "c4", "t1", 30, input_tokens=800, output_tokens=200)
    call(home, "c5", "t1", 40)  # the provider reported no tokens
    call(home, "c6", "u1", 15, input_tokens=5000, output_tokens=5000)
    call(home, "c7", "old", -70, input_tokens=7000, output_tokens=0)

    record = home.self_work.for_prompt()["balance"]
    assert record["period"] == "current"
    assert record["since"] == BASE.isoformat()
    assert record["until"] == minute(120)
    rows = {r["name"]: r for r in record["projects"]}
    assert set(rows) == {"project", "agent-trading"}
    # Thread-minutes: 30 + (60 - 20) for Raticode, (110 - 20) + (30 - 10) for agent-trading.
    assert rows["project"]["thread_minutes"] == 70.0
    assert rows["agent-trading"]["thread_minutes"] == 110.0
    assert rows["project"]["runs_started"] == 1
    assert rows["agent-trading"]["runs_started"] == 2
    assert rows["project"]["tokens"] == 1700
    assert rows["agent-trading"]["tokens"] == 1000
    assert rows["agent-trading"]["calls_without_tokens"] == 1
    assert rows["project"]["effort_percent"] == rows["agent-trading"]["effort_percent"] == 50
    assert rows["project"]["thread_minutes_percent"] == 39
    assert rows["agent-trading"]["thread_minutes_percent"] == 61
    assert rows["project"]["tokens_percent"] == 63

    # The tokens are exactly the usage ledger's for self-work's runs in the period.
    ledger = run_usage(
        ["r1", "r2", "t1", "t2"], home.data_dir, since=BASE, until=BASE + timedelta(hours=2)
    )
    assert rows["project"]["tokens"] == ledger["r1"]["total_tokens"] + ledger["r2"]["total_tokens"]
    assert rows["agent-trading"]["tokens"] == ledger["t1"]["total_tokens"]
    assert rows["project"]["input_tokens"] == 1450


def test_with_self_work_off_the_record_is_the_last_periods(board):
    home, _, project = board
    assert home.self_work.balance() == {"period": "none", "projects": []}
    with home.store.connect() as db:
        windows.begin_period(db, BASE)
    put_run(
        home, "r1", str(project), state="succeeded", created_at=minute(5), finished_at=minute(25)
    )
    at(home, 60)
    with home.store.connect() as db:
        windows.close_period(db, BASE + timedelta(minutes=60), "user")
    # Later, self-work is off: the record still covers the period that ended at 60.
    at(home, 600)
    record = home.self_work.balance()
    assert record["period"] == "last"
    assert record["until"] == minute(60)
    assert record["projects"][0]["thread_minutes"] == 20.0
    assert record["projects"][0]["runs_started"] == 1


def test_a_run_starting_again_records_the_stretch_it_held_no_thread():
    run: dict[str, Any] = {
        "epoch": 3,
        "finished_at": "2026-11-28T10:00:00+00:00",
        "recipe": {"acceptance_criteria": []},
    }
    begin_cycle(run, "work")
    assert run["gaps"][0]["from"] == "2026-11-28T10:00:00+00:00"
    assert datetime.fromisoformat(run["gaps"][0]["to"]) > datetime.fromisoformat(
        run["gaps"][0]["from"]
    )
    # A run that never finished starts again with no gap.
    fresh: dict[str, Any] = {"epoch": 0, "recipe": {"acceptance_criteria": []}}
    begin_cycle(fresh, "recover")
    assert "gaps" not in fresh


def test_held_minutes_end_where_the_user_took_the_run_over():
    since, until = BASE, BASE + timedelta(hours=1)
    run = {
        "state": "executing",
        "created_at": minute(10),
        "resumed": {"at": minute(40), "by": "user"},
    }
    assert effort.held_minutes(run, since, until) == 30
    assert effort.held_minutes({**run, "remote": {"computer": "x"}}, since, until) == 0
    assert effort.held_minutes({**run, "resumed": {}}, since, until) == 50


def _balance_from_bodies(home: RemHome, since: datetime, until: datetime) -> list[dict[str, Any]]:
    """The balance as it was worked out before: by decoding every self-work run's body."""
    work = home.self_work
    with home.store.read() as db:
        roots = [root for root, _ in work.project_names(db)]
        settings = stored_settings(db, home.store)
        bodies = [
            json.loads(body)
            for (body,) in db.execute(
                "SELECT body FROM runs WHERE json_extract(body,'$.self_work') IS NOT NULL"
            )
        ]
    runs = [
        run
        for run in bodies
        if self_started(run)
        and (stored_instant(run.get("created_at")) or until) <= until
        and (
            run["state"] in ACTIVE
            or run["state"] == "paused"
            or (stored_instant(run.get("finished_at")) or since) >= since
        )
    ]
    usage = run_usage((run["id"] for run in runs), home.data_dir, since=since, until=until)
    shares = effort.percents(roots, settings.get(effort.SETTING))
    return effort.balance(runs, roots, shares, usage, since, until, work._project_of)


def test_the_balance_reads_only_runs_written_since_and_matches_decoding_every_body(
    board, monkeypatch
):
    home, _, project = board
    raticode, trading = str(project), trading_project(home, project)
    with home.store.connect() as db:
        windows.begin_period(db, BASE)
    at(home, 120)
    put_run(home, "r1", raticode, state="succeeded", created_at=minute(-30), finished_at=minute(30))
    put_run(home, "r2", raticode, state="executing", created_at=minute(40))
    put_run(home, "t1", trading, state="paused", created_at=minute(20), paused={"at": minute(110)})
    put_run(home, "u1", trading, origin="user", state="succeeded", created_at=minute(5))
    put_run(
        home, "o1", raticode, state="succeeded", created_at=minute(-90), finished_at=minute(-60)
    )
    call(home, "c1", "r1", 10, input_tokens=1000, output_tokens=200)
    call(home, "c2", "t1", 30, input_tokens=800, output_tokens=200)
    converted: list[str] = []
    convert = BALANCE_RUNS.convert

    def counted(identity: str, columns: tuple[Any, ...]) -> dict[str, Any] | None:
        converted.append(identity)
        return convert(identity, columns)

    monkeypatch.setattr(BALANCE_RUNS, "convert", counted)
    since, until = BASE, BASE + timedelta(minutes=120)

    record = home.self_work.balance()
    assert record["projects"] == _balance_from_bodies(home, since, until)
    assert sorted(converted) == ["o1", "r1", "r2", "t1", "u1"]

    # Nothing written: no run is read again.
    converted.clear()
    assert home.self_work.balance() == record
    assert converted == []

    # A run written, one added and one removed: only the written and added ones are read.
    put_run(home, "r2", raticode, state="succeeded", created_at=minute(40), finished_at=minute(90))
    put_run(home, "t2", trading, state="executing", created_at=minute(100))
    with home.store.connect() as db:
        db.execute("DELETE FROM runs WHERE id='t1'")
    converted.clear()
    changed = home.self_work.balance()
    assert sorted(converted) == ["r2", "t2"]
    assert changed["projects"] == _balance_from_bodies(home, since, until)
    assert changed["projects"] != record["projects"]
    rows = {row["name"]: row for row in changed["projects"]}
    assert rows["project"]["thread_minutes"] == 30 + 50
    assert rows["agent-trading"]["runs_started"] == 1
