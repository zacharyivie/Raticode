"""Synthetic fixtures from Cursor docs and OpenCode v1.18.31, not live captures."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest

from gofer.core.prompt_envelope import AgentResources
from gofer.core.provider_capabilities import AdditionalCliCapabilityProbe, _is_cursor_agent
from gofer.core.provider_profiles import (
    ProviderProfile,
    ResolvedProviderSettings,
    validate_provider_settings,
)
from gofer.rattish.provider_runtime import default_provider_subscriptions, runtime_subscription_id
from gofer.subscriptions.cli_providers import (
    CliOutput,
    CliSubscription,
    cli_command,
    cli_invocation,
    cli_prompt_input,
    stream_cli,
)
from gofer.ui.chat import ChatProviderError, _build_chat_command


def wire(*records: dict[str, Any]) -> str:
    return "".join(json.dumps(record) + "\n" for record in records)


@pytest.mark.parametrize("width", [1, 7, 10000])
def test_cursor_segments_do_not_repeat_terminal_aggregate(width):
    stdout = wire(
        {"type": "system", "session_id": "cursor-session"},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "Hello "}]}},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "world"}]}},
        {"type": "result", "subtype": "success", "is_error": False, "result": "Hello world"},
    )
    result = CliOutput("cursor")
    emitted = []
    for offset in range(0, len(stdout), width):
        emitted.extend(result.feed(stdout[offset : offset + width]))
    result.finish(0, "")
    assert result.completed and result.text == "Hello world"
    assert "".join(emitted) == result.text
    assert result.session_id == "cursor-session"


def test_cursor_result_only_and_missing_result():
    result = CliOutput("cursor")
    result.feed(wire({"type": "result", "subtype": "success", "result": "Done"}))
    result.finish(0, "")
    assert result.text == "Done" and result.completed
    missing = CliOutput("cursor")
    missing.feed(wire({"type": "system", "session_id": "id"}))
    missing.finish(0, "")
    assert "without a successful result" in (missing.error or "")


def test_opencode_step_is_not_completion_and_duplicate_parts_are_ignored():
    result = CliOutput("opencode")
    result.feed(
        wire({"type": "step_finish", "sessionID": "oc-session", "part": {"reason": "tool-calls"}})
    )
    assert not result.completed
    text = {"type": "text", "sessionID": "oc-session", "part": {"id": "p1", "text": "Done"}}
    result.feed(wire(text, text, {"type": "step_finish", "part": {"reason": "stop"}}))
    result.finish(0, "")
    assert result.text == "Done" and result.completed and result.session_id == "oc-session"


@pytest.mark.parametrize("provider", ["cursor", "opencode"])
@pytest.mark.parametrize("bad", ["{truncated", "[]", "noise\n"])
def test_malformed_wire_is_failure_even_with_zero_exit(provider, bad):
    result = CliOutput(provider)
    result.feed(bad)
    result.finish(0, "")
    assert result.error and not result.completed


def test_error_record_zero_exit_and_session_switch_are_failures():
    result = CliOutput("opencode")
    result.feed(
        wire(
            {"type": "error", "error": {"name": "AuthError", "data": {"message": "Login required"}}}
        )
    )
    result.finish(0, "")
    assert result.error == "Login required"
    result = CliOutput("opencode")
    result.feed(
        wire({"type": "step_start", "sessionID": "one"}, {"type": "step_start", "sessionID": "two"})
    )
    result.finish(0, "")
    assert "session identity" in (result.error or "")


@pytest.mark.parametrize("provider", ["cursor", "copilot", "opencode"])
def test_profiles_runtime_and_exact_multiline_prompt(provider, tmp_path):
    prompt = "Quotes ' \" and\n$(never run this)"
    profile = ProviderProfile(name="custom", subscription=provider, model="vendor/custom")
    assert ProviderProfile.model_validate_json(profile.model_dump_json()).model == "vendor/custom"
    settings = ResolvedProviderSettings(
        subscription=provider, model=profile.model, effort="cli-default"
    )
    validate_provider_settings(settings)
    assert runtime_subscription_id(provider) == provider
    adapter = default_provider_subscriptions()[provider]
    command = adapter._build_command(prompt, [], [], provider_settings=settings)
    assert command[command.index("--model") + 1] == "vendor/custom"
    assert command.count(prompt) == 1
    assert "--resume" not in command and "--session" not in command
    if provider != "copilot":
        with pytest.raises(ValueError, match="effort"):
            validate_provider_settings(
                ResolvedProviderSettings(subscription=provider, effort="high")
            )
    with pytest.raises(ValueError, match="legacy"):
        adapter._build_command(prompt, ["unmapped-tool"], [])


@pytest.mark.parametrize("provider", ["cursor", "copilot", "opencode"])
def test_rem_unsupported_options_fail_instead_of_disappearing(provider, tmp_path):
    if provider not in {"cursor", "copilot"}:
        with pytest.raises(ChatProviderError, match="effort"):
            _build_chat_command(provider, "custom", "prompt", effort="high")
    with pytest.raises(ValueError, match="permission"):
        _build_chat_command(provider, "custom", "prompt", permission_mode="danger-full-access")


@pytest.mark.parametrize(
    "provider,flag", [("cursor", "--image"), ("copilot", "--attachment"), ("opencode", "--file")]
)
def test_rem_delivers_images_using_native_provider_flags(provider, flag, tmp_path):
    paths = [tmp_path / "image with spaces.png", tmp_path / "other.png"]
    command = _build_chat_command(provider, "custom", "exact prompt", image_paths=paths)
    assert all(f"{flag}={path}" in command for path in paths)
    assert command[-1] == "exact prompt"
    if provider == "opencode":
        assert "--thinking" in command
        assert command[-2] == "--"


def test_rem_rejects_images_for_text_only_headless_provider(tmp_path):
    with pytest.raises(ChatProviderError, match="only accepts text.*can.t see attached images"):
        _build_chat_command(
            "antigravity", "cli-default", "prompt", image_paths=[tmp_path / "img.png"]
        )


@pytest.mark.parametrize("effort", ["low", "low-fast", "medium", "medium-fast", "extra-high"])
def test_cursor_effort_reaches_rem_and_subscription_commands(effort):
    settings = ResolvedProviderSettings(
        subscription="cursor", model="cursor-grok-4.5", effort=effort
    )
    validate_provider_settings(settings)
    adapter = default_provider_subscriptions()["cursor"]
    commands = [
        adapter._build_command("prompt", [], [], provider_settings=settings),
        _build_chat_command("cursor", settings.model, "prompt", effort=effort),
    ]
    for command in commands:
        assert command[command.index("--model") + 1] == f"cursor-grok-4.5-{effort}"
        assert "--effort" not in command
        assert "--trust" in command
        assert "--yolo" not in command and "--force" not in command


def http_resources(url: str = "http://localhost:1234/tool", **kwargs: Any) -> AgentResources:
    return AgentResources.model_validate({"mcpServers": [{"name": "tools", "url": url}], **kwargs})


# The Second Brain server is granted its four tools by name, never "*".
BRAIN_CLI = "/opt/raticode/Raticode"
BRAIN_TOOLS = ["rules", "search", "read_note", "save_note"]


def brain_resources(**kwargs: Any) -> AgentResources:
    server = {"name": "second_brain", "type": "stdio", "command": BRAIN_CLI}
    return AgentResources.model_validate(
        {"mcpServers": [{**server, "args": ["ui", "second-brain"]}], **kwargs}
    )


@pytest.mark.parametrize("provider", ["cursor", "copilot", "opencode"])
def test_conversation_tool_free_mode_disables_native_tools(provider):
    with cli_invocation(
        provider, [provider], AgentResources(shell=False, web=False), read_only=True, tool_free=True
    ) as (command, env):
        if provider == "cursor":
            assert command[command.index("--allowed-tools") + 1] == ""
            config = json.loads((Path(env["CURSOR_CONFIG_DIR"]) / "cli-config.json").read_text())
            assert config["permissions"]["allow"] == []
            assert "Mcp(*)" in config["permissions"]["deny"]
        elif provider == "copilot":
            assert command[command.index("--available-tools") + 1] == ""
            assert "read" in [command[i + 1] for i, v in enumerate(command) if v == "--deny-tool"]
        else:
            assert json.loads(env["OPENCODE_PERMISSION"]) == {"*": "deny"}


@pytest.mark.parametrize("provider", ["cursor", "copilot", "opencode"])
@pytest.mark.parametrize("agents", [True, False])
def test_subagents_switch_reaches_native_task_tools(provider, agents):
    with cli_invocation(provider, [provider], AgentResources(agents=agents)) as (command, env):
        if provider == "cursor":
            native = command[command.index("--allowed-tools") + 1].split(",")
            assert ("task_tool_call" in native) is agents
        elif provider == "copilot":
            excluded = [command[i + 1] for i, v in enumerate(command) if v == "--excluded-tools"]
            assert excluded == ([] if agents else ["task"])
        else:
            permission = json.loads(env["OPENCODE_PERMISSION"])
            assert permission["task"] == ("allow" if agents else "deny")
            assert permission["lsp"] == "allow"


@pytest.mark.parametrize("provider", ["copilot", "opencode"])
def test_untrusted_second_brain_executable_rejects_before_spawn(provider):
    with pytest.raises(ValueError, match="trusted"):
        with cli_invocation(
            provider, [provider], brain_resources(), second_brain_cli_path=Path("/elsewhere/gof")
        ):
            pytest.fail("Untrusted executable was granted")


def test_copilot_concurrent_configs_cleanup_and_denials():
    first_url, second_url = "http://localhost:1234/first", "http://localhost:1234/second"
    with cli_invocation("copilot", ["copilot"], http_resources(first_url, shell=False)) as (
        first,
        _,
    ):
        path1 = Path(first[first.index("--additional-mcp-config") + 1][1:])
        first_config = json.loads(path1.read_text())
        alias1 = next(iter(first_config["mcpServers"]))
        assert first_config["mcpServers"][alias1] == {
            "url": first_url,
            "type": "http",
            "tools": ["*"],
        }
        assert first[first.index(alias1) - 1] == "--allow-tool"
        assert "shell" in [first[i + 1] for i, value in enumerate(first) if value == "--deny-tool"]
        with cli_invocation("copilot", ["copilot"], http_resources(second_url)) as (second, _):
            path2 = Path(second[second.index("--additional-mcp-config") + 1][1:])
            assert path2 != path1 and path2.exists()
            assert alias1 not in json.loads(path2.read_text())["mcpServers"]
        assert not path2.exists() and path1.exists()
    assert not path1.exists()


@pytest.mark.parametrize("provider", ["cursor", "copilot", "opencode"])
def test_explicit_read_only_allows_web_and_mcp_but_denies_native_commands_and_edits(provider):
    with cli_invocation(
        provider,
        [provider],
        brain_resources(shell=True, web=True),
        second_brain_cli_path=Path(BRAIN_CLI),
        read_only=True,
    ) as (command, env):
        if provider == "cursor":
            root = Path(command[command.index("--plugin-dir") + 1])
            config = json.loads((root / "config/cli-config.json").read_text())
            assert config["permissions"]["deny"] == ["Write(*)", "Shell(*)"]
            assert "WebFetch(*)" in config["permissions"]["allow"]
            native = command[command.index("--allowed-tools") + 1].split(",")
            assert "web_search_tool_call" in native
            assert "get_mcp_tools_tool_call" in native
            assert not {"edit_tool_call", "delete_tool_call", "shell_tool_call"}.intersection(
                native
            )
        elif provider == "copilot":
            allow = [command[i + 1] for i, arg in enumerate(command) if arg == "--allow-tool"]
            deny = [command[i + 1] for i, arg in enumerate(command) if arg == "--deny-tool"]
            assert {"read", "url"}.issubset(allow)
            assert {"write", "shell"}.issubset(deny)
            assert any(tool.endswith("(search)") for tool in allow)
        else:
            permission = json.loads(env["OPENCODE_PERMISSION"])
            assert permission["edit"] == permission["bash"] == "deny"
            assert (
                permission["read"] == permission["websearch"] == permission["webfetch"] == "allow"
            )
            assert any(
                key.endswith("_search") and value == "allow" for key, value in permission.items()
            )


@pytest.mark.parametrize("provider", ["cursor", "copilot", "opencode"])
def test_a_write_limited_read_only_turn_keeps_its_shell_but_not_its_edits(provider):
    """A reviewer takes its own screenshots with its shell (rem_ui_review). Inside the write
    limit the disk is read-only apart from its own folders, so its shell stays; its tools
    that change files still go."""
    with cli_invocation(
        provider,
        [provider],
        brain_resources(shell=True, web=False),
        second_brain_cli_path=Path(BRAIN_CLI),
        read_only=True,
        write_limited=True,
    ) as (command, env):
        if provider == "cursor":
            root = Path(command[command.index("--plugin-dir") + 1])
            config = json.loads((root / "config/cli-config.json").read_text())
            assert "Shell(*)" in config["permissions"]["allow"]
            assert "Write(*)" in config["permissions"]["deny"]
            assert "Shell(*)" not in config["permissions"]["deny"]
            native = command[command.index("--allowed-tools") + 1].split(",")
            assert "shell_tool_call" in native
            assert not {"edit_tool_call", "delete_tool_call"}.intersection(native)
        elif provider == "copilot":
            allow = [command[i + 1] for i, arg in enumerate(command) if arg == "--allow-tool"]
            deny = [command[i + 1] for i, arg in enumerate(command) if arg == "--deny-tool"]
            assert "shell" in allow and "write" in deny
        else:
            permission = json.loads(env["OPENCODE_PERMISSION"])
            assert permission["bash"] == "allow" and permission["edit"] == "deny"
    # A shell the user turned off stays off.
    with cli_invocation(
        provider,
        [provider],
        brain_resources(shell=False, web=False),
        second_brain_cli_path=Path(BRAIN_CLI),
        read_only=True,
        write_limited=True,
    ) as (command, env):
        if provider == "copilot":
            deny = [command[i + 1] for i, arg in enumerate(command) if arg == "--deny-tool"]
            assert "shell" in deny
        elif provider == "opencode":
            assert json.loads(env["OPENCODE_PERMISSION"])["bash"] == "deny"


def test_copilot_1_0_114_ends_its_json_output_with_a_result_record():
    """Copilot 1.0.114 and later end with assistant.idle and a result record, not
    session.idle; a turn that ended so used to fail as incomplete."""

    def ended(*records: dict[str, Any]) -> CliOutput:
        output = CliOutput("copilot", json_output=True)
        output.feed("".join(json.dumps(r) + "\n" for r in records))
        output.finish(0, "")
        return output

    message = {"type": "assistant.message", "data": {"messageId": "m", "content": "Red."}}
    done = ended(
        message,
        {"type": "assistant.idle", "data": {}, "ephemeral": True},
        {"type": "result", "sessionId": "s", "exitCode": 0, "usage": {"premiumRequests": 1}},
    )
    assert done.error is None and done.completed
    assert ended(message, {"type": "result", "exitCode": 0}).completed
    failed = ended(message, {"type": "result", "exitCode": 1})
    assert not failed.completed and "exit code 1" in str(failed.error)
    stopped = ended(message, {"type": "assistant.idle", "data": {"aborted": True}})
    assert stopped.error == "Copilot turn cancelled"
    assert not ended(message).completed


COPILOT_LIVE = Path(__file__).parents[1] / "fixtures" / "ui_review_live" / "copilot-1.0.122.jsonl"


def copilot_fed(*records: dict[str, Any]) -> CliOutput:
    output = CliOutput("copilot", json_output=True)
    output.feed(wire(*records))
    return output


def copilot_tool_updates(output: CliOutput) -> list[tuple[str, str, str]]:
    """(tool, its path or command, status) for each tool update in the events."""
    updates = []
    for event in output.events:
        trace = event["trace"]
        args = json.loads(trace["input"])
        updates.append((trace["title"], args.get("path") or args["command"], trace["status"]))
    return updates


def test_copilot_1_0_122_recorded_turn_gives_its_answer_and_tool_calls():
    """The real Copilot 1.0.122 run from 2026-12-07: a shell cp, a view of the copied
    file and a view of a file that isn't there, then the answer "Red."."""
    output = CliOutput("copilot", json_output=True)
    shown = output.feed(COPILOT_LIVE.read_text(encoding="utf-8"))

    assert output.text == "Red." and "".join(shown) == "Red."
    assert output.completed is True
    assert output.error is None and output.error_kind is None and output.parse_error is None
    assert output.session_id == "efbfebc1-23a9-43a7-a98f-b431a67a808c"
    cp = "cp {FOLDER}/red-board.png {FOLDER}/taken-board.png"
    assert copilot_tool_updates(output) == [
        ("bash", cp, "running"),
        ("bash", cp, "completed"),
        ("view", "{FOLDER}/taken-board.png", "running"),
        ("view", "{FOLDER}/taken-board.png", "completed"),
        ("view", "{FOLDER}/missing-board.png", "running"),
        ("view", "{FOLDER}/missing-board.png", "failed"),
    ]
    assert output.events[1]["trace"]["exitCode"] == 0
    # This run wrote no assistant.usage records, so no usage is counted today. Its final
    # assistant.message carries outputTokens 6; whether that should count as partial
    # usage is an open Bolster-objective decision, not settled by this test.
    assert output.usage == {}


