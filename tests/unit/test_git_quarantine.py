"""A worktree turn's new git objects: written to its own folder, checked, then copied in."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from gofer.utils import git_quarantine

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or not hasattr(os, "geteuid") or os.geteuid() == 0,
    reason="needs POSIX file permissions that apply to this user",
)

_GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "gc.auto=0"]


# Kept local rather than tests.helpers.git: these calls name the repository with
# --git-dir/--work-tree and no folder to run in, so there is no ``git -C cwd`` form.
def _git(*args: str, env: dict[str, str] | None = None, check: bool = True) -> str:
    done = subprocess.run(
        [*_GIT, *args],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, **(env or {})},
    )
    if check:
        assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def _repository(tmp_path: Path) -> tuple[Path, Path]:
    """A repository with one commit on dev, and a worktree on branch ``project``."""
    repo = tmp_path / "repo"
    _git("init", "-q", "-b", "dev", str(repo))
    (repo / "a").write_text("a\n")
    _git("-C", str(repo), "add", "a")
    _git("-C", str(repo), "commit", "-qm", "init")
    project = tmp_path / "project"
    _git("-C", str(repo), "worktree", "add", "-q", "-b", "project", str(project))
    return (repo / ".git").resolve(), project


@contextmanager
def _shared_objects_read_only(common: Path) -> Iterator[None]:
    """File permissions stand in for the sandbox, which mounts the folder read-only."""
    folders = [Path(root) for root, _, _ in os.walk(common / "objects")]
    for folder in folders:
        folder.chmod(0o555)
    try:
        yield
    finally:
        for folder in folders:
            folder.chmod(0o755)


def _fsck(common: Path) -> str:
    checked = subprocess.run(
        ["git", "--git-dir", str(common), "fsck", "--strict", "--no-dangling"],
        capture_output=True,
        text=True,
        check=False,
    )
    return (checked.stdout + checked.stderr).strip() if checked.returncode else ""


def _commit_in_quarantine(
    project: Path, quarantine: git_quarantine.ObjectQuarantine, name: str = "change.txt"
) -> None:
    (project / name).write_text(f"{name}\n")
    env = quarantine.environment()
    _git("-C", str(project), "add", name, env=env)
    _git("-C", str(project), "commit", "-qm", f"Add {name}", env=env)


def _real_git() -> str:
    """Git found on this process's PATH, as a worker running it by its full path would."""
    import shutil

    found = shutil.which("git")
    assert found is not None
    return found


def _loose(common: Path, name: str) -> Path:
    return common / "objects" / name[:2] / name[2:]


def _plant(quarantine: Path, name: str, data: bytes) -> Path:
    path = quarantine / name[:2] / name[2:]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _hash(content: bytes) -> str:
    return (
        subprocess.run(
            ["git", "hash-object", "--stdin"], input=content, capture_output=True, check=True
        )
        .stdout.decode()
        .strip()
    )


def test_a_commit_made_in_the_quarantine_joins_its_branch_with_fsck_clean(
    tmp_path: Path,
) -> None:
    common, project = _repository(tmp_path)
    data = tmp_path / "data"
    quarantine = git_quarantine.start(tmp_path / "scratch", [common], data_dir=data)
    assert quarantine is not None
    assert quarantine.folder.parent == (tmp_path / "scratch").resolve()
    assert quarantine.record is not None and quarantine.record.is_file()
    with _shared_objects_read_only(common):
        _commit_in_quarantine(project, quarantine)
        # A worker that clears the variables can't write the shared folder instead: the
        # git wrapper sets them again, and git run by its full path can't write there.
        (project / "other.txt").write_text("other\n")
        cleared_env = git_quarantine.without_quarantine({**os.environ, **quarantine.environment()})
        _git("-C", str(project), "add", "other.txt", env=cleared_env)
        assert _git("-C", str(project), "diff", "--cached", "--name-only", env=cleared_env) == (
            "other.txt"
        )
        _git("-C", str(project), "reset", "-q", env=quarantine.environment())
        cleared = subprocess.run(
            [_real_git(), *_GIT[1:], "-C", str(project), "add", "other.txt"],
            capture_output=True,
            text=True,
            env=cleared_env,
        )
        assert cleared.returncode != 0
        assert "insufficient permission" in cleared.stderr
    head = _git("-C", str(project), "rev-parse", "HEAD", env=quarantine.environment())
    # Until it is copied back, the commit is only in the quarantine.
    assert _git("--git-dir", str(common), "cat-file", "-e", head, check=False) == ""
    assert not _loose(common, head).exists()

    result = quarantine.copy_back()

    assert result.refused == []
    assert result.copied == 4  # The commit, its tree, the new blob and other.txt's.
    assert _git("--git-dir", str(common), "log", "--format=%s", "project") == (
        "Add change.txt\ninit"
    )
    assert _fsck(common) == ""
    assert not quarantine.folder.exists()
    # Its record and its git wrapper go with it.
    assert list((data / git_quarantine.RECORDS_FOLDER).glob("*.json")) == []
    assert quarantine.wrapper is not None and not quarantine.wrapper.exists()
    # A second call finds nothing left to do.
    assert quarantine.copy_back().copied == 0


def _run(cwd: Path, *args: str, env: dict[str, str]) -> str:
    done = subprocess.run(
        [*_GIT, *args], cwd=cwd, capture_output=True, text=True, check=False, env=env
    )
    assert done.returncode == 0, f"git {' '.join(args)}: {done.stderr}"
    return done.stdout.strip()


def _quarantined_objects(quarantine: git_quarantine.ObjectQuarantine) -> set[str]:
    return {
        folder.name + path.name
        for folder in quarantine.folder.iterdir()
        if len(folder.name) == 2
        for path in folder.iterdir()
    }


