"""Self-work periods: start and end them as self-work goes on and off, and post their reports.

A period runs from the moment self-work goes on to the moment it goes off, whether the user
turned it off, its window ended, its stop condition was met or its latest stop time came. When
one ends, its report is posted to Rem's chat; asked in chat, Rem posts the report so far. A
report a chat request produces waits in ``work._after_reply`` and is posted just after Rem's
reply, in the reply's transaction (``post_after_reply``).

Ending a period reads every self-work run for its report, so the callers that may end one read
it first on a snapshot (``report_ahead``) and pass it in as ``built``: the write then only
stores it.

``windows.build_report`` and ``windows.default_zone`` are looked up on the module each call,
so tests can replace them.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from gofer.ui import rem_objectives as objectives_store
from gofer.ui import rem_self_work_stats as stats
from gofer.ui import rem_self_work_stop as stops
from gofer.ui import rem_self_work_windows as windows
from gofer.ui import rems
from gofer.ui.rem_kanban import add_report, stored_settings
from gofer.utils.instants import stored_instant

if TYPE_CHECKING:
    from gofer.ui.rem_self_work import SelfWork

log = logging.getLogger(__name__)


def _last_report(
    work: SelfWork, db: sqlite3.Connection, last: dict[str, Any], clock: datetime
) -> dict[str, Any]:
    """Read the period's facts from its original chat message, without recounting runs."""
    row = db.execute("SELECT body FROM messages WHERE id=?", (last.get("message_id"),)).fetchone()
    message = json.loads(row[0]) if row else {}
    saved = message.get("self_work_report")
    if (
        not isinstance(saved, dict)
        or saved.get("period_id") != last["id"]
        or rems.of(message) != rems.current()
    ):
        saved = {}
    if saved.get("stats"):
        return saved

    # Reports before 0.7.0 already counted every task, even when the list was capped.
    # Derive the missing rows from those counts. Runs can arrive late or be removed.
    until = stored_instant(saved.get("ended_at") or last["ended_at"]) or clock
    if "counts" in saved and "items" in saved:
        saved.setdefault("started_at", last["started_at"])
        saved.setdefault("ended_at", last["ended_at"])
        if not saved.get("timezone"):
            saved["timezone"] = windows.default_zone()
        since = stored_instant(saved["started_at"]) or until
        saved["stats"] = stats.task_numbers(saved["counts"], since, until)
        return saved

    # A period with no saved task details can still be rebuilt from the original span.
    report = windows.build_report(db, last, until, windows.default_zone(), work.home.data_dir)
    return {**report, **saved}


def report_on_request(work: SelfWork, db: sqlite3.Connection, clock: datetime) -> str:
    """Post the report of the current period so far, or of the last one; returns a line."""
    period = windows.current_period(db)
    if period is None:
        last = windows.read(db).get("last_period")
        if not last:
            return "Self-work hasn't run yet, so there's nothing to report."
        report = _last_report(work, db, last, clock)
        ended_by = str(last.get("ended_by") or "user")
    else:
        ended_by = "request"
        report = windows.build_report(db, period, clock, windows.default_zone(), work.home.data_dir)
    since = windows.when_label(
        stored_instant(report["started_at"]) or clock, report["timezone"], clock
    )
    if windows.empty(report) and ended_by not in windows.REPORT_EVEN_IF_QUIET:
        return f"Self-work hasn't started or changed anything since {since}."
    if period is not None:
        report["stop"] = stops.for_report(stops.read(db))
        if allowance := work._daily_stat(db, clock):
            report["allowance"] = allowance
    work._after_reply.append(
        {
            "id": f"self-work-report-{uuid4().hex}",
            "body": windows.report_text(report, clock, ended_by),
            "kind": "self_work_report",
            "self_work_report": {
                **report,
                "ended_by": ended_by,
                **windows.card(report, clock, ended_by),
            },
            "checked": False,
        }
    )
    return "Here's what self-work did" + (
        " so far." if ended_by == "request" else f" from {since}."
    )


def post_after_reply(work: SelfWork, db: sqlite3.Connection) -> None:
    """Post the reports a chat request produced, after its reply, in its transaction."""
    pending, work._after_reply = work._after_reply, []
    last = windows.read(db).get("last_period") or {}
    for message in pending:
        checked = message.pop("checked", True)
        # A period report counts only if its period's end was kept in this transaction.
        if checked and last.get("message_id") != message["id"]:
            continue
        body = message.pop("body")
        identity = message.pop("id")
        work.store.message(db, body, identity=identity, **message)


def sync_period(
    work: SelfWork,
    db: sqlite3.Connection,
    clock: datetime,
    ended_by: str,
    *,
    defer: bool = False,
    built: tuple[str, dict[str, Any]] | None = None,
) -> bool | None:
    """Start or end the self-work period to match whether self-work is on now.

    Returns None when no period ended, else whether a report was posted (or deferred).
    ``built`` is the period's report read before the lock (see ``advance_windows``).
    """
    settings = stored_settings(db, work.store)
    on = windows.effective(settings["enabled"], windows.read(db), clock, db)
    if not on:
        # Starting now lasts while self-work is on; the next time it waits as usual.
        state = work.store.setting(db, "self_work_state")
        if state.pop(windows.STARTED_NOW, None) is not None:
            work.store.set_setting(db, "self_work_state", state)
    period = windows.current_period(db)
    if on and not period:
        windows.begin_period(db, clock)
        return None
    if not on and not period:
        # A stop belongs to the self-work running now; with none, it is kept as the last.
        stops.archive(db, clock, ended_by)
    if on or not period:
        return None
    stop = stops.for_report(stops.read(db))
    closed = windows.close_period(
        db,
        clock,
        ended_by,
        stop=stop,
        allowance=work._daily_stat(db, clock),
        built=built,
        data_dir=work.home.data_dir,
    )
    stops.archive(db, clock, ended_by)
    # The session is over: what it finished is history now, and open ones carry over.
    objectives_store.mark_stale(db, work.store, clock)
    if closed is None:
        return None
    report, message = closed
    add_report(
        db,
        "note",
        text=f"Self-work stopped ({windows.ENDED_BY.get(ended_by, 'it stopped')}): "
        + windows.summary(report),
    )
    if not message:
        return False
    if defer:
        work._after_reply.append(dict(message))
    else:
        body = message.pop("body")
        identity = message.pop("id")
        work.store.message(db, body, identity=identity, **message)
    return True