def test_copilot_usage_counts_each_identified_record_once():
    def usage(identity: str | None, tokens: int) -> dict[str, Any]:
        record: dict[str, Any] = {
            "type": "assistant.usage",
            # Copilot SDK's assistant.usage field names.
            "data": {
                "model": "gpt-test",
                "inputTokens": tokens,
                "outputTokens": tokens // 10,
                "cacheReadTokens": tokens // 2,
            },
        }
        if identity is not None:
            record["id"] = identity
        return record

    output = copilot_fed(usage("u1", 100), usage("u1", 100), usage("u2", 50), usage(None, 7000))
    # u1 counts once, the repeat of u1 and the record without an id count zero times.
    assert output.usage == {
        "input_tokens": 150,
        "output_tokens": 15,
        "cache_read_tokens": 75,
        "total_tokens": 165,
        "source": "provider_metadata",
    }
    assert output.usage_parts == {("copilot", "usage", "u1"), ("copilot", "usage", "u2")}
    assert copilot_fed(usage(None, 7000)).usage == {}


def test_copilot_shutdown_completes_only_when_routine():
    routine = copilot_fed({"type": "session.shutdown", "data": {"shutdownType": "routine"}})
    assert routine.completed is True and routine.error is None

    failed = copilot_fed(
        {
            "type": "session.shutdown",
            "data": {"shutdownType": "error", "errorReason": "Model quota exhausted"},
        }
    )
    assert failed.completed is False
    assert failed.error == "Model quota exhausted"

    session_error = copilot_fed({"type": "session.error", "data": {"message": "Auth expired"}})
    assert session_error.completed is False and session_error.error == "Auth expired"


