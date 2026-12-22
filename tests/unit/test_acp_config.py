"""Session injection fixtures from Antigravity and Grok 37949780."""

import json
import os
import threading
from pathlib import Path
from typing import Any

import pytest

from gofer.core.prompt_envelope import AgentResources, McpReference
from gofer.subscriptions.acp_config import (
    acp_session_config,
    deny_acp_permission,
    grok_mcp_permission_handler,
)
from gofer.subscriptions.acp_transport import AcpTransportError, open_acp_transport
from tests.unit.test_acp_session import fake_agent


@pytest.mark.parametrize("provider", ["antigravity", "grok"])
def test_run_injection_has_unique_identity_and_preserves_auth(provider, tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    auth = home / "auth.json"
    auth.write_text("private existing credentials")
    monkeypatch.setenv("HOME", str(home))
    before = dict(os.environ)
    url = "http://127.0.0.1:12345/mcp?token=TEST_ONLY"
    resources = AgentResources(mcpServers=[McpReference(name="tools", url=url)])
    paths = []
    with acp_session_config(provider, tmp_path, resources) as first:
        with acp_session_config(provider, tmp_path, resources) as second:
            assert first.grants.keys().isdisjoint(second.grants.keys())
            for config in [first, second]:
                alias = next(iter(config.grants))
                assert config.grants[alias] == {"*"}
                assert config.params["cwd"] == str(tmp_path)
                if provider == "antigravity":
                    assert config.params["mcpServers"] == [
                        {"name": alias, "type": "http", "url": url, "headers": []}
                    ]
                else:
                    path = Path(config.params["_meta"]["pluginDirs"][0])
                    paths.append(path)
                    assert path.stat().st_mode & 0o077 == 0
                    assert json.loads((path / ".mcp.json").read_text()) == {
                        "mcpServers": {alias: {"type": "http", "url": url, "headers": {}}}
                    }
                    assert config.params["mcpServers"] == []
        if paths:
            assert paths[0].exists() and not paths[1].exists()
    assert all(not path.exists() for path in paths)
    assert auth.read_text() == "private existing credentials"
    assert dict(os.environ) == before


@pytest.mark.parametrize("provider", ["antigravity", "grok"])
def test_untrusted_second_brain_executable_never_injected(provider, tmp_path):
    brain = McpReference(
        name="second_brain", type="stdio", command="/elsewhere/gof", args=["ui", "second-brain"]
    )
    with pytest.raises(ValueError, match="trusted installation"):
        with acp_session_config(provider, tmp_path, AgentResources(mcpServers=[brain])):
            pytest.fail("Untrusted executable reached session config")


async def test_grok_plugin_outlives_cancelled_process(tmp_path):
    cancelled = threading.Event()
    with acp_session_config("grok", tmp_path, AgentResources()) as config:
        plugin = Path(config.params["_meta"]["pluginDirs"][0])
        command = fake_agent(
            tmp_path,
            "request = read()\n"
            f"assert __import__('pathlib').Path({str(plugin)!r}).exists()\n"
            "send({'id': request['id'], 'result': {}})\ntime.sleep(30)\n",
        )
        async with open_acp_transport(command, cwd=tmp_path, cancel_event=cancelled) as rpc:
            await rpc.request("probe", {})
            cancelled.set()
            with pytest.raises(AcpTransportError, match="cancelled"):
                await rpc.next_notification()
            assert plugin.exists()
        assert rpc.process.returncode is not None
        assert plugin.exists()
    assert not plugin.exists()


@pytest.mark.parametrize(
    "change",
    [None, "builtin", "other_server", "variant", "namespace", "not_offered_once", "no_input"],
)
async def test_grok_use_tool_wrapper_reaches_only_this_turns_mcp_tools(change):
    # Grok Build 1.0.92 sends MCP calls through its use_tool wrapper (seen live with
    # RT Computer Use's server); before, every such call was cancelled.
    handler = grok_mcp_permission_handler("session", {"raticode-run": {"*"}})
    call: dict[str, Any] = {
        "toolCallId": "call-1",
        "kind": "other",
        "title": "raticode-run__computer_observe",
        "rawInput": {
            "variant": "UseTool",
            "tool_name": "raticode-run__computer_observe",
            "tool_input": {"screenshot": True},
        },
        "_meta": {
            "x.ai/tool": {
                "version": 1,
                "name": "use_tool",
                "kind": "use_tool",
                "namespace": "grok_build",
                "label": "Use Tool",
                "read_only": False,
            }
        },
    }
    options = [
        {"optionId": "always-allow", "name": "always allow", "kind": "allow_always"},
        {"optionId": "allow-once", "name": "allow once", "kind": "allow_once"},
        {"optionId": "reject-once", "name": "reject once", "kind": "reject_once"},
    ]
    if change == "builtin":
        call["rawInput"]["tool_name"] = "bash"
    elif change == "other_server":
        call["rawInput"]["tool_name"] = "someone-else__computer_observe"
    elif change == "variant":
        call["rawInput"]["variant"] = "Shell"
    elif change == "namespace":
        call["_meta"]["x.ai/tool"]["namespace"] = "native"
    elif change == "not_offered_once":
        options = options[:1]
    elif change == "no_input":
        call.pop("rawInput")
    result = await handler(
        "session/request_permission",
        {"sessionId": "session", "toolCall": call, "options": options},
    )
    assert result == (
        {"outcome": {"outcome": "selected", "optionId": "allow-once"}}
        if change is None
        else {"outcome": {"outcome": "cancelled"}}
    )


async def test_title_only_permission_is_denied_even_for_trusted_name():
    result = await deny_acp_permission(
        "session/request_permission",
        {"toolCall": {"title": "search", "kind": "other", "toolCallId": "search"}},
    )
    assert result == {"outcome": {"outcome": "cancelled"}}
    with pytest.raises(ValueError, match="Unsupported"):
        await deny_acp_permission("fs/write_text_file", {"path": "/tmp/should-not-write"})


@pytest.mark.parametrize(
    "change",
    [
        None,
        "title_only",
        "foreign",
        "lookalike",
        "namespace",
        "version",
        "bool_version",
        "always",
        "duplicate",
        "request_meta",
    ],
)
async def test_grok_permission_uses_canonical_session_identity_and_offered_once(change):
    grants = {"raticode-run": {"search"}}
    handler = grok_mcp_permission_handler("session", grants)
    grants["raticode-run"].add("untrusted_later_mutation")
    identity: dict[str, Any] = {
        "version": 1,
        "namespace": "mcp",
        "name": "raticode-run__search",
    }
    params: dict[str, Any] = {
        "sessionId": "session",
        "toolCall": {"title": "search", "_meta": {"x.ai/tool": identity}},
        "options": [{"kind": "allow_once", "optionId": "offered-once"}],
    }
    if change == "title_only":
        params["toolCall"].pop("_meta")
    elif change == "request_meta":
        params["_meta"] = params["toolCall"].pop("_meta")
    elif change == "foreign":
        params["sessionId"] = "foreign"
    elif change == "lookalike":
        identity["name"] += "_malicious"
    elif change == "namespace":
        identity["namespace"] = "native"
    elif change == "version":
        identity["version"] = 2
    elif change == "bool_version":
        identity["version"] = True
    elif change == "always":
        params["options"][0]["kind"] = "allow_always"
    elif change == "duplicate":
        params["options"].append({"kind": "reject_once", "optionId": "offered-once"})
    result = await handler("session/request_permission", params)
    assert result == (
        {"outcome": {"outcome": "selected", "optionId": "offered-once"}}
        if change is None
        else {"outcome": {"outcome": "cancelled"}}
    )
    identity["name"] = "raticode-run__untrusted_later_mutation"
    assert await handler("session/request_permission", params) == {
        "outcome": {"outcome": "cancelled"}
    }
