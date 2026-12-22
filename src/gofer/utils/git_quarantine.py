"""New git objects from a sandboxed turn go to a folder of its own, checked before they join.

A worktree's commits are stored in the repository's shared ``objects`` folder, which
every branch, including the landing branch, reads from. When a sandboxed turn could write
that folder, it could replace an object ``dev`` already uses with other content under the
same name, and the next checkout of ``dev`` would show it. So a worktree turn or workflow
step writes its new objects to a quarantine folder in its scratch folder instead
(``GIT_OBJECT_DIRECTORY``) and reads the shared ones as an alternate
(``GIT_ALTERNATE_OBJECT_DIRECTORIES``). The shared folder is read-only to it, so a worker
that clears both variables gets git's own write error.

Those variables would apply to every repository the turn's git touches, so reading another
repository or cloning one would fail. A ``git`` wrapper first on the turn's ``PATH``
(``wrapper_script``) keeps them only for a command whose repository is a quarantined one,
and drops them for any other repository and for ``clone`` and ``init``, which make a new one.
The wrapper lives in the data folder (``wrapper_folder``), never in the quarantine folder:
the provider process and the MCP servers and hooks it starts outside the sandbox find git
on that PATH too, so a folder the turn can write must never be on it. Each sandbox may
read the wrapper's folder but not write it.

When the turn ends, ``ObjectQuarantine.copy_back`` moves the new objects in. It
decompresses and re-hashes each loose object with the repository's object format, checks
each pack with ``git index-pack --strict`` and keeps only the index git writes for it.
It copies an object only when the shared folder lacks it, never overwrites one, logs and
drops anything that fails a check, and removes the quarantine folder.

The turn can still write its quarantine while Raticode reads it, so the folder is held
open and each folder and file in it is opened by name from its folder's handle, never
following a link (``_Folder``): a folder swapped for a link after it was listed is
refused, not followed. Each file's size is checked before it is copied, against the
limits below, so a turn can't fill the disk with one huge or sparse file.

A turn's copy-back runs in a worker thread (``copy_back_off_loop``), so a big pack's
check never holds up the backend's other requests; copy-backs into one repository take
turns (``_repositories_locked``).

Each quarantine also has a record in the data folder, outside every turn's reach, so
objects a stopped backend never copied back are recovered by ``recover_abandoned``.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import tempfile
import threading
import zlib
from collections.abc import Iterable, Iterator, Mapping
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import BinaryIO

from gofer.utils.logging import get_logger
from gofer.utils.regular_files import open_regular, read_regular

log = get_logger(__name__)

# Under a turn's scratch folder; one per turn or step, so a resumed turn gets its own.
FOLDER_PREFIX = "git-objects-"
# Under the data folder: one record per quarantine, removed once it is copied back.
RECORDS_FOLDER = "git-quarantines"
OBJECT_DIRECTORY_ENV = "GIT_OBJECT_DIRECTORY"
ALTERNATES_ENV = "GIT_ALTERNATE_OBJECT_DIRECTORIES"
ENV_NAMES = (OBJECT_DIRECTORY_ENV, ALTERNATES_ENV)
# Under RECORDS_FOLDER in the data folder: one folder per quarantine holding its wrapper.
WRAPPERS_FOLDER = "wrappers"
# Under RECORDS_FOLDER: a note for each task branch commit Raticode couldn't save, naming
# the commit, its branch and worktree, so it can be found again.
UNSAVED_FOLDER = "unsaved-commits"
# Names the wrapper's folder, kept first on PATH (command_slots.path_with_wrappers_first).
WRAPPER_ENV = "RATICODE_GIT_WRAPPER"
# The second line of every wrapper this or an earlier Raticode wrote. A wrapper never runs
# a file starting with it as git: when turns nest, two wrappers that each took the other
# for git would start each other until the turn ran out of processes. Never change it, or
# wrappers a running older backend wrote stop being recognized.
WRAPPER_MARKER = "# Raticode: this turn's new git objects go to a folder of its own, but only for"
# Commands that make a new repository, whose objects belong in its own folder.
_NEW_REPOSITORY_COMMANDS = ("clone", "init", "init-db")
# Global options that say which repository a command works in, and whether each takes
# the next argument. Others, such as --exec-path, print something and exit.
_REPOSITORY_OPTIONS = {
    "-C": True,
    "-c": True,
    "--git-dir": True,
    "--work-tree": True,
    "--config-env": True,
    "--bare": False,
}
# Options that take the next argument but don't say where the repository is.
_OTHER_VALUE_OPTIONS = ("--namespace", "--attr-source")

_ALGORITHMS = {"sha1": 40, "sha256": 64}
_OBJECT_TYPES = frozenset({b"blob", b"tree", b"commit", b"tag"})
_HEX = re.compile(r"^[0-9a-f]+$")
_CHUNK = 1 << 16
_GIT_TIMEOUT = 600
# Whether folders open by handle here (_Folder); never on Windows, which lacks O_DIRECTORY.
_BY_HANDLE = (
    hasattr(os, "O_DIRECTORY")
    and hasattr(os, "O_NOFOLLOW")
    and os.open in os.supports_dir_fd
    and os.listdir in os.supports_fd
)

# The largest loose object copied back: its compressed file, and the size its header
# gives, so inflating one stops here. Git's own core.bigFileThreshold default.
MAX_OBJECT_BYTES = 512 << 20
# The largest pack copied back. A turn's `git repack -a` packs only its own objects.
MAX_PACK_BYTES = 4 << 30
# The most one quarantine copies back into each repository, loose objects and packs.
MAX_QUARANTINE_BYTES = 8 << 30

_LOCKS_GUARD = threading.Lock()
# One per shared git folder, held while a copy-back writes there (_repositories_locked).
_REPOSITORY_LOCKS: dict[Path, threading.Lock] = {}


@dataclass(slots=True)
class CopyBackResult:
    copied: int = 0
    # Already in the shared folder, so left as it is.
    present: int = 0
    # What failed a check, as "<name>: <reason>".
    refused: list[str] = field(default_factory=list)
    branch_error: str = ""


@dataclass(frozen=True, slots=True)
class TaskBranch:
    """A private index and refs for one Codex worker.

    Git replaces a ref by renaming its lock. Allowing that in the real refs
    directory would also allow creating or replacing any future sibling. Keep
    the shared repository read-only and take just one commit ID back instead.
    The wrapper folder and the parents of the writable folders stay read-only.
    """

    worktree: Path
    admin: Path
    branch: str
    private: Path
    before: str = ""

    @property
    def ref(self) -> str:
        return f"refs/heads/{self.branch}"

    @property
    def writable(self) -> list[Path]:
        return [
            self.private / "admin",
            (self.private / self.ref).parent,
            (self.private / "logs" / self.ref).parent,
        ]

    def _git(self, *args: str, index: Path | None = None) -> str:
        from gofer.utils.process import run_repository_git

        env = _git_env()
        if index is not None:
            env["GIT_INDEX_FILE"] = str(index)
        done = run_repository_git(
            self.admin, *args, git_dir=True, timeout=30, env=env, lazy_fetch=False
        )
        if done.returncode:
            raise OSError(done.stderr.strip() or f"git {args[0]} failed")
        return done.stdout.strip()

    def prepare(self, common: Path) -> TaskBranch:
        self._git("check-ref-format", self.ref)
        before = self._git("rev-parse", "--verify", self.ref)
        for folder in self.writable:
            folder.mkdir(parents=True, exist_ok=True)
        # Keep other branches and tags readable without putting a rule for each
        # one on the command line. Git reads a loose ref before its packed copy.
        refs = self._git("for-each-ref", "--format=%(objectname) %(refname)")
        (self.private / "packed-refs").write_text(refs + "\n", encoding="utf-8")
        (self.private / self.ref).write_text(before + "\n", encoding="ascii")
        for name in ("config", "hooks", "info", "objects", "shallow"):
            if (common / name).exists():
                (self.private / name).symlink_to(common / name)
        admin = self.private / "admin"
        (admin / "commondir").write_text("..\n", encoding="ascii")
        (admin / "HEAD").write_text(f"ref: {self.ref}\n", encoding="utf-8")
        for name in ("index", "gitdir", "config.worktree"):
            source = self.admin / name
            if source.exists():
                fd = open_regular(source)
                if fd is None:
                    raise OSError(f"Cannot read {source}")
                with os.fdopen(fd, "rb") as reader, (admin / name).open("wb") as writer:
                    shutil.copyfileobj(reader, writer)
        # The turn gets these read-only (agent_sandbox.ADMIN_PROTECTED_FILES), so each
        # must be a real file: a missing one could be the worker's to create, and git
        # run outside the sandbox through the wrapper reads a planted config.worktree
        # (core.fsmonitor) once worktreeConfig is on. Some Codex versions also refuse to
        # start when one is missing.
        for name in ("commondir", "gitdir", "config.worktree"):
            os.close(os.open(admin / name, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o644))
        if (admin / "index").exists():
            # A split index names a shared part kept beside the real one, which the
            # private folder lacks. Write the copy whole; the worker's own git may
            # split it again into its private folder.
            self._git("update-index", "--no-split-index", index=admin / "index")
        return replace(self, before=before)

    def unsaved_commit(self) -> str:
        """The commit the worker left on its private branch that isn't saved yet, or "".

        Never more than an object ID's length is read, and nothing when the private
        branch is gone, such as after an earlier copy-back finished.
        """
        raw = read_regular(self.private / self.ref, len(self.before) + 1)
        tip = (raw or b"").removesuffix(b"\n").decode("ascii", "replace")
        return "" if tip == self.before else tip

    def keep_unsaved(self, note: Path, tip: str, reason: str) -> None:
        """Write ``note``, naming the commit that couldn't be saved and its worktree."""
        note.parent.mkdir(parents=True, exist_ok=True)
        note.write_text(
            json.dumps(
                {
                    "branch": self.branch,
                    "commit": tip,
                    "before": self.before,
                    "worktree": str(self.worktree),
                    "reason": reason,
                }
            ),
            encoding="utf-8",
        )

    def apply_commit(self) -> None:
        # Never run a backend git command against the worker's private metadata.
        # Refuse symbolic refs, links, missing objects and non-commits. Git checks
        # the old ID under its own lock so a concurrent update wins.
        raw = read_regular(self.private / self.ref, len(self.before) + 1)
        tip = (raw or b"").removesuffix(b"\n").decode("ascii", "replace")
        if tip == self.before:
            return
        if len(tip) != len(self.before) or not _HEX.fullmatch(tip) or not int(tip, 16):
            raise ValueError("Invalid task branch commit")
        if self._git("cat-file", "-t", tip) != "commit":
            raise ValueError("The task branch does not name a commit")
        # A valid loose commit can still name a missing parent, tree or blob.
        # Walk the new objects in the shared store, with lazy fetching disabled.
        self._git("rev-list", "--objects", "--quiet", "--missing=error", tip, f"^{self.before}")
        self._publish_task_commit(tip)

    def _publish_task_commit(self, tip: str) -> None:
        # Take Git's exclusive index lock and keep the original index there for
        # rollback. Never remove a lock that another writer acquired first.
        index = self.admin / "index"
        lock = self.admin / "index.lock"
        os.link(index, lock, follow_symlinks=False)
        installed = False
        try:
            if not stat.S_ISREG(lock.lstat().st_mode):
                raise OSError("The worktree index is not a regular file")
            if self._git("symbolic-ref", "--no-recurse", "HEAD") != self.ref:
                raise ValueError("The worktree changed branches during the turn")
            # Rebuild from the locked index, never the worker's. A two-tree
            # merge keeps unrelated staged changes and leaves worktree files alone.
            with tempfile.TemporaryDirectory(dir=self.admin) as folder:
                prepared = Path(folder) / "index"
                shutil.copyfile(lock, prepared)
                self._git("read-tree", "-i", "-m", self.before, tip, index=prepared)
                os.replace(prepared, index)
                installed = True
            self._git("update-ref", "--no-deref", "-m", "Raticode task", self.ref, tip, self.before)
        except BaseException:
            if installed:
                os.replace(lock, index)
            else:
                lock.unlink()
            raise
        else:
            lock.unlink()


