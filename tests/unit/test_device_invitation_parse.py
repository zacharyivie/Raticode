"""Every way parse_invitation refuses a desktop invitation link, one changed field at a time."""

from __future__ import annotations

import base64
import json
from collections.abc import Callable
from functools import partial
from typing import Any, cast
from uuid import uuid4

import pytest

from gofer.devices.pairing import UNUSED_RELAY_ORIGIN, Invitations, parse_invitation
from gofer.devices.registry import DeviceRegistry, PairingError
from tests.helpers.stand_ins import MemorySecrets

NOW = 1_800_000_000
PREFIX = "raticode://pair?v=2&data="
B64URL = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
INVALID = "invalid_or_expired_invitation"
EXPIRED = "invitation_expired_or_clock_mismatch"


def token() -> str:
    """43 canonical base64url characters, the shape of secrets.token_urlsafe(32)."""
    return base64.urlsafe_b64encode(bytes(range(1, 33))).rstrip(b"=").decode()


def valid() -> dict[str, Any]:
    """The fields Invitations.create writes, in its order."""
    return {
        "version": 2,
        "profile": "raticode-tls13-v2",
        "invitation_id": str(uuid4()),
        "responder_id": str(uuid4()),
        "responder_name": "Studio desktop",
        "responder_role": "desktop",
        "responder_spki_sha256": "ab" * 32,
        "secret": token(),
        "expires_at": NOW + 300,
        "relay": UNUSED_RELAY_ORIGIN,
        "pair_initiator_topic": token(),
        "pair_responder_topic": token(),
        "lan_endpoint": {"host": "192.168.1.20", "port": 47321},
    }


def encode(raw: bytes) -> str:
    return PREFIX + base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def link(data: Any) -> str:
    return encode(json.dumps(data, separators=(",", ":")).encode())


def changed(**fields: Any) -> str:
    return link({**valid(), **fields})


def without(name: str) -> str:
    data = valid()
    del data[name]
    return link(data)


def endpoint(**fields: Any) -> str:
    return changed(lan_endpoint={"host": "192.168.1.20", "port": 47321, **fields})


def odd_last_bit(text: str) -> str:
    """The same bytes with a nonzero unused low bit in the last character."""
    return text[:-1] + B64URL[B64URL.index(text[-1]) | 1]


def noncanonical_data() -> str:
    # Pad the name until the JSON leaves a partial last group, so the final character
    # has unused bits that a lax decoder would ignore.
    data = valid()
    raw = json.dumps(data, separators=(",", ":")).encode()
    while len(raw) % 3 == 0:
        data["responder_name"] += "x"
        raw = json.dumps(data, separators=(",", ":")).encode()
    return odd_last_bit(encode(raw))


