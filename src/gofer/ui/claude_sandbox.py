"""Operating-system limits for Claude Code turns that nobody is watching.

Rem's self-work and every independent review run Claude Code with
``--permission-mode dontAsk`` and no one at the screen. Without these limits
their shell could read SSH keys and Claude's own login, reach any host, and
write to the project a review is only meant to read.

Claude Code's sandbox (Seatbelt on macOS, bubblewrap on Linux and WSL2) covers
shell commands and their children only. The Read, Edit and Write tools follow
permission rules instead, so the same secrets also get permission deny rules.
Native Windows has no Claude Code sandbox, so these turns can't run there.
A headless backend's secrets folder is hidden from both the same way.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
import unicodedata
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gofer.core import trusted_code
from gofer.core.agent_credentials import (
    PROVIDER_CONFIGS_FOLDER,
    data_credential_names,
    secret_paths,
)
from gofer.core.agent_credentials import secrets_folders as _secrets_folders
from gofer.utils.git_pointer import (
    NestedRepositoryScanTooLarge,
    gitfile_folder,
    pointer_path,
    read_pointer,
)
from gofer.utils.process import run_repository_git
from gofer.utils.regular_files import open_regular

log = logging.getLogger(__name__)


def secrets_folders() -> list[str]:
    """A headless backend's secrets folder and systemd's credentials folder, as paths."""
    return [str(folder) for folder in _secrets_folders()]


def unavailable_reason(
    platform: str | None = None,
    which: Callable[[str], str | None] = shutil.which,
    is_file: Callable[[Path], bool] = Path.is_file,
) -> str | None:
    """Why Claude Code's sandbox can't start on this computer, or None when it can."""
    platform = platform or sys.platform
    if platform == "win32":
        return (
            "Claude Code has no sandbox on Windows, and unattended Claude Code runs need one. "
            "Run Raticode inside WSL2, or use Codex for Rem's tasks on Windows."
        )
    if platform == "darwin":
        if not is_file(Path("/usr/bin/sandbox-exec")):
            return "Claude Code's sandbox needs macOS's sandbox-exec, which isn't on this Mac."
        return None
    missing = [tool for tool in ("bwrap", "socat") if which(tool) is None]
    if missing:
        names = " and ".join({"bwrap": "bubblewrap (bwrap)", "socat": "socat"}[m] for m in missing)
        return (
            f"Claude Code's sandbox needs {names}, which {'is' if len(missing) == 1 else 'are'} "
            "not installed. Install it with your package manager, for example "
            "`sudo apt install bubblewrap socat`."
        )
    return None


def git_common_dir(root: Path) -> Path | None:
    """The shared ``.git`` folder of a worktree, when it lives outside ``root``."""
    common = repository_git_dir(root)
    if common is None:
        return None
    return None if common.is_relative_to(root.resolve()) else common


# What in a git folder runs or names programs: hooks, config at repository and worktree
# scope, and info (attributes and excludes). The Edit and Write tools are denied these
# even before they exist (git_edit_protected_paths).
_GIT_CONTROL_NAMES = ("hooks", "config", "config.worktree", "info")


@dataclass(frozen=True, slots=True)
class WorktreeGitAccess:
    """The parts of a linked worktree's shared ``.git`` folder a sandboxed turn may write.

    Built like ``agent_sandbox.RunGitAccess``: the worktree's own admin folder (its
    HEAD, index and reflog) less ``commondir``, ``gitdir`` and ``config.worktree``, and
    the turn's branches. The worktree's own ``.git`` file is in ``protected`` too
    (``checkout_git_file``). Everything else is read-only because it isn't on the list, so a
    git control file added later is covered too. That includes ``objects``: the turn's
    new objects go to a quarantine folder of its own (``gofer.utils.git_quarantine``),
    checked and copied in when it ends, so it can't replace an object a branch uses.

    Git updates a branch by creating ``<branch>.lock`` beside it and renaming that over
    the ref, so a single ref file can't be made writable: the folder holding it must be.
    The other refs and folders already in that folder are made read-only one by one
    (``protected``), and a branch only in ``packed-refs`` gets a loose ref file first,
    so the turn can't shadow it with one of its own (``_loosen_packed_refs``).
    """

    common_dir: Path
    admin_dir: Path | None
    branches: tuple[str, ...]
    writable: tuple[Path, ...]
    protected: tuple[Path, ...]
    # Folders the sandbox may leave mount points in, for ``track_mount_stubs``.
    stub_folders: tuple[Path, ...]


# Refs looked at in a branch's folder before none of them is made writable.
_REF_ENTRY_LIMIT = 2_000
_OBJECT_ID = frozenset("0123456789abcdef")


def task_worktree_admin(common: Path, pointer: Path, branch: str) -> Path | None:
    """The registered worktree that has the assigned task branch checked out.

    Only called after git_common_dir checked Git's pointers in both directions.
    A HEAD left pointing at another worktree's branch grants no access to it.
    """
    admin = gitfile_folder(pointer)
    if admin is None or not _valid_branch(branch):
        return None
    admin = admin.resolve()
    if (
        admin.parent != common / "worktrees"
        or _checked_out_branch(admin / "HEAD") != branch
        or _checked_out_elsewhere(common, admin, branch)
    ):
        return None
    return admin


def worktree_git_access(
    root: Path, *, branch: str | None = None, landing: str | None = None
) -> WorktreeGitAccess | None:
    """What a sandboxed turn in the linked worktree ``root`` may write in git.

    ``branch`` is the branch Raticode made the worktree on, from its own run record;
    without one it is the branch checked out in the worktree when the turn starts, read
    from the repository's side, and only when no other checkout has it. A turn in a
    worktree Raticode made writes only that branch, since Raticode rebases and
    fast-forwards the landing branch itself. ``landing`` is the project's decided
    landing branch, passed only when the worker lands the work itself. None outside a
    linked worktree, where the turn's project holds its own ``.git``.
    """
    common = git_common_dir(root)
    if common is None:
        return None
    from gofer.rattish.agent_sandbox import ADMIN_PROTECTED_FILES, _worktree_admin_dir

    admin = _worktree_admin_dir(common, root)
    names: list[str] = []
    if branch is not None:
        names.append(branch)
    elif admin is not None:
        current = _checked_out_branch(admin / "HEAD")
        if current is not None and not _checked_out_elsewhere(common, admin, current):
            names.append(current)
    if landing is not None and landing not in names:
        names.append(landing)
    names = [name for name in names if _valid_branch(name)]
    heads = common / "refs" / "heads"
    packed = _packed_branches(common)
    folders: list[Path] = []
    reflogs: list[Path] = []
    for name in names:
        folder = (heads / name).parent
        if _inside_without_links(common, folder):
            folder.mkdir(parents=True, exist_ok=True)
            if folder not in folders:
                folders.append(folder)
        reflog = common / "logs" / "refs" / "heads" / name
        exists = (heads / name).is_file() or name in packed
        if exists and _inside_without_links(common, reflog) and _make_reflog(reflog):
            reflogs.append(reflog)
    keep = {path for name in names for path in (heads / name, heads / f"{name}.lock")}
    _loosen_packed_refs(heads, folders, keep, packed)
    others = _other_refs(folders, keep)
    if others is None:
        log.warning(
            "%s holds more than %d refs, so a sandboxed turn in %s can't update a branch.",
            heads,
            _REF_ENTRY_LIMIT,
            root,
        )
        folders, others = [], []
    protected = [admin / name for name in ADMIN_PROTECTED_FILES] if admin is not None else []
    pointer = checkout_git_file(root)
    if pointer is not None:
        protected.insert(0, pointer)
    return WorktreeGitAccess(
        common_dir=common,
        admin_dir=admin,
        branches=tuple(names),
        writable=(
            *([admin] if admin is not None else []),
            *folders,
            *reflogs,
        ),
        protected=(*protected, *others),
        stub_folders=(common, *([admin] if admin is not None else []), *folders),
    )


def checkout_git_file(root: Path) -> Path | None:
    """The ``.git`` file of the linked worktree holding ``root``, or None.

    It names the worktree's admin folder (``gitdir: <repo>/.git/worktrees/<id>``), so a
    turn that rewrote or replaced it could point the checkout at another repository's
    folder, which Raticode's own git commands would then read. Committing never writes
    it, so it is read-only to every sandboxed writer of the worktree. Bound read-only,
    it can't be renamed or removed either. A link is left out: bubblewrap would follow
    it, and git refuses such a checkout anyway (``repository_git_dir``).
    """
    folder = root.resolve()
    for candidate in (folder, *folder.parents):
        dot_git = candidate / ".git"
        if os.path.lexists(dot_git):
            return dot_git if dot_git.is_file() and not dot_git.is_symlink() else None
    return None


def checkout_git_folder(root: Path) -> Path | None:
    """The ``.git`` folder of the plain checkout holding ``root``, or None.

    Found the way git finds it, from ``root`` up to the first ``.git``, without asking
    git, so a turn that broke the repository can't make it go unfound. None when that
    ``.git`` is a file (a linked worktree, which ``worktree_git_access`` covers) or a link.
    """
    folder = root.resolve()
    for candidate in (folder, *folder.parents):
        dot_git = candidate / ".git"
        if os.path.lexists(dot_git):
            return dot_git if dot_git.is_dir() and not dot_git.is_symlink() else None
    return None


# Files that send git to another folder: ``commondir`` names the folder whose config,
# hooks and objects git uses, and ``gitdir`` a worktree's checkout.
_GIT_LINK_NAMES = ("commondir", "gitdir")
# Folders looked through for nested repositories when a turn starts, and folders that
# hold installed packages rather than the project's own repositories.
_NESTED_REPOSITORY_FOLDER_LIMIT = 20_000
_PACKAGE_FOLDERS = frozenset({"node_modules", "__pycache__", ".venv", "venv"})
# A git folder's folders that hold its data rather than other git folders.
_GIT_BULK_FOLDERS = frozenset({"objects", "refs", "logs", "lfs", "modules"})


def _own_admin_folder(root: Path) -> Path | None:
    """The admin folder of the linked worktree ``root``, which a turn there may write."""
    common = git_common_dir(root)
    if common is None:
        return None
    from gofer.rattish.agent_sandbox import _worktree_admin_dir

    admin = _worktree_admin_dir(common, root)
    return admin.resolve() if admin is not None else None


def nested_git_limits(root: Path) -> CheckoutGitLimits:
    """What a turn writing ``root`` can't change in each nested repository under it.

    A nested repository (a submodule's checkout, a vendored clone, or one an earlier turn
    made) keeps its own ``.git`` inside the folder a turn writes. For a ``.git`` folder,
    ``read_only`` holds its ``hooks``, ``config``, ``config.worktree`` and ``info``, its
    ``commondir`` and, when there, its ``gitdir``; a ``.git`` file is itself, since it
    names the git folder git reads. ``writable`` holds each ``.git`` folder, bound onto
    itself in a write-limited turn so it becomes a mount point, which rename(2) refuses:
    a turn can't move it away, taking the read-only mounts along, and make a copy of
    its own in its place. Objects, refs and the index stay writable, so commits work.

    A missing control file would be the turn's to make: a ``commondir`` naming another
    folder sends git to that folder's config and hooks. An empty placeholder can't stand
    in for one (git stops at an empty ``commondir``), so each missing one is made first
    as git itself would have it (``_complete_nested_git``), and left in place since git
    reads it the same way every time. A ``.git`` folder where that fails is read-only as
    a whole, so commits in it fail with git's own error. ``root``'s own ``.git`` is
    left to ``checkout_git_limits`` and ``worktree_git_access``, and a nested
    repository's own nested ones, package folders and links aren't looked through.

    A ``.git`` file, or a ``commondir`` naming another folder, sends git to a folder of
    its own, which may sit in ``root`` too: a submodule's ``.git/modules/<name>``, or a
    bare repository's folder holding a linked worktree. Those are followed the way git
    follows them, by reading the files without running git (``_NestedGitPointers``),
    and the folders they lead to inside ``root`` are kept like a nested ``.git``
    folder, with each folder on the way there bound onto itself too. A ``commondir``
    git can follow but this can't read within its limits raises
    ``NestedGitPointerUnreadable``, so the turn is refused rather than run with the
    folder it names unprotected.

    This covers the repositories there when the turn starts. One the turn makes later is
    the turn's to change, so Raticode's own git never runs anything inside a nested
    repository either (``gofer.utils.process.run_repository_git``). A ``root`` with
    more than ``_NESTED_REPOSITORY_FOLDER_LIMIT`` folders outside package folders raises
    ``NestedRepositoryScanTooLarge``, a ``NestedGitPointerUnreadable``, so the turn is
    refused rather than run with the repositories past the limit unprotected.
    """
    admin = _own_admin_folder(root)
    pointers = _NestedGitPointers(root.resolve(), admin)
    nested, unreadable = _nested_git_entries(root)
    # An earlier turn can take the read bit off a folder so this look doesn't find the
    # repository in it, then put the bit back and change that repository's config.
    pointers.read_only += unreadable
    for path in nested:
        if path.is_dir() and not path.is_symlink():
            pointers.git_folder(path, ())
        else:
            pointers.read_only.append(path)
            pointers.git_file(path)
    # Submodules' git folders the checkout's own git folder holds, found whether or not a
    # .git file still names them: ``git submodule update`` reuses one a .git file doesn't.
    if admin is not None:
        pointers.submodules(admin, ())
    own = root.resolve() / ".git"
    if own.is_dir() and not own.is_symlink():
        pointers.submodules(own, ())
        # Each linked worktree's admin folder, which a turn in the main checkout may write
        # (checkout_git_limits), holds that worktree's submodules' git folders in its own
        # ``modules``; the user's git in that worktree reads their config.
        worktrees = own / "worktrees"
        if worktrees.is_dir() and not worktrees.is_symlink():
            try:
                with os.scandir(worktrees) as entries:
                    admins = sorted(
                        Path(entry.path) for entry in entries if entry.is_dir(follow_symlinks=False)
                    )
            except FileNotFoundError:
                admins = []
            except OSError:
                # Unreadable, so its admin folders can't be found: read-only as a whole.
                pointers.read_only.append(worktrees)
                admins = []
            for each in admins:
                pointers.submodules(each, ())
    return CheckoutGitLimits(
        tuple(dict.fromkeys(pointers.writable)), tuple(dict.fromkeys(pointers.read_only))
    )


class _NestedGitPointers:
    """The git folders that nested repositories' ``.git`` files and ``commondir`` files
    lead to inside ``top``, and what a turn can't change in them.

    Each pointer is read as git reads it (``read_pointer``): a ``.git`` file is
    ``gitdir: <path>``, relative to the file's folder, and a ``commondir`` names the
    folder whose ``config``, ``hooks`` and ``info`` git uses, relative to the git folder
    holding it. Either may be padded with line ends, or end its path with a NUL and go
    on with anything. Git follows a ``commondir`` once, so this does too.

    A folder it leads to inside ``top`` keeps its controls read-only and is bound onto
    itself, with each folder between ``top`` and it, so none can be renamed away and
    replaced. A ``.git`` folder whose ``commondir`` names another folder is a linked
    worktree's own folder: its ``commondir``, ``gitdir`` and ``config.worktree`` stay
    read-only, and the folder named gets the controls. A pointer that can't be followed
    is left so it can't start working for the turn: a missing folder on the way is
    covered by a read-only placeholder, a file where a folder should be is bound
    read-only, and a folder named without a ``HEAD``, which git doesn't take for a
    repository, gets a read-only placeholder for one. A link on the way inside ``top``
    could be pointed elsewhere by the turn, so where it leads now is read-only as a
    whole; where the turn points it is a repository of its own, like one it makes
    later. A loop of links or a pointer git can't parse adds nothing: git can't use it
    either, and the pointer itself is already read-only. A ``commondir`` git can use but
    this can't read raises ``NestedGitPointerUnreadable``. ``top``'s own ``.git`` is left
    to ``checkout_git_limits``.
    """

    def __init__(self, top: Path, admin: Path | None = None) -> None:
        self.top = top
        # A linked worktree's admin folder, which the turn may write too: a submodule of
        # the worktree keeps its git folder there, in ``modules/<name>``.
        self.admin = admin
        self.writable: list[Path] = []
        self.read_only: list[Path] = []
        self._seen: set[tuple[Path, bool]] = set()
        self._looked = 0

    def _inside(self, path: Path) -> bool:
        return any(
            path != folder and path.is_relative_to(folder)
            for folder in (self.top, self.admin)
            if folder is not None
        )

    def _within(self, path: Path) -> bool:
        return any(path.is_relative_to(folder) for folder in (self.top, self.admin) if folder)

    def submodules(self, git_dir: Path, way: Iterable[Path]) -> None:
        """Keep the git folders under ``git_dir/modules`` like a nested ``.git`` folder.

        A submodule's git folder is ``modules/<name>`` of its parent's git folder, and a
        submodule of a submodule is in that one's ``modules``. A name may hold slashes,
        so every folder under ``modules`` is looked through. One with a ``HEAD`` and an
        ``objects`` folder or a ``commondir`` is a git folder; its folders other than
        objects, refs, logs and LFS files are still looked through, so a ``HEAD`` a turn
        planted above a real one can't hide it. A folder it can't read is read-only as a
        whole. Past ``_NESTED_REPOSITORY_FOLDER_LIMIT`` folders this raises
        ``NestedRepositoryScanTooLarge``.
        """
        modules = git_dir / "modules"
        if modules.is_symlink() or not modules.is_dir():
            return
        pending = [(modules, [*way, modules])]
        while pending:
            folder, on_way = pending.pop()
            if any(folder.is_relative_to(path) for path in self.read_only):
                # Already read-only as a whole, so nothing in it is the turn's to change.
                continue
            self._looked += 1
            if self._looked > _NESTED_REPOSITORY_FOLDER_LIMIT:
                raise NestedRepositoryScanTooLarge(
                    f"{modules} holds more than {_NESTED_REPOSITORY_FOLDER_LIMIT:,} folders, "
                    "so Raticode can't find every submodule's git folder in it to keep its "
                    "git settings read-only."
                )
            try:
                with os.scandir(folder) as entries:
                    children = sorted(entries, key=lambda entry: entry.name)
            except FileNotFoundError:
                continue
            except OSError:
                # An earlier turn can take the read bit off a folder to hide the git
                # folders in it from this look, then put it back and change them.
                self.read_only.append(folder)
                continue
            names = {entry.name: entry for entry in children}
            head, objects = names.get("HEAD"), names.get("objects")
            skip: frozenset[str] = frozenset()
            if (
                folder != modules
                and head is not None
                and head.is_file(follow_symlinks=False)
                and (
                    (objects is not None and objects.is_dir(follow_symlinks=False))
                    or "commondir" in names
                )
            ):
                # git_folder looks through this one's own modules folder.
                self.git_folder(folder, on_way[:-1])
                skip = _GIT_BULK_FOLDERS
            pending += [
                (Path(entry.path), [*on_way, Path(entry.path)])
                for entry in reversed(children)
                if entry.name not in skip and entry.is_dir(follow_symlinks=False)
            ]

    def git_file(self, dot_git: Path) -> None:
        """Follow a nested ``.git`` file to the git folder it names."""
        named = gitfile_folder(dot_git)
        if named is None:
            return
        found = self._target(named)
        if found is None:
            return
        folder, way = found
        head = folder / "HEAD"
        if folder == self.top or not os.path.lexists(head):
            # Not a repository to git, so the turn mustn't make it one.
            self.read_only.append(head)
            return
        self.git_folder(folder, way, follow=True)

    def git_folder(self, folder: Path, way: Iterable[Path], *, follow: bool = True) -> None:
        """Keep the controls of the git folder ``folder`` read-only, made first if missing.

        ``way`` are the folders between ``top`` and ``folder``. ``follow`` is False for a
        folder a ``commondir`` named, since git doesn't follow that one's ``commondir``.
        """
        # A folder may be both a checkout's git folder and another's common folder.
        if folder == self.top / ".git" or (folder, follow) in self._seen:
            return
        self._seen.add((folder, follow))
        if folder == self.top:
            # Never made in the project folder itself: covered for the turn instead.
            self.read_only += [folder / name for name in _GIT_CONTROL_NAMES]
            return
        named = _commondir_target(folder) if follow else None
        if named is None:
            if not _complete_nested_git(folder):
                self.read_only.append(folder)
                return
            names = (*_GIT_CONTROL_NAMES, *_GIT_LINK_NAMES)
            self.writable += [*way, folder]
            self.read_only += [folder / name for name in names if os.path.lexists(folder / name)]
            self.submodules(folder, [*way, folder])
            return
        from gofer.rattish.agent_sandbox import ADMIN_PROTECTED_FILES

        # A linked worktree's own folder: git reads its config, hooks and info from the
        # folder commondir names, and only these here.
        self.writable += [*way, folder]
        self.read_only += [folder / name for name in ADMIN_PROTECTED_FILES]
        found = self._target(named)
        if found is not None:
            self.git_folder(found[0], found[1], follow=False)

    def _target(self, named: Path) -> tuple[Path, list[Path]] | None:
        """The folder inside ``top`` that ``named`` leads to, and the folders on the way.

        None when there is none to protect; what keeps a pointer that can't be followed
        from working is added to ``read_only`` first.
        """
        from gofer.core.credential_mask import WriteLimitUnavailable, _lookup_steps

        try:
            steps = _lookup_steps(named)
        except (WriteLimitUnavailable, OSError) as exc:
            log.info("A nested repository's git pointer can't be followed: %s", exc)
            return None
        links: list[Path] = []
        for entry, linked in steps:
            if not self._within(entry.parent):
                continue
            if not os.path.lexists(entry):
                # The turn could make the folder git is sent to.
                self.read_only.append(entry)
                return None
            if linked:
                links.append(entry)
        # Resolved a folder at a time, as git resolves a commondir: in one lookup the
        # system refuses a path longer than PATH_MAX, which a pointer's folder and the
        # path it names together can be.
        real = Path(os.path.realpath(named))
        if not os.path.exists(real):
            return None
        if real in (self.top, self.admin):
            return real, []
        if not self._inside(real):
            return None
        if links:
            log.warning(
                "%s is reached through %s, which a turn could point elsewhere, so it is "
                "read-only to the turn.",
                real,
                ", ".join(map(str, links)),
            )
            self.read_only.append(real)
            return None
        if not real.is_dir():
            self.read_only.append(real)
            return None
        # Renaming any folder holding it would take it, and its read-only mounts, along.
        return real, sorted(parent for parent in real.parents if self._inside(parent))


def _commondir_target(dot_git: Path) -> Path | None:
    """The folder ``dot_git``'s ``commondir`` names, or None when it names ``dot_git``.

    A ``commondir`` that isn't a regular file reads as none here, and
    ``_complete_nested_git`` then refuses the folder. One git can follow but Raticode
    can't raises ``NestedGitPointerUnreadable`` (``read_pointer``).
    """
    named = pointer_path(read_pointer(dot_git / "commondir", gitfile=False))
    if named is None:
        return None
    path = dot_git / named
    return None if os.path.realpath(path) == os.path.realpath(dot_git) else path


def _complete_nested_git(dot_git: Path) -> bool:
    """Make the control files a nested ``.git`` folder is missing, as git would have them.

    ``commondir`` names the folder itself (``_own_commondir``), ``hooks`` and ``info``
    are empty folders, as ``git init`` makes them with an empty template, and a missing
    ``config`` or ``config.worktree`` is an empty file, which git reads as no settings.
    ``gitdir`` matters only in a worktree's admin folder, which a ``commondir`` of ``.``
    rules out, so it isn't made. Each is made exclusively, never through a link; False
    when one is still missing or isn't what git expects there.
    """
    if not _own_commondir(dot_git):
        return False
    for name in _GIT_CONTROL_NAMES:
        path = dot_git / name
        folder = name in {"hooks", "info"}
        try:
            if folder:
                path.mkdir(mode=0o755)
            else:
                os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644))
        except FileExistsError:
            pass
        except OSError as exc:
            log.warning("Couldn't make %s: %s", path, exc)
            return False
        if path.is_symlink() or not (path.is_dir() if folder else path.is_file()):
            return False
    return True


def _nested_git_entries(root: Path) -> tuple[list[Path], list[Path]]:
    """The ``.git`` folder or file of each nested repository under ``root``, and the
    folders under it this look couldn't read, which must be read-only as a whole."""
    top = root.resolve()
    found: list[Path] = []
    unreadable: list[Path] = []
    pending = [top]
    looked = 0
    while pending:
        folder = pending.pop()
        looked += 1
        if looked > _NESTED_REPOSITORY_FOLDER_LIMIT:
            # Stopping here would leave the repositories past the limit writable, and an
            # earlier turn could plant empty folders that sort first to get there.
            raise NestedRepositoryScanTooLarge(
                f"{top} holds more than {_NESTED_REPOSITORY_FOLDER_LIMIT:,} folders outside "
                "package folders, so Raticode can't find every nested repository in it to "
                "keep its git settings read-only."
            )
        try:
            with os.scandir(folder) as entries:
                children = sorted(entries, key=lambda entry: entry.name)
        except FileNotFoundError:
            continue
        except OSError:
            unreadable.append(folder)
            continue
        dot_git = next((entry for entry in children if entry.name == ".git"), None)
        if folder != top and dot_git is not None:
            if dot_git.is_dir(follow_symlinks=False) or dot_git.is_file(follow_symlinks=False):
                found.append(Path(dot_git.path))
            continue
        pending += [
            Path(entry.path)
            for entry in reversed(children)
            if entry.name != ".git"
            and entry.name not in _PACKAGE_FOLDERS
            and entry.is_dir(follow_symlinks=False)
        ]
    return found, unreadable


