"""The screenshot review of develop and maintain work that changes what a user sees.

It is off by default; with it off, nothing here reaches a worker or a reviewer. With it on,
Raticode finds the changed UI files, the reviewer takes and opens screenshots of them,
problems it sees send the work back with each one listed, and only an accepted pass keeps
a final screenshot as evidence: in the run's evidence folder, the work thread, the
ticket's Evidence and Rem's update in chat. Every provider's reviewer can show that it
opened a screenshot (tests/unit/test_rem_ui_review_providers.py).
"""

from __future__ import annotations

import json
import os
import re
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from gofer.subscriptions.tool_trace import normalize_tool_trace
from gofer.ui import chat
from gofer.ui import rem_ticket_evidence as ticket_evidence
from gofer.ui import rem_ui_review as ui_review
from gofer.ui.rem_home import RemHome
from gofer.ui.rem_run_prompts import review_prompt, worker_instructions
from gofer.ui.scratch_cleanup import evidence_folder
from tests.helpers.git import git
from tests.unit.test_rem_home import home, recipe, wait_run  # noqa: F401
from tests.unit.test_rem_home_landing import shell

RESOURCES = {"shell": True, "web": False, "agents": False, "browser": False, "skills": []}
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
FOLDER_RULE = re.compile(r"Save the screenshots you take in (.+?)\. Raticode keeps")


def opened(path: Path | str) -> dict[str, Any]:
    """A reviewer's finished file-reading call on ``path``, as Claude Code's Read reports it."""
    return {
        "kind": "tool",
        "category": "read",
        "title": "Read",
        "phase": "result",
        "status": "completed",
        "input": json.dumps({"file_path": str(path)}),
        "output": "[image]",
    }


# Which changed files count as UI ----------------------------------------------------------


def test_style_markup_components_and_android_resources_count_by_their_path(tmp_path: Path):
    paths = [
        "frontend/src/styles/board.css",
        "frontend/src/components/TaskSheet.tsx",
        "website/.vitepress/theme/components/AppScreenshot.vue",
        "mobile/android/app/src/main/res/layout/ticket.xml",
        "mobile/android/app/src/main/res/values/colors.xml",
        "web/templates/index.html",
        "frontend/public/icons/rem.svg",
    ]
    assert ui_review.ui_files(paths, tmp_path) == paths


def test_code_files_count_only_when_their_text_draws_a_screen(tmp_path: Path):
    files = {
        "mobile/android/app/src/main/java/dev/app/ui/Board.kt": (
            '@Composable\nfun Board() { Text("hi") }\n'
        ),
        "mobile/android/app/src/main/java/dev/app/sync/Client.kt": "class Client { fun go() {} }\n",
        "frontend/src/lib/render.mjs": "document.querySelector('#app').append(row)\n",
        "frontend/src/lib/totals.mjs": "export const total = (a, b) => a + b\n",
        "dashboard/app.py": "import streamlit as st\nst.title('Trades')\n",
        "src/gofer/ui/rem_home.py": "import json\n\ndef run():\n    return json.dumps({})\n",
        # Each language is read for its own marks: a page's HTML and script held in a
        # Python string, as a device fixture serves it, isn't Python screen code.
        "mobile/android/scripts/live-device-fixture.py": (
            "PAGE = \"<script>document.body.innerHTML='hi'</script>\"\n"
        ),
        "mobile/android/app/src/main/java/dev/app/Web.kt": (
            "val page = \"<script>document.querySelector('#a')</script>\"\n"
        ),
    }
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    assert ui_review.ui_files([*files, "frontend/src/gone.tsx.mjs"], tmp_path) == [
        "mobile/android/app/src/main/java/dev/app/ui/Board.kt",
        "frontend/src/lib/render.mjs",
        "dashboard/app.py",
    ]


def test_tests_fixtures_build_output_and_docs_text_never_count(tmp_path: Path):
    paths = [
        "frontend/src/board.test.mjs",
        "frontend/electron/tests/fixtures/page.html",
        "frontend/browser-tests/board.browser.cjs",
        "website/dist/index.html",
        "mobile/android/app/src/androidTest/res/layout/probe.xml",
        "website/docs/rem/home.md",
        "tests/unit/test_rem_ui_review.py",
        "frontend/src/Board.stories.tsx",
    ]
    assert ui_review.ui_files(paths, tmp_path) == []


def _finishes(work: Callable[[], Any], fifos: list[Path]) -> tuple[bool, Any]:
    """Run ``work`` in a thread for at most 5 seconds; whether it finished, and its value.

    A read stuck on one of ``fifos`` is let go afterwards by opening its writing end.
    """
    result: list[Any] = []
    thread = threading.Thread(target=lambda: result.append(work()), daemon=True)
    thread.start()
    thread.join(5)
    finished = not thread.is_alive()
    for fifo in fifos:
        try:
            os.close(os.open(fifo, os.O_WRONLY | os.O_NONBLOCK))
        except OSError:
            pass
    thread.join(5)
    return finished, result[0] if result else None


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs FIFOs")
def test_a_changed_file_the_worker_made_a_fifo_or_link_never_stalls_or_leads_the_check_out(
    tmp_path: Path,
):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "board.mjs").write_text("document.querySelector('#app')\n")
    os.mkfifo(outside / "waiting")
    top = tmp_path / "work"
    top.mkdir()
    os.mkfifo(top / "app.mjs")
    (top / "link.mjs").symlink_to(outside / "waiting")
    (top / "other.mjs").symlink_to(outside / "board.mjs")
    (top / "real.mjs").write_text("document.querySelector('#app')\n")
    finished, found = _finishes(
        lambda: ui_review.ui_files(["app.mjs", "link.mjs", "other.mjs", "real.mjs"], top),
        [top / "app.mjs", outside / "waiting"],
    )
    assert finished, "reading a FIFO the worker planted stalled the screenshot check"
    assert found == ["real.mjs"]


