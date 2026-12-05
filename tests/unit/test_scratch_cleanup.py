from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from gofer.rattish import run_service
from gofer.rattish.run_service import process_start_token
from gofer.ui import scratch_cleanup
from gofer.ui.rem_home_store import RemHomeStore
from gofer.ui.scratch_cleanup import (
    EVIDENCE_FOLDER,
    STALE_SECONDS,
    clean_stale_scratch,
    clear_turn_scratch,
)

DAY = STALE_SECONDS
DEAD_PID = 2147483647


def _folder(path: Path, *, age: float, size: int = 4096) -> Path:
    """A scratch folder whose newest file changed ``age`` seconds ago."""
    (path / "cache").mkdir(parents=True)
    data = path / "cache" / "blob"
    data.write_bytes(b"x" * size)
    stamp = time.time() - age
    for item in (data, path / "cache", path):
        os.utime(item, (stamp, stamp))
    return path


def _rem_run(
    data: Path, run_id: str, state: str, turn: str | None = None, finished_at: str | None = None
) -> None:
    RemHomeStore(data)
    body = {"id": run_id, "state": state, "active_turn_id": turn, "finished_at": finished_at}
    with sqlite3.connect(data / "rem-home.sqlite3") as db:
        db.execute(
            "INSERT INTO runs VALUES(?,?,?,?,?)",
            (run_id, "task", f"occurrence-{run_id}", state, json.dumps(body)),
        )


def _evidence(folder: Path, *, age: float) -> Path:
    """A shot.png in the turn folder's evidence folder, saved ``age`` seconds ago."""
    evidence = folder / EVIDENCE_FOLDER
    evidence.mkdir()
    shot = evidence / "shot.png"
    shot.write_bytes(b"png")
    stamp = time.time() - age
    for item in (shot, evidence, folder):
        os.utime(item, (stamp, stamp))
    return shot


def _workflow_record(data: Path, run_id: str, **fields: object) -> None:
    folder = data / "radish" / "runs" / "flow"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{run_id}.json").write_text(json.dumps({"run_id": run_id, **fields}))


