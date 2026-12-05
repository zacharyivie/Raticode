from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from gofer.core.provider_profiles import ResolvedProviderSettings
from gofer.rattish.provider_runtime import default_provider_subscriptions
from gofer.subscriptions import base, claude_code, codex
from gofer.subscriptions.claude_code import ClaudeCodeSubscription
from gofer.subscriptions.codex import CodexSubscription
from gofer.subscriptions.registry import provider_subscriptions


@pytest.fixture(autouse=True)
def use_unresolved_provider_binaries(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(claude_code, "resolve_provider_executable", lambda _provider: None)
    monkeypatch.setattr(codex, "resolve_provider_executable", lambda _provider: None)


def test_rattish_runs_get_the_registry_runtimes_new_on_each_call() -> None:
    first = default_provider_subscriptions()
    second = default_provider_subscriptions()
    registry = provider_subscriptions()
    assert {key: type(value) for key, value in first.items()} == {
        key: type(value) for key, value in registry.items()
    }
    assert all(first[key] is not second[key] for key in first)


def test_claude_code_command_basic(monkeypatch) -> None:
    sub = ClaudeCodeSubscription()
    cmd = sub._build_command("hello", [], [])
    assert cmd == ["claude", "--print", "--output-format", "stream-json", "--verbose"]


def test_claude_code_command_accepts_prompt_argument_when_stdin_is_disabled(monkeypatch) -> None:
    sub = ClaudeCodeSubscription()
    sub.prompt_via_stdin = False
    cmd = sub._build_command("hello", [], [])
    assert cmd[-2:] == ["-p", "hello"]


def test_claude_code_command_with_tools(monkeypatch) -> None:
    sub = ClaudeCodeSubscription()
    cmd = sub._build_command("hi", ["Bash", "Read"], [])
    assert "--allowedTools" in cmd
    assert "Bash" in cmd
    assert "Read" in cmd


def test_claude_code_command_with_mcp(monkeypatch) -> None:
    sub = ClaudeCodeSubscription()
    cmd = sub._build_command("hi", [], ["my-server"])
    # Claude Code has no --mcp-server option; the server's tools are allowed by name.
    assert "--mcp-server" not in cmd
    assert cmd[cmd.index("mcp__my-server") - 1] == "--allowedTools"


def test_claude_code_command_with_model_and_effort(monkeypatch) -> None:
    settings = ResolvedProviderSettings(
        subscription="claude_code",
        model="claude-sonnet-4-5",
        effort="high",
    )

    cmd = ClaudeCodeSubscription()._build_command("hi", [], [], provider_settings=settings)

    assert ["--model", "claude-sonnet-4-5"] == cmd[cmd.index("--model") : cmd.index("--model") + 2]
    assert ["--effort", "high"] == cmd[cmd.index("--effort") : cmd.index("--effort") + 2]


def test_codex_command_basic(monkeypatch) -> None:
    sub = CodexSubscription()
    cmd = sub._build_command("hello", [], [])
    assert cmd == [
        "codex",
        "exec",
        "--color",
        "never",
        "--skip-git-repo-check",
        "--sandbox",
        "workspace-write",
        "--json",
        "hello",
    ]


def test_codex_command_ignores_unsupported_tool_flags(monkeypatch) -> None:
    sub = CodexSubscription()
    cmd = sub._build_command("hi", ["Bash"], [])
    assert "--tool" not in cmd
    assert cmd[-1] == "hi"


def test_codex_command_with_model_and_effort(monkeypatch) -> None:
    settings = ResolvedProviderSettings(
        subscription="codex",
        model="gpt-5.6-sol",
        effort="ultra",
    )

    cmd = CodexSubscription()._build_command("hi", [], [], provider_settings=settings)

    assert ["--model", "gpt-5.6-sol"] == cmd[cmd.index("--model") : cmd.index("--model") + 2]
    assert ["-c", 'model_reasoning_effort="ultra"'] == cmd[cmd.index("-c") : cmd.index("-c") + 2]


def test_codex_command_adds_extra_sandbox_dirs(monkeypatch, tmp_path: Path) -> None:
    extra_dir = tmp_path / "tickets"
    sub = CodexSubscription()

    cmd = sub._build_command("hi", [], [], [extra_dir])

    assert ["--add-dir", str(extra_dir)] == cmd[-3:-1]
    assert cmd[-1] == "hi"


def test_claude_code_command_adds_extra_sandbox_dirs(
    monkeypatch,
    tmp_path: Path,
) -> None:
    extra_dir = tmp_path / "tickets"
    sub = ClaudeCodeSubscription()

    cmd = sub._build_command("hi", [], [], [extra_dir])

    assert cmd[:6] == [
        "claude",
        "--print",
        "--output-format",
        "stream-json",
        "--verbose",
        "--add-dir",
    ]
    assert cmd[6] == str(extra_dir)
    assert "-p" not in cmd


def test_subscription_commands_use_resolved_binary_paths(monkeypatch) -> None:
    monkeypatch.setattr(
        codex,
        "resolve_provider_executable",
        lambda _provider: r"C:\Users\me\AppData\Roaming\npm\codex.cmd",
    )
    monkeypatch.setattr(
        claude_code,
        "resolve_provider_executable",
        lambda _provider: r"C:\Users\me\AppData\Roaming\npm\claude.cmd",
    )

    assert CodexSubscription()._build_command("hello", [], [])[0] == (
        r"C:\Users\me\AppData\Roaming\npm\codex.cmd"
    )
    assert ClaudeCodeSubscription()._build_command("hello", [], [])[0] == (
        r"C:\Users\me\AppData\Roaming\npm\claude.cmd"
    )


@pytest.mark.asyncio
async def test_subscription_execute_splits_thoughts_from_final_message(
    monkeypatch, tmp_path: Path
) -> None:
    async def fake_stream_subprocess(*_args, **_kwargs):
        yield {"type": "chunk", "stream": "stderr", "text": "thinking\n", "returncode": None}
        yield {"type": "chunk", "stream": "stdout", "text": "final answer\n", "returncode": None}
        yield {"type": "exit", "stream": None, "text": "", "returncode": 0}

    monkeypatch.setattr(base, "stream_subprocess", fake_stream_subprocess)

    result = await CodexSubscription().execute(
        prompt="hello",
        working_dir=tmp_path,
        tools=[],
        mcp_servers=[],
        env={},
    )

    assert result.success
    assert result.thoughts == ["thinking", "final answer"]
    assert result.message == "final answer\n"
    assert result.output == "final answer\n"


@pytest.mark.asyncio
async def test_codex_execute_ignores_prompt_echo_when_extracting_final_message(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async def fake_stream_subprocess(*_args, **_kwargs):
        yield {
            "type": "chunk",
            "stream": "stdout",
            "text": json.dumps(
                {
                    "type": "item.completed",
                    "item": {
                        "type": "message",
                        "role": "user",
                        "content": [
                            {
                                "type": "input_text",
                                "text": "Return FIX REQUIRED or NO FIX NEEDED.",
                            }
                        ],
                    },
                }
            )
            + "\n",
            "returncode": None,
        }
        yield {
            "type": "chunk",
            "stream": "stdout",
            "text": json.dumps(
                {
                    "type": "item.completed",
                    "item": {
                        "type": "message",
                        "role": "assistant",
                        "content": [
                            {
                                "type": "output_text",
                                "text": "NO FIX NEEDED",
                            }
                        ],
                    },
                }
            )
            + "\n",
            "returncode": None,
        }
        yield {"type": "exit", "stream": None, "text": "", "returncode": 0}

    monkeypatch.setattr(base, "stream_subprocess", fake_stream_subprocess)

    result = await CodexSubscription().execute(
        prompt="Return FIX REQUIRED or NO FIX NEEDED.",
        working_dir=tmp_path,
        tools=[],
        mcp_servers=[],
        env={},
    )

    assert result.message == "NO FIX NEEDED"
    assert result.output == "NO FIX NEEDED"
    assert "FIX REQUIRED" not in result.output


@pytest.mark.asyncio
async def test_codex_execute_extracts_last_transcript_codex_block(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async def fake_stream_subprocess(*_args, **_kwargs):
        yield {
            "type": "chunk",
            "stream": "stdout",
            "text": (
                "user\n"
                "Return FIX REQUIRED or NO FIX NEEDED.\n"
                "codex\n"
                "I am reviewing the workflow.\n"
                "exec\n"
                "some tool output\n"
                "codex\n"
                "NO FIX NEEDED\n"
                "tokens used\n"
                "123\n"
            ),
            "returncode": None,
        }
        yield {"type": "exit", "stream": None, "text": "", "returncode": 0}

    monkeypatch.setattr(base, "stream_subprocess", fake_stream_subprocess)

    result = await CodexSubscription().execute(
        prompt="Return FIX REQUIRED or NO FIX NEEDED.",
        working_dir=tmp_path,
        tools=[],
        mcp_servers=[],
        env={},
    )

    assert result.message == "NO FIX NEEDED"
    assert result.output == "NO FIX NEEDED"
    assert "FIX REQUIRED" not in result.output


@pytest.mark.asyncio
async def test_subscription_execute_extracts_provider_usage_metadata(
    monkeypatch, tmp_path: Path
) -> None:
    async def fake_stream_subprocess(*_args, **_kwargs):
        yield {
            "type": "chunk",
            "stream": "stdout",
            "text": (
                '{"type":"result","result":"final answer",'
                '"model":"claude-sonnet","usage":{"input_tokens":12,'
                '"output_tokens":7,"total_tokens":19},"cost_usd":0.0042}\n'
            ),
            "returncode": None,
        }
        yield {"type": "exit", "stream": None, "text": "", "returncode": 0}

    monkeypatch.setattr(base, "stream_subprocess", fake_stream_subprocess)

    result = await ClaudeCodeSubscription().execute(
        prompt="hello",
        working_dir=tmp_path,
        tools=[],
        mcp_servers=[],
        env={},
    )

    assert result.output == "final answer"
    assert result.thoughts == []
    assert result.usage_metadata == {
        "input_tokens": 12,
        "output_tokens": 7,
        "total_tokens": 19,
        "model": "claude-sonnet",
        "cost_usd": 0.0042,
        "source": "provider_metadata",
    }


@pytest.mark.asyncio
async def test_subscription_execute_extracts_nested_provider_usage_metadata(
    monkeypatch, tmp_path: Path
) -> None:
    async def fake_stream_subprocess(*_args, **_kwargs):
        yield {
            "type": "chunk",
            "stream": "stdout",
            "text": (
                '{"type":"turn.completed","message":{"content":"done",'
                '"metadata":{"model":"gpt-5-codex"},'
                '"token_count":{"inputTokens":33,"outputTokens":12,'
                '"total_tokens":45}}}\n'
            ),
            "returncode": None,
        }
        yield {"type": "exit", "stream": None, "text": "", "returncode": 0}

    monkeypatch.setattr(base, "stream_subprocess", fake_stream_subprocess)

    result = await CodexSubscription().execute(
        prompt="hello",
        working_dir=tmp_path,
        tools=[],
        mcp_servers=[],
        env={},
    )

    assert result.usage_metadata == {
        "input_tokens": 33,
        "output_tokens": 12,
        "total_tokens": 45,
        "model": "gpt-5-codex",
        "source": "provider_metadata",
    }


@pytest.mark.asyncio
async def test_subscription_execute_streams_structured_agent_events(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    streamed: list[str] = []

    async def fake_stream_subprocess(*_args, **_kwargs):
        yield {
            "type": "chunk",
            "stream": "stdout",
            "text": (
                '{"type":"item.completed","item":{"type":"agent_message","text":"hello live"}}\n'
            ),
            "returncode": None,
        }
        yield {
            "type": "chunk",
            "stream": "stdout",
            "text": '{"type":"node-4","data":{"message":"final from data"}}\n',
            "returncode": None,
        }
        yield {"type": "exit", "stream": None, "text": "", "returncode": 0}

    monkeypatch.setattr(base, "stream_subprocess", fake_stream_subprocess)

    result = await CodexSubscription().execute(
        prompt="hello",
        working_dir=tmp_path,
        tools=[],
        mcp_servers=[],
        env={},
        on_thought=streamed.append,
    )

    assert streamed == ["hello live", "final from data"]
    assert result.thoughts == streamed
    assert result.message == "final from data"
    assert result.output == "final from data"


@pytest.mark.asyncio
async def test_subscription_execute_streams_claude_message_content(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    streamed: list[str] = []

    async def fake_stream_subprocess(*_args, **_kwargs):
        yield {
            "type": "chunk",
            "stream": "stdout",
            "text": (
                '{"type":"assistant","message":{"content":['
                '{"type":"text","text":"first live"},'
                '{"type":"tool_use","name":"Read"},'
                '{"type":"text","text":"second live"}]}}\n'
            ),
            "returncode": None,
        }
        yield {
            "type": "chunk",
            "stream": "stdout",
            "text": '{"type":"result","result":"final answer"}\n',
            "returncode": None,
        }
        yield {"type": "exit", "stream": None, "text": "", "returncode": 0}

    monkeypatch.setattr(base, "stream_subprocess", fake_stream_subprocess)

    result = await ClaudeCodeSubscription().execute(
        prompt="hello",
        working_dir=tmp_path,
        tools=[],
        mcp_servers=[],
        env={},
        on_thought=streamed.append,
    )

    assert streamed == ["first live\nsecond live"]
    assert result.thoughts == streamed
    assert result.message == "final answer"
    assert result.output == "final answer"


@pytest.mark.asyncio
async def test_subscription_execute_extracts_openai_style_provider_usage_metadata(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def fake_stream_subprocess(
        *_args: object, **_kwargs: object
    ) -> AsyncIterator[dict[str, object]]:
        yield {
            "type": "chunk",
            "stream": "stdout",
            "text": (
                '{"type":"result","result":"ok","provider":"openai",'
                '"model":"gpt-5-codex","usage":{"total_input_tokens":40,'
                '"total_output_tokens":15,"totalTokens":55},'
                '"totalCostUsd":"0.0085"}\n'
            ),
            "returncode": None,
        }
        yield {"type": "exit", "stream": None, "text": "", "returncode": 0}

    monkeypatch.setattr(base, "stream_subprocess", fake_stream_subprocess)

    result = await CodexSubscription().execute(
        prompt="hello",
        working_dir=tmp_path,
        tools=[],
        mcp_servers=[],
        env={},
    )

    assert result.output == "ok"
    assert result.usage_metadata == {
        "input_tokens": 40,
        "output_tokens": 15,
        "total_tokens": 55,
        "cost_usd": 0.0085,
        "model": "gpt-5-codex",
        "provider": "openai",
        "source": "provider_metadata",
    }


@pytest.mark.asyncio
async def test_codex_subscription_execute_uses_prompt_file_instead_of_full_prompt_argv(
    monkeypatch, tmp_path: Path
) -> None:
    long_prompt = "hello\n" + ("x" * 50_000)
    captured: dict[str, object] = {}

    async def fake_stream_subprocess(cmd, *_args, **_kwargs):
        captured["cmd"] = cmd
        prompt_arg = cmd[-1]
        captured["prompt_arg"] = prompt_arg
        prompt_path = Path(prompt_arg.rsplit(": ", 1)[1])
        captured["prompt_path"] = prompt_path
        captured["prompt_file_text"] = prompt_path.read_text(encoding="utf-8")
        yield {"type": "chunk", "stream": "stdout", "text": "done\n", "returncode": None}
        yield {"type": "exit", "stream": None, "text": "", "returncode": 0}

    monkeypatch.setattr(base, "stream_subprocess", fake_stream_subprocess)

    result = await CodexSubscription().execute(
        prompt=long_prompt,
        working_dir=tmp_path,
        tools=[],
        mcp_servers=[],
        env={},
    )

    assert result.success
    assert captured["prompt_file_text"] == long_prompt
    assert "Read the complete Raticode agent prompt" in str(captured["prompt_arg"])
    assert long_prompt not in list(captured["cmd"])  # type: ignore[arg-type]
    assert not Path(captured["prompt_path"]).exists()


@pytest.mark.asyncio
async def test_claude_subscription_execute_sends_prompt_on_stdin_without_tool_access(
    monkeypatch, tmp_path: Path
) -> None:
    long_prompt = "hello\n" + ("x" * 50_000)
    captured: dict[str, object] = {}

    async def fake_stream_subprocess(cmd, *_args, **kwargs):
        captured["cmd"] = cmd
        captured["stdin"] = kwargs["stdin"]
        yield {"type": "chunk", "stream": "stdout", "text": "done\n", "returncode": None}
        yield {"type": "exit", "stream": None, "text": "", "returncode": 0}

    monkeypatch.setattr(base, "stream_subprocess", fake_stream_subprocess)

    result = await ClaudeCodeSubscription().execute(
        prompt=long_prompt,
        working_dir=tmp_path,
        tools=[],
        mcp_servers=[],
        env={},
    )

    assert result.success
    # A default agent step has no profile, permission mode, or allowed Read tool.
    assert captured["stdin"] == long_prompt.encode("utf-8")
    assert "-p" not in list(captured["cmd"])  # type: ignore[arg-type]
    assert not any("gofer-agent-prompt-" in arg for arg in captured["cmd"])  # type: ignore[attr-defined]


@pytest.mark.parametrize("mode", ["read-only", "workspace-write", "danger-full-access"])
def test_codex_adapter_permission_modes(mode):
    command = CodexSubscription()._build_command(
        "hello",
        [],
        [],
        provider_settings=ResolvedProviderSettings(subscription="codex", sandbox_mode=mode),
    )
    assert command[command.index("--sandbox") + 1] == mode


@pytest.mark.parametrize(
    "mode", ["acceptEdits", "auto", "manual", "dontAsk", "plan", "bypassPermissions"]
)
def test_claude_adapter_permission_modes(mode):
    command = ClaudeCodeSubscription()._build_command(
        "hello",
        [],
        [],
        provider_settings=ResolvedProviderSettings(subscription="claude_code", approval_mode=mode),
    )
    assert command[command.index("--permission-mode") + 1] == mode


# Codex reports each reconnect attempt as an error record before the turn it retried
# finishes; a final failure ends with turn.failed. Rem's chat decisions run through
# Subscription.execute, so a recovered call must not fail them.
CODEX_RECONNECT = {
    "type": "error",
    "message": "Reconnecting... 1/5 (stream disconnected before completion: connection reset)",
}
CODEX_ANSWER = {"type": "item.completed", "item": {"type": "agent_message", "text": "Done"}}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "records,success,message",
    [
        ([CODEX_RECONNECT, CODEX_ANSWER, {"type": "turn.completed"}], True, "Done"),
        (
            [
                CODEX_RECONNECT,
                {"type": "turn.failed", "error": {"message": "exceeded retry limit"}},
            ],
            False,
            "exceeded retry limit",
        ),
        # The error record's own text, which says why, instead of a generic failure.
        ([CODEX_RECONNECT], False, CODEX_RECONNECT["message"]),
    ],
)
async def test_codex_turn_that_recovers_from_a_reconnect_succeeds(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, records, success, message
) -> None:
    async def fake_stream_subprocess(*_args, **_kwargs):
        for record in records:
            text = json.dumps(record) + "\n"
            yield {"type": "chunk", "stream": "stdout", "text": text, "returncode": None}
        yield {"type": "exit", "stream": None, "text": "", "returncode": 0}

    monkeypatch.setattr(base, "stream_subprocess", fake_stream_subprocess)
    result = await CodexSubscription().execute(
        prompt="hello", working_dir=tmp_path, tools=[], mcp_servers=[], env={}
    )
    assert (result.success, result.message) == (success, message)


@pytest.mark.asyncio
async def test_claude_result_after_an_api_retry_succeeds(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    records = [
        {"type": "system", "subtype": "api_retry", "attempt": 1, "error": "unknown"},
        {"type": "result", "subtype": "success", "is_error": False, "result": '{"reply":"Hi"}'},
    ]

    async def fake_stream_subprocess(*_args, **_kwargs):
        for record in records:
            text = json.dumps(record) + "\n"
            yield {"type": "chunk", "stream": "stdout", "text": text, "returncode": None}
        yield {"type": "exit", "stream": None, "text": "", "returncode": 0}

    monkeypatch.setattr(base, "stream_subprocess", fake_stream_subprocess)
    result = await ClaudeCodeSubscription().execute(
        prompt="hello", working_dir=tmp_path, tools=[], mcp_servers=[], env={}
    )
    assert (result.success, result.message) == (True, '{"reply":"Hi"}')
