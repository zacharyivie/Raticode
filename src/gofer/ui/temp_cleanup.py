"""Clear temp files that workers' commands left in RAM-backed /tmp.

Claude Code's sandbox gives every shell command ``TMPDIR=/tmp/claude-<uid>`` and
makes the rest of /tmp and /var/tmp read-only, so test runs inside a worker write
browser profiles and builds there. /tmp is often a RAM-backed tmpfs, so anything a
killed or careless run leaves behind takes memory until it is deleted. The
workers can't be given anywhere else to write without widening their sandbox, so
Raticode, which runs outside it, clears the leftovers instead.

Only the known temp roots are looked at: ``/tmp/claude-<uid>`` and the
``raticode-tests-<uid>`` folders of the test temp helper
(``frontend/electron/tests/test-tmp.cjs``) in /var/tmp and /tmp. Each top-level
entry is judged on its own, except folders that hold other runs' entries: Claude
Code's per-project folders (named after the project path, so they start with
``-``) and ``raticode-tests-<uid>``, whose entries are judged one by one instead.

An entry is removed only when all of these hold:

- this account owns it and it is on the same file system as its root;
- nothing inside it has changed for ``STALE_SECONDS`` (``PRESSURE_STALE_SECONDS``
  while the root's file system is ``PRESSURE_PERCENT`` full or the computer is short
  of memory, since a RAM-backed /tmp lives in RAM and swap), and not since a turn
  this process is still running began;
- no process refers to it by its working folder, an open file, a mapped file, its
  command line or its environment; and
- it holds no socket or pipe, unless it is ``SERVER_STALE_SECONDS`` old.

Links are removed as links and never followed, so nothing outside a root is ever
touched. The sweep runs when the backend or trigger scheduler starts, every
``SWEEP_INTERVAL_SECONDS`` after that, and shortly after a turn ends. It also
clears Rem's and workflow runs' scratch folders (:mod:`gofer.ui.scratch_cleanup`).
"""

from __future__ import annotations

import contextlib
import itertools
import os
import re
import shutil
import stat
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from gofer.utils.logging import get_logger
from gofer.utils.size_text import size_text

log = get_logger(__name__)

# Longer than a worker turn may run (two hours), so a running turn's files outlive it.
STALE_SECONDS = 3 * 60 * 60
# When the temp file system is this full, files idle for an hour go too.
PRESSURE_PERCENT = 80.0
PRESSURE_STALE_SECONDS = 60 * 60
# A folder with a socket or pipe may belong to an idle server nobody has open.
SERVER_STALE_SECONDS = 12 * 60 * 60
SWEEP_INTERVAL_SECONDS = 60 * 60
# A turn's end asks for a sweep, but a busy computer gets at most one this often.
TURN_END_SWEEP_GAP_SECONDS = 10 * 60
# Turns this old are stuck, and no longer hold back the files made after they began.
RUNNING_TURN_LIMIT_SECONDS = 12 * 60 * 60
TEST_RUNS = "raticode-tests-{uid}"
# Chat turns keep copies of changed files here, one folder per snapshot, named after
# the backend process that made it.
CHAT_SPOOLS = "raticode-chat-{uid}"
CHAT_SPOOL_PREFIX = "raticode-chat-"
_SPOOL_OWNER = re.compile(r"(\d+)-")


@dataclass(slots=True)
class TempCleanupResult:
    removed: list[Path] = field(default_factory=list)
    freed_bytes: int = 0
    kept: int = 0


@dataclass(frozen=True, slots=True)
class _Root:
    path: Path
    # True for a root whose own entries hold other runs' entries one level down.
    has_containers: bool


def temp_roots(uid: int | None = None) -> list[Path]:
    """The folders workers' temp files go to on this computer, existing or not."""
    uid = os.getuid() if uid is None else uid
    runs = TEST_RUNS.format(uid=uid)
    return [Path("/tmp") / f"claude-{uid}", Path("/var/tmp") / runs, Path("/tmp") / runs]


