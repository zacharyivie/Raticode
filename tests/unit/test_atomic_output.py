from __future__ import annotations

import errno
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from gofer.utils.atomic_output import atomic_binary_output


@pytest.fixture(params=["var", "tmp", "etc"])
def macos_alias(tmp_path, monkeypatch, request):
    from gofer.utils import atomic_output

    canonical = tmp_path.resolve() / "private" / request.param
    canonical.mkdir(parents=True)
    alias = tmp_path.resolve() / request.param
    alias.symlink_to(canonical, target_is_directory=True)
    monkeypatch.setattr(atomic_output.sys, "platform", "darwin")
    monkeypatch.setattr(atomic_output, "_MACOS_DIRECTORY_ALIASES", ((alias, canonical),))
    return alias, canonical


def test_safe_file_lifecycle_through_macos_system_alias(macos_alias):
    from gofer.utils.atomic_output import (
        mkdir_without_links,
        open_binary_input,
        remove_tree_without_links,
        scandir_without_links,
        unlink_without_links,
    )

    alias, canonical = macos_alias
    directory = alias / "workspace"
    mkdir_without_links(directory, exclusive=True)
    with atomic_binary_output(directory / "report.html", exclusive=True) as output:
        output.write(b"report")
    with open_binary_input(directory / "report.html") as source:
        assert source.read() == b"report"
    with scandir_without_links(directory) as entries:
        assert [entry.name for entry in entries] == ["report.html"]
    unlink_without_links(directory / "report.html")
    with atomic_binary_output(directory / "another.html") as output:
        output.write(b"another report")
    remove_tree_without_links(directory)
    assert not list(canonical.iterdir())
    assert alias.is_symlink()


@pytest.mark.parametrize("operation", ["read", "write", "mkdir", "scan", "unlink", "rmtree"])
def test_safe_file_helpers_reject_links_below_macos_alias(macos_alias, tmp_path, operation):
    from gofer.utils import atomic_output

    alias, canonical = macos_alias
    outside = tmp_path.resolve() / "outside"
    outside.mkdir()
    if operation == "rmtree":
        (outside / "tree").mkdir()
    sentinel = outside / "tree" / "keep" if operation == "rmtree" else outside / "keep"
    sentinel.write_bytes(b"private")
    (canonical / "swapped").symlink_to(outside, target_is_directory=True)
    parent = alias / "swapped"
    with pytest.raises(OSError):
        if operation == "read":
            with atomic_output.open_binary_input(parent / "keep"):
                pytest.fail("must not read through a swapped parent")
        elif operation == "write":
            with atomic_binary_output(parent / "keep"):
                pytest.fail("must not write through a swapped parent")
        elif operation == "mkdir":
            atomic_output.mkdir_without_links(parent / "created")
        elif operation == "scan":
            with atomic_output.scandir_without_links(parent):
                pytest.fail("must not scan through a swapped parent")
        elif operation == "unlink":
            atomic_output.unlink_without_links(parent / "keep")
        else:
            atomic_output.remove_tree_without_links(parent / "tree")
    assert sentinel.read_bytes() == b"private"
    assert list(outside.iterdir()) == [outside / "tree" if operation == "rmtree" else sentinel]


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_system_alias_does_not_accept_unexpected_target(
    macos_alias, tmp_path, monkeypatch, platform
):
    from gofer.utils import atomic_output

    alias, canonical = macos_alias
    monkeypatch.setattr(atomic_output.sys, "platform", platform)
    if platform == "darwin":
        outside = tmp_path.resolve() / "outside"
        outside.mkdir()
        alias.unlink()
        alias.symlink_to(outside, target_is_directory=True)
    with pytest.raises(OSError):
        with atomic_binary_output(alias / "report.html"):
            pytest.fail("must reject an unrecognized alias")
    assert not list(canonical.iterdir())
    assert not (alias / "report.html").exists()


