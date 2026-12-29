"""Several Rems on the phone: who wrote what, each Rem's own reply, and Settings › Rems."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from gofer.ui import rem_routing, rems
from gofer.ui.rem_home import RemHome
from tests.unit.test_device_application import application as application  # noqa: F401
from tests.unit.test_device_desktop_control import phone as phone  # noqa: F401
from tests.unit.test_rem_home import home as home  # noqa: F401


def setup(phone: Any, home: RemHome) -> tuple[Any, str, Any]:  # noqa: F811
    app, peer, context, send = phone
    app.desktop.enable(peer, True)
    app.desktop.rem = home
    home.configure({"projects": [{"root": p["root"]} for p in context["projects"]]})
    return context, peer, send


def test_a_phone_adds_and_changes_a_rem_by_project_id_and_never_sees_a_path(
    phone: Any,  # noqa: F811
    home: RemHome,  # noqa: F811
) -> None:
    context, _, send = setup(phone, home)
    notes = next(p for p in context["projects"] if p["name"] == "Notes")
    code = next(p for p in context["projects"] if p["name"] == "Code")

    listed = send("desktop.read", "rem.rems")["value"]
    assert [r["name"] for r in listed["rems"]] == ["Rem"]
    assert {p["name"] for p in listed["projects"]} == {"Notes", "Code"}
    assert notes["root"] not in json.dumps(listed)

    added = send(
        "desktop.action",
        "rem.rems.change",
        {
            "action": "add",
            "name": "Hamtaro",
            "picture": "amber",
            "projects": [notes["id"]],
            "revision": listed["revision"],
        },
    )["value"]
    ham = added["added"]["id"]
    row = next(r for r in added["rems"] if r["id"] == ham)
    assert row["projects"] == [notes["id"]] and row["picture"] == "amber"
    assert notes["root"] not in json.dumps(added)
    with home.store.read() as db:
        assert home.store.setting(db, f"self_work_projects@{ham}")["projects"] == [notes["root"]]

    changed = send(
        "desktop.action",
        "rem.rems.change",
        {
            "action": "edit",
            "rem_id": ham,
            "projects": [code["id"]],
            "enabled": True,
            "revision": added["revision"],
        },
    )["value"]
    row = next(r for r in changed["rems"] if r["id"] == ham)
    assert row["projects"] == [code["id"]] and row["self_work"]["enabled"] is True
    # The default Rem keeps its name, whoever asks.
    refused = send(
        "desktop.action", "rem.rems.change", {"action": "edit", "rem_id": "rem", "name": "Boss"}
    )
    assert refused["code"] == "invalid" and "always named Rem" in refused["detail"]
    removed = send(
        "desktop.action",
        "rem.rems.change",
        {"action": "remove", "rem_id": ham, "revision": changed["revision"]},
    )["value"]
    assert [r["name"] for r in removed["rems"]] == ["Rem"]
    assert removed["former"][ham]["name"] == "Hamtaro"


def test_a_phone_draft_cannot_replace_a_newer_rem_name_or_instructions(
    phone: Any,  # noqa: F811
    home: RemHome,  # noqa: F811
) -> None:
    _, _, send = setup(phone, home)
    added = home.change_rems("add", {"name": "Pax", "instructions": "Review tests"})
    identity = added["added"]["id"]
    edit = {"action": "edit", "rem_id": identity}
    for field, desktop, draft, expected in (
        ("name", "Kit", "@Finn", "Finn"),
        (
            "instructions",
            "Review docs",
            "@Finn reviews the Android app",
            "@Finn reviews the Android app",
        ),
    ):
        shown = send("desktop.read", "rem.rems")["value"]["revision"]
        newer = home.change_rems("edit", {field: desktop}, identity)
        params = {**edit, field: draft, "revision": shown}
        assert not send("desktop.action", "rem.rems.change", params)["ok"]
        refreshed = send("desktop.read", "rem.rems")["value"]
        assert refreshed["revision"] == newer["revision"]
        assert refreshed["rems"][1][field] == desktop
        params["revision"] = refreshed["revision"]
        reply = send("desktop.action", "rem.rems.change", params)
        assert reply["ok"] and reply["value"]["rems"][1][field] == expected
        assert home.rems_listing()["rems"][1][field] == expected


def test_a_phone_adds_a_rem_with_a_blank_name_as_the_suggested_rat_name(
    phone: Any,  # noqa: F811
    home: RemHome,  # noqa: F811
) -> None:
    _, _, send = setup(phone, home)
    listed = send("desktop.read", "rem.rems")["value"]
    shown = listed["suggested_name"]
    assert shown in rems.name_list() and shown != "Rem"
    added = send(
        "desktop.action",
        "rem.rems.change",
        {"action": "add", "suggested_name": shown, "revision": listed["revision"]},
    )["value"]
    assert added["added"]["name"] == shown
    # The next suggestion is never a name a Rem already uses.
    assert added["suggested_name"] in rems.name_list()
    assert added["suggested_name"].casefold() not in {"rem", shown.casefold()}


def test_rem_home_names_each_rem_and_its_own_reply(
    phone: Any,  # noqa: F811
    home: RemHome,  # noqa: F811
) -> None:
    context, _, send = setup(phone, home)
    root = context["projects"][0]["root"]
    listing = home.change_rems("add", {"name": "Pax", "picture": "teal", "projects": [root]})
    pax = listing["added"]["id"]
    home.generate = lambda prompt, config, cancel: {  # type: ignore[method-assign]
        "reply": "Pax here." if "You are Pax" in prompt else "Rem here.",
        "tasks": [],
        "memories": [],
    }
    assert send("desktop.action", "rem.message", {"body": "@Pax how's the build?"})["ok"]
    send("desktop.action", "rem.read_now", {})
    home._reply()
    # Pax's lane has the message now; while it replies, the phone sees it with Cancel.
    view = send("desktop.read", "rem.home")["value"]
    assert view["rems"] == [
        {"id": "rem", "name": "Rem", "picture": "rem"},
        {"id": pax, "name": "Pax", "picture": "teal"},
    ]
    assert view["lanes"][pax]["turn_state"] == "replying"
    asked = view["lanes"][pax]["cancel_reply"]
    assert asked and view["turn_state"] == "idle"
    sent = next(m for m in view["messages"] if m["id"] == asked)
    assert sent["routed_to"] == [pax] and "auto_routed" not in sent
    with home.store.connect() as db:
        assert rem_routing.next_queued(db, home.store, pax, home.owner)
    home._reply(pax)
    view = send("desktop.read", "rem.home")["value"]
    reply = view["messages"][-1]
    assert reply["body"] == "Pax here." and reply["rem_id"] == pax
    assert view["lanes"][pax]["turn_state"] == "idle" and view["lanes"][pax]["cancel_reply"] == ""


def test_a_phone_cancels_an_added_rems_own_reply(
    phone: Any,  # noqa: F811
    home: RemHome,  # noqa: F811
) -> None:
    context, _, send = setup(phone, home)
    pax = home.change_rems("add", {"name": "Pax"})["added"]["id"]
    with home.store.connect() as db:
        home.store.message(db, "hi", identity="asked", role="user")
        rem_routing.give(db, home.store, pax, ["asked"], home.owner)
    cancelled = send("desktop.action", "rem.reply.cancel", {"message_id": "asked", "rem_id": pax})[
        "value"
    ]
    assert cancelled["lanes"][pax]["turn_state"] == "idle"
    note = cancelled["messages"][-1]
    assert note["body"].startswith("Cancelled.") and note["rem_id"] == pax
    assert rems.DEFAULT_ID not in cancelled["lanes"]


def test_the_board_shows_each_rem_as_an_assignee(
    phone: Any,  # noqa: F811
    home: RemHome,  # noqa: F811
) -> None:
    _, _, send = setup(phone, home)
    pax = home.change_rems("add", {"name": "Pax", "picture": "teal"})["added"]["id"]
    created = send("desktop.action", "kanban.ticket", {"action": "create", "title": "Fix login"})[
        "value"
    ]
    ticket = next(t for t in created["tickets"] if t["title"] == "Fix login")
    assert ticket["assignee_rem"] == "rem"
    assigned = send(
        "desktop.action",
        "kanban.ticket",
        {
            "action": "assign",
            "ticket_id": ticket["ticket_id"],
            "expected_revision": ticket["revision"],
            "assignee_id": pax,
        },
    )["value"]
    ticket = next(t for t in assigned["tickets"] if t["title"] == "Fix login")
    assert ticket["assignee_rem"] == pax and ticket["assignee"] == "Pax"
    people = {p["participant_id"]: p for p in assigned["participants"]}
    assert people[pax]["picture"] == "teal" and people["rem"]["name"] == "Rem"
    overview = send("desktop.read", "overview")["value"]
    assert overview["rems"] is True


def test_a_phone_reads_and_changes_each_rems_own_objectives(
    phone: Any,  # noqa: F811
    home: RemHome,  # noqa: F811
) -> None:
    _, _, send = setup(phone, home)
    ham = home.change_rems("add", {"name": "Hamtaro"})["added"]["id"]

    view = send(
        "desktop.action",
        "selfwork.objectives",
        {
            "action": "add",
            "text": "Find and file security problems",
            "rem_id": ham,
            "expected_revision": 0,
        },
    )["value"]
    assert [o["text"] for o in view["objectives"]["items"]] == ["Find and file security problems"]
    # Hamtaro's list is its own: the default Rem's, read without rem_id, is untouched.
    own = send("desktop.read", "selfwork.read", {"rem_id": ham})["value"]
    assert [o["text"] for o in own["objectives"]["items"]] == ["Find and file security problems"]
    assert send("desktop.read", "selfwork.read")["value"]["objectives"]["items"] == []
    send(
        "desktop.action",
        "selfwork.objectives",
        {"action": "add", "text": "Ship the release notes", "expected_revision": 0},
    )
    assert [o["text"] for o in home.self_work.objectives()["items"]] == ["Ship the release notes"]
    assert len(home.self_work_for(ham).objectives()["items"]) == 1
    # A Rem removed on the desktop is refused, never mistaken for Rem.
    home.change_rems("remove", {}, ham)
    for refused in (
        send("desktop.read", "selfwork.read", {"rem_id": ham}),
        send(
            "desktop.action",
            "selfwork.objectives",
            {"action": "add", "text": "x", "rem_id": ham, "expected_revision": 1},
        ),
    ):
        assert refused["code"] == "invalid" and "removed" in refused["detail"]


def test_a_phone_sets_an_added_rems_own_levels_of_effort(
    phone: Any,  # noqa: F811
    home: RemHome,  # noqa: F811
) -> None:
    """Hamtaro's projects' levels of effort are its own: a change with its rem_id writes
    Hamtaro's, answers with Hamtaro's view and leaves Rem's settings alone."""
    context, _, send = setup(phone, home)
    notes = next(p for p in context["projects"] if p["name"] == "Notes")
    code = next(p for p in context["projects"] if p["name"] == "Code")
    ham = home.change_rems("add", {"name": "Hamtaro", "projects": [notes["root"], code["root"]]})[
        "added"
    ]["id"]
    own = send("desktop.read", "selfwork.read", {"rem_id": ham})["value"]
    assert {p["project_id"] for p in own["projects"]} == {notes["id"], code["id"]}
    rems_before = home.self_work.view()["settings"]

    changed = send(
        "desktop.action",
        "selfwork.settings",
        {
            "rem_id": ham,
            "project_effort": {notes["id"]: 70},
            "expected_revision": own["settings"]["revision"],
        },
    )
    assert "value" in changed, changed
    assert {p["project_id"] for p in changed["value"]["projects"]} == {notes["id"], code["id"]}
    shares = home.self_work_for(ham).view()["settings"]["project_effort"]
    assert shares == {notes["root"]: 70, code["root"]: 30}
    assert home.self_work.view()["settings"] == rems_before
    assert notes["root"] not in json.dumps(changed["value"])