def test_copilot_aborted_idle_is_a_cancelled_turn():
    output = copilot_fed({"type": "assistant.idle", "data": {"aborted": True}})
    assert output.error == "Copilot turn cancelled" and output.completed is False


def test_copilot_resume_into_another_session_is_a_session_identity_error():
    output = copilot_fed(
        {"type": "session.start", "data": {"sessionId": "s1"}},
        {"type": "session.resume", "data": {"sessionId": "s2"}},
    )
    assert output.error_kind == "session_identity"
    assert output.error == "Provider changed session identity during the turn"

    same = copilot_fed(
        {"type": "session.start", "data": {"sessionId": "s1"}},
        {"type": "session.resume", "data": {"sessionId": "s1"}},
    )
    assert same.error is None and same.error_kind is None and same.session_id == "s1"


def test_copilot_reasoning_is_a_thought():
    output = copilot_fed(
        {"type": "assistant.reasoning", "data": {"reasoningId": "r", "content": "Check it."}}
    )
    assert output.events == [{"type": "thought", "text": "Check it."}]
    assert output.text == ""


def test_copilot_subagent_records_are_ignored():
    output = copilot_fed(
        {"type": "assistant.message", "agentId": "a", "data": {"messageId": "m", "content": "x"}},
        {"type": "assistant.reasoning", "agentId": "a", "data": {"content": "thinking"}},
        {"type": "assistant.usage", "agentId": "a", "id": "u", "data": {"input_tokens": 9}},
        {"type": "session.shutdown", "agentId": "a", "data": {"shutdownType": "error"}},
        {"type": "session.start", "agentId": "a", "data": {"sessionId": "sub"}},
        {"type": "result", "agentId": "a", "exitCode": 0},
    )
    assert output.text == "" and output.events == [] and output.usage == {}
    assert output.records == 0 and output.session_id is None
    assert output.completed is False and output.error is None