def test_atomic_output_replaces_links_without_modifying_their_targets(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.write_bytes(b"original")
    for kind in ("hard", "symbolic", "dangling"):
        destination = tmp_path / kind
        if kind == "hard":
            os.link(outside, destination)
        else:
            destination.symlink_to(outside if kind == "symbolic" else tmp_path / "absent")
        with atomic_binary_output(destination) as output:
            output.write(b"new")
        assert destination.read_bytes() == b"new"
        assert not destination.is_symlink()
        assert outside.read_bytes() == b"original"
        assert not (tmp_path / "absent").exists()


@pytest.mark.skipif(os.open not in os.supports_dir_fd, reason="POSIX directory descriptors")
def test_atomic_output_pins_parent_against_replacement(tmp_path: Path) -> None:
    parent = tmp_path / "approved"
    parent.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    with atomic_binary_output(parent / "result.zip") as output:
        parent.rename(tmp_path / "original")
        parent.symlink_to(outside, target_is_directory=True)
        output.write(b"fixture")
    assert not (outside / "result.zip").exists()
    assert (tmp_path / "original/result.zip").read_bytes() == b"fixture"


@pytest.mark.skipif(os.open not in os.supports_dir_fd, reason="POSIX directory descriptors")
def test_atomic_output_rejects_swapped_parent_before_open(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (tmp_path / "approved").symlink_to(outside, target_is_directory=True)
    with pytest.raises(OSError):
        with atomic_binary_output(tmp_path / "approved/result.zip"):
            pytest.fail("must reject the replaced parent")
    assert not list(outside.iterdir())


def test_atomic_output_preserves_original_after_error(tmp_path: Path) -> None:
    destination = tmp_path / "output"
    destination.write_bytes(b"original")
    with pytest.raises(RuntimeError):
        with atomic_binary_output(destination) as output:
            output.write(b"incomplete")
            raise RuntimeError("cancelled")
    assert destination.read_bytes() == b"original"
    assert not list(tmp_path.glob(".output.*.tmp"))


@pytest.mark.skipif(os.name != "nt", reason="Windows directory handle sharing")
def test_windows_atomic_output_holds_parent_against_rename(tmp_path: Path) -> None:
    parent = tmp_path / "approved"
    parent.mkdir()
    with atomic_binary_output(parent / "result") as output:
        with pytest.raises(OSError):
            parent.rename(tmp_path / "moved")
        output.write(b"complete")
    parent.rename(tmp_path / "moved")
    assert (tmp_path / "moved/result").read_bytes() == b"complete"


def test_mkdir_and_cleanup_refuse_parent_links(tmp_path: Path) -> None:
    from gofer.utils.atomic_output import mkdir_without_links, remove_tree_without_links

    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").mkdir()
    parent = tmp_path / "approved"
    parent.symlink_to(outside, target_is_directory=True)
    with pytest.raises(OSError):
        mkdir_without_links(parent / "created", exclusive=True)
    with pytest.raises(OSError):
        remove_tree_without_links(parent / "keep")
    assert list(outside.iterdir()) == [outside / "keep"]


@pytest.mark.parametrize("kind", ["plain", "hardlink", "symlink", "dangling"])
def test_exclusive_atomic_output_preserves_existing_destinations(tmp_path: Path, kind: str) -> None:
    existing = tmp_path / "existing"
    existing.write_bytes(b"original")
    destination = tmp_path / "note"
    if kind == "plain":
        destination.write_bytes(b"original")
    elif kind == "hardlink":
        os.link(existing, destination)
    else:
        destination.symlink_to(existing if kind == "symlink" else tmp_path / "absent")
    before = destination.lstat()
    with pytest.raises(FileExistsError):
        with atomic_binary_output(destination, exclusive=True) as output:
            output.write(b"replacement")
    assert destination.lstat().st_ino == before.st_ino
    assert existing.read_bytes() == b"original"
    assert not list(tmp_path.glob(".note.*.tmp"))


def test_exclusive_atomic_output_preserves_concurrent_creator(tmp_path: Path) -> None:
    destination = tmp_path / "note"
    with pytest.raises(FileExistsError):
        with atomic_binary_output(destination, exclusive=True) as output:
            output.write(b"our note")
            destination.write_bytes(b"concurrent note")
    assert destination.read_bytes() == b"concurrent note"
    assert not list(tmp_path.glob(".note.*.tmp"))


@pytest.mark.parametrize(
    "operation",
    ["read", "scan", "mkdir", "mkdir_exclusive", "unlink", "rmtree", "write", "write_exclusive"],
)
def test_every_helper_refuses_a_parent_folder_replaced_by_a_symlink(
    tmp_path: Path, operation: str
) -> None:
    from gofer.utils import atomic_output

    # Every helper first works on the real folder, so each refusal below comes from the
    # swapped link and not from a missing path.
    approved = tmp_path / "approved"
    outside = tmp_path / "outside"
    for root in (approved, outside):
        (root / "inner" / "tree").mkdir(parents=True)
        (root / "inner" / "keep").write_bytes(b"private")
        (root / "inner" / "tree" / "keep").write_bytes(b"private")
    inner = approved / "inner"
    with atomic_output.open_binary_input(inner / "keep") as source:
        assert source.read() == b"private"
    with atomic_output.scandir_without_links(inner) as entries:
        assert sorted(entry.name for entry in entries) == ["keep", "tree"]

    approved.rename(tmp_path / "original")
    approved.symlink_to(outside, target_is_directory=True)
    before = sorted(str(path.relative_to(outside)) for path in outside.rglob("*"))

    with pytest.raises(OSError):
        if operation == "read":
            with atomic_output.open_binary_input(inner / "keep"):
                pytest.fail("must not read through a replaced parent")
        elif operation == "scan":
            with atomic_output.scandir_without_links(inner / "tree"):
                pytest.fail("must not list through a replaced parent")
        elif operation.startswith("mkdir"):
            atomic_output.mkdir_without_links(
                inner / "created", exclusive=operation == "mkdir_exclusive"
            )
        elif operation == "unlink":
            atomic_output.unlink_without_links(inner / "keep")
        elif operation == "rmtree":
            atomic_output.remove_tree_without_links(inner / "tree")
        else:
            with atomic_binary_output(
                inner / "written", exclusive=operation == "write_exclusive"
            ) as output:
                output.write(b"replacement")
    assert sorted(str(path.relative_to(outside)) for path in outside.rglob("*")) == before
    assert (outside / "inner" / "keep").read_bytes() == b"private"
    assert (outside / "inner" / "tree" / "keep").read_bytes() == b"private"


def test_scandir_refuses_parent_symlinks(tmp_path: Path) -> None:
    from gofer.utils.atomic_output import scandir_without_links

    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "nested").mkdir()
    (tmp_path / "linked").symlink_to(outside, target_is_directory=True)
    with pytest.raises(OSError):
        with scandir_without_links(tmp_path / "linked/nested"):
            pytest.fail("must not enumerate through a symlink")


@pytest.mark.skipif(os.open not in os.supports_dir_fd, reason="POSIX directory descriptors")
def test_atomic_outputs_can_create_the_same_parent_concurrently(tmp_path, monkeypatch):
    mkdir = os.mkdir
    ready = Barrier(2)

    def concurrent_mkdir(path, mode=0o777, *, dir_fd=None):
        if path == "shared":
            # Both writers observed a missing parent before either creates it.
            ready.wait(timeout=5)
        return mkdir(path, mode, dir_fd=dir_fd)

    monkeypatch.setattr(os, "mkdir", concurrent_mkdir)

    # Not the shared file writer: writes one name through an exclusive atomic output.
    def write(name):
        with atomic_binary_output(tmp_path / "shared" / name, exclusive=True) as output:
            output.write(name.encode())

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(write, "first")
        second = pool.submit(write, "second")
        first.result(timeout=10)
        second.result(timeout=10)
    assert {file.name: file.read_bytes() for file in (tmp_path / "shared").iterdir()} == {
        "first": b"first",
        "second": b"second",
    }


@pytest.mark.skipif(os.open not in os.supports_dir_fd, reason="POSIX directory descriptors")
@pytest.mark.parametrize("kind", ["file", "symlink"])
def test_atomic_output_rejects_non_directory_created_during_mkdir(tmp_path, monkeypatch, kind):
    mkdir = os.mkdir
    outside = tmp_path / "outside"
    outside.mkdir()

    def replaced_mkdir(path, mode=0o777, *, dir_fd=None):
        if path == "shared":
            if kind == "symlink":
                os.symlink(outside, path, dir_fd=dir_fd)
            else:
                (tmp_path / "shared").write_bytes(b"concurrent file")
        return mkdir(path, mode, dir_fd=dir_fd)

    monkeypatch.setattr(os, "mkdir", replaced_mkdir)
    with pytest.raises(OSError):
        with atomic_binary_output(tmp_path / "shared" / "note"):
            pytest.fail("must reject a concurrently created file or symlink")
    assert not list(outside.iterdir())
    if kind == "file":
        assert (tmp_path / "shared").read_bytes() == b"concurrent file"


def drive(tmp_path: Path) -> Path:
    """An empty folder standing in for the drive; tmp_path also holds the test's env folder."""
    folder = tmp_path / "drive"
    folder.mkdir()
    return folder


# Windows publishes an exclusive file with os.rename, which never replaces a name, even
# on FAT; the hard link and its placeholder fallback are POSIX only.
POSIX_LINKS = pytest.mark.skipif(
    os.name == "nt", reason="Windows publishes with a no-replace rename, not a hard link"
)


def _without_hard_links(monkeypatch, code: int) -> list[str]:
    """Make os.link fail the way FAT and exFAT drives do; return the names it was asked for."""
    asked: list[str] = []

    def no_link(source, target, *args, **kwargs):
        asked.append(str(target))
        raise OSError(code, os.strerror(code))

    monkeypatch.setattr(os, "link", no_link)
    return asked


@POSIX_LINKS
@pytest.mark.parametrize(
    "code",
    sorted({errno.EPERM, getattr(errno, "ENOTSUP", errno.EOPNOTSUPP), errno.EOPNOTSUPP}),
    ids=errno.errorcode.get,
)
def test_exclusive_output_publishes_on_drives_without_hard_links(tmp_path, monkeypatch, code):
    tmp_path = drive(tmp_path)
    asked = _without_hard_links(monkeypatch, code)
    destination = tmp_path / "backup.zip"
    with atomic_binary_output(destination, exclusive=True) as output:
        output.write(b"complete package")
    assert asked, "the hard link must be tried first"
    assert destination.read_bytes() == b"complete package"
    assert oct(destination.stat().st_mode & 0o777) == "0o600"
    assert [path.name for path in tmp_path.iterdir()] == ["backup.zip"]


@pytest.mark.parametrize("kind", ["plain", "symlink", "dangling"])
def test_exclusive_output_without_hard_links_never_replaces_a_name(tmp_path, monkeypatch, kind):
    tmp_path = drive(tmp_path)
    _without_hard_links(monkeypatch, errno.EPERM)
    existing = tmp_path / "existing"
    existing.write_bytes(b"original")
    destination = tmp_path / "note"
    if kind == "plain":
        destination.write_bytes(b"original")
    else:
        destination.symlink_to(existing if kind == "symlink" else tmp_path / "absent")
    before = destination.lstat()
    with pytest.raises(FileExistsError):
        with atomic_binary_output(destination, exclusive=True) as output:
            output.write(b"replacement")
    assert destination.lstat().st_ino == before.st_ino
    assert existing.read_bytes() == b"original"
    assert not list(tmp_path.glob(".note.*.tmp"))


def test_exclusive_output_without_hard_links_loses_to_a_concurrent_creator(tmp_path, monkeypatch):
    tmp_path = drive(tmp_path)
    _without_hard_links(monkeypatch, errno.EPERM)
    destination = tmp_path / "note"
    with pytest.raises(FileExistsError):
        with atomic_binary_output(destination, exclusive=True) as output:
            output.write(b"our note")
            destination.write_bytes(b"concurrent note")
    assert destination.read_bytes() == b"concurrent note"
    assert not list(tmp_path.glob(".note.*.tmp"))


@POSIX_LINKS
def test_failed_rename_removes_only_its_own_placeholder(tmp_path, monkeypatch):
    tmp_path = drive(tmp_path)
    _without_hard_links(monkeypatch, errno.EPERM)

    def no_rename(*args, **kwargs):
        raise OSError(errno.EIO, "Input/output error")

    monkeypatch.setattr(os, "replace", no_rename)
    destination = tmp_path / "note"
    with pytest.raises(OSError) as raised:
        with atomic_binary_output(destination, exclusive=True) as output:
            output.write(b"our note")
    assert raised.value.errno == errno.EIO
    assert not list(tmp_path.iterdir())


@POSIX_LINKS
def test_other_link_failures_are_not_retried_as_a_rename(tmp_path, monkeypatch):
    tmp_path = drive(tmp_path)
    _without_hard_links(monkeypatch, errno.EIO)
    destination = tmp_path / "note"
    with pytest.raises(OSError) as raised:
        with atomic_binary_output(destination, exclusive=True) as output:
            output.write(b"our note")
    assert raised.value.errno == errno.EIO
    assert not list(tmp_path.iterdir())


def _closes(monkeypatch) -> tuple[list[int], list[int]]:
    """Record every descriptor ``os.open`` returns and every one ``os.close`` closes."""
    opened: list[int] = []
    closed: list[int] = []
    real_open, real_close = os.open, os.close

    def recording_open(*args, **kwargs):
        descriptor = real_open(*args, **kwargs)
        opened.append(descriptor)
        return descriptor

    def recording_close(descriptor):
        closed.append(descriptor)
        real_close(descriptor)

    monkeypatch.setattr(os, "open", recording_open)
    monkeypatch.setattr(os, "close", recording_close)
    return opened, closed


@pytest.mark.skipif(os.open not in os.supports_dir_fd, reason="POSIX directory descriptors")
def test_open_folder_below_refuses_a_link_in_place_of_a_middle_folder(tmp_path, monkeypatch):
    from gofer.utils.atomic_output import open_folder_below

    outside = tmp_path / "outside"
    (outside / "last").mkdir(parents=True)
    (tmp_path / "start" / "first").mkdir(parents=True)
    # The link points at a real folder holding the last name, so only the link refuses.
    (tmp_path / "start" / "first" / "middle").symlink_to(outside, target_is_directory=True)
    start = os.open(tmp_path / "start", os.O_RDONLY | os.O_DIRECTORY)
    opened, closed = _closes(monkeypatch)

    with pytest.raises(OSError) as refused:
        open_folder_below(start, ["first", "middle", "last"])

    assert refused.value.errno in {errno.ELOOP, errno.ENOTDIR}
    assert start in closed
    assert sorted(closed) == sorted([start, *opened])
    with pytest.raises(OSError) as gone:
        os.fstat(start)
    assert gone.value.errno == errno.EBADF


@pytest.mark.skipif(os.open not in os.supports_dir_fd, reason="POSIX directory descriptors")
def test_open_folder_below_keeps_only_the_last_folder_open(tmp_path, monkeypatch):
    from gofer.utils.atomic_output import open_folder_below

    (tmp_path / "start" / "first").mkdir(parents=True)
    start = os.open(tmp_path / "start", os.O_RDONLY | os.O_DIRECTORY)
    opened, closed = _closes(monkeypatch)

    last = open_folder_below(start, ["first", "made"], create=True)
    try:
        assert os.path.samestat(os.fstat(last), os.stat(tmp_path / "start" / "first" / "made"))
        assert closed == [start, opened[0]]
        assert (tmp_path / "start" / "first" / "made").stat().st_mode & 0o777 == 0o700
    finally:
        os.close(last)
    with pytest.raises(FileNotFoundError):
        open_folder_below(os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY), ["absent"])
