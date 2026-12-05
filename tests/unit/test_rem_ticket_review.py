"""A Rem ticket's review: which branches hold its work, its patch, Accept and change requests."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from gofer.ui import rem_ticket_review
from gofer.ui.rem_ticket_review import ReviewRefused
from tests.helpers.git import git

ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@x",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@x",
}


def commit(cwd: Path, files: dict[str, str], message: str) -> str:
    for name, text in files.items():
        (cwd / name).parent.mkdir(parents=True, exist_ok=True)
        (cwd / name).write_text(text)
    git(cwd, "add", "-A")
    git(cwd, "commit", "-qm", message)
    return git(cwd, "rev-parse", "HEAD")


@pytest.fixture()
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for key, value in ENV.items():
        monkeypatch.setenv(key, value)
    root = tmp_path / "project"
    root.mkdir()
    git(root, "init", "-q", "-b", "dev")
    git(root, "config", "commit.gpgsign", "false")
    commit(root, {"app.py": "one\ntwo\nthree\n"}, "base")
    return root


def worktree(repo: Path, tmp_path: Path, branch: str = "rem/fix") -> Path:
    checkout = tmp_path / branch.replace("/", "-")
    git(repo, "worktree", "add", "-q", "-b", branch, str(checkout), "dev")
    return checkout


def rem_run(
    repo: Path, checkout: Path, branch: str = "rem/fix", **worktree_fields: Any
) -> dict[str, Any]:
    """A run that worked in Rem's temporary worktree, as the run record stores it."""
    fields = {
        "branch": branch,
        "repository": str(repo),
        "base_branch": "dev",
        "base": git(repo, "rev-parse", "dev"),
        "checkout": str(checkout),
        **worktree_fields,
    }
    return {"recipe": {"project_dir": str(repo)}, "worktree": fields}


def test_land_refuses_changes_that_moved_since_review(repo: Path, tmp_path: Path) -> None:
    work = worktree(repo, tmp_path)
    commit(work, {"feature.txt": "first\n"}, "first pass")
    run = rem_run(repo, work)
    reviewed = rem_ticket_review.read_rem_patch(run)
    assert [f["path"] for f in reviewed["files"]] == ["feature.txt"]
    assert reviewed["branches"] == ["rem/fix"]

    commit(work, {"feature.txt": "second\n"}, "added after the user looked")
    before = git(repo, "rev-parse", "dev")
    moved = "The ticket's changes moved since you opened them"
    with pytest.raises(ReviewRefused, match=moved) as caught:
        rem_ticket_review.land_rem(run, {"patch_revision": reviewed["revision"]}, "Fix it")
    assert caught.value.code == "conflict"
    assert git(repo, "rev-parse", "dev") == before
    assert not (repo / "feature.txt").exists()


@pytest.mark.parametrize("payload", [{}, {"patch_revision": ""}, {"patch_revision": 7}])
def test_land_needs_the_revision_the_user_opened(
    repo: Path, tmp_path: Path, payload: dict[str, Any]
) -> None:
    work = worktree(repo, tmp_path)
    commit(work, {"feature.txt": "new\n"}, "feature")
    with pytest.raises(ReviewRefused, match="Open the ticket's changes before accepting them") as e:
        rem_ticket_review.land_rem(rem_run(repo, work), payload, "Fix it")
    assert e.value.code == "invalid"


def test_land_refuses_work_without_a_base_branch(repo: Path, tmp_path: Path) -> None:
    work = worktree(repo, tmp_path)
    tip = commit(work, {"feature.txt": "new\n"}, "feature")
    # An old run with no recorded base branch, and a base the project's branch doesn't hold.
    run = rem_run(repo, work, base_branch=None, base=tip)
    assert rem_ticket_review.run_sources(run)[0]["baseBranch"] is None
    with pytest.raises(ReviewRefused, match="doesn't know which branch") as caught:
        rem_ticket_review.land_rem(run, {"patch_revision": "anything"}, "Fix it")
    assert caught.value.code == "invalid"


