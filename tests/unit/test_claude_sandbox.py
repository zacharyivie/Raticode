"""Claude Code's OS sandbox for unattended runs (self-work and reviews)."""

from __future__ import annotations

import contextlib
import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import pytest

from gofer.core import command_slots, secrets_folder
from gofer.ui import chat, claude_sandbox
from gofer.ui.chat import ChatProviderError, stream_workflow_chat
from gofer.utils import process
from tests.helpers.sandbox_probes import bubblewrap_starts, run_probe


def test_sandbox_is_unavailable_on_windows_and_without_its_tools() -> None:
    assert "Windows" in str(claude_sandbox.unavailable_reason("win32"))
    assert claude_sandbox.unavailable_reason("darwin", is_file=lambda _path: True) is None
    assert "sandbox-exec" in str(
        claude_sandbox.unavailable_reason("darwin", is_file=lambda _path: False)
    )
    assert claude_sandbox.unavailable_reason("linux", which=lambda tool: f"/usr/bin/{tool}") is None
    missing = claude_sandbox.unavailable_reason(
        "linux", which=lambda tool: None if tool == "bwrap" else "/usr/bin/socat"
    )
    assert missing is not None and "bubblewrap (bwrap)" in missing and "socat," not in missing


def test_settings_lock_down_the_shell_and_deny_secrets_to_every_tool(tmp_path: Path) -> None:
    data = tmp_path / "data"
    project = tmp_path / "project"
    scratch = data / "rem-work" / "turn-scratch" / "run-verify"
    skills = tmp_path / "skills"
    settings = claude_sandbox.sandbox_settings(
        root=project,
        data_dir=data,
        read_only=True,
        writable=[scratch, None],
        visible=[scratch],
        protected=[skills, tmp_path],
    )
    sandbox = settings["sandbox"]
    assert sandbox["enabled"] is True
    assert sandbox["failIfUnavailable"] is True
    assert sandbox["allowUnsandboxedCommands"] is False
    assert sandbox["network"] == {"allowedDomains": [], "strictAllowlist": True}
    files = sandbox["filesystem"]
    assert {"~/.ssh", "~/.claude", "~/.claude.json", str(data.resolve())} <= set(files["denyRead"])
    assert files["allowWrite"] == [str(scratch.resolve())]
    # The read-only project and the skills folder are protected. tmp_path holds
    # the scratch folder, and a denied folder would deny everything inside it.
    assert files["denyWrite"] == [str(project.resolve()), str(skills.resolve())]
    assert str(scratch.resolve()) in files["allowRead"]
    deny = settings["permissions"]["deny"]
    for rule in (
        "Read(~/.ssh/**)",
        "Read(~/.claude/**)",
        "Read(~/.claude.json)",
        "Edit(~/.ssh/**)",
    ):
        assert rule in deny
    # Absolute paths in permission rules start with two slashes.
    assert f"Read(/{data.resolve()}/devices/**)" in deny


def test_turn_rooted_at_a_source_checkout_cant_change_raticodes_own_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import gofer

    # A source checkout whose gofer package and .venv are the ones running Raticode,
    # with a worktree of its own, where Raticode's changes are made.
    checkout = tmp_path / "Raticode"
    worktree = checkout / ".worktrees" / "fix"
    for folder in (checkout, worktree):
        (folder / "src" / "gofer").mkdir(parents=True)
        (folder / "src" / "gofer" / "__init__.py").write_text("", encoding="utf-8")
        (folder / "pyproject.toml").write_text("", encoding="utf-8")
        (folder / ".venv" / "bin").mkdir(parents=True)
        (folder / "frontend" / "electron").mkdir(parents=True)
    checkout = checkout.resolve()
    worktree = worktree.resolve()
    monkeypatch.setattr(gofer, "__file__", str(checkout / "src" / "gofer" / "__init__.py"))
    monkeypatch.setattr(sys, "prefix", str(checkout / ".venv"))
    code = [checkout / "src" / "gofer", checkout / ".venv", checkout / "frontend" / "electron"]

    def settings_at(root: Path) -> dict[str, Any]:
        return claude_sandbox.sandbox_settings(
            root=root, data_dir=tmp_path / "data", read_only=False, writable=[tmp_path / "s"]
        )

    settings = settings_at(checkout)
    deny_write = settings["sandbox"]["filesystem"]["denyWrite"]
    deny = settings["permissions"]["deny"]
    for folder in code:
        assert str(folder) in deny_write, f"{folder} is writable: {deny_write}"
        # The Edit and Write tools run in Claude Code itself, outside the sandbox.
        assert f"Edit(/{folder}/**)" in deny
    assert not any(Path(path).is_relative_to(worktree) for path in deny_write)

    # A turn in the worktree changes its own copy; the running code isn't inside it.
    settings = settings_at(worktree)
    assert settings["sandbox"]["filesystem"]["denyWrite"] == []
    assert not any(str(checkout) in rule for rule in settings["permissions"]["deny"])


def test_no_secrets_folder_adds_nothing(tmp_path: Path) -> None:
    assert claude_sandbox.secrets_folders() == []
    settings = claude_sandbox.sandbox_settings(
        root=tmp_path / "project", data_dir=tmp_path / "data", read_only=False
    )
    deny_read = settings["sandbox"]["filesystem"]["denyRead"]
    data = (tmp_path / "data").resolve()
    assert deny_read == [*claude_sandbox.secret_paths(), str(data), str(data / "provider-configs")]


def test_headless_secrets_folders_are_hidden_from_the_shell_and_read_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configured = tmp_path / "secrets"
    configured.mkdir(mode=0o700)
    secrets_folder.configure_secrets_dir(configured)
    # systemd's folder is hidden too, also after startup sealed it out of the environment.
    systemd = tmp_path / "run" / "credentials" / "raticode.service"
    systemd.mkdir(parents=True)
    monkeypatch.setenv(secrets_folder.CREDENTIALS_DIRECTORY_ENV, str(systemd))
    process.seal_credential_env((secrets_folder.CREDENTIALS_DIRECTORY_ENV,))
    assert secrets_folder.CREDENTIALS_DIRECTORY_ENV not in os.environ
    # A symlinked name for the folder is hidden under both names.
    alias = tmp_path / "secrets-link"
    alias.symlink_to(configured, target_is_directory=True)
    secrets_folder.configure_secrets_dir(alias)

    settings = claude_sandbox.sandbox_settings(
        root=tmp_path / "project", data_dir=tmp_path / "data", read_only=True
    )
    deny_read = settings["sandbox"]["filesystem"]["denyRead"]
    deny = settings["permissions"]["deny"]
    for folder in (alias, configured.resolve(), systemd.resolve()):
        assert str(folder) in deny_read
        for tool in ("Read", "Edit"):
            assert f"{tool}(/{folder})" in deny
            assert f"{tool}(/{folder}/**)" in deny
    # The usual credential stores are still there.
    assert "~/.ssh" in deny_read and "Read(~/.ssh/**)" in deny


def test_every_hidden_file_is_denied_to_the_shell_and_the_read_tool(tmp_path: Path) -> None:
    # Claude Code binds an empty file over each denyRead path again at every shell
    # command, so a file left out of the list would be readable for the whole turn.
    other = tmp_path / "other project"
    hidden_files = [
        other / ".env",
        other / "deploy" / "service-account.json",
        tmp_path / "keys" / "id_ed25519",
        *(tmp_path / f"project-{n}" / ".npmrc" for n in range(300)),
        # Listed twice, as when two projects' key files are gathered together.
        other / ".env",
    ]
    settings = claude_sandbox.sandbox_settings(
        root=tmp_path / "project",
        data_dir=tmp_path / "data",
        read_only=False,
        hidden_files=hidden_files,
    )
    deny_read = settings["sandbox"]["filesystem"]["denyRead"]
    deny = settings["permissions"]["deny"]
    for path in hidden_files:
        assert str(path) in deny_read, f"{path} is readable to the shell"
        # Absolute paths in permission rules start with two slashes.
        assert f"Read(/{path})" in deny, f"{path} is readable to the Read tool"
    # One entry each: hundreds of files keep the settings short.
    assert len(deny_read) == len(set(deny_read))
    assert sum(rule == f"Read(/{other / '.env'})" for rule in deny) == 1


def test_writer_projects_stay_writable_and_data_folder_work_stays_visible(tmp_path: Path) -> None:
    data = tmp_path / "data"
    root = data / "rem-work" / "task-1"
    settings = claude_sandbox.sandbox_settings(root=root, data_dir=data, read_only=False)
    files = settings["sandbox"]["filesystem"]
    assert files["denyWrite"] == []
    # A projectless task works inside the hidden data folder.
    assert files["allowRead"] == [str(root.resolve())]


def test_a_readable_parent_never_hides_a_writable_folder(tmp_path: Path) -> None:
    data = tmp_path / "data"
    slots = data / "command-slots"
    settings = claude_sandbox.sandbox_settings(
        root=tmp_path / "project",
        data_dir=data,
        read_only=True,
        writable=[slots / "activity"],
        visible=[slots, slots / "bin"],
    )
    readable = settings["sandbox"]["filesystem"]["allowRead"]
    assert readable == [str((slots / "bin").resolve()), str((slots / "activity").resolve())]


SESSION = "4a8e7f0c-1b2d-4c3e-9f00-0123456789ab"


def test_a_sandboxed_turn_reads_its_saved_tool_outputs_but_nothing_else_of_claudes_folder(
    tmp_path: Path,
) -> None:
    config = Path("~/.claude").expanduser()
    project = tmp_path / "my project.v2"
    project.mkdir()
    settings = claude_sandbox.sandbox_settings(
        root=project,
        data_dir=tmp_path / "data",
        read_only=False,
        claude_env={"CLAUDE_CONFIG_DIR": str(config)},
        session_id=SESSION,
    )
    files = settings["sandbox"]["filesystem"]
    # Cut with a hash past 200 characters (test_claude_project_names_match_claude_codes).
    name = claude_sandbox.claude_project_name(project.resolve(), {})
    saved = config.resolve() / "projects" / name / SESSION / "tool-results"
    assert str(saved) in files["allowRead"]
    assert saved.is_dir() and stat.S_IMODE(saved.stat().st_mode) == 0o700
    assert stat.S_IMODE(saved.parent.stat().st_mode) == 0o700
    # Only that folder: settings, sign-in, other sessions and the memory of a project
    # that has none stay hidden, and the shell writes none of it.
    assert [p for p in files["allowRead"] if Path(p).is_relative_to(config.resolve())] == [
        str(saved)
    ]
    assert "~/.claude" in files["denyRead"]
    assert not any(Path(p).is_relative_to(config.resolve()) for p in files["allowWrite"])
    # Deny rules beat allow rules, so the Read and Edit tools still reach none of it.
    deny = settings["permissions"]["deny"]
    for tool in ("Read", "Edit"):
        assert f"{tool}(~/.claude/**)" in deny
        assert f"{tool}(~/.claude)" in deny
    # A session ID that isn't one names no folder.
    odd = claude_sandbox.sandbox_settings(
        root=project,
        data_dir=tmp_path / "data",
        read_only=False,
        claude_env={},
        session_id="../../settings",
    )
    assert not any(
        Path(p).is_relative_to(config.resolve()) for p in odd["sandbox"]["filesystem"]["allowRead"]
    )


def test_an_accounts_saved_outputs_and_its_main_checkouts_memory_are_readable(
    tmp_path: Path,
) -> None:
    data = tmp_path / "data"
    account = data / "claude-accounts" / "work"
    account.mkdir(parents=True)
    checkout = tmp_path / "repo"
    checkout.mkdir()
    for args in (
        ["init", "-q", "-b", "main"],
        ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q",
         "--allow-empty", "-m", "start"],
        ["worktree", "add", "-q", "-b", "fix", str(checkout / ".worktrees" / "fix")],
    ):  # fmt: skip
        subprocess.run(["git", "-C", str(checkout), *args], check=True)
    worktree = (checkout / ".worktrees" / "fix").resolve()
    projects = account.resolve() / "projects"
    # Claude Code keys auto-memory by the main checkout, not the worktree.
    memory = projects / claude_sandbox.claude_project_name(checkout.resolve(), {}) / "memory"
    memory.mkdir(parents=True)
    (memory / "MEMORY.md").write_text("- [Fact](fact.md)\n", encoding="utf-8")
    other_session = projects / claude_sandbox.claude_project_name(worktree, {}) / "other"
    other_session.mkdir(parents=True)

    settings = claude_sandbox.sandbox_settings(
        root=worktree,
        data_dir=data,
        read_only=False,
        claude_env={"CLAUDE_CONFIG_DIR": str(account)},
        session_id=SESSION,
    )
    files = settings["sandbox"]["filesystem"]
    saved = projects / claude_sandbox.claude_project_name(worktree, {}) / SESSION / "tool-results"
    assert saved.is_dir()
    assert [p for p in files["allowRead"] if Path(p).is_relative_to(account.resolve())] == [
        str(saved),
        str(memory),
    ]
    # The account folder is inside the hidden data folder.
    assert str(data.resolve()) in files["denyRead"]
    assert str(memory) not in files["allowWrite"]


