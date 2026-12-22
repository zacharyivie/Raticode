"""Copilot's sign-in for write-limited turns, which can't reach the keychain themselves."""

from __future__ import annotations

import contextlib
import json
import os
import sys
import threading
import types
from pathlib import Path

import pytest

from gofer.core import keychain_sign_ins
from gofer.core.keychain_sign_ins import SignInMissing, copilot_environment, copilot_token

ACCOUNT = "https://github.com:octocat"


def write_config(home: Path, body: dict[str, object]) -> None:
    folder = home / ".copilot"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "config.json").write_text(
        "// User settings belong in settings.json.\n"
        "// This file is managed automatically.\n" + json.dumps(body) + "\n",
        encoding="utf-8",
    )


def signed_in(home: Path, **extra: object) -> None:
    user = {"host": "https://github.com", "login": "octocat"}
    write_config(home, {"lastLoggedInUser": user, "loggedInUsers": [user], **extra})


def keychain(entries: dict[tuple[str, str], str]) -> keychain_sign_ins.SecretLookup:
    asked: list[tuple[str, str]] = []

    def lookup(service: str, username: str) -> str | None:
        asked.append((service, username))
        return entries.get((service, username))

    lookup.asked = asked  # type: ignore[attr-defined]
    return lookup


def test_the_token_comes_from_the_copilot_cli_keychain_entry(tmp_path: Path) -> None:
    signed_in(tmp_path)
    lookup = keychain({("copilot-cli", ACCOUNT + ":github"): "gho_new\n"})
    assert copilot_token(tmp_path, lookup) == "gho_new"
    # An older Copilot named the entry without the ":github" ending.
    lookup = keychain({("copilot-cli", ACCOUNT): "gho_old"})
    assert copilot_token(tmp_path, lookup) == "gho_old"
    assert lookup.asked == [("copilot-cli", ACCOUNT + ":github"), ("copilot-cli", ACCOUNT)]  # type: ignore[attr-defined]


def test_the_plain_text_copy_is_used_without_asking_the_keychain(tmp_path: Path) -> None:
    """Where the keychain was unusable, Copilot offered to keep the token in config.json."""
    signed_in(tmp_path, copilot_tokens={ACCOUNT: "gho_plain", "https://github.com:other": "x"})
    lookup = keychain({})
    assert copilot_token(tmp_path, lookup) == "gho_plain"
    assert lookup.asked == []  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    "config",
    [
        None,
        {},
        {"loggedInUsers": []},
        {"lastLoggedInUser": {"host": "https://github.com"}},
    ],
    ids=["no-config", "empty", "nobody", "no-login"],
)
def test_no_signed_in_user_means_no_token(tmp_path: Path, config: dict[str, object] | None) -> None:
    if config is not None:
        write_config(tmp_path, config)
    lookup = keychain({("copilot-cli", ACCOUNT + ":github"): "gho_new"})
    assert copilot_token(tmp_path, lookup) is None


def test_an_unusable_entry_is_no_token(tmp_path: Path) -> None:
    signed_in(tmp_path)
    for value in ("", "two words", "x" * 5000):
        assert copilot_token(tmp_path, keychain({("copilot-cli", ACCOUNT): value})) is None


def test_the_turn_gets_copilot_github_token_or_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    signed_in(tmp_path)
    lookup = keychain({("copilot-cli", ACCOUNT + ":github"): "gho_new"})
    assert copilot_environment({}, tmp_path, lookup) == {"COPILOT_GITHUB_TOKEN": "gho_new"}
    with pytest.raises(SignInMissing, match="Copilot sign-in") as raised:
        copilot_environment({}, tmp_path, keychain({}))
    assert "copilot login" in str(raised.value)
    # A token variable Copilot reads first already reaches the turn: nothing to add.
    for name in keychain_sign_ins.COPILOT_TOKEN_ENVS:
        assert copilot_environment({name: "set"}, tmp_path, keychain({})) == {}


