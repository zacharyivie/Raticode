"""The self-work report's numbers: computed from run, ledger and git records, never prose."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from gofer.core.usage_ledger import record_invocation, usage_db
from gofer.devices.desktop_control import DesktopControl
from gofer.ui import rem_self_work_stats as stats
from gofer.ui import rem_self_work_windows as windows
from gofer.ui.rem_home import RemHome
from gofer.ui.rem_home_landing import landed_commits
from tests.helpers.git import git
from tests.unit.test_rem_home import home as home

START = datetime(2026, 12, 1, 9, tzinfo=UTC)
END = START + timedelta(hours=26, minutes=30)


def at(minutes: float) -> str:
    return (START + timedelta(minutes=minutes)).isoformat()


def run(identity: str, state: str, **fields: Any) -> dict[str, Any]:
    return {
        "id": identity,
        "task_id": f"task-{identity}",
        "occurrence": identity,
        "state": state,
        "recipe": {"title": f"Task {identity}", "project_dir": "/work/alpha"},
        "self_work": {"kind": "ticket"},
        "created_at": at(10),
        **fields,
    }


def spend(home: RemHome, identity: str, run_id: str, when: datetime, **tokens: int) -> None:
    record_invocation(
        invocation_id=identity,
        provider="claude_code",
        metadata=tokens,
        data_dir=home.data_dir,
        run_id=run_id,
    )
    with usage_db(home.data_dir, write=True) as db:
        db.execute(
            "UPDATE usage_invocations SET observed_at=? WHERE id=?",
            (when.isoformat(), identity),
        )


def build(home: RemHome, *records: dict[str, Any]) -> dict[str, Any]:
    with home.store.connect() as db:
        for record in records:
            home.store.put(db, "runs", record)
        return windows.build_report(
            db,
            {"id": "p", "started_at": START.isoformat(), "from_seq": 0},
            END,
            "UTC",
            home.data_dir,
        )


def shown(report: dict[str, Any]) -> dict[str, str]:
    return {row["key"]: row["value"] for row in stats.rows(report, "you turned it off")}


def test_a_period_with_no_tasks_shows_zeroes_and_no_success_rate(home: RemHome):
    report = build(home)
    numbers = report["stats"]
    assert numbers["tasks"] == dict.fromkeys(("started", *stats.TASK_OUTCOMES), 0)
    assert numbers["success_percent"] is None and numbers["commits_landed"] == 0
    assert numbers["tokens"]["reported"] is False and numbers["projects"] == []
    rows = shown(report)
    assert rows["ran_for"] == "1 day 2 hours"
    assert rows["ended"] == "You turned it off"
    assert rows["success"] == "No task ended"
    assert rows["commits"] == "0" and rows["tokens"] == "None recorded"
    assert rows["thread_time"] == "0 minutes" and rows["tickets_completed"] == "0"
    # Counts that only matter when they happened stay out.
    assert "paused" not in rows and "tickets_created" not in rows


def test_the_report_counts_outcomes_commits_tokens_and_projects_from_records(home: RemHome):
    worked = [{"ticket_id": "t1", "key": "REM-1", "role": "worked"}]
    landed = {"landing_branch": "dev", "tip": "b", "onto": "a", "at": at(50), "commits": 3}
    report = build(
        home,
        run("done", "succeeded", finished_at=at(70), tickets=worked, landed=landed),
        # Landed before commit counts were kept: counted as a landing, its commits unknown.
        run(
            "old",
            "succeeded",
            finished_at=at(80),
            tickets=[{"ticket_id": "t2", "key": "REM-2", "role": "created"}],
            landed={"landing_branch": "dev", "at": at(75)},
        ),
        run("stuck", "blocked", finished_at=at(40)),
        run("broke", "failed", finished_at=at(40)),
        run("halted", "cancelled", finished_at=at(40)),
        # Still running: no outcome yet, so it counts neither for nor against the rate.
        run(
            "busy",
            "executing",
            created_at=at(60),
            recipe={"title": "Busy", "project_dir": "/work/beta"},
        ),
        # Landed after the period ended: still running at its end, and its commits wait.
        run(
            "late",
            "succeeded",
            finished_at=(END + timedelta(minutes=5)).isoformat(),
            landed={
                "landing_branch": "dev",
                "at": (END + timedelta(minutes=5)).isoformat(),
                "commits": 9,
            },
        ),
        # Another Rem's work, and a run the user started, are in other reports.
        run("theirs", "succeeded", finished_at=at(30), rem_id="ham"),
        run(
            "mine", "succeeded", finished_at=at(30), self_work={"kind": "ticket", "origin": "user"}
        ),
    )
    spend(home, "c1", "done", START + timedelta(minutes=20), input_tokens=1000, output_tokens=200)
    spend(home, "c2", "busy", START + timedelta(minutes=90), input_tokens=50, output_tokens=5)
    spend(home, "c3", "done", START - timedelta(minutes=5), input_tokens=7000, output_tokens=7)
    spend(home, "c4", "late", END + timedelta(minutes=1), input_tokens=7000, output_tokens=7)
    spend(home, "c5", "broke", START + timedelta(minutes=30))
    with home.store.read() as db:
        report = windows.build_report(
            db,
            {"id": "p", "started_at": START.isoformat(), "from_seq": 0},
            END,
            "UTC",
            home.data_dir,
        )
    numbers = report["stats"]
    assert numbers["tasks"] == {
        "started": 7,
        "finished": 2,
        "blocked": 1,
        "failed": 1,
        "stopped": 1,
        "paused": 0,
        "running": 2,
    }
    assert numbers["ended_tasks"] == 5 and numbers["success_percent"] == 40
    assert (numbers["commits_landed"], numbers["landed_tasks"], numbers["landed_unrecorded"]) == (
        3,
        2,
        1,
    )
    # Only calls inside the period count; the call with no usage reported is named.
    assert numbers["tokens"] == {
        "input": 1050,
        "output": 205,
        "total": 1255,
        "calls": 3,
        "unknown_calls": 1,
        "reported": True,
    }
    # Only a worked ticket of a finished task is completed.
    assert numbers["tickets_completed"] == 1
    projects = {p["name"]: p for p in numbers["projects"]}
    assert projects["alpha"]["tasks"] == 6 and projects["alpha"]["commits"] == 3
    assert projects["alpha"]["total_tokens"] == 1200
    assert projects["beta"]["total_tokens"] == 55
    # Busy held a thread from minute 60 to the period's end.
    assert projects["beta"]["thread_minutes"] == round((END - START).total_seconds() / 60) - 60
    rows = shown(report)
    assert rows["success"] == "40% (2 of 5)"
    assert rows["commits"] == "3 from 2 tasks (1 task without a recorded count)"
    assert rows["tokens"] == "1,255 (1,050 input, 205 output); 1 call not fully reported"
    assert rows["running"] == "2" and rows["failed"] == "1" and rows["stopped"] == "1"
    # The rows come in one fixed order, projects last.
    keys = [row["key"] for row in stats.rows(report, "you turned it off")]
    assert keys[:15] == [
        "ran_for",
        "ended",
        "started",
        "finished",
        "blocked",
        "failed",
        "stopped",
        "running",
        "success",
        "commits",
        "tokens",
        "tokens_by_account",
        "thread_time",
        "tickets_completed",
        "tickets_moved",
    ]
    assert keys[15] == "project:/work/alpha"
    # Each account the tokens were spent on, named by provider: here Claude Code's default.
    assert rows["tokens_by_account"] == "Claude Code 1,255"
    # Building it again later gives the same numbers.
    again = build(home)
    assert again["stats"] == numbers


def test_a_period_with_finished_work_and_no_commits_says_zero(home: RemHome):
    report = build(home, run("done", "succeeded", finished_at=at(30)))
    assert report["stats"]["commits_landed"] == report["stats"]["landed_tasks"] == 0
    rows = shown(report)
    assert rows["commits"] == "0" and rows["success"] == "100% (1 of 1)"


def test_the_report_text_is_numbers_only_and_leaves_card_rows_out(home: RemHome):
    report = build(
        home,
        run("done", "succeeded", finished_at=at(30), finish_recap="Rewrote the parser."),
    )
    report["verified_work"] = {"accepted": 4, "first_pass": 3, "line": "3 of 4 tickets"}
    report["allowance"] = {"value": "13% of the Claude Code weekly allowance"}
    text = windows.report_text(report, END, "user")
    lines = text.splitlines()
    assert lines[0].startswith("**Self-work report**: ")
    assert all(line.startswith("- ") or line == "By project:" for line in lines[1:])
    assert "Rewrote the parser" not in text and "Task done" not in text
    assert "- Allowance used today: 13% of the Claude Code weekly allowance" in lines
    # The review numbers show on the card only, never in what Rem reads back.
    assert "Passed review" not in text
    card = windows.card(report, END, "user")
    verified = next(row for row in card["rows"] if row["key"] == "verified")
    assert verified["value"] == "3 of 4 tickets (75%)" and verified["card"] is True


def test_long_report_keeps_the_oldest_failure_and_the_newest_29_other_tasks(home: RemHome):
    report = build(
        home,
        run("old", "failed", created_at=at(-1), finished_at=at(1), thread_id="worker"),
        *(run(str(i), "succeeded", created_at=at(i), finished_at=at(i + 1)) for i in range(30)),
    )
    items = report["items"]
    assert [item["run_id"] for item in items] == ["old", *map(str, range(29, 0, -1))]
    assert items[0]["task_id"] == "task-old" and items[0]["thread_id"] == "worker"
    counts = report["counts"]
    assert counts["tasks_total"] == 31 and counts["attention_omitted"] == 0
    assert counts["started"] == 30 and counts["finished"] == 30 and counts["failed"] == 1
    assert shown(report)["success"] == "97% (30 of 31)"


def test_long_report_counts_omitted_failures_and_blocks_on_desktop_and_phone(home: RemHome):
    report = build(
        home,
        *(run(str(i), "failed" if i % 2 else "blocked", created_at=at(i)) for i in range(33)),
        run("newest", "succeeded", created_at=at(34)),
    )
    sent = DesktopControl._rem_message({"kind": "self_work_report", "self_work_report": report})[
        "self_work_report"
    ]
    for view in (report, sent):
        assert [item["run_id"] for item in view["items"]] == list(map(str, range(32, 2, -1)))
        assert view["counts"]["tasks_total"] == 34
        assert view["counts"]["attention_omitted"] == 3
        assert view["counts"]["blocked"] == 17 and view["counts"]["failed"] == 16


@pytest.mark.parametrize("size", [0, 1, 29, 30])
def test_short_reports_keep_every_task_in_order(home: RemHome, size: int):
    report = build(
        home,
        *(run(str(i), "blocked" if i % 2 else "succeeded", created_at=at(i)) for i in range(size)),
    )
    assert [item["run_id"] for item in report["items"]] == list(map(str, range(size)))
    assert report["counts"]["tasks_total"] == size
    assert report["counts"]["attention_omitted"] == 0


def test_the_phone_gets_the_report_rows_as_the_desktop_shows_them(home: RemHome):
    report = build(home, run("done", "succeeded", finished_at=at(30)))
    card = windows.card(report, END, "user")
    item = DesktopControl._rem_message(
        {
            "id": "r",
            "role": "assistant",
            "body": "Report",
            "kind": "self_work_report",
            "self_work_report": {**report, "ended_by": "user", **card},
        }
    )
    sent = item["self_work_report"]
    assert sent["headline"] == card["headline"]
    assert [(r["label"], r["value"]) for r in sent["rows"]] == [
        (r["label"], r["value"]) for r in card["rows"]
    ]
    assert all("summary" not in entry for entry in sent["items"])


@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        (0, "0 minutes"),
        (45, "under a minute"),
        (60, "1 minute"),
        (37 * 60 + 59, "37 minutes"),
        (2 * 3600 + 5 * 60, "2 hours 5 minutes"),
        (3 * 3600, "3 hours"),
        (86400 + 3600, "1 day 1 hour"),
        (10 * 86400, "1 week 3 days"),
        (21 * 86400 + 7200, "3 weeks"),
    ],
)
def test_durations_read_in_their_two_largest_units(seconds: int, text: str):
    assert stats.duration_text(seconds) == text


def test_landing_counts_the_commits_it_brought(tmp_path: Path):
    project = tmp_path / "repo"
    project.mkdir()
    git(project, "init", "-q", "-b", "dev")
    (project / "a.txt").write_text("a\n")
    git(project, "add", "-A")
    git(project, "commit", "-qm", "init")
    base = git(project, "rev-parse", "HEAD")
    git(project, "checkout", "-qb", "work")
    for name in ("b", "c"):
        (project / f"{name}.txt").write_text(f"{name}\n")
        git(project, "add", "-A")
        git(project, "commit", "-qm", name)
    tip = git(project, "rev-parse", "HEAD")
    worktree = {"repository": str(project), "base": base, "branch": "work"}
    # A fast-forward from dev's tip brings the branch's two commits.
    assert landed_commits(worktree, tip, base) == 2
    # Already in dev (a worker landed it): its commits since the worktree's base.
    assert landed_commits(worktree, tip, tip) == 2
    assert landed_commits({**worktree, "base": ""}, tip, tip) is None


def test_a_worker_landing_after_a_rebase_counts_only_its_own_commits(tmp_path: Path):
    project = tmp_path / "repo"
    project.mkdir()
    git(project, "init", "-q", "-b", "dev")
    git(project, "config", "core.logAllRefUpdates", "true")

    def commit(name: str) -> None:
        (project / f"{name}.txt").write_text(f"{name}\n")
        git(project, "add", "-A")
        git(project, "commit", "-qm", name)

    commit("init")
    base = git(project, "rev-parse", "HEAD")
    git(project, "checkout", "-qb", "work")
    commit("mine-1")
    commit("mine-2")
    # Other work lands on dev meanwhile: two commits.
    git(project, "checkout", "-q", "dev")
    commit("other-1")
    commit("other-2")
    # The worker rebases onto the newer dev and fast-forwards dev itself.
    git(project, "checkout", "-q", "work")
    git(project, "rebase", "-q", "dev")
    tip = git(project, "rev-parse", "HEAD")
    git(project, "checkout", "-q", "dev")
    git(project, "merge", "-q", "--ff-only", "work")
    # Then dev moves on again before Raticode looks.
    commit("later")
    onto = git(project, "rev-parse", "HEAD")
    worktree = {"repository": str(project), "base": base, "branch": "work", "lands": "dev"}
    # base..tip would say 4; only the branch's own two commits landed.
    assert git(project, "rev-list", "--count", f"{base}..{tip}") == "4"
    assert landed_commits(worktree, tip, onto) == 2
    assert landed_commits(worktree, tip, tip) == 2
