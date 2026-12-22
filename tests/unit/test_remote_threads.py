"""Remote thread turns that are refused, fail, lose the connection or are closed early.

The refusals run against a real enabled desktop. The turns swap the device session
for a scripted other desktop, so no test waits on the network.
"""

from __future__ import annotations

import asyncio
import itertools
import secrets
import threading
from collections.abc import AsyncGenerator, AsyncIterable, Callable, Sequence
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from gofer.devices import remote_threads
from gofer.devices.control import DeviceControl
from gofer.devices.phone_guard import DESKTOP_LOCKED_DETAIL
from gofer.devices.remote_threads import RemoteThreadError, RemoteThreads
from tests.helpers.paired_desktops import desktops as desktops  # noqa: F401 - fixture
from tests.helpers.paired_desktops import run_turn

PEER = str(uuid4())  # the other desktop in the scripted turns
REMOTE = str(uuid4())  # the other desktop's thread for the conversation
LOST = "Desk B: Lost the connection to Desk B. The turn may still be running there."


def known_peer(
    control: DeviceControl, role: str = "desktop", *, active: bool = True, address: bool = False
) -> str:
    """A device in ``control``'s registry, paired directly rather than over the network."""
    registry = control.registry
    assert registry is not None
    peer, pin = str(uuid4()), secrets.token_bytes(32)
    registry.propose(peer, pin, role, registry.clock() + 300)
    registry.confirm(peer, pin.hex())
    if active:
        ready = {"type": "session.ready_ack", "device_id": peer, "trust_revision": 1}
        registry.acknowledge(peer, pin, role, ready)
    registry.save_name(peer, "Desk B")
    if address:
        registry.save_endpoint(peer, {"host": "127.0.0.1", "port": 9})
    return peer


def test_a_computer_without_device_pairing_refuses_remote_turns():
    threads = RemoteThreads(SimpleNamespace(application=None))
    with pytest.raises(RemoteThreadError, match=r"^Device pairing is off on this computer\.$"):
        threads.machine(str(uuid4()))
    events = asyncio.run(collect(threads.stream(machine=str(uuid4()), messages=[])))
    assert events == [{"type": "error", "error": "Device pairing is off on this computer."}]


def test_only_an_active_paired_desktop_can_run_a_turn(desktops):
    main = desktops()
    assert main.registry is not None
    phone = known_peer(main, "controller", address=True)
    unconfirmed = known_peer(main, active=False, address=True)
    revoked = known_peer(main, address=True)
    main.registry.revoke(revoked)
    threads = RemoteThreads(main)
    for peer in (phone, unconfirmed, revoked, str(uuid4())):
        with pytest.raises(RemoteThreadError) as refused:
            threads.machine(peer)
        assert str(refused.value) == "That computer is no longer paired with this one."


def test_a_paired_desktop_without_a_known_address_is_refused_with_how_to_connect(desktops):
    main = desktops()
    peer = known_peer(main)
    with pytest.raises(RemoteThreadError) as refused:
        RemoteThreads(main).machine(peer)
    assert str(refused.value) == (
        "This computer doesn't know Desk B's address yet. Open Raticode on Desk B "
        "so the two computers can connect."
    )
    # Once the address is known the same desktop is accepted.
    assert main.registry is not None
    main.registry.save_endpoint(peer, {"host": "127.0.0.1", "port": 9})
    assert RemoteThreads(main).machine(peer)["name"] == "Desk B"


def test_a_conversation_without_a_user_message_sends_nothing(desktops):
    main = desktops()
    peer = known_peer(main, address=True)
    events = run_turn(main, peer, messages=[{"role": "assistant", "body": "Hello"}])
    assert events == [{"type": "error", "error": "There is no message to send."}]


# Turns against a scripted other desktop.


