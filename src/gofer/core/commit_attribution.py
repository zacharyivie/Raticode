"""Settings > Rem > Remove Co-authored-by lines: where the check runs.

All of it is deterministic Python (gofer.utils.commit_trailers); a model never does it.

- Commits Raticode's own code makes (landing, worktree runs, the Source Control
  panel) pass their message through ``clean_commit_message`` first.
- Every child process Raticode starts (Rem threads, workers, workflow agent steps
  and commands) gets two git hooks through
  ``GIT_CONFIG_PARAMETERS`` (see ``hook_environment``). Claude Code processes also
  get them as ``GIT_CONFIG_COUNT`` entries (``count_hook_environment``): Claude Code's
  sandbox replaces ``GIT_CONFIG_PARAMETERS`` in its shell with its proxy settings,
  but appends to ``GIT_CONFIG_COUNT``. Codex keeps ``GIT_CONFIG_PARAMETERS`` and may
  drop ``*KEY*`` names (``shell_environment_policy``), which would leave git with a
  count and no keys, so it gets only the first form. A hook named in both runs once.
  ``Raticode git-hook commit-msg FILE`` runs before git creates a commit, next to the
  repository's own hooks, so ``git commit`` and ``git merge`` in an agent's shell
  are cleaned without the model doing anything. Git skips commit-msg for
  ``--no-verify``, ``cherry-pick``, ``rebase`` and ``commit-tree``, and an agent can
  write any message through those, so ``Raticode git-hook pre-push REMOTE URL``
  stops a push that would send a commit still holding the line.
- Raticode's landing of a change worktree removes the line from the branch's own
  commits before they reach the landing branch (``clean_branch``), whichever way
  they were made.
- Claude Code turns get ``CLAUDE_SETTINGS`` (``claude_settings``, ``claude_command``):
  without it Claude Code tells its model to end every commit message with its own
  Co-Authored-By line and every pull request with a "Generated with" line.

Config-based hooks (``hook.<name>.command``) need Git 2.54 or later; older versions
ignore them, and ``config_hooks_supported`` says which this computer has.
"""

from __future__ import annotations

import functools
import json
import os
import shlex
import subprocess
import tempfile
from collections.abc import Mapping
from pathlib import Path

from gofer.utils.commit_trailers import has_co_author_line, strip_co_author_lines

HOOK_NAME = "raticode-remove-co-authors"
PUSH_HOOK_NAME = "raticode-check-pushed-co-authors"
# Claude Code's own switch for the Co-Authored-By line it asks its model to add to
# commits and the "Generated with Claude Code" line for pull requests. ``attribution``
# with empty texts is the current form; ``includeCoAuthoredBy`` is the older one, which
# Claude Code still reads.
CLAUDE_SETTINGS: dict[str, object] = {
    "attribution": {"commit": "", "pr": ""},
    "includeCoAuthoredBy": False,
}
_PARAMETERS = "GIT_CONFIG_PARAMETERS"
_TRUSTED_BIN = ".gofer-trusted-bin"
_CLI_NAMES = ("Raticode", "Raticode.exe", "Raticode.cmd", "Raticode.bat")


def enabled() -> bool:
    from gofer.core.provider_preferences import strip_co_authors_enabled

    return strip_co_authors_enabled()


def clean_commit_message(message: str) -> str:
    """``message`` as Raticode should commit it under the current setting."""
    return strip_co_author_lines(message) if enabled() else message


def trusted_cli(data_dir: Path | None = None) -> Path | None:
    """The Raticode CLI copy in the data root's trusted folder, if the app made one."""
    from gofer.utils.paths import get_data_dir

    try:
        folder = (data_dir or get_data_dir()).resolve().parent / _TRUSTED_BIN
    except OSError:
        return None
    for name in _CLI_NAMES:
        candidate = folder / name
        if candidate.is_file():
            return candidate
    return None


def _sq(value: str) -> str:
    """Git's own quoting for GIT_CONFIG_PARAMETERS entries."""
    return "'" + value.replace("'", "'\\''") + "'"


