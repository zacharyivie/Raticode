"""Turns between Rem's projects when self-work's starts are scarce.

On 30 Nov the allowance's pace let one task start at a time with Raticode and
auto-day-trading at 50/50 of 16 threads. Each start was made with nothing running, so both
projects were level on threads held, and the one whose work the scheduler offers first (To
do before research) won every start: auto-day-trading took twelve in a row. Now, when fewer
starts are free than the projects need, the next start goes to the project furthest behind
its share of the thread-minutes held over the last few hours, then to the one whose last
turn is oldest. A project with nothing to start lends its turn and keeps it, and nothing
running is stopped to rebalance.
"""

import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from gofer.ui import rem_self_work_effort as effort
from gofer.ui.rem_home import RemHome
from tests.unit.test_rem_kanban import add, at, set_options, tick
from tests.unit.test_rem_kanban import board as board
from tests.unit.test_self_work_project_effort import no_research, trading_project

T0 = datetime(2026, 11, 30, 9, tzinfo=UTC)


# The numbers ------------------------------------------------------------------------------


def simulate(
    shares: dict[str, int],
    offered: list[str],
    minutes: dict[str, float],
    starts: int,
    *,
    has_work: Any = None,
) -> tuple[list[str], dict[str, dict[str, Any]]]:
    """One start at a time, each run finishing before the next starts, as under a pace hold.

    ``offered`` is the order the scheduler offers the projects' work in (To do before
    research): the first project in it that ``Slots`` allows and has work starts, and when
    none is allowed a lending pass runs as the scheduler's does. Returns the projects in the
    order they started and the ledger's turns at the end.
    """
    ledger: dict[str, Any] = {}
    runs: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    clock = T0
    roots = list(shares)
    for number in range(starts):
        history = effort.held(effort.turns(ledger), runs, roots, clock - effort.WINDOW, clock)
        slots = effort.Slots(dict.fromkeys(roots, 8), {}, shares, history, starts=1)
        working = [p for p in offered if has_work is None or has_work(p, number)]
        chosen = next((p for p in working if slots.allows(p)), None)
        if chosen is None:
            slots.lend()
            chosen = next((p for p in working if slots.allows(p)), None)
        assert chosen is not None
        borrowed = slots.borrowing(chosen)
        slots.take(chosen)
        run_id = f"run-{number}"
        ledger = effort.record_turn(ledger, run_id, chosen, clock, borrowed=borrowed)
        end = clock + timedelta(minutes=minutes[chosen])
        runs[run_id] = {
            "id": run_id,
            "state": "succeeded",
            "created_at": clock.isoformat(),
            "finished_at": end.isoformat(),
        }
        order.append(chosen)
        clock = end
    return order, effort.held(effort.turns(ledger), runs, roots, clock - effort.WINDOW, clock)


def test_one_start_at_a_time_alternates_at_50_50_whatever_is_offered_first():
    # auto-day-trading's tickets are offered first every time, as on 30 Nov.
    order, _ = simulate(
        {"raticode": 50, "trading": 50},
        ["trading", "raticode"],
        {"raticode": 15, "trading": 15},
        8,
    )
    assert order == ["raticode", "trading"] * 4


def test_unequal_shares_and_run_lengths_follow_thread_minutes_not_task_counts():
    # 70/30 with Raticode's tasks twice as long: thread-minutes, not tasks, follow the shares.
    order, held = simulate(
        {"raticode": 70, "trading": 30},
        ["trading", "raticode"],
        {"raticode": 20, "trading": 10},
        16,
    )
    total = held["raticode"]["own"] + held["trading"]["own"]
    assert abs(held["raticode"]["own"] / total - 0.70) < 0.05
    # One 20-minute Raticode task earns agent-trading less than one 10-minute turn, so it
    # never starts twice in a row.
    assert not any(a == b == "trading" for a, b in zip(order, order[1:], strict=False))


def test_40_30_30_starts_follow_the_shares_by_deficit():
    order, held = simulate(
        {"a": 40, "b": 30, "c": 30},
        ["c", "b", "a"],
        {"a": 15, "b": 15, "c": 15},
        20,
    )
    assert order[:10] == ["a", "b", "c", "a", "b", "c", "a", "b", "c", "a"]
    assert [order.count(p) for p in ("a", "b", "c")] == [8, 6, 6]
    assert [held[p]["turns"] for p in ("a", "b", "c")] == [8, 6, 6]


