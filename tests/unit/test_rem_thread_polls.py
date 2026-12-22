"""Conditional GETs of a worker thread, including writes outside the polling backend."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from gofer.ui import file_mentions, server
from gofer.ui.headless import AgentTokenStore
from gofer.ui.rem_home_store import RemHomeStore
from gofer.ui.server import rem_poll_result
from tests.unit.test_rem_home_api import api as api

PATH = "/api/rem/threads/worker"


def _worker(store: RemHomeStore) -> None:
    with store.connect() as db:
        store.put(
            db,
            "runs",
            {
                "id": "run",
                "task_id": "task",
                "occurrence": "once",
                "state": "executing",
                "active_thread_id": "worker",
                "active_turn_id": "turn",
            },
        )
        store.put(
            db,
            "threads",
            {"id": "worker", "managedRunId": "run", "title": "Work", "resources": {"tools": []}},
        )


def test_matching_poll_skips_decoding_ten_thousand_thoughts(api, monkeypatch):
    request, service = api
    _worker(service.store)
    service.store.append_threads(
        "worker",
        [
            {"id": str(n), "role": "assistant", "kind": "thought", "body": f"Step {n}"}
            for n in range(10_000)
        ],
    )
    decoded = 0
    loads = json.loads

    def counted(*args, **kwargs):
        nonlocal decoded
        value = loads(*args, **kwargs)
        if isinstance(value, dict) and value.get("kind") == "thought":
            decoded += 1
        return value

    monkeypatch.setattr(json, "loads", counted)
    first = request("GET", PATH).json()
    assert len(first["messages"]) == decoded == 10_000
    version = first.pop("version")
    assert rem_poll_result(first, "")["version"] == version

    # A different worker can keep writing while this one is quiet.
    service.store.append_thread("other", {"id": "other", "body": "Still working"})
    for _ in range(2):
        assert request("GET", PATH, headers={"X-Gofer-Known": version}).json() == {
            "unchanged": True,
            "version": version,
        }
    assert decoded == 10_000


def test_thread_polls_follow_edits_deletes_metadata_and_the_active_run(api):
    request, service = api
    _worker(service.store)
    writer = RemHomeStore(service.data_dir)
    previous = request("GET", PATH).json()
    assert previous["running"] and previous["activeTurn"] == "turn"

    def changed() -> dict[str, Any]:
        nonlocal previous
        current: dict[str, Any] = request("GET", f"{PATH}?known={previous['version']}").json()
        assert current["version"] != previous["version"]
        previous = current
        return current

    writer.append_thread("worker", {"id": "a", "role": "user", "body": "First"})
    assert changed()["messages"][0]["sender"] == "user"
    writer.append_thread("worker", {"id": "b", "body": "Last"})
    assert len(changed()["messages"]) == 2
    writer.append_thread("worker", {"id": "a", "role": "user", "body": "Fixed"})
    assert [m["body"] for m in changed()["messages"]] == ["Fixed", "Last"]
    with writer.connect() as db:
        db.execute("DELETE FROM thread_messages WHERE id='a'")
    assert changed()["messages"] == [{"id": "b", "body": "Last"}]
    with writer.connect() as db:
        db.execute("UPDATE threads SET body=json_set(body,'$.title','Edited')")
    assert changed()["metadata"]["title"] == "Edited"
    with writer.connect() as db:
        db.execute("UPDATE runs SET body=json_set(body,'$.active_turn_id','next')")
    assert changed()["activeTurn"] == "next"
    with writer.connect() as db:
        run = writer.get(db, "runs", "run")
        run.update(state="succeeded", active_thread_id=None, active_turn_id=None)
        writer.put(db, "runs", run)
    finished = changed()
    assert finished["running"] is False and finished["activeTurn"] is None
    with writer.connect() as db:
        db.execute("DELETE FROM threads WHERE id='worker'")
    assert request("GET", f"{PATH}?known={finished['version']}").status == 404


def test_thread_poll_rechecks_missing_and_removed_attachments(api, tmp_path: Path, monkeypatch):
    request, service = api
    _worker(service.store)
    now = 0
    monkeypatch.setattr(file_mentions, "time", SimpleNamespace(monotonic=lambda: now))
    path = tmp_path / "output.txt"
    service.store.append_thread(
        "worker",
        {"id": "a", "role": "assistant", "body": "Done", "details": f"[log](<{path}>)"},
    )
    missing = request("GET", PATH).json()
    assert "linked_files" not in missing["messages"][0]
    path.write_bytes(b"ok")
    now += file_mentions._FRESH_SECONDS
    present = request("GET", f"{PATH}?known={missing['version']}").json()
    assert present["messages"][0]["linked_files"][0]["size"] == 2
    path.unlink()
    now += file_mentions._FRESH_SECONDS
    assert request("GET", f"{PATH}?known={present['version']}").json() == missing


def test_thread_poll_versions_are_specific_to_agent_access(api):
    request, service = api
    _worker(service.store)
    response = request("GET", PATH)
    owner = response.json()
    assert "resources" in owner["metadata"]
    tokens = AgentTokenStore(service.data_dir)
    response.server.agent_tokens = tokens
    headers = {"Authorization": f"Bearer {tokens.create('reader')}"}
    agent = request("GET", f"{PATH}?known={owner['version']}", headers=headers).json()
    assert "resources" not in agent["metadata"]
    assert request("GET", f"{PATH}?known={agent['version']}", headers=headers).json() == {
        "unchanged": True,
        "version": agent["version"],
    }
    assert request("GET", f"{PATH}?known={agent['version']}").json() == owner


def test_thread_poll_rebuilds_after_restart_and_keeps_content_versions(api):
    request, service = api
    _worker(service.store)
    first = request("GET", PATH).json()
    poll = f"{PATH}?known={first['version']}"
    service.store = RemHomeStore(service.data_dir)
    assert request("GET", poll).json() == {"unchanged": True, "version": first["version"]}
    assert request("GET", PATH).json() == first
    service.store.append_thread("worker", {"id": "a", "body": "New"})
    service.store = RemHomeStore(service.data_dir)
    assert request("GET", poll).json()["messages"] == [{"id": "a", "body": "New"}]


def test_thread_poll_rebuilds_when_the_revision_is_missing(api):
    request, service = api
    _worker(service.store)
    first = request("GET", PATH).json()
    with service.store.connect() as db:
        db.execute("DELETE FROM thread_revisions WHERE id='worker'")
    service.store.append_thread("worker", {"id": "a", "body": "New"})
    poll = f"{PATH}?known={first['version']}"
    assert request("GET", poll).json()["messages"] == [{"id": "a", "body": "New"}]


def test_write_during_thread_response_is_visible_on_the_next_poll(api, monkeypatch):
    request, service = api
    _worker(service.store)

    def write_after_read(thread, known):
        service.store.append_thread("worker", {"id": "a", "body": "New"})
        return rem_poll_result(thread, known)

    with monkeypatch.context() as patch:
        patch.setattr(server, "rem_poll_result", write_after_read)
        first = request("GET", PATH).json()
    assert not first["messages"]
    poll = f"{PATH}?known={first['version']}"
    assert request("GET", poll).json()["messages"] == [{"id": "a", "body": "New"}]
