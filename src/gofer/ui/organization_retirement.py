"""One-time export and removal of the retired Organizations feature's data.

Organizations was removed; several Rems replace it. On the first start of a
version without it, Raticode writes everything the organizations database held
to ``organizations-export-<date>/`` in the data folder, as JSON per table plus a
readable Markdown summary of each organization and its tickets, and only then
deletes the database, its audit anchors and the worker folders. A failed export
leaves every file in place, so nothing is lost, and the next start tries again.
"""

from __future__ import annotations

import json
import logging
import shutil
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from gofer.core.sqlite_busy import read_only_store
from gofer.utils.process import run_repository_git

log = logging.getLogger(__name__)

DATABASE = "organizations.sqlite3"
EXPORT_PREFIX = "organizations-export-"
MARKER = "export.json"
# Files and folders only Organizations wrote, removed after a complete export.
LEFTOVERS = (
    "organization-audit-anchors.jsonl",
    "organization-repositories",
    "organization-shared-worktrees",
    "organization-worktrees",
    "organization-runs",
    "organization-skills",
)


def _decode(value: Any) -> Any:
    """A JSON text column as its value, anything else unchanged."""
    if isinstance(value, str) and value[:1] in "{[":
        try:
            return json.loads(value)
        except ValueError:
            return value
    if isinstance(value, bytes):
        return value.hex()
    return value


def _tables(db: sqlite3.Connection) -> list[str]:
    rows = db.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
        "ORDER BY name"
    ).fetchall()
    return [str(row[0]) for row in rows]


def _rows(db: sqlite3.Connection, table: str) -> list[dict[str, Any]]:
    cursor = db.execute(f'SELECT * FROM "{table}"')  # noqa: S608 - names come from sqlite_master
    names = [column[0] for column in cursor.description or ()]
    return [
        {name: _decode(value) for name, value in zip(names, row, strict=True)} for row in cursor
    ]


def _object(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _summary(tables: dict[str, list[dict[str, Any]]]) -> str:
    """Markdown listing each organization, its workers and its tickets."""
    tickets: dict[str, list[dict[str, Any]]] = {}
    for row in tables.get("organization_tasks", []):
        tickets.setdefault(str(row.get("organization")), []).append(row)
    comments: dict[tuple[str, str], int] = {}
    for row in tables.get("organization_comments", []):
        key = (str(row.get("organization")), str(row.get("task")))
        comments[key] = comments.get(key, 0) + 1
    lines = ["# Organizations export", ""]
    lines.append(
        "Organizations was removed from Raticode and replaced by several Rems. "
        "This folder keeps everything its database held: one JSON file per table "
        "and this summary."
    )
    lines.append("")
    for org in tables.get("organizations", []):
        oid = str(org.get("id"))
        config = _object(org.get("config"))
        runtime = _object(org.get("runtime"))
        name = str(config.get("name") or oid)
        lines += [f"## {name}", "", f"- Id: `{oid}`", f"- Project: `{org.get('project')}`"]
        if runtime.get("archived"):
            lines.append("- Archived")
        workers = config.get("employees") or []
        if workers:
            lines.append(f"- Workers: {len(workers)}")
            for worker in workers:
                if isinstance(worker, dict):
                    role = worker.get("title") or worker.get("role") or ""
                    label = worker.get("name") or worker.get("id")
                    lines.append(f"  - {label}" + (f", {role}" if role else ""))
        rows = sorted(tickets.get(oid, []), key=lambda row: str(row.get("id")))
        lines += ["", f"### Tickets ({len(rows)})", ""]
        for row in rows:
            body = _object(row.get("body"))
            title = str(body.get("title") or body.get("key") or row.get("id")).replace("\n", " ")
            shown = body.get("key") or row.get("id")
            count = comments.get((oid, str(row.get("id"))), 0)
            extra = f", {count} comments" if count else ""
            lines.append(
                f"- `{shown}` {title} ({row.get('status')}, "
                f"assignee {row.get('assignee') or 'none'}{extra})"
            )
        lines.append("")
    return "\n".join(lines) + "\n"


def _existing_export(data_dir: Path) -> Path | None:
    for folder in sorted(data_dir.glob(f"{EXPORT_PREFIX}*")):
        marker = folder / MARKER
        if marker.is_file():
            try:
                if json.loads(marker.read_text(encoding="utf-8")).get("complete"):
                    return folder
            except (OSError, ValueError):
                continue
    return None


def export_organizations(data_dir: Path, *, today: str | None = None) -> Path | None:
    """Write the organizations database to an export folder and return it.

    Returns the existing complete export when there is one, and None when there
    is no database to export. The database is opened read-only.
    """
    database = data_dir / DATABASE
    existing = _existing_export(data_dir)
    if existing is not None:
        return existing
    opened = read_only_store(database, timeout=30)
    if opened is None:
        return None
    with closing(opened) as db:
        tables = {table: _rows(db, table) for table in _tables(db)}
    stamp = today or datetime.now(UTC).date().isoformat()
    folder = data_dir / f"{EXPORT_PREFIX}{stamp}"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    for table, rows in tables.items():
        (folder / f"{table}.json").write_text(
            json.dumps(rows, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8"
        )
    (folder / "README.md").write_text(_summary(tables), encoding="utf-8")
    counts = {table: len(rows) for table, rows in tables.items()}
    (folder / MARKER).write_text(
        json.dumps(
            {
                "complete": True,
                "exportedAt": datetime.now(UTC).isoformat(),
                "source": str(database),
                "rows": counts,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return folder


def _project_roots(folder: Path) -> set[Path]:
    """Projects whose organizations had worktrees, read from the export."""
    roots: set[Path] = set()
    try:
        rows = json.loads((folder / "organizations.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return roots
    for row in rows if isinstance(rows, list) else []:
        project = row.get("project") if isinstance(row, dict) else None
        if isinstance(project, str) and Path(project).is_dir():
            roots.add(Path(project))
    return roots


def retire_organizations(data_dir: Path) -> Path | None:
    """Export the organizations data once, then delete it. Never raises.

    Returns the export folder when one exists. Deleting happens only after a
    complete export, so a failure keeps the data for the next start.
    """
    try:
        if not (data_dir / DATABASE).exists() and not any(
            (data_dir / name).exists() for name in LEFTOVERS
        ):
            return _existing_export(data_dir)
        folder = export_organizations(data_dir)
        if folder is None and (data_dir / DATABASE).exists():
            return None
        for suffix in ("", "-wal", "-shm", "-journal"):
            (data_dir / f"{DATABASE}{suffix}").unlink(missing_ok=True)
        for name in LEFTOVERS:
            path = data_dir / name
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
            elif path.exists():
                path.unlink(missing_ok=True)
        # Worker worktrees lived in the data folder; drop their records from each
        # project's git so `git worktree list` stops naming missing folders.
        for root in _project_roots(folder) if folder else set():
            run_repository_git(root, "worktree", "prune", timeout=30, text=True)
        return folder
    except Exception:  # noqa: BLE001 - startup must go on; the data stays for next time
        log.exception("Couldn't export and remove the old Organizations data")
        return None
