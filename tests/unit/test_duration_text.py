"""The one short-duration formatter ("12 min", "7 h 12 min") every Python caller uses."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from gofer.devices import diagnostics
from gofer.devices.workflows import PhoneWorkflows
from gofer.ui.rem_provider_fallbacks import time_left
from gofer.utils.duration_text import format_run_time


@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        (-5, "0 s"),
        (0, "0 s"),
        (45, "45 s"),
        (59.9, "59 s"),
        (60, "1 min"),
        (90, "1 min 30 s"),
        (720, "12 min"),
        (3600, "1 h"),
        (3660, "1 h 1 min"),
        (25920, "7 h 12 min"),
        (25920 + 59, "7 h 12 min"),
        (6 * 3600, "6 h"),
    ],
)
def test_short_durations_read_as_people_say_them(seconds: float, text: str) -> None:
    assert format_run_time(seconds) == text


def test_a_finished_phone_run_drops_a_zero_seconds_part() -> None:
    finished = PhoneWorkflows._run({"id": "r1", "status": "success", "durationSeconds": 60.2})
    assert finished["summary"] == "Took 1 min"
    rounded = PhoneWorkflows._run({"id": "r2", "status": "success", "durationSeconds": 59.6})
    assert rounded["summary"] == "Took 1 min"


def test_fallback_time_left_rounds_up_to_whole_minutes() -> None:
    clock = datetime(2026, 12, 11, 15, 0, 30, tzinfo=UTC)
    assert time_left(clock + timedelta(minutes=11, seconds=30), clock) == "12 min"
    assert time_left(clock + timedelta(hours=1, minutes=59, seconds=30), clock) == "2 h"
    assert time_left(clock + timedelta(hours=7, minutes=11, seconds=1), clock) == "7 h 12 min"
    assert time_left(clock - timedelta(hours=1), clock) == "1 min"


def test_diagnostics_switch_to_days_from_48_hours() -> None:
    assert diagnostics.duration(25920.4) == "7 h 12 min"
    assert diagnostics.duration(47 * 3600 + 59 * 60) == "47 h 59 min"
    assert diagnostics.duration(48 * 3600) == "2 days"
    assert diagnostics.duration(80 * 3600) == "3 days"
