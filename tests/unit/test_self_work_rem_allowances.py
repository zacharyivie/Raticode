"""Each Rem's self-work counts only its own use, on its own providers and accounts.

A Rem set to Codex never shows the default Rem's Claude Code allowance; a Rem whose chat
and work use different providers counts each on its own allowance; a Rem with several
accounts counts each, and shares an account's rise with another Rem running on it.
"""

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from gofer.core import provider_accounts
from gofer.core.usage_ledger import record_invocation, usage_db
from gofer.ui import rem_self_work_daily as daily
from gofer.ui import rem_self_work_windows as windows
from gofer.ui import rems
from gofer.ui.rem_home import RemHome
from gofer.ui.rem_self_work import SelfWork
from tests.unit.test_rem_kanban import BASE
from tests.unit.test_self_work_account_limits import account_reading
from tests.unit.test_self_work_daily_cap import NEW_YORK, store_reading, use_provider
from tests.unit.test_self_work_daily_cap import capped as capped
from tests.unit.test_ticket_usage_and_limits import metered as metered


def clock(minutes: float) -> datetime:
    return BASE + timedelta(minutes=minutes)


def add_rem(home: RemHome, name: str, **config: str) -> SelfWork:
    """An added Rem with its own providers, whose self-work reads ``clock(0)`` until changed."""
    with home.store.connect() as db:
        rem_id = rems.add(db, home.store, {"name": name, "config": config})["id"]
    work = home.self_work_for(rem_id)
    work.clock = lambda: clock(0)
    return work


def task(
    rem: SelfWork,
    identity: str,
    provider: str,
    account: str = "",
    state: str = "executing",
) -> dict[str, Any]:
    """A task ``rem``'s self-work started, running on one account ("" its default sign-in)."""
    run = {
        "id": identity,
        "task_id": f"task-{identity}",
        "occurrence": identity,
        "state": state,
        "recipe": {"title": f"Task {identity}", "project_dir": "/work/alpha"},
        "config": {"provider": provider},
        "provider_account": {"name": account, "provider": provider, "source": "default"},
        "self_work": {"kind": "ticket"},
        "created_at": clock(1).isoformat(),
        **rems.tag(rem.rem_id),
    }
    with rem.home.store.connect() as db:
        rem.home.store.put(db, "runs", run)
    return run


def spend(
    data: Path,
    identity: str,
    provider: str,
    minutes: float,
    tokens: int,
    run_id: str | None = None,
    profile: str | None = None,
) -> None:
    """One recorded call, at ``clock(minutes)``."""
    record_invocation(
        invocation_id=identity,
        provider=provider,
        profile=profile,
        metadata={"total_tokens": tokens, "input_tokens": tokens, "output_tokens": 0},
        data_dir=data,
        run_id=run_id,
    )
    with usage_db(data, write=True) as db:
        db.execute(
            "UPDATE usage_invocations SET observed_at=? WHERE id=?",
            (clock(minutes).isoformat(), identity),
        )


def allowance_row(rem: SelfWork, minutes: float) -> str:
    with rem.home.store.read() as db:
        found = rem._daily_stat(db, clock(minutes))
    return str((found or {}).get("value") or "")


def test_a_codex_rems_report_shows_its_codex_allowance_never_the_default_rems_claude(capped):
    home, _, data = capped
    use_provider(home, "claude_code")
    # The default Rem's self-work used 14% of Claude Code's weekly allowance today.
    with home.store.connect() as db:
        home.store.set_setting(
            db,
            daily.STATE_KEY,
            {"day": daily.local_day(clock(0), NEW_YORK), "used": 14.0, "last": None},
        )
    cody = add_rem(home, "Cody", provider="codex", chat_provider="codex")
    task(cody, "cody-1", "codex")
    store_reading(data, 40, 0, provider="codex")
    store_reading(data, 50, 0)
    cody._track_daily(clock(1))
    # Codex rose 3 points while Cody's task ran on it; Claude Code rose 10, but not for Cody.
    store_reading(data, 43, 10, provider="codex")
    store_reading(data, 60, 10)
    cody._track_daily(clock(11))
    assert allowance_row(cody, 12) == "3% of the Codex weekly allowance"
    # The default Rem's own count is untouched by Cody's work.
    assert allowance_row(home.self_work, 12) == "14% of the Claude Code weekly allowance"
    # The report Cody posts when its self-work ends carries its own row.
    with home.store.read() as db:
        stat = cody._daily_stat(db, clock(12))
    assert stat is not None
    assert stat["accounts"] == [
        {"provider": "codex", "account": "", "measure": "weekly allowance", "used_percent": 3.0}
    ]
    # With a daily cap Cody's Settings view and limit name Codex too.
    revision = cody.view()["settings"]["revision"]
    cody.update_settings({"daily_allowance_percent": 2, "expected_revision": revision})
    view = cody.view()
    assert view["state"]["daily_allowance"]["provider"] == "codex"
    assert "the Codex weekly allowance" in view["state"]["daily_allowance"]["message"]
    assert "Claude" not in view["state"]["daily_allowance"]["message"]
    settings = view["settings"]
    store_reading(data, 43, 12, provider="codex")
    reason = cody._daily_limit(settings, clock(12))
    assert reason is not None and reason[0] == "daily_allowance"
    assert "3% of the Codex weekly allowance today" in reason[1]


