"""The paths and variables of a write-limited turn, built without starting one.

``chat._write_limit_parts`` gives what a turn on a provider without a sandbox of its own
may write, what stays read-only inside that and the variables it runs with
(``credential_mask.write_limit`` takes them). These tests call it directly: no provider
CLI and no bubblewrap. ``test_credential_mask.py`` checks the turns built from it.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from gofer.core.command_slots import ACTIVITY_ENV, ROOT_ENV
from gofer.ui import chat, claude_sandbox
from gofer.utils import git_quarantine
from gofer.utils.git_pointer import NestedGitPointerUnreadable
from gofer.utils.git_quarantine import OBJECT_DIRECTORY_ENV, WRAPPER_ENV
from tests.helpers.git import git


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


def slot_env(tmp_path: Path) -> dict[str, str]:
    """Queued tests: a thread's activity file and the shared queue, not made yet."""
    root = tmp_path / "data" / "command-slots"
    return {ROOT_ENV: str(root), ACTIVITY_ENV: str(root / "activity" / "thread")}


def config_pairs(env: dict[str, str]) -> list[tuple[str, str]]:
    count = int(env.get("GIT_CONFIG_COUNT", "0"))
    return [(env[f"GIT_CONFIG_KEY_{i}"], env[f"GIT_CONFIG_VALUE_{i}"]) for i in range(count)]


@pytest.fixture
def no_outside_git_config(monkeypatch: pytest.MonkeyPatch) -> None:
    """Whatever GIT_CONFIG pairs the shell running the tests has, the turn starts bare."""
    for name in ("GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv(WRAPPER_ENV, raising=False)


def test_a_linked_worktree_turn_writes_its_worktree_branch_and_objects_folder(
    tmp_path: Path, no_outside_git_config: None
) -> None:
    project, worktree = linked_worktree(tmp_path)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    data = tmp_path / "data"
    slots = slot_env(tmp_path)
    access = claude_sandbox.worktree_git_access(worktree, branch="task")
    assert access is not None
    quarantine = git_quarantine.start(scratch, [access.common_dir], data_dir=data)
    assert quarantine is not None
    # A provider sign-in variable, and one config pair a sign-in might carry: the git
    # settings go after it rather than over it.
    sign_in = {
        "PROVIDER_TOKEN": "from-the-keychain",
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "credential.helper",
        "GIT_CONFIG_VALUE_0": "",
        # Over the scratch folder's own cache variable.
        "MYPY_CACHE_DIR": "/sign-in/mypy",
    }
    try:
        parts = chat._write_limit_parts(
            working_dir=worktree,
            read_only_turn=False,
            scratch=scratch,
            slot_env=slots,
            git_access=access,
            quarantine=quarantine,
            sign_in_env=sign_in,
        )
    finally:
        quarantine.copy_back()
    activity_folder = Path(slots[ACTIVITY_ENV]).parent
    queue = Path(slots[ROOT_ENV]) / "queue"
    # The slot folders are made, since the turn's queued tests can't make them.
    assert activity_folder.is_dir() and queue.is_dir()
    writable = [path for path in parts.writable if path is not None]
    for path in (worktree, scratch, activity_folder, queue, quarantine.folder, *access.writable):
        assert path in writable, path
    common = (project / ".git").resolve()
    assert common / "objects" not in writable
    assert common not in writable
    # What the branch's git paths keep read-only stays so.
    for path in access.protected:
        assert path in parts.read_only, path
    env = parts.env
    assert env["PROVIDER_TOKEN"] == "from-the-keychain"
    assert env["MYPY_CACHE_DIR"] == "/sign-in/mypy"
    assert env["XDG_RUNTIME_DIR"] == str(scratch / "runtime")
    assert "TMPDIR" not in env and "XDG_CACHE_HOME" not in env
    assert config_pairs(env) == [
        ("credential.helper", ""),
        ("gc.auto", "0"),
        ("maintenance.auto", "false"),
    ]
    assert env[OBJECT_DIRECTORY_ENV] == str(quarantine.folder)
    if quarantine.wrapper is not None:
        # Not on Windows, where git.exe runs without a wrapper.
        assert env[WRAPPER_ENV] == str(quarantine.wrapper)
        assert str(quarantine.wrapper) in env["PATH"].split(os.pathsep)[:2]


def test_a_read_only_turn_writes_only_its_scratch_and_slot_folders(
    tmp_path: Path, no_outside_git_config: None
) -> None:
    _project, worktree = linked_worktree(tmp_path)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    slots = slot_env(tmp_path)
    parts = chat._write_limit_parts(
        working_dir=worktree,
        read_only_turn=True,
        scratch=scratch,
        slot_env=slots,
        git_access=None,
        quarantine=None,
        sign_in_env={},
    )
    activity_folder = Path(slots[ACTIVITY_ENV]).parent
    queue = Path(slots[ROOT_ENV]) / "queue"
    assert [p for p in parts.writable if p is not None] == [scratch, activity_folder, queue]
    assert not any(".git" in path.parts for path in parts.read_only if path is not None)
    assert "GIT_CONFIG_COUNT" not in parts.env
    assert OBJECT_DIRECTORY_ENV not in parts.env and "PATH" not in parts.env


def test_a_nested_pointer_raticode_cant_read_is_refused(tmp_path: Path) -> None:
    """Git follows a commondir naming a path over 4,096 bytes, which Raticode doesn't
    read: the parts aren't built, so the caller refuses the turn."""
    project = tmp_path / "project"
    project.mkdir()
    git(project, "init", "-q", "-b", "main")
    git(project, "commit", "-q", "--allow-empty", "-m", "first")
    store = project.resolve() / "store.git"
    git(project, "init", "-q", "--bare", "-b", "main", str(store))
    git(project, "push", "-q", str(store), "main")
    git(store, "worktree", "add", "-q", "-b", "wt", str(project / "wt"), "main")
    commondir = store / "worktrees" / "wt" / "commondir"
    commondir.write_text("./" * 2500 + "../..\n", encoding="utf-8")
    with pytest.raises(NestedGitPointerUnreadable) as raised:
        chat._write_limit_parts(
            working_dir=project,
            read_only_turn=False,
            scratch=tmp_path / "scratch",
            slot_env={},
            git_access=None,
            quarantine=None,
            sign_in_env={},
        )
    assert str(commondir) in str(raised.value)


def test_slot_folders_are_only_those_the_environment_names(tmp_path: Path) -> None:
    slots = slot_env(tmp_path)
    root = Path(slots[ROOT_ENV])
    assert chat._command_slot_folders({}) == []
    assert chat._command_slot_folders({ROOT_ENV: str(root)}) == [root / "queue"]
    assert chat._command_slot_folders(slots) == [root / "activity", root / "queue"]
    # Listing them makes nothing.
    assert not root.exists()


def test_a_turn_without_git_access_or_objects_folder_gets_no_git_variables() -> None:
    assert chat._git_turn_environment({"PATH": "/usr/bin"}, git_access=None, quarantine=None) == {}
