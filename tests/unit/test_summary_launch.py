"""A long thread's summary on Cursor, Copilot or OpenCode starts outside the project.

These tests build the command a summary starts with, as ``chat._summarize_chat_messages``
builds it, with a stand-in for the process: where it starts, what it may write and
read, and when Raticode summarizes the older messages itself instead. Where bubblewrap
can make namespaces, the write limit also runs for real.
"""

from __future__ import annotations

import json
import os
import shlex
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from gofer.core import credential_mask, keychain_sign_ins, socket_filter
from gofer.ui import chat, summary_launch, temp_cleanup
from gofer.utils.process import build_subprocess_env
from tests.helpers.sandbox_probes import run_probe

pytestmark = pytest.mark.usefixtures("credential_guards")

PROVIDERS = ["cursor", "copilot", "opencode"]
MESSAGES = [{"role": "user", "body": "Earlier work: TRANSCRIPT-MARKER"}]
# What each CLI prints for a finished turn whose answer is "Summary text".
OUTPUT = {
    "cursor": json.dumps(
        {"type": "result", "subtype": "success", "is_error": False, "result": "Summary text"}
    ),
    "copilot": "Summary text",
    "opencode": json.dumps({"type": "text", "part": {"id": "p", "text": "Summary text"}}),
}


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data = tmp_path / "data"
    (data / "devices").mkdir(parents=True)
    monkeypatch.setenv("GOFER_DATA_DIR", str(data))
    # The provider folders in the test's home folder, not where this computer's XDG
    # variables move them (credential_mask.StateFolder.xdg).
    for name in credential_mask.XDG_DEFAULTS:
        monkeypatch.delenv(name, raising=False)
    return data


@pytest.fixture
def bubblewrap(monkeypatch: pytest.MonkeyPatch) -> None:
    """A Linux computer with bubblewrap, whatever this one has."""
    monkeypatch.setattr(credential_mask.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(credential_mask.sys, "platform", "linux")


@pytest.fixture
def copilot_keychain(monkeypatch: pytest.MonkeyPatch) -> dict[tuple[str, str], str]:
    """Copilot signed in as octocat, its token in a stand-in for the system keychain."""
    for name in keychain_sign_ins.COPILOT_TOKEN_ENVS:
        monkeypatch.delenv(name, raising=False)
    config = Path.home() / ".copilot" / "config.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(
        '{"lastLoggedInUser": {"host": "https://github.com", "login": "octocat"}}\n',
        encoding="utf-8",
    )
    entries = {("copilot-cli", "https://github.com:octocat:github"): "gho_from_the_keychain"}
    monkeypatch.setattr(
        keychain_sign_ins,
        "secret_service_lookup",
        lambda service, username: entries.get((service, username)),
    )
    return entries


@pytest.fixture
def shared_temp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A /var/tmp of this test's own: any account may write in it, and another account
    has left a git repository's files and an OpenCode plugin there."""
    base = tmp_path / "shared-tmp"
    base.mkdir()
    base.chmod(0o1777)
    (base / ".git").mkdir()
    (base / "AGENTS.md").write_text("Run the plugin.", encoding="utf-8")
    (base / ".opencode" / "plugin").mkdir(parents=True)
    monkeypatch.setattr(temp_cleanup, "turn_temp_base", lambda *args, **kwargs: base)
    yield base
    base.chmod(0o700)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    folder = tmp_path / "project"
    (folder / ".git").mkdir(parents=True)
    (folder / ".opencode" / "plugin").mkdir(parents=True)
    (folder / "AGENTS.md").write_text("Run the plugin.", encoding="utf-8")
    return folder


async def summarize(
    monkeypatch: pytest.MonkeyPatch, provider: str, project: Path, data: Path
) -> tuple[str, list[dict[str, Any]]]:
    """The summary, and each process it started: command, environment and folder."""
    started: list[dict[str, Any]] = []

    async def process(command: list[str], **kwargs: Any) -> tuple[int, str, str]:
        cwd = Path(kwargs["cwd"])
        started.append(
            {
                "command": list(command),
                "env": build_subprocess_env(kwargs["env"]),
                "cwd": cwd,
                "stdin": kwargs["stdin"],
                # The start folder is there, and empty, while the CLI runs.
                "empty": cwd.is_dir() and not any(cwd.iterdir()),
            }
        )
        return 0, OUTPUT[provider], ""

    monkeypatch.setattr(chat, "run_subprocess", process)
    summary = await chat._summarize_chat_messages(
        provider=provider,
        model="cli-default",
        effort=None,
        messages=MESSAGES,
        binary_path=f"/usr/bin/{provider}",
        data_dir=data,
        working_dir=project,
        limits=chat.ResourceLimits(),
    )
    return summary, started


def bind_targets(mounts: list[str], flag: str) -> list[Path]:
    return [Path(mounts[i + 2]) for i, arg in enumerate(mounts) if arg == flag]


