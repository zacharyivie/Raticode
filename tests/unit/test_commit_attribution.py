"""Settings > Rem > Remove Co-authored-by lines, end to end with real git."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import gofer
from gofer.core import commit_attribution
from gofer.core.provider_preferences import save_commit_message_preference
from gofer.rattish import run_worktrees
from gofer.ui import ticket_patch
from gofer.utils.paths import get_data_dir
from gofer.utils.process import (
    GIT_PUSH_BLOCKED_HELPER,
    build_subprocess_env,
    git_push_blocked_environment,
    with_git_config,
)
from tests.helpers.git import git

MESSAGE = (
    "Fix the thing\n\nBody text mentions co-authored-by: inline.\n\nCo-Authored-By: Bot <b@x>\n"
)
CLEANED = "Fix the thing\n\nBody text mentions co-authored-by: inline.\n"
SOURCE = Path(gofer.__file__).resolve().parents[1]


def _turn_on(on: bool = True) -> None:
    save_commit_message_preference({"stripCoAuthors": on})


def _install_cli() -> Path:
    """The trusted CLI copy the app makes, as a shim that runs this checkout's code."""
    folder = get_data_dir().resolve().parent / ".gofer-trusted-bin"
    folder.mkdir(parents=True, exist_ok=True)
    cli = folder / "Raticode"
    cli.write_text(
        f"#!/bin/sh\nPYTHONPATH='{SOURCE}' exec '{sys.executable}' -m gofer.cli.main \"$@\"\n"
    )
    cli.chmod(0o700)
    return cli


def _repo(path: Path) -> Path:
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "user.name", "Test")
    git(path, "config", "user.email", "test@example.com")
    git(path, "config", "commit.gpgsign", "false")
    git(path, "commit", "-q", "--allow-empty", "-m", "base")
    return path


def _last_message(repo: Path) -> str:
    return git(repo, "log", "-1", "--format=%B").rstrip("\n")


def test_hook_environment_follows_the_setting(tmp_path: Path) -> None:
    cli = tmp_path / "bin" / "Raticode it's"
    assert commit_attribution.hook_environment({}, cli) == {}
    _turn_on()
    # No trusted CLI yet: nothing to run, so nothing is added.
    assert commit_attribution.hook_environment({}) == {}
    added = commit_attribution.hook_environment({}, cli)["GIT_CONFIG_PARAMETERS"]
    assert added.startswith(f"'hook.{commit_attribution.HOOK_NAME}.event'='commit-msg' ")
    # Git reads back exactly the command, with the path shell-quoted inside it.
    read = subprocess.run(
        ["git", "config", "--get", f"hook.{commit_attribution.HOOK_NAME}.command"],
        capture_output=True,
        text=True,
        check=True,
        cwd=tmp_path,
        env={**os.environ, "GIT_CONFIG_PARAMETERS": added},
    ).stdout
    assert read == f"'{cli.parent}/Raticode it'\"'\"'s' git-hook commit-msg\n"
    # Entries from `git -c` or an outer process stay first; the hook is never doubled.
    kept = commit_attribution.hook_environment({"GIT_CONFIG_PARAMETERS": "'a.b'='c'"}, cli)
    assert kept["GIT_CONFIG_PARAMETERS"] == f"'a.b'='c' {added}"
    assert commit_attribution.hook_environment(kept, cli) == {}
    _turn_on(False)
    assert commit_attribution.hook_environment({}, cli) == {}


def test_every_child_environment_gets_the_hook_only_while_on() -> None:
    _install_cli()
    assert "GIT_CONFIG_PARAMETERS" not in build_subprocess_env({}, inherit_parent=False)
    _turn_on()
    env = build_subprocess_env({}, inherit_parent=False)
    assert commit_attribution.HOOK_NAME in env["GIT_CONFIG_PARAMETERS"]
    # Building again from a built env (run_subprocess -> stream_subprocess) keeps one copy.
    again = build_subprocess_env(env, inherit_parent=False)
    assert again["GIT_CONFIG_PARAMETERS"] == env["GIT_CONFIG_PARAMETERS"]


def test_clean_commit_message_follows_the_setting() -> None:
    assert commit_attribution.clean_commit_message(MESSAGE) == MESSAGE
    _turn_on()
    assert commit_attribution.clean_commit_message(MESSAGE) == CLEANED


needs_config_hooks = pytest.mark.skipif(
    os.name == "nt" or not commit_attribution.config_hooks_supported(),
    reason="this git doesn't run hooks named in config",
)


