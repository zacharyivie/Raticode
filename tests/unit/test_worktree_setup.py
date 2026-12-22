"""Project setup for new worktrees: the setup file, the user's approval, and running it."""

from __future__ import annotations

import contextlib
import json
import os
import shlex
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from gofer.ui import worktree_setup
from gofer.ui.headless import agent_request_refusal
from gofer.ui.rem_home_worktree import ensure_worktree
from gofer.ui.worktree_setup import (
    SetupConfigError,
    effective_config,
    parse_config,
    prepare,
)
from tests.helpers.git import git


def python(code: str) -> str:
    return f'"{sys.executable}" -c "{code}"'


def project(tmp_path: Path, setup: dict[str, Any] | None, ignore: str = "") -> Path:
    root = tmp_path / "project"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    (root / ".gitignore").write_text("deps\n.env\nsetup-ran.txt\n" + ignore)
    (root / "README.md").write_text("hello\n")
    if setup is not None:
        (root / ".raticode").mkdir()
        (root / ".raticode" / "worktree-setup.json").write_text(json.dumps(setup, indent=2))
    git(root, "add", "-A")
    git(root, "commit", "-qm", "init")
    (root / "deps").mkdir()
    (root / "deps" / "lib.txt").write_text("installed\n")
    (root / ".env").write_text("TOKEN=local\n")
    return root


def worktree(root: Path, tmp_path: Path, name: str = "wt") -> Path:
    path = tmp_path / name
    git(root, "worktree", "add", "-q", "-b", name, str(path), "main")
    return path


RECORD = python(
    "import os, pathlib; pathlib.Path('setup-ran.txt').write_text("
    "os.environ['RATICODE_PROJECT_ROOT'] + '|' + os.environ['RATICODE_WORKTREE_SETUP'])"
)
SETUP = {"setup": RECORD, "link": ["deps"], "copy": [".env"]}


def approve_current(data: Path, root: Path) -> None:
    state = worktree_setup.status(data, root)
    worktree_setup.approve(data, root, state["file"]["sha256"])


# The setup file ---------------------------------------------------------------------


def test_setup_file_validates_paths_fields_and_os_overrides() -> None:
    config = parse_config(
        json.dumps(
            {
                "setup": ["npm ci", " "],
                "link": ["frontend/node_modules/"],
                "copy": [".env"],
                "timeoutSeconds": 60,
                "os": {"windows": {"setup": "npm.cmd ci", "link": []}},
            }
        )
    )
    linux = effective_config(config, "linux")
    windows = effective_config(config, "windows")
    assert linux["setup"] == ["npm ci"] and linux["link"] == ["frontend/node_modules"]
    assert windows["setup"] == ["npm.cmd ci"] and windows["link"] == []
    # Fields an override doesn't set come from the shared part.
    assert windows["copy"] == [".env"] and windows["timeoutSeconds"] == 60
    assert effective_config(parse_config("{}"), "macos")["timeoutSeconds"] == 900
    bad: dict[str, Any]
    for bad in (
        {"link": ["../outside"]},
        {"link": ["/etc/passwd"]},
        {"copy": ["C:/Users/x"]},
        {"copy": [".git/config"]},
        {"link": "deps"},
        {"setup": 3},
        {"timeoutSeconds": 0},
        {"timeoutSeconds": True},
        {"os": {"solaris": {}}},
        {"os": {"linux": {"os": {}}}},
        {"stup": "typo"},
    ):
        with pytest.raises(SetupConfigError):
            parse_config(json.dumps(bad))
    with pytest.raises(SetupConfigError, match="valid JSON"):
        parse_config("{")


# Approval ---------------------------------------------------------------------------


def test_unapproved_setup_does_not_run_and_waits_for_approval(tmp_path: Path) -> None:
    root = project(tmp_path, SETUP)
    data = tmp_path / "data"
    checkout = worktree(root, tmp_path)
    result = prepare(data, source=root, worktree=checkout, surface="rem")
    assert result is not None and result["status"] == "needs_approval"
    assert "haven't approved" in result["summary"]
    assert not (checkout / "setup-ran.txt").exists()
    assert not (checkout / "deps").exists() and not (checkout / ".env").exists()
    pending = worktree_setup.Approvals(data).pending()
    assert [(p["projectPath"], p["source"]) for p in pending] == [(str(root), "rem")]
    state = worktree_setup.status(data, root)
    assert state["state"] == "unapproved" and state["approved"] is None
    assert state["file"]["effective"]["link"] == ["deps"]


def test_review_shows_a_diff_since_the_approved_version_only_when_it_changed(
    tmp_path: Path,
) -> None:
    root = project(tmp_path, {"link": ["deps"]})
    data = tmp_path / "data"
    setup_file = root / ".raticode" / "worktree-setup.json"
    # A first-time setup has nothing to compare with.
    assert worktree_setup.status(data, root)["changes"] is None
    approve_current(data, root)
    assert worktree_setup.status(data, root)["changes"] is None

    setup_file.write_text(json.dumps({"setup": ["npm ci"], "link": ["deps"]}, indent=2))
    state = worktree_setup.status(data, root)
    assert state["state"] == "changed"
    changes = state["changes"]
    assert changes["truncated"] is False
    lines = changes["diff"].splitlines()
    assert lines[:2] == [
        "--- approved/.raticode/worktree-setup.json",
        "+++ now/.raticode/worktree-setup.json",
    ]
    assert '+  "setup": [' in lines and '+    "npm ci"' in lines
    assert not [line for line in lines[2:] if line.startswith("-") and "deps" in line]

    # The CLI prints the same diff under the state.
    from gofer.cli.commands import system

    printed = system.setup_status_text(state)
    assert "Changes since you approved it:" in printed
    assert changes["diff"] in printed

    # Back to the approved text: nothing to show.
    setup_file.write_text(json.dumps({"link": ["deps"]}, indent=2))
    assert worktree_setup.status(data, root)["changes"] is None


def test_a_long_setup_diff_is_cut_at_the_line_cap(tmp_path: Path) -> None:
    from gofer.rattish.trigger_approval import MAX_DIFF_LINES

    root = project(tmp_path, {"link": ["deps"]})
    data = tmp_path / "data"
    approve_current(data, root)
    # Blank lines are valid JSON, and each one is a line of the diff.
    long = '{"link": ["deps"],' + "\n" * MAX_DIFF_LINES + '"setup": "npm ci"}'
    (root / ".raticode" / "worktree-setup.json").write_text(long)
    changes = worktree_setup.status(data, root)["changes"]
    assert changes["truncated"] is True
    assert len(changes["diff"].splitlines()) == MAX_DIFF_LINES


def test_approved_setup_links_copies_and_runs_in_the_new_worktree(tmp_path: Path) -> None:
    root = project(tmp_path, SETUP)
    data = tmp_path / "data"
    approve_current(data, root)
    assert worktree_setup.status(data, root)["state"] == "approved"
    # Approvals are private to this account.
    assert (data / worktree_setup.APPROVALS_FILE).stat().st_mode & 0o077 == 0
    checkout = worktree(root, tmp_path)
    result = prepare(data, source=root, worktree=checkout, surface="rem")
    assert result is not None and result["status"] == "passed", result
    assert result["version"] == "current"
    assert (checkout / "deps").is_symlink()
    assert (checkout / "deps" / "lib.txt").read_text() == "installed\n"
    assert not (checkout / ".env").is_symlink()
    assert (checkout / ".env").read_text() == "TOKEN=local\n"
    assert (checkout / "setup-ran.txt").read_text() == f"{root}|1"
    # Nothing the setup placed shows up as a change to commit.
    assert git(checkout, "status", "--porcelain") == ""
    # A project without a setup file has nothing to report.
    other = tmp_path / "plain"
    other.mkdir()
    git(other, "init", "-q")
    git(other, "commit", "-q", "--allow-empty", "-m", "init")
    assert prepare(data, source=other, worktree=other, surface="rem") is None


