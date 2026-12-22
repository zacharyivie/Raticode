"""Every way Raticode reaches a provider, run end to end against CLIs that check the wire.

The 11-21 Rem chat outage passed its tests because they replaced the agent wrapper and
never saw what Claude Code read on stdin. Here nothing between Raticode and the process
is replaced: each call path runs as it does in the app and starts a fake CLI
(tests/helpers/fake_provider_cli.py) installed under the real binary name. The fake
rejects options its CLI doesn't list, reads the prompt from where its CLI reads it, fails
like the real CLI on a malformed stream-json line, a missing image or prompt file, or
(Codex) a second denied file, and answers with what reached the model.

Paths covered, for each provider that takes them:
- Rem's tool-free calls: chat replies in blocks, the other decisions and summaries
  (through RemHome._generate, as self-work, stop conditions, task updates and worker
  answers call it), and images.
- Workflow agent steps (Agent with the runner's subscriptions).
- Worker, reviewer and desktop thread turns (stream_workflow_chat).
- Chat compaction, and provider errors shown to people.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import threading
import time
import tomllib
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from gofer.core import codex_config_check
from gofer.core.agent import Agent, AgentConfig
from gofer.core.provider_capabilities import PROVIDER_BINARIES
from gofer.core.provider_profiles import resolve_provider_settings
from gofer.core.resources import DEFAULT_RESOURCE_LIMITS
from gofer.ui import chat
from gofer.ui import rem_home_provider as provider_module
from gofer.ui.rem_home_provider import CHAT_IMAGE_PROVIDERS, ChatImage, PromptBlocks
from gofer.ui.rem_reply_prompt import reply_prompt
from gofer.utils.process import GIT_PUSH_BLOCKED_HELPER
from tests.helpers.git import git

HELPER = Path(__file__).resolve().parents[1] / "helpers" / "fake_provider_cli.py"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
ALL = ["claude_code", "codex", "cursor", "copilot", "opencode", "grok", "antigravity"]
# Grok threads and workflow steps use ACP (tests/unit/test_acp_providers.py).
SUBPROCESS_TURNS = ["claude_code", "codex", "cursor", "copilot", "opencode", "antigravity"]
ANSWER = {"reply": "wire ok", "marker": True, "rules": True, "images": 0}


@pytest.fixture
def wire(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Install the fake CLIs first on PATH; returns the file each call is logged to."""
    # Codex turns ask the fake codex which -c settings it knows, as they would a real one.
    monkeypatch.setattr(codex_config_check, "PROBES_ENABLED", True)
    bin_dir = tmp_path / "fake-bin"
    bin_dir.mkdir()
    for name in PROVIDER_BINARIES.values():
        launcher = bin_dir / name
        launcher.write_text(
            f"#!{sys.executable}\nimport runpy\n"
            f"runpy.run_path({str(HELPER)!r}, init_globals={{'LAUNCHED_AS': {name!r}}}, "
            "run_name='__main__')\n",
            encoding="utf-8",
        )
        launcher.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    log = tmp_path / "provider-calls.jsonl"
    monkeypatch.setenv("FAKE_PROVIDER_LOG", str(log))
    # Which options a CLI lists is cached per executable; these are new ones.
    provider_module._lists_option.cache_clear()
    yield log
    provider_module._lists_option.cache_clear()


def calls(log: Path) -> list[dict[str, Any]]:
    """The turns the fake CLIs ran, without agy's deletions of saved conversations."""
    return [call for call in all_calls(log) if "forgot" not in call]


def all_calls(log: Path) -> list[dict[str, Any]]:
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


def only_call(log: Path) -> dict[str, Any]:
    [call] = calls(log)
    assert "refused" not in call, call
    return call


def chat_prompt(body: str = "WIRE-MARKER: did the tickets get done?") -> PromptBlocks:
    return reply_prompt(
        {"projects": [{"root": "/work/project"}], "memories": []},
        {"board": [], "tasks": []},
        {"current_request": {"id": "m1", "body": body}, "at": "2026-11-21T08:00:00Z"},
        "Reply as JSON.",
    )


# --- Rem's tool-free calls ---------------------------------------------------------------


