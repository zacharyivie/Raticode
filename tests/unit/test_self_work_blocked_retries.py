"""Self-work retries a Rem's own blocked tasks right before it starts research.

A Rem's blocked tasks used to sit in Blocked until the user looked. Now, just before a research
run ("Find work for …") would start, plain code checks whether the Rem has blocked tasks due
another try. Each gets a follow-up in its existing thread that says what blocked it and asks
the worker to fix it and land the change; research gets the threads left. Tries are capped,
spaced by a cooldown and stop once a task blocks the same way, and blocks only the user can
clear are left alone (rem_self_work_retries).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from gofer.ui import rem_project_checks as project_checks
from gofer.ui import rem_self_work_retries as retries
from gofer.ui import turn_failures
from gofer.ui.rem_kanban import get_ticket, put_ticket
from tests.unit.test_auto_mode_blocks import runs_of
from tests.unit.test_rem_home import recipe
from tests.unit.test_rem_kanban import BASE, at, project_of, set_options, tick, ticket
from tests.unit.test_rem_kanban import board as board
from tests.unit.test_ticket_timeline import begin, put_run

FOUND = "The review found:\n- [blocker, spec] in src/app.py: The export button does nothing."
NOW = datetime(2026, 12, 16, 12, tzinfo=UTC)


# The skip rules, cap and cooldown, as plain code ----------------------------------------------


def stuck(**fields: Any) -> dict[str, Any]:
    """A develop task's newest run, blocked after its review used up both repairs."""
    return {
        "id": "run-1",
        "task_id": "task-1",
        "thread_id": "thread-1",
        "epoch": 0,
        "state": "blocked",
        "recipe": {"title": "Export", "type": "develop", "project_dir": "/p"},
        "summary_short": "The review still has blocking findings.",
        "repairs_used_up": "review",
        "review_feedback": FOUND,
        "finished_at": "2026-12-16T10:00:00+00:00",
        **fields,
    }


TASK = {"id": "task-1", "state": "enabled", "schedule": {"kind": "once", "timezone": "UTC"}}


def skip(
    run: dict[str, Any] | None = None,
    task: dict[str, Any] | None = TASK,
    ticket: dict[str, Any] | None = None,
    record: dict[str, Any] | None = None,
    **how: Any,
) -> str:
    options: dict[str, Any] = {
        "mine": True,
        "usable": {"/p"},
        "auto": False,
        "board": True,
        "startable": {"ticket-1"},
        **how,
    }
    return retries.why_not(run or stuck(), task, ticket, record, NOW, **options)


def test_a_blocked_develop_task_of_the_rem_is_due():
    assert skip() == ""
    assert skip(stuck(state="outcome_unknown", repairs_used_up=None)) == ""
    assert skip(stuck(recipe={"title": "Tidy", "type": "maintain", "project_dir": "/p"})) == ""


@pytest.mark.parametrize(
    "summary",
    [
        f"{turn_failures.PROVIDER_DOWN} maintenance until 14:00",
        f"{turn_failures.USAGE_LIMIT_GAVE_UP} 3 waits.",
        f"{turn_failures.PROVIDER_FAILED} Failed to authenticate: this login reached its time "
        "limit and cannot be renewed. Run `claude auth login` to sign in again.",
        turn_failures.cli_missing("claude"),
    ],
    ids=["provider_down", "usage_limit", "signed_out", "cli_missing"],
)
def test_blocks_only_the_user_can_clear_are_left_alone(summary: str):
    assert skip(stuck(summary_short=summary, repairs_used_up=None)) == "manual"


def test_a_provider_waiting_for_sign_in_or_an_unapproved_setup_is_left_alone():
    assert skip(signed_out=True) == "manual"
    unapproved = {"setup": project_checks.UNAPPROVED_SETUP, "passed": False}
    assert skip(stuck(project_check=unapproved)) == "manual"


