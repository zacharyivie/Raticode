from __future__ import annotations

import copy
import json
import urllib.request
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator  # type: ignore[import-untyped]

from gofer.rattish import runtime as rattish_runtime
from gofer.rattish.artifacts import compile_rattish_file
from gofer.rattish.compiler import CompileContext, RattishCompiler
from gofer.rattish.diagnostics import RattishCompileError
from gofer.rattish.ir_validation import InvalidRattishIrError, ValidatedRattishIR
from gofer.rattish.preflight import run_preflight
from gofer.rattish.provider_contracts import load_provider_contracts
from gofer.rattish.runtime import (
    HandlerResult,
    NodeHandlerRegistry,
    RuntimeErrorInfo,
    execute_node,
    load_ir,
)
from gofer.rattish.schema_compat import instance_matches_schema, schema_accepts_schema
from gofer.rattish.workflow_runtime import execute_workflow

PROJECT_ROOT = Path(__file__).parents[2]
RATTISH_ROOT = PROJECT_ROOT / "rattish"


def compile_source(source: str, project_root: Path) -> dict[str, Any]:
    compiler = RattishCompiler.from_paths(
        schema_root=RATTISH_ROOT / "schemas",
        contract_paths=sorted((RATTISH_ROOT / "contracts").glob("*.json")),
    )
    providers = load_provider_contracts(
        RATTISH_ROOT / "schemas" / "provider-contract.schema.json",
        sorted((RATTISH_ROOT / "providers").glob("*.json")),
    )
    return compiler.compile(
        source,
        CompileContext("hardening", project_root, provider_contracts=providers),
    ).ir


def diagnostic_codes(source: str, project_root: Path) -> set[str]:
    with pytest.raises(RattishCompileError) as caught:
        compile_source(source, project_root)
    return {item.code for item in caught.value.diagnostics}


@pytest.mark.anyio
async def test_with_defines_locals_for_configuration_templates_and_expressions(
    tmp_path: Path,
) -> None:
    ir = compile_source(
        """Rattish: 1
Workflow:
  name: Local bindings
Node writer:
  type: agent
  provider: codex
  output-schema: {
    "type": "object",
    "properties": {
      "content": {"type": "string"},
      "coverage": {"type": "integer"},
      "people": {"type": "array", "items": {"type": "string"}}
    },
    "required": ["content", "coverage", "people"],
    "additionalProperties": false
  }
  prompt: Write a review
  to: approve
Node approve:
  type: approval-gate
  with:
    cat: node.writer.output.content
    all-good: node.writer.output.coverage > 80
    people: node.writer.output.people
  message: What should I do? {{cat}} Approved={{all-good}}
  approvers: "{{people}}"
  needs: writer
""",
        tmp_path,
    )
    captured: dict[str, Any] = {}

    async def handler(node, context, bindings):
        _ = context
        captured["configuration"] = node["configuration"]
        captured["bindings"] = bindings.local
        return HandlerResult(
            True,
            {
                "decision": "approved",
                "approved": True,
                "decided_by": "test",
                "notes": "",
                "message": node["configuration"]["message"],
                "subject": None,
                "choice": None,
                "reply": "",
            },
        )

    result = await execute_node(
        ir,
        "approve",
        node_outputs={"writer": {"content": "cat", "coverage": 81, "people": ["owner", "release"]}},
        handlers=NodeHandlerRegistry({"raticode.approval_gate": handler}),
    )

    assert result.outcome == "success"
    assert captured["configuration"]["message"] == "What should I do? cat Approved=true"
    assert captured["configuration"]["approvers"] == ["owner", "release"]
    assert captured["bindings"] == {
        "all-good": True,
        "cat": "cat",
        "people": ["owner", "release"],
    }


@pytest.mark.anyio
async def test_matching_with_local_satisfies_required_node_configuration(
    tmp_path: Path,
) -> None:
    ir = compile_source(
        """Rattish: 1
Workflow:
  name: Dynamic input
Node writer:
  type: agent
  provider: codex
  prompt: Write a question
  to: approve
Node approve:
  type: approval-gate
  with:
    message: node.writer.output
  needs: writer
""",
        tmp_path,
    )

    async def handler(node, context, bindings):
        _ = node, context
        message = bindings.local["message"]
        return HandlerResult(
            True,
            {
                "decision": "approved",
                "approved": True,
                "decided_by": "test",
                "notes": "",
                "message": message,
                "subject": None,
                "choice": None,
                "reply": "",
            },
        )

    result = await execute_node(
        ir,
        "approve",
        node_outputs={"writer": "Ship it?"},
        handlers=NodeHandlerRegistry({"raticode.approval_gate": handler}),
    )

    assert result.outcome == "success"
    assert result.output["message"] == "Ship it?"


def test_exact_template_value_must_match_configuration_schema(tmp_path: Path) -> None:
    source = """Rattish: 1
Workflow:
  name: Typed template
Node writer:
  type: agent
  provider: codex
  prompt: Name one person
  to: approve
Node approve:
  type: approval-gate
  with:
    person: node.writer.output
  message: Continue?
  approvers: "{{person}}"
  needs: writer
"""

    assert "RATTISH_TEMPLATE_TYPE_MISMATCH" in diagnostic_codes(source, tmp_path)


