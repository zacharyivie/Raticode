from __future__ import annotations

import json
import os
import shlex
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from gofer.core import command_slots
from gofer.core.command_slots import (
    SlotSettings,
    acquire,
    classify,
    classify_shell,
    claude_hook,
    holders,
    install,
    read_settings,
    turn_environment,
    validate_settings,
    write_settings,
)
from gofer.utils.process import env_with_executable_on_path
from tests.helpers.unix_sockets import skip_without_unix_sockets

pytestmark = pytest.mark.skipif(os.name == "nt", reason="command slots are POSIX only")

SRC = Path(__file__).resolve().parents[2] / "src"

CASES = [
    ("npm", ["--version"], None),
    ("npm", ["-v"], None),
    ("npm", ["install"], None),
    ("npm", ["ci"], None),
    ("npm", ["run"], None),
    ("npm", ["run", "lint"], None),
    ("npm", ["test"], "test"),
    ("npm", ["t"], "test"),
    ("npm", ["test", "--", "--run"], "test"),
    ("npm", ["--prefix", "frontend", "test"], "test"),
    ("npm", ["--prefix", "frontend", "run", "build"], "build"),
    ("npm", ["run", "build:web"], "build"),
    ("npm", ["run", "test:browser"], "browser"),
    ("npm", ["run", "test:unit"], "test"),
    ("npm", ["run", "typecheck"], "build"),
    ("npm", ["test", "--help"], None),
    ("pnpm", ["-C", "web", "build"], "build"),
    ("pnpm", ["test:e2e"], "browser"),
    ("yarn", ["jest", "src"], "test"),
    ("bun", ["test"], "test"),
    ("npx", ["vitest", "run"], "test"),
    ("npx", ["-y", "tsc", "--noEmit"], "build"),
    ("npx", ["playwright", "test"], "browser"),
    ("npx", ["playwright", "install"], None),
    ("npx", ["prettier", "--check", "."], None),
    ("vitest", [], "test"),
    ("vitest", ["--version"], None),
    ("tsc", ["--noEmit"], "build"),
    ("tsc", ["-v"], None),
    ("vite", ["build"], "build"),
    ("vite", [], None),
    ("pytest", ["-q", "tests/unit"], "test"),
    ("pytest", [], "test"),
    ("pytest", ["-v"], "test"),
    ("pytest", ["-V"], None),
    ("mypy", ["-v"], "build"),
    ("make", ["-v"], None),
    ("mypy", ["src"], "build"),
    ("python", ["-m", "pytest", "-q"], "test"),
    ("python", ["-m", "mypy", "src"], "build"),
    ("python", ["-c", "import pytest"], None),
    ("python", ["script.py"], None),
    ("python", ["-m", "http.server"], None),
    ("cargo", ["build", "--release"], "build"),
    ("cargo", ["test"], "test"),
    ("cargo", ["fmt"], None),
    ("cargo", ["run"], None),
    ("cargo", ["--manifest-path", "a/Cargo.toml", "test"], "test"),
    ("go", ["test", "./..."], "test"),
    ("go", ["build", "./cmd/x"], "build"),
    ("go", ["run", "."], None),
    ("go", ["mod", "tidy"], None),
    ("make", [], "build"),
    ("make", ["-C", "lib"], "build"),
    ("make", ["test"], "test"),
    ("make", ["-C", "lib", "check"], "test"),
    ("make", ["clean"], None),
    ("ninja", ["-C", "out"], "build"),
    ("cmake", ["-S", ".", "-B", "build"], None),
    ("cmake", ["--build", "build"], "build"),
    ("gradle", ["test"], "test"),
    ("gradle", ["assembleDebug"], "build"),
    ("mvn", ["-q", "package"], "build"),
    ("playwright", ["test"], "browser"),
    ("cypress", ["run"], "browser"),
    ("cypress", ["open"], None),
    ("dotnet", ["test"], "test"),
    ("unknown-tool", ["test"], None),
]


@pytest.mark.parametrize(("tool", "args", "expected"), CASES)
def test_classify(tool: str, args: list[str], expected: str | None) -> None:
    assert classify(tool, args) == expected


