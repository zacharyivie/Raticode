"""A board ticket keeps one worktree across its attempts, and a repeat failure stops there.

Each attempt at a ticket is a task of its own (``ticket:<id>:<n>``). Raticode used to look
for an earlier worktree only among runs of the same task, so every fresh start of a
blocked ticket planned a new ``.worktrees/<slug>-<run id>`` from dev and began the work
again. On 2026-11-29 that left three worktrees each for REM-605, 615, 623, 624 and 625,
all blocked on the same check failure, a missing ``frontend/node_modules`` that no change
to the work could fix.
"""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from gofer.ui import rem_project_checks as project_checks
from gofer.ui import rem_run_prompts as run_prompts
from gofer.ui.rem_home import RemHome
from gofer.ui.rem_home_worktree import ensure_worktree
from gofer.ui.rem_kanban import get_ticket, put_ticket
from tests.unit.test_auto_mode_blocks import runs_of, timeline_titles, wait_until
from tests.unit.test_rem_change_worktree import on_dev, prepare, project_repository
from tests.unit.test_rem_home import home, recipe  # noqa: F401
from tests.unit.test_rem_home_landing import git
from tests.unit.test_rem_kanban import at, set_options, tick, ticket
from tests.unit.test_rem_kanban import board as board
from tests.unit.test_ticket_timeline import begin, put_run


def attempt(
    resources: dict[str, Any],
    project: Path,
    n: int,
    *,
    ticket_id: str = "k1",
    state: str = "blocked",
) -> dict[str, Any]:
    """One attempt at a ticket, as rem_self_work._begin_ticket makes it: a task of its own."""
    return {
        "id": f"{ticket_id}-run-{n}-0123456789",
        "task_id": f"{ticket_id}-task-{n}",
        "occurrence": f"ticket:{ticket_id}:{n}",
        "state": state,
        "created_at": f"2026-11-29T10:0{n}:00+00:00",
        "recipe": recipe(project),
        "config": {"resources": resources},
        "self_work": {"kind": "ticket", "ticket_id": ticket_id},
    }


def store(home: RemHome, run: dict[str, Any]) -> None:  # noqa: F811
    with home.store.connect() as db:
        home.store.put(db, "runs", run)


