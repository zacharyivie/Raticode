"""Routes from an approval gate that go ahead after a rejection get a warning."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from gofer.cli.main import app
from gofer.rattish.compiler import CompileContext, RattishCompiler
from gofer.rattish.diagnostics import RattishDiagnostic
from gofer.rattish.provider_contracts import load_provider_contracts

PROJECT_ROOT = Path(__file__).parents[2]
RATTISH_ROOT = PROJECT_ROOT / "rattish"
CODE = "RATTISH_APPROVAL_ROUTE_IGNORES_ANSWER"

GATE = """Rattish: 1
Workflow:
  name: Gate
Node approve:
  type: approval-gate
  message: Ship it?
{extra}
  to:
{routes}
Node publish:
  type: bash-command
  command: echo publish
  needs: approve
  finish: pass
Node discard:
  type: bash-command
  command: echo discard
  start: true
  finish: pass
"""


def _compiler() -> RattishCompiler:
    return RattishCompiler.from_paths(
        schema_root=RATTISH_ROOT / "schemas",
        contract_paths=sorted((RATTISH_ROOT / "contracts").glob("*.json")),
    )


def _warnings(routes: list[str], tmp_path: Path, extra: str = "") -> list[RattishDiagnostic]:
    compiler = _compiler()
    providers = load_provider_contracts(
        RATTISH_ROOT / "schemas" / "provider-contract.schema.json",
        sorted((RATTISH_ROOT / "providers").glob("*.json")),
    )
    source = GATE.format(extra=extra, routes="\n".join(f"    - {route}" for route in routes))
    result = compiler.compile(
        source, CompileContext("gate", tmp_path, provider_contracts=providers)
    )
    return [item for item in result.diagnostics if item.code == CODE]


def test_unconditional_route_from_gate_warns_with_the_guarded_fix(tmp_path: Path) -> None:
    [warning] = _warnings(["publish"], tmp_path)
    assert warning.severity == "warning"
    assert warning.details == {"node": "approve", "target": "publish"}
    assert "'publish'" in warning.message and "rejection" in warning.message
    assert warning.suggestions == (
        "Write 'publish when node.approve.output.approved' to run it only after an approval.",
    )


@pytest.mark.parametrize(
    ("routes", "warned"),
    [
        # Reading the gate's own answer is what makes a route safe.
        (["publish when node.approve.output.approved"], []),
        (['publish when node.approve.output.decision == "approved"'], []),
        (["publish when not node.approve.output.approved"], []),
        # An otherwise after a guarded route is the rejection branch.
        (["publish when node.approve.output.approved", "discard otherwise"], []),
        # Conditions that never read the answer go ahead after a rejection too.
        (["publish when succeeded"], ["publish"]),
        (['publish when node.approve.status == "success"'], ["publish"]),
        (["publish when succeeded", "discard otherwise"], ["publish", "discard"]),
        (["publish when node.approve.output.approved", "discard"], ["discard"]),
    ],
)
def test_gate_routes_warn_unless_they_read_the_answer(
    routes: list[str], warned: list[str], tmp_path: Path
) -> None:
    assert [item.details["target"] for item in _warnings(routes, tmp_path)] == warned


def test_failure_route_from_gate_does_not_warn(tmp_path: Path) -> None:
    routes = ["publish when node.approve.output.approved", "discard when failed"]
    assert _warnings(routes, tmp_path, extra="  allow-fail: true") == []


def test_rattish_check_prints_the_gate_warning(tmp_path: Path) -> None:
    workflow = tmp_path / "workflow.rattish"
    workflow.write_text(GATE.format(extra="", routes="    - publish"), encoding="utf-8")
    result = CliRunner().invoke(app, ["rattish", "check", str(workflow)])
    assert result.exit_code == 0, result.output
    assert f"warning {CODE}" in result.output
    assert "'publish'" in result.output
    assert "when node.approve.output.approved" in result.output

    starter = RATTISH_ROOT / "starters" / "webhook-approval" / "workflow.rattish"
    clean = CliRunner().invoke(app, ["rattish", "check", str(starter)])
    assert clean.exit_code == 0, clean.output
    assert "warning" not in clean.output


def test_conformance_fixture_pins_the_gate_warning() -> None:
    fixture = RATTISH_ROOT / "conformance" / "warnings" / "approval-route-ignores-answer"
    result = _compiler().compile(
        (fixture / "workflow.rattish").read_text(),
        CompileContext("approval-route-warning", Path("/fixture/project")),
    )
    expected = json.loads((fixture / "expected-diagnostics.json").read_text())
    assert [item.to_json() for item in result.diagnostics] == expected