REFUSALS: dict[str, tuple[str, Callable[[], str]]] = {
    # Checked before decoding.
    "wrong prefix": ("invalid_invitation", lambda: link(valid()).replace("v=2", "v=1")),
    "other scheme": (
        "invalid_invitation",
        lambda: link(valid()).replace("raticode://", "https://"),
    ),
    "over 4,096 characters": (
        "invalid_invitation",
        lambda: PREFIX + "A" * (4097 - len(PREFIX)),
    ),
    "plus sign": ("invalid_invitation", lambda: link(valid())[:-1] + "+"),
    "slash": ("invalid_invitation", lambda: link(valid())[:-1] + "/"),
    "space": ("invalid_invitation", lambda: link(valid()) + " "),
    "padding": ("invalid_invitation", lambda: link(valid()) + "="),
    "empty data": ("invalid_invitation", lambda: PREFIX),
    # Decoding and JSON shape.
    "non-canonical base64": (INVALID, noncanonical_data),
    "impossible base64 length": (INVALID, lambda: PREFIX + "A" * 41),
    "not UTF-8": (INVALID, lambda: encode(b"\xff\xfe\xfd")),
    "not JSON": (INVALID, lambda: encode(b"{version:2}")),
    "array": (INVALID, lambda: link([valid()])),
    "string": (INVALID, lambda: link("invitation")),
    "duplicate key": (
        INVALID,
        lambda: encode(json.dumps(valid(), separators=(",", ":")).encode()[:-1] + b',"version":2}'),
    ),
    "extra field": (INVALID, lambda: changed(note="hi")),
    **{f"missing {name}": (INVALID, partial(without, name)) for name in valid()},
    # Fixed values.
    "version true": (INVALID, lambda: changed(version=True)),
    "version 1": (INVALID, lambda: changed(version=1)),
    "version 3": (INVALID, lambda: changed(version=3)),
    "version string": (INVALID, lambda: changed(version="2")),
    "version float": (INVALID, lambda: changed(version=2.0)),
    "other profile": (INVALID, lambda: changed(profile="raticode-tls13-v1")),
    "responder controller": (INVALID, lambda: changed(responder_role="controller")),
    # IDs and name.
    "uppercase invitation_id": (
        INVALID,
        lambda: changed(invitation_id=str(uuid4()).upper()),
    ),
    "invitation_id without dashes": (INVALID, lambda: changed(invitation_id=uuid4().hex)),
    "invitation_id braces": (INVALID, lambda: changed(invitation_id=f"{{{uuid4()}}}")),
    "invitation_id number": (INVALID, lambda: changed(invitation_id=7)),
    "uppercase responder_id": (INVALID, lambda: changed(responder_id=str(uuid4()).upper())),
    "malformed responder_id": (INVALID, lambda: changed(responder_id="not-a-uuid")),
    "empty name": (INVALID, lambda: changed(responder_name="")),
    "81-character name": (INVALID, lambda: changed(responder_name="x" * 81)),
    "newline in name": (INVALID, lambda: changed(responder_name="Desk\ntop")),
    "escape in name": (INVALID, lambda: changed(responder_name="Desk\x1btop")),
    "bidi override in name": (INVALID, lambda: changed(responder_name="Desk‮top")),
    "name number": (INVALID, lambda: changed(responder_name=5)),
    # Relay.
    "relay http": (INVALID, lambda: changed(relay="http://relay.invalid")),
    "relay path": (INVALID, lambda: changed(relay="https://relay.invalid/pair")),
    "relay slash": (INVALID, lambda: changed(relay="https://relay.invalid/")),
    "relay query": (INVALID, lambda: changed(relay="https://relay.invalid?x=1")),
    "relay fragment": (INVALID, lambda: changed(relay="https://relay.invalid#x")),
    "relay userinfo": (INVALID, lambda: changed(relay="https://user@relay.invalid")),
    "relay password": (INVALID, lambda: changed(relay="https://user:pw@relay.invalid")),
    "relay port 8443": (INVALID, lambda: changed(relay="https://relay.invalid:8443")),
    "relay bad port": (INVALID, lambda: changed(relay="https://relay.invalid:99999")),
    "relay no host": (INVALID, lambda: changed(relay="https://")),
    "relay whitespace": (INVALID, lambda: changed(relay="https://relay.invalid\t")),
    "relay number": (INVALID, lambda: changed(relay=443)),
    # Identity pin, secret and topics.
    "uppercase spki": (INVALID, lambda: changed(responder_spki_sha256="AB" * 32)),
    "short spki": (INVALID, lambda: changed(responder_spki_sha256="ab" * 31)),
    "long spki": (INVALID, lambda: changed(responder_spki_sha256="ab" * 33)),
    "spki number": (INVALID, lambda: changed(responder_spki_sha256=1)),
    **{
        f"{name} {problem}": (INVALID, partial(changed, **{name: value}))
        for name in ("secret", "pair_initiator_topic", "pair_responder_topic")
        for problem, value in {
            "42 characters": token()[:-1],
            "44 characters": token() + "A",
            "plus sign": "+" + token()[1:],
            "padding": token()[:-1] + "=",
            "non-canonical": odd_last_bit(token()),
            "number": 43,
        }.items()
    },
    # Local network address.
    "lan public": (INVALID, lambda: endpoint(host="8.8.8.8")),
    "lan public IPv6": (INVALID, lambda: endpoint(host="2001:4860:4860::8888")),
    "lan unspecified": (INVALID, lambda: endpoint(host="0.0.0.0")),
    "lan unspecified IPv6": (INVALID, lambda: endpoint(host="::")),
    "lan multicast": (INVALID, lambda: endpoint(host="224.0.0.251")),
    "lan multicast IPv6": (INVALID, lambda: endpoint(host="ff02::fb")),
    "lan hostname": (INVALID, lambda: endpoint(host="desktop.local")),
    "lan zone id": (INVALID, lambda: endpoint(host="fe80::1%eth0")),
    "lan empty host": (INVALID, lambda: endpoint(host="")),
    "lan host number": (INVALID, lambda: endpoint(host=3232235796)),
    "lan port 0": (INVALID, lambda: endpoint(port=0)),
    "lan port 65536": (INVALID, lambda: endpoint(port=65536)),
    "lan port true": (INVALID, lambda: endpoint(port=True)),
    "lan port string": (INVALID, lambda: endpoint(port="47321")),
    "lan extra key": (INVALID, lambda: endpoint(scope="wifi")),
    "lan missing port": (INVALID, lambda: changed(lan_endpoint={"host": "192.168.1.20"})),
    "lan array": (INVALID, lambda: changed(lan_endpoint=["192.168.1.20", 47321])),
    # Expiry that isn't a whole number is malformed, not a clock problem.
    "expires_at string": (INVALID, lambda: changed(expires_at=str(NOW + 60))),
    "expires_at float": (INVALID, lambda: changed(expires_at=NOW + 60.0)),
    "expires_at true": (INVALID, lambda: changed(expires_at=True)),
    "expires_at null": (INVALID, lambda: changed(expires_at=None)),
    # Expired or too far ahead.
    "expires now": (EXPIRED, lambda: changed(expires_at=NOW)),
    "expired a second ago": (EXPIRED, lambda: changed(expires_at=NOW - 1)),
    "expired a day ago": (EXPIRED, lambda: changed(expires_at=NOW - 86_400)),
    "301 seconds ahead": (EXPIRED, lambda: changed(expires_at=NOW + 301)),
    "a year ahead": (EXPIRED, lambda: changed(expires_at=NOW + 31_536_000)),
}


