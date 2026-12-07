"""Where a long thread's summary on Cursor, Copilot or OpenCode starts, and what it can reach.

The summary of a thread's older messages (chat compaction) has the whole transcript in
its prompt and every tool off. Started in the thread's project, though, each of these
CLIs reads the project's own configuration before the model sees anything: Cursor its
``.cursor`` hooks, MCP servers, rules and plugins, and a ``.claude/settings.json``'s
hooks; Copilot the ``.github/hooks``, ``.mcp.json`` and instruction files from its
folder up to the git root; OpenCode the ``opencode.json`` files and ``.opencode``
folders (plugins, tools and agents) from its folder up to the git root. Hooks and
plugins are programs that run as the user, outside any tool permission, so a project
could run code through a summary.

So the summary starts in a new, empty folder inside a turn temp folder of its own
(``temp_cleanup``), never in the project, with the project switches off where a CLI has
one (``SUMMARY_ARGS``, ``SUMMARY_ENV``). Every folder above that one either holds no
project configuration (``PROJECT_CONFIG_NAMES``) or is a shared folder such as
``/var/tmp`` that any account can write, which the summary sees empty and read-only
(``WriteLimit.emptied``), so nothing another account puts there can be loaded.

It runs with an unattended turn's write limit (``credential_mask.WriteLimit``): the disk
is read-only apart from the provider's own state folders and the summary's temp folder,
and the credential folders, the home credential stores and the session sockets are
hidden. Copilot, which can't reach the keychain then, gets its sign-in from Raticode
(``keychain_sign_ins``). When any of that can't be arranged, ``protected_launch`` raises
``SummaryLaunchUnavailable`` and Raticode keeps the older messages' text itself
(``chat._fallback_chat_summary``). Only the test suite runs without the mask
(``credential_mask.ENABLED``); its fake CLIs still start in the empty folder.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path

from gofer.core import credential_mask, keychain_sign_ins
from gofer.ui import temp_cleanup
from gofer.ui.claude_sandbox import MountStubs

# Names any of the three CLIs reads as project configuration in its folder or the
# folders above it, up to the git root: Cursor Agent 2026.11.05 (its ``.cursor``,
# ``.agents``, ``.claude``, ``.codex`` and ``.grok`` folders, instruction files and
# ``.cursorrules``), Copilot 1.0.114 (``.github``, ``.mcp.json``, ``.vscode/mcp.json``,
# instruction files) and OpenCode 1.18.31 (``opencode.json``, ``.opencode``,
# ``AGENTS.md``, ``CLAUDE.md``, ``CONTEXT.md``). ``.git`` makes a folder the root they
# stop at, and with it the folder whose configuration they load.
PROJECT_CONFIG_NAMES = (
    ".git",
    ".github",
    ".cursor",
    ".cursorrules",
    ".agents",
    ".claude",
    ".codex",
    ".grok",
    ".copilot",
    ".opencode",
    ".vscode",
    ".mcp.json",
    "opencode.json",
    "opencode.jsonc",
    "AGENTS.md",
    "CLAUDE.md",
    "CLAUDE.local.md",
    "CONTEXT.md",
    "GEMINI.md",
)
# Arguments each CLI gets on top of its tool-free ones. Cursor's workspace is the empty
# folder, named outright; Copilot loads no instruction files. (Cursor's
# --disable-project-configs, which cli_invocation adds, skips only .cursor/cli.json.)
SUMMARY_ARGS: dict[str, tuple[str, ...]] = {
    "cursor": ("--workspace",),
    "copilot": ("--no-custom-instructions",),
    "opencode": (),
}
# Variables each CLI gets: OpenCode then reads no project opencode.json, no .opencode
# folders and no project instruction files, nor Claude Code's or other agents' skills
# and CLAUDE.md files.
SUMMARY_ENV: dict[str, dict[str, str]] = {
    "cursor": {},
    "copilot": {},
    "opencode": {
        "OPENCODE_DISABLE_PROJECT_CONFIG": "1",
        "OPENCODE_DISABLE_CLAUDE_CODE": "1",
        "OPENCODE_DISABLE_EXTERNAL_SKILLS": "1",
    },
}


class SummaryLaunchUnavailable(Exception):
    """A summary can't start with its protections; Raticode summarizes locally instead."""


@dataclass(frozen=True, slots=True)
class SummaryLaunch:
    """A summary's empty start folder, its CLI's per-run config folder, its added
    variables and its write limit (None only when the test suite turns the mask off)."""

    folder: Path
    config_dir: Path
    env: dict[str, str]
    write_limit: credential_mask.WriteLimit | None

    def arguments(self, provider: str) -> list[str]:
        """The arguments ``provider`` gets on top of its tool-free ones."""
        args = list(SUMMARY_ARGS[provider])
        if provider == "cursor":
            args.append(str(self.folder))
        return args


