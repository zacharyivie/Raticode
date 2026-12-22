"""Fallback providers per Rem, and self-work that stops for the Rem whose provider broke."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from gofer.ui import rem_provider_fallbacks as fallbacks
from gofer.ui import rems, turn_failures
from gofer.ui.rem_home import ProviderTurnError, RemHome, unrecoverable
from tests.unit.test_rem_home import home as home
from tests.unit.test_rem_home import recipe, wait_run
from tests.unit.test_rem_kanban import add, at, settle, tick, ticket
from tests.unit.test_self_work_daily_cap import capped as capped
from tests.unit.test_self_work_daily_cap import use_provider
from tests.unit.test_ticket_usage_and_limits import metered as metered

LOGIN_RAN_OUT = (
    "Failed to authenticate: this login reached its time limit and cannot be renewed. "
    "Run `claude auth login` to sign in again."
)
MAINTENANCE = "API Error: 503 Service Unavailable. Claude is down for scheduled maintenance."
OVERLOADED = 'API Error: 529 {"type":"error","error":{"type":"overloaded_error"}}'
START = datetime(2026, 12, 11, 15, 0, tzinfo=UTC)


def _until(condition: Callable[[], bool], step: Callable[[], object], timeout: float = 30) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "condition never held"
        step()
        time.sleep(0.01)


def _set_list(home: RemHome, rem_id: str, items: list[dict[str, str]]) -> None:
    home.change_rems("edit", {"fallback_providers": items}, rem_id)


def _added_rem(home: RemHome, name: str, provider: str) -> str:
    listing = home.change_rems("add", {"name": name, "config": {"provider": provider}})
    return str(listing["added"]["id"])


def _clock(home: RemHome, at_time: datetime) -> None:
    home.fallbacks.clock = lambda: at_time


def test_unrecoverable_causes_are_sign_in_maintenance_outage_and_missing_app():
    cause = fallbacks.unrecoverable_cause
    assert cause([LOGIN_RAN_OUT], retries_used_up=False) == "signed_out"
    assert cause([MAINTENANCE], retries_used_up=False) == "maintenance"
    # An overloaded or failing service is retried first; only then is it an outage.
    assert cause([OVERLOADED], retries_used_up=False) is None
    assert cause([OVERLOADED], retries_used_up=True) == "outage"
    assert cause(["500 Internal Server Error"], retries_used_up=True) == "outage"
    assert cause([], retries_used_up=False, not_installed=True) == "not_installed"
    # A usage limit waits for its reset, and a dropped connection isn't the provider's fault.
    assert cause(["You've hit your usage limit"], retries_used_up=True) is None
    assert cause(["Connection error."], retries_used_up=True) is None
    # Only the provider's own errors count, never a task's text about a 401 or maintenance.
    assert unrecoverable(RuntimeError(MAINTENANCE), retries_used_up=True) is None
    assert unrecoverable(ProviderTurnError(MAINTENANCE), retries_used_up=False) == "maintenance"
    assert unrecoverable(TimeoutError(LOGIN_RAN_OUT), retries_used_up=True) is None
    # A task blocked for an outage names it, so Verified work counts it apart.
    blocked = f"{turn_failures.PROVIDER_DOWN} {MAINTENANCE}"
    assert turn_failures.failure_cause(blocked) == "provider_down"


def test_every_rems_provider_is_a_valid_default_fallback(home: RemHome):
    from gofer.core.provider_capabilities import PROVIDER_BINARIES
    from gofer.core.provider_groups import provider_label

    choices = home.rems_listing()["providers"]
    for choice in choices:
        entry = {"provider": choice["id"], "model": ""}
        assert fallbacks.clean_list([entry]) == [entry]
    assert choices == [{"id": key, "label": provider_label(key)} for key in PROVIDER_BINARIES]


def test_a_rems_fallback_list_is_ordered_checked_and_empty_by_default(home: RemHome):
    rem_id = _added_rem(home, "Cody", "claude_code")
    listed = {item["id"]: item for item in home.rems_listing()["rems"]}
    assert listed[rem_id]["fallback_providers"] == []
    assert listed["rem"]["fallback_providers"] == []
    _set_list(home, rem_id, [{"provider": "codex", "model": "gpt-5.5"}, {"provider": "cursor"}])
    _set_list(home, "rem", [{"provider": "codex", "model": ""}])
    listed = {item["id"]: item for item in home.rems_listing()["rems"]}
    assert listed[rem_id]["fallback_providers"] == [
        {"provider": "codex", "model": "gpt-5.5"},
        {"provider": "cursor", "model": ""},
    ]
    assert listed["rem"]["fallback_providers"] == [{"provider": "codex", "model": ""}]
    for wrong, words in (
        ([{"provider": "nope"}], "Pick one of the providers"),
        ([{"provider": "codex", "model": "claude-opus-5-5"}], "doesn't run on Codex"),
        ([{"provider": "codex"}, {"provider": "codex"}], "listed twice"),
        ([{"provider": "codex", "model": str(n)} for n in range(6)], "at most 5"),
    ):
        with pytest.raises(rems.RemRefused, match=words):
            _set_list(home, rem_id, wrong)


def test_failure_swaps_to_the_first_usable_fallback_in_order_then_stops_when_none_is_left(
    home: RemHome,
):
    _clock(home, START)
    rem_id = _added_rem(home, "Cody", "claude_code")
    _set_list(
        home,
        rem_id,
        [
            {"provider": "claude_code", "model": ""},  # The broken provider itself: skipped.
            {"provider": "grok", "model": ""},  # Signed out too: skipped.
            {"provider": "codex", "model": "gpt-5.5"},
            {"provider": "cursor", "model": ""},
        ],
    )
    home.sign_ins.check = lambda provider, account, data: None
    home.sign_ins.mark("grok", "")
    home.sign_ins.mark("claude_code", "")
    swap = home.fallbacks.failed(rem_id, "claude_code", "", "signed_out", "claude_code")
    assert swap is not None and (swap["provider"], swap["model"]) == ("codex", "gpt-5.5")
    assert home.fallbacks.provider_for(rem_id, "claude_code") == "codex"
    # The default Rem, on the same provider with no fallbacks, isn't moved.
    assert home.fallbacks.provider_for("rem", "claude_code") == "claude_code"
    config = home.fallbacks.applied(
        rem_id, {"provider": "claude_code", "model": "opus", "task_account": "work"}
    )
    assert (config["provider"], config["model"], "task_account" in config) == (
        "codex",
        "gpt-5.5",
        False,
    )
    # A task that names its own other provider keeps it.
    assert home.fallbacks.applied(rem_id, {"provider": "codex"})["provider"] == "codex"
    # The fallback breaks too: the next one in order.
    swap = home.fallbacks.failed(rem_id, "codex", "gpt-5.5", "outage", "claude_code")
    assert swap is not None and swap["provider"] == "cursor"
    assert home.fallbacks.stopped(rem_id, "claude_code") is None
    # And the last one: none left, so this Rem's self-work stops, and it alone.
    assert home.fallbacks.failed(rem_id, "cursor", "", "maintenance", "claude_code") is None
    assert home.fallbacks.active(rem_id) is None
    stop = home.fallbacks.stopped(rem_id, "claude_code")
    assert stop is not None and stop["cause"] == "signed_out"
    assert home.fallbacks.stopped("rem", "claude_code") is None
    line = fallbacks.stop_line(stop, START)
    assert line.startswith(
        "Stopped starting new work: Claude Code failed because its sign-in ran out, and its "
        "fallback providers (Codex (gpt-5.5), Cursor) failed too."
    )
    texts = [m["body"] for m in home.store.conversation()["messages"]]
    assert sum("so I'm using fallback" in text for text in texts) == 2
    assert any(text.startswith("Stopped starting new work") for text in texts)
    # The sign-in works again: the stop lifts with it.
    home.sign_ins.answered("claude_code")
    assert home.fallbacks.stopped(rem_id, "claude_code") is None


def test_a_swap_ends_after_four_hours_or_when_the_user_stops_it(home: RemHome):
    assert timedelta(hours=4) == fallbacks.SWAP_DURATION
    _clock(home, START)
    _set_list(home, "rem", [{"provider": "codex", "model": ""}])
    home.fallbacks.failed("rem", "claude_code", "", "maintenance", "claude_code")
    [shown] = home.fallbacks.shown()
    assert shown["kind"] == "fallback" and shown["label"] == "Codex"
    assert shown["from_label"] == "Claude Code"
    assert shown["until"] == (START + timedelta(hours=4)).isoformat()
    # Still on it a minute before the time is up.
    _clock(home, START + timedelta(hours=4) - timedelta(minutes=1))
    home.fallbacks.tick()
    assert home.fallbacks.provider_for("rem", "claude_code") == "codex"
    _clock(home, START + timedelta(hours=4))
    assert home.fallbacks.provider_for("rem", "claude_code") == "claude_code"
    home.fallbacks.tick()
    with home.store.read() as db:
        assert "active" not in home.store.setting(db, fallbacks.STATE_SETTING)["rem"]
    assert any(
        "are up, so my work is back on Claude Code" in m["body"]
        for m in home.store.conversation()["messages"]
    )
    # The user's "Stop using fallback model" ends the next swap at once.
    home.fallbacks.failed("rem", "claude_code", "", "maintenance", "claude_code")
    assert home.fallbacks.provider_for("rem", "claude_code") == "codex"
    listing = home.change_rems("edit", {"stop_fallback": True}, "rem")
    assert home.fallbacks.provider_for("rem", "claude_code") == "claude_code"
    assert next(item for item in listing["rems"] if item["id"] == "rem")["fallback"] is None
    with pytest.raises(rems.RemRefused):
        home.change_rems("edit", {"stop_fallback": "yes"}, "rem")


def test_an_outage_stop_waits_longer_each_time_and_lifts_when_the_provider_answers(
    home: RemHome,
):
    _clock(home, START)
    home.fallbacks.failed("rem", "claude_code", "", "outage", "claude_code")
    stop = home.fallbacks.stopped("rem", "claude_code")
    assert stop is not None
    assert stop["retry_at"] == (START + fallbacks.STOP_RECHECK).isoformat()
    # A failure while the stop holds is the same outage: it changes nothing.
    home.fallbacks.failed("rem", "claude_code", "", "outage", "claude_code")
    assert home.fallbacks.stopped("rem", "claude_code") == stop
    # Past its wait, self-work may try one task again; failing again waits twice as long.
    tried = START + fallbacks.STOP_RECHECK
    _clock(home, tried)
    assert home.fallbacks.stopped("rem", "claude_code") is None
    home.fallbacks.failed("rem", "claude_code", "", "outage", "claude_code")
    stop = home.fallbacks.stopped("rem", "claude_code")
    assert stop is not None
    assert stop["retry_at"] == (tried + 2 * fallbacks.STOP_RECHECK).isoformat()
    # One chat message for the stop, not one per failure.
    texts = [m["body"] for m in home.store.conversation()["messages"]]
    assert sum(text.startswith("Stopped starting new work") for text in texts) == 1
    # Another provider answering changes nothing; Claude Code answering lifts it.
    home._generate("Hi", {"provider": "codex"}, threading.Event(), call="worker_answer")
    assert home.fallbacks.stopped("rem", "claude_code") is not None
    home._generate("Hi", {"provider": "claude_code"}, threading.Event(), call="worker_answer")
    assert home.fallbacks.stopped("rem", "claude_code") is None


def test_a_shown_outage_stop_sends_its_retry_time_and_whether_fallbacks_are_set(home: RemHome):
    _clock(home, START)
    home.fallbacks.failed("rem", "claude_code", "", "outage", "claude_code")
    [shown] = home.fallbacks.shown()
    assert shown["kind"] == "stopped" and shown["label"] == "Claude Code"
    # Raw, like a swap's until, so a poll's answer stays the same while the apps count down.
    assert shown["retry_at"] == (START + fallbacks.STOP_RECHECK).isoformat()
    _clock(home, START + timedelta(minutes=10))
    assert home.fallbacks.shown()[0]["retry_at"] == shown["retry_at"]
    assert shown["has_fallbacks"] is False
    _set_list(home, "rem", [{"provider": "codex", "model": ""}])
    assert home.fallbacks.shown()[0]["has_fallbacks"] is True


def test_a_run_whose_provider_signed_out_runs_again_on_the_rems_fallback(
    home: RemHome, tmp_path: Path
):
    home.configure(
        {"provider": "claude_code", "model": "cli-default", "command_slots": {"maxWorkers": 8}}
    )
    _set_list(home, "rem", [{"provider": "codex", "model": ""}])
    original = home.source
    providers: list[str] = []

    async def source(**kwargs: Any):
        provider = str(kwargs.get("provider") or "")
        if "independent read-only reviewer" not in kwargs["agent_instructions"]:
            providers.append(provider)
        if provider == "claude_code":
            yield {"type": "error", "error": LOGIN_RAN_OUT, "errorKind": "provider"}
            return
        async for event in original(**kwargs):
            yield event

    home.source = source
    home.sign_ins.check = lambda provider, account, data: None
    task = home.create_task({"request_id": "swap", **recipe(tmp_path)})["task"]
    run = wait_run(home, task["id"], {"blocked", "succeeded"})
    assert run["state"] == "succeeded", run
    assert providers == ["claude_code", "codex"]
    assert home.fallbacks.provider_for("rem", "claude_code") == "codex"
    # The chat's poll carries the banner's facts.
    [shown] = home.fallbacks.shown()
    assert (shown["rem_id"], shown["provider"], shown["cause"]) == ("rem", "codex", "signed_out")
    texts = [m["body"] for m in home.store.conversation()["messages"]]
    assert any("so I'm using fallback Codex for the next 4 hours" in text for text in texts)


def test_a_run_with_no_fallback_left_after_an_outage_is_blocked_and_names_it(
    home: RemHome, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr("gofer.ui.rem_home.TRANSIENT_RETRY_SECONDS", ())
    home.configure(
        {"provider": "claude_code", "model": "cli-default", "command_slots": {"maxWorkers": 8}}
    )

    async def source(**kwargs: Any):
        yield {"type": "error", "error": OVERLOADED, "errorKind": "provider"}

    home.source = source
    task = home.create_task({"request_id": "down", **recipe(tmp_path)})["task"]
    run = wait_run(home, task["id"], {"blocked", "succeeded"})
    assert run["state"] == "blocked"
    assert turn_failures.failure_cause(run["summary_short"]) == "provider_down"
    assert home.fallbacks.stopped("rem", "claude_code") is not None


def _all_down(home: RemHome, error: str) -> list[str]:
    """Every provider's turn fails with ``error``; returns the providers called, in order."""
    providers: list[str] = []

    async def source(**kwargs: Any):
        providers.append(str(kwargs.get("provider") or ""))
        yield {"type": "error", "error": error, "errorKind": "provider"}

    home.source = source
    return providers