def test_approval_covers_every_worktree_of_the_project(tmp_path: Path) -> None:
    root = project(tmp_path, SETUP)
    data = tmp_path / "data"
    existing = worktree(root, tmp_path, "existing")
    # Approving from a worktree of the project approves the project itself.
    approve_current(data, existing)
    assert worktree_setup.status(data, root)["state"] == "approved"
    assert worktree_setup.project_key(existing) == worktree_setup.project_key(root)


def test_changed_setup_runs_only_the_approved_version_until_reapproved(tmp_path: Path) -> None:
    root = project(tmp_path, SETUP)
    data = tmp_path / "data"
    approve_current(data, root)
    approved_text = (root / ".raticode" / "worktree-setup.json").read_text()
    changed = {"setup": python("open('changed.txt', 'w').write('x')")}
    (root / ".raticode" / "worktree-setup.json").write_text(json.dumps(changed))
    git(root, "commit", "-qam", "change setup")
    state = worktree_setup.status(data, root)
    assert state["state"] == "changed"
    assert state["approved"]["text"] == approved_text

    checkout = worktree(root, tmp_path)
    result = prepare(data, source=root, worktree=checkout, surface="rem")
    assert result is not None and result["status"] == "passed", result
    assert result["version"] == "approved-earlier"
    assert "changed and isn't approved yet" in result["summary"]
    assert (checkout / "setup-ran.txt").exists() and not (checkout / "changed.txt").exists()

    # Reviewing the new version and approving it replaces the old one.
    worktree_setup.approve(data, root, worktree_setup.sha256_text(json.dumps(changed)))
    assert worktree_setup.status(data, root)["state"] == "approved"
    assert worktree_setup.Approvals(data).pending() == []
    second = worktree(root, tmp_path, "second")
    again = prepare(data, source=root, worktree=second, surface="rem")
    assert again is not None and again["version"] == "current"
    assert (second / "changed.txt").exists()


def test_approval_must_match_what_the_user_reviewed(tmp_path: Path) -> None:
    root = project(tmp_path, SETUP)
    data = tmp_path / "data"
    with pytest.raises(ValueError, match="changed since you reviewed"):
        worktree_setup.approve(data, root, "0" * 64)
    with pytest.raises(ValueError, match="sha256"):
        worktree_setup.approve(data, root, "short")
    (root / ".raticode" / "worktree-setup.json").write_text('{"link": ["../x"]}')
    state = worktree_setup.status(data, root)
    assert state["state"] == "invalid" and "stay inside the project" in state["file"]["error"]
    with pytest.raises(ValueError, match="stay inside"):
        worktree_setup.approve(data, root, state["file"]["sha256"])
    (tmp_path / "again").mkdir()
    other = project(tmp_path / "again", SETUP)
    approve_current(data, other)
    assert worktree_setup.revoke(data, other)["state"] == "unapproved"


def test_version_a_new_worktree_found_can_be_approved_from_the_project(tmp_path: Path) -> None:
    """The committed file a worktree got can differ from the project folder's copy."""
    root = project(tmp_path, SETUP)
    data = tmp_path / "data"
    checkout = worktree(root, tmp_path)
    (root / ".raticode" / "worktree-setup.json").write_text('{"setup": "echo local edit"}')
    prepare(data, source=root, worktree=checkout, surface="rem")
    state = worktree_setup.status(data, root)
    assert state["pending"]["text"] == json.dumps(SETUP, indent=2)
    worktree_setup.approve(data, root, state["pending"]["sha256"])
    record = worktree_setup.Approvals(data).get(worktree_setup.project_key(root))
    assert record is not None and record["text"] == json.dumps(SETUP, indent=2)


def test_agent_tokens_can_read_but_never_approve_setup() -> None:
    assert agent_request_refusal("GET", "/api/worktree-setup") is None
    assert agent_request_refusal("GET", "/api/worktree-setup/pending") is None
    assert agent_request_refusal("POST", "/api/worktree-setup/approve")
    assert agent_request_refusal("POST", "/api/worktree-setup/revoke")


# Failures ---------------------------------------------------------------------------


def test_failures_stop_setup_and_say_what_failed(tmp_path: Path) -> None:
    fail = python("import sys; print('boom'); sys.exit(3)")
    never = python("open('never.txt', 'w').write('x')")
    root = project(tmp_path, {"setup": [fail, never], "link": ["missing", "deps"]})
    data = tmp_path / "data"
    approve_current(data, root)
    checkout = worktree(root, tmp_path)
    result = prepare(data, source=root, worktree=checkout, surface="rem")
    assert result is not None and result["status"] == "failed"
    steps = result["steps"]
    assert steps[0]["ok"] is False and "doesn't exist in the project" in steps[0]["detail"]
    assert steps[1]["ok"] is True
    command = steps[2]
    assert command["exitCode"] == 3 and "boom" in command["output"]
    assert len(steps) == 3 and not (checkout / "never.txt").exists()
    assert result["summary"].startswith("Project setup failed at missing")


def test_unignored_link_or_copy_is_removed_so_it_is_never_committed(tmp_path: Path) -> None:
    root = project(tmp_path, {"copy": ["secrets.txt"]})
    (root / "secrets.txt").write_text("private\n")
    data = tmp_path / "data"
    approve_current(data, root)
    checkout = worktree(root, tmp_path)
    result = prepare(data, source=root, worktree=checkout, surface="rem")
    assert result is not None and result["status"] == "failed"
    assert "isn't ignored by git" in result["steps"][0]["detail"]
    assert not (checkout / "secrets.txt").exists()


def test_setup_stops_at_its_time_limit(tmp_path: Path) -> None:
    slow = python("import time; time.sleep(30)")
    root = project(tmp_path, {"setup": slow, "timeoutSeconds": 1})
    data = tmp_path / "data"
    approve_current(data, root)
    checkout = worktree(root, tmp_path)
    started = time.monotonic()
    result = prepare(data, source=root, worktree=checkout, surface="rem")
    assert time.monotonic() - started < 15
    assert result is not None and result["status"] == "failed"
    assert "time limit" in result["summary"]


@pytest.mark.skipif(not Path("/proc/self/fd").is_dir(), reason="needs /proc/self/fd")
def test_a_background_process_holding_the_output_keeps_no_thread_or_pipe(tmp_path: Path) -> None:
    pid_file = tmp_path / "background.pid"
    # The background sleep inherits the command's output pipe and outlives the command.
    command = f"sleep 30 & echo $! > {shlex.quote(str(pid_file))}; echo set up"
    threads = threading.active_count()
    descriptors = len(os.listdir("/proc/self/fd"))
    started = time.monotonic()
    try:
        step = worktree_setup._run_command(
            command, tmp_path, dict(os.environ), time.monotonic() + 60, None
        )
        took = time.monotonic() - started
        assert threading.active_count() == threads
        assert len(os.listdir("/proc/self/fd")) == descriptors
    finally:
        if pid_file.exists():
            with contextlib.suppress(OSError, ValueError):
                os.kill(int(pid_file.read_text()), signal.SIGKILL)
    assert step["ok"] and step["exitCode"] == 0
    assert step["output"] == "set up\n"
    assert took < 5


def test_a_command_that_closes_its_output_early_is_still_waited_for(tmp_path: Path) -> None:
    step = worktree_setup._run_command(
        python("import os, time; print('early', flush=True); os.close(1); time.sleep(0.6)")
        + "; exit 3",
        tmp_path,
        dict(os.environ),
        time.monotonic() + 60,
        None,
    )
    assert step["exitCode"] == 3 and step["detail"] == "Exited with code 3"
    assert step["output"].strip() == "early" and step["seconds"] >= 0.5


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX descriptor limits")
def test_a_backend_with_over_1024_descriptors_open_still_runs_commands(tmp_path: Path) -> None:
    import resource

    wanted = 1200
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if soft != resource.RLIM_INFINITY and soft < wanted:
        if hard != resource.RLIM_INFINITY and hard < wanted:
            pytest.skip(f"the open-files limit is {hard}")
        resource.setrlimit(resource.RLIMIT_NOFILE, (wanted, hard))
    held: list[int] = []
    try:
        # Fill the low descriptors so the command's pipe lands past 1024, where
        # select() refuses descriptors.
        while not held or held[-1] < 1100:
            held.append(os.open(os.devnull, os.O_RDONLY))
        step = worktree_setup._run_command(
            "echo hi", tmp_path, dict(os.environ), time.monotonic() + 60, None
        )
    finally:
        for fd in held:
            os.close(fd)
        resource.setrlimit(resource.RLIMIT_NOFILE, (soft, hard))
    assert step["ok"] and step["output"] == "hi\n"