def test_agent_default_string_output_rejects_member_selector(tmp_path: Path) -> None:
    source = """Rattish: 1
Workflow:
  name: Invalid agent selector
Node writer:
  type: agent
  provider: codex
  prompt: Say cat
  to: approve
Node approve:
  type: approval-gate
  with:
    cat: node.writer.output.content
  message: What should I do? {{cat}}
  needs: writer
"""

    assert "RATTISH_INVALID_JSON_SELECTOR" in diagnostic_codes(source, tmp_path)


@pytest.mark.anyio
async def test_binding_resolution_failure_returns_node_failure(tmp_path: Path) -> None:
    ir = compile_source(
        """Rattish: 1
Workflow:
  name: Defensive binding failure
Node writer:
  type: agent
  provider: codex
  output-schema: {
    "type": "object",
    "properties": {"content": {"type": "string"}},
    "required": ["content"],
    "additionalProperties": false
  }
  prompt: Say cat
  to: approve
Node approve:
  type: approval-gate
  with:
    cat: node.writer.output.content
  message: What should I do? {{cat}}
  needs: writer
""",
        tmp_path,
    )

    result = await execute_node(ir, "approve", node_outputs={"writer": "cat"})

    assert result.outcome == "failure"
    assert result.error is not None
    assert result.error.code == "RATTISH_RUNTIME_CONFIGURATION_ERROR"


@pytest.mark.anyio
async def test_dynamic_project_path_defers_preflight_and_resolves_at_runtime(
    tmp_path: Path,
) -> None:
    (tmp_path / "input.txt").write_text("dynamic", encoding="utf-8")
    ir = compile_source(
        """Rattish: 1
Workflow:
  name: Dynamic path
  inputs:
    source-path:
      schema: {"type": "string", "minLength": 1}
      required: true
Node read:
  type: read-file
  with:
    selected-path: input.source-path
  path: "{{selected-path}}"
""",
        tmp_path,
    )

    preflight = run_preflight(ir)
    result = await execute_node(ir, "read", workflow_inputs={"source-path": "input.txt"})

    assert preflight.ready
    assert result.outcome == "success"
    assert result.output["content"] == "dynamic"


def test_non_direct_dominating_output_does_not_require_default(tmp_path: Path) -> None:
    ir = compile_source(
        """Rattish: 1
Workflow:
  name: ancestor
Node a:
  type: bash-command
  command: echo a
  to: b
Node b:
  type: bash-command
  command: echo b
  needs: a
  to: c
Node c:
  type: bash-command
  command: echo "$UPSTREAM"
  needs: b
  with:
    upstream: node.a.output.stdout
""",
        tmp_path,
    )

    binding = next(node for node in ir["nodes"] if node["id"] == "c")["bindings"][0]
    assert binding["source"]["reference"]["optional"] is False


def test_status_and_error_references_follow_channel_availability(tmp_path: Path) -> None:
    guaranteed_status = compile_source(
        """Rattish: 1
Workflow:
  name: guaranteed status
Node producer:
  type: bash-command
  command: echo producer
  to: consumer
Node consumer:
  type: bash-command
  command: echo "$STATE"
  needs: producer
  with:
    state: node.producer.status
""",
        tmp_path,
    )
    binding = next(node for node in guaranteed_status["nodes"] if node["id"] == "consumer")[
        "bindings"
    ][0]
    assert binding["source"]["reference"]["optional"] is False

    optional_status = """Rattish: 1
Workflow:
  name: optional status
Node producer:
  type: bash-command
  command: echo producer
Node consumer:
  type: bash-command
  command: echo "$STATE"
  with:
    state: node.producer.status
"""
    assert "RATTISH_BINDING_DEFAULT_REQUIRED" in diagnostic_codes(optional_status, tmp_path)

    optional_error = """Rattish: 1
Workflow:
  name: optional error
Node producer:
  type: bash-command
  command: echo producer
  to: consumer
Node consumer:
  type: bash-command
  command: echo "$FAILURE"
  needs: producer
  with:
    failure: node.producer.error
"""
    assert "RATTISH_BINDING_DEFAULT_REQUIRED" in diagnostic_codes(optional_error, tmp_path)


def test_compiler_rejects_needs_across_independent_loop_lineages(tmp_path: Path) -> None:
    source = """Rattish: 1
Workflow:
  name: disjoint loops
Node loop-a:
  type: loop
  source: {"type":"count","count":1}
  to: a
Node loop-b:
  type: loop
  source: {"type":"count","count":1}
  to: b
Node a:
  type: bash-command
  command: echo a
  needs:
    - loop-a
    - b
Node b:
  type: bash-command
  command: echo b
  needs: loop-b
"""

    assert "RATTISH_INCOMPATIBLE_ACTIVATION_LINEAGE" in diagnostic_codes(source, tmp_path)


