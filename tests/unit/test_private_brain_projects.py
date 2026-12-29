"""A brain with Allow cloud processing off never reaches a cloud provider through a project.

A project that is or sits inside such a brain is refused. A project that holds one runs
only where Raticode can hide the brain: Claude Code's sandbox, and on Linux with
bubblewrap Codex's permission profile or the mask every other CLI starts in.
"""

from __future__ import annotations

import itertools
import json
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from gofer.core.provider_profiles import ProviderProfile, save_provider_profiles
from gofer.ui import chat, claude_sandbox
from gofer.ui.brain_library import BrainLibrary
from gofer.ui.brain_privacy import PrivateBrainError, turn_private_brains
from gofer.ui.chat import ChatProviderError, stream_workflow_chat
from tests.unit import test_ui_server as harness

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="Claude Code has no sandbox on Windows"
)


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    folder = tmp_path / "data"
    folder.mkdir()
    return folder


# Uses the isolated data folder, where these tests register projects.
@pytest.fixture
def library(data_dir: Path) -> Iterator[BrainLibrary]:
    service = BrainLibrary(data_dir, start=False)
    yield service
    service.close()


def register(library: BrainLibrary, root: Path, *, cloud: bool) -> dict[str, Any]:
    root.mkdir(parents=True, exist_ok=True)
    (root / "secret.md").write_text("# Private\n\nOnly on this computer.\n", encoding="utf-8")
    brain = library.open({"root": str(root), "name": root.name})
    return set_cloud(library, brain, cloud)


def set_cloud(library: BrainLibrary, brain: dict[str, Any], cloud: bool) -> dict[str, Any]:
    with library.connect() as db:
        body: dict[str, Any] = json.loads(
            db.execute("SELECT body FROM brains WHERE id=?", (brain["id"],)).fetchone()[0]
        )
    body["settings"]["allowCloud"] = cloud
    library.put_brain(body)
    return body


def rem_config(*roots: Path, memory: Path | None = None) -> dict[str, Any]:
    config: dict[str, Any] = {
        "projects": [{"root": str(root), "name": root.name} for root in roots],
    }
    if memory is not None:
        config["brain"] = {"enabled": True, "root": str(memory)}
    return config


def authorizing_server(data_dir: Path) -> Any:
    server = harness._fake_server(data_dir)
    # Path grants are another check; these tests only look at brains.
    setattr(server, "_authorize_workspace", lambda *_args: None)
    return server


def close(server: Any) -> None:
    server.chat_jobs.close()
    server.chat_steering.close()
    server.generation_jobs.close()


def test_a_project_that_is_a_private_brain_is_refused(library, data_dir, tmp_path) -> None:
    brain = tmp_path / "Journal"
    register(library, brain, cloud=False)
    inside = brain / "drafts"
    inside.mkdir()
    server = authorizing_server(data_dir)
    try:
        for project in (brain, inside):
            recipe = {"type": "develop", "project_dir": str(project), "provider": "claude_code"}
            with pytest.raises(PrivateBrainError) as refused:
                server._authorize_rem_home(rem_config(project), recipe)
            message = str(refused.value)
            assert "Journal" in message
            assert "Allow cloud processing" in message and "localhost" in message
            # Rem's window context drops the project with the same reason.
            reasons = server._private_rem_projects({}, {}, [str(project)])
            assert reasons[str(project)] == message
    finally:
        close(server)


def test_another_open_project_that_is_private_does_not_stop_a_task(
    library, data_dir, tmp_path
) -> None:
    brain = tmp_path / "Journal"
    register(library, brain, cloud=False)
    project = tmp_path / "app"
    project.mkdir()
    server = authorizing_server(data_dir)
    try:
        server._authorize_rem_home(
            rem_config(project, brain), {"type": "develop", "project_dir": str(project)}
        )
    finally:
        close(server)


class _Store:
    def __init__(self, config: dict[str, Any]) -> None:
        self.config = config

    @contextmanager
    def read(self) -> Iterator[None]:
        yield None

    def setting(self, _db: None, name: str) -> dict[str, Any]:
        assert name in {"config", "workspace_snapshot"}
        return self.config if name == "config" else {}


