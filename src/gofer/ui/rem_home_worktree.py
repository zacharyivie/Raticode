"""Temporary git worktrees that let Rem change one project from several tasks at once."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Literal

from gofer.utils.process import run_repository_git
from gofer.utils.worker_commit import HeadMoved, WorkerCommitError, commit_worker_leftovers

GIT_TIMEOUT_SECONDS = 60


class WorktreeError(RuntimeError):
    pass


def _run(cwd: Path | str, *args: str) -> subprocess.CompletedProcess[str]:
    """Run git; raise WorktreeError only when it can't run at all."""
    try:
        return run_repository_git(cwd, *args, timeout=GIT_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise WorktreeError(str(exc)) from exc


def _git(cwd: Path | str, *args: str) -> str:
    result = _run(cwd, *args)
    if result.returncode:
        raise WorktreeError(result.stderr.strip() or result.stdout.strip() or "git failed")
    return result.stdout.strip()


def plan_worktree(
    data_dir: Path,
    run: dict[str, Any],
    *,
    folder: str = "rem-worktrees",
    branch_prefix: str = "rem",
) -> dict[str, str] | None:
    """Describe an isolated checkout for a run, or None when the project is not in git."""
    project = Path(run["recipe"]["project_dir"])
    try:
        top = Path(_git(project, "rev-parse", "--show-toplevel")).resolve()
        base = _git(project, "rev-parse", "--verify", "HEAD")
    except WorktreeError:
        return None
    try:
        # The branch the work came from: accepting the ticket lands it there.
        base_branch = _git(project, "symbolic-ref", "--short", "-q", "HEAD")
    except WorktreeError:
        base_branch = ""
    slug = re.sub(r"[^a-z0-9]+", "-", str(run["recipe"].get("title") or "task").lower())
    slug = slug.strip("-")[:40] or "task"
    checkout = data_dir / folder / str(run["id"])
    return {
        "checkout": str(checkout),
        "root": str(checkout / project.resolve().relative_to(top)),
        "repository": str(top),
        "branch": f"{branch_prefix}/{slug}-{str(run['id'])[:8]}",
        "base": base,
        **({"base_branch": base_branch} if base_branch else {}),
    }


def _slug(title: Any) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(title or "task").lower()).strip("-")
    return slug[:40].strip("-") or "task"


def _exists(repository: str, ref: str) -> bool:
    try:
        _git(repository, "rev-parse", "--verify", "-q", ref)
    except WorktreeError:
        return False
    return True


def _ignore_worktrees(repository: str, folder: str) -> None:
    """Keep the change worktrees folder out of the main checkout's git status."""
    probe = f"{folder}/probe"
    try:
        _git(repository, "check-ignore", "-q", probe)
        return
    except WorktreeError:
        pass
    try:
        common = Path(_git(repository, "rev-parse", "--path-format=absolute", "--git-common-dir"))
        exclude = common / "info" / "exclude"
        exclude.parent.mkdir(parents=True, exist_ok=True)
        with exclude.open("a", encoding="utf-8") as handle:
            handle.write(f"\n/{folder}/\n")
    except (OSError, WorktreeError):
        pass


def plan_landing_worktree(
    run: dict[str, Any],
    integration: str,
    *,
    folder: str = ".worktrees",
    taken: frozenset[str] = frozenset(),
) -> dict[str, str] | None:
    """A change worktree under ``<repository>/.worktrees/<slug>`` from local ``integration``.

    For a writer task under a project's worktree skill (decision D-5 in Raticode): its
    base is the tip of the local integration branch, never the main checkout's HEAD,
    which is the branch the user's app runs from. ``lands`` names the branch Raticode
    fast-forwards once the review accepts the work. ``taken`` are checkouts other runs
    planned and may not have made yet. None outside git or without the integration
    branch.
    """
    project = Path(run["recipe"]["project_dir"])
    try:
        top = Path(_git(project, "rev-parse", "--show-toplevel")).resolve()
        common = Path(_git(project, "rev-parse", "--path-format=absolute", "--git-common-dir"))
        base = _git(project, "rev-parse", "--verify", f"refs/heads/{integration}^{{commit}}")
    except WorktreeError:
        return None
    # The main checkout owns the shared git folder; a project opened from a worktree of
    # it still gets its change worktrees beside the others.
    repository = common.resolve().parent if common.name == ".git" else top
    slug = _slug(run["recipe"].get("title"))
    if (
        (repository / folder / slug).exists()
        or str(repository / folder / slug) in taken
        or _exists(str(repository), f"refs/heads/{slug}")
    ):
        slug = f"{slug[:31].strip('-')}-{str(run['id'])[:8]}"
    checkout = repository / folder / slug
    inside = project.resolve().relative_to(top)
    return {
        "checkout": str(checkout),
        "root": str(checkout / inside),
        "repository": str(repository),
        "branch": slug,
        "base": base,
        "base_branch": integration,
        "lands": integration,
    }