def test_opencode_config_preserves_auth_environment_and_exact_tool_grants(monkeypatch):
    monkeypatch.setenv("OPENCODE_CONFIG_CONTENT", json.dumps({"theme": "custom"}))
    monkeypatch.setenv("EXAMPLE_AUTH_TOKEN", "test-value")
    with cli_invocation(
        "opencode",
        ["opencode"],
        brain_resources(shell=False, web=False),
        second_brain_cli_path=Path(BRAIN_CLI),
    ) as (_, env):
        config = json.loads(env["OPENCODE_CONFIG_CONTENT"])
        assert config["theme"] == "custom"
        assert "EXAMPLE_AUTH_TOKEN" not in env  # process utility inherits original environment
        alias = next(iter(config["mcp"]))
        assert config["mcp"][alias] == {
            "type": "local",
            "command": [BRAIN_CLI, "ui", "second-brain"],
        }
        permissions = json.loads(env["OPENCODE_PERMISSION"])
        assert permissions["*"] == permissions["bash"] == permissions["webfetch"] == "deny"
        assert all(permissions[f"{alias}_{tool}"] == "allow" for tool in BRAIN_TOOLS)
        assert alias + "_*" not in permissions


def test_cursor_plugin_contains_only_owned_config_and_cleans_on_failure():
    with pytest.raises(RuntimeError):
        with cli_invocation(
            "cursor",
            ["cursor-agent"],
            brain_resources(web=True),
            second_brain_cli_path=Path(BRAIN_CLI),
        ) as (command, _):
            path = Path(command[command.index("--plugin-dir") + 1])
            manifest = json.loads((path / ".cursor-plugin/plugin.json").read_text())
            config = json.loads((path / ".mcp.json").read_text())
            assert manifest["name"].startswith("raticode-")
            # Cursor's extension loader uses the directory basename for the
            # plugin identity and rejects roots directly under /tmp. The run's folder
            # is in the data folder's provider-configs, which every sandbox hides.
            assert path.parent.parent.name == "provider-configs"
            assert path.name == manifest["name"]
            assert next(iter(config["mcpServers"].values())) == {
                "command": BRAIN_CLI,
                "args": ["ui", "second-brain"],
                "enabledTools": BRAIN_TOOLS,
            }
            raise RuntimeError("spawn failed")
    assert not path.parent.exists()
    with cli_invocation("cursor", ["cursor-agent"], AgentResources(shell=False, web=False)) as (
        command,
        env,
    ):
        assert "--disable-project-configs" in command
        native = command[command.index("--allowed-tools") + 1]
        assert "shell_tool_call" not in native and "fetch_tool_call" not in native
        assert "get_mcp_tools_tool_call" in native.split(",")
        config = json.loads((Path(env["CURSOR_CONFIG_DIR"]) / "cli-config.json").read_text())
        assert config["permissions"]["deny"] == ["Shell(*)", "WebFetch(*)"]


