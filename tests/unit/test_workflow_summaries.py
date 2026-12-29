"""The workflow list reuses each workflow's summary until something it was made from changes."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from gofer.rattish import artifacts, workspaces
from gofer.ui import api

CHILD = """Rattish: 1
Workflow:
  name: Child
  interface-version: 1
Node run:
  type: bash-command
  command: printf child
"""
PARENT = """Rattish: 1
Workflow:
  name: Parent
Node child:
  type: workflow
  workflow-id: child
"""
BROKEN = """Rattish: 1
Workflow:
  name: Broken
Node step:
  type: bash-command
  command: echo hello
  to: missing
"""
TYPED = """Rattish: 1
Workflow:
  name: Typed
Node ask:
  type: agent
  provider: codex
  prompt: Say hello
  output-schema-path: result.schema.json
"""


def _plain(name: str) -> str:
    return (
        f"Rattish: 1\nWorkflow:\n  name: {name}\n  inputs:\n    topic:\n"
        '      schema: {"type": "string"}\n      required: true\n'
        "Node step:\n  type: bash-command\n  command: echo hello\n"
    )


def _restart() -> None:
    """Forget what a new backend process wouldn't know. getattr runs it on older builds."""
    artifacts._validated_artifacts.clear()
    artifacts._workflow_references.cache_clear()
    artifacts._compile_failures.clear()
    artifacts._parse_failures.clear()
    summaries = getattr(api, "workflow_summaries", None)
    if summaries is not None:
        summaries._kept.clear()
        summaries._saved.clear()
        summaries._unsaved.clear()


