"""The shared test stand-ins in tests/helpers and conftest behave like the copies they replaced."""

from __future__ import annotations

import socket
from pathlib import Path

from tests.helpers.sandbox_probes import bubblewrap_starts
from tests.helpers.stand_ins import MemorySecrets, free_port


def test_shared_stand_ins_behave_like_the_copies_they_replace(
    data_dir: Path, tmp_path: Path
) -> None:
    store = MemorySecrets()
    assert store.get("device-key") is None
    store.put("device-key", "secret")
    assert store.get("device-key") == "secret"
    assert store.values == {"device-key": "secret"}
    store.delete("device-key")
    store.delete("never-saved")
    assert store.get("device-key") is None

    port = free_port()
    assert 0 < port < 65536
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", port))

    assert data_dir == tmp_path / "data"
    assert data_dir.is_dir()
    assert list(data_dir.iterdir()) == []

    assert isinstance(bubblewrap_starts(), bool)
