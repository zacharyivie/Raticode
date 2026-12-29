"""Use Raticode from a paired phone: Rem, workflows, source control, settings and usage.

Nothing here runs unless the user turns on "Use Raticode from this phone" in
Paired devices. It is off by default and requires thread sync. Every operation
calls the same desktop service the window uses, with that service's validation
and approval policies, so the phone gains no authority the desktop UI lacks.

The phone never sends paths. Projects are named by the IDs in the phone's
catalog; Rem tasks, runs, threads and workflows by their desktop IDs. Workflows are
viewed, run, stopped, resumed and run again (see ``workflows.py``); their triggers can be
turned on or off and all paused at once. The only workflow edit is Use this model after
Try another model on its test set (``workflow_tests.py``), which writes a step's
provider and model through the editor.
A run can take typed inputs from the phone's Run form; the desktop checks them
against the workflow's input schema, and the phone guard screens them first like
any other request text. Workflow secrets never go to the phone.
Source control is a read-only status view of open projects (``source_control.py``),
and the file explorer browses their folders and opens files read-only
(``file_explorer.py``). The phone's own browser sees the window's open web tabs and
can send a page to a new background tab there (``phone_browser.py``); Rem's browser
tools stay desktop-only.
Results are projections for the phone screens, without paths, credentials,
grants or provider configuration.

Rem's chat has its own file channel per phone (``files_thread``). The phone
uploads attachments on it, and the desktop offers it files Rem's replies name,
read from an open project or the Second Brain folder. It is not a shared thread.
Tapping a file link in a reply asks for that file directly (``files.link``);
no model is involved, and the link must be in a message Rem or an agent wrote.
The files under a group of replies are asked for by the group's first message; Rem's
replies in that group count as that message.
Files attached to the user's messages, from the desktop window or any phone, are
offered on the same channel when the phone asks for one by message and
attachment ID (``rem.attachment``), so each device can show every attachment.
Phones that opted in to Rem chat alerts poll ``rem.notices`` for Rem's replies and
task updates to their own requests; the phone decides what an alert shows. A phone
that turned on further alert switches names them in ``include``, and the desktop
decides which tasks count, from Rem's chat and self-work.

"Let this phone wake this computer" is a second opt-in on top of this one (``wake.py``).
While it is on, ``overview`` adds this computer's network card hardware address as
``wake_mac``, so the phone can send a Wake-on-LAN packet when the desktop is asleep.

``rem.tidy`` tidies a dictation with the model chosen in desktop Settings. It
answers ``pending`` at once, so the request leaves the phone's queue, and the
tidied words follow as a second result for the same request when the model is
done. Neither device stores the words; a failure answers with the heard text.

While RT Computer Use is on in Feature Preview, the phone is its remote
(``phone_computer.py``): it sees whether Rem is using the computer, answers the
approvals and questions on the on-screen bar, resumes Rem after a takeover, and stops
it. It never clicks, types or sees the screen through Rem's tools.

Excluded on purpose: editing, renaming or deleting files, terminals, driving the
browser (pages, input, Rem's browser tools and its profiles) or the computer (Rem's
RT Computer Use tools), pairing, provider
credentials, skill and MCP server definitions, workflow editing other than Use this model,
workflow secrets, and settings that widen what agents may do.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import math
import mimetypes
import os
import re
import sqlite3
import stat
import tempfile
import time
import unicodedata
from collections.abc import Callable
from contextvars import ContextVar
from datetime import datetime
from functools import cache
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid4, uuid5

from gofer.devices import app_log
from gofer.devices.files import MAX_FILE, FileTarget
from gofer.devices.registry import PairingError
from gofer.devices.tailnet import is_tailnet_address
from gofer.devices.wake import clean_address, hardware_address, private_ipv4
from gofer.ui.file_mentions import (
    file_mentions,
    link_paths,
    message_linked_files,
    path_names,
    shown_paths,
)
from gofer.ui.rem_self_work_stats import VALUE_MAX as REPORT_VALUE_MAX
from gofer.utils.paths import get_data_dir
from gofer.utils.sql_ids import rows_for_ids

# Result bodies are JSON text split into parts. Escaping can at most double a
# part inside the record, which stays below the 65,536-byte record limit.
CHUNK = 24000
MAX_PARTS = 48
OFF = "Turn on Use Raticode from this phone in desktop Paired devices."


def _sign_in_field(state: Any) -> dict[str, Any]:
    """An account's device sign-in for the phone, as ``{"sign_in": ...}``, or nothing.

    Only a device sign-in reaches the phone with its link and one-time code: a
    sign-in started on the computer opens the computer's browser, and its page
    can't finish on the phone.
    """
    if not isinstance(state, dict) or state.get("mode") != "device":
        return {}
    url = state.get("url")
    seconds = state.get("seconds_left")
    return {
        "sign_in": {
            "state": _text(state.get("state"), 40),
            "url": url
            if isinstance(url, str) and url.startswith("https://") and len(url) <= 2048
            else "",
            "code": _text(state.get("code"), 64),
            "reason": _text(state.get("reason"), 600),
            "help": _text(state.get("help"), 400),
            "refused": state.get("refused") is True,
            "seconds_left": seconds if type(seconds) is int and 0 <= seconds <= 86400 else 0,
        }
    }


def _placement_suggestion(value: Any) -> dict[str, Any] | None:
    """A paired desktop offered to waiting work (gofer.core.placement_suggestion), bounded.

    ``pick`` says whether Run there is offered; without it ``grant`` says what the owner
    would grant first. Never a path or a target's details.
    """
    if not isinstance(value, dict):
        return None
    computer = _text(value.get("computer_id"), 64)
    if not computer:
        return None
    return {
        "computer_id": computer,
        "computer_name": _text(value.get("computer_name"), 150),
        "project": _text(value.get("project"), 200),
        "text": _text(value.get("text"), 400),
        "pick": value.get("pick") is True,
        "grant": _text(value.get("grant"), 400),
    }


def _usd(value: Any) -> float | None:
    if isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value):
        return round(float(value), 6)
    return None


def _api_cost_view(cost: Any) -> dict[str, Any] | None:
    """The usage page's API-price estimate for the phone, bounded. None from older code."""
    if not isinstance(cost, dict):
        return None
    total: dict[str, Any] = cost["total"] if isinstance(cost.get("total"), dict) else {}
    counts = (
        "calls",
        "priced_calls",
        "unpriced_calls",
        "unsplit_calls",
        "no_token_calls",
        "estimated_calls",
        "partial_calls",
    )
    return {
        "method": _text(cost.get("method"), 600),
        "prices_checked": _text(cost.get("prices_checked"), 20),
        "total": {
            "cost_usd": _usd(total.get("cost_usd")),
            "lower_bound": total.get("lower_bound") is True,
            **{name: _count(total.get(name)) for name in counts},
        },
        "providers": [
            {
                "provider": _text(p.get("provider"), 80),
                "profile": _text(p.get("profile"), 120) or None,
                "cost_usd": _usd(p.get("cost_usd")),
                "lower_bound": p.get("lower_bound") is True,
                "calls": _count(p.get("calls")),
                "unsplit_calls": _count(p.get("unsplit_calls")),
                "unpriced_calls": _count(p.get("unpriced_calls")),
                "unpriced_models": [_text(m, 120) for m in (p.get("unpriced_models") or [])[:6]],
            }
            for p in (cost.get("providers") or [])[:40]
            if isinstance(p, dict)
        ],
    }


def _verified_work_view(numbers: Any) -> dict[str, Any] | None:
    """Usage › Verified work for the phone, bounded. None from older code."""
    if not isinstance(numbers, dict):
        return None

    def share(value: Any) -> int | None:
        return int(value) if isinstance(value, int) and not isinstance(value, bool) else None

    def group(value: Any, keys: tuple[str, ...]) -> dict[str, Any]:
        found = value if isinstance(value, dict) else {}
        return {key: _count(found.get(key)) for key in keys}

    tokens: dict[str, Any] = numbers["tokens"] if isinstance(numbers.get("tokens"), dict) else {}
    check = numbers.get("project_check")
    repairs = numbers.get("repairs_per_ticket")
    return {
        "line": _text(numbers.get("line"), 160),
        **{
            key: _count(numbers.get(key))
            for key in ("accepted", "first_pass", "repairs", "accepted_by_hand", "finished")
        },
        "blocked": _count(numbers.get("blocked")),
        "first_pass_percent": share(numbers.get("first_pass_percent")),
        "blocked_percent": share(numbers.get("blocked_percent")),
        "repairs_per_ticket": float(repairs)
        if isinstance(repairs, int | float) and not isinstance(repairs, bool)
        else None,
        "blocked_causes": [
            {
                "cause": _text(c.get("cause"), 40),
                "label": _text(c.get("label"), 80),
                "tickets": _count(c.get("tickets")),
            }
            for c in (numbers.get("blocked_causes") or [])[:10]
            if isinstance(c, dict)
        ],
        "project_check": {
            **group(check, ("checked", "failed_first")),
            "failed_first_percent": share((check or {}).get("failed_first_percent"))
            if isinstance(check, dict)
            else None,
            # Left out for older code, so the phone doesn't show a 0 it never counted.
            **(
                {"flaky": _count(check.get("flaky"))}
                if isinstance(check, dict) and "flaky" in check
                else {}
            ),
        },
        "step_ins": group(
            numbers.get("step_ins"), ("total", "request_changes", "manual_moves", "tickets")
        ),
        "tokens": {
            # Token totals pass a million quickly, so they aren't capped like counts.
            "total": share(tokens.get("total")) or 0,
            "tickets": _count(tokens.get("tickets")),
            "per_accepted": share(tokens.get("per_accepted")),
            "partial": tokens.get("partial") is True,
        },
        "history_since": _text(numbers.get("history_since"), 40) or None,
    }


UPDATE_PHONE = (
    "This file is larger than 10 MB. Update Raticode on this phone to open files of any size."
)
OUTSIDE = "Only files in an open desktop project or the Second Brain can go to this phone."
SENSITIVE = (
    "This file may hold passwords, keys or sign-ins, so a link can't send it. "
    "Ask Rem for it by its full path if you want it on this phone."
)
_CANONICAL_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
# Files on one Rem chat message, in either direction.
REM_FILES = 8
# The newest chat messages rem.home sends a phone.
PHONE_WINDOW = 80
# A group of replies: the replies named on its root, its tasks and its files, and how much
# of one result its messages from outside the chat a phone holds may take.
REPLY_IDS_MAX = 200
REPLY_TASKS_MAX = 30
REPLY_FILES_MAX = 40
REPLY_EXTRAS_BUDGET = 300_000
# The conversation threads a phone lists.
REPLY_THREADS_MAX = 80
# The most Rems one listed conversation thread names to a phone.
REPLY_THREAD_REMS_MAX = 20
# The longest Rem chat search a phone may send, in characters.
REM_SEARCH_QUERY = 200
# Full file paths found in one Rem message's text, sent so the phone can link them.
MENTIONS = 32
# Phone alerts per read; older ones are counted, not sent.
REM_NOTICES = 8
# The alert switches a phone can name in rem.notices; the desktop decides what counts.
REM_NOTICE_FILTERS = ("needs_you", "finished", "proposals", "workflow")
# Report position, then "-" (the removed Organizations' place, or its old event position
# in a saved mark, which is ignored), then the workflow alert position. Marks from desktops
# before workflow alerts end after the middle place; the workflow position then starts
# from now.
_REM_NOTICE_MARK = re.compile(r"n1\.([0-9]{1,16})\.([0-9]{1,16}|-)(?:\.([0-9]{1,16}))?")
# Rem run states that end a task; a cancelled one was stopped by the person being told.
_REM_FINISHED = {"succeeded", "failed", "blocked", "outcome_unknown"}
_LOCAL_LINK = re.compile(r"\[([^\]]*)\]\(<?(?:file:|/|~/|[A-Za-z]:[\\/])[^)]*\)")
# Folders a phone alert's paths are checked against on disk while the desktop answers
# one phone request, beyond the home, data and temporary folders (_alert_roots).
_REQUEST_ROOTS: ContextVar[Callable[[], tuple[str, ...]] | None] = ContextVar(
    "_REQUEST_ROOTS", default=None
)
# Where a tapped file link came from: Rem's chat, a Rem task thread, a shared thread, or
# a ticket's Evidence (``message_id`` is then the file's ID in it).
LINK_SOURCES = frozenset({"rem", "rem_thread", "thread", "ticket"})
# The most evidence files a phone's ticket timeline lists.
PHONE_EVIDENCE_FILES = 60
LINK_LIMIT = 2048
# Characters the phone strips from file names; an offer must already be clean.
_HIDDEN = set("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")

_ACTIVITIES = [
    ("rem", "Rem"),
    ("workflows", "Workflows"),
    ("files", "Files"),
    ("search", "Search"),
    ("source-control", "Source control"),
    ("second-brain", "Second Brain"),
]
# Display and default choices only. Agent tools, browser permissions, execution
# mode, folders and keybindings stay desktop-only.
SETTINGS: list[dict[str, Any]] = [
    {
        "key": "appearance.theme",
        "group": "Appearance",
        "label": "Theme",
        "kind": "enum",
        "options": [["system", "System"], ["light", "Light"], ["dark", "Dark"]],
    },
    {
        "key": "appearance.reducedMotion",
        "group": "Appearance",
        "label": "Reduce motion",
        "kind": "enum",
        "options": [["system", "System"], ["on", "On"], ["off", "Off"]],
    },
    {
        "key": "general.initialActivity",
        "group": "General",
        "label": "Open Raticode to",
        "kind": "enum",
        "options": [list(item) for item in _ACTIVITIES],
    },
    {
        "key": "general.autosave",
        "group": "General",
        "label": "Save workflow edits automatically",
        "kind": "bool",
    },
    {
        "key": "general.checkForUpdates",
        "group": "General",
        "label": "Check for updates",
        "kind": "bool",
    },
    {
        "key": "general.archivedThreadRetention",
        "group": "General",
        "label": "Delete archived threads",
        "kind": "enum",
        "options": [
            ["never", "Never"],
            ["7", "After 7 days"],
            ["30", "After 30 days"],
            ["90", "After 90 days"],
        ],
    },
    {"key": "assistant.provider", "group": "Rem", "label": "Default provider", "kind": "provider"},
    {"key": "assistant.model", "group": "Rem", "label": "Default model", "kind": "model"},
    {"key": "assistant.effort", "group": "Rem", "label": "Default effort", "kind": "effort"},
    # One "<provider> account" picker per provider with accounts, added below.
    {
        "key": "assistant.defaultScope",
        "group": "Rem",
        "label": "New thread scope",
        "kind": "enum",
        "options": [["current-directory", "Current project"], ["global", "Global"]],
    },
    {
        "key": "assistant.autoHideThoughts",
        "group": "Rem",
        "label": "Hide thoughts after a reply",
        "kind": "bool",
    },
    {
        # Saved by the backend (providers.json), not the window, so a phone change
        # applies at once; see BACKEND_SETTINGS.
        "key": "commitMessage.stripCoAuthors",
        "group": "Rem",
        "label": "Remove Co-authored-by lines from commits",
        "kind": "bool",
    },
    {
        "key": "assistant.avatarEnabled",
        "group": "Rem",
        "label": "Show Rem's avatar",
        "kind": "bool",
    },
    {
        "key": "assistant.avatarAnimated",
        "group": "Rem",
        "label": "Animate Rem's avatar",
        "kind": "bool",
    },
    {
        "key": "memory.reportFormat",
        "group": "Reports",
        "label": "Report format",
        "kind": "enum",
        "options": [["md", "Markdown"], ["html", "HTML"], ["slides", "Slides"], ["pdf", "PDF"]],
    },
    {
        # The browser new web tabs and Rem's tabs open in. Rem's site rules, sign-in
        # sharing and approvals are browser settings the phone never sees or changes.
        # Values never change; older phones show whatever labels the desktop sends.
        "key": "browser.engine",
        "group": "Browser",
        "label": "Default browser for new tabs",
        "kind": "enum",
        "options": [
            ["raticode", "Raticode (chromium)"],
            ["firefox", "Firefox"],
            ["chrome", "Chrome"],
            ["edge", "Edge"],
        ],
    },
    {
        "key": "editor.fontSize",
        "group": "Editor",
        "label": "Font size",
        "kind": "number",
        "min": 10,
        "max": 24,
        "step": 1,
    },
    {
        "key": "editor.tabSize",
        "group": "Editor",
        "label": "Tab size",
        "kind": "number",
        "min": 1,
        "max": 8,
        "step": 1,
    },
    {"key": "editor.wordWrap", "group": "Editor", "label": "Word wrap", "kind": "bool"},
    {"key": "editor.minimap", "group": "Editor", "label": "Minimap", "kind": "bool"},
    {
        "key": "editor.markdownDefault",
        "group": "Editor",
        "label": "Open Markdown as",
        "kind": "enum",
        "options": [["preview", "Preview"], ["edit", "Editor"]],
    },
    {
        "key": "terminal.fontSize",
        "group": "Terminal",
        "label": "Font size",
        "kind": "number",
        "min": 8,
        "max": 28,
        "step": 0.5,
    },
    {
        "key": "terminal.cursorBlink",
        "group": "Terminal",
        "label": "Blinking cursor",
        "kind": "bool",
    },
    {
        "key": "terminal.scrollback",
        "group": "Terminal",
        "label": "Scrollback lines",
        "kind": "number",
        "min": 100,
        "max": 100000,
        "step": 100,
    },
]


def _account_settings() -> list[dict[str, Any]]:
    """Settings > Rem > <provider> account, for each provider that supports accounts."""
    from gofer.core.provider_accounts import adapters

    return [
        {
            "key": f"assistant.providerAccounts.{adapter.provider}",
            "group": "Rem",
            "label": f"{adapter.label} account",
            "kind": "provider_account",
            "provider": adapter.provider,
        }
        for adapter in adapters().values()
    ]


_effort_index = next(i for i, item in enumerate(SETTINGS) if item["key"] == "assistant.effort")
SETTINGS[_effort_index + 1 : _effort_index + 1] = _account_settings()
SETTING_KEYS = {item["key"]: item for item in SETTINGS}


def _commit_settings() -> dict[str, Any]:
    from gofer.core.provider_preferences import commit_message_preference

    return {"commitMessage.stripCoAuthors": commit_message_preference()["stripCoAuthors"] is True}


def _save_commit_settings(changes: dict[str, Any]) -> None:
    from gofer.core.provider_preferences import save_commit_message_preference

    save_commit_message_preference({"stripCoAuthors": changes["commitMessage.stripCoAuthors"]})


# Settings the backend keeps itself: (read, save) over their mirror keys. The phone sees
# them beside the window's settings, but a change is saved here instead of queued.
BACKEND_SETTINGS: dict[
    str, tuple[Callable[[], dict[str, Any]], Callable[[dict[str, Any]], None]]
] = {
    "commitMessage.stripCoAuthors": (_commit_settings, _save_commit_settings),
}
PENDING_SETTINGS = 20
logger = logging.getLogger(__name__)


class Refused(Exception):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code


def _result_json(value: Any) -> str:
    """ASCII JSON, so each character takes one byte of a desktop result."""
    return json.dumps(value, separators=(",", ":"), ensure_ascii=True)


def _text(value: Any, limit: int) -> str:
    return str(value or "")[:limit]