# Linked worktrees of a plain checkout looked at one by one; past this, the whole
# ``worktrees`` folder is read-only to the turn instead.
_ADMIN_FOLDER_LIMIT = 500


@dataclass(frozen=True, slots=True)
class CheckoutGitLimits:
    """What a write-limited turn in a plain checkout gets in its ``.git`` folder.

    ``writable`` are folders already inside the turn's own folders, bound onto
    themselves only so they become mount points, which can't be renamed: a turn that
    moved ``.git`` (or a folder holding a protected file) away would take the
    read-only mounts with it and could put a copy it can change in its place.
    ``read_only`` are the files and folders that name programs or other git folders;
    a missing one is covered by a placeholder (``credential_mask.write_limit``).
    """

    writable: tuple[Path, ...]
    read_only: tuple[Path, ...]


def checkout_git_limits(dot_git: Path, own_folders: Iterable[Path]) -> CheckoutGitLimits:
    """The limits for the plain checkout whose ``.git`` folder is ``dot_git``.

    Its ``hooks``, ``config``, ``config.worktree`` and ``info`` (``_GIT_CONTROL_NAMES``)
    and its ``commondir`` and ``gitdir`` stay read-only; ``refs``, ``objects`` and the
    index stay writable, so commits work. A missing ``commondir`` is written first,
    naming the folder itself (``_own_commondir``). Each linked worktree's admin folder
    (``worktrees/<id>``) keeps its ``commondir``, ``gitdir`` and ``config.worktree``,
    and a worktree's checkout inside ``own_folders``, such as ``.worktrees/<name>``,
    keeps its ``.git`` file, so the turn can't send git run there to a folder it wrote.
    """
    from gofer.rattish.agent_sandbox import ADMIN_PROTECTED_FILES

    owns = [Path(os.path.realpath(folder)) for folder in own_folders]
    read_only = [dot_git / name for name in (*_GIT_CONTROL_NAMES, *_GIT_LINK_NAMES)]
    if not _own_commondir(dot_git):
        # No commondir to keep read-only, and an empty placeholder breaks git: the
        # whole folder is read-only instead, so the turn's commits fail with git's error.
        return CheckoutGitLimits((), (dot_git,))
    writable: list[Path] = [dot_git]
    worktrees = dot_git / "worktrees"
    unreadable = False
    try:
        with os.scandir(worktrees) as entries:
            admins = sorted(Path(e.path) for e in entries if e.is_dir(follow_symlinks=False))
    except FileNotFoundError:
        admins = []
    except OSError:
        # A turn can take the read bit off ``worktrees`` so the next turn's look finds no
        # admin folder to protect, then put it back and repoint a ``commondir``.
        admins, unreadable = [], True
    if unreadable or worktrees.is_symlink() or len(admins) > _ADMIN_FOLDER_LIMIT:
        if len(admins) > _ADMIN_FOLDER_LIMIT:
            log.warning(
                "%s holds more than %d worktrees, so a turn in its checkout can't add one.",
                worktrees,
                _ADMIN_FOLDER_LIMIT,
            )
        return CheckoutGitLimits(tuple(writable), (*read_only, worktrees))
    if admins:
        writable += [worktrees, *admins]
    for admin in admins:
        read_only += [admin / name for name in ADMIN_PROTECTED_FILES]
        pointer = _admin_checkout_file(admin)
        own = next((o for o in owns if pointer and pointer.is_relative_to(o)), None)
        if pointer is None or own is None:
            continue
        read_only.append(pointer)
        writable += [folder for folder in pointer.parents if folder.is_relative_to(own)][:-1]
    return CheckoutGitLimits(tuple(dict.fromkeys(writable)), tuple(read_only))