@pytest.mark.anyio
async def test_runtime_does_not_read_outputs_from_another_loop_lineage(tmp_path: Path) -> None:
    source = """Rattish: 1
Workflow:
  name: isolated values
Node loop-a:
  type: loop
  source: {"type":"count","count":1}
  to: delay
Node loop-b:
  type: loop
  source: {"type":"count","count":1}
  to: producer
Node delay:
  type: bash-command
  command: sleep 0.1
  needs: loop-a
  to: consumer
Node producer:
  type: bash-command
  command: echo wrong-lineage
  needs: loop-b
Node consumer:
  type: bash-command
  command: printf %s "$EXTERNAL"
  needs: delay
  with:
    external:
      from: node.producer.output.stdout
      default: default-value
"""

    result = await execute_workflow(compile_source(source, tmp_path))

    assert result.outcome == "pass"
    assert result.latest_node_outputs["consumer"]["stdout"] == "default-value"


@pytest.mark.anyio
async def test_concurrent_loop_iterations_keep_separate_values(tmp_path: Path) -> None:
    ir = compile_source(
        """Rattish: 1
Workflow:
  name: concurrent iteration values
Node repeat:
  type: loop
  source: {"type":"count","count":2,"max-concurrency":2}
  to: producer
Node producer:
  type: bash-command
  command: printf %s "$INDEX"
  needs: repeat
  to: consumer
  with:
    index: node.repeat.output.index
Node consumer:
  type: bash-command
  command: printf %s "$VALUE"
  needs: producer
  with:
    value: node.producer.output.stdout
""",
        tmp_path,
    )

    result = await execute_workflow(ir)

    consumer_values = {
        record.result.output["stdout"] for record in result.runs if record.node_id == "consumer"
    }
    assert result.outcome == "pass"
    assert consumer_values == {"0", "1"}


@pytest.mark.anyio
async def test_nested_loop_iterations_inherit_ordered_parent_values(tmp_path: Path) -> None:
    ir = compile_source(
        """Rattish: 1
Workflow:
  name: nested iteration values
Node outer:
  type: loop
  source: {"type":"count","count":2,"max-concurrency":2}
  to: inner
Node inner:
  type: loop
  source: {"type":"count","count":2,"max-concurrency":2}
  needs: outer
  to: capture
Node capture:
  type: bash-command
  command: printf '%s:%s' "$OUTER_INDEX" "$INNER_INDEX"
  needs: inner
  with:
    outer-index: node.outer.output.index
    inner-index: node.inner.output.index
""",
        tmp_path,
    )

    result = await execute_workflow(ir)

    captured = {
        record.result.output["stdout"] for record in result.runs if record.node_id == "capture"
    }
    assert result.outcome == "pass"
    assert captured == {"0:0", "0:1", "1:0", "1:1"}


@pytest.mark.anyio
async def test_cycle_routes_after_an_allowed_failure(tmp_path: Path) -> None:
    ir = compile_source(
        """Rattish: 1
Workflow:
  name: allowed failure cycle
Node retry:
  type: bash-command
  command: retry
  allow-fail: true
  to: inspect
Node inspect:
  type: bash-command
  command: inspect
  needs: retry
  to:
    - retry when node.retry.status == "failure"
""",
        tmp_path,
    )
    calls = 0

    async def handler(node, context, bindings):
        nonlocal calls
        _ = context, bindings
        if node["id"] == "retry":
            calls += 1
            if calls == 1:
                return HandlerResult(
                    False,
                    {"stdout": "", "stderr": "", "exit_code": 1},
                    RuntimeErrorInfo("command", "TEST_RETRY", "retry once"),
                )
        return HandlerResult(
            True,
            {"stdout": node["id"], "stderr": "", "exit_code": 0, "truncated": False},
        )

    result = await execute_workflow(
        ir,
        handlers=NodeHandlerRegistry({"raticode.bash_command": handler}),
    )

    assert result.outcome == "pass"
    assert calls == 2


