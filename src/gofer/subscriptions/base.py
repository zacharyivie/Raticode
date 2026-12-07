from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from contextlib import aclosing
from pathlib import Path
from typing import Any

from gofer.core.agent import AgentResult
from gofer.core.provider_groups import ALL_CLI_PROVIDERS
from gofer.core.provider_groups import UNSANDBOXED_CLI_PROVIDERS as UNSANDBOXED_CLI_PROVIDERS
from gofer.core.provider_profiles import ResolvedProviderSettings
from gofer.core.resources import DEFAULT_RESOURCE_LIMITS
from gofer.core.thoughts import summarize_thought
from gofer.core.usage_context import LiveCall
from gofer.subscriptions.usage import track_invocation
from gofer.utils.process import env_with_executable_on_path, stream_subprocess
from gofer.utils.protocol import ProtocolLines, ProtocolRecordLimitError, retained_text
from gofer.utils.terminal_text import plain_terminal_text

# Records that end a provider's turn: Claude Code's result and Codex's turn events.
TERMINAL_RECORDS = frozenset({"result", "turn.completed", "turn.failed"})


class Subscription(ABC):
    # Tool-free calls must receive the evidence directly, without reading a prompt file.
    prompt_via_stdin = False

    @track_invocation
    async def execute(
        self,
        prompt: str,
        working_dir: Path,
        tools: list[str],
        mcp_servers: list[str],
        env: dict[str, str],
        timeout: float | None = None,
        cancel_event: threading.Event | None = None,
        extra_paths: list[Path] | None = None,
        max_output_bytes: int | None = None,
        on_thought: Callable[[str], None] | None = None,
        provider_settings: ResolvedProviderSettings | None = None,
    ) -> AgentResult:
        start = time.monotonic()
        stdout_chunks: list[str] = []
        stderr_chunks: list[str] = []
        thought_chunks: list[str] = []
        returncode = 1
        protocol = ProtocolLines()
        final_message: str | None = None
        protocol_usage: dict[str, object] = {}
        protocol_error: str | None = None
        provider_error: str | None = None
        local_limit_error = False
        # Inside a workflow run, usage reported mid-turn counts toward the run's limits,
        # and the run can stop this call through the event it watches.
        live = LiveCall(
            str(getattr(self, "provider", type(self).__name__)),
            provider_settings.model if provider_settings else None,
            cancel_event,
        )
        live_state: dict[str, Any] = {}

        def observe_line(line: str) -> None:
            nonlocal final_message, protocol_error, provider_error
            payloads = _json_payloads(line)
            if not payloads:
                if line.lstrip().startswith(("{", "[")):
                    protocol_error = "Provider emitted malformed JSON output"
                return
            if live.observer is not None:
                for payload in payloads:
                    live_usage = self._live_usage(payload, live_state)
                    if live_usage:
                        live.report(live_usage)
            for payload in payloads:
                if payload.get("type") in {"error", "turn.failed"} or payload.get("is_error"):
                    error = payload.get("error")
                    if isinstance(error, dict):
                        error = error.get("message")
                    # Codex error records carry their text in message.
                    message = payload.get("message")
                    provider_error = str(
                        error
                        or (message if isinstance(message, str) else None)
                        or payload.get("result")
                        or "Provider reported a failed response"
                    )
                elif payload.get("type") in TERMINAL_RECORDS:
                    # A turn's own outcome replaces an earlier error, such as Codex's
                    # "Reconnecting... 1/5" before a call it retried and completed.
                    provider_error = None
            candidate, metadata = self._parse_provider_output(line, "")
            if any(payload.get("type") in TERMINAL_RECORDS for payload in payloads):
                # The turn's own totals replace the per-message usage seen before them,
                # which counted as partial only because the turn hadn't ended yet.
                protocol_usage.pop("partial", None)
            protocol_usage.update(metadata)
            if candidate != line:
                final_message = retained_text(candidate)

        with tempfile.TemporaryDirectory(prefix="gofer-agent-prompt-") as prompt_dir:
            if self.prompt_via_stdin:
                prompt_arg = "-"
            else:
                prompt_path = Path(prompt_dir) / "prompt.md"
                prompt_path.write_text(prompt, encoding="utf-8")
                prompt_arg = self._prompt_file_instruction(prompt_path)
            cmd = self._build_command(
                prompt_arg,
                tools,
                mcp_servers,
                extra_paths or [],
                provider_settings,
            )
            from gofer.core.credential_mask import inner_command

            # A Codex command can come back already inside bubblewrap
            # (codex_sandbox.credential_guard); the CLI's own folder goes on PATH.
            child_env = env_with_executable_on_path(inner_command(cmd)[0], env)
            provider_id = str(getattr(self, "provider", ""))
            if provider_id in ALL_CLI_PROVIDERS:
                from gofer.core.credential_mask import mask_unsandboxed, strict_mcp_args

                step_env = {**os.environ, **(env or {})}
                if provider_id == "claude_code":
                    # A Raticode account's .claude.json is writable to earlier turns, so
                    # its MCP servers aren't started.
                    cmd = strict_mcp_args(cmd, step_env)
                # A step with no sandbox of its own (other providers, Claude Code with
                # sandbox: off, Codex with full access) can't see the credential folders.
                # A sandboxed Codex step whose config keeps Codex's older sandbox settings
                # (codex_sandbox.legacy_reason) gets its private brains covered here.
                hidden = provider_settings.hidden_folders if provider_settings else []
                cmd = mask_unsandboxed(provider_id, cmd, env=step_env, hidden=hidden)
            if provider_id == "codex":
                from gofer.core.codex_sandbox import (
                    session_environment,
                    unattended_unavailable_reason,
                )
                from gofer.core.credential_mask import host_sockets_closed
                from gofer.core.socket_filter import Unavailable

                # Nobody watches a step: Codex starts kept away from the computer's Unix
                # sockets, or not at all.
                reason = unattended_unavailable_reason(cmd, environ={**os.environ, **(env or {})})
                if reason:
                    raise Unavailable(reason)
                cmd = host_sockets_closed(cmd)
                # The step's commands can't reach the session sockets
                # (codex_sandbox.step_denied_paths), so the variables naming them go too.
                child_env = session_environment(cmd, child_env)
            if getattr(self, "provider", None) == "claude_code":
                from gofer.core.commit_attribution import count_hook_environment

                # Remove Co-authored-by lines survives Claude Code's sandbox this way.
                child_env.update(count_hook_environment({**os.environ, **child_env}))
            source = stream_subprocess(
                cmd,
                cancel_event=live.cancel_event,
                cwd=working_dir,
                env=child_env,
                timeout=timeout,
                max_output_bytes=(
                    max_output_bytes
                    if max_output_bytes is not None
                    else DEFAULT_RESOURCE_LIMITS.max_subprocess_output_bytes
                ),
                protocol_stdout=True,
                stdin=self._stdin_bytes(prompt) if self.prompt_via_stdin else None,
            )
            try:
                async with aclosing(source):
                    async for event in source:
                        if event["type"] == "chunk":
                            text = event["text"]
                            if not text:
                                continue
                            if event["stream"] == "stdout":
                                stdout_chunks[:] = [retained_text("".join(stdout_chunks) + text)]
                            else:
                                stderr_chunks.append(text)
                            if event["stream"] == "stdout":
                                complete = protocol.feed(text)
                                for line in complete:
                                    observe_line(line)
                                payloads = [p for line in complete for p in _json_payloads(line)]
                            else:
                                payloads = _json_payloads(text)
                            if payloads:
                                for thought in _live_thoughts_from_payloads(payloads):
                                    thought = summarize_thought(thought)
                                    if not thought:
                                        continue
                                    thought_chunks.append(thought)
                                    if on_thought is not None:
                                        on_thought(thought)
                            elif (
                                not protocol.buffer.lstrip().startswith(("{", "["))
                                or event["stream"] == "stderr"
                            ):
                                thought = summarize_thought(text)
                                if not thought:
                                    continue
                                thought_chunks.append(thought)
                                if on_thought is not None:
                                    on_thought(thought)
                            continue
                        if event["stream"] is None:
                            returncode = (
                                event["returncode"] if event["returncode"] is not None else 1
                            )
            except ProtocolRecordLimitError as exc:
                protocol_error = str(exc)
                local_limit_error = True
                returncode = 1
        duration = time.monotonic() - start
        stdout = "".join(stdout_chunks)
        stderr = "".join(stderr_chunks)
        if protocol.buffer:
            observe_line(protocol.buffer)
        message, usage_metadata = self._parse_provider_output(stdout, stderr)
        message = (
            (live.stop_message() if live.stopped else None)
            or (protocol_error if local_limit_error else None)
            or (plain_terminal_text(provider_error).strip() if provider_error else None)
            or (plain_terminal_text(stderr).strip() if returncode else None)
            or protocol_error
            or final_message
            or message
        )
        if provider_error or protocol_error or live.stopped:
            returncode = returncode or 1
        usage_metadata.update(protocol_usage)
        if live.usage and (
            usage_metadata.get("partial") is True or "total_tokens" not in usage_metadata
        ):
            # Without the turn's final totals, what it reported while running counts.
            usage_metadata.update(live.usage)
        return AgentResult(
            agent_id="",
            success=returncode == 0,
            output=message,
            exit_code=returncode,
            duration_seconds=duration,
            thoughts=thought_chunks,
            message=message,
            usage_metadata=usage_metadata,
        )

    def _live_usage(self, payload: dict[str, Any], state: dict[str, Any]) -> dict[str, Any] | None:
        """The turn's usage so far after one streamed record, for providers that report it.

        ``state`` is private to one call. The default reports nothing until the call ends.
        """
        return None

    def _stdin_bytes(self, prompt: str) -> bytes:
        """What a prompt_via_stdin provider reads on stdin: the prompt text by default."""
        return prompt.encode("utf-8")

    def _prompt_file_instruction(self, prompt_path: Path) -> str:
        return (
            "Read the complete Raticode agent prompt from this file, "
            f"then follow it exactly: {prompt_path}"
        )

    def _parse_provider_output(self, stdout: str, stderr: str) -> tuple[str, dict[str, object]]:
        payloads = _json_payloads(stdout) + _json_payloads(stderr)
        metadata = _usage_metadata_from_payloads(payloads)
        if metadata:
            metadata.setdefault("source", "provider_metadata")
        message = _message_from_payloads(payloads) if payloads else None
        return message or stdout or stderr, metadata

    @abstractmethod
    def _build_command(
        self,
        prompt: str,
        tools: list[str],
        mcp_servers: list[str],
        extra_paths: list[Path] | None = None,
        provider_settings: ResolvedProviderSettings | None = None,
    ) -> list[str]: ...

    @abstractmethod
    def is_available(self) -> bool: ...


