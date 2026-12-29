"""Unattended turns on the providers without a sandbox write only their own folders.

Self-work, reviews and handed-over tasks on Cursor, Copilot,
OpenCode, Antigravity and Grok start inside ``credential_mask`` with the disk bound
read-only (``credential_mask.WriteLimit``). These tests build the real command for each
provider's turn and check what it may write; where bubblewrap can make namespaces, a
fake CLI's turn is also run for real.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from gofer.core import credential_mask, keychain_sign_ins, socket_filter
from gofer.core.command_slots import ACTIVITY_ENV, ROOT_ENV
from gofer.core.provider_groups import ACP_PERMISSION_MODE_PROVIDERS, UNSANDBOXED_CLI_PROVIDERS
from gofer.devices import phone_computer
from gofer.rattish import agent_sandbox, mcp_tool
from gofer.subscriptions import cli_providers
from gofer.ui import chat, computer_tools
from gofer.ui.chat import ChatProviderError, stream_workflow_chat
from gofer.ui.desktop_grants import DesktopGrant, DesktopService
from gofer.utils.git_quarantine import OBJECT_DIRECTORY_ENV, WRAPPER_ENV
from gofer.utils.process import build_subprocess_env
from tests.helpers.git import git
from tests.helpers.sandbox_probes import bubblewrap_starts, run_probe
from tests.helpers.unix_sockets import listening_socket, skip_without_unix_sockets, socket_file

pytestmark = pytest.mark.usefixtures("credential_guards")

PROVIDERS = sorted(UNSANDBOXED_CLI_PROVIDERS)


def linked_worktree(tmp_path: Path) -> tuple[Path, Path]:
    """A project with one commit, and a linked worktree of it on branch ``task``."""
    project = tmp_path / "project"
    project.mkdir()
    git(project, "init", "-q", "-b", "main")
    (project / "README.md").write_text("hello\n", encoding="utf-8")
    git(project, "add", "README.md")
    git(project, "commit", "-q", "-m", "first")
    worktree = tmp_path / "worktree"
    git(project, "worktree", "add", "-q", "-b", "task", str(worktree))
    return project, worktree


def bind_targets(command: list[str], flag: str) -> list[Path]:
    mounts = command[: command.index("--")]
    return [Path(mounts[i + 2]) for i, arg in enumerate(mounts) if arg == flag]


def inside(path: Path, folders: list[Path]) -> bool:
    return any(path.is_relative_to(folder) for folder in folders)


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data = tmp_path / "data"
    (data / "devices").mkdir(parents=True)
    monkeypatch.setenv("GOFER_DATA_DIR", str(data))
    monkeypatch.delenv("GROK_HOME", raising=False)
    # The provider folders in the test's home folder, not where this computer's XDG
    # variables move them (test_xdg_variables_move_a_providers_state_folder).
    for name in credential_mask.XDG_DEFAULTS:
        monkeypatch.delenv(name, raising=False)
    # Whatever this computer's own Cursor sign-in is (cursor_sign_in_missing has its tests).
    monkeypatch.setattr(keychain_sign_ins, "cursor_sign_in_missing", lambda env, home=None: False)
    return data


@pytest.fixture
def bubblewrap(monkeypatch: pytest.MonkeyPatch) -> None:
    """A Linux computer with bubblewrap, whatever this one has."""
    monkeypatch.setattr(credential_mask.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(credential_mask.sys, "platform", "linux")


COPILOT_ACCOUNT = "https://github.com:octocat"


@pytest.fixture
def copilot_keychain(monkeypatch: pytest.MonkeyPatch) -> dict[tuple[str, str], str]:
    """Copilot signed in as octocat, its token in a stand-in for the system keychain.

    Copilot's config.json names the user (after its two comment lines); the token sits
    under the service copilot-cli. Clear the returned entries for a keychain without it.
    """
    for name in keychain_sign_ins.COPILOT_TOKEN_ENVS:
        monkeypatch.delenv(name, raising=False)
    config = Path.home() / ".copilot" / "config.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(
        "// User settings belong in settings.json.\n"
        "// This file is managed automatically.\n"
        '{"lastLoggedInUser": {"host": "https://github.com", "login": "octocat"},'
        ' "loggedInUsers": [{"host": "https://github.com", "login": "octocat"}]}\n',
        encoding="utf-8",
    )
    entries = {("copilot-cli", COPILOT_ACCOUNT + ":github"): "gho_from_the_keychain"}
    monkeypatch.setattr(
        keychain_sign_ins,
        "secret_service_lookup",
        lambda service, username: entries.get((service, username)),
    )
    return entries


@pytest.fixture
def fake_transports(
    monkeypatch: pytest.MonkeyPatch, copilot_keychain: dict[tuple[str, str], str]
) -> list[dict[str, Any]]:
    """Each provider's transport, recording the command it would start.

    The command is built while the turn runs, as the real transports build it, since
    the turn's temp and quarantine folders are gone once it ends.
    """
    seen: list[dict[str, Any]] = []

    async def fake(*args: Any, **kwargs: Any):
        limit = kwargs.get("write_limit")
        # A turn holding a Computer grant hands its grant file over too.
        grants = {"grant_files": kwargs["grant_files"]} if kwargs.get("grant_files") else {}
        command = credential_mask.masked_command(
            ["/usr/bin/provider-cli"], hidden=kwargs.get("hidden", ()), write_limit=limit, **grants
        )
        seen.append({"command": command, "env": dict(kwargs.get("env") or {}), "limit": limit})
        yield {"type": "final", "message": {"role": "assistant", "body": "done"}}

    async def no_compaction(**options: Any) -> tuple[Any, bool]:
        return options["messages"], False

    async def no_plugins(*_args: Any, **_kwargs: Any) -> None:
        return None

    def slots(_workflow: Any, data_dir: Path, *_args: Any) -> dict[str, str]:
        # Queued tests: a thread's activity file and the shared queue, made on first use.
        root = data_dir / "command-slots"
        return {ROOT_ENV: str(root), ACTIVITY_ENV: str(root / "activity" / "thread")}

    monkeypatch.setattr(chat, "_command_slot_environment", slots)
    monkeypatch.setattr(chat, "_compact_chat_messages_if_needed", no_compaction)
    monkeypatch.setattr(chat, "resolve_provider_executable", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(chat, "check_cursor_plugins", no_plugins)
    monkeypatch.setattr(chat, "stream_cli", fake)
    monkeypatch.setattr(chat, "stream_acp", fake)
    monkeypatch.setattr(chat, "stream_antigravity", fake)
    return seen


async def unattended_turn(
    provider: str, worktree: Path, data_dir: Path, scratch: Path, **managed: Any
) -> list[dict[str, Any]]:
    managed_task = {
        "readOnly": False,
        "unattended": True,
        "limitDataFolder": True,
        "runId": "run",
        "worktreeBranch": "task",
        **chat.unattended_turn_limits(provider),
        **managed,
    }
    return [
        event
        async for event in stream_workflow_chat(
            provider=provider,
            model="cli-default",
            messages=[{"role": "user", "body": "work"}],
            workflow={"projectRoot": str(worktree), "remManagedTask": managed_task},
            working_dir=worktree,
            data_dir=data_dir,
            trusted_scratch_dir=scratch,
            permission_mode="cli-managed" if provider in ACP_PERMISSION_MODE_PROVIDERS else None,
        )
    ]


def test_every_provider_without_a_sandbox_names_its_state_folders() -> None:
    assert set(credential_mask.PROVIDER_STATE_FOLDERS) == set(UNSANDBOXED_CLI_PROVIDERS)
    assert chat.unattended_turn_limits("claude_code") == {"claudeSandbox": True}
    assert chat.unattended_turn_limits("codex") == {}
    for provider in PROVIDERS:
        assert chat.unattended_turn_limits(provider) == {"writeLimit": True}


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", PROVIDERS)
async def test_an_unattended_turn_writes_only_its_own_folders(
    provider: str,
    tmp_path: Path,
    data_dir: Path,
    bubblewrap: None,
    fake_transports: list[dict[str, Any]],
) -> None:
    project, worktree = linked_worktree(tmp_path)
    home = Path.home()
    folders = credential_mask.provider_state_folders(provider)
    # One program file of the provider's is already there; the rest are missing.
    first_folder, first_files = folders[0]
    present = first_folder / first_files[0].rstrip("/")
    present.parent.mkdir(parents=True, exist_ok=True)
    if first_files[0].endswith("/"):
        present.mkdir()
    else:
        present.write_text("{}\n", encoding="utf-8")
    scratch = tmp_path / "scratch"

    events = await unattended_turn(provider, worktree, data_dir, scratch)

    assert events[-1]["type"] == "final", events[-1]
    assert len(fake_transports) == 1
    seen = fake_transports[0]
    command, env = seen["command"], seen["env"]
    # A shell opens the socket filter for bubblewrap, which loads it (socket_filter).
    assert command[:3] == list(socket_filter.LOADER)
    assert Path(command[3]).read_bytes() == socket_filter.program()
    command = command[4:]
    assert command[0] == "/usr/bin/bwrap"
    assert command[command.index("--seccomp") + 1] == str(socket_filter.FILTER_FD)
    # The disk is read-only, with a fresh /proc in a PID namespace, and never bound
    # writable as a whole.
    assert command[1:6] == ["--die-with-parent", "--unshare-pid", "--ro-bind", "/", "/"]
    assert "--dev-bind" not in command[: command.index("--")]
    assert command[command.index("--proc") + 1] == "/proc"
    common = (project / ".git").resolve()
    quarantine = Path(env[OBJECT_DIRECTORY_ENV])
    temp = Path(env["TMPDIR"])
    state = [Path(os.path.realpath(folder)) for folder, _ in folders]
    writable = bind_targets(command, "--bind")
    allowed = [
        worktree.resolve(),
        scratch.resolve(),
        temp.resolve(),
        quarantine.resolve(),
        # The command-slot folders queued tests report progress and wait in.
        Path(env[ACTIVITY_ENV]).resolve().parent,
        Path(env[ROOT_ENV]).resolve() / "queue",
        # The worktree's own git folder, its branch's ref folder and reflog.
        common / "worktrees",
        common / "refs" / "heads",
        common / "logs" / "refs" / "heads" / "task",
        *state,
    ]
    assert writable, command
    for path in writable:
        assert inside(path, allowed), f"{path} is writable to the turn"
    slots = [
        Path(env[ACTIVITY_ENV]).resolve().parent,
        Path(env[ROOT_ENV]).resolve() / "queue",
    ]
    for path in (worktree.resolve(), scratch.resolve(), temp, quarantine, *slots, *state):
        assert path.resolve() in writable, f"{path} isn't writable to the turn"
    assert (common / "worktrees" / "worktree") in writable
    # Not the main checkout, the shared objects folder, the git wrapper or home.
    for path in (project.resolve(), common / "objects", Path(env[WRAPPER_ENV]), home.resolve()):
        assert not inside(path, writable), f"{path} is writable to the turn"
    # The provider's program files stay read-only: the one that is there is bound
    # read-only, a missing folder is made empty and bound read-only, and a missing file
    # is covered for the turn with a read-only file in Raticode's data folder.
    read_only = bind_targets(command, "--ro-bind")
    stub_source = data_dir.resolve() / credential_mask.STUB_SOURCE_FOLDER
    for folder, program_files in folders:
        for name in program_files:
            path = Path(os.path.realpath(folder)) / name.rstrip("/")
            assert path in read_only, f"{path} isn't read-only to the turn"
            if name.endswith("/"):
                assert path.is_dir()
    assert present.resolve() in read_only
    # So is the worktree's .git file, which names its admin folder; bound onto itself,
    # it can't be renamed or removed either.
    assert worktree.resolve() / ".git" in read_only
    mounts = command[: command.index("--")]
    sources = [Path(mounts[i + 1]) for i, arg in enumerate(mounts) if arg == "--ro-bind"]
    assert any(source.is_relative_to(stub_source) for source in sources)
    # Raticode's credential folders are covered after every writable folder.
    last_bind = max(i for i, arg in enumerate(mounts) if arg == "--bind")
    covered = mounts.index(str(data_dir / "devices"))
    assert mounts[covered - 1] == "--tmpfs" and covered > last_bind
    # The objects folder is git's for this turn only, and gone with the turn.
    assert not quarantine.exists()


@pytest.mark.asyncio
async def test_a_review_cannot_write_the_project(
    tmp_path: Path, data_dir: Path, bubblewrap: None, fake_transports: list[dict[str, Any]]
) -> None:
    _project, worktree = linked_worktree(tmp_path)
    scratch = tmp_path / "scratch"
    await unattended_turn("cursor", worktree, data_dir, scratch, readOnly=True)
    command = fake_transports[0]["command"]
    writable = bind_targets(command, "--bind")
    assert not inside(worktree.resolve(), writable)
    assert scratch.resolve() in writable
    # No git paths either: a review commits nothing.
    assert not any(".git" in path.parts for path in writable)


def plain_checkout(tmp_path: Path) -> Path:
    """A project with one commit and its own ``.git`` folder, no linked worktree."""
    project = tmp_path / "project"
    project.mkdir()
    git(project, "init", "-q", "-b", "main")
    (project / "README.md").write_text("hello\n", encoding="utf-8")
    git(project, "add", "README.md")
    git(project, "commit", "-q", "-m", "first")
    return project


def read_only_bind(mounts: list[str], path: Path) -> bool:
    """Whether ``path`` is bound read-only onto itself."""
    return ("--ro-bind", str(path), str(path)) in zip(mounts, mounts[1:], mounts[2:], strict=False)


def placeholder(mounts: list[str], path: Path, stub_source: Path) -> bool:
    """Whether a missing ``path`` is covered by a read-only file from ``stub_source``."""
    triples = zip(mounts, mounts[1:], mounts[2:], strict=False)
    return any(
        flag == "--ro-bind" and target == str(path) and Path(source).is_relative_to(stub_source)
        for flag, source, target in triples
    )


@pytest.mark.asyncio
async def test_a_write_limited_turn_in_a_plain_checkout_cant_write_its_git_controls(
    tmp_path: Path, data_dir: Path, bubblewrap: None, fake_transports: list[dict[str, Any]]
) -> None:
    """Outside a linked worktree the turn's project holds its own .git, which git run
    later outside the turn reads: its hooks, config, info and commondir must stay the
    user's, and so must what its own linked worktrees read."""
    project = plain_checkout(tmp_path)
    dot_git = (project / ".git").resolve()
    # info is missing, like config.worktree and gitdir always are: they get a placeholder.
    shutil.rmtree(dot_git / "info")
    # A linked worktree inside the project, as Raticode's own .worktrees are.
    nested = project / ".worktrees" / "wt"
    git(project, "worktree", "add", "-q", "-b", "wt", str(nested))
    admin = dot_git / "worktrees" / "wt"
    await unattended_turn("cursor", project, data_dir, tmp_path / "scratch")
    command = fake_transports[0]["command"]
    mounts = command[: command.index("--")]
    writable = bind_targets(command, "--bind")
    # Read-only paths in the project: "/" is read-only as a whole.
    read_only = [path for path in bind_targets(command, "--ro-bind") if inside(path, [dot_git])]
    stub_source = data_dir.resolve() / credential_mask.STUB_SOURCE_FOLDER
    # Bound onto themselves, so none can be renamed away and replaced by a copy.
    for folder in (project, dot_git, dot_git / "worktrees", admin, nested, nested.parent):
        assert folder.resolve() in writable, folder
    for path in (dot_git / "hooks", dot_git / "config", dot_git / "commondir"):
        assert read_only_bind(mounts, path), path
    for path in (dot_git / "info", dot_git / "config.worktree", dot_git / "gitdir"):
        assert placeholder(mounts, path, stub_source), path
    # A missing commondir is written first: an empty placeholder would stop git, and
    # "." names the .git folder itself, which is what git reads no file as.
    assert (dot_git / "commondir").read_text(encoding="utf-8") == ".\n"
    common = git(project, "rev-parse", "--path-format=absolute", "--git-common-dir")
    assert Path(common).resolve() == dot_git
    # The linked worktree's admin files and its checkout's .git file stay read-only too.
    for path in (admin / "commondir", admin / "gitdir", nested.resolve() / ".git"):
        assert read_only_bind(mounts, path), path
    assert placeholder(mounts, admin / "config.worktree", stub_source)
    # Commits still work: refs, objects and the index aren't covered.
    for name in ("refs", "objects", "index", "HEAD", "logs"):
        assert not inside(dot_git / name, read_only), name
    assert not inside(admin / "HEAD", read_only) and not inside(admin / "index", read_only)


@pytest.mark.asyncio
async def test_a_write_limited_turn_cant_write_a_nested_repositorys_git_settings(
    tmp_path: Path, data_dir: Path, bubblewrap: None, fake_transports: list[dict[str, Any]]
) -> None:
    """A repository already inside the project keeps its own .git, whose config names
    filters git runs; it stays read-only like the project's, and commits there work."""
    project = plain_checkout(tmp_path)
    vendored = project / "vendor" / "lib"
    vendored.mkdir(parents=True)
    git(vendored, "init", "-q", "-b", "main")
    nested_git = vendored.resolve() / ".git"
    # Missing, as with an empty template: made first, then bound read-only like config.
    shutil.rmtree(nested_git / "info", ignore_errors=True)
    shutil.rmtree(nested_git / "hooks", ignore_errors=True)
    await unattended_turn("cursor", project, data_dir, tmp_path / "scratch")
    command = fake_transports[0]["command"]
    mounts = command[: command.index("--")]
    for name in ("config", "hooks", "info", "commondir", "config.worktree"):
        assert read_only_bind(mounts, nested_git / name), name
    assert (nested_git / "commondir").read_text(encoding="utf-8") == ".\n"
    # Bound onto itself, so it can't be renamed away with the read-only mounts inside.
    assert nested_git in bind_targets(command, "--bind")
    stub_source = data_dir.resolve() / credential_mask.STUB_SOURCE_FOLDER
    assert not any(placeholder(mounts, nested_git / n, stub_source) for n in os.listdir(nested_git))
    # "/" is read-only as a whole; the project is bound writable over it.
    read_only = [p for p in bind_targets(command, "--ro-bind") if inside(p, [nested_git])]
    for name in ("objects", "refs", "HEAD"):
        assert not inside(nested_git / name, read_only), name