def _own_commondir(dot_git: Path) -> bool:
    """Write ``commondir`` naming ``dot_git`` itself when there is none.

    Git reads the file whenever it exists and stops at an empty one ("failed to read
    .git/commondir"), so an empty placeholder over a missing one would break every git
    command in the checkout, the user's own included while the turn runs. ``.``
    tells git what no file does: the folder is its own common folder. It is left in
    place, as git reads it the same way every time. Made exclusively, never through a
    link; False when there is no regular ``commondir`` file afterwards.
    """
    path = dot_git / "commondir"
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    except FileExistsError:
        return path.is_file() and not path.is_symlink()
    except OSError as exc:
        log.warning("Couldn't write %s: %s", path, exc)
        return False
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(".\n")
    except OSError as exc:
        log.warning("Couldn't write %s: %s", path, exc)
        return False
    return True


def _admin_checkout_file(admin: Path) -> Path | None:
    """The checkout ``.git`` file a worktree admin folder's ``gitdir`` names, or None.

    Git writes an absolute path, or one relative to the admin folder with
    worktree.useRelativePaths. Only a regular file that isn't a link counts.
    """
    try:
        named = (admin / "gitdir").read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None
    if not named:
        return None
    pointer = Path(os.path.abspath(admin / named))
    if pointer.is_symlink() or not pointer.is_file():
        return None
    return Path(os.path.realpath(pointer))