@needs_config_hooks
def test_an_agents_own_git_commit_is_cleaned_before_it_is_made(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "repo")
    # The repository's own commit-msg hook still runs, after Raticode's.
    seen = tmp_path / "seen"
    hook = repo / ".git" / "hooks" / "commit-msg"
    hook.write_text(f"#!/bin/sh\ncat \"$1\" > '{seen}'\n")
    hook.chmod(0o700)
    _install_cli()
    _turn_on()
    env = build_subprocess_env()

    git(repo, "commit", "-q", "--allow-empty", "-m", MESSAGE, env=env)
    assert _last_message(repo) == CLEANED.rstrip("\n")
    assert "Co-Authored-By" not in seen.read_text()

    # Raticode's own git calls turn repository hooks off; its hook still runs.
    git(
        repo,
        "-c",
        "core.hooksPath=/dev/null",
        "commit",
        "-q",
        "--amend",
        "--allow-empty",
        "-m",
        MESSAGE,
        env=env,
    )
    assert _last_message(repo) == CLEANED.rstrip("\n")

    git(repo, "switch", "-q", "-c", "side", env=env)
    git(repo, "commit", "-q", "--allow-empty", "-m", "side", env=env)
    git(repo, "switch", "-q", "main", env=env)
    git(repo, "commit", "-q", "--allow-empty", "-m", "main", env=env)
    git(repo, "merge", "-q", "--no-ff", "-m", MESSAGE, "side", env=env)
    assert _last_message(repo) == CLEANED.rstrip("\n")

    # Only Co-authored-by lines go: no hook means git's own cleanup alone.
    with_trailer_only = "Subject\n\nCo-authored-by: a <a@x>\nSigned-off-by: Me <m@x>\n"
    git(repo, "commit", "-q", "--allow-empty", "-m", with_trailer_only, env=env)
    assert _last_message(repo) == "Subject\n\nSigned-off-by: Me <m@x>"

    # A message of nothing but co-authors leaves nothing to commit with.
    failed = subprocess.run(
        ["git", "-C", str(repo), "commit", "--allow-empty", "-m", "Co-authored-by: a <a@x>"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert failed.returncode != 0


@needs_config_hooks
def test_commits_are_untouched_while_the_setting_is_off(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "repo")
    _install_cli()
    git(repo, "commit", "-q", "--allow-empty", "-m", MESSAGE, env=build_subprocess_env())
    assert _last_message(repo) == MESSAGE.rstrip("\n")


@needs_config_hooks
def test_an_outer_environment_with_the_hook_keeps_cleaning(tmp_path: Path) -> None:
    """A turn started while on keeps its hook even if the setting changes mid-turn."""
    repo = _repo(tmp_path / "repo")
    _install_cli()
    _turn_on()
    env = build_subprocess_env()
    _turn_on(False)
    git(repo, "commit", "-q", "--allow-empty", "-m", MESSAGE, env=env)
    assert _last_message(repo) == CLEANED.rstrip("\n")


def test_backend_commits_that_skip_hooks_are_cleaned_too(tmp_path: Path) -> None:
    """Landing and worktree runs commit with --no-verify, so they clean the message first."""
    _turn_on()
    repo = _repo(tmp_path / "repo")
    (repo / "a.txt").write_text("a\n")
    assert ticket_patch.commit_leftovers(str(repo), MESSAGE, branch="main")
    assert _last_message(repo) == CLEANED.rstrip("\n")
    (repo / "b.txt").write_text("b\n")
    assert run_worktrees.commit_changes(repo, MESSAGE, branch="main")
    assert _last_message(repo) == CLEANED.rstrip("\n")
    _turn_on(False)
    (repo / "c.txt").write_text("c\n")
    assert run_worktrees.commit_changes(repo, MESSAGE, branch="main")
    assert _last_message(repo) == MESSAGE.rstrip("\n")


def test_hook_probe_reports_an_old_git(tmp_path: Path) -> None:
    old_git = tmp_path / "git"
    old_git.write_text('#!/bin/sh\n[ "$1" = init ] && exit 0\nexit 129\n')
    old_git.chmod(0o700)
    assert commit_attribution.config_hooks_supported(str(old_git)) is False
    assert commit_attribution.config_hooks_supported(str(tmp_path / "missing")) is False


def _claude_code_sandbox_shell(env: dict[str, str]) -> dict[str, str]:
    """The environment Claude Code's sandbox gives a Bash command (Claude Code 2.1.319).

    With its network proxy on it assigns GIT_CONFIG_PARAMETERS outright, dropping what
    Raticode put there, then appends a credential entry; GIT_CONFIG_COUNT entries are
    only ever appended to.
    """
    shell = dict(env)
    shell["GIT_CONFIG_PARAMETERS"] = (
        "'http.proxyAuthMethod=basic' 'credential.http://127.0.0.1:3128.helper='"
    )
    count = int(shell.get("GIT_CONFIG_COUNT", "0"))
    shell["GIT_CONFIG_KEY_" + str(count)] = "credential.interactive"
    shell["GIT_CONFIG_VALUE_" + str(count)] = "false"
    shell["GIT_CONFIG_COUNT"] = str(count + 1)
    return shell


def test_count_hook_environment_follows_the_setting_and_appends_once(tmp_path: Path) -> None:
    cli = tmp_path / "Raticode"
    assert commit_attribution.count_hook_environment({}, cli) == {}
    _turn_on()
    existing = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "gc.auto", "GIT_CONFIG_VALUE_0": "0"}
    added = commit_attribution.count_hook_environment(existing, cli)
    assert added == {
        "GIT_CONFIG_KEY_1": f"hook.{commit_attribution.HOOK_NAME}.event",
        "GIT_CONFIG_VALUE_1": "commit-msg",
        "GIT_CONFIG_KEY_2": f"hook.{commit_attribution.HOOK_NAME}.command",
        "GIT_CONFIG_VALUE_2": commit_attribution.hook_command(cli),
        "GIT_CONFIG_KEY_3": f"hook.{commit_attribution.PUSH_HOOK_NAME}.event",
        "GIT_CONFIG_VALUE_3": "pre-push",
        "GIT_CONFIG_KEY_4": f"hook.{commit_attribution.PUSH_HOOK_NAME}.command",
        "GIT_CONFIG_VALUE_4": commit_attribution.hook_command(cli, "pre-push"),
        "GIT_CONFIG_COUNT": "5",
    }
    assert commit_attribution.count_hook_environment({**existing, **added}, cli) == {}
    # A count git rejects is replaced, as with_git_config does: the hook goes at 0.
    assert commit_attribution.count_hook_environment({"GIT_CONFIG_COUNT": "x"}, cli) == {
        "GIT_CONFIG_KEY_0": f"hook.{commit_attribution.HOOK_NAME}.event",
        "GIT_CONFIG_VALUE_0": "commit-msg",
        "GIT_CONFIG_KEY_1": f"hook.{commit_attribution.HOOK_NAME}.command",
        "GIT_CONFIG_VALUE_1": commit_attribution.hook_command(cli),
        "GIT_CONFIG_KEY_2": f"hook.{commit_attribution.PUSH_HOOK_NAME}.event",
        "GIT_CONFIG_VALUE_2": "pre-push",
        "GIT_CONFIG_KEY_3": f"hook.{commit_attribution.PUSH_HOOK_NAME}.command",
        "GIT_CONFIG_VALUE_3": commit_attribution.hook_command(cli, "pre-push"),
        "GIT_CONFIG_COUNT": "4",
    }


PUSH_BLOCK = f"url.{GIT_PUSH_BLOCKED_HELPER}://.pushInsteadOf"


def _inherited(count: str) -> dict[str, str]:
    """An environment with ``count`` as its GIT_CONFIG_COUNT and two real pairs before it."""
    return {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", ""),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_KEY_0": "gc.auto",
        "GIT_CONFIG_VALUE_0": "0",
        "GIT_CONFIG_KEY_1": "core.quotePath",
        "GIT_CONFIG_VALUE_1": "false",
        "GIT_CONFIG_COUNT": count,
    }


def _changed(before: dict[str, str], after: dict[str, str]) -> dict[str, str]:
    return {key: value for key, value in after.items() if before.get(key) != value}


@pytest.mark.parametrize("count", ["2", "", "-1", "abc"])
def test_push_block_and_count_hook_add_the_pairs_with_git_config_makes(
    tmp_path: Path, count: str
) -> None:
    cli = tmp_path / "Raticode"
    _turn_on()
    env = _inherited(count)
    first = 2 if count == "2" else 0

    blocked = git_push_blocked_environment(env)
    assert blocked == _changed(env, with_git_config(env, {PUSH_BLOCK: ""}))
    assert blocked == {
        f"GIT_CONFIG_KEY_{first}": PUSH_BLOCK,
        f"GIT_CONFIG_VALUE_{first}": "",
        "GIT_CONFIG_COUNT": str(first + 1),
    }

    hooked = commit_attribution.count_hook_environment(env, cli)
    entries = {
        f"hook.{commit_attribution.HOOK_NAME}.event": "commit-msg",
        f"hook.{commit_attribution.HOOK_NAME}.command": commit_attribution.hook_command(cli),
        f"hook.{commit_attribution.PUSH_HOOK_NAME}.event": "pre-push",
        f"hook.{commit_attribution.PUSH_HOOK_NAME}.command": commit_attribution.hook_command(
            cli, "pre-push"
        ),
    }
    assert hooked == _changed(env, with_git_config(env, entries))
    assert hooked[f"GIT_CONFIG_KEY_{first + 1}"] == f"hook.{commit_attribution.HOOK_NAME}.command"
    assert hooked["GIT_CONFIG_COUNT"] == str(first + 4)
    # Already holding the hook: nothing more is added.
    assert commit_attribution.count_hook_environment({**env, **hooked}, cli) == {}


def _git_config_get(cwd: Path, env: dict[str, str], key: str) -> str:
    return subprocess.run(
        ["git", "config", "--get", key],
        capture_output=True,
        text=True,
        check=True,
        cwd=cwd,
        env=env,
    ).stdout


@pytest.mark.parametrize("count", ["2", "", "-1", "abc"])
def test_git_reads_the_push_block_and_the_count_hook(tmp_path: Path, count: str) -> None:
    cli = tmp_path / "bin" / "Raticode it's"
    _turn_on()
    env = _inherited(count)
    blocked = {**env, **git_push_blocked_environment(env)}
    assert _git_config_get(tmp_path, blocked, PUSH_BLOCK) == "\n"
    hooked = {**blocked, **commit_attribution.count_hook_environment(blocked, cli)}
    # Each one goes after the others, so git still reads all of them.
    assert _git_config_get(tmp_path, hooked, PUSH_BLOCK) == "\n"
    assert (
        _git_config_get(tmp_path, hooked, f"hook.{commit_attribution.HOOK_NAME}.command")
        == f"'{cli.parent}/Raticode it'\"'\"'s' git-hook commit-msg\n"
    )
    assert (
        _git_config_get(tmp_path, hooked, f"hook.{commit_attribution.PUSH_HOOK_NAME}.command")
        == f"'{cli.parent}/Raticode it'\"'\"'s' git-hook pre-push\n"
    )
    if count == "2":
        assert _git_config_get(tmp_path, hooked, "core.quotePath") == "false\n"


@needs_config_hooks
def test_a_claude_code_sandbox_shell_still_runs_the_hook(tmp_path: Path) -> None:
    """Claude Code's sandbox replaces GIT_CONFIG_PARAMETERS; the COUNT copy survives it."""
    repo = _repo(tmp_path / "repo")
    _install_cli()
    _turn_on()
    built = build_subprocess_env()
    # Without the COUNT copy the sandbox loses the hook: the line stays.
    git(repo, "commit", "-q", "--allow-empty", "-m", MESSAGE, env=_claude_code_sandbox_shell(built))
    assert _last_message(repo) == MESSAGE.rstrip("\n")
    claude = {**built, **commit_attribution.count_hook_environment(built)}
    shell = _claude_code_sandbox_shell(claude)
    git(repo, "commit", "-q", "--allow-empty", "-m", MESSAGE, env=shell)
    assert _last_message(repo) == CLEANED.rstrip("\n")
    # Outside the sandbox both copies are present, and the hook still runs once.
    marker = tmp_path / "runs"
    counting = tmp_path / "counting-cli"
    counting.write_text(f"#!/bin/sh\necho run >> '{marker}'\nexec '{_install_cli()}' \"$@\"\n")
    counting.chmod(0o700)
    both = {
        **built,
        **commit_attribution.hook_environment({}, counting),
        **commit_attribution.count_hook_environment(built, counting),
    }
    git(repo, "commit", "-q", "--allow-empty", "-m", MESSAGE, env=both)
    assert _last_message(repo) == CLEANED.rstrip("\n")
    assert marker.read_text() == "run\n"


async def _provider_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, subscription: object
) -> dict[str, str]:
    """The environment a workflow agent step's provider process starts with."""
    import json

    report = tmp_path / f"{type(subscription).__name__}.json"
    script = tmp_path / "fake_provider.py"
    script.write_text(
        "import json, os, sys\n"
        f"open({str(report)!r}, 'w').write(json.dumps(dict(os.environ)))\n"
        "print(json.dumps({'type': 'result', 'result': 'done'}))\n"
    )
    monkeypatch.setattr(subscription, "_build_command", lambda *a: [sys.executable, str(script)])
    await subscription.execute("prompt", tmp_path, [], [], {})  # type: ignore[attr-defined]
    env: dict[str, str] = json.loads(report.read_text())
    return env