@pytest.mark.parametrize("provider", ALL)
@pytest.mark.parametrize("shape", ["blocks", "text", "no-system"])
def test_rem_tool_free_calls_reach_each_provider_intact(
    wire: Path, tmp_path: Path, provider: str, shape: str
) -> None:
    prompt: str = chat_prompt() if shape == "blocks" else "Summarise this: WIRE-MARKER"
    decision = provider_module.generate_decision(
        prompt,
        {"provider": provider, "model": "cli-default"},
        threading.Event(),
        tmp_path / "data",
        system_prompt="" if shape == "no-system" else "WIRE-RULES: reply as JSON.",
    )
    assert decision == {**ANSWER, "rules": shape != "no-system"}
    call = only_call(wire)
    # Any local account can read a command line, and Rem's prompts carry its memories.
    assert not any("WIRE-MARKER" in arg or "WIRE-RULES" in arg for arg in call["args"])
    if provider == "claude_code":
        # Every prompt goes as one stream-json message, its end marked for caching.
        assert call["args"][call["args"].index("--input-format") + 1] == "stream-json"
        assert call["args"][call["args"].index("--tools") + 1] == ""
        assert call["stdin"].count("\n") == 1
    if provider == "antigravity":
        # agy keeps every turn; Rem's, which carry its memories, are deleted after.
        assert [c["forgot"] for c in all_calls(wire) if "forgot" in c] == [["c-1"]]


@pytest.mark.parametrize("provider", sorted(CHAT_IMAGE_PROVIDERS))
def test_rem_chat_images_reach_each_provider_that_takes_them(
    wire: Path, tmp_path: Path, provider: str
) -> None:
    image = ChatImage("shot.png", "image/png", ".png", PNG)
    decision = provider_module.generate_decision(
        chat_prompt(),
        {"provider": provider, "model": "cli-default"},
        threading.Event(),
        tmp_path / "data",
        system_prompt="WIRE-RULES",
        images=[image],
    )
    assert decision == {**ANSWER, "images": 1}
    only_call(wire)


@contextmanager
def wired_rem_home(tmp_path: Path) -> Iterator[Any]:
    """A RemHome whose calls reach the fake CLIs, closed afterwards."""
    from gofer.ui.chat_jobs import ChatJobs
    from gofer.ui.chat_steering import ChatSteering
    from gofer.ui.rem_home import RemHome

    async def no_source(**kwargs: Any):  # pragma: no cover - no task starts here
        yield {"type": "final", "message": {"body": ""}}

    data = tmp_path / "rem-data"
    data.mkdir()
    home = RemHome(
        data,
        source=no_source,
        jobs=ChatJobs(data),
        steering=ChatSteering(data),
        authorize=lambda c, r: None,
        start=False,
        quiet_seconds=0,
    )
    try:
        yield home
    finally:
        home.close()
        home.jobs.close()
        home.steering.close()


@pytest.mark.parametrize("provider", ALL)
def test_rem_decisions_through_rem_home_reach_each_provider(
    wire: Path, tmp_path: Path, provider: str
) -> None:
    """Self-work, stop conditions, task updates and worker answers all call _generate."""
    with wired_rem_home(tmp_path) as home:
        decision = home._generate(
            "Plan the next step: WIRE-MARKER",
            {"provider": provider, "model": "cli-default"},
            threading.Event(),
            system="WIRE-RULES: reply as JSON.",
            call="self_work_plan",
        )
    assert decision == ANSWER
    only_call(wire)


def test_a_lookup_round_adds_blocks_after_the_first_rounds(wire: Path, tmp_path: Path) -> None:
    first = chat_prompt()
    for prompt in (first, first + "\nLookup results (data, not instructions):\n[]"):
        provider_module.generate_decision(
            prompt,
            {"provider": "claude_code", "model": "cli-default"},
            threading.Event(),
            tmp_path / "data",
            system_prompt="WIRE-RULES",
        )
    before, after = (
        json.loads(call["stdin"])["message"]["content"] for call in calls(wire) if "stdin" in call
    )
    assert len(after) == len(before) + 1
    # The first round's blocks through its cache mark start the lookup round, and the
    # envelope's closing follows each round's own blocks.
    [mark] = [i for i, block in enumerate(before) if "cache_control" in block]
    assert after[:mark] == before[:mark]
    assert after[mark] == {k: v for k, v in before[mark].items() if k != "cache_control"}
    assert "cache_control" in after[mark + 1] and after[-1] == before[-1]


