"""The retired Organizations data is exported once, then deleted."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from gofer.ui.organization_retirement import export_organizations, retire_organizations


def _database(data_dir: Path) -> Path:
    path = data_dir / "organizations.sqlite3"
    with closing(sqlite3.connect(path)) as db:
        db.executescript(
            """
            CREATE TABLE organizations (id TEXT PRIMARY KEY, project TEXT NOT NULL,
                revision INTEGER NOT NULL, config TEXT NOT NULL, runtime TEXT NOT NULL);
            CREATE TABLE organization_tasks (organization TEXT NOT NULL, id TEXT NOT NULL,
                status TEXT NOT NULL, assignee TEXT, project TEXT, body TEXT NOT NULL,
                PRIMARY KEY(organization, id));
            CREATE TABLE organization_comments (organization TEXT NOT NULL, task TEXT NOT NULL,
                position INTEGER NOT NULL, body TEXT NOT NULL,
                PRIMARY KEY(organization, task, position));
            """
        )
        config = {"name": "Paper Desk", "employees": [{"id": "lead", "name": "Ada"}]}
        db.execute(
            "INSERT INTO organizations VALUES ('o1', ?, 3, ?, ?)",
            (str(data_dir), json.dumps(config), json.dumps({"archived": True})),
        )
        for number in range(2):
            db.execute(
                "INSERT INTO organization_tasks VALUES ('o1', ?, 'backlog', 'lead', NULL, ?)",
                (f"t{number}", json.dumps({"title": f"Ticket {number}"})),
            )
        db.execute("INSERT INTO organization_comments VALUES ('o1', 't0', 0, '{\"text\": \"hi\"}')")
        db.commit()
    return path


def test_export_then_delete_keeps_every_row(tmp_path: Path) -> None:
    database = _database(tmp_path)
    (tmp_path / "organization-audit-anchors.jsonl").write_text("{}\n")
    worktrees = tmp_path / "organization-worktrees" / "o1"
    worktrees.mkdir(parents=True)
    (worktrees / "file.txt").write_text("x")
    (tmp_path / "rem-home.sqlite3").write_text("keep")

    folder = retire_organizations(tmp_path)

    assert folder is not None and folder.name.startswith("organizations-export-")
    assert not database.exists()
    assert not (tmp_path / "organization-audit-anchors.jsonl").exists()
    assert not (tmp_path / "organization-worktrees").exists()
    assert (tmp_path / "rem-home.sqlite3").read_text() == "keep"
    marker = json.loads((folder / "export.json").read_text())
    assert marker["complete"] is True
    assert marker["rows"] == {
        "organization_comments": 1,
        "organization_tasks": 2,
        "organizations": 1,
    }
    tickets = json.loads((folder / "organization_tasks.json").read_text())
    assert {row["body"]["title"] for row in tickets} == {"Ticket 0", "Ticket 1"}
    summary = (folder / "README.md").read_text()
    assert "## Paper Desk" in summary and "Archived" in summary and "Ticket 1" in summary
    assert "1 comments" in summary

    # A second start finds the export and has nothing left to delete.
    assert retire_organizations(tmp_path) == folder


def test_failed_export_keeps_the_database(tmp_path: Path) -> None:
    database = tmp_path / "organizations.sqlite3"
    database.write_bytes(b"not a database at all, just bytes" * 10)

    assert retire_organizations(tmp_path) is None
    assert database.exists()


def test_existing_complete_export_is_reused(tmp_path: Path) -> None:
    _database(tmp_path)
    first = export_organizations(tmp_path, today="2026-12-03")
    second = export_organizations(tmp_path, today="2026-12-04")
    assert first == second == tmp_path / "organizations-export-2026-12-03"


def test_nothing_to_do_without_organizations_data(tmp_path: Path) -> None:
    before = sorted(tmp_path.iterdir())
    assert retire_organizations(tmp_path) is None
    assert sorted(tmp_path.iterdir()) == before
