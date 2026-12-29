"""The window's list of threads is saved once, never in Rem's config or a run's copy of it.

It was a field of ``config``. Every run saved a copy, and Rem's loop decoded the copy of
each run under way four times a second, so the backend slowed with every thread the user
had. A store from before the change is fixed when it opens, and its runs in the background.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest

from gofer.ui.rem_home import RemHome
from gofer.ui.rem_home_models import Recipe
from gofer.ui.rem_home_store import RemHomeStore, encode
from tests.unit.test_rem_home import home as home
from tests.unit.test_rem_home import recipe

THREADS = [
    {"id": f"d{n}", "title": f"Thread {n}", "updatedAt": f"2026-11-01T10:{n % 60:02d}:00Z"}
    for n in range(500)
]
CONFIG = {"provider": "codex", "model": "gpt-5", "projects": [], "brain": {}}
OLD_CONFIG = {**CONFIG, "workspace_snapshot": {"threads": THREADS}}
TRACES = [{"id": "t1", "category": "shell", "command": "pytest"}]


def add_run(store: RemHomeStore, title: str, config: dict[str, Any], **patch: Any) -> str:
    with store.connect() as db:
        task = store.add_task(db, Recipe.model_validate(recipe(title=title)))
        task["next_occurrence_at"] = None
        store.put(db, "tasks", task)
        run = store.add_run(db, task, f"test:{task['id']}", config)
        store.put(db, "runs", {**run, **patch})
    return str(run["id"])


def saved_config(store: RemHomeStore, identity: str) -> str:
    with store.read() as db:
        row = db.execute("SELECT config FROM run_internals WHERE id=?", (identity,)).fetchone()
    return str(row[0])


def make_old(store: RemHomeStore, identity: str) -> None:
    """Give a saved run the copy of the window's threads an earlier version saved."""
    with store.connect() as db:
        db.execute("UPDATE run_internals SET config=? WHERE id=?", (encode(OLD_CONFIG), identity))


def test_a_tick_decodes_none_of_the_windows_threads(home: RemHome, monkeypatch: pytest.MonkeyPatch):
    home.configure({"provider": "codex", "workspace_snapshot": {"threads": THREADS}})
    with home.store.read() as db:
        config = home.store.setting(db, "config")
    working = threading.Event()
    worker = threading.Thread(target=working.wait, daemon=True)
    worker.start()
    try:
        for n in range(3):
            identity = add_run(home.store, f"Task {n}", config, state="executing")
            home.workers[identity] = (worker, threading.Event())
        home.tick()
        decoded: list[int] = []
        loads = json.loads

        def counted(text: Any, *args: Any, **kwargs: Any) -> Any:
            decoded.append(len(text))
            return loads(text, *args, **kwargs)

        monkeypatch.setattr(json, "loads", counted)
        home.tick()
        monkeypatch.undo()
    finally:
        working.set()
    # Three runs and Rem's settings, all small; one copy of the threads is over 30,000.
    assert decoded
    assert sum(decoded) < 20_000 < len(encode({"threads": THREADS}))


def test_the_windows_threads_are_saved_once_and_still_reach_their_readers(home: RemHome):
    home.configure({"provider": "codex", "workspace_snapshot": {"threads": THREADS}})
    with home.store.read() as db:
        config = home.store.setting(db, "config")
    assert "workspace_snapshot" not in config and config["provider"] == "codex"
    assert home.store.workspace_snapshot() == {"threads": THREADS}
    # Settings sent without a list, such as from the CLI, replace it as they always did.
    home.configure({"provider": "codex"})
    assert home.store.workspace_snapshot() == {}


def test_opening_an_earlier_store_moves_the_threads_out_of_rems_config(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    with store.connect() as db:
        store.set_setting(db, "config", OLD_CONFIG)
    for _ in range(2):  # Opening it again changes nothing.
        store = RemHomeStore(tmp_path)
        with store.read() as db:
            assert store.setting(db, "config") == CONFIG
        assert store.workspace_snapshot() == {"threads": THREADS}


def test_a_config_that_is_not_json_or_holds_no_list_still_opens(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    with store.connect() as db:
        db.execute("INSERT OR REPLACE INTO settings VALUES('config', 'not json')")
    store = RemHomeStore(tmp_path)
    assert store.workspace_snapshot() == {}
    with store.connect() as db:
        store.set_setting(db, "config", {**CONFIG, "workspace_snapshot": None})
    store = RemHomeStore(tmp_path)
    with store.read() as db:
        assert store.setting(db, "config") == CONFIG


def test_older_runs_lose_their_copy_newest_first_and_keep_everything_else(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    runs = [add_run(store, f"Task {n}", CONFIG, worker_traces=TRACES) for n in range(5)]
    with store.read() as db:
        expected = {identity: store.get(db, "runs", identity) for identity in runs}
    for identity in runs[:4]:
        make_old(store, identity)
    with store.connect() as db:
        db.execute("UPDATE run_internals SET config='not json' WHERE id=?", (runs[0],))

    assert store.drop_run_snapshots(limit=2) is True
    held = ["workspace_snapshot" in saved_config(store, identity) for identity in runs]
    assert held == [False, True, True, False, False]
    # A restart carries on from there.
    store = RemHomeStore(tmp_path)
    while store.drop_run_snapshots(limit=2):
        pass

    with store.read() as db:
        assert store.setting(db, "run_snapshots_dropped")["done"] is True
        for identity in runs[1:]:
            assert store.get(db, "runs", identity) == expected[identity]
    assert saved_config(store, runs[0]) == "not json"
    assert store.drop_run_snapshots() is False


def test_saving_an_older_run_drops_its_copy(tmp_path: Path):
    store = RemHomeStore(tmp_path)
    identity = add_run(store, "Audit", CONFIG)
    make_old(store, identity)
    with store.connect() as db:
        run = store.get(db, "runs", identity)
        store.put(db, "runs", {**run, "summary_short": "Checked"})
        got = store.get(db, "runs", identity)
    assert got["config"] == CONFIG and got["summary_short"] == "Checked"
    # The run the caller holds is left as it was.
    assert run["config"] == OLD_CONFIG


def test_rem_clears_older_runs_in_the_background(home: RemHome, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("gofer.ui.rem_home.SLIM_PAUSE_SECONDS", 0.0)
    runs = [add_run(home.store, f"Task {n}", CONFIG) for n in range(6)]
    for identity in runs:
        make_old(home.store, identity)
    home.slim_runs()
    assert all("workspace_snapshot" not in saved_config(home.store, run) for run in runs)
