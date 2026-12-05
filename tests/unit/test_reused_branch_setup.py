"""Setup commands never run on a branch a worker already committed to.

A project's approved worktree setup runs its commands as the user, outside any sandbox,
and a command such as ``sh setup.sh`` runs whatever the checkout's own ``setup.sh`` says.
Raticode used to run the commands in every checkout it made: also when it checked out a
branch again that already held a worker's commits (Rem starting a run whose checkout was
gone) and in a worktree an earlier
run passed on (``_carry_on``). So a worker's planted ``setup.sh`` ran unsandboxed before
anyone reviewed it. Now such a checkout gets the setup the way Raticode's project check
does: without commands, reported as ``commands_not_run``. A worktree made fresh from its
base still runs the approved commands.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from gofer.ui import worktree_setup
from gofer.ui.rem_home import RemHome
from gofer.ui.rem_home_worktree import ensure_worktree
from tests.helpers.git import git
from tests.unit.test_rem_home import home, recipe  # noqa: F401
from tests.unit.test_rem_home_landing import decide_branch
from tests.unit.test_rem_thread_parity import thread_defaults

SETUP = json.dumps({"setup": "sh setup.sh", "link": [".venv"]})
# What a worker commits: its own setup.sh, and a setup file that runs more.
# Each script marks beside the project folder, so the mark outlasts the checkout.
PLANTED = 'echo planted > "$RATICODE_PROJECT_ROOT/../planted-ran.txt"\n'
BASE = 'echo base > "$RATICODE_PROJECT_ROOT/../base-ran.txt"\n'
CHANGED_SETUP = json.dumps({"setup": ["sh setup.sh", "sh setup.sh"], "link": [".venv"]})


def setup_project(tmp_path: Path, branch: str = "dev") -> Path:
    """A project whose approved setup runs its own setup.sh, which marks that it ran."""
    project = tmp_path / "repo"
    project.mkdir()
    git(project, "init", "-q", "-b", branch)
    (project / ".gitignore").write_text(".venv\n.worktrees/\n*-ran.txt\n")
    (project / ".raticode").mkdir()
    (project / ".raticode" / "worktree-setup.json").write_text(SETUP)
    (project / "setup.sh").write_text(BASE)
    (project / "README.md").write_text("hello\n")
    git(project, "add", "-A")
    git(project, "commit", "-qm", "init")
    (project / ".venv").mkdir()
    (project / ".venv" / "marker").write_text("installed\n")
    return project


def approve(data_dir: Path, project: Path) -> None:
    worktree_setup.Approvals(data_dir).approve(
        worktree_setup.project_key(project), str(project), SETUP
    )


def plant(checkout: Path) -> None:
    """A worker's commit: a setup.sh of its own and a setup file that wants more."""
    (checkout / "setup.sh").write_text(PLANTED)
    (checkout / ".raticode" / "worktree-setup.json").write_text(CHANGED_SETUP)
    git(checkout, "add", "-A")
    git(checkout, "commit", "-qm", "worker: setup")


def rem_project(home: RemHome, tmp_path: Path) -> Path:  # noqa: F811
    project = setup_project(tmp_path)
    home.configure({"provider": "claude_code", "resources": thread_defaults(tmp_path)})
    decide_branch(home, project)
    approve(home.data_dir, project)
    return project


def resources(home: RemHome) -> dict[str, Any]:  # noqa: F811
    with home.store.read() as db:
        return dict(home.store.setting(db, "config")["resources"])


def writer_run(home: RemHome, project: Path, n: int = 1) -> dict[str, Any]:  # noqa: F811
    run = {
        "id": f"run-{n}-0123456789",
        "task_id": f"task-{n}",
        "occurrence": f"ticket:k1:{n}",
        "state": "executing",
        "epoch": 1,
        "created_at": f"2026-11-30T10:0{n}:00+00:00",
        "recipe": recipe(project),
        "config": {"resources": resources(home)},
        "self_work": {"kind": "ticket", "ticket_id": "k1"},
    }
    planned = home._landing_worktree(run)
    assert planned is not None
    return {**run, "worktree": planned}