def _checked_out_branch(head: Path) -> str | None:
    try:
        text = head.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None
    prefix = "ref: refs/heads/"
    return text[len(prefix) :] if text.startswith(prefix) else None


def _checked_out_elsewhere(common: Path, admin: Path, branch: str) -> bool:
    """Whether the main checkout or another worktree has ``branch`` checked out.

    The turn's own HEAD is in a folder an earlier turn could write, so a branch it
    names counts only when git itself would let this worktree have it.
    """
    heads = [common / "HEAD"]
    try:
        heads += [p / "HEAD" for p in (common / "worktrees").iterdir() if p.resolve() != admin]
    except OSError:
        pass
    return any(_checked_out_branch(head) == branch for head in heads)


def _valid_branch(name: str) -> bool:
    parts = name.split("/")
    return bool(name) and all(
        part
        and not part.startswith(".")
        and not part.endswith(".lock")
        and not any(char in part for char in "\\\0\n")
        for part in parts
    )


def _inside_without_links(common: Path, path: Path) -> bool:
    """Whether ``path`` is in ``common`` with no link on the way, which bubblewrap follows."""
    return path.is_relative_to(common) and path.resolve() == path


def _make_reflog(path: Path) -> bool:
    """Make sure the branch's reflog is a regular file, as git appends to it in place."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o666)
    except OSError:
        return False
    try:
        return stat.S_ISREG(os.fstat(fd).st_mode)
    finally:
        os.close(fd)


def _packed_branches(common: Path) -> dict[str, str]:
    """Branch names in ``packed-refs`` and the object each names."""
    try:
        lines = (common / "packed-refs").read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return {}
    found: dict[str, str] = {}
    for line in lines:
        oid, _, ref = line.partition(" ")
        if ref.startswith("refs/heads/") and oid and set(oid) <= _OBJECT_ID:
            found[ref[len("refs/heads/") :]] = oid
    return found


def _loosen_packed_refs(
    heads: Path, folders: Iterable[Path], keep: set[Path], packed: dict[str, str]
) -> None:
    """Write a loose ref, with the same object, for each packed branch in ``folders``.

    Git reads a loose ref before ``packed-refs``, so in a folder the turn can write it
    could otherwise move a branch that is only packed by making a loose file for it.
    The loose one exists, so ``_other_refs`` makes it read-only. Written the way git
    writes refs: under ``<name>.lock``, taken exclusively, then renamed into place.
    """
    granted = list(folders)
    for name, oid in packed.items():
        path = heads / name
        if path in keep or not any(path.is_relative_to(folder) for folder in granted):
            continue
        if os.path.lexists(path) or not _valid_branch(name):
            continue
        lock = path.with_name(f"{path.name}.lock")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
        except OSError as exc:
            log.warning("Couldn't write a loose ref for packed branch %s: %s", name, exc)
            continue
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(f"{oid}\n")
            # Read again under the lock: git may have changed it since.
            current = _packed_branches(heads.parent.parent).get(name)
            if current == oid and not os.path.lexists(path):
                os.rename(lock, path)
        except OSError as exc:
            log.warning("Couldn't write a loose ref for packed branch %s: %s", name, exc)
        finally:
            if os.path.lexists(lock):
                os.unlink(lock)


def _other_refs(folders: list[Path], keep: set[Path]) -> list[Path] | None:
    """Every entry in ``folders`` but the turn's own refs; None past ``_REF_ENTRY_LIMIT``.

    A folder that holds one of ``folders`` deeper down is looked inside instead, so the
    turn's own folder stays writable and its neighbours don't.
    """
    found: list[Path] = []
    pending = list(folders)
    seen = 0
    while pending:
        folder = pending.pop()
        try:
            with os.scandir(folder) as entries:
                children = sorted(Path(entry.path) for entry in entries)
        except OSError:
            continue
        seen += len(children)
        if seen > _REF_ENTRY_LIMIT:
            return None
        for child in children:
            if child in keep or child in folders:
                continue
            if any(granted.is_relative_to(child) for granted in folders):
                pending.append(child)
            else:
                found.append(child)
    return found


def git_control_deny_rules(paths: Iterable[Path]) -> list[str]:
    """Edit rules for ``git_edit_protected_paths``.

    The sandbox's ``denyWrite`` covers only the shell, so the Edit and Write tools need
    these rules. Claude Code (measured with 2.1.319) also applies every Edit deny rule
    to the shell, as a read-only mount over the allowWrite ones, so no path here may
    hold a path the shell must write.
    """
    return [f"Edit({spec})" for path in paths for spec in _rule_paths(str(path))]


# Entries looked at in the shared .git folder before the Edit and Write tools are
# denied all of it.
_GIT_EDIT_ENTRY_LIMIT = 2_000


def git_edit_protected_paths(access: WorktreeGitAccess) -> list[Path]:
    """Everything in the shared ``.git`` folder the shell can't write, for Edit rules.

    Claude Code turns an Edit deny rule into a read-only mount for the shell too, so a
    rule on the whole ``.git`` folder would cover the worktree's own folder and its
    branch's ref, and every commit would fail with "Read-only file system". The rules
    name what lies around those instead: each entry of a folder on the way to a writable
    path but the one leading there (the shared ``objects`` folder among them), git's
    control files even before they exist, and the refs and admin files the shell can't
    change either (``access.protected``). Past ``_GIT_EDIT_ENTRY_LIMIT`` entries the answer is the
    whole folder, so the turn's commits fail with git's own error instead.
    """
    common = access.common_dir
    writable = [path for path in access.writable if path.is_relative_to(common)]
    found = [*(common / name for name in _GIT_CONTROL_NAMES), *access.protected]
    pending = [common]
    seen = 0
    while pending:
        folder = pending.pop()
        try:
            with os.scandir(folder) as entries:
                children = sorted(Path(entry.path) for entry in entries)
        except OSError:
            continue
        seen += len(children)
        if seen > _GIT_EDIT_ENTRY_LIMIT:
            log.warning(
                "%s holds more than %d entries on the way to a turn's own git folders, so "
                "a sandboxed turn there can't commit.",
                common,
                _GIT_EDIT_ENTRY_LIMIT,
            )
            return [common]
        for child in children:
            if any(child.is_relative_to(path) for path in writable):
                continue
            if any(path.is_relative_to(child) for path in writable):
                pending.append(child)
            else:
                found.append(child)
    return list(dict.fromkeys(found))


def repository_git_dir(root: Path) -> Path | None:
    """The shared ``.git`` folder of the repository ``root`` is in, when that repository
    lists ``root``'s checkout back. None outside a repository and in every other case.

    Git finds the shared folder by following the checkout's own ``.git`` file and any
    ``commondir`` file in the folder it names. An earlier turn can write both, so they
    alone could hand this turn another repository's ``.git``. The answer is used only
    when the checkout's ``.git`` is a real folder that is both git's folder and the
    shared one, or when git's folder is ``<shared>/worktrees/<id>`` and its ``gitdir``
    file, which git writes in the repository and a turn can't write in another one,
    names the checkout's ``.git`` file. Otherwise the reason is logged once and the
    turn gets no shared folder, so its commits fail with git's own error.
    """
    try:
        completed = run_repository_git(
            root,
            "rev-parse",
            "--path-format=absolute",
            "--show-toplevel",
            "--absolute-git-dir",
            "--git-common-dir",
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    lines = completed.stdout.splitlines()
    if completed.returncode != 0 or len(lines) != 3 or not all(lines):
        return None
    top, git_dir, common = (Path(line).resolve() for line in lines)
    reason = _unlisted_checkout(root.resolve(), top, git_dir, common)
    if reason is not None:
        _log_refused_git_dir(root, common, reason)
        return None
    return common


def _unlisted_checkout(root: Path, top: Path, git_dir: Path, common: Path) -> str | None:
    """Why ``common`` isn't the repository of the checkout at ``top``, or None when it is.

    ``top`` is the checkout folder holding ``root`` (``root`` itself unless the turn
    works in a subfolder), so the ``.git`` checked is the one git found for ``root``.
    """
    if not root.is_relative_to(top):
        return f"git names {top} as the checkout, which doesn't hold the folder"
    dot_git = top / ".git"
    if dot_git.is_symlink():
        return f"{dot_git} is a link"
    if dot_git.is_dir():
        if git_dir == common == dot_git:
            return None
        return f"{dot_git} is a folder, but git reads {git_dir}"
    if not dot_git.is_file():
        return f"{dot_git} is missing"
    if git_dir.parent != common / "worktrees":
        return f"{git_dir} isn't one of {common}'s worktree folders"
    try:
        named = (git_dir / "gitdir").read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return f"{git_dir / 'gitdir'} can't be read"
    # Git writes an absolute path; with worktree.useRelativePaths it is relative to git_dir.
    if not named or (git_dir / named).resolve() != dot_git:
        return f"{common} doesn't list {top} as one of its worktrees"
    return None


_refusals_logged: set[tuple[str, str]] = set()
_refusals_lock = threading.Lock()


def _log_refused_git_dir(root: Path, common: Path, reason: str) -> None:
    key = (str(root), reason)
    with _refusals_lock:
        if key in _refusals_logged:
            return
        _refusals_logged.add(key)
    log.warning("A sandboxed turn in %s gets no write access to %s: %s.", root, common, reason)


def _rule_paths(path: str) -> list[str]:
    """Permission rule specifiers for a path and, if it is a folder, everything in it."""
    if path.startswith("/"):
        # Permission rules write absolute paths with two slashes.
        path = "/" + path
    return [path, f"{path}/**"]


def permission_deny_rules(data_dir: Path, secret_folders: Iterable[str] = ()) -> list[str]:
    paths = [
        *secret_paths(),
        *secret_folders,
        *(str(data_dir / name) for name in data_credential_names(data_dir)),
    ]
    return [
        f"{tool}({spec})"
        for path in paths
        for spec in _rule_paths(path)
        for tool in ("Read", "Edit")
    ]


def hidden_deny_rules(folders: Iterable[str]) -> list[str]:
    """Read, Edit, Grep and Glob deny rules for folders a turn must not see at all.

    Claude Code 2.1.319 matches Grep and Glob against Read rules; the rules under their
    own names are kept for any version that matches those tools by name.
    """
    return [
        f"{tool}({spec})"
        for path in folders
        for spec in _rule_paths(path)
        for tool in ("Read", "Edit", "Grep", "Glob")
    ]


def file_read_deny_rules(files: Iterable[Path | str]) -> list[str]:
    """One Read deny rule for each file. Claude Code 2.1.319 matches Grep and Glob
    against Read rules, and a turn's Edit and Write tools can't reach outside its own
    folders anyway."""
    return [f"Read({_rule_paths(str(path))[0]})" for path in files]


def code_deny_rules(folders: Iterable[Path]) -> list[str]:
    """Edit deny rules (which cover Write too) for Raticode's own code folders.

    The sandbox's ``denyWrite`` covers the shell only; the Edit and Write tools run in
    Claude Code itself.
    """
    return [f"Edit({spec})" for folder in folders for spec in _rule_paths(str(folder))]


def credential_deny_rules(data_dir: Path) -> list[str]:
    """Read and Edit deny rules for every Raticode credential folder, for any Claude turn.

    Account folders, paired-device keys, site grants and a headless secrets folder
    (``gofer.core.agent_credentials``), including folders not made yet. Edit rules also
    cover the Write tool. Turns the user watches keep their home folder's own
    credentials; unattended turns hide those too (``permission_deny_rules``).
    """
    from gofer.core.agent_credentials import credential_folders

    return [
        f"{tool}({spec})"
        for folder in credential_folders(data_dir)
        for spec in _rule_paths(str(folder))
        for tool in ("Read", "Edit")
    ]


def _unique(paths: Iterable[Path | None]) -> list[str]:
    seen: list[str] = []
    for path in paths:
        if path is None:
            continue
        text = str(path)
        if text not in seen:
            seen.append(text)
    return seen


# Claude Code (2.1.319) keeps a project's sessions and auto-memory in
# <config folder>/projects/<project name>. The name is the project's path with every
# UTF-16 unit but an ASCII letter or digit made "-", cut at 200 with a hash after it.
_PROJECT_NAME_LIMIT = 200
# CLAUDE_CODE_PROJECT_DIR_NAME replaces that name when CLAUDE_CONFIG_DIR is set.
_PROJECT_NAME_OVERRIDE = re.compile(r"[A-Za-z0-9_-]{1,64}")
_RESERVED_NAME = re.compile(r"con|prn|aux|nul|com[0-9]|lpt[0-9]", re.IGNORECASE)
_BASE36 = "0123456789abcdefghijklmnopqrstuvwxyz"


def claude_config_dir(env: Mapping[str, str]) -> Path:
    """The folder Claude Code keeps its settings and sessions in when run with ``env``."""
    configured = env.get("CLAUDE_CONFIG_DIR")
    return Path(configured) if configured else Path.home() / ".claude"


def claude_project_name(folder: Path, env: Mapping[str, str]) -> str:
    """The name Claude Code gives ``folder``'s project under ``<config>/projects``."""
    override = env.get("CLAUDE_CODE_PROJECT_DIR_NAME") if env.get("CLAUDE_CONFIG_DIR") else None
    if (
        override
        and _PROJECT_NAME_OVERRIDE.fullmatch(override)
        and not _RESERVED_NAME.fullmatch(override)
    ):
        return override
    encoded = unicodedata.normalize("NFC", str(folder)).encode("utf-16-le", "surrogatepass")
    units = [int.from_bytes(encoded[i : i + 2], "little") for i in range(0, len(encoded), 2)]
    name = "".join(chr(u) if chr(u).isascii() and chr(u).isalnum() else "-" for u in units)
    if len(name) <= _PROJECT_NAME_LIMIT:
        return name
    # JavaScript's 32-bit string hash, written in base 36 without its sign.
    value = 0
    for unit in units:
        value = (value * 31 + unit) & 0xFFFFFFFF
    value = abs(value - (1 << 32) if value >= 1 << 31 else value)
    digits = ""
    while True:
        value, digit = divmod(value, 36)
        digits = _BASE36[digit] + digits
        if not value:
            break
    return f"{name[:_PROJECT_NAME_LIMIT]}-{digits}"