def test_a_project_with_nothing_to_start_lends_its_turn_and_keeps_it():
    """Raticode has nothing for its first four turns; auto-day-trading borrows them. Those
    borrowed thread-minutes don't count, so when Raticode has work again the turns go on
    alternating, without a catch-up run of Raticode starts either."""
    order, held = simulate(
        {"raticode": 50, "trading": 50},
        ["trading", "raticode"],
        {"raticode": 15, "trading": 15},
        12,
        has_work=lambda project, number: project == "trading" or number >= 4,
    )
    assert order[:4] == ["trading"] * 4
    assert order[4:] == ["raticode", "trading"] * 4
    # Each of the first four was Raticode's turn, lent: borrowed, so it doesn't count.
    assert held["trading"]["borrowed"] == 60
    assert held["trading"]["own"] == held["raticode"]["own"] == 60


def test_turns_apply_only_when_fewer_starts_are_free_than_the_projects_need():
    offered = ["a"] * 9 + ["b"] * 5
    # a held far more than its 70% over the window, so b is behind.
    history = {"a": {"own": 500.0, "all": 500.0}, "b": {"own": 0.0, "all": 0.0}}

    def sweep(starts: int | None) -> list[str]:
        slots = effort.Slots({"a": 7, "b": 3}, {}, {"a": 70, "b": 30}, history, starts=starts)
        started = []
        for project in offered:
            if slots.allows(project):
                slots.take(project)
                started.append(project)
        return started

    # With starts to spare, or none counted, only the whole-thread rule holds a start back.
    assert sweep(10) == sweep(None) == ["a", "a", "a", "b", "b"]
    # With one start, it is b's turn, whatever is offered first.
    assert sweep(1)[0] == "b"


def test_turns_count_thread_minutes_in_the_window_only():
    since, until = T0, T0 + timedelta(hours=6)
    ledger = effort.turns(
        {
            "turns": [
                # Started before the window and finished in it: only its overlap counts.
                {"run": "old", "project": "a", "at": (T0 - timedelta(hours=1)).isoformat()},
                # Started in the window and still running: up to now.
                {"run": "now", "project": "b", "at": (until - timedelta(minutes=30)).isoformat()},
                # A moment old: counts the floor at once.
                {"run": "new", "project": "a", "at": until.isoformat(), "borrowed": True},
                {"bad": "entry"},
            ]
        }
    )
    runs = {
        "old": {
            "state": "succeeded",
            "created_at": (T0 - timedelta(hours=1)).isoformat(),
            "finished_at": (T0 + timedelta(minutes=5)).isoformat(),
        },
        "now": {"state": "executing", "created_at": (until - timedelta(minutes=30)).isoformat()},
        "new": {"state": "queued", "created_at": until.isoformat()},
    }
    held = effort.held(ledger, runs, ["a", "b"], since, until)
    assert held["a"] == {
        "own": 5.0,
        "borrowed": effort.TURN_FLOOR_MINUTES,
        "all": 5.0 + effort.TURN_FLOOR_MINUTES,
        "turns": 1,
        "last": until,
    }
    assert held["b"]["own"] == 30.0 and held["b"]["turns"] == 1
    # The ledger keeps a day of turns at most.
    stored = {"turns": ledger}
    later = effort.record_turn(
        stored, "next", "b", until + timedelta(hours=23, minutes=45), borrowed=False
    )
    assert [e["run"] for e in later["turns"]] == ["new", "next"]


# The scheduler ----------------------------------------------------------------------------


def third_project(home: RemHome, project: Path, trading: str) -> str:
    """Add a third project, agent-research, to Rem's projects; returns its folder."""
    research = project.parent / "agent-research"
    research.mkdir()
    home.configure(
        {
            "provider": "codex",
            "model": "cli-default",
            "command_slots": {"maxWorkers": 10},
            "projects": [
                {"root": str(project), "name": "project"},
                {"root": trading, "name": "agent-trading"},
                {"root": str(research), "name": "agent-research"},
            ],
        }
    )
    home.kanban.set_participant_projects(
        "user",
        {
            "participant_id": "rem",
            "projects": [str(project), trading, str(research)],
            "expected_revision": 2,
        },
    )
    return str(research)


def one_at_a_time(home: RemHome, monkeypatch: Any) -> None:
    """The allowance's pace lets one task start, and only with nothing else running."""
    limit = home.self_work.view()["state"]["thread_limit"]
    monkeypatch.setattr(home.self_work, "_pace_room", lambda free: min(free, 1) * (free >= limit))


def ticket_runs(home: RemHome) -> list[dict[str, Any]]:
    with home.store.read() as db:
        runs = [json.loads(row[0]) for row in db.execute("SELECT body FROM runs")]
    return sorted(
        (r for r in runs if (r.get("self_work") or {}).get("kind") == "ticket"),
        key=lambda r: r["created_at"],
    )


