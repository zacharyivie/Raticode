"""Agent steps run in the same operating-system sandbox as Rem's unattended turns."""

from __future__ import annotations

import asyncio
import json
import os
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from gofer.core.provider_profiles import ResolvedProviderSettings
from gofer.rattish import agent_sandbox
from gofer.rattish.agent_sandbox import (
    SandboxError,
    claude_step_settings,
    network_need,
    prepare_step,
    sandbox_problem,
    unsandboxed_reason,
)
from gofer.rattish.artifacts import compile_rattish_file
from gofer.rattish.diagnostics import RattishError
from gofer.rattish.preflight import run_preflight
from gofer.rattish.run_service import run_rattish_file
from gofer.subscriptions import claude_code, codex
from gofer.subscriptions.claude_code import ClaudeCodeSubscription
from gofer.subscriptions.codex import CodexSubscription
from gofer.ui import claude_sandbox
from tests.helpers.sandbox_probes import run_probe


@pytest.fixture(autouse=True)
def sandbox_can_start(monkeypatch: pytest.MonkeyPatch) -> None:
    # The checks below don't depend on bubblewrap being installed here.
    monkeypatch.setattr(claude_sandbox, "unavailable_reason", lambda platform=None: None)


def _claude(**changes: Any) -> ResolvedProviderSettings:
    return ResolvedProviderSettings(subscription="claude_code", **changes)


def _codex(**changes: Any) -> ResolvedProviderSettings:
    return ResolvedProviderSettings(subscription="codex", **changes)


def _settings_arg(settings: ResolvedProviderSettings) -> dict[str, Any]:
    args = settings.extra_args
    return json.loads(args[args.index("--settings") + 1])  # type: ignore[no-any-return]


# --- Claude Code settings -------------------------------------------------------------


def test_claude_step_writes_only_to_its_folders_and_hides_credentials(tmp_path: Path) -> None:
    work, extra, data = tmp_path / "work", tmp_path / "extra", tmp_path / "data"
    for folder in (work, extra, data):
        folder.mkdir()
    scratch = data / "run-scratch" / "run-1"

    settings = claude_step_settings(
        working_dir=work, data_dir=data, scratch=scratch, extra_paths=[extra], network=[]
    )

    sandbox = settings["sandbox"]
    assert sandbox["enabled"] is True
    assert sandbox["failIfUnavailable"] is True
    assert sandbox["allowUnsandboxedCommands"] is False
    # The step's own tool permissions still decide whether Bash may run.
    assert sandbox["autoAllowBashIfSandboxed"] is False
    assert sandbox["filesystem"]["allowWrite"] == [str(scratch.resolve()), str(extra.resolve())]
    assert "~/.ssh" in sandbox["filesystem"]["denyRead"]
    assert str(data.resolve()) in sandbox["filesystem"]["denyRead"]
    assert sandbox["network"] == {"allowedDomains": [], "strictAllowlist": True}
    deny = settings["permissions"]["deny"]
    assert "Read(~/.ssh)" in deny and "Edit(~/.ssh/**)" in deny
    assert "allow" not in settings["permissions"]


def test_claude_step_reaches_listed_hosts_or_any_host(tmp_path: Path) -> None:
    listed = claude_step_settings(
        working_dir=tmp_path,
        data_dir=tmp_path,
        scratch=tmp_path / "s",
        extra_paths=[],
        network=["api.github.com", "*.pypi.org"],
    )
    assert listed["sandbox"]["network"] == {
        "allowedDomains": ["api.github.com", "*.pypi.org"],
        "strictAllowlist": True,
    }

    anywhere = claude_step_settings(
        working_dir=tmp_path,
        data_dir=tmp_path,
        scratch=tmp_path / "s",
        extra_paths=[],
        network="any",
    )
    # allowedDomains takes no wildcard; a bare * WebFetch domain rule opens every host.
    assert anywhere["sandbox"]["network"]["allowedDomains"] == []
    assert anywhere["permissions"]["allow"] == ["WebFetch(domain:*)"]


def test_prepare_step_passes_settings_scratch_and_cleans_mount_points(tmp_path: Path) -> None:
    work, data = tmp_path / "work", tmp_path / "data"
    work.mkdir()
    prepared = prepare_step(
        "claude_code",
        {"network": ["example.com"], "sandbox": "on"},
        _claude(extra_args=["--verbose"]),
        working_dir=work,
        extra_paths=[],
        data_dir=data,
        run_id="run-7",
        triggered=False,
        platform="linux",
    )
    scratch = data.resolve() / "run-scratch" / "run-7"
    assert prepared.sandboxed is True
    assert prepared.settings.extra_args[0] == "--verbose"
    assert _settings_arg(prepared.settings)["sandbox"]["network"]["allowedDomains"] == [
        "example.com"
    ]
    assert scratch.is_dir()
    assert prepared.env["CLAUDE_CODE_TMPDIR"] == str(scratch)
    assert prepared.stub_root == work
    assert prepared.git_stub_folders == ()


def _run_step(
    prepared: agent_sandbox.PreparedStep, step: Callable[[], None] = lambda: None
) -> None:
    """Run ``step`` inside ``mount_stub_cleanup``, as a workflow runs it on its loop."""

    async def run() -> None:
        async with agent_sandbox.mount_stub_cleanup(prepared):
            step()

    asyncio.run(run())


