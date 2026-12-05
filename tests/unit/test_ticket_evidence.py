"""A ticket's Evidence lists the files its workers linked in their replies, without a model."""

import json
import threading
from pathlib import Path
from typing import Any

from gofer.ui import rem_ticket_evidence as evidence
from tests.unit.test_device_application import application as application
from tests.unit.test_device_desktop_control import phone as phone
from tests.unit.test_rem_kanban import add, at, settle, tick, ticket
from tests.unit.test_rem_kanban import board as board
from tests.unit.test_rem_kanban import linked as linked


def worker_files(project: Path) -> tuple[dict[str, Path], str]:
    """Files a worker's reply links, and the reply: two real files, linked twice, and
    links that get no tile (a folder, a missing file, a secret-looking file, a web page)."""
    shots = project / "shots"
    shots.mkdir()
    files = {
        "shot": shots / "after fix.png",
        "log": project / "check.log",
        "secret": project / ".env",
    }
    files["shot"].write_bytes(b"\x89PNG\r\n\x1a\n")
    files["log"].write_text("1 passed\n")
    files["secret"].write_text("TOKEN=x\n")
    reply = "\n".join(
        [
            f"Fixed. [Screenshot](<{files['shot']}>) and [log](<{files['log']}>).",
            f"Again: [the screenshot](<{files['shot']}>).",
            f"[Folder](<{shots}>) [Gone](<{project / 'gone.png'}>) [Env](<{files['secret']}>)",
            "[Docs](https://raticode.dev/docs/)",
        ]
    )
    return files, reply


def read(home: Any, title: str) -> dict[str, Any]:
    found = ticket(home, title)
    view: dict[str, Any] = home.kanban.timeline({"ticket_id": found["ticket_id"], "scope": "rem"})
    return view


def stored_rows(home: Any) -> list[dict[str, Any]]:
    with home.store.read() as db:
        return [json.loads(r[0]) for r in db.execute("SELECT body FROM kanban_evidence")]


def test_a_tickets_evidence_lists_the_files_its_worker_linked_without_a_model(board, monkeypatch):
    home, fake, project = board
    # Workers run in their own threads; anything the board itself asked a model would be
    # asked from this one: a worker's provider, or Rem's own model.
    asked: list[str] = []
    provider = type(fake).__call__

    def watched(self: Any, **kwargs: Any) -> Any:
        if threading.current_thread() is threading.main_thread():
            asked.append("provider")
        return provider(self, **kwargs)

    monkeypatch.setattr(type(fake), "__call__", watched)
    generate = home.generate

    def rem_model(*args: Any, **kwargs: Any) -> Any:
        if threading.current_thread() is threading.main_thread():
            asked.append("rem")
        return generate(*args, **kwargs)

    home.generate = rem_model
    files, reply = worker_files(project)
    fake.answers["Ship it"] = reply
    add(home, "Ship it")
    at(home, 15)
    tick(home)
    settle(home, "Ship it")
    done = ticket(home, "Ship it")
    # Gathered when the run moved the ticket, before anyone opened it.
    assert {r["path"] for r in stored_rows(home)} == {str(files["shot"]), str(files["log"])}
    assert asked == []
    view = read(home, "Ship it")
    shown = view["evidence_files"]
    # Once per path; folders, missing files, protected files and web pages get no tile.
    assert sorted(f["name"] for f in shown) == ["after fix.png", "check.log"]
    for item in shown:
        assert item["run_id"] == done["run_id"] and item["thread_id"] == done["thread_id"]
        assert item["at"] and item["author"] == "Worker" and item["missing"] is False
        assert item["message_id"] and item["id"] == evidence.entry_id(item["path"])
        assert item["href"] == item["path"]
    # Reading it asked no model anything.
    assert asked == []

    # A file deleted later stays listed, marked missing.
    files["log"].unlink()
    after = {f["name"]: f["missing"] for f in read(home, "Ship it")["evidence_files"]}
    assert after == {"after fix.png": False, "check.log": True}

    # A ticket worked on before Raticode kept evidence fills in the first time it's read.
    with home.store.connect() as db:
        db.execute("DELETE FROM kanban_evidence")
        db.execute("DELETE FROM kanban_evidence_marks")
    again = {f["name"]: f["missing"] for f in read(home, "Ship it")["evidence_files"]}
    # Link checks are cached for half a minute, so the deleted file may come back, marked.
    assert again in ({"after fix.png": False}, {"after fix.png": False, "check.log": True})
    assert asked == []


