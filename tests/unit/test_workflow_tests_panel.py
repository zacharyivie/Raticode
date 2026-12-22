"""The Studio Tests panel's backend: spending guards (cost limit, one run per workflow,
the run cap, Stop), the declared inputs the case form draws as fields, and Add to tests,
which reads a run into a new case.

Every workflow here runs bash-commands or a stand-in for them, so no test makes a
model call.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import anyio
import pytest

from gofer.rattish.run_service import RattishRunResult, run_rattish_file
from gofer.rattish.run_values import MAX_SAVED_EVENTS
from gofer.rattish.runtime import DEFAULT_NODE_HANDLERS, HandlerResult, NodeHandlerRegistry
from gofer.rattish.test_sets import WorkflowTestError, workflow_tests_file
from gofer.rattish.workspaces import (
    RattishWorkspaceError,
    RegisteredWorkflow,
    create_registered_workflow,
    find_registered_workflow,
)
from gofer.ui import workflow_tests
from gofer.ui.api import rattish_rerun_state

SLEEPER = """Rattish: 1

Workflow:
  name: Sleeper
  outputs:
    done:
      from: node.wait.output.stdout
      schema: {{"type": "string"}}

Node wait:
  type: bash-command
  command: echo $$ > '{pid_file}'; exec sleep 60
