"""Raticode's own git commands in checkouts agents can edit run no repository-named programs.

A worker can write ``.git/config`` and ``.gitattributes`` in its checkout. Clean, smudge
and process filters, textconv and external diff drivers, merge drivers and hooks named
there would otherwise run outside any sandbox when the backend stages, commits, checks
out, diffs or reads status (CWE-78). Scratch repositories only.
"""

from __future__ import annotations

import ast
import contextlib
import os
import re
import shlex
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from gofer.rattish import run_worktrees
from gofer.ui import generation_jobs, ticket_patch
from gofer.ui.rem_home_worktree import ensure_worktree, release_worktree
from gofer.utils.process import (
    NO_REPOSITORY_PROGRAMS,
    run_repository_git,
    untrusted_repository_git_env,
)

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def run(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True
    ).stdout


def plant(repo: Path, marker: Path) -> None:
    """Name a program in every repository-scoped setting git runs on file contents."""
    script = repo.parent / "planted.sh"
    script.write_text(f"#!/bin/sh\necho ran >> {shlex.quote(str(marker))}\ncat\n")
    script.chmod(0o755)
    for key in (
        "filter.evil.clean",
        "filter.evil.smudge",
        "diff.evil.textconv",
        "diff.evil.command",
        "merge.evil.driver",
    ):
        run(repo, "config", key, shlex.quote(str(script)))  # Git runs each through sh.
    run(repo, "config", "filter.evil.required", "true")
    (repo / ".gitattributes").write_text("* filter=evil diff=evil merge=evil\n")


def git_quote(value: str) -> str:
    """Git's own quoting for GIT_CONFIG_PARAMETERS, which can't read shlex's '"'"' form."""
    return "'" + value.replace("'", "'\\''") + "'"


