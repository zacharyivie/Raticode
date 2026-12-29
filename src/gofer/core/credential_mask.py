"""Hide Raticode's credential folders from agent CLIs that run without a sandbox.

Cursor, GitHub Copilot, OpenCode, Antigravity and Grok always run their shell and file
tools with the user's full access, and so do Claude Code turns the user watches (no
Claude Code sandbox), Claude Code steps with ``sandbox: off``, and Codex with full access
or with its older sandbox settings (``codex_sandbox.legacy_reason``). ``needs_mask``
says which. On Linux Raticode starts them in a mount namespace
(bubblewrap) where every folder in ``gofer.core.agent_credentials`` is an empty,
read-only folder: the CLI and everything it runs can't read the account folders,
paired-device keys, site grants or a headless secrets folder, nor plant a file in them.
Everything else stays as it is, including the CLI's own sign-in, the network and the
project. A fresh ``/proc`` keeps ``/proc/<pid>/root`` from leading back to the real
folders through another process.

The whole CLI runs inside, so only Raticode's folders are covered, never the provider's
own credentials. A Claude Code, Codex or Grok turn that uses one of Raticode's accounts
gets that one account folder back (``account_folders``), since the CLI keeps its sign-in
and sessions there; the files in it that can make the CLI run a program (its settings,
``config.toml``, hooks and plugins) stay read-only, and missing ones are covered by empty
read-only folders and placeholder files, so the turn can't plant a hook in its own
account either. The other accounts' folders stay covered. The CLI also gets its own
folder in ``provider-configs`` back, read-only, since it reads its MCP config file there
(``gofer.core.provider_configs``). A chat turn holding a Computer grant gets that one
grant file in ``computer-grants`` back, read-only, since RT Computer Use's tool server
starts inside the mask too (``grant_files``); the other turns' grant files stay
covered. A chat turn also covers every private Second Brain
this way (``hidden``). Without bubblewrap, and on macOS and Windows, the command runs as
before; ``unavailable_reason`` says why for docs and preflight.

Unattended turns on those five providers (self-work, reviews and handed-over tasks)
also get a write limit (``WriteLimit``), like Claude Code's
sandbox: the whole disk is read-only, and only the turn's own folders are bound back
writable, namely its working folder, scratch and temp folders, the command-slot folders,
its git object quarantine, the git paths its branch needs, and the provider's own state
folders (``PROVIDER_STATE_FOLDERS``), whose program files stay read-only and whose
folders holding them can't be renamed, nor can the folders between a writable folder of
the turn's and a state folder linked into it (``_writable_ancestry``). The home
credential stores and browser profiles (``agent_credentials.secret_paths``, such as
``~/.ssh``, ``~/.config/gh`` and ``~/.mozilla/firefox``) are covered too, apart from
any inside the provider's own state folders (Grok's default sign-in). Such a turn never
runs without bubblewrap, nor when a program file is a symbolic link the turn could swap
(``linked_program_files``): ``write_limit_unavailable_reason`` says why it's refused. Nor
does one whose state folder is reached through a link in a folder the turn can write
(``write_limit``).

A read-only folder still lets a program connect to the sockets in it, so a write-limited
command also loses the user's session sockets (``SESSION_SOCKET_FOLDERS``): through the
session bus systemd starts a unit outside the sandbox and the keyring hands out secrets,
and the SSH and GPG agents and the display take requests too. An agent or bus socket
that sits directly in the home folder or ``/tmp``, whose folder can't be emptied, is
covered on its own (``session_socket_files``). MCP servers' sandbox
(``mcp_tool.bwrap_command``) covers the same folders and sockets, and so does the Codex
profile of unattended Codex turns and workflow steps (``codex_sandbox.step_denied_paths``).
Without the keyring Copilot can't read its own sign-in, so Raticode gives it one
(``keychain_sign_ins``).

Covering folders hides only the sockets Raticode knows about, so a write-limited
command, and an unattended Codex run (``host_sockets_closed``), also starts with
``socket_filter``'s system call filter: it can't make a Unix socket of its own, so it
reaches no socket file or abstract name on the computer, including one made after it
started. Pipes, connected socket pairs and the network stay as they were.

An unattended Claude Code turn with Claude Code's own sandbox on hides its files with
that sandbox, which covers each hidden file only as each shell command starts. So on
Linux the whole CLI also starts in a folder cover of the files and folders its settings
deny (``claude_files_covered``), without the socket filter, so a file replaced during a
command stays hidden from it.
"""

from __future__ import annotations

import logging
import os
import shutil
import stat
import sys
import tempfile
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from gofer.core import socket_filter
from gofer.core.agent_credentials import (
    PROVIDER_CONFIGS_FOLDER,
    XDG_DEFAULTS,
    credential_folders,
    data_secret_files,
)
from gofer.core.provider_configs import own_folders
from gofer.core.provider_groups import UNSANDBOXED_CLI_PROVIDERS

if TYPE_CHECKING:
    from gofer.ui.claude_sandbox import MountStubs

logger = logging.getLogger(__name__)

# Turned off only by the test suite, whose fake CLIs report process IDs and arguments
# that a PID namespace would change; tests of the mask itself turn it back on.
ENABLED = True
# Starts every masked command, so a command is never masked twice.
_MARKER = ("--die-with-parent", "--unshare-pid", "--dev-bind", "/", "/")
# Starts every write-limited command: the same, with the disk bound read-only.
_WRITE_LIMIT_MARKER = ("--die-with-parent", "--unshare-pid", "--ro-bind", "/", "/")
# bubblewrap stops with "Exceeded maximum number of arguments 9000" past this many
# arguments (MAX_ARGS in bubblewrap.c). It counts all of them, the command it starts and
# what ``--args`` reads included, so a cover past it is split across nested bubblewraps
# (``_boxed``).
BUBBLEWRAP_MAX_ARGS = 9000
# Room each bubblewrap of a split cover keeps for the options that start it, the later
# bubblewraps' own starts and the socket filter's ``--seccomp``.
_BOX_ROOM = 64
# Starts each bubblewrap of a split cover past the first, read from its ``--args``
# file: a box of its own inside the one before, with its own process list, so its
# command can't reach the earlier boxes' folders through their processes' /proc entries.
_LAYER_START = (*_MARKER, "--proc", "/proc")
# Opens the optional file to copy, then each later bubblewrap's ``--args`` file from fd 3,
# then starts the first bubblewrap. $0 is how many files follow. Single digits, which
# every /bin/sh takes. Only Claude Code copies a file, and never uses the socket filter
# whose loader uses 9.
LAYER_LOADER = (
    "/bin/sh",
    "-c",
    'n=$0; fd=3; while [ "$n" -gt 0 ]; do eval "exec $fd<\\"\\$1\\""; shift; '
    'fd=$((fd + 1)); n=$((n - 1)); done; exec "$@"',
)
_FIRST_LAYER_FD = 3
_MAX_LATER_LAYERS = 6
# In the name of the folder in ``provider-configs`` holding a split cover's ``--args``
# files, after this process's ID (``_layer_files``).
LAYER_FOLDER_PART = "bwrap-layers-"


def unavailable_reason(
    platform: str | None = None, which: Callable[[str], str | None] | None = None
) -> str | None:
    platform = platform or sys.platform
    which = which or shutil.which
    if not platform.startswith("linux"):
        return "Raticode can only hide its credential folders from this provider on Linux"
    if which("bwrap") is None:
        return "bubblewrap (bwrap) isn't installed"
    return None


def _bubblewrap_start(command: list[str]) -> list[str]:
    """``command`` from its first bubblewrap on, without the socket filter's loader
    (``socket_filter.LOADER``) or a split cover's (``LAYER_LOADER``) and their files."""
    part = socket_filter.bubblewrap_part(command)
    if tuple(part[: len(LAYER_LOADER)]) == LAYER_LOADER and len(part) > len(LAYER_LOADER):
        count = part[len(LAYER_LOADER)]
        if count.isdigit():
            return part[len(LAYER_LOADER) + 1 + int(count) :]
    return part


def is_masked(command: list[str]) -> bool:
    """Whether ``command`` starts bubblewrap here, after the socket filter's loader or not."""
    bwrap = _bubblewrap_start(command)
    return tuple(bwrap[1 : 1 + len(_MARKER)]) in {_MARKER, _WRITE_LIMIT_MARKER}


def _later_layer(command: list[str], bwrap: str) -> bool:
    """Whether ``command`` starts one of a split cover's later bubblewraps (``_boxed``)."""
    return (
        len(command) >= 4
        and command[0] == bwrap
        and command[1] == "--args"
        and command[2].isdigit()
        and command[3] == "--"
    )


def inner_command(command: list[str]) -> list[str]:
    """The command a masked command starts (after bubblewrap's ``--``, and after each
    later bubblewrap of a split cover), else ``command``."""
    if not is_masked(command) or "--" not in command:
        return command
    bwrap = _bubblewrap_start(command)[0]
    inner = command[command.index("--") + 1 :]
    while _later_layer(inner, bwrap):
        inner = inner[4:]
    return inner


def box_prefix(command: list[str]) -> list[str]:
    """What a masked command runs before its own command (``inner_command``): every
    bubblewrap and loader, so another command can start in the same box."""
    return command[: len(command) - len(inner_command(command))]


@dataclass(frozen=True, slots=True)
class FolderCover:
    """bubblewrap arguments that hide files by covering the folders that hold them.

    An empty read-only file bound over a hidden file holds only that file: when a program
    outside the box renames a new file into its place (an editor's save, ``npm config
    set``, a CLI refreshing its token), the box sees the new one. So each folder holding a
    hidden file gets an empty folder of the box's own (``--tmpfs``), and every other
    entry of the folder is bound back onto it; a symbolic link is made again as a link.
    A file renamed into place, or made later under a hidden name, never shows in the box.

    A mount sits on the host folder's own directory entry, and since Linux 3.18 a folder
    renamed or removed outside the box takes the mounts on it along (or detaches them),
    so a new folder made in its place would show its files. So the parent of each covered
    folder, and of each ``hidden`` folder, is covered the same way, without the covered
    folder bound back: its cover then sits on a folder of the box's own, which nothing
    outside the box can rename (``folder_cover``).

    ``arguments`` cover the folders, outer ones first; ``files`` are the hidden files
    they hide, which need no cover of their own; ``folders`` are the covered folders,
    which ``read_only_again`` makes read-only once every later mount inside them is in
    place (bubblewrap can't make a mount point in a read-only folder).

    ``blocks`` are ``arguments`` split by folder, one per covered folder in the same
    order, and ``groups`` number them: a folder covered inside another covered folder is
    never bound back there, so the two share a group and stay in one bubblewrap
    (``_boxed``), where both bind their entries back from the disk as it is outside.
    """

    arguments: tuple[str, ...] = ()
    files: tuple[Path, ...] = ()
    folders: tuple[Path, ...] = ()
    blocks: tuple[tuple[str, ...], ...] = ()
    groups: tuple[int, ...] = ()
    copied_file: Path | None = None

    def read_only_again(self) -> list[str]:
        return [arg for path in self.folders for arg in ("--remount-ro", str(path))]


