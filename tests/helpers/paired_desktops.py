"""Paired desktops over real loopback TLS, with disposable identities, for device tests."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from gofer.devices.control import DeviceControl


class TestSecrets:
    __test__ = False

    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def get(self, account: str) -> str | None:
        return self.values.get(account)

    def put(self, account: str, value: str) -> None:
        self.values[account] = value


def wait(condition: Callable[[], Any], timeout: float = 15) -> Any:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if result := condition():
            return result
        time.sleep(0.05)
    raise AssertionError("condition not met")


def pair(initiator: DeviceControl, responder: DeviceControl, name: str = "Desk B") -> None:
    """``initiator`` pastes ``responder``'s invitation, as in Pair another desktop."""
    assert responder.invitations is not None and responder.port is not None
    invite = responder.invitations.create(
        name, {"host": "127.0.0.1", "port": responder.port}, role="desktop"
    )
    preview = initiator.action({"action": "preview", "uri": invite["uri"]})
    initiator.action(
        {"action": "pair", "uri": invite["uri"], "fingerprint": preview["fingerprint"]}
    )
    peer = initiator.registry.identity.device_id  # type: ignore[union-attr]
    candidate = wait(
        lambda: next((p for p in responder.status()["peers"] if p["device_id"] == peer), None)
    )
    responder.action(
        {"action": "confirm", "device_id": peer, "fingerprint": candidate["fingerprint"]}
    )
    wait(lambda: initiator.status()["outbound"] == "trust_saved")


def peer_row(control: DeviceControl, peer: DeviceControl) -> dict[str, Any]:
    devices = control.action({"action": "fleet_status"})["devices"]
    return next(d for d in devices if d["device_id"] == identity(peer))


def identity(control: DeviceControl) -> str:
    assert control.registry is not None
    return control.registry.identity.device_id


@pytest.fixture
def desktops(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[], Any]]:
    for name in ("RATICODE_DEVICE_EXPERIMENTAL_NETWORK", "RATICODE_DEVICE_HOST"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("RATICODE_DEVICE_PORT", raising=False)
    created: list[DeviceControl] = []

    def make() -> DeviceControl:
        control = DeviceControl(tmp_path / str(len(created)), store=TestSecrets())
        control.action({"action": "enable"})
        created.append(control)
        return control

    yield make
    for control in created:
        control.close()


def host_for(worker: DeviceControl, main: DeviceControl, root: Path) -> None:
    """The worker allows the main desktop to run threads in one open project."""
    from gofer.ui.device_context import shared_context

    assert worker.application is not None
    worker.application.workspace.providers = [
        {"id": "codex", "models": ["cli-default"], "efforts": {}}
    ]
    worker.action({"action": "host_threads", "device_id": identity(main), "enabled": True})
    context = shared_context(
        {},
        {"remThreads": {"projects": [{"root": str(root), "name": root.name}]}},
        [{"id": "codex", "defaultPermissionMode": "read-only"}],
        None,
    )
    worker.action({"action": "host_template", "device_id": identity(main), "context": context})


def run_turn(
    main: DeviceControl, worker: DeviceControl | str, **options: Any
) -> list[dict[str, Any]]:
    """Every event of one remote turn ``main`` runs on ``worker`` (a desktop or its device ID)."""
    from gofer.devices.remote_threads import RemoteThreads

    machine = worker if isinstance(worker, str) else identity(worker)

    async def collect() -> list[dict[str, Any]]:
        return [
            event
            async for event in RemoteThreads(main).stream(
                machine=machine,
                provider="codex",
                model="cli-default",
                **options,
            )
        ]

    return asyncio.run(collect())


def answer_on(worker: DeviceControl, reply: str) -> threading.Thread:
    """Stand in for the worker's provider: claim the turn, then finish it."""
    assert worker.application is not None
    app = worker.application

    def work() -> None:
        claimed = wait(app.claim, timeout=20)
        time.sleep(1.5)  # long enough for a progress poll to see the running turn
        app.complete(claimed["peer"], claimed["event"]["request_id"], reply)

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    return thread