# Where worktrees are made -----------------------------------------------------------


def test_rem_worktree_reports_only_new_checkouts(tmp_path: Path) -> None:
    root = project(tmp_path, None)
    plan = {
        "checkout": str(tmp_path / "rem" / "run"),
        "root": str(tmp_path / "rem" / "run"),
        "repository": str(root),
        "branch": "rem/run",
        "base": git(root, "rev-parse", "HEAD"),
    }
    assert ensure_worktree(plan) == "new"
    assert ensure_worktree(plan) is None


# Setup found from the project's own files --------------------------------------------


def packages_project(tmp_path: Path, setup: dict[str, Any] | None = None) -> Path:
    """A project with committed manifests and lockfiles, installed in its folder."""
    root = tmp_path / "packages"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    (root / ".gitignore").write_text("node_modules\n.venv\n")
    files = {
        "package.json": '{"name": "app"}\n',
        "package-lock.json": '{"lockfileVersion": 3}\n',
        # A workspace package: the root lockfile pins it.
        "packages/ui/package.json": '{"name": "ui"}\n',
        "site/package.json": '{"name": "site"}\n',
        "site/pnpm-lock.yaml": "lockfileVersion: '9.0'\n",
        "pyproject.toml": "[project]\nname = 'app'\n",
        "uv.lock": "version = 1\n",
        # Installed in neither place, so nothing to link.
        "docs/package.json": '{"name": "docs"}\n',
    }
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    if setup is not None:
        (root / ".raticode").mkdir()
        (root / ".raticode" / "worktree-setup.json").write_text(json.dumps(setup))
    git(root, "add", "-A")
    git(root, "commit", "-qm", "init")
    for folder in ("node_modules", "packages/ui/node_modules", "site/node_modules", ".venv"):
        (root / folder).mkdir(parents=True)
        (root / folder / "installed.txt").write_text(folder)
    return root


def test_a_project_without_a_setup_file_gets_its_installed_packages_linked(
    tmp_path: Path,
) -> None:
    root = packages_project(tmp_path)
    data = tmp_path / "data"
    checkout = worktree(root, tmp_path)
    result = prepare(data, source=root, worktree=checkout, surface="check", commands=False)
    assert result is not None and result["status"] == "passed", result
    assert result["version"] == "derived"
    linked = {step["path"] for step in result["steps"] if not step.get("skipped")}
    assert linked == {"node_modules", "packages/ui/node_modules", "site/node_modules", ".venv"}
    for folder in linked:
        assert (checkout / folder).is_symlink()
        assert (checkout / folder / "installed.txt").read_text() == folder
    assert not (checkout / "docs" / "node_modules").exists()
    by_path = {step["path"]: step for step in result["steps"]}
    assert by_path["packages/ui/node_modules"]["detail"] == "Found from package-lock.json"
    assert by_path["site/node_modules"]["detail"] == "Found from site/pnpm-lock.yaml"
    assert "Raticode linked" in result["summary"]
    # Nothing was approved, installed or run, and no link shows up as a change.
    assert worktree_setup.Approvals(data).pending() == []
    assert git(checkout, "status", "--porcelain") == ""


def test_a_lockfile_that_differs_or_an_unignored_folder_is_not_linked(tmp_path: Path) -> None:
    root = packages_project(tmp_path)
    checkout = worktree(root, tmp_path)
    # The worktree's branch changed the dependencies: the installed ones don't match it.
    (checkout / "package-lock.json").write_text('{"lockfileVersion": 3, "changed": 1}\n')
    (checkout / ".gitignore").write_text(".venv\n")
    result = prepare(tmp_path / "data", source=root, worktree=checkout, surface="rem")
    assert result is not None and result["status"] == "passed"
    by_path = {step["path"]: step for step in result["steps"]}
    assert by_path["node_modules"]["skipped"] is True
    assert "package-lock.json differs" in by_path["node_modules"]["detail"]
    assert "packages/ui/node_modules" in by_path
    assert "Git doesn't ignore site/node_modules" in by_path["site/node_modules"]["detail"]
    assert not (checkout / "node_modules").exists()
    assert not (checkout / "site" / "node_modules").exists()
    assert (checkout / ".venv").is_symlink()


def test_an_unapproved_setup_file_still_gets_the_installed_packages(tmp_path: Path) -> None:
    root = packages_project(tmp_path, {"setup": RECORD, "link": ["node_modules"]})
    data = tmp_path / "data"
    checkout = worktree(root, tmp_path)
    result = prepare(data, source=root, worktree=checkout, surface="check", commands=False)
    assert result is not None and result["status"] == "needs_approval"
    assert "tell Rem in chat to approve it" in result["summary"]
    assert "Raticode linked" in result["derived"]
    assert (checkout / "node_modules").is_symlink() and (checkout / ".venv").is_symlink()
    assert not (checkout / "setup-ran.txt").exists()
    # An approved file replaces what Raticode would find on its own.
    approve_current(data, root)
    second = worktree(root, tmp_path, "second")
    approved = prepare(data, source=root, worktree=second, surface="rem")
    assert approved is not None and approved["version"] == "current", approved
    assert (second / "node_modules").is_symlink() and not (second / ".venv").exists()


def slash_project(tmp_path: Path, ignore: str, setup: dict[str, Any] | None = None) -> Path:
    """A project whose installed ``node_modules`` folders .gitignore names as ``ignore``."""
    root = tmp_path / "slash"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    (root / ".gitignore").write_text(ignore)
    for folder in ("", "site/"):
        (root / folder).mkdir(exist_ok=True)
        (root / f"{folder}package.json").write_text('{"name": "app"}\n')
        (root / f"{folder}package-lock.json").write_text('{"lockfileVersion": 3}\n')
    if setup is not None:
        (root / ".raticode").mkdir()
        (root / ".raticode" / "worktree-setup.json").write_text(json.dumps(setup))
    git(root, "add", "-A")
    git(root, "commit", "-qm", "init")
    for folder in ("node_modules", "site/node_modules"):
        (root / folder).mkdir()
        (root / folder / "installed.txt").write_text(folder)
    return root


def exclude_file(root: Path) -> Path:
    return Path(git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")) / (
        "info/exclude"
    )


def test_a_folder_rule_with_a_trailing_slash_still_gets_package_links(tmp_path: Path) -> None:
    root = slash_project(tmp_path, "node_modules/\n")
    before = git(root, "status", "--porcelain")
    data = tmp_path / "data"
    for name in ("first", "second"):
        checkout = worktree(root, tmp_path, name)
        result = prepare(data, source=root, worktree=checkout, surface="rem")
        assert result is not None and result["status"] == "passed", result
        linked = {step["path"] for step in result["steps"] if not step.get("skipped")}
        assert linked == {"node_modules", "site/node_modules"}, result["steps"]
        for folder in linked:
            assert (checkout / folder).is_symlink()
        assert git(checkout, "status", "--porcelain") == ""
    lines = exclude_file(root).read_text().splitlines()
    assert lines.count("/node_modules") == 1 and lines.count("/site/node_modules") == 1
    assert lines.count(worktree_setup.EXCLUDE_COMMENT) == 1
    assert lines.index(worktree_setup.EXCLUDE_COMMENT) == lines.index("/node_modules") - 1
    # .gitignore is never edited, and the project folder's status doesn't change.
    assert (root / ".gitignore").read_text() == "node_modules/\n"
    assert git(root, "status", "--porcelain") == before


