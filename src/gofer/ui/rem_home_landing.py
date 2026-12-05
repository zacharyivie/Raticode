"""Check that a writer task's worktree branch reached the project's integration branch.

A project's worktree skill (such as ``worktree-dev-flow``) has each change made on its
own branch and then fast-forwarded into a local integration branch. Which branch that is
is a per-project decision (topic ``branch.integration`` in ``rem_decisions``): Raticode
has no built-in one. Workers sometimes stopped after committing, so a task could succeed
while its work never reached that branch. Rem records the repository's branch tips when a
run starts and, before accepting the run, looks for branches this run created or moved,
and named in its own commands or result, that the integration branch does not contain.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

from gofer.ui import ticket_patch
from gofer.utils.git_worktrees import branch_folders, main_checkout, parse_worktree_list
from gofer.utils.process import run_repository_git

GIT_TIMEOUT_SECONDS = 30
# Runs recorded before the landing branch became a per-project decision only landed on
# dev; this names that history and is never a default for a new run.
LEGACY_LANDING_BRANCH = "dev"
# Branches that are never a single change's feature branch, besides the project's own
# integration branch.
SHARED_BRANCHES = frozenset({"dev", "main", "master", "stage", "test", "release"})
# Branches a release is built or run from (decision D-4: work lands on dev, and agents
# never move test, stage or main). A task that names one for its work (``land_on``) is
# refused unless it is the project's own landing branch, which only the user sets.
RELEASE_BRANCHES = frozenset({"main", "master", "stage", "test"})

# Tasks that ask for the work to stay off the integration branch, such as a prototype for
# the user to try. The branch is named as written, or as "the integration branch".
_OPT_OUT_BRANCH = (
    r"\b(?:do not|don't|dont|never|without)\s+(?:\w+\s+){{0,3}}?"
    r"(?:merg\w*|land\w*|fast-forward\w*|integrat\w*)\b[^.\n]{{0,40}}"
    r"(?:\b{branch}\b|\bintegration branch\b)"
)
_OPT_OUT = re.compile(
    r"\b(?:do not|don't|dont|never|without)\s+(?:\w+\s+){0,3}?"
    r"(?:merg\w*|land\w*|fast-forward\w*|integrat\w*)\b[^.\n]{0,40}\bintegration branch\b"
    r"|\bleave\s+(?:it|them|the\s+(?:work|change|changes|branch))\s+on\s+(?:its|the|a)\s+"
    r"(?:own\s+)?branch\b",
    re.IGNORECASE,
)


def _git(cwd: Path | str, *args: str) -> str | None:
    try:
        result = run_repository_git(cwd, *args, timeout=GIT_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout if result.returncode == 0 else None


def landing_opted_out(prompt: str, branch: str | None = None) -> bool:
    """True when the task says its work must not be merged into the integration branch."""
    prompt = prompt or ""
    if _OPT_OUT.search(prompt):
        return True
    if not branch:
        return False
    return bool(re.search(_OPT_OUT_BRANCH.format(branch=re.escape(branch)), prompt, re.I))


def branch_tips(project: str | Path, branch: str | None = None) -> dict[str, str] | None:
    """Local branch tips of the project's repository.

    None when it isn't a repository, or when ``branch`` is given and doesn't exist.
    """
    if not project or not Path(project).is_dir():
        return None
    out = _git(project, "for-each-ref", "--format=%(refname:lstrip=2) %(objectname)", "refs/heads")
    if out is None:
        return None
    tips = dict(line.split(" ", 1) for line in out.splitlines() if " " in line)
    return tips if branch is None or branch in tips else None


def _worktrees(project: str | Path) -> tuple[str | None, dict[str, str]]:
    """The main checkout's path and each checked-out branch's worktree path."""
    records = parse_worktree_list(_git(project, "worktree", "list", "--porcelain", "-z"))
    return main_checkout(records), branch_folders(records)


# Git commands that create or change a branch. Reading one (log, diff, status) doesn't
# make it this run's branch.
_WRITES = re.compile(
    r"\bgit\b[^\n;&|]*?\b(?:worktree\s+add|commit|rebase|merge|cherry-pick|am|reset"
    r"|checkout\s+-[bB]|switch\s+-[cC]|branch)\b"
)


def _mentioned(name: str, text: str) -> bool:
    return bool(re.search(rf"(?<![\w./-]){re.escape(name)}(?![\w/-])", text))


def _written_by(branch: str, path: str | None, commands: list[str]) -> bool:
    """True when one of the run's git commands that writes names the branch or its folder."""
    for command in commands:
        if not _WRITES.search(command):
            continue
        if _mentioned(branch, command) or (path and path in command):
            return True
    return False