def test_a_branch_must_be_one_of_the_tickets_own(repo: Path, tmp_path: Path) -> None:
    work = worktree(repo, tmp_path)
    run = rem_run(repo, work)
    not_ours = "That branch isn't this ticket's work"
    with pytest.raises(ReviewRefused, match=not_ours) as e:
        rem_ticket_review.land_rem(run, {"branch": "main", "patch_revision": "x"}, "t")
    assert e.value.code == "invalid"
    with pytest.raises(ReviewRefused, match=not_ours) as e:
        rem_ticket_review.read_rem_patch(run, "main")
    assert e.value.code == "invalid"
    for empty in (None, {}, {"recipe": {"project_dir": str(repo)}}):
        with pytest.raises(ReviewRefused, match="This ticket's work isn't on a branch") as e:
            rem_ticket_review.land_rem(empty, {"patch_revision": "x"}, "t")
        assert e.value.code == "invalid"
        # Reading a ticket with no work shows nothing rather than refusing.
        assert rem_ticket_review.read_rem_patch(empty) == {
            "branch": None,
            "files": [],
            "branches": [],
        }


def test_an_old_runs_base_branch_is_guessed_only_when_it_still_holds_the_base(
    repo: Path, tmp_path: Path
) -> None:
    work = worktree(repo, tmp_path)
    started = git(repo, "rev-parse", "dev")
    tip = commit(work, {"feature.txt": "new\n"}, "feature")
    commit(repo, {"later.txt": "x\n"}, "dev moved on")

    (source,) = rem_ticket_review.run_sources(rem_run(repo, work, base_branch="", base=started))
    assert source["baseBranch"] == "dev" and source["baseBranchGuessed"] is True
    assert source["base"] == started and source["checkout"] == str(work)

    # The project's branch doesn't contain the recorded base: no guess.
    (source,) = rem_ticket_review.run_sources(rem_run(repo, work, base_branch="", base=tip))
    assert source["baseBranch"] is None and source["baseBranchGuessed"] is False
    # Nor without a recorded base, nor with the project on no branch at all.
    (source,) = rem_ticket_review.run_sources(rem_run(repo, work, base_branch="", base=None))
    assert source["baseBranch"] is None and source["baseBranchGuessed"] is False
    git(repo, "switch", "-q", "--detach")
    (source,) = rem_ticket_review.run_sources(rem_run(repo, work, base_branch="", base=started))
    assert source["baseBranch"] is None and source["baseBranchGuessed"] is False
    # A recorded base branch is used as it is.
    (source,) = rem_ticket_review.run_sources(rem_run(repo, work, base_branch="main"))
    assert source["baseBranch"] == "main" and source["baseBranchGuessed"] is False


def test_a_released_worktree_and_skill_branches_are_sources(repo: Path, tmp_path: Path) -> None:
    worktree(repo, tmp_path, "feature/a")
    worktree(repo, tmp_path, "feature/b")
    dev_tip = git(repo, "rev-parse", "dev")
    run: dict[str, Any] = {
        "recipe": {"project_dir": str(repo)},
        "released_worktree": {"branch": "rem/old", "base_branch": "dev", "base": dev_tip},
        "work_branches": ["feature/a", "gone", "feature/b"],
        "branch_tips": {"dev": dev_tip},
    }
    sources = rem_ticket_review.run_sources(run)
    assert [s["branch"] for s in sources] == ["rem/old", "feature/a", "feature/b"]
    # A released worktree falls back to the project and has no checkout left.
    assert sources[0]["repository"] == str(repo) and sources[0]["checkout"] is None
    # Runs from before the landing branch was a decision landed in dev.
    assert all(s["baseBranch"] == "dev" and s["base"] == dev_tip for s in sources[1:])

    run["landing_branch"] = "main"
    assert {s["baseBranch"] for s in rem_ticket_review.run_sources(run)[1:]} == {"main"}
    assert [s["base"] for s in rem_ticket_review.run_sources(run)[1:]] == [None, None]
    run["landing_branch"] = None
    assert {s["baseBranch"] for s in rem_ticket_review.run_sources(run)[1:]} == {None}


