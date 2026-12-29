"""Raticode makes a writer task's change worktree before its first turn and lands it.

For a project with a worktree skill and a decided landing branch (``branch.integration``),
the worktree goes under ``<repository>/.worktrees/<slug>`` from local dev (decision D-5),
the project's approved setup links its dependencies there, and nothing reaches dev until
the review accepts the work. Then Raticode moves the branch onto the newest dev, checks it
again when that changed it, and fast-forwards dev. A conflict, or a dev that keeps moving,
goes back to the worker as a repair turn.
"""

from __future__ import annotations

import json
import shlex
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from gofer.ui import rem_run_prompts as run_prompts
from gofer.ui import ticket_patch, worktree_setup
from gofer.ui.rem_home import RemHome
from gofer.ui.rem_home_worktree import (
    drop_unused_worktree,
    ensure_worktree,
    plan_landing_worktree,
    release_worktree,
    reusable_landing_worktree,
)
from tests.unit.test_rem_home import home, recipe, wait_run  # noqa: F401
from tests.unit.test_rem_home_landing import decide_branch, git, passing_review, shell
from tests.unit.test_rem_thread_parity import thread_defaults

SETUP = json.dumps({"link": [".venv"]})


def project_repository(tmp_path: Path) -> Path:
    """The project's own checkout is on test, a commit ahead of dev; dev is elsewhere."""
    project = tmp_path / "repo"
    project.mkdir()
    git(project, "init", "-q", "-b", "test")
    (project / ".gitignore").write_text(".venv\n.worktrees/\n")
    (project / ".raticode").mkdir()
    (project / ".raticode" / "worktree-setup.json").write_text(SETUP)
    (project / "README.md").write_text("hello\n")
    git(project, "add", "-A")
    git(project, "commit", "-qm", "init")
    git(project, "branch", "dev")
    git(project, "worktree", "add", "-q", str(tmp_path / "dev-home"), "dev")
    (project / "only-on-test.txt").write_text("the user's running branch\n")
    git(project, "add", "only-on-test.txt")
    git(project, "commit", "-qm", "test only")
    (project / ".venv").mkdir()
    (project / ".venv" / "marker").write_text("installed\n")
    return project


def on_dev(tmp_path: Path, name: str, text: str) -> None:
    """Another change lands on dev, as a different task would."""
    folder = tmp_path / "dev-home"
    (folder / name).write_text(text)
    git(folder, "add", name)
    git(folder, "commit", "-qm", f"other: {name}")


def running_worktree(home: RemHome) -> dict[str, Any]:  # noqa: F811
    with home.store.read() as db:
        runs = [json.loads(row[0]) for row in db.execute("SELECT body FROM runs")]
    return next(r["worktree"] for r in runs if r.get("worktree"))


def prepare(home: RemHome, project: Path, tmp_path: Path) -> dict[str, Any]:  # noqa: F811
    resources = thread_defaults(tmp_path)
    home.configure({"provider": "claude_code", "resources": resources})
    decide_branch(home, project)
    worktree_setup.Approvals(home.data_dir).approve(
        worktree_setup.project_key(project), str(project), SETUP
    )
    return resources


def change_source(
    home: RemHome,  # noqa: F811
    project: Path,
    *,
    during_review: Callable[[int], None] | None = None,
    repair: Callable[[Path, int], None] | None = None,
    first: Callable[[Path], list[str]] | None = None,
):
    """A worker that commits feature.txt in Raticode's worktree, and a passing reviewer."""
    turns: list[dict[str, Any]] = []
    reviews: list[dict[str, Any]] = []
    dev_during: list[str] = []

    async def source(**kwargs: Any):
        if "independent read-only reviewer" in kwargs["agent_instructions"]:
            reviews.append(kwargs)
            dev_during.append(git(project, "rev-parse", "dev"))
            if during_review:
                during_review(len(reviews))
            for event in passing_review():
                yield event
            return
        turns.append(kwargs)
        root = Path(running_worktree(home)["root"])
        if len(turns) == 1:
            if first:
                commands = first(root)
            else:
                (root / "feature.txt").write_text("feature\n")
                git(root, "add", "feature.txt")
                git(root, "commit", "-qm", "feat: feature")
                commands = [f'git -C {root} commit -m "feat: feature"']
            for command in commands:
                yield shell(command)
        elif repair:
            repair(root, len(turns))
        dev_during.append(git(project, "rev-parse", "dev"))
        yield shell("pytest tests/test_feature.py")
        yield {"type": "final", "message": {"body": f"Turn {len(turns)} committed."}}

    return source, turns, reviews, dev_during


