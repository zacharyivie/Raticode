"""The Rems list, each Rem's own settings, and the chat routing rules."""

from __future__ import annotations

import random
import time
from pathlib import Path
from typing import Any

import pytest

from gofer.ui import rems
from gofer.ui.rem_home_store import RemHomeStore


@pytest.fixture
def store(tmp_path: Path) -> RemHomeStore:
    return RemHomeStore(tmp_path)


def test_default_rem_is_always_first_and_named_rem(store: RemHomeStore) -> None:
    with store.connect() as db:
        listed = rems.everyone(db, store)
        assert listed == [rems.default_rem()]
        with pytest.raises(rems.RemRefused, match="always named Rem"):
            rems.edit(db, store, "rem", {"name": "Boss"})
        with pytest.raises(rems.RemRefused, match="can't be removed"):
            rems.remove(db, store, "rem", {})
        # Its other settings still change, under the plain keys.
        rems.edit(db, store, "rem", {"name": "Rem", "max_threads": 3})
        assert store.setting(db, "self_work")["max_threads"] == 3


def test_omitted_pictures_use_least_used_colors_in_palette_order(store: RemHomeStore) -> None:
    with store.connect() as db:
        added = [rems.add(db, store, {"name": f"Rat{i}"}) for i in range(12)]
        expected = [*rems.PICTURES, *rems.PICTURES[:4]]
        assert [item["picture"] for item in added] == expected
        assert [item["picture"] for item in rems.added(db, store)] == expected

        # Former Rems keep their pictures but no longer count toward the next choice.
        rems.remove(db, store, added[1]["id"], {})
        assert rems.add(db, store, {"name": "Pax"})["picture"] == "amber"
        rems.remove(db, store, added[2]["id"], {})
        assert rems.add(db, store, {"name": "Cody", "picture": "teal"})["picture"] == "teal"
        assert rems.former(db, store)[added[2]["id"]]["picture"] == "rose"


def test_add_edit_remove_keep_settings_per_rem(store: RemHomeStore, tmp_path: Path) -> None:
    project = str(tmp_path / "auto-day-trading")
    with store.connect() as db:
        juno = rems.add(
            db,
            store,
            {
                "name": "Hamtaro",
                "picture": "amber",
                "instructions": "Security reviews",
                "projects": [project, project],
                "max_threads": 4,
                "config": {"provider": "codex", "provider_accounts": {"codex": "spare"}},
            },
        )
        identity = juno["id"]
        assert identity.startswith("hamtaro-")
        assert store.setting(db, f"self_work_projects@{identity}")["projects"] == [project]
        own = store.setting(db, f"self_work@{identity}")
        assert own["max_threads"] == 4 and own["enabled"] is False
        # The default Rem's keys are untouched.
        assert store.setting(db, "self_work_projects") == {}
        base = {"provider": "claude_code", "provider_accounts": {"claude_code": "main"}}
        merged = rems.config_for(base, store.setting(db, f"config@{identity}"))
        assert merged["provider"] == "codex"
        assert merged["provider_accounts"] == {"claude_code": "main", "codex": "spare"}

        with pytest.raises(rems.RemRefused, match="already named Rem"):
            rems.add(db, store, {"name": "rem"})
        with pytest.raises(rems.RemRefused, match="already a Rem named"):
            rems.add(db, store, {"name": "hamtaro"})
        with pytest.raises(rems.RemRefused, match="one word"):
            rems.add(db, store, {"name": "two words"})
        with pytest.raises(rems.RemRefused, match="changed since"):
            rems.edit(db, store, identity, {"name": "Ham", "revision": 0})

        rems.edit(db, store, identity, {"name": "Ham", "revision": 1})
        assert (rems.find(db, store, identity) or {})["name"] == "Ham"

        db.execute(
            "INSERT INTO kanban_tickets VALUES('t1','todo',?)",
            (f'{{"id": "t1", "assignee_rem": "{identity}"}}',),
        )
        rems.remove(db, store, identity, {})
        assert rems.added(db, store) == []
        assert rems.former(db, store)[identity]["name"] == "Ham"
        body = db.execute("SELECT body FROM kanban_tickets WHERE id='t1'").fetchone()[0]
        assert "assignee_rem" not in body
        assert store.setting(db, f"self_work@{identity}") == {}