def _own_folder(base: Path, parts: Iterable[str]) -> Path | None:
    """``base`` joined with ``parts``, each made with mode 0700 when missing.

    None when one can't be made or isn't a real folder, such as a link.
    """
    folder = base
    for part in parts:
        folder = folder / part
        try:
            folder.mkdir(mode=0o700)
        except FileExistsError:
            pass
        except OSError:
            return None
        if folder.is_symlink() or not folder.is_dir():
            return None
    return folder


def _memory_project(root: Path) -> Path:
    """The folder Claude Code keys a project's auto-memory by: a worktree's main checkout."""
    common = repository_git_dir(root)
    return common.parent if common is not None and common.name == ".git" else root


def claude_saved_output_folders(
    root: Path, session_id: str | None, env: Mapping[str, str]
) -> list[Path]:
    """Folders in Claude Code's config folder a sandboxed turn's shell may read.

    Claude Code saves a Bash, WebFetch or MCP result over about 30,000 characters in
    ``<config>/projects/<project>/<session>/tool-results`` and shows the turn only a
    preview and the file's path. That folder is made here (mode 0700) for the session
    the turn runs as. The project's auto-memory folder, whose MEMORY.md Claude Code
    already puts in the prompt, is added when it is there. Settings, sign-in, hooks and
    other sessions stay hidden. ``scripts/probe-claude-saved-outputs.py`` checks this
    with a real, signed-in Claude Code turn.
    """
    config = claude_config_dir(env)
    if not config.is_absolute():
        return []
    try:
        config.mkdir(mode=0o700, exist_ok=True)
    except OSError:
        return []
    config = config.resolve()
    found: list[Path] = []
    try:
        named = session_id is not None and str(uuid.UUID(session_id)) == session_id
    except ValueError:
        named = False
    if named and session_id is not None:
        project = claude_project_name(root.resolve(), env)
        saved = _own_folder(config, ("projects", project, session_id, "tool-results"))
        if saved is not None and saved.resolve() == saved:
            found.append(saved)
    memory = config / "projects" / claude_project_name(_memory_project(root.resolve()), env)
    memory = memory / "memory"
    if memory.is_dir() and memory.resolve() == memory:
        found.append(memory)
    return found