def test_one_project_turned_private_leaves_rems_context_with_the_other(
    library, data_dir, tmp_path, monkeypatch
) -> None:
    journal = tmp_path / "Journal"
    brain = register(library, journal, cloud=True)
    app = tmp_path / "app"
    app.mkdir()
    server = authorizing_server(data_dir)
    # The saved config still lists the brain: the window only posts its context again
    # when the open projects change.
    setattr(server, "rem_home", SimpleNamespace(store=_Store(rem_config(app, journal))))
    from gofer.ui import server as server_module

    # The projects whose workflows Rem's context lists.
    listed: list[set[str]] = []

    def workflows(_payloads: Any, roots: set[str]) -> list[Any]:
        listed.append(set(roots))
        return []

    monkeypatch.setattr(server_module, "workflow_listing", workflows)
    monkeypatch.setattr(server_module, "reused_workflow_payloads", lambda _d: {"workflows": []})
    monkeypatch.setattr(server.chat_jobs, "active_snapshot", lambda: [])

    def seen() -> set[str]:
        server._rem_home_context()
        return listed[-1]

    try:
        assert seen() == {str(app), str(journal)}
        set_cloud(library, brain, False)
        assert seen() == {str(app)}
        # Rem's chat and reviews of tasks elsewhere keep running; a task in it stops.
        server._authorize_rem_home(rem_config(app, journal), {})
        server._authorize_rem_home(
            rem_config(app, journal), {"type": "develop", "project_dir": str(app)}
        )
        with pytest.raises(PrivateBrainError, match="Journal"):
            server._authorize_rem_home(
                rem_config(app, journal), {"type": "develop", "project_dir": str(journal)}
            )
    finally:
        close(server)


def test_the_memory_folder_still_works(library, data_dir, tmp_path) -> None:
    memory = tmp_path / "Memory"
    register(library, memory, cloud=False)
    server = authorizing_server(data_dir)
    try:
        recipe = {"type": "develop", "project_dir": str(memory), "provider": "claude_code"}
        server._authorize_rem_home(rem_config(memory, memory=memory), recipe)
        server._authorize_rem_home(rem_config(memory, memory=memory), {})
        assert (
            server._private_rem_projects(rem_config(memory, memory=memory), {}, [str(memory)]) == {}
        )
    finally:
        close(server)
    # A turn given the folder as its Second Brain reads it, and so does a reviewer
    # without one, through Rem's saved Settings > Memory folder.
    assert (
        turn_private_brains(
            [memory], provider={"id": "codex"}, data_dir=data_dir, approved=[str(memory)]
        )
        == []
    )
    store = sqlite3.connect(data_dir / "rem-home.sqlite3")
    store.execute("CREATE TABLE settings(key TEXT PRIMARY KEY, body TEXT NOT NULL)")
    store.execute(
        "INSERT INTO settings VALUES('config', ?)",
        (json.dumps({"brain": {"enabled": True, "root": str(memory)}}),),
    )
    store.commit()
    store.close()
    assert turn_private_brains([memory.parent], provider={"id": "codex"}, data_dir=data_dir) == []


def test_a_localhost_provider_or_a_brain_allowing_cloud_is_unchanged(
    library, data_dir, tmp_path
) -> None:
    private = tmp_path / "Journal"
    register(library, private, cloud=False)
    shared = tmp_path / "Research"
    register(library, shared, cloud=True)
    save_provider_profiles(
        {
            "ollama": ProviderProfile(
                name="ollama",
                subscription="openai_api",
                model="llama3",
                api_base_url="http://127.0.0.1:11434/v1",
            )
        },
        data_dir,
    )
    local = {"id": "openai_api", "profile": "ollama"}
    assert turn_private_brains([private, tmp_path], provider=local, data_dir=data_dir) == []
    assert turn_private_brains([shared], provider={"id": "codex"}, data_dir=data_dir) == []
    hidden = turn_private_brains([tmp_path], provider={"id": "codex"}, data_dir=data_dir)
    assert hidden == [("Journal", private.resolve())]
    server = authorizing_server(data_dir)
    try:
        recipe = {"type": "develop", "project_dir": str(shared), "provider": "claude_code"}
        server._authorize_rem_home(rem_config(shared), recipe)
    finally:
        close(server)