def test_a_new_rem_never_reuses_a_live_or_removed_rems_id(
    store: RemHomeStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    # "Juno" and "Juno_" share the slug "juno". The suffix generator repeats itself here,
    # the way a 4-hex suffix eventually does among many Rems.
    suffixes = iter(["aaaa", "aaaa", "cccc", "bbbb", "bbbb", "dddd"])
    asked: list[int] = []

    def repeating(nbytes: int) -> str:
        asked.append(nbytes)
        return next(suffixes)

    monkeypatch.setattr(rems.secrets, "token_hex", repeating)
    with store.connect() as db:
        juno = rems.add(
            db,
            store,
            {"name": "Juno", "config": {"provider_accounts": {"codex": "juno-only"}}},
        )
        assert juno["id"] == "juno-aaaa"
        assert store.setting(db, "config@juno-aaaa")["provider_accounts"] == {"codex": "juno-only"}
        rems.remove(db, store, juno["id"], {})
        # Removal keeps the old Rem's config and its name for old messages.
        assert store.setting(db, "config@juno-aaaa")["provider_accounts"]
        # A key left by some other Rem whose id was never recorded anywhere else.
        store.set_setting(db, "conversation@juno-cccc", {"messages": [{"text": "old"}]})

        again = rems.add(db, store, {"name": "Juno_"})
        assert again["id"] == "juno-bbbb"
        assert again["id"] != juno["id"]
        assert "provider_accounts" not in store.setting(db, f"config@{again['id']}")
        assert store.setting(db, f"conversation@{again['id']}") == {}

        # A live Rem's id is skipped too.
        third = rems.add(db, store, {"name": "Juno-"})
        assert third["id"] == "juno-dddd"
    # New ids take 4 random bytes.
    assert set(asked) == {4}


def test_scoped_keys_follow_the_acting_rem() -> None:
    assert rems.scoped("self_work") == "self_work"
    with rems.acting_as("juno-1a2b"):
        assert rems.current() == "juno-1a2b"
        assert rems.scoped("self_work") == "self_work@juno-1a2b"
        assert rems.scoped("memories") == "memories"
        assert rems.tag() == {"rem_id": "juno-1a2b"}
    assert rems.current() == "rem" and rems.tag() == {}


def test_mentions_find_each_addressed_rem_in_order() -> None:
    listed = [{"id": "j", "name": "Juno"}, {"id": "p", "name": "Pax"}, {"id": "h", "name": "Ham"}]
    assert rems.mentioned("@juno pause the backtests", listed) == ["j"]
    assert rems.mentioned("Juno, pause the backtests. Pax, did the build pass?", listed) == [
        "j",
        "p",
    ]
    assert rems.mentioned("email me@juno.dev about Pax's car", listed) == []
    assert rems.mentioned("ask @Hamtaro", listed) == []


def test_a_long_run_of_blank_lines_never_stalls_the_mention_check() -> None:
    # Each waiting message is checked on every send, typing ping and tick while Rem's
    # store is locked. The "Pax, ..." pattern used to backtrack over every newline in a
    # run: 40,000 of them took about 13 s for two Rems, and a 100,000-character message
    # far longer.
    listed = [{"id": "rem", "name": "Rem"}, {"id": "p", "name": "Pax"}]
    blank = "x" + "\n" * 40_000
    started = time.perf_counter()
    assert rems.mentioned(blank, listed) == []
    assert rems.mentioned(blank + "Pax, did the build pass?", listed) == ["p"]
    assert time.perf_counter() - started < 1.0
    # Space around a name still counts the way it did.
    assert rems.mentioned("Juno is busy.\n\n\t  Pax, did the build pass?", listed) == ["p"]
    assert rems.mentioned("done.   Pax, next", listed) == ["p"]
    assert rems.mentioned("x \nPax, next", listed) == []
    assert rems.mentioned("x\n\nPax , next", listed) == ["p"]


def test_named_projects_and_candidates(tmp_path: Path) -> None:
    projects = [
        {"root": str(tmp_path / "auto-day-trading")},
        {"root": str(tmp_path / "website"), "name": "Docs site"},
    ]
    text = "do xyz in auto-day-trading please"
    roots = rems.named_projects(text, projects)
    assert roots == [str(tmp_path / "auto-day-trading")]
    assert rems.named_projects("fix the docs site header", projects) == [str(tmp_path / "website")]
    listed = [{"id": "rem", "name": "Rem"}, {"id": "a", "name": "A"}, {"id": "b", "name": "B"}]
    enabled = {"rem": roots, "a": roots, "b": [str(tmp_path / "website")]}
    assert rems.candidates(roots, enabled, listed) == ["a"]


def test_quick_questions_stay_with_the_default_rem() -> None:
    assert rems.quick_question("How's the trading bot doing?")
    assert not rems.quick_question("Can you fix the login bug in auto-day-trading?")
    assert not rems.quick_question("Add a dark mode toggle to the dashboard.")


def test_read_routes_keeps_only_allowed_targets() -> None:
    messages = [{"id": "m1"}, {"id": "m2"}]
    raw = {"routes": [{"message": "m1", "to": "a"}, {"message": "m2", "to": "zzz"}]}
    assert rems.read_routes(raw, messages, {"m1": {"a"}, "m2": {"a"}}) == {"m1": "a"}


def test_a_rem_approving_its_own_tickets_needs_confirmation(store: RemHomeStore) -> None:
    """The same rule as Settings › Rem: turning auto-approval on needs confirm_auto_approve."""
    from gofer.cli.client import CliError
    from gofer.cli.commands import rem_rems

    with store.connect() as db:
        with pytest.raises(rems.RemRefused, match="Confirm first"):
            rems.add(db, store, {"name": "Pax", "auto_approve_proposals": True})
        pax = rems.add(db, store, {"name": "Pax"})["id"]
        for rem_id in (pax, "rem"):
            with pytest.raises(rems.RemRefused, match="Confirm first"):
                rems.edit(db, store, rem_id, {"auto_approve_proposals": True})
            assert not store.setting(db, rems.scoped("self_work", rem_id)).get(
                "auto_approve_proposals"
            )
            rems.edit(
                db, store, rem_id, {"auto_approve_proposals": True, "confirm_auto_approve": True}
            )
            settings = store.setting(db, rems.scoped("self_work", rem_id))
            assert settings["auto_approve_proposals"] is True
            assert "confirm_auto_approve" not in settings
            # Saving it again while on, or turning it off, needs no confirmation.
            rems.edit(db, store, rem_id, {"auto_approve_proposals": True})
            rems.edit(db, store, rem_id, {"auto_approve_proposals": False})
    # The CLI asks for --confirm-auto-approve before it sends anything.
    with pytest.raises(CliError, match="--confirm-auto-approve"):
        rem_rems._body(approve_own="on")
    assert rem_rems._body(approve_own="on", confirm_auto_approve=True) == {
        "auto_approve_proposals": True,
        "confirm_auto_approve": True,
    }
    assert rem_rems._body(approve_own="off") == {"auto_approve_proposals": False}


def test_the_default_rems_shared_config_is_never_written_from_the_rems_path(
    store: RemHomeStore, tmp_path: Path
) -> None:
    shared = {"projects": [{"root": str(tmp_path)}], "provider": "codex", "brain": {"on": True}}
    with store.connect() as db:
        store.set_setting(db, "config", shared)
        for config in ({"chat_model": "x"}, {}):
            with pytest.raises(rems.RemRefused, match="Settings › Rem"):
                rems.edit(db, store, "rem", {"config": config})
            with pytest.raises(rems.RemRefused, match="Settings › Rem"):
                rems.edit(db, store, "rem", {"max_threads": 3, "config": config})
            assert store.setting(db, "config") == shared
        # Nothing else in a refused change was written either.
        assert "max_threads" not in store.setting(db, "self_work")


@pytest.mark.parametrize(
    ("config", "refusal"),
    [
        ({"provider": "bogus"}, "providers shown for its work"),
        ({"chat_provider": "bogus"}, "providers shown for its chat"),
        ({"provider": 5}, "providers shown for its work"),
        ({"provider": ["x"]}, "providers shown for its work"),
        ({"chat_provider": {}}, "providers shown for its chat"),
        ({"model": 5}, "work model"),
        ({"effort": ["x"]}, "work effort"),
        ({"chat_model": "m" * 257}, "chat model"),
        ({"chat_effort": None}, "chat effort"),
        ({"provider_accounts": {"x": 3}}, "accounts only for the providers shown"),
        ({"provider_accounts": {"codex": 3}}, "account for Codex"),
        ({"provider_accounts": {"codex": "a" * 129}}, "account for Codex"),
    ],
)
def test_a_rems_own_models_and_accounts_follow_settings_rems_rules(
    store: RemHomeStore, config: dict[str, Any], refusal: str
) -> None:
    """Refused in plain words before anything is written, by add and by edit alike."""
    with store.connect() as db:
        pax = rems.add(db, store, {"name": "Pax", "config": {"provider": "codex"}})["id"]
        before = rems.stored(db, store)
        own = store.setting(db, f"config@{pax}")
        with pytest.raises(rems.RemRefused, match=refusal):
            rems.add(db, store, {"name": "Juno", "config": config})
        with pytest.raises(rems.RemRefused, match=refusal):
            rems.edit(db, store, pax, {"name": "Ham", "config": config, "revision": 1})
        assert rems.stored(db, store) == before
        assert store.setting(db, f"config@{pax}") == own
        keys = db.execute("SELECT key FROM settings WHERE key LIKE '%@%'").fetchall()
        assert sorted(key for (key,) in keys) == [f"config@{pax}", f"self_work@{pax}"]


def test_a_rems_own_models_and_accounts_keep_what_both_apps_send(store: RemHomeStore) -> None:
    """Empty providers are "Same as Rem"; an empty account is dropped as before."""
    config = {
        "provider": "",
        "model": "",
        "effort": "",
        "chat_provider": "claude_code",
        "chat_model": "claude-opus-5-5",
        "chat_effort": "high",
        "provider_accounts": {"claude_code": "main", "codex": ""},
    }
    with store.connect() as db:
        pax = rems.add(db, store, {"name": "Pax", "config": config})["id"]
        assert store.setting(db, f"config@{pax}") == {
            **config,
            "provider_accounts": {"claude_code": "main"},
        }


def test_a_revision_that_isnt_a_number_is_refused_in_words(store: RemHomeStore) -> None:
    with store.connect() as db:
        pax = rems.add(db, store, {"name": "Pax"})["id"]
        revisions: list[Any] = ["abc", [1], {}, True, 1.5e400]
        for revision in revisions:
            for change in (
                lambda: rems.add(db, store, {"name": "Juno", "revision": revision}),
                lambda: rems.edit(db, store, pax, {"name": "Ham", "revision": revision}),
                lambda: rems.remove(db, store, pax, {"revision": revision}),
            ):
                with pytest.raises(rems.RemRefused, match="revision is a whole number"):
                    change()
        # The CLI sends remove's revision as query text, which still counts.
        rems.remove(db, store, pax, {"revision": "1"})
        assert rems.added(db, store) == []


def test_a_rems_self_work_switches_take_only_on_or_off(store: RemHomeStore) -> None:
    """A 1, "yes" or "false" would be stored as on, past the auto-approve confirmation."""
    with store.connect() as db:
        for value in (1, "yes", "false", None, [True]):
            with pytest.raises(rems.RemRefused, match="Expected on or off"):
                rems.add(db, store, {"name": "Pax", "auto_approve_proposals": value})
        pax = rems.add(db, store, {"name": "Pax"})["id"]
        for rem_id in (pax, "rem"):
            for flag in rems.SELF_WORK_FLAGS:
                for value in (1, "yes", "false", "no", 0):
                    with pytest.raises(rems.RemRefused, match="Expected on or off"):
                        rems.edit(db, store, rem_id, {flag: value})
            settings = store.setting(db, rems.scoped("self_work", rem_id))
            assert not settings.get("auto_approve_proposals")
            assert not settings.get("auto_pull_backlog")
            assert settings.get("enabled") is (False if rem_id == pax else None)
        assert [item["name"] for item in rems.added(db, store)] == ["Pax"]


CLAUDE_REM = {
    "provider": "claude_code",
    "model": "claude-opus-5-5",
    "effort": "high",
    "chat_provider": "claude_code",
    "chat_model": "sonnet[1m]",
    "chat_effort": "medium",
}


def test_a_codex_rem_with_no_model_runs_codex_default_never_a_claude_model(
    store: RemHomeStore,
) -> None:
    """Cody: Codex picked for work and chat, model left at default (the saved shape)."""
    from gofer.ui.rem_home_models import chat_config

    with store.connect() as db:
        store.set_setting(db, "config", CLAUDE_REM)
        cody = rems.add(
            db,
            store,
            {
                "name": "Cody",
                "config": {
                    "provider": "codex",
                    "model": "",
                    "chat_provider": "codex",
                    "chat_model": "",
                },
            },
        )["id"]
        config = rems.ScopedStore(store, cody).setting(db, "config")
    assert (config["provider"], config["model"], config["effort"]) == ("codex", "cli-default", "")
    chat = chat_config(config)
    assert (chat["provider"], chat["model"], chat["effort"]) == ("codex", "cli-default", "")


def test_same_as_rem_account_follows_rems_account(store: RemHomeStore) -> None:
    # The desktop's "Same as Rem" saves an empty account; it must follow Rem's choice,
    # not mean the provider's default sign-in.
    base = {"provider_accounts": {"codex": "auto", "claude_code": "main"}}
    merged = rems.config_for(base, {"provider_accounts": {"codex": "", "claude_code": "spare"}})
    assert merged["provider_accounts"] == {"codex": "auto", "claude_code": "spare"}
    with store.connect() as db:
        identity = rems.add(
            db, store, {"name": "Pax", "config": {"provider_accounts": {"codex": "spare"}}}
        )["id"]
        rems.edit(db, store, identity, {"config": {"provider_accounts": {"codex": ""}}})
        assert store.setting(db, f"config@{identity}").get("provider_accounts") in (None, {})


def test_switching_a_rems_provider_drops_the_other_providers_model() -> None:
    # Same provider as the default Rem: an empty model and effort still follow it.
    same = rems.config_for(CLAUDE_REM, {"provider": "claude_code", "model": ""})
    assert (same["model"], same["effort"]) == ("claude-opus-5-5", "high")
    # Its own pick on another provider stays.
    own = rems.config_for(CLAUDE_REM, {"provider": "codex", "model": "gpt-5.5", "effort": "low"})
    assert (own["provider"], own["model"], own["effort"]) == ("codex", "gpt-5.5", "low")
    # Chat switched alone: the work selection stays the default Rem's.
    chat = rems.config_for(CLAUDE_REM, {"chat_provider": "codex"})
    assert (chat["chat_provider"], chat["chat_model"], chat["chat_effort"]) == ("codex", "", "")
    assert chat["model"] == "claude-opus-5-5"
    # A saved model from another maker never runs, even when the Rem saved it itself.
    wrong = rems.config_for(CLAUDE_REM, {"provider": "codex", "model": "claude-opus-5-5"})
    assert (wrong["model"], wrong["effort"]) == ("cli-default", "")
    # Apps that run several makers' models keep any model.
    cursor = rems.config_for(CLAUDE_REM, {"provider": "cursor", "model": "claude-4-sonnet"})
    assert cursor["model"] == "claude-4-sonnet"
    assert rems.model_fits("codex", "gpt-5.5") and rems.model_fits("codex", "o3")
    assert not rems.model_fits("claude_code", "gpt-5.5")
    assert rems.model_fits("claude_code", "sonnet[1m]") and rems.model_fits("codex", "my-model")


def test_saved_rems_and_unfinished_runs_with_a_mismatched_model_are_repaired(
    store: RemHomeStore,
) -> None:
    with store.connect() as db:
        store.set_setting(db, "config", {**CLAUDE_REM, "provider": "codex", "model": ""})
        store.set_setting(db, "config@cody-f70f", {"model": "claude-opus-5-5", "effort": "high"})
        store.set_setting(db, "config@pax-0001", {"provider": "codex", "model": "gpt-5.5"})
        stuck = {"provider": "codex", "model": "claude-opus-5-5", "effort": "high"}
        for identity, state in (("queued-run", "queued"), ("old-run", "blocked")):
            store.put(
                db,
                "runs",
                {
                    "id": identity,
                    "task_id": "t",
                    "occurrence": identity,
                    "state": state,
                    "rem_id": "cody-f70f",
                    "config": dict(stuck),
                },
            )
        # One malformed run body doesn't stop the repair, or Rem's recovery with it.
        db.execute("INSERT INTO runs VALUES('broken', 't', 'broken', 'queued', '{not json')")
        # Only unfinished runs are read, through the state index: recovery holds the lock.
        plan = " ".join(
            str(row[-1])
            for row in db.execute(
                "EXPLAIN QUERY PLAN SELECT body FROM runs WHERE state IN (?, ?)",
                ("queued", "paused"),
            )
        )
        assert "run_state" in plan and "SCAN runs" not in plan
        changed = rems.repair_models(db, store)
        assert changed == ["config@cody-f70f", "queued-run"]
        assert store.setting(db, "config@cody-f70f") == {"model": "", "effort": ""}
        assert store.setting(db, "config@pax-0001")["model"] == "gpt-5.5"
        queued = store.get(db, "runs", "queued-run")["config"]
        assert (queued["model"], queued["effort"]) == ("cli-default", "")
        # Finished runs are history and stay as they ran.
        assert store.get(db, "runs", "old-run")["config"]["model"] == "claude-opus-5-5"
        # It runs once per data folder: saves and config_for keep models with their provider.
        store.set_setting(db, "config@cody-f70f", {"model": "claude-opus-5-5"})
        assert rems.repair_models(db, store) == []
        assert store.setting(db, "config@cody-f70f") == {"model": "claude-opus-5-5"}
        cody = rems.config_for(store.setting(db, "config"), {"model": "claude-opus-5-5"})
        assert cody["model"] == "cli-default"


def test_bundled_rat_names_are_valid_one_word_names() -> None:
    names = rems.name_list()
    assert len(names) > 250 and "Remy" in names
    assert all(rems.NAME.fullmatch(name) for name in names)
    assert len({name.casefold() for name in names}) == len(names)


def test_suggested_name_is_random_and_never_one_a_rem_uses() -> None:
    names = rems.name_list()
    # The list holds "Rem" itself; the default Rem's name is never suggested.
    assert "Rem" in names
    seen = {rems.suggested_name([], random.Random(seed)) for seed in range(200)}
    assert len(seen) > 50 and "Rem" not in seen and seen <= set(names)
    taken = [name.upper() for name in names[:-1]]
    # Compared without case: only the one free name is left.
    for seed in range(20):
        assert rems.suggested_name(taken, random.Random(seed)) == names[-1]


def test_suggested_name_numbers_a_list_name_when_every_one_is_used() -> None:
    names = rems.name_list()
    picked = rems.suggested_name(names, random.Random(1))
    assert picked[-1] == "2" and picked[:-1] in names and rems.NAME.fullmatch(picked)
    every_two = [*names, *(f"{name}2" for name in names)]
    picked = rems.suggested_name(every_two, random.Random(1))
    assert picked[-1] == "3" and picked[:-1] in names


def test_a_rem_added_with_a_blank_name_gets_an_unused_rat_name(
    store: RemHomeStore, tmp_path: Path
) -> None:
    with store.connect() as db:
        # A typed name is kept as typed.
        assert rems.add(db, store, {"name": "  Biscuit "})["name"] == "Biscuit"
        listing = rems.listing(db, store, tmp_path)
        shown = listing["suggested_name"]
        assert shown in rems.name_list() and shown.casefold() not in {"rem", "biscuit"}
        # Left blank, the Rem takes the name the form showed.
        added = rems.add(db, store, {"name": "", "suggested_name": shown})
        assert added["name"] == shown and added["id"].startswith(f"{shown.casefold()}-")
        # A shown name another Rem took meanwhile, or none at all, gets a fresh unused one.
        again = rems.add(db, store, {"suggested_name": shown.lower()})
        blank = rems.add(db, store, {"name": "  "})
        used = [r["name"].casefold() for r in rems.everyone(db, store)]
        assert len(used) == len(set(used)) == 5
        for item in (again, blank):
            assert item["name"] in rems.name_list() and item["name"] != "Rem"
        # A typed name another Rem has is still refused, not renamed.
        with pytest.raises(rems.RemRefused, match="already a Rem named"):
            rems.add(db, store, {"name": shown.upper()})


def test_listing_counts_each_rems_open_tickets_and_objectives_for_remove(
    store: RemHomeStore, tmp_path: Path
) -> None:
    with store.connect() as db:
        hamtaro = rems.add(db, store, {"name": "Hamtaro"})["id"]
        statuses = ["backlog", "todo", "in_progress", "done", "archived"]
        for index, status in enumerate(statuses):
            db.execute(
                "INSERT INTO kanban_tickets VALUES(?, ?, ?)",
                (f"h{index}", status, f'{{"assignee_rem": "{hamtaro}"}}'),
            )
        # A ticket without assignee_rem is the default Rem's.
        db.execute("INSERT INTO kanban_tickets VALUES('r1', 'blocked', '{}')")
        items: list[dict[str, Any]] = [
            {"id": f"o{n}", "text": f"Objective number {n}"} for n in range(5)
        ]
        items.append({"id": "done", "text": "Finished objective here", "done": True})
        store.set_setting(db, f"self_work_objectives@{hamtaro}", {"revision": 1, "items": items})
        listed = {item["id"]: item for item in rems.listing(db, store, tmp_path)["rems"]}
        assert (listed[hamtaro]["open_tickets"], listed[hamtaro]["open_objectives"]) == (3, 5)
        assert (listed["rem"]["open_tickets"], listed["rem"]["open_objectives"]) == (1, 0)


def test_listing_names_the_rem_each_rems_tickets_go_to_as_its_instructions_say(
    store: RemHomeStore, tmp_path: Path
) -> None:
    with store.connect() as db:
        cody = rems.add(
            db,
            store,
            {
                "name": "Cody",
                "instructions": "Security reviews that create tickets for Rem to handle.",
            },
        )["id"]
        # "Rem fixes them" names who fixes, not whom the tickets go to.
        pax = rems.add(
            db,
            store,
            {
                "name": "Pax",
                "instructions": "Security review. File findings on the board; Rem fixes them.",
            },
        )["id"]
        listed = {item["id"]: item for item in rems.listing(db, store, tmp_path)["rems"]}
        assert listed[cody]["tickets_go_to"] == "rem"
        assert listed[pax]["tickets_go_to"] is None
        assert listed["rem"]["tickets_go_to"] is None
        # Saving new instructions changes it on the next listing.
        rems.edit(db, store, pax, {"instructions": "Assign every finding to Cody."})
        listed = {item["id"]: item for item in rems.listing(db, store, tmp_path)["rems"]}
        assert listed[pax]["tickets_go_to"] == cody


def test_picture_parts_survive_reopening_and_legacy_edits(store: RemHomeStore) -> None:
    parts = {"version": 1, "face": "sleepy", "ears": "folded", "fur": "rose", "background": "sky"}
    with store.connect() as db:
        old = rems.add(db, store, {"name": "Pax", "picture": "amber"})
        item = rems.add(db, store, {"name": "Cody", "picture_parts": parts})
        assert item["picture"] == "rose"
    with store.connect() as db:
        assert rems.added(db, store) == [old, {**item, "picture_parts": parts}]
        assert "picture_parts" not in old
        assert rems.edit(db, store, item["id"], {"name": "Juno"})["picture_parts"] == parts
        changed = rems.edit(db, store, item["id"], {"picture": "lime"})
        assert changed["picture_parts"] == {**parts, "fur": "lime"}
        assert changed["picture"] == "lime"
        rems.remove(db, store, old["id"], {})
        assert rems.former(db, store)[old["id"]] == {"name": "Pax", "picture": "amber"}


def test_picture_parts_are_checked_before_saving(store: RemHomeStore) -> None:
    parts = {"version": 1, "face": "curious", "ears": "round", "fur": "teal", "background": "lime"}
    with store.connect() as db:
        item = rems.add(db, store, {"name": "Pax", "picture": "violet"})
        before = rems.stored(db, store)
        invalid: Any
        for invalid in (
            None,
            [],
            "teal",
            {},
            {**parts, "version": True},
            {**parts, "version": 1.0},
            {**parts, "version": 2},
            {**parts, "extra": "field"},
            {**parts, "face": []},
            *({**parts, key: "unknown"} for key in parts),
            *({key: val for key, val in parts.items() if key != missing} for missing in parts),
        ):
            with pytest.raises(rems.RemRefused):
                rems.add(db, store, {"name": "Cody", "picture_parts": invalid})
            with pytest.raises(rems.RemRefused):
                rems.edit(db, store, item["id"], {"name": "Juno", "picture_parts": invalid})
        with pytest.raises(rems.RemRefused, match="default Rem"):
            rems.edit(db, store, "rem", {"picture_parts": parts})
        assert rems.stored(db, store) == before
