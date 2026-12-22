"""Self-work as clients see it: the view Settings > Rem, the side pane, the phone and the CLI read.

``build_view`` assembles the whole view from the board, the stored state and what runs now;
``alerts_after`` reads the report for a phone's alerts. ``SelfWork.view`` and
``SelfWork.alerts_after`` delegate here; callers inside SelfWork keep going through
``self.view()`` so tests can replace it on the instance.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from gofer.ui import rem_objectives as objectives_store
from gofer.ui import rem_self_work_accounts as accounts
from gofer.ui import rem_self_work_daily as daily
from gofer.ui import rem_self_work_effort as effort
from gofer.ui import rem_self_work_pace as pacing
from gofer.ui import rem_self_work_stop as stops
from gofer.ui import rem_self_work_windows as windows
from gofer.ui.rem_home_store import paused_by
from gofer.ui.rem_kanban import (
    MAX_THREADS,
    board_enabled,
    held_by_waits,
    pending_proposal,
    read_tickets,
    rem_assignment,
    stored_settings,
    usable_projects,
)
from gofer.ui.rem_provider_accounts import self_work_choices, self_work_config, self_work_menus
from gofer.ui.rem_self_work_windows import STARTED_NOW

if TYPE_CHECKING:
    from gofer.ui.rem_self_work import SelfWork

log = logging.getLogger(__name__)


def build_view(work: SelfWork) -> dict[str, Any]:
    """Self-work as Settings > Rem, the side pane, the phone and the CLI show it."""
    # Imported here: rem_self_work imports this module.
    from gofer.ui.rem_self_work import (
        ACCOUNTS,
        AUTO_APPROVE,
        IDLE_AFTER,
        LIMIT_SETTINGS,
        RETRY_BLOCKED,
        TOKEN_LIMIT_MAX,
        WORKING,
        auto_approved_in,
        count,
        self_started,
        todo_work,
    )

    clock = work.clock()
    with work.store.read() as db:
        settings = stored_settings(db, work.store)
        schedule = windows.read(db)
        timed = windows.view(db, clock)
        state = work.store.setting(db, "self_work_state")
        tickets = read_tickets(db, *WORKING)
        held = held_by_waits(db, tickets)
        shown_report = report(db, state)
        listed = objectives_store.read(db, work.store)
        config = work.store.setting(db, "config")
        usable = usable_projects(config, rem_assignment(db, work.store))
        runs_now = work._current_runs(db)
        on = windows.effective(settings["enabled"], schedule, clock, db)
        current = windows.active(schedule, clock, db)
        session_id = (state.get("session") or {}).get("id")
        auto_count = auto_approved_in(db, session_id) if session_id else 0
        stop_record = stops.read(db)
    board = board_enabled(config)
    try:
        account_rows = self_work_menus(config, self_work_choices(settings), work.home.data_dir)
    except (OSError, ValueError):
        account_rows = []
    cap = pacing.daily_cap(settings)
    try:
        today = daily_view(work, cap, config, clock)
    except (OSError, sqlite3.Error, ValueError, TypeError, windows.WindowRefused):
        today = daily.view(cap, {}, None, clock, windows.zone("UTC"))
        today["message"] = "Couldn't read today's usage." if cap else ""
    paced = pace_view(work, settings, config, runs_now, clock)
    # With the board off, tickets aren't self-work's to count.
    proposals = sum(1 for t in tickets if board and pending_proposal(t))
    skipped = sum(
        1
        for t in tickets
        if board
        and t["status"] in {"todo", "backlog"}
        and t.get("project_dir") not in usable
        and not pending_proposal(t)
    )
    passes = state.get("passes") or []
    runs = {r["id"]: r for r in runs_now}
    claimed = [t for t in tickets if t.get("claim")]

    def paused(run_id: Any) -> str:
        """Who paused this run, or "" while it runs."""
        run = runs.get(str(run_id or "")) or {}
        if run.get("state") == "paused":
            return paused_by(run)
        return ""

    stopped = sum(1 for t in claimed if paused(t["claim"].get("run_id"))) + sum(
        1 for r in passes if paused(r.get("run_id"))
    )
    made_way = sum(
        1
        for r in runs.values()
        if r.get("state") == "paused" and self_started(r) and paused_by(r) == "priority"
    )
    active = len(claimed) + len(passes) - stopped
    todo = sum(
        1
        for t in tickets
        if (board or t.get("claim"))
        and t["status"] in {"todo", "in_progress", "in_review"}
        and todo_work(t)
        and t.get("project_dir") in usable
        and (t["id"] not in held or t.get("claim"))
    )
    # Open tickets self-work leaves until the tickets they wait for are Done.
    waiting_on = sum(
        1
        for t in tickets
        if board and t["id"] in held and not t.get("claim") and not pending_proposal(t)
    )
    session = state.get("session")
    last_prompt = state.get("last_prompt_at") or ""
    starts_at = (work._idle_since(state) + IDLE_AFTER).isoformat()
    # Asked to start now: no 15-minute wait while self-work stays on.
    started_now = str(state.get(STARTED_NOW) or "") if on else ""
    if not on:
        mode, detail = "off", "Self-work is off."
    elif not work.home.has_context:
        mode, detail = "paused", "Waiting for Raticode to connect."
    elif not usable and not active:
        mode, detail = "waiting", "Choose Rem's projects in Settings > Rem to start self-work."
    elif session and session.get("limited_reason") and not active:
        mode, detail = "waiting", session["limited_reason"]
    elif session and session.get("exhausted") and not active:
        mode, detail = "waiting", session["exhausted"]
    elif session or active:
        mode, detail = "working", working_detail(active, todo)
        if session and session.get("limited_reason"):
            detail += " " + session["limited_reason"]
    elif started_now or (current and not current.get("wait_for_idle")):
        mode, detail = "waiting", "Starts work on its next check."
    else:
        mode, detail = "waiting", "Starts after 15 minutes without a prompt."
    # Each project's threads now against its level of effort's share.
    mine_now, theirs_now = work._occupancy(runs_now)
    roots, shares, goal, holding = work._effort_plan(
        settings, config, usable, mine_now, theirs_now, work.limit(settings)
    )
    # And whose turn the next start is when starts are scarce, by the thread-minutes
    # each project held on its own turns over the last few hours.
    history = work._turn_history(roots, clock, runs_now) if len(roots) > 1 else {}
    projects = effort.rows(roots, shares, goal, holding, history)
    if mode == "working" and (split := effort.line(projects)):
        detail += " " + split
        names = {row["root"]: row["name"] for row in projects}
        if turn := effort.turn_line(names, shares, goal, holding, history):
            detail += " " + turn
    if timed["active"]:
        detail += f" On {timed['active']['label'][0].lower()}{timed['active']['label'][1:]}."
    if on and work.holding_for:
        detail += (
            " Starting nothing new so "
            + ", ".join(f"“{t}”" for t in work.holding_for[:3])
            + " can start once nothing else is running."
        )
    if made_way:
        # Said once, in the status line, rather than as a message per task.
        detail += (
            f" {count(made_way, 'task')} paused so your work runs first; "
            + ("it picks" if made_way == 1 else "they pick")
            + " up after it."
        )
    return {
        "settings": {
            # On while a window runs, whatever the switch says; saved_enabled is the switch.
            "enabled": on,
            "saved_enabled": settings["enabled"],
            "max_threads": settings["max_threads"],
            "auto_pull_backlog": settings["auto_pull_backlog"],
            # Only the user turns it on; new research ideas skip their approval.
            AUTO_APPROVE: bool(settings.get(AUTO_APPROVE)),
            # "Retry blocked tasks": on unless the user turned it off.
            RETRY_BLOCKED: settings.get(RETRY_BLOCKED) is not False,
            # 0 is off for each: tokens per session and per day, and a provider window's %.
            **{key: int(settings.get(key) or 0) for key in LIMIT_SETTINGS},
            # Off, Daily cap or Pace to reset, and Pace to reset's aim and finish.
            pacing.MODE_SETTING: pacing.mode(settings),
            pacing.AIM_SETTING: pacing.aim(settings),
            pacing.LEAD_SETTING: pacing.lead(settings),
            # The account self-started runs use, by provider; a missing provider follows
            # Rem's setting (Settings > Rem > Accounts).
            ACCOUNTS: self_work_choices(settings),
            # Each of Rem's projects' level of effort, in percent of the threads.
            effort.SETTING: shares,
            "idle_minutes": int(IDLE_AFTER.total_seconds() / 60),
            "revision": settings["revision"],
        },
        "accounts": account_rows,
        "limits": {
            "max_threads_min": 1,
            "max_threads_max": MAX_THREADS,
            "token_limit_max": TOKEN_LIMIT_MAX,
            "rate_limit_percent_max": 100,
            "daily_allowance_percent_max": 100,
            "pace_aim_percent_min": pacing.AIM_MIN,
            "pace_aim_percent_max": pacing.AIM_MAX,
            "pace_lead_hours_max": pacing.LEAD_MAX,
            "effort_percent_max": effort.PERCENT_MAX,
        },
        "state": {
            "mode": mode,
            "active_threads": active,
            # Paused self-work holds no thread; made_way paused for the user's own work.
            "paused_threads": stopped,
            "paused_for_you": made_way,
            "thread_limit": work.limit(settings),
            "todo_remaining": todo,
            "waiting_on_tickets": waiting_on,
            "proposals_waiting": proposals,
            # Tickets self-work approved on its own this session.
            "auto_approved_session": auto_count,
            "assigned_projects": len(usable),
            "outside_projects": skipped,
            # Off: self-work runs research tasks only and leaves tickets alone.
            "board_enabled": board,
            # What is running right now, so the work can be seen as it happens.
            "activity": [
                *(
                    {
                        "kind": "ticket",
                        "title": t["title"],
                        "project": Path(t["project_dir"]).name if t.get("project_dir") else "",
                        "thread_id": t.get("thread_id") or "",
                        "paused": paused(t["claim"].get("run_id")),
                    }
                    for t in claimed
                ),
                *(
                    {
                        "kind": record.get("kind", "research"),
                        "title": record["title"],
                        "project": Path(record.get("target") or "").name,
                        "thread_id": record.get("thread_id") or "",
                        "paused": paused(record.get("run_id")),
                    }
                    for record in passes
                ),
            ],
            "last_prompt_at": last_prompt,
            "starts_at": starts_at
            if mode == "waiting" and not session and usable and not current and not started_now
            else "",
            # When the user asked self-work to start now; "" while it waits for 15 quiet
            # minutes as usual.
            "started_now_at": started_now,
            "detail": detail,
            # Why self-work starts nothing new right now, or "" while no limit applies.
            "limit_reason": str((session or {}).get("limited_reason") or "") if on else "",
            # Today's share of the weekly allowance self-work used on its account, and its cap.
            "daily_allowance": today,
            # Pace to reset: the account's percent against its line and how many may start.
            "allowance_pace": paced,
        },
        "report": shown_report,
        "schedule": timed,
        # Rem's projects in order, each with its level of effort and threads now/target.
        "projects": projects,
        # The phone and CLI read the list here too; "prompt" is how Rem's model reads it.
        "objectives": {
            **objectives_store.view(listed),
            "prompt": objectives_store.for_prompt(listed),
            # Each project's latest Ask Rem, by folder: asking, added or failed.
            "asking": work.ideas.view(),
        },
        # When self-work stops: the user's condition, latest time and Rem's last judgment.
        "stop": stops.view(stop_record, clock, judging=work.judging()),
    }


def pace_view(
    work: SelfWork,
    settings: dict[str, Any],
    config: dict[str, Any],
    runs: list[dict[str, Any]],
    clock: datetime,
) -> dict[str, Any]:
    """Pace to reset as Settings, the phone and the CLI show it."""
    try:
        place = windows.zone(None)
    except windows.WindowRefused:
        place = windows.zone("UTC")
    if pacing.mode(settings) != pacing.PACE:
        return pacing.view(None, settings, "", place, clock)
    account = work._next_account if (work._next_account or {}).get("name") else None
    try:
        running = work._running_on_accounts()
        found, name, provider = work._pace(settings, config, account, running, clock, ask=False)
    except (OSError, sqlite3.Error, ValueError, TypeError) as exc:
        log.warning("Rem self-work could not read its pace (%s)", type(exc).__name__)
        shown = pacing.view(None, settings, "", place, clock)
        return {**shown, "message": "Couldn't read the allowance for Pace to reset."}
    return pacing.view(
        found,
        settings,
        name,
        place,
        clock,
        account=str((account or {}).get("name") or ""),
        provider=provider,
    )


def working_detail(active: int, todo: int) -> str:
    """The status line while self-work runs: its threads and the to-dos left."""
    # Imported here: rem_self_work imports this module.
    from gofer.ui.rem_self_work import count

    threads = f"{count(active, 'thread')} working"
    return f"{threads}. {count(todo, 'to-do')} left." if todo else f"{threads}."


def daily_view(work: SelfWork, cap: int, config: dict[str, Any], clock: datetime) -> dict[str, Any]:
    """Settings' and the phone's view of today's count, for the account self-work uses."""
    place = windows.zone(None)
    with work.store.read() as db:
        state = work.store.setting(db, daily.STATE_KEY)
        # Self-work's own account choice comes before Rem's setting.
        config = self_work_config(config, self_work_choices(stored_settings(db, work.store)))
    sub, reading, name, key, provider = work._daily_account(state, config, clock, place)
    return daily.view(
        cap,
        sub,
        reading,
        clock,
        place,
        account=name,
        provider=provider,
        others=accounts.others(state, key, clock, place),
    )


