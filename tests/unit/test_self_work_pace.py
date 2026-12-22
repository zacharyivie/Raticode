"""Self-work's Pace to reset: new starts follow a line from 0% to the aim before the reset."""

import json
import random
import sqlite3
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from gofer.core import provider_accounts
from gofer.core.usage_ledger import profile_usage_identity, usage_db
from gofer.ui import rem_self_work_pace as pacing
from gofer.ui.rem_kanban import KanbanRefused
from tests.unit.test_rem_kanban import BASE, add, at, set_options, settle, tick, ticket, wait_for
from tests.unit.test_self_work_daily_cap import capped as capped
from tests.unit.test_ticket_usage_and_limits import metered as metered
from tests.unit.test_ticket_usage_and_limits import notes

START = datetime(2026, 11, 19, 5, tzinfo=UTC)
RESET_AT = START + timedelta(days=7)


def weekly(
    percent: float,
    observed: datetime,
    *,
    resets: datetime | None = RESET_AT,
    window_id: str = "seven_day",
    label: str = "Weekly",
    kind: str = pacing.WEEKLY,
    starts: datetime | None = None,
    period: timedelta = pacing.WEEK,
) -> pacing.Window:
    return pacing.Window(window_id, label, kind, percent, observed, resets, starts, period)


def hours(value: float) -> datetime:
    return START + timedelta(hours=value)


# The pace line ----------------------------------------------------------------------------


def test_the_line_runs_from_zero_to_the_aim_before_the_reset():
    finish = RESET_AT - timedelta(hours=3)
    assert pacing.line_at(START, START, finish, 97) == 0
    assert pacing.line_at(START + (finish - START) / 2, START, finish, 97) == pytest.approx(48.5)
    assert pacing.line_at(finish, START, finish, 97) == 97
    # Flat for the last hours, and 0 before the window began.
    assert pacing.line_at(RESET_AT - timedelta(minutes=1), START, finish, 97) == 97
    assert pacing.line_at(START - timedelta(hours=1), START, finish, 97) == 0


def test_on_the_line_the_next_start_is_when_the_line_passes_the_percent_used_now():
    # 82.5 hours in: the line is at 48.5%. On it, nothing new starts.
    clock = hours(82.5)
    found = pacing.plan([weekly(48.5, clock)], {}, 0, clock)
    assert found.state == pacing.AHEAD and found.starts == 0
    assert found.line == pytest.approx(48.5)
    # At 49% the next start is when the line reaches 49%: 49/97 of 165 hours, with no room
    # added for the task that starts then.
    found = pacing.plan([weekly(49, clock)], {}, 0, clock)
    assert found.next_start_at == START + timedelta(hours=165) * (49 / 97)
    # And a moment later, with the line just past 49%, one task starts.
    later = found.next_start_at + timedelta(seconds=1)
    assert pacing.plan([weekly(49, later)], {}, 0, later).starts == 1


def test_behind_the_line_one_task_per_room_runs_at_once():
    clock = hours(82.5)
    found = pacing.plan([weekly(40, clock)], {}, 0, clock)
    # 8.5 points under the line, 1.5 per task: 5 may run at once.
    assert found.state == pacing.ROOM and found.starts == 5
    assert pacing.plan([weekly(40, clock)], {}, 2, clock).starts == 3
    # Half a point under the line still starts one task.
    assert pacing.plan([weekly(48, clock)], {}, 0, clock).starts == 1
    # Running tasks that fill the room hold new work without a time: never the reset.
    busy = pacing.plan([weekly(40, clock)], {}, 5, clock)
    assert busy.state == pacing.BUSY and busy.starts == 0 and busy.next_start_at is None
    key, text = pacing.limit(busy, "Claude Code", UTC, clock) or ("", "")
    assert key == "pace_busy"
    assert text == (
        "Holding new work: Claude Code's weekly allowance is 40% used, 8.5% under its pace "
        "line (48.5%), and the 5 self-work tasks running on it already take that room. More "
        "start as running work finishes or the line rises. Running work finishes normally."
    )
    assert "reset" not in text


# The reported Claude Code week of 9 December: aim 100%, 3 hours before the reset, which is
# Fri 00:00 in the user's zone (UTC-5). Readings from the user's usage store.
CLAUDE_RESET = datetime(2026, 12, 11, 5, tzinfo=UTC)
CLAUDE_FINISH = CLAUDE_RESET - timedelta(hours=3)
CLAUDE_BEGAN = CLAUDE_RESET - pacing.WEEK
EASTERN = timezone(timedelta(hours=-5))


def claude_week(used: float, clock: datetime) -> list[pacing.Window]:
    return [
        weekly(used, clock, resets=CLAUDE_RESET, label="Weekly allowance"),
        weekly(0, clock, resets=CLAUDE_RESET, window_id="seven_day_fable", label="Weekly Fable"),
    ]


@pytest.mark.parametrize(
    ("used", "clock", "running", "message"),
    [
        # 16:30 UTC, 4 tasks running. Before: next start Thu 05:19 (room for 5 tasks added),
        # and the reset with 12 or more running.
        (
            83,
            datetime(2026, 12, 9, 16, 30, tzinfo=UTC),
            4,
            "83% used, 3.3% ahead of its pace line (79.7%). Next start around 16:57, when the "
            "line reaches 83%.",
        ),
        # 18:55 UTC, 10 tasks running. Before: "It starts again after the reset at Fri 00:00",
        # because 85 + 1.5 points for each of 11 tasks passed the 100% aim.
        (
            85,
            datetime(2026, 12, 9, 18, 55, tzinfo=UTC),
            10,
            "85% used, 3.8% ahead of its pace line (81.2%). Next start around 20:15, when the "
            "line reaches 85%.",
        ),
        # 23:16 UTC, nothing running. Before: "Next start around Thu 03:40", 1.5 points later.
        (
            88,
            datetime(2026, 12, 9, 23, 16, tzinfo=UTC),
            0,
            "88% used, 4.2% ahead of its pace line (83.8%). Next start around Thu 01:12, when "
            "the line reaches 88%.",
        ),
    ],
)
def test_the_reported_week_waits_only_for_the_line_to_reach_the_percent_used_now(
    used: float, clock: datetime, running: int, message: str
):
    """Reported 9 December: "83% usage used does not mean you should wait until the reset on
    Friday." The hold and the next start follow only the percent used now, the line and the
    aim: no room is added for running tasks or the next one."""
    found = pacing.plan(claude_week(used, clock), {}, running, clock, target=100)
    assert found.state == pacing.AHEAD and found.held
    # The next start is when the line reaches the percent used now, whatever is running.
    reached = CLAUDE_BEGAN + (CLAUDE_FINISH - CLAUDE_BEGAN) * (used / 100)
    assert found.next_start_at == reached < CLAUDE_RESET - timedelta(hours=20)
    for others in (0, 4, 10, 15):
        again = pacing.plan(claude_week(used, clock), {}, others, clock, target=100)
        assert again.next_start_at == reached
    key, text = pacing.limit(found, "Claude Code", EASTERN, clock) or ("", "")
    assert key == "pace"
    assert text == (
        f"Holding new work: Claude Code's weekly allowance (Weekly allowance) is {message} "
        "Running work finishes normally."
    )
    assert "reset" not in text
    # The status Settings shows says the same.
    view = pacing.view(found, {"allowance_mode": "pace"}, "Claude Code", EASTERN, clock)
    assert view["next_start_at"] == reached.isoformat()
    assert view["message"] == text.removesuffix(pacing.AFTER)
    # Once the line passes the percent, work starts with nothing running.
    after = reached + timedelta(minutes=1)
    assert pacing.plan(claude_week(used, after), {}, 0, after, target=100).starts == 1