@dataclass(frozen=True, slots=True)
class ObjectQuarantine:
    """One turn's object folder and the shared ``.git`` folders its objects go to."""

    folder: Path
    # Each repository's shared git folder (``git rev-parse --git-common-dir``).
    repositories: tuple[Path, ...]
    record: Path | None = None
    # The folder holding the ``git`` wrapper, put first on the turn's PATH
    # (``wrapper_folder``); None on Windows and without a data folder.
    wrapper: Path | None = None
    task: TaskBranch | None = None

    def with_task_branch(self, task: TaskBranch) -> ObjectQuarantine:
        """Route Git to the private refs only for this worktree."""
        assert self.wrapper is not None
        prepared = replace(self, task=task.prepare(self.repositories[0]))
        (self.wrapper / "git").write_text(wrapper_script(prepared, self.wrapper), encoding="utf-8")
        return prepared

    def environment(self, base: Mapping[str, str] | None = None) -> dict[str, str]:
        """Git writes new objects to the quarantine and reads the shared ones as well.

        With a wrapper, also a ``PATH`` that starts with it, built on ``base``'s (the
        environment the turn's own variables go on top of), so other repositories keep
        their own objects folder.
        """
        env = {OBJECT_DIRECTORY_ENV: str(self.folder), ALTERNATES_ENV: self._alternates()}
        if self.wrapper is not None:
            from gofer.core.command_slots import path_with_wrappers_first

            parent = dict(os.environ if base is None else base)
            # A turn started inside another worktree turn: the outer turn's wrapper goes,
            # even once its folder is gone.
            outer = parent.get(WRAPPER_ENV)
            path = os.pathsep.join(
                entry
                for entry in parent.get("PATH", "").split(os.pathsep)
                if not outer or entry != outer
            )
            env[WRAPPER_ENV] = str(self.wrapper)
            # After command slots' wrappers, none of which is git.
            env["PATH"] = path_with_wrappers_first({**parent, **env}, path)
        return env

    def _alternates(self) -> str:
        return os.pathsep.join(_alternate_entry(common / "objects") for common in self.repositories)

    def copy_back(self) -> CopyBackResult:
        """Copy the turn's new objects into each repository, then remove the folder.

        Safe to call more than once, even at once: a folder already copied back is gone.
        Blocks while another copy-back writes to one of the same repositories.
        """
        result = CopyBackResult()
        keep_folder = False
        with _repositories_locked(self.repositories):
            try:
                quarantine = _Folder.open(self.folder)
                unreadable: OSError | None = None
            except OSError as exc:
                # Gone, or not a folder: a link put in its place is never followed.
                quarantine, unreadable = None, exc
            if quarantine is not None:
                # An unexpected error leaves the folder and its record for another try.
                with quarantine:
                    for common in self.repositories:
                        _copy_into(quarantine, common, result)
                    if self.task is not None:
                        try:
                            if result.refused:
                                raise ValueError("Git objects failed verification")
                            self.task.apply_commit()
                        except (OSError, ValueError, subprocess.SubprocessError) as exc:
                            result.branch_error = str(exc)
            elif self.task is not None:
                # Leave a folder that is still there, and its record, for a later try.
                still_there = not isinstance(unreadable, FileNotFoundError)
                if self.task.unsaved_commit():
                    # The worker committed, but its objects can't be read: never take
                    # that for a folder an earlier copy-back already finished.
                    result.branch_error = (
                        f"The turn's Git objects folder couldn't be read ({unreadable})"
                    )
                    keep_folder = still_there
                elif self._unsaved_note().exists():
                    # An earlier call reported the commit; keep what it kept.
                    keep_folder = still_there
            if self.task is not None and result.branch_error:
                result.branch_error = self._keep_unsaved(result.branch_error, keep_folder)
            if not keep_folder:
                shutil.rmtree(self.folder, ignore_errors=True)
            if self.wrapper is not None:
                shutil.rmtree(self.wrapper, ignore_errors=True)
            if self.record is not None and not keep_folder:
                _unlink(self.record)
        for reason in result.refused:
            log.warning("Refused a git object from %s: %s", self.folder, reason)
        if result.copied or result.refused:
            log.info(
                "Copied %d new git object(s) from a turn into %s (%d already there, %d refused)",
                result.copied,
                ", ".join(str(common) for common in self.repositories),
                result.present,
                len(result.refused),
            )
        return result

    def _keep_unsaved(self, reason: str, kept_folder: bool) -> str:
        """``reason`` with the commit that wasn't saved and where it is noted.

        The worker's private branch goes with the wrapper folder, so its commit ID is
        noted outside it. The worktree's files are never touched.
        """
        task = self.task
        assert task is not None and self.wrapper is not None
        tip = task.unsaved_commit()
        if not tip or not _HEX.fullmatch(tip):
            return reason
        where = f" Its objects stay in {self.folder}." if kept_folder else ""
        note = self._unsaved_note()
        try:
            task.keep_unsaved(note, tip, reason)
        except OSError as exc:
            log.warning("Couldn't note the unsaved commit %s: %s", tip, exc)
            return f"{reason}. Commit {tip} for {task.branch} was not saved.{where}"
        return (
            f"{reason}. Commit {tip} for {task.branch} was not saved; it is noted in"
            f" {note}.{where} The worktree's files are unchanged."
        )

    def _unsaved_note(self) -> Path:
        """Where a commit this quarantine's task couldn't save is noted."""
        assert self.wrapper is not None
        return self.wrapper.parent.parent / UNSAVED_FOLDER / f"{self.folder.name}.json"