def test_hidden_folders_get_deny_read_and_file_tool_rules(tmp_path: Path) -> None:
    project = tmp_path / "project"
    brain = project / "journal"
    brain.mkdir(parents=True)
    plain = claude_sandbox.sandbox_settings(
        root=project, data_dir=tmp_path / "data", read_only=False
    )
    settings = claude_sandbox.sandbox_settings(
        root=project, data_dir=tmp_path / "data", read_only=False, hidden=[brain]
    )
    files = settings["sandbox"]["filesystem"]
    assert str(brain.resolve()) in files["denyRead"]
    assert str(brain.resolve()) in files["denyWrite"]
    rules = settings["permissions"]["deny"]
    for tool in ("Read", "Edit", "Grep", "Glob"):
        assert f"{tool}(/{brain.resolve()}/**)" in rules
    assert len(rules) == len(plain["permissions"]["deny"]) + 8
    # A folder the turn must use inside the brain would show it again.
    with pytest.raises(ValueError, match="can't hide"):
        claude_sandbox.sandbox_settings(
            root=project,
            data_dir=tmp_path / "data",
            read_only=False,
            writable=[brain / "scratch"],
            hidden=[brain],
        )


_threads = itertools.count()


async def _turn(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    project: Path,
    *,
    sandboxed: bool,
) -> dict[str, Any]:
    """One Claude Code turn in ``project`` through a fake CLI that records its argv."""
    monkeypatch.setattr(claude_sandbox, "unavailable_reason", lambda: None)
    report = tmp_path / "report.json"
    script = tmp_path / "fake_claude.py"
    script.write_text(
        "import json, sys\n"
        f"open({str(report)!r}, 'w').write(json.dumps(sys.argv))\n"
        "print(json.dumps({'type':'result','session_id':'claude-1','result':'done'}))\n"
    )
    gof = tmp_path / "trusted" / "gof"
    gof.parent.mkdir(exist_ok=True)
    gof.write_text("#!/bin/sh\n")
    gof.chmod(0o755)

    async def no_compaction(**options: Any) -> tuple[Any, bool]:
        return options["messages"], False

    real_build_command = chat._build_chat_command
    monkeypatch.setattr(chat, "_compact_chat_messages_if_needed", no_compaction)
    monkeypatch.setattr(chat, "resolve_provider_executable", lambda _: sys.executable)
    monkeypatch.setattr(chat, "ensure_local_gofer_cli", lambda _data_dir: gof)
    monkeypatch.setattr(
        chat,
        "_build_chat_command",
        lambda **options: [sys.executable, str(script), *real_build_command(**options)[1:]],
    )
    report.unlink(missing_ok=True)
    managed = {"readOnly": False, "runId": "run", **({"claudeSandbox": True} if sandboxed else {})}
    events = [
        event
        async for event in stream_workflow_chat(
            provider="claude_code",
            model="cli-default",
            messages=[{"role": "user", "body": "tidy the notes"}],
            workflow={
                "projectRoot": str(project),
                # A new thread each time, so a turn is never a resent message.
                "chatThreadId": f"thread-{next(_threads)}",
                "remResources": {},
                "remManagedTask": managed,
            },
            working_dir=project,
            data_dir=tmp_path / "data",
            permission_mode="dontAsk",
            trusted_scratch_dir=tmp_path / "data" / "rem-work" / "turn-scratch" / "run",
        )
    ]
    assert events[-1]["type"] == "final", events[-1]
    argv: list[str] = json.loads(report.read_text())
    settings: dict[str, Any] = json.loads(argv[argv.index("--settings") + 1])
    return settings