def test_the_reported_week_keeps_the_aim_and_waits_for_the_reset_only_at_it():
    clock = datetime(2026, 12, 9, 18, 55, tzinfo=UTC)
    # A 90% aim draws a lower line: 85% is reached at 85/90 of the way to it.
    found = pacing.plan(claude_week(85, clock), {}, 10, clock, target=90)
    assert found.next_start_at == CLAUDE_BEGAN + (CLAUDE_FINISH - CLAUDE_BEGAN) * (85 / 90)
    # At the aim, nothing more starts this week: the reset is the next start, and says why.
    at_aim = pacing.plan(claude_week(90, clock), {}, 0, clock, target=90)
    assert at_aim.held and at_aim.next_start_at is None
    assert (pacing.limit(at_aim, "Claude Code", EASTERN, clock) or ("", ""))[1] == (
        "Holding new work: Claude Code's weekly allowance (Weekly allowance) is 90% used, "
        "which reaches the aim (90%). It starts again after the reset at Fri 00:00. Running "
        "work finishes normally."
    )


def test_ahead_of_the_line_nothing_starts_and_the_sentence_says_when():
    clock = hours(82.5)
    found = pacing.plan([weekly(52, clock)], {}, 0, clock)
    assert found.held and found.state == pacing.AHEAD
    key, text = pacing.limit(found, "Claude Code", UTC, clock) or ("", "")
    assert key == "pace"
    assert text.startswith(
        "Holding new work: Claude Code's weekly allowance is 52% used, 3.5% ahead of its pace "
        "line (48.5%). Next start around "
    )
    assert text.endswith("Running work finishes normally.")


def test_a_flapping_reading_doesnt_flicker_between_start_and_hold():
    clock = hours(82.5)
    window = weekly(47, clock)
    # Without history, 47% leaves room for one start.
    assert pacing.plan([window], {}, 0, clock).starts == 1
    # It read 48 and 49 minutes ago in the same window: the highest of the last 30 minutes counts.
    history = {
        "seven_day": [
            {"used_percent": 49.0, "resets_at": RESET_AT.isoformat(), "observed_at": hours(82.2)},
            {"used_percent": 47.0, "resets_at": RESET_AT.isoformat(), "observed_at": hours(82.4)},
        ]
    }
    found = pacing.plan([window], history, 0, clock)
    assert found.used == 49 and found.starts == 0
    # A reading older than 30 minutes no longer counts.
    later = hours(82.2) + timedelta(minutes=31)
    assert pacing.plan([weekly(47, later)], history, 0, later).used == 47


def test_a_reset_mid_history_starts_a_new_line():
    # The week reset an hour ago (a paid reset moved it): last window's 95% doesn't count.
    new_reset = hours(1) + timedelta(days=7)
    clock = hours(1)
    history = {
        "seven_day": [
            {"used_percent": 95.0, "resets_at": START.isoformat(), "observed_at": hours(0.9)},
        ]
    }
    found = pacing.plan([weekly(0, clock, resets=new_reset)], history, 0, clock)
    assert found.used == 0
    # The new line starts at the new window's start, so it is still near 0: one start begins it.
    assert found.state == pacing.NOT_STARTED and found.starts == 1


def test_a_stale_or_missing_reading_starts_nothing():
    clock = hours(50)
    found = pacing.plan([weekly(10, clock - timedelta(minutes=31))], {}, 0, clock)
    assert found.state == pacing.UNKNOWN and found.starts == 0
    key, text = pacing.limit(found, "work", UTC, clock) or ("", "")
    assert key == "pace_unknown" and "needs a reading of work's weekly allowance" in text
    assert "the last one is from 06:29" in text
    found = pacing.plan([], {}, 0, clock)
    assert found.state == pacing.UNKNOWN and found.starts == 0
    assert "there hasn't been one yet" in (pacing.limit(found, "work", UTC, clock) or ("", ""))[1]


def test_a_stale_window_still_holds_at_its_last_reading_beside_a_fresh_one():
    """Nightly audit, 23 November: an overall weekly window at 99% read two hours ago was
    dropped because a fresh per-model window read 1%, and 55 tasks could start. Use only
    rises until the reset, so the old reading is a floor."""
    clock = hours(82.5)
    overall = weekly(99, clock - timedelta(hours=2))
    model = weekly(1, clock, window_id="seven_day_opus", label="Weekly Opus")
    found = pacing.plan([overall, model], {}, 0, clock)
    assert found.starts == 0 and found.window == overall
    assert pacing.limit(found, "Claude Code", UTC, clock) is not None
    # A stale window that was low still leaves room: it binds only at its own floor.
    low = weekly(5, clock - timedelta(hours=2))
    found = pacing.plan([low, model], {}, 0, clock)
    assert found.state == pacing.ROOM and found.window == low
    fresh_only = pacing.plan([model], {}, 0, clock).starts
    assert found.starts is not None and fresh_only is not None
    assert 0 < found.starts <= fresh_only