class SandboxCantHide(ValueError):
    """A folder the sandbox must hide is one the turn must read or write, or holds one."""


def sandbox_settings(
    *,
    root: Path,
    data_dir: Path,
    read_only: bool,
    writable: Iterable[Path | None] = (),
    visible: Iterable[Path | None] = (),
    protected: Iterable[Path | None] = (),
    hidden: Iterable[Path] = (),
    hidden_files: Iterable[Path] = (),
    other_data_dirs: Iterable[Path] = (),
    claude_env: Mapping[str, str] | None = None,
    session_id: str | None = None,
) -> dict[str, Any]:
    """Claude Code settings that sandbox the shell and deny secrets to every tool.

    ``writable`` adds folders the shell may write besides the project (or none
    in a read-only turn) and Claude Code's own temp folder. ``visible`` are
    paths inside Raticode's data folder the shell still needs to read, such as
    the command-slot wrappers. ``protected`` are
    extra folders the turn may read but not change (Claude Code makes every
    ``--add-dir`` writable to the shell otherwise). ``hidden`` are folders, inside
    the turn's projects or anywhere else, that neither the shell nor any file tool may
    read or change, such as a Second Brain that keeps cloud processing off.
    ``hidden_files`` are files the shell and the Read tool can't read, such as the key
    files in the user's other projects (``agent_credentials.other_project_key_files``);
    one rule each keeps the settings short when there are hundreds.
    ``other_data_dirs`` are data folders hidden like ``data_dir``, such as the one a
    turn's account or Second Brain library is in when it isn't ``data_dir``.
    ``claude_env`` is the environment Claude Code runs with and ``session_id`` the
    session it runs as: the shell may then read that session's saved tool outputs and
    the project's auto-memory (``claude_saved_output_folders``), though the config
    folder around them stays denied, and the Read and Edit tools are denied all of it.

    Raises ``SandboxCantHide`` when a ``hidden`` folder is, holds or sits inside one the
    shell must read or write.
    """
    root = root.resolve()
    data_dir = data_dir.resolve()
    data_dirs = [data_dir]
    for folder in other_data_dirs:
        if folder.resolve() not in data_dirs:
            data_dirs.append(folder.resolve())
    private = [str(Path(path).resolve()) for path in hidden]
    key_files = _unique([Path(path) for path in hidden_files])
    # Every turn's MCP config files, with their tokens and keys; Claude Code reads its
    # own --mcp-config file itself, outside this sandbox and these rules.
    provider_configs = [str(folder / PROVIDER_CONFIGS_FOLDER) for folder in data_dirs]
    secret_folders = secrets_folders()
    writes = [Path(path).resolve() for path in writable if path is not None]
    # A denied folder also denies every folder inside it, so an extra folder
    # that holds one the turn must write, like its scratch folder, stays open.
    # A read-only project is denied regardless.
    kept = [Path(path).resolve() for path in protected if path is not None]
    still_open = [path for path in kept if any(w.is_relative_to(path) for w in writes)]
    # Raticode's own code in a folder the turn may write (a source checkout as the
    # project) stays read-only: the hook and the backend run it outside the sandbox.
    code = trusted_code.protected_code([*([] if read_only else [root]), *writes, *still_open])
    # The git settings of nested repositories already in the project stay read-only.
    # Claude Code's sandbox pins the folders above each denyWrite path in a writable
    # folder itself; a write-limited turn binds the nested .git folders (chat.py).
    nested = [] if read_only else list(nested_git_limits(root).read_only)
    deny_write = [
        *([root] if read_only else []),
        *(path for path in kept if path not in still_open),
        *code,
        *(Path(path) for path in private),
        *nested,
    ]
    # Writable folders must be readable too. A folder re-opened for reading is
    # mounted read-only over everything inside it, so a parent of a writable
    # folder is never listed; name the parts the shell reads instead.
    seen = [Path(path).resolve() for path in visible if path is not None]
    allow_read = [
        *(path for path in seen if not any(w != path and w.is_relative_to(path) for w in writes)),
        *writes,
        *([root] if any(root.is_relative_to(folder) for folder in data_dirs) else []),
        # Re-opened inside the hidden config folder, read-only, like the scratch folder
        # inside the hidden data folder.
        *(
            claude_saved_output_folders(root, session_id, claude_env)
            if claude_env is not None
            else []
        ),
    ]
    for folder in map(Path, private):
        # A folder re-opened for reading would show what is inside it again.
        if any(folder.is_relative_to(path) or path.is_relative_to(folder) for path in allow_read):
            raise SandboxCantHide(
                f"The sandbox can't hide {folder}: the turn must read or write in it"
            )
    return {
        "sandbox": {
            "enabled": True,
            # Refuse to start rather than quietly running commands unsandboxed.
            "failIfUnavailable": True,
            # A blocked command can't ask to run again outside the sandbox.
            "allowUnsandboxedCommands": False,
            "autoAllowBashIfSandboxed": True,
            "filesystem": {
                "denyRead": [
                    *secret_paths(),
                    *secret_folders,
                    *(str(folder) for folder in data_dirs),
                    # Named too, in case a folder the turn reads is inside a data folder.
                    *provider_configs,
                    *private,
                    *key_files,
                ],
                "allowRead": _unique(allow_read),
                "allowWrite": _unique(writes),
                "denyWrite": _unique(deny_write),
            },
            # Shell commands reach no host. WebFetch and WebSearch are separate
            # tools that a turn only has when its web access is on.
            "network": {"allowedDomains": [], "strictAllowlist": True},
        },
        # The sandbox doesn't cover the Read and Edit tools.
        "permissions": {
            # Without repeats: the provider-configs rules repeat their Read and Edit rules.
            "deny": _unique_rules(
                *permission_deny_rules(data_dir, secret_folders),
                *(
                    rule
                    for folder in data_dirs[1:]
                    for path in data_credential_names(folder)
                    for spec in _rule_paths(str(folder / path))
                    for rule in (f"Read({spec})", f"Edit({spec})")
                ),
                *hidden_deny_rules(provider_configs),
                *hidden_deny_rules(private),
                *file_read_deny_rules(key_files),
                *code_deny_rules(code),
                *git_control_deny_rules(nested),
            )
        },
    }