def test_a_python_file_of_blank_lines_is_read_at_once_and_indented_imports_still_count(
    tmp_path: Path,
):
    # A worker controls every changed file's text. Before, `^\s*` ran the line anchor
    # across all the blank lines after it: 40,000 newlines took about 7 seconds with the
    # GIL held, and a 200 KB file about 3 minutes, stalling the whole backend.
    (tmp_path / "blank.py").write_text("\n" * 60_000 + "x = 1\n")
    (tmp_path / "app.py").write_text("def main():\n\timport tkinter\n")
    finished, found = _finishes(lambda: ui_review.ui_files(["blank.py", "app.py"], tmp_path), [])
    assert finished, "a file of blank lines stalled the screenshot check"
    assert found == ["app.py"]


def test_this_modules_own_text_doesnt_count_as_screen_code():
    top = Path(__file__).resolve().parents[2]
    assert ui_review.ui_files(["src/gofer/ui/rem_ui_review.py"], top) == []


# What the review's answer means -----------------------------------------------------------


def test_screenshots_that_show_problems_send_the_work_back_with_each_problem_listed():
    judged = ui_review.judge(
        {
            "result": "fail",
            "screenshots": ["/x/board.png"],
            "problems": [
                "Board: the New ticket button overlaps the column header.",
                "Task sheet: the  checks list  is cut off at 1280 wide.",
            ],
        },
        changed=["frontend/src/Board.tsx"],
        folders=[],
        traces=[],
        rechecked=False,
    )
    assert judged.action == "repair"
    assert "- Board: the New ticket button overlaps the column header." in judged.feedback
    assert "- Task sheet: the checks list is cut off at 1280 wide." in judged.feedback
    assert "take new headless screenshots" in judged.feedback


def test_a_ui_change_the_review_skipped_is_rechecked_once_then_sent_back():
    for skipped in (None, {"result": "not_ui"}, {"result": "maybe"}):
        first = ui_review.judge(
            skipped, changed=["web/app.css"], folders=[], traces=[], rechecked=False
        )
        assert first.action == "recheck"
        again = ui_review.judge(
            skipped, changed=["web/app.css"], folders=[], traces=[], rechecked=True
        )
        assert again.action == "repair"
        assert "web/app.css" in again.feedback


def test_work_without_ui_is_left_alone_unless_the_reviewer_saw_a_ui_change():
    assert ui_review.judge(None, changed=[], folders=[], traces=[], rechecked=False).action == (
        "skip"
    )
    saw = ui_review.judge(
        {"result": "unknown", "problems": ["The sandbox can't start Chromium."]},
        changed=[],
        folders=[],
        traces=[],
        rechecked=False,
    )
    assert saw.action == "repair"
    assert "The sandbox can't start Chromium." in saw.feedback


def test_a_pass_counts_only_for_an_image_in_the_runs_folders_that_the_reviewer_opened(
    tmp_path: Path,
):
    shots = tmp_path / "verify" / "evidence"
    shots.mkdir(parents=True)
    good = shots / "board after.png"
    good.write_bytes(PNG)
    unopened = shots / "other.png"
    unopened.write_bytes(PNG)
    text = shots / "notes.png"
    text.write_text("not an image")
    outside = tmp_path / "elsewhere.png"
    outside.write_bytes(PNG)
    link = shots / "link.png"
    link.symlink_to(outside)
    traces = [opened(p) for p in (good, text, outside, link)]

    def verdict(final: Path, *shots_named: Path) -> ui_review.Judgment:
        return ui_review.judge(
            {
                "result": "pass",
                "screenshots": [str(p) for p in shots_named],
                "final_screenshot": str(final),
            },
            changed=["web/app.css"],
            folders=[shots],
            traces=traces,
            rechecked=False,
        )

    accepted = verdict(good, good)
    assert accepted.action == "accept" and accepted.final == str(good)
    # Named but never opened, not an image, outside the folders, or a link leading out.
    for bad in (unopened, text, outside, link):
        assert verdict(bad, bad).action == "recheck", bad
    # A bad final falls back to the last good screenshot it opened.
    assert verdict(outside, good, outside).final == str(good)
    # A shell command that prints the file doesn't show the image to the model.
    shell_only = {**opened(good), "category": "shell"}
    assert (
        ui_review.judge(
            {"result": "pass", "screenshots": [str(good)]},
            changed=["web/app.css"],
            folders=[shots],
            traces=[shell_only],
            rechecked=True,
        ).action
        == "repair"
    )


def test_only_a_tool_that_shows_an_image_counts_as_a_look(tmp_path: Path):
    """The gate counts only the image-showing calls each provider has (opened). A tool
    search, a skill, an MCP search or any Codex MCP call that succeeds and names the
    screenshot used to count, as nothing on the old list of non-looking tools named it."""
    shot = tmp_path / "evidence" / "board.png"
    shot.parent.mkdir()
    shot.write_bytes(PNG)

    def claude_call(name: str, value: dict[str, Any]) -> list[dict[str, Any]]:
        state = chat._ClaudeTraceState()
        block = {"type": "tool_use", "id": f"toolu_{name}", "name": name, "input": value}
        result = {"type": "tool_result", "tool_use_id": block["id"], "content": str(shot)}
        traces: list[dict[str, Any]] = []
        for record in (
            {"type": "assistant", "message": {"id": "m", "content": [block]}},
            {"type": "user", "message": {"content": [result]}},
        ):
            traces += chat._claude_trace_entries(record, state)
        return [normalize_tool_trace(t) for t in traces]

    def codex_mcp(tool: str) -> list[dict[str, Any]]:
        item = {
            "type": "mcp_tool_call",
            "id": f"mcp-{tool}",
            "server": "files",
            "tool": tool,
            "arguments": {"path": str(shot)},
            "result": {"content": [{"type": "text", "text": "ok"}]},
            "status": "completed",
        }
        traces = chat._codex_trace_entries({"type": "item.completed", "item": item})
        return [normalize_tool_trace(t) for t in traces]

    calls = {
        "ToolSearch": claude_call("ToolSearch", {"query": str(shot)}),
        "Skill": claude_call("Skill", {"skill": "frontend-design", "args": str(shot)}),
        "MCP search": claude_call("mcp__second_brain__search", {"query": str(shot)}),
        "Codex MCP read_file": codex_mcp("read_file"),
        "Codex MCP search": codex_mcp("search"),
    }
    for name, traces in calls.items():
        # Each call finished and succeeded, so only what the tool is decides.
        assert traces[-1]["status"] in {"completed", "complete"}, name
        assert ui_review.opened(str(shot), traces) is False, name
    # The same file shown by Claude Code's Read still counts.
    assert ui_review.opened(str(shot), claude_call("Read", {"file_path": str(shot)}))