def test_a_window_with_no_reset_time_stops_starting_at_the_aim():
    """Nightly audit, 23 November: with no reset time a window at 99%, or credits at 100%,
    still let one task at a time start."""
    clock = hours(50)
    for used in (97, 99, 100):
        found = pacing.plan([weekly(used, clock, resets=None)], {}, 0, clock)
        assert found.state == pacing.AHEAD and found.starts == 0, used
        key, text = pacing.limit(found, "work", UTC, clock) or ("", "")
        assert key == "pace" and f"{used}% used" in text
    credits = weekly(100, clock, resets=None, window_id="credits", kind=pacing.CREDITS)
    assert pacing.plan([credits], {}, 0, clock).starts == 0
    # Below the aim it still starts one task at a time.
    assert pacing.plan([weekly(96, clock, resets=None)], {}, 0, clock).starts == 1


def test_a_window_that_hasnt_started_allows_one_start():
    # Codex at 0% with a reset that slides to "now + 7 days" while nobody uses it.
    clock = hours(50)
    sliding = weekly(0, clock, resets=clock + pacing.WEEK, window_id="secondary")
    found = pacing.plan([sliding], {}, 0, clock)
    assert found.state == pacing.NOT_STARTED and found.starts == 1
    # One task already running starts the window: no second one until a reading shows it.
    assert pacing.plan([sliding], {}, 1, clock).starts == 0
    # No reset time at all: one task at a time.
    unknown_reset = weekly(30, clock, resets=None)
    assert pacing.plan([unknown_reset], {}, 0, clock).starts == 1
    assert pacing.plan([unknown_reset], {}, 1, clock).starts == 0


def test_a_credits_period_paces_over_its_own_length():
    # Grok's monthly credits: a 30-day period, half gone.
    start = START
    end = START + timedelta(days=30)
    clock = START + timedelta(days=15)
    credits = weekly(
        30,
        clock,
        resets=end,
        window_id="credits",
        label="Monthly credits",
        kind=pacing.CREDITS,
        starts=start,
        period=timedelta(days=30),
    )
    found = pacing.plan([credits], {}, 0, clock)
    assert found.line == pytest.approx(97 * 15 / (30 - 3 / 24), rel=1e-3)
    assert found.state == pacing.ROOM and found.starts == 12
    assert "home's monthly credits" in pacing.status(found, "home", UTC, clock)
    # A weekly window wins over credits when an account reports both.
    both = pacing.plan([credits, weekly(10, clock, resets=clock + timedelta(days=3))], {}, 0, clock)
    assert both.window is not None and both.window.kind == pacing.WEEKLY


def five_hour(
    percent: float,
    observed: datetime,
    resets: datetime,
    *,
    window_id: str = "five_hour",
    label: str = "Five-hour allowance",
) -> pacing.Window:
    return pacing.Window(
        window_id, label, pacing.FIVE_HOUR, percent, observed, resets, None, pacing.FIVE_HOURS
    )


def saved(percent: float, resets: datetime, observed: datetime) -> dict[str, Any]:
    return {"used_percent": percent, "resets_at": resets.isoformat(), "observed_at": observed}


# The reported Codex account on the $20 plan, 4 December: both windows began at 14:05:30 with
# the user's own work, which used 62% of 5 hours and 10% of the week in half an hour.
CODEX_BEGAN = datetime(2026, 12, 4, 14, 5, 30, tzinfo=UTC)
CODEX_FIVE_RESET = CODEX_BEGAN + timedelta(hours=5)
CODEX_WEEK_RESET = CODEX_BEGAN + timedelta(days=7)
# "38% left, resets in 1h 5m" and "90% left, resets in 6d 20h" on Settings > Usage.
CODEX_CLOCK = CODEX_FIVE_RESET - timedelta(hours=1, minutes=5)


def codex_windows(five: float, week: float, clock: datetime, five_reset: datetime):
    return [
        five_hour(
            five, clock, five_reset, window_id="codex:primary", label="codex · primary · 5-hour"
        ),
        weekly(
            week,
            clock,
            resets=CODEX_WEEK_RESET,
            window_id="codex:secondary",
            label="codex · secondary · 7-day",
        ),
    ]


def test_codex_paces_its_5_hour_and_weekly_windows_together():
    """Reported 4 December: "Codex's weekly allowance is 10% used, 7.7% ahead of its pace line
    (2.3%). Next start around Sat 04:39." The 5-hour window was left out, and a burst at the
    week's start held self-work for 15 hours until a week-long line caught up."""
    clock = CODEX_CLOCK
    assert CODEX_WEEK_RESET - clock > timedelta(days=6, hours=20)
    five, week = codex_windows(62, 10, clock, CODEX_FIVE_RESET)
    found = pacing.plan([five, week], {}, 0, clock)
    # The week binds: this 5-hour window's share of it is 3h 55m of the 165 hours to the aim.
    assert found.held and found.window == week and found.five == five and found.share
    assert found.line == pytest.approx(97 * (3 + 55 / 60) / 165, abs=0.01)
    # Work starts again with the next 5-hour window, not when a week-long line catches up.
    assert found.next_start_at == CODEX_FIVE_RESET
    assert pacing.limit(found, "Codex", UTC, clock) == (
        "pace",
        "Holding new work: Codex's weekly allowance is 10% used, 7.7% ahead of its pace line "
        "for this 5-hour window (2.3%). Next start around 19:05, when the 5-hour limit resets. "
        "Running work finishes normally.",
    )
    # On its own the 5-hour window has room: its line is at 76% and 62% is used.
    alone = pacing.plan([five], {}, 0, clock)
    assert alone.state == pacing.ROOM and alone.line == pytest.approx(97 * 235 / 300)

    # After the 5-hour reset Codex reports 0% with a reset that slides until the next request:
    # one task starts the new 5-hour window, and the sentence names the 5-hour limit.
    after = CODEX_FIVE_RESET + timedelta(minutes=5)
    windows = codex_windows(0, 10, after, after + pacing.FIVE_HOURS)
    found = pacing.plan(windows, {}, 0, after)
    assert found.state == pacing.NOT_STARTED and found.starts == 1
    assert found.window is not None and found.window.kind == pacing.FIVE_HOUR
    assert pacing.status(found, "Codex", UTC, after).startswith("Pacing Codex's 5-hour limit:")
    assert pacing.plan(windows, {}, 1, after).starts == 0

    # Two hours into that window the week's line runs from the 10% used when it began to the
    # aim: what is left of the week, spread evenly over what is left of it.
    began = CODEX_FIVE_RESET + timedelta(minutes=10)
    clock = began + timedelta(hours=2)
    history = {"codex:secondary": [saved(10, CODEX_WEEK_RESET, CODEX_BEGAN + timedelta(hours=2))]}
    windows = codex_windows(20, 11, clock, began + pacing.FIVE_HOURS)
    found = pacing.plan(windows, history, 0, clock)
    finish = CODEX_WEEK_RESET - timedelta(hours=3)
    assert found.window == windows[1]
    assert found.line == pytest.approx(10 + 87 * 2 / ((finish - began) / timedelta(hours=1)))
    # 11% is just under that line (11.07%): one task starts, and a second waits for room.
    assert found.state == pacing.ROOM and found.starts == 1
    assert pacing.plan(windows, history, 1, clock).state == pacing.BUSY