def clean_worker_temp(
    roots: Iterable[Path] | None = None,
    *,
    now: float | None = None,
    held: Iterable[str] | None = None,
    running_since: float | None = None,
    used_percent: Callable[[Path], float] | None = None,
    memory_short: Callable[[], str | None] | None = None,
    dry_run: bool = False,
) -> TempCleanupResult:
    """Remove stale, unused entries in the worker temp roots.

    ``held`` are the paths processes refer to (read from /proc when None).
    ``running_since`` is when the oldest turn still running began.
    ``memory_short`` says why the computer is short of memory, or None.
    """
    clock = time.time() if now is None else now
    uid = os.getuid()
    chosen = list(temp_roots(uid) if roots is None else roots)
    result = TempCleanupResult()
    opened = [(path, _open_root(path, uid)) for path in chosen]
    found = [(path, handle) for path, handle in opened if handle is not None]
    try:
        if not found:
            return result
        references = _process_references(
            [path for path, _ in found] if held is None else None, held
        )
        since = running_turns_since(clock) if running_since is None else running_since
        measure = _used_percent if used_percent is None else used_percent
        short = (_memory_short if memory_short is None else memory_short)() is not None
        for path, handle in found:
            busy = short or measure(path) >= PRESSURE_PERCENT
            limit = PRESSURE_STALE_SECONDS if busy else STALE_SECONDS
            root = _Root(path, has_containers=path.name == f"claude-{uid}")
            for unit in _units(root, handle, uid):
                _settle(unit, uid, references, clock, limit, since, dry_run, result)
    finally:
        for _, handle in found:
            _close(handle)
    if result.removed:
        log.info(
            "%s %d leftover worker temp entr%s, freeing %s",
            "Would remove" if dry_run else "Removed",
            len(result.removed),
            "y" if len(result.removed) == 1 else "ies",
            size_text(result.freed_bytes),
        )
    return result


# Chat snapshot folders ------------------------------------------------------------


def chat_spool_folder(base: Path) -> tuple[Path, str]:
    """Where a chat snapshot's folder goes, and the name it starts with.

    Snapshots normally go away with their turn, but a backend that is stopped mid-turn
    (an app restart, a crash) never removes its own, and in a RAM-backed /tmp they
    then take memory until the computer restarts. Inside this account's private
    ``raticode-chat-<uid>`` folder each one is named after its backend's process, so
    :func:`clean_chat_spools` can tell which have lost theirs. When that folder can't
    be made private, a snapshot goes straight into ``base`` as before.
    """
    uid = os.getuid() if hasattr(os, "getuid") else None
    if uid is None or not sys.platform.startswith("linux"):
        return base, CHAT_SPOOL_PREFIX
    folder = base / CHAT_SPOOLS.format(uid=uid)
    with contextlib.suppress(FileExistsError, OSError):
        folder.mkdir(mode=0o700)
    handle = _open_root(folder, uid)
    if handle is None:
        return base, CHAT_SPOOL_PREFIX
    _close(handle)
    return folder, f"{os.getpid()}-"


