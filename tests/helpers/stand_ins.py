"""Small stand-ins that many test files share: a secret store and a free loopback port."""

from __future__ import annotations

import socket


class MemorySecrets:
    """A secret store kept in a dict, in place of the system keychain."""

    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def get(self, account: str) -> str | None:
        return self.values.get(account)

    def put(self, account: str, value: str) -> None:
        self.values[account] = value

    def delete(self, account: str) -> None:
        self.values.pop(account, None)


def free_port() -> int:
    """A TCP port on 127.0.0.1 that nothing listens on when this returns."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])