def test_a_phone_turns_on_auto_approval_only_with_confirmation(
    phone: Any,  # noqa: F811
    home: RemHome,  # noqa: F811
) -> None:
    _, _, send = setup(phone, home)
    ham = home.change_rems("add", {"name": "Hamtaro"})["added"]["id"]
    turn_on = {"action": "edit", "rem_id": ham, "auto_approve_proposals": True}

    refused = send("desktop.action", "rem.rems.change", turn_on)
    assert refused["code"] == "invalid" and "Confirm first" in refused["detail"]
    with home.store.read() as db:
        assert not home.store.setting(db, f"self_work@{ham}").get("auto_approve_proposals")

    listing = send("desktop.action", "rem.rems.change", {**turn_on, "confirm_auto_approve": True})[
        "value"
    ]
    row = next(r for r in listing["rems"] if r["id"] == ham)
    assert row["self_work"]["auto_approve_proposals"] is True
    # Turning it off needs no confirmation.
    listing = send(
        "desktop.action",
        "rem.rems.change",
        {"action": "edit", "rem_id": ham, "auto_approve_proposals": False},
    )["value"]
    assert (
        next(r for r in listing["rems"] if r["id"] == ham)["self_work"]["auto_approve_proposals"]
        is False
    )


CONTRACT = Path(__file__).parents[2] / "src/gofer/devices/protocol/v2/fixtures"


