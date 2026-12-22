"""Provider config files with tokens and keys: a hidden data-folder folder, cleared at start-up."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from gofer.core import credential_mask, provider_configs
from gofer.core.agent_credentials import DATA_CREDENTIAL_FOLDERS, credential_folders
from gofer.core.prompt_envelope import AgentResources, McpReference
from gofer.subscriptions.cli_providers import cli_invocation
from tests.helpers.sandbox_probes import bubblewrap_starts

DAY = provider_configs.LEFTOVER_SECONDS
# A process ID no process has: above Linux's largest (4194304).
DEAD_PID = 9_999_999


def _aged(path: Path, seconds: float) -> Path:
    stamp = time.time() - seconds
    os.utime(path, (stamp, stamp), follow_symlinks=False)
    return path


def test_the_folder_is_a_credential_folder_every_sandbox_hides(data_dir: Path) -> None:
    assert "provider-configs" in DATA_CREDENTIAL_FOLDERS
    assert data_dir / "provider-configs" in credential_folders(data_dir)


def test_a_turn_folder_is_owner_only_and_named_by_its_process(data_dir: Path) -> None:
    root = data_dir / "provider-configs"
    root.mkdir(mode=0o755)
    root.chmod(0o755)
    folder = provider_configs.turn_folder(data_dir)
    assert folder.parent == root
    assert folder.name.startswith(f"{os.getpid()}-")
    assert (root.stat().st_mode & 0o777, folder.stat().st_mode & 0o777) == (0o700, 0o700)


@pytest.mark.skipif(sys.platform == "win32", reason="links need privileges on Windows")
def test_a_turn_folder_is_never_made_through_a_link(data_dir: Path, tmp_path: Path) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (data_dir / "provider-configs").symlink_to(elsewhere, target_is_directory=True)
    with pytest.raises(OSError):
        provider_configs.turn_folder(data_dir)
    assert list(elsewhere.iterdir()) == []


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX owners and ages")
def test_start_up_clears_leftovers_and_keeps_newer_temp_folders(
    data_dir: Path, tmp_path: Path
) -> None:
    root = data_dir / "provider-configs"
    leftover = provider_configs.turn_folder(data_dir).rename(root / f"{DEAD_PID}-0a1b")
    (leftover / "mcp.json").write_text('{"mcpServers": {}}', encoding="utf-8")
    # This process is the backend now, so a folder named by its ID is an earlier one's.
    reused = provider_configs.turn_folder(data_dir)
    stray = root / "notes.txt"
    stray.write_text("x", encoding="utf-8")
    temp = tmp_path / "tmp"
    temp.mkdir()
    (temp / "raticode-mcp-old1").mkdir()
    (temp / "raticode-mcp-old1" / "mcp.json").write_text("{}", encoding="utf-8")
    _aged(temp / "raticode-mcp-old1", 2 * DAY)
    (temp / "raticode-provider-old2").mkdir()
    _aged(temp / "raticode-provider-old2", DAY + 60)
    (temp / "raticode-mcp-new").mkdir()
    _aged(temp / "raticode-mcp-new", DAY - 600)
    (temp / "something-else").mkdir()
    _aged(temp / "something-else", 3 * DAY)
    target = tmp_path / "target"
    target.mkdir()
    (target / "keep.txt").write_text("kept", encoding="utf-8")
    (temp / "raticode-mcp-link").symlink_to(target, target_is_directory=True)
    _aged(temp / "raticode-mcp-link", 3 * DAY)

    removed = provider_configs.clear_leftovers(data_dir, temp_roots=[temp])

    assert not leftover.exists() and not reused.exists() and not stray.exists()
    assert root.is_dir()
    assert sorted(entry.name for entry in temp.iterdir()) == [
        "raticode-mcp-link",
        "raticode-mcp-new",
        "something-else",
    ]
    # A link is never followed.
    assert (target / "keep.txt").read_text(encoding="utf-8") == "kept"
    assert removed == 5


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process IDs")
def test_start_up_keeps_a_running_processs_newer_turn_folder(data_dir: Path) -> None:
    root = data_dir / "provider-configs"
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        running = provider_configs.turn_folder(data_dir).rename(root / f"{child.pid}-cafe")
        stale = provider_configs.turn_folder(data_dir).rename(root / f"{child.pid}-beef")
        _aged(stale, DAY + 60)
        provider_configs.clear_leftovers(data_dir, temp_roots=[])
        assert running.is_dir() and not stale.exists()
    finally:
        child.kill()
        child.wait()


def test_start_up_with_no_folder_yet_does_nothing(data_dir: Path) -> None:
    assert provider_configs.clear_leftovers(data_dir, temp_roots=[]) == 0
    assert not (data_dir / "provider-configs").exists()


def test_backend_start_up_clears_leftovers(data_dir: Path, monkeypatch) -> None:
    from gofer.ui import server

    leftover = provider_configs.turn_folder(data_dir).rename(
        data_dir / "provider-configs" / f"{DEAD_PID}-dead"
    )
    server._clear_provider_configs(data_dir)
    assert not leftover.exists()

    def broken(*_args, **_kwargs):
        raise RuntimeError("disk gone")

    monkeypatch.setattr(provider_configs, "clear_leftovers", broken)
    server._clear_provider_configs(data_dir)  # logged, never raised


def test_a_masked_command_gets_only_its_own_config_folder_back(
    data_dir: Path, credential_guards: None
) -> None:
    own = provider_configs.turn_folder(data_dir)
    other = provider_configs.turn_folder(data_dir)
    config = own / "mcp.json"
    config.write_text("{}", encoding="utf-8")
    roots = [data_dir / "provider-configs"]
    assert provider_configs.own_folders(["claude", "--mcp-config", str(config)], roots) == [own]
    copilot = ["copilot", "--additional-mcp-config", "@" + str(config)]
    assert provider_configs.own_folders(copilot, roots) == [own]
    cursor = ["cursor-agent", "--plugin-dir", str(own / "raticode-x")]
    assert provider_configs.own_folders(cursor, roots) == [own]
    assert provider_configs.own_folders(["claude", "--mcp-config", "{}"], roots) == []
    # Another turn's folder named anywhere else, such as in a prompt, stays hidden.
    assert provider_configs.own_folders(["claude", "-p", str(other / "mcp.json")], roots) == []
    command = credential_mask.masked_command(
        ["claude", "--mcp-config", str(config)],
        data_dir=data_dir,
        platform="linux",
        which=lambda tool: f"/usr/bin/{tool}",
    )
    mounts = command[: command.index("--")]
    hidden = str(data_dir / "provider-configs")
    assert mounts[mounts.index(hidden) - 1] == "--tmpfs"
    assert mounts[mounts.index(str(own)) - 1 :][:3] == ["--ro-bind", str(own), str(own)]
    assert str(other) not in mounts
    # The folder turns read-only after its own folder is bound back.
    assert mounts.index(str(own)) < len(mounts) - 1 - mounts[::-1].index(hidden)


def test_codex_profile_denies_the_folder(data_dir: Path) -> None:
    from gofer.core.codex_sandbox import existing_denied

    assert data_dir / "provider-configs" in existing_denied(credential_folders(data_dir))
    assert (data_dir / "provider-configs").is_dir()


def test_a_run_without_a_session_folder_keeps_its_config_in_provider_configs(
    data_dir: Path,
) -> None:
    resources = AgentResources(
        shell=False,
        web=False,
        mcpServers=[McpReference(name="tracker", type="http", url="http://127.0.0.1:9/t0k")],
    )
    with cli_invocation("copilot", ["copilot"], resources, data_dir=data_dir) as (command, _):
        config = Path(command[command.index("--additional-mcp-config") + 1][1:])
        assert config.parent.parent == data_dir / "provider-configs"
        assert json.loads(config.read_text())["mcpServers"]
    assert not config.parent.exists()


@pytest.mark.skipif(not bubblewrap_starts(), reason="needs bubblewrap that can start here")
def test_a_masked_cli_reads_its_own_config_but_not_another_turns(
    data_dir: Path, credential_guards: None
) -> None:
    own = provider_configs.turn_folder(data_dir)
    other = provider_configs.turn_folder(data_dir)
    (own / "mcp.json").write_text('{"mcpServers": {"own": {}}}', encoding="utf-8")
    (other / "mcp.json").write_text('{"mcpServers": {"other": {}}}', encoding="utf-8")
    script = (
        "import json, os, sys\n"
        "print(json.load(open(sys.argv[2]))['mcpServers'])\n"
        "print(os.path.exists(os.environ['OTHER']))\n"
        "try:\n    open(sys.argv[2], 'a')\nexcept OSError:\n    print('read-only')\n"
    )
    command = credential_mask.masked_command(
        [sys.executable, "-c", script, "--mcp-config", str(own / "mcp.json")],
        data_dir=data_dir,
    )
    assert credential_mask.is_masked(command)
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "OTHER": str(other)},
    )
    assert result.stdout.splitlines() == ["{'own': {}}", "False", "read-only"]
