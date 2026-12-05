"""Sandboxed turns can't change the code Raticode runs outside the sandbox.

The trusted CLI, the Claude Code hook and the backend import ``gofer`` with the
interpreter in ``sys.prefix``, and Electron's main process loads ``frontend/electron``.
A turn rooted at a source checkout must not be able to write them; a turn in one of its
worktrees keeps its own copy of the code writable.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any

import pytest

import gofer
from gofer.core import codex_sandbox, trusted_code
from gofer.ui import claude_sandbox


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A source checkout whose gofer package and .venv are the ones running."""
    root = tmp_path / "Raticode"
    (root / "src" / "gofer").mkdir(parents=True)
    (root / "src" / "gofer" / "__init__.py").write_text("", encoding="utf-8")
    (root / "pyproject.toml").write_text("", encoding="utf-8")
    (root / ".venv" / "bin").mkdir(parents=True)
    (root / "frontend" / "electron").mkdir(parents=True)
    (root / ".worktrees" / "fix" / "src" / "gofer").mkdir(parents=True)
    monkeypatch.setattr(gofer, "__file__", str(root / "src" / "gofer" / "__init__.py"))
    monkeypatch.setattr(sys, "prefix", str(root / ".venv"))
    monkeypatch.setattr(trusted_code, "_logged", set())
    return root.resolve()


def code(root: Path) -> list[Path]:
    return [root / "src" / "gofer", root / ".venv", root / "frontend" / "electron"]


def claude_settings(root: Path, tmp_path: Path) -> dict[str, Any]:
    return claude_sandbox.sandbox_settings(
        root=root,
        data_dir=tmp_path / "data",
        read_only=False,
        writable=[tmp_path / "scratch"],
    )


def test_protection_is_logged_once(
    checkout: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger=trusted_code.__name__):
        settings = claude_settings(checkout, tmp_path)
        claude_settings(checkout, tmp_path)
    deny = settings["permissions"]["deny"]
    for folder in code(checkout):
        assert f"Edit(/{folder})" in deny and f"Edit(/{folder}/**)" in deny
    assert str(checkout) not in settings["sandbox"]["filesystem"]["denyWrite"]
    logged = [r for r in caplog.records if r.name == trusted_code.__name__]
    assert len(logged) == 1
    for folder in code(checkout):
        assert str(folder) in logged[0].getMessage()


def test_claude_turn_rooted_at_a_worktree_keeps_its_own_code_writable(
    checkout: Path, tmp_path: Path
) -> None:
    worktree = checkout / ".worktrees" / "fix"
    settings = claude_settings(worktree, tmp_path)
    assert settings["sandbox"]["filesystem"]["denyWrite"] == []
    assert not any("Raticode" in rule for rule in settings["permissions"]["deny"])


def test_claude_turn_rooted_inside_the_running_package_is_read_only_there(
    checkout: Path, tmp_path: Path
) -> None:
    inner = checkout / "src" / "gofer" / "ui"
    inner.mkdir()
    deny_write = claude_settings(inner, tmp_path)["sandbox"]["filesystem"]["denyWrite"]
    assert str(inner) in deny_write


def test_read_only_claude_turn_adds_no_code_rules(checkout: Path, tmp_path: Path) -> None:
    settings = claude_sandbox.sandbox_settings(
        root=checkout, data_dir=tmp_path / "data", read_only=True
    )
    assert settings["sandbox"]["filesystem"]["denyWrite"] == [str(checkout)]


def access(rules: dict[str, Any], cwd: Path, path: Path) -> str:
    """Codex's answer at ``path``: the most specific entry wins (tmp roots left out)."""
    entries = [(Path(key), value) for key, value in rules.items() if not key.startswith(":")]
    if (rules.get(":workspace_roots") or {}).get(".") == "write":
        entries.append((cwd, "write"))
    matching = [(len(root.parts), value) for root, value in entries if path.is_relative_to(root)]
    return max(matching, key=lambda item: item[0])[1] if matching else "read"


@pytest.mark.usefixtures("credential_guards")
@pytest.mark.parametrize("worktree", [False, True], ids=["checkout", "worktree"])
def test_codex_workspace_write_turn_cant_change_raticodes_code(
    checkout: Path, worktree: bool
) -> None:
    cwd = checkout / ".worktrees" / "fix" if worktree else checkout
    command = codex_sandbox.credential_guard(
        ["codex", "exec", "--sandbox", "workspace-write", "--cd", str(cwd), "hi"]
    )
    config = codex_sandbox.app_server_config(command)
    assert config is not None
    rules = config[f"permissions.{codex_sandbox.PROFILE}.filesystem"]
    for folder in code(checkout):
        assert access(rules, cwd, folder / "x") == "read"
    assert access(rules, cwd, checkout / ".worktrees" / "fix" / "src" / "gofer" / "x") == "write"
    assert access(rules, cwd, cwd / "notes.md") == "write"


def test_packaged_builds_find_no_code_in_a_project(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    installed = [tmp_path / "opt" / "Raticode" / "gofer", tmp_path / "opt" / "Raticode"]
    assert trusted_code.protected_code([project], folders=installed) == []


def test_code_folders_name_the_running_package_venv_and_electron(checkout: Path) -> None:
    assert trusted_code.code_folders() == code(checkout)
