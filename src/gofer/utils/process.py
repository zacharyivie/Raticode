from __future__ import annotations

import asyncio
import codecs
import os
import re
import signal
import subprocess
import sys
import threading
import time
from collections.abc import AsyncGenerator, Callable, Iterable
from contextlib import aclosing
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, NotRequired, TypedDict, overload

import anyio
import anyio.abc

from gofer.cli.client import ENV_AGENT_SESSION
from gofer.core.command_slots import path_with_wrappers_first, scoped_command


class ProcessStreamEvent(TypedDict):
    type: Literal["chunk", "exit"]
    stream: Literal["stdout", "stderr"] | None
    text: str
    returncode: int | None
    output_truncated: NotRequired[bool]
    # Set on the final exit event when ``separate_budgets`` is on.
    stdout_truncated: NotRequired[bool]
    stderr_truncated: NotRequired[bool]
    # The last ``STREAM_TAIL_BYTES`` of a cut stdout, which its kept start doesn't hold.
    stdout_tail: NotRequired[str]


# With separate budgets, a cut stderr keeps this much of its end: errors print last.
STREAM_TAIL_BYTES = 64 * 1024


@dataclass(frozen=True, slots=True)
class CapturedOutput:
    """A finished command's output when stdout and stderr have separate budgets."""

    returncode: int
    stdout: str
    stderr: str
    stdout_truncated: bool = False
    stderr_truncated: bool = False
    # The end of stdout when it was cut, for a failure reason; not part of ``stdout``.
    stdout_tail: str = ""

    @property
    def truncated(self) -> bool:
        return self.stdout_truncated or self.stderr_truncated


# Credentials a child process must never inherit, even from a copied parent env or an
# override: the desktop's own tokens, and the Raticode API token a user may have
# exported for their terminal (RATICODE_TOKEN / RATICODE_TOKEN_FILE), which would let a
# Rem worker call the backend with the owner's authority.
CREDENTIAL_ENV_VARS = (
    "GOFER_UI_API_TOKEN",
    "GOFER_DESKTOP_GRANT_SECRET",
    "GOFER_BROWSER_ADMIN_TOKEN",
    "RATICODE_TOKEN",
    "RATICODE_TOKEN_FILE",
    # Raticode reads the Jev key only from the keychain. One exported for another tool
    # (the AI Product Remover service uses this name) must not reach agents either.
    "JEV_API_KEY",
    # systemd's folder of decrypted service credentials, read by a headless backend's
    # secrets folder. It names a path, not a secret, but a child pointed at it could read
    # every secret in it.
    "CREDENTIALS_DIRECTORY",
)


# Credentials moved out of os.environ by seal_credential_env(), readable only in-process.
_SEALED_CREDENTIALS: dict[str, str] = {}


def seal_credential_env(names: Iterable[str] = CREDENTIAL_ENV_VARS) -> None:
    """Move the desktop's credentials out of this process's environment.

    build_subprocess_env() strips them, but a spawn that passes no env (a plain
    ``git status``, ``systemctl`` or ``pdftoppm`` call) inherits os.environ, and git
    runs configured helpers such as ``core.fsmonitor`` from a repository a worker can
    edit. Once sealed, no child can inherit them; read them with credential_env().
    Sealing again keeps what an earlier call sealed, so startup can seal some names
    early (``names``) and the rest later.
    """
    for name in names:
        value = os.environ.pop(name, None)
        if value is not None:
            _SEALED_CREDENTIALS[name] = value


def credential_env(name: str) -> str:
    """A desktop credential from the environment, or the sealed copy."""
    return os.environ.get(name) or _SEALED_CREDENTIALS.get(name, "")


# An override naming variables the child must not get, space-separated. A provider
# account sets it so a parent's OPENAI_API_KEY or ANTHROPIC_API_KEY can't replace the
# account folder's own sign-in: overrides only add, so removing needs a marker.
UNSET_ENV = "RATICODE_UNSET_ENV"


def without_unset_env(env: dict[str, str]) -> dict[str, str]:
    """``env`` without the variables UNSET_ENV names, and without the marker itself."""
    result = dict(env)
    for name in result.pop(UNSET_ENV, "").split():
        result.pop(name, None)
    return result