def test_a_phone_turns_an_added_rems_retry_blocked_tasks_off_and_on(
    phone: Any,  # noqa: F811
    home: RemHome,  # noqa: F811
) -> None:
    """The phone's Rems page has the same "Retry blocked tasks" switch as each Rem's settings
    pane on the desktop: on for a new Rem, and its change reaches that Rem's self-work."""
    _, _, send = setup(phone, home)
    ham = home.change_rems("add", {"name": "Hamtaro"})["added"]["id"]

    def row(listing: dict[str, Any]) -> dict[str, Any]:
        found: dict[str, Any] = next(r for r in listing["rems"] if r["id"] == ham)
        return found

    listed = send("desktop.read", "rem.rems")["value"]
    assert row(listed)["self_work"]["retry_blocked"] is True
    # The contract's fixture, sent for this Rem at the revision the phone was shown.
    fixture = json.loads((CONTRACT / "desktop.action.rem-rems-retry-blocked.json").read_text())
    params = {**fixture["payload"]["params"], "rem_id": ham, "revision": listed["revision"]}
    listing = send("desktop.action", "rem.rems.change", params)["value"]
    assert row(listing)["self_work"]["retry_blocked"] is False
    assert home.self_work_for(ham).view()["settings"]["retry_blocked"] is False
    # The default Rem's switch is its own.
    assert home.self_work.view()["settings"]["retry_blocked"] is True
    refused = send(
        "desktop.action", "rem.rems.change", {"action": "edit", "rem_id": ham, "retry_blocked": 0}
    )
    assert refused["code"] == "invalid"
    listing = send(
        "desktop.action",
        "rem.rems.change",
        {"action": "edit", "rem_id": ham, "retry_blocked": True},
    )["value"]
    assert row(listing)["self_work"]["retry_blocked"] is True