def _task_criteria(value: Any, stored: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The phone's Done when lines as a task's acceptance criteria.

    A line the phone sends back as it was shown keeps its criterion whole: its ID, who
    wrote it and any text past what the phone shows. A new or changed line is the user's.
    """
    if not isinstance(value, list) or len(value) > 40:
        raise Refused("invalid", "Done when takes up to 40 lines.")
    unused = list(stored)
    criteria: list[dict[str, Any]] = []
    for line in value:
        if not isinstance(line, str):
            raise Refused("invalid", "Each Done when line is text.")
        text = line.strip()
        if not text:
            continue
        kept = next(
            (
                c
                for c in unused
                if _text(c.get("description"), TASK_CRITERION_SHOWN).strip() == text
            ),
            None,
        )
        if kept is not None:
            unused.remove(kept)
            criteria.append(dict(kept))
        else:
            criteria.append({"description": text[:TASK_CRITERION_SHOWN], "authored_by": "user"})
    return criteria


def _read_due(conversation: dict[str, Any]) -> dict[str, Any]:
    """When Rem reads the unread messages it waits on, for the phone's countdown (rem_unread).

    Empty and 0 unless Rem waits with a countdown; never while the user types.
    """
    due = conversation.get("read_due_at") if conversation.get("turn_state") == "waiting" else None
    try:
        left = datetime.fromisoformat(str(due)).timestamp() - time.time() if due else 0.0
    except ValueError:
        due, left = None, 0.0
    return {"read_due_at": _text(due, 40), "read_in": max(0, math.ceil(left))}


# The phone's weekly chart is about 300 points wide; more readings than this add nothing.
_PHONE_BURNDOWN_POINTS = 120


def _weekly_burndown(chart: dict[str, Any]) -> dict[str, Any]:
    """An account card's weekly chart for the phone: its readings, start, reset and pace."""
    points = [
        {
            "observed_at": _text(r.get("observed_at"), 80),
            "used_percent": float(r["used_percent"]),
        }
        for r in chart.get("readings") or []
        if isinstance(r, dict)
        and isinstance(r.get("used_percent"), int | float)
        and not isinstance(r.get("used_percent"), bool)
    ]
    if len(points) > _PHONE_BURNDOWN_POINTS:
        step = (len(points) - 1) / (_PHONE_BURNDOWN_POINTS - 1)
        points = [points[round(i * step)] for i in range(_PHONE_BURNDOWN_POINTS)]
    pace: dict[str, Any] = chart["pace"] if isinstance(chart.get("pace"), dict) else {}
    count = chart.get("reading_count")
    return {
        "window_id": _text(chart.get("window_id"), 80),
        "label": _text(chart.get("label"), 160),
        "starts_at": _text(chart.get("starts_at"), 80),
        "resets_at": _text(chart.get("resets_at"), 80),
        "reading_count": count if isinstance(count, int) and not isinstance(count, bool) else 0,
        "readings": points,
        "pace": {
            "state": _text(pace.get("state"), 20),
            "runs_out_at": _text(pace.get("runs_out_at"), 80),
            "text": _text(pace.get("text"), 120),
        },
    }


def _draft_delta(
    conversation: dict[str, Any], since: Any, *, same_attempt: bool = True
) -> dict[str, Any]:
    """Rem's reply text written since the phone's last read, while Rem is replying.

    `reset` means the draft started over (a new attempt), so `text` is all of it.
    ``same_attempt`` is false when the reply started over since this phone's last read:
    the phone's text belongs to the earlier attempt even if the new one is longer.
    """
    replying = conversation.get("turn_state") == "replying"
    draft = _text(conversation.get("draft_reply"), 4000) if replying else ""
    offset = since if isinstance(since, int) and not isinstance(since, bool) else 0
    reset = not 0 <= offset <= len(draft) or (offset > 0 and not same_attempt)
    start = 0 if reset else offset
    return {
        "replying": replying,
        "turn_label": _text(conversation.get("turn_label"), 120) if replying else "",
        "start": start,
        "text": draft[start:],
        "length": len(draft),
        "reset": reset,
        # The reply attempt this text belongs to; the phone sends it back with its next read.
        "attempt": conversation.get("draft_attempt") if replying else None,
    }


_TICKET_ROLES = {"created", "worked", "updated"}


def _ticket_key(value: Any) -> str:
    from gofer.ui.rem_kanban import TICKET_KEY

    return value if isinstance(value, str) and TICKET_KEY.fullmatch(value) else ""


def _ticket_refs(value: Any) -> list[dict[str, str]]:
    """The board tickets a task card lists: what a run created, worked on or changed."""
    refs = []
    for ref in value if isinstance(value, list) else []:
        if not isinstance(ref, dict) or not _ticket_key(ref.get("key")):
            continue
        refs.append(
            {
                "ticket_id": _text(ref.get("ticket_id"), 128),
                "key": ref["key"],
                "title": _text(ref.get("title"), 200),
                "role": ref.get("role") if ref.get("role") in _TICKET_ROLES else "updated",
            }
        )
    return refs[:40]


def _ticket_index(index: Any, keys: set[str]) -> dict[str, dict[str, Any]]:
    """Board tickets by key, as they are now, for the ``keys`` this answer shows."""
    found: dict[str, dict[str, Any]] = {}
    for key, ticket in (index if isinstance(index, dict) else {}).items():
        if key not in keys or not _ticket_key(key) or not isinstance(ticket, dict):
            continue
        found[key] = {
            "ticket_id": _text(ticket.get("ticket_id"), 128),
            "key": key,
            "title": _text(ticket.get("title"), 200),
            "status": _text(ticket.get("status"), 20),
            "proposed": ticket.get("proposed") is True,
        }
    return found


def _search_parts(parts: Any, limit: int) -> list[dict[str, Any]]:
    """Plain and matched parts of a search snippet, at most ``limit`` characters in all."""
    kept: list[dict[str, Any]] = []
    for part in parts if isinstance(parts, list) else []:
        if not isinstance(part, dict) or limit <= 0:
            continue
        text = _text(part.get("text"), limit)
        limit -= len(text)
        kept.append({"text": text, "match": bool(part.get("match"))})
    return kept


def _search_view(found: dict[str, Any]) -> dict[str, Any]:
    """Rem chat search results for a phone: where each match is and a short snippet."""
    results = []
    for item in found.get("results") or []:
        result: dict[str, Any] = {
            "id": _text(item.get("id"), 128),
            "seq": int(item.get("seq") or 0),
            "role": "user" if item.get("role") == "user" else "rem",
            "created_at": _text(item.get("created_at"), 80),
            "where": _text(item.get("where"), 20),
            "snippet": _search_parts(item.get("snippet"), 400),
        }
        if item.get("kind") == "task_update":
            result["kind"] = "task_update"
        if item.get("title"):
            result["title"] = _search_parts(item["title"], 160)
        results.append(result)
    return {
        "query": _text(found.get("query"), REM_SEARCH_QUERY),
        "total": int(found.get("total") or 0),
        "results": results,
        "next": found.get("next") if type(found.get("next")) is int else None,
    }


def _shown_keys(messages: list[dict[str, Any]], tasks: list[dict[str, Any]]) -> set[str]:
    """Ticket keys in the messages and task summaries an answer carries."""
    from gofer.ui.rem_kanban import ticket_keys

    keys: set[str] = set()
    for message in messages:
        keys.update(ticket_keys(message.get("body")))
        keys.update(ticket_keys(message.get("details")))
        keys.update(r["key"] for r in (message.get("work") or {}).get("tickets") or [])
    for task in tasks:
        for run in (task.get("active_run"), task.get("last_run"), *(task.get("runs") or [])):
            keys.update(r["key"] for r in (run or {}).get("tickets") or [])
    return keys


def _checks(criteria: Any) -> dict[str, int]:
    items = [c for c in criteria or [] if isinstance(c, dict)]
    return {
        "passed": sum(1 for c in items if c.get("result") == "pass"),
        "failed": sum(1 for c in items if c.get("result") == "fail"),
        "total": len(items),
    }


CHECK_LIMIT = 40
CHECK_TEXT = 600
CHECK_EVIDENCE = 1500


def _check_details(criteria: Any) -> list[dict[str, str]]:
    """Each check of one run with its outcome and the reviewer's reason, bounded for phones.

    ``result`` is pass, fail or unknown. An unknown check with a reason was reviewed
    but left unresolved; one without a reason hasn't been checked yet.
    """
    details = []
    for item in [c for c in criteria or [] if isinstance(c, dict)][:CHECK_LIMIT]:
        result = item.get("result")
        details.append(
            {
                "id": _text(item.get("id"), 128),
                "description": _text(item.get("description"), CHECK_TEXT),
                "result": result if result in {"pass", "fail"} else "unknown",
                "evidence": _text(item.get("evidence"), CHECK_EVIDENCE),
            }
        )
    return details


NOTE_TEXT = 1500
NOTE_FILE = 500


def _review_notes(notes: Any) -> list[dict[str, str]]:
    """The review's notes on one run, bounded for phones like its checks.

    Notes are findings that never sent the work back: each has a severity (note, or
    should_fix after its one return), an axis (spec or standards), an optional file and
    the reviewer's explanation. Notes without an explanation are left out.
    """
    kept = []
    for item in [n for n in notes or [] if isinstance(n, dict)]:
        explanation = _text(item.get("explanation"), NOTE_TEXT)
        if not explanation.strip():
            continue
        kept.append(
            {
                "severity": _text(item.get("severity"), 20),
                "axis": _text(item.get("axis"), 20),
                "file": _text(item.get("file"), NOTE_FILE),
                "explanation": explanation,
            }
        )
    return kept[:CHECK_LIMIT]


def _loads_web_images(message: dict[str, Any]) -> bool:
    """Whether a Rem message's web images load on sight, by the desktop chat's rule.

    Only a reply that used web tools (the message or its result card has sources) loads
    them; elsewhere each one waits for a tap (RemHomeWorkspace.jsx's ``loadWebImages``).
    A phone that gets no answer treats the message as tap-to-load.
    """
    result = message.get("result")
    sources = result.get("sources") if isinstance(result, dict) else None
    own = message.get("sources")
    return bool((isinstance(own, list) and own) or (isinstance(sources, list) and sources))


def _rich_message(message: dict[str, Any]) -> dict[str, Any]:
    """A Rem message's details, follow-ups, timing and result card, bounded for phones.

    Every field is optional. The body still carries the whole answer and its links,
    so a phone that ignores these loses nothing it had before.
    """
    item: dict[str, Any] = {}
    if message.get("role") != "user":
        item["load_web_images"] = _loads_web_images(message)
    if isinstance(message.get("details"), str) and message["details"].strip():
        item["details"] = _text(message["details"], 6000)
    suggestions = message.get("suggestions")
    if isinstance(suggestions, list):
        kept = [_text(s, 120) for s in suggestions if isinstance(s, str) and s.strip()][:3]
        if kept:
            item["suggestions"] = kept
    meta = message.get("meta")
    if isinstance(meta, dict):
        seconds = meta.get("seconds")
        item["meta"] = {
            "provider": _text(meta.get("provider"), 40),
            "model": _text(meta.get("model"), 120),
            "seconds": float(seconds) if isinstance(seconds, (int, float)) else None,
        }
    result = message.get("result")
    if isinstance(result, dict):
        item["result"] = {
            "title": _text(result.get("title"), 160),
            "type": _text(result.get("type"), 40),
            "state": _text(result.get("state"), 40),
            "checks": {
                key: int((result.get("checks") or {}).get(key) or 0)
                for key in ("passed", "failed", "total")
            },
            # href is the path as it appears in the message's own link, which is what
            # files.link accepts; the phone never learns a path that isn't in the body.
            "artifacts": [
                {
                    "name": _text(a.get("name"), 160),
                    "title": _text(a.get("title"), 160),
                    "kind": _text(a.get("kind"), 12),
                    "size": int(a.get("size") or 0),
                    "href": _text(a.get("path"), 4096),
                }
                for a in (result.get("artifacts") or [])[:4]
                if isinstance(a, dict)
                and a.get("path")
                and str(a["path"]) in str(message.get("body") or "")
            ],
            "sources": [
                {
                    "url": _text(src.get("url"), 2048),
                    "title": _text(src.get("title"), 200),
                    "kind": _text(src.get("kind"), 12),
                }
                for src in (result.get("sources") or [])[:8]
                if isinstance(src, dict) and src.get("url")
            ],
            "thread_id": _text(result.get("thread_id"), 128),
        }
    return item


# Rem's decisions (rem_decisions.py): the changes a phone may make, and the statuses.
DECISION_ACTIONS = frozenset(
    {
        "use",
        "change",
        "edit",
        "replace",
        "reject",
        "reopen",
        "forget",
        "retire",
        "scan",
        "confirm_edit",
        "cancel_edit",
    }
)
# OK and Cancel on a change the user asked Rem for in chat; ``id`` is the edit's (E-n).
DECISION_EDIT_ACTIONS = frozenset({"confirm_edit", "cancel_edit"})
# queued: a request past a project's share of cards, with no card until one is settled.
DECISION_STATUSES = frozenset(
    {"queued", "pending", "provisional", "confirmed", "superseded", "rejected"}
)
# A chat card can also be withdrawn: the user forgot the question while it waited, so the
# list no longer has it and the card itself says so.
DECISION_CARD_STATUSES = DECISION_STATUSES | {"withdrawn"}
DECISION_KINDS = frozenset({"fact", "record", "memory"})
# A decision record's parts (rem_decision_records.RecordFields), as the phone sees and edits
# them: the text sections by length, and the lists of path globs and words.
DECISION_RECORD_TEXT = {"context": 1500, "options": 1500, "consequences": 1500, "check": 600}
DECISION_RECORD_LISTS = ("applies_to", "forbids", "signals")
DECISION_RECORD_ITEMS = 10
DECISION_RECORD_ITEM = 200
DECISION_SUPERSEDES = 5
# The JSON text of one rem.decisions answer stays well under MAX_PARTS * CHUNK.
DECISIONS_BUDGET = 900_000
DECISION_CHANGED = "This changed on the desktop. Look at it again, then choose."
# rem.task.edit with an expected_revision the task has moved past; the phone reads it again.
TASK_CHANGED = "This task changed on the computer. Here is its newest version."
# The phone's longest prompt and Done when line, the same as the rem.task view sends.
TASK_PROMPT_SHOWN = 8000
TASK_CRITERION_SHOWN = 600
# Plan with me (rem_plans): a plan's status, and how many plans one answer carries.
DECISION_PLAN_STATUSES = frozenset({"asking", "ready", "handed_back"})
DECISION_PLANS = 50


def _decision_plans(value: Any) -> list[dict[str, Any]]:
    """Each plan the phone groups questions under: its title and how many are answered.

    The project goes by name, never a folder path.
    """
    plans: list[dict[str, Any]] = []
    for plan in (value if isinstance(value, list) else [])[:DECISION_PLANS]:
        if not isinstance(plan, dict) or not _text(plan.get("id"), 16):
            continue
        status = plan.get("status")
        project = plan.get("project")
        plans.append(
            {
                "id": _text(plan.get("id"), 16),
                "title": _alert_text(plan.get("title"), 200),
                "goal": _alert_text(plan.get("goal"), 300),
                "project": _text(Path(project).name, 200) if isinstance(project, str) else "",
                "status": status if status in DECISION_PLAN_STATUSES else "asking",
                "answered": _count(plan.get("answered")),
                "total": _count(plan.get("total")),
                "waiting": _count(plan.get("waiting")),
                "queued": _count(plan.get("queued")),
            }
        )
    return plans


def _decision_evidence(value: Any) -> list[dict[str, str]]:
    """A recommendation's checked evidence; a file outside the project shows by name only."""
    return [
        {
            "kind": _text(item.get("kind"), 20),
            "ref": _alert_text(item.get("ref"), 500),
            "excerpt": _text(item.get("excerpt"), 500),
        }
        for item in (value if isinstance(value, list) else [])[:5]
        if isinstance(item, dict)
    ]


def _reference(referenced: dict[str, Any], identity: str) -> dict[str, Any]:
    """A reply banner's preview of the message it replies to, as a phone shows it."""
    if referenced.get("unavailable"):
        return {"id": identity, "unavailable": True}
    return {
        "id": identity,
        "role": _text(referenced.get("role"), 20),
        "body": _text(referenced.get("body"), 300),
        "created_at": _text(referenced.get("created_at"), 80),
        "kind": _text(referenced.get("kind"), 40),
        "title": _text(referenced.get("title"), 160),
        "files": max(0, min(int(referenced.get("files") or 0), 99)),
    }


def _reply_summary(value: Any) -> dict[str, Any] | None:
    """A root message's replies, as a phone shows them under it, or None.

    count and ids (oldest first) name the replies; tasks are the newest card of each task
    in the group with message_id, the card that started it, the most recently updated last;
    files are the files the group links, sent with it or saved, once each, opened like a
    linked file (``files.link``), each with the task_ids of the tasks whose messages show it.
    """
    if not isinstance(value, dict) or not isinstance(value.get("count"), int):
        return None
    ids = [_text(i, 128) for i in value.get("ids") or [] if isinstance(i, str)][:REPLY_IDS_MAX]
    tasks = [
        {
            **{
                key: _text(work.get(key), 160)
                for key in ("task_id", "run_id", "thread_id", "title", "type", "state")
            },
            "message_id": _text(work.get("message_id"), 128),
        }
        for work in value.get("tasks") or []
        if isinstance(work, dict)
    ][-REPLY_TASKS_MAX:]
    files = []
    for entry in value.get("files") or []:
        if not isinstance(entry, dict):
            continue
        href = str(entry.get("href") or entry.get("path") or "")
        if not href or len(href) > LINK_LIMIT:
            continue
        size = entry.get("size")
        task_ids = entry.get("task_ids")
        files.append(
            {
                "name": _text(entry.get("name") or Path(href).name, 160),
                "size": size if isinstance(size, int) and not isinstance(size, bool) else 0,
                "href": href,
                # The tasks whose messages show it, so the phone lists only the newest
                # tasks' files under the first message.
                "task_ids": [
                    _text(task, 128)
                    for task in (task_ids if isinstance(task_ids, list) else [])[:REPLY_TASKS_MAX]
                    if isinstance(task, str) and task
                ],
            }
        )
    return {
        "count": max(0, value["count"]),
        "ids": ids,
        "tasks": tasks,
        # The newest, past the limits: the tasks heard from last and the files shown last.
        "files": files[-REPLY_FILES_MAX:],
    }


def _conversation_threads(value: Any) -> list[dict[str, Any]]:
    """The conversation threads a phone lists (``rem_chat_replies.conversation_threads``)."""
    listed = []
    for item in value if isinstance(value, list) else []:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            continue
        rems = item.get("rems")
        listed.append(
            {
                "id": _text(item["id"], 128),
                "title": _text(item.get("title"), 200),
                "renamed": item.get("renamed") is True,
                "pinned": item.get("pinned") is True,
                "unread": item.get("unread") is True,
                # The user started it or replied in it; unread, it goes in For you.
                "involved": item.get("involved") is True,
                "for_you": item.get("for_you") is True,
                "running": item.get("running") is True,
                "replies": item["replies"] if isinstance(item.get("replies"), int) else 0,
                "seq": item.get("seq"),
                "latest_id": _text(item.get("latest_id"), 128),
                "updated_at": _text(item.get("updated_at"), 64),
                # "user" or the ID of the Rem that wrote its first message, and every Rem
                # that wrote in it.
                "started_by": _text(item.get("started_by"), 64),
                "rems": [
                    _text(rem, 64)
                    for rem in (rems if isinstance(rems, list) else [])[:REPLY_THREAD_REMS_MAX]
                    if isinstance(rem, str) and rem
                ],
            }
        )
    # The desktop lists every pinned thread however old, so the unpinned ones go first.
    pins = sum(1 for item in listed if item["pinned"])
    room = REPLY_THREADS_MAX - min(pins, REPLY_THREADS_MAX)
    kept = []
    for item in listed:
        if item["pinned"] or room > 0:
            room -= 0 if item["pinned"] else 1
            kept.append(item)
    return kept[:REPLY_THREADS_MAX]


def _decision_card(value: Any) -> dict[str, Any] | None:
    """The question a task update brings the user, bounded for the chat card, or None.

    A fallback card (Raticode's own, when Rem's request couldn't be used) has no ID and
    no recommendation: only the question, what the worker found and an unchecked answer.
    """
    if not isinstance(value, dict):
        return None
    if value.get("fallback"):
        return {
            "fallback": True,
            "title": _text(value.get("title"), 160),
            "question": _text(value.get("question"), 500),
            "found": _alert_text(value.get("found"), 1200),
            "candidate": _text(value.get("candidate"), 1000),
        }
    identity = _text(value.get("id"), 64)
    if not identity:
        return None
    status = value.get("status")
    return {
        "id": identity,
        "topic": _text(value.get("topic"), 80),
        "question": _text(value.get("question"), 500),
        "recommended": _text(value.get("recommended"), 1000),
        "why": _text(value.get("why"), 300),
        "evidence": _decision_evidence(value.get("evidence")),
        "alternatives": [
            {"answer": _text(a.get("answer"), 1000), "why_not": _text(a.get("why_not"), 300)}
            for a in (value.get("alternatives") or [])[:3]
            if isinstance(a, dict)
        ],
        "status": status if status in DECISION_CARD_STATUSES else "pending",
        "tried": _alert_text(value.get("tried"), 1000),
        # The decision in force this one would replace, and why its topic opened again.
        "supersedes": _text(value.get("supersedes"), 64),
        "reopened": _alert_text(value.get("reopened"), 300),
        # The user's Ask again: the answer in force until this is answered, and whether a
        # fresh project scan gave the card its recommendation.
        "asked_again": value.get("asked_again") is True,
        "current_answer": _text(value.get("current_answer"), 1000)
        if value.get("asked_again") is True
        else "",
        "fresh": value.get("fresh") is True,
        # A conflict's one fix: every decision it would replace, and why they conflict.
        "supersedes_all": [
            _text(other, 64)
            for other in (value.get("supersedes_all") or [])[:DECISION_SUPERSEDES]
            if isinstance(other, str) and other
        ],
        "conflict": _alert_text(value.get("conflict"), 600),
        # Plan with me: the plan this question belongs to (P-n), or empty.
        "plan": _text(value.get("plan"), 16),
    }


def _decision_read_from(item: dict[str, Any]) -> dict[str, str] | None:
    """``read_from``: the commit (short hash) and author name that added a record file."""
    from gofer.ui.rem_decisions import read_from

    read = read_from(item)
    if read is None:
        return None
    return {"commit": _text(read["commit"], 40), "author": _alert_text(read["author"], 100)}


def _decision_check(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict) or not value.get("ran_at"):
        return None
    code = value.get("exit_code")
    return {
        "passed": value.get("passed") is True,
        "exit_code": code if type(code) is int else None,
        "ran_at": _text(value.get("ran_at"), 80),
        "seconds": value.get("seconds") if isinstance(value.get("seconds"), (int, float)) else None,
    }


def _decision_record(value: Any) -> dict[str, Any] | None:
    """A decision record's parts for the phone, each bounded; None for a plain decision."""
    if not isinstance(value, dict):
        return None
    record: dict[str, Any] = {
        key: _alert_text(value.get(key), limit) for key, limit in DECISION_RECORD_TEXT.items()
    }
    for key in DECISION_RECORD_LISTS:
        listed = value.get(key)
        record[key] = [
            _text(entry, DECISION_RECORD_ITEM)
            for entry in (listed if isinstance(listed, list) else [])
            if isinstance(entry, str) and entry
        ][:DECISION_RECORD_ITEMS]
    return record


def _decision_path_counts(value: Any) -> dict[str, Any] | None:
    """How many tracked files on the landing branch each record path matches, or None."""
    if not isinstance(value, dict):
        return None
    counted: dict[str, Any] = {"branch": _text(value.get("branch"), 200)}
    for key in ("applies_to", "forbids"):
        listed = value.get(key)
        counted[key] = {
            _text(glob, DECISION_RECORD_ITEM): count
            for glob, count in list((listed if isinstance(listed, dict) else {}).items())[
                :DECISION_RECORD_ITEMS
            ]
            if isinstance(glob, str) and glob and type(count) is int and count >= 0
        }
    return counted


DECISION_EDIT_STATUSES = frozenset({"waiting", "applied", "cancelled", "replaced"})
# The parts a change to a decision can show, and how long each side of one may be.
DECISION_EDIT_FIELDS = frozenset(
    {
        "question",
        "answer",
        "why",
        "context",
        "options",
        "consequences",
        "check",
        "applies_to",
        "forbids",
        "signals",
    }
)
DECISION_EDIT_TEXT = 2200


def _decision_edits(value: Any) -> list[dict[str, Any]]:
    """The OK/Cancel cards for changes the user asked Rem for in chat, bounded for the phone.

    Each names its edit (``E-n``) and the decision it changes, and lists each part that
    changes with its text before and after. The project goes by name only.
    """
    cards: list[dict[str, Any]] = []
    for card in (value if isinstance(value, list) else [])[:DECISION_SUPERSEDES]:
        if not isinstance(card, dict):
            continue
        identity = _text(card.get("id"), 64)
        decision = _text(card.get("decision"), 64)
        status = card.get("status")
        if not identity or not decision or status not in DECISION_EDIT_STATUSES:
            continue
        listed = card.get("changes")
        changes = [
            {
                "field": change["field"],
                "label": _text(change.get("label"), 60),
                "before": _alert_text(change.get("before"), DECISION_EDIT_TEXT),
                "after": _alert_text(change.get("after"), DECISION_EDIT_TEXT),
            }
            for change in (listed if isinstance(listed, list) else [])
            if isinstance(change, dict) and change.get("field") in DECISION_EDIT_FIELDS
        ][:10]
        cards.append(
            {
                "id": identity,
                "decision": decision,
                "action": "replace" if card.get("action") == "replace" else "edit",
                "topic": _text(card.get("topic"), 80),
                "question": _text(card.get("question"), 500),
                "project": _text(card.get("project_name"), 200),
                "record": card.get("record") is True,
                "changes": changes,
                "said": _text(card.get("said"), 300),
                "status": status,
                "decided_at": _text(card.get("decided_at"), 80),
                "result": _text(card.get("result"), 64),
                "replaced_by": _text(card.get("replaced_by"), 64),
            }
        )
    return cards


def _decision_asked(value: Any) -> dict[str, Any] | None:
    """Who asked a waiting question, when, and which runs wait for it; None for the rest."""
    if not isinstance(value, dict):
        return None

    def runs(key: str) -> list[dict[str, str]]:
        return [
            {
                "run_id": _text(entry.get("run_id"), 64),
                "task_id": _text(entry.get("task_id"), 64),
                "ticket": _text(entry.get("ticket"), 32),
                "label": _alert_text(entry.get("label"), 160),
            }
            for entry in (value.get(key) or [])[:20]
            if isinstance(entry, dict)
        ]

    by = value.get("by")
    return {
        "by": by if by in {"run", "chat", "plan", "scan", "you", "rem"} else "rem",
        "label": _alert_text(value.get("label"), 160) or "Rem",
        "ticket": _text(value.get("ticket"), 32),
        "task_id": _text(value.get("task_id"), 64),
        "task_title": _alert_text(value.get("task_title"), 160),
        "at": _text(value.get("at"), 80),
        "waiting": runs("waiting"),
        "went_on": runs("went_on"),
        "opens": _text(value.get("opens"), 64),
    }


def _decision_item(item: dict[str, Any]) -> dict[str, Any]:
    """One entry of the phone's Decisions screen: the card plus the answer and its history."""
    card = _decision_card({**item, "fallback": False}) or {}
    decided_by = item.get("decided_by")
    kind = item.get("remember_as")
    kind = kind if kind in DECISION_KINDS else "fact" if item.get("project") else "memory"
    record = _decision_record(item.get("record")) if kind == "record" else None
    return {
        **card,
        # fact (how Rem works in a project), record (a design decision Raticode writes as a
        # Markdown file in the project's repository) or memory (about the user).
        "remember_as": kind,
        "record": record,
        # The record's file, relative to the repository; why it isn't there yet; and
        # whether the user edited the file outside Raticode since it was written.
        # Tracked files on the landing branch each applies_to and forbids path matches;
        # null without a landing branch to count on.
        "path_counts": _decision_path_counts(item.get("path_counts")) if record else None,
        "record_path": _alert_text(item.get("record_path"), 300) if record else "",
        "record_error": _alert_text(item.get("record_error"), 300) if record else "",
        "edited_outside": record is not None and item.get("edited_outside") is True,
        # A Rem run changed the file and Raticode hasn't committed the approved text back yet
        # (it waits for a clean checkout). Only whether it's set: the hash stays here.
        "record_restore": record is not None and bool(item.get("record_restore")),
        "answer": _text(item.get("answer"), 1000),
        # The project by name; empty for a decision about the user, never a folder path.
        "project": _text(item.get("project_name") if item.get("project") else "", 200),
        "decided_by": decided_by if decided_by in {"user", "rem"} else "",
        "decided_at": _text(item.get("decided_at"), 80),
        "created_at": _text(item.get("created_at"), 80),
        "updated_at": _text(item.get("updated_at"), 80),
        "superseded_by": _text(item.get("superseded_by"), 64),
        "reversible": item.get("reversible") is not False,
        # Raticode's own last run of a decided check command, and whether the decision was
        # carried over from what Raticode did before decisions existed.
        "last_check": _decision_check(item.get("last_check")),
        "carried_over": (item.get("source") or {}).get("via") == "carried over",
        # A record file Raticode read in rather than wrote: the commit that added it on the
        # landing branch and that commit's author's name; null once the user decided on it.
        "read_from": _decision_read_from(item),
        # A waiting question's asked line: who asked it, when, and what waits on it.
        "asked": _decision_asked(item.get("asked")),
        "history": [
            {
                "at": _text(entry.get("at"), 80),
                "actor": _text(entry.get("actor"), 20),
                "action": _text(entry.get("action"), 40),
                "note": _alert_text(entry.get("note"), 300),
            }
            for entry in (item.get("history") or [])[-10:]
            if isinstance(entry, dict)
        ],
    }


def _notice_decision(value: Any, clean: Callable[[Any, int], str]) -> dict[str, Any]:
    """An alert's ``decision``: the request's ID, question and recommendation, or nothing."""
    if not isinstance(value, dict):
        return {}
    return {
        "decision": {
            "id": _text(value.get("id"), 64),
            "question": clean(value.get("question"), 500),
            "recommended": clean(value.get("recommended") or value.get("candidate"), 300),
            "fallback": value.get("fallback") is True,
        }
    }


def _decision_states(rem: Any) -> dict[str, Any]:
    """Each decision's status now, by ID, so a chat card shows Use this only while it waits.

    Empty when this Rem keeps no decisions; the cards then show the status they were
    written with.
    """
    decisions = getattr(rem, "decisions", None)
    if not callable(decisions):
        return {}
    listed = decisions()
    return {
        "revision": int(listed.get("revision") or 0),
        "status": {
            str(i.get("id")): str(i.get("status"))
            for i in listed.get("items") or []
            if isinstance(i, dict)
        },
    }


THREAD_STEPS = 60
TOKENS_USED = re.compile(r"^(?:tokens? used\s*:?\s*[\d,]+|[\d,]+\s+tokens? used)$", re.I)


def _thought_steps(thoughts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge a run of thought records into steps, as the desktop's thought list does.

    A tool or thinking block writes start, update and result records under one
    trace ID. Inputs and outputs stay on the desktop; a shell step without a
    description keeps a short command instead.
    """
    steps: list[dict[str, str]] = []
    index: dict[str, int] = {}
    for thought in thoughts:
        trace = thought.get("trace")
        raw = (
            trace if isinstance(trace, dict) else {"title": "Thought", "body": thought.get("body")}
        )
        kind = "tool" if raw.get("kind") == "tool" else "summary"
        entry = {
            "kind": kind,
            "title": str(raw.get("title") or ("Tool" if kind == "tool" else "")),
            "detail": str(raw.get("detail") or ""),
            "body": str(raw.get("body") or ""),
            "command": str(raw.get("command") or ""),
            "status": str(raw.get("status") or ""),
        }
        if kind == "summary" and TOKENS_USED.match(" ".join(entry["body"].split())):
            continue
        key = str(raw.get("id") or "")
        if not key or key not in index:
            if key:
                index[key] = len(steps)
            steps.append(entry)
            continue
        old = steps[index[key]]
        title = old["title"]
        if kind == "summary":
            title = entry["title"] or title
        elif title == "Tool result":
            title = entry["title"]
        merged = {f: entry[f] or old[f] for f in ("detail", "body", "command", "status")}
        steps[index[key]] = {"kind": old["kind"], "title": title, **merged}
    return [
        {
            "kind": s["kind"],
            "title": _text(s["title"], 120),
            "detail": _text(s["detail"], 300),
            "body": _text(s["body"], 1200),
            "command": "" if s["detail"] else _text(s["command"], 200),
            "status": _text(s["status"], 20),
        }
        for s in steps
    ]


def _thread_entries(messages: list[dict[str, Any]], data_dir: Any = None) -> list[dict[str, Any]]:
    """A work thread as the phone shows it: messages, with each run of thoughts as one group.

    Worker transcripts are mostly tool and thinking records. Sent one by one,
    they pushed the instruction and the final report out of the phone's window.
    A worker's reply lists the files it links to, as Rem's chat does.
    """
    entries: list[dict[str, Any]] = []
    run: list[dict[str, Any]] = []

    def close() -> None:
        steps = _thought_steps(run)
        if steps:
            count = len(steps)
            entries.append(
                {
                    "id": _text(run[0].get("id"), 128),
                    "role": "assistant",
                    "kind": "thoughts",
                    # Older phones show only the body.
                    "body": f"Worked through {count} {'step' if count == 1 else 'steps'}.",
                    "count": count,
                    "steps": steps[-THREAD_STEPS:],
                }
            )
        run.clear()

    for message in messages:
        if message.get("kind") == "thought":
            run.append(message)
            continue
        close()
        entry: dict[str, Any] = {
            "id": _text(message.get("id"), 128),
            "role": _text(message.get("role"), 20),
            "body": _text(message.get("body"), 16000),
            "kind": _text(message.get("kind"), 40),
        }
        if message.get("role") == "user":
            # Who wrote an instruction: Rem's prompts say "rem", the human's "user".
            # Older phones ignore the field.
            entry["sender"] = "rem" if message.get("sender") == "rem" else "user"
        else:
            linked = _linked_files(message, data_dir)
            if linked:
                entry["linked_files"] = linked
        entries.append(entry)
    close()
    return entries


def _newest(items: list[dict[str, Any]], budget: int = 600_000) -> list[dict[str, Any]]:
    """Keep the newest items whose encoded size fits within one result."""
    kept: list[dict[str, Any]] = []
    for item in reversed(items):
        budget -= len(json.dumps(item, ensure_ascii=True))
        if budget < 0:
            break
        kept.append(item)
    return kept[::-1]


def fetch_image(url: str) -> dict[str, Any]:
    """A public web image for a phone message, fetched like a link preview.

    It is the desktop's own chat image fetch: one validated public address, no
    cookies or referrer, so a reply can't point the desktop at this computer or the LAN.
    """
    from gofer.ui.link_previews import ImageTooLargeError, PreviewError, chat_image

    try:
        return chat_image(url)
    except ImageTooLargeError as exc:
        raise Refused("invalid", "This image is too large to show on the phone.") from exc
    except PreviewError as exc:
        raise Refused("invalid", str(exc)) from exc


# A preview thumbnail larger than this is left out of the phone's answer.
PREVIEW_IMAGE_LIMIT = 280_000
_previews: Any = None


def fetch_preview(url: str) -> dict[str, Any]:
    """A web page's title, summary and small thumbnail for a phone source card.

    It uses the same fetcher, address rules and cache as the desktop's cards.
    """
    global _previews
    from gofer.ui.link_previews import LinkPreviews, PreviewError

    if not 0 < len(url) <= 2048:
        raise Refused("invalid", "Previews need a web address of at most 2,048 characters.")
    if _previews is None:
        _previews = LinkPreviews()
    try:
        preview = dict(_previews.get(url))
    except PreviewError as exc:
        raise Refused("invalid", str(exc)) from exc
    if len(str(preview.get("image") or "")) > PREVIEW_IMAGE_LIMIT:
        preview["image"] = ""
    return {
        "url": _text(preview.get("url") or url, 2048),
        "kind": _text(preview.get("kind"), 20),
        "title": _text(preview.get("title"), 200),
        "description": _text(preview.get("description"), 300),
        "site_name": _text(preview.get("siteName"), 80),
        "image": str(preview.get("image") or ""),
    }


def _whole_link(body: str, href: str) -> bool:
    """Whether [href] is a whole link or path in [body], not part of a longer one.

    The phone sends a link exactly as the message has it: a Markdown link's target, a
    path Rem mentioned or a bare path. Any of those starts and ends where a path does,
    so a piece cut from a longer path or word (``/home/me`` out of
    ``/home/me/notes.txt``) is refused.
    """
    for found in re.finditer(re.escape(href), body):
        start, end = found.start(), found.end()
        if start and body[start - 1] not in _LINK_BEFORE:
            continue
        if end < len(body) and body[end] not in _LINK_AFTER:
            continue
        return True
    return False


_LINK_BEFORE = frozenset(" \t\r\n([{<\"'`*_")
_LINK_AFTER = frozenset(" \t\r\n)]}>\"'`*_,;:!?.")


def _file_mentions(message: dict[str, Any]) -> list[str]:
    """Full paths of existing files in a Rem message's text and Details, as written.

    The desktop chat links the same paths (``with_file_mentions``). The phone gets only
    the text to underline; a tap sends it back through ``files.link``, which applies
    every file check again, so a path here grants nothing.
    """
    if message.get("role") == "user":
        return []
    text = "\n".join(
        value for value in (message.get("body"), message.get("details")) if isinstance(value, str)
    )
    if not text:
        return []
    return [m["text"] for m in file_mentions(text) if len(m["text"]) <= 1024][:MENTIONS]


def _linked_files(message: dict[str, Any], data_dir: Any) -> list[dict[str, Any]]:
    """Files a Rem message or worker reply links to, as attachments: name, size and the link.

    The phone opens one by sending ``href`` back through ``files.link``, the same request
    as tapping the link, so every file check runs again and no path is granted here.
    """
    return [
        {"name": _text(item["name"], 160), "size": int(item["size"]), "href": item["href"]}
        for item in message_linked_files(message, Path(data_dir) if data_dir else None)
        if len(item["href"]) <= LINK_LIMIT
    ]


def _authored(messages: list[Any], identity: str, roles: set[str]) -> str | None:
    """The text of a message Rem or an agent wrote, with its Details section; the
    user's own text doesn't count. Phones show Details as Markdown with links too."""
    for message in messages:
        if isinstance(message, dict) and message.get("id") == identity:
            if message.get("role") not in roles:
                return None
            details = message.get("details")
            return "\n".join(
                [str(message.get("body") or "")] + ([details] if isinstance(details, str) else [])
            )
    return None


def _linked_file(candidates: list[str], base: str | None) -> Path:
    """The existing regular file a link names, checked before the scoped snapshot."""
    if not candidates:
        raise Refused("invalid", "This link doesn't name a file on the desktop.")
    found: Path | None = None
    for candidate in candidates:
        path = Path(candidate)
        if not path.is_absolute():
            if base is None:
                raise Refused("invalid", "This link doesn't give the file's full desktop path.")
            path = Path(base) / path
        # Fold ".." by name. The snapshot still opens every folder without following links.
        path = Path(os.path.normpath(path))
        try:
            info = path.lstat()
        except (OSError, ValueError):
            continue
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
            raise Refused("unauthorized", "Only regular files, not links or folders, can be sent.")
        found = path
        break
    if found is None:
        raise Refused("not_found", "That file no longer exists on the desktop.")
    return found


def _event_sized(path: Path) -> None:
    """Refuse a file too large for file events, which only an older phone app still uses."""
    if path.stat().st_size > MAX_FILE:
        raise Refused("unavailable", UPDATE_PHONE)


def _snapshot_refused(exc: PairingError) -> Refused:
    code = str(exc)
    if code in {"file_quota", "file_disk_full"}:
        return Refused(
            "unavailable", "The desktop's space for phone files is full. Try again later."
        )
    if code in {"file_not_in_open_desktop_project", "scoped_file_unavailable"}:
        return Refused("unauthorized", OUTSIDE)
    return Refused("unauthorized", "The desktop couldn't send this file safely.")


def _notice_filter(
    params: dict[str, Any],
) -> tuple[list[str], tuple[int, int | None, int | None] | None]:
    """The checked ``include`` and ``mark`` of a ``rem.notices`` read that names a filter."""
    include = params["include"]
    if set(params) - {"after", "include", "mark"}:
        raise Refused("invalid", "Unknown alert read field.")
    if (
        type(include) is not list
        or not include
        or any(type(item) is not str or item not in REM_NOTICE_FILTERS for item in include)
        or len(set(include)) != len(include)
    ):
        raise Refused("invalid", "Unknown alert switches.")
    if "mark" not in params:
        return include, None
    mark = params["mark"]
    match = _REM_NOTICE_MARK.fullmatch(mark) if type(mark) is str and len(mark) <= 256 else None
    if match is None:
        raise Refused("invalid", "Unknown alert position.")
    return include, (
        int(match[1]),
        None if match[2] == "-" else int(match[2]),
        None if match[3] is None else int(match[3]),
    )


def _task_reason(work: dict[str, Any], include: list[str]) -> str:
    """The alert switch a Rem task update counts under, or an empty string."""
    if work.get("needs_user") is True:
        return "needs_you" if "needs_you" in include else ""
    finished = "finished" in include and work.get("state") in _REM_FINISHED
    return "finished" if finished else ""


def _dependency(value: Any) -> dict[str, Any]:
    """A waiting task's start condition: waiting, held or met, why, and each prerequisite."""
    value = value if isinstance(value, dict) else {}
    return {
        "state": _text(value.get("state"), 20),
        "reason": _text(value.get("reason"), 600),
        "prerequisites": [
            {
                "task_id": _text(item.get("task_id"), 128),
                "title": _text(item.get("title"), 160),
                "state": _text(item.get("state"), 20),
                "reason": _text(item.get("reason"), 300),
                "run_id": _text(item.get("run_id"), 128),
                "run_state": _text(item.get("run_state"), 40),
                # task (a named task), run (one running when asked), idle, time or self_work.
                "kind": _text(item.get("kind") or "task", 20),
                # Whether "Retry" can run it again: false once it is deleted or itself waits.
                "retryable": item.get("retryable") is True,
            }
            for item in value.get("prerequisites") or []
            if isinstance(item, dict)
        ][:10],
    }


def _alert_text(value: Any, limit: int) -> str:
    """Text for an alert about work this phone didn't ask for, with no local paths in it."""
    if not isinstance(value, str):
        return ""
    without_links = _LOCAL_LINK.sub(r"\1", value)
    return _text(path_names(without_links, _alert_roots()), limit)


def _alert_roots() -> tuple[str, ...]:
    """Folders whose paths in an alert are measured on disk: see ``path_names``."""
    request = _REQUEST_ROOTS.get()
    if request is not None:
        return request()
    return _base_roots()


def _base_roots() -> tuple[str, ...]:
    # Rem's workers keep scratch files and evidence in the temporary folder.
    return (str(Path.home()), str(get_data_dir()), tempfile.gettempdir())


def _source_notice(alert: dict[str, Any]) -> dict[str, Any]:
    """A self-work, workflow or decision alert as a notice, none of them in chat."""
    reason = alert["reason"]
    if alert.get("source") == "decision":
        # A question of Rem's that waits for the user while no task is stopped for it (auto
        # mode). The phone shows "Rem has a question" and opens Decisions on it.
        question = _alert_text(alert.get("question"), 500)
        return {
            "id": _text(alert["id"], 128),
            "kind": "decision",
            "body": f"Rem has a question: {question}",
            "created_at": _text(alert.get("at"), 80),
            "title": _text(question, 160),
            "needs_user": True,
            "reason": reason,
            "project_name": _alert_text(alert.get("project_name"), 160),
            "decision": {
                "id": _text(alert.get("decision_id"), 64),
                "question": question,
                "recommended": _alert_text(alert.get("recommended"), 300),
                "fallback": False,
            },
        }
    if reason == "workflow":
        # Left by a notification node with channel: phone, or by Raticode itself: a
        # trigger that stopped starting, a usage limit, or Posts (source "social", which
        # the phone opens Posts on). The phone keeps the text generic unless the user
        # turned on Show Rem's words, and opens the run on a tap.
        name = _alert_text(alert.get("workflow_name"), 160)
        return {
            "id": _text(alert["id"], 128),
            "kind": "workflow",
            "body": _alert_text(alert.get("body"), 1500),
            "created_at": _text(alert.get("at"), 80),
            "title": _alert_text(alert.get("title"), 160) or name,
            "needs_user": False,
            "reason": reason,
            "workflow_id": _text(alert.get("workflow_id"), 200),
            "workflow_name": name,
            "run_id": _text(alert.get("run_id"), 128),
            # A run's one "And N more from this run" notice: N, the notices it folds.
            "more_from_run": _count(alert.get("more_from_run")),
            "source": _text(alert.get("source"), 40),
        }
    if reason == "proposals":
        count = int(alert["count"])
        body = f"{count} proposal{'' if count == 1 else 's'} waiting for your approval."
        title = "Self-work proposals"
    else:
        name = _alert_text(alert.get("title"), 160)
        subject = f"“{name}”" if name else "A change"
        state = "needs you" if reason == "needs_you" else "finished"
        body = f"{subject} {state}."
        title = name
    return {
        "id": _text(alert["id"], 128),
        # A self-work ticket that finished or got stuck. Phones before 0.35 read an unknown
        # kind as a reply and still word it by its reason.
        "kind": "proposals" if reason == "proposals" else "self_work",
        "body": body,
        "created_at": _text(alert.get("at"), 80),
        "title": title,
        "needs_user": reason == "needs_you",
        "reason": reason,
    }


def _count(value: Any) -> int:
    """A stored count as a bounded non-negative integer."""
    return min(max(value, 0), 1_000_000) if type(value) is int else 0


def _notice_when(notice: dict[str, Any]) -> float:
    try:
        return datetime.fromisoformat(notice["created_at"]).timestamp()
    except ValueError:
        return 0.0


def _notice_answer(
    found: list[dict[str, Any]], cursor: int, latest: int, sources: dict[str, Any] | None
) -> dict[str, Any]:
    """The answer to a ``rem.notices`` read, newest ``REM_NOTICES`` kept, oldest first."""
    more = cursor < latest
    mark: dict[str, str] = {}
    if sources is not None:
        found = sorted([*found, *map(_source_notice, sources["alerts"])], key=_notice_when)
        more = more or sources["more"]
        mark["mark"] = sources["mark"]
        # Workflow messages removed on the desktop before this phone read them.
        mark["dropped"] = sources["dropped"]
    return {
        "cursor": cursor,
        "notices": found[-REM_NOTICES:],
        "skipped": max(0, len(found) - REM_NOTICES),
        # More is stored after these positions; the phone reads again at once.
        "more": more,
        **mark,
    }


def _reading_fields(reading: Any) -> dict[str, Any]:
    """An account's last weekly and 5-hour percentages used, for the phone's Account menu."""
    if not isinstance(reading, dict):
        return {}
    fields: dict[str, Any] = {}
    for window, key in (("seven_day", "week_used"), ("five_hour", "five_hour_used")):
        value = reading.get(window)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            fields[key] = round(float(value), 1)
    if fields and isinstance(reading.get("observed_at"), str):
        fields["observed_at"] = reading["observed_at"][:64]
    return fields


def _project_scoped(op: str) -> bool:
    """Reads that need the phone's open projects, read under the device lock."""
    return op.startswith("source_control.") or op in {"files.list", "files.text", "workflows.runs"}


def _phone_name(name: str) -> bool:
    return (
        bool(name)
        and name == name.strip()
        and name not in {".", ".."}
        and "\\" not in name
        and not any(unicodedata.category(c) == "Cc" or c in _HIDDEN for c in name)
    )


def _path_value(settings: dict[str, Any], key: str) -> Any:
    value: Any = settings
    for part in key.split("."):
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


# At most this many Rems in a phone's view; the desktop allows the default Rem and 12.
REMS_MAX = 13
# At most this many replies beside a first one, every Rem's together, in a phone's view.
OTHER_REPLIES_MAX = 24


def _rem_picture(item: dict[str, Any], fallback: str) -> dict[str, Any]:
    from gofer.ui import rems

    fields = rems.picture_fields(item)
    fields["picture"] = _text(fields["picture"] or fallback, 20)
    return fields


def _rem_people(raw: Any) -> list[dict[str, Any]]:
    """Rems as a phone shows them: id, name and picture, the default Rem first."""
    people = []
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, dict) and item.get("id"):
            people.append(
                {
                    "id": _text(item["id"], 64),
                    "name": _text(item.get("name") or "Rem", 40),
                    **_rem_picture(item, "rem"),
                }
            )
    return people[:REMS_MAX]


def _rems_home(snapshot: dict[str, Any], conversation: dict[str, Any]) -> dict[str, Any]:
    """rem.home's several-Rems part: who there is and each added Rem's own reply."""
    from gofer.ui.rem_home import cancellable_request

    former = snapshot.get("rems_former")
    lanes = conversation.get("lanes")
    shown_lanes = {}
    for identity, lane in lanes.items() if isinstance(lanes, dict) else []:
        if not isinstance(lane, dict):
            continue
        replying = lane.get("turn_state") == "replying"
        shown_lanes[_text(identity, 64)] = {
            "turn_state": _text(lane.get("turn_state") or "idle", 40),
            "turn_label": _text(lane.get("turn_label"), 120) if replying else "",
            "draft_reply": _text(lane.get("draft_reply"), 4000) if replying else "",
            # The request rem.reply.cancel with this rem_id stops now, or "".
            "cancel_reply": cancellable_request(lane),
            # The message it answers, quoted above it while that Rem writes other replies too.
            "answering": _text(lane.get("pending"), 128) if replying else "",
        }
    others = conversation.get("other_replies")
    shown_others = [
        {
            "id": _text(reply.get("id"), 64),
            # The Rem writing it; rem.reply.cancel names it with the message_id.
            "rem_id": _text(reply.get("rem_id") or "rem", 64),
            "turn_state": _text(reply.get("turn_state") or "idle", 40),
            "turn_label": _text(reply.get("turn_label"), 120),
            "draft_reply": _text(reply.get("draft_reply"), 4000),
            # The request rem.reply.cancel with this message_id stops now, or "".
            "cancel_reply": cancellable_request(reply),
            # The message it answers, quoted above it.
            "answering": _text(reply.get("pending"), 128),
        }
        for reply in (others if isinstance(others, list) else [])
        if isinstance(reply, dict) and reply.get("turn_state") == "replying"
    ]
    return {
        # Each Rem's replies to messages it read while its first reply ran, oldest
        # first, each with its own Cancel (rem_reply_slots).
        "other_replies": shown_others[:OTHER_REPLIES_MAX],
        # The message Rem's first reply answers, quoted above it while others run too.
        "answering": _text(conversation.get("pending"), 128)
        if conversation.get("turn_state") == "replying"
        else "",
        "rems": _rem_people(snapshot.get("rems")),
        "rems_former": {
            _text(key, 64): {
                "name": _text(value.get("name") or "Rem", 40),
                **_rem_picture(value, "slate"),
            }
            for key, value in list((former if isinstance(former, dict) else {}).items())[:50]
            if isinstance(value, dict)
        },
        "lanes": dict(list(shown_lanes.items())[:REMS_MAX]),
        # While Rem waits to read: the Rems the unread messages go to, for the waiting
        # line's picture ("Cody is waiting for you to finish typing"); [] otherwise.
        "waiting_for": [
            _text(identity, 64)
            for identity in (conversation.get("waiting_for") or [])[:REMS_MAX]
            if isinstance(identity, str)
        ]
        if conversation.get("turn_state") == "waiting"
        else [],
    }


def _fallback_item(item: Any) -> dict[str, Any] | None:
    """One Rem's fallback standing in or its stopped self-work, as a phone gets it.

    From rem_provider_fallbacks' ``shown``: named fields only, text capped. A stop carries
    ``self_work_revision`` when the desktop read it, for Try again now's start_now.
    """
    if not isinstance(item, dict) or item.get("kind") not in {"fallback", "stopped"}:
        return None
    rem_id = _text(item.get("rem_id"), 64)
    if not rem_id:
        return None
    shown: dict[str, Any] = {
        "rem_id": rem_id,
        "kind": item["kind"],
        "provider": _text(item.get("provider"), 40),
        "label": _text(item.get("label"), 200),
        "cause": _text(item.get("cause"), 40),
    }
    if item["kind"] == "fallback":
        shown.update(
            model=_text(item.get("model"), 160),
            from_provider=_text(item.get("from_provider"), 40),
            from_label=_text(item.get("from_label"), 80),
            reason=_text(item.get("reason"), 200),
            # When the Rem's work goes back to its own provider; the phone counts down.
            until=_text(item.get("until"), 40),
        )
        return shown
    shown.update(
        text=_text(item.get("text"), 600),
        # When self-work tries again by itself; a signed-out stop waits for a sign-in.
        retry_at=_text(item.get("retry_at"), 40),
        has_fallbacks=item.get("has_fallbacks") is True,
    )
    revision = item.get("self_work_revision")
    if type(revision) is int and revision >= 0:
        shown["self_work_revision"] = revision
    return shown


def _provider_fallbacks(items: Any) -> list[dict[str, Any]]:
    """rem.home's provider_fallbacks: each Rem's fallback or stop, at most one per Rem."""
    shown = [_fallback_item(item) for item in (items if isinstance(items, list) else [])]
    return [item for item in shown if item is not None][:REMS_MAX]


def _fallback_list(value: Any) -> list[dict[str, str]]:
    """A Rem's ordered fallback providers for a phone: provider and model only."""
    return [
        {"provider": _text(item.get("provider"), 40), "model": _text(item.get("model"), 160)}
        for item in (value if isinstance(value, list) else [])
        if isinstance(item, dict) and item.get("provider")
    ][:10]


def _rems_listing(listing: dict[str, Any], catalog: dict[str, dict[str, str]]) -> dict[str, Any]:
    """Settings › Rems for a phone: projects by catalog ID, never a folder path."""
    from gofer.ui.rems import PICTURE_PARTS_VERSION

    known = {project["root"]: key for key, project in catalog.items()}
    rems = []
    for item in listing.get("rems") or []:
        roots = [r for r in item.get("projects") or [] if isinstance(r, str)]
        rems.append(
            {
                **{k: v for k, v in item.items() if k != "projects"},
                "projects": [known[r] for r in roots if r in known],
                "hidden_projects": sum(r not in known for r in roots),
                # Its ordered fallback providers, and the fallback standing in now or why
                # its self-work stopped (null for neither).
                "fallback_providers": _fallback_list(item.get("fallback_providers")),
                "fallback": _fallback_item(item.get("fallback")),
            }
        )
    defaults = listing.get("defaults")
    return {
        "revision": int(listing.get("revision") or 0),
        # What "Same as Rem" runs: the default Rem's work and chat provider, model and effort.
        "defaults": {
            _text(key, 40): _text(value, 160)
            for key, value in (defaults if isinstance(defaults, dict) else {}).items()
        },
        "rems": rems[:REMS_MAX],
        "projects": [
            {
                "project_id": known[project["root"]],
                # The name this phone knows the project by.
                "name": _text(
                    catalog[known[project["root"]]].get("name") or project.get("name"), 160
                ),
                "rems": [_text(name, 40) for name in project.get("rems") or []][:REMS_MAX],
            }
            for project in listing.get("projects") or []
            if project.get("root") in known
        ],
        "pictures": [_text(p, 20) for p in listing.get("pictures") or []][:20],
        "picture_parts_version": PICTURE_PARTS_VERSION,
        "supports_colour_only_picture": True,
        "suggested_name": _text(listing.get("suggested_name"), 40),
        "accounts": [
            {
                "provider": _text(row.get("provider"), 40),
                "label": _text(row.get("label"), 80),
                "accounts": [_text(a, 80) for a in row.get("accounts") or []][:20],
            }
            for row in listing.get("accounts") or []
            if isinstance(row, dict)
        ][:20],
        "providers": [
            {"id": _text(p.get("id"), 40), "label": _text(p.get("label"), 80)}
            for p in listing.get("providers") or []
            if isinstance(p, dict)
        ][:20],
        "fallback_readiness": {
            _text(key, 40): value
            for key, value in listing.get("fallback_readiness", {}).items()
            if isinstance(value, bool)
        },
        "former": listing.get("former") or {},
        # How long a fallback stands in and how many one Rem lists (rem_provider_fallbacks).
        **{
            key: listing[key]
            for key in ("fallback_hours", "fallback_max")
            if type(listing.get(key)) is int and 0 < listing[key] <= 100
        },
        **({"added": listing["added"]} if listing.get("added") else {}),
    }


def _service_error(exc: BaseException) -> Refused:
    """Desktop service messages are written for the user and carry no secrets."""
    errors = getattr(exc, "errors", None)
    if callable(errors):
        try:
            first = errors()[0]
            where = ".".join(str(part) for part in first.get("loc", ()))
            message = str(first.get("msg", "")).removeprefix("Value error, ")
            return Refused("invalid", f"{where}: {message}"[:1000] if where else message[:1000])
        except (IndexError, TypeError, AttributeError):
            pass
    name = type(exc).__name__
    if name in {"KanbanRefused", "ObjectiveRefused"}:
        return Refused(getattr(exc, "code", "invalid"), str(exc)[:1000])
    if name == "RemConflict":
        return Refused("conflict", str(exc)[:1000] or "This changed on desktop. Refresh first.")
    if isinstance(exc, KeyError):
        return Refused("not_found", "This item no longer exists on desktop.")
    return Refused("invalid", str(exc)[:1000] or "The desktop could not apply this action.")


class WakeSetting:
    """Per-phone choice to send the hardware address. Off unless a row exists."""

    def __init__(self, desktop: DesktopControl) -> None:
        self.desktop = desktop
        self.db = desktop.db

    # Local authenticated settings API only.
    def enable(self, peer: str, enabled: bool) -> None:
        app = self.desktop.app
        with app.registry.transaction():
            app._trusted(peer)
            if app.registry._row(peer)["role"] != "controller":
                raise PairingError("phone_required")
            if enabled:
                self.db.execute("INSERT OR IGNORE INTO device_wake VALUES (?)", (peer,))
            else:
                self.db.execute("DELETE FROM device_wake WHERE peer=?", (peer,))
        logger.info("Wake this computer turned %s for %s", "on" if enabled else "off", peer)

    def enabled(self) -> list[str]:
        return [r[0] for r in self.db.execute("SELECT peer FROM device_wake")]

    def allowed(self, peer: str) -> bool:
        return self.db.execute(
            "SELECT 1 FROM device_wake WHERE peer=?", (peer,)
        ).fetchone() is not None and self.desktop.allowed(peer)

    def remember_answer(self, peer: str, events: list[dict[str, Any]]) -> None:
        """Note the outbox rows holding the address, so they go once the phone has them."""
        self.db.executemany(
            "INSERT OR IGNORE INTO device_wake_answers VALUES (?,?)",
            [(peer, event["sequence"]) for event in events],
        )

    def forget_delivered(self, peer: str, cursor: int) -> None:
        """Drop answers holding the address as soon as the phone has acknowledged them."""
        self.db.execute(
            "DELETE FROM device_outbox WHERE peer=? AND sequence<=? AND sequence IN "
            "(SELECT sequence FROM device_wake_answers WHERE peer=?)",
            (peer, cursor, peer),
        )
        self.db.execute(
            "DELETE FROM device_wake_answers WHERE peer=? AND sequence<=?", (peer, cursor)
        )


class DesktopControl:
    def __init__(self, application: Any) -> None:
        self.app = application
        self.db = application.registry.db
        self.db.executescript(
            "CREATE TABLE IF NOT EXISTS device_desktop_control (peer TEXT PRIMARY KEY);"
            "CREATE TABLE IF NOT EXISTS device_wake (peer TEXT PRIMARY KEY);"
            # Outbox positions of answers holding the address, never the address itself.
            "CREATE TABLE IF NOT EXISTS device_wake_answers "
            "(peer TEXT NOT NULL, sequence INTEGER NOT NULL, PRIMARY KEY(peer,sequence));"
            "CREATE TABLE IF NOT EXISTS device_desktop_settings "
            "(key TEXT PRIMARY KEY, value BLOB NOT NULL);"
            # Rem chat messages a phone sent; only their replies' files go to it.
            "CREATE TABLE IF NOT EXISTS device_rem_requests "
            "(peer TEXT NOT NULL, request TEXT NOT NULL, PRIMARY KEY(peer,request));"
            # One offer per reply file. A NULL file is a file the phone may not have.
            "CREATE TABLE IF NOT EXISTS device_rem_files (peer TEXT NOT NULL, "
            "message TEXT NOT NULL, position INTEGER NOT NULL, file TEXT, name TEXT, "
            "size INTEGER, PRIMARY KEY(peer,message,position));"
            # The latest offer for each tapped link, keyed by a hash of its path.
            "CREATE TABLE IF NOT EXISTS device_link_files (peer TEXT NOT NULL, "
            "thread TEXT NOT NULL, path TEXT NOT NULL, file TEXT NOT NULL, "
            "PRIMARY KEY(peer,thread,path));"
        )
        self.rem: Any = None
        # Each phone's last task list summaries: (task list build, project catalog, list).
        self._phone_task_lists: dict[str, tuple[int, Any, list[dict[str, Any]]]] = {}
        self.usage: Callable[[], dict[str, Any]] | None = None
        # gofer.core.computers.ComputerService: this computer and its paired desktops.
        self.computers: Any = None
        self.fetch_image: Callable[[str], dict[str, Any]] = fetch_image
        self.fetch_preview: Callable[[str], dict[str, Any]] = fetch_preview
        self.wake = WakeSetting(self)
        self.hardware_address: Callable[[str], str | None] = hardware_address
        # The window's app log file (Settings > Developer), when the window started this backend.
        self.app_log_path: str | None = app_log.configured_path()
        # The reply attempt each phone last read Rem's draft from (_draft_delta).
        self.draft_attempts: dict[str, Any] = {}
        from gofer.devices.workflows import PhoneWorkflows

        self.workflows = PhoneWorkflows(self)
        from gofer.devices.phone_posts import PhonePosts

        # Social posts the phone reviews; the desktop attaches its SocialService.
        self.posts = PhonePosts()
        from gofer.devices.phone_browser import PhoneBrowser

        # The window's browser tabs and pages phones sent to it, in memory only.
        self.browser = PhoneBrowser()
        from gofer.devices.phone_computer import PhoneComputer

        # RT Computer Use's status, approvals, Resume and Stop, while its preview is on.
        self.computer = PhoneComputer()

    # Local authenticated settings API only.
    def enable(self, peer: str, enabled: bool) -> None:
        with self.app.registry.transaction():
            self.app._trusted(peer)
            if self.app.registry._row(peer)["role"] != "controller":
                raise PairingError("phone_required")
            if enabled:
                self.db.execute("INSERT OR IGNORE INTO device_desktop_control VALUES (?)", (peer,))
            else:
                self.db.execute("DELETE FROM device_desktop_control WHERE peer=?", (peer,))
        if not enabled:
            # Use Raticode from this phone is off: no more RT Computer Use live channel.
            self.app.live.revoke(peer)

    def enabled(self) -> list[str]:
        return [r[0] for r in self.db.execute("SELECT peer FROM device_desktop_control")]

    def allowed(self, peer: str) -> bool:
        return (
            self.db.execute("SELECT 1 FROM device_desktop_control WHERE peer=?", (peer,)).fetchone()
            is not None
            and peer in self.app.workspace.enabled()
        )

    def files_thread(self, peer: str) -> str:
        """The phone's private Rem chat file channel. It is never a shared thread."""
        desktop = self.app.registry.identity.device_id
        return str(uuid5(NAMESPACE_URL, f"raticode-rem-files:{desktop}:{peer}"))

    def projects(self, peer: str) -> dict[str, dict[str, str]]:
        """Open desktop projects by catalog ID, as the window last shared them."""
        result: dict[str, dict[str, str]] = {}
        for row in self.db.execute("SELECT context FROM device_grants WHERE peer=?", (peer,)):
            context = self.app._decode(peer, row[0])
            for project in context.get("projects", []):
                if project.get("id") and project.get("root"):
                    result.setdefault(
                        project["id"],
                        {"root": project["root"], "name": _text(project.get("name"), 160)},
                    )
        return result

    def _project_name(
        self, peer: str, root: str | None, catalog: dict[str, dict[str, str]] | None = None
    ) -> str:
        if not root:
            return ""
        for project in (self.projects(peer) if catalog is None else catalog).values():
            if project["root"] == root:
                return project["name"]
        return Path(root).name[:160]

    def gather(
        self, event: dict[str, Any], projects: dict[str, dict[str, str]] | None = None
    ) -> dict[str, Any] | None:
        """Read the desktop services a phone view needs, without the device lock.

        Rem, usage and Git keep their own locks and can be slow. Phones
        poll their open screen, so holding the device lock here would stall the
        desktop window's own device calls. The caller checks authorization before
        and again after, under the lock. ``projects`` is the phone's open projects,
        read under the lock, for reads scoped to them.
        """
        if event["type"] != "desktop.read":
            return None
        payload = event["payload"]
        token = _REQUEST_ROOTS.set(cache(lambda: self._path_roots(projects or {})))
        try:
            return {"value": self._services(payload["op"], payload["params"], projects)}
        except Exception as exc:  # noqa: BLE001
            # Answered by handle() exactly as if the read had failed there.
            return {"error": exc}
        finally:
            _REQUEST_ROOTS.reset(token)

    def _path_roots(self, projects: dict[str, dict[str, str]]) -> tuple[str, ...]:
        """Folders measured on disk for alert paths: the phone's projects and Rem's."""
        roots = [*_base_roots(), *(p["root"] for p in projects.values())]
        rem = self.rem
        if getattr(rem, "data_dir", None):
            roots.append(str(rem.data_dir))
        store = getattr(rem, "store", None)
        if store is not None:
            try:
                with store.read() as db:
                    config = store.setting(db, "config")
            except Exception:  # noqa: BLE001 - alerts still drop paths, by their words
                config = {}
            roots += [p["root"] for p in config.get("projects") or [] if p.get("root")]
        return tuple(str(root) for root in roots)

    def _listed_tasks(self) -> tuple[list[dict[str, Any]], int | None]:
        """Rem's tasks for lists, and the build they came from (None when not cached)."""
        rem = self._need(self.rem, "Rem")
        cached = getattr(rem, "task_list", None)
        if cached is None:
            return rem.store.tasks(summary=True), None
        built = cached.tasks()
        return built.tasks, built.token

    def _services(
        self,
        op: str,
        params: dict[str, Any],
        projects: dict[str, dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        if op == "media.image":
            return {"image": self.fetch_image(str(params.get("url") or ""))}
        if op == "media.preview":
            return {"preview": self.fetch_preview(str(params.get("url") or ""))}
        if op == "kanban.board":
            return {"board": self._need(self.rem, "Rem").kanban.board()}
        if op == "posts.list":
            return self.posts.gather()
        if op == "computer.status":
            return {"computer": self.computer.status()}
        if op == "kanban.timeline":
            # Phones before Organizations was removed also send scope rem and an empty
            # organization_id; an organization ticket is refused before this
            # (retired_organizations_request).
            if params.get("scope", "rem") != "rem":
                raise Refused("invalid", "Choose a ticket.")
            return {
                "timeline": self._need(self.rem, "Rem").kanban.timeline(
                    {"ticket_id": _text(params.get("ticket_id"), 128), "scope": "rem"}
                )
            }
        if op == "selfwork.read":
            # rem_id reads an added Rem's own self-work and objectives; none is Rem's.
            return {"view": self._self_work_of(params).view()}
        if op == "computers.list":
            return {"view": self._need(self.computers, "Computers").read()}
        if op == "computers.placement":
            return {"view": self._need(self.computers, "Computers").placement()}
        if op == "rem.draft":
            store = self._need(self.rem, "Rem").store
            with store.read() as db:
                return {"conversation": store.setting(db, "conversation")}
        if op == "rem.search":
            before = params.get("before")
            if before is not None and (type(before) is not int or not 0 < before < 2**53):
                raise Refused("invalid", "Unknown search position.")
            if params.get("scope") == "conversations":
                matches: dict[str, Any] = self._need(self.rem, "Rem").store.search_conversations(
                    _text(params.get("query"), REM_SEARCH_QUERY),
                    mine=params.get("mine") is True,
                    rem_id=_text(params.get("rem_id"), 64),
                    before=before,
                )
                return matches
            # Words only, matched in the desktop's whole saved chat; no model reads them.
            return {
                "search": self._need(self.rem, "Rem").store.search(
                    _text(params.get("query"), REM_SEARCH_QUERY), before=before, limit=50
                )
            }
        if op == "rem.history":
            from gofer.ui.rem_kanban import message_ticket_keys

            store = self._need(self.rem, "Rem").store
            before = _text(params.get("before"), 128)
            through = _text(params.get("through"), 128)
            root = _text(params.get("root_id"), 128)
            if "root_id" in params and (not root or through):
                raise Refused("invalid", "Choose a conversation thread.")
            if not root and not before:
                raise Refused("invalid", "Choose where the earlier messages end.")
            try:
                if root:
                    page = store.conversation_page(root, before, count_earlier=True)
                else:
                    page = store.page(before, through=through or None)
                    page["reply_extras"] = store.reply_extras(page["messages"])
            except KeyError:
                raise Refused(
                    "not_found", "That part of Rem's chat is no longer on your desktop."
                ) from None
            kanban = getattr(self.rem, "kanban", None)
            return {
                "page": page,
                "tasks": self._listed_tasks()[0],
                "threads": store.thread_ids(),
                "roots": self._rem_config_roots(store),
                "tickets": kanban.resolve(message_ticket_keys(page["messages"]))
                if kanban is not None
                else {},
                "decisions": _decision_states(self.rem),
            }
        if op == "rem.home":
            store = self._need(self.rem, "Rem").store
            roots = self._rem_config_roots(store)
            from gofer.ui.rem_kanban import message_ticket_keys, task_ticket_keys

            # The newest window of the chat; the phone pages back with rem.history.
            conversation = store.conversation()
            # Only include groups touched by the newest PHONE_WINDOW messages.
            conversation["reply_extras"] = store.reply_extras(
                [*conversation["messages"], *conversation.get("waiting", [])][-PHONE_WINDOW:]
            )
            # The phone reads run summaries only, never traces or worker config. The list
            # is built again only after a write or a time-based wait comes due.
            tasks, token = self._listed_tasks()
            kanban = getattr(self.rem, "kanban", None)
            return {
                "conversation": conversation,
                "tasks": tasks,
                "tasks_token": token,
                "threads": store.thread_ids(),
                "roots": roots,
                # Board tickets named in chat and on task cards, as they are now. The
                # phone shows these keys as pills; any other key stays plain text.
                "tickets": kanban.resolve(
                    [
                        *message_ticket_keys(conversation["messages"]),
                        *task_ticket_keys(tasks),
                    ]
                )
                if kanban is not None
                else {},
                # Each decision's status now: a task update's card waits only while pending.
                "decisions": _decision_states(self.rem),
                # Each Rem's fallback standing in now, or why its self-work stopped.
                "provider_fallbacks": self._shown_fallbacks(),
            }
        if op == "rem.notices":
            rem = self._need(self.rem, "Rem")
            store = rem.store
            wanted = _notice_filter(params) if "include" in params else None
            after = params.get("after")
            if after is None:
                return {
                    "after": None,
                    "stored": store.messages_after(0, 0),
                    # No message position yet, so this read only sets the other positions.
                    "sources": wanted and self._notice_sources(rem, wanted[0], None),
                }
            if type(after) is not int or not 0 <= after < 2**53:
                raise Refused("invalid", "Unknown message position.")
            return {
                "after": after,
                "stored": store.messages_after(after),
                "sources": wanted and self._notice_sources(rem, *wanted),
            }
        if op == "rem.task":
            from gofer.ui.rem_kanban import task_ticket_keys

            rem = self._need(self.rem, "Rem")
            # Only the task the phone opened, with its prompt; the reply is the same as
            # before, so older phones read it as they did.
            try:
                tasks = [rem.store.task_detail(_text(params.get("task_id"), 128), summary=True)]
            except KeyError:
                tasks = []
            kanban = getattr(rem, "kanban", None)
            return {
                "tasks": tasks,
                "tickets": kanban.resolve(task_ticket_keys(tasks)) if kanban is not None else {},
            }
        if op == "rem.rems":
            return {"rems": self._need(self.rem, "Rem").rems_listing()}
        if op == "rem.memories":
            return {"memories": self._need(self.rem, "Rem").memories()}
        if op == "rem.decisions":
            return {"decisions": self._need(self.rem, "Rem").decisions()}
        if op == "rem.thread":
            store = self._need(self.rem, "Rem").store
            return {"thread": store.thread(_text(params.get("thread_id"), 128))}
        if op == "developer.log":
            return {
                "log": app_log.read(self.app_log_path, params.get("after"), params.get("levels"))
            }
        if op == "usage.overview":
            from gofer.core.usage_history import UsageRangeError

            period = {
                key: _text(params.get(name), 64) or None
                for key, name in (
                    ("period", "range"),
                    ("start", "start"),
                    ("end", "end"),
                    ("tz", "tz"),
                )
            }
            try:
                return {"overview": self._need(self.usage, "Usage")(**period)}
            except UsageRangeError as exc:
                raise Refused("invalid", str(exc)) from None
        if op == "provider.accounts":
            from gofer.ui.rem_provider_accounts import account_menus

            rem = self._need(self.rem, "Rem")
            return {"menus": account_menus(rem._current_config(), Path(rem.data_dir))}
        if op.startswith("workflows."):
            from gofer.devices.workflows import gather

            return gather(op, params, self.workflows.base, projects)
        if op.startswith("source_control."):
            from gofer.devices import source_control

            data_dir = getattr(self.rem, "data_dir", None)
            return source_control.gather(
                op, params, projects or {}, Path(data_dir) if data_dir else None
            )
        if op in {"files.list", "files.text"}:
            from gofer.devices import file_explorer

            data_dir = getattr(self.rem, "data_dir", None)
            return file_explorer.gather(
                op, params, projects or {}, Path(data_dir) if data_dir else None
            )
        return {}

    def handle(
        self, peer: str, event: dict[str, Any], prepared: dict[str, Any] | None = None
    ) -> list[dict[str, Any]] | None:
        if event["type"] not in {"desktop.read", "desktop.action"}:
            return None
        token = _REQUEST_ROOTS.set(cache(lambda: self._path_roots(self.projects(peer))))
        try:
            return self._handle(peer, event, prepared)
        finally:
            _REQUEST_ROOTS.reset(token)

    def _handle(
        self, peer: str, event: dict[str, Any], prepared: dict[str, Any] | None
    ) -> list[dict[str, Any]]:
        kind = event["type"]
        payload = event["payload"]
        op = payload["op"]
        try:
            if not self.allowed(peer):
                raise Refused("unauthorized", OFF)
            if kind == "desktop.read":
                if prepared and "error" in prepared:
                    raise prepared["error"]
                services = prepared["value"] if prepared else None
                result = self._read(peer, op, payload["params"], services)
            else:
                result = self._act(peer, op, payload["params"], event["request_id"])
        except Refused as exc:
            return [self._result(peer, event, op, ok=False, code=exc.code, detail=str(exc))]
        except (ValueError, KeyError, OSError) as exc:
            refused = _service_error(exc)
            return [self._result(peer, event, op, ok=False, code=refused.code, detail=str(refused))]
        except Exception as exc:  # noqa: BLE001
            # A phone retries the same event bytes. An unexpected failure must
            # answer it, or that request would block the phone's queue.
            logger.warning("Phone desktop request %s failed: %s", op, type(exc).__name__)
            return [
                self._result(
                    peer,
                    event,
                    op,
                    ok=False,
                    code="invalid",
                    detail="The desktop could not complete this request.",
                )
            ]
        known = payload["params"].get("known") if kind == "desktop.read" else None
        answered = self._answer(peer, event, op, result, known)
        if isinstance(result, dict) and "wake_mac" in result:
            self.wake.remember_answer(peer, answered)
        return answered

    def _answer(
        self, peer: str, event: dict[str, Any], op: str, result: Any, known: Any = None
    ) -> list[dict[str, Any]]:
        body = _result_json(result)
        # Phones poll the open screen. An unchanged view is answered with its digest only.
        digest = hashlib.sha256(body.encode()).hexdigest()[:32]
        if known is not None and known == digest:
            body = json.dumps({"unchanged": True, "digest": digest})
        else:
            body = _result_json({**result, "digest": digest})
        parts = [body[i : i + CHUNK] for i in range(0, len(body), CHUNK)] or [""]
        if len(parts) > MAX_PARTS:
            return [
                self._result(
                    peer, event, op, ok=False, code="invalid", detail="This result is too large."
                )
            ]
        return [
            self._result(peer, event, op, ok=True, part=index, parts=len(parts), body=part)
            for index, part in enumerate(parts)
        ]

    def _result(
        self,
        peer: str,
        event: dict[str, Any],
        op: str,
        *,
        ok: bool,
        part: int = 0,
        parts: int = 1,
        body: str = "",
        code: str | None = None,
        detail: str = "",
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"op": op, "ok": ok, "part": part, "parts": parts, "body": body}
        if code:
            payload.update(code=code, detail=detail[:1000])
        result: dict[str, Any] = self.app._emit(
            peer, {**event, "thread_id": None}, "desktop.result", payload
        )
        return result

    def _wake_field(self, peer: str) -> dict[str, str]:
        """``wake_mac`` for this phone's ``overview``, or nothing at all.

        Read fresh for every answer so it follows network changes. The exception text
        is dropped on purpose: it could hold the address, and ``overview`` must answer.
        """
        endpoint = self.app.lan_endpoint
        if not self.wake.allowed(peer) or endpoint is None:
            return {}
        host = endpoint["host"]
        if not private_ipv4(host) or is_tailnet_address(host):
            return {}
        try:
            address = clean_address(self.hardware_address(host))
        except Exception:  # noqa: BLE001
            return {}
        return {"wake_mac": address} if address else {}

    def _provider_accounts(
        self, peer: str, thread: str, menus: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """The thread picker's Account menus, and the thread's own choices when it names one.

        Each account carries its sign-in state and last usage reading; no folder, ID or
        sign-in detail reaches the phone.
        """
        choices: dict[str, str] = {}
        if thread:
            row = self.db.execute(
                "SELECT context FROM device_grants WHERE peer=? AND thread=?", (peer, thread)
            ).fetchone()
            if row is None:
                raise Refused("not_found", "This thread is no longer shared with this phone.")
            choices = dict(self.app._decode(peer, row[0]).get("provider_accounts") or {})
        return {
            "providers": [
                {
                    "provider": menu["provider"],
                    "label": menu["label"][:80],
                    "rem_setting": menu["rem_setting"][:128],
                    "rem_setting_label": menu["rem_setting_label"][:160],
                    "choice": choices.get(menu["provider"], ""),
                    "accounts": [
                        {
                            "name": account["name"][:128],
                            "state": account["state"][:40],
                            "needs_sign_in": account["needs_sign_in"],
                            **_reading_fields(account.get("last_reading")),
                            "phone_sign_in": bool(account.get("phone_sign_in")),
                            **_sign_in_field(account.get("sign_in")),
                        }
                        for account in menu["accounts"][:50]
                    ],
                }
                for menu in menus[:16]
            ],
        }

    def _account_sign_in(self, params: dict[str, Any]) -> dict[str, Any]:
        """Start or cancel an account's device sign-in for the phone.

        The desktop runs the provider CLI's device sign-in (``codex login --device-auth``)
        with that account's folder. The answer carries only the sign-in's state; the
        link and one-time code follow in provider.accounts once the CLI prints them.
        """
        from gofer.core.provider_accounts import AccountError, get_account, sign_ins

        data_dir = Path(self._need(self.rem, "Rem").data_dir)
        name = _text(params.get("name"), 128)
        provider = _text(params.get("provider"), 40) or None
        try:
            profile = get_account(name, data_dir, provider)
            if params.get("cancel") is True:
                sign_ins.cancel(name)
                state = None
            else:
                state = sign_ins.start(name, data_dir=data_dir, device=True)
        except AccountError as exc:
            raise Refused("invalid", str(exc)) from None
        return {
            "provider": profile.subscription,
            "name": name,
            **_sign_in_field(state),
        }

    def _need(self, service: Any, label: str) -> Any:
        if service is None:
            raise Refused("unavailable", f"{label} is not available on this desktop.")
        return service

    # Reads -----------------------------------------------------------------

    def _read(
        self, peer: str, op: str, params: dict[str, Any], services: dict[str, Any] | None = None
    ) -> Any:
        if services is None:
            scope = self.projects(peer) if _project_scoped(op) else None
            data = self._services(op, params, scope)
        else:
            data = services
        if op == "overview":
            return {
                "projects": [
                    {"project_id": key, "name": value["name"]}
                    for key, value in self.projects(peer).items()
                ][:100],
                "rem": self.rem is not None,
                # Organizations was removed; false keeps the tab hidden on older phones.
                "organizations": False,
                "settings": self._settings_state()[0] is not None,
                "usage": self.usage is not None,
                # Phones read computers.list and send computers.set only to desktops
                # that say so here.
                "computers": self.computers is not None,
                # Phones read computers.placement and send computers.place only to
                # desktops that say so here.
                "computer_placement": self.computers is not None,
                # Waiting Rem runs carry a suggestion, and phones
                # send computers.run_there (Run there), only with desktops that say so here.
                "run_there": self.computers is not None,
                "media": True,
                "file_links": True,
                "file_streams": True,
                "attachment_files": True,
                "task_retention": True,
                "rich_results": True,
                "draft_deltas": True,
                "review_retry": True,
                "memories": True,
                # Phones read rem.decisions and send rem.decision.change only to desktops
                # that say so here (or in rem.home's decisions).
                "rem_decisions": self.rem is not None,
                # Phones send rem.task.edit, and criteria with rem.task.create, only to
                # desktops that say so here.
                "rem_task_edit": self.rem is not None,
                "rem_conversation_reads": self.rem is not None,
                "rem_conversation_renames": self.rem is not None,
                # Phones send thread.manage read/unread only to desktops that say so here.
                "thread_read": True,
                # Phones send thread.manage delete_permanently only to desktops that say so.
                "thread_purge": True,
                # Phones send thread.edit and thread.fork only to desktops that say so.
                "thread_edit_fork": True,
                # Phones read provider.accounts and send an account with thread.create and
                # thread.context.update only to desktops that say so here.
                "thread_accounts": self.rem is not None,
                # Phones send provider.account.sign_in, and show a sign-in's link and code
                # from provider.accounts, only to desktops that say so here.
                "account_sign_in": self.rem is not None,
                # Phones read rem.notices for Rem chat alerts only from desktops that say so.
                "rem_notices": self.rem is not None,
                # Phones send rem.notices include and mark only to desktops that say so.
                "rem_notices_filter": self.rem is not None,
                # Phones name the workflow switch in include only to desktops that say so.
                "rem_notices_workflow": self.rem is not None,
                "workflows": self.workflows.available(),
                # Phones read posts.list and send posts.decide only to desktops that say so.
                "posts": self.posts.available(),
                # Phones read computer.status and send computer.control only while this
                # is on: RT Computer Use is on in Feature Preview and the window serves it.
                "computer_use": self.computer.available(),
                # Phones send live records (live.watch, live.control, live.audio) instead of
                # polling computer.status only while this is on (see phone_live).
                "computer_live": self.computer.available(),
                "phone_tools": True,
                # Phones that hear the wake word themselves start live voice with "wake"
                # only on desktops that say so here.
                "computer_wake": self.computer.available(),
                # Phones read workflows.runs, every workflow's runs in one list, only
                # from desktops that say so here.
                "workflow_runs": self.workflows.available(),
                # Phones list triggers and send workflows.trigger and
                # workflows.triggers.pause only to desktops that say so here.
                "workflow_triggers": self.workflows.available(),
                # Phones show a trigger's approval, read workflows.trigger.changes and send
                # workflows.trigger.approve only to desktops that say so here.
                "workflow_trigger_approval": self.workflows.available(),
                # Phones read workflows.failure, for Ask Rem about this failure on a
                # run, only from desktops that say so here.
                "workflow_failures": self.workflows.available(),
                # Phones read workflows.tests and workflows.tests.estimate and send
                # workflows.tests.try and workflows.tests.use_model (Try another model on
                # a test set) only to desktops that say so here.
                "workflow_tests": self.workflows.available(),
                # Phones read source_control.* only from desktops that say so here;
                # history, commit and diff came later, with their own flag.
                "source_control": True,
                # Phones browse project files (files.list, files.text, files.open) only
                # on desktops that say so here.
                "file_explorer": True,
                "source_control_history": True,
                # Phones send rem.tidy only while this is on; see _tidy.
                "voice_tidy": self._voice_tidy_on(),
                # Phones read developer.log only from desktops that say so here.
                "developer_log": True,
                # Phones read browser.tabs and send browser.open only to desktops that
                # say so here.
                "browser": True,
                # Phones send kanban.* and selfwork.* only to desktops that say so here.
                "kanban": self.rem is not None,
                # kanban.board carries participants and kanban.participant changes them.
                "kanban_participants": self.rem is not None,
                # Phones read kanban.timeline and send kanban.ticket's comment action only
                # to desktops that say so here.
                "kanban_comments": self.rem is not None,
                # Phones send rem.run.pause and rem.run.resume, and show a run's paused
                # state, only with desktops that say so here.
                "run_pause": self.rem is not None,
                # Phones read rem.rems and send rem.rems.change (several Rems) only to
                # desktops that say so here.
                "rems": self.rem is not None,
                **self._wake_field(peer),
            }
        if op == "kanban.board":
            return self._kanban_board(data["board"], self.projects(peer))
        if op == "kanban.timeline":
            return self._kanban_timeline(data["timeline"], self.projects(peer))
        if op == "selfwork.read":
            return self._self_work_view(data["view"], self.projects(peer))
        if op in ("computers.list", "computers.placement"):
            return data["view"]
        if op == "browser.tabs":
            return self.browser.view()
        if op == "media.image":
            return data["image"]
        if op == "media.preview":
            return data["preview"]
        if op == "rem.draft":
            attempt = data["conversation"].get("draft_attempt")
            said = params.get("attempt")
            if type(said) is int:
                # The phone names the attempt its text came from, which stays right when
                # it resends a read whose answer was lost.
                same = said == attempt
            else:
                # An older phone: compare with what this phone was last told. One this
                # desktop hasn't answered yet, say after a restart, starts over.
                same = peer in self.draft_attempts and self.draft_attempts[peer] == attempt
            self.draft_attempts[peer] = attempt
            return _draft_delta(data["conversation"], params.get("since"), same_attempt=same)
        if op == "rem.home":
            return self._rem_home(peer, data)
        if op == "rem.search":
            if "conversation_threads" in data:
                return {
                    "conversation_threads": _conversation_threads(data["conversation_threads"]),
                    "next": data["next"],
                }
            return _search_view(data["search"])
        if op == "rem.history":
            return self._rem_history(peer, data)
        if op == "rem.notices":
            return self._rem_notices(peer, data["after"], data["stored"], data["sources"])
        if op == "rem.task":
            return self._rem_task(peer, _text(params.get("task_id"), 128), data)
        if op == "rem.rems":
            return _rems_listing(data["rems"], self.projects(peer))
        if op == "rem.memories":
            return self._rem_memories(data, params.get("cursor"))
        if op == "rem.decisions":
            return self._rem_decisions(data)
        if op == "rem.thread":
            return self._rem_thread(_text(params.get("thread_id"), 128), data)
        if op == "developer.log":
            log = data["log"]
            if not log.pop("available"):
                raise Refused("unavailable", log["detail"])
            return log
        if op == "settings.get":
            return self._settings_view()
        if op == "provider.accounts":
            return self._provider_accounts(peer, _text(params.get("thread_id"), 64), data["menus"])
        if op == "posts.list":
            return self.posts.read(data)
        if op == "computer.status":
            return data["computer"]
        if op == "usage.overview":
            return self._usage(data)
        if op in {
            "workflows.failure",
            "workflows.list",
            "workflows.read",
            "workflows.runs",
            "workflows.tests",
            "workflows.tests.estimate",
            "workflows.trigger.changes",
        }:
            return self.workflows.read(peer, op, params, data)
        if op.startswith("source_control."):
            from gofer.devices import source_control

            shown = source_control.read(op, data, self.projects(peer))
            if op == "source_control.history":
                self._commit_rems(shown)
            return shown
        if op in {"files.list", "files.text"}:
            from gofer.devices import file_explorer

            return file_explorer.read(op, data, self.projects(peer))
        raise Refused("invalid", "Unknown desktop request.")

    @staticmethod
    def _rem_config_roots(store: Any) -> list[str]:
        """Folders Rem may send files from: its open projects and the Second Brain."""
        with store.read() as db:
            config = store.setting(db, "config")
        roots = [p["root"] for p in config.get("projects") or [] if p.get("root")]
        if (config.get("brain") or {}).get("root"):
            roots.append(config["brain"]["root"])
        return roots

    def _commit_rems(self, history: dict[str, Any]) -> None:
        """Name the Rem that made each commit History shows, from Raticode's own records
        (``rem_commit_records``): ``rem`` with id, name and picture; none when unknown."""
        store: Any = getattr(self.rem, "store", None)
        commits = history.get("commits")
        if not callable(getattr(store, "read", None)) or not isinstance(commits, list):
            return
        from gofer.ui import rem_commit_records

        try:
            with store.read() as db:
                owners = rem_commit_records.labels(db, (c.get("hash") or "" for c in commits))
                people = {
                    item["id"]: item for item in rem_commit_records.who(db, store, owners.values())
                }
        except (sqlite3.Error, AttributeError, TypeError):
            # History still shows; only the Rem names are left out.
            logger.warning("Couldn't read which Rem made History's commits", exc_info=True)
            return
        for commit in commits:
            person = people.get(owners.get(str(commit.get("hash") or "")) or "")
            if person:
                commit["rem"] = {
                    "id": person["id"],
                    "name": person["name"],
                    **_rem_picture(person, "rem"),
                }

    def _rem_home(self, peer: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
        from gofer.ui.rem_home import cancellable_request
        from gofer.ui.rem_home_store import ran_at, retention

        data = data or self._services("rem.home", {})
        snapshot = data["conversation"]
        conversation = snapshot.get("conversation") or {}
        # Messages sent while Rem was replying come last, marked waiting.
        messages = [
            *(snapshot.get("messages") or []),
            *({**m, "state": "waiting"} for m in snapshot.get("waiting") or []),
        ]
        # Decrypt the project catalog once, not once per task.
        catalog = self.projects(peer)
        window, extras = self._reply_groups(
            messages[-PHONE_WINDOW:], snapshot.get("reply_extras") or []
        )
        shown = _newest(self._phone_messages(peer, window, data, catalog))
        # The roots and replies of the groups these touch, from outside them.
        grouped = _newest(self._phone_messages(peer, extras, data, catalog), REPLY_EXTRAS_BUDGET)
        token = data.get("tasks_token")
        kept = self._phone_task_lists.get(peer)
        if token is not None and kept is not None and kept[:2] == (token, catalog):
            # Same build of the task list and the same project names: nothing to redo.
            listed = kept[2]
        else:
            listed = [
                self._task_summary(peer, task, catalog)
                for task in sorted(
                    (task for task in data["tasks"] if retention(task)["listed"]),
                    key=lambda task: (ran_at(task), task.get("created_at") or ""),
                    reverse=True,
                )
            ][:100]
            if token is not None:
                self._phone_task_lists[peer] = (token, catalog, listed)
        return {
            "turn_state": _text(conversation.get("turn_state") or "idle", 40),
            # What Rem is doing while it replies, such as "Reading earlier messages", or
            # why it hasn't read unread messages yet ("Waiting for you to finish typing").
            "turn_label": _text(conversation.get("turn_label"), 120)
            if conversation.get("turn_state") in {"replying", "waiting"}
            else "",
            # Rem's reply as it is being written; the finished message replaces it.
            "draft_reply": _text(conversation.get("draft_reply"), 4000)
            if conversation.get("turn_state") == "replying"
            else "",
            # When Rem reads the unread messages if nothing more is sent or typed, while it
            # waits; "" while the user types or Rem isn't waiting. read_in is the seconds
            # left as this desktop counts them, so a phone clock that is off doesn't matter.
            **_read_due(conversation),
            # The request whose reply Cancel stops now (rem.reply.cancel), or "" once Rem
            # acts on its reply. Phones show Cancel only when a desktop sends one.
            "cancel_reply": cancellable_request(conversation),
            "provider": _text(conversation.get("provider"), 80),
            "model": _text(conversation.get("model"), 160),
            # Each Rem's fallback provider standing in now (kind fallback: until, the
            # button rem.rems.change stop_fallback) or why its self-work stopped (kind
            # stopped: text, retry_at, and self_work_revision for selfwork.settings
            # start_now). Phones show the banners only when a desktop sends this.
            "provider_fallbacks": _provider_fallbacks(data.get("provider_fallbacks")),
            # Several Rems: every Rem's name and picture, removed Rems' kept ones, and each
            # added Rem's own reply (its lane). rem.rems and rem.rems.change work.
            **_rems_home(snapshot, conversation),
            # What the desktop didn't read for this snapshot, plus what didn't fit.
            "earlier": int(snapshot.get("earlier") or 0) + len(messages) - len(shown),
            "messages": shown,
            # Replies group under their root message (reply_root on a reply, replies on
            # its root); reply_extras are those groups' messages from outside these.
            "reply_groups": True,
            "conversation_pages": True,
            # Changes on Clear history, even if new messages arrived before the next poll.
            "conversation_id": _text(conversation.get("id"), 128),
            "reply_extras": grouped,
            # The Conversations pane: each conversation thread, newest activity first.
            "conversation_threads": _conversation_threads(snapshot.get("conversation_threads")),
            "conversation_search": True,
            # Finished one-time tasks leave the list; the most recently run comes first.
            "tasks": listed,
            # Board tickets named in these messages and on these tasks, by key, as they
            # are now. Only these keys show as ticket pills; any other stays plain text.
            "tickets": _ticket_index(data.get("tickets"), _shown_keys([*shown, *grouped], listed)),
            "files_thread": self.files_thread(peer),
            "media": True,
            "file_links": True,
            "file_streams": True,
            "attachment_files": True,
            "task_retention": True,
            "rich_results": True,
            "draft_deltas": True,
            "review_retry": True,
            # rem.run.pause and rem.run.resume work, and runs can be "paused".
            "run_pause": True,
            # This desktop takes rem.typing: Rem waits while the user types on the phone.
            "typing": True,
            # This desktop takes rem.read_now: Read now ends Rem's wait to read the unread
            # messages, and the chat shows read_due_at while it waits.
            "read_now": True,
            # rem.run.acknowledge_all dismisses every task update at once (Dismiss all).
            "dismiss_all": True,
            "memories": True,
            # rem.decisions and rem.decision.change work; task updates carry their question
            # in work.decision with live_status, and this is the decisions' revision now.
            "decisions": True,
            "decisions_revision": int((data.get("decisions") or {}).get("revision") or 0),
            # Requests waiting for the user, and Rem's own auto-mode answers to confirm.
            "decisions_waiting": sum(
                1
                for status in ((data.get("decisions") or {}).get("status") or {}).values()
                if status in {"pending", "provisional"}
            ),
            "phone_actions": True,
            "screen_context": True,
            # rem.message accepts refers_to, and messages carry what they reply to.
            "replies": True,
            # rem.message accepts replaces and attachments_from, and a cancelled reply's
            # note says cancelled, so the phone offers Edit after Cancel.
            "edit_cancelled": True,
            # rem.message's replaces also names a message Rem hasn't read, which the edit
            # takes the place of, and rem.take_back takes one back: the phone offers Edit
            # and Take back under unread messages.
            "edit_unread": True,
            # rem.send_to hands the user's read message to the Rem they chose, and
            # messages carry route_guess and sent_by_you: the phone offers Send to….
            "send_to": True,
            "voice_tidy": self._voice_tidy_on(),
            # rem.search finds words in the whole saved chat, and rem.history pages back
            # through what the phone doesn't hold. Phones send them only when this is on.
            "search": True,
        }

    def _phone_messages(
        self,
        peer: str,
        messages: list[dict[str, Any]],
        data: dict[str, Any],
        catalog: dict[str, dict[str, str]],
    ) -> list[dict[str, Any]]:
        """Chat messages shaped for a phone: links, files and actions it may use."""
        roots = [p["root"] for p in catalog.values()] + list(data.get("roots") or [])
        # Links in the conversation outlive a finished one-time task; say which still open.
        tasks = {task["id"] for task in data["tasks"]}
        threads = set(data.get("threads") or [])
        states = data.get("decisions") or {}
        items = []
        for message in messages:
            item = self._rem_message(message)
            # A report row opens its task first, then its surviving thread. Check the
            # full set here, before the phone's task list drops older tasks.
            for entry in item.get("self_work_report", {}).get("items", []):
                if entry["task_id"] not in tasks:
                    entry["task_id"] = ""
                if entry["thread_id"] not in threads:
                    entry["thread_id"] = ""
            if "work" in item:
                item["work"].update(
                    task_available=item["work"]["task_id"] in tasks,
                    thread_available=item["work"]["thread_id"] in threads,
                )
                decision = item["work"].get("decision")
                if decision and decision.get("id") and states:
                    # Its status now; empty once the user forgot it on the desktop.
                    decision["live_status"] = states["status"].get(decision["id"], "")
            for work in (item.get("replies") or {}).get("tasks") or []:
                # Each task a group of replies carries opens like a card does.
                work.update(
                    task_available=work["task_id"] in tasks,
                    thread_available=work["thread_id"] in threads,
                )
            attached = message.get("attachments") or []
            if message.get("role") == "user" and isinstance(attached, list) and attached:
                item["attachments"] = [
                    {
                        "file_id": _text(a.get("id"), 128),
                        "name": _text(a.get("name"), 160),
                        "size": int(a.get("size") or 0),
                    }
                    for a in attached[:REM_FILES]
                    if isinstance(a, dict)
                ]
            files = self._reply_files(peer, message, roots)
            if files:
                item["files"] = files
            actions = self._phone_actions(peer, message)
            if actions:
                item["phone_actions"] = actions
            mentions = _file_mentions(message)
            if mentions:
                item["file_mentions"] = mentions
            linked = _linked_files(message, getattr(self.rem, "data_dir", None))
            if linked:
                item["linked_files"] = linked
            items.append(item)
        return items

    def _rem_history(self, peer: str, data: dict[str, Any]) -> dict[str, Any]:
        """A page of Rem's chat from before what the phone holds, oldest first.

        Each message is shaped as in ``rem.home``. When the page would be too long for one
        reply, the messages nearest the phone's are kept and the rest counted in ``earlier``.
        """
        page = data["page"]
        catalog = self.projects(peer)
        window, extras = self._reply_groups(page["messages"], page.get("reply_extras") or [])
        items = self._phone_messages(peer, window, data, catalog)
        if "has_more" in page:
            # Always keep the root, including when the newest replies fill the byte
            # budget. The next cursor is the first reply that actually reached the phone.
            replies = _newest(items[1:])
            if len(items) > 1 and not replies:
                raise Refused("unavailable", "This reply is too large for the phone.")
            shown = [items[0], *replies]
        else:
            shown = _newest(items)
        grouped = _newest(self._phone_messages(peer, extras, data, catalog), REPLY_EXTRAS_BUDGET)
        return {
            "messages": shown,
            **(
                {"has_more": page["has_more"] or len(shown) < len(items)}
                if "has_more" in page
                else {}
            ),
            "reply_extras": grouped,
            "earlier": int(page.get("earlier") or 0) + len(items) - len(shown),
            "tickets": _ticket_index(data.get("tickets"), _shown_keys([*shown, *grouped], [])),
        }

    def _reply_groups(
        self, messages: list[dict[str, Any]], extras: list[dict[str, Any]]
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """[messages] and [extras] with each root's ``replies`` summed up, as the desktop does.

        The files a group shows are the ones its messages link, so they are read first.
        """
        from gofer.ui import rem_chat_replies
        from gofer.ui.file_mentions import with_file_mentions

        data_dir = getattr(self.rem, "data_dir", None)
        folder = Path(data_dir) if data_dir else None
        window = with_file_mentions(messages, folder)
        more = with_file_mentions(extras, folder)
        rem_chat_replies.summarize(window, more)
        return window, more

    def _asked_by(self, peer: str, message: dict[str, Any]) -> bool:
        """Whether this Rem message answers a request this phone sent."""
        request = message.get("reply_to")
        return isinstance(request, str) and (
            self.db.execute(
                "SELECT 1 FROM device_rem_requests WHERE peer=? AND request=?", (peer, request)
            ).fetchone()
            is not None
        )

    def _phone_actions(self, peer: str, message: dict[str, Any]) -> list[dict[str, Any]]:
        """Rem's suggested phone actions, only for the phone that asked, checked again."""
        from gofer.ui.rem_phone_actions import clean_phone_actions

        raw = message.get("phone_actions")
        if message.get("role") == "user" or not raw or not self._asked_by(peer, message):
            return []
        return clean_phone_actions(raw)

    def _notice_sources(
        self,
        rem: Any,
        include: list[str],
        positions: tuple[int, int | None, int | None] | None,
    ) -> dict[str, Any]:
        """Self-work and workflow alerts after ``positions``, and the next position.

        Every source's position moves on whichever switches are on, so a switch turned on
        later starts from now instead of from when the first one went on. A phone with no
        saved ``mark`` passes ``None`` and only learns the current positions.
        """
        from gofer.core.phone_alerts import PhoneAlertStore

        report, _, workflow = positions or (None, None, None)
        reports = rem.self_work.alerts_after(report)
        data_dir = getattr(rem, "data_dir", None)
        workflows: dict[str, Any] = (
            PhoneAlertStore(Path(data_dir)).after(workflow)
            if data_dir
            else {"last": 0, "more": False, "dropped": 0, "alerts": []}
        )
        alerts = [*reports["alerts"], *workflows["alerts"]]
        return {
            "include": include,
            # The middle place held the removed Organizations' position; it stays "-" so
            # marks keep their shape for phones that saved one.
            "mark": f"n1.{reports['last']}.-.{workflows['last']}",
            "more": reports["more"] or workflows["more"],
            # The position moves either way; only a phone with the switch on hears of gaps.
            "dropped": workflows.get("dropped", 0) if "workflow" in include else 0,
            "alerts": [a for a in alerts if a["reason"] in include],
        }

    def _rem_notices(
        self,
        peer: str,
        after: int | None,
        stored: dict[str, Any],
        sources: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Rem's new messages for this phone's alerts.

        A phone hears about replies and updates for its own requests. Answers to questions
        typed on the desktop, and updates for tasks started there, stay on the desktop
        unless ``sources`` is set, when the phone also hears about the tasks it asked for.
        ``cursor`` is the last message position read; with no ``after``, or one past the
        end of a reset conversation, it only returns the current position.
        """
        latest = int(stored["latest"])
        if after is None or after > latest:
            return _notice_answer([], latest, latest, sources)
        messages = stored["messages"]
        candidates = {str(m.get("id")) for m in messages if m.get("role") == "user"}
        candidates.update(str(v) for v in stored["sources"].values() if v)
        if stored["asked"]:
            candidates.add(str(stored["asked"]))
        mine = self._phone_requests(peer, candidates)
        asked = str(stored["asked"]) in mine if stored["asked"] else False
        found = []
        for message in messages:
            if message.get("role") == "user":
                asked = str(message.get("id")) in mine
                continue
            if message.get("role") != "rem":
                continue
            work = message.get("work") if isinstance(message.get("work"), dict) else {}
            update = message.get("kind") == "task_update"
            reason = ""
            if not (stored["sources"].get(work.get("task_id")) in mine if update else asked):
                # Self-work's own alerts (``sources``) already cover the work it started,
                # so its updates in chat don't alert a second time.
                reason = (
                    _task_reason(work, sources["include"])
                    if sources and update and not work.get("self_work")
                    else ""
                )
                if not reason:
                    continue
            clean = _alert_text if reason else _text
            body = clean(message.get("body"), 1500)
            step = message.get("computer_step")
            if isinstance(step, dict) and step.get("step"):
                # What RT Computer Use needs the user to do, first: an alert shows two lines.
                body = f"{_alert_text(step['step'], 600)}\n{body}"
            found.append(
                {
                    "id": _text(message.get("id"), 128),
                    "kind": "task_update" if update else "reply",
                    "body": body,
                    "created_at": _text(message.get("created_at"), 80),
                    "title": clean(work.get("title"), 160),
                    "needs_user": work.get("needs_user") is True,
                    **({"reason": reason} if reason else {}),
                    **_notice_decision(work.get("decision"), clean),
                }
            )
        return _notice_answer(found, int(stored["last"]), latest, sources)

    def _phone_requests(self, peer: str, candidates: set[str]) -> set[str]:
        """The Rem chat messages among ``candidates`` that this phone sent."""
        return {
            row[0]
            for row in rows_for_ids(
                self.db,
                "SELECT request FROM device_rem_requests WHERE peer=? AND request IN ({ids})",
                sorted(candidates),
                before=(peer,),
                batch=400,
            )
        }

    def _reply_files(
        self, peer: str, message: dict[str, Any], roots: list[str]
    ) -> list[dict[str, Any]]:
        """Offer the files on Rem's reply to the phone that asked for them, once each."""
        files = message.get("files")
        if not isinstance(files, list) or not files or not self._asked_by(peer, message):
            return []
        identity = _text(message.get("id"), 128)
        streams = self.app.streams.used_by(peer)
        result = []
        for position, item in enumerate(files[:REM_FILES]):
            if streams:
                shown = self._streamed_reply(item)
                if shown:
                    # Read when the phone opens it (stream_target), so nothing is copied here.
                    source = f"raticode-reply-file:{peer}:{identity}:{position}"
                    shown["file_id"] = str(uuid5(NAMESPACE_URL, source))
                    result.append({**shown, "position": position})
                continue
            row = self.db.execute(
                "SELECT file,name,size FROM device_rem_files WHERE peer=? AND message=? "
                "AND position=?",
                (peer, identity, position),
            ).fetchone()
            if row is None:
                # Rem approved these files when it wrote the reply, including ones outside
                # its open folders that the user asked for by path (rem_home.reply_files).
                shown = self._streamed_reply(item)
                if shown and shown["size"] > MAX_FILE:
                    # Too large for an older phone app. Its row says so there, and this
                    # isn't kept, so updating the app is enough to open the file.
                    result.append({"file_id": str(uuid4()), **shown})
                    continue
                offer = self._offer(peer, item, roots, own_folder=True)
                row = (offer["file_id"], offer["name"], offer["size"]) if offer else (None, "", 0)
                self.db.execute(
                    "INSERT INTO device_rem_files VALUES (?,?,?,?,?,?)",
                    (peer, identity, position, *row),
                )
            if row[0]:
                result.append({"file_id": row[0], "name": row[1], "size": row[2]})
        return result

    @staticmethod
    def _streamed_reply(item: Any) -> dict[str, Any] | None:
        """A reply file's name and size now, or None when it is gone or can't be shown."""
        path = Path(str(item.get("path") or "")) if isinstance(item, dict) else None
        if path is None or not path.is_absolute() or not _phone_name(path.name[:160]):
            return None
        try:
            info = path.lstat()
        except (OSError, ValueError):
            return None
        if not stat.S_ISREG(info.st_mode):
            return None
        return {"name": path.name[:160], "size": info.st_size}

    def stream_target(self, peer: str, source: dict[str, Any]) -> FileTarget:
        """The file a phone's stream names, after every check a file event makes.

        ``source`` names a message, a link, a project file or an offer, never a path the
        phone made up. Called inside the registry lock.
        """
        kind = source.get("kind")
        params = {key: value for key, value in source.items() if key != "kind"}
        if kind == "offer":
            # A file offered in a shared thread; the thread's own grant covers it.
            offered: FileTarget = self.app.offered_target(peer, params)
            return offered
        if not self.allowed(peer):
            raise Refused("unauthorized", "Use Raticode from this phone is off.")
        if kind == "link":
            return self._link_target(peer, params)[0]
        if kind == "attachment":
            return self._attachment_target(peer, params)
        if kind == "explorer":
            return self._explorer_target(peer, params)[0]
        if kind == "reply":
            return self._reply_target(peer, params)
        raise Refused("invalid", "This file can't be opened from the phone.")

    def _reply_target(self, peer: str, params: dict[str, Any]) -> FileTarget:
        """A file Rem sent with a reply to this phone, by its place on that reply."""
        message_id, position = params.get("message_id"), params.get("position")
        if (
            not isinstance(message_id, str)
            or not 0 < len(message_id) <= 200
            or type(position) is not int
            or not 0 <= position < REM_FILES
        ):
            raise Refused("invalid", "This file can't be opened from the phone.")
        message = self._need(self.rem, "Rem").store.find_message(message_id)
        files = (message or {}).get("files")
        if (
            message is None
            or not isinstance(files, list)
            or position >= len(files)
            or not isinstance(files[position], dict)
            or not self._asked_by(peer, message)
        ):
            raise Refused("not_found", "This file is no longer in Rem's chat.")
        # Rem approved these files when it wrote the reply (rem_home.reply_files).
        return self._scoped_path(
            Path(str(files[position].get("path") or "")), self._rem_roots(peer), own_folder=True
        )

    def _offer(
        self, peer: str, item: Any, roots: list[str], *, own_folder: bool = False
    ) -> dict[str, Any] | None:
        path = Path(str((item or {}).get("path") or "")) if isinstance(item, dict) else None
        if path is None:
            return None
        try:
            return self._offer_path(peer, path, roots, own_folder=own_folder)
        except Refused as exc:
            logger.info("Rem reply file not offered to phone: %s", exc.code)
            return None

    def _offer_path(
        self, peer: str, path: Path, roots: list[str], *, own_folder: bool = False
    ) -> dict[str, Any]:
        """Offer one file from Rem's folders on the phone's Rem chat channel."""
        target = self._scoped_path(path, roots, own_folder=own_folder)
        thread = self.files_thread(peer)
        try:
            # The scoped snapshot refuses symlinks and anything but a regular file.
            offer: dict[str, Any] = self.app.files.snapshot(peer, thread, target.root, target.path)
        except PairingError as exc:
            raise _snapshot_refused(exc) from None
        self.app._emit(peer, {"thread_id": thread, "request_id": str(uuid4())}, "file.offer", offer)
        return offer

    @staticmethod
    def _scoped_path(path: Path, roots: list[str], *, own_folder: bool = False) -> FileTarget:
        """Where one file from Rem's folders is read from, or a refusal.

        ``own_folder`` is for files Rem chose for its chat: files already on one of its
        replies, and links in its chat replies that the user taps. One outside the open
        folders is read from its own folder, after the sensitive-file check. Links in
        task threads and shared threads never use it, so they stay inside the folders.
        """
        if not path.is_absolute() or not _phone_name(path.name[:160]):
            raise Refused("unauthorized", OUTSIDE)
        # A link may name a project through the symlinked folder it was opened from.
        # Only that root is followed; the snapshot opens everything below it unfollowed.
        for root in map(Path, roots):
            if path.is_relative_to(root) and not path.is_relative_to(root.resolve()):
                path = root.resolve() / path.relative_to(root)
                break
        # Rem stores resolved paths; a project may be open through a symlinked folder.
        inside = [Path(r).resolve() for r in roots if path.is_relative_to(Path(r).resolve())]
        if not inside and own_folder and path.parent.resolve() == path.parent:
            inside = [path.parent]
        if not inside:
            raise Refused("unauthorized", OUTSIDE)
        return FileTarget(max(inside, key=lambda r: len(r.parts)), path)

    def _rem_roots(self, peer: str) -> list[str]:
        """Folders Rem may send files from, as ``rem.home`` offers them."""
        store = self._need(self.rem, "Rem").store
        with store.read() as db:
            config = store.setting(db, "config")
        roots = [p["root"] for p in self.projects(peer).values()]
        roots += [p["root"] for p in config.get("projects") or [] if p.get("root")]
        if (config.get("brain") or {}).get("root"):
            roots.append(config["brain"]["root"])
        return roots

    def _evidence_roots(self, thread: str) -> list[str]:
        """The evidence folders of the runs that write this work thread.

        A folder counts only when it is a real folder, not a link to somewhere else.
        """
        from gofer.ui.scratch_cleanup import evidence_folder

        data_dir = getattr(self.rem, "data_dir", None)
        if not data_dir:
            return []
        data = Path(data_dir)
        roots = []
        for run in self._need(self.rem, "Rem").store.thread_runs(thread):
            folder = evidence_folder(data, run)
            try:
                real = folder.is_dir() and folder.resolve() == evidence_folder(data.resolve(), run)
            except (OSError, RuntimeError):
                continue
            if real:
                roots.append(str(folder))
        return roots

    def _evidence_link(
        self, peer: str, params: dict[str, Any], identity: str, href: str
    ) -> tuple[str, list[str]]:
        """A ticket's evidence file a phone tapped, as a one-link body, and where it may be.

        The file must be one the ticket's workers linked (rem_ticket_evidence), named by
        its ID with the same link. It opens from the open folders or the evidence folder
        of the run that linked it.
        """
        if params.get("scope", "rem") != "rem":
            raise Refused("invalid", "Choose a ticket.")
        try:
            found = self._need(self.rem, "Rem").kanban.evidence_file(
                {"ticket_id": _text(params.get("ticket_id"), 128), "scope": "rem"},
                identity,
            )
        except ValueError as exc:
            raise _service_error(exc) from None
        if found is None or found[0].get("href") != href:
            raise Refused("not_found", "That file is no longer in this ticket's evidence.")
        item, ticket_roots = found
        roots = self._rem_roots(peer) + ticket_roots
        thread = str(item.get("thread_id") or "")
        if _CANONICAL_ID.fullmatch(thread):
            roots += self._evidence_roots(thread)
        return f"[{item.get('name') or 'file'}](<{href}>)", roots

    def _refuse_sensitive_link(self, peer: str, path: Path, roots: list[str] | None) -> None:
        """A tapped link never sends a credential store, a secret-looking file or
        Raticode's own data, even inside an open folder. The user can still ask Rem for
        it by its full path, which rem_home.reply_files checks against their message."""
        from gofer.ui.rem_home import sensitive_path

        resolved = path.resolve()
        folders = [Path(root).resolve() for root in roots or self._rem_roots(peer) if root]
        opened = max(
            (root for root in folders if resolved.is_relative_to(root)),
            key=lambda root: len(root.parts),
            default=None,
        )
        data_dir = getattr(self.rem, "data_dir", None)
        if sensitive_path(resolved, Path(data_dir) if data_dir else None, opened=opened):
            raise Refused("unauthorized", SENSITIVE)

    def _rem_link_text(self, message_id: str, href: str) -> tuple[str | None, bool]:
        """The text of the Rem chat message that holds [href], and whether [href] is the
        full path of a file Rem sent with it or saved as a report.

        [message_id] names one message, by ID, so a link in a message paged back from
        history opens too. The files under a group of replies are the ones its messages
        show, and a phone opens them by the group's first message (often the user's own),
        so Rem's replies in that group count as well. The text is None only when the
        message is gone; a message that holds no such link answers with empty text.
        """
        store = self._need(self.rem, "Rem").store
        found = store.find_message(message_id)
        if found is None:
            return None, False
        own = [found] if found.get("role") == "rem" else []
        for message in own + store.group_replies(message_id, roles=("rem",)):
            text = _authored([message], str(message.get("id")), {"rem"}) or ""
            if _whole_link(text, href):
                return text, False
            if href in shown_paths(message):
                return text, True
        return "", False

    def _link_target(
        self, peer: str, params: dict[str, Any]
    ) -> tuple[FileTarget, dict[str, Any] | None]:
        """The file a tapped link names, and the shared thread's context if it is in one.

        No model runs. The link must be in a message Rem or an agent wrote, so the phone can't
        name paths of its own. The scoped open then decides, exactly as for
        files Rem attaches, whether the file may leave the desktop.
        """
        source = params.get("source")
        href = params.get("href")
        message_id = params.get("message_id")
        thread = _text(params.get("thread_id"), 128)
        if (
            source not in LINK_SOURCES
            or not isinstance(href, str)
            or not 0 < len(href.strip()) <= LINK_LIMIT
            or not isinstance(message_id, str)
            or not 0 < len(message_id) <= 200
            or (source not in {"rem", "ticket"} and not _CANONICAL_ID.fullmatch(thread))
        ):
            raise Refused("invalid", "This link can't be opened from the phone.")
        base: str | None = None
        context: dict[str, Any] | None = None
        roots: list[str] | None = None
        body: str | None
        # A file Rem sent with a reply or saved as a report is named by its full path.
        attached = False
        if source == "ticket":
            body, roots = self._evidence_link(peer, params, message_id, href)
        elif source == "thread":
            context, body = self._shared_link_message(peer, thread, message_id)
            base = context["project_path"]
        elif source == "rem_thread":
            data = self._need(self.rem, "Rem").store.thread(thread)
            body = _authored(data.get("messages") or [], message_id, {"assistant"})
            base = (data.get("metadata") or {}).get("projectRoot") or None
            # A worker's evidence files outlive its turn in its scratch folder.
            roots = self._rem_roots(peer) + self._evidence_roots(thread)
        else:
            body, attached = self._rem_link_text(message_id, href)
        if body is None:
            raise Refused("not_found", "This message is no longer on the desktop.")
        if not attached and not _whole_link(body, href):
            raise Refused("not_found", "That link isn't in this message on the desktop.")
        # A full path Rem wrote as plain text is exactly the text the phone linked; it is
        # read as written, so spaces, "#", "?" and "~/" name the file the desktop found.
        mentioned = attached or (
            source == "rem" and href in {m["text"] for m in file_mentions(body)}
        )
        path = _linked_file([os.path.expanduser(href)] if mentioned else link_paths(href), base)
        self._refuse_sensitive_link(
            peer,
            path,
            roots
            if context is None
            else [p["root"] for p in context.get("projects") or [] if p.get("root")] + [base],
        )
        if context is not None:
            try:
                return self.app.thread_target(context, path), context
            except PairingError as exc:
                raise _snapshot_refused(exc) from None
        # Rem's chat may send any file the desktop account can read, as its reply
        # files do; a link in a task thread stays within the open folders.
        return (
            self._scoped_path(path, roots or self._rem_roots(peer), own_folder=source == "rem"),
            None,
        )

    def _file_link(self, peer: str, params: dict[str, Any]) -> dict[str, Any]:
        """Offer the file a tapped link names to a phone that takes file events."""
        target, context = self._link_target(peer, params)
        path, thread = target.path, _text(params.get("thread_id"), 128)
        _event_sized(path)
        channel = thread if context is not None else self.files_thread(peer)
        key = hashlib.sha256(str(path).encode("utf-8", "surrogatepass")).hexdigest()
        previous = self.db.execute(
            "SELECT file FROM device_link_files WHERE peer=? AND thread=? AND path=?",
            (peer, channel, key),
        ).fetchone()
        try:
            offer: dict[str, Any] = self.app.files.snapshot(
                peer, channel, target.root, path, target.identity
            )
        except PairingError as exc:
            raise _snapshot_refused(exc) from None
        self.app._emit(
            peer, {"thread_id": channel, "request_id": str(uuid4())}, "file.offer", offer
        )
        # A repeated tap replaces the earlier copy unless the phone is downloading it.
        if (
            previous is not None
            and not self.db.execute(
                "SELECT 1 FROM device_file_sends WHERE peer=? AND id=?", (peer, previous[0])
            ).fetchone()
        ):
            self.app.files.cancel(peer, channel, previous[0])
        self.db.execute(
            "INSERT OR REPLACE INTO device_link_files VALUES (?,?,?,?)",
            (peer, channel, key, offer["file_id"]),
        )
        return {
            "file_id": offer["file_id"],
            "name": offer["name"],
            "size": offer["size"],
            "thread_id": channel,
        }

    def _explorer_target(
        self, peer: str, params: dict[str, Any]
    ) -> tuple[FileTarget, os.stat_result]:
        """A file in an open project, checked by the file explorer's rules."""
        from gofer.devices import file_explorer

        data_dir = getattr(self.rem, "data_dir", None)
        _, root, path, info = file_explorer.offer_target(
            self.projects(peer), params, Path(data_dir) if data_dir else None
        )
        return FileTarget(root, path), info

    def _file_open(self, peer: str, params: dict[str, Any]) -> dict[str, Any]:
        """Offer a file the phone's file explorer opened, from an open project only.

        The phone names the project by catalog ID and the file by its path in it. The
        explorer's checks (no links, no secret-looking files, at most 10 MiB) run first,
        then the scoped snapshot reads the file without following links, as for every
        file the desktop sends. Opening the same file again replaces the earlier copy
        unless the phone is downloading it.
        """
        from gofer.devices import file_explorer

        (root, path, _, _), info = self._explorer_target(peer, params)
        _event_sized(path)
        channel = self.files_thread(peer)
        key = hashlib.sha256(str(path).encode("utf-8", "surrogatepass")).hexdigest()
        previous = self.db.execute(
            "SELECT file FROM device_link_files WHERE peer=? AND thread=? AND path=?",
            (peer, channel, key),
        ).fetchone()
        try:
            offer: dict[str, Any] = self.app.files.snapshot(peer, channel, root, path)
        except PairingError as exc:
            raise _snapshot_refused(exc) from None
        self.app._emit(
            peer, {"thread_id": channel, "request_id": str(uuid4())}, "file.offer", offer
        )
        if (
            previous is not None
            and not self.db.execute(
                "SELECT 1 FROM device_file_sends WHERE peer=? AND id=?", (peer, previous[0])
            ).fetchone()
        ):
            self.app.files.cancel(peer, channel, previous[0])
        self.db.execute(
            "INSERT OR REPLACE INTO device_link_files VALUES (?,?,?,?)",
            (peer, channel, key, offer["file_id"]),
        )
        return {
            "file_id": offer["file_id"],
            "name": offer["name"],
            "size": offer["size"],
            "thread_id": channel,
            "path": str(params.get("path") or ""),
            "modified": file_explorer.when(info.st_mtime),
        }

    def _shared_link_message(
        self, peer: str, thread: str, message_id: str
    ) -> tuple[dict[str, Any], str | None]:
        """The shared thread's file context and the agent message holding a link."""
        from gofer.ui.device_chat import validate_context

        row = self.db.execute(
            "SELECT context FROM device_grants WHERE peer=? AND thread=?", (peer, thread)
        ).fetchone()
        if row is None:
            raise Refused("unauthorized", "This thread is no longer shared with this phone.")
        context = validate_context(self.app._decode(peer, row[0]))
        for message in self.app.workspace.desktop_messages(peer, thread):
            body = str(message.get("body") or "")
            identity = str(message.get("id") or "")
            # History splits long messages; each fragment after the first has its own ID.
            fragments = {identity} | {
                str(uuid5(NAMESPACE_URL, f"raticode-message:{identity}:{offset}"))
                for offset in range(0, max(1, len(body)), 4000)
            }
            if message_id in fragments:
                return context, body if message.get("role") == "assistant" else None
        return context, None

    @staticmethod
    def _rem_message(message: dict[str, Any]) -> dict[str, Any]:
        item: dict[str, Any] = {
            "id": _text(message.get("id"), 128),
            "role": _text(message.get("role"), 20),
            "body": _text(message.get("body"), 6000),
            "created_at": _text(message.get("created_at"), 80),
        }
        # Which Rem wrote it, and which Rems a message of yours went to (several Rems).
        if message.get("rem_id"):
            item["rem_id"] = _text(message["rem_id"], 64)
        routed = message.get("routed_to")
        if isinstance(routed, list):
            item["routed_to"] = [_text(r, 64) for r in routed if isinstance(r, str)][:REMS_MAX]
        if message.get("auto_routed") is True:
            item["auto_routed"] = True
        # Rem couldn't decide and gave it to the first Rem with the project, or the user
        # sent it to its Rem with Send to….
        for flag in ("route_guess", "sent_by_you"):
            if message.get(flag) is True:
                item[flag] = True
        work = message.get("work")
        if isinstance(work, dict):
            item["work"] = {
                key: _text(work.get(key), 160)
                for key in ("task_id", "run_id", "thread_id", "title", "type", "state")
            }
            tickets = _ticket_refs(work.get("tickets"))
            if tickets:
                item["work"]["tickets"] = tickets
            if work.get("self_work"):
                item["work"]["self_work"] = _text(work["self_work"], 20)
            if work.get("paused_by") in {"user", "priority"}:
                # A paused card: by the user, or making way for the user's own work.
                item["work"]["paused_by"] = work["paused_by"]
            decision = _decision_card(work.get("decision"))
            if decision:
                # The question this run brings the user, with Rem's recommendation.
                item["work"]["decision"] = decision
        started = message.get("self_work")
        if isinstance(started, dict):
            # Cards one self-work pass started share a batch; the phone shows them together.
            item["self_work"] = {
                "kind": _text(started.get("kind"), 20),
                "batch": _text(started.get("batch"), 64),
            }
        if isinstance(message.get("state"), str):
            item["state"] = _text(message["state"], 40)
        if message.get("kind") == "task_update":
            item["kind"] = "task_update"
        report = message.get("self_work_report")
        if message.get("kind") == "self_work_report" and isinstance(report, dict):
            # What self-work did in one period; each item opens its task like a card.
            item["kind"] = "self_work_report"
            counts = report.get("counts")
            if not isinstance(counts, dict):
                counts = {}
            item["self_work_report"] = {
                "period_id": _text(report.get("period_id"), 64),
                "started_at": _text(report.get("started_at"), 80),
                "ended_at": _text(report.get("ended_at"), 80),
                "ended_by": _text(report.get("ended_by"), 20),
                "counts": {
                    str(key)[:30]: value
                    for key, value in counts.items()
                    if isinstance(value, int) and not isinstance(value, bool)
                },
                "items": [
                    {
                        **{
                            key: _text(entry.get(key), 160)
                            for key in (
                                "task_id",
                                "run_id",
                                "thread_id",
                                "title",
                                "kind",
                                "outcome",
                            )
                        },
                        "tickets": _ticket_refs(entry.get("tickets")),
                    }
                    for entry in report.get("items") or []
                    if isinstance(entry, dict)
                ][:30],
            }
            if isinstance(report.get("rows"), list):
                # The report's numbers as label and value rows, in the desktop's order; the
                # phone shows them as they are (rem_self_work_stats.rows).
                item["self_work_report"]["headline"] = _text(report.get("headline"), 200)
                item["self_work_report"]["rows"] = [
                    {
                        "key": _text(row.get("key"), 200),
                        "label": _text(row.get("label"), 80),
                        "value": _text(row.get("value"), REPORT_VALUE_MAX),
                        "group": _text(row.get("group"), 20),
                        "card": bool(row.get("card")),
                    }
                    for row in report["rows"]
                    if isinstance(row, dict) and row.get("label")
                ][:50]
            verified = report.get("verified_work")
            if isinstance(verified, dict):
                # "3 of 4 tickets passed review first time", a line for the card.
                item["self_work_report"]["verified_work"] = {
                    "line": _text(verified.get("line"), 160),
                    **{
                        key: verified[key]
                        for key in ("accepted", "first_pass", "repairs", "blocked", "finished")
                        if isinstance(verified.get(key), int)
                        and not isinstance(verified.get(key), bool)
                    },
                }
        queued = message.get("queued_after")
        if message.get("role") == "user" and isinstance(queued, list):
            # A request the user queued behind these tasks; Rem got it once they succeeded.
            item["queued_after"] = [
                _text(entry.get("title"), 160) for entry in queued if isinstance(entry, dict)
            ][:10]
        referenced = message.get("referenced")
        if isinstance(referenced, dict) and isinstance(message.get("refers_to"), str):
            # Only a preview of the message replied to: its files and cards stay with it.
            item["refers_to"] = _text(message["refers_to"], 128)
            item["referenced"] = _reference(referenced, item["refers_to"])
            more = message.get("also_referenced")
            if isinstance(more, list) and more:
                # A reply to several messages Rem read together: a banner for each other one.
                item["also_referenced"] = [
                    _reference(other, _text(other.get("id"), 128))
                    for other in more[:20]
                    if isinstance(other, dict)
                ]
        if isinstance(message.get("reply_root"), str) and message["reply_root"]:
            # The root of the group of replies this message is in (rem_chat_replies).
            item["reply_root"] = _text(message["reply_root"], 128)
            if "reply_seq" in message:
                item["reply_seq"] = message["reply_seq"]
                item["previous_reply_seq"] = message["previous_reply_seq"]
        running = message.get("running_task")
        if isinstance(running, dict) and running.get("question") and running.get("open"):
            # A running task waits on this answer: it shows even while its replies are closed.
            item["open_question"] = True
        step = message.get("computer_step")
        if message.get("role") != "user" and isinstance(step, dict):
            # What only the user can do before RT Computer Use goes on, or what went wrong,
            # with Continue (rem.computer_continue) while ``open``. It shows even while its
            # replies are closed.
            item["computer_step"] = {
                "label": _text(step.get("label"), 80),
                "step": _alert_text(step.get("step"), 600),
                "open": step.get("open") is True,
                "note": _text(step.get("note"), 200),
            }
            if step.get("open") is True:
                item["open_question"] = True
        group = _reply_summary(message.get("replies"))
        if group:
            item["replies"] = group
        thread = message.get("self_work_thread")
        if message.get("role") != "user" and isinstance(thread, str) and thread:
            # The first message of a self-work thread, with the thread's name; the phone shows
            # "Self-work · <name>" above it, the user's name for it first (rem_chat_replies).
            item["self_work_thread"] = _text(thread, 128)
            item["thread_title"] = _text(message.get("thread_title"), 200)
        if message.get("role") != "user" and message.get("cancelled") is True:
            # Rem's note in place of a reply the user cancelled; Edit shows under their message.
            item["cancelled"] = True
        if message.get("role") == "user" and message.get("read_at"):
            # Rem has read this message (rem_unread); the phone shows a read mark.
            item["read"] = True
        if (
            message.get("role") == "user"
            and message.get("state") == "waiting"
            and message.get("source") in {None, "phone"}
        ):
            # One the user wrote that Rem hasn't read: Edit and Take back show under it
            # (edit_unread). Raticode's own messages for the user aren't theirs to change.
            item["can_edit"] = True
        item.update(_rich_message(message))
        from gofer.ui.rem_home_memory import phone_record

        note = phone_record(message.get("memory"))
        if note:
            if any(entry.get("until") for entry in note.get("saved", [])):
                from gofer.ui.rem_self_work_windows import default_zone

                note["timezone"] = default_zone()
            item["memory"] = note
        if message.get("role") != "user":
            edits = _decision_edits(message.get("decision_edits"))
            if edits:
                # Changes the user asked for, each waiting for OK or settled.
                item["decision_edits"] = edits
        return item

    @staticmethod
    def _run(run: dict[str, Any] | None) -> dict[str, Any] | None:
        if not run:
            return None
        from gofer.ui.rem_home_sleep import public as public_sleep
        from gofer.ui.rem_home_store import paused_by, progress_step

        return {
            "run_id": _text(run.get("id"), 128),
            "state": _text(run.get("state"), 40),
            # Plan, Work, Check or Report: a queued run whose work is done is at Check.
            "step": progress_step(run),
            "created_at": _text(run.get("created_at"), 80),
            "finished_at": _text(run.get("finished_at"), 80),
            "summary": _text(run.get("summary_short") or run.get("summary"), 700),
            "needs_user": run.get("needs_user") is True,
            "acknowledged": run.get("acknowledged") is True,
            "thread_id": _text(run.get("thread_id"), 128),
            "verification_thread_id": _text(run.get("verification_thread_id"), 128),
            # Live progress: the step label, why it is waiting, and its checks so far.
            "phase_label": _text(run.get("phase_label"), 160),
            "waiting_reason": _text(run.get("waiting_reason"), 240),
            "checks": _checks(run.get("criteria")),
            # Whether Retry review would be accepted for this run right now.
            "review_retryable": run.get("review_retryable") is True,
            # Board tickets the run created, worked on or changed.
            "tickets": _ticket_refs(run.get("tickets")),
            # Who paused a paused run: the user, or self-work making way for the user's work.
            "paused_by": paused_by(run) if run.get("state") == "paused" else "",
            # A worker's sleep while it waits for something outside Raticode, or null. Older
            # phones ignore it and show waiting_reason; it also tells a phone Wake now works.
            "sleep": public_sleep(run),
            # The question the run brings the user, with Rem's recommendation; or null.
            "decision": _decision_card(run.get("decision_request")),
            # A paired desktop with room for this waiting run, offered as Run there; or null.
            "suggestion": _placement_suggestion(run.get("suggestion")),
        }

    def _task_summary(
        self,
        peer: str,
        task: dict[str, Any],
        catalog: dict[str, dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        from gofer.rattish.triggers import describe_cron
        from gofer.ui.rem_home_store import ran_at, retention

        schedule = task.get("schedule") or {}
        cron = _text(schedule.get("cron"), 120)
        # listed, finished_at and cleanup_at: whether a finished one-time task is still listed.
        kept = retention(task)
        return {
            "task_id": _text(task.get("id"), 128),
            # The Rem whose task it is, so the phone counts each Rem's own running work.
            "rem_id": _text(task.get("rem_id"), 64) or "rem",
            "title": _text(task.get("title"), 160),
            "type": _text(task.get("type"), 20),
            "state": _text(task.get("state"), 20),
            "revision": int(task.get("revision") or 1),
            "schedule": {
                "kind": _text(schedule.get("kind") or "once", 20),
                "at": _text(schedule.get("at"), 80),
                "local_time": _text(schedule.get("local_time"), 10),
                "weekdays": [_text(day, 12) for day in (schedule.get("weekdays") or [])][:7],
                "every_minutes": int(schedule.get("every_minutes") or 0),
                "timezone": _text(schedule.get("timezone"), 80),
                # A Custom schedule's cron text and the same in words, such as "Weekdays
                # at 9:00"; the words are empty for an unusual expression.
                "cron": cron,
                "summary": describe_cron(cron) if schedule.get("kind") == "cron" else "",
            },
            "next_occurrence_at": _text(task.get("next_occurrence_at"), 80),
            "project_name": self._project_name(peer, task.get("project_dir"), catalog),
            "active_run": self._run(task.get("active_run")),
            "last_run": self._run(task.get("last_run")),
            "ran_at": _text(ran_at(task), 80),
            **{key: value if key == "listed" else _text(value, 80) for key, value in kept.items()},
            # Only while the task waits for other tasks to succeed; older desktops never send it.
            **({"dependency": _dependency(task["dependency"])} if task.get("dependency") else {}),
        }

    def _rem_task(
        self, peer: str, identifier: str, data: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        data = data or self._services("rem.task", {"task_id": identifier})
        task = next((t for t in data["tasks"] if t.get("id") == identifier), None)
        if task is None:
            raise Refused("not_found", "This Rem task no longer exists.")
        summary = self._task_summary(peer, task)
        # The newest run's checks one by one, with each reason. Only on this read:
        # task lists and older runs keep their counts.
        for key in ("active_run", "last_run"):
            if summary[key] is not None:
                summary[key]["criteria"] = _check_details(task[key].get("criteria"))
                summary[key]["review_notes"] = _review_notes(task[key].get("review_notes"))
        runs = [self._run(run) for run in (task.get("recent_runs") or [])[:20]]
        return {
            **summary,
            "tickets": _ticket_index(
                data.get("tickets"),
                _shown_keys([], [{**summary, "runs": runs}]),
            ),
            "prompt": _text(task.get("prompt"), TASK_PROMPT_SHOWN),
            "provider": _text(task.get("provider"), 80),
            "model": _text(task.get("model"), 160),
            "effort": _text(task.get("effort"), 80),
            "criteria": [
                _text(c.get("description"), TASK_CRITERION_SHOWN)
                for c in task.get("acceptance_criteria") or []
            ][:40],
            # The project Edit preselects, by catalog ID; empty without one or for a
            # folder that isn't open on the desktop now.
            "project_id": self._project_id(peer, task.get("project_dir")),
            "runs": runs,
        }

    def _rem_thread(self, identifier: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
        data = data or self._services("rem.thread", {"thread_id": identifier})
        thread = data["thread"]
        metadata = thread.get("metadata") or {}
        # Hidden context must not split a run of thoughts, as on the desktop.
        entries = _thread_entries(
            [
                m
                for m in thread.get("messages") or []
                if m.get("role") in {"user", "assistant"}
                and m.get("kind") not in {"memory", "continuation-context"}
            ],
            getattr(self.rem, "data_dir", None),
        )
        shown = _newest(entries[-120:])
        return {
            "thread_id": identifier,
            "title": _text(metadata.get("title") or "Task thread", 160),
            "running": thread.get("running") is True,
            "earlier": len(entries) - len(shown),
            "messages": shown,
        }

    def _usage(self, data: dict[str, Any] | None = None) -> dict[str, Any]:
        from gofer.core.provider_colors import clean_style

        overview = (data or self._services("usage.overview", {}))["overview"]
        activity = overview.get("activity") or {}
        series = overview.get("series") or {}
        return {
            "days": int(overview.get("days") or 30),
            "observed_at": _text(overview.get("observed_at"), 80),
            "accounts": [
                {
                    "provider": _text(a.get("provider"), 80),
                    # Each Claude Code account is its own row, named by its account.
                    "label": _text(
                        f"{a.get('label') or a.get('provider')} · {a['profile']}"
                        if a.get("profile")
                        else a.get("label") or a.get("provider"),
                        160,
                    ),
                    "status": _text(
                        "needs sign-in" if a.get("needs_sign_in") else a.get("status"), 40
                    ),
                    "reason": _text(a.get("reason"), 600),
                    "observed_at": _text(a.get("observed_at"), 80),
                    # Settings > Usage cards: the account's own name, its sign-in
                    # state and, under Rem's "choose by usage", Rem's next pick.
                    "profile": _text(a.get("profile"), 128),
                    "sign_in_state": _text(a.get("sign_in_state"), 40),
                    # The phone offers Sign in on the card (provider.account.sign_in).
                    "phone_sign_in": bool(a.get("profile") and a.get("phone_sign_in")),
                    **(
                        {"rem_next": {"why": _text(a["rem_next"].get("why"), 300)}}
                        if isinstance(a.get("rem_next"), dict)
                        else {}
                    ),
                    **(
                        {"weekly_burndown": _weekly_burndown(a["weekly_burndown"])}
                        if isinstance(a.get("weekly_burndown"), dict)
                        else {}
                    ),
                    "windows": [
                        {
                            "id": _text(w.get("id"), 80),
                            "label": _text(w.get("label") or w.get("id"), 160),
                            "used_percent": w.get("used_percent")
                            if isinstance(w.get("used_percent"), int | float)
                            else (
                                100 - w["remaining_percent"]
                                if isinstance(w.get("remaining_percent"), int | float)
                                else None
                            ),
                            "resets_at": _text(w.get("resets_at"), 80),
                        }
                        for w in (a.get("windows") or [])[:12]
                    ],
                }
                for a in (overview.get("accounts") or [])[:40]
            ],
            "range": {
                key: (
                    _text(value, 80)
                    if isinstance(value, str)
                    else value
                    if isinstance(value, int)
                    else None
                )
                for key, value in (overview.get("range") or {}).items()
                if key in {"key", "label", "days", "start", "end", "start_date", "end_date"}
            },
            "activity": {
                "calls": int(activity.get("calls") or 0),
                "input_tokens": activity.get("input_tokens"),
                "output_tokens": activity.get("output_tokens"),
                "total_tokens": activity.get("total_tokens"),
                "providers": [
                    {
                        "provider": _text(p.get("provider"), 80),
                        "calls": int(p.get("calls") or 0),
                        "input_tokens": p.get("input_tokens"),
                        "output_tokens": p.get("output_tokens"),
                        "total_tokens": p.get("total_tokens"),
                    }
                    for p in (activity.get("providers") or [])[:40]
                ],
            },
            "series": {
                "bucket": _text(series.get("bucket"), 10),
                "providers": [
                    {
                        "provider": _text(p.get("provider"), 80),
                        "total_tokens": p.get("total_tokens"),
                        "calls": int(p.get("calls") or 0),
                        "style": clean_style(p.get("style")),
                    }
                    for p in (series.get("providers") or [])[:12]
                ],
                # The same tokens per provider account, for the chart's By account view.
                "accounts": [
                    {
                        "key": _text(a.get("key"), 210),
                        "provider": _text(a.get("provider"), 80),
                        "profile": _text(a.get("profile"), 128) or None,
                        "name": _text(a.get("name"), 128),
                        "total_tokens": a.get("total_tokens")
                        if isinstance(a.get("total_tokens"), int)
                        else None,
                        "calls": int(a.get("calls") or 0),
                        "style": clean_style(a.get("style")),
                    }
                    for a in (series.get("accounts") or [])[:40]
                ],
                "buckets": [
                    {
                        "start": _text(b.get("start"), 40),
                        "end": _text(b.get("end"), 40),
                        "calls": int(b.get("calls") or 0),
                        "unknown_calls": int(b.get("unknown_calls") or 0),
                        "total_tokens": int(b.get("total_tokens") or 0),
                        "providers": {
                            _text(name, 80): int(tokens)
                            for name, tokens in list((b.get("providers") or {}).items())[:12]
                            if isinstance(tokens, int)
                        },
                        "accounts": {
                            _text(key, 210): int(tokens)
                            for key, tokens in list((b.get("accounts") or {}).items())[:40]
                            if isinstance(tokens, int)
                        },
                    }
                    for b in (series.get("buckets") or [])[-120:]
                ],
            },
            "api_cost": _api_cost_view(overview.get("api_cost")),
            "verified_work": _verified_work_view(overview.get("verified_work")),
        }

    # Actions ---------------------------------------------------------------

    def _act(self, peer: str, op: str, params: dict[str, Any], request: str) -> Any:
        if op == "browser.open":
            from gofer.devices.phone_browser import BrowserRefused

            try:
                return self.browser.open(params, request)
            except BrowserRefused as exc:
                raise Refused(exc.code, str(exc)) from None
        if op == "files.link":
            return self._file_link(peer, params)
        if op == "files.open":
            return self._file_open(peer, params)
        if op == "rem.attachment":
            return self._rem_attachment(peer, params)
        if op.startswith("rem."):
            return self._rem_action(peer, op, params, request)
        if op.startswith("workflows."):
            return self.workflows.act(peer, op, params, request)
        if op == "posts.decide":
            return self.posts.act(params)
        if op == "computer.control":
            return self.computer.act(params)
        if op == "provider.account.sign_in":
            return self._account_sign_in(params)
        if op == "kanban.participant":
            return self._kanban_participant(peer, params)
        if op == "kanban.ticket":
            return self._kanban_ticket(peer, params, request)
        if op == "selfwork.settings":
            catalog = self.projects(peer)
            # rem_id changes an added Rem's own settings, such as its levels of effort.
            change = {key: value for key, value in params.items() if key != "rem_id"}
            if "project_effort" in change:
                # The phone names Rem's projects by ID; the desktop keeps them by folder.
                change["project_effort"] = {
                    self._project_root(catalog, key): value
                    for key, value in dict(change["project_effort"] or {}).items()
                }
            view = self._self_work_of(params).update_settings(change)
            return self._self_work_view(view, catalog)
        if op == "selfwork.objectives":
            # The user's change to the self-work objectives, as the side pane makes it; a
            # project's own objectives name it by ID, and an edit moves one to the global
            # ones with global true. The answer is the selfwork.read view.
            catalog = self.projects(peer)
            change = {
                key: params[key]
                for key in ("action", "id", "text", "done_when", "expected_revision")
                if key in params
            }
            if params.get("project_id"):
                change["project"] = self._project_root(catalog, params["project_id"])
            elif params.get("global") is True:
                change["project"] = ""
            self_work = self._self_work_of(params)
            if change.get("action") == "ask":
                # Ask Rem: Rem writes three to five objectives for the project in the
                # background; the view's asking shows how it goes.
                if not change.get("project"):
                    raise Refused("invalid", "Choose one of Rem's projects to ask about.")
                self_work.ask_objectives({"project": change["project"]})
            else:
                self_work.change_objectives(change)
            return self._self_work_view(self_work.view(), catalog)
        if op == "computers.set":
            from gofer.core.computers import ComputerError

            try:
                return self._need(self.computers, "Computers").set_max_threads(
                    params.get("computer_id"), params.get("max_threads")
                )
            except ComputerError as exc:
                raise Refused("invalid", str(exc)) from None
        if op == "computers.place":
            from gofer.core.placement_settings import PlacementError

            try:
                return self._need(self.computers, "Computers").set_placement(
                    params.get("consumer"),
                    params.get("strategy"),
                    params.get("computers"),
                    params.get("shared"),
                )
            except PlacementError as exc:
                raise Refused("invalid", str(exc)) from None
        if op == "computers.run_there":
            return self._run_there(peer, params, request)
        if op == "selfwork.window":
            # End now or Cancel on a timed self-work window, as Settings > Rem > Self-work
            # does: the same change POST /api/rem/kanban/window makes. A window that already
            # ended is refused (conflict) with its reason.
            change = {key: params[key] for key in ("action", "window_id") if key in params}
            if change.get("action") != "cancel":
                raise Refused("invalid", "Choose cancel.")
            return self._self_work_view(
                self._self_work_of(params).change_window(change), self.projects(peer)
            )
        if op == "selfwork.report.seen":
            return self._self_work_view(
                self._need(self.rem, "Rem").self_work.mark_seen(params.get("updated_at")),
                self.projects(peer),
            )
        if op == "selfwork.stop":
            # When self-work stops; a desktop whose selfwork.read view has "stop" takes it.
            return self._self_work_view(
                self._need(self.rem, "Rem").self_work.change_stop(dict(params)),
                self.projects(peer),
            )
        if op == "settings.update":
            return self._update_settings(params, request)
        raise Refused("invalid", "Unknown desktop action.")

    def _rem_action(self, peer: str, op: str, params: dict[str, Any], request: str) -> Any:
        if op == "rem.tidy":
            return self._tidy(peer, params, request)
        rem = self._need(self.rem, "Rem")
        if op == "rem.typing":
            # Keys pressed or dictation listening in Rem's message box on the phone. Rem
            # waits to read unread messages until the user goes quiet (rem_unread).
            return rem.note_typing(dictating=params.get("dictating") is True)
        if op == "rem.message":
            self.db.execute(
                "INSERT OR IGNORE INTO device_rem_requests VALUES (?,?)", (peer, request)
            )
            message: dict[str, Any] = {
                "request_id": request,
                "body": _text(params.get("body"), 20000),
            }
            refers_to = params.get("refers_to")
            if refers_to is not None:
                # The chat message this one replies to; the desktop looks it up itself.
                if not isinstance(refers_to, str) or not 0 < len(refers_to) <= 128:
                    raise Refused("invalid", "Reply to a message from this chat.")
                message["refers_to"] = refers_to
            replaces = params.get("replaces")
            if replaces is not None:
                # The user's message sent again edited: one Rem hasn't read, which the edit
                # takes the place of, or the one whose reply they cancelled while it is still
                # the last (replace_cancelled_request). A missing original is refused.
                if not isinstance(replaces, str) or not 0 < len(replaces) <= 128:
                    raise Refused("invalid", "Edit a message from this chat.")
                message["replaces"] = replaces
            source = params.get("attachments_from")
            if source is not None and (not isinstance(source, str) or not 0 < len(source) <= 128):
                raise Refused("invalid", "Edit a message from this chat.")
            if params.get("screen") is not None:
                # Text from the phone's screen for this reply only (rem_screen); never stored.
                from gofer.ui.rem_screen import clean_screen

                try:
                    message["screen"] = clean_screen(params["screen"])
                except ValueError as exc:
                    raise Refused("invalid", str(exc)) from None
            identifiers = params.get("attachment_ids") or []
            if (
                not isinstance(identifiers, list)
                or len(identifiers) > REM_FILES
                or len(set(map(str, identifiers))) != len(identifiers)
            ):
                raise Refused("invalid", f"Attach at most {REM_FILES} different files.")
            # A resent request Rem already holds, answered or still waiting, isn't stored twice.
            sent = rem.store.find_message(request, waiting=True) is not None
            # Files of the user's own earlier message, put back in the phone's message box
            # with Edit, are the desktop's stored copies; the phone gave its own copies up.
            kept = self._kept_attachments(rem, source) if source and not sent else {}
            uploaded: list[dict[str, Any]] = []
            if identifiers and not sent:
                uploaded = self._rem_attachments(
                    peer, rem, [i for i in identifiers if str(i) not in kept]
                )
                fresh = iter(uploaded)
                message["attachments"] = [
                    dict(kept[str(i)]) if str(i) in kept else next(fresh) for i in identifiers
                ]
            try:
                if not sent:
                    turn = self.app.live.phone_turn(peer, request)
                    if turn and not (
                        identifiers or source or refers_to or replaces or "screen" in message
                    ):
                        rem.submit_message(message, source="phone", phone_turn=turn)
                    else:
                        rem.submit_message(message, source="phone")
            except Exception:
                # Only this message's new copies: kept files still belong to the earlier one.
                self._discard(rem, uploaded)
                raise
            # The desktop keeps its own copy; free the phone channel's quota.
            for identifier in identifiers:
                self.app.files.cancel(peer, self.files_thread(peer), str(identifier))
            return self._rem_home(peer)
        if op == "rem.read_now":
            # Read now beside "Waiting for more messages": Rem reads every unread message at
            # once, together. While Rem replies nothing changes. The answer is the chat now.
            rem.read_now()
            return self._rem_home(peer)
        if op == "rem.take_back":
            # Take back under a message Rem hasn't read: it leaves the waiting list and the
            # phone puts it back in its message box. Refused once Rem has read it.
            identity = params.get("message_id")
            if not isinstance(identity, str) or not 0 < len(identity) <= 128:
                raise Refused("invalid", "Take back a message from this chat.")
            rem.take_back(identity)
            return self._rem_home(peer)
        if op == "rem.computer_continue":
            # Continue under Rem's line about RT Computer Use's goal: the same goal goes on
            # where it stopped. Refused, with the reason, when it can't.
            identity = params.get("message_id")
            if not isinstance(identity, str) or not 0 < len(identity) <= 128:
                raise Refused("invalid", "Choose a message from this chat.")
            try:
                rem.continue_computer(identity)
            except KeyError:
                raise Refused("not_found", "That message is no longer in Rem's chat.") from None
            except ValueError as exc:
                raise Refused("conflict", str(exc)[:300]) from None
            return self._rem_home(peer)
        if op == "rem.send_to":
            # Send to… under the user's message: the Rem they chose answers it instead.
            # The answer is the chat now.
            identity = params.get("message_id")
            if not isinstance(identity, str) or not 0 < len(identity) <= 128:
                raise Refused("invalid", "Send a message from this chat.")
            try:
                rem.send_to(identity, {"rem_id": params.get("rem_id")})
            except KeyError:
                raise Refused("not_found", "That message is no longer in Rem's chat.") from None
            return self._rem_home(peer)
        if op == "rem.conversation_threads.read":
            rem.store.mark_conversation_threads_read(params.get("reads"))
            return self._rem_home(peer)
        if op == "rem.conversation_thread":
            # The Conversations pane: pin, rename or mark read one conversation thread,
            # named by its first message. The answer is the chat now.
            root = params.get("root_id")
            if not isinstance(root, str) or not 0 < len(root) <= 128:
                raise Refused("invalid", "Name a conversation thread from this chat.")
            change = {
                k: params[k]
                for k in ("pinned", "title", "expected_title", "read", "read_seq")
                if k in params
            }
            try:
                rem.store.change_conversation_thread(root, change)
            except KeyError:
                raise Refused(
                    "not_found", "That conversation thread is no longer in Rem's chat."
                ) from None
            return self._rem_home(peer)
        if op == "rem.reply.cancel":
            # Cancel beside Rem's progress line. A reply that finished or started acting
            # meanwhile is left alone; the answer is the chat as it is now either way.
            # rem_id names an added Rem whose own reply to cancel; none is Rem's.
            cancel: dict[str, Any] = {"message_id": _text(params.get("message_id"), 128) or None}
            if params.get("rem_id"):
                cancel["rem_id"] = _text(params.get("rem_id"), 64)
            rem.cancel_reply(cancel)
            return self._rem_home(peer)
        if op == "rem.rems.change":
            return self._rems_change(peer, params)
        if op == "rem.instruct":
            thread = _text(params.get("thread_id"), 128)
            rem.instruct(thread, {"request_id": request, "body": _text(params.get("body"), 20000)})
            return self._rem_thread(thread)
        if op.startswith("rem.memory."):
            return self._rem_memory_action(rem, op, params)
        if op == "rem.decision.change":
            return self._rem_decision_change(rem, params)
        if op == "rem.task.create":
            fields: dict[str, Any] = {
                key: params[key]
                for key in ("title", "type", "prompt", "schedule", "execution_mode")
                if key in params
            }
            if params.get("project_id"):
                fields["project_dir"] = self._task_project(peer, params["project_id"])
            if "criteria" in params:
                fields["acceptance_criteria"] = _task_criteria(params["criteria"], [])
            rem.create_task({"request_id": request, **fields})
            return self._rem_home(peer)
        task = _text(params.get("task_id"), 128)
        if op == "rem.task.edit":
            return self._rem_task_edit(peer, rem, task, params, request)
        if op in {"rem.task.run", "rem.task.pause", "rem.task.delete"}:
            body: dict[str, Any] = {"request_id": request}
            if op == "rem.task.pause":
                body["cancel_current"] = params.get("cancel_current") is True
            rem.edit_task(task, body, op.rsplit(".", 1)[1])
            return self._rem_home(peer)
        if op == "rem.task.resume":
            revision = params.get("expected_revision")
            if not isinstance(revision, int):
                raise Refused("invalid", "Refresh Rem before resuming this task.")
            rem.edit_task(
                task,
                {"request_id": request, "expected_revision": revision, "enabled": True},
                "edit",
            )
            return self._rem_home(peer)
        if op in {"rem.run.cancel", "rem.run.acknowledge"}:
            rem.store.mutate_run(
                _text(params.get("run_id"), 128), {"request_id": request}, op.rsplit(".", 1)[1]
            )
            return self._rem_home(peer)
        if op == "rem.run.acknowledge_all":
            # Dismiss all: the task updates the phone showed, in one request. Runs still
            # waiting for the user's answer and held tasks stay.
            shown = params.get("run_ids")
            body = {"request_id": request}
            if isinstance(shown, list):
                body["run_ids"] = [_text(item, 128) for item in shown[:1000] if item]
            rem.store.dismiss_updates(body)
            return self._rem_home(peer)
        if op in {"rem.run.pause", "rem.run.resume"}:
            # Pausing keeps the run, its thread and worktree; resuming continues that thread.
            run_id = _text(params.get("run_id"), 128)
            if op == "rem.run.pause":
                rem.pause_run(run_id, {"request_id": request})
            else:
                rem.resume_run(run_id, {"request_id": request})
            return self._rem_home(peer)
        if op == "rem.run.retry_review":
            # The same desktop control as the chat's "retry the review"; it refuses runs
            # without an interrupted review or whose task changed since.
            rem.retry_review(_text(params.get("run_id"), 128), {"request_id": request})
            return self._rem_home(peer)
        if op == "rem.run.wake":
            # Wake now: a sleeping worker resumes in its thread without waiting out its time.
            rem.wake_run(_text(params.get("run_id"), 128), {"request_id": request})
            return self._rem_home(peer)
        raise Refused("invalid", "Unknown Rem action.")

    def _task_project(self, peer: str, project_id: Any) -> str:
        """The folder of the catalog project a phone names for a task; never a phone path."""
        known = self.projects(peer).get(str(project_id))
        if known is None:
            raise Refused("invalid", "That project is no longer open on desktop.")
        return known["root"]

    def _project_id(self, peer: str, folder: Any) -> str:
        if not folder:
            return ""
        return next((key for key, row in self.projects(peer).items() if row["root"] == folder), "")

    def _rem_task_edit(
        self, peer: str, rem: Any, identity: str, params: dict[str, Any], request: str
    ) -> dict[str, Any]:
        """Edit on a task's page: the fields the phone changed, saved as the desktop's Save does.

        It is the same rem.edit_task call as PATCH /api/rem/tasks/{id}. A task that changed
        since the phone read it is refused, and the answer to the phone's next read is its
        newest version. The answer is the task's page.
        """
        from gofer.ui.rem_home_models import RemConflict

        revision = params.get("expected_revision")
        if not isinstance(revision, int) or isinstance(revision, bool):
            raise Refused("invalid", "Refresh Rem before editing this task.")
        try:
            stored = rem.store.task_detail(identity, summary=True)
        except KeyError:
            raise Refused("not_found", "This Rem task no longer exists.") from None
        if stored.get("revision") != revision:
            raise Refused("conflict", TASK_CHANGED)
        body: dict[str, Any] = {"request_id": request, "expected_revision": revision}
        body.update({k: params[k] for k in ("title", "type", "schedule", "rem_id") if k in params})
        prompt = params.get("prompt")
        # The page shows a long prompt cut short; sent back unchanged, it keeps the rest.
        if "prompt" in params and prompt != _text(stored.get("prompt"), TASK_PROMPT_SHOWN):
            body["prompt"] = prompt
        if "project_id" in params:
            chosen = params["project_id"]
            body["project_dir"] = self._task_project(peer, chosen) if chosen else None
        if "criteria" in params:
            body["acceptance_criteria"] = _task_criteria(
                params["criteria"], stored.get("acceptance_criteria") or []
            )
        try:
            rem.edit_task(identity, body, "edit")
        except RemConflict:
            raise Refused("conflict", TASK_CHANGED) from None
        return self._rem_task(peer, identity)

    @staticmethod
    def _voice_tidy_on() -> bool:
        from gofer.core.provider_preferences import voice_tidy_preference

        return voice_tidy_preference().get("enabled") is True

    def _tidy(self, peer: str, params: dict[str, Any], request: str) -> dict[str, Any]:
        """Start tidying a dictation; the answer follows as a second result.

        The provider call takes seconds and runs off the device lock and the
        connection's loop. Every outcome answers, so the phone never waits on
        a request the desktop forgot.
        """
        rem = self._need(self.rem, "Rem")
        heard = params.get("text")
        if not isinstance(heard, str) or not heard.strip():
            raise Refused("invalid", "Nothing was heard to tidy.")
        if len(heard) > 4000:
            raise Refused("invalid", "This message is too long to tidy.")
        if not self._voice_tidy_on():
            return {"text": heard, "tidied": False, "reason": "Tidying is off on your desktop."}
        source = {"request_id": request, "thread_id": None}
        self.tidy_started(peer, source, heard, rem)
        return {"pending": True}

    def tidy_started(self, peer: str, source: dict[str, Any], heard: str, rem: Any) -> None:
        import threading

        from gofer.ui import voice_tidy

        data_dir = Path(getattr(rem, "data_dir", None) or Path.home())

        def work() -> None:
            try:
                result = voice_tidy.tidy_for_chat(heard, rem, data_dir)
            except Exception as exc:  # noqa: BLE001 - the phone still gets its words back
                logger.warning("Phone voice tidy failed: %s", type(exc).__name__)
                result = {"text": heard, "tidied": False, "reason": "Tidying failed."}
            self.tidy_finished(peer, source, result)

        threading.Thread(target=work, name="phone-voice-tidy", daemon=True).start()

    def tidy_finished(self, peer: str, source: dict[str, Any], result: dict[str, Any]) -> None:
        try:
            with self.app.registry.transaction():
                self.app._trusted(peer)
                if not self.allowed(peer):
                    return
                self._answer(peer, source, "rem.tidy", result)
        except Exception as exc:  # noqa: BLE001 - a revoked or full phone just misses it
            logger.warning("Phone voice tidy answer not sent: %s", type(exc).__name__)

    def _rem_memories(
        self, data: dict[str, Any] | None = None, cursor: Any = None
    ) -> dict[str, Any]:
        """Page the newest-first listing without splitting a memory across results."""
        from gofer.ui.rem_self_work_windows import default_zone

        listed = (data or self._services("rem.memories", {}))["memories"]
        source = [item for item in listed.get("memories") or [] if isinstance(item, dict)]
        total = len(source)
        # Include later edits in the first page's digest too. Never splice two
        # versions of the list together if it changes while the phone is paging.
        versions = [
            (item["id"], item["revision"], item.get("ended"), item.get("project_name"))
            for item in source
        ]
        version = hashlib.sha256(_result_json(versions).encode()).hexdigest()[:32]
        start = 0
        if cursor is not None:
            match = re.fullmatch(r"([1-9][0-9]{0,9}):([a-f0-9]{32})", str(cursor))
            if not match:
                raise Refused("invalid", "Invalid memory cursor.")
            start = int(match[1])
            if match[2] != version or start >= total:
                raise Refused("conflict", "Saved memories changed. Try again.")

        memories: list[dict[str, Any]] = []
        page: dict[str, Any] = {
            "mode": _text(listed.get("mode") or "on", 20),
            "timezone": default_zone(),
            "memories": memories,
            "total": total,
        }
        # Reserve the longest possible cursor and the digest added by _answer.
        envelope = {**page, "next_cursor": f"{total}:{version}", "digest": "0" * 32}
        remaining = CHUNK * MAX_PARTS - len(_result_json(envelope))
        for item in source[start : start + 500]:
            entry = {
                "id": _text(item.get("id"), 64),
                "text": _text(item.get("text"), 2000),
                "revision": item["revision"],
                "created_at": _text(item.get("created_at"), 80),
                "edited_at": _text(item.get("edited_at"), 80),
                "added_by_user": item.get("added_by") == "user",
                # The project a memory belongs to, by name; empty for every project.
                "project": _text(item.get("project_name") if item.get("project") else "", 200),
                # When it stops applying, and whether that has passed (kept, not sent).
                "until": _text(item.get("until"), 80),
                "ended": item.get("ended") is True,
            }
            remaining -= len(_result_json(entry)) + bool(memories)  # comma between entries
            if remaining < 0:
                if not memories:
                    raise Refused("invalid", "This memory is too large to send.")
                break
            memories.append(entry)
        end = start + len(memories)
        if end < total:
            page["next_cursor"] = f"{end}:{version}"
        return page

    def _rem_memory_action(self, rem: Any, op: str, params: dict[str, Any]) -> dict[str, Any]:
        """The phone changes memories the same way the desktop panel does.

        Repeating an action is harmless: adding the same words, forgetting
        twice or undoing twice changes nothing.
        """
        identity = _text(params.get("memory_id"), 64)
        expected = (
            {"expected_revision": params["expected_revision"]}
            if "expected_revision" in params
            else {}
        )
        if op == "rem.memory.add":
            rem.add_memory({"text": _text(params.get("text"), 2000)})
        elif op == "rem.memory.edit" and "until" in params:
            # A day sets the memory's end date; null (Keep) removes it so it applies again.
            rem.edit_memory(identity, {**expected, "until": _text(params["until"], 80) or None})
        elif op == "rem.memory.edit":
            rem.edit_memory(identity, {**expected, "text": _text(params.get("text"), 2000)})
        elif op == "rem.memory.forget":
            try:
                rem.forget_memory(identity, expected)
            except KeyError:
                pass  # Already forgotten, perhaps by this same request's first delivery.
        elif op == "rem.memory.mode":
            rem.memory_mode({"mode": _text(params.get("mode"), 20)})
        elif op == "rem.memory.undo":
            rem.undo_memory(_text(params.get("message_id"), 128))
        else:
            raise Refused("invalid", "Unknown Rem memory action.")
        return self._rem_memories()

    def _rem_decisions(self, data: dict[str, Any] | None = None) -> dict[str, Any]:
        """Rem's decisions as the phone's Decisions screen shows them.

        Waiting first, then those in force, then closed ones, as the desktop lists them.
        Projects go by name. When the list is too long for one answer, the oldest closed
        entries are left out and counted in ``more``.
        """
        listed = (data or self._services("rem.decisions", {}))["decisions"]
        items: list[dict[str, Any]] = []
        used = 0
        source = [item for item in listed.get("items") or [] if isinstance(item, dict)]
        for item in source:
            entry = _decision_item(item)
            size = len(json.dumps(entry, separators=(",", ":"), ensure_ascii=True))
            if used + size > DECISIONS_BUDGET:
                break
            items.append(entry)
            used += size
        return {
            # Sent back as expected_revision, so a change made elsewhere since is refused.
            "revision": int(listed.get("revision") or 0),
            "waiting": _count(listed.get("waiting")),
            "provisional": _count(listed.get("provisional")),
            "confirmed": _count(listed.get("confirmed")),
            # Requests with no card yet, shown as "N more queued" under Waiting.
            "queued": _count(listed.get("queued")),
            "decisions": items,
            "more": len(source) - len(items),
            # Changes the user asked for in chat, still waiting for OK or Cancel.
            "edits": _decision_edits(listed.get("edits")),
            # Plan with me: the plans whose questions are grouped under their title.
            "plans": _decision_plans(listed.get("plans")),
        }

    def _rem_decision_change(self, rem: Any, params: dict[str, Any]) -> dict[str, Any]:
        """The user's change to one decision from the phone, as in the desktop's panel.

        Use this, Change, Edit, Replace with…, Turn down, Ask again or Forget, on ``id``.
        Edit and Replace with… may carry a decision record's parts (context, options,
        consequences, check, and the applies_to, forbids and signals lists) and a note.
        The phone sends the revision it showed; a decision that changed since is refused
        as a conflict.
        Scan looks for answers again in the project of decision ``id`` (the phone names no
        folder); what it finds goes through the store like any request, so it never
        changes a decision. Adding a decision stays on the desktop and the CLI, which name
        projects by folder.
        """
        from gofer.ui.rem_decisions import DecisionRefused

        action = params.get("action")
        if action not in DECISION_ACTIONS:
            raise Refused(
                "invalid",
                "Choose use, change, edit, replace, reject, reopen, forget, retire, scan, "
                "confirm_edit or cancel_edit.",
            )
        identity = params.get("id")
        if not isinstance(identity, str) or not 0 < len(identity) <= 64:
            raise Refused("invalid", "Choose a decision.")
        if action in DECISION_EDIT_ACTIONS:
            # OK or Cancel on the card under Rem's reply. The desktop applies the change only
            # while the decision is as the card showed it, so no revision is compared.
            try:
                changed = rem.change_decisions({"action": action, "id": identity})
            except DecisionRefused as exc:
                code = exc.code if exc.code in {"not_found", "conflict"} else "invalid"
                raise Refused(code, str(exc)[:1000]) from None
            return self._rem_decisions({"decisions": changed})
        payload: dict[str, Any] = {"action": action, "id": identity}
        revision = params.get("expected_revision")
        if revision is not None:
            if type(revision) is not int or revision < 0:
                raise Refused("invalid", "Refresh Rem's decisions first.")
            payload["expected_revision"] = revision
        texts = {"answer": 1000, "question": 500, "why": 300, "reason": 300, "note": 300}
        if action in {"edit", "replace"}:
            # Edit and Replace with… may also rewrite a decision record's parts.
            texts.update(DECISION_RECORD_TEXT)
            for key in DECISION_RECORD_LISTS:
                if key not in params:
                    continue
                listed = params[key]
                if not isinstance(listed, list) or not all(isinstance(v, str) for v in listed):
                    raise Refused("invalid", f"The {key} must be a list of text.")
                if len(listed) > DECISION_RECORD_ITEMS or any(
                    len(v) > DECISION_RECORD_ITEM for v in listed
                ):
                    raise Refused(
                        "invalid",
                        f"Keep {key} to {DECISION_RECORD_ITEMS} entries of at most "
                        f"{DECISION_RECORD_ITEM} characters.",
                    )
                payload[key] = list(listed)
        for key, limit in texts.items():
            if key in params:
                if not isinstance(params[key], str):
                    raise Refused("invalid", f"The {key} must be text.")
                payload[key] = params[key][:limit]
        try:
            if action == "scan":
                if revision is not None and revision != rem.decisions()["revision"]:
                    raise DecisionRefused("conflict", DECISION_CHANGED)
                changed = rem.scan_decisions({"id": identity})
            else:
                changed = rem.change_decisions(payload)
        except DecisionRefused as exc:
            if exc.code == "conflict":
                raise Refused("conflict", DECISION_CHANGED) from None
            code = exc.code if exc.code in {"not_found", "unauthorized"} else "invalid"
            raise Refused(code, str(exc)[:1000]) from None
        return self._rem_decisions({"decisions": changed})

    def _attachment_target(self, peer: str, params: dict[str, Any]) -> FileTarget:
        """One file attached to the user's message in Rem's chat.

        The phone names the message and the attachment, never a path. The file is read
        from Rem's chat attachment folder, where the desktop window and every phone's
        uploads are stored, through the same scoped open as any other phone file.
        """
        from gofer.ui.chat_media import attachment_thread_dir
        from gofer.ui.rem_home import REM_ATTACHMENT_THREAD

        message_id = params.get("message_id")
        identifier = params.get("file_id")
        if (
            not isinstance(message_id, str)
            or not 0 < len(message_id) <= 200
            or not isinstance(identifier, str)
            or not 0 < len(identifier) <= 128
        ):
            raise Refused("invalid", "This file can't be opened from the phone.")
        rem = self._need(self.rem, "Rem")
        # The one message, by ID, stored or still waiting; the chat itself isn't read.
        message = rem.store.find_message(message_id, waiting=True)
        if message is None or message.get("role") != "user":
            raise Refused("not_found", "This message is no longer in Rem's chat.")
        attachment = next(
            (
                a
                for a in message.get("attachments") or []
                if isinstance(a, dict) and str(a.get("id") or "") == identifier
            ),
            None,
        )
        storage = attachment.get("storageName") if attachment else None
        if (
            attachment is None
            or not isinstance(storage, str)
            or storage in {"", ".", ".."}
            or Path(storage).name != storage
        ):
            raise Refused("not_found", "This file is no longer in Rem's chat.")
        folder = attachment_thread_dir(Path(rem.data_dir).resolve(), REM_ATTACHMENT_THREAD)
        path = folder / storage
        if not path.is_file():
            raise Refused("not_found", "This file is no longer on the desktop.")
        # The stored name has a unique prefix; the phone gets the name it was attached with.
        name = _text(attachment.get("name"), 160)
        return FileTarget(folder, path, name=name if _phone_name(name) else None)

    def _rem_attachment(self, peer: str, params: dict[str, Any]) -> dict[str, Any]:
        """Offer one of the user's attachments to a phone that takes file events."""
        target = self._attachment_target(peer, params)
        _event_sized(target.path)
        thread = self.files_thread(peer)
        try:
            offer: dict[str, Any] = self.app.files.snapshot(
                peer, thread, target.root, target.path, name=target.name
            )
        except PairingError as exc:
            if str(exc) == "scoped_file_unavailable":
                raise Refused("not_found", "This file is no longer on the desktop.") from None
            raise _snapshot_refused(exc) from None
        self.app._emit(peer, {"thread_id": thread, "request_id": str(uuid4())}, "file.offer", offer)
        return {"file_id": offer["file_id"], "name": offer["name"], "size": offer["size"]}

    @staticmethod
    def _kept_attachments(rem: Any, source: str) -> dict[str, dict[str, Any]]:
        """The stored files of the user's message ``source``, by ID; none for any other message.

        The user may have edited or taken back ``source`` before Rem read it.
        """
        earlier = rem.store.find_message(source, waiting=True)
        if earlier is None:
            attachments = rem.unread_attachments(source)
        elif earlier.get("role") == "user":
            attachments = earlier.get("attachments") or []
        else:
            return {}
        return {
            str(a["id"]): a
            for a in attachments
            if isinstance(a, dict) and isinstance(a.get("id"), str) and a.get("storageName")
        }

    def _rem_attachments(self, peer: str, rem: Any, identifiers: list[Any]) -> list[dict[str, Any]]:
        """Copy files the phone uploaded on its channel into Rem's chat attachments."""
        from gofer.ui.chat_media import store_chat_attachments
        from gofer.ui.rem_home import REM_ATTACHMENT_THREAD

        thread = self.files_thread(peer)
        saved: list[dict[str, Any]] = []
        try:
            for identifier in identifiers:
                try:
                    offer, data = self.app.files.content(peer, thread, str(identifier))
                except PairingError:
                    raise Refused(
                        "invalid", "An attachment is no longer on the desktop. Attach it again."
                    ) from None
                mime = mimetypes.guess_type(offer["name"])[0] or offer["mime"]
                stored = store_chat_attachments(
                    {
                        "threadId": REM_ATTACHMENT_THREAD,
                        "files": [
                            {
                                "name": offer["name"],
                                "type": mime,
                                "data": base64.b64encode(data).decode("ascii"),
                            }
                        ],
                    },
                    rem.data_dir,
                )["attachments"][0]
                # The phone's file ID lets it match the message's files to its own.
                saved.append({**stored, "id": str(identifier)})
        except Exception:
            self._discard(rem, saved)
            raise
        return saved

    @staticmethod
    def _discard(rem: Any, attachments: list[dict[str, Any]]) -> None:
        from gofer.ui.chat_media import attachment_thread_dir
        from gofer.ui.rem_home import REM_ATTACHMENT_THREAD
        from gofer.utils.atomic_output import unlink_without_links

        folder = attachment_thread_dir(Path(rem.data_dir).resolve(), REM_ATTACHMENT_THREAD)
        for attachment in attachments:
            try:
                unlink_without_links(folder / attachment["storageName"])
            except OSError:
                pass

    @staticmethod
    def _kanban_board(board: dict[str, Any], catalog: dict[str, dict[str, str]]) -> dict[str, Any]:
        """The global board for a phone: project IDs instead of folder paths."""
        known = DesktopControl._known_roots(catalog)

        def ids(roots: list[str]) -> list[str]:
            return [known[root] for root in roots if root in known]

        return {
            **board,
            "tickets": [DesktopControl._phone_ticket(ticket, known) for ticket in board["tickets"]],
            "participants": [
                {
                    **participant,
                    "projects": ids(participant["projects"]),
                    "assignable": ids(participant["assignable"]),
                    "unavailable": ids(participant["unavailable"]),
                    "hidden_projects": sum(r not in known for r in participant["projects"]),
                }
                for participant in board["participants"]
            ],
            "projects": [
                {
                    "project_id": known[project["root"]],
                    "name": project["name"],
                    "available": project["available"],
                }
                for project in board["projects"]
                if project["root"] in known
            ],
        }

    @staticmethod
    def _known_roots(catalog: dict[str, dict[str, str]]) -> dict[str, str]:
        """Each project folder the phone's catalog has, to its catalog ID."""
        return {project["root"]: key for key, project in catalog.items()}

    @staticmethod
    def _phone_ticket(ticket: dict[str, Any], known: dict[str, str]) -> dict[str, Any]:
        """A board ticket for a phone: its project's catalog ID, never its folder."""
        return {
            **{k: v for k, v in ticket.items() if k != "project_dir"},
            "priority": "urgent" if ticket["priority"] == "critical" else ticket["priority"],
            "project_id": known.get(ticket.get("project_dir") or "", ""),
        }

    @staticmethod
    def _project_root(catalog: dict[str, dict[str, str]], project_id: Any) -> str:
        known = catalog.get(str(project_id or ""))
        if known is None:
            raise Refused("invalid", "That project is no longer open on desktop.")
        return known["root"]

    @staticmethod
    def _self_work_view(view: dict[str, Any], catalog: dict[str, dict[str, str]]) -> dict[str, Any]:
        """Self-work's view for a phone: Rem's projects by catalog ID, never a folder path.

        A project the phone's catalog doesn't have is left out of the levels of effort and
        the per-project objectives.
        """
        known = {project["root"]: key for key, project in catalog.items()}

        def item(entry: dict[str, Any]) -> dict[str, Any]:
            out = {k: v for k, v in entry.items() if k != "project"}
            if entry.get("project"):
                out["project_id"] = known.get(str(entry["project"]), "")
            return out

        result = dict(view)
        settings = view.get("settings")
        if isinstance(settings, dict) and isinstance(settings.get("project_effort"), dict):
            result["settings"] = {
                **settings,
                "project_effort": {
                    known[root]: value
                    for root, value in settings["project_effort"].items()
                    if root in known
                },
            }
        if isinstance(view.get("projects"), list):
            result["projects"] = [
                {**{k: v for k, v in row.items() if k != "root"}, "project_id": known[row["root"]]}
                for row in view["projects"]
                if row.get("root") in known
            ]
        objectives = view.get("objectives")
        if isinstance(objectives, dict):
            listed = {**objectives}
            for key in ("items", "prompt"):
                if isinstance(objectives.get(key), list):
                    listed[key] = [item(i) for i in objectives[key] if isinstance(i, dict)]
            if isinstance(objectives.get("projects"), dict):
                listed["projects"] = {
                    known[root]: {**scope, "items": [item(i) for i in scope.get("items") or []]}
                    for root, scope in objectives["projects"].items()
                    if root in known and isinstance(scope, dict)
                }
            # An edit here may move an objective (project_id, or global true); an older
            # desktop leaves this out and keeps each objective where it is.
            listed["movable"] = True
            # Each project's latest Ask Rem by project ID; askable says this desktop takes
            # the ask action, which an older one refuses.
            if isinstance(objectives.get("asking"), dict):
                listed["asking"] = {
                    known[root]: ask
                    for root, ask in objectives["asking"].items()
                    if root in known and isinstance(ask, dict)
                }
            listed["askable"] = True
            result["objectives"] = listed
        if isinstance(view.get("schedule"), dict):
            # This desktop takes selfwork.window, so the phone offers End now and Cancel on
            # its windows; an older one leaves this out and the phone shows them read-only.
            result["schedule"] = {**view["schedule"], "cancellable": True}
        return result

    @classmethod
    def _kanban_timeline(
        cls, timeline: dict[str, Any], catalog: dict[str, dict[str, str]]
    ) -> dict[str, Any]:
        """One ticket and its timeline for a phone, small enough for one reply.

        The newest entries come first to go when the reply would be too long; how many
        were left out is counted in ``earlier``.
        """
        ticket = cls._kanban_board(
            {"tickets": [timeline["ticket"]], "participants": [], "projects": []}, catalog
        )["tickets"][0]
        comments = list(timeline["comments"])
        earlier = int(timeline.get("earlier") or 0)
        budget = 400_000
        kept: list[dict[str, Any]] = []
        for entry in reversed(comments):
            budget -= len(json.dumps(entry))
            if budget < 0:
                break
            kept.append(entry)
        earlier += len(comments) - len(kept)
        # Its Evidence tiles: what a tile shows and the ID and link that open it. Older
        # phones ignore the field; one with no list came from an older desktop.
        files = [
            {
                "id": _text(item.get("id"), 40),
                "name": _text(item.get("name"), 160),
                "size": max(0, int(item.get("size") or 0)),
                "href": item["href"],
                "at": _text(item.get("at"), 40),
                "author": _text(item.get("author"), 120),
                "missing": bool(item.get("missing")),
            }
            for item in timeline.get("evidence_files") or []
            if isinstance(item.get("href"), str) and 0 < len(item["href"]) <= LINK_LIMIT
        ][:PHONE_EVIDENCE_FILES]
        return {
            "ticket": ticket,
            "comments": list(reversed(kept)),
            "earlier": earlier,
            "can_comment": bool(timeline.get("can_comment")),
            "evidence_files": files,
        }

    def _shown_fallbacks(self) -> list[dict[str, Any]]:
        """Each Rem's fallback or stopped self-work (rem_provider_fallbacks' ``shown``).

        A stop also carries the revision of that Rem's self-work settings, which the
        phone's Try again now sends back with start_now, as the desktop's button does.
        """
        from gofer.ui.rem_kanban import stored_settings

        rem = self._need(self.rem, "Rem")
        fallbacks = getattr(rem, "fallbacks", None)
        items: list[dict[str, Any]] = fallbacks.shown() if fallbacks is not None else []
        for item in items:
            if item.get("kind") != "stopped":
                continue
            try:
                self_work = rem.self_work_for(str(item.get("rem_id") or ""))
            except ValueError:
                continue
            with self_work.store.read() as db:
                item["self_work_revision"] = int(stored_settings(db, self_work.store)["revision"])
        return items

    def _self_work_of(self, params: dict[str, Any]) -> Any:
        """The self-work ``rem_id`` names: an added Rem's own, or Rem's without one."""
        rem = self._need(self.rem, "Rem")
        identity = _text(params.get("rem_id"), 64)
        if not identity:
            return rem.self_work
        try:
            return rem.self_work_for(identity)
        except ValueError:
            raise Refused("invalid", "That Rem was removed on the desktop.") from None

    def _rems_change(self, peer: str, params: dict[str, Any]) -> dict[str, Any]:
        """Add, change or remove a Rem from a phone, as the user; projects by catalog ID.

        A Rem's projects this phone can't see are kept when it changes the list.
        """
        rem = self._need(self.rem, "Rem")
        catalog = self.projects(peer)
        action = _text(params.get("action"), 10)
        if action not in {"add", "edit", "remove"}:
            raise Refused("invalid", "Add, change or remove a Rem.")
        identity = _text(params.get("rem_id"), 64) or None
        if action != "add" and not identity:
            raise Refused("invalid", "Choose a Rem.")
        payload: dict[str, Any] = {
            key: params[key]
            for key in (
                "name",
                # The name Add a Rem showed in a blank Name box (rems.py).
                "suggested_name",
                "picture",
                "picture_parts",
                "colour_only_picture",
                "instructions",
                "max_threads",
                "enabled",
                "auto_pull_backlog",
                "auto_approve_proposals",
                "retry_blocked",
                # Turning auto-approval on needs it, as in Settings › Rem (rems.py).
                "confirm_auto_approve",
                "config",
                # The Rem's ordered fallback providers, checked by rems.py as on the
                # desktop, and Stop using fallback model (true, with action edit).
                "fallback_providers",
                "stop_fallback",
                "revision",
            )
            if key in params
        }
        if "projects" in params:
            wanted = params.get("projects")
            if not isinstance(wanted, list) or not all(isinstance(p, str) for p in wanted):
                raise Refused("invalid", "Choose projects.")
            if any(p not in catalog for p in wanted):
                raise Refused("invalid", "That project is no longer open on desktop.")
            visible = {project["root"] for project in catalog.values()}
            current: dict[str, Any] = next(
                (r for r in rem.rems_listing()["rems"] if r["id"] == identity), {"projects": []}
            )
            payload["projects"] = [
                *(catalog[p]["root"] for p in wanted),
                *(r for r in current["projects"] if r not in visible),
            ]
        try:
            listing = rem.change_rems(action, payload, identity)
        except ValueError as exc:
            raise Refused(
                "invalid", str(exc)[:1000] or "The desktop couldn't change that Rem."
            ) from None
        return _rems_listing(listing, catalog)

    def _kanban_participant(self, peer: str, params: dict[str, Any]) -> dict[str, Any]:
        """Set a participant's projects from a phone, keeping ones this phone can't see."""
        rem = self._need(self.rem, "Rem")
        catalog = self.projects(peer)
        wanted = params.get("projects")
        if not isinstance(wanted, list) or not all(isinstance(p, str) for p in wanted):
            raise Refused("invalid", "Choose projects.")
        if any(p not in catalog for p in wanted):
            raise Refused("invalid", "That project is no longer open on desktop.")
        identity = _text(params.get("participant_id"), 300)
        participant = next(
            (p for p in rem.kanban.board()["participants"] if p["participant_id"] == identity),
            None,
        )
        if participant is None:
            raise Refused("not_found", "That participant isn't available.")
        visible = {project["root"] for project in catalog.values()}
        rem.kanban.set_participant_projects(
            "user",
            {
                "participant_id": identity,
                "projects": [
                    *(catalog[p]["root"] for p in wanted),
                    *(r for r in participant["projects"] if r not in visible),
                ],
                "expected_revision": params.get("expected_revision"),
            },
        )
        return self._kanban_board(rem.kanban.board(), catalog)

    def _kanban_ticket(self, peer: str, params: dict[str, Any], request: str) -> dict[str, Any]:
        """One board change from a phone; the desktop checks and applies it as the user's."""
        rem = self._need(self.rem, "Rem")
        payload = {k: v for k, v in params.items() if k not in {"project_dir", "only"}}
        project = payload.pop("project_id", None)
        if project:
            known = self.projects(peer).get(str(project))
            if known is None:
                raise Refused("invalid", "That project is no longer open on desktop.")
            payload["project_dir"] = known["root"]
        rem.kanban.act("user", payload, request)
        # A change the phone shows on the tap asks for that ticket alone (null once the board
        # leaves it out), which costs the same on any board. Older phones get the whole board.
        if params.get("only") == "ticket" and payload.get("action") != "create":
            ticket = rem.kanban.ticket(str(payload.get("ticket_id")))
            known_roots = self._known_roots(self.projects(peer))
            return {"ticket": None if ticket is None else self._phone_ticket(ticket, known_roots)}
        return self._kanban_board(rem.kanban.board(), self.projects(peer))

    def _run_there(self, peer: str, params: dict[str, Any], request: str) -> Any:
        """Run there: the user's pick of the paired desktop a waiting Rem run suggests.

        The desktop checks the pick against the suggestion it holds now and pins the run
        there.
        """
        from gofer.ui.rem_home_models import RemConflict

        computer = _text(params.get("computer_id"), 64)
        run = _text(params.get("run_id"), 128)
        if not computer or not run:
            raise Refused("invalid", "Choose a waiting Rem task and the computer it suggests.")
        try:
            self._need(self.rem, "Rem").run_there(
                run, {"request_id": request, "computer_id": computer}
            )
        except RemConflict as exc:
            raise Refused("conflict", str(exc)[:1000]) from None
        return self._rem_home(peer)

    # Settings --------------------------------------------------------------
    # The window owns its settings. It publishes the allowed values here and
    # applies queued phone changes through its normal settings code.

    def _load(self, key: str) -> Any:
        row = self.db.execute(
            "SELECT value FROM device_desktop_settings WHERE key=?", (key,)
        ).fetchone()
        return self.app._decode("desktop-settings", row[0])["value"] if row else None

    def _store(self, key: str, value: Any) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO device_desktop_settings VALUES (?,?)",
            (key, self.app._encode("desktop-settings", {"value": value})),
        )

    def _settings_state(self) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        return self._load("snapshot"), self._load("pending") or []

    def _providers(self) -> list[dict[str, Any]]:
        return list(self.app.workspace.providers or [])

    def _settings_view(self) -> dict[str, Any]:
        snapshot, pending = self._settings_state()
        values = dict((snapshot or {}).get("values") or {})
        for change in pending:
            values.update(change["values"])
        for read in {read for read, _ in BACKEND_SETTINGS.values()}:
            try:
                values.update(read())
            except (OSError, ValueError, KeyError):
                logger.warning("Couldn't read a backend setting for the phone", exc_info=True)
        providers = self._providers()
        items = []
        for item in SETTINGS:
            entry = {k: v for k, v in item.items()}
            if item["kind"] == "provider_account":
                provider_id = entry.pop("provider")
                entry["kind"] = "enum"
                entry["options"] = self._account_options(provider_id, values.get(item["key"]))
                items.append(entry)
                continue
            if item["kind"] in {"provider", "model", "effort"}:
                entry["kind"] = "enum"
                provider = next(
                    (p for p in providers if p.get("id") == values.get("assistant.provider")), {}
                )
                if item["kind"] == "provider":
                    choices = [str(p["id"]) for p in providers if p.get("id")]
                elif item["kind"] == "model":
                    choices = [""] + [str(m) for m in provider.get("models") or []]
                else:
                    efforts = (provider.get("efforts") or {}).get(values.get("assistant.model"))
                    choices = [""] + [str(e) for e in efforts or []]
                current = values.get(item["key"])
                if isinstance(current, str) and current not in choices:
                    choices.append(current)
                entry["options"] = [[c, c or "Default"] for c in choices][:100]
            items.append(entry)
        return {
            "available": snapshot is not None,
            "updated_at": (snapshot or {}).get("updated_at"),
            "pending": len(pending),
            "values": {key: values.get(key) for key in SETTING_KEYS},
            "settings": items,
        }

    def _account_names(self, provider: str) -> list[str]:
        from gofer.core.provider_accounts import list_accounts

        data_dir = getattr(self.rem, "data_dir", None)
        try:
            return sorted(list_accounts(Path(data_dir) if data_dir else None, provider))
        except (OSError, ValueError):
            return []

    def _account_options(self, provider: str, current: Any) -> list[list[str]]:
        """Settings > Rem > <provider> account: the default sign-in, Rem's pick or one account."""
        from gofer.core.provider_accounts import account_adapter

        adapter = account_adapter(provider)
        label = adapter.label if adapter else provider
        options = [["", "Default sign-in"], ["auto", "Choose by usage"]]
        options += [[name, f"{label} · {name}"] for name in self._account_names(provider)]
        if isinstance(current, str) and current and current not in {o[0] for o in options}:
            options.append([current, f"{current} (removed)"])
        return options[:100]

    def _valid_setting(self, key: str, value: Any) -> bool:
        item = SETTING_KEYS.get(key)
        if item is None:
            return False
        kind = item["kind"]
        if kind == "provider_account":
            return value in {"", "auto", *self._account_names(item["provider"])}
        if kind == "bool":
            return isinstance(value, bool)
        if kind == "enum":
            return value in {option[0] for option in item["options"]}
        if kind == "number":
            return (
                isinstance(value, int | float)
                and not isinstance(value, bool)
                and item["min"] <= value <= item["max"]
            )
        providers = self._providers()
        if kind == "provider":
            return value in {str(p.get("id")) for p in providers}
        if kind == "model":
            return value == "" or value in {
                str(m) for p in providers for m in p.get("models") or []
            }
        return value == "" or value in {
            str(e)
            for p in providers
            for efforts in (p.get("efforts") or {}).values()
            for e in efforts or []
        }

    def _update_settings(self, params: dict[str, Any], request: str) -> dict[str, Any]:
        changes = params.get("changes")
        if not isinstance(changes, dict) or not 1 <= len(changes) <= len(SETTINGS):
            raise Refused("invalid", "Choose at least one setting to change.")
        for key, value in changes.items():
            if not self._valid_setting(key, value):
                raise Refused(
                    "invalid",
                    f"{SETTING_KEYS.get(key, {}).get('label', key)} has an unsupported value.",
                )
        backend = {key: value for key, value in changes.items() if key in BACKEND_SETTINGS}
        window = {key: value for key, value in changes.items() if key not in BACKEND_SETTINGS}
        snapshot, pending = self._settings_state()
        if window and snapshot is None:
            raise Refused(
                "unavailable", "Open Raticode on your computer once to load its settings."
            )
        if window and len(pending) >= PENDING_SETTINGS:
            raise Refused("conflict", "Earlier changes are still waiting for the desktop window.")
        for key, value in backend.items():
            try:
                BACKEND_SETTINGS[key][1]({key: value})
            except (OSError, ValueError) as exc:
                label = SETTING_KEYS[key]["label"]
                raise Refused("unavailable", f"Couldn't save {label} on the computer.") from exc
        if window:
            pending.append({"id": request, "values": window})
            self._store("pending", pending)
        return self._settings_view()

    def exchange_browser(
        self, tabs: Any, search_url: Any, opened: Any, engine: Any = None
    ) -> dict[str, Any]:
        """Local window only: publish browser tabs, collect pages phones sent."""
        return self.browser.exchange(tabs, search_url, opened, engine)

    def exchange_settings(self, settings: Any, applied: Any) -> dict[str, Any]:
        """Local window only: publish allowed values, receive queued phone changes."""
        with self.app.registry.transaction():
            _, pending = self._settings_state()
            done = {str(item) for item in applied or []} if isinstance(applied, list) else set()
            pending = [change for change in pending if change["id"] not in done]
            if isinstance(settings, dict):
                values = {}
                for key in SETTING_KEYS:
                    if key in BACKEND_SETTINGS:
                        continue
                    value = _path_value(settings, key)
                    if isinstance(value, bool | int | float | str) and len(str(value)) <= 160:
                        values[key] = value
                self._store("snapshot", {"values": values, "updated_at": time.time()})
            self._store("pending", pending)
            return {"changes": pending}