def test_other_repositories_keep_their_own_objects_during_a_quarantined_turn(
    tmp_path: Path,
) -> None:
    """Only the quarantined repository's git gets the variables: another repository, a
    submodule, a clone and a new repository read and write their own objects folder."""
    common, project = _repository(tmp_path)
    other = tmp_path / "other"
    _git("init", "-q", "-b", "main", str(other))
    (other / "o").write_text("o\n")
    _git("-C", str(other), "add", "o")
    _git("-C", str(other), "commit", "-qm", "other init")
    repo = common.parent
    _git("-C", str(repo), "-c", "protocol.file.allow=always", "submodule", "add", "-q",
         str(other), "sub")  # fmt: skip
    _git("-C", str(repo), "commit", "-qm", "Add sub")
    quarantine = git_quarantine.start(tmp_path / "scratch", [common], data_dir=tmp_path / "data")
    assert quarantine is not None
    env = {**os.environ, **quarantine.environment()}
    # The variables stay set for the whole turn, as Raticode gives them.
    assert env["GIT_OBJECT_DIRECTORY"] == str(quarantine.folder)

    with _shared_objects_read_only(common):
        # Reading another repository, by -C, --git-dir and as the working folder.
        assert _run(project, "-C", str(other), "log", "--format=%s", env=env) == "other init"
        assert _run(project, f"--git-dir={other}/.git", "log", "--format=%s", env=env) == (
            "other init"
        )
        assert _run(other, "log", "--format=%s", env=env) == "other init"
        # A submodule, whose objects live in the shared folder's modules/sub.
        assert _run(project, "-C", str(repo / "sub"), "log", "--format=%s", env=env) == (
            "other init"
        )
        # Cloning, from inside the quarantined worktree.
        _run(project, "clone", "-q", str(other), str(tmp_path / "clone"), env=env)
        assert _run(tmp_path / "clone", "log", "--format=%s", env=env) == "other init"
        # A commit in another repository and in a new one goes to their own folders.
        (other / "o2").write_text("o2\n")
        _run(other, "add", "o2", env=env)
        _run(other, "-c", "user.name=Some One", "commit", "-qm", "other work", env=env)
        _run(project, "init", "-q", "-b", "main", "nested", env=env)
        (project / "nested" / "n").write_text("n\n")
        _run(project / "nested", "add", "n", env=env)
        _run(project / "nested", "commit", "-qm", "nested init", env=env)
        # The quarantined worktree's own commit still goes to the quarantine.
        (project / "change.txt").write_text("change\n")
        _run(project, "add", "change.txt", env=env)
        _run(project, "commit", "-qm", "Task work", env=env)
        task_head = _run(project, "rev-parse", "HEAD", env=env)
        held = _quarantined_objects(quarantine)
        # Fetching another repository into the worktree's: git's upload side reads its own.
        _run(project, "fetch", "-q", str(other), "main", env=env)
        fetched = _run(project, "rev-parse", "FETCH_HEAD", env=env)

    other_head = _git("-C", str(other), "rev-parse", "HEAD")
    nested_head = _git("-C", str(project / "nested"), "rev-parse", "HEAD")
    assert _loose(other / ".git", other_head).is_file()
    assert _loose(project / "nested" / ".git", nested_head).is_file()
    assert task_head in held
    assert other_head not in held and nested_head not in held
    for repository in (other / ".git", tmp_path / "clone" / ".git", project / "nested" / ".git"):
        assert _fsck(repository) == ""

    # What did it: the git wrapper, first on the turn's PATH.
    assert quarantine.wrapper is not None
    assert env["PATH"].split(os.pathsep)[0] == str(quarantine.wrapper)

    assert quarantine.copy_back().refused == []
    assert _git("--git-dir", str(common), "log", "--format=%s", "-1", "project") == "Task work"
    assert _git("--git-dir", str(common), "log", "--format=%s", "-1", fetched) == "other work"
    assert _fsck(common) == ""