def build_subprocess_env(
    overrides: dict[str, str] | None = None, *, inherit_parent: bool = True
) -> dict[str, str]:
    """Build a child env without desktop credentials or packaged-app library leaks."""
    env = dict(os.environ) if inherit_parent else {}
    _sanitize_packaged_runtime_env(env)
    env.update(overrides or {})
    env = without_unset_env(env)
    # These credentials authorize Studio, desktop path grants, browser grants and the
    # Raticode API, or point at the headless secrets folder; none is for child providers
    # or workflow commands. Strip them even from a copied parent env.
    for name in CREDENTIAL_ENV_VARS:
        env.pop(name, None)
    # Marks providers, Rem workers and workflow commands as agents: the CLI then
    # refuses the headless owner token and user-only commands (gofer.cli.client).
    env[ENV_AGENT_SESSION] = "1"
    # Settings > Rem > Remove Co-authored-by lines: a commit-msg hook for every
    # commit made in this child, including an agent's own `git commit`.
    from gofer.core.commit_attribution import hook_environment

    env.update(hook_environment(env))
    return env


# For git commands the backend runs itself in folders agents can edit: repository config
# could otherwise name an fsmonitor program or hooks that run outside any sandbox.
NO_REPOSITORY_PROGRAMS = ("-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null")

# Repository-scoped settings that name commands git runs on file contents: clean, smudge
# and process filters (``add``, ``status``, ``checkout``/``worktree add``), diff textconv
# and external diff drivers, merge drivers (rebase, merge), and hooks named in config
# (``hook.<name>.command``, git 2.54 and later), which ``core.hooksPath`` doesn't turn off
# and ``--no-verify`` only partly skips: post-commit, post-checkout and
# reference-transaction still run. Same list as the desktop's git-status.cjs, plus merge
# drivers, which the backend's landing step can reach. The lfs keys name programs git-lfs
# runs from inside its own filter. Raticode's own commit-msg hook comes in at command
# scope (GIT_CONFIG_PARAMETERS), so it is never one of these.
_REPOSITORY_COMMAND_KEYS = (
    r"^(filter\..+\.(clean|smudge|process)|diff\..+\.(textconv|command)|merge\..+\.driver"
    r"|hook\..+\.command"
    r"|lfs\.customtransfer\..+\.path|lfs\.standalonetransferagent"
    r"|lfs\.extension\..+\.(clean|smudge))$"
)
_TRUSTED_FILTER_COMMAND = re.compile(r"^git-lfs (?:filter-process|clean -- %f|smudge -- %f)$")
_REPOSITORY_SCOPES = {"local", "worktree"}
# What replaces each planted command. An empty filter means no filter, but an empty
# textconv, external diff, merge driver or hook makes git fail, so those get programs that
# read nothing from the repository: textconv ``cat`` leaves the text unchanged, an external
# diff ``true`` prints nothing (the backend's diffs pass --no-ext-diff anyway), a hook
# ``true`` succeeds without doing anything, and merge driver ``false`` reports a conflict
# instead of silently keeping one side.
_HARMLESS_COMMAND = {
    "clean": "",
    "smudge": "",
    "process": "",
    "textconv": "cat",
    "command": "true",
    "driver": "false",
}
_LFS_FILTER_KEYS = ("filter.lfs.clean", "filter.lfs.smudge", "filter.lfs.process")


def _repository_command_overrides(output: str) -> dict[str, str]:
    entries = []
    parts = output.split("\0")
    for index in range(0, len(parts) - 1, 2):
        scope, entry = parts[index], parts[index + 1]
        key, _, value = entry.partition("\n")
        if scope in _REPOSITORY_SCOPES and key:
            entries.append((key, value))
    # git-lfs reads lfs.customtransfer, standalonetransferagent and extensions from the
    # repository's own config and runs what they name. With any of those set, no git-lfs
    # filter is trusted here, including one from the user's global config.
    lfs_programs = any(key.startswith("lfs.") for key, _ in entries)
    overrides: dict[str, str] = {}
    for key, value in entries:
        if key.startswith("lfs."):
            continue
        if (
            not lfs_programs
            and key.startswith("filter.")
            and _TRUSTED_FILTER_COMMAND.match(value.strip())
        ):
            continue
        overrides[key] = _HARMLESS_COMMAND[key.rsplit(".", 1)[1]]
    if lfs_programs:
        overrides.update(dict.fromkeys(_LFS_FILTER_KEYS, ""))
    # A required filter with no command fails the operation; make it optional.
    for key in [k for k in overrides if k.startswith("filter.")]:
        overrides[f"{key.rsplit('.', 1)[0]}.required"] = "false"
    return overrides