def clean_chat_spools(
    base: Path | None = None,
    *,
    alive: Callable[[int], bool] | None = None,
    now: float | None = None,
    held: Iterable[str] | None = None,
    running_since: float | None = None,
    dry_run: bool = False,
) -> TempCleanupResult:
    """Remove chat snapshot folders that no running backend can still use.

    In the private folder, one goes once the process named in it has exited. One
    straight in ``base``, made by an older version or when the private folder couldn't
    be made, goes by the worker temp rules instead (``STALE_SECONDS`` untouched, no
    process naming it, not newer than a running turn).
    """
    base = Path(tempfile.gettempdir()) if base is None else base
    clock = time.time() if now is None else now
    uid = os.getuid()
    alive = _process_alive if alive is None else alive
    result = TempCleanupResult()
    own_name = CHAT_SPOOLS.format(uid=uid)
    folder = _open_root(base / own_name, uid)
    if folder is not None:
        try:
            for name in _names(folder):
                match = _SPOOL_OWNER.match(name)
                if match is None:
                    result.kept += 1
                    continue
                owner = int(match.group(1))
                if owner == os.getpid() or alive(owner):
                    result.kept += 1
                    continue
                _settle(
                    _Unit(base / own_name / name, folder, name),
                    uid,
                    _References(()),
                    clock,
                    -1.0,
                    None,
                    dry_run,
                    result,
                )
        finally:
            _close(folder)
    try:
        top = os.open(base, _FOLDER_FLAGS)
    except OSError:
        top = None
    if top is not None:
        try:
            older = [
                name
                for name in _names(top)
                if name.startswith(CHAT_SPOOL_PREFIX) and name != own_name
            ]
            if older:
                references = _process_references([base] if held is None else None, held)
                since = running_turns_since(clock) if running_since is None else running_since
                for name in older:
                    _settle(
                        _Unit(base / name, top, name),
                        uid,
                        references,
                        clock,
                        STALE_SECONDS,
                        since,
                        dry_run,
                        result,
                    )
        finally:
            _close(top)
    if result.removed:
        log.info(
            "%s %d chat snapshot folder%s left by stopped backends, freeing %s",
            "Would remove" if dry_run else "Removed",
            len(result.removed),
            "" if len(result.removed) == 1 else "s",
            size_text(result.freed_bytes),
        )
    return result


def _process_alive(pid: int) -> bool:
    return Path(f"/proc/{pid}").exists()


# Running turns --------------------------------------------------------------------

_turns_lock = threading.Lock()
_turns: dict[int, float] = {}
_turn_ids = itertools.count(1)
# Each turn's own temp folder (``turn_temp_environment``), by turn.
_turn_temps: dict[int, Path] = {}


def turn_started() -> int:
    """Note that a turn began now; its files are kept until it ends."""
    with _turns_lock:
        token = next(_turn_ids)
        _turns[token] = time.time()
    return token


def turn_finished(token: int) -> None:
    """Note that a turn ended, remove its temp folder, and ask for a sweep of the rest."""
    with _turns_lock:
        _turns.pop(token, None)
        folder = _turn_temps.pop(token, None)
    if folder is not None:
        try:
            _remove_turn_temp(folder)
        except Exception:  # noqa: BLE001 - the periodic sweep tries again
            log.warning("Couldn't remove the turn temp folder %s", folder, exc_info=True)
    request_temp_cleanup()


# Turn temp folders ----------------------------------------------------------------
#
# Commands of provider turns without a sandbox of their own (Codex, Cursor, Copilot,
# OpenCode, Grok, Antigravity and unsandboxed Claude Code) used to write straight into
# /tmp, which is often RAM. Nothing cleared those files: the sweep above only knows the
# folders Claude Code's sandbox and the test helper use. Each such turn now gets a
# folder of its own on disk as TMPDIR, removed when the turn ends, on every platform.
# What a turn's leftover processes still use stays until the sweep finds it unused.

TURN_TEMPS = "raticode-turns-{user}"
_TURN_OWNER = re.compile(r"(\d+)-")


def _user_tag() -> str:
    getuid = getattr(os, "getuid", None)
    return str(getuid()) if getuid is not None else "user"


def _ram_backed(path: Path, mounts: Path = Path("/proc/mounts")) -> bool:
    """Whether ``path`` is the mount point of a RAM-backed file system (tmpfs, ramfs)."""
    try:
        text = mounts.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    kind = None
    for line in text.splitlines():
        fields = line.split()
        if len(fields) >= 3 and fields[1] == str(path):
            kind = fields[2]
    return kind in {"tmpfs", "ramfs"}


def turn_temp_base(system_temp: Path | None = None, disk_temp: Path = Path("/var/tmp")) -> Path:
    """Where turn temp folders go.

    The system temp folder (TMPDIR, or %TEMP% on Windows), except on Linux when that is
    a RAM-backed /tmp and ``disk_temp`` is usable: files there would take memory and
    swap, as on 30 Nov 2026 when worker files filled swap.
    """
    base = Path(tempfile.gettempdir()) if system_temp is None else system_temp
    if (
        sys.platform.startswith("linux")
        and base == Path("/tmp")
        and _ram_backed(base)
        and disk_temp.is_dir()
        and os.access(disk_temp, os.W_OK | os.X_OK)
    ):
        return disk_temp
    return base