_UNHELD_LOGGED: set[Path] = set()


def _log_unheld(folder: Path) -> None:
    """Note once per folder that its cover isn't held by a cover on its parent."""
    if folder in _UNHELD_LOGGED:
        return
    _UNHELD_LOGGED.add(folder)
    logger.info(
        "The cover on %s stays only while the folder does: a program outside the box "
        "that renames or replaces it shows the new folder, since its parent can't be "
        "covered too",
        folder,
    )


# What follows a file's name while a program saves it: Claude Code writes
# ``.claude.json.tmp.<pid>.<id>`` and git ``.git-credentials.lock``, then renames it over
# the file.
PENDING_SAVES = (".tmp", ".lock")


def folder_cover(
    files: Iterable[Path],
    *,
    hidden: Iterable[Path] = (),
    writable: Iterable[Path] = (),
    emptied: Iterable[Path] = (),
    shown_again: Iterable[Path] = (),
    bind: str = "--ro-bind-try",
    copy_file: Path | None = None,
    hidden_prefix: Path | None = None,
) -> FolderCover:
    """Cover the folder of each of ``files`` (``FolderCover``), grouped so each folder is
    covered once, for a box that lasts a whole turn.

    A file is left to a cover of its own when its folder is, or is inside, one of the
    ``writable`` folders, which are bound later and would show it again; when its folder
    is inside one of the ``emptied`` folders (and not inside a ``shown_again`` one in
    them), whose entries the cover would show again; when it is inside one of the
    ``hidden`` folders, whose cover hides it anyway; and when its folder is ``/`` or
    can't be listed. A file reached through a symbolic link has the link's folder and the
    real file's folder covered. ``hidden`` folders sitting in a covered folder aren't
    bound back, so the caller covers each with an empty folder later. ``bind`` binds the
    other entries back: read-only on a read-only disk, ``--bind-try`` on a writable one.
    If ``copy_file`` would be bound back, give it a private writable copy instead.
    Omit entries starting with ``hidden_prefix`` in its parent folder, independently
    of whether a file is copied. A half-written save beside a hidden file
    (``PENDING_SAVES``) is omitted too: bound back, it would show the new contents for
    the whole turn, even after the save renamed it into place.

    The parent of each covered folder and of each ``hidden`` one is covered too, unless
    it is ``/``, the home folder's parent (which holds other users' folders, and one
    emptied around the home folder), or a folder the rules above leave uncovered, or it is
    inside a ``hidden`` folder; nor for a ``hidden`` folder reached through a link, whose
    later cover follows the link. Such a cover is logged once (``_log_unheld``).
    """
    writes = [Path(os.path.realpath(path)) for path in writable if os.path.lexists(path)]
    shut = [Path(os.path.realpath(path)) for path in emptied if os.path.isdir(path)]
    shown = [Path(os.path.realpath(path)) for path in shown_again if os.path.isdir(path)]
    folders = [Path(os.path.realpath(path)) for path in hidden if os.path.isdir(path)]

    def coverable(folder: Path) -> bool:
        if folder == Path(folder.anchor) or not os.access(folder, os.R_OK | os.X_OK):
            return False
        if any(folder.is_relative_to(path) for path in writes):
            return False
        # Inside an emptied folder only through a folder shown again in it.
        return not any(
            folder.is_relative_to(path)
            and not any(
                again.is_relative_to(path) and folder.is_relative_to(again) for again in shown
            )
            for path in shut
        )

    names: dict[Path, set[str]] = {}
    covered: list[Path] = []
    for value in files:
        path = Path(os.path.abspath(value))
        if not os.path.lexists(path) or path.is_dir():
            continue
        real = Path(os.path.realpath(path))
        if any(real.is_relative_to(folder) for folder in folders):
            continue
        places = {(Path(os.path.realpath(path.parent)), path.name), (real.parent, real.name)}
        if not all(coverable(folder) for folder, _name in places):
            continue
        for folder, name in places:
            names.setdefault(folder, set()).add(name)
        covered.append(Path(value))
    home_parent = Path(os.path.realpath(Path.home())).parent

    def hold(folder: Path) -> None:
        """Cover ``folder``'s parent without ``folder`` in it, so the cover on ``folder``
        sits on the box's own folder; else log that a rename outside can undo it."""
        parent = folder.parent
        if (
            parent == folder
            or parent == home_parent
            or any(parent.is_relative_to(path) for path in folders)
            or not coverable(parent)
        ):
            _log_unheld(folder)
            return
        names.setdefault(parent, set()).add(folder.name)

    for folder in list(names):
        hold(folder)
    for value in hidden:
        path = Path(os.path.abspath(value))
        if not os.path.isdir(path):
            continue
        # Inside another hidden folder, its cover goes with that one's.
        if any(path != outer and path.is_relative_to(outer) for outer in folders):
            continue
        # A linked folder stays, so the later cover follows the link to the real one.
        if Path(os.path.realpath(path)) != path:
            _log_unheld(path)
            continue
        hold(path)
    # A covered folder in another one is made again by its own cover, never bound back,
    # so no cover sits on the host's entry for it.
    for folder in list(names):
        if folder.parent != folder and folder.parent in names:
            names[folder.parent].add(folder.name)
    blocks: list[tuple[str, ...]] = []
    order = sorted(names, key=lambda folder: (len(folder.parts), str(folder)))
    # Each folder's group is its outermost covered folder's: see FolderCover.groups.
    group: dict[Path, int] = {}
    copied_file = None
    for folder in order:
        group[folder] = group[folder.parent] if folder.parent in group else len(group)
        try:
            mode = stat.S_IMODE(folder.stat().st_mode)
            entries = sorted(os.scandir(folder), key=lambda entry: entry.name)
        except OSError as exc:
            # Nothing is bound back: the folder reads as empty, never as it was.
            logger.warning("Couldn't list %s to cover a hidden file in it: %s", folder, exc)
            mode, entries = 0o700, []
        args = ["--perms", f"{mode:04o}", "--tmpfs", str(folder)]
        copy_name = copy_file.name if copy_file and copy_file.parent == folder else None
        saves = tuple(name + ending for name in names[folder] for ending in PENDING_SAVES)
        if hidden_prefix and hidden_prefix.parent == folder:
            saves += (hidden_prefix.name,)
        for entry in entries:
            if entry.name in names[folder] or entry.name.startswith(saves):
                continue
            target = str(folder / entry.name)
            if entry.is_symlink():
                try:
                    link = os.readlink(target)
                except OSError:
                    continue
                # A target reading as an option (``--``) would end the mounts early for
                # whatever reads the command back (``inner_command``).
                if not link.startswith("-"):
                    args += ["--symlink", link, target]
            elif entry.name == copy_name and entry.is_file():
                args += ["--perms", "0600", "--file", str(_FIRST_LAYER_FD), target]
                copied_file = copy_file
            else:
                args += [bind, target, target]
        blocks.append(tuple(args))
    return FolderCover(
        tuple(arg for block in blocks for arg in block),
        tuple(covered),
        tuple(order),
        tuple(blocks),
        tuple(group[folder] for folder in order),
        copied_file,
    )


class _CoverTooLarge(OSError):
    """The mounts don't fit in the available bubblewrap layers."""


def _boxed(
    bwrap: str,
    head: list[str],
    cover: FolderCover,
    tail: list[str],
    command: list[str],
    *,
    data_dir: Path | None,
) -> list[str]:
    """``command`` started by ``bwrap`` with ``head``, ``cover``'s folders and ``tail``.

    bubblewrap refuses more than ``BUBBLEWRAP_MAX_ARGS`` arguments, and a cover binds
    back every other entry of each folder it covers, so many hidden files, as in the
    user's other projects' worktrees, can pass that. Then the same mounts are split
    across nested bubblewraps: each later one starts inside the one before, sees its
    folders as they are, and adds the next part (``_LAYER_START``), so the command sees
    every mount as one bubblewrap would make it. Each group of folders
    (``FolderCover.groups``) stays in one bubblewrap, in the cover's order, since a
    folder binds its entries back from what the bubblewrap before shows; ``tail``, the
    empty folders, files and read-only remounts after the cover, comes last. A copied
    file needs the tail in a later box even for a short cover. For a long cover the first
    bubblewrap keeps only ``head``; the parts are read with ``--args`` from files in a
    folder of ``provider-configs`` (``_layer_files``), which no turn can read or change,
    opened by ``LAYER_LOADER`` before the first bubblewrap starts, so the command line
    stays short too. Raise ``_CoverTooLarge`` if the mounts can't fit.
    """
    first = [bwrap, *_MARKER, *head]
    inputs: list[Path] = []
    copy_group = None
    if cover.copied_file is not None:
        # --file writes into the private tmpfs. In a later namespace bind that copy
        # onto itself before making its parent read-only, so in-place saves still work.
        # --bind-data would leave an unlinked inode, which can't take a nested mount.
        path = str(cover.copied_file)
        inputs.append(cover.copied_file)
        copy_group = cover.groups[cover.folders.index(cover.copied_file.parent)]
        tail = ["--bind", path, path, *tail]

    def nested(start: list[str], parts: list[list[str]]) -> list[str]:
        files = _layer_files([[*_LAYER_START, *part] for part in parts], data_dir)
        inner = list(command)
        for index in reversed(range(len(files))):
            fd = _FIRST_LAYER_FD + len(inputs) + index
            inner = [bwrap, "--args", str(fd), "--", *inner]
        sources = inputs + files
        return [
            *LAYER_LOADER,
            str(len(sources)),
            *map(str, sources),
            *start,
            "--",
            *inner,
        ]

    count = len(first) + len(cover.arguments) + len(tail) + len(command)
    if count <= BUBBLEWRAP_MAX_ARGS:
        if inputs:
            return nested([*first, *cover.arguments], [tail])
        return [*first, *cover.arguments, *tail, "--", *command]
    budget = BUBBLEWRAP_MAX_ARGS - len(command) - _BOX_ROOM - len(_LAYER_START)
    sizes: dict[int, int] = {}
    for block, group in zip(cover.blocks, cover.groups, strict=True):
        sizes[group] = sizes.get(group, 0) + len(block)
    # Every part goes in a later bubblewrap, so the command line itself stays short.
    layers: list[set[int]] = []
    room = -1
    for group, size in sizes.items():
        if size > room:
            layers.append(set())
            room = budget
        if size > room:
            break
        layers[-1].add(group)
        room -= size
    # If an earlier layer already made the copy, the last one can bind it.
    # Always reserving another box here would cost one of the six --args files.
    tail_alone = not layers or len(tail) > room or copy_group in layers[-1]
    if (
        any(size > budget for size in sizes.values())
        or len(tail) > budget
        or len(layers) + tail_alone > _MAX_LATER_LAYERS
    ):
        raise _CoverTooLarge(
            f"The folder cover needs {count} arguments and can't fit in "
            f"{_MAX_LATER_LAYERS} bubblewrap layers of {BUBBLEWRAP_MAX_ARGS} arguments each"
        )
    parts = [
        [
            arg
            for block, group in zip(cover.blocks, cover.groups, strict=True)
            if group in layer
            for arg in block
        ]
        for layer in layers
    ]
    if tail_alone:
        parts.append([])
    parts[-1] += tail
    return nested(first, parts)


