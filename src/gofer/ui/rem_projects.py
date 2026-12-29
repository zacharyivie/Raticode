"""Folders Rem opens or creates as projects when the user's request needs one.

Rem acts for the user, so it opens and creates project folders without asking. It
never deletes or overwrites anything: an existing folder is opened as it is. It
refuses places where an agent workspace would expose credentials, Raticode's own
data or live system state, and reports the operating system's own refusals plainly.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from gofer.utils.process import run_repository_git

# Opened projects waiting for the desktop window to list them as its own.
MAX_PENDING = 20
# Places no agent workspace may start in or contain, beyond the home credential
# stores. The OS also refuses most writes here; Rem refuses reads too.
SYSTEM_ROOTS: tuple[str, ...] = (
    ("C:/Windows", "C:/Program Files", "C:/Program Files (x86)", "C:/ProgramData")
    if sys.platform == "win32"
    else (
        "/proc",
        "/sys",
        "/dev",
        "/run",
        "/boot",
        "/etc",
        # macOS: the system volume and the real home of /etc. (/private/var also holds
        # the per-user temporary folders, so it isn't refused as a whole.)
        "/System",
        "/private/etc",
        "/Library/Keychains",
    )
)

_create_lock = threading.Lock()


class ProjectOpen(BaseModel):
    """One folder the user's request needs open: ``{path, create?, git_init?}``."""

    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=4096)
    # Make the folder (and missing parents) when it doesn't exist yet.
    create: bool = Field(default=False, strict=True)
    # Start a git repository, but only in a folder this request created or found empty.
    git_init: bool = Field(default=False, strict=True)

    @field_validator("path")
    @classmethod
    def plain_path(cls, value: str) -> str:
        value = value.strip()
        if not value or "\x00" in value or any(ord(c) < 32 for c in value):
            raise ValueError("Use a plain folder path")
        return value


class ProjectOpenError(ValueError):
    """A folder Rem couldn't open, with the reason in words the user can act on."""


def _inside(path: Path, place: Path) -> bool:
    return path == place or path.is_relative_to(place)


def within_open_project(folder: str, roots: Iterable[str]) -> bool:
    """Whether ``folder`` is one of the open projects' ``roots`` or a folder inside one.

    Compares the paths as written, so it reads no files. ``task_folder_problem`` also
    checks the folder on disk before a task may work in it.
    """
    path = Path(folder)
    if not path.is_absolute() or ".." in path.parts:
        return False
    return any(_inside(path, Path(root)) for root in roots if root)


def task_folder_problem(folder: str, roots: Iterable[str], *, data_dir: Path) -> str | None:
    """Why a task can't work in ``folder`` with these projects open, or None when it can.

    A folder inside an open project belongs to that project: the project's access already
    covers it. The window lists only a repository's main folder, so a task in a subfolder
    of it would otherwise lose its project whenever the window sends its list again. A
    folder that isn't itself listed must be a real one, never a link that leads elsewhere,
    and none of the places Rem refuses to open.
    """
    listed = list(roots)
    if folder in listed:
        return None
    path = Path(folder)
    if not os.path.lexists(path):
        return f"This task's project folder no longer exists: {folder}"
    if not within_open_project(folder, listed):
        return (
            f"This task's project folder isn't open in Raticode: {folder}. Open it with "
            "File > Open Folder, or choose another project for the task."
        )
    if not path.is_dir() or str(path.resolve()) != folder:
        return f"This task's project folder is a file or a link, not a real folder: {folder}"
    reason = refusal(path, data_dir=data_dir)
    return f"This task can't work in its project folder. {reason}" if reason else None


def repository_folder(folder: str) -> str | None:
    """The nearest folder at or above ``folder`` that holds a ``.git``, or None."""
    path = Path(folder)
    for place in (path, *path.parents):
        if os.path.lexists(place / ".git"):
            return str(place)
    return None


def refusal(path: Path, *, data_dir: Path, home: Path | None = None) -> str | None:
    """Why ``path`` (absolute, symlinks resolved) can't be a Rem project, or None."""
    from gofer.ui.rem_home import SENSITIVE_HOME

    home = (home or Path.home()).resolve()
    shown = str(path)
    if path == Path(path.anchor):
        return f"{shown} is the whole filesystem, not a project folder."
    if home == path or home.is_relative_to(path):
        return f"{shown} holds your entire home folder. Name a project folder inside it instead."
    for item in SENSITIVE_HOME:
        place = home / item
        if _inside(path, place) or place.is_relative_to(path):
            return (
                f"{shown} is or contains {place}, where credentials and browser data are kept, "
                "so Rem won't open it as an agent workspace. If you really want that, open it "
                "yourself with File > Open Folder."
            )
    # Names compare without case, since .GIT is the same folder on macOS and Windows.
    if any(part.casefold() == ".git" for part in path.parts):
        return (
            f"{shown} is in a repository's .git folder, which holds Git's own records and "
            "programs Git runs, not project files. Name the project folder instead."
        )
    for item in SYSTEM_ROOTS:
        place = Path(item)
        if _inside(path, place):
            return f"{shown} is system state ({item}), not a project folder."
    data = data_dir.resolve()
    # Raticode's data root also holds its trusted tools (.gofer-trusted-bin).
    root = data.parent if (data.parent / ".gofer-trusted-bin").is_dir() else data
    if _inside(path, root) or root.is_relative_to(path):
        return (
            f"{shown} is or contains Raticode's own data folder ({root}). Opening it as a "
            "project would let workers edit Rem's records."
        )
    return None


