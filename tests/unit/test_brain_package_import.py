"""Hostile brain packages are refused on import, and a refusal leaves nothing behind.

Each test exports a real one-note package, rebuilds it with one thing wrong and imports
it. The import must fail with checked_archive's or import_package's own message, leave no
.raticode-import-* staging folder and no destination folder, and register no brain.
Unsafe archive paths and duplicate paths are covered in test_brain_library.py and
test_brain_case_twins.py.
"""

from __future__ import annotations

import json
import stat
import struct
import threading
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from gofer.ui import brain_documents
from gofer.ui.brain_library import BrainLibrary
from tests.helpers.brain_library import library as library  # noqa: F401 - fixture
from tests.helpers.brain_library import wait_task

NOTE = "files/notes.md"
CENTRAL = b"PK\x01\x02"
LOCAL = b"PK\x03\x04"

Entries = list[tuple[zipfile.ZipInfo, bytes]]


class Package:
    """A real exported package and the brains registered before any import ran."""

    def __init__(self, library: BrainLibrary, tmp_path: Path) -> None:
        self.library = library
        self.tmp_path = tmp_path
        root = tmp_path / "brain"
        root.mkdir()
        (root / "notes.md").write_text("# Notes\n\nOne exact finding.\n", encoding="utf-8")
        library.open({"root": str(root)})
        for task in library.snapshot()["tasks"]:
            assert wait_task(library, task)["state"] == "done"
        self.brain = library.brains()[0]
        self.original = tmp_path / "original.zip"
        library.export_package(
            {"brainId": self.brain["id"], "destination": str(self.original)},
            threading.Event(),
            lambda _: None,
        )
        with zipfile.ZipFile(self.original) as archive:
            self.entries: Entries = [(info, archive.read(info)) for info in archive.infolist()]
            self.manifest: dict[str, Any] = json.loads(archive.read("manifest.json"))
        assert NOTE in self.manifest["files"]
        self.brains = library.brains()
        self.imports = tmp_path / "imports"
        self.destination = self.imports / "copy"

    def rebuild(
        self,
        manifest: Callable[[dict[str, Any]], None] | None = None,
        entries: Callable[[Entries], Entries] | None = None,
    ) -> Path:
        """Write a copy of the package with the manifest and entry list changed."""
        payload = json.loads(json.dumps(self.manifest))
        if manifest:
            manifest(payload)
        items = [
            (info, json.dumps(payload).encode() if info.filename == "manifest.json" else data)
            for info, data in self.entries
        ]
        if entries:
            items = entries(items)
        target = self.tmp_path / "hostile.zip"
        target.unlink(missing_ok=True)
        with zipfile.ZipFile(target, "w") as archive:
            for info, data in items:
                archive.writestr(info, data)
        return target

    def refused(
        self,
        package: Path,
        error: type[BaseException],
        message: str,
        destination: Path | None = None,
        cancel: threading.Event | None = None,
        **params: Any,
    ) -> None:
        """Import must raise exactly ``message`` and leave the disk and registry as before."""
        destination = self.destination if destination is None else destination
        with pytest.raises(error) as raised:
            self.library.import_package(
                {"path": str(package), "destination": str(destination), **params},
                cancel or threading.Event(),
                lambda _: None,
            )
        assert str(raised.value) == message
        assert not list(self.tmp_path.rglob(".raticode-import-*"))
        assert not self.destination.exists()
        assert self.library.brains() == self.brains


@pytest.fixture
def package(library: BrainLibrary, tmp_path: Path) -> Package:
    return Package(library, tmp_path)


def entry(name: str, mode: int = stat.S_IFREG | 0o644) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name)
    info.external_attr = mode << 16
    return info


def patch_headers(path: Path, name: str, *, flags: int = 0, size: int | None = None) -> None:
    """Set flag bits, or claim a size, in both the local and the central header of one entry."""
    data = bytearray(path.read_bytes())
    with zipfile.ZipFile(path) as archive:
        local = archive.getinfo(name).header_offset
    encoded = name.encode()
    central = data.find(CENTRAL)
    while data[central + 46 : central + 46 + len(encoded)] != encoded:
        central = data.find(CENTRAL, central + 1)
        assert central != -1, name
    assert data[local : local + 4] == LOCAL
    for header, flag_at, sizes_at in ((local, 6, 18), (central, 8, 20)):
        (current,) = struct.unpack_from("<H", data, header + flag_at)
        struct.pack_into("<H", data, header + flag_at, current | flags)
        if size is not None:
            struct.pack_into("<II", data, header + sizes_at, size, size)
    path.write_bytes(bytes(data))


def test_package_over_the_size_limit_is_refused(package, monkeypatch):
    monkeypatch.setattr(brain_documents, "MAX_PACKAGE", package.original.stat().st_size - 1)
    package.refused(package.original, ValueError, "Package exceeds 1 GB")


def test_package_with_too_many_entries_is_refused(package, monkeypatch):
    monkeypatch.setattr(brain_documents, "MAX_ENTRIES", len(package.entries) - 1)
    package.refused(package.original, ValueError, "Package has too many entries")


