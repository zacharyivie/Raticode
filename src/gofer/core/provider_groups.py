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

# Providers whose tool traces name the files they edit, so Rem chat attributes a turn's
# changes from those traces instead of watching the whole project.
TOOL_TRACE_EDIT_PROVIDERS: frozenset[ProviderId] = frozenset({"codex", "claude_code"})
# Providers whose tool-free calls read the prompt on stdin when asked to.
STDIN_PROMPT_PROVIDERS: frozenset[ProviderId] = frozenset({"codex", "claude_code"})
# Providers that resume a saved chat session with --resume <id>.
RESUME_OPTION_PROVIDERS: frozenset[ProviderId] = frozenset({"claude_code", "cursor"})
# Providers whose CLI can copy a saved session into a new one. Cursor, Copilot,
# Antigravity and Grok's ACP mode have no fork, so their forks re-send history.
NATIVE_FORK_PROVIDERS: frozenset[ProviderId] = frozenset({"claude_code", "codex", "opencode"})

# Providers whose account allowance is read by running their command line, which takes
# longer than a web request.
COMMAND_LINE_USAGE_PROVIDERS: frozenset[ProviderId] = frozenset({"claude_code", "antigravity"})
# Providers whose usage reader uses their sign-in, so a refused request means signing in again.
SIGN_IN_USAGE_PROVIDERS: frozenset[ProviderId] = frozenset({"cursor", "opencode"})

# Built-in account adapters list in this order wherever providers are shown; others
# follow by ID.
ACCOUNT_ADAPTER_ORDER: tuple[ProviderId, ...] = ("claude_code", "codex", "grok")