@pytest.mark.anyio
async def test_trigger_and_environment_secret_references(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("DEPLOY_TOKEN", "private")
    source = """Rattish: 1
Workflow:
  name: runtime context
Node inspect:
  type: bash-command
  command: printf '%s|%s' "$TOKEN" "$EVENTS"
  with:
    token: secret["DEPLOY_TOKEN"]
    events: trigger.events
"""
    ir = compile_source(source, tmp_path)

    assert run_preflight(ir, data_dir=tmp_path / "data").ready
    result = await execute_workflow(ir, trigger_events=[{"kind": "modified"}])

    assert result.outcome == "pass"
    assert result.latest_node_outputs["inspect"]["stdout"] == ('[REDACTED]|[{"kind":"modified"}]')
    assert "private" not in json.dumps(ir)


def test_removed_reference_aliases_report_a_semantic_error(tmp_path: Path) -> None:
    for reference in ("workflow.value", "loop.item"):
        source = f"""Rattish: 1
Workflow:
  name: removed root
Node inspect:
  type: bash-command
  command: echo value
  with:
    value:
      from: {reference}
      default: none
"""
        assert "RATTISH_REFERENCE_ROOT_REMOVED" in diagnostic_codes(source, tmp_path)


@pytest.mark.anyio
async def test_secret_redaction_covers_overlapping_values_and_object_keys(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("SHORT_TOKEN", "private")
    monkeypatch.setenv("LONG_TOKEN", "private-suffix")
    ir = compile_source(
        """Rattish: 1
Workflow:
  name: secret redaction
Node inspect:
  type: bash-command
  command: inspect
  with:
    a-short: secret["SHORT_TOKEN"]
    b-long: secret["LONG_TOKEN"]
""",
        tmp_path,
    )

    async def handler(node, context, bindings):
        secret = bindings.local["b-long"]
        return HandlerResult(
            False,
            {"stdout": secret, "stderr": "", "exit_code": 1, secret: [{secret: secret}]},
            RuntimeErrorInfo("command", "TEST_SECRET", secret, {secret: secret}),
        )

    result = await execute_node(
        ir, "inspect", handlers=NodeHandlerRegistry({"raticode.bash_command": handler})
    )

    assert result.output == {
        "stdout": "[REDACTED]",
        "stderr": "",
        "exit_code": 1,
        "[REDACTED]": [{"[REDACTED]": "[REDACTED]"}],
    }
    assert result.error is not None
    assert result.error.message == "[REDACTED]"
    assert result.error.details == {"[REDACTED]": "[REDACTED]"}


def test_secret_redaction_covers_url_encoded_and_json_escaped_forms() -> None:
    # The space makes quote (%20) and quote_plus (+) differ; é makes the two JSON forms differ.
    secret = 'sk +a/b="c\\dé'
    forms = {
        "quote": "sk%20%2Ba%2Fb%3D%22c%5Cd%C3%A9",
        "quote_plus": "sk+%2Ba%2Fb%3D%22c%5Cd%C3%A9",
        "json": 'sk +a/b=\\"c\\\\d\\u00e9',
        "json_unicode": 'sk +a/b=\\"c\\\\dé',
    }
    redact = rattish_runtime._redact_sensitive

    for name, form in forms.items():
        assert redact(f"before {form} after", (secret,)) == "before [REDACTED] after", name
    assert redact(f"raw {secret}", (secret,)) == "raw [REDACTED]"
    assert redact({json.dumps(secret): [f"?k={forms['quote_plus']}"]}, (secret,)) == {
        '"[REDACTED]"': ["?k=[REDACTED]"]
    }
    # Text holding none of the forms, including pieces of the secret, is left alone.
    untouched = 'sk +a/b= and c\\d and %2Ba and \\"c'
    assert redact(untouched, (secret,)) == untouched
    # A secret with nothing to encode still redacts exactly as written.
    assert redact("token plain-secret-1 end", ("plain-secret-1",)) == "token [REDACTED] end"


def test_secret_redaction_covers_lowercase_escapes_html_numbers_and_overlaps() -> None:
    redact = rattish_runtime._redact_sensitive

    # Lowercase %xx escapes, as some servers and libraries write them.
    assert (
        redact("GET /?key=sk_live%2bAb%2fCd%3d%3d&x=1", ("sk_live+Ab/Cd==",))
        == "GET /?key=[REDACTED]&x=1"
    )
    assert redact("a=pa%20ss%2f1 b=pa+ss%2f1", ("pa ss/1",)) == "a=[REDACTED] b=[REDACTED]"
    # HTML-escaped text, as in a page or an error body.
    assert (
        redact('<p>pa&amp;ss&lt;w&gt;rd&quot;x</p>', ('pa&ss<w>rd"x',))
        == "<p>[REDACTED]</p>"
    )
    # A number whose text is the secret; a bool and other numbers are left alone.
    assert redact({"pin": 482913, "count": 4829130, "ok": True}, ("482913",)) == {
        "pin": "[REDACTED]",
        "count": 4829130,
        "ok": True,
    }
    assert redact([3.25, 3.5], ("3.25",)) == ["[REDACTED]", 3.5]
    assert redact({"flag": True}, ("True",)) == {"flag": True}
    # Overlapping secrets merge into one redaction with no fragment of either left.
    assert (
        redact("header tok-ABCDEF-key-99", ("tok-ABCDEF", "ABCDEF-key-99"))
        == "header [REDACTED]"
    )
    # A secret repeated with overlap ("aXa" in "aXaXa") is covered end to end.
    assert redact("[aXaXa]", ("aXa",)) == "[[REDACTED]]"
    # Separate occurrences stay separate redactions.
    assert redact("s3cret and s3cret", ("s3cret",)) == "[REDACTED] and [REDACTED]"


def test_nested_contract_defaults_are_materialized(tmp_path: Path) -> None:
    ir = compile_source(
        """Rattish: 1
Workflow:
  name: retry defaults
Node request:
  type: http-request
  url: https://example.test
  retry: {"attempts": 2}
""",
        tmp_path,
    )

    assert ir["nodes"][0]["configuration"]["retry"] == {
        "attempts": 2,
        "backoff": "0s",
        "retry_on_statuses": [],
    }


def test_schema_containment_checks_additional_property_schemas() -> None:
    assert not schema_accepts_schema(
        {"type": "object", "additionalProperties": {"type": "string"}},
        {"type": "object", "additionalProperties": {"type": "integer"}},
    )


@pytest.mark.parametrize(
    ("destination", "source"),
    [
        ({"type": "number"}, {"type": "integer", "minimum": -2, "maximum": 4}),
        (
            {"type": "number", "minimum": 0, "maximum": 10},
            {"type": "integer", "minimum": 1, "maximum": 9},
        ),
        (
            {"type": "number", "exclusiveMinimum": 0, "exclusiveMaximum": 10},
            {"type": "integer", "minimum": 1, "maximum": 9},
        ),
        (
            {"type": "array", "items": {"type": "number"}, "maxItems": 3},
            {"type": "array", "items": {"type": "integer"}, "maxItems": 2},
        ),
        (
            {
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
                "additionalProperties": False,
            },
            {
                "type": "object",
                "properties": {"name": {"type": "string", "minLength": 1}},
                "required": ["name"],
                "additionalProperties": False,
            },
        ),
        (
            {"anyOf": [{"type": "string"}, {"type": "null"}]},
            {"anyOf": [{"type": "string", "minLength": 1}, {"type": "null"}]},
        ),
        ({"enum": ["a", "b"]}, {"const": "a"}),
    ],
)
def test_schema_containment_proofs_accept_generated_source_values(
    destination: dict[str, Any], source: dict[str, Any]
) -> None:
    assert schema_accepts_schema(destination, source)
    values = _generated_schema_values(source)
    assert values
    for value in values:
        assert instance_matches_schema(source, value)
        assert Draft202012Validator(destination).is_valid(value)


def _generated_schema_values(schema: dict[str, Any]) -> list[Any]:
    if "const" in schema:
        return [schema["const"]]
    if isinstance(schema.get("enum"), list):
        return list(schema["enum"])
    if isinstance(schema.get("anyOf"), list):
        return [
            value
            for branch in schema["anyOf"]
            if isinstance(branch, dict)
            for value in _generated_schema_values(branch)
        ]
    schema_type = schema.get("type")
    if schema_type == "null":
        return [None]
    if schema_type == "boolean":
        return [False, True]
    if schema_type in {"integer", "number"}:
        lower = int(schema.get("minimum", -1))
        upper = int(schema.get("maximum", lower + 2))
        midpoint = lower + (upper - lower) // 2
        return sorted({lower, midpoint, upper})
    if schema_type == "string":
        minimum = int(schema.get("minLength", 0))
        maximum = int(schema.get("maxLength", max(minimum, 3)))
        return ["x" * length for length in sorted({minimum, maximum})]
    if schema_type == "array":
        item_schema = schema.get("items", {})
        item_values = _generated_schema_values(item_schema) if isinstance(item_schema, dict) else []
        minimum = int(schema.get("minItems", 0))
        maximum = min(int(schema.get("maxItems", max(minimum, 2))), 2)
        item = item_values[0] if item_values else None
        return [[item for _ in range(length)] for length in sorted({minimum, maximum})]
    if schema_type == "object":
        properties = schema.get("properties", {})
        required = schema.get("required", [])
        value = {
            name: _generated_schema_values(properties[name])[0]
            for name in required
            if isinstance(properties.get(name), dict)
        }
        return [value]
    return []


@pytest.mark.parametrize(
    ("destination", "source"),
    [
        ({"type": "integer"}, {"type": "number"}),
        ({"type": "number", "exclusiveMinimum": 0}, {"type": "number", "minimum": 0}),
        ({"type": "string", "minLength": 2}, {"type": "string", "minLength": 1}),
        (
            {"type": "object", "additionalProperties": False},
            {"type": "object", "additionalProperties": True},
        ),
        (
            {"type": "array", "items": {"type": "string"}},
            {"type": "array", "items": {"type": "integer"}},
        ),
    ],
)
def test_schema_containment_rejects_unproven_or_broader_sources(
    destination: dict[str, Any], source: dict[str, Any]
) -> None:
    assert not schema_accepts_schema(destination, source)


@pytest.mark.anyio
async def test_finish_fail_applies_to_loop_nodes(tmp_path: Path) -> None:
    ir = compile_source(
        """Rattish: 1
Workflow:
  name: terminal loop
Node repeat:
  type: loop
  source: {"type":"count","count":0}
  finish: fail
""",
        tmp_path,
    )

    result = await execute_workflow(ir)

    assert result.outcome == "failure"
    assert result.error is not None
    assert result.error.code == "RATTISH_FINISH_FAIL"


def test_prompt_placeholders_must_name_bound_inputs(tmp_path: Path) -> None:
    source = """Rattish: 1
Workflow:
  name: prompt validation
Node review:
  type: agent
  provider: codex
  prompt: Review {{node.other.output}}
"""

    assert "RATTISH_PROMPT_TEMPLATE_INVALID" in diagnostic_codes(source, tmp_path)


def test_prompt_selector_must_exist_in_known_binding_schema(tmp_path: Path) -> None:
    source = """Rattish: 1
Workflow:
  name: prompt selector
Node review:
  type: prompt-file
  output-path: rendered.md
  template: "Review {{ data.missing }}"
  with:
    data: {"known":"value"}
"""

    assert "RATTISH_PROMPT_TEMPLATE_INVALID" in diagnostic_codes(source, tmp_path)


def test_prompt_path_placeholders_are_checked_during_preflight(tmp_path: Path) -> None:
    (tmp_path / "prompt.md").write_text("Review {{missing}}", encoding="utf-8")
    ir = compile_source(
        """Rattish: 1
Workflow:
  name: prompt path
Node review:
  type: agent
  provider: codex
  prompt-path: prompt.md
""",
        tmp_path,
    )

    result = run_preflight(ir, data_dir=tmp_path / "data", subscriptions={})

    assert "RATTISH_PREFLIGHT_PROMPT_TEMPLATE_INVALID" in {item.code for item in result.diagnostics}


@pytest.mark.anyio
async def test_prompt_file_renders_structured_selectors_and_literal_delimiters(
    tmp_path: Path,
) -> None:
    ir = compile_source(
        """Rattish: 1
Workflow:
  name: prompt rendering
Node render:
  type: prompt-file
  output-path: rendered.md
  template: |
    {{ data["CaseKey"] }} {{{{literal}}}}
  with:
    data: {"CaseKey":"value"}
""",
        tmp_path,
    )

    result = await execute_workflow(ir)

    assert result.outcome == "pass"
    assert (tmp_path / "rendered.md").read_text(encoding="utf-8") == "value {{literal}}\n"


@pytest.mark.anyio
async def test_break_applies_control_before_finish_fail(tmp_path: Path) -> None:
    ir = compile_source(
        """Rattish: 1
Workflow:
  name: terminal break
  max-runs: 5
Node repeat:
  type: loop
  source: {"type":"infinite"}
  to: stop
Node stop:
  type: break
  loop: repeat
  needs: repeat
  finish: fail
""",
        tmp_path,
    )

    result = await execute_workflow(ir)

    assert result.outcome == "failure"
    assert result.error is not None
    assert result.error.code == "RATTISH_FINISH_FAIL"


def test_paths_and_registered_entrypoints_are_portable(tmp_path: Path) -> None:
    project = tmp_path / "project"
    workflow_dir = project / ".raticode" / "portable"
    workflow_dir.mkdir(parents=True)
    source_path = workflow_dir / "workflow.rattish"
    source_path.write_text(
        """Rattish: 1
Workflow:
  name: portable
Node read:
  type: read-file
  path: ./input.txt
"""
    )

    artifact = compile_rattish_file(
        source_path,
        data_dir=tmp_path / "data",
        project_root=project,
    )

    assert artifact.ir["source"]["entrypoint"] == ".raticode/portable/workflow.rattish"
    assert artifact.ir["nodes"][0]["configuration"]["path"] == "input.txt"
    assert artifact.source_path == source_path


@pytest.mark.parametrize("authored_path", ["../outside.txt", "/tmp/outside.txt", "~/x", "a\\b"])
def test_compiler_accepts_authored_filesystem_paths(authored_path: str, tmp_path: Path) -> None:
    source = f"""Rattish: 1
Workflow:
  name: invalid path
Node read:
  type: read-file
  path: {json.dumps(authored_path)}
"""

    assert (
        compile_source(source, tmp_path)["nodes"][0]["configuration"]["path"]
        == Path(authored_path).as_posix()
    )


@pytest.mark.anyio
async def test_runtime_rejects_unvalidated_ir(tmp_path: Path) -> None:
    ir = compile_source(
        """Rattish: 1
Workflow:
  name: boundary
Node run:
  type: bash-command
  command: echo ok
""",
        tmp_path,
    )

    with pytest.raises(InvalidRattishIrError):
        await execute_workflow(copy.deepcopy(dict(ir)))


def test_validated_ir_cannot_be_constructed_or_mutated(tmp_path: Path) -> None:
    ir = compile_source(
        """Rattish: 1
Workflow:
  name: immutable ir
Node run:
  type: bash-command
  command: echo ok
""",
        tmp_path,
    )

    with pytest.raises(InvalidRattishIrError):
        ValidatedRattishIR(dict(ir))
    with pytest.raises(TypeError, match="immutable"):
        ir["workflow"]["name"] = "changed"


def test_ir_loader_requires_complete_contract_configuration(tmp_path: Path) -> None:
    compiler = RattishCompiler.from_paths(
        schema_root=RATTISH_ROOT / "schemas",
        contract_paths=sorted((RATTISH_ROOT / "contracts").glob("*.json")),
    )
    ir = compile_source(
        """Rattish: 1
Workflow:
  name: complete configuration
Node request:
  type: http-request
  url: https://example.test
""",
        tmp_path,
    )
    document = json.loads(json.dumps(ir))
    document["nodes"][0]["configuration"]["retry"].pop("backoff")
    schema = json.loads((RATTISH_ROOT / "schemas" / "ir.schema.json").read_text())

    with pytest.raises(InvalidRattishIrError, match="nested materialized field 'backoff'"):
        load_ir(
            document,
            schema,
            {contract.node_type: contract.document for contract in compiler.contracts},
        )


@pytest.mark.parametrize("keyword", ["$ref", "$dynamicRef", "$recursiveRef"])
@pytest.mark.parametrize("owner", ["node-output", "workflow-input", "workflow-output-source"])
def test_ir_loader_rejects_external_schema_references_before_execution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, keyword: str, owner: str
) -> None:
    ir = compile_source(
        """Rattish: 1
Workflow:
  name: Schema boundary
  inputs:
    value:
      schema: {"type": "string"}
      default: value
  outputs:
    value:
      from: input.value
      schema: {"type": "string"}
Node run:
  type: bash-command
  command: echo ok
""",
        tmp_path,
    )
    document = json.loads(json.dumps(ir))
    malicious_schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        keyword: "http://127.0.0.1/private/schema.json",
    }
    if owner == "node-output":
        document["nodes"][0]["output"]["schema"] = malicious_schema
    elif owner == "workflow-input":
        document["workflow"]["inputs"][0]["schema"] = malicious_schema
    else:
        document["workflow"]["outputs"][0]["source"]["schema"] = malicious_schema
    schema = json.loads((RATTISH_ROOT / "schemas" / "ir.schema.json").read_text())
    calls = []

    def retrieve(request):
        calls.append(request)
        raise AssertionError("IR validation must not retrieve external schemas")

    monkeypatch.setattr(urllib.request, "urlopen", retrieve)
    with pytest.raises(InvalidRattishIrError, match="Only local JSON Schema"):
        load_ir(document, schema)
    assert not calls


