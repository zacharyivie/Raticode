"""Rem's real decision loop with a paired controller and a simulated Android user."""

import threading
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from tests.unit.test_device_application import application as application
from tests.unit.test_device_desktop_control import phone as phone
from tests.unit.test_device_resume_stream import connect
from tests.unit.test_device_resume_stream import paired as paired
from tests.unit.test_phone_live import audio, control, results, second_phone, wait_for
from tests.unit.test_phone_live import live as live
from tests.unit.test_phone_live import window as window
from tests.unit.test_rem_home import home as home


def ready(turn: str, source: str = "voice") -> dict[str, Any]:
    return {"version": 2, "type": "live.phone.ready", "source": source, "turn": turn}


def result(tool: dict[str, Any], status: str) -> dict[str, Any]:
    return {
        "version": 2,
        "type": "live.phone.result",
        "turn": tool["turn"],
        "id": tool["id"],
        "status": status,
    }


def test_rem_looks_up_a_contact_mid_turn_and_calls_only_on_the_asking_phone(home, phone):
    app, peer, _, _ = phone
    app.desktop.enable(peer, True)
    app.desktop.rem = home
    turn = str(uuid4())
    sent, prompts = [], []

    def push(record):
        sent.append(record)
        if record.get("name") == "contacts":
            # A number is never a valid response, even alongside an otherwise valid status.
            app.live.receive(peer, {**result(record, "none"), "number": "5551234567"}, push)
            app.live.receive(peer, result(record, "none"), lambda _: None)
            app.live.receive(peer, result(record, "several"), push)
        elif record.get("name") == "call":
            app.live.receive(peer, result(record, "approved"), push)
        else:
            app.live.receive(peer, result(record, "calling"), push)

    def generate(prompt, config, cancel):
        prompts.append(prompt)
        return {
            "phone_tool": {"name": "contacts" if len(prompts) == 1 else "call", "query": "brother"}
        }

    home.generate = generate
    app.live.receive(peer, ready(turn), push)
    app.desktop._rem_action(peer, "rem.message", {"body": "Please call my brother"}, turn)
    home._reply()
    assert len(prompts) == 2
    assert "live phone tools" in prompts[0]
    assert "several" in prompts[1] and "5551234567" not in prompts[1]
    assert [r.get("name", r["type"]) for r in sent] == ["contacts", "call", "live.phone.run"]
    assert all(r["turn"] == turn for r in sent)
    assert sent[2]["id"] == sent[1]["id"] != sent[0]["id"]
    messages = home.store.conversation()["messages"]
    assert messages[-1]["body"] == "Your phone started the call."
    assert "phone_actions" not in messages[-1]
    assert not home.phone_turns


@pytest.mark.parametrize(
    "tool",
    [
        {"name": "call", "query": "stranger"},
        {"name": "contacts", "query": "bro"},
        {"name": "text", "query": "brother", "body": "hi", "number": "555"},
        {"name": "contacts", "query": "5551234"},
        {"name": "text", "query": "brother", "body": " "},
        {"name": "browser", "query": "javascript:alert(1)"},
        {"name": "browser", "query": "https://good@example.com"},
        {"name": "browser", "query": "https://example.com\u202e"},
        {"name": "navigate", "query": "town\nsecond"},
        {"name": "contacts", "query": "*"},
        {"name": "other"},
        {"name": []},
    ],
)
def test_phone_tools_refuse_unrelated_names_numbers_and_unsafe_actions(tool):
    from gofer.devices.phone_tools import checked_tool

    assert checked_tool(tool, "Call my brother 5551234") is None


def test_disconnect_revocation_and_cancel_do_not_authorize_an_action(phone):
    app, peer, _, _ = phone
    sent: list[dict[str, Any]] = []
    request = str(uuid4())
    app.live.receive(peer, ready(request), sent.append)
    assert app.live.phone_turn(peer, request) is None
    app.desktop.enable(peer, True)
    for disconnect in (True, False):
        app.live.receive(peer, ready(request), sent.append)
        turn = app.live.phone_turn(peer, request)
        assert turn and app.live.phone_turn(peer, request) is None
        cancel = threading.Event()
        cancel.set()
        tool = {"name": "browser", "query": "https://example.com"}
        assert (
            turn.invoke(tool, cancel, lambda: pytest.fail("unexpected dispatch")) == "unavailable"
        )
        if disconnect:
            app.live.ended(peer, sent.append)
        else:
            app.desktop.enable(peer, False)
        assert (
            turn.invoke(tool, threading.Event(), lambda: pytest.fail("unexpected dispatch"))
            == "unavailable"
        )
    assert sent == []


