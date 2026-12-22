"""The numbers a self-work report shows: counts and totals from records, never prose.

``rem_self_work_windows.build_report`` picks the runs a period counts; ``compute`` turns
them, with their usage-ledger totals, into the report's ``stats``, and ``rows`` lays the
report out as label and value pairs in one fixed order. Every client shows those rows as
they are (the desktop's chat, the phone's chat), and the report's chat text lists them too,
so no model writes any part of a report and building it again gives the same numbers.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import PurePath
from typing import Any

from gofer.ui import rem_self_work_effort as effort
from gofer.utils.instants import stored_instant

# How a task counts, by its outcome in the report (rem_self_work_windows.OUTCOMES).
TASK_OUTCOMES = ("finished", "blocked", "failed", "stopped", "paused", "running")
# The outcomes that end a task: the success rate is finished out of these.
ENDED = ("finished", "blocked", "failed", "stopped")
MAX_PROJECTS = 12
MAX_ACCOUNTS = 8
# The longest value a row has; the phone keeps this many characters too (DesktopViews.kt).
VALUE_MAX = 400
# Rows only the card shows; the report's chat text, which Rem reads back, leaves them out.
CARD_ONLY = frozenset({"verified"})

_UNITS = (("week", 7 * 86400), ("day", 86400), ("hour", 3600), ("minute", 60))


def plural(number: int, noun: str) -> str:
    return f"{number:,} {noun}{'' if number == 1 else 's'}"


def duration_text(seconds: float) -> str:
    """A span in its two largest whole units: "37 minutes", "2 hours 5 minutes", "1 week 3 days"."""
    whole = max(0, int(seconds))
    if not whole:
        return "0 minutes"
    if whole < 60:
        return "under a minute"
    for index, (name, size) in enumerate(_UNITS):
        if whole >= size:
            first = whole // size
            text = plural(first, name)
            if index + 1 < len(_UNITS):
                second_name, second_size = _UNITS[index + 1]
                second = (whole - first * size) // second_size
                if second:
                    text += " " + plural(second, second_name)
            return text
    return "under a minute"  # pragma: no cover - whole >= 60 always matches "minute"


def percent(part: int, whole: int) -> int | None:
    return round(part * 100 / whole) if whole > 0 else None


def _landed_commits(run: dict[str, Any], since: datetime, until: datetime) -> int | None:
    """Commits Raticode landed for ``run`` in the period, None if none landed then.

    -1 when it landed then but its count wasn't recorded (landed before counts were kept).
    """
    landed = run.get("landed")
    if not isinstance(landed, dict) or not landed.get("landing_branch"):
        return None
    at = stored_instant(landed.get("at"))
    if at is None or not since <= at <= until:
        return None
    commits = landed.get("commits")
    if isinstance(commits, int) and not isinstance(commits, bool) and commits >= 0:
        return commits
    return -1


def _usage_total(usage: dict[str, Any]) -> int:
    return int(usage.get("total_tokens") or 0)


def task_numbers(counts: dict[str, int], since: datetime, until: datetime) -> dict[str, Any]:
    """The numbers available even in reports saved before the rest of the statistics."""
    tasks = {key: counts[key] for key in ("started", *TASK_OUTCOMES) if key in counts}
    ended = sum(tasks.get(o, 0) for o in ENDED)
    return {
        "duration_seconds": max(0, int((until - since).total_seconds())),
        "tasks": tasks,
        "ended_tasks": ended,
        "success_percent": percent(tasks.get("finished", 0), ended),
    }


def compute(
    counts: dict[str, int],
    counted: list[dict[str, Any]],
    usage: dict[str, dict[str, Any]],
    since: datetime,
    until: datetime,
    by_account: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """The period's statistics from the runs it counts and their usage in the period.

    ``counted`` holds each run behind ``counts`` with its ``outcome`` and stored fields.
    ``usage`` is ``usage_ledger.run_usage`` for their ids between ``since`` and ``until``, and
    ``by_account`` ``usage_ledger.run_usage_by_account`` for the same calls: the provider
    and account each token was spent on, the chat's task updates included.
    """
    tokens = {"input": 0, "output": 0, "total": 0, "calls": 0, "unknown_calls": 0}
    reported = False
    commits = landed_tasks = unrecorded = 0
    minutes = 0.0
    completed: set[str] = set()
    projects: dict[str, dict[str, Any]] = {}
    for run in counted:
        path = str((run.get("recipe") or {}).get("project_dir") or "")
        project = projects.setdefault(
            path,
            {
                "name": PurePath(path).name or "No project",
                "path": path,
                "tasks": 0,
                "thread_minutes": 0.0,
                "total_tokens": 0,
                "commits": 0,
            },
        )
        project["tasks"] += 1
        held = effort.held_minutes(run, since, until)
        minutes += held
        project["thread_minutes"] += held
        spent = usage.get(str(run.get("id"))) or {}
        if spent:
            tokens["calls"] += int(spent.get("calls") or 0)
            tokens["unknown_calls"] += int(spent.get("unknown_calls") or 0) + int(
                spent.get("partial_calls") or 0
            )
            for field, key in (
                ("input_tokens", "input"),
                ("output_tokens", "output"),
                ("total_tokens", "total"),
            ):
                if spent.get(field) is not None:
                    reported = True
                    tokens[key] += int(spent[field])
            project["total_tokens"] += _usage_total(spent)
        landed = _landed_commits(run, since, until)
        if landed is not None:
            landed_tasks += 1
            if landed < 0:
                unrecorded += 1
            else:
                commits += landed
                project["commits"] += landed
        if run.get("outcome") == "finished":
            completed.update(
                str(ref["ticket_id"])
                for ref in run.get("tickets") or []
                if isinstance(ref, dict) and ref.get("ticket_id") and ref.get("role") == "worked"
            )
    listed = sorted(
        projects.values(), key=lambda p: (-p["thread_minutes"], -p["tasks"], p["name"], p["path"])
    )[:MAX_PROJECTS]
    return {
        **task_numbers(counts, since, until),
        "commits_landed": commits,
        "landed_tasks": landed_tasks,
        "landed_unrecorded": unrecorded,
        "tokens": {**tokens, "reported": reported},
        "thread_minutes": round(minutes),
        "tickets_completed": len(completed),
        "accounts": [
            {
                "provider": str(group["provider"]),
                "account": str(group.get("profile") or ""),
                "calls": int(group.get("calls") or 0),
                "total_tokens": group.get("total_tokens"),
            }
            for group in (by_account or [])[:MAX_ACCOUNTS]
        ],
        "projects": [
            {**p, "thread_minutes": round(p["thread_minutes"])} for p in listed if p["tasks"]
        ],
    }


def _tokens_value(tokens: dict[str, Any]) -> str:
    if not tokens.get("reported"):
        calls = int(tokens.get("calls") or 0)
        return "None recorded" if not calls else f"Not reported for {plural(calls, 'call')}"
    text = (
        f"{int(tokens['total']):,} ({int(tokens['input']):,} input, "
        f"{int(tokens['output']):,} output)"
    )
    if unknown := int(tokens.get("unknown_calls") or 0):
        text += f"; {plural(unknown, 'call')} not fully reported"
    return text


def _accounts_value(spent: list[dict[str, Any]]) -> str:
    """ "Codex 12,345; Claude Code · work 340": the tokens spent on each account."""
    from gofer.ui.rem_self_work_accounts import label

    parts = []
    for group in spent:
        name = label(str(group.get("provider") or ""), str(group.get("account") or ""))
        total = group.get("total_tokens")
        if total is None:
            parts.append(f"{name} not reported ({plural(int(group.get('calls') or 0), 'call')})")
        else:
            parts.append(f"{name} {int(total):,}")
    return "; ".join(parts)


def _commits_value(stats: dict[str, Any]) -> str:
    commits, tasks = int(stats["commits_landed"]), int(stats["landed_tasks"])
    if not tasks:
        return "0"
    text = f"{commits:,} from {plural(tasks, 'task')}"
    if unrecorded := int(stats.get("landed_unrecorded") or 0):
        text += f" ({plural(unrecorded, 'task')} without a recorded count)"
    return text


def _stop_rows(stop: Any, when: Any) -> list[tuple[str, str, str]]:
    if not isinstance(stop, dict):
        return []
    rows = []
    if condition := str(stop.get("condition") or ""):
        state = "Met" if stop.get("met") else "Not met" if stop.get("checked") else "Not checked"
        rows.append(("stop_condition", "Stop condition", f"{state}: “{condition}”"))
    end = stored_instant(stop.get("no_later_than"))
    if end is not None and when is not None:
        zone_name = str(stop.get("timezone") or "UTC")
        rows.append(("latest_stop", "Latest stop time", when(end, zone_name)))
    return rows


def rows(
    report: dict[str, Any], ended_by_text: str, when: Any = None, *, allowance_day: str = "today"
) -> list[dict[str, Any]]:
    """The report's label and value rows, in one fixed order.

    Older reports have task counts and a success rate but no figures for commits, tokens,
    thread time or completed tickets. Leave those rows out when unknown. ``when`` formats an
    instant in a zone for the stop time. Rows in ``CARD_ONLY`` are marked ``card``. No value
    is longer than ``VALUE_MAX``, the length the phone keeps.
    """
    stats = report.get("stats") or {}
    tasks = stats.get("tasks") or {}
    counts = report.get("counts") or {}
    found: list[tuple[str, str, str]] = [
        ("ran_for", "Ran for", duration_text(float(stats.get("duration_seconds") or 0))),
        ("ended", "Ended", ended_by_text[:1].upper() + ended_by_text[1:]),
        ("started", "Tasks started", f"{int(tasks.get('started') or 0):,}"),
        ("finished", "Tasks completed", f"{int(tasks.get('finished') or 0):,}"),
    ]
    # Before the split, every failed task was counted in the blocked total.
    blocked_label = "Tasks blocked" if "failed" in tasks else "Tasks blocked or failed"
    found.append(("blocked", blocked_label, f"{int(tasks.get('blocked') or 0):,}"))
    if "failed" in tasks:
        found.append(("failed", "Tasks failed", f"{int(tasks['failed']):,}"))
    found.append(("stopped", "Tasks stopped", f"{int(tasks.get('stopped') or 0):,}"))
    if tasks.get("paused"):
        found.append(("paused", "Tasks paused", f"{int(tasks['paused']):,}"))
    found.append(("running", "Tasks still running", f"{int(tasks.get('running') or 0):,}"))
    rate = stats.get("success_percent")
    ended = int(stats.get("ended_tasks") or 0)
    success = (
        "No task ended" if rate is None else f"{rate}% ({tasks.get('finished', 0)} of {ended})"
    )
    found.append(("success", "Success rate", success))
    if "commits_landed" in stats:
        found.append(("commits", "Commits landed", _commits_value(stats)))
    if "tokens" in stats:
        found.append(("tokens", "Tokens", _tokens_value(stats["tokens"])))
    if spent := stats.get("accounts"):
        found.append(("tokens_by_account", "Tokens by account", _accounts_value(spent)[:VALUE_MAX]))
    if "thread_minutes" in stats:
        found.append(("thread_time", "Thread time", duration_text(60 * stats["thread_minutes"])))
    if "tickets_completed" in stats:
        found.append(("tickets_completed", "Tickets completed", f"{stats['tickets_completed']:,}"))
    for key, label in (
        ("tickets_moved", "Tickets moved"),
        ("tickets_created", "Tickets created"),
        ("auto_approved", "Tickets auto-approved"),
        ("proposals", "Proposed for your approval"),
        ("duplicates_merged", "Duplicates merged"),
        ("off_objective", "Left alone, off the objectives"),
    ):
        if counts.get(key):
            found.append((key, label, f"{int(counts[key]):,}"))
    if limits := len(report.get("limits") or []):
        found.append(("held", "New work held", plural(limits, "time")))
    verified = report.get("verified_work") or {}
    if isinstance(verified, dict) and int(verified.get("accepted") or 0):
        accepted, first = int(verified["accepted"]), int(verified.get("first_pass") or 0)
        found.append(
            (
                "verified",
                "Passed review first time",
                f"{first} of {plural(accepted, 'ticket')} ({percent(first, accepted)}%)",
            )
        )
    allowance = report.get("allowance")
    if isinstance(allowance, dict) and allowance.get("value"):
        found.append(
            ("allowance", f"Allowance used {allowance_day}", str(allowance["value"])[:VALUE_MAX])
        )
    found += _stop_rows(report.get("stop"), when)
    listed = [
        {
            "key": key,
            "label": label,
            "value": value[:VALUE_MAX],
            **({"card": True} if key in CARD_ONLY else {}),
        }
        for key, label, value in found
    ]
    for project in stats.get("projects") or []:
        parts = [
            plural(int(project["tasks"]), "task"),
            duration_text(60 * float(project["thread_minutes"])),
            f"{int(project['total_tokens']):,} tokens",
            plural(int(project["commits"]), "commit"),
        ]
        listed.append(
            {
                "key": f"project:{project['path']}"[:200],
                "label": str(project["name"])[:80],
                "value": " · ".join(parts),
                "group": "projects",
            }
        )
    return listed