@pytest.mark.parametrize("kind", [stat.S_IFLNK, stat.S_IFIFO], ids=["symlink", "fifo"])
def test_link_or_special_file_entry_is_refused(package, kind):
    hostile = package.rebuild(entries=lambda items: [*items, (entry("files/x", kind | 0o777), b"")])
    package.refused(hostile, ValueError, "Package contains links or special files")


def test_encrypted_entry_is_refused(package):
    hostile = package.rebuild()
    patch_headers(hostile, NOTE, flags=1)
    package.refused(hostile, ValueError, "Encrypted packages are not supported")


def test_entry_over_the_file_size_limit_is_refused(package, monkeypatch):
    monkeypatch.setattr(brain_documents, "MAX_FILE", 4)
    package.refused(package.original, ValueError, "Expanded package exceeds the size limits")


def test_unknown_manifest_version_is_refused(package):
    hostile = package.rebuild(manifest=lambda payload: payload.update(version=2))
    package.refused(hostile, ValueError, "Unsupported brain package format")


@pytest.mark.parametrize("field", ["library", "files"])
def test_manifest_section_that_is_not_an_object_is_refused(package, field):
    hostile = package.rebuild(manifest=lambda payload: payload.update({field: []}))
    package.refused(hostile, ValueError, "Invalid package manifest")


def test_inventory_digest_that_is_not_hex_is_refused(package):
    hostile = package.rebuild(manifest=lambda payload: payload["files"].update({NOTE: "z" * 64}))
    package.refused(hostile, ValueError, "Invalid package file inventory")


def test_inventory_file_missing_from_the_archive_is_refused(package):
    hostile = package.rebuild(
        entries=lambda items: [(info, data) for info, data in items if info.filename != NOTE]
    )
    package.refused(hostile, ValueError, "Invalid package file inventory")


def test_file_outside_the_inventory_is_refused(package):
    hostile = package.rebuild(entries=lambda items: [*items, (entry("files/extra.md"), b"x")])
    package.refused(hostile, ValueError, "Package contains files outside its inventory")


def test_inventory_entry_outside_files_is_refused(package):
    digest = package.manifest["files"][NOTE]
    data = next(data for info, data in package.entries if info.filename == NOTE)
    hostile = package.rebuild(
        manifest=lambda payload: payload["files"].update({"notes.md": digest}),
        entries=lambda items: [*items, (entry("notes.md"), data)],
    )
    package.refused(hostile, ValueError, "Unsupported package entry")


def test_tampered_file_is_refused(package):
    hostile = package.rebuild(
        entries=lambda items: [
            (info, b"# Notes\n\nA changed finding.\n" if info.filename == NOTE else data)
            for info, data in items
        ]
    )
    package.refused(hostile, ValueError, f"Package checksum does not match: {NOTE}")


def test_existing_destination_is_refused_and_left_alone(package):
    existing = package.tmp_path / "existing"
    existing.mkdir()
    (existing / "keep.txt").write_text("mine", encoding="utf-8")
    package.refused(
        package.original,
        ValueError,
        "Choose a new destination folder; existing folders are never overwritten",
        destination=existing,
    )
    assert [path.name for path in existing.iterdir()] == ["keep.txt"]


def test_relative_destination_is_refused(package, monkeypatch):
    monkeypatch.chdir(package.tmp_path)
    package.refused(
        package.original,
        ValueError,
        "Choose a new destination folder; existing folders are never overwritten",
        destination=Path("relative-copy"),
    )
    assert not (package.tmp_path / "relative-copy").exists()


def test_record_identity_already_registered_is_refused(package):
    # Restoring under a brain ID this library doesn't know keeps every record ID, and
    # the note's record ID belongs to the registered brain.
    def rehome(payload: dict[str, Any]) -> None:
        payload["brain"]["id"] = "brain-other"
        for items in payload["library"].values():
            for item in items:
                item["brainId"] = "brain-other"

    assert package.manifest["library"]["documents"]
    hostile = package.rebuild(manifest=rehome)
    package.refused(
        hostile,
        ValueError,
        "A record identity is already registered. Import an independent copy.",
        identity="restore",
    )


def test_cancel_before_import_stops_it(package):
    cancel = threading.Event()
    cancel.set()
    package.refused(package.original, InterruptedError, "Import cancelled", cancel=cancel)


def test_entry_that_understates_its_size_fails_the_read(package):
    # Both headers claim 10 bytes, so every size check passes, but the entry holds 20 MiB.
    bulk = b"x" * (20 * 1024 * 1024)
    hostile = package.rebuild(
        entries=lambda items: [
            (info, bulk if info.filename == NOTE else data) for info, data in items
        ]
    )
    patch_headers(hostile, NOTE, size=10)
    with zipfile.ZipFile(hostile) as archive:
        assert archive.getinfo(NOTE).file_size == 10
    # zipfile reads only the 10 claimed bytes, whose CRC can't match the stored one.
    package.refused(hostile, zipfile.BadZipFile, f"Bad CRC-32 for file '{NOTE}'")