def test_a_blocked_tickets_fresh_start_continues_in_its_one_worktree(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    project = project_repository(tmp_path)
    resources = prepare(home, project, tmp_path)
    first = attempt(resources, project, 1)
    planned = home._landing_worktree(first)
    assert planned is not None and ensure_worktree(planned)
    checkout = Path(planned["checkout"])
    (checkout / "work.txt").write_text("work\n")
    git(checkout, "add", "work.txt")
    git(checkout, "commit", "-qm", "work")
    store(home, {**first, "worktree": planned, "worktree_setup": {"status": "passed"}})

    # Started again as a new task, the ticket continues in the worktree that holds its work.
    second = attempt(resources, project, 2)
    again = home._landing_worktree(second)
    assert again is not None
    assert again["checkout"] == planned["checkout"] and again["branch"] == planned["branch"]
    assert again["continues"] == first["id"]
    text = run_prompts.worktree_text({"worktree": again}, checkout, second["recipe"], skill="x")
    assert "already holds an earlier attempt" in text and "git log dev..HEAD" in text

    # Another ticket with the same title gets a worktree of its own.
    other = home._landing_worktree(attempt(resources, project, 3, ticket_id="k2"))
    assert other is not None and other["checkout"] != planned["checkout"]

    # Two runs never share it: while the second attempt runs, a third gets a new one.
    store(home, {**second, "state": "executing", "worktree": again})
    busy = home._landing_worktree(attempt(resources, project, 4))
    assert busy is not None and busy["checkout"] != planned["checkout"]

    # Once the work landed on dev, the next attempt starts from dev again.
    store(home, {**second, "state": "blocked", "worktree": again})
    git(tmp_path / "dev-home", "merge", "-q", "--ff-only", planned["branch"])
    landed = home._landing_worktree(attempt(resources, project, 5))
    assert landed is not None and landed["checkout"] != planned["checkout"]
    assert "continues" not in landed


def test_a_continued_worktree_moves_onto_the_newest_dev_and_gets_its_setup(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    project = project_repository(tmp_path)
    resources = prepare(home, project, tmp_path)
    first = attempt(resources, project, 1)
    planned = home._landing_worktree(first)
    assert planned is not None and ensure_worktree(planned)
    checkout = Path(planned["checkout"])
    (checkout / "work.txt").write_text("work\n")
    git(checkout, "add", "work.txt")
    git(checkout, "commit", "-qm", "work")
    # Its setup never ran (as when the project had no approved setup), and dev moved on.
    store(home, {**first, "worktree": planned})
    on_dev(tmp_path, "landed-since.txt", "landed\n")
    dev = git(project, "rev-parse", "dev")
    second = attempt(resources, project, 2)
    again = home._landing_worktree(second)
    assert again is not None and again["continues"] == first["id"]
    store(home, {**second, "state": "executing", "worktree": again})
    home._carry_on(second["id"], again, threading.Event())
    with home.store.read() as db:
        current = home.store.get(db, "runs", second["id"])
    # The earlier work goes on from the newest dev, with what landed there since.
    assert git(checkout, "merge-base", "HEAD", "dev") == dev
    assert (checkout / "landed-since.txt").exists() and (checkout / "work.txt").exists()
    assert current["worktree"]["base"] == dev
    assert current["worktree_setup"]["status"] == "passed"
    assert (checkout / ".venv").is_symlink()


def failed_check(folder: str, seconds: float, line: str) -> dict[str, Any]:
    """A confirmed failure of the decided check, as rem_project_checks records it."""
    scratch = f"/data/run-scratch/check-{int(seconds * 1000):032x}/worktree"
    return {
        "command": "python3 scripts/check-dev.py",
        "folder": folder,
        "ran_in": project_checks.FRESH_WORKTREE,
        "ran_folder": scratch,
        "exit_code": 1,
        "passed": False,
        "confirmed": True,
        "head": f"{int(seconds * 1000):040x}",
        "output": (
            f"Checking {scratch} with .venv/bin/python\n"
            f"PASS  ruff check src tests                  {seconds} s\n"
            "FAIL  frontend lint                         0.0 s\n"
            f"--- frontend lint: npm run lint\n{line}\ncheck-dev: 9 passed, 2 failed\n"
        ),
    }


MISSING = "frontend/node_modules is missing: run npm ci in frontend first."


def test_a_check_failure_fingerprint_ignores_what_changes_between_runs():
    one = failed_check("/repo/.worktrees/a", 0.2, MISSING)
    two = failed_check("/repo/.worktrees/a-5a38fe13", 0.4, MISSING)
    assert project_checks.failure_signature(one) == project_checks.failure_signature(two) != ""
    other = failed_check("/repo/.worktrees/a", 0.2, "src/App.jsx: 'x' is defined but never used")
    assert project_checks.failure_signature(other) != project_checks.failure_signature(one)
    assert project_checks.failure_signature({**one, "passed": True}) == ""
    assert project_checks.failure_signature(None) == ""


def blocked_on_check(
    home: Any,  # noqa: F811
    title: str,
    line: str,
    *,
    before: str,
    setup: str = "",
) -> None:
    """A ticket blocked on the check, after Rem already got it going once on ``before``."""
    current = begin(home, title)
    check = failed_check(str(home.data_dir), 0.3, line)
    if setup:
        check["setup"] = setup
    put_run(
        home,
        {
            **current,
            "state": "blocked",
            "project_check": check,
            "summary_short": project_checks.GAVE_UP + project_checks.summary(check),
            "finished_at": datetime.now(UTC).isoformat(),
        },
    )
    home.self_work.reconcile()
    found = ticket(home, title)
    assert found["status"] == "blocked"
    assert found["block_reason"].startswith(project_checks.GAVE_UP)
    # What the check said when Rem followed up the last time, on other work.
    earlier = failed_check(str(home.data_dir), 0.9, before)
    with home.store.connect() as db:
        raw = get_ticket(db, found["ticket_id"])
        raw.update(
            auto_unblocks=1,
            unblock={
                "episode": "earlier",
                "action": "follow_up",
                "note": "Rem followed up in its thread.",
                "at": "2026-11-29T10:00:00+00:00",
                "check": project_checks.failure_signature(earlier),
            },
        )
        put_ticket(db, raw)


def test_the_same_check_failure_after_a_follow_up_leaves_the_ticket_blocked(board):
    home, _, _ = board  # noqa: F811
    set_options(home, auto_approve_proposals=True, confirm_auto_approve=True)
    blocked_on_check(home, "Same", MISSING, before=MISSING)
    blocked_on_check(home, "Changed", MISSING, before="src/App.jsx: 'x' is never used")
    unapproved = project_checks.UNAPPROVED_SETUP
    blocked_on_check(home, "Unapproved", MISSING, before=MISSING, setup=unapproved)
    at(home, 15)
    # A failure that changed with the work still gets a fresh start in auto mode.
    wait_until(home, lambda: len(runs_of(home, "Changed")) >= 2)
    for _ in range(3):
        tick(home)
    # The same failure again: no new task, thread or worktree, and the ticket says why.
    same = ticket(home, "Same")
    assert same["status"] == "blocked" and len(runs_of(home, "Same")) == 1
    assert "Still blocked" in timeline_titles(home, "Same")
    with home.store.read() as db:
        raw = get_ticket(db, same["ticket_id"])
    assert raw["unblock"]["action"] == "leave"
    assert "failed the same way again" in raw["unblock"]["note"]
    assert raw["unblock"]["note"].endswith(same["block_reason"])
    assert json.dumps(raw["unblock"]).count(project_checks.GAVE_UP) == 1
    assert "outside this ticket" in raw["unblock"]["note"]
    # When the check skipped a setup file nobody approved, the note says to approve it.
    held = ticket(home, "Unapproved")
    assert held["status"] == "blocked" and len(runs_of(home, "Unapproved")) == 1
    with home.store.read() as db:
        note = get_ticket(db, held["ticket_id"])["unblock"]["note"]
    assert "Approve the setup in Raticode, then move this ticket to To do." in note