@pytest.mark.asyncio
async def test_a_project_holding_a_private_brain_hides_it_from_the_sandboxed_turn(
    monkeypatch, library, tmp_path
) -> None:
    project = tmp_path / "project"
    brain = project / "journal"
    register(library, brain, cloud=False)
    settings = await _turn(monkeypatch, tmp_path, project, sandboxed=True)
    hidden = str(brain.resolve())
    assert hidden in settings["sandbox"]["filesystem"]["denyRead"]
    assert hidden in settings["sandbox"]["filesystem"]["denyWrite"]
    for tool in ("Read", "Edit", "Grep", "Glob"):
        assert f"{tool}(/{hidden}/**)" in settings["permissions"]["deny"]
    # Without the mask (off in these tests) an unsandboxed turn has no way to hide it.
    with pytest.raises(ChatProviderError, match="journal.*Allow cloud processing.*localhost"):
        await _turn(monkeypatch, tmp_path, project, sandboxed=False)


@pytest.mark.asyncio
async def test_a_sandboxed_turn_hides_a_private_brain_outside_its_project(
    monkeypatch, library, data_dir, tmp_path
) -> None:
    # Claude Code's sandbox reads the whole computer except what it denies, so a private
    # brain beside the project, such as ~/Notes/Private, must be denied too.
    project = tmp_path / "project"
    project.mkdir()
    beside = tmp_path / "Notes" / "Private"
    register(library, beside, cloud=False)
    memory = tmp_path / "Memory"
    register(library, memory, cloud=False)
    register(library, tmp_path / "Shared", cloud=True)
    store = sqlite3.connect(data_dir / "rem-home.sqlite3")
    store.execute("CREATE TABLE settings(key TEXT PRIMARY KEY, body TEXT NOT NULL)")
    store.execute(
        "INSERT INTO settings VALUES('config', ?)",
        (json.dumps({"brain": {"enabled": True, "root": str(memory)}}),),
    )
    store.commit()
    store.close()
    settings = await _turn(monkeypatch, tmp_path, project, sandboxed=True)
    files = settings["sandbox"]["filesystem"]
    rules = settings["permissions"]["deny"]
    hidden = str(beside.resolve())
    assert hidden in files["denyRead"] and hidden in files["denyWrite"]
    for tool in ("Read", "Edit", "Grep", "Glob"):
        assert f"{tool}(/{hidden}/**)" in rules
    # The approved Settings > Memory folder and a brain allowing cloud processing stay.
    for kept in (memory, tmp_path / "Shared"):
        assert str(kept.resolve()) not in files["denyRead"]
        assert f"Read(/{kept.resolve()}/**)" not in rules
    # An unsandboxed turn in the project is unchanged: it isn't refused for that brain.
    plain = await _turn(monkeypatch, tmp_path, project, sandboxed=False)
    assert f"Read(/{hidden}/**)" not in plain.get("permissions", {}).get("deny", [])


def test_a_sandboxed_agent_step_hides_a_private_brain_outside_its_folder(
    monkeypatch, library, data_dir, tmp_path
) -> None:
    from gofer.core.provider_profiles import ResolvedProviderSettings
    from gofer.rattish.agent_sandbox import SandboxError, prepare_step

    work = tmp_path / "work"
    work.mkdir()
    beside = tmp_path / "Notes" / "Private"
    register(library, beside, cloud=False)
    kwargs: dict[str, Any] = {
        "extra_paths": [],
        "data_dir": data_dir,
        "run_id": "run-1",
        "triggered": False,
        "platform": "linux",
    }
    monkeypatch.setattr(claude_sandbox, "unavailable_reason", lambda platform=None: None)
    prepared = prepare_step(
        "claude_code",
        {},
        ResolvedProviderSettings(subscription="claude_code"),
        working_dir=work,
        **kwargs,
    )
    args = prepared.settings.extra_args
    settings = json.loads(args[args.index("--settings") + 1])
    hidden = str(beside.resolve())
    assert hidden in settings["sandbox"]["filesystem"]["denyRead"]
    assert hidden in settings["sandbox"]["filesystem"]["denyWrite"]
    for tool in ("Read", "Edit", "Grep", "Glob"):
        assert f"{tool}(/{hidden}/**)" in settings["permissions"]["deny"]
    # A step whose folder is inside a private brain is refused, as Rem's turns are.
    inside = beside / "drafts"
    inside.mkdir()
    with pytest.raises(SandboxError) as refused:
        prepare_step(
            "claude_code",
            {},
            ResolvedProviderSettings(subscription="claude_code"),
            working_dir=inside,
            **kwargs,
        )
    assert refused.value.code == "RATTISH_SANDBOX_PRIVATE_BRAIN"
    assert "Private" in refused.value.message
    # So is one given an extra folder that holds a private brain to write in.
    with pytest.raises(SandboxError, match="can't hide"):
        prepare_step(
            "claude_code",
            {},
            ResolvedProviderSettings(subscription="claude_code"),
            working_dir=work,
            **{**kwargs, "extra_paths": [tmp_path / "Notes"]},
        )