def test_a_rem_with_separate_chat_and_work_providers_counts_each_on_its_own(capped):
    home, _, data = capped
    pip = add_rem(home, "Pip", provider="codex", chat_provider="claude_code")
    work = task(pip, "pip-1", "codex")
    store_reading(data, 40, 0, provider="codex")
    store_reading(data, 20, 0)
    # Both baselines are read before anything is spent: the work's and the chat's.
    pip._track_daily(clock(1))
    with home.store.read() as db:
        state = pip.store.setting(db, daily.STATE_KEY)
    assert state["last"]["percent"] == 20.0
    assert state["accounts"]["codex|"]["last"]["percent"] == 40.0
    # The task works on Codex; its update is written by Pip's chat on Claude Code, while
    # the user chats there too: Pip counts its share of Claude Code's rise by tokens.
    spend(data, "work-call", "codex", 6, 5000, run_id=work["id"])
    spend(data, "update-call", "claude_code", 8, 300, run_id=work["id"])
    spend(data, "user-chat", "claude_code", 9, 900)
    store_reading(data, 42, 10, provider="codex")
    store_reading(data, 24, 10)
    pip._track_daily(clock(11))
    assert allowance_row(pip, 12) == (
        "2% of the Codex weekly allowance; 1% of the Claude Code weekly allowance"
    )
    # Nothing counts for the default Rem, whose self-work ran nothing.
    assert allowance_row(home.self_work, 12) == ""
    # The report names each provider the tokens went to, the chat's update included.
    with home.store.read() as db, rems.acting_as(pip.rem_id):
        report = windows.build_report(
            db,
            {"id": "p", "started_at": clock(0).isoformat(), "from_seq": 0},
            clock(12),
            "America/New_York",
            data,
        )
    shown = {row["key"]: row["value"] for row in windows.card(report, clock(12), "user")["rows"]}
    assert shown["tokens_by_account"] == "Codex 5,000; Claude Code 300"
    assert shown["tokens"].startswith("5,300 ")


@pytest.fixture
def two_accounts(capped, monkeypatch: pytest.MonkeyPatch):
    home, fake, data = capped
    for name in ("home", "work"):
        provider_accounts.create_account(name, provider="codex", data_dir=data)
    monkeypatch.setattr(
        provider_accounts,
        "account_status",
        lambda profile, **_: {"state": provider_accounts.SIGNED_IN},
    )
    return home, fake, data


def test_a_rem_with_several_accounts_counts_each_and_shares_one_with_another_rem(two_accounts):
    home, _, data = two_accounts
    ada = add_rem(home, "Ada", provider="codex", chat_provider="codex")
    bo = add_rem(home, "Bo", provider="codex", chat_provider="codex")
    task(ada, "ada-home", "codex", "home")
    task(ada, "ada-work", "codex", "work")
    task(bo, "bo-work", "codex", "work")
    account_reading(data, "home", 10, 0)
    account_reading(data, "work", 30, 0)
    store_reading(data, 5, 0, provider="codex")
    ada._track_daily(clock(1))
    bo._track_daily(clock(1))
    account_reading(data, "home", 12, 10)
    account_reading(data, "work", 36, 10)
    store_reading(data, 9, 10, provider="codex")
    ada._track_daily(clock(11))
    bo._track_daily(clock(11))
    # Ada had the only task on home and one of the two on work, so half of work's rise.
    assert allowance_row(ada, 12) == (
        "2% of home's weekly allowance; 3% of work's weekly allowance"
    )
    assert allowance_row(bo, 12) == "3% of work's weekly allowance"
    # Codex's default sign-in rose, but neither Rem ran anything on it.
    assert "the Codex" not in allowance_row(ada, 12)
    # Pace to reset keeps room on work for both Rems' tasks, since they share its allowance.
    running = ada._running_on_accounts()
    work_key = daily.account_key("codex", provider_accounts_identity(data, "work"))
    home_key = daily.account_key("codex", provider_accounts_identity(data, "home"))
    assert running == {work_key: 2, home_key: 1}
    # Token limits count each Rem's own tasks only.
    spend(data, "ada-call", "codex", 5, 100, run_id="ada-work", profile="work")
    spend(data, "bo-call", "codex", 5, 900, run_id="bo-work", profile="work")
    assert ada._self_work_tokens(clock(0)) == 100
    assert bo._self_work_tokens(clock(0)) == 900


