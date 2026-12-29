"""The phone as RT Computer Use's remote: status, Allow/Deny, answers, Resume and Stop.

A stand-in for the desktop window's RT Computer Use service runs on loopback with the
same admin route and token check (agent-browser.cjs) and holds one of Rem's actions
until an answer arrives, as computer-control.cjs does.
"""

from __future__ import annotations

import json
import secrets
import threading
from collections.abc import Iterator
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from gofer.devices.phone_computer import ComputerTurns, PhoneComputer
from gofer.ui.computer_tools import NAME, UNAVAILABLE
from gofer.ui.desktop_grants import DesktopService, thread_owner
from tests.unit.test_device_application import application as application
from tests.unit.test_device_desktop_control import phone as phone


class FakeDesktop:
    """The window's /computer/admin route, with one held action and a gate's answers."""

    def __init__(self) -> None:
        self.token = secrets.token_hex(32)
        self.calls: list[dict[str, Any]] = []
        self.active = False
        self.paused = False
        self.heard = ""
        self.owner = ""
        self.pending: dict[str, dict[str, Any]] = {}
        self.answers: dict[str, str] = {}
        self.answered = threading.Event()
        desktop = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def do_POST(self) -> None:  # noqa: N802 - http.server's name
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if (
                    self.path != "/computer/admin"
                    or self.headers.get("Authorization") != f"Bearer {desktop.token}"
                ):
                    self._reply(403, {"error": "Forbidden"})
                    return
                desktop.calls.append(body)
                self._reply(200, desktop.admin(body))

            def _reply(self, code: int, value: dict[str, Any]) -> None:
                data = json.dumps(value).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.service = DesktopService(
            name=NAME,
            url=f"http://127.0.0.1:{self.server.server_address[1]}/computer",
            admin_token=self.token,
            unavailable=UNAVAILABLE,
        )

    def admin(self, body: dict[str, Any]) -> dict[str, Any]:
        action = body.get("action")
        if action == "status":
            if not self.active:
                return {"support": "x11", "reason": "", "active": False}
            return {
                "support": "x11",
                "reason": "",
                "active": True,
                "owner": self.owner,
                "label": "Rem",
                "status": "Rem is waiting for your OK."
                if self.pending
                else "Rem is using your computer.",
                "paused": self.paused,
                "heard": self.heard,
                "steps": 4,
                "approvals": list(self.pending.values()),
                # Fields the phone must never see.
                "screenshot": "AAAA",
                "point": {"x": 10, "y": 20},
            }
        if action == "answer":
            item = self.pending.pop(str(body.get("id")), None)
            if item is None:
                return {"answered": False}
            self.answers[item["id"]] = str(body.get("value"))
            self.answered.set()
            return {"answered": True}
        if action == "resume":
            was = self.paused
            self.paused = False
            return {"resumed": was}
        if action == "stop":
            was = self.active
            self.active = False
            self.pending.clear()
            self.answered.set()
            return {"stopped": was}
        return {}

    def hold(
        self, kind: str, text: str, app: str = "Firefox", choices: list[str] | None = None
    ) -> str:
        identifier = f"a{len(self.answers) + len(self.pending) + 1}"
        self.pending[identifier] = {
            "id": identifier,
            "kind": kind,
            "app": app,
            "text": text,
            "choices": choices or [],
        }
        self.active = True
        return identifier


@pytest.fixture
def desktop() -> Iterator[FakeDesktop]:
    fake = FakeDesktop()
    yield fake
    fake.server.shutdown()
    fake.server.server_close()


@pytest.fixture
def remote(phone, desktop, monkeypatch):
    app, peer, _context, send = phone
    monkeypatch.setenv("RATICODE_COMPUTER_USE", "1")
    turns = ComputerTurns()
    app.desktop.computer = PhoneComputer(service=lambda: desktop.service, turns=turns)
    app.desktop.enable(peer, True)
    return send, turns


def test_the_phone_gets_no_remote_while_the_feature_preview_is_off(phone, desktop, monkeypatch):
    app, peer, _context, send = phone
    monkeypatch.delenv("RATICODE_COMPUTER_USE", raising=False)
    app.desktop.computer = PhoneComputer(service=lambda: desktop.service)
    app.desktop.enable(peer, True)
    assert send("desktop.read", "overview")["value"]["computer_use"] is False
    assert send("desktop.read", "computer.status")["code"] == "unavailable"
    assert send("desktop.action", "computer.control", {"control": "stop"})["code"] == "unavailable"
    assert desktop.calls == []


def test_the_phone_gets_no_remote_without_the_desktop_window(phone, monkeypatch):
    app, peer, _context, send = phone
    monkeypatch.setenv("RATICODE_COMPUTER_USE", "1")
    app.desktop.computer = PhoneComputer(service=lambda: None)
    app.desktop.enable(peer, True)
    assert send("desktop.read", "overview")["value"]["computer_use"] is False
    assert send("desktop.read", "computer.status")["code"] == "unavailable"


def test_the_remote_needs_use_raticode_from_this_phone(phone, desktop, monkeypatch):
    app, _peer, _context, send = phone
    monkeypatch.setenv("RATICODE_COMPUTER_USE", "1")
    app.desktop.computer = PhoneComputer(service=lambda: desktop.service)
    assert send("desktop.read", "computer.status")["code"] == "unauthorized"
    assert send("desktop.action", "computer.control", {"control": "stop"})["code"] == "unauthorized"
    assert desktop.calls == []