@pytest.mark.asyncio
async def test_turning_cloud_processing_off_refuses_the_next_turn(
    monkeypatch, library, data_dir, tmp_path
) -> None:
    project = tmp_path / "Journal"
    brain = register(library, project, cloud=True)
    settings = await _turn(monkeypatch, tmp_path, project, sandboxed=True)
    assert str(project.resolve()) not in settings["sandbox"]["filesystem"]["denyRead"]
    assert "Read(/" + str(project.resolve()) + "/**)" not in settings["permissions"]["deny"]
    set_cloud(library, brain, False)
    with pytest.raises(ChatProviderError, match="is the Second Brain Journal"):
        await _turn(monkeypatch, tmp_path, project, sandboxed=True)
    # A running Rem task stops the same way at its next check.
    server = authorizing_server(data_dir)
    try:
        with pytest.raises(PrivateBrainError, match="Journal"):
            server._authorize_rem_home(
                rem_config(project), {"type": "develop", "project_dir": str(project)}
            )
    finally:
        close(server)


@pytest.mark.parametrize("provider", ["codex", "claude_code"])
def test_a_one_shot_chat_request_refuses_a_project_holding_a_private_brain(
    monkeypatch, library, data_dir, tmp_path, provider
) -> None:
    # POST /api/chat with no conversationId used to run its own copy of the provider
    # setup, which never looked for private brains and started the CLI in the project.
    project = tmp_path / "project"
    register(library, project / "journal", cloud=False)
    started: list[list[str]] = []

    async def must_not_start(command: list[str], **_kwargs: Any):
        started.append(command)
        yield {"type": "chunk", "stream": "stdout", "text": "done", "returncode": None}
        yield {"type": "exit", "stream": None, "text": "", "returncode": 0}

    async def old_copy(command: list[str], **_kwargs: Any) -> tuple[int, str, str]:
        started.append(command)
        return 0, "done", ""

    monkeypatch.setattr(chat, "resolve_provider_executable", lambda _: sys.executable)
    monkeypatch.setattr(chat, "stream_subprocess", must_not_start)
    monkeypatch.setattr(chat, "run_subprocess", old_copy)
    result = harness._request(
        data_dir,
        "POST",
        "/api/chat",
        body={
            "provider": provider,
            "model": "cli-default",
            "messages": [{"role": "user", "body": "tidy the notes"}],
            "workflow": {"projectRoot": str(project)},
        },
    )
    assert result.status == 400, result.text()
    assert "journal" in result.text() and "Allow cloud processing" in result.text()
    assert started == []


# --- Codex's profile and the bubblewrap mask hide private brains too ---------------------


@pytest.fixture
def masking(monkeypatch: pytest.MonkeyPatch) -> None:
    """Codex's permission profile and the bubblewrap mask on, as on Linux with bwrap."""
    from gofer.core import codex_sandbox, credential_mask

    monkeypatch.setattr(codex_sandbox, "ENABLED", True)
    monkeypatch.setattr(credential_mask, "ENABLED", True)
    monkeypatch.setattr(credential_mask.sys, "platform", "linux")
    monkeypatch.setattr(credential_mask.shutil, "which", lambda name: f"/usr/bin/{name}")


