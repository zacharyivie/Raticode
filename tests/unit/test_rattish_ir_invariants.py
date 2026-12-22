"""Each semantic IR invariant refuses a schema-valid tampered copy of a compiled workflow."""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from gofer.rattish import artifacts
from gofer.rattish.diagnostics import RattishCompileError
from gofer.rattish.ir_validation import InvalidRattishIrError, ValidatedRattishIR
from gofer.rattish.runtime import HandlerResult, NodeHandlerRegistry, load_ir
from gofer.rattish.workflow_runtime import execute_workflow

JSON_SCHEMA = "https://json-schema.org/draft/2020-12/schema"
STRING = {"$schema": JSON_SCHEMA, "type": "string"}
INTEGER = {"$schema": JSON_SCHEMA, "type": "integer"}
BOOLEAN = {"$schema": JSON_SCHEMA, "type": "boolean"}
FAKE_FINGERPRINT = "sha256:" + "0" * 64
OTHER_FINGERPRINT = "sha256:" + "1" * 64

# An input with a default, a bash node with a binding, when and otherwise routes, a loop
# with a break, and an output.
WORKFLOW = """Rattish: 1
Workflow:
  name: Invariants
  max-runs: 5
  inputs:
    greeting:
      schema: {"type": "string"}
      default: "hello"
  outputs:
    said:
      from: node.say.output.stdout
      schema: {"type": "string"}
Node say:
  type: bash-command
  command: printf "$GREETING"
  with:
    greeting: input.greeting
  to:
    - repeat when node.say.output.exit_code == 0
    - done otherwise
Node repeat:
  type: loop
  source: {"type":"infinite"}
  needs: say
  to: stop
Node stop:
  type: break
  loop: repeat
  needs: repeat
Node done:
  type: bash-command
  command: echo done
  needs: say
"""