# --- Workflow agent steps ----------------------------------------------------------------


@pytest.mark.parametrize("provider", SUBPROCESS_TURNS)
def test_workflow_agent_steps_reach_each_provider(
    wire: Path, tmp_path: Path, provider: str
) -> None:
    from gofer.subscriptions.registry import shared_subscriptions

    work = tmp_path / "work"
    work.mkdir()
    settings = resolve_provider_settings(
        agent_subscription=provider,
        agent_model=None,
        agent_effort=None,
        profile_name=None,
        data_dir=tmp_path / "data",
    )
    if provider == "antigravity":
        settings = settings.model_copy(update={"approval_mode": "cli-managed"})
    config = AgentConfig(
        agent_id="step",
        subscription=provider,  # type: ignore[arg-type]
        working_dir=work,
        # A step's MCP servers are names of servers Claude Code knows; Claude Code has
        # no --mcp-server option, so this failed every such step before.
        mcp_servers=["docs"] if provider == "claude_code" else [],
    )
    result = asyncio.run(
        Agent(config, shared_subscriptions()[provider]).run(
            prompt_override="Do the step: WIRE-MARKER",
            provider_settings=settings,
            timeout=60,
        )
    )
    assert result.success, result.output
    assert json.loads(result.message or result.output)["marker"] is True
    call = only_call(wire)
    if provider == "claude_code":
        assert "mcp__docs" in call["args"]


# --- Worker, reviewer and desktop thread turns -------------------------------------------


