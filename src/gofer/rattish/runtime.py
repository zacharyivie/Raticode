"""Validated Rattish IR loading and contract-neutral node dispatch."""

from __future__ import annotations

import csv
import functools
import hashlib
import io
import json
import math
import os
import re
import shutil
import sqlite3
import stat
import sys
import threading
import uuid
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Iterable, Iterator, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, NamedTuple, cast

import anyio
from jsonschema import Draft202012Validator  # type: ignore[import-untyped]
from jsonschema.exceptions import ValidationError  # type: ignore[import-untyped]
from referencing import Registry
from referencing.exceptions import Unresolvable

from gofer.classifiers.jev import JevClient, JevError, JevQuestion
from gofer.core.agent import Agent, AgentConfig, AgentResult
from gofer.core.approvals import (
    APPROVAL_GATE_STOPPED_REASON,
    ApprovalRequest,
    ApprovalStore,
    MultiChannelNotificationAdapter,
    Notification,
    NotificationAdapter,
    wait_for_decision,
)
from gofer.core.command_slots import slice_environment
from gofer.core.http import (
    RETRY_AFTER_MAX_SECONDS,
    RETRY_AFTER_STATUSES,
    HttpClient,
    HttpRequest,
    HttpResponse,
    UrllibHttpClient,
    append_query_params,
    response_header_fields,
    retry_after_seconds,
)
from gofer.core.http_retry import HttpRetryPolicy
from gofer.core.json_types import NUMBER_TYPES, json_equal, json_type
from gofer.core.llm_prompts import common_llm_task_prompt
from gofer.core.network_policy import NetworkPolicyViolation, validate_http_request_url
from gofer.core.provider_profiles import (
    ProfileSubscription,
    ResolvedProviderSettings,
    resolve_provider_settings,
    validate_provider_settings,
)
from gofer.core.resources import DEFAULT_RESOURCE_LIMITS, read_bytes_limited, read_text_limited
from gofer.core.structured_output import (
    StructuredOutputError,
    parse_and_validate_output,
    structured_output_instruction,
)
from gofer.core.usage_context import active_usage_observer
from gofer.rattish import agent_sandbox, approved_files, shells
from gofer.rattish.binding_misses import BindingSourceMissingError, describe_miss
from gofer.rattish.contracts import canonical_json_bytes, contract_fingerprint, json_fingerprint
from gofer.rattish.ir_validation import (
    InvalidRattishIrError as InvalidRattishIrError,
)
from gofer.rattish.ir_validation import (
    ValidatedRattishIR,
    validate_ir_invariants,
    validate_ir_versions,
)
from gofer.rattish.project_paths import path_kind, project_path
from gofer.rattish.prompt_templates import render_prompt_template, render_template_value
from gofer.rattish.provider_contracts import ProviderContract
from gofer.rattish.provider_fallback import availability_reason
from gofer.rattish.provider_runtime import (
    default_provider_subscriptions,
    runtime_subscription_id,
)
from gofer.rattish.result_cache import (
    CACHEABLE_NODE_TYPES,
    CachedResult,
    ResultCache,
    cache_duration_seconds,
    cache_key,
    current_run_paths,
    is_cacheable_workflow_id,
)
from gofer.rattish.run_values import _schema_is_password, password_input_names
from gofer.rattish.storage import migrate_legacy_directory, workflow_owned_directory
from gofer.subscriptions.base import Subscription
from gofer.utils.atomic_output import atomic_binary_output, mkdir_without_links, open_binary_input
from gofer.utils.logging import get_logger
from gofer.utils.open_target import checked_open_target
from gofer.utils.paths import get_data_dir
from gofer.utils.process import CapturedOutput, run_command_capture
from gofer.utils.redaction import redact_value, sensitive_forms

log = get_logger(__name__)
# The data folder whose saved workflow secrets secret["NAME"] reads; None means the default.
_SECRET_DATA_DIR: ContextVar[Path | None] = ContextVar("rattish_secret_data_dir", default=None)


class UnsupportedRattishRuntimeError(RuntimeError):
    """Raised when no runtime handler implements a compiled handler ID."""


class InvalidRattishWorkflowInputError(ValueError):
    """Raised when supplied workflow inputs do not satisfy the compiled interface."""


class PredicateTypeMismatchError(Exception):
    """A route condition's operator can't use the JSON types its values have at run time.

    It names the operator and both JSON types, never the values, which may be private.
    """

    def __init__(self, operator: str, left_type: str, right_type: str) -> None:
        self.operator = operator
        self.left_type = left_type
        self.right_type = right_type
        left, right = _with_article(left_type), _with_article(right_type)
        if operator == "contains":
            message = f"contains can't look for {right} in {left}."
        elif operator == "matches":
            message = f"matches needs two strings, but got {left} and {right}."
        else:
            message = f"{operator} needs two numbers or two strings, but got {left} and {right}."
        super().__init__(message)

    def details(self) -> dict[str, str]:
        return {
            "operator": self.operator,
            "left_type": self.left_type,
            "right_type": self.right_type,
        }


class BindingExpressionTypeError(Exception):
    """A `with` condition (name: a > b) met values whose JSON types its operator can't use."""

    def __init__(self, binding: str, mismatch: PredicateTypeMismatchError) -> None:
        self.binding = binding
        self.mismatch = mismatch
        super().__init__(f"The condition in binding {binding!r} failed: {mismatch}")


def _with_article(json_type_name: str) -> str:
    return f"{'an' if json_type_name[:1] in 'aeiou' else 'a'} {json_type_name}"


_ORDERINGS: dict[str, Callable[[Any, Any], Any]] = {
    "<": lambda left, right: left < right,
    "<=": lambda left, right: left <= right,
    ">": lambda left, right: left > right,
    ">=": lambda left, right: left >= right,
}


@dataclass(frozen=True, slots=True)
class RuntimeErrorInfo:
    kind: str
    code: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class NodeExecutionResult:
    node_id: str
    outcome: Literal["success", "allowed_failure", "failure"]
    output: Any
    error: RuntimeErrorInfo | None = None
    # The provider, profile, model and effort of the last attempt, for provider-backed nodes.
    provider: Mapping[str, Any] | None = None
    # Each switch to a fallback provider: from, to, reason and the error that caused it.
    fallbacks: tuple[Mapping[str, Any], ...] = ()
    # When the output came from the result cache: when that answer was first made.
    cached_at: str | None = None
    # Run events the handler asks for, each with a ``type`` and its details.
    notices: tuple[Mapping[str, Any], ...] = ()


@dataclass(frozen=True, slots=True)
class ResolvedBindings:
    local: dict[str, Any]
    environment: dict[str, str]
    stdin: bytes | None
    workflow_inputs: dict[str, Any] = field(default_factory=dict)
    # Text from the secrets and password inputs the step's bindings read.
    sensitive_values: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RuntimeContext:
    project_root: Path
    workflow_id: str
    run_id: str
    workflow_inputs: Mapping[str, Any]
    trigger_events: tuple[Mapping[str, Any], ...]
    node_outputs: Mapping[str, Any]
    node_statuses: Mapping[str, str] = field(default_factory=dict)
    node_errors: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    subscriptions: Mapping[str, Subscription] = field(default_factory=dict)
    data_dir: Path = field(default_factory=get_data_dir)
    agent_run_memory: dict[str, list[dict[str, str]]] = field(default_factory=dict)
    max_file_read_bytes: int = DEFAULT_RESOURCE_LIMITS.max_file_read_bytes
    max_subprocess_output_bytes: int = DEFAULT_RESOURCE_LIMITS.max_subprocess_output_bytes
    trash_root: Path = field(default_factory=lambda: get_data_dir() / "trash")
    http_client: HttpClient = field(default_factory=UrllibHttpClient)
    notification_adapter: NotificationAdapter = field(
        default_factory=MultiChannelNotificationAdapter
    )
    approval_store: ApprovalStore | None = None
    handlers: NodeHandlerRegistry | None = None
    workflow_name: str = ""
    # None uses the keychain-backed client with the process-wide Jev call limits.
    jev_client: JevClient | None = None
    # Saved answers for nodes with cache: DURATION. None (as in test sets) never caches.
    result_cache: ResultCache | None = None
    # Workflow inputs whose schema marks them, or a part of them, as a password.
    password_inputs: frozenset[str] = frozenset()
    # Secret and password text a parent workflow passed into this child workflow.
    # A step that reads text containing one treats it as a secret too.
    inherited_sensitive_values: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class HandlerResult:
    success: bool
    output: Any
    error: RuntimeErrorInfo | None = None
    # Run events for the step, such as ``node_output_truncated``.
    notices: tuple[Mapping[str, Any], ...] = ()


RuntimeHandler = Callable[
    [Mapping[str, Any], RuntimeContext, ResolvedBindings], Awaitable[HandlerResult]
]


class NodeHandlerRegistry:
    """Runtime handlers keyed by the immutable handler ID stored in IR."""

    def __init__(self, handlers: Mapping[str, RuntimeHandler] | None = None) -> None:
        self._handlers = dict(handlers or {})

    def register(self, handler_id: str, handler: RuntimeHandler) -> None:
        if handler_id in self._handlers:
            raise ValueError(f"Runtime handler {handler_id!r} is already registered.")
        self._handlers[handler_id] = handler

    def require(self, handler_id: str) -> RuntimeHandler:
        try:
            return self._handlers[handler_id]
        except KeyError as exc:
            raise UnsupportedRattishRuntimeError(
                f"Runtime handler {handler_id!r} is not installed."
            ) from exc

    def supports(self, handler_id: str) -> bool:
        return handler_id in self._handlers


# Installed IR and node configuration schemas are long-lived objects, so load_ir
# reuses one validator per schema object. Each entry keeps its schema alive, which
# stops id() reuse from matching a different schema.
_SCHEMA_VALIDATOR_LIMIT = 128
_schema_validators: OrderedDict[int, tuple[Mapping[str, Any], Draft202012Validator]] = OrderedDict()
_schema_validators_lock = threading.Lock()


def _schema_validator(schema: Mapping[str, Any]) -> Draft202012Validator:
    key = id(schema)
    with _schema_validators_lock:
        entry = _schema_validators.get(key)
        if entry is not None and entry[0] is schema:
            _schema_validators.move_to_end(key)
            return entry[1]
    validator = Draft202012Validator(schema)
    with _schema_validators_lock:
        _schema_validators[key] = (schema, validator)
        _schema_validators.move_to_end(key)
        while len(_schema_validators) > _SCHEMA_VALIDATOR_LIMIT:
            _schema_validators.popitem(last=False)
    return validator


def load_ir(
    document: Mapping[str, Any],
    schema: Mapping[str, Any],
    contracts: Mapping[str, Mapping[str, Any]] | None = None,
    provider_contracts: Mapping[str, ProviderContract] | None = None,
    workflow_dependencies: Mapping[tuple[str, str], Mapping[str, Any]] | None = None,
) -> ValidatedRattishIR:
    """Validate an untrusted IR document before returning an owned copy."""
    owned = json.loads(json.dumps(document))
    validate_ir_versions(owned)
    try:
        _schema_validator(schema).validate(owned)
    except ValidationError as exc:
        location = ".".join(str(part) for part in exc.absolute_path) or "$"
        raise InvalidRattishIrError(f"Invalid Rattish IR at {location}: {exc.message}") from exc
    validate_ir_invariants(owned)
    if contracts is None:
        raise InvalidRattishIrError("Loading Rattish IR requires the installed node contracts.")
    for node in owned["nodes"]:
        contract = contracts.get(node["type"])
        if contract is None:
            raise InvalidRattishIrError(f"Node contract {node['type']!r} is not installed.")
        if contract["runtime_handler"] != node["runtime_handler"]:
            raise InvalidRattishIrError(
                f"Node {node['id']!r} runtime handler does not match its contract."
            )
        if (
            contract["contract_version"] != node["contract"]["version"]
            or contract_fingerprint(contract) != node["contract"]["fingerprint"]
        ):
            raise InvalidRattishIrError(
                f"Node {node['id']!r} contract identity is stale or invalid."
            )
        configuration_schema = contract["configuration_schema"]
        for error in _schema_validator(configuration_schema).iter_errors(node["configuration"]):
            # The compiler allows a required field such as url to come from "with".
            # Only a declared local input can supply it, and only at the top level.
            if (
                error.validator == "required"
                and error.schema is configuration_schema
                and not error.absolute_path
                and _required_fields_bound(node, contract)
            ):
                continue
            location = ".".join(str(part) for part in error.absolute_path) or "$"
            raise InvalidRattishIrError(
                f"Node {node['id']!r} configuration is invalid at {location}: {error.message}"
            ) from error
        _validate_materialized_configuration(node, contract)

    for node in owned["nodes"]:
        provider = node["resolutions"]["provider"]
        if provider is not None:
            if provider_contracts is None:
                raise InvalidRattishIrError(
                    "Loading provider-backed IR requires the installed provider contracts."
                )
            for choice in (provider, *provider.get("fallback", ())):
                installed = provider_contracts.get(choice["provider_id"])
                if installed is None or (
                    installed.version != choice["contract_version"]
                    or installed.fingerprint != choice["contract_fingerprint"]
                ):
                    raise InvalidRattishIrError(
                        f"Node {node['id']!r} provider contract is unavailable or stale."
                    )

        workflow = node["resolutions"]["workflow"]
        if workflow is not None:
            if workflow_dependencies is None:
                raise InvalidRattishIrError(
                    "Loading workflow-backed IR requires the resolved child dependencies."
                )
            installed_workflow = workflow_dependencies.get(
                (workflow["source_kind"], workflow["source"])
            )
            if installed_workflow is None or (
                installed_workflow.get("interface_fingerprint") != workflow["interface_fingerprint"]
                or installed_workflow.get("compilation_fingerprint")
                != workflow["compilation_fingerprint"]
            ):
                raise InvalidRattishIrError(
                    f"Node {node['id']!r} child workflow dependency is unavailable or stale."
                )
    return ValidatedRattishIR._from_validated(cast(dict[str, Any], owned))


def _required_fields_bound(node: Mapping[str, Any], contract: Mapping[str, Any]) -> bool:
    """Check the binding against the installed port, not just the name in the IR."""
    ports = contract["input_ports"]["ports"]
    bound = set()
    for binding in node["bindings"]:
        name = binding["name"]
        port = ports.get(name)
        if (
            port is not None
            and port["delivery"] == "local_binding"
            and binding["destination_schema"] == port["schema"]
            and binding["delivery"]
            == {"kind": "local_binding", "name": name, "encoding": port["encoding"]}
        ):
            bound.add(name.replace("-", "_"))
    missing = set(contract["configuration_schema"]["required"]).difference(node["configuration"])
    return bool(missing) and missing <= bound


def _validate_materialized_configuration(
    node: Mapping[str, Any], contract: Mapping[str, Any]
) -> None:
    configuration = node["configuration"]
    for collection_name in ("defaults", "computed_defaults"):
        for field_name in contract.get(collection_name, {}):
            if field_name not in configuration:
                raise InvalidRattishIrError(
                    f"Node {node['id']!r} omits materialized configuration field {field_name!r}."
                )

    def visit(value: Mapping[str, Any], schema: Mapping[str, Any]) -> None:
        properties = schema.get("properties", {})
        if schema.get("x-rattish-apply-property-defaults") is True:
            for name, child_schema in properties.items():
                if (
                    isinstance(child_schema, Mapping)
                    and child_schema.get("x-rattish-allow-absence") is not True
                    and name not in value
                ):
                    raise InvalidRattishIrError(
                        f"Node {node['id']!r} omits nested materialized field {name!r}."
                    )
        variants = schema.get("x-rattish-variant-defaults")
        discriminator = schema.get("x-rattish-variant-discriminator")
        if isinstance(variants, Mapping) and isinstance(discriminator, str):
            selected_defaults = variants.get(value.get(discriminator), {})
            if isinstance(selected_defaults, Mapping):
                for name in selected_defaults:
                    if name not in value:
                        raise InvalidRattishIrError(
                            f"Node {node['id']!r} omits variant field {name!r}."
                        )
        if not isinstance(properties, Mapping):
            return
        for name, child_schema in properties.items():
            child_value = value.get(name)
            if isinstance(child_value, Mapping) and isinstance(child_schema, Mapping):
                visit(child_value, child_schema)

    schema = contract.get("configuration_schema")
    if isinstance(configuration, Mapping) and isinstance(schema, Mapping):
        visit(configuration, schema)


def _require_validated_ir(ir: Mapping[str, Any]) -> None:
    if not isinstance(ir, ValidatedRattishIR):
        raise InvalidRattishIrError(
            "Runtime entry points require IR returned by the compiler or load_ir()."
        )