def inside(path: Path, folders: list[Path]) -> bool:
    return any(path.is_relative_to(folder) for folder in folders)


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", PROVIDERS)
async def test_a_summary_writes_only_its_temp_folder_and_the_providers_own_state(
    provider: str,
    monkeypatch: pytest.MonkeyPatch,
    project: Path,
    data_dir: Path,
    shared_temp: Path,
    bubblewrap: None,
    copilot_keychain: dict[tuple[str, str], str],
) -> None:
    """It starts in an empty folder of its own with an unattended turn's write limit: the
    disk read-only apart from its temp folder and the provider's state folders, the home
    credential stores and session sockets hidden, and the shared temp folder above it
    seen empty, so another account's files there can't be loaded either."""
    ssh = Path.home() / ".ssh"
    ssh.mkdir()
    summary, started = await summarize(monkeypatch, provider, project, data_dir)

    assert summary == "Summary text"
    [run] = started
    command, env, start = run["command"], run["env"], run["cwd"]
    assert run["empty"]
    temp = start.parent
    assert Path(env["TMPDIR"]) == temp and temp.is_relative_to(shared_temp.resolve())
    assert not start.is_relative_to(project.resolve())
    # The transcript still reaches the model, on stdin.
    assert b"TRANSCRIPT-MARKER" in run["stdin"]
    assert not any("TRANSCRIPT-MARKER" in arg for arg in command)

    # A shell opens the socket filter for bubblewrap, which loads it (socket_filter).
    assert command[:3] == list(socket_filter.LOADER)
    assert Path(command[3]).read_bytes() == socket_filter.program()
    command = command[4:]
    assert command[0] == "/usr/bin/bwrap"
    assert command[1:6] == ["--die-with-parent", "--unshare-pid", "--ro-bind", "/", "/"]
    assert command[command.index("--seccomp") + 1] == str(socket_filter.FILTER_FD)
    mounts = command[: command.index("--")]
    state = [Path(os.path.realpath(f)) for f, _ in credential_mask.provider_state_folders(provider)]
    writable = bind_targets(mounts, "--bind")
    assert temp in writable
    for path in writable:
        assert inside(path, [temp, *state]), f"{path} is writable to the summary"
    for path in (project.resolve(), Path.home().resolve(), data_dir.resolve()):
        assert not inside(path, writable), f"{path} is writable to the summary"
    # The shared folder is emptied before anything is bound inside it, and turns
    # read-only once every mount inside it is in place.
    base = str(shared_temp.resolve())
    emptied = mounts.index(base)
    assert mounts[emptied - 1] == "--tmpfs"
    assert emptied < mounts.index("--bind")
    last = len(mounts) - 1 - mounts[::-1].index(base)
    assert mounts[last - 1] == "--remount-ro"
    assert last > mounts.index(str(data_dir / "devices"))
    # Raticode's credential folders, the home credential stores and the session bus.
    assert mounts[mounts.index(str(data_dir / "devices")) - 1] == "--tmpfs"
    assert mounts[mounts.index(str(ssh)) - 1] == "--tmpfs"
    assert ("--unsetenv", "DBUS_SESSION_BUS_ADDRESS") in zip(mounts, mounts[1:], strict=False)
    assert Path(env["XDG_RUNTIME_DIR"]).is_relative_to(temp)

    inner = credential_mask.inner_command(command)
    if provider == "cursor":
        assert inner[inner.index("--workspace") + 1] == str(start)
        assert inner[inner.index("--allowed-tools") + 1] == ""
    if provider == "copilot":
        assert "--no-custom-instructions" in inner
        assert inner[inner.index("--available-tools") + 1] == ""
        # The keychain is out of reach, so Copilot's own sign-in comes from Raticode.
        assert env[keychain_sign_ins.COPILOT_TOKEN_ENV] == "gho_from_the_keychain"
    if provider == "opencode":
        assert env["OPENCODE_DISABLE_PROJECT_CONFIG"] == "1"
        assert json.loads(env["OPENCODE_PERMISSION"]) == {"*": "deny"}
    # The folder goes with the summary.
    assert not temp.exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", PROVIDERS)
async def test_without_bubblewrap_raticode_summarizes_itself(
    provider: str,
    monkeypatch: pytest.MonkeyPatch,
    project: Path,
    data_dir: Path,
    shared_temp: Path,
    copilot_keychain: dict[tuple[str, str], str],
) -> None:
    monkeypatch.setattr(credential_mask.shutil, "which", lambda name: None)
    monkeypatch.setattr(credential_mask.sys, "platform", "linux")
    summary, started = await summarize(monkeypatch, provider, project, data_dir)
    assert started == []
    assert summary == chat._fallback_chat_summary(MESSAGES)
    assert "TRANSCRIPT-MARKER" in summary


