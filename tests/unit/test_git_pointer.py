"""Every reader of a ``.git`` file finds the git folder git itself finds, or none.

A linked worktree's ``.git`` file is rewritten six ways; git's own answer
(``git rev-parse --absolute-git-dir``) is what the project scan, the Second Brain's
project names and the brain's git folder lookup must each agree with. Scratch
repositories only.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from gofer.rattish import project_scan
from gofer.ui import brain_graph, brain_library
from gofer.utils import git_pointer

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def git(
    cwd: Path, *args: str, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd), "-c", "commit.gpgsign=false", *args],
        capture_output=True,
        text=True,
        env=env,
    )


def linked_worktree(tmp_path: Path) -> tuple[Path, Path]:
    """A repository at ``repo`` and a linked worktree of it at ``checkout``."""
    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (
        ("init", "-q", "-b", "main"),
        ("config", "user.name", "Test"),
        ("config", "user.email", "test@example.invalid"),
        ("commit", "-q", "--allow-empty", "-m", "first"),
        ("worktree", "add", "-q", "-b", "side", str(tmp_path / "checkout")),
    ):
        git(repo, *args).check_returncode()
    return repo, tmp_path / "checkout"


def git_answer(checkout: Path, ceiling: Path) -> Path | None:
    """The git folder git uses in ``checkout``, or None when git refuses its ``.git``."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env["GIT_CEILING_DIRECTORIES"] = str(ceiling)
    found = git(checkout, "rev-parse", "--absolute-git-dir", env=env)
    return Path(found.stdout.strip()).resolve() if found.returncode == 0 else None


@pytest.mark.parametrize(
    ("content", "git_takes_it"),
    [
        (b"gitdir: %s\n", True),
        (b"gitdir: %s" + b"\n" * 5000, True),
        (b"gitdir: %s\0junk after the path\n", True),
        (b"GITDIR: %s\n", False),
        (b"gitdir:%s\n", False),
        (b"# moved\ngitdir: %s\n", False),
    ],
    ids=[
        "plain",
        "padded-past-4096",
        "nul-then-junk",
        "uppercase-prefix",
        "no-space",
        "second-line",
    ],
)
def test_every_git_file_reader_finds_the_folder_git_finds(tmp_path, content, git_takes_it):
    repo, checkout = linked_worktree(tmp_path)
    dot_git = checkout / ".git"
    admin = git_pointer.gitfile_folder(dot_git)
    assert admin is not None
    assert admin.resolve() == (repo / ".git" / "worktrees" / "checkout").resolve()
    dot_git.write_bytes(content % os.fsencode(admin))

    expected = git_answer(checkout, tmp_path)
    assert (expected is not None) is git_takes_it
    found = git_pointer.gitfile_folder(dot_git)
    assert (found.resolve() if found else None) == expected

    assert project_scan._is_linked_worktree(dot_git) is git_takes_it

    brain_graph.project_root.cache_clear()
    named_root = brain_graph.project_root(str(checkout))
    if expected is None:
        assert named_root == str(checkout)
    else:
        assert Path(named_root).resolve() == expected.parents[2] == repo.resolve()

    assert brain_library.git_folder(checkout) == expected


def test_a_git_file_git_cant_use_names_no_folder(tmp_path):
    """A link, a folder or a missing file named ``.git`` reads as no folder, never an error."""
    target = tmp_path / "pointer"
    target.write_bytes(b"gitdir: elsewhere\n")
    linked = tmp_path / "linked"
    linked.mkdir()
    (linked / ".git").symlink_to(target)
    folder = tmp_path / "folder"
    (folder / ".git").mkdir(parents=True)
    for path in (linked / ".git", folder / ".git", tmp_path / "missing" / ".git"):
        assert git_pointer.gitfile_folder(path) is None
    assert git_pointer.gitfile_folder(target) == tmp_path / "elsewhere"
