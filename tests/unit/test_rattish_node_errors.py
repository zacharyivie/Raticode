"""How execute_node turns an exception from a step into the node's error.

Each test pins the code, category, message and details one exception gives, and the
order the checks run in: an exception that is also a subclass of a later check (a
TimeoutError is an OSError, a UnicodeDecodeError and a BindingSourceMissingError are
ValueErrors) keeps its own, more specific error.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import anyio
import pytest

from gofer.rattish import approved_files, shells
from gofer.rattish.artifacts import compile_rattish_file
from gofer.rattish.binding_misses import BindingSourceMissingError
from gofer.rattish.runtime import (
    BindingExpressionTypeError,
    NodeHandlerRegistry,
    PredicateTypeMismatchError,
    ResolvedBindings,
    RuntimeContext,
    _agent_handler,
    _common_llm_task_handler,
    execute_node,
)

BASH_HANDLER = "raticode.bash_command"


def _compile(tmp_path: Path, node_fields: str) -> Any:
    source = tmp_path / "workflow.rattish"
    source.write_text(
        "Rattish: 1\nWorkflow:\n  name: Node errors\nNode run:\n" + node_fields,
        encoding="utf-8",
    )
    return compile_rattish_file(source, data_dir=tmp_path / "data").ir


async def _raise_from_step(tmp_path: Path, exc: BaseException, node_fields: str = "") -> Any:
    ir = _compile(tmp_path, "  type: bash-command\n  command: 'true'\n" + node_fields)
    assert ir["nodes"][0]["runtime_handler"] == BASH_HANDLER

    async def failing_handler(node, context, bindings):
        _ = node, context, bindings
        raise exc

    result = await execute_node(
        ir,
        "run",
        handlers=NodeHandlerRegistry({BASH_HANDLER: failing_handler}),
        data_dir=tmp_path / "data",
    )
    assert result.outcome == "failure"
    assert result.output == {}
    assert result.error is not None
    return result.error


@pytest.mark.anyio
async def test_changed_approved_file_is_a_configuration_error(tmp_path: Path) -> None:
    changed = approved_files.ApprovedFileChanged(tmp_path / "prompt.md", "prompt")

    error = await _raise_from_step(tmp_path, changed)

    assert error.kind == "configuration"
    assert error.code == approved_files.CHANGED_CODE == "RATTISH_APPROVED_FILE_CHANGED"
    assert error.message == approved_files.CHANGED_MESSAGE
    assert error.details == {
        "path": str(tmp_path / "prompt.md"),
        "role": "prompt",
        "retryable": False,
    }


@pytest.mark.anyio
async def test_missing_shell_is_a_configuration_error(tmp_path: Path) -> None:
    missing = shells.ShellUnavailableError(
        "powershell", "PowerShell isn't installed.", {"shell": "powershell", "retryable": False}
    )

    error = await _raise_from_step(tmp_path, missing)

    assert error.kind == "configuration"
    assert error.code == "RATTISH_RUNTIME_SHELL_UNAVAILABLE"
    assert error.message == "PowerShell isn't installed."
    assert error.details == {"shell": "powershell", "retryable": False}


@pytest.mark.anyio
async def test_step_past_its_timeout_is_a_timeout_error(tmp_path: Path) -> None:
    ir = _compile(tmp_path, "  type: bash-command\n  command: 'true'\n  timeout: 20ms\n")

    async def slow_handler(node, context, bindings):
        _ = node, context, bindings
        await anyio.sleep(5)

    result = await execute_node(
        ir,
        "run",
        handlers=NodeHandlerRegistry({BASH_HANDLER: slow_handler}),
        data_dir=tmp_path / "data",
    )

    assert result.outcome == "failure"
    assert result.error is not None
    assert result.error.kind == "timeout"
    assert result.error.code == "RATTISH_TIMEOUT"
    assert result.error.message == "Node timed out."
    assert result.error.details == {"scope": "node", "timeout_ms": 20}


@pytest.mark.anyio
async def test_timeout_error_with_a_message_keeps_it_and_is_not_a_filesystem_error(
    tmp_path: Path,
) -> None:
    # TimeoutError is an OSError, so the timeout check has to come first.
    error = await _raise_from_step(tmp_path, TimeoutError("took too long"))

    assert error.kind == "timeout"
    assert error.code == "RATTISH_TIMEOUT"
    assert error.message == "took too long"
    assert error.details == {"scope": "node", "timeout_ms": None}


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("exc", "name", "message"),
    [
        (FileNotFoundError(2, "No such file", "missing.txt"), "FileNotFoundError", None),
        (PermissionError("locked"), "PermissionError", "locked"),
        (
            UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte"),
            "UnicodeDecodeError",
            None,
        ),
    ],
    ids=["missing-file", "permission", "bad-encoding"],
)
async def test_filesystem_and_encoding_problems_are_filesystem_errors(
    tmp_path: Path, exc: Exception, name: str, message: str | None
) -> None:
    error = await _raise_from_step(tmp_path, exc)

    assert error.kind == "filesystem"
    assert error.code == "RATTISH_RUNTIME_FILESYSTEM_ERROR"
    assert error.message == (message if message is not None else str(exc))
    assert error.details == {"exception": name}


@pytest.mark.anyio
async def test_condition_type_mismatch_names_the_binding_and_types(tmp_path: Path) -> None:
    mismatch = PredicateTypeMismatchError(">", "string", "number")

    error = await _raise_from_step(tmp_path, BindingExpressionTypeError("ready", mismatch))

    assert error.kind == "configuration"
    assert error.code == "RATTISH_RUNTIME_PREDICATE_TYPE_MISMATCH"
    assert error.message == (
        "The condition in binding 'ready' failed: "
        "> needs two numbers or two strings, but got a string and a number."
    )
    assert error.details == {"node_id": "run", "binding": "ready", **mismatch.details()}
    assert error.details["operator"] == ">"


@pytest.mark.anyio
async def test_missing_binding_source_keeps_its_details_and_reports_value_error(
    tmp_path: Path,
) -> None:
    missing = BindingSourceMissingError(
        "Node 'run' binding 'text' found no value.",
        {"binding": "text", "reference": "node.first.output.stdout", "exception": "ignored"},
    )

    error = await _raise_from_step(tmp_path, missing)

    assert error.kind == "configuration"
    assert error.code == "RATTISH_RUNTIME_CONFIGURATION_ERROR"
    assert error.message == "Node 'run' binding 'text' found no value."
    # The miss's own details are spread after the exception name, so they win.
    assert error.details == {
        "exception": "ignored",
        "binding": "text",
        "reference": "node.first.output.stdout",
    }


@pytest.mark.anyio
async def test_missing_binding_source_without_exception_detail_names_value_error(
    tmp_path: Path,
) -> None:
    missing = BindingSourceMissingError("No value.", {"binding": "text"})

    error = await _raise_from_step(tmp_path, missing)

    assert error.code == "RATTISH_RUNTIME_CONFIGURATION_ERROR"
    assert error.details == {"exception": "ValueError", "binding": "text"}


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("exc", "name"),
    [
        (KeyError("profile"), "KeyError"),
        (IndexError("no item"), "IndexError"),
        (ValueError("bad"), "ValueError"),
    ],
    ids=["key", "index", "value"],
)
async def test_lookup_and_value_errors_are_configuration_errors(
    tmp_path: Path, exc: Exception, name: str
) -> None:
    error = await _raise_from_step(tmp_path, exc)

    assert error.kind == "configuration"
    assert error.code == "RATTISH_RUNTIME_CONFIGURATION_ERROR"
    assert error.message == str(exc)
    assert error.details == {"exception": name}


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("exc", "message"),
    [
        (RuntimeError("worker crashed"), "worker crashed"),
        (RuntimeError(), "RuntimeError raised without a message."),
        (AttributeError(""), "AttributeError raised without a message."),
    ],
    ids=["with-message", "no-message", "empty-message"],
)
async def test_any_other_exception_is_an_internal_error(
    tmp_path: Path, exc: Exception, message: str
) -> None:
    error = await _raise_from_step(tmp_path, exc)

    assert error.kind == "internal"
    assert error.code == "RATTISH_RUNTIME_INTERNAL_ERROR"
    assert error.message == message
    assert error.details == {"exception": type(exc).__name__}


@pytest.mark.anyio
async def test_allowed_failure_keeps_the_mapped_error(tmp_path: Path) -> None:
    ir = _compile(tmp_path, "  type: bash-command\n  command: 'true'\n  allow-fail: true\n")

    async def failing_handler(node, context, bindings):
        _ = node, context, bindings
        raise KeyError("profile")

    result = await execute_node(
        ir,
        "run",
        handlers=NodeHandlerRegistry({BASH_HANDLER: failing_handler}),
        data_dir=tmp_path / "data",
    )

    assert result.outcome == "allowed_failure"
    assert result.error is not None
    assert result.error.code == "RATTISH_RUNTIME_CONFIGURATION_ERROR"


PROVIDER_STEPS = {
    "agent": "  type: agent\n  provider: codex\n  prompt: Review it\n",
    "common-llm-task": "  type: common-llm-task\n  provider: codex\n  task: summarize\n"
    "  target: Some text\n",
}


@pytest.mark.anyio
@pytest.mark.parametrize("node_type", list(PROVIDER_STEPS))
async def test_provider_step_without_its_provider_fails_without_retry(
    tmp_path: Path, node_type: str
) -> None:
    ir = _compile(tmp_path, PROVIDER_STEPS[node_type])

    result = await execute_node(ir, "run", subscriptions={}, data_dir=tmp_path / "data")

    assert result.outcome == "failure"
    assert result.error is not None
    assert result.error.kind == "provider"
    assert result.error.code == "RATTISH_PREFLIGHT_PROVIDER_UNAVAILABLE"
    assert result.error.message == "Provider runtime 'codex' is not installed or available."
    assert result.error.details == {
        "provider": "codex",
        "availability": "not_installed",
        "retryable": False,
    }


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("handler", "message"),
    [
        (_agent_handler, "Agent IR has no provider resolution."),
        (_common_llm_task_handler, "Common LLM task IR has no provider resolution."),
    ],
    ids=["agent", "common-llm-task"],
)
async def test_provider_step_without_a_provider_resolution_names_its_step(
    tmp_path: Path, handler: Any, message: str
) -> None:
    node = {"id": "run", "configuration": {"profile": None}, "resolutions": {"provider": None}}
    context = RuntimeContext(
        project_root=tmp_path,
        workflow_id="node-errors",
        run_id="run-test",
        workflow_inputs={},
        trigger_events=(),
        node_outputs={},
        data_dir=tmp_path / "data",
    )

    with pytest.raises(ValueError, match=message):
        await handler(node, context, ResolvedBindings(local={}, environment={}, stdin=None))
