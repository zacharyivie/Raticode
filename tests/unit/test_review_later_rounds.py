"""After the first review round, only what that round found and a failed check block.

A review of a repair may send the work back for an earlier finding the repair left
unfixed, a regression, a failed criterion or a failed check. A new finding it makes then,
such as an edge case no review named before, is kept as a follow-up note instead of
costing another repair. The first round is judged as before. Neither round asks the
worker for evidence its sandbox can't produce (rem_ui_review's ``not_captured`` and the
worker's ``No screenshots:`` line).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from gofer.ui import rem_review_findings as findings
from gofer.ui import rem_run_prompts as run_prompts
from gofer.ui import rem_ui_review as ui_review
from gofer.ui.rem_home import Gate, RemHome
from tests.unit.test_rem_home import home, recipe  # noqa: F401
from tests.unit.test_rem_home_landing import shell
from tests.unit.test_rem_review_findings import finding, folder, review, start, stored_run

FIRST = finding("blocker", axis="spec", explanation="Saving a draft drops its attachments.")
EDGE = finding("blocker", axis="spec", explanation="A draft saved while offline loses its quote.")


def rounds(
    home: RemHome,  # noqa: F811
    reviews: list[tuple[list[dict[str, str]], str]],
) -> dict[str, list[Any]]:
    """Fake worker and reviewer. Review n returns ``reviews[n]``: (findings, criterion
    result); the last entry repeats. Each repair records the run as it began."""
    calls: dict[str, list[Any]] = {"work": [], "review": [], "repairs": []}

    async def source(**kwargs: Any):
        if "independent read-only reviewer" in kwargs["agent_instructions"]:
            calls["review"].append(kwargs)
            found, result = reviews[min(len(calls["review"]) - 1, len(reviews) - 1)]
            events = review(found)
            if result != "pass":
                body = json.loads(events[-1]["message"]["body"])
                body["criteria"][0].update(result=result, evidence="The export still fails")
                body["feedback"] = "Make the export work."
                events[-1]["message"]["body"] = json.dumps(body)
            for event in events:
                yield event
            return
        calls["work"].append(kwargs)
        if len(calls["work"]) > 1:
            calls["repairs"].append(stored_run(home))
        yield shell("ls")
        yield {"type": "final", "message": {"body": f"Turn {len(calls['work'])} done."}}

    home.source = source
    return calls


def follow_up(found: dict[str, str]) -> dict[str, str]:
    return {**found, "severity": "note", "explanation": findings.FOLLOW_UP + found["explanation"]}


def test_a_new_finding_after_the_first_round_is_a_follow_up_note_not_a_repair(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    calls = rounds(home, [([FIRST], "pass"), ([{**EDGE, "origin": "new"}], "pass")])
    run = start(home, folder(tmp_path))
    assert run["state"] == "succeeded", run
    # Round one sent the work back once; round two's new edge case didn't.
    assert len(calls["work"]) == 2 and len(calls["review"]) == 2
    stored = stored_run(home)
    assert stored["repair_count"] == 1 and stored["review_rounds"] == 1
    assert stored["review_notes"] == [follow_up(EDGE)]
    # The second review was told it is a later round, with what round one sent back.
    second = calls["review"][1]["agent_instructions"]
    assert findings.LATER_ROUND in second
    assert "earlier_feedback" in second and FIRST["explanation"] in second
    assert findings.LATER_ROUND not in calls["review"][0]["agent_instructions"]


def test_a_new_finding_the_reviewer_gives_no_origin_is_still_only_a_follow_up(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    calls = rounds(home, [([FIRST], "pass"), ([EDGE], "pass")])
    run = start(home, folder(tmp_path))
    assert run["state"] == "succeeded", run
    assert len(calls["work"]) == 2
    assert stored_run(home)["review_notes"] == [follow_up(EDGE)]


def test_an_earlier_finding_left_unfixed_still_sends_the_work_back(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    # Reworded, but the reviewer says it is round one's finding.
    again = {**FIRST, "explanation": "Attachments still vanish on save.", "origin": "earlier"}
    calls = rounds(
        home, [([FIRST], "pass"), ([again, {**EDGE, "origin": "new"}], "pass"), ([], "pass")]
    )
    run = start(home, folder(tmp_path))
    assert run["state"] == "succeeded", run
    assert len(calls["work"]) == 3 and len(calls["review"]) == 3
    second_repair = calls["repairs"][1]["review_feedback"]
    assert (
        "[blocker, spec, left from earlier] in src/app.py: Attachments still vanish on save."
        in second_repair
    )
    # The new one never went to the worker, and stays a follow-up after the last round.
    assert EDGE["explanation"] not in second_repair
    assert stored_run(home)["review_notes"] == [follow_up(EDGE)]


def test_a_regression_and_an_unfixed_earlier_finding_block_once_repairs_are_used_up(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    broke = finding("blocker", explanation="Export no longer opens at all.", origin="regression")
    left = {**FIRST, "origin": "earlier"}
    calls = rounds(home, [([FIRST], "pass"), ([broke], "pass"), ([left], "pass")])
    run = start(home, folder(tmp_path))
    assert run["state"] == "blocked", run
    assert len(calls["work"]) == 3
    assert "regression" in calls["repairs"][1]["review_feedback"]
    assert "The review still has blocking findings." in run["summary_short"]


def test_a_blocker_the_repair_introduced_still_sends_the_work_back(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    """A security hole in code the repair added isn't an edge case: it goes back."""
    hole = finding(
        "blocker",
        axis="spec",
        explanation="The new draft-restore endpoint has no authentication check.",
        origin="introduced",
    )
    calls = rounds(
        home, [([FIRST], "pass"), ([hole, {**EDGE, "origin": "new"}], "pass"), ([], "pass")]
    )
    run = start(home, folder(tmp_path))
    assert run["state"] == "succeeded", run
    assert len(calls["work"]) == 3 and len(calls["review"]) == 3
    second_repair = calls["repairs"][1]["review_feedback"]
    assert (
        "[blocker, spec, introduced by the repair or a security problem] in src/app.py: "
        "The new draft-restore endpoint has no authentication check." in second_repair
    )
    # The edge case beside it still stays a follow-up note.
    assert EDGE["explanation"] not in second_repair
    assert stored_run(home)["review_notes"] == [follow_up(EDGE)]
    # The later round is told such problems are introduced, never new.
    second = calls["review"][1]["agent_instructions"]
    assert "origin:earlier|regression|introduced|new" in second
    assert "A security problem or a bug the repair's own lines cause is introduced" in second
    assert "A case the work never handled is new" not in second