def written_branches(
    project: str | Path,
    before: dict[str, str],
    commands: list[str],
    known: list[str] | tuple[str, ...] = (),
    *,
    integration: str,
) -> list[str]:
    """Feature branches this run created or moved and wrote to, landed or not."""
    now = branch_tips(project, integration)
    if now is None:
        return []
    main, paths = _worktrees(project)
    found = []
    for branch, tip in sorted(now.items()):
        if branch in SHARED_BRANCHES or branch == integration or before.get(branch) == tip:
            continue
        path = paths.get(branch)
        if path and path == main:
            continue
        if branch in known or _written_by(branch, path, commands):
            found.append(branch)
    return found


def branch_worktrees(project: str | Path) -> dict[str, str]:
    """Each checked-out branch's worktree folder, the project's own checkout left out."""
    main, paths = _worktrees(project)
    return {branch: path for branch, path in paths.items() if path != main}


def unlanded_branches(
    project: str | Path,
    before: dict[str, str],
    commands: list[str],
    known: list[str] | tuple[str, ...] = (),
    *,
    integration: str,
) -> list[dict[str, Any]]:
    """Branches this run wrote to that the integration branch does not fully contain.

    ``before`` is :func:`branch_tips` from when the run started. ``commands`` are the
    run's own shell command inputs. A branch counts only when it was created or moved
    during the run and one of those commands wrote to it by name or folder, so branches
    of tasks working at the same time, which this run may have read, aren't its own.
    ``known`` are branches an earlier turn of the same run was already found to own;
    a repair turn that runs no git command doesn't make them someone else's.
    """
    now = branch_tips(project, integration)
    if now is None:
        return []
    main, paths = _worktrees(project)
    found: list[dict[str, Any]] = []
    for branch, tip in sorted(now.items()):
        if branch in SHARED_BRANCHES or branch == integration or before.get(branch) == tip:
            continue
        path = paths.get(branch)
        if path and path == main:
            # The project's own checkout is the user's, never a task's feature branch.
            continue
        if branch not in known and not _written_by(branch, path, commands):
            continue
        ahead = _git(project, "rev-list", "--count", f"{integration}..{tip}")
        commits = int(ahead.strip()) if ahead and ahead.strip().isdigit() else 0
        dirty = bool(
            path and (_git(path, "status", "--porcelain", "--untracked-files=no") or "").strip()
        )
        if commits or dirty:
            found.append(
                {"branch": branch, "worktree": path, "commits": commits, "uncommitted": dirty}
            )
    return found


def landing_feedback(branches: list[dict[str, Any]], integration: str) -> str:
    """Repair instructions for the worker, naming each branch and what is missing."""
    parts = []
    for item in branches:
        where = f" (worktree {item['worktree']})" if item.get("worktree") else ""
        problems = []
        if item["commits"]:
            problems.append(f"{item['commits']} commit(s) not on {integration}")
        if item["uncommitted"]:
            problems.append("uncommitted changes to tracked files")
        parts.append(f"{item['branch']}{where}: {', '.join(problems)}")
    return (
        f"The work hasn't landed on local {integration}: "
        + "; ".join(parts)
        + ". Finishing the task includes the worktree skill's land step, and this task "
        "already authorizes it: commit the change, rebase onto "
        f"{integration}, rerun the checks, then fast-forward {integration} "
        f"(`git -C <folder where {integration} is checked out> merge --ff-only "
        f"<branch>`, or `git fetch . <branch>:{integration}` when it isn't checked "
        "out). That folder may be the project's own checkout; fast-forwarding it there is "
        "allowed when it has no uncommitted changes. Don't push. If it can't land, for "
        "example because that folder has uncommitted changes or the rebase conflicts, say "
        "so plainly as the first line of your result."
    )


def tip_of(project: str | Path, branch: str) -> str:
    """The branch's commit in the project's repository, or "" when it can't be read."""
    out = _git(project, "rev-parse", "--verify", f"refs/heads/{branch}^{{commit}}")
    return (out or "").strip()


def contains(project: str | Path, branch: str, commit: str) -> bool:
    """Whether the project's local ``branch`` contains ``commit``."""
    tip = tip_of(project, branch)
    if not tip or not re.fullmatch(r"[0-9a-f]{7,64}", commit):
        return False
    return _git(project, "merge-base", "--is-ancestor", commit, tip) is not None


# Raticode lands the change worktrees it makes itself (``rem_home_worktree``'s
# plan_landing_worktree) after the review accepts the work: it moves the branch onto the
# newest local integration branch and fast-forwards that branch. The worker never runs
# those steps, and nothing reaches the integration branch before the review.