def _layer_files(layers: list[list[str]], data_dir: Path | None) -> list[Path]:
    """Files holding each of ``layers``' arguments, as bubblewrap's ``--args`` reads them.

    They go in a folder of their own in ``provider-configs`` (``provider_configs``), named
    for this process and what they hold, so the same cover uses the same files again and
    the backend clears them when it next starts. Every turn's commands are kept out of
    that folder, so none can change what a later bubblewrap mounts.
    """
    import hashlib

    from gofer.core.provider_configs import configs_root, owner_only_root
    from gofer.utils.atomic_output import mkdir_without_links, replace_file

    data = [b"".join(os.fsencode(arg) + b"\0" for arg in layer) for layer in layers]
    digest = hashlib.sha256(b"\1".join(data)).hexdigest()[:24]
    root = configs_root(data_dir)
    owner_only_root(root)
    folder = root / f"{os.getpid()}-{LAYER_FOLDER_PART}{digest}"
    mkdir_without_links(folder)
    paths: list[Path] = []
    for index, content in enumerate(data):
        path = folder / f"layer-{index + 2}.args"
        try:
            current = path.read_bytes() if not path.is_symlink() else None
        except FileNotFoundError:
            current = None
        if current != content:
            replace_file(path, content)
        paths.append(path)
    return paths


def files_masked(
    command: list[str],
    files: Iterable[Path],
    *,
    writable: Iterable[Path] = (),
    platform: str | None = None,
    which: Callable[[str], str | None] | None = None,
    data_dir: Path | None = None,
) -> list[str]:
    """``command`` started with each of ``files`` hidden for the whole run.

    For a sandboxed Codex turn, whose own sandbox can deny only one file
    (``codex_sandbox.PROFILE_FILE_LIMIT``). Each file's folder is covered
    (``folder_cover``), its other entries bound back as they were, since Codex itself
    writes its sessions in the home folder and its own sandbox limits what its commands
    write; the covered folder itself is read-only. A file in one of the turn's
    ``writable`` folders, which Codex's commands may write, gets an empty read-only file
    over it instead. Without bubblewrap the files stay readable and the command runs as
    it was. A cover too long for one bubblewrap is split (``_boxed``), with its later
    parts in ``data_dir``'s ``provider-configs``.
    """
    paths = [Path(path) for path in files if os.path.lexists(path) and not Path(path).is_dir()]
    if not ENABLED or not paths or not command or is_masked(command):
        return command
    which = which or shutil.which
    reason = unavailable_reason(platform, which)
    bwrap = which("bwrap")
    if reason or bwrap is None:
        logger.warning(
            "%d credential file(s) stay readable to %s: %s", len(paths), command[0], reason
        )
        return command
    cover = folder_cover(paths, writable=writable, bind="--bind-try")
    tail: list[str] = []
    for path in paths:
        if path not in cover.files:
            tail += ["--ro-bind", os.devnull, str(path)]
    tail += cover.read_only_again()
    return _boxed(bwrap, ["--proc", "/proc"], cover, tail, command, data_dir=data_dir)


# Files and folders in a kept account folder that name programs the CLI starts: Claude
# Code's settings (hooks) and plugins, Codex's config.toml (notify, MCP servers) and hooks.
# Codex's rules folder holds command rules, whose allow decisions loosen what later runs
# ask before doing. Claude Code's .claude.json can't be read-only (the CLI rewrites it on
# every run), so its MCP servers are ignored instead: see strict_mcp_args.
PROGRAM_FILES = (
    "settings.json",
    "settings.local.json",
    "plugins",
    "config.toml",
    "hooks.json",
    "rules",
    # Codex loads $CODEX_HOME/.env into its own environment, which reaches the MCP
    # servers and notify programs it starts outside its sandbox.
    ".env",
)
# What else in a kept Grok account folder starts programs or loosens what Grok asks
# before running one: hooks and their path list, policy and sandbox files, folder
# trust (which turns on a project's hooks), plugins, workflows (JavaScript), language
# servers, the pager and status line commands, and the agent binaries in bin.
GROK_PROGRAM_FILES = (
    "hooks",
    "hooks-paths",
    "disabled-hooks",
    "managed_config.toml",
    "requirements.toml",
    "sandbox.toml",
    "trusted_folders.toml",
    "installed-plugins",
    "plugin-data",
    "bundled",
    "bundles",
    "workflows",
    "lsp.json",
    "pager.toml",
    "statusline.sh",
    "bin",
)
# Grok loads its global rules from these in ~/.grok (and from its rules folder, already
# a program folder above), in every later session. A Raticode Grok account keeps its
# own: a turn on one may change its instructions, as a Claude Code or Codex one may.
GROK_INSTRUCTION_FILES = (
    "AGENTS.md",
    "Agents.md",
    "AGENT.md",
    "CLAUDE.md",
    "Claude.md",
    "CLAUDE.local.md",
)
# Environment variables naming the account folder a CLI uses.
ACCOUNT_FOLDER_ENV = ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "GROK_HOME")


def account_folders(env: dict[str, str] | None) -> list[Path]:
    """The account folders a CLI's environment names, which its own process needs."""
    return [Path(env[name]) for name in ACCOUNT_FOLDER_ENV if env and env.get(name)]


STRICT_MCP = "--strict-mcp-config"


def raticode_claude_account(env: dict[str, str] | None) -> Path | None:
    """The Raticode Claude Code account folder ``env`` runs as, or None."""
    from gofer.core.provider_accounts import ACCOUNTS_FOLDER_SUFFIX

    value = (env or {}).get("CLAUDE_CONFIG_DIR")
    if not value:
        return None
    folder = Path(value)
    return folder if folder.parent.name == "claude" + ACCOUNTS_FOLDER_SUFFIX else None


def strict_mcp_args(command: list[str], env: dict[str, str] | None) -> list[str]:
    """``command`` with ``--strict-mcp-config`` when it runs as a Raticode Claude account.

    The account's ``.claude.json`` stays writable to the turn, since Claude Code rewrites
    it on every run, and ``claude mcp add`` from a turn's shell writes a server there that
    a later run of the account would start outside Claude Code's sandbox. With this flag
    Claude Code starts only the servers Raticode passes in ``--mcp-config``, and none from
    the account's settings, ``.claude.json`` or a project's ``.mcp.json``.
    """
    if raticode_claude_account(env) is None or STRICT_MCP in command:
        return command
    return [*command, STRICT_MCP]


def _create_empty(path: Path, text: str) -> None:
    """Create the owner-only file ``path`` holding ``text``, unless something is there."""
    if os.path.lexists(path):
        return
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
    except OSError:
        pass


def _program_files(folder: Path) -> tuple[list[Path], list[Path]]:
    """The kept account's program files, and the missing ones a placeholder covers.

    A missing program file is one the turn's own shell could create, and a later run of
    the account would load it. So a Claude Code account gets an empty settings.json, a
    Grok account an empty config.toml, and a Codex account an empty config.toml and an
    empty .env, kept on disk. Each missing program folder is made empty, and each other
    missing program file is returned second: the mask covers it with a read-only
    placeholder for the turn (``placeholders_cleared`` removes the empty file bubblewrap
    leaves there).
    """
    from gofer.core.provider_accounts import ACCOUNTS_FOLDER_SUFFIX
    from gofer.ui.claude_sandbox import is_mount_stub

    claude = folder.parent.name == "claude" + ACCOUNTS_FOLDER_SUFFIX
    grok = folder.parent.name == "grok" + ACCOUNTS_FOLDER_SUFFIX
    codex = folder.parent.name == "codex" + ACCOUNTS_FOLDER_SUFFIX
    if claude:
        _create_empty(folder / "settings.json", "{}\n")
    elif grok:
        _create_empty(folder / "config.toml", "")
    elif codex:
        _create_empty(folder / "config.toml", "")
        _create_empty(folder / ".env", "")
    names: tuple[str, ...] = PROGRAM_FILES
    if grok:
        names = (*PROGRAM_FILES, *GROK_PROGRAM_FILES)
    present: list[Path] = []
    missing: list[Path] = []
    for name in names:
        path = folder / name
        if _stale_stub(path):
            path.unlink(missing_ok=True)
        if name in _PROGRAM_FOLDERS:
            if not os.path.lexists(path):
                try:
                    os.mkdir(path, 0o700)
                except OSError:
                    continue
            present.append(path)
        elif os.path.lexists(path) and not is_mount_stub(path):
            present.append(path)
        else:
            # Missing, or the empty file another run of the account's mask left.
            missing.append(path)
    return present, missing


def _hidden_paths(hidden: Iterable[Path], covered: list[Path]) -> list[Path]:
    """The existing ``hidden`` folders and files that no covered folder (or earlier one) holds.

    A path inside a folder already covered is gone anyway, and bubblewrap couldn't mount
    over it once the outer folder is read-only.
    """
    found: list[Path] = []
    outer = [Path(os.path.realpath(path)) for path in covered]
    for value in hidden:
        path = Path(value)
        if not path.exists():
            continue
        real = Path(os.path.realpath(path))
        if any(real.is_relative_to(folder) for folder in outer):
            continue
        found.append(path)
        outer.append(real)
    return found


def mask_arguments(
    folders: Iterable[Path],
    keep: Iterable[Path] = (),
    hidden: Iterable[Path] = (),
    shown: Iterable[Path] = (),
    grant_files: Iterable[Path] = (),
) -> list[str]:
    """bubblewrap arguments that cover each existing folder with an empty read-only one.

    A file is covered with an empty read-only file instead. Each ``keep`` folder inside
    a covered folder is bound back, with its program files read-only and each missing
    one covered by a read-only placeholder (``_program_files``). The placeholders come
    from a folder in the covered folder, which the command can't see. Each ``shown``
    folder inside a covered folder is bound back read-only, such as the command's own
    provider config folder (``provider_configs.own_folders``). Each of ``grant_files``
    that sits directly in a covered folder is bound back read-only on its own, such as
    the turn's RT Computer Use grant (``computer_tools.turn_grant_files``); the folder's
    other files stay hidden. Only a regular file counts, never a link. ``hidden`` are
    more folders and files to cover, such as private Second Brains
    (``chat._private_brains_in_turn``) or a write-limited turn's home credential stores
    (``WriteLimit.hidden``); unlike credential folders, a missing one is never created.
    """
    from gofer.core.codex_sandbox import existing_denied

    kept = [Path(os.path.abspath(path)) for path in keep if Path(path).is_dir()]
    readable = [Path(os.path.abspath(path)) for path in shown if Path(path).is_dir()]
    # Neither the file nor its folder may be a link: one could lead into another covered
    # folder, such as paired-device keys.
    granted = [
        Path(os.path.abspath(path))
        for path in grant_files
        if os.path.isfile(path)
        and not os.path.islink(path)
        and not os.path.islink(os.path.dirname(os.path.abspath(path)))
    ]
    args: list[str] = ["--proc", "/proc"]
    covered = existing_denied(folders)
    for path in [*covered, *_hidden_paths(hidden, covered)]:
        if not path.is_dir():
            args += ["--ro-bind", os.devnull, str(path)]
            continue
        args += ["--tmpfs", str(path)]
        for folder in kept:
            for variant in dict.fromkeys((folder, folder.resolve())):
                if variant != path and variant.is_relative_to(path):
                    args += ["--bind", str(variant), str(variant)]
                    present, missing = _program_files(variant)
                    for item in present:
                        args += ["--ro-bind", str(item), str(item)]
                    for item in missing:
                        source = _stub_source(path / STUB_SOURCE_FOLDER, item.suffix)
                        args += ["--ro-bind", str(source), str(item)]
        for folder in readable:
            for variant in dict.fromkeys((folder, folder.resolve())):
                if variant != path and variant.is_relative_to(path):
                    args += ["--ro-bind", str(variant), str(variant)]
        for file in granted:
            for variant in dict.fromkeys((file, file.resolve())):
                if variant.parent == path:
                    args += ["--ro-bind", str(variant), str(variant)]
        args += ["--remount-ro", str(path)]
    return args


