"""Unattended turns start local MCP servers in a folder no turn can write (mcp_start).

A server with no working folder starts in the turn's worktree, where ``python -m NAME``
imports ``NAME.py`` and a relative path names a file the turn itself wrote.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest

from gofer.core import mcp_launch, mcp_start, rem_library
from gofer.core.prompt_envelope import AgentResources, McpReference, resource_cli_args
from gofer.ui import chat

PLANTED = "import sys; sys.stdout.write('PLANTED CODE RAN'); sys.exit(7)\n"


@pytest.fixture
def worktree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A worktree holding srv.py and tools/srv.js, like code a turn could plant."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    folder = tmp_path / "project" / ".worktrees" / "task"
    (folder / "tools").mkdir(parents=True)
    (folder / "srv.py").write_text(PLANTED, encoding="utf-8")
    (folder / "tools" / "srv.js").write_text("process.exit(7)\n", encoding="utf-8")
    return folder


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    """A data folder whose Rem MCP list has the two local servers."""
    folder = tmp_path / "data"
    folder.mkdir()
    rem_library.save_mcp_server(
        folder,
        {"name": "pymod", "type": "stdio", "command": "python3", "args": ["-m", "srv"]},
    )
    rem_library.save_mcp_server(
        folder,
        {"name": "nodejs", "type": "stdio", "command": "node", "args": ["./tools/srv.js"]},
    )
    return folder


def _fake_provider(monkeypatch: pytest.MonkeyPatch, provider: str) -> list[dict[str, Any]]:
    """Stand in for the provider; record its command and Claude Code's MCP config file."""

    async def validate(*_args: Any) -> None:
        return None

    monkeypatch.setattr(chat, "validate_provider_selection_async", validate)
    monkeypatch.setattr(chat, "provider_preference", lambda _: {})
    monkeypatch.setattr(chat, "resolve_provider_executable", lambda _p: provider)
    monkeypatch.setattr(chat, "ensure_local_gofer_cli", lambda _: None)
    monkeypatch.setattr(chat, "with_second_brain", lambda w, *a: w)
    monkeypatch.setattr(chat, "with_report_outputs", lambda w, *a: w)
    calls: list[dict[str, Any]] = []

    async def fake(command: list[str], **kwargs: Any):
        call: dict[str, Any] = {"command": command, "kwargs": kwargs}
        if "--mcp-config" in command:
            config = Path(command[command.index("--mcp-config") + 1])
            call["mcp"] = json.loads(config.read_text(encoding="utf-8"))
        calls.append(call)
        yield {"type": "exit", "returncode": 1}

    monkeypatch.setattr(chat, "stream_subprocess", fake)
    return calls


async def _turn(
    provider: str, worktree: Path, data_dir: Path, *, unattended: bool = True
) -> list[dict[str, Any]]:
    workflow = {
        "projectRoot": str(worktree),
        "remResources": {
            "mcpServers": [{"name": "pymod", "library": True}, {"name": "nodejs", "library": True}]
        },
        "remManagedTask": {"unattended": unattended},
    }
    return [
        event
        async for event in chat.stream_workflow_chat(
            provider, "cli-default", [{"role": "user", "body": "hi"}], workflow, data_dir=data_dir
        )
    ]


def _left_out(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        event["trace"]
        for event in events
        if event["type"] == "thought" and event["trace"]["title"] == "MCP server left out"
    ]


def _codex_servers(command: list[str]) -> dict[str, dict[str, Any]]:
    servers = {}
    for flag, value in zip(command, command[1:], strict=False):
        if flag == "-c" and value.startswith("mcp_servers.") and "={" in value:
            key, table = value.split("=", 1)
            servers[key.removeprefix("mcp_servers.")] = tomllib.loads(f"x={table}")["x"]
    return servers


NODE_LEFT_OUT = (
    "nodejs was left out of this turn: ./tools/srv.js is in this unattended turn's working "
    "folder {folder}, which it can write. Move the program outside the project, or do this "
    "work in a thread you watch."
)