def turn_temp_root(base: Path | None = None) -> Path | None:
    """This account's private folder of turn temp folders, made if needed, or None."""
    root = (turn_temp_base() if base is None else base) / TURN_TEMPS.format(user=_user_tag())
    with contextlib.suppress(FileExistsError, OSError):
        root.mkdir(mode=0o700)
    if sys.platform == "win32":
        # %TEMP% is already private to the account; Windows has no folder handles here.
        return root if root.is_dir() and not root.is_symlink() else None
    handle = _open_root(root, os.getuid())
    if handle is None:
        return None
    _close(handle)
    return root


def turn_temp_environment(token: int, base: Path | None = None) -> dict[str, str]:
    """TMPDIR, TMP and TEMP for turn ``token``: a new folder, removed when the turn ends.

    Empty when no folder could be made; the turn then uses the system temp folder.
    """
    root = turn_temp_root(base)
    if root is None:
        return {}
    try:
        folder = Path(tempfile.mkdtemp(prefix=f"{os.getpid()}-{token}-", dir=root))
    except OSError:
        return {}
    with _turns_lock:
        _turn_temps[token] = folder
    return {"TMPDIR": str(folder), "TMP": str(folder), "TEMP": str(folder)}


def _remove_turn_temp(folder: Path) -> bool:
    """Remove one turn temp folder unless a process still uses it; True once it's gone.

    On Linux a folder some process names (a server the turn left running) stays for a
    later sweep. Elsewhere no process list is read: the turn's process tree has been
    stopped, and Windows refuses to delete files still open.
    """
    if sys.platform.startswith("linux"):
        parent = _open_root(folder.parent, os.getuid())
        if parent is None:
            return False
        try:
            result = TempCleanupResult()
            references = _process_references([folder.parent], None)
            _settle(
                _Unit(folder, parent, folder.name),
                os.getuid(),
                references,
                time.time(),
                -1.0,
                None,
                False,
                result,
            )
            return bool(result.removed)
        finally:
            _close(parent)
    shutil.rmtree(folder, ignore_errors=True)
    return not folder.exists()


def clean_turn_temps(
    base: Path | None = None, *, alive: Callable[[int], bool] | None = None
) -> TempCleanupResult:
    """Remove turn temp folders whose turn has ended or whose backend has stopped.

    A folder made by a backend that is still running (another Raticode, such as a dev
    app beside the installed one) is left to that backend.
    """
    from gofer.utils.pids import pid_alive

    result = TempCleanupResult()
    root = (turn_temp_base() if base is None else base) / TURN_TEMPS.format(user=_user_tag())
    try:
        names = sorted(entry.name for entry in os.scandir(root))
    except OSError:
        return result
    alive = pid_alive if alive is None else alive
    with _turns_lock:
        running = set(_turn_temps.values())
    for name in names:
        folder = root / name
        match = _TURN_OWNER.match(name)
        owner = int(match.group(1)) if match else None
        if folder in running or (owner is not None and owner != os.getpid() and alive(owner)):
            result.kept += 1
            continue
        if _remove_turn_temp(folder):
            result.removed.append(folder)
        else:
            result.kept += 1
    if result.removed:
        log.info("Removed %d leftover turn temp folders", len(result.removed))
    return result


def running_turns_since(now: float | None = None) -> float | None:
    """When the oldest turn still running began, ignoring stuck ones."""
    clock = time.time() if now is None else now
    with _turns_lock:
        starts = [start for start in _turns.values() if clock - start < RUNNING_TURN_LIMIT_SECONDS]
    return min(starts) if starts else None


# Scheduling -----------------------------------------------------------------------

_schedule_lock = threading.Lock()
_wake: threading.Event | None = None