def test_mount_points_left_in_a_run_worktree_admin_folder_are_removed(tmp_path: Path) -> None:
    # config.worktree is protected but usually missing, so the sandbox may leave an empty
    # read-only file there; what git wrote itself stays.
    work, admin = tmp_path / "work", tmp_path / "admin"
    work.mkdir()
    admin.mkdir()
    (admin / "gitdir").write_text("x\n")
    prepared = agent_sandbox.PreparedStep(_claude(), stub_root=work, git_stub_folders=(admin,))
    stub = admin / "config.worktree"

    def step() -> None:
        stub.touch()
        stub.chmod(0o444)
        (admin / "ORIG_HEAD").write_text("abc\n")

    _run_step(prepared, step)
    assert not stub.exists()
    assert (admin / "ORIG_HEAD").exists() and (admin / "gitdir").exists()


@pytest.mark.parametrize(
    ("configuration", "platform"),
    [({"sandbox": "off"}, "linux"), ({}, "win32")],
    ids=["sandbox-off", "native-windows"],
)
def test_unsandboxed_claude_steps_run_as_before(
    tmp_path: Path, configuration: dict[str, Any], platform: str
) -> None:
    settings = _claude()
    prepared = prepare_step(
        "claude_code",
        configuration,
        settings,
        working_dir=tmp_path,
        extra_paths=[],
        data_dir=tmp_path,
        run_id="r",
        triggered=True,
        platform=platform,
    )
    assert prepared.sandboxed is False
    assert prepared.settings is settings
    assert prepared.env == {}


def test_a_sandbox_that_cant_start_stops_the_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        claude_sandbox, "unavailable_reason", lambda platform=None: "Install bubblewrap."
    )
    with pytest.raises(SandboxError) as caught:
        prepare_step(
            "claude_code",
            {},
            _claude(),
            working_dir=tmp_path,
            extra_paths=[],
            data_dir=tmp_path,
            run_id="r",
            triggered=False,
            platform="linux",
        )
    assert caught.value.code == "RATTISH_SANDBOX_UNAVAILABLE"
    assert "sandbox: off" in (caught.value.suggestion or "")


def test_a_profile_with_its_own_settings_cant_replace_the_sandbox() -> None:
    problem = sandbox_problem(
        "claude_code",
        {},
        _claude(profile_name="mine", extra_args=["--settings", "{}"]),
        triggered=False,
        platform="linux",
    )
    assert problem is not None and "--settings" in problem.message


@pytest.mark.parametrize(
    "args", [["--setting-sources", "user,project"], ["--setting-sources=project"]]
)
def test_a_profile_cant_bring_back_the_projects_own_settings(args: list[str]) -> None:
    """The step loads only the user's settings; a profile that widens that is refused."""
    problem = sandbox_problem(
        "claude_code",
        {},
        _claude(profile_name="mine", extra_args=args),
        triggered=False,
        platform="linux",
    )
    assert problem is not None and "--setting-sources" in problem.message


# --- Codex -----------------------------------------------------------------------------


def test_codex_keeps_workspace_write_and_gets_network_only_for_any(tmp_path: Path) -> None:
    kwargs: dict[str, Any] = {
        "working_dir": tmp_path,
        "extra_paths": [],
        "data_dir": tmp_path,
        "run_id": "r",
        "triggered": True,
        "platform": "linux",
    }
    plain = prepare_step("codex", {}, _codex(), **kwargs)
    assert plain.sandboxed is True and plain.settings.extra_args == []
    anywhere = prepare_step("codex", {"network": "any"}, _codex(), **kwargs)
    assert anywhere.settings.extra_args == ["-c", "sandbox_workspace_write.network_access=true"]
    with pytest.raises(SandboxError) as caught:
        prepare_step("codex", {"network": ["pypi.org"]}, _codex(), **kwargs)
    assert caught.value.code == "RATTISH_NETWORK_UNSUPPORTED"


@pytest.mark.parametrize(
    "settings",
    [
        _codex(sandbox_mode="danger-full-access"),
        _codex(extra_args=["--dangerously-bypass-approvals-and-sandbox"]),
        _codex(extra_args=["-s", "danger-full-access"]),
    ],
    ids=["profile-mode", "bypass-flag", "sandbox-flag"],
)
def test_codex_full_access_needs_sandbox_off_in_triggered_runs(
    settings: ResolvedProviderSettings,
) -> None:
    refused = sandbox_problem("codex", {}, settings, triggered=True, platform="linux")
    assert refused is not None and refused.code == "RATTISH_PREFLIGHT_SANDBOX_REQUIRED"
    assert sandbox_problem("codex", {}, settings, triggered=False, platform="linux") is None
    assert sandbox_problem("codex", {"sandbox": "off"}, settings, triggered=True) is None
    assert unsandboxed_reason("codex", {}, settings, platform="linux") == (
        "its profile gives Codex full access"
    )


def test_providers_without_a_sandbox_and_native_windows_run_unsandboxed() -> None:
    assert unsandboxed_reason("cursor", {}, platform="linux") == (
        "Cursor has no sandbox Raticode can turn on"
    )
    assert "native Windows" in (unsandboxed_reason("claude_code", {}, platform="win32") or "")
    assert "native Windows" in (unsandboxed_reason("codex", {}, platform="win32") or "")
    assert unsandboxed_reason("claude_code", {}, platform="linux") is None
    # A plain API call has no shell to sandbox.
    assert unsandboxed_reason("openai_api", {}, platform="win32") is None


# --- Network needs -----------------------------------------------------------------------


def test_network_needs_come_from_tools_and_prompt_addresses() -> None:
    need = network_need(
        {"tools": ["Bash(curl:*)", "Bash(git push:*)", "Bash(ls:*)", "Read"]},
        "Read https://api.github.com/repos/a/b and http://localhost:8000/x.",
    )
    assert need is not None
    assert need.commands == ("curl", "git push")
    assert need.hosts == ("api.github.com", "localhost")