@pytest.mark.parametrize("provider", ["cursor", "opencode"])
def test_second_brain_tools_match_native_provider_permissions(provider, tmp_path):
    from gofer.ui.second_brain import with_second_brain

    cli = tmp_path / "gof"
    workflow = with_second_brain(
        {
            "remSecondBrain": {"enabled": True, "root": str(tmp_path)},
            "remResources": {"shell": False, "web": False},
        },
        cli,
    )
    assert workflow is not None
    resources = AgentResources.model_validate(workflow["remResources"])
    expected_tools = ["rules", "search", "read_note", "save_note"]
    with cli_invocation(provider, [provider], resources, second_brain_cli_path=cli) as (
        command,
        env,
    ):
        if provider == "cursor":
            root = Path(command[command.index("--plugin-dir") + 1])
            servers = json.loads((root / ".mcp.json").read_text())["mcpServers"]
            alias, server = next(iter(servers.items()))
            assert server["command"] == str(cli)
            assert server["enabledTools"] == expected_tools
            config = json.loads((Path(env["CURSOR_CONFIG_DIR"]) / "cli-config.json").read_text())
            # Mirror the native loader, which takes the plugin name from its
            # folder, not the manifest. A mismatch silently denies MCP calls.
            namespace = f"plugin-{root.name}-{alias}"
            assert [p for p in config["permissions"]["allow"] if p.startswith("Mcp(")] == [
                f"Mcp({namespace}:{tool})" for tool in expected_tools
            ]
            assert config["permissions"]["deny"] == ["Shell(*)", "WebFetch(*)"]
            assert "--approve-mcps" not in command
        else:
            servers = json.loads(env["OPENCODE_CONFIG_CONTENT"])["mcp"]
            alias, server = next(iter(servers.items()))
            assert server["command"] == [str(cli), *resources.mcpServers[0].args]
            permissions = json.loads(env["OPENCODE_PERMISSION"])
            assert {key for key in permissions if key.startswith(alias)} == {
                f"{alias}_{tool}" for tool in expected_tools
            }
            assert all(permissions[f"{alias}_{tool}"] == "allow" for tool in expected_tools)
            assert permissions["*"] == permissions["bash"] == permissions["webfetch"] == "deny"


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["cursor", "copilot", "opencode"])
async def test_adapter_cancellation_and_nonzero_exit_keep_partial_text(
    provider, monkeypatch, tmp_path
):
    cancelled = threading.Event()

    async def fake(*args, **kwargs):
        content = (
            "partial"
            if provider == "copilot"
            else wire(
                {"type": "assistant", "message": {"content": [{"type": "text", "text": "partial"}]}}
            )
            if provider == "cursor"
            else wire({"type": "text", "part": {"text": "partial"}})
        )
        yield {"type": "chunk", "stream": "stdout", "text": content}
        cancelled.set()
        yield {"type": "exit", "stream": None, "returncode": 130}

    async def check(*args):
        return None

    monkeypatch.setattr("gofer.subscriptions.cli_providers.check_cursor_plugins", check)
    monkeypatch.setattr("gofer.subscriptions.cli_providers.stream_subprocess", fake)
    result = await CliSubscription(provider).execute(
        "real prompt", tmp_path, [], [], {}, cancel_event=cancelled
    )
    assert not result.success and result.output == "partial" and result.exit_code == 130


@pytest.mark.asyncio
async def test_stream_never_succeeds_on_auth_failure(monkeypatch, tmp_path):
    async def fake(*args, **kwargs):
        yield {"type": "chunk", "stream": "stderr", "text": "Authentication required"}
        yield {"type": "exit", "stream": None, "returncode": 1}

    monkeypatch.setattr("gofer.subscriptions.cli_providers.stream_subprocess", fake)
    events = [event async for event in stream_cli(["copilot"], "copilot", cwd=tmp_path, env={})]
    assert events[-1]["type"] == "error" and events[-1]["error"] == "Authentication required"


def test_generic_agent_must_identify_as_cursor(monkeypatch):
    class Help:
        returncode = 0
        stdout = "Unrelated agent utility"

    monkeypatch.setattr("subprocess.run", lambda *a, **kw: Help())
    assert not _is_cursor_agent("/example/agent")
    Help.stdout = "Start the Cursor Agent"
    assert _is_cursor_agent("/example/agent")