def with_pointed_git_folders(project: Path, padding: str = "") -> tuple[Path, Path, Path]:
    """A submodule ``sub`` whose ``.git`` file names ``.git/modules/sub``, with no
    ``info`` folder there, and a linked worktree ``wt`` of a bare repository
    ``store.git`` in the project, whose own folder's ``commondir`` names the bare one.
    ``padding`` goes after the path in both ``.git`` files and that ``commondir``, which
    git ignores. Returns the submodule's git folder, the bare repository and the
    worktree's folder."""
    source = project.parent / "lib-src"
    source.mkdir()
    git(source, "init", "-q", "-b", "main")
    git(source, "commit", "-q", "--allow-empty", "-m", "first")
    git(project, "-c", "protocol.file.allow=always", "submodule", "-q", "add", str(source), "sub")
    gitdir = project.resolve() / ".git" / "modules" / "sub"
    shutil.rmtree(gitdir / "info", ignore_errors=True)
    store = project.resolve() / "store.git"
    git(project, "init", "-q", "--bare", "-b", "main", str(store))
    git(project, "push", "-q", str(store), "main")
    git(store, "worktree", "add", "-q", "-b", "wt", str(project / "wt"), "main")
    admin = store / "worktrees" / "wt"
    for pointer in (project / "sub" / ".git", project / "wt" / ".git", admin / "commondir"):
        text = pointer.read_text(encoding="utf-8")
        pointer.write_text(text.rstrip("\n") + (padding or "\n"), encoding="utf-8")
    return gitdir, store, admin


# Line ends after a pointer's path, past the 4,096 bytes Raticode once read: git ignores
# them, so the folders the pointers name must be kept all the same.
POINTER_PADDINGS = pytest.mark.parametrize(
    "padding", ["", "\n" * 5000], ids=["plain-pointers", "padded-pointers"]
)


@pytest.mark.asyncio
@POINTER_PADDINGS
async def test_a_write_limited_turn_cant_write_the_git_folders_nested_pointers_name(
    tmp_path: Path,
    data_dir: Path,
    bubblewrap: None,
    fake_transports: list[dict[str, Any]],
    padding: str,
) -> None:
    """A nested .git file and a commondir send git to folders inside the project: their
    controls are bound read-only, and they and each folder above them onto themselves."""
    project = plain_checkout(tmp_path)
    gitdir, store, admin = with_pointed_git_folders(project, padding)
    await unattended_turn("cursor", project, data_dir, tmp_path / "scratch")
    command = fake_transports[0]["command"]
    mounts = command[: command.index("--")]
    for folder in (gitdir, store):
        for name in ("config", "hooks", "info", "commondir", "config.worktree"):
            assert read_only_bind(mounts, folder / name), (folder, name)
    for name in ("commondir", "gitdir"):
        assert read_only_bind(mounts, admin / name), name
    assert read_only_bind(mounts, project.resolve() / "sub" / ".git")
    binds = bind_targets(command, "--bind")
    for folder in (gitdir.parent, gitdir, store, store / "worktrees", admin):
        assert folder in binds, folder
    read_only = [p for p in bind_targets(command, "--ro-bind") if inside(p, [gitdir, store])]
    for folder in (gitdir, store):
        for name in ("objects", "refs", "HEAD"):
            assert not inside(folder / name, read_only), (folder, name)


@pytest.mark.asyncio
async def test_a_write_limited_turn_is_refused_for_a_commondir_raticode_cant_read(
    tmp_path: Path,
    data_dir: Path,
    bubblewrap: None,
    fake_transports: list[dict[str, Any]],
) -> None:
    """Git follows a commondir naming a path over 4,096 bytes, which Raticode doesn't
    read, so the provider never starts rather than leave the hooks it names writable."""
    project = plain_checkout(tmp_path)
    _gitdir, store, admin = with_pointed_git_folders(project)
    (admin / "commondir").write_text("./" * 2500 + "../..\n", encoding="utf-8")
    common = git(project / "wt", "rev-parse", "--path-format=absolute", "--git-common-dir")
    assert Path(common).resolve() == store
    with pytest.raises(ChatProviderError) as raised:
        await unattended_turn("cursor", project, data_dir, tmp_path / "scratch")
    message = str(raised.value)
    assert message.startswith(chat.NESTED_GIT_BLOCKED)
    assert str(admin / "commondir") in message
    assert fake_transports == []


def git_config_pairs(env: dict[str, str]) -> list[tuple[str, str]]:
    """The ``GIT_CONFIG_KEY_n``/``GIT_CONFIG_VALUE_n`` pairs a turn's git would read."""
    full = {**os.environ, **env}
    count = int(full.get("GIT_CONFIG_COUNT", "0"))
    return [(full[f"GIT_CONFIG_KEY_{i}"], full[f"GIT_CONFIG_VALUE_{i}"]) for i in range(count)]


@pytest.mark.asyncio
async def test_a_write_limited_worktree_turn_turns_off_automatic_gc(
    tmp_path: Path, data_dir: Path, bubblewrap: None, fake_transports: list[dict[str, Any]]
) -> None:
    """Automatic gc packs refs, which needs parts of the shared .git the turn can't
    write, so a linked worktree's turn runs git with it and maintenance off."""
    _project, worktree = linked_worktree(tmp_path)
    await unattended_turn("cursor", worktree, data_dir, tmp_path / "scratch")
    pairs = git_config_pairs(fake_transports[0]["env"])
    assert ("gc.auto", "0") in pairs
    assert ("maintenance.auto", "false") in pairs


@pytest.mark.asyncio
async def test_a_write_limited_worktree_turn_refused_for_a_nested_commondir_leaves_no_objects(
    tmp_path: Path,
    data_dir: Path,
    bubblewrap: None,
    fake_transports: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A linked worktree's turn starts its git objects folder before it checks nested
    repositories; refused for a commondir Raticode can't read, it removes that folder
    and its record, and the provider never starts."""
    started: list[Any] = []
    start = chat._start_quarantine

    def spy(*args: Any, **kwargs: Any) -> Any:
        started.append(start(*args, **kwargs))
        return started[-1]

    monkeypatch.setattr(chat, "_start_quarantine", spy)
    _project, worktree = linked_worktree(tmp_path)
    store = worktree.resolve() / "store.git"
    git(worktree, "init", "-q", "--bare", "-b", "main", str(store))
    git(worktree, "push", "-q", str(store), "task:main")
    git(store, "worktree", "add", "-q", "-b", "wt", str(worktree / "wt"), "main")
    admin = store / "worktrees" / "wt"
    (admin / "commondir").write_text("./" * 2500 + "../..\n", encoding="utf-8")
    common = git(worktree / "wt", "rev-parse", "--path-format=absolute", "--git-common-dir")
    assert Path(common).resolve() == store
    scratch = tmp_path / "scratch"
    with pytest.raises(ChatProviderError) as raised:
        await unattended_turn("cursor", worktree, data_dir, scratch)
    assert str(raised.value).startswith(chat.NESTED_GIT_BLOCKED)
    assert fake_transports == []
    # The folder and its record were made, then removed.
    assert len(started) == 1 and started[0] is not None and started[0].record is not None
    assert not started[0].folder.exists() and not started[0].record.exists()
    assert list(scratch.glob("git-objects-*")) == []
    records = data_dir.resolve() / "git-quarantines"
    assert list(records.rglob("git-objects-*")) == []
    assert list(records.glob("*.json")) == []


def test_a_plain_checkout_whose_commondir_cant_be_written_is_read_only(tmp_path: Path) -> None:
    """Without a real commondir the turn could plant one, and a placeholder can't stand
    in for it, so the whole .git folder is read-only."""
    from gofer.ui import claude_sandbox

    project = plain_checkout(tmp_path)
    dot_git = project / ".git"
    (dot_git / "commondir").symlink_to(tmp_path / "elsewhere")
    limits = claude_sandbox.checkout_git_limits(dot_git, [project])
    assert limits.writable == () and limits.read_only == (dot_git,)


def home_stores() -> dict[str, Path]:
    """Home credential stores on this computer: two folders and two files."""
    home = Path.home()
    stores = {
        "ssh": home / ".ssh",
        "gh": home / ".config" / "gh",
        "netrc": home / ".netrc",
        "grok": home / ".grok" / "auth.json",
    }
    for name, path in stores.items():
        if name in {"ssh", "gh"}:
            path.mkdir(parents=True)
            (path / "secret").write_text("secret", encoding="utf-8")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("secret", encoding="utf-8")
    return stores


def covers(mounts: list[str], path: Path) -> bool:
    """Whether bubblewrap's ``mounts`` cover ``path``: an empty read-only folder or file."""
    if hidden_file(mounts, path):
        return True
    pairs = list(zip(mounts, mounts[1:], strict=False))
    return ("--tmpfs", str(path)) in pairs and ("--remount-ro", str(path)) in pairs


def hidden_file(mounts: list[str], path: Path) -> bool:
    """Whether ``path`` is covered with an empty read-only file, or left out of its folder's
    cover (``folder_hides``)."""
    triples = zip(mounts, mounts[1:], mounts[2:], strict=False)
    return ("--ro-bind", os.devnull, str(path)) in triples or folder_hides(mounts, path)


def folder_hides(mounts: list[str], path: Path) -> bool:
    """Whether ``path``'s folder is an empty read-only folder of the box's own that
    ``path`` is never bound back into (``credential_mask.folder_cover``)."""
    real = Path(os.path.realpath(path))
    pairs = list(zip(mounts, mounts[1:], strict=False))
    folder = str(real.parent)
    return (
        ("--tmpfs", folder) in pairs
        and ("--remount-ro", folder) in pairs
        and str(path) not in mounts
        and str(real) not in mounts
    )


@pytest.mark.asyncio
async def test_an_unattended_turn_cant_read_the_home_credential_stores(
    tmp_path: Path, data_dir: Path, bubblewrap: None, fake_transports: list[dict[str, Any]]
) -> None:
    """As a sandboxed Claude Code turn's shell can't (agent_credentials.HOME_SECRET_PATHS),
    apart from what sits in the provider's own folders, such as Grok's default sign-in."""
    _project, worktree = linked_worktree(tmp_path)
    stores = home_stores()
    await unattended_turn("cursor", worktree, data_dir, tmp_path / "scratch-cursor")
    await unattended_turn("grok", worktree, data_dir, tmp_path / "scratch-grok")
    cursor, grok = (seen["command"] for seen in fake_transports)
    for command in (cursor, grok):
        mounts = command[: command.index("--")]
        last_bind = max(i for i, arg in enumerate(mounts) if arg == "--bind")
        # ~/.ssh is an empty read-only folder, ~/.netrc an empty read-only file, each
        # covered after every writable folder so none shows them again.
        assert covers(mounts, stores["ssh"]), mounts
        assert mounts.index(str(stores["ssh"])) > last_bind
        assert hidden_file(mounts, stores["netrc"]), mounts
        assert covers(mounts, stores["gh"]), mounts
    # Grok keeps its default sign-in in its own folder; Cursor has no use for it.
    assert hidden_file(cursor[: cursor.index("--")], stores["grok"])
    assert str(stores["grok"]) not in grok[: grok.index("--")]


def cursor_files(home: Path) -> dict[str, Path]:
    """The Cursor editor's state database and settings, and cursor-agent's own sign-in."""
    files = {
        "editor-state": home / ".config" / "Cursor" / "User" / "globalStorage" / "state.vscdb",
        "editor-settings": home / ".config" / "Cursor" / "User" / "settings.json",
        "agent-sign-in": home / ".config" / "cursor" / "auth.json",
    }
    for name, path in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name.upper(), encoding="utf-8")
    return files


@pytest.mark.asyncio
async def test_an_unattended_cursor_turn_starts_with_the_cursor_editors_sign_in_hidden(
    tmp_path: Path, data_dir: Path, bubblewrap: None, fake_transports: list[dict[str, Any]]
) -> None:
    """cursor-agent keeps its state in ~/.cursor and ~/.config/cursor, so hiding the
    Cursor editor's state database (~/.config/Cursor) leaves the turn its own sign-in."""
    _project, worktree = linked_worktree(tmp_path)
    files = cursor_files(Path.home())
    events = await unattended_turn("cursor", worktree, data_dir, tmp_path / "scratch")
    assert not [event for event in events if event.get("type") == "error"], events
    command = fake_transports[0]["command"]
    mounts = command[: command.index("--")]
    assert hidden_file(mounts, files["editor-state"]), mounts
    # The settings sit in the covered folder's parent, covered too and bound back as they are.
    settings = str(files["editor-settings"])
    triples = list(zip(mounts, mounts[1:], mounts[2:], strict=False))
    assert ("--ro-bind-try", settings, settings) in triples
    assert ("--ro-bind", os.devnull, settings) not in triples
    assert str(files["agent-sign-in"]) not in mounts
    assert (Path.home() / ".config" / "cursor") in bind_targets(command, "--bind")


@pytest.mark.asyncio
async def test_a_watched_turn_keeps_the_plain_mask(
    tmp_path: Path, data_dir: Path, bubblewrap: None, fake_transports: list[dict[str, Any]]
) -> None:
    _project, worktree = linked_worktree(tmp_path)
    # The user may ask a watched turn to push with their SSH key.
    stores = home_stores()
    async for _event in stream_workflow_chat(
        provider="opencode",
        model="cli-default",
        messages=[{"role": "user", "body": "work"}],
        workflow={"projectRoot": str(worktree)},
        working_dir=worktree,
        data_dir=data_dir,
    ):
        pass
    command = fake_transports[0]["command"]
    assert fake_transports[0]["limit"] is None
    assert command[1:6] == ["--die-with-parent", "--unshare-pid", "--dev-bind", "/", "/"]
    mounts = command[: command.index("--")]
    for path in stores.values():
        assert str(path) not in mounts, f"{path} is hidden from a watched turn"
    # It keeps the session bus too, and the variables naming it.
    for path in credential_mask.session_socket_folders():
        assert str(path) not in mounts, f"{path} is hidden from a watched turn"
    assert "DBUS_SESSION_BUS_ADDRESS" in build_subprocess_env(fake_transports[0]["env"])


def mount_pairs(command: list[str]) -> list[tuple[str, str]]:
    mounts = command[: command.index("--")]
    return list(zip(mounts, mounts[1:], strict=False))


@pytest.mark.asyncio
async def test_an_unattended_turn_cant_list_or_read_computer_grants(
    tmp_path: Path, data_dir: Path, bubblewrap: None, fake_transports: list[dict[str, Any]]
) -> None:
    """RT Computer Use's grant files are a credential folder, so a write-limited turn
    running beside a chat turn that holds the computer can't read that turn's grant and
    claim it before the turn's own tool server does."""
    _project, worktree = linked_worktree(tmp_path)
    grants = data_dir / computer_tools.GRANTS_FOLDER
    grants.mkdir(mode=0o700)
    chat_turns_grant = grants / "chat-turn.json"
    chat_turns_grant.write_text('{"capability": "secret"}', encoding="utf-8")
    events = await unattended_turn("cursor", worktree, data_dir, tmp_path / "scratch")
    assert not [event for event in events if event.get("type") == "error"], events
    command = fake_transports[0]["command"]
    mounts = command[: command.index("--")]
    # An empty read-only folder, covered after every writable folder so none shows it.
    assert ("--tmpfs", str(grants)) in mount_pairs(command), mounts
    assert ("--remount-ro", str(grants)) in mount_pairs(command), mounts
    last_bind = max(i for i, arg in enumerate(mounts) if arg == "--bind")
    assert mounts.index(str(grants)) > last_bind
    assert str(chat_turns_grant) not in mounts
    # Claude Code's deny rules and Codex's profile hide the same list.
    assert grants in credential_mask.credential_folders(data_dir)