async def execute_node(
    ir: Mapping[str, Any],
    node_id: str,
    *,
    workflow_inputs: Mapping[str, Any] | None = None,
    trigger_events: list[Mapping[str, Any]] | tuple[Mapping[str, Any], ...] | None = None,
    node_outputs: Mapping[str, Any] | None = None,
    node_statuses: Mapping[str, str] | None = None,
    node_errors: Mapping[str, Mapping[str, Any]] | None = None,
    handlers: NodeHandlerRegistry | None = None,
    trash_root: Path | None = None,
    subscriptions: Mapping[str, Subscription] | None = None,
    data_dir: Path | None = None,
    agent_run_memory: dict[str, list[dict[str, str]]] | None = None,
    http_client: HttpClient | None = None,
    notification_adapter: NotificationAdapter | None = None,
    run_id: str | None = None,
    approval_store: ApprovalStore | None = None,
    jev_client: JevClient | None = None,
    provider_choice: Mapping[str, Any] | None = None,
    result_cache: ResultCache | None = None,
    inherited_sensitive_values: tuple[str, ...] = (),
) -> NodeExecutionResult:
    """Resolve inputs, dispatch one IR node, and validate successful output.

    ``provider_choice`` runs a provider-backed node with one entry of its compiled
    fallback chain (see ``provider_fallback.provider_choices``) instead of its primary
    provider. ``result_cache`` lets a node with ``cache: DURATION`` reuse a saved answer
    (see ``result_cache``); without one, nothing is read from or saved to the cache.
    ``inherited_sensitive_values`` holds the secret and password text a parent workflow
    passed into this one; the node redacts and never caches any of it that it reads.
    """
    _require_validated_ir(ir)
    node = _find_node(ir, node_id)
    if provider_choice is not None:
        node = _with_provider_choice(node, provider_choice)
    resolved_data_dir = data_dir or get_data_dir()
    registry = handlers or DEFAULT_NODE_HANDLERS
    context = RuntimeContext(
        project_root=Path(ir["source"]["project_root"]),
        workflow_id=ir["workflow"]["id"],
        run_id=run_id or uuid.uuid4().hex,
        workflow_inputs=workflow_inputs or {},
        trigger_events=tuple(trigger_events or ()),
        node_outputs=node_outputs or {},
        node_statuses=node_statuses or {},
        node_errors=node_errors or {},
        subscriptions=(
            subscriptions if subscriptions is not None else default_provider_subscriptions()
        ),
        data_dir=resolved_data_dir,
        agent_run_memory=agent_run_memory if agent_run_memory is not None else {},
        trash_root=trash_root or resolved_data_dir / "trash",
        http_client=http_client or UrllibHttpClient(),
        notification_adapter=notification_adapter or MultiChannelNotificationAdapter(),
        approval_store=approval_store,
        handlers=registry,
        workflow_name=str(ir["workflow"].get("name") or ""),
        jev_client=jev_client,
        result_cache=result_cache,
        password_inputs=frozenset(password_input_names(ir)),
        inherited_sensitive_values=inherited_sensitive_values,
    )
    bindings = ResolvedBindings(local={}, environment={}, stdin=None)
    cache_entry: tuple[str, int] | None = None
    cached: CachedResult | None = None
    try:
        bindings = _resolve_bindings(node, context)
        effective_node = dict(node)
        effective_node["configuration"] = _render_configuration(
            node["configuration"],
            bindings.local,
            skip={
                "prompt" if node["type"] == "agent" else "",
                "template" if node["type"] == "prompt-file" else "",
            },
        )
        if declared := _declared_secret_values(effective_node, bindings):
            # Redacted from the output and errors, and never cached, like a secret.
            bindings = replace(
                bindings,
                sensitive_values=tuple(dict.fromkeys((*bindings.sensitive_values, *declared))),
            )
        cache_entry = _result_cache_entry(effective_node, context, bindings, result_cache)
        if cache_entry is not None and result_cache is not None:
            cached = result_cache.lookup(context.workflow_id, *cache_entry)
        if cached is not None:
            handled = HandlerResult(True, cached.output)
        else:
            handler = registry.require(node["runtime_handler"])
            timeout_ms = node["execution"]["timeout_ms"]
            if timeout_ms is None:
                handled = await handler(effective_node, context, bindings)
            else:
                with anyio.fail_after(timeout_ms / 1000):
                    handled = await handler(effective_node, context, bindings)
    except Exception as exc:
        handled = HandlerResult(False, {}, _node_error(exc, node))

    if bindings.sensitive_values:
        handled = HandlerResult(
            handled.success,
            _redact_sensitive(handled.output, bindings.sensitive_values),
            _redact_runtime_error(handled.error, bindings.sensitive_values),
        )

    if handled.success and (output_error := _output_error(node, handled.output)) is not None:
        handled = HandlerResult(False, {}, output_error)

    if handled.success and cached is None and cache_entry is not None and result_cache is not None:
        try:
            result_cache.store(
                context.workflow_id, cache_entry[0], node_id, handled.output, cache_entry[1]
            )
        except (OSError, ValueError, TypeError) as exc:
            # The answer is still good; only the next run's reuse is lost.
            log.warning("Could not save node %r to the result cache: %s", node_id, exc)

    if handled.success:
        outcome: Literal["success", "allowed_failure", "failure"] = "success"
    elif node["execution"]["allow_fail"]:
        outcome = "allowed_failure"
    else:
        outcome = "failure"
    return NodeExecutionResult(
        node_id,
        outcome,
        handled.output,
        handled.error,
        cached_at=cached.created_at if cached is not None and handled.success else None,
        notices=handled.notices if cached is None else (),
    )


def _output_error(node: Mapping[str, Any], output: Any) -> RuntimeErrorInfo | None:
    """The error for a successful step's output that its contract's schema rejects."""
    try:
        validation_error = next(
            Draft202012Validator(node["output"]["schema"], registry=Registry()).iter_errors(output),
            None,
        )
    except (Unresolvable, RecursionError):
        validation_error = ValidationError(
            "Output schema cannot be resolved locally or is recursive"
        )
    if validation_error is None:
        return None
    return RuntimeErrorInfo(
        "output_validation",
        "RATTISH_RUNTIME_OUTPUT_INVALID",
        validation_error.message,
        {"path": list(validation_error.absolute_path)},
    )


def _node_error(exc: Exception, node: Mapping[str, Any]) -> RuntimeErrorInfo:
    """The node error for an exception its step raised.

    The checks run in order: a TimeoutError is an OSError, and a UnicodeError and a
    BindingSourceMissingError are ValueErrors, so each is matched before the broader kind.
    """
    if isinstance(exc, approved_files.ApprovedFileChanged):
        return RuntimeErrorInfo(
            "configuration", approved_files.CHANGED_CODE, str(exc), exc.details()
        )
    if isinstance(exc, shells.ShellUnavailableError):
        return RuntimeErrorInfo(
            "configuration", "RATTISH_RUNTIME_SHELL_UNAVAILABLE", str(exc), exc.details
        )
    if isinstance(exc, TimeoutError):
        return RuntimeErrorInfo(
            "timeout",
            "RATTISH_TIMEOUT",
            str(exc) or "Node timed out.",
            {"scope": "node", "timeout_ms": node["execution"]["timeout_ms"]},
        )
    if isinstance(exc, (OSError, UnicodeError)):
        return RuntimeErrorInfo(
            "filesystem",
            "RATTISH_RUNTIME_FILESYSTEM_ERROR",
            str(exc),
            {"exception": type(exc).__name__},
        )
    if isinstance(exc, BindingExpressionTypeError):
        return RuntimeErrorInfo(
            "configuration",
            "RATTISH_RUNTIME_PREDICATE_TYPE_MISMATCH",
            str(exc),
            {"node_id": node["id"], "binding": exc.binding, **exc.mismatch.details()},
        )
    if isinstance(exc, BindingSourceMissingError):
        return RuntimeErrorInfo(
            "configuration",
            "RATTISH_RUNTIME_CONFIGURATION_ERROR",
            str(exc),
            {"exception": "ValueError", **exc.details},
        )
    if isinstance(exc, (LookupError, ValueError)):
        return RuntimeErrorInfo(
            "configuration",
            "RATTISH_RUNTIME_CONFIGURATION_ERROR",
            str(exc),
            {"exception": type(exc).__name__},
        )
    return RuntimeErrorInfo(
        "internal",
        "RATTISH_RUNTIME_INTERNAL_ERROR",
        str(exc) or f"{type(exc).__name__} raised without a message.",
        {"exception": type(exc).__name__},
    )


def _result_cache_entry(
    node: Mapping[str, Any],
    context: RuntimeContext,
    bindings: ResolvedBindings,
    result_cache: ResultCache | None,
) -> tuple[str, int] | None:
    """The cache key and duration for this activation, or None when it doesn't cache.

    A node that read a secret never caches, so neither the secret nor an answer made
    from it is written to the cache.
    """
    if result_cache is None or node["type"] not in CACHEABLE_NODE_TYPES:
        return None
    if not is_cacheable_workflow_id(context.workflow_id):
        return None
    duration = cache_duration_seconds(node["configuration"].get("cache"))
    if duration is None or bindings.sensitive_values:
        return None
    configuration = node["configuration"]
    if node["type"] == "common-llm-task":
        if configuration.get("memory", "none") != "none":
            return None
        prompt: Any = common_llm_task_prompt(
            configuration["task"],
            str(_binding_or_configuration(bindings, configuration, "target")),
            str(_binding_or_configuration(bindings, configuration, "instructions")),
        )
    else:
        prompt = {
            "question": str(_binding_or_configuration(bindings, configuration, "question")),
            "state": _binding_or_configuration(bindings, configuration, "state"),
        }
    key = cache_key(
        node,
        project_root=str(context.project_root),
        prompt=prompt,
        inputs=bindings.local,
        paths=current_run_paths(),
    )
    return key, duration


def _with_provider_choice(node: Mapping[str, Any], choice: Mapping[str, Any]) -> Mapping[str, Any]:
    resolution = node["resolutions"].get("provider")
    if resolution is None:
        raise ValueError(f"Node {node['id']!r} has no provider to replace.")
    allowed = [
        {key: value for key, value in resolution.items() if key != "fallback"},
        *resolution.get("fallback", ()),
    ]
    selected = {key: value for key, value in choice.items() if key != "fallback"}
    if selected not in allowed:
        raise ValueError(f"Node {node['id']!r} has no compiled provider choice like that.")
    configuration = dict(node["configuration"])
    configuration.update(
        provider=selected["provider_id"],
        profile=selected["profile"],
        model=selected["model"],
        effort=selected["effort"],
    )
    return {
        **node,
        "configuration": configuration,
        "resolutions": {**node["resolutions"], "provider": selected},
    }


class _ProviderStep(NamedTuple):
    """A provider-backed step's provider, found installed, with its checked settings."""

    resolution: Mapping[str, Any]
    subscription_id: ProfileSubscription
    subscription: Subscription
    settings: ResolvedProviderSettings


def _provider_step(
    node: Mapping[str, Any], context: RuntimeContext, no_resolution_message: str
) -> _ProviderStep | HandlerResult:
    """The step's provider and settings, or the failed result when it isn't installed.

    Settings that can't be resolved or fail validation raise, as before.
    """
    resolution = node["resolutions"]["provider"]
    if resolution is None:
        raise ValueError(no_resolution_message)
    subscription_id = runtime_subscription_id(resolution["provider_id"])
    subscription = context.subscriptions.get(subscription_id)
    if subscription is None or not subscription.is_available():
        return HandlerResult(False, "", _provider_not_installed(resolution))
    settings = resolve_provider_settings(
        agent_subscription=subscription_id,
        profile_name=node["configuration"]["profile"],
        operation_model=resolution["model"],
        operation_effort=resolution["effort"],
        data_dir=context.data_dir,
    )
    validate_provider_settings(settings)
    return _ProviderStep(resolution, subscription_id, subscription, settings)


async def _agent_handler(
    node: Mapping[str, Any], context: RuntimeContext, bindings: ResolvedBindings
) -> HandlerResult:
    configuration = node["configuration"]
    provider = _provider_step(node, context, "Agent IR has no provider resolution.")
    if isinstance(provider, HandlerResult):
        return provider
    resolution, subscription_id, subscription, settings = provider

    working_dir = project_path(context.project_root, configuration["working_dir"])
    prompt_path = (
        project_path(context.project_root, configuration["prompt_path"])
        if configuration["prompt_path"] is not None
        else None
    )
    extra_paths = [
        project_path(context.project_root, path) for path in configuration["extra_paths"]
    ]
    if refused := agent_sandbox.credential_extra_paths(extra_paths, context.data_dir):
        # Never handed to any provider, sandboxed or not.
        return HandlerResult(
            False,
            "",
            _sandbox_error(
                resolution,
                agent_sandbox.SandboxError(
                    "RATTISH_SANDBOX_CREDENTIAL_PATH",
                    "A step can't be given a credential folder: " + "; ".join(refused) + ".",
                    "Remove it from the step's extra-paths.",
                ),
            ),
        )
    sandbox = agent_sandbox.PreparedStep(settings)
    if agent_sandbox.builtin_adapter(subscription, subscription_id):
        try:
            sandbox = agent_sandbox.prepare_step(
                subscription_id,
                configuration,
                settings,
                working_dir=working_dir,
                extra_paths=extra_paths,
                data_dir=context.data_dir,
                run_id=context.run_id,
            )
        except agent_sandbox.SandboxError as exc:
            return HandlerResult(False, "", _sandbox_error(resolution, exc))
    agent_config = AgentConfig(
        agent_id=node["id"],
        subscription=subscription_id,
        working_dir=working_dir,
        profile=configuration["profile"],
        model=resolution["model"],
        effort=resolution["effort"],
        prompt_path=None,
        tools=list(configuration["tools"]),
        mcp_servers=list(configuration["mcp_servers"]),
        env={**configuration["env"], **sandbox.env},
        extra_paths=extra_paths,
    )
    if configuration["skill"]:
        prompt_override = f"/{configuration['skill'].strip().lstrip('/')}"
    else:
        prompt_template = (
            configuration["prompt"]
            if prompt_path is None
            else approved_files.read_text(
                prompt_path,
                role="prompt",
                encoding="utf-8",
                errors="strict",
                max_bytes=context.max_file_read_bytes,
            )
        )
        prompt_override = render_prompt_template(prompt_template, bindings.local)
    return await _run_provider_step(
        node,
        context,
        bindings,
        resolution,
        subscription,
        agent_config,
        sandbox,
        inputs={},
        prompt=prompt_override,
    )


async def _run_provider_step(
    node: Mapping[str, Any],
    context: RuntimeContext,
    bindings: ResolvedBindings,
    resolution: Mapping[str, Any],
    subscription: Subscription,
    agent_config: AgentConfig,
    sandbox: agent_sandbox.PreparedStep,
    *,
    inputs: dict[str, Any],
    prompt: str,
) -> HandlerResult:
    """One provider call for an agent or common LLM task step, with its repairs and memory.

    The step's memory isn't saved when it read a secret or password input, so neither
    the value nor an answer made from it is written to the memory file.
    """
    configuration = node["configuration"]
    settings = sandbox.settings
    output_schema = node["output"]["schema"]
    structured = (
        configuration["output_schema"] is not None
        or configuration["output_schema_path"] is not None
    )
    memory = _load_agent_memory(node["id"], configuration["memory"], context)
    # The sandbox may leave empty mount points in the folder Claude Code starts in.
    async with agent_sandbox.mount_stub_cleanup(sandbox):
        result = await Agent(agent_config, subscription).run(
            inputs,
            prompt_override=prompt,
            prompt_suffix=structured_output_instruction(output_schema) if structured else None,
            memory=memory,
            max_output_bytes=context.max_subprocess_output_bytes,
            timeout=settings.timeout,
            provider_settings=settings,
        )
        if not result.success:
            reached = _usage_limit_error()
            if reached is not None:
                # The run's usage limit stopped this call (or Claude Code's spending cap, set
                # from the run's remaining budget, did), so the limit is why the node failed.
                return HandlerResult(False, result.output, reached)
            return HandlerResult(False, result.output, _provider_call_error(resolution, result))

        final_result = result
        output: Any = result.output
        if structured:
            output, final_result, error = await _structured_agent_output(
                result,
                output_schema,
                configuration["repair_attempts"],
                agent_config,
                subscription,
                settings,
                context,
            )
            if error is not None:
                return HandlerResult(False, result.output, error)
        if not bindings.sensitive_values:
            _remember_agent_result(node["id"], configuration["memory"], final_result, context)
        return HandlerResult(True, output)