def test_a_question_waits_for_the_user_unless_auto_mode_can_answer_it():
    asked = stuck(needs_user=True, user_question="Should the export include drafts?")
    assert skip(asked) == "needs_you"
    assert skip(asked, auto=True) == ""
    # Credentials and accounts need a person, auto mode or not.
    keys = stuck(needs_user=True, user_question="Please add the Stripe API key to .env")
    assert skip(keys, auto=True) == "manual"
    # A question with Rem's recommendation is answered on its Decisions card.
    decided = {**asked, "decision_request": {"question": "Drafts?", "recommendation": "No"}}
    assert skip(decided, auto=True) == "needs_you"


def test_tasks_the_user_stopped_paused_or_deleted_are_left_alone():
    assert skip(task={**TASK, "state": "disabled"}) == "task_off"
    assert skip(task={**TASK, "deleted_at": "2026-12-15T00:00:00+00:00"}) == "task_off"
    assert skip(task=None) == "task_off"
    assert skip(stuck(paused={"by": "user", "at": "2026-12-15T00:00:00+00:00"})) == "paused"


def test_only_the_rems_own_landing_work_in_its_projects_is_retried():
    assert skip(mine=False) == "not_mine"
    assert skip(usable={"/other"}) == "outside_projects"
    research = stuck(recipe={"title": "Look", "type": "research", "project_dir": "/p"})
    assert skip(research) == "no_landing"
    assert skip(task={**TASK, "schedule": {"kind": "daily", "timezone": "UTC"}}) == "repeats"
    assert skip(stuck(wrong_project={"to": "/q"})) == "wrong_project"


def blocked_ticket(**fields: Any) -> dict[str, Any]:
    return {
        "id": "ticket-1",
        "number": 7,
        "status": "blocked",
        "task_id": "task-1",
        "blocked_at": "2026-12-16T10:00:00+00:00",
        "unblock": {"episode": "2026-12-16T10:00:00+00:00", "action": "leave"},
        **fields,
    }


def test_a_tickets_task_waits_for_the_usual_unblocking_and_the_objectives():
    assert skip(ticket=blocked_ticket()) == ""
    # The usual unblocking hasn't looked at this block yet, or is getting it going itself.
    assert skip(ticket=blocked_ticket(unblock={})) == "ticket_review"
    restarting = {"episode": "2026-12-16T10:00:00+00:00", "action": "restart"}
    assert skip(ticket=blocked_ticket(unblock=restarting)) == "ticket_review"
    # The user moved or cancelled the ticket, or it went on in another task.
    assert skip(ticket=blocked_ticket(status="cancelled")) == "ticket_moved"
    assert skip(ticket=blocked_ticket(task_id="task-2")) == "ticket_moved"
    # It doesn't advance an open objective, or waits for another ticket.
    assert skip(ticket=blocked_ticket(), startable=set()) == "off_objective"
    assert skip(ticket=blocked_ticket(), board=False) == "board_off"


def test_tries_are_capped_spaced_and_stop_when_a_task_blocks_the_same_way():
    run = stuck()
    blocker = retries.fingerprint(run)
    earlier = (NOW - timedelta(hours=1)).isoformat()
    long_ago = (NOW - retries.RETRY_AGAIN_AFTER - timedelta(minutes=1)).isoformat()
    # Blocked the same way after Rem's try: never again, however long ago.
    assert skip(run, record={"tries": 1, "at": long_ago, "blocker": blocker}) == "same_block"
    # Blocked another way: only after the cooldown.
    other = stuck(repairs_used_up="checks", review_feedback="", summary_short="Lint failed.")
    assert retries.fingerprint(other) != blocker
    assert skip(other, record={"tries": 1, "at": earlier, "blocker": blocker}) == "cooling"
    assert skip(other, record={"tries": 1, "at": long_ago, "blocker": blocker}) == ""
    # At most RETRIES tries.
    spent = {"tries": retries.RETRIES, "at": long_ago, "blocker": "older"}
    assert skip(other, record=spent) == "used_up"
    # The usual unblocking's own follow-up or fresh start counts as a try for the cooldown.
    resumed = stuck(resumed={"at": earlier, "by": "rem", "from": "follow_up"})
    assert skip(resumed) == "cooling"
    assert skip(stuck(resumed={"at": earlier, "by": "user", "from": "follow_up"})) == ""
    restarted = stuck(created_at=earlier)
    assert skip(restarted, ticket=blocked_ticket(auto_unblocks=1)) == "cooling"
    assert skip(stuck(created_at=long_ago), ticket=blocked_ticket(auto_unblocks=1)) == ""
    # The worker's wording doesn't make a block new; the checks and causes do.
    reworded = stuck(summary_short="Still blocked by the review.")
    assert retries.fingerprint(reworded) == blocker