@pytest.mark.parametrize("boundary", ["instance", "const", "enum", "workflow-input"])
@pytest.mark.parametrize("scheme", ["http", "file"])
def test_schema_checks_never_retrieve_local_refs_under_external_ids(monkeypatch, boundary, scheme):
    calls = []

    def retrieve(request):
        calls.append(request)
        raise AssertionError("Schema checks must not retrieve external resources")

    monkeypatch.setattr(urllib.request, "urlopen", retrieve)
    schema = {
        "$defs": {"result": {"type": "string"}},
        "properties": {
            "result": {"$id": f"{scheme}://localhost/private/schema.json", "$ref": "#/$defs/result"}
        },
    }
    value = {"result": "value"}
    if boundary == "instance":
        assert not instance_matches_schema(schema, value)
    elif boundary == "const":
        assert not schema_accepts_schema(schema, {"const": value})
    elif boundary == "enum":
        assert not schema_accepts_schema(schema, {"enum": [value]})
    else:
        ir = {
            "workflow": {
                "inputs": [{"name": "value", "schema": schema, "default": {"present": False}}]
            }
        }
        with pytest.raises(
            rattish_runtime.InvalidRattishWorkflowInputError, match="resolved locally"
        ):
            rattish_runtime._prepare_workflow_inputs(ir, {"value": value})
    assert not calls


