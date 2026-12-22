from __future__ import annotations

import json
import select
import shlex
import shutil
import socket
import stat
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from urllib.parse import urlsplit

import pytest
from typer.testing import CliRunner

from gofer.cli.main import app
from gofer.rattish import trigger_service
from gofer.rattish.run_service import RattishRunResult
from gofer.rattish.trigger_login import login_status, scheduler_command, set_login_enabled
from gofer.rattish.trigger_service import (
    MAX_ACTIVE_RUNS,
    SELF_TRIGGER_LIMIT,
    TriggerEngine,
    TriggerRun,
    _ChangeHandler,
    _Occurrence,
    _WebhookServer,
    run_in_process,
    scheduler_status,
)
from gofer.rattish.triggers import (
    TriggerError,
    TriggerStore,
    describe_cron,
    occurrences_between,
    parse_cron,
    parse_iso,
    preview_cron,
)
from tests.helpers.stand_ins import free_port

runner = CliRunner()
START = datetime(2026, 11, 9, 12, 0, 30, tzinfo=UTC)
WORKFLOW = """Rattish: 1

Workflow:
  name: Trigger Test

Node hello:
  type: bash-command
  command: echo hello
"""
WORKFLOW_WITH_INPUT = """Rattish: 1

Workflow:
  name: Trigger Input
  inputs:
    topic:
      schema: {"type": "string"}
      required: true

Node hello:
  type: bash-command
  command: echo hello
"""


_REWATCHED = (
    "The watched folder was replaced, so changes made just before it was watched again "
    "weren't seen."
)
_EVERY_SEVEN_MINUTES = {"expression": "*/7 * * * *", "timezone": "UTC"}


class Clock:
    def __init__(self, moment: datetime = START) -> None:
        self.moment = moment

    def __call__(self) -> datetime:
        return self.moment

    def advance(self, seconds: float) -> datetime:
        self.moment += timedelta(seconds=seconds)
        return self.moment


class FakeRuns:
    """Stands in for the real runner, optionally holding runs open."""

    def __init__(self, status: str = "passed", hold: bool = False) -> None:
        self.status = status
        self.hold = hold
        self.release = threading.Event()
        self.started: list[TriggerRun] = []
        self.finished = 0

    def __call__(self, run: TriggerRun) -> RattishRunResult:
        self.started.append(run)
        if self.hold:
            assert self.release.wait(10)
        self.finished += 1
        error = None if self.status == "passed" else {"message": "Node hello exited with 1."}
        return cast(
            RattishRunResult,
            SimpleNamespace(document={"status": self.status, "error": error}),
        )


def _wait_for(condition: Callable[[], bool], *, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.01)
    raise AssertionError("condition was not met in time")


@pytest.fixture
def source(tmp_path: Path) -> Path:
    project = tmp_path / "project"
    project.mkdir()
    path = project / "workflow.rattish"
    path.write_text(WORKFLOW, encoding="utf-8")
    return path


def _engine(
    data_dir: Path,
    *,
    runs: FakeRuns | None = None,
    clock: Clock | None = None,
    **options: Any,
) -> tuple[TriggerEngine, FakeRuns, Clock]:
    actual_runs = runs or FakeRuns()
    actual_clock = clock or Clock()
    options.setdefault("enable_webhooks", False)
    options.setdefault("enable_watchers", False)
    return (
        TriggerEngine(data_dir, runner=actual_runs, clock=actual_clock, **options),
        actual_runs,
        actual_clock,
    )


def _cron(store: TriggerStore, source: Path, **options: Any) -> str:
    options.setdefault("now", START - timedelta(seconds=20))
    config = options.pop("config", {"expression": "* * * * *", "timezone": "UTC"})
    record, _ = store.create(kind="cron", source_path=source, config=config, **options)
    return record.id


def _statuses(store: TriggerStore, trigger_id: str | None = None) -> list[str]:
    return [item.status for item in store.events(trigger_id=trigger_id)]


def _settled(engine: TriggerEngine, runs: FakeRuns, expected: int) -> None:
    _wait_for(lambda: runs.finished >= expected and not engine._threads)


@pytest.mark.parametrize(
    ("expression", "words"),
    [
        ("0 9 * * 1-5", "Weekdays at 9:00"),
        ("0 9 * * mon-fri", "Weekdays at 9:00"),
        ("*/15 * * * *", "Every 15 minutes"),
        ("* * * * *", "Every minute"),
        ("5 * * * *", "Every hour at :05"),
        ("30 17 * * *", "Every day at 17:30"),
        ("0 9 * * 0-6", "Every day at 9:00"),
        ("0 10 * * 6,0", "Weekends at 10:00"),
        ("0 10 * * sat,sun", "Weekends at 10:00"),
        ("0 9 * * 1", "Every Monday at 9:00"),
        ("0 9 * * 7", "Every Sunday at 9:00"),
        ("0 12 * * mon,wed,fri", "Every Mon, Wed and Fri at 12:00"),
        ("15 8 1 * *", "Day 1 of every month at 8:15"),
    ],
)
def test_common_cron_schedules_read_in_words(expression: str, words: str) -> None:
    assert describe_cron(expression) == words


@pytest.mark.parametrize(
    "expression",
    [
        "*/7 * * * *",  # restarts at :00, so not every 7 minutes
        "0 */2 * * *",
        "0 9-17 * * 1-5",
        "0,30 9 * * *",
        "0 9 * 1 *",
        "0 9 31 * *",  # skips short months
        "0 9 1 * 1",
        "nope",
        "",
    ],
)
def test_unusual_or_invalid_cron_has_no_words(expression: str) -> None:
    assert describe_cron(expression) == ""


def test_crontab_weekdays_mean_what_cron_means() -> None:
    # 2026-11-09 is a Monday. APScheduler alone would read 1 as Tuesday.
    monday = datetime(2026, 11, 9, 9, 0, tzinfo=UTC)
    sunday = datetime(2026, 11, 8, 9, 0, tzinfo=UTC)
    before = datetime(2026, 11, 2, 12, 0, tzinfo=UTC)

    weekly = occurrences_between(
        parse_cron("0 9 * * 1", "UTC"), before, monday + timedelta(hours=1)
    )
    assert weekly == [monday]

    for expression in ("0 9 * * 0", "0 9 * * 7", "0 9 * * sun"):
        found = occurrences_between(
            parse_cron(expression, "UTC"), before, monday + timedelta(hours=1)
        )
        assert found == [sunday], expression


def test_cron_runs_in_the_chosen_time_zone_across_daylight_saving() -> None:
    after_fall_back = datetime(2026, 11, 2, 0, 0, tzinfo=UTC)
    assert preview_cron("0 9 * * *", "America/New_York", count=1, now=after_fall_back) == [
        "2026-11-02T14:00:00+00:00"
    ]
    before_fall_back = datetime(2026, 10, 30, 0, 0, tzinfo=UTC)
    assert preview_cron("0 9 * * *", "America/New_York", count=1, now=before_fall_back) == [
        "2026-10-30T13:00:00+00:00"
    ]


@pytest.mark.parametrize(
    ("expression", "timezone", "fragment"),
    [
        ("* * * *", "UTC", "five fields"),
        ("99 * * * *", "UTC", "isn't valid"),
        ("* * * * *", "Mars/Olympus", "Unknown time zone"),
        ("0 0 13 * 5", "UTC", "not both"),
        ("0 0 * * 9", "UTC", "Weekday"),
        ("0 0 * * 5-1", "UTC", "backwards"),
        ("0 9 31 2 *", "UTC", "never runs"),
        ("0 9 30 2 *", "UTC", "never runs"),
    ],
)
def test_bad_schedules_are_refused_with_a_reason(
    expression: str, timezone: str, fragment: str
) -> None:
    with pytest.raises(TriggerError, match=fragment):
        parse_cron(expression, timezone)


def test_cron_fires_once_for_each_scheduled_time(data_dir: Path, source: Path) -> None:
    engine, runs, clock = _engine(data_dir)
    trigger_id = _cron(engine.store, source)
    engine.become_owner()

    engine.tick()
    assert runs.started == []

    clock.advance(31)  # 12:01:01, just past the 12:01 occurrence
    engine.tick()
    engine.tick()
    clock.advance(10)
    engine.tick()
    _settled(engine, runs, 1)

    assert len(runs.started) == 1
    assert runs.started[0].events == []  # A cron run stays resumable.
    assert _statuses(engine.store, trigger_id) == ["passed"]
    assert engine.store.events(trigger_id=trigger_id)[0].run_id == runs.started[0].run_id

    clock.advance(60)
    engine.tick()
    _settled(engine, runs, 2)
    assert len(runs.started) == 2


def test_times_missed_while_nothing_ran_are_recorded_not_run(data_dir: Path, source: Path) -> None:
    first, _, clock = _engine(data_dir)
    trigger_id = _cron(first.store, source, config=_EVERY_SEVEN_MINUTES)
    first.become_owner()
    first.tick()
    first._heartbeat(clock())

    clock.advance(3600 + 240)
    restarted, runs, _ = _engine(data_dir, clock=clock)
    restarted.become_owner()
    restarted.tick()

    assert runs.started == []
    missed = restarted.store.events(trigger_id=trigger_id)[0]
    assert missed.status == "missed"
    assert missed.count == 9
    assert "weren't running" in missed.message
    assert missed.scheduled_for is not None


def test_run_once_catches_up_a_single_run(data_dir: Path, source: Path) -> None:
    first, _, clock = _engine(data_dir)
    trigger_id = _cron(first.store, source, missed="run_once", config=_EVERY_SEVEN_MINUTES)
    first.become_owner()
    first.tick()
    first._heartbeat(clock())

    clock.advance(3600 + 240)
    restarted, runs, _ = _engine(data_dir, clock=clock)
    restarted.become_owner()
    restarted.tick()
    _settled(restarted, runs, 1)

    assert len(runs.started) == 1
    events = restarted.store.events(trigger_id=trigger_id)
    assert {item.status for item in events} == {"missed", "passed"}
    assert next(item for item in events if item.status == "passed").message.startswith(
        "Started to catch up"
    )


def test_a_trigger_that_was_off_missed_nothing(data_dir: Path, source: Path) -> None:
    engine, runs, clock = _engine(data_dir)
    trigger_id = _cron(engine.store, source)
    engine.become_owner()
    engine.store.update(trigger_id, enabled=False, now=clock())
    engine.tick()

    clock.advance(3600)
    engine.tick()
    engine.store.update(trigger_id, enabled=True, now=clock())
    clock.advance(1)
    engine.tick()

    assert runs.started == []
    assert _statuses(engine.store, trigger_id) == []