def report(db: sqlite3.Connection, state: dict[str, Any]) -> dict[str, Any]:
    """The report of what self-work did: what's new since the user last looked, or the latest."""
    # Imported here: rem_self_work imports this module.
    from gofer.ui.rem_self_work import REPORT_ITEMS

    seen = int(state.get("seen_seq") or 0)
    unseen_rows = db.execute(
        "SELECT seq, body FROM self_work_report WHERE seq>? ORDER BY seq DESC LIMIT 400",
        (seen,),
    ).fetchall()
    unseen = bool(unseen_rows)
    # Until something new happens, the report keeps showing what happened last.
    rows = (
        unseen_rows
        or db.execute(
            "SELECT seq, body FROM self_work_report ORDER BY seq DESC LIMIT 200"
        ).fetchall()
    )
    entries = [json.loads(r[1]) for r in reversed(rows)]
    added = [
        {
            k: e.get(k, "")
            for k in (
                "ticket_id",
                "title",
                "scope",
                "proposed",
                "auto_approved",
                "computer_name",
                "at",
            )
        }
        for e in entries
        if e["kind"] == "ticket_added"
    ][-REPORT_ITEMS:]
    done = [e for e in entries if e["kind"] == "work_done"][-REPORT_ITEMS:]
    work = [
        {k: e.get(k, "") for k in ("ticket_id", "title", "state", "summary", "thread_id", "at")}
        for e in done
    ]
    merged = [
        {k: e.get(k, "") for k in ("ticket_id", "title", "kept_title", "reason", "at")}
        for e in entries
        if e["kind"] == "duplicate_merged"
    ][-REPORT_ITEMS:]
    notes = [{"text": e.get("text", ""), "at": e["at"]} for e in entries if e["kind"] == "note"]
    return {
        "since": entries[0]["at"] if entries else "",
        "updated_at": entries[-1]["at"] if entries else "",
        "unseen": unseen,
        "summary": summary(
            added,
            work,
            merged,
            notes[-1]["text"] if notes else "",
            # Retries of blocked tasks (rem_self_work_retries) are "unblocked" rows too.
            retried=sum(1 for e in done if e.get("retry") and e.get("state") == "unblocked"),
        ),
        "tickets_added": added,
        "work_done": work,
        "duplicates_merged": merged,
        "notes": notes[-20:],
    }