def _sandbox_error(
    resolution: Mapping[str, Any], error: agent_sandbox.SandboxError
) -> RuntimeErrorInfo:
    """The error for a step whose sandbox can't start. Preflight normally finds it first."""
    return RuntimeErrorInfo(
        "configuration",
        error.code,
        error.message + (f" {error.suggestion}" if error.suggestion else ""),
        {"provider": resolution["provider_id"], "retryable": False},
    )


def _provider_not_installed(resolution: Mapping[str, Any]) -> RuntimeErrorInfo:
    """The error for a provider whose runtime or CLI is missing on this computer.

    Another attempt can't install it, so retry-count is skipped and a fallback entry,
    when the step has one, is tried next.
    """
    return RuntimeErrorInfo(
        "provider",
        "RATTISH_PREFLIGHT_PROVIDER_UNAVAILABLE",
        f"Provider runtime {resolution['provider_id']!r} is not installed or available.",
        {
            "provider": resolution["provider_id"],
            "availability": "not_installed",
            "retryable": False,
        },
    )


def _provider_call_error(resolution: Mapping[str, Any], result: AgentResult) -> RuntimeErrorInfo:
    """A failed provider call as a node error, naming an availability problem when it is one."""
    message = result.message or result.output or f"Provider exited with {result.exit_code}."
    details: dict[str, Any] = {
        "provider": resolution["provider_id"],
        "exit_code": result.exit_code,
    }
    reason = availability_reason(
        "\n".join(part for part in (result.message, result.output) if part), result.exit_code
    )
    if reason is not None:
        details["availability"] = reason
        if reason == "not_installed":
            details["retryable"] = False
    return RuntimeErrorInfo("provider", "RATTISH_RUNTIME_PROVIDER_ERROR", message, details)


def _usage_limit_error() -> RuntimeErrorInfo | None:
    """The run's budget error when a usage limit has ended it, for the node it stopped."""
    observer = active_usage_observer()
    reached = observer.limit_reached() if observer is not None else None
    if reached is None:
        return None
    return RuntimeErrorInfo("budget", reached["code"], reached["message"], reached["details"])


async def _workflow_handler(
    node: Mapping[str, Any], context: RuntimeContext, bindings: ResolvedBindings
) -> HandlerResult:
    from gofer.rattish.artifacts import RattishArtifactError, compile_rattish_file
    from gofer.rattish.diagnostics import RattishError
    from gofer.rattish.workflow_runtime import execute_workflow

    resolution = node["resolutions"]["workflow"]
    if resolution is None:
        raise ValueError("Workflow IR has no referenced workflow resolution.")
    child_path: Path | None = None
    try:
        if resolution["source_kind"] == "registry":
            from gofer.rattish.workspaces import find_registered_workflow

            registered = find_registered_workflow(
                resolution["source"], registry_dir=context.data_dir
            )
            child_path = registered.entrypoint
            child_project_root = registered.project_root
            child_id = registered.workflow_id
        else:
            child_path = project_path(context.project_root, resolution["source"])
            child_project_root = context.project_root
            child_id = resolution["workflow_id"]
        child = compile_rattish_file(
            child_path,
            data_dir=context.data_dir,
            workflow_id=child_id,
            project_root=child_project_root,
        )
    except (OSError, ValueError, RattishArtifactError, RattishError) as exc:
        if child_path is not None:
            # A child that no longer compiles may be one that changed during the run.
            approved_files.check_file(child_path, "child_workflow")
        diagnostics = (
            [item.to_json() for item in exc.diagnostics] if isinstance(exc, RattishError) else []
        )
        return HandlerResult(
            False,
            {},
            RuntimeErrorInfo(
                "child_workflow",
                "RATTISH_CHILD_WORKFLOW_COMPILE_FAILED",
                f"Referenced workflow {resolution['workflow_id']!r} no longer compiles.",
                {
                    "workflow_id": resolution["workflow_id"],
                    "diagnostics": diagnostics,
                    "reason": str(exc),
                },
            ),
        )
    approved_files.check_compiled(child_path, child.ir, "child_workflow")
    actual_fingerprint = _workflow_interface_fingerprint(child.ir)
    if actual_fingerprint != resolution["interface_fingerprint"]:
        return HandlerResult(
            False,
            {},
            RuntimeErrorInfo(
                "child_workflow",
                "RATTISH_WORKFLOW_INTERFACE_CHANGED",
                "The referenced workflow interface changed after its caller was compiled.",
                {
                    "workflow_id": resolution["workflow_id"],
                    "expected": resolution["interface_fingerprint"],
                    "actual": actual_fingerprint,
                },
            ),
        )
    actual_compilation = child.ir["source"]["compilation_fingerprint"]
    if actual_compilation != resolution["compilation_fingerprint"]:
        return HandlerResult(
            False,
            {},
            RuntimeErrorInfo(
                "child_workflow",
                "RATTISH_WORKFLOW_DEPENDENCY_CHANGED",
                "The referenced workflow implementation changed after its caller was compiled.",
                {
                    "workflow_id": resolution["workflow_id"],
                    "expected": resolution["compilation_fingerprint"],
                    "actual": actual_compilation,
                },
            ),
        )
    try:
        result = await execute_workflow(
            child.ir,
            workflow_inputs=bindings.workflow_inputs,
            handlers=context.handlers,
            trash_root=context.trash_root,
            subscriptions=context.subscriptions,
            data_dir=context.data_dir,
            notification_adapter=context.notification_adapter,
            result_cache=context.result_cache,
            # The child keeps redacting what the parent treats as secret, and passes it on.
            inherited_sensitive_values=tuple(
                dict.fromkeys((*context.inherited_sensitive_values, *bindings.sensitive_values))
            ),
        )
    except InvalidRattishWorkflowInputError as exc:
        return HandlerResult(
            False,
            {},
            RuntimeErrorInfo(
                "child_workflow",
                "RATTISH_WORKFLOW_INPUT_INVALID",
                str(exc),
                {"workflow_id": resolution["workflow_id"]},
            ),
        )
    if result.outcome == "pass":
        return HandlerResult(True, result.outputs)
    cause = result.error
    return HandlerResult(
        False,
        {},
        RuntimeErrorInfo(
            "child_workflow",
            cause.code if cause is not None else "RATTISH_CHILD_WORKFLOW_FAILED",
            (
                cause.message
                if cause is not None
                else f"Child workflow {resolution['workflow_id']!r} failed."
            ),
            {
                "workflow_id": resolution["workflow_id"],
                "cause": _error_document(cause) if cause is not None else None,
                "completed_runs": len(result.runs),
            },
        ),
    )


def _workflow_interface_fingerprint(ir: Mapping[str, Any]) -> str:
    return json_fingerprint(
        {
            "workflow_id": ir["workflow"]["id"],
            "interface_version": ir["workflow"]["interface_version"],
            "inputs": ir["workflow"]["inputs"],
            "outputs": [
                {"name": item["name"], "schema": item["schema"]}
                for item in ir["workflow"]["outputs"]
            ],
        }
    )


async def _structured_agent_output(
    result: AgentResult,
    schema: dict[str, Any],
    repair_attempts: int,
    agent_config: AgentConfig,
    subscription: Subscription,
    settings: ResolvedProviderSettings,
    context: RuntimeContext,
) -> tuple[Any, AgentResult, RuntimeErrorInfo | None]:
    validation_error = ""
    for attempt in range(repair_attempts + 1):
        try:
            return parse_and_validate_output(result.output, schema), result, None
        except StructuredOutputError as exc:
            validation_error = str(exc)
        if attempt == repair_attempts:
            break
        observer = active_usage_observer()
        if observer is not None and observer.stop_requested():
            # The run crossed a usage limit, so it ends instead of paying for a repair.
            break
        repair_prompt = (
            "Your previous response did not satisfy the required structured output. "
            "Correct it without repeating unrelated work. Return only the corrected JSON "
            "value.\n\nValidation error:\n"
            f"{validation_error}\n\nPrevious response:\n{result.output}\n\n"
            f"{structured_output_instruction(schema)}"
        )
        result = await Agent(agent_config, subscription).run(
            {},
            prompt_override=repair_prompt,
            max_output_bytes=context.max_subprocess_output_bytes,
            timeout=settings.timeout,
            provider_settings=settings,
        )
        if not result.success:
            validation_error = result.message or result.output or "Provider repair call failed."
    reached = _usage_limit_error()
    if reached is not None:
        return None, result, reached
    return (
        None,
        result,
        RuntimeErrorInfo(
            "output_validation",
            "RATTISH_RUNTIME_OUTPUT_INVALID",
            _structured_failure_message(validation_error, result.output),
            {
                "repair_attempts": repair_attempts,
                "response": result.output[:_AGENT_REPLY_DETAIL_CHARS],
            },
        ),
    )


_AGENT_REPLY_DETAIL_CHARS = 16_000
_AGENT_REPLY_MESSAGE_CHARS = 1_500


def _structured_failure_message(validation_error: str, reply: str) -> str:
    # The reply usually explains the failure, so every run surface shows an excerpt.
    message = f"Structured output repair exhausted: {validation_error}"
    reply = reply.strip()
    if not reply:
        return f"{message}\nAgent reply was empty."
    excerpt = reply[:_AGENT_REPLY_MESSAGE_CHARS]
    if len(reply) > len(excerpt):
        excerpt += "\n[reply truncated]"
    return f"{message}\nAgent reply:\n{excerpt}"


def _agent_memory_path(node_id: str, context: RuntimeContext) -> Path:
    safe_workflow = re.sub(r"[^a-zA-Z0-9_.-]+", "-", context.workflow_id)
    safe_node = re.sub(r"[^a-zA-Z0-9_.-]+", "-", node_id)
    legacy_directory = context.data_dir / "radish" / "agent-memory" / safe_workflow
    memory_directory = workflow_owned_directory(
        context.workflow_id,
        context.data_dir,
        "agent-memory",
    )
    if memory_directory is None:
        memory_directory = legacy_directory
    else:
        migrate_legacy_directory(legacy_directory, memory_directory)
    return memory_directory / f"{safe_node}.json"


def _load_agent_memory(node_id: str, mode: str, context: RuntimeContext) -> list[dict[str, str]]:
    if mode == "run":
        return list(context.agent_run_memory.get(node_id, []))
    if mode != "all":
        return []
    path = _agent_memory_path(node_id, context)
    try:
        with open_binary_input(path) as source:
            payload = source.read(context.max_file_read_bytes + 1)
        if len(payload) > context.max_file_read_bytes:
            return []
        document = json.loads(payload)
    except (OSError, UnicodeError, ValueError, RecursionError):
        return []
    if not isinstance(document, list):
        return []
    return [
        {"role": str(item["role"]), "body": str(item["body"])}
        for item in document
        if isinstance(item, dict) and item.get("role") and item.get("body")
    ][-40:]


def _remember_agent_result(
    node_id: str, mode: str, result: AgentResult, context: RuntimeContext
) -> None:
    if mode not in {"run", "all"}:
        return
    turns = _load_agent_memory(node_id, mode, context)
    if result.current_prompt or result.prompt:
        turns.append({"role": "user", "body": result.current_prompt or result.prompt or ""})
    if result.message or result.output:
        turns.append({"role": "assistant", "body": result.message or result.output})
    turns = turns[-40:]
    if mode == "run":
        context.agent_run_memory[node_id] = turns
        return
    path = _agent_memory_path(node_id, context)
    with atomic_binary_output(path) as output:
        output.write((json.dumps(turns, indent=2) + "\n").encode("utf-8"))


def _declared_secret_values(node: Mapping[str, Any], bindings: ResolvedBindings) -> list[str]:
    """The resolved text of the request fields an http-request step's secret-fields names.

    This covers a value that didn't come from a secret, such as a token an earlier step
    returned. headers.NAME and params.NAME match NAME whatever its case, because Rattish
    lowercases unquoted map keys. json contributes each string in the payload.
    """
    if node["type"] != "http-request":
        return []
    configuration = node["configuration"]
    values: list[str] = []
    for entry in configuration.get("secret_fields") or ():
        root, dotted, name = str(entry).partition(".")
        if dotted and root in {"headers", "params"}:
            fields = _binding_or_configuration(bindings, configuration, root)
            if isinstance(fields, Mapping):
                values.extend(
                    str(value) for key, value in fields.items() if str(key).lower() == name.lower()
                )
        elif not dotted and root in {"url", "json", "body"}:
            value = _binding_or_configuration(bindings, configuration, root)
            if root == "json":
                values.extend(_text_leaves(value))
            elif value is not None:
                values.append(str(value))
    return [value for value in values if value]


async def _http_request_handler(
    node: Mapping[str, Any], context: RuntimeContext, bindings: ResolvedBindings
) -> HandlerResult:
    configuration = node["configuration"]
    url = str(_binding_or_configuration(bindings, configuration, "url"))
    method = str(configuration["method"]).upper()
    headers_value = _binding_or_configuration(bindings, configuration, "headers")
    params_value = _binding_or_configuration(bindings, configuration, "params")
    if not isinstance(headers_value, Mapping) or not isinstance(params_value, Mapping):
        raise ValueError("HTTP headers and params must be objects.")
    headers = _request_headers(headers_value)
    params = {str(key): str(value) for key, value in params_value.items()}
    allowlist = [str(value) for value in configuration["network_allowlist"]]
    try:
        url = append_query_params(url, params)
        validate_http_request_url(url, allowlist=allowlist)
    except NetworkPolicyViolation as exc:
        return HandlerResult(
            False,
            {},
            RuntimeErrorInfo("network", "RATTISH_HTTP_NETWORK_POLICY", str(exc), {"url": exc.url}),
        )

    json_payload = _binding_or_configuration(bindings, configuration, "json")
    body_value = _binding_or_configuration(bindings, configuration, "body")
    if "json" in bindings.local and "body" in bindings.local:
        raise ValueError("HTTP bindings json and body are mutually exclusive.")
    if "json" in bindings.local:
        body_value = None
    elif "body" in bindings.local:
        json_payload = None
    body: bytes | None = None
    if json_payload is not None:
        body = canonical_json_bytes(json_payload)
        if not any(name.lower() == "content-type" for name in headers):
            headers["Content-Type"] = "application/json"
    elif body_value is not None:
        body = str(body_value).encode("utf-8")

    retry = configuration["retry"]
    attempts = int(retry["attempts"])
    timeout_seconds = _duration_seconds(configuration["request_timeout"])
    backoff_seconds = _duration_seconds(retry["backoff"], allow_zero=True)
    retry_statuses = {int(value) for value in retry["retry_on_statuses"]}
    response = None
    last_error: Exception | None = None
    completed_attempts = 0
    for attempt in range(1, attempts + 1):
        completed_attempts = attempt
        try:
            response = await context.http_client.send(
                HttpRequest(method, url, headers, body, timeout_seconds, allowlist)
            )
            last_error = None
        except Exception as exc:  # noqa: BLE001
            response = None
            last_error = exc
        if response is not None and not (attempt < attempts and response.status in retry_statuses):
            break
        if attempt == attempts:
            break
        wait = backoff_seconds
        requested = _retry_after(response)
        if requested is not None:
            # Retrying sooner than the server asked only fails again; a wait past the
            # ceiling would hold the run too long, so the response below fails instead.
            if requested > RETRY_AFTER_MAX_SECONDS:
                break
            wait = max(wait, requested)
        if wait:
            await anyio.sleep(wait)

    if response is None:
        message = "HTTP request did not produce a response."
        if last_error is not None:
            message = f"HTTP request failed after {completed_attempts} attempt(s): {last_error}"
        return HandlerResult(
            False,
            {},
            RuntimeErrorInfo(
                "network",
                "RATTISH_HTTP_TRANSPORT_ERROR",
                message,
                {"attempts": completed_attempts},
            ),
        )

    body_text = response.body.decode("utf-8", errors="replace")
    parsed_json: Any = None
    json_error: json.JSONDecodeError | None = None
    if configuration["response_mode"] in {"auto", "json"} or configuration["output_mapping"]:
        try:
            parsed_json = json.loads(body_text) if body_text else None
        except json.JSONDecodeError as exc:
            if configuration["response_mode"] == "json":
                json_error = exc
    response_data = {
        "status": response.status,
        "headers": response_header_fields(response.headers.items()),
        "body": body_text,
        "json": parsed_json,
    }
    try:
        selected = {
            name: _dotted_value(response_data, _response_mapping_path(path))
            for name, path in configuration["output_mapping"].items()
        }
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        return HandlerResult(
            False,
            {},
            RuntimeErrorInfo(
                "configuration",
                "RATTISH_HTTP_OUTPUT_MAPPING_INVALID",
                str(exc),
                {},
            ),
        )
    response_mode = configuration["response_mode"]
    if response_mode == "json":
        value: Any = parsed_json
    elif response_mode == "none":
        value = None
    else:
        value = body_text
    output = {
        **response_data,
        "value": value,
        "selected": selected,
        "url": url,
        "method": method,
        "attempts": completed_attempts,
    }
    if json_error is not None:
        return HandlerResult(
            False,
            output,
            RuntimeErrorInfo(
                "network",
                "RATTISH_HTTP_INVALID_JSON",
                f"Response body is not valid JSON: {json_error}",
                {"status": response.status},
            ),
        )
    if response.status not in {int(value) for value in configuration["expected_statuses"]}:
        message = f"HTTP response status {response.status} was not expected."
        details: dict[str, Any] = {"status": response.status}
        requested = _retry_after(response)
        if requested is not None and requested <= RETRY_AFTER_MAX_SECONDS:
            # The step's retry-count waits at least this long before its next attempt.
            details["retry_after_ms"] = math.ceil(requested * 1000)
        elif requested is not None:
            # Also covers a digit string so long it reads as infinity.
            asked = f"{math.ceil(requested)} seconds" if requested <= 86_400 else "more than a day"
            details["retryable"] = False
            message += (
                f" The server asked to wait {asked} before trying again, more than the "
                f"{RETRY_AFTER_MAX_SECONDS:g}-second limit, so it wasn't retried."
            )
        return HandlerResult(
            False,
            output,
            RuntimeErrorInfo("network", "RATTISH_HTTP_UNEXPECTED_STATUS", message, details),
        )
    return HandlerResult(True, output)