def test_a_ticket_with_no_linked_files_has_an_empty_evidence_list(board):
    home, fake, _ = board
    fake.answers["Plain"] = "Finished with no files."
    add(home, "Plain")
    at(home, 15)
    settle(home, "Plain")
    assert read(home, "Plain")["evidence_files"] == []


def test_the_phone_lists_evidence_and_opens_only_files_the_ticket_names(linked, tmp_path):
    _, _, _, send, home, fake = linked
    project = Path(ticket_project(home))
    files, reply = worker_files(project)
    outside = tmp_path / "elsewhere.txt"
    outside.write_text("not in an open folder\n")
    fake.answers["Phone"] = reply + f"\n[Elsewhere](<{outside}>)"
    created = add(home, "Phone")
    at(home, 15)
    settle(home, "Phone")
    value = send(
        "desktop.read",
        "kanban.timeline",
        {"ticket_id": created["id"], "scope": "rem", "organization_id": ""},
    )["value"]
    tiles = {f["name"]: f for f in value["evidence_files"]}
    assert sorted(tiles) == ["after fix.png", "check.log", "elsewhere.txt"]
    # What a tile shows and what opens it; the phone is never told the stored path field.
    assert set(tiles["check.log"]) == {"id", "name", "size", "href", "at", "author", "missing"}

    def tap(name: str, **change: Any) -> dict[str, Any]:
        params = {
            "source": "ticket",
            "ticket_id": created["id"],
            "scope": "rem",
            "organization_id": "",
            "message_id": tiles[name]["id"],
            "href": tiles[name]["href"],
            **change,
        }
        answer: dict[str, Any] = send("desktop.action", "files.link", params)
        return answer

    opened = tap("check.log")
    assert opened["ok"], opened
    assert opened["value"]["name"] == "check.log"
    # Only a file this ticket's evidence names, by its ID and the same link.
    assert tap("check.log", message_id="0" * 20)["code"] == "not_found"
    assert tap("check.log", href=str(files["secret"]))["code"] == "not_found"
    # A linked file outside the open folders is listed but stays on the desktop.
    assert tap("elsewhere.txt")["code"] == "unauthorized"
    assert tap("check.log", scope="nowhere")["code"] == "invalid"


def ticket_project(home: Any) -> str:
    with home.store.read() as db:
        config = home.store.setting(db, "config")
    return str(config["projects"][0]["root"])


# Collected as replies are saved -------------------------------------------------------------


def test_a_file_a_worker_links_then_deletes_before_the_ticket_opens_stays_listed(board):
    from tests.unit.test_ticket_timeline import begin

    home, _, project = board
    run = begin(home, "Shot")
    shot = project / "shot.png"
    shot.write_bytes(b"\x89PNG\r\n\x1a\n")
    # The worker's reply is saved while its run still works; nothing reads the ticket yet.
    home.store.append_thread(
        run["thread_id"],
        {
            "id": "reply-1",
            "role": "assistant",
            "kind": "final",
            "worker_role": "execute",
            "completedAt": "2026-11-28T10:00:00+00:00",
            "body": f"Before the fix: [screenshot](<{shot}>)",
        },
    )
    # Thoughts and instructions never count, whatever they link.
    home.store.append_thread(
        run["thread_id"],
        {"id": "t-1", "role": "assistant", "kind": "thought", "body": f"[x](<{project}/a.txt>)"},
    )
    shot.unlink()
    shown = read(home, "Shot")["evidence_files"]
    assert [(f["name"], f["missing"], f["run_id"], f["message_id"]) for f in shown] == [
        ("shot.png", True, run["id"], "reply-1")
    ]
    assert shown[0]["at"] == "2026-11-28T10:00:00+00:00" and shown[0]["author"] == "Worker"