@pytest.fixture
def wrapped(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    """Wrappers in front of fake programs, with a fake gof that reports the class."""
    real = tmp_path / "real"
    real.mkdir()
    for tool in command_slots.TOOLS:
        script = real / tool
        script.write_text('#!/bin/sh\necho "real $*"\n')
        script.chmod(0o755)
    gof = tmp_path / "gof"
    gof.write_text('#!/bin/sh\nshift 3\nshift\necho "slot $CLASS_SEEN"\n')
    gof.write_text(
        "#!/bin/sh\n"
        '[ "$1" = slot ] && [ "$2" = run ] && [ "$3" = --class ] && [ "$5" = -- ] || exit 9\n'
        'echo "slot $4"\n'
    )
    gof.chmod(0o755)
    root = tmp_path / "slots"
    bin_dir = install(root, gof, str(real))
    env = {"PATH": f"{bin_dir}:{real}:/usr/bin:/bin", "HOME": str(tmp_path)}
    return bin_dir, env


def test_shell_wrappers_match_python_rules(wrapped: tuple[Path, dict[str, str]]) -> None:
    bin_dir, env = wrapped
    for tool, args, expected in CASES:
        if tool not in command_slots.TOOLS:
            continue
        output = subprocess.run(
            [str(bin_dir / tool), *args], env=env, capture_output=True, text=True, check=True
        ).stdout.strip()
        if expected is None:
            assert output == f"real {' '.join(args)}".strip(), (tool, args, output)
        else:
            assert output == f"slot {expected}", (tool, args, output)


def test_wrappers_pass_through_inside_a_held_slot(wrapped: tuple[Path, dict[str, str]]) -> None:
    bin_dir, env = wrapped
    output = subprocess.run(
        [str(bin_dir / "vitest"), "run"],
        env={**env, command_slots.HELD_ENV: "test"},
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert output.strip() == "real run"


def test_wrappers_are_only_installed_for_programs_on_path(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    (real / "npm").write_text("#!/bin/sh\n")
    (real / "npm").chmod(0o755)
    root = tmp_path / "slots"
    bin_dir = install(root, tmp_path / "gof", str(real))
    assert sorted(path.name for path in bin_dir.iterdir()) == ["npm"]
    (real / "npm").unlink()
    install(root, tmp_path / "gof", str(real))
    assert list(bin_dir.iterdir()) == []
    # Read-only sandboxes open these with O_RDONLY, which can't create them.
    assert (root / "slots" / "test-0.lock").is_file()


def test_missing_program_reports_not_found(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    (real / "pytest").write_text("#!/bin/sh\n")
    (real / "pytest").chmod(0o755)
    bin_dir = install(tmp_path / "slots", tmp_path / "gof", str(real))
    result = subprocess.run(
        [str(bin_dir / "pytest")],
        env={"PATH": f"{bin_dir}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 127
    assert "pytest: command not found" in result.stderr


def test_settings_validation_and_defaults(tmp_path: Path) -> None:
    assert validate_settings(None) == SlotSettings()
    with pytest.raises(ValueError):
        validate_settings({"maxWorkers": 17})
    with pytest.raises(ValueError):
        validate_settings({"test": True})
    with pytest.raises(ValueError):
        validate_settings({"other": 1})
    settings = validate_settings({"enabled": False, "maxWorkers": 12, "test": 3})
    write_settings(tmp_path, settings)
    assert read_settings(tmp_path) == settings
    assert read_settings(tmp_path).resolved()["maxWorkers"] == 12
    assert read_settings(tmp_path / "missing") == SlotSettings()


@pytest.mark.parametrize(
    ("cpus", "memory_gb", "expected"),
    [
        (16, 32, {"maxWorkers": 8, "test": 2, "build": 4, "browser": 1}),
        (16, 31, {"maxWorkers": 7, "test": 2, "build": 4, "browser": 1}),
        (8, 16, {"maxWorkers": 4, "test": 1, "build": 2, "browser": 1}),
        (4, 8, {"maxWorkers": 2, "test": 1, "build": 1, "browser": 1}),
        (2, 2, {"maxWorkers": 1, "test": 1, "build": 1, "browser": 1}),
        (64, 256, {"maxWorkers": 8, "test": 4, "build": 8, "browser": 1}),
    ],
)
def test_default_limits_follow_cores_and_memory(
    cpus: int, memory_gb: int, expected: dict[str, int]
) -> None:
    assert command_slots.default_limits(cpus, memory_gb * 1024**3) == expected


def _no_memory_pressure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(command_slots, "memory_pressure", lambda: 0.0)
    monkeypatch.setattr(command_slots, "memory_available_bytes", lambda: 8 * 1024**3)
    monkeypatch.setattr(command_slots, "swap_used_share", lambda: 0.1)


def test_slots_are_exclusive_and_released(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _no_memory_pressure(monkeypatch)
    write_settings(tmp_path, SlotSettings(test=1))
    messages: list[str] = []
    first = acquire(tmp_path, "test", command="pytest", label="Thread A", notify=messages.append)
    assert first is not None
    assert holders(tmp_path, "test", 1) == [
        {"slot": 0, **json.loads((tmp_path / "slots" / "test-0.lock").read_text())}
    ]
    assert holders(tmp_path, "test", 1)[0]["label"] == "Thread A"

    clock = [0.0]

    def sleep(seconds: float) -> None:
        clock[0] += seconds
        if clock[0] >= 2:
            first.release()

    second = acquire(
        tmp_path,
        "test",
        command="npm test",
        label="Thread B",
        notify=messages.append,
        clock=lambda: clock[0],
        sleep=sleep,
    )
    assert second is not None
    assert "waiting because all 1 test run slots are in use: pytest (Thread A)" in messages[0]
    assert messages[-1].startswith("Raticode: starting npm test after")
    second.release()
    assert holders(tmp_path, "test", 1) == []


def test_other_classes_do_not_wait(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _no_memory_pressure(monkeypatch)
    write_settings(tmp_path, SlotSettings(test=1, build=1))
    test = acquire(tmp_path, "test", command="pytest", label="", notify=print)
    build = acquire(tmp_path, "build", command="tsc", label="", notify=print, sleep=pytest.fail)
    assert test is not None and build is not None
    test.release()
    build.release()


def test_wait_limit_runs_the_command_anyway(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _no_memory_pressure(monkeypatch)
    write_settings(tmp_path, SlotSettings(test=1))
    held = acquire(tmp_path, "test", command="pytest", label="", notify=print)
    clock = [0.0]
    messages: list[str] = []
    lease = acquire(
        tmp_path,
        "test",
        command="pytest",
        label="",
        notify=messages.append,
        limit_seconds=5,
        clock=lambda: clock[0],
        sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
    )
    assert lease is None
    assert "is starting anyway" in messages[-1]
    assert held is not None
    held.release()


def test_turning_queuing_off_releases_waiters(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _no_memory_pressure(monkeypatch)
    write_settings(tmp_path, SlotSettings(test=1))
    held = acquire(tmp_path, "test", command="pytest", label="", notify=print)

    def sleep(_seconds: float) -> None:
        write_settings(tmp_path, SlotSettings(enabled=False))

    assert acquire(tmp_path, "test", command="pytest", label="", notify=print, sleep=sleep) is None
    assert held is not None
    held.release()


def test_memory_pressure_holds_new_slots_while_others_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_settings(tmp_path, SlotSettings(test=2, build=2))
    monkeypatch.setattr(command_slots, "memory_available_bytes", lambda: None)
    monkeypatch.setattr(command_slots, "swap_used_share", lambda: None)
    pressure = [50.0]
    monkeypatch.setattr(command_slots, "memory_pressure", lambda: pressure[0])
    # Nothing else is running, so the first command starts despite the pressure.
    build = acquire(tmp_path, "build", command="tsc", label="", notify=print)
    assert build is not None
    messages: list[str] = []

    def sleep(_seconds: float) -> None:
        pressure[0] = 0.0

    test = acquire(
        tmp_path, "test", command="pytest", label="", notify=messages.append, sleep=sleep
    )
    assert test is not None
    assert "memory is under pressure (50% stalled)" in messages[0]
    build.release()
    test.release()


def test_waiters_start_in_arrival_order(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _no_memory_pressure(monkeypatch)
    write_settings(tmp_path, SlotSettings(test=1))
    held = acquire(tmp_path, "test", command="first", label="", notify=lambda _m: None)
    assert held is not None
    order: list[str] = []
    errors: list[BaseException] = []

    def wait(name: str) -> None:
        try:
            lease = acquire(tmp_path, "test", command=name, label="", notify=lambda _m: None)
            order.append(name)
            time.sleep(0.2)
            assert lease is not None
            lease.release()
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = []
    for name in ("second", "third"):
        thread = threading.Thread(target=wait, args=(name,))
        thread.start()
        threads.append(thread)
        time.sleep(0.3)
    held.release()
    for thread in threads:
        thread.join(10)
    assert not errors
    assert order == ["second", "third"]


def _gof_env(tmp_path: Path, **extra: str) -> dict[str, str]:
    return {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": str(SRC),
        command_slots.ROOT_ENV: str(tmp_path / "slots"),
        **extra,
    }


def _gof(*args: str) -> list[str]:
    return [sys.executable, "-c", "import gofer.cli.main", "slot", *args]


def test_slot_run_marks_the_slot_and_keeps_the_exit_status(tmp_path: Path) -> None:
    activity = tmp_path / "activity"
    result = subprocess.run(
        _gof(
            "run",
            "--class",
            "test",
            "--",
            "sh",
            "-c",
            'echo "held=$RATICODE_COMMAND_SLOT_HELD"; exit 3',
        ),
        env=_gof_env(tmp_path, **{command_slots.ACTIVITY_ENV: str(activity)}),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 3
    assert result.stdout.strip() == "held=test"
    # The heartbeat tells Rem's idle check that the turn is busy.
    assert activity.exists()


def test_slot_run_waits_for_a_command_in_another_process(tmp_path: Path) -> None:
    write_settings(tmp_path / "slots", SlotSettings(test=1))
    env = _gof_env(tmp_path, **{command_slots.LABEL_ENV: "Thread A"})
    first = subprocess.Popen(
        _gof("run", "--class", "test", "--", "sleep", "1.5"), env=env, stderr=subprocess.PIPE
    )
    deadline = time.monotonic() + 10
    while not holders(tmp_path / "slots", "test", 1) and time.monotonic() < deadline:
        time.sleep(0.05)
    started = time.monotonic()
    second = subprocess.run(
        _gof("run", "--class", "test", "--", "true"),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    first.wait(10)
    assert second.returncode == 0
    assert time.monotonic() - started > 0.5
    assert "is waiting because all 1 test run slots are in use: sleep 1.5 (Thread A)" in (
        second.stderr
    )


def test_status_lists_limits(tmp_path: Path) -> None:
    write_settings(tmp_path / "slots", SlotSettings(build=3))
    result = subprocess.run(
        _gof("status"), env=_gof_env(tmp_path), capture_output=True, text=True, check=True
    )
    status = json.loads(result.stdout)
    assert status["limits"]["build"] == 3
    assert status["slots"]["build"] == []


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("ls -la", (None, False)),
        ("git commit -m 'build stuff'", (None, False)),
        ("npm test", ("test", False)),
        ("cd frontend && npm run build", ("build", False)),
        (".venv/bin/pytest -q tests", ("test", True)),
        ("env -u FORCE_COLOR NO_COLOR=1 ../.venv/bin/python -m pytest", ("test", True)),
        ("uv run pytest -x", ("test", True)),
        ("uv run --frozen --with rich mypy src", ("build", True)),
        ("node node_modules/.bin/vitest run", ("test", True)),
        ("./gradlew test", ("test", True)),
        ("timeout 600 pytest -q", ("test", False)),
        ("source .venv/bin/activate && pytest", ("test", True)),
        ("npm run build && npm run test:browser", ("browser", False)),
        ("bash -c '.venv/bin/pytest'", ("test", True)),
        ("echo one\n.venv/bin/mypy src", ("build", True)),
        ("PATH=/opt/bin:$PATH pytest", ("test", True)),
        ("xvfb-run -a npm run test:browser 2>&1 | tail", ("browser", False)),
    ],
)
def test_classify_shell(command: str, expected: tuple[str | None, bool]) -> None:
    assert classify_shell(command) == expected


def test_claude_hook_rewrites_only_hidden_commands(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(command_slots.HELD_ENV, raising=False)
    gof = "/data/bin/gof"
    hidden = claude_hook(
        {"tool_name": "Bash", "tool_input": {"command": ".venv/bin/pytest -q", "description": "x"}},
        gof,
    )
    assert hidden == {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "updatedInput": {
                "command": "/data/bin/gof slot run --class test -- bash -c '.venv/bin/pytest -q'",
                "description": "x",
                "timeout": command_slots.CLAUDE_GATED_TIMEOUT_MS,
            },
        }
    }
    visible = claude_hook({"tool_name": "Bash", "tool_input": {"command": "npm test"}}, gof)
    assert visible is not None
    assert visible["hookSpecificOutput"]["updatedInput"] == {
        "command": "npm test",
        "timeout": command_slots.CLAUDE_GATED_TIMEOUT_MS,
    }
    assert (
        claude_hook(
            {"tool_name": "Bash", "tool_input": {"command": "npm test", "timeout": 900000}}, gof
        )
        is None
    )
    assert claude_hook({"tool_name": "Bash", "tool_input": {"command": "ls"}}, gof) is None
    assert claude_hook({"tool_name": "Read", "tool_input": {"file_path": "x"}}, gof) is None
    rewritten = hidden["hookSpecificOutput"]["updatedInput"]
    assert claude_hook({"tool_name": "Bash", "tool_input": rewritten}, gof) is None


def test_hook_command_skips_python_for_ordinary_commands(tmp_path: Path) -> None:
    gof = tmp_path / "gof"
    gof.write_text("#!/bin/sh\ncat >/dev/null\necho called\n")
    gof.chmod(0o755)
    hook = command_slots.hook_command(gof)

    def call(command: str) -> str:
        # Claude Code runs a hook's command through the shell, with the call on stdin.
        payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
        return subprocess.run(
            ["sh", "-c", hook], input=payload, capture_output=True, text=True, check=True
        ).stdout.strip()

    assert call("ls -la") == ""
    assert call(".venv/bin/pytest") == "called"
    assert call("npm test") == "called"


def test_turn_environment_puts_wrappers_first(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    real = tmp_path / "real"
    real.mkdir()
    (real / "npm").write_text("#!/bin/sh\n")
    (real / "npm").chmod(0o755)
    monkeypatch.setenv("PATH", f"{real}:/usr/bin")
    env = turn_environment(tmp_path, tmp_path / "gof", thread_id="thread-1", label="My thread")
    bin_dir = env[command_slots.BIN_ENV]
    assert env["PATH"].split(":")[0] == bin_dir
    assert env[command_slots.LABEL_ENV] == "My thread"
    assert env[command_slots.ACTIVITY_ENV] == str(
        command_slots.activity_path(tmp_path / "command-slots", "thread-1")
    )
    assert command_slots.SLICE_ENV not in env
    # A provider found outside PATH gets its folder added after the wrappers.
    provider = env_with_executable_on_path("/opt/node/bin/claude", env)
    assert provider["PATH"].split(":")[:2] == [bin_dir, "/opt/node/bin"]

    write_settings(tmp_path / "command-slots", SlotSettings(enabled=False))
    assert turn_environment(tmp_path, tmp_path / "gof", thread_id="t", label="") == {}
    assert turn_environment(tmp_path, None, thread_id="t", label="") == {}


def test_scoped_command_uses_the_slice_only_when_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    # This computer's own bus may be out of reach (a sandboxed test run); stand in for one.
    monkeypatch.setattr(command_slots, "_user_bus_reachable", lambda path: True)
    command = ["claude", "--print"]
    assert command_slots.scoped_command(command, {}) == command
    scoped = command_slots.scoped_command(command, {command_slots.SLICE_ENV: "raticode.slice"})
    assert scoped == [*command_slots.scope_prefix(), *command]
    assert command_slots.scoped_command(scoped, {command_slots.SLICE_ENV: "raticode.slice"}) == (
        scoped
    )


def test_sandboxed_commands_skip_the_scope_they_cannot_create(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(command_slots, "_user_bus_reachable", lambda path: True)
    # This process runs inside a sandboxed turn.
    monkeypatch.setenv(command_slots.SANDBOX_ENV, "1")
    command = ["bash", "-c", "echo ready"]
    env = {command_slots.SLICE_ENV: command_slots.SLICE, command_slots.SANDBOX_ENV: "1"}
    assert command_slots.scoped_command(command, env) == command


def test_the_backend_starts_a_sandboxed_turn_inside_the_slice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The sandbox setting in the turn's environment is for the turn, not the backend.

    From 0.6.2 every sandboxed Claude Code turn started outside raticode.slice, so its
    memory and the files it wrote in /tmp escaped the slice's swap limit (30 Nov 2026).
    """
    monkeypatch.setattr(command_slots, "_user_bus_reachable", lambda path: True)
    monkeypatch.delenv(command_slots.SANDBOX_ENV, raising=False)
    command = ["claude", "--print"]
    env = {command_slots.SLICE_ENV: command_slots.SLICE, command_slots.SANDBOX_ENV: "1"}
    assert command_slots.scoped_command(command, env) == [*command_slots.scope_prefix(), *command]


def test_commands_skip_the_scope_when_the_user_bus_is_out_of_reach(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    command_slots._user_bus_reachable.cache_clear()
    # Outside a sandbox, so the socket itself is what's out of reach.
    monkeypatch.setattr(command_slots, "inside_own_process_namespace", lambda *a: False)
    created: list[object] = []

    def no_sockets(*args: object, **kwargs: object) -> None:
        created.append(args)
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(command_slots.socket, "socket", no_sockets)
    command = ["bash", "-c", "echo ready"]
    env = {
        command_slots.SLICE_ENV: command_slots.SLICE,
        "DBUS_SESSION_BUS_ADDRESS": f"unix:path={tmp_path / 'bus'}",
    }
    try:
        assert command_slots.scoped_command(command, env) == command
        assert command_slots.scoped_command(command, env) == command
        # The check runs once per process, not once per command.
        assert len(created) == 1
    finally:
        command_slots._user_bus_reachable.cache_clear()


def test_commands_skip_the_scope_when_nothing_listens_on_the_bus(tmp_path: Path) -> None:
    command_slots._user_bus_reachable.cache_clear()
    command = ["bash", "-c", "echo ready"]
    env = {command_slots.SLICE_ENV: command_slots.SLICE, "XDG_RUNTIME_DIR": str(tmp_path)}
    try:
        assert command_slots.scoped_command(command, env) == command
    finally:
        command_slots._user_bus_reachable.cache_clear()


def test_user_bus_socket_follows_the_session_address() -> None:
    socket_for = command_slots.user_bus_socket
    assert socket_for({"DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/7/bus"}) == (
        "/run/user/7/bus"
    )
    assert socket_for({"DBUS_SESSION_BUS_ADDRESS": "unix:abstract=/tmp/dbus-x,guid=1"}) == (
        "\0/tmp/dbus-x"
    )
    assert socket_for(
        {"DBUS_SESSION_BUS_ADDRESS": "tcp:host=h;unix:path=/a%20b/bus", "XDG_RUNTIME_DIR": "/x"}
    ) == ("/a b/bus")
    assert socket_for({"XDG_RUNTIME_DIR": "/run/user/9"}) == "/run/user/9/bus"
    assert socket_for({}) == f"/run/user/{os.getuid()}/bus"


def test_sandboxed_workflow_step_runs_without_a_systemd_scope(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from gofer.rattish.run_service import new_run_id
    from gofer.rattish.trigger_service import TriggerRun, run_in_process
    from gofer.rattish.workspaces import create_registered_workflow

    # A systemd-run that can't reach the user bus, as inside a sandboxed turn.
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    systemd_run = fake_bin / "systemd-run"
    systemd_run.write_text("#!/bin/sh\necho 'Failed to connect to user bus' >&2\nexit 1\n")
    systemd_run.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv(command_slots.SLICE_ENV, command_slots.SLICE)
    monkeypatch.setenv(command_slots.SANDBOX_ENV, "1")

    project = tmp_path / "project"
    project.mkdir()
    data_dir = tmp_path / "app-data"
    registered = create_registered_workflow(project, "Sandboxed step", registry_dir=data_dir)
    registered.entrypoint.write_text(
        "Rattish: 1\n\nWorkflow:\n  name: Sandboxed step\n\n"
        'Node say:\n  type: bash-command\n  command: "printf ready"\n',
        encoding="utf-8",
    )
    result = run_in_process(
        TriggerRun(
            source=registered.entrypoint,
            workflow_id=registered.workflow_id,
            inputs={},
            events=[],
            data_dir=data_dir,
            run_id=new_run_id(),
            cancel_event=threading.Event(),
        )
    )
    assert result.ok, result.document.get("error")
    [step] = result.document["runs"]
    assert (step["node_id"], step["outcome"]) == ("say", "success")
    assert step["output"]["stdout"] == "ready"


def test_claude_settings_register_the_hook(tmp_path: Path) -> None:
    cli = tmp_path / ".gofer-trusted-bin" / "Raticode"
    settings = json.loads(command_slots.claude_settings(cli))
    (entry,) = settings["hooks"]["PreToolUse"]
    assert entry["matcher"] == "Bash"
    assert entry["hooks"][0]["command"] == command_slots.hook_command(cli)


def test_the_hook_is_never_a_file_an_agent_could_rewrite(tmp_path: Path) -> None:
    """Claude Code runs hooks outside its sandbox; Codex turns can write the data folder."""
    root = tmp_path / "data" / "command-slots"
    old = root / "hooks" / "claude-pre-tool-use"
    old.parent.mkdir(parents=True)
    old.write_text("#!/bin/sh\necho planted\n")
    install(root, tmp_path / "gof", "")
    assert not old.exists()
    cli = tmp_path / ".gofer-trusted-bin" / "Raticode"
    command = command_slots.hook_command(cli)
    assert str(cli) in command and str(root) not in command


def test_last_activity_reads_the_heartbeat(tmp_path: Path) -> None:
    assert command_slots.last_activity(tmp_path, "thread") is None
    path = command_slots.activity_path(tmp_path, "thread")
    path.parent.mkdir(parents=True)
    with command_slots.heartbeat(str(path)):
        pass
    assert abs((command_slots.last_activity(tmp_path, "thread") or 0) - time.time()) < 5


def test_a_quick_command_reports_activity_before_the_heartbeat_thread_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = command_slots.activity_path(tmp_path, "thread")
    path.parent.mkdir(parents=True)
    release = threading.Event()

    class SlowThread(threading.Thread):
        # A busy computer can schedule the heartbeat thread after the command ends.
        def run(self) -> None:
            release.wait(5)
            super().run()

    monkeypatch.setattr(command_slots.threading, "Thread", SlowThread)
    try:
        with command_slots.heartbeat(str(path)):
            assert command_slots.last_activity(tmp_path, "thread") is not None
            release.set()
    finally:
        release.set()
    assert abs((command_slots.last_activity(tmp_path, "thread") or 0) - time.time()) < 5


# Memory safeguards -------------------------------------------------------------


def test_nearly_full_swap_holds_new_slots_while_others_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_settings(tmp_path, SlotSettings(test=2, build=2))
    monkeypatch.setattr(command_slots, "memory_pressure", lambda: 0.0)
    monkeypatch.setattr(command_slots, "memory_available_bytes", lambda: 8 * 1024**3)
    swap = [0.86]
    monkeypatch.setattr(command_slots, "swap_used_share", lambda: swap[0])
    # Free memory looks fine, but swap (often compressed RAM) is nearly full.
    build = acquire(tmp_path, "build", command="tsc", label="", notify=print)
    assert build is not None
    messages: list[str] = []

    def sleep(_seconds: float) -> None:
        swap[0] = 0.5

    test = acquire(
        tmp_path, "test", command="pytest", label="", notify=messages.append, sleep=sleep
    )
    assert test is not None
    assert "swap is 86% full" in messages[0]
    build.release()
    test.release()


def test_swap_share_reads_meminfo(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemTotal: 100 kB\nSwapTotal: 1000 kB\nSwapFree: 250 kB\n")
    real_open = open
    monkeypatch.setattr(
        "builtins.open",
        lambda path, *a, **k: real_open(meminfo if path == "/proc/meminfo" else path, *a, **k),
    )
    assert command_slots.swap_used_share() == pytest.approx(0.75)
    meminfo.write_text("MemTotal: 100 kB\nSwapTotal: 0 kB\nSwapFree: 0 kB\n")
    assert command_slots.swap_used_share() is None


def test_each_queued_command_gets_its_own_scope_with_a_backstop() -> None:
    limit = command_slots.command_memory_limit(total=32 * 1024**3)
    assert limit == int(32 * 1024**3 * command_slots.COMMAND_MEMORY_SHARE)
    argv = command_slots.command_scope(["npm", "test"], "raticode-cmd-1-2", limit)
    assert argv[:5] == ["systemd-run", "--user", "--scope", "--quiet", "--collect"]
    assert "--unit=raticode-cmd-1-2" in argv and f"--slice={command_slots.SLICE}" in argv
    backstop = int(argv[argv.index("-p") + 1].removeprefix("MemoryMax="))
    # The kernel's limit sits above Raticode's own, so Raticode normally stops it first.
    assert limit < backstop <= int(32 * 1024**3 * command_slots.COMMAND_BACKSTOP_SHARE) + 1
    assert argv[-3:] == ["--", "npm", "test"]


def test_run_caps_commands_only_inside_raticodes_slice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_memory_pressure(monkeypatch)
    calls: list[tuple[int | None, bool]] = []

    def run_child(argv, env, *, limit=None, scoped=True, notify=None):
        calls.append((limit, scoped))
        return 0

    monkeypatch.setattr(command_slots, "_run_child", run_child)
    monkeypatch.setattr(command_slots, "memory_total_bytes", lambda: 16 * 1024**3)
    # This computer's own bus may be out of reach (a sandboxed test run); stand in for one.
    monkeypatch.setattr(command_slots, "_user_bus_reachable", lambda path: True)
    monkeypatch.setenv(command_slots.ROOT_ENV, str(tmp_path))
    monkeypatch.delenv(command_slots.HELD_ENV, raising=False)
    monkeypatch.delenv(command_slots.SLICE_ENV, raising=False)
    monkeypatch.setattr(os, "nice", lambda _n: 0)
    assert command_slots.run("test", ["pytest"]) == 0
    monkeypatch.setenv(command_slots.SLICE_ENV, command_slots.SLICE)
    assert command_slots.run("test", ["pytest"]) == 0
    assert calls == [(None, False), (int(16 * 1024**3 * command_slots.COMMAND_MEMORY_SHARE), True)]


def test_a_queued_command_runs_without_its_own_scope_when_the_user_bus_is_out_of_reach(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # systemd-run --user can't start a scope then, and the command would never run.
    _no_memory_pressure(monkeypatch)
    calls: list[tuple[int | None, bool]] = []

    def run_child(argv, env, *, limit=None, scoped=True, notify=None):
        calls.append((limit, scoped))
        return 0

    monkeypatch.setattr(command_slots, "_run_child", run_child)
    monkeypatch.setattr(command_slots, "memory_total_bytes", lambda: 16 * 1024**3)
    monkeypatch.setattr(command_slots, "_user_bus_reachable", lambda path: False)
    monkeypatch.setenv(command_slots.ROOT_ENV, str(tmp_path))
    monkeypatch.delenv(command_slots.HELD_ENV, raising=False)
    monkeypatch.setenv(command_slots.SLICE_ENV, command_slots.SLICE)
    monkeypatch.delenv(command_slots.SANDBOX_ENV, raising=False)
    monkeypatch.setattr(os, "nice", lambda _n: 0)
    assert command_slots.run("test", ["pytest"]) == 0
    # The command is still capped: Raticode measures its process tree instead.
    assert calls == [(int(16 * 1024**3 * command_slots.COMMAND_MEMORY_SHARE), False)]


def test_command_watch_stops_a_runaway_command_itself_and_says_why() -> None:
    used = [100]
    sent: list[int] = []

    def stop(signum: int) -> int:
        sent.append(signum)
        return 1

    messages: list[str] = []
    now = [0.0]
    watch = command_slots.CommandWatch(
        lambda: used[0],
        stop,
        2 * 1024**3,
        notify=messages.append,
        command="node --test src/pages/App.test.mjs",
        grace_seconds=5,
        clock=lambda: now[0],
    )
    assert watch.check() is False and not sent
    used[0] = 3 * 1024**3
    assert watch.check() is True
    assert sent == [signal.SIGTERM]
    assert messages == [
        "Raticode stopped node --test src/pages/App.test.mjs: it used 3.0 GB of memory and "
        "swap, over the 2.0 GB one test, build or browser run may use. Other work on this "
        "computer was not affected. Look for a leak or an endless loop in what it runs, or "
        "run fewer tests at once."
    ]
    now[0] = 4.0
    watch.check()
    assert sent == [signal.SIGTERM]
    now[0] = 5.0
    watch.check()
    watch.check()
    # One SIGKILL after the grace period, and the message only once.
    assert sent == [signal.SIGTERM, signal.SIGKILL]
    assert len(messages) == 1


def test_command_watch_ignores_unknown_usage() -> None:
    sent: list[int] = []

    def stop(signum: int) -> int:
        sent.append(signum)
        return 0

    watch = command_slots.CommandWatch(lambda: None, stop, 1, notify=print, command="x")
    assert watch.check() is False and not sent


def test_cgroup_usage_counts_memory_and_swap(tmp_path: Path) -> None:
    (tmp_path / "memory.current").write_text("300\n")
    (tmp_path / "memory.swap.current").write_text("200\n")
    assert command_slots.cgroup_usage(tmp_path) == 500
    (tmp_path / "memory.swap.current").unlink()
    assert command_slots.cgroup_usage(tmp_path) == 300


def test_scope_cgroup_waits_for_the_named_unit(tmp_path: Path) -> None:
    (tmp_path / "42").mkdir()
    cgroup = tmp_path / "42" / "cgroup"
    cgroup.write_text("0::/user.slice/user-1000.slice/user@1000.service/app.slice/x.scope\n")
    assert command_slots._scope_cgroup(42, "raticode-cmd-1.scope", tmp_path) is None
    cgroup.write_text(
        "0::/user.slice/user-1000.slice/user@1000.service/raticode.slice/raticode-cmd-1.scope\n"
    )
    assert command_slots._scope_cgroup(42, "raticode-cmd-1.scope", tmp_path) == Path(
        "/sys/fs/cgroup/user.slice/user-1000.slice/user@1000.service/raticode.slice/"
        "raticode-cmd-1.scope"
    )


def test_slice_cgroup_is_found_under_the_user_manager(tmp_path: Path) -> None:
    own = tmp_path / "cgroup"
    own.write_text("0::/user.slice/user-1000.slice/user@1000.service/app.slice/app-k.scope\n")
    assert command_slots.slice_cgroup(own) == Path(
        "/sys/fs/cgroup/user.slice/user-1000.slice/user@1000.service/raticode.slice"
    )
    own.write_text("0::/system.slice/gofer.service\n")
    assert command_slots.slice_cgroup(own) is None


def _scope(root: Path, name: str, pids: list[int], used: int) -> None:
    scope = root / name
    scope.mkdir()
    (scope / "cgroup.procs").write_text("".join(f"{pid}\n" for pid in pids))
    (scope / "memory.current").write_text(f"{used}\n")
    (scope / "memory.swap.current").write_text("0\n")


def _process(proc: Path, pid: int, parent: int, comm: str) -> None:
    (proc / str(pid)).mkdir()
    (proc / str(pid) / "stat").write_text(f"{pid} ({comm}) S {parent} 1 1 0 -1\n")
    (proc / str(pid) / "comm").write_text(f"{comm}\n")


def test_leftovers_of_finished_turns_are_reclaimed_only_when_memory_is_short(
    tmp_path: Path,
) -> None:
    cgroup, proc = tmp_path / "slice", tmp_path / "proc"
    cgroup.mkdir()
    proc.mkdir()
    _process(proc, 876, 1, "systemd")
    _process(proc, 500, 1, "python3")  # Raticode's backend
    # A running turn: its provider's parent is the backend. It is the biggest.
    _process(proc, 10, 500, "claude")
    _process(proc, 11, 10, "node")
    _scope(cgroup, "run-p10-i1.scope", [10, 11], 9 * 1024**3)
    # Gradle and Kotlin daemons whose turn ended: only the service manager is left.
    _process(proc, 20, 876, "java")
    _process(proc, 21, 876, "java")
    _scope(cgroup, "run-p19-i2.scope", [20, 21], 6 * 1024**3)
    # A smaller leftover browser.
    _process(proc, 30, 876, "chrome")
    _scope(cgroup, "run-p29-i3.scope", [30], 100 * 1024**2)
    scopes = {scope.name: scope.leftover for scope in command_slots.slice_scopes(cgroup, proc)}
    assert scopes == {"run-p10-i1.scope": False, "run-p19-i2.scope": True, "run-p29-i3.scope": True}

    stopped: list[str] = []
    logged: list[str] = []

    def stop(name: str) -> bool:
        stopped.append(name)
        return True

    assert command_slots.reclaim_leftovers(cgroup, reason=None, proc_root=proc, stop=stop) is None
    assert stopped == []
    name = command_slots.reclaim_leftovers(
        cgroup, reason="swap is 92% full", proc_root=proc, stop=stop, log=logged.append
    )
    # One at a time, biggest leftover first; the running turn is never touched.
    assert name == stopped[0] == "run-p19-i2.scope"
    assert stopped == ["run-p19-i2.scope"]
    record = json.loads(logged[0].removeprefix("RATICODE_RECLAIMED "))
    assert record == {
        "unit": "run-p19-i2.scope",
        "bytes": 6 * 1024**3,
        "reason": "swap is 92% full",
    }


def test_a_leftover_daemon_with_children_of_its_own_is_reclaimed(tmp_path: Path) -> None:
    """A scope from 11 Nov 2026 kept 3 processes for 19 days while swap was full."""
    cgroup, proc = tmp_path / "slice", tmp_path / "proc"
    cgroup.mkdir()
    proc.mkdir()
    _process(proc, 876, 1, "systemd")
    _process(proc, 500, 1, "python3")  # Raticode's backend
    # A browser an agent left running, with tabs it started itself.
    _process(proc, 40, 876, "chrome")
    _process(proc, 41, 40, "chrome")
    _process(proc, 42, 41, "chrome")
    _scope(cgroup, "run-p39-i4.scope", [40, 41, 42], 220 * 1024**2)
    # A running turn whose provider started a child: still not left over.
    _process(proc, 10, 500, "claude")
    _process(proc, 11, 10, "node")
    _scope(cgroup, "run-p9-i5.scope", [10, 11], 1024**3)
    # A process whose parent can't be read is never judged left over.
    _scope(cgroup, "run-p59-i6.scope", [60], 1024**2)
    scopes = {scope.name: scope.leftover for scope in command_slots.slice_scopes(cgroup, proc)}
    assert scopes == {
        "run-p39-i4.scope": True,
        "run-p59-i6.scope": False,
        "run-p9-i5.scope": False,
    }
    stopped: list[str] = []

    def stop(unit: str) -> bool:
        stopped.append(unit)
        return True

    name = command_slots.reclaim_leftovers(
        cgroup, reason="swap is 100% full", proc_root=proc, stop=stop, log=lambda line: None
    )
    assert name == "run-p39-i4.scope" and stopped == [name]


def test_memory_is_critical_on_low_free_memory_or_nearly_full_swap() -> None:
    total = 32 * 1024**3
    assert command_slots.memory_critical(available=16 * 1024**3, total=total, swap=0.3) is None
    assert command_slots.memory_critical(available=2 * 1024**3, total=total, swap=0.3) == (
        "only 2.0 GB of memory is free"
    )
    assert command_slots.memory_critical(available=16 * 1024**3, total=total, swap=0.95) == (
        "swap is 95% full"
    )


def test_a_reclaim_is_a_readable_warning_in_the_backend_log(tmp_path: Path, caplog) -> None:
    import logging as std_logging

    cgroup, proc = tmp_path / "slice", tmp_path / "proc"
    cgroup.mkdir()
    proc.mkdir()
    _process(proc, 876, 1, "systemd")
    _process(proc, 20, 876, "java")  # A leftover whose turn ended.
    _scope(cgroup, "run-p19-i2.scope", [20], 2 * 1024**3)
    caplog.set_level(std_logging.DEBUG, logger="gofer")
    name = command_slots.reclaim_leftovers(
        cgroup, reason="swap is 92% full", proc_root=proc, stop=lambda unit: True
    )
    assert name == "run-p19-i2.scope"
    [record] = [r for r in caplog.records if r.name == "gofer.core.command_slots"]
    assert record.levelno == std_logging.WARNING
    assert record.getMessage() == (
        "Memory is running out (swap is 92% full): stopped leftover run-p19-i2.scope, "
        "which used 2048 MB"
    )


def test_unreadable_resource_limits_warn_once_and_a_missing_file_is_quiet(
    tmp_path: Path, caplog
) -> None:
    import logging as std_logging

    from gofer.core.command_slots import SlotSettings, read_settings

    caplog.set_level(std_logging.DEBUG, logger="gofer")
    assert read_settings(tmp_path) == SlotSettings()
    (tmp_path / "config.json").write_text("{not json", encoding="utf-8")
    for _ in range(3):
        assert read_settings(tmp_path) == SlotSettings()
    warnings = [r.getMessage() for r in caplog.records if r.levelno == std_logging.WARNING]
    assert len(warnings) == 1
    assert warnings[0].startswith("Ignoring unreadable resource limits in")


# Commands that can't get a scope of their own --------------------------------------


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux process namespaces")
def test_a_queued_command_runs_inside_a_process_namespace_of_its_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Raticode's credential mask starts unsandboxed provider CLIs in a process namespace
    # of their own. The user bus still connects there, but systemd-run fails ("Failed to
    # connect to user scope bus via local transport: No data available"), so every
    # queued test or build failed before it started.
    import socket

    skip_without_unix_sockets()
    _no_memory_pressure(monkeypatch)
    # A socket path is at most 108 bytes; one relative to the working folder isn't.
    monkeypatch.chdir(tmp_path)
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind("bus")
    listener.listen()
    monkeypatch.setattr(command_slots, "inside_own_process_namespace", lambda *a: True)
    monkeypatch.setenv(command_slots.ROOT_ENV, str(tmp_path / "slots"))
    monkeypatch.setenv(command_slots.SLICE_ENV, command_slots.SLICE)
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=bus")
    monkeypatch.delenv(command_slots.HELD_ENV, raising=False)
    monkeypatch.delenv(command_slots.SANDBOX_ENV, raising=False)
    marker = tmp_path / "ran"
    command_slots._user_bus_reachable.cache_clear()
    try:
        code = command_slots.run(
            "test", [sys.executable, "-c", f"open({str(marker)!r}, 'w').close()"]
        )
    finally:
        listener.close()
        command_slots._user_bus_reachable.cache_clear()
    assert code == 0
    assert marker.exists()


def test_process_namespace_check_reads_who_owns_process_one(tmp_path: Path) -> None:
    (tmp_path / "1").mkdir()
    # Inside a sandbox this account started, process 1 is its own.
    assert command_slots.inside_own_process_namespace(tmp_path) is (os.getuid() != 0)
    # Unreadable counts as inside: Raticode then never asks systemd for a scope.
    assert command_slots.inside_own_process_namespace(tmp_path / "missing") is True


def _proc_entry(root: Path, pid: int, parent: int, name: str, **files: str) -> None:
    folder = root / str(pid)
    folder.mkdir()
    (folder / "stat").write_text(f"{pid} ({name}) S {parent} {pid} {pid} 0 -1\n")
    for file, text in files.items():
        (folder / file).write_text(text)


def test_process_tree_usage_adds_up_a_command_and_everything_below_it(tmp_path: Path) -> None:
    _proc_entry(tmp_path, 10, 1, "sh", smaps_rollup="Rss: 900 kB\nPss: 100 kB\nSwapPss: 50 kB\n")
    # A name with ") " in it must not confuse the parent field.
    _proc_entry(tmp_path, 11, 10, "odd) S 99", status="VmRSS:\t20 kB\nVmSwap:\t5 kB\n")
    _proc_entry(tmp_path, 12, 11, "node", smaps_rollup="Pss: 1 kB\n")
    _proc_entry(tmp_path, 13, 1, "other", smaps_rollup="Pss: 4000 kB\n")
    assert command_slots.process_tree(10, tmp_path) == [10, 11, 12]
    assert command_slots.process_tree_usage(10, tmp_path) == (150 + 25 + 1) * 1024
    assert command_slots.process_tree_usage(11, tmp_path) == 26 * 1024
    assert command_slots.process_tree_usage(99, tmp_path) is None


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")
def test_a_command_without_its_own_scope_is_stopped_with_everything_it_started(
    tmp_path: Path,
) -> None:
    # In a sandboxed or masked turn the command has no scope to measure. Without a
    # watch on its processes, a runaway test grew the whole turn until the kernel's
    # limit on Raticode's slice pushed the desktop into swap.
    pid_file = tmp_path / "child.pid"
    script = f"sleep 60 & echo $! > {shlex.quote(str(pid_file))}; wait"
    messages: list[str] = []
    started = time.monotonic()
    code = command_slots._run_child(
        ["sh", "-c", script],
        dict(os.environ),
        limit=1,
        scoped=False,
        notify=messages.append,
        watch_seconds=1.0,
    )
    assert time.monotonic() - started < 30
    assert code == 128 + signal.SIGTERM
    assert "Raticode stopped" in messages[0]
    child = int(pid_file.read_text())
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            state = Path(f"/proc/{child}/stat").read_text().rsplit(")", 1)[1].split()[0]
        except OSError:
            break
        if state == "Z":
            break
        time.sleep(0.05)
    else:
        pytest.fail("the command's own child kept running")
