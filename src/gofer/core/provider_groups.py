"""The provider IDs of Raticode's CLI providers and the groups they fall into.

Every set, tuple or list of two or more provider IDs in ``src/gofer`` lives here, so a
list such as the providers Raticode can't sandbox is written once and every module that
needs it uses the same object. ``tests/unit/test_provider_groups.py`` fails on such a
literal anywhere else. This module imports nothing from gofer, so any module can use it.
"""

from __future__ import annotations

from typing import Literal, get_args

ProviderId = Literal["codex", "claude_code", "cursor", "copilot", "opencode", "antigravity", "grok"]
# In the order providers are listed.
CLI_PROVIDERS: tuple[ProviderId, ...] = get_args(ProviderId)
ALL_CLI_PROVIDERS: frozenset[ProviderId] = frozenset(CLI_PROVIDERS)

# CLI providers with no sandbox Raticode can configure; gofer.core.credential_mask hides
# Raticode's credential folders from them instead.
UNSANDBOXED_CLI_PROVIDERS: frozenset[ProviderId] = frozenset(
    {"cursor", "copilot", "opencode", "antigravity", "grok"}
)
# Claude Code and Codex, whose own sandboxes Raticode configures for each step.
SANDBOXED_CLI_PROVIDERS: frozenset[ProviderId] = ALL_CLI_PROVIDERS - UNSANDBOXED_CLI_PROVIDERS

# Providers run through gofer.subscriptions.cli_providers.CliSubscription, one command
# line per turn.
ADDITIONAL_CLI_PROVIDERS: frozenset[ProviderId] = frozenset({"cursor", "copilot", "opencode"})
# Additional providers that take a separate effort option.
ADDITIONAL_EFFORT_PROVIDERS: frozenset[ProviderId] = frozenset({"cursor", "copilot"})
# Additional providers whose output is always JSON lines; Copilot's is JSON only when asked.
JSON_LINE_ADDITIONAL_PROVIDERS: frozenset[ProviderId] = frozenset({"cursor", "opencode"})

# Providers whose approvals use ACP permission modes ("default" and "cli-managed").
# Not gofer.subscriptions.acp_providers.ACP_PROVIDERS, which lists the providers that
# run through AcpSubscription.
ACP_PERMISSION_MODE_PROVIDERS: frozenset[ProviderId] = frozenset({"antigravity", "grok"})

# Unsandboxed providers whose profiles may set an effort, and which read a "cli-default"
# model or effort as no setting.
UNSANDBOXED_EFFORT_PROVIDERS: frozenset[ProviderId] = (
    ADDITIONAL_EFFORT_PROVIDERS | ACP_PERMISSION_MODE_PROVIDERS
)

# CLIs with a separate inference speed setting for selected models.
SPEED_SETTING_PROVIDERS: frozenset[ProviderId] = frozenset({"codex", "claude_code"})

# Providers whose tool traces name the files they edit, so Rem chat attributes a turn's
# changes from those traces instead of watching the whole project.
TOOL_TRACE_EDIT_PROVIDERS: frozenset[ProviderId] = frozenset({"codex", "claude_code"})
# Providers where one MCP tool call may last minutes: Claude Code has no short limit, and
# Raticode raises Codex's one-minute default for the Computer server. Live voice's
# computer_next waits there for the next instruction (computer_tools.NEXT_WAIT_SECONDS).
LONG_TOOL_CALL_PROVIDERS: frozenset[ProviderId] = frozenset({"codex", "claude_code"})
# Providers whose tool-free calls read the prompt on stdin when asked to.
STDIN_PROMPT_PROVIDERS: frozenset[ProviderId] = frozenset({"codex", "claude_code"})
# Providers that resume a saved chat session with --resume <id>.
RESUME_OPTION_PROVIDERS: frozenset[ProviderId] = frozenset({"claude_code", "cursor"})
# Providers whose CLI can copy a saved session into a new one. Cursor, Copilot,
# Antigravity and Grok's ACP mode have no fork, so their forks re-send history.
NATIVE_FORK_PROVIDERS: frozenset[ProviderId] = frozenset({"claude_code", "codex", "opencode"})

# Providers that take an MCP server's workflow secrets privately (gofer.core.mcp_secrets):
# Codex through its own environment, the others through a file only this account reads.
MCP_SECRET_PROVIDERS: frozenset[ProviderId] = frozenset(
    {"claude_code", "codex", "copilot", "cursor"}
)

# Providers whose account allowance is read by running their command line, which takes
# longer than a web request.
COMMAND_LINE_USAGE_PROVIDERS: frozenset[ProviderId] = frozenset({"claude_code", "antigravity"})
# Providers whose usage reader uses their sign-in, so a refused request means signing in again.
SIGN_IN_USAGE_PROVIDERS: frozenset[ProviderId] = frozenset({"cursor", "opencode"})

# Built-in account adapters list in this order wherever providers are shown; others
# follow by ID.
ACCOUNT_ADAPTER_ORDER: tuple[ProviderId, ...] = ("claude_code", "codex", "grok")

# Each provider's name as people know it. The only table of provider names in src/gofer;
# use provider_label to look one up. The renderer's copy is frontend/src/lib/providerNames.js.
PROVIDER_LABELS: dict[str, str] = {
    "codex": "Codex",
    "claude_code": "Claude Code",
    "cursor": "Cursor",
    "copilot": "GitHub Copilot",
    "opencode": "OpenCode",
    "antigravity": "Antigravity",
    "grok": "Grok",
    "openai_api": "OpenAI API",
    "anthropic_api": "Anthropic API",
    # A classification provider for jev workflow nodes, not a coding provider.
    "jev": "Jev (TypeSafe)",
}


def provider_label(provider_id: str, default: str | None = None) -> str:
    """A provider's name, such as Claude Code for ``claude_code`` or ``claude-code``.

    An ID the table doesn't list gives ``default`` when one is passed, else the ID as given.
    """
    key = str(provider_id).strip().lower().replace("-", "_")
    label = PROVIDER_LABELS.get(key)
    if label is not None:
        return label
    return default if default is not None else str(provider_id)