async def copy_back_off_loop(quarantine: ObjectQuarantine) -> CopyBackResult | None:
    """``quarantine.copy_back`` in a worker thread, so the event loop keeps serving.

    A caller cancelled while it runs still waits for it, then is cancelled: nothing reads
    the repository before the turn's objects are in it. An error is logged, and None
    returned; the quarantine's record lets the next sweep try again.
    """

    def run() -> CopyBackResult | None:
        try:
            return quarantine.copy_back()
        except Exception:  # noqa: BLE001 - the record lets the next sweep try again
            log.warning(
                "Couldn't copy back the git objects in %s", quarantine.folder, exc_info=True
            )
            return None

    copying = asyncio.ensure_future(asyncio.to_thread(run))
    cancelled = False
    while True:
        try:
            result = await asyncio.shield(copying)
            break
        except asyncio.CancelledError:
            if copying.cancelled():
                # The loop itself is shutting down.
                raise
            cancelled = True
    if cancelled:
        raise asyncio.CancelledError
    return result


@contextmanager
def _repositories_locked(commons: Iterable[Path]) -> Iterator[None]:
    """Hold each repository's copy-back lock, always in the same order."""
    with _LOCKS_GUARD:
        locks = [
            _REPOSITORY_LOCKS.setdefault(common, threading.Lock())
            for common in sorted(set(commons))
        ]
    with ExitStack() as held:
        for lock in locks:
            held.enter_context(lock)
        yield