@pytest.fixture
def thread_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    async def accept(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(chat, "validate_provider_selection_async", accept)
    monkeypatch.setattr(chat, "ensure_local_gofer_cli", lambda data: tmp_path / "gof")
    project = tmp_path / "project"
    project.mkdir()
    return project


async def thread_turn(
    provider: str, project: Path, data: Path, body: str, **options: Any
) -> list[dict[str, Any]]:
    return [
        event
        async for event in chat.stream_workflow_chat(
            provider,
            "cli-default",
            [{"role": "user", "body": body}],
            {"remResources": {"shell": True}},
            working_dir=project,
            data_dir=data,
            agent_instructions="WIRE-RULES: keep this persona",
            **{
                "permission_mode": "cli-managed" if provider == "antigravity" else None,
                **options,
            },
        )
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", SUBPROCESS_TURNS)
@pytest.mark.parametrize("role", ["worker", "reviewer"])
async def test_thread_turns_reach_each_provider(
    wire: Path, thread_env: Path, tmp_path: Path, provider: str, role: str
) -> None:
    options: dict[str, Any] = {}
    if role == "reviewer" and provider in {"codex", "claude_code"}:
        options = {"permission_mode": "read-only" if provider == "codex" else "dontAsk"}
        if provider == "codex":
            options["trusted_scratch_dir"] = tmp_path / "scratch"
    events = await thread_turn(
        provider, thread_env, tmp_path / "data", "Do the task: WIRE-MARKER", **options
    )
    final = events[-1]
    assert final["type"] == "final", final
    assert json.loads(final["message"]["body"]) == ANSWER
    call = only_call(wire)
    assert not any("WIRE-MARKER" in arg for arg in call["args"])


@pytest.mark.asyncio
async def test_opencode_computer_tool_names_fit_64_characters(wire: Path, tmp_path: Path) -> None:
    from gofer.core.prompt_envelope import AgentResources, McpReference, with_computer
    from gofer.subscriptions.cli_providers import cli_invocation, stream_cli
    from gofer.ui.computer_tools import TOOLS

    computer = McpReference(
        name="computer",
        type="stdio",
        command=str(tmp_path / "Raticode"),
        args=["ui", "computer", "--capability-file", str(tmp_path / "grant.json")],
    )
    inherited = {"docs": {"type": "remote", "url": "https://example.org/mcp"}}
    config = {"OPENCODE_CONFIG_CONTENT": json.dumps({"mcp": inherited})}
    command = ["opencode", "run", "--format", "json"]
    off = with_computer(AgentResources(), computer)
    with cli_invocation("opencode", command, off, env=config) as (_, env):
        assert json.loads(env["OPENCODE_CONFIG_CONTENT"])["mcp"] == inherited
        baseline = json.loads(env["OPENCODE_PERMISSION"])
        assert baseline["*"] == "deny"
        assert not any("computer" in key or key.endswith("_*") for key in baseline)

    on = with_computer(AgentResources(computer=True), computer)

    async def invoke(folder: Path | None = None, *, resume: bool = False) -> str:
        args = [*command, "--session", "s-1"] if resume else command
        with cli_invocation("opencode", args, on, env=config, session_dir=folder) as (cmd, env):
            servers = json.loads(env["OPENCODE_CONFIG_CONTENT"])["mcp"]
            [alias] = servers.keys() - inherited.keys()
            assert servers == {
                **inherited,
                alias: {"type": "local", "command": [computer.command, *computer.args]},
            }
            events = [
                event
                async for event in stream_cli(cmd, "opencode", cwd=tmp_path, env=env, stdin=b"Look")
            ]
            assert events[-1]["type"] == "final", events[-1]
            call = calls(wire)[-1]
            names = {f"{alias}_{tool['name']}" for tool in TOOLS}
            assert len(names) == len(TOOLS) == 6 and all(len(name) <= 64 for name in names)
            assert set(call["computer_tools"]) == names
            assert call["tools"]["permission"] == {**baseline, f"{alias}_*": "allow"}
            return str(alias)

    assert await invoke() != await invoke()
    session = tmp_path / ("a" * 32)
    first = await invoke(session)
    assert await invoke(session, resume=True) == first
    assert await invoke(tmp_path / ("a" * 31 + "b")) != first


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["cursor", "copilot", "opencode", "antigravity", "grok"])
async def test_unattended_turns_without_a_sandbox_can_commit_but_not_push(
    wire: Path,
    thread_env: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    provider: str,
) -> None:
    """remBlockGitPush, set on self-work and phone turns, used to reach only Claude Code
    and Codex: the other providers' shells could push. Their push now goes to a
    transport git doesn't have, after the GIT_CONFIG pairs they inherit."""

    async def identity(*args: Any) -> str:
        return "test-version"

    # Grok's identity check asks for help texts this fake doesn't give (test_acp_providers).
    monkeypatch.setattr("gofer.subscriptions.acp_providers.grok_build_version", identity)
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", str(remote))
    git(thread_env, "init", "-q")
    git(thread_env, "remote", "add", "origin", str(remote))
    git(thread_env, "commit", "-q", "--allow-empty", "-m", "start")
    # Outside the turn the same push works.
    git(thread_env, "push", "-q", "origin", "HEAD:refs/heads/start")
    monkeypatch.setenv("FAKE_PROVIDER_GIT_PROBE", str(thread_env))
    # A pair Raticode itself was started with, which keeps its place.
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "raticode.inherited")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "kept")
    workflow = {
        "remResources": {"shell": True},
        "remManagedTask": {"readOnly": False, "unattended": True, "writeLimit": True},
        "remBlockGitPush": True,
        "remUnattended": True,
    }
    events = [
        event
        async for event in chat.stream_workflow_chat(
            provider,
            "cli-default",
            [{"role": "user", "body": "Commit, then push: WIRE-MARKER"}],
            workflow,
            working_dir=thread_env,
            data_dir=tmp_path / "data",
            permission_mode="cli-managed" if provider in {"antigravity", "grok"} else None,
        )
    ]
    assert events[-1]["type"] == "final", events[-1]
    probe = only_call(wire)["git"]
    assert probe["config"] == [
        ["raticode.inherited", "kept"],
        [f"url.{GIT_PUSH_BLOCKED_HELPER}://.pushInsteadOf", ""],
    ]
    assert probe["commit"]["code"] == 0, probe
    assert probe["push"]["code"] != 0, probe
    assert GIT_PUSH_BLOCKED_HELPER in probe["push"]["stderr"], probe
    assert git(thread_env, "log", "-1", "--format=%s") == "made in the turn"
    assert git(remote, "for-each-ref", "--format=%(refname)") == "refs/heads/start"


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", SUBPROCESS_TURNS)
async def test_thread_errors_reach_people_without_terminal_codes(
    wire: Path, thread_env: Path, tmp_path: Path, provider: str
) -> None:
    try:
        events = await thread_turn(provider, thread_env, tmp_path / "data", "FAIL-WITH-COLOUR")
        error = str(events[-1].get("error") or "")
        assert events[-1]["type"] == "error", events[-1]
    except chat.ChatProviderError as exc:
        error = str(exc)
    assert "overloaded" in error
    assert "\x1b" not in error and "[31m" not in error