def hook_command(cli: Path, event: str = "commit-msg") -> str:
    # Git runs the command through sh (Git for Windows ships one) with the message
    # file (commit-msg) or the remote's name and URL (pre-push) appended.
    path = cli.as_posix() if os.name == "nt" else str(cli)
    return f"{shlex.quote(path)} git-hook {event}"


def _hook_entries(cli: Path) -> tuple[tuple[str, str], ...]:
    return (
        (f"hook.{HOOK_NAME}.event", "commit-msg"),
        (f"hook.{HOOK_NAME}.command", hook_command(cli)),
        (f"hook.{PUSH_HOOK_NAME}.event", "pre-push"),
        (f"hook.{PUSH_HOOK_NAME}.command", hook_command(cli, "pre-push")),
    )


def hook_parameters(cli: Path) -> str:
    return " ".join(f"{_sq(key)}={_sq(value)}" for key, value in _hook_entries(cli))


def hook_environment(env: dict[str, str], cli: Path | None = None) -> dict[str, str]:
    """GIT_CONFIG_PARAMETERS for ``env`` with the commit-msg hook added, or ``{}``.

    Empty while the setting is off, when the trusted CLI is missing, or when ``env``
    already has the hook. Existing entries (from ``git -c`` or an outer process) stay
    in front.
    """
    current = env.get(_PARAMETERS, "")
    if f"hook.{HOOK_NAME}." in current or not enabled():
        return {}
    cli = cli or trusted_cli()
    if cli is None:
        return {}
    added = hook_parameters(cli)
    return {_PARAMETERS: f"{current} {added}" if current.strip() else added}


def count_hook_environment(env: Mapping[str, str], cli: Path | None = None) -> dict[str, str]:
    """The same hook as GIT_CONFIG_COUNT/KEY/VALUE entries after ``env``'s own, or ``{}``.

    ``env`` must be the child's whole environment (parent included), so the new entries
    go after every existing one. For Claude Code only; see the module docstring.
    """
    from gofer.utils.process import git_config_count, with_git_config

    keys = {env.get(f"GIT_CONFIG_KEY_{index}") for index in range(git_config_count(env))}
    if f"hook.{HOOK_NAME}.command" in keys or not enabled():
        return {}
    cli = cli or trusted_cli()
    if cli is None:
        return {}
    merged = with_git_config(env, dict(_hook_entries(cli)))
    return {key: value for key, value in merged.items() if env.get(key) != value}


def claude_settings() -> dict[str, object]:
    """Settings a Claude Code process adds to its ``--settings`` JSON; ``{}`` while off."""
    return json.loads(json.dumps(CLAUDE_SETTINGS)) if enabled() else {}


def _with_claude_settings(value: object) -> dict[str, object] | None:
    if not isinstance(value, dict):
        return None
    merged = dict(value)
    attribution = merged.get("attribution")
    merged["attribution"] = {
        **(attribution if isinstance(attribution, dict) else {}),
        **CLAUDE_SETTINGS["attribution"],  # type: ignore[dict-item]
    }
    merged["includeCoAuthoredBy"] = False
    return merged


def claude_command(command: list[str]) -> list[str]:
    """A Claude Code ``command`` with Claude Code's own commit attribution off.

    The settings join the command's last inline ``--settings`` JSON, since a second
    ``--settings`` could replace it; with none they go on as a new one. A command whose
    ``--settings`` names a file is left as it was, and the git hooks still clean its
    commits. Unchanged while the setting is off.
    """
    if not enabled():
        return command
    found: tuple[int, dict[str, object]] | None = None
    for index, arg in enumerate(command):
        if arg == "--settings" and index + 1 < len(command):
            position, raw = index + 1, command[index + 1]
        elif arg.startswith("--settings="):
            position, raw = index, arg.removeprefix("--settings=")
        else:
            continue
        try:
            merged = _with_claude_settings(json.loads(raw))
        except ValueError:
            merged = None
        if merged is None:
            return command
        found = (position, merged)
    text = json.dumps(found[1] if found else CLAUDE_SETTINGS, separators=(",", ":"))
    if found is None:
        return [*command, "--settings", text]
    position = found[0]
    changed = list(command)
    changed[position] = text if changed[position - 1] == "--settings" else f"--settings={text}"
    return changed