def no_merges(project: Path, since: str) -> None:
    assert git(project, "rev-list", "--merges", f"{since}..dev") == ""


def test_the_change_worktree_starts_from_local_dev_not_the_checkouts_head(tmp_path: Path):
    project = project_repository(tmp_path)
    dev = git(project, "rev-parse", "dev")
    assert git(project, "rev-parse", "HEAD") != dev
    run = {"id": "0123456789abcdef", "recipe": {"project_dir": str(project), "title": "Fix: it!"}}
    planned = plan_landing_worktree(run, "dev")
    assert planned is not None
    assert planned["checkout"] == str(project / ".worktrees" / "fix-it")
    assert (planned["branch"], planned["base"], planned["lands"]) == ("fix-it", dev, "dev")
    assert ensure_worktree(planned)
    assert git(Path(planned["checkout"]), "rev-parse", "HEAD") == dev
    assert not (Path(planned["checkout"]) / "only-on-test.txt").exists()
    # A taken slug gets the run's id, so another task's worktree is never reused.
    again = plan_landing_worktree(run, "dev")
    assert again is not None and again["branch"] == "fix-it-01234567"
    assert plan_landing_worktree(run, "no-such-branch") is None


def test_review_retry_after_an_unused_worktree_was_removed_gets_a_new_one(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    project = project_repository(tmp_path)
    git(project, "branch", "trunk", "dev")
    home.configure({"provider": "codex", "resources": thread_defaults(tmp_path)})
    decide_branch(home, project, "trunk")
    seen: list[tuple[Path, str]] = []

    async def source(**options: Any):
        root = Path(options["working_dir"])
        seen.append((root, git(root, "rev-parse", "HEAD")))
        if options["workflow"]["remManagedTask"]["readOnly"]:
            if len(seen) == 2:
                raise RuntimeError("Review interrupted")
            for event in passing_review():
                yield event
            return
        yield shell("pytest")
        yield {"type": "final", "message": {"body": "Checked the existing change."}}

    home.source = source
    task = home.create_task({"request_id": "create", **recipe(project)})["task"]
    stopped = wait_run(home, task["id"], {"blocked"})
    worktree, base = seen[0]
    assert stopped["worktree"] is None and not worktree.exists()
    # Another worker landed the original change before the retry.
    git(project, "update-ref", "refs/heads/trunk", "test")
    home.edit_task(task["id"], {"request_id": "retry"}, "run")
    retried = wait_run(home, task["id"], {"succeeded", "blocked"})
    tip = git(project, "rev-parse", "trunk")
    assert tip != base
    assert seen == [(worktree, base), (worktree, base), (worktree, tip)]
    assert retried["state"] == "succeeded", retried


def test_an_unlanded_worktree_is_reused_and_an_unused_one_removed(tmp_path: Path):
    project = project_repository(tmp_path)
    run = {"id": "0123456789abcdef", "recipe": {"project_dir": str(project), "title": "Thing"}}
    planned = plan_landing_worktree(run, "dev")
    assert planned is not None and ensure_worktree(planned)
    checkout = Path(planned["checkout"])
    # Nothing done in it: not worth reusing, and it goes with its branch.
    assert not reusable_landing_worktree(planned, "dev")
    assert drop_unused_worktree(planned)
    assert not checkout.exists() and "thing" not in git(project, "branch")
    assert ensure_worktree(planned)
    (checkout / "work.txt").write_text("work\n")
    git(checkout, "add", "work.txt")
    git(checkout, "commit", "-qm", "work")
    # Work that hasn't landed is reused by the task's next run and is never removed.
    assert reusable_landing_worktree(planned, "dev")
    assert not reusable_landing_worktree(planned, "main")
    assert not drop_unused_worktree(planned) and checkout.is_dir()
    git(tmp_path / "dev-home", "merge", "-q", "--ff-only", "thing")
    assert not reusable_landing_worktree(planned, "dev")


def made_worktree(tmp_path: Path, title: str = "Thing") -> tuple[Path, dict[str, str]]:
    """A project and a fresh change worktree for it, made the way Raticode makes one."""
    project = project_repository(tmp_path)
    run = {"id": "0123456789abcdef", "recipe": {"project_dir": str(project), "title": title}}
    planned = plan_landing_worktree(run, "dev")
    assert planned is not None and ensure_worktree(planned) == "new"
    return project, planned


def test_release_keeps_the_worktree_and_its_changes_when_their_commit_fails(tmp_path: Path):
    project, planned = made_worktree(tmp_path)
    checkout = Path(planned["checkout"])
    (checkout / "unsaved.txt").write_text("the worker's change\n")
    # Another git process holds the worktree's index, so ``git add`` can't stage anything.
    lock = Path(git(checkout, "rev-parse", "--absolute-git-dir")) / "index.lock"
    lock.write_text("")

    text = release_worktree(planned, "Thing")

    assert "couldn't commit" in text and str(checkout) in text and planned["branch"] in text
    assert checkout.is_dir()
    assert (checkout / "unsaved.txt").read_text() == "the worker's change\n"
    assert (
        git(project, "rev-parse", "--verify", f"refs/heads/{planned['branch']}") == planned["base"]
    )
    assert str(checkout) in git(project, "worktree", "list", "--porcelain")
    lock.unlink()


@pytest.mark.parametrize("change", ["untracked", "edited", "moved"])
def test_a_changed_worktree_is_not_dropped(tmp_path: Path, change: str):
    project, planned = made_worktree(tmp_path)
    checkout = Path(planned["checkout"])
    if change == "untracked":
        (checkout / "new.txt").write_text("new\n")
    elif change == "edited":
        (checkout / "README.md").write_text("changed\n")
    else:
        (checkout / "work.txt").write_text("work\n")
        git(checkout, "add", "work.txt")
        git(checkout, "commit", "-qm", "work")

    assert drop_unused_worktree(planned) is False

    assert checkout.is_dir()
    assert git(project, "branch", "--list", planned["branch"])
    assert str(checkout) in git(project, "worktree", "list", "--porcelain")
    if change == "untracked":
        assert (checkout / "new.txt").read_text() == "new\n"
    elif change == "edited":
        assert (checkout / "README.md").read_text() == "changed\n"


@pytest.mark.parametrize("missing", ["repository", "branch", "base"])
def test_a_worktree_record_without_its_repository_branch_or_base_is_not_dropped(
    tmp_path: Path, missing: str
):
    project, planned = made_worktree(tmp_path)
    checkout = Path(planned["checkout"])

    assert drop_unused_worktree({**planned, missing: ""}) is False
    assert drop_unused_worktree({k: v for k, v in planned.items() if k != missing}) is False

    assert checkout.is_dir()
    assert git(project, "branch", "--list", planned["branch"])


def test_a_clean_unused_worktree_is_dropped_with_its_branch(tmp_path: Path):
    project, planned = made_worktree(tmp_path)
    checkout = Path(planned["checkout"])

    assert drop_unused_worktree(planned) is True

    assert not checkout.exists()
    assert not git(project, "branch", "--list", planned["branch"])
    assert str(checkout) not in git(project, "worktree", "list", "--porcelain")


def test_a_ticket_run_starts_in_raticodes_worktree_and_lands_only_after_the_review(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    project = project_repository(tmp_path)
    prepare(home, project, tmp_path)
    dev_before = git(project, "rev-parse", "dev")
    linked: list[str] = []

    def commit_feature(root: Path) -> list[str]:
        # What the approved setup left in the worktree before the worker's first turn.
        venv = root / ".venv"
        linked.append(f"{venv.is_symlink()} {(venv / 'marker').read_text().strip()}")
        (root / "feature.txt").write_text("feature\n")
        git(root, "add", "feature.txt")
        git(root, "commit", "-qm", "feat: feature")
        return [f'git -C {root} commit -m "feat: feature"']

    source, turns, reviews, dev_during = change_source(home, project, first=commit_feature)
    home.source = source
    task = home.create_task({"request_id": "change", **recipe(project)})["task"]
    run = wait_run(home, task["id"], {"succeeded", "blocked"}, timeout=30)
    assert run["state"] == "succeeded", run
    assert len(turns) == 1 and len(reviews) == 1
    worktree = run["worktree"]
    checkout = Path(worktree["checkout"])
    assert checkout == project / ".worktrees" / "check-the-feature"
    assert worktree["base"] == dev_before and worktree["lands"] == "dev"
    # The approved setup linked the main checkout's environment before the first turn.
    assert run["worktree_setup"]["status"] == "passed"
    assert linked == ["True installed"]
    # Nothing reached dev during the worker's turn or the review.
    assert dev_during == [dev_before, dev_before]
    first = turns[0]["agent_instructions"]
    assert "Raticode already made this task's git worktree" in first
    assert "isn't finished until its branch has landed" not in first
    assert "isn't on dev yet" in reviews[0]["agent_instructions"]
    # After the review, dev is the reviewed branch, fast-forwarded with no merge commit.
    assert git(project, "rev-parse", "dev") == run["landed"]["tip"]
    assert git(project, "show", "dev:feature.txt") == "feature"
    no_merges(project, dev_before)
    assert run["landed"]["onto"] == dev_before
    # Then the landed worktree and its branch went (test_rem_landed_worktrees.py).
    assert not checkout.exists()
    assert run["worktree_cleanups"][worktree["branch"]]["state"] == "removed"
    # The user's checkout stayed on its branch, untouched.
    assert git(project, "branch", "--show-current") == "test"
    assert git(project, "status", "--porcelain") == ""


def test_dev_that_moved_during_the_review_is_rebased_checked_again_and_landed(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    project = project_repository(tmp_path)
    prepare(home, project, tmp_path)
    dev_before = git(project, "rev-parse", "dev")
    checked: list[str] = []

    def check(self, run, traces, cancel, *, after_review=False):  # noqa: ANN001
        if not after_review:
            return None
        head = git(project, "rev-parse", run["worktree"]["branch"])
        checked.append(head)
        return {"passed": True, "head": head, "command": "make check", "decision_id": "D-9"}

    monkeypatch.setattr(RemHome, "_project_check", check)
    source, turns, _, _ = change_source(
        home, project, during_review=lambda n: on_dev(tmp_path, "other.txt", "other\n")
    )
    home.source = source
    task = home.create_task({"request_id": "moved", **recipe(project)})["task"]
    run = wait_run(home, task["id"], {"succeeded", "blocked"}, timeout=30)
    assert run["state"] == "succeeded", run
    assert len(turns) == 1
    tip = git(project, "rev-parse", "dev")
    # The check ran on the reviewed commit, then again on the commit moved onto dev.
    assert len(checked) == 2 and checked[-1] == tip != checked[0]
    assert git(project, "show", "dev:other.txt") == "other"
    assert git(project, "show", "dev:feature.txt") == "feature"
    no_merges(project, dev_before)


@pytest.mark.parametrize("severity", ["blocker", "should_fix"])
def test_a_finding_that_sends_the_work_back_keeps_it_off_dev_until_the_repair(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
    severity: str,
):
    """A reviewer can pass every criterion and still find a blocker. dev must not move
    until a review accepts the repaired work."""
    project = project_repository(tmp_path)
    prepare(home, project, tmp_path)
    dev_before = git(project, "rev-parse", "dev")

    def repair(root: Path, _turn: int) -> None:
        (root / "feature.txt").write_text("feature, without the token\n")
        git(root, "commit", "-qam", "fix: leave the token out")

    source, turns, reviews, dev_during = change_source(home, project, repair=repair)
    found = {
        "axis": "spec",
        "severity": severity,
        "file": "feature.txt",
        "explanation": "It writes the token to the file.",
    }

    async def reviewed(**kwargs: Any):
        async for event in source(**kwargs):
            if event["type"] == "final" and kwargs in reviews and len(reviews) == 1:
                body = json.loads(event["message"]["body"])
                event = {
                    "type": "final",
                    "message": {"body": json.dumps({**body, "findings": [found]})},
                }
            yield event

    home.source = reviewed
    task = home.create_task({"request_id": "finding", **recipe(project)})["task"]
    run = wait_run(home, task["id"], {"succeeded", "blocked"}, timeout=30)
    assert run["state"] == "succeeded", run
    assert len(turns) == 2 and len(reviews) == 2
    # dev stood still through the first review, the repair and the second review.
    assert dev_during == [dev_before] * 4
    assert "It writes the token to the file." in turns[1]["messages"][-1]["body"]
    # Both commits landed together once the second review accepted them.
    assert git(project, "show", "dev:feature.txt") == "feature, without the token"
    assert (run["landed"]["onto"], run["landed"]["commits"]) == (dev_before, 2)


def test_work_with_a_blocker_left_after_both_repairs_never_lands(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    project = project_repository(tmp_path)
    prepare(home, project, tmp_path)
    dev_before = git(project, "rev-parse", "dev")
    source, turns, reviews, dev_during = change_source(home, project)
    found = {
        "axis": "spec",
        "severity": "blocker",
        "file": "feature.txt",
        "explanation": "It writes the token to the file.",
        "origin": "earlier",
    }

    async def reviewed(**kwargs: Any):
        async for event in source(**kwargs):
            if event["type"] == "final" and kwargs in reviews:
                body = json.loads(event["message"]["body"])
                body["findings"] = [{**found, "explanation": f"Round {len(reviews)}: a token."}]
                event = {"type": "final", "message": {"body": json.dumps(body)}}
            yield event

    home.source = reviewed
    task = home.create_task({"request_id": "blocker", **recipe(project)})["task"]
    run = wait_run(home, task["id"], {"succeeded", "blocked"}, timeout=30)
    assert run["state"] == "blocked", run
    assert len(turns) == 3 and len(reviews) == 3
    assert "The review still has blocking findings." in run["summary_short"]
    assert set(dev_during) == {dev_before} and git(project, "rev-parse", "dev") == dev_before
    assert not run.get("landed")
    # The work is kept on its branch for a retry.
    assert git(Path(run["worktree"]["checkout"]), "show", "HEAD:feature.txt") == "feature"


def late_commit(home: RemHome, *, files: bool) -> str:  # noqa: F811
    """A commit on the change branch the review never saw, as another process makes."""
    root = Path(running_worktree(home)["checkout"])
    if files:
        (root / "late.txt").write_text("late\n")
        git(root, "add", "late.txt")
        git(root, "commit", "-qm", "feat: late")
    else:
        # Same files, newer commit: the review's file fingerprint can't see it.
        git(root, "commit", "-q", "--allow-empty", "-m", "chore: late")
    return git(root, "rev-parse", "HEAD")


@pytest.mark.parametrize("when", ["during the review", "after the review", "during the check"])
def test_a_commit_after_the_review_accepted_the_work_sends_it_back_to_review(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    when: str,
):
    project = project_repository(tmp_path)
    prepare(home, project, tmp_path)
    dev_before = git(project, "rev-parse", "dev")
    late: list[str] = []
    checked: list[str] = []

    def check(self, run, traces, cancel, *, after_review=False):  # noqa: ANN001
        if not after_review:
            return None
        head = git(project, "rev-parse", run["worktree"]["branch"])
        checked.append(head)
        if when == "during the check" and not late:
            late.append(late_commit(home, files=True))
        return {"passed": True, "head": head, "command": "make check", "decision_id": "D-9"}

    accept = RemHome._acceptance

    def acceptance(self, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003
        if when == "after the review" and not late:
            late.append(late_commit(home, files=True))
        return accept(self, *args, **kwargs)

    def during_review(review: int) -> None:
        if when == "during the review" and review == 1:
            late.append(late_commit(home, files=False))

    monkeypatch.setattr(RemHome, "_project_check", check)
    monkeypatch.setattr(RemHome, "_acceptance", acceptance)
    source, turns, reviews, _ = change_source(home, project, during_review=during_review)
    dev_at_review: list[str] = []
    review_source = source

    async def recording(**kwargs: Any):
        if "independent read-only reviewer" in kwargs["agent_instructions"]:
            dev_at_review.append(git(project, "rev-parse", "dev"))
        async for event in review_source(**kwargs):
            yield event

    home.source = recording
    task = home.create_task({"request_id": "late", **recipe(project)})["task"]
    run = wait_run(home, task["id"], {"succeeded", "blocked", "failed"}, timeout=30)
    assert run["state"] == "succeeded", run
    assert len(late) == 1
    # The reviewed tip didn't land: the work went back to a fresh review with the late
    # commit, dev unmoved, and no worker turn in between.
    assert len(turns) == 1 and len(reviews) == 2
    assert dev_at_review == [dev_before, dev_before]
    assert run["review_refresh_count"] == 1
    # The second review accepted the newer tip, and only it was checked and landed.
    assert run["reviewed_tip"] == late[0] == run["landed"]["tip"]
    assert git(project, "rev-parse", "dev") == late[0]
    assert checked[-1] == late[0]
    no_merges(project, dev_before)


CO_AUTHOR = "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"


def worker_commit_without_hooks(root: Path) -> list[str]:
    """A worker commit git's commit-msg hook never sees, as the 0.7.2 release commit was."""
    (root / "feature.txt").write_text("feature\n")
    git(root, "add", "feature.txt")
    tree = git(root, "write-tree")
    message = f"feat: feature\n\n - adds the feature\n\n{CO_AUTHOR}\n"
    commit = git(root, "commit-tree", tree, "-p", "HEAD", "-m", message)
    git(root, "update-ref", "HEAD", commit)
    return [f"git -C {root} commit-tree {tree} -p HEAD -m 'feat: feature'"]


@pytest.mark.parametrize("dev_moves", [False, True])
def test_landing_removes_co_author_lines_the_commit_hook_never_saw(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    dev_moves: bool,
):
    from gofer.core.provider_preferences import save_commit_message_preference

    save_commit_message_preference({"stripCoAuthors": True})
    project = project_repository(tmp_path)
    prepare(home, project, tmp_path)
    dev_before = git(project, "rev-parse", "dev")
    checked: list[str] = []

    def check(self, run, traces, cancel, *, after_review=False):  # noqa: ANN001
        if not after_review:
            return None
        head = git(project, "rev-parse", run["worktree"]["branch"])
        checked.append(head)
        return {"passed": True, "head": head, "command": "make check", "decision_id": "D-9"}

    monkeypatch.setattr(RemHome, "_project_check", check)
    source, turns, _, _ = change_source(
        home,
        project,
        first=worker_commit_without_hooks,
        during_review=(lambda n: on_dev(tmp_path, "other.txt", "other\n")) if dev_moves else None,
    )
    home.source = source
    task = home.create_task({"request_id": "co-author", **recipe(project)})["task"]
    run = wait_run(home, task["id"], {"succeeded", "blocked"}, timeout=30)
    assert run["state"] == "succeeded", run
    assert len(turns) == 1
    landed = git(project, "log", "--format=%B", f"{dev_before}..dev")
    assert "feat: feature" in landed and "adds the feature" in landed
    assert CO_AUTHOR not in landed
    assert git(project, "show", "dev:feature.txt") == "feature"
    no_merges(project, dev_before)
    if dev_moves:
        # Rebased onto the newer dev, so the check ran again on what landed.
        assert len(checked) == 2 and checked[-1] == git(project, "rev-parse", "dev")
    else:
        # Only the message changed: the check's result holds, and it doesn't run again.
        assert len(checked) == 1
        assert git(project, "rev-parse", f"{checked[0]}^{{tree}}") == git(
            project, "rev-parse", "dev^{tree}"
        )


def test_a_rebase_conflict_sends_the_worker_a_repair_turn_naming_the_files(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    project = project_repository(tmp_path)
    prepare(home, project, tmp_path)
    dev_before = git(project, "rev-parse", "dev")

    def conflict(review: int) -> None:
        if review == 1:
            on_dev(tmp_path, "feature.txt", "someone else's\n")

    def resolve(root: Path, turn: int) -> None:
        assert git(root, "status", "--porcelain") == "", "Raticode left the rebase going"
        git(root, "reset", "-q", "--hard", "dev")
        (root / "feature.txt").write_text("both\n")
        git(root, "commit", "-qam", "feat: feature on top")

    source, turns, reviews, _ = change_source(home, project, during_review=conflict, repair=resolve)
    home.source = source
    task = home.create_task({"request_id": "conflict", **recipe(project)})["task"]
    run = wait_run(home, task["id"], {"succeeded", "blocked"}, timeout=30)
    assert run["state"] == "succeeded", run
    assert len(turns) == 2 and len(reviews) == 2
    repair = turns[1]["messages"][-1]["body"]
    assert "couldn't land it" in repair and "conflicts in feature.txt" in repair
    assert "Don't fast-forward dev yourself" in repair
    assert git(project, "show", "dev:feature.txt") == "both"
    no_merges(project, dev_before)


def test_a_dev_that_keeps_moving_sends_the_worker_a_repair_turn(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    project = project_repository(tmp_path)
    prepare(home, project, tmp_path)
    moving = [True]
    landed_during_check: list[str] = []

    def check(self, run, traces, cancel, *, after_review=False):  # noqa: ANN001
        if not after_review:
            return None
        head = git(project, "rev-parse", run["worktree"]["branch"])
        if moving[0]:
            # Another change lands on dev while each check runs.
            name = f"other-{len(landed_during_check)}.txt"
            on_dev(tmp_path, name, "other\n")
            landed_during_check.append(name)
        return {"passed": True, "head": head, "command": "make check", "decision_id": "D-9"}

    # The repair hook that ends the move.
    def settle(root: Path, turn: int) -> None:
        moving[0] = False

    monkeypatch.setattr(RemHome, "_project_check", check)
    source, turns, _, _ = change_source(home, project, repair=settle)
    home.source = source
    task = home.create_task({"request_id": "busy", **recipe(project)})["task"]
    run = wait_run(home, task["id"], {"succeeded", "blocked"}, timeout=30)
    assert run["state"] == "succeeded", run
    assert len(turns) == 2
    repair = turns[1]["messages"][-1]["body"]
    assert "local dev moved 3 times while Raticode was landing" in repair
    assert git(project, "show", "dev:feature.txt") == "feature"
    for name in landed_during_check:
        assert git(project, "show", f"dev:{name}") == "other"


def test_work_committed_on_another_branch_goes_back_to_the_worker(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    """A worker that makes its own branch anyway never succeeds with nothing landed."""
    project = project_repository(tmp_path)
    prepare(home, project, tmp_path)

    def own_branch(root: Path) -> list[str]:
        folder = tmp_path / "wt" / "mine"
        git(project, "worktree", "add", "-q", "-b", "mine", str(folder), "dev")
        (folder / "feature.txt").write_text("feature\n")
        git(folder, "add", "feature.txt")
        git(folder, "commit", "-qm", "feat: feature")
        return [
            f"git -C {shlex.quote(str(project))} worktree add -b mine "
            f"{shlex.quote(str(folder))} dev",
            f"git -C {shlex.quote(str(folder))} commit",
        ]

    def cherry_pick(root: Path, turn: int) -> None:
        git(root, "cherry-pick", "mine")

    source, turns, _, _ = change_source(home, project, first=own_branch, repair=cherry_pick)
    home.source = source
    task = home.create_task({"request_id": "elsewhere", **recipe(project)})["task"]
    run = wait_run(home, task["id"], {"succeeded", "blocked"}, timeout=30)
    assert run["state"] == "succeeded", run
    assert len(turns) == 2
    repair = turns[1]["messages"][-1]["body"]
    assert "it is on mine, not on this task's branch check-the-feature" in repair
    assert git(project, "show", "dev:feature.txt") == "feature"


def test_an_opted_out_task_gets_no_change_worktree(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    project = project_repository(tmp_path)
    resources = prepare(home, project, tmp_path)
    run = {
        "id": "r1",
        "task_id": "t1",
        "recipe": recipe(project, prompt="Build a prototype. Do not merge it into dev."),
        "config": {"resources": resources},
    }
    assert home._landing_worktree(run) is None
    run["recipe"] = recipe(project)
    planned = home._landing_worktree(run)
    assert planned is not None and planned["lands"] == "dev"
    run["recipe"] = recipe(project, type="research")
    assert home._landing_worktree(run) is None


def test_worker_instructions_leave_worktree_and_landing_steps_to_raticode(tmp_path: Path):
    run = {
        "worktree": {
            "checkout": str(tmp_path / ".worktrees" / "x"),
            "root": str(tmp_path / ".worktrees" / "x"),
            "branch": "x",
            "base": "a" * 40,
            "lands": "dev",
        },
        "worktree_setup": {"status": "passed", "summary": "Project setup finished in 0.1s."},
    }
    recipe_ = {"project_dir": str(tmp_path)}
    root = Path(run["worktree"]["root"])
    worker = run_prompts.worktree_text(run, root, recipe_, skill="worktree-dev-flow")
    review = run_prompts.worktree_text(run, root, recipe_, skill="worktree-dev-flow", role="verify")
    for text in (worker, review):
        for step in ("worktree add", "rebase", "merge --ff-only"):
            assert step not in text, (step, text)
    assert "Raticode already made this task's git worktree" in worker
    assert "fast-forwards dev" in worker and "setup already ran" in worker
    assert "isn't on dev yet" in review


@pytest.mark.parametrize("committed", ["some", "none"])
def test_new_files_the_worker_never_added_go_back_instead_of_landing_without_them(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
    committed: str,
):
    """The reviewer reads the folder, so it passes work whose commit lacks a file. With
    nothing committed, Rem said the work had landed although dev never moved."""
    project = project_repository(tmp_path)
    prepare(home, project, tmp_path)
    dev_before = git(project, "rev-parse", "dev")

    def first(root: Path) -> list[str]:
        (root / "helper.txt").write_text("helper\n")
        # What a stopped sandboxed command leaves behind isn't the worker's.
        (root / ".bashrc").touch(mode=0o444)
        if committed == "some":
            (root / "feature.txt").write_text("feature\n")
            git(root, "add", "feature.txt")
            git(root, "commit", "-qm", "feat: feature")
        return ["pytest tests/test_feature.py"]

    def repair(root: Path, _turn: int) -> None:
        git(root, "add", "helper.txt")
        git(root, "commit", "-qm", "feat: helper")

    source, turns, reviews, dev_during = change_source(home, project, first=first, repair=repair)
    home.source = source
    task = home.create_task({"request_id": "new-files", **recipe(project)})["task"]
    run = wait_run(home, task["id"], {"succeeded", "blocked"}, timeout=30)
    assert run["state"] == "succeeded", run
    assert len(turns) == 2 and len(reviews) == 2
    assert dev_during == [dev_before] * 4
    sent_back = turns[1]["messages"][-1]["body"]
    assert "new files git doesn't track" in sent_back and "helper.txt" in sent_back
    assert ".bashrc" not in sent_back
    assert git(project, "show", "dev:helper.txt") == "helper"


@pytest.mark.parametrize(("action", "state"), [("cancel", "cancelled"), ("pause", "paused")])
def test_a_stop_while_another_task_lands_keeps_the_work_off_dev(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
    action: str,
    state: str,
):
    project = project_repository(tmp_path)
    prepare(home, project, tmp_path)
    dev_before = git(project, "rev-parse", "dev")
    source, _turns, _reviews, _ = change_source(home, project)
    home.source = source
    # Another task is landing in this repository, and its check runs under the lock.
    lock = ticket_patch.repository_lock(str(project))
    lock.acquire()
    try:
        task = home.create_task({"request_id": "stop", **recipe(project)})["task"]

        def landing() -> dict[str, Any] | None:
            home.tick()
            with home.store.read() as db:
                run: dict[str, Any] = json.loads(db.execute("SELECT body FROM runs").fetchone()[0])
            return run if run.get("phase_label") == "Landing the work on dev" else None

        deadline = time.monotonic() + 30
        while (run := landing()) is None:
            assert time.monotonic() < deadline
            time.sleep(0.01)
        home.store.mutate_run(run["id"], {"request_id": "stop-run"}, action)
    finally:
        lock.release()
    run = wait_run(home, task["id"], {"cancelled", "paused", "succeeded", "blocked"})
    assert run["state"] == state, run
    assert git(project, "rev-parse", "dev") == dev_before
    assert not run.get("landed")