def test_the_week_binds_before_a_5_hour_window_is_used_up():
    """Using up 5-hour window after 5-hour window would run the week out. On its week-long
    line, the week holds new work while the 5-hour window still has room, and work goes on
    when the next 5-hour window begins with its share of what is left."""
    clock = hours(100)
    five = five_hour(60, clock, hours(101))  # began at hour 96; its own line is at 77.6%
    week = weekly(60, clock)
    history = {"seven_day": [saved(56, RESET_AT, hours(95))]}
    found = pacing.plan([five, week], history, 0, clock)
    # The week-long line (58.8%) is above this 5-hour window's share (56 + 41 * 4/69 = 58.4%).
    assert found.line == pytest.approx(97 * 100 / 165)
    assert found.held and found.window == week and found.five == five and not found.share
    assert found.next_start_at == hours(101)
    text = (pacing.limit(found, "Claude Code", UTC, clock) or ("", ""))[1]
    assert text.startswith(
        "Holding new work: Claude Code's weekly allowance is 60% used, 1.2% ahead of its pace "
        "line (58.8%). Next start around 10:00, when the 5-hour limit resets."
    )
    # The 5-hour window alone would let one more start.
    assert pacing.plan([five], {}, 0, clock).starts == 1
    # A 5-hour window's share is above the week-long line after a burst: it paces then.
    burst = pacing.plan(
        [five, weekly(70, clock)], {"seven_day": [saved(69, RESET_AT, hours(95))]}, 0, clock
    )
    assert burst.share and burst.line == pytest.approx(69 + 28 * 4 / 69)


def test_a_5_hour_window_ahead_of_its_own_line_holds_and_is_named():
    """The week has room, but 40% of 5 hours went in its first hour: the rest waits so the
    5-hour limit lasts the whole 5 hours."""
    clock = hours(82.5)
    five = five_hour(40, clock, hours(86.5))
    found = pacing.plan([weekly(30, clock), five], {}, 0, clock)
    assert found.held and found.window == five and found.line == pytest.approx(19.4)
    # The line reaches the 40% used now at 40/97 of 5 hours: 16:33.
    assert found.next_start_at == hours(81.5) + pacing.FIVE_HOURS * (40 / 97)
    key, text = pacing.limit(found, "Claude Code", UTC, clock) or ("", "")
    assert key == "pace"
    assert text.startswith(
        "Holding new work: Claude Code's 5-hour limit is 40% used, 20.6% ahead of its pace "
        "line (19.4%). Next start around 16:33, when the line reaches 40%."
    )
    # Behind its line, it leaves room: 10 points a task.
    calm = five_hour(5, clock, hours(86.5))
    assert pacing.plan([weekly(30, clock), calm], {}, 0, clock).starts == 1
    # An account that reports only a 5-hour window paces on it.
    assert pacing.plan([five], {}, 0, clock).window == five


def test_the_weekly_percent_when_a_5_hour_window_began_is_its_last_saved_reading():
    rows = [
        saved(20, RESET_AT, hours(10)),
        saved(25, RESET_AT, hours(30)),
        saved(80, START, hours(29)),  # last week's window
        saved(31, RESET_AT, hours(41)),
    ]
    week = weekly(31, hours(42))
    assert pacing.weekly_at(week, rows, hours(40)) == 25
    assert pacing.weekly_at(week, rows, hours(5)) is None


def test_the_furthest_ahead_weekly_window_binds():
    clock = hours(82.5)
    overall = weekly(30, clock)
    model = weekly(50, clock, window_id="seven_day_opus", label="Weekly Opus")
    found = pacing.plan([overall, model], {}, 0, clock)
    assert found.window == model and found.starts == 0 and found.several
    assert (
        "weekly allowance (Weekly Opus)"
        in (pacing.limit(found, "Claude Code", UTC, clock) or ("", ""))[1]
    )


def test_metered_api_keys_have_nothing_to_pace():
    found = pacing.plan([], {}, 3, hours(10), provider="anthropic_api")
    assert found.state == pacing.NO_ALLOWANCE and found.starts is None and not found.held
    assert pacing.limit(found, "Anthropic API", UTC, hours(10)) is None


# A simulated week ---------------------------------------------------------------------------


