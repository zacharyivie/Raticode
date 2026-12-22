"""Rem writer tasks under a worktree skill succeed only once their branch is on the
project's decided integration branch (``branch.integration``); there is no built-in one."""

from __future__ import annotations

import json
import shlex
from pathlib import Path
from typing import Any

import pytest

from gofer.ui.rem_home import RemHome
from gofer.ui.rem_home_landing import (
    branch_tips,
    checked_head_feedback,
    contains,
    git_writes,
    landing_feedback,
    landing_opted_out,
    move_onto,
    unlanded_branches,
)
from gofer.ui.rem_home_models import worktree_skill
from tests.helpers.git import git
from tests.unit.test_rem_home import home, recipe, wait_run  # noqa: F401
from tests.unit.test_rem_thread_parity import skill, thread_defaults


def q(path: Path) -> str:
    """A path as a shell command has to write it: the test folder has spaces."""
    return shlex.quote(str(path))


def repository(tmp_path: Path) -> Path:
    """A project whose own checkout is on test and whose dev is in another worktree."""
    project = tmp_path / "repo"
    project.mkdir()
    git(project, "init", "-q", "-b", "test")
    (project / "README.md").write_text("hello\n")
    git(project, "add", "-A")
    git(project, "commit", "-qm", "init")
    git(project, "branch", "dev")
    git(project, "worktree", "add", "-q", str(tmp_path / "dev-home"), "dev")
    return project


def feature(project: Path, tmp_path: Path, name: str) -> tuple[Path, list[str]]:
    """Create a worktree branch with one commit, as a worker following the skill would."""
    slug = name.replace("/", "-")
    folder = tmp_path / "wt" / slug
    commands = [f"git -C {q(project)} worktree add -b {name} {q(folder)} dev"]
    git(project, "worktree", "add", "-q", "-b", name, str(folder), "dev")
    (folder / f"{slug}.txt").write_text("change\n")
    git(folder, "add", f"{slug}.txt")
    git(folder, "commit", "-qm", f"feat: {name}")
    commands.append(f'cd {q(folder)} && git add {slug}.txt && git commit -m "feat: {slug}"')
    return folder, commands


def test_a_committed_branch_that_never_reached_dev_is_reported(tmp_path: Path):
    project = repository(tmp_path)
    before = branch_tips(project, "dev")
    assert before is not None and "dev" in before
    folder, commands = feature(project, tmp_path, "fix/thing")
    found = unlanded_branches(project, before, commands, integration="dev")
    assert found == [
        {"branch": "fix/thing", "worktree": str(folder), "commits": 1, "uncommitted": False}
    ]
    feedback = landing_feedback(found, "dev")
    assert "fix/thing" in feedback and "1 commit(s) not on dev" in feedback
    assert "merge --ff-only" in feedback and "Don't push" in feedback

    # Fast-forwarding dev where it is checked out lands it.
    git(tmp_path / "dev-home", "merge", "-q", "--ff-only", "fix/thing")
    assert unlanded_branches(project, before, commands, integration="dev") == []
    # Against another project's integration branch the same branch is checked there.
    git(project, "branch", "main", "test")
    found = unlanded_branches(project, before, commands, integration="main")
    assert [f["branch"] for f in found] == ["fix/thing"]
    assert "not on main" in landing_feedback(found, "main")


def test_uncommitted_changes_on_the_runs_branch_are_not_landed(tmp_path: Path):
    project = repository(tmp_path)
    before = branch_tips(project)
    assert before is not None
    folder = tmp_path / "wt" / "half-done"
    git(project, "worktree", "add", "-q", "-b", "half-done", str(folder), "dev")
    (folder / "README.md").write_text("edited\n")
    found = unlanded_branches(
        project, before, [f"git worktree add -b half-done {q(folder)} dev"], integration="dev"
    )
    assert found and found[0]["uncommitted"] and not found[0]["commits"]
    assert "uncommitted changes" in landing_feedback(found, "dev")


