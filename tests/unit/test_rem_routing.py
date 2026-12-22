"""Rem routes each message to the Rem that should answer it, and hands it to that Rem's lane."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from gofer.ui import rem_routing, rems
from gofer.ui.rem_home_store import RemHomeStore


@pytest.fixture
def setup(tmp_path: Path) -> tuple[RemHomeStore, dict[str, str], list[dict[str, Any]]]:
    store = RemHomeStore(tmp_path / "data")
    trading = str(tmp_path / "auto-day-trading")
    website = str(tmp_path / "website")
    with store.connect() as db:
        ham = rems.add(
            db, store, {"name": "Hamtaro", "projects": [trading], "instructions": "Security"}
        )
        pax = rems.add(db, store, {"name": "Pax", "projects": [trading, website]})
    projects = [{"root": trading}, {"root": website}]
    return store, {"ham": ham["id"], "pax": pax["id"]}, projects


def test_no_added_rems_means_no_routing_call(tmp_path: Path) -> None:
    store = RemHomeStore(tmp_path)

    def ask(system: str, prompt: str) -> dict[str, Any]:
        raise AssertionError("asked")

    assert rem_routing.route(store, [{"id": "m", "body": "@Pax hi"}], [], ask) == {
        "m": (["rem"], False)
    }


def test_names_replies_and_projects_pick_the_rem(setup) -> None:  # noqa: ANN001
    store, ids, projects = setup
    asked: list[str] = []

    def ask(system: str, prompt: str) -> dict[str, Any]:
        asked.append(prompt)
        listed = json.loads(prompt)
        assert {r["name"] for r in listed["rems"]} == {"Rem", "Hamtaro", "Pax"}
        return {"routes": [{"message": "work", "to": ids["ham"], "why": "security"}]}

    with store.connect() as db:
        store.message(db, "Backtest done", identity="from-pax", rem_id=ids["pax"])
    read = [
        {"id": "named", "body": "Hamtaro, pause it. Pax, did the build pass?"},
        {"id": "reply", "body": "thanks", "refers_to": "from-pax"},
        {"id": "work", "body": "Find vulnerabilities in auto-day-trading"},
        {"id": "plain", "body": "What's on my calendar?"},
        {"id": "only-pax", "body": "fix the header on the website"},
    ]
    routes = rem_routing.route(store, read, projects, ask)

    assert routes["named"] == ([ids["ham"], ids["pax"]], False)
    assert routes["reply"] == ([ids["pax"]], False)
    assert routes["work"] == ([ids["ham"]], True)
    assert routes["plain"] == (["rem"], False)
    # The model picks for both project messages; it named only one, so the other falls
    # back to its only candidate.
    assert routes["only-pax"] == ([ids["pax"]], True)
    assert len(asked) == 1


def test_quick_questions_stay_with_rem_when_the_call_fails(setup) -> None:  # noqa: ANN001
    store, ids, projects = setup

    def ask(system: str, prompt: str) -> dict[str, Any]:
        raise RuntimeError("offline")

    routes = rem_routing.route(
        store,
        [
            {"id": "q", "body": "How's auto-day-trading doing?"},
            {"id": "w", "body": "Add a dark mode toggle to auto-day-trading"},
        ],
        projects,
        ask,
    )
    assert routes["q"] == (["rem"], False)
    assert routes["w"] == ([ids["ham"]], True)


def test_a_fallback_pick_is_marked_as_a_guess(setup) -> None:  # noqa: ANN001
    store, ids, projects = setup
    work = {"id": "w", "body": "Add a dark mode toggle to auto-day-trading"}
    question = {"id": "q", "body": "How's auto-day-trading doing?"}

    def offline(system: str, prompt: str) -> dict[str, Any]:
        raise RuntimeError("offline")

    def no_answer(system: str, prompt: str) -> dict[str, Any]:
        return {"routes": []}

    def picks_pax(system: str, prompt: str) -> dict[str, Any]:
        return {"routes": [{"message": "w", "to": ids["pax"]}]}

    # The call failed or named nobody: work goes to the first Rem with the project, a guess.
    for ask in (offline, no_answer, None):
        guessed: set[str] = set()
        routes = rem_routing.route(store, [work, question], projects, ask, guessed)
        assert routes["w"] == ([ids["ham"]], True) and guessed == {"w"}
        # A quick question stays with the default Rem, which is no guess.
        assert routes["q"] == (["rem"], False)
    guessed = set()
    assert rem_routing.route(store, [work], projects, picks_pax, guessed) == {
        "w": ([ids["pax"]], True)
    }
    assert guessed == set()
    with store.connect() as db:
        for identity in ("w", "x"):
            store.message(db, identity, identity=identity, role="user")
        rem_routing.mark_routed(db, {"w": ([ids["ham"]], True), "x": ([ids["pax"]], True)}, {"w"})
        stored = {
            row[0]: json.loads(row[1])
            for row in db.execute("SELECT id, body FROM messages WHERE id IN ('w','x')")
        }
    assert stored["w"]["route_guess"] is True and stored["w"]["auto_routed"] is True
    assert "route_guess" not in stored["x"]


def test_given_messages_get_a_reply_beside_a_busy_lane(setup) -> None:  # noqa: ANN001
    from gofer.ui import rem_reply_slots as reply_slots

    store, ids, _ = setup
    with store.connect() as db:
        for identity in ("a", "b", "c"):
            store.message(db, identity, identity=identity, role="user")
        rem_routing.mark_routed(db, {"a": ([ids["pax"]], True), "b": (["rem"], False)})
        rem_routing.give(db, store, ids["pax"], ["a"], "owner")
        rem_routing.give(db, store, ids["pax"], ["c"], "owner")
        lane = store.setting(db, f"conversation@{ids['pax']}")
        assert lane["pending"] == "a" and not lane.get("queued")
        assert lane["turn_state"] == "replying"
        # The message given while Pax replies is answered at once, beside that reply.
        [beside] = reply_slots.every(db, ids["pax"]).values()
        assert beside["pending"] == "c" and beside["rem_id"] == ids["pax"]
        assert beside["turn_state"] == "replying"
        a = json.loads(db.execute("SELECT body FROM messages WHERE id='a'").fetchone()[0])
        b = json.loads(db.execute("SELECT body FROM messages WHERE id='b'").fetchone()[0])
        assert a["routed_to"] == [ids["pax"]] and a["auto_routed"] is True
        assert "routed_to" not in b


def test_given_messages_queue_only_when_the_rem_writes_all_the_replies_it_may(
    setup,  # noqa: ANN001
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from gofer.ui import rem_reply_slots as reply_slots

    monkeypatch.setattr(reply_slots, "MAX_REPLIES", 1)
    store, ids, _ = setup
    with store.connect() as db:
        for identity in ("a", "c"):
            store.message(db, identity, identity=identity, role="user")
        rem_routing.give(db, store, ids["pax"], ["a"], "owner")
        rem_routing.give(db, store, ids["pax"], ["c"], "owner")
        lane = store.setting(db, f"conversation@{ids['pax']}")
        assert lane["pending"] == "a" and lane["queued"] == ["c"]
        assert reply_slots.every(db, ids["pax"]) == {}
        # Once the reply ends, the queued message starts.
        lane.update(turn_state="idle", processed="a")
        store.set_setting(db, f"conversation@{ids['pax']}", lane)
        assert rem_routing.next_queued(db, store, ids["pax"], "owner") is True
        lane = store.setting(db, f"conversation@{ids['pax']}")
        assert lane["pending"] == "c" and lane["queued"] == []