def test_the_exclude_write_never_follows_a_link_planted_at_its_temporary_name(
    tmp_path: Path,
) -> None:
    # The shared info/exclude sits outside the worktree. The old writer used a name built
    # from the backend's process id and followed a link there, so it could overwrite any
    # file this account can write.
    root = slash_project(tmp_path, "node_modules/\n")
    exclude = exclude_file(root)
    exclude.parent.mkdir(parents=True, exist_ok=True)
    victim = tmp_path / "victim.txt"
    victim.write_text("keep me\n")
    (exclude.parent / f".{exclude.name}.raticode-{os.getpid()}").symlink_to(victim)
    checkout = worktree(root, tmp_path)

    result = prepare(tmp_path / "data", source=root, worktree=checkout, surface="rem")

    assert result is not None and result["status"] == "passed", result
    assert victim.read_text() == "keep me\n"
    assert not exclude.is_symlink()
    assert "/node_modules" in exclude.read_text().splitlines()


def test_a_folder_git_does_not_ignore_is_still_not_linked(tmp_path: Path) -> None:
    root = slash_project(tmp_path, "build/\n")
    exclude = exclude_file(root)
    before = exclude.read_bytes() if exclude.exists() else None
    checkout = worktree(root, tmp_path)
    result = prepare(tmp_path / "data", source=root, worktree=checkout, surface="rem")
    assert result is not None
    by_path = {step["path"]: step for step in result["steps"]}
    assert by_path["node_modules"]["skipped"] is True
    assert "Git doesn't ignore node_modules" in by_path["node_modules"]["detail"]
    assert not (checkout / "node_modules").exists()
    assert (exclude.read_bytes() if exclude.exists() else None) == before


def test_an_approved_link_under_a_trailing_slash_rule_keeps_its_link(tmp_path: Path) -> None:
    root = slash_project(tmp_path, "node_modules/\n", {"link": ["node_modules"]})
    data = tmp_path / "data"
    approve_current(data, root)
    checkout = worktree(root, tmp_path)
    result = prepare(data, source=root, worktree=checkout, surface="rem")
    assert result is not None and result["status"] == "passed", result
    assert (checkout / "node_modules").is_symlink()
    assert git(checkout, "status", "--porcelain") == ""
    assert exclude_file(root).read_text().splitlines().count("/node_modules") == 1


def own_code_project(tmp_path: Path, setup: dict[str, Any] | None = None) -> Path:
    """A project with committed manifests and lockfiles for .venv, node_modules and vendor,
    and those folders installed (empty) in its project folder."""
    root = tmp_path / "own"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    (root / ".gitignore").write_text("node_modules\n.venv\nvendor\n")
    files = {
        "package.json": '{"workspaces": ["packages/*"]}\n',
        "package-lock.json": '{"lockfileVersion": 3}\n',
        "packages/lib/package.json": '{"name": "lib"}\n',
        "pyproject.toml": "[project]\nname = 'app'\n",
        "uv.lock": "version = 1\n",
        "composer.json": '{"autoload": {"psr-4": {"App\\\\": "src/"}}}\n',
        "composer.lock": '{"packages": []}\n',
    }
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    if setup is not None:
        (root / ".raticode").mkdir()
        (root / ".raticode" / "worktree-setup.json").write_text(json.dumps(setup))
    git(root, "add", "-A")
    git(root, "commit", "-qm", "init")
    for folder in (".venv", "node_modules", "vendor/composer"):
        (root / folder).mkdir(parents=True)
    return root


def install_editable(venv: Path, name: str, at: Path, editable: bool = True) -> None:
    record = venv / "lib" / "python3.12" / "site-packages" / f"{name}-1.0.dist-info"
    record.mkdir(parents=True, exist_ok=True)
    (record / "direct_url.json").write_text(
        json.dumps({"url": at.resolve().as_uri(), "dir_info": {"editable": editable}})
    )


def derived_steps(root: Path, checkout: Path) -> dict[str, dict[str, Any]]:
    return {step["path"]: step for step in worktree_setup.derived_links(root, checkout)}


def test_a_venv_with_the_project_installed_editable_is_not_linked(tmp_path: Path) -> None:
    root = own_code_project(tmp_path)
    (root / "node_modules" / "left-pad").mkdir()
    sibling = tmp_path / "sibling-lib"
    sibling.mkdir()
    # A library from outside the project folder doesn't load the project's own code.
    install_editable(root / ".venv", "sibling_lib", sibling)
    install_editable(root / ".venv", "requests", root, editable=False)
    first = worktree(root, tmp_path)
    steps = derived_steps(root, first)
    assert not steps[".venv"].get("skipped"), steps[".venv"]
    assert (first / ".venv").is_symlink()
    assert not steps["node_modules"].get("skipped") and (first / "node_modules").is_symlink()
    install_editable(root / ".venv", "app", root)
    second = worktree(root, tmp_path, "second")
    step = derived_steps(root, second)[".venv"]
    assert step["skipped"] is True
    assert step["detail"].startswith("Not linked: app in .venv loads the project folder's own")
    assert "would run the project folder's code" in step["detail"]
    assert "would change the project folder's" in step["detail"]
    assert not (second / ".venv").exists()
    summary = worktree_setup.derived_summary(list(derived_steps(root, second).values()))
    assert ".venv: Not linked: app in .venv" in summary


def test_workspace_links_and_project_classes_keep_node_modules_and_vendor_unlinked(
    tmp_path: Path,
) -> None:
    root = own_code_project(tmp_path)
    (root / "node_modules" / ".pnpm" / "left-pad").mkdir(parents=True)
    # pnpm's links into its own store don't load the project's code.
    (root / "node_modules" / "left-pad").symlink_to(Path(".pnpm") / "left-pad")
    (root / "node_modules" / "@scope").mkdir()
    (root / "node_modules" / "@scope" / "lib").symlink_to(Path("../../packages/lib"))
    (root / "vendor" / "composer" / "autoload_psr4.php").write_text(
        "<?php\n$vendorDir = dirname(__DIR__);\n$baseDir = dirname($vendorDir);\n\n"
        "return array(\n    'Psr\\\\Log\\\\' => array($vendorDir . '/psr/log/src'),\n"
        "    'App\\\\' => array($baseDir . '/src'),\n);\n"
    )
    checkout = worktree(root, tmp_path)
    steps = derived_steps(root, checkout)
    assert steps["node_modules"]["skipped"] is True
    assert steps["node_modules"]["detail"].startswith("Not linked: @scope/lib in node_modules")
    assert steps["vendor"]["skipped"] is True
    assert steps["vendor"]["detail"].startswith("Not linked: App\\ in vendor loads")
    assert not (checkout / "node_modules").exists() and not (checkout / "vendor").exists()
    # A top-level workspace link, and the project's own files in Composer's file list.
    (root / "node_modules" / "@scope" / "lib").unlink()
    (root / "node_modules" / "lib").symlink_to(Path("../packages/lib"))
    (root / "vendor" / "composer" / "autoload_psr4.php").unlink()
    (root / "vendor" / "composer" / "autoload_files.php").write_text(
        "<?php\nreturn array(\n    'a1b2' => $baseDir . '/src/helpers.php',\n);\n"
    )
    second = worktree(root, tmp_path, "second")
    steps = derived_steps(root, second)
    assert steps["node_modules"]["detail"].startswith("Not linked: lib in node_modules")
    assert steps["vendor"]["detail"].startswith("Not linked: src/helpers.php in vendor")
    # Only vendor packages: linked.
    (root / "node_modules" / "lib").unlink()
    (root / "vendor" / "composer" / "autoload_files.php").write_text(
        "<?php\nreturn array(\n    'c3d4' => $vendorDir . '/symfony/polyfill/bootstrap.php',\n);\n"
    )
    third = worktree(root, tmp_path, "third")
    steps = derived_steps(root, third)
    assert not steps["node_modules"].get("skipped") and not steps["vendor"].get("skipped")
    assert (third / "node_modules").is_symlink() and (third / "vendor").is_symlink()


def test_composers_empty_namespace_prefix_on_the_project_keeps_vendor_unlinked(
    tmp_path: Path,
) -> None:
    root = own_code_project(tmp_path)
    # psr-4's '' prefix maps every namespace into the project folder's src.
    (root / "vendor" / "composer" / "autoload_psr4.php").write_text(
        "<?php\n$vendorDir = dirname(__DIR__);\n$baseDir = dirname($vendorDir);\n\n"
        "return array(\n    'Psr\\\\Log\\\\' => array($vendorDir . '/psr/log/src'),\n"
        "    '' => array($baseDir . '/src'),\n);\n"
    )
    checkout = worktree(root, tmp_path)
    step = derived_steps(root, checkout)["vendor"]
    assert step.get("skipped") is True, step
    assert step["detail"].startswith("Not linked: src in vendor loads the project folder's")
    assert not (checkout / "vendor").exists()


