"""Which project a Rem task works in, and what happens when that project leaves the window.

The reported failure: Rem opened a subfolder of a Git repository as a project and ran a
task in it for hours. The window lists only a repository's main folder, so its next
project list left the subfolder out. The running task was stopped with "Select an
approved project for this task", and follow-ups were refused the same way.
"""

from __future__ import annotations

import subprocess
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from gofer.ui.rem_home import RemHome
from gofer.ui.rem_home_recall import RemRecall
from gofer.ui.rem_projects import ProjectOpen
from tests.unit import test_ui_server as harness
from tests.unit.test_rem_home import force_run, recipe


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path / "user"))
    root = tmp_path / "user" / "Projects" / "game"
    (root / "game3d").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    return root


@pytest.fixture
def service(repo: Path, tmp_path: Path) -> Iterator[RemHome]:
    """Rem with the server's real project check, not a stand-in that allows everything."""
    server = harness._fake_server(tmp_path / "state" / "data")

    async def source(**kwargs: Any):
        yield {"type": "final", "message": {"body": "No live provider in this test"}}

    home = RemHome(
        server.data_dir,
        source=source,
        jobs=server.chat_jobs,
        steering=server.chat_steering,
        authorize=server._authorize_rem_home,
        grant=lambda root, grant_id: server.path_grants.register(root, grant_id, persistent=True),
        start=False,
        quiet_seconds=0,
    )
    server.rem_home = home
    home._lease()
    yield home
    home.close()
    server.chat_jobs.close()
    server.chat_steering.close()
    server.generation_jobs.close()


def window_lists(service: RemHome, *roots: Path) -> None:
    """The window sends its project list, each folder with a grant of its own."""
    service.configure(
        {
            "provider": "codex",
            "projects": [
                {"root": str(root), "grantId": service.grant(root, f"window-{index}")}
                for index, root in enumerate(roots)
            ],
        }
    )


def start_task(service: RemHome, folder: Path, **patch: Any) -> tuple[str, str]:
    task = service.create_task({"request_id": "create", **recipe(folder, **patch)})["task"]
    return task["id"], task["active_run"]["id"]


def stored(service: RemHome, kind: str, identity: str) -> dict[str, Any]:
    with service.store.read() as db:
        return service.store.get(db, kind, identity)


def edit_project(service: RemHome, task_id: str, folder: Path, **extra: Any) -> None:
    service.edit_task(
        task_id,
        {
            "request_id": f"edit-{folder.name}",
            "expected_revision": stored(service, "tasks", task_id)["revision"],
            "project_dir": str(folder),
            **extra,
        },
        "edit",
    )


def follow_up_in_chat(service: RemHome, task_id: str, patch: dict[str, Any], **message: Any) -> str:
    """The user asks Rem to resume; Rem's model answers with a follow-up. Returns the reply."""
    prompts: list[str] = []

    def generate(prompt: str, _config: Any, _cancel: Any) -> dict[str, Any]:
        prompts.append(prompt)
        return {
            "reply": "I'll resume it.",
            "controls": [
                {
                    "task_id": task_id,
                    "action": "follow_up",
                    "message": "Resume and finish this task.",
                    "patch": patch,
                }
            ],
        }

    service.generate = generate
    service.submit_message(
        {"request_id": "ask", "body": "Resume. Finish up this task, please.", **message}
    )
    service._reply()
    replies = [m for m in service.store.conversation()["messages"] if m["id"] == "reply-ask"]
    return str(replies[0]["body"])


def test_a_running_task_in_a_subfolder_survives_the_window_listing_only_its_repository(
    service: RemHome, repo: Path
):
    folder = repo / "game3d"
    window_lists(service, repo)
    service.open_projects([ProjectOpen(path=str(folder))])
    _, run_id = start_task(service, folder)
    # The window lists the folder Rem opened, then folds it into its repository.
    window_lists(service, folder, repo)
    window_lists(service, repo)
    assert [p["root"] for p in service._current_config()["projects"]] == [str(repo)]

    force_run(service, run_id, state="executing")
    done = threading.Event()
    worker = threading.Thread(target=done.wait, daemon=True)
    worker.start()
    service.workers[run_id] = (worker, threading.Event())
    try:
        service.tick()
    finally:
        done.set()
        worker.join()
        service.workers.pop(run_id, None)
    run = stored(service, "runs", run_id)
    assert (run["state"], run.get("stop_reason")) == ("executing", None)