def _retry_after(response: HttpResponse | None) -> float | None:
    """The wait a 429 or 503 response asks for in its Retry-After header, in seconds."""
    if response is None or response.status not in RETRY_AFTER_STATUSES:
        return None
    return retry_after_seconds(response.headers)


async def _read_web_page_handler(
    node: Mapping[str, Any], context: RuntimeContext, bindings: ResolvedBindings
) -> HandlerResult:
    """GET one page and return its title, description, readable text and links.

    The fetch runs in a worker thread with its own overall deadline; the extra seconds on
    the outer limit only cover a thread that is slow to notice it. With ``render`` the
    browser gets a second ``request-timeout`` of its own, and a stopped run stops it.
    """
    from gofer.rattish import web_page

    configuration = node["configuration"]
    url = str(_binding_or_configuration(bindings, configuration, "url")).strip()
    if not url:
        return HandlerResult(
            False,
            {},
            RuntimeErrorInfo(
                "configuration", "RATTISH_WEB_PAGE_INVALID_URL", "The URL is empty.", {}
            ),
        )
    timeout_seconds = _duration_seconds(configuration["request_timeout"])
    render = str(configuration.get("render", "never")).lower()
    cancel = threading.Event()
    read = functools.partial(
        web_page.read_web_page,
        url,
        max_chars=int(configuration["max_chars"]),
        markdown=configuration["format"] == "markdown",
        allowlist=[str(entry) for entry in configuration["network_allowlist"]],
        timeout_seconds=timeout_seconds,
        render=render,
        scratch_dir=agent_sandbox.run_scratch_dir(context.data_dir, context.run_id),
        cancel=cancel,
    )
    limit = timeout_seconds + 5 if render == "never" else 2 * timeout_seconds + 10
    try:
        with anyio.fail_after(limit):
            output = await anyio.to_thread.run_sync(read, abandon_on_cancel=True)
    except web_page.WebPageError as exc:
        return HandlerResult(
            False, {}, RuntimeErrorInfo(exc.kind, exc.code, exc.message, exc.details)
        )
    except TimeoutError:
        return HandlerResult(
            False,
            {},
            RuntimeErrorInfo(
                "timeout",
                "RATTISH_WEB_PAGE_TIMEOUT",
                "The site took too long to send the page.",
                {},
            ),
        )
    finally:
        # Ends a browser still rendering when the step times out or the run stops.
        cancel.set()
    return HandlerResult(True, output)


def _mcp_arguments(value: Any) -> Mapping[str, Any]:
    """The rendered ``arguments``: an object, or JSON text that holds one."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError as exc:
            raise ValueError(f"The arguments aren't valid JSON: {exc.msg}.") from exc
    if not isinstance(value, Mapping):
        raise ValueError("The arguments must be a JSON object.")
    return value


async def _mcp_tool_handler(
    node: Mapping[str, Any], context: RuntimeContext, bindings: ResolvedBindings
) -> HandlerResult:
    """Call one tool on a server from Rem's MCP server list, without a model.

    A local server starts in its sandbox for this call and stops after it. The call runs
    in a worker thread with its own deadline; cancelling the step stops the server.
    """
    import threading

    from gofer.rattish import mcp_tool

    configuration = node["configuration"]
    name = str(configuration["server"])

    def failed(exc: mcp_tool.McpToolError) -> HandlerResult:
        return HandlerResult(
            False, {}, RuntimeErrorInfo(exc.kind, exc.code, exc.message, exc.details)
        )

    try:
        server = mcp_tool.library_server(context.data_dir, name)
    except mcp_tool.McpToolError as exc:
        return failed(exc)
    files = approved_files.active()
    if files is not None:
        files.require(
            Path(mcp_tool.approval_key(name)),
            mcp_tool.APPROVAL_ROLE,
            mcp_tool.definition_digest(server),
        )
    settings = mcp_tool.step_settings(configuration, context.project_root)
    if files is not None and settings.working_dir is not None:
        for path in mcp_tool.project_files(server, settings.working_dir, context.project_root):
            approved_files.check_server_file(path)
    try:
        arguments = _mcp_arguments(_binding_or_configuration(bindings, configuration, "arguments"))
    except ValueError as exc:
        return HandlerResult(
            False,
            {},
            RuntimeErrorInfo("configuration", "RATTISH_MCP_ARGUMENTS_INVALID", str(exc), {}),
        )
    timeout_seconds = _duration_seconds(configuration["call_timeout"])
    # An output schema asks for JSON text to be parsed, unless it asks for the text itself.
    structured = (
        configuration["output_schema"] is not None
        or configuration["output_schema_path"] is not None
    ) and node["output"]["schema"].get("type") != "string"
    cancel = threading.Event()
    call = functools.partial(
        mcp_tool.call_tool,
        server,
        settings,
        str(configuration["tool"]),
        arguments,
        data_dir=context.data_dir,
        run_id=context.run_id,
        timeout_seconds=timeout_seconds,
        structured=structured,
        cancel=cancel,
    )
    try:
        with anyio.fail_after(timeout_seconds + 10):
            output = await anyio.to_thread.run_sync(call, abandon_on_cancel=True)
    except mcp_tool.McpToolError as exc:
        return failed(exc)
    except TimeoutError:
        return HandlerResult(
            False,
            {},
            RuntimeErrorInfo("timeout", "RATTISH_MCP_TIMEOUT", "The MCP server took too long.", {}),
        )
    finally:
        cancel.set()
    return HandlerResult(True, output)


# Jev failure kinds as Rattish error kinds and codes. ``retryable`` in the details tells
# the workflow runtime to skip retry-count for errors another attempt can't fix.
_JEV_ERRORS = {
    "not_configured": ("configuration", "RATTISH_JEV_NOT_CONFIGURED"),
    "auth": ("provider", "RATTISH_JEV_AUTH"),
    "rejected": ("provider", "RATTISH_JEV_REJECTED"),
    "model_unavailable": ("provider", "RATTISH_JEV_MODEL_UNAVAILABLE"),
    "rate_limited": ("provider", "RATTISH_JEV_RATE_LIMITED"),
    "unavailable": ("provider", "RATTISH_JEV_UNAVAILABLE"),
    "network": ("network", "RATTISH_JEV_NETWORK"),
    "timeout": ("timeout", "RATTISH_JEV_TIMEOUT"),
    "invalid_response": ("output_validation", "RATTISH_JEV_INVALID_RESPONSE"),
    "cancelled": ("cancelled", "RATTISH_JEV_CANCELLED"),
}


def _jev_error(exc: JevError) -> RuntimeErrorInfo:
    kind, code = _JEV_ERRORS[exc.kind]
    details: dict[str, Any] = {"retryable": exc.retryable}
    if exc.status is not None:
        details["status"] = exc.status
    if exc.retry_after_seconds is not None:
        details["retry_after_ms"] = math.ceil(exc.retry_after_seconds * 1000)
    return RuntimeErrorInfo(kind, code, exc.message, details)


async def _jev_handler(
    node: Mapping[str, Any], context: RuntimeContext, bindings: ResolvedBindings
) -> HandlerResult:
    configuration = node["configuration"]
    question_type = configuration["question_type"]
    criteria = configuration["criteria"]
    choice = question_type == "choice"
    question = JevQuestion(
        question_type,
        str(_binding_or_configuration(bindings, configuration, "question")),
        None if choice else criteria.get("yes"),
        None if choice else criteria.get("no"),
        dict(configuration["options"]) if choice else None,
    )
    threshold = float(configuration["threshold"])
    client = context.jev_client
    if client is None:
        from gofer.classifiers.jev_settings import default_jev_client

        client = default_jev_client(context.data_dir)
    try:
        result = await client.classify(
            model=configuration["model"],
            state=_binding_or_configuration(bindings, configuration, "state"),
            question=question,
            threshold=threshold,
            long_context=bool(configuration["long_context"]),
            timeout=_duration_seconds(configuration["request_timeout"]),
            run_id=context.run_id,
        )
    except JevError as exc:
        return HandlerResult(False, {}, _jev_error(exc))
    return HandlerResult(
        True,
        {
            "label": result.answer.label,
            "score": result.answer.score,
            "probabilities": result.answer.probabilities,
            "question_type": question_type,
            "threshold": None if choice else threshold,
            "model": result.model,
            "requested_model": result.requested_model,
            "input_tokens": result.input_tokens,
            "output_tokens": result.output_tokens,
            "latency_ms": result.latency_ms,
        },
    )


async def _notification_handler(
    node: Mapping[str, Any], context: RuntimeContext, bindings: ResolvedBindings
) -> HandlerResult:
    configuration = node["configuration"]

    def resolved(machine_name: str) -> Any:
        return _binding_or_configuration(
            bindings, configuration, machine_name.replace("_", "-"), machine_name
        )

    channel = str(resolved("channel")).lower()
    urgency = str(resolved("urgency")).lower()
    if channel not in {"desktop", "phone", "slack", "teams", "webhook", "email"}:
        raise ValueError(f"Unsupported notification channel: {channel}")
    if urgency not in {"low", "normal", "critical"}:
        raise ValueError(f"Unsupported notification urgency: {urgency}")
    if channel == "phone":
        # The notice leaves this computer, so secrets and password inputs are redacted first.
        title = _redact_sensitive(str(resolved("title")), bindings.sensitive_values)
        body = _redact_sensitive(str(resolved("body")), bindings.sensitive_values)
        return await _phone_notice(context, title, body, urgency)
    headers_value = resolved("headers")
    email_to_value = resolved("email_to")
    if not isinstance(headers_value, Mapping):
        raise ValueError("Notification headers must be an object.")
    if not isinstance(email_to_value, list):
        raise ValueError("Notification email-to must be an array.")
    retry = configuration["retry"]
    notification = Notification(
        title=str(resolved("title")),
        body=str(resolved("body")),
        channel=channel,
        urgency=urgency,
        webhook_url=_optional_string(resolved("webhook_url")),
        headers={str(key): str(value) for key, value in headers_value.items()},
        payload=resolved("payload"),
        email_from=_optional_string(resolved("email_from")),
        email_to=[str(value) for value in email_to_value],
        smtp_host=_optional_string(resolved("smtp_host")),
        smtp_port=int(resolved("smtp_port")),
        smtp_username=_optional_string(resolved("smtp_username"), keep_empty=True),
        smtp_password=_optional_string(resolved("smtp_password"), keep_empty=True),
        smtp_starttls=bool(resolved("smtp_starttls")),
        timeout_seconds=_duration_seconds(configuration["request_timeout"]),
        retry=HttpRetryPolicy(
            attempts=int(retry["attempts"]),
            backoff_seconds=_duration_seconds(retry["backoff"], allow_zero=True),
            retry_on_statuses=[int(value) for value in retry["retry_on_statuses"]],
        ),
        expected_statuses=[int(value) for value in configuration["expected_statuses"]],
        network_allowlist=[str(value) for value in configuration["network_allowlist"]],
    )
    try:
        await context.notification_adapter.send(notification)
    except ValueError as exc:
        return HandlerResult(
            False,
            {},
            RuntimeErrorInfo(
                "configuration",
                "RATTISH_NOTIFICATION_CONFIGURATION_INVALID",
                str(exc),
                {"channel": channel},
            ),
        )
    except Exception as exc:  # noqa: BLE001
        kind = "configuration" if channel == "desktop" else "network"
        return HandlerResult(
            False,
            {},
            RuntimeErrorInfo(
                kind,
                "RATTISH_NOTIFICATION_SEND_FAILED",
                str(exc) or f"Failed to send {channel} notification.",
                {"channel": channel},
            ),
        )
    return HandlerResult(
        True,
        {
            "sent": True,
            "title": notification.title,
            "body": notification.body,
            "channel": channel,
            "urgency": urgency,
        },
    )


async def _phone_notice(
    context: RuntimeContext, title: str, body: str, urgency: str
) -> HandlerResult:
    """Store the notice in the computer's alert store; the phone shows it at its next sync.

    ``sent: true`` means the notice was stored, not that a phone has shown it yet.
    """
    from gofer.core.phone_alerts import PhoneAlertStore

    store = PhoneAlertStore(context.data_dir)
    try:
        await anyio.to_thread.run_sync(
            lambda: store.add(
                title=title,
                body=body,
                workflow_id=context.workflow_id,
                workflow_name=context.workflow_name,
                run_id=context.run_id,
            )
        )
    except (OSError, sqlite3.Error) as exc:
        return HandlerResult(
            False,
            {},
            RuntimeErrorInfo(
                "internal",
                "RATTISH_NOTIFICATION_SEND_FAILED",
                f"The phone notice could not be stored: {exc}",
                {"channel": "phone"},
            ),
        )
    return HandlerResult(
        True,
        {"sent": True, "title": title, "body": body, "channel": "phone", "urgency": urgency},
    )


async def _approval_gate_handler(
    node: Mapping[str, Any], context: RuntimeContext, bindings: ResolvedBindings
) -> HandlerResult:
    configuration = node["configuration"]
    message = str(_binding_or_configuration(bindings, configuration, "message"))
    subject_value = _binding_or_configuration(bindings, configuration, "subject")
    subject = None if subject_value is None else str(subject_value)
    timeout_value = configuration["decision_timeout"]
    timeout_seconds = _duration_seconds(timeout_value) if timeout_value is not None else None
    store = context.approval_store or ApprovalStore(context.data_dir)
    request = ApprovalRequest(
        workflow_id=context.workflow_id,
        run_id=context.run_id,
        node_id=node["id"],
        message=message,
        approvers=[str(value) for value in configuration["approvers"]],
        timeout_seconds=timeout_seconds,
        timeout_decision=configuration["timeout_decision"],
        subject_manifest_id=subject,
        options=[str(value) for value in configuration.get("options") or []],
        reject_options=[str(value) for value in configuration.get("reject_options") or []],
        reply_mode=configuration.get("reply") or "none",
    )
    request.next_steps = _approval_next_steps(node, request)
    store.create_or_update(request)
    if configuration["notify"]:
        try:
            await context.notification_adapter.send(
                Notification(title=configuration["notification_title"], body=message)
            )
        except Exception as exc:  # noqa: BLE001
            # Notification is best-effort. The persisted approval remains actionable,
            # but the user should be able to find out why no notification arrived.
            log.warning("Approval notification could not be sent (%s)", type(exc).__name__)
    try:
        decision = await wait_for_decision(
            store,
            context.workflow_id,
            context.run_id,
            node["id"],
            timeout_seconds=timeout_seconds,
        )
    except anyio.get_cancelled_exc_class():
        # A stopped gate must not stay actionable or time out after its node ended.
        store.cancel(context.workflow_id, context.run_id, node["id"], APPROVAL_GATE_STOPPED_REASON)
        raise
    if decision is None:
        decision_value = "timeout" if configuration["timeout_decision"] == "timeout" else "rejected"
        decided = store.decide(
            context.workflow_id,
            context.run_id,
            node["id"],
            cast(Literal["approved", "rejected", "timeout"], decision_value),
            decided_by="raticode",
            notes=f"Timed out after {timeout_seconds} seconds",
            timed_out=True,
        ).decision
        assert decided is not None
        decision = decided
    output = {
        "decision": decision.decision,
        "approved": decision.decision == "approved",
        "decided_by": decision.decided_by,
        "notes": decision.notes,
        "message": message,
        "subject": subject,
        # The option picked on a gate with options; null without options or on a timeout.
        "choice": decision.choice,
        "reply": decision.reply,
    }
    # A rejected or timed-out decision is a successful gate output; routes branch on approved.
    return HandlerResult(True, output)


# Parts of a gate's output that each answer fixes before anyone answers. Who answers, their
# notes and their typed reply aren't known yet.
_ANSWER_FIELDS = frozenset({"decision", "approved", "choice", "message", "subject"})


def _approval_next_steps(
    node: Mapping[str, Any], request: ApprovalRequest
) -> list[dict[str, object]]:
    """What each answer to a waiting gate runs next: approve and reject, or each option,
    then the timeout's decision when the gate has a deadline.

    Each entry names the route targets that fire for that answer (``runs``) and those whose
    condition also reads something other than the gate's own answer (``mayRun``). Both
    empty means the run ends there.
    """
    answers: list[tuple[dict[str, object], str, str | None]] = []
    if request.options:
        answers.extend(
            ({"answer": "option", "option": option}, request.decision_for_choice(option), option)
            for option in request.options
        )
    else:
        answers.append(({"answer": "approve"}, "approved", None))
        answers.append(({"answer": "reject"}, "rejected", None))
    if request.timeout_seconds is not None:
        timeout = "timeout" if request.timeout_decision == "timeout" else "rejected"
        answers.append(({"answer": "timeout"}, timeout, None))
    steps = []
    for entry, decision, choice in answers:
        output = {
            "decision": decision,
            "approved": decision == "approved",
            "choice": choice,
            "message": request.message,
            "subject": request.subject_manifest_id,
        }
        runs, may_run = _gate_route_targets(node, output)
        steps.append({**entry, "runs": runs, "mayRun": may_run})
    return steps


def _gate_route_targets(
    node: Mapping[str, Any], output: Mapping[str, Any]
) -> tuple[list[str], list[str]]:
    """The targets whose routes fire for this gate output, in the order the run starts them,
    and those that may fire because their condition reads more than the gate's answer."""
    result = NodeExecutionResult(str(node["id"]), "success", output)
    routes = [route for route in node["routes"] if "success" in route["eligible_outcomes"]]
    runs: list[str] = []
    may_run: list[str] = []
    for route in routes:
        if route["mode"] == "unconditional":
            runs.append(route["target"])
    conditional_unknown = False
    conditional_matched = False
    for route in routes:
        if route["mode"] != "conditional":
            continue
        verdict = _gate_predicate(route["predicate"], result)
        if verdict is None:
            conditional_unknown = True
            may_run.append(route["target"])
        elif verdict:
            conditional_matched = True
            runs.append(route["target"])
    if not conditional_matched:
        otherwise = [route["target"] for route in routes if route["mode"] == "otherwise"]
        (may_run if conditional_unknown else runs).extend(otherwise)
    runs = list(dict.fromkeys(runs))
    return runs, [target for target in dict.fromkeys(may_run) if target not in runs]


