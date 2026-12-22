"""Project setup for the worktrees Rem creates.

A project describes its setup in ``.raticode/worktree-setup.json``, committed with the
project: a command to run, files and folders to link or copy from the project folder,
and optional overrides per operating system. A repository could carry a harmful
command, so setup only runs in a version the user approved. Approvals are stored per
project, outside the repository, together with the exact text approved. When the file
changes, unattended runs keep using the last approved text until the user approves the
new one. The user approves in the app or, in their own words, in Rem's chat
(``approve_on_instruction``). Chat approves only a version committed on the project's
branch that Raticode noted before the user's message; anything else needs the app.

A project needs no setup file for its installed packages: when it has none, or one the
user hasn't approved, Raticode links the package folders the project folder already has
(``node_modules``, ``.venv``, ``vendor``) into the worktree, found from the manifests and
lockfiles the project commits (``derived_links``). Only links, and only where the
worktree's lockfile matches the project folder's: nothing is installed or run, so this
needs no approval and picks no package manager for the user.

On Linux with bubblewrap, approved setup commands run with the disk read-only
(``credential_mask.WriteLimit``): only the new worktree and a temp folder of the setup's
own, where npm, pip and uv keep their caches, are writable. The worktree's ``.git``
stays read-only, Raticode's credential folders are hidden, and the network stays on for
installs. A folder linked from the project folder stays read-only through its link, so
a command that installs into one fails, and its step names the link. Without bubblewrap
(macOS, Windows, or a Linux computer without it), commands run with the user's full
access, and ``command_access`` says so for the approval card.
"""

from __future__ import annotations

import codecs
import difflib
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlparse
from urllib.request import url2pathname

from gofer.core import credential_mask, trusted_code
from gofer.core.command_slots import scoped_command, slice_environment
from gofer.rattish.trigger_approval import MAX_DIFF_LINES
from gofer.utils.atomic_output import replace_file
from gofer.utils.list_text import and_list
from gofer.utils.paths import resolves_inside
from gofer.utils.process import (
    build_subprocess_env,
    run_repository_git,
    stop_process_tree,
)
from gofer.utils.regular_files import read_regular

CONFIG_PATH = ".raticode/worktree-setup.json"
APPROVALS_FILE = "worktree-setup-approvals.json"
MAX_CONFIG_BYTES = 64 * 1024
MAX_ENTRIES = 50
MAX_COMMANDS = 20
MAX_COMMAND_CHARS = 8000
DEFAULT_TIMEOUT_SECONDS = 900
MAX_TIMEOUT_SECONDS = 7200
OUTPUT_TAIL_CHARS = 6000
MAX_PENDING = 50
# Setup versions Raticode noted per project, with the time it first saw each.
MAX_NOTED = 20
PLATFORMS = ("linux", "macos", "windows")
# Folders package managers install into: the manifests a folder of that kind sits
# beside, and the lockfiles that pin what it holds. Whichever tool installed it.
DERIVED_RULES: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = (
    (
        "node_modules",
        ("package.json",),
        (
            "package-lock.json",
            "npm-shrinkwrap.json",
            "yarn.lock",
            "pnpm-lock.yaml",
            "bun.lock",
            "bun.lockb",
        ),
    ),
    (
        ".venv",
        ("pyproject.toml", "requirements.txt", "setup.py", "setup.cfg", "Pipfile"),
        ("uv.lock", "poetry.lock", "pdm.lock", "Pipfile.lock", "pylock.toml"),
    ),
    ("vendor", ("composer.json",), ("composer.lock",)),
)
DERIVED_MAX_DEPTH = 4
_DERIVED_FOLDERS = {rule[0] for rule in DERIVED_RULES}
SETUP_INSTRUCTED_BY = "Rem, on your instruction"
_KEYS = {"setup", "link", "copy", "timeoutSeconds"}
COMMIT_ID = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")
_TOP_KEYS = _KEYS | {"os", "description", "$schema"}

_lock = threading.Lock()


class SetupConfigError(ValueError):
    pass


def current_platform() -> str:
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _noted_now() -> str:
    # Not rounded down: a version noted just after the user's message must not look as
    # if it came before it.
    return datetime.now(UTC).isoformat(timespec="microseconds")


# Configuration ---------------------------------------------------------------------


def _relative_path(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 500:
        raise SetupConfigError(f"Each {field} entry must be a relative path")
    text = value.strip().replace("\\", "/").rstrip("/")
    path = PurePosixPath(text)
    if (
        not text
        or path.is_absolute()
        or (len(text) > 1 and text[1] == ":")
        or any(part in {"", ".", ".."} for part in path.parts)
        or path.parts[0] == ".git"
        or any(ord(c) < 32 for c in text)
    ):
        raise SetupConfigError(
            f"{field} entry {value!r} must stay inside the project: a relative path "
            "without '..' that isn't in .git"
        )
    return text


def _section(raw: Any, where: str) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise SetupConfigError(f"{where} must be a JSON object")
    allowed = _TOP_KEYS if where == "The setup file" else _KEYS
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise SetupConfigError(f"{where} has unknown field(s): {', '.join(unknown)}")
    section: dict[str, Any] = {}
    if "setup" in raw:
        setup = raw["setup"]
        commands = [setup] if isinstance(setup, str) else setup
        if not isinstance(commands, list) or not all(isinstance(c, str) for c in commands):
            raise SetupConfigError("setup must be a command or a list of commands")
        commands = [c for c in commands if c.strip()]
        if len(commands) > MAX_COMMANDS or any(len(c) > MAX_COMMAND_CHARS for c in commands):
            raise SetupConfigError(
                f"setup allows up to {MAX_COMMANDS} commands of {MAX_COMMAND_CHARS} characters"
            )
        section["setup"] = commands
    for field in ("link", "copy"):
        if field in raw:
            entries = raw[field]
            if not isinstance(entries, list) or len(entries) > MAX_ENTRIES:
                raise SetupConfigError(f"{field} must be a list of up to {MAX_ENTRIES} paths")
            section[field] = [_relative_path(entry, field) for entry in entries]
    if "timeoutSeconds" in raw:
        timeout = raw["timeoutSeconds"]
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, int)
            or not 1 <= timeout <= MAX_TIMEOUT_SECONDS
        ):
            raise SetupConfigError(
                f"timeoutSeconds must be a whole number from 1 to {MAX_TIMEOUT_SECONDS}"
            )
        section["timeoutSeconds"] = timeout
    return section


def parse_config(text: str) -> dict[str, Any]:
    """Validate the setup file's text and return its normalized form."""
    if len(text.encode("utf-8")) > MAX_CONFIG_BYTES:
        raise SetupConfigError(f"The setup file is larger than {MAX_CONFIG_BYTES // 1024} KB")
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SetupConfigError(f"The setup file isn't valid JSON: {exc}") from exc
    config = _section(raw, "The setup file")
    overrides = raw.get("os", {})
    if not isinstance(overrides, dict):
        raise SetupConfigError("os must map linux, macos or windows to overrides")
    unknown = sorted(set(overrides) - set(PLATFORMS))
    if unknown:
        raise SetupConfigError(
            f"os has unknown platform(s): {', '.join(unknown)}. Use linux, macos or windows"
        )
    config["os"] = {name: _section(value, f"os.{name}") for name, value in overrides.items()}
    return config


def effective_config(config: dict[str, Any], platform: str | None = None) -> dict[str, Any]:
    """The settings for one operating system: its override replaces the fields it sets."""
    platform = platform or current_platform()
    merged = {key: config[key] for key in _KEYS if key in config}
    merged.update(config.get("os", {}).get(platform, {}))
    return {
        "platform": platform,
        "setup": list(merged.get("setup", [])),
        "link": list(merged.get("link", [])),
        "copy": list(merged.get("copy", [])),
        "timeoutSeconds": int(merged.get("timeoutSeconds", DEFAULT_TIMEOUT_SECONDS)),
    }


def read_file(folder: Path | str) -> dict[str, Any] | None:
    """The setup file in a folder: its text, hash and parsed form, or None when absent."""
    path = Path(folder) / CONFIG_PATH
    try:
        if path.is_symlink() or not path.is_file():
            return None
        if path.stat().st_size > MAX_CONFIG_BYTES:
            return {
                "path": str(path),
                "text": "",
                "sha256": "",
                "error": f"The setup file is larger than {MAX_CONFIG_BYTES // 1024} KB",
            }
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return {"path": str(path), "text": "", "sha256": "", "error": str(exc)}
    entry: dict[str, Any] = {"path": str(path), "text": text, "sha256": sha256_text(text)}
    try:
        entry["config"] = parse_config(text)
    except SetupConfigError as exc:
        entry["error"] = str(exc)
    return entry


