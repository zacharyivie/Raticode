"""One NUL-safe reader of ``git worktree list --porcelain -z`` for every backend lookup.

A folder name may hold a newline. Read line by line, a worktree at
``wt\\nbranch refs/heads/main`` looks like a second line saying ``main`` is checked out
there, so landing and patch code would act on the wrong folder.
"""

from __future__ import annotations

from pathlib import Path

from gofer.devices import source_control
from gofer.ui import (
    rem_decision_records,
    rem_home_landing,
    rem_landed_worktrees,
    rem_threads,
    ticket_patch,
)
from gofer.utils.git_worktrees import (
    Worktree,
    branch_folders,
    checkout_of,
    main_checkout,
    parse_worktree_list,
)
from tests.helpers.git import git

LISTED = (
    "worktree /repo\0HEAD 1111\0branch refs/heads/dev\0\0"
    "worktree /repo/.worktrees/loose\0HEAD 2222\0detached\0locked moved to a USB disk\0\0"
    "worktree /gone\0HEAD 3333\0branch refs/heads/old\0"
    "prunable gitdir file points to non-existent location\0\0"
    "worktree /odd\nbranch refs/heads/main\0HEAD 4444\0branch refs/heads/feature\0\0"
)


def test_parser_reads_every_field_and_keeps_a_newline_inside_the_path() -> None:
    assert parse_worktree_list(LISTED) == [
        Worktree(path="/repo", head="1111", branch="dev", ref="refs/heads/dev"),
        Worktree(path="/repo/.worktrees/loose", head="2222", detached=True, locked=True),
        Worktree(path="/gone", head="3333", branch="old", ref="refs/heads/old", prunable=True),
        Worktree(
            path="/odd\nbranch refs/heads/main",
            head="4444",
            branch="feature",
            ref="refs/heads/feature",
        ),
    ]


def test_parser_reads_a_bare_repository_and_empty_or_missing_output() -> None:
    assert parse_worktree_list("worktree /srv/project.git\0bare\0\0") == [
        Worktree(path="/srv/project.git", bare=True)
    ]
    assert parse_worktree_list("") == []
    assert parse_worktree_list(None) == []
    # Output with its final NULs trimmed, or records with no blank field between them.
    assert [r.path for r in parse_worktree_list("worktree /a\0HEAD 1\0worktree /b\0HEAD 2")] == [
        "/a",
        "/b",
    ]


def test_readers_never_take_a_newline_in_a_path_for_a_branch() -> None:
    records = parse_worktree_list(LISTED)
    assert main_checkout(records) == "/repo"
    assert main_checkout([]) is None
    assert checkout_of(records, "main") is None
    assert checkout_of(records, "feature") == "/odd\nbranch refs/heads/main"
    assert checkout_of(records, "dev") == "/repo"
    assert branch_folders(records) == {
        "dev": "/repo",
        "old": "/gone",
        "feature": "/odd\nbranch refs/heads/main",
    }


def test_a_ref_outside_refs_heads_is_not_a_branch() -> None:
    records = parse_worktree_list("worktree /w\0HEAD 1\0branch refs/remotes/origin/main\0\0")
    assert records[0].branch == "refs/remotes/origin/main"
    assert checkout_of(records, "refs/remotes/origin/main") is None
    assert checkout_of(records, "origin/main") is None
    assert branch_folders(records) == {}


def test_a_real_worktree_named_like_a_branch_line_fools_no_lookup(tmp_path: Path) -> None:
    """The main checkout is on dev and main isn't checked out anywhere; a worktree on
    ``feature`` sits in a folder whose name ends in a newline and ``branch
    refs/heads/main``."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "dev")
    (repo / "a.txt").write_text("a\n")
    git(repo, "add", "a.txt")
    git(repo, "commit", "-qm", "init")
    git(repo, "branch", "main")
    odd = tmp_path / "wt\nbranch refs/heads/main"
    git(repo, "worktree", "add", "-q", "-b", "feature", str(odd))
    project = str(repo)

    assert ticket_patch._checked_out(project, "main") is None
    assert Path(ticket_patch._checked_out(project, "feature") or "") == odd
    assert rem_decision_records._checkout_of(project, "main") is None
    assert Path(rem_decision_records._checkout_of(project, "feature") or "") == odd

    folders = rem_home_landing.branch_worktrees(project)
    assert "main" not in folders
    assert Path(folders["feature"]) == odd
    main, paths = rem_home_landing._worktrees(project)
    assert main == project and set(paths) == {"dev", "feature"}

    landed_main, checkouts = rem_landed_worktrees._checkouts(project)
    assert landed_main == repo
    assert checkouts == {"dev": repo, "feature": odd}

    assert rem_threads._git_worktrees(repo) == {repo.resolve(), odd.resolve()}

    shown, more = source_control._worktrees(project, project)
    assert more == 0
    assert [(tree["branch"], tree["current"]) for tree in shown] == [
        ("dev", True),
        ("feature", False),
    ]