def test_an_allow_from_the_phone_lets_rems_held_action_go_on(remote, desktop):
    send, turns = remote
    workflow = {"chatThreadId": "thread-computer-1"}
    turns.remember(workflow)
    desktop.owner = thread_owner(workflow)
    approval = desktop.hold("app", "Let Rem use Firefox?")
    finished: list[str] = []

    def rem_action() -> None:
        # Rem's act call waits on the gate until the user answers.
        if desktop.answered.wait(5) and desktop.answers.get(approval) == "allow":
            finished.append("clicked")

    held = threading.Thread(target=rem_action)
    held.start()
    assert send("desktop.read", "overview")["value"]["computer_use"] is True
    status = send("desktop.read", "computer.status")["value"]
    assert status["active"] is True and status["thread_id"] == "thread-computer-1"
    assert status["approvals"] == [
        {
            "id": approval,
            "kind": "app",
            "app": "Firefox",
            "text": "Let Rem use Firefox?",
            "choices": [],
        }
    ]
    assert "screenshot" not in status and "point" not in status
    assert finished == []

    after = send(
        "desktop.action",
        "computer.control",
        {"control": "answer", "approval_id": approval, "value": "allow"},
    )["value"]
    held.join(5)
    assert finished == ["clicked"]
    assert after["approvals"] == [] and after["status"] == "Rem is using your computer."
    # The card says what live voice just heard, as the desktop's bar does.
    desktop.heard = "You said “open Mail”. Waiting for Rem."
    assert send("desktop.read", "computer.status")["value"]["status"] == (
        "Rem is using your computer. You said “open Mail”. Waiting for Rem."
    )
    assert {"action": "answer", "id": approval, "value": "allow"} in desktop.calls


def test_deny_and_answers_reach_the_gate_and_a_second_answer_is_a_conflict(remote, desktop):
    send, _turns = remote
    action = desktop.hold("action", "Rem wants to: send the email")
    params = {"control": "answer", "approval_id": action, "value": "deny"}
    assert send("desktop.action", "computer.control", params)["ok"]
    assert desktop.answers[action] == "deny"
    assert send("desktop.action", "computer.control", params)["code"] == "conflict"

    question = desktop.hold("question", "Keep going?", app="", choices=["Continue", "Stop"])
    status = send("desktop.read", "computer.status")["value"]
    assert status["approvals"][0]["choices"] == ["Continue", "Stop"]
    assert send(
        "desktop.action",
        "computer.control",
        {"control": "answer", "approval_id": question, "value": "Continue"},
    )["ok"]
    assert desktop.answers[question] == "Continue"


def test_resume_and_stop_from_the_phone(remote, desktop):
    send, _turns = remote
    desktop.active = True
    desktop.paused = True
    assert send("desktop.read", "computer.status")["value"]["paused"] is True
    assert (
        send("desktop.action", "computer.control", {"control": "resume"})["value"]["paused"]
        is False
    )
    assert send("desktop.action", "computer.control", {"control": "resume"})["code"] == "conflict"
    held = desktop.hold("app", "Let Rem use Firefox?")
    stopped = send("desktop.action", "computer.control", {"control": "stop"})["value"]
    stopped.pop("digest", None)
    assert stopped == {"supported": True, "reason": "", "active": False}
    assert held not in desktop.answers and desktop.pending == {}
    # Stopping again is what the user wanted, not an error.
    assert send("desktop.action", "computer.control", {"control": "stop"})["ok"]


def test_the_phone_can_only_answer_stop_or_resume(remote, desktop):
    send, _turns = remote
    for params in (
        {"control": "click", "x": 1, "y": 2},
        {"control": "type", "text": "rm -rf /"},
        {"control": "answer", "approval_id": "../x", "value": "allow"},
        {"control": "answer", "approval_id": "a1", "value": "x" * 41},
    ):
        assert send("desktop.action", "computer.control", params)["ok"] is False
    assert [call for call in desktop.calls if call["action"] != "status"] == []


def test_a_wrong_token_or_a_closed_window_is_unavailable(phone, desktop, monkeypatch):
    app, peer, _context, send = phone
    monkeypatch.setenv("RATICODE_COMPUTER_USE", "1")
    forged = replace(desktop.service, admin_token="0" * 64)
    app.desktop.computer = PhoneComputer(service=lambda: forged)
    app.desktop.enable(peer, True)
    assert send("desktop.read", "computer.status")["code"] == "unavailable"
    closed = replace(desktop.service, url="http://127.0.0.1:9/computer")
    app.desktop.computer = PhoneComputer(service=lambda: closed)
    assert send("desktop.read", "computer.status")["code"] == "unavailable"


def test_the_last_granted_thread_names_a_holder_the_desktop_doesnt_name():
    turns = ComputerTurns()
    turns.remember({"chatThreadId": "first"})
    turns.remember({"chatThreadId": "second"})
    assert turns.thread("") == "second"
    assert turns.thread(thread_owner({"chatThreadId": "first"})) == "first"
    assert turns.thread("unknown-owner") == ""
    for index in range(40):
        turns.remember({"chatThreadId": f"t{index}"})
    assert turns.thread(thread_owner({"chatThreadId": "first"})) == ""


def test_the_phone_shows_rems_note_on_a_question_it_left_to_the_user(remote, desktop):
    """Rem's reason sits after the question on the phone card, as under it on the bar."""
    send, _turns = remote
    question = desktop.hold("question", "Send it now? " * 40, app="", choices=["Continue", "Stop"])
    desktop.pending[question]["note"] = "Rem needs you: Only you can say whether to send it."
    text = send("desktop.read", "computer.status")["value"]["approvals"][0]["text"]
    assert text.startswith("Send it now?")
    assert text.endswith(" · Rem needs you: Only you can say whether to send it.")
    assert len(text) <= 300