def start(
    parent: Path, repositories: Iterable[Path], *, data_dir: Path | None = None
) -> ObjectQuarantine | None:
    """A new quarantine in ``parent`` for these shared git folders; None without any.

    With ``data_dir`` the quarantine is recorded there, for ``recover_abandoned``, and
    gets a git wrapper there too (``wrapper_folder``), outside every folder a turn writes.
    """
    commons = tuple(dict.fromkeys(Path(common).resolve() for common in repositories))
    if not commons:
        return None
    folder = Path(parent).resolve() / f"{FOLDER_PREFIX}{secrets.token_hex(8)}"
    # Git makes each object's own folder, but not the quarantine itself.
    for part in (folder / "pack", folder / "info"):
        part.mkdir(parents=True, exist_ok=True)
    record = None
    if data_dir is not None:
        record = _write_record(data_dir, folder, commons)
    quarantine = ObjectQuarantine(folder, commons, record)
    if os.name == "nt" or data_dir is None:
        # PowerShell and cmd run git.exe, never a script: every repository gets the
        # variables, as before the wrapper.
        return quarantine
    wrapper = wrapper_folder(data_dir, folder)
    wrapper.mkdir(parents=True)
    script = wrapper / "git"
    script.write_text(wrapper_script(quarantine, wrapper), encoding="utf-8")
    script.chmod(0o700)
    return ObjectQuarantine(folder, commons, record, wrapper)


def wrapper_folder(data_dir: Path, folder: Path) -> Path:
    """Where the quarantine ``folder``'s git wrapper goes: in the data folder, which no
    sandbox lets a turn write, with the quarantine's own name."""
    return Path(data_dir).resolve() / RECORDS_FOLDER / WRAPPERS_FOLDER / folder.name