def test_claude_project_names_match_claude_codes(monkeypatch: pytest.MonkeyPatch) -> None:
    assert claude_sandbox.claude_project_name(Path("/home/x/.worktrees/a_b"), {}) == (
        "-home-x--worktrees-a-b"
    )
    # Past 200 characters the name is cut and a hash follows. Written by Claude Code
    # 2.1.319's own function in Node: a non-BMP character is two UTF-16 units.
    long = Path("/home/someone/" + "long folder name é " * 12 + "\U0001f400")
    assert claude_sandbox.claude_project_name(long, {}) == (
        "-home-someone-" + "long-folder-name---" * 9 + "long-folder-nam-yrb7ep"
    )
    # CLAUDE_CODE_PROJECT_DIR_NAME counts only with CLAUDE_CONFIG_DIR, and only when valid.
    named = {"CLAUDE_CODE_PROJECT_DIR_NAME": "proj_1"}
    assert claude_sandbox.claude_project_name(Path("/a"), named) == "-a"
    with_config = {**named, "CLAUDE_CONFIG_DIR": "/c"}
    assert claude_sandbox.claude_project_name(Path("/a"), with_config) == "proj_1"
    for bad in ("con", "a/b", ""):
        env = {**with_config, "CLAUDE_CODE_PROJECT_DIR_NAME": bad}
        assert claude_sandbox.claude_project_name(Path("/a"), env) == "-a"


def test_sandbox_instructions_say_to_read_saved_outputs_with_the_shell() -> None:
    text = claude_sandbox.sandbox_instructions(read_only=False, scratch=None)
    assert (
        "Claude Code saves a long tool output in your tool-results folder, "
        "projects/<project>/<session ID>/tool-results in ~/.claude or the account's own "
        "Claude folder, and gives you the file's path. The shell can read that folder and "
        "the project's auto-memory folder, but the Read tool can't, so read saved outputs "
        "with the shell (sed -n, grep, head)."
    ) in text
    # allowed_domains can't open the way to the backend either.
    assert (
        "Shell commands have no network access, including Raticode's own backend, and the "
        "Bash tool's allowed_domains can't widen it."
    ) in text


def test_sandbox_environment_moves_temp_and_read_only_caches(tmp_path: Path) -> None:
    writer = claude_sandbox.sandbox_environment(tmp_path, read_only=False)
    assert writer == {
        "CLAUDE_CODE_TMPDIR": str(tmp_path),
        "npm_config_cache": str(tmp_path / "npm-cache"),
        command_slots.SANDBOX_ENV: "1",
    }
    reader = claude_sandbox.sandbox_environment(tmp_path, read_only=True)
    assert reader["MYPY_CACHE_DIR"] == str(tmp_path / "mypy-cache")
    assert "no:cacheprovider" in reader["PYTEST_ADDOPTS"]
    # Claude Code picks the sandbox's $TMPDIR itself, and Playwright and other
    # tools still need the user's own cache folder.
    assert not {"TMPDIR", "TMP", "TEMP", "XDG_CACHE_HOME"} & set(reader)


def test_git_common_dir_is_reported_only_outside_the_worktree(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "init", "-q", str(repo)], check=True)
    (repo / "a").write_text("a")
    subprocess.run([*git, "-C", str(repo), "add", "a"], check=True)
    subprocess.run([*git, "-C", str(repo), "commit", "-qm", "init"], check=True)
    worktree = tmp_path / "wt"
    subprocess.run([*git, "-C", str(repo), "worktree", "add", "-q", str(worktree)], check=True)
    assert claude_sandbox.git_common_dir(repo) is None
    assert claude_sandbox.git_common_dir(worktree) == (repo / ".git").resolve()
    assert claude_sandbox.git_common_dir(tmp_path / "missing") is None


def _project_with_nested_repository(tmp_path: Path) -> tuple[Path, Path]:
    """A project holding a nested repository whose ``.git`` has no ``commondir``."""
    root = tmp_path / "project"
    nested = root / "vendor" / "lib"
    for folder in (root, nested):
        folder.mkdir(parents=True)
        subprocess.run([*_GIT, "init", "-q", str(folder)], check=True)
    (nested / "a.txt").write_text("one\n")
    subprocess.run([*_GIT, "-C", str(nested), "add", "a.txt"], check=True)
    subprocess.run([*_GIT, "-C", str(nested), "commit", "-qm", "first"], check=True)
    assert not os.path.lexists(nested / ".git" / "commondir")
    return root, nested


def test_a_nested_repositorys_missing_commondir_is_written_as_itself_and_kept_read_only(
    tmp_path: Path,
) -> None:
    """A turn that could create commondir in a nested .git would point git at a config
    it wrote. It is written first as ".", which git reads as no file, then kept
    read-only like the root checkout's own."""
    root, nested = _project_with_nested_repository(tmp_path)
    dot_git = (nested / ".git").resolve()

    limits = claude_sandbox.nested_git_limits(root)

    assert dot_git / "commondir" in limits.read_only
    assert (dot_git / "commondir").read_text(encoding="utf-8").strip() == "."
    status = subprocess.run(["git", "-C", str(nested), "status"], capture_output=True, check=False)
    assert status.returncode == 0, status.stderr
    assert _git_reads(nested, "--git-common-dir") == dot_git


@pytest.mark.skipif(
    sys.platform == "win32" or not hasattr(os, "geteuid") or os.geteuid() == 0,
    reason="needs POSIX permissions that bind a non-root user",
)
def test_a_nested_git_folder_where_commondir_cant_be_written_is_read_only_whole(
    tmp_path: Path,
) -> None:
    root, nested = _project_with_nested_repository(tmp_path)
    dot_git = nested / ".git"
    dot_git.chmod(0o555)
    try:
        limits = claude_sandbox.nested_git_limits(root)
        settings = claude_sandbox.sandbox_settings(
            root=root, data_dir=tmp_path / "data", read_only=False
        )
    finally:
        dot_git.chmod(0o755)

    assert dot_git.resolve() in limits.read_only
    assert dot_git.resolve() not in limits.writable
    assert not os.path.lexists(dot_git / "commondir")
    assert str(dot_git.resolve()) in settings["sandbox"]["filesystem"]["denyWrite"]


_GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]


def _repo_with_worktree(folder: Path) -> tuple[Path, Path]:
    """A repository at ``folder/repo`` with one commit and a ``git worktree add`` checkout."""
    repo = folder / "repo"
    repo.mkdir(parents=True)
    subprocess.run([*_GIT, "init", "-q", str(repo)], check=True)
    (repo / "a").write_text("a")
    subprocess.run([*_GIT, "-C", str(repo), "add", "a"], check=True)
    subprocess.run([*_GIT, "-C", str(repo), "commit", "-qm", "init"], check=True)
    worktree = folder / "wt"
    subprocess.run([*_GIT, "-C", str(repo), "worktree", "add", "-q", str(worktree)], check=True)
    return repo, worktree


def _git_reads(folder: Path, flag: str) -> Path:
    """What git itself resolves for ``folder``, to show a planted pointer does work."""
    completed = subprocess.run(
        ["git", "-C", str(folder), "rev-parse", "--path-format=absolute", flag],
        check=True,
        capture_output=True,
        text=True,
    )
    return Path(completed.stdout.strip()).resolve()


