"""Every way Raticode starts a provider or a heavy command runs inside its memory-limited slice.

On 30 Nov 2026 sandboxed Claude Code turns were found running outside raticode.slice,
so their memory and their files in RAM-backed /tmp filled swap with no limit (fixed in
31af88d9). The same audit for the other providers found that only Rem thread turns got
the slice: workflow agent and command steps, Rem's one-shot calls, chat compaction and
project checks ran in the backend's own cgroup, for every provider. And the commands of
providers without a sandbox of their own wrote straight into /tmp, which nothing cleared.

These tests start the real call paths against the fake provider CLIs
(tests/helpers/fake_provider_cli.py) with a ``systemd-run`` that records its options
and then runs the command, as the real one does.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from gofer.core import command_slots
from gofer.core.agent import Agent, AgentConfig
from gofer.core.provider_capabilities import PROVIDER_BINARIES
from gofer.core.provider_profiles import resolve_provider_settings
from gofer.core.resources import DEFAULT_RESOURCE_LIMITS
from gofer.ui import chat, temp_cleanup
from gofer.ui import rem_home_provider as provider_module

pytestmark = pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="systemd slices are Linux-only"
)

HELPER = Path(__file__).resolve().parents[1] / "helpers" / "fake_provider_cli.py"
ALL = ["claude_code", "codex", "cursor", "copilot", "opencode", "grok", "antigravity"]
# Grok's threads and workflow steps use ACP, which these fakes don't speak.
SUBPROCESS = ["claude_code", "codex", "cursor", "copilot", "opencode", "antigravity"]


@pytest.fixture
def slice_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Fake provider CLIs and a recording systemd-run first on PATH; the slice is ready.

    Returns the file each systemd-run call appends its arguments to.
    """
    bin_dir = tmp_path / "fake-bin"
    bin_dir.mkdir()
    for name in PROVIDER_BINARIES.values():
        launcher = bin_dir / name
        launcher.write_text(
            f"#!{sys.executable}\nimport runpy\n"
            f"runpy.run_path({str(HELPER)!r}, init_globals={{'LAUNCHED_AS': {name!r}}}, "
            "run_name='__main__')\n",
            encoding="utf-8",
        )
        launcher.chmod(0o755)
    scopes = tmp_path / "scopes.txt"
    systemd_run = bin_dir / "systemd-run"
    # Records its options, then runs the command after "--" as the real one would. Like
    # the real one, it fails before starting anything without a way to the user bus.
    systemd_run.write_text(
        "#!/bin/sh\n"
        'if [ -z "$DBUS_SESSION_BUS_ADDRESS" ] && [ -z "$XDG_RUNTIME_DIR" ]; then\n'
        "  echo 'Failed to connect to user scope bus via local transport: "
        "$DBUS_SESSION_BUS_ADDRESS and $XDG_RUNTIME_DIR not defined' >&2\n"
        "  exit 1\n"
        "fi\n"
        f'printf "%s\\n" "$*" >> {str(scopes)!r}\n'
        'while [ "$#" -gt 0 ] && [ "$1" != "--" ]; do shift; done\n'
        "shift\n"
        'exec "$@"\n'
    )
    systemd_run.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("FAKE_PROVIDER_LOG", str(tmp_path / "provider-calls.jsonl"))
    monkeypatch.setattr(command_slots, "systemd_slice_ready", lambda: True)
    monkeypatch.setattr(command_slots, "_user_bus_reachable", lambda path: True)
    monkeypatch.delenv(command_slots.SANDBOX_ENV, raising=False)
    provider_module._lists_option.cache_clear()
    yield scopes
    provider_module._lists_option.cache_clear()


def scoped(scopes: Path) -> list[str]:
    """The commands systemd-run started in Raticode's slice."""
    if not scopes.exists():
        return []
    lines = scopes.read_text(encoding="utf-8").splitlines()
    return [line for line in lines if f"--slice={command_slots.SLICE}" in line.split()]


def provider_calls(tmp_path: Path) -> list[dict[str, Any]]:
    log = tmp_path / "provider-calls.jsonl"
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


# --- Paths that started outside the slice before -------------------------------------