@pytest.mark.parametrize(
    ("name", "query", "status", "reply"),
    [
        ("browser", "https://example.org/path", "browser", "browser"),
        ("navigate", "10 Main St", "navigation", "directions"),
        ("text", "Baby Bro", "draft", "draft"),
        ("text", "Baby Bro", "sent", "sent the text"),
        ("call", "Baby Bro", "declined", "Cancelled"),
    ],
)
def test_actions_report_only_the_confirmed_phone_outcome(home, phone, name, query, status, reply):
    app, peer, _, _ = phone
    app.desktop.enable(peer, True)
    request = str(uuid4())
    sent: list[dict[str, Any]] = []

    def push(record):
        sent.append(record)
        answer = "approved" if len(sent) == 1 and status != "declined" else status
        app.live.receive(peer, result(record, answer), push)

    tool = {"name": name, "query": query}
    if name == "text":
        tool["body"] = "I'm on my way"
    home.generate = lambda *args: {"phone_tool": tool}
    app.live.receive(peer, ready(request, "chat"), push)
    home.submit_message(
        {"request_id": request, "body": f"{name} {query}"},
        source="phone",
        phone_turn=app.live.phone_turn(peer, request),
    )
    home._reply()
    assert reply in home.store.conversation()["messages"][-1]["body"]
    assert len(sent) == (1 if status == "declined" else 2)


def test_injected_tool_has_no_authority_in_an_ordinary_desktop_turn(home):
    home.generate = lambda *args: {"phone_tool": {"name": "call", "query": "brother"}}
    home.submit_message({"request_id": "desk", "body": "brother"})
    home._reply()
    assert "couldn't verify" in home.store.conversation()["messages"][-1]["body"]


def test_only_one_contact_probe_per_user_message(home, phone):
    app, peer, _, _ = phone
    app.desktop.enable(peer, True)
    request = str(uuid4())
    sent: list[dict[str, Any]] = []

    def push(record):
        sent.append(record)
        app.live.receive(peer, result(record, "one"), push)

    home.generate = lambda *args: {"phone_tool": {"name": "contacts", "query": "Baby"}}
    app.live.receive(peer, ready(request), push)
    home.submit_message(
        {"request_id": request, "body": "Find Baby Bro"},
        source="phone",
        phone_turn=app.live.phone_turn(peer, request),
    )
    home._reply()
    assert "couldn't verify" in home.store.conversation()["messages"][-1]["body"]
    assert len(sent) == 1


def test_screened_phone_voice_reaches_rem_and_returns_over_the_live_tls_session(
    home, paired, window, monkeypatch
):
    from gofer.devices.phone_computer import ComputerTurns, PhoneComputer
    from gofer.ui.server import GoferUiRequestHandler

    registry, app, identity = paired
    peer = identity.device_id
    monkeypatch.setenv("RATICODE_COMPUTER_USE", "1")
    app.desktop.computer = PhoneComputer(service=lambda: window.service, turns=ComputerTurns())
    app.desktop.enable(peer, True)
    client, server, _ = connect(registry, app, identity)
    received = client.send(server, control("voice_start"))

    def take(kind: str) -> dict[str, Any] | None:
        received.extend(client.receive(server.poll()))
        return next((r for r in received if r["type"] == kind), None)

    stream = str(uuid4())
    words = "Navigate to 10 Main Street"
    try:
        assert wait_for(lambda: take("live.result"))["ok"]
        client.send(server, ready(stream, "microphone"))
        client.send(server, audio(stream, 0))
        token = app.live.screen_phrase(words)["phone_turn"]
        handler: Any = SimpleNamespace(
            server=SimpleNamespace(devices=SimpleNamespace(application=app), rem_home=home)
        )
        request: Any = SimpleNamespace(
            body={
                "body": words,
                "request_id": "from-mic",
                "voice": True,
                "voice_session": "session",
                "phone_turn": token,
            }
        )
        home.generate = lambda *args: {
            "phone_tool": {"name": "navigate", "query": "10 Main Street"}
        }
        GoferUiRequestHandler._rem_send_message(handler, request)
        worker = threading.Thread(target=home._reply, daemon=True)
        worker.start()
        tool = wait_for(lambda: take("live.phone.tool"))
        assert (
            tool["turn"] == token and tool["stream"] == stream and tool["query"] == "10 Main Street"
        )
        received.extend(client.send(server, result(tool, "approved")))
        run = wait_for(lambda: take("live.phone.run"))
        assert run["id"] == tool["id"] and run["turn"] == token
        client.send(server, result(tool, "navigation"))
        worker.join(5)
        assert not worker.is_alive()
        messages = home.store.conversation()["messages"]
        assert "directions" in messages[-1]["body"] and token not in str(messages)
        for table in ("device_inbox", "device_inbox_reads", "device_outbox"):
            assert registry.db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    finally:
        server.ended()