def private_brains(
    library: BrainLibrary, data_dir: Path, tmp_path: Path
) -> tuple[Path, list[Path], list[Path]]:
    """A project holding a private brain, another beside it, and two brains that stay.

    Returns the project, the private brains and the brains a turn may read: the approved
    Settings > Memory folder and one allowing cloud processing.
    """
    project = tmp_path / "project"
    inside = project / "journal"
    beside = tmp_path / "Notes" / "Private"
    memory = tmp_path / "Memory"
    shared = tmp_path / "Shared"
    for root, cloud in ((inside, False), (beside, False), (memory, False), (shared, True)):
        register(library, root, cloud=cloud)
    store = sqlite3.connect(data_dir / "rem-home.sqlite3")
    store.execute("CREATE TABLE settings(key TEXT PRIMARY KEY, body TEXT NOT NULL)")
    store.execute(
        "INSERT INTO settings VALUES('config', ?)",
        (json.dumps({"brain": {"enabled": True, "root": str(memory)}}),),
    )
    store.commit()
    store.close()
    return project, [inside.resolve(), beside.resolve()], [memory.resolve(), shared.resolve()]


def mask_mounts(command: list[str]) -> list[str]:
    from gofer.core import credential_mask

    assert credential_mask.is_masked(command), command
    return command[: command.index("--")]


def assert_mask_covers(command: list[str], hidden: list[Path], kept: list[Path]) -> None:
    mounts = mask_mounts(command)
    for folder in hidden:
        index = mounts.index(str(folder))
        assert mounts[index - 1] == "--tmpfs" and mounts[index + 1] == "--remount-ro"
    for folder in kept:
        assert str(folder) not in mounts


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform != "linux", reason="Raticode hides brains this way on Linux")
async def test_a_guarded_codex_turn_denies_every_private_brain(
    monkeypatch, masking, library, data_dir, tmp_path
) -> None:
    from tests.unit.test_agent_credentials import codex_access, codex_chat_command, codex_profile

    project, hidden, kept = private_brains(library, data_dir, tmp_path)
    app = tmp_path / "app"
    app.mkdir()
    # Up to dev 2a8ca4de a turn in an unrelated project left a private brain elsewhere,
    # like ~/Notes/Private, readable to its commands, and a turn in a project holding
    # one was refused.
    for work, private in ((app, hidden[1:]), (project, hidden)):
        command = await codex_chat_command(
            monkeypatch,
            tmp_path,
            data_dir,
            permission_mode="workspace-write",
            working_dir=work,
            workflow={"projectRoot": str(work)},
        )
        cwd, rules, _network = codex_profile(command)
        for folder in private:
            assert rules.get(str(folder)) == "deny", rules
            assert codex_access(cwd, rules, folder / "secret.md") == "deny"
        for folder in kept:
            assert str(folder) not in rules
        # Codex's profile hides them itself: no bubblewrap layer around it.
        assert "--tmpfs" not in command


