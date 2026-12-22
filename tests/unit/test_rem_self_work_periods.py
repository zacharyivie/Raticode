"""Self-work periods called directly: starting and ending them, stopping, and chat reports.

Fake providers and isolated data only (the ``home`` fixture from test_rem_home). The fuller
paths through chat, settings and windows are in test_rem_self_work_windows and
test_self_work_stop.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from gofer.ui import rem_self_work_periods as periods
from gofer.ui import rem_self_work_stop as stops
from gofer.ui import rem_self_work_windows as windows
from gofer.ui.rem_home import RemHome
from gofer.ui.rem_kanban import stored_settings
from tests.unit.test_rem_home import home as home
from tests.unit.test_rem_self_work_windows import reports
from tests.unit.test_self_work_report_stats import run

CLOCK = datetime(2026, 11, 9, 12, tzinfo=UTC)


@pytest.fixture(autouse=True)
def user_zone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(windows, "default_zone", lambda: "America/New_York")


def turn(home: RemHome, enabled: bool) -> None:
    with home.store.connect() as db:
        settings = stored_settings(db, home.store)
        settings["enabled"] = enabled
        settings["revision"] += 1
        home.store.set_setting(db, "self_work", settings)


def messages(home: RemHome, identity: str) -> list[dict[str, Any]]:
    return [m for m in home.store.conversation()["messages"] if m.get("id") == identity]


def ask(home: RemHome, clock: datetime) -> dict[str, Any]:
    work = home.self_work
    work.clock = lambda: clock
    before = len(reports(home))
    with home.store.connect() as db:
        reply = work.apply_chat(db, "report")
        assert "Here's what self-work did" in reply
        periods.post_after_reply(work, db)
    (posted,) = reports(home)[before:]
    return posted


def test_a_period_starts_while_self_work_is_on_and_ends_when_it_goes_off(home):
    work = home.self_work
    with home.store.connect() as db:
        periods.advance_in(work, db, CLOCK)
        period = windows.current_period(db)
    assert period is not None and period["started_at"] == CLOCK.isoformat()
    # Still on: nothing would end it, so no report is read ahead.
    assert periods.report_ahead(work, CLOCK) is None
    # Turning it off ends it, so the report is read ahead for that period.
    built = periods.report_ahead(work, CLOCK, ending=True)
    assert built is not None and built[0] == period["id"]
    turn(home, False)
    later = CLOCK + timedelta(minutes=5)
    with home.store.connect() as db:
        # A period that did nothing ends without a chat report.
        assert periods.sync_period(work, db, later, "user", built=built) is False
        assert windows.current_period(db) is None
        assert windows.read(db)["last_period"]["ended_by"] == "user"
    assert reports(home) == []


def test_requested_report_keeps_the_finished_periods_facts_next_day(home, monkeypatch):
    work = home.self_work
    end = CLOCK + timedelta(hours=1)
    latest = CLOCK + timedelta(hours=2)
    allowance = {"value": "3% of the Codex weekly allowance", "accounts": [{"used_percent": 3}]}
    monkeypatch.setattr(work, "_daily_stat", lambda db, clock: allowance)
    with home.store.connect() as db:
        periods.advance_in(work, db, CLOCK)
        stops.write(db, {"condition": "Beta is done", "no_later_than": latest.isoformat()})
        home.store.put(db, "runs", run("Beta", "succeeded", created_at=CLOCK.isoformat()))
        assert periods.stop_now(work, db, end, stops.ENDED_BY_CONDITION, "Beta passed review.")
        assert periods.sync_period(work, db, end, stops.ENDED_BY_CONDITION)
    (original,) = reports(home)
    first = original["self_work_report"]
    assert "Allowance used today: 3%" in original["body"]
    assert first["counts"]["finished"] == 1 and first["stop"]["met"]

    # A late run record and a different day's allowance would change a fresh count.
    with home.store.connect() as db:
        home.store.put(db, "runs", run("late", "failed", created_at=CLOCK.isoformat()))
    monkeypatch.setattr(work, "_daily_stat", lambda db, clock: {"value": "17%"})
    monkeypatch.setattr(windows, "default_zone", lambda: "UTC")
    again = ask(home, end + timedelta(days=1))
    report = again["self_work_report"]
    assert again["id"] != original["id"]
    for key in ("allowance", "stop", "counts", "stats", "items", "verified_work", "ended_by"):
        assert report[key] == first[key]
    assert "7:00 AM Mon 9 Nov" in report["headline"]
    assert "today" not in again["body"]
    assert "Allowance used on Mon 9 Nov: 3%" in again["body"]
    rows = {row["key"]: row["value"] for row in report["rows"]}
    assert rows["stop_condition"] == "Met: “Beta is done”"
    assert rows["latest_stop"] == "9:00 AM Mon 9 Nov (America/New_York)"
    assert rows["latest_stop"] in again["body"]
    assert rows["finished"] == "1" and rows["failed"] == "0"


def test_an_older_report_without_stats_keeps_the_met_condition_even_with_no_tasks(home):
    turn(home, False)
    last = {
        "id": "old",
        "message_id": "self-work-period-old",
        "started_at": CLOCK.isoformat(),
        "ended_at": (CLOCK + timedelta(hours=1)).isoformat(),
        "ended_by": stops.ENDED_BY_CONDITION,
    }
    stop = {"condition": "The board is empty", "met": True}
    with home.store.connect() as db:
        windows.write(db, {"last_period": last})
        home.store.message(
            db,
            "Stopped today.",
            identity=last["message_id"],
            kind="self_work_report",
            self_work_report={"period_id": last["id"], "stop": stop, "items": []},
        )
    again = ask(home, CLOCK + timedelta(days=1))
    assert again["self_work_report"]["stats"]["tasks"]["started"] == 0
    assert "Stop condition: Met: “The board is empty”" in again["body"]


@pytest.mark.parametrize("history", ["late-run", "runs-removed"])
def test_legacy_report_keeps_recorded_tasks_when_run_history_changes(home, history):
    turn(home, False)
    end = CLOCK + timedelta(hours=1)
    last = {
        "id": "old",
        "message_id": "self-work-period-old",
        "started_at": CLOCK.isoformat(),
        "ended_at": end.isoformat(),
        "ended_by": "user",
    }
    # 0.6.1 kept the counts and task list, before reports had a separate stats field.
    saved = {
        "period_id": last["id"],
        "started_at": last["started_at"],
        "ended_at": last["ended_at"],
        "timezone": "UTC",
        "counts": {
            "started": 1,
            "finished": 1,
            "paused": 0,
            "blocked": 0,
            "running": 0,
            "stopped": 0,
            "tickets_created": 1,
            "tickets_moved": 0,
            "proposals": 0,
            "auto_approved": 0,
            "duplicates_merged": 0,
            "off_objective": 0,
        },
        "items": [
            {
                "task_id": "task-Beta",
                "run_id": "Beta",
                "thread_id": "thread-Beta",
                "title": "Original title",
                "kind": "ticket",
                "outcome": "finished",
                "summary": "Done.",
                "objective": "Test reports",
                "tickets": [],
            }
        ],
        "tickets_created": ["REM-1"],
        "verified_work": {"accepted": 1, "first_pass": 1},
    }
    with home.store.connect() as db:
        windows.write(db, {"last_period": last})
        home.store.put(db, "runs", run("Beta", "succeeded", created_at=CLOCK.isoformat()))
        home.store.message(
            db,
            "One task finished today.",
            identity=last["message_id"],
            kind="self_work_report",
            self_work_report=saved,
        )
        if history == "late-run":
            home.store.put(db, "runs", run("late", "succeeded", created_at=CLOCK.isoformat()))
        else:
            db.execute("DELETE FROM runs")

    again = ask(home, end + timedelta(days=1))
    report = again["self_work_report"]
    for key, value in saved.items():
        assert report[key] == value
    assert "12:00 PM Mon 9 Nov (UTC)" in report["headline"]
    assert report["stats"]["tasks"]["finished"] == report["stats"]["ended_tasks"] == 1
    rows = {row["key"]: row["value"] for row in report["rows"]}
    assert rows["started"] == rows["finished"] == rows["tickets_created"] == "1"
    assert rows["success"] == "100% (1 of 1)" and rows["ran_for"] == "1 hour"
    assert "Tasks blocked or failed: 0" in again["body"]
    assert not rows.keys() & {"failed", "commits", "tokens", "thread_time", "tickets_completed"}
    assert "Tasks completed: 1" in again["body"]
    assert "Passed review first time" not in again["body"]


def test_requests_during_self_work_read_live_tasks_allowance_and_stop(home, monkeypatch):
    work = home.self_work
    with home.store.connect() as db:
        periods.advance_in(work, db, CLOCK)
        home.store.put(db, "runs", run("Beta", "executing", created_at=CLOCK.isoformat()))
    monkeypatch.setattr(work, "_daily_stat", lambda db, clock: {"value": "3%"})
    first = ask(home, CLOCK + timedelta(minutes=5))["self_work_report"]
    assert first["counts"]["running"] == 1 and first["allowance"]["value"] == "3%"
    with home.store.connect() as db:
        home.store.put(db, "runs", run("Beta", "succeeded", created_at=CLOCK.isoformat()))
        stops.write(db, {"condition": "The board is empty"})
    monkeypatch.setattr(work, "_daily_stat", lambda db, clock: {"value": "17%"})
    latest = ask(home, CLOCK + timedelta(minutes=10))["self_work_report"]
    assert latest["period_id"] == first["period_id"] and latest["ended_by"] == "request"
    assert latest["counts"]["finished"] == 1 and latest["allowance"]["value"] == "17%"
    assert latest["stop"]["condition"] == "The board is empty"


def test_last_period_without_a_saved_report_uses_its_original_bounds(home, monkeypatch):
    turn(home, False)
    end = CLOCK + timedelta(hours=1)
    with home.store.connect() as db:
        last = {"id": "old", "started_at": CLOCK.isoformat(), "ended_at": end.isoformat()}
        windows.write(db, {"last_period": last})
        home.store.put(db, "runs", run("Beta", "succeeded", created_at=CLOCK.isoformat()))
        home.store.put(
            db, "runs", run("later", "failed", created_at=(end + timedelta(hours=1)).isoformat())
        )
    monkeypatch.setattr(home.self_work, "_daily_stat", lambda db, clock: {"value": "17%"})
    report = ask(home, end + timedelta(days=1))["self_work_report"]
    assert report["ended_at"] == end.isoformat()
    assert [item["run_id"] for item in report["items"]] == ["Beta"]
    assert "allowance" not in report


def test_a_report_on_request_waits_until_after_the_reply(home):
    work = home.self_work
    with home.store.connect() as db:
        assert (
            periods.report_on_request(work, db, CLOCK)
            == "Self-work hasn't run yet, so there's nothing to report."
        )
    assert work._after_reply == []
    work._after_reply.append(
        {"id": "asked", "body": "What self-work did.", "kind": "self_work_report", "checked": False}
    )
    # A period report is posted only when its period's end was kept in this transaction.
    work._after_reply.append({"id": "lost", "body": "An end rolled back.", "kind": "note"})
    with home.store.connect() as db:
        periods.post_after_reply(work, db)
    assert work._after_reply == []
    (posted,) = messages(home, "asked")
    assert posted["body"] == "What self-work did." and "checked" not in posted
    assert messages(home, "lost") == []


def test_stopping_now_turns_self_work_off_once(home):
    work = home.self_work
    with home.store.connect() as db:
        # No stop condition or latest time is set: there's nothing to stop for.
        assert periods.stop_now(work, db, CLOCK, stops.ENDED_BY_CONDITION) is False
        record = stops.read(db)
        record["condition"] = "the board is empty"
        stops.write(db, record)
        assert periods.stop_now(work, db, CLOCK, stops.ENDED_BY_CONDITION, "It is.") is True
        assert periods.stop_now(work, db, CLOCK, stops.ENDED_BY_CONDITION) is False
        assert stored_settings(db, home.store)["enabled"] is False
        assert stops.read(db)["stopped"]["by"] == stops.ENDED_BY_CONDITION


def test_the_latest_stop_time_ends_the_period_when_windows_advance(home):
    work = home.self_work
    with home.store.connect() as db:
        periods.advance_in(work, db, CLOCK)
        record = stops.read(db)
        record["no_later_than"] = (CLOCK + timedelta(hours=1)).isoformat()
        stops.write(db, record)
    work.clock = lambda: CLOCK + timedelta(hours=2)
    periods.advance_windows(work)
    with home.store.read() as db:
        assert windows.current_period(db) is None
        assert windows.read(db)["last_period"]["ended_by"] == stops.ENDED_BY_FALLBACK
        assert stored_settings(db, home.store)["enabled"] is False
    (original,) = reports(home)
    again = ask(home, CLOCK + timedelta(days=1))["self_work_report"]
    assert again["items"] == [] and again["ended_by"] == stops.ENDED_BY_FALLBACK
    assert again["stop"] == original["self_work_report"]["stop"]
    assert any(row["key"] == "latest_stop" and "Mon 9 Nov" in row["value"] for row in again["rows"])