def test_declared_hosts_any_and_webfetch_cover_network_needs() -> None:
    prompt = "Fetch https://files.pypi.org/simple and https://api.github.com/."
    assert network_need({"network": "any", "tools": ["Bash(curl:*)"]}, prompt) is None
    partial = network_need({"network": ["*.pypi.org"]}, prompt)
    assert partial is not None and partial.hosts == ("api.github.com",)
    assert network_need({"network": ["*.pypi.org", "api.github.com"]}, prompt) is None
    # WebFetch runs outside the sandbox, so an address alone isn't a shell need.
    assert network_need({"tools": ["WebFetch"]}, prompt) is None
    assert network_need({"tools": ["Bash"]}, "No addresses here.") is None


# --- Compiler and preflight --------------------------------------------------------------


def _write(tmp_path: Path, body: str) -> Path:
    source = tmp_path / "project" / "workflow.rattish"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text("Rattish: 1\n\nWorkflow:\n  name: Sandbox\n\n" + body, encoding="utf-8")
    return source


def _preflight(source: Path, tmp_path: Path, *, triggered: bool = False) -> dict[str, list[Any]]:
    compiled = compile_rattish_file(source, data_dir=tmp_path / "data")
    result = run_preflight(
        compiled.ir,
        data_dir=tmp_path / "data",
        subscriptions={"claude_code": ClaudeCodeSubscription(), "codex": CodexSubscription()},
        triggered=triggered,
    )
    found: dict[str, list[Any]] = {}
    for item in result.diagnostics:
        found.setdefault(item.code, []).append(item)
    return found


def test_sandbox_off_is_a_studio_warning(tmp_path: Path) -> None:
    source = _write(
        tmp_path,
        "Node fix:\n  type: agent\n  provider: claude-code\n  prompt: Fix it.\n  sandbox: off\n",
    )
    compiled = compile_rattish_file(source, data_dir=tmp_path / "data")
    warning = next(
        item for item in compiled.diagnostics if item["code"] == "RATTISH_AGENT_SANDBOX_OFF"
    )
    assert warning["severity"] == "warning"
    assert warning["details"] == {"node": "fix", "field": "sandbox"}
    assert compiled.ir["nodes"][0]["configuration"]["sandbox"] == "off"


def test_network_defaults_to_none_and_rejects_addresses(tmp_path: Path) -> None:
    source = _write(tmp_path, "Node a:\n  type: agent\n  provider: claude-code\n  prompt: Hi.\n")
    configuration = compile_rattish_file(source, data_dir=tmp_path / "data").ir["nodes"][0][
        "configuration"
    ]
    assert configuration["network"] == [] and configuration["sandbox"] == "on"
    bad = _write(
        tmp_path,
        "Node a:\n  type: agent\n  provider: claude-code\n  prompt: Hi.\n"
        "  network:\n    - https://example.com\n",
    )
    with pytest.raises(RattishError):
        compile_rattish_file(bad, data_dir=tmp_path / "data")


def test_preflight_fails_with_a_fix_when_an_agent_needs_the_network(tmp_path: Path) -> None:
    source = _write(
        tmp_path,
        "Node fetch:\n  type: agent\n  provider: claude-code\n"
        "  prompt: Summarize https://api.github.com/repos/a/b.\n",
    )
    found = _preflight(source, tmp_path)
    [error] = found["RATTISH_PREFLIGHT_NETWORK_UNDECLARED"]
    assert error.severity == "error"
    assert "can reach no hosts" in error.message
    assert "network:\n    - api.github.com" in error.suggestions[0]

    fixed = _write(
        tmp_path,
        "Node fetch:\n  type: agent\n  provider: claude-code\n"
        "  prompt: Summarize https://api.github.com/repos/a/b.\n"
        "  network:\n    - api.github.com\n",
    )
    assert "RATTISH_PREFLIGHT_NETWORK_UNDECLARED" not in _preflight(fixed, tmp_path)


def test_preflight_reads_prompt_files_for_addresses(tmp_path: Path) -> None:
    source = _write(
        tmp_path,
        "Node fetch:\n  type: agent\n  provider: codex\n  prompt-path: task.md\n",
    )
    (source.parent / "task.md").write_text("Clone https://github.com/a/b.\n", encoding="utf-8")
    [error] = _preflight(source, tmp_path)["RATTISH_PREFLIGHT_NETWORK_UNDECLARED"]
    # Codex can only switch the network on or off.
    assert "`network: any`" in error.suggestions[0]


def test_preflight_refuses_codex_full_access_only_for_triggered_runs(tmp_path: Path) -> None:
    data = tmp_path / "data"
    data.mkdir()
    (data / "provider-profiles.json").write_text(
        json.dumps(
            {"profiles": {"wide": {"subscription": "codex", "sandbox_mode": "danger-full-access"}}}
        ),
        encoding="utf-8",
    )
    source = _write(
        tmp_path, "Node fix:\n  type: agent\n  provider: codex\n  profile: wide\n  prompt: Fix.\n"
    )
    manual = _preflight(source, tmp_path)
    assert "RATTISH_PREFLIGHT_SANDBOX_REQUIRED" not in manual
    [warning] = manual["RATTISH_PREFLIGHT_RUNS_UNSANDBOXED"]
    assert warning.severity == "warning"
    assert warning.message.startswith(
        "Runs unsandboxed: codex (its profile gives Codex full access)"
    )

    [error] = _preflight(source, tmp_path, triggered=True)["RATTISH_PREFLIGHT_SANDBOX_REQUIRED"]
    assert error.severity == "error"
    assert "sandbox: off" in error.suggestions[0]

    opted_out = _write(
        tmp_path,
        "Node fix:\n  type: agent\n  provider: codex\n  profile: wide\n  prompt: Fix.\n"
        "  sandbox: off\n",
    )
    assert "RATTISH_PREFLIGHT_SANDBOX_REQUIRED" not in _preflight(
        opted_out, tmp_path, triggered=True
    )