def store(home: RemHome, run: dict[str, Any]) -> None:  # noqa: F811
    with home.store.connect() as db:
        home.store.put(db, "runs", run)


def start(home: RemHome, identity: str) -> dict[str, Any]:  # noqa: F811
    """Rem's start path for a run: its worktree and setup, then (stopped) no turn."""
    home.stop.set()
    home._run(identity, threading.Event())
    with home.store.read() as db:
        return home.store.get(db, "runs", identity)


def test_ensure_worktree_tells_a_fresh_branch_from_one_a_worker_committed_to(
    tmp_path: Path,
) -> None:
    project = setup_project(tmp_path)
    base = git(project, "rev-parse", "HEAD")

    def plan(name: str) -> dict[str, str]:
        checkout = tmp_path / "worktrees" / name
        return {
            "checkout": str(checkout),
            "root": str(checkout),
            "repository": str(project),
            "branch": name,
            "base": base,
        }

    fresh = plan("fresh")
    assert ensure_worktree(fresh) == "new"
    assert ensure_worktree(fresh) is None  # already there
    # Checked out again with no commits of its own (Rem restarted early): still fresh.
    git(project, "worktree", "remove", "--force", fresh["checkout"])
    assert ensure_worktree(fresh) == "new"

    worked = plan("worked")
    assert ensure_worktree(worked) == "new"
    plant(Path(worked["checkout"]))
    git(project, "worktree", "remove", "--force", worked["checkout"])
    assert ensure_worktree(worked) == "reused"
    assert (Path(worked["checkout"]) / "setup.sh").read_text() == PLANTED


def test_rem_start_on_a_branch_a_worker_committed_to_never_runs_setup_commands(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
) -> None:
    project = rem_project(home, tmp_path)
    run = writer_run(home, project)
    planned = run["worktree"]
    checkout = Path(planned["checkout"])
    # An earlier start made the branch and the worker committed to it; then the checkout
    # went away, and Rem starts the run again on the branch it left.
    assert ensure_worktree(planned)
    plant(checkout)
    git(project, "worktree", "remove", "--force", str(checkout))
    store(home, run)

    started = start(home, run["id"])
    setup = started["worktree_setup"]
    assert setup["status"] == "commands_not_run", setup
    assert (checkout / "setup.sh").read_text() == PLANTED
    assert not (tmp_path / "planted-ran.txt").exists()
    assert not (tmp_path / "base-ran.txt").exists()
    # The worker's setup file never reaches the user as a version waiting for approval.
    assert worktree_setup.Approvals(home.data_dir).pending() == []


def test_rem_start_in_a_fresh_worktree_still_runs_the_approved_setup(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
) -> None:
    project = rem_project(home, tmp_path)
    run = writer_run(home, project)
    store(home, run)

    started = start(home, run["id"])
    assert started["worktree_setup"]["status"] == "passed", started["worktree_setup"]
    assert (tmp_path / "base-ran.txt").read_text() == "base\n"
    assert [s.get("command") for s in started["worktree_setup"]["steps"]] == [None, "sh setup.sh"]


def test_a_continued_worktree_never_runs_setup_commands(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
) -> None:
    project = rem_project(home, tmp_path)
    first = writer_run(home, project, 1)
    planned = first["worktree"]
    checkout = Path(planned["checkout"])
    assert ensure_worktree(planned)
    plant(checkout)
    # Its setup never finished, so the next attempt tries it again in the same worktree.
    store(home, {**first, "state": "blocked"})
    second = writer_run(home, project, 2)
    again = second["worktree"]
    assert again["continues"] == first["id"] and again["checkout"] == planned["checkout"]
    store(home, second)

    home._carry_on(second["id"], again, threading.Event())
    with home.store.read() as db:
        setup = home.store.get(db, "runs", second["id"])["worktree_setup"]
    assert setup["status"] == "commands_not_run", setup
    assert not (tmp_path / "planted-ran.txt").exists()
    assert worktree_setup.Approvals(home.data_dir).pending() == []