@pytest.mark.anyio
@pytest.mark.parametrize("scheme", ["http", "file"])
async def test_node_output_validation_never_retrieves_scoped_schema_refs(
    tmp_path, monkeypatch, scheme
):
    ir = compile_source(
        """Rattish: 1
Workflow:
  name: Output boundary
Node run:
  type: bash-command
  command: echo ok
""",
        tmp_path,
    )
    node = json.loads(json.dumps(ir["nodes"][0]))
    node["output"]["schema"] = {
        "$defs": {"result": {"type": "string"}},
        "properties": {
            "result": {"$id": f"{scheme}://localhost/private/schema.json", "$ref": "#/$defs/result"}
        },
    }
    monkeypatch.setattr(rattish_runtime, "_find_node", lambda *args: node)
    calls = []

    def retrieve(request):
        calls.append(request)
        raise AssertionError("Output validation must not retrieve external resources")

    monkeypatch.setattr(urllib.request, "urlopen", retrieve)

    async def handler(*args):
        return HandlerResult(True, {"result": "value"})

    result = await execute_node(
        ir, "run", handlers=NodeHandlerRegistry({"raticode.bash_command": handler})
    )
    assert result.outcome == "failure"
    assert result.error is not None
    assert result.error.code == "RATTISH_RUNTIME_OUTPUT_INVALID"
    assert not calls


