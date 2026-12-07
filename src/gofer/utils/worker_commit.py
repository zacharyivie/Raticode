"""The one place Raticode commits what a worker left uncommitted in its worktree.

A worker's sandbox leaves its worktree's HEAD file writable, so the worker can point HEAD
at another branch such as ``main`` or ``dev``. Raticode's own commit runs outside that
sandbox, so following HEAD would put the worker's files on that branch with nobody
reviewing them. This commit refuses unless HEAD still names the worker's own branch.

Callers pass their own git runner, which must already run git through
``gofer.utils.process.run_repository_git`` (no hooks or repository-named programs).
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from gofer.core.commit_attribution import clean_commit_message

RunGit = Callable[..., subprocess.CompletedProcess[Any]]


class WorkerCommitError(RuntimeError):
    """Git couldn't read the worktree or make the commit."""


class HeadMoved(WorkerCommitError):
    """The worktree's HEAD no longer names the worker's own branch."""

    def __init__(self, worktree: Path | str, head: str, branch: str) -> None:
        self.worktree = str(worktree)
        self.branch = branch
        # The branch HEAD names now, or "no branch" when it is detached or unreadable.
        self.head = head.removeprefix("refs/heads/") if head else "no branch"
        super().__init__(f"the worktree is on {self.head}, not its own branch {branch}")


def _text(value: str | bytes | None) -> str:
    if isinstance(value, bytes):
        return value.decode(errors="replace")
    return value or ""


def _checked(result: subprocess.CompletedProcess[Any], what: str) -> None:
    if result.returncode:
        found = _text(result.stderr).strip() or _text(result.stdout).strip()
        raise WorkerCommitError(found or f"git {what} failed")


def commit_worker_leftovers(
    worktree: Path | str,
    branch: str,
    message: str,
    run_git: RunGit,
    *,
    config: Iterable[str] = (),
) -> bool:
    """Commit everything uncommitted in ``worktree`` on ``branch``. True when it committed.

    ``run_git(*args)`` runs git in ``worktree`` and returns the finished process without
    raising on a non-zero exit. ``config`` adds ``key=value`` settings to the commit, such
    as a fallback identity. Raises HeadMoved, and commits nothing, unless HEAD is
    ``refs/heads/<branch>``; raises WorkerCommitError when git fails.
    """
    # Named outright, so a repository's status.showUntrackedFiles=no can't hide new files.
    status = run_git("status", "--porcelain", "--untracked-files=all")
    _checked(status, "status")
    if not _text(status.stdout).strip():
        return False
    found = run_git("symbolic-ref", "-q", "HEAD")
    head = _text(found.stdout).strip() if found.returncode == 0 else ""
    if head != f"refs/heads/{branch}":
        raise HeadMoved(worktree, head, branch)
    _checked(run_git("add", "-A"), "add")
    # ``git commit`` with nothing to commit prints a status report, and that status walks
    # into every repository nested in the worktree and runs the programs their own config
    # names (filters, fsmonitor), outside any sandbox. A worker can arrange it: stage an
    # edit, then put the file back, so status shows a change that ``add -A`` undoes. The
    # index against HEAD reads no working tree and enters no nested repository. With no
    # HEAD commit yet, ``add -A`` has staged whatever status listed.
    if run_git("rev-parse", "-q", "--verify", "HEAD^{commit}").returncode == 0:
        staged = run_git("diff-index", "--cached", "--quiet", "HEAD", "--")
        if staged.returncode == 0:
            return False
        if staged.returncode != 1:
            _checked(staged, "diff-index")
    settings = [part for item in config for part in ("-c", item)]
    committed = run_git(
        *settings,
        "-c",
        "commit.gpgsign=false",
        "commit",
        "--no-verify",
        "-q",
        "-m",
        clean_commit_message(message),
    )
    _checked(committed, "commit")
    return True