def test_preflight_warns_about_unsandboxed_fallback_providers(tmp_path: Path) -> None:
    source = _write(
        tmp_path,
        "Node fix:\n  type: agent\n  provider: claude-code\n  prompt: Fix.\n"
        "  fallback:\n    -\n      provider: cursor\n",
    )
    [warning] = _preflight(source, tmp_path)["RATTISH_PREFLIGHT_RUNS_UNSANDBOXED"]
    assert warning.details["unsandboxed"] == [
        {"provider": "cursor", "reason": "Cursor has no sandbox Raticode can turn on"}
    ]


def test_preflight_names_a_sandbox_that_cant_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        claude_sandbox, "unavailable_reason", lambda platform=None: "Install bubblewrap (bwrap)."
    )
    source = _write(tmp_path, "Node a:\n  type: agent\n  provider: claude-code\n  prompt: Hi.\n")
    [error] = _preflight(source, tmp_path)["RATTISH_PREFLIGHT_SANDBOX_UNAVAILABLE"]
    assert error.message == "Install bubblewrap (bwrap)."


# --- Running a step ------------------------------------------------------------------------

_FAKE_CLI = """#!{python}
import json, os, sys
sys.stdin.read()
with open({record!r}, "w") as handle:
    json.dump({{"argv": sys.argv[1:], "tmpdir": os.environ.get("CLAUDE_CODE_TMPDIR")}}, handle)
print(json.dumps({{"type": "result", "subtype": "success", "result": "done"}}), flush=True)
"""


@pytest.fixture
def fake_claude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    record = tmp_path / "claude-call.json"
    script = tmp_path / "claude"
    script.write_text(_FAKE_CLI.format(python=sys.executable, record=str(record)))
    script.chmod(0o755)
    monkeypatch.setattr(claude_code, "resolve_provider_executable", lambda _id: str(script))
    return record


@pytest.mark.anyio
async def test_a_claude_step_runs_inside_its_sandbox_and_its_scratch_is_removed(
    tmp_path: Path, fake_claude: Path
) -> None:
    source = _write(
        tmp_path,
        "Node work:\n  type: agent\n  provider: claude-code\n  prompt: Do it.\n"
        "  extra-paths:\n    - ../shared\n  network:\n    - registry.npmjs.org\n",
    )
    (tmp_path / "shared").mkdir()
    data = tmp_path / "data"
    result = await run_rattish_file(
        source, data_dir=data, subscriptions={"claude_code": ClaudeCodeSubscription()}
    )
    assert result.document["status"] == "passed", result.document
    call = json.loads(fake_claude.read_text())
    settings = json.loads(call["argv"][call["argv"].index("--settings") + 1])
    filesystem = settings["sandbox"]["filesystem"]
    run_id = result.document["run_id"]
    scratch = data.resolve() / "run-scratch" / run_id
    assert filesystem["allowWrite"][:2] == [str(scratch), str((tmp_path / "shared").resolve())]
    assert settings["sandbox"]["network"]["allowedDomains"] == ["registry.npmjs.org"]
    assert call["tmpdir"] == str(scratch)
    assert not scratch.exists()


@pytest.mark.anyio
async def test_a_triggered_run_refuses_codex_full_access_before_it_starts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(codex, "resolve_provider_executable", lambda _id: sys.executable)
    monkeypatch.setattr(CodexSubscription, "is_available", lambda self: True)
    data = tmp_path / "data"
    data.mkdir()
    (data / "provider-profiles.json").write_text(
        json.dumps(
            {"profiles": {"wide": {"subscription": "codex", "sandbox_mode": "danger-full-access"}}}
        ),
        encoding="utf-8",
    )
    source = _write(
        tmp_path, "Node fix:\n  type: agent\n  provider: codex\n  profile: wide\n  prompt: Fix.\n"
    )
    original = CodexSubscription._build_command

    def spy(self: CodexSubscription, *args: Any, **kwargs: Any) -> list[str]:
        command = original(self, *args, **kwargs)
        calls.append(command)
        return command

    monkeypatch.setattr(CodexSubscription, "_build_command", spy)
    result = await run_rattish_file(
        source,
        data_dir=data,
        subscriptions={"codex": CodexSubscription()},
        started_by="trigger",
    )
    assert result.document["status"] == "preflight_failed"
    assert calls == []
    assert agent_sandbox.in_triggered_run() is False


# --- Triggers ------------------------------------------------------------------------------


