"""Share expensive agent commands (tests, builds, browser runs) between threads.

Each provider turn gets small wrapper scripts at the front of PATH. A wrapper
hands ordinary commands straight to the real program and sends recognised
tests, builds and browser runs through ``Raticode slot run``, which waits for one of
a few lock files per class. ``flock`` releases a lock when its holder exits, so
a crashed agent never leaves a slot taken. This is cooperative throttling, not
a security boundary: an agent can still start a program another way.

The module uses only the standard library because every gated command and every
Claude Code shell call (through the hook) starts a fresh process that imports it.
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import logging
import os
import re
import shlex
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from gofer.utils.atomic_output import replace_file
from gofer.utils.logging import RepeatingFailure

_logger = logging.getLogger(__name__)

if sys.platform != "win32":
    import fcntl

CLASSES = ("browser", "test", "build")
# Commands that hold several classes at once take the heaviest one.
CLASS_RANK = {"build": 1, "test": 2, "browser": 3}
CLASS_LABELS = {"test": "test run", "build": "build", "browser": "browser test run"}
MAX_SLOTS = 16
MAX_WORKERS = 16

ROOT_ENV = "RATICODE_COMMAND_SLOTS"
BIN_ENV = "RATICODE_COMMAND_SLOTS_BIN"
HELD_ENV = "RATICODE_COMMAND_SLOT_HELD"
LABEL_ENV = "RATICODE_COMMAND_SLOT_LABEL"
ACTIVITY_ENV = "RATICODE_COMMAND_ACTIVITY"
# Set for commands inside Claude Code's sandbox, which can't reach systemd.
SANDBOX_ENV = "RATICODE_COMMAND_SANDBOX"
# Set when the provider process runs inside Raticode's systemd slice.
SLICE_ENV = "RATICODE_AGENT_SLICE"
SLICE = "raticode.slice"
PATH_ENV = "PATH"

WAIT_LIMIT_SECONDS = 30 * 60
WAIT_NOTICE_SECONDS = 60
HEARTBEAT_SECONDS = 30
POLL_SECONDS = 0.5
# Hold back new slots while tasks stall on memory for this share of the last
# ten seconds, or while less than this much memory is free.
MEMORY_PRESSURE_LIMIT = 20.0
MEMORY_AVAILABLE_FLOOR = 1024**3
# A new Rem worker needs about half a gigabyte for its provider and MCP servers.
WORKER_MEMORY_FLOOR = 3 * 1024**3 // 2
# Claude Code's Bash tool stops commands after two minutes unless told otherwise.
# Queued commands get its ten-minute maximum.
CLAUDE_GATED_TIMEOUT_MS = 600_000
SLICE_CPU_WEIGHT = 50
SLICE_IO_WEIGHT = 50
# Swap here is often compressed RAM (zram), so swap also takes memory from the
# desktop. Above MemoryHigh the slice slows down; at MemoryMax or its swap limit
# the kernel stops its biggest process instead of starving the user's apps.
SLICE_MEMORY_HIGH = "75%"
SLICE_MEMORY_MAX = "85%"
SLICE_SWAP_MAX = "40%"
# Each queued test, build or browser run gets a scope of its own, or, where systemd
# can't be asked for one (inside a sandbox), is measured by its process tree. Raticode
# stops it when its memory plus swap passes this share of RAM, so a runaway command
# fails alone with a clear message while the agent that started it keeps going.
# Raticode stops it itself rather than leaving it to the kernel: a kernel kill
# makes the desktop show a "system is low on memory" warning that isn't true.
COMMAND_MEMORY_SHARE = 0.35
# The kernel's own limit is a backstop for when the watch can't run in time.
COMMAND_BACKSTOP_SHARE = 0.45
COMMAND_WATCH_SECONDS = 0.5
COMMAND_STOP_GRACE_SECONDS = 5.0
# Hold back new commands and workers while swap is this full.
SWAP_USED_LIMIT = 0.8
# Below these, leftovers of finished turns (build daemons, emulators, browsers
# an agent left running) are stopped, biggest first.
CRITICAL_AVAILABLE_SHARE = 0.1
CRITICAL_SWAP_USED = 0.9
RECLAIM_INTERVAL_SECONDS = 15.0


@dataclass(frozen=True)
class ToolRule:
    """How one program's arguments map to a slot class.

    The rule sees the first two positional arguments joined by one space
    (``"run build:web"``). ``patterns`` use ``*`` as the only wildcard, and
    the first match wins. ``value_options`` take the next argument as their
    value, so it is not read as a positional.
    """

    patterns: tuple[tuple[str, str | None], ...] = ()
    default: str | None = None
    value_options: tuple[str, ...] = ()
    flags: tuple[tuple[str, str], ...] = ()
    # Whether a lone ``-v`` prints the version. For pytest or mypy it means verbose.
    short_version: bool = False


def _words(*names: str) -> tuple[str, ...]:
    return tuple(f"{name} *" for name in names)


_PACKAGE_MANAGER = (
    *(
        (pattern, "browser")
        for pattern in (
            "run test:browser*",
            "run-script test:browser*",
            "run test:e2e*",
            "run e2e*",
            "run playwright*",
            "run cypress*",
            "exec playwright*",
            "test:browser*",
            "test:e2e*",
            "e2e*",
            "playwright test*",
        )
    ),
    *(
        (pattern, "test")
        for pattern in (
            *_words("test", "t", "tst", "vitest", "jest", "mocha"),
            "test:*",
            "run test*",
            "run-script test*",
            "run vitest*",
            "run jest*",
            "exec vitest*",
            "exec jest*",
        )
    ),
    *(
        (pattern, "build")
        for pattern in (
            *_words("build", "tsc", "typecheck"),
            "build:*",
            "run build*",
            "run-script build*",
            "run typecheck*",
            "run compile*",
            "run tsc*",
            "exec tsc*",
        )
    ),
)
_PACKAGE_RUNNER = (
    *((pattern, "browser") for pattern in ("playwright test*", "cypress run*")),
    *((pattern, "test") for pattern in _words("vitest", "jest", "mocha")),
    *((pattern, "build") for pattern in (*_words("tsc", "webpack"), "vite build*", "next build*")),
)
_PYTHON_MODULES = (
    *((pattern, "test") for pattern in _words("pytest", "tox", "nox")),
    *((pattern, "build") for pattern in _words("mypy", "pyright")),
)
_TEST_OR_BUILD = (("test *", "test"), ("build *", "build"))

TOOLS: dict[str, ToolRule] = {
    "npm": ToolRule(
        _PACKAGE_MANAGER, value_options=("--prefix", "-C", "--workspace", "-w"), short_version=True
    ),
    "pnpm": ToolRule(
        _PACKAGE_MANAGER, value_options=("--dir", "-C", "--filter", "-F"), short_version=True
    ),
    "yarn": ToolRule(_PACKAGE_MANAGER, value_options=("--cwd",), short_version=True),
    "bun": ToolRule(_PACKAGE_MANAGER, value_options=("--cwd",), short_version=True),
    "npx": ToolRule(_PACKAGE_RUNNER, value_options=("-p", "--package"), short_version=True),
    "pnpx": ToolRule(_PACKAGE_RUNNER, short_version=True),
    "bunx": ToolRule(_PACKAGE_RUNNER, short_version=True),
    "vitest": ToolRule(default="test", short_version=True),
    "jest": ToolRule(default="test", short_version=True),
    "mocha": ToolRule(default="test"),
    "playwright": ToolRule((("test *", "browser"),)),
    "cypress": ToolRule((("run *", "browser"),)),
    "tsc": ToolRule(default="build", short_version=True),
    "vite": ToolRule((("build *", "build"),), short_version=True),
    "next": ToolRule((("build *", "build"),), short_version=True),
    "webpack": ToolRule(default="build", short_version=True),
    "pytest": ToolRule(default="test"),
    "py.test": ToolRule(default="test"),
    "tox": ToolRule(default="test"),
    "nox": ToolRule(default="test"),
    "mypy": ToolRule(default="build"),
    "pyright": ToolRule(default="build"),
    "python": ToolRule(_PYTHON_MODULES, value_options=("-c", "-W", "-X")),
    "python3": ToolRule(_PYTHON_MODULES, value_options=("-c", "-W", "-X")),
    "cargo": ToolRule(
        (
            *((pattern, "test") for pattern in _words("test", "t", "nextest", "bench")),
            *(
                (pattern, "build")
                for pattern in _words("build", "b", "check", "c", "clippy", "doc", "install")
            ),
        ),
        value_options=("--manifest-path", "-p", "--package", "--target-dir", "--config", "-Z"),
    ),
    "go": ToolRule(
        (("test *", "test"), *((pattern, "build") for pattern in _words("build", "install", "vet")))
    ),
    "make": ToolRule(
        (
            *((pattern, None) for pattern in _words("clean", "help", "fmt", "format")),
            *((pattern, "test") for pattern in _words("test", "tests", "check")),
        ),
        default="build",
        value_options=("-C", "-f", "--directory", "--file"),
        short_version=True,
    ),
    "ninja": ToolRule(default="build", value_options=("-C", "-f", "-j", "-l", "-k", "-d", "-w")),
    "cmake": ToolRule(flags=(("--build", "build"),)),
    "gradle": ToolRule(
        (
            *((pattern, "test") for pattern in _words("test", "check")),
            *((pattern, "build") for pattern in (*_words("build"), "assemble*", "compile*")),
        ),
        value_options=("-p", "--project-dir"),
    ),
    "mvn": ToolRule(
        (
            *((pattern, "test") for pattern in _words("test", "verify")),
            *((pattern, "build") for pattern in _words("package", "install", "compile")),
        ),
        value_options=("-f", "-pl", "-P"),
    ),
    "dotnet": ToolRule((*_TEST_OR_BUILD, ("publish *", "build"))),
    "bazel": ToolRule(_TEST_OR_BUILD),
    "bazelisk": ToolRule(_TEST_OR_BUILD),
    "swift": ToolRule(_TEST_OR_BUILD),
}
# Project-local launchers are always called by path, so only the Claude Code hook
# can see them. PATH wrappers are not installed for these names.
ALIASES = {"gradlew": "gradle", "mvnw": "mvn"}
TRIVIAL_ONLY_ARGUMENTS = {"-V", "-h"}
TRIVIAL_ARGUMENTS = {"--version", "--help"}


def _match(pattern: str, value: str) -> bool:
    expression = ".*".join(re.escape(part) for part in pattern.split("*"))
    return re.fullmatch(expression, value, re.DOTALL) is not None


def classify(tool: str, args: list[str]) -> str | None:
    """Return the slot class for running ``tool args``, or None to run it directly.

    The generated wrapper scripts implement the same steps in POSIX shell.
    """
    rule = TOOLS.get(ALIASES.get(tool, tool))
    if rule is None:
        return None
    if len(args) == 1 and (
        args[0] in TRIVIAL_ONLY_ARGUMENTS or (rule.short_version and args[0] == "-v")
    ):
        return None
    positionals: list[str] = []
    flag_class: str | None = None
    skip = False
    for arg in args:
        if arg in TRIVIAL_ARGUMENTS:
            return None
        if skip:
            skip = False
            continue
        for flag, flag_kind in rule.flags:
            if arg == flag and flag_class is None:
                flag_class = flag_kind
        if len(positionals) >= 2:
            continue
        if arg in rule.value_options:
            skip = True
            continue
        if arg.startswith("-"):
            continue
        positionals.append(arg)
    if flag_class is not None:
        return flag_class
    words = (positionals + ["", ""])[:2]
    subject = f"{words[0]} {words[1]}"
    for pattern, kind in rule.patterns:
        if _match(pattern, subject):
            return kind
    return rule.default


# Settings ------------------------------------------------------------------


def cpu_count() -> int:
    try:
        return max(1, len(os.sched_getaffinity(0)))
    except (AttributeError, OSError):
        return max(1, os.cpu_count() or 1)


def memory_total_bytes() -> int | None:
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (AttributeError, OSError, ValueError):
        return None


# Below this share busy a computer is under no pressure; at 100% it is under full
# pressure. Used for Windows CPU busy time and memory load, which have no stall reading.
BUSY_FREE_PERCENT = 80.0
# macOS memory pressure level (kern.memorystatus_vm_pressure_level) as pressure.
MAC_PRESSURE_LEVELS = {1: 0.0, 2: 50.0, 4: 90.0}
_COMMAND_SECONDS = 2.0
# How long a system command's reading is reused (``_command_output``).
_COMMAND_CACHE_SECONDS = 1.5
_command_cache: dict[tuple[str, ...], tuple[float, str | None]] = {}
_command_cache_lock = threading.Lock()


def busy_pressure(busy_percent: float) -> float:
    """Pressure from a busy share: (busy % - 80) x 5, from 0 to 100.

    80% busy or less is 0, 90% is 50 and 100% is 100.
    """
    return max(0.0, min(100.0, (float(busy_percent) - BUSY_FREE_PERCENT) * 5))


def _command_output(argv: list[str]) -> str | None:
    """A short system command's output, or None when it fails.

    A reading younger than ``_COMMAND_CACHE_SECONDS`` is reused: the phone bridge and
    every start read macOS memory several times a second, and each read would
    otherwise start sysctl or vm_stat again.
    """
    key = tuple(argv)
    now = time.monotonic()
    with _command_cache_lock:
        cached = _command_cache.get(key)
        if cached is not None and now - cached[0] < _COMMAND_CACHE_SECONDS:
            return cached[1]
    try:
        done = subprocess.run(
            argv, capture_output=True, text=True, timeout=_COMMAND_SECONDS, check=False
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        output = None
    else:
        output = done.stdout if done.returncode == 0 else None
    with _command_cache_lock:
        _command_cache[key] = (time.monotonic(), output)
    return output


def _mac_pressure_level() -> str | None:
    return _command_output(["/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level"])


def _mac_vm_stat() -> str | None:
    return _command_output(["/usr/bin/vm_stat"])


def _windows_memory_status() -> tuple[int, int] | None:
    """Windows memory load (0-100% in use) and available bytes, from GlobalMemoryStatusEx."""
    status = _windows_global_memory()
    return (status[0], status[1]) if status is not None else None


def _windows_commit_share() -> float | None:
    """How much of Windows' commit limit (memory plus page file) is promised, from 0 to 1.

    Windows has no swap partition to fill; near its commit limit it can't hand out
    memory at all. So this stands in for how full swap is.
    """
    status = _windows_global_memory()
    if status is None or status[2] <= 0:
        return None
    return max(0.0, min(1.0, 1 - status[3] / status[2]))


def _windows_global_memory() -> tuple[int, int, int, int] | None:
    """Memory load, available bytes, commit limit and commit still available, in bytes."""
    try:
        import ctypes
        from ctypes import wintypes

        class MemoryStatusEx(ctypes.Structure):
            _fields_ = [
                ("dwLength", wintypes.DWORD),
                ("dwMemoryLoad", wintypes.DWORD),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        status = MemoryStatusEx()
        status.dwLength = ctypes.sizeof(MemoryStatusEx)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):  # type: ignore[attr-defined]
            return None
        return (
            int(status.dwMemoryLoad),
            int(status.ullAvailPhys),
            int(status.ullTotalPageFile),
            int(status.ullAvailPageFile),
        )
    except Exception:  # noqa: BLE001 - any failure means no reading
        return None


def _mac_available_bytes() -> int | None:
    """Free plus inactive pages times the page size, from vm_stat."""
    text = _mac_vm_stat()
    if not text:
        return None
    page = re.search(r"page size of (\d+) bytes", text)
    pages: dict[str, int] = {}
    for line in text.splitlines():
        key, _, value = line.partition(":")
        if key.strip() in {"Pages free", "Pages inactive"}:
            try:
                pages[key.strip()] = int(value.strip().rstrip("."))
            except ValueError:
                return None
    if page is None or len(pages) != 2:
        return None
    return (pages["Pages free"] + pages["Pages inactive"]) * int(page.group(1))


def _mac_memory_pressure() -> float | None:
    text = _mac_pressure_level()
    try:
        return MAC_PRESSURE_LEVELS.get(int((text or "").strip()))
    except ValueError:
        return None


def memory_available_bytes() -> int | None:
    """Memory the system can hand out without swapping, when it reports one.

    Linux: MemAvailable from /proc/meminfo. macOS: free plus inactive pages from
    vm_stat. Windows: available physical memory from GlobalMemoryStatusEx.
    """
    if sys.platform == "darwin":
        return _mac_available_bytes()
    if sys.platform == "win32":
        status = _windows_memory_status()
        return status[1] if status is not None else None
    try:
        with open("/proc/meminfo", encoding="ascii") as meminfo:
            for line in meminfo:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


def swap_used_share() -> float | None:
    """How full swap is, from 0 to 1, or None without swap."""
    values: dict[str, int] = {}
    try:
        with open("/proc/meminfo", encoding="ascii") as meminfo:
            for line in meminfo:
                key, _, rest = line.partition(":")
                if key in {"SwapTotal", "SwapFree"}:
                    values[key] = int(rest.split()[0])
    except (OSError, ValueError, IndexError):
        return None
    total = values.get("SwapTotal", 0)
    if total <= 0 or "SwapFree" not in values:
        return None
    return max(0.0, min(1.0, 1 - values["SwapFree"] / total))


def memory_pressure() -> float | None:
    """Memory pressure from 0 to 100, or None without a reading.

    Linux: the share of the last ten seconds some task stalled waiting for memory
    (PSI). macOS: the kernel's pressure level, normal 0, warning 50 and critical 90.
    Windows: the memory load (share of memory in use) through ``busy_pressure``.
    """
    if sys.platform == "darwin":
        return _mac_memory_pressure()
    if sys.platform == "win32":
        status = _windows_memory_status()
        return busy_pressure(status[0]) if status is not None else None
    try:
        with open("/proc/pressure/memory", encoding="ascii") as pressure:
            for line in pressure:
                if line.startswith("some "):
                    fields = dict(item.split("=", 1) for item in line.split()[1:])
                    return float(fields["avg10"])
    except (OSError, ValueError, KeyError):
        pass
    return None


def default_limits(cpus: int | None = None, memory: int | None = None) -> dict[str, int]:
    """Automatic limits for this computer.

    Workers mostly wait on the model, so memory sets their limit: about 0.5 GB
    idle each, kept to a quarter of RAM. Tests and builds use several cores
    each, so their slots follow the core count.
    """
    cpus = cpus or cpu_count()
    memory = memory if memory is not None else memory_total_bytes()
    memory_gb = (memory or 8 * 1024**3) // 1024**3
    return {
        "maxWorkers": max(1, min(8, cpus // 2, memory_gb // 4)),
        "test": max(1, min(4, cpus // 8)),
        "build": max(1, min(8, cpus // 4)),
        "browser": 1,
    }


@dataclass(frozen=True)
class SlotSettings:
    enabled: bool = True
    max_workers: int = 0
    test: int = 0
    build: int = 0
    browser: int = 0

    def resolved(self) -> dict[str, int]:
        """Limits with automatic (0) values replaced by this computer's defaults."""
        defaults = default_limits()
        return {
            "maxWorkers": self.max_workers or defaults["maxWorkers"],
            "test": self.test or defaults["test"],
            "build": self.build or defaults["build"],
            "browser": self.browser or defaults["browser"],
        }

    def capacity(self, kind: str) -> int:
        return self.resolved()[kind]

    def as_json(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "maxWorkers": self.max_workers,
            "test": self.test,
            "build": self.build,
            "browser": self.browser,
        }