@pytest.mark.asyncio
async def test_opencode_models_are_full_ids(monkeypatch):
    async def probe(command):
        return 0, "openai/custom-model\nanthropic/other\nnot a model", ""

    monkeypatch.setattr("gofer.core.provider_capabilities._run_probe", probe)
    result = await AdditionalCliCapabilityProbe("opencode")._discover_available(
        "opencode", "1.18.31"
    )
    assert [model.id for model in result.models] == ["openai/custom-model", "anthropic/other"]
    assert result.supports_custom_model


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["cursor", "copilot", "opencode"])
async def test_rattish_compile_preflight_runtime_selects_actual_adapter(
    provider, tmp_path, monkeypatch
):
    from gofer.rattish.compiler import CompileContext, RattishCompiler
    from gofer.rattish.preflight import run_preflight
    from gofer.rattish.provider_contracts import load_provider_contracts
    from gofer.rattish.runtime import execute_node

    root = Path(__file__).parents[2] / "rattish"
    compiler = RattishCompiler.from_paths(
        schema_root=root / "schemas", contract_paths=[root / "contracts/agent.json"]
    )
    providers = load_provider_contracts(
        root / "schemas/provider-contract.schema.json", (root / "providers").glob("*.json")
    )
    source = (
        "Rattish: 1\nWorkflow:\n  name: CLI test\nNode run:\n  type: agent\n"
        f"  provider: {provider}\n  model: vendor/custom\n  prompt: Preserve this exact goal\n"
    )
    ir = compiler.compile(
        source, CompileContext("cli-test", tmp_path, provider_contracts=providers)
    ).ir
    seen = []

    async def fake(command, **kwargs):
        # Cursor and OpenCode receive the prompt on stdin.
        seen.append([*command, (kwargs.get("stdin") or b"").decode()])
        output = (
            "Done"
            if provider == "copilot"
            else wire({"type": "result", "subtype": "success", "result": "Done"})
            if provider == "cursor"
            else wire({"type": "text", "part": {"text": "Done"}})
        )
        yield {"type": "chunk", "stream": "stdout", "text": output}
        yield {"type": "exit", "stream": None, "returncode": 0}

    async def check(*args):
        pass

    monkeypatch.setattr("gofer.subscriptions.cli_providers.stream_subprocess", fake)
    monkeypatch.setattr("gofer.subscriptions.cli_providers.check_cursor_plugins", check)
    monkeypatch.setattr(
        "gofer.subscriptions.cli_providers.resolve_provider_executable", lambda p: p
    )
    subscriptions = {provider: CliSubscription(provider)}
    report = run_preflight(ir, subscriptions=subscriptions, data_dir=tmp_path / "data")
    assert report.ready, report
    result = await execute_node(ir, "run", subscriptions=subscriptions, data_dir=tmp_path / "data")
    assert result.outcome == "success", result
    assert seen[0][seen[0].index("--model") + 1] == "vendor/custom"
    assert any("Preserve this exact goal" in arg for arg in seen[0])
    monkeypatch.setattr(
        "gofer.subscriptions.cli_providers.resolve_provider_executable", lambda p: None
    )
    assert not run_preflight(ir, subscriptions=subscriptions, data_dir=tmp_path / "data").ready


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "version",
    ["2026.09.09", "2026.09.18-9a7762b", "2099.01.01-new", "1.0", ""],
)
async def test_cursor_resource_check_does_not_gate_builds(version, monkeypatch):
    from gofer.subscriptions.cli_providers import check_cursor_plugins

    commands = []

    async def probe(command, **kwargs):
        commands.append(command)
        return (
            0,
            version if command[-1] == "--version" else "Start the Cursor Agent --plugin-dir",
            "",
        )

    monkeypatch.setattr("gofer.subscriptions.cli_providers.run_subprocess", probe)
    monkeypatch.delenv("CURSOR_ENABLE_BEDROCK", raising=False)
    monkeypatch.delenv("CURSOR_LOCAL_AGENT_BASE_URL", raising=False)
    await check_cursor_plugins("cursor-agent")
    assert commands == [["cursor-agent", "--help"]]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "help_code, help_text, env_name, message",
    [
        (1, "Start the Cursor Agent --plugin-dir", None, "must support --plugin-dir"),
        (0, "Start the Cursor Agent", None, "must support --plugin-dir"),
        (0, "Other CLI --plugin-dir", None, "must support --plugin-dir"),
        (0, "Start the Cursor Agent --plugin-dir", "CURSOR_ENABLE_BEDROCK", "normal mode"),
        (0, "Start the Cursor Agent --plugin-dir", "CURSOR_LOCAL_AGENT_BASE_URL", "normal mode"),
    ],
)
async def test_cursor_resource_check_preserves_capability_guards(
    help_code, help_text, env_name, message, monkeypatch
):
    from gofer.subscriptions.cli_providers import check_cursor_plugins

    async def probe(command, **kwargs):
        return help_code, help_text, ""

    monkeypatch.setattr("gofer.subscriptions.cli_providers.run_subprocess", probe)
    monkeypatch.delenv("CURSOR_ENABLE_BEDROCK", raising=False)
    monkeypatch.delenv("CURSOR_LOCAL_AGENT_BASE_URL", raising=False)
    if env_name:
        monkeypatch.setenv(env_name, "1")
    with pytest.raises(ValueError, match=message):
        await check_cursor_plugins("cursor-agent")


def test_catalog_publishes_default_only_permissions_for_new_providers():
    from gofer.core.provider_capabilities import ProviderCapability

    for provider in ("cursor", "copilot", "opencode"):
        payload = ProviderCapability(
            id=provider, display_name=provider, available=False, discovery_status="missing"
        ).to_ui_payload()
        assert payload["permissionModes"] == [{"id": "default", "displayName": "CLI default"}]
        assert payload["defaultPermissionMode"] == "default"


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["cursor", "copilot", "opencode"])
@pytest.mark.parametrize("scope", ["project", "global"])
async def test_rem_stream_and_nonstream_preserve_context_and_cleanup(
    provider, scope, tmp_path, monkeypatch
):
    from gofer.ui import chat

    working_dir = tmp_path if scope == "project" else None
    expected_cwd = tmp_path if scope == "project" else tmp_path / "data"
    expected_cwd.mkdir(exist_ok=True)
    seen = []
    paths = []

    async def check(*args, **kwargs):
        pass

    async def fake(command, **kwargs):
        # Cursor and OpenCode receive the prompt on stdin.
        seen.append([*command, (kwargs.get("stdin") or b"").decode()])
        if provider == "cursor":
            assert "--trust" in command
            assert kwargs["cwd"] == expected_cwd
            path = Path(command[command.index("--plugin-dir") + 1])
            assert path.exists()
            paths.append(path)
            permissions = json.loads((path / "config/cli-config.json").read_text())["permissions"]
            assert {"Write(*)", "Shell(*)"}.issubset(permissions["allow"])
            assert not {"Write(*)", "Shell(*)"}.intersection(permissions["deny"])
            stdout = wire(
                {
                    "type": "result",
                    "subtype": "success",
                    "session_id": "cursor-only",
                    "result": "Answer",
                }
            )
        elif provider == "copilot":
            path = Path(command[command.index("--additional-mcp-config") + 1][1:])
            assert path.exists()
            paths.append(path)
            stdout = "Answer"
            allow = [command[i + 1] for i, arg in enumerate(command) if arg == "--allow-tool"]
            assert {"write", "shell"}.issubset(allow)
        else:
            config = json.loads(kwargs["env"]["OPENCODE_CONFIG_CONTENT"])
            assert "mcp" in config
            permissions = json.loads(kwargs["env"]["OPENCODE_PERMISSION"])
            assert permissions["edit"] == permissions["bash"] == "allow"
            stdout = wire(
                {"type": "text", "sessionID": "opencode-only", "part": {"text": "Answer"}}
            )
        yield {"type": "chunk", "stream": "stdout", "text": stdout[:3]}
        yield {"type": "chunk", "stream": "stdout", "text": stdout[3:]}
        yield {"type": "exit", "stream": None, "returncode": 0}

    async def probe(command, **kwargs):
        return (
            0,
            "2026.09.15-d2fe57e"
            if command[-1] == "--version"
            else "Start the Cursor Agent --plugin-dir",
            "",
        )

    monkeypatch.setattr("gofer.subscriptions.cli_providers.run_subprocess", probe)
    monkeypatch.delenv("CURSOR_ENABLE_BEDROCK", raising=False)
    monkeypatch.delenv("CURSOR_LOCAL_AGENT_BASE_URL", raising=False)
    monkeypatch.setattr(chat, "validate_provider_selection_async", check)
    monkeypatch.setattr(chat, "resolve_provider_executable", lambda p: p)
    monkeypatch.setattr(chat, "ensure_local_gofer_cli", lambda data: tmp_path / "gof")
    monkeypatch.setattr("gofer.subscriptions.cli_providers.stream_subprocess", fake)
    messages = [
        {"role": "user", "body": "Remember this earlier goal"},
        {"role": "assistant", "body": "Existing progress"},
        {"role": "user", "body": "Now continue"},
    ]
    events = [
        event
        async for event in chat.stream_workflow_chat(
            provider,
            "custom/model",
            messages,
            {
                "remThreads": {"global": scope == "global", "projects": []},
                "remResources": {"shell": True},
            },
            working_dir=working_dir,
            data_dir=tmp_path / "data",
            agent_instructions="Keep this persona",
        )
    ]
    assert events[-1]["type"] == "final" and events[-1]["message"]["body"] == "Answer"
    assert events[-1]["sessionId"] == (None if provider == "copilot" else provider + "-only")
    assert all(not path.exists() for path in paths)
    prompt = next(arg for arg in seen[-1] if "Remember this earlier goal" in arg)
    assert (
        "Existing progress" in prompt and "Now continue" in prompt and "Keep this persona" in prompt
    )
    assert "--resume" not in seen[-1] and "--session" not in seen[-1]
    result = await chat.run_workflow_chat(
        provider,
        "custom/model",
        messages,
        None,
        working_dir=working_dir,
        data_dir=tmp_path / "data",
    )
    assert result["message"]["body"] == "Answer"
    assert all(not path.exists() for path in paths)