def wrapper_script(quarantine: ObjectQuarantine, wrapper: Path) -> str:
    """A ``git`` that keeps the quarantine's variables only for its own repositories.

    It runs the next ``git`` on PATH. It finds the command's repository with that git's
    ``rev-parse --git-common-dir``, given the command's own ``-C``, ``--git-dir``,
    ``--work-tree``, ``--bare``, ``-c`` and ``--config-env`` options and the caller's
    ``GIT_DIR``, and compares it with each quarantined repository's shared ``.git``
    folder. When it matches, git gets the quarantine's variables, even if a worker
    cleared them. For any other repository, and for ``clone`` and ``init``, it gets
    neither. When it can't tell, such as outside any repository, the environment is left
    as it is. The positional arguments are only ever named by number in ``eval``, so no
    argument's text is run.
    """
    takes_value = [name for name, value in _REPOSITORY_OPTIONS.items() if value]
    flag_only = [name for name, value in _REPOSITORY_OPTIONS.items() if not value]
    attached = [f"{name}=*" for name in takes_value if name.startswith("--")]
    task = quarantine.task
    redirect: list[str] = []
    if task is not None:
        redirect = [
            '    admin=$(drop; eval "\\"\\$real\\" $probe rev-parse'
            ' --absolute-git-dir" 2>/dev/null)',
            f'    if [ "$admin" = {_shell_quote(str(task.admin))} ]; then',
            f"      export GIT_DIR={_shell_quote(str(task.private / 'admin'))}",
            f"      export GIT_WORK_TREE={_shell_quote(str(task.worktree))}",
            "    fi",
        ]
    lines = [
        "#!/bin/sh",
        WRAPPER_MARKER,
        "# the repositories it works in. Raticode wrote this file; it goes when the turn ends.",
        f"self={_shell_quote(str(wrapper))}",
        f"marker={_shell_quote(WRAPPER_MARKER)}",
        f"objects={_shell_quote(str(quarantine.folder))}",
        f"alternates={_shell_quote(quarantine._alternates())}",
        "real=",
        "set -f",
        "old_ifs=$IFS",
        "IFS=:",
        "for dir in $PATH; do",
        '  if [ -z "$dir" ] || [ "$dir" = "$self" ]; then continue; fi',
        # The same folder under another name would run this script again, and again.
        '  if [ "$dir/git" -ef "$self/git" ]; then continue; fi',
        '  if [ -f "$dir/git" ] && [ -x "$dir/git" ]; then',
        # Another turn's wrapper, such as the turn that started this one, would take this
        # one for git in turn. Only builtins read it, so the search starts no process.
        "    line=",
        '    if [ -r "$dir/git" ]; then',
        '      { IFS= read -r line && IFS= read -r line; } 2>/dev/null < "$dir/git"',
        "    fi",
        '    if [ "$line" = "$marker" ]; then continue; fi',
        '    real="$dir/git"',
        "    break",
        "  fi",
        "done",
        "IFS=$old_ifs",
        "set +f",
        'if [ -z "$real" ]; then',
        '  echo "git: command not found" >&2',
        "  exit 127",
        "fi",
        "probe= command= i=0",
        'while [ "$i" -lt "$#" ]; do',
        "  i=$((i + 1))",
        '  eval "arg=\\${$i}"',
        '  case "$arg" in',
        f"    {_shell_alternatives(takes_value)})",
        '      if [ "$i" -ge "$#" ]; then break; fi',
        '      probe="$probe \\"\\${$i}\\""',
        "      i=$((i + 1))",
        '      probe="$probe \\"\\${$i}\\"";;',
        f"    {_shell_alternatives(flag_only)}|{'|'.join(attached)})",
        '      probe="$probe \\"\\${$i}\\"";;',
        f"    {_shell_alternatives(_OTHER_VALUE_OPTIONS)}) i=$((i + 1));;",
        "    -*) ;;",
        "    *) command=$arg; break;;",
        "  esac",
        "done",
        "drop() { unset GIT_OBJECT_DIRECTORY GIT_ALTERNATE_OBJECT_DIRECTORIES; }",
        'case "$command" in',
        f'  {_shell_alternatives(_NEW_REPOSITORY_COMMANDS)}) drop; exec "$real" "$@";;',
        "esac",
        'common=$(drop; eval "\\"\\$real\\" $probe rev-parse --path-format=absolute'
        ' --git-common-dir" 2>/dev/null) || exec "$real" "$@"',
        'case "$common" in',
        f"  {_shell_alternatives([str(common) for common in quarantine.repositories])})",
        *redirect,
        "    GIT_OBJECT_DIRECTORY=$objects",
        "    GIT_ALTERNATE_OBJECT_DIRECTORIES=$alternates",
        "    export GIT_OBJECT_DIRECTORY GIT_ALTERNATE_OBJECT_DIRECTORIES;;",
        '  "") ;;',
        "  *) drop;;",
        "esac",
        'exec "$real" "$@"',
    ]
    return "\n".join(lines) + "\n"


def is_wrapper_folder(folder: str | os.PathLike[str]) -> bool:
    """Whether ``folder``'s ``git`` is a turn's git wrapper, this one's or another's."""
    try:
        with open(Path(folder) / "git", "rb") as script:
            head = script.read(len(WRAPPER_MARKER) * 2 + 64)
    except OSError:
        return False
    lines = head.split(b"\n")
    return len(lines) > 1 and lines[1] == WRAPPER_MARKER.encode()


def _shell_quote(value: str) -> str:
    return "'" + value.replace("'", "'\"'\"'") + "'"


def _shell_alternatives(values: Iterable[str]) -> str:
    return "|".join(_shell_quote(value) for value in values)


def without_quarantine(env: dict[str, str]) -> dict[str, str]:
    """``env`` without the quarantine's variables, for git the backend runs itself."""
    return {key: value for key, value in env.items() if key not in ENV_NAMES}


def recover_abandoned(data_dir: Path) -> int:
    """Copy back the quarantines of turns whose backend stopped before it could.

    A record whose process (by ID and start time) still runs is left for it. Returns how
    many quarantines were settled.
    """
    from gofer.utils.pids import pid_alive, process_start_token

    folder = data_dir / RECORDS_FOLDER
    try:
        records = sorted(folder.glob("*.json"))
    except OSError:
        return 0
    settled = 0
    for path in records:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            quarantine = Path(str(data["folder"]))
            commons = tuple(Path(str(common)) for common in data["repositories"])
            pid, token = data.get("pid"), data.get("started")
        except (OSError, ValueError, KeyError, TypeError):
            log.warning("Removing an unreadable git quarantine record %s", path)
            _unlink(path)
            continue
        problem = _record_problem(path, quarantine, commons)
        if problem:
            # A Codex turn may write the data folder, so a record can be planted. Copying
            # back removes the folder it names, outside every sandbox: never follow one
            # that Raticode couldn't have written.
            log.warning("Removing a git quarantine record %s that %s", path, problem)
            _unlink(path)
            continue
        if pid_alive(pid) and process_start_token(pid) == token:
            continue
        ObjectQuarantine(
            quarantine, _shared_git_folders(commons), path, wrapper_folder(data_dir, quarantine)
        ).copy_back()
        settled += 1
    return settled