"""

ONE_CASE = {
    "testSetVersion": 1,
    "cases": [
        {
            "id": "waits",
            "inputs": {},
            "checks": [{"type": "json", "target": "outputs.done", "exists": True}],
        }
    ],
}


@pytest.fixture(autouse=True)
def _fresh_active_map() -> Iterator[None]:
    """Each test starts with no test runs going and stops the ones it started."""
    workflow_tests._active.clear()
    yield
    workflow_tests.stop_all_workflow_tests()
    wait_for(lambda: not workflow_tests._active, "every test run to finish")
    workflow_tests._active.clear()


def wait_for(condition: Callable[[], bool], what: str, timeout: float = 30) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError(f"Timed out waiting for {what}.")
        time.sleep(0.05)


def sleeper(tmp_path: Path, data_dir: Path, name: str = "Sleeper") -> RegisteredWorkflow:
    project = tmp_path / name
    project.mkdir()
    workflow = create_registered_workflow(project, name, registry_dir=data_dir)
    pid_file = workflow.workflow_root / "sleep.pid"
    workflow.entrypoint.write_text(SLEEPER.format(pid_file=pid_file), encoding="utf-8")
    workflow_tests.save_workflow_tests_payload(
        workflow.workflow_id, data_dir, {"testSet": ONE_CASE}
    )
    return workflow


def start(workflow: RegisteredWorkflow, data_dir: Path, **body: Any) -> dict[str, Any]:
    payload = workflow_tests.start_workflow_tests_payload(workflow.workflow_id, data_dir, body)
    result: dict[str, Any] = payload["result"]
    return result


def sleep_pid(workflow: RegisteredWorkflow) -> int:
    pid_file = workflow.workflow_root / "sleep.pid"
    wait_for(lambda: pid_file.is_file() and pid_file.read_text().strip() != "", "the sleep PID")
    return int(pid_file.read_text().strip())


def process_gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except (OSError, IndexError):
        return True
    return state in {"Z", "X"}


def result_of(workflow: RegisteredWorkflow, data_dir: Path, result_id: str) -> dict[str, Any]:
    payload = workflow_tests.workflow_test_result_payload(workflow.workflow_id, data_dir, result_id)
    result: dict[str, Any] = payload["result"]
    return result


@pytest.mark.parametrize("max_cost", [-1, True, "5"])
def test_a_cost_limit_that_isnt_dollars_is_refused(tmp_path: Path, max_cost: Any) -> None:
    data_dir = tmp_path / "data"
    workflow = sleeper(tmp_path, data_dir)
    with pytest.raises(WorkflowTestError, match="maxCostUsd must be a number of dollars"):
        start(workflow, data_dir, maxCostUsd=max_cost)
    assert workflow_tests._active == {}


def test_a_test_set_with_no_cases_is_refused(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    workflow = sleeper(tmp_path, data_dir)
    workflow_tests.save_workflow_tests_payload(
        workflow.workflow_id, data_dir, {"testSet": {"testSetVersion": 1, "cases": []}}
    )
    with pytest.raises(WorkflowTestError, match="no cases to run"):
        start(workflow, data_dir)
    assert workflow_tests._active == {}


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"caseIds": "waits"}, "caseIds must be a list"),
        ({"caseIds": ["waits", 3]}, "caseIds must be a list"),
        ({"skipJudge": "yes"}, "skipJudge must be true or false"),
    ],
)
def test_bad_case_ids_and_skip_judge_are_refused(
    tmp_path: Path, body: dict[str, Any], message: str
) -> None:
    data_dir = tmp_path / "data"
    workflow = sleeper(tmp_path, data_dir)
    with pytest.raises(WorkflowTestError, match=message):
        start(workflow, data_dir, **body)
    with pytest.raises(WorkflowTestError, match=message):
        workflow_tests.estimate_workflow_tests_payload(workflow.workflow_id, data_dir, body)


def test_a_second_start_of_the_same_workflow_is_refused(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    workflow = sleeper(tmp_path, data_dir)
    first = start(workflow, data_dir, maxCostUsd=5)
    assert first["status"] == "running"
    with pytest.raises(WorkflowTestError, match="already running"):
        start(workflow, data_dir)
    payload = workflow_tests.workflow_tests_payload(workflow.workflow_id, data_dir)
    assert payload["activeResultId"] == first["id"]


def test_four_runs_are_allowed_and_a_fifth_is_refused(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    workflows = [sleeper(tmp_path, data_dir, f"Sleeper {index}") for index in range(5)]
    assert workflow_tests.MAX_ACTIVE_TEST_RUNS == 4
    for workflow in workflows[:4]:
        assert start(workflow, data_dir)["status"] == "running"
    assert len(workflow_tests._active) == 4
    with pytest.raises(WorkflowTestError, match="Too many test runs"):
        start(workflows[4], data_dir)
    assert len(workflow_tests._active) == 4
    assert not (workflows[4].workflow_root / "sleep.pid").exists()


def test_stop_ends_a_running_set_and_its_command(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    workflow = sleeper(tmp_path, data_dir)
    result_id = start(workflow, data_dir)["id"]
    pid = sleep_pid(workflow)
    assert not process_gone(pid)
    with pytest.raises(WorkflowTestError, match="not going"):
        workflow_tests.stop_workflow_tests_payload(workflow.workflow_id, data_dir, "other")

    stopped = workflow_tests.stop_workflow_tests_payload(workflow.workflow_id, data_dir, result_id)
    assert stopped == {"stopped": True, "resultId": result_id}

    wait_for(lambda: result_of(workflow, data_dir, result_id)["status"] != "running", "Stop")
    result = result_of(workflow, data_dir, result_id)
    assert result["status"] == "stopped"
    assert [case["status"] for case in result["cases"]] == ["skipped"]
    wait_for(lambda: not workflow_tests._active, "the run to leave the active map")
    payload = workflow_tests.workflow_tests_payload(workflow.workflow_id, data_dir)
    assert payload["activeResultId"] is None
    wait_for(lambda: process_gone(pid), "the sleep process to end", timeout=10)


def test_stop_all_stops_every_running_set(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    workflows = [sleeper(tmp_path, data_dir, f"Sleeper {index}") for index in range(2)]
    result_ids = [start(workflow, data_dir)["id"] for workflow in workflows]
    pids = [sleep_pid(workflow) for workflow in workflows]

    workflow_tests.stop_all_workflow_tests()

    wait_for(lambda: not workflow_tests._active, "every run to leave the active map")
    for workflow, result_id in zip(workflows, result_ids, strict=True):
        assert result_of(workflow, data_dir, result_id)["status"] == "stopped"
    wait_for(lambda: all(map(process_gone, pids)), "the sleep processes to end", timeout=10)


def test_a_workflow_that_doesnt_compile_reports_an_error(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    workflow = sleeper(tmp_path, data_dir)
    workflow.entrypoint.write_text("Rattish: 1\n\nNode broken:\n  type: nope\n", encoding="utf-8")

    payload = workflow_tests.workflow_tests_payload(workflow.workflow_id, data_dir)

    assert payload["error"].startswith("The workflow doesn't compile")
    assert payload["raw"] is None
    # No declared inputs while it doesn't compile: the case form keeps every input as JSON.
    assert payload["inputs"] is None
    # Nor targets, so the case form doesn't refuse a check's Looks at.
    assert payload["targets"] is None
    assert payload["estimate"] is None and payload["revision"] is None
    assert payload["testSet"]["cases"][0]["id"] == "waits"
    with pytest.raises(WorkflowTestError, match="can't be tested"):
        start(workflow, data_dir)


def test_a_test_set_file_that_isnt_json_reports_an_error_and_its_raw_text(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    workflow = sleeper(tmp_path, data_dir)
    tests_file = workflow.workflow_root / "workflow.tests.json"
    tests_file.write_text("{ not json", encoding="utf-8")

    payload = workflow_tests.workflow_tests_payload(workflow.workflow_id, data_dir)

    assert payload["error"]
    assert payload["raw"] == "{ not json"
    assert payload["testSet"] is None
    with pytest.raises(WorkflowTestError):
        start(workflow, data_dir)


def test_a_test_set_file_that_isnt_text_reports_an_error_without_raw_text(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    workflow = sleeper(tmp_path, data_dir)
    (workflow.workflow_root / "workflow.tests.json").write_bytes(b"\xff\xfe{")

    payload = workflow_tests.workflow_tests_payload(workflow.workflow_id, data_dir)

    assert "not valid JSON" in payload["error"]
    assert payload["raw"] is None


def test_requests_for_unknown_workflows_or_without_a_test_set_are_refused(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    workflow = sleeper(tmp_path, data_dir)
    with pytest.raises(WorkflowTestError, match="is not registered"):
        workflow_tests.workflow_tests_payload("missing", data_dir)
    with pytest.raises(WorkflowTestError, match="needs a testSet"):
        workflow_tests.save_workflow_tests_payload(workflow.workflow_id, data_dir, {})
    with pytest.raises(WorkflowTestError, match="models must be a list"):
        start(workflow, data_dir, models="other")
    assert workflow_tests._active == {}


def test_estimate_returns_the_revision_and_cost_without_starting_a_run(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    workflow = sleeper(tmp_path, data_dir)
    revision = workflow_tests.workflow_tests_payload(workflow.workflow_id, data_dir)["revision"]

    estimate = workflow_tests.estimate_workflow_tests_payload(
        workflow.workflow_id, data_dir, {"expectedRevision": revision, "caseIds": ["waits"]}
    )

    assert estimate["revision"] == revision
    assert estimate["estimate"]["totals"]["cases"] == 1
    assert estimate["variant"] is None
    assert workflow_tests._active == {}
    assert not (workflow.workflow_root / "sleep.pid").exists()


def test_a_run_that_fails_before_its_first_save_is_refused_and_released(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    workflow = sleeper(tmp_path, data_dir)

    async def broken_run(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise OSError("disk full")

    monkeypatch.setattr(workflow_tests, "run_test_set", broken_run)
    with pytest.raises(WorkflowTestError, match="disk full"):
        start(workflow, data_dir)
    wait_for(lambda: not workflow_tests._active, "the failed run to leave the active map")


SHAPED = """Rattish: 1