def test_the_default_rems_config_is_never_replaced_from_the_rems_page(
    phone: Any,  # noqa: F811
    home: RemHome,  # noqa: F811
) -> None:
    """Rem's models and accounts are Rem's shared settings, with the open projects; a
    config sent for the default Rem through Settings › Rems is refused and changes nothing."""
    context, _, send = setup(phone, home)
    with home.store.read() as db:
        before = home.store.setting(db, "config")
    assert before["projects"]
    for config in ({"chat_model": "x"}, {}):
        refused = send(
            "desktop.action",
            "rem.rems.change",
            {"action": "edit", "rem_id": "rem", "config": config},
        )
        assert refused["code"] == "invalid" and "Settings › Rem" in refused["detail"]
        with home.store.read() as db:
            assert home.store.setting(db, "config") == before
    # An added Rem's own config is still its own, and leaves Rem's alone.
    ham = home.change_rems("add", {"name": "Hamtaro"})["added"]["id"]
    send(
        "desktop.action",
        "rem.rems.change",
        {"action": "edit", "rem_id": ham, "config": {"chat_model": "x"}},
    )
    with home.store.read() as db:
        assert home.store.setting(db, f"config@{ham}") == {"chat_model": "x"}
        assert home.store.setting(db, "config") == before
    assert [p["name"] for p in context["projects"]]


def test_a_phone_is_told_what_same_as_rem_runs(
    phone: Any,  # noqa: F811
    home: RemHome,  # noqa: F811
) -> None:
    """The phone shows what "Same as Rem" runs, and starts "Its own" from it."""
    _, _, send = setup(phone, home)
    home.configure({"provider": "codex", "model": "gpt-5.5", "effort": "high"})
    defaults = send("desktop.read", "rem.rems")["value"]["defaults"]
    shown = (defaults["provider"], defaults["model"], defaults["effort"])
    assert shown == ("codex", "gpt-5.5", "high")
    assert set(defaults) == {key for selection in rems.SELECTIONS for key in selection}