@pytest.mark.asyncio
async def test_workflow_steps_give_only_claude_code_the_count_copy(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from gofer.subscriptions.claude_code import ClaudeCodeSubscription
    from gofer.subscriptions.codex import CodexSubscription

    _install_cli()
    _turn_on()
    hook_key = f"hook.{commit_attribution.HOOK_NAME}.command"
    claude = await _provider_env(monkeypatch, tmp_path, ClaudeCodeSubscription())
    assert commit_attribution.HOOK_NAME in claude["GIT_CONFIG_PARAMETERS"]
    count = int(claude["GIT_CONFIG_COUNT"])
    assert hook_key in {claude[f"GIT_CONFIG_KEY_{i}"] for i in range(count)}
    # Codex may drop *KEY* names from its shell, which would leave git a count with no
    # keys and break every git command, so it only gets GIT_CONFIG_PARAMETERS.
    codex = await _provider_env(monkeypatch, tmp_path, CodexSubscription())
    assert commit_attribution.HOOK_NAME in codex["GIT_CONFIG_PARAMETERS"]
    assert "GIT_CONFIG_COUNT" not in codex


def _commit_tree(repo: Path, message: str, env: dict[str, str] | None = None) -> str:
    """A commit made the way release and squash steps make one: git's hooks never run."""
    commit = git(repo, "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", message, env=env)
    git(repo, "update-ref", "HEAD", commit, env=env)
    return commit


@needs_config_hooks
def test_a_push_that_would_send_a_co_author_line_is_stopped(tmp_path: Path) -> None:
    """commit-tree, cherry-pick, rebase and --no-verify skip commit-msg; the push catches them."""
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    repo = _repo(tmp_path / "repo")
    git(repo, "remote", "add", "origin", str(remote))
    # Already on the remote before the setting was on: pushing on top of it is fine.
    old = _commit_tree(repo, MESSAGE)
    git(repo, "push", "-q", "origin", "main")
    _install_cli()
    _turn_on()
    env = build_subprocess_env()
    git(repo, "commit", "-q", "--allow-empty", "-m", "clean", env=env)
    git(repo, "push", "-q", "origin", "main", env=env)

    marked = _commit_tree(repo, MESSAGE, env)
    pushed = subprocess.run(
        ["git", "-C", str(repo), "push", "origin", f"{marked}:refs/heads/release"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert pushed.returncode != 0
    assert "Raticode stopped this push" in pushed.stderr
    assert f"{marked[:12]} Fix the thing" in pushed.stderr
    assert old[:12] not in pushed.stderr
    assert git(remote, "branch", "--list", "release") == ""
    # Reworded, the same work goes out.
    git(repo, "commit", "-q", "--amend", "--allow-empty", "-m", MESSAGE, env=env)
    git(repo, "push", "-q", "origin", "HEAD:refs/heads/release", env=env)
    assert "Co-Authored-By" not in git(remote, "log", "-1", "--format=%B", "release")
    # Deleting a branch sends no commits.
    git(repo, "push", "-q", "origin", ":release", env=env)


def test_pushed_commits_are_only_those_the_remote_lacks(tmp_path: Path) -> None:
    from gofer.utils.commit_trailers import pushed_co_author_commits

    repo = _repo(tmp_path / "repo")
    first = _commit_tree(repo, MESSAGE)
    second = _commit_tree(repo, "Clean\n")
    third = _commit_tree(repo, "Third\n\nco-authored-by : x <x@y>\n")
    zero = "0" * 40
    cwd = os.getcwd()
    os.chdir(repo)
    try:
        everything = pushed_co_author_commits(f"refs/heads/main {third} refs/heads/main {zero}\n")
        assert everything == [(third, "Third"), (first, "Fix the thing")]
        # The remote already has the first two; a commit it doesn't know is skipped.
        since = pushed_co_author_commits(
            f"refs/heads/main {third} refs/heads/main {second}\n"
            f"refs/heads/x {first} refs/heads/x {'1' * 40}\n"
        )
        assert since == [(third, "Third")]
        assert pushed_co_author_commits(f"(delete) {zero} refs/heads/main {third}\n") == []
    finally:
        os.chdir(cwd)


def test_claude_code_gets_its_own_attribution_turned_off_only_while_on() -> None:
    plain = ["claude", "-p", "--settings", '{"sandbox":{"enabled":true}}']
    assert commit_attribution.claude_settings() == {}
    assert commit_attribution.claude_command(plain) == plain
    _turn_on()
    assert commit_attribution.claude_settings() == {
        "attribution": {"commit": "", "pr": ""},
        "includeCoAuthoredBy": False,
    }
    # Joined to the command's own settings, so a second --settings never replaces them.
    merged = commit_attribution.claude_command(plain)
    assert merged[:3] == plain[:3] and len(merged) == len(plain)
    assert json.loads(merged[3]) == {
        "sandbox": {"enabled": True},
        "attribution": {"commit": "", "pr": ""},
        "includeCoAuthoredBy": False,
    }
    inline = commit_attribution.claude_command(
        ["claude", '--settings={"attribution":{"sessionUrl":false,"commit":"x"}}']
    )
    assert json.loads(inline[1].removeprefix("--settings="))["attribution"] == {
        "sessionUrl": False,
        "commit": "",
        "pr": "",
    }
    added = commit_attribution.claude_command(["claude", "-p"])
    assert added[:2] == ["claude", "-p"] and added[2] == "--settings"
    assert json.loads(added[3])["includeCoAuthoredBy"] is False
    # A settings file is the profile's own; the git hooks still clean its commits.
    from_file = ["claude", "--settings", "/x/settings.json"]
    assert commit_attribution.claude_command(from_file) == from_file


@pytest.mark.asyncio
async def test_a_claude_code_workflow_step_starts_with_attribution_off(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from gofer.subscriptions.claude_code import ClaudeCodeSubscription

    _turn_on()
    report = tmp_path / "argv.json"
    script = tmp_path / "fake_claude.py"
    script.write_text(
        "import json, sys\n"
        f"open({str(report)!r}, 'w').write(json.dumps(sys.argv[1:]))\n"
        "print(json.dumps({'type': 'result', 'result': 'done'}))\n"
    )
    subscription = ClaudeCodeSubscription()
    monkeypatch.setattr(subscription, "_build_command", lambda *a: [sys.executable, str(script)])
    await subscription.execute("prompt", tmp_path, [], [], {})
    argv = json.loads(report.read_text())
    settings = json.loads(argv[argv.index("--settings") + 1])
    assert settings["attribution"] == {"commit": "", "pr": ""}
    assert settings["includeCoAuthoredBy"] is False


def test_clean_branch_rewrites_only_messages_from_the_first_marked_commit(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path / "repo")
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "switch", "-q", "-c", "task")
    (repo / "a.txt").write_text("a\n")
    git(repo, "add", "a.txt")
    git(repo, "commit", "-q", "-m", "first, clean")
    kept = git(repo, "rev-parse", "HEAD")
    (repo / "b.txt").write_text("b\n")
    git(repo, "add", "b.txt")
    git(
        repo,
        "commit",
        "-q",
        "--no-verify",
        "-m",
        MESSAGE,
        env={**os.environ, "GIT_AUTHOR_DATE": "2026-01-02T03:04:05+0000"},
    )
    (repo / "c.txt").write_text("c\n")
    git(repo, "add", "c.txt")
    git(repo, "commit", "-q", "-m", "third, clean")
    tip = git(repo, "rev-parse", "HEAD")
    before = git(repo, "log", "--format=%T %an %ae %ad %cn %ce %cd %s", f"{base}..task")
    # Off: nothing changes.
    assert commit_attribution.clean_branch(repo, "task", base, tip) == tip
    _turn_on()

    cleaned = commit_attribution.clean_branch(repo, "task", base, tip)

    assert cleaned != tip
    assert git(repo, "rev-parse", "task") == cleaned
    assert git(repo, "log", "--format=%T %an %ae %ad %cn %ce %cd %s", f"{base}..task") == before
    assert git(repo, "rev-parse", "task~2") == kept
    assert git(repo, "log", "--format=%B", "-1", "task~1").rstrip("\n") == CLEANED.rstrip("\n")
    assert "Co-Authored-By: Bot" not in git(repo, "log", "--format=%B", f"{base}..task")
    assert git(repo, "status", "--porcelain") == ""
    # Nothing left to clean: the branch stays where it is.
    assert commit_attribution.clean_branch(repo, "task", base, cleaned) == cleaned
