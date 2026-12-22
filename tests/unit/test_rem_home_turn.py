"""TurnRunner streams one Rem worker turn and cleans up its folders before it finishes.

RemHome._turn builds a turn's options and hands them to a TurnRunner. The runner reads
the home's source, steering and store when it uses them, and the module loads without
importing rem_home, which imports it.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import pytest

import gofer
from gofer.ui.chat_sessions import ResendRequired
from gofer.ui.rem_home import RemHome
from gofer.ui.rem_home_turn import TurnRunner
from tests.unit.test_rem_home import home as home


def test_the_turn_runner_module_loads_without_rem_home():
    # The same sources this test imports, not whichever copy the interpreter finds.
    source_root = str(Path(gofer.__file__).resolve().parents[1])
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join([source_root, os.environ.get("PYTHONPATH", "")]),
    }
    loaded = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, gofer.ui.rem_home_turn; print('gofer.ui.rem_home' in sys.modules)",
        ],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    assert loaded.stdout.strip() == "False", loaded.stdout + loaded.stderr


def _transcript(home: RemHome) -> list[tuple[str, str]]:
    # The thread's saved entries; this test makes no run or thread record to read them by.
    with home.store.read() as db:
        rows = db.execute(
            "SELECT body FROM thread_messages WHERE thread=? ORDER BY seq", ("thread-1",)
        ).fetchall()
    return [(json.loads(r[0])["kind"], json.loads(r[0])["body"]) for r in rows]


def _runner(home: RemHome, tmp_path: Path, turn_id: str) -> TurnRunner:
    scratch = tmp_path / "scratch"
    background = tmp_path / "background"
    scratch.mkdir()
    background.mkdir()
    (scratch / "cache.txt").write_text("temp")
    (background / "background.json").write_text("{}")
    run = {"id": "run-1", "epoch": 0, "config": {}, "recipe": {"type": "reminder"}}
    return TurnRunner(
        home,
        run,
        "execute",
        threading.Event(),
        identity="thread-1",
        turn_id=turn_id,
        config={"provider": "no-accounts-provider"},
        messages=[{"id": "m1", "role": "user", "body": "Rem: Do it"}],
        instructions="Follow the task contract.",
        workflow={"remResources": {"mcpServers": []}, "remReportTheme": {"format": "html"}},
        root=tmp_path,
        permission=None,
        scratch=scratch,
        evidence=None,
        background_dir=background,
    )


def test_a_turn_uses_the_source_the_home_has_when_it_runs_and_clears_its_folders(
    home: RemHome,
    tmp_path: Path,
):
    runner = _runner(home, tmp_path, "turn-1")
    calls: list[dict[str, Any]] = []

    async def replaced(**kwargs: Any):
        calls.append(kwargs)
        yield {"type": "thought", "text": "Looking"}
        yield {"type": "final", "message": {"body": "Done"}}

    # Set after the runner was built: the turn still streams from it.
    home.source = replaced
    emitted: list[dict[str, Any]] = []
    runner.worker(emitted.append)

    assert runner.finished.is_set()
    assert not runner.failures
    # Steering opens the stream with its own "turn" event.
    assert [e["type"] for e in runner.events] == ["turn", "thought", "final"]
    assert [e["type"] for e in emitted] == ["turn", "thought", "final"]
    assert calls[0]["agent_instructions"] == "Follow the task contract."
    assert calls[0]["trusted_scratch_dir"] == tmp_path / "scratch"
    assert _transcript(home) == [("thought", "Looking"), ("final", "Done")]
    assert not (tmp_path / "scratch").exists()
    assert not (tmp_path / "background").exists()


def test_a_turn_whose_source_fails_records_the_error_and_still_clears_its_folders(
    home: RemHome,
    tmp_path: Path,
):
    runner = _runner(home, tmp_path, "turn-2")

    async def broken(**kwargs: Any):
        raise RuntimeError("provider app crashed")
        yield {}

    home.source = broken
    emitted: list[dict[str, Any]] = []
    runner.worker(emitted.append)

    assert runner.finished.is_set()
    assert [str(e) for e in runner.failures] == ["provider app crashed"]
    assert emitted[-1] == {"type": "error", "error": "provider app crashed"}
    assert _transcript(home) == [("error", "provider app crashed")]
    assert not (tmp_path / "scratch").exists()
    assert not (tmp_path / "background").exists()


def _turn_log(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == "gofer.ui.rem_home_turn"]


@pytest.mark.parametrize(
    "refusal",
    [
        "This message was already sent to the provider session",
        "The previous turn ended without a native session ID. "
        "Edit and resend the message to start a new provider session safely.",
    ],
)
def test_a_turn_its_provider_session_refuses_logs_one_warning_without_a_traceback(
    home: RemHome, tmp_path: Path, caplog: pytest.LogCaptureFixture, refusal: str
):
    runner = _runner(home, tmp_path, "turn-refused")

    async def refused(**kwargs: Any):
        raise ResendRequired(refusal)
        yield {}

    home.source = refused
    caplog.set_level(logging.DEBUG, logger="gofer")
    emitted: list[dict[str, Any]] = []
    runner.worker(emitted.append)

    records = _turn_log(caplog)
    [warning] = [r for r in records if r.levelno == logging.WARNING]
    assert not [r for r in records if r.levelno >= logging.ERROR]
    assert warning.exc_info is None
    line = warning.getMessage()
    assert "turn-refused" in line and "thread-1" in line and refusal in line
    # The turn still fails the same way: the error reaches the thread and the caller.
    assert emitted[-1] == {"type": "error", "error": refusal}
    assert _transcript(home) == [("error", refusal)]


def test_an_unexpected_turn_failure_still_logs_an_error_with_its_traceback(
    home: RemHome, tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    runner = _runner(home, tmp_path, "turn-crashed")

    async def broken(**kwargs: Any):
        raise RuntimeError("provider app crashed")
        yield {}

    home.source = broken
    caplog.set_level(logging.DEBUG, logger="gofer")
    runner.worker(lambda event: None)

    records = _turn_log(caplog)
    [error] = [r for r in records if r.levelno >= logging.ERROR]
    assert not [r for r in records if r.levelno == logging.WARNING]
    assert error.exc_info and error.exc_info[0] is RuntimeError, "the traceback is kept"
    assert "turn-crashed" in error.getMessage()


@pytest.mark.parametrize(
    ("role", "sandboxed"),
    [("execute", True), ("verify", True), ("execute", False), ("verify", False)],
)
def test_a_turn_with_a_background_file_keeps_the_evidence_in_its_run_folder(
    home: RemHome,
    tmp_path: Path,
    role: str,
    sandboxed: bool,
):
    """The background file goes in the run's folder for the role, the same folder a
    sandboxed turn uses for scratch and both roles keep screenshots in (evidence/).
    Removing the background file at the turn's end must leave the evidence."""
    folder = tmp_path / f"run-1-{role}"
    evidence = folder / "evidence"
    evidence.mkdir(parents=True)
    (folder / "background-0123456789abcdef.json").write_text("{}")
    (folder / "cache.txt").write_text("temp")
    shot = evidence / "board.png"
    shot.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
    run = {"id": "run-1", "epoch": 0, "config": {}, "recipe": {"type": "reminder"}}
    runner = TurnRunner(
        home,
        run,
        role,
        threading.Event(),
        identity="thread-1",
        turn_id=f"turn-{role}-{sandboxed}",
        config={"provider": "no-accounts-provider"},
        messages=[{"id": "m1", "role": "user", "body": "Rem: Do it"}],
        instructions="Follow the task contract.",
        workflow={"remResources": {"mcpServers": []}, "remReportTheme": {"format": "html"}},
        root=tmp_path,
        permission=None,
        # An unsandboxed turn has no scratch folder but may still save evidence there.
        scratch=folder if sandboxed else None,
        evidence=evidence if sandboxed else None,
        background_dir=folder,
    )

    async def replaced(**kwargs: Any):
        yield {"type": "final", "message": {"body": f"Done: [board.png](<{shot}>)"}}

    home.source = replaced
    runner.worker(lambda event: None)

    assert runner.finished.is_set() and not runner.failures
    assert shot.read_bytes().startswith(b"\x89PNG")
    assert sorted(p.name for p in folder.iterdir()) == ["evidence"]


