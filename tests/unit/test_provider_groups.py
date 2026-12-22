"""Provider groups are written once, in gofer.core.provider_groups."""

from __future__ import annotations

import ast
from pathlib import Path

from gofer.core import credential_mask, provider_capabilities, provider_groups
from gofer.core import provider_accounts as accounts
from gofer.rattish import agent_sandbox
from gofer.subscriptions import base, cli_providers
from gofer.subscriptions.acp_providers import ACP_PROVIDERS
from gofer.ui import chat, chat_sessions

SOURCE = Path(__file__).resolve().parents[2] / "src" / "gofer"
GROUPS_MODULE = SOURCE / "core" / "provider_groups.py"


def _provider_groups_in(source: str) -> list[tuple[int, list[str]]]:
    """Each set, tuple or list literal made only of two or more provider IDs."""
    ids = set(provider_groups.CLI_PROVIDERS)
    found = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Set | ast.Tuple | ast.List) or len(node.elts) < 2:
            continue
        values = [
            element.value
            for element in node.elts
            if isinstance(element, ast.Constant) and isinstance(element.value, str)
        ]
        if len(values) == len(node.elts) and all(value in ids for value in values):
            found.append((node.lineno, sorted(values)))
    return found


def test_no_provider_group_is_typed_out_beside_provider_groups() -> None:
    found = [
        f"{path.relative_to(SOURCE.parent.parent)}:{line}: {members}"
        for path in sorted(SOURCE.rglob("*.py"))
        if path != GROUPS_MODULE
        for line, members in _provider_groups_in(path.read_text("utf-8"))
    ]
    assert not found, (
        "Name these provider groups in src/gofer/core/provider_groups.py and use them: "
        + "; ".join(found)
    )


def test_the_scan_finds_provider_group_literals() -> None:
    # Guards the guard: if the scan stops matching, the test above passes vacuously.
    source = (
        'A = frozenset({"cursor", "grok"})\n'
        'B = ("codex", "claude_code")\n'
        'C = Literal["codex", "opencode"]\n'
        'if x in ["copilot", "antigravity"]: pass\n'
        'D = {"codex"}\n'
        'E = {"codex", "openai_api"}\n'
        'F = {"codex", *OTHERS}\n'
    )
    assert sorted(line for line, _ in _provider_groups_in(source)) == [1, 2, 3, 4]
    assert _provider_groups_in(GROUPS_MODULE.read_text("utf-8"))


def test_credential_mask_hides_folders_from_the_same_unsandboxed_providers() -> None:
    assert credential_mask.UNSANDBOXED_PROVIDERS is base.UNSANDBOXED_CLI_PROVIDERS
    assert base.UNSANDBOXED_CLI_PROVIDERS is provider_groups.UNSANDBOXED_CLI_PROVIDERS


def test_old_names_are_the_same_groups() -> None:
    assert provider_capabilities.CLI_PROVIDERS is provider_groups.CLI_PROVIDERS
    assert provider_capabilities.ProviderId is provider_groups.ProviderId
    assert chat.ProviderName is provider_groups.ProviderId
    assert agent_sandbox.SANDBOXED_PROVIDERS is provider_groups.SANDBOXED_CLI_PROVIDERS
    assert cli_providers.ADDITIONAL_PROVIDERS is provider_groups.ADDITIONAL_CLI_PROVIDERS
    assert chat_sessions.NATIVE_FORK_PROVIDERS is provider_groups.NATIVE_FORK_PROVIDERS
    assert accounts.BUILTIN_ORDER is provider_groups.ACCOUNT_ADAPTER_ORDER