def untrusted_repository_git_env(directory: Path | str, env: dict[str, str]) -> dict[str, str]:
    """``env`` for git in a checkout an agent can edit: no repository-named programs, and
    no replace refs or grafts that swap one commit's contents for another's.

    Pair it with NO_REPOSITORY_PROGRAMS on the command line. It overrides every filter,
    textconv, external diff, merge driver and hook command the repository's own config
    (local or worktree scope) names, so ``git add -A``, ``status``, ``commit``,
    ``worktree add`` and merges the backend runs itself can't run them outside the sandbox
    (CWE-78). That includes the config of a folder a checkout's ``.git`` file points at,
    which git reads at local scope. Filters from the
    user's global or system config, and git-lfs installed with ``git lfs install --local``,
    still run, unless the repository names its own git-lfs programs.

    The overrides go in GIT_CONFIG_COUNT/KEY/VALUE, not ``-c key=value``: git splits ``-c``
    at the first ``=``, and a subsection name such as ``filter."x=y".clean`` may contain
    one. Reading config runs nothing; exit code 1 means no such keys. If the settings
    can't be read this raises OSError (or TimeoutExpired), never letting git run unchecked.
    """
    result = subprocess.run(
        [
            "git",
            *NO_REPOSITORY_PROGRAMS,
            "-C",
            str(directory),
            "config",
            "--show-scope",
            "-z",
            "--get-regexp",
            _REPOSITORY_COMMAND_KEYS,
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
        # The command's own environment, so the read sees the same repository.
        env={**env, "GIT_TERMINAL_PROMPT": "0"},
    )
    # A timeout propagates as TimeoutExpired, like the git command's own would.
    if result.returncode not in (0, 1):
        raise OSError(
            "Couldn't read the repository's git settings: "
            + (result.stderr.strip() or f"git exited with {result.returncode}")
        )
    # A replace ref (``git replace X Y``) or a graft in the shared ``.git`` would make git
    # show Y's files when asked for X: a check or review of commit X would see other code
    # than the commit that lands.
    sealed = {**env, "GIT_NO_REPLACE_OBJECTS": "1", "GIT_GRAFT_FILE": os.devnull}
    return with_git_config(sealed, _repository_command_overrides(result.stdout))


@overload
def run_repository_git(
    cwd: Path | str,
    *args: str,
    timeout: float,
    input: str | None = None,
    env: dict[str, str] | None = None,
    text: Literal[True] = True,
    git_dir: bool = False,
    config: Iterable[str] = (),
) -> subprocess.CompletedProcess[str]: ...


@overload
def run_repository_git(
    cwd: Path | str,
    *args: str,
    timeout: float,
    input: bytes | None = None,
    env: dict[str, str] | None = None,
    text: Literal[False],
    git_dir: bool = False,
    config: Iterable[str] = (),
) -> subprocess.CompletedProcess[bytes]: ...


@overload
def run_repository_git(
    cwd: Path | str,
    *args: str,
    timeout: float,
    input: str | bytes | None = None,
    env: dict[str, str] | None = None,
    text: bool,
    git_dir: bool = False,
    config: Iterable[str] = (),
) -> subprocess.CompletedProcess[Any]: ...


def run_repository_git(
    cwd: Path | str,
    *args: str,
    timeout: float,
    input: str | bytes | None = None,
    env: dict[str, str] | None = None,
    text: bool = True,
    git_dir: bool = False,
    config: Iterable[str] = (),
) -> subprocess.CompletedProcess[Any]:
    """Run git in a repository an agent can edit, with nothing the repository names run.

    The one way the backend runs git itself: NO_REPOSITORY_PROGRAMS on the command line,
    untrusted_repository_git_env for the environment, no terminal prompt, and stdin closed
    unless ``input`` is given. ``config`` adds ``-c key=value`` settings, ``env`` replaces
    build_subprocess_env() as the base environment, and with ``git_dir`` ``cwd`` is the
    repository's git folder itself (``--git-dir``), so no ``.git`` file in a checkout
    decides which repository git reads. Output is captured and a failing exit code is
    returned, not raised. Like subprocess.run this raises OSError and TimeoutExpired, and
    when the repository's settings can't be read it raises before git runs.

    The exception is the user's own Commit button (ui/commit_message.py and
    ui/generation_jobs.py), which runs ``git commit`` with the repository's hooks and
    signing on purpose.
    """
    where = [f"--git-dir={cwd}"] if git_dir else ["-C", str(cwd)]
    settings = [part for setting in config for part in ("-c", setting)]
    base = build_subprocess_env() if env is None else env
    sealed = untrusted_repository_git_env(cwd, {**base, "GIT_TERMINAL_PROMPT": "0"})
    return subprocess.run(
        ["git", *NO_REPOSITORY_PROGRAMS, *settings, *where, *args],
        input=input,
        stdin=subprocess.DEVNULL if input is None else None,
        capture_output=True,
        text=text,
        timeout=timeout,
        check=False,
        env=sealed,
    )


def with_git_config(env: dict[str, str], settings: dict[str, str]) -> dict[str, str]:
    """A copy of ``env`` with ``settings`` added after any GIT_CONFIG_COUNT entries in it.

    These have command-line precedence, above every config file, and their keys may
    contain ``=``.
    """
    merged = dict(env)
    try:
        index = max(0, int(merged.get("GIT_CONFIG_COUNT", "0")))
    except ValueError:
        index = 0
    for key, value in settings.items():
        merged[f"GIT_CONFIG_KEY_{index}"] = key
        merged[f"GIT_CONFIG_VALUE_{index}"] = value
        index += 1
    merged["GIT_CONFIG_COUNT"] = str(index)
    return merged


GIT_PUSH_BLOCKED_HELPER = "raticode-push-blocked-ask-the-user"


def git_push_blocked_environment(parent: dict[str, str] | None = None) -> dict[str, str]:
    """Env overrides that make every ``git push`` fail; fetch and commit still work.

    Git rewrites each push URL to an unknown transport. This guards against
    accidental pushes by agents. It is not a sandbox: a process that edits its
    own environment or config can undo it.
    """
    count = (os.environ if parent is None else parent).get("GIT_CONFIG_COUNT", "0")
    try:
        index = max(0, int(count))
    except ValueError:
        index = 0
    return {
        "GIT_CONFIG_COUNT": str(index + 1),
        f"GIT_CONFIG_KEY_{index}": f"url.{GIT_PUSH_BLOCKED_HELPER}://.pushInsteadOf",
        f"GIT_CONFIG_VALUE_{index}": "",
    }


def env_with_executable_on_path(
    executable: str,
    overrides: dict[str, str] | None = None,
) -> dict[str, str]:
    """Return env overrides that put an executable's own directory on PATH.

    Provider CLIs installed as npm globals (``claude``, ``codex``) are Node
    scripts with a ``#!/usr/bin/env node`` shebang.  When such a CLI is resolved
    outside PATH -- the nvm fallback in ``resolve_provider_executable`` -- the
    ``node`` binary sitting beside it is not findable either, so exec fails
    before the CLI can produce any output.  A bare command name is left alone:
    it was found on PATH already, or cannot be located here at all.
    """

    env = dict(overrides or {})
    directory = os.path.dirname(executable)
    if not directory:
        return env
    directory = os.path.abspath(directory)
    current_path = env.get("PATH", os.environ.get("PATH", ""))
    entries = [entry for entry in current_path.split(os.pathsep) if entry]
    if directory in entries:
        return env
    # Command slot wrappers stay first, or the provider's own folder (often
    # holding npm and npx) would hide them.
    env["PATH"] = path_with_wrappers_first(env, os.pathsep.join([directory, *entries]))
    return env


def _sanitize_packaged_runtime_env(env: dict[str, str]) -> None:
    """Avoid leaking AppImage/PyInstaller dynamic library paths into user tools."""
    original_library_path = env.pop("LD_LIBRARY_PATH_ORIG", None)
    if original_library_path is not None:
        if original_library_path:
            _set_clean_library_path(env, original_library_path)
        else:
            env.pop("LD_LIBRARY_PATH", None)
        return

    if env.get("APPIMAGE") or env.get("APPDIR") or env.get("_MEIPASS"):
        env.pop("LD_LIBRARY_PATH", None)
        return

    library_path = env.get("LD_LIBRARY_PATH")
    if library_path:
        _set_clean_library_path(env, library_path)


def _set_clean_library_path(env: dict[str, str], library_path: str) -> None:
    entries = [
        entry
        for entry in library_path.split(os.pathsep)
        if entry and not _is_packaged_runtime_library_path(entry)
    ]
    if entries:
        env["LD_LIBRARY_PATH"] = os.pathsep.join(entries)
    else:
        env.pop("LD_LIBRARY_PATH", None)


def _is_packaged_runtime_library_path(entry: str) -> bool:
    path = entry.replace("\\", "/").rstrip("/")
    # PyInstaller exposes its bundle directory as a Python attribute, not
    # necessarily an environment variable. Also recognize extraction paths
    # inherited from another frozen process, whose bundle root may differ.
    bundle_root = getattr(sys, "_MEIPASS", None)
    if bundle_root:
        root = os.fspath(bundle_root).replace("\\", "/").rstrip("/")
        if path == root or path.startswith(root + "/"):
            return True
    return (
        any(part.startswith("_MEI") and len(part) > 4 for part in path.split("/"))
        or "/.mount_" in path
        or "/app.asar" in path
        or "/resources/app.asar" in path
        or path.endswith("/resources")
        or "/resources/" in path
    )


async def run_subprocess(
    cmd: list[str],
    *,
    cancel_event: threading.Event | None = None,
    cwd: str | os.PathLike[str] | None = None,
    env: dict[str, str] | None = None,
    timeout: float | None = None,
    stdin: bytes | None = None,
    max_output_bytes: int | None = None,
    on_stdout: Callable[[str], None] | None = None,
) -> tuple[int, str, str]:
    """Run a subprocess and return (returncode, stdout, stderr)."""
    captured = await _collect_subprocess(
        cmd,
        cancel_event=cancel_event,
        cwd=cwd,
        env=env,
        timeout=timeout,
        stdin=stdin,
        max_output_bytes=max_output_bytes,
        on_stdout=on_stdout,
        separate_budgets=False,
    )
    return captured.returncode, captured.stdout, captured.stderr


async def run_command_capture(
    cmd: list[str],
    *,
    cwd: str | os.PathLike[str] | None = None,
    env: dict[str, str] | None = None,
    timeout: float | None = None,
    stdin: bytes | None = None,
    max_output_bytes: int | None = None,
) -> CapturedOutput:
    """Run a command whose stdout is data: each stream gets its own budget, no note is
    written into either stream, and the result says which one was cut."""
    return await _collect_subprocess(
        cmd,
        cwd=cwd,
        env=env,
        timeout=timeout,
        stdin=stdin,
        max_output_bytes=max_output_bytes,
        separate_budgets=True,
    )


async def _collect_subprocess(
    cmd: list[str],
    *,
    cancel_event: threading.Event | None = None,
    cwd: str | os.PathLike[str] | None = None,
    env: dict[str, str] | None = None,
    timeout: float | None = None,
    stdin: bytes | None = None,
    max_output_bytes: int | None = None,
    on_stdout: Callable[[str], None] | None = None,
    separate_budgets: bool,
) -> CapturedOutput:
    stdout_chunks: list[str] = []
    stderr_chunks: list[str] = []
    returncode = 1
    final: ProcessStreamEvent | None = None
    async for event in stream_subprocess(
        cmd,
        cancel_event=cancel_event,
        cwd=cwd,
        env=build_subprocess_env(env),
        stdin=stdin,
        timeout=timeout,
        max_output_bytes=max_output_bytes,
        on_stdout=on_stdout,
        separate_budgets=separate_budgets,
    ):
        if event["type"] == "chunk":
            if event["stream"] == "stdout":
                stdout_chunks.append(event["text"])
            elif event["stream"] == "stderr":
                stderr_chunks.append(event["text"])
            continue
        if event["stream"] is None:
            returncode = event["returncode"] if event["returncode"] is not None else 1
            final = event
    return CapturedOutput(
        returncode,
        "".join(stdout_chunks),
        "".join(stderr_chunks),
        stdout_truncated=bool(final is not None and final.get("stdout_truncated")),
        stderr_truncated=bool(final is not None and final.get("stderr_truncated")),
        stdout_tail=final.get("stdout_tail", "") if final is not None else "",
    )


def _utf8_boundary(data: bytes | bytearray, end: int) -> int:
    """``end`` moved back so ``data[:end]`` doesn't split a UTF-8 character."""
    end = max(0, min(end, len(data)))
    if end == len(data):
        return end
    start = end
    # At most three continuation bytes follow a lead byte.
    while start > 0 and end - start < 4 and data[start] & 0xC0 == 0x80:
        start -= 1
    return start if data[start] & 0xC0 != 0x80 else end


def _decode_tail(data: bytes | bytearray) -> str:
    """Decode the end of a stream, dropping a character cut at its start."""
    start = 0
    while start < min(3, len(data)) and data[start] & 0xC0 == 0x80:
        start += 1
    return bytes(data[start:]).decode(errors="replace")


_StreamName = Literal["stdout", "stderr"]


def _event(
    kind: Literal["chunk", "exit"],
    stream: _StreamName | None,
    text: str = "",
    *,
    returncode: int | None = None,
) -> ProcessStreamEvent:
    return {"type": kind, "stream": stream, "text": text, "returncode": returncode}


class _ExitFields(TypedDict):
    output_truncated: bool
    stdout_truncated: NotRequired[bool]
    stderr_truncated: NotRequired[bool]
    stdout_tail: NotRequired[str]


class _SharedBudget:
    """One ``max_output_bytes`` for stdout and stderr together. The stream that crosses
    it gets a note saying where output was cut, and nothing is emitted after that.

    Pure: the caller holds a lock around ``take`` because both streams use it."""

    def __init__(self, max_output_bytes: int | None) -> None:
        self._limit = max_output_bytes
        self._suffix = (
            f"\n[subprocess output truncated at {max_output_bytes} bytes]".encode()
            if max_output_bytes is not None
            else b""
        )
        self._content_limit = (
            max(0, max_output_bytes - len(self._suffix)) if max_output_bytes is not None else 0
        )
        self._emitted = 0
        self.truncated = False

    def take(self, stream: _StreamName, chunk: bytes) -> bytes | None:
        """The part of ``chunk`` to emit, ending in the note when it crosses the budget,
        or ``None`` once output was cut."""
        if self._limit is None:
            return chunk
        if self.truncated:
            return None
        remaining = self._content_limit - self._emitted
        if len(chunk) > remaining:
            self.truncated = True
            emitted = (chunk[: max(0, remaining)] + self._suffix)[: self._limit]
            self._emitted += len(emitted)
            return emitted
        self._emitted += len(chunk)
        return chunk

    def take_stop_line(self, line: bytes) -> bytes | None:
        """Raticode's own stop or timeout line counts against the shared budget."""
        return self.take("stderr", line)

    def stderr_tail(self) -> str:
        return ""

    def exit_fields(self) -> _ExitFields:
        return {"output_truncated": self.truncated}


class _SeparateBudgets:
    """``max_output_bytes`` for each stream, and no note in either. stdout keeps its
    start and remembers its last ``STREAM_TAIL_BYTES`` for a failure reason; stderr
    keeps its start and holds back its last ``STREAM_TAIL_BYTES``, where errors print,
    for ``stderr_tail`` once the stream ends. Pure."""

    def __init__(self, max_output_bytes: int | None) -> None:
        self._limit = max_output_bytes
        self._tail_size = min(STREAM_TAIL_BYTES, max_output_bytes or 0)
        self._emitted = {"stdout": 0, "stderr": 0}
        self._stderr_held = bytearray()
        self._stdout_recent = bytearray()
        self.stdout_cut = False
        self.stderr_cut = False

    def take(self, stream: _StreamName, chunk: bytes) -> bytes:
        """The part of ``chunk`` to emit now under its own stream's budget."""
        if self._limit is None:
            return chunk
        if stream == "stdout":
            self._stdout_recent.extend(chunk)
            del self._stdout_recent[: max(0, len(self._stdout_recent) - STREAM_TAIL_BYTES)]
            if self.stdout_cut:
                return b""
            cut = self._head("stdout", chunk, self._limit)
            self.stdout_cut = cut < len(chunk)
            return chunk[:cut]
        if self._stderr_held or self.stderr_cut:
            self._hold_stderr(chunk)
            return b""
        cut = self._head("stderr", chunk, self._limit - self._tail_size)
        if cut < len(chunk):
            self._hold_stderr(chunk[cut:])
        return chunk[:cut]

    def _head(self, stream: _StreamName, chunk: bytes, limit: int) -> int:
        """How much of ``chunk`` fits the stream's start, cut at a character boundary
        measured from the start of the stream."""
        remaining = limit - self._emitted[stream]
        cut = len(chunk) if len(chunk) <= remaining else _utf8_boundary(chunk, remaining)
        self._emitted[stream] += cut
        return cut

    def _hold_stderr(self, data: bytes) -> None:
        held = self._stderr_held
        held.extend(data)
        if len(held) > self._tail_size:
            del held[: len(held) - self._tail_size]
            self.stderr_cut = True

    def take_stop_line(self, line: bytes) -> bytes:
        """Raticode's own stop or timeout line, never cut."""
        return line

    def stderr_tail(self) -> str:
        """The held-back end of stderr, dropping a character cut at its start."""
        held = self._stderr_held
        return _decode_tail(held) if self.stderr_cut else held.decode(errors="replace")

    def exit_fields(self) -> _ExitFields:
        fields: _ExitFields = {
            "output_truncated": self.stdout_cut or self.stderr_cut,
            "stdout_truncated": self.stdout_cut,
            "stderr_truncated": self.stderr_cut,
        }
        if self.stdout_cut:
            fields["stdout_tail"] = _decode_tail(self._stdout_recent)
        return fields


async def stream_subprocess(
    cmd: list[str],
    *,
    cancel_event: threading.Event | None = None,
    cwd: str | os.PathLike[str] | None = None,
    env: dict[str, str] | None = None,
    timeout: float | None = None,
    stdin: bytes | None = None,
    max_output_bytes: int | None = None,
    on_stdout: Callable[[str], None] | None = None,
    protocol_stdout: bool = False,
    separate_budgets: bool = False,
) -> AsyncGenerator[ProcessStreamEvent, None]:
    """Stream output, optionally leaving stdout framing intact for protocol readers.

    Protocol consumers must bound records and retained content themselves. The
    subprocess budget then applies to stderr only, never to JSON wire records.

    By default stdout and stderr share one ``max_output_bytes`` budget and a note saying
    where output was cut is written into the stream that crossed it. With
    ``separate_budgets`` each stream gets the whole budget and no note is written:
    stdout keeps its start, stderr keeps its start and its last ``STREAM_TAIL_BYTES``,
    and the final exit event says which stream was cut.
    """
    merged_env = build_subprocess_env(env)

    async def _stream(process: anyio.abc.Process) -> AsyncGenerator[ProcessStreamEvent, None]:
        deadline = time.monotonic() + timeout if timeout is not None else None

        async def write_stdin() -> None:
            if process.stdin is None:
                return
            try:
                if stdin:
                    await process.stdin.send(stdin)
                await process.stdin.aclose()
            except (BrokenPipeError, anyio.BrokenResourceError):
                # The child may reject the request or exit before reading it.
                # Preserve its exit status and stderr instead of failing the reader.
                pass

        send, receive = anyio.create_memory_object_stream[ProcessStreamEvent](100)
        stream_done_count = 0
        output_done = anyio.Event()
        exited = False
        returncode: int | None = None

        budget: _SharedBudget | _SeparateBudgets = (
            _SeparateBudgets if separate_budgets else _SharedBudget
        )(max_output_bytes)
        # stdout and stderr are read in parallel and both take from the budget.
        output_lock = anyio.Lock()

        async def send_stderr_text(text: str) -> None:
            async with output_lock:
                chunk = budget.take_stop_line(text.encode())
            if chunk is None:
                return
            await send.send(_event("chunk", "stderr", chunk.decode(errors="replace")))

        async def read_stream(
            stream_name: Literal["stdout", "stderr"],
            stream: anyio.abc.ByteReceiveStream | None,
        ) -> None:
            if stream is None:
                await send.send(_event("exit", stream_name))
                return
            decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
            observer_decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
            while True:
                try:
                    chunk = await stream.receive()
                except anyio.EndOfStream:
                    break
                if not chunk:
                    break
                # Structured answers must survive even when retained tool logs fill up.
                if stream_name == "stdout" and on_stdout is not None:
                    on_stdout(observer_decoder.decode(chunk))
                bounded: bytes | None = chunk
                if not (protocol_stdout and stream_name == "stdout"):
                    async with output_lock:
                        bounded = budget.take(stream_name, chunk)
                if bounded is None:
                    continue
                text = decoder.decode(bounded)
                if not text:
                    continue
                await send.send(_event("chunk", stream_name, text))
            if stream_name == "stdout" and on_stdout is not None:
                on_stdout(observer_decoder.decode(b"", final=True))
            tail = decoder.decode(b"", final=True)
            if tail:
                await send.send(_event("chunk", stream_name, tail))
            if stream_name == "stderr":
                # The held-back end of a long stderr, where the error usually is.
                text = budget.stderr_tail()
                if text:
                    await send.send(_event("chunk", "stderr", text))
            await send.send(_event("exit", stream_name))

        async def wait_for_process() -> None:
            nonlocal returncode
            stopped = False
            timed_out = False
            # A child can retain the pipes after its parent exits. Keep Stop and
            # timeout active until both the process and its output have finished.
            while process.returncode is None or stream_done_count < 2:
                if cancel_event is not None and cancel_event.is_set():
                    stopped = True
                    await _terminate_process_tree(process)
                    break
                if deadline is not None and time.monotonic() >= deadline:
                    timed_out = True
                    await _terminate_process_tree(process)
                    break
                if process.returncode is None:
                    with anyio.move_on_after(0.1):
                        await process.wait()
                else:
                    with anyio.move_on_after(0.1):
                        await output_done.wait()
            await process.wait()
            returncode = process.returncode if process.returncode is not None else 130
            if timed_out:
                returncode = 124
            if stopped:
                returncode = 130
            if stopped:
                await send_stderr_text("Process stopped by user\n")
            if timed_out:
                await send_stderr_text(f"Process timed out after {timeout:g} seconds\n")
            await send.send(_event("exit", None, returncode=returncode))

        async def pump() -> None:
            try:
                async with anyio.create_task_group() as tg:
                    tg.start_soon(read_stream, "stdout", process.stdout)
                    tg.start_soon(read_stream, "stderr", process.stderr)
                    tg.start_soon(wait_for_process)
                    # Drain both output pipes and watch cancellation while feeding input.
                    # Otherwise a full pipe can prevent Stop and timeout from taking effect.
                    tg.start_soon(write_stdin)
            finally:
                send.close()

        # The readers' task group lives in a task of its own. Entered here, it would
        # stay open across each ``yield``, and closing this generator from any other
        # task (asyncio closes a dropped generator from a new one) fails with
        # "Attempted to exit cancel scope in a different task".
        readers = asyncio.get_running_loop().create_task(pump())
        try:
            async with receive:
                async for event in receive:
                    if event["type"] == "exit" and event["stream"] in {"stdout", "stderr"}:
                        stream_done_count += 1
                        if stream_done_count >= 2:
                            output_done.set()
                    elif event["type"] == "exit" and event["stream"] is None:
                        exited = True
                    else:
                        yield event

                    if exited and stream_done_count >= 2:
                        break
        finally:
            # Stops readers still running after the exit, an early close or a failure.
            readers.cancel()
            with anyio.CancelScope(shield=True):
                await asyncio.wait([readers])
            failure = None if readers.cancelled() else readers.exception()
        if failure is not None:
            raise failure

        final: ProcessStreamEvent = {
            "type": "exit",
            "stream": None,
            "text": "",
            "returncode": returncode if returncode is not None else 130,
            **budget.exit_fields(),
        }
        yield final

    from gofer.core.credential_mask import placeholders_cleared

    # A masked command's placeholder files go after it ends.
    with placeholders_cleared(cmd):
        process = await anyio.open_process(
            scoped_command(cmd, merged_env),
            cwd=cwd,
            env=merged_env,
            start_new_session=True,
        )
        completed = False
        try:
            # Close the inner generator here, in the task that started its task group.
            # Left to the garbage collector, asyncio closes it from a new task, and
            # anyio refuses to exit a cancel scope from a task other than its own.
            async with aclosing(_stream(process)) as events:
                async for event in events:
                    yield event
            completed = True
        finally:
            # Cancellation must settle the whole process group before the owning
            # workflow can report Stopped. Cleanup must survive its cancelled scope.
            with anyio.CancelScope(shield=True):
                if not completed or process.returncode is None:
                    await _terminate_process_tree(process)
                await process.aclose()


async def _terminate_process_tree(process: Any) -> None:
    if os.name != "nt":
        pid = getattr(process, "pid", None)
        if pid is not None:
            try:
                os.killpg(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            except OSError:
                process.terminate()
        else:
            process.terminate()
    else:
        await _terminate_windows_process_tree(process, force=False)

    with anyio.move_on_after(2):
        await process.wait()
    # A reaped POSIX group leader does not mean its descendants have exited.
    # Escalate against the group even when the leader accepted SIGTERM.
    if process.returncode is not None and (
        os.name == "nt" or getattr(process, "pid", None) is None
    ):
        return

    if os.name != "nt":
        pid = getattr(process, "pid", None)
        if pid is not None:
            try:
                os.killpg(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except OSError:
                if process.returncode is None:
                    process.kill()
        else:
            process.kill()
    else:
        await _terminate_windows_process_tree(process, force=True)


async def _terminate_windows_process_tree(process: Any, *, force: bool) -> None:
    pid = getattr(process, "pid", None)
    if pid is None:
        if force:
            process.kill()
        else:
            process.terminate()
        return

    command = ["taskkill", "/PID", str(pid), "/T"]
    if force:
        command.append("/F")
    try:
        await anyio.run_process(command, check=False)
    except OSError:
        if force:
            process.kill()
        else:
            process.terminate()
