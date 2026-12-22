"""Edit and Take back from a paired phone, under a message Rem hasn't read yet."""

from __future__ import annotations

from typing import Any, cast

import pytest

from gofer.ui import rem_unread
from gofer.ui.rem_home import ALREADY_READ, RemHome
from tests.unit.test_device_desktop_control import _upload
from tests.unit.test_device_desktop_control import application as application
from tests.unit.test_device_desktop_control import phone as phone
from tests.unit.test_rem_home import home as home


def _shown(send: Any) -> dict[str, Any]:
    return cast(dict[str, Any], send("desktop.read", "rem.home")["value"])


def _waiting(send: Any) -> list[dict[str, Any]]:
    return [m for m in _shown(send)["messages"] if m.get("state") == "waiting"]


@pytest.fixture
def unread(phone: Any, home: RemHome) -> Any:
    """A phone talking to a desktop whose Rem waits for quiet before it reads."""
    app, peer, _, send = phone
    app.desktop.enable(peer, True)
    app.desktop.rem = home
    home.quiet_seconds = rem_unread.QUIET_SECONDS
    return app, peer, send


def test_a_phone_edits_an_unread_message_in_its_place_and_keeps_its_files(unread, home):
    app, peer, send = unread
    assert _shown(send)["edit_unread"] is True
    photo = _upload(app, peer, app.desktop.files_thread(peer), b"\x89PNG first", 620)
    assert send(
        "desktop.action", "rem.message", {"body": "Fix the login page", "attachment_ids": [photo]}
    )["ok"]
    assert send("desktop.action", "rem.message", {"body": "Then the signup page"})["ok"]
    first, second = _waiting(send)
    # Both are the user's own and unread, so the phone offers Edit and Take back under them.
    assert first["can_edit"] is True and second["can_edit"] is True
    stored = home.store.find_message(first["id"], waiting=True) or {}
    edited = send(
        "desktop.action",
        "rem.message",
        {
            "body": "Fix the logout page",
            "replaces": first["id"],
            # The phone gave its copy up; the desktop's stored copy goes with the edit.
            "attachments_from": first["id"],
            "attachment_ids": [photo],
        },
    )
    assert edited["ok"], edited
    after = _waiting(send)
    assert after[0]["can_edit"] is True
    # Same place in the order, new words, same file; the old text is gone.
    assert [m["body"] for m in after] == ["Fix the logout page", "Then the signup page"]
    assert after[1]["id"] == second["id"] and after[0]["id"] != first["id"]
    edit = home.store.find_message(after[0]["id"], waiting=True) or {}
    assert [a["storageName"] for a in edit["attachments"]] == [
        a["storageName"] for a in stored["attachments"]
    ]
    assert home.store.find_message(first["id"], waiting=True) is None
    assert _shown(send)["turn_state"] == "waiting"


def test_a_phone_takes_back_an_unread_message_and_can_send_its_files_again(unread, home):
    app, peer, send = unread
    photo = _upload(app, peer, app.desktop.files_thread(peer), b"\x89PNG first", 620)
    assert send(
        "desktop.action", "rem.message", {"body": "Delete the branches", "attachment_ids": [photo]}
    )["ok"]
    [message] = _waiting(send)
    taken = send("desktop.action", "rem.take_back", {"message_id": message["id"]})
    assert taken["ok"], taken
    # The answer is the chat now: nothing waits, and Rem is free.
    assert taken["value"]["turn_state"] == "idle"
    assert [m for m in taken["value"]["messages"] if m.get("state") == "waiting"] == []
    # Sent again from the phone's message box, its files are this computer's kept copies.
    again = send(
        "desktop.action",
        "rem.message",
        {
            "body": "Delete the merged branches",
            "attachments_from": message["id"],
            "attachment_ids": [photo],
        },
    )
    assert again["ok"], again
    [resent] = _waiting(send)
    assert [a["file_id"] for a in resent["attachments"]] == [photo]


@pytest.mark.parametrize("take_back", [True, False], ids=["taken-back", "edited"])
def test_late_phone_edit_keeps_its_files_for_recovery(unread, home, take_back: bool):
    app, peer, send = unread
    photo = _upload(app, peer, app.desktop.files_thread(peer), b"\x89PNG first", 620)
    assert send(
        "desktop.action", "rem.message", {"body": "Check the page", "attachment_ids": [photo]}
    )["ok"]
    [original] = _waiting(send)
    identity = original["id"]
    if take_back:
        home.take_back(identity)
    else:
        home.submit_message({"request_id": "desktop", "body": "Check login", "replaces": identity})

    params = {"body": "Check signup", "attachments_from": identity, "attachment_ids": [photo]}
    refused = send("desktop.action", "rem.message", {**params, "replaces": identity})
    assert refused == {
        "ok": False,
        "code": "conflict",
        "detail": "This message was already edited or taken back.",
    }
    assert [m["body"] for m in _waiting(send)] == ([] if take_back else ["Check login"])
    # Stop editing and deliberately send the recovered text and file as a new message.
    assert send("desktop.action", "rem.message", params)["ok"]
    recovered = _waiting(send)[-1]
    assert recovered["body"] == "Check signup"
    assert [a["file_id"] for a in recovered["attachments"]] == [photo]


def test_a_phone_is_refused_edit_and_take_back_once_rem_has_read(unread, home):
    _, _, send = unread
    assert send("desktop.action", "rem.message", {"body": "Check the build"})["ok"]
    [message] = _waiting(send)
    assert send("desktop.action", "rem.read_now", {})["ok"]
    # Read: no Edit or Take back on the phone any more.
    [read] = [m for m in _shown(send)["messages"] if m["id"] == message["id"]]
    assert "can_edit" not in read and read["read"] is True
    took = send("desktop.action", "rem.take_back", {"message_id": message["id"]})
    assert took == {"ok": False, "code": "conflict", "detail": ALREADY_READ}
    edit = send("desktop.action", "rem.message", {"body": "Check it", "replaces": message["id"]})
    assert edit == {"ok": False, "code": "conflict", "detail": ALREADY_READ}
    assert [m["body"] for m in _shown(send)["messages"] if m["role"] == "user"] == [
        "Check the build"
    ]


@pytest.mark.parametrize("bad", [None, "", 7, ["ask"], "x" * 129])
def test_a_phone_cant_take_back_a_malformed_message_id(unread, bad: Any):
    _, _, send = unread
    params = {} if bad is None else {"message_id": bad}
    refused = send("desktop.action", "rem.take_back", params)
    assert refused["code"] == "invalid"
