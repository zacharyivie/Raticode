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
from collections.abc import AsyncGenerator, Callable, Iterable, Mapping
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
    # Set on the final exit event when ``quiet_stop`` ended the process.
    quiet_stopped: NotRequired[bool]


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
    # RT Computer Use's admin token: whoever holds it can grant screen control.
    "GOFER_COMPUTER_ADMIN_TOKEN",
    "GOFER_THUMBNAIL_TOKEN",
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
# The submodule settings pin git's defaults against the user's global config: with
# ``diff.submodule=diff`` a patch diff runs ``git diff`` inside a nested repository whose
# commit changed, without --no-ext-diff or --no-textconv, so that repository's own diff
# programs run outside any sandbox. ``submodule.recurse`` and ``status.submoduleSummary``
# would likewise send checkout, reset and status into nested repositories. The env sets
# GIT_GRAFT_FILE=/dev/null, and without ``advice.graftFileDeprecated=false`` git's notice
# about it would lead every error message in place of git's real error.
# ``log.showSignature=false``: with it on, ``git log`` and ``git show`` check the
# signature of every signed commit they print and run ``gpg.program`` to do it. A
# folder's own config can turn it on and name that program, and anyone can add a
# commit with a ``gpgsig`` header, no key needed.
NO_REPOSITORY_PROGRAMS = (
    "-c",
    "core.fsmonitor=false",
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "diff.submodule=short",
    "-c",
    "submodule.recurse=false",
    "-c",
    "status.submoduleSummary=false",
    "-c",
    "advice.graftFileDeprecated=false",
    "-c",
    "log.showSignature=false",
)

# For the git commands behind the user's own Commit button (commit_message.py and
# generation_jobs.py). Those keep the repository's hooks and signing on purpose, so they
# can't use NO_REPOSITORY_PROGRAMS, but they share its fsmonitor and diff.submodule pins:
# a global ``diff.submodule=diff`` would run a nested repository's diff programs.
# Every git argument list in those two files starts "git", then this, so no copy drops a
# flag (tests/unit/test_git_repository_programs.py checks it).
COMMIT_BUTTON_GIT_SETTINGS = (
    "-c",
    "core.fsmonitor=false",
    "-c",
    "diff.submodule=short",
)

