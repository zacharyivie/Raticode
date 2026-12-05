"""Swarms were removed. What users saved while Raticode had them must not break anything.

The data folder can still hold the swarm database and its worktrees, and paired
desktops on an older version still count swarm turns.
"""

from __future__ import annotations

import hashlib
import http.client
import sqlite3
import threading
from pathlib import Path
from urllib.parse import quote

from gofer.ui.server import GoferUiServer

TOKEN = "retired-swarm-test"


def _digest(folder: Path) -> dict[str, str]:
    return {
        str(path.relative_to(folder)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def test_backend_starts_beside_saved_swarm_data_and_serves_no_swarm_api(tmp_path: Path) -> None:
    data = tmp_path / "app"
    data.mkdir()
    with sqlite3.connect(data / "swarms.sqlite3") as db:
        db.execute("CREATE TABLE swarms (id TEXT PRIMARY KEY, body TEXT)")
        db.execute("INSERT INTO swarms VALUES ('team', '{\"name\": \"Team\"}')")
    db.close()
    worktree = data / "workspaces" / "run-1"
    worktree.mkdir(parents=True)
    (worktree / "notes.txt").write_text("left from a swarm run\n")
    saved = _digest(data / "workspaces") | {"swarms.sqlite3": _digest(data)["swarms.sqlite3"]}

    server = GoferUiServer(("127.0.0.1", 0), data, api_token=TOKEN)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        connection = http.client.HTTPConnection(
            str(server.server_address[0]), int(server.server_address[1]), timeout=10
        )
        connection.request(
            "GET",
            f"/api/swarms?projectRoot={quote(str(tmp_path))}",
            headers={"Authorization": f"Bearer {TOKEN}"},
        )
        response = connection.getresponse()
        response.read()
        connection.close()
        assert response.status == 404
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    # The saved data is left exactly as it was.
    after = _digest(data / "workspaces") | {"swarms.sqlite3": _digest(data)["swarms.sqlite3"]}
    assert after == saved


def test_a_paired_desktop_on_an_older_version_may_still_count_swarm_turns() -> None:
    from gofer.devices.application import _LOAD_VALIDATOR

    reading = {
        "max_threads": 4,
        "running_threads": 1,
        "cpu_pressure": None,
        "memory_pressure": None,
        "running_by_kind": {"rem": 1, "phone": 0, "organizations": 0, "swarms": 0},
    }
    assert _LOAD_VALIDATOR.is_valid(reading)