DAY = timedelta(hours=24)
JUST_INSIDE = (NOW - DAY + timedelta(minutes=1)).isoformat()
JUST_OUTSIDE = (NOW - DAY - timedelta(minutes=1)).isoformat()


def test_only_a_block_that_began_within_24_hours_is_retried():
    """The user: old blocked work piled up and never needs retrying; only the last day's."""
    assert skip(stuck(finished_at=JUST_INSIDE)) == ""
    assert skip(stuck(finished_at=JUST_OUTSIDE)) == "too_old"
    # When the run blocked counts, not when the task or ticket was made.
    young = {"created_at": JUST_INSIDE}
    assert skip(stuck(finished_at=JUST_OUTSIDE, **young), ticket=blocked_ticket(**young)) == (
        "too_old"
    )
    assert skip(stuck(finished_at=JUST_INSIDE, created_at=JUST_OUTSIDE)) == ""
    # Without the run's finish time, the ticket's block says when it began.
    unknown = stuck(finished_at=None)

    def blocked_at(when: str) -> dict[str, Any]:
        return blocked_ticket(blocked_at=when, unblock={"episode": when, "action": "leave"})

    assert skip(unknown, ticket=blocked_at(JUST_INSIDE)) == ""
    assert skip(unknown, ticket=blocked_at(JUST_OUTSIDE)) == "too_old"
    # No record of when it blocked: treated as old, never retried.
    assert skip(unknown) == "too_old"


def test_a_retry_that_blocks_again_still_counts_its_tries():
    """A try clears the run's finish time and a new block sets it again, so the block is
    recent once more; the tries it already used still count toward the cap."""
    again = stuck(
        finished_at=(NOW - timedelta(minutes=5)).isoformat(),
        repairs_used_up="checks",
        review_feedback="",
        summary_short="Lint failed.",
    )
    long_ago = (NOW - retries.RETRY_AGAIN_AFTER - timedelta(minutes=1)).isoformat()
    assert skip(again, record={"tries": 1, "at": long_ago, "blocker": "older"}) == ""
    spent = {"tries": retries.RETRIES, "at": long_ago, "blocker": "older"}
    assert skip(again, record=spent) == "used_up"


# Before research, with the board and a fake provider ----------------------------------------


def blocked_task(rem: Any, title: str, **fields: Any) -> dict[str, Any]:
    """A develop task of Rem's without a ticket, whose run blocked after its review."""
    root = Path(project_of(rem))
    task = rem.create_task({"request_id": f"new-{title}", **recipe(root, title=title)})["task"]
    run = {
        **stored_run(rem, task["active_run"]["id"]),
        "state": "blocked",
        "blocked_phase": "verifying",
        "worker_result": "Implemented it.",
        "summary_short": "The review still has blocking findings.",
        "repair_count": 2,
        "repairs_used_up": "review",
        "review_feedback": FOUND,
        "finished_at": BASE.isoformat(),
        **fields,
    }
    put_run(rem, run)
    return run


def stored_run(rem: Any, identity: str) -> dict[str, Any]:
    with rem.store.read() as db:
        found: dict[str, Any] = rem.store.get(db, "runs", identity)
    return found