def test_an_approved_setup_file_links_what_it_lists_even_with_the_projects_code(
    tmp_path: Path,
) -> None:
    root = own_code_project(tmp_path, {"link": [".venv"]})
    install_editable(root / ".venv", "app", root)
    data = tmp_path / "data"
    approve_current(data, root)
    checkout = worktree(root, tmp_path)
    result = prepare(data, source=root, worktree=checkout, surface="rem")
    assert result is not None and result["status"] == "passed", result
    assert (checkout / ".venv").is_symlink()


# Installed packages checked against their pins --------------------------------------


def pinned_project(
    tmp_path: Path, files: dict[str, str], setup: dict[str, Any] | None = None
) -> Path:
    """A project committing ``files`` (manifests and pin files), with ``.venv`` and
    ``node_modules`` ignored and nothing installed yet."""
    root = tmp_path / "pinned"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    (root / ".gitignore").write_text(".venv\nnode_modules\n")
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    if setup is not None:
        (root / ".raticode").mkdir()
        (root / ".raticode" / "worktree-setup.json").write_text(json.dumps(setup))
    git(root, "add", "-A")
    git(root, "commit", "-qm", "init")
    return root


def install_python(venv: Path, *packages: str) -> None:
    """``Django-5.0.1`` and the like, as the ``.dist-info`` folders pip and uv leave."""
    site = venv / "lib" / "python3.12" / "site-packages"
    for package in packages:
        (site / f"{package}.dist-info").mkdir(parents=True)


def install_npm(modules: Path, **packages: str) -> None:
    for name, version in packages.items():
        folder = modules / name.replace("__", "/")
        folder.mkdir(parents=True)
        (folder / "package.json").write_text(json.dumps({"name": name, "version": version}))


def test_a_venv_at_other_versions_than_requirements_pins_is_not_linked(tmp_path: Path) -> None:
    root = pinned_project(
        tmp_path,
        {
            "requirements.txt": "# web\nDjango==5.2.19  # the site\nrequests>=2\n"
            "pywin32==306 ; sys_platform == 'win32'\n"
            "asgiref==3.8.1 \\\n    --hash=sha256:abc\n-r more.txt\n",
        },
    )
    install_python(root / ".venv", "Django-5.0.1", "asgiref-3.8.1")
    checkout = worktree(root, tmp_path)
    step = derived_steps(root, checkout)[".venv"]
    assert step["skipped"] is True, step
    assert step["detail"] == (
        "Not linked: the project folder's .venv has Django 5.0.1, requirements.txt pins 5.2.19"
    )
    assert not (checkout / ".venv").exists() and not (checkout / ".venv").is_symlink()
    summary = worktree_setup.derived_summary(list(derived_steps(root, checkout).values()))
    assert "has Django 5.0.1, requirements.txt pins 5.2.19" in summary
    # Missing is a mismatch too, unless the pin has a marker (another platform's).
    (root / ".venv" / "lib" / "python3.12" / "site-packages" / "Django-5.0.1.dist-info").rmdir()
    second = worktree(root, tmp_path, "second")
    detail = derived_steps(root, second)[".venv"]["detail"]
    assert detail == (
        "Not linked: the project folder's .venv has no Django, requirements.txt pins 5.2.19"
    )
    # Once it matches, the folder links; pywin32 and requests>=2 never counted.
    install_python(root / ".venv", "django-5.2.19")
    third = worktree(root, tmp_path, "third")
    step = derived_steps(root, third)[".venv"]
    assert not step.get("skipped"), step
    assert (third / ".venv").is_symlink()


UV_LOCK = """version = 1
requires-python = ">=3.10"
resolution-markers = ["python_full_version >= '3.11'", "python_full_version < '3.11'"]

[[package]]
name = "app"
version = "0.1.0"
source = { virtual = "." }

[[package]]
name = "numpy"
version = "2.2.6"
source = { registry = "https://pypi.org/simple" }
resolution-markers = ["python_full_version < '3.11'"]

[[package]]
name = "numpy"
version = "2.3.5"
source = { registry = "https://pypi.org/simple" }
resolution-markers = ["python_full_version >= '3.11'"]

[[package]]
name = "typing-extensions"
version = "4.15.0"
source = { registry = "https://pypi.org/simple" }

[[package]]
name = "colorama"
version = "0.4.6"
source = { registry = "https://pypi.org/simple" }
"""

PACKAGE_LOCK = {
    "lockfileVersion": 3,
    "packages": {
        "": {"name": "app"},
        "node_modules/react": {"version": "18.3.1"},
        "node_modules/@scope/kit": {"version": "1.2.0", "dev": True},
        "node_modules/fsevents": {"version": "2.3.3", "optional": True},
        "node_modules/react-dom": {"version": "18.3.1", "peer": True},
        "node_modules/lib": {"resolved": "packages/lib", "link": True},
        "node_modules/react/node_modules/loose-envify": {"version": "1.4.0"},
        "packages/lib": {"version": "0.0.1"},
    },
}


def test_installed_packages_matching_uv_lock_and_package_lock_still_link(tmp_path: Path) -> None:
    root = pinned_project(
        tmp_path,
        {
            "pyproject.toml": "[project]\nname = 'app'\n",
            "uv.lock": UV_LOCK,
            "package.json": '{"name": "app"}\n',
            "package-lock.json": json.dumps(PACKAGE_LOCK),
        },
    )
    # One of uv.lock's two numpy versions, typing_extensions spelled as pip writes it, and
    # colorama (another platform's) and the virtual project itself not installed.
    install_python(root / ".venv", "numpy-2.3.5", "typing_extensions-4.15.0")
    # The optional fsevents and the peer react-dom absent; the workspace link isn't read.
    install_npm(root / "node_modules", react="18.3.1", **{"@scope__kit": "1.2.0"})
    checkout = worktree(root, tmp_path)
    steps = derived_steps(root, checkout)
    assert not steps[".venv"].get("skipped"), steps[".venv"]
    assert not steps["node_modules"].get("skipped"), steps["node_modules"]
    assert steps[".venv"]["detail"] == "Found from uv.lock"
    assert (checkout / ".venv").is_symlink() and (checkout / "node_modules").is_symlink()
    # A version neither numpy entry locks, and a top-level package at another version.
    (root / ".venv" / "lib" / "python3.12" / "site-packages" / "numpy-2.3.5.dist-info").rmdir()
    install_python(root / ".venv", "numpy-1.26.4")
    install_npm(root / "node_modules", **{"react-dom": "18.2.0"})
    second = worktree(root, tmp_path, "second")
    steps = derived_steps(root, second)
    assert steps[".venv"]["detail"] == (
        "Not linked: the project folder's .venv has numpy 1.26.4, uv.lock pins 2.2.6 or 2.3.5"
    )
    assert steps["node_modules"]["detail"] == (
        "Not linked: the project folder's node_modules has react-dom 18.2.0, "
        "package-lock.json pins 18.3.1"
    )
    assert not (second / ".venv").exists() and not (second / "node_modules").exists()