def test_skip_overlap_records_the_skipped_run(data_dir: Path, source: Path) -> None:
    runs = FakeRuns(hold=True)
    engine, _, clock = _engine(data_dir, runs=runs)
    trigger_id = _cron(engine.store, source, overlap="skip")
    engine.become_owner()
    clock.advance(31)
    engine.tick()
    _wait_for(lambda: len(runs.started) == 1)

    clock.advance(60)
    engine.tick()

    assert len(runs.started) == 1
    assert _statuses(engine.store, trigger_id) == ["skipped", "running"]
    assert engine.store.events(trigger_id=trigger_id)[0].message == (
        f"Skipped because run {runs.started[0].run_id} has been running for 1 min."
    )
    runs.release.set()
    _settled(engine, runs, 1)


def test_queue_overlap_folds_starts_into_one_run_after_the_current_one(
    data_dir: Path, source: Path
) -> None:
    runs = FakeRuns(hold=True)
    engine, _, clock = _engine(data_dir, runs=runs)
    trigger_id = _cron(engine.store, source, overlap="queue")
    engine.become_owner()
    clock.advance(31)
    engine.tick()
    _wait_for(lambda: len(runs.started) == 1)

    for _ in range(3):
        clock.advance(60)
        engine.tick()
    assert len(runs.started) == 1
    assert _statuses(engine.store, trigger_id) == ["queued", "running"]
    assert engine.store.events(trigger_id=trigger_id)[0].count == 3

    runs.release.set()
    _wait_for(lambda: runs.finished == 1 and not engine._active)
    clock.advance(1)
    engine.tick()
    _settled(engine, runs, 2)
    assert len(runs.started) == 2
    assert _statuses(engine.store, trigger_id) == ["passed", "passed"]


def test_parallel_overlap_starts_another_run(data_dir: Path, source: Path) -> None:
    runs = FakeRuns(hold=True)
    engine, _, clock = _engine(data_dir, runs=runs)
    _cron(engine.store, source, overlap="parallel")
    engine.become_owner()
    clock.advance(31)
    engine.tick()
    _wait_for(lambda: len(runs.started) == 1)
    clock.advance(60)
    engine.tick()
    _wait_for(lambda: len(runs.started) == 2)
    runs.release.set()
    _settled(engine, runs, 2)


def test_no_more_than_sixteen_triggered_runs_go_at_once(data_dir: Path, source: Path) -> None:
    runs = FakeRuns(hold=True)
    engine, _, clock = _engine(data_dir, runs=runs)
    trigger_id = _cron(engine.store, source, overlap="parallel")
    engine.become_owner()

    def started(count: int) -> Callable[[], bool]:
        return lambda: len(runs.started) == count

    clock.advance(-29)
    for going in range(1, MAX_ACTIVE_RUNS + 1):
        clock.advance(60)
        engine.tick()
        _wait_for(started(going))

    clock.advance(60)
    engine.tick()

    try:
        assert len(runs.started) == MAX_ACTIVE_RUNS == 16
        newest = engine.store.events(trigger_id=trigger_id)[0]
        assert (newest.status, newest.message, newest.run_id) == (
            "skipped",
            "Skipped because 16 triggered runs were already going.",
            None,
        )
    finally:
        runs.release.set()
        _settled(engine, runs, MAX_ACTIVE_RUNS)


def test_a_queued_start_with_no_room_turns_its_own_entry_skipped(
    data_dir: Path, source: Path
) -> None:
    engine, runs, _ = _engine(data_dir)
    trigger_id = _cron(engine.store, source, overlap="queue")
    record = engine.store.get(trigger_id)
    engine.become_owner()
    event_id = engine.store.add_event(record, status="queued", at=START, message="Waiting.")
    engine._active["elsewhere"] = MAX_ACTIVE_RUNS

    outcome = engine._start(_Occurrence(record), START, event_id=event_id)

    assert (outcome.status, outcome.event_id, outcome.run_id) == ("skipped", event_id, None)
    [entry] = engine.store.events(trigger_id=trigger_id)
    assert (entry.id, entry.status, entry.message) == (
        event_id,
        "skipped",
        "Skipped because 16 triggered runs were already going.",
    )
    assert runs.started == []


def test_a_start_while_the_scheduler_stops_is_skipped_at_its_scheduled_time(
    data_dir: Path, source: Path
) -> None:
    engine, runs, _ = _engine(data_dir)
    trigger_id = _cron(engine.store, source)
    record = engine.store.get(trigger_id)
    engine._stopping = True
    due = START - timedelta(seconds=30)

    outcome = engine.dispatch(_Occurrence(record, scheduled_for=due), now=START)

    [entry] = engine.store.events(trigger_id=trigger_id)
    assert (outcome.status, outcome.event_id) == ("skipped", entry.id)
    assert (entry.status, entry.message) == ("skipped", "The scheduler was stopping.")
    assert entry.scheduled_for is not None
    assert datetime.fromisoformat(entry.scheduled_for) == due
    assert runs.started == []


def test_a_failed_run_shows_why_in_trigger_history(data_dir: Path, source: Path) -> None:
    engine, runs, clock = _engine(data_dir, runs=FakeRuns(status="failed"))
    trigger_id = _cron(engine.store, source)
    engine.become_owner()
    clock.advance(31)
    engine.tick()
    _settled(engine, runs, 1)
    _wait_for(lambda: _statuses(engine.store, trigger_id) == ["failed"])
    assert engine.store.events(trigger_id=trigger_id)[0].message == "Node hello exited with 1."


def test_runs_use_the_same_path_as_rattish_run(data_dir: Path, source: Path) -> None:
    engine, _, clock = _engine(data_dir)
    engine._runner = run_in_process
    trigger_id = _cron(engine.store, source)
    engine.become_owner()
    clock.advance(31)
    engine.tick()
    _wait_for(lambda: _statuses(engine.store, trigger_id) == ["passed"], timeout=60)

    run_id = engine.store.events(trigger_id=trigger_id)[0].run_id
    records = [
        path
        for path in data_dir.rglob("*.json")
        if path.stem == run_id and path.parent.name != "ir"
    ]
    assert len(records) == 1
    document = json.loads(records[0].read_text(encoding="utf-8"))
    assert document["status"] == "passed"
    assert document["runs"][0]["node_id"] == "hello"


def test_a_missing_workflow_is_a_visible_failure(data_dir: Path, source: Path) -> None:
    engine, _, clock = _engine(data_dir)
    engine._runner = run_in_process
    trigger_id = _cron(engine.store, source)
    source.unlink()
    engine.become_owner()
    clock.advance(31)
    engine.tick()
    _wait_for(lambda: _statuses(engine.store, trigger_id) == ["failed"], timeout=60)
    assert engine.store.events(trigger_id=trigger_id)[0].message


def test_file_changes_wait_for_quiet_then_start_one_run(
    data_dir: Path, source: Path, tmp_path: Path
) -> None:
    watched = tmp_path / "watched"
    watched.mkdir()
    engine, runs, clock = _engine(data_dir)
    record, _ = engine.store.create(
        kind="file",
        source_path=source,
        config={"path": str(watched), "debounceSeconds": 5},
        now=START,
    )
    engine.become_owner()
    for second in range(4):
        engine.note_file_change(record.id, "modified", watched / f"file-{second}.txt")
        clock.advance(2)
        engine.tick()
    assert runs.started == []

    clock.advance(5)
    engine.tick()
    _settled(engine, runs, 1)

    assert len(runs.started) == 1
    assert sorted(item["name"] for item in runs.started[0].events) == [
        "file-0.txt",
        "file-1.txt",
        "file-2.txt",
        "file-3.txt",
    ]


def test_a_queued_file_run_sees_every_file_changed_while_it_waited(
    data_dir: Path, source: Path, tmp_path: Path
) -> None:
    watched = tmp_path / "watched"
    watched.mkdir()
    runs = FakeRuns(hold=True)
    engine, _, clock = _engine(data_dir, runs=runs)
    record, _ = engine.store.create(
        kind="file",
        source_path=source,
        config={"path": str(watched), "debounceSeconds": 1},
        overlap="queue",
        now=START,
    )
    engine.become_owner()
    engine.note_file_change(record.id, "created", watched / "first.txt")
    clock.advance(2)
    engine.tick()
    _wait_for(lambda: len(runs.started) == 1)

    # Two batches arrive while that run is going; both fold into one queued run.
    engine.note_file_change(record.id, "created", watched / "a.txt")
    engine.note_file_change(record.id, "created", watched / "c.txt")
    clock.advance(2)
    engine.tick()
    engine.note_file_change(record.id, "created", watched / "b.txt")
    engine.note_file_change(record.id, "modified", watched / "a.txt")
    clock.advance(2)
    engine.tick()
    assert _statuses(engine.store, record.id) == ["queued", "running"]

    runs.release.set()
    _wait_for(lambda: runs.finished == 1 and not engine._active)
    clock.advance(1)
    engine.tick()
    _settled(engine, runs, 2)

    queued = {item["name"]: item["kind"] for item in runs.started[1].events}
    assert queued == {"a.txt": "modified", "b.txt": "created", "c.txt": "created"}


@pytest.mark.parametrize("overlap", ["queue", "skip"])
def test_a_batch_past_256_files_starts_the_next_run_with_the_rest(
    data_dir: Path, source: Path, tmp_path: Path, overlap: str
) -> None:
    watched = tmp_path / "watched"
    watched.mkdir()
    runs = FakeRuns(hold=True)
    engine, _, clock = _engine(data_dir, runs=runs)
    record, _ = engine.store.create(
        kind="file",
        source_path=source,
        config={"path": str(watched), "debounceSeconds": 1},
        overlap=overlap,
        now=START,
    )
    engine.become_owner()
    names = [f"file-{index:03}.txt" for index in range(300)]
    for name in names:
        engine.note_file_change(record.id, "created", watched / name)
    clock.advance(2)
    engine.tick()
    _wait_for(lambda: len(runs.started) == 1)
    assert [item["name"] for item in runs.started[0].events] == names[:256]

    # The rest waits for that run, whatever the overlap policy, and skips no debounce.
    clock.advance(1)
    engine.tick()
    assert len(runs.started) == 1
    runs.release.set()
    _wait_for(lambda: runs.finished == 1 and not engine._active)
    engine.tick()
    _settled(engine, runs, 2)

    assert [len(run.events) for run in runs.started] == [256, 44]
    seen = [item["path"] for run in runs.started for item in run.events]
    assert sorted(seen) == sorted(str(watched / name) for name in names)
    assert [item["name"] for item in runs.started[1].events] == names[256:]
    first, second = sorted(engine.store.events(trigger_id=record.id), key=lambda item: item.id)
    assert first.status == second.status == "passed"
    assert "256 of 300" in first.message
    assert "The other 44 start the next run." in first.message
    assert engine._self_triggered.get(record.id, 0) == 0