def claude_read(call: str, path: Path | str) -> list[dict[str, Any]]:
    """A Claude Code Read of ``path`` as Rem records it with partial messages: the start
    and result carry no input, the update names the file (the 12-07 phone run's shape)."""
    base = {"kind": "tool", "id": call, "title": "Read", "status": "running"}
    return [
        {**base, "phase": "start", "input": "{}"},
        {
            **base,
            "phase": "update",
            "input": json.dumps({"file_path": str(path)}, indent=2),
            "detail": str(path),
        },
        {**base, "phase": "result", "status": "complete", "title": "Tool result",
         "input": "{}", "output": '[{"type": "image"}]'},
    ]  # fmt: skip


def rapid_fire(tmp_path: Path) -> tuple[Path, list[Path], str]:
    """The 12-07 phone run's worker: its emulator test saved four screenshots outside any
    evidence folder (it had none) and its result linked each one."""
    after = tmp_path / "var-tmp" / "rapidfire-run-after"
    after.mkdir(parents=True)
    shots = []
    for name in ("replying", "typing", "waiting", "answered"):
        shot = after / f"raticode-rapid-fire-{name}.png"
        shot.write_bytes(PNG + name.encode())
        shots.append(shot)
    (after / "instrument.log").write_text("OK (1 test)\n")
    result = (
        "Rem's chat on the phone now lets you keep typing.\n"
        f"- **After:** `OK (1 test)`. [after log](<{after / 'instrument.log'}>)\n"
        + "".join(f"- [{s.stem}](<{s}>): shown.\n" for s in shots)
    )
    return after, shots, result


def test_a_worker_linked_screenshot_the_reviewer_opened_counts_wherever_it_was_saved(
    tmp_path: Path,
):
    """The 12-07 phone Rem chat run, blocked although every review passed the UI: the
    reviewer read the worker's four linked screenshots in /var/tmp, then copied two into
    its own folder with cp and named that copy as the final screenshot. Neither path was
    both in a screenshot folder and opened, so every review was rechecked and sent back."""
    _, shots, result = rapid_fire(tmp_path)
    folder = tmp_path / "run-verify" / "evidence"
    folder.mkdir(parents=True)
    copy = folder / shots[1].name
    copy.write_bytes(shots[1].read_bytes())
    traces = [t for i, s in enumerate(shots) for t in claude_read(f"toolu_{i}", s)]
    traces += shell(f"cp {shots[1]} {folder}/")["trace"], {**shell("ls")["trace"], "id": "x"}
    value = {
        "result": "pass",
        "screenshots": [str(s) for s in shots],
        "final_screenshot": str(copy),
        "problems": [],
    }
    linked = ui_review.worker_screenshots(result)
    assert linked == [str(s) for s in shots]
    for rechecked in (False, True):
        judged = ui_review.judge(
            value,
            changed=["mobile/RemChat.kt"],
            folders=[folder],
            traces=traces,
            rechecked=rechecked,
            linked=linked,
        )
        assert judged.action == "accept", judged
        # The copy is kept: it has the bytes of the screenshot the reviewer read.
        assert judged.final == str(copy)
    # Naming the worker's own file as the final works the same way.
    own = {**value, "final_screenshot": str(shots[0])}
    assert ui_review.judge(
        own,
        changed=["mobile/RemChat.kt"],
        folders=[folder],
        traces=traces,
        rechecked=True,
        linked=linked,
    ).final == str(shots[0])