def summary(
    added: list[dict[str, Any]],
    work: list[dict[str, Any]],
    merged: list[dict[str, Any]],
    latest_note: str = "",
    *,
    retried: int = 0,
) -> str:
    """The report's one-line summary, or the latest note when there is nothing to count.

    ``retried`` of the "unblocked" rows were blocked tasks self-work retried before research.
    """
    # Imported here: rem_self_work imports this module.
    from gofer.ui.rem_self_work import count

    proposed = sum(1 for a in added if a.get("proposed"))
    approved = sum(1 for a in added if a.get("auto_approved"))
    finished = sum(1 for w in work if w.get("state") == "done")
    researched = sum(1 for w in work if w.get("state") == "researched")
    unblocked = sum(1 for w in work if w.get("state") == "unblocked") - retried
    # Report order is oldest first. Keep the full history for the other counts and rows.
    latest = {}
    for row in work:
        if ticket := row.get("ticket_id"):
            latest["ticket", ticket] = row["state"]
        elif thread := row.get("thread_id"):
            latest["thread", thread] = row["state"]
    stuck = sum(state in {"blocked", "still_blocked"} for state in latest.values())
    direct = len(added) - proposed - approved
    parts = []
    if direct:
        parts.append(f"added {count(direct, 'ticket')}")
    if approved:
        parts.append(f"auto-approved {count(approved, 'ticket')}")
    if proposed:
        parts.append(f"proposed {proposed} for your approval")
    if finished:
        parts.append(f"finished {count(finished, 'ticket')}")
    if researched:
        parts.append(f"researched {count(researched, 'project')}")
    if merged:
        parts.append(f"merged {count(len(merged), 'duplicate')}")
    if unblocked > 0:
        parts.append(f"picked {count(unblocked, 'blocked ticket')} back up")
    if retried:
        parts.append(f"retried {count(retried, 'blocked task')}")
    if stuck:
        parts.append(f"{stuck} {'needs' if stuck == 1 else 'need'} you")
    if not parts:
        return latest_note or "Nothing to report yet."
    text = ", ".join(parts)
    return text[0].upper() + text[1:] + "."