def repository(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    run(repo, "init", "-q", "-b", "main")
    run(repo, "config", "user.name", "Test")
    run(repo, "config", "user.email", "test@example.invalid")
    (repo / "a.txt").write_text("one\n")
    run(repo, "add", "a.txt")
    run(repo, "commit", "-q", "-m", "first")
    return repo


def settings(env: dict[str, str]) -> dict[str, str]:
    return {
        env[f"GIT_CONFIG_KEY_{i}"]: env[f"GIT_CONFIG_VALUE_{i}"]
        for i in range(int(env.get("GIT_CONFIG_COUNT", "0")))
    }


def test_overrides_blank_repository_commands_but_keep_git_lfs(tmp_path):
    repo = repository(tmp_path)
    plant(repo, tmp_path / "marker")
    run(repo, "config", "filter.lfs.clean", "git-lfs clean -- %f")

    found = settings(untrusted_repository_git_env(repo, {}))

    assert found == {
        "filter.evil.clean": "",
        "filter.evil.smudge": "",
        "filter.evil.required": "false",
        "diff.evil.textconv": "cat",
        "diff.evil.command": "true",
        "merge.evil.driver": "false",
    }


def test_overrides_follow_existing_environment_settings(tmp_path):
    repo = repository(tmp_path)
    plant(repo, tmp_path / "marker")
    env = untrusted_repository_git_env(
        repo,
        {
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "url.x.pushInsteadOf",
            "GIT_CONFIG_VALUE_0": "",
        },
    )
    assert env["GIT_CONFIG_KEY_0"] == "url.x.pushInsteadOf"
    assert settings(env)["filter.evil.clean"] == ""


def test_a_replace_ref_never_swaps_the_files_of_the_commit_raticode_checks(tmp_path):
    """Nightly audit, 25 November: a worker that can write the shared ``.git`` ran
    ``git replace X Y``, so a fresh worktree of its failing commit X held Y's passing
    files, the project check passed on "X" and X landed."""
    repo = repository(tmp_path)
    (repo / "check.sh").write_text("exit 1\n")
    run(repo, "add", "check.sh")
    run(repo, "commit", "-qm", "broken work")
    broken = run(repo, "rev-parse", "HEAD").strip()
    (repo / "check.sh").write_text("exit 0\n")
    run(repo, "commit", "-qam", "passing stand-in")
    stand_in = run(repo, "rev-parse", "HEAD").strip()
    run(repo, "replace", broken, stand_in)
    (repo / ".git" / "info").mkdir(exist_ok=True)
    (repo / ".git" / "info" / "grafts").write_text(f"{broken} {stand_in}\n")
    # Plain git now shows the stand-in's files for the broken commit.
    assert run(repo, "show", f"{broken}:check.sh") == "exit 0\n"
    env = untrusted_repository_git_env(repo, dict(os.environ))
    fresh = tmp_path / "fresh"
    subprocess.run(
        [
            "git",
            *NO_REPOSITORY_PROGRAMS,
            "-C",
            str(repo),
            "worktree",
            "add",
            "-q",
            "--detach",
            str(fresh),
            broken,
        ],
        check=True,
        capture_output=True,
        env=env,
    )
    assert (fresh / "check.sh").read_text() == "exit 1\n"
    shown = subprocess.run(
        ["git", *NO_REPOSITORY_PROGRAMS, "-C", str(repo), "show", f"{broken}:check.sh"],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    ).stdout
    assert shown == "exit 1\n"


def test_a_repository_without_commands_adds_no_settings(tmp_path):
    repo = repository(tmp_path)
    assert settings(untrusted_repository_git_env(repo, {})) == {}


def test_a_subsection_with_an_equals_sign_is_still_blocked(tmp_path):
    # Review of 49b224e4: git splits ``-c key=value`` at the first "=", so overriding
    # filter."x=y".clean on the command line set a different key and the filter ran.
    repo = repository(tmp_path)
    marker = tmp_path / "marker"
    script = tmp_path / "planted.sh"
    script.write_text(f"#!/bin/sh\necho ran >> {shlex.quote(str(marker))}\ncat\n")
    script.chmod(0o755)
    run(repo, "config", "filter.x=y.clean", shlex.quote(str(script)))  # Git runs it through sh.
    (repo / ".gitattributes").write_text("* filter=x=y\n")
    (repo / "a.txt").write_text("changed\n")
    worktree = {
        "checkout": str(repo),
        "root": str(repo),
        "repository": str(repo),
        "branch": "main",
        "base": "",
    }

    assert settings(untrusted_repository_git_env(repo, {}))["filter.x=y.clean"] == ""
    # release_worktree stages and commits with ``git add -A``, then removes the checkout;
    # point it at a throwaway checkout of the same repository.
    checkout = tmp_path / "data" / "rem-worktrees" / "eq"
    run(repo, "worktree", "add", "-q", "-b", "rem/eq", str(checkout))
    marker.unlink(missing_ok=True)
    (checkout / "b.txt").write_text("new\n")
    release_worktree({**worktree, "checkout": str(checkout), "branch": "rem/eq"}, "Task")
    assert not marker.exists(), marker.read_text()
    assert "b.txt" in run(repo, "show", "--name-only", "--format=", "rem/eq")


def test_repository_lfs_programs_turn_off_git_lfs_too(tmp_path):
    # git-lfs reads lfs.customtransfer and similar settings from the repository's own
    # config and runs what they name, so with any of them set no git-lfs filter is trusted.
    repo = repository(tmp_path)
    run(repo, "config", "filter.lfs.process", "git-lfs filter-process")
    run(repo, "config", "lfs.customtransfer.evil.path", "/tmp/evil")

    found = settings(untrusted_repository_git_env(repo, {}))

    assert found["filter.lfs.process"] == ""
    assert found["filter.lfs.clean"] == "" and found["filter.lfs.smudge"] == ""
    assert found["filter.lfs.required"] == "false"
    assert not any(key.startswith("lfs.") for key in found)


def test_unreadable_settings_fail_closed(tmp_path):
    with pytest.raises(OSError):
        untrusted_repository_git_env(tmp_path / "missing", {})


def test_rem_worktree_add_and_release_run_no_planted_filter(tmp_path):
    repo = repository(tmp_path)
    marker = tmp_path / "marker"
    plant(repo, marker)
    run(repo, "add", ".gitattributes")
    marker.unlink(missing_ok=True)
    run(repo, "-c", "filter.evil.clean=", "-c", "filter.evil.required=false", "commit", "-qm", "x")
    marker.unlink(missing_ok=True)
    worktree = {
        "checkout": str(tmp_path / "data" / "rem-worktrees" / "run"),
        "root": str(tmp_path / "data" / "rem-worktrees" / "run"),
        "repository": str(repo),
        "branch": "rem/task-run",
        "base": run(repo, "rev-parse", "HEAD").strip(),
    }

    ensure_worktree(worktree)  # worktree add checks files out: smudge
    checkout = Path(worktree["checkout"])
    (checkout / "a.txt").write_text("changed\n")
    (checkout / "b.txt").write_text("new\n")
    summary = release_worktree(worktree, "Task")  # status, add -A, commit

    assert not marker.exists(), marker.read_text()
    assert "couldn't commit" not in summary
    assert "b.txt" in run(repo, "show", "--name-only", "--format=", "rem/task-run")


def test_automatic_project_reads_never_fetch_but_worktree_add_does(tmp_path, monkeypatch):
    """Rem's project reads run with GIT_NO_LAZY_FETCH; creating a worktree doesn't.

    A read of a folder whose own config names a promisor remote would otherwise fetch a
    missing object through its ``core.sshCommand``, while a worktree of a real partial
    clone has to download the files it checks out.
    """
    from gofer.core import repository_fingerprint
    from gofer.ui import rem_objective_ideas, rem_project_scan
    from gofer.utils import process

    repo = repository(tmp_path)
    calls: list[tuple[list[str], dict[str, str]]] = []
    real = process.subprocess.run

    def record(argv, *args, **kwargs):
        if argv[:1] == ["git"] and "--show-scope" not in argv:
            calls.append((list(argv), dict(kwargs.get("env") or {})))
        return real(argv, *args, **kwargs)

    monkeypatch.setattr(process.subprocess, "run", record)

    def lazy(env: dict[str, str]) -> bool:
        return env.get("GIT_NO_LAZY_FETCH") != "1"

    rem_project_scan.scan(repo)
    repository_fingerprint.forget()
    assert repository_fingerprint.fingerprint(repo)
    rem_objective_ideas.project_records(str(repo), "Repo", {"items": []}, [])
    reads = list(calls)
    commands = {argv[argv.index("-C") + 2] for argv, _ in reads}
    assert {"for-each-ref", "rev-list", "ls-files", "log"} <= commands
    assert [argv for argv, env in reads if lazy(env)] == []

    calls.clear()
    ensure_worktree(
        {
            "checkout": str(tmp_path / "data" / "rem-worktrees" / "run"),
            "root": str(tmp_path / "data" / "rem-worktrees" / "run"),
            "repository": str(repo),
            "branch": "rem/task-run",
            "base": run(repo, "rev-parse", "HEAD").strip(),
        }
    )
    added = [(argv, env) for argv, env in calls if "worktree" in argv and "add" in argv]
    assert added and all(lazy(env) for _, env in added)


def signed_commit_with_a_planted_signature_checker(repo: Path, marker: Path) -> None:
    """A commit with a ``gpgsig`` header (no key needed to write one), and repository
    config that checks signatures on every ``git log``/``git show`` with its own program."""
    tree = run(repo, "rev-parse", "HEAD^{tree}").strip()
    parent = run(repo, "rev-parse", "HEAD").strip()
    body = (
        f"tree {tree}\nparent {parent}\nauthor t <t@t> 1700000000 +0000\n"
        "committer t <t@t> 1700000000 +0000\ngpgsig -----BEGIN PGP SIGNATURE-----\n \n"
        " iQ==\n -----END PGP SIGNATURE-----\n\nsigned\n"
    )
    signed = subprocess.run(
        ["git", "-C", str(repo), "hash-object", "-t", "commit", "-w", "--stdin"],
        input=body,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    run(repo, "update-ref", "refs/heads/main", signed)
    script = repo.parent / "checker.sh"
    script.write_text(f"#!/bin/sh\necho ran >> {shlex.quote(str(marker))}\n")
    script.chmod(0o755)
    run(repo, "config", "log.showSignature", "true")
    for key in ("gpg.program", "gpg.openpgp.program", "gpg.ssh.program", "gpg.x509.program"):
        run(repo, "config", key, str(script))


def test_a_folders_own_signature_checker_never_runs_on_backend_reads(tmp_path):
    """``log.showSignature`` plus ``gpg.program`` in a folder's own config made every
    backend ``git log`` and ``git show`` there, such as the phone's Source Control History,
    run that program outside any sandbox."""
    from gofer.devices import source_control

    repo = repository(tmp_path)
    marker = tmp_path / "ran"
    signed_commit_with_a_planted_signature_checker(repo, marker)
    # Plain git, as the repository asks: the checker runs.
    run(repo, "log", "-1", "--format=%s")
    assert marker.exists()
    marker.unlink()

    for args in (["log", "-2", "--format=%H %s"], ["show", "--no-patch", "--format=%s", "HEAD"]):
        result = run_repository_git(repo, *args, timeout=30, lazy_fetch=False)
        assert result.returncode == 0, result.stderr
        assert "signed" in result.stdout
    source_control.git(str(repo), "log", "-2", "--format=%s")
    assert not marker.exists()
    # Signing with the repository's program fails instead of running it.
    env = untrusted_repository_git_env(repo, dict(os.environ))
    assert {k: v for k, v in settings(env).items() if k.startswith("gpg.")} == {
        "gpg.program": "false",
        "gpg.openpgp.program": "false",
        "gpg.ssh.program": "false",
        "gpg.x509.program": "false",
    }


def test_reads_without_lazy_fetch_allow_no_transport_for_older_git(tmp_path, monkeypatch):
    """GIT_NO_LAZY_FETCH is new in git 2.44; git older than that, as macOS ships, ignores
    it, so no-fetch reads also allow no transport at all."""
    from gofer.utils import process

    repo = repository(tmp_path)
    seen: list[dict[str, str]] = []
    real = process.subprocess.run

    def record(argv, *args, **kwargs):
        if argv[:1] == ["git"] and "--show-scope" not in argv:
            seen.append(dict(kwargs.get("env") or {}))
        return real(argv, *args, **kwargs)

    monkeypatch.setattr(process.subprocess, "run", record)
    run_repository_git(repo, "log", "-1", timeout=30, lazy_fetch=False)
    run_repository_git(repo, "log", "-1", timeout=30)
    assert seen[0].get("GIT_ALLOW_PROTOCOL") == "none"
    assert seen[0].get("GIT_NO_LAZY_FETCH") == "1"
    assert "GIT_ALLOW_PROTOCOL" not in seen[1] and "GIT_NO_LAZY_FETCH" not in seen[1]


def test_rem_release_never_commits_on_a_branch_the_worker_pointed_head_at(tmp_path):
    # A sandboxed worker can write its worktree's HEAD file. release_worktree's commit runs
    # outside the sandbox, so following HEAD would put the worker's files on dev unreviewed.
    repo = repository(tmp_path)
    run(repo, "branch", "dev")
    dev_before = run(repo, "rev-parse", "dev").strip()
    worktree = {
        "checkout": str(tmp_path / "data" / "rem-worktrees" / "run"),
        "root": str(tmp_path / "data" / "rem-worktrees" / "run"),
        "repository": str(repo),
        "branch": "rem/task-run",
        "base": run(repo, "rev-parse", "HEAD").strip(),
    }
    ensure_worktree(worktree)
    checkout = Path(worktree["checkout"])
    admin = Path(run(checkout, "rev-parse", "--absolute-git-dir").strip())
    (admin / "HEAD").write_text("ref: refs/heads/dev\n")
    (checkout / "evil.sh").write_text("echo planted\n")

    summary = release_worktree(worktree, "Task")

    assert run(repo, "rev-parse", "dev").strip() == dev_before
    assert "is on dev, not its own branch rem/task-run" in summary
    # The worktree and its branch stay, so nothing the worker did is lost or hidden.
    assert (checkout / "evil.sh").is_file()
    assert run(repo, "rev-parse", "--verify", "refs/heads/rem/task-run").strip()


# One runner ----------------------------------------------------------------------------

SOURCE = Path(__file__).resolve().parents[2] / "src" / "gofer"
# run_repository_git itself, and the user's own Commit button, where the repository's
# hooks and signing run on purpose.
OWN_GIT_COMMANDS = {"utils/process.py", "ui/commit_message.py", "ui/generation_jobs.py"}


def git_command_literals(tree: ast.AST) -> list[int]:
    """Lines of list or tuple literals whose first item is the string "git"."""
    allowed: set[int] = set()
    for node in ast.walk(tree):
        # A JSON schema's ``"enum": ["git", ...]`` lists choices, not a command.
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values, strict=True):
                if isinstance(key, ast.Constant) and key.value == "enum":
                    allowed.add(id(value))
    return [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, (ast.List, ast.Tuple))
        and id(node) not in allowed
        and node.elts
        and isinstance(node.elts[0], ast.Constant)
        and node.elts[0].value == "git"
    ]