@pytest.mark.parametrize("before_run", [True, False], ids=["before-dispatch", "during-sms-ack"])
def test_phone_text_dispatch_and_cancellation_are_mutually_exclusive(home, phone, before_run):
    app, peer, _, _ = phone
    app.desktop.enable(peer, True)
    request = str(uuid4())
    sent: list[dict[str, Any]] = []
    reached = threading.Event()
    resume = threading.Event()

    def push(record):
        sent.append(record)
        if record["type"] == "live.phone.cancel":
            return
        reviewing = record["type"] == "live.phone.tool"
        if reviewing:
            app.live.receive(peer, result(record, "approved"), push)
        if before_run == reviewing:
            # Pause after approval or after dispatch, before the SMS receipt.
            reached.set()
            assert resume.wait(10)
        if not reviewing:
            app.live.receive(peer, result(record, "sent"), push)

    home.generate = lambda *args: {
        "phone_tool": {"name": "text", "query": "Baby Bro", "body": "I'm here"}
    }
    app.live.receive(peer, ready(request), push)
    home.submit_message(
        {"request_id": request, "body": "Text Baby Bro I'm here"},
        source="phone",
        phone_turn=app.live.phone_turn(peer, request),
    )
    worker = threading.Thread(target=home._reply, daemon=True)
    worker.start()
    try:
        assert reached.wait(10)
        answer = home.cancel_reply({"message_id": request})
    finally:
        resume.set()
        worker.join(10)
    assert not worker.is_alive()
    assert answer["cancelled"] is before_run
    reply = home.store.conversation()["messages"][-1]
    assert sum(r["type"] == "live.phone.run" for r in sent) == (0 if before_run else 1)
    if before_run:
        assert reply["cancelled"]
        assert sent[-1]["type"] == "live.phone.cancel"
    else:
        assert reply["body"] == "Your phone sent the text."
        assert not reply.get("suggestions") and not reply.get("cancelled")


def test_phone_tool_validation_matches_android_uri_and_utf16_limits():
    from gofer.devices.phone_tools import checked_tool

    for url in [
        "https://example.org/%zz",
        "https://example.org/%1",
        "https://a_b.org",
        "https://example.org/a|b",
        "https://example.org:0",
        "https://ex.org/[bad]",
    ]:
        assert checked_tool({"name": "browser", "query": url}, "") is None, url
    assert checked_tool({"name": "browser", "query": "https://example.org/%20?q=ok"}, "")
    for name, field, limit in [
        ("text", "body", 1000),
        ("call", "query", 60),
        ("navigate", "query", 200),
    ]:
        tool = {"name": name, "query": "Baby", field: "a" * (limit - 2) + "😀"}
        assert checked_tool(tool, tool["query"])
        tool[field] = "a" + tool[field]
        assert checked_tool(tool, tool["query"]) is None


@pytest.mark.parametrize("change", ["ended", "replaced", "during-dispatch"])
def test_a_phone_action_waiting_for_a_tap_ends_with_its_microphone(live, window, change):
    app, peer, _, pushed, _ = live
    stream = str(uuid4())

    def push(record):
        pushed.append(record)
        assert record["type"] != "live.phone.run"
        if record["type"] != "live.phone.tool":
            return
        if change == "ended":
            app.live.receive(peer, audio(stream, 1, end=True), push)
        elif change == "replaced":
            window.change(active=False, session="", voiceSource="")
            second = second_phone(app)
            answers: list[dict[str, Any]] = []
            start = control("voice_start")
            app.live.receive(second, start, answers.append)
            assert results(answers, start)["ok"]
        app.live.receive(peer, result(record, "approved"), push)

    def begin():
        if change != "during-dispatch":
            pytest.fail("late dispatch")
        app.live.receive(peer, audio(stream, 1, end=True), push)

    start = control("voice_start")
    app.live.receive(peer, start, push)
    assert results(pushed, start)["ok"]
    app.live.receive(peer, ready(stream, "microphone"), push)
    app.live.receive(peer, audio(stream, 0), push)
    words = "Call Alex"
    turn = app.live.voice_turn(app.live.screen_phrase(words)["phone_turn"], words)
    assert turn
    assert turn.invoke({"name": "call", "query": "Alex"}, threading.Event(), begin) == "unavailable"
    assert pushed[-1]["type"] == "live.phone.cancel"
