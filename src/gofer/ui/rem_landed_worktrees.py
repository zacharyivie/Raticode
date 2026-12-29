"""Remove a task's worktree and branch once its work has landed.

After Raticode lands a Rem task's change worktree on the project's landing branch, or
the user's Accept lands a ticket's branch, the worktree folder and its branch have
nothing left in them. This is plain app code with no model call: it removes them only
when git shows that every commit of the branch is on the landing branch, the worktree has
no uncommitted or untracked files, and no other run, sandboxed turn or program is using
the folder. Otherwise both stay, and the run records why (``worktree_cleanups``, one
entry per branch). It never forces anything, never pushes and never raises, so a landing
that worked stays landed whatever happens here. Running it again is harmless.

Ignored files such as builds and a linked ``node_modules`` or ``.venv`` go with the
folder, as with ``git worktree remove``; a link's target is left alone.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from gofer.ui import ticket_patch
from gofer.ui.claude_sandbox import STUB_FOLDERS, is_mount_stub, sandboxed_turn_in
from gofer.ui.rem_home_landing import SHARED_BRANCHES
from gofer.ui.rem_home_models import ACTIVE, now
from gofer.ui.rem_home_store import PAUSED, RemHomeStore
from gofer.utils.git_worktrees import branch_folders, main_checkout, parse_worktree_list
from gofer.utils.logging import get_logger
from gofer.utils.process import run_repository_git

log = get_logger(__name__)

GIT_TIMEOUT_SECONDS = 60
# Runs whose own folders may be in use: going, paused, or not known to have stopped.
HOLDING = frozenset(ACTIVE | {PAUSED, "outcome_unknown"})
# A worktree kept only because something was using it is tried again for this long.
RETRY_FOR = timedelta(days=7)
# At most this many kept worktrees are tried again in one sweep.
RETRY_BATCH = 20


class _GitFailed(RuntimeError):
    pass


def _git(cwd: Path | str, *args: str) -> str:
    try:
        result = run_repository_git(cwd, *args, timeout=GIT_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise _GitFailed(str(exc)) from exc
    if result.returncode:
        raise _GitFailed((result.stderr or result.stdout or "git failed").strip()[-400:])
    return result.stdout


def _commit(repository: str, branch: str) -> str | None:
    try:
        return _git(repository, "rev-parse", "--verify", "-q", f"refs/heads/{branch}").strip()
    except _GitFailed:
        return None


def _contains(repository: str, branch: str, commit: str) -> bool:
    try:
        _git(repository, "merge-base", "--is-ancestor", commit, f"refs/heads/{branch}")
    except _GitFailed:
        return False
    return True


def _checkouts(repository: str) -> tuple[Path | None, dict[str, Path]]:
    """The main checkout and the folder each branch is checked out in, from git."""
    records = parse_worktree_list(_git(repository, "worktree", "list", "--porcelain", "-z"))
    main = main_checkout(records)
    found = {branch: Path(folder) for branch, folder in branch_folders(records).items()}
    return (Path(main) if main else None), found


def _same(one: Path, other: Path) -> bool:
    try:
        return one.resolve() == other.resolve()
    except OSError:
        return False


def _programs_in(folder: Path) -> list[int]:
    """Processes working inside ``folder``: an agent, a terminal, a dev server.

    Linux shows each process's working folder in /proc; elsewhere this finds none.
    """
    if not sys.platform.startswith("linux"):
        return []
    folder = folder.resolve()
    found = []
    try:
        names = os.listdir("/proc")
    except OSError:
        return []
    for name in names:
        if not name.isdigit() or int(name) == os.getpid():
            continue
        try:
            cwd = Path(os.readlink(f"/proc/{name}/cwd"))
        except OSError:
            continue
        if cwd.is_relative_to(folder):
            found.append(int(name))
    return sorted(found)


def _status(folder: Path) -> list[tuple[str, str]]:
    """Each changed or untracked path in the worktree with its two-letter status."""
    out = _git(folder, "status", "--porcelain", "-z", "--untracked-files=all")
    entries: list[tuple[str, str]] = []
    records = iter(out.split("\0"))
    for record in records:
        if len(record) < 4:
            continue
        entries.append((record[:2], record[3:]))
        if record[0] in "RC":
            next(records, None)  # A rename's old path follows it.
    return entries


def _mount_stub(folder: Path, relative: str) -> bool:
    """An empty read-only file a stopped sandboxed command left (claude_sandbox)."""
    parent = Path(relative).parent.as_posix()
    return ("" if parent == "." else parent) in STUB_FOLDERS and is_mount_stub(folder / relative)


def new_files(folder: str | Path) -> list[str]:
    """Files in the worktree git neither tracks nor ignores, without a sandbox's leftovers.

    A commit doesn't hold them, so work that lands doesn't either. Empty when git can't say.
    """
    root = Path(folder)
    try:
        entries = _status(root)
    except _GitFailed:
        return []
    return [path for code, path in entries if code == "??" and not _mount_stub(root, path)]


def remove_landed_worktree(
    worktree: Mapping[str, Any],
    landing_branch: str,
    *,
    users: Callable[[Path], Iterable[str]] = lambda folder: (),
) -> dict[str, Any]:
    """Remove a worktree and its branch when ``landing_branch`` holds all of the branch.

    ``worktree`` names the ``repository`` and ``branch``, and the ``checkout`` folder the
    run recorded; git says where the branch is checked out now. ``users`` names the other
    runs using a folder. The folder goes with ``git worktree remove`` (never ``--force``),
    after the empty read-only files a stopped sandboxed command left there. The branch
    is deleted only while it still points at a commit the landing branch contains, which
    is ``git branch -d``'s rule checked against the landing branch instead of the main
    checkout's HEAD. Returns the record kept on the run: ``state`` ``removed`` or
    ``kept`` with the ``reason``, and ``retry`` when it may go later on its own.
    """
    repository = str(worktree.get("repository") or "")
    branch = str(worktree.get("branch") or "")
    recorded = str(worktree.get("checkout") or "")
    record: dict[str, Any] = {
        "branch": branch,
        "repository": repository,
        "checkout": recorded,
        "landing_branch": landing_branch,
    }

    def kept(reason: str, *, retry: bool = False) -> dict[str, Any]:
        return {**record, "state": "kept", "reason": reason, "retry": retry, "at": now()}

    if not repository or not branch or not landing_branch:
        return kept("Raticode doesn't know the worktree's repository, branch or landing branch.")
    if branch == landing_branch or branch in SHARED_BRANCHES:
        return kept(f"{branch} is a shared branch, not one task's.")
    try:
        tip = _commit(repository, branch)
        main, checkouts = _checkouts(repository)
        folder = checkouts.get(branch)
        if tip is None:
            if folder is None:
                return {**record, "state": "removed", "reason": "", "retry": False, "at": now()}
            return kept(f"{branch} is gone, but {folder} still has it checked out.")
        record["tip"] = tip
        if not _commit(repository, landing_branch):
            return kept(f"{landing_branch} no longer exists.")
        if not _contains(repository, landing_branch, tip):
            return kept(f"{branch} has commits that aren't on {landing_branch}.")
        if folder is not None and main is not None and _same(folder, main):
            return kept(f"{branch} is checked out in the project's own folder.")
        if folder is None and recorded and Path(recorded).is_dir():
            # The run's folder is on another branch, or in the middle of a rebase.
            return kept(f"{recorded} isn't on {branch} any more.")
        if folder is not None:
            busy = sorted(set(users(folder)))
            if busy:
                return kept("Another run is using it: " + ", ".join(busy[:3]) + ".", retry=True)
            if folder.is_dir():
                if sandboxed_turn_in(folder):
                    return kept("A sandboxed turn is running in it.", retry=True)
                programs = _programs_in(folder)
                if programs:
                    return kept(
                        f"A running program (process {programs[0]}) is using it.", retry=True
                    )
                entries = _status(folder)
                stubs = [
                    path for code, path in entries if code == "??" and _mount_stub(folder, path)
                ]
                left = [(code, path) for code, path in entries if path not in stubs]
                if any(code != "??" for code, _ in left):
                    return kept("It has uncommitted changes.")
                if left:
                    return kept("It has untracked files.")
                for path in stubs:
                    (folder / path).unlink(missing_ok=True)
            # Not --force: git refuses when anything of value is left in the folder.
            _git(repository, "worktree", "remove", str(folder))
            record["checkout"] = str(folder)
        # Checked again: the branch is deleted only at the commit just found landed.
        if _commit(repository, branch) != tip or not _contains(repository, landing_branch, tip):
            return kept(f"{branch} moved while Raticode was removing its worktree.")
        _git(repository, "update-ref", "-d", f"refs/heads/{branch}", tip)
        try:
            _git(repository, "config", "--remove-section", f"branch.{branch}")
        except _GitFailed:
            pass  # Most task branches have no settings of their own.
    except (_GitFailed, OSError) as exc:
        return kept(f"git refused: {exc}", retry=True)
    return {**record, "state": "removed", "reason": "", "retry": False, "at": now()}


def _users(store: RemHomeStore, own: str) -> Callable[[Path], list[str]]:
    """Titles of the other runs whose own folders are a given folder or inside it."""

    def find(folder: Path) -> list[str]:
        target = folder.resolve()
        states = sorted(HOLDING)
        with store.read() as db:
            rows = db.execute(
                f"SELECT body FROM runs WHERE id != ? AND state IN ({','.join('?' * len(states))})",
                (own, *states),
            ).fetchall()
        users = []
        for (body,) in rows:
            run = json.loads(body)
            held = run.get("worktree") or {}
            recipe = run.get("recipe") or {}
            for path in (held.get("checkout"), held.get("root"), recipe.get("project_dir")):
                if path and Path(str(path)).resolve().is_relative_to(target):
                    users.append(str(recipe.get("title") or run.get("id")))
                    break
        return users

    return find


def after_landing(
    store: RemHomeStore, run: Mapping[str, Any], worktree: Mapping[str, Any], landing_branch: str
) -> dict[str, Any]:
    """Remove the run's landed worktree and branch, or say why they stay. Never raises.

    Holds the repository's landing lock, so no other landing moves branches meanwhile.
    """
    try:
        repository = str(worktree.get("repository") or "")
        with ticket_patch.repository_lock(repository or "."):
            result = remove_landed_worktree(
                worktree, landing_branch, users=_users(store, str(run.get("id") or ""))
            )
    except Exception as exc:  # noqa: BLE001 - cleanup never undoes or fails a landing
        log.exception("Couldn't clean up the landed worktree of run %s", run.get("id"))
        result = {
            "branch": str(worktree.get("branch") or ""),
            "repository": str(worktree.get("repository") or ""),
            "checkout": str(worktree.get("checkout") or ""),
            "landing_branch": landing_branch,
            "state": "kept",
            "reason": f"Cleanup failed: {exc}",
            "retry": True,
            "at": now(),
        }
    if result["state"] == "removed":
        log.info("Removed landed worktree %s and branch %s", result["checkout"], result["branch"])
    else:
        log.info("Kept landed worktree of %s: %s", result["branch"], result["reason"])
    return result


def recorded(run: Mapping[str, Any], result: Mapping[str, Any]) -> dict[str, Any]:
    """The run's ``worktree_cleanups`` with ``result`` filed under its branch."""
    cleanups = dict(run.get("worktree_cleanups") or {})
    cleanups[str(result["branch"])] = dict(result)
    return cleanups


