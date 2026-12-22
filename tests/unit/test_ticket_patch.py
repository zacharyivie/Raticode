"""A ticket branch's full patch, the clean-merge check, and landing it in its base."""

from __future__ import annotations

import os
import re
import threading
from pathlib import Path

import pytest

from gofer.ui import ticket_patch
from gofer.ui.rem_home_worktree import plan_worktree
from tests.helpers.git import git

ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@x",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@x",
}


def comments(count: int) -> list[dict[str, object]]:
    return [{"path": "a", "line": n, "body": "x"} for n in range(1, count + 1)]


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
    commit(root, {"app.py": "one\ntwo\nthree\n", "keep.txt": "same\n"}, "base")
    return root


def feature(repo: Path, tmp_path: Path, name: str = "feature") -> Path:
    checkout = tmp_path / name
    git(repo, "worktree", "add", "-q", "-b", name, str(checkout), "dev")
    return checkout


def test_patch_shows_each_changed_file_before_and_after(repo: Path, tmp_path: Path) -> None:
    work = feature(repo, tmp_path)
    commit(work, {"app.py": "one\nTWO\nthree\n", "new/doc.md": "hello\n"}, "change")
    git(work, "mv", "keep.txt", "kept.txt")
    git(work, "commit", "-qm", "rename")
    # Uncommitted work in the worker's checkout is part of what the user reviews.
    (work / "app.py").write_text("one\nTWO\nthree\nfour\n")
    (work / "scratch.txt").write_text("left over\n")

    patch = ticket_patch.read_patch(str(repo), "feature", base_branch="dev", checkout=str(work))
    files = {f["path"]: f for f in patch["files"]}
    assert files["app.py"]["original"] == "one\ntwo\nthree\n"
    assert files["app.py"]["modified"] == "one\nTWO\nthree\nfour\n"
    assert files["app.py"]["uncommitted"] is True
    assert files["new/doc.md"]["status"] == "A" and files["new/doc.md"]["original"] == ""
    assert files["kept.txt"]["status"] == "R" and files["kept.txt"]["oldPath"] == "keep.txt"
    assert files["scratch.txt"]["modified"] == "left over\n"
    assert patch["uncommitted"] == ["app.py", "scratch.txt"]
    assert patch["base"] == git(repo, "rev-parse", "dev")

    # Without the checkout, only what's committed shows; the revision names what was seen.
    committed = ticket_patch.read_patch(str(repo), "feature", base_branch="dev")
    assert {f["path"]: f["modified"] for f in committed["files"]}["app.py"] == "one\nTWO\nthree\n"
    assert committed["revision"] != patch["revision"]


def test_a_link_out_of_the_checkout_is_shown_as_a_link(repo: Path, tmp_path: Path) -> None:
    work = feature(repo, tmp_path)
    secret = tmp_path / "secret.txt"
    secret.write_text("private\n")
    (work / "peek").symlink_to(secret)
    patch = ticket_patch.read_patch(str(repo), "feature", base_branch="dev", checkout=str(work))
    shown = {f["path"]: f["modified"] for f in patch["files"]}
    assert shown["peek"] == str(secret)