def test_ir_loader_requires_matching_provider_contracts(tmp_path: Path) -> None:
    compiler = RattishCompiler.from_paths(
        schema_root=RATTISH_ROOT / "schemas",
        contract_paths=sorted((RATTISH_ROOT / "contracts").glob("*.json")),
    )
    providers = load_provider_contracts(
        RATTISH_ROOT / "schemas" / "provider-contract.schema.json",
        sorted((RATTISH_ROOT / "providers").glob("*.json")),
    )
    ir = compile_source(
        """Rattish: 1
Workflow:
  name: provider dependency
Node review:
  type: agent
  provider: codex
""",
        tmp_path,
    )
    document = json.loads(json.dumps(ir))
    schema = json.loads((RATTISH_ROOT / "schemas" / "ir.schema.json").read_text())
    contracts = {contract.node_type: contract.document for contract in compiler.contracts}

    with pytest.raises(InvalidRattishIrError, match="installed provider contracts"):
        load_ir(document, schema, contracts)

    loaded = load_ir(
        document,
        schema,
        contracts,
        providers,
    )
    assert loaded["nodes"][0]["resolutions"]["provider"]["provider_id"] == "codex"


@pytest.mark.anyio
async def test_incremental_vectorization_reuses_unchanged_file_chunks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    source_file = docs / "guide.txt"
    source_file.write_text("Rattish indexing", encoding="utf-8")
    ir = compile_source(
        """Rattish: 1
Workflow:
  name: incremental vectors
Node index:
  type: local-vectorize
  source-path: docs
  index-path: cache/index.json
""",
        tmp_path,
    )
    original_read = rattish_runtime.read_bytes_limited
    source_reads: list[Path] = []

    def recording_read(path: Path, **kwargs: Any) -> bytes:
        if path == source_file:
            source_reads.append(path)
        return original_read(path, **kwargs)

    monkeypatch.setattr(rattish_runtime, "read_bytes_limited", recording_read)

    first = await execute_node(ir, "index", data_dir=tmp_path / "data")
    source_reads.clear()
    second = await execute_node(ir, "index", data_dir=tmp_path / "data")

    assert first.outcome == "success"
    assert second.outcome == "success"
    assert second.output["status"] == "current"
    assert source_reads == []