def test_a_turn_with_a_background_file_and_no_evidence_removes_its_run_folder(
    home: RemHome,
    tmp_path: Path,
):
    folder = tmp_path / "run-1-verify"
    (folder / "evidence").mkdir(parents=True)
    (folder / "background-0123456789abcdef.json").write_text("{}")
    run = {"id": "run-1", "epoch": 0, "config": {}, "recipe": {"type": "reminder"}}
    runner = TurnRunner(
        home,
        run,
        "verify",
        threading.Event(),
        identity="thread-1",
        turn_id="turn-empty",
        config={"provider": "no-accounts-provider"},
        messages=[{"id": "m1", "role": "user", "body": "Rem: Do it"}],
        instructions="Follow the task contract.",
        workflow={"remResources": {"mcpServers": []}, "remReportTheme": {"format": "html"}},
        root=tmp_path,
        permission=None,
        scratch=None,
        evidence=None,
        background_dir=folder,
    )

    async def replaced(**kwargs: Any):
        yield {"type": "final", "message": {"body": "Done"}}

    home.source = replaced
    runner.worker(lambda event: None)
    assert not folder.exists()


def test_a_turn_keeps_its_thoughts_while_another_write_holds_rems_database(
    home: RemHome,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
):
    """A busy database delays saving the thread; it neither fails the turn nor loses entries.

    Another connection holds the write lock while the worker thinks, past the store's
    retries, as self-work, reviews and other workers did when this failed with "database
    is locked". The thoughts wait in the runner and are saved with the final reply once
    the lock is free.
    """
    runner = _runner(home, tmp_path, "turn-3")
    # Gives up quickly, as the store does after its retries when a write holds on longer.
    home.store.busy_timeout = 0.05
    home.store.lock_wait = 0.2
    holder = sqlite3.connect(home.store.path, timeout=0)
    holder.execute("BEGIN IMMEDIATE")

    async def thinking(**kwargs: Any):
        for step in range(20):
            yield {"type": "thought", "text": f"Step {step}"}
        # The twentieth thought tried to save the batch while the lock was held.
        holder.rollback()
        yield {"type": "final", "message": {"body": "Done"}}

    home.source = thinking
    emitted: list[dict[str, Any]] = []
    try:
        with caplog.at_level(logging.DEBUG, logger="gofer"):
            runner.worker(emitted.append)
    finally:
        holder.close()

    assert not runner.failures
    assert emitted[-1]["type"] == "final"
    assert _transcript(home) == [
        *(("thought", f"Step {step}") for step in range(20)),
        ("final", "Done"),
    ]
    assert any("keeps 20 thread entries" in r.getMessage() for r in caplog.records)
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING or r.exc_info]