def test_a_phone_sends_a_guessed_route_to_another_rem(
    phone: Any,  # noqa: F811
    home: RemHome,  # noqa: F811
) -> None:
    context, _, send = setup(phone, home)
    root = context["projects"][0]["root"]
    ham = home.change_rems("add", {"name": "Hamtaro", "projects": [root]})["added"]["id"]
    pax = home.change_rems("add", {"name": "Pax", "projects": [root]})["added"]["id"]
    with home.store.connect() as db:
        home.store.message(db, "Fix the build", identity="asked", role="user", read_at="now")
        rem_routing.mark_routed(db, {"asked": ([ham], True)}, {"asked"})
        rem_routing.give(db, home.store, ham, ["asked"], home.owner)
    view = send("desktop.read", "rem.home")["value"]
    assert view["send_to"] is True
    shown = next(m for m in view["messages"] if m["id"] == "asked")
    assert shown["auto_routed"] is True and shown["route_guess"] is True

    moved = send("desktop.action", "rem.send_to", {"message_id": "asked", "rem_id": pax})["value"]
    shown = next(m for m in moved["messages"] if m["id"] == "asked")
    assert shown["routed_to"] == [pax] and shown["sent_by_you"] is True
    assert "auto_routed" not in shown and "route_guess" not in shown
    # Hamtaro keeps the reply it was writing; only its own Cancel stops it.
    assert moved["lanes"][ham]["turn_state"] == "replying"
    assert moved["lanes"][pax]["turn_state"] == "replying"
    refused = send("desktop.action", "rem.send_to", {"message_id": "asked", "rem_id": pax})
    assert refused["code"] == "conflict" and "Pax already has this message" in refused["detail"]
    missing = send("desktop.action", "rem.send_to", {"message_id": "gone", "rem_id": pax})
    assert missing["code"] == "not_found"


