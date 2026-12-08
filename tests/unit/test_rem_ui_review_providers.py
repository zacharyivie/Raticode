"""Every provider's reviewer can show the screenshot review that it opened a screenshot.

A screenshot counts only when a finished file-reading call in the review's traces names it
(rem_ui_review.opened). Each provider reports that call its own way, so each case below
runs the provider's real parser on the records its CLI writes for a look at an image and
checks the traces Rem keeps from them, the way RemHome._turn normalizes them. A shell
command that prints the same file never counts. Codex's JSON stream has no record for an
image view at all; Raticode reads it from Codex's own session log (codex_rollout).

A look counts in whichever step it happened: a Claude Code Read's update and result
traces, a Read by a subagent the reviewer started, and a look in an earlier turn of the
same review when the provider numbers its calls afresh in each turn.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from gofer.subscriptions import acp_session, antigravity, codex_rollout
from gofer.subscriptions.cli_providers import CliOutput
from gofer.subscriptions.tool_trace import normalize_tool_trace
from gofer.ui import chat
from gofer.ui import rem_ui_review as ui_review
from gofer.ui.scratch_cleanup import evidence_folder
from tests.unit.test_provider_wire_format import (  # noqa: F401
    only_call,
    thread_env,
    thread_turn,
    wire,
)

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


@pytest.fixture
def shot(tmp_path: Path) -> Path:
    """A reviewer's screenshot, in a folder whose name has a space and an accent."""
    folder = tmp_path / "verify scratch é" / "evidence"
    folder.mkdir(parents=True)
    path = folder / "board.png"
    path.write_bytes(PNG)
    return path


def kept(traces: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The traces as RemHome._turn keeps a turn's: normalized, in order."""
    return [normalize_tool_trace(trace) for trace in traces]


def traces_of(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return kept([e["trace"] for e in events if isinstance(e.get("trace"), dict)])


def shell_print(path: Path) -> dict[str, Any]:
    return {
        "kind": "tool",
        "id": "sh-1",
        "title": "Bash",
        "category": "shell",
        "input": json.dumps({"command": f"cat '{path}'"}),
        "status": "completed",
        "phase": "result",
        "exitCode": 0,
    }


def test_claude_code_reads_stream_their_input_in_the_update_trace(shot: Path):
    """Rem's Claude Code turns stream partial messages: the Read's start has empty input,
    the update holds the path and only the result says it succeeded."""
    state = chat._ClaudeTraceState()
    records = [
        {"type": "message_start", "message": {"id": "m-1"}},
        {
            "type": "content_block_start",
            "index": 0,
            "content_block": {"type": "tool_use", "id": "toolu_1", "name": "Read", "input": {}},
        },
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {
                "type": "input_json_delta",
                "partial_json": json.dumps({"file_path": str(shot)}),
            },
        },
        {"type": "content_block_stop", "index": 0},
    ]
    traces: list[dict[str, Any]] = []
    for record in records:
        traces += chat._claude_trace_entries({"type": "stream_event", "event": record}, state)
    traces += chat._claude_trace_entries(
        {
            "type": "user",
            "message": {
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "toolu_1",
                        "content": [{"type": "image", "source": {"type": "base64"}}],
                    }
                ]
            },
        },
        state,
    )
    assert ui_review.opened(str(shot), kept(traces))
    # A Read that failed doesn't count.
    failed = [*traces[:-1], {**traces[-1], "status": "error"}]
    assert not ui_review.opened(str(shot), kept(failed))