@pytest.mark.skipif(sys.platform != "linux", reason="Raticode hides brains this way on Linux")
def test_a_codex_agent_step_denies_every_private_brain(
    masking, library, data_dir, tmp_path
) -> None:
    from gofer.core.provider_profiles import ResolvedProviderSettings
    from gofer.rattish.agent_sandbox import SandboxError, prepare_step
    from gofer.subscriptions.codex import CodexSubscription
    from tests.unit.test_agent_credentials import codex_access, codex_profile

    # The test's home folder (tests/conftest.py), so this is ~/Notes/Private.
    notes = Path.home() / "Notes"
    beside = notes / "Private"
    register(library, beside, cloud=False)
    shared = tmp_path / "Shared"
    register(library, shared, cloud=True)
    project = tmp_path / "project"
    inside = project / "journal"
    register(library, inside, cloud=False)
    work = tmp_path / "work"
    work.mkdir()
    kwargs: dict[str, Any] = {
        "data_dir": data_dir,
        "run_id": "run-1",
        "triggered": False,
        "platform": "linux",
    }

    def step_command(working_dir: Path, extra_paths: list[Path]) -> list[str]:
        prepared = prepare_step(
            "codex",
            {},
            ResolvedProviderSettings(subscription="codex"),
            working_dir=working_dir,
            extra_paths=extra_paths,
            **kwargs,
        )
        assert prepared.sandboxed
        return CodexSubscription()._build_command("prompt", [], [], extra_paths, prepared.settings)

    # Up to dev ba2f6add a Codex step's commands could read ~/Notes/Private and a
    # private brain inside its own project.
    for working_dir in (work, project):
        cwd, rules, _network = codex_profile(step_command(working_dir, []))
        for folder in (beside, inside):
            assert rules.get(str(folder.resolve())) == "deny", rules
            assert codex_access(cwd, rules, folder.resolve() / "secret.md") == "deny"
        assert str(shared.resolve()) not in rules
    # The prepared step carries the folders it hides, as a Claude Code step's does.
    prepared = prepare_step(
        "codex",
        {},
        ResolvedProviderSettings(subscription="codex"),
        working_dir=work,
        extra_paths=[],
        **kwargs,
    )
    assert set(prepared.hidden) == {inside.resolve(), beside.resolve()}
    # An extra-paths folder holding one stays writable; the brain in it stays denied.
    cwd, rules, _network = codex_profile(step_command(work, [notes]))
    assert codex_access(cwd, rules, notes.resolve() / "todo.md") == "write"
    assert codex_access(cwd, rules, beside.resolve() / "secret.md") == "deny"
    # A step whose working-dir or extra-paths entry is or sits inside one is refused.
    drafts = beside / "drafts"
    drafts.mkdir()
    for working_dir, extra_paths in ((beside, []), (drafts, []), (work, [drafts])):
        with pytest.raises(SandboxError) as refused:
            step_command(working_dir, extra_paths)
        assert refused.value.code == "RATTISH_SANDBOX_PRIVATE_BRAIN"
        assert "Private" in refused.value.message


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["claude_code", "codex", "opencode"])
async def test_masked_turns_cover_every_private_brain(
    monkeypatch, masking, library, data_dir, tmp_path, provider
) -> None:
    """A watched Claude Code turn, Codex with full access and OpenCode start in the mask."""
    from gofer.subscriptions import cli_providers

    project, hidden, kept = private_brains(library, data_dir, tmp_path)
    seen: list[list[str]] = []
    # Claude Code names its session "session_id", OpenCode "sessionID".
    answer = json.dumps(
        {"type": "result", "session_id": "s-1", "sessionID": "s-1", "result": "done"}
    )

    async def fake_stream_subprocess(command: list[str], **_kwargs: Any):
        seen.append(command)
        yield {"type": "chunk", "stream": "stdout", "text": answer + "\n", "returncode": None}
        yield {"type": "exit", "stream": None, "text": "", "returncode": 0}

    async def no_compaction(**options: Any) -> tuple[Any, bool]:
        return options["messages"], False

    monkeypatch.setattr(chat, "_compact_chat_messages_if_needed", no_compaction)
    monkeypatch.setattr(chat, "resolve_provider_executable", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(chat, "stream_subprocess", fake_stream_subprocess)
    monkeypatch.setattr(cli_providers, "stream_subprocess", fake_stream_subprocess)
    permission = {
        "claude_code": "dontAsk",
        "codex": "danger-full-access",
        "opencode": None,
    }[provider]
    events = [
        event
        async for event in stream_workflow_chat(
            provider=provider,
            model="cli-default",
            messages=[{"role": "user", "body": "tidy the notes"}],
            workflow={"projectRoot": str(project), "chatThreadId": f"thread-{next(_threads)}"},
            working_dir=project,
            data_dir=data_dir,
            permission_mode=permission,
        )
    ]
    assert events[-1]["type"] == "final", events[-1]
    assert len(seen) == 1
    assert_mask_covers(seen[0], hidden, kept)


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform != "linux", reason="Raticode hides brains this way on Linux")
async def test_a_codex_agent_step_on_older_sandbox_settings_starts_with_its_brains_covered(
    monkeypatch, masking, library, data_dir, tmp_path
) -> None:
    from gofer.core.provider_profiles import ResolvedProviderSettings
    from gofer.rattish.agent_sandbox import prepare_step
    from gofer.subscriptions import base
    from gofer.subscriptions.codex import CodexSubscription

    beside = Path.home() / "Notes" / "Private"
    register(library, beside, cloud=False)
    # A config that sets sandbox_mode makes Codex ignore Raticode's permission profile.
    config = Path.home() / ".codex" / "config.toml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text('sandbox_mode = "workspace-write"\n', encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    prepared = prepare_step(
        "codex",
        {},
        ResolvedProviderSettings(subscription="codex"),
        working_dir=work,
        extra_paths=[],
        data_dir=data_dir,
        run_id="run-1",
        triggered=False,
        platform="linux",
    )
    seen: list[list[str]] = []

    async def fake_stream_subprocess(command: list[str], **_kwargs: Any):
        seen.append(command)
        yield {"type": "exit", "stream": None, "text": "", "returncode": 0}

    monkeypatch.setattr(base, "stream_subprocess", fake_stream_subprocess)
    await CodexSubscription().execute(
        "prompt", work, [], [], {}, provider_settings=prepared.settings
    )
    assert len(seen) == 1
    assert_mask_covers(seen[0], [beside.resolve()], [])