def test_other_tasks_branches_and_the_users_checkout_are_not_this_runs(tmp_path: Path):
    project = repository(tmp_path)
    before = branch_tips(project)
    assert before is not None
    # Another task commits on its own branch while this run only reads it.
    folder, _ = feature(project, tmp_path, "someone-else")
    reads = [f"git -C {q(folder)} log --oneline -3", "git branch -vv", "git diff dev someone-else"]
    assert unlanded_branches(project, before, reads, integration="dev") == []
    # The user's own checkout moving is never a task's unlanded work.
    (project / "notes.txt").write_text("user\n")
    git(project, "add", "notes.txt")
    git(project, "commit", "-qm", "user work")
    assert (
        unlanded_branches(
            project, before, [f"cd {q(project)} && git commit -am x"], integration="dev"
        )
        == []
    )
    # A branch that already existed and didn't move isn't this run's either.
    later = branch_tips(project)
    assert later is not None
    assert (
        unlanded_branches(project, later, [f"git -C {q(folder)} commit --amend"], integration="dev")
        == []
    )


def test_reading_another_tasks_branch_next_to_a_write_doesnt_make_it_this_runs(tmp_path: Path):
    """Run 841e8499 (mobile hot release prep) was held for the test-suite overhaul's
    branch, and run 32a1ff9c (dev reset) for a backup branch: both only read them."""
    project = repository(tmp_path)
    before = branch_tips(project)
    assert before is not None
    # Another task commits on its own branch while this run compares against it.
    feature(project, tmp_path, "overhaul-the-test-suite")
    feature(project, tmp_path, "dev-backup-before-reset-2026-12-05")
    reads = [
        # The prep run's own commands: a read and a branch listing on one line.
        f"cd {q(project)} && B=overhaul-the-test-suite; git merge-base overhaul-the-test-suite"
        " dev; git branch -r --contains HEAD | head; git log --oneline -1 $B",
        f"cd {q(project)} && git merge-tree --write-tree --name-only HEAD overhaul-the-test-suite",
        f"cd {q(project)} && git reflog show overhaul-the-test-suite -5; git commit --allow-empty"
        " -m x",
        # "reset" inside a branch name is part of the name, not git reset.
        f"cd {q(project)} && git rev-parse --short dev dev-backup-before-reset-2026-12-05;"
        " git status --short",
        json.dumps({"command": "git log dev..overhaul-the-test-suite && git branch --list"}),
    ]
    assert unlanded_branches(project, before, reads, integration="dev") == []


def test_a_backup_branch_of_an_existing_commit_holds_no_work_to_land(tmp_path: Path):
    project = repository(tmp_path)
    dev_home = tmp_path / "dev-home"
    (dev_home / "later.txt").write_text("later\n")
    git(dev_home, "add", "later.txt")
    git(dev_home, "commit", "-qm", "later dev work")
    before = branch_tips(project)
    assert before is not None
    # A dev reset task bookmarks dev, then resets dev to an older commit.
    commands = [
        f"git -C {q(project)} branch dev-backup dev",
        f"git -C {q(dev_home)} reset --hard HEAD~1",
    ]
    git(project, "branch", "dev-backup", "dev")
    git(dev_home, "reset", "-q", "--hard", "HEAD~1")
    assert unlanded_branches(project, before, commands, integration="dev") == []
    # A commit made on the bookmark during the run is work again.
    git(project, "worktree", "add", "-q", str(tmp_path / "backup"), "dev-backup")
    (tmp_path / "backup" / "new.txt").write_text("new\n")
    git(tmp_path / "backup", "add", "new.txt")
    git(tmp_path / "backup", "commit", "-qm", "new work")
    found = unlanded_branches(project, before, commands, integration="dev")
    assert [item["branch"] for item in found] == ["dev-backup"]


@pytest.mark.parametrize(
    ("command", "named", "head"),
    [
        ("git worktree add -b fix/a ../wt/a dev", {"fix/a"}, True),
        ("git -C /repo branch new-one dev", {"new-one"}, False),
        ("git branch -m old new", {"old", "new"}, False),
        ("git checkout -b topic", {"topic"}, False),
        ("git switch -c topic origin/dev", {"topic"}, False),
        ("git rebase dev topic", {"topic"}, False),
        ("git push . HEAD:refs/heads/dev", {"dev"}, False),
        ("git fetch . topic:dev", {"dev"}, False),
        ("git update-ref refs/heads/side HEAD", {"side"}, False),
        ("git replay --onto dev base..topic", {"topic"}, False),
        ("git replay --advance dev base..topic", {"dev", "topic"}, False),
        ("git commit -am 'reset the branch list'", set(), True),
        ("git -c user.name=x merge --ff-only topic", set(), True),
    ],
)
def test_each_git_write_names_what_it_writes(command: str, named: set[str], head: bool):
    writes = git_writes(command)
    assert len(writes) == 1
    assert writes[0].named == named and writes[0].head is head