def start_temp_cleanup(
    data_dir: Path, *, interval: float = SWEEP_INTERVAL_SECONDS
) -> Callable[[], None]:
    """Sweep now, then every ``interval`` and after turns end. Returns a stop function."""
    global _wake
    stopped = threading.Event()
    wake = threading.Event()
    with _schedule_lock:
        _wake = wake

    def sweep() -> None:
        from gofer.ui.scratch_cleanup import clean_stale_scratch

        try:
            clean_stale_scratch(data_dir)
        except Exception:  # noqa: BLE001 - one failed sweep must not end the loop
            log.warning("Couldn't clean up leftover sandbox scratch folders", exc_info=True)
        if not os.environ.get(_agent_session_env()):
            # Every platform: a backend a worker started leaves them to the user's own.
            try:
                clean_turn_temps()
            except Exception:  # noqa: BLE001
                log.warning("Couldn't clean up leftover turn temp folders", exc_info=True)
        if sweeps_worker_temp():
            try:
                clean_worker_temp()
            except Exception:  # noqa: BLE001
                log.warning("Couldn't clean up leftover worker temp files", exc_info=True)
            try:
                clean_chat_spools()
            except Exception:  # noqa: BLE001
                log.warning("Couldn't clean up leftover chat snapshot folders", exc_info=True)

    def loop() -> None:
        while not stopped.is_set():
            # Cleared first, so a turn that ends during the sweep still wakes the next.
            wake.clear()
            sweep()
            last = time.monotonic()
            # A turn's end wakes the loop early, but sweeps stay a gap apart.
            if wake.wait(interval):
                stopped.wait(max(0.0, last + TURN_END_SWEEP_GAP_SECONDS - time.monotonic()))

    def stop() -> None:
        global _wake
        stopped.set()
        wake.set()
        with _schedule_lock:
            if _wake is wake:
                _wake = None

    threading.Thread(target=loop, name="temp-cleanup", daemon=True).start()
    return stop


def sweeps_worker_temp() -> bool:
    """Whether this process may clear the shared worker temp roots.

    A backend that a worker started, such as a test's or a dev instance's, may sit
    in the worker's sandbox, where it sees only some processes and can't tell
    which files are in use. It leaves the roots to the user's own Raticode.
    """
    from gofer.cli.client import ENV_AGENT_SESSION
    from gofer.core.command_slots import SANDBOX_ENV

    if not sys.platform.startswith("linux") or any(
        os.environ.get(name) for name in (ENV_AGENT_SESSION, SANDBOX_ENV)
    ):
        return False
    return not _inside_own_process_namespace()


def _agent_session_env() -> str:
    from gofer.cli.client import ENV_AGENT_SESSION

    return ENV_AGENT_SESSION


def _inside_own_process_namespace() -> bool:
    from gofer.core.command_slots import inside_own_process_namespace

    return inside_own_process_namespace()


def request_temp_cleanup() -> None:
    """Ask the running sweeper for a sweep soon. Does nothing when none is running."""
    with _schedule_lock:
        wake = _wake
    if wake is not None:
        wake.set()


# Judging entries ------------------------------------------------------------------


# Every folder below is reached through an open handle, never by its path again: a
# worker that can write a root could otherwise swap a folder for a link to the user's
# home between the check and the delete, and the delete would follow it. Windows has
# none of these flags but O_RDONLY; the server imports this module there too, and the
# sweep itself runs only on Linux (sweeps_worker_temp).
_FOLDER_FLAGS = (
    os.O_RDONLY
    | getattr(os, "O_DIRECTORY", 0)
    | getattr(os, "O_NOFOLLOW", 0)
    | getattr(os, "O_CLOEXEC", 0)
)


@dataclass(frozen=True, slots=True)
class _Unit:
    """One entry to judge: its path (for messages and process references), the open
    folder holding it and its name there."""

    path: Path
    parent: int
    name: str