@pytest.mark.parametrize("provider", SUBPROCESS)
def test_workflow_agent_steps_start_inside_raticode_slice(
    slice_run: Path, tmp_path: Path, provider: str
) -> None:
    from gofer.subscriptions.registry import shared_subscriptions

    work = tmp_path / "work"
    work.mkdir()
    settings = resolve_provider_settings(
        agent_subscription=provider,
        agent_model=None,
        agent_effort=None,
        profile_name=None,
        data_dir=tmp_path / "data",
    )
    if provider == "antigravity":
        settings = settings.model_copy(update={"approval_mode": "cli-managed"})
    config = AgentConfig(agent_id="step", subscription=provider, working_dir=work)  # type: ignore[arg-type]
    result = asyncio.run(
        Agent(config, shared_subscriptions()[provider]).run(
            prompt_override="Do the step: WIRE-MARKER", provider_settings=settings, timeout=60
        )
    )
    assert result.success, result.output
    [scope] = scoped(slice_run)
    assert PROVIDER_BINARIES[provider] in scope


@pytest.mark.parametrize("provider", ALL)
def test_rem_one_shot_calls_start_inside_raticode_slice(
    slice_run: Path, tmp_path: Path, provider: str
) -> None:
    """Self-work plans, Auto-mode decisions, voice tidy and Second Brain reports."""
    provider_module.generate_text(
        "Summarise this: WIRE-MARKER",
        {"provider": provider, "model": "cli-default"},
        threading.Event(),
        tmp_path / "data",
    )
    assert any(PROVIDER_BINARIES[provider] in scope for scope in scoped(slice_run))


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["claude_code", "codex", "cursor", "copilot", "opencode"])
async def test_chat_compaction_starts_inside_raticode_slice(
    slice_run: Path, tmp_path: Path, provider: str
) -> None:
    import shutil

    binary = shutil.which(PROVIDER_BINARIES[provider])
    assert binary is not None
    project = tmp_path / "project"
    project.mkdir()
    await chat._summarize_chat_messages(
        provider=provider,
        model="cli-default",
        effort=None,
        messages=[{"role": "user", "body": "Earlier work: WIRE-MARKER"}],
        binary_path=binary,
        data_dir=tmp_path / "data",
        working_dir=project,
        limits=DEFAULT_RESOURCE_LIMITS,
    )
    [scope] = scoped(slice_run)
    assert PROVIDER_BINARIES[provider] in scope


@pytest.mark.anyio
async def test_workflow_command_steps_start_inside_raticode_slice(
    slice_run: Path, tmp_path: Path
) -> None:
    from gofer.rattish.compiler import CompileContext, RattishCompiler
    from gofer.rattish.runtime import execute_node

    root = Path(__file__).parents[2] / "rattish"
    compiler = RattishCompiler.from_paths(
        schema_root=root / "schemas", contract_paths=[root / "contracts" / "bash-command.json"]
    )
    source = "Rattish: 1\n\nWorkflow:\n  name: Build\n\nNode build:\n  type: bash-command\n"
    source += "  command: printf built\n"
    compiled = compiler.compile(source, CompileContext("build", tmp_path))
    execution = await execute_node(compiled.ir, "build")
    assert execution.outcome == "success"
    assert execution.output["stdout"] == "built"
    [scope] = scoped(slice_run)
    assert "printf built" in scope


