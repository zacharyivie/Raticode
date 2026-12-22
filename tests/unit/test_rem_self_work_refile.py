"""Re-rooting moves a misfiled ticket only into an assigned project, and at most twice.

rem_self_work_refile holds what self-work's tick runs before it starts anything: a ticket in
To do or Backlog whose text names files only another assigned project has is filed there,
with a timeline entry, and the caller's cache keeps the same ticket from being checked again
until it changes.
"""

from typing import Any

from gofer.ui import rem_self_work_refile as refile
from gofer.ui.rem_kanban import get_ticket, put_ticket, read_tickets
from tests.unit.test_auto_mode_blocks import projects, timeline_titles
from tests.unit.test_rem_kanban import add, ticket
from tests.unit.test_rem_kanban import board as board

NAMES_CODE = "Replace the bare next() in src/app/server.py with a default."


def no_run(db: Any, task_id: str) -> None:
    raise AssertionError("only a blocked ticket reads its run")


def pass_once(home: Any, filed: dict[tuple[Any, ...], bool], usable: set[str]) -> int:
    with home.store.read() as db:
        tickets = read_tickets(db, "backlog", "todo", "blocked")
    return refile.refile(home.store, filed, tickets, usable, no_run)


def test_a_ticket_naming_another_projects_files_moves_there_once(board, tmp_path):
    home, _, _ = board
    vault, code = projects(tmp_path)
    add(home, "Snapshot", project_dir=str(vault), description=NAMES_CODE)
    filed: dict[tuple[Any, ...], bool] = {}
    usable = {str(vault), str(code)}

    assert pass_once(home, filed, usable) == 1
    moved = ticket(home, "Snapshot")
    assert moved["project_dir"] == str(code)
    with home.store.read() as db:
        stored = get_ticket(db, moved["ticket_id"])
    assert stored["rerooted"]["count"] == 1 and stored["rerooted"]["from"] == str(vault)
    assert stored["rerooted"]["pending"] is False
    assert "Moved to the project its code is in" in timeline_titles(home, "Snapshot")
    # The cache is the caller's and is filled in place.
    assert len(filed) == 1
    # Filed where its code is now, so the next pass leaves it alone.
    assert pass_once(home, filed, usable) == 0


def test_a_ticket_moves_only_into_an_assigned_project(board, tmp_path):
    home, _, _ = board
    vault, _code = projects(tmp_path)
    add(home, "Snapshot", project_dir=str(vault), description=NAMES_CODE)

    assert pass_once(home, {}, {str(vault)}) == 0
    assert ticket(home, "Snapshot")["project_dir"] == str(vault)


def test_a_ticket_already_moved_max_reroots_times_stays_put(board, tmp_path):
    home, _, _ = board
    vault, code = projects(tmp_path)
    add(home, "Snapshot", project_dir=str(vault), description=NAMES_CODE)
    found = ticket(home, "Snapshot")
    with home.store.connect() as db:
        stored = get_ticket(db, found["ticket_id"])
        stored["rerooted"] = {"count": refile.MAX_REROOTS, "to": str(vault)}
        put_ticket(db, stored)

    assert pass_once(home, {}, {str(vault), str(code)}) == 0
    assert ticket(home, "Snapshot")["project_dir"] == str(vault)


def test_move_in_moves_a_ticket_once_inside_the_callers_transaction(board, tmp_path):
    home, _, _ = board
    vault, code = projects(tmp_path)
    add(home, "Snapshot", project_dir=str(vault), description="Tidy the notes.")
    found = ticket(home, "Snapshot")
    with home.store.connect() as db:
        revision = get_ticket(db, found["ticket_id"])["revision"]
        assert refile.move_in(db, found["ticket_id"], str(code), None) == 1
        # Already there: nothing to do.
        assert refile.move_in(db, found["ticket_id"], str(code), None) == 0
        stored = get_ticket(db, found["ticket_id"])
    assert stored["project_dir"] == str(code) and stored["revision"] == revision + 1
    assert stored["rerooted"]["count"] == 1 and stored["rerooted"]["run_id"] is None


def test_the_check_cache_stays_bounded(board, tmp_path):
    home, _, _ = board
    vault, code = projects(tmp_path)
    add(home, "Snapshot", project_dir=str(vault), description="Tidy the notes.")
    filed: dict[tuple[Any, ...], bool] = {("old", n): True for n in range(refile.FILED_LIMIT)}

    assert pass_once(home, filed, {str(vault), str(code)}) == 0
    assert len(filed) == refile.FILED_LIMIT and ("old", 0) not in filed


def test_with_retry_blocked_tasks_off_a_blocked_ticket_stays_put(board, tmp_path):
    """Moving a Blocked ticket starts it again, so with "Retry blocked tasks" off it stays,
    unchecked, and a later pass with the switch back on still looks at it."""
    home, _, _ = board
    vault, code = projects(tmp_path)
    add(home, "Snapshot", project_dir=str(vault), description=NAMES_CODE)
    found = ticket(home, "Snapshot")
    with home.store.connect() as db:
        stored = get_ticket(db, found["ticket_id"])
        stored["status"] = "blocked"
        put_ticket(db, stored)
    filed: dict[tuple[Any, ...], bool] = {}
    with home.store.read() as db:
        tickets = read_tickets(db, "backlog", "todo", "blocked")
    assert (
        refile.refile(home.store, filed, tickets, {str(vault), str(code)}, no_run, blocked=False)
        == 0
    )
    assert ticket(home, "Snapshot")["project_dir"] == str(vault) and filed == {}