def test_a_real_missing_screenshot_still_sends_the_work_back(tmp_path: Path):
    """Valid evidence is screenshots that belong to the work and that the reviewer opened.
    Without both, a pass is rechecked once and then sent back, saying which part missed."""
    _, shots, result = rapid_fire(tmp_path)
    linked = ui_review.worker_screenshots(result)
    folder = tmp_path / "run-verify" / "evidence"
    folder.mkdir(parents=True)
    value = {"result": "pass", "screenshots": [str(s) for s in shots]}

    def judge(traces: list[dict[str, Any]], links: list[str], rechecked: bool):
        return ui_review.judge(
            value,
            changed=["mobile/RemChat.kt"],
            folders=[folder],
            traces=traces,
            rechecked=rechecked,
            linked=links,
        )

    looked = [t for i, s in enumerate(shots) for t in claude_read(f"toolu_{i}", s)]
    # The reviewer never opened anything, and the worker linked nothing: a real miss.
    assert judge([], [], False).action == "recheck"
    missing = judge([], [], True)
    assert missing.action == "repair"
    assert "without a screenshot it could show" in missing.feedback
    # A shell command naming the files shows the model nothing.
    assert judge([shell(f"file {shots[0]}")["trace"]], [], True).action == "repair"
    # The worker linked its screenshots but the reviewer never opened them: the review's
    # miss, never sent back to the worker.
    assert judge([], linked, False).action == "recheck"
    unopened = judge([], linked, True)
    assert unopened.action == "block"
    assert shots[0].name in unopened.feedback
    assert "without a screenshot it could show" not in unopened.feedback
    # The reviewer opened images nothing ties to this work: the worker never linked them.
    elsewhere = judge(looked, [], True)
    assert elsewhere.action == "repair"
    assert "doesn't link them" in elsewhere.feedback and f"- {shots[2]}" in elsewhere.feedback
    # A link to a file that isn't an image, or no longer exists, is no screenshot.
    (tmp_path / "notes.png").write_text("not an image")
    gone = tmp_path / "gone.png"
    text = f"[notes](<{tmp_path / 'notes.png'}>) [gone](<{gone}>) [log](<{tmp_path}>)"
    assert ui_review.worker_screenshots(text) == []
    # A copy in the reviewer's folder counts only for bytes it actually read.
    stray = folder / "stray.png"
    stray.write_bytes(PNG + b"never opened")
    named = {"result": "pass", "screenshots": [str(shots[0])], "final_screenshot": str(stray)}
    judged = ui_review.judge(
        named, changed=["a.kt"], folders=[folder], traces=looked, rechecked=True, linked=linked
    )
    assert judged.action == "accept" and judged.final == str(shots[0])


NO_KVM = {
    "result": "unknown",
    "problems": [
        "I couldn't take my own headless screenshots. The review sandbox has no /dev/kvm, "
        "so the emulator can't boot.",
        "I opened only the worker's screenshots, listed above. They look correct.",
    ],
}


def test_a_reviewer_that_cant_take_its_own_screenshots_passes_on_the_workers_it_opened(
    tmp_path: Path,
):
    """The 12-07 phone Rem chat run (182ea424), blocked after two repairs: its reviewer
    had no /dev/kvm to boot an emulator, opened all of the worker's linked screenshots,
    found them correct and answered unknown, which sent the work back each time. The
    worker can't fix the review's sandbox, so its real screenshots of this run, opened,
    are what the gate needs. UI work with no screenshots still goes back."""
    _, shots, result = rapid_fire(tmp_path)
    linked = ui_review.worker_screenshots(result)
    looked = [t for i, s in enumerate(shots) for t in claude_read(f"toolu_{i}", s)]
    value = {**NO_KVM, "screenshots": [str(s) for s in shots]}
    started = min(s.stat().st_mtime for s in shots) - 60

    def judge(traces: list[dict[str, Any]], links: list[str], rechecked: bool, since: float):
        return ui_review.judge(
            value,
            changed=["mobile/android/app/src/main/java/dev/raticode/mobile/ui/RemChat.kt"],
            folders=[],
            traces=traces,
            rechecked=rechecked,
            linked=links,
            since=since,
        )

    for rechecked in (False, True):
        passed = judge(looked, linked, rechecked, started)
        assert passed.action == "accept", passed
        assert passed.final == str(shots[-1])
    # The reviewer opened nothing: no screenshots, so the work goes back for them.
    unopened = judge([], linked, True, started)
    assert unopened.action == "repair"
    assert "couldn't check the changed UI from screenshots" in unopened.feedback
    # The worker linked no screenshots at all: still sent back, opened or not.
    assert judge(looked, [], True, started).action == "repair"
    assert judge([], [], False, started).action == "repair"
    # Screenshots left from before this run started aren't the current UI.
    later = max(s.stat().st_mtime for s in shots) + 60
    assert judge(looked, linked, True, later).action == "repair"
    # A shell command naming them shows the reviewer nothing.
    shelled = [shell(f"file {s}")["trace"] for s in shots]
    assert judge(shelled, linked, True, started).action == "repair"
    # Its summary in the work thread doesn't say the UI went unchecked.
    line = ui_review.summary_line(value)
    assert line.startswith("Screenshot review: the reviewer couldn't take its own screenshots")
    # Reviewers are told to judge from the worker's screenshots in that case.
    assert "judge the changed screens from the worker's screenshots" in ui_review.REVIEW_GUIDANCE


def test_the_final_screenshot_is_copied_into_the_evidence_folder_without_replacing_one(
    tmp_path: Path,
):
    source = tmp_path / "shot.png"
    source.write_bytes(PNG)
    evidence = tmp_path / "run-execute" / "evidence"
    first = ui_review.keep_final(str(source), evidence)
    second = ui_review.keep_final(str(source), evidence)
    assert first == evidence / "final-ui-screenshot.png"
    assert second == evidence / "final-ui-screenshot-2.png"
    assert first.read_bytes() == PNG
    (tmp_path / "not.png").write_text("text")
    assert ui_review.keep_final(str(tmp_path / "not.png"), evidence) is None


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs FIFOs")
def test_a_final_screenshot_swapped_after_the_review_is_never_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(ui_review, "SCREENSHOT_BYTES", 1024)
    evidence = tmp_path / "evidence"
    secret = tmp_path / "id_ed25519"
    secret.write_bytes(PNG + b"key")
    linked = tmp_path / "linked.png"
    linked.symlink_to(secret)
    big = tmp_path / "big.png"
    big.write_bytes(PNG + b"\x00" * ui_review.SCREENSHOT_BYTES)
    fifo = tmp_path / "fifo.png"
    os.mkfifo(fifo)
    finished, kept = _finishes(
        lambda: [ui_review.keep_final(str(p), evidence) for p in (linked, big, fifo)], [fifo]
    )
    assert finished, "copying a screenshot swapped for a FIFO stalled"
    assert kept == [None, None, None]
    assert not evidence.exists() or not any(evidence.iterdir())
    assert ui_review.image_suffix(linked) is None
    assert _finishes(lambda: ui_review.image_suffix(fifo), [fifo]) == (True, None)
    (tmp_path / "shot.png").write_bytes(PNG)
    (evidence / "final-ui-screenshot.png").parent.mkdir(parents=True, exist_ok=True)
    (evidence / "final-ui-screenshot.png").symlink_to(secret)
    copied = ui_review.keep_final(str(tmp_path / "shot.png"), evidence)
    assert copied == evidence / "final-ui-screenshot-2.png"
    assert copied.read_bytes() == PNG
    assert secret.read_bytes() == PNG + b"key"


