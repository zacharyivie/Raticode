"""Google Antigravity's native headless protocol (agy 1.2.x).

https://antigravity.google/docs/cli/headless
This is not Gemini CLI's ACP protocol. Native permissions remain explicit.
"""

from __future__ import annotations

import json
import re
import tempfile
import threading
import time
from collections.abc import AsyncGenerator, Callable, Iterable, Iterator
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import Any

import anyio

from gofer.core.agent import AgentResult
from gofer.core.antigravity_models import ANTIGRAVITY_EFFORTS, split_antigravity_model
from gofer.core.credential_mask import WriteLimit, masked_command
from gofer.core.prompt_envelope import COMPUTER_MCP_NAME, AgentResources
from gofer.core.provider_capabilities import resolve_provider_executable
from gofer.core.provider_profiles import ResolvedProviderSettings, validate_provider_settings
from gofer.core.resources import DEFAULT_RESOURCE_LIMITS
from gofer.subscriptions.acp_config import acp_session_config
from gofer.subscriptions.acp_providers import require_acp_permissions
from gofer.subscriptions.base import Subscription
from gofer.subscriptions.event_stream import collect_stream, stream_result
from gofer.subscriptions.tool_trace import normalize_tool_trace
from gofer.subscriptions.usage import track_invocation
from gofer.ui.turn_failures import INCOMPLETE_JSON_RECORD, NO_FINAL_ANSWER
from gofer.utils.atomic_output import mkdir_without_links
from gofer.utils.logging import get_logger
from gofer.utils.process import env_with_executable_on_path, run_subprocess, stream_subprocess
from gofer.utils.protocol import ProtocolLines, ProtocolRecordLimitError, retained_text
from gofer.utils.terminal_text import plain_terminal_text

log = get_logger(__name__)

# agy saves every turn as a conversation (about 450 KB each with agy 1.5.24), and has no
# option to skip that. A call that is never resumed deletes its own conversation after,
# by ID, with agy's own command, so Rem's prompts, which carry its memories, and dictated
# text don't pile up in agy's history.
FORGET_SECONDS = 15
CONVERSATION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")


async def forget_conversation(
    executable: str,
    conversation_id: str,
    *,
    cwd: Path,
    env: dict[str, str] | None = None,
    hidden: Iterable[Path] = (),
    write_limit: WriteLimit | None = None,
) -> bool:
    """Delete one saved agy conversation; False when agy didn't (it is only logged)."""
    if not CONVERSATION_ID.fullmatch(conversation_id):
        return False
    command = [executable, "conversations", "clean", "--yes", conversation_id]
    code, stderr = 1, ""
    # Runs while the turn's stream closes, which may be a cancellation: finish regardless.
    with anyio.CancelScope(shield=True), anyio.move_on_after(FORGET_SECONDS + 5):
        try:
            code, _, stderr = await run_subprocess(
                masked_command(command, hidden=hidden, write_limit=write_limit),
                cwd=cwd,
                env=env_with_executable_on_path(executable, env),
                timeout=FORGET_SECONDS,
                max_output_bytes=64 * 1024,
            )
        except OSError as exc:
            stderr = str(exc)
    if code:
        log.warning(
            "Antigravity kept conversation %s: %s", conversation_id, plain_terminal_text(stderr)
        )
    return code == 0


def antigravity_command(
    executable: str | None = None,
    *,
    model: str | None = None,
    effort: str | None = None,
    permission_mode: str | None = None,
) -> list[str]:
    require_acp_permissions("antigravity", permission_mode)
    binary = executable or resolve_provider_executable("antigravity")
    if not binary:
        raise ValueError("'agy' CLI is not available on PATH")
    command = [binary, "--input-format", "stream-json", "--output-format", "stream-json"]
    if effort and effort != "cli-default":
        if effort not in ANTIGRAVITY_EFFORTS:
            raise ValueError(f"Unsupported Antigravity effort '{effort}'")
        if model and split_antigravity_model(model)[1]:
            model = f"{split_antigravity_model(model)[0]}-{effort}"
        else:
            command += ["--effort", effort]
    if model and model != "cli-default":
        command += ["--model", model]
    return command