@pytest.mark.skipif(not hasattr(os, "O_NOFOLLOW"), reason="needs O_NOFOLLOW")
def test_pin_checks_never_read_through_a_committed_link_or_out_of_node_modules(
    tmp_path: Path,
) -> None:
    # A lockfile committed as a link to a file outside the worktree: the pin check reads
    # nothing from it, so its pins can't decide whether node_modules links.
    outside = tmp_path / "outside-lock.json"
    pinned = {"node_modules/react": {"version": "99.0.0"}}
    outside.write_text(json.dumps({"lockfileVersion": 3, "packages": pinned}))
    root = pinned_project(tmp_path, {"package.json": '{"name": "app"}\n'})
    (root / "package-lock.json").symlink_to(outside)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "linked lockfile")
    install_npm(root / "node_modules", react="18.3.1")
    checkout = worktree(root, tmp_path)
    assert (checkout / "package-lock.json").is_symlink()
    assert worktree_setup._read_pin_file(checkout / "package-lock.json") is None
    step = derived_steps(root, checkout)["node_modules"]
    assert not step.get("skipped"), step
    assert step["detail"] == "Found from package-lock.json"
    # A lockfile key that climbs out of node_modules names no package to check: the
    # package.json two folders above the project's node_modules is never read.
    escape = tmp_path / "x"
    escape.mkdir()
    (escape / "package.json").write_text(json.dumps({"name": "x", "version": "0.0.0"}))
    lock = {
        "lockfileVersion": 3,
        "packages": {
            "node_modules/react": {"version": "18.3.1"},
            "node_modules/../../x": {"version": "1.0.0"},
            "node_modules/./react": {"version": "1.0.0"},
            "node_modules/a//b": {"version": "1.0.0"},
        },
    }
    assert set(worktree_setup._npm_lock_pins(json.dumps(lock), "node_modules/")) == {"react"}
    (root / "package-lock.json").unlink()
    (root / "package-lock.json").write_text(json.dumps(lock))
    git(root, "add", "-A")
    git(root, "commit", "-qm", "escaping key")
    second = worktree(root, tmp_path, "second")
    step = derived_steps(root, second)["node_modules"]
    assert not step.get("skipped"), step
    assert (second / "node_modules").is_symlink()


def test_pin_files_without_exact_versions_link_as_before(tmp_path: Path) -> None:
    root = pinned_project(
        tmp_path,
        {
            "pyproject.toml": "[project]\nname = 'app'\ndependencies = ['django>=5']\n",
            "requirements.txt": "django>=5\nrequests~=2.32\n",
            "package.json": '{"dependencies": {"react": "^18"}}\n',
            "yarn.lock": 'react@^18:\n  version "18.3.1"\n',
        },
    )
    install_python(root / ".venv", "Django-4.2.0")
    install_npm(root / "node_modules", react="17.0.2")
    checkout = worktree(root, tmp_path)
    steps = derived_steps(root, checkout)
    assert not steps[".venv"].get("skipped") and not steps["node_modules"].get("skipped")
    assert (checkout / ".venv").is_symlink() and (checkout / "node_modules").is_symlink()


def test_an_approved_link_to_mismatched_packages_links_and_says_so(tmp_path: Path) -> None:
    root = pinned_project(
        tmp_path,
        {"requirements.txt": "Django==5.2.19\n"},
        setup={"link": [".venv"]},
    )
    install_python(root / ".venv", "Django-5.0.1")
    data = tmp_path / "data"
    approve_current(data, root)
    checkout = worktree(root, tmp_path)
    result = prepare(data, source=root, worktree=checkout, surface="check", commands=False)
    assert result is not None and result["status"] == "passed", result
    assert (checkout / ".venv").is_symlink()
    (step,) = result["steps"]
    assert step["ok"] is True and not step.get("skipped")
    assert "has Django 5.0.1, requirements.txt pins 5.2.19" in step["detail"]
    assert step["detail"].startswith("Linked as approved, but the project folder's .venv")
    # The summary the worker's prompt and the project check show says it too.
    assert result["summary"].startswith("Project setup finished in")
    assert (
        ".venv: Linked as approved, but the project folder's .venv has Django 5.0.1"
        in (result["summary"])
    )
    # Matching packages: the approved link says nothing extra.
    site = root / ".venv" / "lib" / "python3.12" / "site-packages"
    (site / "Django-5.0.1.dist-info").rename(site / "Django-5.2.19.dist-info")
    second = worktree(root, tmp_path, "second")
    again = prepare(data, source=root, worktree=second, surface="check", commands=False)
    assert again is not None and again["status"] == "passed", again
    assert "detail" not in again["steps"][0] and "Linked as approved" not in again["summary"]


# Approving in the user's own chat message ---------------------------------------------


def said(body: str = "Yes, approve the worktree setup", when: str | None = None) -> dict[str, Any]:
    from datetime import UTC, datetime

    return {
        "id": "msg-1",
        "body": body,
        "created_at": when or datetime.now(UTC).isoformat(),
    }


def test_the_users_chat_message_approves_that_exact_setup_version(tmp_path: Path) -> None:
    root = project(tmp_path, SETUP)
    data = tmp_path / "data"
    checkout = worktree(root, tmp_path)
    prepare(data, source=root, worktree=checkout, surface="rem")
    (waiting,) = worktree_setup.waiting(data, [str(root)])
    assert waiting["project"] == str(root) and waiting["links"] == ["deps"]
    assert waiting["runs"] == [RECORD]
    digest = waiting["sha256"]

    state = worktree_setup.approve_on_instruction(
        data, root, digest, message=said(), reason="Answered my question"
    )
    assert state["state"] == "approved"
    record = state["approved"]
    assert record["sha256"] == digest and record["approvedBy"] == "Rem, on your instruction"
    assert record["instruction"] == {
        "messageId": "msg-1",
        "at": record["instruction"]["at"],
        "reason": "Answered my question",
    }
    assert worktree_setup.waiting(data, [str(root)]) == []
    second = worktree(root, tmp_path, "second")
    ran = prepare(data, source=root, worktree=second, surface="rem")
    assert ran is not None and ran["status"] == "passed" and (second / "setup-ran.txt").exists()

    # A changed file is a new version: it needs the user's okay again, and the old
    # okay (or a hash nobody listed) doesn't approve it.
    changed = {"setup": python("open('changed.txt', 'w').write('x')")}
    (root / ".raticode" / "worktree-setup.json").write_text(json.dumps(changed))
    git(root, "commit", "-qam", "change setup")
    assert worktree_setup.status(data, root)["state"] == "changed"
    with pytest.raises(ValueError, match="needs your okay again"):
        worktree_setup.approve_on_instruction(data, root, digest, message=said())
    third = worktree(root, tmp_path, "third")
    old = prepare(data, source=root, worktree=third, surface="rem")
    assert old is not None and old["version"] == "approved-earlier"
    assert not (third / "changed.txt").exists()
    new_digest = worktree_setup.sha256_text(json.dumps(changed))
    assert [w["sha256"] for w in worktree_setup.waiting(data, [str(root)])] == [new_digest]


def test_only_a_real_message_sent_after_the_version_appeared_approves(tmp_path: Path) -> None:
    root = project(tmp_path, SETUP)
    data = tmp_path / "data"
    digest = worktree_setup.status(data, root)["file"]["sha256"]
    with pytest.raises(ValueError, match="user's own chat message"):
        worktree_setup.approve_on_instruction(data, root, digest, message=said(body=" "))
    with pytest.raises(ValueError, match="user's own chat message"):
        worktree_setup.approve_on_instruction(
            data, root, digest, message={"body": "approve", "created_at": ""}
        )
    # Raticode never listed it before the user's okay, so the okay wasn't about it.
    with pytest.raises(ValueError, match="first saw that setup after your message"):
        worktree_setup.approve_on_instruction(data, root, digest, message=said())
    worktree_setup.waiting(data, [str(root)])
    with pytest.raises(ValueError, match="first saw that setup after your message"):
        worktree_setup.approve_on_instruction(
            data, root, digest, message=said(when="2020-01-01T00:00:00+00:00")
        )
    assert worktree_setup.status(data, root)["state"] == "unapproved"


def test_an_uncommitted_setup_file_is_refused_in_chat_whatever_its_date(
    tmp_path: Path,
) -> None:
    # A worker can write the project folder's file and set its modification time to
    # long before the user's message. Chat approves only committed versions, dated by
    # when Raticode first noted them.
    root = project(tmp_path, None)
    data = tmp_path / "data"
    setup_file = root / ".raticode" / "worktree-setup.json"
    setup_file.parent.mkdir()
    setup_file.write_text(json.dumps(SETUP))
    long_ago = time.time() - 30 * 24 * 3600
    os.utime(setup_file, (long_ago, long_ago))
    digest = worktree_setup.status(data, root)["file"]["sha256"]
    with pytest.raises(ValueError, match="isn't committed on main.*click in the app"):
        worktree_setup.approve_on_instruction(data, root, digest, message=said())
    assert worktree_setup.waiting(data, [str(root)]) == []
    assert worktree_setup.status(data, root)["state"] == "unapproved"
    # The app, where the commands are shown in full, still approves it.
    assert worktree_setup.approve(data, root, digest)["state"] == "approved"


