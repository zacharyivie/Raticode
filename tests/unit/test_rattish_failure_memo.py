"""Workflow listings keep a broken source's diagnostics instead of compiling it on each poll."""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from gofer.rattish import artifacts
from gofer.rattish.compiler import RattishCompiler
from gofer.rattish.diagnostics import RattishCompileError
from gofer.ui import api

BREAK_ROUTE = Path(__file__).parents[2] / "rattish" / "conformance" / "invalid" / "break-route"
READY_WORKFLOW = (
    "Rattish: 1\n\nWorkflow:\n  name: Ready one\n\n"
    "Node step-1:\n  type: bash-command\n  command: echo hello\n"
)


def _forget_failures() -> None:
    """Empty every memo this file checks. getattr lets a build without them run the tests."""
    for memo in (
        getattr(artifacts, "_compile_failures", None),
        getattr(artifacts, "_parse_failures", None),
    ):
        if memo is not None:
            memo.clear()
    artifacts._workflow_references.cache_clear()
    declared_names = getattr(api, "_declared_names", None)
    if declared_names is not None:
        with api._declared_names_lock:
            declared_names.clear()


@pytest.fixture(autouse=True)
def _fresh_memos() -> Iterator[None]:
    _forget_failures()
    yield
    _forget_failures()


def _count_compiles(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record the source of each RattishCompiler.compile call."""
    compiled: list[str] = []
    original = RattishCompiler.compile

    def counted(self: RattishCompiler, source: str, *args: Any, **kwargs: Any) -> Any:
        compiled.append(source)
        return original(self, source, *args, **kwargs)

    monkeypatch.setattr(RattishCompiler, "compile", counted)
    return compiled


def _registered_project(tmp_path: Path, name: str, source: str) -> tuple[Path, Path]:
    """A project holding one workflow, registered in a fresh data folder."""
    project = tmp_path / "project"
    entrypoint = project / ".raticode" / name / "workflow.rattish"
    entrypoint.parent.mkdir(parents=True)
    entrypoint.write_text(source, encoding="utf-8")
    registry = tmp_path / "data"
    api.open_project_payload(project, registry_dir=registry)
    return entrypoint, registry


def _only_workflow(registry: Path) -> dict[str, Any]:
    [workflow] = api.list_workflow_payloads(registry)["workflows"]
    return dict(workflow)


def test_listing_compiles_an_unchanged_broken_source_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entrypoint, registry = _registered_project(
        tmp_path, "break-route", (BREAK_ROUTE / "workflow.rattish").read_text(encoding="utf-8")
    )
    _forget_failures()
    compiled = _count_compiles(monkeypatch)

    first = _only_workflow(registry)
    second = _only_workflow(registry)
    assert len(compiled) == 1
    assert first["status"] == second["status"] == "Error"
    assert first["validationError"] == second["validationError"]
    assert "Break node 'stop' cannot declare to." in first["validationError"]
    assert first["name"] == second["name"] == "Invalid break route"

    # One changed byte compiles again.
    source = entrypoint.read_text(encoding="utf-8")
    entrypoint.write_text(source.replace("echo done", "echo dons"), encoding="utf-8")
    third = _only_workflow(registry)
    assert len(compiled) == 2
    assert third["status"] == "Error"
    assert third["validationError"] == first["validationError"]
    # Nothing is written for a failed compile.
    assert not list((entrypoint.parent / "compiled").glob("*.json"))


def test_remembered_failure_raises_a_fresh_error_with_the_same_diagnostics(
    tmp_path: Path,
) -> None:
    source = tmp_path / "break-route" / "workflow.rattish"
    source.parent.mkdir()
    shutil.copy(BREAK_ROUTE / "workflow.rattish", source)
    errors = []
    for _ in range(2):
        with pytest.raises(RattishCompileError) as caught:
            artifacts.compile_rattish_file(source, data_dir=tmp_path / "data")
        errors.append(caught.value)
    assert errors[0] is not errors[1]
    assert errors[0].diagnostics == errors[1].diagnostics
    assert errors[0].diagnostics[0] is not errors[1].diagnostics[0]
    assert "RATTISH_INVALID_BREAK_ROUTE" in {item.code for item in errors[1].diagnostics}


def test_a_source_read_failure_is_not_remembered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entrypoint, registry = _registered_project(tmp_path, "ready-one", READY_WORKFLOW)
    reads: list[Path] = []
    fail = [True]
    original = Path.read_text

    def read_text(path: Path, *args: Any, **kwargs: Any) -> str:
        if path == entrypoint:
            reads.append(path)
            if fail[0]:
                raise PermissionError(13, "Permission denied", str(path))
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_text)
    broken = _only_workflow(registry)
    assert broken["status"] == "Error"
    assert broken["validationError"] == (
        "Unable to compile workflow: permission denied. Retry on refresh."
    )
    assert len(reads) == 1

    fail[0] = False
    recovered = _only_workflow(registry)
    assert len(reads) == 2
    assert recovered["status"] == "Ready"
    assert recovered["validationError"] is None


def test_a_runtime_error_while_compiling_is_not_remembered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "break-route" / "workflow.rattish"
    source.parent.mkdir()
    shutil.copy(BREAK_ROUTE / "workflow.rattish", source)
    calls: list[str] = []
    original = RattishCompiler.compile

    def flaky(self: RattishCompiler, text: str, *args: Any, **kwargs: Any) -> Any:
        calls.append(text)
        if len(calls) == 1:
            raise RuntimeError("Parser produced an invalid AST: test")
        return original(self, text, *args, **kwargs)

    monkeypatch.setattr(RattishCompiler, "compile", flaky)
    with pytest.raises(RuntimeError):
        artifacts.compile_rattish_file(source, data_dir=tmp_path / "data")
    with pytest.raises(RattishCompileError):
        artifacts.compile_rattish_file(source, data_dir=tmp_path / "data")
    assert len(calls) == 2


def test_listing_parses_an_unchanged_unparsable_source_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    unparsable = "Rattish: 1\n\nWorkflow:\n  name: Half written\n\nNode step-1\n  type: \n"
    entrypoint, registry = _registered_project(tmp_path, "half-written", unparsable)
    _forget_failures()
    parsed: list[str] = []
    recovered: list[str] = []
    original_parse = artifacts.parse_rattish
    original_recovering = api.parse_rattish_recovering

    def counted_parse(source: str, *args: Any, **kwargs: Any) -> Any:
        parsed.append(source)
        return original_parse(source, *args, **kwargs)

    def counted_recovering(source: str, *args: Any, **kwargs: Any) -> Any:
        recovered.append(source)
        return original_recovering(source, *args, **kwargs)

    monkeypatch.setattr(artifacts, "parse_rattish", counted_parse)
    monkeypatch.setattr(api, "parse_rattish_recovering", counted_recovering)

    first = _only_workflow(registry)
    second = _only_workflow(registry)
    assert first["status"] == second["status"] == "Error"
    assert first["validationError"] == second["validationError"]
    assert first["name"] == second["name"]
    assert len(parsed) == 1
    assert len(recovered) == 1

    entrypoint.write_text(unparsable.replace("Half", "Hale"), encoding="utf-8")
    third = _only_workflow(registry)
    assert third["status"] == "Error"
    assert len(parsed) == 2
    assert len(recovered) == 2


def test_declared_name_is_read_again_after_a_read_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entrypoint = tmp_path / "workflow.rattish"
    shutil.copy(BREAK_ROUTE / "workflow.rattish", entrypoint)
    fail = [True]
    original = Path.read_text

    def read_text(path: Path, *args: Any, **kwargs: Any) -> str:
        if path == entrypoint and fail[0]:
            raise PermissionError(13, "Permission denied", str(path))
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_text)
    assert api._declared_rattish_name(entrypoint) is None
    fail[0] = False
    assert api._declared_rattish_name(entrypoint) == "Invalid break route"
