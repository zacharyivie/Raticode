"""Several Rems on the phone: who wrote what, each Rem's own reply, and Settings › Rems."""

from __future__ import annotations

import json
from typing import Any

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