def simulate_week(seed: int, *, threads: int = 4, aim: int = 97) -> dict[str, Any]:
    """One week of self-work paced to the reset, minute by minute.

    Tasks cost 0.5 to 3 points each, reported as they build up over 20 to 120 minutes. The
    user's own work adds a dozen bursts of 1 to 2.5 points, none in the last 6 hours: there the
    3 points the aim leaves are the user's, and nothing self-work does can stop the user spending
    more. The app is closed for 10 hours on the second night: no checks
    and no new starts, though work the user does meanwhile still counts. The provider reports
    whole percents every few minutes, sometimes a point low (flapping), and the planner sees
    only those readings.
    """
    rng = random.Random(seed)
    true_used = 0.0
    tasks: list[list[float]] = []  # [remaining cost, per-minute cost]
    readings: list[dict[str, Any]] = []
    last: pacing.Window | None = None
    next_reading = START
    peak_before_reset = 0.0
    closed = (START + timedelta(hours=40), START + timedelta(hours=50))
    user_bursts = {rng.randrange(0, (7 * 24 - 6) * 60) for _ in range(12)}
    started = 0
    minute = START
    while minute < RESET_AT:
        # Work in flight reports its cost as it builds up.
        for task in tasks:
            spend = min(task[0], task[1])
            task[0] -= spend
            true_used += spend
        tasks = [t for t in tasks if t[0] > 1e-9]
        offset = int((minute - START).total_seconds() // 60)
        if offset in user_bursts:
            true_used += rng.uniform(1.0, 2.5)
        peak_before_reset = max(peak_before_reset, true_used)
        if minute >= next_reading:
            shown = max(0, int(true_used) - (1 if rng.random() < 0.2 else 0))
            last = weekly(float(shown), minute)
            readings.append(
                {
                    "used_percent": float(shown),
                    "resets_at": RESET_AT.isoformat(),
                    "observed_at": minute,
                }
            )
            next_reading = minute + timedelta(minutes=rng.randint(2, 10))
        app_open = not closed[0] <= minute < closed[1]
        if app_open and last is not None:
            recent = [r for r in readings[-20:] if minute - r["observed_at"] <= pacing.PEAK_OVER]
            found = pacing.plan([last], {"seven_day": recent}, len(tasks), minute, target=aim)
            for _ in range(min(found.starts or 0, threads - len(tasks))):
                cost = rng.uniform(0.5, 3.0)
                tasks.append([cost, cost / rng.randint(20, 120)])
                started += 1
        minute += timedelta(minutes=1)
    return {"end": true_used, "peak": peak_before_reset, "started": started}


@pytest.mark.parametrize("seed", range(1, 11))
def test_a_simulated_week_ends_near_the_aim_without_running_out(seed: int):
    result = simulate_week(seed)
    # It never reaches 100% before the reset, and ends within 5 points of the aim.
    assert result["peak"] < 100
    assert 97 - 5 <= result["end"] < 100, result
    assert result["started"] > 20


def simulate_codex_week(
    seed: int,
    *,
    five_per_point: float,
    cost: tuple[float, float],
    burst: float = 10,
    threads: int = 4,
) -> dict[str, Any]:
    """A week on an account with a 5-hour window beside the weekly one, minute by minute.

    Each weekly point is ``five_per_point`` points of a 5-hour window. A 5-hour window begins
    with the first use after its reset, as Codex's does; until then its reading is 0% with a
    reset that slides. The week opens with the user's own burst of ``burst`` weekly points in
    half an hour, as on 4 December (10 points, 62% of that 5-hour window). Readings come every
    2 to 10 minutes, and saved rows feed the planner as ``read_history`` does.
    """
    rng = random.Random(seed)
    week, five = 0.0, 0.0
    five_began: datetime | None = None
    tasks: list[list[float]] = []
    rows: list[dict[str, Any]] = []
    peak_week, peak_five = 0.0, 0.0
    next_reading = START
    last: list[pacing.Window] = []
    minute = START
    while minute < RESET_AT:
        if five_began is not None and minute >= five_began + pacing.FIVE_HOURS:
            five, five_began = 0.0, None
        spend = sum(min(t[0], t[1]) for t in tasks)
        for task in tasks:
            task[0] -= min(task[0], task[1])
        tasks = [t for t in tasks if t[0] > 1e-9]
        if minute < START + timedelta(minutes=30):
            spend += burst / 30
        if spend > 0:
            five_began = five_began or minute
            week += spend
            five += spend * five_per_point
        peak_week, peak_five = max(peak_week, week), max(peak_five, five)
        if minute >= next_reading:
            reset = (five_began or minute) + pacing.FIVE_HOURS
            last = [
                five_hour(float(int(five)), minute, reset),
                weekly(float(int(week)), minute),
            ]
            rows.append(saved(float(int(week)), RESET_AT, minute))
            next_reading = minute + timedelta(minutes=rng.randint(2, 10))
        if last:
            # Over 5 1/2 hours of rows, back to before the 5-hour window began.
            history = {"seven_day": rows[-200:]}
            found = pacing.plan(last, history, len(tasks), minute)
            for _ in range(min(found.starts or 0, threads - len(tasks))):
                spent = rng.uniform(*cost)
                tasks.append([spent, spent / rng.randint(20, 120)])
        minute += timedelta(minutes=1)
    return {"end": week, "peak_week": peak_week, "peak_five": peak_five}


@pytest.mark.parametrize("seed", range(1, 6))
def test_a_simulated_week_with_a_5_hour_window_where_the_week_binds(seed: int):
    # Codex's $20 plan: a full 5-hour window is 16 points of the week, so using up every one
    # would run the week out six times over. The week still ends near the aim.
    result = simulate_codex_week(seed, five_per_point=6.2, cost=(0.5, 1.5))
    assert result["peak_week"] < 100 and result["peak_five"] < 100, result
    assert 97 - 5 <= result["end"] < 100, result


@pytest.mark.parametrize("seed", range(1, 4))
def test_a_simulated_week_with_a_5_hour_window_that_binds(seed: int):
    # A full 5-hour window is 2 points of the week: 5-hour windows bind, each is spread over
    # its 5 hours and never used up, and the week ends well short of the aim. Tasks cost 4 to
    # 10 points of a 5-hour window.
    result = simulate_codex_week(seed, five_per_point=50, cost=(0.08, 0.2), burst=1)
    assert result["peak_five"] < 100, result
    assert 40 <= result["end"] < 80, result


# Settings ---------------------------------------------------------------------------------


def test_settings_saved_before_the_choice_keep_their_daily_cap():
    assert pacing.mode({}) == pacing.OFF
    assert pacing.mode({"daily_allowance_percent": 12}) == pacing.DAILY
    assert pacing.daily_cap({"daily_allowance_percent": 12}) == 12
    assert pacing.daily_cap({"daily_allowance_percent": 12, "allowance_mode": "pace"}) == 0
    assert pacing.aim({}) == 97 and pacing.lead({}) == 3


def test_daily_cap_and_pace_are_one_choice():
    off: dict[str, Any] = {}
    assert pacing.resolve(off, {"allowance_mode": "pace"}) == {
        "allowance_mode": "pace",
        "daily_allowance_percent": 0,
    }
    # Choosing Daily cap keeps a percent, or starts at a seventh of a week.
    assert pacing.resolve(off, {"allowance_mode": "daily"})["daily_allowance_percent"] == 14
    assert (
        pacing.resolve({"daily_allowance_percent": 9}, {"allowance_mode": "daily"})[
            "daily_allowance_percent"
        ]
        == 9
    )
    paced = {"allowance_mode": "pace"}
    with pytest.raises(ValueError, match="can't both be on"):
        pacing.resolve(off, {"allowance_mode": "pace", "daily_allowance_percent": 10})
    with pytest.raises(ValueError, match="can't both be on"):
        pacing.resolve(paced, {"daily_allowance_percent": 10})
    # An older client that only knows the percent still turns the daily cap on and off.
    assert pacing.resolve(off, {"daily_allowance_percent": 10})["allowance_mode"] == "daily"
    daily_on = {"allowance_mode": "daily", "daily_allowance_percent": 10}
    assert pacing.resolve(daily_on, {"daily_allowance_percent": 0})["allowance_mode"] == "off"
    assert pacing.resolve(paced, {"daily_allowance_percent": 0})["allowance_mode"] == "pace"
    for bad in (
        {"pace_aim_percent": 0},
        {"pace_aim_percent": 101},
        {"pace_lead_hours": 25},
        {"allowance_mode": "x"},
    ):
        with pytest.raises(ValueError):
            pacing.resolve(off, bad)


# Reading the store ------------------------------------------------------------------------

STORE_CLOCK = datetime(2026, 12, 10, 12, tzinfo=UTC)
STORE_WEEK_RESET = STORE_CLOCK + timedelta(days=3)


def stored_window(
    window_id: str, percent: float, *, label: str = "", resets: datetime | None = None, **more: Any
) -> dict[str, Any]:
    window: dict[str, Any] = {"id": window_id, "label": label, "unit": "percent", "used": percent}
    if resets is not None:
        window["resets_at"] = resets.isoformat()
    return window | more


def store_limits(
    data: Path,
    windows: list[Any],
    observed: datetime,
    *,
    model: str = "",
    profile: str = "",
    provider: str = "claude_code",
) -> None:
    with usage_db(data, write=True) as db:
        db.execute(
            "INSERT OR REPLACE INTO usage_rate_limits VALUES (?, ?, ?, ?, ?)",
            (provider, profile, model, observed.isoformat(), json.dumps(windows)),
        )


def test_read_windows_keeps_each_windows_newest_reading_from_the_poll_and_the_turns(
    tmp_path: Path,
):
    clock, week_reset = STORE_CLOCK, STORE_WEEK_RESET
    five_reset = clock + timedelta(hours=3)
    # Settings > Usage polled the default sign-in 10 minutes ago.
    poll = {
        "id": "claude_code",
        "provider": "claude_code",
        "status": "available",
        "observed_at": (clock - timedelta(minutes=10)).isoformat(),
        "windows": [
            stored_window("seven_day", 40, label="Weekly", resets=week_reset),
            stored_window("five_hour", 20, label="Five-hour allowance", resets=five_reset),
            stored_window(
                "credits",
                12,
                label="Credits",
                resets=clock + timedelta(days=4),
                starts_at=(clock - timedelta(days=10)).isoformat(),
            ),
            # Not read: a window that isn't a dict, one without an id, one whose reset has
            # passed, and one that is neither weekly, 5-hour nor credits.
            "seven_day",
            {"label": "Weekly", "unit": "percent", "used": 99},
            stored_window("seven_day_opus", 90, label="Weekly Opus", resets=clock),
            stored_window("extra_usage", 50, label="Extra usage"),
        ],
    }
    with usage_db(tmp_path, write=True) as db:
        db.execute(
            "INSERT INTO usage_snapshots VALUES (?, ?, ?)",
            ("claude_code", json.dumps(poll), clock.isoformat()),
        )
    # Turns' rate-limit readings five minutes later: the newest reading wins even when lower,
    # and on a tie the higher percent wins, whichever model's row is read first.
    five_ago = clock - timedelta(minutes=5)
    store_limits(
        tmp_path,
        [
            stored_window("seven_day", 42, label="Weekly", resets=week_reset),
            stored_window("five_hour", 18, label="Five-hour allowance", resets=five_reset),
        ],
        five_ago,
    )
    store_limits(
        tmp_path,
        [stored_window("seven_day", 41, label="Weekly", resets=week_reset)],
        five_ago,
        model="a",
    )
    store_limits(
        tmp_path,
        [stored_window("seven_day", 44, label="Weekly", resets=week_reset)],
        five_ago,
        model="z",
    )
    # A reading 30 seconds after the clock counts; one 2 minutes after it is left out.
    store_limits(
        tmp_path,
        [stored_window("five_hour", 25, label="Five-hour allowance", resets=five_reset)],
        clock + timedelta(seconds=30),
        model="edge",
    )
    store_limits(
        tmp_path,
        [stored_window("seven_day", 99, label="Weekly", resets=week_reset)],
        clock + timedelta(minutes=2),
        model="future",
    )
    # Another account's reading of the same provider.
    other = "work-usage-id"
    store_limits(
        tmp_path,
        [stored_window("seven_day", 70, label="Weekly", resets=week_reset)],
        five_ago,
        profile=other,
    )

    found = {w.id: w for w in pacing.read_windows("claude_code", tmp_path, clock)}
    assert set(found) == {"seven_day", "five_hour", "credits"}
    week, five, credits = found["seven_day"], found["five_hour"], found["credits"]
    assert (week.kind, week.percent, week.observed_at) == (pacing.WEEKLY, 44, five_ago)
    assert (week.resets_at, week.period, week.label) == (week_reset, pacing.WEEK, "Weekly")
    assert (five.kind, five.percent, five.period) == (pacing.FIVE_HOUR, 25, timedelta(hours=5))
    assert five.observed_at == clock + timedelta(seconds=30)
    # The credits window's period is its start to its reset: 14 days.
    assert (credits.kind, credits.percent) == (pacing.CREDITS, 12)
    assert credits.period == timedelta(days=14)
    assert credits.starts_at == clock - timedelta(days=10)
    assert credits.observed_at == clock - timedelta(minutes=10)

    # The other account reads its own rows only, never the default sign-in's poll.
    theirs = pacing.read_windows("claude_code", tmp_path, clock, profile=other)
    assert [(w.id, w.percent) for w in theirs] == [("seven_day", 70)]
    # A minute before the clock the +30 s reading is out of range, so the newest 5-hour reading
    # is the turns' 18% from -5 min, not the poll's higher 20% from -10 min.
    before = {
        w.id: w for w in pacing.read_windows("claude_code", tmp_path, clock - timedelta(minutes=1))
    }
    assert (before["five_hour"].percent, before["five_hour"].observed_at) == (18, five_ago)
    assert before["seven_day"].percent == 44
    # Before the turns' readings, the poll's own are the newest.
    earlier = clock - timedelta(minutes=8)
    found = {w.id: w for w in pacing.read_windows("claude_code", tmp_path, earlier)}
    assert {k: w.percent for k, w in found.items()} == {
        "seven_day": 40,
        "five_hour": 20,
        "credits": 12,
        "seven_day_opus": 90,
    }


def test_read_history_keeps_the_last_reading_before_the_5_hour_span(tmp_path: Path):
    from gofer.core.usage_allowance_history import record_allowance_readings

    clock, reset = STORE_CLOCK, STORE_WEEK_RESET
    with usage_db(tmp_path, write=True) as db:
        for ago, percent in ((9, 60), (7, 62), (3, 70), (1, 75)):
            written = record_allowance_readings(
                db,
                "claude_code",
                "",
                [stored_window("seven_day", percent, label="Weekly", resets=reset)],
                (clock - timedelta(hours=ago)).isoformat(),
            )
            assert written == 1

    history = pacing.read_history("claude_code", tmp_path, clock)
    assert list(history) == ["seven_day"]
    # -7 h is the last reading before the 5 1/2 hours, so it is the percent in force when the
    # current 5-hour window began; -9 h is older than it and left out.
    assert [(row["observed_at"], row["used_percent"]) for row in history["seven_day"]] == [
        ((clock - timedelta(hours=ago)).isoformat(), percent)
        for ago, percent in ((7, 62), (3, 70), (1, 75))
    ]
    assert pacing.read_history("claude_code", tmp_path, clock, profile="work-usage-id") == {}

    # The week's current reading is ahead of this 5-hour window's share, so the week binds,
    # with a line that starts at the 70% saved before the window began two hours ago.
    store_limits(
        tmp_path,
        [
            stored_window("seven_day", 76, label="Weekly", resets=reset),
            stored_window(
                "five_hour", 20, label="Five-hour allowance", resets=clock + timedelta(hours=3)
            ),
        ],
        clock - timedelta(minutes=2),
    )
    found = pacing.plan_account({}, "claude_code", tmp_path, 0, clock)
    assert found.held and found.state == pacing.AHEAD and found.starts == 0
    assert found.window is not None and found.window.id == "seven_day"
    assert found.five is not None and found.five.id == "five_hour" and found.share
    # 70% plus 2 of the 71 hours from the window's start to the aim's finish of the 27% left.
    assert found.line == pytest.approx(70 + 27 * 2 / 71)
    assert found.used == 76


# Self-work --------------------------------------------------------------------------------

# Readings are stored with the test clock (BASE), so the window is placed around it: it began
# 4 days before BASE and resets 3 days after, putting the line at about 56.6% at BASE + 15 min.
TICK_RESET = BASE + timedelta(days=3)


def store_weekly(
    data: Path,
    percent: float,
    minutes: float,
    *,
    profile: str = "",
    provider: str = "codex",
    resets: datetime = TICK_RESET,
) -> None:
    observed = (BASE + timedelta(minutes=minutes)).isoformat()
    window = {
        "id": "secondary",
        "label": "Weekly",
        "unit": "percent",
        "used": percent,
        "resets_at": resets.isoformat(),
    }
    with usage_db(data) as db:
        db.execute(
            "INSERT OR REPLACE INTO usage_rate_limits VALUES (?, ?, ?, ?, ?)",
            (provider, profile, "", observed, json.dumps([window])),
        )


def in_progress(home: Any) -> list[str]:
    return [t["title"] for t in home.kanban.board()["tickets"] if t["status"] == "in_progress"]


def test_self_work_starts_only_what_fits_under_the_line(capped):
    home, fake, data = capped
    fake.hold.clear()
    for title in ("First", "Second", "Third"):
        add(home, title)
    set_options(home, max_threads=3, allowance_mode="pace")
    # 60% is ahead of the 56.6% line: nothing starts, and the report says why once.
    store_weekly(data, 60, 14)
    at(home, 15)
    tick(home)
    assert in_progress(home) == []
    view = home.self_work.view()
    reason = view["state"]["limit_reason"]
    assert reason.startswith("Holding new work: Codex's weekly allowance is 60% used, 3.4% ahead")
    assert reason in notes(home)
    paced = view["state"]["allowance_pace"]
    assert paced["mode"] == "pace" and paced["state"] == "ahead" and paced["starts"] == 0
    assert paced["line_percent"] == pytest.approx(56.6, abs=0.1)
    # 54% leaves room for one task (2.6 points), though three threads are free.
    store_weekly(data, 54, 20)
    at(home, 21)
    tick(home)
    wait_for(lambda: tick(home) or fake.working() == 1)
    at(home, 22)
    tick(home)
    tick(home)
    assert len(in_progress(home)) == 1
    # The running task keeps its room, so the next check starts nothing more.
    assert home.self_work.view()["state"]["allowance_pace"]["starts"] == 0
    # Going ahead of the line never stops work already running.
    store_weekly(data, 70, 23)
    at(home, 24)
    tick(home)
    assert fake.working() == 1 and len(in_progress(home)) == 1
    fake.hold.set()
    settle(home, in_progress(home)[0])
    # Holding again after a release adds no second note.
    assert sum("Holding new work" in n for n in notes(home)) == 1


def test_pacing_never_holds_back_the_users_own_runs(capped):
    home, _, data = capped
    set_options(home, allowance_mode="pace")
    store_weekly(data, 90, 14)
    created = add(home, "Mine")
    at(home, 15)
    tick(home)
    assert ticket(home, "Mine")["status"] == "todo"
    # The user starts it: it runs whatever the pace says.
    home.kanban.move(
        "user", {"ticket_id": created["id"], "expected_revision": 1, "column": "in_progress"}
    )
    assert ticket(home, "Mine")["running"]
    settle(home, "Mine")


def test_without_a_current_reading_pacing_starts_nothing(capped):
    home, _, data = capped
    add(home, "Waiting")
    set_options(home, allowance_mode="pace")
    at(home, 15)
    tick(home)
    assert ticket(home, "Waiting")["status"] == "todo"
    view = home.self_work.view()
    assert (
        "Pace to reset needs a reading of Codex's weekly allowance" in view["state"]["limit_reason"]
    )
    assert view["state"]["allowance_pace"]["state"] == "unknown"
    # A reading comes in, behind the line: work starts.
    store_weekly(data, 20, 15)
    at(home, 16)
    tick(home)
    settle(home, "Waiting")


def test_the_settings_offer_one_choice(capped):
    home, _, _ = capped
    view = home.self_work.view()
    assert view["settings"]["allowance_mode"] == "off"
    assert view["settings"]["pace_aim_percent"] == 97
    assert view["settings"]["pace_lead_hours"] == 3
    assert view["limits"]["pace_aim_percent_min"] == 1
    assert view["limits"]["pace_aim_percent_max"] == 100
    set_options(home, allowance_mode="pace", pace_aim_percent=90, pace_lead_hours=6)
    settings = home.self_work.view()["settings"]
    assert settings["allowance_mode"] == "pace" and settings["daily_allowance_percent"] == 0
    assert settings["pace_aim_percent"] == 90 and settings["pace_lead_hours"] == 6
    with pytest.raises(KanbanRefused, match="can't both be on"):
        set_options(home, daily_allowance_percent=10)
    set_options(home, allowance_mode="daily", daily_allowance_percent=10)
    settings = home.self_work.view()["settings"]
    assert settings["allowance_mode"] == "daily" and settings["daily_allowance_percent"] == 10
    for bad in (0, 101):
        with pytest.raises(KanbanRefused, match="aim from 1 to 100%"):
            set_options(home, pace_aim_percent=bad)


def test_any_aim_from_1_to_100_paces_the_line_and_status(capped):
    """The aim isn't held to 80% or more: giving self-work half the week works."""
    for chosen in (1, 50, 79, 80, 100):
        assert pacing.resolve({}, {"pace_aim_percent": chosen}) == {"pace_aim_percent": chosen}
        assert pacing.aim({"pace_aim_percent": chosen}) == chosen
    # Values saved before stay valid; one that isn't a percent falls back to the default.
    assert pacing.aim({"pace_aim_percent": 85}) == 85
    assert pacing.aim({"pace_aim_percent": 0}) == pacing.aim({"pace_aim_percent": "x"}) == 97
    home, _, data = capped
    add(home, "Half")
    set_options(home, allowance_mode="pace", pace_aim_percent=50)
    # At BASE + 15 min the line to 50% is at about 29.2%, half the 97% line's 56.6%, so 40%
    # used, which is behind a 97% line, is ahead of a 50% one.
    store_weekly(data, 40, 14)
    at(home, 15)
    tick(home)
    assert ticket(home, "Half")["status"] == "todo"
    state = home.self_work.view()["state"]
    paced = state["allowance_pace"]
    assert paced["aim_percent"] == 50 and paced["state"] == "ahead" and paced["starts"] == 0
    assert paced["line_percent"] == pytest.approx(56.6 * 50 / 97, abs=0.1)
    assert "line (29.2%)" in state["limit_reason"]
    assert "line (29.2%)" in paced["message"]
    # Behind the 50% line, work starts.
    store_weekly(data, 20, 15)
    at(home, 16)
    tick(home)
    settle(home, "Half")


@pytest.mark.parametrize("seed", range(1, 4))
def test_a_simulated_week_with_half_the_allowance_ends_near_half(seed: int):
    result = simulate_week(seed, aim=50)
    assert 50 - 5 <= result["end"] < 50 + 5, result


@pytest.fixture
def paced_accounts(capped, monkeypatch: pytest.MonkeyPatch):
    home, fake, data = capped
    for name in ("home", "work"):
        provider_accounts.create_account(name, provider="codex", data_dir=data)
    monkeypatch.setattr(
        provider_accounts,
        "account_status",
        lambda profile, **_: {"state": provider_accounts.SIGNED_IN},
    )
    with home.store.read() as db:
        config = home.store.setting(db, "config")
    home.configure(
        {k: config[k] for k in ("provider", "model", "command_slots", "projects") if k in config}
        | {"provider_accounts": {"codex": "auto"}}
    )
    return home, fake, data


def test_each_account_has_its_own_line_and_choose_by_usage_skips_one_ahead(paced_accounts):
    home, _, data = paced_accounts
    set_options(home, max_threads=1, allowance_mode="pace")
    # "home" has the lower percent, so it would come first, but its week began only half a day
    # ago: 20% is far ahead of its line (about 7%). "work" resets in 3 days and is behind its own.
    later = BASE + timedelta(days=6, hours=12)
    store_weekly(data, 20, 14, profile=profile_usage_identity("home", data), resets=later)
    store_weekly(data, 30, 14, profile=profile_usage_identity("work", data))
    add(home, "Paced")
    at(home, 15)
    tick(home)
    settle(home, "Paced")
    with home.store.read() as db:
        run = home.store.get(db, "runs", ticket(home, "Paced")["run_id"])
    assert run["provider_account"]["name"] == "work"
    assert {"name": "home", "reason": "home is ahead of its pace line"} in run["provider_account"][
        "skipped"
    ]
    # Both ahead: nothing starts, and the reason names both.
    store_weekly(data, 58, 20, profile=profile_usage_identity("work", data))
    add(home, "Nowhere")
    at(home, 21)
    tick(home)
    assert ticket(home, "Nowhere")["status"] == "todo"
    reason = home.self_work.view()["state"]["limit_reason"]
    assert "home is ahead of its pace line" in reason and "work is ahead of its pace line" in reason


def test_a_paused_runs_account_check_fails_safe_when_the_store_cant_be_read(
    paced_accounts, monkeypatch: pytest.MonkeyPatch
):
    home, _, _ = paced_accounts
    run = {"provider_account": {"provider": "codex", "name": "work"}}
    clock = BASE + timedelta(minutes=15)

    def unreadable() -> Any:
        raise sqlite3.OperationalError("database is locked")

    # The settings themselves can't be read: no UnboundLocalError, and the run isn't held,
    # as before Pace to reset.
    monkeypatch.setattr(home.store, "read", unreadable)
    assert home.self_work._account_limited(run, clock) is False
    monkeypatch.undo()
    # The settings say Pace to reset but the account can't be checked: the run waits.
    set_options(home, allowance_mode="pace")

    def broken(*_: Any, **__: Any) -> Any:
        raise sqlite3.OperationalError("usage store is locked")

    from gofer.ui import rem_self_work_accounts

    monkeypatch.setattr(rem_self_work_accounts, "account_limit", broken)
    assert home.self_work._account_limited(run, clock) is True