def claude_subagent_records(shot: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """A Claude Code reviewer (2.1.319, partial messages on) that starts two subagents and
    has the first one Read ``shot``, as its stream-json output orders them when the
    subagent is quick: the subagent's Read arrives while the main agent is still
    streaming its second Agent call. Claude Code never streams a subagent's messages; each
    comes whole, tagged with the Agent call that runs it. Returns the records and the
    subagent's Read message."""

    def stream(event: dict[str, Any]) -> dict[str, Any]:
        return {"type": "stream_event", "event": event, "parent_tool_use_id": None}

    def agent_call(index: int, call: str) -> list[dict[str, Any]]:
        prompt = {"subagent_type": "general-purpose", "prompt": f"Read {shot} and describe it"}
        return [
            stream(
                {
                    "type": "content_block_start",
                    "index": index,
                    "content_block": {"type": "tool_use", "id": call, "name": "Agent", "input": {}},
                }
            ),
            stream(
                {
                    "type": "content_block_delta",
                    "index": index,
                    "delta": {"type": "input_json_delta", "partial_json": json.dumps(prompt)},
                }
            ),
            stream({"type": "content_block_stop", "index": index}),
        ]

    def whole(call: str, name: str, value: dict[str, Any], parent: str | None) -> dict[str, Any]:
        block = {"type": "tool_use", "id": call, "name": name, "input": value}
        return {
            "type": "assistant",
            "message": {"id": "m", "content": [block]},
            "parent_tool_use_id": parent,
        }

    def result(call: str, parent: str | None, content: Any) -> dict[str, Any]:
        block = {"type": "tool_result", "tool_use_id": call, "content": content}
        return {"type": "user", "message": {"content": [block]}, "parent_tool_use_id": parent}

    read = whole("toolu_read", "Read", {"file_path": str(shot)}, "toolu_agent_1")
    image = [{"type": "image", "source": {"type": "base64", "data": "iVBORw0KGgo="}}]
    records = [
        stream({"type": "message_start", "message": {"id": "m-main"}}),
        *agent_call(0, "toolu_agent_1"),
        whole("toolu_agent_1", "Agent", {"prompt": f"Read {shot}"}, None),
        stream(
            {
                "type": "content_block_start",
                "index": 1,
                "content_block": {
                    "type": "tool_use",
                    "id": "toolu_agent_2",
                    "name": "Agent",
                    "input": {},
                },
            }
        ),
        # The first subagent is already reading while the main agent streams this call.
        read,
        result("toolu_read", "toolu_agent_1", image),
        stream({"type": "content_block_stop", "index": 1}),
        whole("toolu_agent_2", "Agent", {"prompt": "Check the board too"}, None),
        result("toolu_agent_1", None, [{"type": "text", "text": "A red board."}]),
        result("toolu_agent_2", None, [{"type": "text", "text": "Looks fine."}]),
    ]
    return records, read


def claude_traces(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    state = chat._ClaudeTraceState()
    traces: list[dict[str, Any]] = []
    for record in records:
        traces += chat._claude_trace_entries(record, state)
    return kept(traces)


def test_a_claude_code_subagents_read_counts_and_asking_a_subagent_to_look_doesnt(shot: Path):
    """A Read in a subagent is a step of the review too. It used to be dropped as a copy of
    the main agent's streamed message when it arrived mid-stream, and the Agent call whose
    prompt named the file counted in its place."""
    records, read = claude_subagent_records(shot)
    traces = claude_traces(records)
    reads = [t for t in traces if t.get("title") == "Read"]
    assert [t["detail"] for t in reads] == [str(shot)]
    assert ui_review.opened(str(shot), traces)
    # Without the subagent's Read, the Agent calls naming the file are no look at it.
    assert not ui_review.opened(str(shot), claude_traces([r for r in records if r is not read]))


def test_a_look_counts_in_any_turn_of_the_review_even_when_ids_restart(tmp_path: Path, shot: Path):
    """Antigravity numbers its calls by step, afresh in each turn. A review's traces can
    hold two turns (a restated verdict adds its own), so step 1 of the restate turn is
    another call than step 1 of the review."""
    view = {"kind": "tool", "id": "1", "title": "view file", "phase": "result"}
    review_turn = kept([{**view, "status": "completed", "input": json.dumps({"p": str(shot)})}])
    other = tmp_path / "other.png"
    restate_turn = kept(
        [{**view, "status": "failed", "error": "gone", "input": json.dumps({"p": str(other)})}]
    )
    assert ui_review.opened(str(shot), review_turn + restate_turn)
    # A failed look stays failed whatever a later turn's call with the same ID did.
    failed = kept([{**review_turn[0], "status": "failed", "error": "too large"}])
    later = kept([{**view, "status": "completed", "input": json.dumps({"p": str(other)})}])
    assert not ui_review.opened(str(shot), failed + later)


def test_a_look_names_the_screenshot_as_a_whole_path(tmp_path: Path, shot: Path):
    def read(value: str) -> list[dict[str, Any]]:
        return kept(
            [
                {
                    "kind": "tool",
                    "id": "r1",
                    "title": "Read",
                    "status": "completed",
                    "phase": "result",
                    "input": json.dumps({"file_path": value}),
                }
            ]
        )

    # Another file whose path only starts or ends with the screenshot's isn't it.
    assert not ui_review.opened(str(shot), read(f"{shot}.bak"))
    assert not ui_review.opened(str(shot), read(f"/copy{shot}"))
    # The same file by a link to its folder, or as a file URL, is.
    linked = tmp_path / "linked"
    linked.symlink_to(shot.parent)
    assert ui_review.opened(str(linked / shot.name), read(str(shot)))
    assert ui_review.opened(str(shot), read(shot.as_uri()))


def write_session_log(home: Path, thread: str, views: list[tuple[str, Path]]) -> Path:
    """A Codex session log as codex-cli 0.156 writes it: each turn starts with
    task_started, and each image view is an item_completed ImageView with a file URL."""
    folder = home / "sessions" / "2026" / "12" / "06"
    folder.mkdir(parents=True, exist_ok=True)
    log = folder / f"rollout-2026-12-06T22-32-28-{thread}.jsonl"
    records: list[dict[str, Any]] = [{"type": "session_meta", "payload": {"id": thread}}]
    turns: list[str] = []
    for turn, path in views:
        if turn not in turns:
            turns.append(turn)
            records.append(
                {"type": "event_msg", "payload": {"type": "task_started", "turn_id": turn}}
            )
        records.append(
            {
                "type": "event_msg",
                "payload": {
                    "type": "item_completed",
                    "thread_id": thread,
                    "turn_id": turn,
                    "item": {
                        "type": "ImageView",
                        "id": f"exec-{turn}-{path.name}",
                        "path": path.as_uri(),
                    },
                },
            }
        )
    log.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    return log


def test_codex_image_views_come_from_its_session_log_for_the_latest_turn_only(
    tmp_path: Path, shot: Path
):
    home = tmp_path / "codex-home"
    earlier = shot.with_name("earlier.png")
    earlier.write_bytes(PNG)
    write_session_log(home, "01a24e8f-5fca", [("turn-1", earlier), ("turn-2", shot)])
    traces = kept(codex_rollout.image_views(home, "01a24e8f-5fca"))
    assert [t["title"] for t in traces] == ["View image"]
    assert ui_review.opened(str(shot), traces)
    # A view in an earlier turn of the same thread isn't this review's look.
    assert not ui_review.opened(str(earlier), traces)
    # No log, or a thread ID that could widen the search, gives nothing.
    assert codex_rollout.image_views(home, "other-thread") == []
    assert codex_rollout.image_views(home, "*") == []


def test_codex_app_server_image_views_are_traces_too(shot: Path):
    traces = chat._codex_trace_entries(
        {
            "type": "item.completed",
            "item": {"type": "image_view", "id": "iv-1", "path": shot.as_uri()},
        }
    )
    assert ui_review.opened(str(shot), kept(traces))


@pytest.mark.asyncio
async def test_a_codex_reviewer_turn_reports_the_images_it_viewed(
    wire: Path,  # noqa: F811
    thread_env: Path,  # noqa: F811
    tmp_path: Path,
    shot: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """End to end through stream_workflow_chat with the fake Codex CLI, whose JSON stream,
    like the real one, says nothing about the view: the trace comes from the session log in
    the turn's CODEX_HOME."""
    home = tmp_path / "codex-home"
    monkeypatch.setenv("CODEX_HOME", str(home))
    write_session_log(home, "t-1", [("turn-1", shot)])
    events = await thread_turn(
        "codex",
        thread_env,
        tmp_path / "data",
        "Review: WIRE-MARKER",
        permission_mode="read-only",
        trusted_scratch_dir=tmp_path / "scratch",
    )
    assert events[-1]["type"] == "final", events[-1]
    assert ui_review.opened(str(shot), traces_of(events))


def cli_events(provider: str, records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    output = CliOutput(provider, json_output=True)
    output.feed("".join(json.dumps(record) + "\n" for record in records))
    return output.events


def test_cursor_reads_count(shot: Path):
    call = {"readToolCall": {"args": {"path": str(shot)}}}
    done = {"readToolCall": {"args": {"path": str(shot)}, "result": {"success": {}}}}
    events = cli_events(
        "cursor",
        [
            {"type": "tool_call", "subtype": "started", "call_id": "c1", "tool_call": call},
            {"type": "tool_call", "subtype": "completed", "call_id": "c1", "tool_call": done},
        ],
    )
    assert ui_review.opened(str(shot), traces_of(events))


def test_copilot_views_count(shot: Path):
    events = cli_events(
        "copilot",
        [
            {
                "type": "tool.execution_start",
                "data": {"toolCallId": "v1", "toolName": "view", "arguments": {"path": str(shot)}},
            },
            {
                "type": "tool.execution_complete",
                "data": {"toolCallId": "v1", "success": True, "result": {"content": "Viewed"}},
            },
        ],
    )
    assert ui_review.opened(str(shot), traces_of(events))


def test_opencode_reads_count(shot: Path):
    events = cli_events(
        "opencode",
        [
            {
                "type": "tool_use",
                "part": {
                    "callID": "o1",
                    "tool": "read",
                    "state": {
                        "status": "completed",
                        "input": {"filePath": str(shot)},
                        "output": "Image read successfully",
                    },
                },
            }
        ],
    )
    assert ui_review.opened(str(shot), traces_of(events))


def test_grok_acp_reads_count_by_their_title_or_input(shot: Path):
    def update(**fields: Any) -> dict[str, Any]:
        return {
            "method": "session/update",
            "params": {"sessionId": "s", "update": {"toolCallId": "g1", **fields}},
        }

    for start in (
        # Grok names the file in the title and the locations, not always in rawInput.
        {"title": f"Read {shot}", "kind": "read", "locations": [{"path": str(shot)}]},
        {"title": "read_file", "kind": "read", "rawInput": {"path": str(shot)}},
    ):
        tools: dict[str, dict[str, Any]] = {}
        events = [
            acp_session._session_trace(
                update(sessionUpdate="tool_call", status="pending", **start), tools, "s"
            ),
            acp_session._session_trace(
                update(sessionUpdate="tool_call_update", status="completed"), tools, "s"
            ),
        ]
        assert ui_review.opened(str(shot), traces_of([e for e in events if e])), start


@pytest.mark.asyncio
async def test_antigravity_view_files_count(
    shot: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    script = tmp_path / "fake_agy.py"
    records = [
        {"event": "init", "conversation_id": "one"},
        {
            "event": "step_update",
            "step_update": {
                "step_type": "tool",
                "step_index": 1,
                "state": "DONE",
                "tool_name": "view_file",
                "tool_info": {"parameters": {"AbsolutePath": str(shot)}, "output": "image"},
            },
        },
        {
            "event": "result",
            "result": {"status": "SUCCESS", "response": "Looked.", "conversation_id": "one"},
        },
    ]
    script.write_text(
        "import sys\n"
        "sys.stdin.readline()\n"
        f"sys.stdout.write({''.join(json.dumps(r) + chr(10) for r in records)!r})\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        antigravity, "antigravity_command", lambda *a, **k: [sys.executable, str(script)]
    )
    monkeypatch.setattr(antigravity, "resolve_provider_executable", lambda p: sys.executable)
    events = [
        e
        async for e in antigravity.stream_antigravity(
            "Look", cwd=tmp_path, permission_mode="cli-managed"
        )
    ]
    assert ui_review.opened(str(shot), traces_of(events))


# Records the real CLIs wrote on 2026-12-07 for a reviewer turn run through
# chat.stream_workflow_chat with a review's limits: it copied red-board.png to
# taken-board.png with its shell (standing in for taking a screenshot), opened
# taken-board.png with its file tool and tried missing-board.png, which isn't there. The
# turn's screenshot folder is {FOLDER}. Cursor's are the traces Raticode's parser made.
LIVE = Path(__file__).parents[1] / "fixtures" / "ui_review_live"


@pytest.fixture
def live_folder(tmp_path: Path) -> Path:
    folder = tmp_path / "review scratch é" / "evidence"
    folder.mkdir(parents=True)
    for name in ("red-board.png", "taken-board.png"):
        (folder / name).write_bytes(PNG)
    return folder


def live_records(name: str, folder: Path) -> list[dict[str, Any]]:
    escaped = json.dumps(str(folder))[1:-1]
    text = (
        (LIVE / name)
        .read_text(encoding="utf-8")
        .replace("{FOLDER_RELATIVE}", escaped.lstrip("/"))
        .replace("{FOLDER}", escaped)
        .replace("{PROJECT}", json.dumps(str(folder.parent))[1:-1])
    )
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def looked(folder: Path, traces: list[dict[str, Any]]) -> dict[str, bool]:
    return {
        name: ui_review.opened(str(folder / name), traces)
        for name in ("red-board.png", "taken-board.png", "missing-board.png")
    }


# The file the reviewer opened counts; the one its shell copied doesn't, nor a failed read.
OPENED_TAKEN = {"red-board.png": False, "taken-board.png": True, "missing-board.png": False}


def test_copilots_live_review_turn_ends_and_counts_its_view(live_folder: Path):
    """Copilot 1.0.122 (gpt-6-luna): bash, then view of each file; its JSON output ends
    with assistant.idle and a result record."""
    output = CliOutput("copilot", json_output=True)
    records = live_records("copilot-1.0.122.jsonl", live_folder)
    output.feed("".join(json.dumps(record) + "\n" for record in records))
    output.finish(0, "")
    assert output.error is None and output.completed
    assert looked(live_folder, traces_of(output.events)) == OPENED_TAKEN


def test_opencodes_live_review_turn_counts_its_read(live_folder: Path):
    events = cli_events("opencode", live_records("opencode.jsonl", live_folder))
    assert looked(live_folder, traces_of(events)) == OPENED_TAKEN


def test_groks_live_review_turn_counts_its_read(live_folder: Path):
    """Grok Build 4.7 over ACP: read_file of red-board.png, then a failed one of
    missing-board.png. Its start names the file in rawInput, its update in the title."""
    tools: dict[str, dict[str, Any]] = {}
    events = [
        acp_session._session_trace(record, tools, "s")
        for record in live_records("grok-acp.jsonl", live_folder)
    ]
    traces = traces_of([e for e in events if e])
    assert looked(live_folder, traces) == {
        "red-board.png": True,
        "taken-board.png": False,
        "missing-board.png": False,
    }


@pytest.mark.asyncio
async def test_antigravitys_live_review_turn_counts_its_read_file(
    live_folder: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """agy 1.5.25 (Gemini 4 Hydrogen): run_command, then read_file, which agy before
    1.5.25 called view_file. The steps are numbered from 1 in each turn."""
    records = live_records("antigravity-1.5.25.jsonl", live_folder)
    script = tmp_path / "fake_agy.py"
    script.write_text(
        "import sys\n"
        "sys.stdin.readline()\n"
        f"sys.stdout.write({''.join(json.dumps(r) + chr(10) for r in records)!r})\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        antigravity, "antigravity_command", lambda *a, **k: [sys.executable, str(script)]
    )
    monkeypatch.setattr(antigravity, "resolve_provider_executable", lambda p: sys.executable)
    events = [
        e
        async for e in antigravity.stream_antigravity(
            "Look", cwd=tmp_path, permission_mode="cli-managed"
        )
    ]
    assert looked(live_folder, traces_of(events)) == OPENED_TAKEN


def test_cursors_live_review_turn_counts_its_read(live_folder: Path):
    """cursor-agent 2026.11.05: readToolCall of red-board.png and a failed one of
    missing-board.png, as the traces Raticode's parser made from them."""
    traces = kept(live_records("cursor-2026.11.05-traces.jsonl", live_folder))
    assert looked(live_folder, traces) == {
        "red-board.png": True,
        "taken-board.png": False,
        "missing-board.png": False,
    }


@pytest.mark.asyncio
async def test_a_copilot_reviewer_may_open_its_screenshots_and_the_workers(
    wire: Path,  # noqa: F811
    thread_env: Path,  # noqa: F811
    tmp_path: Path,
) -> None:
    """Copilot's file tools refuse a folder outside the project that --add-dir doesn't
    name: a live reviewer's view of its own screenshot was "Permission denied because no
    interactive user response was available". Its scratch folder, where it saves them, and
    the worker's evidence folder are named."""
    data = tmp_path / "data"
    scratch = data / "rem-work" / "turn-scratch" / "run-1-verify"
    (scratch / "evidence").mkdir(parents=True)
    worker = evidence_folder(data, "run-1")
    worker.mkdir(parents=True)
    events = [
        event
        async for event in chat.stream_workflow_chat(
            "copilot",
            "cli-default",
            [{"role": "user", "body": "Review: WIRE-MARKER"}],
            {
                "projectRoot": str(thread_env),
                "remResources": {"shell": True},
                "remManagedTask": {
                    "readOnly": True,
                    "runId": "run-1",
                    "reviewsRunEvidence": True,
                },
            },
            working_dir=thread_env,
            data_dir=data,
            agent_instructions="WIRE-RULES",
            trusted_scratch_dir=scratch,
        )
    ]
    assert events[-1]["type"] == "final", events[-1]
    args = only_call(wire)["args"]
    added = [Path(args[i + 1]).resolve() for i, arg in enumerate(args[:-1]) if arg == "--add-dir"]
    assert scratch.resolve() in added and worker.resolve() in added


def test_a_shell_command_or_a_write_that_names_the_screenshot_never_counts(shot: Path):
    assert not ui_review.opened(str(shot), kept([shell_print(shot)]))
    write = {
        "kind": "tool",
        "id": "w1",
        "title": "Write",
        "input": json.dumps({"file_path": str(shot)}),
        "status": "completed",
        "phase": "result",
    }
    assert not ui_review.opened(str(shot), kept([write]))
    # Nor does searching for it, listing it or asking a subagent to look at it.
    for title, category in (
        ("Grep", None),
        ("Glob", None),
        ("Agent", None),
        ("Task", None),
        ("list dir", None),
        ("find_files", "search"),
    ):
        call = {**write, "title": title, **({"category": category} if category else {})}
        assert not ui_review.opened(str(shot), kept([call])), title
    # The worker's or reviewer's own words naming it aren't a look either.
    said = {"kind": "summary", "title": "Summary", "body": f"I opened {shot}"}
    assert not ui_review.opened(str(shot), kept([said]))
