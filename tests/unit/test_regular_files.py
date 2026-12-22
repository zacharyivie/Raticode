"""Files read from folders a turn can write: never through a link, never waiting on a FIFO."""

from __future__ import annotations

import contextlib
import os
import threading
from collections.abc import Callable
from pathlib import Path

import pytest

from gofer.utils.regular_files import open_regular, read_regular


def _bounded(call: Callable[[], object], fifo: Path) -> list[object]:
    """Run ``call`` in a thread; fail if it is still waiting after 2 seconds.

    A waiting open is released by opening the FIFO's writing end, so no thread is left.
    """
    result: list[object] = []
    thread = threading.Thread(target=lambda: result.append(call()), daemon=True)
    thread.start()
    thread.join(2)
    waiting = thread.is_alive()
    with contextlib.suppress(OSError):
        os.close(os.open(fifo, os.O_WRONLY | os.O_NONBLOCK))
    thread.join(5)
    assert not waiting, "opening the FIFO waited for a writer"
    return result


def test_a_regular_file_is_read_and_opened(tmp_path: Path) -> None:
    path = tmp_path / "file.txt"
    path.write_bytes(b"hello")

    assert read_regular(path, 5) == b"hello"
    assert read_regular(str(path), 100) == b"hello"
    fd = open_regular(path)
    assert fd is not None
    try:
        assert os.read(fd, 10) == b"hello"
    finally:
        os.close(fd)


def test_an_oversized_file_is_refused_and_a_missing_one_is_none(tmp_path: Path) -> None:
    path = tmp_path / "big.bin"
    path.write_bytes(b"x" * 11)

    assert read_regular(path, 10) is None
    assert open_regular(path, limit=10) is None
    fd = open_regular(path, limit=11)
    assert fd is not None
    os.close(fd)
    assert read_regular(tmp_path / "missing", 10) is None


def test_a_file_that_grows_after_the_check_reads_one_byte_past_the_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """read_regular reads limit + 1 bytes, so a caller can tell the file is too large
    even when it grew between the size check and the read."""
    path = tmp_path / "grows.bin"
    path.write_bytes(b"x" * 4)
    real_fstat = os.fstat

    def fstat_then_grow(fd: int) -> os.stat_result:
        info = real_fstat(fd)
        path.write_bytes(b"x" * 20)
        return info

    monkeypatch.setattr(os, "fstat", fstat_then_grow)

    assert read_regular(path, 10) == b"x" * 11


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="needs links")
def test_a_link_is_never_followed(tmp_path: Path) -> None:
    secret = tmp_path / "secret"
    secret.write_bytes(b"PRIVATE KEY")
    link = tmp_path / "link"
    try:
        link.symlink_to(secret)
    except OSError:
        pytest.skip("this system can't make links")

    assert read_regular(link, 100) is None
    assert open_regular(link) is None


def test_a_folder_is_refused(tmp_path: Path) -> None:
    folder = tmp_path / "folder"
    folder.mkdir()

    assert read_regular(folder, 100) is None
    assert open_regular(folder) is None


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs FIFOs")
def test_a_fifo_is_refused_without_waiting_for_a_writer(tmp_path: Path) -> None:
    fifo = tmp_path / "pipe"
    os.mkfifo(fifo)

    assert _bounded(lambda: read_regular(fifo, 100), fifo) == [None]
    assert _bounded(lambda: open_regular(fifo), fifo) == [None]


@pytest.mark.skipif(
    os.open not in os.supports_dir_fd or not hasattr(os, "mkfifo"),
    reason="needs dir_fd and FIFOs",
)
def test_a_name_inside_an_open_folder_is_read_the_same_way(tmp_path: Path) -> None:
    (tmp_path / "file").write_bytes(b"inside")
    (tmp_path / "link").symlink_to(tmp_path / "file")
    os.mkfifo(tmp_path / "pipe")
    folder = os.open(tmp_path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        fd = open_regular("file", dir_fd=folder)
        assert fd is not None
        try:
            assert os.read(fd, 10) == b"inside"
        finally:
            os.close(fd)
        assert open_regular("link", dir_fd=folder) is None
        assert _bounded(lambda: open_regular("pipe", dir_fd=folder), tmp_path / "pipe") == [None]
    finally:
        os.close(folder)
