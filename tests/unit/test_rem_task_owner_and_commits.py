"""A task's owning Rem, what a removed Rem hands back, and the Rem recorded for each commit.

The user picks a task's Rem when editing it; removing a Rem gives its tasks and objectives
to the default Rem in the same write; and Raticode records the Rem that made each commit of
a task's worktree branch in its own store, never in the commit, so History and Rem's
``commits`` lookup can name it and count each Rem's landing rate.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from gofer.devices.desktop_control import DesktopControl
from gofer.ui import rem_commit_records, rems
from gofer.ui.rem_home import RemHome
from gofer.ui.rem_home_landing import fast_forward, move_onto
from gofer.ui.rem_home_lookups import Lookup, RemLookups
from gofer.ui.rem_home_worktree import ensure_worktree, plan_landing_worktree
from tests.helpers.git import git
from tests.unit.test_rem_home import home as home
from tests.unit.test_rem_home import recipe


def make_task(home: RemHome, project: Path | None, **patch: Any) -> dict[str, Any]:
    created = home.create_task(
        {
            "request_id": f"create-{uuid4()}",
            **recipe(project, schedule={"kind": "daily", "local_time": "09:00", "timezone": "UTC"}),
            **patch,
        }
    )
    return dict(created["task"])


def add_rem(home: RemHome, name: str) -> str:
    return str(home.change_rems("add", {"name": name})["added"]["id"])


def test_editing_a_task_changes_its_rem_for_its_next_runs(home: RemHome) -> None:
    cody = add_rem(home, "Cody")
    task = make_task(home, None, type="research")
    assert "rem_id" not in task

    edited = home.edit_task(
        task["id"],
        {"request_id": "to-cody", "expected_revision": task["revision"], "rem_id": cody},
        "edit",
    )["task"]
    assert edited["rem_id"] == cody
    assert edited["revision"] == task["revision"] + 1
    # Its next run is Cody's.
    run = home.edit_task(task["id"], {"request_id": "run-1"}, "run")["run"]
    assert rems.of(run) == cody

    # Back to the default Rem: no rem_id, as a task Rem makes has.
    back = home.edit_task(
        task["id"],
        {"request_id": "to-rem", "expected_revision": edited["revision"], "rem_id": "rem"},
        "edit",
    )["task"]
    assert "rem_id" not in back
    # A Rem that doesn't exist is refused and changes nothing.
    with pytest.raises(rems.RemRefused, match="Pick one of your Rems"):
        home.edit_task(
            task["id"],
            {"request_id": "to-nobody", "expected_revision": back["revision"], "rem_id": "x-1"},
            "edit",
        )
    with home.store.read() as db:
        assert "rem_id" not in home.store.get(db, "tasks", task["id"])


def test_removing_a_rem_gives_its_tasks_and_objectives_to_the_default_rem(
    home: RemHome,
) -> None:
    cody = add_rem(home, "Cody")
    mine = make_task(home, None, type="research", title="Rem's own")
    owned = make_task(home, None, type="research", title="Cody's nightly")
    owned = home.edit_task(
        owned["id"],
        {"request_id": "give", "expected_revision": owned["revision"], "rem_id": cody},
        "edit",
    )["task"]
    with home.store.connect() as db:
        home.store.set_setting(
            db,
            f"self_work_objectives@{cody}",
            {
                "revision": 3,
                "items": [
                    {"id": "c1", "text": "Keep the release pipeline green"},
                    {"id": "c2", "text": "Shared goal across both Rems"},
                    {"id": "c3", "text": "Finished goal from before", "done": True},
                ],
            },
        )
        home.store.set_setting(
            db,
            "self_work_objectives",
            {"revision": 1, "items": [{"id": "r1", "text": "Shared goal across both Rems"}]},
        )
    listed = {item["id"]: item for item in home.rems_listing()["rems"]}
    # What Remove's confirmation names.
    assert (listed[cody]["tasks"], listed[cody]["open_objectives"]) == (1, 2)
    assert listed["rem"]["tasks"] == 0

    home.change_rems("remove", {}, cody)

    with home.store.read() as db:
        task = home.store.get(db, "tasks", owned["id"])
        assert "rem_id" not in task
        # A new revision, so an open editor reloads instead of saving Cody back.
        assert task["revision"] == owned["revision"] + 1
        assert home.store.get(db, "tasks", mine["id"])["revision"] == mine["revision"]
        objectives = home.store.setting(db, "self_work_objectives")
        assert home.store.setting(db, f"self_work_objectives@{cody}") == {}
    texts = [item["text"] for item in objectives["items"]]
    # Cody's open and done objectives join Rem's; the one Rem already had isn't listed twice.
    assert texts == [
        "Shared goal across both Rems",
        "Keep the release pipeline green",
        "Finished goal from before",
    ]
    assert [item.get("from_rem") for item in objectives["items"]] == [None, cody, cody]
    assert objectives["revision"] == 2
    # Its next run is the default Rem's.
    run = home.edit_task(owned["id"], {"request_id": "after"}, "run")["run"]
    assert rems.of(run) == "rem"


def commit(folder: Path, name: str) -> str:
    (folder / f"{name}.txt").write_text(f"{name}\n")
    git(folder, "add", "-A")
    git(folder, "commit", "-qm", f"Add {name}")
    return git(folder, "rev-parse", "HEAD")


def started_run(home: RemHome, project: Path, owner: str | None) -> dict[str, Any]:
    # A repeating task, so its first run starts only when asked, after the owner is set.
    task = make_task(home, project, title=str(uuid4()))
    if owner:
        task = home.edit_task(
            task["id"],
            {
                "request_id": f"own-{uuid4()}",
                "expected_revision": task["revision"],
                "rem_id": owner,
            },
            "edit",
        )["task"]
    return dict(home.edit_task(task["id"], {"request_id": f"run-{uuid4()}"}, "run")["run"])


def test_commits_record_their_rem_outside_the_commit_and_count_landing_rates(
    home: RemHome, tmp_path: Path
) -> None:
    project = tmp_path / "repo"
    project.mkdir()
    git(project, "init", "-q", "-b", "main")
    commit(project, "start")
    git(project, "branch", "dev")
    home.configure({"projects": [{"root": str(project)}]})
    cody = add_rem(home, "Cody")

    # Cody's task commits twice on its change worktree; the review sees both.
    landing = started_run(home, project, cody)
    worktree = plan_landing_worktree(landing, "dev")
    assert worktree is not None
    ensure_worktree(worktree)
    checkout = Path(worktree["checkout"])
    first = [commit(checkout, "one"), commit(checkout, "two")]
    home._record_commits(landing, worktree)
    with home.store.read() as db:
        assert rem_commit_records.labels(db, first) == {first[0]: cody, first[1]: cody}

    # dev moves on, so landing rebases the branch: its commits get new hashes.
    git(project, "checkout", "-q", "dev")
    commit(project, "elsewhere")
    git(project, "checkout", "-q", "main")
    moved = move_onto(worktree, "dev")
    assert moved["outcome"] == "moved"
    tip, onto = str(moved["tip"]), str(moved["onto"])
    assert fast_forward(worktree, "dev", tip, onto)["outcome"] == "landed"
    home._note_landed(landing, worktree, tip, onto)
    landed = git(project, "log", "--format=%H", f"{onto}..{tip}").split()
    assert len(landed) == 2 and not set(landed) & set(first)

    # The default Rem's task made a commit that never landed.
    other = started_run(home, project, None)
    unlanded = plan_landing_worktree(other, "dev")
    assert unlanded is not None
    ensure_worktree(unlanded)
    stuck = commit(Path(unlanded["checkout"]), "three")
    home._record_commits(other, unlanded)

    owners = home.commit_owners(str(project))
    # The rewritten hashes are gone; the landed ones are Cody's.
    assert owners["commits"] == {landed[0]: cody, landed[1]: cody, stuck: "rem"}
    assert {item["id"]: item["name"] for item in owners["rems"]} == {cody: "Cody", "rem": "Rem"}
    # Nothing about the Rem is in the commits themselves.
    messages = git(project, "log", "--all", "--format=%B%n%an%n%cn")
    assert "Cody" not in messages and cody not in messages

    today = datetime.now().astimezone().date()
    rates = home.commit_landing(
        since=(today - timedelta(days=7)).isoformat(), until=today.isoformat(), branch="dev"
    )
    by_rem = {item["rem_id"]: item for item in rates["rems"]}
    assert (by_rem[cody]["commits"], by_rem[cody]["landed"], by_rem[cody]["landing_rate"]) == (
        2,
        2,
        1.0,
    )
    assert by_rem[cody]["landed_on"] == {"dev": 2}
    assert (by_rem["rem"]["commits"], by_rem["rem"]["landed"], by_rem["rem"]["landing_rate"]) == (
        1,
        0,
        0.0,
    )
    # A range before any commit counts none.
    empty = home.commit_landing(since="2020-01-01", until="2020-01-07")
    assert all(item["commits"] == 0 and item["landing_rate"] is None for item in empty["rems"])
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        home.commit_landing(since="last week")
    with pytest.raises(ValueError, match="isn't in a project open"):
        home.commit_owners(str(tmp_path))

    # Rem reads the same numbers with its commits lookup, without a worker.
    lookups = RemLookups(
        config={"projects": [{"root": str(project), "name": "repo"}]},
        tasks=lambda: [],
        commit_landing=home.commit_landing,
    )
    found = lookups.run([Lookup(kind="commits", project="repo", branch="dev")])[0]
    assert {item["name"]: item["landing_rate"] for item in found["rems"]} == {
        "Rem": 0.0,
        "Cody": 1.0,
    }

    # The phone's History names the Rem of each recorded commit, and nothing for others.
    history: dict[str, Any] = {"commits": [{"hash": landed[0]}, {"hash": stuck}]}
    history["commits"].append({"hash": "0" * 40})
    DesktopControl._commit_rems(SimpleNamespace(rem=home), history)  # type: ignore[arg-type]
    assert [c.get("rem") for c in history["commits"]] == [
        {"id": cody, "name": "Cody", "picture": "teal"},
        {"id": "rem", "name": "Rem", "picture": "rem"},
        None,
    ]


def test_a_path_that_climbs_out_of_the_project_is_never_inside_it(
    home: RemHome, tmp_path: Path
) -> None:
    """``/api/rem/commits`` is on the agent-token read list, so "<project>/../elsewhere"
    must not pass as a folder inside the project: git would run in any repository on disk
    and its top-level path would come back."""
    project = tmp_path / "repo"
    outside = tmp_path / "outside"
    for folder in (project, outside):
        folder.mkdir()
        git(folder, "init", "-q", "-b", "main")
        commit(folder, "start")
    home.configure({"projects": [{"root": str(project)}]})
    assert home.commit_owners(str(project))["repository"] == str(project.resolve())
    with pytest.raises(ValueError, match="isn't in a project open"):
        home.commit_owners(f"{project}/../outside")
    (project / "link").symlink_to(outside)
    with pytest.raises(ValueError, match="isn't in a project open"):
        home.commit_owners(str(project / "link"))


def test_a_removed_rems_commits_keep_its_name() -> None:
    gone = {"cody-1": {"name": "Cody", "picture": "teal"}}
    store = SimpleNamespace(
        setting=lambda db, key: {"rems_former": gone}.get(key, {"items": []}),
    )
    assert rem_commit_records.who(None, store, ["rem", "cody-1", "nobody"]) == [  # type: ignore[arg-type]
        {"id": "rem", "name": "Rem", "picture": "rem"},
        {"id": "cody-1", "name": "Cody", "picture": "teal", "removed": True},
    ]