def test_stale_folders_of_finished_turns_and_runs_are_removed(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    data = tmp_path / "data"
    _rem_run(data, "run-a", "succeeded", turn="turn-1")
    turn = _folder(data / "rem-work" / "turn-scratch" / "run-a-verify", age=2 * DAY)
    review = _folder(data / "rem-work" / "review-scratch" / "turn-1", age=2 * DAY)
    unknown = _folder(data / "rem-work" / "turn-scratch" / "gone-run-execute", age=2 * DAY)
    _workflow_record(data, "20261101T000000000000Z-aaaa", status="passed")
    finished = _folder(data / "run-scratch" / "20261101T000000000000Z-aaaa", age=2 * DAY)
    crashed_id = "20261101T000000000000Z-bbbb"
    _workflow_record(data, crashed_id, status="running", runner_pid=DEAD_PID)
    crashed = _folder(data / "run-scratch" / crashed_id, age=2 * DAY)
    orphan = _folder(data / "run-scratch" / "no-record", age=2 * DAY)

    with caplog.at_level(logging.INFO, logger=scratch_cleanup.log.name):
        result = clean_stale_scratch(data)

    for folder in (turn, review, unknown, finished, crashed, orphan):
        assert not folder.exists(), folder
    assert result.removed == 6
    assert result.kept == 0
    assert result.freed_bytes >= 6 * 4096
    assert "Removed 6 leftover sandbox scratch folder(s), freeing" in caplog.text
    # The parent folders stay for the next turns and runs.
    assert (data / "rem-work" / "turn-scratch").is_dir()
    assert (data / "run-scratch").is_dir()


def test_recent_folders_are_kept_even_without_a_live_owner(tmp_path: Path) -> None:
    data = tmp_path / "data"
    _rem_run(data, "run-a", "failed", turn="turn-1")
    turn = _folder(data / "rem-work" / "turn-scratch" / "run-a-execute", age=DAY - 60)
    review = _folder(data / "rem-work" / "review-scratch" / "turn-1", age=60)
    run = _folder(data / "run-scratch" / "no-record", age=DAY - 60)
    # An old folder holding one recently changed file is still in use.
    touched = _folder(data / "run-scratch" / "touched", age=2 * DAY)
    (touched / "cache" / "fresh").write_text("new")
    os.utime(touched / "cache", (time.time() - 2 * DAY,) * 2)

    result = clean_stale_scratch(data)

    assert all(folder.exists() for folder in (turn, review, run, touched))
    assert result.removed == 0 and result.freed_bytes == 0
    assert result.kept == 4


def test_old_folders_of_active_turns_and_runs_are_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = tmp_path / "data"
    _rem_run(data, "run-a", "executing", turn="turn-1")
    _rem_run(data, "run-b", "verifying", turn="turn-2")
    turn = _folder(data / "rem-work" / "turn-scratch" / "run-a-execute", age=3 * DAY)
    review = _folder(data / "rem-work" / "review-scratch" / "turn-2", age=3 * DAY)
    # A workflow run another live process runs (this test's parent process).
    parent = os.getppid()
    elsewhere = "20261101T000000000000Z-cccc"
    _workflow_record(
        data,
        elsewhere,
        status="running",
        runner_pid=parent,
        runner_start=process_start_token(parent),
    )
    other_process = _folder(data / "run-scratch" / elsewhere, age=3 * DAY)
    # A run this process is running, whose record isn't saved yet.
    here = "20261101T000000000000Z-dddd"
    monkeypatch.setattr(run_service, "_active_rattish_ids", {here})
    this_process = _folder(data / "run-scratch" / here, age=3 * DAY)

    result = clean_stale_scratch(data)

    assert all(folder.exists() for folder in (turn, review, other_process, this_process))
    assert result.removed == 0 and result.kept == 4


def test_a_managed_workflow_run_record_in_its_project_counts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = tmp_path / "data"
    root = tmp_path / "project" / ".raticode" / "flow"
    (root / "logs").mkdir(parents=True)
    parent = os.getppid()
    run_id = "20261101T000000000000Z-eeee"
    (root / "logs" / f"{run_id}.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "status": "running",
                "runner_pid": parent,
                "runner_start": process_start_token(parent),
            }
        )
    )
    workflow = SimpleNamespace(managed=True, workflow_root=root)
    monkeypatch.setattr(
        "gofer.rattish.workspaces.list_registered_workflows",
        lambda *, registry_dir=None: (workflow,),
    )
    active = _folder(data / "run-scratch" / run_id, age=3 * DAY)
    stale = _folder(data / "run-scratch" / "20261101T000000000000Z-ffff", age=3 * DAY)

    result = clean_stale_scratch(data)

    assert active.exists() and not stale.exists()
    assert result.removed == 1 and result.kept == 1


def test_unreadable_records_keep_folders(tmp_path: Path) -> None:
    data = tmp_path / "data"
    turn = _folder(data / "rem-work" / "turn-scratch" / "run-a-execute", age=3 * DAY)
    (data / "rem-home.sqlite3").write_text("not a database")
    run_id = "20261101T000000000000Z-gggg"
    folder = data / "radish" / "runs" / "flow"
    folder.mkdir(parents=True)
    (folder / f"{run_id}.json").write_text("{broken")
    run = _folder(data / "run-scratch" / run_id, age=3 * DAY)

    result = clean_stale_scratch(data)

    assert turn.exists() and run.exists()
    assert result.removed == 0 and result.kept == 2