def test_the_keychain_is_never_asked_off_linux(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(keychain_sign_ins.sys, "platform", "darwin")
    assert keychain_sign_ins.secret_service_lookup("copilot-cli", ACCOUNT) is None


def test_a_cursor_sign_in_in_the_keyring_is_missing_without_an_api_key(tmp_path: Path) -> None:
    """cursor-agent 2026.11 leaves only {"storedIn": "os-secret-store"} in auth.json, in
    XDG_CONFIG_HOME/cursor when that is set, else ~/.config/cursor."""
    home, config = tmp_path / "home", tmp_path / "config"
    keyring = json.dumps({"storedIn": "os-secret-store"})
    for folder in (home / ".config" / "cursor", config / "cursor"):
        folder.mkdir(parents=True)
    (config / "cursor" / "auth.json").write_text(keyring, encoding="utf-8")
    missing = keychain_sign_ins.cursor_sign_in_missing
    assert missing({"XDG_CONFIG_HOME": str(config)}, home)
    assert not missing({"XDG_CONFIG_HOME": str(config), "CURSOR_API_KEY": "key"}, home)
    # The home folder's file when no variable moves it: a sign-in kept in the file, or
    # none Raticode can read, is cursor-agent's to judge.
    assert not missing({}, home)
    (home / ".config" / "cursor" / "auth.json").write_text(
        json.dumps({"accessToken": "t", "refreshToken": "r"}), encoding="utf-8"
    )
    assert not missing({}, home)
    (home / ".config" / "cursor" / "auth.json").write_text(keyring, encoding="utf-8")
    assert missing({"XDG_CONFIG_HOME": "relative"}, home)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs FIFOs")
def test_a_cursor_auth_file_a_turn_made_a_fifo_or_link_is_never_waited_on_or_followed(
    tmp_path: Path,
) -> None:
    """A write-limited Cursor turn can write ~/.config/cursor. Before, a FIFO planted as
    auth.json made the next Cursor turn's sign-in check wait forever."""
    home = tmp_path / "home"
    folder = home / ".config" / "cursor"
    folder.mkdir(parents=True)
    os.mkfifo(folder / "auth.json")
    result: list[bool] = []
    thread = threading.Thread(
        target=lambda: result.append(keychain_sign_ins.cursor_sign_in_missing({}, home)),
        daemon=True,
    )
    thread.start()
    thread.join(5)
    waiting = thread.is_alive()
    with contextlib.suppress(OSError):
        os.close(os.open(folder / "auth.json", os.O_WRONLY | os.O_NONBLOCK))
    thread.join(5)
    assert not waiting, "the Cursor sign-in check waited on a FIFO"
    assert result == [False]
    # A link to a keyring-style file elsewhere isn't followed either.
    (folder / "auth.json").unlink()
    elsewhere = tmp_path / "elsewhere.json"
    elsewhere.write_text(json.dumps({"storedIn": "os-secret-store"}), encoding="utf-8")
    (folder / "auth.json").symlink_to(elsewhere)
    assert not keychain_sign_ins.cursor_sign_in_missing({}, home)


class FakeItem:
    def __init__(self, secret: object, *, locked: bool = False) -> None:
        self.secret = secret
        self.locked = locked
        self.unlocked = False

    def is_locked(self) -> bool:
        return self.locked

    def get_secret(self) -> object:
        if self.locked:
            raise AssertionError("a locked item's secret was read")
        return self.secret

    def unlock(self) -> None:
        self.unlocked = True


class FakeConnection:
    def __init__(self) -> None:
        self.closed = 0

    def close(self) -> None:
        self.closed += 1


class FakeSecretStorage(types.ModuleType):
    """A stand-in for the secretstorage package: records what the lookup asks for."""

    def __init__(self, items: list[FakeItem], *, bus_error: Exception | None = None) -> None:
        super().__init__("secretstorage")
        self.items = items
        self.bus_error = bus_error
        self.connections: list[FakeConnection] = []
        self.searches: list[tuple[FakeConnection, dict[str, str]]] = []

    def dbus_init(self) -> FakeConnection:
        if self.bus_error is not None:
            raise self.bus_error
        connection = FakeConnection()
        self.connections.append(connection)
        return connection

    def search_items(
        self, connection: FakeConnection, attributes: dict[str, str]
    ) -> list[FakeItem]:
        self.searches.append((connection, dict(attributes)))
        return list(self.items)


def fake_keychain(
    monkeypatch: pytest.MonkeyPatch, items: list[FakeItem], **kwargs: Exception
) -> FakeSecretStorage:
    module = FakeSecretStorage(items, **kwargs)
    monkeypatch.setitem(sys.modules, "secretstorage", module)
    monkeypatch.setattr(keychain_sign_ins.sys, "platform", "linux")
    return module


def test_the_keychain_is_searched_by_exactly_service_and_username(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    keyring = fake_keychain(monkeypatch, [FakeItem(b"gho_secret")])
    assert keychain_sign_ins.secret_service_lookup("copilot-cli", ACCOUNT) == "gho_secret"
    [connection] = keyring.connections
    assert keyring.searches == [(connection, {"service": "copilot-cli", "username": ACCOUNT})]
    assert connection.closed == 1


def test_a_locked_item_is_skipped_and_never_unlocked(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unlocking would open a password prompt in front of a user who isn't there."""
    locked, unlocked, later = FakeItem(b"hidden", locked=True), FakeItem(b"open"), FakeItem(b"no")
    keyring = fake_keychain(monkeypatch, [locked, unlocked, later])
    assert keychain_sign_ins.secret_service_lookup("copilot-cli", ACCOUNT) == "open"
    assert not locked.unlocked
    assert not unlocked.unlocked and not later.unlocked
    assert [c.closed for c in keyring.connections] == [1]


def test_only_locked_items_give_no_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    items = [FakeItem(b"a", locked=True), FakeItem("b", locked=True)]
    keyring = fake_keychain(monkeypatch, items)
    assert keychain_sign_ins.secret_service_lookup("copilot-cli", ACCOUNT) is None
    assert not any(item.unlocked for item in items)
    assert [c.closed for c in keyring.connections] == [1]


def test_no_matching_item_gives_no_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    keyring = fake_keychain(monkeypatch, [])
    assert keychain_sign_ins.secret_service_lookup("copilot-cli", ACCOUNT) is None
    assert [c.closed for c in keyring.connections] == [1]


def test_a_text_secret_is_returned_as_is(monkeypatch: pytest.MonkeyPatch) -> None:
    keyring = fake_keychain(monkeypatch, [FakeItem("gho_text\n")])
    assert keychain_sign_ins.secret_service_lookup("copilot-cli", ACCOUNT) == "gho_text\n"
    assert [c.closed for c in keyring.connections] == [1]


def test_a_utf8_secret_is_decoded(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_keychain(monkeypatch, [FakeItem("clé".encode())])
    assert keychain_sign_ins.secret_service_lookup("copilot-cli", ACCOUNT) == "clé"


def test_undecodable_bytes_give_no_secret_and_close_the_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    keyring = fake_keychain(monkeypatch, [FakeItem(b"\xff\xfe\x80"), FakeItem(b"next")])
    assert keychain_sign_ins.secret_service_lookup("copilot-cli", ACCOUNT) is None
    assert [c.closed for c in keyring.connections] == [1]


def test_no_session_bus_gives_no_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    keyring = fake_keychain(monkeypatch, [FakeItem(b"x")], bus_error=RuntimeError("no bus"))
    assert keychain_sign_ins.secret_service_lookup("copilot-cli", ACCOUNT) is None
    assert keyring.searches == []


def test_each_lookup_closes_its_own_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    keyring = fake_keychain(monkeypatch, [FakeItem(b"gho_one")])
    for _ in range(3):
        assert keychain_sign_ins.secret_service_lookup("copilot-cli", ACCOUNT) == "gho_one"
    assert len(keyring.connections) == 3
    assert [c.closed for c in keyring.connections] == [1, 1, 1]