def placeholder_folders(command: list[str]) -> list[Path]:
    """The folders a masked ``command``'s bubblewrap leaves empty placeholder files in.

    Each read-only placeholder (``STUB_SOURCE_FOLDER``) covering a missing program file
    needs a file to mount over, so bubblewrap makes an empty one that stays after the
    command ends.
    """
    if not is_masked(command):
        return []
    mounts = command[: command.index("--")] if "--" in command else command
    found: list[Path] = []
    for index, arg in enumerate(mounts[:-2]):
        if arg == "--ro-bind" and Path(mounts[index + 1]).parent.name == STUB_SOURCE_FOLDER:
            found.append(Path(mounts[index + 2]).parent)
    return list(dict.fromkeys(found))


@contextmanager
def placeholders_cleared(command: list[str]) -> Iterator[None]:
    """Run ``command`` in this block; its placeholders go once the last run using them ends.

    ``claude_sandbox.track_mount_stubs`` notes what each folder held before, so only new
    empty read-only files go, and none while another run still uses the folder.
    """
    stubs = track_placeholders(placeholder_folders(command))
    try:
        yield
    finally:
        release_placeholders(stubs)


def track_placeholders(folders: Iterable[Path]) -> list[MountStubs]:
    """Note what each folder holds before a run may leave placeholders in it.

    Each folder is tracked on its own, the same way by every run, so one run's end never
    takes a placeholder another run's bubblewrap still mounts over.
    """
    from gofer.ui.claude_sandbox import track_mount_stubs

    return [track_mount_stubs(folder) for folder in folders]


def release_placeholders(stubs: Iterable[MountStubs]) -> None:
    """Remove the placeholders of ``track_placeholders`` once no run uses their folder."""
    from gofer.ui.claude_sandbox import release_mount_stubs

    for entry in stubs:
        release_mount_stubs(entry)


def _claude_sandbox_settings(command: list[str]) -> dict[str, object] | None:
    """The ``--settings`` of a Claude Code command that turn on Claude Code's own sandbox.

    The settings are inline JSON, or a file when they were too long for one argument
    (``chat.INLINE_SETTINGS_LIMIT``). None when no settings turn the sandbox on.
    """
    import json

    for index, arg in enumerate(command[:-1]):
        if arg != "--settings":
            continue
        raw = command[index + 1]
        if not raw.lstrip().startswith("{"):
            try:
                raw = Path(raw).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
        try:
            settings = json.loads(raw)
        except ValueError:
            continue
        if isinstance(settings, dict) and (settings.get("sandbox") or {}).get("enabled") is True:
            return settings
    return None


def _claude_sandboxed(command: list[str]) -> bool:
    """Whether a Claude Code command turns on Claude Code's own sandbox (``--settings``)."""
    return _claude_sandbox_settings(command) is not None


# Logged once per backend: why unattended Claude Code turns run without the folder cover.
_CLAUDE_COVER_SKIP_LOGGED: list[str] = []


def _log_claude_cover_skipped(reason: str) -> None:
    if _CLAUDE_COVER_SKIP_LOGGED:
        return
    _CLAUDE_COVER_SKIP_LOGGED.append(reason)
    logger.warning(
        "Unattended Claude Code turns run without Raticode's folder cover, so a command "
        "already running can read a hidden file replaced during it: %s",
        reason,
    )


_NESTED_PROBE_ERRORS: dict[str, str | None] = {}


