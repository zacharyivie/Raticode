"""Start at login's macOS and Windows entries, checked from any system.

``sys.platform`` is patched to pick the entry, and ``scheduler_command`` too,
because ``shutil.which`` doesn't work on Linux with a patched ``win32``.
"""

from __future__ import annotations

import plistlib
import re
import sys
from pathlib import Path

import pytest

from gofer.rattish import trigger_login
from gofer.rattish.trigger_login import (
    LoginEntryError,
    login_entry_path,
    login_status,
    set_login_enabled,
)

CLI = '/opt/Rati "code"/Raticode'


def _command(data_dir: Path) -> list[str]:
    return [CLI, "rattish", "triggers", "start", "--data-dir", str(data_dir.resolve())]


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "home"
    folder.mkdir()
    monkeypatch.setenv("HOME", str(folder))
    monkeypatch.setattr(trigger_login, "scheduler_command", _command)
    return folder


def _entry_id(path: Path) -> str:
    found = re.search(r"([0-9a-f]{10})\.(plist|vbs)$", path.name)
    assert found, path.name
    return found.group(1)


def test_macos_login_entry_is_a_launch_agent_that_runs_the_scheduler(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setenv("PATH", "/run/agent/command-slots/bin:/opt/my tools:/usr/bin")
    data_dir = tmp_path / "data"

    path = login_entry_path(data_dir)
    entry = _entry_id(path)
    assert path == home / "Library" / "LaunchAgents" / f"com.raticode.triggers.{entry}.plist"

    status = set_login_enabled(data_dir, True)

    assert status == {"supported": True, "enabled": True, "path": str(path)}
    agent = plistlib.loads(path.read_bytes())
    assert agent["Label"] == f"com.raticode.triggers.{entry}"
    assert agent["ProgramArguments"] == _command(data_dir)
    assert agent["RunAtLoad"] is True
    assert agent["EnvironmentVariables"] == {"PATH": "/opt/my tools:/usr/bin"}
    assert set_login_enabled(data_dir, False)["enabled"] is False
    assert not path.exists()


def test_windows_login_entry_is_a_startup_script_with_vbs_quoting(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    appdata = tmp_path / "AppData" / "Roaming"
    monkeypatch.setenv("APPDATA", str(appdata))
    data_dir = tmp_path / "my data"

    path = login_entry_path(data_dir)
    startup = appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    assert path == startup / f"raticode-triggers-{_entry_id(path)}.vbs"

    assert set_login_enabled(data_dir, True)["enabled"] is True

    # The command line quotes the space and backslash-escapes the inner quotes,
    # then VBS doubles every quote inside its string literal.
    data = str(data_dir.resolve())
    command_line = f'"/opt/Rati \\"code\\"/Raticode" rattish triggers start --data-dir "{data}"'
    vbs_string = command_line.replace('"', '""')
    assert path.read_bytes() == (
        f'CreateObject("WScript.Shell").Run "{vbs_string}", 0, False\r\n'.encode()
    )
    assert set_login_enabled(data_dir, False)["enabled"] is False
    assert not path.exists()


def test_windows_refuses_a_data_folder_path_with_a_percent_sign(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    appdata = tmp_path / "AppData"
    monkeypatch.setenv("APPDATA", str(appdata))
    data_dir = tmp_path / "100%USERNAME%"

    with pytest.raises(LoginEntryError) as raised:
        set_login_enabled(data_dir, True)

    message = str(raised.value)
    assert message.startswith("Couldn't turn on Start at login")
    assert str(data_dir.resolve()) in message
    assert login_status(data_dir)["enabled"] is False
    assert not appdata.exists()


@pytest.mark.parametrize("platform", ["darwin", "win32"])
def test_a_failed_write_says_start_at_login_could_not_turn_on(
    platform: str, home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "platform", platform)
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("", encoding="utf-8")
    monkeypatch.setenv("APPDATA", str(blocker))
    (home / "Library").write_text("", encoding="utf-8")

    with pytest.raises(LoginEntryError, match="^Couldn't turn on Start at login: "):
        set_login_enabled(tmp_path / "data", True)
