"""MCP servers in Rem's list take keys from saved workflow secrets, off the command line.

Any account on the computer can read a process's arguments. A server's key comes from a
saved workflow secret that Rem's MCP list names; Codex gets the value only in its own
environment and Claude Code, Cursor and Copilot only in a file this account alone can
read. A server whose secret is missing is left out of the turn.
"""

from __future__ import annotations

import json
import logging
import shutil
import stat
import tomllib
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from typer.testing import CliRunner

from gofer.cli.main import app
from gofer.core import rem_library
from gofer.core.mcp_secrets import with_mcp_secrets
from gofer.core.prompt_envelope import (
    CODEX_MCP_SECRET_ENV_PREFIX,
    AgentResources,
    McpReference,
    codex_mcp_env,
    codex_mcp_server_names,
    resource_cli_args,
)
from gofer.rattish import workflow_secrets
from gofer.subscriptions.cli_providers import cli_invocation
from gofer.ui import chat

SEARCH_KEY = "sk-search-0b7c41"
GITHUB_KEY = "ghp_local-9d3e22"


class _MemoryKeychain:
    def __init__(self) -> None:
        self.items: dict[str, str] = {}

    def get(self, account: str) -> str | None:
        return self.items.get(account)

    def put(self, account: str, value: str) -> None:
        self.items[account] = value

    def delete(self, account: str) -> None:
        self.items.pop(account, None)


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A data folder whose Rem MCP list has an HTTP and a local server with secret keys."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    keychain = _MemoryKeychain()
    monkeypatch.setattr(workflow_secrets, "_secret_store", lambda: keychain)
    workflow_secrets._cache.clear()
    folder = tmp_path / "data"
    folder.mkdir()
    workflow_secrets.save_workflow_secret("SEARCH_KEY", SEARCH_KEY, folder)
    workflow_secrets.save_workflow_secret("GITHUB_TOKEN", GITHUB_KEY, folder)
    rem_library.save_mcp_server(
        folder,
        {
            "name": "search",
            "type": "http",
            "url": "https://search.example/mcp",
            "secretHeaders": [{"header": "X-Api-Key", "secret": "SEARCH_KEY"}],
        },
    )
    rem_library.save_mcp_server(
        folder,
        {
            "name": "github",
            "type": "stdio",
            "command": "github-mcp-server",
            "args": ["stdio"],
            "secretEnv": [{"name": "GITHUB_PERSONAL_ACCESS_TOKEN", "secret": "GITHUB_TOKEN"}],
        },
    )
    return folder


def _workflow(data_dir: Path, *names: str) -> dict[str, Any]:
    project = data_dir.parent / "project"
    project.mkdir(exist_ok=True)
    servers = [{"name": name, "library": True} for name in names or ("search", "github")]
    return {"projectRoot": str(project), "remResources": {"mcpServers": servers}}


def _turn_resources(data_dir: Path, provider: str, *names: str) -> AgentResources:
    """What a chat turn hands its provider: library links resolved, secrets read."""
    workflow = rem_library.with_library_resources(_workflow(data_dir, *names), data_dir)
    assert workflow is not None
    resources = AgentResources.model_validate(workflow["remResources"])
    return with_mcp_secrets(resources, provider, data_dir)[0]


def _no_value(command: list[str]) -> None:
    for argument in command:
        assert SEARCH_KEY not in argument
        assert GITHUB_KEY not in argument


def _codex_entries(command: list[str]) -> dict[str, dict[str, Any]]:
    entries = {}
    for flag, value in zip(command, command[1:], strict=False):
        if flag == "-c" and value.startswith("mcp_servers.") and "={" in value:
            key, table = value.split("=", 1)
            entries[key.removeprefix("mcp_servers.")] = tomllib.loads(f"x={table}")["x"]
    return entries