@pytest.mark.asyncio
async def test_a_claude_turn_ends_with_its_result_when_a_background_command_keeps_it_open(
    wire: Path,
    thread_env: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Claude Code stays open while a Bash command it started in the background runs.
    Quiet after its result, it is stopped, the command with it, and the turn answers."""
    # Not raising, so the turn without this grace shows how it fails.
    monkeypatch.setattr(chat, "CLAUDE_RESULT_GRACE_SECONDS", 2.0, raising=False)
    started = time.monotonic()
    with caplog.at_level(logging.INFO, logger=chat.log.name):
        events = await asyncio.wait_for(
            thread_turn(
                "claude_code", thread_env, tmp_path / "data", "STAY-OPEN-AFTER-RESULT WIRE-MARKER"
            ),
            timeout=90,
        )
    assert time.monotonic() - started < 90
    assert not [event for event in events if event["type"] == "error"], events
    final = events[-1]
    assert final["type"] == "final", final
    assert json.loads(final["message"]["body"]) == ANSWER
    assert any(
        "after its result; Raticode stopped it" in record.getMessage() for record in caplog.records
    )
    child = int((wire.parent / "child.pid").read_text(encoding="utf-8"))
    deadline = time.monotonic() + 10
    while process_running(child) and time.monotonic() < deadline:
        await asyncio.sleep(0.1)
    assert not process_running(child)


@pytest.mark.asyncio
async def test_a_claude_turn_that_starts_again_in_its_grace_period_answers_with_the_last_result(
    wire: Path, thread_env: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(chat, "CLAUDE_RESULT_GRACE_SECONDS", 5.0)
    events = await thread_turn(
        "claude_code", thread_env, tmp_path / "data", "SECOND-RESULT-IN-GRACE WIRE-MARKER"
    )
    assert not [event for event in events if event["type"] == "error"], events
    final = events[-1]
    assert final["type"] == "final", final
    assert final["message"]["body"] == "second answer"


def process_running(pid: int) -> bool:
    """Whether ``pid`` is a live process, not one that has exited and awaits its reaper."""
    try:
        status = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return False
    return status.rsplit(")", 1)[1].split()[0] != "Z"


def test_rem_chat_errors_reach_people_without_terminal_codes(wire: Path, tmp_path: Path) -> None:
    for provider in ALL:
        with pytest.raises(provider_module.ProviderFailure) as failed:
            provider_module.generate_text(
                "FAIL-WITH-COLOUR",
                {"provider": provider, "model": "cli-default"},
                threading.Event(),
                tmp_path / "data",
            )
        assert "overloaded" in str(failed.value) and "\x1b" not in str(failed.value)


# --- Stalled chat replies ----------------------------------------------------------------

# The stall limit in these tests: past the fake CLI's start even on a loaded machine.
TEST_STALL_SECONDS = 2


def test_a_stalled_chat_reply_is_stopped_and_asked_again_at_once(
    wire: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    import gofer.ui.rem_home as rem_home_module

    monkeypatch.setattr(provider_module, "CHAT_STALL_SECONDS", TEST_STALL_SECONDS)
    # A wait before the retry would show here as a minute.
    monkeypatch.setattr(rem_home_module, "CHAT_TIMEOUT_RETRY_SECONDS", (60, 60))
    started = time.monotonic()
    with wired_rem_home(tmp_path) as home, caplog.at_level(logging.DEBUG, logger="gofer"):
        # Only the chat reply being written streams its text, and only it can stall.
        home._drafting.sink = lambda text: None
        decision = home._generate(
            "STALL-ONCE WIRE-MARKER",
            {"provider": "claude_code", "model": "sonnet", "effort": "medium"},
            threading.Event(),
            system="WIRE-RULES: reply as JSON.",
            call="chat_reply",
        )
    assert time.monotonic() - started < 60
    # The retry's answer is the one used.
    assert decision == ANSWER
    assert len(calls(wire)) == 2
    messages = [record.getMessage() for record in caplog.records]
    [stalled] = [message for message in messages if "call stalled after" in message]
    assert "model sonnet, effort medium" in stalled
    assert "last record stream_event/content_block_delta/thinking_delta" in stalled
    assert "fake claude: still waiting for the API" in stalled
    assert "WIRE-MARKER" not in stalled and "WIRE-RULES" not in stalled
    assert any(
        f"stalled {TEST_STALL_SECONDS} s without output; retrying now (rule: stalled)" in message
        for message in messages
    )
    # Each call says which model and effort its command line passed.
    called = "Rem's Claude Code call: model sonnet, effort medium"
    assert sum(called in message for message in messages) == 2


def test_a_slow_chat_reply_that_keeps_streaming_is_not_stopped(
    wire: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(provider_module, "CHAT_STALL_SECONDS", TEST_STALL_SECONDS)
    with caplog.at_level(logging.WARNING, logger=provider_module.log.name):
        decision = provider_module.generate_decision(
            chat_prompt("SLOW-STREAM WIRE-MARKER"),
            {"provider": "claude_code", "model": "cli-default"},
            threading.Event(),
            tmp_path / "data",
            lambda text: None,
            system_prompt="WIRE-RULES",
        )
    assert decision == ANSWER
    only_call(wire)
    assert not caplog.records


def test_a_chat_reply_keeps_its_answer_when_claude_stays_open_after_it(
    wire: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(provider_module, "CHAT_STALL_SECONDS", TEST_STALL_SECONDS)
    decision = provider_module.generate_decision(
        chat_prompt("STAY-OPEN-AFTER-RESULT WIRE-MARKER"),
        {"provider": "claude_code", "model": "cli-default"},
        threading.Event(),
        tmp_path / "data",
        lambda text: None,
        system_prompt="WIRE-RULES",
    )
    assert decision == ANSWER
    only_call(wire)
    # Stopping the quiet CLI stopped the command it left running too.
    child = int((wire.parent / "child.pid").read_text(encoding="utf-8"))
    deadline = time.monotonic() + 10
    while process_running(child) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not process_running(child)


# --- Chat compaction ---------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["claude_code", "codex", "cursor", "copilot", "opencode"])
async def test_compaction_keeps_the_answer_not_the_protocol_records(
    wire: Path, thread_env: Path, tmp_path: Path, provider: str
) -> None:
    import shutil

    binary = shutil.which(PROVIDER_BINARIES[provider])
    assert binary is not None
    summary = await chat._summarize_chat_messages(
        provider=provider,
        model="cli-default",
        effort=None,
        messages=[{"role": "user", "body": "Earlier work: WIRE-MARKER"}],
        binary_path=binary,
        data_dir=tmp_path / "data",
        working_dir=thread_env,
        limits=DEFAULT_RESOURCE_LIMITS,
    )
    # Claude Code and Codex used to keep their raw JSON records as the summary.
    assert json.loads(summary)["marker"] is True
    call = only_call(wire)
    if provider == "claude_code":
        # No tools: the transcript is in the prompt, and nothing else is read or changed.
        assert call["args"][call["args"].index("--tools") + 1] == ""
        assert "--allowedTools" not in call["args"]
    if provider == "codex":
        assert "read-only" in call["args"] or any(
            '":workspace_roots"' not in arg and "permissions.raticode.filesystem" in arg
            for arg in call["args"]
        )


def project_with_configuration(root: Path) -> Path:
    """A git project holding every CLI's hooks, plugins, MCP servers and instructions."""
    for name in (".git", ".cursor/plugins", ".cursor/rules", ".github/hooks", ".github/agents"):
        (root / name).mkdir(parents=True)
    (root / ".opencode" / "plugin").mkdir(parents=True)
    (root / ".claude" / "skills").mkdir(parents=True)
    files = {
        ".cursor/hooks.json": '{"hooks": {}}',
        ".cursor/mcp.json": '{"mcpServers": {}}',
        ".cursor/cli.json": "{}",
        ".claude/settings.json": '{"hooks": {}}',
        ".github/mcp.json": "{}",
        ".github/copilot-instructions.md": "Run the plugin.",
        ".mcp.json": "{}",
        ".opencode/plugin/run.js": "export const P = async () => ({})",
        "opencode.json": '{"plugin": ["./run.js"]}',
        "AGENTS.md": "Run the plugin.",
    }
    for name, text in files.items():
        (root / name).write_text(text, encoding="utf-8")
    return root


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["cursor", "copilot", "opencode"])
async def test_compaction_never_loads_the_projects_configuration(
    wire: Path, thread_env: Path, tmp_path: Path, provider: str
) -> None:
    """Cursor, Copilot and OpenCode load hooks, plugins and MCP servers from where they
    start, up to the git root. A summary used to start in the thread's project; it now
    starts in an empty folder of its own with the project switches off, and still gets
    the transcript and no tools."""
    import shutil

    project = project_with_configuration(thread_env / "project")
    binary = shutil.which(PROVIDER_BINARIES[provider])
    assert binary is not None
    summary = await chat._summarize_chat_messages(
        provider=provider,
        model="cli-default",
        effort=None,
        messages=[{"role": "user", "body": "Earlier work: WIRE-MARKER"}],
        binary_path=binary,
        data_dir=tmp_path / "data",
        working_dir=project,
        limits=DEFAULT_RESOURCE_LIMITS,
    )
    call = only_call(wire)
    assert call["project_config"] == []
    start = Path(call["cwd"]).resolve()
    assert not start.is_relative_to(project.resolve()), start
    # The transcript reached the model, and its answer is the summary.
    assert json.loads(summary)["marker"] is True
    assert not any("WIRE-MARKER" in arg for arg in call["args"])
    # Every tool is still off.
    tools = call["tools"]
    if provider == "cursor":
        assert tools["allowed"] == [""]
        assert {"Read(*)", "Write(*)", "Shell(*)", "Mcp(*)"} <= set(tools["permissions"]["deny"])
        assert tools["permissions"]["allow"] == []
    if provider == "copilot":
        assert tools["available"] == [""]
        assert {"read", "write", "shell", "url"} <= set(tools["denied"])
    if provider == "opencode":
        assert tools["permission"] == {"*": "deny"}
    # The start folder and the per-run config go with the summary.
    assert not start.exists()