@contextmanager
def antigravity_workspace(
    cwd: Path,
    resources: AgentResources,
    *,
    second_brain_cli_path: Path | None = None,
    session_dir: Path | None = None,
) -> Iterator[tuple[Path, list[str]]]:
    """Stage turn MCP servers without modifying project or global configuration.

    agy has no per-invocation MCP flag. A temporary workspace holds the MCP
    file, while --add-dir grants access to the actual project. Authentication
    and CLI permission settings continue to come from the user's normal home.
    """
    if session_dir is None and not any(server.enabled for server in resources.mcpServers):
        yield cwd, []
        return
    if session_dir is not None:
        mkdir_without_links(session_dir)
    directory_context = (
        nullcontext(str(session_dir))
        if session_dir is not None
        else tempfile.TemporaryDirectory(prefix="raticode-antigravity-")
    )
    # Reuse the provider-independent trusted resource checks and ACP-to-native
    # metadata conversion. Antigravity uses its own native transport.
    with (
        acp_session_config(
            "antigravity",
            cwd,
            resources,
            second_brain_cli_path=second_brain_cli_path,
        ) as config,
        directory_context as directory,
    ):
        root = Path(directory)
        folder = root / ".agents"
        folder.mkdir(exist_ok=True)
        servers = {}
        selected = [server for server in resources.mcpServers if server.enabled]
        for server, entry in zip(selected, config.params["mcpServers"], strict=True):
            # Stable names preserve the user's native mcp(server/tool) policies.
            if server.name in servers:
                raise ValueError(f"Duplicate Antigravity MCP server {server.name!r}")
            if entry.get("type") == "http":
                servers[server.name] = {"serverUrl": entry["url"]}
            else:
                servers[server.name] = {
                    "command": entry["command"],
                    "args": entry["args"],
                    "cwd": str(cwd.resolve()),
                }
        (folder / "mcp_config.json").write_text(
            json.dumps({"mcpServers": servers}), encoding="utf-8"
        )
        yield root, ["--add-dir", str(cwd.resolve()), *_session_permissions(resources, servers)]


def _session_permissions(resources: AgentResources, servers: dict[str, Any]) -> list[str]:
    """Let agy run RT Computer Use's tools in this session only.

    agy's print mode denies MCP tools nobody allowed. Every computer call already waits
    on Raticode's gate, which asks the user on the desktop's bar (computer-control.cjs),
    as Codex's per-server approval mode does (prompt_envelope.py). With the Computer
    switch on, with_computer replaced any server of the user's with that name."""
    if not resources.computer or COMPUTER_MCP_NAME not in servers:
        return []
    allow = [f"mcp({COMPUTER_MCP_NAME}/*)"]
    return ["--settings", json.dumps({"permissions": {"allow": allow}})]


