"""Two Rems working in one project land on its landing branch without losing either's work.

Each Rem's task works in its own worktree made from local dev. Both branch from the same
dev tip; whichever lands second finds dev moved by the other Rem, is rebased onto it,
and fast-forwards dev, so dev ends up holding both changes and no merge commit.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from gofer.ui import rems
from gofer.ui.rem_home import RemHome
from tests.unit.test_rem_change_worktree import no_merges, prepare, project_repository
from tests.unit.test_rem_home import home, recipe, wait_run  # noqa: F401
from tests.unit.test_rem_home_landing import git, passing_review, shell


def test_two_rems_in_one_project_both_land_without_clobbering(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
) -> None:
    project = project_repository(tmp_path)
    prepare(home, project, tmp_path)
    dev_before = git(project, "rev-parse", "dev")
    with home.store.connect() as db:
        hamtaro = rems.add(db, home.store, {"name": "Hamtaro", "projects": [str(project)]})
        pax = rems.add(db, home.store, {"name": "Pax", "projects": [str(project)]})
    committed: list[str] = []
    bases: list[str] = []

    async def source(**kwargs: Any):
        if "independent read-only reviewer" in kwargs["agent_instructions"]:
            # Neither review passes before both Rems committed, so both branches start
            # from the same dev and the second to land has to be moved onto the first.
            for _ in range(400):
                if len(committed) >= 2:
                    break
                await asyncio.sleep(0.05)
            for event in passing_review():
                yield event
            return
        root = Path(kwargs["workflow"]["projectRoot"])
        name = f"{root.name}.txt"
        bases.append(git(root, "rev-parse", "HEAD"))
        (root / name).write_text(f"work from {root.name}\n")
        git(root, "add", name)
        git(root, "commit", "-qm", f"feat: {name}")
        committed.append(name)
        yield shell(f'git -C {root} commit -m "feat: {name}"')
        yield {"type": "final", "message": {"body": f"Committed {name}."}}

    home.source = source
    with rems.acting_as(hamtaro["id"]):
        first = home.create_task(
            {"request_id": "a", **recipe(project, title="Find the security problems")}
        )["task"]
    with rems.acting_as(pax["id"]):
        second = home.create_task({"request_id": "b", **recipe(project, title="Fix the bugs")})[
            "task"
        ]
    assert rems.of(first) == hamtaro["id"] and rems.of(second) == pax["id"]

    runs = [
        wait_run(home, task["id"], {"succeeded", "blocked"}, timeout=60) for task in (first, second)
    ]

    assert [run["state"] for run in runs] == ["succeeded", "succeeded"], runs
    assert {rems.of(run) for run in runs} == {hamtaro["id"], pax["id"]}
    assert len(committed) == 2 and len(set(bases)) == 1
    landed = set(git(project, "ls-tree", "--name-only", "dev").split())
    assert set(committed) <= landed
    for name in committed:
        assert git(project, "show", f"dev:{name}").startswith("work from")
    no_merges(project, dev_before)
    with home.store.read() as db:
        bodies = [json.loads(row[0]) for row in db.execute("SELECT body FROM runs")]
    assert all(body.get("worktree") for body in bodies)