def test_groups_keep_the_members_they_had_when_typed_out_by_hand() -> None:
    # The members each group had on dev 784a7633, before it moved here.
    assert provider_groups.CLI_PROVIDERS == (
        "codex",
        "claude_code",
        "cursor",
        "copilot",
        "opencode",
        "antigravity",
        "grok",
    )
    expected = {
        "ALL_CLI_PROVIDERS": {
            "codex",
            "claude_code",
            "cursor",
            "copilot",
            "opencode",
            "antigravity",
            "grok",
        },
        "UNSANDBOXED_CLI_PROVIDERS": {"cursor", "copilot", "opencode", "antigravity", "grok"},
        "SANDBOXED_CLI_PROVIDERS": {"claude_code", "codex"},
        "ADDITIONAL_CLI_PROVIDERS": {"cursor", "copilot", "opencode"},
        "ADDITIONAL_EFFORT_PROVIDERS": {"cursor", "copilot"},
        "JSON_LINE_ADDITIONAL_PROVIDERS": {"cursor", "opencode"},
        "ACP_PERMISSION_MODE_PROVIDERS": {"antigravity", "grok"},
        "UNSANDBOXED_EFFORT_PROVIDERS": {"cursor", "copilot", "antigravity", "grok"},
        "SPEED_SETTING_PROVIDERS": {"codex", "claude_code"},
        "TOOL_TRACE_EDIT_PROVIDERS": {"codex", "claude_code"},
        "STDIN_PROMPT_PROVIDERS": {"codex", "claude_code"},
        "LONG_TOOL_CALL_PROVIDERS": {"codex", "claude_code"},
        "RESUME_OPTION_PROVIDERS": {"claude_code", "cursor"},
        "NATIVE_FORK_PROVIDERS": {"claude_code", "codex", "opencode"},
        "COMMAND_LINE_USAGE_PROVIDERS": {"claude_code", "antigravity"},
        "SIGN_IN_USAGE_PROVIDERS": {"cursor", "opencode"},
        # Added later, with MCP servers' workflow secrets.
        "MCP_SECRET_PROVIDERS": {"claude_code", "codex", "copilot", "cursor"},
    }
    groups = {
        name: value
        for name, value in vars(provider_groups).items()
        if name.endswith("_PROVIDERS") and isinstance(value, frozenset)
    }
    assert groups == expected
    assert provider_groups.ACCOUNT_ADAPTER_ORDER == ("claude_code", "codex", "grok")
    assert provider_capabilities.IMAGE_ATTACHMENT_PROVIDERS == {
        "codex",
        "claude_code",
        "cursor",
        "copilot",
        "opencode",
        "grok",
    }
    # AcpSubscription's providers are a different list and keep their own name.
    assert ACP_PROVIDERS == {"grok"}


def test_provider_groups_imports_nothing_from_gofer() -> None:
    tree = ast.parse(GROUPS_MODULE.read_text("utf-8"))
    imported = [
        alias.name if isinstance(node, ast.Import) else str(node.module)
        for node in ast.walk(tree)
        if isinstance(node, ast.Import | ast.ImportFrom)
        for alias in node.names
    ]
    assert imported
    assert not [name for name in imported if name.split(".")[0] == "gofer"]


def test_provider_label_names_a_provider_from_its_id() -> None:
    assert provider_groups.provider_label("claude-code") == "Claude Code"
    assert provider_groups.provider_label("claude_code") == "Claude Code"
    assert provider_groups.provider_label(" Codex ") == "Codex"
    assert provider_groups.provider_label("grok") == "Grok"
    assert provider_groups.provider_label("copilot") == "GitHub Copilot"
    assert provider_groups.provider_label("nope", default="The provider") == "The provider"
    assert provider_groups.provider_label("Some-Provider") == "Some-Provider"
    assert provider_groups.provider_label("", default="Claude Code") == "Claude Code"
    assert set(provider_groups.CLI_PROVIDERS) <= set(provider_groups.PROVIDER_LABELS)


def test_provider_names_are_written_only_in_provider_groups() -> None:
    # rattish.provider_fallback.provider_label formats a step summary; it looks up no name.
    found = []
    for path in sorted(SOURCE.rglob("*.py")):
        if path == GROUPS_MODULE:
            continue
        source = path.read_text("utf-8")
        where = path.relative_to(SOURCE.parent.parent)
        if '"GitHub Copilot"' in source:
            found.append(f"{where}: types out the name GitHub Copilot")
        if path.name == "provider_fallback.py":
            continue
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.FunctionDef) and node.name in {
                "provider_name",
                "provider_label",
                "provider_display_name",
            }:
                found.append(f"{where}:{node.lineno}: defines {node.name}")
    assert not found, "Use gofer.core.provider_groups.provider_label: " + "; ".join(found)