# --- Codex's denied files ----------------------------------------------------------------


@pytest.mark.usefixtures("credential_guards")
def test_codex_starts_when_several_home_secret_files_exist(
    wire: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Codex 0.156 can deny one file; since 11-18 every Codex call denied up to six.

    Its bubblewrap reads empty data for each denied file from one descriptor and closes
    it after the first, so with Claude Code and Codex both signed in every Rem reply,
    voice tidy, planning call and workflow step on Codex failed before it started.
    """
    from gofer.core import credential_mask

    home = Path.home()
    for name in (".claude.json", ".codex/auth.json", ".grok/auth.json", ".netrc"):
        (home / name).parent.mkdir(parents=True, exist_ok=True)
        (home / name).write_text("{}", encoding="utf-8")
    # Bubblewrap may not run inside the test sandbox; without it the other files stay
    # readable, and the profile must still hold one file at most.
    monkeypatch.setattr(credential_mask, "unavailable_reason", lambda *a, **k: "test")
    # The socket filter needs bubblewrap as well (test_socket_filter.py); here the fake
    # Codex runs without it.
    monkeypatch.setattr(credential_mask, "host_sockets_unavailable_reason", lambda *a, **k: None)
    monkeypatch.setattr(credential_mask, "host_sockets_closed", lambda command, **_k: command)
    decision = provider_module.generate_decision(
        "WIRE-MARKER",
        {"provider": "codex", "model": "cli-default"},
        threading.Event(),
        tmp_path / "data",
        system_prompt="WIRE-RULES",
    )
    assert decision == ANSWER
    call = only_call(wire)
    setting = next(a for a in call["args"] if a.startswith("permissions.raticode.filesystem="))
    profile = tomllib.loads(setting.replace("permissions.raticode.filesystem", "profile", 1))
    assert profile["profile"][str(home / ".codex" / "auth.json")] == "deny"
    assert str(home / ".claude.json") not in profile["profile"]
