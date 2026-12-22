"""Reading a Codex turn's image views from its session log (codex_rollout).

Codex writes each session to ``$CODEX_HOME/sessions/YYYY/MM/DD/rollout-<time>-<thread
id>.jsonl``. These tests build that tree in a fake CODEX_HOME and check what
``image_views`` takes from a log and which log ``session_log`` picks.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

from gofer.subscriptions import codex_rollout

THREAD = "019b0a4e-7c2d"


def log_path(home: Path, day: str, time: str, thread: str = THREAD) -> Path:
    year, month, date = day.split("-")
    folder = home / "sessions" / year / month / date
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"rollout-{day}T{time}-{thread}.jsonl"


def event(payload: Any) -> str:
    return json.dumps({"type": "event_msg", "payload": payload}) + "\n"


def view(kind: str, turn: str | None, item: dict[str, Any]) -> str:
    payload: dict[str, Any] = {"type": kind, "thread_id": THREAD, "item": item}
    if turn is not None:
        payload["turn_id"] = turn
    return event(payload)


def test_only_the_latest_turns_finished_views_come_back_with_decoded_paths(tmp_path: Path):
    home = tmp_path / "codex-home"
    log = log_path(home, "2026-12-11", "09-15-02")
    lines = [
        json.dumps({"type": "session_meta", "payload": {"id": THREAD}}) + "\n",
        event({"type": "task_started", "turn_id": "t1"}),
        view(
            "item_completed",
            "t1",
            {"type": "ImageView", "id": "view-t1", "path": "file:///shots/earlier.png"},
        ),
        event({"type": "task_started", "turn_id": "t2"}),
        # A line Codex was still writing when the turn's traces were read.
        '{"type":"event_msg","payload":{"type":"item_completed","item":{"type":"ImageView",'
        '"path":"file:///shots/cut\n',
        # A record whose payload isn't an object.
        json.dumps({"type": "event_msg", "payload": "ImageView task_started"}) + "\n",
        # The view started but hadn't finished.
        view(
            "item_started",
            "t2",
            {"type": "ImageView", "id": "view-started", "path": "file:///shots/started.png"},
        ),
        view(
            "item_completed",
            "t2",
            {"type": "ImageView", "id": "view-url", "path": "file:///shots/My%20Screen.png"},
        ),
        # No turn ID of its own and no id: it belongs to the turn that last started.
        view("item_completed", None, {"type": "ImageView", "path": "/shots/plain path.png"}),
        view("item_completed", "t2", {"type": "ImageView", "id": "view-empty", "path": ""}),
    ]
    log.write_text("".join(lines), encoding="utf-8")

    def trace(trace_id: str, path: str) -> dict[str, Any]:
        return {
            "kind": "tool",
            "id": trace_id,
            "title": "View image",
            "category": "read",
            "detail": path,
            "input": json.dumps({"path": path}),
            "status": "completed",
            "phase": "result",
        }

    assert codex_rollout.image_views(home, THREAD) == [
        trace("view-url", "/shots/My Screen.png"),
        trace("codex-image-view-2", "/shots/plain path.png"),
    ]


def test_session_log_refuses_a_thread_id_that_could_leave_the_sessions_folder(tmp_path: Path):
    home = tmp_path / "codex-home"
    real = log_path(home, "2026-12-11", "09-15-02", thread="x")
    real.write_text("", encoding="utf-8")
    assert codex_rollout.session_log(home, "x") == real
    # A file the glob would reach if "../x" went into it unchecked.
    decoy = real.parent / "rollout-2026-12-11T09-15-02-.."
    decoy.mkdir()
    (decoy / "x.jsonl").write_text(
        view("item_completed", None, {"type": "ImageView", "path": "/a.png"})
    )
    assert codex_rollout.session_log(home, "../x") is None
    assert codex_rollout.image_views(home, "../x") == []


def test_session_log_picks_the_newest_real_log_and_skips_a_symlinked_one(tmp_path: Path):
    home = tmp_path / "codex-home"
    older = log_path(home, "2026-12-01", "08-00-00")
    older.write_text("", encoding="utf-8")
    newer = log_path(home, "2026-12-10", "08-00-00")
    newer.write_text("", encoding="utf-8")
    assert codex_rollout.session_log(home, THREAD) == newer

    # A link whose name sorts newest, pointing at a file outside the sessions folder.
    outside = tmp_path / "outside.jsonl"
    outside.write_text("", encoding="utf-8")
    log_path(home, "2026-12-12", "23-59-59").symlink_to(outside)
    assert codex_rollout.session_log(home, THREAD) == newer

    # With only the link there, there's no log.
    older.unlink()
    newer.unlink()
    assert codex_rollout.session_log(home, THREAD) is None


@pytest.mark.skipif(
    sys.platform == "win32" or not hasattr(os, "geteuid") or os.geteuid() == 0,
    reason="needs POSIX permissions and a user that can't read past them",
)
def test_an_unreadable_session_log_gives_no_views(tmp_path: Path):
    home = tmp_path / "codex-home"
    log = log_path(home, "2026-12-11", "09-15-02")
    log.write_text(
        event({"type": "task_started", "turn_id": "t1"})
        + view("item_completed", "t1", {"type": "ImageView", "path": "/shots/a.png"}),
        encoding="utf-8",
    )
    assert len(codex_rollout.image_views(home, THREAD)) == 1
    log.chmod(0)
    try:
        assert codex_rollout.image_views(home, THREAD) == []
    finally:
        log.chmod(0o600)