def advance_windows(work: SelfWork) -> None:
    """Start and end due windows, and start or end the period to match; once each.

    Ending a period reads every self-work run for its report, seconds on a large store,
    so a tick that will end one builds the report first on a read snapshot, which never
    makes a write wait; the write then only stores it. If the period changed meanwhile,
    the write builds its own, as before.
    """
    clock = work.clock()
    built = report_ahead(work, clock)
    with work.store.connect() as db:
        advance_in(work, db, clock, built=built)


def report_ahead(
    work: SelfWork, clock: datetime, *, ending: bool = False
) -> tuple[str, dict[str, Any]] | None:
    """The running period's report at ``clock``, read on a snapshot before a write.

    Built when the write that follows may end the period: ``ending`` when the caller's
    change does (the user turning self-work off, cancelling its window, or its stop
    condition met), else when ``advance_in`` would end it at ``clock``. Returns
    (period id, report) for ``close_period``'s ``built``, or None.
    """
    with work.store.read() as db:
        period = _period_ending(work, db, clock, ending=ending)
        if period is None:
            return None
        return period["id"], windows.build_report(
            db, period, clock, windows.default_zone(), work.home.data_dir
        )


def _period_ending(
    work: SelfWork, db: sqlite3.Connection, clock: datetime, *, ending: bool = False
) -> dict[str, Any] | None:
    """The period ``advance_in`` would end at ``clock``, read without writing; else None.

    With ``ending``, the period running now, if any: the caller's change ends it.
    """
    period = windows.current_period(db)
    if period is None:
        return None
    if ending or stops.fallback_due(stops.read(db), clock):
        return period
    updated, _ = windows.advance(db, stored_settings(db, work.store), clock, keep=False)
    return None if windows.effective(updated["enabled"], windows.read(db), clock, db) else period


def advance_in(
    work: SelfWork,
    db: sqlite3.Connection,
    clock: datetime,
    *,
    built: tuple[str, dict[str, Any]] | None = None,
) -> None:
    """``advance_windows`` inside a transaction the caller holds."""
    saved = stored_settings(db, work.store)
    updated, events = windows.advance(db, saved, clock)
    if updated is not saved:
        work.store.set_setting(db, "self_work", updated)
    ended_by = "window"
    for kind, window in events:
        described = windows.describe(window, clock, db)
        name = str(window.get("timezone") or "UTC")
        if kind == "started":
            created = stored_instant(window.get("created_at")) or clock
            start = stored_instant(window["start_at"]) or clock
            if start - created > timedelta(minutes=1):
                label = described["label"]
                text = f"Self-work started for its window: {label[0].lower()}{label[1:]}."
                add_report(db, "note", text=text)
                work.store.message(db, text, identity=f"self-work-window-{window['id']}")
        elif kind == "missed":
            start = stored_instant(window["start_at"]) or clock
            end = stored_instant(window.get("end_at")) or clock
            text = (
                "Raticode wasn't running from "
                f"{windows.when_label(start, name, clock)} to "
                f"{windows.when_label(end, name, clock)}, so that self-work window was "
                "skipped."
            )
            add_report(db, "note", text=text)
            work.store.message(db, text, identity=f"self-work-window-{window['id']}")
        elif window.get("until") == "running_done":
            ended_by = "condition"
    if stops.fallback_due(stops.read(db), clock) and stop_now(
        work, db, clock, stops.ENDED_BY_FALLBACK
    ):
        ended_by = stops.ENDED_BY_FALLBACK
    sync_period(work, db, clock, ended_by, built=built)


def stop_now(
    work: SelfWork, db: sqlite3.Connection, clock: datetime, by: str, evidence: str = ""
) -> bool:
    """Stop self-work because its condition was met or its latest time came; once.

    It stops as if the user had turned it off: the switch goes off and the window running
    now ends, so nothing new starts; work already running finishes by the usual rules.
    Windows set for later stay. Returns whether this call stopped it.
    """
    if stops.mark_stopped(db, clock, by, evidence) is None:
        return False
    current = windows.active(windows.read(db), clock, db)
    if current:
        windows.end_window(db, current["id"], clock, status="ended")
    settings = stored_settings(db, work.store)
    if settings["enabled"]:
        settings["enabled"] = False
        settings["revision"] += 1
        work.store.set_setting(db, "self_work", settings)
    record = stops.read(db)
    text = (
        f"Self-work stopped: its stop condition “{record.get('condition')}” is met. " + evidence
        if by == stops.ENDED_BY_CONDITION
        else "Self-work stopped: it reached the latest stop time you set."
    )
    add_report(db, "note", text=text.strip()[:700])
    log.info("Rem self-work: %s", text)
    return True
