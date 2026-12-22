"""Leave out ``-c`` settings the installed Codex no longer knows, when that is safe.

Codex 0.177 refuses to start when a ``-c`` key names a setting it doesn't know
("unknown configuration field `tools.view_image` for -c/--config"); 0.156 only warned
and ignored it. Raticode's settings were checked against the Codex it was tested with,
so a newer Codex can stop every Codex turn over one setting it renamed.

Before a Codex command runs, ``checked`` asks that Codex once (per binary and setting)
with ``codex -c ... features list``, which reads the same ``-c`` settings and fails the
same way without starting a session. The ask runs in a worker thread, so a turn's event
loop never waits on it. A setting that only turns something on (``key=true``) or tunes
the model's output is then left out with a warning: the turn runs without that extra. A
setting that turns something off stays, because leaving it out could hand the turn a
tool its thread doesn't have (a renamed switch would fall back to Codex's default,
usually on); Codex then refuses the turn with its own message.

An ask that times out or fails for another reason teaches nothing: no setting counts as
known, and that Codex is asked again after ``RETRY_AFTER`` seconds.

MCP server settings aren't asked about: their names come from the account's own
config.toml, and their fields are Codex's stable server schema.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from gofer.core.credential_mask import inner_command
from gofer.utils.process import env_with_executable_on_path

logger = logging.getLogger(__name__)

# Tests turn this off (tests/conftest.py) so a real Codex on PATH is never started;
# tests of the check itself and the fake-CLI wire tests turn it back on.
PROBES_ENABLED = True
UNKNOWN_SETTING = re.compile(r"unknown configuration field `([^`]+)` for -c/--config")
_CONFIG_FLAGS = {"-c", "--config"}
# Settings that tune the model's output rather than limit what the turn may do.
_TUNING = {"model_reasoning_summary", "model_reasoning_effort"}
_PROBE_TIMEOUT = 10.0
RETRY_AFTER = 600.0

Identity = tuple[str, int, int]


@dataclass
class _Known:
    supported: set[str] = field(default_factory=set)
    unknown: set[str] = field(default_factory=set)
    failed_at: float | None = None


_known: dict[Identity, _Known] = {}
_lock = threading.Lock()


def setting_key(value: str) -> str:
    return value.split("=", 1)[0].strip()


def unknown_setting(text: str) -> str | None:
    """The key Codex names in its unknown-setting refusal, if ``text`` holds one."""
    match = UNKNOWN_SETTING.search(text)
    return match.group(1) if match else None


def may_leave_out(value: str) -> bool:
    """True when running without this setting can't give the turn more than it has."""
    key, _, raw = value.partition("=")
    return raw.strip() == "true" or key.strip() in _TUNING


def _settings(command: list[str], start: int) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    index = start
    while index < len(command) - 1:
        if command[index] in _CONFIG_FLAGS:
            found.append((index, command[index + 1]))
            index += 2
        else:
            index += 1
    return found


def _codex_part(command: list[str]) -> int:
    """Where the Codex command starts inside ``command`` (after a bubblewrap mask)."""
    return len(command) - len(inner_command(command))


def _identity(executable: str) -> Identity | None:
    resolved = shutil.which(executable) if os.sep not in executable else executable
    if not resolved:
        return None
    try:
        real = Path(resolved).resolve()
        stat = real.stat()
    except OSError:
        return None
    return str(real), stat.st_mtime_ns, stat.st_size


def _probe(executable: str, values: list[str], env: dict[str, str]) -> tuple[bool, str | None]:
    """(accepted, unknown key): Codex took every value, or the first key it refused.

    (False, None) is an ask that failed without naming a key."""
    args = [executable]
    for value in values:
        args += ["-c", value]
    try:
        result = subprocess.run(
            [*args, "features", "list"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=_PROBE_TIMEOUT,
            env=env,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False, None
    if result.returncode == 0:
        return True, None
    return False, unknown_setting(result.stderr + result.stdout)


def _asked(command: list[str]) -> tuple[Identity | None, str, dict[str, str]]:
    start = _codex_part(command)
    if start >= len(command):
        return None, "", {}
    executable = command[start]
    values = {
        setting_key(value): value
        for _, value in _settings(command, start + 1)
        if not setting_key(value).startswith("mcp_servers")
    }
    return _identity(executable), executable, values


def _learn(command: list[str], codex_home: Path | None) -> None:
    """Ask the command's Codex about settings it hasn't been asked about. Blocking."""
    identity, executable, values = _asked(command)
    if identity is None:
        return
    with _lock:
        known = _known.setdefault(identity, _Known())
        if known.failed_at is not None and time.monotonic() - known.failed_at < RETRY_AFTER:
            return
        remaining = [
            value
            for key, value in values.items()
            if key not in known.supported and key not in known.unknown
        ]
    if not remaining:
        return
    overrides = {"CODEX_HOME": str(codex_home)} if codex_home else {}
    env = {**os.environ, **env_with_executable_on_path(executable, overrides)}
    # The lock is only held to read and write what is known, never across a probe.
    while remaining:
        accepted, key = _probe(executable, remaining, env)
        with _lock:
            known = _known.setdefault(identity, _Known())
            if accepted:
                known.supported.update(setting_key(value) for value in remaining)
                known.failed_at = None
                return
            if key is None or key not in {setting_key(value) for value in remaining}:
                known.failed_at = time.monotonic()
                return
            known.unknown.add(key)
        remaining = [value for value in remaining if setting_key(value) != key]


async def learn(command: list[str], *, codex_home: Path | None = None) -> None:
    """Ask the command's Codex about its new settings in a worker thread."""
    if not PROBES_ENABLED or not command:
        return
    await asyncio.to_thread(_learn, command, codex_home)


def without_unknown_settings(command: list[str]) -> list[str]:
    """``command`` without the settings its Codex is known to refuse that the turn can
    lose. Uses only what ``learn`` found; it never starts a process."""
    start = _codex_part(command)
    if start >= len(command):
        return command
    identity = _identity(command[start])
    if identity is None:
        return command
    with _lock:
        known = _known.get(identity)
        unknown = set(known.unknown) if known else set()
    if not unknown:
        return command
    leave_out: set[int] = set()
    for index, value in _settings(command, start + 1):
        key = setting_key(value)
        if key not in unknown:
            continue
        if may_leave_out(value):
            logger.warning(
                "Codex at %s doesn't know the setting %s; the turn runs without it",
                identity[0],
                key,
            )
            leave_out.update((index, index + 1))
        else:
            logger.warning(
                "Codex at %s doesn't know the setting %s, which keeps something off; "
                "Codex will refuse the turn",
                identity[0],
                key,
            )
    if not leave_out:
        return command
    return [value for index, value in enumerate(command) if index not in leave_out]


async def checked(command: list[str], *, codex_home: Path | None = None) -> list[str]:
    """``command`` after asking its Codex about new settings, less the ones it refuses
    that the turn can do without. ``command`` may be inside a bubblewrap mask."""
    await learn(command, codex_home=codex_home)
    return without_unknown_settings(command)


def forget() -> None:
    """Forget what every Codex said, so the next turn asks again."""
    with _lock:
        _known.clear()