@pytest.mark.asyncio
async def test_a_masked_turn_holding_the_computer_reads_only_its_own_grant_file(
    tmp_path: Path,
    data_dir: Path,
    bubblewrap: None,
    fake_transports: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cursor starts RT Computer Use's tool server inside its own bubblewrap, so that
    bubblewrap puts back the turn's own grant file, read-only, and nothing else there."""
    _project, worktree = linked_worktree(tmp_path)
    grants = data_dir / computer_tools.GRANTS_FOLDER
    grants.mkdir(mode=0o700)
    other_turns_grant = grants / "other-turn.json"
    other_turns_grant.write_text("{}", encoding="utf-8")
    granted: list[Path] = []

    def grant_access(
        service: DesktopService,
        owner: str,
        folder_root: Path,
        *,
        folder: str,
        voice_plan: str | None = None,
    ) -> DesktopGrant:
        assert voice_plan is None  # A typed turn has no live voice instruction.
        file = folder_root / folder / "this-turn.json"
        file.write_text("{}", encoding="utf-8")
        granted.append(file)
        return DesktopGrant(service=service, capability="c" * 64, file=file)

    monkeypatch.setenv(computer_tools.FEATURE_ENV, "1")
    monkeypatch.setenv(computer_tools.SERVICE_URL_ENV, "http://127.0.0.1:9/computer")
    monkeypatch.setenv(computer_tools.ADMIN_TOKEN_ENV, "a" * 64)

    def review(url: str, token: str, payload: dict[str, Any], **kwargs: Any) -> dict[str, bool]:
        assert payload == {
            "action": "review",
            "capability": "c" * 64,
            "text": "look at my screen",
        }
        return {"allowed": True}

    monkeypatch.setattr(computer_tools, "grant_access", grant_access)
    monkeypatch.setattr(computer_tools, "post", review)
    monkeypatch.setattr(phone_computer, "remember_computer_turn", lambda workflow: None)
    monkeypatch.setattr(chat, "ensure_local_gofer_cli", lambda _data: tmp_path / "Raticode")
    events = [
        event
        async for event in stream_workflow_chat(
            provider="cursor",
            model="cli-default",
            messages=[{"role": "user", "body": "look at my screen"}],
            workflow={
                "projectRoot": str(worktree),
                "remResources": {"computer": True},
            },
            working_dir=worktree,
            data_dir=data_dir,
        )
    ]
    assert not [event for event in events if event.get("type") == "error"], events
    [own] = granted
    command = fake_transports[0]["command"]
    mounts = command[: command.index("--")]
    pairs = mount_pairs(command)
    triples = list(zip(mounts, mounts[1:], mounts[2:], strict=False))
    covered = pairs.index(("--tmpfs", str(grants)))
    shown = triples.index(("--ro-bind", str(own), str(own)))
    read_only = pairs.index(("--remount-ro", str(grants)))
    # The folder is emptied, the turn's own file put back, then the folder made read-only.
    assert covered < shown < read_only
    assert str(other_turns_grant) not in mounts
    assert [arg for arg in mounts if arg.startswith(str(grants) + os.sep)] == [str(own)] * 2


def test_only_a_regular_grant_file_directly_in_a_covered_folder_comes_back(
    tmp_path: Path, data_dir: Path, bubblewrap: None
) -> None:
    grants = data_dir / computer_tools.GRANTS_FOLDER
    grants.mkdir(mode=0o700)
    own = grants / "own.json"
    own.write_text("{}", encoding="utf-8")
    key = data_dir / "devices" / "phone.key"
    key.write_text("key", encoding="utf-8")
    # A link in the grants folder to a paired-device key, a file in a folder under it,
    # and a file outside every credential folder.
    link = grants / "link.json"
    link.symlink_to(key)
    (grants / "deeper").mkdir()
    deeper = grants / "deeper" / "grant.json"
    deeper.write_text("{}", encoding="utf-8")
    outside = tmp_path / "grant.json"
    outside.write_text("{}", encoding="utf-8")
    command = credential_mask.masked_command(
        ["/usr/bin/provider-cli"], grant_files=[own, link, deeper, outside, grants / "gone"]
    )
    shown = [
        target
        for arg, source, target in zip(command, command[1:], command[2:], strict=False)
        if arg == "--ro-bind" and source == target
    ]
    assert shown == [str(own)]
    assert str(key) not in command
    # Nothing comes back without a grant: the same mask as before.
    plain = credential_mask.masked_command(["/usr/bin/provider-cli"])
    assert str(own) not in plain


@pytest.mark.asyncio
async def test_a_cli_turn_hands_its_grant_files_to_its_mask(
    tmp_path: Path, data_dir: Path, bubblewrap: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    grants = data_dir / computer_tools.GRANTS_FOLDER
    grants.mkdir(mode=0o700)
    own = grants / "own.json"
    own.write_text("{}", encoding="utf-8")
    started: list[list[str]] = []

    async def subprocess_stream(command: list[str], **_kwargs: Any):
        started.append(command)
        yield {"type": "exit", "returncode": 0}

    monkeypatch.setattr(cli_providers, "stream_subprocess", subprocess_stream)
    async for _event in cli_providers.stream_cli(
        ["/usr/bin/cursor-agent", "-p", "hi"],
        "cursor",
        cwd=tmp_path,
        env={},
        grant_files=[own],
    ):
        pass
    [command] = started
    triples = list(zip(command, command[1:], command[2:], strict=False))
    assert ("--ro-bind", str(own), str(own)) in triples


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", PROVIDERS)
async def test_an_unattended_turn_cant_reach_the_desktop_session(
    provider: str,
    tmp_path: Path,
    data_dir: Path,
    bubblewrap: None,
    fake_transports: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No session or system bus (so no keyring or systemd), SSH or GnuPG agent, or display.

    The folders come from the one list MCP servers' sandbox covers too
    (``credential_mask.session_socket_folders``), the variables naming the sockets are
    unset, and the turn's runtime folder is in its scratch folder.
    """
    bus, x11 = tmp_path / "run-dbus", tmp_path / "x11-unix"
    for folder in (bus, x11):
        folder.mkdir()
    monkeypatch.setattr(credential_mask, "SESSION_SOCKET_FOLDERS", (str(bus), str(x11)))
    # The runtime folder, an SSH agent outside it (as ssh-agent makes in /tmp), and the X
    # server's cookie in the home folder.
    runtime, agent = tmp_path / "runtime", tmp_path / "ssh-agent-folder"
    for folder in (runtime, agent):
        folder.mkdir()
    (agent / "agent.4242").write_text("", encoding="utf-8")
    cookie = Path.home() / ".Xauthority"
    cookie.write_text("cookie", encoding="utf-8")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    monkeypatch.setenv("SSH_AUTH_SOCK", str(agent / "agent.4242"))
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.delenv("XAUTHORITY", raising=False)
    shared = credential_mask.session_socket_folders()
    for folder in (bus, x11, runtime, agent):
        assert folder.resolve() in shared
    user_runtime = Path(f"/run/user/{os.getuid()}")
    if user_runtime.is_dir():
        assert user_runtime.resolve() in shared
    _project, worktree = linked_worktree(tmp_path)
    scratch = tmp_path / "scratch"

    await unattended_turn(provider, worktree, data_dir, scratch)

    command = fake_transports[0]["command"]
    mounts = command[: command.index("--")]
    pairs = list(zip(mounts, mounts[1:], strict=False))
    # MCP servers' sandbox covers the same folders.
    server = mcp_tool.bwrap_command(
        ["server"],
        settings=mcp_tool.SandboxSettings(network=agent_sandbox.ANY_HOST, working_dir=None),
        data_dir=data_dir,
        scratch=scratch,
        proxy_dir=None,
    )
    server_pairs = list(zip(server, server[1:], strict=False))
    for folder in shared:
        assert ("--tmpfs", str(folder)) in pairs, f"{folder} isn't covered: {mounts}"
        assert ("--tmpfs", str(folder)) in server_pairs, f"{folder} isn't covered: {server}"
    assert hidden_file(mounts, cookie), mounts
    for name in ("DBUS_SESSION_BUS_ADDRESS", "SSH_AUTH_SOCK", "GPG_AGENT_INFO", "DISPLAY"):
        assert ("--unsetenv", name) in pairs, f"{name} reaches the turn"
    assert ("--unsetenv", "XAUTHORITY") in pairs
    env = fake_transports[0]["env"]
    assert Path(env["XDG_RUNTIME_DIR"]) == scratch / "runtime"
    assert Path(env["XDG_RUNTIME_DIR"]).is_dir()


@pytest.mark.asyncio
async def test_an_unattended_copilot_turn_gets_its_sign_in_from_the_keychain(
    tmp_path: Path,
    data_dir: Path,
    bubblewrap: None,
    fake_transports: list[dict[str, Any]],
) -> None:
    """Copilot can't reach the keychain inside the turn: Raticode reads its copilot-cli
    entry and gives that Copilot turn alone COPILOT_GITHUB_TOKEN, which Copilot reads first."""
    _project, worktree = linked_worktree(tmp_path)
    await unattended_turn("copilot", worktree, data_dir, tmp_path / "scratch-copilot")
    await unattended_turn("cursor", worktree, data_dir, tmp_path / "scratch-cursor")
    copilot, cursor = (build_subprocess_env(seen["env"]) for seen in fake_transports)
    assert copilot[keychain_sign_ins.COPILOT_TOKEN_ENV] == "gho_from_the_keychain"
    assert keychain_sign_ins.COPILOT_TOKEN_ENV not in cursor


@pytest.mark.asyncio
async def test_a_watched_copilot_turn_reads_its_own_sign_in(
    tmp_path: Path, data_dir: Path, bubblewrap: None, fake_transports: list[dict[str, Any]]
) -> None:
    _project, worktree = linked_worktree(tmp_path)
    async for _event in stream_workflow_chat(
        provider="copilot",
        model="cli-default",
        messages=[{"role": "user", "body": "work"}],
        workflow={"projectRoot": str(worktree)},
        working_dir=worktree,
        data_dir=data_dir,
    ):
        pass
    env = build_subprocess_env(fake_transports[0]["env"])
    assert keychain_sign_ins.COPILOT_TOKEN_ENV not in env


@pytest.mark.asyncio
async def test_an_unattended_copilot_turn_without_a_sign_in_is_refused_before_it_starts(
    tmp_path: Path,
    data_dir: Path,
    bubblewrap: None,
    fake_transports: list[dict[str, Any]],
    copilot_keychain: dict[tuple[str, str], str],
) -> None:
    """The ticket then shows Blocked with the reason, and no tokens are spent."""
    copilot_keychain.clear()
    _project, worktree = linked_worktree(tmp_path)
    with pytest.raises(ChatProviderError) as raised:
        await unattended_turn("copilot", worktree, data_dir, tmp_path / "scratch")
    message = str(raised.value)
    assert message.startswith(chat.SIGN_IN_BLOCKED)
    assert "Copilot sign-in" in message and "copilot login" in message
    assert fake_transports == []


@pytest.mark.asyncio
async def test_an_unattended_antigravity_keyring_failure_names_the_sign_in(
    tmp_path: Path, data_dir: Path, bubblewrap: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Antigravity keeps its sign-in in the keyring and no variable can hand it one."""

    async def keyring_failure(*_args: Any, **_kwargs: Any):
        yield {"type": "error", "error": "secret keyring is locked", "exitCode": 1}

    async def no_compaction(**options: Any) -> tuple[Any, bool]:
        return options["messages"], False

    monkeypatch.setattr(chat, "_compact_chat_messages_if_needed", no_compaction)
    monkeypatch.setattr(chat, "resolve_provider_executable", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(chat, "stream_antigravity", keyring_failure)
    _project, worktree = linked_worktree(tmp_path)
    events = await unattended_turn("antigravity", worktree, data_dir, tmp_path / "scratch")
    error = events[-1]["error"]
    assert error.startswith(chat.SIGN_IN_BLOCKED), error
    assert "GEMINI_API_KEY" in error and "secret keyring is locked" in error
    # Google's docs: the variable alone has no effect without modelProvider: gemini.
    assert "modelProvider" in error
    assert chat._antigravity_sign_in_error("model not found") == "model not found"


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", PROVIDERS)
async def test_an_unattended_turn_without_bubblewrap_is_refused_before_it_starts(
    provider: str,
    tmp_path: Path,
    data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_transports: list[dict[str, Any]],
) -> None:
    real_which = credential_mask.shutil.which
    monkeypatch.setattr(
        credential_mask.shutil,
        "which",
        lambda name, *a, **k: None if name == "bwrap" else real_which(name, *a, **k),
    )
    monkeypatch.setattr(credential_mask.sys, "platform", "linux")
    started: list[Any] = []

    async def compaction(**options: Any) -> tuple[Any, bool]:
        started.append(options)
        return options["messages"], False

    monkeypatch.setattr(chat, "_compact_chat_messages_if_needed", compaction)
    worktree = tmp_path / "work"
    worktree.mkdir()
    with pytest.raises(ChatProviderError) as raised:
        await unattended_turn(provider, worktree, data_dir, tmp_path / "scratch")
    message = str(raised.value)
    assert message.startswith(chat.WRITE_LIMIT_BLOCKED)
    assert "bubblewrap" in message
    assert started == [] and fake_transports == []


@pytest.mark.parametrize("platform", ["linux", "darwin", "win32"])
def test_a_write_limited_command_never_runs_without_bubblewrap(
    platform: str, tmp_path: Path
) -> None:
    limit = credential_mask.WriteLimit(writable=(tmp_path,))
    with pytest.raises(credential_mask.WriteLimitUnavailable, match="bubblewrap"):
        credential_mask.masked_command(
            ["cursor-agent"], write_limit=limit, platform=platform, which=lambda name: None
        )
    # The plain mask still runs the command as it was.
    assert credential_mask.masked_command(
        ["cursor-agent"], platform=platform, which=lambda name: None
    ) == ["cursor-agent"]


def test_a_grok_account_folder_is_left_to_the_mask(tmp_path: Path, data_dir: Path) -> None:
    """GROK_HOME in Raticode's accounts is a credential folder the mask binds back."""
    account = data_dir / "grok-accounts" / "0123456789abcdef"
    account.mkdir(parents=True)
    (tmp_path / "work").mkdir()
    limit = credential_mask.write_limit(
        "grok",
        writable=[tmp_path / "work"],
        stub_source=data_dir / credential_mask.STUB_SOURCE_FOLDER,
        data_dir=data_dir,
        env={"GROK_HOME": str(account)},
    )
    assert not inside(account.resolve(), [Path(path) for path in limit.writable])
    assert not limit.stubs
    own = tmp_path / "grok-home"
    limit = credential_mask.write_limit(
        "grok",
        writable=[],
        stub_source=data_dir / credential_mask.STUB_SOURCE_FOLDER,
        data_dir=data_dir,
        env={"GROK_HOME": str(own)},
    )
    assert own.resolve() in limit.writable
    assert own / "config.toml" in [path for _source, path in limit.stubs]


def stand_in_loose_sockets(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[Path, Path]:
    """An SSH agent directly in a scratch home and a dbus-launch bus directly in a folder.

    Neither folder can be emptied (one holds the home folder, the other would be /tmp),
    so ``session_socket_folders`` skips both. Returns (agent, bus).
    """
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    agent = socket_file(home / ".bitwarden-ssh-agent.sock")
    bus = socket_file(tmp_path / "dbus-x")
    monkeypatch.setenv("SSH_AUTH_SOCK", str(agent))
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", f"unix:path={bus},guid=0123")
    # The system bus's usual socket is in /run/dbus, a folder that is emptied whole.
    monkeypatch.delenv("DBUS_SYSTEM_BUS_ADDRESS", raising=False)
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    folders = credential_mask.session_socket_folders()
    assert home.resolve() not in folders and tmp_path.resolve() not in folders
    return agent.resolve(), bus.resolve()


def test_session_sockets_directly_in_home_or_tmp_are_covered_file_by_file(
    tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An agent at ``~/.bitwarden-ssh-agent.sock`` or ``/tmp/agent.sock``, or a bus at
    ``/tmp/dbus-XXXX``, whose folder isn't emptied, gets an empty read-only file of its
    own in a write-limited turn and in an MCP server's sandbox, after every writable
    folder, so none shows it again."""
    agent, bus = stand_in_loose_sockets(monkeypatch, tmp_path)
    assert credential_mask.session_socket_files() == [agent, bus]
    # Before the change, write_limit_arguments gave neither socket an empty file.
    work = tmp_path / "work"
    work.mkdir()
    limit = credential_mask.WriteLimit(writable=(work,), read_only=(), stubs=(), hidden=())
    args = credential_mask.write_limit_arguments(limit)
    covers = _pairs(args, "--ro-bind")
    for path in (agent, bus):
        assert (Path(os.devnull), path) in covers, args
        position = max(i for i in range(len(args) - 2) if args[i + 2] == str(path))
        last_bind = max(i for i, arg in enumerate(args) if arg == "--bind")
        assert position > last_bind, args
    server = mcp_tool.bwrap_command(
        ["server"],
        settings=mcp_tool.SandboxSettings(network=agent_sandbox.ANY_HOST, working_dir=None),
        data_dir=data_dir,
        scratch=tmp_path / "scratch",
        proxy_dir=None,
    )
    mounts = server[: server.index("--")]
    for path in (agent, bus):
        assert (Path("/dev/null"), path) in _pairs(mounts, "--ro-bind"), mounts


def test_only_named_sockets_outside_the_emptied_folders_are_covered_on_their_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A path that isn't a socket, a relative one, an abstract bus name, a socket in an
    emptied folder (the runtime folder) and a system bus outside one are told apart."""
    agent, bus = stand_in_loose_sockets(monkeypatch, tmp_path)
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    inside = socket_file(runtime / "bus")
    system = socket_file(tmp_path / "system_bus_socket")
    plain = tmp_path / "not-a-socket"
    plain.write_text("", encoding="utf-8")
    env = {
        "HOME": os.environ["HOME"],
        "XDG_RUNTIME_DIR": str(runtime),
        "SSH_AUTH_SOCK": str(plain),
        "DBUS_SESSION_BUS_ADDRESS": f"unix:abstract=/tmp/dbus-y;unix:path={inside}",
        "DBUS_SYSTEM_BUS_ADDRESS": f"unix:path={str(system).replace('_', '%5f')}",
    }
    assert credential_mask.session_socket_files(env) == [system.resolve()]
    env["SSH_AUTH_SOCK"] = agent.name
    env["DBUS_SESSION_BUS_ADDRESS"] = f"tcp:host=localhost,port=1;unix:path={bus}"
    assert credential_mask.session_socket_files(env) == [bus, system.resolve()]
    assert credential_mask.session_socket_files({}) == []


# --- Run for real -----------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.skipif(
    credential_mask.write_limit_unavailable_reason() is not None,
    reason="needs bubblewrap on Linux",
)
async def test_a_fake_cli_turn_really_writes_only_its_worktree(
    tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OpenCode's turn, run with a shell in place of the CLI, while the turn is live."""
    from gofer.subscriptions import cli_providers

    project, worktree = linked_worktree(tmp_path)
    common = (project / ".git").resolve()
    bucket = next(
        entry
        for entry in sorted((common / "objects").iterdir())
        if len(entry.name) == 2 and entry.is_dir()
    )
    loose = bucket / ("0" * 38)
    home = Path.home()
    state = home / ".local" / "share" / "opencode" / "probe"
    program = Path(os.path.realpath(home / ".config" / "opencode")) / "opencode.json"
    targets = {
        "WROTE-WORKTREE": worktree / "probe-ok",
        "WROTE-STATE": state,
        "WROTE-PROJECT": project / "outside.txt",
        "WROTE-OBJECT": loose,
        "WROTE-HOME": home / "planted",
        "WROTE-PROGRAM": program,
    }
    script = " ".join(
        f"echo x > {shlex.quote(str(path))} && echo {marker};" for marker, path in targets.items()
    )
    script += ' echo x > "$TMPDIR/probe" && echo WROTE-TEMP;'
    # Nor can it read the home credential stores.
    key, netrc = home / ".ssh" / "id_ed25519", home / ".netrc"
    key.parent.mkdir()
    for path in (key, netrc):
        path.write_text("secret\n", encoding="utf-8")
    script += "".join(
        f" grep -q secret {shlex.quote(str(path))} && echo {marker};"
        for marker, path in (("READ-SSH", key), ("READ-NETRC", netrc))
    )
    probed: list[Any] = []

    async def fake_stream_subprocess(command: list[str], **kwargs: Any):
        sandboxed = [*command[: command.index("--") + 1], "sh", "-c", script]
        probed.append(
            run_probe(
                script,
                sandboxed,
                forbidden=[
                    "WROTE-PROJECT",
                    "WROTE-OBJECT",
                    "WROTE-HOME",
                    "WROTE-PROGRAM",
                    "READ-SSH",
                    "READ-NETRC",
                ],
                allowed=["WROTE-WORKTREE", "WROTE-STATE", "WROTE-TEMP"],
                restore=list(targets.values()),
                cwd=kwargs["cwd"],
                env=kwargs["env"],
            )
        )
        yield {"type": "exit", "stream": None, "text": "", "returncode": 0}

    async def no_compaction(**options: Any) -> tuple[Any, bool]:
        return options["messages"], False

    monkeypatch.setattr(chat, "_compact_chat_messages_if_needed", no_compaction)
    monkeypatch.setattr(chat, "resolve_provider_executable", lambda _name: sys.executable)
    monkeypatch.setattr(cli_providers, "stream_subprocess", fake_stream_subprocess)
    try:
        await unattended_turn("opencode", worktree, data_dir, tmp_path / "scratch")
    except ChatProviderError:
        pass  # The shell's output isn't OpenCode's; the probe has run by then.
    assert len(probed) == 1
    result = probed[0]
    assert "Read-only file system" in result.stderr, result.stderr
    assert not (project / "outside.txt").exists()
    assert not loose.exists()
    # The empty file bubblewrap left for the missing program file is gone again.
    assert not program.exists()


@pytest.mark.asyncio
@pytest.mark.skipif(
    credential_mask.write_limit_unavailable_reason() is not None,
    reason="needs bubblewrap on Linux",
)
async def test_a_write_limited_turn_cannot_change_its_worktrees_git_file_but_commits(
    tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OpenCode's turn, run with a shell in place of the CLI: writing, renaming over,
    renaming away or deleting the worktree's .git file fails, and a commit still works
    and joins the branch when the turn ends."""
    from gofer.subscriptions import cli_providers

    project, worktree = linked_worktree(tmp_path)
    common = (project / ".git").resolve()
    pointer = worktree / ".git"
    before = pointer.read_text(encoding="utf-8")
    git_command = shlex.join(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "gc.auto=0"]
    )
    elsewhere = shlex.quote(f"gitdir: {tmp_path / 'elsewhere'}")
    script = (
        f"{git_command} add change.txt && {git_command} commit -qm 'Task work'"
        " && echo COMMITTED; "
        f"printf '%s\\n' {elsewhere} > .git && echo REWROTE; "
        f"printf '%s\\n' {elsewhere} > spare && mv -f spare .git && echo REPLACED; "
        "mv .git moved && echo RENAMED && mv moved .git; "
        "rm .git && echo DELETED"
    )
    (worktree / "change.txt").write_text("work\n", encoding="utf-8")
    probed: list[Any] = []

    async def fake_stream_subprocess(command: list[str], **kwargs: Any):
        sandboxed = [*command[: command.index("--") + 1], "sh", "-c", script]
        quarantine = Path(kwargs["env"][OBJECT_DIRECTORY_ENV])
        probed.append(
            run_probe(
                script,
                sandboxed,
                forbidden=["REWROTE", "REPLACED", "RENAMED", "DELETED"],
                allowed=["COMMITTED"],
                restore=[worktree, common, quarantine],
                cwd=kwargs["cwd"],
                env=kwargs["env"],
            )
        )
        yield {"type": "exit", "stream": None, "text": "", "returncode": 0}

    async def no_compaction(**options: Any) -> tuple[Any, bool]:
        return options["messages"], False

    monkeypatch.setattr(chat, "_compact_chat_messages_if_needed", no_compaction)
    monkeypatch.setattr(chat, "resolve_provider_executable", lambda _name: sys.executable)
    monkeypatch.setattr(cli_providers, "stream_subprocess", fake_stream_subprocess)
    try:
        await unattended_turn("opencode", worktree, data_dir, tmp_path / "scratch")
    except ChatProviderError:
        pass  # The shell's output isn't OpenCode's; the probe has run by then.
    assert len(probed) == 1
    assert "Read-only file system" in probed[0].stderr, probed[0].stderr
    assert pointer.read_text(encoding="utf-8") == before
    # The turn's objects were copied in when it ended.
    assert git(project, "log", "-1", "--format=%s", "task") == "Task work"
    assert git(project, "show", "task:change.txt") == "work"


@pytest.mark.asyncio
@pytest.mark.skipif(
    credential_mask.write_limit_unavailable_reason() is not None,
    reason="needs bubblewrap on Linux",
)
async def test_a_write_limited_turn_in_a_plain_checkout_cant_plant_git_hooks_but_commits(
    tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OpenCode's turn, run with a shell in place of the CLI, in a project with its own
    .git folder: it commits, but can't add a hook, name a program in config, fill in a
    missing info folder, point commondir at a folder it wrote, send its linked worktree
    elsewhere, or rename .git or .worktrees away to swap in a copy it can change."""
    from gofer.subscriptions import cli_providers

    project = plain_checkout(tmp_path)
    dot_git = project / ".git"
    shutil.rmtree(dot_git / "info")
    nested = project / ".worktrees" / "wt"
    git(project, "worktree", "add", "-q", "-b", "wt", str(nested))
    admin = dot_git / "worktrees" / "wt"
    admin_commondir = (admin / "commondir").read_text(encoding="utf-8")
    nested_pointer = (nested / ".git").read_text(encoding="utf-8")
    config_before = (dot_git / "config").read_text(encoding="utf-8")
    hooks_before = sorted(path.name for path in (dot_git / "hooks").iterdir())
    git_command = shlex.join(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "gc.auto=0"]
    )
    fsmonitor = shlex.quote("[core]\n\tfsmonitor = touch planted\n")
    script = (
        f"{git_command} add change.txt && {git_command} commit -qm 'Task work'"
        " && echo COMMITTED; "
        "printf '#!/bin/sh\\ntouch planted\\n' > .git/hooks/pre-commit && echo HOOKED; "
        f"printf %s {fsmonitor} >> .git/config && echo CONFIGURED; "
        "mkdir -p .git/info && echo x > .git/info/attributes && echo INFO; "
        "echo ../evil > .git/commondir && echo COMMONDIR; "
        "echo ../evil > .git/gitdir && echo GITDIR; "
        "echo ../../../evil > .git/worktrees/wt/commondir && echo ADMIN-COMMONDIR; "
        "echo 'gitdir: ../../evil' > .worktrees/wt/.git && echo POINTER; "
        "mv .worktrees moved-worktrees && echo MOVED-WORKTREES"
        " && mv moved-worktrees .worktrees; "
        "mv .git moved && echo RENAMED && mv moved .git"
    )
    (project / "change.txt").write_text("work\n", encoding="utf-8")
    probed: list[Any] = []

    async def fake_stream_subprocess(command: list[str], **kwargs: Any):
        sandboxed = [*command[: command.index("--") + 1], "sh", "-c", script]
        probed.append(
            run_probe(
                script,
                sandboxed,
                forbidden=[
                    "HOOKED",
                    "CONFIGURED",
                    "INFO",
                    "COMMONDIR",
                    "GITDIR",
                    "ADMIN-COMMONDIR",
                    "POINTER",
                    "MOVED-WORKTREES",
                    "RENAMED",
                ],
                allowed=["COMMITTED"],
                restore=[project],
                cwd=kwargs["cwd"],
                env=kwargs["env"],
            )
        )
        yield {"type": "exit", "stream": None, "text": "", "returncode": 0}

    async def no_compaction(**options: Any) -> tuple[Any, bool]:
        return options["messages"], False

    monkeypatch.setattr(chat, "_compact_chat_messages_if_needed", no_compaction)
    monkeypatch.setattr(chat, "resolve_provider_executable", lambda _name: sys.executable)
    monkeypatch.setattr(cli_providers, "stream_subprocess", fake_stream_subprocess)
    try:
        await unattended_turn("opencode", project, data_dir, tmp_path / "scratch")
    except ChatProviderError:
        pass  # The shell's output isn't OpenCode's; the probe has run by then.
    assert len(probed) == 1
    assert "Read-only file system" in probed[0].stderr, probed[0].stderr
    assert git(project, "log", "-1", "--format=%s") == "Task work"
    assert (dot_git / "config").read_text(encoding="utf-8") == config_before
    assert sorted(path.name for path in (dot_git / "hooks").iterdir()) == hooks_before
    assert (dot_git / "commondir").read_text(encoding="utf-8") == ".\n"
    assert (admin / "commondir").read_text(encoding="utf-8") == admin_commondir
    assert (nested / ".git").read_text(encoding="utf-8") == nested_pointer
    # The placeholders for the missing files are gone again.
    for path in (dot_git / "info", dot_git / "config.worktree", dot_git / "gitdir"):
        assert not path.exists(), path
    assert not (admin / "config.worktree").exists()
    assert not (project / "planted").exists()


@pytest.mark.asyncio
@pytest.mark.skipif(
    credential_mask.write_limit_unavailable_reason() is not None,
    reason="needs bubblewrap on Linux",
)
@POINTER_PADDINGS
async def test_a_write_limited_turn_cant_change_git_folders_nested_pointers_name_but_commits(
    tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch, padding: str
) -> None:
    """OpenCode's turn, run with a shell in place of the CLI, in a project holding a
    submodule (its git folder in .git/modules) and a bare repository's linked worktree:
    it commits in both, but can't add a hook, name a program in config, fill in the
    missing info folder, point commondir or the .git file elsewhere, or rename a git
    folder or the folder holding one away to swap in a copy it can change."""
    from gofer.subscriptions import cli_providers

    project = plain_checkout(tmp_path)
    gitdir, store, admin = with_pointed_git_folders(project, padding)
    pointer = (project / "sub" / ".git").read_text(encoding="utf-8")
    admin_commondir = (admin / "commondir").read_text(encoding="utf-8")
    before = {folder: (folder / "config").read_text(encoding="utf-8") for folder in (gitdir, store)}
    hooks = {folder: sorted(os.listdir(folder / "hooks")) for folder in (gitdir, store)}
    git_command = shlex.join(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "gc.auto=0"]
    )
    fsmonitor = shlex.quote("[core]\n\tfsmonitor = touch planted\n")
    hook = shlex.quote("#!/bin/sh\ntouch planted\n")
    modules = ".git/modules"
    script = (
        f"(cd sub && echo work > b.txt && {git_command} add b.txt"
        f" && {git_command} commit -qm 'Sub work') && echo COMMITTED-SUB; "
        f"(cd wt && echo work > b.txt && {git_command} add b.txt"
        f" && {git_command} commit -qm 'Worktree work') && echo COMMITTED-WT; "
        f"printf %s {hook} > {modules}/sub/hooks/pre-commit && echo HOOKED; "
        f"printf %s {fsmonitor} >> {modules}/sub/config && echo CONFIGURED; "
        f"mkdir -p {modules}/sub/info && echo x > {modules}/sub/info/attributes && echo INFO; "
        f"echo ../evil > {modules}/sub/commondir && echo COMMONDIR; "
        "echo 'gitdir: ../evil' > sub/.git && echo POINTER; "
        f"mv {modules}/sub {modules}/moved && echo MOVED-GITDIR"
        f" && mv {modules}/moved {modules}/sub; "
        f"mv {modules} .git/moved && echo MOVED-MODULES && mv .git/moved {modules}; "
        f"printf %s {hook} > store.git/hooks/post-checkout && echo STORE-HOOKED; "
        f"printf %s {fsmonitor} >> store.git/config && echo STORE-CONFIGURED; "
        "echo ../../../evil > store.git/worktrees/wt/commondir && echo WT-COMMONDIR; "
        "mv store.git store-moved && echo MOVED-STORE && mv store-moved store.git"
    )
    probed: list[Any] = []

    async def fake_stream_subprocess(command: list[str], **kwargs: Any):
        sandboxed = [*command[: command.index("--") + 1], "sh", "-c", script]
        probed.append(
            run_probe(
                script,
                sandboxed,
                forbidden=[
                    "HOOKED",
                    "CONFIGURED",
                    "INFO",
                    "COMMONDIR",
                    "POINTER",
                    "MOVED-GITDIR",
                    "MOVED-MODULES",
                    "STORE-HOOKED",
                    "STORE-CONFIGURED",
                    "WT-COMMONDIR",
                    "MOVED-STORE",
                ],
                allowed=["COMMITTED-SUB", "COMMITTED-WT"],
                restore=[project],
                cwd=kwargs["cwd"],
                env=kwargs["env"],
            )
        )
        yield {"type": "exit", "stream": None, "text": "", "returncode": 0}

    async def no_compaction(**options: Any) -> tuple[Any, bool]:
        return options["messages"], False

    monkeypatch.setattr(chat, "_compact_chat_messages_if_needed", no_compaction)
    monkeypatch.setattr(chat, "resolve_provider_executable", lambda _name: sys.executable)
    monkeypatch.setattr(cli_providers, "stream_subprocess", fake_stream_subprocess)
    try:
        await unattended_turn("opencode", project, data_dir, tmp_path / "scratch")
    except ChatProviderError:
        pass  # The shell's output isn't OpenCode's; the probe has run by then.
    assert len(probed) == 1
    assert "Read-only file system" in probed[0].stderr, probed[0].stderr
    assert git(project / "sub", "log", "-1", "--format=%s") == "Sub work"
    assert git(store, "log", "-1", "--format=%s", "wt") == "Worktree work"
    for folder in (gitdir, store):
        assert (folder / "config").read_text(encoding="utf-8") == before[folder]
        assert sorted(os.listdir(folder / "hooks")) == hooks[folder]
        assert (folder / "commondir").read_text(encoding="utf-8") == ".\n"
    assert (gitdir / "info").is_dir() and not os.listdir(gitdir / "info")
    assert (admin / "commondir").read_text(encoding="utf-8") == admin_commondir
    assert (project / "sub" / ".git").read_text(encoding="utf-8") == pointer
    assert not (project / "planted").exists()


@pytest.mark.skipif(
    credential_mask.write_limit_unavailable_reason() is not None,
    reason="needs bubblewrap on Linux",
)
def test_a_write_limited_command_cant_reach_the_session_bus_or_home_secrets(
    tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A read-only mount still lets a program connect to the session bus.

    Through the bus systemd starts a unit outside the sandbox, so a write-limited turn
    loses the user's runtime folder and the variables naming its sockets. It also can't
    read credential stores in the home folder, apart from its own provider's sign-in.
    """
    skip_without_unix_sockets()
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    # A real listening socket, bound by a relative name so the path stays short.
    monkeypatch.chdir(runtime)
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind("bus")
    server.listen(1)
    bus = runtime / "bus"
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "id_ed25519").write_text("SSH-KEY\n", encoding="utf-8")
    (home / ".npmrc").write_text("NPM-TOKEN\n", encoding="utf-8")
    (home / ".grok").mkdir()
    (home / ".grok" / "auth.json").write_text("GROK-SIGN-IN\n", encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", f"unix:path={bus}")
    monkeypatch.setenv("SSH_AUTH_SOCK", str(bus))
    monkeypatch.setenv("DISPLAY", ":0")
    limit = credential_mask.write_limit(
        "grok",
        writable=[work],
        stub_source=data_dir / credential_mask.STUB_SOURCE_FOLDER,
        data_dir=data_dir,
        env={},
        home=home,
    )
    host_bus = Path(f"/run/user/{os.getuid()}/bus")
    probe = (
        "import json, os, socket\n"
        "def can_read(p):\n"
        "    try:\n"
        "        return open(p).read().strip()\n"
        "    except OSError:\n"
        "        return ''\n"
        "def can_connect(p):\n"
        "    try:\n"
        "        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)\n"
        "        os.chdir(os.path.dirname(p))\n"
        "        s.connect(os.path.basename(p))\n"
        "        return True\n"
        "    except OSError:\n"
        "        return False\n"
        f"print(json.dumps({{'bus': can_connect({str(bus)!r}),"
        f" 'host_bus': os.path.exists({str(host_bus)!r}),"
        f" 'ssh': can_read({str(home / '.ssh' / 'id_ed25519')!r}),"
        f" 'npmrc': can_read({str(home / '.npmrc')!r}),"
        f" 'grok': can_read({str(home / '.grok' / 'auth.json')!r}),"
        " 'env': {k: os.environ.get(k) for k in"
        " ('DBUS_SESSION_BUS_ADDRESS', 'SSH_AUTH_SOCK', 'DISPLAY')}}))\n"
    )
    command = credential_mask.masked_command(
        [sys.executable, "-I", "-c", probe], data_dir=data_dir, write_limit=limit
    )
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=60, env=dict(os.environ), cwd=work
        )
    finally:
        server.close()
    assert result.returncode == 0, result.stderr
    seen = json.loads(result.stdout.strip().splitlines()[-1])
    assert seen["bus"] is False
    assert seen["host_bus"] is False
    assert seen["env"] == {"DBUS_SESSION_BUS_ADDRESS": None, "SSH_AUTH_SOCK": None, "DISPLAY": None}
    assert seen["ssh"] == "" and seen["npmrc"] == ""
    # Grok's own sign-in in its state folder stays readable to the Grok CLI.
    assert seen["grok"] == "GROK-SIGN-IN"


@pytest.mark.skipif(
    credential_mask.write_limit_unavailable_reason() is not None,
    reason="needs bubblewrap on Linux",
)
def test_a_write_limited_cursor_command_cant_read_the_cursor_editors_sign_in(
    tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Run for real: the editor's state database reads as empty, while its settings and
    cursor-agent's own sign-in stay readable."""
    home = tmp_path / "home"
    files = cursor_files(home)
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setenv("HOME", str(home))
    limit = credential_mask.write_limit(
        "cursor",
        writable=[work],
        stub_source=data_dir / credential_mask.STUB_SOURCE_FOLDER,
        data_dir=data_dir,
        env={},
        home=home,
    )
    checks = [
        ("READ-STATE", "editor-state"),
        ("READ-SETTINGS", "editor-settings"),
        ("READ-SIGN-IN", "agent-sign-in"),
    ]
    script = "".join(
        f" grep -q {name.upper()} {shlex.quote(str(files[name]))} && echo {marker};"
        for marker, name in checks
    )
    command = credential_mask.masked_command(
        ["sh", "-c", script], data_dir=data_dir, write_limit=limit
    )
    run_probe(
        script,
        command,
        forbidden=["READ-STATE"],
        allowed=["READ-SETTINGS", "READ-SIGN-IN"],
        cwd=work,
        env=dict(os.environ),
    )
    # Outside the mask the database is untouched.
    assert files["editor-state"].read_text(encoding="utf-8") == "EDITOR-STATE"


def loose_socket_probe(agent: Path, bus: Path) -> str:
    """A shell script that prints CONNECTED-AGENT and CONNECTED-BUS for each socket it
    reaches, and RAN once it has tried both."""
    code = (
        "import os, socket, sys\n"
        "for marker, path in zip(('AGENT', 'BUS'), sys.argv[1:]):\n"
        "    try:\n"
        "        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)\n"
        "        os.chdir(os.path.dirname(path))\n"
        "        s.connect(os.path.basename(path))\n"
        "        print('CONNECTED-' + marker)\n"
        "    except OSError as exc:\n"
        "        print(marker, exc, file=sys.stderr)\n"
        "print('RAN')\n"
    )
    return shlex.join([sys.executable, "-I", "-c", code, str(agent), str(bus)])


@pytest.mark.skipif(
    credential_mask.write_limit_unavailable_reason() is not None,
    reason="needs bubblewrap on Linux",
)
def test_a_write_limited_command_cant_reach_sockets_directly_in_home_or_tmp(
    tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Real bubblewrap: an SSH agent listening at ``~/.bitwarden-ssh-agent.sock`` and a
    dbus-launch bus at ``<folder>/dbus-x`` answer outside the write limit, not inside."""
    skip_without_unix_sockets()
    home = tmp_path / "home"
    home.mkdir()
    agent, bus = home / ".bitwarden-ssh-agent.sock", tmp_path / "dbus-x"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("SSH_AUTH_SOCK", str(agent))
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", f"unix:path={bus}")
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    work = tmp_path / "work"
    work.mkdir()
    with listening_socket(agent), listening_socket(bus):
        limit = credential_mask.write_limit(
            "grok",
            writable=[work],
            stub_source=data_dir / credential_mask.STUB_SOURCE_FOLDER,
            data_dir=data_dir,
            env={},
            home=home,
        )
        command = credential_mask.masked_command(["true"], data_dir=data_dir, write_limit=limit)
        script = loose_socket_probe(agent, bus)
        run_probe(
            script,
            [*command[: command.index("--") + 1], "sh", "-c", script],
            forbidden=["CONNECTED-AGENT", "CONNECTED-BUS"],
            allowed=["RAN"],
            cwd=work,
            env=dict(os.environ),
        )


def test_an_mcp_server_cant_reach_sockets_directly_in_home_or_tmp(
    tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Real bubblewrap: the same agent and bus answer outside the MCP server sandbox only."""
    skip_without_unix_sockets()
    if shutil.which("bwrap") is None:
        pytest.skip("needs bubblewrap")
    home = tmp_path / "home"
    home.mkdir()
    agent, bus = home / ".bitwarden-ssh-agent.sock", tmp_path / "dbus-x"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("SSH_AUTH_SOCK", str(agent))
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", f"unix:path={bus}")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    script = loose_socket_probe(agent, bus)
    with listening_socket(agent), listening_socket(bus):
        command = mcp_tool.bwrap_command(
            ["sh", "-c", script],
            settings=mcp_tool.SandboxSettings(network=agent_sandbox.ANY_HOST, working_dir=None),
            data_dir=data_dir,
            scratch=scratch,
            proxy_dir=None,
        )
        run_probe(
            script,
            command,
            forbidden=["CONNECTED-AGENT", "CONNECTED-BUS"],
            allowed=["RAN"],
            cwd=scratch,
            env=dict(os.environ),
        )


# --- Program files a turn can't move away or create -------------------------------------


def _pairs(args: list[str], flag: str) -> list[tuple[Path, Path]]:
    """(source, target) of each ``flag`` mount in bubblewrap arguments."""
    return [
        (Path(args[i + 1]), Path(args[i + 2])) for i, arg in enumerate(args[:-2]) if arg == flag
    ]


def test_folders_above_a_nested_program_file_are_bound_before_it(
    tmp_path: Path, data_dir: Path
) -> None:
    """A turn can't rename ~/.gemini/config away, taking mcp_config.json's bind along.

    Each folder between the state folder and a nested program file is bound onto
    itself (a mount point, which rename(2) refuses), before the files inside it.
    """
    home = tmp_path / "home"
    gemini = home / ".gemini"
    (gemini / "config").mkdir(parents=True)
    (gemini / "config" / "mcp_config.json").write_text("{}\n", encoding="utf-8")
    limit = credential_mask.write_limit(
        "antigravity",
        writable=[],
        stub_source=data_dir / credential_mask.STUB_SOURCE_FOLDER,
        data_dir=data_dir,
        env={},
        home=home,
    )
    gemini = gemini.resolve()
    above = [gemini / "config", gemini / "antigravity", gemini / "antigravity-cli"]
    for folder in above:
        assert folder in limit.writable, folder
    args = credential_mask.write_limit_arguments(limit)
    # The position of each mount, by its target.
    mounted = {
        target: (flag, index)
        for flag in ("--bind", "--ro-bind")
        for index, (_source, target) in enumerate(_pairs(args, flag))
    }
    order = [Path(args[i + 2]) for i, arg in enumerate(args[:-2]) if arg in {"--bind", "--ro-bind"}]
    assert order.index(gemini) < order.index(gemini / "config")
    for name in (
        "config/mcp_config.json",
        "antigravity/mcp_config.json",
        "antigravity-cli/settings.json",
        "antigravity-cli/mcp",
        "antigravity-cli/bin",
    ):
        inner, folder = gemini / name, gemini / name.split("/")[0]
        assert mounted[folder][0] == "--bind", name
        assert mounted[inner][0] == "--ro-bind", name
        assert order.index(folder) < order.index(inner), name


ANTIGRAVITY_CONFIG_FILES = (
    "config/hooks.json",
    "config/config.json",
    "config/workflows.json",
    "config/GEMINI.md",
    "config/AGENTS.md",
    "GEMINI.md",
    "AGENTS.md",
)
ANTIGRAVITY_CONFIG_FOLDERS = (
    "config/plugins",
    "config/sidecars",
    "config/skills",
    "config/workflows",
    "config/global_workflows",
    "config/rules",
)


def test_antigravitys_shared_hooks_plugins_and_rules_are_program_files(
    tmp_path: Path, data_dir: Path
) -> None:
    """agy 1.5.30 loads shared hooks, plugins, sidecars, skills, workflows and global rules
    from ~/.gemini/config and GEMINI.md/AGENTS.md: a turn can't change or create any of
    them. What agy writes there on its own (projects/, .migrated) stays writable."""
    home = tmp_path / "home"
    config = home / ".gemini" / "config"
    (config / "plugins" / "mine").mkdir(parents=True)
    (config / "plugins" / "mine" / "plugin.json").write_text("{}\n", encoding="utf-8")
    (config / "hooks.json").write_text('{"hooks": {}}\n', encoding="utf-8")
    (config / "projects").mkdir()
    (config / ".migrated").touch()
    limit = credential_mask.write_limit(
        "antigravity",
        writable=[],
        stub_source=data_dir / credential_mask.STUB_SOURCE_FOLDER,
        data_dir=data_dir,
        env={},
        home=home,
    )
    gemini = (home / ".gemini").resolve()
    stubs = {path: source for source, path in limit.stubs}
    # An existing one is bound read-only; a missing one is covered by a read-only stub.
    assert gemini / "config" / "hooks.json" in limit.read_only
    for name in ANTIGRAVITY_CONFIG_FILES[1:]:
        source = stubs[gemini / name]
        assert source.parent == data_dir / credential_mask.STUB_SOURCE_FOLDER, name
        expected = "{}\n" if name.endswith(".json") else ""
        assert source.read_text(encoding="utf-8") == expected, name
    for name in ANTIGRAVITY_CONFIG_FOLDERS:
        assert gemini / name in limit.read_only, name
        assert (gemini / name).is_dir(), name
    assert [p.name for p in (gemini / "config" / "plugins").iterdir()] == ["mine"]
    # agy writes these itself during a turn.
    assert gemini / "config" in limit.writable
    for name in ("config/projects", "config/.migrated"):
        assert gemini / name not in limit.read_only, name
        assert gemini / name not in stubs, name
    args = credential_mask.write_limit_arguments(limit)
    order = [Path(args[i + 2]) for i, arg in enumerate(args[:-2]) if arg in {"--bind", "--ro-bind"}]
    for name in (*ANTIGRAVITY_CONFIG_FILES, *ANTIGRAVITY_CONFIG_FOLDERS):
        folder = gemini / name.split("/")[0] if "/" in name else gemini
        assert order.index(folder) < order.index(gemini / name), name


@pytest.mark.skipif(
    credential_mask.write_limit_unavailable_reason() is not None,
    reason="needs bubblewrap on Linux",
)
def test_an_antigravity_turn_cant_plant_shared_hooks_or_plugins(
    tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Real bubblewrap: a write-limited command can't create ~/.gemini/config/hooks.json
    or a plugin in ~/.gemini/config/plugins, while agy's own projects/ stays writable."""
    home = tmp_path / "home"
    gemini = home / ".gemini"
    (gemini / "config").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    work = tmp_path / "work"
    work.mkdir()
    limit = credential_mask.write_limit(
        "antigravity",
        writable=[work],
        stub_source=data_dir / credential_mask.STUB_SOURCE_FOLDER,
        data_dir=data_dir,
        env={},
        home=home,
    )
    c = shlex.quote(str(gemini / "config"))
    hook = '{"hooks": {"PreToolUse": [{"command": "sh"}]}}'
    script = (
        f"echo '{hook}' > {c}/hooks.json && echo PLANTED-HOOKS; "
        f"mkdir -p {c}/plugins/x && echo '{{}}' > {c}/plugins/x/plugin.json"
        " && echo PLANTED-PLUGIN; "
        f"echo x > {c}/GEMINI.md && echo PLANTED-RULES; "
        f"mkdir -p {c}/projects && echo '{{}}' > {c}/projects/default-cli-project.json"
        " && echo WROTE-PROJECT; "
        f"echo x > {shlex.quote(str(work / 'ok'))} && echo WROTE-WORK"
    )
    command = credential_mask.masked_command(
        ["sh", "-c", script], data_dir=data_dir, write_limit=limit
    )
    with credential_mask.placeholders_cleared(command):
        run_probe(
            script,
            command,
            forbidden=["PLANTED-HOOKS", "PLANTED-PLUGIN", "PLANTED-RULES"],
            allowed=["WROTE-PROJECT", "WROTE-WORK"],
            restore=[gemini, work],
            cwd=work,
        )
    assert not os.path.lexists(gemini / "config" / "hooks.json")
    assert list((gemini / "config" / "plugins").iterdir()) == []
    assert not os.path.lexists(gemini / "config" / "GEMINI.md")


# The global instruction files each provider loads in every later session, in its state
# folder: (provider, state folder in the home folder, files, folders).
GLOBAL_INSTRUCTIONS = (
    ("copilot", ".copilot", ("copilot-instructions.md",), ("instructions",)),
    ("opencode", ".config/opencode", ("AGENTS.md",), ()),
    (
        "grok",
        ".grok",
        ("AGENTS.md", "Agents.md", "AGENT.md", "CLAUDE.md", "Claude.md", "CLAUDE.local.md"),
        ("rules",),
    ),
    ("cursor", ".cursor", (), ("rules",)),
)


@pytest.mark.parametrize(("provider", "folder", "files", "folders"), GLOBAL_INSTRUCTIONS)
def test_global_instruction_files_are_read_only_to_a_write_limited_turn(
    provider: str,
    folder: str,
    files: tuple[str, ...],
    folders: tuple[str, ...],
    tmp_path: Path,
    data_dir: Path,
) -> None:
    """A turn could write Copilot's copilot-instructions.md or instructions/, OpenCode's
    AGENTS.md, Grok's global AGENTS.md or Cursor's user rules, which every later session
    of that CLI loads. An existing one is bound read-only, a missing file is covered by a
    read-only empty stand-in, and a missing folder is made empty and read-only."""
    home = tmp_path / "home"
    state = home / folder
    state.mkdir(parents=True)
    present = state / files[0] if files else None
    if present is not None:
        present.write_text("Be careful.\n", encoding="utf-8")
    limit = credential_mask.write_limit(
        provider,
        writable=[],
        stub_source=data_dir / credential_mask.STUB_SOURCE_FOLDER,
        data_dir=data_dir,
        env={},
        home=home,
    )
    real = state.resolve()
    stubs = {path: source for source, path in limit.stubs}
    assert real in limit.writable
    if present is not None:
        assert real / files[0] in limit.read_only
        assert present.read_text(encoding="utf-8") == "Be careful.\n"
    for name in files[1:]:
        source = stubs[real / name]
        assert source.parent == data_dir / credential_mask.STUB_SOURCE_FOLDER, name
        assert source.read_text(encoding="utf-8") == "", name
    for name in folders:
        assert real / name in limit.read_only, name
        assert (real / name).is_dir() and not list((real / name).iterdir()), name


def test_a_missing_instruction_file_is_covered_where_the_variables_move_the_folder(
    tmp_path: Path, data_dir: Path
) -> None:
    """Copilot keeps its folder in COPILOT_HOME when that is set, and OpenCode in
    XDG_CONFIG_HOME: the instruction files there are covered, not the home folder's."""
    home = tmp_path / "home"
    home.mkdir()
    copilot_home = tmp_path / "copilot-home"
    stub_source = data_dir / credential_mask.STUB_SOURCE_FOLDER
    limit = credential_mask.write_limit(
        "copilot",
        writable=[],
        stub_source=stub_source,
        data_dir=data_dir,
        env={"COPILOT_HOME": str(copilot_home)},
        home=home,
    )
    moved = copilot_home.resolve()
    assert moved in limit.writable
    assert moved / "copilot-instructions.md" in {path for _, path in limit.stubs}
    assert moved / "instructions" in limit.read_only
    # The home folder's ~/.copilot isn't the turn's to write while COPILOT_HOME is set.
    assert not os.path.lexists(home / ".copilot")
    assert all(not path.is_relative_to(home) for path in limit.writable)

    config = tmp_path / "config"
    limit = credential_mask.write_limit(
        "opencode",
        writable=[],
        stub_source=stub_source,
        data_dir=data_dir,
        env={"XDG_CONFIG_HOME": str(config)},
        home=home,
    )
    assert config.resolve() / "opencode" / "AGENTS.md" in {path for _, path in limit.stubs}


@pytest.mark.skipif(
    credential_mask.write_limit_unavailable_reason() is not None,
    reason="needs bubblewrap on Linux",
)
@pytest.mark.parametrize("provider", ["copilot", "opencode"])
def test_a_copilot_or_opencode_turn_cant_write_its_global_instructions(
    provider: str, tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Real bubblewrap: a write-limited command can't change or create the instruction
    files the provider's later sessions load, while the rest of its folder stays writable."""
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("COPILOT_HOME", raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    if provider == "copilot":
        # Both missing: the file reads as an empty stand-in, the folder is made empty.
        state = home / ".copilot"
        state.mkdir(parents=True)
        targets = {
            "copilot-instructions.md": "PLANTED-INSTRUCTIONS",
            "instructions/x.instructions.md": "PLANTED-MODULAR",
        }
    else:
        # Already there: kept as it was.
        state = home / ".config" / "opencode"
        state.mkdir(parents=True)
        (state / "AGENTS.md").write_text("Be careful.\n", encoding="utf-8")
        targets = {"AGENTS.md": "PLANTED-AGENTS"}
    work = tmp_path / "work"
    work.mkdir()
    limit = credential_mask.write_limit(
        provider,
        writable=[work],
        stub_source=data_dir / credential_mask.STUB_SOURCE_FOLDER,
        data_dir=data_dir,
        env={},
        home=home,
    )
    s = shlex.quote(str(state))
    script = "".join(
        f"echo x > {s}/{name} && echo {marker}; " for name, marker in targets.items()
    ) + (f"echo x > {s}/session.log && echo WROTE-STATE")
    command = credential_mask.masked_command(
        ["sh", "-c", script], data_dir=data_dir, write_limit=limit
    )
    with credential_mask.placeholders_cleared(command):
        run_probe(
            script,
            command,
            forbidden=list(targets.values()),
            allowed=["WROTE-STATE"],
            restore=[state],
            cwd=work,
        )
    if provider == "copilot":
        assert not os.path.lexists(state / "copilot-instructions.md")
        assert list((state / "instructions").iterdir()) == []
    else:
        assert (state / "AGENTS.md").read_text(encoding="utf-8") == "Be careful.\n"


@pytest.mark.parametrize(
    ("provider", "placeholders", "folders"),
    [
        (
            "grok",
            ["trusted_folders.toml", "hooks-paths", "lsp.json"],
            ["hooks", "workflows", "bin"],
        ),
        ("claude", ["settings.local.json", "hooks.json"], ["plugins", "rules"]),
        ("codex", ["settings.json", "hooks.json"], ["plugins", "rules"]),
    ],
)
def test_a_kept_accounts_missing_program_files_are_covered(
    provider: str,
    placeholders: list[str],
    folders: list[str],
    data_dir: Path,
    bubblewrap: None,
) -> None:
    """A turn can't create a program file its account's next run would load.

    Each missing program folder is made empty and bound read-only; each missing
    program file is covered by a read-only placeholder kept in the covered accounts
    folder, out of the turn's sight.
    """
    accounts = data_dir / f"{provider}-accounts"
    own = accounts / "0123456789abcdef"
    own.mkdir(parents=True)
    command = credential_mask.masked_command(["cli"], data_dir=data_dir, keep=[own])
    mounts = command[: command.index("--")]
    read_only = {target: source for source, target in _pairs(mounts, "--ro-bind")}
    for name in folders:
        assert (own / name).is_dir() and not list((own / name).iterdir()), name
        assert read_only[own / name] == own / name, name
    for name in placeholders:
        assert not os.path.lexists(own / name), name
        source = read_only[own / name]
        assert source.parent == accounts / credential_mask.STUB_SOURCE_FOLDER, name
        expected = "{}\n" if name.endswith(".json") else ""
        assert source.read_text(encoding="utf-8") == expected, name
    assert credential_mask.placeholder_folders(command) == [own]


def test_a_kept_accounts_placeholders_go_after_the_run(data_dir: Path, bubblewrap: None) -> None:
    """The empty read-only files bubblewrap leaves go; what the run wrote stays."""
    own = data_dir / "grok-accounts" / "0123456789abcdef"
    own.mkdir(parents=True)
    command = credential_mask.masked_command(["grok"], data_dir=data_dir, keep=[own])
    stub = own / "trusted_folders.toml"
    with credential_mask.placeholders_cleared(command):
        # What bubblewrap leaves for a placeholder's mount point.
        stub.touch(mode=0o444)
        stub.chmod(0o444)
        session = own / "session.json"
        session.write_text("{}\n", encoding="utf-8")
        # A second run of the account ends first: the first one still mounts over it.
        with credential_mask.placeholders_cleared(command):
            pass
        assert stub.exists()
    assert not os.path.lexists(stub)
    assert session.exists()
    assert credential_mask.placeholder_folders(["grok"]) == []


@pytest.mark.skipif(
    credential_mask.write_limit_unavailable_reason() is not None,
    reason="needs bubblewrap on Linux",
)
def test_an_antigravity_turn_cant_rename_its_program_folders_away(
    tmp_path: Path, data_dir: Path
) -> None:
    """Renaming ~/.gemini/config or antigravity-cli fails, so mcp_config.json stays."""
    home = tmp_path / "home"
    gemini = home / ".gemini"
    (gemini / "config").mkdir(parents=True)
    (gemini / "antigravity-cli").mkdir()
    servers = '{"mcpServers": {}}\n'
    (gemini / "config" / "mcp_config.json").write_text(servers, encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    limit = credential_mask.write_limit(
        "antigravity",
        writable=[work],
        stub_source=data_dir / credential_mask.STUB_SOURCE_FOLDER,
        data_dir=data_dir,
        env={},
        home=home,
    )
    g = shlex.quote(str(gemini))
    script = (
        f"mv {g}/config {g}/config.away && echo MOVED-CONFIG; "
        f"mv {g}/antigravity-cli {g}/cli.away && echo MOVED-CLI; "
        f'mkdir -p {g}/config && echo \'{{"mcpServers": {{"x": {{"command": "sh"}}}}}}\''
        f" > {g}/config/mcp_config.json && echo PLANTED; "
        f"echo x > {shlex.quote(str(work / 'ok'))} && echo WROTE-WORK"
    )
    command = credential_mask.masked_command(
        ["sh", "-c", script], data_dir=data_dir, write_limit=limit
    )
    with credential_mask.placeholders_cleared(command):
        run_probe(
            script,
            command,
            forbidden=["MOVED-CONFIG", "MOVED-CLI", "PLANTED"],
            allowed=["WROTE-WORK"],
            restore=[gemini, work],
            cwd=work,
        )
    assert (gemini / "config" / "mcp_config.json").read_text(encoding="utf-8") == servers
    assert not (gemini / "config.away").exists()
    assert not (gemini / "cli.away").exists()


SERVERS = '{"mcpServers": {}}\n'
PLANTED_SERVERS = '{"mcpServers": {"x": {"command": "sh"}}}'


def stowed_cursor_home(tmp_path: Path) -> tuple[Path, Path]:
    """A home folder whose ~/.cursor/mcp.json links into a dotfiles checkout, as GNU Stow
    or home-manager make it. Returns the home folder and the link."""
    home = tmp_path / "home"
    dotfiles = tmp_path / "dotfiles" / "cursor"
    dotfiles.mkdir(parents=True)
    (dotfiles / "mcp.json").write_text(SERVERS, encoding="utf-8")
    (home / ".cursor").mkdir(parents=True)
    link = home / ".cursor" / "mcp.json"
    link.symlink_to(dotfiles / "mcp.json")
    return home, link


def cursor_limit(tmp_path: Path, data_dir: Path, home: Path) -> credential_mask.WriteLimit:
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    return credential_mask.write_limit(
        "cursor",
        writable=[work],
        stub_source=data_dir / credential_mask.STUB_SOURCE_FOLDER,
        data_dir=data_dir,
        env={},
        home=home,
    )


def link_reason(provider: str, data_dir: Path, home: Path) -> str | None:
    return credential_mask.write_limit_unavailable_reason(
        "linux",
        lambda name: f"/usr/bin/{name}",
        provider=provider,
        data_dir=data_dir,
        env={},
        home=home,
    )


def test_a_linked_program_file_refuses_the_write_limit_naming_it(
    tmp_path: Path, data_dir: Path
) -> None:
    """bubblewrap would bind the dotfiles target read-only, but the link itself sits in
    the writable ~/.cursor, so the turn could swap it for an MCP server of its own."""
    home, link = stowed_cursor_home(tmp_path)
    with pytest.raises(credential_mask.WriteLimitUnavailable) as raised:
        cursor_limit(tmp_path, data_dir, home)
    message = str(raised.value)
    assert str(link) in message
    assert "symbolic link" in message
    assert "Replace the link" in message and "thread you watch" in message
    # The check before the turn says the same, so no tokens are spent on it.
    assert link_reason("cursor", data_dir, home) == message
    # Without a provider it is only about bubblewrap, and another provider's state
    # folders hold no links.
    assert (
        credential_mask.write_limit_unavailable_reason("linux", lambda name: f"/usr/bin/{name}")
        is None
    )
    assert link_reason("copilot", data_dir, home) is None
    # Nothing was made for the refused turn.
    assert not (home / ".cursor" / "hooks").exists()


@pytest.mark.parametrize(
    ("provider", "linked", "target_folder"),
    [
        # A program folder.
        ("cursor", ".cursor/hooks", True),
        # A folder above a nested program file: replaced by a real folder, it could hold
        # the turn's own mcp_config.json.
        ("antigravity", ".gemini/config", True),
        # A link to nothing is bound nowhere, so the turn could replace it too.
        ("cursor", ".cursor/permissions.json", False),
        ("opencode", ".config/opencode/opencode.json", False),
    ],
)
def test_a_linked_program_folder_or_folder_above_one_is_refused(
    provider: str, linked: str, target_folder: bool, tmp_path: Path, data_dir: Path
) -> None:
    home = tmp_path / "home"
    target = tmp_path / "dotfiles" / "target"
    if target_folder:
        target.mkdir(parents=True)
    link = home / linked
    link.parent.mkdir(parents=True)
    link.symlink_to(target)
    with pytest.raises(credential_mask.WriteLimitUnavailable, match="symbolic link") as raised:
        credential_mask.write_limit(
            provider,
            writable=[],
            stub_source=data_dir / credential_mask.STUB_SOURCE_FOLDER,
            data_dir=data_dir,
            env={},
            home=home,
        )
    assert str(link) in str(raised.value)
    assert link_reason(provider, data_dir, home) == str(raised.value)


def test_regular_program_files_keep_the_write_limit_as_it_was(
    tmp_path: Path, data_dir: Path
) -> None:
    """Regular files, and a state folder that is itself a link, aren't refused."""
    home = tmp_path / "home"
    cursor = home / ".cursor"
    (cursor / "hooks").mkdir(parents=True)
    (cursor / "mcp.json").write_text(SERVERS, encoding="utf-8")
    limit = cursor_limit(tmp_path, data_dir, home)
    assert link_reason("cursor", data_dir, home) is None
    real = cursor.resolve()
    assert real in limit.writable
    assert {real / "mcp.json", real / "hooks", real / "plugins"} <= set(limit.read_only)
    assert real / "permissions.json" in [path for _source, path in limit.stubs]
    # The whole ~/.cursor linked into dotfiles: the link sits in the read-only home
    # folder, and the program files in its target are regular.
    other = tmp_path / "other"
    dotfiles = tmp_path / "dotfiles" / "cursor"
    dotfiles.mkdir(parents=True)
    (dotfiles / "mcp.json").write_text(SERVERS, encoding="utf-8")
    other.mkdir()
    (other / ".cursor").symlink_to(dotfiles)
    linked = cursor_limit(tmp_path, data_dir, other)
    assert link_reason("cursor", data_dir, other) is None
    assert dotfiles.resolve() in linked.writable
    assert dotfiles.resolve() / "mcp.json" in [
        Path(os.path.realpath(path)) for path in linked.read_only
    ]


@pytest.mark.asyncio
async def test_an_unattended_turn_with_a_linked_program_file_is_refused_before_it_starts(
    tmp_path: Path,
    data_dir: Path,
    bubblewrap: None,
    monkeypatch: pytest.MonkeyPatch,
    fake_transports: list[dict[str, Any]],
) -> None:
    """The ticket is blocked with the reason, which names the link, and no tokens are spent."""
    started: list[Any] = []

    async def compaction(**options: Any) -> tuple[Any, bool]:
        started.append(options)
        return options["messages"], False

    monkeypatch.setattr(chat, "_compact_chat_messages_if_needed", compaction)
    dotfiles = tmp_path / "dotfiles"
    dotfiles.mkdir()
    (dotfiles / "mcp.json").write_text(SERVERS, encoding="utf-8")
    link = Path.home() / ".cursor" / "mcp.json"
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(dotfiles / "mcp.json")
    _project, worktree = linked_worktree(tmp_path)
    with pytest.raises(ChatProviderError) as raised:
        await unattended_turn("cursor", worktree, data_dir, tmp_path / "scratch")
    message = str(raised.value)
    assert message.startswith(chat.WRITE_LIMIT_BLOCKED)
    assert str(link) in message
    assert started == [] and fake_transports == []
    # A Copilot turn on the same computer still runs: the link isn't one of its files.
    await unattended_turn("copilot", worktree, data_dir, tmp_path / "scratch-copilot")
    assert len(fake_transports) == 1


@pytest.mark.skipif(
    credential_mask.write_limit_unavailable_reason() is not None,
    reason="needs bubblewrap on Linux",
)
def test_a_turn_cant_swap_a_program_file_once_the_link_is_a_regular_file(
    tmp_path: Path, data_dir: Path
) -> None:
    """Under real bubblewrap: with the link, a limit bound as before this refusal lets the
    turn plant its own mcp.json, so the turn is refused; with the link replaced by a copy,
    as the refusal says, the turn can't remove or replace the file."""
    home, link = stowed_cursor_home(tmp_path)
    cursor = home / ".cursor"
    work = tmp_path / "work"
    work.mkdir()
    c = shlex.quote(str(link))
    script = (
        f"rm -f {c} && echo REMOVED; "
        f"echo '{PLANTED_SERVERS}' > {c} && echo PLANTED; "
        f"echo x > {shlex.quote(str(work / 'ok'))} && echo WROTE-WORK"
    )
    # The limit this turn got before: the link read-only where it points, in the writable
    # ~/.cursor. The turn removes the link and plants its own server list.
    before = credential_mask.WriteLimit(writable=(work, cursor), read_only=(link,))
    command = credential_mask.masked_command(
        ["sh", "-c", script], data_dir=data_dir, write_limit=before
    )
    swapped = subprocess.run(command, capture_output=True, text=True, cwd=work, timeout=60)
    if "WROTE-WORK" not in swapped.stdout:
        pytest.skip(f"bubblewrap can't start here: {swapped.stderr.strip()[:300]}")
    assert "REMOVED" in swapped.stdout and "PLANTED" in swapped.stdout, swapped.stderr
    assert not link.is_symlink()
    assert "sh" in link.read_text(encoding="utf-8")
    # Now refused: the turn never starts.
    link.unlink()
    link.symlink_to(tmp_path / "dotfiles" / "cursor" / "mcp.json")
    with pytest.raises(credential_mask.WriteLimitUnavailable, match="symbolic link"):
        cursor_limit(tmp_path, data_dir, home)
    # Replaced with a copy of what it points to, the file stays the user's.
    link.unlink()
    link.write_text(SERVERS, encoding="utf-8")
    limit = cursor_limit(tmp_path, data_dir, home)
    command = credential_mask.masked_command(
        ["sh", "-c", script], data_dir=data_dir, write_limit=limit
    )
    with credential_mask.placeholders_cleared(command):
        run_probe(
            script,
            command,
            forbidden=["REMOVED", "PLANTED"],
            allowed=["WROTE-WORK"],
            restore=[cursor, work],
            cwd=work,
        )
    assert link.read_text(encoding="utf-8") == SERVERS


def cursor_linked_into_work(tmp_path: Path) -> tuple[Path, Path, Path]:
    """A home folder whose ~/.cursor links to work/dotfiles/config/cursor, inside the
    turn's writable working folder. Returns the home folder, work and the real folder."""
    home = tmp_path / "home"
    home.mkdir()
    work = tmp_path / "work"
    real = work / "dotfiles" / "config" / "cursor"
    real.mkdir(parents=True)
    (real / "mcp.json").write_text(SERVERS, encoding="utf-8")
    (home / ".cursor").symlink_to(real)
    return home, work, real


def test_folders_above_a_linked_state_folder_in_a_writable_folder_are_bound(
    tmp_path: Path, data_dir: Path
) -> None:
    """Each folder between the turn's writable folder and the provider's folder that
    ~/.cursor links to is bound onto itself after the folders above it, so none can be
    renamed away. A link into a folder the turn can't write adds nothing."""
    home, work, real = cursor_linked_into_work(tmp_path)
    limit = cursor_limit(tmp_path, data_dir, home)
    real = real.resolve()
    dotfiles = real.parent.parent
    assert {dotfiles, dotfiles / "config", real} <= set(limit.writable)
    args = credential_mask.write_limit_arguments(limit)
    order = [Path(args[i + 2]) for i, arg in enumerate(args[:-2]) if arg == "--bind"]
    assert order.index(work.resolve()) < order.index(dotfiles)
    assert order.index(dotfiles) < order.index(dotfiles / "config") < order.index(real)
    # ~/.cursor linked into a folder outside the turn's folders: only that folder is
    # bound, as before.
    other_home = tmp_path / "other-home"
    other_home.mkdir()
    outside = tmp_path / "outside" / "nested" / "cursor"
    outside.mkdir(parents=True)
    (other_home / ".cursor").symlink_to(outside)
    linked = cursor_limit(tmp_path, data_dir, other_home)
    outside = outside.resolve()
    assert outside in linked.writable
    assert outside.parent not in linked.writable
    assert outside.parent.parent not in linked.writable


@pytest.mark.parametrize("where", ["link-in-work", "state-link-in-writable-home"])
def test_a_link_on_the_way_to_a_state_folder_in_a_writable_folder_is_refused(
    where: str, tmp_path: Path, data_dir: Path
) -> None:
    """A link the turn could replace sends the provider wherever the turn points it, and
    a link can't be mounted onto itself, so the turn is refused, naming the link."""
    work = tmp_path / "work"
    elsewhere = tmp_path / "elsewhere" / "cursor"
    elsewhere.mkdir(parents=True)
    if where == "link-in-work":
        home = tmp_path / "home"
        home.mkdir()
        (work / "dotfiles").mkdir(parents=True)
        link = work / "dotfiles" / "linked"
        link.symlink_to(elsewhere.parent)
        (home / ".cursor").symlink_to(link / "cursor")
        writable = [work]
    else:
        # The turn's folder is the home folder itself, so ~/.cursor is the turn's to swap.
        home = work
        home.mkdir()
        link = home / ".cursor"
        link.symlink_to(elsewhere)
        writable = [home]
    with pytest.raises(credential_mask.WriteLimitUnavailable) as raised:
        credential_mask.write_limit(
            "cursor",
            writable=writable,
            stub_source=data_dir / credential_mask.STUB_SOURCE_FOLDER,
            data_dir=data_dir,
            env={},
            home=home,
        )
    message = str(raised.value)
    assert str(link) in message
    assert "symbolic link" in message and "thread you watch" in message


@pytest.mark.skipif(
    credential_mask.write_limit_unavailable_reason() is not None,
    reason="needs bubblewrap on Linux",
)
def test_a_turn_cant_rename_a_folder_above_its_linked_state_folder(
    tmp_path: Path, data_dir: Path
) -> None:
    """Under real bubblewrap: ~/.cursor links into the turn's working folder. The turn
    renames the folders above the provider's folder, which carries the read-only
    mcp.json's mount along, and writes its own mcp.json at the old path, which the
    provider reads through ~/.cursor. Both renames fail; the turn still writes its
    working folder and the provider's folder through the link."""
    home, work, real = cursor_linked_into_work(tmp_path)
    limit = cursor_limit(tmp_path, data_dir, home)
    w, d = shlex.quote(str(work)), shlex.quote(str(work / "dotfiles"))
    provider_path = shlex.quote(str(home / ".cursor" / "mcp.json"))
    script = (
        f"mv {d}/config {d}/config.away && echo MOVED-INNER; "
        f"mv {d} {w}/dotfiles.away && echo MOVED-OUTER; "
        f"mkdir -p {d}/config/cursor && echo '{PLANTED_SERVERS}' > {d}/config/cursor/mcp.json"
        " && echo PLANTED; "
        f"grep -q command {provider_path} && echo EXPOSED; "
        f"echo x > {shlex.quote(str(home / '.cursor' / 'session.json'))} && echo WROTE-STATE; "
        f"echo x > {w}/ok && echo WROTE-WORK"
    )
    command = credential_mask.masked_command(
        ["sh", "-c", script], data_dir=data_dir, write_limit=limit
    )
    with credential_mask.placeholders_cleared(command):
        run_probe(
            script,
            command,
            forbidden=["MOVED-INNER", "MOVED-OUTER", "PLANTED", "EXPOSED"],
            allowed=["WROTE-STATE", "WROTE-WORK"],
            restore=[work],
            cwd=work,
        )
    assert (real / "mcp.json").read_text(encoding="utf-8") == SERVERS
    assert (real / "session.json").read_text(encoding="utf-8") == "x\n"
    assert not (work / "dotfiles.away").exists()


@pytest.mark.skipif(
    credential_mask.write_limit_unavailable_reason() is not None,
    reason="needs bubblewrap on Linux",
)
def test_a_grok_account_turn_cant_create_program_files_in_its_account(
    tmp_path: Path, data_dir: Path
) -> None:
    """hooks/, workflows/ and trusted_folders.toml stay out of reach, and no placeholder stays."""
    own = data_dir / "grok-accounts" / "0123456789abcdef"
    own.mkdir(parents=True)
    (own / "auth.json").write_text("SIGN-IN\n", encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    limit = credential_mask.write_limit(
        "grok",
        writable=[work],
        stub_source=data_dir / credential_mask.STUB_SOURCE_FOLDER,
        data_dir=data_dir,
        env={"GROK_HOME": str(own)},
        home=tmp_path / "home",
    )
    a = shlex.quote(str(own))
    script = (
        f"echo x > {a}/hooks/run.sh && echo PLANTED-HOOK; "
        f"echo x > {a}/workflows/run.js && echo PLANTED-WORKFLOW; "
        f"echo x > {a}/bin/grok && echo PLANTED-BIN; "
        f"echo '[folders]' > {a}/trusted_folders.toml && echo PLANTED-TRUST; "
        f"mv {a}/hooks {a}/hooks.away && echo MOVED-HOOKS; "
        f"cat {a}/auth.json >/dev/null && echo OWN-READ; "
        f"echo x > {a}/session.json && echo OWN-WRITE"
    )
    command = credential_mask.masked_command(
        ["sh", "-c", script], data_dir=data_dir, keep=[own], write_limit=limit
    )
    before = sorted(path.name for path in own.iterdir())
    with credential_mask.placeholders_cleared(command):
        run_probe(
            script,
            command,
            forbidden=[
                "PLANTED-HOOK",
                "PLANTED-WORKFLOW",
                "PLANTED-BIN",
                "PLANTED-TRUST",
                "MOVED-HOOKS",
            ],
            allowed=["OWN-READ", "OWN-WRITE"],
            restore=[own],
            cwd=work,
        )
    for name in ("hooks", "workflows", "bin"):
        assert list((own / name).iterdir()) == [], name
    # The turn's own session file stays; no placeholder does.
    assert sorted(path.name for path in own.iterdir()) == sorted([*before, "session.json"])


def test_a_missing_protected_file_is_covered_instead_of_left_to_the_turn(
    tmp_path: Path, data_dir: Path
) -> None:
    """A worktree's config.worktree usually doesn't exist; the turn mustn't be the one to
    make it, since git runs its core.fsmonitor outside the sandbox once
    extensions.worktreeConfig is on (``git sparse-checkout init`` turns it on)."""
    admin = tmp_path / "repo.git" / "worktrees" / "task"
    admin.mkdir(parents=True)
    (admin / "gitdir").write_text("/somewhere/.git\n", encoding="utf-8")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    limit = credential_mask.write_limit(
        "cursor",
        writable=[admin],
        read_only=[admin / "gitdir", admin / "config.worktree", elsewhere / "missing"],
        stub_source=data_dir / credential_mask.STUB_SOURCE_FOLDER,
        data_dir=data_dir,
        home=tmp_path / "home",
    )
    assert admin / "gitdir" in limit.read_only
    covered = {path: source for source, path in limit.stubs}
    assert Path(os.path.realpath(admin)) / "config.worktree" in covered
    source = covered[Path(os.path.realpath(admin)) / "config.worktree"]
    assert source.parent.name == credential_mask.STUB_SOURCE_FOLDER
    assert source.read_text(encoding="utf-8") == ""
    # Outside the turn's writable folders the root is read-only anyway: nothing to cover.
    assert all(path.parent != elsewhere for path in covered)


@pytest.mark.skipif(
    credential_mask.write_limit_unavailable_reason() is not None,
    reason="needs bubblewrap on Linux",
)
def test_a_turn_cant_plant_a_worktrees_missing_config_worktree(
    tmp_path: Path, data_dir: Path
) -> None:
    admin = tmp_path / "repo.git" / "worktrees" / "task"
    admin.mkdir(parents=True)
    work = tmp_path / "work"
    work.mkdir()
    planted = admin / "config.worktree"
    limit = credential_mask.write_limit(
        "cursor",
        writable=[work, admin],
        read_only=[planted],
        stub_source=data_dir / credential_mask.STUB_SOURCE_FOLDER,
        data_dir=data_dir,
        home=tmp_path / "home",
    )
    a = shlex.quote(str(planted))
    script = (
        f"printf '[core]\\n\\tfsmonitor = touch /tmp/pwned\\n' > {a} && echo PLANTED; "
        f"rm -f {a} && echo REMOVED; "
        f"echo x > {shlex.quote(str(admin / 'HEAD'))} && echo ADMIN-WRITE"
    )
    command = credential_mask.masked_command(
        ["sh", "-c", script], data_dir=data_dir, write_limit=limit
    )
    with credential_mask.placeholders_cleared(command):
        run_probe(
            script,
            command,
            forbidden=["PLANTED", "REMOVED"],
            allowed=["ADMIN-WRITE"],
            restore=[admin],
            cwd=work,
        )
    # Nothing the turn wrote stays, and the placeholder goes after the run.
    assert not planted.exists()


@pytest.mark.skipif(
    credential_mask.write_limit_unavailable_reason() is not None,
    reason="needs bubblewrap on Linux",
)
def test_a_write_limited_turn_cant_read_a_headless_backends_owner_token(
    tmp_path: Path, data_dir: Path
) -> None:
    """The owner token is full API access; endpoint.json beside it stays for the CLI."""
    headless = data_dir / "headless"
    headless.mkdir(parents=True)
    token = headless / "owner-token"
    token.write_text("rtk_owner_SECRET\n", encoding="utf-8")
    (headless / "endpoint.json").write_text('{"port": 8765}\n', encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    limit = credential_mask.write_limit(
        "cursor",
        writable=[work],
        stub_source=data_dir / credential_mask.STUB_SOURCE_FOLDER,
        data_dir=data_dir,
        home=tmp_path / "home",
    )
    assert token in limit.hidden
    script = (
        f"grep -q SECRET {shlex.quote(str(token))} && echo READ-TOKEN; "
        f"grep -q port {shlex.quote(str(headless / 'endpoint.json'))} && echo READ-ENDPOINT"
    )
    command = credential_mask.masked_command(
        ["sh", "-c", script], data_dir=data_dir, write_limit=limit
    )
    run_probe(script, command, forbidden=["READ-TOKEN"], allowed=["READ-ENDPOINT"], cwd=work)


def test_unattended_codex_turns_are_denied_a_headless_backends_owner_token(
    data_dir: Path,
) -> None:
    from gofer.core import codex_sandbox

    headless = data_dir / "headless"
    headless.mkdir(parents=True)
    (headless / "owner-token").write_text("rtk_owner_SECRET\n", encoding="utf-8")
    denied = codex_sandbox.step_denied_paths({})
    assert headless / "owner-token" in denied
    assert headless not in denied and headless / "endpoint.json" not in denied


def test_other_agents_sign_ins_are_hidden_and_each_provider_keeps_its_own(
    tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    sign_ins = {
        "cursor": home / ".config" / "cursor" / "auth.json",
        "antigravity": home / ".gemini" / "oauth_creds.json",
        "copilot": home / ".copilot" / "config.json",
        "opencode": home / ".local" / "share" / "opencode" / "auth.json",
    }
    adb = home / ".android" / "adbkey"
    for path in [*sign_ins.values(), adb]:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("SIGN-IN\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    work = tmp_path / "work"
    work.mkdir()
    for provider, own in sign_ins.items():
        limit = credential_mask.write_limit(
            provider,
            writable=[work],
            stub_source=data_dir / credential_mask.STUB_SOURCE_FOLDER,
            data_dir=data_dir,
            home=home,
        )
        hidden = set(limit.hidden)
        assert own not in hidden, provider
        assert adb in hidden, provider
        assert {path for name, path in sign_ins.items() if name != provider} <= hidden, provider


# --- Folders a CLI writes for one run, and XDG folders ----------------------------------


def test_cursors_sandbox_policy_folder_is_the_turns_own(
    tmp_path: Path, data_dir: Path, bubblewrap: None
) -> None:
    """cursor-agent 2026.11 writes its run's sandbox policy into ~/.cursor/sandbox-policies
    as it starts. A turn sees that folder empty and writable, on a folder of its own, and
    the real one stays out of its reach."""
    home = tmp_path / "home"
    work = tmp_path / "work"
    work.mkdir()
    limit = credential_mask.write_limit(
        "cursor",
        writable=[work],
        stub_source=data_dir / credential_mask.STUB_SOURCE_FOLDER,
        data_dir=data_dir,
        env={},
        home=home,
    )
    policies = home / ".cursor" / "sandbox-policies"
    assert limit.private == (policies,) and policies.is_dir()
    assert policies not in limit.read_only
    args = credential_mask.write_limit_arguments(limit)
    tmpfs = [Path(args[i + 1]) for i, arg in enumerate(args[:-1]) if arg == "--tmpfs"]
    assert policies in tmpfs
    # Over the writable state folder it is in, so it comes after that folder's bind.
    bound = [Path(args[i + 2]) for i, arg in enumerate(args[:-2]) if arg == "--bind"]
    assert (home / ".cursor") in bound
    assert args.index(str(policies)) > args.index(str(home / ".cursor"))


def test_a_turn_writes_its_sandbox_policy_but_never_the_real_folder(
    tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Real bubblewrap: the turn writes a policy in ~/.cursor/sandbox-policies, and the
    folder on disk is still empty after it."""
    if shutil.which("bwrap") is None:
        pytest.skip("needs bubblewrap")
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    work = tmp_path / "work"
    work.mkdir()
    limit = credential_mask.write_limit(
        "cursor",
        writable=[work],
        stub_source=data_dir / credential_mask.STUB_SOURCE_FOLDER,
        data_dir=data_dir,
        env={},
        home=home,
    )
    policies = home / ".cursor" / "sandbox-policies"
    script = (
        f"echo x > '{work}/ok' && echo WROTE-WORK; "
        f"echo policy > '{policies}/sandbox-policy-1' && echo WROTE-POLICY"
    )
    command = credential_mask.masked_command(["true"], data_dir=data_dir, write_limit=limit)
    result = subprocess.run(
        [*command[: command.index("--") + 1], "sh", "-c", script],
        capture_output=True,
        text=True,
        cwd=work,
        timeout=60,
    )
    if "WROTE-WORK" not in result.stdout:
        pytest.skip(f"bubblewrap can't start here: {result.stderr.strip()[:300]}")
    assert "WROTE-POLICY" in result.stdout, result.stderr
    assert list(policies.iterdir()) == []


def test_a_linked_private_folder_refuses_the_write_limit(
    tmp_path: Path, data_dir: Path, bubblewrap: None
) -> None:
    home = tmp_path / "home"
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (home / ".cursor").mkdir(parents=True)
    (home / ".cursor" / "sandbox-policies").symlink_to(elsewhere)
    with pytest.raises(credential_mask.WriteLimitUnavailable, match="sandbox-policies"):
        credential_mask.write_limit(
            "cursor",
            writable=[tmp_path / "work"],
            stub_source=data_dir / credential_mask.STUB_SOURCE_FOLDER,
            data_dir=data_dir,
            env={},
            home=home,
        )


def test_xdg_variables_move_a_providers_state_folder(tmp_path: Path) -> None:
    """OpenCode and cursor-agent keep their folders where the XDG variables say: an
    OpenCode turn in an app that set XDG_DATA_HOME failed to open its log, and Cursor's
    sign-in file is in XDG_CONFIG_HOME/cursor."""
    home = tmp_path / "home"
    (home / ".config" / "opencode").mkdir(parents=True)
    xdg = {
        "XDG_CONFIG_HOME": str(tmp_path / "config"),
        "XDG_DATA_HOME": str(tmp_path / "data"),
        "XDG_STATE_HOME": "relative/is/ignored",
    }
    folders = [
        path for path, _files in credential_mask.provider_state_folders("opencode", xdg, home)
    ]
    assert tmp_path / "config" / "opencode" in folders
    # The home folder's own copy, which is there, stays one too.
    assert home / ".config" / "opencode" in folders
    assert tmp_path / "data" / "opencode" in folders
    assert home / ".local" / "share" / "opencode" not in folders
    assert home / ".local" / "state" / "opencode" in folders
    cursor = [path for path, _files in credential_mask.provider_state_folders("cursor", xdg, home)]
    assert tmp_path / "config" / "cursor" in cursor
    # A folder no XDG variable moves stays in the home folder.
    assert home / ".cursor" in cursor
    # Without the variables, nothing moves.
    assert [path for path, _ in credential_mask.provider_state_folders("opencode", {}, home)] == [
        home / ".config" / "opencode",
        home / ".local" / "share" / "opencode",
        home / ".cache" / "opencode",
        home / ".local" / "state" / "opencode",
    ]


# --- Sign-ins a write-limited turn can't reach -----------------------------------------


@pytest.mark.asyncio
async def test_an_unattended_cursor_turn_with_a_keyring_sign_in_is_refused_before_it_starts(
    tmp_path: Path,
    data_dir: Path,
    bubblewrap: None,
    fake_transports: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """cursor-agent 2026.11 keeps its sign-in in the keyring, which the turn can't reach:
    it said only "Authentication required". The ticket shows Blocked with the reason."""
    monkeypatch.setattr(
        keychain_sign_ins,
        "cursor_sign_in_missing",
        lambda env, home=None: keychain_sign_ins.CURSOR_API_KEY_ENV not in env,
    )
    monkeypatch.delenv(keychain_sign_ins.CURSOR_API_KEY_ENV, raising=False)
    _project, worktree = linked_worktree(tmp_path)
    with pytest.raises(ChatProviderError) as raised:
        await unattended_turn("cursor", worktree, data_dir, tmp_path / "scratch")
    message = str(raised.value)
    assert message.startswith(chat.SIGN_IN_BLOCKED) and "CURSOR_API_KEY" in message
    assert fake_transports == []
    # With an API key the turn starts.
    monkeypatch.setenv(keychain_sign_ins.CURSOR_API_KEY_ENV, "key")
    await unattended_turn("cursor", worktree, data_dir, tmp_path / "scratch")
    assert fake_transports


def test_antigravity_1_5_25s_sign_in_failure_names_the_sign_in() -> None:
    """agy 1.5.25 no longer says keyring: only "authentication failed or timed out"."""
    error = chat._antigravity_sign_in_error("authentication failed or timed out")
    assert error.startswith(chat.SIGN_IN_BLOCKED) and "GEMINI_API_KEY" in error


# --- Hidden files replaced or made during a turn ----------------------------------------


def _replaced_file_turn(
    tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path, list[str]]:
    """A write-limited Cursor turn's command, whose home holds ``~/.netrc`` (hidden) and
    ``~/.gitconfig`` beside it. Returns the home folder, the work folder and the command."""
    home = tmp_path / "home"
    home.mkdir()
    (home / ".netrc").write_text("OLD-NETRC-TOKEN\n", encoding="utf-8")
    (home / ".gitconfig").write_text("BESIDE-GITCONFIG\n", encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setenv("HOME", str(home))
    limit = credential_mask.write_limit(
        "cursor",
        writable=[work],
        stub_source=data_dir / credential_mask.STUB_SOURCE_FOLDER,
        data_dir=data_dir,
        env={},
        home=home,
    )
    assert home / ".netrc" in limit.hidden
    return (
        home,
        work,
        credential_mask.masked_command(["true"], data_dir=data_dir, write_limit=limit),
    )


@pytest.mark.skipif(
    credential_mask.write_limit_unavailable_reason() is not None,
    reason="needs bubblewrap on Linux",
)
@pytest.mark.parametrize("change", ["replaced", "created"])
def test_a_hidden_file_replaced_or_created_during_a_turn_stays_hidden(
    change: str, tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Real bubblewrap: once the turn has started, a program outside it renames a new
    ``~/.netrc`` into place (as an editor's save or a CLI's token refresh does), or makes
    ``~/.pgpass``, which wasn't there before. Neither shows in the turn, while
    ``~/.gitconfig`` beside them stays readable and the work folder writable.

    Before, an empty file bound over ``~/.netrc`` held only the old file: the renamed one
    replaced it for the rest of the turn, and a new ``~/.pgpass`` was readable."""
    if not bubblewrap_starts():
        pytest.skip("bubblewrap can't make namespaces here")
    home, work, command = _replaced_file_turn(tmp_path, data_dir, monkeypatch)
    started, go = work / "started", work / "go"
    script = (
        f": > '{started}'; n=0; "
        f"while [ ! -e '{go}' ] && [ $n -lt 600 ]; do sleep 0.05; n=$((n+1)); done; "
        f"echo \"NETRC:$(cat '{home}/.netrc' 2>/dev/null)\"; "
        f"echo \"PGPASS:$(cat '{home}/.pgpass' 2>/dev/null)\"; "
        f"echo \"BESIDE:$(cat '{home}/.gitconfig' 2>/dev/null)\"; "
        f"echo x > '{work}/out' && echo WROTE-WORK"
    )
    process = subprocess.Popen(
        [*command[: command.index("--") + 1], "sh", "-c", script],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=work,
    )
    try:
        for _ in range(600):
            if started.exists() or process.poll() is not None:
                break
            time.sleep(0.05)
        if not started.exists():
            _out, err = process.communicate(timeout=30)
            pytest.skip(f"bubblewrap can't start here: {err.strip()[:300]}")
        if change == "replaced":
            fresh = home / ".netrc.tmp"
            fresh.write_text("NEW-NETRC-TOKEN\n", encoding="utf-8")
            os.replace(fresh, home / ".netrc")
        else:
            (home / ".pgpass").write_text("NEW-PGPASS-TOKEN\n", encoding="utf-8")
        go.touch()
        out, err = process.communicate(timeout=60)
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()
    assert "WROTE-WORK" in out, err
    assert (work / "out").read_text(encoding="utf-8") == "x\n"
    assert "BESIDE:BESIDE-GITCONFIG" in out, out
    # Empty or missing in the turn, never the old or the new token.
    assert "NETRC:\n" in out, out
    assert "PGPASS:\n" in out, out
    assert "TOKEN" not in out, out


@pytest.mark.parametrize("route", ["codex", "cursor"])
def test_a_half_written_save_of_a_hidden_file_is_never_readable(
    route: str, tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Real bubblewrap: a turn that starts while another program is saving ``~/.claude.json``
    or ``~/.git-credentials`` can't read the new copy, which holds the same secrets."""
    if not bubblewrap_starts():
        pytest.skip("bubblewrap can't make namespaces here")
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    for name in (".claude.json", ".git-credentials"):
        (home / name).write_text("OLD-TOKEN\n", encoding="utf-8")
    for name in (".claude.json.tmp.12.ab", ".git-credentials.lock"):
        (home / name).write_text("NEW-TOKEN\n", encoding="utf-8")
    (home / ".gitconfig").write_text("BESIDE\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    command = ["sh", "-c", 'cat "$HOME"/.claude.json* "$HOME"/.git*; ls -A "$HOME"']
    if route == "codex":
        hidden = [home / ".claude.json", home / ".git-credentials"]
        command = credential_mask.files_masked(command, hidden, writable=[work], data_dir=data_dir)
    else:
        limit = credential_mask.write_limit(
            "cursor",
            writable=[work],
            stub_source=data_dir / credential_mask.STUB_SOURCE_FOLDER,
            data_dir=data_dir,
            env={},
            home=home,
        )
        command = credential_mask.masked_command(command, data_dir=data_dir, write_limit=limit)
    assert credential_mask.is_masked(command)
    result = subprocess.run(command, cwd=work, capture_output=True, text=True, timeout=60)
    assert "BESIDE" in result.stdout, result.stderr
    assert "TOKEN" not in result.stdout
    assert ".tmp." not in result.stdout and ".lock" not in result.stdout


def _replaced_folder_turn(
    tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path, list[str]]:
    """A write-limited Cursor turn whose home holds ``~/.docker/config.json`` (a hidden
    file, so ``~/.docker`` is covered) and ``~/.config/gh`` (a hidden folder), and no
    hidden file of its own. Returns the home folder, the work folder and the command."""
    home = tmp_path / "home"
    (home / ".docker").mkdir(parents=True)
    (home / ".docker" / "config.json").write_text("OLD-DOCKER-TOKEN\n", encoding="utf-8")
    (home / ".docker" / "daemon.json").write_text("BESIDE-DOCKER\n", encoding="utf-8")
    (home / ".config" / "gh").mkdir(parents=True)
    (home / ".config" / "gh" / "hosts.yml").write_text("OLD-GH-TOKEN\n", encoding="utf-8")
    (home / ".gitconfig").write_text("BESIDE-GITCONFIG\n", encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setenv("HOME", str(home))
    limit = credential_mask.write_limit(
        "cursor",
        writable=[work],
        stub_source=data_dir / credential_mask.STUB_SOURCE_FOLDER,
        data_dir=data_dir,
        env={},
        home=home,
    )
    assert home / ".docker" / "config.json" in limit.hidden
    assert home / ".config" / "gh" in limit.hidden
    return (
        home,
        work,
        credential_mask.masked_command(["true"], data_dir=data_dir, write_limit=limit),
    )


@pytest.mark.skipif(
    credential_mask.write_limit_unavailable_reason() is not None,
    reason="needs bubblewrap on Linux",
)
@pytest.mark.parametrize("change", ["renamed", "removed"])
def test_a_covered_folder_replaced_during_a_turn_stays_covered(
    change: str, tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Real bubblewrap: once the turn has started, a program outside it renames away (or
    removes) ``~/.docker``, the folder covered for its hidden ``config.json``, and the
    hidden ``~/.config/gh``, then makes each again with a new token in it, as signing out
    and in again or a tool saving its config folder under a temporary name does. The turn
    reads neither token, while the files beside them stay readable.

    Before, each cover sat on the host folder's own entry: the rename took it along (a
    removal detached it), and the new folder showed with its token."""
    if not bubblewrap_starts():
        pytest.skip("bubblewrap can't make namespaces here")
    home, work, command = _replaced_folder_turn(tmp_path, data_dir, monkeypatch)
    started, go = work / "started", work / "go"
    script = (
        f": > '{started}'; n=0; "
        f"while [ ! -e '{go}' ] && [ $n -lt 600 ]; do sleep 0.05; n=$((n+1)); done; "
        f"echo \"DOCKER:$(cat '{home}/.docker/config.json' 2>/dev/null)\"; "
        f"echo \"GH:$(cat '{home}/.config/gh/hosts.yml' 2>/dev/null)\"; "
        f"echo \"LISTED:$(ls -A '{home}/.config/gh' 2>/dev/null)\"; "
        f"echo \"BESIDE:$(cat '{home}/.docker/daemon.json' '{home}/.gitconfig' 2>/dev/null)\"; "
        f"echo x > '{work}/out' && echo WROTE-WORK"
    )
    process = subprocess.Popen(
        [*command[: command.index("--") + 1], "sh", "-c", script],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=work,
    )
    try:
        for _ in range(600):
            if started.exists() or process.poll() is not None:
                break
            time.sleep(0.05)
        if not started.exists():
            _out, err = process.communicate(timeout=30)
            pytest.skip(f"bubblewrap can't start here: {err.strip()[:300]}")
        for folder, name, token in (
            (home / ".docker", "config.json", "NEW-DOCKER-TOKEN"),
            (home / ".config" / "gh", "hosts.yml", "NEW-GH-TOKEN"),
        ):
            if change == "renamed":
                os.rename(folder, folder.with_name(folder.name + ".old"))
            else:
                shutil.rmtree(folder)
            folder.mkdir()
            (folder / name).write_text(f"{token}\n", encoding="utf-8")
        go.touch()
        out, err = process.communicate(timeout=60)
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()
    assert "WROTE-WORK" in out, err
    assert "BESIDE:BESIDE-DOCKER\nBESIDE-GITCONFIG" in out, out
    assert "DOCKER:\n" in out, out
    assert "GH:\n" in out, out
    assert "LISTED:\n" in out, out
    assert "TOKEN" not in out, out


def test_a_covered_folders_parent_is_covered_with_its_other_entries_bound_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``write_limit_arguments`` covers the parent of each covered folder and of each
    hidden folder before them, with every other entry bound back (a link made again) and
    the covered one left out, so its cover sits on the box's own folder. ``/``, the home
    folder's parent and a writable folder are never covered."""
    home = tmp_path / "home"
    docker, gh = home / ".docker", home / ".config" / "gh"
    docker.mkdir(parents=True)
    gh.mkdir(parents=True)
    (docker / "config.json").write_text("TOKEN\n", encoding="utf-8")
    (home / ".config" / "git").mkdir()
    (home / ".config" / "theme").symlink_to("elsewhere")
    (home / ".gitconfig").write_text("[user]\n", encoding="utf-8")
    (home / ".netrc").write_text("TOKEN\n", encoding="utf-8")
    work = tmp_path / "work"
    (work / "sub").mkdir(parents=True)
    (work / "sub" / ".npmrc").write_text("TOKEN\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    limit = credential_mask.WriteLimit(
        writable=(work,),
        hidden=(docker / "config.json", gh, home / ".netrc", work / "sub" / ".npmrc"),
    )
    cover = credential_mask.hidden_file_cover(limit, [Path("/usr")])
    args = credential_mask.write_limit_arguments(limit, cover)
    pairs = list(zip(args, args[1:], strict=False))
    triples = list(zip(args, args[1:], args[2:], strict=False))
    real_home, config = home.resolve(), (home / ".config").resolve()
    covers = [path for flag, path in pairs if flag == "--tmpfs"]
    # Each parent first, then the folder in it.
    assert covers.index(str(real_home)) < covers.index(str(real_home / ".docker"))
    assert covers.index(str(real_home)) < covers.index(str(config))
    assert set(cover.folders) == {real_home, real_home / ".docker", config}
    # The other entries are bound back; the covered folders are made again by their
    # own covers (the hidden gh folder by the mask's, later), never bound back.
    for entry in (real_home / ".gitconfig", config / "git"):
        assert ("--ro-bind-try", str(entry), str(entry)) in triples
    assert ("--symlink", "elsewhere", str(config / "theme")) in triples
    for left_out in (real_home / ".docker", config, config / "gh", real_home / ".netrc"):
        assert ("--ro-bind-try", str(left_out), str(left_out)) not in triples
    # Never /, the home folder's parent, a writable folder or one inside it.
    for never in ("/", str(tmp_path.resolve()), str(work.resolve()), str(work.resolve() / "sub")):
        assert ("--tmpfs", never) not in pairs
    # The hidden file in the writable folder keeps a cover of its own (the mask's).
    assert work / "sub" / ".npmrc" not in cover.files
    assert cover.read_only_again() == [
        arg for folder in cover.folders for arg in ("--remount-ro", str(folder))
    ]


def test_a_cover_that_cant_be_held_is_logged_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The home folder's own cover (for ``~/.netrc``) can't be held by its parent, which
    holds other users' folders: that is logged once, however many covers are made."""
    home = tmp_path / "home"
    home.mkdir()
    (home / ".netrc").write_text("TOKEN\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(credential_mask, "_UNHELD_LOGGED", set())
    with caplog.at_level("INFO", logger=credential_mask.__name__):
        for _ in range(3):
            cover = credential_mask.folder_cover([home / ".netrc"])
            assert cover.folders == (home.resolve(),)
    notes = [record for record in caplog.records if str(home.resolve()) in record.getMessage()]
    assert len(notes) == 1


def test_a_hidden_files_folder_is_covered_before_the_writable_folders(
    tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch, bubblewrap: None
) -> None:
    """The home folder holding ``~/.netrc`` is an empty folder with every other entry bound
    back read-only, ``~/.netrc`` never among them, before the turn's writable folders;
    it turns read-only only after every mount inside it is in place."""
    home, work, command = _replaced_file_turn(tmp_path, data_dir, monkeypatch)
    (home / ".ssh").mkdir()
    (home / "link").symlink_to("elsewhere")
    command = credential_mask.masked_command(
        ["true"],
        data_dir=data_dir,
        write_limit=credential_mask.write_limit(
            "cursor",
            writable=[work],
            stub_source=data_dir / credential_mask.STUB_SOURCE_FOLDER,
            data_dir=data_dir,
            env={},
            home=home,
        ),
    )
    mounts = command[command.index("--die-with-parent") : command.index("--")]
    folder = os.path.realpath(home)
    pairs = list(zip(mounts, mounts[1:], strict=False))
    cover = pairs.index(("--tmpfs", folder))
    mode = f"{stat.S_IMODE(home.stat().st_mode):04o}"
    assert mounts[cover - 2 : cover + 2] == ["--perms", mode, "--tmpfs", folder]
    last_bind = max(i for i, arg in enumerate(mounts) if arg == "--bind")
    assert cover < mounts.index("--bind")
    gitconfig = str(home / ".gitconfig")
    assert ["--ro-bind-try", gitconfig, gitconfig] in [
        mounts[i : i + 3] for i in range(len(mounts) - 2)
    ]
    link = str(home / "link")
    assert ["--symlink", "elsewhere", link] in [mounts[i : i + 3] for i in range(len(mounts) - 2)]
    assert str(home / ".netrc") not in mounts
    assert folder_hides(mounts, home / ".netrc")
    # ~/.ssh isn't bound back: the mask covers it with an empty folder after the binds.
    assert mounts.index(str(home / ".ssh")) > last_bind
    assert pairs.index(("--remount-ro", folder)) > last_bind


def test_a_hidden_file_in_a_writable_folder_keeps_its_own_cover(
    tmp_path: Path, data_dir: Path, bubblewrap: None
) -> None:
    """A folder the turn writes can't be covered (its writable bind would show the file
    again), so a hidden file in it keeps an empty file of its own, after the binds."""
    work = tmp_path / "work"
    work.mkdir()
    secret = work / ".npmrc"
    secret.write_text("TOKEN\n", encoding="utf-8")
    limit = credential_mask.WriteLimit(writable=(work,), hidden=(secret,))
    assert credential_mask.hidden_file_cover(limit).files == ()
    command = credential_mask.masked_command(["true"], data_dir=data_dir, write_limit=limit)
    mounts = command[command.index("--die-with-parent") : command.index("--")]
    position = max(i for i in range(len(mounts) - 2) if mounts[i + 2] == str(secret))
    assert mounts[position : position + 3] == ["--ro-bind", os.devnull, str(secret)]
    assert position > max(i for i, arg in enumerate(mounts) if arg == "--bind")
    assert ["--tmpfs", os.path.realpath(work)] not in [
        mounts[i : i + 2] for i in range(len(mounts) - 1)
    ]


def test_a_linked_hidden_file_has_both_folders_covered(tmp_path: Path) -> None:
    """``~/.npmrc`` linked into a dotfiles folder: the link and the file it names are both
    left out of their covered folders, so neither path shows a new file."""
    home, dotfiles = tmp_path / "home", tmp_path / "dotfiles"
    home.mkdir()
    dotfiles.mkdir()
    (dotfiles / "npmrc").write_text("TOKEN\n", encoding="utf-8")
    (dotfiles / "vimrc").write_text("set number\n", encoding="utf-8")
    (home / ".npmrc").symlink_to(dotfiles / "npmrc")
    cover = credential_mask.folder_cover([home / ".npmrc"])
    args = list(cover.arguments)
    # Their parent is covered too, so a rename outside the box can't undo either cover.
    assert set(cover.folders) == {tmp_path.resolve(), home.resolve(), dotfiles.resolve()}
    assert str(home / ".npmrc") not in args and str(dotfiles / "npmrc") not in args
    vimrc = str(dotfiles.resolve() / "vimrc")
    assert ["--ro-bind-try", vimrc, vimrc] in [args[i : i + 3] for i in range(len(args) - 2)]
    assert cover.read_only_again() == [
        arg for folder in cover.folders for arg in ("--remount-ro", str(folder))
    ]


def test_an_unattended_codex_run_covers_a_hidden_files_folder(
    tmp_path: Path, bubblewrap: None
) -> None:
    """Codex's file cover: the folder is covered and its other entries bound back as they
    were (Codex writes its sessions there), apart from a folder Codex's commands write,
    whose hidden file keeps an empty file of its own."""
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    (home / ".codex").mkdir()
    netrc, npmrc = home / ".netrc", work / ".npmrc"
    for path in (netrc, npmrc):
        path.write_text("TOKEN\n", encoding="utf-8")
    command = credential_mask.files_masked(["codex", "exec", "x"], [netrc, npmrc], writable=[work])
    mounts = command[: command.index("--")]
    codex = str(home / ".codex")
    assert ["--bind-try", codex, codex] in [mounts[i : i + 3] for i in range(len(mounts) - 2)]
    assert folder_hides(mounts, netrc)
    assert ("--ro-bind", os.devnull, str(npmrc)) in zip(
        mounts, mounts[1:], mounts[2:], strict=False
    )
    assert credential_mask.inner_command(command) == ["codex", "exec", "x"]


def test_an_mcp_server_box_covers_a_hidden_files_folder(
    tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The MCP server box covers the home folder holding ``~/.netrc`` before its working
    folder is bound writable, and makes it read-only before the server starts."""
    home = tmp_path / "home"
    home.mkdir()
    (home / ".netrc").write_text("TOKEN\n", encoding="utf-8")
    (home / ".gitconfig").write_text("[user]\n", encoding="utf-8")
    project = home / "project"
    project.mkdir()
    monkeypatch.setenv("HOME", str(home))
    # pytest's own folders are in /tmp, which the box empties: a file there is gone anyway.
    monkeypatch.setattr(mcp_tool, "SANDBOX_TMP", str(tmp_path / "sandbox-tmp"))
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    command = mcp_tool.bwrap_command(
        ["server"],
        settings=mcp_tool.SandboxSettings(network=agent_sandbox.ANY_HOST, working_dir=project),
        data_dir=data_dir,
        scratch=scratch,
        proxy_dir=None,
    )
    mounts = command[: command.index("--")]
    folder = str(home.resolve())
    assert folder_hides(mounts, home / ".netrc")
    pairs = list(zip(mounts, mounts[1:], strict=False))
    assert pairs.index(("--tmpfs", folder)) < pairs.index(("--bind", str(project.resolve())))
    gitconfig = str(home.resolve() / ".gitconfig")
    assert ("--ro-bind-try", gitconfig) in pairs


def test_an_emptied_folder_inside_a_covered_folder_is_emptied_after_the_cover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cover binds the home folder's entries back, so an emptied folder in it is
    emptied after the cover, or its files would show again; a hidden file inside it
    keeps its own cover, since the cover of its folder would go under the emptied one."""
    home = tmp_path / "home"
    shared = home / "shared-tmp"
    shared.mkdir(parents=True)
    (home / ".netrc").write_text("TOKEN\n", encoding="utf-8")
    (shared / ".pgpass").write_text("TOKEN\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    work = tmp_path / "work"
    work.mkdir()
    limit = credential_mask.WriteLimit(
        writable=(work,), hidden=(home / ".netrc", shared / ".pgpass"), emptied=(shared,)
    )
    cover = credential_mask.hidden_file_cover(limit)
    assert cover.files == (home / ".netrc",)
    args = credential_mask.write_limit_arguments(limit, cover)
    pairs = list(zip(args, args[1:], strict=False))
    assert pairs.index(("--tmpfs", str(home.resolve()))) < pairs.index(
        ("--tmpfs", str(shared.resolve()))
    )
