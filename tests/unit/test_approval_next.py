"""A waiting approval gate says what each answer runs next."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import anyio
import pytest

from gofer.core.approvals import ApprovalRequest, ApprovalStore
from gofer.rattish.runtime import execute_node
from gofer.ui.api import list_workflow_approvals_payload
from tests.unit.test_rattish_remaining_nodes import compile_source

WORKFLOW = "remaining-nodes"

GATE = """Rattish: 1
Workflow:
  name: Gate
{inputs}Node g:
  type: approval-gate
  message: Ship it?
{gate}
{routes}
Node act:
  type: bash-command
  command: echo act
Node record:
  type: bash-command
  command: echo record
Node publish:
  type: bash-command
  command: echo publish
"""


GO_INPUT = """  inputs:
    go:
      schema: {"type": "boolean"}
      default: true
"""


def _source(routes: list[str], gate: str = "", inputs: str = "") -> str:
    lines = "  to:\n" + "\n".join(f"    - {route}" for route in routes) if routes else ""
    return GATE.format(routes=lines, gate=gate, inputs=inputs)


async def _waiting_payload(tmp_path: Path, source: str) -> dict[str, Any]:
    """Start the gate, read the approvals payload while it waits, then answer it."""
    ir = compile_source(source, tmp_path)
    data = tmp_path / "data"
    store = ApprovalStore(data)
    seen: dict[str, dict[str, Any]] = {}

    async def run() -> None:
        await execute_node(ir, "g", data_dir=data, approval_store=store, run_id="run1")

    async with anyio.create_task_group() as group:
        group.start_soon(run)
        while not store.list_pending():
            await anyio.sleep(0.01)
        [seen["payload"]] = list_workflow_approvals_payload(WORKFLOW, data)["approvals"]
        request = store.get(WORKFLOW, "run1", "g")
        assert request is not None
        if request.options:
            store.decide(WORKFLOW, "run1", "g", choice=request.options[0])
        else:
            store.decide(WORKFLOW, "run1", "g", "approved")
    return seen["payload"]


def _by_answer(payload: dict[str, Any]) -> dict[str, tuple[list[str], list[str]]]:
    return {
        str(step.get("option") or step["answer"]): (step["runs"], step["mayRun"])
        for step in payload["next"]
    }


@pytest.mark.anyio
async def test_guarded_route_runs_on_approve_and_otherwise_on_reject(tmp_path: Path) -> None:
    payload = await _waiting_payload(
        tmp_path, _source(["act when node.g.output.approved", "record otherwise"])
    )
    assert payload["next"] == [
        {"answer": "approve", "runs": ["act"], "mayRun": []},
        {"answer": "reject", "runs": ["record"], "mayRun": []},
    ]


@pytest.mark.anyio
async def test_unguarded_route_runs_after_either_answer(tmp_path: Path) -> None:
    payload = await _waiting_payload(tmp_path, _source(["publish"]))
    assert _by_answer(payload) == {"approve": (["publish"], []), "reject": (["publish"], [])}


@pytest.mark.anyio
async def test_gate_without_routes_ends_the_run_for_every_answer(tmp_path: Path) -> None:
    payload = await _waiting_payload(tmp_path, _source([]))
    assert _by_answer(payload) == {"approve": ([], []), "reject": ([], [])}


@pytest.mark.anyio
async def test_each_option_and_the_timeout_get_their_own_targets(tmp_path: Path) -> None:
    gate = """  options:
    - Stable
    - Beta
    - Cancel
  reject-options:
    - Cancel
  decision-timeout: 1h
  timeout-decision: reject"""
    routes = [
        'act when node.g.output.choice == "Stable"',
        'publish when node.g.output.choice == "Beta" or node.g.output.choice == "Stable"',
        "record when not node.g.output.approved",
    ]
    payload = await _waiting_payload(tmp_path, _source(routes, gate=gate))
    assert payload["next"] == [
        {"answer": "option", "option": "Stable", "runs": ["act", "publish"], "mayRun": []},
        {"answer": "option", "option": "Beta", "runs": ["publish"], "mayRun": []},
        {"answer": "option", "option": "Cancel", "runs": ["record"], "mayRun": []},
        {"answer": "timeout", "runs": ["record"], "mayRun": []},
    ]


@pytest.mark.anyio
async def test_condition_that_reads_more_than_the_answer_may_run(tmp_path: Path) -> None:
    routes = [
        "act when node.g.output.approved and input.go",
        "publish when node.g.output.approved",
        "record otherwise",
    ]
    payload = await _waiting_payload(tmp_path, _source(routes, inputs=GO_INPUT))
    # On Approve act may run and publish runs. On Reject the and is already false and
    # publish doesn't match, so the otherwise runs for sure.
    assert _by_answer(payload) == {
        "approve": (["publish"], ["act"]),
        "reject": (["record"], []),
    }


@pytest.mark.anyio
async def test_otherwise_may_run_when_an_earlier_condition_is_unknown(tmp_path: Path) -> None:
    routes = ["act when input.go", "record otherwise"]
    payload = await _waiting_payload(tmp_path, _source(routes, inputs=GO_INPUT))
    assert _by_answer(payload) == {
        "approve": ([], ["act", "record"]),
        "reject": ([], ["act", "record"]),
    }


@pytest.mark.anyio
async def test_condition_on_the_typed_reply_may_run(tmp_path: Path) -> None:
    gate = "  reply: optional"
    routes = ['act when node.g.output.reply == "go"']
    payload = await _waiting_payload(tmp_path, _source(routes, gate=gate))
    assert _by_answer(payload) == {"approve": ([], ["act"]), "reject": ([], ["act"])}


def test_requests_saved_before_next_existed_load_without_it() -> None:
    legacy = ApprovalRequest.from_dict({"workflowId": "w", "runId": "r", "nodeId": "n"})
    assert legacy.next_steps == []
    request = ApprovalRequest("w", "r", "n", "Ship?", next_steps=[{"answer": "approve"}])
    assert ApprovalRequest.from_dict(request.to_dict()).next_steps == [{"answer": "approve"}]