# ----------------------------------------------------------------------------- records


_FOLDER_NAME = re.compile(rf"^{re.escape(FOLDER_PREFIX)}[0-9a-f]{{16}}$")


def _record_problem(record: Path, folder: Path, commons: tuple[Path, ...]) -> str | None:
    """Why a record isn't one ``start`` wrote, or None.

    ``start`` names each quarantine ``git-objects-`` and 16 hex digits, and its record
    after it, and records only shared git folders.
    """
    if not folder.is_absolute() or not _FOLDER_NAME.match(folder.name):
        return "names a folder that isn't a git objects folder"
    if record.name != f"{folder.name}.json":
        return "is named after another folder"
    if any(not common.is_absolute() for common in commons):
        return "names a repository by a relative path"
    return None


def _shared_git_folders(commons: tuple[Path, ...]) -> tuple[Path, ...]:
    """The ones still a git folder with its objects folder; a removed repository is
    skipped, and its quarantine folder is still removed."""
    return tuple(
        common for common in commons if _is_folder(common) and _is_folder(common / "objects")
    )


def _write_record(data_dir: Path, folder: Path, commons: tuple[Path, ...]) -> Path | None:
    from gofer.utils.pids import process_start_token

    records = data_dir / RECORDS_FOLDER
    path = records / f"{folder.name}.json"
    try:
        records.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {
                    "folder": str(folder),
                    "repositories": [str(common) for common in commons],
                    "pid": os.getpid(),
                    "started": process_start_token(os.getpid()),
                }
            ),
            encoding="utf-8",
        )
    except OSError as exc:
        log.warning("Couldn't record the git quarantine %s: %s", folder, exc)
        return None
    return path


def _alternate_entry(path: Path) -> str:
    """One entry of ``GIT_ALTERNATE_OBJECT_DIRECTORIES``, quoted when git needs it."""
    text = str(path)
    if os.pathsep in text or text.startswith('"'):
        return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return text


# ---------------------------------------------------------------------------- copying


class _Budget:
    """What is left of ``MAX_QUARANTINE_BYTES`` for one repository's copy-back."""

    def __init__(self) -> None:
        self.left = MAX_QUARANTINE_BYTES

    def take(self, size: int) -> str | None:
        """Why ``size`` more bytes can't be copied, or None once they are counted."""
        if size > self.left:
            return (
                "it would take the turn's new objects past the"
                f" {_size_text(MAX_QUARANTINE_BYTES)} limit for one turn"
            )
        self.left -= size
        return None


def _size_text(size: int) -> str:
    for unit, shift in (("GiB", 30), ("MiB", 20), ("KiB", 10)):
        if size >= 1 << shift and size % (1 << shift) == 0:
            return f"{size >> shift} {unit}"
    return f"{size} bytes"


def _copy_into(quarantine: _Folder, common: Path, result: CopyBackResult) -> None:
    objects = common / "objects"
    algorithm = _object_format(common)
    if algorithm is None:
        result.refused.append(f"{common}: its object format couldn't be read, so nothing is copied")
        return
    width = _ALGORITHMS[algorithm]
    budget = _Budget()
    try:
        names = quarantine.names()
    except OSError as exc:
        result.refused.append(f"{common}: the turn's objects folder couldn't be read ({exc})")
        return
    # Loose objects first: a pack's commits may name trees and blobs that are loose.
    for fan_out in names:
        if len(fan_out) != 2 or not _HEX.match(fan_out):
            continue
        try:
            folder = quarantine.folder(fan_out)
        except OSError as exc:
            result.refused.append(f"{fan_out}: {quarantine.folder_problem(fan_out, exc)}")
            continue
        with folder:
            try:
                files = folder.names()
            except OSError:
                continue
            for rest in files:
                if len(rest) == width - 2 and _HEX.match(rest):
                    _copy_loose(fan_out + rest, folder, rest, objects, algorithm, budget, result)
    if "pack" not in names:
        return
    try:
        packs = quarantine.folder("pack")
    except OSError as exc:
        result.refused.append(f"pack: {quarantine.folder_problem('pack', exc)}")
        return
    with packs:
        try:
            files = packs.names()
        except OSError:
            return
        for name in files:
            if name.endswith(".pack"):
                _copy_pack(packs, name, common, budget, result)