def removed_tip(run: Mapping[str, Any] | None, branch: str) -> str | None:
    """The commit ``branch`` was at when Raticode removed it after landing, if it did."""
    entry = ((run or {}).get("worktree_cleanups") or {}).get(branch) or {}
    return str(entry["tip"]) if entry.get("state") == "removed" and entry.get("tip") else None


def retry_kept(store: RemHomeStore, clock: datetime | None = None) -> int:
    """Try again the landed worktrees kept only because something was using them.

    For a week after they were kept, and only for runs that have stopped. Returns how
    many were removed.
    """
    clock = clock or datetime.now(UTC)
    states = sorted(HOLDING)
    with store.read() as db:
        # Only the cleanup records: whole run bodies average hundreds of kilobytes, and
        # reading every one that landed held hundreds of megabytes each hour.
        rows = db.execute(
            "SELECT id, json_extract(body, '$.worktree_cleanups') FROM runs "
            "WHERE json_extract(body, '$.worktree_cleanups') IS NOT NULL "
            f"AND state NOT IN ({','.join('?' * len(states))})",
            states,
        ).fetchall()
    due: list[tuple[str, dict[str, Any]]] = []
    for identity, cleanups in rows:
        for entry in (json.loads(cleanups) or {}).values():
            try:
                at = datetime.fromisoformat(str(entry.get("at")))
            except ValueError:
                continue
            if entry.get("state") == "kept" and entry.get("retry") and clock - at < RETRY_FOR:
                due.append((str(identity), entry))
    removed = 0
    for identity, entry in due[:RETRY_BATCH]:
        with store.read() as db:
            run = store.get(db, "runs", identity)
        result = after_landing(store, run, entry, str(entry.get("landing_branch") or ""))
        if result["state"] == "kept" and result.get("retry"):
            # Still in use: the week counts from when it was first kept.
            result["at"] = entry["at"]
        with store.connect() as db:
            current = store.get(db, "runs", identity)
            current["worktree_cleanups"] = recorded(current, result)
            store.put(db, "runs", current)
        removed += result["state"] == "removed"
    return removed
