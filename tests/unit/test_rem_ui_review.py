"""The screenshot review of develop and maintain work that changes what a user sees.

Raticode finds the changed UI files, the reviewer takes and opens screenshots of them,
problems it sees send the work back with each one listed, and only an accepted pass keeps
a final screenshot as evidence: in the run's evidence folder, the work thread, the
ticket's Evidence and Rem's update in chat.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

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


# The worker's and reviewer's instructions -------------------------------------------------


def test_develop_workers_and_reviewers_are_told_to_take_and_open_headless_screenshots():
    run = {"recipe": recipe(Path("/p")), "id": "r1"}
    worker = worker_instructions(run, glossary="", auto=False, sleeping_guidance="")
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
    )
    assert ui_review.REVIEW_GUIDANCE in review
    assert '"ui_changes":["frontend/src/Board.tsx"]' in review.replace(" ", "")
    research = {"recipe": recipe(Path("/p"), type="research"), "id": "r2"}
    assert ui_review.WORKER_GUIDANCE not in worker_instructions(
        research, glossary="", auto=False, sleeping_guidance=""
    )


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


def run_task(home: RemHome, root: Path) -> dict[str, Any]:  # noqa: F811
    home.configure({"provider": "claude_code", "resources": RESOURCES})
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


def test_screenshots_that_keep_failing_block_the_run_with_nothing_kept(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    root = project(tmp_path)
    calls = wire(home, root, [{"result": "fail", "problems": ["Board: text is unreadable."]}])
    run = run_task(home, root)
    assert run["state"] == "blocked", run
    assert len(calls["work"]) == 3
    record = stored(home)
    assert "ui_screenshot" not in record
    assert not (evidence_folder(home.data_dir, record["id"]) / "final-ui-screenshot.png").exists()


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