def _open_root(path: Path, uid: int) -> int | None:
    """A handle on a root this account owns that no one else can write to, or None."""
    try:
        handle = os.open(path, _FOLDER_FLAGS)
    except OSError:
        return None
    info = os.fstat(handle)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid or info.st_mode & 0o022:
        _close(handle)
        return None
    return handle


def _open_child(parent: int, name: str) -> int | None:
    try:
        return os.open(name, _FOLDER_FLAGS, dir_fd=parent)
    except OSError:
        return None


def _close(handle: int) -> None:
    try:
        os.close(handle)
    except OSError:
        pass


def _units(root: _Root, handle: int, uid: int) -> Iterator[_Unit]:
    """The entries to judge: top-level ones, or the ones inside a container folder."""
    for name in _names(handle):
        if root.has_containers and _is_container_name(name, uid):
            inner = _open_child(handle, name)
            if inner is not None:
                try:
                    info = os.fstat(inner)
                    if stat.S_ISDIR(info.st_mode) and info.st_uid == uid:
                        for child in _names(inner):
                            yield _Unit(root.path / name / child, inner, child)
                        continue
                finally:
                    _close(inner)
        yield _Unit(root.path / name, handle, name)


def _is_container_name(name: str, uid: int) -> bool:
    return name.startswith("-") or name == TEST_RUNS.format(uid=uid)


def _names(folder: int) -> list[str]:
    try:
        with os.scandir(folder) as found:
            return sorted(entry.name for entry in found)
    except OSError:
        return []


def _settle(
    unit: _Unit,
    uid: int,
    references: _References,
    clock: float,
    limit: float,
    running_since: float | None,
    dry_run: bool,
    result: TempCleanupResult,
) -> None:
    survey = _survey(unit, uid, clock)
    if survey is None or references.holds(unit.path):
        result.kept += 1
        return
    newest, size, special, identity = survey
    age = clock - newest
    if age <= limit or (special and age <= SERVER_STALE_SECONDS):
        result.kept += 1
        return
    if running_since is not None and newest >= running_since:
        result.kept += 1
        return
    if not dry_run:
        _remove(unit, identity)
        if _lstat(unit) is not None:
            log.warning("Couldn't fully remove the worker temp entry %s", unit.path)
            result.kept += 1
            return
    result.removed.append(unit.path)
    result.freed_bytes += size


def _lstat(unit: _Unit) -> os.stat_result | None:
    try:
        return os.stat(unit.name, dir_fd=unit.parent, follow_symlinks=False)
    except OSError:
        return None


def _survey(unit: _Unit, uid: int, clock: float) -> tuple[float, int, bool, tuple[int, int]] | None:
    """Newest change, disk space, whether a socket or pipe is inside, and the entry's
    (device, inode) to check again just before it is removed.

    None means the entry must be kept: another account owns part of it, part of it
    is another file system, or it couldn't be read. A modification time in the
    future is set by hand and ignored; the change time can't be set that way.
    """
    info = _lstat(unit)
    if info is None:
        return None
    try:
        device = os.fstat(unit.parent).st_dev
    except OSError:
        return None
    if info.st_uid != uid or info.st_dev != device:
        return None
    identity = (info.st_dev, info.st_ino)
    newest = _changed(info, clock)
    size = _disk_bytes(info)
    special = stat.S_ISSOCK(info.st_mode) or stat.S_ISFIFO(info.st_mode)
    if not stat.S_ISDIR(info.st_mode):
        return newest, size, special, identity
    top = _open_child(unit.parent, unit.name)
    if top is None:
        return None
    pending = [top]
    try:
        if (os.fstat(top).st_dev, os.fstat(top).st_ino) != identity:
            return None
        while pending:
            folder = pending.pop()
            try:
                with os.scandir(folder) as found:
                    children = list(found)
            except OSError:
                return None
            try:
                for child in children:
                    try:
                        item = child.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if item.st_uid != uid or item.st_dev != device:
                        return None
                    newest = max(newest, _changed(item, clock))
                    size += _disk_bytes(item)
                    special = special or stat.S_ISSOCK(item.st_mode) or stat.S_ISFIFO(item.st_mode)
                    if stat.S_ISDIR(item.st_mode):
                        inner = _open_child(folder, child.name)
                        if inner is None:
                            return None
                        pending.append(inner)
            finally:
                _close(folder)
    finally:
        for left in pending:
            _close(left)
    return newest, size, special, identity