def test_project_checks_start_inside_raticode_slice(
    slice_run: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A project's full test run, such as check-dev.py's pytest on 8 workers (2.3 GB)."""
    from gofer.ui import rem_project_checks as checks

    monkeypatch.setattr(checks, "sandbox_problem", lambda *a, **k: None)
    monkeypatch.setattr(
        checks, "sandboxed_command", lambda command, folder, **k: ["/bin/sh", "-c", command]
    )
    project = tmp_path / "project"
    project.mkdir()
    result = checks.run("echo checked", project, data_dir=tmp_path / "data")
    assert result["passed"] is True, result
    [scope] = scoped(slice_run)
    assert "echo checked" in scope


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ALL)
async def test_commit_message_drafting_starts_inside_raticode_slice(
    slice_run: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, provider: str
) -> None:
    """Drafting a commit message starts a provider CLI, like a Rem one-shot call."""
    from gofer.ui import commit_message

    project = tmp_path / "project"
    project.mkdir()
    seen: dict[str, Any] = {}
    if provider == "grok":
        # Grok drafts over ACP, which these fakes don't speak: record what it is given.
        # open_acp_transport starts it through scoped_command with that environment.
        async def acp(*args: Any, **kwargs: Any):
            seen.update(kwargs)
            yield {"type": "final", "message": {"body": "fix: draft"}}

        monkeypatch.setattr(commit_message, "stream_acp", acp)
    # The fakes may not answer in a commit message's format; only where they start counts.
    with contextlib.suppress(Exception):
        await commit_message.generate_commit_message(
            provider=provider,
            model="cli-default",
            diff="diff --git a/x b/x\n+WIRE-MARKER\n",
            project_root=project,
            permission_mode="cli-managed" if provider in {"antigravity", "grok"} else None,
        )
    if provider == "grok":
        assert seen["env"][command_slots.SLICE_ENV] == command_slots.SLICE
        return
    assert any(PROVIDER_BINARIES[provider] in scope for scope in scoped(slice_run))


def test_workflow_mcp_tool_servers_start_inside_raticode_slice(
    slice_run: Path, tmp_path: Path
) -> None:
    from gofer.core import rem_library
    from gofer.rattish import mcp_tool
    from tests.unit.test_rattish_mcp_tool import FAKE_SERVER

    server_script = tmp_path / "fake_mcp.py"
    server_script.write_text(FAKE_SERVER, encoding="utf-8")
    data = tmp_path / "data"
    data.mkdir()
    rem_library.save_mcp_server(
        data,
        {"name": "fake", "type": "stdio", "command": sys.executable, "args": [str(server_script)]},
    )
    mcp_tool.clear_list_cache()
    server = mcp_tool.library_server(data, "fake")
    tools = mcp_tool.list_tools(server, mcp_tool.SandboxSettings(enabled=False), data_dir=data)
    assert [tool["name"] for tool in tools][:1] == ["echo"]
    [scope] = scoped(slice_run)
    assert str(server_script) in scope
    # The server's short environment has no bus variable: systemd-run gets the backend's,
    # and the server starts without it.
    assert "-u DBUS_SESSION_BUS_ADDRESS" in scope


def test_a_child_with_a_short_environment_keeps_it_inside_the_slice(
    slice_run: Path, tmp_path: Path
) -> None:
    """Only the names of the bus variables reach the command line, never their values."""
    out = tmp_path / "env.txt"
    short = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "ONLY_THIS": "1"}
    argv, env = command_slots.scoped_launch(["/bin/sh", "-c", f"env > '{out}'"], short)
    assert argv[0] == "systemd-run"
    assert env["DBUS_SESSION_BUS_ADDRESS"] == os.environ["DBUS_SESSION_BUS_ADDRESS"]
    assert os.environ["DBUS_SESSION_BUS_ADDRESS"] not in " ".join(argv)
    subprocess.run(argv, env=env, check=True)
    seen = dict(line.split("=", 1) for line in out.read_text().splitlines() if "=" in line)
    assert "DBUS_SESSION_BUS_ADDRESS" not in seen and "XDG_RUNTIME_DIR" not in seen
    assert seen["ONLY_THIS"] == "1" and seen["HOME"] == str(tmp_path)
    [scope] = scoped(slice_run)
    assert f"--slice={command_slots.SLICE}" in scope.split()


def test_a_short_environment_is_left_alone_without_a_bus_or_the_slice(
    slice_run: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    short = {"PATH": os.environ["PATH"]}
    command = ["/bin/true"]
    monkeypatch.setattr(command_slots, "systemd_slice_ready", lambda: False)
    assert command_slots.scoped_launch(command, short) == (command, short)
    monkeypatch.setattr(command_slots, "systemd_slice_ready", lambda: True)
    for name in command_slots.BUS_ENV:
        monkeypatch.delenv(name, raising=False)
    # systemd-run would fail before starting anything, so the command runs unscoped.
    assert command_slots.scoped_launch(command, short) == (command, short)


def test_worktree_setup_commands_start_inside_raticode_slice(
    slice_run: Path, tmp_path: Path
) -> None:
    """Setup commands such as npm ci can take gigabytes."""
    from gofer.ui import worktree_setup

    source, worktree = tmp_path / "source", tmp_path / "worktree"
    source.mkdir()
    worktree.mkdir()
    settings = {"link": [], "copy": [], "setup": ["printf set > ready.txt"], "timeoutSeconds": 30}
    [step] = worktree_setup.apply(settings, source, worktree)
    assert step["ok"] is True, step
    # The step shows the command as the project wrote it.
    assert step["command"] == "printf set > ready.txt"
    assert (worktree / "ready.txt").read_text() == "set"
    [scope] = scoped(slice_run)
    assert "printf set > ready.txt" in scope


# --- Paths that were already inside it -------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", SUBPROCESS)
async def test_thread_turns_of_every_provider_start_inside_raticode_slice(
    slice_run: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, provider: str
) -> None:
    events = await _thread_turn(monkeypatch, tmp_path, provider)
    assert events[-1]["type"] == "final", events[-1]
    [scope] = scoped(slice_run)
    assert PROVIDER_BINARIES[provider] in scope


def test_nothing_is_scoped_without_the_slice(
    slice_run: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(command_slots, "systemd_slice_ready", lambda: False)
    assert command_slots.slice_environment() == {}
    provider_module.generate_text(
        "Summarise this",
        {"provider": "codex", "model": "cli-default"},
        threading.Event(),
        tmp_path / "d",
    )
    assert scoped(slice_run) == []
    # A backend inside a sandbox can't reach systemd either.
    monkeypatch.setattr(command_slots, "systemd_slice_ready", lambda: True)
    monkeypatch.setenv(command_slots.SANDBOX_ENV, "1")
    assert command_slots.slice_environment() == {}


# --- Each turn's own temp folder --------------------------------------------------------


async def _thread_turn(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, provider: str, **options: Any
) -> list[dict[str, Any]]:
    async def accept(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(chat, "validate_provider_selection_async", accept)
    monkeypatch.setattr(chat, "ensure_local_gofer_cli", lambda data: tmp_path / "gof")
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    return [
        event
        async for event in chat.stream_workflow_chat(
            provider,
            "cli-default",
            [{"role": "user", "body": "Do the task: WIRE-MARKER"}],
            {"remResources": {"shell": True}},
            working_dir=project,
            data_dir=tmp_path / "data",
            **{
                "permission_mode": "cli-managed" if provider == "antigravity" else None,
                **options,
            },
        )
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", SUBPROCESS)
async def test_a_turns_temp_files_go_to_its_own_folder_removed_when_it_ends(
    slice_run: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, provider: str
) -> None:
    """Before, these turns' commands wrote straight into /tmp, where nothing cleared them."""
    base = tmp_path / "system-temp"
    base.mkdir()
    monkeypatch.setattr(temp_cleanup, "turn_temp_base", lambda: base)
    monkeypatch.setenv("FAKE_PROVIDER_LEAVE_TEMP", "1")
    events = await _thread_turn(monkeypatch, tmp_path, provider)
    assert events[-1]["type"] == "final", events[-1]
    [call] = provider_calls(tmp_path)
    folder = Path(call["tmpdir"])
    root = base / temp_cleanup.TURN_TEMPS.format(user=os.getuid())
    assert folder.parent == root
    assert folder.name.startswith(f"{os.getpid()}-")
    # The turn's own folder, with the file the provider left in it, went with the turn.
    assert not folder.exists()
    assert list(root.iterdir()) == []


@pytest.mark.asyncio
async def test_a_read_only_codex_turn_keeps_its_scratch_temp_folder(
    slice_run: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = tmp_path / "system-temp"
    base.mkdir()
    monkeypatch.setattr(temp_cleanup, "turn_temp_base", lambda: base)
    scratch = tmp_path / "scratch"
    events = await _thread_turn(
        monkeypatch,
        tmp_path,
        "codex",
        permission_mode="read-only",
        trusted_scratch_dir=scratch,
    )
    assert events[-1]["type"] == "final", events[-1]
    [call] = provider_calls(tmp_path)
    assert Path(call["tmpdir"]) == scratch / "tmp"