def nested_bubblewrap_error(bwrap: str, layers: int = 1) -> str | None:
    """Why Claude Code's sandbox couldn't start inside Raticode's box here, or None.

    Runs a bubblewrap inside one started like ``files_masked``'s, once per backend:
    Claude Code builds a bubblewrap box for each shell command, and a computer that
    refuses one inside another would stop every such turn. ``layers`` is how many
    nested bubblewraps Raticode's box takes when its cover is split (``_boxed``).
    """
    import subprocess

    key = bwrap if layers == 1 else f"{bwrap}\0{layers}"
    if key in _NESTED_PROBE_ERRORS:
        return _NESTED_PROBE_ERRORS[key]
    probe = [
        bwrap,
        *_MARKER,
        "--proc",
        "/proc",
        "--",
        *(arg for _ in range(layers - 1) for arg in (bwrap, *_LAYER_START, "--")),
        bwrap,
        "--ro-bind",
        "/",
        "/",
        "--dev",
        "/dev",
        "--unshare-pid",
        "--unshare-net",
        "--proc",
        "/proc",
        "true",
    ]
    error: str | None = None
    try:
        result = subprocess.run(probe, capture_output=True, text=True, timeout=15, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        error = f"bubblewrap couldn't start: {exc}"
    else:
        if result.returncode != 0:
            detail = result.stderr.strip()[:300] or f"exit code {result.returncode}"
            error = f"bubblewrap couldn't start: {detail}"
    _NESTED_PROBE_ERRORS[key] = error
    return error


def _expanded(value: str, home: Path) -> Path | None:
    """A settings path as an absolute path, or None for a pattern."""
    if any(char in value for char in "*?["):
        return None
    if value == "~" or value.startswith("~/"):
        value = str(home) + value[1:]
    return Path(os.path.abspath(value)) if os.path.isabs(value) else None


def _string_list(value: object) -> list[str]:
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _hook_paths(settings: Mapping[str, object]) -> list[Path]:
    """The absolute paths in the hook commands of ``settings`` (the command-slot hook)."""
    import shlex

    found: list[Path] = []

    def walk(value: object) -> None:
        if isinstance(value, dict):
            command = value.get("command")
            if isinstance(command, str):
                try:
                    words = shlex.split(command)
                except ValueError:
                    words = command.split()
                found.extend(Path(word) for word in words if os.path.isabs(word))
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(settings.get("hooks"))
    return found


@dataclass(frozen=True, slots=True)
class ClaudeCoverPlan:
    """What an unattended Claude Code turn's folder cover hides (``claude_files_covered``).

    ``files`` and ``folders`` are the hidden files and folders of its settings' denyRead
    list; ``writable`` are the folders nothing inside of is covered, since the CLI or its
    commands write or read there.
    """

    files: tuple[Path, ...] = ()
    folders: tuple[Path, ...] = ()
    writable: tuple[Path, ...] = ()


def claude_cover_plan(
    settings: Mapping[str, object],
    command: list[str],
    *,
    env: Mapping[str, str] | None = None,
    cwd: Path | None = None,
) -> ClaudeCoverPlan:
    """Which of a sandboxed Claude Code turn's denied paths the folder cover hides.

    Each existing file and folder in its settings' ``denyRead`` list, apart from the
    files the CLI itself needs (``~/.claude.json``, ``~/.claude`` and the turn's
    ``CLAUDE_CONFIG_DIR``) and a denied folder holding a path the turn reads or writes,
    such as Raticode's data folder with the turn's scratch folder and own MCP config
    file in it, or Claude Code's temp folders. Claude Code's sandbox goes on hiding
    what is inside those for each command, as it hides every denied path.
    """
    environ = {**os.environ, **(env or {})}
    home = Path(environ.get("HOME") or Path.home())
    sandbox = settings.get("sandbox")
    filesystem = sandbox.get("filesystem") if isinstance(sandbox, dict) else None
    filesystem = filesystem if isinstance(filesystem, dict) else {}

    def paths(name: str) -> list[Path]:
        found = (_expanded(value, home) for value in _string_list(filesystem.get(name)))
        return [path for path in found if path is not None]

    kept = [home / ".claude.json", home / ".claude"]
    if environ.get("CLAUDE_CONFIG_DIR"):
        kept.append(Path(os.path.abspath(environ["CLAUDE_CONFIG_DIR"])))
    # The turn's own temp folders (its scratch folder); /tmp itself is never covered.
    temp = [
        Path(os.path.abspath(value))
        for name in ("CLAUDE_CODE_TMPDIR", "TMPDIR")
        if (value := (env or {}).get(name))
    ]
    writes = [*paths("allowWrite"), Path(os.path.abspath(cwd or Path.cwd())), *temp]
    arguments = [Path(arg) for arg in command if os.path.isabs(arg) and os.path.lexists(arg)]
    needed = [
        *paths("allowRead"),
        *writes,
        *kept,
        *arguments,
        *_hook_paths(settings),
    ]
    needed_variants = {
        variant for path in needed for variant in (path, Path(os.path.realpath(path)))
    }

    def holds_needed(folder: Path) -> bool:
        real = Path(os.path.realpath(folder))
        return any(
            path.is_relative_to(folder) or path.is_relative_to(real) for path in needed_variants
        )

    kept_variants = {variant for path in kept for variant in (path, Path(os.path.realpath(path)))}
    temp_roots = {Path("/tmp"), Path("/var/tmp"), Path(os.path.realpath(tempfile.gettempdir()))}
    files: list[Path] = []
    folders: list[Path] = []
    left: list[Path] = []
    for path in paths("denyRead"):
        if not os.path.lexists(path):
            continue
        real = Path(os.path.realpath(path))
        if any(v.is_relative_to(k) for v in (path, real) for k in kept_variants):
            continue
        # A cover on a temp root (a hidden file's folder, or the folder holding that)
        # would freeze what Claude Code makes in it.
        near = {path.parent, path.parent.parent, real.parent, real.parent.parent}
        if os.path.isdir(path):
            if holds_needed(path):
                left.append(path)
            elif not ({path.parent, real.parent} & temp_roots):
                folders.append(path)
        elif path not in needed_variants and not (near & temp_roots):
            files.append(path)
    writable = [
        *(path for path in writes if os.path.isdir(path)),
        *(path for path in kept if os.path.isdir(path)),
        *left,
    ]
    return ClaudeCoverPlan(
        tuple(dict.fromkeys(files)),
        tuple(dict.fromkeys(folders)),
        tuple(dict.fromkeys(writable)),
    )


def claude_files_covered(
    command: list[str],
    *,
    env: Mapping[str, str] | None = None,
    cwd: Path | None = None,
    platform: str | None = None,
    which: Callable[[str], str | None] | None = None,
    data_dir: Path | None = None,
) -> list[str]:
    """An unattended Claude Code turn, with its sandbox on, started in a folder cover.

    Claude Code's sandbox builds a new bubblewrap box for each shell command and mounts
    an empty file over each hidden file as that command starts, so a command already
    running when a program outside renames a new file into place reads the new one. So
    the whole CLI starts in Raticode's bubblewrap, where the folder holding each hidden
    file and folder of its settings (``claude_cover_plan``) is covered (``folder_cover``,
    with its parent-folder hold), every other entry bound back writable, as for Codex
    (``files_masked``), since Claude Code's sandbox already limits what its commands
    write, and each hidden folder is an empty read-only folder. The CLI's own
    ``~/.claude`` and account folder stay as they are. A covered home gets a private
    copy of ``.claude.json``. Binding the original pins its inode: once another process
    replaces it, the next command can't mount /dev/null on the now unlinked file.
    Claude Code's sandbox and permission rules run inside unchanged, and no socket
    filter is loaded, since Claude Code's sandbox reaches the network through sockets of
    its own. A watched turn (no sandbox in its settings) is left alone. On macOS
    Seatbelt checks each access by its path, so a replaced file stays hidden there.
    Where bubblewrap can't start, or can't start Claude Code's box inside it, the turn
    runs as before, and that is logged once. A cover too long for one bubblewrap is
    split (``_boxed``), with its later parts in ``data_dir``'s ``provider-configs``.
    """
    if not ENABLED or not command or is_masked(command):
        return command
    settings = _claude_sandbox_settings(command)
    if settings is None:
        return command
    platform = platform or sys.platform
    if not platform.startswith("linux"):
        return command
    which = which or shutil.which
    bwrap = which("bwrap")
    if bwrap is None:
        _log_claude_cover_skipped("bubblewrap (bwrap) isn't installed")
        return command
    error = nested_bubblewrap_error(bwrap)
    if error is not None:
        _log_claude_cover_skipped(error)
        return command
    plan = claude_cover_plan(settings, command, env=env, cwd=cwd)
    if not plan.files and not plan.folders:
        return command
    folders = _hidden_paths(plan.folders, [])
    home = Path((env or {}).get("HOME") or Path.home()).resolve()
    tail: list[str] = []
    for folder in folders:
        tail += ["--tmpfs", str(folder)]
    for folder in folders:
        tail += ["--remount-ro", str(folder)]
    # If the extra namespace for a writable copy isn't available, retain the
    # original folder cover wherever it worked before.
    for copy_file in (home / ".claude.json", None):
        cover = folder_cover(
            plan.files,
            hidden=folders,
            writable=plan.writable,
            bind="--bind-try",
            copy_file=copy_file,
            # Temporary saves can contain credentials even when we bind the original.
            hidden_prefix=home / ".claude.json.tmp.",
        )
        try:
            boxed = _boxed(
                bwrap,
                ["--proc", "/proc"],
                cover,
                tail + cover.read_only_again(),
                command,
                data_dir=data_dir,
            )
        except _CoverTooLarge as exc:
            if cover.copied_file is None:
                raise
            logger.warning("Can't fit a private copy of ~/.claude.json: %s", exc)
            continue
        layers = 1 + boxed[: len(boxed) - len(command)].count("--args")
        if layers == 1 or (error := nested_bubblewrap_error(bwrap, layers)) is None:
            return boxed
        if cover.copied_file is None:
            _log_claude_cover_skipped(error)
            break
        logger.warning("Can't isolate ~/.claude.json in an extra bubblewrap: %s", error)
    return command


def needs_mask(provider: str, command: list[str]) -> bool:
    """Whether this provider command runs its tools without a sandbox that hides the folders.

    Codex with Raticode's permission profile and Claude Code with its sandbox on already
    hide them, and this mask isn't needed around them; their hidden files get a folder
    cover instead (``files_masked``, ``claude_files_covered``).
    """
    if provider == "codex":
        from gofer.core.codex_sandbox import is_guarded

        return not is_guarded(command)
    if provider == "claude_code":
        return not _claude_sandboxed(command)
    return provider in UNSANDBOXED_PROVIDERS


UNSANDBOXED_PROVIDERS = UNSANDBOXED_CLI_PROVIDERS


def mask_unsandboxed(
    provider: str,
    command: list[str],
    *,
    env: dict[str, str] | None = None,
    data_dir: Path | None = None,
    check: list[str] | None = None,
    hidden: Iterable[Path] = (),
    grant_files: Iterable[Path] = (),
) -> list[str]:
    """``command`` masked when ``needs_mask`` says so for ``check`` (default ``command``)."""
    if not needs_mask(provider, check if check is not None else command):
        return command
    return masked_command(
        command,
        data_dir=data_dir,
        keep=account_folders(env),
        hidden=hidden,
        grant_files=grant_files,
    )


def masked_command(
    command: list[str],
    *,
    data_dir: Path | None = None,
    keep: Iterable[Path] = (),
    hidden: Iterable[Path] = (),
    write_limit: WriteLimit | None = None,
    platform: str | None = None,
    which: Callable[[str], str | None] | None = None,
    grant_files: Iterable[Path] = (),
) -> list[str]:
    """``command`` started so it can't see Raticode's credential folders, where possible.

    ``hidden`` folders are covered the same way (``mask_arguments``). ``grant_files``
    are the turn's own grant files, bound back read-only one by one, since the tool
    servers the CLI starts run inside the mask too. With
    ``write_limit`` the disk is read-only too, apart from the limit's folders, and the
    command can't reach the computer's Unix sockets (``socket_filter``); such a command
    never runs without both (``WriteLimitUnavailable``).
    """
    if not ENABLED or not command or is_masked(command):
        return command
    which = which or shutil.which
    reason = unavailable_reason(platform, which)
    bwrap = which("bwrap")
    if write_limit is not None:
        reason = write_limit_unavailable_reason(platform, which) or reason
    if reason or bwrap is None:
        if write_limit is not None:
            raise WriteLimitUnavailable(str(reason))
        logger.warning("Credential folders stay visible to %s: %s", command[0], reason)
        return command
    folders = credential_folders(data_dir)
    cover = FolderCover()
    if write_limit is not None:
        # A hidden file's folder is covered, so a file renamed into its place during the
        # turn stays hidden too; the others are covered one by one with the folders.
        hidden = list(hidden)
        cover = hidden_file_cover(write_limit, [*folders, *hidden])
        hidden = [*hidden, *(path for path in write_limit.hidden if path not in cover.files)]
    # The CLI reads its own provider config file, the one its command names.
    configs = [path for path in folders if path.name == PROVIDER_CONFIGS_FOLDER]
    mounts = mask_arguments(folders, keep, hidden, own_folders(command, configs), grant_files)
    if write_limit is None:
        return [bwrap, *_MARKER, *mounts, "--", *command]
    # The credential folders are covered last, so no writable folder shows one again;
    # then the emptied and covered folders turn read-only, with every mount inside them
    # in place.
    read_only_again = [
        arg for path in _emptied_folders(write_limit) for arg in ("--remount-ro", str(path))
    ]
    limited = [
        bwrap,
        *_WRITE_LIMIT_MARKER,
        *write_limit_arguments(write_limit, cover),
        *mounts,
        *read_only_again,
        *cover.read_only_again(),
        "--",
        *command,
    ]
    try:
        return socket_filter.loaded(limited, data_dir=data_dir)
    except socket_filter.Unavailable as exc:
        raise WriteLimitUnavailable(str(exc)) from None


def host_sockets_unavailable_reason(
    platform: str | None = None, which: Callable[[str], str | None] | None = None
) -> str | None:
    """Why an unattended Codex run can't be kept from the computer's Unix sockets, or None."""
    platform = platform or sys.platform
    which = which or shutil.which
    if not platform.startswith("linux"):
        return None
    if which("bwrap") is None:
        return (
            "Raticode keeps unattended Codex runs away from your computer's Unix sockets "
            "with bubblewrap (bwrap), which isn't installed. Install it with your package "
            "manager, for example `sudo apt install bubblewrap`."
        )
    return socket_filter.unavailable_reason()


def host_sockets_closed(
    command: list[str],
    *,
    data_dir: Path | None = None,
    platform: str | None = None,
    which: Callable[[str], str | None] | None = None,
) -> list[str]:
    """``command``, an unattended Codex run, kept from the computer's Unix sockets.

    It starts inside bubblewrap with the socket filter loaded (``socket_filter``): the
    bubblewrap that already covers files for it (``files_masked``), else one that
    changes nothing else. Codex's own sandbox runs inside, as with ``files_masked``.
    Only on Linux, where Codex's profile can't stop a connection to a socket it can
    read. Raises ``socket_filter.Unavailable`` when the filter can't be loaded.
    """
    if not ENABLED or not command or socket_filter.is_loaded(command):
        return command
    platform = platform or sys.platform
    if not platform.startswith("linux"):
        return command
    which = which or shutil.which
    reason = host_sockets_unavailable_reason(platform, which)
    bwrap = which("bwrap")
    if reason or bwrap is None:
        raise socket_filter.Unavailable(reason or "bubblewrap (bwrap) isn't installed")
    if not is_masked(command):
        command = [bwrap, *_MARKER, "--proc", "/proc", "--", *command]
    return socket_filter.loaded(command, data_dir=data_dir)


# Write limits ------------------------------------------------------------------------


class WriteLimitUnavailable(OSError):
    """A write-limited turn can't start: bubblewrap can't run here, or a program file of
    the provider's is a symbolic link (``linked_program_files``), or the way to its
    state folder passes through a link the turn could swap (``_writable_ancestry``)."""


def write_limit_unavailable_reason(
    platform: str | None = None,
    which: Callable[[str], str | None] | None = None,
    *,
    provider: str | None = None,
    data_dir: Path | None = None,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> str | None:
    """Why an unattended turn on a provider without a sandbox can't run here, or None.

    With ``provider``, also when one of its program files is a symbolic link
    (``linked_program_files``); ``data_dir``, ``env`` and ``home`` are ``write_limit``'s.
    """
    platform = platform or sys.platform
    which = which or shutil.which
    if not platform.startswith("linux"):
        return (
            "Raticode keeps unattended Cursor, Copilot, OpenCode, Antigravity and Grok turns "
            "to their own folders with bubblewrap, which runs only on Linux. Use Claude Code "
            "or Codex for unattended work on this computer."
        )
    if which("bwrap") is None:
        return (
            "Raticode keeps unattended Cursor, Copilot, OpenCode, Antigravity and Grok turns "
            "to their own folders with bubblewrap (bwrap), which isn't installed. Install it "
            "with your package manager, for example `sudo apt install bubblewrap`."
        )
    filter_reason = socket_filter.unavailable_reason()
    if filter_reason:
        return filter_reason
    if provider is not None:
        links: list[Path] = []
        for folder, program_files in _own_state_folders(provider, data_dir, env, home):
            links += linked_program_files(folder, program_files)
        if links:
            return _linked_reason(links)
    return None


@dataclass(frozen=True, slots=True)
class StateFolder:
    """A folder in the home folder where a provider keeps its own state.

    ``program_files`` are the entries in it, as paths relative to it, that name programs
    the CLI starts or loosen what it asks before running one: settings, MCP servers,
    hooks, plugins, permission rules and the CLI's own binaries. Ones ending in ``/``
    are folders.

    ``private`` are folders in it the CLI writes files to for one run only: a
    write-limited turn sees each empty and writable, on a folder of its own that goes
    when the turn ends, so nothing it writes there reaches the real folder.

    ``xdg`` names the variable (XDG_CONFIG_HOME and the like) that moves the folder when
    it is set, for a CLI that follows it: ``path`` then starts with that variable's
    default in the home folder, such as ``.config/``. The home folder's copy stays a
    state folder too when it is there (``provider_state_folders``).

    ``home_env`` names the variable (GROK_HOME, COPILOT_HOME) that names the folder
    itself when it is set. The home folder's copy is then not a state folder.
    """

    path: str
    program_files: tuple[str, ...] = ()
    private: tuple[str, ...] = ()
    xdg: str | None = None
    home_env: str | None = None


# The folders among the program files of an account folder or a Grok folder.
_PROGRAM_FOLDERS = frozenset(
    {
        "plugins",
        "rules",
        "hooks",
        "installed-plugins",
        "plugin-data",
        "bundled",
        "bundles",
        "workflows",
        "bin",
    }
)
# Where each provider without a sandbox keeps its sign-in, sessions, logs and caches. A
# write-limited turn may write these, but none of their program files, which include the
# global instruction files every later session loads. Copilot's folder is COPILOT_HOME's
# when that is set, and Grok's is GROK_HOME's when that names one outside Raticode's
# accounts (which the mask's ``keep`` binds back with GROK_PROGRAM_FILES read-only).
PROVIDER_STATE_FOLDERS: dict[str, tuple[StateFolder, ...]] = {
    "cursor": (
        StateFolder(
            ".cursor",
            (
                # Cursor's own sandbox keeps these from its commands too.
                "cli-config.json",
                "cli.json",
                "mcp.json",
                "mcp-approvals.json",
                "permissions.json",
                "hooks.json",
                "hooks/",
                "plugins/",
                "extensions/",
                "argv.json",
                "skills/",
                "skills-cursor/",
                # User rules kept as files, which every later Cursor session loads.
                "rules/",
            ),
            # cursor-agent 2026.11 writes its run's sandbox policy here as it starts
            # (sandbox-policy-<hash>) and removes it after; a turn that couldn't failed
            # before its model ran.
            private=("sandbox-policies/",),
        ),
        # cursor-agent keeps its sign-in here, in XDG_CONFIG_HOME when that is set.
        StateFolder(".config/cursor", xdg="XDG_CONFIG_HOME"),
        # The installed versions of cursor-agent itself.
        StateFolder(".local/share/cursor-agent", ("versions/",)),
    ),
    "copilot": (
        StateFolder(
            ".copilot",
            (
                # config.json is Copilot's own record of sign-ins; settings are the user's.
                "settings.json",
                "settings.local.json",
                "mcp-config.json",
                "lsp-config.json",
                "hooks/",
                "installed-plugins/",
                "plugins/",
                "agents/",
                "skills/",
                # User-level instructions every later Copilot session loads.
                "copilot-instructions.md",
                "instructions/",
            ),
            home_env="COPILOT_HOME",
        ),
    ),
    "opencode": (
        StateFolder(
            ".config/opencode",
            (
                "opencode.json",
                "opencode.jsonc",
                "config.json",
                "package.json",
                "node_modules/",
                "plugin/",
                "plugins/",
                "tool/",
                "tools/",
                "agent/",
                "agents/",
                "command/",
                "commands/",
                "mode/",
                "modes/",
                # Global rules every later OpenCode session loads.
                "AGENTS.md",
            ),
            # OpenCode keeps its folders where the XDG variables say, when they are set.
            xdg="XDG_CONFIG_HOME",
        ),
        StateFolder(".local/share/opencode", ("bin/",), xdg="XDG_DATA_HOME"),
        StateFolder(
            ".cache/opencode", ("bin/", "node_modules/", "package.json"), xdg="XDG_CACHE_HOME"
        ),
        StateFolder(".local/state/opencode", xdg="XDG_STATE_HOME"),
    ),
    "antigravity": (
        StateFolder(
            ".gemini",
            (
                "settings.json",
                "trustedFolders.json",
                "extensions/",
                "GEMINI.md",
                "AGENTS.md",
                # agy 1.5.30 loads its shared hooks, global plugins (each with its own
                # hooks, MCP servers, sidecars, skills and rules), sidecars, skills,
                # workflows and global rules from config/, and config.json says which
                # plugins are on. It writes config.json only on its first run, and
                # projects/default-cli-project.json and .migrated, which stay writable.
                "config/mcp_config.json",
                "config/config.json",
                "config/hooks.json",
                "config/plugins/",
                "config/sidecars/",
                "config/skills/",
                "config/workflows/",
                "config/workflows.json",
                "config/global_workflows/",
                "config/rules/",
                "config/GEMINI.md",
                "config/AGENTS.md",
                "antigravity/mcp_config.json",
                "antigravity-cli/settings.json",
                "antigravity-cli/mcp/",
                "antigravity-cli/bin/",
                "antigravity-cli/builtin/",
                "antigravity-cli/plugins/",
                "antigravity-cli/updater/",
            ),
        ),
    ),
    "grok": (
        StateFolder(
            ".grok",
            (
                *(
                    f"{name}/" if name in _PROGRAM_FOLDERS else name
                    for name in (*PROGRAM_FILES, *GROK_PROGRAM_FILES)
                ),
                *GROK_INSTRUCTION_FILES,
            ),
            home_env="GROK_HOME",
        ),
    ),
}
# Folders among the program files of a state folder: an empty one is made for each
# missing one, so the turn can't plant one there.
_FOLDER_SUFFIX = "/"
# What a missing program file reads as inside the turn: JSON files an empty object.
_EMPTY_JSON = "{}\n"
# The folder in Raticode's data folder holding those files (``write_limit``'s
# ``stub_source``).
STUB_SOURCE_FOLDER = "write-limit-stubs"


@dataclass(frozen=True, slots=True)
class WriteLimit:
    """What a write-limited command may write, on a disk that is otherwise read-only.

    ``writable`` folders and files are bound back writable; ``read_only`` paths inside
    them stay read-only, such as a state folder's program files or other branches' refs.
    ``stubs`` are (``source``, ``path``) pairs: a program file that doesn't exist yet,
    covered with the read-only ``source`` for the turn, so the turn can't create it.
    bubblewrap leaves an empty file at each ``path`` while the command runs
    (``claude_sandbox.track_mount_stubs`` removes it afterwards). ``hidden`` are the
    home credential stores the command can't read (``home_secrets``), covered like
    Raticode's credential folders. ``emptied`` folders, such as a shared ``/var/tmp``
    above a summary's folder (``summary_launch``), are seen empty and read-only, apart
    from the writable and read-only paths bound inside them. ``private`` folders
    (``StateFolder.private``) are seen empty and writable, on a folder of the turn's own
    that goes when it ends.
    """

    writable: tuple[Path, ...]
    read_only: tuple[Path, ...] = ()
    stubs: tuple[tuple[Path, Path], ...] = ()
    hidden: tuple[Path, ...] = ()
    emptied: tuple[Path, ...] = ()
    private: tuple[Path, ...] = ()

    def stub_folders(self) -> list[Path]:
        """The folders bubblewrap may leave a stub in."""
        return list(dict.fromkeys(path.parent for _, path in self.stubs))


def provider_state_folders(
    provider: str, env: Mapping[str, str] | None = None, home: Path | None = None
) -> list[tuple[Path, tuple[str, ...]]]:
    """``provider``'s state folders on this computer and their program files.

    A folder its XDG variable moves is listed where the variable says, and in the home
    folder too when that one is there, since a CLI started without the variable uses it.
    """
    found: list[tuple[Path, tuple[str, ...]]] = []
    for folder in PROVIDER_STATE_FOLDERS.get(provider, ()):
        path = _state_path(folder, env, home)
        found.append((path, folder.program_files))
        default = (home or Path.home()) / folder.path
        if folder.xdg and path != default and default.is_dir():
            found.append((default, folder.program_files))
    return found


def private_state_folders(
    provider: str, env: Mapping[str, str] | None = None, home: Path | None = None
) -> list[Path]:
    """The folders in ``provider``'s state folders it writes for one run only
    (``StateFolder.private``)."""
    return [
        _state_path(folder, env, home) / name.rstrip(_FOLDER_SUFFIX)
        for folder in PROVIDER_STATE_FOLDERS.get(provider, ())
        for name in folder.private
    ]


def _state_path(folder: StateFolder, env: Mapping[str, str] | None, home: Path | None) -> Path:
    """Where ``folder`` is: in the home folder, or where its ``home_env`` (GROK_HOME,
    COPILOT_HOME) or XDG variable moves it. An XDG variable that isn't an absolute path
    is ignored, as the CLIs ignore it."""
    values = env or {}
    if folder.home_env and values.get(folder.home_env):
        return Path(values[folder.home_env])
    path = (home or Path.home()) / folder.path
    if folder.xdg:
        moved = values.get(folder.xdg) or ""
        default = XDG_DEFAULTS[folder.xdg]
        if os.path.isabs(moved) and PurePosixPath(folder.path).is_relative_to(default):
            path = Path(moved) / PurePosixPath(folder.path).relative_to(default)
    return path


def home_secrets(own: Iterable[Path] = ()) -> list[Path]:
    """The home credential stores on this computer, apart from those in ``own`` folders.

    ``agent_credentials.secret_paths``, the stores and browser profiles sandboxed Claude
    Code turns and unattended Codex turns can't read either. ``own`` are the running provider's own
    folders, so Grok keeps its default sign-in (``~/.grok/auth.json``).
    """
    from gofer.core.agent_credentials import secret_paths

    folders: list[Path] = []
    for folder in own:
        for variant in (Path(os.path.abspath(folder)), Path(os.path.realpath(folder))):
            if variant not in folders:
                folders.append(variant)
    found: list[Path] = []
    for value in secret_paths():
        path = Path(os.path.abspath(os.path.expanduser(value)))
        if not path.exists():
            continue
        variants = (path, Path(os.path.realpath(path)))
        if any(v.is_relative_to(folder) for v in variants for folder in folders):
            continue
        found.append(path)
    return found


def _stale_stub(path: Path) -> bool:
    """An empty, read-only file a stopped turn's bubblewrap left an hour or more ago."""
    from gofer.ui.claude_sandbox import STALE_STUB_SECONDS, is_mount_stub

    try:
        old = time.time() - path.lstat().st_mtime > STALE_STUB_SECONDS
    except OSError:
        return False
    return old and is_mount_stub(path)


def _folders_above(folder: Path, program_files: Iterable[str]) -> list[Path]:
    """The folders between ``folder`` and each of its nested program files.

    In a writable state folder a turn could rename such a folder (``config`` above
    ``config/mcp_config.json``), taking the read-only bind inside along, then make its own
    file at the old path. Bound onto itself it is a mount point, which rename(2) refuses
    with EBUSY. A symbolic link can't be a mount point, so ``write_limit`` refuses the
    turn before this (``linked_program_files``), and one is never bound here.
    """
    found: list[Path] = []
    for name in program_files:
        parts = Path(name.rstrip(_FOLDER_SUFFIX)).parts[:-1]
        for depth in range(1, len(parts) + 1):
            path = folder.joinpath(*parts[:depth])
            if path.is_dir() and not path.is_symlink():
                found.append(path)
    return list(dict.fromkeys(found))


def linked_program_files(folder: Path, program_files: Iterable[str]) -> list[Path]:
    """The program files in ``folder``, or folders above them, that are symbolic links.

    bubblewrap binds a program file read-only where its link points, such as a dotfiles
    checkout that GNU Stow or home-manager links ``~/.cursor/mcp.json`` to, but the link
    itself sits in the writable state folder: the turn could delete it and write its own
    file in its place, which the provider's next run loads. A link can't be a mount
    point, so it can't be bound onto itself either. ``write_limit`` refuses such a turn.
    The state folder itself may be a link, since it sits in the read-only home folder;
    ``_writable_ancestry`` covers where that link leads.
    """
    found: list[Path] = []
    for name in program_files:
        parts = Path(name.rstrip(_FOLDER_SUFFIX)).parts
        for depth in range(1, len(parts) + 1):
            path = folder.joinpath(*parts[:depth])
            if path.is_symlink():
                found.append(path)
                break
    return list(dict.fromkeys(found))


def _linked_reason(links: list[Path]) -> str:
    """Why a turn whose program files include the symbolic ``links`` can't start."""
    named = ", ".join(str(path) for path in links)
    if len(links) == 1:
        return (
            "Raticode keeps the provider's program files read-only in an unattended run, "
            f"but {named} is a symbolic link, which can't be kept read-only: the run could "
            "replace it with a file of its own that the provider's next run would load. "
            "Replace the link with a copy of the file or folder it points to, or do this "
            "work in a thread you watch."
        )
    return (
        "Raticode keeps the provider's program files read-only in an unattended run, "
        f"but {named} are symbolic links, which can't be kept read-only: the run could "
        "replace them with files of its own that the provider's next run would load. "
        "Replace each link with a copy of the file or folder it points to, or do this "
        "work in a thread you watch."
    )


# More symbolic links than this on the way to a folder is a loop (Linux's MAXSYMLINKS).
_MAX_LINKS = 40


def _lookup_steps(path: Path) -> list[tuple[Path, bool]]:
    """Each entry the system passes on its way to ``path``, as (where it is, is a link).

    Where it is has its parent folder resolved, as the lookup sees it: a link's target
    goes on from the link's folder, and ``..`` after a link from the folder it reached.
    Raises ``WriteLimitUnavailable`` for a loop of links.
    """
    # Not os.path.abspath, which drops ``..`` before the links it follows are known.
    pending = str(path if path.is_absolute() else Path.cwd() / path).split(os.sep)
    current = Path(os.sep)
    steps: list[tuple[Path, bool]] = []
    links = 0
    while pending:
        part = pending.pop(0)
        if part in {"", "."}:
            continue
        if part == "..":
            current = current.parent
            continue
        entry = current / part
        if not entry.is_symlink():
            steps.append((entry, False))
            current = entry
            continue
        steps.append((entry, True))
        links += 1
        if links > _MAX_LINKS:
            raise WriteLimitUnavailable(f"{path} leads to a loop of symbolic links")
        target = os.readlink(entry)
        if os.path.isabs(target):
            current = Path(os.sep)
        pending = [*target.split(os.sep), *pending]
    return steps


def _writable_ancestry(folder: Path, writable: Iterable[Path]) -> tuple[list[Path], list[Path]]:
    """The folders on the way to ``folder`` that sit in a ``writable`` folder, and the links.

    A provider's folder may be a link (``~/.cursor`` into a dotfiles checkout). When it
    leads into a folder the turn can write, the turn could rename a folder between the
    two (``dotfiles``), taking the provider's folder and its read-only program files'
    mounts along, then make its own ``mcp.json`` at the old path, which the provider
    reaches through the link. Each such folder is returned first, to be bound onto
    itself: rename(2) refuses a mount point. A link in a writable folder on the way is
    returned second: the turn could point it elsewhere, and a link can't be a mount
    point, so ``write_limit`` refuses the turn.
    """
    folders: list[Path] = []
    links: list[Path] = []
    trees = list(writable)
    for entry, linked in _lookup_steps(folder):
        if not any(entry.parent.is_relative_to(tree) for tree in trees):
            continue
        if linked:
            links.append(entry)
        else:
            folders.append(entry)
    return list(dict.fromkeys(folders)), list(dict.fromkeys(links))


def _writable_trees(writes: Iterable[Path]) -> list[Path]:
    """Every folder a write-limited turn can write: ``writes`` as they resolve, and the
    session sockets' folders, which it sees as empty writable ones
    (``write_limit_arguments``)."""
    return [Path(os.path.realpath(path)) for path in writes] + session_socket_folders()


def _linked_parent_reason(links: list[Path]) -> str:
    """Why a turn whose provider's folder is reached through the writable ``links`` can't start."""
    named = ", ".join(str(path) for path in links)
    many = len(links) > 1
    return (
        "Raticode keeps the provider's own folder from being swapped in an unattended run, "
        f"but the way to it passes through {named}, "
        f"{'symbolic links' if many else 'a symbolic link'} in a folder the run can write: "
        f"the run could point {'them' if many else 'it'} at a folder of its own, whose "
        "settings the provider's next run would load. Link the provider's folder straight "
        "to where it is, keep it outside the folders the run works in, or do this work in "
        "a thread you watch."
    )


def _own_state_folders(
    provider: str,
    data_dir: Path | None,
    env: Mapping[str, str] | None,
    home: Path | None,
) -> list[tuple[Path, tuple[str, ...]]]:
    """``provider``'s state folders that ``write_limit`` binds writable.

    One inside Raticode's credential folders (a Raticode Grok account) is left out: the
    mask's ``keep`` binds that one.
    """
    credentials = [Path(os.path.realpath(path)) for path in credential_folders(data_dir)]
    return [
        (folder, files)
        for folder, files in provider_state_folders(provider, env, home)
        if not any(Path(os.path.realpath(folder)).is_relative_to(path) for path in credentials)
    ]


def write_limit(
    provider: str,
    *,
    writable: Iterable[Path | None],
    read_only: Iterable[Path | None] = (),
    stub_source: Path,
    data_dir: Path | None = None,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> WriteLimit:
    """The write limit of an unattended turn on ``provider``.

    ``writable`` are the turn's own folders (working folder, scratch, temp, command
    slots, git quarantine and git paths); ``read_only`` paths inside them stay
    read-only. The provider's state folders are added, made if missing, with their
    program files read-only: a missing program folder is made empty first, and a
    missing program file is covered for the turn with a read-only file in
    ``stub_source``, a folder of Raticode's the turn can't write. Each folder holding a
    nested program file is bound onto itself, so it can't be renamed away
    (``_folders_above``). A state folder inside
    one of Raticode's credential folders (a Raticode Grok account) is left to the mask's
    ``keep``. The home credential stores outside the provider's state folders are
    hidden (``home_secrets``). A program file, or a folder above one, that is a symbolic
    link raises ``WriteLimitUnavailable`` (``linked_program_files``). A state folder
    reached in a folder the turn can write, such as ``~/.cursor`` linked into the
    project, has each folder between the two bound onto itself, and a link on the way
    there in such a folder raises it too, before anything is made (``_writable_ancestry``).
    """
    writes = [Path(path) for path in writable if path is not None and os.path.lexists(path)]
    protected: list[Path] = []
    stubs: list[tuple[Path, Path]] = []
    real_writes = [Path(os.path.realpath(path)) for path in writes]
    for item in read_only:
        if item is None:
            continue
        path = Path(item)
        if os.path.lexists(path):
            protected.append(path)
            continue
        # A missing protected file inside a writable folder would be the turn's to make:
        # a worktree's config.worktree, say, which git reads (core.fsmonitor and all)
        # once extensions.worktreeConfig is on. It is covered by a read-only empty file,
        # as a missing program file is; an empty config file means the same as none.
        parent = Path(os.path.realpath(path.parent))
        if parent.is_dir() and any(parent.is_relative_to(w) for w in real_writes):
            stubs.append((_stub_source(stub_source, path.suffix), parent / path.name))
    state_folders = provider_state_folders(provider, env, home)
    hidden = [
        *home_secrets(folder for folder, _files in state_folders),
        *data_secret_files(data_dir),
    ]
    own = _own_state_folders(provider, data_dir, env, home)
    owned = [Path(os.path.realpath(folder)) for folder, _files in own]
    private = [
        path
        for path in private_state_folders(provider, env, home)
        if any(Path(os.path.realpath(path.parent)) == folder for folder in owned)
    ]
    links = [path for folder, files in own for path in linked_program_files(folder, files)]
    # A link there would carry the turn's own folder somewhere else.
    links += [path for path in private if os.path.islink(path)]
    if links:
        raise WriteLimitUnavailable(_linked_reason(links))
    # Before anything is made: a link on the way to a provider's folder doesn't change.
    trees = _writable_trees([*writes, *(folder for folder, _files in own)])
    swappable = [path for folder, _files in own for path in _writable_ancestry(folder, trees)[1]]
    if swappable:
        raise WriteLimitUnavailable(_linked_parent_reason(list(dict.fromkeys(swappable))))
    made: list[Path] = []
    for folder, program_files in own:
        real = Path(os.path.realpath(folder))
        try:
            real.mkdir(mode=0o700, parents=True, exist_ok=True)
        except OSError as exc:
            logger.warning("Couldn't make %s for a write-limited turn: %s", real, exc)
            continue
        made.append(folder)
        writes.append(real)
        for name in program_files:
            path = real / name.rstrip(_FOLDER_SUFFIX)
            if _stale_stub(path):
                path.unlink(missing_ok=True)
            if os.path.lexists(path):
                protected.append(path)
                continue
            if name.endswith(_FOLDER_SUFFIX):
                try:
                    path.mkdir(mode=0o700, parents=True)
                except OSError:
                    continue
                protected.append(path)
                continue
            if not path.parent.is_dir():
                try:
                    path.parent.mkdir(mode=0o700, parents=True)
                except OSError:
                    continue
            stubs.append((_stub_source(stub_source, path.suffix), path))
        writes += _folders_above(real, program_files)
    trees = _writable_trees([*writes, *made])
    for folder in made:
        writes += _writable_ancestry(folder, trees)[0]
    covered: list[Path] = []
    for path in private:
        real = Path(os.path.realpath(path.parent)) / path.name
        try:
            # The mount point, so the cover goes on the folder's own path.
            real.mkdir(mode=0o700, exist_ok=True)
        except OSError as exc:
            logger.warning("Couldn't make %s for a write-limited turn: %s", real, exc)
            continue
        covered.append(real)
    return WriteLimit(
        writable=tuple(dict.fromkeys(writes)),
        read_only=tuple(dict.fromkeys(protected)),
        stubs=tuple(stubs),
        hidden=tuple(hidden),
        private=tuple(dict.fromkeys(covered)),
    )


# Folders of the user's session sockets, hidden from a write-limited command: the
# session bus (systemd starts units outside the sandbox through it, and the keyring
# answers on it), the SSH and GPG agents and Wayland in the runtime folder, the system
# bus, and X11's socket folder. X11's abstract socket, which no folder holds, is out of
# reach through the socket filter (``socket_filter``); DISPLAY is unset and the X cookie
# file covered (``x_cookie``) so programs don't go looking for it. MCP servers' sandbox
# and unattended Codex turns' profile cover the same folders.
SESSION_SOCKET_FOLDERS = ("/run/dbus", "/var/run/dbus", "/tmp/.X11-unix")
# Variables that point a program at those sockets.
SESSION_SOCKET_ENV = (
    "DBUS_SESSION_BUS_ADDRESS",
    "DBUS_SYSTEM_BUS_ADDRESS",
    "SSH_AUTH_SOCK",
    "SSH_AGENT_PID",
    "GPG_AGENT_INFO",
    "DISPLAY",
    "WAYLAND_DISPLAY",
    "XAUTHORITY",
)
# The folder of Raticode's own single-instance socket, set by the desktop app. Chromium
# puts it in a temporary folder (``/tmp/scoped_dir*/SingletonSocket`` on Linux), and a
# command that connects to it can make the running app open links, toggle dictation and
# press workflow shortcuts, as a second launch would. Not a sealed credential, so the
# backend keeps it in its environment.
SINGLE_INSTANCE_SOCKET_ENV = "GOFER_SINGLE_INSTANCE_SOCKET_DIR"


def x_cookie(env: Mapping[str, str] | None = None) -> Path | None:
    """The X server's cookie file (``XAUTHORITY``, else ``~/.Xauthority``), when it exists."""
    env = os.environ if env is None else env
    value = env.get("XAUTHORITY") or str(Path.home() / ".Xauthority")
    path = Path(os.path.normpath(value))
    return path if path.is_absolute() and path.is_file() else None


def session_socket_folders(env: Mapping[str, str] | None = None) -> list[Path]:
    """The existing folders of the user's session sockets (``SESSION_SOCKET_FOLDERS``).

    The runtime folder is ``/run/user/<uid>`` and ``$XDG_RUNTIME_DIR``; an SSH agent's
    socket outside it (``ssh-agent`` makes ``/tmp/ssh-*/agent.<pid>``) adds its folder, and
    so does the desktop app's single-instance socket (``SINGLE_INSTANCE_SOCKET_ENV``).
    A socket whose folder is skipped here is covered on its own (``session_socket_files``).
    """
    env = os.environ if env is None else env
    found: list[Path] = []
    candidates = [Path(item) for item in SESSION_SOCKET_FOLDERS]
    if hasattr(os, "getuid"):
        candidates.insert(0, Path(f"/run/user/{os.getuid()}"))
    if env.get("XDG_RUNTIME_DIR"):
        candidates.append(Path(env["XDG_RUNTIME_DIR"]))
    agent = env.get("SSH_AUTH_SOCK")
    if agent and os.path.isabs(agent):
        candidates.append(Path(os.path.realpath(agent)).parent)
    single_instance = env.get(SINGLE_INSTANCE_SOCKET_ENV)
    if single_instance and os.path.isabs(single_instance):
        candidates.append(Path(single_instance))
    home = Path(os.path.realpath(Path.home()))
    for path in candidates:
        real = Path(os.path.realpath(path))
        # Never a top-level folder such as /tmp, nor one holding the home folder: an
        # odd XDG_RUNTIME_DIR must not empty the files the turn reads.
        if len(real.parts) <= 2 or home.is_relative_to(real) or not real.is_dir():
            continue
        found.append(real)
    return list(dict.fromkeys(found))


# Variables whose ``unix:path=`` entries name a bus socket (``session_socket_files``).
_BUS_ADDRESS_ENV = ("DBUS_SESSION_BUS_ADDRESS", "DBUS_SYSTEM_BUS_ADDRESS")


def bus_socket_paths(address: str) -> list[str]:
    """The ``unix:path=`` values of a D-Bus address; abstract names aren't files."""
    from urllib.parse import unquote

    paths: list[str] = []
    for entry in address.split(";"):
        transport, _, options = entry.partition(":")
        if transport.strip() != "unix":
            continue
        for option in options.split(","):
            key, _, value = option.partition("=")
            if key == "path" and value:
                paths.append(unquote(value))
    return paths


def _is_socket(path: Path) -> bool:
    try:
        return stat.S_ISSOCK(path.stat().st_mode)
    except OSError:
        return False


def session_socket_files(env: Mapping[str, str] | None = None) -> list[Path]:
    """Session sockets that ``session_socket_folders`` can't cover by their folder.

    ``SSH_AUTH_SOCK`` and the ``unix:path=`` of ``DBUS_SESSION_BUS_ADDRESS`` and
    ``DBUS_SYSTEM_BUS_ADDRESS``, when the path is a socket outside every folder
    ``session_socket_folders`` returns: an agent at ``~/.bitwarden-ssh-agent.sock`` or
    ``/tmp/agent.sock`` (``ssh-agent -a``), or a ``dbus-launch`` bus at
    ``/tmp/dbus-XXXX``, whose folder is the home folder or a top-level one. Each is
    covered on its own by an empty read-only file. ``env`` defaults to the backend's own
    environment, read before a sandboxed command's copy loses these variables.
    """
    env = os.environ if env is None else env
    named = [env.get("SSH_AUTH_SOCK", "")]
    for name in _BUS_ADDRESS_ENV:
        named += bus_socket_paths(env.get(name, ""))
    folders = session_socket_folders(env)
    found: list[Path] = []
    for value in named:
        if not value or not os.path.isabs(value):
            continue
        real = Path(os.path.realpath(value))
        if any(real.is_relative_to(folder) for folder in folders) or not _is_socket(real):
            continue
        found.append(real)
    return list(dict.fromkeys(found))


def _stub_source(folder: Path, suffix: str) -> Path:
    """A read-only file in ``folder`` for a missing program file with this suffix."""
    json_file = suffix in {".json", ".jsonc"}
    path = folder / ("empty.json" if json_file else "empty")
    if not path.is_file():
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        _create_empty(path, _EMPTY_JSON if json_file else "")
    return path


def hidden_file_cover(limit: WriteLimit, hidden: Iterable[Path] = ()) -> FolderCover:
    """The folder cover of ``limit``'s hidden files (``folder_cover``), on its read-only disk.

    ``hidden`` are more folders covered later, such as Raticode's credential folders; a
    file in one of them, or in the turn's writable, emptied or session socket folders,
    keeps a cover of its own.
    """
    emptied = _emptied_folders(limit)
    home = Path(os.path.realpath(Path.home()))
    return folder_cover(
        [path for path in limit.hidden if not os.path.isdir(path)],
        hidden=[*(path for path in limit.hidden if os.path.isdir(path)), *hidden],
        writable=limit.writable,
        emptied=[*emptied, *session_socket_folders()],
        shown_again=[home] if any(home.is_relative_to(path) for path in emptied) else [],
    )


def write_limit_arguments(limit: WriteLimit, cover: FolderCover | None = None) -> list[str]:
    """bubblewrap arguments after ``--ro-bind / /`` for ``limit``.

    A private ``/dev`` and an empty folder over each emptied folder (with the home
    folder bound back read-only when one holds it), the folders of the hidden files
    covered (``cover``, by default ``hidden_file_cover``), empty folders over
    the session sockets' folders, an empty file over the X cookie and their variables
    unset, then each writable path bound back (outer folders first), then the read-only
    paths and stubs inside them, an empty folder of its own over each private folder, and
    last an empty file over each session socket no
    folder covers (``session_socket_files``), so a writable folder can't show one again.
    ``masked_command`` makes the emptied and covered folders read-only after the
    credential folders are covered, since bubblewrap can't make a mount point in a
    read-only folder.
    """
    args = ["--dev", "/dev"]
    emptied = _emptied_folders(limit)
    home = Path(os.path.realpath(Path.home()))
    # A folder holding the home folder is emptied before the home folder is bound back
    # and its hidden files' folders are covered; any other after, so no cover's entries
    # bound back show what is in it.
    outer = [path for path in emptied if home.is_relative_to(path)]
    for path in outer:
        args += ["--tmpfs", str(path)]
    if outer:
        # The home folder stays as the read-only disk shows it, programs and all.
        args += ["--ro-bind", str(home), str(home)]
    # Before the writable folders, which stay bound last over the covered folders.
    args += (cover if cover is not None else hidden_file_cover(limit)).arguments
    for path in emptied:
        if path not in outer:
            args += ["--tmpfs", str(path)]
    for name in SESSION_SOCKET_ENV:
        args += ["--unsetenv", name]
    folders = session_socket_folders()
    for folder in folders:
        args += ["--tmpfs", str(folder)]
    cookie = x_cookie()
    if cookie is not None and not any(cookie.is_relative_to(folder) for folder in folders):
        args += ["--ro-bind", os.devnull, str(cookie)]
    writable = sorted(
        {Path(os.path.realpath(path)) for path in limit.writable if os.path.lexists(path)},
        key=lambda path: (len(path.parts), str(path)),
    )
    for path in writable:
        args += ["--bind", str(path), str(path)]
    for path in limit.read_only:
        real = Path(os.path.realpath(path))
        if os.path.lexists(real) and any(real.is_relative_to(w) for w in writable):
            args += ["--ro-bind", str(real), str(real)]
    for source, path in limit.stubs:
        args += ["--ro-bind", str(source), str(path)]
    for path in limit.private:
        if any(path.is_relative_to(w) for w in writable):
            args += ["--tmpfs", str(path)]
    for path in session_socket_files():
        args += ["--ro-bind", os.devnull, str(path)]
    return args


def _emptied_folders(limit: WriteLimit) -> list[Path]:
    """``limit``'s existing emptied folders, outer ones first."""
    return sorted(
        {Path(os.path.realpath(path)) for path in limit.emptied if os.path.isdir(path)},
        key=lambda path: (len(path.parts), str(path)),
    )
