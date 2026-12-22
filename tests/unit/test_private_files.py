"""The owner-only writers: write_private_text replaces, create_private_text only creates."""

from __future__ import annotations

import stat
import sys
from pathlib import Path

import pytest

from gofer.utils.private_files import create_private_text, write_private_text

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes and symlinks")


@posix_only
def test_write_private_text_makes_a_0600_file(tmp_path: Path) -> None:
    path = tmp_path / "export.json"
    write_private_text(path, "{}\n")
    assert path.read_text(encoding="utf-8") == "{}\n"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


@posix_only
def test_write_private_text_replaces_an_open_file_and_narrows_its_mode(tmp_path: Path) -> None:
    path = tmp_path / "export.json"
    path.write_text("an older, longer export", encoding="utf-8")
    path.chmod(0o644)
    write_private_text(path, "new")
    assert path.read_text(encoding="utf-8") == "new"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


@posix_only
def test_create_private_text_makes_a_0600_file(tmp_path: Path) -> None:
    path = tmp_path / "agent.token"
    create_private_text(path, "token\n")
    assert path.read_text(encoding="utf-8") == "token\n"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_create_private_text_refuses_an_existing_file(tmp_path: Path) -> None:
    path = tmp_path / "agent.token"
    path.write_text("kept", encoding="utf-8")
    with pytest.raises(FileExistsError):
        create_private_text(path, "new")
    assert path.read_text(encoding="utf-8") == "kept"


@posix_only
@pytest.mark.parametrize("writer", [write_private_text, create_private_text])
def test_a_symlink_at_the_path_is_refused_and_its_target_untouched(
    tmp_path: Path, writer: object
) -> None:
    target = tmp_path / "elsewhere" / "victim.txt"
    target.parent.mkdir()
    target.write_text("kept", encoding="utf-8")
    link = tmp_path / "export.json"
    link.symlink_to(target)
    with pytest.raises(OSError):
        writer(link, "secret")  # type: ignore[operator]
    assert target.read_text(encoding="utf-8") == "kept"
    assert link.is_symlink()


@posix_only
@pytest.mark.parametrize("writer", [write_private_text, create_private_text])
def test_a_dangling_symlink_is_refused_without_creating_its_target(
    tmp_path: Path, writer: object
) -> None:
    target = tmp_path / "elsewhere" / "stolen.token"
    target.parent.mkdir()
    link = tmp_path / "agent.token"
    link.symlink_to(target)
    with pytest.raises(OSError):
        writer(link, "secret")  # type: ignore[operator]
    assert not target.exists()
