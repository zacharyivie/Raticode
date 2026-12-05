"""Once a task's work lands, Raticode removes its worktree and branch with plain git.

No model call decides it. A worktree that still holds something, or that another run or
program is using, stays with its reason recorded on the run, and nothing that goes wrong
here undoes or fails the landing.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from gofer.ui import rem_landed_worktrees as landed
from gofer.ui import rem_ticket_review as review
from gofer.ui.claude_sandbox import STUB_MODE
from gofer.ui.rem_home import RemHome
from gofer.ui.rem_home_store import RemHomeStore
from gofer.ui.rem_home_worktree import ensure_worktree, plan_landing_worktree
from gofer.ui.rem_kanban import get_ticket
from tests.unit.test_rem_change_worktree import change_source, prepare, project_repository
from tests.unit.test_rem_home import home, recipe, wait_run  # noqa: F401
from tests.unit.test_rem_home_landing import git
from tests.unit.test_rem_kanban import board as board  # noqa: F401
from tests.unit.test_ticket_review_land import rem_ticket_with_branch


def branches(project: Path) -> list[str]:
    return git(project, "for-each-ref", "--format=%(refname:short)", "refs/heads").split()


def landed_worktree(tmp_path: Path, title: str = "Thing") -> tuple[Path, dict[str, Any]]:
    """A change worktree with one commit, fast-forwarded into dev as Raticode lands it."""
    project = project_repository(tmp_path)
    run = {"id": "0123456789abcdef", "recipe": {"project_dir": str(project), "title": title}}
    planned = plan_landing_worktree(run, "dev")
    assert planned is not None and ensure_worktree(planned)
    checkout = Path(planned["checkout"])
    (checkout / "work.txt").write_text("work\n")
    git(checkout, "add", "work.txt")
    git(checkout, "commit", "-qm", "work")
    git(tmp_path / "dev-home", "merge", "-q", "--ff-only", planned["branch"])
    return project, planned


def test_raticode_removes_the_worktree_and_branch_after_landing_the_work(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    project = project_repository(tmp_path)
    prepare(home, project, tmp_path)
    source, turns, reviews, _ = change_source(home, project)
    home.source = source
    task = home.create_task({"request_id": "clean", **recipe(project)})["task"]
    run = wait_run(home, task["id"], {"succeeded", "blocked"}, timeout=30)
    assert run["state"] == "succeeded", run
    # One worker turn and one review, as before: the cleanup asks no model anything.
    assert len(turns) == 1 and len(reviews) == 1
    worktree = run["worktree"]
    checkout, branch = Path(worktree["checkout"]), worktree["branch"]
    assert git(project, "show", "dev:feature.txt") == "feature"
    assert run["landed"]["tip"] == git(project, "rev-parse", "dev")
    # The landed worktree and its branch are gone; git has no record of either.
    assert not checkout.exists()
    assert branch not in branches(project)
    assert str(checkout) not in git(project, "worktree", "list")
    cleanup = run["worktree_cleanups"][branch]
    assert cleanup["state"] == "removed" and cleanup["tip"] == run["landed"]["tip"]
    # The setup linked .venv into the worktree; removing the link left its target alone.
    assert (project / ".venv" / "marker").read_text() == "installed\n"
    # The user's checkout and branch weren't touched.
    assert git(project, "branch", "--show-current") == "test"
    assert git(project, "status", "--porcelain") == ""
    # The ticket's patch still shows the landed work from the recorded commit.
    patch = review.read_rem_patch(run)
    assert [f["path"] for f in patch["files"]] == ["feature.txt"]
    assert patch["merge"]["state"] == "landed"


def test_a_cleanup_failure_keeps_the_landing_and_records_why(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    project = project_repository(tmp_path)
    prepare(home, project, tmp_path)

    def broken(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(landed, "remove_landed_worktree", broken)
    source, _, _, _ = change_source(home, project)
    home.source = source
    task = home.create_task({"request_id": "broken", **recipe(project)})["task"]
    run = wait_run(home, task["id"], {"succeeded", "blocked"}, timeout=30)
    assert run["state"] == "succeeded", run
    branch = run["worktree"]["branch"]
    assert git(project, "rev-parse", "dev") == git(project, "rev-parse", branch)
    assert Path(run["worktree"]["checkout"]).is_dir()
    cleanup = run["worktree_cleanups"][branch]
    assert cleanup["state"] == "kept" and "disk on fire" in cleanup["reason"]
    assert cleanup["retry"] is True


def test_uncommitted_and_untracked_work_keeps_the_worktree(tmp_path: Path):
    project, worktree = landed_worktree(tmp_path)
    checkout = Path(worktree["checkout"])
    (checkout / "README.md").write_text("edited\n")
    kept = landed.remove_landed_worktree(worktree, "dev")
    assert kept["state"] == "kept" and kept["reason"] == "It has uncommitted changes."
    assert kept["retry"] is False
    git(checkout, "checkout", "README.md")
    (checkout / "notes.txt").write_text("not committed\n")
    kept = landed.remove_landed_worktree(worktree, "dev")
    assert kept["state"] == "kept" and kept["reason"] == "It has untracked files."
    assert checkout.is_dir() and (checkout / "notes.txt").exists()
    assert worktree["branch"] in branches(project)


def test_commits_the_landing_branch_lacks_keep_the_worktree(tmp_path: Path):
    project, worktree = landed_worktree(tmp_path)
    checkout = Path(worktree["checkout"])
    (checkout / "more.txt").write_text("more\n")
    git(checkout, "add", "more.txt")
    git(checkout, "commit", "-qm", "more")
    kept = landed.remove_landed_worktree(worktree, "dev")
    assert kept["state"] == "kept"
    assert kept["reason"] == f"{worktree['branch']} has commits that aren't on dev."
    assert checkout.is_dir() and worktree["branch"] in branches(project)
    # Shared branches are never one task's, whatever they contain.
    assert landed.remove_landed_worktree({**worktree, "branch": "main"}, "dev")["state"] == "kept"


def test_a_worktree_another_run_uses_is_kept(tmp_path: Path):
    project, worktree = landed_worktree(tmp_path)
    store = RemHomeStore(tmp_path / "data")
    other = {
        "id": "other-run",
        "task_id": "other-task",
        "occurrence": "o1",
        "state": "paused",
        "recipe": {"title": "Another task", "project_dir": worktree["root"]},
    }
    with store.connect() as db:
        store.put(db, "runs", other)
    kept = landed.after_landing(store, {"id": "own-run"}, worktree, "dev")
    assert kept["state"] == "kept" and kept["retry"] is True
    assert kept["reason"] == "Another run is using it: Another task."
    assert Path(worktree["checkout"]).is_dir() and worktree["branch"] in branches(project)
    # The run's own record doesn't count as another run.
    with store.connect() as db:
        store.put(db, "runs", {**other, "state": "succeeded"})
    assert landed.after_landing(store, {"id": "own-run"}, worktree, "dev")["state"] == "removed"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")
def test_a_worktree_a_program_works_in_is_kept_and_removed_on_a_later_try(tmp_path: Path):
    project, worktree = landed_worktree(tmp_path)
    checkout = Path(worktree["checkout"])
    store = RemHomeStore(tmp_path / "data")
    run = {"id": "run-1", "task_id": "t", "occurrence": "o", "state": "succeeded"}
    program = subprocess.Popen(["sleep", "60"], cwd=checkout)
    try:
        kept = landed.after_landing(store, run, worktree, "dev")
        assert kept["state"] == "kept" and kept["retry"] is True
        assert kept["reason"] == f"A running program (process {program.pid}) is using it."
        with store.connect() as db:
            store.put(db, "runs", {**run, "worktree_cleanups": landed.recorded(run, kept)})
        # Still in use at the hourly retry: it stays.
        assert landed.retry_kept(store) == 0 and checkout.is_dir()
    finally:
        program.kill()
        program.wait()
    assert landed.retry_kept(store) == 1
    assert not checkout.exists() and worktree["branch"] not in branches(project)
    with store.read() as db:
        saved = json.loads(db.execute("SELECT body FROM runs").fetchone()[0])
    assert saved["worktree_cleanups"][worktree["branch"]]["state"] == "removed"
    # Nothing is left to try.
    assert landed.retry_kept(store) == 0


def test_the_hourly_retry_reads_only_the_cleanup_records(tmp_path: Path):
    import tracemalloc

    store = RemHomeStore(tmp_path / "data")
    # Landed runs with large traces, none due for another try.
    entry = {"state": "kept", "retry": False, "at": "2026-11-30T00:00:00+00:00"}
    with store.connect() as db:
        for number in range(30):
            store.put(
                db,
                "runs",
                {
                    "id": f"run-{number}",
                    "task_id": f"task-{number}",
                    "occurrence": f"o{number}",
                    "state": "succeeded",
                    "worker_traces": "x" * 1_000_000,
                    "worktree_cleanups": {f"branch-{number}": entry},
                },
            )
    tracemalloc.start()
    try:
        assert landed.retry_kept(store) == 0
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    # The 30 MB of traces stay in the database.
    assert peak < 3_000_000


def test_sandbox_mount_stubs_go_and_running_it_again_is_harmless(tmp_path: Path):
    project, worktree = landed_worktree(tmp_path)
    checkout = Path(worktree["checkout"])
    # Empty read-only files a stopped sandboxed command leaves where it ran.
    for name in (".bashrc", ".claude/settings.json"):
        stub = checkout / name
        stub.parent.mkdir(exist_ok=True)
        stub.touch()
        stub.chmod(STUB_MODE)
    done = landed.remove_landed_worktree(worktree, "dev")
    assert done["state"] == "removed", done
    assert not checkout.exists() and worktree["branch"] not in branches(project)
    again = landed.remove_landed_worktree(worktree, "dev")
    assert again["state"] == "removed"


def test_git_refusing_keeps_the_worktree_and_never_forces(tmp_path: Path):
    project, worktree = landed_worktree(tmp_path)
    checkout = Path(worktree["checkout"])
    git(project, "worktree", "lock", str(checkout))
    kept = landed.remove_landed_worktree(worktree, "dev")
    assert kept["state"] == "kept" and kept["reason"].startswith("git refused:")
    assert checkout.is_dir() and worktree["branch"] in branches(project)
    git(project, "worktree", "unlock", str(checkout))
    assert landed.remove_landed_worktree(worktree, "dev")["state"] == "removed"


def test_accepting_a_rem_ticket_deletes_its_landed_branch(board, tmp_path: Path):  # noqa: F811
    rem, _, project = board
    created, _, tip = rem_ticket_with_branch(rem, project, tmp_path)
    address = {"ticket_id": created["id"], "scope": "rem"}
    patch = rem.kanban.patch(address)
    with rem.store.read() as db:
        revision = get_ticket(db, created["id"])["revision"]
    result = rem.kanban.act(
        "user",
        {
            **address,
            "action": "land",
            "expected_revision": revision,
            "patch_revision": patch["revision"],
        },
        "accept",
    )
    assert result["landed"] is True and git(project, "rev-parse", "dev") == tip
    assert "rem/fix-1234" not in branches(project)
    with rem.store.read() as db:
        run = rem.store.get(db, "runs", "run-1")
    assert run["worktree_cleanups"]["rem/fix-1234"]["state"] == "removed"
    # The landed ticket still shows what it changed.
    after = rem.kanban.patch(address)
    assert after["files"][0]["modified"] == "one\nTWO\n"