def _unique_rules(*rules: str) -> list[str]:
    return list(dict.fromkeys(rules))


def sandbox_environment(scratch: Path, *, read_only: bool) -> dict[str, str]:
    """Environment for a sandboxed turn: temp files and caches in its scratch folder.

    Claude Code keeps its own temp files in ``CLAUDE_CODE_TMPDIR``, so they go
    away with the scratch folder instead of piling up in a RAM-backed /tmp. It
    still gives sandboxed commands a short ``$TMPDIR`` of its own choosing. A
    read-only turn can't write caches into the project, so they move here too.
    """
    from gofer.core.command_slots import SANDBOX_ENV
    from gofer.ui.chat import scratch_environment

    env = {
        "CLAUDE_CODE_TMPDIR": str(scratch),
        "npm_config_cache": str(scratch / "npm-cache"),
        SANDBOX_ENV: "1",
    }
    if read_only:
        cached = scratch_environment(scratch)
        # Sandboxed commands keep the user's cache folder readable, so tools
        # such as Playwright still find what is installed there.
        cached.pop("XDG_CACHE_HOME", None)
        for name in ("TMPDIR", "TMP", "TEMP"):
            cached.pop(name, None)
        env.update(cached)
    return env


# Claude Code tells the turn a saved output's path; the Read tool is denied all of
# ~/.claude, while the shell may read this one folder (claude_saved_output_folders).
SAVED_OUTPUT_RULE = (
    "Claude Code saves a long tool output in your tool-results folder, "
    "projects/<project>/<session ID>/tool-results in ~/.claude or the account's own Claude "
    "folder, and gives you the file's path. The shell can read that folder and the "
    "project's auto-memory folder, but the Read tool can't, so read saved outputs with "
    "the shell (sed -n, grep, head)."
)


def sandbox_instructions(*, read_only: bool, scratch: Path | None) -> str:
    """What the agent should know so sandbox refusals don't look like bugs."""
    project = (
        "The project is read-only to the shell. "
        if read_only
        else "The shell can change only this task's project. "
    )
    caches = f"Test and tool caches go to a private scratch folder, {scratch}. " if scratch else ""
    return (
        "\nNobody is watching this run, so Claude Code runs your shell commands in an "
        "operating-system sandbox. Shell commands have no network access, including "
        "Raticode's own backend, and the Bash tool's allowed_domains can't widen it. "
        "Credential folders such as ~/.ssh and ~/.claude are hidden. "
        + project
        + caches
        + SAVED_OUTPUT_RULE
        + " If a command fails only because of the sandbox, say so in your result instead of "
        "working around it."
    )


def write_limit_instructions(*, read_only: bool, scratch: Path | None) -> str:
    """What an unattended turn on a provider without a sandbox should know about its limit.

    See ``credential_mask.WriteLimit``: its whole CLI runs with the disk read-only apart
    from its own folders.
    """
    project = (
        "The project is read-only to you. "
        if read_only
        else "You can change only this task's project and your own scratch and temp folders. "
    )
    caches = f"Test and tool caches go to a private scratch folder, {scratch}. " if scratch else ""
    return (
        "\nNobody is watching this run, so Raticode runs you with the rest of the disk "
        "read-only, and Raticode's credential folders are hidden, as are the SSH agent, "
        "the keyring and the desktop's message bus and display. "
        + project
        + caches
        + "If a command fails only because a folder is read-only, say so in your result "
        "instead of working around it."
    )


# Claude Code reads a project's own .claude/settings.json and settings.local.json
# unless told otherwise, and the hooks they name run outside the sandbox, so a
# cloned repository could run anything as the user. Unattended turns load only the
# user's settings and Raticode's own --settings (whose hook queues tests). That also
# drops the project's CLAUDE.md files, which project_instruction_args passes back as
# plain text. Measured with Claude Code 2.1.319: project hooks don't run, Raticode's do.
PROJECT_SETTING_SOURCES = ("--setting-sources", "user")
INSTRUCTION_FILES = ("CLAUDE.md", ".claude/CLAUDE.md")
# All instruction files together; anything past this is cut with a note.
MAX_INSTRUCTION_BYTES = 64 * 1024
# Nested CLAUDE.md files listed by path, and how much of the tree is searched for them.
MAX_NESTED_INSTRUCTIONS = 40
MAX_NESTED_DEPTH = 6
MAX_NESTED_FOLDERS = 5000
_SKIPPED_FOLDERS = frozenset(
    {"node_modules", "build", "dist", "out", "target", "venv", "__pycache__", "vendor"}
)


def _read_instruction_file(path: Path, limit: int) -> str | None:
    """The file's text, or None if it's missing, a link or not a regular file.

    A turn can write its project, so a FIFO left as CLAUDE.md is refused without waiting
    for a writer. A file over ``limit`` is still read, cut at ``limit`` with a note.
    """
    fd = open_regular(path)
    if fd is None:
        return None
    try:
        with os.fdopen(fd, "rb") as handle:
            data = handle.read(max(limit, 0) + 1)
    except OSError:
        return None
    text = data[:limit].decode("utf-8", errors="replace")
    return (
        text + "\n[Cut here: Raticode passes at most 64 KB of instructions.]"
        if len(data) > limit
        else text
    )


def _instruction_files_above(root: Path) -> list[Path]:
    """CLAUDE.md files in ``root`` and the folders above it, outermost first, below home.

    The walk stops before the home folder. ``--setting-sources user`` already loads
    ``~/.claude/CLAUDE.md``, so passing home's files as well would send them twice.
    """
    home = Path.home().resolve()
    folders: list[Path] = []
    for folder in (root, *root.parents):
        if folder == folder.parent or folder == home:
            break
        folders.append(folder)
    return [
        folder / name
        for folder in reversed(folders)
        for name in INSTRUCTION_FILES
        if (folder / name).is_file()
    ]


def _nested_instruction_files(root: Path) -> list[Path]:
    """CLAUDE.md files in folders below ``root``, skipping hidden and dependency folders."""
    found: list[Path] = []
    visited = 0
    for current, folders, files in os.walk(root):
        visited += 1
        depth = len(Path(current).relative_to(root).parts)
        folders[:] = sorted(
            name
            for name in folders
            if not name.startswith(".")
            and name not in _SKIPPED_FOLDERS
            and depth < MAX_NESTED_DEPTH
        )
        if depth and "CLAUDE.md" in files:
            found.append(Path(current) / "CLAUDE.md")
        if len(found) >= MAX_NESTED_INSTRUCTIONS or visited >= MAX_NESTED_FOLDERS:
            break
    return found


