"""Where finished work lands, whether Raticode lands it, and what Rem says about it.

The landing settings (rem_landing) turn automatic landing off for every project or one,
and set a default landing branch; a project's own branch is its landing branch decision.
A task can name its own branch or keep its work on its branch. Rem's chat sees the
settings and can change them when the user asks, and a finished task's update is told
what Raticode did with the branch after the review.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from gofer.cli.commands.rem_api import _landing
from gofer.ui import rem_decisions as decision_book
from gofer.ui import rem_landing as landing
from gofer.ui.rem_home import REPLY_RULES, TASK_UPDATE_RULES, RemHome, workflow_answer_only
from gofer.ui.rem_home_models import Decision, Recipe, worktree_skill
from tests.unit.test_rem_change_worktree import (
    change_source,
    prepare,
    project_repository,
)
from tests.unit.test_rem_decision_edits import chat
from tests.unit.test_rem_home import home, recipe, wait_run  # noqa: F401
from tests.unit.test_rem_home_landing import git
from tests.unit.test_rem_routine_update import finished


def in_force(home: RemHome, project: Path) -> dict[str, Any] | None:  # noqa: F811
    with home.store.read() as db:
        book = decision_book.read(db, home.store)
    return decision_book.in_force(book, str(project.resolve()), "branch.integration")


def test_settings_default_to_landing_with_no_branch_and_a_project_branch_is_its_decision(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    project = project_repository(tmp_path)
    home.configure({"projects": [{"root": str(project)}]})
    shown = home.landing()
    assert (shown["automatic"], shown["branch"]) == (True, "")
    (item,) = shown["projects"]
    assert (item["branch"], item["branch_from"], item["automatic"]) == ("", "", True)
    # A project's branch set here is the user's landing branch decision.
    changed = home.change_landing({"project": str(project), "branch": "dev"})
    assert changed["said"] == "Landing settings changed: Landing branch in repo: none → dev."
    decided = in_force(home, project)
    assert decided is not None and decided["answer"] == "dev"
    assert decided["decided_by"] == "user" and decided["status"] == "confirmed"
    assert changed["projects"][0]["decision_id"] == decided["id"]
    # Editing the decision shows here too: the two never disagree.
    home.change_decisions({"action": "change", "id": decided["id"], "answer": "test"})
    assert home.landing()["projects"][0]["branch"] == "test"
    # Off for every project, then on again for this one, then back to the default.
    home.change_landing({"automatic": False})
    assert home.landing()["projects"][0]["automatic"] is False
    said = home.change_landing({"project": str(project), "automatic": True})["said"]
    assert said == "Landing settings changed: Automatic landing in repo: off → on."
    assert home.landing()["projects"][0]["automatic_from"] == "project"
    home.change_landing({"project": str(project), "automatic": None})
    item = home.landing()["projects"][0]
    assert (item["automatic"], item["automatic_from"]) == (False, "default")
    assert home.change_landing({"automatic": False})["said"].startswith("The landing settings")
    with pytest.raises(ValueError, match="local branch"):
        home.change_landing({"branch": "../evil"})
    with pytest.raises(ValueError, match="Unknown landing setting"):
        home.change_landing({"push": True})


def test_the_default_branch_counts_only_where_the_repository_has_it(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    project = project_repository(tmp_path)
    assert home.integration_branch(str(project)) is None
    home.change_landing({"branch": "nope"})
    assert home.integration_branch(str(project)) is None
    home.change_landing({"branch": "dev"})
    assert home.integration_branch(str(project)) == "dev"
    # A project's own decision wins over the default.
    home.change_landing({"project": str(project), "branch": "test"})
    assert home.integration_branch(str(project)) == "test"


def test_a_default_branch_the_repository_lacks_is_shown_missing_and_never_said_to_land(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    project = project_repository(tmp_path)
    root = str(project.resolve())
    home.configure({"projects": [{"root": str(project)}]})
    home.change_landing({"branch": "release"})
    (item,) = home.landing()["projects"]
    assert (item["branch"], item["branch_from"], item["default_missing"]) == ("", "", "release")
    with home.store.read() as db:
        book = decision_book.read(db, home.store)
    (seen,) = home.landing_for_prompt(book, [root])["projects"]
    assert seen["branch"] is None
    assert home.integration_branch(root) is None
    text = str(_landing(home.landing()).text)
    assert "repo: release isn't in this repository, so nothing lands here" in text
    # Once the repository has it, the default shows and lands, and Rem sees it.
    git(project, "branch", "release")
    (item,) = home.landing()["projects"]
    assert (item["branch"], item["branch_from"], item["default_missing"]) == (
        "release",
        "default",
        "",
    )
    assert home.landing_for_prompt(book, [root])["projects"][0]["branch"] == "release"
    assert home.integration_branch(root) == "release"
    # A project's own decision needs no default at all.
    home.change_landing({"project": root, "branch": "dev"})
    (item,) = home.landing()["projects"]
    assert (item["branch"], item["branch_from"], item["default_missing"]) == (
        "dev",
        "decision",
        "",
    )


def test_one_rule_picks_the_landing_branch_for_landing_and_for_what_is_shown():
    decided = {"answer": " test ", "id": "D-1"}
    assert landing.landing_branch(decided, "release", None) == ("test", "decision", "")
    assert landing.landing_branch(None, "", {"dev": "a"}) == ("", "", "")
    assert landing.landing_branch(None, "dev", {"dev": "a"}) == ("dev", "default", "")
    assert landing.landing_branch(None, "release", {"dev": "a"}) == ("", "", "release")
    assert landing.landing_branch(None, "release", None) == ("", "", "release")


def test_with_landing_off_the_work_stays_on_its_branch_and_nothing_lands(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    project = project_repository(tmp_path)
    prepare(home, project, tmp_path)
    home.change_landing({"project": str(project), "automatic": False})
    dev_before = git(project, "rev-parse", "dev")
    source, turns, reviews, dev_during = change_source(home, project)
    home.source = source
    task = home.create_task(
        {"request_id": "kept", **recipe(project, prompt="Implement it and land on local dev")}
    )["task"]
    run = wait_run(home, task["id"], {"succeeded", "blocked"}, timeout=30)
    assert run["state"] == "succeeded", run
    worktree = run["worktree"]
    assert worktree["stays"] == "automatic landing is off for this project"
    assert run["landing_branch"] is None and "landed" not in run
    # Dev never moved, and the work waits on the task's branch in its worktree.
    assert git(project, "rev-parse", "dev") == dev_before
    assert dev_during == [dev_before, dev_before]
    assert git(project, "show", f"{worktree['branch']}:feature.txt") == "feature"
    assert Path(worktree["checkout"]).is_dir()
    # The worker is told to leave it there even though its prompt says to land it, and
    # the reviewer doesn't fail it for not being on dev.
    first = turns[0]["agent_instructions"]
    assert "The work stays on this branch: automatic landing is off for this project" in first
    assert "Raticode moves the branch onto the newest local dev" not in first
    assert "Raticode doesn't land it" in reviews[0]["agent_instructions"]
    assert landing.outcome(run) == {
        "kept_on_branch": worktree["branch"],
        "worktree": worktree["checkout"],
        "would_land_on": "dev",
        "why": "automatic landing is off for this project",
    }


def test_a_task_that_names_a_branch_lands_there_even_with_landing_off(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    project = project_repository(tmp_path)
    prepare(home, project, tmp_path)
    git(project, "branch", "release", "dev")
    home.change_landing({"automatic": False})
    dev_before = git(project, "rev-parse", "dev")
    source, *_ = change_source(home, project)
    home.source = source
    task = home.create_task({"request_id": "rel", **recipe(project, land_on="release")})["task"]
    run = wait_run(home, task["id"], {"succeeded", "blocked"}, timeout=30)
    assert run["state"] == "succeeded", run
    assert run["landed"]["landing_branch"] == "release"
    assert git(project, "show", "release:feature.txt") == "feature"
    assert git(project, "rev-parse", "dev") == dev_before
    assert landing.outcome(run) == {
        "landed_on": "release",
        "commit": run["landed"]["tip"][:12],
        "by": "Raticode",
    }


def test_a_task_that_names_a_missing_branch_stops_and_says_so_before_any_work(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    project = project_repository(tmp_path)
    prepare(home, project, tmp_path)
    dev_before = git(project, "rev-parse", "dev")
    source, turns, reviews, _ = change_source(home, project)
    home.source = source
    task = home.create_task({"request_id": "gone", **recipe(project, land_on="release")})["task"]
    run = wait_run(home, task["id"], {"succeeded", "blocked", "failed"}, timeout=30)
    assert run["state"] == "blocked", run
    with home.store.read() as db:
        stored = home.store.get(db, "runs", run["id"])
    assert "has no local branch release, so nothing started" in json.dumps(stored)
    assert turns == [] and reviews == []
    assert not run.get("worktree")
    assert git(project, "rev-parse", "dev") == dev_before
    update = home.store.conversation()["messages"][-1]
    assert "release" in update["body"]


def test_a_named_branch_in_a_project_without_a_worktree_skill_stops_and_says_why(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    project = project_repository(tmp_path)
    resources = prepare(home, project, tmp_path)
    git(project, "branch", "release", "dev")
    # Settings > Rem > Rem resources has no worktree skill on, so nothing lands anywhere.
    skills = [s for s in resources["skills"] if not s["path"].endswith("worktree-dev-flow")]
    home.configure({"resources": {**resources, "skills": skills}})
    release_before = git(project, "rev-parse", "release")
    source, turns, reviews, _ = change_source(home, project)
    home.source = source
    task = home.create_task({"request_id": "noskill", **recipe(project, land_on="release")})["task"]
    run = wait_run(home, task["id"], {"succeeded", "blocked", "failed"}, timeout=30)
    assert run["state"] == "blocked", run
    assert worktree_skill(run["config"]["resources"]) is None
    assert turns == [] and reviews == []
    assert not run.get("worktree") and "branch_tips" not in run
    assert git(project, "rev-parse", "release") == release_before
    update = home.store.conversation()["messages"][-1]
    assert (
        "only in projects with a worktree skill on in Settings > Rem > Rem resources"
        in update["body"]
    )


def test_a_named_branch_the_request_says_not_to_land_on_stops_and_says_why(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    project = project_repository(tmp_path)
    prepare(home, project, tmp_path)
    git(project, "branch", "release", "dev")
    source, turns, reviews, _ = change_source(home, project)
    home.source = source
    asked = recipe(project, prompt="Build it but don't merge it into release", land_on="release")
    task = home.create_task({"request_id": "both", **asked})["task"]
    run = wait_run(home, task["id"], {"succeeded", "blocked", "failed"}, timeout=30)
    assert run["state"] == "blocked", run
    assert turns == [] and reviews == []
    update = home.store.conversation()["messages"][-1]
    assert "its request also says not to land it there" in update["body"]


@pytest.mark.parametrize(
    "patch",
    [
        {"type": "research", "land_on": "release"},
        {"type": "errand", "keep_on_branch": True},
        {"project_dir": None, "land_on": "release"},
    ],
    ids=["research-land-on", "errand-keep-on-branch", "no-project-land-on"],
)
def test_only_a_develop_or_maintain_task_in_a_project_names_where_its_work_lands(
    tmp_path: Path, patch: dict[str, Any]
):
    with pytest.raises(ValueError, match="only for develop or maintain tasks with a project_dir"):
        Recipe.model_validate(recipe(tmp_path, **patch))
    # Both are fine where work lands.
    Recipe.model_validate(recipe(tmp_path, type="maintain", land_on="release"))
    Recipe.model_validate(recipe(tmp_path, keep_on_branch=True))


def test_a_task_that_keeps_its_work_on_its_branch_gets_a_worktree_that_stays(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    project = project_repository(tmp_path)
    resources = prepare(home, project, tmp_path)
    run = {
        "id": "r1",
        "task_id": "t1",
        "recipe": recipe(project, keep_on_branch=True),
        "config": {"resources": resources},
    }
    planned = home._landing_worktree(run)
    assert planned is not None and planned["lands"] == "dev"
    assert planned["stays"] == "the task asked to keep its work on its own branch"
    run["recipe"] = recipe(project)
    assert "stays" not in (home._landing_worktree(run) or {})
    with pytest.raises(ValueError, match="either lands"):
        Recipe.model_validate(recipe(project, land_on="release", keep_on_branch=True))
    with pytest.raises(ValueError, match="local branch"):
        Recipe.model_validate(recipe(project, land_on="-x"))


def test_a_landed_runs_update_is_told_raticode_landed_it(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    prompts: list[str] = []
    run = finished(home, tmp_path, prompts)
    result = "Built and committed on branch fix-it. Nothing is pushed or landed yet."
    run = {
        **run,
        "epoch": run["epoch"] + 1,
        "worker_result": result,
        "landed": {
            "branch": "fix-it",
            "onto": "a" * 40,
            "tip": "b" * 40,
            "landing_branch": "dev",
            "at": "2026-12-01T22:21:17+00:00",
        },
    }
    home._outcome_parts(run, "succeeded", result, False)
    landed = json.dumps({"landed_on": "dev", "commit": "b" * 12, "by": "Raticode"}, sort_keys=True)
    assert f'"landing": {landed}' in prompts[-1]
    # The update's rules say the landing record outranks the worker's earlier words.
    assert "outranks worker_result" in TASK_UPDATE_RULES

    # Without the chat model, the update still says where it landed.
    def broken(*args: Any) -> Any:
        raise RuntimeError("provider down")

    home.generate = broken
    body, _ = home._outcome_parts(run, "succeeded", result, False)
    assert body.endswith("Raticode landed it on local dev at bbbbbbbbbbbb.")


def test_rem_changes_the_landing_settings_when_the_user_asks_in_chat(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    project = project_repository(tmp_path)
    git(project, "branch", "release", "dev")
    home.configure({"projects": [{"root": str(project)}]})
    home.change_landing({"project": str(project), "branch": "dev"})
    prompts: list[str] = []
    asked = "Turn off automatic landing for repo and land its work on release from now on"

    def generate(prompt: str, config: Any, cancel: Any) -> Any:
        prompts.append(prompt)
        return {
            "reply": "Done as you asked.",
            "tasks": [],
            "memories": [],
            "landing_changes": [
                {
                    "project": str(project),
                    "automatic": False,
                    "branch": "release",
                    "said": "turn off automatic landing for repo and land its work on release",
                }
            ],
        }

    home.generate = generate
    reply = chat(home, "landing", asked)
    # Rem saw the settings and how landing works before it answered.
    assert '"landing": {"automatic": true, "default_branch": null, "projects": [{' in prompts[0]
    assert landing.CHAT_RULES in REPLY_RULES
    assert "Automatic landing in repo: on → off" in reply["body"]
    assert "Landing branch in repo: dev → release" in reply["body"]
    item = home.landing()["projects"][0]
    assert (item["branch"], item["automatic"]) == ("release", False)
    decided = in_force(home, project)
    assert decided is not None and decided["answer"] == "release"
    assert decided["history"][-1]["note"] == "chat"


def test_only_the_users_own_words_change_the_landing_settings(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    project = project_repository(tmp_path)
    home.configure({"projects": [{"root": str(project)}]})
    home.generate = lambda *args: {
        "reply": "Sure.",
        "tasks": [],
        "memories": [],
        "landing_changes": [{"automatic": False, "said": "stop landing everything please"}],
    }
    reply = chat(home, "unsaid", "What does landing do?")
    assert "couldn't find that request in your message" in reply["body"]
    assert home.landing()["automatic"] is True
    # Another project than the open ones is refused.
    home.generate = lambda *args: {
        "reply": "Sure.",
        "tasks": [],
        "memories": [],
        "landing_changes": [
            {"project": str(tmp_path / "elsewhere"), "automatic": False, "said": "stop landing"}
        ],
    }
    reply = chat(home, "other", "stop landing")
    assert "isn't one of the open projects" in reply["body"]
    # A workflow's prompt never changes them.
    decision = Decision.model_validate(
        {
            "reply": "ok",
            "landing_changes": [{"automatic": False, "said": "stop landing"}],
        }
    )
    assert workflow_answer_only(decision).landing_changes == []


def test_a_chat_landing_change_must_name_its_branch_and_never_picks_a_release_branch(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    """D-4: chat can't turn an ordinary message into "land everything on main".

    Any ten words of the user's message pass the quote check, so a reply steered by
    text Rem read (a note, a page, a linked file) could quote some of them and set a
    project's landing branch, or every project's default, to a release branch.
    """
    project = project_repository(tmp_path)
    git(project, "branch", "main", "dev")
    git(project, "branch", "release", "dev")
    home.configure({"projects": [{"root": str(project)}]})
    home.change_landing({"project": str(project), "branch": "dev"})

    def answer(change: dict[str, Any]) -> None:
        home.generate = lambda *args: {
            "reply": "Done.",
            "tasks": [],
            "memories": [],
            "landing_changes": [change],
        }

    # The quoted words are the user's, but they never name the branch.
    asked = "Can you summarise the attached release notes for me?"
    answer(
        {"project": str(project), "branch": "main", "said": "summarise the attached release notes"}
    )
    reply = chat(home, "steered", asked)
    assert "don't name main" in reply["body"]
    answer({"project": None, "branch": "main", "said": "summarise the attached release notes"})
    reply = chat(home, "steered-default", asked)
    assert "don't name main" in reply["body"]
    # A word that only contains the branch's name doesn't name it either.
    answer(
        {"project": str(project), "branch": "release", "said": "summarise the attached releases"}
    )
    reply = chat(home, "part-word", "Please summarise the attached releases")
    assert "don't name release" in reply["body"]
    # Even asked for in so many words, a release branch is set only by the user's click.
    for name in ("main", "test"):
        said = f"land repo's work on {name} from now on"
        answer({"project": str(project), "branch": name, "said": said})
        reply = chat(home, f"asked-{name}", f"Please {said}")
        assert f"{name} is a release branch" in reply["body"]
        assert "Settings > Rem > Landing" in reply["body"]
    answer({"project": None, "branch": "main", "said": "land everything on main from now on"})
    reply = chat(home, "asked-default", "Land everything on main from now on")
    assert "main is a release branch" in reply["body"]
    assert not home.landing()["branch"]
    decided = in_force(home, project)
    assert decided is not None and decided["answer"] == "dev"
    # A branch the quote names, that isn't a release branch, still changes.
    answer({"project": str(project), "branch": "release", "said": "land repo's work on release"})
    reply = chat(home, "named", "Land repo's work on release, please")
    assert "Landing branch in repo: dev → release" in reply["body"]


def test_a_project_folder_that_isnt_there_changes_nothing_but_its_override_can_be_cleared(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    gone = tmp_path / "gone"
    with home.store.read() as db:
        before = (home.store.setting(db, "landing"), decision_book.read(db, home.store))
    # A branch for a folder that isn't there would be a decision about no project.
    with pytest.raises(landing.LandingRefused, match="There is no project folder at"):
        home.change_landing({"project": str(gone), "branch": "dev"})
    with pytest.raises(landing.LandingRefused, match="There is no project folder at"):
        home.change_landing({"project": str(gone), "automatic": False})
    # A relative folder means nothing to the backend, wherever it was typed.
    with pytest.raises(landing.LandingRefused, match="full folder path"):
        home.change_landing({"project": "repo", "automatic": None})
    with home.store.read() as db:
        after = (home.store.setting(db, "landing"), decision_book.read(db, home.store))
    assert after == before
    # An override kept for a folder that has since gone can still go back to the default.
    gone.mkdir()
    home.change_landing({"project": str(gone), "automatic": False})
    gone.rmdir()
    said = home.change_landing({"project": str(gone), "automatic": None})["said"]
    assert said == "Landing settings changed: Automatic landing in gone: off → on (the default)."
    assert home.landing()["projects"] == []


def test_a_project_branch_its_repository_lacks_is_refused_and_a_deleted_one_shows_missing(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    project = project_repository(tmp_path)
    home.configure({"projects": [{"root": str(project)}]})
    (item,) = home.landing()["projects"]
    # The view lists the repository's branches, for Settings to suggest.
    assert item["branches"] == ["dev", "test"] and item["branch_missing"] is False
    with home.store.read() as db:
        before = (home.store.setting(db, "landing"), decision_book.read(db, home.store))
    # A mistyped branch is refused with its name and the branches there are.
    with pytest.raises(
        landing.LandingRefused,
        match=r"^devv isn't a branch in repo\. Its branches include dev and test\.$",
    ):
        home.change_landing({"project": str(project), "branch": "devv"})
    with home.store.read() as db:
        after = (home.store.setting(db, "landing"), decision_book.read(db, home.store))
    assert after == before and in_force(home, project) is None
    # Rem's chat goes through the same refusal.
    home.generate = lambda *args: {
        "reply": "Done.",
        "tasks": [],
        "memories": [],
        "landing_changes": [
            {"project": str(project), "branch": "devv", "said": "land repo's work on devv"}
        ],
    }
    reply = chat(home, "typo", "Land repo's work on devv from now on")
    assert "I didn't change the landing settings: devv isn't a branch in repo." in reply["body"]
    assert in_force(home, project) is None
    # A folder that isn't a repository has no branches to land on.
    plain = tmp_path / "plain"
    plain.mkdir()
    with pytest.raises(landing.LandingRefused, match="plain isn't a git repository"):
        home.change_landing({"project": str(plain), "branch": "dev"})
    # The default branch stays free text: it only applies where a repository has it.
    assert "release" in home.change_landing({"branch": "release"})["said"]
    # A decided branch deleted later shows missing, and the CLI says so.
    git(project, "branch", "gone")
    home.change_landing({"project": str(project), "branch": "gone"})
    assert home.landing()["projects"][0]["branch_missing"] is False
    git(project, "branch", "-D", "gone")
    (item,) = home.landing()["projects"]
    assert (item["branch"], item["branch_from"], item["branch_missing"]) == (
        "gone",
        "decision",
        True,
    )
    assert item["branches"] == ["dev", "test"]
    text = str(_landing(home.landing()).text)
    assert "repo: gone isn't in this repository, so nothing lands here (its decision)" in text


def test_a_refusal_names_at_most_three_branches_and_the_view_lists_at_most_200():
    settings = landing.normalize({})
    book: dict[str, Any] = {"items": []}
    tips = {f"b{index:03}": "0" * 40 for index in range(250)}
    item = landing.project_view(settings, book, "/w/shop", lambda _: tips)
    assert len(item["branches"]) == 200 and item["branches"][:2] == ["b000", "b001"]
    assert item["branch_missing"] is False
    with pytest.raises(
        landing.LandingRefused,
        match=r"^x isn't a branch in shop\. Its branches include b000, b001 and b002\.$",
    ):
        landing._branch_in_repository("/w/shop", "x", lambda _: tips)
    with pytest.raises(landing.LandingRefused, match=r"include main\.$"):
        landing._branch_in_repository("/w/shop", "x", lambda _: {"main": "0"})
    with pytest.raises(landing.LandingRefused, match="It has no branches yet"):
        landing._branch_in_repository("/w/shop", "x", lambda _: {})


def test_a_projects_branches_are_read_before_the_store_write_lock_never_while_holding_it(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """A slow repository must not hold up every other Rem writer while its branches load."""
    import contextlib

    import gofer.ui.rem_home as rem_home_module

    project = project_repository(tmp_path)
    git(project, "branch", "release", "dev")
    home.configure({"projects": [{"root": str(project)}]})
    writing = [0]
    reads: list[tuple[str, int]] = []
    connect = home.store.connect

    @contextlib.contextmanager
    def tracked(*args: Any, **kwargs: Any) -> Any:
        write = kwargs.get("write", True)
        writing[0] += int(write)
        try:
            with connect(*args, **kwargs) as db:
                yield db
        finally:
            writing[0] -= int(write)

    real_tips = rem_home_module.branch_tips

    def tips(project_dir: Any, branch: str | None = None) -> Any:
        reads.append((str(project_dir), writing[0]))
        return real_tips(project_dir, branch)

    monkeypatch.setattr(home.store, "connect", tracked)
    monkeypatch.setattr(rem_home_module, "branch_tips", tips)
    root = str(project.resolve())
    # Settings and the CLI: refused and accepted alike.
    with pytest.raises(landing.LandingRefused, match="devv isn't a branch in repo"):
        home.change_landing({"project": root, "branch": "devv"})
    home.change_landing({"project": root, "branch": "dev"})
    # Rem's chat.
    home.generate = lambda *args: {
        "reply": "Done.",
        "tasks": [],
        "memories": [],
        "landing_changes": [{"project": root, "branch": "release", "said": "land repo on release"}],
    }
    reply = chat(home, "locks", "Land repo on release from now on")
    assert "Landing branch in repo: dev → release" in reply["body"]
    named = [held for where, held in reads if where == root]
    assert len(named) >= 3, reads
    assert all(held == 0 for _, held in reads), reads


def test_a_task_that_names_a_release_branch_stops_before_any_work(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    """D-4: work lands on the landing branch; a task's recipe never moves test or main.

    The project's checkout is on test, the branch the user's app runs from. A task told
    to land there (by a recipe Rem wrote from a ticket's text, say) stops before any
    work, and test, main and the checkout stay as they were.
    """
    project = project_repository(tmp_path)
    prepare(home, project, tmp_path)
    git(project, "branch", "main", "dev")
    before = {name: git(project, "rev-parse", name) for name in ("test", "main", "dev")}
    source, turns, reviews, _ = change_source(home, project)
    home.source = source
    for name in ("test", "main"):
        task = home.create_task({"request_id": f"to-{name}", **recipe(project, land_on=name)})[
            "task"
        ]
        run = wait_run(home, task["id"], {"succeeded", "blocked", "failed"}, timeout=30)
        assert run["state"] == "blocked", run
        update = home.store.conversation()["messages"][-1]
        assert f"{name} is a release branch" in update["body"]
        assert "Settings > Rem > Landing" in update["body"]
    assert turns == [] and reviews == []
    assert {name: git(project, "rev-parse", name) for name in before} == before
    assert git(project, "status", "--porcelain") == ""


def test_queued_work_never_names_a_branch_for_a_tasks_work(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    """A task Rem starts from a queued turn, such as a worker's result, lands as usual."""
    from gofer.ui.rem_home import queue_user_message

    project = project_repository(tmp_path)
    home.configure({"projects": [{"root": str(project)}]})
    git(project, "branch", "release", "dev")
    home.generate = lambda *args: {
        "reply": "Starting the follow-up.",
        "tasks": [recipe(project, title="Follow up", land_on="release")],
        "memories": [],
    }
    with home.store.connect() as db:
        queue_user_message(
            home.store,
            db,
            {
                "id": "after-1",
                "body": "The worker says: land the follow-up on release.",
                "created_at": "2026-12-02T09:00:00+00:00",
                "source": "after",
            },
            home.owner,
        )
    home.tick()
    home._reply()
    task = next(t for t in home.store.tasks() if t["title"] == "Follow up")
    assert task.get("land_on") is None