async def stream_antigravity(
    prompt: str,
    *,
    cwd: Path,
    executable: str | None = None,
    model: str | None = None,
    effort: str | None = None,
    permission_mode: str | None = None,
    resources: AgentResources | None = None,
    env: dict[str, str] | None = None,
    cancel_event: threading.Event | None = None,
    timeout: float | None = None,
    max_output_bytes: int | None = None,
    second_brain_cli_path: Path | None = None,
    session_id: str | None = None,
    session_dir: Path | None = None,
    tool_free: bool = False,
    hidden: Iterable[Path] = (),
    write_limit: WriteLimit | None = None,
    keep_conversation: bool | None = None,
    grant_files: Iterable[Path] = (),
) -> AsyncGenerator[dict[str, Any], None]:
    # hidden: folders covered like the credential folders, such as private Second Brains.
    # grant_files: the turn's own Computer grant, bound back read-only for its tool server.
    # write_limit: an unattended turn's writable folders (credential_mask.WriteLimit).
    # keep_conversation: False deletes agy's saved conversation when the call ends
    # (forget_conversation); tool-free calls are never resumed, so they default to False.
    keep = (not tool_free) if keep_conversation is None else keep_conversation
    if keep is False and session_id:
        raise ValueError("A resumed Antigravity conversation can't be deleted after its turn")
    hidden = tuple(hidden)
    command = antigravity_command(
        executable, model=model, effort=effort, permission_mode=permission_mode
    )
    if session_id:
        command += ["--conversation", session_id]
    with antigravity_workspace(
        cwd,
        resources or AgentResources(),
        second_brain_cli_path=second_brain_cli_path,
        session_dir=session_dir,
    ) as (process_cwd, workspace_args):
        command += workspace_args
        if tool_free:
            if session_id or workspace_args:
                raise ValueError(
                    "Tool-free conversations cannot resume or receive workspace grants"
                )
            # Rem's caller supplies a disposable workspace, never a project.
            agents = process_cwd / ".agents" / "agents"
            agents.mkdir(parents=True, exist_ok=True)
            (agents / "raticode-rem-conversation.md").write_text(
                "---\nname: raticode-rem-conversation\n"
                "description: Rem conversation decisions without tools\n"
                "tools: []\nmainAgent: true\nsubagent: false\n"
                "commandExecutionPolicy: off\nmcpServers: []\nskills: []\nplugins: []\n"
                "---\nReturn the requested structured conversation decision. "
                "All work must be delegated through the decision, never performed here.\n",
                encoding="utf-8",
            )
            command += ["--agent", "raticode-rem-conversation", "--disable-slash-commands"]
        if workspace_args and not session_id:
            prompt = (
                f"The user's project and working directory is {cwd.resolve()}. "
                "Run project commands there and resolve project paths against it. "
                "Your process directory is temporary MCP configuration, not the user's project.\n\n"
                + prompt
            )
        # stdin avoids argv size limits and preserves quotes/newlines literally.
        stdin = (json.dumps({"event": "user", "message": {"content": prompt}}) + "\n").encode()
        source = stream_subprocess(
            # No sandbox of its own: Raticode's credential folders are hidden from it.
            masked_command(
                command, hidden=hidden, write_limit=write_limit, grant_files=grant_files
            ),
            cwd=process_cwd,
            env=env_with_executable_on_path(command[0], env),
            stdin=stdin,
            timeout=timeout,
            cancel_event=cancel_event,
            max_output_bytes=max_output_bytes,
            protocol_stdout=True,
        )
        lines = ProtocolLines()
        stderr = ""
        final: dict[str, Any] | None = None
        error: str | None = None
        parse_error: str | None = None
        code = 1
        seen_steps: set[int] = set()
        conversation = ""
        try:
            async for event in source:
                if event["type"] == "exit":
                    code = event["returncode"] if event["returncode"] is not None else 1
                    continue
                if event["stream"] == "stderr":
                    stderr = (stderr + event["text"])[-8192:]
                    continue
                for line in lines.feed(event["text"]):
                    if not line.strip():
                        continue
                    try:
                        record = json.loads(line)
                        if not isinstance(record, dict):
                            raise ValueError
                        kind = record.get("event")
                        if kind == "init" and isinstance(record.get("conversation_id"), str):
                            conversation = record["conversation_id"]
                            yield {"type": "session", "sessionId": record["conversation_id"]}
                        if kind == "result":
                            result = record.get("result")
                            if not isinstance(result, dict) or not isinstance(
                                result.get("response"), str
                            ):
                                raise ValueError
                            final = {**result, "response": retained_text(result["response"])}
                            if isinstance(final.get("conversation_id"), str):
                                conversation = final["conversation_id"] or conversation
                        elif kind == "step_update":
                            step = record.get("step_update")
                            if not isinstance(step, dict):
                                raise ValueError
                            # One tool summary per step. Answer deltas are never thoughts.
                            index = step.get("step_index")
                            if (
                                step.get("step_type") == "tool"
                                and step.get("state") == "DONE"
                                and isinstance(index, int)
                                and index not in seen_steps
                            ):
                                seen_steps.add(index)
                                name = step.get("tool_name")
                                if isinstance(name, str) and name:
                                    info = step.get("tool_info") or {}
                                    if not isinstance(info, dict):
                                        raise ValueError
                                    trace = normalize_tool_trace(
                                        {
                                            "kind": "tool",
                                            "id": str(index),
                                            "title": name.replace("_", " "),
                                            "phase": "result",
                                            "status": "failed"
                                            if info.get("error")
                                            else "completed",
                                            "input": info.get("parameters"),
                                            "output": info.get("output"),
                                            "error": info.get("error"),
                                        }
                                    )
                                    yield {
                                        "type": "thought",
                                        "text": name.replace("_", " "),
                                        "trace": trace,
                                    }
                    except (ValueError, TypeError):
                        parse_error = "Antigravity emitted malformed stream output"
            if lines.buffer.strip():
                # NDJSON requires a complete terminal record, not a truncated tail. Rem
                # retries this one like a dropped connection, as for every provider.
                parse_error = INCOMPLETE_JSON_RECORD
            if final and final.get("status") != "SUCCESS":
                error = str(final.get("error") or f"Antigravity ended with {final.get('status')}")
            # The CLI writes its errors for a terminal; people read them as plain text.
            stderr = plain_terminal_text(stderr)
            if code:
                error = error or stderr.strip() or f"Antigravity exited with code {code}"
            error_kind = "provider" if error else "protocol" if parse_error else None
            error = error or parse_error
            if not final and not error:
                # A clean exit with no result record: the stream ended early. Rem retries it.
                error = stderr.strip() or NO_FINAL_ANSWER
                error_kind = "provider" if stderr.strip() else "incomplete"
            if cancel_event is not None and cancel_event.is_set():
                error, error_kind = "Provider turn cancelled", "cancelled"
            yield {
                "type": "error" if error else "final",
                "error": error,
                "message": {"role": "assistant", "body": (final or {}).get("response", "")},
                "sessionId": (final or {}).get("conversation_id"),
                "usage": (final or {}).get("usage", {}),
                "exitCode": code or (1 if error else 0),
                "processExitCode": code,
                "errorKind": error_kind,
                "parseError": parse_error,
            }
        except ProtocolRecordLimitError as exc:
            yield {"type": "error", "error": str(exc), "errorKind": "protocol_limit", "exitCode": 1}
        finally:
            close = getattr(source, "aclose", None)
            if close is not None:
                await close()
            if not keep and conversation:
                await forget_conversation(
                    command[0],
                    conversation,
                    cwd=process_cwd,
                    env=env,
                    hidden=hidden,
                    write_limit=write_limit,
                )