LAND_ATTEMPTS = 3
# Wait before trying again when the landing branch's checkout has uncommitted changes.
LAND_RETRY_SECONDS = 10
REBASE_TIMEOUT_SECONDS = 120
# Committer for the moved commits when git has no identity configured; authors stay.
FALLBACK_IDENTITY = ("user.name=Raticode", "user.email=support@raticode.dev")


def _result(
    cwd: Path | str,
    *args: str,
    timeout: float = GIT_TIMEOUT_SECONDS,
    config: tuple[str, ...] = (),
) -> subprocess.CompletedProcess[str]:
    try:
        return run_repository_git(cwd, *args, timeout=timeout, config=config)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(list(args), 1, "", str(exc))


def _ancestor(repository: str, older: str, newer: str) -> bool:
    return _result(repository, "merge-base", "--is-ancestor", older, newer).returncode == 0


def landed_commits(worktree: dict[str, Any], tip: str, onto: str) -> int | None:
    """How many commits landing ``tip`` on the integration branch at ``onto`` brought.

    A fast-forward brings ``onto..tip``. When the branch was already in the integration
    branch (a worker landed it), its own commits count from where it left that branch,
    which the branch's reflog tells even after a rebase onto newer work
    (``ticket_patch.fork_point``); the worktree's ``base`` only when the reflog can't.
    Merge commits are left out; None when git can't say.
    """
    repository = str(worktree["repository"])
    if not tip:
        return None
    since = onto if tip != onto and _ancestor(repository, onto, tip) else ""
    if not since:
        try:
            since = ticket_patch.fork_point(
                repository,
                tip,
                str(worktree.get("lands") or "") or None,
                str(worktree.get("base") or "") or None,
                str(worktree.get("branch") or "") or None,
            ) or ""
        except ticket_patch.PatchError:
            since = ""
    if not since:
        return None
    out = _git(repository, "rev-list", "--count", "--no-merges", f"{since}..{tip}")
    try:
        return int((out or "").strip())
    except ValueError:
        return None


def _tail(result: subprocess.CompletedProcess[str]) -> str:
    return ((result.stderr or "") + (result.stdout or "")).strip()[-600:]


def uncommitted(checkout: str | Path) -> bool:
    """Whether a checkout has uncommitted changes to tracked files."""
    return bool((_git(checkout, "status", "--porcelain", "--untracked-files=no") or "").strip())


def carried_by(repository: str | Path, branch: str, other: str) -> bool:
    """Whether every commit of ``other`` has an equivalent change on ``branch``."""
    out = _git(repository, "cherry", branch, other)
    return out is not None and not any(line.startswith("+") for line in out.splitlines())


def move_onto(worktree: dict[str, Any], integration: str) -> dict[str, Any]:
    """Put the change worktree's branch on the tip of local ``integration``.

    Returns ``outcome``: ``current`` (it already starts there), ``moved`` (rebased),
    ``landed`` (the integration branch already holds it), ``conflict`` with the
    conflicting ``files``, ``merges`` (a merge commit a rebase would drop), or
    ``error`` with git's ``detail``. ``tip`` and ``onto`` are the commits involved. A
    conflict or error leaves the branch where it was.
    """
    repository = str(worktree["repository"])
    checkout = str(worktree["checkout"])
    branch = str(worktree["branch"])
    onto = tip_of(repository, integration)
    tip = tip_of(repository, branch)
    if not onto or not tip:
        return {"outcome": "error", "detail": f"git couldn't read {branch} or {integration}"}
    found = {"tip": tip, "onto": onto}
    if _ancestor(repository, tip, onto):
        return {"outcome": "landed", **found}
    if _ancestor(repository, onto, tip):
        return {"outcome": "current", **found}
    if (_git(repository, "rev-list", "--merges", f"{onto}..{tip}") or "").strip():
        return {"outcome": "merges", **found}
    head = (_git(checkout, "symbolic-ref", "-q", "HEAD") or "").strip()
    if head != f"refs/heads/{branch}":
        # A worker can point its worktree's HEAD at another branch, such as main. The
        # rebase runs outside its sandbox, so it would rewrite that branch instead.
        shown = head.removeprefix("refs/heads/") or "a detached HEAD"
        return {
            "outcome": "error",
            "detail": f"the worktree is on {shown}, not its own branch {branch}",
            **found,
        }
    identity = () if _git(repository, "var", "GIT_COMMITTER_IDENT") else FALLBACK_IDENTITY
    rebased = _result(
        checkout,
        "rebase",
        "--no-autostash",
        onto,
        timeout=REBASE_TIMEOUT_SECONDS,
        config=("commit.gpgsign=false", *identity),
    )
    if rebased.returncode == 0:
        moved = tip_of(repository, branch)
        if moved and _ancestor(repository, onto, moved):
            return {"outcome": "moved", "tip": moved, "onto": onto, "was": tip}
        return {"outcome": "error", "detail": "the branch didn't end up on " + integration}
    files = (_git(checkout, "diff", "--name-only", "--diff-filter=U") or "").split()
    _result(checkout, "rebase", "--abort")
    if files:
        return {"outcome": "conflict", "files": files[:40], **found}
    return {"outcome": "error", "detail": _tail(rebased), **found}


