"""Which Rem made each commit of its tasks' work, and whether the commit landed.

Raticode writes these records itself, from the code that reviews and lands a task's
change worktree (``RemHome._record_commits``); no model is asked and nothing is added to a
commit's message or trailers. Each record is one commit hash with the Rem whose run made
it (``rem_id``, the default Rem's is ``rem``), the run and task, the repository and branch,
the commit's author time and, once Raticode landed it, the branch it landed on.

A branch's records follow the branch: each time the review sees the work, the branch's
own commits (those its landing branch doesn't hold) are recorded, and records of that
branch's commits that are no longer on it, such as ones a rebase rewrote, go. Landing
records the commits that reached the landing branch, under their new hashes after
Raticode's rebase, and drops the branch's rewritten ones. So a landing rate counts each
change once: commits the review saw, and how many of them landed.

Source control's History shows the Rem on each recorded commit (``for_repository`` on
the desktop, ``labels`` on the phone), and Rem's ``commits`` lookup reads
``landing_rates`` for a date range.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from gofer.ui import rems

SCHEMA = """
CREATE TABLE IF NOT EXISTS rem_commits(
    hash TEXT PRIMARY KEY, repository TEXT NOT NULL, branch TEXT NOT NULL,
    rem_id TEXT NOT NULL, run_id TEXT NOT NULL, task_id TEXT NOT NULL,
    committed_at TEXT NOT NULL, recorded_at TEXT NOT NULL,
    landed_on TEXT, landed_at TEXT);
CREATE INDEX IF NOT EXISTS rem_commits_branch ON rem_commits(repository, branch);
CREATE INDEX IF NOT EXISTS rem_commits_time ON rem_commits(committed_at);
"""
# The most commits one History read labels; the desktop loads at most 5,000.
LABELS = 5000
# What a landing-rate read covers when it names no start: the last DEFAULT_DAYS days.
DEFAULT_DAYS = 7
# The longest range one read may cover.
MAX_DAYS = 366


class RangeRefused(ValueError):
    """A date range that can't be read, in words for the user or Rem's model."""


def _utc(text: str) -> str:
    """An ISO time as UTC to the second, so stored times compare as text."""
    parsed = datetime.fromisoformat(text.strip())
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).isoformat(timespec="seconds")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def record_branch(
    db: sqlite3.Connection,
    *,
    repository: str,
    branch: str,
    commits: Iterable[tuple[str, str]],
    run: Mapping[str, Any],
    landed_on: str | None = None,
) -> int:
    """Make ``branch``'s records match ``commits`` (hash, author time), in one write.

    Records of the branch's commits that haven't landed and aren't in ``commits`` go:
    they were rewritten or dropped. A commit already recorded keeps the Rem and run that
    first recorded it; ``landed_on`` marks each of ``commits`` landed there now. Returns
    how many commits are recorded for the branch.
    """
    listed: list[tuple[str, str]] = []
    for commit, when in commits:
        try:
            listed.append((commit, _utc(when)))
        except ValueError:
            continue
    hashes = [commit for commit, _ in listed]
    marks = ",".join("?" * len(hashes))
    db.execute(
        "DELETE FROM rem_commits WHERE repository=? AND branch=? AND landed_on IS NULL"
        + (f" AND hash NOT IN ({marks})" if hashes else ""),
        (repository, branch, *hashes),
    )
    at = _now()
    owner = rems.of(run)
    for commit, when in listed:
        db.execute(
            "INSERT INTO rem_commits VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(hash) DO UPDATE "
            "SET landed_on=coalesce(excluded.landed_on, landed_on), "
            "landed_at=coalesce(landed_at, excluded.landed_at)",
            (
                commit,
                repository,
                branch,
                owner,
                str(run.get("id") or ""),
                str(run.get("task_id") or ""),
                when,
                at,
                landed_on,
                at if landed_on else None,
            ),
        )
    return len(listed)


def labels(db: sqlite3.Connection, hashes: Iterable[str]) -> dict[str, str]:
    """The Rem of each of ``hashes`` that has a record; others are left out."""
    wanted = list(dict.fromkeys(str(h) for h in hashes))[:LABELS]
    found: dict[str, str] = {}
    for start in range(0, len(wanted), 500):
        chunk = wanted[start : start + 500]
        for commit, owner in db.execute(
            f"SELECT hash, rem_id FROM rem_commits WHERE hash IN ({','.join('?' * len(chunk))})",
            chunk,
        ):
            found[str(commit)] = str(owner)
    return found


def for_repository(db: sqlite3.Connection, repository: str) -> dict[str, str]:
    """The Rem of each recorded commit in ``repository``, the newest LABELS."""
    return {
        str(commit): str(owner)
        for commit, owner in db.execute(
            "SELECT hash, rem_id FROM rem_commits WHERE repository=? "
            "ORDER BY committed_at DESC LIMIT ?",
            (repository, LABELS),
        )
    }


def repository_of(path: str | Path) -> str | None:
    """The repository a project folder is in, as change worktrees record it, or None.

    The main checkout that owns the shared git folder, so a project opened from one of
    its worktrees reads the same records (``rem_home_worktree.plan_landing_worktree``).
    """
    from gofer.ui.rem_home_landing import _git

    folder = Path(path)
    if not folder.is_dir():
        return None
    top = (_git(folder, "rev-parse", "--show-toplevel") or "").strip()
    common = (_git(folder, "rev-parse", "--path-format=absolute", "--git-common-dir") or "").strip()
    if not top or not common:
        return None
    shared = Path(common)
    return str(shared.resolve().parent if shared.name == ".git" else Path(top).resolve())


def who(db: sqlite3.Connection, store: Any, owners: Iterable[str]) -> list[dict[str, Any]]:
    """Name and picture of each Rem in ``owners``; a removed one's from ``rems_former``."""
    current = {str(item["id"]): item for item in rems.everyone(db, store)}
    gone = rems.former(db, store)
    shown = []
    for owner in dict.fromkeys(owners):
        if owner in current:
            item = current[owner]
            shown.append({"id": owner, "name": item["name"], **rems.picture_fields(item)})
        elif isinstance(gone.get(owner), Mapping):
            item = gone[owner]
            shown.append(
                {
                    "id": owner,
                    "name": str(item.get("name") or owner),
                    **rems.picture_fields(item),
                    "removed": True,
                }
            )
    return shown