def _json_payloads(text: str) -> list[dict[str, Any]]:
    payloads: list[dict[str, Any]] = []
    stripped = text.strip()
    if not stripped:
        return payloads
    try:
        decoded = json.loads(stripped)
    except json.JSONDecodeError:
        decoded = None
    if isinstance(decoded, dict):
        payloads.append(decoded)
        return payloads
    for line in stripped.splitlines():
        try:
            decoded = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(decoded, dict):
            payloads.append(decoded)
    return payloads


def _live_thoughts_from_payloads(payloads: list[dict[str, Any]]) -> list[str]:
    thoughts: list[str] = []
    for payload in payloads:
        thought = _live_thought_from_payload(payload)
        if thought:
            thoughts.append(thought)
    return thoughts


def _live_thought_from_payload(payload: dict[str, Any]) -> str | None:
    message = payload.get("message")
    if isinstance(message, dict):
        text = _text_from_message_content(message.get("content"))
        if text:
            return text

    item = payload.get("item")
    if isinstance(item, dict):
        item_type = item.get("type")
        text = item.get("text")
        if item_type == "agent_message" and isinstance(text, str) and text:
            return text
        if item_type == "agent_reasoning":
            text = item.get("text") or item.get("summary")
            if isinstance(text, str) and text:
                return text
        if item_type == "command_execution":
            output = item.get("aggregated_output")
            if isinstance(output, str) and output:
                return output
            command = item.get("command")
            if isinstance(command, str) and command:
                return command

    data = payload.get("data")
    if isinstance(data, dict):
        message = data.get("message")
        if isinstance(message, str) and message:
            return message

    return None


