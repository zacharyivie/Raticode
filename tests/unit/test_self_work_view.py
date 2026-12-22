"""Self-work's view is built in rem_self_work_view; SelfWork keeps thin delegates for it.

Callers inside SelfWork keep going through ``self.view()``, so a test can replace it on the
instance to prove a change doesn't build the view (test_rem_kanban). What the view shows is
covered in test_rem_kanban.py, test_self_work_pace.py and test_self_work_daily_cap.py.
"""

from __future__ import annotations

import ast
import inspect
import json
import sqlite3
from typing import Any

import pytest

from gofer.ui import rem_self_work_view as view_module
from gofer.ui.rem_kanban import add_report
from gofer.ui.rem_self_work import SelfWork
from tests.unit.test_rem_kanban import board as board


def method_lines(name: str) -> int:
    """How many lines SelfWork's ``name`` takes, its decorators included."""
    tree = ast.parse(inspect.getsource(SelfWork))
    (node,) = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name]
    first = min([node.lineno, *(d.lineno for d in node.decorator_list)])
    assert node.end_lineno is not None
    return node.end_lineno - first + 1


def test_selfwork_keeps_only_thin_delegates_for_the_view():
    for gone in ("_pace_view", "_working_detail", "_report", "_summary", "_daily_view"):
        assert not hasattr(SelfWork, gone), gone
    assert method_lines("view") <= 4
    assert method_lines("alerts_after") <= 3
    for name in ("build_view", "pace_view", "daily_view", "alerts_after"):
        assert "work" in inspect.signature(getattr(view_module, name)).parameters, name
    # SelfWork is imported only for type checking, so the module can't import it at load.
    tree = ast.parse(inspect.getsource(view_module))
    runtime = [
        node
        for node in tree.body
        if isinstance(node, ast.ImportFrom) and node.module == "gofer.ui.rem_self_work"
    ]
    assert runtime == []


def test_view_and_alerts_go_through_the_view_module_and_callers_through_self_view(
    board, monkeypatch: pytest.MonkeyPatch
):
    home, _, _ = board
    work = home.self_work
    built = view_module.build_view(work)
    assert built == work.view()
    assert work.alerts_after(None) == view_module.alerts_after(work, None)

    monkeypatch.setattr(view_module, "build_view", lambda w: {"built_for": w})
    monkeypatch.setattr(view_module, "alerts_after", lambda w, after: {"after": after})
    assert work.view() == {"built_for": work}
    assert work.alerts_after(3) == {"after": 3}

    # mark_seen answers with self.view(), never the module function directly.
    monkeypatch.setattr(work, "view", lambda: {"spied": True})
    assert work.mark_seen() == {"spied": True}


def report_db(*entries: dict[str, Any]) -> sqlite3.Connection:
    db = sqlite3.connect(":memory:")
    db.execute(
        "CREATE TABLE self_work_report(seq INTEGER PRIMARY KEY AUTOINCREMENT, body TEXT NOT NULL)"
    )
    for entry in entries:
        db.execute("INSERT INTO self_work_report(body) VALUES (?)", (json.dumps(entry),))
    return db


def test_the_report_keeps_showing_the_latest_once_seen_and_summarizes_it():
    db = report_db(
        {"kind": "ticket_added", "ticket_id": "a", "title": "A", "proposed": True, "at": "1"},
        {"kind": "work_done", "ticket_id": "b", "title": "B", "state": "done", "at": "2"},
        {"kind": "work_done", "ticket_id": "c", "title": "C", "state": "blocked", "at": "3"},
        {"kind": "work_done", "ticket_id": "c", "title": "C", "state": "still_blocked", "at": "4"},
        {"kind": "note", "text": "Out of work.", "at": "5"},
    )
    fresh = view_module.report(db, {})
    assert fresh["unseen"] is True
    assert (fresh["since"], fresh["updated_at"]) == ("1", "5")
    # Each stuck ticket counts once, however often it was reported.
    assert fresh["summary"] == "Proposed 1 for your approval, finished 1 ticket, 1 needs you."
    seen = view_module.report(db, {"seen_seq": 5})
    assert seen["unseen"] is False
    assert seen["work_done"] == fresh["work_done"]
    assert view_module.summary([], [], [], "Out of work.") == "Out of work."
    assert view_module.summary([], [], []) == "Nothing to report yet."


def test_running_report_counts_only_work_that_still_needs_you():
    db = report_db()
    states = ["blocked", "still_blocked", "unblocked", "done"]
    summaries = []
    for seq, state in enumerate(states, 1):
        add_report(db, "work_done", ticket_id="a", thread_id=f"thread-{seq}", state=state)
        report = view_module.report(db, {})
        summaries.append(report["summary"])
        assert [row["state"] for row in report["work_done"]] == states[:seq]
    assert summaries == [
        "1 needs you.",
        "1 needs you.",
        "Picked 1 blocked ticket back up.",
        "Finished 1 ticket, picked 1 blocked ticket back up.",
    ]


def test_running_report_counts_blocked_threads_separately_from_tickets():
    # A thread without a ticket can have the same ID as an unrelated ticket.
    rows = [
        ("a", "first", "blocked"),
        ("a", "retry", "still_blocked"),
        ("b", "second", "blocked"),
        ("b", "second", "done"),
        ("", "a", "blocked"),
        ("", "a", "blocked"),
    ]
    db = report_db()
    for ticket, thread, state in rows:
        add_report(db, "work_done", ticket_id=ticket, thread_id=thread, state=state)
    report = view_module.report(db, {})
    assert report["summary"] == "Finished 1 ticket, 2 need you."
    assert [(w["ticket_id"], w["thread_id"], w["state"]) for w in report["work_done"]] == rows

    add_report(db, "work_done", thread_id="a", state="researched")
    assert (
        view_module.report(db, {})["summary"]
        == "Finished 1 ticket, researched 1 project, 1 needs you."
    )


def test_the_working_line_counts_threads_and_to_dos():
    assert view_module.working_detail(1, 0) == "1 thread working."
    assert view_module.working_detail(2, 3) == "2 threads working. 3 to-dos left."