@pytest.fixture(autouse=True)
def _new_process(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    summaries = getattr(api, "workflow_summaries", None)
    if summaries is not None:
        monkeypatch.setattr(summaries, "SETTLED_SECONDS", 0.0)
    _restart()
    yield
    _restart()


class _Project:
    def __init__(self, tmp_path: Path, sources: dict[str, str]) -> None:
        self.root = tmp_path / "project"
        self.data = tmp_path / "data"
        for name, source in sources.items():
            self.edit(name, source)
        api.open_project_payload(self.root, registry_dir=self.data)

    def path(self, name: str) -> Path:
        return self.root / ".raticode" / name / "workflow.rattish"

    def edit(self, name: str, source: str) -> None:
        self.path(name).parent.mkdir(parents=True, exist_ok=True)
        self.path(name).write_text(source, encoding="utf-8")

    def listed(self) -> dict[str, dict[str, Any]]:
        workflows = api.list_workflow_payloads(self.data)["workflows"]
        return {item["id"]: item for item in workflows}


@pytest.fixture
def compiled(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The folder name of each workflow the list goes through the compiler for."""
    names: list[str] = []
    original = api.compile_rattish_file

    def counted(source_path: Path, **kwargs: Any) -> Any:
        names.append(source_path.parent.name)
        return original(source_path, **kwargs)

    monkeypatch.setattr(api, "compile_rattish_file", counted)
    return names


def test_unchanged_workflows_are_not_compiled_again_even_after_a_restart(
    tmp_path: Path, compiled: list[str]
) -> None:
    project = _Project(
        tmp_path, {"first": _plain("First"), "second": _plain("Second"), "broken": BROKEN}
    )
    first = project.listed()
    assert {name: item["status"] for name, item in first.items()} == {
        "first": "Ready",
        "second": "Ready",
        "broken": "Error",
    }
    compiled.clear()

    assert project.listed() == first
    assert compiled == []

    _restart()
    assert project.listed() == first
    assert compiled == []


def test_a_deleted_workflow_leaves_the_saved_list(tmp_path: Path, compiled: list[str]) -> None:
    project = _Project(tmp_path, {"kept": _plain("Kept"), "gone": _plain("Secret plan")})
    project.listed()
    saved = project.data / "radish" / "workflow-summaries.json"
    assert "Secret plan" in saved.read_text(encoding="utf-8")

    api.delete_workflow_payload("gone", project.data)
    assert list(project.listed()) == ["kept"]
    assert "Secret plan" not in saved.read_text(encoding="utf-8")

    # The rest is still remembered, and an unchanged list isn't written again.
    compiled.clear()
    written = saved.stat().st_mtime_ns
    _restart()
    assert list(project.listed()) == ["kept"]
    assert compiled == [] and saved.stat().st_mtime_ns == written


def test_only_the_edited_workflow_is_compiled_again(tmp_path: Path, compiled: list[str]) -> None:
    project = _Project(tmp_path, {"first": _plain("First"), "second": _plain("Second")})
    project.listed()
    compiled.clear()

    project.edit("second", _plain("Edited"))
    assert project.listed()["second"]["name"] == "Edited"
    assert compiled == ["second"]

    # A saved summary of the old text isn't used after a restart either.
    project.edit("first", BROKEN)
    _restart()
    compiled.clear()
    assert project.listed()["first"]["status"] == "Error"
    assert compiled == ["first"]


def test_an_edit_that_keeps_size_and_modification_time_is_seen(tmp_path: Path) -> None:
    project = _Project(tmp_path, {"first": _plain("First")})
    project.listed()
    before = project.path("first").stat()

    project.edit("first", _plain("Fresh"))
    os.utime(project.path("first"), ns=(before.st_atime_ns, before.st_mtime_ns))

    assert project.listed()["first"]["name"] == "Fresh"


def test_a_file_that_just_changed_is_not_remembered_yet(
    tmp_path: Path, compiled: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(api.workflow_summaries, "SETTLED_SECONDS", 3600.0)
    project = _Project(tmp_path, {"first": _plain("First")})
    compiled.clear()
    project.listed()
    project.listed()
    assert compiled == ["first", "first"]


def test_a_removed_workflow_file_is_reported_and_comes_back(tmp_path: Path) -> None:
    project = _Project(tmp_path, {"first": _plain("First")})
    ready = project.listed()["first"]

    project.path("first").unlink()
    for _ in range(2):
        missing = project.listed()["first"]
        assert missing["status"] == "Error"
        assert missing["updatedAt"] == "Unknown"
        assert missing["validationError"] == (
            "Unable to compile workflow: file changed or unavailable. Retry on refresh."
        )
    project.edit("first", _plain("First"))
    assert project.listed()["first"]["status"] == ready["status"] == "Ready"


def test_a_workflow_that_calls_another_sees_the_other_change(tmp_path: Path) -> None:
    project = _Project(tmp_path, {"child": CHILD, "parent": PARENT})
    assert project.listed()["parent"]["status"] == "Ready"

    project.edit("child", BROKEN)
    assert project.listed()["parent"]["status"] == "Error"
    project.edit("child", CHILD)
    assert project.listed()["parent"]["status"] == "Ready"
    with workspaces._registry_transaction(project.data.resolve()) as document:
        document["workflows"] = [item for item in document["workflows"] if item["id"] != "child"]
    assert project.listed()["parent"]["status"] == "Error"


def test_a_workflow_that_names_a_schema_file_is_never_remembered(
    tmp_path: Path, compiled: list[str]
) -> None:
    project = _Project(tmp_path, {"typed": TYPED})
    assert project.listed()["typed"]["status"] == "Error"
    (project.root / "result.schema.json").write_text('{"type": "object"}', encoding="utf-8")
    _restart()
    assert project.listed()["typed"]["status"] == "Ready"
    compiled.clear()
    project.listed()
    assert compiled == ["typed"]


def test_callers_cannot_change_a_remembered_summary(tmp_path: Path) -> None:
    project = _Project(tmp_path, {"first": _plain("First")})
    project.listed()
    changed = project.listed()["first"]
    assert changed["inputs"]
    changed["inputs"].clear()
    changed["name"] = "Changed"
    again = project.listed()["first"]
    assert again["inputs"] and again["name"] == "First"


@pytest.mark.parametrize("damage", ["text", "record", "other version"])
def test_a_saved_list_that_cannot_be_used_is_made_again(
    tmp_path: Path, compiled: list[str], monkeypatch: pytest.MonkeyPatch, damage: str
) -> None:
    project = _Project(tmp_path, {"first": _plain("First")})
    first = project.listed()
    saved = project.data / "radish" / "workflow-summaries.json"
    if damage == "text":
        saved.write_text("{", encoding="utf-8")
    elif damage == "record":
        document = json.loads(saved.read_text(encoding="utf-8"))
        document["workflows"] = {key: {"stamp": 1} for key in document["workflows"]}
        saved.write_text(json.dumps(document), encoding="utf-8")
    else:
        summaries = api.workflow_summaries
        monkeypatch.setattr(summaries, "SUMMARIES_VERSION", summaries.SUMMARIES_VERSION + 1)
        summaries._made_with.cache_clear()
    _restart()
    compiled.clear()

    assert project.listed() == first
    assert compiled == ["first"]
    _restart()
    assert project.listed() == first
    assert compiled == ["first"]
    if damage == "other version":
        api.workflow_summaries._made_with.cache_clear()


def test_a_list_that_cannot_be_saved_still_answers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _Project(tmp_path, {"first": _plain("First")})

    def full(*_args: Any, **_kwargs: Any) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(api.workflow_summaries, "replace_file", full)
    assert project.listed()["first"]["status"] == "Ready"
    assert not (project.data / "radish" / "workflow-summaries.json").exists()