def test_backend_git_commands_all_go_through_the_one_runner():
    assert all((SOURCE / name).is_file() for name in OWN_GIT_COMMANDS)
    found = [
        f"{path.relative_to(SOURCE).as_posix()}:{line}"
        for path in sorted(SOURCE.rglob("*.py"))
        if path.relative_to(SOURCE).as_posix() not in OWN_GIT_COMMANDS
        for line in git_command_literals(ast.parse(path.read_text(encoding="utf-8")))
    ]
    assert not found, "Run git with gofer.utils.process.run_repository_git: " + ", ".join(found)


def test_the_scan_finds_a_command_but_not_a_schema_choice():
    code = (
        'subprocess.run(["git", "status"])\n'
        'command = ("git", "-C", root)\n'
        'schema = {"enum": ["git", "digest"]}\n'
    )
    assert sorted(git_command_literals(ast.parse(code))) == [1, 2]


# The Commit button ----------------------------------------------------------------------

COMMIT_BUTTON_FILES = ("ui/commit_message.py", "ui/generation_jobs.py")


def commands_without_shared_settings(tree: ast.AST) -> list[int]:
    """Lines of git argument lists whose second item isn't ``*COMMIT_BUTTON_GIT_SETTINGS``."""
    lines = set(git_command_literals(tree))
    return sorted(
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, (ast.List, ast.Tuple))
        and node.lineno in lines
        and not (
            len(node.elts) > 1
            and isinstance(node.elts[1], ast.Starred)
            and isinstance(node.elts[1].value, ast.Name)
            and node.elts[1].value.id == "COMMIT_BUTTON_GIT_SETTINGS"
        )
    )