def validate_settings(value: Any) -> SlotSettings:
    """Check settings sent by the desktop. Zero means automatic."""
    if value is None:
        return SlotSettings()
    if not isinstance(value, dict) or set(value) - {
        "enabled",
        "maxWorkers",
        "test",
        "build",
        "browser",
    }:
        raise ValueError("Unknown command slot settings")
    enabled = value.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ValueError("Invalid command slot setting")
    numbers: dict[str, int] = {}
    for key, limit in (
        ("maxWorkers", MAX_WORKERS),
        ("test", MAX_SLOTS),
        ("build", MAX_SLOTS),
        ("browser", MAX_SLOTS),
    ):
        number = value.get(key, 0)
        if isinstance(number, bool) or not isinstance(number, int) or not 0 <= number <= limit:
            raise ValueError(f"{key} must be a whole number from 0 to {limit}")
        numbers[key] = number
    return SlotSettings(
        enabled=enabled,
        max_workers=numbers["maxWorkers"],
        test=numbers["test"],
        build=numbers["build"],
        browser=numbers["browser"],
    )


def slots_root(data_dir: Path) -> Path:
    return data_dir / "command-slots"


_unreadable_settings: set[tuple[str, int]] = set()


def read_settings(root: Path) -> SlotSettings:
    path = root / "config.json"
    try:
        return validate_settings(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return SlotSettings()
    except (OSError, ValueError) as exc:
        # Read on every scheduling tick: warn once per version of the file.
        try:
            key = (str(path), path.stat().st_mtime_ns)
        except OSError:
            key = (str(path), 0)
        if key not in _unreadable_settings:
            _unreadable_settings.add(key)
            _logger.warning(
                "Ignoring unreadable resource limits in %s (%s); using the defaults",
                path,
                type(exc).__name__,
            )
        return SlotSettings()


def write_settings(root: Path, settings: SlotSettings) -> None:
    root.mkdir(parents=True, exist_ok=True)
    _write_if_changed(root / "config.json", json.dumps(settings.as_json(), sort_keys=True) + "\n")


def _write_if_changed(path: Path, content: str, mode: int = 0o600) -> None:
    try:
        if path.read_text(encoding="utf-8") == content:
            return
    except OSError:
        pass
    replace_file(path, content.encode("utf-8"), mode=mode)


# Wrapper scripts -------------------------------------------------------------


def _shell_quote(value: str) -> str:
    return "'" + value.replace("'", "'\"'\"'") + "'"


def _shell_pattern(pattern: str) -> str:
    return "*".join(_shell_quote(part) if part else "" for part in pattern.split("*"))


def _shell_alternatives(values: tuple[str, ...]) -> str:
    return "|".join(_shell_quote(value) for value in values)


def wrapper_script(tool: str, bin_dir: Path, cli: Path) -> str:
    rule = TOOLS[tool]
    trivial = TRIVIAL_ONLY_ARGUMENTS | ({"-v"} if rule.short_version else set())
    lines = [
        "#!/bin/sh",
        f"# Raticode command slot wrapper for {tool}. Raticode rewrites this file.",
        f"self={_shell_quote(str(bin_dir))}",
        "real=",
        "set -f",
        "old_ifs=$IFS",
        "IFS=:",
        "for dir in $PATH; do",
        '  if [ -z "$dir" ] || [ "$dir" = "$self" ]; then continue; fi',
        f'  if [ -f "$dir/{tool}" ] && [ -x "$dir/{tool}" ]; then real="$dir/{tool}"; break; fi',
        "done",
        "IFS=$old_ifs",
        "set +f",
        'if [ -z "$real" ]; then',
        f'  echo "{tool}: command not found" >&2',
        "  exit 127",
        "fi",
        f'if [ -n "${{{HELD_ENV}:-}}" ]; then exec "$real" "$@"; fi',
        'if [ "$#" -eq 1 ]; then',
        f'  case "$1" in {_shell_alternatives(tuple(sorted(trivial)))}) exec "$real" "$@";; esac',
        "fi",
        "sub1= sub2= count=0 skip= class=",
        'for arg in "$@"; do',
        f'  case "$arg" in {_shell_alternatives(tuple(sorted(TRIVIAL_ARGUMENTS)))})'
        ' exec "$real" "$@";; esac',
        '  if [ -n "$skip" ]; then skip=; continue; fi',
    ]
    for flag, flag_kind in rule.flags:
        lines.append(
            f'  if [ "$arg" = {_shell_quote(flag)} ] && [ -z "$class" ]; then class={flag_kind}; fi'
        )
    lines += ['  if [ "$count" -ge 2 ]; then continue; fi', '  case "$arg" in']
    if rule.value_options:
        lines.append(f"    {_shell_alternatives(rule.value_options)}) skip=1; continue;;")
    lines += [
        "    -*) continue;;",
        "  esac",
        "  count=$((count + 1))",
        '  if [ "$count" -eq 1 ]; then sub1=$arg; else sub2=$arg; fi',
        "done",
        'if [ -z "$class" ]; then',
        '  case "$sub1 $sub2" in',
    ]
    for pattern, kind in rule.patterns:
        action = 'exec "$real" "$@"' if kind is None else f"class={kind}"
        lines.append(f"    {_shell_pattern(pattern)}) {action};;")
    if rule.default:
        lines.append(f"    *) class={rule.default};;")
    lines += [
        "  esac",
        "fi",
        'if [ -z "$class" ]; then exec "$real" "$@"; fi',
        f'exec {_shell_quote(str(cli))} slot run --class "$class" -- "$real" "$@"',
        "",
    ]
    return "\n".join(lines)


# Words that may start a gated command. The hook only starts Python for these.
HOOK_WORDS = (
    *sorted(
        {*TOOLS, *ALIASES}
        - {"npm", "pnpm", "yarn", "bun", "npx", "pnpx", "bunx", "go", "python", "python3"}
        - {"next", "vite"}
    ),
    " test",
    "build",
    "e2e",
    "go ",
)


def hook_command(cli: Path) -> str:
    """The Claude Code PreToolUse hook as one shell command, given in --settings.

    It is never a file in the data folder: Claude Code runs hooks outside its sandbox,
    and Codex turns can write the data folder, so a hook file there could be rewritten
    by one turn and run unsandboxed by the next. Only ``cli``, Raticode's trusted copy
    outside the data folder, runs, and only for commands that may need a slot.
    """
    words = "|".join(f"*{_shell_quote(word)}*" for word in HOOK_WORDS)
    return "\n".join(
        [
            "input=$(cat)",
            f'case "$input" in {words})',
            f"  printf '%s' \"$input\" | exec {_shell_quote(str(cli))} slot hook claude;;",
            "esac",
            "exit 0",
        ]
    )


def install(root: Path, cli: Path, search_path: str | None = None) -> Path:
    """Write wrappers, the hook and lock files. Returns the wrapper directory.

    Only programs found on ``search_path`` get a wrapper, so ``command -v`` keeps
    telling agents the truth about what is installed. Lock files exist up front
    so turns in read-only sandboxes can still open them; ``flock`` works on a
    read-only descriptor.
    """
    root = root.resolve()
    bin_dir = root / "bin"
    for folder in (bin_dir, root / "slots", root / "queue", root / "activity"):
        folder.mkdir(parents=True, exist_ok=True)
    folders = [
        folder
        for folder in (
            search_path if search_path is not None else os.environ.get("PATH", "")
        ).split(os.pathsep)
        if folder and Path(folder) != bin_dir
    ]
    for tool in TOOLS:
        target = bin_dir / tool
        if any(os.access(Path(folder) / tool, os.X_OK) for folder in folders):
            _write_if_changed(target, wrapper_script(tool, bin_dir, cli), 0o700)
        else:
            with contextlib.suppress(OSError):
                target.unlink()
    # Older versions kept the hook as a file here, where an agent could rewrite it.
    with contextlib.suppress(OSError):
        (root / "hooks" / "claude-pre-tool-use").unlink()
    for kind in CLASSES:
        for index in range(MAX_SLOTS):
            path = _slot_path(root, kind, index)
            if not path.exists():
                with contextlib.suppress(OSError):
                    path.touch(mode=0o600)
    return bin_dir


def activity_path(root: Path, thread_id: str) -> Path:
    digest = hashlib.sha256(thread_id.encode("utf-8")).hexdigest()[:32]
    return root / "activity" / digest


def last_activity(root: Path, thread_id: str) -> float | None:
    """Wall-clock time a gated command in this thread last reported progress."""
    try:
        return activity_path(root, thread_id).stat().st_mtime
    except OSError:
        return None


def claude_hook_settings(cli: Path) -> dict[str, Any]:
    """Claude Code settings that route shell calls through the hook."""
    return {
        "hooks": {
            "PreToolUse": [
                {
                    "matcher": "Bash",
                    "hooks": [{"type": "command", "command": hook_command(cli), "timeout": 30}],
                }
            ]
        }
    }


def claude_settings(cli: Path) -> str:
    """Claude Code ``--settings`` JSON that routes shell calls through the hook."""
    return json.dumps(claude_hook_settings(cli), separators=(",", ":"))


_systemd_lock = threading.Lock()
_systemd_ready: bool | None = None


def systemd_slice_ready() -> bool:
    """Create Raticode's lower-priority systemd slice once per backend process.

    Agents then compete with the user's own apps at half their CPU and disk
    weight. The whole slice slows down near 75% of memory, may use at most 40%
    of swap, and at 85% of memory the kernel stops its biggest process, so
    parallel work can't starve the desktop.
    """
    global _systemd_ready
    if sys.platform != "linux":
        return False
    with _systemd_lock:
        if _systemd_ready is None:
            try:
                completed = subprocess.run(
                    [
                        *scope_prefix(),
                        "systemctl",
                        "--user",
                        "set-property",
                        "--runtime",
                        SLICE,
                        f"CPUWeight={SLICE_CPU_WEIGHT}",
                        f"IOWeight={SLICE_IO_WEIGHT}",
                        f"MemoryHigh={SLICE_MEMORY_HIGH}",
                        f"MemoryMax={SLICE_MEMORY_MAX}",
                        f"MemorySwapMax={SLICE_SWAP_MAX}",
                    ],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=10,
                    check=False,
                )
                _systemd_ready = completed.returncode == 0
            except (OSError, subprocess.SubprocessError):
                _systemd_ready = False
        return _systemd_ready


def scope_prefix() -> list[str]:
    return ["systemd-run", "--user", "--scope", "--quiet", "--collect", f"--slice={SLICE}", "--"]


def turn_environment(
    data_dir: Path,
    cli: Path | None,
    *,
    thread_id: str,
    label: str,
) -> dict[str, str]:
    """Environment for one provider turn, or nothing when queuing is off."""
    if os.name == "nt" or cli is None:
        return {}
    root = slots_root(data_dir)
    if not read_settings(root).enabled:
        return {}
    search_path = os.environ.get(PATH_ENV, "")
    try:
        bin_dir = install(root, cli, search_path)
    except OSError:
        return {}
    env = {
        ROOT_ENV: str(root),
        BIN_ENV: str(bin_dir),
        PATH_ENV: path_with_wrappers_first({BIN_ENV: str(bin_dir)}, search_path),
        LABEL_ENV: " ".join(label.split())[:120] or "Rem thread",
        ACTIVITY_ENV: str(activity_path(root, thread_id or label)),
    }
    if systemd_slice_ready():
        env[SLICE_ENV] = SLICE
    return env


def slice_environment() -> dict[str, str]:
    """What puts a process Raticode starts outside a Rem turn into its slice.

    Workflow agent and command steps, Rem's one-shot provider calls, chat compaction,
    project checks and the read-web-page browser start this way. Without it they ran in
    the backend's own cgroup, such as the terminal tab the app started from, where no
    memory or swap limit applies and leftovers are never reclaimed, as sandboxed Claude
    Code turns did before 31af88d9. ``scoped_command`` reads the setting. Empty without
    the slice, and inside a sandbox, where systemd can't be reached.
    """
    if os.environ.get(SANDBOX_ENV) or not systemd_slice_ready():
        return {}
    return {SLICE_ENV: SLICE}


# What ``systemd-run --user`` needs to find the user bus. Without both it fails with
# "$DBUS_SESSION_BUS_ADDRESS and $XDG_RUNTIME_DIR not defined" before starting anything.
BUS_ENV = ("DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR")


def scoped_launch(
    command: list[str], env: dict[str, str], *, env_program: str = "/usr/bin/env"
) -> tuple[list[str], dict[str, str]]:
    """``command`` in Raticode's slice for a child that runs with only ``env``.

    Returns the argv and the environment to start it with. For a child kept to a short
    list of variables, such as a workflow MCP-tool server: ``systemd-run`` gets the
    backend's bus variables as well, and ``env -u`` drops them again before the command
    starts, so it sees ``env`` and nothing more. Only names go on the command line, never
    values. Without the slice, or with no bus variable to give, nothing changes.
    """
    added = {
        name: os.environ[name] for name in BUS_ENV if not env.get(name) and os.environ.get(name)
    }
    launch_env = {**env, **added}
    if not any(launch_env.get(name) for name in BUS_ENV):
        return command, env
    scoped = scoped_command(command, {**launch_env, **slice_environment()})
    if scoped == command:
        return command, env
    if not added:
        return scoped, launch_env
    unset = [part for name in added for part in ("-u", name)]
    return [*scope_prefix(), env_program, *unset, *command], launch_env


def path_with_wrappers_first(env: Mapping[str, str], current_path: str) -> str:
    """Keep the wrapper directories ahead of folders added for a provider binary.

    Command slots' wrappers come first, then a worktree turn's git wrapper
    (``git_quarantine``), which a provider's folder holding its own git would hide.
    Any other turn's git wrapper, such as that of the turn this one runs inside, leaves
    the path, so this turn's git has exactly one wrapper in front of it.
    """
    from gofer.utils.git_quarantine import WRAPPER_ENV, is_wrapper_folder

    wrapper = env.get(WRAPPER_ENV)
    first = list(dict.fromkeys(folder for folder in (env.get(BIN_ENV), wrapper) if folder))
    if not first:
        return current_path
    entries = [
        entry
        for entry in current_path.split(os.pathsep)
        if entry and entry not in first and not (wrapper and is_wrapper_folder(entry))
    ]
    return os.pathsep.join([*first, *entries])


def scoped_command(command: list[str], env: dict[str, str] | None) -> list[str]:
    """Start a provider inside Raticode's slice when its turn environment asks for it.

    A command that can't reach the user's systemd bus, such as one started inside a
    sandboxed turn, runs unchanged: ``systemd-run`` would fail before it started. It
    still runs inside the provider's own scope in the slice, so the slice's limits apply.

    Only this process's own sandbox counts. The sandbox setting in ``env`` is for the
    child, and the backend starting a sandboxed turn can still give it a scope; without
    one, the turn and the files it writes in RAM-backed /tmp escape the slice's limits.
    """
    if not command or not env or env.get(SLICE_ENV) != SLICE or command[0] == "systemd-run":
        return command
    if os.environ.get(SANDBOX_ENV) or not _user_bus_reachable(user_bus_socket(env)):
        return command
    return [*scope_prefix(), *command]


def user_bus_socket(env: dict[str, str]) -> str:
    """The socket ``systemd-run --user`` connects to; abstract names start with a NUL."""
    for entry in env.get("DBUS_SESSION_BUS_ADDRESS", "").split(";"):
        transport, _, options = entry.partition(":")
        if transport != "unix":
            continue
        for option in options.split(","):
            key, _, value = option.partition("=")
            if key == "path" and value:
                return unquote(value)
            if key == "abstract" and value:
                return "\0" + unquote(value)
    runtime = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return f"{runtime}/bus"


def inside_own_process_namespace(proc_root: Path = Path("/proc")) -> bool:
    """True inside a sandbox or container this account started.

    There process 1 is the sandbox's own starter, so /proc shows only part of the
    computer. Outside one, process 1 is the system's and belongs to root.
    """
    uid = os.getuid()
    try:
        return uid != 0 and (proc_root / "1").stat().st_uid == uid
    except OSError:
        return True


@functools.cache
def _user_bus_reachable(path: str) -> bool:
    """Whether this process can ask systemd on the user bus for a scope; checked once.

    Inside a process namespace of its own, such as the one Raticode's credential mask
    starts unsandboxed provider CLIs in, the socket still connects, but systemd-run
    then fails with "Failed to connect to user scope bus via local transport: No data
    available" before the command starts.
    """
    if sys.platform.startswith("linux") and inside_own_process_namespace():
        return False
    family = getattr(socket, "AF_UNIX", None)
    if family is None:
        return False
    try:
        probe = socket.socket(family, socket.SOCK_STREAM)
    except OSError:
        return False
    with probe:
        probe.settimeout(1.0)
        try:
            probe.connect(path)
        except OSError:
            return False
    return True


# Acquiring a slot ------------------------------------------------------------


def _slot_path(root: Path, kind: str, index: int) -> Path:
    return root / "slots" / f"{kind}-{index}.lock"


def _open_lock(path: Path) -> tuple[int, bool] | None:
    """Open a lock file, writable when the sandbox allows it."""
    try:
        return os.open(path, os.O_RDWR | os.O_CREAT, 0o600), True
    except OSError:
        pass
    try:
        return os.open(path, os.O_RDONLY), False
    except OSError:
        return None


def _try_lock(fd: int, *, shared: bool = False) -> bool:
    try:
        fcntl.flock(fd, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _read_holder(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8") or "{}")
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def holders(root: Path, kind: str, capacity: int) -> list[dict[str, Any]]:
    """Commands holding this class's slots. Unreadable slots count as free."""
    result: list[dict[str, Any]] = []
    for index in range(capacity):
        path = _slot_path(root, kind, index)
        try:
            fd = os.open(path, os.O_RDONLY)
        except OSError:
            continue
        try:
            if _try_lock(fd, shared=True):
                fcntl.flock(fd, fcntl.LOCK_UN)
                continue
        finally:
            os.close(fd)
        result.append({"slot": index, **_read_holder(path)})
    return result


def _any_held(root: Path) -> bool:
    return any(holders(root, kind, MAX_SLOTS) for kind in CLASSES)


@dataclass
class Lease:
    kind: str
    slot: int
    fd: int

    def release(self) -> None:
        with contextlib.suppress(OSError):
            os.close(self.fd)


class _QueueTicket:
    """A waiter's place in line, held with ``flock`` so stale entries are visible."""

    def __init__(self, root: Path, kind: str, record: dict[str, Any]) -> None:
        self.path: Path | None = None
        self.fd: int | None = None
        folder = root / "queue" / kind
        name = f"{time.time_ns():020d}-{os.getpid()}.wait"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            fd = os.open(folder / name, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
        except OSError:
            # Read-only sandboxes wait without a place in line.
            return
        fcntl.flock(fd, fcntl.LOCK_EX)
        os.write(fd, json.dumps(record).encode("utf-8"))
        self.path, self.fd = folder / name, fd

    def ahead(self) -> list[dict[str, Any]]:
        """Live waiters that arrived first. Entries of exited waiters are removed."""
        if self.path is None:
            return []
        waiting = []
        for entry in sorted(self.path.parent.glob("*.wait")):
            if entry.name >= self.path.name:
                break
            try:
                fd = os.open(entry, os.O_RDONLY)
            except OSError:
                continue
            try:
                if _try_lock(fd, shared=True):
                    with contextlib.suppress(OSError):
                        entry.unlink()
                    continue
            finally:
                os.close(fd)
            waiting.append(_read_holder(entry))
        return waiting

    def close(self) -> None:
        if self.path is not None:
            with contextlib.suppress(OSError):
                self.path.unlink()
        if self.fd is not None:
            with contextlib.suppress(OSError):
                os.close(self.fd)
        self.path = self.fd = None


def _memory_blocked() -> str | None:
    pressure = memory_pressure()
    if pressure is not None and pressure >= MEMORY_PRESSURE_LIMIT:
        return f"memory is under pressure ({pressure:.0f}% stalled)"
    available = memory_available_bytes()
    if available is not None and available < MEMORY_AVAILABLE_FLOOR:
        return f"only {available / 1024**3:.1f} GB of memory is free"
    return swap_blocked()


def swap_blocked() -> str | None:
    """Why new work must wait for swap, if it must.

    Swap is often compressed RAM, so a nearly full swap means the desktop is
    short of memory even while free memory still looks fine.
    """
    used = swap_used_share()
    if used is not None and used >= SWAP_USED_LIMIT:
        return f"swap is {used:.0%} full"
    return memory_strain()


def memory_strain(*, critical: bool = False) -> str | None:
    """Why macOS or Windows is short of memory where Linux would read swap, if it is.

    /proc/meminfo, and so ``swap_used_share``, exists only on Linux. macOS grows swap
    files as it needs them, so how full they are says little; its own memory pressure
    level does: new work waits at its warning level, and at its critical level the
    computer counts as close to running out. Windows waits while ``SWAP_USED_LIMIT``
    of its commit limit is promised and is close to running out at
    ``CRITICAL_SWAP_USED``.
    """
    if sys.platform == "darwin":
        level = _mac_memory_pressure()
        if level is not None and level >= MAC_PRESSURE_LEVELS[4]:
            return "macOS reports critical memory pressure"
        if not critical and level is not None and level >= MAC_PRESSURE_LEVELS[2]:
            return "macOS reports memory pressure"
        return None
    if sys.platform == "win32":
        share = _windows_commit_share()
        limit = CRITICAL_SWAP_USED if critical else SWAP_USED_LIMIT
        if share is not None and share >= limit:
            return f"{share:.0%} of the memory and page file Windows can promise is in use"
    return None


def memory_hold() -> str | None:
    """Why this computer starts no new worker for want of memory, or None.

    Under ``WORKER_MEMORY_FLOOR`` of free memory, or with swap at
    ``SWAP_USED_LIMIT``, a new worker waits. The answer is the detail a waiting
    start shows in brackets, such as "0.9 GB available" or "swap is 85% full";
    ``memory_wait_reason`` makes the whole reason. The worker claims
    (gofer.core.worker_claims) apply it only once a worker already runs, so the
    first worker on a computer always starts.
    """
    available = memory_available_bytes()
    if available is not None and available < WORKER_MEMORY_FLOOR:
        return f"{available / 1024**3:.1f} GB available"
    return swap_blocked()


def memory_wait_reason(detail: str) -> str:
    """The reason a held start shows: "Waiting for free memory (0.9 GB available)"."""
    return f"Waiting for free memory ({detail})"


def _describe(entries: list[dict[str, Any]]) -> str:
    parts = []
    for entry in entries[:3]:
        command = str(entry.get("command") or "a command")
        label = str(entry.get("label") or "")
        parts.append(f"{command} ({label})" if label else command)
    if len(entries) > 3:
        parts.append(f"{len(entries) - 3} more")
    return ", ".join(parts)


def acquire(
    root: Path,
    kind: str,
    *,
    command: str,
    label: str,
    notify: Callable[[str], None],
    limit_seconds: float = WAIT_LIMIT_SECONDS,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> Lease | None:
    """Wait for a free slot of ``kind``. Returns None if queuing turned off or the wait ran out."""
    record = {"pid": os.getpid(), "command": command, "label": label, "since": time.time()}
    with contextlib.suppress(OSError):
        (root / "slots").mkdir(parents=True, exist_ok=True)
    ticket = _QueueTicket(root, kind, record)
    started = clock()
    notified = 0.0
    try:
        while True:
            settings = read_settings(root)
            if not settings.enabled:
                return None
            capacity = settings.capacity(kind)
            ahead = ticket.ahead()
            busy = holders(root, kind, capacity)
            reason = None
            if len(ahead) < capacity - len(busy):
                memory = _memory_blocked()
                if memory and _any_held(root):
                    reason = memory
                else:
                    usable = False
                    for index in range(capacity):
                        opened = _open_lock(_slot_path(root, kind, index))
                        if opened is None:
                            continue
                        usable = True
                        fd, writable = opened
                        if not _try_lock(fd):
                            os.close(fd)
                            continue
                        if writable:
                            with contextlib.suppress(OSError):
                                os.ftruncate(fd, 0)
                                os.pwrite(fd, json.dumps(record).encode("utf-8"), 0)
                        if notified:
                            notify(
                                f"Raticode: starting {command} after {_waited(clock() - started)}."
                            )
                        return Lease(kind, index, fd)
                    if not usable:
                        # Waiting can't help when no lock file can be opened at all.
                        return None
            waited = clock() - started
            if waited >= limit_seconds:
                notify(
                    f"Raticode: {command} waited {_waited(waited)} for a free "
                    f"{CLASS_LABELS[kind]} slot and is starting anyway."
                )
                return None
            if not notified or clock() - notified >= WAIT_NOTICE_SECONDS:
                if reason is None:
                    queue = busy + ahead
                    reason = f"all {capacity} {CLASS_LABELS[kind]} slots are in use" + (
                        f": {_describe(queue)}" if queue else ""
                    )
                prefix = "is still waiting" if notified else "is waiting"
                notify(
                    f"Raticode: {command} {prefix} because {reason}. It starts by itself "
                    "when a slot frees up; don't cancel or rerun it."
                )
                notified = clock()
            sleep(POLL_SECONDS)
    finally:
        ticket.close()


def _waited(seconds: float) -> str:
    minutes = int(seconds // 60)
    return f"{minutes} min" if minutes else f"{int(seconds)} s"


@contextlib.contextmanager
def heartbeat(path: str | None) -> Iterator[None]:
    """Touch the turn's activity file so Rem doesn't stop a turn that is waiting or testing."""
    if not path:
        yield
        return
    stop = threading.Event()

    def touch() -> None:
        with contextlib.suppress(OSError):
            with open(path, "a", encoding="utf-8"):
                pass
            os.utime(path)

    def beat() -> None:
        while not stop.wait(HEARTBEAT_SECONDS):
            touch()

    # Report activity before the command starts, so even a command that ends
    # before the background thread first runs is seen as recent activity.
    touch()
    thread = threading.Thread(target=beat, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(timeout=5)


def _short_command(argv: list[str]) -> str:
    if not argv:
        return "command"
    words = [Path(argv[0]).name, *argv[1:]]
    text = " ".join(shlex.quote(word) for word in words)
    return text if len(text) <= 80 else text[:77] + "..."


def run(kind: str, argv: list[str]) -> int:
    """Run ``argv`` while holding a slot of ``kind``; return its exit status."""
    if kind not in CLASSES or not argv:
        print("usage: Raticode slot run --class test|build|browser -- COMMAND...", file=sys.stderr)
        return 2
    root_value = os.environ.get(ROOT_ENV)
    if os.environ.get(HELD_ENV) or not root_value:
        os.execvp(argv[0], argv)
    root = Path(root_value)

    def notify(message: str) -> None:
        print(message, file=sys.stderr, flush=True)

    with heartbeat(os.environ.get(ACTIVITY_ENV)):
        lease = acquire(
            root,
            kind,
            command=_short_command(argv),
            label=os.environ.get(LABEL_ENV, ""),
            notify=notify,
        )
        env = {**os.environ, HELD_ENV: kind}
        if os.environ.get(SLICE_ENV) != SLICE:
            # Without the systemd slice, a lower priority keeps the desktop responsive.
            with contextlib.suppress(OSError):
                os.nice(5)
        # A sandboxed command can't ask systemd for a scope of its own, and nothing can
        # while the user bus is out of reach (systemd-run would fail before the command
        # starts). It then runs inside the provider's scope in the slice, and Raticode
        # measures the command's own processes instead, so the same limit holds.
        limit = command_memory_limit() if env.get(SLICE_ENV) == SLICE else None
        scoped = (
            limit is not None
            and not env.get(SANDBOX_ENV)
            and _user_bus_reachable(user_bus_socket(env))
        )
        try:
            return _run_child(argv, env, limit=limit, scoped=scoped, notify=notify)
        finally:
            if lease is not None:
                lease.release()


def command_memory_limit(total: int | None = None) -> int | None:
    """Bytes of memory plus swap one queued command may use, or None if unknown."""
    total = total if total is not None else memory_total_bytes()
    return int(total * COMMAND_MEMORY_SHARE) if total else None


def command_scope(argv: list[str], unit: str, limit: int) -> list[str]:
    """``argv`` in a scope of its own, so its memory can be measured and stopped alone."""
    backstop = int(limit * COMMAND_BACKSTOP_SHARE / COMMAND_MEMORY_SHARE)
    return [
        "systemd-run",
        "--user",
        "--scope",
        "--quiet",
        "--collect",
        f"--unit={unit}",
        f"--slice={SLICE}",
        "-p",
        f"MemoryMax={backstop}",
        "--",
        *argv,
    ]


def _scope_cgroup(pid: int, unit: str, proc_root: Path = Path("/proc")) -> Path | None:
    """The cgroup folder of ``unit`` once the process ``pid`` has entered it."""
    try:
        text = (proc_root / str(pid) / "cgroup").read_text(encoding="utf-8")
    except OSError:
        return None
    for line in text.splitlines():
        path = line.split("::", 1)[-1] if line.startswith("0::") else ""
        if path.endswith(f"/{unit}"):
            return Path("/sys/fs/cgroup") / path.lstrip("/")
    return None


def cgroup_usage(cgroup: Path) -> int | None:
    """Memory plus swap charged to a cgroup, in bytes."""
    total = 0
    for name in ("memory.current", "memory.swap.current"):
        try:
            total += int((cgroup / name).read_text(encoding="ascii").strip())
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            return None
    return total


def process_tree(pid: int, proc_root: Path = Path("/proc")) -> list[int]:
    """``pid`` and every process below it that /proc shows, parents first."""
    children: dict[int, list[int]] = {}
    try:
        entries = [entry.name for entry in os.scandir(proc_root) if entry.name.isdigit()]
    except OSError:
        return []
    for name in entries:
        try:
            text = (proc_root / name / "stat").read_text(encoding="utf-8", errors="replace")
            parent = int(text.rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            continue
        children.setdefault(parent, []).append(int(name))
    if str(pid) not in entries:
        return []
    found = [pid]
    seen = {pid}
    for current in found:
        for child in children.get(current, ()):
            if child not in seen:
                seen.add(child)
                found.append(child)
    return found


def _process_memory(pid: int, proc_root: Path) -> int | None:
    """One process's share of memory plus swap, in bytes.

    Proportional sizes (Pss, SwapPss) split pages that forked workers or browser
    processes share, so a tree of them isn't counted several times over.
    """
    fields = {"Pss": 0, "SwapPss": 0}
    try:
        text = (proc_root / str(pid) / "smaps_rollup").read_text(encoding="ascii", errors="replace")
    except OSError:
        fields = {"VmRSS": 0, "VmSwap": 0}
        try:
            text = (proc_root / str(pid) / "status").read_text(encoding="ascii", errors="replace")
        except OSError:
            return None
    found = False
    for line in text.splitlines():
        name, _, rest = line.partition(":")
        if name in fields:
            with contextlib.suppress(ValueError, IndexError):
                fields[name] = int(rest.split()[0]) * 1024
                found = True
    return sum(fields.values()) if found else None


def process_tree_usage(pid: int, proc_root: Path = Path("/proc")) -> int | None:
    """Memory plus swap of ``pid`` and its descendants, or None once it is gone."""
    sizes = [_process_memory(each, proc_root) for each in process_tree(pid, proc_root)]
    known = [size for size in sizes if size is not None]
    return sum(known) if known else None


def signal_process_tree(pid: int, signum: int, proc_root: Path = Path("/proc")) -> int:
    """Send ``signum`` to ``pid`` and its descendants; return how many got it."""
    sent = 0
    for each in process_tree(pid, proc_root):
        with contextlib.suppress(OSError):
            os.kill(each, signum)
            sent += 1
    return sent


def signal_cgroup(cgroup: Path, signum: int) -> int:
    """Send ``signum`` to every process in a cgroup; return how many got it."""
    try:
        pids = [int(pid) for pid in (cgroup / "cgroup.procs").read_text().split()]
    except (OSError, ValueError):
        return 0
    sent = 0
    for pid in pids:
        with contextlib.suppress(OSError):
            os.kill(pid, signum)
            sent += 1
    return sent


def _gb(value: int) -> str:
    return f"{value / 1024**3:.1f} GB"


class CommandWatch:
    """Stops a command whose scope uses more memory plus swap than ``limit``.

    Raticode stops it with SIGTERM, then SIGKILL, rather than letting the kernel
    do it, so the desktop shows no false "low on memory" warning and the agent
    reads a plain explanation instead.
    """

    def __init__(
        self,
        usage: Callable[[], int | None],
        stop: Callable[[int], int],
        limit: int,
        *,
        notify: Callable[[str], None],
        command: str,
        grace_seconds: float = COMMAND_STOP_GRACE_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.usage = usage
        self.stop = stop
        self.limit = limit
        self.notify = notify
        self.command = " ".join(command.split())
        self.grace_seconds = grace_seconds
        self.clock = clock
        self.stopped_at: float | None = None
        self.killed = False

    def check(self) -> bool:
        """Measure once; True once the command has been told to stop."""
        if self.stopped_at is not None:
            if not self.killed and self.clock() - self.stopped_at >= self.grace_seconds:
                self.killed = True
                self.stop(signal.SIGKILL)
            return True
        used = self.usage()
        if used is None or used <= self.limit:
            return False
        self.stopped_at = self.clock()
        self.notify(
            f"Raticode stopped {self.command}: it used {_gb(used)} of memory and swap, "
            f"over the {_gb(self.limit)} one test, build or browser run may use. "
            "Other work on this computer was not affected. Look for a leak or an "
            "endless loop in what it runs, or run fewer tests at once."
        )
        self.stop(signal.SIGTERM)
        return True


def _run_child(
    argv: list[str],
    env: dict[str, str],
    *,
    limit: int | None = None,
    scoped: bool = True,
    notify: Callable[[str], None] | None = None,
    watch_seconds: float = COMMAND_WATCH_SECONDS,
    proc_root: Path = Path("/proc"),
) -> int:
    """Run ``argv``; past ``limit`` bytes of memory plus swap, stop it.

    With ``scoped`` the command gets a systemd scope of its own, which is measured and
    stopped as one. Without, its process tree is measured through ``proc_root``.
    """
    use_scope = bool(limit) and scoped
    unit = f"raticode-cmd-{os.getpid()}-{time.monotonic_ns()}.scope" if use_scope else ""
    command = command_scope(argv, unit.removesuffix(".scope"), limit or 0) if use_scope else argv
    try:
        child = subprocess.Popen(command, env=env)
    except OSError as exc:
        print(f"{argv[0]}: {exc.strerror or exc}", file=sys.stderr)
        return 127 if isinstance(exc, FileNotFoundError) else 126

    def forward(signum: int, _frame: Any) -> None:
        with contextlib.suppress(OSError):
            child.send_signal(signum)

    for signum in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(signum, forward)
    if limit:
        done = threading.Event()
        state: dict[str, Path | None] = {"cgroup": None}

        def scope_usage() -> int | None:
            if state["cgroup"] is None:
                state["cgroup"] = _scope_cgroup(child.pid, unit)
            cgroup = state["cgroup"]
            return cgroup_usage(cgroup) if cgroup is not None else None

        def scope_stop(signum: int) -> int:
            cgroup = state["cgroup"]
            return signal_cgroup(cgroup, signum) if cgroup is not None else 0

        def tree_usage() -> int | None:
            return process_tree_usage(child.pid, proc_root)

        def tree_stop(signum: int) -> int:
            return signal_process_tree(child.pid, signum, proc_root)

        usage = scope_usage if use_scope else tree_usage
        stop = scope_stop if use_scope else tree_stop
        watch = CommandWatch(
            usage,
            stop,
            limit,
            notify=notify or (lambda message: print(message, file=sys.stderr, flush=True)),
            command=_short_command(argv),
        )

        def watching() -> None:
            while not done.wait(watch_seconds):
                watch.check()

        watcher = threading.Thread(target=watching, daemon=True, name="raticode-command-watch")
        watcher.start()
        try:
            code = child.wait()
        finally:
            done.set()
    else:
        code = child.wait()
    return 128 - code if code < 0 else code


# Leftovers of finished turns ---------------------------------------------------


@dataclass(frozen=True)
class ScopeUsage:
    name: str
    used: int
    leftover: bool


def slice_cgroup(proc_self: Path = Path("/proc/self/cgroup")) -> Path | None:
    """Raticode's slice under this user's systemd manager, if this runs under one."""
    try:
        text = proc_self.read_text(encoding="utf-8")
    except OSError:
        return None
    for line in text.splitlines():
        if not line.startswith("0::"):
            continue
        parts = line[3:].strip("/").split("/")
        for index, part in enumerate(parts):
            if re.fullmatch(r"user@\d+\.service", part):
                return Path("/sys/fs/cgroup", *parts[: index + 1], SLICE)
    return None


def _parent(pid: int, proc_root: Path) -> int | None:
    try:
        stat = (proc_root / str(pid) / "stat").read_text(encoding="utf-8")
        return int(stat.rsplit(")", 1)[1].split()[1])
    except (OSError, ValueError, IndexError):
        return None


def _orphaned(pid: int, proc_root: Path) -> bool:
    """Whether a process's parent is the service manager, so whatever started it has exited."""
    parent = _parent(pid, proc_root)
    if parent is None:
        return False
    if parent <= 1:
        return True
    try:
        return (proc_root / str(parent) / "comm").read_text(encoding="utf-8").strip() == "systemd"
    except OSError:
        return False


def slice_scopes(cgroup: Path, proc_root: Path = Path("/proc")) -> list[ScopeUsage]:
    """Every scope in the slice, with its memory plus swap.

    A scope is left over when the provider or command that started it has exited and
    what remains are daemons such as Gradle, Kotlin, adb or a browser an agent left
    running: every process whose parent is outside the scope belongs to the service
    manager. Their own children, such as a browser's tabs, don't count.
    """
    scopes = []
    try:
        entries = sorted(cgroup.iterdir())
    except OSError:
        return []
    for entry in entries:
        if not entry.name.endswith(".scope"):
            continue
        try:
            pids = [int(pid) for pid in (entry / "cgroup.procs").read_text().split()]
        except (OSError, ValueError):
            continue
        used = cgroup_usage(entry)
        if not pids or used is None:
            continue
        inside = set(pids)
        tops = [pid for pid in pids if _parent(pid, proc_root) not in inside]
        leftover = bool(tops) and all(_orphaned(pid, proc_root) for pid in tops)
        scopes.append(ScopeUsage(entry.name, used, leftover))
    return scopes


def memory_critical(
    *,
    available: int | None = None,
    total: int | None = None,
    swap: float | None = None,
) -> str | None:
    """Why the computer is close to running out of memory, if it is."""
    available = available if available is not None else memory_available_bytes()
    total = total if total is not None else memory_total_bytes()
    swap = swap if swap is not None else swap_used_share()
    if available is not None and total and available < total * CRITICAL_AVAILABLE_SHARE:
        return f"only {_gb(available)} of memory is free"
    if swap is not None and swap >= CRITICAL_SWAP_USED:
        return f"swap is {swap:.0%} full"
    return memory_strain(critical=True)


def _stop_unit(name: str) -> bool:
    try:
        completed = subprocess.run(
            ["systemctl", "--user", "stop", "--no-block", name],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return completed.returncode == 0


def reclaim_leftovers(
    cgroup: Path,
    *,
    reason: str | None,
    proc_root: Path = Path("/proc"),
    stop: Callable[[str], bool] = _stop_unit,
    log: Callable[[str], None] | None = None,
) -> str | None:
    """Stop the biggest leftover scope while memory is short; return its name.

    One at a time: the next check measures again before stopping another.
    Running turns and running commands are never stopped here.
    """
    if reason is None:
        return None
    leftovers = [scope for scope in slice_scopes(cgroup, proc_root) if scope.leftover]
    if not leftovers:
        return None
    biggest = max(leftovers, key=lambda scope: scope.used)
    if not stop(biggest.name):
        return None
    if log is None:
        _logger.warning(
            "Memory is running out (%s): stopped leftover %s, which used %d MB",
            reason,
            biggest.name,
            biggest.used // (1024 * 1024),
        )
    else:
        log(
            "RATICODE_RECLAIMED "
            + json.dumps({"unit": biggest.name, "bytes": biggest.used, "reason": reason})
        )
    return biggest.name


def start_leftover_reclaimer(interval: float = RECLAIM_INTERVAL_SECONDS) -> Callable[[], None]:
    """Watch memory in the background and stop leftovers when it runs short."""
    cgroup = slice_cgroup() if systemd_slice_ready() else None
    if cgroup is None:
        return lambda: None
    stopped = threading.Event()

    def loop() -> None:
        failure = RepeatingFailure(_logger, "Leftover process check", logging.WARNING)
        while not stopped.wait(interval):
            try:
                reclaim_leftovers(cgroup, reason=memory_critical())
                failure.succeeded()
            except Exception as exc:
                failure.failed(exc)

    threading.Thread(target=loop, daemon=True, name="raticode-reclaim").start()
    return stopped.set


# Claude Code hook --------------------------------------------------------------

_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_SEPARATORS = {";", "&&", "||", "|", "&", "(", ")", "\n", ";;", "|&"}
_PREFIX_COMMANDS = {"env", "time", "nice", "timeout", "xvfb-run", "command", "exec", "nohup"}
_PREFIX_VALUE_OPTIONS = {"-n", "-s", "-k", "--signal", "--kill-after", "-u", "--server-args"}
_RUNNERS = {"uv", "poetry", "pipenv", "pdm", "hatch", "rye"}
_RUNNER_VALUE_OPTIONS = {
    "--with",
    "--python",
    "-p",
    "--project",
    "--directory",
    "--group",
    "--extra",
    "--env",
    "-e",
}


def _tool_name(word: str) -> str:
    name = Path(word).name
    return "python" if re.fullmatch(r"python3(\.\d+)?", name) else name


def _commands(text: str) -> list[list[str]]:
    commands: list[list[str]] = [[]]
    for line in text.splitlines():
        try:
            lexer = shlex.shlex(line, posix=True, punctuation_chars=";&|()")
            lexer.whitespace_split = True
            lexer.commenters = ""
            tokens = list(lexer)
        except ValueError:
            continue
        commands.append([])
        for token in tokens:
            if token in _SEPARATORS or set(token) <= set(";&|()"):
                commands.append([])
            else:
                commands[-1].append(token)
    return [command for command in commands if command]


def _strip_prefixes(words: list[str]) -> list[str]:
    while words:
        if _ASSIGNMENT.match(words[0]):
            words = words[1:]
            continue
        if words[0] in _PREFIX_COMMANDS:
            words = words[1:]
            while words and (words[0].startswith("-") or _ASSIGNMENT.match(words[0])):
                option = words[0]
                words = words[1:]
                if option in _PREFIX_VALUE_OPTIONS and words:
                    words = words[1:]
            # timeout's duration and nice's adjustment are plain words.
            if words and re.fullmatch(r"\d+(\.\d+)?[smhd]?", words[0]):
                words = words[1:]
            continue
        return words
    return words


def classify_shell(text: str, depth: int = 0) -> tuple[str | None, bool]:
    """Slot class for a shell command line and whether PATH wrappers would miss it.

    Wrappers catch ``npm test`` but not ``.venv/bin/pytest``, ``uv run pytest``
    or ``node node_modules/.bin/vitest``. Only those need the hook to rewrite them.
    """
    best: str | None = None
    hidden = False

    def note(kind: str | None, indirect: bool) -> None:
        nonlocal best, hidden
        if kind is None:
            return
        if best is None or CLASS_RANK[kind] > CLASS_RANK[best]:
            best = kind
        hidden = hidden or indirect

    # Activating a virtualenv or changing PATH puts other folders ahead of the
    # wrappers for the rest of the command line.
    path_changed = False
    for words in _commands(text):
        if words[0] in {"source", "."} or (
            words[0] == "export" and any(word.startswith("PATH=") for word in words[1:])
        ):
            path_changed = True
            continue
        indirect = path_changed or any(word.startswith("PATH=") for word in words[:3])
        words = _strip_prefixes(words)
        if not words:
            continue
        tool = _tool_name(words[0])
        if tool in {"bash", "sh", "zsh"} and len(words) >= 3 and words[1] == "-c" and depth < 3:
            note(*classify_shell(words[2], depth + 1))
            continue
        if tool in _RUNNERS and len(words) >= 2 and words[1] == "run":
            rest = words[2:]
            while rest and rest[0].startswith("-"):
                rest = rest[2:] if rest[0] in _RUNNER_VALUE_OPTIONS else rest[1:]
            words, indirect = rest, True
            if not words:
                continue
            tool = _tool_name(words[0])
        elif tool == "node" and len(words) >= 2 and "/" in words[1]:
            words, indirect = words[1:], True
            tool = _tool_name(words[0])
        if "/" in words[0]:
            indirect = True
        note(classify(tool, words[1:]), indirect or tool in ALIASES)
    return best, hidden


def claude_hook(payload: dict[str, Any], cli: str) -> dict[str, Any] | None:
    """PreToolUse response that queues hidden gated commands and lengthens their timeout."""
    if payload.get("tool_name") != "Bash" or os.environ.get(HELD_ENV):
        return None
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict) or not isinstance(tool_input.get("command"), str):
        return None
    command = tool_input["command"]
    if command.startswith(shlex.quote(cli) + " slot ") or command.startswith(cli + " slot "):
        return None
    kind, hidden = classify_shell(command)
    if kind is None:
        return None
    updated = dict(tool_input)
    if hidden:
        updated["command"] = (
            f"{shlex.quote(cli)} slot run --class {kind} -- bash -c {shlex.quote(command)}"
        )
    timeout = tool_input.get("timeout")
    if not isinstance(timeout, (int, float)) or timeout < CLAUDE_GATED_TIMEOUT_MS:
        updated["timeout"] = CLAUDE_GATED_TIMEOUT_MS
    if updated == tool_input:
        return None
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "updatedInput": updated}}


# Command line ------------------------------------------------------------------


def status(root: Path) -> dict[str, Any]:
    settings = read_settings(root)
    limits = settings.resolved()
    return {
        "enabled": settings.enabled,
        "limits": limits,
        "slots": {kind: holders(root, kind, limits[kind]) for kind in CLASSES},
    }


def main(argv: list[str]) -> int:
    """``Raticode slot`` entry point; kept free of the Typer CLI so it starts quickly."""
    if argv[:1] == ["run"]:
        rest = argv[1:]
        kind = ""
        if rest[:1] == ["--class"] and len(rest) >= 2:
            kind, rest = rest[1], rest[2:]
        if rest[:1] == ["--"]:
            rest = rest[1:]
        return run(kind, rest)
    if argv == ["hook", "claude"]:
        try:
            payload = json.loads(sys.stdin.read() or "{}")
        except ValueError:
            return 0
        response = claude_hook(payload, sys.argv[0]) if isinstance(payload, dict) else None
        if response is not None:
            print(json.dumps(response))
        return 0
    if argv == ["status"]:
        root = os.environ.get(ROOT_ENV)
        if not root:
            print(f"{ROOT_ENV} is not set; run this from a Rem turn.", file=sys.stderr)
            return 1
        print(json.dumps(status(Path(root)), indent=2))
        return 0
    print(
        "usage: Raticode slot run --class test|build|browser -- COMMAND...\n"
        "       Raticode slot status\n"
        "       Raticode slot hook claude",
        file=sys.stderr,
    )
    return 2
