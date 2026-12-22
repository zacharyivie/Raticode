"""Rem's run queries pick runs by the named state sets in rem_home_models.

Also where a run goes when its provider's sign-in ran out: back to the queue, waiting.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from gofer.ui.rem_home import RemHome
from gofer.ui.rem_home_models import ACTIVE, BLOCKS_NEW_RUN, CURRENT_RUN, RemConflict
from gofer.ui.rem_home_store import RUN_STATES, RemHomeStore
from tests.unit.test_rem_home import home as home
from tests.unit.test_rem_home import recipe, wait_run
from tests.unit.test_rem_kanban import add, at, settle, tick, ticket
from tests.unit.test_self_work_daily_cap import capped as capped
from tests.unit.test_self_work_daily_cap import use_provider
from tests.unit.test_ticket_usage_and_limits import metered as metered

# What Claude Code said on 11 Dec 2026 once its login ran out.
LOGIN_RAN_OUT = (
    "Failed to authenticate: this login reached its time limit and cannot be renewed. "
    "Run `claude auth login` to sign in again."
)
SIGN_IN_WAIT = "Waiting for you to sign in to Claude Code again"


def _run(identity: str, task: str, state: str, **extra: Any) -> dict[str, Any]:
    return {
        "id": identity,
        "task_id": task,
        "occurrence": f"manual:{identity}",
        "state": state,
        **extra,
    }


def test_the_run_state_sets_have_exactly_these_members():
    assert ACTIVE == {"queued", "executing", "verifying", "repairing", "cancelling"}
    assert CURRENT_RUN == ACTIVE | {"paused"}
    assert BLOCKS_NEW_RUN == ACTIVE | {"paused", "outcome_unknown"}
    assert BLOCKS_NEW_RUN <= RUN_STATES


@pytest.mark.parametrize("state", sorted(CURRENT_RUN))
def test_a_task_gets_no_new_run_beside_its_current_one(tmp_path: Path, state: str):
    store = RemHomeStore(tmp_path)
    with store.connect() as db:
        store.put(db, "runs", _run("old", "task-1", state))
        assert store.add_run(db, {"id": "task-1"}, "manual:new", {})["id"] == "old"
        assert [row[0] for row in db.execute("SELECT id FROM runs")] == ["old"]


@pytest.mark.parametrize("state", sorted(RUN_STATES))
def test_a_review_waits_for_any_run_that_blocks_a_new_one(tmp_path: Path, state: str):
    store = RemHomeStore(tmp_path)
    with store.connect() as db:
        store.put(db, "runs", _run("other", "task-1", state))
        store.put(
            db,
            "runs",
            _run(
                "mine",
                "task-1",
                "blocked",
                config={},
                epoch=1,
                recipe={"acceptance_criteria": []},
            ),
        )
        mine = store.get(db, "runs", "mine")
        if state in BLOCKS_NEW_RUN:
            with pytest.raises(RemConflict):
                store.queue_review(db, mine, {})
        else:
            assert store.queue_review(db, mine, {})["id"] == "mine"


@pytest.mark.parametrize("state", sorted(RUN_STATES))
def test_a_writer_counts_as_running_only_while_its_run_is_active(tmp_path: Path, state: str):
    store = RemHomeStore(tmp_path / "store")
    project = str(tmp_path / "project")
    recipe = {"type": "develop", "project_dir": project}
    with store.connect() as db:
        store.put(db, "runs", _run("run-1", "task-1", state, recipe=recipe))
    # A paused run holds no worker, so it doesn't count as a writer still running.
    assert RemHome._writer_running(SimpleNamespace(store=store), project) is (state in ACTIVE)


@pytest.mark.parametrize("state", sorted(RUN_STATES))
def test_a_conversation_threads_spinner_shows_only_while_its_task_has_an_active_run(
    tmp_path: Path, state: str
):
    store = RemHomeStore(tmp_path)
    with store.connect() as db:
        store.message(db, "Fix the login", identity="u1", role="user")
        store.put(db, "runs", _run("run-1", "task-1", state))
        work = {"task_id": "task-1", "run_id": "run-1"}
        store.message(db, "Started Fix the login.", identity="queued-run-1", work=work)
    [listed] = store.conversation()["conversation_threads"]
    assert listed["running"] is (state in ACTIVE)


def _until(condition: Callable[[], bool], step: Callable[[], object], timeout: float = 30) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "condition never held"
        step()
        time.sleep(0.01)


def _saved_run(home: RemHome, task_id: str) -> dict[str, Any]:
    run_id = next(t for t in home.store.tasks() if t["id"] == task_id)["last_run"]["id"]
    with home.store.read() as db:
        return home.store.get(db, "runs", run_id)


def _sign_in_notices(home: RemHome) -> list[str]:
    # Rem's sign-in notices only (rem_sign_ins.mark): a blocked run's update names the
    # same Settings page and is posted at its own time, so matching the text raced it.
    return [
        m["body"]
        for m in home.store.conversation()["messages"]
        if str(m.get("id", "")).startswith("sign-in-claude_code-")
        and "Settings > Providers > Claude Code" in m["body"]
    ]


def test_a_run_whose_login_ran_out_waits_queued_and_holds_the_providers_other_runs(
    home: RemHome, tmp_path: Path
):
    home.configure(
        {"provider": "claude_code", "model": "cli-default", "command_slots": {"maxWorkers": 8}}
    )
    original = home.source
    signed_in = threading.Event()
    workers: list[dict[str, Any]] = []

    async def source(**kwargs):
        if "independent read-only reviewer" not in kwargs["agent_instructions"]:
            workers.append(kwargs)
            if not signed_in.is_set():
                yield {"type": "error", "error": LOGIN_RAN_OUT, "errorKind": "provider"}
                return
        async for event in original(**kwargs):
            yield event

    home.source = source
    checks: list[str] = []

    # A sign-in check that can't tell yet keeps the provider held.
    def cant_tell(provider: str, account: str, data: Path) -> bool | None:
        checks.append(provider)
        return None

    home.sign_ins.check = cant_tell
    first = home.create_task({"request_id": "first", **recipe(tmp_path)})["task"]
    _until(
        lambda: len(workers) == 1 and bool(_saved_run(home, first["id"]).get("phase_label")),
        home.tick,
    )
    parked = _saved_run(home, first["id"])
    assert parked["state"] == "queued"
    assert parked["phase_label"] == SIGN_IN_WAIT
    assert "claude auth login" in parked["error_detail"]
    # A second task on the same provider queues behind the sign-in and never starts.
    second = home.create_task({"request_id": "second", **recipe(tmp_path, title="Other")})["task"]
    for _ in range(30):
        home.tick()
        time.sleep(0.01)
    assert len(workers) == 1
    for task in (first, second):
        run = _saved_run(home, task["id"])
        assert run["state"] == "queued" and run["waiting_reason"] == SIGN_IN_WAIT, run
    assert checks and set(checks) == {"claude_code"}
    [notice] = _sign_in_notices(home)
    assert "Sign in button" in notice
    # The user signs in again; the next sign-in check sees it and both runs go ahead.
    signed_in.set()
    home.sign_ins.check = lambda provider, account, data: True
    home.sign_ins.next_check = 0
    assert wait_run(home, first["id"], {"blocked", "succeeded"})["state"] == "succeeded"
    assert wait_run(home, second["id"], {"blocked", "succeeded"})["state"] == "succeeded"
    assert home.sign_ins.marks == {}
    assert len(_sign_in_notices(home)) == 1


def test_a_check_that_says_signed_in_while_turns_still_fail_stops_the_run_after_its_waits(
    home: RemHome, tmp_path: Path
):
    from gofer.ui import rem_sign_ins

    home.configure(
        {"provider": "claude_code", "model": "cli-default", "command_slots": {"maxWorkers": 8}}
    )
    workers: list[dict[str, Any]] = []

    async def source(**kwargs):
        workers.append(kwargs)
        yield {"type": "error", "error": LOGIN_RAN_OUT, "errorKind": "provider"}

    home.source = source
    # The status command and the provider disagree: the check always says signed in.
    home.sign_ins.check = lambda provider, account, data: True

    def check_now() -> None:
        home.sign_ins.next_check = 0
        home.tick()

    task = home.create_task({"request_id": "stuck", **recipe(tmp_path)})["task"]
    _until(lambda: _saved_run(home, task["id"])["state"] == "blocked", check_now)
    run = _saved_run(home, task["id"])
    # The first failure, then one per check-cleared wait, then the one that stops it.
    assert len(workers) == rem_sign_ins.MAX_DISPUTED_WAITS + 2
    assert run["sign_in_waits"] == rem_sign_ins.MAX_DISPUTED_WAITS
    assert run["summary_short"].startswith(
        "Claude Code's sign-in check says it is signed in, but the task still failed to sign in"
    )
    # Every failure after a check was the same lapse: one notice only.
    assert len(_sign_in_notices(home)) == 1
    for _ in range(20):
        check_now()
        time.sleep(0.01)
    assert len(workers) == rem_sign_ins.MAX_DISPUTED_WAITS + 2


def test_a_call_that_answers_clears_the_providers_sign_in_mark(home: RemHome):
    home.sign_ins.mark("claude_code", "")
    assert home.sign_ins.held("claude_code")
    # Another provider's answer changes nothing.
    home._generate("Hi", {"provider": "codex"}, threading.Event(), call="worker_answer")
    assert home.sign_ins.held("claude_code")
    # Rem's own reply doesn't say which sign-in answered: the hold lifts, the lapse stays.
    home._generate("Hi", {"provider": "claude_code"}, threading.Event(), call="worker_answer")
    assert not home.sign_ins.held("claude_code")
    assert home.sign_ins.lapse("claude_code")
    # A turn on the sign-in the mark is for proves it works, so the mark goes.
    home._provider_answered("claude_code", "")
    with home.store.read() as db:
        assert home.store.setting(db, "provider_sign_ins") == {}


def test_an_answer_on_another_sign_in_never_lets_an_expired_account_retry_forever(home: RemHome):
    from gofer.ui import rem_sign_ins

    waits = 0
    for _ in range(rem_sign_ins.MAX_DISPUTED_WAITS + 2):
        # A task on the expired "work" account fails to sign in (what _wait_for_sign_in adds).
        waits += int(home.sign_ins.mark("claude_code", "work"))
        assert home.sign_ins.held("claude_code")
        # Meanwhile Rem's chat answers on another sign-in, which lifts the hold.
        home._generate("Hi", {"provider": "claude_code"}, threading.Event(), call="worker_answer")
        assert not home.sign_ins.held("claude_code")
    # Every failure after the first is the same lapse, so the run stops after its waits.
    assert waits > rem_sign_ins.MAX_DISPUTED_WAITS
    assert len(_sign_in_notices(home)) == 1
    # Another account's turn answering doesn't clear the lapse either.
    home._provider_answered("claude_code", "")
    assert home.sign_ins.lapse("claude_code")
    # Another account that runs out is a lapse of its own, with its own notice.
    assert home.sign_ins.mark("claude_code", "other") is False
    assert len(_sign_in_notices(home)) == 2
    # A turn on the lapsed account itself answering ends it.
    home._provider_answered("claude_code", "other")
    assert home.sign_ins.marks == {}


def test_a_lapse_an_answer_lifted_is_forgotten_after_its_memory(home: RemHome):
    from datetime import UTC, datetime

    from gofer.ui import rem_sign_ins

    home.sign_ins.mark("claude_code", "work")
    home._provider_answered("claude_code", None)
    long_ago = (datetime.now(UTC) - rem_sign_ins.LAPSE_MEMORY).isoformat()
    with home.store.connect() as db:
        marks = home.store.setting(db, "provider_sign_ins")
        marks["claude_code"]["cleared_by_check"] = long_ago
        home.store.set_setting(db, "provider_sign_ins", marks)
    home.sign_ins.marks["claude_code"]["cleared_by_check"] = long_ago
    # The next answer on any sign-in drops the old lapse, and a new failure is a new lapse.
    home._provider_answered("claude_code", None)
    assert home.sign_ins.marks == {}
    assert home.sign_ins.mark("claude_code", "work") is False
    assert len(_sign_in_notices(home)) == 2


def test_self_work_holds_new_work_while_its_provider_needs_a_sign_in(capped):
    home, _, _ = capped
    use_provider(home, "claude_code")
    home.sign_ins.check = lambda provider, account, data: None
    add(home, "Waiting")
    # Two failures in the same lapse: one notice in Rem's chat.
    home.sign_ins.mark("claude_code", "")
    home.sign_ins.mark("claude_code", "")
    at(home, 15)
    tick(home)
    tick(home)
    assert ticket(home, "Waiting")["status"] == "todo"
    reason = home.self_work.view()["state"]["limit_reason"]
    assert reason.startswith("Holding new work: Claude Code needs you to sign in again.")
    assert "sign in" in reason
    assert len(_sign_in_notices(home)) == 1
    # Signed in again: self-work starts the ticket.
    home.sign_ins.answered("claude_code")
    at(home, 16)
    settle(home, "Waiting")
    assert ticket(home, "Waiting")["status"] == "done"


def _sign_in_end_notices(home: RemHome) -> list[str]:
    return [
        m["body"]
        for m in home.store.conversation()["messages"]
        if str(m.get("id", "")).startswith("sign-in-ends-claude_code-")
    ]


def test_rem_posts_one_notice_per_sign_in_that_ends_soon(home: RemHome):
    from datetime import UTC, datetime, timedelta

    from gofer.core import provider_accounts

    clock = datetime.now(UTC)
    soon = (clock + timedelta(days=2)).isoformat()
    provider_accounts.note_sign_in_end("claude_code", "", soon)
    provider_accounts.note_sign_in_end("claude_code", "work", soon)
    home.sign_ins.tick(time.monotonic())
    # The next refresh notes the same end dates again: no second notice.
    provider_accounts.note_sign_in_end("claude_code", "", soon)
    provider_accounts.note_sign_in_end("claude_code", "work", soon)
    home.sign_ins.tick(time.monotonic())

    default, work = sorted(_sign_in_end_notices(home), key=lambda body: "“work”" in body)
    assert default.startswith("Claude Code's sign-in ends ")
    assert "Sign in button in Settings > Providers > Claude Code" in default
    assert work.startswith("The “work” Claude Code account's sign-in ends ")
    assert "“work” row in Settings > Providers > Claude Code" in work

    # A sign-in 20 days from its end isn't noted at all.
    provider_accounts.note_sign_in_end("claude_code", "", (clock + timedelta(days=20)).isoformat())
    home.sign_ins.tick(time.monotonic())
    assert len(_sign_in_end_notices(home)) == 2

    # Signing in again gives a new end date: one more notice when that one nears.
    renewed = (clock + timedelta(days=2, hours=5)).isoformat()
    provider_accounts.note_sign_in_end("claude_code", "", renewed)
    home.sign_ins.tick(time.monotonic())
    assert len(_sign_in_end_notices(home)) == 3
    with home.store.read() as db:
        assert home.store.setting(db, "sign_in_end_notices") == {
            "claude_code:": renewed,
            "claude_code:work": soon,
        }


def test_a_sign_in_end_reads_in_this_computers_time(monkeypatch: pytest.MonkeyPatch):
    import time as clock

    from gofer.ui import rem_sign_ins

    if not hasattr(clock, "tzset"):
        pytest.skip("tzset is POSIX only")
    monkeypatch.setenv("TZ", "UTC")
    clock.tzset()
    try:
        assert rem_sign_ins.end_date("2026-12-13T21:05:00Z") == "Sun, Dec 13 at 9:05 PM"
        assert rem_sign_ins.end_date("not a date") == "not a date"
    finally:
        monkeypatch.undo()
        clock.tzset()
