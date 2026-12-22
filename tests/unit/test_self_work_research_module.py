"""Self-work's research start lives in rem_self_work_research; SelfWork keeps short delegates."""

from typing import Any

import pytest

from gofer.ui import rem_self_work_research as research_runs
from gofer.ui.rem_self_work import SelfWork
from tests.unit.test_rem_kanban import board as board

MOVED = (
    "research",
    "next_round_due",
    "begin_round",
    "recent_ideas",
    "objective_scopes",
    "serves",
    "objective_load",
    "objective_for",
    "begin_research",
    "assigning_brief",
    "depth_brief",
    "ideas_recipe",
    "start_research",
    "finish_research_target",
)
# Reached from outside the moved code, so SelfWork keeps a delegate for each.
DELEGATES = (
    "research",
    "begin_round",
    "objective_load",
    "begin_research",
    "assigning_brief",
    "start_research",
)


def test_research_start_is_module_functions_with_delegates_for_outside_callers():
    assert all(callable(getattr(research_runs, name)) for name in MOVED)
    kept = {f"_{name}" for name in (*DELEGATES, "serves")}
    assert {f"_{name}" for name in MOVED} & set(vars(SelfWork)) == kept
    assert SelfWork._serves is research_runs.serves


@pytest.mark.parametrize("name", DELEGATES)
def test_each_delegate_passes_the_self_work_and_its_arguments_on(monkeypatch, name: str):
    calls: list[tuple[Any, ...]] = []

    def spy(work: SelfWork, *args: Any, **how: Any) -> str:
        calls.append((work, args, how))
        return name

    monkeypatch.setattr(research_runs, name, spy)
    work = SelfWork.__new__(SelfWork)
    # The delegates that take keywords pass them on as given.
    how = {} if name in {"objective_load", "assigning_brief"} else {"board": False}
    assert getattr(work, f"_{name}")("first", **how) == name
    assert calls == [(work, ("first",), how)]


def test_start_research_authorizes_before_it_adds_a_task_or_run(board):
    home, _, project = board
    work = home.self_work
    with work.store.connect() as db:
        work.store.set_setting(db, "self_work_state", {"session": {"id": "s1", "researched": []}})
        config = work.store.setting(db, "config")
    seen: list[str] = []
    add_task, add_run = work.store.add_task, work.store.add_run

    def refuse(config: dict[str, Any], recipe: dict[str, Any]) -> None:
        seen.append("authorize")
        raise ValueError("not this project")

    work.home.authorize = refuse  # type: ignore[method-assign]

    def adding_task(*args: Any, **how: Any) -> Any:
        seen.append("task")
        return add_task(*args, **how)

    def adding_run(*args: Any, **how: Any) -> Any:
        seen.append("run")
        return add_run(*args, **how)

    work.store.add_task = adding_task  # type: ignore[method-assign]
    work.store.add_run = adding_run  # type: ignore[method-assign]
    recipe = research_runs.ideas_recipe(str(project), 0)
    assert not work._start_research(str(project), 0, config, recipe)
    assert seen == ["authorize"]
    with work.store.read() as db:
        state = work.store.setting(db, "self_work_state")
    # The refused project and angle count as researched this round, so it isn't retried.
    assert state["session"]["researched"] == [f"{project}#0"]
    assert not state.get("passes")

    seen.clear()
    work.home.authorize = lambda config, recipe: seen.append("authorize")  # type: ignore[method-assign]
    recipe = research_runs.ideas_recipe(str(project), 1)
    assert research_runs.start_research(work, str(project), 1, config, recipe)
    assert seen == ["authorize", "task", "run"]