def project_instruction_args(root: Path) -> list[str]:
    """Claude Code arguments for an unattended turn: no project settings, its CLAUDE.md as text.

    ``--setting-sources user`` keeps a project's hooks, permissions and MCP servers out
    of the turn. The CLAUDE.md files Claude Code would have read in ``root`` and the
    folders above it, short of home, come back through ``--append-system-prompt``; links aren't
    followed, so a CLAUDE.md that points at a key file adds nothing. Nested CLAUDE.md
    files are listed so the agent reads the one for a folder it works in.
    """
    root = root.resolve()
    args = list(PROJECT_SETTING_SOURCES)
    blocks: list[str] = []
    remaining = MAX_INSTRUCTION_BYTES
    for path in _instruction_files_above(root):
        text = _read_instruction_file(path, remaining)
        if text is None or not text.strip():
            continue
        remaining -= len(text.encode("utf-8"))
        blocks.append(
            f"Contents of {path} (project instructions, checked into the codebase):\n\n{text}"
        )
        if remaining <= 0:
            break
    nested = _nested_instruction_files(root)
    if nested:
        listing = "\n".join(f"- {path.relative_to(root)}" for path in nested)
        blocks.append(
            "These folders have their own CLAUDE.md. Before working in one of them, read "
            f"its CLAUDE.md and follow it:\n{listing}"
        )
    if blocks:
        header = (
            "Raticode doesn't load this project's Claude Code settings in unattended turns, "
            "so the project's instruction files are given here instead."
        )
        args += ["--append-system-prompt", "\n\n".join([header, *blocks])]
    return args


# While a sandboxed command runs, Claude Code write-protects shell and tool
# settings in the folder it started in (.bashrc, .gitconfig, .mcp.json,
# .claude/settings.json and so on). bubblewrap can only mount over a path that
# exists, so for each one that is missing it leaves an empty read-only file.
# Claude Code removes them when the command ends, but not when the turn is
# stopped mid-command, and they show in the project as untracked files the
# whole time a long command runs. Measured with Claude Code 2.1.319 on Linux.
STUB_FOLDERS: tuple[str, ...] = ("", ".claude")
STUB_MODE = 0o444
# In a linked worktree the sandbox also protects files in the repository's shared
# .git folder, the worktree's own admin folder there and its branch's ref folder
# (WorktreeGitAccess.stub_folders, or a run worktree's for workflow steps), and leaves
# the same files for the ones that don't exist, such as a missing config.worktree or a
# branch deleted while the turn runs. Only their top level is looked at.
GIT_STUB_FOLDERS: tuple[str, ...] = ("",)

_stub_lock = threading.Lock()
# Sandboxed turns using each folder, and what was there before the first. A shared
# .git folder is counted on its own, as turns in other worktrees use it too.
_stub_turns: dict[tuple[Path, tuple[str, ...]], tuple[int, frozenset[str]]] = {}


@dataclass(frozen=True, slots=True)
class MountStubs:
    """The folders one sandboxed turn's mount points are looked for in."""

    root: Path
    folders: tuple[tuple[Path, tuple[str, ...]], ...]


def _stub_entries(root: Path, subfolders: Iterable[str] = STUB_FOLDERS) -> frozenset[str]:
    names: set[str] = set()
    for folder in subfolders:
        try:
            with os.scandir(root / folder) as entries:
                names.update(os.path.join(folder, entry.name) for entry in entries)
        except OSError:
            continue
    return frozenset(names)


def is_mount_stub(path: Path) -> bool:
    try:
        info = path.lstat()
    except OSError:
        return False
    return (
        stat.S_ISREG(info.st_mode) and info.st_size == 0 and stat.S_IMODE(info.st_mode) == STUB_MODE
    )


def remove_mount_stubs(
    root: Path, before: frozenset[str], subfolders: Iterable[str] = STUB_FOLDERS
) -> list[str]:
    """Delete the empty read-only files the sandbox left in ``root`` since ``before``.

    Only entries that are new, empty, regular and exactly read-only for everyone
    go, so nothing a person or agent wrote is touched. Git's own lock files are
    0666 less the umask, so this never takes one of git's either.
    """
    removed: list[str] = []
    for name in sorted(_stub_entries(root, subfolders) - before):
        path = root / name
        if not is_mount_stub(path):
            continue
        try:
            path.unlink()
        except OSError:
            continue
        removed.append(name)
    return removed


def track_mount_stubs(root: Path, git_folders: Iterable[Path] = ()) -> MountStubs:
    """Note what is in ``root`` and ``git_folders`` before a sandboxed turn starts there."""
    root = root.resolve()
    folders: list[tuple[Path, tuple[str, ...]]] = [(root, STUB_FOLDERS)]
    for folder in git_folders:
        key = (folder.resolve(), GIT_STUB_FOLDERS)
        if key[0] != root and key not in folders:
            folders.append(key)
    with _stub_lock:
        for key in folders:
            count, before = _stub_turns.get(key, (0, frozenset()))
            if count == 0:
                before = _stub_entries(*key)
            _stub_turns[key] = (count + 1, before)
    return MountStubs(root, tuple(folders))


def sandboxed_turn_in(folder: Path) -> bool:
    """Whether a sandboxed turn of this backend started in ``folder`` or inside it."""
    folder = folder.resolve()
    with _stub_lock:
        return any(root.is_relative_to(folder) for root, _ in _stub_turns)


def release_mount_stubs(stubs: MountStubs) -> list[str]:
    """Clean up each folder after the last sandboxed turn using it ends.

    While another of Raticode's sandboxed turns still uses a folder its commands
    may be using the files, so they stay until that turn ends too. Names are
    relative to the turn's folder; ones in a git folder are absolute.
    """
    removed: list[str] = []
    with _stub_lock:
        for key in stubs.folders:
            entry = _stub_turns.pop(key, None)
            if entry is None:
                continue
            count, before = entry
            if count > 1:
                _stub_turns[key] = (count - 1, before)
                continue
            folder, subfolders = key
            names = remove_mount_stubs(folder, before, subfolders)
            removed += names if folder == stubs.root else [str(folder / n) for n in names]
    return removed


# Leftover mount points the startup sweep looks for: in the shared .git folder, in
# each worktree's admin folder (.git/worktrees/<name>) and in .git/refs/heads.
# A plain checkout's missing hooks, info and gitdir are covered too (checkout_git_limits).
_SWEPT_GIT_STUBS = ("config.lock", "config.worktree", "hooks", "info", "gitdir")
_SWEPT_ADMIN_STUBS = ("commondir", "gitdir", "config.lock", "config.worktree")
# A sandboxed command still running in another Raticode may be using a newer one.
STALE_STUB_SECONDS = 3600


def sweep_git_mount_stubs(project_roots: Iterable[Path], *, now: float | None = None) -> list[Path]:
    """Delete mount points a stopped or crashed sandboxed turn left in projects' ``.git``.

    Runs when the backend starts, before any turn can be using them. Only files with
    the names the sandbox protects, empty, regular, exactly read-only for everyone and
    older than STALE_STUB_SECONDS go; each one is logged.
    """
    now = time.time() if now is None else now
    repositories: dict[Path, None] = {}
    for root in project_roots:
        common = repository_git_dir(root) if root.is_dir() else None
        if common is not None:
            repositories[common] = None
    removed: list[Path] = []
    for common in repositories:
        candidates = [common / name for name in _SWEPT_GIT_STUBS]
        try:
            with os.scandir(common / "worktrees") as entries:
                admins = [Path(e.path) for e in entries if e.is_dir(follow_symlinks=False)]
        except OSError:
            admins = []
        candidates += [admin / name for admin in sorted(admins) for name in _SWEPT_ADMIN_STUBS]
        # A branch deleted while a turn ran; a real ref file is never empty.
        try:
            with os.scandir(common / "refs" / "heads") as entries:
                candidates += sorted(
                    Path(e.path) for e in entries if e.is_file(follow_symlinks=False)
                )
        except OSError:
            pass
        for path in candidates:
            try:
                old = now - path.lstat().st_mtime > STALE_STUB_SECONDS
            except OSError:
                continue
            if not (old and is_mount_stub(path)):
                continue
            try:
                path.unlink()
            except OSError as exc:
                log.warning("Couldn't remove a sandbox mount point left at %s: %s", path, exc)
                continue
            log.info("Removed a sandbox mount point left at %s", path)
            removed.append(path)
    return removed