@pytest.mark.skipif(not hasattr(os, "O_NOFOLLOW"), reason="needs O_NOFOLLOW")
def test_the_final_screenshot_is_never_written_through_a_link_the_worker_made(tmp_path: Path):
    source = tmp_path / "shot.png"
    source.write_bytes(PNG)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    # The worker replaced its evidence folder with a link to another folder.
    scratch = tmp_path / "turn-scratch" / "run-execute"
    scratch.mkdir(parents=True)
    (scratch / "evidence").symlink_to(elsewhere, target_is_directory=True)
    assert ui_review.keep_final(str(source), scratch / "evidence") is None
    assert not any(elsewhere.iterdir())
    # Or the run's whole scratch folder with a link.
    linked_scratch = tmp_path / "turn-scratch" / "other-execute"
    linked_scratch.symlink_to(elsewhere, target_is_directory=True)
    assert ui_review.keep_final(str(source), linked_scratch / "evidence") is None
    assert not any(elsewhere.iterdir())
    # A file where the evidence folder goes is refused as well.
    filed = tmp_path / "turn-scratch" / "filed-execute"
    filed.mkdir()
    (filed / "evidence").write_text("not a folder")
    assert ui_review.keep_final(str(source), filed / "evidence") is None
    # A real folder, missing scratch folder included, still gets the screenshot.
    fresh = tmp_path / "turn-scratch" / "fresh-execute" / "evidence"
    kept = ui_review.keep_final(str(source), fresh)
    assert kept == fresh / "final-ui-screenshot.png"
    assert kept.read_bytes() == PNG


# The worker's and reviewer's instructions -------------------------------------------------


def test_develop_workers_and_reviewers_are_told_to_take_and_open_headless_screenshots():
    run = {"recipe": recipe(Path("/p")), "id": "r1"}
    worker = worker_instructions(run, glossary="", auto=False, sleeping_guidance="", ui_review=True)
    assert ui_review.WORKER_GUIDANCE in worker
    assert "--ozone-platform=headless" in worker and "-no-window" in worker
    review = review_prompt(
        run,
        decided=None,
        check=None,
        proving=None,
        answer="Done.",
        traces=[],
        artifacts=[],
        before="hash",
        auto=False,
        standards="",
        ui_changes=["frontend/src/Board.tsx"],
        ui_review=True,
    )
    assert ui_review.REVIEW_GUIDANCE in review
    assert '"ui_changes":["frontend/src/Board.tsx"]' in review.replace(" ", "")
    research = {"recipe": recipe(Path("/p"), type="research"), "id": "r2"}
    assert ui_review.WORKER_GUIDANCE not in worker_instructions(
        research, glossary="", auto=False, sleeping_guidance="", ui_review=True
    )


def test_with_the_setting_off_workers_and_reviewers_hear_nothing_about_screenshots():
    run = {"recipe": recipe(Path("/p")), "id": "r1"}
    worker = worker_instructions(run, glossary="", auto=False, sleeping_guidance="")
    review = review_prompt(
        run,
        decided=None,
        check=None,
        proving=None,
        answer="Done.",
        traces=[],
        artifacts=[],
        before="hash",
        auto=False,
        standards="",
        ui_changes=["frontend/src/Board.tsx"],
    )
    assert ui_review.WORKER_GUIDANCE not in worker
    assert ui_review.REVIEW_GUIDANCE not in review
    for text in (worker, review):
        assert ui_review.HEADLESS not in text and "Screenshot review" not in text
        assert "ui_changes" not in text and "ui_review" not in text


# The setting ------------------------------------------------------------------------------


def test_the_setting_is_off_until_the_user_turns_it_on(home: RemHome):  # noqa: F811
    assert home.screenshot_review() == {"enabled": False}
    assert home.change_screenshot_review({"enabled": True}) == {"enabled": True}
    assert home.ui_review_on() is True
    assert home.change_screenshot_review({"enabled": False}) == {"enabled": False}
    for bad in ({}, {"enabled": "yes"}, {"enabled": True, "extra": 1}):
        with pytest.raises(ValueError):
            home.change_screenshot_review(bad)
    assert home.ui_review_on() is False


# A whole run --------------------------------------------------------------------------------


def project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    (root / "README.md").write_text("app\n")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "init")
    return root


def wire(home: RemHome, root: Path, reviews: list[dict[str, Any]]) -> dict[str, list[Any]]:  # noqa: F811
    """A worker that restyles the board, and a reviewer answering ``reviews`` in turn.

    The reviewer saves a screenshot in the folder its instructions name and opens it.
    """
    calls: dict[str, list[Any]] = {"work": [], "review": []}

    async def source(**kwargs: Any):
        instructions = kwargs["agent_instructions"]
        if "independent read-only reviewer" in instructions:
            calls["review"].append(instructions)
            answer = reviews[min(len(calls["review"]), len(reviews)) - 1]
            folder = Path(FOLDER_RULE.search(instructions).group(1))  # type: ignore[union-attr]
            shot = folder / f"board-{len(calls['review'])}.png"
            shot.write_bytes(PNG)
            yield {"type": "thought", "text": "Checked", "trace": opened(shot)}
            yield {
                "type": "thought",
                "text": "Checked",
                "trace": {**shell("pytest")["trace"], "id": f"check-{len(calls['review'])}"},
            }
            body = {
                "criteria": [{"id": "check", "result": "pass", "evidence": "Saw it"}],
                "findings": [],
                "feedback": "",
                "ui_review": {
                    **answer,
                    "screenshots": [str(shot)],
                    "final_screenshot": str(shot),
                },
            }
            yield {"type": "final", "message": {"body": json.dumps(body)}}
            return
        calls["work"].append(kwargs)
        (root / "board.css").write_text(f".board {{ gap: {len(calls['work'])}rem; }}\n")
        yield shell("npm test")
        yield {"type": "final", "message": {"body": f"Turn {len(calls['work'])} done."}}

    home.source = source
    return calls