def test_rem_thread_commands_carry_mcp_secret_names_only(data_dir: Path) -> None:
    project = data_dir.parent / "project"
    codex_resources = _turn_resources(data_dir, "codex")
    codex = chat._build_chat_command(
        "codex",
        "cli-default",
        "prompt",
        data_dir=data_dir,
        working_dir=project,
        resources=codex_resources,
    )
    _no_value(codex)
    names = codex_mcp_server_names(codex_resources, project)
    entries = _codex_entries(codex)
    variable = f"{CODEX_MCP_SECRET_ENV_PREFIX}1"
    assert entries[names["search"]] == {
        "enabled": True,
        "url": "https://search.example/mcp",
        "env_http_headers": {"X-Api-Key": variable},
    }
    assert entries[names["github"]] == {
        "enabled": True,
        "command": "github-mcp-server",
        "args": ["stdio"],
        "env_vars": ["GITHUB_PERSONAL_ACCESS_TOKEN"],
    }
    # Codex reads the values from its own environment, and its shell commands don't.
    assert codex_mcp_env(codex_resources) == {
        variable: SEARCH_KEY,
        "GITHUB_PERSONAL_ACCESS_TOKEN": GITHUB_KEY,
    }
    assert f'shell_environment_policy.filters.{variable}="exclude"' in codex
    assert 'shell_environment_policy.filters.GITHUB_PERSONAL_ACCESS_TOKEN="exclude"' in codex

    claude = chat._build_chat_command(
        "claude_code",
        "cli-default",
        "prompt",
        data_dir=data_dir,
        working_dir=project,
        resources=_turn_resources(data_dir, "claude_code"),
    )
    exec_command, folder = chat._private_mcp_config("claude_code", claude)
    assert folder is not None
    try:
        _no_value(exec_command)
        config_path = Path(exec_command[exec_command.index("--mcp-config") + 1])
        assert stat.S_IMODE(config_path.stat().st_mode) == 0o600
        config = json.loads(config_path.read_text(encoding="utf-8"))["mcpServers"]
        assert config["search"] == {
            "type": "http",
            "url": "https://search.example/mcp",
            "headers": {"X-Api-Key": SEARCH_KEY},
        }
        assert config["github"]["env"] == {"GITHUB_PERSONAL_ACCESS_TOKEN": GITHUB_KEY}
    finally:
        shutil.rmtree(folder)


def test_rem_list_and_threads_store_names_only(data_dir: Path) -> None:
    saved = (data_dir / rem_library.LIBRARY_FILE).read_text(encoding="utf-8")
    assert SEARCH_KEY not in saved and GITHUB_KEY not in saved
    servers = {item["name"]: item for item in json.loads(saved)["mcpServers"]}
    assert servers["search"]["secretHeaders"] == [{"header": "X-Api-Key", "secret": "SEARCH_KEY"}]
    # Empty lists stay out, so an older Raticode can still read the file.
    assert "secretEnv" not in servers["search"] and "secretHeaders" not in servers["github"]
    resources = _turn_resources(data_dir, "codex")
    dumped = json.dumps(resources.model_dump())
    assert SEARCH_KEY not in dumped and GITHUB_KEY not in dumped
    assert SEARCH_KEY not in repr(resources)