@pytest.mark.asyncio
async def test_antigravity_and_grok_start_with_private_brains_covered(
    monkeypatch, masking, tmp_path
) -> None:
    from gofer.subscriptions import acp_transport, antigravity

    brain = tmp_path / "Notes" / "Private"
    brain.mkdir(parents=True)
    seen: list[list[str]] = []

    async def fake_stream_subprocess(command: list[str], **_kwargs: Any):
        seen.append(command)
        yield {"type": "exit", "stream": None, "text": "", "returncode": 0}

    monkeypatch.setattr(antigravity, "stream_subprocess", fake_stream_subprocess)
    async for _ in antigravity.stream_antigravity(
        "hi",
        cwd=tmp_path,
        executable="/usr/bin/agy",
        permission_mode="cli-managed",
        hidden=[brain],
    ):
        pass

    async def refuse(*args: str, **_kwargs: Any) -> None:
        seen.append(list(args))
        raise OSError("not started in tests")

    # Grok, Raticode's ACP provider, starts through the ACP transport.
    monkeypatch.setattr(acp_transport.asyncio, "create_subprocess_exec", refuse)
    with pytest.raises(OSError):
        async with acp_transport.open_acp_transport(
            ["/usr/bin/grok", "agent", "stdio"], cwd=tmp_path, hidden=[brain]
        ):
            pass
    assert len(seen) == 2
    for command in seen:
        start = next(i for i, arg in enumerate(command) if arg == "--die-with-parent") - 1
        assert_mask_covers(command[start:], [brain], [])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("unavailable", "reason"),
    [({"which": None}, "bubblewrap"), ({"platform": "darwin"}, "only on Linux")],
    ids=["no-bubblewrap", "macos"],
)
async def test_a_turn_that_cant_be_masked_is_still_refused(
    monkeypatch, masking, library, data_dir, tmp_path, unavailable, reason
) -> None:
    from gofer.core import credential_mask
    from tests.unit.test_agent_credentials import codex_chat_command

    project, _hidden, _kept = private_brains(library, data_dir, tmp_path)
    if "which" in unavailable:
        monkeypatch.setattr(
            credential_mask, "unavailable_reason", lambda: "bubblewrap (bwrap) isn't installed"
        )
    else:
        monkeypatch.setattr(credential_mask.sys, "platform", unavailable["platform"])
    with pytest.raises(ChatProviderError) as refused:
        await codex_chat_command(
            monkeypatch,
            tmp_path,
            data_dir,
            permission_mode="workspace-write",
            working_dir=project,
            workflow={"projectRoot": str(project)},
        )
    message = str(refused.value)
    assert "journal" in message and reason in message
    assert "Allow cloud processing" in message and "localhost" in message