def _git_bytes(repository: str | Path, *args: str, input: bytes | None = None) -> bytes:
    from gofer.utils.process import run_repository_git

    done = run_repository_git(repository, *args, timeout=60, input=input, text=False)
    if done.returncode != 0:
        raise OSError(done.stderr.decode("utf-8", errors="replace").strip() or "git failed")
    return done.stdout


def _cleaned_commit(raw: bytes, parents: Mapping[str, str]) -> bytes:
    """A commit object with its message cleaned and parents renamed, headers kept.

    A signature header goes, since it no longer matches the new object.
    """
    headers, _, message = raw.partition(b"\n\n")
    kept: list[bytes] = []
    signature = False
    for line in headers.split(b"\n"):
        if signature and line.startswith(b" "):
            continue
        signature = line.startswith((b"gpgsig ", b"gpgsig-sha256 "))
        if signature:
            continue
        if line.startswith(b"parent "):
            old = line[7:].decode("ascii")
            line = b"parent " + parents.get(old, old).encode("ascii")
        kept.append(line)
    text = message.decode("utf-8", errors="surrogateescape")
    cleaned = strip_co_author_lines(text).encode("utf-8", errors="surrogateescape")
    return b"\n".join(kept) + b"\n\n" + cleaned


def clean_branch(repository: str | Path, branch: str, since: str, tip: str) -> str:
    """Remove Co-authored-by lines from ``branch``'s commits ``since..tip``; its new tip.

    For commits made any way at all, including those git's commit-msg hook never saw.
    Only messages change: trees, authors, committers and dates stay, and a commit
    before the first one that had the line keeps its name. The branch moves only if
    it is still at ``tip``. Returns ``tip`` when nothing had the line or the setting is
    off, and raises ``OSError`` when git fails.
    """
    if not enabled():
        return tip
    listed = _git_bytes(repository, "log", "-z", "--format=%H%n%B", f"{since}..{tip}")
    marked = {
        commit
        for record in listed.decode("utf-8", errors="surrogateescape").split("\0")
        for commit, _, message in [record.strip("\n").partition("\n")]
        if commit and has_co_author_line(message)
    }
    if not marked:
        return tip
    order = (
        _git_bytes(repository, "rev-list", "--reverse", "--topo-order", f"{since}..{tip}")
        .decode()
        .split()
    )
    renamed: dict[str, str] = {}
    for commit in order:
        raw = _git_bytes(repository, "cat-file", "commit", commit)
        parents = [
            line[7:].decode("ascii")
            for line in raw.partition(b"\n\n")[0].split(b"\n")
            if line.startswith(b"parent ")
        ]
        if commit not in marked and not any(parent in renamed for parent in parents):
            continue
        written = _git_bytes(
            repository,
            "hash-object",
            "-t",
            "commit",
            "-w",
            "--stdin",
            input=_cleaned_commit(raw, renamed),
        )
        renamed[commit] = written.decode().strip()
    new_tip = renamed.get(tip, tip)
    _git_bytes(
        repository,
        "update-ref",
        "-m",
        "Raticode: remove Co-authored-by lines",
        f"refs/heads/{branch}",
        new_tip,
        tip,
    )
    return new_tip


@functools.cache
def config_hooks_supported(git: str = "git") -> bool:
    """Whether this computer's git runs hooks named in config (``hook.<name>.command``)."""
    try:
        with tempfile.TemporaryDirectory(prefix="raticode-hook-probe-") as folder:
            env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
            env.pop(_PARAMETERS, None)
            init = subprocess.run(
                [git, "init", "-q", folder],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
                env=env,
            )
            if init.returncode != 0:
                return False
            listed = subprocess.run(
                [
                    git,
                    "-C",
                    folder,
                    "-c",
                    "hook.raticode-probe.event=commit-msg",
                    "-c",
                    "hook.raticode-probe.command=true",
                    "hook",
                    "list",
                    "commit-msg",
                ],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
                env=env,
            )
    except (OSError, subprocess.SubprocessError):
        return False
    return listed.returncode == 0 and "raticode-probe" in listed.stdout


def status() -> dict[str, bool]:
    """What Settings shows next to the checkbox."""
    return {
        "agentCommitsChecked": config_hooks_supported(),
        "helperReady": trusted_cli() is not None,
    }