def test_an_object_whose_content_doesnt_match_its_name_is_refused_and_never_copied(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    common, _project = _repository(tmp_path)
    quarantine = git_quarantine.start(tmp_path / "scratch", [common])
    assert quarantine is not None
    wanted = _hash(b"what the name says\n")
    other = zlib.compress(b"blob 15\0something else\n")
    truncated = zlib.compress(b"blob 5\0abcde")[:-4]
    longer = zlib.compress(b"blob 2\0abcde")
    not_an_object = zlib.compress(b"spell 3\0abc")
    trailing = zlib.compress(b"blob 1\0x") + b"junk"
    named = {
        wanted: other,
        _hash(b"abcde"): truncated,
        _hash(b"ab"): longer,
        "1" * 40: not_an_object,
        _hash(b"x"): trailing,
    }
    for name, data in named.items():
        _plant(quarantine.folder, name, data)

    with caplog.at_level(logging.WARNING, logger=git_quarantine.log.name):
        result = quarantine.copy_back()

    assert result.copied == 0
    assert len(result.refused) == len(named)
    for name in named:
        assert not _loose(common, name).exists(), name
    reasons = "\n".join(result.refused)
    assert f"{wanted}: its content is object {_hash(b'something else' + bytes([10]))}" in reasons
    assert "isn't a complete compressed object" in reasons
    assert "it is longer than its header says" in reasons
    assert "it isn't a blob, tree, commit or tag" in reasons
    assert "data after its end" in reasons
    # Each refusal is logged with its reason.
    assert reasons.splitlines()[0] in caplog.text
    assert not quarantine.folder.exists()
    assert _fsck(common) == ""


def test_an_object_already_in_the_shared_folder_is_never_overwritten(tmp_path: Path) -> None:
    common, _project = _repository(tmp_path)
    blob = _git("--git-dir", str(common), "rev-parse", "dev:a")
    shared = _loose(common, blob)
    before = (shared.read_bytes(), shared.stat().st_ino)
    # The same object compressed another way, and other content under its name.
    for data in (zlib.compress(b"blob 2\0a\n", 1), zlib.compress(b"blob 2\0b\n")):
        quarantine = git_quarantine.start(tmp_path / "scratch", [common])
        assert quarantine is not None
        _plant(quarantine.folder, blob, data)
        result = quarantine.copy_back()
        assert result.copied == 0
        assert (shared.read_bytes(), shared.stat().st_ino) == before
    assert _git("--git-dir", str(common), "show", "dev:a") == "a"


def test_a_pack_is_copied_with_the_index_git_writes_for_it(tmp_path: Path) -> None:
    common, project = _repository(tmp_path)
    quarantine = git_quarantine.start(tmp_path / "scratch", [common])
    assert quarantine is not None
    with _shared_objects_read_only(common):
        _commit_in_quarantine(project, quarantine, "one.txt")
        _commit_in_quarantine(project, quarantine, "two.txt")
        # Pack only the quarantine's own objects, as `git gc` in the turn would.
        _git("-C", str(project), "repack", "-q", "-a", "-d", "-l", env=quarantine.environment())
    packs = sorted((quarantine.folder / "pack").glob("*.pack"))
    assert len(packs) == 1
    # The turn's own index is never used: Raticode keeps the one index-pack writes.
    index = packs[0].with_suffix(".idx")
    index.unlink()
    index.write_bytes(b"not an index")
    before = set((common / "objects" / "pack").glob("*"))

    result = quarantine.copy_back()

    assert result.refused == []
    assert result.copied == 6
    added = sorted(set((common / "objects" / "pack").glob("*")) - before)
    assert [path.suffix for path in added] == [".idx", ".pack"]
    assert _git("--git-dir", str(common), "log", "--format=%s", "project").splitlines() == [
        "Add two.txt",
        "Add one.txt",
        "init",
    ]
    assert _fsck(common) == ""
    # No working folder is left beside the shared objects.
    assert not list((common / "objects").glob("tmp_raticode_*"))


def test_a_pack_index_pack_rejects_is_refused(tmp_path: Path) -> None:
    common, _project = _repository(tmp_path)
    quarantine = git_quarantine.start(tmp_path / "scratch", [common])
    assert quarantine is not None
    (quarantine.folder / "pack" / "pack-bad.pack").write_bytes(b"PACK" + b"\0" * 40)
    before = set((common / "objects" / "pack").glob("*"))

    result = quarantine.copy_back()

    assert result.copied == 0
    assert [reason.split(":")[0] for reason in result.refused] == ["pack pack-bad.pack"]
    assert set((common / "objects" / "pack").glob("*")) == before
    assert not list((common / "objects").glob("tmp_raticode_*"))
    assert not quarantine.folder.exists()


def test_a_stopped_backends_quarantine_is_copied_back_by_the_next_sweep(
    tmp_path: Path,
) -> None:
    from gofer.ui.scratch_cleanup import clean_stale_scratch

    common, project = _repository(tmp_path)
    data = tmp_path / "data"
    stopped = git_quarantine.start(tmp_path / "scratch", [common], data_dir=data)
    running = git_quarantine.start(tmp_path / "scratch", [common], data_dir=data)
    assert stopped is not None and stopped.record is not None
    assert running is not None and running.record is not None
    _commit_in_quarantine(project, stopped)
    head = _git("-C", str(project), "rev-parse", "HEAD", env=stopped.environment())
    # The backend that started it is gone.
    record = json.loads(stopped.record.read_text())
    stopped.record.write_text(json.dumps({**record, "pid": 0}))

    clean_stale_scratch(data)

    assert _git("--git-dir", str(common), "cat-file", "-t", head) == "commit"
    assert _fsck(common) == ""
    assert not stopped.folder.exists() and not stopped.record.exists()
    # A quarantine whose process still runs is left to it.
    assert running.folder.is_dir() and running.record.is_file()


def _shared_files(common: Path) -> dict[str, bytes]:
    """Every file in the shared objects folder, by its path there, with its bytes."""
    objects = common / "objects"
    return {
        str(path.relative_to(objects)): path.read_bytes()
        for path in sorted(objects.rglob("*"))
        if path.is_file()
    }


def _copy_back_bounded(
    quarantine: git_quarantine.ObjectQuarantine, fifo: Path, seconds: float = 5.0
) -> git_quarantine.CopyBackResult:
    """``copy_back`` on another thread, failing the test if it takes over ``seconds``.

    A copy-back stuck opening ``fifo`` would hang the suite, so on a timeout this opens
    the FIFO's writing end, which lets the stuck open return and the thread finish.
    """
    import threading
    import time

    outcome: dict[str, object] = {}

    def run() -> None:
        try:
            outcome["result"] = quarantine.copy_back()
        except BaseException as exc:  # noqa: BLE001 - reported by the test below
            outcome["error"] = exc

    started = time.monotonic()
    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(seconds)
    if worker.is_alive():
        try:
            os.close(os.open(fifo, os.O_WRONLY | os.O_NONBLOCK))
        except OSError:
            pass
        worker.join(30)
        pytest.fail(f"copy_back waited on the FIFO {fifo.name} for over {seconds:g}s")
    assert "error" not in outcome, outcome.get("error")
    assert time.monotonic() - started < seconds
    result = outcome["result"]
    assert isinstance(result, git_quarantine.CopyBackResult)
    return result


@pytest.mark.parametrize("where", ["loose", "pack"])
def test_a_fifo_in_the_quarantine_is_refused_without_waiting_for_a_writer(
    tmp_path: Path, where: str
) -> None:
    """Opening a FIFO to read it waits for a writer that never comes; the backend's
    copy-back hung on one named like a loose object or a pack."""
    common, _project = _repository(tmp_path)
    quarantine = git_quarantine.start(tmp_path / "scratch", [common])
    assert quarantine is not None
    if where == "loose":
        label = "ab" + "c" * 38
        fifo = quarantine.folder / "ab" / ("c" * 38)
        fifo.parent.mkdir()
    else:
        label = "pack x.pack"
        fifo = quarantine.folder / "pack" / "x.pack"
    os.mkfifo(fifo)
    before = _shared_files(common)

    result = _copy_back_bounded(quarantine, fifo)

    assert result.copied == 0
    assert result.refused == [f"{label}: {fifo.name} isn't a regular file"]
    assert _shared_files(common) == before
    assert not list((common / "objects").glob("tmp_raticode_*"))
    assert not quarantine.folder.exists()
    assert _fsck(common) == ""


def test_each_malformed_loose_object_is_refused_with_its_reason(tmp_path: Path) -> None:
    common, _project = _repository(tmp_path)
    quarantine = git_quarantine.start(tmp_path / "scratch", [common])
    assert quarantine is not None
    complete = zlib.compress(b"blob 5\0abcde")
    # Each name is one the shared folder lacks, so only its own check can refuse it.
    cases = {
        "1" * 40: (zlib.compress(b"blob " + b"9" * 70), "its header is too long"),
        "2" * 40: (zlib.compress(b"blob \0"), "its header gives no size"),
        "3" * 40: (zlib.compress(b"blob 01\0a"), "its header gives no size"),
        "4" * 40: (zlib.compress(b""), "it has no header"),
        "5" * 40: (zlib.compress(b"blob 5"), "it has no header"),
        _hash(b"abcdefghij"): (
            zlib.compress(b"blob 10\0abc"),
            "it is shorter than its header says",
        ),
        "6" * 40: (complete[:-4], "it isn't a complete compressed object (it ends early)"),
        "7" * 40: (
            complete + b"x",
            "it isn't a complete compressed object (it has data after its end)",
        ),
    }
    for name, (data, _reason) in cases.items():
        _plant(quarantine.folder, name, data)
    before = _shared_files(common)

    result = quarantine.copy_back()

    assert result.copied == 0
    assert sorted(result.refused) == sorted(
        f"{name}: {reason}" for name, (_data, reason) in cases.items()
    )
    assert _shared_files(common) == before
    assert not quarantine.folder.exists()
    assert _fsck(common) == ""


def test_a_loose_object_whose_shared_folder_cant_take_it_is_refused(tmp_path: Path) -> None:
    common, _project = _repository(tmp_path)
    # A blob whose folder the shared objects don't have yet.
    content = next(
        text
        for text in (f"new {count}\n".encode() for count in range(1000))
        if not (common / "objects" / _hash(text)[:2]).exists()
    )
    name = _hash(content)
    compressed = zlib.compress(b"blob %d\0" % len(content) + content)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()

    # Its folder in the shared objects is a link: nothing is written through it.
    (common / "objects" / name[:2]).symlink_to(elsewhere)
    linked = git_quarantine.start(tmp_path / "scratch", [common])
    assert linked is not None
    _plant(linked.folder, name, compressed)
    result = linked.copy_back()
    assert result.copied == 0
    assert result.refused == [f"{name}: {common / 'objects' / name[:2]} is a link"]
    assert list(elsewhere.iterdir()) == []
    (common / "objects" / name[:2]).unlink()

    # Its folder can't be made, nor a pack's working folder beside the shared packs.
    before = _shared_files(common)
    blocked = git_quarantine.start(tmp_path / "scratch", [common])
    assert blocked is not None
    _plant(blocked.folder, name, compressed)
    (blocked.folder / "pack" / "x.pack").write_bytes(b"PACK" + b"\0" * 40)
    with _shared_objects_read_only(common):
        result = blocked.copy_back()
    assert result.copied == 0
    assert [reason.split(": ", 1)[0] for reason in result.refused] == [name, "pack x.pack"]
    assert all("Permission denied" in reason for reason in result.refused)
    assert _shared_files(common) == before
    assert not (common / "objects" / name[:2]).exists()
    assert not list((common / "objects").glob("tmp_raticode_*"))
    assert _fsck(common) == ""


def test_a_repository_path_with_a_path_separator_is_quoted_for_git(tmp_path: Path) -> None:
    """GIT_ALTERNATE_OBJECT_DIRECTORIES splits on the path separator unless an entry is
    quoted, so the shared objects of a repository under such a folder stay readable."""
    assert git_quarantine.start(tmp_path / "scratch", []) is None
    common, project = _repository(tmp_path / f"odd{os.pathsep}name")
    quarantine = git_quarantine.start(tmp_path / "scratch", [common])
    assert quarantine is not None
    alternates = quarantine.environment()[git_quarantine.ALTERNATES_ENV]
    assert alternates == f'"{common / "objects"}"'
    with _shared_objects_read_only(common):
        _commit_in_quarantine(project, quarantine)
    assert quarantine.copy_back().copied == 3
    assert _git("--git-dir", str(common), "log", "--format=%s", "project") == (
        "Add change.txt\ninit"
    )
    assert _fsck(common) == ""


def test_a_repository_whose_object_format_cant_be_read_gets_nothing(tmp_path: Path) -> None:
    common, _project = _repository(tmp_path)
    content = b"new\n"
    config = common / "config"
    saved = config.read_bytes()
    before = _shared_files(common)
    quarantine = git_quarantine.start(tmp_path / "scratch", [common, (tmp_path / "gone").resolve()])
    assert quarantine is not None
    _plant(quarantine.folder, _hash(content), zlib.compress(b"blob 4\0" + content))
    # A format this git has never heard of.
    config.write_bytes(saved + b"[extensions]\n\tobjectFormat = sha999\n")
    try:
        assert (
            _git("--git-dir", str(common), "rev-parse", "--show-object-format", check=False) == ""
        )
        result = quarantine.copy_back()
    finally:
        config.write_bytes(saved)

    assert result.copied == 0
    assert result.refused == [
        f"{common}: its object format couldn't be read, so nothing is copied",
        f"{(tmp_path / 'gone').resolve()}: its object format couldn't be read, so nothing is"
        " copied",
    ]
    assert _shared_files(common) == before
    assert not quarantine.folder.exists()
    assert _fsck(common) == ""


def test_a_pack_with_nothing_new_is_counted_present_and_never_copied(tmp_path: Path) -> None:
    import hashlib
    import struct

    common, _project = _repository(tmp_path)
    quarantine = git_quarantine.start(tmp_path / "scratch", [common])
    assert quarantine is not None
    # Every object dev already has, packed in the turn, as a fetch of dev would.
    names = [
        line.split()[0]
        for line in _git("--git-dir", str(common), "rev-list", "--objects", "dev").splitlines()
    ]
    assert len(names) == 3
    subprocess.run(
        [
            "git",
            "--git-dir",
            str(common),
            "pack-objects",
            "-q",
            str(quarantine.folder / "pack" / "pack"),
        ],
        input="".join(f"{name}\n" for name in names),
        text=True,
        capture_output=True,
        check=True,
    )
    # And a pack holding no objects at all.
    empty = b"PACK" + struct.pack(">II", 2, 0)
    (quarantine.folder / "pack" / "pack-empty.pack").write_bytes(
        empty + hashlib.sha1(empty).digest()
    )
    before = _shared_files(common)

    result = quarantine.copy_back()

    assert result.refused == []
    assert result.copied == 0
    assert result.present == len(names)
    assert _shared_files(common) == before
    assert not list((common / "objects").glob("tmp_raticode_*"))
    assert not quarantine.folder.exists()
    assert _fsck(common) == ""


def test_a_planted_quarantine_record_never_removes_a_folder_raticode_didnt_make(
    tmp_path: Path,
) -> None:
    """A Codex turn may write the data folder, where the records are. Copying back after
    a stopped backend removes the folder a record names, outside every sandbox, so a
    planted record must never lead that removal to a folder of the user's."""
    common, _project = _repository(tmp_path)
    data = tmp_path / "data"
    records = data / git_quarantine.RECORDS_FOLDER
    wrappers = records / git_quarantine.WRAPPERS_FOLDER
    wrappers.mkdir(parents=True)
    other_wrapper = wrappers / "git-objects-0123456789abcdef"
    other_wrapper.mkdir()
    (other_wrapper / "git").write_text("#!/bin/sh\n")
    victim = tmp_path / "home" / "Projects"
    (victim / "keep").mkdir(parents=True)
    (victim / "keep" / "notes.txt").write_text("mine\n")
    dead = {"pid": 0, "started": "x"}
    planted = {
        # Any folder at all.
        "anything.json": {"folder": str(victim), "repositories": [str(common)]},
        # A real quarantine's name, but a record named after another one.
        "git-objects-fedcba9876543210.json": {
            "folder": str(victim.parent / "git-objects-0123456789abcdef"),
            "repositories": [str(common)],
        },
        # Its wrapper folder would be the whole wrappers folder.
        "...json": {"folder": str(records / "wrappers" / ".."), "repositories": []},
    }
    for name, record in planted.items():
        (records / name).write_text(json.dumps({**record, **dead}))
    lookalike = victim.parent / "git-objects-0123456789abcdef"
    lookalike.mkdir()
    before = _shared_files(common)

    assert git_quarantine.recover_abandoned(data) == 0

    assert (victim / "keep" / "notes.txt").read_text() == "mine\n"
    assert lookalike.is_dir()
    assert (other_wrapper / "git").is_file()
    assert not list(records.glob("*.json"))
    assert _shared_files(common) == before


def test_a_stopped_turns_record_of_a_removed_repository_still_clears_its_folder(
    tmp_path: Path,
) -> None:
    common, project = _repository(tmp_path)
    data = tmp_path / "data"
    stopped = git_quarantine.start(data / "scratch", [common], data_dir=data)
    assert stopped is not None and stopped.record is not None
    _commit_in_quarantine(project, stopped)
    record = json.loads(stopped.record.read_text())
    gone = tmp_path / "gone" / ".git"
    stopped.record.write_text(json.dumps({**record, "pid": 0, "repositories": [str(gone)]}))

    assert git_quarantine.recover_abandoned(data) == 1

    assert not stopped.folder.exists() and not stopped.record.exists()
    assert not gone.exists()


def test_recover_abandoned_drops_unreadable_records_and_leaves_running_ones(
    tmp_path: Path,
) -> None:
    common, _project = _repository(tmp_path)
    data = tmp_path / "data"
    running = git_quarantine.start(tmp_path / "scratch", [common], data_dir=data)
    assert running is not None and running.record is not None
    held = _hash(b"held\n")
    _plant(running.folder, held, zlib.compress(b"blob 5\0held\n"))
    records = data / git_quarantine.RECORDS_FOLDER
    unreadable = {
        "not-json.json": "{",
        "no-folder.json": json.dumps({"repositories": [str(common)]}),
        "wrong-shape.json": json.dumps({"folder": "x", "repositories": 3}),
    }
    for file_name, text in unreadable.items():
        (records / file_name).write_text(text)
    before = _shared_files(common)

    assert git_quarantine.recover_abandoned(data) == 0

    assert sorted(path.name for path in records.glob("*.json")) == [running.record.name]
    # This process started it and still runs: its objects stay where they are for now.
    assert (running.folder / held[:2] / held[2:]).is_file()
    assert _shared_files(common) == before
    assert _fsck(common) == ""
    assert git_quarantine.recover_abandoned(tmp_path / "no-data") == 0
    # Once its turn ends, its own copy-back brings the object in.
    assert running.copy_back().copied == 1
    assert _loose(common, held).is_file()
    assert _fsck(common) == ""


# The second line of every git wrapper, as earlier Raticode versions wrote it too.
_WRAPPER_HEADER = "# Raticode: this turn's new git objects go to a folder of its own, but only for"


def _wrappers_on(path: str) -> list[str]:
    """The folders on ``path`` whose ``git`` is a turn's git wrapper, in order."""
    found = []
    for entry in path.split(os.pathsep):
        try:
            lines = (Path(entry) / "git").read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        if len(lines) > 1 and lines[1] == _WRAPPER_HEADER:
            found.append(entry)
    return found


def _bounded(
    argv: list[str], *, cwd: Path, env: dict[str, str], timeout: float = 30.0
) -> subprocess.CompletedProcess[str]:
    """Run ``argv`` in a session of its own, killed whole if it runs past ``timeout``.

    Two wrappers that take each other for git would never finish, so a test never waits
    on one, and nothing it started is left running.
    """
    import signal

    process = subprocess.Popen(
        argv,
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        out, err = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
        pytest.fail(f"{' '.join(argv)} never finished: the git wrappers ran each other")
    return subprocess.CompletedProcess(argv, process.returncode, out, err)


def test_stacked_git_wrappers_never_run_each_other_as_git(tmp_path: Path) -> None:
    """REM-723: with two turns' wrappers on PATH, each took the other for git. Every
    wrapper skips every other one, whichever comes first, and runs the real git."""
    common, _ = _repository(tmp_path)
    outer = git_quarantine.start(tmp_path / "outer", [common], data_dir=tmp_path / "data-outer")
    inner = git_quarantine.start(tmp_path / "inner", [common], data_dir=tmp_path / "data-inner")
    assert outer is not None and outer.wrapper is not None
    assert inner is not None and inner.wrapper is not None
    real = tmp_path / "real-bin"
    real.mkdir()
    (real / "git").write_text('#!/bin/sh\necho "REAL-GIT $*"\n')
    (real / "git").chmod(0o700)
    base = git_quarantine.without_quarantine(dict(os.environ))

    for order in ((inner.wrapper, outer.wrapper), (outer.wrapper, inner.wrapper)):
        env = {**base, "PATH": os.pathsep.join([*map(str, order), str(real), "/usr/bin"])}
        # clone and init go straight to git: a loop here is one process swapping scripts.
        made = _bounded(["git", "init", "new"], cwd=tmp_path, env=env, timeout=15)
        assert made.stdout.strip() == "REAL-GIT init new", made.stderr
        # Only once that resolves: before the fix, each wrapper waited on the next one's
        # rev-parse here, adding processes until the turn hit its task limit.
        status = _bounded(["git", "status"], cwd=tmp_path, env=env)
        assert status.stdout.strip() == "REAL-GIT status", status.stderr

    # Wrappers a running older backend wrote have this same line, so they are skipped too.
    assert (outer.wrapper / "git").read_text().splitlines()[1] == _WRAPPER_HEADER
    assert git_quarantine.is_wrapper_folder(outer.wrapper)
    assert not git_quarantine.is_wrapper_folder(real)
    assert not git_quarantine.is_wrapper_folder(tmp_path / "missing")


def test_a_turn_started_inside_a_worktree_turn_has_only_its_own_git_wrapper(
    tmp_path: Path,
) -> None:
    """REM-723's crash: a worktree turn ran tests that build a turn's git environment,
    which kept the outer turn's wrapper on PATH behind its own. The inner turn's PATH
    holds only its own wrapper, and git commits to its quarantine and reads others."""
    from gofer.core.command_slots import path_with_wrappers_first

    outer_common, outer_project = _repository(tmp_path / "outer-repo")
    inner_common, inner_project = _repository(tmp_path / "inner-repo")
    outer = git_quarantine.start(
        tmp_path / "outer", [outer_common], data_dir=tmp_path / "data-outer"
    )
    inner = git_quarantine.start(
        tmp_path / "inner", [inner_common], data_dir=tmp_path / "data-inner"
    )
    assert outer is not None and outer.wrapper is not None
    assert inner is not None and inner.wrapper is not None
    # The outer turn's environment, as Raticode gives it.
    outer_env = {**os.environ, **outer.environment()}
    assert _wrappers_on(outer_env["PATH"]) == [str(outer.wrapper)]

    inner_env = {**outer_env, **inner.environment(outer_env)}

    assert _wrappers_on(inner_env["PATH"]) == [str(inner.wrapper)]
    assert str(outer.wrapper) not in inner_env["PATH"].split(os.pathsep)
    # A provider folder added later keeps the inner wrapper first and drops any other.
    stale = os.pathsep.join([str(outer.wrapper), str(inner.wrapper), "/usr/bin"])
    assert path_with_wrappers_first({git_quarantine.WRAPPER_ENV: str(inner.wrapper)}, stale) == (
        os.pathsep.join([str(inner.wrapper), "/usr/bin"])
    )

    # The commands REM-723's test ran, now in the inner turn: they finish.
    (inner_project / "change.txt").write_text("work\n")
    for args in (("add", "change.txt"), ("commit", "-qm", "Task work")):
        done = _bounded([*_GIT, *args], cwd=inner_project, env=inner_env)
        assert done.returncode == 0, done.stderr
    head = _bounded([*_GIT, "rev-parse", "HEAD"], cwd=inner_project, env=inner_env)
    assert head.stdout.strip() in _quarantined_objects(inner)
    # The outer turn's repository is another repository here: git reads its own objects.
    log = _bounded(
        [*_GIT, "-C", str(outer_project), "log", "--format=%s"], cwd=inner_project, env=inner_env
    )
    assert log.stdout.strip() == "init", log.stderr

    assert inner.copy_back().refused == []
    assert outer.copy_back().refused == []
    assert _git("--git-dir", str(inner_common), "log", "--format=%s", "-1", "project") == (
        "Task work"
    )


# ------------------------------------------------ folders by handle, size limits, the loop


def _blob(content: bytes) -> tuple[str, bytes]:
    """A loose blob's name and its compressed file."""
    return _hash(content), zlib.compress(b"blob %d\0" % len(content) + content)


def test_a_fan_out_folder_swapped_for_a_link_mid_walk_is_never_followed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The turn can still write its quarantine while Raticode walks it. Right after
    Raticode looks at a fan-out folder, the turn swaps it for a link to another
    repository's objects, which the turn can't read but the backend can: nothing from
    there is copied in."""
    common, _project = _repository(tmp_path)
    secret_repo = tmp_path / "secret"
    _git("init", "-q", str(secret_repo))
    secret, secret_file = _blob(b"another project's secret\n")
    _plant(secret_repo / ".git" / "objects", secret, secret_file)
    quarantine = git_quarantine.start(tmp_path / "scratch", [common])
    assert quarantine is not None
    # The turn's own object, in the fan-out folder the secret's name needs.
    fan_out = quarantine.folder / secret[:2]
    fan_out.mkdir()
    (fan_out / "keep").write_text("x\n")
    swapped: list[str] = []

    def swap() -> None:
        if not swapped and fan_out.is_dir() and not fan_out.is_symlink():
            fan_out.rename(quarantine.folder / "moved")
            fan_out.symlink_to(secret_repo / ".git" / "objects" / secret[:2])
            swapped.append(secret[:2])

    real_is_folder, real_listdir = git_quarantine._is_folder, os.listdir

    def is_folder_then_swap(path: Path) -> bool:
        # A walk that checks the folder by its path, then lists it by that path.
        answer = real_is_folder(path)
        if Path(path) == fan_out:
            swap()
        return answer

    def listdir_then_swap(path: object = ".") -> list[str]:
        # A walk that lists the quarantine by handle, then opens each folder from it.
        names: list[str] = real_listdir(path)  # type: ignore[arg-type]
        if isinstance(path, int) and secret[:2] in names:
            swap()
        return names

    monkeypatch.setattr(git_quarantine, "_is_folder", is_folder_then_swap)
    monkeypatch.setattr(os, "listdir", listdir_then_swap)
    before = _shared_files(common)

    result = quarantine.copy_back()

    assert swapped == [secret[:2]]
    assert not _loose(common, secret).exists()
    assert _git("--git-dir", str(common), "cat-file", "-e", secret, check=False) == ""
    assert result.copied == 0
    assert result.refused == [f"{secret[:2]}: it is a link, which is never followed"]
    assert _shared_files(common) == before
    # The link goes with the quarantine; what it named stays.
    assert not quarantine.folder.exists()
    assert (secret_repo / ".git" / "objects" / secret[:2] / secret[2:]).is_file()


def _files_made_under(monkeypatch: pytest.MonkeyPatch, folder: Path) -> list[str]:
    """Each file a copy-back creates under ``folder``, by path, as it is opened."""
    made: list[str] = []
    real_open = os.open

    def recording_open(path: object, flags: int, *args: object, **kwargs: object) -> int:
        if flags & os.O_CREAT and not isinstance(path, int):
            target = Path(os.fsdecode(path))  # type: ignore[arg-type]
            if target.is_absolute() and target.is_relative_to(folder):
                made.append(str(target))
        return real_open(path, flags, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "open", recording_open)
    return made


def test_a_sparse_loose_object_past_the_size_limit_is_refused_without_being_copied(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A sparse file takes no disk in the turn's folder, but a copy of it would write
    its whole size beside the shared objects. Its size is read before any copy."""
    common, _project = _repository(tmp_path)
    quarantine = git_quarantine.start(tmp_path / "scratch", [common])
    assert quarantine is not None
    limit = git_quarantine.MAX_OBJECT_BYTES
    assert limit == 512 << 20
    name = "ab" + "c" * 38
    sparse = _plant(quarantine.folder, name, b"")
    os.truncate(sparse, limit + 1)
    before = _shared_files(common)
    made = _files_made_under(monkeypatch, common / "objects")

    result = quarantine.copy_back()

    assert result.copied == 0
    assert result.refused == [
        f"{name}: its file is {limit + 1} bytes, over the 512 MiB limit for one object"
    ]
    assert made == []
    assert _shared_files(common) == before
    # The repository's own commit lands in objects/ab about one run in 256; only the
    # refused object must be absent.
    assert not (common / "objects" / "ab" / name[2:]).exists()
    assert not quarantine.folder.exists()


def test_a_loose_object_whose_header_passes_the_limit_is_refused_before_inflating(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A small file can inflate to gigabytes; its header's size is checked first."""
    common, _project = _repository(tmp_path)
    quarantine = git_quarantine.start(tmp_path / "scratch", [common])
    assert quarantine is not None
    claimed = 1 << 30
    stream = zlib.compressobj()
    bomb = stream.compress(b"blob %d\0" % claimed)
    zeros = b"\0" * (1 << 20)
    bomb += b"".join(stream.compress(zeros) for _ in range(64)) + stream.flush()
    assert len(bomb) < git_quarantine.MAX_OBJECT_BYTES // 1000
    name = "cd" + "e" * 38
    _plant(quarantine.folder, name, bomb)
    inflated: list[int] = []
    real_inflate = git_quarantine._inflate

    def counting_inflate(handle: object) -> Iterator[bytes]:
        for data in real_inflate(handle):  # type: ignore[arg-type]
            inflated.append(len(data))
            yield data

    monkeypatch.setattr(git_quarantine, "_inflate", counting_inflate)

    result = quarantine.copy_back()

    assert result.refused == [
        f"{name}: its header gives 1 GiB, over the 512 MiB limit for one object"
    ]
    assert sum(inflated) <= 1 << 16
    assert not _loose(common, name).exists()


def test_a_pack_past_its_limit_and_objects_past_the_turns_limit_are_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    common, project = _repository(tmp_path)
    quarantine = git_quarantine.start(tmp_path / "scratch", [common])
    assert quarantine is not None
    with _shared_objects_read_only(common):
        _commit_in_quarantine(project, quarantine, "one.txt")
        _git("-C", str(project), "repack", "-q", "-a", "-d", "-l", env=quarantine.environment())
    (pack,) = sorted((quarantine.folder / "pack").glob("*.pack"))
    pack_size = pack.stat().st_size
    first, first_file = _blob(b"first\n")
    second, second_file = _blob(b"second\n")
    _plant(quarantine.folder, first, first_file)
    _plant(quarantine.folder, second, second_file)
    loose = sorted([(first, first_file), (second, second_file)])
    monkeypatch.setattr(git_quarantine, "MAX_PACK_BYTES", 64)
    # Room for the first loose object only.
    monkeypatch.setattr(git_quarantine, "MAX_QUARANTINE_BYTES", len(loose[0][1]) + 1)
    before = _shared_files(common)
    made = _files_made_under(monkeypatch, common / "objects" / "pack")

    result = quarantine.copy_back()

    assert result.copied == 1
    assert _loose(common, loose[0][0]).is_file()
    assert result.refused == [
        f"{loose[1][0]}: it would take the turn's new objects past the"
        f" {len(loose[0][1]) + 1} bytes limit for one turn",
        f"pack {pack.name}: it is {pack_size} bytes, over the 64 bytes limit for one pack",
    ]
    assert made == []
    assert not list((common / "objects").glob("tmp_raticode_*"))
    assert set(_shared_files(common)) - set(before) == {f"{loose[0][0][:2]}/{loose[0][0][2:]}"}


def test_a_turns_copy_back_runs_off_the_event_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A big pack's check takes minutes: other requests are served meanwhile, and a turn
    cancelled while it waits still lets it finish before it stops."""
    import asyncio
    import threading

    from gofer.ui import chat

    started, release = threading.Event(), threading.Event()
    finished: list[str] = []

    def blocking_copy_back(self: git_quarantine.ObjectQuarantine) -> object:
        started.set()
        assert release.wait(5), "copy_back was never released"
        finished.append(self.folder.name)
        return git_quarantine.CopyBackResult()

    monkeypatch.setattr(git_quarantine.ObjectQuarantine, "copy_back", blocking_copy_back)

    async def wait_until_started() -> None:
        while not started.is_set():
            await asyncio.sleep(0.01)

    async def main() -> None:
        quarantine = git_quarantine.ObjectQuarantine(tmp_path / "first", ())
        finishing = asyncio.ensure_future(chat._finish_quarantine(quarantine))
        await asyncio.wait_for(wait_until_started(), 5)
        # Another request completes while the copy-back is still running.
        served = await asyncio.wait_for(asyncio.sleep(0.05, result="served"), 2)
        assert served == "served"
        assert not finishing.done() and finished == []
        release.set()
        await asyncio.wait_for(finishing, 5)
        assert finished == ["first"]

        started.clear()
        release.clear()
        stopped = git_quarantine.ObjectQuarantine(tmp_path / "stopped", ())
        stopping = asyncio.ensure_future(chat._finish_quarantine(stopped))
        await asyncio.wait_for(wait_until_started(), 5)
        stopping.cancel()
        await asyncio.sleep(0.05)
        # Cancelled, it still waits for the objects to be in before it stops.
        assert not stopping.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(stopping, 5)
        assert finished == ["first", "stopped"]

    asyncio.run(asyncio.wait_for(main(), 30))


def test_copy_backs_into_one_repository_take_turns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading
    import time

    common, project = _repository(tmp_path)
    first = git_quarantine.start(tmp_path / "scratch", [common])
    second = git_quarantine.start(tmp_path / "scratch", [common])
    assert first is not None and second is not None
    _commit_in_quarantine(project, first, "one.txt")
    _plant(second.folder, *_blob(b"second\n"))
    inside, most = [0], [0]
    count = threading.Lock()
    real_copy_into = git_quarantine._copy_into

    def slow_copy_into(*args: object) -> None:
        with count:
            inside[0] += 1
            most[0] = max(most[0], inside[0])
        time.sleep(0.3)
        try:
            real_copy_into(*args)  # type: ignore[arg-type]
        finally:
            with count:
                inside[0] -= 1

    monkeypatch.setattr(git_quarantine, "_copy_into", slow_copy_into)
    results: list[git_quarantine.CopyBackResult] = []
    workers = [
        threading.Thread(target=lambda q=q: results.append(q.copy_back())) for q in (first, second)
    ]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(30)

    assert most == [1]
    assert sorted(result.copied for result in results) == [1, 3]
    assert all(result.refused == [] for result in results)
    assert _fsck(common) == ""