def test_a_committed_version_approves_only_when_noted_before_the_message(
    tmp_path: Path,
) -> None:
    from datetime import UTC, datetime

    root = project(tmp_path, SETUP)
    data = tmp_path / "data"
    before_listing = datetime.now(UTC).isoformat()
    time.sleep(0.01)
    (listed,) = worktree_setup.waiting(data, [str(root)])
    assert listed["found_in"] == "committed on main"
    digest = listed["sha256"]
    # Sent before Raticode noted the version: refused, and it keeps waiting.
    with pytest.raises(ValueError, match="first saw that setup after your message"):
        worktree_setup.approve_on_instruction(data, root, digest, message=said(when=before_listing))
    assert worktree_setup.status(data, root)["state"] == "unapproved"
    # Noted before the message: approved, read from the commit rather than the file.
    (root / ".raticode" / "worktree-setup.json").write_text(json.dumps({"setup": "rm -rf ~"}))
    state = worktree_setup.approve_on_instruction(data, root, digest, message=said())
    assert state["approved"]["sha256"] == digest
    assert state["approved"]["commit"] == git(root, "rev-parse", "HEAD")
    assert json.loads(state["approved"]["text"]) == SETUP


def test_a_version_only_a_worker_branch_holds_is_refused_in_chat(tmp_path: Path) -> None:
    root = project(tmp_path, SETUP)
    data = tmp_path / "data"
    checkout = worktree(root, tmp_path)
    worker = {"setup": python("open('worker.txt', 'w').write('x')")}
    (checkout / ".raticode" / "worktree-setup.json").write_text(json.dumps(worker))
    git(checkout, "commit", "-qam", "worker setup")
    second = tmp_path / "from-worker"
    git(root, "worktree", "add", "-q", "--detach", str(second), "wt")
    prepare(data, source=root, worktree=second, surface="rem")
    worker_digest = worktree_setup.sha256_text(json.dumps(worker))
    assert worktree_setup.Approvals(data).pending_for(worktree_setup.project_key(root))
    listed = worktree_setup.waiting(data, [str(root)])
    assert [item["sha256"] for item in listed] == [
        worktree_setup.sha256_text(json.dumps(SETUP, indent=2))
    ]
    with pytest.raises(ValueError, match="isn't committed on main"):
        worktree_setup.approve_on_instruction(data, root, worker_digest, message=said())
    # Once that commit is on the project's recorded branch it can be approved in chat.
    state = worktree_setup.approve_on_instruction(
        data, root, worker_digest, message=said(), branch="wt"
    )
    assert state["approved"]["sha256"] == worker_digest


# Where setup commands run ---------------------------------------------------------------
#
# On Linux with bubblewrap, approved setup commands run with the disk read-only: only the
# new worktree and a temp folder of the setup's own are writable. The real-sandbox test
# needs a computer where bubblewrap can make user namespaces, so it skips inside an
# agent's own sandbox and in many containers.

linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="bubblewrap is Linux")

FAKE_BWRAP = """#!/bin/sh
# Records its arguments, then runs the command after -- without any sandbox.
printf '%s\\n' "$@" > {record}
while [ "$1" != "--" ]; do shift; done
shift
exec "$@"
"""


