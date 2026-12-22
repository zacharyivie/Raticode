"""Where an unattended turn's local MCP servers start, and which ones it leaves out.

A local (stdio) server is a command and arguments the provider starts. Given no working
folder, it starts in the turn's own: Claude Code, Cursor, Copilot, OpenCode, Antigravity
and Grok start servers where they run, and so does Codex without a ``cwd``. There
``python -m NAME`` imports ``NAME.py`` from the worktree, ``npx``, ``npm exec``, ``bunx``
and ``pnpm dlx`` prefer the project's own packages, and a relative path names a file in
the worktree. An unattended turn (self-work, reviews, tasks handed to a worker) can
write all of these, so one turn could plant code that the next turn's server runs
outside every sandbox.

For such a turn every local server except Raticode's own tools:

- starts in ``<data>/mcp-start``, an empty owner-only folder no turn can write: Codex
  gets it as the server's ``cwd``, every other provider a launcher that changes to it
  and starts the server unchanged (``gofer.core.mcp_launch``);
- is left out when its command or an argument is an absolute path in a folder the turn
  can write (its working folder, project, scratch folder or a temp folder), or a
  relative path that exists in the turn's working folder. That gets one log line and an
  "MCP server left out" entry in the thread's trace, the same way as a server whose
  workflow secret is missing (``gofer.core.mcp_secrets``).

Threads the user watches start servers as before.
"""

from __future__ import annotations

import logging
import os
import shutil
import stat
import tempfile
from collections.abc import Iterable
from pathlib import Path

from gofer.core.mcp_launch import launcher_command
from gofer.core.prompt_envelope import AgentResources, McpReference
from gofer.utils.atomic_output import mkdir_without_links

logger = logging.getLogger(__name__)

# The folder in the data folder that unattended turns' local servers start in.
START_FOLDER = "mcp-start"
# Temp folders any turn may write, besides Python's own.
_TEMP_FOLDERS = ("/tmp", "/var/tmp", "/dev/shm")
FIX = "Move the program outside the project, or do this work in a thread you watch."


def start_folder(data_dir: Path) -> Path:
    """The empty folder local servers start in, made read-only to this account too.

    Anything found in it is removed first: only a run that can write the data folder,
    such as a thread the user watches, could have put it there.
    """
    folder = Path(os.path.abspath(data_dir)) / START_FOLDER
    mkdir_without_links(folder)
    if os.name != "nt":
        info = os.lstat(folder)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
            raise OSError(f"{folder} isn't a folder of this account")
    if os.listdir(folder):
        os.chmod(folder, 0o700)
        for entry in os.scandir(folder):
            if entry.is_dir(follow_symlinks=False):
                shutil.rmtree(entry.path, ignore_errors=True)
            else:
                os.unlink(entry.path)
        if os.listdir(folder):
            raise OSError(f"{folder} holds files Raticode couldn't remove")
    if os.name != "nt":
        os.chmod(folder, 0o500)
    return folder


def writable_folders(
    working_dir: Path, project_dirs: Iterable[Path] = (), scratch_dir: Path | None = None
) -> list[Path]:
    """The folders an unattended turn in ``working_dir`` can write, temp folders included."""
    folders = [working_dir, *project_dirs, *([scratch_dir] if scratch_dir else [])]
    folders += [Path(tempfile.gettempdir()), *(Path(name) for name in _TEMP_FOLDERS)]
    if os.environ.get("TMPDIR"):
        folders.append(Path(os.environ["TMPDIR"]))
    return list(dict.fromkeys(folders))


def _variants(path: str) -> set[Path]:
    try:
        return {Path(os.path.abspath(path)), Path(os.path.realpath(path))}
    except (OSError, ValueError):
        return {Path(os.path.abspath(path))}


def _inside(path: str, folders: Iterable[Path]) -> bool:
    roots = [variant for folder in folders for variant in _variants(str(folder))]
    return any(item.is_relative_to(root) for item in _variants(path) for root in roots)


def _exists_in(folder: Path, relative: str) -> bool:
    try:
        return os.path.lexists(folder / relative)
    except (OSError, ValueError):
        return False


def writable_path_reason(
    server: McpReference, working_dir: Path, writable: Iterable[Path]
) -> str | None:
    """Why ``server`` would run code an unattended turn can write, or None.

    The command and each argument count, and so does the value of a ``--flag=VALUE``
    argument. A bare command name is looked up on PATH, so only one with a folder in it
    counts as a relative path.
    """
    folders = list(writable)
    values = [(server.command, True), *((arg, False) for arg in server.args)]
    for value, is_command in values:
        candidates = [value]
        if not is_command and "=" in value:
            candidates.append(value.split("=", 1)[1])
        for candidate in candidates:
            if not candidate:
                continue
            if os.path.isabs(candidate):
                if _inside(candidate, folders):
                    return f"{candidate} is in a folder this unattended turn can write. {FIX}"
                continue
            has_folder = os.sep in candidate or (os.altsep or os.sep) in candidate
            if (has_folder or not is_command) and _exists_in(working_dir, candidate):
                return (
                    f"{candidate} is in this unattended turn's working folder "
                    f"{working_dir}, which it can write. {FIX}"
                )
    return None


def confined_servers(
    resources: AgentResources,
    provider: str,
    *,
    data_dir: Path,
    working_dir: Path,
    writable: Iterable[Path],
    raticode_cli: Path | None = None,
) -> tuple[AgentResources, list[dict[str, str]]]:
    """An unattended turn's resources with each local server started in ``start_folder``,
    and the servers left out as ``{"name", "reason"}`` pairs.

    Raticode's own tool servers (``raticode_cli`` with its arguments) are left as they
    are: they take the project folder as an argument and load no code from it.
    """
    folders = list(writable)
    kept: list[McpReference] = []
    left_out: list[dict[str, str]] = []
    folder: str | None = None
    for server in resources.mcpServers:
        if (
            not server.enabled
            or server.type != "stdio"
            or (raticode_cli is not None and server.command == str(raticode_cli))
        ):
            kept.append(server)
            continue
        reason = writable_path_reason(server, working_dir, folders)
        if reason is not None:
            logger.warning("MCP server %s is left out of this turn: %s", server.name, reason)
            left_out.append({"name": server.name, "reason": reason})
            continue
        if folder is None:
            folder = str(start_folder(data_dir))
        if provider == "codex":
            kept.append(server.with_start_folder(folder))
        else:
            command = launcher_command(folder, server.command, server.args)
            kept.append(server.model_copy(update={"command": command[0], "args": command[1:]}))
    return resources.model_copy(update={"mcpServers": kept}), left_out