Workflow:
  name: Shaped
  outputs:
    Summary:
      from: node.Score.output.stdout
      schema: {"type": "string"}
    raw:
      from: node.fetch.output.stdout
      schema: {"type": "string"}

Node fetch:
  type: bash-command
  command: echo cats

Node Score:
  type: bash-command
  command: echo A
"""


def test_the_payload_lists_what_a_check_can_look_at(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    project = tmp_path / "Shaped"
    project.mkdir()
    workflow = create_registered_workflow(project, "Shaped", registry_dir=data_dir)
    workflow.entrypoint.write_text(SHAPED, encoding="utf-8")

    payload = workflow_tests.workflow_tests_payload(workflow.workflow_id, data_dir)

    assert payload["error"] is None
    # Names as the run record keys them, so a suggested target always resolves.
    assert payload["targets"] == [
        "status",
        "error",
        "outputs.raw",
        "outputs.summary",
        "nodes.fetch",
        "nodes.score",
    ]


TYPED_INPUTS = """Rattish: 1

Workflow:
  name: Typed
  inputs:
    topic:
      schema: {"type": "string"}
      required: true
    count:
      schema: {"type": "integer", "minimum": 1}
      default: 3
    tone:
      schema: {"type": "string", "enum": ["plain", "fun"]}
    token:
      schema: {"type": "string", "format": "password"}

Node write:
  type: bash-command
  command: echo hi
"""


def test_the_payload_lists_the_declared_inputs_for_the_case_form(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    project = tmp_path / "Typed"
    project.mkdir()
    workflow = create_registered_workflow(project, "Typed", registry_dir=data_dir)
    workflow.entrypoint.write_text(TYPED_INPUTS, encoding="utf-8")

    payload = workflow_tests.workflow_tests_payload(workflow.workflow_id, data_dir)

    assert payload["error"] is None
    inputs = payload["inputs"]
    assert list(inputs) == ["count", "token", "tone", "topic"]
    assert inputs["topic"]["type"] == "string" and inputs["topic"]["required"] is True
    assert inputs["count"]["type"] == "integer" and inputs["count"]["default"] == 3
    assert inputs["count"]["schema"]["minimum"] == 1
    assert inputs["tone"]["type"] == "enum" and inputs["tone"]["choices"] == ["plain", "fun"]
    assert "default" not in inputs["topic"]
    # A password input is marked, so the form can say its value is stored in the file.
    assert inputs["token"]["password"] is True
    assert "password" not in inputs["topic"]


# --------------------------------------------------------------------------- Add to tests

WITH_INPUTS = """Rattish: 1