@pytest.mark.parametrize("effort", ["low", "medium", "high", "xhigh", "max"])
def test_copilot_effort_reaches_rem_and_subscription(effort):
    settings = ResolvedProviderSettings(subscription="copilot", model="gpt-test", effort=effort)
    validate_provider_settings(settings)
    adapter = default_provider_subscriptions()["copilot"]
    for command in (
        adapter._build_command("prompt", [], [], provider_settings=settings),
        _build_chat_command("copilot", settings.model, "prompt", effort=effort),
    ):
        assert command[command.index("--reasoning-effort") + 1] == effort
        assert command[command.index("--model") + 1] == "gpt-test"


@pytest.mark.asyncio
@pytest.mark.parametrize("exit_code", [0, 1])
async def test_copilot_reply_chunks_are_not_thoughts(monkeypatch, tmp_path, exit_code):
    chunks = ["Hi", "! I'm Rem. I can help", " you build,", "\nedit workflows."]

    async def fake(command, **kwargs):
        assert command[command.index("--add-dir") + 1] == str(tmp_path.resolve())
        assert "--allow-all-tools" not in command
        assert "--allow-all-paths" not in command
        assert "--silent" in command
        for chunk in chunks:
            yield {"type": "chunk", "stream": "stdout", "text": chunk}
        yield {"type": "exit", "stream": None, "returncode": exit_code}

    monkeypatch.setattr("gofer.subscriptions.cli_providers.stream_subprocess", fake)
    events = [
        event
        async for event in stream_cli(
            cli_command("copilot", "hi", executable="copilot"),
            "copilot",
            cwd=tmp_path,
            env={},
        )
    ]
    assert len(events) == 1
    assert events[0]["type"] == ("final" if exit_code == 0 else "error")
    assert events[0]["message"]["body"] == "".join(chunks)


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["cursor", "opencode"])
@pytest.mark.parametrize("width", [1, 9, 10000])
async def test_stream_preserves_progress_and_tools_without_repeating_final(
    monkeypatch, tmp_path, provider, width
):
    if provider == "cursor":
        started = {
            "type": "tool_call",
            "subtype": "started",
            "call_id": "read-1",
            "tool_call": {"readToolCall": {"args": {"path": "note.txt"}}},
        }
        completed = {
            **started,
            "subtype": "completed",
            "tool_call": {
                "readToolCall": {
                    "args": {"path": "note.txt"},
                    "result": {"success": {"content": "notes"}},
                }
            },
        }
        records = [
            {
                "type": "assistant",
                "message": {
                    "id": "progress",
                    "content": [{"type": "text", "text": "Reading notes."}],
                },
            },
            started,
            started,
            completed,
            completed,
            {
                "type": "assistant",
                "message": {"id": "answer-1", "content": [{"type": "text", "text": "Hello "}]},
            },
            {
                "type": "assistant",
                "message": {"id": "answer-2", "content": [{"type": "text", "text": "world"}]},
            },
            {"type": "result", "subtype": "success", "result": "Reading notes.Hello world"},
        ]
    else:
        completed = {
            "type": "tool_use",
            "part": {
                "id": "tool-part",
                "callID": "read-1",
                "tool": "read",
                "state": {"status": "completed", "input": {"path": "note.txt"}, "output": "notes"},
            },
        }
        reasoning = {
            "type": "reasoning",
            "part": {"id": "reason-1", "text": "Check the notes first."},
        }
        records = [
            reasoning,
            reasoning,
            {"type": "text", "part": {"id": "progress", "text": "Reading notes."}},
            completed,
            completed,
            {"type": "text", "part": {"id": "answer-1", "text": "Hello "}},
            {"type": "text", "part": {"id": "answer-2", "text": "world"}},
        ]
    # Include a terminal line without a newline to exercise the finish drain.
    stdout = wire(*records).rstrip("\n")

    async def fake(command, **kwargs):
        for offset in range(0, len(stdout), width):
            yield {"type": "chunk", "stream": "stdout", "text": stdout[offset : offset + width]}
        yield {"type": "exit", "returncode": 0}

    monkeypatch.setattr("gofer.subscriptions.cli_providers.stream_subprocess", fake)
    events = [e async for e in stream_cli([provider], provider, cwd=tmp_path, env={})]
    assert events[-1]["type"] == "final"
    assert events[-1]["message"]["body"] == "Hello world"
    tools = [e["trace"] for e in events if e.get("trace")]
    assert len(tools) == (2 if provider == "cursor" else 1)
    assert {tool["id"] for tool in tools} == {"read-1"}
    assert json.loads(tools[-1]["input"]) == {"path": "note.txt"}
    assert "notes" in tools[-1]["output"]
    answer_chunks = [e for e in events if e.get("deltaStreamId") and e["text"] != "Reading notes."]
    assert "".join(e["text"] for e in answer_chunks) == "Hello world"
    assert len({e["deltaStreamId"] for e in answer_chunks}) == 1
    if provider == "opencode":
        assert [e["text"] for e in events if e.get("text") == "Check the notes first."] == [
            "Check the notes first."
        ]