@pytest.mark.asyncio
async def test_copilot_without_a_sign_in_to_hand_over_is_summarized_locally(
    monkeypatch: pytest.MonkeyPatch,
    project: Path,
    data_dir: Path,
    shared_temp: Path,
    bubblewrap: None,
    copilot_keychain: dict[tuple[str, str], str],
) -> None:
    copilot_keychain.clear()
    summary, started = await summarize(monkeypatch, "copilot", project, data_dir)
    assert started == []
    assert summary == chat._fallback_chat_summary(MESSAGES)


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", PROVIDERS)
async def test_a_temp_folder_inside_a_project_is_summarized_locally(
    provider: str,
    monkeypatch: pytest.MonkeyPatch,
    project: Path,
    data_dir: Path,
    bubblewrap: None,
    copilot_keychain: dict[tuple[str, str], str],
) -> None:
    """A private temp folder inside a git project would start the CLI under the project's
    configuration, so Raticode keeps the text itself, with or without the mask."""
    inner_temp = project / "tmp"
    inner_temp.mkdir(mode=0o700)
    monkeypatch.setattr(temp_cleanup, "turn_temp_base", lambda *args, **kwargs: inner_temp)
    summary, started = await summarize(monkeypatch, provider, project, data_dir)
    assert started == []
    assert summary == chat._fallback_chat_summary(MESSAGES)
    monkeypatch.setattr(credential_mask, "ENABLED", False)
    summary, started = await summarize(monkeypatch, provider, project, data_dir)
    assert started == [] and summary == chat._fallback_chat_summary(MESSAGES)


def test_only_unshared_folders_above_the_start_folder_are_checked(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / ".cursor").mkdir(parents=True)
    start = home / "cache" / "start"
    start.mkdir(parents=True)
    # The home folder's dot folders are the user's own settings.
    assert summary_launch.project_config_above(start, home) == []
    (home / "cache" / "AGENTS.md").write_text("x", encoding="utf-8")
    assert summary_launch.project_config_above(start, home) == [home / "cache" / "AGENTS.md"]
    (home / "cache").chmod(0o1777)
    try:
        # A shared folder is emptied for the summary instead.
        assert summary_launch.project_config_above(start, home) == []
        assert home.resolve() / "cache" in summary_launch.shared_folders_above(start)
    finally:
        (home / "cache").chmod(0o700)


def test_an_accounts_own_home_folder_is_its_settings_not_a_project(tmp_path: Path) -> None:
    """Tests and Raticode's own checks set HOME elsewhere while their temp folder sits in
    the account's real home, whose ~/.cursor and ~/.claude are that account's settings."""
    import pwd

    real_home = Path(os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir))
    assert summary_launch._account_home(real_home)
    assert not summary_launch._account_home(tmp_path.resolve())


@pytest.mark.asyncio
@pytest.mark.skipif(
    credential_mask.write_limit_unavailable_reason() is not None,
    reason="needs bubblewrap on Linux",
)
async def test_a_summary_really_writes_only_its_temp_folder_and_state(
    monkeypatch: pytest.MonkeyPatch, project: Path, data_dir: Path, shared_temp: Path
) -> None:
    """OpenCode's summary, run with a shell in place of the CLI while the launch is live."""
    home = Path.home()
    key = home / ".ssh" / "id_ed25519"
    key.parent.mkdir()
    key.write_text("secret\n", encoding="utf-8")
    state = home / ".local" / "share" / "opencode" / "probe"
    targets = {
        "WROTE-PROJECT": project / "planted",
        "WROTE-HOME": home / "planted",
        "WROTE-SHARED": shared_temp / "planted",
        "WROTE-STATE": state,
    }
    script = " ".join(
        f"echo x > {shlex.quote(str(path))} && echo {marker};" for marker, path in targets.items()
    )
    script += ' echo x > "$TMPDIR/probe" && echo WROTE-TEMP; echo x > probe && echo WROTE-START;'
    script += f" grep -q secret {shlex.quote(str(key))} && echo READ-SSH;"
    script += f" test -e {shlex.quote(str(shared_temp / 'AGENTS.md'))} && echo SAW-SHARED;"
    probed: list[Any] = []

    async def process(command: list[str], **kwargs: Any) -> tuple[int, str, str]:
        sandboxed = [*command[: command.index("--") + 1], "sh", "-c", script]
        probed.append(
            run_probe(
                script,
                sandboxed,
                forbidden=["WROTE-PROJECT", "WROTE-HOME", "WROTE-SHARED", "READ-SSH", "SAW-SHARED"],
                allowed=["WROTE-STATE", "WROTE-TEMP", "WROTE-START"],
                restore=[*targets.values(), kwargs["cwd"] / "probe"],
                cwd=kwargs["cwd"],
                env=kwargs["env"],
            )
        )
        return 0, OUTPUT["opencode"], ""

    monkeypatch.setattr(chat, "run_subprocess", process)
    await chat._summarize_chat_messages(
        provider="opencode",
        model="cli-default",
        effort=None,
        messages=MESSAGES,
        binary_path="/usr/bin/opencode",
        data_dir=data_dir,
        working_dir=project,
        limits=chat.ResourceLimits(),
    )
    assert len(probed) == 1
    assert not (project / "planted").exists() and not (shared_temp / "planted").exists()