def _day(text: str, zone: Any) -> datetime:
    try:
        return datetime.combine(date.fromisoformat(text), time(), zone)
    except ValueError:
        raise RangeRefused("Give dates as YYYY-MM-DD.") from None


def date_range(
    since: str | None, until: str | None, *, clock: datetime | None = None
) -> tuple[datetime, datetime]:
    """The instants a read covers: from the start of ``since`` to the end of ``until``.

    Days are this computer's local days, both included. No ``until`` is today; no
    ``since`` is DEFAULT_DAYS days before ``until``'s day.
    """
    moment = (clock or datetime.now(UTC)).astimezone()
    zone = moment.tzinfo
    end = (
        _day(until.strip(), zone)
        if until and until.strip()
        else datetime.combine(moment.date(), time(), zone)
    ) + timedelta(days=1)
    start = (
        _day(since.strip(), zone) if since and since.strip() else end - timedelta(days=DEFAULT_DAYS)
    )
    if start >= end:
        raise RangeRefused("The start date must be on or before the end date.")
    if end - start > timedelta(days=MAX_DAYS):
        raise RangeRefused(f"Read at most {MAX_DAYS} days at a time.")
    return start, end


def landing_rates(
    db: sqlite3.Connection,
    store: Any,
    start: datetime,
    end: datetime,
    *,
    repository: str | None = None,
    branch: str | None = None,
) -> dict[str, Any]:
    """Per Rem: commits its tasks' runs made in ``[start, end)``, how many landed, and
    the landing rate (landed / commits, None without commits).

    By each commit's author time. ``branch`` counts only landings on that branch (such
    as dev); ``landed_on`` always splits the landed ones by branch. Every current Rem is
    listed, with zeros when it made none; a removed Rem only when it has commits.
    """
    where = "committed_at >= ? AND committed_at < ?"
    params: list[Any] = [_utc(start.isoformat()), _utc(end.isoformat())]
    if repository:
        where += " AND repository=?"
        params.append(repository)
    counts: dict[str, dict[str, Any]] = {}
    for owner, landed_on, count in db.execute(
        f"SELECT rem_id, landed_on, COUNT(*) FROM rem_commits WHERE {where} GROUP BY 1, 2",
        params,
    ):
        entry = counts.setdefault(str(owner), {"commits": 0, "landed": 0, "landed_on": {}})
        entry["commits"] += int(count)
        if landed_on:
            entry["landed_on"][str(landed_on)] = int(count)
            if branch is None or landed_on == branch:
                entry["landed"] += int(count)
    owners = [str(item["id"]) for item in rems.everyone(db, store)] + sorted(counts)
    listed = []
    for person in who(db, store, owners):
        entry = counts.get(person["id"], {"commits": 0, "landed": 0, "landed_on": {}})
        commits, landed = entry["commits"], entry["landed"]
        listed.append(
            {
                "rem_id": person["id"],
                "name": person["name"],
                **({"removed": True} if person.get("removed") else {}),
                "commits": commits,
                "landed": landed,
                "landing_rate": round(landed / commits, 3) if commits else None,
                "landed_on": entry["landed_on"],
            }
        )
    return {
        "since": start.date().isoformat(),
        "until": (end - timedelta(days=1)).date().isoformat(),
        "branch": branch,
        "repository": repository,
        "counted": "commits on Rem tasks' worktree branches that a review saw, by author "
        "time; landed means Raticode landed them",
        "rems": listed,
    }