def test_links_are_removed_without_following_them(tmp_path: Path) -> None:
    data = tmp_path / "data"
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_text("mine")
    stale = _folder(data / "run-scratch" / "no-record", age=3 * DAY)
    (stale / "link").symlink_to(outside, target_is_directory=True)
    os.utime(stale / "link", (time.time() - 3 * DAY,) * 2, follow_symlinks=False)
    os.utime(stale, (time.time() - 3 * DAY,) * 2)
    # A linked scratch root is left alone.
    (data / "rem-work").mkdir(parents=True)
    (data / "rem-work" / "turn-scratch").symlink_to(outside, target_is_directory=True)

    result = clean_stale_scratch(data)

    assert not stale.exists()
    assert (outside / "keep").read_text() == "mine"
    assert result.removed == 1


def test_an_ended_runs_evidence_stays_for_thirty_days(tmp_path: Path) -> None:
    data = tmp_path / "data"
    clock = time.time()
    turns = data / "rem-work" / "turn-scratch"
    shots = {}
    for days in (29, 31):
        ended = datetime.fromtimestamp(clock - days * DAY, UTC).isoformat()
        _rem_run(data, f"run-{days}", "succeeded", finished_at=ended)
        # A cache the turn left behind beside its evidence.
        folder = _folder(turns / f"run-{days}-execute", age=2 * DAY)
        shots[days] = _evidence(folder, age=days * DAY)
    # A paused run has no finish time: its evidence counts from its last change.
    _rem_run(data, "run-paused", "paused")
    paused = _evidence(_folder(turns / "run-paused-execute", age=2 * DAY), age=2 * DAY)
    # A deleted run's thread is gone, so its evidence goes with the rest.
    deleted = _evidence(_folder(turns / "gone-run-execute", age=2 * DAY), age=2 * DAY)

    result = clean_stale_scratch(data, now=clock)

    assert shots[29].read_bytes() == b"png" and paused.exists()
    # The rest of a kept folder still goes after a day.
    assert not (turns / "run-29-execute" / "cache").exists()
    assert not (turns / "run-paused-execute" / "cache").exists()
    assert not (turns / "run-31-execute").exists()
    assert not deleted.parent.parent.exists()
    assert result.removed == 2 and result.kept == 2


def test_a_turn_end_keeps_only_real_evidence(tmp_path: Path) -> None:
    turns = tmp_path / "data" / "rem-work" / "turn-scratch"
    kept = _folder(turns / "run-a-execute", age=60)
    shot = _evidence(kept, age=60)
    (kept / "claude-1000").mkdir()
    (kept / "claude-1000" / "diff").write_text("x")
    clear_turn_scratch(kept)
    assert [p.name for p in kept.iterdir()] == [EVIDENCE_FOLDER] and shot.exists()

    # An empty evidence folder leaves nothing behind.
    empty = _folder(turns / "run-b-execute", age=60)
    (empty / EVIDENCE_FOLDER).mkdir()
    clear_turn_scratch(empty)
    assert not empty.exists()

    # An evidence link to another folder is removed without touching what it names.
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_text("mine")
    linked = _folder(turns / "run-c-execute", age=60)
    (linked / EVIDENCE_FOLDER).symlink_to(outside, target_is_directory=True)
    clear_turn_scratch(linked)
    assert not linked.exists() and (outside / "keep").read_text() == "mine"


def test_no_scratch_folders_is_a_quiet_no_op(tmp_path: Path) -> None:
    result = clean_stale_scratch(tmp_path / "missing")
    assert (result.removed, result.kept, result.freed_bytes) == (0, 0, 0)
    assert not (tmp_path / "missing").exists()


def _old(*paths: Path, age: float = 3 * DAY) -> None:
    stamp = time.time() - age
    for path in paths:
        os.utime(path, (stamp, stamp), follow_symlinks=False)


needs_permissions = pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0, reason="root ignores folder permissions"
)