@pytest.mark.anyio
async def test_vector_modes_update_remove_validate_and_rebuild(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    first_path = docs / "first.txt"
    second_path = docs / "second.txt"
    first_path.write_text("alpha", encoding="utf-8")

    def vector_ir(mode: str) -> dict[str, Any]:
        return compile_source(
            f"""Rattish: 1
Workflow:
  name: vector modes
Node index:
  type: local-vectorize
  source-path: docs
  index-path: cache/index.json
  mode: {mode}
""",
            tmp_path,
        )

    index_path = tmp_path / "cache" / "index.json"
    initial = await execute_node(vector_ir("incremental"), "index")
    assert initial.output["status"] == "updated"

    first_path.write_text("alpha changed", encoding="utf-8")
    second_path.write_text("beta", encoding="utf-8")
    updated = await execute_node(vector_ir("incremental"), "index")
    updated_document = json.loads(index_path.read_text(encoding="utf-8"))
    assert updated.output["file_count"] == 2
    assert {entry["text"] for entry in updated_document["entries"]} == {
        "alpha changed",
        "beta",
    }

    first_path.unlink()
    removed = await execute_node(vector_ir("incremental"), "index")
    removed_document = json.loads(index_path.read_text(encoding="utf-8"))
    assert removed.output["file_count"] == 1
    assert {Path(entry["path"]).name for entry in removed_document["entries"]} == {"second.txt"}

    second_path.write_text("beta changed", encoding="utf-8")
    before_validate = index_path.read_bytes()
    validated = await execute_node(vector_ir("validate"), "index")
    assert validated.output["status"] == "stale"
    assert index_path.read_bytes() == before_validate

    original_read = rattish_runtime.read_bytes_limited
    full_reads: list[Path] = []

    def recording_read(path: Path, **kwargs: Any) -> bytes:
        if path == second_path:
            full_reads.append(path)
        return original_read(path, **kwargs)

    monkeypatch.setattr(rattish_runtime, "read_bytes_limited", recording_read)
    rebuilt = await execute_node(vector_ir("full"), "index")
    assert rebuilt.output["status"] == "updated"
    assert full_reads == [second_path]
    assert "beta changed" in index_path.read_text(encoding="utf-8")


def test_a_rejected_password_input_is_not_quoted_in_the_error() -> None:
    def ir(schema: dict[str, Any]) -> dict[str, Any]:
        return {
            "workflow": {
                "inputs": [
                    {
                        "name": "token",
                        "schema": schema,
                        "default": {"present": False},
                        "required": True,
                    }
                ]
            }
        }

    password = {"type": "string", "format": "password", "minLength": 12}
    with pytest.raises(rattish_runtime.InvalidRattishWorkflowInputError) as caught:
        rattish_runtime._prepare_workflow_inputs(ir(password), {"token": "hunter2"})
    assert "hunter2" not in str(caught.value) and "minLength" in str(caught.value)
    # Other inputs still say what was wrong with the value.
    plain = {"type": "string", "minLength": 12}
    with pytest.raises(rattish_runtime.InvalidRattishWorkflowInputError, match="hunter2"):
        rattish_runtime._prepare_workflow_inputs(ir(plain), {"token": "hunter2"})