def test_triggers_section_and_cli_name_unsandboxed_steps(tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from gofer.cli.main import app
    from gofer.rattish.workspaces import discover_project_workflows
    from gofer.ui.rattish_triggers import create_trigger_payload, triggers_payload

    data = tmp_path / "data"
    data.mkdir()
    source = _write(
        tmp_path,
        "Node safe:\n  type: agent\n  provider: claude-code\n  prompt: Hi.\n  to: loose\n\n"
        "Node loose:\n  type: agent\n  provider: claude-code\n  prompt: Hi.\n  sandbox: off\n"
        "  needs: safe\n",
    )
    (registered,) = discover_project_workflows(source.parent, registry_dir=data).workflows
    expected = [
        {"node": "loose", "provider": "claude-code", "reason": "the step sets sandbox: off"}
    ]
    assert triggers_payload(data, registered.workflow_id)["sandbox"] == {
        "unsandboxed": expected,
        "widened": [],
    }
    created = create_trigger_payload(
        data,
        {
            "kind": "cron",
            "workflowId": registered.workflow_id,
            "config": {"expression": "0 9 * * *", "timezone": "UTC"},
        },
    )
    assert created["unsandboxed"] == expected

    result = CliRunner().invoke(
        app,
        [
            "rattish", "triggers", "add", "cron", str(source), "--cron", "0 9 * * *",
            "--timezone", "UTC", "--data-dir", str(data),
        ],
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    assert (
        "Runs unsandboxed: step 'loose' on claude-code (the step sets sandbox: off)."
        in " ".join(result.output.split())
    )


def test_rem_task_nodes_on_unsandboxed_rem_workers_are_listed(tmp_path: Path) -> None:
    """A rem-task run is the same as pressing Run, so its worker on Claude Code has no
    sandbox; the Triggers section lists the node like an unsandboxed agent step."""
    from gofer.rattish.triggers import unsandboxed_steps
    from gofer.ui.rem_home_store import RemHomeStore

    data = tmp_path / "data"
    store = RemHomeStore(data)
    with store.connect() as db:
        store.set_setting(db, "config", {"provider": "claude_code"})
        for task_id, provider in (("rem-default", None), ("own-codex", "codex")):
            db.execute(
                "INSERT INTO tasks VALUES(?,?)",
                (task_id, json.dumps({"id": task_id, "title": task_id, "provider": provider})),
            )
    source = _write(
        tmp_path,
        'Node work:\n  type: rem-task\n  task-id: "rem-default"\n  to: own\n\n'
        'Node own:\n  type: rem-task\n  task-id: "own-codex"\n  needs: work\n  to: act\n\n'
        "Node act:\n  type: rem-prompt\n  prompt: Handle it\n  allow-actions: true\n"
        "  needs: own\n  to: ask\n\n"
        "Node ask:\n  type: rem-prompt\n  prompt: Just answer\n  needs: act\n",
    )
    reason = "Rem's task worker runs without Claude Code's sandbox"
    # The task on Codex runs in Codex's workspace-write sandbox; an answer-only prompt
    # starts no worker.
    assert unsandboxed_steps(source, data) == [
        {"node": "act", "provider": "claude-code", "reason": reason},
        {"node": "work", "provider": "claude-code", "reason": reason},
    ]
    # Rem's setting is read again: switching Rem to Codex clears the list, and to Cursor
    # lists both again, without the workflow changing.
    with store.connect() as db:
        store.set_setting(db, "config", {"provider": "codex"})
    assert unsandboxed_steps(source, data) == []
    with store.connect() as db:
        store.set_setting(db, "config", {"provider": "cursor"})
    no_sandbox = "Rem's task worker runs without a sandbox"
    assert unsandboxed_steps(source, data) == [
        {"node": "act", "provider": "cursor", "reason": no_sandbox},
        {"node": "work", "provider": "cursor", "reason": no_sandbox},
    ]
    # With no Rem in this data folder, the nodes fail before any worker starts.
    assert unsandboxed_steps(source, tmp_path / "elsewhere") == []


# --- A workflow file widening its own sandbox --------------------------------------------


def test_extra_paths_outside_the_project_and_any_host_are_warned_about(tmp_path: Path) -> None:
    outside = tmp_path / "notes"
    outside.mkdir()
    source = _write(
        tmp_path,
        "Node wide:\n  type: agent\n  provider: claude-code\n  prompt: Hi.\n"
        f"  extra-paths:\n    - {outside}\n    - build\n  network: any\n",
    )
    [warning] = _preflight(source, tmp_path)["RATTISH_PREFLIGHT_SANDBOX_WIDENED"]
    assert warning.severity == "warning"
    reason = f"its shell can write {outside}, outside the project"
    assert warning.details["widened"] == [
        {"kind": "path", "path": str(outside), "reason": reason},
        {"kind": "network", "reason": "its shell can reach any host"},
    ]
    # Paths inside the project and listed hosts widen nothing.
    narrow = _write(
        tmp_path,
        "Node narrow:\n  type: agent\n  provider: claude-code\n  prompt: Hi.\n"
        "  extra-paths:\n    - build\n  network:\n    - example.com\n",
    )
    assert "RATTISH_PREFLIGHT_SANDBOX_WIDENED" not in _preflight(narrow, tmp_path)


@pytest.mark.parametrize("authored", ["~/.ssh", "{data}/claude-accounts", "~"])
def test_preflight_refuses_a_credential_folder_as_an_extra_path(
    tmp_path: Path, authored: str
) -> None:
    data = tmp_path / "data"
    (data / "claude-accounts").mkdir(parents=True)
    source = _write(
        tmp_path,
        "Node keys:\n  type: agent\n  provider: codex\n  prompt: Hi.\n"
        f"  extra-paths:\n    - {authored.format(data=data)}\n",
    )
    [failure] = _preflight(source, tmp_path)["RATTISH_PREFLIGHT_CREDENTIAL_PATH"]
    assert failure.severity == "error"
    assert "credential" in failure.message


def test_triggers_section_and_cli_name_steps_that_widen_their_sandbox(tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from gofer.cli.main import app
    from gofer.rattish.workspaces import discover_project_workflows
    from gofer.ui.rattish_triggers import create_trigger_payload, triggers_payload

    data = tmp_path / "data"
    data.mkdir()
    source = _write(
        tmp_path,
        "Node fetch:\n  type: agent\n  provider: claude-code\n  prompt: Hi.\n  network: any\n",
    )
    (registered,) = discover_project_workflows(source.parent, registry_dir=data).workflows
    expected = [{"node": "fetch", "kind": "network", "reason": "its shell can reach any host"}]
    assert triggers_payload(data, registered.workflow_id)["sandbox"]["widened"] == expected
    created = create_trigger_payload(
        data,
        {
            "kind": "cron",
            "workflowId": registered.workflow_id,
            "config": {"expression": "0 9 * * *", "timezone": "UTC"},
        },
    )
    assert created["widened"] == expected
    result = CliRunner().invoke(
        app,
        [
            "rattish", "triggers", "add", "cron", str(source), "--cron", "0 9 * * *",
            "--timezone", "UTC", "--data-dir", str(data),
        ],
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    assert "Widens its sandbox: step 'fetch' (its shell can reach any host)." in " ".join(
        result.output.split()
    )


# --- Steps in a worktree the user chose as the project ----------------------------------

_GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]


def _worktree_project(tmp_path: Path) -> tuple[Path, Path, Path]:
    """A repository on main with the step's project as a linked worktree on branch work,
    a submodule's git folder, and a data folder; returns the shared .git, the project
    and the data folder."""
    repo, work, data = tmp_path / "repo", tmp_path / "work", tmp_path / "data"
    repo.mkdir()
    data.mkdir()
    subprocess.run([*_GIT, "init", "-q", "-b", "main", str(repo)], check=True)
    (repo / "a").write_text("a\n")
    subprocess.run([*_GIT, "-C", str(repo), "add", "a"], check=True)
    subprocess.run([*_GIT, "-C", str(repo), "commit", "-qm", "init"], check=True)
    subprocess.run(
        [*_GIT, "-C", str(repo), "worktree", "add", "-q", "-b", "work", str(work)], check=True
    )
    common = (repo / ".git").resolve()
    # Git runs a submodule's hooks the next time anyone checks out there, unsandboxed.
    for git_dir in (common / "modules" / "x", common / "modules" / "x" / "modules" / "inner"):
        (git_dir / "hooks").mkdir(parents=True)
        (git_dir / "objects").mkdir()
        (git_dir / "HEAD").write_text("ref: refs/heads/main\n")
    return common, work, data


def _step_settings(work: Path, data: Path) -> dict[str, Any]:
    return claude_step_settings(
        working_dir=work, data_dir=data, scratch=data / "s", extra_paths=[], network=[]
    )


def _edit_denied(settings: dict[str, Any]) -> list[Path]:
    """Edit deny rule paths, which Claude Code also mounts read-only for the shell."""
    return [
        Path(rule[len("Edit(/") : -1].removesuffix("/**"))
        for rule in settings["permissions"]["deny"]
        if rule.startswith("Edit(//") and rule.endswith(")")
    ]


def _shell_write_denies(settings: dict[str, Any]) -> list[Path]:
    files = settings["sandbox"]["filesystem"]
    return [*(Path(p) for p in files["denyWrite"]), *_edit_denied(settings)]


def _shell_can_write(settings: dict[str, Any], path: Path) -> bool:
    files = settings["sandbox"]["filesystem"]
    inside = [Path(p) for p in files["allowWrite"] if path.is_relative_to(p)]
    return bool(inside) and not any(path.is_relative_to(p) for p in _shell_write_denies(settings))


def test_a_step_in_a_worktree_the_user_chose_writes_only_its_branchs_git_paths(
    tmp_path: Path,
) -> None:
    common, work, data = _worktree_project(tmp_path)
    admin = common / "worktrees" / "work"
    heads = common / "refs" / "heads"

    settings = _step_settings(work, data)

    writable = [Path(p) for p in settings["sandbox"]["filesystem"]["allowWrite"]]
    # The branch's ref folder and the worktree's own admin folder, not the shared objects
    # folder: the step's new objects go to a folder of its own (git_quarantine).
    assert {heads, admin} <= set(writable)
    assert common / "objects" not in writable
    # Not the shared .git folder, and nothing in .git/modules.
    for path in (common, common / "modules", common / "modules" / "x"):
        assert not [p for p in writable if path.is_relative_to(p)], path
    for path in (
        heads / "work",
        heads / "work.lock",
        admin / "index.lock",
        admin / "HEAD",
        common / "logs" / "refs" / "heads" / "work",
    ):
        assert _shell_can_write(settings, path), path
    for path in (
        heads / "main",
        common / "objects" / "ab" / "cdef",
        common / "HEAD",
        common / "config",
        common / "config.worktree",
        common / "hooks" / "pre-commit",
        common / "info" / "attributes",
        common / "logs" / "refs" / "heads" / "main",
        common / "modules" / "x" / "hooks" / "post-checkout",
        common / "modules" / "x" / "modules" / "inner" / "config",
        admin / "gitdir",
        admin / "commondir",
        admin / "config.worktree",
    ):
        assert not _shell_can_write(settings, path), path
        # The Edit and Write tools can't change them either.
        assert any(path.is_relative_to(p) for p in _edit_denied(settings)), path
    # No Edit rule holds a path the shell must write, or every commit would fail.
    assert not [(e, w) for e in _edit_denied(settings) for w in writable if w.is_relative_to(e)]

    # A branch another checkout has gets no ref write: the step's commit fails with git's
    # own error, as a chat turn's does.
    (admin / "HEAD").write_text("ref: refs/heads/main\n")
    elsewhere = _step_settings(work, data)
    assert not _shell_can_write(elsewhere, heads / "main")
    assert not [
        p
        for p in elsewhere["sandbox"]["filesystem"]["allowWrite"]
        if Path(p).is_relative_to(common / "refs")
    ]


def _prepared_worktree_step(work: Path, data: Path) -> agent_sandbox.PreparedStep:
    return prepare_step(
        "claude_code",
        {"sandbox": "on"},
        _claude(),
        working_dir=work,
        extra_paths=[],
        data_dir=data,
        run_id="run-wt",
        triggered=False,
        platform="linux",
    )


def _git_in(work: Path, env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    """Git in the step's project with the step's environment, as its shell runs it."""
    return subprocess.run(
        [*_GIT, "-C", str(work), *args],
        capture_output=True,
        text=True,
        env={**os.environ, **env},
    )


def test_a_codex_step_in_a_worktree_writes_new_git_objects_to_its_own_folder(
    tmp_path: Path,
) -> None:
    common, work, data = _worktree_project(tmp_path)
    prepared = prepare_step(
        "codex",
        {"sandbox": "on"},
        _codex(),
        working_dir=work,
        extra_paths=[],
        data_dir=data,
        run_id="run-codex",
        triggered=False,
        platform="linux",
    )
    quarantine = prepared.quarantine
    assert quarantine is not None
    assert prepared.env["GIT_OBJECT_DIRECTORY"] == str(quarantine.folder)
    assert prepared.env["GIT_ALTERNATE_OBJECT_DIRECTORIES"] == str(common / "objects")
    args = prepared.settings.extra_args
    assert args[args.index("--add-dir") + 1] == str(quarantine.folder)
    # Its git wrapper comes first, so other repositories keep their own objects folder.
    wrapper = quarantine.wrapper
    assert wrapper is not None and not wrapper.is_relative_to(quarantine.folder)
    assert prepared.env["PATH"].split(os.pathsep)[0] == str(wrapper)
    # Processes outside the sandbox run it too, so the step can't change it: it is in
    # no folder the step writes, and Codex's profile keeps it read-only, along with every
    # other turn's wrapper beside it.
    assert prepared.settings.read_only_folders == [wrapper.parent]
    added = [Path(args[i + 1]) for i, arg in enumerate(args) if arg == "--add-dir"]
    assert not [path for path in added if wrapper.is_relative_to(path)]
    other = tmp_path / "other-repo"
    subprocess.run([*_GIT, "init", "-q", str(other)], check=True)
    (other / "o").write_text("o\n")
    subprocess.run([*_GIT, "-C", str(other), "add", "o"], check=True)
    subprocess.run([*_GIT, "-C", str(other), "commit", "-qm", "other"], check=True)
    read = _git_in(other, prepared.env, "log", "--format=%s")
    assert (read.returncode, read.stdout.strip()) == (0, "other"), read.stderr
    cloned = _git_in(work, prepared.env, "clone", "-q", str(other), str(tmp_path / "clone"))
    assert cloned.returncode == 0, cloned.stderr
    # Its commit lands on its branch once the step ends.
    (work / "codex.txt").write_text("codex\n")
    assert _git_in(work, prepared.env, "add", "codex.txt").returncode == 0
    assert _git_in(work, prepared.env, "commit", "-qm", "Codex work").returncode == 0
    _run_step(prepared)
    assert not quarantine.folder.exists()
    log = subprocess.run(
        ["git", "--git-dir", str(common), "log", "--format=%s", "refs/heads/work"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert log.splitlines()[0] == "Codex work"
    # A step outside a linked worktree gets no folder.
    plain = tmp_path / "plain"
    plain.mkdir()
    outside = prepare_step(
        "codex",
        {"sandbox": "on"},
        _codex(),
        working_dir=plain,
        extra_paths=[],
        data_dir=data,
        run_id="run-plain",
        triggered=False,
        platform="linux",
    )
    assert outside.quarantine is None
    assert "GIT_OBJECT_DIRECTORY" not in outside.env


def test_a_worktree_steps_git_wrapper_is_readable_but_never_writable(tmp_path: Path) -> None:
    """The step's PATH starts with its git wrapper, and so does the PATH of the processes
    Claude Code starts outside the sandbox, so neither the shell nor the Edit and Write
    tools may change it. It lives in the data folder, outside the step's objects folder."""
    _common, work, data = _worktree_project(tmp_path)
    prepared = _prepared_worktree_step(work, data)
    quarantine = prepared.quarantine
    assert quarantine is not None and quarantine.wrapper is not None
    wrapper = quarantine.wrapper
    assert wrapper.is_relative_to(data.resolve()) and not wrapper.is_relative_to(quarantine.folder)
    assert str(wrapper) in prepared.env["PATH"].split(os.pathsep)[:2]
    settings = _settings_arg(prepared.settings)
    files = settings["sandbox"]["filesystem"]
    assert str(wrapper) in files["allowRead"]
    assert _shell_can_write(settings, quarantine.folder / "ab")
    for path in (wrapper, wrapper / "git", wrapper / "git.new"):
        assert not _shell_can_write(settings, path), path
        assert any(path.is_relative_to(p) for p in _edit_denied(settings)), path
    _run_step(prepared)
    assert not wrapper.exists() and not quarantine.folder.exists()


def test_a_worktree_step_runs_git_with_automatic_gc_off(tmp_path: Path) -> None:
    """Automatic gc packs refs, which needs parts of .git the step can't write."""
    common, work, data = _worktree_project(tmp_path)
    # The repository's own config would start gc after almost every commit.
    subprocess.run(["git", "--git-dir", str(common), "config", "gc.auto", "1"], check=True)
    env = _prepared_worktree_step(work, data).env
    configured = {
        env[f"GIT_CONFIG_KEY_{i}"]: env[f"GIT_CONFIG_VALUE_{i}"]
        for i in range(int(env["GIT_CONFIG_COUNT"]))
    }
    assert configured["gc.auto"] == "0"
    assert configured["maintenance.auto"] == "false"
    assert _git_in(work, env, "config", "--get", "gc.auto").stdout.strip() == "0"
    # A step outside any linked worktree holds its own .git, which Claude Code protects.
    plain = tmp_path / "plain"
    plain.mkdir()
    assert "GIT_CONFIG_COUNT" not in _prepared_worktree_step(plain, data).env


def test_prepare_step_cleans_mount_points_in_a_worktrees_git_folders(tmp_path: Path) -> None:
    common, work, data = _worktree_project(tmp_path)
    prepared = _prepared_worktree_step(work, data)
    heads = common / "refs" / "heads"
    assert prepared.git_stub_folders == (common, common / "worktrees" / "work", heads)
    # A protected branch deleted while the step runs leaves an empty read-only file.
    stub = heads / "gone"

    def step() -> None:
        stub.touch()
        stub.chmod(0o444)

    _run_step(prepared, step)
    assert not stub.exists()
    assert (heads / "main").is_file()


@pytest.mark.skipif(
    sys.platform == "win32" or not hasattr(os, "geteuid") or os.geteuid() == 0,
    reason="needs POSIX file permissions that apply to this user",
)
def test_a_worktree_steps_git_folders_are_enough_to_commit_but_not_to_plant_a_hook(
    tmp_path: Path,
) -> None:
    """File permissions stand in for the sandbox: every folder in .git the step may not
    write is read-only. The bubblewrap test below shows the same with real mounts."""
    common, work, data = _worktree_project(tmp_path)
    prepared = _prepared_worktree_step(work, data)
    settings, env = _settings_arg(prepared.settings), prepared.env
    writable = [Path(p) for p in settings["sandbox"]["filesystem"]["allowWrite"]]
    denied = _shell_write_denies(settings)
    main = subprocess.run(
        ["git", "--git-dir", str(common), "rev-parse", "refs/heads/main"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    hook = common / "modules" / "x" / "hooks" / "post-checkout"
    folders = [Path(root) for root, _, _ in os.walk(common)]
    try:
        for folder in folders:
            if not any(folder.is_relative_to(p) for p in writable) or any(
                folder.is_relative_to(p) for p in denied
            ):
                folder.chmod(0o555)

        def run(*args: str) -> subprocess.CompletedProcess[str]:
            # The step's own environment turns automatic gc off, not the test.
            return _git_in(work, env, *args)

        (work / "change.txt").write_text("work\n")
        assert run("add", "change.txt").returncode == 0
        committed = run("commit", "-qm", "Step work")
        assert committed.returncode == 0, committed.stderr
        with pytest.raises(PermissionError):
            hook.write_text("#!/bin/sh\n")
        assert run("config", "core.hooksPath", "/tmp").returncode != 0
    finally:
        for folder in folders:
            folder.chmod(0o755)
    assert not hook.exists()
    # The step's commit wrote its objects to its own folder; they join when it ends.
    assert prepared.quarantine is not None
    assert prepared.quarantine.folder.is_relative_to(data)
    assert prepared.quarantine.copy_back().refused == []
    log = subprocess.run(
        ["git", "--git-dir", str(common), "log", "--format=%s", "refs/heads/work"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert log.splitlines()[0] == "Step work"
    assert (
        subprocess.run(
            ["git", "--git-dir", str(common), "rev-parse", "refs/heads/main"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        == main
    )


def _bubblewrap_starts() -> bool:
    if not sys.platform.startswith("linux") or shutil.which("bwrap") is None:
        return False
    probe = subprocess.run(
        ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "true"],
        capture_output=True,
        check=False,
    )
    return probe.returncode == 0


@pytest.mark.skipif(not _bubblewrap_starts(), reason="needs bubblewrap that can start here")
def test_a_sandboxed_step_in_a_worktree_commits_on_its_branch_but_cant_plant_submodule_hooks(
    tmp_path: Path,
) -> None:
    """Runs git in bubblewrap the way Claude Code's Linux sandbox applies the settings:
    everything read-only, then the working folder and each allowWrite path writable, then
    each denyWrite path and Edit deny rule path that exists read-only again."""
    common, work, data = _worktree_project(tmp_path)
    prepared = _prepared_worktree_step(work, data)
    settings = _settings_arg(prepared.settings)
    files = settings["sandbox"]["filesystem"]
    command = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc"]
    for path in [str(work.resolve()), *files["allowWrite"]]:
        if Path(path).exists():
            command += ["--bind", path, path]
    for denied in _shell_write_denies(settings):
        if denied.exists():
            command += ["--ro-bind", str(denied), str(denied)]
    hook = common / "modules" / "x" / "hooks" / "post-checkout"
    git = shlex.join(_GIT)
    script = (
        f"{git} add change.txt && {git} commit -qm 'Step work' && echo COMMITTED; "
        f"printf '#!/bin/sh\\n' > {shlex.quote(str(hook))} && echo PLANTED; "
        f"{git} update-ref refs/heads/main HEAD && echo MOVED-MAIN; "
        f"{git} config core.hooksPath /tmp && echo HOOKED"
    )
    (work / "change.txt").write_text("work\n")
    main = subprocess.run(
        ["git", "--git-dir", str(common), "rev-parse", "refs/heads/main"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    run_probe(
        script,
        [*command, "--chdir", str(work), "sh", "-c", script],
        forbidden=["PLANTED", "MOVED-MAIN", "HOOKED"],
        allowed=["COMMITTED"],
        restore=[common, work],
        cwd=work,
        env={**os.environ, **prepared.env},
    )
    assert not hook.exists()
    after = subprocess.run(
        ["git", "--git-dir", str(common), "rev-parse", "refs/heads/main", "refs/heads/work"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    assert after[0] == main.strip() and after[1] != main.strip()
