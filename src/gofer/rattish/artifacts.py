"""Disk-backed Rattish compilation and internal IR artifact caching."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import threading
from collections import OrderedDict
from collections.abc import Hashable, Iterable, Mapping
from dataclasses import dataclass
from functools import cached_property, lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast

from jsonschema import Draft202012Validator  # type: ignore[import-untyped]
from jsonschema.exceptions import ValidationError  # type: ignore[import-untyped]

from gofer.rattish.compiler import (
    RATTISH_COMPILER_VERSION,
    CompileContext,
    CompileResult,
    RattishCompiler,
    ReferencedWorkflow,
)
from gofer.rattish.contracts import canonical_json_bytes, json_fingerprint
from gofer.rattish.diagnostics import (
    RattishCompileError,
    RattishDiagnostic,
    RattishError,
    RattishParseError,
    SourceSpan,
)
from gofer.rattish.ir_validation import ValidatedRattishIR, copy_validated_ir
from gofer.rattish.migration import migrate_source
from gofer.rattish.parser import parse_rattish
from gofer.rattish.project_paths import project_path
from gofer.rattish.provider_contracts import ProviderContract, load_provider_contracts
from gofer.rattish.runtime import (
    InvalidRattishIrError,
    _workflow_interface_fingerprint,
    load_ir,
)
from gofer.rattish.storage import registered_source_root
from gofer.utils.atomic_output import replace_file
from gofer.utils.brand_compat import LEGACY_WORKSPACE_DIRECTORIES
from gofer.utils.paths import get_data_dir

if TYPE_CHECKING:
    from gofer.rattish.workspaces import RegisteredWorkflow, RegistrySnapshot

ARTIFACT_VERSION = 1
# Cached artifacts that already passed full validation, keyed by the exact file
# bytes and everything the validation depended on.
VALIDATED_ARTIFACT_LIMIT = 256
# Sources that failed to compile or parse, by the same inputs. Listings poll every
# registered workflow every few seconds and a broken one would compile on each poll.
REMEMBERED_FAILURE_LIMIT = 256


class RattishArtifactError(RuntimeError):
    """Raised when source or an internal artifact cannot be read or written."""


@dataclass(frozen=True, slots=True)
class CompiledArtifact:
    ir: dict[str, Any]
    diagnostics: tuple[dict[str, Any], ...]
    cache_hit: bool
    source_path: Path


class CompilationAssets:
    """One request's installed schemas and contracts, shared by all its workflows.

    Load lazily so missing assets still produce a diagnostic on the affected workflow.
    A new listing checks the installed files again, even on an artifact cache hit.
    """

    @cached_property
    def root(self) -> Path:
        return rattish_asset_root()

    @cached_property
    def compiler_identity(self) -> AssetIdentity:
        return _compiler_asset_identity(self.root)

    @cached_property
    def compiler(self) -> RattishCompiler:
        return _cached_compiler(self.root, self.compiler_identity)

    @cached_property
    def provider_identity(self) -> AssetIdentity:
        return _provider_asset_identity(self.root)

    @cached_property
    def providers(self) -> dict[str, ProviderContract]:
        return _cached_provider_contracts(self.root, self.provider_identity)

    @cached_property
    def installed_identity(self) -> AssetIdentity:
        """The identity of every installed file a compile's result can depend on.

        Equal identities are one object, so comparing two of them is cheap.
        """
        return _one_identity(self.compiler_identity + self.provider_identity)

    @cached_property
    def diagnostic_identity(self) -> AssetIdentity:
        return _asset_identity([self.root / "schemas" / "diagnostic.schema.json"])


def compile_rattish_file(
    source_path: Path,
    *,
    data_dir: Path | None = None,
    workflow_id: str | None = None,
    project_root: Path | None = None,
    registry: RegistrySnapshot | None = None,
    assets: CompilationAssets | None = None,
) -> CompiledArtifact:
    """Compile one source file or return its validated internal cached artifact.

    registry is a registry listing already taken for this request, so compiling many
    workflows, and the workflows they reference, reads the registry once. Without one,
    each lookup reads it.
    """
    resolved_data_dir = (data_dir or get_data_dir()).expanduser().resolve()
    return _compile_rattish_file(
        source_path.expanduser().resolve(),
        data_dir=resolved_data_dir,
        workflow_id=workflow_id,
        project_root=project_root,
        stack=(),
        registry=registry,
        assets=assets or CompilationAssets(),
    )


def compile_rattish_source(
    source: str,
    source_path: Path,
    *,
    data_dir: Path | None = None,
    workflow_id: str | None = None,
    project_root: Path | None = None,
) -> CompileResult:
    """Compile an unsaved Rattish buffer without publishing an artifact."""
    resolved_source_path = source_path.expanduser().resolve()
    resolved_data_dir = (data_dir or get_data_dir()).expanduser().resolve()
    assets = CompilationAssets()
    compiler = assets.compiler
    providers = assets.providers
    registered = _registered_source(resolved_source_path, resolved_data_dir)
    resolved_workflow_id = (
        workflow_id
        or (registered.workflow_id if registered is not None else None)
        or _validation_workflow_id(resolved_source_path)
    )
    resolved_project_root = (
        project_root.expanduser().resolve()
        if project_root is not None
        else registered.project_root
        if registered is not None
        else resolved_source_path.parent
    )
    try:
        entrypoint = resolved_source_path.relative_to(resolved_project_root).as_posix()
    except ValueError:
        entrypoint = resolved_source_path.as_posix()
    referenced = _referenced_workflows(
        source,
        source_path=resolved_source_path,
        project_root=resolved_project_root,
        data_dir=resolved_data_dir,
        stack=(resolved_source_path,),
        assets=assets,
    )
    return compiler.compile(
        source,
        CompileContext(
            workflow_id=resolved_workflow_id,
            project_root=resolved_project_root,
            entrypoint=entrypoint,
            compiler_version=RATTISH_COMPILER_VERSION,
            provider_contracts=providers,
            referenced_workflows=referenced,
        ),
    )


def _compile_rattish_file(
    source_path: Path,
    *,
    data_dir: Path,
    workflow_id: str | None,
    project_root: Path | None,
    stack: tuple[Path, ...],
    assets: CompilationAssets,
    registry: RegistrySnapshot | None = None,
) -> CompiledArtifact:
    try:
        source_path = migrate_source(source_path)
        source = source_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise RattishArtifactError(f"Could not read Rattish source {source_path}: {exc}") from exc

    compiler = assets.compiler
    provider_contracts = assets.providers
    registered = _registered_source(source_path, data_dir, registry=registry)
    resolved_workflow_id = (
        workflow_id
        or (registered.workflow_id if registered is not None else None)
        or _validation_workflow_id(source_path)
    )
    resolved_project_root = (
        project_root.expanduser().resolve()
        if project_root is not None
        else registered.project_root
        if registered is not None
        else source_path.parent
    )
    referenced = _referenced_workflows(
        source,
        source_path=source_path,
        project_root=resolved_project_root,
        data_dir=data_dir,
        stack=(*stack, source_path),
        assets=assets,
        registry=registry,
    )
    try:
        entrypoint = source_path.relative_to(resolved_project_root).as_posix()
    except ValueError:
        entrypoint = source_path.as_posix()
    context = CompileContext(
        workflow_id=resolved_workflow_id,
        project_root=resolved_project_root,
        entrypoint=entrypoint,
        compiler_version=RATTISH_COMPILER_VERSION,
        provider_contracts=provider_contracts,
        referenced_workflows=referenced,
    )
    cache_inputs = _cache_inputs(
        source_path,
        source,
        resolved_workflow_id,
        resolved_project_root,
        compiler,
        provider_contracts,
        referenced,
    )
    cache_path = _cache_path(data_dir, source_path, resolved_workflow_id, registry=registry)
    cached = _read_cached_artifact(cache_path, cache_inputs, assets, referenced)
    if cached is not None:
        return cached

    # The artifact file records only successful compiles, so a broken source misses it
    # every time. Its diagnostics depend only on these inputs; reuse them instead.
    failure_key = (
        cache_inputs,
        str(source_path),
        hashlib.sha256(source.encode("utf-8")).hexdigest(),
        str(assets.root),
        assets.compiler_identity,
        assets.diagnostic_identity,
    )
    _compile_failures.raise_if_remembered(failure_key)
    try:
        result = compiler.compile(source, context)
    except RattishError as exc:
        _compile_failures.remember(failure_key, exc)
        raise
    diagnostics = tuple(item.to_json() for item in result.diagnostics)
    document = {
        "artifact_version": ARTIFACT_VERSION,
        "cache_inputs": cache_inputs,
        "source_path": str(source_path),
        "diagnostics": list(diagnostics),
        "ir": result.ir,
    }
    _write_json_atomic(cache_path, document)
    return CompiledArtifact(result.ir, diagnostics, False, source_path)


def _referenced_workflows(
    source: str,
    *,
    source_path: Path,
    project_root: Path,
    data_dir: Path,
    stack: tuple[Path, ...],
    assets: CompilationAssets,
    registry: RegistrySnapshot | None = None,
) -> dict[tuple[str, str], ReferencedWorkflow]:
    """Resolve and compile the child workflows ``source`` references.

    Finding the references is cached by source text. Resolving them is not: registry,
    file and child-source changes are seen on every call.
    """
    resolved: dict[tuple[str, str], ReferencedWorkflow] = {}
    for reference in _workflow_references(source_path.name, source):
        node_name, field_name, value, span = reference
        if field_name == "workflow-id":
            from gofer.rattish.workspaces import find_registered_workflow

            try:
                child_registration = (
                    registry.find(value)
                    if registry is not None
                    else find_registered_workflow(value, registry_dir=data_dir)
                )
            except (ValueError, OSError) as exc:
                raise _workflow_compile_error(
                    "RATTISH_CHILD_WORKFLOW_UNRESOLVED",
                    str(exc),
                    source_path.name,
                    span,
                    {"node": node_name, "workflow_id": value},
                ) from exc
            child_path = child_registration.entrypoint.expanduser().resolve()
            child_project_root = child_registration.project_root
            child_id = child_registration.workflow_id
            source_kind: Literal["registry", "project_path"] = "registry"
            key = (source_kind, value.lower())
            locator = child_registration.workflow_id
        else:
            try:
                child_path = migrate_source(project_path(project_root, value).resolve())
            except (ValueError, OSError) as exc:
                raise _workflow_compile_error(
                    "RATTISH_WORKFLOW_PATH_INVALID",
                    str(exc),
                    source_path.name,
                    span,
                    {"node": node_name, "workflow_path": value},
                ) from exc
            if child_path.suffix.lower() not in {".rattish", ".rad"}:
                raise _workflow_compile_error(
                    "RATTISH_WORKFLOW_PATH_INVALID",
                    "Referenced workflow paths must name a .rattish source file.",
                    source_path.name,
                    span,
                    {"node": node_name, "workflow_path": value},
                )
            child_project_root = project_root
            child_id = _validation_workflow_id(child_path)
            source_kind = "project_path"
            key = (source_kind, value)
            locator = value
        if child_path in stack:
            chain = [str(item) for item in (*stack, child_path)]
            raise _workflow_compile_error(
                "RATTISH_WORKFLOW_RECURSION",
                "Recursive workflow reference detected: " + " -> ".join(chain),
                source_path.name,
                span,
                {"node": node_name, "chain": chain},
            )
        try:
            child = _compile_rattish_file(
                child_path,
                data_dir=data_dir,
                workflow_id=child_id,
                project_root=child_project_root,
                stack=stack,
                assets=assets,
                registry=registry,
            )
        except RattishArtifactError as exc:
            raise _workflow_compile_error(
                "RATTISH_CHILD_WORKFLOW_UNRESOLVED",
                str(exc),
                source_path.name,
                span,
                {
                    "node": node_name,
                    "source_kind": source_kind,
                    "source": locator,
                },
            ) from exc
        resolved[key] = ReferencedWorkflow(
            source_kind=source_kind,
            source=locator,
            source_path=child_path,
            ir=child.ir,
        )
    return resolved


def may_read_other_files(source_path: Path) -> bool:
    """Whether compiling this source can read more than the source, or that can't be told.

    It reads the workflows a node calls and the schema an ``output-schema-path`` names.
    """
    try:
        source = source_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return True
    if "schema-path" in source.lower():
        return True
    try:
        return bool(_workflow_references(source_path.name, source))
    except RattishError:
        # Source that doesn't parse fails before any reference is followed.
        return False


# One child workflow reference: node name, field name (workflow-id or workflow-path),
# the field's value and its span in the source.
WorkflowReference = tuple[str, Literal["workflow-id", "workflow-path"], str, SourceSpan]


@lru_cache(maxsize=128)
def _workflow_references(source_id: str, source: str) -> tuple[WorkflowReference, ...]:
    """The child workflow references in one source text, found once per text.

    Workflow listings compile every registered workflow on each poll; parsing was most of
    that work on a cache hit. lru_cache keeps no exceptions, so parse errors are kept
    in their own memo under the same key.
    """
    _parse_failures.raise_if_remembered((source_id, source))
    try:
        ast = parse_rattish(source, source_id=source_id)
    except RattishError as exc:
        _parse_failures.remember((source_id, source), exc)
        raise
    references: list[WorkflowReference] = []
    for node in ast["nodes"]:
        fields = {
            entry["name"]["canonical"]: entry
            for entry in node["entries"]
            if entry["kind"] == "field"
        }
        type_field = fields.get("type")
        if type_field is None or type_field["value"].get("canonical") != "workflow":
            continue
        id_field = fields.get("workflow-id")
        path_field = fields.get("workflow-path")
        if (id_field is None) == (path_field is None):
            continue
        field = id_field or path_field
        assert field is not None
        value_ast = field["value"]
        value = value_ast.get("value")
        if not isinstance(value, str) and value_ast.get("kind") == "identifier_value":
            value = value_ast.get("canonical")
        if not isinstance(value, str):
            continue
        references.append(
            (
                node["name"]["canonical"],
                "workflow-id" if id_field is not None else "workflow-path",
                value,
                SourceSpan.from_json(value_ast["span"]),
            )
        )
    return tuple(references)


# Installed assets are read-only during normal use. Include file identities so
# development edits and atomic replacements invalidate these bounded caches.
AssetIdentity = tuple[tuple[Path, int, int, int, int], ...]


@lru_cache(maxsize=8)
def _one_identity(identity: AssetIdentity) -> AssetIdentity:
    return identity


def _asset_identity(paths: list[Path]) -> AssetIdentity:
    identities = []
    for path in paths:
        stat = path.stat()
        identities.append((path, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size, stat.st_ino))
    return tuple(identities)


def _compiler_asset_identity(asset_root: Path) -> AssetIdentity:
    """The identity of every schema and node contract the compiler is built from."""
    paths = sorted((asset_root / "schemas").glob("*.json")) + sorted(
        (asset_root / "contracts").glob("*.json")
    )
    return _asset_identity(paths)


def _compiler(asset_root: Path) -> RattishCompiler:
    return _cached_compiler(asset_root, _compiler_asset_identity(asset_root))


@lru_cache(maxsize=8)
def _cached_compiler(asset_root: Path, identity: AssetIdentity) -> RattishCompiler:
    return RattishCompiler.from_paths(
        schema_root=asset_root / "schemas",
        contract_paths=sorted((asset_root / "contracts").glob("*.json")),
    )


def provider_contracts() -> dict[str, ProviderContract]:
    """The installed Rattish provider contracts, by Rattish provider ID."""
    return _provider_contracts(rattish_asset_root())


def _provider_asset_identity(asset_root: Path) -> AssetIdentity:
    return _asset_identity(
        [
            asset_root / "schemas" / "provider-contract.schema.json",
            *sorted((asset_root / "providers").glob("*.json")),
        ]
    )


def _provider_contracts(asset_root: Path) -> dict[str, ProviderContract]:
    return _cached_provider_contracts(asset_root, _provider_asset_identity(asset_root))


@lru_cache(maxsize=8)
def _cached_provider_contracts(
    asset_root: Path,
    identity: AssetIdentity,
) -> dict[str, ProviderContract]:
    return load_provider_contracts(
        asset_root / "schemas" / "provider-contract.schema.json",
        sorted((asset_root / "providers").glob("*.json")),
    )


@lru_cache(maxsize=8)
def _diagnostic_validator(identity: AssetIdentity) -> Draft202012Validator:
    schema = json.loads(identity[0][0].read_text(encoding="utf-8"))
    return Draft202012Validator(schema)


def rattish_asset_root() -> Path:
    packaged = Path(__file__).with_name("assets")
    if packaged.is_dir():
        return packaged
    repository = Path(__file__).parents[3] / "rattish"
    if repository.is_dir():
        return repository
    raise RattishArtifactError("Rattish schemas and node contracts are not installed.")


def rattish_docs_root() -> Path:
    """Return the installed Rattish specification directory."""
    asset_root = rattish_asset_root()
    packaged = asset_root / "docs"
    if packaged.is_dir():
        return packaged
    repository = asset_root / "spec"
    if repository.is_dir():
        return repository
    raise RattishArtifactError("Rattish language documentation is not installed.")


def rattish_assistant_skill_path() -> Path:
    """Return the workflow assistant skill bundled with this installation."""
    packaged = rattish_asset_root() / "assistant-skill" / "SKILL.md"
    if packaged.is_file():
        return packaged
    repository = Path(__file__).parents[3] / "skills" / "raticode-workflow-builder" / "SKILL.md"
    if repository.is_file():
        return repository
    raise RattishArtifactError("Raticode workflow-builder skill is not installed.")


def _cache_inputs(
    source_path: Path,
    source: str,
    workflow_id: str,
    project_root: Path,
    compiler: RattishCompiler,
    provider_contracts: Mapping[str, ProviderContract],
    referenced_workflows: Mapping[tuple[str, str], ReferencedWorkflow],
) -> str:
    normalized_source = source.replace("\r\n", "\n").replace("\r", "\n")
    contracts = [
        {
            "node_type": contract.node_type,
            "version": contract.version,
            "fingerprint": contract.fingerprint,
        }
        for contract in sorted(compiler.contracts, key=lambda item: item.node_type)
    ]
    providers = [
        {
            "provider_id": contract.provider_id,
            "version": contract.version,
            "fingerprint": contract.fingerprint,
        }
        for contract in sorted(provider_contracts.values(), key=lambda item: item.provider_id)
    ]
    return json_fingerprint(
        {
            "compiler_version": RATTISH_COMPILER_VERSION,
            "contracts": contracts,
            "provider_contracts": providers,
            "project_root": str(project_root),
            "referenced_workflows": [
                {
                    "source_kind": item.source_kind,
                    "source": item.source,
                    "workflow_id": item.ir["workflow"]["id"],
                    "compilation_fingerprint": item.ir["source"]["compilation_fingerprint"],
                }
                for item in sorted(
                    referenced_workflows.values(),
                    key=lambda value: (value.source_kind, value.source),
                )
            ],
            "source_fingerprint": (
                "sha256:" + hashlib.sha256(normalized_source.encode("utf-8")).hexdigest()
            ),
            "workflow_id": workflow_id,
        }
    )


def _cache_path(
    data_dir: Path,
    source_path: Path,
    workflow_id: str,
    *,
    registry: RegistrySnapshot | None = None,
) -> Path:
    legacy_path = _unregistered_cache_path(data_dir, source_path)
    workflow_root = registered_source_root(source_path, data_dir, registry=registry)
    if (
        workflow_root is None
        and source_path.name == "workflow.rattish"
        and source_path.parent.name == workflow_id
        and source_path.parent.parent.name in {".raticode", *LEGACY_WORKSPACE_DIRECTORIES}
    ):
        workflow_root = source_path.parent
    if workflow_root is None:
        return legacy_path
    path = workflow_root / "compiled" / legacy_path.name
    _move_legacy_file(legacy_path, path)
    return path


def _unregistered_cache_path(data_dir: Path, source_path: Path) -> Path:
    """Where a source no registered workflow owns keeps its compiled artifact."""
    source_key = hashlib.sha256(str(source_path).encode("utf-8")).hexdigest()
    return data_dir / "radish" / "artifacts" / f"{source_key}.json"


def forget_unregistered_artifacts(data_dir: Path, sources: Iterable[Path]) -> None:
    """Remove the compiled artifacts of sources about to be deleted, such as staged files.

    Compiling a workflow caches each ``workflow-path`` child it reads in the data folder.
    For a folder that is removed next, such as an import preview's, the cache would
    only grow.
    """
    resolved_data_dir = data_dir.expanduser().resolve()
    for source in sources:
        _unregistered_cache_path(resolved_data_dir, source.resolve()).unlink(missing_ok=True)


def _move_legacy_file(source: Path, destination: Path) -> None:
    """Move one old app-data artifact into its registered workflow workspace."""
    if destination.exists() or not source.is_file():
        return
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        os.replace(source, destination)
    except OSError:
        return


def _read_cached_artifact(
    path: Path,
    cache_inputs: str,
    assets: CompilationAssets,
    referenced_workflows: Mapping[tuple[str, str], ReferencedWorkflow],
) -> CompiledArtifact | None:
    try:
        raw = path.read_bytes()
        compiler = assets.compiler
        provider_contracts = assets.providers
        diagnostic_identity = assets.diagnostic_identity
        workflow_dependencies = {
            key: {
                "interface_fingerprint": _workflow_interface_fingerprint(workflow.ir),
                "compilation_fingerprint": workflow.ir["source"]["compilation_fingerprint"],
            }
            for key, workflow in referenced_workflows.items()
        }
        # Identical bytes checked against the same expected inputs, schemas and
        # contracts already passed everything below; any difference misses.
        memo_key = _validated_artifact_key(
            raw,
            cache_inputs,
            compiler,
            diagnostic_identity,
            provider_contracts,
            workflow_dependencies,
        )
        remembered = _remembered_artifact(memo_key)
        if remembered is not None:
            return remembered.compiled()
        document = json.loads(raw.decode("utf-8"))
        if (
            not isinstance(document, dict)
            or document.get("artifact_version") != ARTIFACT_VERSION
            or document.get("cache_inputs") != cache_inputs
            or not isinstance(document.get("diagnostics"), list)
            or not isinstance(document.get("ir"), dict)
        ):
            return None
        ir = load_ir(
            cast(dict[str, Any], document["ir"]),
            compiler.ir_validator.schema,
            {contract.node_type: contract.document for contract in compiler.contracts},
            provider_contracts,
            workflow_dependencies,
        )
        diagnostic_validator = _diagnostic_validator(diagnostic_identity)
        diagnostics = tuple(
            cast(dict[str, Any], item) for item in document["diagnostics"] if isinstance(item, dict)
        )
        if len(diagnostics) != len(document["diagnostics"]):
            return None
        for diagnostic in diagnostics:
            diagnostic_validator.validate(diagnostic)
        source_path = Path(str(document.get("source_path", "")))
        if not source_path.is_absolute():
            return None
        entry = _ValidatedArtifact(
            ir, tuple(json.loads(json.dumps(item)) for item in diagnostics), source_path
        )
        _remember_artifact(memo_key, entry)
        return entry.compiled()
    except (
        OSError,
        UnicodeError,
        json.JSONDecodeError,
        InvalidRattishIrError,
        ValidationError,
    ):
        return None


@dataclass(frozen=True, slots=True)
class _ValidatedArtifact:
    ir: ValidatedRattishIR
    diagnostics: tuple[dict[str, Any], ...]
    source_path: Path

    def compiled(self) -> CompiledArtifact:
        # Callers get their own copies, so nothing they do reaches the shared entry.
        return CompiledArtifact(
            copy_validated_ir(self.ir),
            tuple(json.loads(json.dumps(item)) for item in self.diagnostics),
            True,
            self.source_path,
        )


ValidatedArtifactKey = tuple[str, str, str, tuple[tuple[str, int, str], ...], tuple[Any, ...]]
_validated_artifacts: OrderedDict[ValidatedArtifactKey, _ValidatedArtifact] = OrderedDict()
_validated_artifacts_lock = threading.Lock()


@lru_cache(maxsize=8)
def _compiler_validation_fingerprint(compiler: RattishCompiler) -> str:
    """Fingerprint the IR schema and node contracts that load_ir checks against."""
    return json_fingerprint(
        {
            "ir_schema": json_fingerprint(compiler.ir_validator.schema),
            "node_contracts": [
                [contract.node_type, contract.version, contract.fingerprint]
                for contract in sorted(compiler.contracts, key=lambda item: item.node_type)
            ],
        }
    )


@lru_cache(maxsize=8)
def _diagnostic_schema_fingerprint(identity: AssetIdentity) -> str:
    return json_fingerprint(_diagnostic_validator(identity).schema)


def _validated_artifact_key(
    raw: bytes,
    cache_inputs: str,
    compiler: RattishCompiler,
    diagnostic_identity: AssetIdentity,
    provider_contracts: Mapping[str, ProviderContract],
    workflow_dependencies: Mapping[tuple[str, str], Mapping[str, Any]],
) -> ValidatedArtifactKey:
    return (
        hashlib.sha256(raw).hexdigest(),
        cache_inputs,
        _compiler_validation_fingerprint(compiler)
        + _diagnostic_schema_fingerprint(diagnostic_identity),
        tuple(
            sorted(
                (contract.provider_id, contract.version, contract.fingerprint)
                for contract in provider_contracts.values()
            )
        ),
        tuple(
            sorted(
                (
                    key,
                    str(value.get("interface_fingerprint")),
                    str(value.get("compilation_fingerprint")),
                )
                for key, value in workflow_dependencies.items()
            )
        ),
    )


def _remembered_artifact(key: ValidatedArtifactKey) -> _ValidatedArtifact | None:
    with _validated_artifacts_lock:
        entry = _validated_artifacts.get(key)
        if entry is not None:
            _validated_artifacts.move_to_end(key)
        return entry


def _remember_artifact(key: ValidatedArtifactKey, entry: _ValidatedArtifact) -> None:
    with _validated_artifacts_lock:
        _validated_artifacts[key] = entry
        _validated_artifacts.move_to_end(key)
        while len(_validated_artifacts) > VALIDATED_ARTIFACT_LIMIT:
            _validated_artifacts.popitem(last=False)


# The error class a source failed with and its diagnostics.
_RememberedFailure = tuple[type[RattishError], tuple[RattishDiagnostic, ...]]


class _RememberedFailures:
    """A bounded memo of the diagnostics Rattish source failed with, by its inputs.

    Only RattishError is kept: its diagnostics follow from the inputs in the key. Read
    failures and other errors are never kept, so the next listing tries again.
    """

    def __init__(self, limit: int) -> None:
        self._limit = limit
        self._entries: OrderedDict[Hashable, _RememberedFailure] = OrderedDict()
        self._lock = threading.Lock()

    def raise_if_remembered(self, key: Hashable) -> None:
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return
            self._entries.move_to_end(key)
        error_type, diagnostics = entry
        # A fresh error each time, with its own copies of the diagnostics.
        raise error_type(copy.deepcopy(diagnostics))

    def remember(self, key: Hashable, error: RattishError) -> None:
        if type(error) not in (RattishCompileError, RattishParseError):
            return
        with self._lock:
            self._entries[key] = (type(error), copy.deepcopy(error.diagnostics))
            self._entries.move_to_end(key)
            while len(self._entries) > self._limit:
                self._entries.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


_compile_failures = _RememberedFailures(REMEMBERED_FAILURE_LIMIT)
_parse_failures = _RememberedFailures(REMEMBERED_FAILURE_LIMIT)


def _write_json_atomic(path: Path, document: dict[str, Any]) -> None:
    try:
        replace_file(path, canonical_json_bytes(document) + b"\n")
    except OSError as exc:
        raise RattishArtifactError(f"Could not publish internal Rattish artifact: {exc}") from exc


def _validation_workflow_id(source_path: Path) -> str:
    candidate = (
        source_path.parent.name if source_path.name == "workflow.rattish" else source_path.stem
    )
    normalized = re.sub(r"[^a-z0-9]+", "-", candidate.lower()).strip("-")
    if not normalized:
        return "workflow"
    if not normalized[0].isalpha():
        return f"workflow-{normalized}"
    return normalized


def _registered_source(
    source_path: Path,
    data_dir: Path,
    *,
    registry: RegistrySnapshot | None = None,
) -> RegisteredWorkflow | None:
    """The registration whose entrypoint is source_path, which is already resolved."""
    from gofer.rattish.workspaces import RegistrySnapshot

    if registry is None:
        registry = RegistrySnapshot.read(data_dir)
    return registry.by_entrypoint.get(source_path)


def _workflow_compile_error(
    code: str,
    message: str,
    file: str,
    span: SourceSpan,
    details: dict[str, Any],
) -> RattishCompileError:
    return RattishCompileError(
        [
            RattishDiagnostic(
                code=code,
                severity="error",
                phase="semantic",
                message=message,
                file=file,
                span=span,
                details=details,
            )
        ]
    )
