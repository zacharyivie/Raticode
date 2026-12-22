"""Each way a new decision entry is made saves the same entry, key for key.

The expected entries were captured from dev at d5acc3b5, before the five places that build
one shared a helper. A fixed clock keeps every time stamp the same.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from gofer.ui import rem_decisions as decisions
from gofer.ui.rem_decisions import DecisionConflict, DecisionRequest

STAMP = "2026-12-01T09:30:00+00:00"
EVIDENCE = [{"kind": "quote", "ref": "AGENTS.md", "excerpt": "run python3 scripts/check-dev.py"}]
ALTERNATIVES = [{"answer": "pytest -q", "why_not": "Skips lint and types"}]
# sha256 of the AGENTS.md the project fixture writes.
HASHES = {"AGENTS.md": "0269a0cf8f8c301d41a6fbf8ea480c52a1190848f57c5ffd9698c61ccdd11443"}
QUESTION = "How should Rem check that work here is sound?"


class Store:
    def __init__(self) -> None:
        self.settings: dict[str, Any] = {}

    def setting(self, db: Any, key: str) -> dict[str, Any]:
        copied: dict[str, Any] = json.loads(json.dumps(self.settings.get(key, {})))
        return copied

    def set_setting(self, db: Any, key: str, value: dict[str, Any]) -> None:
        self.settings[key] = json.loads(json.dumps(value))


def request(topic: str, answer: str) -> DecisionRequest:
    return DecisionRequest.model_validate(
        {
            "topic": topic,
            "question": QUESTION,
            "recommendation": {"answer": answer, "why": "AGENTS.md names it", "evidence": EVIDENCE},
            "alternatives": ALTERNATIVES,
        }
    )


def history(actor: str, action: str, note: str = "") -> dict[str, Any]:
    return {"at": STAMP, "actor": actor, "action": action, **({"note": note} if note else {})}


def record(**parts: Any) -> dict[str, Any]:
    empty = {"context": "", "options": "", "consequences": "", "check": ""}
    return {**empty, "applies_to": [], "forbids": [], "signals": [], **parts}


def test_every_new_entry_is_saved_with_the_same_keys_and_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(decisions, "now", lambda: STAMP)
    root = tmp_path / "app"
    root.mkdir()
    (root / "AGENTS.md").write_text("Before landing, run python3 scripts/check-dev.py\n")
    project = str(root.resolve())
    db, store = sqlite3.connect(":memory:"), Store()

    def saved(identity: str) -> dict[str, Any]:
        return next(i for i in decisions.read(db, store)["items"] if i["id"] == identity)

    # Rem asks: a card for the user, then one Rem decides itself in auto mode.
    decisions.file_request(
        db,
        store,
        request("checks.fast", "python3 scripts/check-dev.py"),
        project=project,
        decides_alone=False,
        source={"run_id": "run-1", "via": "worker", "empty": ""},
    )
    assert saved("D-1") == {
        "id": "D-1",
        "project": project,
        "topic": "checks.fast",
        "question": QUESTION,
        "answer": "python3 scripts/check-dev.py",
        "recommended": "python3 scripts/check-dev.py",
        "why": "AGENTS.md names it",
        "evidence": EVIDENCE,
        "alternatives": ALTERNATIVES,
        "remember_as": "fact",
        "reversible": True,
        "tried": "",
        "status": "pending",
        "decided_by": None,
        "decided_at": None,
        "source": {"run_id": "run-1", "via": "worker"},
        "asked_by": ["run-1"],
        "evidence_hashes": HASHES,
        "failures": 0,
        "created_at": STAMP,
        "updated_at": STAMP,
        "history": [history("rem", "requested")],
    }
    decisions.file_request(
        db,
        store,
        request("branch.integration", "dev"),
        project=project,
        decides_alone=True,
        source={"run_id": "run-2", "via": "scan"},
        plan="P-1",
    )
    assert saved("D-2") == {
        "id": "D-2",
        "project": project,
        "topic": "branch.integration",
        "question": QUESTION,
        "answer": "dev",
        "recommended": "dev",
        "why": "AGENTS.md names it",
        "evidence": EVIDENCE,
        "alternatives": ALTERNATIVES,
        "remember_as": "fact",
        "reversible": True,
        "tried": "",
        # A plan question always waits for the user.
        "status": "pending",
        "decided_by": None,
        "decided_at": None,
        "source": {"run_id": "run-2", "via": "scan"},
        "asked_by": ["run-2"],
        "evidence_hashes": HASHES,
        "failures": 0,
        "created_at": STAMP,
        "updated_at": STAMP,
        "plan": "P-1",
        "history": [history("rem", "requested")],
    }
    decisions.change(db, store, {"action": "forget", "id": "D-2"}, actor="user")
    decisions.file_request(
        db,
        store,
        request("branch.integration", "dev"),
        project=project,
        decides_alone=True,
        source={"run_id": "run-2", "via": "scan"},
    )
    assert saved("D-3") == {
        "id": "D-3",
        "project": project,
        "topic": "branch.integration",
        "question": QUESTION,
        "answer": "dev",
        "recommended": "dev",
        "why": "AGENTS.md names it",
        "evidence": EVIDENCE,
        "alternatives": ALTERNATIVES,
        "remember_as": "fact",
        "reversible": True,
        "tried": "",
        "status": "provisional",
        "decided_by": "rem",
        "decided_at": STAMP,
        "source": {"run_id": "run-2", "via": "scan"},
        "asked_by": ["run-2"],
        "evidence_hashes": HASHES,
        "failures": 0,
        "created_at": STAMP,
        "updated_at": STAMP,
        "history": [history("rem", "provisional")],
    }
    # Rem asks with no project: remembered as a memory, and no files to hash.
    decisions.file_request(db, store, request("tone", "Short"), project=None, decides_alone=False)
    assert saved("D-4") == {
        "id": "D-4",
        "project": None,
        "topic": "tone",
        "question": QUESTION,
        "answer": "Short",
        "recommended": "Short",
        "why": "AGENTS.md names it",
        "evidence": EVIDENCE,
        "alternatives": ALTERNATIVES,
        "remember_as": "memory",
        "reversible": True,
        "tried": "",
        "status": "pending",
        "decided_by": None,
        "decided_at": None,
        "source": {},
        "asked_by": [],
        "evidence_hashes": {},
        "failures": 0,
        "created_at": STAMP,
        "updated_at": STAMP,
        "history": [history("rem", "requested")],
    }
    decisions.change(db, store, {"action": "use", "id": "D-1"}, actor="user")

    # The user adds a record and a fact.
    decisions.change(
        db,
        store,
        {
            "action": "add",
            "project": project,
            "remember_as": "record",
            "question": "Which database?",
            "answer": "SQLite",
            "why": "One file",
            "applies_to": ["src/db/**"],
        },
        actor="user",
        source="chat",
    )
    assert saved("D-5") == {
        "id": "D-5",
        "project": project,
        "topic": "adr:which-database",
        "question": "Which database?",
        "answer": "SQLite",
        "recommended": "",
        "why": "One file",
        "evidence": [],
        "alternatives": [],
        "remember_as": "record",
        "record": record(applies_to=["src/db/**"]),
        "reversible": True,
        "tried": "",
        "status": "confirmed",
        "decided_by": "user",
        "decided_at": STAMP,
        "source": {"via": "chat"},
        "asked_by": [],
        "evidence_hashes": {},
        "failures": 0,
        "created_at": STAMP,
        "updated_at": STAMP,
        "history": [history("user", "added", "chat")],
    }
    decisions.change(
        db,
        store,
        {"action": "add", "topic": "style.indent", "answer": "Tabs", "project": project},
        actor="user",
    )
    assert saved("D-6") == {
        "id": "D-6",
        "project": project,
        "topic": "style.indent",
        "question": "style.indent",
        "answer": "Tabs",
        "recommended": "",
        "why": "",
        "evidence": [],
        "alternatives": [],
        "remember_as": "fact",
        "reversible": True,
        "tried": "",
        "status": "confirmed",
        "decided_by": "user",
        "decided_at": STAMP,
        "source": {"via": "user"},
        "asked_by": [],
        "evidence_hashes": {},
        "failures": 0,
        "created_at": STAMP,
        "updated_at": STAMP,
        "history": [history("user", "added", "user")],
    }
    # Adding a decision for a topic in force replaces it.
    decisions.change(
        db,
        store,
        {"action": "add", "topic": "style.indent", "answer": "Spaces", "question": "Indent?"},
        actor="user",
    )
    assert saved("D-7") == {
        "id": "D-7",
        "project": None,
        "topic": "style.indent",
        "question": "Indent?",
        "answer": "Spaces",
        "recommended": "",
        "why": "",
        "evidence": [],
        "alternatives": [],
        "remember_as": "memory",
        "reversible": True,
        "tried": "",
        "status": "confirmed",
        "decided_by": "user",
        "decided_at": STAMP,
        "source": {"via": "user"},
        "asked_by": [],
        "evidence_hashes": {},
        "failures": 0,
        "created_at": STAMP,
        "updated_at": STAMP,
        "history": [history("user", "added", "user")],
    }

    # A conflict found between a record and a fact: the fix keeps the record's parts.
    decisions.file_conflict(
        db,
        store,
        DecisionConflict.model_validate(
            {
                "ids": ["D-5", "D-6"],
                "why": "One says tabs, the other a database.",
                "fix": {"answer": "Four spaces", "why": "Matches the code"},
            }
        ),
        project=project,
        source={"run_id": "run-3"},
    )
    assert saved("D-8") == {
        "id": "D-8",
        "project": project,
        "topic": "conflict:d-5-d-6",
        "question": "These decisions conflict: D-5, D-6. Replace them with one?",
        "answer": "Four spaces",
        "recommended": "Four spaces",
        "why": "Matches the code",
        "evidence": [],
        "alternatives": [],
        "remember_as": "record",
        "record": record(applies_to=["src/db/**"]),
        "reversible": False,
        "tried": "",
        "conflict": "One says tabs, the other a database.",
        "supersedes_all": ["D-5", "D-6"],
        "status": "pending",
        "decided_by": None,
        "decided_at": None,
        "source": {"run_id": "run-3"},
        "asked_by": ["run-3"],
        "evidence_hashes": {},
        "failures": 0,
        "created_at": STAMP,
        "updated_at": STAMP,
        "history": [history("rem", "conflict found", "D-5, D-6")],
    }
    # A conflict between two facts, with its own question.
    decisions.file_conflict(
        db,
        store,
        DecisionConflict.model_validate(
            {
                "ids": ["D-1", "D-3", "D-404"],
                "why": "The check runs on a branch nobody lands on.",
                "fix": {"question": "Land on dev and check it?", "answer": "Yes"},
            }
        ),
        project=project,
    )
    assert saved("D-9") == {
        "id": "D-9",
        "project": project,
        "topic": "conflict:d-1-d-3",
        "question": "Land on dev and check it?",
        "answer": "Yes",
        "recommended": "Yes",
        "why": "The check runs on a branch nobody lands on.",
        "evidence": [],
        "alternatives": [],
        "remember_as": "fact",
        "reversible": False,
        "tried": "",
        "conflict": "The check runs on a branch nobody lands on.",
        "supersedes_all": ["D-1", "D-3"],
        "status": "pending",
        "decided_by": None,
        "decided_at": None,
        "source": {},
        "asked_by": [],
        "evidence_hashes": {},
        "failures": 0,
        "created_at": STAMP,
        "updated_at": STAMP,
        "history": [history("rem", "conflict found", "D-1, D-3")],
    }

    # The user replaces a record and a fact.
    decisions.change(
        db,
        store,
        {
            "action": "replace",
            "id": "D-5",
            "answer": "Postgres",
            "note": "scale",
            "forbids": ["src/sqlite/**"],
        },
        actor="user",
    )
    assert saved("D-10") == {
        "id": "D-10",
        "project": project,
        "topic": "adr:which-database",
        "question": "Which database?",
        "answer": "Postgres",
        "recommended": "",
        "why": "",
        "evidence": [],
        "alternatives": [],
        "remember_as": "record",
        "record": record(applies_to=["src/db/**"], forbids=["src/sqlite/**"]),
        "reversible": True,
        "tried": "",
        "status": "confirmed",
        "decided_by": "user",
        "decided_at": STAMP,
        "source": {"via": "user"},
        "asked_by": [],
        "evidence_hashes": {},
        "failures": 0,
        "created_at": STAMP,
        "updated_at": STAMP,
        "supersedes": "D-5",
        "history": [history("user", "added", "scale")],
    }
    decisions.change(
        db,
        store,
        {
            "action": "replace",
            "id": "D-3",
            "answer": "main",
            "question": "Where does work land?",
            "why": "Releases ship from it",
        },
        actor="user",
        source="phone",
    )
    assert saved("D-11") == {
        "id": "D-11",
        "project": project,
        "topic": "branch.integration",
        "question": "Where does work land?",
        "answer": "main",
        "recommended": "",
        "why": "Releases ship from it",
        "evidence": [],
        "alternatives": [],
        "remember_as": "fact",
        "reversible": True,
        "tried": "",
        "status": "confirmed",
        "decided_by": "user",
        "decided_at": STAMP,
        "source": {"via": "phone"},
        "asked_by": [],
        "evidence_hashes": {},
        "failures": 0,
        "created_at": STAMP,
        "updated_at": STAMP,
        "supersedes": "D-3",
        "history": [history("user", "added", "phone")],
    }

    # The user asks again: without a scan's offer, then with one, then for a record.
    decisions.change(db, store, {"action": "reopen", "id": "D-1"}, actor="user")
    assert saved("D-12") == {
        "id": "D-12",
        "project": project,
        "topic": "checks.fast",
        "question": QUESTION,
        "answer": "",
        "recommended": "",
        "why": "",
        "evidence": [],
        "alternatives": [],
        "remember_as": "fact",
        "reversible": True,
        "tried": "",
        "status": "pending",
        "decided_by": None,
        "decided_at": None,
        "source": {"via": "user"},
        "asked_by": [],
        "evidence_hashes": {},
        "failures": 0,
        "created_at": STAMP,
        "updated_at": STAMP,
        "supersedes": "D-1",
        "reopened": "You asked again.",
        "asked_again": True,
        "current_answer": "python3 scripts/check-dev.py",
        "history": [history("user", "requested", "You asked again.")],
    }
    decisions.change(
        db,
        store,
        {"action": "reopen", "id": "D-11"},
        actor="user",
        offer=request("branch.integration", "trunk"),
    )
    assert saved("D-13") == {
        "id": "D-13",
        "project": project,
        "topic": "branch.integration",
        "question": "Where does work land?",
        "answer": "trunk",
        "recommended": "trunk",
        "why": "AGENTS.md names it",
        "evidence": EVIDENCE,
        "alternatives": ALTERNATIVES,
        "remember_as": "fact",
        "reversible": True,
        "tried": "",
        # Three cards already wait in the project, so this one waits its turn.
        "status": "queued",
        "decided_by": None,
        "decided_at": None,
        "source": {"via": "user"},
        "asked_by": [],
        "evidence_hashes": HASHES,
        "failures": 0,
        "created_at": STAMP,
        "updated_at": STAMP,
        "supersedes": "D-11",
        "reopened": "You asked again.",
        "asked_again": True,
        "current_answer": "main",
        "fresh": True,
        "history": [history("user", "queued", "You asked again.")],
    }
    decisions.change(db, store, {"action": "reopen", "id": "D-10"}, actor="user", source="cli")
    assert saved("D-14") == {
        "id": "D-14",
        "project": project,
        "topic": "adr:which-database",
        "question": "Which database?",
        "answer": "",
        "recommended": "",
        "why": "",
        "evidence": [],
        "alternatives": [],
        "remember_as": "record",
        "record": record(applies_to=["src/db/**"], forbids=["src/sqlite/**"]),
        "reversible": True,
        "tried": "",
        "status": "queued",
        "decided_by": None,
        "decided_at": None,
        "source": {"via": "cli"},
        "asked_by": [],
        "evidence_hashes": {},
        "failures": 0,
        "created_at": STAMP,
        "updated_at": STAMP,
        "supersedes": "D-10",
        "reopened": "You asked again.",
        "asked_again": True,
        "current_answer": "Postgres",
        "history": [history("user", "queued", "You asked again.")],
    }
    assert decisions.read(db, store)["next_number"] == 15