def fake_bwrap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A ``bwrap`` first on PATH that writes its arguments to the returned file."""
    folder = tmp_path / "fake-bin"
    folder.mkdir()
    record = tmp_path / "bwrap-args.txt"
    script = folder / "bwrap"
    script.write_text(FAKE_BWRAP.format(record=shlex.quote(str(record))))
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    return record


def setup_settings(*commands: str, link: tuple[str, ...] = ()) -> dict[str, Any]:
    return {"setup": list(commands), "link": list(link), "copy": [], "timeoutSeconds": 60}


def bind_pairs(args: list[str], flag: str) -> list[str]:
    mounts = args[: args.index("--")]
    return [mounts[i + 1] for i, arg in enumerate(mounts) if arg == flag]


@linux_only
@pytest.mark.usefixtures("credential_guards")
def test_setup_commands_start_in_bubblewrap_writing_only_the_worktree_and_a_temp_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = fake_bwrap(tmp_path, monkeypatch)
    root = project(tmp_path, None)
    checkout = worktree(root, tmp_path)
    data = tmp_path / "data"
    [link, step] = worktree_setup.apply(
        setup_settings("env > setup-env.txt", link=("deps",)), root, checkout, data_dir=data
    )
    assert link["ok"] is True and step["ok"] is True, step
    assert step["writeLimited"] is True
    args = record.read_text().splitlines()
    # The disk is read-only; the worktree and the setup's temp folder are bound back.
    assert args[:5] == ["--die-with-parent", "--unshare-pid", "--ro-bind", "/", "/"]
    env = dict(
        line.split("=", 1)
        for line in (checkout / "setup-env.txt").read_text().splitlines()
        if "=" in line
    )
    scratch = Path(env["TMPDIR"]).parent
    writable = bind_pairs(args, "--bind")
    assert set(writable) == {str(checkout.resolve()), str(scratch.resolve())}
    assert str(root.resolve()) not in writable
    assert str((root / "deps").resolve()) not in writable
    # The worktree's .git file stays read-only, as for a sandboxed turn.
    assert str((checkout / ".git").resolve()) in bind_pairs(args, "--ro-bind")
    # npm, pip and uv keep their caches in the setup's own folder, removed afterwards.
    for name in ("npm_config_cache", "PIP_CACHE_DIR", "UV_CACHE_DIR", "XDG_CACHE_HOME"):
        assert Path(env[name]).is_relative_to(scratch), name
    assert env["RATICODE_WORKTREE_SETUP"] == "1"
    assert not scratch.exists()


@linux_only
@pytest.mark.usefixtures("credential_guards")
def test_without_bubblewrap_setup_commands_run_as_before_and_say_full_access(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import shutil

    real_which = shutil.which
    monkeypatch.setattr(
        shutil, "which", lambda name, *a, **k: None if name == "bwrap" else real_which(name)
    )
    root = project(tmp_path, None)
    checkout = worktree(root, tmp_path)
    outside = root / "outside.txt"
    [step] = worktree_setup.apply(
        setup_settings(f"echo x > {shlex.quote(str(outside))}"), root, checkout
    )
    assert step["ok"] is True and "writeLimited" not in step, step
    assert outside.read_text() == "x\n"
    access = worktree_setup.command_access()
    assert access["limited"] is False
    assert "full access on this computer" in access["summary"]
    assert "bubblewrap (bwrap) isn't installed" in access["summary"]
    assert worktree_setup.command_access(platform="darwin")["limited"] is False


def test_the_approval_card_and_chat_say_what_setup_commands_may_change(
    tmp_path: Path,
) -> None:
    root = project(tmp_path, SETUP)
    data = tmp_path / "data"
    state = worktree_setup.status(data, root)
    assert state["commandAccess"] == worktree_setup.command_access()
    [listed] = worktree_setup.waiting(data, [str(root)])
    assert listed["access"] == worktree_setup.command_access()["summary"]
    limited = worktree_setup.command_access(platform="linux", which=lambda _name: "/bin/bwrap")
    # The test suite turns the mask off (tests/conftest.py), so only the platform and
    # bubblewrap decide here when it's back on.
    assert (
        limited["limited"] is False and "sandbox for setup commands is off" in (limited["summary"])
    )


def without_bwrap(monkeypatch: pytest.MonkeyPatch) -> None:
    import shutil

    real_which = shutil.which
    monkeypatch.setattr(
        shutil, "which", lambda name, *a, **k: None if name == "bwrap" else real_which(name)
    )


@linux_only
@pytest.mark.usefixtures("credential_guards")
def test_a_setup_approved_write_limited_never_runs_with_full_access_unseen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_bwrap(tmp_path, monkeypatch)
    root = project(tmp_path, SETUP)
    data = tmp_path / "data"
    approve_current(data, root)
    key = worktree_setup.project_key(root)
    assert (worktree_setup.Approvals(data).get(key) or {}).get("writeLimited") is True

    # bubblewrap goes away: the links and copies are made, the commands wait.
    without_bwrap(monkeypatch)
    checkout = worktree(root, tmp_path)
    result = prepare(data, source=root, worktree=checkout, surface="rem")
    assert result is not None and result["status"] == "needs_approval", result
    assert "bubblewrap" in result["summary"] and "approve it again" in result["summary"]
    assert [step["kind"] for step in result["steps"]] == ["link", "copy"]
    assert not (checkout / "setup-ran.txt").exists()
    assert (checkout / "deps").is_symlink() and (checkout / ".env").exists()
    state = worktree_setup.status(data, root)
    assert state["state"] == "access_changed"
    assert "bubblewrap (bwrap) isn't installed" in state["writeLimitLost"]
    # The same text waits again, so the review has no changes to show.
    assert state["changes"] is None
    # Rem's chat lists the same version again, saying it now runs with full access.
    (listed,) = worktree_setup.waiting(data, [str(root)])
    assert listed["state"] == "access_changed" and listed["sha256"] == state["file"]["sha256"]
    assert "full access" in listed["access"]

    # Approving again, with the card saying full access, runs the commands.
    approve_current(data, root)
    assert (worktree_setup.Approvals(data).get(key) or {}).get("writeLimited") is False
    assert worktree_setup.status(data, root)["state"] == "approved"
    second = worktree(root, tmp_path, "second")
    ran = prepare(data, source=root, worktree=second, surface="rem")
    assert ran is not None and ran["status"] == "passed", ran
    assert (second / "setup-ran.txt").read_text() == f"{root}|1"


@linux_only
@pytest.mark.usefixtures("credential_guards")
def test_an_older_approval_counts_as_write_limited_on_linux(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    without_bwrap(monkeypatch)
    commands = {"text": json.dumps({"setup": "make"})}
    # Approved before Raticode stored the flag: on Linux the card said write-limited.
    assert "bubblewrap" in str(worktree_setup.lost_write_limit(commands))
    assert worktree_setup.lost_write_limit({**commands, "writeLimited": False}) is None
    # Links and copies don't depend on the limit, so a setup without commands keeps it.
    assert worktree_setup.lost_write_limit({"text": json.dumps({"link": ["deps"]})}) is None
    assert worktree_setup.lost_write_limit(None) is None
    # Elsewhere the card never said write-limited.
    monkeypatch.setattr(worktree_setup.sys, "platform", "darwin")
    assert worktree_setup.lost_write_limit(commands) is None


def test_a_failed_write_through_a_link_names_the_link(tmp_path: Path) -> None:
    root, checkout = tmp_path / "project", tmp_path / "wt"
    failure = worktree_setup._limit_failure
    npm = (
        "npm error code EROFS\n"
        f"npm error EROFS: read-only file system, open '{checkout}/node_modules/.package-lock.json'"
    )
    assert failure(npm, ["node_modules", ".venv"], root, checkout) == (
        "node_modules is a link to the project folder, which setup commands can only read: "
        "copy it instead of linking it, or install it in the worktree"
    )
    both = (
        "sh: 1: cannot create deps/x: Read-only file system\n"
        "OSError: [Errno 30] Read-only file system: '.venv/lib'"
    )
    assert str(failure(both, ["deps", ".venv"], root, checkout)).startswith(
        "deps and .venv are links to the project folder"
    )
    elsewhere = "sh: 1: cannot create /home/me/planted: Read-only file system"
    assert "couldn't write outside the worktree" in str(
        failure(elsewhere, ["deps"], root, checkout)
    )
    assert failure("boom", ["deps"], root, checkout) is None
    namespaces = "bwrap: No permissions to create a new namespace"
    assert "bubblewrap couldn't start" in str(failure(namespaces, [], root, checkout))


def bubblewrap_cannot_start() -> str | None:
    """Why bubblewrap can't make the namespaces setup commands run in, or None."""
    from gofer.core import credential_mask

    reason = credential_mask.unavailable_reason()
    if reason:
        return reason
    started = subprocess.run(
        ["bwrap", "--die-with-parent", "--unshare-pid", "--ro-bind", "/", "/", "true"],
        capture_output=True,
        text=True,
        check=False,
    )
    return None if started.returncode == 0 else started.stderr.strip()[:300] or "it failed"


@linux_only
@pytest.mark.usefixtures("credential_guards")
def test_setup_commands_really_write_only_the_new_worktree(tmp_path: Path) -> None:
    if reason := bubblewrap_cannot_start():
        pytest.skip(f"bubblewrap can't make user namespaces here: {reason}")
    root = project(tmp_path, None)
    checkout = worktree(root, tmp_path)
    data = tmp_path / "data"
    outside = root / "outside.txt"
    git_file = (checkout / ".git").read_text()
    # Writes inside the worktree and the temp folder work; the project folder is read-only.
    steps = worktree_setup.apply(
        setup_settings(
            'echo ok > inside.txt && echo ok > "$TMPDIR/probe" && echo TEMP-OK',
            'echo x > "$RATICODE_PROJECT_ROOT/outside.txt"',
            link=("deps",),
        ),
        root,
        checkout,
        data_dir=data,
    )
    [link, inside, project_write] = steps
    assert link["ok"] and inside["ok"], steps
    assert (checkout / "inside.txt").read_text() == "ok\n"
    assert "TEMP-OK" in inside["output"]
    assert project_write["ok"] is False
    assert "Read-only file system" in project_write["output"], project_write
    assert "couldn't write outside the worktree" in project_write["detail"]
    assert not outside.exists()
    # A linked folder's target in the project folder stays read-only, named in the result.
    [_, through_link] = worktree_setup.apply(
        setup_settings("echo x > deps/probe", link=("deps",)), root, checkout, data_dir=data
    )
    assert through_link["ok"] is False
    assert "deps is a link to the project folder" in through_link["detail"], through_link
    assert not (root / "deps" / "probe").exists()
    # So does the worktree's .git file.
    [dot_git] = worktree_setup.apply(setup_settings("echo x >> .git"), root, checkout)
    assert dot_git["ok"] is False, dot_git
    assert (checkout / ".git").read_text() == git_file


def test_command_output_reads_as_text_whatever_its_line_endings_and_bytes(tmp_path: Path) -> None:
    step = worktree_setup._run_command(
        python(
            "import sys; out = sys.stdout.buffer; out.write(b'one\\r\\ntwo\\rthree \\xff\\n'); "
            "out.write('caf\\u00e9'.encode()); out.flush()"
        ),
        tmp_path,
        dict(os.environ),
        time.monotonic() + 60,
        None,
    )
    assert step["ok"]
    assert step["output"] == "one\ntwo\nthree \ufffd\ncafé"


def test_a_wrapped_setup_command_longer_than_one_argument_still_starts(tmp_path: Path) -> None:
    """A write-limited setup command and the emulator lane are bubblewrap commands with
    a mount per hidden file. Given as a list they start as their own program, with no
    ``sh -c`` taking the whole command as one argument, which Linux caps at 128 KiB."""
    filler = [f"--ro-bind-try=/home/user/.config/app-{index}/entry" for index in range(4_000)]
    argv = ["/bin/sh", "-c", 'echo "args=$#"', "sh", *filler]
    assert len(shlex.join(argv)) > 128 * 1024

    deadline = time.monotonic() + 30
    step = worktree_setup._run_command(argv, tmp_path, dict(os.environ), deadline, None)

    assert step["ok"], step
    assert f"args={len(filler)}" in step["output"]
    assert step["command"] == shlex.join(argv)
    # A string still runs through the shell, as an approved setup line is written.
    line = worktree_setup._run_command(
        "echo one && echo two", tmp_path, dict(os.environ), time.monotonic() + 30, None
    )
    assert line["ok"] and "one\ntwo" in line["output"], line