@pytest.mark.parametrize("names_project", [False, True])
def test_a_follow_up_resumes_a_subfolder_task_whatever_the_model_patches(
    service: RemHome, repo: Path, names_project: bool
):
    """One chat model leaves the project out of its patch and another names it."""
    folder = repo / "game3d"
    window_lists(service, folder, repo)
    task_id, run_id = start_task(service, folder)
    force_run(service, run_id, state="blocked")
    window_lists(service, repo)
    reply = follow_up_in_chat(service, task_id, {"project_dir": str(repo)} if names_project else {})
    assert "couldn't apply" not in reply
    run = stored(service, "runs", run_id)
    assert run["state"] == "queued"
    assert run["recipe"]["project_dir"] == str(repo if names_project else folder)


def test_a_follow_up_that_names_an_open_project_replaces_a_closed_one(service: RemHome, repo: Path):
    """The saved folder was checked first, so naming the right project never helped."""
    closed = repo.parent / "closed"
    closed.mkdir()
    window_lists(service, closed, repo)
    task_id, run_id = start_task(service, closed)
    old_thread = stored(service, "runs", run_id)["thread_id"]
    force_run(service, run_id, state="blocked")
    window_lists(service, repo)
    reply = follow_up_in_chat(service, task_id, {"project_dir": str(repo)})
    assert "couldn't apply" not in reply
    run = stored(service, "runs", run_id)
    assert (run["state"], run["recipe"]["project_dir"]) == ("queued", str(repo))
    assert run["thread_id"] != old_thread, "work in another folder gets a thread there"
    assert stored(service, "tasks", task_id)["project_dir"] == str(repo)


def test_a_follow_up_uses_the_project_picked_in_the_task_settings(service: RemHome, repo: Path):
    """The stopped run kept its old project although the task's settings showed the new one."""
    closed = repo.parent / "closed"
    closed.mkdir()
    window_lists(service, closed, repo)
    task_id, run_id = start_task(service, closed)
    force_run(service, run_id, state="blocked", worktree={"root": str(closed / "wt")})
    window_lists(service, repo)
    edit_project(service, task_id, repo)
    reply = follow_up_in_chat(service, task_id, {})
    assert "couldn't apply" not in reply
    run = stored(service, "runs", run_id)
    assert (run["state"], run["recipe"]["project_dir"]) == ("queued", str(repo))
    assert not run.get("worktree"), "the old project's worktree isn't used for the new one"


def test_a_follow_up_keeps_a_project_that_was_not_edited(service: RemHome, repo: Path):
    """A one-off project from an earlier follow-up isn't mistaken for an older setting."""
    other = repo.parent / "other"
    other.mkdir()
    window_lists(service, other, repo)
    daily = {"kind": "daily", "local_time": "09:00", "timezone": "UTC"}
    task = service.create_task({"request_id": "create", **recipe(repo, schedule=daily)})["task"]
    run_id = service.edit_task(task["id"], {"request_id": "run"}, "run")["run"]["id"]
    force_run(service, run_id, state="blocked")
    for turn, patch in enumerate(({"project_dir": str(other)}, {})):
        run = stored(service, "runs", run_id)
        service.instruct(
            run["thread_id"], {"request_id": f"f-{turn}", "body": "Go on"}, recipe_patch=patch
        )
        force_run(service, run_id, state="blocked")
        assert stored(service, "runs", run_id)["recipe"]["project_dir"] == str(other)
    assert stored(service, "tasks", task["id"])["project_dir"] == str(repo)


def test_an_edit_for_future_runs_leaves_this_run_in_its_project(service: RemHome, repo: Path):
    other = repo.parent / "other"
    other.mkdir()
    window_lists(service, other, repo)
    task_id, run_id = start_task(service, repo)
    edit_project(service, task_id, other, apply_to="future")
    force_run(service, run_id, state="blocked")
    thread = stored(service, "runs", run_id)["thread_id"]
    service.instruct(thread, {"request_id": "go", "body": "Go on"})
    assert stored(service, "runs", run_id)["recipe"]["project_dir"] == str(repo)