def alerts_after(work: SelfWork, after: int | None) -> dict[str, Any]:
    """What self-work did after report position ``after``, for a phone's alerts.

    Tickets count once each, while they still finished or are still stuck, and each
    round that left proposals waiting is one item with an ID that stays the same for
    that round. Without a position, or one past a cleared report, only the current
    position comes back, so turning an alert on never reports older work.
    """
    # Imported here: rem_self_work imports this module.
    from gofer.ui.rem_self_work import ALERT_ROWS

    with work.store.read() as db:
        latest = int(db.execute("SELECT COALESCE(MAX(seq), 0) FROM self_work_report").fetchone()[0])
        if after is None or after > latest:
            return {"last": latest, "more": False, "alerts": []}
        rows = db.execute(
            "SELECT seq, body FROM self_work_report WHERE seq>? ORDER BY seq LIMIT ?",
            (after, ALERT_ROWS),
        ).fetchall()
        tickets = {t["id"]: t for t in read_tickets(db)} if rows else {}
    last = int(rows[-1][0]) if rows else latest
    alerts: list[dict[str, Any]] = []
    rounds: dict[str, str] = {}
    for seq, body in rows:
        entry = json.loads(body)
        if entry.get("kind") == "ticket_added":
            if entry.get("proposed") and entry.get("round"):
                rounds[str(entry["round"])] = str(entry.get("at") or "")
            continue
        reason = {"done": "finished", "blocked": "needs_you"}.get(entry.get("state"))
        ticket = tickets.get(entry.get("ticket_id") or "")
        if (
            entry.get("kind") != "work_done"
            or reason is None
            or entry.get("stopped")
            # Settled since, say a stuck ticket the user already picked back up.
            or ticket is None
            or ticket["status"] != entry["state"]
        ):
            continue
        alerts.append(
            {
                "id": f"self-work-{seq}",
                "reason": reason,
                "title": str(entry.get("title") or ""),
                "at": str(entry.get("at") or ""),
            }
        )
    waiting: dict[str, int] = {}
    for ticket in tickets.values():
        if pending_proposal(ticket):
            batch = str((ticket.get("proposal") or {}).get("round") or "")
            waiting[batch] = waiting.get(batch, 0) + 1
    alerts.extend(
        {
            "id": f"self-work-round-{batch}",
            "reason": "proposals",
            "count": waiting[batch],
            "title": "",
            "at": at,
        }
        for batch, at in rounds.items()
        if waiting.get(batch)
    )
    return {"last": last, "more": last < latest, "alerts": alerts}
