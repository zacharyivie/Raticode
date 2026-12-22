"""Self-work's tick reads running runs without their config.

Every Rem's self-work reads every running or paused run every two seconds. A run's config
can hold hundreds of kilobytes, and the only part of it self-work uses is the provider
(``accounts.run_allowance``), so the tick reads that one field and the runs carry no config.
"""

import json
import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest

from gofer.ui import rem_self_work_accounts as accounts
from gofer.ui.rem_home import RemHome
from gofer.ui.rem_home_store import RemHomeStore, encode
from gofer.ui.rem_self_work import SelfWork
from tests.unit.test_rem_kanban import BASE, set_options
from tests.unit.test_self_work_daily_cap import capped as capped
from tests.unit.test_ticket_usage_and_limits import metered as metered

# What ``with_internals`` runs to put a run's config back.
CONFIG_READ = re.compile(r"\bSELECT\s+config\b[^()]*\bFROM\s+run_internals\b", re.IGNORECASE)
BIG = "x" * 200_000


def traced(store: RemHomeStore, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every statement the store's connections run from now on."""
    statements: list[str] = []
    connect = store.connect

    @contextmanager
    def watched(*, write: bool = True) -> Iterator[sqlite3.Connection]:
        with connect(write=write) as db:
            db.set_trace_callback(statements.append)
            yield db

    monkeypatch.setattr(store, "connect", watched)
    return statements


def run(
    identity: str,
    *,
    config: dict[str, Any],
    recipe: dict[str, Any] | None = None,
    account: dict[str, Any] | None = None,
    state: str = "executing",
    origin: str = "self_work",
    project: str = "/work/alpha",
) -> dict[str, Any]:
    """A self-work task's run, with ``config`` and a 200 KB value beside it."""
    body: dict[str, Any] = {
        "id": identity,
        "task_id": f"task-{identity}",
        "occurrence": identity,
        "state": state,
        "epoch": 0,
        "recipe": {"title": f"Task {identity}", "project_dir": project, **(recipe or {})},
        "config": {**config, "notes": BIG},
        "self_work": {"kind": "ticket", "origin": origin},
        "created_at": BASE.isoformat(),
    }
    if account is not None:
        body["provider_account"] = account
    return body


def six_runs() -> list[dict[str, Any]]:
    return [
        # Given an account: its provider counts, whatever the config says.
        run("given-1", config={"provider": "codex"}, account={"name": "", "provider": "grok"}),
        run("given-2", config={}, account={"name": "", "provider": "grok"}),
        # Its task chose a provider.
        run("recipe", config={"provider": "codex"}, recipe={"provider": "claude_code"}),
        # Only its config names one.
        run("config-1", config={"provider": "claude_code"}),
        run("config-2", config={"provider": "claude_code"}),
        # Neither: Codex.
        run("neither", config={}),
    ]


def save(home: RemHome, runs: list[dict[str, Any]]) -> None:
    with home.store.connect() as db:
        # In the project self-work may use, so the tick leaves them running.
        project = home.store.setting(db, "config")["projects"][0]["root"]
        for item in runs:
            item["recipe"]["project_dir"] = project
            home.store.put(db, "runs", item)


def test_a_tick_counts_six_running_runs_without_reading_their_config(
    capped, monkeypatch: pytest.MonkeyPatch
):
    home, _, data = capped
    # Room for every run, so the tick has no self-work to pause for the user's.
    set_options(home, max_threads=8)
    save(
        home,
        [
            *six_runs(),
            # Neither counts toward an account: paused, and the user's own.
            run("paused", config={"provider": "grok"}, state="paused"),
            run("users", config={"provider": "grok"}, origin="user"),
        ],
    )
    statements = traced(home.store, monkeypatch)
    home.self_work.tick()
    running = home.self_work._running_on_accounts()
    assert [s for s in statements if CONFIG_READ.search(s)] == []
    # The tick did read the running runs, provider included.
    assert any("$.config.provider" in s and "FROM runs" in s for s in statements)
    assert running == {
        accounts.key_of("grok", "", data): 2,
        accounts.key_of("claude_code", "", data): 3,
        accounts.key_of("codex", "", data): 1,
    }


@pytest.mark.parametrize(
    ("body", "provider", "expected"),
    [
        # An account names its provider and its name.
        (
            {"provider_account": {"name": "work", "provider": "claude_code"}},
            "codex",
            ("claude_code", "work"),
        ),
        # The default sign-in of the provider the run was given.
        ({"provider_account": {"name": "", "provider": "grok"}}, "codex", ("grok", "")),
        # A provider its task chose wins over the config's.
        ({"recipe": {"provider": "claude_code"}}, "codex", ("claude_code", "")),
        # Only the config names one.
        ({"recipe": {}}, "claude_code", ("claude_code", "")),
        # Neither: Codex.
        ({"recipe": {}}, None, ("codex", "")),
    ],
)
def test_run_allowance_takes_the_config_provider_as_an_argument(body, provider, expected):
    assert accounts.run_allowance(body, provider) == expected


def test_every_runs_provider_comes_from_its_config_where_it_is_kept(capped):
    home, _, _ = capped
    save(home, six_runs())
    # A run saved before config moved to run_internals still holds it in its body.
    older = run("older", config={"provider": "grok"})
    with home.store.connect() as db:
        db.execute(
            "INSERT OR REPLACE INTO runs VALUES(?,?,?,?,?)",
            (older["id"], older["task_id"], older["occurrence"], older["state"], encode(older)),
        )
    with home.store.read() as db:
        found = {r["id"]: (r, p) for r, p in SelfWork._everyones_runs_and_providers(db)}
    assert {identity: p for identity, (_, p) in found.items()} == {
        "given-1": "codex",
        "given-2": None,
        "recipe": "codex",
        "config-1": "claude_code",
        "config-2": "claude_code",
        "neither": None,
        "older": "grok",
    }
    # Moved runs come back without config; the older one keeps what its body holds.
    assert [identity for identity, (r, _) in found.items() if "config" in r] == ["older"]
    assert {identity: accounts.run_allowance(*found[identity]) for identity in found} == {
        "given-1": ("grok", ""),
        "given-2": ("grok", ""),
        "recipe": ("claude_code", ""),
        "config-1": ("claude_code", ""),
        "config-2": ("claude_code", ""),
        "neither": ("codex", ""),
        "older": ("grok", ""),
    }


def test_saving_a_run_read_by_the_tick_keeps_its_config(capped):
    home, _, _ = capped
    save(home, six_runs())
    with home.store.read() as db:
        before = dict(db.execute("SELECT id, config FROM run_internals").fetchall())
        runs = SelfWork._everyones_runs(db)
    assert len(runs) == 6
    assert all("config" not in r for r in runs)
    with home.store.connect() as db:
        for item in runs:
            home.store.put(db, "runs", {**item, "pausing": True})
    with home.store.read() as db:
        after = dict(db.execute("SELECT id, config FROM run_internals").fetchall())
        saved = home.store.get(db, "runs", "config-1")
    assert after == before
    assert json.loads(after["config-1"]) == {"provider": "claude_code", "notes": BIG}
    assert saved["config"]["provider"] == "claude_code" and saved["pausing"] is True