def test_a_leftover_under_a_link_to_an_outside_folder_never_shows_its_text(
    repo: Path, tmp_path: Path
) -> None:
    work = feature(repo, tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("private outside text\n")
    (work / "outlink").symlink_to(outside, target_is_directory=True)
    (work / "scratch.txt").write_text("left over\n")

    # The path goes through the link, so its parent resolves outside the checkout.
    assert ticket_patch._read_worktree_file(work, "outlink/secret.txt", 1024) == b""
    patch = ticket_patch.read_patch(str(repo), "feature", base_branch="dev", checkout=str(work))
    shown = {f["path"]: f["modified"] for f in patch["files"]}
    assert shown["outlink"] == str(outside)  # The link itself, not what it points at.
    assert all("private outside text" not in (text or "") for text in shown.values())


def test_a_fifo_leftover_reads_as_empty_without_waiting(repo: Path, tmp_path: Path) -> None:
    work = feature(repo, tmp_path)
    os.mkfifo(work / "pipe")
    (work / "scratch.txt").write_text("left over\n")
    found: dict[str, object] = {}

    def read() -> None:
        found["direct"] = ticket_patch._read_worktree_file(work, "pipe", 1024)
        found["patch"] = ticket_patch.read_patch(
            str(repo), "feature", base_branch="dev", checkout=str(work)
        )

    # Opening a FIFO for reading blocks until a writer comes, so a hang shows as a timeout.
    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    reader.join(timeout=30)
    if reader.is_alive():
        with open(work / "pipe", "wb"):  # Release the stuck reader before failing.
            pass
        pytest.fail("Reading a FIFO leftover waited for a writer")
    assert found["direct"] == b""
    patch = found["patch"]
    assert isinstance(patch, dict)
    shown = {f["path"]: f["modified"] for f in patch["files"]}
    assert shown.get("pipe", "") == "" and shown["scratch.txt"] == "left over\n"


def test_a_leftover_over_the_limit_is_refused(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work = feature(repo, tmp_path)
    (work / "big.bin").write_bytes(b"x" * 64)
    too_large = "^" + re.escape("This patch is too large to show here.") + "$"
    with pytest.raises(ticket_patch.PatchError, match=too_large):
        ticket_patch._read_worktree_file(work, "big.bin", 63)
    assert ticket_patch._read_worktree_file(work, "big.bin", 64) == b"x" * 64

    monkeypatch.setattr(ticket_patch, "MAX_PATCH_BYTES", 32)
    with pytest.raises(ticket_patch.PatchError, match=too_large):
        ticket_patch.read_patch(str(repo), "feature", base_branch="dev", checkout=str(work))


def test_land_refuses_a_missing_base_or_branch(repo: Path, tmp_path: Path) -> None:
    git(repo, "branch", "loose", "dev")
    tip = git(repo, "rev-parse", "loose")
    no_base = "^" + re.escape("This ticket's branch has no base branch to land in.") + "$"
    for base in ("loose", "", "-f", "--force"):
        with pytest.raises(ticket_patch.PatchError, match=no_base):
            ticket_patch.land(str(repo), "loose", base, expected_tip=tip, message="m")

    git(repo, "branch", "-D", "loose")
    with pytest.raises(
        ticket_patch.PatchError, match="^" + re.escape("Branch loose no longer exists.") + "$"
    ):
        ticket_patch.land(str(repo), "loose", "dev", expected_tip=tip, message="m")
    assert git(repo, "rev-parse", "dev") == tip
    assert not git(repo, "status", "--porcelain")


def test_merge_state_refuses_a_deleted_base_branch(repo: Path, tmp_path: Path) -> None:
    work = feature(repo, tmp_path)
    tip = commit(work, {"feature.txt": "new\n"}, "feature")
    git(repo, "branch", "release", "dev")
    git(repo, "branch", "-D", "release")
    gone = "^" + re.escape("The base branch release no longer exists.") + "$"
    with pytest.raises(ticket_patch.PatchError, match=gone):
        ticket_patch.merge_state(str(repo), "release", tip)
    with pytest.raises(ticket_patch.PatchError, match=gone):
        ticket_patch.land(str(repo), "feature", "release", expected_tip=tip, message="m")


def test_merge_state_names_conflicts_without_touching_anything(repo: Path, tmp_path: Path) -> None:
    work = feature(repo, tmp_path)
    tip = commit(work, {"app.py": "one\nfeature\nthree\n"}, "feature edit")
    assert ticket_patch.merge_state(str(repo), "dev", tip)["state"] == "fast_forward"
    commit(repo, {"other.txt": "x\n"}, "unrelated")
    assert ticket_patch.merge_state(str(repo), "dev", tip)["state"] == "clean"
    commit(repo, {"app.py": "one\nmain\nthree\n"}, "competing edit")
    before = git(repo, "rev-parse", "dev")
    state = ticket_patch.merge_state(str(repo), "dev", tip)
    assert state == {"state": "conflict", "baseTip": before, "conflicts": ["app.py"]}
    with pytest.raises(ticket_patch.LandConflict) as caught:
        ticket_patch.land(str(repo), "feature", "dev", expected_tip=tip, message="m")
    assert caught.value.files == ["app.py"]
    assert git(repo, "rev-parse", "dev") == before
    assert (repo / "app.py").read_text() == "one\nmain\nthree\n"
    assert not git(repo, "status", "--porcelain")


def test_land_merges_into_the_checked_out_base_and_its_files(repo: Path, tmp_path: Path) -> None:
    work = feature(repo, tmp_path)
    tip = commit(work, {"feature.txt": "new\n"}, "feature")
    base = commit(repo, {"other.txt": "x\n"}, "unrelated")
    with pytest.raises(ticket_patch.PatchError, match="changed since"):
        ticket_patch.land(str(repo), "feature", "dev", expected_tip=base, message="m")

    (repo / "app.py").write_text("dirty\n")
    with pytest.raises(ticket_patch.PatchError, match="uncommitted changes"):
        ticket_patch.land(str(repo), "feature", "dev", expected_tip=tip, message="m")
    git(repo, "checkout", "--", "app.py")

    result = ticket_patch.land(str(repo), "feature", "dev", expected_tip=tip, message="Merge it")
    assert result["state"] == "clean"
    head = git(repo, "rev-parse", "dev")
    assert head == result["commit"]
    assert git(repo, "log", "-1", "--format=%P", "dev").split() == [base, tip]
    assert (repo / "feature.txt").read_text() == "new\n"
    assert not git(repo, "status", "--porcelain")
    # Landing again finds it's already there.
    again = ticket_patch.land(str(repo), "feature", "dev", expected_tip=tip, message="m")
    assert again["state"] == "landed" and git(repo, "rev-parse", "dev") == head


def test_land_fast_forwards_a_base_that_isnt_checked_out(repo: Path, tmp_path: Path) -> None:
    git(repo, "switch", "-q", "-c", "elsewhere")
    work = feature(repo, tmp_path)
    tip = commit(work, {"feature.txt": "new\n"}, "feature")
    result = ticket_patch.land(str(repo), "feature", "dev", expected_tip=tip, message="m")
    assert result == {"state": "fast_forward", "commit": tip, "baseBranch": "dev"}
    assert git(repo, "rev-parse", "dev") == tip
    assert git(repo, "branch", "--show-current") == "elsewhere"


def test_a_landed_branch_still_shows_only_its_own_changes(repo: Path, tmp_path: Path) -> None:
    work = feature(repo, tmp_path)
    tip = commit(work, {"feature.txt": "new\n"}, "feature")
    git(repo, "merge", "-q", "--ff-only", "feature")
    commit(repo, {"later.txt": "after\n"}, "someone else, later")
    patch = ticket_patch.read_patch(str(repo), "feature", base_branch="dev")
    assert [f["path"] for f in patch["files"]] == ["feature.txt"]
    assert patch["tip"] == tip
    assert ticket_patch.merge_state(str(repo), "dev", tip)["state"] == "landed"


def test_planned_worktrees_remember_the_branch_they_came_from(repo: Path, tmp_path: Path) -> None:
    run = {"id": "abc12345", "recipe": {"project_dir": str(repo), "title": "Fix it"}}
    planned = plan_worktree(tmp_path / "data", run)
    assert planned is not None and planned["base_branch"] == "dev"
    git(repo, "switch", "-q", "--detach")
    detached = plan_worktree(tmp_path / "data", run)
    assert detached is not None and "base_branch" not in detached


def test_change_requests_read_as_one_message() -> None:
    text = ticket_patch.review_message(
        "Close, a few things.",
        [
            {"path": "src/app.py", "line": 12, "side": "modified", "body": "Handle None here"},
            {"path": "old.py", "line": 3, "side": "original", "body": "Why was this removed?"},
        ],
    )
    assert text == (
        "Close, a few things.\nLine comments on the patch:\n"
        "- src/app.py:12: Handle None here\n"
        "- old.py:3 (before the change): Why was this removed?"
    )
    for bad in (
        [{"path": "a", "line": 0, "body": "x"}],
        [{"path": "a", "line": 1, "body": " "}],
        [{"path": "a", "line": True, "body": "x"}],
        [{"path": "a", "line": 1, "side": "middle", "body": "x"}],
    ):
        with pytest.raises(ValueError):
            ticket_patch.review_message("", bad)
    with pytest.raises(ValueError, match="Write a note"):
        ticket_patch.review_message(" ", [])
    rebase = ticket_patch.rebase_message("rem/fix", "dev", ["a.py", "b.py"])
    assert "Rebase rem/fix onto the current dev" in rebase and "a.py, b.py" in rebase


@pytest.mark.parametrize(
    ("bad", "sentence"),
    [
        ({"path": "a", "line": 1, "body": "x"}, "Line comments must be a list"),
        ("a:1 x", "Line comments must be a list"),
        (["a:1 x"], "Each line comment needs path, line and body"),
        ([{"path": "a", "line": 0, "body": "x"}], "Each line comment needs a line number"),
        ([{"path": "a", "line": True, "body": "x"}], "Each line comment needs a line number"),
        ([{"path": "", "line": 1, "body": "x"}], "Each line comment needs a file path"),
        (
            comments(ticket_patch.MAX_COMMENTS + 1),
            f"Send at most {ticket_patch.MAX_COMMENTS} line comments at once",
        ),
    ],
    ids=["dict", "string", "not-a-dict", "line-0", "line-true", "empty-path", "too-many"],
)
def test_review_message_refuses_each_bad_line_comment_with_its_own_sentence(
    bad: object, sentence: str
) -> None:
    with pytest.raises(ValueError, match="^" + re.escape(sentence) + "$"):
        ticket_patch.review_message("Close.", bad)


def test_review_message_takes_exactly_the_most_line_comments() -> None:
    text = ticket_patch.review_message("", comments(ticket_patch.MAX_COMMENTS))
    assert text.count("\n- a:") == ticket_patch.MAX_COMMENTS