def run_task(home: RemHome, root: Path, *, screenshots: bool = True) -> dict[str, Any]:  # noqa: F811
    home.configure({"provider": "claude_code", "resources": RESOURCES})
    if screenshots:
        home.change_screenshot_review({"enabled": True})
    task = home.create_task({"request_id": "screens", **recipe(root)})["task"]
    return wait_run(home, task["id"], {"succeeded", "blocked"}, timeout=20)


def stored(home: RemHome) -> dict[str, Any]:  # noqa: F811
    with home.store.read() as db:
        (body,) = db.execute("SELECT body FROM runs").fetchone()
    run: dict[str, Any] = json.loads(body)
    return run


def test_ugly_screenshots_send_the_work_back_and_the_accepted_one_becomes_evidence(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    root = project(tmp_path)
    calls = wire(
        home,
        root,
        [
            {"result": "fail", "problems": ["Board: the cards overlap the column titles."]},
            {"result": "pass", "problems": []},
        ],
    )
    run = run_task(home, root)
    assert run["state"] == "succeeded", run
    assert len(calls["work"]) == 2 and len(calls["review"]) == 2
    # The reviewer was given the changed UI file and told what to do with it.
    assert '"ui_changes": ["board.css"]' in calls["review"][0]
    # The worker got the problem the screenshots showed.
    repair = calls["work"][1]["messages"][-1]["body"]
    assert "- Board: the cards overlap the column titles." in repair
    record = stored(home)
    kept = Path(record["ui_screenshot"]["path"])
    assert kept == evidence_folder(home.data_dir, record["id"]) / "final-ui-screenshot.png"
    assert kept.read_bytes() == PNG
    # Only the accepted one is kept: the reviewer's screenshot folder is gone.
    assert not (home.data_dir / "rem-work" / "turn-scratch" / f"{record['id']}-verify").exists()
    # The work thread links it, so the ticket's Evidence lists it.
    messages = home.store.thread(record["thread_id"])["messages"]
    assert any(str(kept) in str(m.get("body")) for m in messages)
    with home.store.connect() as db:
        ticket = {"id": "t-1", "run_id": record["id"], "thread_id": record["thread_id"]}
        ticket_evidence.collect_rem(db, ticket, home.data_dir)
        files = ticket_evidence.evidence_files(db, ticket_evidence.rem_address("t-1"))
    assert [f["path"] for f in files if f["name"] == "final-ui-screenshot.png"] == [str(kept)]
    # Rem's update in chat links it too, so it shows as a tile under the message.
    body, _ = home._outcome_parts(record, "succeeded", record["worker_result"], False)
    assert f"Final screenshot of the reviewed UI: [final-ui-screenshot.png](<{kept}>)" in body


def test_a_reviewers_screenshots_survive_its_turn_when_the_turn_also_gets_a_background_file(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """REM-1213, REM-1214 and REM-1220: each turn got its recalled background as a file
    in the run's folder for its role, the folder that also holds the reviewer's
    screenshots. The turn's end removed that whole folder, so the gate never found the
    screenshots the reviewer opened and sent back "without a screenshot it could show"
    until the repeat stopped the run. The screenshots now stay until the gate settles."""
    recalled = [{"history": [{"id": f"m-{n}", "body": "note " * 400}]} for n in range(12)]
    monkeypatch.setattr(
        home, "_delegation_context", lambda run, config: {"recalled_context": recalled}
    )
    root = project(tmp_path)
    calls = wire(home, root, [{"result": "pass", "problems": []}])
    run = run_task(home, root)
    # Every turn got a background file in its run folder.
    assert "background-" in calls["work"][0]["agent_instructions"]
    assert "background-" in calls["review"][0]
    assert run["state"] == "succeeded", (run.get("finish_recap"), run.get("review_feedback"))
    assert len(calls["work"]) == 1 and len(calls["review"]) == 1
    record = stored(home)
    kept = Path(record["ui_screenshot"]["path"])
    assert kept.read_bytes() == PNG
    # The review's step is settled: the reviewer's folder and its background file are gone.
    assert not (home.data_dir / "rem-work" / "turn-scratch" / f"{record['id']}-verify").exists()


def test_screenshots_that_keep_failing_block_the_run_with_nothing_kept(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    root = project(tmp_path)
    calls = wire(home, root, [{"result": "fail", "problems": ["Board: text is unreadable."]}])
    run = run_task(home, root)
    assert run["state"] == "blocked", run
    # Problems the screenshots showed get the usual two repairs.
    assert len(calls["work"]) == 3
    record = stored(home)
    assert "ui_screenshot" not in record
    assert not (evidence_folder(home.data_dir, record["id"]) / "final-ui-screenshot.png").exists()


def test_a_screenshot_send_back_that_comes_back_unchanged_stops_after_one_repair(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    """The 0.7.1 release and nightly audit runs: the reviewer passed the UI, but its
    screenshot reads never counted, so Raticode's rule sent the same words back again.
    The second identical send-back stops the run instead of a third worker turn."""
    root = project(tmp_path)
    calls: dict[str, list[Any]] = {"work": [], "review": []}

    async def source(**kwargs: Any):
        instructions = kwargs["agent_instructions"]
        if "independent read-only reviewer" in instructions:
            calls["review"].append(instructions)
            folder = Path(FOLDER_RULE.search(instructions).group(1))  # type: ignore[union-attr]
            shot = folder / f"board-{len(calls['review'])}.png"
            shot.write_bytes(PNG)
            # The reviewer looks with a tool Raticode doesn't count as opening it.
            yield {"type": "thought", "text": "Checked", "trace": shell(f"file {shot}")["trace"]}
            body = {
                "criteria": [{"id": "check", "result": "pass", "evidence": "Saw it"}],
                "findings": [],
                "feedback": "",
                "ui_review": {"result": "pass", "problems": [], "screenshots": [str(shot)]},
            }
            yield {"type": "final", "message": {"body": json.dumps(body)}}
            return
        calls["work"].append(kwargs)
        (root / "board.css").write_text(f".board {{ gap: {len(calls['work'])}rem; }}\n")
        yield shell("npm test")
        yield {"type": "final", "message": {"body": f"Turn {len(calls['work'])} done."}}

    home.source = source
    run = run_task(home, root)
    assert run["state"] == "blocked", run
    assert len(calls["work"]) == 2
    recap = stored(home)["finish_recap"]
    assert "same finding after the worker's repair" in recap, recap
    assert "without a screenshot it could show" in recap


def wire_rapid_fire(
    home: RemHome,  # noqa: F811
    root: Path,
    tmp_path: Path,
    *,
    reviewer_opens: bool,
    answer: dict[str, Any] | None = None,
) -> dict[str, list[Any]]:
    """The 12-07 phone run: the worker takes screenshots outside any evidence folder and
    links them; the reviewer reads them (or doesn't), copies one into its own folder with
    a shell command and names the copy as the final screenshot. ``answer`` replaces the
    reviewer's pass, such as with the unknown of a reviewer that has no emulator."""
    _, shots, result = rapid_fire(tmp_path)
    calls: dict[str, list[Any]] = {"work": [], "review": []}

    async def source(**kwargs: Any):
        instructions = kwargs["agent_instructions"]
        if "independent read-only reviewer" in instructions:
            calls["review"].append(instructions)
            turn = len(calls["review"])
            folder = Path(FOLDER_RULE.search(instructions).group(1))  # type: ignore[union-attr]
            if reviewer_opens:
                for i, shot in enumerate(shots):
                    for trace in claude_read(f"toolu_{turn}_{i}", shot):
                        yield {"type": "thought", "text": "Read", "trace": trace}
            folder.mkdir(parents=True, exist_ok=True)
            copy = folder / shots[1].name
            copy.write_bytes(shots[1].read_bytes())
            cp = shell(f"cp {shots[1]} {folder}/")["trace"]
            yield {"type": "thought", "text": "cp", "trace": {**cp, "id": f"cp-{turn}"}}
            body = {
                "criteria": [{"id": "check", "result": "pass", "evidence": "Saw them"}],
                "findings": [],
                "feedback": "",
                "ui_review": {
                    "result": "pass",
                    "screenshots": [str(s) for s in shots],
                    "final_screenshot": str(copy),
                    "problems": [],
                    **(answer or {}),
                },
            }
            yield {"type": "final", "message": {"body": json.dumps(body)}}
            return
        calls["work"].append(kwargs)
        (root / "board.css").write_text(f".board {{ gap: {len(calls['work'])}rem; }}\n")
        for shot in shots:
            # The worker's emulator test takes them during its turn.
            shot.write_bytes(shot.read_bytes())
        yield shell("npm test")
        yield {"type": "final", "message": {"body": result}}

    home.source = source
    return calls


def test_the_phone_rapid_fire_run_lands_with_the_screenshots_the_worker_linked(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    """Before the fix this run was rechecked, sent back with "The review passed the UI
    without a screenshot it could show", and stopped when that came back word for word."""
    root = project(tmp_path)
    calls = wire_rapid_fire(home, root, tmp_path, reviewer_opens=True)
    run = run_task(home, root)
    assert run["state"] == "succeeded", run.get("finish_recap") or run
    assert len(calls["work"]) == 1 and len(calls["review"]) == 1
    # The reviewer is handed the worker's screenshots to open.
    shots = sorted((tmp_path / "var-tmp" / "rapidfire-run-after").glob("*.png"))
    assert '"worker_screenshots"' in calls["review"][0]
    assert all(str(s) in calls["review"][0] for s in shots)
    kept = Path(stored(home)["ui_screenshot"]["path"])
    typing = tmp_path / "var-tmp" / "rapidfire-run-after" / "raticode-rapid-fire-typing.png"
    assert kept.read_bytes() == typing.read_bytes()


def test_a_phone_run_reviewed_without_an_emulator_lands_on_the_workers_screenshots(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    """The 12-07 phone run's last review: no /dev/kvm, so the reviewer opened the worker's
    screenshots and answered unknown. Before the fix that went back to the worker each
    round until the run was blocked; now the run lands in one review, keeping the
    worker's screenshot as the final one."""
    root = project(tmp_path)
    calls = wire_rapid_fire(home, root, tmp_path, reviewer_opens=True, answer=NO_KVM)
    run = run_task(home, root)
    assert run["state"] == "succeeded", run.get("finish_recap") or run
    assert len(calls["work"]) == 1 and len(calls["review"]) == 1
    kept = Path(stored(home)["ui_screenshot"]["path"])
    after = tmp_path / "var-tmp" / "rapidfire-run-after"
    assert kept.read_bytes() in {s.read_bytes() for s in after.glob("*.png")}


def test_a_reviewer_without_an_emulator_that_opened_nothing_still_sends_the_work_back(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    root = project(tmp_path)
    calls = wire_rapid_fire(home, root, tmp_path, reviewer_opens=False, answer=NO_KVM)
    run = run_task(home, root)
    assert run["state"] == "blocked", run
    # Sent back once; the same send-back again stops the run.
    assert len(calls["work"]) == 2
    assert (
        "couldn't check the changed UI from screenshots" in calls["work"][1]["messages"][-1]["body"]
    )


def test_linked_screenshots_the_review_never_opened_never_send_the_work_back(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    """The worker's screenshots exist and its result links them, but the reviewer never
    opens them. That is the review's miss: the work isn't sent back to a worker that can
    only send the same result again. Three fresh reviews, then a stop that says so."""
    root = project(tmp_path)
    calls = wire_rapid_fire(home, root, tmp_path, reviewer_opens=False)
    run = run_task(home, root)
    assert run["state"] == "blocked", run
    assert len(calls["work"]) == 1 and len(calls["review"]) == 3
    recap = stored(home)["finish_recap"]
    assert "without opening the screenshots the worker's result links" in recap, recap
    assert "raticode-rapid-fire-typing.png" in recap
    assert "without a screenshot it could show" not in recap


def test_a_review_that_ignores_changed_ui_is_rechecked_in_a_fresh_session(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    root = project(tmp_path)
    calls = wire(home, root, [{"result": "not_ui"}, {"result": "pass", "problems": []}])
    run = run_task(home, root)
    assert run["state"] == "succeeded", run
    # Rechecked without going back to the worker.
    assert len(calls["work"]) == 1 and len(calls["review"]) == 2
    assert Path(stored(home)["ui_screenshot"]["path"]).is_file()


def test_a_screenshot_opened_before_the_verdict_was_restated_counts(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    """The reviewer opens its screenshot, then ends with prose Raticode can't read. Asked
    in the same session to restate the verdict, it answers with no new look, and its
    provider numbers that turn's calls afresh (as Antigravity does by step), so the
    restate turn's step 1 shares the ID of the look in the review turn. The look still
    counts: no fresh recheck and no send-back."""
    root = project(tmp_path)
    calls: dict[str, list[Any]] = {"work": [], "review": [], "restate": []}

    def step(status: str, path: Path, **more: Any) -> dict[str, Any]:
        return {
            "type": "thought",
            "text": "view file",
            "trace": {
                "kind": "tool",
                "id": "1",
                "title": "view file",
                "phase": "result",
                "status": status,
                "input": json.dumps({"AbsolutePath": str(path)}),
                **more,
            },
        }

    async def source(**kwargs: Any):
        instructions = kwargs["agent_instructions"]
        if "independent read-only reviewer" in instructions:
            folder = Path(FOLDER_RULE.search(instructions).group(1))  # type: ignore[union-attr]
            shot = folder / "board.png"
            if "couldn't read your verdict" in kwargs["messages"][-1]["body"]:
                calls["restate"].append(instructions)
                yield step("failed", folder / "notes.png", error="no such file")
                body = {
                    "criteria": [{"id": "check", "result": "pass", "evidence": "Saw it"}],
                    "findings": [],
                    "feedback": "",
                    "ui_review": {
                        "result": "pass",
                        "screenshots": [str(shot)],
                        "final_screenshot": str(shot),
                        "problems": [],
                    },
                }
                yield {"type": "final", "message": {"body": json.dumps(body)}}
                return
            calls["review"].append(instructions)
            shot.write_bytes(PNG)
            yield step("completed", shot, output="image")
            yield {"type": "thought", "text": "Checked", "trace": shell("pytest")["trace"]}
            yield {"type": "final", "message": {"body": "The board looks right."}}
            return
        calls["work"].append(kwargs)
        (root / "board.css").write_text(".board { gap: 1rem; }\n")
        yield shell("npm test")
        yield {"type": "final", "message": {"body": "Restyled the board."}}

    home.source = source
    run = run_task(home, root)
    assert run["state"] == "succeeded", run
    assert len(calls["work"]) == 1
    assert len(calls["review"]) == 1 and len(calls["restate"]) == 1
    assert Path(stored(home)["ui_screenshot"]["path"]).read_bytes() == PNG


def test_with_the_setting_off_ui_work_is_reviewed_without_screenshots(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    """Off by default: UI work gets no screenshot guidance, the reviewer gets no list of
    changed UI files and no folder for screenshots, and a review that says nothing about
    screenshots accepts the work without a recheck or a send-back."""
    root = project(tmp_path)
    calls: dict[str, list[Any]] = {"work": [], "review": []}

    async def source(**kwargs: Any):
        instructions = kwargs["agent_instructions"]
        if "independent read-only reviewer" in instructions:
            calls["review"].append(instructions)
            yield {"type": "thought", "text": "Checked", "trace": shell("pytest")["trace"]}
            body = {
                "criteria": [{"id": "check", "result": "pass", "evidence": "Read the diff"}],
                "findings": [],
                "feedback": "",
            }
            yield {"type": "final", "message": {"body": json.dumps(body)}}
            return
        calls["work"].append(instructions)
        (root / "board.css").write_text(".board { gap: 1rem; }\n")
        yield shell("npm test")
        yield {"type": "final", "message": {"body": "Restyled the board."}}

    home.source = source
    run = run_task(home, root, screenshots=False)
    assert run["state"] == "succeeded", run
    assert len(calls["work"]) == 1 and len(calls["review"]) == 1
    assert ui_review.WORKER_GUIDANCE not in calls["work"][0]
    assert ui_review.REVIEW_GUIDANCE not in calls["review"][0]
    assert "ui_changes" not in calls["review"][0]
    assert not FOLDER_RULE.search(calls["review"][0])
    record = stored(home)
    assert record["ui_review"] is False and record["ui_changes"] == []
    assert "ui_screenshot" not in record
    assert not (evidence_folder(home.data_dir, record["id"]) / "final-ui-screenshot.png").exists()