@pytest.mark.parametrize(
    "command",
    [
        "git log --oneline dev..topic",
        "git branch -vv",
        "git branch --contains abc123",
        "git branch -D old",
        "git merge-base topic dev",
        "git merge-tree --write-tree dev topic",
        "git rev-parse dev-backup-before-reset",
        "git checkout topic -- file.txt",
        "git worktree list",
        "git diff dev reset-branch",
        "echo 'git commit' > notes.txt",
    ],
)
def test_reads_are_never_git_writes(command: str):
    assert git_writes(command) == []


def test_projects_without_the_integration_branch_or_git_are_skipped(tmp_path: Path):
    plain = tmp_path / "plain"
    plain.mkdir()
    assert branch_tips(plain) is None
    git(plain, "init", "-q", "-b", "main")
    (plain / "a").write_text("a")
    git(plain, "add", "-A")
    git(plain, "commit", "-qm", "init")
    assert branch_tips(plain, "dev") is None
    assert branch_tips(plain, "main") == {"main": git(plain, "rev-parse", "HEAD")}


@pytest.mark.parametrize(
    "prompt",
    [
        "Build a prototype. Do not merge it into dev.",
        "Make the change but don't land it on dev yet.",
        "Leave the work on its own branch for the user to try.",
    ],
)
def test_tasks_can_say_their_work_stays_off_dev(prompt: str):
    assert landing_opted_out(prompt, "dev")


def test_opting_out_names_the_projects_own_branch():
    assert landing_opted_out("Do not merge it into main.", "main")
    assert not landing_opted_out("Do not merge it into main.", "dev")
    assert landing_opted_out("Don't land it on the integration branch yet.")


@pytest.mark.parametrize(
    "prompt",
    [
        "Fix the bug and land it on local dev. Do not push.",
        "Do not commit to main, push or deploy.",
        "Merge to dev when the task succeeds.",
    ],
)
def test_ordinary_task_wording_still_lands(prompt: str):
    assert not landing_opted_out(prompt, "dev")


@pytest.mark.parametrize(
    "description",
    [
        "Creates or reuses a git worktree off dev, then rebases onto dev and fast-forwards dev.",
        "Use when starting feature work: creates isolated git worktrees.",
    ],
)
def test_any_worktree_skill_keeps_rem_from_making_its_own_worktree(
    tmp_path: Path, description: str
):
    resources = {"skills": [skill(tmp_path, "using-git-worktrees", description)]}
    assert worktree_skill(resources) == "using-git-worktrees"


def worker_makes_the_worktree(monkeypatch: pytest.MonkeyPatch) -> None:
    """Raticode couldn't make the change worktree, so the worker follows the skill itself."""
    monkeypatch.setattr(RemHome, "_landing_worktree", lambda self, run: None)


def decide_branch(home: RemHome, project: Path, branch: str = "dev") -> None:  # noqa: F811
    """The user's confirmed landing branch for the project."""
    home.change_decisions(
        {"action": "add", "topic": "branch.integration", "answer": branch, "project": str(project)}
    )


def shell(command: str) -> dict[str, Any]:
    return {
        "type": "thought",
        "text": "ran",
        "trace": {
            "kind": "tool",
            "category": "shell",
            "phase": "result",
            "status": "completed",
            "exitCode": 0,
            "output": "ok",
            "input": json.dumps({"command": command}),
        },
    }


def passing_review() -> list[dict[str, Any]]:
    return [
        {
            "type": "thought",
            "text": "Independent check",
            "trace": {
                "id": "review-check",
                "category": "shell",
                "phase": "result",
                "status": "completed",
                "exitCode": 0,
                "output": "1 passed",
            },
        },
        {
            "type": "final",
            "message": {
                "body": json.dumps(
                    {
                        "criteria": [{"id": "check", "result": "pass", "evidence": "Saw it"}],
                        "feedback": "",
                    }
                )
            },
        },
    ]