def test_a_recent_cache_beside_old_evidence_stays(tmp_path: Path) -> None:
    data = tmp_path / "data"
    clock = time.time()
    ended = datetime.fromtimestamp(clock - 10 * DAY, UTC).isoformat()
    _rem_run(data, "run-a", "succeeded", finished_at=ended)
    folder = _folder(data / "rem-work" / "turn-scratch" / "run-a-execute", age=60 * 60)
    _evidence(folder, age=10 * DAY)
    _old(folder / "cache", age=60 * 60)

    result = clean_stale_scratch(data, now=clock)

    assert (folder / "cache" / "blob").exists()
    assert (folder / EVIDENCE_FOLDER / "shot.png").exists()
    assert result.removed == 0 and result.kept == 1 and result.freed_bytes == 0


def test_a_bad_finish_time_counts_from_the_evidence(tmp_path: Path) -> None:
    data = tmp_path / "data"
    clock = time.time()
    turns = data / "rem-work" / "turn-scratch"
    for days in (29, 31):
        _rem_run(data, f"run-{days}", "succeeded", finished_at="last Tuesday")
        _evidence(_folder(turns / f"run-{days}-execute", age=2 * DAY), age=days * DAY)

    result = clean_stale_scratch(data, now=clock)

    assert (turns / "run-29-execute" / EVIDENCE_FOLDER / "shot.png").exists()
    assert not (turns / "run-31-execute").exists()
    assert result.removed == 1 and result.kept == 1


def test_an_active_run_whose_body_is_not_json_keeps_its_folder(tmp_path: Path) -> None:
    data = tmp_path / "data"
    RemHomeStore(data)
    with sqlite3.connect(data / "rem-home.sqlite3") as db:
        db.execute(
            "INSERT INTO runs VALUES(?,?,?,?,?)",
            ("run-a", "task", "occurrence-run-a", "executing", "{not json"),
        )
    folder = _folder(data / "rem-work" / "turn-scratch" / "run-a-execute", age=3 * DAY)

    result = clean_stale_scratch(data)

    assert folder.exists()
    assert result.removed == 0 and result.kept == 1


def test_a_workflow_run_record_that_is_a_list_keeps_its_folder(tmp_path: Path) -> None:
    data = tmp_path / "data"
    run_id = "20261101T000000000000Z-hhhh"
    records = data / "radish" / "runs" / "flow"
    records.mkdir(parents=True)
    (records / f"{run_id}.json").write_text(json.dumps([{"run_id": run_id}]))
    folder = _folder(data / "run-scratch" / run_id, age=3 * DAY)

    result = clean_stale_scratch(data)

    assert folder.exists()
    assert result.removed == 0 and result.kept == 1


def test_unlisted_workflows_keep_run_scratch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    data = tmp_path / "data"

    def broken(*, registry_dir: Path | None = None) -> tuple[object, ...]:
        raise OSError("registry unreadable")

    monkeypatch.setattr("gofer.rattish.workspaces.list_registered_workflows", broken)
    folder = _folder(data / "run-scratch" / "20261101T000000000000Z-iiii", age=3 * DAY)

    with caplog.at_level(logging.WARNING, logger=scratch_cleanup.log.name):
        result = clean_stale_scratch(data)

    assert folder.exists()
    assert result.removed == 0 and result.kept == 1
    assert "Couldn't list workflow run records" in caplog.text


def test_without_a_rem_store_an_old_turn_folder_goes(tmp_path: Path) -> None:
    data = tmp_path / "data"
    folder = _folder(data / "rem-work" / "turn-scratch" / "run-a-execute", age=3 * DAY)
    assert not (data / "rem-home.sqlite3").exists()

    result = clean_stale_scratch(data)

    assert not folder.exists()
    assert result.removed == 1 and result.kept == 0
    assert not (data / "rem-home.sqlite3").exists()


