"""The task update prompt sends the worker's answer and each criterion once."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from gofer.core.turn_context import rem_calls
from gofer.ui.rem_home import RemHome, outcome_records
from tests.unit.test_rem_home import home as home  # noqa: F401
from tests.unit.test_rem_home import recipe, wait_run


def test_task_update_prompt_has_the_answer_and_each_criterion_once(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
) -> None:
    prompts: list[str] = []

    def generate(prompt: str, config: dict[str, Any], cancel: Any) -> dict[str, Any]:
        prompts.append(prompt)
        return {"summary": "The feature works.", "needs_user": False}

    home.generate = generate
    task = home.create_task({"request_id": "create", **recipe(tmp_path)})["task"]
    run = wait_run(home, task["id"], {"succeeded", "blocked", "failed"})
    assert run["state"] == "succeeded", run
    [update] = [p for p in prompts if '"worker_result"' in p]
    # The fixture's worker answers "Implemented and tested." and its reviewer passes
    # the one criterion with "Observed passing test receipt".
    assert update.count("Implemented and tested.") == 1
    assert update.count("Observed passing test receipt") == 1
    assert update.count('"id": "check"') == 1
    calls = rem_calls(home.data_dir, call="task_update", run_id=run["id"])
    parts = {part["key"] for part in calls["calls"][0]["parts"]}
    assert {"worker_result", "review"} <= parts
    assert not parts & {"reason", "criteria"}
    assert home.store.conversation()["messages"][-1]["body"] == "The feature works."


def test_succeeded_reason_sends_only_the_gate_note() -> None:
    answer = "Implemented and tested."
    run: dict[str, Any] = {"criteria": [], "review_verdict": {}}
    note = "Not verified here: the phone check needs a real device."
    assert outcome_records(run, f"{answer}\n\n{note}", answer)["reason"] == note
    assert "reason" not in outcome_records(run, answer, answer)
    # A blocked run's reason is its own text, never the worker's answer.
    blocked = outcome_records(run, "The project's check still fails.", answer)
    assert blocked["reason"] == "The project's check still fails."
    assert outcome_records(run, "Done.", "")["reason"] == "Done."


def test_review_criteria_take_the_gate_view_and_drop_older_entries() -> None:
    review: dict[str, Any] = {
        "criteria": [
            {"id": "a", "result": "pass", "evidence": "Ran the test"},
            {"id": "b", "result": "pass", "evidence": "Read the diff"},
            {"id": "c", "result": "fail", "evidence": "No receipt"},
        ],
        "feedback": "",
    }
    run = {
        "review_verdict": review,
        "criteria": [
            # The gate didn't accept this pass and says why.
            {"id": "a", "result": "unknown", "evidence": "Not accepted: no landing. Ran the test"},
            # Left over from before this review.
            {"id": "b", "result": "unknown"},
            {"id": "c", "result": "fail", "evidence": "No receipt"},
            # Added by an edit the review hasn't seen.
            {"id": "d", "result": "unknown"},
        ],
    }
    records = outcome_records(run, "Blocked.", "Answer.")
    assert "criteria" not in records
    assert records["review"]["criteria"] == [
        {"id": "a", "result": "unknown", "evidence": "Not accepted: no landing. Ran the test"},
        {"id": "b", "result": "pass", "evidence": "Read the diff"},
        {"id": "c", "result": "fail", "evidence": "No receipt"},
        {"id": "d", "result": "unknown"},
    ]
    assert records["review"]["feedback"] == ""
    # The stored review itself is unchanged.
    assert review["criteria"][0]["result"] == "pass"


def test_criteria_go_on_their_own_without_a_review() -> None:
    criteria = [{"id": "a", "result": "pass", "evidence": "Delivered"}]
    records = outcome_records({"criteria": criteria}, "Done.", "")
    assert records["criteria"] == criteria
    assert records["review"] == {}
