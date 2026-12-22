"""This computer's pairing identity and the OS secret store that keeps it."""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from keyring.backends import SecretService
from keyring.errors import PasswordDeleteError

from gofer.devices.storage import Identity, OSSecretStore, StorageError


def _fields(identity: Identity) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(identity.encode())
    return data


def _self_signed(
    key: ec.EllipticCurvePrivateKey, hash_algorithm: hashes.HashAlgorithm
) -> tuple[bytes, bytes]:
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "device")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=1))
        .sign(key, hash_algorithm)
    )
    return (
        cert.public_bytes(serialization.Encoding.PEM),
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ),
    )


def _refused(value: str) -> None:
    with pytest.raises(StorageError, match="^protected_identity_invalid$"):
        Identity.decode(value)


def test_identity_round_trips():
    identity = Identity.create()
    decoded = Identity.decode(identity.encode())
    assert decoded == identity
    assert len(decoded.storage_key) == 32
    assert decoded.pin == identity.pin


def test_identity_repr_hides_key_material():
    identity = Identity.create()
    text = repr(identity)
    assert identity.device_id in text
    assert "PRIVATE KEY" not in text and "CERTIFICATE" not in text


def test_decode_refuses_certificate_of_another_key():
    data = _fields(Identity.create())
    data["certificate"] = _fields(Identity.create())["certificate"]
    _refused(json.dumps(data))


def test_decode_refuses_p384_key():
    key = ec.generate_private_key(ec.SECP384R1())
    certificate, private_key = _self_signed(key, hashes.SHA384())
    data = _fields(Identity.create())
    data["certificate"] = certificate.decode()
    data["private_key"] = private_key.decode()
    _refused(json.dumps(data))


@pytest.mark.parametrize("length", [0, 16, 24, 31, 33, 64])
def test_decode_refuses_storage_key_that_is_not_32_bytes(length):
    data = _fields(Identity.create())
    data["storage_key"] = base64.b64encode(b"\x01" * length).decode()
    _refused(json.dumps(data))


@pytest.mark.parametrize("storage_key", ["not base64!", "QUJ", "QUJDRA=", "QUJD\nRA=="])
def test_decode_refuses_bad_base64(storage_key):
    data = _fields(Identity.create())
    data["storage_key"] = storage_key
    _refused(json.dumps(data))


@pytest.mark.parametrize(
    "value",
    [
        "",
        "not json",
        "[]",
        "{}",
        json.dumps({"device_id": "x", "certificate": "x", "private_key": "x", "storage_key": ""}),
    ],
)
def test_decode_refuses_malformed_records(value):
    _refused(value)


class FakeBackend:
    """Stand-in for the OS keyring backend, keyed by (service, account)."""

    priority = 1

    def __init__(self) -> None:
        self.entries: dict[tuple[str, str], object] = {}

    def get_password(self, service: str, account: str) -> object:
        return self.entries.get((service, account))

    def set_password(self, service: str, account: str, value: str) -> None:
        self.entries[(service, account)] = value

    def delete_password(self, service: str, account: str) -> None:
        if (service, account) not in self.entries:
            raise PasswordDeleteError("missing")
        del self.entries[(service, account)]


def _store(backend: FakeBackend, service: str = "Raticode devices v2") -> OSSecretStore:
    store = object.__new__(OSSecretStore)
    store._service = service
    store._backend = backend
    return store


def _linux_backend(monkeypatch, backend_class) -> None:
    monkeypatch.setattr("gofer.devices.storage.sys.platform", "linux")
    monkeypatch.setattr(SecretService, "Keyring", backend_class)


def test_store_put_get_delete_round_trip():
    backend = FakeBackend()
    store = _store(backend)
    assert store.get("account") is None
    store.put("account", "secret")
    assert store.get("account") == "secret"
    assert backend.entries == {("Raticode devices v2", "account"): "secret"}
    store.delete("account")
    assert store.get("account") is None
    store.delete("account")  # already gone counts as removed


def test_store_get_refuses_bytes():
    backend = FakeBackend()
    backend.entries[("Raticode devices v2", "account")] = b"secret"
    with pytest.raises(StorageError, match="^protected_store_invalid$"):
        _store(backend).get("account")


def test_store_get_reports_locked_backend_without_detail():
    class Locked(FakeBackend):
        def get_password(self, service, account):
            raise RuntimeError("locked with sensitive detail")

    with pytest.raises(StorageError, match="^protected_store_locked_or_unavailable$") as raised:
        _store(Locked()).get("account")
    assert raised.value.__cause__ is None
    assert raised.value.__suppress_context__


def test_store_picks_os_backend_on_linux(monkeypatch):
    _linux_backend(monkeypatch, FakeBackend)
    store = OSSecretStore(service="Raticode test")
    store.put("account", "secret")
    assert store.get("account") == "secret"


def test_store_refuses_backend_with_priority_zero(monkeypatch):
    class Unavailable(FakeBackend):
        priority = 0

    _linux_backend(monkeypatch, Unavailable)
    with pytest.raises(StorageError, match="^protected_store_unavailable$"):
        OSSecretStore()


def test_store_reports_backend_that_fails_to_start(monkeypatch):
    class Broken(FakeBackend):
        def __init__(self) -> None:
            raise RuntimeError("dbus detail")

    _linux_backend(monkeypatch, Broken)
    with pytest.raises(StorageError, match="^protected_store_unavailable$"):
        OSSecretStore()


@pytest.mark.parametrize("platform", ["sunos5", "freebsd14", "emscripten"])
def test_store_refuses_unsupported_platform(monkeypatch, platform):
    monkeypatch.setattr("gofer.devices.storage.sys.platform", platform)
    with pytest.raises(StorageError, match="^protected_store_unsupported$"):
        OSSecretStore()


def test_store_put_that_does_not_read_back_fails():
    class Forgetful(FakeBackend):
        def set_password(self, service, account, value):
            pass

    with pytest.raises(StorageError, match="^protected_store_write_failed$"):
        _store(Forgetful()).put("account", "secret")


def test_store_put_that_reads_back_other_value_fails():
    class Mangling(FakeBackend):
        def set_password(self, service, account, value):
            super().set_password(service, account, value + "x")

    with pytest.raises(StorageError, match="^protected_store_write_failed$"):
        _store(Mangling()).put("account", "secret")


def test_store_put_that_raises_fails_without_detail():
    class Refusing(FakeBackend):
        def set_password(self, service, account, value):
            raise RuntimeError("locked with sensitive detail")

    with pytest.raises(StorageError, match="^protected_store_write_failed$") as raised:
        _store(Refusing()).put("account", "secret")
    assert raised.value.__cause__ is None


def test_store_delete_that_leaves_entry_fails():
    class Sticky(FakeBackend):
        def delete_password(self, service, account):
            pass

    backend = Sticky()
    backend.entries[("Raticode devices v2", "account")] = "secret"
    with pytest.raises(StorageError, match="^protected_store_write_failed$"):
        _store(backend).delete("account")


def test_store_delete_that_raises_fails():
    class Refusing(FakeBackend):
        def delete_password(self, service, account):
            raise RuntimeError("locked")

    backend = Refusing()
    backend.entries[("Raticode devices v2", "account")] = "secret"
    with pytest.raises(StorageError, match="^protected_store_write_failed$"):
        _store(backend).delete("account")