def _gate_predicate(predicate: Mapping[str, Any], result: NodeExecutionResult) -> bool | None:
    """A route condition on the gate's answer: True or False, or None when it also reads
    something only the run knows, such as an input or another node's output."""
    kind = predicate["kind"]
    if kind == "logical":
        left = _gate_predicate(predicate["left"], result)
        right = _gate_predicate(predicate["right"], result)
        settles: bool = predicate["operator"] == "or"
        if settles in (left, right):
            return settles
        return None if None in (left, right) else not settles
    if kind == "not":
        operand = _gate_predicate(predicate["operand"], result)
        return None if operand is None else not operand
    references = list(_source_references({"kind": "expression", "expression": predicate}))
    if not all(_reads_gate_answer(reference, result.node_id) for reference in references):
        return None
    try:
        return _evaluate_predicate(
            predicate, result, {}, (), {result.node_id: result.output}, {}, {}
        )
    except PredicateTypeMismatchError:
        return None


def _reads_gate_answer(reference: Mapping[str, Any], gate_id: str) -> bool:
    path = reference["path"]
    return (
        reference["root"] == "node"
        and reference["symbol"] == gate_id
        and reference["channel"] == "output"
        and bool(path)
        and path[0].get("value") in _ANSWER_FIELDS
    )


def _rem_error(exc: Any) -> RuntimeErrorInfo:
    return RuntimeErrorInfo(exc.kind, exc.code, exc.message, dict(exc.details))


def _rem_origin(node: Mapping[str, Any], context: RuntimeContext) -> Any:
    from gofer.ui.rem_workflow import WorkflowOrigin

    return WorkflowOrigin(
        workflow_id=context.workflow_id,
        run_id=context.run_id,
        node_id=str(node["id"]),
        name=context.workflow_name,
        # A webhook body or a watched file may reach the node's text (rem_home tells Rem
        # or the task's worker so).
        started_by=_outside_trigger_kinds(context.trigger_events),
    )


async def _await_rem_run(
    store: Any, run: Mapping[str, Any], *, attached: bool, started: bool
) -> HandlerResult:
    """Wait for a Rem run; stop it if the node ends first and this node started it."""
    from gofer.ui import rem_workflow

    try:
        finished = await rem_workflow.wait_for_run(store, str(run["id"]))
    except anyio.get_cancelled_exc_class():
        # The workflow was stopped or the node timed out: don't leave its work running.
        if started:
            with anyio.CancelScope(shield=True):
                rem_workflow.cancel_run(store, str(run["id"]))
        raise
    except rem_workflow.RemWorkflowError as exc:
        if started and exc.code == "RATTISH_REM_UNAVAILABLE":
            rem_workflow.cancel_run(store, str(run["id"]))
        return HandlerResult(False, {}, _rem_error(exc))
    if finished["state"] != "succeeded":
        failure = rem_workflow.run_failure(finished, attached=attached)
        return HandlerResult(False, failure.output, _rem_error(failure))
    return HandlerResult(True, rem_workflow.run_output(finished, attached=attached))


# Triggers whose events carry content someone else can write: a webhook's body, and the
# files a file trigger watches.
_OUTSIDE_TRIGGER_TYPES = ("webhook", "file")


