"""Where a new session's stream of desktop events starts, and what a resent sync gets.

A phone keeps its sync request queued until the answer arrives and resends it on every
connection, with the cursor it had when it queued it. When the desktop resumed from that
old cursor, it replayed read answers the phone had applied long ago. Phones up to 0.41
refused such an answer once it was old and ended the connection, then reconnected 4-5 s
later, resent the same request and got the same replay, until they were reinstalled.
"""

from __future__ import annotations

import itertools
from typing import Any
from uuid import uuid4

import pytest

from gofer.devices.application import DeviceApplication
from gofer.devices.binding import SessionBinding
from gofer.devices.framing import Frame
from gofer.devices.pairing import Invitations
from gofer.devices.registry import DeviceRegistry
from gofer.devices.service import DeviceSession
from gofer.devices.storage import Identity
from tests.helpers.stand_ins import MemorySecrets
from tests.unit.test_device_application import event, grant
from tests.unit.test_device_pairing import Client


@pytest.fixture
def paired(tmp_path):
    registry = DeviceRegistry(tmp_path / "registry", MemorySecrets(), initialize=True)
    identity = Identity.create()
    peer = identity.device_id
    registry.propose(peer, identity.pin, "controller", registry.clock() + 300)
    registry.confirm(peer, identity.pin.hex())
    registry.acknowledge(
        peer,
        identity.pin,
        "controller",
        {"type": "session.ready_ack", "device_id": peer, "trust_revision": 1},
    )
    yield registry, DeviceApplication(registry), identity
    registry.close()


def connect(
    registry: DeviceRegistry, app: DeviceApplication, identity: Identity
) -> tuple[Client, DeviceSession, list[dict[str, Any]]]:
    """A resumed, signed-in session, and what the desktop sent right after sign-in."""
    client = Client(registry, identity=identity, mode="resume")
    frames = client.drain()
    server = DeviceSession(registry, Invitations(registry), Frame.decode(frames[0]), app)
    for _ in range(20):
        for frame in frames:
            client.receive(server.receive(frame))
        frames = client.drain()
        if server.tls.handshake_complete and client.tls.handshake_complete and not frames:
            break
    binding = SessionBinding(
        client.session_id, "resume", identity.device_id, registry.identity.device_id, "controller"
    )
    echoed, ready = client.send(server, binding.record())
    assert echoed == binding.record() and ready["type"] == "session.ready"
    after_sign_in = client.send(
        server,
        {
            "type": "session.ready_ack",
            "device_id": identity.device_id,
            "trust_revision": ready["trust_revision"],
        },
    )
    assert server.stage == "active"
    return client, server, after_sign_in + client.receive(server.poll())


def sync(after: int | None, sequence: int) -> dict[str, Any]:
    return event(
        "sync.request",
        sequence=sequence,
        thread_id=None,
        payload={"after_sequence": after, "limit": 100},
    )


PHONE_SEQUENCES = itertools.count(100)


def accepted_chats(app: DeviceApplication, peer: str, count: int) -> list[int]:
    """Events waiting for the phone, like answers it was sent while it slept."""
    sequences: list[int] = []
    for _ in range(count):
        request = event(sequence=next(PHONE_SEQUENCES))
        grant(app, peer, request)
        sequences.extend(e["sequence"] for e in app.handle(peer, request))
    return sequences


def test_a_new_session_streams_nothing_before_the_phone_says_where_it_is(paired):
    registry, app, identity = paired
    accepted_chats(app, identity.device_id, 3)

    client, server, sent = connect(registry, app, identity)
    # Before, the stream started at sequence 0: every retained event, oldest first.
    assert sent == []
    assert client.receive(server.poll()) == []

    answered = client.send(server, sync(None, 0))
    assert [e["type"] for e in answered] == ["chat.accepted"]


def test_a_resent_sync_gets_its_earlier_answer_and_never_replays_from_its_old_cursor(paired):
    registry, app, identity = paired
    peer = identity.device_id
    old = accepted_chats(app, peer, 2)

    # The phone's sync request, queued while it held everything up to old[-1].
    queued = sync(old[-1], 0)
    client, server, _ = connect(registry, app, identity)
    client.send(server, queued)
    [answer] = [e for e in app.pending(peer, old[-1]) if e["request_id"] == queued["request_id"]]
    assert answer["type"] == "sync.snapshot"
    # Then a read answer and more events reached the phone, and the connection dropped
    # before the sync answer did. The phone kept the request queued.
    applied = accepted_chats(app, peer, 3)
    assert min(applied) > answer["sequence"]

    client, server, sent = connect(registry, app, identity)
    assert sent == []
    # The phone resends its queue on connecting, old sync request included.
    resent = client.send(server, queued)
    assert resent == [answer]
    # Nothing replays from the request's old cursor while the phone settles.
    for _ in range(3):
        assert client.receive(server.poll()) == []

    # The answer cleared the request; the phone's next sync names where it is now.
    newer = accepted_chats(app, peer, 1)
    streamed = client.send(server, sync(applied[-1], 1))
    streamed += client.receive(server.poll()) + client.receive(server.poll())
    sequences = [e["sequence"] for e in streamed]
    assert sequences[0] == newer[0]
    assert all(sequence > applied[-1] for sequence in sequences)


def test_a_resent_sync_whose_answer_is_gone_resumes_from_its_cursor_as_before(paired):
    registry, app, identity = paired
    peer = identity.device_id
    old = accepted_chats(app, peer, 1)
    queued = sync(None, 0)
    client, server, _ = connect(registry, app, identity)
    client.send(server, queued)
    with app.registry.transaction():
        app.registry.db.execute(
            "DELETE FROM device_outbox WHERE peer=? AND sequence>?", (peer, old[-1])
        )

    client, server, _ = connect(registry, app, identity)
    assert [e["sequence"] for e in client.send(server, queued)] == old


def test_a_fresh_sync_under_a_reused_id_is_not_taken_for_a_resend(paired):
    registry, app, identity = paired
    queued = sync(None, 0)
    client, server, _ = connect(registry, app, identity)
    client.send(server, queued)
    changed = {**queued, "payload": {"after_sequence": 5, "limit": 100}}
    assert app.earlier_sync_answer(identity.device_id, changed) is None
    assert app.earlier_sync_answer(identity.device_id, sync(None, 1)) is None
    assert app.earlier_sync_answer(identity.device_id, {**queued, "id": str(uuid4())}) is None