def provider_accounts_identity(data: Path, name: str) -> str:
    from gofer.core.usage_ledger import profile_usage_identity

    return profile_usage_identity(name, data)


def test_a_rems_task_uses_that_rems_own_self_work_account_choice(two_accounts):
    home, _, _ = two_accounts
    ada = add_rem(home, "Ada", provider="codex", chat_provider="codex")
    with home.store.connect() as db:
        home.store.set_setting(db, "self_work", {"provider_accounts": {"codex": "work"}})
        home.store.set_setting(
            db, rems.scoped("self_work", ada.rem_id), {"provider_accounts": {"codex": "home"}}
        )
    config = {"provider": "codex"}
    mine = task(ada, "r1", "codex", state="queued")
    default = task(home.self_work, "r2", "codex", state="queued")
    for run in (mine, default):
        # Queued and not given an account yet.
        run.pop("provider_account")
        with home.store.connect() as db:
            home.store.put(db, "runs", run)
    assert home._run_account(mine, config, "codex") == "home"
    assert home._run_account(default, config, "codex") == "work"


def test_a_rise_is_split_by_running_share_and_by_called_tokens():
    start = daily.advance({}, {**_reading(40, 0)}, True, clock(0), NEW_YORK, share=0.5)
    assert start["last"]["share"] == 0.5
    after = daily.advance(start, _reading(46, 10), True, clock(10), NEW_YORK, share=0.5)
    assert after["used"] == 3.0
    # Not running there, but its calls used a quarter of the account's tokens.
    idle = daily.advance({}, _reading(20, 0), False, clock(0), NEW_YORK)
    idle = daily.advance(idle, _reading(24, 10), False, clock(10), NEW_YORK, called=0.25)
    assert idle["used"] == 1.0
    calls = [
        {"key": "k", "run_id": "mine", "tokens": 300, "observed_at": clock(5).isoformat()},
        {"key": "k", "run_id": "", "tokens": 900, "observed_at": clock(6).isoformat()},
        {"key": "k", "run_id": "mine", "tokens": 999, "observed_at": clock(20).isoformat()},
        {"key": "other", "run_id": "mine", "tokens": 50, "observed_at": clock(5).isoformat()},
    ]
    assert daily.call_share(calls, {"mine"}, "k", clock(0), clock(10)) == 0.25
    assert daily.call_share(calls, {"theirs"}, "k", clock(0), clock(10)) == 0.0


def _reading(percent: float, minutes: float) -> dict[str, Any]:
    from tests.unit.test_self_work_daily_cap import reading

    return reading(percent, minutes)


def test_every_report_row_fits_what_the_phone_keeps():
    from gofer.ui import rem_self_work_stats as stats

    many = [
        {
            "provider": "grok",
            "account": f"account-with-a-rather-long-name-{n}",
            "total_tokens": 10**9,
        }
        for n in range(stats.MAX_ACCOUNTS)
    ]
    report = {
        "stats": {
            "commits_landed": 0,
            "landed_tasks": 0,
            "tokens": {"reported": True, "total": 1, "input": 1, "output": 0},
            "accounts": many,
        },
        "allowance": {"value": "; ".join(["2.3% of grok's monthly credits (daily cap 10%)"] * 20)},
        "stop": {"condition": "x" * 1000},
    }
    rows = {row["key"]: row["value"] for row in stats.rows(report, "you turned it off")}
    assert len(rows["allowance"]) == len(rows["tokens_by_account"]) == stats.VALUE_MAX
    assert max(len(value) for value in rows.values()) == stats.VALUE_MAX


def test_after_a_long_gap_the_chat_accounts_calls_are_not_weighed(capped):
    home, _, data = capped
    pip = add_rem(home, "Pip", provider="codex", chat_provider="claude_code")
    work = task(pip, "pip-1", "codex", state="succeeded")
    store_reading(data, 20, 0)
    pip._track_daily(clock(1))
    # Raticode was closed for 7 hours: the update call can't be weighed against the rise.
    late = 7 * 60
    spend(data, "update-call", "claude_code", late - 5, 300, run_id=work["id"])
    store_reading(data, 30, late)
    pip._track_daily(clock(late + 1))
    assert allowance_row(pip, late + 2) == ""
    # Within the bound, the same call counts its share (all of the account's tokens here).
    spend(data, "update-2", "claude_code", late + 10, 300, run_id=work["id"])
    store_reading(data, 31, late + 20)
    pip._track_daily(clock(late + 21))
    assert allowance_row(pip, late + 22) == "1% of the Claude Code weekly allowance"