def _changed(info: os.stat_result, clock: float) -> float:
    return max(info.st_ctime, info.st_mtime if info.st_mtime <= clock else 0.0)


def _remove(unit: _Unit, identity: tuple[int, int]) -> None:
    """Remove the entry the survey judged, inside the folder it was found in.

    Nothing goes when the name now leads somewhere else (a folder swapped since the
    survey). A link goes as a link; what it points at stays. rmtree with ``dir_fd``
    works through open folder handles and refuses a link.
    """
    info = _lstat(unit)
    if info is None or (info.st_dev, info.st_ino) != identity:
        return
    if stat.S_ISDIR(info.st_mode):
        shutil.rmtree(unit.name, dir_fd=unit.parent, ignore_errors=True)
        return
    try:
        os.unlink(unit.name, dir_fd=unit.parent)
    except OSError:
        pass


def _disk_bytes(info: os.stat_result) -> int:
    blocks = getattr(info, "st_blocks", None)
    return blocks * 512 if isinstance(blocks, int) else info.st_size


def _memory_short() -> str | None:
    """Why the computer is short of memory: new workers wait, or it is close to running out."""
    from gofer.core.command_slots import memory_critical, swap_blocked

    return swap_blocked() or memory_critical()


def _used_percent(path: Path) -> float:
    try:
        info = os.statvfs(path)
    except OSError:
        return 0.0
    return 100 * (1 - info.f_bavail / info.f_blocks) if info.f_blocks else 0.0


# Process references ---------------------------------------------------------------


class _References:
    """Paths under the roots that some process names, to answer "is this in use?"."""

    # Characters that may end a path in command lines, environments and maps. Each
    # reference is kept both cut there and whole to the end of its line, so a name
    # that holds one of them still matches.
    _ENDS = re.compile(r"[\0\n\s\"',:;=()\[\]{}<>|&]")

    def __init__(self, texts: Iterable[str]) -> None:
        self._held: set[str] = set()
        for text in texts:
            self._held.add(text.removesuffix(" (deleted)"))

    @classmethod
    def from_proc(cls, roots: list[Path]) -> _References:
        prefixes = [f"{root}/" for root in roots]
        found: list[str] = []
        for text in _process_texts():
            for prefix in prefixes:
                start = text.find(prefix)
                while start >= 0:
                    rest = text[start:]
                    whole = rest.split("\0", 1)[0].split("\n", 1)[0]
                    found.append(whole)
                    found.append(cls._ENDS.split(rest, maxsplit=1)[0])
                    start = text.find(prefix, start + len(prefix))
        return cls(found)

    def holds(self, entry: Path) -> bool:
        name = str(entry)
        below = f"{name}/"
        return any(held == name or held.startswith(below) for held in self._held)


def _process_references(roots: list[Path] | None, held: Iterable[str] | None) -> _References:
    if held is not None:
        return _References(held)
    return _References.from_proc(roots or [])


def _process_texts() -> Iterator[str]:
    """Everything each readable process says about the files it uses."""
    try:
        processes = [entry for entry in os.scandir("/proc") if entry.name.isdigit()]
    except OSError:
        return
    for process in processes:
        base = process.path
        for link in ("cwd", "root", "exe"):
            try:
                yield os.readlink(f"{base}/{link}")
            except OSError:
                pass
        try:
            with os.scandir(f"{base}/fd") as handles:
                for handle in handles:
                    try:
                        yield os.readlink(handle.path)
                    except OSError:
                        pass
        except OSError:
            pass
        for name in ("maps", "cmdline", "environ"):
            try:
                with open(f"{base}/{name}", "rb") as file:
                    yield file.read().decode(errors="replace")
            except OSError:
                pass
