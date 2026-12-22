"""The objectives planner called directly: when it starts, what it asks and how it saves.

Fake providers and isolated data only (the ``home`` fixture from test_rem_home). The fuller
paths through self-work's pass are in test_self_work_objectives and
test_self_work_objective_finish_lines.
"""

from __future__ import annotations

from typing import Any

import pytest

from gofer.ui import rem_objectives as objectives_store
from gofer.ui import rem_self_work_planner as planner
from gofer.ui.rem_home import RemHome
from gofer.ui.rem_self_work import SelfWork
from tests.unit.test_rem_home import home as home

SESSION = "planner-session"
GOAL = {
    "text": "Raise the studio's test coverage across its modules",
    "done_when": "Every studio module has its own test file",
}


def begin(home: RemHome, **extra: Any) -> dict[str, Any]:
    """A current self-work session, as the pass would have stored it."""
    session = {"id": SESSION, "round": 1, **extra}
    with home.store.connect() as db:
        state = home.store.setting(db, "self_work_state")
        state["session"] = dict(session)
        home.store.set_setting(db, "self_work_state", state)
    return session


def stored_session(home: RemHome) -> dict[str, Any]:
    with home.store.read() as db:
        return dict(home.store.setting(db, "self_work_state").get("session") or {})


def items(home: RemHome) -> list[dict[str, Any]]:
    with home.store.read() as db:
        return list(objectives_store.read(db, home.store)["items"])


def test_the_class_keeps_only_the_planner_threads_and_a_short_hand_off():
    for moved in (
        "_plan_if_empty",
        "_plan_when_out_of_work",
        "_start_planner",
        "_planner_prompt",
        "_run_planner",
    ):
        assert not hasattr(SelfWork, moved)
    # Tests and callers that still reach for it on the class get the module's version.
    from gofer.ui import rem_self_work

    assert rem_self_work.PLANNER_RULES is planner.PLANNER_RULES


def test_start_planner_starts_nothing_without_projects_after_stop_or_for_an_old_session(
    home: RemHome,
):
    work = home.self_work
    session = begin(home)
    assert planner.start_planner(work, "empty", dict(session), {}, set()) is False
    assert planner.start_planner(work, "empty", {"id": "an-older-session"}, {}, {"/p"}) is False
    work._planner_stop.set()
    assert planner.start_planner(work, "empty", dict(session), {}, {"/p"}) is False
    assert work._planner is None
    assert "objective_plans" not in stored_session(home)


def test_start_planner_records_the_plan_and_runs_it_as_this_rems_thread(
    home: RemHome, monkeypatch: pytest.MonkeyPatch
):
    work = home.self_work
    session = begin(home)
    ran: list[tuple[Any, ...]] = []
    monkeypatch.setattr(planner, "run_planner", lambda *args: ran.append(args))
    assert planner.start_planner(work, "empty", session, {}, {str(home.data_dir)}) is True
    assert work._planner is not None
    work._planner.join(timeout=5)
    assert work._planner_mode == "empty"
    [(on, mode, session_id, prompt, _config)] = ran
    assert (on, mode, session_id) == (work, "empty", SESSION)
    assert prompt.startswith(planner.PLANNING_SITUATIONS["empty"])
    [recorded] = stored_session(home)["objective_plans"]
    assert (recorded["mode"], recorded["round"]) == ("empty", 1)
    assert session["objective_plans"] == [recorded]


def test_out_of_work_plans_once_a_round_and_at_most_the_session_limit(
    home: RemHome, monkeypatch: pytest.MonkeyPatch
):
    started: list[str] = []

    def start(work: Any, mode: str, *rest: Any) -> bool:
        started.append(mode)
        return True

    monkeypatch.setattr(planner, "start_planner", start)
    work = home.self_work
    planner.plan_when_out_of_work(
        work,
        {"id": SESSION, "round": 3, "objective_plans": [{"mode": "out_of_work", "round": 3}]},
        {},
        {"/p"},
    )
    full = [{"mode": "out_of_work", "round": n} for n in range(planner.OUT_OF_WORK_PLANS)]
    planner.plan_when_out_of_work(
        work, {"id": SESSION, "round": 9, "objective_plans": full}, {}, {"/p"}
    )
    assert started == []
    planner.plan_when_out_of_work(work, {"id": SESSION, "round": 9}, {}, {"/p"})
    assert started == ["out_of_work"]


def test_apply_plan_writes_only_as_rems_self_work_and_says_what_it_added(
    home: RemHome, monkeypatch: pytest.MonkeyPatch
):
    who: list[tuple[str, str]] = []
    change = objectives_store.change

    def recorded(db: Any, store: Any, payload: Any, **kwargs: Any) -> Any:
        who.append((kwargs["actor"], kwargs["source"]))
        return change(db, store, payload, **kwargs)

    monkeypatch.setattr(objectives_store, "change", recorded)
    plan = objectives_store.PlannedObjectives.model_validate({"objectives": [GOAL]})
    # The class keeps a hand-off that tests and older callers use.
    home.self_work._apply_plan("empty", SESSION, plan)
    assert who == [("rem", "self_work")]
    [item] = items(home)
    assert (item["text"], item["done_when"]) == (GOAL["text"], GOAL["done_when"])
    said = [m["body"] for m in home.store.conversation()["messages"]]
    assert any(body.startswith("Set my own self-work objectives") for body in said)


def test_giving_finish_lines_adds_no_new_objectives(home: RemHome):
    plan = objectives_store.PlannedObjectives.model_validate({"objectives": [GOAL]})
    planner.apply_plan(home.self_work, "finish_lines", SESSION, plan)
    assert items(home) == []
