"""Copilot's sign-in for write-limited turns, which can't reach the keychain themselves."""

from __future__ import annotations

import json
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