def _shared(path: Path) -> bool:
    """Whether another account can write in ``path`` (group or world writable)."""
    try:
        mode = path.stat().st_mode
    except OSError:
        return False
    return bool(mode & (stat.S_IWGRP | stat.S_IWOTH))


def _account_home(path: Path) -> bool:
    """Whether ``path`` is the home folder of the account that owns it."""
    try:
        import pwd

        return Path(os.path.realpath(pwd.getpwuid(path.stat().st_uid).pw_dir)) == path
    except (ImportError, KeyError, OSError):
        return False


def project_config_above(folder: Path, home: Path | None = None) -> list[Path]:
    """Project configuration in the folders above ``folder`` that a summary would see.

    Shared folders are left out (they are emptied for the summary), and so are home
    folders: ``home`` (default ``HOME``) and the home folder of the account owning a
    folder, whose dot folders are that account's own settings for each CLI, not a
    project's. A temp folder set inside the data folder sits below the home folder.
    """
    home = Path(os.path.realpath(home or Path.home()))
    found: list[Path] = []
    for parent in Path(os.path.realpath(folder)).parents:
        if parent == home or _shared(parent) or _account_home(parent):
            continue
        found += [parent / name for name in PROJECT_CONFIG_NAMES if os.path.lexists(parent / name)]
    return found


def shared_folders_above(folder: Path) -> list[Path]:
    """The folders above ``folder`` that another account can write, such as /var/tmp."""
    return [
        parent
        for parent in Path(os.path.realpath(folder)).parents
        if len(parent.parts) > 1 and _shared(parent)
    ]


@contextmanager
def protected_launch(
    provider: str, *, data_dir: Path, env: Mapping[str, str] | None = None
) -> Iterator[SummaryLaunch]:
    """A summary's start folder and limits, removed when the summary ends.

    Raises ``SummaryLaunchUnavailable`` before anything starts when the summary can't
    keep the protections above: no bubblewrap, a program file of the provider's that is
    a symbolic link, no Copilot sign-in Raticode can hand over, no private temp folder,
    or project configuration in a folder above the start folder.
    """
    env = os.environ if env is None else env
    sign_in: dict[str, str] = {}
    if credential_mask.ENABLED:
        reason = credential_mask.write_limit_unavailable_reason(
            provider=provider, data_dir=data_dir, env=env
        )
        if reason:
            raise SummaryLaunchUnavailable(reason)
        if provider == "copilot":
            try:
                sign_in = keychain_sign_ins.copilot_environment(env)
            except keychain_sign_ins.SignInMissing as exc:
                raise SummaryLaunchUnavailable(str(exc)) from None
    token = temp_cleanup.turn_started()
    stubs: list[MountStubs] = []
    try:
        temp_env = temp_cleanup.turn_temp_environment(token)
        if "TMPDIR" not in temp_env:
            raise SummaryLaunchUnavailable("Raticode couldn't make a private temp folder")
        temp = Path(temp_env["TMPDIR"])
        folder, config_dir, runtime = temp / "start", temp / "provider", temp / "runtime"
        for path in (folder, runtime):
            path.mkdir(mode=0o700)
        found = project_config_above(folder)
        if found:
            raise SummaryLaunchUnavailable(
                "a folder above the summary's start folder holds project configuration: "
                + ", ".join(str(path) for path in found)
            )
        limit = None
        if credential_mask.ENABLED:
            try:
                limit = credential_mask.write_limit(
                    provider,
                    writable=[temp],
                    stub_source=data_dir / credential_mask.STUB_SOURCE_FOLDER,
                    data_dir=data_dir,
                    env=env,
                )
            except credential_mask.WriteLimitUnavailable as exc:
                raise SummaryLaunchUnavailable(str(exc)) from None
            limit = replace(limit, emptied=tuple(shared_folders_above(folder)))
            stubs = credential_mask.track_placeholders(limit.stub_folders())
        yield SummaryLaunch(
            folder=folder,
            config_dir=config_dir,
            # The session's runtime folder is hidden from a write-limited command.
            env={**temp_env, "XDG_RUNTIME_DIR": str(runtime), **sign_in, **SUMMARY_ENV[provider]},
            write_limit=limit,
        )
    finally:
        credential_mask.release_placeholders(stubs)
        temp_cleanup.turn_finished(token)