def fast_forward(worktree: dict[str, Any], integration: str, tip: str, onto: str) -> dict[str, Any]:
    """Move local ``integration`` from ``onto`` to ``tip``, never with a merge commit.

    Where the branch is checked out, ``git merge --ff-only`` there, refused while that
    folder has uncommitted changes (``dirty`` with its ``folder``); elsewhere a
    compare-and-swap ``update-ref``. ``moved`` when the branch is no longer at ``onto``.
    """
    repository = str(worktree["repository"])
    if tip_of(repository, integration) != onto or not _ancestor(repository, onto, tip):
        return {"outcome": "moved"}
    _, paths = _worktrees(repository)
    folder = paths.get(integration)
    if folder:
        if uncommitted(folder):
            return {"outcome": "dirty", "folder": folder}
        done = _result(folder, "merge", "--ff-only", tip)
    else:
        done = _result(
            repository,
            "update-ref",
            "-m",
            f"Raticode: land {worktree['branch']}",
            f"refs/heads/{integration}",
            tip,
            onto,
        )
    now = tip_of(repository, integration)
    if now == tip:
        return {"outcome": "landed"}
    if now != onto:
        return {"outcome": "moved"}
    return {"outcome": "error", "detail": _tail(done)}


def conflict_feedback(worktree: dict[str, Any], integration: str, moved: dict[str, Any]) -> str:
    """Repair instructions when Raticode can't move the branch onto the integration branch."""
    branch, checkout = worktree["branch"], worktree["checkout"]
    if moved["outcome"] == "conflict":
        problem = (
            f"rebasing {branch} onto local {integration} ({str(moved.get('onto'))[:12]}) "
            "conflicts in " + ", ".join(moved.get("files") or [])
        )
        fix = f"run `git -C {checkout} rebase {integration}`, resolve the conflicts"
    elif moved["outcome"] == "merges":
        problem = (
            f"{integration} moved and {branch} holds a merge commit, which a rebase would drop"
        )
        fix = f"bring it up to date with `git -C {checkout} merge {integration}`"
    else:
        problem = f"git couldn't move {branch} onto local {integration}: {moved.get('detail')}"
        fix = f"run `git -C {checkout} rebase {integration}` and fix what stops it"
    return (
        f"The review accepted the work, but Raticode couldn't land it: {problem}. In the "
        f"worktree, {fix}, rerun the checks and commit. Don't fast-forward {integration} "
        "yourself: Raticode lands the branch after the next review. If it can't be fixed, "
        "say so plainly as the first line of your result."
    )


def elsewhere_feedback(branches: list[dict[str, Any]], worktree: dict[str, Any]) -> str:
    """Repair instructions when the work went to a branch other than the task's own."""
    names = ", ".join(item["branch"] for item in branches)
    return (
        f"The review accepted the work, but it is on {names}, not on this task's branch "
        f"{worktree['branch']} in the worktree Raticode made ({worktree['checkout']}), "
        "and only that branch lands. Put every commit of the change on "
        f"{worktree['branch']} (for example with git cherry-pick in that worktree), "
        "rerun the checks and stop. Don't fast-forward the landing branch yourself: "
        "Raticode lands the task's branch after the next review."
    )


def moving_feedback(worktree: dict[str, Any], integration: str, attempts: int) -> str:
    """Repair instructions when the integration branch kept moving during the landing."""
    return (
        f"The review accepted the work, but local {integration} moved {attempts} times "
        f"while Raticode was landing {worktree['branch']}, so it didn't land. Bring the "
        f"branch up to date with `git -C {worktree['checkout']} rebase {integration}`, "
        "rerun the checks and commit. Don't fast-forward it yourself: Raticode lands the "
        "branch after the next review."
    )


def checked_head_feedback(commit: str, integration: str, tip: str) -> str:
    """Repair instructions when the landing branch lacks the commit Raticode checked."""
    at = f" (at {tip[:12]})" if tip else ""
    return (
        f"Raticode's project check ran on commit {commit[:12]}, but local {integration}"
        f"{at} doesn't contain it, so the work that landed isn't the work that was "
        f"checked. Land the checked commit: rebase the work's branch onto {integration}, "
        f"rerun the checks, then fast-forward {integration} to that branch. Don't push. "
        "If it can't land, say so plainly as the first line of your result."
    )