def test_changed_files_past_the_scanned_path_limit_are_counted_as_dropped(
    data_dir: Path, source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from gofer.rattish import trigger_service

    monkeypatch.setattr(trigger_service, "MAX_FILE_CHANGES_PER_RUN", 2)
    monkeypatch.setattr(trigger_service, "MAX_PENDING_FILE_CHANGES", 3)
    watched = tmp_path / "watched"
    watched.mkdir()
    engine, runs, clock = _engine(data_dir)
    record, _ = engine.store.create(
        kind="file",
        source_path=source,
        config={"path": str(watched), "debounceSeconds": 1},
        now=START,
    )
    engine.become_owner()
    for name in ["a", "b", "c", "d", "e", "a"]:
        engine.note_file_change(record.id, "modified", watched / name)
    clock.advance(2)
    engine.tick()
    _settled(engine, runs, 1)
    engine.tick()
    _settled(engine, runs, 2)

    assert [[item["name"] for item in run.events] for run in runs.started] == [["a", "b"], ["c"]]
    first = min(engine.store.events(trigger_id=record.id), key=lambda item: item.id)
    assert first.message == (
        "Started with 2 of 3 changed files. The other changed file starts the next run. "
        "2 more changed files weren't kept: at most 3 wait to run."
    )


def test_constant_changes_still_start_a_run_eventually(
    data_dir: Path, source: Path, tmp_path: Path
) -> None:
    watched = tmp_path / "watched"
    watched.mkdir()
    engine, runs, clock = _engine(data_dir)
    record, _ = engine.store.create(
        kind="file",
        source_path=source,
        config={"path": str(watched), "debounceSeconds": 5},
        now=START,
    )
    engine.become_owner()
    for _ in range(70):
        engine.note_file_change(record.id, "modified", watched / "busy.log")
        clock.advance(1)
        engine.tick()
    _settled(engine, runs, 1)
    assert len(runs.started) == 1


@pytest.mark.parametrize(
    ("glob", "relative", "expected"),
    [
        ("**/*.md", "a.md", True),
        ("**/*.md", "x/y/a.md", True),
        ("**/*.md", "x/a.txt", False),
        ("docs/**/*.md", "docs/a.md", True),
        ("docs/**/*.md", "docs/x/a.md", True),
        ("docs/**/*.md", "other/a.md", False),
        ("*.csv", "a.csv", True),
        ("*.csv", "sub/a.csv", True),
        ("*.csv", "sub/a.txt", False),
        ("docs/*.md", "docs/a.md", True),
        ("docs/*.md", "docs/x/a.md", False),
    ],
)
def test_file_trigger_glob_reads_double_star_like_a_loop(
    tmp_path: Path, glob: str, relative: str, expected: bool
) -> None:
    trigger = SimpleNamespace(id="trg_glob", config={"path": str(tmp_path), "glob": glob})
    handler = _ChangeHandler(cast(Any, None), cast(Any, trigger))
    assert handler._matches(tmp_path / relative) is expected


def test_a_deeply_nested_file_never_stops_the_file_triggers(tmp_path: Path) -> None:
    """Nightly audit, 27 November: matching recursed once per folder, so a file about
    1,200 folders deep raised RecursionError in watchdog's thread, which ended it and
    stopped every file trigger on the computer without a word."""
    from watchdog.events import FileCreatedEvent

    trigger = SimpleNamespace(id="trg_deep", config={"path": str(tmp_path), "glob": "**/*.md"})
    handler = _ChangeHandler(cast(Any, None), cast(Any, trigger))
    deep = tmp_path.joinpath(*(["a"] * 1500), "x.md")
    assert handler._matches(deep) is True
    assert handler._matches(tmp_path.joinpath(*(["a"] * 1500), "x.txt")) is False
    # Many ** segments stay fast too.
    many = SimpleNamespace(
        id="trg_many", config={"path": str(tmp_path), "glob": "/".join(["**"] * 25 + ["#"])}
    )
    started = time.monotonic()
    assert (
        _ChangeHandler(cast(Any, None), cast(Any, many))._matches(tmp_path.joinpath(*(["a"] * 30)))
        is False
    )
    assert time.monotonic() - started < 1
    # An event the handler can't process is logged and skipped, never raised into the
    # watcher's thread.
    failing = SimpleNamespace(note_file_change=lambda *_: (_ for _ in ()).throw(RuntimeError("x")))
    broken = _ChangeHandler(cast(Any, failing), cast(Any, trigger))
    broken.on_any_event(FileCreatedEvent(str(tmp_path / "y.md")))


def test_real_file_events_start_the_workflow(data_dir: Path, source: Path, tmp_path: Path) -> None:
    watched = tmp_path / "watched"
    (watched / "sub").mkdir(parents=True)
    (watched / ".git").mkdir()
    runs = FakeRuns()
    engine = TriggerEngine(
        data_dir, runner=runs, poll_seconds=0.02, standby_seconds=0.02, enable_webhooks=False
    )
    record, _ = engine.store.create(
        kind="file",
        source_path=source,
        config={"path": str(watched), "debounceSeconds": 0.1, "glob": "*.txt"},
    )
    engine.start()
    try:
        _wait_for(lambda: engine.is_owner and record.id in engine._watches)
        (watched / "ignored.log").write_text("no", encoding="utf-8")
        (watched / ".git" / "HEAD.txt").write_text("no", encoding="utf-8")
        time.sleep(0.4)
        assert runs.started == []

        (watched / "sub" / "wanted.txt").write_text("yes", encoding="utf-8")
        _wait_for(lambda: len(runs.started) == 1, timeout=10)
        assert runs.started[0].events[0]["name"] == "wanted.txt"
        assert runs.started[0].events[0]["type"] == "file"
    finally:
        engine.stop()


def test_the_engine_is_ready_only_once_its_folders_are_watched(
    data_dir: Path, source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A file written as soon as the engine is ready fires its trigger.

    The engine owns the triggers a moment before it watches their folders. `triggers
    start` said it was running in that gap, and on a busy computer a file written right
    after the line was never seen.
    """
    watched = tmp_path / "watched"
    watched.mkdir()
    runs = FakeRuns()
    engine = TriggerEngine(
        data_dir, runner=runs, poll_seconds=0.02, standby_seconds=0.02, enable_webhooks=False
    )
    record, _ = engine.store.create(
        kind="file", source_path=source, config={"path": str(watched), "debounceSeconds": 0.1}
    )
    syncing, release = threading.Event(), threading.Event()
    sync = engine._sync_watchers

    def slow_sync() -> None:
        syncing.set()
        release.wait(10)
        sync()

    monkeypatch.setattr(engine, "_sync_watchers", slow_sync)
    engine.start()
    try:
        assert syncing.wait(10)
        assert engine.is_owner
        assert not engine.wait_until_ready(0.2)
        release.set()
        assert engine.wait_until_ready(10)
        assert record.id in engine._watches
        (watched / "first.txt").write_text("yes", encoding="utf-8")
        _wait_for(lambda: len(runs.started) == 1, timeout=10)
    finally:
        release.set()
        engine.stop()
    assert not engine.wait_until_ready(0)


def test_two_triggers_can_watch_one_folder(data_dir: Path, source: Path, tmp_path: Path) -> None:
    watched = tmp_path / "watched"
    watched.mkdir()
    runs = FakeRuns()
    engine = TriggerEngine(
        data_dir, runner=runs, poll_seconds=0.02, standby_seconds=0.02, enable_webhooks=False
    )
    config = {"path": str(watched), "debounceSeconds": 0.1}
    first, _ = engine.store.create(kind="file", source_path=source, config=config)
    second, _ = engine.store.create(
        kind="file", source_path=source, config=config, overlap="parallel"
    )
    engine.start()
    try:
        _wait_for(lambda: first.id in engine._watches and second.id in engine._watches)
        engine.store.delete(first.id)
        _wait_for(lambda: first.id not in engine._watches)

        (watched / "still-seen.txt").write_text("yes", encoding="utf-8")
        _wait_for(lambda: len(runs.started) == 1, timeout=10)
    finally:
        engine.stop()


def _run_after_quiet(engine: TriggerEngine, runs: FakeRuns, clock: Clock) -> TriggerRun:
    """Tick past the debounce until the changed files start their run."""

    def started() -> bool:
        clock.advance(2)
        engine.tick()
        return bool(runs.started)

    _wait_for(started, timeout=10)
    _settled(engine, runs, 1)
    return runs.started[0]


def test_a_file_trigger_watches_its_folder_again_after_it_is_deleted_and_recreated(
    data_dir: Path, source: Path, tmp_path: Path
) -> None:
    watched = tmp_path / "watched"
    watched.mkdir()
    engine, runs, clock = _engine(data_dir, enable_watchers=True)
    record, _ = engine.store.create(
        kind="file", source_path=source, config={"path": str(watched), "debounceSeconds": 1}
    )
    engine.become_owner()
    try:
        old_handler = engine._watches[record.id][2]
        shutil.rmtree(watched)
        # Let the watch see the delete: the folder made next may reuse its inode number.
        _wait_for(lambda: getattr(old_handler, "replaced", True))
        watched.mkdir()

        clock.advance(16)
        engine.tick()
        (watched / "after.txt").write_text("new", encoding="utf-8")
        _wait_for(lambda: record.id in engine._changes)
        run = _run_after_quiet(engine, runs, clock)

        assert [item["path"] for item in run.events] == [str(watched / "after.txt")]
        messages = [item.message for item in engine.store.events(trigger_id=record.id)]
        assert _REWATCHED in messages
    finally:
        engine.stop()


def test_a_file_trigger_stops_reporting_a_folder_moved_away_and_watches_the_new_one(
    data_dir: Path, source: Path, tmp_path: Path
) -> None:
    watched = tmp_path / "watched"
    watched.mkdir()
    moved = tmp_path / "moved"
    engine, runs, clock = _engine(data_dir, enable_watchers=True)
    record, _ = engine.store.create(
        kind="file", source_path=source, config={"path": str(watched), "debounceSeconds": 1}
    )
    engine.become_owner()
    try:
        old_handler = engine._watches[record.id][2]
        watched.rename(moved)
        (moved / "left-behind.txt").write_text("old", encoding="utf-8")
        _wait_for(lambda: getattr(old_handler, "replaced", True))
        time.sleep(0.2)  # Any later event of that write arrives too.
        engine.tick()
        assert record.id not in engine._changes
        assert engine._watch_errors[record.id] == f"Nothing to watch at {watched}."

        watched.mkdir()
        clock.advance(16)
        engine.tick()
        assert record.id not in engine._watch_errors
        (moved / "still-left-behind.txt").write_text("old", encoding="utf-8")
        (watched / "new.txt").write_text("new", encoding="utf-8")
        _wait_for(lambda: record.id in engine._changes)
        time.sleep(0.2)
        run = _run_after_quiet(engine, runs, clock)

        assert [item["path"] for item in run.events] == [str(watched / "new.txt")]
        messages = [item.message for item in engine.store.events(trigger_id=record.id)]
        assert _REWATCHED in messages
    finally:
        engine.stop()


def _held_paths(engine: TriggerEngine, runs: FakeRuns, trigger_id: str) -> set[str]:
    """Changed files a file trigger holds: waiting for quiet, or in runs it started."""
    with engine._lock:
        pending = engine._changes.get(trigger_id)
        held = set(pending.paths) if pending is not None else set()
    for run in list(runs.started):
        held.update(str(item["path"]) for item in run.events)
    return held


@pytest.mark.skipif(sys.platform != "linux", reason="inotify's event queue is Linux only")
def test_a_burst_that_overflows_the_event_queue_still_reaches_every_changed_file(
    data_dir: Path, source: Path, tmp_path: Path
) -> None:
    """27 November: past fs.inotify.max_queued_events (16,384) the kernel drops events and
    watchdog only logged it, so files in a burst never reached their trigger."""
    watched = tmp_path / "watched"
    watched.mkdir()
    engine, runs, clock = _engine(data_dir, enable_watchers=True)
    record, _ = engine.store.create(
        kind="file",
        source_path=source,
        config={"path": str(watched), "debounceSeconds": 1, "glob": "*.csv"},
    )
    engine.become_owner()
    try:
        observer = engine._observer
        assert observer is not None
        reader = cast(Any, observer)._inotify_fd
        wanted: set[str] = set()
        # Hold the inotify reader still, as a busy computer would, so the burst's
        # 90,000 events overflow the kernel's queue whatever its speed.
        with reader._lock:
            for number in range(1, 30_001):
                if number % 400:
                    path = watched / f"data-{number:05}.txt"
                else:
                    path = watched / f"report-{number // 400:03}.csv"
                    wanted.add(str(path))
                path.write_bytes(b"x")
        assert len(wanted) == 75

        def all_held() -> bool:
            clock.advance(0.2)
            engine.tick()
            return wanted <= _held_paths(engine, runs, record.id)

        _wait_for(all_held, timeout=60)
        messages = [item.message for item in engine.store.events(trigger_id=record.id)]
        assert any("looked through the folder again" in message for message in messages)
    finally:
        engine.stop()


@pytest.mark.skipif(sys.platform != "linux", reason="inotify's event queue is Linux only")
def test_an_event_queue_overflow_looks_through_the_folder_once_and_says_so(
    data_dir: Path, source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from watchdog.observers.inotify_c import InotifyConstants, InotifyEvent

    from gofer.rattish import trigger_service

    monkeypatch.setattr(trigger_service, "OVERFLOW_LOOK_BACK_SECONDS", 0.1)
    watched = tmp_path / "watched"
    (watched / "sub").mkdir(parents=True)
    (watched / ".git").mkdir()
    (watched / "old.csv").write_text("before the watch", encoding="utf-8")
    time.sleep(0.3)
    engine, runs, clock = _engine(data_dir, enable_watchers=True)
    record, _ = engine.store.create(
        kind="file",
        source_path=source,
        config={"path": str(watched), "debounceSeconds": 1, "glob": "*.csv"},
    )
    engine.become_owner()
    try:
        for name in ["a.csv", "b.csv", "sub/c.csv", "notes.txt", ".git/d.csv"]:
            (watched / name).write_text("x", encoding="utf-8")
        observer = engine._observer
        assert observer is not None
        cast(Any, observer)._inotify_fd.handle_event(
            InotifyEvent(-1, InotifyConstants.IN_Q_OVERFLOW, 0, b"")
        )
        engine.tick()
        engine.tick()

        entries = engine.store.events(trigger_id=record.id)
        assert [item.message for item in entries] == [
            "Files changed faster than this computer could report them, so Raticode looked "
            "through the folder again and found 3 changed files. Files deleted during that "
            "burst weren't seen."
        ]
        assert entries[0].status == "missed"
        run = _run_after_quiet(engine, runs, clock)
        assert sorted(item["name"] for item in run.events) == ["a.csv", "b.csv", "c.csv"]
    finally:
        engine.stop()


def test_overflow_history_counts_what_the_second_look_found() -> None:
    from gofer.rattish import trigger_service

    message = trigger_service.overflow_message
    assert message(1) == (
        "Files changed faster than this computer could report them, so Raticode looked "
        "through the folder again and found 1 changed file. Files deleted during that burst "
        "weren't seen."
    )
    assert "found no changed files." in message(0)
    assert "found 41 changed files." in message(41)
    assert "found at least 5,000 changed files." in message(5000)
    assert "looked at the file again and found it changed." in message(1, single_file=True)


def test_a_workflow_that_keeps_starting_itself_gets_turned_off(
    data_dir: Path, source: Path, tmp_path: Path
) -> None:
    watched = tmp_path / "watched"
    watched.mkdir()
    runs = FakeRuns(hold=True)
    engine, _, clock = _engine(data_dir, runs=runs)
    record, _ = engine.store.create(
        kind="file",
        source_path=source,
        config={"path": str(watched), "debounceSeconds": 1},
        overlap="parallel",
        now=START,
    )
    engine.become_owner()
    # The first change comes from outside; every later one lands during a run.
    for attempt in range(SELF_TRIGGER_LIMIT + 1):
        engine.note_file_change(record.id, "modified", watched / "output.txt")
        clock.advance(2)
        engine.tick()
        _wait_for(lambda: len(runs.started) == min(attempt + 1, SELF_TRIGGER_LIMIT))

    runs.release.set()
    _settled(engine, runs, SELF_TRIGGER_LIMIT)

    assert engine.store.get(record.id).enabled is False
    assert len(runs.started) == SELF_TRIGGER_LIMIT
    newest = engine.store.events(trigger_id=record.id, limit=200)
    problem = next(item for item in newest if item.status == "failed")
    assert "changing the files it watches" in problem.message


def _post(
    url: str, *, body: bytes = b"{}", headers: dict[str, str] | None = None
) -> tuple[int, dict[str, Any]]:
    request = urllib.request.Request(url, data=body, method="POST", headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=5) as response:  # noqa: S310
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


@pytest.fixture
def webhook(data_dir: Path, source: Path) -> Iterator[tuple[TriggerEngine, FakeRuns, str, str]]:
    runs = FakeRuns()
    engine = TriggerEngine(
        data_dir, runner=runs, poll_seconds=0.02, standby_seconds=0.02, enable_watchers=False
    )
    port = free_port()
    engine.store.set_webhook_port(port)
    record, token = engine.store.create(kind="webhook", source_path=source)
    assert token is not None
    engine.start()
    try:
        _wait_for(lambda: engine._webhook_server is not None)
        yield engine, runs, f"http://127.0.0.1:{port}/rattish-hooks/{record.id}", token
    finally:
        engine.stop()


def test_webhook_requires_its_token(webhook: tuple[TriggerEngine, FakeRuns, str, str]) -> None:
    engine, runs, url, token = webhook
    bearer = {"Authorization": f"Bearer {token}"}

    assert _post(url)[0] == 401
    assert _post(url, headers={"Authorization": "Bearer wrong"})[0] == 401
    assert _post(f"{url}x", headers=bearer)[0] == 401
    assert _post(url, headers={**bearer, "Origin": "http://evil.example"})[0] == 403
    assert _post(url, body=b"{not json", headers=bearer)[0] == 400
    assert runs.started == []

    status, payload = _post(url, body=b'{"ref": "main"}', headers=bearer)
    assert status == 202
    assert payload["status"] == "started"
    _wait_for(lambda: len(runs.started) == 1)
    assert runs.started[0].events[0]["payload"] == {"ref": "main"}
    assert engine.store.events()[0].run_id == payload["runId"]


@pytest.mark.parametrize(
    ("body", "fragment"),
    [
        (b"[" * 100_000 + b"]" * 100_000, "nested too deeply"),
        (b'{"x": NaN}', "NaN isn't a JSON number"),
        (b'{"x": -Infinity}', "-Infinity isn't a JSON number"),
        (b'{"x": 1e999}', "too large"),
        (b'{"x": 123456789012345678901234567890}', "Send numbers beyond"),
        (b'{"x": "\\ud800"}', "valid Unicode"),
        (b'{"x": "\xe9"}', "must be JSON in UTF-8"),
        (b'{"x": ' + b"9" * 5000 + b"}", "number too large to store"),
    ],
    ids=[
        "deep",
        "nan",
        "infinity",
        "overflow",
        "big-integer",
        "lone-surrogate",
        "latin-1",
        "huge-integer",
    ],
)
def test_webhook_bodies_a_run_record_cannot_hold_are_refused_with_a_reason(
    webhook: tuple[TriggerEngine, FakeRuns, str, str], body: bytes, fragment: str
) -> None:
    engine, runs, url, token = webhook

    status, payload = _post(url, body=body, headers={"Authorization": f"Bearer {token}"})

    assert status == 400
    assert fragment in payload["error"]
    assert runs.started == []
    assert engine.store.events() == []


def test_webhook_accepts_any_strict_json_value_or_no_body(
    webhook: tuple[TriggerEngine, FakeRuns, str, str],
) -> None:
    engine, runs, url, token = webhook
    bearer = {"Authorization": f"Bearer {token}"}
    # The default overlap rule skips a call that arrives while the last run is still
    # finishing, which on a busy machine made this test drop runs. Let them run side by side.
    engine.store.update(url.rsplit("/", 1)[1], overlap="parallel")

    for body in (b"", b"  ", b'"text"', b"[1, 2.5, null]", b'{"big": 9007199254740991}'):
        status, payload = _post(url, body=body, headers=bearer)
        assert (status, payload["status"]) == (202, "started")
    _wait_for(lambda: len(runs.started) == 5)
    assert sorted(
        (json.dumps(run.events[0]["payload"]) for run in runs.started), key=str
    ) == sorted(["null", "null", '"text"', "[1, 2.5, null]", '{"big": 9007199254740991}'])


def test_rotating_a_webhook_token_retires_the_old_one(
    webhook: tuple[TriggerEngine, FakeRuns, str, str],
) -> None:
    engine, _, url, token = webhook
    trigger_id = url.rsplit("/", 1)[1]
    replacement = engine.store.rotate_token(trigger_id)

    assert _post(url, headers={"Authorization": f"Bearer {token}"})[0] == 401
    assert _post(url, headers={"Authorization": f"Bearer {replacement}"})[0] == 202


def test_webhook_tokens_are_not_stored_and_the_database_is_private(
    webhook: tuple[TriggerEngine, FakeRuns, str, str], data_dir: Path
) -> None:
    engine, _, _, token = webhook

    def contents(path: Path) -> bytes:
        # SQLite deletes its -wal and -shm files when the last connection closes, which a
        # background thread can do while this reads; a deleted file holds nothing.
        try:
            return path.read_bytes()
        except FileNotFoundError:
            return b""

    stored = b"".join(contents(path) for path in engine.store.root.iterdir() if path.is_file())
    assert token.encode() not in stored
    assert stat.S_IMODE(engine.store.root.stat().st_mode) == 0o700
    assert stat.S_IMODE(engine.store.path.stat().st_mode) == 0o600


def test_a_turned_off_webhook_refuses_calls(
    webhook: tuple[TriggerEngine, FakeRuns, str, str],
) -> None:
    engine, runs, url, token = webhook
    trigger = engine.store.get(url.rsplit("/", 1)[1])
    # A second webhook keeps the listener open, so this reaches the turned-off one.
    engine.store.create(kind="webhook", source_path=trigger.source_path)
    engine.store.update(trigger.id, enabled=False)
    assert _post(url, headers={"Authorization": f"Bearer {token}"})[0] == 409
    assert runs.started == []


def _raw_post(
    url: str,
    headers: list[str],
    body: bytes = b"",
    *,
    path: str | None = None,
    version: str = "HTTP/1.1",
) -> tuple[int, dict[str, Any]]:
    """POST exactly these header lines over a socket, so nothing fixes up the framing."""
    parts = urlsplit(url)
    request = f"POST {path or parts.path} {version}\r\n" + "".join(f"{h}\r\n" for h in headers)
    with socket.create_connection((parts.hostname, parts.port), timeout=5) as connection:
        try:
            connection.sendall(request.encode("latin-1") + b"\r\n" + body)
        except (BrokenPipeError, ConnectionResetError):
            pass  # The webhook answered and closed without reading the whole body.
        received = b""
        try:
            while chunk := connection.recv(65536):
                received += chunk
        except ConnectionResetError:
            pass  # Closing with the unread body resets the connection after the answer.
    head, _, payload = received.partition(b"\r\n\r\n")
    return int(head.split(b" ", 2)[1]), json.loads(payload)


def test_webhook_refuses_calls_whose_host_is_not_this_computer(
    webhook: tuple[TriggerEngine, FakeRuns, str, str],
) -> None:
    _, runs, url, token = webhook
    bearer = f"Authorization: Bearer {token}"

    assert _raw_post(url, ["Host: evil.example", bearer, "Content-Length: 0"])[0] == 403
    assert _raw_post(url, [bearer, "Content-Length: 0"], version="HTTP/1.0")[0] == 403
    assert runs.started == []


def test_webhook_paths_other_than_one_trigger_id_are_not_found(
    webhook: tuple[TriggerEngine, FakeRuns, str, str],
) -> None:
    _, runs, url, token = webhook
    headers = ["Host: 127.0.0.1", f"Authorization: Bearer {token}", "Content-Length: 0"]
    trigger_path = urlsplit(url).path

    assert _raw_post(url, headers, path="/rattish-hooks/")[0] == 404
    assert _raw_post(url, headers, path=f"{trigger_path}/nested")[0] == 404
    assert runs.started == []


@pytest.mark.parametrize(
    ("framing", "body", "status", "error"),
    [
        (["Transfer-Encoding: chunked"], b"2\r\n{}\r\n0\r\n\r\n", 411, "Send a Content-Length"),
        (["Content-Length: abc"], b"", 400, "Invalid Content-Length."),
        (["Content-Length: 1_0"], b"{}" + b" " * 8, 400, "Invalid Content-Length."),
        (["Content-Length: +2"], b"{}", 400, "Invalid Content-Length."),
        (["Content-Length: -1"], b"", 400, "Invalid Content-Length."),
        (["Content-Length: " + "9" * 5000], b"", 400, "Invalid Content-Length."),
        (["Content-Length: 99999999999999999"], b"", 400, "Invalid Content-Length."),
        (["Content-Length: 9999999999999999"], b"", 413, "too large"),
        (["Content-Length: 1048577"], b"{}" + b" " * 1_048_575, 413, "too large"),
    ],
    ids=[
        "chunked",
        "letters",
        "underscore",
        "plus",
        "negative",
        "past-int-digit-limit",
        "seventeen-digits",
        "sixteen-digits",
        "one-byte-over",
    ],
)
def test_webhook_refuses_bodies_it_cannot_frame_or_that_are_too_large(
    webhook: tuple[TriggerEngine, FakeRuns, str, str],
    framing: list[str],
    body: bytes,
    status: int,
    error: str,
) -> None:
    engine, runs, url, token = webhook
    headers = ["Host: 127.0.0.1", f"Authorization: Bearer {token}", *framing]

    answer = _raw_post(url, headers, body)

    assert answer[0] == status
    assert error in answer[1]["error"]
    assert runs.started == []
    assert engine.store.events() == []


def test_webhook_accepts_a_body_of_exactly_one_mebibyte(
    webhook: tuple[TriggerEngine, FakeRuns, str, str],
) -> None:
    _, runs, url, token = webhook
    body = b'{"ref": "main"}' + b" " * (1_048_576 - 15)
    headers = ["Host: localhost", f"Authorization: Bearer {token}", f"Content-Length: {len(body)}"]

    status, payload = _raw_post(url, headers, body)

    assert (status, payload["status"]) == (202, "started")
    _wait_for(lambda: len(runs.started) == 1)
    assert runs.started[0].events[0]["payload"] == {"ref": "main"}


def test_webhook_handles_at_most_eight_calls_at_once() -> None:
    server = _WebhookServer(("127.0.0.1", 0), cast(TriggerEngine, SimpleNamespace()))
    port = int(server.server_address[1])
    before = {thread.ident for thread in threading.enumerate()}
    serving = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
    )
    serving.start()

    def handlers() -> int:
        return sum(
            1
            for thread in threading.enumerate()
            if thread.ident not in before and "process_request_thread" in thread.name
        )

    clients: list[socket.socket] = []
    most = 0
    try:
        # Fifty callers that start a call and never finish its headers.
        for _ in range(50):
            client = socket.create_connection(("127.0.0.1", port), timeout=5)
            client.sendall(b"POST /rattish-hooks/x HTTP/1.1\r\nHost: 127.0.0.1\r\n")
            clients.append(client)
            most = max(most, handlers())
        watch_until = time.monotonic() + 0.5
        while time.monotonic() < watch_until:
            most = max(most, handlers())
            time.sleep(0.01)
        assert most == trigger_service.WEBHOOK_MAX_HANDLERS

        # Every caller past the limit is closed straight away, without an answer.
        waiting = list(clients)
        closed = 0
        give_up = time.monotonic() + 3
        while waiting and time.monotonic() < give_up:
            readable, _, _ = select.select(waiting, [], [], 0.1)
            for client in readable:
                waiting.remove(client)
                try:
                    data = client.recv(1)
                except ConnectionResetError:
                    data = b""
                assert data == b""
                closed += 1
        assert closed == 50 - trigger_service.WEBHOOK_MAX_HANDLERS
    finally:
        for client in clients:
            client.close()
        server.shutdown()
        server.server_close()
        serving.join(timeout=5)


@pytest.mark.parametrize("slow_part", ["headers", "body"])
def test_webhook_closes_a_call_that_trickles_past_its_time_limit(
    webhook: tuple[TriggerEngine, FakeRuns, str, str],
    monkeypatch: pytest.MonkeyPatch,
    slow_part: str,
) -> None:
    monkeypatch.setattr(trigger_service, "WEBHOOK_REQUEST_SECONDS", 1, raising=False)
    engine, runs, url, token = webhook
    parts = urlsplit(url)
    head = f"POST {parts.path} HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer {token}\r\n"
    if slow_part == "body":
        head += "Content-Length: 100\r\n\r\n"
        trickle = b'{"ref": "' + b"m" * 200
    else:
        trickle = b"X-Slow: " + b"a" * 200
    stop = threading.Event()

    with socket.create_connection((parts.hostname, parts.port), timeout=5) as connection:
        connection.sendall(head.encode("latin-1"))
        started = time.monotonic()

        def send_one_byte_at_a_time() -> None:
            # Each byte comes well inside any per-read timeout; only a limit on the
            # whole call can end this.
            for byte in trickle:
                if stop.wait(0.2):
                    return
                try:
                    connection.sendall(bytes([byte]))
                except OSError:
                    return

        sender = threading.Thread(target=send_one_byte_at_a_time, daemon=True)
        sender.start()
        received = b""
        try:
            while chunk := connection.recv(65536):
                received += chunk
        except (ConnectionResetError, TimeoutError):
            pass
        elapsed = time.monotonic() - started
        stop.set()
        sender.join(timeout=5)

    assert elapsed < 3
    if slow_part == "body":
        assert received.split(b" ", 2)[1] == b"408"
    else:
        assert received == b""
    assert runs.started == []
    assert engine.store.events() == []


def test_webhook_listener_only_opens_when_a_webhook_exists(data_dir: Path, source: Path) -> None:
    engine, _, _ = _engine(data_dir, enable_webhooks=True)
    engine.store.set_webhook_port(free_port())
    _cron(engine.store, source)
    engine.become_owner()
    assert engine._webhook_server is None
    engine._resign(wait_seconds=0)


def test_a_busy_webhook_port_is_reported(data_dir: Path, source: Path) -> None:
    with socket.socket() as blocker:
        blocker.bind(("127.0.0.1", 0))
        blocker.listen()
        port = blocker.getsockname()[1]
        engine, _, clock = _engine(data_dir, enable_webhooks=True)
        engine.store.set_webhook_port(port)
        engine.store.create(kind="webhook", source_path=source)
        engine.become_owner()
        try:
            status = scheduler_status(engine.store, now=clock())
            assert status["webhookListening"] is False
            assert f"127.0.0.1:{port}" in status["webhookError"]
        finally:
            engine._resign(wait_seconds=0)


def _failed_messages(store: TriggerStore, trigger_id: str) -> list[str]:
    return [item.message for item in store.events(trigger_id=trigger_id) if item.status == "failed"]


def test_a_busy_webhook_port_leaves_one_failed_entry_on_each_webhook_trigger_that_is_on(
    data_dir: Path, source: Path
) -> None:
    with socket.socket() as blocker:
        blocker.bind(("127.0.0.1", 0))
        blocker.listen()
        port = blocker.getsockname()[1]
        engine, _, clock = _engine(data_dir, enable_webhooks=True)
        engine.store.set_webhook_port(port)
        first, _ = engine.store.create(kind="webhook", source_path=source)
        second, _ = engine.store.create(kind="webhook", source_path=source)
        off, _ = engine.store.create(kind="webhook", source_path=source)
        engine.store.update(off.id, enabled=False)
        engine.become_owner()
        try:
            for _ in range(2):
                clock.advance(16)
                engine.tick()
            for record in (first, second):
                failed = _failed_messages(engine.store, record.id)
                assert len(failed) == 1
                assert failed[0].startswith(f"Can't start: Couldn't listen on 127.0.0.1:{port}: ")
            assert _failed_messages(engine.store, off.id) == []
        finally:
            engine._resign(wait_seconds=0)


def test_a_file_trigger_on_a_missing_folder_says_so_once_in_its_history(
    data_dir: Path, source: Path, tmp_path: Path
) -> None:
    watched = tmp_path / "watched"
    watched.mkdir()
    engine, _, clock = _engine(data_dir, enable_watchers=True)
    record, _ = engine.store.create(kind="file", source_path=source, config={"path": str(watched)})
    watched.rmdir()
    engine.become_owner()
    try:
        for _ in range(2):
            clock.advance(16)
            engine.tick()
        assert _failed_messages(engine.store, record.id) == [
            f"Can't start: Nothing to watch at {watched}."
        ]
        # The latest entry is reused after a restart too.
        engine.stop()
        engine, _, _ = _engine(data_dir, clock=clock, enable_watchers=True)
        engine.become_owner()
        assert len(_failed_messages(engine.store, record.id)) == 1
        assert engine.store.latest_event(record.id).count == 2

        # Once it is watched again, losing the folder again is a new entry after the
        # rewatch entry.
        watched.mkdir()
        clock.advance(16)
        engine.tick()
        assert record.id in engine._watches
        watched.rmdir()
        _wait_for(lambda: engine._a_watched_folder_went_away())
        clock.advance(1)
        engine.tick()
        watched.mkdir()
        clock.advance(16)
        engine.tick()
        watched.rmdir()
        _wait_for(lambda: engine._a_watched_folder_went_away())
        clock.advance(1)
        engine.tick()
        statuses = [item.status for item in engine.store.events(trigger_id=record.id)]
        assert statuses[:3] == ["failed", "missed", "failed"]
    finally:
        engine.stop()


def test_an_unreadable_schedule_says_so_once_in_its_history(data_dir: Path, source: Path) -> None:
    engine, _, clock = _engine(data_dir)
    trigger_id = _cron(engine.store, source)
    broken = json.dumps({"expression": "not a schedule", "timezone": "UTC"})
    with engine.store._transaction() as db:
        db.execute("UPDATE triggers SET config = ? WHERE id = ?", (broken, trigger_id))
    engine.become_owner()
    for _ in range(2):
        clock.advance(16)
        engine.tick()
    failed = _failed_messages(engine.store, trigger_id)
    assert failed == [f"Can't start: {engine._watch_errors[trigger_id]}"]
    engine._resign(wait_seconds=0)


def test_no_cant_start_entry_is_written_while_triggers_are_paused(
    data_dir: Path, source: Path, tmp_path: Path
) -> None:
    watched = tmp_path / "watched"
    watched.mkdir()
    engine, _, clock = _engine(data_dir, enable_watchers=True)
    record, _ = engine.store.create(kind="file", source_path=source, config={"path": str(watched)})
    watched.rmdir()
    engine.store.set_paused(True, now=clock())
    engine.become_owner()
    try:
        clock.advance(16)
        engine.tick()
        assert _failed_messages(engine.store, record.id) == []

        engine.store.set_paused(False, now=clock())
        clock.advance(16)
        engine.tick()
        assert _failed_messages(engine.store, record.id) == [
            f"Can't start: Nothing to watch at {watched}."
        ]
    finally:
        engine.stop()


def test_only_one_scheduler_owns_triggers_and_a_standby_takes_over(
    data_dir: Path, source: Path
) -> None:
    fast = {"poll_seconds": 0.02, "standby_seconds": 0.02}
    first = TriggerEngine(
        data_dir, owner="background", runner=FakeRuns(), enable_webhooks=False, **fast
    )
    second = TriggerEngine(data_dir, owner="app", runner=FakeRuns(), enable_webhooks=False, **fast)
    first.start()
    try:
        _wait_for(lambda: first.is_owner)
        second.start()
        time.sleep(0.15)
        assert second.is_owner is False
        status = scheduler_status(first.store)
        assert status["running"] is True
        assert status["owner"] == "background"

        first.stop()
        _wait_for(lambda: second.is_owner)
        _wait_for(lambda: scheduler_status(second.store)["owner"] == "app")
    finally:
        first.stop()
        second.stop()
    assert scheduler_status(second.store)["running"] is False


def test_status_says_not_running_after_a_crash(data_dir: Path) -> None:
    engine, _, clock = _engine(data_dir)
    engine.become_owner()
    assert scheduler_status(engine.store, now=clock())["running"] is True
    assert scheduler_status(engine.store, now=clock() + timedelta(seconds=300))["running"] is False


def test_runs_cut_off_by_a_crash_are_marked_interrupted(data_dir: Path, source: Path) -> None:
    first, runs, clock = _engine(data_dir, runs=FakeRuns(hold=True))
    trigger_id = _cron(first.store, source)
    first.become_owner()
    clock.advance(31)
    first.tick()
    _wait_for(lambda: len(runs.started) == 1)

    restarted, _, _ = _engine(data_dir, clock=clock)
    restarted.become_owner()

    newest = restarted.store.events(trigger_id=trigger_id)[0]
    assert newest.status == "interrupted"
    assert "before this run finished" in newest.message
    runs.release.set()
    _settled(first, runs, 1)


def test_downtime_is_shown_for_file_and_webhook_triggers(
    data_dir: Path, source: Path, tmp_path: Path
) -> None:
    watched = tmp_path / "watched"
    watched.mkdir()
    first, _, clock = _engine(data_dir)
    file_trigger, _ = first.store.create(
        kind="file", source_path=source, config={"path": str(watched)}, now=clock()
    )
    webhook_trigger, _ = first.store.create(kind="webhook", source_path=source, now=clock())
    first.become_owner()
    assert _statuses(first.store) == []

    clock.advance(600)
    restarted, _, _ = _engine(data_dir, clock=clock)
    restarted.become_owner()

    assert _statuses(restarted.store, file_trigger.id) == ["missed"]
    assert "File changes" in restarted.store.events(trigger_id=file_trigger.id)[0].message
    assert "Webhook calls" in restarted.store.events(trigger_id=webhook_trigger.id)[0].message


def test_a_quick_restart_reports_no_downtime(data_dir: Path, source: Path, tmp_path: Path) -> None:
    watched = tmp_path / "watched"
    watched.mkdir()
    first, _, clock = _engine(data_dir)
    record, _ = first.store.create(
        kind="file", source_path=source, config={"path": str(watched)}, now=clock()
    )
    first.become_owner()
    clock.advance(30)
    restarted, _, _ = _engine(data_dir, clock=clock)
    restarted.become_owner()
    assert _statuses(restarted.store, record.id) == []


def test_store_refuses_triggers_that_could_not_run(
    data_dir: Path, source: Path, tmp_path: Path
) -> None:
    store = TriggerStore(data_dir)
    needs_input = tmp_path / "needs" / "workflow.rattish"
    needs_input.parent.mkdir()
    needs_input.write_text(WORKFLOW_WITH_INPUT, encoding="utf-8")

    with pytest.raises(TriggerError, match="topic"):
        store.create(kind="webhook", source_path=needs_input)
    record, _ = store.create(kind="webhook", source_path=needs_input, inputs={"topic": "news"})
    assert record.inputs == {"topic": "news"}

    with pytest.raises(TriggerError, match="Nothing to watch"):
        store.create(kind="file", source_path=source, config={"path": "does/not/exist"})
    with pytest.raises(TriggerError, match="Debounce"):
        store.create(
            kind="file", source_path=source, config={"path": str(tmp_path), "debounceSeconds": 0}
        )
    with pytest.raises(TriggerError, match="Overlap"):
        store.create(kind="webhook", source_path=source, overlap="whenever")
    with pytest.raises(TriggerError, match="not found"):
        store.create(kind="webhook", source_path=tmp_path / "missing.rattish")


def test_relative_watch_paths_start_at_the_project(data_dir: Path, source: Path) -> None:
    (source.parent / "inbox").mkdir()
    record, _ = TriggerStore(data_dir).create(
        kind="file", source_path=source, config={"path": "inbox"}
    )
    assert record.config["path"] == str(source.parent / "inbox")


def test_broken_workflow_can_still_be_switched_off(data_dir: Path, source: Path) -> None:
    store = TriggerStore(data_dir)
    trigger_id = _cron(store, source)
    source.write_text("not rattish", encoding="utf-8")

    assert store.update(trigger_id, enabled=False).enabled is False
    with pytest.raises(TriggerError, match="Fix this workflow"):
        store.update(trigger_id, config={"expression": "0 0 * * *"})


def test_start_at_login_writes_and_removes_a_login_entry(
    data_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("PATH", "/run/agent/command-slots/bin:/opt/my tools:/usr/bin")
    assert login_status(data_dir)["enabled"] is False

    status = set_login_enabled(data_dir, True)

    assert status["enabled"] is True
    entry = Path(status["path"])
    assert entry.parent == tmp_path / "config" / "autostart"
    assert stat.S_IMODE(entry.stat().st_mode) == 0o600
    lines = entry.read_text(encoding="utf-8").splitlines()
    assert "Type=Application" in lines
    exec_line = next(line.removeprefix("Exec=") for line in lines if line.startswith("Exec="))
    arguments = shlex.split(exec_line)
    assert arguments[:2] == ["/usr/bin/env", "PATH=/opt/my tools:/usr/bin"]
    assert arguments[2:] == scheduler_command(data_dir)
    assert arguments[-5:] == ["rattish", "triggers", "start", "--data-dir", str(data_dir.resolve())]

    assert set_login_enabled(data_dir, False)["enabled"] is False
    assert not entry.exists()
    assert set_login_enabled(data_dir, False)["enabled"] is False


def test_login_entries_for_different_data_folders_do_not_collide(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    first = set_login_enabled(tmp_path / "profile-a", True)
    second = set_login_enabled(tmp_path / "profile-b", True)
    assert first["path"] != second["path"]
    assert Path(first["path"]).is_file() and Path(second["path"]).is_file()


def test_login_entry_prefers_the_app_managed_command(tmp_path: Path) -> None:
    root = tmp_path / "state"
    data = root / "gofer"
    trusted = root / ".gofer-trusted-bin" / "Raticode"
    trusted.parent.mkdir(parents=True)
    data.mkdir()
    trusted.write_text("#!/bin/sh\n", encoding="utf-8")
    assert scheduler_command(data)[0] == str(trusted)


def _json_cli(*arguments: str) -> dict[str, Any]:
    result = runner.invoke(app, ["rattish", "triggers", *arguments, "--format", "json"])
    assert result.exit_code == 0, result.output
    return cast(dict[str, Any], json.loads(result.output))


def test_cli_manages_triggers(
    data_dir: Path, source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    base = ("--data-dir", str(data_dir))
    created = _json_cli(
        "add", "cron", str(source), "--cron", "0 9 * * 1-5", "--timezone", "UTC",
        "--overlap", "queue", "--missed", "run_once", *base,
    )  # fmt: skip
    trigger = created["trigger"]
    assert trigger["config"] == {"expression": "0 9 * * 1-5", "timezone": "UTC"}
    assert trigger["overlap"] == "queue"
    assert trigger["missed"] == "run_once"
    assert trigger["nextRunAt"]
    assert created["scheduler"]["running"] is False
    assert created["token"] is None

    watched = tmp_path / "watched"
    watched.mkdir()
    file_trigger = _json_cli(
        "add", "file", str(source), "--path", str(watched), "--debounce", "1.5", *base
    )["trigger"]
    assert file_trigger["config"]["debounceSeconds"] == 1.5

    hook = _json_cli("add", "webhook", str(source), *base)
    assert hook["token"].startswith("rtw_")
    assert hook["trigger"]["webhookUrl"].startswith("http://127.0.0.1:")

    listed = _json_cli("list", str(source), *base)
    assert [item["kind"] for item in listed["triggers"]] == ["cron", "file", "webhook"]
    assert [item["summary"] for item in listed["triggers"]] == ["Weekdays at 9:00", "", ""]
    text = runner.invoke(app, ["rattish", "triggers", "list", str(source), *base]).output
    assert 'Weekdays at 9:00 (UTC)  cron="0 9 * * 1-5"' in text

    assert (
        _json_cli("update", trigger["id"], "--cron", "0 10 * * *", *base)["trigger"]["config"][
            "expression"
        ]
        == "0 10 * * *"
    )
    assert _json_cli("disable", trigger["id"], *base)["trigger"]["enabled"] is False
    assert _json_cli("enable", trigger["id"], *base)["trigger"]["enabled"] is True
    assert _json_cli("rotate-token", hook["trigger"]["id"], *base)["token"] != hook["token"]
    assert _json_cli("remove", trigger["id"], *base)["removed"] == trigger["id"]
    assert len(_json_cli("list", *base)["triggers"]) == 2

    assert _json_cli("login", "on", *base)["login"]["enabled"] is True
    assert _json_cli("status", *base)["login"]["enabled"] is True
    assert _json_cli("login", "off", *base)["login"]["enabled"] is False
    assert _json_cli("webhook-port", "9123", *base)["port"] == 9123


def test_cli_text_states_when_triggers_can_fire(data_dir: Path, source: Path) -> None:
    result = runner.invoke(
        app,
        [
            "rattish",
            "triggers",
            "add",
            "webhook",
            str(source),
            "--data-dir",
            str(data_dir),
        ],  # fmt: skip
    )
    assert result.exit_code == 0, result.output
    assert "Save this token now" in result.output
    assert "not running" in result.output
    assert "only while Raticode or its background scheduler is running" in result.output


def test_cli_reports_a_bad_schedule(data_dir: Path, source: Path) -> None:
    result = runner.invoke(
        app,
        [
            "rattish",
            "triggers",
            "add",
            "cron",
            str(source),
            "--cron",
            "nonsense",
            "--data-dir",
            str(data_dir),
        ],  # fmt: skip
    )
    assert result.exit_code == 1
    assert "five fields" in result.output


@pytest.mark.parametrize(
    ("value", "error"),
    [
        ("nameonly", "Input 'nameonly' must look like NAME=JSON."),
        ("=1", "Input '=1' must look like NAME=JSON."),
        ("day=notjson", "Input 'day' must be valid JSON."),
    ],
)
def test_cli_refuses_inputs_that_are_not_name_equals_json(
    data_dir: Path, source: Path, value: str, error: str
) -> None:
    base = ["--data-dir", str(data_dir), "--format", "json"]
    triggers = ["rattish", "triggers"]

    added = runner.invoke(app, [*triggers, "add", "webhook", str(source), "--input", value, *base])
    assert added.exit_code == 1, added.output
    assert json.loads(added.output) == {"ok": False, "error": error}
    assert TriggerStore(data_dir).list_triggers() == []

    record, _ = TriggerStore(data_dir).create(kind="webhook", source_path=source)
    updated = runner.invoke(app, [*triggers, "update", record.id, "--input", value, *base])
    assert updated.exit_code == 1, updated.output
    assert json.loads(updated.output) == {"ok": False, "error": error}
    assert TriggerStore(data_dir).get(record.id).inputs == {}


def test_cli_login_refuses_an_unknown_state_as_json(data_dir: Path) -> None:
    result = runner.invoke(
        app,
        ["rattish", "triggers", "login", "maybe", "--format", "json", "--data-dir", str(data_dir)],
    )

    assert result.exit_code == 2
    assert json.loads(result.output) == {"ok": False, "error": "Choose on, off, or status."}


def test_cli_history_shows_problems(data_dir: Path, source: Path) -> None:
    engine, runs, clock = _engine(data_dir, runs=FakeRuns(status="failed"))
    trigger_id = _cron(engine.store, source)
    engine.become_owner()
    clock.advance(31)
    engine.tick()
    _settled(engine, runs, 1)
    _wait_for(lambda: _statuses(engine.store, trigger_id) == ["failed"])

    result = runner.invoke(
        app, ["rattish", "triggers", "history", "--problems", "--data-dir", str(data_dir)]
    )

    assert result.exit_code == 0, result.output
    assert "failed" in result.output
    assert "Node hello exited with 1." in result.output


# --- Pausing every trigger at once -------------------------------------------------


def test_pausing_keeps_each_triggers_own_setting_and_resuming_restores_it(
    data_dir: Path, source: Path
) -> None:
    store = TriggerStore(data_dir)
    on = _cron(store, source)
    off = _cron(store, source, enabled=False)
    revision = store.revision()

    paused = store.set_paused(True, now=START)
    assert paused.paused is True
    assert paused.since == START.isoformat()
    assert store.revision() > revision
    assert {item.id: item.enabled for item in store.list_triggers()} == {on: True, off: False}
    # Pausing twice keeps the first start.
    assert store.set_paused(True, now=START + timedelta(hours=1)).since == START.isoformat()

    store.update(off, label="Still editable while paused")
    resumed = store.set_paused(False, now=START + timedelta(hours=2))
    assert resumed.paused is False
    assert resumed.windows == ((START.isoformat(), (START + timedelta(hours=2)).isoformat()),)
    assert {item.id: item.enabled for item in store.list_triggers()} == {on: True, off: False}
    assert store.set_paused(False) == resumed  # Resuming again changes nothing.
    assert scheduler_status(store)["paused"] is False


def test_cron_times_while_paused_are_skipped_and_never_caught_up(
    data_dir: Path, source: Path
) -> None:
    engine, runs, clock = _engine(data_dir)
    trigger_id = _cron(engine.store, source, missed="run_once")
    engine.become_owner()
    engine.tick()

    engine.store.set_paused(True, now=clock())
    status = scheduler_status(engine.store, now=clock())
    assert status["paused"] is True
    assert status["pausedAt"] == clock().isoformat()
    for _ in range(3):
        clock.advance(60)
        engine.tick()
    assert runs.started == []
    skipped = engine.store.events(trigger_id=trigger_id)
    assert [item.status for item in skipped] == ["skipped", "skipped", "skipped"]
    assert all("paused" in item.message for item in skipped)

    engine.store.set_paused(False, now=clock())
    engine.tick()
    assert runs.started == []  # Nothing to catch up, even with run_once.

    clock.advance(60)
    engine.tick()
    _settled(engine, runs, 1)
    assert len(runs.started) == 1
    assert _statuses(engine.store, trigger_id)[0] == "passed"
    assert engine.store.get(trigger_id).enabled is True


def test_a_pause_while_nothing_ran_still_counts_as_skipped_not_missed(
    data_dir: Path, source: Path
) -> None:
    first, _, clock = _engine(data_dir)
    trigger_id = _cron(first.store, source, missed="run_once", config=_EVERY_SEVEN_MINUTES)
    first.become_owner()
    first.tick()
    first._heartbeat(clock())
    first.store.set_paused(True, now=clock())

    # Nothing runs for an hour; the pause ends half way through.
    first.store.set_paused(False, now=clock() + timedelta(minutes=30))
    clock.advance(3600 + 240)
    restarted, runs, _ = _engine(data_dir, clock=clock)
    restarted.become_owner()
    restarted.tick()
    _settled(restarted, runs, 1)

    events = {item.status: item for item in restarted.store.events(trigger_id=trigger_id)}
    assert events["skipped"].count == 4  # 12:07, 12:14, 12:21, 12:28
    assert "paused" in events["skipped"].message
    assert events["missed"].count == 5  # 12:35 to 13:03
    assert len(runs.started) == 1  # run_once catches up a missed run, never a skipped one.


def test_paused_triggers_drop_file_changes_and_queued_runs(
    data_dir: Path, source: Path, tmp_path: Path
) -> None:
    watched = tmp_path / "watched"
    watched.mkdir()
    runs = FakeRuns(hold=True)
    engine, _, clock = _engine(data_dir, runs=runs)
    record, _ = engine.store.create(
        kind="file", source_path=source, config={"path": str(watched)}, now=clock()
    )
    cron_id = _cron(engine.store, source, overlap="queue")
    engine.become_owner()
    clock.advance(31)
    engine.tick()
    _wait_for(lambda: len(runs.started) == 1)
    clock.advance(60)
    engine.tick()
    assert _statuses(engine.store, cron_id) == ["queued", "running"]
    engine.note_file_change(record.id, "modified", watched / "a.txt")

    engine.store.set_paused(True, now=clock())
    clock.advance(1)
    engine.tick()
    assert _statuses(engine.store, cron_id)[0] == "skipped"
    assert engine._changes == {}
    engine.note_file_change(record.id, "modified", watched / "b.txt")
    assert engine._changes == {}

    runs.release.set()
    _wait_for(lambda: runs.finished == 1 and not engine._active)
    clock.advance(10)
    engine.tick()
    assert len(runs.started) == 1
    assert engine.store.get(record.id).enabled is True


def test_a_paused_webhook_refuses_calls_and_records_them_as_skipped(
    webhook: tuple[TriggerEngine, FakeRuns, str, str],
) -> None:
    engine, runs, url, token = webhook
    engine.store.set_paused(True)
    status, payload = _post(url, headers={"Authorization": f"Bearer {token}"})
    assert status == 409
    assert payload["status"] == "skipped"
    assert "paused" in payload["error"]
    assert runs.started == []
    assert engine.store.events()[0].status == "skipped"

    engine.store.set_paused(False)
    assert _post(url, headers={"Authorization": f"Bearer {token}"})[0] == 202


def test_cli_pauses_and_resumes_all_triggers(data_dir: Path, source: Path) -> None:
    base = ("--data-dir", str(data_dir))
    store = TriggerStore(data_dir)
    _cron(store, source)
    off = _cron(store, source, enabled=False)

    refused = runner.invoke(app, ["rattish", "triggers", "pause", *base])
    assert refused.exit_code == 2
    assert "--all" in refused.output
    assert store.pause_state().paused is False

    paused = _json_cli("pause", "--all", *base)
    assert paused["pause"]["paused"] is True
    assert paused["changed"] is True
    assert (paused["triggers"], paused["enabled"]) == (2, 1)
    assert _json_cli("pause", "--all", *base)["changed"] is False
    assert _json_cli("status", *base)["scheduler"]["paused"] is True

    listed = runner.invoke(app, ["rattish", "triggers", "list", *base])
    assert "All triggers are paused" in listed.output

    resumed = runner.invoke(app, ["rattish", "triggers", "resume", "--all", *base])
    assert resumed.exit_code == 0, resumed.output
    assert "1 of 2 triggers on" in resumed.output
    assert store.pause_state().paused is False
    assert store.get(off).enabled is False


def test_trigger_pause_api(data_dir: Path, source: Path) -> None:
    from gofer.ui.rattish_triggers import set_trigger_pause_payload, trigger_pause_payload

    _cron(TriggerStore(data_dir), source)
    assert trigger_pause_payload(data_dir)["pause"] == {"paused": False, "pausedAt": None}
    paused = set_trigger_pause_payload(data_dir, {"paused": True})
    assert paused["pause"]["paused"] is True
    assert paused["scheduler"]["paused"] is True
    assert (paused["triggers"], paused["enabled"]) == (1, 1)
    with pytest.raises(TriggerError, match="true or false"):
        set_trigger_pause_payload(data_dir, {"paused": "yes"})
    assert set_trigger_pause_payload(data_dir, {"paused": False})["pause"]["paused"] is False


def test_pause_payload_lists_triggers_that_are_on_but_not_starting(
    data_dir: Path, source: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from gofer.rattish import triggers as trigger_module
    from gofer.ui.rattish_triggers import set_trigger_pause_payload, trigger_pause_payload

    other = source.parent.parent / "other" / "workflow.rattish"
    other.parent.mkdir()
    other.write_text(WORKFLOW.replace("Trigger Test", "Limited"), encoding="utf-8")
    store = TriggerStore(data_dir)
    changed = _cron(store, source, label="Nightly report")
    limited = _cron(
        store, other, config={"expression": "0 9 * * *", "timezone": "UTC"}, daily_max_tokens=100
    )
    _cron(store, source, enabled=False)
    source.write_text(WORKFLOW.replace("echo hello", "echo changed"), encoding="utf-8")
    store.start_spend("run-1", limited, datetime.now(UTC))
    store.finish_spend("run-1", cost_usd=0.1, tokens=150)

    snapshots: list[str] = []
    take = trigger_module.take_snapshot

    def counted(path: str | Path, *args: Any, **kwargs: Any) -> Any:
        snapshots.append(str(path))
        return take(path, *args, **kwargs)

    monkeypatch.setattr(trigger_module, "take_snapshot", counted)
    needs = trigger_pause_payload(data_dir)["needsYou"]

    by_trigger = {item["triggerId"]: item for item in needs}
    assert {key: item["reason"] for key, item in by_trigger.items()} == {
        changed: "changed",
        limited: "daily_limit",
    }
    first, second = by_trigger[changed], by_trigger[limited]
    assert first["text"] == "Workflow changed since you approved it."
    assert (first["workflowName"], first["trigger"]) == ("Trigger Test", "Nightly report")
    assert first["since"] is not None
    assert second["text"] == (
        "Daily limit reached. This trigger's runs reached the daily limit: 150 of 100 tokens "
        "used today. New triggered starts are skipped until midnight (UTC)."
    )
    assert (second["workflowName"], second["trigger"]) == (
        "Limited",
        "Schedule · Every day at 9:00",
    )
    assert second["workflowId"] == store.get(limited).workflow_id
    # Each workflow is read once a poll, however many of its triggers are on.
    assert sorted(snapshots) == sorted({str(source.resolve()), str(other.resolve())})

    assert set_trigger_pause_payload(data_dir, {"paused": True})["needsYou"] == []


def test_pause_payload_names_unapproved_and_cant_start_triggers(
    data_dir: Path, source: Path, tmp_path: Path
) -> None:
    from gofer.ui.rattish_triggers import trigger_pause_payload

    store = TriggerStore(data_dir)
    unapproved = _cron(store, source, actor="agent")
    runs_edits = _cron(store, source, run_unapproved=True)
    watched = tmp_path / "inbox"
    watched.mkdir()
    record, _ = store.create(
        kind="file", source_path=source, config={"path": str(watched), "glob": "*.txt"}
    )
    store.add_event(
        record, status="failed", at=START, message="Can't start: The watched folder is gone."
    )
    source.write_text(WORKFLOW.replace("echo hello", "echo changed"), encoding="utf-8")

    by_trigger = {item["triggerId"]: item for item in trigger_pause_payload(data_dir)["needsYou"]}

    assert runs_edits not in by_trigger
    assert by_trigger[unapproved]["reason"] == "unapproved"
    assert by_trigger[unapproved]["text"] == "Waiting for you to approve this workflow version."
    assert by_trigger[unapproved]["since"] == store.get(unapproved).created_at
    # The file trigger's workflow changed too: approval comes first, as Open shows it.
    assert by_trigger[record.id]["reason"] == "changed"
    store.update(record.id, run_unapproved=True, actor="user")
    cant = {item["triggerId"]: item for item in trigger_pause_payload(data_dir)["needsYou"]}
    assert cant[record.id]["reason"] == "cant_start"
    assert cant[record.id]["text"] == "Can't start: The watched folder is gone."
    assert cant[record.id]["trigger"] == f"File change · {watched}"


def test_pause_payload_names_a_trigger_whose_files_changed_in_a_run(
    data_dir: Path, source: Path
) -> None:
    from gofer.rattish.triggers import iso
    from gofer.ui.rattish_triggers import trigger_pause_payload

    store = TriggerStore(data_dir)
    marked = _cron(store, source, label="Marked")
    unmarked = _cron(store, source, label="Unmarked")
    approval = store.approval(marked)
    assert approval is not None and approval.snapshot is not None
    at = START + timedelta(minutes=5)
    assert store.mark_changed_in_run(
        marked,
        approved_fingerprint=approval.snapshot.fingerprint,
        path=str(source),
        role="workflow",
        run_id="run-1",
        now=at,
    )

    by_trigger = {item["triggerId"]: item for item in trigger_pause_payload(data_dir)["needsYou"]}

    # The files on disk still match the approved version: only the run's mark stops it.
    assert unmarked not in by_trigger
    item = by_trigger[marked]
    assert item["reason"] == "changed_in_run"
    assert item["text"] == "Workflow changed since you approved it."
    assert item["since"] == iso(at)
    assert (item["workflowName"], item["trigger"]) == ("Trigger Test", "Marked")


def _limit_skip(store: TriggerStore, trigger_id: str, at: datetime) -> None:
    store.add_event(
        store.get(trigger_id),
        status="skipped",
        at=at,
        message=(
            "Daily limit reached. Triggered runs on this computer reached the daily limit: "
            "200 of 100 tokens used today. New triggered starts are skipped until midnight (UTC)."
        ),
    )


@pytest.fixture
def fixed_noon(monkeypatch: pytest.MonkeyPatch) -> datetime:
    """Pins the clock the list reads to START and this computer's time zone to UTC."""
    from gofer.rattish import triggers as trigger_module
    from gofer.ui import rattish_triggers

    monkeypatch.setattr(rattish_triggers, "utc_now", lambda: START)
    monkeypatch.setattr(trigger_module, "system_timezone", lambda: "UTC")
    return START


def test_pause_payload_names_triggers_stopped_by_the_computer_daily_limit(
    data_dir: Path, source: Path, fixed_noon: datetime
) -> None:
    from gofer.ui.rattish_triggers import trigger_pause_payload

    today = fixed_noon.replace(hour=0, minute=0, second=0)
    store = TriggerStore(data_dir)
    streak = _cron(store, source, label="Streak")
    broken = _cron(store, source, label="Broken")
    store.set_daily_budget(max_tokens=100)
    store.start_spend("run-1", streak, fixed_noon - timedelta(hours=3))
    store.finish_spend("run-1", cost_usd=None, tokens=200)
    # Yesterday's skip sits right before today's, yet a skip from yesterday never counts.
    for at in (today - timedelta(hours=1), today + timedelta(hours=9), today + timedelta(hours=10)):
        _limit_skip(store, streak, at)
    # A started run breaks the streak, so the skip before it isn't the since time.
    _limit_skip(store, broken, today + timedelta(hours=8))
    store.add_event(store.get(broken), status="passed", at=today + timedelta(hours=8, minutes=30))
    _limit_skip(store, broken, today + timedelta(hours=11))

    by_trigger = {item["triggerId"]: item for item in trigger_pause_payload(data_dir)["needsYou"]}

    assert {key: item["reason"] for key, item in by_trigger.items()} == {
        streak: "computer_daily_limit",
        broken: "computer_daily_limit",
    }
    assert by_trigger[streak]["text"] == (
        "Daily limit reached. Triggered runs on this computer reached the daily limit: "
        "200 of 100 tokens used today. New triggered starts are skipped until midnight (UTC)."
    )
    assert parse_iso(by_trigger[streak]["since"]) == today + timedelta(hours=9)
    assert parse_iso(by_trigger[broken]["since"]) == today + timedelta(hours=11)


def test_computer_daily_limit_has_no_since_when_the_newest_entry_is_not_a_limit_skip(
    data_dir: Path, source: Path, fixed_noon: datetime
) -> None:
    from gofer.ui.rattish_triggers import trigger_pause_payload

    today = fixed_noon.replace(hour=0, minute=0, second=0)
    store = TriggerStore(data_dir)
    ran_last = _cron(store, source, label="Ran last")
    no_history = _cron(store, source, label="No history")
    store.set_daily_budget(max_tokens=100)
    store.start_spend("run-1", ran_last, today + timedelta(hours=10))
    store.finish_spend("run-1", cost_usd=None, tokens=200)
    _limit_skip(store, ran_last, today + timedelta(hours=9))
    store.add_event(store.get(ran_last), status="passed", at=today + timedelta(hours=10))

    by_trigger = {item["triggerId"]: item for item in trigger_pause_payload(data_dir)["needsYou"]}

    assert by_trigger[ran_last]["reason"] == "computer_daily_limit"
    assert by_trigger[ran_last]["since"] is None
    assert by_trigger[no_history]["reason"] == "computer_daily_limit"
    assert by_trigger[no_history]["since"] is None
