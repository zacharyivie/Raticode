"""The images a Codex turn looked at, read from its session log.

``codex exec --json`` reports commands, edits, MCP calls and web searches, but nothing
for the ``view_image`` tool: the model sees the picture and the JSON stream says
nothing (checked with codex-cli 0.156.1). Codex's own session log, the rollout file
under ``$CODEX_HOME/sessions/YYYY/MM/DD/rollout-<time>-<thread id>.jsonl``, records each
one as an ``item_completed`` event whose item is ``{"type": "ImageView", "path":
"file:///..."}``, tagged with its turn's ID.

``image_views`` turns the latest turn's views into tool traces like the ones the JSON
stream gives other tools, so what reads a turn's traces, such as the screenshot review
(``rem_ui_review.opened``), sees a Codex reviewer open an image as it sees a Claude Code
reviewer's Read.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from gofer.utils.logging import get_logger

log = get_logger(__name__)

# A Codex thread ID, as `thread.started` names it; nothing that could widen the glob.
THREAD_ID = re.compile(r"^[A-Za-z0-9-]{1,128}$")
# The most image views one turn reports, and the most of a session log read for them.
MAX_VIEWS = 200
MAX_LOG_BYTES = 512 * 1024 * 1024
TITLE = "View image"


def codex_home(env: dict[str, str] | None = None) -> Path:
    """The CODEX_HOME a turn with ``env`` ran with: its account's folder, else Codex's own."""
    named = (env or {}).get("CODEX_HOME") or os.environ.get("CODEX_HOME")
    return Path(named) if named else Path.home() / ".codex"


def session_log(home: Path, thread_id: str) -> Path | None:
    """The newest session log of ``thread_id`` under ``home``, or None."""
    if not THREAD_ID.match(thread_id):
        return None
    try:
        found = [
            path
            for path in (home / "sessions").glob(f"*/*/*/rollout-*-{thread_id}.jsonl")
            if path.is_file() and not path.is_symlink()
        ]
    except OSError:
        return None
    return max(found, key=lambda path: path.name, default=None)


def file_path(value: Any) -> str:
    """A view's ``path`` as a file system path: Codex writes a ``file://`` URL."""
    if not isinstance(value, str) or not value:
        return ""
    if value.startswith("file://"):
        return unquote(urlparse(value).path)
    return value


def image_views(home: Path, thread_id: str) -> list[dict[str, Any]]:
    """The images the thread's latest turn viewed, as finished ``View image`` tool traces.

    Empty when the log is missing or unreadable: a turn without one has no views to add.
    """
    log_file = session_log(home, thread_id)
    if log_file is None:
        return []
    turn = ""
    views: list[tuple[str, dict[str, Any]]] = []
    read = 0
    try:
        with log_file.open("rb") as handle:
            for raw in handle:
                read += len(raw)
                if read > MAX_LOG_BYTES:
                    break
                # Most records are messages and model output; only these two matter.
                if b'"task_started"' not in raw and b'"ImageView"' not in raw:
                    continue
                try:
                    record = json.loads(raw)
                except ValueError:
                    continue
                payload = record.get("payload") if isinstance(record, dict) else None
                if not isinstance(payload, dict):
                    continue
                if payload.get("type") == "task_started":
                    turn = str(payload.get("turn_id") or "")
                    continue
                item = payload.get("item")
                if payload.get("type") != "item_completed" or not isinstance(item, dict):
                    continue
                path = file_path(item.get("path"))
                if item.get("type") == "ImageView" and path:
                    views.append((str(payload.get("turn_id") or turn), {**item, "path": path}))
    except OSError:
        log.warning("Couldn't read Codex's session log %s", log_file, exc_info=True)
        return []
    return [
        {
            "kind": "tool",
            "id": str(item.get("id") or f"codex-image-view-{index}"),
            "title": TITLE,
            "category": "read",
            "detail": item["path"],
            "input": json.dumps({"path": item["path"]}, ensure_ascii=False),
            "status": "completed",
            "phase": "result",
        }
        for index, (owner, item) in enumerate(views)
        if not turn or owner == turn
    ][-MAX_VIEWS:]
