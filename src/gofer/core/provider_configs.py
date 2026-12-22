"""Where a turn's provider config files that hold tokens and secret keys are kept.

Claude Code's ``--mcp-config`` file (``chat._private_mcp_config``) and the Cursor plugin
or Copilot MCP file of a turn without a session folder (``cli_invocation``) hold
Raticode's tool URLs with their tokens and the header and env values read from workflow
secrets. Each turn writes them in a folder of its own inside ``provider-configs`` in
the data folder, and a folder cover too long for one bubblewrap keeps its later parts
there too (``credential_mask._layer_files``). That folder is one of the credential folders
(``agent_credentials.DATA_CREDENTIAL_FOLDERS``). In Claude Code's sandbox no turn can
read any of it, its own file included: the CLI reads the file itself, outside its
sandbox and permission rules. bubblewrap (``credential_mask``) covers the CLI and its
tools alike, so a masked command gets back only its own folder, read-only
(``own_folders``): there the turn's own shell can read its own config, which holds only
keys for servers that turn already uses, and every other turn's folder stays hidden.

The turn removes its folder when it ends. The backend, which holds the data folder's
lock, clears what a crash or kill left behind when it starts (``clear_leftovers``),
with the folders in the temp folder that Raticode used before.
"""

from __future__ import annotations

import os
import secrets
import shutil
import stat
import tempfile
import time
from collections.abc import Iterable
from pathlib import Path

from gofer.core.agent_credentials import PROVIDER_CONFIGS_FOLDER
from gofer.utils.atomic_output import mkdir_without_links
from gofer.utils.logging import get_logger
from gofer.utils.paths import get_data_dir

log = get_logger(__name__)

# Folders earlier versions made in the temp folder for the same files.
LEGACY_TEMP_PREFIXES = ("raticode-mcp-", "raticode-provider-")
# A folder older than this belongs to no running turn.
LEFTOVER_SECONDS = 24 * 60 * 60


def configs_root(data_dir: Path | None = None) -> Path:
    """The ``provider-configs`` folder of ``data_dir`` (default: Raticode's data folder)."""
    return Path(os.path.abspath((data_dir or get_data_dir()).expanduser())) / (
        PROVIDER_CONFIGS_FOLDER
    )


def turn_folder(data_dir: Path | None = None) -> Path:
    """Make a new, empty owner-only folder for one turn's provider config files.

    No folder on the way is followed through a link. The folder's name starts with this
    process's ID, so start-up keeps the folders of another process's running turns.
    """
    root = configs_root(data_dir)
    owner_only_root(root)
    folder = root / f"{os.getpid()}-{secrets.token_hex(8)}"
    mkdir_without_links(folder, exclusive=True)
    return folder


def owner_only_root(root: Path) -> None:
    """Make ``root`` (a ``provider-configs`` folder) without following links, and check
    it is a folder of this account that only this account can open."""
    mkdir_without_links(root)
    if os.name != "nt":
        info = os.lstat(root)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
            raise OSError(f"{root} isn't a folder of this account")
        if info.st_mode & 0o077:
            os.chmod(root, 0o700)


# The options that hand a provider its config file or folder: Claude Code's MCP config,
# Cursor's plugin folder and Copilot's MCP config (given as @path).
CONFIG_OPTIONS = ("--mcp-config", "--plugin-dir", "--additional-mcp-config")


def own_folders(command: Iterable[str], roots: Iterable[Path]) -> list[Path]:
    """The turn folders inside ``roots`` (``provider-configs`` folders) that ``command`` names.

    Only the value of a ``CONFIG_OPTIONS`` option counts, with a leading ``@`` as Copilot
    takes it, so a masked command can still read its own config, and a path elsewhere on
    the command line, such as in a prompt, never shows another turn's folder.
    """
    args = list(command)
    bases = [Path(os.path.abspath(root)) for root in roots]
    found: list[Path] = []
    for option, arg in zip(args, args[1:], strict=False):
        if option not in CONFIG_OPTIONS:
            continue
        value = arg[1:] if arg.startswith("@") else arg
        if not os.path.isabs(value):
            continue
        path = Path(os.path.abspath(value))
        for base in bases:
            if path != base and path.is_relative_to(base):
                folder = base / path.relative_to(base).parts[0]
                if folder not in found and folder.is_dir() and not folder.is_symlink():
                    found.append(folder)
    return found


def clear_leftovers(
    data_dir: Path | None = None,
    *,
    temp_roots: Iterable[Path] | None = None,
    now: float | None = None,
) -> int:
    """Remove provider config folders no running turn uses. Returns how many went.

    Everything in ``provider-configs`` goes, apart from the folder of a turn another
    running process started less than ``LEFTOVER_SECONDS`` ago. In the temp folders
    (``/tmp`` and Python's), the ``raticode-mcp-*`` and ``raticode-provider-*`` folders
    this account owns go once they are ``LEFTOVER_SECONDS`` old. Links are removed as
    links, never followed.
    """
    clock = time.time() if now is None else now
    removed = 0
    root = configs_root(data_dir)
    try:
        names = os.listdir(root) if not os.path.islink(root) else []
    except FileNotFoundError:
        names = []
    for name in names:
        path = root / name
        info = _lstat(path)
        if info is None:
            continue
        if clock - info.st_mtime < LEFTOVER_SECONDS and _running_elsewhere(name):
            continue
        removed += _remove(path, info)
    if temp_roots is None:
        temp_roots = dict.fromkeys(
            [Path(tempfile.gettempdir()), *([Path("/tmp")] if os.name != "nt" else [])]
        )
    uid = getattr(os, "getuid", lambda: None)()
    for temp in temp_roots:
        try:
            entries = os.listdir(temp)
        except OSError:
            continue
        for name in entries:
            if not name.startswith(LEGACY_TEMP_PREFIXES):
                continue
            path = Path(temp) / name
            info = _lstat(path)
            if (
                info is None
                or not stat.S_ISDIR(info.st_mode)
                or (uid is not None and info.st_uid != uid)
                or clock - info.st_mtime < LEFTOVER_SECONDS
            ):
                continue
            removed += _remove(path, info)
    if removed:
        log.info("Removed %d leftover provider config folders", removed)
    return removed


def _running_elsewhere(name: str) -> bool:
    """Whether a turn folder's name starts with the ID of another running process."""
    pid_text = name.split("-", 1)[0]
    if not pid_text.isdigit() or int(pid_text) == os.getpid():
        return False
    from gofer.utils.pids import pid_alive

    return pid_alive(int(pid_text))


def _lstat(path: Path) -> os.stat_result | None:
    try:
        return os.lstat(path)
    except OSError:
        return None


def _remove(path: Path, info: os.stat_result) -> int:
    try:
        if stat.S_ISDIR(info.st_mode):
            shutil.rmtree(path)
        else:
            path.unlink()
    except OSError:
        log.warning("Couldn't remove leftover provider config %s", path, exc_info=True)
        return 0
    return 1
