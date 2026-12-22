"""Cursor reads of the computer's alerts through GET /api/rem/notices (rem_notices)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from gofer.core.phone_alerts import PhoneAlertStore
from gofer.ui.rem_notices import read_notices


class _NoMessages:
    def messages_after(self, after: int, limit: int) -> dict[str, Any]:
        return {"messages": [], "last": 0, "latest": 0}


class _NoReports:
    def alerts_after(self, after: int | None) -> dict[str, Any]:
        return {"last": 0, "more": False, "alerts": []}


def _rem(data_dir: Path) -> Any:
    return SimpleNamespace(store=_NoMessages(), self_work=_NoReports(), data_dir=data_dir)


def test_workflow_notices_name_what_left_them(tmp_path: Path) -> None:
    rem = _rem(tmp_path)
    start = read_notices(rem, "", ["workflow"])
    assert start["notices"] == []
    alerts = PhoneAlertStore(tmp_path)
    alerts.add(title="Build done", body="All green.", workflow_id="wf", run_id="r1")
    alerts.add(
        title="Workflow changed since you approved it",
        body="Schedule on Digest didn't start because the workflow changed.",
        workflow_id="digest",
        workflow_name="Digest",
        run_id="",
        source="trigger_approval",
    )
    alerts.add(
        title="Daily limit reached for all triggers",
        body="Triggered starts are skipped until midnight.",
        workflow_id="digest",
        workflow_name="Digest",
        run_id="",
        source="daily-limit",
    )

    found = read_notices(rem, start["cursor"], ["workflow"])

    # The desktop shows the trigger scheduler's alerts as notices of their own, and leaves
    # a notification node's messages to the phone.
    assert [(n["kind"], n["source"], n["workflow_id"]) for n in found["notices"]] == [
        ("workflow", "notification", "wf"),
        ("workflow", "trigger_approval", "digest"),
        ("workflow", "daily-limit", "digest"),
    ]
    assert found["notices"][1]["title"] == "Workflow changed since you approved it"
    assert read_notices(rem, found["cursor"], ["workflow"])["notices"] == []