# Repository-scoped settings that name commands git runs on file contents: clean, smudge
# and process filters (``add``, ``status``, ``checkout``/``worktree add``), diff textconv
# and external diff drivers, merge drivers (rebase, merge), and hooks named in config
# (``hook.<name>.command``, git 2.54 and later), which ``core.hooksPath`` doesn't turn off
# and ``--no-verify`` only partly skips: post-commit, post-checkout and
# reference-transaction still run. Same list as the desktop's git-status.cjs, plus merge
# drivers, which the backend's landing step can reach. The lfs keys name programs git-lfs
# runs from inside its own filter. The gpg keys name the programs git runs to sign a
# commit (a repository can set ``commit.gpgSign`` for the landing rebase) or check a
# signature (``merge.verifySignatures``); they become ``false``, so signing fails.
# Raticode's own commit-msg hook comes in at command scope (GIT_CONFIG_PARAMETERS), so it
# is never one of these.
_REPOSITORY_COMMAND_KEYS = (
    r"^(filter\..+\.(clean|smudge|process)|diff\..+\.(textconv|command)|merge\..+\.driver"
    r"|hook\..+\.command"
    r"|lfs\.customtransfer\..+\.path|lfs\.standalonetransferagent"
    r"|lfs\.extension\..+\.(clean|smudge)"
    r"|gpg\.program|gpg\.(openpgp|x509|ssh)\.program|gpg\.ssh\.defaultkeycommand)$"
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
    "program": "false",
    "defaultkeycommand": "false",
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
    lazy_fetch: bool = True,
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
    lazy_fetch: bool = True,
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
    lazy_fetch: bool = True,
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
    lazy_fetch: bool = True,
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

    With ``lazy_fetch=False`` git never fetches a missing object (``GIT_NO_LAZY_FETCH``,
    and ``GIT_ALLOW_PROTOCOL=none`` for git older than 2.44).
    A folder's own config can name a "promisor" remote, as a partial clone does, and a
    read that needs a missing object would then fetch it through that remote, running the
    folder's ``core.sshCommand`` or whatever transport it names. Automatic reads of a
    project pass it off and fail on such an object instead; commands that must check out
    a real partial clone, such as ``worktree add``, keep it on.

    Nested repositories in the checkout (gitlinks) are never looked inside, since git
    would run ``git status`` in each one with that repository's own filters
    (``_nested_status_safe``): ``status``, ``diff``, ``diff-files`` and ``diff-index``
    get ``--ignore-submodules=dirty``, so a nested repository's new commit still shows
    but changes inside it don't, and ``add -A``, the only ``add`` it takes, stages
    through ``_stage_all``.
    """
    where = [f"--git-dir={cwd}"] if git_dir else ["-C", str(cwd)]
    settings = [part for setting in config for part in ("-c", setting)]
    base = build_subprocess_env() if env is None else env
    sealed = untrusted_repository_git_env(cwd, {**base, "GIT_TERMINAL_PROMPT": "0"})
    if not lazy_fetch:
        sealed["GIT_NO_LAZY_FETCH"] = "1"
        # GIT_NO_LAZY_FETCH is new in git 2.44; older git, such as the git macOS ships,
        # ignores it. Allowing no transport at all blocks the fetch on any git.
        sealed["GIT_ALLOW_PROTOCOL"] = "none"
    args, stage_all = _nested_status_safe(args, git_dir=git_dir)
    if stage_all:
        # ``args`` is what came before ``add -A``, such as ``-c`` settings.
        return _stage_all(
            ["git", *NO_REPOSITORY_PROGRAMS, *settings, *where, *args],
            sealed,
            timeout=timeout,
            text=text,
        )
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


# Nested repositories ---------------------------------------------------------------------
#
# A gitlink (a nested repository the index records by commit, such as a submodule or a
# repository a worker made with ``git init`` and staged) makes git run
# ``git status --porcelain=2`` inside that repository to see whether its files changed.
# That child reads the nested repository's own config and attributes, which a worker can
# write, and runs any filter they name, outside every sandbox. None of the settings
# untrusted_repository_git_env reads beforehand reach it, since the filter's name is
# only in the nested config, and ``diff.ignoreSubmodules`` doesn't stop it either: a
# ``.gitmodules`` entry's ``ignore = none`` overrides that setting.
#
# Two things stop it, both decided when git runs, so no earlier look at the folder can
# go stale: ``--ignore-submodules=dirty`` on the command line, which nothing in a
# repository overrides, for the commands that compare files with the index or a commit,
# and for ``add -A``, which takes no such option, an index with no gitlinks in it
# (``_stage_all``).

# Options before the subcommand that take a value as the next argument.
_GIT_OPTIONS_WITH_VALUE = frozenset({"-c", "-C", "--git-dir", "--work-tree", "--namespace"})
# Commands that compare the checkout's files and so look inside every gitlink.
_FILE_COMPARING_COMMANDS = frozenset({"status", "diff", "diff-files", "diff-index"})


def _nested_status_safe(args: tuple[str, ...], *, git_dir: bool) -> tuple[tuple[str, ...], bool]:
    """``args`` changed so git never looks inside a nested repository, and whether the
    command is ``add -A``, returned as just the options before it for ``_stage_all``.

    Raises ValueError for any other form of ``add``, which would look inside gitlinks
    too, so a new caller can't quietly bring that back.
    """
    index = 0
    while index < len(args) and args[index].startswith("-"):
        index += 2 if args[index] in _GIT_OPTIONS_WITH_VALUE else 1
    if index >= len(args):
        return args, False
    command, rest = args[index], args[index + 1 :]
    if command in _FILE_COMPARING_COMMANDS:
        return (*args[: index + 1], "--ignore-submodules=dirty", *rest), False
    if command == "add":
        if rest not in (("-A",), ("--all",)) or git_dir:
            raise ValueError(
                "run_repository_git stages only with `add -A` in a checkout: other forms "
                "of `git add` run `git status` inside nested repositories"
            )
        return args[:index], True
    return args, False


def _stage_all(
    git: list[str], env: dict[str, str], *, timeout: float, text: bool
) -> subprocess.CompletedProcess[Any]:
    """``git add -A`` without git looking inside any nested repository.

    ``git`` is the command up to the subcommand; ``env`` is already sealed. Git runs
    ``git status`` inside each gitlink in the index during ``add -A`` (and
    ``diff.ignoreSubmodules`` doesn't change that), so the work happens on a private copy
    of the index, which nothing else can change while it runs:

    1. git's own ``index.lock`` is taken, as ``git add`` takes it, and the index copied;
    2. the gitlinks are read from the copy;
    3. ``add -A`` stages everything else, with each gitlink's path left out;
    4. ``update-index`` records each gitlink's current commit from its HEAD file, or
       drops it when its folder is gone, which never runs git inside it;
    5. the copy replaces the real index through the lock.

    A nested repository that isn't in the copy is new to the index, and ``add -A`` adds
    it as a gitlink by reading its HEAD, without running anything in it. Returns the
    ``add`` step's process, or the first failing step's; the real index is left as it
    was unless every step succeeded.
    """
    import shutil
    import tempfile

    def failed(args: list[str], message: str) -> subprocess.CompletedProcess[Any]:
        result = subprocess.CompletedProcess(args, 128, b"", message.encode())
        return finished(result)

    def run(*args: str, input: bytes | None = None, index: Path | None = None) -> Any:
        return subprocess.run(
            [*git, *args],
            input=input,
            stdin=subprocess.DEVNULL if input is None else None,
            capture_output=True,
            timeout=timeout,
            check=False,
            env=env if index is None else {**env, "GIT_INDEX_FILE": str(index)},
        )

    def finished(result: Any) -> subprocess.CompletedProcess[Any]:
        if not text:
            return result  # type: ignore[no-any-return]
        return subprocess.CompletedProcess(
            result.args,
            result.returncode,
            os.fsdecode(result.stdout),
            os.fsdecode(result.stderr),
        )

    found = run("rev-parse", "--path-format=absolute", "--show-toplevel", "--git-path", "index")
    lines = found.stdout.decode(errors="surrogateescape").splitlines()
    if found.returncode or len(lines) != 2:
        return finished(found)
    # Paths from ls-files and for update-index are relative to the checkout's top.
    git = [*git, "-C", lines[0]]
    real = Path(lines[1])
    lock = real.with_name(real.name + ".lock")
    try:
        descriptor = os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
    except FileExistsError:
        return failed(
            git,
            f"fatal: Unable to create '{lock}': File exists.\n\n"
            "Another git process seems to be running in this repository.\n",
        )
    except OSError as exc:
        return failed(git, f"fatal: Unable to create '{lock}': {exc}\n")
    folder = Path(tempfile.mkdtemp(prefix="raticode-index-"))
    replaced = False
    try:
        private = folder / "index"
        before = real.read_bytes() if real.is_file() else None
        if before is not None:
            private.write_bytes(before)
        listed = run("ls-files", "--stage", "-z", index=private)
        if listed.returncode:
            return finished(listed)
        gitlinks = list(
            dict.fromkeys(
                entry.split(b"\t", 1)[1]
                for entry in listed.stdout.split(b"\0")
                if entry.startswith(b"160000 ") and b"\t" in entry
            )
        )
        if gitlinks:
            pathspecs = b":/\0" + b"".join(b":(top,exclude,literal)" + p + b"\0" for p in gitlinks)
            added = run(
                "add",
                "-A",
                "--pathspec-from-file=-",
                "--pathspec-file-nul",
                input=pathspecs,
                index=private,
            )
        else:
            added = run("add", "-A", index=private)
        if added.returncode:
            return finished(added)
        if gitlinks:
            updated = run(
                "update-index",
                "--add",
                "--remove",
                "-z",
                "--stdin",
                input=b"".join(p + b"\0" for p in gitlinks),
                index=private,
            )
            if updated.returncode:
                return finished(updated)
        staged = private.read_bytes() if private.is_file() else None
        if staged is not None and staged != before:
            try:
                with os.fdopen(descriptor, "wb") as handle:
                    descriptor = -1
                    handle.write(staged)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(lock, real)
                replaced = True
            except OSError as exc:
                return failed(added.args, f"fatal: couldn't write the index {real}: {exc}\n")
        return finished(added)
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        if not replaced:
            lock.unlink(missing_ok=True)
        shutil.rmtree(folder, ignore_errors=True)


def git_config_count(env: Mapping[str, str]) -> int:
    """How many GIT_CONFIG_KEY_/VALUE_ pairs ``env`` holds; 0 for a count git rejects."""
    try:
        return max(0, int(env.get("GIT_CONFIG_COUNT", "0")))
    except ValueError:
        return 0


def with_git_config(env: Mapping[str, str], settings: Mapping[str, str]) -> dict[str, str]:
    """A copy of ``env`` with ``settings`` added after any GIT_CONFIG_COUNT entries in it.

    These have command-line precedence, above every config file, and their keys may
    contain ``=``.
    """
    merged = dict(env)
    index = git_config_count(merged)
    for key, value in settings.items():
        merged[f"GIT_CONFIG_KEY_{index}"] = key
        merged[f"GIT_CONFIG_VALUE_{index}"] = value
        index += 1
    merged["GIT_CONFIG_COUNT"] = str(index)
    return merged


GIT_PUSH_BLOCKED_HELPER = "raticode-push-blocked-ask-the-user"


def git_push_blocked_environment(env: Mapping[str, str]) -> dict[str, str]:
    """Overrides for ``env`` that make every ``git push`` fail; fetch and commit still work.

    ``env`` is the whole environment they will be merged into (parent included), so the
    setting goes after every GIT_CONFIG_COUNT entry already there. Git rewrites each push
    URL to an unknown transport. This guards against accidental pushes by agents. It is
    not a sandbox: a process that edits its own environment or config can undo it.
    """
    merged = with_git_config(env, {f"url.{GIT_PUSH_BLOCKED_HELPER}://.pushInsteadOf": ""})
    return {key: value for key, value in merged.items() if env.get(key) != value}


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
    # Never set by a budget; listed so the exit event's own fields unpack into it.
    quiet_stopped: NotRequired[bool]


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
    quiet_stop: Callable[[], float | None] | None = None,
) -> AsyncGenerator[ProcessStreamEvent, None]:
    """Stream output, optionally leaving stdout framing intact for protocol readers.

    Protocol consumers must bound records and retained content themselves. The
    subprocess budget then applies to stderr only, never to JSON wire records.

    By default stdout and stderr share one ``max_output_bytes`` budget and a note saying
    where output was cut is written into the stream that crossed it. With
    ``separate_budgets`` each stream gets the whole budget and no note is written:
    stdout keeps its start, stderr keeps its start and its last ``STREAM_TAIL_BYTES``,
    and the final exit event says which stream was cut.

    ``quiet_stop`` returns a number of seconds once the caller has what it needs from
    the process, or None. When stdout has then printed nothing for that long and the
    process hasn't finished, its process tree is stopped as Stop does (SIGTERM, then
    SIGKILL) and the final exit event has ``quiet_stopped``. Output resets the wait.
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
        quiet_stopped = False
        # When stdout last printed anything, for ``quiet_stop``.
        stdout_at = time.monotonic()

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
            nonlocal stdout_at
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
                if stream_name == "stdout":
                    stdout_at = time.monotonic()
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
            nonlocal returncode, quiet_stopped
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
                quiet_seconds = quiet_stop() if quiet_stop is not None else None
                if quiet_seconds is not None and time.monotonic() - stdout_at >= quiet_seconds:
                    quiet_stopped = True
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
        if quiet_stopped:
            final["quiet_stopped"] = True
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


_TASKKILL_SECONDS = 10
_LEADER_WAIT_SECONDS = 10


def stop_process_tree(process: subprocess.Popen[Any], grace: float = 0.0) -> None:
    """Stop a synchronous child and everything it started, then wait for the child.

    On POSIX the child must lead its own process group (``start_new_session=True``):
    the group gets SIGTERM, up to ``grace`` seconds to exit, then SIGKILL, which is
    sent even when the leader has already exited because its helpers may not have.
    On Windows ``taskkill /T`` stops the tree, forced after ``grace`` seconds.
    """
    if os.name == "nt":
        _taskkill_tree(process, force=False)
        _wait_for_leader(process, grace)
        _taskkill_tree(process, force=True)
    else:
        _signal_group(process, signal.SIGTERM)
        _wait_for_leader(process, grace)
        _signal_group(process, signal.SIGKILL)
    # A child that wasn't a group leader, or a taskkill that failed, leaves it running.
    if process.poll() is None:
        try:
            process.kill()
        except OSError:
            pass
    _wait_for_leader(process, _LEADER_WAIT_SECONDS)


def _signal_group(process: subprocess.Popen[Any], sent: signal.Signals) -> None:
    try:
        os.killpg(process.pid, sent)
    except ProcessLookupError:
        pass
    except OSError:
        if process.poll() is None:
            process.kill()


def _taskkill_tree(process: subprocess.Popen[Any], *, force: bool) -> None:
    command = ["taskkill", "/PID", str(process.pid), "/T"]
    if force:
        command.append("/F")
    try:
        subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=_TASKKILL_SECONDS,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        if force and process.poll() is None:
            process.kill()


def _wait_for_leader(process: subprocess.Popen[Any], seconds: float) -> None:
    if seconds <= 0:
        return
    try:
        process.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        pass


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