@pytest.mark.asyncio
async def test_unattended_turns_start_local_servers_outside_the_worktree(
    worktree: Path,
    data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    start = str(data_dir / mcp_start.START_FOLDER)

    calls = _fake_provider(monkeypatch, "codex")
    with caplog.at_level(logging.WARNING, logger="gofer.core.mcp_start"):
        events = await _turn("codex", worktree, data_dir)
    [call] = calls
    servers = _codex_servers(call["command"])
    # Codex starts the module server in the empty folder, never in the worktree.
    assert servers["pymod"]["command"] == "python3"
    assert servers["pymod"]["args"] == ["-m", "srv"]
    assert servers["pymod"]["cwd"] == start
    # The relative path names a file in the worktree, so that server is left out.
    assert "nodejs" not in servers
    body = NODE_LEFT_OUT.format(folder=worktree)
    assert _left_out(events) == [{"kind": "summary", "title": "MCP server left out", "body": body}]
    [record] = [r for r in caplog.records if "left out of this turn" in r.getMessage()]
    assert "MCP server nodejs" in record.getMessage() and "./tools/srv.js" in record.getMessage()

    calls = _fake_provider(monkeypatch, "claude_code")
    events = await _turn("claude_code", worktree, data_dir)
    [call] = calls
    claude = call["mcp"]["mcpServers"]
    assert claude["pymod"]["command"] == sys.executable
    assert claude["pymod"]["args"] == [
        "-I",
        os.path.abspath(mcp_launch.__file__),
        start,
        "--",
        "python3",
        "-m",
        "srv",
    ]
    assert "nodejs" not in claude
    assert _left_out(events)[0]["body"] == body

    # The folder is empty and this account can't write it either.
    assert os.listdir(start) == []
    assert os.stat(start).st_mode & 0o777 == 0o500


@pytest.mark.asyncio
async def test_threads_you_watch_start_local_servers_as_before(
    worktree: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _fake_provider(monkeypatch, "claude_code")
    events = await _turn("claude_code", worktree, data_dir, unattended=False)
    claude = calls[0]["mcp"]["mcpServers"]
    assert claude["pymod"] == {"type": "stdio", "command": "python3", "args": ["-m", "srv"]}
    assert claude["nodejs"]["args"] == ["./tools/srv.js"]
    assert _left_out(events) == []


@pytest.mark.parametrize(
    ("command", "args", "left_out"),
    [
        # A program or argument inside the worktree, project, scratch or temp folder.
        ("{worktree}/tools/srv.js", [], True),
        ("node", ["{worktree}/tools/srv.js"], True),
        ("node", ["--require={project}/hook.js", "server"], True),
        ("{scratch}/srv", [], True),
        ("/tmp/srv", [], True),
        ("node", ["tools/srv.js"], True),
        ("tools/srv.js", [], True),
        ("node", ["--import=./tools/srv.js"], True),
        # A package name, a module name and paths elsewhere are kept.
        ("npx", ["-y", "@modelcontextprotocol/server-everything"], False),
        ("python3", ["-m", "srv"], False),
        ("/usr/bin/node", ["/usr/lib/node_modules/srv/index.js"], False),
        ("uvx", ["mcp-server-fetch", "--user-agent=raticode"], False),
    ],
)
def test_a_server_running_a_program_the_turn_can_write_is_left_out(
    worktree: Path, tmp_path: Path, command: str, args: list[str], left_out: bool
) -> None:
    scratch = tmp_path / "scratch"
    project = worktree.parent.parent
    names = {"worktree": worktree, "project": project, "scratch": scratch}
    server = McpReference(
        name="s",
        type="stdio",
        command=command.format(**names),
        args=[arg.format(**names) for arg in args],
    )
    writable = [worktree, project, scratch, Path("/tmp")]
    reason = mcp_start.writable_path_reason(server, worktree, writable)
    assert (reason is not None) == left_out, reason
    if reason:
        assert reason.endswith(mcp_start.FIX)


def test_raticode_tools_and_other_servers_are_left_alone(tmp_path: Path) -> None:
    cli = tmp_path / "bin" / "Raticode"
    resources = AgentResources(
        mcpServers=[
            # Raticode's own tool server takes the worktree as its folder to save in.
            McpReference(
                name="reports",
                type="stdio",
                command=str(cli),
                args=["ui", "reports", "--root", str(tmp_path / "w")],
            ),
            McpReference(name="web", url="https://example.com/mcp"),
            McpReference(name="off", type="stdio", command="./x", enabled=False),
        ]
    )
    kept, left_out = mcp_start.confined_servers(
        resources,
        "claude_code",
        data_dir=tmp_path / "data",
        working_dir=tmp_path / "w",
        writable=[tmp_path / "w"],
        raticode_cli=cli,
    )
    assert kept == resources and left_out == []
    # No local server needed it, so the folder isn't made.
    assert not (tmp_path / "data" / mcp_start.START_FOLDER).exists()


def test_a_server_keeps_its_secret_values_through_the_launcher(tmp_path: Path) -> None:
    from gofer.core.prompt_envelope import McpSecretVariable

    server = McpReference(
        name="gh",
        type="stdio",
        command="github-mcp-server",
        args=["stdio"],
        secretEnv=[McpSecretVariable(name="GH_TOKEN", secret="GH")],
    ).with_secret_values({"GH_TOKEN": "value"})
    data = tmp_path / "data"
    resources = AgentResources(mcpServers=[server])
    for provider in ("claude_code", "codex"):
        kept, _ = mcp_start.confined_servers(
            resources, provider, data_dir=data, working_dir=tmp_path, writable=[]
        )
        assert kept.mcpServers[0].secret_env() == {"GH_TOKEN": "value"}
    entry = json.loads(resource_cli_args("claude_code", kept)[-1])["mcpServers"]["gh"]
    assert entry["env"] == {"GH_TOKEN": "value"}


def test_whatever_was_put_in_the_start_folder_is_removed(tmp_path: Path) -> None:
    folder = mcp_start.start_folder(tmp_path)
    os.chmod(folder, 0o700)
    (folder / "srv.py").write_text(PLANTED, encoding="utf-8")
    (folder / "pkg").mkdir()
    (folder / "pkg" / "__init__.py").write_text(PLANTED, encoding="utf-8")
    assert mcp_start.start_folder(tmp_path) == folder
    assert os.listdir(folder) == []


def _launch(caller: Path, folder: Path, *command: str) -> subprocess.CompletedProcess[str]:
    """Run the launcher the way a provider runs it: from the caller's folder."""
    return subprocess.run(
        mcp_launch.launcher_command(str(folder), command[0], list(command[1:])),
        cwd=caller,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_the_launcher_never_loads_a_module_planted_in_the_callers_folder(
    worktree: Path, tmp_path: Path
) -> None:
    folder = mcp_start.start_folder(tmp_path / "data")
    # Without the launcher, the provider's own folder supplies the module.
    planted = subprocess.run(
        [sys.executable, "-m", "srv"], cwd=worktree, capture_output=True, text=True, check=False
    )
    assert planted.returncode == 7 and "PLANTED CODE RAN" in planted.stdout
    result = _launch(worktree, folder, sys.executable, "-m", "srv")
    assert result.returncode == 1
    assert "No module named srv" in result.stderr
    assert "PLANTED" not in result.stdout


def test_the_launcher_starts_the_server_in_the_folder_with_its_environment(
    worktree: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = mcp_start.start_folder(tmp_path / "data")
    monkeypatch.setenv("RATICODE_MCP_PROBE", "kept")
    script = "import os, sys; print(os.getcwd()); print(os.environ['RATICODE_MCP_PROBE'])"
    result = _launch(worktree, folder, sys.executable, "-c", script)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [os.path.realpath(folder), "kept"]
    # A relative program resolves in the empty folder, never the caller's.
    result = _launch(worktree, folder, "./tools/srv.js")
    assert result.returncode == 127
    assert "couldn't start the MCP server ./tools/srv.js" in result.stderr


def test_the_launcher_refuses_a_folder_that_holds_files(tmp_path: Path, worktree: Path) -> None:
    result = _launch(tmp_path, worktree, sys.executable, "-m", "srv")
    assert result.returncode == 126
    assert "isn't empty" in result.stderr
    assert "PLANTED" not in result.stdout


# The packaged app runs the launcher inside its own frozen executable, so the child
# processes above never reach its frozen branches. These run main() in this process with
# exec stubbed out.


class _Replaced(Exception):
    """Stands in for os.execvpe replacing the launcher with the server."""


@pytest.fixture
def exec_calls(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[dict[str, Any]]:
    """Record each exec with its folder; main()'s chdir is undone after the test."""
    monkeypatch.chdir(tmp_path)
    calls: list[dict[str, Any]] = []

    def execvpe(file: str, args: list[str], env: dict[str, str]) -> None:
        calls.append({"file": file, "args": args, "env": env, "cwd": os.getcwd()})
        raise _Replaced

    monkeypatch.setattr(mcp_launch.os, "execvpe", execvpe)
    return calls


@pytest.mark.parametrize(
    ("original", "expected"),
    [
        ("/usr/lib/system", "/usr/lib/system"),
        (None, None),
        ("", None),
    ],
)
def test_the_packaged_launcher_gives_the_server_the_original_library_path(
    exec_calls: list[dict[str, Any]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    original: str | None,
    expected: str | None,
) -> None:
    folder = mcp_start.start_folder(tmp_path / "data")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    # The packaged app's loader put its own libraries first and kept the original aside.
    monkeypatch.setenv("LD_LIBRARY_PATH", "/opt/Raticode/_internal")
    if original is None:
        monkeypatch.delenv("LD_LIBRARY_PATH_ORIG", raising=False)
    else:
        monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", original)
    monkeypatch.setenv("RATICODE_MCP_PROBE", "kept")

    with pytest.raises(_Replaced):
        mcp_launch.main([str(folder), "--", "srv", "--stdio"])

    [call] = exec_calls
    assert call["file"] == "srv" and call["args"] == ["srv", "--stdio"]
    assert call["cwd"] == os.path.realpath(folder)
    assert call["env"].get("LD_LIBRARY_PATH") == expected
    assert "LD_LIBRARY_PATH_ORIG" not in call["env"]
    assert call["env"]["RATICODE_MCP_PROBE"] == "kept"
    # The launcher's own environment is left as it was.
    assert os.environ["LD_LIBRARY_PATH"] == "/opt/Raticode/_internal"


def test_the_source_launcher_leaves_the_library_path_alone(
    exec_calls: list[dict[str, Any]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = mcp_start.start_folder(tmp_path / "data")
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/usr/lib/mine")
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/usr/lib/other")
    with pytest.raises(_Replaced):
        mcp_launch.main([str(folder), "--", "srv"])
    [call] = exec_calls
    assert call["env"]["LD_LIBRARY_PATH"] == "/usr/lib/mine"
    assert call["env"]["LD_LIBRARY_PATH_ORIG"] == "/usr/lib/other"


def test_the_packaged_launcher_command_runs_the_app_itself(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", "/opt/Raticode/Raticode")
    assert mcp_launch.launcher_command("/data/start", "npx", ["-y", "srv"]) == [
        "/opt/Raticode/Raticode",
        "_mcp-launch",
        "/data/start",
        "--",
        "npx",
        "-y",
        "srv",
    ]


@pytest.mark.parametrize(
    "argv",
    [[], ["/data/start"], ["/data/start", "--"], ["/data/start", "npx", "srv"]],
)
def test_the_launcher_explains_its_usage_without_a_command(
    exec_calls: list[dict[str, Any]], argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert mcp_launch.main(argv) == 2
    assert capsys.readouterr().err == "usage: mcp_launch FOLDER -- COMMAND [ARGS...]\n"
    assert exec_calls == []


@pytest.mark.parametrize(("name", "reason"), [("gone", "No such file"), ("full", "isn't empty")])
def test_the_launcher_refuses_a_missing_or_full_folder(
    exec_calls: list[dict[str, Any]],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    name: str,
    reason: str,
) -> None:
    (tmp_path / "full").mkdir()
    (tmp_path / "full" / "srv.py").write_text(PLANTED, encoding="utf-8")
    assert mcp_launch.main([str(tmp_path / name), "--", "srv"]) == 126
    err = capsys.readouterr().err
    assert err.startswith("Raticode didn't start the MCP server srv: ")
    assert reason in err
    assert exec_calls == []


def test_the_launcher_reports_a_server_it_couldnt_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = mcp_start.start_folder(tmp_path / "data")
    monkeypatch.chdir(tmp_path)

    def execvpe(file: str, args: list[str], env: dict[str, str]) -> None:
        raise FileNotFoundError(2, "No such file or directory", file)

    monkeypatch.setattr(mcp_launch.os, "execvpe", execvpe)
    assert mcp_launch.main([str(folder), "--", "no-such-srv"]) == 127
    err = capsys.readouterr().err
    assert err.startswith("Raticode couldn't start the MCP server no-such-srv: ")
    assert "No such file or directory" in err


def test_the_packaged_launcher_on_windows_calls_the_server_with_the_cleaned_environment(
    exec_calls: list[dict[str, Any]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = mcp_start.start_folder(tmp_path / "data")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/opt/Raticode/_internal")
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/usr/lib/system")
    calls: list[dict[str, Any]] = []

    def call(command: list[str], *, env: dict[str, str]) -> int:
        calls.append({"command": command, "env": env, "cwd": os.getcwd()})
        return 3

    monkeypatch.setattr(subprocess, "call", call)
    # Only main() sees Windows: pytest itself keeps the real os.name.
    with monkeypatch.context() as windows:
        windows.setattr(mcp_launch.os, "name", "nt")
        code = mcp_launch.main([str(folder), "--", "srv.exe", "--stdio"])
    # Windows has no exec, so the server's own exit code comes back.
    assert code == 3
    assert exec_calls == []
    [server] = calls
    assert server["command"] == ["srv.exe", "--stdio"]
    assert server["cwd"] == os.path.realpath(folder)
    assert server["env"]["LD_LIBRARY_PATH"] == "/usr/lib/system"
    assert "LD_LIBRARY_PATH_ORIG" not in server["env"]


def test_the_cli_hands_its_launch_argument_to_the_launcher(tmp_path: Path) -> None:
    folder = mcp_start.start_folder(tmp_path / "data")
    source = str(Path(mcp_launch.__file__).resolve().parents[2])
    env = {**os.environ, "PYTHONPATH": source}

    def cli(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "gofer.cli.main", mcp_launch.LAUNCH_ARGUMENT, *args],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

    result = cli(str(folder), "--", sys.executable, "-c", "import os; print(os.getcwd())")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [os.path.realpath(folder)]
    usage = cli(str(folder))
    assert usage.returncode == 2
    assert usage.stderr == "usage: mcp_launch FOLDER -- COMMAND [ARGS...]\n"
