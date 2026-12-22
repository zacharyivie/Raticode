from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from gofer.rattish import artifacts, ir_validation, runtime
from gofer.rattish.ir_validation import ValidatedRattishIR


def test_repeated_compilation_reuses_assets_but_reads_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = artifacts.rattish_asset_root()
    artifacts._cached_compiler.cache_clear()
    artifacts._cached_provider_contracts.cache_clear()
    artifacts._diagnostic_validator.cache_clear()
    reads: list[Path] = []
    original = Path.read_text

    def read_text(path: Path, *args: object, **kwargs: object) -> str:
        if path.is_relative_to(root):
            reads.append(path)
        return original(path, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", read_text)
    source = tmp_path / "workflow.rattish"
    source.write_text("Rattish: 1\n\nWorkflow:\n  name: Example\n", encoding="utf-8")
    first = artifacts.compile_rattish_file(source, data_dir=tmp_path / "data")
    assert not first.cache_hit
    assert reads
    artifacts.compile_rattish_file(source, data_dir=tmp_path / "data")
    reads.clear()
    assert artifacts.compile_rattish_file(source, data_dir=tmp_path / "data").cache_hit
    assert reads == []
    source.write_text("Rattish: 1\n\nWorkflow:\n  name: Changed\n", encoding="utf-8")
    changed = artifacts.compile_rattish_file(source, data_dir=tmp_path / "data")
    assert not changed.cache_hit
    assert changed.ir["workflow"]["name"] == "Changed"


def test_asset_caches_invalidate_edits_replacements_and_removal(tmp_path: Path) -> None:
    root = tmp_path / "assets"
    original = artifacts.rattish_asset_root()
    for directory in ("schemas", "contracts", "providers"):
        shutil.copytree(original / directory, root / directory)
    compiler = artifacts._compiler(root)
    providers = artifacts._provider_contracts(root)
    assert artifacts._compiler(root) is compiler
    assert artifacts._provider_contracts(root) is providers

    contract = next((root / "contracts").glob("*.json"))
    contract.write_text(contract.read_text() + "\n")
    assert artifacts._compiler(root) is not compiler
    provider = next((root / "providers").glob("*.json"))
    replacement = provider.with_suffix(".tmp")
    replacement.write_text(provider.read_text() + "\n")
    replacement.replace(provider)
    assert artifacts._provider_contracts(root) is not providers
    provider.unlink()
    assert len(artifacts._provider_contracts(root)) == len(providers) - 1

    schema = root / "schemas" / "diagnostic.schema.json"
    validator = artifacts._diagnostic_validator(artifacts._asset_identity([schema]))
    document = json.loads(schema.read_text())
    document["description"] = "Changed diagnostic schema"
    schema.write_text(json.dumps(document))
    assert artifacts._diagnostic_validator(artifacts._asset_identity([schema])) is not validator
    schema.unlink()
    with pytest.raises(FileNotFoundError):
        artifacts._asset_identity([schema])


BASH_WORKFLOW = (
    "Rattish: 1\n\nWorkflow:\n  name: Example\n\n"
    "Node step-1:\n  type: bash-command\n  command: echo hello\n"
)


class _LoadIrCalls:
    """Counts artifacts.load_ir calls and records the errors they raise."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.calls = 0
        self.errors: list[Exception] = []
        original = artifacts.load_ir

        def counted(*args: Any, **kwargs: Any) -> Any:
            self.calls += 1
            try:
                return original(*args, **kwargs)
            except Exception as exc:
                self.errors.append(exc)
                raise

        monkeypatch.setattr(artifacts, "load_ir", counted)


def _artifact_path(data_dir: Path) -> Path:
    [path] = list(data_dir.rglob("*.json"))
    return path


def _fresh_memo() -> None:
    with artifacts._validated_artifacts_lock:
        artifacts._validated_artifacts.clear()


def test_starters_with_bound_urls_reuse_the_compiled_artifact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fresh_memo()
    loads = _LoadIrCalls(monkeypatch)
    starters = Path(__file__).parents[2] / "rattish" / "starters"
    for name in ("notify-on-condition", "summarize-a-link"):
        source = tmp_path / name / "workflow.rattish"
        source.parent.mkdir()
        shutil.copyfile(starters / name / source.name, source)
        first = artifacts.compile_rattish_file(source, data_dir=tmp_path / "data")
        assert not first.cache_hit
        for _ in range(2):
            again = artifacts.compile_rattish_file(source, data_dir=tmp_path / "data")
            assert again.cache_hit, loads.errors
            assert again.ir == first.ir
    assert loads.calls == 2


def test_cache_hit_reuses_validated_artifact_without_load_ir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fresh_memo()
    loads = _LoadIrCalls(monkeypatch)
    source = tmp_path / "workflow.rattish"
    source.write_text(BASH_WORKFLOW, encoding="utf-8")
    data_dir = tmp_path / "data"

    compiled = artifacts.compile_rattish_file(source, data_dir=data_dir)
    assert not compiled.cache_hit
    assert loads.calls == 0

    first_hit = artifacts.compile_rattish_file(source, data_dir=data_dir)
    assert first_hit.cache_hit
    assert loads.calls == 1

    for _ in range(3):
        repeat = artifacts.compile_rattish_file(source, data_dir=data_dir)
        assert repeat.cache_hit
        assert repeat.ir == first_hit.ir
        assert repeat.source_path == first_hit.source_path
    assert loads.calls == 1


def test_one_changed_artifact_byte_runs_full_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fresh_memo()
    loads = _LoadIrCalls(monkeypatch)
    source = tmp_path / "workflow.rattish"
    source.write_text(BASH_WORKFLOW, encoding="utf-8")
    data_dir = tmp_path / "data"
    artifacts.compile_rattish_file(source, data_dir=data_dir)
    assert artifacts.compile_rattish_file(source, data_dir=data_dir).cache_hit
    assert loads.calls == 1

    # A harmless one-byte change (the trailing newline) is still validated in full.
    path = _artifact_path(data_dir)
    raw = path.read_bytes()
    assert raw.endswith(b"\n")
    path.write_bytes(raw[:-1] + b" ")
    accepted = artifacts.compile_rattish_file(source, data_dir=data_dir)
    assert accepted.cache_hit
    assert loads.calls == 2
    assert loads.errors == []


def test_tampered_artifact_is_rejected_after_a_remembered_hit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fresh_memo()
    loads = _LoadIrCalls(monkeypatch)
    source = tmp_path / "workflow.rattish"
    source.write_text(BASH_WORKFLOW, encoding="utf-8")
    data_dir = tmp_path / "data"
    artifacts.compile_rattish_file(source, data_dir=data_dir)
    trusted = artifacts.compile_rattish_file(source, data_dir=data_dir)
    assert trusted.cache_hit
    assert artifacts.compile_rattish_file(source, data_dir=data_dir).cache_hit
    assert loads.calls == 1

    path = _artifact_path(data_dir)
    raw = path.read_bytes()
    original = b'"runtime_handler":"raticode.bash_command"'
    assert raw.count(original) == 1
    tampered = raw.replace(original, b'"runtime_handler":"raticode.bash_commanD"')
    assert len(tampered) == len(raw)
    assert sum(a != b for a, b in zip(raw, tampered, strict=True)) == 1
    path.write_bytes(tampered)

    result = artifacts.compile_rattish_file(source, data_dir=data_dir)
    assert loads.calls == 2
    assert len(loads.errors) == 1
    assert isinstance(loads.errors[0], artifacts.InvalidRattishIrError)
    # The tampered file was not trusted: the source was compiled again.
    assert not result.cache_hit
    assert result.ir["nodes"][0]["runtime_handler"] == "raticode.bash_command"
    assert b"raticode.bash_commanD" not in path.read_bytes()


def test_changed_ir_schema_misses_remembered_artifact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fresh_memo()
    root = tmp_path / "assets"
    original = artifacts.rattish_asset_root()
    for directory in ("schemas", "contracts", "providers"):
        shutil.copytree(original / directory, root / directory)
    monkeypatch.setattr(artifacts, "rattish_asset_root", lambda: root)
    loads = _LoadIrCalls(monkeypatch)
    source = tmp_path / "workflow.rattish"
    source.write_text(BASH_WORKFLOW, encoding="utf-8")
    data_dir = tmp_path / "data"
    artifacts.compile_rattish_file(source, data_dir=data_dir)
    assert artifacts.compile_rattish_file(source, data_dir=data_dir).cache_hit
    assert artifacts.compile_rattish_file(source, data_dir=data_dir).cache_hit
    assert loads.calls == 1

    schema_path = root / "schemas" / "ir.schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    schema["description"] = "Changed IR schema"
    schema_path.write_text(json.dumps(schema), encoding="utf-8")
    assert artifacts.compile_rattish_file(source, data_dir=data_dir).cache_hit
    assert loads.calls == 2


def test_cache_hits_return_copies_callers_cannot_share(tmp_path: Path) -> None:
    _fresh_memo()
    source = tmp_path / "workflow.rattish"
    source.write_text(
        "Rattish: 1\nWorkflow:\n  name: W\nNode x:\n  type: jev\n  question: Q?\n  state: s\n",
        encoding="utf-8",
    )
    data_dir = tmp_path / "data"
    artifacts.compile_rattish_file(source, data_dir=data_dir)
    first = artifacts.compile_rattish_file(source, data_dir=data_dir)
    second = artifacts.compile_rattish_file(source, data_dir=data_dir)
    assert first.cache_hit and second.cache_hit
    assert isinstance(first.ir, ValidatedRattishIR)
    assert first.ir is not second.ir
    assert first.ir["workflow"] is not second.ir["workflow"]
    assert [item["code"] for item in first.diagnostics] == ["RATTISH_JEV_CRITERIA_MISSING"]
    assert first.diagnostics[0] is not second.diagnostics[0]

    with pytest.raises(TypeError):
        first.ir["workflow"]["name"] = "Changed"  # type: ignore[index]
    # Even writes that bypass the frozen IR, or edit diagnostics, stay with that caller.
    dict.__setitem__(first.ir["workflow"], "name", "Changed")
    first.diagnostics[0]["message"] = "Changed"
    third = artifacts.compile_rattish_file(source, data_dir=data_dir)
    assert third.cache_hit
    assert third.ir["workflow"]["name"] == "W"
    assert third.diagnostics[0]["message"] != "Changed"


def test_memo_holds_at_most_the_configured_number_of_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fresh_memo()
    monkeypatch.setattr(artifacts, "VALIDATED_ARTIFACT_LIMIT", 2)
    loads = _LoadIrCalls(monkeypatch)
    data_dir = tmp_path / "data"
    sources = []
    for index in range(3):
        source = tmp_path / f"w{index}" / "workflow.rattish"
        source.parent.mkdir()
        source.write_text(BASH_WORKFLOW, encoding="utf-8")
        artifacts.compile_rattish_file(source, data_dir=data_dir)
        assert artifacts.compile_rattish_file(source, data_dir=data_dir).cache_hit
        sources.append(source)
    assert len(artifacts._validated_artifacts) == 2
    assert loads.calls == 3
    # The oldest entry was evicted, so it is validated again; the newest is remembered.
    assert artifacts.compile_rattish_file(sources[0], data_dir=data_dir).cache_hit
    assert loads.calls == 4
    assert artifacts.compile_rattish_file(sources[2], data_dir=data_dir).cache_hit
    assert loads.calls == 4


def test_load_ir_reuses_validators_and_checks_each_output_schema_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "workflow.rattish"
    source.write_text(BASH_WORKFLOW, encoding="utf-8")
    compiled = artifacts.compile_rattish_file(source, data_dir=tmp_path / "data")
    compiler = artifacts._compiler(artifacts.rattish_asset_root())
    contracts = {contract.node_type: contract.document for contract in compiler.contracts}
    providers = artifacts._provider_contracts(artifacts.rattish_asset_root())
    schema = compiler.ir_validator.schema
    assert runtime._schema_validator(schema) is runtime._schema_validator(schema)

    built: list[object] = []
    original_validator = runtime.Draft202012Validator

    def counting_validator(*args: Any, **kwargs: Any) -> Any:
        built.append(args[0])
        return original_validator(*args, **kwargs)

    checks: list[object] = []
    original_check = ir_validation.validate_schema

    def counting_check(value: dict[str, Any]) -> None:
        checks.append(value)
        original_check(value)

    monkeypatch.setattr(runtime, "Draft202012Validator", counting_validator)
    monkeypatch.setattr(ir_validation, "validate_schema", counting_check)
    document = json.loads(json.dumps(compiled.ir))
    runtime.load_ir(document, schema, contracts, providers, {})
    built.clear()
    checks.clear()
    runtime.load_ir(document, schema, contracts, providers, {})
    assert built == []
    assert checks == []

    # A schema the cache has never accepted is still checked, and rejected every time.
    document["nodes"][0]["output"]["schema"] = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$ref": "https://example.com/remote.json",
    }
    for _ in range(2):
        with pytest.raises(runtime.InvalidRattishIrError, match="invalid JSON Schema"):
            runtime.load_ir(document, schema, contracts, providers, {})
    assert len(checks) == 2


def _write_source(path: Path, source: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return path


def _plain_workflow(name: str) -> str:
    return f"Rattish: 1\nWorkflow:\n  name: {name}\n"


CHILD_WORKFLOW = (
    "Rattish: 1\nWorkflow:\n  name: Child\n  interface-version: 1\n"
    "Node run:\n  type: bash-command\n  command: printf child\n"
)


def _parent_workflow(reference: str) -> str:
    return f"Rattish: 1\nWorkflow:\n  name: Parent\nNode child:\n  type: workflow\n  {reference}\n"


def _count_parses(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Clear the references cache and record each source artifacts parses."""
    artifacts._workflow_references.cache_clear()
    parsed: list[str] = []
    original = artifacts.parse_rattish

    def counted(source: str, *args: Any, **kwargs: Any) -> Any:
        parsed.append(source)
        return original(source, *args, **kwargs)

    monkeypatch.setattr(artifacts, "parse_rattish", counted)
    return parsed


def test_workflow_listing_parses_each_unchanged_source_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The run monitor lists workflows every 5 s; unchanged sources aren't parsed again."""
    from gofer.ui.api import list_workflow_payloads, open_project_payload

    project = tmp_path / "project"
    sources = [
        _write_source(project / ".raticode" / name / "workflow.rattish", _plain_workflow(name))
        for name in ("first", "second", "third")
    ]
    registry = tmp_path / "data"
    open_project_payload(project, registry_dir=registry)
    parsed = _count_parses(monkeypatch)

    first = list_workflow_payloads(registry)
    assert [item["status"] for item in first["workflows"]] == ["Ready"] * 3
    assert len(parsed) == 3
    parsed.clear()
    list_workflow_payloads(registry)
    assert parsed == []

    sources[1].write_text(_plain_workflow("Edited"), encoding="utf-8")
    edited = list_workflow_payloads(registry)
    assert parsed == [_plain_workflow("Edited")]
    assert "Edited" in {item["name"] for item in edited["workflows"]}


def _listing_error_codes(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record the diagnostic code of each workflow a listing reports as broken."""
    from gofer.ui import api

    codes: list[str] = []
    original = api._rattish_validation_summary

    def recording(exc: BaseException) -> str:
        diagnostics = getattr(exc, "diagnostics", None) or getattr(
            exc.__cause__, "diagnostics", None
        )
        codes.extend(item.code for item in diagnostics or ())
        return original(exc)

    monkeypatch.setattr(api, "_rattish_validation_summary", recording)
    return codes


@pytest.mark.parametrize("change", ["unregister", "delete"])
def test_listing_sees_a_child_workflow_removed_after_its_parent_was_listed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    from gofer.rattish import workspaces
    from gofer.ui.api import list_workflow_payloads, open_project_payload

    project = tmp_path / "project"
    child = _write_source(project / ".raticode" / "child" / "workflow.rattish", CHILD_WORKFLOW)
    reference = (
        "workflow-id: child"
        if change == "unregister"
        else "workflow-path: .raticode/child/workflow.rattish"
    )
    _write_source(
        project / ".raticode" / "parent" / "workflow.rattish", _parent_workflow(reference)
    )
    registry = tmp_path / "data"
    open_project_payload(project, registry_dir=registry)
    parsed = _count_parses(monkeypatch)
    codes = _listing_error_codes(monkeypatch)

    for _ in range(2):
        before = list_workflow_payloads(registry)
        statuses = {item["name"]: item["status"] for item in before["workflows"]}
        assert statuses == {"Child": "Ready", "Parent": "Ready"}
    assert len(parsed) == 2  # each source once, then from the cache

    if change == "unregister":
        with workspaces._registry_transaction(registry.resolve()) as document:
            document["workflows"] = [
                item for item in document["workflows"] if item["id"] != "child"
            ]
        expected = {"RATTISH_CHILD_WORKFLOW_UNRESOLVED"}
    else:
        child.unlink()
        expected = {"RATTISH_CHILD_WORKFLOW_UNRESOLVED", "RATTISH_WORKFLOW_PATH_INVALID"}

    after = list_workflow_payloads(registry)
    parent = next(item for item in after["workflows"] if item["name"] == "Parent")
    assert parent["status"] == "Error"
    assert codes and set(codes) <= expected, codes

    # The same listing without the cache reports the same error.
    cached_codes = list(codes)
    codes.clear()
    artifacts._workflow_references.cache_clear()
    uncached = list_workflow_payloads(registry)
    assert next(item for item in uncached["workflows"] if item["name"] == "Parent") == parent
    assert codes == cached_codes