def _usage_metadata_from_payloads(payloads: list[dict[str, Any]]) -> dict[str, object]:
    metadata: dict[str, object] = {}
    for payload in payloads:
        for usage in _candidate_usage_dicts(payload):
            _copy_number(
                metadata,
                usage,
                "input_tokens",
                "input_tokens",
                "inputTokens",
                "prompt_tokens",
                "promptTokens",
                "prompt",
                "total_input_tokens",
                "totalInputTokens",
            )
            _copy_number(
                metadata,
                usage,
                "output_tokens",
                "output_tokens",
                "outputTokens",
                "completion_tokens",
                "completionTokens",
                "completion",
                "total_output_tokens",
                "totalOutputTokens",
            )
            _copy_number(metadata, usage, "total_tokens", "total_tokens", "totalTokens")
            _copy_number(
                metadata,
                usage,
                "cost_usd",
                "cost_usd",
                "total_cost_usd",
                "totalCostUsd",
                "total_cost",
                "totalCost",
                "cost",
            )
        for candidate in _candidate_metadata_dicts(payload):
            _copy_text(metadata, candidate, "model", "model")
            _copy_text(metadata, candidate, "profile", "profile")
            _copy_text(metadata, candidate, "provider", "provider")
            _copy_number(
                metadata,
                candidate,
                "cost_usd",
                "cost_usd",
                "total_cost_usd",
                "totalCostUsd",
                "total_cost",
                "totalCost",
                "cost",
            )
    return metadata


