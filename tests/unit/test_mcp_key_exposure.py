"""A server that holds a key in its URL or arguments is flagged, never refused.

Rem's MCP list is a plain file, and Codex gets each server's URL and arguments on its
command line, which any account on the computer can read. One check
(gofer.core.mcp_secrets.mcp_key_exposure) flags such a server; Thread tools reads it from
the library's answer, Raticode rem mcp add prints it, and a Codex turn logs it. The
warning names the server and the reason, never the key.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from gofer.cli.main import app
from gofer.core import rem_library
from gofer.core.mcp_secrets import log_mcp_key_exposure, mcp_key_exposure
from gofer.core.prompt_envelope import AgentResources
from gofer.ui import chat

KEY = "sk-live-7f21c9"


def _http(url: str) -> dict[str, Any]:
    return {"name": "s", "type": "http", "url": url}


def _local(*args: str) -> dict[str, Any]:
    return {"name": "s", "type": "stdio", "command": "server", "args": list(args)}


@pytest.mark.parametrize(
    ("server", "reason"),
    [
        (_http("https://h/mcp?api_key=x"), "its URL has a query parameter named api_key"),
        (_http("https://u:p@h/mcp"), "its URL has a user name or password"),
        (_http("https://ghp_abc@h/mcp"), "its URL has a user name or password"),
        (
            _http("https://h/mcp?q=1&accessToken=x"),
            "its URL has a query parameter named accessToken",
        ),
        (_http("https://h/mcp?auth=x"), "its URL has a query parameter named auth"),
        (
            _http("https://h/mcp?client_secret=x"),
            "its URL has a query parameter named client_secret",
        ),
        (_local("--token", "x"), "its arguments hold a value after --token"),
        (_local("--api-key=x"), "its arguments hold a value after --api-key"),
        (_local("stdio", "--password", "x"), "its arguments hold a value after --password"),
        (
            _local("-y", "mcp-remote@1.0.0", "https://h/mcp?key=x"),
            "its arguments hold a URL with a query parameter named key",
        ),
    ],
)
def test_a_key_in_the_url_or_arguments_is_flagged(server: dict[str, Any], reason: str) -> None:
    assert mcp_key_exposure(server) == reason
    assert "x" not in reason.split() and "p" not in reason.split()


@pytest.mark.parametrize(
    "server",
    [
        _http("https://h/mcp?page=2"),
        _http("https://h/mcp"),
        _http("https://h/mcp?keyword=cats&author=me"),
        # An empty value holds no key.
        _http("https://h/mcp?token="),
        _local("--port", "3000"),
        _local("--token-file", "/home/me/token"),
        _local("--key-file=/home/me/key"),
        # A flag with no value of its own.
        _local("--auth", "--port", "3000"),
        _local("--token"),
        _local("https://h/mcp?page=2"),
    ],
)
def test_other_urls_and_arguments_are_not_flagged(server: dict[str, Any]) -> None:
    assert mcp_key_exposure(server) is None


def test_an_odd_parameter_name_is_described_without_it() -> None:
    reason = mcp_key_exposure(_http("https://h/mcp?x%0Aapi_key=v"))
    assert reason == "its URL has a query parameter named like a key"


def test_the_library_answer_carries_the_warning_for_thread_tools(tmp_path: Path) -> None:
    rem_library.save_mcp_server(tmp_path, _http(f"https://h/mcp?api_key={KEY}") | {"name": "a"})
    rem_library.save_mcp_server(tmp_path, _http("https://h/mcp?page=2") | {"name": "b"})
    servers = {item["name"]: item for item in rem_library.snapshot(tmp_path)["mcpServers"]}
    assert servers["a"]["keyWarning"] == "its URL has a query parameter named api_key"
    assert "keyWarning" not in servers["b"]
    # The warning is worked out each time, never saved with the server.
    saved = json.loads((tmp_path / rem_library.LIBRARY_FILE).read_text(encoding="utf-8"))
    assert all("keyWarning" not in item for item in saved["mcpServers"])


def test_rem_mcp_add_warns_and_names_the_secret_option(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("RATICODE_AGENT_SESSION", raising=False)
    runner = CliRunner()
    data = ["--data-dir", str(tmp_path)]
    added = runner.invoke(
        app, ["rem", "mcp", "add", "search", "--url", f"https://h/mcp?api_key={KEY}", *data]
    )
    # Servers with a key still save; nothing is refused.
    assert added.exit_code == 0, added.output
    assert [item.name for item in rem_library.load_library(tmp_path).mcpServers] == ["search"]
    output = " ".join(added.output.split())
    assert (
        "Warning: search holds a key in plain text: its URL has a query parameter named" in output
    )
    assert "--secret-header HEADER=SECRET" in output
    assert KEY not in output

    local = runner.invoke(app, ["rem", "mcp", "add", "gh", *data, "--", "gh-mcp", "--token", KEY])
    assert local.exit_code == 0, local.output
    output = " ".join(local.output.split())
    assert "its arguments hold a value after --token" in output
    assert "--secret-env NAME=SECRET" in output and KEY not in output

    plain = runner.invoke(
        app, ["rem", "mcp", "add", "docs", "--url", "https://h/mcp?page=2", *data]
    )
    assert plain.exit_code == 0 and "Warning" not in plain.output


def test_the_log_line_names_each_server_on_and_its_reason_never_the_key(
    caplog: pytest.LogCaptureFixture,
) -> None:
    resources = AgentResources.model_validate(
        {
            "mcpServers": [
                _http(f"https://h/mcp?api_key={KEY}") | {"name": "search"},
                _local("--token", KEY) | {"name": "gh", "enabled": False},
                _http("https://h/mcp?page=2") | {"name": "docs"},
            ]
        }
    )
    with caplog.at_level(logging.WARNING, logger="gofer.core.mcp_secrets"):
        log_mcp_key_exposure(resources)
    [record] = caplog.records
    assert record.getMessage().startswith(
        "MCP server search starts in this Codex turn with a key in plain text: its URL has a "
        "query parameter named api_key."
    )
    assert KEY not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(("provider", "lines"), [("codex", 1), ("claude_code", 0)])
async def test_a_codex_turn_logs_a_server_with_a_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    provider: str,
    lines: int,
) -> None:
    async def validate(*_args: Any) -> None:
        return None

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "home" / ".codex"))
    monkeypatch.setattr(chat, "validate_provider_selection_async", validate)
    monkeypatch.setattr(chat, "provider_preference", lambda _: {})
    monkeypatch.setattr(chat, "resolve_provider_executable", lambda p: provider)
    monkeypatch.setattr(chat, "ensure_local_gofer_cli", lambda _: None)
    monkeypatch.setattr(chat, "with_second_brain", lambda w, *a: w)
    monkeypatch.setattr(chat, "with_report_outputs", lambda w, *a: w)

    async def subprocess(command: list[str], **kwargs: Any):
        yield {"type": "exit", "returncode": 1}

    monkeypatch.setattr(chat, "stream_subprocess", subprocess)
    project = tmp_path / "project"
    project.mkdir()
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    workflow = {
        "projectRoot": str(project),
        "remResources": {"mcpServers": [{"name": "search", "url": f"https://h/mcp?api_key={KEY}"}]},
    }
    with caplog.at_level(logging.WARNING, logger="gofer.core.mcp_secrets"):
        _ = [
            event
            async for event in chat.stream_workflow_chat(
                provider,
                "cli-default",
                [{"role": "user", "body": "hi"}],
                workflow,
                data_dir=data_dir,
            )
        ]
    found = [r for r in caplog.records if "starts in this Codex turn" in r.getMessage()]
    assert len(found) == lines
    if found:
        assert "MCP server search" in found[0].getMessage()
    assert KEY not in caplog.text