@pytest.mark.parametrize(("code", "build"), list(REFUSALS.values()), ids=list(REFUSALS))
def test_each_changed_field_is_refused_with_its_code(code: str, build: Callable[[], str]):
    with pytest.raises(PairingError) as raised:
        parse_invitation(build(), NOW)
    assert str(raised.value) == code
    # The refusal names a fixed code, never the link or anything decoded from it.
    assert raised.value.__cause__ is None


@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"expires_at": NOW + 1},
        {"lan_endpoint": None},
        {"lan_endpoint": {"host": "127.0.0.1", "port": 1}},
        {"lan_endpoint": {"host": "10.0.0.2", "port": 65535}},
        {"lan_endpoint": {"host": "fd00::1", "port": 443}},
        {"relay": "https://relay.invalid:443"},
        {"responder_name": "x" * 80},
        {"responder_name": "Büro-Rechner 2"},
    ],
    ids=lambda fields: ",".join(fields) or "as created",
)
def test_a_valid_invitation_is_accepted(fields: dict[str, Any]):
    data = {**valid(), **fields}
    uri = link(data)
    raw, parsed = parse_invitation(uri, NOW)
    assert parsed == data
    assert encode(raw) == uri


def test_an_invitation_this_desktop_creates_parses_until_it_expires(tmp_path):
    registry = DeviceRegistry(tmp_path / "registry", MemorySecrets(), initialize=True)
    try:
        payload = Invitations(registry).create("Studio desktop", role="desktop")
        now = registry.clock()
        _, data = parse_invitation(payload["uri"], now)
        assert data["responder_id"] == registry.identity.device_id
        assert data["expires_at"] == payload["expires_at"]
        with pytest.raises(PairingError, match=f"^{EXPIRED}$"):
            parse_invitation(payload["uri"], payload["expires_at"])
        with pytest.raises(PairingError, match=f"^{EXPIRED}$"):
            parse_invitation(payload["uri"], payload["expires_at"] - 301)
    finally:
        registry.close()


def test_the_paired_devices_screen_explains_an_expired_invitation(tmp_path, monkeypatch):
    """The desktop used to say "Check identity, expiry and the unlocked OS credential store"."""
    from gofer.ui import server as server_module
    from tests.unit import test_ui_server as harness

    server = harness._fake_server(tmp_path / "data")

    class Devices:
        application = None

        def action(self, body):
            return parse_invitation(body["uri"], NOW)

    server.devices = Devices()
    monkeypatch.setattr(harness, "_fake_server", lambda *_args, **_kwargs: server)
    answers = {
        code: cast(
            dict[str, str],
            harness._request(
                tmp_path, "POST", "/api/devices", body={"action": "preview", "uri": uri}
            ).json(),
        )
        for code, uri in {
            EXPIRED: changed(expires_at=NOW),
            INVALID: changed(version=1),
        }.items()
    }
    assert answers[EXPIRED] == {
        "code": EXPIRED,
        "error": server_module.DEVICE_REFUSAL_MESSAGES[EXPIRED],
    }
    assert "automatic date and time" in answers[EXPIRED]["error"]
    assert answers[INVALID]["code"] == INVALID
    assert "credential store" in answers[INVALID]["error"]