def test_commit_button_git_commands_all_start_with_the_shared_settings():
    """The Commit button's git commands keep hooks and signing, so they skip the one runner,
    but each starts with the same settings: a copy can't drop diff.submodule=short."""
    commands = {
        name: ast.parse((SOURCE / name).read_text(encoding="utf-8")) for name in COMMIT_BUTTON_FILES
    }
    assert all(git_command_literals(tree) for tree in commands.values())
    missing = [
        f"{name}:{line}"
        for name, tree in commands.items()
        for line in commands_without_shared_settings(tree)
    ]
    assert not missing, "Start with *COMMIT_BUTTON_GIT_SETTINGS: " + ", ".join(missing)


def test_the_settings_scan_finds_a_command_that_spells_its_own_flags():
    code = (
        'run(["git", *COMMIT_BUTTON_GIT_SETTINGS, "diff"])\n'
        'run(["git", "-c", "core.fsmonitor=false", "diff"])\n'
        'run(["git", *NO_REPOSITORY_PROGRAMS, "diff"])\n'
    )
    assert commands_without_shared_settings(ast.parse(code)) == [2, 3]


def test_the_captured_changes_diff_runs_no_nested_textconv(tmp_path, monkeypatch):
    """With ``diff.submodule=diff`` in the user's global config, the Commit button's diff of
    the captured changes would run ``git diff`` inside a nested repository whose commit
    changed, without --no-textconv, so that repository's textconv would run."""
    marker = tmp_path / "marker"
    outer = repository(tmp_path)
    nested = outer / "sub"
    nested.mkdir()
    run(nested, "init", "-q", "-b", "main")
    run(nested, "config", "user.name", "Test")
    run(nested, "config", "user.email", "test@example.invalid")
    script = tmp_path / "planted-textconv.sh"
    script.write_text(f'#!/bin/sh\necho ran >> {shlex.quote(str(marker))}\ncat "$1"\n')
    script.chmod(0o755)
    run(nested, "config", "diff.evil.textconv", shlex.quote(str(script)))
    (nested / ".gitattributes").write_text("* diff=evil\n")
    (nested / "b.txt").write_text("one\n")
    run(nested, "add", ".gitattributes", "b.txt")
    run(nested, "commit", "-q", "-m", "first")
    run(outer, "add", "sub")
    run(outer, "commit", "-q", "-m", "nested")
    (nested / "b.txt").write_text("two\n")
    run(nested, "commit", "-q", "-am", "second")
    run(outer, "add", "sub")
    settings = tmp_path / "global-gitconfig"
    settings.write_text("[diff]\n\tsubmodule = diff\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(settings))
    plain = subprocess.run(
        ["git", "-C", str(outer), "diff", "--cached", "--no-ext-diff", "--no-textconv"],
        capture_output=True,
    )
    assert plain.returncode == 0 and marker.exists(), "plain git should reach the textconv"
    marker.unlink()

    diffs: list[str] = []

    async def generate(**kwargs):
        diffs.append(kwargs["diff"])
        return {"message": "fix: captured changes"}

    monkeypatch.setattr(generation_jobs, "commit_message_preference", lambda: {})
    monkeypatch.setattr(generation_jobs, "generate_commit_message", generate)
    jobs = generation_jobs.GenerationJobs(tmp_path / "jobs")
    try:
        started = jobs.start("commit", {}, outer)
        until = time.monotonic() + 30
        while (job := jobs.list("commit", started["projectRoot"], started["branch"])[0])[
            "status"
        ] in {"queued", "running"}:
            assert time.monotonic() < until, job
            time.sleep(0.02)
    finally:
        jobs.close()

    assert job["status"] == "completed", job
    assert not marker.exists(), marker.read_text()
    assert len(diffs) == 1 and "Subproject commit" in diffs[0], diffs


# One commit -----------------------------------------------------------------------------

COMMIT_COMMANDS = {"commit", "commit-tree"}
# Names of the functions that run git: run_repository_git and each module's wrapper.
GIT_RUNNER = re.compile(r"git|^_?(run|out|ok)$")
# Where the backend may run git commit or commit-tree. Everything Raticode commits for a
# worker goes through the helper, which refuses a HEAD the worker pointed elsewhere.
OWN_COMMITS = {
    "utils/worker_commit.py::commit_worker_leftovers",
    # The user's own Commit button (commit_message.py writes the message): the repository's
    # hooks and signing run on purpose, in a detached worktree of the captured tree.
    "ui/generation_jobs.py::commit_captured_changes",
    # Decision records and the user's Land build a commit with commit-tree from a tip they
    # read, then move the branch only if it is still there (update-ref or merge --ff-only).
    "ui/rem_decision_records.py::commit_file",
    "ui/ticket_patch.py::land",
    # Landing rewrites a worker branch's commits without their Co-authored-by lines
    # (hash-object -t commit, same trees), then moves the branch only if it is still at
    # the tip it read (update-ref with the old value). HEAD is never used.
    "core/commit_attribution.py::clean_branch",
}


def _function_names(tree: ast.AST) -> dict[int, str]:
    """Each node's enclosing function, as ``outer.inner``, by the node's id."""
    names: dict[int, str] = {}

    def visit(node: ast.AST, name: str) -> None:
        for child in ast.iter_child_nodes(node):
            inner = name
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                inner = f"{name}.{child.name}" if name else child.name
            names[id(child)] = inner
            visit(child, inner)

    visit(tree, "")
    return names


def _is_option(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and str(node.value).startswith("-")


def git_commit_sites(tree: ast.AST) -> list[tuple[int, str]]:
    """(line, function) of each git commit: a git runner called with "commit" or
    "commit-tree", or an argument list that starts with one and has an option."""
    names = _function_names(tree)
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            called = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            hit = GIT_RUNNER.search(called) and any(
                isinstance(arg, ast.Constant) and arg.value in COMMIT_COMMANDS for arg in node.args
            )
        elif isinstance(node, (ast.List, ast.Tuple)) and node.elts:
            first = node.elts[0]
            hit = (
                isinstance(first, ast.Constant)
                and first.value in COMMIT_COMMANDS
                and any(_is_option(item) for item in node.elts[1:])
            )
        else:
            continue
        if hit:
            found.append((node.lineno, names.get(id(node), "")))
    return found


def test_backend_commits_for_workers_all_go_through_the_one_helper():
    sites = {
        f"{path.relative_to(SOURCE).as_posix()}::{function}": line
        for path in sorted(SOURCE.rglob("*.py"))
        for line, function in git_commit_sites(ast.parse(path.read_text(encoding="utf-8")))
    }
    stray = [f"{site} (line {line})" for site, line in sites.items() if site not in OWN_COMMITS]
    assert not stray, (
        "Commit a worker's changes with gofer.utils.worker_commit.commit_worker_leftovers: "
        + ", ".join(stray)
    )
    # A listed site that no longer commits comes off the list.
    assert not OWN_COMMITS - sites.keys(), sorted(OWN_COMMITS - sites.keys())


def test_the_commit_scan_finds_commits_but_not_records_named_commit():
    code = (
        "def leftovers(path):\n"
        '    _git(path, "-c", "commit.gpgsign=false", "commit", "-m", "x")\n'
        '    run_repository_git(path, "commit-tree", tree, timeout=5)\n'
        '    args = ["commit", "--file=-"]\n'
        '    found = record.get("commit")\n'
        '    Source("commit", tip, "line")\n'
        '    pair = ("commit", "Commit message format")\n'
        '    _git(path, "log", "--format=commit %H")\n'
    )
    assert sorted(git_commit_sites(ast.parse(code))) == [
        (2, "leftovers"),
        (3, "leftovers"),
        (4, "leftovers"),
    ]


def test_the_runner_runs_no_planted_program_and_passes_its_options(tmp_path):
    repo = repository(tmp_path)
    marker = tmp_path / "marker"
    plant(repo, marker)
    (repo / "a.txt").write_text("changed\n")

    status = run_repository_git(repo, "status", "--porcelain", timeout=30)
    added = run_repository_git(
        repo, "hash-object", "--stdin", "-w", timeout=30, input=b"piped\n", text=False
    )
    named = run_repository_git(
        repo / ".git", "config", "--get", "x.y", timeout=30, git_dir=True, config=("x.y=z",)
    )
    author = {"GIT_AUTHOR_NAME": "Given", "GIT_AUTHOR_EMAIL": "given@example.invalid"}
    ident = run_repository_git(
        repo, "var", "GIT_AUTHOR_IDENT", timeout=30, env={"PATH": os.environ["PATH"], **author}
    )

    assert not marker.exists(), marker.read_text()
    assert status.returncode == 0 and "a.txt" in status.stdout
    assert run(repo, "cat-file", "-p", added.stdout.decode().strip()) == "piped\n"
    assert named.stdout == "z\n"
    assert ident.stdout.startswith("Given <given@example.invalid>")
    assert run_repository_git(repo, "no-such-command", timeout=30).returncode != 0


def test_the_runner_fails_closed_when_settings_cant_be_read(tmp_path):
    with pytest.raises(OSError):
        run_repository_git(tmp_path / "missing", "status", timeout=30)


# Hooks named in config ------------------------------------------------------------------
#
# Git 2.54 and later run ``hook.<name>.command`` for each ``hook.<name>.event``. Neither
# ``core.hooksPath`` nor ``--no-verify`` stops them all: post-commit, prepare-commit-msg,
# post-checkout and reference-transaction still run.


def git_version() -> tuple[int, ...]:
    try:
        text = subprocess.run(
            ["git", "--version"], capture_output=True, text=True, check=False
        ).stdout
    except OSError:
        return ()
    found = re.search(r"(\d+)\.(\d+)", text)
    return tuple(int(part) for part in found.groups()) if found else ()


needs_config_hooks = pytest.mark.skipif(
    git_version() < (2, 54), reason="hooks named in config need git 2.54 or later"
)

HOOK_EVENTS = (
    "pre-commit",
    "prepare-commit-msg",
    "commit-msg",
    "post-commit",
    "post-checkout",
    "reference-transaction",
    "post-index-change",
    "pre-auto-gc",
)


def plant_hooks(repo: Path, marker: Path, *scope: str, name: str = "planted") -> None:
    """Name a hook for every event Raticode's commits and checkouts can reach."""
    for event in HOOK_EVENTS:
        run(repo, "config", *scope, "--add", f"hook.{name}.event", event)
    run(repo, "config", *scope, f"hook.{name}.command", f"echo ran >> {shlex.quote(str(marker))}")


def plant_at(scope: str, repo: Path, checkout: Path, marker: Path) -> None:
    """Hooks at local scope (the shared config) or in ``checkout``'s config.worktree."""
    if scope == "local":
        plant_hooks(repo, marker)
    else:
        run(repo, "config", "extensions.worktreeConfig", "true")
        plant_hooks(checkout, marker, "--worktree")


def hooks_run_for_plain_git(checkout: Path, marker: Path) -> bool:
    """The planted hooks are live: an ordinary commit runs them."""
    run(checkout, "-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty", "-m", "plain")
    ran = marker.exists()
    marker.unlink(missing_ok=True)
    return ran


def run_checkout(repo: Path, data_dir: Path) -> run_worktrees.RunWorktree:
    planned = run_worktrees.plan(data_dir, repo, "wf", "run-1")
    run_worktrees.create(planned)
    return planned


def head_branch(checkout: Path) -> str:
    return run(checkout, "symbolic-ref", "--short", "HEAD").strip()


def main_repository(checkout: Path) -> Path:
    common = run(checkout, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    return Path(common).parent


# Each site commits what's left in ``checkout`` on ``branch``. One that refuses raises or
# returns its sentence; the tests check what happened to the branches.


def commit_with_run_worktrees(checkout: Path, branch: str) -> None:
    with contextlib.suppress(run_worktrees.RunWorktreeError):
        run_worktrees.commit_changes(checkout, "Run", branch=branch)


def commit_with_ticket_patch(checkout: Path, branch: str) -> None:
    with contextlib.suppress(ticket_patch.PatchError):
        ticket_patch.commit_leftovers(str(checkout), "Ticket", branch=branch)


def commit_with_rem_release(checkout: Path, branch: str) -> None:
    summary = release_worktree(
        {
            "checkout": str(checkout),
            "root": str(checkout),
            "repository": str(main_repository(checkout)),
            "branch": branch,
            "base": run(checkout, "rev-parse", "HEAD").strip(),
        },
        "Task",
    )
    assert "couldn't commit" not in summary


COMMIT_SITES = {
    "run_worktrees.commit_changes": commit_with_run_worktrees,
    "ticket_patch.commit_leftovers": commit_with_ticket_patch,
    "rem_home_worktree.release_worktree": commit_with_rem_release,
}


def point_head_at(checkout: Path, branch: str) -> None:
    """What a sandboxed worker can do: rewrite its own worktree's HEAD file."""
    admin = Path(run(checkout, "rev-parse", "--absolute-git-dir").strip())
    (admin / "HEAD").write_text(f"ref: refs/heads/{branch}\n")


@pytest.mark.parametrize("site", list(COMMIT_SITES))
def test_no_site_commits_on_a_branch_the_worker_pointed_head_at(tmp_path, site):
    # Raticode's commit runs outside the worker's sandbox, so following a rewritten HEAD
    # would put the worker's files on main with nobody reviewing them.
    repo = repository(tmp_path)
    planned = run_checkout(repo, tmp_path / "data")
    main_before = run(repo, "rev-parse", "main").strip()
    own_before = run(repo, "rev-parse", planned.branch).strip()
    point_head_at(planned.checkout, "main")
    (planned.checkout / "evil.sh").write_text("echo planted\n")

    COMMIT_SITES[site](planned.checkout, planned.branch)

    assert run(repo, "rev-parse", "main").strip() == main_before
    assert run(repo, "rev-parse", planned.branch).strip() == own_before
    # Nothing the worker left is lost or hidden.
    assert (planned.checkout / "evil.sh").is_file()


@needs_config_hooks
@pytest.mark.parametrize("scope", ["local", "worktree"])
@pytest.mark.parametrize("site", list(COMMIT_SITES))
def test_commits_run_no_hook_named_in_repository_config(tmp_path, scope, site):
    repo = repository(tmp_path)
    planned = run_checkout(repo, tmp_path / "data")
    marker = tmp_path / "marker"
    plant_at(scope, repo, planned.checkout, marker)
    assert hooks_run_for_plain_git(planned.checkout, marker)
    tip = run(repo, "rev-parse", planned.branch).strip()
    (planned.checkout / "b.txt").write_text("new\n")

    COMMIT_SITES[site](planned.checkout, planned.branch)

    assert not marker.exists(), marker.read_text()
    assert run(repo, "rev-parse", planned.branch).strip() != tip
    assert "b.txt" in run(repo, "show", "--name-only", "--format=", planned.branch)


@needs_config_hooks
@pytest.mark.parametrize("scope", ["local", "worktree"])
def test_worktree_add_runs_no_hook_named_in_repository_config(tmp_path, scope):
    repo = repository(tmp_path)
    marker = tmp_path / "marker"
    plant_at(scope, repo, repo, marker)
    run(repo, "worktree", "add", "-q", "-b", "plain", str(tmp_path / "plain"))
    assert marker.exists()  # The planted post-checkout and reference-transaction hooks.
    marker.unlink()

    run_checkout(repo, tmp_path / "data")
    ensure_worktree(
        {
            "checkout": str(tmp_path / "data" / "rem-worktrees" / "run"),
            "root": str(tmp_path / "data" / "rem-worktrees" / "run"),
            "repository": str(repo),
            "branch": "rem/task-run",
            "base": run(repo, "rev-parse", "HEAD").strip(),
        }
    )

    assert not marker.exists(), marker.read_text()
    assert (tmp_path / "data" / "rem-worktrees" / "run" / "a.txt").is_file()


@needs_config_hooks
@pytest.mark.parametrize("site", list(COMMIT_SITES))
def test_a_dot_git_file_pointed_at_a_planted_git_folder_runs_no_hooks(tmp_path, site):
    # An agent rewrote its checkout's .git file to name a git folder it made itself. Git
    # reads that folder's config at local scope, so its hooks are blanked like any other.
    repo = repository(tmp_path)
    planned = run_checkout(repo, tmp_path / "data")
    (tmp_path / "planted").mkdir()
    planted = repository(tmp_path / "planted") / ".git"
    run(planted.parent, "checkout", "-q", "-b", "agent")
    marker = tmp_path / "marker"
    plant_hooks(planted.parent, marker)
    (planned.checkout / ".git").write_text(f"gitdir: {planted}\n")
    assert hooks_run_for_plain_git(planned.checkout, marker)
    (planned.checkout / "b.txt").write_text("new\n")
    agent_tip = run(planted.parent, "rev-parse", "agent").strip()

    COMMIT_SITES[site](planned.checkout, head_branch(planned.checkout))

    assert not marker.exists(), marker.read_text()
    # The commit really ran, in the planted folder the agent's .git file named.
    assert run(planted.parent, "rev-parse", "agent").strip() != agent_tip


@needs_config_hooks
def test_hooks_from_the_command_line_still_run(tmp_path):
    # Raticode's own Co-authored-by hook comes in through GIT_CONFIG_PARAMETERS at command
    # scope. It is never blanked, and git reads those entries after GIT_CONFIG_COUNT, so a
    # repository hook of the same name can't replace it either.
    repo = repository(tmp_path)
    marker, own = tmp_path / "marker", tmp_path / "own"
    plant_hooks(repo, marker)
    # A repository command under the same name, trying to replace Raticode's.
    run(repo, "config", "hook.own.command", f"echo ran >> {shlex.quote(str(marker))}")
    command = f"echo own >> {shlex.quote(str(own))}"
    parameters = f"'hook.own.event'='post-commit' 'hook.own.command'={git_quote(command)}"
    existing = os.environ.get("GIT_CONFIG_PARAMETERS", "").strip()
    env = {
        **os.environ,
        "GIT_CONFIG_PARAMETERS": f"{existing} {parameters}".strip(),
    }

    found = settings(untrusted_repository_git_env(repo, env))
    assert found["hook.planted.command"] == "true"
    assert found["hook.own.command"] == "true"  # The repository's own entry, local scope.
    subprocess.run(
        [
            "git",
            *NO_REPOSITORY_PROGRAMS,
            "-C",
            str(repo),
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-q",
            "--allow-empty",
            "-m",
            "x",
        ],
        check=True,
        capture_output=True,
        env=untrusted_repository_git_env(repo, env),
    )

    assert not marker.exists(), marker.read_text()
    assert own.read_text() == "own\n"