def _os_error(action: str, path: Path, exc: OSError) -> ProjectOpenError:
    if isinstance(exc, PermissionError):
        return ProjectOpenError(
            f"The operating system refused to {action} {path}: permission denied. Choose a "
            "folder your account can write to, or change that folder's permissions."
        )
    reason = exc.strerror or type(exc).__name__
    return ProjectOpenError(f"Couldn't {action} {path}: {reason}.")


def _empty(path: Path) -> bool:
    with os.scandir(path) as entries:
        return next(entries, None) is None


def _git_init(path: Path) -> None:
    try:
        result = run_repository_git(path, "init", "--quiet", timeout=30)
    except FileNotFoundError as exc:
        raise ProjectOpenError(
            f"Created {path}, but git isn't installed, so it has no repository yet."
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise ProjectOpenError(f"Created {path}, but git init didn't finish in time.") from exc
    except OSError as exc:
        raise ProjectOpenError(f"Created {path}, but couldn't run git init: {exc}") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip().splitlines()[-1:] or ["no output"]
        raise ProjectOpenError(f"Created {path}, but git init failed: {detail[0][:300]}")


def prepare_project(
    request: ProjectOpen, *, data_dir: Path, home: Path | None = None
) -> dict[str, Any]:
    """Check, and when asked create, one project folder. Never changes an existing folder.

    Returns ``{root, name, created, git_initialized, existing}``. ``root`` is the
    canonical path that grants and tasks use. Raises ProjectOpenError with the reason.
    """
    raw = Path(os.path.expanduser(request.path))
    if not raw.is_absolute():
        raise ProjectOpenError(f"Use an absolute folder path, not {request.path!r}.")
    # Check the path as written and as the filesystem resolves it, so a symlink
    # can't lead a harmless-looking name into a refused place.
    lexical = Path(os.path.normpath(raw))
    for candidate in (lexical, lexical.resolve()):
        reason = refusal(candidate, data_dir=data_dir, home=home)
        if reason:
            raise ProjectOpenError(reason)
    created = False
    with _create_lock:
        try:
            if os.path.lexists(lexical):
                if not lexical.is_dir():
                    raise ProjectOpenError(
                        f"{lexical} is a file, not a folder. Nothing was changed. Name a "
                        "different path for the project."
                    )
            elif not request.create:
                raise ProjectOpenError(
                    f"{lexical} doesn't exist. Ask Rem to create it as a new project."
                )
            else:
                try:
                    lexical.mkdir(parents=True)
                    created = True
                except FileExistsError:
                    # Something appeared there between the check and mkdir.
                    if not lexical.is_dir():
                        raise ProjectOpenError(
                            f"{lexical} appeared as a file while Rem was creating it. Nothing "
                            "was changed."
                        ) from None
            root = lexical.resolve(strict=True)
        except ProjectOpenError:
            raise
        except OSError as exc:
            raise _os_error("create" if request.create else "open", lexical, exc) from exc
    reason = refusal(root, data_dir=data_dir, home=home)
    if reason:
        raise ProjectOpenError(reason)
    if not os.access(root, os.R_OK | os.X_OK):
        raise ProjectOpenError(
            f"The operating system won't let Raticode read {root}: permission denied."
        )
    try:
        empty = _empty(root)
    except OSError as exc:
        raise _os_error("open", root, exc) from exc
    git_initialized = False
    if request.git_init and (created or empty) and not (root / ".git").exists():
        if not os.access(root, os.W_OK):
            raise ProjectOpenError(
                f"The operating system won't let Raticode write to {root}, so it can't start a "
                "git repository there: permission denied."
            )
        _git_init(root)
        git_initialized = True
    return {
        "root": str(root),
        "name": root.name,
        "created": created,
        "git_initialized": git_initialized,
        "existing": not created and not empty,
    }


def opened_note(opened: list[dict[str, Any]]) -> str:
    """One line per opened folder for Rem's reply, from what actually happened."""
    lines = []
    for item in opened:
        if item["created"]:
            what = "Created and opened"
        elif item.get("already_open"):
            what = "Already open:"
        else:
            what = "Opened"
        extra = (
            " with a new git repository"
            if item["git_initialized"]
            else " as it is; nothing in it was changed"
            if item["existing"] and not item.get("already_open")
            else ""
        )
        lines.append(f"{what} `{item['root']}`{extra}.")
    return "\n".join(lines)