@needs_permissions
def test_a_part_that_cannot_be_removed_keeps_the_folder(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    data = tmp_path / "data"
    folder = _folder(data / "run-scratch" / "no-record", age=3 * DAY)
    locked = folder / "locked"
    locked.mkdir()
    (locked / "held").write_text("x")
    _old(locked / "held", locked, folder)
    locked.chmod(0)
    try:
        with caplog.at_level(logging.WARNING, logger=scratch_cleanup.log.name):
            result = clean_stale_scratch(data)
        assert folder.exists() and locked.exists()
        # What could go went: the cache beside the locked part.
        assert not (folder / "cache").exists()
    finally:
        locked.chmod(0o700)
    assert (locked / "held").read_text() == "x"
    assert result.removed == 0 and result.kept == 0
    assert result.freed_bytes >= 4096
    assert f"Couldn't fully remove the scratch folder {folder}" in caplog.text


def test_cleanup_failures_do_not_stop_startup_or_the_sweep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def fail(*_: object, **__: object) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(scratch_cleanup, "clean_stale_scratch", fail)
    with caplog.at_level(logging.WARNING, logger=scratch_cleanup.log.name):
        thread = scratch_cleanup.start_scratch_cleanup(tmp_path / "data")
        thread.join(timeout=10)
    assert not thread.is_alive()
    assert "Couldn't clean up leftover sandbox scratch folders" in caplog.text
    monkeypatch.undo()

    caplog.clear()
    monkeypatch.setattr("gofer.utils.git_quarantine.recover_abandoned", fail)
    data = tmp_path / "data"
    folder = _folder(data / "run-scratch" / "no-record", age=3 * DAY)
    with caplog.at_level(logging.WARNING, logger=scratch_cleanup.log.name):
        result = clean_stale_scratch(data)
    assert not folder.exists() and result.removed == 1
    assert "Couldn't copy back git objects left by stopped turns" in caplog.text


def test_organization_leftovers_and_project_check_folders(tmp_path: Path) -> None:
    data = tmp_path / "data"
    # A folder the removed Organizations feature left behind.
    old_org = _folder(data / "organization-scratch" / "turn-1-a", age=3 * DAY)
    # A project check's folder belongs to its own sweep.
    check = _folder(data / "run-scratch" / "check-abc", age=3 * DAY)
    # A recent evidence folder keeps its turn folder, but an old loose file beside it goes.
    evidence = scratch_cleanup.evidence_folder(data, "run-a")
    assert evidence == data / "rem-work" / "turn-scratch" / "run-a-execute" / EVIDENCE_FOLDER
    _rem_run(data, "run-a", "paused")
    turn = evidence.parent
    turn.mkdir(parents=True)
    (turn / "notes.txt").write_text("old")
    _evidence(turn, age=2 * DAY)
    _old(turn / "notes.txt")

    result = clean_stale_scratch(data)

    assert not old_org.exists() and check.exists()
    assert not (turn / "notes.txt").exists() and (evidence / "shot.png").exists()
    assert result.removed == 1 and result.kept == 1


@needs_permissions
def test_unreadable_scratch_roots_and_evidence(tmp_path: Path) -> None:
    data = tmp_path / "data"
    root = data / "run-scratch"
    folder = _folder(root / "no-record", age=3 * DAY)
    root.chmod(0)
    try:
        result = clean_stale_scratch(data)
    finally:
        root.chmod(0o700)
    assert folder.exists() and (result.removed, result.kept) == (0, 0)

    # Evidence that can't be listed counts as none at turn end: the turn's cache goes,
    # and only what the turn can't delete stays.
    turn = _folder(data / "rem-work" / "turn-scratch" / "run-b-execute", age=60)
    _evidence(turn, age=60)
    (turn / EVIDENCE_FOLDER).chmod(0)
    try:
        clear_turn_scratch(turn)
    finally:
        (turn / EVIDENCE_FOLDER).chmod(0o700)
    assert not (turn / "cache").exists()
    assert [p.name for p in turn.iterdir()] == [EVIDENCE_FOLDER]