class FakeApp:
    """The parts of DeviceApplication a remote turn uses, without a database."""

    def __init__(self, known_thread: str | None = REMOTE) -> None:
        self.sequence = itertools.count(1)
        self.registry = SimpleNamespace(
            identity=SimpleNamespace(device_id=str(uuid4())),
            list=lambda: [
                {"device_id": PEER, "name": "Desk B", "role": "desktop", "state": "active"}
            ],
        )
        self.known_thread = known_thread
        self.saved: list[tuple[str, str, str]] = []
        self.dropped: list[dict[str, Any]] = []

    def _session_event(
        self,
        peer: str,
        kind: str,
        payload: dict[str, Any],
        *,
        thread_id: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        return {
            "version": 2,
            "id": str(uuid4()),
            "thread_id": thread_id,
            "request_id": request_id or str(uuid4()),
            "sequence": next(self.sequence),
            "type": kind,
            "payload": payload,
        }

    def remote_result(self, peer: str, event: dict[str, Any]) -> None:
        # The real application refuses events that don't match the device protocol.
        if "sequence" not in event:
            self.dropped.append(event)
            raise ValueError("invalid_remote_response")

    def acknowledgment(self, peer: str) -> dict[str, Any]:
        return {"type": "session.ack"}

    def advertisement(self, peer: str) -> dict[str, Any]:
        return {"type": "session.advertisement"}

    def remote_thread(self, peer: str, local: str) -> str | None:
        return self.known_thread

    def save_remote_thread(self, peer: str, local: str, remote: str) -> None:
        self.saved.append((peer, local, remote))


class Threads(RemoteThreads):
    """RemoteThreads over FakeApp instead of a real DeviceApplication."""

    def _app(self) -> Any:
        return self.control.application


def answer(event: dict[str, Any], kind: str, payload: dict[str, Any]) -> dict[str, Any]:
    """The other desktop's answer to ``event``."""
    return {
        "version": 2,
        "id": str(uuid4()),
        "thread_id": event["thread_id"],
        "request_id": event["request_id"],
        "sequence": 1,
        "type": kind,
        "payload": payload,
    }


class OtherDesktop:
    """Stands in for client.exchange: one scripted device session per call."""

    def __init__(
        self,
        respond: Callable[[dict[str, Any]], list[dict[str, Any]]] = lambda event: [],
        *,
        hold: bool = False,
        failure: Exception | None = None,
    ) -> None:
        self.respond = respond
        self.hold = hold
        self.failure = failure
        self.sessions: list[dict[str, Any]] = []  # the request that opened each session
        self.sent: list[dict[str, Any]] = []  # every event this computer sent
        self.closed = 0

    def exchange(
        self,
        registry: Any,
        peer: str,
        request: dict[str, Any],
        sink: Callable[[dict[str, Any]], None],
        *,
        preface: Sequence[dict[str, Any]] = (),
        trailer: Sequence[dict[str, Any]] = (),
        ticker: Callable[[], Sequence[dict[str, Any]]] | None = None,
        done: Callable[[dict[str, Any]], bool] | None = None,
        idle: float | None = None,
    ) -> Any:
        assert peer == PEER
        # Recorded when the session is opened, before it gets a turn on the loop.
        self.sessions.append(request)
        return self._session(request, sink, trailer, ticker, done)

    async def _session(
        self,
        request: dict[str, Any],
        sink: Callable[[dict[str, Any]], None],
        trailer: Sequence[dict[str, Any]],
        ticker: Callable[[], Sequence[dict[str, Any]]] | None,
        done: Callable[[dict[str, Any]], bool] | None,
    ) -> str:
        if self.failure is not None:
            raise self.failure
        finished = False
        for event in [request, *(ticker() if ticker else [])]:
            self.sent.append(event)
            for record in self.respond(event):
                sink(record)
                finished = finished or bool(done and done(record))
        if finished:
            for event in trailer:
                self.sent.append(event)
                for record in self.respond(event):
                    sink(record)
            return "closed"
        if self.hold:
            try:
                await asyncio.Event().wait()  # the turn keeps running there
            finally:
                self.closed += 1
        return "closed"

    def cancels(self) -> list[dict[str, Any]]:
        """Every request.cancel this computer sent, in a session or on its own."""
        events = self.sent + [s for s in self.sessions if s not in self.sent]
        return [e for e in events if e["type"] == "request.cancel"]


async def collect(stream: AsyncIterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return [event async for event in stream]


def threads_with(
    other: OtherDesktop, monkeypatch: pytest.MonkeyPatch, app: FakeApp | None = None
) -> Threads:
    monkeypatch.setattr(remote_threads, "exchange", other.exchange)
    control = SimpleNamespace(application=app or FakeApp(), loop=None, _reachable=lambda _: True)
    return Threads(control)


def start(threads: Threads, **options: Any) -> AsyncGenerator[dict[str, Any], None]:
    threads.control.loop = asyncio.get_running_loop()
    return threads.stream(
        machine=PEER,
        messages=[{"role": "user", "body": "Run the checks"}],
        conversation_id="local-thread",
        **options,
    )


def test_three_failed_session_polls_end_the_turn_naming_the_desktop(monkeypatch):
    other = OtherDesktop(failure=OSError("connection refused"))
    threads = threads_with(other, monkeypatch)
    real_sleep = asyncio.sleep
    pauses: list[float] = []

    async def no_wait(delay: float, result: Any = None) -> Any:
        pauses.append(delay)
        return await real_sleep(0, result)

    monkeypatch.setattr(remote_threads.asyncio, "sleep", no_wait)

    async def run() -> list[dict[str, Any]]:
        return await collect(start(threads))

    events = asyncio.run(run())
    assert events == [{"type": "error", "error": LOST}]
    assert [s["type"] for s in other.sessions] == ["chat.submit"] * 3
    # Every retry resends the same message, so the other desktop runs it at most once.
    assert len({s["request_id"] for s in other.sessions}) == 1
    assert pauses.count(2) == 2  # a pause between the three attempts
    assert other.cancels() == []


def test_an_error_for_the_request_names_the_desktop(monkeypatch):
    def respond(event: dict[str, Any]) -> list[dict[str, Any]]:
        if event["type"] == "chat.submit":
            detail = "Codex isn't signed in on this computer."
            return [answer(event, "error", {"code": "provider_unavailable", "detail": detail})]
        if event["type"] == "thread.history.request":
            return [answer(event, "thread.history.snapshot", {"messages": []})]
        return []

    other = OtherDesktop(respond)
    threads = threads_with(other, monkeypatch)

    async def run() -> list[dict[str, Any]]:
        return await collect(start(threads))

    events = asyncio.run(run())
    assert events == [{"type": "error", "error": "Desk B: Codex isn't signed in on this computer."}]
    assert len(other.sessions) == 1
    assert other.cancels() == []


def test_a_message_the_other_desktop_flags_says_it_locked_this_computer(monkeypatch):
    def respond(event: dict[str, Any]) -> list[dict[str, Any]]:
        if event["type"] == "chat.submit":
            refusal = {"code": "unauthorized", "detail": DESKTOP_LOCKED_DETAIL}
            return [answer(event, "error", refusal)]
        if event["type"] == "thread.history.request":
            return [answer(event, "thread.history.snapshot", {"messages": []})]
        return []

    other = OtherDesktop(respond)
    threads = threads_with(other, monkeypatch)

    async def run() -> list[dict[str, Any]]:
        return await collect(start(threads))

    [refused] = asyncio.run(run())
    assert refused["type"] == "error"
    assert refused["error"].startswith(
        "Desk B locked the threads this computer runs there: it flagged a request from here "
        "as suspicious and stopped it."
    )
    assert "Settings > Devices > Paired devices, and choose Unlock" in refused["error"]
    assert other.cancels() == []


def progress(event: dict[str, Any], submit: dict[str, Any]) -> list[dict[str, Any]]:
    """The other desktop's journal: the user's message, then three thoughts."""

    def thought(text: str) -> dict[str, Any]:
        return {
            "id": str(uuid4()),
            "role": "assistant",
            "text": text,
            "presentation": {"kind": "thought"},
        }

    messages = [
        {"id": submit["request_id"], "role": "user", "text": "Run the checks"},
        thought(""),
        thought("Reading files"),
        thought("Running tests"),  # still being written, so not shown yet
    ]
    return [
        answer(event, "thread.history.snapshot", {"messages": messages}),
        # A broken record on the same session is dropped, not shown in the turn.
        {"type": "chat.message", "request_id": submit["request_id"], "payload": {"text": "x"}},
    ]


def running_turn() -> OtherDesktop:
    """The other desktop accepts the message and keeps the turn running."""
    submitted: list[dict[str, Any]] = []

    def respond(event: dict[str, Any]) -> list[dict[str, Any]]:
        if event["type"] == "chat.submit":
            submitted.append(event)
        if event["type"] == "thread.history.request" and submitted:
            return progress(event, submitted[0])
        if event["type"] == "request.cancel":
            return [answer(event, "request.status", {"status": "cancel_requested"})]
        return []

    return OtherDesktop(respond, hold=True)


def test_closing_a_turn_early_asks_the_other_desktop_to_stop_once(monkeypatch):
    other = running_turn()
    app = FakeApp()
    threads = threads_with(other, monkeypatch, app)

    async def run() -> tuple[dict[str, Any], list[dict[str, Any]]]:
        stream = start(threads)
        first = await anext(stream)
        # Closing the thread closes its stream; the cancel goes out before aclose returns.
        await stream.aclose()
        cancels = other.cancels()
        for _ in range(5):
            await asyncio.sleep(0)  # let the cancel's own session and the close run
        return first, cancels

    first, cancels = asyncio.run(run())
    assert first == {"type": "thought", "text": "Reading files"}
    submit = other.sessions[0]
    assert submit["type"] == "chat.submit"
    assert len(cancels) == 1
    assert cancels[0]["request_id"] == submit["request_id"]
    assert cancels[0]["thread_id"] == REMOTE
    assert cancels[0]["payload"] == {"reason": "Stopped on the main desktop"}
    # The cancel opened its own session, and the turn's session was closed.
    assert other.sessions[-1] is cancels[0]
    assert other.closed == 1
    assert other.cancels() == cancels
    assert [e["payload"] for e in app.dropped] == [{"text": "x"}]


def test_a_turn_already_stopped_by_its_cancel_event_sends_no_second_cancel(monkeypatch):
    other = running_turn()
    threads = threads_with(other, monkeypatch)
    stop = threading.Event()
    stop.set()

    async def run() -> dict[str, Any]:
        stream = start(threads, cancel_event=stop)
        first = await anext(stream)
        await stream.aclose()
        for _ in range(5):
            await asyncio.sleep(0)
        return first

    assert asyncio.run(run()) == {"type": "thought", "text": "Reading files"}
    # The open session carried the cancel; closing the stream sends nothing more.
    cancels = other.cancels()
    assert len(cancels) == 1
    assert cancels[0] in other.sent
    assert [s["type"] for s in other.sessions] == ["chat.submit"]


def test_a_new_thread_there_carries_the_turns_settings_and_reports_refusals(monkeypatch):
    refusal = {"code": "invalid_request", "detail": "That model isn't available here."}

    def respond(event: dict[str, Any]) -> list[dict[str, Any]]:
        if event["type"] == "catalog.request":
            projects = [{"id": "p-1", "name": "Other"}, {"id": "p-2", "name": "Raticode"}]
            return [answer(event, "catalog.snapshot", {"projects": projects})]
        if event["type"] == "thread.create":
            return [answer(event, "error", refusal)]
        return []

    other = OtherDesktop(respond)
    app = FakeApp(known_thread=None)
    threads = threads_with(other, monkeypatch, app)

    async def run() -> list[dict[str, Any]]:
        return await collect(
            start(
                threads,
                effort="high",
                permission_mode="read-only",
                workflow={"projectRoot": "/home/someone/raticode"},
            )
        )

    assert asyncio.run(run()) == [
        {"type": "error", "error": "Desk B: That model isn't available here."}
    ]
    created = next(s for s in other.sessions if s["type"] == "thread.create")
    assert created["payload"]["project_id"] == "p-2"
    assert created["payload"]["effort"] == "high"
    assert created["payload"]["permission_mode"] == "read-only"
    assert app.saved == []

    refusal = {"code": "unauthorized", "detail": "Not allowed."}
    events = asyncio.run(run())
    assert "turn on Run threads from this desktop" in events[0]["error"]


@pytest.mark.parametrize(
    ("other", "error"),
    [
        (OtherDesktop(failure=OSError("connection refused")), "Couldn't reach the other computer."),
        (OtherDesktop(), "The other computer didn't answer."),
    ],
)
def test_a_new_thread_there_needs_the_other_desktop_to_answer(other, error, monkeypatch):
    threads = threads_with(other, monkeypatch, FakeApp(known_thread=None))

    async def run() -> list[dict[str, Any]]:
        return await collect(start(threads))

    assert asyncio.run(run()) == [{"type": "error", "error": error}]
    assert [s["type"] for s in other.sessions] == ["catalog.request"]