@pytest.mark.parametrize("provider", ["cursor", "copilot", "opencode"])
def test_long_cli_prompts_move_to_stdin(provider):
    # Linux rejects any single argument over 128 KB with "Argument list too long".
    prompt = "START-" + "Large context " * 20000
    args, stdin = cli_prompt_input(provider, cli_command(provider, prompt, executable="cli"))
    assert stdin == prompt.encode("utf-8")
    assert "-p" not in args and max(map(len, args)) < 8192


def test_short_copilot_prompts_go_on_stdin_too():
    # Any local account can read a command line; prompts carry memories and chats.
    command = cli_command("copilot", "Short prompt", executable="copilot")
    args, stdin = cli_prompt_input("copilot", command)
    assert stdin == b"Short prompt"
    assert "-p" not in args and "Short prompt" not in args


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["cursor", "opencode"])
async def test_cli_prompt_reaches_real_child_stdin(provider, tmp_path):
    script = tmp_path / "fake_cli.py"
    script.write_text(
        "import json, sys\n"
        "assert max(map(len, sys.argv)) < 8192\n"
        "prompt = sys.stdin.read()\n"
        "assert prompt.startswith('START-') and len(prompt) > 200000\n"
        "print(json.dumps({'type': 'result', 'subtype': 'success', 'result': str(len(prompt)),"
        " 'session_id': 's1'}))\n"
    )
    prompt = "START-" + "Large context " * 20000
    args, stdin = cli_prompt_input(provider, cli_command(provider, prompt, executable="cli"))
    events = [
        event
        async for event in stream_cli(
            ["python3", str(script), *args[1:]],
            "cursor",
            cwd=tmp_path,
            env={"PATH": "/usr/bin:/bin"},
            stdin=stdin,
        )
    ]
    assert events[-1]["type"] == "final", events[-1]
    assert events[-1]["message"]["body"] == str(len(prompt))


@pytest.mark.asyncio
async def test_execute_fails_with_stop_text_when_run_limit_stopped_the_call(monkeypatch, tmp_path):
    class Stopped:
        observer = None
        stopped = True

        def __init__(self, provider, model, cancel_event):
            self.cancel_event = cancel_event

        def stop_message(self):
            return "This run reached its token limit."

    async def fake(*args, **kwargs):
        yield {"type": "chunk", "stream": "stdout", "text": "answer"}
        yield {"type": "exit", "stream": None, "returncode": 0}

    monkeypatch.setattr("gofer.subscriptions.cli_providers.LiveCall", Stopped)
    monkeypatch.setattr("gofer.subscriptions.cli_providers.stream_subprocess", fake)
    result = await CliSubscription("copilot").execute("real prompt", tmp_path, [], [], {})
    assert not result.success
    assert result.output == result.message == "This run reached its token limit."
    assert result.exit_code == 0


# Every Cursor and Copilot argv, environment key and config file a turn with Raticode's
# Second Brain server and one secret-keyed server gets, per tool mode, as checked in.
PINNED_INVOCATIONS = Path(__file__).parents[1] / "fixtures/cli-mcp-invocations.json"
PINNED_MODES: dict[str, dict[str, Any]] = {
    "read-only": {"shell": False, "web": False, "read_only": True},
    "write": {"shell": False, "web": False},
    "shell": {"shell": True, "web": False},
    "web": {"shell": False, "web": True},
    "tool-free": {"shell": False, "web": False, "read_only": True, "tool_free": True},
}


def pinned_invocation(provider: str, mode: str, tmp_path: Path) -> dict[str, Any]:
    switches = dict(PINNED_MODES[mode])
    brain = {"name": "second_brain", "type": "stdio", "command": BRAIN_CLI}
    resources = AgentResources.model_validate(
        {
            "shell": switches.pop("shell"),
            "web": switches.pop("web"),
            "mcpServers": [
                {**brain, "args": ["ui", "second-brain"]},
                {
                    "name": "search",
                    "url": "https://search.example/mcp",
                    "secretHeaders": [{"header": "X-Api-Key", "secret": "SEARCH_KEY"}],
                },
            ],
        }
    )
    resources.mcpServers[1] = resources.mcpServers[1].with_secret_values(
        {"X-Api-Key": "search-key-value"}
    )
    session = tmp_path / "session"

    def files() -> dict[str, Any]:
        return {
            str(path.relative_to(session)): json.loads(path.read_text())
            for path in sorted(session.rglob("*"))
            if path.is_file()
        }

    with cli_invocation(
        provider,
        [provider],
        resources,
        env={"KEEP": "1"},
        second_brain_cli_path=Path(BRAIN_CLI),
        session_dir=session,
        **switches,
    ) as (command, env):
        written = files()
        record = {"argv": command, "env": sorted(env), "files": written}
        if "CURSOR_CONFIG_DIR" in env:
            record["CURSOR_CONFIG_DIR"] = env["CURSOR_CONFIG_DIR"]
    record["kept"] = sorted(files())
    pinned: dict[str, Any] = json.loads(
        json.dumps(record, ensure_ascii=False).replace(str(session), "<session>")
    )
    return pinned


@pytest.mark.parametrize("mode", list(PINNED_MODES))
@pytest.mark.parametrize("provider", ["cursor", "copilot"])
def test_cursor_and_copilot_invocations_match_pinned_argv_and_config(provider, mode, tmp_path):
    expected = json.loads(PINNED_INVOCATIONS.read_text())[provider][mode]
    actual = pinned_invocation(provider, mode, tmp_path)
    assert actual == expected
    # Key order too: each file's text is exactly json.dumps of what it holds.
    assert json.dumps(actual) == json.dumps(expected)