def run_starts(home: RemHome, fake: Any, starts: int) -> list[dict[str, Any]]:
    """Let self-work start ``starts`` tickets, each finishing before the next may start.

    The clock moves on 20 minutes a start, so each turn starts at its own time.
    """
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        made = ticket_runs(home)
        if len(made) >= starts:
            return made[:starts]
        at(home, 15 + 20 * len(made))
        tick(home)
        for call in list(fake.calls):
            title = (call.get("workflow") or {}).get("chatThreadTitle", "")
            fake.released.add(title.removeprefix("Rem task: "))
        time.sleep(0.01)
    raise AssertionError(f"Only {len(ticket_runs(home))} of {starts} tickets started")


def names(runs: list[dict[str, Any]]) -> list[str]:
    return [Path(r["recipe"]["project_dir"]).name for r in runs]


def test_one_thread_at_a_time_takes_turns_between_two_projects_at_50_50(board, monkeypatch):
    """Raticode and agent-trading at 50/50 of 10 threads, the pace allowing one task at a
    time. agent-trading's tickets come first in To do, so before turns it took every start
    until its tickets ran out."""
    home, fake, project = board
    trading = trading_project(home, project)
    no_research(home)
    set_options(home, max_threads=10)
    one_at_a_time(home, monkeypatch)
    fake.hold.clear()
    for number in range(5):
        add(home, f"Trading task {number}", status="todo", project_dir=trading)
    for number in range(5):
        add(home, f"Raticode task {number}", status="todo")
    started = run_starts(home, fake, 8)
    assert names(started) == ["project", "agent-trading"] * 4
    # Nothing running was stopped to take turns.
    assert all(r["state"] not in {"cancelled", "paused"} for r in started)
    # The status line and the balance say whose turn is next and why.
    view = home.self_work.view()
    rows = {row["name"]: row for row in view["projects"]}
    assert [rows[n]["next_turn"] for n in ("project", "agent-trading")] == [True, False]
    assert rows["project"]["behind_minutes"] == rows["agent-trading"]["behind_minutes"] == 0
    turns = home.self_work.balance()["turns"]
    assert turns["next_turn"] == "project" and turns["window_hours"] == 6
    assert [p["turns"] for p in turns["projects"]] == [4, 4]


def test_40_30_30_one_thread_at_a_time_follows_the_shares_by_deficit(board, monkeypatch):
    home, fake, project = board
    trading = trading_project(home, project)
    research = third_project(home, project, trading)
    no_research(home)
    set_options(
        home,
        max_threads=10,
        project_effort={str(project): 40, trading: 30, research: 30},
    )
    one_at_a_time(home, monkeypatch)
    fake.hold.clear()
    # The two 30% projects' tickets come first in To do.
    for number in range(5):
        add(home, f"Research task {number}", status="todo", project_dir=research)
        add(home, f"Trading task {number}", status="todo", project_dir=trading)
    for number in range(5):
        add(home, f"Raticode task {number}", status="todo")
    started = names(run_starts(home, fake, 10))
    p, t, r = "project", "agent-trading", "agent-research"
    assert started == [p, t, r, p, t, r, p, t, r, p]
    assert (started.count(p), started.count(t), started.count(r)) == (4, 3, 3)


def test_a_project_with_nothing_to_start_lends_its_turn_and_is_not_penalised(board, monkeypatch):
    """Raticode has nothing to start, so agent-trading borrows its turns; once Raticode has
    work, the turns alternate again rather than Raticode catching up on what it lent."""
    home, fake, project = board
    trading = trading_project(home, project)
    no_research(home)
    set_options(home, max_threads=10)
    one_at_a_time(home, monkeypatch)
    fake.hold.clear()
    for number in range(8):
        add(home, f"Trading task {number}", status="todo", project_dir=trading)
    first = names(run_starts(home, fake, 3))
    assert first == ["agent-trading"] * 3
    for number in range(4):
        add(home, f"Raticode task {number}", status="todo")
    started = names(run_starts(home, fake, 7))
    assert started[3:] == ["project", "agent-trading", "project", "agent-trading"]
    turns = {p["name"]: p for p in home.self_work.balance()["turns"]["projects"]}
    assert turns["agent-trading"]["borrowed_minutes"] == 3 * effort.TURN_FLOOR_MINUTES
    assert all(r["state"] not in {"cancelled", "paused"} for r in ticket_runs(home))
