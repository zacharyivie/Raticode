"""Preflight's path checks: missing, created by a needed node, wrong kind and dynamic paths."""

from __future__ import annotations

import codecs
from pathlib import Path
from typing import Any

import pytest

from gofer.rattish.preflight import DEFAULT_PREFLIGHT_CHECKS, PreflightContext, PreflightFailure
from gofer.rattish.runtime import DEFAULT_NODE_HANDLERS

MISSING = "RATTISH_PREFLIGHT_RESOURCE_MISSING"

# (node type, check ID, configuration field, kind the path must be, label in the message)
PATH_CHECKS = [
    ("raticode.agent", "prompt-path-readable", "prompt_path", "file", "Agent prompt file"),
    ("raticode.agent", "working-dir-available", "working_dir", "folder", "Agent working directory"),
    (
        "raticode.common_llm_task",
        "working-dir-available",
        "working_dir",
        "folder",
        "Agent working directory",
    ),
    ("raticode.local_vectorize", "source-readable", "source_path", "any", "Local vector source"),
    ("raticode.local_search", "index-readable", "index_path", "file", "Local vector index"),
    (
        "raticode.bash_command",
        "working-dir-available",
        "working_dir",
        "folder",
        "Bash working directory",
    ),
    ("raticode.python_script", "script-readable", "script_path", "file", "Script file"),
    ("raticode.shell_script", "script-readable", "script_path", "file", "Script file"),
    ("raticode.read_file", "path-readable", "path", "file", "Input file"),
    ("raticode.file", "path-readable", "path", "file", "Input file"),
    ("raticode.folder", "path-readable", "path", "folder", "Folder"),
    ("raticode.prompt_file", "template-readable", "template_path", "file", "Prompt template"),
]

CASE_IDS = [f"{handler.removeprefix('raticode.')}/{check}" for handler, check, *_ in PATH_CHECKS]
each_path_check = pytest.mark.parametrize(
    ("handler", "check_id", "field", "kind", "label"), PATH_CHECKS, ids=CASE_IDS
)


def _context(project_root: Path) -> PreflightContext:
    return PreflightContext(
        project_root=project_root,
        data_dir=project_root / "data",
        subscriptions={},
        handlers=DEFAULT_NODE_HANDLERS,
        registry=DEFAULT_PREFLIGHT_CHECKS,
    )


def _node(handler: str, configuration: dict[str, Any], *, needs: bool = False) -> dict[str, Any]:
    return {
        "id": "step",
        "runtime_handler": handler,
        "configuration": configuration,
        "bindings": [],
        "readiness": {"needs": ["earlier"] if needs else []},
    }


def _run(
    tmp_path: Path, handler: str, check_id: str, field: str, value: str, *, needs: bool = False
) -> PreflightFailure | None:
    checker = DEFAULT_PREFLIGHT_CHECKS.get(handler, check_id)
    assert checker is not None
    return checker(_node(handler, {field: value}, needs=needs), _context(tmp_path))


def _unavailable(label: str, kind: str, path: Path) -> PreflightFailure:
    ending = "inaccessible" if kind == "folder" else "unreadable"
    message = f"{label} {path} is unavailable or {ending}."
    return PreflightFailure(MISSING, message, {"path": str(path)})


@each_path_check
def test_missing_path_is_reported_with_its_label(
    tmp_path: Path, handler: str, check_id: str, field: str, kind: str, label: str
) -> None:
    failure = _run(tmp_path, handler, check_id, field, "missing/thing")

    assert failure == _unavailable(label, kind, tmp_path / "missing" / "thing")


@each_path_check
def test_missing_path_passes_when_a_needed_node_may_create_it(
    tmp_path: Path, handler: str, check_id: str, field: str, kind: str, label: str
) -> None:
    _ = kind, label
    assert _run(tmp_path, handler, check_id, field, "missing/thing", needs=True) is None


@each_path_check
@pytest.mark.parametrize("needs", [False, True], ids=["no-needs", "needs"])
def test_wrong_kind_of_path_is_reported_even_with_needs(
    tmp_path: Path, handler: str, check_id: str, field: str, kind: str, label: str, needs: bool
) -> None:
    path = tmp_path / "thing"
    if kind == "folder":
        path.write_text("not a folder", encoding="utf-8")
    else:
        path.mkdir()

    failure = _run(tmp_path, handler, check_id, field, "thing", needs=needs)

    # A step that takes any kind of path accepts a folder.
    assert failure == (None if kind == "any" else _unavailable(label, kind, path))


@each_path_check
def test_right_kind_of_path_passes(
    tmp_path: Path, handler: str, check_id: str, field: str, kind: str, label: str
) -> None:
    _ = label
    path = tmp_path / "thing"
    if kind == "folder":
        path.mkdir()
    else:
        path.write_text("Plain text.", encoding="utf-8")

    assert _run(tmp_path, handler, check_id, field, "thing") is None


