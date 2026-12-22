"""Start a local MCP server in a folder no unattended turn can write.

``python -I mcp_launch.py FOLDER -- COMMAND ARGS...`` (``Raticode _mcp-launch FOLDER --
COMMAND ARGS...`` in the packaged app) changes to FOLDER and replaces itself with
COMMAND, with its arguments and environment unchanged (the packaged app's loader's own
library path aside). An unattended turn's provider
starts each local server from Rem's MCP list this way (``gofer.core.mcp_start``), so
``python -m NAME``, ``npx``, ``npm exec``, ``bunx``, ``pnpm dlx`` and relative paths no
longer find code in the turn's worktree. Codex takes the folder as the server's ``cwd``
instead.

FOLDER must be empty: a server never starts in a folder that holds files, since those
are what a module name or relative path would load. This file imports only the standard
library and runs with ``-I``, so neither the caller's folder nor ``PYTHON*`` variables
reach the launcher itself.
"""

from __future__ import annotations

import os
import sys

# The packaged app's first argument for the launcher (gofer.cli.main).
LAUNCH_ARGUMENT = "_mcp-launch"


def launcher_command(folder: str, command: str, args: list[str]) -> list[str]:
    """The command that starts ``command`` with ``args`` in ``folder``."""
    if getattr(sys, "frozen", False):
        return [sys.executable, LAUNCH_ARGUMENT, folder, "--", command, *args]
    # The file itself, not -m: -I then leaves this folder and the caller's off sys.path.
    return [sys.executable, "-I", os.path.abspath(__file__), folder, "--", command, *args]


def main(argv: list[str]) -> int:
    if len(argv) < 3 or argv[1] != "--":
        sys.stderr.write("usage: mcp_launch FOLDER -- COMMAND [ARGS...]\n")
        return 2
    folder, command = argv[0], argv[2:]
    try:
        os.chdir(folder)
        if os.listdir("."):
            raise OSError(f"{folder} isn't empty")
    except OSError as exc:
        sys.stderr.write(f"Raticode didn't start the MCP server {command[0]}: {exc}\n")
        return 126
    env = dict(os.environ)
    if getattr(sys, "frozen", False):
        # The packaged app's loader put its own libraries first for this process only.
        original = env.pop("LD_LIBRARY_PATH_ORIG", None)
        if original:
            env["LD_LIBRARY_PATH"] = original
        else:
            env.pop("LD_LIBRARY_PATH", None)
    if os.name == "nt":
        # Windows has no exec: a replaced process would leave the provider's pipes.
        import subprocess

        return subprocess.call(command, env=env)
    try:
        os.execvpe(command[0], command, env)
    except OSError as exc:
        sys.stderr.write(f"Raticode couldn't start the MCP server {command[0]}: {exc}\n")
    return 127


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