def test_land_merges_what_the_user_reviewed(repo: Path, tmp_path: Path) -> None:
    work = worktree(repo, tmp_path)
    commit(work, {"feature.txt": "new\n"}, "feature")
    # Work the worker left uncommitted is committed before landing.
    (work / "leftover.txt").write_text("left over\n")
    run = rem_run(repo, work)
    reviewed = rem_ticket_review.read_rem_patch(run)
    assert reviewed["uncommitted"] == ["leftover.txt"]
    assert reviewed["merge"] == {"state": "fast_forward", "conflicts": []}

    result = rem_ticket_review.land_rem(
        run, {"patch_revision": reviewed["revision"], "branch": "rem/fix"}, "Fix it"
    )
    assert result["landed"] is True
    assert result["commit"] == git(repo, "rev-parse", "dev") == git(repo, "rev-parse", "rem/fix")
    assert result["branch"] == "rem/fix" and result["baseBranch"] == "dev"
    assert result["how"] == "fast_forward"
    assert git(repo, "log", "-1", "--format=%s", "dev") == "Rem: Fix it"
    assert (repo / "leftover.txt").read_text() == "left over\n"
    assert rem_ticket_review.landed_note(result).startswith("Landed rem/fix in dev (fast-forwarded")


def test_land_reports_conflicts_without_landing(repo: Path, tmp_path: Path) -> None:
    work = worktree(repo, tmp_path)
    commit(work, {"app.py": "one\nfeature\nthree\n"}, "feature edit")
    commit(repo, {"app.py": "one\nmain\nthree\n"}, "competing edit")
    before = git(repo, "rev-parse", "dev")
    run = rem_run(repo, work)
    reviewed = rem_ticket_review.read_rem_patch(run)
    assert reviewed["merge"]["state"] == "conflict"

    result = rem_ticket_review.land_rem(run, {"patch_revision": reviewed["revision"]}, "Fix it")
    assert result["landed"] is False and result["conflict"] is True
    assert result["conflicts"] == ["app.py"] and result["baseBranch"] == "dev"
    assert git(repo, "rev-parse", "dev") == before


def test_land_refuses_when_the_base_folder_has_uncommitted_changes(
    repo: Path, tmp_path: Path
) -> None:
    work = worktree(repo, tmp_path)
    commit(work, {"feature.txt": "new\n"}, "feature")
    run = rem_run(repo, work)
    reviewed = rem_ticket_review.read_rem_patch(run)
    (repo / "app.py").write_text("someone's edit\n")
    before = git(repo, "rev-parse", "dev")
    with pytest.raises(ReviewRefused, match="uncommitted changes") as caught:
        rem_ticket_review.land_rem(run, {"patch_revision": reviewed["revision"]}, "Fix it")
    assert caught.value.code == "conflict"
    assert git(repo, "rev-parse", "dev") == before


def test_a_missing_branch_makes_the_patch_unavailable(repo: Path, tmp_path: Path) -> None:
    run = rem_run(repo, tmp_path / "gone", branch="rem/deleted")
    with pytest.raises(ReviewRefused, match="no longer exists") as caught:
        rem_ticket_review.read_rem_patch(run)
    assert caught.value.code == "unavailable"


@pytest.mark.parametrize("rebase", ["dev", ["rem/fix"], 1, True])
def test_a_rebase_request_must_name_its_branches(rebase: Any) -> None:
    with pytest.raises(ReviewRefused, match="Say which branch to rebase") as caught:
        rem_ticket_review.change_request({"rebase": rebase})
    assert caught.value.code == "invalid"


def test_change_requests_become_the_workers_message() -> None:
    rebase = {"branch": "rem/fix", "base_branch": "dev", "conflicts": ["a.py", "b.py"]}
    message = rem_ticket_review.change_request({"rebase": rebase})
    assert "Rebase rem/fix onto the current dev" in message and "a.py, b.py" in message
    with_note = rem_ticket_review.change_request({"rebase": rebase, "note": "  Keep tests.  "})
    assert with_note == f"{message}\n\nKeep tests."

    comments = [{"path": "src/app.py", "line": 2, "side": "modified", "body": "Handle None"}]
    note = rem_ticket_review.change_request({"note": "Close.", "comments": comments})
    assert note == "Close.\nLine comments on the patch:\n- src/app.py:2: Handle None"
    with pytest.raises(ReviewRefused, match="Write a note") as caught:
        rem_ticket_review.change_request({"note": " "})
    assert caught.value.code == "invalid"
