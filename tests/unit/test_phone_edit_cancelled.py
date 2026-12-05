"""Edit after Cancel from a paired phone: the edited message takes the cancelled one's place."""

from __future__ import annotations

import threading
from typing import Any, cast

import pytest

from gofer.ui.rem_home import RemHome
from tests.unit.test_device_desktop_control import _upload
from tests.unit.test_device_desktop_control import application as application
from tests.unit.test_device_desktop_control import phone as phone
from tests.unit.test_rem_home import home as home


def _shown(send: Any) -> dict[str, Any]:
    return cast(dict[str, Any], send("desktop.read", "rem.home")["value"])


def _cancelled_request(phone: Any, home: RemHome, **params: Any) -> str:
    """Sends a message from the phone and cancels Rem's reply to it; its ID."""
    app, peer, _, send = phone
    started = threading.Event()

    def slow(prompt, config, cancel):
        started.set()
        cancel.wait(30)
        raise InterruptedError("stopped")

    home.generate = slow
    assert send("desktop.action", "rem.message", {"body": "Summarize the repo", **params})["ok"]
    worker = threading.Thread(target=home._reply, daemon=True)
    worker.start()
    assert started.wait(10)
    asked = _shown(send)["cancel_reply"]
    assert asked
    assert send("desktop.action", "rem.reply.cancel", {"message_id": asked})["ok"]
    worker.join(10)
    assert not worker.is_alive()
    return str(asked)


def test_a_phone_edit_after_cancel_replaces_the_request_and_keeps_its_files(phone, home):
    app, peer, _, send = phone
    app.desktop.enable(peer, True)
    app.desktop.rem = home
    assert _shown(send)["edit_cancelled"] is True
    photo = _upload(app, peer, app.desktop.files_thread(peer), b"\x89PNG first", 620)
    asked = _cancelled_request(phone, home, attachment_ids=[photo])
    messages = {m["id"]: m for m in _shown(send)["messages"]}
    # The phone learns which reply was cancelled, so it offers Edit under the request.
    assert messages[f"reply-{asked}"]["cancelled"] is True
    assert "cancelled" not in messages[asked]
    [kept] = messages[asked]["attachments"]
    assert kept["file_id"] == photo

    home.generate = lambda prompt, config, cancel: {"reply": "On it."}
    edited = send(
        "desktop.action",
        "rem.message",
        {
            "body": "Summarize the frontend",
            "replaces": asked,
            # The phone gave its copy up; the desktop's stored copy goes with the edit.
            "attachments_from": asked,
            "attachment_ids": [photo],
        },
    )
    assert edited["ok"], edited
    stored = home.store.find_message(asked) or {}
    shown = [m for m in _shown(send)["messages"] if m["role"] == "user"]
    assert [m["body"] for m in shown] == ["Summarize the frontend"]
    assert stored.get("replaced_by") == shown[0]["id"]
    assert (home.store.find_message(f"reply-{asked}") or {}).get("replaced_by") == shown[0]["id"]
    assert [a["file_id"] for a in shown[0]["attachments"]] == [photo]
    edit = home.store.find_message(shown[0]["id"], waiting=True) or {}
    [copy] = edit["attachments"]
    assert copy["storageName"] == stored["attachments"][0]["storageName"]


def test_files_are_kept_only_from_the_users_own_message(phone, home):
    app, peer, _, send = phone
    app.desktop.enable(peer, True)
    app.desktop.rem = home
    with home.store.connect() as db:
        home.store.message(db, "Here you go.", identity="rem-note")
    refused = send(
        "desktop.action",
        "rem.message",
        {"body": "Again", "attachments_from": "rem-note", "attachment_ids": ["not-a-phone-file"]},
    )
    assert refused["code"] == "invalid" and "Attach it again" in refused["detail"]
    assert [m["id"] for m in home.store.conversation()["messages"]] == ["rem-note"]


@pytest.mark.parametrize("field", ["replaces", "attachments_from"])
@pytest.mark.parametrize("bad", ["", 7, ["ask"], "x" * 129])
def test_a_phone_cant_send_a_malformed_edit(phone, home, field: str, bad: Any):
    app, peer, _, send = phone
    app.desktop.enable(peer, True)
    app.desktop.rem = home
    refused = send("desktop.action", "rem.message", {"body": "Hi", field: bad})
    assert refused["code"] == "invalid"
    assert home.store.conversation()["messages"] == []


def test_an_edit_sent_after_another_message_goes_as_a_new_message(phone, home):
    app, peer, _, send = phone
    app.desktop.enable(peer, True)
    app.desktop.rem = home
    asked = _cancelled_request(phone, home)
    home.generate = lambda prompt, config, cancel: {"reply": "Hi."}
    assert send("desktop.action", "rem.message", {"body": "Something else"})["ok"]
    home._reply()
    assert send("desktop.action", "rem.message", {"body": "Edited", "replaces": asked})["ok"]
    assert not (home.store.find_message(asked) or {}).get("replaced_by")
    bodies = [m["body"] for m in _shown(send)["messages"] if m["role"] == "user"]
    assert bodies == ["Summarize the repo", "Something else", "Edited"]