def research_titles(rem: Any) -> list[str]:
    """The research runs self-work started, by title."""
    with rem.store.read() as db:
        rows = [json.loads(r[0]) for r in db.execute("SELECT body FROM runs")]
    return [r["recipe"]["title"] for r in rows if r["recipe"]["type"] == "research"]


def records(rem: Any) -> dict[str, Any]:
    with rem.store.read() as db:
        found: dict[str, Any] = (
            rem.self_work.store.setting(db, "self_work_state").get(retries.RECORDS) or {}
        )
    return found


def report(rem: Any) -> dict[str, Any]:
    found: dict[str, Any] = rem.self_work.view()["report"]
    return found


@pytest.fixture
def counted(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Each time the deterministic check runs, the free threads it was offered."""
    offered: list[int] = []
    real = retries.retry_blocked

    def spy(work: Any, free: int, *args: Any, **how: Any) -> int:
        offered.append(free)
        return real(work, free, *args, **how)

    monkeypatch.setattr(retries, "retry_blocked", spy)
    return offered


def test_a_blocked_task_gets_a_follow_up_in_its_own_thread_before_research(board, counted):
    rem, fake, _ = board
    blocked = blocked_task(rem, "Export")
    at(rem, 15)
    tick(rem)
    # The check ran once, right before research, and followed up on the blocked task.
    assert counted and counted[0] > 0
    run = stored_run(rem, blocked["id"])
    assert run["state"] != "blocked" and run["thread_id"] == blocked["thread_id"]
    message = run["follow_up_message"]
    assert "try 1 of 2" in message and "The export button does nothing." in message
    assert "lands on the project's landing branch" in message
    # Research still started with the threads left.
    assert research_titles(rem)
    # Recorded once, so it isn't retried again in a loop, and shown in the report.
    kept = records(rem)[f"task:{blocked['task_id']}"]
    assert kept["tries"] == 1 and kept["blocker"] == retries.fingerprint(blocked)
    shown = report(rem)
    assert any(
        w["state"] == "unblocked" and w["summary"].startswith("Retry 1 of 2 before research")
        for w in shown["work_done"]
    )
    assert any("retried 1 blocked task in their own threads" in n["text"] for n in shown["notes"])
    assert "Retried 1 blocked task" in shown["summary"]
    # Rem's chat shows the retry with the task's card.
    listed = rem.store.messages_after(0)["messages"]
    chat = [m for m in listed if str(m.get("body", "")).startswith("Retried")]
    assert chat and chat[0]["work"]["task_id"] == blocked["task_id"]


def test_a_rem_with_no_blocked_tasks_starts_research_unchanged(board, counted):
    rem, fake, _ = board
    at(rem, 15)
    tick(rem)
    # Plain code found nothing: no task for it, no record, no note; research started.
    assert counted
    assert research_titles(rem)
    with rem.store.read() as db:
        kinds = {json.loads(r[0])["recipe"]["type"] for r in db.execute("SELECT body FROM runs")}
    assert kinds == {"research"}
    assert records(rem) == {}
    assert not any("retried" in n["text"] for n in report(rem)["notes"])


def test_the_check_runs_only_when_research_would_start(board, counted):
    rem, _, _ = board
    blocked_task(rem, "Export")
    # Self-work hasn't started: the user was active a moment ago.
    at(rem, 5)
    tick(rem)
    assert counted == []


def test_retries_respect_the_thread_limit_and_go_oldest_first(board, counted, monkeypatch):
    rem, _, _ = board
    set_options(rem, max_threads=1)
    # Two blocks with one cause would start the weekly guardrail retro in that thread first.
    monkeypatch.setattr(rem.self_work, "_begin_retro", lambda *a, **k: False)
    older = blocked_task(rem, "Export", finished_at=(BASE - timedelta(hours=2)).isoformat())
    newer = blocked_task(rem, "Import")
    at(rem, 15)
    tick(rem)
    # One free thread: the older block got it, and research had none left.
    assert stored_run(rem, older["id"])["state"] != "blocked"
    assert stored_run(rem, newer["id"])["state"] == "blocked"
    assert research_titles(rem) == []


def test_allowance_holds_and_the_pace_start_no_retries(board, counted, monkeypatch):
    rem, _, _ = board
    blocked = blocked_task(rem, "Export")
    at(rem, 15)
    # Pace to reset lets nothing new start now.
    monkeypatch.setattr(rem.self_work, "_pace_room", lambda free: 0)
    tick(rem)
    assert counted == [] and stored_run(rem, blocked["id"])["state"] == "blocked"
    monkeypatch.undo()
    # A daily allowance cap reached: nothing new starts either.
    monkeypatch.setattr(
        rem.self_work, "_limit_reason", lambda *a, **k: ("daily", "Daily cap reached.")
    )
    tick(rem)
    assert stored_run(rem, blocked["id"])["state"] == "blocked"


def test_a_level_of_effort_with_no_room_holds_the_retry(board, monkeypatch):
    rem, _, _ = board
    blocked = blocked_task(rem, "Export")
    at(rem, 15)
    monkeypatch.setattr(rem.self_work, "_may_start", lambda project: False)
    tick(rem)
    assert stored_run(rem, blocked["id"])["state"] == "blocked"
    assert records(rem) == {}


def test_a_cancelled_or_manual_block_is_never_retried(board):
    rem, _, _ = board
    stopped = blocked_task(rem, "Export", state="cancelled")
    down = blocked_task(
        rem,
        "Import",
        summary_short=f"{turn_failures.PROVIDER_DOWN} scheduled maintenance.",
        repairs_used_up=None,
        review_feedback="",
    )
    at(rem, 15)
    tick(rem)
    assert not any(r.get("follow_up_message") for r in runs_of(rem, "Export"))
    assert stored_run(rem, down["id"])["state"] == "blocked"
    assert stopped["state"] == "cancelled" and records(rem) == {}


def test_due_reads_the_cap_and_cooldown_from_the_rems_records(board):
    rem, _, _ = board
    blocked = blocked_task(rem, "Export")
    usable = {project_of(rem)}
    work = rem.self_work
    assert [r["id"] for r, _, _ in retries.due(work, [], usable, board=True)] == [blocked["id"]]
    key = f"task:{blocked['task_id']}"

    def remember(**record: Any) -> None:
        with rem.store.connect() as db:
            state = work.store.setting(db, "self_work_state")
            state[retries.RECORDS] = {key: record}
            work.store.set_setting(db, "self_work_state", state)

    # Retried a moment ago and blocked the same way: left alone.
    remember(tries=1, at=BASE.isoformat(), blocker=retries.fingerprint(blocked))
    assert retries.due(work, [], usable, board=True) == []
    # Blocked another way, but within the cooldown: left alone until it passes.
    remember(tries=1, at=BASE.isoformat(), blocker="another way")
    at(rem, 60)
    assert retries.due(work, [], usable, board=True) == []
    at(rem, 6 * 60 + 1)
    assert len(retries.due(work, [], usable, board=True)) == 1
    # Both tries used: never again.
    remember(tries=retries.RETRIES, at=BASE.isoformat(), blocker="another way")
    assert retries.due(work, [], usable, board=True) == []


def test_a_left_ticket_is_retried_and_its_move_says_why(board):
    rem, _, _ = board
    current = begin(rem, "Export")
    put_run(
        rem,
        {
            **current,
            "state": "blocked",
            "blocked_phase": "verifying",
            "worker_result": "Implemented it.",
            "summary_short": "The review still has blocking findings.",
            "repair_count": 2,
            "repairs_used_up": "review",
            "review_feedback": FOUND,
            "finished_at": datetime.now(UTC).isoformat(),
        },
    )
    rem.self_work.reconcile()
    assert ticket(rem, "Export")["status"] == "blocked"
    at(rem, 15)
    tick(rem)
    with rem.store.read() as db:
        raw = get_ticket(db, ticket(rem, "Export")["ticket_id"])
    # The usual unblocking left it with the findings; the retry then followed up once.
    assert raw["unblock"]["action"] == "retry"
    assert raw["unblock"]["note"].startswith("Retry 1 of 2 before research")
    assert not raw.get("auto_unblocks")
    assert records(rem)[f"ticket:{raw['id']}"]["tries"] == 1
    run = stored_run(rem, current["id"])
    assert run["thread_id"] == current["thread_id"] and run["state"] != "blocked"
    # Reassigned to another Rem: no longer this Rem's to retry.
    with rem.store.connect() as db:
        raw = get_ticket(db, raw["id"])
        raw["assignee_rem"] = "someone-else"
        put_ticket(db, raw)
    put_run(rem, {**stored_run(rem, current["id"]), "state": "blocked"})
    assert retries.due(rem.self_work, [raw], {project_of(rem)}, board=True) == []


def test_a_retry_whose_follow_up_cant_start_leaves_an_honest_record(board, monkeypatch):
    """Regression: a failed follow-up left "Rem followed up" on the ticket and stranded it."""
    rem, _, _ = board
    current = begin(rem, "Export")
    put_run(
        rem,
        {
            **current,
            "state": "blocked",
            "summary_short": "The review still has blocking findings.",
            "repairs_used_up": "review",
            "review_feedback": FOUND,
            "finished_at": datetime.now(UTC).isoformat(),
        },
    )
    rem.self_work.reconcile()
    # The usual unblocking already left this block, with a failed check's fingerprint.
    with rem.store.connect() as db:
        raw = get_ticket(db, ticket(rem, "Export")["ticket_id"])
        raw["unblock"] = {"episode": raw["blocked_at"], "action": "leave", "check": "abc123"}
        put_ticket(db, raw)

    def refuse(*args: Any, **how: Any) -> Any:
        raise ValueError("This task was deleted")

    monkeypatch.setattr(rem, "instruct", refuse)
    at(rem, 15)
    tick(rem)
    with rem.store.read() as db:
        raw = get_ticket(db, raw["id"])
    # Left with why, not a note claiming a follow-up, and the check's fingerprint kept.
    assert raw["status"] == "blocked"
    assert raw["unblock"]["action"] == "leave"
    assert raw["unblock"]["episode"] == raw["blocked_at"]
    assert raw["unblock"]["check"] == "abc123"
    assert "couldn't start: This task was deleted" in raw["unblock"]["note"]
    assert "Still blocked" in [
        e["title"]
        for e in rem.kanban.timeline({"ticket_id": raw["id"], "scope": "rem"})["comments"]
    ]
    assert stored_run(rem, current["id"])["state"] == "blocked"
    shown = report(rem)
    assert not any("Retry 1 of 2" in w["summary"] for w in shown["work_done"])
    assert not any("retried" in n["text"] for n in shown["notes"])
    # It counts as a try, so it waits out the cooldown instead of failing on every start.
    kept = records(rem)[f"ticket:{raw['id']}"]
    assert kept["tries"] == 1 and "This task was deleted" in kept["failed"]
    usable = {project_of(rem)}
    assert retries.due(rem.self_work, [raw], usable, board=True) == []
    at(rem, 15 + 6 * 60 + 1)
    assert len(retries.due(rem.self_work, [raw], usable, board=True)) == 1


def test_a_successful_retry_keeps_the_failed_checks_fingerprint(board):
    rem, _, _ = board
    current = begin(rem, "Export")
    put_run(
        rem,
        {
            **current,
            "state": "blocked",
            "summary_short": "The review still has blocking findings.",
            "repairs_used_up": "review",
            "review_feedback": FOUND,
            "finished_at": datetime.now(UTC).isoformat(),
        },
    )
    rem.self_work.reconcile()
    with rem.store.connect() as db:
        raw = get_ticket(db, ticket(rem, "Export")["ticket_id"])
        raw["unblock"] = {"episode": raw["blocked_at"], "action": "leave", "check": "abc123"}
        put_ticket(db, raw)
    at(rem, 15)
    tick(rem)
    with rem.store.read() as db:
        raw = get_ticket(db, raw["id"])
    assert raw["unblock"]["action"] == "retry" and raw["unblock"]["check"] == "abc123"


def test_records_keep_only_the_newest(board):
    rem, _, _ = board
    blocked = blocked_task(rem, "Export")
    with rem.store.connect() as db:
        state = rem.self_work.store.setting(db, "self_work_state")
        state[retries.RECORDS] = {f"task:old-{n}": {"tries": 1} for n in range(retries.KEEP)}
        rem.self_work.store.set_setting(db, "self_work_state", state)
    at(rem, 15)
    tick(rem)
    kept = records(rem)
    assert len(kept) == retries.KEEP
    # The oldest try went to make room for the newest.
    assert kept[f"task:{blocked['task_id']}"]["tries"] == 1 and "task:old-0" not in kept


# Only blocks from the last 24 hours ----------------------------------------------------------

# Self-work's clock in these tests: 15 minutes after BASE (``at(rem, 15)``).
CLOCK = BASE + timedelta(minutes=15)


def task_of(rem: Any, run: dict[str, Any]) -> dict[str, Any] | None:
    with rem.store.read() as db:
        found: dict[str, Any] | None = rem.self_work._task(db, run["task_id"])
    return found


def test_a_task_blocked_over_24_hours_ago_is_left_alone_before_research(
    board, counted, monkeypatch
):
    rem, _, _ = board
    set_options(rem, max_threads=3)
    monkeypatch.setattr(rem.self_work, "_begin_retro", lambda *a, **k: False)
    old = blocked_task(
        rem, "Export", finished_at=(CLOCK - timedelta(hours=24, minutes=1)).isoformat()
    )
    recent = blocked_task(
        rem, "Import", finished_at=(CLOCK - timedelta(hours=23, minutes=59)).isoformat()
    )
    at(rem, 15)
    tick(rem)
    assert counted and counted[0] > 0
    # The block from just inside the last 24 hours got its follow-up.
    assert stored_run(rem, recent["id"]).get("follow_up_message")
    # The older one is left exactly as it was: not retried, deleted or cancelled.
    left = stored_run(rem, old["id"])
    assert left["state"] == "blocked" and not left.get("follow_up_message")
    assert left["epoch"] == old["epoch"] and left["finished_at"] == old["finished_at"]
    task = task_of(rem, old)
    assert task is not None and task.get("state") == "enabled" and not task.get("deleted_at")
    assert set(records(rem)) == {f"task:{recent['task_id']}"}


def blocked_ticket_run(rem: Any, title: str, finished: datetime) -> dict[str, Any]:
    """A ticket whose run failed at ``finished``, left Blocked for the usual unblocking."""
    current = begin(rem, title)
    run = {
        **current,
        "state": "blocked",
        "summary_short": "Task failed: the build broke.",
        "finished_at": finished.isoformat(),
    }
    put_run(rem, run)
    return run


def test_the_usual_unblocking_leaves_a_ticket_blocked_over_24_hours_ago_alone(board):
    rem, _, _ = board
    set_options(rem, max_threads=3)
    old = blocked_ticket_run(rem, "Old", CLOCK - timedelta(hours=24, minutes=1))
    recent = blocked_ticket_run(rem, "Recent", CLOCK - timedelta(hours=23, minutes=59))
    rem.self_work.reconcile()
    assert ticket(rem, "Old")["status"] == ticket(rem, "Recent")["status"] == "blocked"
    before = rem.kanban.timeline({"ticket_id": ticket(rem, "Old")["ticket_id"], "scope": "rem"})
    at(rem, 15)
    tick(rem)
    with rem.store.read() as db:
        kept = get_ticket(db, ticket(rem, "Old")["ticket_id"])
        picked = get_ticket(db, ticket(rem, "Recent")["ticket_id"])
    # The recent block was picked back up in its thread.
    assert picked["unblock"]["action"] == "follow_up" and int(picked["auto_unblocks"]) == 1
    assert stored_run(rem, recent["id"]).get("follow_up_message")
    # The old one: still Blocked, nothing recorded, no comment, its run untouched.
    assert kept["status"] == "blocked" and not kept.get("unblock")
    assert not kept.get("auto_unblocks")
    after = rem.kanban.timeline({"ticket_id": kept["id"], "scope": "rem"})
    assert after["comments"] == before["comments"]
    left = stored_run(rem, old["id"])
    assert left["state"] == "blocked" and not left.get("follow_up_message")
    assert f"ticket:{kept['id']}" not in records(rem)


# The "Retry blocked tasks" switch ------------------------------------------------------------


def test_retry_blocked_tasks_is_on_by_default_and_saves(board):
    """The user: retrying blocked tasks is a self-work setting, on unless they turn it off."""
    rem, _, _ = board
    # An install that saved self-work settings before this switch existed has it on.
    with rem.store.connect() as db:
        saved = rem.store.setting(db, "self_work")
        saved.pop("retry_blocked", None)
        rem.store.set_setting(db, "self_work", {**saved, "max_threads": 3})
    assert rem.self_work.view()["settings"]["retry_blocked"] is True
    set_options(rem, retry_blocked=False)
    assert rem.self_work.view()["settings"]["retry_blocked"] is False
    with rem.store.read() as db:
        assert rem.store.setting(db, "self_work")["retry_blocked"] is False
    # Only on or off.
    revision = rem.self_work.view()["settings"]["revision"]
    with pytest.raises(ValueError, match="Expected on or off"):
        rem.self_work.update_settings({"retry_blocked": 1, "expected_revision": revision})
    set_options(rem, retry_blocked=True)
    assert rem.self_work.view()["settings"]["retry_blocked"] is True


def test_with_retry_blocked_tasks_off_nothing_blocked_is_retried(board, counted, monkeypatch):
    """Off: neither the retry before research nor the usual unblocking touches a block, even
    one from the last 24 hours."""
    rem, _, _ = board
    set_options(rem, max_threads=3, retry_blocked=False)
    monkeypatch.setattr(rem.self_work, "_begin_retro", lambda *a, **k: False)
    task = blocked_task(rem, "Export", finished_at=(CLOCK - timedelta(hours=1)).isoformat())
    on_ticket = blocked_ticket_run(rem, "Recent", CLOCK - timedelta(hours=1))
    rem.self_work.reconcile()
    before = rem.kanban.timeline({"ticket_id": ticket(rem, "Recent")["ticket_id"], "scope": "rem"})
    at(rem, 15)
    tick(rem)
    # The check before research never ran; research still started with the free threads.
    assert counted == []
    assert research_titles(rem)
    for run in (task, on_ticket):
        left = stored_run(rem, run["id"])
        assert left["state"] == "blocked" and not left.get("follow_up_message")
        assert left["epoch"] == run["epoch"] and left["finished_at"] == run["finished_at"]
    with rem.store.read() as db:
        kept = get_ticket(db, ticket(rem, "Recent")["ticket_id"])
    assert kept["status"] == "blocked" and not kept.get("unblock")
    assert not kept.get("auto_unblocks")
    after = rem.kanban.timeline({"ticket_id": kept["id"], "scope": "rem"})
    assert after["comments"] == before["comments"]
    assert records(rem) == {}
    # With the switch on (the default), the same blocks are picked back up: see
    # test_a_task_blocked_over_24_hours_ago_is_left_alone_before_research and
    # test_the_usual_unblocking_leaves_a_ticket_blocked_over_24_hours_ago_alone.