Workflow:
  name: Summarize
  inputs:
    topic:
      schema: {"type": "string"}
      required: true
    token:
      schema: {"type": "string", "format": "password"}
      required: false

Node write:
  type: bash-command
  command: write
"""


async def _topic_check(node: Any, context: Any, bindings: Any) -> HandlerResult:
    """The node fails when the topic is "fail", so a test can make a failed run."""
    failed = context.workflow_inputs.get("topic") == "fail"
    result = {"stdout": "ok", "stderr": "", "exit_code": int(failed), "truncated": False}
    return HandlerResult(not failed, result)


def summarize_run(
    tmp_path: Path, data_dir: Path, inputs: dict[str, Any], events: list[dict[str, Any]] | None
) -> tuple[RegisteredWorkflow, RattishRunResult]:
    project = tmp_path / "Summarize"
    project.mkdir(exist_ok=True)
    try:
        workflow = find_registered_workflow("summarize", registry_dir=data_dir)
    except RattishWorkspaceError:
        workflow = create_registered_workflow(project, "Summarize", registry_dir=data_dir)
        workflow.entrypoint.write_text(WITH_INPUTS, encoding="utf-8")
    handlers = NodeHandlerRegistry(
        {**DEFAULT_NODE_HANDLERS._handlers, "raticode.bash_command": _topic_check}
    )

    async def go() -> RattishRunResult:
        return await run_rattish_file(
            workflow.entrypoint,
            data_dir=data_dir,
            handlers=handlers,
            workflow_inputs=inputs,
            trigger_events=events,
        )

    return workflow, anyio.run(go)


def test_add_to_tests_reads_a_runs_inputs_and_events_into_an_unsaved_case(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    events = [{"type": "webhook", "trigger_id": "hook", "payload": {"action": "publish"}}]
    workflow, run = summarize_run(tmp_path, data_dir, {"topic": "cats", "token": "hunter2"}, events)
    assert run.status == "passed"
    run_id = str(run.document["run_id"])
    tests_file = workflow_tests_file(workflow.entrypoint)

    payload = workflow_tests.case_from_run_payload(workflow.workflow_id, data_dir, run_id)

    short_id = run_id.rsplit("-", 1)[1][:6]
    assert payload["case"] == {
        "id": "case-1",
        "name": f"From run {short_id}",
        "inputs": {"topic": "cats"},
        "expectStatus": "passed",
        "checks": [],
        "triggerEvents": events,
    }
    assert payload["run"] == {"id": run_id, "shortId": short_id, "status": "passed"}
    # The password input is left out and named, never read back.
    assert payload["withheldInputs"] == ["token"]
    assert "hunter2" not in repr(payload)
    # Nothing is written until the panel saves the case.
    assert not tests_file.exists()

    # The case saves as it is, and the next one gets the next free ID.
    workflow_tests.save_workflow_tests_payload(
        workflow.workflow_id,
        data_dir,
        {"testSet": {"testSetVersion": 1, "cases": [payload["case"]]}},
    )
    _, failed = summarize_run(tmp_path, data_dir, {"topic": "fail"}, None)
    assert failed.status == "failed"
    second = workflow_tests.case_from_run_payload(
        workflow.workflow_id, data_dir, str(failed.document["run_id"])
    )
    assert second["case"]["id"] == "case-2"
    assert second["case"]["expectStatus"] == "failed"
    assert second["case"]["inputs"] == {"topic": "fail"}
    assert "triggerEvents" not in second["case"]
    assert second["withheldInputs"] == []


def test_add_to_tests_refuses_a_run_without_saved_values_with_run_agains_reason(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    too_many = [{"type": "file", "path": f"/w/{index}"} for index in range(MAX_SAVED_EVENTS + 1)]
    workflow, run = summarize_run(tmp_path, data_dir, {"topic": "cats"}, too_many)
    assert run.document["saved_values"]["saved"] is False
    reason = rattish_rerun_state(run.document)["reason"]
    assert "more than the 256" in reason

    with pytest.raises(WorkflowTestError) as refused:
        workflow_tests.case_from_run_payload(
            workflow.workflow_id, data_dir, str(run.document["run_id"])
        )
    assert str(refused.value) == reason

    with pytest.raises(WorkflowTestError, match="not found"):
        workflow_tests.case_from_run_payload(workflow.workflow_id, data_dir, "no-such-run")
    with pytest.raises(WorkflowTestError, match="Invalid run ID"):
        workflow_tests.case_from_run_payload(workflow.workflow_id, data_dir, "../escape")
    assert not workflow_tests_file(workflow.entrypoint).exists()