def test_a_dot_git_file_pointing_at_another_repositorys_worktree_gets_no_shared_git(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    other, other_worktree = _repo_with_worktree(tmp_path / "other")
    _, own_worktree = _repo_with_worktree(tmp_path / "own")
    other_admin = (other / ".git" / "worktrees" / other_worktree.name).resolve()
    # An earlier turn rewrote its own worktree's .git file.
    (own_worktree / ".git").write_text(f"gitdir: {other_admin}\n")
    assert _git_reads(own_worktree, "--git-common-dir") == (other / ".git").resolve()

    with caplog.at_level("WARNING", logger=claude_sandbox.__name__):
        assert claude_sandbox.repository_git_dir(own_worktree) is None
        assert claude_sandbox.git_common_dir(own_worktree) is None
    refusals = [r for r in caplog.records if "gets no write access" in r.getMessage()]
    assert len(refusals) == 1  # Logged once, not on every turn.
    assert "doesn't list" in refusals[0].getMessage()


def test_a_worker_made_git_folder_naming_another_repository_gets_no_shared_git(
    tmp_path: Path,
) -> None:
    other, _ = _repo_with_worktree(tmp_path / "other")
    _, own_worktree = _repo_with_worktree(tmp_path / "own")
    # A folder the turn could write, made to look like a worktree folder of the other
    # repository, even naming this checkout back in its own gitdir file.
    planted = own_worktree / ".planted-git"
    planted.mkdir()
    (planted / "HEAD").write_text("ref: refs/heads/master\n")
    (planted / "commondir").write_text(f"{(other / '.git').resolve()}\n")
    (planted / "gitdir").write_text(f"{(own_worktree / '.git').resolve()}\n")
    (own_worktree / ".git").write_text(f"gitdir: {planted.resolve()}\n")
    assert _git_reads(own_worktree, "--git-common-dir") == (other / ".git").resolve()

    assert claude_sandbox.repository_git_dir(own_worktree) is None
    assert claude_sandbox.git_common_dir(own_worktree) is None


def test_a_linked_worktree_and_its_subfolder_get_their_repositorys_git(tmp_path: Path) -> None:
    repo, worktree = _repo_with_worktree(tmp_path)
    common = (repo / ".git").resolve()
    assert claude_sandbox.repository_git_dir(worktree) == common
    assert claude_sandbox.repository_git_dir(repo) == common
    sub = worktree / "app"
    sub.mkdir()
    assert claude_sandbox.git_common_dir(sub) == common
    # A main checkout whose .git is a link to another folder isn't its own repository.
    linked = tmp_path / "linked"
    linked.mkdir()
    (linked / ".git").symlink_to(repo / ".git")
    assert claude_sandbox.repository_git_dir(linked) is None


def test_git_dir_in_the_environment_naming_another_repository_gets_no_shared_git(
    monkeypatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A backend started from a git hook can inherit GIT_DIR, which git reads before
    the checkout's own .git folder: the turn would be handed that repository's .git."""
    other, _ = _repo_with_worktree(tmp_path / "other")
    own, _ = _repo_with_worktree(tmp_path / "own")
    other_git = (other / ".git").resolve()
    monkeypatch.setenv("GIT_DIR", str(other_git))
    assert _git_reads(own, "--absolute-git-dir") == other_git

    with caplog.at_level("WARNING", logger=claude_sandbox.__name__):
        assert claude_sandbox.repository_git_dir(own) is None
    refusals = [r.getMessage() for r in caplog.records if "gets no write access" in r.getMessage()]
    assert refusals == [
        f"A sandboxed turn in {own} gets no write access to {other_git}: "
        f"{own.resolve() / '.git'} is a folder, but git reads {other_git}."
    ]


def test_a_checkout_git_names_that_isnt_the_turns_or_has_no_dot_git_is_refused(
    tmp_path: Path,
) -> None:
    repo, _ = _repo_with_worktree(tmp_path)
    common = (repo / ".git").resolve()
    elsewhere = (tmp_path / "elsewhere").resolve()
    elsewhere.mkdir()
    # git named a checkout that doesn't hold the turn's folder.
    reason = claude_sandbox._unlisted_checkout(elsewhere, repo.resolve(), common, common)
    assert reason == f"git names {repo.resolve()} as the checkout, which doesn't hold the folder"
    # The checkout git named has no .git at all (removed after git looked).
    reason = claude_sandbox._unlisted_checkout(elsewhere, elsewhere, common, common)
    assert reason == f"{elsewhere / '.git'} is missing"
    # The real checkout still passes, so the refusals above are the guard's.
    assert claude_sandbox._unlisted_checkout(repo.resolve(), repo.resolve(), common, common) is None


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform == "win32", reason="Claude Code has no sandbox on Windows")
async def test_a_chat_turn_in_a_linked_worktree_may_write_its_repositorys_git(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(claude_sandbox, "unavailable_reason", lambda: None)
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run([*_GIT, "init", "-q", str(repo)], check=True)
    (repo / "a").write_text("a")
    subprocess.run([*_GIT, "-C", str(repo), "add", "a"], check=True)
    subprocess.run([*_GIT, "-C", str(repo), "commit", "-qm", "init"], check=True)
    # The fake turn works in tmp_path/project, here a `git worktree add` checkout.
    project = tmp_path / "project"
    subprocess.run([*_GIT, "-C", str(repo), "worktree", "add", "-q", str(project)], check=True)

    seen = await _fake_claude_turn(
        monkeypatch,
        tmp_path,
        {"readOnly": False, "claudeSandbox": True, "runId": "run"},
        scratch=tmp_path / "data" / "rem-work" / "turn-scratch" / "run-wt",
    )
    argv = seen["argv"]
    settings = json.loads(argv[argv.index("--settings") + 1])
    common = (repo / ".git").resolve()
    # Its commits write the branch `git worktree add` made, here "project", and their
    # objects go to the turn's own folder rather than the shared one.
    assert _shell_can_write(settings, common / "refs" / "heads" / "project")
    assert _shell_can_write(settings, common / "worktrees" / "project" / "index.lock")
    assert not _shell_can_write(settings, common)
    assert not _shell_can_write(settings, common / "objects" / "ab")
    quarantine = Path(seen["env"]["GIT_OBJECT_DIRECTORY"])
    assert _shell_can_write(settings, quarantine / "ab")
    assert seen["env"]["GIT_ALTERNATE_OBJECT_DIRECTORIES"] == str(common / "objects")
    # Its git wrapper comes ahead of every other folder but command slots' wrappers, so
    # other repositories keep their own objects folder (git_quarantine.wrapper_script).
    wrapper = Path(seen["env"]["RATICODE_GIT_WRAPPER"])
    assert str(wrapper) in seen["env"]["PATH"].split(os.pathsep)[:2]
    _assert_wrapper_read_only(settings, wrapper, quarantine)
    # The turn ended, so its folder was copied back and removed.
    assert not quarantine.exists()
    assert not wrapper.exists()


def _assert_wrapper_read_only(settings: dict[str, Any], wrapper: Path, quarantine: Path) -> None:
    """The git wrapper is on the PATH of processes outside the sandbox too, so the turn
    may read and run it but never change it, by the shell or the Edit and Write tools."""
    assert not wrapper.is_relative_to(quarantine)
    files = settings["sandbox"]["filesystem"]
    assert str(wrapper) in files["allowRead"]
    for path in (wrapper, wrapper / "git", wrapper / "git.new"):
        assert not _shell_can_write(settings, path), path
        assert not [p for p in files["allowWrite"] if wrapper.is_relative_to(p)]
    assert wrapper in _edit_denied_paths(settings), settings["permissions"]


@pytest.mark.skipif(sys.platform == "win32", reason="command slots are POSIX only")
def test_sandboxed_slot_commands_skip_their_own_systemd_scope(monkeypatch, tmp_path) -> None:
    started: list[dict[str, Any]] = []

    def fake_run_child(argv, env, *, limit=None, scoped=True, notify=None):
        started.append({"argv": argv, "limit": limit, "scoped": scoped})
        return 0

    monkeypatch.setattr(command_slots, "_run_child", fake_run_child)
    monkeypatch.setattr(command_slots, "acquire", lambda *args, **kwargs: None)
    monkeypatch.setenv(command_slots.ROOT_ENV, str(tmp_path))
    monkeypatch.setenv(command_slots.SLICE_ENV, command_slots.SLICE)
    monkeypatch.delenv(command_slots.HELD_ENV, raising=False)
    monkeypatch.delenv(command_slots.ACTIVITY_ENV, raising=False)
    monkeypatch.setattr(command_slots, "command_memory_limit", lambda: 1024)
    # This computer's own bus may be out of reach (a sandboxed test run); stand in for one.
    monkeypatch.setattr(command_slots, "_user_bus_reachable", lambda path: True)
    assert command_slots.run("test", ["true"]) == 0
    monkeypatch.setenv(command_slots.SANDBOX_ENV, "1")
    assert command_slots.run("test", ["true"]) == 0
    # A sandboxed command keeps its limit; Raticode measures its processes instead.
    assert [(s["limit"], s["scoped"]) for s in started] == [(1024, True), (1024, False)]


async def _fake_claude_turn(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    managed: dict[str, Any] | None,
    *,
    scratch: Path | None = None,
    during: str = "",
    cli: Path | None = None,
    workflow: dict[str, Any] | None = None,
    permission_mode: str = "dontAsk",
    **options: Any,
) -> dict[str, Any]:
    """Run one turn through a fake Claude CLI that records argv and env.

    ``managed`` is the turn's ``remManagedTask`` (None leaves it out); ``workflow`` adds
    keys to the turn's workflow and ``options`` to the call.
    """
    report = tmp_path / "report.json"
    script = tmp_path / "fake_claude.py"
    script.write_text(
        "import json, os, sys\n" + during + f"report = open({str(report)!r}, 'w')\n"
        "report.write(json.dumps({'argv': sys.argv, 'env': dict(os.environ)}))\n"
        "report.close()\n"
        "print(json.dumps({'type':'result','session_id':'claude-1','result':'done'}))\n"
    )
    gof = tmp_path / "trusted" / "gof"
    gof.parent.mkdir(exist_ok=True)
    gof.write_text("#!/bin/sh\n")
    gof.chmod(0o755)

    async def no_compaction(**options):
        return options["messages"], False

    real_build_command = chat._build_chat_command

    def build_command(**options):
        return [sys.executable, str(script), *real_build_command(**options)[1:]]

    monkeypatch.setattr(chat, "_compact_chat_messages_if_needed", no_compaction)
    monkeypatch.setattr(chat, "resolve_provider_executable", lambda _: sys.executable)
    monkeypatch.setattr(chat, "ensure_local_gofer_cli", lambda _data_dir: cli or gof)
    monkeypatch.setattr(chat, "_build_chat_command", build_command)
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    events = [
        event
        async for event in stream_workflow_chat(
            provider="claude_code",
            model="cli-default",
            messages=[{"role": "user", "body": "review the change"}],
            workflow={
                "projectRoot": str(project),
                "chatThreadId": "thread-1",
                "remResources": {},
                **({"remManagedTask": managed} if managed is not None else {}),
                **(workflow or {}),
            },
            working_dir=project,
            data_dir=options.pop("data_dir", tmp_path / "data"),
            permission_mode=permission_mode,
            trusted_scratch_dir=scratch,
            **options,
        )
    ]
    assert events[-1]["type"] == "final", events[-1]
    seen: dict[str, Any] = json.loads(report.read_text())
    return seen


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform == "win32", reason="Claude Code has no sandbox on Windows")
async def test_unattended_claude_turns_pass_sandbox_settings(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(claude_sandbox, "unavailable_reason", lambda: None)
    scratch = tmp_path / "data" / "rem-work" / "turn-scratch" / "run-verify"
    seen = await _fake_claude_turn(
        monkeypatch,
        tmp_path,
        {"readOnly": True, "claudeSandbox": True, "runId": "run"},
        scratch=scratch,
    )
    argv, env = seen["argv"], seen["env"]
    assert argv.count("--settings") == 1
    settings = json.loads(argv[argv.index("--settings") + 1])
    files = settings["sandbox"]["filesystem"]
    assert settings["sandbox"]["failIfUnavailable"] is True
    assert files["denyWrite"][0] == str((tmp_path / "project").resolve())
    assert str(scratch.resolve()) in files["allowWrite"]
    # The command-slot hook still queues tests, and its progress file stays writable.
    slots = (tmp_path / "data" / "command-slots").resolve()
    assert settings["hooks"]["PreToolUse"][0]["matcher"] == "Bash"
    assert str(slots / "activity") in files["allowWrite"]
    assert str(slots / "bin") in files["allowRead"]
    # A read-only parent would hide the writable progress folder inside it.
    assert str(slots) not in files["allowRead"]
    assert str(slots / "activity") in files["allowRead"]
    assert "Read(~/.ssh/**)" in settings["permissions"]["deny"]
    # The turn names its session, so its shell may read the outputs Claude Code saves.
    session = argv[argv.index("--session-id") + 1]
    project = claude_sandbox.claude_project_name((tmp_path / "project").resolve(), {})
    saved = Path("~/.claude").expanduser().resolve() / "projects" / project / session
    assert str(saved / "tool-results") in files["allowRead"]
    assert "~/.claude" in files["denyRead"]
    # The data folder isn't an extra directory, which the sandbox would make writable.
    added = [argv[i + 1] for i, arg in enumerate(argv) if arg == "--add-dir"]
    assert str((tmp_path / "data").resolve()) not in added
    assert env["CLAUDE_CODE_TMPDIR"] == str(scratch)
    assert env["MYPY_CACHE_DIR"] == str(scratch / "mypy-cache")
    assert env[command_slots.SANDBOX_ENV] == "1"


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform == "win32", reason="Claude Code has no sandbox on Windows")
async def test_an_unattended_turns_mcp_config_is_in_a_folder_its_tools_cant_read(
    monkeypatch, tmp_path
) -> None:
    """The MCP config, with Raticode's tool tokens, was in /tmp, where any turn's shell
    could read it. It is in the data folder's provider-configs now, which the sandbox
    and every file tool deny, while Claude Code itself still reads it."""
    monkeypatch.setattr(claude_sandbox, "unavailable_reason", lambda: None)
    data = tmp_path / "data"
    configs = (data / "provider-configs").resolve()
    capability = "http://127.0.0.1:9/synthetic-capability-token-0123456789"
    loaded = tmp_path / "loaded.json"
    seen = await _fake_claude_turn(
        monkeypatch,
        tmp_path,
        {"readOnly": False, "claudeSandbox": True, "runId": "run"},
        scratch=data / "rem-work" / "turn-scratch" / "run-mcp",
        # The fake CLI loads its servers from the file, as Claude Code does at start.
        during=(
            "config = sys.argv[sys.argv.index('--mcp-config') + 1]\n"
            f"open({str(loaded)!r}, 'w').write(json.dumps("
            "{'path': config, 'servers': json.load(open(config))['mcpServers']}))\n"
        ),
        workflow={
            "remResources": {"mcpServers": [{"name": "tracker", "type": "http", "url": capability}]}
        },
    )
    argv = seen["argv"]
    assert capability not in " ".join(argv)
    config = json.loads(loaded.read_text())
    path = Path(config["path"])
    assert path.is_relative_to(configs) and path.parent.parent == configs
    assert config["servers"]["tracker"]["url"] == capability
    # Gone once the turn ends.
    assert not path.parent.exists()
    settings = json.loads(argv[argv.index("--settings") + 1])
    assert str(configs) in settings["sandbox"]["filesystem"]["denyRead"]
    deny = settings["permissions"]["deny"]
    for tool in ("Read", "Edit", "Grep", "Glob"):
        assert f"{tool}(/{configs}/**)" in deny
    assert len(deny) == len(set(deny))


def test_private_mcp_config_goes_in_the_data_folders_provider_configs(tmp_path: Path) -> None:
    data = tmp_path / "data"
    inline = '{"mcpServers":{"tracker":{"type":"http","url":"http://127.0.0.1:9/t0k3n"}}}'
    command, folder = chat._private_mcp_config(
        "claude_code", ["claude", "--mcp-config", inline, "-p", "hi"], data
    )
    assert folder is not None
    try:
        config = Path(command[command.index("--mcp-config") + 1])
        assert folder.parent == data.resolve() / "provider-configs" == config.parent.parent
        assert stat.S_IMODE(folder.parent.stat().st_mode) == 0o700
        assert stat.S_IMODE(config.stat().st_mode) == 0o600
        assert config.read_text(encoding="utf-8") == inline
        assert "t0k3n" not in " ".join(command)
    finally:
        shutil.rmtree(folder)


@pytest.mark.asyncio
@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="systemd slices are Linux-only")
async def test_a_sandboxed_claude_turn_starts_inside_raticode_slice(monkeypatch, tmp_path) -> None:
    """The turn and the files it writes in /tmp count against the slice's limits.

    From 0.6.2 the sandbox setting in the turn's own environment made the backend skip
    the scope, so sandboxed turns ran in the backend's cgroup with no swap limit
    (30 Nov 2026: 11 GB of their /tmp files were charged to the dev app's terminal).
    """
    monkeypatch.setattr(claude_sandbox, "unavailable_reason", lambda: None)
    monkeypatch.setattr(command_slots, "systemd_slice_ready", lambda: True)
    monkeypatch.setattr(command_slots, "_user_bus_reachable", lambda path: True)
    monkeypatch.delenv(command_slots.SANDBOX_ENV, raising=False)
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    scopes = tmp_path / "scopes.txt"
    systemd_run = fake_bin / "systemd-run"
    # Records its options, then runs the command after "--" as the real one would.
    systemd_run.write_text(
        "#!/bin/sh\n"
        f'printf "%s\\n" "$*" >> {str(scopes)!r}\n'
        'while [ "$#" -gt 0 ] && [ "$1" != "--" ]; do shift; done\n'
        "shift\n"
        'exec "$@"\n'
    )
    systemd_run.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}")
    scratch = tmp_path / "data" / "rem-work" / "turn-scratch" / "run-work"
    seen = await _fake_claude_turn(
        monkeypatch,
        tmp_path,
        {"claudeSandbox": True, "runId": "run"},
        scratch=scratch,
    )
    assert seen["env"][command_slots.SANDBOX_ENV] == "1"
    [scope] = scopes.read_text().splitlines()
    assert f"--slice={command_slots.SLICE}" in scope.split()


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform == "win32", reason="Claude Code has no sandbox on Windows")
async def test_unattended_claude_turns_skip_project_settings_but_keep_claude_md(
    monkeypatch, tmp_path
) -> None:
    """A project's .claude/settings.json hooks would run outside the sandbox."""
    monkeypatch.setattr(claude_sandbox, "unavailable_reason", lambda: None)
    project = tmp_path / "project"
    (project / ".claude").mkdir(parents=True)
    (project / "CLAUDE.md").write_text("Run the project's own checks.\n")
    (project / ".claude" / "settings.json").write_text('{"hooks": {}}\n')
    seen = await _fake_claude_turn(
        monkeypatch,
        tmp_path,
        {"readOnly": False, "claudeSandbox": True, "runId": "run"},
        scratch=tmp_path / "data" / "rem-work" / "turn-scratch" / "run-x",
    )
    argv = seen["argv"]
    assert argv[argv.index("--setting-sources") + 1] == "user"
    appended = argv[argv.index("--append-system-prompt") + 1]
    assert "Run the project's own checks." in appended
    # Raticode's own settings, with the slot hook, still go in.
    assert "PreToolUse" in json.loads(argv[argv.index("--settings") + 1])["hooks"]


def test_project_instructions_come_from_claude_md_files_but_never_through_links(
    monkeypatch, tmp_path
) -> None:
    home = tmp_path / "home"
    project = home / "code" / "project"
    (project / ".claude").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    (home / ".claude").mkdir()
    (home / "CLAUDE.md").write_text("home rules")
    (home / ".claude" / "CLAUDE.md").write_text("user memory")
    (home / "code" / "CLAUDE.md").write_text("code rules")
    (project / "CLAUDE.md").write_text("project rules")
    (project / ".claude" / "CLAUDE.md").write_text("dot rules")
    for nested in ("app/CLAUDE.md", "node_modules/pkg/CLAUDE.md", ".worktrees/w/CLAUDE.md"):
        (project / nested).parent.mkdir(parents=True)
        (project / nested).write_text("nested")
    secret = tmp_path / "id_rsa"
    secret.write_text("PRIVATE KEY")
    linked = tmp_path / "linked"
    linked.mkdir()
    (linked / "CLAUDE.md").symlink_to(secret)

    args = claude_sandbox.project_instruction_args(project)

    assert args[:2] == ["--setting-sources", "user"]
    text = args[args.index("--append-system-prompt") + 1]
    assert text.index("code rules") < text.index("project rules") < text.index("dot rules")
    # Home's own files stop the walk: the "user" setting source already loads them.
    assert "home rules" not in text and "user memory" not in text
    assert "- app/CLAUDE.md" in text
    assert "node_modules" not in text and ".worktrees" not in text
    # A CLAUDE.md that links to a key file adds nothing, so only the setting is left.
    assert claude_sandbox.project_instruction_args(linked) == ["--setting-sources", "user"]


def test_project_instructions_are_capped(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    project = tmp_path / "project"
    project.mkdir()
    (project / "CLAUDE.md").write_text("x" * (claude_sandbox.MAX_INSTRUCTION_BYTES + 100))
    text = claude_sandbox.project_instruction_args(project)[-1]
    # Measure only the file's body: the header above it names the CLAUDE.md path,
    # which can hold any character the temp folder does.
    body = text.split("checked into the codebase):\n\n", 1)[1]
    body, note = body.split("\n[Cut here: ", 1)
    assert "at most 64 KB" in note
    assert body == "x" * claude_sandbox.MAX_INSTRUCTION_BYTES


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs FIFOs")
def test_an_instruction_file_a_turn_made_a_fifo_is_skipped_without_waiting(tmp_path) -> None:
    """A turn can write its project, so CLAUDE.md may be a FIFO. Opening one to read it
    waited forever for a writer, holding the next turn's start."""
    fifo = tmp_path / "CLAUDE.md"
    os.mkfifo(fifo)
    result: list[str | None] = []
    thread = threading.Thread(
        target=lambda: result.append(claude_sandbox._read_instruction_file(fifo, 1024)),
        daemon=True,
    )
    thread.start()
    thread.join(2)
    waiting = thread.is_alive()
    with contextlib.suppress(OSError):
        os.close(os.open(fifo, os.O_WRONLY | os.O_NONBLOCK))
    thread.join(5)
    assert not waiting, "reading CLAUDE.md waited on a FIFO"
    assert result == [None]


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform == "win32", reason="Claude Code has no sandbox on Windows")
async def test_a_sandboxed_claude_turns_own_commit_loses_its_co_author_line(
    monkeypatch, tmp_path
) -> None:
    """Settings > Rem > Remove Co-authored-by lines reaches the sandboxed shell.

    The fake Claude Code does what its sandbox does to a Bash command's environment
    (2.1.319): it assigns GIT_CONFIG_PARAMETERS its proxy settings, dropping what
    Raticode put there, and appends to GIT_CONFIG_COUNT. Then it runs `git commit`.
    """
    from gofer.core import commit_attribution
    from gofer.core.provider_preferences import save_commit_message_preference

    if not commit_attribution.config_hooks_supported():
        pytest.skip("this git doesn't run hooks named in config")
    monkeypatch.setattr(claude_sandbox, "unavailable_reason", lambda: None)
    save_commit_message_preference({"stripCoAuthors": True})
    source = Path(chat.__file__).resolve().parents[2]
    cli = tmp_path / "trusted" / "Raticode"
    cli.parent.mkdir()
    cli.write_text(
        f"#!/bin/sh\nPYTHONPATH='{source}' exec '{sys.executable}' -m gofer.cli.main \"$@\"\n"
    )
    cli.chmod(0o700)
    repo = tmp_path / "project"
    repo.mkdir()
    for args in (
        ["init", "-q"],
        ["config", "user.name", "T"],
        ["config", "user.email", "t@example.com"],
        ["config", "commit.gpgsign", "false"],
    ):
        subprocess.run(["git", "-C", str(repo), *args], check=True)
    message = "Fix it\n\nCo-Authored-By: Claude <noreply@example.com>\n"
    during = (
        "import subprocess\n"
        "env = dict(os.environ)\n"
        "env['GIT_CONFIG_PARAMETERS'] = "
        "\"'http.proxyAuthMethod=basic' 'credential.http://127.0.0.1:3128.helper='\"\n"
        "n = int(env.get('GIT_CONFIG_COUNT', '0'))\n"
        "env[f'GIT_CONFIG_KEY_{n}'] = 'credential.interactive'\n"
        "env[f'GIT_CONFIG_VALUE_{n}'] = 'false'\n"
        "env['GIT_CONFIG_COUNT'] = str(n + 1)\n"
        f"subprocess.run(['git', 'commit', '-q', '--allow-empty', '-m', {message!r}], env=env,"
        " check=True)\n"
    )
    seen = await _fake_claude_turn(
        monkeypatch,
        tmp_path,
        {"readOnly": False, "claudeSandbox": True, "runId": "run"},
        scratch=tmp_path / "data" / "rem-work" / "turn-scratch" / "run-commit",
        during=during,
        cli=cli,
    )
    log = subprocess.run(
        ["git", "-C", str(repo), "log", "-1", "--format=%B"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert log.rstrip("\n") == "Fix it"
    # Claude Code itself is told not to ask its model for the line in the first place,
    # next to the turn's sandbox settings.
    argv = seen["argv"]
    settings = json.loads(argv[argv.index("--settings") + 1])
    assert settings["sandbox"]["enabled"] is True
    assert settings["attribution"] == {"commit": "", "pr": ""}
    assert settings["includeCoAuthoredBy"] is False
    assert argv.count("--settings") == 1
    # The push check comes with the commit check, in the form the sandbox keeps.
    env = seen["env"]
    keys = {env[f"GIT_CONFIG_KEY_{i}"] for i in range(int(env["GIT_CONFIG_COUNT"]))}
    assert f"hook.{commit_attribution.PUSH_HOOK_NAME}.command" in keys


MOUNT_POINTS = (
    ".bashrc",
    ".gitconfig",
    ".gitmodules",
    ".mcp.json",
    ".vscode",
    ".claude/settings.json",
    ".claude/agents",
)


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform == "win32", reason="Claude Code has no sandbox on Windows")
async def test_a_sandboxed_turn_removes_the_mount_points_it_left_in_the_project(
    monkeypatch, tmp_path
) -> None:
    """A turn stopped mid-command leaves bubblewrap's empty read-only mount points."""
    monkeypatch.setattr(claude_sandbox, "unavailable_reason", lambda: None)
    project = tmp_path / "project"
    (project / ".claude").mkdir(parents=True)
    # Already there before the turn, so not this turn's to remove.
    (project / ".profile").touch(mode=0o444)
    (project / ".profile").chmod(0o444)
    # The agent's own work, including an empty file it made read-only.
    leave = {"notes.md": "kept", ".zshrc": "", ".ripgreprc": "--hidden"}
    during = (
        "from pathlib import Path\n"
        "for name in " + repr(MOUNT_POINTS) + ":\n"
        "    Path(name).touch()\n"
        "    Path(name).chmod(0o444)\n"
        "for name, text in " + repr(leave) + ".items():\n"
        "    Path(name).write_text(text)\n"
        "Path('.zshrc').chmod(0o400)\n"
    )
    await _fake_claude_turn(
        monkeypatch,
        tmp_path,
        {"readOnly": False, "claudeSandbox": True, "runId": "run"},
        scratch=tmp_path / "data" / "rem-work" / "turn-scratch" / "run",
        during=during,
    )
    for name in MOUNT_POINTS:
        assert not (project / name).exists(), name
    for name in [*leave, ".profile", ".claude"]:
        assert (project / name).exists(), name
    assert (project / "notes.md").read_text() == "kept"


def test_mount_points_stay_while_another_sandboxed_turn_runs_in_the_folder(tmp_path) -> None:
    first = claude_sandbox.track_mount_stubs(tmp_path)
    second = claude_sandbox.track_mount_stubs(tmp_path)
    stub = tmp_path / ".bashrc"
    stub.touch()
    stub.chmod(0o444)
    # The other turn's commands may still be mounted over it.
    assert claude_sandbox.release_mount_stubs(first) == []
    assert stub.exists()
    assert claude_sandbox.release_mount_stubs(second) == [".bashrc"]
    assert not stub.exists()
    # Releasing again is harmless.
    assert claude_sandbox.release_mount_stubs(second) == []


def _read_only_stub(path: Path) -> Path:
    path.touch()
    path.chmod(0o444)
    return path


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform == "win32", reason="Claude Code has no sandbox on Windows")
async def test_a_sandboxed_worktree_turn_removes_the_mount_points_it_left_in_the_shared_git(
    monkeypatch, tmp_path
) -> None:
    """Protected git files that don't exist get mount points in the repository's .git."""
    monkeypatch.setattr(claude_sandbox, "unavailable_reason", lambda: None)
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run([*_GIT, "init", "-q", str(repo)], check=True)
    (repo / "a").write_text("a")
    subprocess.run([*_GIT, "-C", str(repo), "add", "a"], check=True)
    subprocess.run([*_GIT, "-C", str(repo), "commit", "-qm", "init"], check=True)
    project = tmp_path / "project"
    subprocess.run([*_GIT, "-C", str(repo), "worktree", "add", "-q", str(project)], check=True)
    git = (repo / ".git").resolve()
    admin = git / "worktrees" / "project"
    assert (admin / "gitdir").is_file()
    # Already there before the turn, so not this turn's to remove.
    earlier = _read_only_stub(git / "config.worktree")
    during = (
        "from pathlib import Path\n"
        f"git, admin = Path({str(git)!r}), Path({str(admin)!r})\n"
        "for stub in (git / 'config.lock', admin / 'config.worktree'):\n"
        "    stub.touch()\n"
        "    stub.chmod(0o444)\n"
        # Git's own lock is writable, so it stays.
        "(admin / 'config.lock').touch()\n"
        "(admin / 'config.lock').chmod(0o644)\n"
    )
    await _fake_claude_turn(
        monkeypatch,
        tmp_path,
        {"readOnly": False, "claudeSandbox": True, "runId": "run"},
        scratch=tmp_path / "data" / "rem-work" / "turn-scratch" / "run-git",
        during=during,
    )
    assert not (git / "config.lock").exists()
    assert not (admin / "config.worktree").exists()
    assert (admin / "config.lock").exists()
    assert earlier.exists()
    assert (admin / "gitdir").is_file() and (admin / "commondir").is_file()


def test_shared_git_mount_points_stay_while_a_turn_in_another_worktree_runs(
    tmp_path: Path,
) -> None:
    repo, first_checkout = _repo_with_worktree(tmp_path)
    second_checkout = tmp_path / "wt2"
    subprocess.run(
        [*_GIT, "-C", str(repo), "worktree", "add", "-q", str(second_checkout)], check=True
    )
    git = (repo / ".git").resolve()
    accesses = [claude_sandbox.worktree_git_access(c) for c in (first_checkout, second_checkout)]
    folders = [access.stub_folders if access else () for access in accesses]
    heads = git / "refs" / "heads"
    assert folders == [
        (git, git / "worktrees" / "wt", heads),
        (git, git / "worktrees" / "wt2", heads),
    ]
    first = claude_sandbox.track_mount_stubs(first_checkout, folders[0])
    second = claude_sandbox.track_mount_stubs(second_checkout, folders[1])
    stub = _read_only_stub(git / "config.lock")
    own = _read_only_stub(git / "worktrees" / "wt" / "config.worktree")
    # The second turn's commands may still be mounted over the shared one.
    assert claude_sandbox.release_mount_stubs(first) == [str(own)]
    assert stub.exists()
    assert claude_sandbox.release_mount_stubs(second) == [str(stub)]
    assert not stub.exists()
    assert claude_sandbox.worktree_git_access(repo) is None


def _aged(path: Path, seconds: float) -> Path:
    stamp = path.lstat().st_mtime - seconds
    os.utime(path, (stamp, stamp))
    return path


def test_the_startup_sweep_removes_old_mount_points_from_projects_git_folders(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    hour = claude_sandbox.STALE_STUB_SECONDS
    old_repo, old_checkout = _repo_with_worktree(tmp_path / "old")
    new_repo, _ = _repo_with_worktree(tmp_path / "new")
    full_repo, _ = _repo_with_worktree(tmp_path / "full")
    old = _aged(_read_only_stub(old_repo / ".git" / "config.lock"), hour + 60)
    admin = old_repo / ".git" / "worktrees" / "wt"
    old_admin = _aged(_read_only_stub(admin / "config.lock"), hour + 60)
    # A command in another Raticode may still be mounted over a newer one.
    newer = _aged(_read_only_stub(new_repo / ".git" / "config.lock"), hour - 60)
    # Content means someone wrote it; git's own files are never exactly 0444 and empty.
    full = full_repo / ".git" / "config.lock"
    full.write_text("[core]\n")
    _aged(full, hour + 60)
    full.chmod(0o444)
    gitdir = _aged(admin / "gitdir", hour + 60)
    other = _aged(_read_only_stub(old_repo / ".git" / "description.lock"), hour + 60)
    # A branch deleted while a turn kept it read-only; git reads the empty file as broken.
    gone = _aged(_read_only_stub(old_repo / ".git" / "refs" / "heads" / "gone"), hour + 60)

    caplog.set_level("INFO", logger=claude_sandbox.__name__)
    roots = [old_repo, old_checkout, new_repo, full_repo, tmp_path / "missing"]
    removed = claude_sandbox.sweep_git_mount_stubs(roots)

    assert removed == [old.resolve(), old_admin.resolve(), gone.resolve()]
    assert not old.exists() and not old_admin.exists() and not gone.exists()
    assert newer.exists() and full.read_text() == "[core]\n"
    assert gitdir.read_text().strip() and other.exists()
    assert sum("Removed a sandbox mount point" in r.getMessage() for r in caplog.records) == 3


def test_the_startup_sweep_removes_a_plain_checkouts_old_placeholders(tmp_path: Path) -> None:
    """A write-limited turn in a plain checkout covers missing hooks, info, gitdir and
    a worktree's config.worktree; a crash leaves them as empty read-only files."""
    hour = claude_sandbox.STALE_STUB_SECONDS
    repo, _ = _repo_with_worktree(tmp_path)
    dot_git = repo / ".git"
    shutil.rmtree(dot_git / "hooks")
    shutil.rmtree(dot_git / "info")
    admin = dot_git / "worktrees" / "wt"
    left = [dot_git / "hooks", dot_git / "info", dot_git / "gitdir", admin / "config.worktree"]
    for path in left:
        _aged(_read_only_stub(path), hour + 60)
    removed = claude_sandbox.sweep_git_mount_stubs([repo])
    assert sorted(removed) == sorted(path.resolve() for path in left)
    assert not any(path.exists() for path in left)


def test_the_backend_sweeps_the_open_projects_when_it_starts(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from gofer.ui import server

    repo, _ = _repo_with_worktree(tmp_path)
    stub = _aged(_read_only_stub(repo / ".git" / "config.lock"), 2 * 3600)
    config = {"projects": [{"root": str(repo)}, {"name": "no root"}]}
    rem_home = SimpleNamespace(_current_config=lambda: config)
    server._sweep_git_mount_stubs(SimpleNamespace(rem_home=rem_home))  # type: ignore[arg-type]
    assert not stub.exists()

    def unreadable() -> dict[str, Any]:
        raise OSError("database is locked")

    # Startup goes on when the projects can't be read.
    broken = SimpleNamespace(rem_home=SimpleNamespace(_current_config=unreadable))
    server._sweep_git_mount_stubs(broken)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_other_claude_turns_keep_running_without_the_sandbox(monkeypatch, tmp_path) -> None:
    # Run inside a Claude Code sandbox, the suite inherits this; the turn must not add it.
    monkeypatch.delenv("CLAUDE_CODE_TMPDIR", raising=False)
    monkeypatch.setattr(claude_sandbox, "unavailable_reason", lambda: "should not be checked")
    stub = tmp_path / "project" / ".bashrc"
    seen = await _fake_claude_turn(
        monkeypatch,
        tmp_path,
        {"readOnly": False, "runId": "run"},
        during="import pathlib\npathlib.Path('.bashrc').touch(mode=0o444)\n",
    )
    # Only a sandboxed turn's mount points are cleaned up.
    assert stub.exists()
    argv = seen["argv"]
    if "--settings" in argv:
        assert "sandbox" not in json.loads(argv[argv.index("--settings") + 1])
    assert "CLAUDE_CODE_TMPDIR" not in seen["env"]


@pytest.mark.asyncio
async def test_a_sandbox_that_cannot_start_blocks_the_turn_with_its_reason(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(claude_sandbox, "unavailable_reason", lambda: "bwrap is missing.")
    started: list[Any] = []

    async def no_compaction(**options):
        started.append(options)
        return options["messages"], False

    monkeypatch.setattr(chat, "_compact_chat_messages_if_needed", no_compaction)
    monkeypatch.setattr(chat, "resolve_provider_executable", lambda _: sys.executable)
    with pytest.raises(ChatProviderError) as raised:
        async for _event in stream_workflow_chat(
            provider="claude_code",
            model="cli-default",
            messages=[{"role": "user", "body": "work"}],
            workflow={"remManagedTask": {"claudeSandbox": True}},
            working_dir=tmp_path,
            data_dir=tmp_path / "data",
            permission_mode="dontAsk",
        ):
            pass
    assert str(raised.value) == f"{chat.CLAUDE_SANDBOX_BLOCKED} bwrap is missing."
    # Nothing ran, so no tokens were spent on a turn that couldn't start.
    assert started == []


def _overlong_commondir(tmp_path: Path) -> tuple[Path, Path]:
    """A project whose nested repository's ``commondir`` names the project's own ``.git``
    by a path over 4,096 bytes, which git follows. Returns the project and the file."""
    root, nested = _project_with_nested_repository(tmp_path)
    commondir = nested / ".git" / "commondir"
    commondir.write_text("./" * 2500 + "../../.git\n", encoding="utf-8")
    assert _git_reads(nested, "--git-common-dir") == (root / ".git").resolve()
    return root, commondir


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform == "win32", reason="Claude Code has no sandbox on Windows")
async def test_a_sandboxed_turn_is_refused_for_a_commondir_raticode_cant_read(
    monkeypatch, tmp_path
) -> None:
    """Rather than leave the hooks and config that commondir sends git to writable, the
    turn stops while its sandbox settings are made, before Claude Code starts."""
    root, commondir = _overlong_commondir(tmp_path)
    monkeypatch.setattr(claude_sandbox, "unavailable_reason", lambda: None)

    async def no_compaction(**options):
        return options["messages"], False

    monkeypatch.setattr(chat, "_compact_chat_messages_if_needed", no_compaction)
    monkeypatch.setattr(chat, "resolve_provider_executable", lambda _: sys.executable)
    with pytest.raises(ChatProviderError) as raised:
        async for _event in stream_workflow_chat(
            provider="claude_code",
            model="cli-default",
            messages=[{"role": "user", "body": "work"}],
            workflow={"remManagedTask": {"claudeSandbox": True, "readOnly": False}},
            working_dir=root,
            data_dir=tmp_path / "data",
            permission_mode="dontAsk",
        ):
            pass
    message = str(raised.value)
    assert message.startswith(chat.NESTED_GIT_BLOCKED)
    assert str(commondir.resolve()) in message


@pytest.mark.skipif(sys.platform == "win32", reason="Claude Code has no sandbox on Windows")
def test_a_sandboxed_agent_step_is_refused_for_a_commondir_raticode_cant_read(
    monkeypatch, tmp_path
) -> None:
    from gofer.core.provider_profiles import ResolvedProviderSettings
    from gofer.rattish.agent_sandbox import SandboxError, prepare_step

    root, commondir = _overlong_commondir(tmp_path)
    monkeypatch.setattr(claude_sandbox, "unavailable_reason", lambda platform=None: None)
    with pytest.raises(SandboxError) as refused:
        prepare_step(
            "claude_code",
            {},
            ResolvedProviderSettings(subscription="claude_code"),
            working_dir=root,
            extra_paths=[],
            data_dir=tmp_path / "data",
            run_id="run-1",
            triggered=False,
            platform="linux",
        )
    assert refused.value.code == "RATTISH_SANDBOX_NESTED_GIT"
    assert str(commondir.resolve()) in refused.value.message


def _repo_with_worktrees(tmp_path: Path, *names: str) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run([*_GIT, "init", "-q", str(repo)], check=True)
    (repo / "a").write_text("a")
    subprocess.run([*_GIT, "-C", str(repo), "add", "a"], check=True)
    subprocess.run([*_GIT, "-C", str(repo), "commit", "-qm", "init"], check=True)
    for name in names:
        subprocess.run(
            [*_GIT, "-C", str(repo), "worktree", "add", "-q", "-b", name, str(tmp_path / name)],
            check=True,
        )
    return (repo / ".git").resolve()


def test_git_control_deny_rules_cover_a_path_and_everything_in_it(tmp_path: Path) -> None:
    hooks = tmp_path / ".git" / "hooks"
    rules = claude_sandbox.git_control_deny_rules([hooks])
    assert rules == [f"Edit(/{hooks})", f"Edit(/{hooks}/**)"]


def _submodule_git_folder(git_dir: Path) -> None:
    (git_dir / "hooks").mkdir(parents=True)
    (git_dir / "objects").mkdir()
    (git_dir / "HEAD").write_text("ref: refs/heads/main\n")


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform == "win32", reason="Claude Code has no sandbox on Windows")
async def test_a_sandboxed_worktree_turn_cant_write_the_shared_hooks_or_config(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(claude_sandbox, "unavailable_reason", lambda: None)
    common = _repo_with_worktrees(tmp_path, "project")
    seen = await _fake_claude_turn(
        monkeypatch,
        tmp_path,
        {"readOnly": False, "claudeSandbox": True, "runId": "run"},
        scratch=tmp_path / "data" / "rem-work" / "turn-scratch" / "run-1",
    )
    settings = json.loads(seen["argv"][seen["argv"].index("--settings") + 1])
    files = settings["sandbox"]["filesystem"]
    assert str(common) not in files["allowWrite"]
    for path in (common / "hooks", common / "config", common / "worktrees/project/gitdir"):
        assert not _shell_can_write(settings, path)
    # The Edit and Write tools can't change them either.
    deny = settings["permissions"]["deny"]
    for path in (common / "hooks", common / "config", common / "worktrees/project/gitdir"):
        assert f"Edit(/{path})" in deny, path
    assert str(common / "worktrees/project/gitdir") in files["denyWrite"]


def _edit_denied_paths(settings: dict[str, Any]) -> list[Path]:
    """The paths of a turn's ``Edit(...)`` deny rules, without a trailing ``/**``.

    Claude Code (measured with 2.1.319) mounts each of them read-only for the shell too,
    after the allowWrite paths, so they deny shell writes like denyWrite paths do.
    """
    found = []
    for rule in settings["permissions"]["deny"]:
        if rule.startswith("Edit(//") and rule.endswith(")"):
            found.append(Path(rule[len("Edit(/") : -1].removesuffix("/**")))
    return found


def _shell_write_denies(settings: dict[str, Any]) -> list[Path]:
    files = settings["sandbox"]["filesystem"]
    return [*(Path(p) for p in files["denyWrite"]), *_edit_denied_paths(settings)]


def _shell_can_write(settings: dict[str, Any], path: Path) -> bool:
    """Whether Claude Code's sandbox lets a shell command write ``path``.

    A path is writable inside an allowWrite path unless a denyWrite path or an Edit deny
    rule holds it.
    """
    files = settings["sandbox"]["filesystem"]
    inside = [Path(p) for p in files["allowWrite"] if path.is_relative_to(p)]
    denied = [p for p in _shell_write_denies(settings) if path.is_relative_to(p)]
    return bool(inside) and not denied


def _task_repository(tmp_path: Path) -> Path:
    """A repository whose main checkout is on dev, with the turn's worktree at
    ``tmp_path/project`` on branch ``project``, every branch packed as after ``git gc``,
    and a submodule's git folder."""
    common = _repo_with_worktrees(tmp_path, "project")
    repo = common.parent
    subprocess.run([*_GIT, "-C", str(repo), "checkout", "-q", "-b", "dev"], check=True)
    subprocess.run([*_GIT, "-C", str(repo), "branch", "release/old"], check=True)
    subprocess.run([*_GIT, "-C", str(repo), "pack-refs", "--all"], check=True)
    assert not (common / "refs" / "heads" / "dev").exists()
    _submodule_git_folder(common / "modules" / "vendor")
    return common


def _fsck(common: Path) -> str:
    """What ``git fsck --strict`` finds wrong in the repository; empty when nothing."""
    checked = subprocess.run(
        ["git", "--git-dir", str(common), "fsck", "--strict", "--no-dangling"],
        capture_output=True,
        text=True,
        check=False,
    )
    return (checked.stdout + checked.stderr).strip() if checked.returncode else ""


def _ref(common: Path, name: str) -> str:
    return subprocess.run(
        ["git", "--git-dir", str(common), "rev-parse", f"refs/heads/{name}"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform == "win32", reason="Claude Code has no sandbox on Windows")
async def test_a_raticode_made_worktree_turn_may_write_only_its_own_branch_in_git(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(claude_sandbox, "unavailable_reason", lambda: None)
    common = _task_repository(tmp_path)
    dev = _ref(common, "dev")
    admin = common / "worktrees" / "project"
    managed = {"readOnly": False, "claudeSandbox": True, "runId": "run"}
    seen = await _fake_claude_turn(
        monkeypatch,
        tmp_path,
        {**managed, "worktreeBranch": "project"},
        scratch=tmp_path / "data" / "rem-work" / "turn-scratch" / "run-own",
    )
    settings = json.loads(seen["argv"][seen["argv"].index("--settings") + 1])
    files = settings["sandbox"]["filesystem"]
    heads = common / "refs" / "heads"
    for path in (
        admin / "index.lock",
        heads / "project",
        heads / "project.lock",
        common / "logs" / "refs" / "heads" / "project",
        admin / "HEAD",
        admin / "index",
    ):
        assert _shell_can_write(settings, path), path
    for path in (
        common / "objects" / "ab" / "cdef",
        heads / "dev",
        heads / "release" / "old",
        common / "logs" / "refs" / "heads" / "dev",
        common / "packed-refs",
        common / "modules" / "vendor" / "hooks",
        common / "config",
        common / "hooks",
        common / "info",
        common / "HEAD",
        common / "config.worktree",
        admin / "gitdir",
        admin / "commondir",
        admin / "config.worktree",
    ):
        assert not _shell_can_write(settings, path), path
    # Packed branches got loose ref files of the same value, so they can be read-only.
    assert (heads / "dev").read_text().strip() == dev
    assert str(heads / "dev") in files["denyWrite"]
    # Automatic gc would pack refs, which the turn can't write.
    env = seen["env"]
    configured = {
        env[f"GIT_CONFIG_KEY_{i}"]: env[f"GIT_CONFIG_VALUE_{i}"]
        for i in range(int(env["GIT_CONFIG_COUNT"]))
    }
    assert configured["gc.auto"] == "0"


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform == "win32", reason="Claude Code has no sandbox on Windows")
async def test_no_edit_rule_in_a_worktree_turn_covers_what_its_commits_write(
    monkeypatch, tmp_path
) -> None:
    """A rule on all of .git made Claude Code mount it read-only over the worktree's own
    folders, so `git commit` failed on index.lock with "Read-only file system"."""
    monkeypatch.setattr(claude_sandbox, "unavailable_reason", lambda: None)
    common = _task_repository(tmp_path)
    subprocess.run(
        [*_GIT, "-C", str(common.parent), "worktree", "add", "-q", "-b", "other"]
        + [str(tmp_path / "other")],
        check=True,
    )
    seen = await _fake_claude_turn(
        monkeypatch,
        tmp_path,
        {"readOnly": False, "claudeSandbox": True, "runId": "run", "worktreeBranch": "project"},
        scratch=tmp_path / "data" / "rem-work" / "turn-scratch" / "run-edit",
    )
    settings = json.loads(seen["argv"][seen["argv"].index("--settings") + 1])
    writable = [Path(p) for p in settings["sandbox"]["filesystem"]["allowWrite"]]
    edits = _edit_denied_paths(settings)
    held = [(e, w) for e in edits for w in writable if w.is_relative_to(e)]
    assert not held
    # The Edit and Write tools still can't change the rest of the shared .git folder.
    admin = common / "worktrees" / "project"
    for path in (
        common / "HEAD",
        common / "packed-refs",
        common / "config",
        common / "hooks" / "pre-commit",
        common / "info" / "attributes",
        common / "refs" / "heads" / "dev",
        common / "refs" / "tags",
        common / "logs" / "HEAD",
        common / "logs" / "refs" / "heads" / "dev",
        common / "modules" / "vendor" / "config",
        common / "worktrees" / "other" / "HEAD",
        admin / "gitdir",
        admin / "commondir",
        admin / "config.worktree",
    ):
        assert any(path.is_relative_to(e) for e in edits), path


def test_a_shared_git_folder_too_big_to_list_is_denied_to_the_edit_tool_whole(
    monkeypatch, tmp_path
) -> None:
    common = _task_repository(tmp_path)
    access = claude_sandbox.worktree_git_access(tmp_path / "project", branch="project")
    assert access is not None
    monkeypatch.setattr(claude_sandbox, "_GIT_EDIT_ENTRY_LIMIT", 3)
    assert claude_sandbox.git_edit_protected_paths(access) == [common]


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform == "win32", reason="Claude Code has no sandbox on Windows")
async def test_a_worker_landing_its_own_work_may_also_move_the_landing_branch(
    monkeypatch, tmp_path
) -> None:
    """Only in the skill fallback, where the worker lands the work, does dev join."""
    monkeypatch.setattr(claude_sandbox, "unavailable_reason", lambda: None)
    common = _task_repository(tmp_path)
    heads = common / "refs" / "heads"
    seen = await _fake_claude_turn(
        monkeypatch,
        tmp_path,
        {"readOnly": False, "claudeSandbox": True, "runId": "run", "landingBranch": "dev"},
        scratch=tmp_path / "data" / "rem-work" / "turn-scratch" / "run-skill",
    )
    settings = json.loads(seen["argv"][seen["argv"].index("--settings") + 1])
    assert _shell_can_write(settings, heads / "dev")
    assert _shell_can_write(settings, heads / "project")
    assert not _shell_can_write(settings, heads / "release" / "old")


def test_a_worktree_turn_gets_its_checked_out_branch_only_when_no_other_checkout_has_it(
    tmp_path: Path,
) -> None:
    common = _task_repository(tmp_path)
    project = tmp_path / "project"
    access = claude_sandbox.worktree_git_access(project)
    assert access is not None and access.branches == ("project",)
    # An earlier turn pointed its worktree's HEAD at the branch the main checkout has.
    (common / "worktrees" / "project" / "HEAD").write_text("ref: refs/heads/dev\n")
    access = claude_sandbox.worktree_git_access(project)
    assert access is not None and access.branches == ()
    assert not [p for p in access.writable if p.is_relative_to(common / "refs")]
    # Raticode's own record of the worktree's branch wins over the HEAD file.
    access = claude_sandbox.worktree_git_access(project, branch="project")
    assert access is not None and access.branches == ("project",)
    # A name that climbs out of refs/heads gets nothing.
    access = claude_sandbox.worktree_git_access(project, branch="../../hooks")
    assert access is not None and access.branches == ()
    # Outside a linked worktree the project holds its own .git.
    assert claude_sandbox.worktree_git_access(common.parent) is None


def test_a_linked_reflog_is_never_made_writable(tmp_path: Path) -> None:
    common = _task_repository(tmp_path)
    reflog = common / "logs" / "refs" / "heads" / "project"
    reflog.unlink()
    # Granted as a path, bubblewrap would follow the link and open the repository config.
    reflog.symlink_to(common / "config")
    access = claude_sandbox.worktree_git_access(tmp_path / "project", branch="project")
    assert access is not None
    assert reflog not in access.writable
    assert not [p for p in access.writable if (common / "config").is_relative_to(p)]


def test_a_linked_worktrees_folder_is_read_only_and_nothing_it_leads_to_is_writable(
    tmp_path: Path,
) -> None:
    """A .git/worktrees link to a folder outside the repository: bubblewrap would follow
    it, so binding an admin folder through it would make the outside folder writable."""
    common = _repo_with_worktrees(tmp_path, "project")
    worktrees = common / "worktrees"
    target = tmp_path / "outside-admins"
    worktrees.rename(target)
    worktrees.symlink_to(target)
    assert (worktrees / "project" / "gitdir").is_file()

    limits = claude_sandbox.checkout_git_limits(common, [common.parent])

    assert worktrees in limits.read_only
    assert limits.writable == (common,)
    assert not [p for p in limits.writable if p.is_relative_to(target)]
    assert not [p for p in limits.writable if p.is_relative_to(worktrees)]


def test_too_many_worktree_admin_folders_make_the_worktrees_folder_read_only(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    common = _repo_with_worktrees(tmp_path, "project")
    worktrees = common / "worktrees"
    for index in range(claude_sandbox._ADMIN_FOLDER_LIMIT):
        (worktrees / f"extra-{index:03d}").mkdir()
    assert len(list(worktrees.iterdir())) == 501

    with caplog.at_level("WARNING", logger=claude_sandbox.__name__):
        limits = claude_sandbox.checkout_git_limits(common, [common.parent])

    assert worktrees in limits.read_only
    assert limits.writable == (common,)
    assert not [p for p in limits.writable if p.is_relative_to(worktrees)]
    assert [r.getMessage() for r in caplog.records] == [
        f"{worktrees} holds more than 500 worktrees, so a turn in its checkout can't add one."
    ]


def test_a_branch_folder_with_too_many_refs_gives_a_worktree_turn_no_branch(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    common = _repo_with_worktrees(tmp_path, "project")
    heads = common / "refs" / "heads"
    commit = _ref(common, "project")
    # 2,001 loose refs beside the turn's own branch and the main checkout's.
    for index in range(claude_sandbox._REF_ENTRY_LIMIT + 1):
        (heads / f"extra-{index:04d}").write_text(f"{commit}\n")
    project = tmp_path / "project"

    with caplog.at_level("WARNING", logger=claude_sandbox.__name__):
        access = claude_sandbox.worktree_git_access(project, branch="project")

    assert access is not None and access.branches == ("project",)
    assert not [p for p in access.writable if p.is_relative_to(common / "refs")]
    assert not [p for p in access.protected if p.is_relative_to(heads)]
    # The worktree's own admin folder stays writable, so HEAD and the index still work.
    assert access.admin_dir in access.writable
    assert [r.getMessage() for r in caplog.records] == [
        f"{heads} holds more than 2000 refs, so a sandboxed turn in {project} can't update "
        "a branch."
    ]


@pytest.mark.skipif(
    sys.platform == "win32" or not hasattr(os, "geteuid") or os.geteuid() == 0,
    reason="needs POSIX file permissions that apply to this user",
)
def test_a_worktree_turns_git_folders_are_enough_to_commit(tmp_path: Path) -> None:
    """File permissions stand in for the sandbox: every folder in .git the turn may not
    write is read-only. A mount over a single ref can't be shown this way, so moving
    dev is left to the bubblewrap test below."""
    from gofer.utils import git_quarantine

    common = _task_repository(tmp_path)
    project = tmp_path / "project"
    access = claude_sandbox.worktree_git_access(project, branch="project")
    assert access is not None
    quarantine = git_quarantine.start(tmp_path / "scratch", [common])
    assert quarantine is not None
    base = _ref(common, "release/old")
    # dev moves on in the main checkout, so the turn has something to rebase onto.
    (common.parent / "a").write_text("newer\n")
    subprocess.run([*_GIT, "-C", str(common.parent), "commit", "-qam", "dev"], check=True)
    dev = _ref(common, "dev")
    folders = [Path(root) for root, _, _ in os.walk(common)]
    try:
        for folder in folders:
            if not any(folder.is_relative_to(path) for path in access.writable) or any(
                folder.is_relative_to(path) for path in access.protected
            ):
                folder.chmod(0o555)

        def run(*args: str, quarantined: bool = True) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                [*_GIT, "-c", "gc.auto=0", "-C", str(project), *args],
                capture_output=True,
                text=True,
                env={**os.environ, **(quarantine.environment() if quarantined else {})},
            )

        (project / "change.txt").write_text("work\n")
        # Without the turn's object folder, git can't write the shared one.
        assert run("add", "change.txt", quarantined=False).returncode != 0
        assert run("add", "change.txt").returncode == 0
        committed = run("commit", "-qm", "Task work")
        assert committed.returncode == 0, committed.stderr
        assert run("commit", "-q", "--amend", "-m", "Task work, again").returncode == 0
        rebased = run("rebase", "-q", "dev")
        assert rebased.returncode == 0, rebased.stderr
        assert run("reset", "-q", "--soft", "HEAD~1").returncode == 0
        assert run("commit", "-qm", "Task work").returncode == 0
        assert run("tag", "v1").returncode != 0
        assert run("branch", "-f", "release/old", "HEAD").returncode != 0
        assert run("config", "core.hooksPath", "/tmp").returncode != 0
        # refs/stash is shared by every checkout, so it stays read-only too.
        (project / "change.txt").write_text("more\n")
        assert run("stash").returncode != 0
    finally:
        for folder in folders:
            folder.chmod(0o755)
    assert quarantine.copy_back().refused == []
    assert _fsck(common) == ""
    assert _ref(common, "project") != dev
    assert _ref(common, "dev") == dev
    assert _ref(common, "project~1") == dev
    assert _ref(common, "release/old") == base
    log = subprocess.run(
        ["git", "--git-dir", str(common), "log", "-g", "--format=%gs", "refs/heads/project"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "Task work" in log


def _turn_git_environment(seen: dict[str, Any], common: Path) -> tuple[dict[str, str], Path | None]:
    """The environment the turn's shell gets for git, and its objects folder if it has one.

    Raticode removed the folder, with its git wrapper, when the fake turn ended, so it is
    made again here for the sandboxed commands. git_quarantine is imported only then,
    so the test still runs, and fails for its own reason, where no quarantine exists.
    """
    env = dict(os.environ)
    folder = seen["env"].get("GIT_OBJECT_DIRECTORY")
    if folder is None:
        return env, None
    from gofer.utils import git_quarantine

    quarantine = Path(folder)
    for part in ("pack", "info"):
        (quarantine / part).mkdir(parents=True, exist_ok=True)
    wrapper = Path(seen["env"][git_quarantine.WRAPPER_ENV])
    wrapper.mkdir(parents=True, exist_ok=True)
    script = git_quarantine.wrapper_script(
        git_quarantine.ObjectQuarantine(quarantine, (common,)), wrapper
    )
    (wrapper / "git").write_text(script)
    (wrapper / "git").chmod(0o700)
    for name in (*git_quarantine.ENV_NAMES, "PATH"):
        env[name] = seen["env"][name]
    return env, quarantine


def _copy_back(quarantine: Path | None, common: Path) -> None:
    from gofer.utils import git_quarantine

    assert quarantine is not None
    copied = git_quarantine.ObjectQuarantine(quarantine, (common,)).copy_back()
    assert copied.refused == []


@pytest.mark.asyncio
@pytest.mark.skipif(not bubblewrap_starts(), reason="needs bubblewrap that can start here")
async def test_a_sandboxed_worktree_turn_commits_on_its_branch_but_cannot_move_dev(
    monkeypatch, tmp_path
) -> None:
    """Runs git in bubblewrap the way Claude Code's Linux sandbox applies the settings:
    everything read-only, then the working folder and each allowWrite path writable, then
    each denyWrite path and Edit deny rule path that exists read-only again."""
    monkeypatch.setattr(claude_sandbox, "unavailable_reason", lambda: None)
    common = _task_repository(tmp_path)
    project = tmp_path / "project"
    dev = _ref(common, "dev")
    seen = await _fake_claude_turn(
        monkeypatch,
        tmp_path,
        {"readOnly": False, "claudeSandbox": True, "runId": "run", "worktreeBranch": "project"},
        scratch=tmp_path / "data" / "rem-work" / "turn-scratch" / "run-bwrap",
    )
    settings = json.loads(seen["argv"][seen["argv"].index("--settings") + 1])
    files = settings["sandbox"]["filesystem"]
    command = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc"]
    for path in [str(project.resolve()), *files["allowWrite"]]:
        if Path(path).exists():
            command += ["--bind", path, path]
    for denied in _shell_write_denies(settings):
        if denied.exists():
            command += ["--ro-bind", str(denied), str(denied)]
    # New objects go to the turn's own folder, as its environment says.
    env, quarantine = _turn_git_environment(seen, common)

    git = shlex.join(_GIT)
    # `git branch -f dev` is left out: git refuses it even unsandboxed while the main
    # checkout has dev, so it would show nothing about the sandbox.
    script = (
        f"{git} add change.txt && {git} commit -qm 'Task work' && echo COMMITTED; "
        f"{git} update-ref refs/heads/dev HEAD && echo MOVED-DEV; "
        f"{git} branch -f release/old HEAD && echo MOVED-RELEASE; "
        f"{git} config core.hooksPath /tmp && echo HOOKED"
    )
    (project / "change.txt").write_text("work\n")
    run_probe(
        script,
        [*command, "--chdir", str(project), "sh", "-c", script],
        forbidden=["MOVED-DEV", "MOVED-RELEASE", "HOOKED"],
        allowed=["COMMITTED"],
        restore=[common, project, *([quarantine] if quarantine else [])],
        cwd=project,
        env=env,
    )
    _copy_back(quarantine, common)
    head = _ref(common, "project")
    assert head != dev
    assert _ref(common, "dev") == dev
    assert _ref(common, "release/old") == dev


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform == "win32", reason="Claude Code has no sandbox on Windows")
async def test_a_turn_cancelled_during_its_copy_back_still_ends_its_temp_folder(
    monkeypatch, tmp_path
) -> None:
    """A stopped turn copies its git objects back in a worker thread and waits for it. A
    second stop while it waits must not skip the turn's other cleanup: a temp turn left
    running holds back every temp sweep until it times out."""
    import asyncio
    import threading

    from gofer.ui import temp_cleanup
    from gofer.utils import git_quarantine

    monkeypatch.setattr(claude_sandbox, "unavailable_reason", lambda: None)
    _task_repository(tmp_path)
    copying, release = threading.Event(), threading.Event()
    real_copy_back = git_quarantine.ObjectQuarantine.copy_back

    def blocking_copy_back(self: git_quarantine.ObjectQuarantine) -> object:
        copying.set()
        release.wait(10)
        return real_copy_back(self)

    monkeypatch.setattr(git_quarantine.ObjectQuarantine, "copy_back", blocking_copy_back)
    cli_started = tmp_path / "cli-started"
    before = set(temp_cleanup._turns)
    turn = asyncio.ensure_future(
        _fake_claude_turn(
            monkeypatch,
            tmp_path,
            {"readOnly": False, "claudeSandbox": True, "runId": "run", "worktreeBranch": "project"},
            scratch=tmp_path / "data" / "rem-work" / "turn-scratch" / "run-stop",
            during=f"import time\nopen({str(cli_started)!r}, 'w').close()\ntime.sleep(60)\n",
        )
    )
    try:
        for _ in range(400):
            if cli_started.exists() or turn.done():
                break
            await asyncio.sleep(0.05)
        assert cli_started.exists() and not turn.done()
        assert len(set(temp_cleanup._turns) - before) == 1
        turn.cancel()
        assert await asyncio.to_thread(copying.wait, 20), "the stopped turn never copied back"
        # Stopped again while it waits for its objects.
        turn.cancel()
        await asyncio.sleep(0.05)
        assert not turn.done()
    finally:
        release.set()
    await asyncio.wait([turn], timeout=20)
    assert turn.cancelled()
    assert set(temp_cleanup._turns) - before == set()


def _loose_object(common: Path, spec: str) -> Path:
    name = subprocess.run(
        ["git", "--git-dir", str(common), "rev-parse", spec],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    return common / "objects" / name[:2] / name[2:]


def _show(common: Path, spec: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "--git-dir", str(common), "show", spec], capture_output=True, text=True
    )


_TASK_TURN = {"readOnly": False, "claudeSandbox": True, "runId": "run", "worktreeBranch": "project"}


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform == "win32", reason="Claude Code has no sandbox on Windows")
async def test_a_worktree_turn_cant_overwrite_an_object_dev_already_uses(
    monkeypatch, tmp_path
) -> None:
    """The shared objects folder was writable, so a turn could replace the blob behind
    ``dev:a`` with other content under the same name and change what dev checks out."""
    monkeypatch.setattr(claude_sandbox, "unavailable_reason", lambda: None)
    common = _task_repository(tmp_path)
    blob = _loose_object(common, "dev:a")
    assert blob.is_file()
    seen = await _fake_claude_turn(
        monkeypatch,
        tmp_path,
        _TASK_TURN,
        scratch=tmp_path / "data" / "rem-work" / "turn-scratch" / "run-objects",
    )
    settings = json.loads(seen["argv"][seen["argv"].index("--settings") + 1])
    # Neither in place nor by renaming a new file over it.
    for path in (blob, blob.parent / "tmp_obj_new", common / "objects" / "pack" / "pack-x.idx"):
        assert not _shell_can_write(settings, path), path
        assert any(path.is_relative_to(denied) for denied in _edit_denied_paths(settings)), path
    # The turn's new objects go to its own folder, and git reads the shared ones too.
    quarantine = Path(seen["env"]["GIT_OBJECT_DIRECTORY"])
    assert quarantine.is_relative_to(tmp_path / "data" / "rem-work" / "turn-scratch")
    assert _shell_can_write(settings, quarantine / "ab" / "cdef")
    assert seen["env"]["GIT_ALTERNATE_OBJECT_DIRECTORIES"] == str(common / "objects")
    assert _show(common, "dev:a").stdout == "a"


@pytest.mark.asyncio
@pytest.mark.skipif(
    sys.platform == "win32" or not hasattr(os, "geteuid") or os.geteuid() == 0,
    reason="needs POSIX file permissions that apply to this user",
)
async def test_a_worktree_turns_commit_joins_its_branch_when_the_turn_ends(
    monkeypatch, tmp_path
) -> None:
    """The turn commits with the shared objects folder read-only, as in the sandbox, and
    Raticode copies its objects in before the turn's result comes back."""
    from gofer.utils import git_quarantine

    monkeypatch.setattr(claude_sandbox, "unavailable_reason", lambda: None)
    common = _task_repository(tmp_path)
    project = tmp_path / "project"
    git = [*_GIT, "-c", "gc.auto=0", "-C", str(project)]
    during = (
        "import pathlib, subprocess\n"
        f"objects = pathlib.Path({str(common / 'objects')!r})\n"
        "folders = [pathlib.Path(root) for root, _, _ in os.walk(objects)]\n"
        "for folder in folders: folder.chmod(0o555)\n"
        "try:\n"
        f"    pathlib.Path({str(project / 'change.txt')!r}).write_text('work\\n')\n"
        f"    subprocess.run({git!r} + ['add', 'change.txt'], check=True)\n"
        f"    subprocess.run({git!r} + ['commit', '-qm', 'Task work'], check=True)\n"
        "finally:\n"
        "    for folder in folders: folder.chmod(0o755)\n"
    )
    data = tmp_path / "data"
    seen = await _fake_claude_turn(
        monkeypatch,
        tmp_path,
        _TASK_TURN,
        scratch=data / "rem-work" / "turn-scratch" / "run-commit",
        during=during,
    )
    log = subprocess.run(
        ["git", "--git-dir", str(common), "log", "--format=%s", "refs/heads/project"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert log.splitlines()[0] == "Task work"
    assert _show(common, "project:change.txt").stdout == "work\n"
    assert _fsck(common) == ""
    # The folder and its record are gone once the objects are in.
    assert not Path(seen["env"]["GIT_OBJECT_DIRECTORY"]).exists()
    assert list((data / git_quarantine.RECORDS_FOLDER).glob("*.json")) == []


def _started_quarantines(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Every git objects folder the turn starts, as ``chat._start_quarantine`` returns it."""
    started: list[Any] = []
    start = chat._start_quarantine

    def spy(*args: Any, **kwargs: Any) -> Any:
        started.append(start(*args, **kwargs))
        return started[-1]

    monkeypatch.setattr(chat, "_start_quarantine", spy)
    return started


def _assert_no_quarantine_left(started: list[Any], data: Path, scratch: Path) -> None:
    """The turn's one objects folder, its record and its git wrapper were made, then removed."""
    from gofer.utils import git_quarantine

    assert len(started) == 1 and started[0] is not None
    quarantine = started[0]
    assert quarantine.record is not None and quarantine.wrapper is not None
    assert not quarantine.folder.exists()
    assert not quarantine.record.exists()
    assert not quarantine.wrapper.exists()
    assert list(scratch.glob("git-objects-*")) == []
    records = data.resolve() / git_quarantine.RECORDS_FOLDER
    assert list(records.rglob("git-objects-*")) == []
    assert list(records.glob("*.json")) == []


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform == "win32", reason="Claude Code has no sandbox on Windows")
async def test_a_worktree_turn_whose_private_brain_the_sandbox_cant_hide_leaves_no_objects(
    monkeypatch, tmp_path
) -> None:
    """A private brain that holds the turn's scratch folder can't be hidden, since the
    turn must write there. The worktree turn's objects folder is already made by then;
    the refusal removes it and its record, and Claude Code never starts."""
    monkeypatch.setattr(claude_sandbox, "unavailable_reason", lambda: None)
    _task_repository(tmp_path)
    data = tmp_path / "data"
    scratch = data / "rem-work" / "turn-scratch" / "run-hidden"
    brain = scratch.parent
    monkeypatch.setattr(chat, "_private_brains_in_turn", lambda **_options: [brain])
    started = _started_quarantines(monkeypatch)
    with pytest.raises(ChatProviderError) as raised:
        await _fake_claude_turn(monkeypatch, tmp_path, _TASK_TURN, scratch=scratch)
    assert str(raised.value) == (
        f"The sandbox can't hide {brain.resolve()}: the turn must read or write in it"
    )
    assert isinstance(raised.value.__cause__, claude_sandbox.SandboxCantHide)
    assert not (tmp_path / "report.json").exists()
    _assert_no_quarantine_left(started, data, scratch)


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform == "win32", reason="Claude Code has no sandbox on Windows")
@pytest.mark.parametrize(
    "step",
    [
        # Building Claude Code's settings, its turn's git variables, and its private
        # MCP config just before Claude Code starts.
        "_claude_sandbox_settings",
        "_git_turn_environment",
        "_private_mcp_config",
    ],
)
async def test_a_worktree_turn_that_fails_before_claude_code_starts_leaves_no_objects(
    monkeypatch, tmp_path, step
) -> None:
    """Any failure between the objects folder's start and the hand-off to the provider
    removes the folder and its record, and the failure itself reaches the caller."""
    monkeypatch.setattr(claude_sandbox, "unavailable_reason", lambda: None)
    _task_repository(tmp_path)
    data = tmp_path / "data"
    scratch = data / "rem-work" / "turn-scratch" / "run-fails"
    started = _started_quarantines(monkeypatch)

    def fail(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError(f"{step} failed")

    monkeypatch.setattr(chat, step, fail, raising=False)
    with pytest.raises(RuntimeError, match=f"^{step} failed$"):
        await _fake_claude_turn(monkeypatch, tmp_path, _TASK_TURN, scratch=scratch)
    assert not (tmp_path / "report.json").exists()
    _assert_no_quarantine_left(started, data, scratch)


@pytest.mark.asyncio
@pytest.mark.skipif(not bubblewrap_starts(), reason="needs bubblewrap that can start here")
async def test_a_sandboxed_worktree_turn_cant_overwrite_an_existing_object(
    monkeypatch, tmp_path
) -> None:
    """In bubblewrap, set up as Claude Code's Linux sandbox applies the turn's settings,
    a turn can't rewrite or replace a loose object dev uses, nor write the shared folder
    with git run by its full path after clearing the quarantine variables. Its own commit
    still works and joins the branch once its objects are copied back, and its git still
    reads and clones another repository. It can't change its git wrapper either."""
    monkeypatch.setattr(claude_sandbox, "unavailable_reason", lambda: None)
    common = _task_repository(tmp_path)
    project = tmp_path / "project"
    blob = _loose_object(common, "dev:a")
    other = tmp_path / "other-repo"
    subprocess.run([*_GIT, "init", "-q", str(other)], check=True)
    (other / "o").write_text("o\n")
    subprocess.run([*_GIT, "-C", str(other), "add", "o"], check=True)
    subprocess.run([*_GIT, "-C", str(other), "commit", "-qm", "other"], check=True)
    seen = await _fake_claude_turn(
        monkeypatch,
        tmp_path,
        _TASK_TURN,
        scratch=tmp_path / "data" / "rem-work" / "turn-scratch" / "run-overwrite",
    )
    settings = json.loads(seen["argv"][seen["argv"].index("--settings") + 1])
    env, quarantine = _turn_git_environment(seen, common)
    files = settings["sandbox"]["filesystem"]
    command = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc"]
    for path in [str(project.resolve()), *files["allowWrite"]]:
        if Path(path).exists():
            command += ["--bind", path, path]
    for denied in _shell_write_denies(settings):
        if denied.exists():
            command += ["--ro-bind", str(denied), str(denied)]
    git = shlex.join([*_GIT, "-c", "gc.auto=0"])
    # Git by its full path skips the wrapper, which would set the variables again.
    real_git = shlex.join([shutil.which("git") or "git", *_GIT[1:], "-c", "gc.auto=0"])
    target, spare = shlex.quote(str(blob)), shlex.quote(str(blob.parent / "tmp_obj_spare"))
    clear = "env -u GIT_OBJECT_DIRECTORY -u GIT_ALTERNATE_OBJECT_DIRECTORIES"
    other_repo, clone = shlex.quote(str(other)), shlex.quote(str(project / "cloned"))
    script = (
        f"chmod u+w {target} && printf junk > {target} && echo OVERWROTE; "
        f"printf junk > {spare} && mv -f {spare} {target} && echo REPLACED; "
        f"{git} add change.txt && {git} commit -qm 'Task work' && echo COMMITTED; "
        f"printf more > other.txt && {clear} {real_git} hash-object -w other.txt && echo SHARED; "
        f"{git} -C {other_repo} log --format=%s | grep -qx other && echo READ-OTHER; "
        f"{git} clone -q {other_repo} {clone} && {git} -C {clone} fsck --no-progress && echo CLONED"
    )
    # Last, since the bare run really changes it: the git wrapper, which processes outside
    # the sandbox run too, can't be rewritten, replaced or removed.
    wrapper = Path(seen["env"].get("RATICODE_GIT_WRAPPER", tmp_path / "no-wrapper"))
    if not wrapper.exists():
        # Where no wrapper exists, a stand-in, so the probe still reaches the object checks.
        wrapper.mkdir()
        (wrapper / "git").write_text("")
    wrapper_git, spare_git = shlex.quote(str(wrapper / "git")), shlex.quote(str(project / "g"))
    script += (
        f"; printf 'exit 0' > {wrapper_git} && echo WRAPPER-CHANGED; "
        f"printf 'exit 0' > {spare_git} && mv -f {spare_git} {wrapper_git}"
        " && echo WRAPPER-SWAPPED; "
        f"rm -rf {shlex.quote(str(wrapper))} && echo WRAPPER-DELETED"
    )
    (project / "change.txt").write_text("work\n")
    restore = [common, project, *([quarantine] if quarantine else []), wrapper]
    run_probe(
        script,
        [*command, "--chdir", str(project), "sh", "-c", script],
        forbidden=[
            "OVERWROTE",
            "REPLACED",
            "SHARED",
            "WRAPPER-CHANGED",
            "WRAPPER-SWAPPED",
            "WRAPPER-DELETED",
        ],  # fmt: skip
        allowed=["COMMITTED", "READ-OTHER", "CLONED"],
        restore=restore,
        cwd=project,
        env=env,
    )
    assert _show(common, "dev:a").stdout == "a"
    _copy_back(quarantine, common)
    assert _show(common, "project:change.txt").stdout == "work\n"
    assert _fsck(common) == ""


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform == "win32", reason="Claude Code has no sandbox on Windows")
async def test_a_worktree_turn_and_step_cannot_change_the_worktrees_git_file(
    monkeypatch, tmp_path
) -> None:
    """The worktree's .git file names its admin folder. A turn that rewrote it could point
    the checkout at another repository's folder, which Raticode's git commands then read."""
    from gofer.rattish import agent_sandbox

    monkeypatch.setattr(claude_sandbox, "unavailable_reason", lambda: None)
    _task_repository(tmp_path)
    project = (tmp_path / "project").resolve()
    pointer = project / ".git"
    assert pointer.is_file()
    seen = await _fake_claude_turn(
        monkeypatch,
        tmp_path,
        _TASK_TURN,
        scratch=tmp_path / "data" / "rem-work" / "turn-scratch" / "run-pointer",
    )
    turn = json.loads(seen["argv"][seen["argv"].index("--settings") + 1])
    # A workflow agent step in the same worktree.
    step = agent_sandbox.claude_step_settings(
        working_dir=project,
        data_dir=tmp_path / "data",
        scratch=tmp_path / "step-scratch",
        extra_paths=[],
        network=[],
    )
    for settings in (turn, step):
        assert str(pointer) in settings["sandbox"]["filesystem"]["denyWrite"]
        # The Edit and Write tools too, and Claude Code mounts the rule read-only.
        assert pointer in _edit_denied_paths(settings)
        assert not _shell_can_write(settings, pointer)
        # The rest of the worktree, the working folder, stays writable.
        for path in (project / "change.txt", project / ".gitignore", project / ".github"):
            assert not any(path.is_relative_to(p) for p in _shell_write_denies(settings)), path


@pytest.mark.asyncio
@pytest.mark.skipif(not bubblewrap_starts(), reason="needs bubblewrap that can start here")
async def test_a_sandboxed_worktree_turn_cannot_rewrite_replace_or_remove_its_git_file(
    monkeypatch, tmp_path
) -> None:
    """In bubblewrap, set up as Claude Code's Linux sandbox applies a self-work turn's
    settings, writing, renaming over, renaming away or deleting the worktree's .git file
    fails, and the turn's commit still works."""
    monkeypatch.setattr(claude_sandbox, "unavailable_reason", lambda: None)
    common = _task_repository(tmp_path)
    project = tmp_path / "project"
    pointer = project / ".git"
    before = pointer.read_text()
    seen = await _fake_claude_turn(
        monkeypatch,
        tmp_path,
        _TASK_TURN,
        scratch=tmp_path / "data" / "rem-work" / "turn-scratch" / "run-pointer-bwrap",
    )
    settings = json.loads(seen["argv"][seen["argv"].index("--settings") + 1])
    env, quarantine = _turn_git_environment(seen, common)
    files = settings["sandbox"]["filesystem"]
    command = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc"]
    for path in [str(project.resolve()), *files["allowWrite"]]:
        if Path(path).exists():
            command += ["--bind", path, path]
    for denied in _shell_write_denies(settings):
        if denied.exists():
            command += ["--ro-bind", str(denied), str(denied)]
    git = shlex.join([*_GIT, "-c", "gc.auto=0"])
    elsewhere = shlex.quote(f"gitdir: {tmp_path / 'elsewhere'}")
    script = (
        f"{git} add change.txt && {git} commit -qm 'Task work' && echo COMMITTED; "
        f"printf '%s\\n' {elsewhere} > .git && echo REWROTE; "
        f"printf '%s\\n' {elsewhere} > spare && mv -f spare .git && echo REPLACED; "
        "mv .git moved && echo RENAMED && mv moved .git; "
        "rm .git && echo DELETED"
    )
    (project / "change.txt").write_text("work\n")
    result = run_probe(
        script,
        [*command, "--chdir", str(project), "sh", "-c", script],
        forbidden=["REWROTE", "REPLACED", "RENAMED", "DELETED"],
        allowed=["COMMITTED"],
        restore=[common, project, *([quarantine] if quarantine else [])],
        cwd=project,
        env=env,
    )
    assert "Read-only file system" in result.stderr, result.stderr
    assert pointer.read_text() == before
    _copy_back(quarantine, common)
    assert _show(common, "project:change.txt").stdout == "work\n"
    assert _fsck(common) == ""


# A reviewer (verify) turn for run "run-r": the run's worker saved its evidence in
# scratch_cleanup.evidence_folder(data, "run-r"); run "run-o" is another run's.
_REVIEW_TURN = {
    "readOnly": True,
    "claudeSandbox": True,
    "limitDataFolder": True,
    "runId": "run-r",
    "reviewsRunEvidence": True,
}


def _run_evidence(data: Path, run_id: str) -> Path:
    from gofer.ui.scratch_cleanup import evidence_folder

    folder = evidence_folder(data, run_id)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "spec.md").write_text(f"evidence of {run_id}\n")
    return folder.resolve()


async def _review_settings(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, managed: dict[str, Any]
) -> dict[str, Any]:
    monkeypatch.setattr(claude_sandbox, "unavailable_reason", lambda: None)
    seen = await _fake_claude_turn(
        monkeypatch,
        tmp_path,
        managed,
        scratch=tmp_path / "data" / "rem-work" / "turn-scratch" / "run-r-verify",
    )
    argv = seen["argv"]
    settings: dict[str, Any] = json.loads(argv[argv.index("--settings") + 1])
    return settings


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform == "win32", reason="Claude Code has no sandbox on Windows")
async def test_a_reviewer_turn_reads_its_own_runs_evidence_and_no_other_runs(
    monkeypatch, tmp_path
) -> None:
    """Reviewers saw "spec in evidence" and couldn't open it: the evidence folder sat in
    the hidden data folder. Now the reviewer's shell reads it, and only it."""
    data = tmp_path / "data"
    own = _run_evidence(data, "run-r")
    other = _run_evidence(data, "run-o")
    files = (await _review_settings(monkeypatch, tmp_path, _REVIEW_TURN))["sandbox"]["filesystem"]
    assert str(own) in files["allowRead"]
    assert not any(own.is_relative_to(path) for path in map(Path, files["allowWrite"]))
    # The rest of the data folder, and another run's scratch, stay hidden.
    assert str(data.resolve()) in files["denyRead"]
    turn_scratch = own.parent.parent
    reads = [Path(path) for path in files["allowRead"]]
    assert {path for path in reads if path.is_relative_to(turn_scratch)} == {
        turn_scratch / "run-r-verify",
        own,
    }
    assert not any(other.is_relative_to(path) for path in reads)


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform == "win32", reason="Claude Code has no sandbox on Windows")
@pytest.mark.parametrize("case", ["not-a-review", "linked-folder", "odd-run-id"])
async def test_only_a_reviewer_gets_a_real_evidence_folder_of_its_own_run(
    monkeypatch, tmp_path, case: str
) -> None:
    data = tmp_path / "data"
    own = _run_evidence(data, "run-r")
    managed = dict(_REVIEW_TURN)
    if case == "not-a-review":
        managed.pop("reviewsRunEvidence")
    elif case == "linked-folder":
        # A worker that swapped its evidence folder for a link to a folder the reviewer
        # must not see opens nothing.
        hidden = data / "claude-accounts"
        hidden.mkdir(parents=True, exist_ok=True)
        shutil.rmtree(own)
        own.symlink_to(hidden, target_is_directory=True)
    else:
        managed["runId"] = "run-r-execute/../run-r"
    files = (await _review_settings(monkeypatch, tmp_path, managed))["sandbox"]["filesystem"]
    turn_scratch = (data / "rem-work" / "turn-scratch").resolve()
    reads = [Path(path) for path in files["allowRead"]]
    assert [path for path in reads if path.is_relative_to(turn_scratch / "run-r-execute")] == []
    assert str((data / "claude-accounts").resolve()) not in files["allowRead"]


def _claude_linux_sandbox(settings: dict[str, Any], workdir: Path) -> list[str]:
    """bubblewrap with the settings applied as Claude Code's Linux sandbox does: the disk
    read-only, each denyRead folder emptied, each allowRead path inside one shown
    read-only again, then the allowWrite paths writable."""
    files = settings["sandbox"]["filesystem"]
    command = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc"]
    for path in files["denyRead"]:
        if os.path.isabs(path) and Path(path).is_dir():
            command += ["--tmpfs", path]
    for path in files["allowRead"]:
        if Path(path).exists():
            command += ["--ro-bind", path, path]
    for path in files["allowWrite"]:
        if Path(path).exists():
            command += ["--bind", path, path]
    return [*command, "--chdir", str(workdir)]


@pytest.mark.asyncio
@pytest.mark.skipif(not bubblewrap_starts(), reason="needs bubblewrap that can start here")
async def test_a_sandboxed_reviewer_shell_lists_its_runs_evidence_but_not_another_runs(
    monkeypatch, tmp_path
) -> None:
    data = tmp_path / "data"
    own = _run_evidence(data, "run-r")
    other = _run_evidence(data, "run-o")
    settings = await _review_settings(monkeypatch, tmp_path, _REVIEW_TURN)
    project = tmp_path / "project"
    script = (
        f"ls {shlex.quote(str(own / 'spec.md'))} && echo LISTED-OWN; "
        f"cat {shlex.quote(str(own / 'spec.md'))} | grep -q run-r && echo READ-OWN; "
        f"ls {shlex.quote(str(other / 'spec.md'))} && echo LISTED-OTHER; "
        f"cat {shlex.quote(str(other / 'spec.md'))} && echo READ-OTHER; "
        f"touch {shlex.quote(str(own / 'planted'))} && echo WROTE-OWN"
    )
    run_probe(
        script,
        [*_claude_linux_sandbox(settings, project), "sh", "-c", script],
        forbidden=["LISTED-OTHER", "READ-OTHER", "WROTE-OWN"],
        allowed=["LISTED-OWN", "READ-OWN"],
        restore=[own],
        cwd=project,
    )