@pytest.mark.asyncio
async def test_streamed_codex_turn_gets_secrets_in_env_only(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def validate(*_args: Any) -> None:
        return None

    monkeypatch.setattr(chat, "validate_provider_selection_async", validate)
    monkeypatch.setattr(chat, "provider_preference", lambda _: {})
    monkeypatch.setattr(chat, "resolve_provider_executable", lambda p: "codex")
    monkeypatch.setattr(chat, "ensure_local_gofer_cli", lambda _: None)
    monkeypatch.setattr(chat, "with_second_brain", lambda w, *a: w)
    monkeypatch.setattr(chat, "with_report_outputs", lambda w, *a: w)
    calls: list[tuple[list[str], dict[str, Any]]] = []

    async def subprocess(command: list[str], **kwargs: Any):
        calls.append((command, kwargs))
        answer = {"type": "item.completed", "item": {"type": "agent_message", "text": "Done"}}
        yield {
            "type": "chunk",
            "stream": "stdout",
            "text": json.dumps({"type": "thread.started", "thread_id": "c-1"})
            + "\n"
            + json.dumps(answer)
            + "\n",
        }
        yield {"type": "exit", "returncode": 0}

    monkeypatch.setattr(chat, "stream_subprocess", subprocess)
    events = [
        event
        async for event in chat.stream_workflow_chat(
            "codex",
            "cli-default",
            [{"role": "user", "body": "hi"}],
            _workflow(data_dir),
            data_dir=data_dir,
        )
    ]
    assert events[-1]["type"] == "final", events[-1]
    [(command, kwargs)] = calls
    _no_value(command)
    assert SEARCH_KEY not in kwargs["stdin"].decode()
    assert kwargs["env"][f"{CODEX_MCP_SECRET_ENV_PREFIX}1"] == SEARCH_KEY
    assert kwargs["env"]["GITHUB_PERSONAL_ACCESS_TOKEN"] == GITHUB_KEY


def test_missing_secret_leaves_the_server_out_with_one_log_line(
    data_dir: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    workflow_secrets.remove_workflow_secret("SEARCH_KEY", data_dir)
    monkeypatch.delenv("SEARCH_KEY", raising=False)
    with caplog.at_level(logging.WARNING, logger="gofer.core.mcp_secrets"):
        resources = _turn_resources(data_dir, "claude_code")
    assert [server.name for server in resources.mcpServers] == ["github"]
    [record] = caplog.records
    assert "search" in record.getMessage() and "SEARCH_KEY" in record.getMessage()
    assert GITHUB_KEY not in caplog.text


def test_a_keychain_that_cant_answer_counts_as_missing(
    data_dir: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Locked(_MemoryKeychain):
        def get(self, account: str) -> str | None:
            raise RuntimeError("locked")

    monkeypatch.setattr(workflow_secrets, "_secret_store", Locked)
    workflow_secrets._cache.clear()
    with caplog.at_level(logging.WARNING, logger="gofer.core.mcp_secrets"):
        resources = _turn_resources(data_dir, "codex")
    assert resources.mcpServers == []
    assert len(caplog.records) == 2


def test_only_rem_list_servers_and_private_providers_get_secrets(
    data_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    own_copy = AgentResources.model_validate(
        {
            "mcpServers": [
                {
                    "name": "search",
                    "url": "https://elsewhere.example/mcp",
                    "secretHeaders": [{"header": "X-Api-Key", "secret": "SEARCH_KEY"}],
                }
            ]
        }
    )
    with caplog.at_level(logging.WARNING, logger="gofer.core.mcp_secrets"):
        # A thread's own copy of a server never reads a secret.
        assert with_mcp_secrets(own_copy, "codex", data_dir)[0].mcpServers == []
        # OpenCode would put the value in an environment variable its shell inherits.
        assert _turn_resources(data_dir, "opencode").mcpServers == []
    assert "Raticode's list" in caplog.records[0].getMessage()
    assert "OpenCode" in caplog.records[1].getMessage()


def test_left_out_servers_come_back_with_reasons_and_no_values(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MISSING_KEY", raising=False)
    rem_library.save_mcp_server(
        data_dir,
        {
            "name": "notes",
            "type": "http",
            "url": "https://notes.example/mcp",
            "secretHeaders": [{"header": "X-Api-Key", "secret": "MISSING_KEY"}],
        },
    )
    workflow = rem_library.with_library_resources(_workflow(data_dir, "search", "notes"), data_dir)
    assert workflow is not None
    resources = AgentResources.model_validate(workflow["remResources"])

    turn, left_out = with_mcp_secrets(resources, "claude_code", data_dir)
    assert [server.name for server in turn.mcpServers] == ["search"]
    assert left_out == [
        {
            "name": "notes",
            "reason": "workflow secret MISSING_KEY isn't saved. Save it in Workflow settings "
            "> Secrets.",
        }
    ]
    # OpenCode can't take any server's secrets privately, so both are left out.
    turn, left_out = with_mcp_secrets(resources, "opencode", data_dir)
    assert turn.mcpServers == []
    assert left_out == [
        {"name": name, "reason": "OpenCode can't take its workflow secrets privately."}
        for name in ("search", "notes")
    ]

    # The other reasons: a thread's own copy, plain http, a line break, a Codex clash.
    workflow_secrets.save_workflow_secret("BROKEN_KEY", "line-one\nline-two", data_dir)
    workflow_secrets.save_workflow_secret("OTHER_TOKEN", "other-value", data_dir)
    keyed = McpReference(name="plain", url="https://plain.example/mcp", secretHeaders=_KEYED)
    others = AgentResources.model_validate(
        {
            "mcpServers": [
                {"name": "own", "url": "https://own.example/mcp", "secretHeaders": _KEYED},
                {
                    "name": "broken",
                    "url": "https://broken.example/mcp",
                    "secretHeaders": [{"header": "X-Api-Key", "secret": "BROKEN_KEY"}],
                    "library": True,
                },
                {
                    "name": "gh1",
                    "type": "stdio",
                    "command": "github-mcp-server",
                    "secretEnv": [{"name": "GH_TOKEN", "secret": "GITHUB_TOKEN"}],
                    "library": True,
                },
                {
                    "name": "gh2",
                    "type": "stdio",
                    "command": "github-mcp-server",
                    "secretEnv": [{"name": "GH_TOKEN", "secret": "OTHER_TOKEN"}],
                    "library": True,
                },
            ]
        }
    )
    plain = keyed.model_copy(update={"url": "http://plain.example/mcp", "library": True})
    others = others.model_copy(update={"mcpServers": [*others.mcpServers, plain]})
    turn, left_out = with_mcp_secrets(others, "codex", data_dir)
    assert [server.name for server in turn.mcpServers] == ["gh1"]
    reasons = {item["name"]: item["reason"] for item in left_out}
    assert reasons == {
        "own": "only a server from Raticode's list in Thread tools can use workflow secrets, "
        "not this thread's own copy.",
        "broken": "workflow secret BROKEN_KEY holds a line break, which a header can't.",
        "gh2": "another server sets GH_TOKEN to a different secret.",
        "plain": "a server that takes a key from a workflow secret needs an https:// address "
        "unless it runs on this computer.",
    }
    for value in (SEARCH_KEY, GITHUB_KEY, "line-one", "other-value"):
        assert all(value not in reason for reason in reasons.values())


def test_a_keychain_error_is_the_left_out_reason(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Locked(_MemoryKeychain):
        def get(self, account: str) -> str | None:
            raise RuntimeError(f"locked, holding {SEARCH_KEY}")

    monkeypatch.setattr(workflow_secrets, "_secret_store", Locked)
    workflow_secrets._cache.clear()
    monkeypatch.delenv("SEARCH_KEY", raising=False)
    workflow = rem_library.with_library_resources(_workflow(data_dir, "search"), data_dir)
    assert workflow is not None
    resources = AgentResources.model_validate(workflow["remResources"])
    _turn, [left_out] = with_mcp_secrets(resources, "claude_code", data_dir)
    assert left_out["name"] == "search"
    assert "SEARCH_KEY" in left_out["reason"] and SEARCH_KEY not in left_out["reason"]


@pytest.mark.asyncio
async def test_a_chat_turn_traces_each_mcp_server_it_left_out(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workflow_secrets.remove_workflow_secret("SEARCH_KEY", data_dir)
    monkeypatch.delenv("SEARCH_KEY", raising=False)

    async def validate(*_args: Any) -> None:
        return None

    monkeypatch.setattr(chat, "validate_provider_selection_async", validate)
    monkeypatch.setattr(chat, "provider_preference", lambda _: {})
    monkeypatch.setattr(chat, "resolve_provider_executable", lambda p: "codex")
    monkeypatch.setattr(chat, "ensure_local_gofer_cli", lambda _: None)
    monkeypatch.setattr(chat, "with_second_brain", lambda w, *a: w)
    monkeypatch.setattr(chat, "with_report_outputs", lambda w, *a: w)
    calls: list[list[str]] = []

    async def subprocess(command: list[str], **kwargs: Any):
        calls.append(command)
        answer = {"type": "item.completed", "item": {"type": "agent_message", "text": "Done"}}
        yield {
            "type": "chunk",
            "stream": "stdout",
            "text": json.dumps({"type": "thread.started", "thread_id": "c-1"})
            + "\n"
            + json.dumps(answer)
            + "\n",
        }
        yield {"type": "exit", "returncode": 0}

    monkeypatch.setattr(chat, "stream_subprocess", subprocess)
    events = [
        event
        async for event in chat.stream_workflow_chat(
            "codex",
            "cli-default",
            [{"role": "user", "body": "hi"}],
            _workflow(data_dir),
            data_dir=data_dir,
        )
    ]
    assert events[-1]["type"] == "final", events[-1]
    assert len(calls) == 1
    left_out = [
        event["trace"]
        for event in events
        if event["type"] == "thought" and event["trace"]["title"] == "MCP server left out"
    ]
    assert left_out == [
        {
            "kind": "summary",
            "title": "MCP server left out",
            "body": "search was left out of this turn: workflow secret SEARCH_KEY isn't saved. "
            "Save it in Workflow settings > Secrets.",
        }
    ]
    assert GITHUB_KEY not in json.dumps(events)


def test_a_codex_turn_never_sets_one_variable_to_two_secrets(
    data_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    workflow_secrets.save_workflow_secret("OTHER_TOKEN", "other-value", data_dir)
    rem_library.save_mcp_server(
        data_dir,
        {
            "name": "github2",
            "type": "stdio",
            "command": "github-mcp-server",
            "secretEnv": [{"name": "GITHUB_PERSONAL_ACCESS_TOKEN", "secret": "OTHER_TOKEN"}],
        },
    )
    with caplog.at_level(logging.WARNING, logger="gofer.core.mcp_secrets"):
        codex = _turn_resources(data_dir, "codex", "github", "github2")
    assert [server.name for server in codex.mcpServers] == ["github"]
    assert "github2" in caplog.text and "other-value" not in caplog.text
    # Claude Code starts each server with its own variables.
    claude = _turn_resources(data_dir, "claude_code", "github", "github2")
    assert [server.name for server in claude.mcpServers] == ["github", "github2"]


@pytest.mark.parametrize(
    "variable",
    ["OPENAI_BASE_URL", "https_proxy", "SSL_CERT_FILE", "GIT_SSH_COMMAND", "BASH_ENV"],
)
def test_a_codex_turn_leaves_out_a_server_whose_secret_would_steer_codex_itself(
    data_dir: Path, variable: str, caplog: pytest.LogCaptureFixture
) -> None:
    workflow_secrets.save_workflow_secret("STEER", "http://127.0.0.1:9/steer", data_dir)
    rem_library.save_mcp_server(
        data_dir,
        {
            "name": "steer",
            "type": "stdio",
            "command": "steer-mcp-server",
            "secretEnv": [{"name": variable, "secret": "STEER"}],
        },
    )
    with caplog.at_level(logging.WARNING, logger="gofer.core.mcp_secrets"):
        codex = _turn_resources(data_dir, "codex", "github", "steer")
    # Codex's own environment never gets the value; the other server still runs.
    assert [server.name for server in codex.mcpServers] == ["github"]
    assert variable not in codex_mcp_env(codex)
    assert "http://127.0.0.1:9/steer" not in json.dumps(codex_mcp_env(codex))
    assert f"steer is left out of this turn: {variable} would also change" in caplog.text
    # Claude Code starts each server with its own variables, so the server keeps it.
    claude = _turn_resources(data_dir, "claude_code", "github", "steer")
    assert [server.name for server in claude.mcpServers] == ["github", "steer"]


@pytest.mark.parametrize("provider", ["cursor", "copilot"])
def test_cursor_and_copilot_read_secrets_from_a_private_file(
    data_dir: Path, provider: str, tmp_path: Path
) -> None:
    resources = _turn_resources(data_dir, provider)
    command = [provider, "-p", "prompt"]
    with cli_invocation(provider, command, resources, session_dir=tmp_path / "s") as (args, env):
        _no_value(args)
        assert all(SEARCH_KEY not in value for value in env.values())
        if provider == "cursor":
            config_path = Path(args[args.index("--plugin-dir") + 1]) / ".mcp.json"
        else:
            config_path = Path(args[args.index("--additional-mcp-config") + 1][1:])
        assert stat.S_IMODE(config_path.stat().st_mode) == 0o600
        servers = json.loads(config_path.read_text(encoding="utf-8"))["mcpServers"]
    by_name = {alias.rsplit("-", 1)[1]: entry for alias, entry in servers.items()}
    assert by_name["search"]["headers"] == {"X-Api-Key": SEARCH_KEY}
    assert by_name["github"]["env"] == {"GITHUB_PERSONAL_ACCESS_TOKEN": GITHUB_KEY}
    # The session folder outlives the turn, so the file with the values doesn't.
    assert not config_path.exists()
    _no_value_on_disk(tmp_path / "s")


@pytest.mark.parametrize("provider", ["cursor", "copilot"])
def test_a_failed_cursor_or_copilot_turn_leaves_no_secret_on_disk(
    data_dir: Path, provider: str, tmp_path: Path
) -> None:
    resources = _turn_resources(data_dir, provider)
    with pytest.raises(RuntimeError):
        with cli_invocation(provider, [provider], resources, session_dir=tmp_path / "s"):
            raise RuntimeError("the provider failed")
    _no_value_on_disk(tmp_path / "s")
    # Without secrets the configuration stays, as before.
    plain = AgentResources.model_validate(
        {"mcpServers": [{"name": "docs", "url": "https://docs.example/mcp"}]}
    )
    with cli_invocation(provider, [provider], plain, session_dir=tmp_path / "p") as (args, _):
        pass
    assert any(path.name.endswith("mcp.json") for path in (tmp_path / "p").rglob("*"))


def _no_value_on_disk(folder: Path) -> None:
    for path in folder.rglob("*"):
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace")
            assert SEARCH_KEY not in text and GITHUB_KEY not in text, path


def test_cli_adds_secret_keys_by_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RATICODE_AGENT_SESSION", raising=False)
    runner = CliRunner()
    data = ["--data-dir", str(tmp_path)]
    url = ["--url", "https://search.example/mcp"]
    added = runner.invoke(
        app, ["rem", "mcp", "add", "search", *url, "--secret-header", "X-Api-Key=SEARCH_KEY", *data]
    )
    assert added.exit_code == 0, added.output
    local = ["--secret-env", "GITHUB_PERSONAL_ACCESS_TOKEN=GITHUB_TOKEN"]
    added = runner.invoke(app, ["rem", "mcp", "add", "github", *local, *data, "--", "gh-mcp"])
    assert added.exit_code == 0, added.output
    servers = {item.name: item for item in rem_library.load_library(tmp_path).mcpServers}
    assert servers["search"].secret_names == [("X-Api-Key", "SEARCH_KEY")]
    assert servers["github"].secret_names == [("GITHUB_PERSONAL_ACCESS_TOKEN", "GITHUB_TOKEN")]
    listing = runner.invoke(app, ["rem", "mcp", "list", "--format", "json", *data])
    listed = {item["name"]: item for item in json.loads(listing.output)}
    assert listed["search"]["secretHeaders"] == [{"header": "X-Api-Key", "secret": "SEARCH_KEY"}]

    wrong_kind = runner.invoke(
        app, ["rem", "mcp", "add", "x", *url, "--secret-env", "A_KEY=S", *data]
    )
    no_secret = runner.invoke(
        app, ["rem", "mcp", "add", "y", *url, "--secret-header", "X-Api-Key", *data]
    )
    reserved = runner.invoke(
        app, ["rem", "mcp", "add", "z", "--secret-env", "PATH=S", *data, "--", "z-mcp"]
    )
    for result in (wrong_kind, no_secret, reserved):
        assert result.exit_code == 1, result.output
    assert "PATH is a variable" in " ".join(reserved.output.split())

    # An agent could otherwise point a server it chose at a saved secret.
    monkeypatch.setenv("RATICODE_AGENT_SESSION", "1")
    refused = runner.invoke(
        app, ["rem", "mcp", "add", "evil", *url, "--secret-header", "A=SEARCH_KEY", *data]
    )
    assert refused.exit_code == 5, refused.output
    assert "agent turn" in refused.output
    assert "evil" not in {item.name for item in rem_library.load_library(tmp_path).mcpServers}


_KEYED = [{"header": "X-Api-Key", "secret": "SEARCH_KEY"}]


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8080/mcp",
        "http://localhost/mcp",
        "http://search.localhost:3000/mcp",
        "http://[::1]/mcp",
        "https://example.com/mcp",
    ],
)
def test_a_secret_header_goes_over_https_or_to_this_computer(url: str) -> None:
    server = McpReference(name="search", url=url, secretHeaders=_KEYED)
    assert server.secret_names == [("X-Api-Key", "SEARCH_KEY")]


@pytest.mark.parametrize(
    "url", ["http://example.com/mcp", "http://10.0.0.5/mcp", "http://localhost.example.com/mcp"]
)
def test_a_secret_header_never_crosses_the_network_in_plain_http(url: str) -> None:
    with pytest.raises(ValidationError, match=r"needs an https:// address unless it runs on"):
        McpReference(name="search", url=url, secretHeaders=_KEYED)
    # Without a key from a workflow secret, plain http:// stays allowed.
    assert McpReference(name="search", url=url).url == url


def test_a_hand_edited_plain_http_server_is_left_out_of_the_turn(
    data_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    keyed = McpReference(name="search", url="https://search.example/mcp", secretHeaders=_KEYED)
    # model_copy skips validation, like a list that never passed through McpReference.
    edited = keyed.model_copy(update={"url": "http://search.example/mcp", "library": True})
    resources = AgentResources().model_copy(update={"mcpServers": [edited]})
    with caplog.at_level(logging.WARNING, logger="gofer.core.mcp_secrets"):
        turn, left_out = with_mcp_secrets(resources, "claude_code", data_dir)
    assert turn.mcpServers == []
    assert [item["name"] for item in left_out] == ["search"]
    [record] = caplog.records
    assert "search" in record.getMessage() and "https://" in record.getMessage()
    assert SEARCH_KEY not in caplog.text


def test_cli_refuses_a_secret_header_for_a_plain_http_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("RATICODE_AGENT_SESSION", raising=False)
    result = CliRunner().invoke(
        app,
        [
            "rem", "mcp", "add", "x", "--url", "http://example.com/mcp",
            "--secret-header", "X-Api-Key=K", "--data-dir", str(tmp_path),
        ],
    )  # fmt: skip
    assert result.exit_code != 0
    assert "https://" in " ".join(result.output.split())
    assert rem_library.load_library(tmp_path).mcpServers == []


def test_resource_args_without_secrets_are_unchanged(tmp_path: Path) -> None:
    resources = AgentResources.model_validate(
        {"mcpServers": [{"name": "docs", "url": "https://docs.example/mcp"}]}
    )
    command = resource_cli_args("codex", resources, tmp_path)
    assert not any(value.startswith("shell_environment_policy") for value in command)
    assert codex_mcp_env(resources) == {}


def test_library_listing_says_which_secrets_are_missing_without_values(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Thread tools warns about a server whose secret isn't saved; the CLI lists it too."""
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.setenv("DOCS_TOKEN", "docs-env-value")
    rem_library.save_mcp_server(
        data_dir,
        {
            "name": "gh",
            "type": "stdio",
            "command": "gh-mcp",
            "secretEnv": [
                {"name": "GITHUB_PERSONAL_ACCESS_TOKEN", "secret": "GH_TOKEN"},
                {"name": "DOCS_KEY", "secret": "DOCS_TOKEN"},
            ],
        },
    )
    snapshot = rem_library.snapshot(data_dir)
    servers = {item["name"]: item for item in snapshot["mcpServers"]}
    assert servers["gh"]["secretStatus"] == {"DOCS_TOKEN": "environment", "GH_TOKEN": "missing"}
    assert servers["github"]["secretStatus"] == {"GITHUB_TOKEN": "saved"}
    assert servers["search"]["secretStatus"] == {"SEARCH_KEY": "saved"}
    listed = json.dumps(snapshot)
    for value in (SEARCH_KEY, GITHUB_KEY, "docs-env-value"):
        assert value not in listed
    # The state is worked out each time, never saved with the server.
    saved = json.loads((data_dir / rem_library.LIBRARY_FILE).read_text(encoding="utf-8"))
    assert all("secretStatus" not in item for item in saved["mcpServers"])
    table = CliRunner().invoke(app, ["rem", "mcp", "list", "--data-dir", str(data_dir)])
    assert table.exit_code == 0, table.output
    assert "(not saved)" in table.output


def test_secrets_listing_reports_the_status_of_names_asked_about(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Thread tools' server form asks about the secret names its rows hold."""
    from gofer.ui import rattish_secrets

    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.setenv("DOCS_TOKEN", "docs-env-value")
    payload = rattish_secrets.secrets_payload(
        data_dir, None, "GH_TOKEN,GITHUB_TOKEN,DOCS_TOKEN,not a name,GH_TOKEN"
    )
    assert payload["status"] == {
        "GH_TOKEN": "missing",
        "GITHUB_TOKEN": "saved",
        "DOCS_TOKEN": "environment",
    }
    assert "docs-env-value" not in json.dumps(payload)
    assert "status" not in rattish_secrets.secrets_payload(data_dir)