class AntigravitySubscription(Subscription):
    provider = "antigravity"

    def __init__(self, *, tool_free: bool = False) -> None:
        self.tool_free = tool_free

    def is_available(self) -> bool:
        return resolve_provider_executable("antigravity") is not None

    def _build_command(
        self,
        prompt: str,
        tools: list[str],
        mcp_servers: list[str],
        extra_paths: list[Path] | None = None,
        provider_settings: ResolvedProviderSettings | None = None,
    ) -> list[str]:
        if tools or mcp_servers:
            raise ValueError("Antigravity requires structured MCP resources, not legacy tool flags")
        if provider_settings:
            if provider_settings.subscription != "antigravity":
                raise ValueError("Provider profile belongs to another CLI")
            validate_provider_settings(provider_settings)
        return antigravity_command(
            model=provider_settings.model if provider_settings else None,
            effort=provider_settings.effort if provider_settings else None,
            permission_mode=provider_settings.approval_mode if provider_settings else None,
        )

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
        command = self._build_command(prompt, tools, mcp_servers, extra_paths, provider_settings)
        source = stream_antigravity(
            prompt,
            cwd=working_dir,
            executable=command[0],
            env=env,
            model=provider_settings.model if provider_settings else None,
            effort=provider_settings.effort if provider_settings else None,
            permission_mode=provider_settings.approval_mode if provider_settings else None,
            tool_free=self.tool_free,
            timeout=timeout,
            cancel_event=cancel_event,
            max_output_bytes=max_output_bytes
            if max_output_bytes is not None
            else DEFAULT_RESOURCE_LIMITS.max_subprocess_output_bytes,
        )
        final, thoughts = await collect_stream(source, on_thought)
        if final is None:
            final = {"error": NO_FINAL_ANSWER, "exitCode": 1}
        return stream_result(final, thoughts, start)
