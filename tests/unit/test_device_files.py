"""Whole-file and local scope boundaries, without network or user files."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from gofer.devices import files as files_module
from gofer.devices.files import DeviceFiles
from gofer.devices.registry import DeviceRegistry, PairingError

# A limit far above the 10 MiB default, for the store's explicit ``limit`` argument.
LARGE_LIMIT = 2_000_000_000


class Secrets:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def get(self, key: str) -> str | None:
        return self.values.get(key)

    def put(self, key: str, value: str) -> None:
        self.values[key] = value


@pytest.fixture
def files(tmp_path):
    registry = DeviceRegistry(tmp_path / "state", Secrets(), initialize=True)
    yield DeviceFiles(registry)
    registry.close()


def offer(files: DeviceFiles, data: bytes) -> dict[str, Any]:
    return {
        "file_id": str(uuid4()),
        "name": "private.txt",
        "mime": "text/plain",
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "expires_at": int(files.registry.clock()) + 300,
    }


def chunk(value: dict[str, Any], data: bytes, offset: int = 0, eof: bool = True) -> dict[str, Any]:
    return {
        "file_id": value["file_id"],
        "offset": offset,
        "data": base64.urlsafe_b64encode(data).rstrip(b"=").decode(),
        "eof": eof,
    }


def test_whole_file_before_expose_and_encrypted_at_rest(files):
    value = offer(files, b"private content")
    with files.registry.transaction():
        files.offer("peer", "thread", value)
        files.receive("peer", "thread", chunk(value, b"private ", eof=False))
    with pytest.raises(PairingError, match="unavailable"):
        files.content("peer", "thread", value["file_id"])
    with files.registry.transaction():
        result = files.receive("peer", "thread", chunk(value, b"content", offset=8))
    assert result["state"] == "available"
    assert files.content("peer", "thread", value["file_id"])[1] == b"private content"
    stored = list(files.directory.iterdir())
    assert len(stored) == 1 and b"private" not in stored[0].read_bytes()
    assert stored[0].stat().st_mode & 0o777 == 0o600
    with pytest.raises(PairingError, match="unavailable"):
        files.content("other", "thread", value["file_id"])
    with pytest.raises(PairingError, match="unavailable"):
        files.content("peer", "other", value["file_id"])


def test_duplicate_chunk_and_conflict(files):
    value = offer(files, b"abcdef")
    with files.registry.transaction():
        files.offer("peer", "thread", value)
        files.receive("peer", "thread", chunk(value, b"abc", eof=False))
        assert (
            files.receive("peer", "thread", chunk(value, b"abc", eof=False))["received_size"] == 3
        )
    with pytest.raises(PairingError, match="conflict"), files.registry.transaction():
        files.receive("peer", "thread", chunk(value, b"xyz", eof=False))
    with pytest.raises(PairingError, match="offset"), files.registry.transaction():
        files.receive("peer", "thread", chunk(value, b"def", offset=4))


def test_small_chunks_never_multiply_storage(files):
    data = bytes(range(256)) * 80  # 20,480 bytes: one full record and one partial
    value = offer(files, data)
    with files.registry.transaction():
        files.offer("peer", "thread", value)
        for offset in range(len(data)):
            last = offset == len(data) - 1
            files.receive("peer", "thread", chunk(value, data[offset : offset + 1], offset, last))
        # Retransmissions are compared with what was committed.
        assert files.receive("peer", "thread", chunk(value, data[:3], eof=False))["state"] == (
            "available"
        )
    (stored,) = files.directory.iterdir()
    assert stored.stat().st_size == files_module.stored_size(len(data))
    assert files.content("peer", "thread", value["file_id"])[1] == data


def test_byte_quota_and_full_disk_refuse_offers(files, monkeypatch):
    monkeypatch.setattr(files_module, "MAX_TOTAL", 10)
    with files.registry.transaction():
        files.offer("peer", "thread", offer(files, b"123456"))
    with pytest.raises(PairingError, match="file_quota"), files.registry.transaction():
        files.offer("peer", "thread", offer(files, b"12345"))
    monkeypatch.setattr(files_module, "MAX_TOTAL", 10**12)
    monkeypatch.setattr(files, "_free", lambda: files_module.FREE_SPACE_MARGIN + 100)
    with pytest.raises(PairingError, match="file_disk_full"), files.registry.transaction():
        files.offer("peer", "thread", offer(files, b"x" * 100))
    with files.registry.transaction():
        files.offer("peer", "thread", offer(files, b"x" * 50))


def test_truncation_and_bad_digest_never_expose(files):
    value = offer(files, b"abcdef")
    with files.registry.transaction():
        files.offer("peer", "thread", value)
    with pytest.raises(PairingError, match="integrity"), files.registry.transaction():
        files.receive("peer", "thread", chunk(value, b"abc"))
    with pytest.raises(PairingError, match="integrity"), files.registry.transaction():
        files.receive("peer", "thread", chunk(value, b"123456"))
    with pytest.raises(PairingError, match="unavailable"):
        files.content("peer", "thread", value["file_id"])


def test_scope_snapshot_rejects_parent_and_leaf_symlinks(files, tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("outside")
    (root / "link").symlink_to(outside)
    (root / "parent").symlink_to(tmp_path, target_is_directory=True)
    for path in (outside, root / "link", root / "parent" / "outside.txt"):
        with pytest.raises(PairingError, match="scoped"), files.registry.transaction():
            files.snapshot("peer", "thread", root, path)
    good = root / "inside.txt"
    good.write_text("inside")
    with files.registry.transaction():
        value = files.snapshot("peer", "thread", root, good)
    good.write_text("changed")
    assert files.content("peer", "thread", value["file_id"])[1] == b"inside"


def test_expiry_and_cancel_remove_protected_content(files):
    value = offer(files, b"abc")
    with files.registry.transaction():
        files.offer("peer", "thread", value)
        files.receive("peer", "thread", chunk(value, b"abc"))
        files.cancel("peer", "thread", value["file_id"])
    with pytest.raises(PairingError, match="unavailable"):
        files.content("peer", "thread", value["file_id"])


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="requires POSIX named pipes")
def test_snapshot_rejects_fifo_without_waiting_for_writer(tmp_path):
    os.mkfifo(tmp_path / "pipe")
    # Isolate the open so a regression times out instead of hanging the test suite.
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from pathlib import Path\n"
            "import sys\n"
            "from gofer.devices.files import DeviceFiles\n"
            "from gofer.devices.registry import PairingError\n"
            "root = Path(sys.argv[1])\n"
            "try:\n"
            "    object.__new__(DeviceFiles).snapshot('peer', 'thread', root, root / 'pipe')\n"
            "except PairingError as exc:\n"
            "    assert str(exc) == 'scoped_file_unavailable'\n"
            "else:\n"
            "    raise AssertionError('FIFO was accepted')\n",
            str(tmp_path),
        ],
        env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[2] / "src")},
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def sized(files: DeviceFiles, size: int) -> dict[str, Any]:
    return {**offer(files, b""), "size": size, "sha256": "0" * 64}


@pytest.mark.parametrize(
    ("limit", "size", "accepted"),
    [
        (files_module.MAX_FILE, files_module.MAX_FILE, True),
        (files_module.MAX_FILE, files_module.MAX_FILE + 1, False),
        (64 * 1024 * 1024, 64 * 1024 * 1024 - 1, True),
        (64 * 1024 * 1024, 64 * 1024 * 1024 + 1, False),
        (LARGE_LIMIT, LARGE_LIMIT - 1, True),
        (LARGE_LIMIT, LARGE_LIMIT, True),
        (LARGE_LIMIT, LARGE_LIMIT + 1, False),
    ],
)
def test_offer_size_boundaries(files, monkeypatch, limit, size, accepted):
    monkeypatch.setattr(files, "_free", lambda: 10**13)
    value = sized(files, size)
    if accepted:
        with files.registry.transaction():
            files.offer("peer", "thread", value, limit=limit)
    else:
        with pytest.raises(PairingError, match="bounds"), files.registry.transaction():
            files.offer("peer", "thread", value, limit=limit)


def test_legacy_limit_applies_without_an_explicit_one(files, monkeypatch):
    monkeypatch.setattr(files, "_free", lambda: 10**13)
    with pytest.raises(PairingError, match="bounds"), files.registry.transaction():
        files.offer("peer", "thread", sized(files, files_module.MAX_FILE + 1))


def test_snapshot_size_boundaries_use_sparse_files(files, tmp_path, monkeypatch):
    monkeypatch.setattr(files, "_free", lambda: 10**13)
    root = tmp_path / "project"
    root.mkdir()
    for name, size in (
        ("over-legacy", files_module.MAX_FILE + 1),
        ("over-max", LARGE_LIMIT + 1),
    ):
        with open(root / name, "wb") as handle:
            handle.truncate(size)
    with pytest.raises(PairingError, match="scoped"), files.registry.transaction():
        files.snapshot("peer", "thread", root, root / "over-legacy")
    with pytest.raises(PairingError, match="scoped"), files.registry.transaction():
        files.snapshot("peer", "thread", root, root / "over-max", limit=LARGE_LIMIT)
    assert list(files.directory.iterdir()) == []
    with files.registry.transaction():
        value = files.snapshot("peer", "thread", root, root / "over-legacy", limit=LARGE_LIMIT)
    assert value["size"] == files_module.MAX_FILE + 1
    assert value["sha256"] == hashlib.sha256(bytes(files_module.MAX_FILE + 1)).hexdigest()


def test_large_snapshot_and_chunks_keep_memory_bounded(files, tmp_path, monkeypatch):
    import tracemalloc

    monkeypatch.setattr(files, "_free", lambda: 10**13)
    root = tmp_path / "project"
    root.mkdir()
    size = 64 * 1024 * 1024 + 1
    pattern = os.urandom(files_module.CHUNK)
    digest = hashlib.sha256()
    with open(root / "big.bin", "wb") as handle:
        for _ in range(size // len(pattern)):
            handle.write(pattern)
            digest.update(pattern)
        handle.write(b"!")
        digest.update(b"!")
    tracemalloc.start()
    with files.registry.transaction():
        value = files.snapshot("peer", "thread", root, root / "big.bin", limit=LARGE_LIMIT)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.reset_peak()
    assert value["sha256"] == digest.hexdigest()
    _, last = files.chunk("peer", "thread", value["file_id"], size - 1)
    assert last == b"!"
    _, middle = files.chunk("peer", "thread", value["file_id"], 1000 * files_module.CHUNK)
    assert middle == pattern
    _, chunk_peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert peak < 2 * 1024 * 1024 and chunk_peak < 1024 * 1024
    with pytest.raises(PairingError, match="too_large"):
        files.content("peer", "thread", value["file_id"])


def test_migrates_files_stored_as_blobs_or_chunk_rows(tmp_path):
    registry = DeviceRegistry(tmp_path / "state", Secrets(), initialize=True)
    try:
        files = DeviceFiles(registry)
        done, partial = offer(files, b"finished file"), offer(files, b"abcdefgh")
        db = registry.db
        with registry.transaction():
            for value, state, received, blob in (
                (done, "available", 13, files._seal("peer", done["file_id"], b"finished file")),
                (partial, "receiving", 6, None),
            ):
                raw = json.dumps(value, sort_keys=True).encode()
                db.execute(
                    "INSERT INTO device_files VALUES (?,?,?,?,?,?,?,?,?,0)",
                    (
                        "peer",
                        value["file_id"],
                        "thread",
                        files._seal("peer", value["file_id"], raw),
                        value["size"],
                        value["expires_at"],
                        state,
                        received,
                        blob,
                    ),
                )
            for offset, piece in ((0, b"abc"), (3, b"def")):
                db.execute(
                    "INSERT INTO device_file_chunks VALUES (?,?,?,?)",
                    (
                        "peer",
                        partial["file_id"],
                        offset,
                        files._seal("peer", partial["file_id"], piece),
                    ),
                )
        migrated = DeviceFiles(registry)
        assert migrated.content("peer", "thread", done["file_id"])[1] == b"finished file"
        assert db.execute("SELECT COUNT(*) FROM device_file_chunks").fetchone()[0] == 0
        assert (
            db.execute("SELECT COUNT(*) FROM device_files WHERE data IS NOT NULL").fetchone()[0]
            == 0
        )
        with registry.transaction():
            status = migrated.receive("peer", "thread", chunk(partial, b"gh", offset=6))
        assert status["state"] == "available"
        assert migrated.content("peer", "thread", partial["file_id"])[1] == b"abcdefgh"
    finally:
        registry.close()


def test_removed_rows_lose_their_record_files(files):
    value = offer(files, b"abc")
    with files.registry.transaction():
        files.offer("peer", "thread", value)
        files.receive("peer", "thread", chunk(value, b"abc"))
        files.registry.db.execute("DELETE FROM device_files")
        files._expire()
    assert list(files.directory.iterdir()) == []


def test_rolled_back_chunk_does_not_break_the_retry(files):
    value = offer(files, b"abcdef")
    with files.registry.transaction():
        files.offer("peer", "thread", value)
        files.receive("peer", "thread", chunk(value, b"ab", eof=False))
    with pytest.raises(RuntimeError), files.registry.transaction():
        files.receive("peer", "thread", chunk(value, b"cd", offset=2, eof=False))
        raise RuntimeError("a later step of the same event failed")
    with files.registry.transaction():
        assert files.receive("peer", "thread", chunk(value, b"ab", eof=False))["received_size"] == 2
        files.receive("peer", "thread", chunk(value, b"cd", offset=2, eof=False))
        status = files.receive("peer", "thread", chunk(value, b"ef", offset=4))
    assert status["state"] == "available"
    assert files.content("peer", "thread", value["file_id"])[1] == b"abcdef"


# Refusals ------------------------------------------------------------------------


def stored(files: DeviceFiles, data: bytes, thread: str = "thread") -> dict[str, Any]:
    """A complete file received from ``peer`` on ``thread``."""
    value = offer(files, data)
    with files.registry.transaction():
        files.offer("peer", thread, value)
        files.receive("peer", thread, chunk(value, data))
    return value


def assert_save_refused(files: DeviceFiles, value: dict[str, Any], tmp_path, code: str) -> None:
    destination = tmp_path / f"saved-{value['file_id']}.txt"
    with pytest.raises(PairingError, match=f"^{code}$"):
        files.save("peer", "thread", value["file_id"], destination, limit=LARGE_LIMIT)
    assert not destination.exists()


def test_a_tampered_record_is_refused_and_save_leaves_no_file(files, tmp_path):
    value = stored(files, b"private content")
    record = files._path("peer", value["file_id"])
    sealed = bytearray(record.read_bytes())
    sealed[files_module._NONCE + 3] ^= 0x01
    record.write_bytes(bytes(sealed))
    with pytest.raises(PairingError, match="^file_integrity$"):
        files.content("peer", "thread", value["file_id"])
    assert_save_refused(files, value, tmp_path, "file_integrity")


def test_a_record_copied_from_another_file_is_refused(files, tmp_path):
    first = stored(files, b"first content")
    second = stored(files, b"other content")
    files._path("peer", second["file_id"]).write_bytes(
        files._path("peer", first["file_id"]).read_bytes()
    )
    # The record decrypts only under its own peer, file ID and index.
    with pytest.raises(PairingError, match="^file_integrity$"):
        files.content("peer", "thread", second["file_id"])
    assert_save_refused(files, second, tmp_path, "file_integrity")
    assert files.content("peer", "thread", first["file_id"])[1] == b"first content"


def test_records_that_do_not_match_the_offer_digest_are_refused(files, tmp_path):
    value = stored(files, b"private content")
    changed = json.dumps({**value, "sha256": "0" * 64}, sort_keys=True).encode()
    with files.registry.transaction():
        files.registry.db.execute(
            "UPDATE device_files SET offer=? WHERE peer=? AND id=?",
            (files._seal("peer", value["file_id"], changed), "peer", value["file_id"]),
        )
    with pytest.raises(PairingError, match="^file_integrity$"):
        files.content("peer", "thread", value["file_id"])
    assert_save_refused(files, value, tmp_path, "file_integrity")


def test_a_chunk_for_an_unknown_file_is_refused(files):
    value = offer(files, b"abc")
    with pytest.raises(PairingError, match="^file_unavailable$"), files.registry.transaction():
        files.receive("peer", "thread", chunk(value, b"abc"))
    with files.registry.transaction():
        files.offer("peer", "thread", value)
    with pytest.raises(PairingError, match="^file_unavailable$"), files.registry.transaction():
        files.receive("peer", "other", chunk(value, b"abc"))


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("YWI=", id="padded"),
        pytest.param("+/8", id="standard-alphabet"),
        pytest.param("!!!!", id="not-base64"),
        pytest.param("YWJ", id="non-canonical"),
        pytest.param(
            base64.urlsafe_b64encode(bytes(files_module.CHUNK + 1)).rstrip(b"=").decode(),
            id="over-one-chunk",
        ),
    ],
)
def test_badly_encoded_chunks_are_refused(files, text):
    value = offer(files, bytes(files_module.CHUNK + 1))
    with files.registry.transaction():
        files.offer("peer", "thread", value)
    with pytest.raises(PairingError, match="^file_chunk_encoding$"), files.registry.transaction():
        files.receive("peer", "thread", {**chunk(value, b""), "data": text, "eof": False})
    assert files.registry.db.execute("SELECT received FROM device_files").fetchone()[0] == 0


def test_the_url_safe_form_of_those_chunks_is_accepted(files):
    # The same bytes as the refused standard-alphabet and padded chunks above.
    value = offer(files, b"\xfb\xffab")
    with files.registry.transaction():
        files.offer("peer", "thread", value)
        files.receive("peer", "thread", {**chunk(value, b""), "data": "-_8", "eof": False})
        status = files.receive("peer", "thread", {**chunk(value, b"", 2), "data": "YWI"})
    assert status["state"] == "available"


def test_a_retransmission_past_the_committed_bytes_is_refused(files):
    value = offer(files, b"abcdef")
    with files.registry.transaction():
        files.offer("peer", "thread", value)
        files.receive("peer", "thread", chunk(value, b"abc", eof=False))
    with pytest.raises(PairingError, match="^file_chunk_conflict$"), files.registry.transaction():
        files.receive("peer", "thread", chunk(value, b"abcd", eof=False))
    with files.registry.transaction():
        files.receive("peer", "thread", chunk(value, b"def", offset=3))
    with pytest.raises(PairingError, match="^file_chunk_conflict$"), files.registry.transaction():
        files.receive("peer", "thread", chunk(value, b"efg", offset=4))
    assert files.content("peer", "thread", value["file_id"])[1] == b"abcdef"


def test_a_retransmission_into_a_record_not_yet_written_is_a_conflict(files):
    data = bytes(range(256)) * (2 * files_module.CHUNK // 256)
    value = offer(files, data)
    first = files_module.CHUNK
    with files.registry.transaction():
        files.offer("peer", "thread", value)
        files.receive("peer", "thread", chunk(value, data[:first], eof=False))
    # Matching committed bytes, then one byte of the second record, which has no record yet.
    with pytest.raises(PairingError, match="^file_chunk_conflict$"), files.registry.transaction():
        files.receive("peer", "thread", chunk(value, data[first - 1 : first + 1], first - 1, False))
    with files.registry.transaction():
        files.receive("peer", "thread", chunk(value, data[first:], offset=first))
    assert files.content("peer", "thread", value["file_id"])[1] == data


def test_a_repeated_offer_is_accepted_and_a_changed_one_is_refused(files):
    value = offer(files, b"abcdef")
    with files.registry.transaction():
        files.offer("peer", "thread", value)
    with files.registry.transaction():
        files.offer("peer", "thread", dict(value))
    for peer_thread, changed in (
        ("thread", {**value, "size": 7}),
        ("thread", {**value, "name": "renamed.txt"}),
        ("other", value),
    ):
        with (
            pytest.raises(PairingError, match="^file_offer_conflict$"),
            files.registry.transaction(),
        ):
            files.offer("peer", peer_thread, changed)
    rows = files.registry.db.execute("SELECT thread,size FROM device_files").fetchall()
    assert [tuple(row) for row in rows] == [("thread", 6)]


def test_chunk_offsets_outside_the_file_are_refused(files):
    value = stored(files, b"abcdef")
    for offset in (-1, 7):
        with pytest.raises(PairingError, match="^file_chunk_offset$"):
            files.chunk("peer", "thread", value["file_id"], offset)
    assert files.chunk("peer", "thread", value["file_id"], 6)[1] == b""
    assert files.chunk("peer", "thread", value["file_id"], 4)[1] == b"ef"


def test_content_and_save_above_their_limit_are_refused(files, tmp_path):
    value = stored(files, b"abcdef")
    with pytest.raises(PairingError, match="^file_too_large$"):
        files.content("peer", "thread", value["file_id"], limit=5)
    destination = tmp_path / "saved.txt"
    with pytest.raises(PairingError, match="^file_too_large$"):
        files.save("peer", "thread", value["file_id"], destination, limit=5)
    assert not destination.exists()
    assert files.content("peer", "thread", value["file_id"], limit=6)[1] == b"abcdef"
    files.save("peer", "thread", value["file_id"], destination, limit=6)
    assert destination.read_bytes() == b"abcdef"


@pytest.fixture
def scope(tmp_path: Path) -> Path:
    root = (tmp_path / "project").resolve()
    (root / "sub").mkdir(parents=True)
    (root / "inside.txt").write_bytes(b"0123456789")
    return root


def test_snapshot_refuses_paths_outside_one_file_in_scope(files, scope):
    for path in (scope, scope / "sub" / ".." / "inside.txt", scope / "sub"):
        with pytest.raises(PairingError, match="^scoped_file_unavailable$"):
            with files.registry.transaction():
                files.snapshot("peer", "thread", scope, path)
    assert list(files.directory.iterdir()) == []
    assert files.registry.db.execute("SELECT COUNT(*) FROM device_files").fetchone()[0] == 0


def test_snapshot_refuses_a_root_that_is_not_the_expected_one(files, scope):
    info = scope.stat()
    for identity in ([info.st_dev, info.st_ino + 1], [info.st_dev + 1, info.st_ino]):
        with pytest.raises(PairingError, match="^scoped_file_unavailable$"):
            with files.registry.transaction():
                files.snapshot("peer", "thread", scope, scope / "inside.txt", identity)
    assert list(files.directory.iterdir()) == []
    with files.registry.transaction():
        value = files.snapshot(
            "peer", "thread", scope, scope / "inside.txt", [info.st_dev, info.st_ino]
        )
    assert files.content("peer", "thread", value["file_id"])[1] == b"0123456789"


def change_while_copied(monkeypatch, change) -> list[int]:
    """Run ``change`` once, just before the module's first read of the source.

    Returns the list that collects the length of every read.
    """
    read = files_module.os.read
    lengths: list[int] = []

    def reading(fd: int, length: int) -> bytes:
        if not lengths:
            change()
        piece: bytes = read(fd, length)
        lengths.append(len(piece))
        return piece

    monkeypatch.setattr(files_module.os, "read", reading)
    return lengths


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(lambda path: path.write_bytes(b"0123456789+more"), id="grows"),
        pytest.param(lambda path: os.truncate(path, 4), id="shrinks"),
    ],
)
def test_snapshot_of_a_source_changed_while_copied_is_refused(files, scope, monkeypatch, change):
    source = scope / "inside.txt"
    change_while_copied(monkeypatch, lambda: change(source))
    with pytest.raises(PairingError, match="^scoped_file_unavailable$"):
        with files.registry.transaction():
            files.snapshot("peer", "thread", scope, source)
    monkeypatch.undo()
    assert list(files.directory.iterdir()) == []
    assert files.registry.db.execute("SELECT COUNT(*) FROM device_files").fetchone()[0] == 0


def test_snapshot_stops_copying_once_the_source_passes_its_size(files, scope, monkeypatch):
    source = scope / "inside.txt"
    lengths = change_while_copied(
        monkeypatch, lambda: source.write_bytes(bytes(4 * files_module.CHUNK))
    )
    with pytest.raises(PairingError, match="^scoped_file_unavailable$"):
        with files.registry.transaction():
            files.snapshot("peer", "thread", scope, source)
    monkeypatch.undo()
    # The first record already holds more than the 10 bytes the file had when opened.
    assert sum(lengths) == files_module.CHUNK
    assert list(files.directory.iterdir()) == []


def test_snapshot_interrupted_while_copied_removes_its_record_file(files, scope, monkeypatch):
    def interrupt() -> None:
        raise RuntimeError("interrupted")

    change_while_copied(monkeypatch, interrupt)
    with pytest.raises(RuntimeError, match="interrupted"), files.registry.transaction():
        files.snapshot("peer", "thread", scope, scope / "inside.txt")
    monkeypatch.undo()
    assert list(files.directory.iterdir()) == []