def _candidate_usage_dicts(payload: dict[str, Any]) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for key in (
        "usage",
        "usage_metadata",
        "token_usage",
        "tokenUsage",
        "tokens",
        "token_count",
        "tokenCount",
    ):
        value = payload.get(key)
        if isinstance(value, dict):
            candidates.append(value)
    for value in payload.values():
        if isinstance(value, dict):
            candidates.extend(_candidate_usage_dicts(value))
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    candidates.extend(_candidate_usage_dicts(item))
    return candidates


def _candidate_metadata_dicts(payload: dict[str, Any]) -> list[dict[str, Any]]:
    candidates = [payload]
    for value in payload.values():
        if isinstance(value, dict):
            candidates.extend(_candidate_metadata_dicts(value))
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    candidates.extend(_candidate_metadata_dicts(item))
    return candidates


def _message_from_payloads(payloads: list[dict[str, Any]]) -> str | None:
    for payload in reversed(payloads):
        for key in ("result", "output", "text", "message"):
            value = payload.get(key)
            if isinstance(value, str) and value:
                return value
        message = payload.get("message")
        if isinstance(message, dict):
            content = _text_from_message_content(message.get("content"))
            if content:
                return content
        item = payload.get("item")
        if isinstance(item, dict) and item.get("type") == "agent_message":
            text = item.get("text")
            if isinstance(text, str) and text:
                return text
        data = payload.get("data")
        if isinstance(data, dict):
            message = data.get("message")
            if isinstance(message, str) and message:
                return message
    return None


def _text_from_message_content(content: Any) -> str | None:
    if isinstance(content, str) and content:
        return content
    if not isinstance(content, list):
        return None
    texts: list[str] = []
    for item in content:
        if not isinstance(item, dict):
            continue
        text = item.get("text")
        if isinstance(text, str) and text:
            texts.append(text)
    return "\n".join(texts) if texts else None


def _copy_number(
    target: dict[str, object],
    source: dict[str, Any],
    target_key: str,
    *source_keys: str,
) -> None:
    for key in source_keys:
        value = source.get(key)
        if isinstance(value, int | float) and not isinstance(value, bool):
            target[target_key] = value
            return
        if isinstance(value, str):
            try:
                target[target_key] = float(value) if "." in value else int(value)
                return
            except ValueError:
                continue


def _copy_text(
    target: dict[str, object],
    source: dict[str, Any],
    target_key: str,
    source_key: str,
) -> None:
    value = source.get(source_key)
    if isinstance(value, str) and value:
        target[target_key] = value