def test_resume_uses_the_project_picked_while_the_task_was_paused(service: RemHome, repo: Path):
    closed = repo.parent / "closed"
    closed.mkdir()
    window_lists(service, closed, repo)
    task_id, run_id = start_task(service, closed)
    force_run(service, run_id, state="paused", paused={"resume": "review"})
    window_lists(service, repo)
    edit_project(service, task_id, repo)
    service.resume_run(run_id, {"request_id": "resume"})
    run = stored(service, "runs", run_id)
    assert (run["state"], run["recipe"]["project_dir"]) == ("queued", str(repo))
    assert not run.get("resume_review"), "the reviewed result was in the old project"


def test_moving_within_one_repository_keeps_the_runs_worktree(service: RemHome, repo: Path):
    window_lists(service, repo)
    task_id, run_id = start_task(service, repo / "game3d")
    worktree = {"root": str(repo / ".worktrees" / "x"), "repository": str(repo)}
    force_run(service, run_id, state="blocked", worktree=worktree)
    follow_up_in_chat(service, task_id, {"project_dir": str(repo)})
    assert stored(service, "runs", run_id)["worktree"] == worktree


def test_rem_can_read_the_task_message_the_user_replied_to(service: RemHome, repo: Path):
    """Rem said it couldn't see the message: the same exact-folder match had hidden it."""
    folder = repo / "game3d"
    window_lists(service, folder, repo)
    _, run_id = start_task(service, folder)
    with service.store.connect() as db:
        run = service.store.get(db, "runs", run_id)
        service.store.message(db, "It stopped.", identity="update", work=service.store.work(run))
    window_lists(service, repo)
    recall = RemRecall(service.store, service._current_config())
    assert recall.referenced("update", "resume")["body"] == "It stopped."
    window_lists(service)
    recall = RemRecall(service.store, service._current_config())
    assert recall.referenced("update", "resume") == {"id": "update", "unavailable": True}


def test_a_subfolder_of_a_listed_repository_stops_being_reported_to_the_window(
    service: RemHome, repo: Path
):
    """The window folds it away, so reporting it again on every poll never ended."""
    window_lists(service, repo)
    own = repo / "vendor"
    own.mkdir()
    subprocess.run(["git", "init", "-q", str(own)], check=True)
    service.open_projects([ProjectOpen(path=str(repo / "game3d")), ProjectOpen(path=str(own))])
    window_lists(service, repo)
    # A repository of its own is still the window's to list.
    assert [p["root"] for p in service.pending_projects()] == [str(own)]


def test_a_refused_project_names_the_folder_and_why(service: RemHome, repo: Path):
    closed = repo.parent / "closed"
    closed.mkdir()
    window_lists(service, closed, repo)
    task_id, run_id = start_task(service, closed)
    force_run(service, run_id, state="blocked")
    window_lists(service, repo)
    reply = follow_up_in_chat(service, task_id, {})
    assert f"This task's project folder isn't open in Raticode: {closed}. " in reply
    assert "choose another project for the task. Everything else" in reply
    assert stored(service, "runs", run_id)["state"] == "blocked"


def test_folders_inside_an_open_project_are_still_checked(repo: Path, tmp_path: Path):
    from gofer.ui.rem_projects import task_folder_problem, within_open_project

    data_dir = tmp_path / "state" / "data"
    home = tmp_path / "user"

    def problem(folder: Path | str, *roots: Path) -> str:
        found = task_folder_problem(str(folder), [str(r) for r in roots], data_dir=data_dir)
        return found or ""

    assert problem(repo / "game3d", repo) == ""
    assert "no longer exists" in problem(repo / "gone", repo)
    outside = tmp_path / "outside"
    outside.mkdir()
    (repo / "link").symlink_to(outside)
    assert "a link, not a real folder" in problem(repo / "link", repo)
    # The same name start isn't the same folder, and ".." can't lead out.
    twin = repo.parent / "game-old"
    twin.mkdir()
    assert "isn't open" in problem(twin, repo)
    assert not within_open_project(f"{repo}/../game-old", [str(repo)])
    # Git's own folder is inside the project but isn't project files: a task working there
    # could change the branches and records Git keeps, outside every check of its diff.
    for inside in (".git", ".git/hooks", ".git/worktrees/other"):
        (repo / inside).mkdir(parents=True, exist_ok=True)
        assert ".git folder" in problem(repo / inside, repo)
    # A parent folder that is open doesn't open the credential folders in it.
    (home / ".ssh").mkdir()
    assert "credentials" in problem(home / ".ssh", home)