@each_path_check
def test_dynamic_path_is_left_for_the_run(
    tmp_path: Path, handler: str, check_id: str, field: str, kind: str, label: str
) -> None:
    _ = kind, label
    assert _run(tmp_path, handler, check_id, field, "missing/{{ name }}") is None


@each_path_check
def test_path_bound_from_another_node_is_left_for_the_run(
    tmp_path: Path, handler: str, check_id: str, field: str, kind: str, label: str
) -> None:
    _ = kind, label
    checker = DEFAULT_PREFLIGHT_CHECKS.get(handler, check_id)
    assert checker is not None
    node = _node(handler, {field: "missing/thing"})
    node["bindings"] = [{"name": field.replace("_", "-")}]

    assert checker(node, _context(tmp_path)) is None


@pytest.mark.parametrize(
    ("handler", "check_id", "field"),
    [
        ("raticode.agent", "prompt-path-readable", "prompt_path"),
        ("raticode.prompt_file", "template-readable", "template_path"),
    ],
)
def test_unset_optional_template_is_not_checked(
    tmp_path: Path, handler: str, check_id: str, field: str
) -> None:
    checker = DEFAULT_PREFLIGHT_CHECKS.get(handler, check_id)
    assert checker is not None
    assert checker(_node(handler, {field: None}), _context(tmp_path)) is None


def test_unset_bash_working_dir_checks_the_project_folder(tmp_path: Path) -> None:
    checker = DEFAULT_PREFLIGHT_CHECKS.get("raticode.bash_command", "working-dir-available")
    assert checker is not None
    node = _node("raticode.bash_command", {"working_dir": None})

    assert checker(node, _context(tmp_path)) is None
    project = tmp_path / "gone"
    assert checker(node, _context(project)) == _unavailable(
        "Bash working directory", "folder", project
    )


@pytest.mark.parametrize(
    ("handler", "check_id", "field"),
    [
        ("raticode.agent", "prompt-path-readable", "prompt_path"),
        ("raticode.prompt_file", "template-readable", "template_path"),
    ],
)
def test_present_template_is_still_validated(
    tmp_path: Path, handler: str, check_id: str, field: str
) -> None:
    template = tmp_path / "prompt.md"
    template.write_text("Hello {{ unknown_name }}", encoding="utf-8")
    checker = DEFAULT_PREFLIGHT_CHECKS.get(handler, check_id)
    assert checker is not None

    failure = checker(_node(handler, {field: "prompt.md"}), _context(tmp_path))

    assert failure is not None
    assert failure.code == "RATTISH_PREFLIGHT_PROMPT_TEMPLATE_INVALID"
    assert failure.details == {"path": str(template)}


WRITE_ENCODING_STEPS = ["raticode.local_vectorize", "raticode.prompt_file", "raticode.write_file"]


def test_one_encoding_check_serves_vectorize_prompt_file_and_write_file() -> None:
    checkers = {
        DEFAULT_PREFLIGHT_CHECKS.get(handler, "encoding-supported")
        for handler in WRITE_ENCODING_STEPS
    }
    read_checker = DEFAULT_PREFLIGHT_CHECKS.get("raticode.read_file", "encoding-supported")

    assert len(checkers) == 1
    assert None not in checkers
    assert read_checker not in checkers


@pytest.mark.parametrize("handler", WRITE_ENCODING_STEPS)
def test_encoding_check_reports_an_unknown_encoding(tmp_path: Path, handler: str) -> None:
    checker = DEFAULT_PREFLIGHT_CHECKS.get(handler, "encoding-supported")
    assert checker is not None
    with pytest.raises(LookupError) as lookup:
        codecs.lookup("no-such-codec")

    assert checker(_node(handler, {"encoding": "utf-8"}), _context(tmp_path)) is None
    assert checker(_node(handler, {"encoding": "no-such-codec"}), _context(tmp_path)) == (
        PreflightFailure(
            "RATTISH_PREFLIGHT_CONFIGURATION_INVALID",
            str(lookup.value),
            {"encoding": "no-such-codec"},
        )
    )


def test_read_encoding_check_still_reports_the_errors_handler(tmp_path: Path) -> None:
    checker = DEFAULT_PREFLIGHT_CHECKS.get("raticode.read_file", "encoding-supported")
    assert checker is not None
    node = _node("raticode.read_file", {"encoding": "utf-8", "errors": "no-such-handler"})

    failure = checker(node, _context(tmp_path))

    assert failure is not None
    assert failure.code == "RATTISH_PREFLIGHT_CONFIGURATION_INVALID"
    assert failure.details == {"encoding": "utf-8", "errors": "no-such-handler"}