def test_a_failed_criterion_still_sends_the_work_back_in_a_later_round(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    calls = rounds(home, [([FIRST], "pass"), ([{**EDGE, "origin": "new"}], "fail"), ([], "pass")])
    run = start(home, folder(tmp_path))
    assert run["state"] == "succeeded", run
    assert len(calls["work"]) == 3
    second_repair = calls["repairs"][1]["review_feedback"]
    assert "Make the export work." in second_repair
    # The failed criterion went back; the new finding beside it didn't.
    assert EDGE["explanation"] not in second_repair


def test_the_first_round_still_sends_back_a_finding_marked_new(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    calls = rounds(home, [([{**EDGE, "origin": "new"}], "pass"), ([], "pass")])
    run = start(home, folder(tmp_path))
    assert run["state"] == "succeeded", run
    assert len(calls["work"]) == 2
    assert EDGE["explanation"] in calls["repairs"][0]["review_feedback"]
    assert stored_run(home)["review_notes"] == []


def test_bound_later_round_keeps_earlier_regressions_and_notes():
    note = finding("note", explanation="Could name the helper better.")
    word_for_word = finding("blocker", explanation="The token is logged.")
    fresh = finding("should_fix", explanation="Name the magic number.", origin="new")
    regression = finding("blocker", explanation="Search broke.", origin="regression")
    introduced = finding(
        "blocker", explanation="The new route logs the API key.", origin="introduced"
    )
    kept, follow_ups = findings.bound_later_round(
        [note, word_for_word, fresh, regression, introduced],
        "The review found:\n- [blocker, standards] in src/app.py: The token is logged.",
    )
    assert kept == [note, word_for_word, regression, introduced]
    assert follow_ups == [follow_up({k: v for k, v in fresh.items() if k != "origin"})]
    assert "origin" not in follow_ups[0]
    parsed = findings.parse([{**fresh, "origin": "EARLIER"}, {**fresh, "origin": "maybe"}])
    assert parsed[0]["origin"] == "earlier" and "origin" not in parsed[1]


def test_the_review_prompt_bounds_only_later_rounds_and_never_asks_for_sandbox_evidence():
    run: dict[str, Any] = {
        "recipe": {"type": "develop", "prompt": "Fix it", "acceptance_criteria": []},
        "repair_count": 0,
        "review_feedback": "",
    }
    kwargs: dict[str, Any] = {
        "decided": None,
        "check": None,
        "proving": None,
        "answer": "Done.",
        "traces": [],
        "artifacts": [],
        "before": "hash",
        "auto": False,
        "standards": "",
    }
    first = run_prompts.review_prompt(run, **kwargs)
    assert findings.LATER_ROUND not in first and "earlier_feedback" not in first
    later = run_prompts.review_prompt(
        {**run, "repair_count": 1, "review_rounds": 1, "review_feedback": "The review found:\n- x"},
        **kwargs,
    )
    assert findings.LATER_ROUND in later and '"earlier_feedback"' in later
    # A repair for a failed check alone leaves the first real review a round one.
    checked = run_prompts.review_prompt(
        {**run, "repair_count": 1, "review_feedback": "The project's check failed."}, **kwargs
    )
    assert findings.LATER_ROUND not in checked
    for prompt in (first, later):
        assert "Never ask it in feedback or findings for evidence that sandbox can't" in prompt
        assert "never 'when it is available'" in prompt
    # The screenshot review: the reviewer's own limits have a list of their own.
    assert "not_captured" in ui_review.REVIEW_GUIDANCE
    assert "say in problems that you couldn't take your own" not in ui_review.REVIEW_GUIDANCE
    assert "No screenshots: <reason>" in ui_review.WORKER_GUIDANCE


def test_the_reviewers_own_capture_limits_never_go_back_to_the_worker():
    limits = {
        "result": "fail",
        "problems": [],
        "not_captured": ["Website guide: Browser is off and headless capture is blocked"],
    }
    judged = ui_review.judge(
        limits, changed=["website/docs/guide.md.jsx"], folders=[], traces=[], rechecked=False
    )
    # A fail naming nothing wrong in the work is an unknown, and its limits stay out.
    assert judged.action == "repair"
    assert "Browser is off" not in judged.feedback
    assert "No screenshots: <reason>" in judged.feedback


def test_screens_neither_sandbox_can_capture_pass_with_a_note():
    answer = "Done.\nNo screenshots: headless Electron can't open a socket in this sandbox."
    unable = ui_review.no_screenshots_reason(answer)
    assert unable == "headless Electron can't open a socket in this sandbox."
    judged = ui_review.judge(
        {"result": "unknown", "not_captured": ["Electron is blocked here too"]},
        changed=["frontend/src/App.jsx"],
        folders=[],
        traces=[],
        rechecked=False,
        unable=unable,
    )
    assert judged.action == "accept" and judged.final == ""
    assert judged.feedback.startswith("Not checked from screenshots")
    assert unable in judged.feedback
    # Without the worker's reason, the work still goes back for screenshots.
    assert (
        ui_review.judge(
            {"result": "unknown"},
            changed=["frontend/src/App.jsx"],
            folders=[],
            traces=[],
            rechecked=False,
        ).action
        == "repair"
    )
    # The guidance's own placeholder is no reason.
    assert ui_review.no_screenshots_reason("No screenshots: <reason>") == ""


def test_a_repair_for_a_failed_check_never_makes_the_first_review_a_later_round():
    """Only a reviewer's send-back starts a later round.

    A worker can spend a repair before any review ran (a failed project check, a missing
    report, an unreadable answer). The first real review after that still judges every
    finding, so a hole it is the first to see goes back to the worker.
    """
    hole = finding(
        "blocker",
        axis="spec",
        explanation="The new export route has no authentication check.",
        origin="new",
    )
    verdict = {"findings": findings.parse([hole]), "feedback": ""}
    before_review = {
        "repair_count": 1,
        "review_feedback": "The project's check failed: ruff E501 in app.py",
        "should_fix_returned": False,
        "review_notes": [],
    }
    assert not findings.later_round(before_review)
    gate = RemHome._with_findings(before_review, verdict, Gate(action="accept"))
    assert gate.action == "repair"
    assert [f["explanation"] for f in gate.returned] == [hole["explanation"]]
    # After a reviewer sent the work back, the same new finding is only a follow-up.
    after_review = {**before_review, "review_rounds": 1}
    assert findings.later_round(after_review)
    gate = RemHome._with_findings(after_review, verdict, Gate(action="accept"))
    assert gate.action == "accept" and not gate.returned
    assert [n["explanation"] for n in gate.notes] == [findings.FOLLOW_UP + hole["explanation"]]