# Project identity and approvals ----------------------------------------------------


def _git(cwd: Path, *args: str) -> str:
    result = run_repository_git(cwd, *args, timeout=30)
    if result.returncode:
        raise OSError(result.stderr.strip() or "git failed")
    return result.stdout.strip()


def project_key(project: Path | str) -> str:
    """One name for a project across all of its worktrees.

    It is the repository's shared git folder plus the project's place inside the
    repository, so approving in the main checkout also covers worktrees of it.
    """
    folder = Path(project).resolve()
    try:
        common = Path(_git(folder, "rev-parse", "--path-format=absolute", "--git-common-dir"))
        top = Path(_git(folder, "rev-parse", "--show-toplevel")).resolve()
        inside = folder.relative_to(top).as_posix()
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return f"folder:{folder}"
    return f"git:{common.resolve()}#{'' if inside == '.' else inside}"


class Approvals:
    """The user's setup approvals, one per project, in the data folder (mode 600)."""

    def __init__(self, data_dir: Path | str) -> None:
        self.path = Path(data_dir) / APPROVALS_FILE

    def _read(self) -> dict[str, Any]:
        try:
            document = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"version": 1, "projects": {}, "pending": {}}
        if not isinstance(document, dict) or document.get("version") != 1:
            return {"version": 1, "projects": {}, "pending": {}}
        document.setdefault("projects", {})
        document.setdefault("pending", {})
        return document

    def _write(self, document: dict[str, Any]) -> None:
        from gofer.ui.headless import write_private_file

        write_private_file(self.path, json.dumps(document, indent=2, sort_keys=True))

    def get(self, key: str) -> dict[str, Any] | None:
        with _lock:
            record = self._read()["projects"].get(key)
        return dict(record) if isinstance(record, dict) else None

    def pending(self) -> list[dict[str, Any]]:
        with _lock:
            document = self._read()
        return sorted(
            (
                {"key": key, **value}
                for key, value in document["pending"].items()
                if isinstance(value, dict)
            ),
            key=lambda item: str(item.get("seenAt") or ""),
            reverse=True,
        )

    def pending_for(self, key: str) -> dict[str, Any] | None:
        with _lock:
            value = self._read()["pending"].get(key)
        return dict(value) if isinstance(value, dict) else None

    def first_noted(self, key: str, digest: str) -> str | None:
        """When Raticode first noted this version of the project's setup, or None."""
        with _lock:
            noted = self._read().get("noted")
        entry = noted.get(key, {}).get(digest) if isinstance(noted, dict) else None
        return str(entry) if isinstance(entry, str) else None

    def note_seen(self, key: str, digest: str) -> str:
        """Record the first time Raticode saw this version; that time, kept from then on.

        Rem's chat approves a version only when this time comes before the user's
        message: the file's own date is the worker's to set, this one isn't.
        """
        with _lock:
            document = self._read()
            first = self._note(document, key, digest)
            if first is None:
                return str(document["noted"][key][digest])
            self._write(document)
            return first

    @staticmethod
    def _note(document: dict[str, Any], key: str, digest: str) -> str | None:
        """Add ``digest`` to ``document``'s noted versions; its time, or None if it was
        already there (nothing to write)."""
        noted = document.get("noted")
        if not isinstance(noted, dict):
            noted = document["noted"] = {}
        versions = noted.get(key)
        if not isinstance(versions, dict):
            versions = noted[key] = {}
        if isinstance(versions.get(digest), str):
            return None
        versions[digest] = _noted_now()
        for old in sorted(versions, key=lambda d: str(versions[d]))[: -MAX_NOTED or None]:
            versions.pop(old, None)
        return str(versions[digest])

    def note_pending(
        self, key: str, project: str, text: str, digest: str, source: str, commit: str = ""
    ) -> None:
        with _lock:
            document = self._read()
            pending = document["pending"]
            earlier = pending.get(key)
            same = isinstance(earlier, dict) and earlier.get("sha256") == digest
            self._note(document, key, digest)
            pending[key] = {
                "projectPath": project,
                "sha256": digest,
                "text": text,
                # The first time it was noted, not the latest worktree that found it.
                "seenAt": str(earlier.get("seenAt")) if same and earlier else _noted_now(),
                "source": source,
                **({"commit": commit} if commit else {}),
            }
            if len(pending) > MAX_PENDING:
                for old in sorted(pending, key=lambda k: str(pending[k].get("seenAt")))[
                    : len(pending) - MAX_PENDING
                ]:
                    pending.pop(old, None)
            self._write(document)

    def approve(
        self, key: str, project: str, text: str, extra: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        parse_config(text)
        record = {
            **(extra or {}),
            "projectPath": project,
            "sha256": sha256_text(text),
            "text": text,
            "approvedAt": _now(),
            # What the approval card said the commands could change (``command_access``):
            # an approval to run write-limited never becomes one to run with full access.
            "writeLimited": command_access()["limited"],
        }
        with _lock:
            document = self._read()
            document["projects"][key] = record
            if document["pending"].get(key, {}).get("sha256") == record["sha256"]:
                document["pending"].pop(key, None)
            self._write(document)
        return record

    def revoke(self, key: str) -> bool:
        with _lock:
            document = self._read()
            removed = document["projects"].pop(key, None) is not None
            document["pending"].pop(key, None)
            if removed:
                self._write(document)
        return removed


def _write_limit_reason(
    platform: str | None = None, which: Callable[[str], str | None] | None = None
) -> str | None:
    """Why setup commands can't run write-limited here, or None when they do."""
    if not (platform or sys.platform).startswith("linux"):
        return "Raticode limits them only on Linux, with bubblewrap"
    if (which or shutil.which)("bwrap") is None:
        return "bubblewrap (bwrap) isn't installed"
    if not credential_mask.ENABLED:
        # Only the test suite turns the mask off (tests/conftest.py).
        return "Raticode's sandbox for setup commands is off"
    return None


def command_access(
    platform: str | None = None, which: Callable[[str], str | None] | None = None
) -> dict[str, Any]:
    """What approved setup commands may change on this computer, for the approval card.

    ``limited`` when they run write-limited in bubblewrap (``apply``); ``summary`` says
    it in a sentence for the app, the CLI and Rem's chat.
    """
    reason = _write_limit_reason(platform, which)
    if reason is None:
        return {
            "limited": True,
            "summary": "Setup commands run as you, with the network on, and can change only "
            "the new worktree and a temporary folder: the rest of this computer, including "
            "the project folder and what its links point to, is read-only to them.",
        }
    return {
        "limited": False,
        "summary": "Setup commands run as you with full access on this computer, outside "
        f"the agent's sandbox: {reason}.",
    }


def lost_write_limit(record: dict[str, Any] | None) -> str | None:
    """Why an approval to run setup commands write-limited can't be kept now, or None.

    The record's ``writeLimited`` is what the approval card said; an approval from before
    Raticode stored it counts as write-limited on Linux, where the card said so whenever
    bubblewrap was installed. Its commands then wait for the user to approve again with
    full access rather than run that way unseen. A setup that runs no commands here
    keeps its approval: links and copies don't depend on the limit.
    """
    if not isinstance(record, dict):
        return None
    limited = record.get("writeLimited")
    if limited is None:
        limited = sys.platform.startswith("linux")
    reason = _write_limit_reason() if limited is True else None
    if reason is None:
        return None
    try:
        commands = effective_config(parse_config(str(record.get("text"))))["setup"]
    except SetupConfigError:
        return None
    return reason if commands else None


def status(data_dir: Path | str, project: Path | str) -> dict[str, Any]:
    """What the app shows for a project: its setup file and whether it's approved."""
    folder = Path(project)
    if not folder.is_dir():
        raise ValueError(f"Project folder not found: {project}")
    key = project_key(folder)
    approvals = Approvals(data_dir)
    current = read_file(folder)
    approved = approvals.get(key)
    pending = approvals.pending_for(key)
    if pending and approved and pending.get("sha256") == approved.get("sha256"):
        pending = None
    if current is None:
        state = "none"
    elif current.get("error"):
        state = "invalid"
    elif approved and approved.get("sha256") == current["sha256"]:
        # Approved to run write-limited, which this computer can't do any more: the same
        # file waits for the user to approve it again with full access.
        state = "access_changed" if lost_write_limit(approved) else "approved"
    elif approved:
        state = "changed"
    else:
        state = "unapproved"
    file: dict[str, Any] | None = None
    if current is not None:
        file = {k: current[k] for k in ("path", "text", "sha256", "error") if k in current}
        if current.get("config"):
            file["effective"] = effective_config(current["config"])
    if pending and current and pending.get("sha256") == current.get("sha256"):
        pending = None
    if pending:
        try:
            pending["effective"] = effective_config(parse_config(str(pending.get("text"))))
        except SetupConfigError as exc:
            pending["error"] = str(exc)
    # The version waiting for approval, as the review picks it (worktreeSetup.js
    # setupCandidate): the one a new worktree found, else the project's file.
    candidate = (
        pending
        if pending and not pending.get("error")
        else file
        if file and not file.get("error") and state != "approved"
        else None
    )
    return {
        "project": str(folder),
        "key": key,
        "configPath": CONFIG_PATH,
        "platform": current_platform(),
        "commandAccess": command_access(),
        "state": state,
        "file": file,
        "approved": approved,
        # Why the approved commands no longer run (they were approved write-limited), or None.
        "writeLimitLost": lost_write_limit(approved),
        "pending": pending,
        # What changed since the approved version, or None for a first setup or the same text.
        "changes": changes_since_approval(approved, candidate),
    }


def changes_since_approval(
    approved: dict[str, Any] | None, candidate: dict[str, Any] | None
) -> dict[str, Any] | None:
    """A unified diff from the approved setup text to the one waiting, cut at
    ``MAX_DIFF_LINES`` lines, or None when there was no approval or the text is the same."""
    if not approved or not candidate or candidate.get("sha256") == approved.get("sha256"):
        return None
    lines = list(
        difflib.unified_diff(
            str(approved.get("text") or "").splitlines(),
            str(candidate.get("text") or "").splitlines(),
            fromfile=f"approved/{CONFIG_PATH}",
            tofile=f"now/{CONFIG_PATH}",
            lineterm="",
        )
    )
    return {
        "diff": "\n".join(lines[:MAX_DIFF_LINES]),
        "truncated": len(lines) > MAX_DIFF_LINES,
    }


def approve(data_dir: Path | str, project: Path | str, digest: str) -> dict[str, Any]:
    """Approve the setup text whose hash the user reviewed: the project's file or the
    version a new worktree found."""
    folder = Path(project)
    if not folder.is_dir():
        raise ValueError(f"Project folder not found: {project}")
    if not isinstance(digest, str) or len(digest) != 64:
        raise ValueError("sha256 must be the hash of the setup you reviewed")
    key = project_key(folder)
    approvals = Approvals(data_dir)
    candidates = [read_file(folder), approvals.pending_for(key)]
    text = next(
        (
            str(item["text"])
            for item in candidates
            if item and item.get("sha256") == digest and item.get("text")
        ),
        None,
    )
    if text is None:
        raise ValueError("The setup changed since you reviewed it. Review it again.")
    try:
        approvals.approve(key, str(folder), text)
    except SetupConfigError as exc:
        raise ValueError(str(exc)) from exc
    return status(data_dir, folder)


def _when(value: Any) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def branch_tip(folder: Path | str, branch: str | None = None) -> dict[str, str] | None:
    """The tip of the project's branch, read from its repository as Raticode records it.

    ``branch`` is the project's recorded branch: its landing branch decision when it has
    one, else (None) the branch the project folder has checked out, as the repository's
    own git folder names it. Returns ``git_dir`` (the shared git folder every later read
    goes to with ``--git-dir``), ``branch``, ``commit`` and ``prefix`` (the project's
    folder inside the repository), or None outside git, on a detached checkout, or when
    the branch doesn't exist.
    """
    from gofer.ui.rem_project_checks import NoFreshWorktree, recorded_commit, recorded_work

    folder = Path(folder)
    try:
        if not branch:
            branch = recorded_work(folder).branch
        if not branch:
            return None
        tip = recorded_commit(folder, folder, branch)
    except (NoFreshWorktree, OSError, ValueError):
        return None
    return {"git_dir": tip.git_dir, "branch": branch, "commit": tip.commit, "prefix": tip.prefix}


def _committed_text(tip: dict[str, str], commit: str) -> str | None:
    """The setup file as ``commit`` holds it in the recorded repository, never the
    working file; None when the commit has none or it can't be read."""
    if not COMMIT_ID.match(commit):
        return None
    spec = f"{commit}:{tip['prefix']}{CONFIG_PATH}"
    try:
        size = run_repository_git(tip["git_dir"], "cat-file", "-s", spec, timeout=30, git_dir=True)
        if size.returncode or int(size.stdout.strip() or 0) > MAX_CONFIG_BYTES:
            return None
        shown = run_repository_git(
            tip["git_dir"], "show", "--no-textconv", spec, timeout=30, git_dir=True
        )
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    return None if shown.returncode else shown.stdout


def _on_branch(tip: dict[str, str], commit: str) -> bool:
    if not COMMIT_ID.match(commit):
        return False
    try:
        result = run_repository_git(
            tip["git_dir"],
            "merge-base",
            "--is-ancestor",
            commit,
            tip["commit"],
            timeout=30,
            git_dir=True,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def committed_versions(
    approvals: Approvals, key: str, tip: dict[str, str], *, note: bool = False
) -> list[dict[str, Any]]:
    """The setup versions Rem's chat may approve for a project: committed on its branch.

    One is the file at the branch's tip. The other is the version a fresh worktree found
    (``prepare``) when the commit it was checked out from is on the branch and holds that
    exact text. Both are read from the recorded repository. ``seenAt`` is when Raticode
    first noted the version, or None if it never did; ``note`` records the tip's version
    as seen now when it wasn't yet (Rem's chat listing it to the user).
    """
    found: list[dict[str, Any]] = []
    text = _committed_text(tip, tip["commit"])
    if text:
        digest = sha256_text(text)
        seen = approvals.note_seen(key, digest) if note else approvals.first_noted(key, digest)
        found.append(
            {
                "sha256": digest,
                "text": text,
                "commit": tip["commit"],
                "found_in": f"committed on {tip['branch']}",
                "seenAt": seen,
            }
        )
    pending = approvals.pending_for(key) or {}
    commit = str(pending.get("commit") or "")
    digest = str(pending.get("sha256") or "")
    if commit and digest and all(item["sha256"] != digest for item in found):
        text = _committed_text(tip, commit) if _on_branch(tip, commit) else None
        if text and sha256_text(text) == digest:
            times = [
                (at, str(raw))
                for raw in (pending.get("seenAt"), approvals.first_noted(key, digest))
                if (at := _when(raw)) is not None
            ]
            found.append(
                {
                    "sha256": digest,
                    "text": text,
                    "commit": commit,
                    "found_in": f"a new worktree ({pending.get('source')}) of commit "
                    f"{commit[:12]} on {tip['branch']}",
                    "seenAt": min(times)[1] if times else None,
                }
            )
    return found


def waiting(
    data_dir: Path | str,
    projects: list[str],
    limit: int = 10,
    branch_of: Callable[[str], str | None] | None = None,
) -> list[dict[str, Any]]:
    """Setup versions Rem's chat could approve, for its records.

    Only versions committed on each project's recorded branch (``committed_versions``):
    the open ``projects`` and those a new worktree found. An uncommitted file in the
    project folder, or a version only a worktree holds, waits for a click in the app and
    isn't listed. Each names its exact ``sha256``, which an approval in chat must quote,
    and what it runs, links and copies on this computer. Listing a version notes when
    Raticode first saw it. ``branch_of`` gives a project's landing branch, if it has one.
    """
    approvals = Approvals(data_dir)
    roots = list(projects) + [str(p.get("projectPath") or "") for p in approvals.pending()]
    access = command_access()["summary"]
    found: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for root in dict.fromkeys(r for r in roots if r and Path(r).is_dir()):
        if len(found) >= limit:
            break
        try:
            tip = branch_tip(root, branch_of(root) if branch_of else None)
            if tip is None:
                continue
            key = project_key(root)
            approved = approvals.get(key) or {}
            versions = committed_versions(approvals, key, tip, note=True)
        except (OSError, ValueError):
            continue
        # The approved version waits again when it was approved write-limited and this
        # computer can't limit it any more.
        lost = lost_write_limit(approved)
        for version in versions:
            again = lost is not None and version["sha256"] == approved.get("sha256")
            if (version["sha256"] == approved.get("sha256") and not again) or (
                key,
                version["sha256"],
            ) in seen:
                continue
            try:
                effective = effective_config(parse_config(version["text"]))
            except SetupConfigError:
                continue
            seen.add((key, version["sha256"]))
            found.append(
                {
                    "project": str(Path(root)),
                    "sha256": version["sha256"],
                    "found_in": version["found_in"],
                    "state": "access_changed"
                    if again
                    else ("changed" if approved else "unapproved"),
                    "runs": effective["setup"],
                    "links": effective["link"],
                    "copies": effective["copy"],
                    **({"access": access} if effective["setup"] else {}),
                }
            )
    return found[:limit]


def approve_on_instruction(
    data_dir: Path | str,
    project: Path | str,
    digest: str,
    *,
    message: dict[str, Any],
    reason: str = "",
    branch: str | None = None,
) -> dict[str, Any]:
    """Approve a setup version because the user said so in their own chat message.

    ``message`` is the user's chat message Rem is answering (``id``, ``body``,
    ``created_at``). Only Rem's chat turn for a message the user typed, on the computer or
    their phone, calls this; no tool, token, worker or route reaches it. Like an approval
    in the app it is bound to the exact text: ``digest`` must be the hash of a version
    committed on the project's recorded branch (``branch``, see ``branch_tip``), read
    from the repository with git rather than from the working file
    (``committed_versions``). Raticode must have noted that version before the user sent
    the message, by its own clock: a file's modification time is the worker's to set. An
    uncommitted or worker-only version waits for a click in the app, where the commands
    are shown in full.
    """
    if not str(message.get("id") or "").strip() or not str(message.get("body") or "").strip():
        raise ValueError("Only the user's own chat message can approve, so nothing was approved")
    folder = Path(project)
    if not folder.is_dir():
        raise ValueError(f"Project folder not found: {project}")
    if not isinstance(digest, str) or len(digest) != 64:
        raise ValueError("sha256 must be the hash of the setup waiting for approval")
    sent = _when(message.get("created_at"))
    if sent is None:
        raise ValueError("Your message has no time, so nothing was approved")
    key = project_key(folder)
    approvals = Approvals(data_dir)
    tip = branch_tip(folder, branch)
    versions = committed_versions(approvals, key, tip) if tip else []
    matching = [version for version in versions if version["sha256"] == digest]
    if not matching:
        current = read_file(folder) or {}
        pending = approvals.pending_for(key) or {}
        if digest in {current.get("sha256"), pending.get("sha256")}:
            where = f"on {tip['branch']}" if tip else "on the project's branch"
            raise ValueError(
                f"That setup isn't committed {where}, so only a click in the app can approve "
                "it, where its commands are shown in full. Review it in the project's setup"
            )
        raise ValueError(
            "That setup isn't the one waiting any more: it changed, so it needs your okay again"
        )
    before = [
        version
        for version in matching
        if (at := _when(version.get("seenAt"))) is not None and at <= sent
    ]
    if not before:
        raise ValueError(
            "Raticode first saw that setup after your message, so it keeps waiting for your okay"
        )
    extra = {
        "approvedBy": SETUP_INSTRUCTED_BY,
        "instruction": {
            "messageId": str(message.get("id") or ""),
            "at": str(message.get("created_at") or ""),
            **({"reason": reason.strip()[:300]} if reason.strip() else {}),
        },
        "commit": before[0]["commit"],
    }
    try:
        approvals.approve(key, str(folder), before[0]["text"], extra)
    except SetupConfigError as exc:
        raise ValueError(str(exc)) from exc
    return status(data_dir, folder)


def revoke(data_dir: Path | str, project: Path | str) -> dict[str, Any]:
    folder = Path(project)
    if not folder.is_dir():
        raise ValueError(f"Project folder not found: {project}")
    Approvals(data_dir).revoke(project_key(folder))
    return status(data_dir, folder)


# Running setup ---------------------------------------------------------------------


def _ignored(worktree: Path, relative: str) -> bool:
    try:
        result = run_repository_git(worktree, "check-ignore", "-q", relative, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


EXCLUDE_COMMENT = (
    "# Raticode wrote these lines for worktree package links: each names a folder Git "
    "already ignores, so a link to it is ignored too."
)
_exclude_lock = threading.Lock()


def _exclude_line(worktree: Path, relative: str) -> tuple[Path, str] | None:
    """The repository's shared ``info/exclude`` and the anchored line naming
    ``relative`` exactly, or None when either can't be worked out, or the path has
    characters that would make the line a pattern or more than one line."""
    try:
        common = _git(worktree, "rev-parse", "--path-format=absolute", "--git-common-dir")
        prefix = _git(worktree, "rev-parse", "--show-prefix")
    except (OSError, subprocess.TimeoutExpired):
        return None
    line = f"/{prefix}{relative}"
    if any(char in line for char in "\n\r\\*?[") or line != line.strip():
        return None
    return Path(common) / "info" / "exclude", line


def _ignored_as_link(worktree: Path, relative: str) -> bool:
    """Whether Git ignores a link to a folder at ``relative``, once it is made to.

    A ``node_modules/`` rule matches only folders, and Git sees a link as a file, so the
    link would show up as a change. Then the exact anchored line ``/<path>`` goes into
    the repository's shared ``info/exclude``, once, under one comment line. It ignores
    only a name Git already ignores as a folder, so no checkout's status changes, and
    ``.gitignore`` is never edited. A path Git doesn't ignore at all is left alone. Run
    it before the link exists: Git refuses ``<path>/`` once it is a link.
    """
    if _ignored(worktree, relative):
        return True
    if not _ignored(worktree, f"{relative}/"):
        return False
    found = _exclude_line(worktree, relative)
    if found is None:
        return False
    exclude, line = found
    with _exclude_lock:
        try:
            lines = exclude.read_text(encoding="utf-8").splitlines() if exclude.is_file() else []
        except (OSError, UnicodeDecodeError):
            return False
        if line in lines:
            return _ignored(worktree, relative)
        if EXCLUDE_COMMENT in lines:
            # Keep Raticode's lines together, right under its comment.
            at = lines.index(EXCLUDE_COMMENT) + 1
            while at < len(lines) and lines[at].startswith("/"):
                at += 1
            lines.insert(at, line)
        else:
            lines += [EXCLUDE_COMMENT, line]
        # The shared .git is outside this worktree, so the write goes through the one
        # writer that never follows a link planted at its temporary name. Git writes
        # info/exclude as 0644; it keeps that mode.
        try:
            replace_file(exclude, ("\n".join(lines) + "\n").encode("utf-8"), mode=0o644)
        except OSError:
            return False
    return _ignored(worktree, relative)


def _remove(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink(missing_ok=True)
    elif path.is_dir():
        shutil.rmtree(path, ignore_errors=True)


def _place(kind: str, relative: str, source: Path, worktree: Path) -> dict[str, Any]:
    step: dict[str, Any] = {"kind": kind, "path": relative, "ok": False}
    origin = source / relative
    target = worktree / relative
    if not origin.exists() and not origin.is_symlink():
        step["detail"] = f"{relative} doesn't exist in the project folder"
        return step
    if target.exists() or target.is_symlink():
        step.update(ok=True, skipped=True, detail="Already in the worktree; left as it is")
        return step
    if kind == "link" and origin.is_dir():
        # Before the link exists: Git won't check ``<path>/`` once it is a link.
        _ignored_as_link(worktree, relative)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if kind == "link":
            target.symlink_to(origin.resolve(), target_is_directory=origin.is_dir())
        elif origin.is_dir():
            shutil.copytree(origin, target, symlinks=True)
        else:
            shutil.copy2(origin, target, follow_symlinks=False)
    except OSError as exc:
        _remove(target)
        step["detail"] = f"Couldn't {kind} {relative}: {exc}"
        return step
    if not _ignored(worktree, relative):
        # A worker's changes are committed with ``git add -A``; an unignored link or copy
        # (an .env file, say) would land on the branch.
        _remove(target)
        step["detail"] = (
            f"{relative} isn't ignored by git, so it would be committed with the worktree's "
            "changes. Add it to .gitignore."
        )
        return step
    step["ok"] = True
    return step


def _tracked(worktree: Path) -> list[str]:
    try:
        result = run_repository_git(worktree, "ls-files", "-z", timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [name for name in result.stdout.split("\0") if name] if not result.returncode else []


def _same_file(first: Path, second: Path) -> bool:
    try:
        if not first.is_file() or not second.is_file():
            return False
        if first.stat().st_size != second.stat().st_size:
            return False
        return first.read_bytes() == second.read_bytes()
    except OSError:
        return False


def _pins(
    tracked: set[str], folder: PurePosixPath, manifests: tuple[str, ...], locks: tuple[str, ...]
) -> list[str]:
    """The files that say what a package folder holds: the nearest lockfiles at or above
    ``folder`` (a workspace keeps one at its root), else the manifests beside it."""
    for level in (folder, *folder.parents):
        found = [
            (level / lock).as_posix() for lock in locks if (level / lock).as_posix() in tracked
        ]
        if found:
            return found
    return [
        (folder / name).as_posix() for name in manifests if (folder / name).as_posix() in tracked
    ]


def _editable_in_venv(venv: Path, project: Path) -> str | None:
    """The first package in a virtual environment installed in editable mode from inside
    ``project`` (``pip install -e .``, ``uv sync`` of the project itself), from the
    ``direct_url.json`` each installed distribution keeps."""
    found = sorted(venv.glob("lib/python*/site-packages/*.dist-info/direct_url.json"))
    found += sorted(venv.glob("Lib/site-packages/*.dist-info/direct_url.json"))
    for record in found:
        try:
            if record.stat().st_size > MAX_CONFIG_BYTES:
                continue
            data = json.loads(record.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or not isinstance(data.get("dir_info"), dict):
            continue
        url = data.get("url")
        if data["dir_info"].get("editable") is not True or not isinstance(url, str):
            continue
        parsed = urlparse(url)
        if parsed.scheme != "file" or parsed.netloc not in ("", "localhost"):
            continue
        if resolves_inside(Path(url2pathname(parsed.path)), project):
            return record.parent.name.removesuffix(".dist-info").split("-")[0]
    return None


def _workspace_link_in_node_modules(modules: Path, project: Path) -> str | None:
    """The first package in ``node_modules`` that is a link back into ``project``, as npm,
    yarn and pnpm workspaces make for the project's own packages. pnpm's links into its
    own store inside ``node_modules`` don't count."""
    own = modules.resolve()

    def entries(folder: Path) -> list[Path]:
        try:
            return sorted(folder.iterdir())
        except OSError:
            return []

    for entry in entries(modules):
        if entry.name.startswith("."):
            continue
        candidates = [entry]
        if entry.name.startswith("@") and not entry.is_symlink():
            candidates = entries(entry)
        for package in candidates:
            if not package.is_symlink() or not resolves_inside(package, project):
                continue
            if not resolves_inside(package, own):
                return package.relative_to(modules).as_posix()
    return None


# ``'App\\' => array($baseDir . '/src'),`` in Composer's generated autoload maps: a key
# loaded from the project folder itself rather than from vendor.
_COMPOSER_BASEDIR = re.compile(
    r"'((?:[^'\\]|\\.)*)'\s*=>\s*(?:array\(\s*)?\$baseDir\s*\.\s*'([^']*)'"
)


def _project_code_in_vendor(vendor: Path) -> str | None:
    """The first of the project's own classes or files Composer's autoloader in ``vendor``
    loads from the project folder (``$baseDir``)."""
    for name in ("autoload_psr4.php", "autoload_classmap.php", "autoload_files.php"):
        try:
            with (vendor / "composer" / name).open(encoding="utf-8", errors="replace") as lines:
                for line in lines:
                    match = _COMPOSER_BASEDIR.search(line)
                    if not match:
                        continue
                    key = match.group(1).replace("\\\\", "\\")
                    path = match.group(2).strip("/")
                    # Files are keyed by a hash, and psr-4's '' prefix (every namespace)
                    # has no name of its own: name where the code is instead.
                    if name == "autoload_files.php" or not key:
                        return path or "the project folder's classes"
                    return key
        except OSError:
            continue
    return None


def _loads_project_code(installs: str, origin: Path, project: Path) -> str | None:
    """The first package in a package folder that loads the project folder's own code. A
    worktree linked to that folder would run the project folder's code, not its own."""
    if installs == ".venv":
        return _editable_in_venv(origin, project)
    if installs == "node_modules":
        return _workspace_link_in_node_modules(origin, project)
    if installs == "vendor":
        return _project_code_in_vendor(origin)
    return None


# Lockfiles and package lists are read whole to compare versions; past this, not at all.
MAX_PIN_FILE_BYTES = 32 * 1024 * 1024
# ``Django==5.2.19`` or ``requests[socks] == 2.32.3 ; python_version < "3.13"`` in a
# requirements file: an exact pin, with its environment marker if it has one.
_REQUIREMENT_PIN = re.compile(
    r"([A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)\s*(?:\[[^\]]*\])?\s*===?\s*"
    r"([A-Za-z0-9][A-Za-z0-9.+!_-]*)\s*(;.*)?"
)


def _python_name(name: str) -> str:
    """A Python package name as PEP 503 compares them: ``Typing_Extensions`` and
    ``typing-extensions`` are the same package."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _read_pin_file(path: Path) -> str | None:
    """The text of a pin file or an installed ``package.json``, or None. A worker can
    commit a link or leave a FIFO where one is, so a link is never followed and a FIFO is
    never waited on (``read_regular``)."""
    data = read_regular(path, MAX_PIN_FILE_BYTES)
    if data is None or len(data) > MAX_PIN_FILE_BYTES:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


# A pin: the name as the pin file writes it, every version it locks for that name, and
# whether a folder without the package still matches (another platform's or an optional
# package the lockfile also lists).
_Pin = tuple[str, set[str], bool]


def _python_lock_pins(text: str) -> dict[str, _Pin]:
    """``uv.lock`` and ``poetry.lock``: each ``[[package]]`` name and version. Every
    version of a name counts (uv.lock splits one package by environment markers), and a
    locked package may be missing: these lockfiles also list other platforms' packages and
    optional groups, and which of them belong in this folder can't be told without
    resolving the markers."""
    import tomllib

    try:
        document = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return {}
    packages = document.get("package")
    pins: dict[str, _Pin] = {}
    for entry in packages if isinstance(packages, list) else []:
        if not isinstance(entry, dict):
            continue
        name, version, origin = entry.get("name"), entry.get("version"), entry.get("source")
        if not isinstance(name, str) or not isinstance(version, str):
            continue
        if isinstance(origin, dict) and {"editable", "virtual", "directory"} & set(origin):
            # The project's own packages, which the project folder may install from its
            # own files or not at all.
            continue
        pins.setdefault(_python_name(name), (name, set(), True))[1].add(version)
    return pins


def _requirements_pins(text: str) -> dict[str, _Pin]:
    """Exact ``name==version`` lines of a requirements file. A pin with an environment
    marker may be missing (it may be for another platform)."""
    pins: dict[str, _Pin] = {}
    for line in text.replace("\\\n", " ").splitlines():
        line = re.split(r"(?:^|\s)#", line, maxsplit=1)[0]
        # ``--hash=...`` and other per-line options.
        line = re.split(r"\s--?[A-Za-z]", f" {line}", maxsplit=1)[0].strip()
        match = _REQUIREMENT_PIN.fullmatch(line)
        if not match:
            continue
        name, version, marker = match.groups()
        key = _python_name(name)
        _, versions, optional = pins.get(key, (name, set(), True))
        pins[key] = (name, versions | {version}, optional and marker is not None)
    return pins


def _npm_lock_pins(text: str, prefix: str) -> dict[str, _Pin]:
    """``package-lock.json``'s top-level entries for the ``node_modules`` at ``prefix``
    (``node_modules/`` beside the lockfile), as ``frontend/dev/installed-packages.cjs``
    checks them: workspace links are left out, and optional packages and packages only
    there as another's peer may be missing."""
    try:
        document = json.loads(text)
    except ValueError:
        return {}
    packages = document.get("packages") if isinstance(document, dict) else None
    pins: dict[str, _Pin] = {}
    for key, entry in packages.items() if isinstance(packages, dict) else ():
        if not key.startswith(prefix) or not isinstance(entry, dict) or entry.get("link"):
            continue
        name = key[len(prefix) :]
        version = entry.get("version")
        if not name or "/node_modules/" in f"/{name}/" or not isinstance(version, str):
            continue
        # ``node_modules/../../x``: a name that would read outside node_modules.
        if {"", ".", ".."} & set(re.split(r"[/\\]", name)):
            continue
        optional = bool(entry.get("optional") or entry.get("peer"))
        pins[name] = (name, {version}, optional)
    return pins


def _installed_python(venv: Path) -> dict[str, set[str]]:
    """The versions of each package in a virtual environment, from the names of its
    ``*.dist-info`` folders (``Django-5.0.1.dist-info``)."""
    found = list(venv.glob("lib/python*/site-packages/*.dist-info"))
    found += list(venv.glob("Lib/site-packages/*.dist-info"))
    installed: dict[str, set[str]] = {}
    for record in found:
        name, _, version = record.name.removesuffix(".dist-info").rpartition("-")
        if name and version:
            installed.setdefault(_python_name(name), set()).add(version)
    return installed


def _installed_npm(modules: Path, name: str) -> str | None:
    """The version ``node_modules/<name>/package.json`` says, or None when it isn't there."""
    text = _read_pin_file(modules / name / "package.json")
    try:
        document = json.loads(text) if text is not None else None
    except ValueError:
        return None
    version = document.get("version") if isinstance(document, dict) else None
    return version if isinstance(version, str) else None


def _package_mismatch(relative: str, origin: Path, pins: list[str], worktree: Path) -> str | None:
    """The first package in the installed folder ``origin`` (``relative`` in the project)
    that is missing or at another version than a pin file in ``pins`` locks, said as
    "the project folder's .venv has Django 5.0.1, requirements.txt pins 5.2.19". Only
    what is installed is read: nothing is run. Pin files without exact versions (a
    ``pyproject.toml`` range, ``yarn.lock``) aren't compared."""
    installs = PurePosixPath(relative).name
    folder = PurePosixPath(relative).parent
    for pin in pins:
        path = PurePosixPath(pin)
        text = _read_pin_file(worktree / pin)
        if text is None:
            continue
        if installs == ".venv" and path.name in ("uv.lock", "poetry.lock"):
            locked = _python_lock_pins(text)
        elif installs == ".venv" and path.name == "requirements.txt":
            locked = _requirements_pins(text)
        elif installs == "node_modules" and path.name in (
            "package-lock.json",
            "npm-shrinkwrap.json",
        ):
            # A workspace's lockfile sits above the folder: its entries say where.
            if not folder.is_relative_to(path.parent):
                continue
            under = folder.relative_to(path.parent).as_posix()
            locked = _npm_lock_pins(text, ("" if under == "." else f"{under}/") + "node_modules/")
        else:
            continue
        python = _installed_python(origin) if installs == ".venv" else {}
        for key, (name, versions, optional) in locked.items():
            if installs == ".venv":
                have = python.get(key, set())
            else:
                one = _installed_npm(origin, name)
                have = {one} if one is not None else set()
            if have & versions or (not have and optional):
                continue
            wanted = " or ".join(sorted(versions))
            held = f"{name} {' and '.join(sorted(have))}" if have else f"no {name}"
            return f"the project folder's {relative} has {held}, {pin} pins {wanted}"
    return None


def _link_pins(relative: str, worktree: Path, tracked: set[str] | None = None) -> list[str]:
    """The pin files for a package folder a setup file links, as ``derived_links`` finds
    them; none for a path that isn't a ``.venv`` or ``node_modules``."""
    path = PurePosixPath(relative)
    for installs, manifests, locks in DERIVED_RULES:
        if path.name == installs and installs != "vendor":
            known = tracked if tracked is not None else set(_tracked(worktree))
            return _pins(known, path.parent, manifests, locks)
    return []


def derived_links(source: Path, worktree: Path) -> list[dict[str, Any]]:
    """Link the package folders the project folder already has into a new worktree.

    For each committed manifest (``package.json``, ``pyproject.toml``,
    ``requirements.txt``, ``composer.json``...) up to four folders deep, the folder its
    tools install into (``node_modules``, ``.venv``, ``vendor``) is linked from the
    project folder when it is installed there, Git ignores it, and the lockfiles pinning
    it (or, without one, the manifests) are the same in both. A worktree whose lockfile
    differs would get packages that don't match it, so that folder is left out and the
    step says why. So is a folder whose installed packages don't match the versions its
    lockfile (or ``requirements.txt``) pins (``_package_mismatch``). So is a folder that
    loads the project folder's own code (an editable install of the project in ``.venv``,
    a workspace link in ``node_modules``, the project's classes in Composer's ``vendor``
    autoloader): the worktree would run the project folder's code instead of its own.
    Nothing is installed or run.
    """
    project = source.resolve()
    tracked = set(_tracked(worktree))
    planned: dict[str, tuple[str, list[str]]] = {}
    for name in sorted(tracked):
        if len(planned) >= MAX_ENTRIES:
            break
        path = PurePosixPath(name)
        folder = path.parent
        if len(folder.parts) > DERIVED_MAX_DEPTH or _DERIVED_FOLDERS & set(folder.parts):
            continue
        for installs, manifests, locks in DERIVED_RULES:
            if path.name not in manifests:
                continue
            relative = (folder / installs).as_posix()
            if relative not in planned:
                planned[relative] = (path.name, _pins(tracked, folder, manifests, locks))
    steps: list[dict[str, Any]] = []
    for relative, (manifest, pins) in planned.items():
        origin, target = source / relative, worktree / relative
        if not origin.is_dir() or target.exists() or target.is_symlink():
            continue
        step: dict[str, Any] = {"kind": "link", "path": relative, "derived": True}
        differs = [pin for pin in pins if not _same_file(source / pin, worktree / pin)]
        mismatch = None if differs else _package_mismatch(relative, origin, pins, worktree)
        own = None if differs or mismatch else _loads_project_code(origin.name, origin, project)
        if differs:
            step.update(
                ok=True,
                skipped=True,
                detail=f"Not linked: {differs[0]} differs from the project folder's, so its "
                "installed packages may not match this worktree",
            )
        elif mismatch is not None:
            step.update(ok=True, skipped=True, detail=f"Not linked: {mismatch}")
        elif own is not None:
            step.update(
                ok=True,
                skipped=True,
                detail=f"Not linked: {own} in {relative} loads the project folder's own "
                "code, so the worktree would run the project folder's code instead of its "
                "own, and installing packages there would change the project folder's",
            )
        elif not _ignored_as_link(worktree, relative):
            step.update(
                ok=True,
                skipped=True,
                detail=f"Not linked: Git doesn't ignore {relative}, so the link would be "
                "committed with the worktree's changes",
            )
        else:
            placed = _place("link", relative, source, worktree)
            step.update(
                ok=True,
                **(
                    {"detail": f"Found from {', '.join(pins) or manifest}"}
                    if placed["ok"]
                    else {"skipped": True, "detail": f"Not linked: {placed.get('detail')}"}
                ),
            )
        steps.append(step)
    return steps


def derived_summary(steps: list[dict[str, Any]]) -> str:
    linked = [s["path"] for s in steps if s.get("derived") and not s.get("skipped")]
    left = [s for s in steps if s.get("derived") and s.get("skipped")]
    parts = []
    if linked:
        parts.append(
            f"Raticode linked {', '.join(linked)} from the project folder, found from "
            "the project's lockfiles."
        )
    elif left:
        parts.append("Raticode didn't link the project's installed packages.")
    parts += [f"{s['path']}: {s['detail']}." for s in left]
    return " ".join(parts)


_READ_BYTES = 65536
# How long output still arriving after the command exited is read: a background process
# it left behind may hold the pipe and keep writing.
_DRAIN_SECONDS = 1.0


def _read_ready(fd: int, wait: float) -> bytes | None:
    """What the pipe ``fd`` has within ``wait`` seconds: bytes, b"" at its end, or None.

    Never blocks longer than ``wait``, so a background process that holds the pipe open
    can't hold the caller. poll, unlike select, takes descriptors past 1024, which a
    backend with many files and sockets open hands out.
    """
    if sys.platform != "win32":
        import select

        poller = select.poll()
        poller.register(fd, select.POLLIN)
        ready = poller.poll(wait * 1000)
        return os.read(fd, _READ_BYTES) if ready else None
    import _winapi
    import msvcrt

    handle = msvcrt.get_osfhandle(fd)
    until = time.monotonic() + wait
    while True:
        try:
            available = _winapi.PeekNamedPipe(handle, 0)[0]
        except BrokenPipeError:
            return b""
        if available:
            return os.read(fd, min(available, _READ_BYTES))
        if time.monotonic() >= until:
            return None
        time.sleep(min(0.02, wait))


def _run_command(
    command: str | Sequence[str],
    worktree: Path,
    env: dict[str, str],
    deadline: float,
    cancel: threading.Event | None,
) -> dict[str, Any]:
    """Run ``command``: a string through the shell, or an argument list as it is.

    A sandboxed command is a list of thousands of arguments (each folder it hides). Joined
    into one ``sh -c`` string it can pass Linux's 128 KiB limit for a single argument, and
    then it doesn't start at all ("Argument list too long"), so wrapped commands are lists.
    """
    started = time.monotonic()
    shell = isinstance(command, str)
    shown = command if isinstance(command, str) else shlex.join(command)
    step: dict[str, Any] = {"kind": "command", "command": shown, "ok": False}
    try:
        process = subprocess.Popen(
            command if isinstance(command, str) else list(command),
            shell=shell,
            cwd=worktree,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=sys.platform != "win32",
        )
    except OSError as exc:
        step["detail"] = f"Couldn't start the command: {exc}"
        return step
    chunks: list[str] = []
    size = 0
    # Decoded as text mode would: UTF-8 with replacement, and \r\n or \r read as \n.
    decoder = io.IncrementalNewlineDecoder(
        codecs.getincrementaldecoder("utf-8")(errors="replace"), translate=True
    )

    def keep(text: str) -> None:
        nonlocal size
        if not text:
            return
        chunks.append(text)
        size += len(text)
        while size > OUTPUT_TAIL_CHARS * 2 and len(chunks) > 1:
            size -= len(chunks.pop(0))

    # The output is read here, in the loop that watches the command, not by a thread: a
    # background process the command left holding the pipe would keep a reader thread,
    # and the pipe, alive until that process exits.
    stdout = process.stdout
    assert stdout is not None
    stopped = ""
    try:
        at_end = False
        # Set once the command has exited: from then on only output already waiting is read.
        drain_until: float | None = None
        while True:
            if drain_until is None:
                if process.poll() is None:
                    if cancel is not None and cancel.is_set():
                        stopped = "The run was cancelled during setup"
                    elif time.monotonic() > deadline:
                        stopped = "Setup ran past its time limit"
                    if stopped:
                        stop_process_tree(process)
                if process.poll() is not None:
                    drain_until = time.monotonic() + _DRAIN_SECONDS
            if at_end:
                # The command closed its output but is still running.
                if drain_until is not None:
                    break
                time.sleep(0.2)
                continue
            data = _read_ready(stdout.fileno(), 0 if drain_until is not None else 0.2)
            if data == b"":
                at_end = True
            elif data:
                keep(decoder.decode(data))
            elif drain_until is not None:
                break
            if drain_until is not None and time.monotonic() > drain_until:
                break
        keep(decoder.decode(b"", final=True))
    finally:
        stdout.close()
        if process.poll() is None:
            stop_process_tree(process)
        process.wait()
    output = "".join(chunks)[-OUTPUT_TAIL_CHARS:]
    step.update(
        exitCode=process.returncode,
        seconds=round(time.monotonic() - started, 1),
        output=output,
        ok=not stopped and process.returncode == 0,
    )
    if stopped:
        step["detail"] = stopped
    elif process.returncode:
        step["detail"] = f"Exited with code {process.returncode}"
    return step


# What a write-limited setup takes from ``chat.scratch_environment``: temp files and the
# caches package managers write while installing. Bytecode and test caches stay where
# the tools put them, in the worktree.
_SCRATCH_VARIABLES = ("TMPDIR", "TMP", "TEMP", "XDG_CACHE_HOME", "npm_config_cache")
# Package-manager caches the user may have pointed elsewhere, which is read-only to setup.
_CACHE_VARIABLES = {
    "PIP_CACHE_DIR": "pip-cache",
    "UV_CACHE_DIR": "uv-cache",
    "YARN_CACHE_FOLDER": "yarn-cache",
}
# How a command's output says it couldn't write: sh, Python, Node and Rust.
_READ_ONLY = re.compile(r"read-only file system|\bEROFS\b|os error 30\b", re.IGNORECASE)
_BWRAP_FAILED = re.compile(r"^bwrap: (.+)$", re.MULTILINE)


def setup_scratch_environment(scratch: Path) -> dict[str, str]:
    """Temp files and npm, pip and uv caches in a write-limited setup's own folder."""
    from gofer.ui.chat import scratch_environment

    env = {
        name: value
        for name, value in scratch_environment(scratch).items()
        if name in _SCRATCH_VARIABLES
    }
    for name, folder in _CACHE_VARIABLES.items():
        env[name] = str(scratch / folder)
    return env


def setup_write_limit(worktree: Path, scratch: Path) -> credential_mask.WriteLimit:
    """Setup commands may write the new worktree and ``scratch``, nothing else.

    The worktree's ``.git`` (in a linked worktree, the file naming its admin folder)
    stays read-only, like the git control files of a sandboxed turn, and so does
    Raticode's own code if it sits inside either folder.
    """
    writable = (worktree, scratch)
    git = worktree / ".git"
    return credential_mask.WriteLimit(
        writable=writable,
        read_only=(
            *([git] if os.path.lexists(git) else []),
            *trusted_code.protected_code(writable),
        ),
    )


def _limit_failure(output: str, links: list[str], source: Path, worktree: Path) -> str | None:
    """Why a write-limited setup command failed, from its output, or None.

    bubblewrap that couldn't start says so. A command that couldn't write names each
    linked path its output mentions: the link's target in the project folder is
    read-only, so installing into it fails.
    """
    if started := _BWRAP_FAILED.search(output):
        return (
            "bubblewrap couldn't start the sandbox setup commands run in: "
            f"{started.group(1).strip()}"
        )
    if not _READ_ONLY.search(output):
        return None
    named = [
        relative
        for relative in links
        if any(
            re.search(rf"(?:^|[\s'\"`(=:/]){re.escape(path)}(?:$|[\s'\"`):/,])", output)
            for path in {relative, str((source / relative).resolve()).lstrip("/")}
        )
    ]
    if not named:
        return (
            "It couldn't write outside the worktree: setup commands can change only the "
            "new worktree and their temporary folder"
        )
    if len(named) == 1:
        return (
            f"{named[0]} is a link to the project folder, which setup commands can only "
            "read: copy it instead of linking it, or install it in the worktree"
        )
    return (
        f"{and_list(named)} are links to the project folder, which "
        "setup commands can only read: copy them instead of linking them, or install them "
        "in the worktree"
    )


def apply(
    settings: dict[str, Any],
    source: Path,
    worktree: Path,
    cancel: threading.Event | None = None,
    data_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Link, copy, then run the setup commands; stop at the first failed command.

    On Linux with bubblewrap each command runs write-limited (``setup_write_limit``),
    with its temp files and caches in a folder removed when setup ends. ``data_dir`` is
    Raticode's data folder, whose credential folders are hidden from the commands.
    Without the limit they run with full access: ``prepare`` never gets here with the
    commands of an approval to run them write-limited (``lost_write_limit``).
    """
    steps: list[dict[str, Any]] = []
    tracked: set[str] | None = None
    for kind in ("link", "copy"):
        for relative in settings[kind]:
            step = _place(kind, relative, source, worktree)
            steps.append(step)
            if kind != "link" or not step["ok"] or step.get("skipped"):
                continue
            # The user approved this link, so it stays; the step still says when the
            # packages in it aren't the ones the worktree's lockfile pins.
            if tracked is None and PurePosixPath(relative).name in _DERIVED_FOLDERS:
                tracked = set(_tracked(worktree))
            pins = _link_pins(relative, worktree, tracked)
            mismatch = _package_mismatch(relative, source / relative, pins, worktree)
            if mismatch is not None:
                step["packages"] = (
                    f"Linked as approved, but {mismatch}, so what runs here uses other "
                    "packages than the lockfile says"
                )
                step["detail"] = step["packages"]
    if not settings["setup"]:
        return steps
    env = build_subprocess_env(
        {
            "RATICODE_WORKTREE_SETUP": "1",
            "RATICODE_PROJECT_ROOT": str(source),
            "RATICODE_WORKTREE_PATH": str(worktree),
        }
    )
    limit: credential_mask.WriteLimit | None = None
    token: int | None = None
    scratch: Path | None = None
    if _write_limit_reason() is None:
        from gofer.ui import temp_cleanup

        token = temp_cleanup.turn_started()
        folder = temp_cleanup.turn_temp_environment(token).get("TMPDIR")
        if folder is None:
            scratch = Path(tempfile.mkdtemp(prefix="raticode-setup-"))
        else:
            scratch = Path(folder)
        env.update(setup_scratch_environment(scratch))
        limit = setup_write_limit(worktree, scratch)
    try:
        deadline = time.monotonic() + settings["timeoutSeconds"]
        for command in settings["setup"]:
            shell = ["/bin/sh", "-c", command]
            wrapped = (
                credential_mask.masked_command(shell, data_dir=data_dir, write_limit=limit)
                if limit is not None
                else shell
            )
            # Setup commands such as npm ci run in Raticode's memory-limited slice. Without
            # the slice or the write limit (and on Windows, where the shell is cmd) the
            # command runs as written.
            scoped = scoped_command(wrapped, {**env, **slice_environment()})
            launched: str | list[str] = command if scoped == shell else scoped
            step = {**_run_command(launched, worktree, env, deadline, cancel), "command": command}
            if limit is not None:
                step["writeLimited"] = True
                why = (
                    None
                    if step["ok"] or "exitCode" not in step
                    else _limit_failure(step["output"], settings["link"], source, worktree)
                )
                if why:
                    step["detail"] = f"{step.get('detail', 'It failed')}. {why}"
            steps.append(step)
            if not step["ok"]:
                break
    finally:
        if token is not None:
            from gofer.ui import temp_cleanup

            temp_cleanup.turn_finished(token)
        if scratch is not None and scratch.name.startswith("raticode-setup-"):
            shutil.rmtree(scratch, ignore_errors=True)
    return steps


def _head(worktree: Path) -> str:
    """The commit a fresh worktree has checked out, or "" when git can't say."""
    try:
        result = run_repository_git(worktree, "rev-parse", "--verify", "HEAD^{commit}", timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    commit = result.stdout.strip()
    return commit if not result.returncode and COMMIT_ID.match(commit) else ""


def prepare(
    data_dir: Path | str,
    *,
    source: Path | str,
    worktree: Path | str,
    surface: str,
    cancel: threading.Event | None = None,
    commands: bool = True,
) -> dict[str, Any] | None:
    """Run a project's approved setup in a worktree it just got.

    ``source`` is the project folder the worktree was made from (where ignored files such
    as installed packages live) and ``worktree`` the matching folder in the new checkout.
    Returns None when the project has no setup file, otherwise a result for the run.

    ``commands=False`` is for a checkout of work nobody has reviewed yet (Raticode's own
    project check and proving test, and a branch a worker already committed to): setup
    commands run outside the agent's sandbox, with the network on (and the user's full
    access without bubblewrap), and can run files the worker committed (``./setup.sh``,
    package scripts), so a setup that has commands isn't applied at all
    and the result's status is ``commands_not_run``. Its setup file isn't noted as a
    version waiting for approval either.
    """
    source, worktree = Path(source), Path(worktree)
    started = time.monotonic()
    result: dict[str, Any] = {
        "projectPath": str(source),
        "worktreePath": str(worktree),
        "configPath": CONFIG_PATH,
        "platform": current_platform(),
        "startedAt": _now(),
        "steps": [],
    }
    # The committed file the new checkout got, not uncommitted edits in the project folder.
    found = read_file(worktree)
    if found is None:
        # No setup file: the package folders the project already has, and nothing else.
        steps = derived_links(source, worktree)
        if not steps:
            return None
        result.update(
            steps=steps,
            derived=derived_summary(steps),
            version="derived",
            seconds=round(time.monotonic() - started, 1),
            status="passed",
        )
        result["summary"] = result["derived"]
        return result
    key = project_key(source)
    approvals = Approvals(data_dir)
    approved = approvals.get(key)
    result["sha256"] = found["sha256"]
    if approved and approved.get("sha256") == found["sha256"] and found.get("config"):
        config, result["version"] = found["config"], "current"
    else:
        if found.get("text") and commands:
            # Not from unreviewed work: a setup file a worker wrote must never reach the
            # user as the version a new worktree found. The commit it was checked out from
            # lets Rem's chat approve it, once git shows that commit on the project's
            # branch holds this exact text (committed_versions).
            approvals.note_pending(
                key, str(source), found["text"], found["sha256"], surface, _head(worktree)
            )
        if not approved:
            reason = (
                f"its setup file is invalid: {found['error']}"
                if found.get("error")
                else "you haven't approved this project's worktree setup yet"
            )
            # Until then the project still gets the package folders it already has.
            steps = derived_links(source, worktree)
            derived = derived_summary(steps)
            result.update(
                status="needs_approval",
                steps=steps,
                summary=f"Project setup didn't run: {reason}. Review it in the project's "
                "setup to approve it, or tell Rem in chat to approve it."
                + (f" {derived}" if derived else ""),
                **({"derived": derived} if derived else {}),
            )
            return result
        try:
            config = parse_config(str(approved.get("text")))
        except SetupConfigError as exc:
            result.update(status="failed", summary=f"The approved project setup is invalid: {exc}")
            return result
        result["version"] = "approved-earlier"
        result["approvedSha256"] = approved.get("sha256")
        result["approvedAt"] = approved.get("approvedAt")
    settings = effective_config(config)
    if not commands and settings["setup"]:
        result.update(
            status="commands_not_run",
            summary="Project setup didn't run: it runs commands, and Raticode never runs "
            "them outside the agent's sandbox on work nobody has reviewed yet.",
        )
        return result
    lost = lost_write_limit(approved)
    if lost and settings["setup"]:
        # Approved to run write-limited: never with full access unless the user says so.
        try:
            result["steps"] = apply({**settings, "setup": []}, source, worktree)
        except Exception as exc:
            result["steps"].append({"kind": "error", "ok": False, "detail": str(exc)})
        failed = next((step for step in result["steps"] if not step["ok"]), None)
        placed = (
            f" {failed.get('detail') or 'A link or copy failed'}."
            if failed
            else (" Its links and copies were made." if result["steps"] else "")
        )
        result.update(
            status="needs_approval",
            seconds=round(time.monotonic() - started, 1),
            summary="Project setup's commands didn't run: you approved them to run "
            f"write-limited, and that isn't possible on this computer now: {lost}. Review "
            "the project's setup and approve it again to run them with full access, or "
            "tell Rem in chat to approve it." + placed + _packages_note(result["steps"]),
        )
        return result
    try:
        result["steps"] = apply(settings, source, worktree, cancel, Path(data_dir))
    except Exception as exc:  # setup must never take down the run that asked for it
        result["steps"].append({"kind": "error", "ok": False, "detail": str(exc)})
    result["seconds"] = round(time.monotonic() - started, 1)
    failed = next((step for step in result["steps"] if not step["ok"]), None)
    changed = (
        " The setup file changed and isn't approved yet, so the version you approved "
        f"on {str(result.get('approvedAt') or '')[:10]} ran."
        if result["version"] == "approved-earlier"
        else ""
    )
    if failed:
        what = failed.get("command") or failed.get("path") or "setup"
        result.update(
            status="failed",
            summary=f"Project setup failed at {what}: {failed.get('detail', 'it failed')}."
            + changed,
        )
    else:
        result.update(
            status="passed",
            summary=f"Project setup finished in {result['seconds']:g}s." + changed,
        )
    result["summary"] += _packages_note(result["steps"])
    return result


def _packages_note(steps: list[dict[str, Any]]) -> str:
    """What the summary adds for approved links whose packages don't match the lockfile,
    so the worker's prompt and the project check's result say their checks ran on
    other packages."""
    return "".join(f" {s['path']}: {s['packages']}." for s in steps if s.get("packages"))


def prepare_quietly(
    data_dir: Path | str,
    *,
    source: Path | str,
    worktree: Path | str,
    surface: str,
    cancel: threading.Event | None = None,
    log: Callable[[str], None] | None = None,
    commands: bool = True,
) -> dict[str, Any] | None:
    """``prepare`` that reports its own crash as a failed result instead of raising."""
    try:
        return prepare(
            data_dir,
            source=source,
            worktree=worktree,
            surface=surface,
            cancel=cancel,
            commands=commands,
        )
    except Exception as exc:
        if log:
            log(f"Worktree setup crashed: {exc}")
        return {
            "status": "failed",
            "summary": f"Project setup couldn't run: {exc}.",
            "projectPath": str(source),
            "worktreePath": str(worktree),
            "steps": [],
        }