@pytest.fixture(scope="module")
def compiled(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    folder = tmp_path_factory.mktemp("invariants")
    source = folder / "workflow.rattish"
    source.write_text(WORKFLOW, encoding="utf-8")
    result = artifacts.compile_rattish_file(source, data_dir=folder / "data")
    document: dict[str, Any] = json.loads(json.dumps(result.ir))
    return document


def _load(document: dict[str, Any]) -> ValidatedRattishIR:
    compiler = artifacts._compiler(artifacts.rattish_asset_root())
    return load_ir(
        document,
        compiler.ir_validator.schema,
        {contract.node_type: contract.document for contract in compiler.contracts},
        artifacts.provider_contracts(),
    )


def _node(document: dict[str, Any], node_id: str) -> dict[str, Any]:
    return next(node for node in document["nodes"] if node["id"] == node_id)


def test_only_a_matching_local_port_can_supply_a_required_field(tmp_path: Path) -> None:
    source = tmp_path / "workflow.rattish"
    source.write_text(
        "Rattish: 1\nWorkflow:\n  name: Bound\nNode read:\n  type: read-web-page\n"
        '  with:\n    url: "https://example.com/"\n',
        encoding="utf-8",
    )
    result = artifacts.compile_rattish_file(source, data_dir=tmp_path / "data")
    document = json.loads(json.dumps(result.ir))
    assert _load(document) == result.ir
    node = _node(document, "read")
    [binding] = node["bindings"]
    for invalid in (
        [],
        [{**binding, "destination_schema": {"$schema": JSON_SCHEMA}}],
        [{**binding, "delivery": {**binding["delivery"], "name": "other"}}],
    ):
        node["bindings"] = invalid
        with pytest.raises(InvalidRattishIrError):
            _load(document)
    node["bindings"] = [binding]
    for field, value in (("url", ""), ("extra", True), ("max_chars", -1)):
        node["configuration"][field] = value
        with pytest.raises(InvalidRattishIrError, match="configuration is invalid"):
            _load(document)
        del node["configuration"][field]


def test_a_second_binding_cannot_overwrite_a_bound_url(tmp_path: Path) -> None:
    source = tmp_path / "workflow.rattish"
    source.write_text(
        "Rattish: 1\nWorkflow:\n  name: Bound\nNode read:\n  type: read-web-page\n"
        '  with:\n    url: "https://example.com/"\n    value: 42\n',
        encoding="utf-8",
    )
    result = artifacts.compile_rattish_file(source, data_dir=tmp_path / "data")
    document = json.loads(json.dumps(result.ir))
    assert _load(document) == result.ir
    node = _node(document, "read")
    url, value = node["bindings"]
    assert (url["name"], value["name"]) == ("url", "value")
    for kind in ("local_binding", "workflow_input"):
        value["delivery"] = {"kind": kind, "name": "url", "encoding": "identity"}
        for order in ([url, value], [value, url]):
            node["bindings"] = order
            with pytest.raises(InvalidRattishIrError, match="delivery"):
                _load(document)


def test_environment_binding_cannot_replace_a_required_command(compiled: dict[str, Any]) -> None:
    document = copy.deepcopy(compiled)
    node = _node(document, "say")
    del node["configuration"]["command"]
    node["bindings"][0]["name"] = "command"
    with pytest.raises(InvalidRattishIrError, match="command"):
        _load(document)


def _route(target: str, mode: str, predicate: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "target": target,
        "mode": mode,
        "predicate": predicate,
        "eligible_outcomes": ["success", "allowed_failure"],
    }


def _status_reference(node_id: str) -> dict[str, Any]:
    return {
        "kind": "reference",
        "reference": {
            "root": "node",
            "symbol": node_id,
            "channel": "status",
            "path": [],
            "optional": True,
            "schema": {"$schema": JSON_SCHEMA, "enum": ["success", "failure", "cancelled"]},
        },
    }


def _status_comparison(node_id: str, operator: str, value: str) -> dict[str, Any]:
    return {
        "kind": "comparison",
        "operator": operator,
        "left": _status_reference(node_id),
        "right": {"kind": "literal", "value": value, "schema": STRING},
    }


def _greeting(document: dict[str, Any]) -> dict[str, Any]:
    binding: dict[str, Any] = _node(document, "say")["bindings"][0]
    return binding


def _workflow_resolution(output_schema: dict[str, Any]) -> dict[str, Any]:
    return {
        "workflow_id": "child",
        "source_kind": "project_path",
        "source": "child/workflow.rattish",
        "interface_version": 1,
        "interface_fingerprint": FAKE_FINGERPRINT,
        "compilation_fingerprint": OTHER_FINGERPRINT,
        "input_schema": {"$schema": JSON_SCHEMA, "type": "object", "properties": {}},
        "output_schema": output_schema,
    }


def _dependency(kind: str, version: int | None, fingerprint: str) -> dict[str, Any]:
    return {
        "kind": kind,
        "id": "child",
        "version": version,
        "path": None,
        "fingerprint": fingerprint,
    }


def _duplicate_node(document: dict[str, Any]) -> None:
    document["nodes"].append(copy.deepcopy(_node(document, "done")))


def _workflow_id_mismatch(document: dict[str, Any]) -> None:
    document["source"]["workflow_id"] = "someone-else"


def _contract_type(document: dict[str, Any]) -> None:
    _node(document, "done")["contract"]["node_type"] = "loop"


def _contract_dependency(document: dict[str, Any]) -> None:
    _node(document, "done")["contract"]["fingerprint"] = FAKE_FINGERPRINT


def _unknown_needs(document: dict[str, Any]) -> None:
    _node(document, "done")["readiness"]["needs"] = ["ghost"]


def _initial_activation(document: dict[str, Any]) -> None:
    _node(document, "say")["execution"]["initial_activation"] = False


def _start_with_needs(document: dict[str, Any]) -> None:
    _node(document, "done")["execution"]["start_declared"] = True


def _terminal_routes(document: dict[str, Any]) -> None:
    _node(document, "say")["execution"]["finish"] = "pass"


def _finish_fail_allow_fail(document: dict[str, Any]) -> None:
    execution = _node(document, "done")["execution"]
    execution["finish"] = "fail"
    execution["allow_fail"] = True


def _unknown_route_target(document: dict[str, Any]) -> None:
    _node(document, "repeat")["routes"][0]["target"] = "ghost"


def _duplicate_route(document: dict[str, Any]) -> None:
    routes = _node(document, "repeat")["routes"]
    routes.append(copy.deepcopy(routes[0]))


def _failure_route(document: dict[str, Any]) -> None:
    _node(document, "repeat")["routes"].append(
        _route("stop", "conditional", {"kind": "status", "value": "failed"})
    )


def _own_status_failure_route(document: dict[str, Any]) -> None:
    _node(document, "repeat")["routes"].append(
        _route("stop", "conditional", _status_comparison("repeat", "==", "failure"))
    )


def _own_status_not_success_route(document: dict[str, Any]) -> None:
    _node(document, "repeat")["routes"].append(
        _route("stop", "conditional", _status_comparison("repeat", "!=", "success"))
    )


def _two_otherwise_routes(document: dict[str, Any]) -> None:
    _node(document, "say")["routes"].append(_route("repeat", "otherwise", None))


def _unconditional_and_otherwise(document: dict[str, Any]) -> None:
    _node(document, "repeat")["routes"].append(_route("stop", "otherwise", None))


def _duplicate_binding(document: dict[str, Any]) -> None:
    bindings = _node(document, "say")["bindings"]
    bindings.append(copy.deepcopy(bindings[0]))


def _incompatible_binding_schema(document: dict[str, Any]) -> None:
    _greeting(document)["destination_schema"] = INTEGER


def _reference_schema_mismatch(document: dict[str, Any]) -> None:
    _greeting(document)["source"]["reference"]["schema"] = {**STRING, "minLength": 1}


def _optional_binding_without_default(document: dict[str, Any]) -> None:
    _greeting(document)["source"]["reference"]["optional"] = True


def _expression_not_boolean(document: dict[str, Any]) -> None:
    binding = _greeting(document)
    reference = binding["source"]["reference"]
    binding["source"] = {
        "kind": "expression",
        "expression": {"kind": "exists", "reference": reference},
    }


def _expression_uses_status(document: dict[str, Any]) -> None:
    binding = _greeting(document)
    binding["source"] = {"kind": "expression", "expression": {"kind": "status", "value": "failed"}}
    binding["source_schema"] = BOOLEAN


def _literal_violates_schema(document: dict[str, Any]) -> None:
    _greeting(document)["source"] = {"kind": "literal", "value": 5}


def _default_violates_destination(document: dict[str, Any]) -> None:
    binding = _greeting(document)
    binding["destination_schema"] = STRING
    binding["default"] = {"present": True, "value": 5}


def _provider_dependency(document: dict[str, Any]) -> None:
    _node(document, "done")["resolutions"]["provider"] = {
        "provider_id": "codex",
        "contract_version": 1,
        "contract_fingerprint": FAKE_FINGERPRINT,
        "model": "default",
        "effort": "medium",
        "profile": None,
    }


def _workflow_interface_dependency(document: dict[str, Any]) -> None:
    done = _node(document, "done")
    done["resolutions"]["workflow"] = _workflow_resolution(done["output"]["schema"])


def _compiled_workflow_dependency(document: dict[str, Any]) -> None:
    _workflow_interface_dependency(document)
    document["source"]["dependencies"].append(
        _dependency("workflow_interface", 1, FAKE_FINGERPRINT)
    )


def _workflow_output_mismatch(document: dict[str, Any]) -> None:
    _node(document, "done")["resolutions"]["workflow"] = _workflow_resolution(STRING)
    document["source"]["dependencies"] += [
        _dependency("workflow_interface", 1, FAKE_FINGERPRINT),
        _dependency("workflow", None, OTHER_FINGERPRINT),
    ]


def _undeclared_child_input(document: dict[str, Any]) -> None:
    _compiled_workflow_dependency(document)
    document["source"]["dependencies"].append(_dependency("workflow", None, OTHER_FINGERPRINT))
    _node(document, "done")["bindings"].append(
        {
            "name": "extra",
            "source": {"kind": "literal", "value": "x"},
            "source_schema": STRING,
            "destination_schema": STRING,
            "default": {"present": False},
            "delivery": {"kind": "workflow_input", "name": "extra", "encoding": "identity"},
        }
    )


def _break_control_unknown_loop(document: dict[str, Any]) -> None:
    _node(document, "stop")["control"]["loop_node_id"] = "ghost"


def _break_control_not_a_loop(document: dict[str, Any]) -> None:
    _node(document, "stop")["control"]["loop_node_id"] = "done"


def _break_without_control(document: dict[str, Any]) -> None:
    _node(document, "stop")["control"] = None


def _incoming_route_sources(document: dict[str, Any]) -> None:
    _node(document, "done")["readiness"]["incoming_route_sources"] = []


def _source_map(document: dict[str, Any]) -> None:
    del document["source_map"]["nodes"]["done"]


def _duplicate_input(document: dict[str, Any]) -> None:
    inputs = document["workflow"]["inputs"]
    inputs.append(copy.deepcopy(inputs[0]))


def _input_default(document: dict[str, Any]) -> None:
    document["workflow"]["inputs"][0]["default"] = {"present": True, "value": 5}


def _duplicate_output(document: dict[str, Any]) -> None:
    outputs = document["workflow"]["outputs"]
    outputs.append(copy.deepcopy(outputs[0]))


def _secret_output(document: dict[str, Any]) -> None:
    document["workflow"]["outputs"][0]["source"] = {
        "root": "secret",
        "symbol": "token",
        "channel": None,
        "path": [],
        "optional": False,
        "schema": STRING,
    }


def _incompatible_output_schema(document: dict[str, Any]) -> None:
    document["workflow"]["outputs"][0]["schema"] = INTEGER


TAMPERS: dict[str, tuple[Callable[[dict[str, Any]], None], str]] = {
    "duplicate node IDs": (_duplicate_node, "duplicate node IDs: done"),
    "workflow_id mismatch": (_workflow_id_mismatch, "source.workflow_id must equal workflow.id"),
    "contract type": (_contract_type, "node 'done' has a contract for a different node type"),
    "contract dependency": (
        _contract_dependency,
        "node 'done' has no matching node-contract dependency",
    ),
    "unknown needs": (_unknown_needs, "node 'done' needs references unknown node(s): ghost"),
    "initial_activation": (
        _initial_activation,
        "node 'say' initial_activation must be true exactly when needs is empty",
    ),
    "start with needs": (_start_with_needs, "node 'done' declares start and needs"),
    "terminal routes": (_terminal_routes, "terminal node 'say' cannot have routes"),
    "finish-fail with allow_fail": (
        _finish_fail_allow_fail,
        "finish-fail node 'done' cannot allow failure",
    ),
    "unknown route target": (
        _unknown_route_target,
        "node 'repeat' route references unknown node(s): ghost",
    ),
    "duplicate route": (_duplicate_route, "node 'repeat' contains a duplicate route to 'stop'"),
    "when failed without allow_fail": (
        _failure_route,
        "node 'repeat' contains an unreachable failure route",
    ),
    "own status == failure without allow_fail": (
        _own_status_failure_route,
        "node 'repeat' contains an unreachable failure route",
    ),
    "own status != success without allow_fail": (
        _own_status_not_success_route,
        "node 'repeat' contains an unreachable failure route",
    ),
    "two otherwise routes": (
        _two_otherwise_routes,
        "node 'say' contains more than one otherwise route",
    ),
    "unconditional plus otherwise": (
        _unconditional_and_otherwise,
        "node 'repeat' routes unconditionally and otherwise to stop",
    ),
    "duplicate bindings": (_duplicate_binding, "node 'say' contains duplicate bindings"),
    "incompatible binding schema": (
        _incompatible_binding_schema,
        "node 'say' has an incompatible binding schema",
    ),
    "reference schema mismatch": (
        _reference_schema_mismatch,
        "node 'say' binding reference schema is inconsistent",
    ),
    "optional binding without default": (
        _optional_binding_without_default,
        "node 'say' has an optional binding without a default",
    ),
    "expression not Boolean": (
        _expression_not_boolean,
        "node 'say' binding expression is not Boolean",
    ),
    "expression uses status": (
        _expression_uses_status,
        "node 'say' binding expression uses route-only status",
    ),
    "literal violates source schema": (
        _literal_violates_schema,
        "node 'say' binding literal violates its source schema",
    ),
    "default violates destination schema": (
        _default_violates_destination,
        "node 'say' binding default violates its destination schema",
    ),
    "provider dependency": (
        _provider_dependency,
        "node 'done' has no matching provider-contract dependency",
    ),
    "workflow-interface dependency": (
        _workflow_interface_dependency,
        "node 'done' has no matching workflow-interface dependency",
    ),
    "compiled-workflow dependency": (
        _compiled_workflow_dependency,
        "node 'done' has no matching compiled-workflow dependency",
    ),
    "workflow output mismatch": (
        _workflow_output_mismatch,
        "node 'done' output does not match its workflow resolution",
    ),
    "undeclared child workflow input": (
        _undeclared_child_input,
        "node 'done' binds an undeclared child workflow input",
    ),
    "break control unknown loop": (
        _break_control_unknown_loop,
        "node 'stop' break control references unknown node(s): ghost",
    ),
    "break control not a loop": (
        _break_control_not_a_loop,
        "node 'stop' has invalid break control",
    ),
    "break without control": (_break_without_control, "break node 'stop' has no break control"),
    "incoming_route_sources": (
        _incoming_route_sources,
        "node 'done' incoming_route_sources do not match the route graph",
    ),
    "source_map": (_source_map, "source_map.nodes must contain exactly the compiled node IDs"),
    "duplicate inputs": (_duplicate_input, "workflow contains duplicate input names"),
    "input default": (_input_default, "workflow input 'greeting' default violates its schema"),
    "duplicate outputs": (_duplicate_output, "workflow contains duplicate output names"),
    "secret-rooted output": (
        _secret_output,
        "workflow output 'said' uses execution-local or secret reference",
    ),
    "incompatible output schema": (
        _incompatible_output_schema,
        "workflow output 'said' source violates its public schema",
    ),
}


def test_untouched_compiled_ir_loads(compiled: dict[str, Any]) -> None:
    assert isinstance(_load(copy.deepcopy(compiled)), ValidatedRattishIR)


@pytest.mark.parametrize("case", list(TAMPERS))
def test_tampered_ir_is_refused(compiled: dict[str, Any], case: str) -> None:
    tamper, message = TAMPERS[case]
    document = copy.deepcopy(compiled)
    tamper(document)

    expected = f"Invalid Rattish IR invariant: {message}."
    with pytest.raises(InvalidRattishIrError, match=f"^{re.escape(expected)}$"):
        _load(document)


@pytest.mark.parametrize(
    "predicate",
    [
        _status_comparison("say", "==", "failure"),
        _status_comparison("repeat", "==", "success"),
        _status_comparison("repeat", "!=", "failure"),
        {"kind": "not", "operand": _status_comparison("repeat", "==", "failure")},
    ],
    ids=["other node's status", "own success", "own not failure", "not own failure"],
)
def test_status_comparisons_that_cannot_match_own_failure_load(
    compiled: dict[str, Any], predicate: dict[str, Any]
) -> None:
    document = copy.deepcopy(compiled)
    _node(document, "repeat")["routes"].append(_route("stop", "conditional", predicate))

    assert isinstance(_load(document), ValidatedRattishIR)


def test_status_comparison_failure_route_loads_with_allow_fail(compiled: dict[str, Any]) -> None:
    document = copy.deepcopy(compiled)
    _own_status_failure_route(document)
    _node(document, "repeat")["execution"]["allow_fail"] = True

    assert isinstance(_load(document), ValidatedRattishIR)


def test_cached_artifact_with_duplicate_node_is_compiled_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with artifacts._validated_artifacts_lock:
        artifacts._validated_artifacts.clear()
    errors: list[Exception] = []
    original_load_ir = artifacts.load_ir

    def recorded_load_ir(*args: Any, **kwargs: Any) -> Any:
        try:
            return original_load_ir(*args, **kwargs)
        except Exception as exc:
            errors.append(exc)
            raise

    monkeypatch.setattr(artifacts, "load_ir", recorded_load_ir)
    source = tmp_path / "workflow.rattish"
    source.write_text(WORKFLOW, encoding="utf-8")
    data_dir = tmp_path / "data"
    assert not artifacts.compile_rattish_file(source, data_dir=data_dir).cache_hit
    [path] = list(data_dir.rglob("*.json"))
    cached = json.loads(path.read_text(encoding="utf-8"))
    nodes = cached["ir"]["nodes"]
    nodes.append(copy.deepcopy(nodes[0]))
    path.write_text(json.dumps(cached), encoding="utf-8")

    result = artifacts.compile_rattish_file(source, data_dir=data_dir)

    assert not result.cache_hit
    assert [str(error) for error in errors] == [
        f"Invalid Rattish IR invariant: duplicate node IDs: {nodes[0]['id']}."
    ]
    assert len({node["id"] for node in result.ir["nodes"]}) == len(result.ir["nodes"]) == 4
    rewritten = json.loads(path.read_text(encoding="utf-8"))
    assert len(rewritten["ir"]["nodes"]) == 4


STATUS_ROUTE_WORKFLOW = """Rattish: 1
Workflow:
  name: Status route
Node check:
  type: bash-command
  command: echo check
  to: a
Node a:
  type: bash-command
  command: exit 1
  needs: check
{allow_fail}  to:
    - b when {condition}
Node b:
  type: bash-command
  command: echo b
  needs: a
"""


def _compile_status_route(tmp_path: Path, condition: str, *, allow_fail: bool = False) -> Any:
    source = STATUS_ROUTE_WORKFLOW.format(
        condition=condition, allow_fail="  allow-fail: true\n" if allow_fail else ""
    )
    return artifacts.compile_rattish_source(
        source, tmp_path / "workflow.rattish", data_dir=tmp_path / "data"
    )


@pytest.mark.parametrize(
    "condition",
    [
        'node.a.status == "failure"',
        'node.a.status != "success"',
        '"failure" == node.a.status',
        'not (node.a.status == "success")',
        'node.a.status == "failure" and node.check.status == "success"',
    ],
)
def test_own_status_failure_comparison_needs_allow_fail(tmp_path: Path, condition: str) -> None:
    with pytest.raises(RattishCompileError) as caught:
        _compile_status_route(tmp_path, condition)

    assert "RATTISH_UNREACHABLE_FAILURE_ROUTE" in {
        diagnostic.code for diagnostic in caught.value.diagnostics
    }


@pytest.mark.parametrize(
    "condition",
    [
        'node.check.status == "failure"',
        'node.a.status == "success"',
        'node.a.status != "failure"',
        'not (node.a.status == "failure")',
    ],
)
def test_status_comparisons_that_cannot_match_own_failure_still_compile(
    tmp_path: Path, condition: str
) -> None:
    result = _compile_status_route(tmp_path, condition)

    assert "RATTISH_UNREACHABLE_FAILURE_ROUTE" not in {
        diagnostic.code for diagnostic in result.diagnostics
    }


@pytest.mark.anyio
async def test_own_status_failure_route_with_allow_fail_compiles_and_runs(tmp_path: Path) -> None:
    result = _compile_status_route(tmp_path, 'node.a.status == "failure"', allow_fail=True)
    ran: list[str] = []

    async def fake_bash(node: Any, context: Any, bindings: Any) -> HandlerResult:
        _ = context, bindings
        ran.append(node["id"])
        failed = node["id"] == "a"
        return HandlerResult(
            not failed,
            {"stdout": "", "stderr": "", "exit_code": int(failed), "truncated": False},
        )

    run = await execute_workflow(
        result.ir, handlers=NodeHandlerRegistry({"raticode.bash_command": fake_bash})
    )

    assert run.outcome == "pass"
    assert ran == ["check", "a", "b"]


@pytest.mark.parametrize(
    ("operator", "literal", "status_on_left", "holds"),
    [
        ("==", "failure", True, True),
        ("==", "success", True, False),
        ("!=", "success", False, True),
        ("!=", "failure", True, False),
        ("==", 0, True, False),
        ("!=", 0, True, True),
        ("<", "success", True, True),
        (">=", "success", True, False),
        ("contains", "fail", True, True),
        ("contains", "pass", True, False),
        ("contains", ["failure", "cancelled"], False, True),
        ("contains", ["success"], False, False),
        ("matches", "^fail", True, True),
        ("matches", "(", True, False),
        ("matches", "^fail", False, False),
        ("<", 3, True, False),
    ],
)
def test_status_comparison_holds_like_a_route_compares_json(
    operator: str, literal: Any, status_on_left: bool, holds: bool
) -> None:
    from gofer.rattish.ir_validation import status_comparison_holds

    assert (
        status_comparison_holds(operator, "failure", literal, status_on_left=status_on_left)
        is holds
    )
