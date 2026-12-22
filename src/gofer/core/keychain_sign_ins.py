"""Provider sign-ins kept in the system keychain, for turns that can't reach it.

A write-limited turn (``credential_mask.WriteLimit``) can't reach the session bus, so a
provider CLI that keeps its sign-in in the keychain can't read it there. Where the five
providers without a sandbox keep theirs on Linux:

- Cursor: ``auth.json`` in ``~/.config/cursor`` (``$XDG_CONFIG_HOME/cursor`` when set),
  a file in its state folder, until cursor-agent 2026.11 moved the sign-in into the
  keychain and left only ``{"storedIn": "os-secret-store"}`` there. Such a sign-in can't
  reach a write-limited turn; ``CURSOR_API_KEY`` can (``cursor_sign_in_missing``).
- OpenCode: ``~/.local/share/opencode/auth.json``, a file in its state folder.
- Grok: ``~/.grok/auth.json`` or a Raticode Grok account's folder.
- Copilot: the keychain, under the service ``copilot-cli``, unless the user chose the
  plain-text copy in ``~/.copilot/config.json``. Copilot reads ``COPILOT_GITHUB_TOKEN``
  before either, so Raticode reads the sign-in (``copilot_environment``) and gives that
  turn alone the token in that variable.
- Antigravity: the keychain (Secret Service). No variable takes a saved sign-in, so an
  unattended Antigravity turn can sign in only with an API key: ``GEMINI_API_KEY`` plus
  ``modelProvider: gemini`` in agy's settings, since Google's docs say the variable alone
  has no effect. ``ANTIGRAVITY_KEYRING`` spots its keyring failure. Raticode never reads,
  copies or forwards Antigravity's keyring sign-in (Google's terms forbid using it outside
  agy), so unlike Copilot there is no reader for it here.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

from gofer.utils.regular_files import read_regular

COPILOT_KEYCHAIN_SERVICE = "copilot-cli"
COPILOT_TOKEN_ENV = "COPILOT_GITHUB_TOKEN"
# Copilot reads these before its own sign-in, in this order.
COPILOT_TOKEN_ENVS = (COPILOT_TOKEN_ENV, "GH_TOKEN", "GITHUB_TOKEN")
# The keychain entry's name after "<host>:<login>": newer Copilot versions add ":github"
# for a GitHub sign-in; older ones add nothing.
_COPILOT_ACCOUNT_SUFFIXES = (":github", "")
# The plain-text copy's field, keyed by "<host>:<login>", in each spelling Copilot used.
_COPILOT_TOKEN_FIELDS = ("copilotTokens", "copilot_tokens")
_MAX_CONFIG_BYTES = 1024 * 1024
_MAX_TOKEN_CHARS = 4096

COPILOT_SIGN_IN_MISSING = (
    "Raticode found no Copilot sign-in to give this run: Copilot keeps it in the system "
    "keychain (service copilot-cli), which unattended runs can't reach, and the keychain "
    "has none, is locked, or can't be read. Sign in with `copilot login` while the "
    "keychain is unlocked, or set COPILOT_GITHUB_TOKEN for Raticode, then unblock the ticket."
)
ANTIGRAVITY_SIGN_IN_MISSING = (
    "Antigravity keeps its sign-in in the system keyring, which unattended runs can't "
    "reach. agy uses an API key only with both GEMINI_API_KEY and modelProvider set to "
    "gemini in ~/.gemini/antigravity-cli/settings.json, which moves your own agy to the key "
    "too. Do that or use another provider for unattended work, then unblock the ticket."
)
CURSOR_SIGN_IN_MISSING = (
    "Cursor keeps its sign-in in the system keyring, which unattended runs can't reach. "
    "Set CURSOR_API_KEY for Raticode with an API key from your Cursor dashboard, or use "
    "another provider for unattended work and reviews, then unblock the ticket."
)
CURSOR_API_KEY_ENV = "CURSOR_API_KEY"
# How Antigravity says it couldn't read its sign-in from the keyring. agy 1.5.25 says only
# "authentication failed or timed out" (its log has "Print mode: not authenticated").
ANTIGRAVITY_KEYRING = re.compile(
    r"keyring|keychain|secret[ -]?service|authentication failed|not (?:logged in|authenticated)",
    re.IGNORECASE,
)

SecretLookup = Callable[[str, str], str | None]


def cursor_sign_in_missing(env: Mapping[str, str], home: Path | None = None) -> bool:
    """Whether a write-limited Cursor turn has no sign-in it can reach.

    True when no CURSOR_API_KEY is set and cursor-agent's auth.json says the sign-in is
    in the keychain (``storedIn``). A plain-text sign-in, or none Raticode can read, is
    left to cursor-agent to judge.
    """
    if (env.get(CURSOR_API_KEY_ENV) or "").strip():
        return False
    config = env.get("XDG_CONFIG_HOME") or ""
    folder = Path(config) if os.path.isabs(config) else (home or Path.home()) / ".config"
    # A write-limited Cursor turn can write this folder, so the file may be a link or a
    # FIFO the turn planted: read_regular follows no link and never waits.
    raw = read_regular(folder / "cursor" / "auth.json", _MAX_CONFIG_BYTES)
    if raw is None:
        return False
    try:
        value = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return False
    return isinstance(value, dict) and value.get("storedIn") == "os-secret-store"


def secret_service_lookup(service: str, username: str) -> str | None:
    """An unlocked Secret Service item's secret with these attributes, or None.

    Never unlocks the keychain, so an unattended run never opens a password prompt. Only
    on Linux, the one system where write-limited turns run.
    """
    if not sys.platform.startswith("linux"):
        return None
    try:
        import secretstorage

        with contextlib.closing(secretstorage.dbus_init()) as connection:
            items = secretstorage.search_items(
                connection, {"service": service, "username": username}
            )
            for item in items:
                if item.is_locked():
                    continue
                secret = item.get_secret()
                return secret.decode("utf-8") if isinstance(secret, bytes) else str(secret)
    except Exception:  # noqa: BLE001 - no keychain, a locked one or a refused read
        return None
    return None


def _copilot_config(home: Path) -> dict[str, object]:
    """``~/.copilot/config.json``, whose first lines may be ``//`` comments."""
    path = home / ".copilot" / "config.json"
    try:
        with path.open("rb") as handle:
            raw = handle.read(_MAX_CONFIG_BYTES + 1)
    except OSError:
        return {}
    if len(raw) > _MAX_CONFIG_BYTES:
        return {}
    lines = raw.decode("utf-8", "replace").splitlines()
    text = "\n".join(line for line in lines if not line.lstrip().startswith("//"))
    try:
        value = json.loads(text)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _copilot_account(config: Mapping[str, object]) -> str | None:
    """``<host>:<login>`` of the user Copilot last signed in as."""
    user = config.get("lastLoggedInUser") or config.get("last_logged_in_user")
    if not isinstance(user, dict):
        users = config.get("loggedInUsers") or config.get("logged_in_users")
        user = users[0] if isinstance(users, list) and len(users) == 1 else None
    if not isinstance(user, dict):
        return None
    host, login = user.get("host"), user.get("login")
    if not isinstance(host, str) or not isinstance(login, str) or not host or not login:
        return None
    return f"{host}:{login}"


