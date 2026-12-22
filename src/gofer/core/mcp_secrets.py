"""Read the saved workflow secrets a turn's MCP servers name, when the turn starts.

A server in Rem's MCP list (gofer.core.rem_library) can take a header (HTTP) or an
environment variable (local program) from a saved workflow secret. The list keeps only
the names. Here each value is read the way ``secret["NAME"]`` reads it and kept on the
turn's copy of the server (McpReference.with_secret_values), which is never saved. The
provider then gets it from a file only this account can read or from its own process
environment, never from its command line (prompt_envelope.resource_cli_args,
cli_providers.cli_invocation).

A server whose secret can't be read is left out of the turn, with one log line naming
the server and the secret, never a value. So is a server that would get a key in a header
over plain http:// from another computer. The same sentence goes back to the chat turn,
which adds an "MCP server left out" entry to the thread's trace.

mcp_key_exposure flags a server that still holds a key where anyone can read it: in its
URL or in a local program's arguments. Thread tools, Raticode rem mcp add and Codex turns
warn about it; nothing is refused.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from gofer.core.prompt_envelope import (
    AgentResources,
    McpReference,
    secret_headers_allowed,
    shared_with_codex,
)
from gofer.core.provider_groups import MCP_SECRET_PROVIDERS, provider_label

logger = logging.getLogger(__name__)


def with_mcp_secrets(
    resources: AgentResources, provider: str, data_dir: Path
) -> tuple[AgentResources, list[dict[str, str]]]:
    """The turn's resources with every enabled server's secret values read, and the
    servers left out as ``{"name", "reason"}`` pairs.

    Each reason is the sentence the log line ends with. It names the server's secret at
    most, never a value; the chat turn shows it in the thread's trace.
    """
    from gofer.rattish.workflow_secrets import WorkflowSecretError, workflow_secret_value

    kept: list[McpReference] = []
    left_out: list[dict[str, str]] = []

    def leave_out(server: McpReference, reason: str) -> None:
        logger.warning("MCP server %s is left out of this turn: %s", server.name, reason)
        left_out.append({"name": server.name, "reason": reason})

    # Codex hands a local server its variables from Codex's one environment.
    variables: dict[str, str] = {}
    for server in resources.mcpServers:
        if not server.enabled or not server.secret_names:
            kept.append(server)
            continue
        if not server.library:
            # Only Rem's MCP list may name secrets, never a thread's own copy.
            leave_out(
                server,
                "only a server from Raticode's list in Thread tools can use workflow "
                "secrets, not this thread's own copy.",
            )
            continue
        if provider not in MCP_SECRET_PROVIDERS:
            leave_out(
                server, f"{provider_label(provider)} can't take its workflow secrets privately."
            )
            continue
        shared = next(
            (item.name for item in server.secretEnv if shared_with_codex(item.name)), None
        )
        if provider == "codex" and shared is not None:
            # Codex would get the value too, and so would every command it runs.
            leave_out(
                server,
                f"{shared} would also change how Codex itself connects, signs in or runs "
                "commands. Give the key a name only the server reads.",
            )
            continue
        if server.secretHeaders and not secret_headers_allowed(server.url):
            # McpReference refuses this; a list edited by hand might still hold one.
            leave_out(
                server,
                "a server that takes a key from a workflow secret needs an https:// address "
                "unless it runs on this computer.",
            )
            continue
        values: dict[str, str] = {}
        for key, secret in server.secret_names:
            try:
                value = workflow_secret_value(secret, data_dir)
            except WorkflowSecretError as exc:
                # These messages name the secret and where the read failed, never a value.
                leave_out(server, str(exc))
                break
            if not value:
                leave_out(
                    server,
                    f"workflow secret {secret} isn't saved. Save it in Workflow settings > "
                    "Secrets.",
                )
                break
            if server.type == "http" and ("\r" in value or "\n" in value):
                leave_out(
                    server,
                    f"workflow secret {secret} holds a line break, which a header can't.",
                )
                break
            values[key] = value
        else:
            clash = next(
                (
                    item.name
                    for item in server.secretEnv
                    if provider == "codex"
                    and variables.get(item.name, values[item.name]) != values[item.name]
                ),
                None,
            )
            if clash is not None:
                leave_out(server, f"another server sets {clash} to a different secret.")
                continue
            variables.update({item.name: values[item.name] for item in server.secretEnv})
            kept.append(server.with_secret_values(values))
    return resources.model_copy(update={"mcpServers": kept}), left_out


# The last word of a URL query parameter or flag name that holds a key: api_key,
# accessToken, client-secret, auth.
_KEY_WORDS = ("key", "token", "secret", "password", "passwd", "auth")
# Names shown in a warning; anything else is described without its name.
_SHOWN_NAME = re.compile(r"-{0,2}[A-Za-z0-9_.-]{1,64}")


def _names_a_key(name: str) -> bool:
    words = re.findall(r"[a-z0-9]+", re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name).lower())
    return bool(words) and (words[-1].endswith(_KEY_WORDS) or words[-1] == "authorization")


def _shown(name: str, kind: str) -> str:
    return f"{kind} named {name}" if _SHOWN_NAME.fullmatch(name) else f"{kind} named like a key"


def _url_key(url: str) -> str | None:
    """What in ``url`` holds a key, or None."""
    try:
        parts = urlsplit(url.strip())
        has_login = bool(parts.username or parts.password)
    except ValueError:
        return None
    if has_login:
        return "a user name or password"
    for name, value in parse_qsl(parts.query, keep_blank_values=True):
        if value and _names_a_key(name):
            return f"a {_shown(name, 'query parameter')}"
    return None


def _args_key(args: Sequence[str]) -> str | None:
    """What in a local program's ``args`` holds a key, or None."""
    for index, arg in enumerate(args):
        flag, sep, value = arg.partition("=")
        if flag.startswith("-") and _names_a_key(flag.lstrip("-")):
            # --token=X, or --token X where X isn't the next flag.
            following = args[index + 1] if index + 1 < len(args) else ""
            held = bool(value) if sep else bool(following) and not following.startswith("-")
            if held:
                return f"a value after {flag if _SHOWN_NAME.fullmatch(flag) else 'a key flag'}"
        if "://" in arg and (reason := _url_key(arg)):
            return f"a URL with {reason}"
    return None


def mcp_key_exposure(server: McpReference | Mapping[str, Any]) -> str | None:
    """Why ``server`` holds a key where anyone can read it, without the key, or None.

    The answer reads like "its URL has a query parameter named api_key"; each caller
    says where the key should go instead.
    """
    fields = server.model_dump() if isinstance(server, McpReference) else server
    if fields.get("type") == "stdio":
        args = [str(arg) for arg in fields.get("args") or []]
        reason = _args_key(args)
        return f"its arguments hold {reason}" if reason else None
    reason = _url_key(str(fields.get("url") or ""))
    return f"its URL has {reason}" if reason else None


def log_mcp_key_exposure(resources: AgentResources) -> None:
    """Log one line for each server on in a Codex turn that holds a key in plain text.

    Codex gets each server's URL and arguments on its command line, which any account on
    the computer can read.
    """
    for server in resources.mcpServers:
        if server.enabled and (reason := mcp_key_exposure(server)):
            logger.warning(
                "MCP server %s starts in this Codex turn with a key in plain text: %s. "
                "Move it to Keys from workflow secrets in Thread tools",
                server.name,
                reason,
            )