def _outside_trigger_kinds(events: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
    """The outside-input trigger types (webhook, file) that started this run."""
    seen = {str(event.get("type")) for event in events if isinstance(event, Mapping)}
    return tuple(kind for kind in _OUTSIDE_TRIGGER_TYPES if kind in seen)


async def _rem_prompt_handler(
    node: Mapping[str, Any], context: RuntimeContext, bindings: ResolvedBindings
) -> HandlerResult:
    from gofer.ui import rem_workflow

    configuration = node["configuration"]
    prompt = _binding_or_configuration(bindings, configuration, "prompt")
    if not isinstance(prompt, str):
        prompt = json.dumps(prompt, sort_keys=True)
    store = rem_workflow.existing_store(context.data_dir)
    allow_actions = bool(configuration["allow_actions"])
    # A webhook body or a changed file's content may reach this prompt, and someone
    # other than the user may have written it. Rem is told so, and the log says so
    # when the prompt may also start work.
    outside = _outside_trigger_kinds(context.trigger_events)
    if outside and allow_actions:
        log.warning(
            "Rem prompt %r in workflow %r may start work and was started by a %s trigger; "
            "Rem treats the request as possibly written by someone else",
            str(node["id"]),
            context.workflow_name or context.workflow_id,
            " and ".join(outside),
        )
    try:
        if store is None or not rem_workflow.rem_running(store):
            raise rem_workflow.unavailable()
        request_id = rem_workflow.submit_prompt(
            store,
            _rem_origin(node, context),
            prompt,
            allow_actions=allow_actions,
        )
    except rem_workflow.RemWorkflowError as exc:
        return HandlerResult(False, {}, _rem_error(exc))
    try:
        answer = await rem_workflow.wait_for_answer(store, request_id)
    except anyio.get_cancelled_exc_class():
        # A prompt Rem hasn't started on is taken back; one it is answering finishes in chat.
        with anyio.CancelScope(shield=True):
            rem_workflow.withdraw_prompt(store, request_id)
        raise
    except rem_workflow.RemWorkflowError as exc:
        rem_workflow.withdraw_prompt(store, request_id)
        return HandlerResult(False, {}, _rem_error(exc))
    output: dict[str, Any] = {
        "reply": answer["reply"],
        "details": answer["details"],
        "request_id": answer["request_id"],
        "message_id": answer["message_id"],
        "actions_dropped": answer["actions_dropped"],
        "tasks": [],
    }
    for work in answer["work"]:
        try:
            run = rem_workflow.current_run(store, work["run_id"])
        except rem_workflow.RemWorkflowError as exc:
            return HandlerResult(False, output, _rem_error(exc))
        if configuration["wait_for_tasks"]:
            # Rem started this work for the workflow, but stopping the workflow
            # leaves it running: it is Rem's task now, as if the user had asked.
            result = await _await_rem_run(store, run, attached=False, started=False)
            if not result.success:
                assert result.error is not None
                return HandlerResult(False, output, result.error)
            run = rem_workflow.current_run(store, work["run_id"])
        task_output = rem_workflow.run_output(run)
        task_output.pop("attached")
        output["tasks"].append(task_output)
    return HandlerResult(True, output)


async def _rem_task_handler(
    node: Mapping[str, Any], context: RuntimeContext, bindings: ResolvedBindings
) -> HandlerResult:
    from gofer.ui import rem_workflow

    configuration = node["configuration"]
    instructions = _binding_or_configuration(bindings, configuration, "instructions")
    if not isinstance(instructions, str):
        instructions = json.dumps(instructions, sort_keys=True)
    store = rem_workflow.existing_store(context.data_dir)
    try:
        if store is None:
            raise rem_workflow.missing_task(configuration["task_id"])
        rem_workflow.task_record(store, configuration["task_id"])
        if not rem_workflow.rem_running(store):
            raise rem_workflow.unavailable()
        run, attached = rem_workflow.start_task(
            store,
            configuration["task_id"],
            _rem_origin(node, context),
            instructions=instructions,
        )
    except rem_workflow.RemWorkflowError as exc:
        return HandlerResult(False, {}, _rem_error(exc))
    if not configuration["wait"]:
        return HandlerResult(True, rem_workflow.run_output(run, attached=attached))
    return await _await_rem_run(store, run, attached=attached, started=True)


async def _common_llm_task_handler(
    node: Mapping[str, Any], context: RuntimeContext, bindings: ResolvedBindings
) -> HandlerResult:
    configuration = node["configuration"]
    provider = _provider_step(node, context, "Common LLM task IR has no provider resolution.")
    if isinstance(provider, HandlerResult):
        return provider
    resolution, subscription_id, subscription, settings = provider
    agent_config = AgentConfig(
        agent_id=node["id"],
        subscription=subscription_id,
        working_dir=project_path(context.project_root, configuration["working_dir"]),
        profile=configuration["profile"],
        model=resolution["model"],
        effort=resolution["effort"],
    )
    target = str(_binding_or_configuration(bindings, configuration, "target"))
    instructions = str(_binding_or_configuration(bindings, configuration, "instructions"))
    prompt = common_llm_task_prompt(configuration["task"], target, instructions)
    return await _run_provider_step(
        node,
        context,
        bindings,
        resolution,
        subscription,
        agent_config,
        # Common tasks don't run in the step sandbox yet; their settings pass unchanged.
        agent_sandbox.PreparedStep(settings),
        inputs=dict(bindings.local),
        prompt=prompt,
    )


def _token_vector(text: str) -> dict[str, float]:
    counts: dict[str, float] = {}
    for token in re.findall(r"[A-Za-z0-9_]{2,}", text.lower()):
        key = hashlib.blake2b(token.encode("utf-8"), digest_size=4).hexdigest()
        counts[key] = counts.get(key, 0.0) + 1.0
    norm = math.sqrt(sum(value * value for value in counts.values()))
    return {key: value / norm for key, value in counts.items()} if norm else counts


def _require_local_vector_strategy(configuration: Mapping[str, Any]) -> None:
    if (
        configuration["embedding_strategy"] != "hash_token_v1"
        or configuration["search_strategy"] != "cosine_v1"
    ):
        raise ValueError(
            "Unsupported local vector strategy: "
            f"embedding={configuration['embedding_strategy']!r}, "
            f"search={configuration['search_strategy']!r}"
        )


async def _local_vectorize_handler(
    node: Mapping[str, Any], context: RuntimeContext, bindings: ResolvedBindings
) -> HandlerResult:
    del bindings
    configuration = node["configuration"]
    _require_local_vector_strategy(configuration)
    source_path = project_path(context.project_root, configuration["source_path"])
    index_path = project_path(context.project_root, configuration["index_path"])
    if not source_path.exists():
        raise FileNotFoundError(source_path)
    iterator = (
        source_path.rglob(configuration["glob"])
        if source_path.is_dir() and configuration["recursive"]
        else source_path.glob(configuration["glob"])
        if source_path.is_dir()
        else iter([source_path])
    )
    files: list[Path] = []
    for scanned, path in enumerate(iterator, 1):
        if scanned > DEFAULT_RESOURCE_LIMITS.max_files_scanned:
            raise ValueError("local-vectorize scanned path limit exceeded.")
        if path.is_file():
            files.append(path)
    files.sort()
    mode = configuration["mode"]
    existing_document: Mapping[str, Any] | None = None
    if index_path.exists():
        try:
            loaded = json.loads(
                read_text_limited(
                    index_path, max_bytes=DEFAULT_RESOURCE_LIMITS.max_vector_index_bytes
                )
            )
            if isinstance(loaded, Mapping):
                existing_document = loaded
        except json.JSONDecodeError:
            existing_document = None
    expected_metadata = {
        "source_root": str(source_path),
        "glob": configuration["glob"],
        "recursive": configuration["recursive"],
        "chunk_size": configuration["chunk_size"],
        "chunk_overlap": configuration["chunk_overlap"],
        "encoding": configuration["encoding"],
        "embedding_strategy": configuration["embedding_strategy"],
        "search_strategy": configuration["search_strategy"],
    }
    reusable_by_path: dict[str, list[dict[str, Any]]] = {}
    if mode == "incremental" and existing_document is not None:
        existing_entries = existing_document.get("entries")
        if existing_document.get("metadata") == expected_metadata and isinstance(
            existing_entries, list
        ):
            for entry in existing_entries:
                if isinstance(entry, dict) and isinstance(entry.get("path"), str):
                    reusable_by_path.setdefault(entry["path"], []).append(entry)
    entries: list[dict[str, Any]] = []
    aggregate_bytes = 0
    overlap = configuration["chunk_overlap"]
    chunk_size = configuration["chunk_size"]
    if overlap >= chunk_size:
        raise ValueError("chunk-overlap must be smaller than chunk-size.")
    for path in files:
        stat = path.stat()
        reusable = reusable_by_path.get(str(path), [])
        if reusable and all(
            entry.get("metadata") == {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
            for entry in reusable
        ):
            entries.extend(json.loads(json.dumps(reusable)))
            continue
        if aggregate_bytes + stat.st_size > DEFAULT_RESOURCE_LIMITS.max_aggregate_read_bytes:
            raise ValueError("local-vectorize aggregate input limit exceeded.")
        data = read_bytes_limited(
            path,
            max_bytes=min(
                context.max_file_read_bytes,
                DEFAULT_RESOURCE_LIMITS.max_aggregate_read_bytes - aggregate_bytes,
            ),
        )
        aggregate_bytes += len(data)
        text = data.decode(configuration["encoding"]).replace("\r\n", "\n").replace("\r", "\n")
        start = 0
        chunk_number = 0
        while start < len(text) or (not text and chunk_number == 0):
            chunk = text[start : start + chunk_size]
            entries.append(
                {
                    "path": str(path),
                    "chunk": chunk_number,
                    "text": chunk,
                    "vector": _token_vector(chunk),
                    "metadata": {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns},
                }
            )
            chunk_number += 1
            if not text:
                break
            start += chunk_size - overlap
    document = {
        "version": 2,
        "metadata": expected_metadata,
        "entries": entries,
    }
    current = existing_document == document
    serialized = json.dumps(document, sort_keys=True)
    if len(serialized.encode("utf-8")) > DEFAULT_RESOURCE_LIMITS.max_vector_index_bytes:
        raise ValueError("local-vectorize index size limit exceeded.")
    if mode != "validate" and (not current or mode == "full"):
        index_path.parent.mkdir(parents=True, exist_ok=True)
        index_path.write_text(serialized, encoding="utf-8")
    status = "current" if current else "stale" if mode == "validate" else "updated"
    return HandlerResult(
        True,
        {
            "source_path": str(source_path),
            "index_path": str(index_path),
            "mode": mode,
            "status": status,
            "current": current,
            "file_count": len(files),
            "chunk_count": len(entries),
        },
    )


async def _local_search_handler(
    node: Mapping[str, Any], context: RuntimeContext, bindings: ResolvedBindings
) -> HandlerResult:
    configuration = node["configuration"]
    _require_local_vector_strategy(configuration)
    index_path = project_path(context.project_root, configuration["index_path"])
    index = json.loads(
        read_text_limited(
            index_path,
            max_bytes=DEFAULT_RESOURCE_LIMITS.max_vector_index_bytes,
        )
    )
    if not isinstance(index, Mapping) or not isinstance(index.get("entries"), list):
        raise ValueError(f"Invalid local vector index: {index_path}")
    metadata = index.get("metadata", {})
    if isinstance(metadata, Mapping):
        strategy_configuration = {
            "embedding_strategy": metadata.get(
                "embedding_strategy", configuration["embedding_strategy"]
            ),
            "search_strategy": metadata.get("search_strategy", configuration["search_strategy"]),
        }
        _require_local_vector_strategy(strategy_configuration)
    query = str(_binding_or_configuration(bindings, configuration, "query"))
    query_vector = _token_vector(query)
    ranked: list[tuple[float, Mapping[str, Any]]] = []
    for entry in index.get("entries", []):
        vector = entry.get("vector", {})
        score = sum(value * float(vector.get(key, 0.0)) for key, value in query_vector.items())
        if score >= configuration["score_threshold"]:
            ranked.append((score, entry))
    ranked.sort(
        key=lambda item: (
            -item[0],
            str(item[1].get("path", "")),
            int(item[1].get("chunk", 0)),
        )
    )
    results: list[dict[str, Any]] = []
    for score, entry in ranked[: configuration["top_k"]]:
        item: dict[str, Any] = {
            "score": round(score, 4),
            "path": entry.get("path"),
            "chunk": entry.get("chunk"),
            "text": entry.get("text", ""),
        }
        if configuration["include_snippets"]:
            item["snippet"] = entry.get("text", "")
        if configuration["include_file_metadata"]:
            item["metadata"] = _search_result_metadata(entry.get("metadata"))
        results.append(item)
    return HandlerResult(
        True,
        {
            "query": query,
            "index_path": str(index_path),
            "count": len(results),
            "results": results,
        },
    )


def _search_result_metadata(metadata: Any) -> dict[str, Any]:
    """Return index metadata as I-JSON; nanosecond times exceed the exact integer range."""
    if not isinstance(metadata, Mapping):
        return {}
    result: dict[str, Any] = {}
    if isinstance(metadata.get("size"), int):
        result["size"] = metadata["size"]
    mtime_ns = metadata.get("mtime_ns")
    if isinstance(mtime_ns, int):
        result["modified_at"] = datetime.fromtimestamp(mtime_ns / 1_000_000_000, UTC).isoformat()
    return result


_JSON_KINDS = {list: "an array", str: "a string", bool: "true or false", int: "a number"}


def _tabular_text(path: Path, context: RuntimeContext) -> str:
    """Decode a CSV or JSONL source, dropping the byte-order mark Excel writes."""
    data = read_bytes_limited(path, max_bytes=context.max_file_read_bytes)
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        line = data[: exc.start].count(b"\n") + 1
        raise ValueError(
            f"{path.name} line {line} is not UTF-8 text. Save the file as UTF-8, "
            'such as Excel\'s "CSV UTF-8" format.'
        ) from None


_CSV_SEPARATORS = (",", ";", "\t")
_CSV_HEADER_MARK = re.compile(r'["\r\n,;\t]')


def _csv_delimiter(path: Path, text: str) -> str:
    """Tab for .tsv; otherwise the one separator the header record uses outside quotes.

    The header record may span lines inside a quoted name. Separators inside quotes
    are data, so they don't count; a header with no separator or with more than one
    kind outside quotes falls back to a comma.
    """
    if path.suffix.lower() == ".tsv":
        return "\t"
    found: set[str] = set()
    index, field_start = 0, True
    while (mark := _CSV_HEADER_MARK.search(text, index)) is not None:
        char = mark.group()
        # Plain text before the mark means it is mid-value, where a quote is literal.
        field_start = field_start and mark.start() == index
        index = mark.start()
        if char == '"' and field_start:
            # Find the closing quote, stepping over each "" that stands for one quote.
            closing = text.find('"', index + 1)
            while closing != -1 and text.startswith('"', closing + 1):
                closing = text.find('"', closing + 2)
            if closing == -1:
                break  # Unclosed: the reader names the line where the quote starts.
            index, field_start = closing + 1, False
            continue
        if char in "\r\n":
            break
        field_start = char in _CSV_SEPARATORS
        if field_start:
            found.add(char)
        index += 1
    return found.pop() if len(found) == 1 else ","


def _blank_cell(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _table_headers(name: str, where: str, values: Sequence[Any]) -> list[str]:
    headers = ["" if value is None else str(value) for value in values]
    # Spreadsheets often carry empty columns past the last header; ignore them.
    while headers and not headers[-1].strip():
        headers.pop()
    if not headers:
        raise ValueError(f"{name} {where} is an empty header row; it must name each column.")
    columns: dict[str, int] = {}
    for column, header in enumerate(headers, 1):
        if not header.strip():
            raise ValueError(
                f"{name} {where}: column {column} has no header. Name it or delete the column."
            )
        if header in columns:
            raise ValueError(
                f"{name} {where}: the header {header!r} names columns {columns[header]} and "
                f"{column}. Give each column its own name."
            )
        columns[header] = column
    return headers


def _table_items(
    name: str,
    rows: Iterable[tuple[str, Sequence[Any]]],
    append_item: Callable[[dict[str, Any]], None],
) -> None:
    """Turn rows after the header into items; short rows get null for missing cells."""
    headers: list[str] | None = None
    for where, values in rows:
        if headers is None:
            headers = _table_headers(name, where, values)
            continue
        if any(not _blank_cell(value) for value in values[len(headers) :]):
            used = max(index for index, value in enumerate(values, 1) if not _blank_cell(value))
            raise ValueError(
                f"{name} {where} has {used} values but the header row names {len(headers)} "
                "columns. Quote values that contain the delimiter, or add a header for the "
                "extra column."
            )
        append_item(
            {
                header: values[index] if index < len(values) else None
                for index, header in enumerate(headers)
            }
        )


def _csv_quote_error(name: str, first_line: int, last_line: int, exc: csv.Error) -> ValueError:
    """Explain a strict-mode quoting failure from the record's first physical line."""
    message = str(exc)
    if message.startswith("unexpected end of data"):
        return ValueError(
            f"{name} line {first_line}: a quoted value starts here and the file ends before "
            'its closing quote. Add the closing quote, or write each quote inside a value as "".'
        )
    if "expected after" in message:
        found = "" if last_line == first_line else f" (found on line {last_line})"
        return ValueError(
            f"{name} line {first_line}: text follows a closing quote{found}. A quoted value "
            'must end at the separator or the line end; write each quote inside it as "".'
        )
    return ValueError(f"{name} line {first_line}: {message}.")


def _csv_rows(name: str, text: str, delimiter: str) -> Iterator[tuple[str, list[str]]]:
    """Yield each record with its first physical line; malformed quotes raise ValueError."""
    with io.StringIO(text, newline="") as stream:
        # strict: the default reader keeps an unclosed quote's text up to end of file
        # and glues text after a closing quote onto the value instead of failing.
        reader = csv.reader(stream, delimiter=delimiter, strict=True)
        previous_line = 0
        while True:
            try:
                values = next(reader)
            except StopIteration:
                return
            except csv.Error as exc:
                raise _csv_quote_error(name, previous_line + 1, reader.line_num, exc) from None
            first_line, previous_line = previous_line + 1, reader.line_num
            if values:
                yield f"line {first_line}", values


def _tabular_loop_items(path: Path, context: RuntimeContext) -> list[dict[str, Any]]:
    if path.stat().st_size > context.max_file_read_bytes:
        raise ValueError("Loop tabular source exceeds the per-file read limit.")
    items: list[dict[str, Any]] = []
    aggregate_bytes = 0

    def append_item(item: dict[str, Any]) -> None:
        nonlocal aggregate_bytes
        if len(items) >= DEFAULT_RESOURCE_LIMITS.max_fanout_items:
            raise ValueError("Loop tabular source exceeds the fan-out item limit.")
        row_bytes = len(json.dumps(item, default=str).encode("utf-8"))
        if row_bytes > context.max_file_read_bytes:
            raise ValueError("Loop tabular row exceeds the per-file read limit.")
        aggregate_bytes += row_bytes
        if aggregate_bytes > DEFAULT_RESOURCE_LIMITS.max_aggregate_read_bytes:
            raise ValueError("Loop tabular content exceeds the aggregate read limit.")
        items.append(item)

    suffix = path.suffix.lower()
    if suffix == ".jsonl":
        text = _tabular_text(path, context).replace("\r\n", "\n").replace("\r", "\n")
        for number, line in enumerate(text.split("\n"), 1):
            if line.strip():
                if len(items) >= DEFAULT_RESOURCE_LIMITS.max_fanout_items:
                    raise ValueError("Loop tabular source exceeds the fan-out item limit.")
                try:
                    value = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ValueError(
                        f"{path.name} line {number} is not valid JSON: {exc.msg} "
                        f"(column {exc.colno})."
                    ) from None
                if not isinstance(value, dict):
                    kind = "null" if value is None else _JSON_KINDS.get(type(value), "a number")
                    raise ValueError(
                        f"{path.name} line {number} is {kind}; each line must be a JSON "
                        'object such as {"name": "Bo"}.'
                    )
                append_item(value)
    elif suffix in {".csv", ".tsv"}:
        text = _tabular_text(path, context)
        rows = _csv_rows(path.name, text, _csv_delimiter(path, text))
        _table_items(path.name, rows, append_item)
    elif suffix == ".xlsx":
        from gofer.utils.xlsx import open_xlsx_rows

        try:
            xlsx_rows = open_xlsx_rows(path, max_file_bytes=context.max_file_read_bytes)
        except ImportError as exc:
            raise ValueError("Loop .xlsx sources require the xlsx optional dependency.") from exc
        with xlsx_rows:
            numbered = ((f"row {number}", values) for number, values in enumerate(xlsx_rows, 1))
            _table_items(path.name, numbered, append_item)
    else:
        raise ValueError("Loop tabular sources support .jsonl, .csv, .tsv, and .xlsx files.")
    return items


async def _loop_handler(
    node: Mapping[str, Any], context: RuntimeContext, bindings: ResolvedBindings
) -> HandlerResult:
    del bindings
    source = node["configuration"]["source"]
    source_type = source["type"]
    items: list[dict[str, Any]]
    aggregate_bytes = 0

    def read_content(path: Path, label: str, hint: str) -> str:
        nonlocal aggregate_bytes
        if aggregate_bytes + path.stat().st_size > DEFAULT_RESOURCE_LIMITS.max_aggregate_read_bytes:
            raise ValueError("Loop content exceeds the aggregate read limit.")
        data = read_bytes_limited(
            path,
            max_bytes=min(
                context.max_file_read_bytes,
                DEFAULT_RESOURCE_LIMITS.max_aggregate_read_bytes - aggregate_bytes,
            ),
        )
        aggregate_bytes += len(data)
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            raise ValueError(
                f"{label} is not UTF-8 text, so include-content can't read it. {hint}"
            ) from None
        return text.replace("\r\n", "\n").replace("\r", "\n")

    if source_type == "count":
        if source["count"] > DEFAULT_RESOURCE_LIMITS.max_fanout_items:
            raise ValueError("Loop count exceeds the fan-out item limit.")
        items = [{"index": index} for index in range(source["count"])]
    elif source_type == "tabular":
        items = _tabular_loop_items(project_path(context.project_root, source["path"]), context)
    elif source_type == "directory":
        root = project_path(context.project_root, source["path"])
        # Path.glob can silently return no matches for a missing/unreadable root.
        # Open it first so OS failures remain errors, while an empty directory succeeds.
        with os.scandir(root):
            pass
        items = []
        paths: list[Path] = []
        for scanned, path in enumerate(root.glob(source["glob"]), 1):
            if scanned > DEFAULT_RESOURCE_LIMITS.max_files_scanned:
                raise ValueError("Loop directory source exceeds the scanned path limit.")
            if path.is_file():
                if len(paths) >= DEFAULT_RESOURCE_LIMITS.max_fanout_items:
                    raise ValueError("Loop directory source exceeds the fan-out item limit.")
                paths.append(path)
        for path in sorted(paths):
            item: dict[str, Any] = {
                "path": str(path),
                "name": path.name,
                "directory": str(path.parent),
            }
            if source["include_content"]:
                item["file_content"] = read_content(
                    path,
                    path.relative_to(root).as_posix(),
                    f"Narrow glob (now {source['glob']!r}) to match only text files, "
                    "such as '*.md'.",
                )
            items.append(item)
    elif source_type == "trigger-events":
        if len(context.trigger_events) > DEFAULT_RESOURCE_LIMITS.max_fanout_items:
            raise ValueError("Loop trigger events exceed the fan-out item limit.")
        items = []
        for index, value in enumerate(context.trigger_events):
            item = dict(value)
            item.setdefault("index", index)
            item.setdefault("event_json", json.dumps(value, sort_keys=True))
            event_path = item.get("path")
            if source["include_content"] and isinstance(event_path, str):
                path = project_path(context.project_root, event_path)
                if path.is_file():
                    item["file_content"] = read_content(
                        path, event_path, "Turn off include-content or send only text files."
                    )
            items.append(item)
    elif source_type == "infinite":
        items = []
    else:
        raise ValueError(f"Unsupported loop source type: {source_type}")
    return HandlerResult(
        True,
        {
            "items": items,
            "infinite": source_type == "infinite",
            "max_concurrency": source["max_concurrency"],
            "fail_fast": source["fail_fast"],
        },
    )


async def _break_handler(
    node: Mapping[str, Any], context: RuntimeContext, bindings: ResolvedBindings
) -> HandlerResult:
    del context, bindings
    return HandlerResult(
        True,
        {
            "loop": node["configuration"]["loop"],
            "message": node["configuration"]["message"],
        },
    )


def _optional_string(value: Any, *, keep_empty: bool = False) -> str | None:
    if value is None:
        return None
    converted = str(value)
    return converted if converted or keep_empty else None


def _duration_seconds(value: str, *, allow_zero: bool = False) -> float:
    match = re.fullmatch(r"(0|[1-9][0-9]*)(ms|s|m|h|d)", value)
    if match is None or (match.group(1) == "0" and not allow_zero):
        raise ValueError(f"Invalid duration: {value!r}")
    factors = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0, "d": 86400.0}
    return int(match.group(1)) * factors[match.group(2)]


def _request_headers(values: Mapping[Any, Any]) -> dict[str, str]:
    """Request headers with names compared case-insensitively, the last spelling winning.

    Rattish lowercases block-map keys, so Content-Type can arrive as content-type.
    """
    headers: dict[str, str] = {}
    for key, value in values.items():
        name = str(key)
        for existing in [known for known in headers if known.lower() == name.lower()]:
            del headers[existing]
        headers[name] = str(value)
    return headers


def _response_mapping_path(path: str) -> str:
    """Lowercase the header name in an output-mapping path such as headers.Content-Type."""
    root, separator, rest = path.partition(".")
    if root != "headers" or not separator:
        return path
    name, dot, tail = rest.partition(".")
    return f"{root}.{name.lower()}{dot}{tail}"


def _dotted_value(value: Any, path: str) -> Any:
    current = value
    for part in path.split("."):
        if isinstance(current, list):
            current = current[int(part)]
        else:
            current = current[part]
    return current


def command_failure_message(
    label: str, returncode: int, stdout: str, stderr: str, *, stdout_tail: str = ""
) -> str:
    """Describe nonzero exits even when a command writes its diagnostics to stdout.

    Errors print last, so the end of stderr, or of stdout when stderr is empty, is kept.
    ``stdout_tail`` is the real end of a stdout that was cut at the output limit.
    """
    if stderr.strip():
        return stderr.strip()[-FAILURE_DETAIL_CHARS:]
    detail = stdout.strip()
    found = ""
    try:
        payload = json.loads(detail)
    except (ValueError, TypeError):
        pass
    else:

        def first_error(value: Any) -> str:
            if isinstance(value, dict):
                for key in ("error", "message", "failures", "reports"):
                    found = first_error(value.get(key))
                    if found:
                        return found
            elif isinstance(value, list):
                for item in value:
                    found = first_error(item)
                    if found:
                        return found
            elif isinstance(value, str):
                return value.strip()
            return ""

        found = first_error(payload)
    if found:
        detail = found[:FAILURE_DETAIL_CHARS]
    else:
        detail = (stdout_tail.strip() or detail)[-FAILURE_DETAIL_CHARS:]
    prefix = f"{label} exited with status {returncode}."
    return prefix + (" " + detail if detail else "")


# How much of a failed command's output its failure reason quotes.
FAILURE_DETAIL_CHARS = 8192


def _command_output(captured: CapturedOutput, **extra: Any) -> dict[str, Any]:
    return {
        "stdout": captured.stdout,
        "stderr": captured.stderr,
        "exit_code": captured.returncode,
        **extra,
        "truncated": captured.truncated,
    }


def _truncation_notices(
    node: Mapping[str, Any], captured: CapturedOutput, limit: int
) -> tuple[Mapping[str, Any], ...]:
    """The run event saying a step's output passed the output limit."""
    streams = [
        name
        for name, cut in (
            ("stdout", captured.stdout_truncated),
            ("stderr", captured.stderr_truncated),
        )
        if cut
    ]
    if not streams:
        return ()
    kept = []
    if captured.stdout_truncated:
        kept.append(f"stdout kept its first {limit:,} bytes")
    if captured.stderr_truncated:
        kept.append("stderr kept its start and its last 64 KiB")
    return (
        {
            "type": "node_output_truncated",
            "message": (
                f"Step {node['id']!r} wrote more than the {limit:,}-byte output limit: "
                + " and ".join(kept)
                + ". The rest was not saved or passed on."
            ),
            "limit_bytes": limit,
            "streams": streams,
        },
    )


async def _bash_handler(
    node: Mapping[str, Any], context: RuntimeContext, bindings: ResolvedBindings
) -> HandlerResult:
    configuration = node["configuration"]
    # Like agent steps, command steps run in Raticode's memory-limited slice.
    environment = {**slice_environment(), **configuration["env"]}
    environment.update(bindings.environment)
    working_dir = configuration["working_dir"]
    cwd = (
        context.project_root
        if working_dir is None
        else project_path(context.project_root, working_dir)
    )
    timeout_ms = node["execution"]["timeout_ms"]
    limit = context.max_subprocess_output_bytes
    captured = await run_command_capture(
        shells.command_args(shells.configured_shell(configuration), configuration["command"]),
        cwd=cwd,
        env=environment,
        stdin=bindings.stdin,
        timeout=None if timeout_ms is None else timeout_ms / 1000,
        max_output_bytes=limit,
    )
    output = _command_output(captured)
    notices = _truncation_notices(node, captured, limit)
    if captured.returncode == 0:
        return HandlerResult(True, output, notices=notices)
    return HandlerResult(
        False,
        output,
        RuntimeErrorInfo(
            "command",
            "RATTISH_RUNTIME_COMMAND_FAILED",
            _captured_failure_message("Command", captured),
            {"exit_code": captured.returncode},
        ),
        notices=notices,
    )


def _captured_failure_message(label: str, captured: CapturedOutput) -> str:
    return command_failure_message(
        label,
        captured.returncode,
        captured.stdout,
        captured.stderr,
        stdout_tail=captured.stdout_tail,
    )


async def _read_file_handler(
    node: Mapping[str, Any], context: RuntimeContext, bindings: ResolvedBindings
) -> HandlerResult:
    _ = bindings
    configuration = node["configuration"]
    path = project_path(context.project_root, configuration["path"])
    content = read_text_limited(
        path,
        encoding=configuration["encoding"],
        errors=configuration["errors"],
        max_bytes=context.max_file_read_bytes,
    )
    return HandlerResult(
        True,
        {
            "content": content,
            "path": str(path),
            "file_name": path.name,
            "file_stem": path.stem,
            "file_extension": path.suffix,
            "directory": str(path.parent),
        },
    )


async def _file_handler(
    node: Mapping[str, Any], context: RuntimeContext, bindings: ResolvedBindings
) -> HandlerResult:
    _ = bindings
    path = project_path(context.project_root, node["configuration"]["path"])
    if not path.is_file():
        raise FileNotFoundError(path)
    return HandlerResult(
        True,
        {
            "path": str(path),
            "file_path": str(path),
            "file_name": path.name,
            "file_stem": path.stem,
            "file_extension": path.suffix,
            "parent_path": str(path.parent),
            "directory": str(path.parent),
        },
    )


async def _folder_handler(
    node: Mapping[str, Any], context: RuntimeContext, bindings: ResolvedBindings
) -> HandlerResult:
    _ = bindings
    path = project_path(context.project_root, node["configuration"]["path"])
    if not path.is_dir():
        raise NotADirectoryError(path)
    return HandlerResult(
        True,
        {
            "path": str(path),
            "folder_path": str(path),
            "folder_name": path.name,
            "parent_path": str(path.parent),
            "directory": str(path),
        },
    )


async def _open_resource_handler(
    node: Mapping[str, Any], context: RuntimeContext, bindings: ResolvedBindings
) -> HandlerResult:
    _ = bindings
    configuration = node["configuration"]
    target = configuration["target"].strip()
    resource_type = configuration["resource_type"]
    if resource_type == "auto":
        if "://" in target:
            resource_type = "url"
        else:
            candidate = project_path(context.project_root, target)
            resource_type = "folder" if candidate.is_dir() else "file"
    if resource_type in {"file", "folder"}:
        resolved = project_path(context.project_root, target)
        if resource_type == "file" and not resolved.is_file():
            raise FileNotFoundError(resolved)
        if resource_type == "folder" and not resolved.is_dir():
            raise NotADirectoryError(resolved)
        target = str(resolved)
    target = checked_open_target(target, resource_type)
    if sys.platform == "win32" and resource_type != "app":
        # Not ``cmd /c start``: cmd reads & and | in a templated target as more commands.
        os.startfile(target)  # type: ignore[attr-defined]
        return HandlerResult(True, {"target": target, "resource_type": resource_type})
    command = _open_resource_command(target, resource_type, configuration["args"])
    captured = await run_command_capture(
        command,
        max_output_bytes=context.max_subprocess_output_bytes,
    )
    if captured.returncode != 0:
        return HandlerResult(
            False,
            {"target": target, "resource_type": resource_type},
            RuntimeErrorInfo(
                "command",
                "RATTISH_RUNTIME_COMMAND_FAILED",
                _captured_failure_message("Resource opener", captured),
                {"exit_code": captured.returncode, "target": target},
            ),
        )
    return HandlerResult(True, {"target": target, "resource_type": resource_type})


async def _prompt_file_handler(
    node: Mapping[str, Any], context: RuntimeContext, bindings: ResolvedBindings
) -> HandlerResult:
    configuration = node["configuration"]
    if configuration["template_path"] is None:
        template = configuration["template"]
    else:
        template_path = project_path(context.project_root, configuration["template_path"])
        template = approved_files.read_text(
            template_path,
            role="prompt",
            encoding=configuration["encoding"],
            errors="strict",
            max_bytes=context.max_file_read_bytes,
        )
    variables: dict[str, Any] = dict(configuration["variables"])
    variables.update(bindings.local)
    rendered = render_prompt_template(template, variables)
    output_path = project_path(context.project_root, configuration["output_path"])
    if output_path.is_symlink():
        raise ValueError(f"Refusing to write through symlink: {output_path}")
    if output_path.exists() and not configuration["overwrite"]:
        raise FileExistsError(output_path)
    if not output_path.parent.exists():
        if not configuration["create_dirs"]:
            raise FileNotFoundError(output_path.parent)
        mkdir_without_links(output_path.parent)
    encoded = rendered.encode(configuration["encoding"])
    with atomic_binary_output(output_path, exclusive=not configuration["overwrite"]) as stream:
        stream.write(encoded)
    return HandlerResult(
        True,
        {
            "path": str(output_path),
            "content": rendered,
            "prompt": rendered,
            "inputs": variables,
        },
    )


async def _write_file_handler(
    node: Mapping[str, Any], context: RuntimeContext, bindings: ResolvedBindings
) -> HandlerResult:
    configuration = node["configuration"]
    path = project_path(context.project_root, configuration["path"])
    if path.is_symlink():
        raise ValueError(f"Refusing to write through symlink: {path}")
    existed = path.exists()
    if existed and path.is_dir():
        raise IsADirectoryError(path)
    if existed and not configuration["append"] and not configuration["overwrite"]:
        raise FileExistsError(path)
    if not path.parent.exists():
        if not configuration["create_dirs"]:
            raise FileNotFoundError(path.parent)
        mkdir_without_links(path.parent)
    content = (
        bindings.stdin.decode("utf-8") if bindings.stdin is not None else configuration["content"]
    )
    encoded = content.encode(configuration["encoding"])
    if configuration["append"]:
        flags = (
            os.O_WRONLY
            | os.O_APPEND
            | os.O_CREAT
            | getattr(os, "O_NONBLOCK", 0)
            | getattr(os, "O_NOFOLLOW", 0)
        )
        with os.fdopen(os.open(path, flags, 0o666), "ab") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise OSError(f"{path} is not an ordinary file")
            stream.write(encoded)
        action = "appended" if existed else "created"
    else:
        with atomic_binary_output(path, exclusive=not configuration["overwrite"]) as stream:
            stream.write(encoded)
        action = "replaced" if existed else "created"
    return HandlerResult(
        True,
        {
            "path": str(path),
            "action": action,
            "bytes_written": len(encoded),
            "characters_written": len(content),
        },
    )


async def _copy_file_handler(
    node: Mapping[str, Any], context: RuntimeContext, bindings: ResolvedBindings
) -> HandlerResult:
    _ = bindings
    return _copy_or_move(node, context, move=False)


async def _move_file_handler(
    node: Mapping[str, Any], context: RuntimeContext, bindings: ResolvedBindings
) -> HandlerResult:
    _ = bindings
    return _copy_or_move(node, context, move=True)


def _copy_or_move(node: Mapping[str, Any], context: RuntimeContext, *, move: bool) -> HandlerResult:
    configuration = node["configuration"]
    source = project_path(context.project_root, configuration["source_path"])
    destination = project_path(context.project_root, configuration["destination_path"])
    kind = path_kind(source)
    if kind == "missing":
        raise FileNotFoundError(source)
    if source == destination:
        raise ValueError("Source and destination must be different.")
    if source.is_relative_to(destination):
        raise ValueError("Destination cannot contain the source.")
    if kind == "directory" and destination.is_relative_to(source):
        raise ValueError("A directory cannot be copied or moved inside itself.")
    if destination.exists() or destination.is_symlink():
        if not configuration["overwrite"]:
            raise FileExistsError(destination)
        _remove_path(destination, recursive=True)
    if not destination.parent.exists():
        if not configuration["create_dirs"]:
            raise FileNotFoundError(destination.parent)
        destination.parent.mkdir(parents=True)
    if move:
        shutil.move(str(source), str(destination))
    elif kind == "symlink":
        destination.symlink_to(os.readlink(source), target_is_directory=source.is_dir())
    elif kind == "directory":
        shutil.copytree(source, destination, symlinks=True)
    else:
        shutil.copy2(source, destination, follow_symlinks=False)
    return HandlerResult(True, _transfer_output(source, destination, kind))


async def _delete_file_handler(
    node: Mapping[str, Any], context: RuntimeContext, bindings: ResolvedBindings
) -> HandlerResult:
    _ = bindings
    configuration = node["configuration"]
    path = project_path(context.project_root, configuration["path"])
    kind = path_kind(path)
    if kind == "missing":
        if not configuration["missing_ok"]:
            raise FileNotFoundError(path)
        return HandlerResult(
            True,
            {
                "path": str(path),
                "path_kind": "missing",
                "disposition": "missing",
                "trash_path": None,
            },
        )
    if kind == "directory" and not configuration["recursive"] and not configuration["use_trash"]:
        raise IsADirectoryError(f"recursive: true is required to permanently delete {path}")
    trash_path = None
    if configuration["use_trash"]:
        context.trash_root.mkdir(parents=True, exist_ok=True)
        trash_path = context.trash_root / f"{path.name}-{uuid.uuid4().hex}"
        shutil.move(str(path), str(trash_path))
        disposition = "trashed"
    else:
        _remove_path(path, recursive=configuration["recursive"])
        disposition = "deleted"
    return HandlerResult(
        True,
        {
            "path": str(path),
            "path_kind": kind,
            "disposition": disposition,
            "trash_path": str(trash_path) if trash_path is not None else None,
        },
    )


def _remove_path(path: Path, *, recursive: bool) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif recursive:
        shutil.rmtree(path)
    else:
        path.rmdir()


def _transfer_output(source: Path, destination: Path, kind: str) -> dict[str, Any]:
    return {
        "source_path": str(source),
        "destination_path": str(destination),
        "source_name": source.name,
        "destination_name": destination.name,
        "destination_directory": str(destination.parent),
        "path_kind": kind,
    }


async def _python_script_handler(
    node: Mapping[str, Any], context: RuntimeContext, bindings: ResolvedBindings
) -> HandlerResult:
    return await _script_handler("python", node, context, bindings)


async def _shell_script_handler(
    node: Mapping[str, Any], context: RuntimeContext, bindings: ResolvedBindings
) -> HandlerResult:
    return await _script_handler(
        shells.configured_shell(node["configuration"]), node, context, bindings
    )


async def _script_handler(
    interpreter: str,
    node: Mapping[str, Any],
    context: RuntimeContext,
    bindings: ResolvedBindings,
) -> HandlerResult:
    configuration = node["configuration"]
    script_path = project_path(context.project_root, configuration["script_path"])
    # Like agent steps, command steps run in Raticode's memory-limited slice.
    environment = {**slice_environment(), **configuration["env"]}
    environment.update(bindings.environment)
    timeout_ms = node["execution"]["timeout_ms"]
    # A triggered run that needs approval checks the script first (``approved_files``).
    if interpreter == "python":
        run_path = approved_files.script_to_run(script_path, "python")
        argv = ["python", str(run_path), *configuration["args"]]
    else:
        # ``interpreter`` is the shell-script's shell choice: auto, bash or powershell.
        run_path = approved_files.script_to_run(script_path, shells.script_reader(interpreter))
        argv = shells.script_args(interpreter, str(run_path), configuration["args"])
    limit = context.max_subprocess_output_bytes
    captured = await run_command_capture(
        argv,
        cwd=context.project_root,
        env=environment,
        stdin=bindings.stdin,
        timeout=None if timeout_ms is None else timeout_ms / 1000,
        max_output_bytes=limit,
    )
    output = _command_output(captured, script_path=str(script_path))
    notices = _truncation_notices(node, captured, limit)
    if captured.returncode == 0:
        return HandlerResult(True, output, notices=notices)
    return HandlerResult(
        False,
        output,
        RuntimeErrorInfo(
            "command",
            "RATTISH_RUNTIME_COMMAND_FAILED",
            _captured_failure_message("Script", captured),
            {"exit_code": captured.returncode, "script_path": str(script_path)},
        ),
        notices=notices,
    )


def _find_node(ir: Mapping[str, Any], node_id: str) -> Mapping[str, Any]:
    for node in ir["nodes"]:
        if node["id"] == node_id:
            return cast(Mapping[str, Any], node)
    raise KeyError(f"IR has no node {node_id!r}")


def _secret_value(name: str) -> str | None:
    """``secret["NAME"]``: the saved workflow secret, then the secrets folder file, then
    the environment variable."""
    from gofer.rattish.workflow_secrets import workflow_secret_value

    return workflow_secret_value(name, _SECRET_DATA_DIR.get())


def _missing_secret_name(binding: Mapping[str, Any]) -> str | None:
    source = binding["source"]
    if source["kind"] != "reference" or source["reference"]["root"] != "secret":
        return None
    name = str(source["reference"]["symbol"])
    return None if _secret_value(name) is not None else name


def _resolve_bindings(node: Mapping[str, Any], context: RuntimeContext) -> ResolvedBindings:
    token = _SECRET_DATA_DIR.set(context.data_dir)
    try:
        return _resolve_bindings_in(node, context)
    finally:
        _SECRET_DATA_DIR.reset(token)


def _resolve_bindings_in(node: Mapping[str, Any], context: RuntimeContext) -> ResolvedBindings:
    local: dict[str, Any] = {}
    environment: dict[str, str] = {}
    workflow_inputs: dict[str, Any] = {}
    stdin: bytes | None = None
    sensitive_values: list[str] = []
    for binding in node["bindings"]:
        try:
            value = _binding_value(
                binding,
                context.workflow_inputs,
                context.trigger_events,
                context.node_outputs,
                context.node_statuses,
                context.node_errors,
            )
        except PredicateTypeMismatchError as exc:
            raise BindingExpressionTypeError(str(binding["name"]), exc) from exc
        except (KeyError, IndexError, TypeError) as exc:
            missing = _missing_secret_name(binding)
            if missing is not None:
                from gofer.rattish.workflow_secrets import not_found_message

                raise ValueError(
                    f"Binding {binding['name']!r} can't start. {not_found_message(missing)}"
                ) from exc
            miss = (
                describe_miss(
                    binding["source"]["reference"],
                    workflow_inputs=context.workflow_inputs,
                    trigger_events=context.trigger_events,
                    node_outputs=context.node_outputs,
                    node_statuses=context.node_statuses,
                    node_errors=context.node_errors,
                )
                if binding["source"]["kind"] == "reference"
                else None
            )
            if miss is None:
                raise ValueError(
                    f"Binding {binding['name']!r} could not resolve its source."
                ) from exc
            raise BindingSourceMissingError(miss.message(binding["name"]), miss.details()) from exc
        delivery = binding["delivery"]
        source = binding["source"]
        local[binding["name"]] = value
        if _source_uses_secret(source) and isinstance(value, str) and value:
            sensitive_values.append(value)
        for name in _password_inputs_read(source, context.password_inputs):
            # Raticode never saves a password input, so it is treated like a secret.
            sensitive_values.extend(_text_leaves(context.workflow_inputs.get(name)))
        if context.inherited_sensitive_values:
            # A parent's secret reaches a child as a plain input, so look for it in the text.
            texts = _text_leaves(value)
            sensitive_values.extend(
                secret
                for secret in context.inherited_sensitive_values
                if secret and any(secret in text for text in texts)
            )
        if delivery["kind"] == "environment":
            environment[delivery["name"]] = _environment_value(value)
        elif delivery["kind"] == "stdin":
            if not isinstance(value, str):
                raise UnsupportedRattishRuntimeError(
                    f"Binding {binding['name']!r} delivered to stdin is not text."
                )
            stdin = value.encode("utf-8")
        elif delivery["kind"] in {"local_binding", "workflow_input"}:
            local[delivery["name"]] = value
            if delivery["kind"] == "workflow_input":
                workflow_inputs[delivery["name"]] = value
        else:
            raise UnsupportedRattishRuntimeError(
                f"Binding delivery {delivery['kind']!r} is not implemented."
            )
    return ResolvedBindings(
        local=local,
        environment=environment,
        stdin=stdin,
        workflow_inputs=workflow_inputs,
        sensitive_values=tuple(dict.fromkeys(sensitive_values)),
    )


def _redact_sensitive(value: Any, sensitive_values: tuple[str, ...]) -> Any:
    return redact_value(value, sensitive_forms(sensitive_values))


def _redact_runtime_error(
    error: RuntimeErrorInfo | None, sensitive_values: tuple[str, ...]
) -> RuntimeErrorInfo | None:
    if error is None:
        return None
    details = _redact_sensitive(error.details, sensitive_values)
    assert isinstance(details, dict)
    message = _redact_sensitive(error.message, sensitive_values)
    assert isinstance(message, str)
    return RuntimeErrorInfo(error.kind, error.code, message, details)


def _binding_value(
    binding: Mapping[str, Any],
    workflow_inputs: Mapping[str, Any],
    trigger_events: tuple[Mapping[str, Any], ...],
    node_outputs: Mapping[str, Any],
    node_statuses: Mapping[str, str],
    node_errors: Mapping[str, Mapping[str, Any]],
) -> Any:
    source = binding["source"]
    if source["kind"] == "literal":
        return source["value"]
    if source["kind"] == "expression":
        return _evaluate_predicate(
            source["expression"],
            NodeExecutionResult("", "success", None),
            workflow_inputs,
            trigger_events,
            node_outputs,
            node_statuses,
            node_errors,
        )

    reference = source["reference"]
    try:
        if reference["root"] == "input":
            value = workflow_inputs[reference["symbol"]]
        elif reference["root"] == "trigger" and reference["symbol"] == "events":
            value = list(trigger_events)
        elif reference["root"] == "secret":
            value = _secret_value(str(reference["symbol"]))
            if value is None:
                raise KeyError(reference["symbol"])
        elif reference["root"] == "node":
            if reference["channel"] == "output":
                value = node_outputs[reference["symbol"]]
            elif reference["channel"] == "status":
                value = node_statuses[reference["symbol"]]
            elif reference["channel"] == "error":
                value = node_errors[reference["symbol"]]
            else:
                raise UnsupportedRattishRuntimeError(
                    f"Node reference channel {reference['channel']!r} is not implemented."
                )
        else:
            raise UnsupportedRattishRuntimeError(
                f"Reference root/channel {reference['root']!r}/{reference['channel']!r} "
                "is not implemented."
            )
        for selector in reference["path"]:
            value = value[selector["value"]]
        return value
    except (KeyError, IndexError, TypeError):
        default = binding["default"]
        if default["present"]:
            return default["value"]
        if reference["optional"]:
            return None
        raise


def _source_references(source: Mapping[str, Any]) -> Iterator[Mapping[str, Any]]:
    """Each reference a binding source reads, inside an expression too."""
    if source["kind"] == "reference":
        yield source["reference"]
        return
    if source["kind"] != "expression":
        return

    def visit(expression: Mapping[str, Any]) -> Iterator[Mapping[str, Any]]:
        kind = expression["kind"]
        if kind == "logical":
            yield from visit(expression["left"])
            yield from visit(expression["right"])
        elif kind == "not":
            yield from visit(expression["operand"])
        elif kind in {"exists", "null_test", "reference"}:
            yield expression["reference"]
        elif kind == "comparison":
            for operand in (expression["left"], expression["right"]):
                if operand["kind"] == "reference":
                    yield operand["reference"]

    yield from visit(source["expression"])


def _source_uses_secret(source: Mapping[str, Any]) -> bool:
    return any(reference["root"] == "secret" for reference in _source_references(source))


def _password_inputs_read(source: Mapping[str, Any], password_inputs: frozenset[str]) -> set[str]:
    if not password_inputs:
        return set()
    return {
        str(reference["symbol"])
        for reference in _source_references(source)
        if reference["root"] == "input" and reference["symbol"] in password_inputs
    }


def _text_leaves(value: Any, depth: int = 0) -> list[str]:
    """The non-empty strings in a JSON value, such as an object input with a password part."""
    if isinstance(value, str):
        return [value] if value else []
    if depth > 32:
        return []
    if isinstance(value, Mapping):
        return [text for item in value.values() for text in _text_leaves(item, depth + 1)]
    if isinstance(value, list):
        return [text for item in value for text in _text_leaves(item, depth + 1)]
    return []


def _render_configuration(
    value: Any,
    bindings: Mapping[str, Any],
    *,
    skip: set[str] | None = None,
    field_name: str = "",
) -> Any:
    if field_name and field_name in (skip or set()):
        return value
    if isinstance(value, str):
        if "{{" not in value and "}}" not in value:
            return value
        return render_template_value(value, bindings)
    if isinstance(value, list):
        return [_render_configuration(item, bindings, skip=skip) for item in value]
    if isinstance(value, Mapping):
        return {
            str(name): _render_configuration(item, bindings, skip=skip, field_name=str(name))
            for name, item in value.items()
        }
    return value


def _binding_or_configuration(
    bindings: ResolvedBindings,
    configuration: Mapping[str, Any],
    binding_name: str,
    configuration_name: str | None = None,
) -> Any:
    if binding_name in bindings.local:
        return bindings.local[binding_name]
    return configuration[configuration_name or binding_name.replace("-", "_")]


_MISSING = object()


def _prepare_workflow_inputs(ir: Mapping[str, Any], supplied: Mapping[str, Any]) -> dict[str, Any]:
    declarations = {item["name"]: item for item in ir["workflow"]["inputs"]}
    unknown = sorted(set(supplied) - set(declarations))
    if unknown:
        raise InvalidRattishWorkflowInputError(f"Unknown workflow input(s): {', '.join(unknown)}.")
    prepared = dict(supplied)
    for name, declaration in declarations.items():
        if name not in prepared:
            default = declaration["default"]
            if default["present"]:
                prepared[name] = default["value"]
            elif declaration["required"]:
                raise InvalidRattishWorkflowInputError(
                    f"Required workflow input {name!r} was not supplied."
                )
            else:
                continue
        try:
            error = next(
                Draft202012Validator(declaration["schema"], registry=Registry()).iter_errors(
                    prepared[name]
                ),
                None,
            )
        except (Unresolvable, RecursionError):
            raise InvalidRattishWorkflowInputError(
                f"Workflow input {name!r} schema cannot be resolved locally or is recursive."
            ) from None
        if error is not None:
            if _schema_is_password(declaration["schema"]):
                # The message quotes the value, which mustn't appear for a password.
                raise InvalidRattishWorkflowInputError(
                    f"Workflow input {name!r} is invalid: it fails the schema's "
                    f"{error.validator!r} rule."
                )
            raise InvalidRattishWorkflowInputError(
                f"Workflow input {name!r} is invalid: {error.message}"
            )
    return prepared


def _evaluate_predicate(
    predicate: Mapping[str, Any],
    current_result: NodeExecutionResult,
    workflow_inputs: Mapping[str, Any],
    trigger_events: tuple[Mapping[str, Any], ...],
    node_outputs: Mapping[str, Any],
    node_statuses: Mapping[str, str],
    node_errors: Mapping[str, Mapping[str, Any]],
) -> bool:
    kind = predicate["kind"]
    if kind == "logical":
        left = _evaluate_predicate(
            predicate["left"],
            current_result,
            workflow_inputs,
            trigger_events,
            node_outputs,
            node_statuses,
            node_errors,
        )
        if predicate["operator"] == "and" and not left:
            return False
        if predicate["operator"] == "or" and left:
            return True
        return _evaluate_predicate(
            predicate["right"],
            current_result,
            workflow_inputs,
            trigger_events,
            node_outputs,
            node_statuses,
            node_errors,
        )
    if kind == "not":
        return not _evaluate_predicate(
            predicate["operand"],
            current_result,
            workflow_inputs,
            trigger_events,
            node_outputs,
            node_statuses,
            node_errors,
        )
    if kind == "status":
        status_value = str(predicate["value"])
        return (status_value == "succeeded") == (current_result.outcome == "success")
    if kind in {"exists", "null_test", "reference"}:
        value = _reference_value(
            predicate["reference"],
            workflow_inputs,
            trigger_events,
            node_outputs,
            node_statuses,
            node_errors,
        )
        if kind == "exists":
            return value is not _MISSING
        if kind == "null_test":
            is_null = value is not _MISSING and value is None
            return is_null if predicate["operator"] == "is_null" else not is_null
        return value is not _MISSING and bool(value)
    if kind == "comparison":
        left = _operand_value(
            predicate["left"],
            workflow_inputs,
            trigger_events,
            node_outputs,
            node_statuses,
            node_errors,
        )
        right = _operand_value(
            predicate["right"],
            workflow_inputs,
            trigger_events,
            node_outputs,
            node_statuses,
            node_errors,
        )
        if left is _MISSING or right is _MISSING:
            return False
        return _compare_json(str(predicate["operator"]), left, right)
    raise UnsupportedRattishRuntimeError(f"Predicate kind {kind!r} is not implemented.")


def _compare_json(operator: str, left: Any, right: Any) -> bool:
    """Apply a comparison operator by JSON types, never Python's coercions.

    == and != never match across types (true isn't 1). Ordering, contains and matches on a
    null give false; on other types that don't fit they raise PredicateTypeMismatchError.
    """
    if operator == "==":
        return json_equal(left, right)
    if operator == "!=":
        return not json_equal(left, right)
    left_type, right_type = json_type(left), json_type(right)
    if operator == "contains" and left_type == "array":
        return any(json_equal(item, right) for item in left)
    if "null" in {left_type, right_type}:
        return False
    if operator in {"<", "<=", ">", ">="}:
        numbers = left_type in NUMBER_TYPES and right_type in NUMBER_TYPES
        if numbers or left_type == right_type == "string":
            return bool(_ORDERINGS[operator](left, right))
    elif operator == "contains":
        if left_type in {"string", "object"} and right_type == "string":
            return right in left
    elif operator == "matches":
        if left_type == right_type == "string":
            try:
                return re.search(right, left) is not None
            except re.error:
                return False
    else:
        raise UnsupportedRattishRuntimeError(f"Predicate operator {operator!r} is not implemented.")
    raise PredicateTypeMismatchError(operator, left_type, right_type)


def _predicate_uses_output(predicate: Mapping[str, Any]) -> bool:
    kind = predicate["kind"]
    if kind == "logical":
        return _predicate_uses_output(predicate["left"]) or _predicate_uses_output(
            predicate["right"]
        )
    if kind == "not":
        return _predicate_uses_output(predicate["operand"])
    if kind in {"exists", "null_test", "reference"}:
        reference = predicate["reference"]
        return bool(reference["root"] == "node" and reference["channel"] == "output")
    if kind == "comparison":
        return any(
            operand["kind"] == "reference"
            and operand["reference"]["root"] == "node"
            and operand["reference"]["channel"] == "output"
            for operand in (predicate["left"], predicate["right"])
        )
    return False


def _operand_value(
    operand: Mapping[str, Any],
    workflow_inputs: Mapping[str, Any],
    trigger_events: tuple[Mapping[str, Any], ...],
    node_outputs: Mapping[str, Any],
    node_statuses: Mapping[str, str],
    node_errors: Mapping[str, Mapping[str, Any]],
) -> Any:
    if operand["kind"] == "literal":
        return operand["value"]
    return _reference_value(
        operand["reference"],
        workflow_inputs,
        trigger_events,
        node_outputs,
        node_statuses,
        node_errors,
    )


def _reference_value(
    reference: Mapping[str, Any],
    workflow_inputs: Mapping[str, Any],
    trigger_events: tuple[Mapping[str, Any], ...],
    node_outputs: Mapping[str, Any],
    node_statuses: Mapping[str, str],
    node_errors: Mapping[str, Mapping[str, Any]],
) -> Any:
    root = reference["root"]
    symbol = reference["symbol"]
    if root == "input":
        value: Any = workflow_inputs.get(symbol, _MISSING)
    elif root == "trigger" and symbol == "events":
        value = list(trigger_events)
    elif root == "secret":
        found = _secret_value(str(symbol))
        value = _MISSING if found is None else found
    elif root == "node" and reference["channel"] == "output":
        value = node_outputs.get(symbol, _MISSING)
    elif root == "node" and reference["channel"] == "status":
        value = node_statuses.get(symbol, _MISSING)
    elif root == "node" and reference["channel"] == "error":
        value = node_errors.get(symbol, _MISSING)
    else:
        return _MISSING
    for selector in reference["path"]:
        if value is _MISSING:
            break
        try:
            value = value[selector["value"]]
        except (KeyError, IndexError, TypeError):
            return _MISSING
    return value


def _error_document(error: RuntimeErrorInfo) -> dict[str, Any]:
    return {
        "kind": error.kind,
        "code": error.code,
        "message": error.message,
        "details": error.details,
    }


def _environment_value(value: Any) -> str:
    if isinstance(value, str):
        return value
    return canonical_json_bytes(value).decode("utf-8")


def _open_resource_command(target: str, resource_type: str, args: list[str]) -> list[str]:
    if resource_type == "app":
        return [target, *args]
    if sys.platform == "darwin":
        return ["open", target]
    return ["xdg-open", target]


DEFAULT_NODE_HANDLERS = NodeHandlerRegistry(
    {
        "raticode.agent": _agent_handler,
        "raticode.approval_gate": _approval_gate_handler,
        "raticode.bash_command": _bash_handler,
        "raticode.break": _break_handler,
        "raticode.common_llm_task": _common_llm_task_handler,
        "raticode.python_script": _python_script_handler,
        "raticode.read_file": _read_file_handler,
        "raticode.read_web_page": _read_web_page_handler,
        "raticode.mcp_tool": _mcp_tool_handler,
        "raticode.rem_prompt": _rem_prompt_handler,
        "raticode.rem_task": _rem_task_handler,
        "raticode.file": _file_handler,
        "raticode.folder": _folder_handler,
        "raticode.http_request": _http_request_handler,
        "raticode.jev": _jev_handler,
        "raticode.local_search": _local_search_handler,
        "raticode.local_vectorize": _local_vectorize_handler,
        "raticode.loop": _loop_handler,
        "raticode.notification": _notification_handler,
        "raticode.open_resource": _open_resource_handler,
        "raticode.prompt_file": _prompt_file_handler,
        "raticode.shell_script": _shell_script_handler,
        "raticode.write_file": _write_file_handler,
        "raticode.copy_file": _copy_file_handler,
        "raticode.move_file": _move_file_handler,
        "raticode.delete_file": _delete_file_handler,
        "raticode.workflow": _workflow_handler,
    }
)