def test_a_phone_sees_what_rt_computer_use_waits_for_and_continues_it(
    phone: Any,  # noqa: F811
    home: RemHome,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from gofer.ui import rem_computer_goals, rem_computer_use

    _, _, send = setup(phone, home)
    goal = rem_computer_goals.begin(home.store, "Update the game in Steam", request="asked")
    with home.store.connect() as db:
        home.store.message(db, "Update the game in Steam", identity="asked", role="user")
    rem_computer_goals.report(
        home.store,
        {"goal": goal["id"], "turn": goal["turn"], "ended": "turn-ended", "reply": "Signed out."},
        check=lambda *_: (False, "Sign in to Steam in its open sign-in window."),
        say=lambda *line: rem_computer_use.post_line(home.store, *line),
    )
    view = send("desktop.read", "rem.home")["value"]
    shown = next(m for m in view["messages"] if m.get("computer_step"))
    assert shown["computer_step"] == {
        "label": "What you need to do",
        "step": "Sign in to Steam in its open sign-in window.",
        "open": True,
        "note": "",
    }
    # It shows even while the replies under the request are closed.
    assert shown["open_question"] is True and shown["reply_root"] == "asked"

    pressed: list[tuple[str, str]] = []
    answer: dict[str, Any] = {"ok": False, "detail": "RT Computer Use couldn't go on yet: busy."}

    def go_on(store: Any, goal_id: str, *, card: str) -> dict[str, Any]:
        pressed.append((goal_id, card))
        return answer

    monkeypatch.setattr(rem_computer_use, "continue_goal", go_on)
    refused = send("desktop.action", "rem.computer_continue", {"message_id": shown["id"]})
    assert refused["code"] == "conflict" and "couldn't go on yet: busy" in refused["detail"]
    answer = {"ok": True, "detail": "Going on."}
    done = send("desktop.action", "rem.computer_continue", {"message_id": shown["id"]})
    assert done["value"]["messages"] and pressed == [(goal["id"], shown["id"])] * 2
    gone = send("desktop.action", "rem.computer_continue", {"message_id": "gone"})
    assert gone["code"] == "not_found"


def test_a_phone_sees_each_rems_fallback_and_stops_it(
    phone: Any,  # noqa: F811
    home: RemHome,  # noqa: F811
) -> None:
    """rem.home sends each Rem's fallback as the desktop's chat shows it; Stop ends it."""
    _, _, send = setup(phone, home)
    listed = send("desktop.read", "rem.rems")["value"]
    assert listed["fallback_hours"] == 4 and listed["fallback_max"] == 5
    # The phone sets the list with the same checks as the desktop's settings.
    changed = send(
        "desktop.action",
        "rem.rems.change",
        {
            "action": "edit",
            "rem_id": "rem",
            "fallback_providers": [{"provider": "codex", "model": "gpt-5.5"}],
            "revision": listed["revision"],
        },
    )["value"]
    row = next(r for r in changed["rems"] if r["id"] == "rem")
    assert row["fallback_providers"] == [{"provider": "codex", "model": "gpt-5.5"}]
    assert row["fallback"] is None
    refused = send(
        "desktop.action",
        "rem.rems.change",
        {"action": "edit", "rem_id": "rem", "fallback_providers": [{"provider": "nope"}]},
    )
    assert refused["code"] == "invalid"
    assert send("desktop.read", "rem.home")["value"]["provider_fallbacks"] == []

    home.fallbacks.failed("rem", "claude_code", "", "maintenance", "claude_code")
    view = send("desktop.read", "rem.home")["value"]
    assert view["provider_fallbacks"] == home.fallbacks.shown()
    [shown] = view["provider_fallbacks"]
    assert shown["kind"] == "fallback" and shown["label"] == "Codex (gpt-5.5)"
    row = next(r for r in send("desktop.read", "rem.rems")["value"]["rems"] if r["id"] == "rem")
    assert row["fallback"] == shown

    # Stop using fallback model: no revision needed, and the Rem's work goes back at once.
    stopped = send(
        "desktop.action",
        "rem.rems.change",
        {"action": "edit", "rem_id": "rem", "stop_fallback": True},
    )
    assert stopped["ok"], stopped
    assert home.fallbacks.provider_for("rem", "claude_code") == "claude_code"
    assert send("desktop.read", "rem.home")["value"]["provider_fallbacks"] == []
    bad = send(
        "desktop.action",
        "rem.rems.change",
        {"action": "edit", "rem_id": "rem", "stop_fallback": "yes"},
    )
    # The protocol takes only true, so the request never reaches the Rems.
    assert bad["ok"] is False and bad["code"] == "unsupported"


def test_a_phone_sees_a_rems_stopped_self_work_and_tries_again(
    phone: Any,  # noqa: F811
    home: RemHome,  # noqa: F811
) -> None:
    """A stop carries its retry time and the revision Try again now sends with start_now."""
    _, _, send = setup(phone, home)
    pax = home.change_rems("add", {"name": "Pax", "config": {"provider": "claude_code"}})
    pax_id = str(pax["added"]["id"])
    home.fallbacks.failed(pax_id, "claude_code", "", "outage", "claude_code")
    [shown] = send("desktop.read", "rem.home")["value"]["provider_fallbacks"]
    assert shown["rem_id"] == pax_id and shown["kind"] == "stopped"
    assert shown["text"].startswith("Stopped starting new work: Claude Code failed")
    assert shown["retry_at"] and shown["has_fallbacks"] is False
    revision = shown["self_work_revision"]
    assert type(revision) is int

    tried = send(
        "desktop.action",
        "selfwork.settings",
        {"rem_id": pax_id, "start_now": True, "expected_revision": revision},
    )
    assert tried["ok"], tried
    assert home.fallbacks.stopped(pax_id, "claude_code") is None
    assert send("desktop.read", "rem.home")["value"]["provider_fallbacks"] == []


def test_phone_can_discover_picture_parts_before_the_first_custom_picture(
    phone: Any,  # noqa: F811
    home: RemHome,  # noqa: F811
) -> None:
    _, _, send = setup(phone, home)
    first = send("desktop.read", "rem.rems")["value"]
    assert [row["id"] for row in first["rems"]] == ["rem"]
    added = send(
        "desktop.action", "rem.rems.change", {"action": "add", "name": "Pax", "picture": "sky"}
    )["value"]
    for view in (first, added, send("desktop.read", "rem.rems")["value"]):
        assert all("picture_parts" not in row for row in view["rems"])
        assert type(view["picture_parts_version"]) is int
        assert view["picture_parts_version"] == 1


def test_shuffled_picture_reopens_on_both_devices_after_either_saves(
    phone: Any,  # noqa: F811
    home: RemHome,  # noqa: F811
) -> None:
    _, _, send = setup(phone, home)
    # The exact selections from the controlled desktop and phone editor tests.
    desktop = {
        "version": 1,
        "face": "curious",
        "ears": "folded",
        "fur": "amber",
        "background": "sky",
    }
    mobile = {
        "version": 1,
        "face": "cheerful",
        "ears": "round",
        "fur": "amber",
        "background": "teal",
    }
    identity = home.change_rems("add", {"name": "Pax", "picture": "teal"})["added"]["id"]

    def check_both(expected: dict[str, Any]) -> None:
        for listing in (home.rems_listing(), send("desktop.read", "rem.rems")["value"]):
            row = next(item for item in listing["rems"] if item["id"] == identity)
            assert row["picture_parts"] == expected
            assert row["picture"] == expected["fur"]

    home.change_rems("edit", {"picture": desktop["fur"], "picture_parts": desktop}, identity)
    check_both(desktop)
    result = send(
        "desktop.action",
        "rem.rems.change",
        {"action": "edit", "rem_id": identity, "picture": mobile["fur"], "picture_parts": mobile},
    )
    assert result["ok"], result
    check_both(mobile)


def test_both_devices_show_the_original_and_new_rem_with_different_ears(
    phone: Any,  # noqa: F811
    home: RemHome,  # noqa: F811
) -> None:
    _, _, send = setup(phone, home)
    original = {
        "version": 1,
        "face": "curious",
        "ears": "folded",
        "fur": "amber",
        "background": "lime",
    }
    home.change_rems(
        "add",
        {
            "name": "Pax",
            "picture_parts": original,
            "instructions": "Check releases",
            "max_threads": 7,
        },
    )
    listing = send("desktop.read", "rem.rems")["value"]
    pax = next(row for row in listing["rems"] if row["name"] == "Pax")
    variation = {**pax["picture_parts"], "ears": "pointed"}
    result = send(
        "desktop.action",
        "rem.rems.change",
        {
            "action": "add",
            "suggested_name": "Kit",
            "picture": "amber",
            "picture_parts": variation,
            "instructions": "",
            "projects": [],
            "max_threads": 2,
            "revision": listing["revision"],
        },
    )
    assert result["ok"], result
    for view in (home.rems_listing(), send("desktop.read", "rem.rems")["value"]):
        rows = {row["name"]: row for row in view["rems"]}
        assert rows["Pax"]["picture_parts"] == original
        assert rows["Pax"]["instructions"] == "Check releases" and rows["Pax"]["max_threads"] == 7
        assert rows["Kit"]["picture_parts"] == variation
        assert rows["Kit"]["instructions"] == "" and rows["Kit"]["max_threads"] == 2


def test_phone_round_trips_picture_parts_and_keeps_them_after_removal(
    phone: Any,  # noqa: F811
    home: RemHome,  # noqa: F811
) -> None:
    _, _, send = setup(phone, home)
    parts = {"version": 1, "face": "cheerful", "ears": "round", "fur": "sky", "background": "rose"}
    added = send(
        "desktop.action",
        "rem.rems.change",
        {"action": "add", "name": "Pax", "picture_parts": parts},
    )["value"]["added"]
    assert added["picture_parts"] == parts and added["picture"] == "sky"
    identity = added["id"]
    edit = {"action": "edit", "rem_id": identity}
    invalid = {**edit, "picture_parts": {**parts, "ears": "unknown"}}
    assert not send("desktop.action", "rem.rems.change", invalid)["ok"]
    parts = {**parts, "ears": "pointed"}
    send("desktop.action", "rem.rems.change", {**edit, "picture_parts": parts})
    assert home.rems_listing()["rems"][1]["picture_parts"] == parts
    send("desktop.action", "rem.rems.change", {**edit, "picture": "slate"})
    parts = {**parts, "fur": "slate"}
    for op, key in (("rem.rems", "rems"), ("rem.home", "rems"), ("kanban.board", "participants")):
        row = send("desktop.read", op)["value"][key][1]
        assert row["picture_parts"] == parts and row["picture"] == "slate"
    removed = send("desktop.action", "rem.rems.change", {"action": "remove", "rem_id": identity})
    former = {"name": "Pax", "picture": "slate", "picture_parts": parts}
    assert removed["value"]["former"][identity] == former
    assert send("desktop.read", "rem.home")["value"]["rems_former"][identity] == former


def test_previous_picture_round_trips_between_desktop_and_phone(
    phone: Any,  # noqa: F811
    home: RemHome,  # noqa: F811
) -> None:
    _, _, send = setup(phone, home)
    original = {"picture": "teal"}
    first = {"version": 1, "face": "cheerful", "ears": "round", "fur": "teal", "background": "teal"}
    custom = {"picture": "teal", "picture_parts": first}
    second = {"picture": "teal", "picture_parts": {**first, "face": "sleepy"}}
    identity = home.change_rems("add", {"name": "Pax", **original})["added"]["id"]
    home.change_rems("add", {"name": "Pip", **custom})
    edit = {"action": "edit", "rem_id": identity}

    def check(current: dict[str, Any], previous: dict[str, Any] | None) -> int:
        desktop = home.rems_listing()
        mobile = send("desktop.read", "rem.rems")["value"]
        assert mobile["supports_colour_only_picture"] is True
        for view in (desktop, mobile):
            default, pax, pip = view["rems"]
            assert "previous_picture" not in default and "previous_picture" not in pip
            assert rems.picture_fields(pax) == current
            assert ("picture_parts" in pax) == ("picture_parts" in current)
            assert pax.get("previous_picture") == previous
            assert view["revision"] == desktop["revision"]
        return int(desktop["revision"])

    revision = check(original, None)
    home.change_rems("edit", {**custom, "revision": revision}, identity)
    revision = check(custom, original)
    restore = {"colour_only_picture": "teal", "revision": revision}
    assert send("desktop.action", "rem.rems.change", {**edit, **restore})["ok"]
    revision = check(original, custom)
    home.change_rems("edit", {**custom, "revision": revision}, identity)
    revision = check(custom, original)
    assert send("desktop.action", "rem.rems.change", {**edit, **second, "revision": revision})["ok"]
    check(second, custom)
    home.change_rems("edit", {"name": "Kit"}, identity)
    home.change_rems("edit", second, identity)
    latest = check(second, custom)
    for stale in (restore, {**custom, "revision": revision}):
        assert not send("desktop.action", "rem.rems.change", {**edit, **stale})["ok"]
        assert check(second, custom) == latest
    home.change_rems("edit", {**custom, "revision": latest}, identity)
    check(custom, second)
    home.change_rems("edit", {"picture": "lime"}, identity)
    check({"picture": "lime", "picture_parts": {**first, "fur": "lime"}}, custom)


def test_fallback_readiness_excludes_signed_out_providers_on_both_clients(
    phone: Any,  # noqa: F811
    home: RemHome,  # noqa: F811
    monkeypatch: Any,
) -> None:
    from gofer.core.provider_capabilities import ProviderCapability, provider_capability_service

    _, _, send = setup(phone, home)
    catalog = {
        "codex": ProviderCapability(
            id="codex", display_name="Codex", available=True, discovery_status="unauthenticated"
        ),
        "cursor": ProviderCapability(
            id="cursor", display_name="Cursor", available=True, discovery_status="ready"
        ),
    }
    monkeypatch.setattr(provider_capability_service(), "cached", catalog.get)
    for listing in (home.rems_listing(), send("desktop.read", "rem.rems")["value"]):
        assert listing["fallback_readiness"] == {"codex": False, "cursor": True}

    # A sign-in can expire between discovery checks.
    home.sign_ins.mark("cursor", "")
    for listing in (home.rems_listing(), send("desktop.read", "rem.rems")["value"]):
        assert listing["fallback_readiness"]["cursor"] is False


def test_fallback_menus_receive_the_work_model_after_inheritance_and_provider_defaults(
    phone: Any,  # noqa: F811
    home: RemHome,  # noqa: F811
) -> None:
    from gofer.core.provider_preferences import save_provider_preference
    from gofer.ui.rem_home_models import worker_config

    _, _, send = setup(phone, home)
    home.configure({"provider": "codex", "model": "gpt-5.5"})
    save_provider_preference("codex", {"defaultModel": "gpt-5.3"})
    save_provider_preference("cursor", {"defaultModel": "composer-2"})
    cases = [
        ("Pax", {"provider": "codex", "model": ""}, "gpt-5.5"),
        ("Cody", {"model": "gpt-5.4"}, "gpt-5.4"),
        ("Milo", {"provider": "codex", "model": "cli-default"}, "gpt-5.3"),
    ]
    pip = home.change_rems("add", {"name": "Pip", "config": {"provider": "cursor"}})["added"]["id"]
    expected = {"rem": "gpt-5.5", pip: "composer-2"}
    for name, config, model in cases:
        added = home.change_rems("add", {"name": name, "config": config})
        expected[added["added"]["id"]] = model

    def check() -> None:
        with home.store.read() as db:
            for identity, model in expected.items():
                work = rems.ScopedStore(home.store, identity).setting(db, "config")
                assert worker_config(work, {})["model"] == (model or "cli-default")
        for listing in (home.rems_listing(), send("desktop.read", "rem.rems")["value"]):
            assert {row["id"]: row["work_model"] for row in listing["rems"]} == expected

    check()
    # A change in Settings > Providers needs no edit to the Rem's saved configuration.
    save_provider_preference("cursor", {"defaultModel": "auto"})
    expected[pip] = "auto"
    check()
    save_provider_preference("cursor", {"deniedModels": ["auto"]})
    expected[pip] = ""
    check()