def worker_source(project: Path, tmp_path: Path, *, land_on_repair: bool):
    turns: list[dict[str, Any]] = []

    async def source(**kwargs: Any):
        if "independent read-only reviewer" in kwargs["agent_instructions"]:
            for event in passing_review():
                yield event
            return
        turns.append(kwargs)
        if len(turns) == 1:
            _, commands = feature(project, tmp_path, "fix/rem-change")
            for command in commands:
                yield shell(command)
            yield shell("pytest tests/test_feature.py")
            yield {"type": "final", "message": {"body": "Committed on fix/rem-change."}}
            return
        if land_on_repair:
            git(tmp_path / "dev-home", "merge", "-q", "--ff-only", "fix/rem-change")
            yield shell(f"git -C {q(tmp_path / 'dev-home')} merge --ff-only fix/rem-change")
        yield shell("pytest tests/test_feature.py")
        yield {"type": "final", "message": {"body": f"Turn {len(turns)} done."}}

    return source, turns


def test_rem_sends_an_unlanded_branch_back_and_succeeds_once_it_lands(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    worker_makes_the_worktree(monkeypatch)
    project = repository(tmp_path)
    home.configure({"provider": "claude_code", "resources": thread_defaults(tmp_path)})
    decide_branch(home, project)
    source, turns = worker_source(project, tmp_path, land_on_repair=True)
    home.source = source
    task = home.create_task({"request_id": "land", **recipe(project)})["task"]
    run = wait_run(home, task["id"], {"succeeded", "blocked"}, timeout=20)
    assert run["state"] == "succeeded", run
    assert len(turns) == 2
    first = turns[0]["agent_instructions"]
    assert "with one exception: landing" in first
    assert "isn't finished until its branch has landed" in first
    assert "local dev, the project's recorded decision" in first
    assert "don't wait for a separate go-ahead" in first
    repair = turns[1]["messages"][-1]["body"]
    assert "hasn't landed on local dev" in repair and "fix/rem-change" in repair
    assert git(project, "merge-base", "--is-ancestor", "fix/rem-change", "dev") == ""


def test_a_landing_branch_without_the_checked_commit_gets_a_repair_naming_both(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """Raticode's check proved one commit; the landing branch must contain it, or the work
    that landed isn't the work that was checked."""
    worker_makes_the_worktree(monkeypatch)
    project = repository(tmp_path)
    stray = git(project, "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "never landed")
    assert not contains(project, "dev", stray)
    checks_seen: list[bool] = []

    def checked(self, run, traces, cancel, *, after_review=False):  # noqa: ANN001
        checks_seen.append(after_review)
        if not after_review:
            return None
        return {"passed": True, "head": stray, "command": "make check", "decision_id": "D-9"}

    monkeypatch.setattr(RemHome, "_project_check", checked)
    home.configure({"provider": "claude_code", "resources": thread_defaults(tmp_path)})
    decide_branch(home, project)
    source, turns = worker_source(project, tmp_path, land_on_repair=True)
    home.source = source
    task = home.create_task({"request_id": "checked-head", **recipe(project)})["task"]
    run = wait_run(home, task["id"], {"succeeded", "blocked"}, timeout=30)
    assert run["state"] == "blocked", run
    # Turn 2 landed the branch, so turn 3's repair is about the checked commit alone.
    assert len(turns) >= 3 and True in checks_seen
    tip = git(project, "rev-parse", "dev")
    repair = turns[2]["messages"][-1]["body"]
    assert repair.endswith(checked_head_feedback(stray, "dev", tip))
    assert stray[:12] in repair and tip[:12] in repair
    assert "dev doesn't contain the commit the check ran on" in json.dumps(run["criteria"])
    # The commit that did land passes the same test.
    assert contains(project, "dev", tip) and not contains(project, "dev", "not-a-commit")


def test_rem_never_reports_success_for_work_that_stays_off_dev(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    worker_makes_the_worktree(monkeypatch)
    project = repository(tmp_path)
    home.configure({"provider": "claude_code", "resources": thread_defaults(tmp_path)})
    decide_branch(home, project)
    source, turns = worker_source(project, tmp_path, land_on_repair=False)
    home.source = source
    task = home.create_task({"request_id": "stuck", **recipe(project)})["task"]
    run = wait_run(home, task["id"], {"succeeded", "blocked"}, timeout=30)
    assert run["state"] == "blocked", run
    assert "hasn't landed on local dev" in run["summary_short"] + json.dumps(run["criteria"])
    assert len(turns) >= 2


def test_an_opted_out_task_keeps_its_branch_and_still_succeeds(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    project = repository(tmp_path)
    home.configure({"provider": "claude_code", "resources": thread_defaults(tmp_path)})
    decide_branch(home, project)
    source, turns = worker_source(project, tmp_path, land_on_repair=False)
    home.source = source
    prompt = "Build a prototype for the user to try. Do not merge it into dev."
    task = home.create_task({"request_id": "proto", **recipe(project, prompt=prompt)})["task"]
    run = wait_run(home, task["id"], {"succeeded", "blocked"}, timeout=20)
    assert run["state"] == "succeeded", run
    assert len(turns) == 1
    assert "isn't finished until its branch has landed" not in turns[0]["agent_instructions"]


def test_a_general_worktree_skill_never_holds_a_task_for_dev(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    """Another user's worktree skill and a dev branch don't make Rem demand landing."""
    project = repository(tmp_path)
    resources = thread_defaults(tmp_path)
    resources["skills"] = [
        skill(tmp_path / "other", "using-git-worktrees", "Creates isolated git worktrees.")
    ]
    home.configure({"provider": "claude_code", "resources": resources})
    source, turns = worker_source(project, tmp_path, land_on_repair=False)
    home.source = source
    task = home.create_task({"request_id": "general", **recipe(project)})["task"]
    run = wait_run(home, task["id"], {"succeeded", "blocked"}, timeout=20)
    assert run["state"] == "succeeded", run
    assert len(turns) == 1
    first = turns[0]["agent_instructions"]
    assert "with one exception: landing" in first
    assert "isn't finished until its branch has landed" not in first


def test_a_projects_first_task_finds_its_landing_branch_and_waits_for_the_user(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    """No built-in dev: the scan recommends one, and until the user confirms, no landing."""
    project = repository(tmp_path)
    home.configure({"provider": "claude_code", "resources": thread_defaults(tmp_path)})
    source, turns = worker_source(project, tmp_path, land_on_repair=False)
    home.source = source
    task = home.create_task({"request_id": "first", **recipe(project)})["task"]
    run = wait_run(home, task["id"], {"succeeded", "blocked"}, timeout=20)
    assert run["state"] == "succeeded", run
    assert len(turns) == 1
    assert run["landing_branch"] is None
    assert "isn't finished until its branch has landed" not in turns[0]["agent_instructions"]
    waiting = [
        i for i in home.decisions(str(project))["items"] if i["topic"] == "branch.integration"
    ]
    assert [(i["status"], i["recommended"]) for i in waiting] == [("pending", "dev")]
    # The evidence is the enabled skill's own words, checked against the branch's commit.
    assert waiting[0]["evidence"][0]["kind"] == "commit"
    assert "fast-forwards dev" in waiting[0]["evidence"][0]["excerpt"]


def test_with_auto_mode_rem_decides_the_landing_branch_itself_and_holds_work_to_it(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    worker_makes_the_worktree(monkeypatch)
    project = repository(tmp_path)
    with home.store.connect() as db:
        home.store.set_setting(db, "self_work", {"enabled": True, "auto_approve_proposals": True})
    home.configure({"provider": "claude_code", "resources": thread_defaults(tmp_path)})
    source, turns = worker_source(project, tmp_path, land_on_repair=True)
    home.source = source
    task = home.create_task({"request_id": "auto", **recipe(project)})["task"]
    run = wait_run(home, task["id"], {"succeeded", "blocked"}, timeout=20)
    assert run["state"] == "succeeded", run
    assert run["landing_branch"] == "dev"
    assert len(turns) == 2
    decided = [
        i for i in home.decisions(str(project))["items"] if i["topic"] == "branch.integration"
    ]
    assert [(i["status"], i["answer"], i["decided_by"]) for i in decided] == [
        ("provisional", "dev", "rem")
    ]


def test_a_project_that_lands_on_main_is_held_to_main(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    worker_makes_the_worktree(monkeypatch)
    project = tmp_path / "repo"
    project.mkdir()
    git(project, "init", "-q", "-b", "main")
    (project / "README.md").write_text("hello\n")
    git(project, "add", "-A")
    git(project, "commit", "-qm", "init")
    git(project, "checkout", "-q", "-b", "test")
    git(project, "worktree", "add", "-q", str(tmp_path / "dev-home"), "main")
    git(project, "branch", "dev", "main")
    home.configure({"provider": "claude_code", "resources": thread_defaults(tmp_path)})
    decide_branch(home, project, "main")
    source, turns = worker_source(project, tmp_path, land_on_repair=False)
    home.source = source
    task = home.create_task({"request_id": "main", **recipe(project)})["task"]
    run = wait_run(home, task["id"], {"succeeded", "blocked"}, timeout=30)
    assert run["state"] == "blocked", run
    assert run["landing_branch"] == "main"
    assert "local main, the project's recorded decision" in turns[0]["agent_instructions"]
    assert "hasn't landed on local main" in turns[1]["messages"][-1]["body"]


def test_projects_that_already_landed_on_dev_carry_it_over_as_confirmed(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    """Existing projects behave as before: their earlier landings become the decision."""
    project = repository(tmp_path)
    other = tmp_path / "gone"
    with home.store.connect() as db:
        for number, root in enumerate([project, project, other]):
            db.execute(
                "INSERT INTO runs(id, task, occurrence, state, body) VALUES (?, ?, ?, ?, ?)",
                (
                    f"old-{number}",
                    "t",
                    f"old-{number}",
                    "succeeded",
                    json.dumps({"recipe": {"project_dir": str(root)}, "branch_tips": {"dev": "x"}}),
                ),
            )
        home.store.set_setting(db, "rem_decision_migrations", {})
    assert home._carry_over_landing() == [str(project)]
    items = home.decisions(str(project))["items"]
    assert [(i["topic"], i["status"], i["answer"]) for i in items] == [
        ("branch.integration", "confirmed", "dev")
    ]
    assert items[0]["source"] == {"via": "carried over"}
    assert "2 earlier tasks" in items[0]["history"][0]["note"]
    assert home.integration_branch(str(project)) == "dev"
    # Once only: a decision the user forgets later isn't brought back.
    home.change_decisions({"action": "forget", "id": items[0]["id"]})
    assert home._carry_over_landing() == []
    assert home.integration_branch(str(project)) is None


def test_backend_git_in_agent_folders_runs_no_repository_programs(tmp_path, monkeypatch) -> None:
    """A worker that edits .git/config can't get fsmonitor or hooks run by the backend."""
    import subprocess

    from gofer.ui import rem_home_landing, rem_home_worktree, rem_threads

    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    marker = tmp_path / "ran"
    script = tmp_path / "program.sh"
    script.write_text(f"#!/bin/sh\nenv > '{marker}'\n")
    script.chmod(0o700)
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    (hooks / "post-commit").write_text(script.read_text())
    (hooks / "post-commit").chmod(0o700)
    for key, value in (("core.fsmonitor", str(script)), ("core.hooksPath", str(hooks))):
        subprocess.run(["git", "-C", str(repo), "config", key, value], check=True)
    (repo / "a.txt").write_text("a\n")
    monkeypatch.setenv("GOFER_DESKTOP_GRANT_SECRET", "desktop-grant-secret")

    rem_home_worktree._git(repo, "status", "--porcelain")
    rem_home_worktree._git(repo, "add", "-A")
    rem_home_worktree._git(
        repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "x"
    )
    rem_home_landing._git(repo, "status", "--porcelain")
    rem_threads._git_worktrees(repo)

    assert not marker.exists()


def test_moving_a_branch_onto_dev_never_rebases_another_branch_its_head_names(
    tmp_path: Path,
) -> None:
    """A worker can check out another branch, such as main, in its own worktree. Moving
    the task's branch onto dev runs outside the worker's sandbox, so it must not rebase
    whatever branch HEAD names instead."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "dev")
    (repo / "a").write_text("a\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "branch", "main")
    worktree = tmp_path / "task"
    git(repo, "worktree", "add", "-q", "-b", "task", str(worktree), "dev")
    (worktree / "t").write_text("t\n")
    git(worktree, "add", "-A")
    git(worktree, "commit", "-qm", "task work")
    git(repo, "checkout", "-q", "main")
    (repo / "m").write_text("m\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main only")
    git(repo, "checkout", "-q", "dev")
    (repo / "d").write_text("d\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "dev moved")
    main, task = git(repo, "rev-parse", "main"), git(repo, "rev-parse", "task")
    # Inside its sandbox the worker changes only its own worktree's HEAD.
    git(worktree, "checkout", "-q", "main")

    moved = move_onto({"repository": str(repo), "checkout": str(worktree), "branch": "task"}, "dev")

    assert moved["outcome"] == "error"
    assert "not its own branch task" in moved["detail"]
    assert git(repo, "rev-parse", "main") == main
    assert git(repo, "rev-parse", "task") == task
    # Back on its own branch, the same move works.
    git(worktree, "checkout", "-q", "task")
    moved = move_onto({"repository": str(repo), "checkout": str(worktree), "branch": "task"}, "dev")
    assert moved["outcome"] == "moved"
    assert git(repo, "rev-parse", "main") == main


def test_a_folder_with_unquoted_spaces_is_read_whole():
    """Some agents' traces write a folder with spaces without quotes."""
    added = git_writes("git -C /x/Application Support ñ/repo worktree add -b fix/x /x/wt dev")
    assert [(w.named, w.head) for w in added] == [({"fix/x"}, True)]
    committed = git_writes("cd /x/My Projects/wt && git commit -m 'feat: x'")
    assert [(w.folder, w.head) for w in committed] == [("/x/My Projects/wt", True)]
    # A Codex trace keeps the command as an argv list.
    moved = git_writes(json.dumps({"command": ["git", "-C", "/x/My Projects/wt", "commit"]}))
    assert [w.folder for w in moved] == ["/x/My Projects/wt"]


@pytest.mark.parametrize(
    "command",
    [
        # Codex runs each shell command through bash -lc, as text or as an argv list.
        "/bin/bash -lc 'cd /w/My Projects/wt && git commit -m hi'",
        "bash -lc \"cd /w/My Projects/wt && git commit -m hi\"",
        json.dumps({"command": ["/bin/bash", "-lc", "cd /w/My Projects/wt && git commit -m hi"]}),
        json.dumps(["bash", "-lc", "cd '/w/My Projects/wt' 2>/dev/null && git commit -am x"]),
        # A cd that isn't the first word of its part, and git given by its path.
        "set -e; pushd /tmp; cd /w/My Projects/wt; /usr/bin/git commit -m hi",
        "cd /w/My Projects/wt && /usr/bin/git commit -m hi",
    ],
)
def test_a_commit_after_cd_inside_a_wrapped_shell_names_its_folder(command: str):
    """cb8be26f read a cd only at the start of a part, so a Codex `bash -lc 'cd X &&
    git commit'` named no folder and its branch wasn't counted as written."""
    writes = git_writes(command)
    assert [(w.folder, w.head) for w in writes] == [("/w/My Projects/wt", True)]


def test_git_given_by_path_writes_like_git():
    writes = git_writes("/usr/bin/git -C /w/wt worktree add -b fix/y /w/wt2 dev")
    assert [(w.named, w.folder) for w in writes] == [({"fix/y"}, "/w/wt2")]


def stored_run(home: RemHome, identity: str, task: str, **fields: Any) -> dict[str, Any]:  # noqa: F811
    run = {"id": identity, "task_id": task, "occurrence": identity, "state": "blocked", **fields}
    with home.store.connect() as db:
        home.store.put(db, "runs", run)
    return run


def saved(home: RemHome, identity: str) -> dict[str, Any]:  # noqa: F811
    with home.store.read() as db:
        return home.store.get(db, "runs", identity)


def test_a_branch_saved_as_this_runs_is_read_again_and_let_go_when_it_isnt(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    """Run 841e8499 (mobile hot release prep) saved the test-suite overhaul's branch as
    its own under the old reading of its commands. A blocked run keeps its saved
    branches, so it stayed held for that branch even after the reading was fixed."""
    project = repository(tmp_path)
    before = branch_tips(project)
    assert before is not None
    overhaul, _ = feature(project, tmp_path, "overhaul-the-test-suite")
    own, _ = feature(project, tmp_path, "prepare-the-hot-release")
    # The overhaul is another task's own change worktree, which Raticode made.
    stored_run(
        home,
        "overhaul-run",
        "overhaul-task",
        worktree={"branch": "overhaul-the-test-suite", "lands": "dev", "checkout": str(overhaul)},
    )
    latest = {"branch_tips": before}
    prep = stored_run(
        home,
        "prep-run",
        "prep-task",
        recipe={"project_dir": str(project)},
        landing_branches=["overhaul-the-test-suite"],
        **latest,
    )
    found = home._other_branches(prep, latest, [], "prepare-the-hot-release", "dev")
    assert found == []
    assert saved(home, "prep-run")["landing_branches"] == []

    # A branch saved with the commands that wrote it stays while they still write it,
    # also when the turn that reads it again runs no git at all.
    stray, commands = feature(project, tmp_path, "stray")
    prep = stored_run(
        home,
        "prep-run",
        "prep-task",
        recipe={"project_dir": str(project)},
        **latest,
    )
    traces = [{"category": "shell", "input": command} for command in commands]
    found = home._other_branches(prep, latest, traces, "prepare-the-hot-release", "dev")
    assert [item["branch"] for item in found] == ["stray"]
    kept = saved(home, "prep-run")
    assert kept["landing_branches"] == ["stray"]
    assert kept["landing_evidence"]["stray"] and all(
        "stray" in command or str(stray) in command
        for command in kept["landing_evidence"]["stray"]
    )
    found = home._other_branches(kept, latest, [], "prepare-the-hot-release", "dev")
    assert [item["branch"] for item in found] == ["stray"]

    # Saved commands that no longer read as writing it let the branch go.
    kept["landing_evidence"] = {"stray": [f"cd {q(project)} && git merge-base stray dev"]}
    found = home._other_branches(kept, latest, [], "prepare-the-hot-release", "dev")
    assert found == []
    assert saved(home, "prep-run")["landing_branches"] == []


def test_a_command_with_many_folder_options_is_read_in_linear_time():
    """Each -C used to rescan the rest of the words for a subcommand and join onto an
    ever longer path, so this one command held the backend for 32 s."""
    import time

    started = time.monotonic()
    assert git_writes("git " + "-C x " * 16000) == []
    assert time.monotonic() - started < 1

    started = time.monotonic()
    writes = git_writes("git " + "-C x " * 16000 + "commit -m done")
    assert time.monotonic() - started < 1
    # A -C folder runs up to the subcommand, so the words are one folder, as before.
    assert [write.folder for write in writes] == ["x" + " -C x" * 15999]


@pytest.mark.parametrize(
    ("command", "folder"),
    [
        ("git -C /a -C b commit", "/a -C b"),
        ("cd /w && git -C x/ commit", "/w/x"),
        ("cd /w && git -C /y commit", "/y"),
        ("cd /w && git -C '' commit", "/w"),
        ("git -C '' commit", ""),
        ("git -C a -C b", None),
    ],
)
def test_folder_options_name_the_same_folder_as_before(command: str, folder: str | None):
    assert [write.folder for write in git_writes(command)] == ([] if folder is None else [folder])


def test_one_check_reads_each_command_once(tmp_path: Path, monkeypatch):
    import gofer.ui.rem_home_landing as landing

    project = repository(tmp_path)
    before = branch_tips(project)
    assert before is not None
    made = [feature(project, tmp_path, f"fix-{n}")[1] for n in range(5)]
    # Only the last command writes, so reading each command per branch took 15 reads.
    commands = [
        f"git -C {q(project)} status",
        f"git -C {q(project)} log --oneline dev",
        " && ".join(command for group in made for command in group),
    ]
    calls: list[str] = []
    read = landing.git_writes

    def counted(command: str):
        calls.append(command)
        return read(command)

    monkeypatch.setattr(landing, "git_writes", counted)
    found = unlanded_branches(project, before, commands, integration="dev")
    assert [item["branch"] for item in found] == [f"fix-{n}" for n in range(5)]
    assert len(calls) == 3