def _said(home: RemHome, words: str) -> int:
    return sum(words in m["body"] for m in home.store.conversation()["messages"])


def test_a_blank_model_fallback_down_for_maintenance_too_is_tried_once_and_the_run_blocks(
    home: RemHome, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # Retries come at once here; their count stays the real one.
    monkeypatch.setattr("gofer.ui.rem_home.TRANSIENT_RETRY_SECONDS", (0, 0, 0))
    home.configure(
        {"provider": "claude_code", "model": "cli-default", "command_slots": {"maxWorkers": 8}}
    )
    # A blank model runs as "cli-default": it must still count as this entry once it fails.
    _set_list(home, "rem", [{"provider": "codex", "model": ""}])
    providers = _all_down(home, MAINTENANCE)
    task = home.create_task({"request_id": "both-down", **recipe(tmp_path)})["task"]
    run = wait_run(home, task["id"], {"blocked", "succeeded"})
    assert run["state"] == "blocked"
    assert turn_failures.failure_cause(run["summary_short"]) == "provider_down"
    # Claude Code, Codex once, then Claude Code's 3 retries while the stop holds.
    assert providers == ["claude_code", "codex", "claude_code", "claude_code", "claude_code"]
    assert _said(home, "so I'm using fallback") == 1
    assert _said(home, "Stopped starting new work") == 1
    assert home.fallbacks.active("rem") is None
    assert home.fallbacks.stopped("rem", "claude_code") is not None


def test_a_run_whose_named_fallback_is_down_too_blocks_after_one_swap(
    home: RemHome, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr("gofer.ui.rem_home.TRANSIENT_RETRY_SECONDS", (0, 0))
    home.configure(
        {"provider": "claude_code", "model": "cli-default", "command_slots": {"maxWorkers": 8}}
    )
    _set_list(home, "rem", [{"provider": "codex", "model": "gpt-5.5"}])
    providers = _all_down(home, OVERLOADED)
    task = home.create_task({"request_id": "all-down", **recipe(tmp_path)})["task"]
    run = wait_run(home, task["id"], {"blocked", "succeeded"})
    assert run["state"] == "blocked"
    assert turn_failures.failure_cause(run["summary_short"]) == "provider_down"
    # An outage counts once the retries are used up; the swap keeps that count, so the
    # fallback's first overload is an outage too, and nothing is left.
    assert providers == ["claude_code", "claude_code", "claude_code", "codex"]
    assert _said(home, "so I'm using fallback") == 1
    assert _said(home, "Stopped starting new work") == 1
    assert run.get("fallback_swaps", 1) == 1


def test_failures_arriving_together_swap_once_and_stop_once(home: RemHome):
    _clock(home, START)
    _set_list(home, "rem", [{"provider": "codex", "model": ""}])

    def together(provider: str) -> list[Any]:
        start = threading.Barrier(8)
        found: list[Any] = []

        def fail() -> None:
            start.wait()
            found.append(home.fallbacks.failed("rem", provider, "", "maintenance", "claude_code"))

        workers = [threading.Thread(target=fail) for _ in range(8)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        return found

    # Eight of the Rem's tasks fail on Claude Code at once: one swap, one message.
    swaps = together("claude_code")
    assert {swap["provider"] for swap in swaps} == {"codex"}
    assert _said(home, "so I'm using fallback") == 1
    # Then all eight fail on Codex at once: one stop, at its first wait, one message.
    together("codex")
    stop = home.fallbacks.stopped("rem", "claude_code")
    assert stop is not None and stop["strikes"] == 1
    assert stop["retry_at"] == (START + fallbacks.STOP_RECHECK).isoformat()
    assert _said(home, "Stopped starting new work") == 1
    # The listing tells the apps how long a swap lasts and how many a Rem may list.
    listing = home.rems_listing()
    assert listing["fallback_hours"] == fallbacks.SWAP_DURATION.total_seconds() // 3600 == 4
    assert listing["fallback_max"] == fallbacks.MAX_FALLBACKS


def test_a_turn_that_began_on_the_rems_provider_before_a_swap_joins_it_quietly(
    home: RemHome,
):
    _clock(home, START)
    _set_list(home, "rem", [{"provider": "codex", "model": ""}, {"provider": "cursor"}])
    first = home.fallbacks.failed("rem", "claude_code", "", "maintenance", "claude_code")
    assert first is not None and first["provider"] == "codex"
    # Another task's turn, started on Claude Code before the swap, fails afterwards.
    again = home.fallbacks.failed("rem", "claude_code", "opus", "maintenance", "claude_code")
    assert again == first
    assert _said(home, "so I'm using fallback") == 1
    # The fallback's resolved model ("cli-default") still matches its blank entry.
    after = home.fallbacks.failed("rem", "codex", "cli-default", "maintenance", "claude_code")
    assert after is not None and after["provider"] == "cursor"


def test_self_work_stops_for_its_rem_only_and_resumes_when_turned_back_on(capped):
    home, _, _ = capped
    use_provider(home, "claude_code")
    add(home, "Waiting")
    home.fallbacks.failed("rem", "claude_code", "", "maintenance", "claude_code")
    at(home, 15)
    tick(home)
    tick(home)
    assert ticket(home, "Waiting")["status"] == "todo"
    reason = home.self_work.view()["state"]["limit_reason"]
    assert reason.startswith(
        "Stopped starting new work: Claude Code failed because it is down for maintenance"
    )
    # Another Rem isn't stopped by it.
    other = _added_rem(home, "Pax", "codex")
    assert home.fallbacks.stopped(other, "codex") is None
    assert home.fallbacks.stopped(other, "claude_code") is None
    # Start now is the user's go-ahead: self-work starts the ticket again.
    revision = home.self_work.view()["settings"]["revision"]
    home.self_work.update_settings({"start_now": True, "expected_revision": revision})
    at(home, 16)
    settle(home, "Waiting")
    assert ticket(home, "Waiting")["status"] == "done"


def test_self_work_moves_to_a_fallback_when_its_provider_waits_for_a_sign_in(capped):
    home, _, _ = capped
    use_provider(home, "claude_code")
    _set_list(home, "rem", [{"provider": "codex", "model": ""}])
    home.sign_ins.check = lambda provider, account, data: None
    home.sign_ins.mark("claude_code", "")
    add(home, "Going")
    at(home, 15)
    settle(home, "Going")
    assert ticket(home, "Going")["status"] == "done"
    assert home.fallbacks.provider_for("rem", "claude_code") == "codex"
    assert "limit_reason" not in home.self_work.view()["state"] or not (
        home.self_work.view()["state"]["limit_reason"] or ""
    ).startswith("Holding new work")