def _object_format(common: Path) -> str | None:
    from gofer.utils.process import run_repository_git

    try:
        done = run_repository_git(
            common,
            "rev-parse",
            "--show-object-format",
            git_dir=True,
            timeout=30,
            env=_git_env(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    value = done.stdout.strip()
    return value if done.returncode == 0 and value in _ALGORITHMS else None


def _git_env() -> dict[str, str]:
    from gofer.utils.process import build_subprocess_env

    # The backend reads the shared folder itself, never a turn's quarantine.
    return without_quarantine(build_subprocess_env())


def _copy_loose(
    name: str,
    quarantined: _Folder,
    file_name: str,
    objects: Path,
    algorithm: str,
    budget: _Budget,
    result: CopyBackResult,
) -> None:
    folder = objects / name[:2]
    target = folder / name[2:]
    if os.path.lexists(target):
        result.present += 1
        return
    try:
        source = quarantined.open_file(file_name)
    except OSError as exc:
        result.refused.append(f"{name}: {exc}")
        return
    try:
        size = os.fstat(source).st_size
        if size > MAX_OBJECT_BYTES:
            result.refused.append(
                f"{name}: its file is {_size_text(size)}, over the"
                f" {_size_text(MAX_OBJECT_BYTES)} limit for one object"
            )
            return
        if reason := budget.take(size):
            result.refused.append(f"{name}: {reason}")
            return
        _copy_loose_file(name, source, size, folder, target, algorithm, result)
    except OSError as exc:
        result.refused.append(f"{name}: {exc}")
    finally:
        os.close(source)


def _copy_loose_file(
    name: str,
    source: int,
    size: int,
    folder: Path,
    target: Path,
    algorithm: str,
    result: CopyBackResult,
) -> None:
    try:
        if folder.is_symlink():
            result.refused.append(f"{name}: {folder} is a link")
            return
        folder.mkdir(exist_ok=True)
    except OSError as exc:
        result.refused.append(f"{name}: {exc}")
        return
    # Checked as copied, in a folder only Raticode writes, so it can't change after.
    temporary = folder / f"tmp_obj_raticode_{secrets.token_hex(6)}"
    try:
        _copy_file(source, size, temporary)
        reason = _loose_object_problem(temporary, name, algorithm)
        if reason is not None:
            result.refused.append(f"{name}: {reason}")
            return
        if _place(temporary, target):
            result.copied += 1
        else:
            result.present += 1
    except OSError as exc:
        result.refused.append(f"{name}: {exc}")
    finally:
        _unlink(temporary)


def _loose_object_problem(path: Path, name: str, algorithm: str) -> str | None:
    """Why the loose object at ``path`` isn't the object ``name`` names, or None."""
    digest = hashlib.new(algorithm)
    header = b""
    size: int | None = None
    body = 0
    try:
        with path.open("rb") as handle:
            for data in _inflate(handle):
                digest.update(data)
                if size is None:
                    header += data
                    end = header.find(b"\0")
                    if end < 0:
                        if len(header) > 64:
                            return "its header is too long"
                        continue
                    kind, _, length = header[:end].partition(b" ")
                    if kind not in _OBJECT_TYPES:
                        return "it isn't a blob, tree, commit or tag"
                    if not length.isdigit() or (length.startswith(b"0") and length != b"0"):
                        return "its header gives no size"
                    size = int(length)
                    if size > MAX_OBJECT_BYTES:
                        # Inflating no further: the rest may be far larger than its file.
                        return (
                            f"its header gives {_size_text(size)}, over the"
                            f" {_size_text(MAX_OBJECT_BYTES)} limit for one object"
                        )
                    data = header[end + 1 :]
                body += len(data)
                if body > size:
                    return "it is longer than its header says"
    except (zlib.error, ValueError) as exc:
        return f"it isn't a complete compressed object ({exc})"
    if size is None:
        return "it has no header"
    if body != size:
        return "it is shorter than its header says"
    actual = digest.hexdigest()
    if actual != name:
        return f"its content is object {actual}"
    return None


def _inflate(handle: BinaryIO) -> Iterator[bytes]:
    """The decompressed bytes of a zlib stream, a piece at a time, with nothing after it."""
    stream = zlib.decompressobj()
    while not stream.eof:
        chunk = handle.read(_CHUNK)
        if not chunk:
            remaining = stream.flush()
            if remaining:
                yield remaining
            if not stream.eof:
                raise ValueError("it ends early")
            break
        while chunk and not stream.eof:
            data = stream.decompress(chunk, _CHUNK)
            if data:
                yield data
            chunk = stream.unconsumed_tail
        if stream.eof and (stream.unused_data or chunk or handle.read(1)):
            raise ValueError("it has data after its end")


def _copy_pack(
    packs: _Folder, name: str, common: Path, budget: _Budget, result: CopyBackResult
) -> None:
    """Copy one pack in after ``git index-pack --strict`` reads it and writes its index."""
    label = f"pack {name}"
    try:
        source = packs.open_file(name)
    except OSError as exc:
        result.refused.append(f"{label}: {exc}")
        return
    try:
        size = os.fstat(source).st_size
        if size > MAX_PACK_BYTES:
            result.refused.append(
                f"{label}: it is {_size_text(size)}, over the"
                f" {_size_text(MAX_PACK_BYTES)} limit for one pack"
            )
            return
        if reason := budget.take(size):
            result.refused.append(f"{label}: {reason}")
            return
        _copy_pack_file(label, source, size, common, result)
    except OSError as exc:
        result.refused.append(f"{label}: {exc}")
    finally:
        os.close(source)


def _copy_pack_file(
    label: str, source: int, size: int, common: Path, result: CopyBackResult
) -> None:
    objects = common / "objects"
    try:
        work = Path(
            # Beside the shared packs, where only Raticode writes and links can be made.
            _mkdtemp(objects)
        )
    except OSError as exc:
        result.refused.append(f"{label}: {exc}")
        return
    try:
        copy, index = work / "check.pack", work / "check.idx"
        _copy_file(source, size, copy)
        from gofer.utils.process import run_repository_git

        indexed = run_repository_git(
            common,
            "index-pack",
            "--strict",
            "--no-rev-index",
            "-o",
            str(index),
            str(copy),
            git_dir=True,
            timeout=_GIT_TIMEOUT,
            env=_git_env(),
        )
        checksum = (indexed.stdout.strip().splitlines() or [""])[-1].removeprefix("pack\t")
        if indexed.returncode != 0 or not _HEX.match(checksum):
            reason = indexed.stderr.strip().splitlines()[-1:] or ["git index-pack failed"]
            result.refused.append(f"{label}: {reason[0]}")
            return
        names = _pack_objects(common, index)
        missing = _missing_objects(common, names)
        if not missing:
            result.present += len(names)
            return
        folder = objects / "pack"
        folder.mkdir(exist_ok=True)
        target = folder / f"pack-{checksum}.pack"
        target_index = target.with_suffix(".idx")
        if os.path.lexists(target) or os.path.lexists(target_index):
            result.present += len(names)
            return
        for path in (copy, index):
            path.chmod(0o444)
        # The pack first and its index last, as git does, so no reader sees half of it.
        if not _place(copy, target):
            result.present += len(names)
            return
        try:
            indexed_in = _place(index, target_index)
        except OSError:
            _unlink(target)
            raise
        if not indexed_in:
            _unlink(target)
            result.present += len(names)
            return
        result.copied += len(missing)
        result.present += len(names) - len(missing)
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        result.refused.append(f"{label}: {exc}")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _mkdtemp(objects: Path) -> str:
    return tempfile.mkdtemp(prefix="tmp_raticode_pack_", dir=objects)


def _pack_objects(common: Path, index: Path) -> list[str]:
    from gofer.utils.process import run_repository_git

    shown = run_repository_git(
        common,
        "show-index",
        input=index.read_bytes(),
        text=False,
        git_dir=True,
        timeout=_GIT_TIMEOUT,
        env=_git_env(),
    )
    if shown.returncode != 0:
        raise ValueError("git show-index couldn't read the index git wrote")
    return [line.split()[1].decode("ascii") for line in shown.stdout.splitlines() if line.strip()]


def _missing_objects(common: Path, names: list[str]) -> list[str]:
    if not names:
        return []
    from gofer.utils.process import run_repository_git

    checked = run_repository_git(
        common,
        "cat-file",
        "--batch-check=%(objectname)",
        input="".join(f"{name}\n" for name in names),
        git_dir=True,
        timeout=_GIT_TIMEOUT,
        env=_git_env(),
    )
    if checked.returncode != 0:
        raise ValueError("git cat-file couldn't check the pack's objects")
    return [line.split()[0] for line in checked.stdout.splitlines() if line.endswith(" missing")]


# ------------------------------------------------------------------------------ files


class _Folder:
    """A folder of a turn's quarantine, held open by handle where the system allows it.

    Each folder and file in it is then opened by name from this handle without following
    a link, so a name the turn swaps for a link after it was listed is refused, never
    followed. Where folders can't be opened by handle, such as on Windows, each name is
    checked with ``lstat`` before it is opened, as before.
    """

    __slots__ = ("_fd", "path")

    def __init__(self, path: Path, fd: int | None) -> None:
        self.path = path
        self._fd = fd

    @classmethod
    def open(cls, path: Path) -> _Folder:
        if not _BY_HANDLE:
            if not _is_folder(path):
                raise NotADirectoryError(f"{path.name} isn't a folder")
            return cls(path, None)
        return cls(path, os.open(path, _folder_flags()))

    def folder(self, name: str) -> _Folder:
        if self._fd is None:
            return _Folder.open(self.path / name)
        return _Folder(self.path / name, os.open(name, _folder_flags(), dir_fd=self._fd))

    def names(self) -> list[str]:
        return sorted(os.listdir(self.path if self._fd is None else self._fd))

    def folder_problem(self, name: str, exc: OSError) -> str:
        """Why ``folder(name)`` raised ``exc``, in words."""
        try:
            if self._fd is None:
                mode = os.lstat(self.path / name).st_mode
            else:
                mode = os.stat(name, dir_fd=self._fd, follow_symlinks=False).st_mode
        except OSError:
            return str(exc)
        if stat.S_ISLNK(mode):
            return "it is a link, which is never followed"
        if not stat.S_ISDIR(mode):
            return "it isn't a folder"
        return str(exc)

    def open_file(self, name: str) -> int:
        """An open handle on the regular file ``name``, never through a link.

        It opens without waiting: a FIFO a turn left in its folder would otherwise hold
        the open until something wrote to it. Anything but a regular file raises
        OSError, so the caller refuses it.
        """
        if self._fd is None:
            handle = open_regular(self.path / name)
        else:
            handle = open_regular(name, dir_fd=self._fd)
        if handle is None:
            raise OSError(f"{name} isn't a regular file")
        return handle

    def __enter__(self) -> _Folder:
        return self

    def __exit__(self, *_exc: object) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None


def _folder_flags() -> int:
    # Read here, not at import: Windows has no O_DIRECTORY.
    return (
        os.O_RDONLY
        | os.O_DIRECTORY
        | os.O_NOFOLLOW
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )


def _copy_file(source: int, size: int, target: Path) -> None:
    """Copy the ``size`` bytes of the open regular file ``source`` to a new read-only file.

    A file that grew or shrank since its size was read raises OSError, so the caller
    refuses it: what is copied is never more than was checked against the limits.
    """
    write = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_EXCL
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    target_fd = os.open(target, write, 0o444)
    with os.fdopen(target_fd, "wb") as writer:
        left = size
        while left > 0:
            chunk = os.read(source, min(_CHUNK, left))
            if not chunk:
                break
            writer.write(chunk)
            left -= len(chunk)
        if left or os.read(source, 1):
            raise OSError("it changed while it was copied")


def _place(source: Path, target: Path) -> bool:
    """Give ``source`` the name ``target`` unless something already has it.

    Only a hard link, which fails when the name is taken: a rename would replace it.
    Where the drive has no hard links the OSError refuses the object, and it is logged.
    """
    try:
        os.link(source, target)
        return True
    except FileExistsError:
        return False


def _is_folder(path: Path) -> bool:
    try:
        return stat.S_ISDIR(os.lstat(path).st_mode)
    except OSError:
        return False


def _unlink(path: Path) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass
