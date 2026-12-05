"""Raticode's own code, which sandboxed turns may read but never change.

The trusted CLI (``.gofer-trusted-bin/Raticode``), the Claude Code hook it serves
(``command_slots.hook_command``) and the backend all run outside every sandbox. They
import the ``gofer`` package with the interpreter in ``sys.prefix``, and in a source
checkout Electron's main process loads ``frontend/electron``. A turn whose writable
folders hold any of them could change code that runs unsandboxed the next time a hook
fires or the app starts.

``protected_code`` names the code folders a turn's writable folders reach, so the
Claude Code settings (``claude_sandbox.sandbox_settings``) and the Codex permission
profile (``codex_sandbox.credential_guard``) can keep them read-only. Packaged builds
keep this code outside every project, so they find nothing. Raticode's own changes are
made in worktrees under ``.worktrees/<slug>``, which are separate folders and stay
writable.
"""

from __future__ import annotations

import logging
import sys
import threading
from collections.abc import Iterable
from pathlib import Path

log = logging.getLogger(__name__)

_logged: set[Path] = set()
_logged_lock = threading.Lock()


def code_folders() -> list[Path]:
    """The folders the code Raticode runs outside a sandbox loads from, resolved."""
    import gofer

    package = Path(gofer.__file__).resolve().parent
    folders = [package, Path(sys.prefix).resolve()]
    checkout = package.parent.parent
    electron = checkout / "frontend" / "electron"
    if (
        package.parent.name == "src"
        and (checkout / "pyproject.toml").is_file()
        and electron.is_dir()
    ):
        folders.append(electron.resolve())
    return list(dict.fromkeys(folders))


def protected_code(
    writable: Iterable[Path | None], folders: Iterable[Path] | None = None
) -> list[Path]:
    """The folders to keep read-only so a turn writing ``writable`` can't change code.

    A code folder at or inside a writable folder is returned, and so is a writable
    folder inside a code folder (a turn rooted in ``src/gofer``), since a more
    specific writable entry would otherwise win. ``folders`` defaults to
    ``code_folders``. The first time a folder is protected, it is logged.
    """
    roots = [Path(path).resolve() for path in writable if path is not None]
    found: list[Path] = []
    for folder in code_folders() if folders is None else folders:
        folder = Path(folder).resolve()
        for root in roots:
            if folder.is_relative_to(root):
                found.append(folder)
            elif root.is_relative_to(folder):
                found.append(root)
    found = list(dict.fromkeys(found))
    with _logged_lock:
        new = [path for path in found if path not in _logged]
        _logged.update(new)
    if new:
        log.info(
            "Sandboxed turns can read but not change Raticode's own code in %s",
            ", ".join(map(str, new)),
        )
    return found