def reusable_landing_worktree(worktree: dict[str, Any] | None, integration: str) -> bool:
    """Whether an earlier run's change worktree still holds work that hasn't landed."""
    if not worktree or worktree.get("lands") != integration:
        return False
    checkout = Path(str(worktree.get("checkout") or ""))
    repository = str(worktree.get("repository") or "")
    branch = str(worktree.get("branch") or "")
    if not checkout.is_dir() or not repository or not branch:
        return False
    try:
        ahead = _git(repository, "rev-list", "--count", f"refs/heads/{integration}..{branch}")
    except WorktreeError:
        return False
    return ahead != "0"


def drop_unused_worktree(worktree: dict[str, Any]) -> bool:
    """Remove a change worktree and its branch when nothing was done in it.

    A worktree with a commit of its own, or any change, untracked files included,
    stays as it is. True when it was removed.
    """
    checkout = Path(str(worktree.get("checkout") or ""))
    repository = str(worktree.get("repository") or "")
    branch = str(worktree.get("branch") or "")
    base = str(worktree.get("base") or "")
    if not repository or not branch or not base:
        return False
    try:
        if _git(repository, "rev-parse", "--verify", f"refs/heads/{branch}^{{commit}}") != base:
            return False
        if checkout.is_dir():
            if _git(checkout, "status", "--porcelain"):
                return False
            # Not --force: git refuses when the folder has anything of value in it.
            _git(repository, "worktree", "remove", str(checkout))
        _git(repository, "branch", "-D", branch)
    except WorktreeError:
        return False
    return True


def ensure_worktree(worktree: dict[str, str]) -> Literal["new", "reused"] | None:
    """Create the checkout, reusing its branch when Rem restarts mid-run.

    Returns how it made a new checkout, which then needs the project's setup: ``"new"``
    for a branch made from ``base`` (or one still at ``base``), ``"reused"`` for a branch
    that already has commits of its own, such as a worker's earlier ones. Nobody has
    reviewed those, so setup commands must not run there. None when the checkout was
    already there.
    """
    checkout = Path(worktree["checkout"])
    if checkout.exists():
        return None
    checkout.parent.mkdir(parents=True, exist_ok=True)
    repository = worktree["repository"]
    if worktree.get("lands") and checkout.parent.is_relative_to(repository):
        _ignore_worktrees(repository, checkout.parent.relative_to(repository).as_posix())
    _git(repository, "worktree", "prune")
    try:
        tip = _git(
            repository, "rev-parse", "--verify", f"refs/heads/{worktree['branch']}^{{commit}}"
        )
    except WorktreeError:
        _git(
            repository,
            "worktree",
            "add",
            "-b",
            worktree["branch"],
            str(checkout),
            worktree["base"],
        )
        return "new"
    _git(repository, "worktree", "add", str(checkout), worktree["branch"])
    return "new" if tip == str(worktree.get("base") or "") else "reused"


def release_worktree(worktree: dict[str, str], title: str, *, label: str = "Rem") -> str:
    """Keep the run's changes on its branch, remove the checkout, and describe the result."""
    checkout = Path(worktree["checkout"])
    repository = worktree["repository"]
    branch = worktree["branch"]
    if checkout.exists():
        try:
            # Refuses when the worker pointed HEAD at another branch, such as dev.
            commit_worker_leftovers(
                checkout, branch, f"{label}: {title}"[:200], lambda *args: _run(checkout, *args)
            )
        except HeadMoved as exc:
            return (
                f"The temporary worktree at {checkout} is on {exc.head}, not its own "
                f"branch {branch}, so {label} didn't commit its remaining changes "
                "or remove it. Look at what changed before doing anything else."
            )
        except (WorktreeError, WorkerCommitError) as exc:
            # Never discard work that could not be committed.
            return (
                f"{label} couldn't commit the remaining changes ({exc}). They are still in "
                f"the temporary worktree at {checkout} on branch {branch}."
            )
        try:
            _git(repository, "worktree", "remove", "--force", str(checkout))
        except WorktreeError:
            shutil.rmtree(checkout, ignore_errors=True)
            try:
                _git(repository, "worktree", "prune")
            except WorktreeError:
                pass
    try:
        changed = _git(repository, "rev-list", "--count", f"{worktree['base']}..{branch}")
    except WorktreeError:
        return ""
    if changed == "0":
        try:
            _git(repository, "branch", "-D", branch)
        except WorktreeError:
            pass
        return ""
    return (
        f"Another task was changing this project at the same time, so this work ran in a "
        f"temporary worktree. Its changes are on branch {branch}. Review and land them from "
        "the task's ticket on the Kanban board, or merge the branch yourself."
    )