def _usable(token: object) -> str | None:
    if not isinstance(token, str):
        return None
    token = token.strip()
    if not token or len(token) > _MAX_TOKEN_CHARS or any(c.isspace() for c in token):
        return None
    return token


def copilot_token(home: Path | None = None, lookup: SecretLookup | None = None) -> str | None:
    """The OAuth token of Copilot's signed-in user, from its plain-text copy or keychain."""
    config = _copilot_config(home or Path.home())
    account = _copilot_account(config)
    if account is None:
        return None
    for field in _COPILOT_TOKEN_FIELDS:
        saved = config.get(field)
        if isinstance(saved, dict) and (token := _usable(saved.get(account))):
            return token
    lookup = lookup or secret_service_lookup
    for suffix in _COPILOT_ACCOUNT_SUFFIXES:
        if token := _usable(lookup(COPILOT_KEYCHAIN_SERVICE, account + suffix)):
            return token
    return None


class SignInMissing(ValueError):
    """A write-limited turn's provider has no sign-in it can reach."""


def copilot_environment(
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
    lookup: SecretLookup | None = None,
) -> dict[str, str]:
    """What a write-limited Copilot turn adds to its environment to sign in.

    Nothing when the turn already gets a token variable Copilot reads first; otherwise
    COPILOT_GITHUB_TOKEN with Copilot's own sign-in. ``SignInMissing`` when there's none.
    """
    env = os.environ if env is None else env
    if any(env.get(name) for name in COPILOT_TOKEN_ENVS):
        return {}
    token = copilot_token(home, lookup)
    if token is None:
        raise SignInMissing(COPILOT_SIGN_IN_MISSING)
    return {COPILOT_TOKEN_ENV: token}
