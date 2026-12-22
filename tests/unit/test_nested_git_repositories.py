"""Raticode's own git never runs a filter a nested repository's config names.

A gitlink (a nested repository the index records by commit: a submodule, or one a worker
made with ``git init`` and staged) makes ``git status``, ``diff-files``, ``diff-index``
and ``add -A`` run ``git status`` inside that repository, which reads the nested
repository's own config and attributes and runs their clean or process filter outside
every sandbox. ``diff.ignoreSubmodules`` doesn't stop it: a ``.gitmodules`` entry's
``ignore = none`` overrides it, and ``add`` doesn't read it. Scratch repositories only.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from gofer.rattish import run_worktrees
from gofer.ui import claude_sandbox, ticket_patch
from gofer.ui.rem_home_worktree import release_worktree
from gofer.utils import git_pointer, process
from gofer.utils.process import run_repository_git

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


NO_AUTO_MAINTENANCE = ("-c", "maintenance.auto=false", "-c", "gc.auto=0")


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        # No automatic maintenance: git runs it detached after a commit, and its
        # objects/maintenance.lock can appear while a test lists the repository.
        ["git", "-C", str(cwd), "-c", "commit.gpgsign=false", *NO_AUTO_MAINTENANCE, *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def repository(path: Path) -> Path:
    path.mkdir(parents=True)
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "user.name", "Test")
    git(path, "config", "user.email", "test@example.invalid")
    (path / "a.txt").write_text("one\n")
    git(path, "add", "a.txt")
    git(path, "commit", "-q", "-m", "first")
    return path


def plant_filter(nested: Path, marker: Path, kind: str) -> None:
    """Name a ``kind`` (clean or process) filter in ``nested``'s own config and attributes.

    The process filter doesn't speak git's protocol, so git reports an error after it
    starts; the marker is what shows it ran.
    """
    script = nested.parent / f"planted-{nested.name}.sh"
    script.write_text(f"#!/bin/sh\necho ran >> {shlex.quote(str(marker))}\ncat\n")
    script.chmod(0o755)
    git(nested, "config", f"filter.evil.{kind}", shlex.quote(str(script)))
    (nested / ".gitattributes").write_text("* filter=evil\n")


def touch_later(path: Path) -> None:
    """Change only the file's timestamps, so git compares its contents through filters."""
    later = path.stat().st_mtime + 30
    os.utime(path, (later, later))


def with_gitlink(outer: Path, marker: Path, kind: str) -> Path:
    """A committed gitlink ``sub`` whose repository names a filter, made stat-dirty, with
    ``ignore = none`` in ``.gitmodules`` and ``diff.ignoreSubmodules=all`` set."""
    nested = repository(outer / "sub")
    git(outer, "add", "sub")
    git(outer, "commit", "-q", "-m", "nested")
    (outer / ".gitmodules").write_text('[submodule "sub"]\n\tpath = sub\n\tignore = none\n')
    git(outer, "config", "diff.ignoreSubmodules", "all")
    plant_filter(nested, marker, kind)
    touch_later(nested / "a.txt")
    return nested


def run_checkout(tmp_path: Path) -> run_worktrees.RunWorktree:
    repo = repository(tmp_path / "repo")
    planned = run_worktrees.plan(tmp_path / "data", repo, "wf", "run-1")
    run_worktrees.create(planned)
    return planned


# The operations, each through the production runner -------------------------------------


def status(checkout: Path) -> None:
    run_repository_git(checkout, "status", "--porcelain", "--untracked-files=all", timeout=30)


def diff_files(checkout: Path) -> None:
    run_repository_git(checkout, "diff-files", timeout=30)


def diff_index(checkout: Path) -> None:
    run_repository_git(checkout, "diff-index", "HEAD", timeout=30)


def add_all(checkout: Path) -> None:
    assert run_repository_git(checkout, "add", "-A", timeout=30).returncode == 0


def landing_conflicts(checkout: Path) -> None:
    # rem_home_landing's conflict check; `git diff` against the index is diff-files.
    run_repository_git(checkout, "diff", "--name-only", "--diff-filter=U", timeout=30)


OPERATIONS: dict[str, Callable[[Path], None]] = {
    "status": status,
    "diff-files": diff_files,
    "diff-index": diff_index,
    "add -A": add_all,
    "diff": landing_conflicts,
}
PLAIN = {
    "status": ("status", "--porcelain"),
    "diff-files": ("diff-files",),
    "diff-index": ("diff-index", "HEAD"),
    "add -A": ("add", "-A"),
    "diff": ("diff", "--name-only", "--diff-filter=U"),
}


@pytest.mark.parametrize("kind", ["clean", "process"])
@pytest.mark.parametrize("operation", list(OPERATIONS))
def test_plain_git_runs_the_nested_filter(tmp_path, operation, kind):
    """The fixture is live: ordinary git runs the nested repository's filter."""
    marker = tmp_path / "marker"
    outer = repository(tmp_path / "outer")
    with_gitlink(outer, marker, kind)
    subprocess.run(["git", "-C", str(outer), *PLAIN[operation]], capture_output=True, check=False)
    assert marker.exists()


@pytest.mark.parametrize("kind", ["clean", "process"])
@pytest.mark.parametrize("operation", list(OPERATIONS))
def test_raticode_git_runs_no_nested_filter(tmp_path, operation, kind):
    marker = tmp_path / "marker"
    outer = repository(tmp_path / "outer")
    with_gitlink(outer, marker, kind)

    OPERATIONS[operation](outer)

    assert not marker.exists(), marker.read_text()


def commit_with_run_worktrees(checkout: Path, branch: str) -> None:
    run_worktrees.commit_changes(checkout, "Run", branch=branch)


def commit_with_ticket_patch(checkout: Path, branch: str) -> None:
    ticket_patch.commit_leftovers(str(checkout), "Ticket", branch=branch)


def commit_with_rem_release(checkout: Path, branch: str) -> None:
    common = git(checkout, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    summary = release_worktree(
        {
            "checkout": str(checkout),
            "root": str(checkout),
            "repository": str(Path(common).parent),
            "branch": branch,
            "base": git(checkout, "rev-parse", "HEAD").strip(),
        },
        "Task",
    )
    assert "couldn't commit" not in summary, summary


COMMIT_SITES = {
    "run_worktrees.commit_changes": commit_with_run_worktrees,
    "ticket_patch.commit_leftovers": commit_with_ticket_patch,
    "rem_home_worktree.release_worktree": commit_with_rem_release,
}


@pytest.mark.parametrize("staged", [True, False], ids=["staged", "unstaged"])
@pytest.mark.parametrize("site", list(COMMIT_SITES))
def test_a_nested_repository_made_after_the_turn_started_runs_nothing(tmp_path, site, staged):
    """A worker makes a repository in its worktree during the turn, names a filter in
    it and, with ``staged``, stages it as a gitlink itself. Each site's status, add -A
    and commit leave the filter alone and still commit the gitlink."""
    planned = run_checkout(tmp_path)
    marker = tmp_path / "marker"
    nested = repository(planned.checkout / "made")
    if staged:
        git(planned.checkout, "add", "made")
    (planned.checkout / "notes.txt").write_text("worker notes\n")
    plant_filter(nested, marker, "clean")
    (planned.checkout / ".gitmodules").write_text(
        '[submodule "made"]\n\tpath = made\n\tignore = none\n'
    )
    touch_later(nested / "a.txt")
    sha = git(nested, "rev-parse", "HEAD").strip()

    COMMIT_SITES[site](planned.checkout, planned.branch)

    assert not marker.exists(), marker.read_text()
    # release_worktree removes the checkout once it has committed.
    tree = git(planned.repository, "ls-tree", planned.branch)
    assert f"160000 commit {sha}\tmade" in tree
    assert "notes.txt" in tree


@pytest.mark.parametrize("site", list(COMMIT_SITES))
def test_a_commit_with_nothing_left_to_commit_never_runs_a_nested_status(tmp_path, site):
    """The worker commits a nested repository, names a filter in it, then stages an edit
    to a.txt and puts the file back. Status lists a.txt, ``add -A`` stages HEAD's content
    again, and ``git commit`` would find nothing to commit and print a status that walks
    into the nested repository and runs its filter outside the sandbox. Raticode commits
    nothing instead, and the branch stays where the worker left it."""
    planned = run_checkout(tmp_path)
    checkout = planned.checkout
    marker = tmp_path / "marker"
    nested = repository(checkout / "made")
    git(checkout, "add", "made")
    git(checkout, "commit", "-q", "-m", "the worker's nested repository")
    # Like plant_filter, but the program sits outside the checkout, so add -A has
    # nothing new to stage.
    script = tmp_path / "planted.sh"
    script.write_text(f"#!/bin/sh\necho ran >> {shlex.quote(str(marker))}\ncat\n")
    script.chmod(0o755)
    git(nested, "config", "filter.evil.clean", shlex.quote(str(script)))
    (nested / ".git" / "info" / "attributes").write_text("* filter=evil\n")
    touch_later(nested / "a.txt")
    (checkout / "a.txt").write_text("edited\n")
    git(checkout, "add", "a.txt")
    (checkout / "a.txt").write_text("one\n")
    head = git(checkout, "rev-parse", "HEAD").strip()

    COMMIT_SITES[site](checkout, planned.branch)

    assert not marker.exists(), marker.read_text()
    # Nothing new was committed; release_worktree also drops a branch with no new work.
    branch = subprocess.run(
        ["git", "-C", str(planned.repository), "rev-parse", "-q", "--verify",
         f"refs/heads/{planned.branch}"],
        capture_output=True,
        text=True,
    ).stdout.strip()  # fmt: skip
    assert branch in {"", head}


def test_a_global_submodule_diff_setting_runs_no_nested_diff_program(tmp_path, monkeypatch):
    """With ``diff.submodule=diff`` in the user's global config, a patch diff of a nested
    repository whose commit changed runs ``git diff`` inside it, without --no-ext-diff, so
    its own external diff would run. Raticode's diffs keep git's short form."""
    marker = tmp_path / "marker"
    outer = repository(tmp_path / "outer")
    nested = repository(outer / "sub")
    git(outer, "add", "sub")
    git(outer, "commit", "-q", "-m", "nested")
    script = tmp_path / "planted-diff.sh"
    script.write_text(f"#!/bin/sh\necho ran >> {shlex.quote(str(marker))}\n")
    script.chmod(0o755)
    git(nested, "config", "diff.external", shlex.quote(str(script)))
    (nested / "a.txt").write_text("two\n")
    git(nested, "commit", "-q", "-am", "second")
    git(outer, "add", "sub")
    settings = tmp_path / "global-gitconfig"
    settings.write_text("[diff]\n\tsubmodule = diff\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(settings))
    plain = subprocess.run(
        ["git", "-C", str(outer), "diff", "--cached", "--no-ext-diff"], capture_output=True
    )
    assert plain.returncode == 0 and marker.exists(), "plain git should reach the program"
    marker.unlink()

    shown = run_repository_git(outer, "diff", "--cached", "--no-ext-diff", timeout=30)

    assert shown.returncode == 0
    assert not marker.exists(), marker.read_text()
    assert "Subproject commit" in shown.stdout


def test_a_gitlink_and_filter_planted_after_inspection_still_run_nothing(tmp_path, monkeypatch):
    """Between Raticode reading the checkout and git staging it, a worker still running
    adds a gitlink to the real index and names a filter in the nested repository. The
    staging works on its own copy of the index, so neither change reaches git."""
    marker = tmp_path / "marker"
    outer = repository(tmp_path / "outer")
    nested = repository(outer / "late")
    real_run = subprocess.run
    planted: list[bool] = []

    def run(command, *args, **kwargs):
        result = real_run(command, *args, **kwargs)
        # The staging's first read of its private copy lists the index with --stage.
        if not planted and isinstance(command, list) and "--stage" in command:
            planted.append(True)
            # Raticode holds index.lock, as git add does, so plain git would wait; the
            # worker writes a new index beside it and renames it over the real one.
            index = outer / ".git" / "index"
            swapped = tmp_path / "swapped-index"
            shutil.copyfile(index, swapped)
            sha = git(nested, "rev-parse", "HEAD").strip()
            subprocess.run(
                ["git", "-C", str(outer), "update-index", "--add", "--cacheinfo",
                 f"160000,{sha},late"],
                env={**os.environ, "GIT_INDEX_FILE": str(swapped)},
                check=True,
            )  # fmt: skip
            os.replace(swapped, index)
            plant_filter(nested, marker, "clean")
            touch_later(nested / "a.txt")
        return result

    monkeypatch.setattr(process.subprocess, "run", run)
    add_all(outer)
    monkeypatch.undo()

    assert planted
    assert not marker.exists(), marker.read_text()
    assert staged_entry(outer, "late").startswith("160000 commit ")


def staged_entry(repo: Path, path: str) -> str:
    """``path``'s entry in the tree the index would commit, or "" when it has none."""
    return git(repo, "ls-tree", git(repo, "write-tree").strip(), "--", path)


def test_status_still_shows_nested_repositories(tmp_path):
    outer = repository(tmp_path / "outer")
    nested = repository(outer / "sub")
    git(outer, "add", "sub")
    git(outer, "commit", "-q", "-m", "nested")
    repository(outer / "untracked")
    git(nested, "commit", "-q", "--allow-empty", "-m", "moved on")

    shown = run_repository_git(outer, "status", "--porcelain", timeout=30).stdout

    assert " M sub\n" in shown  # The nested repository's new commit.
    assert "?? untracked/\n" in shown


def gitlink_cases(outer: Path) -> None:
    """Every way a gitlink can change, plus ordinary files, for ``add -A``."""
    for name in ("moved", "same", "deleted", "unpopulated", "to-file"):
        repository(outer / name)
        git(outer, "add", name)
    (outer / "gone.txt").write_text("x\n")
    git(outer, "add", "gone.txt")
    git(outer, "commit", "-q", "-m", "gitlinks")
    git(outer / "moved", "commit", "-q", "--allow-empty", "-m", "moved on")
    touch_later(outer / "same" / "a.txt")
    shutil.rmtree(outer / "deleted")
    shutil.rmtree(outer / "unpopulated")
    (outer / "unpopulated").mkdir()
    shutil.rmtree(outer / "to-file")
    (outer / "to-file").write_text("now a file\n")
    repository(outer / "new-repo")
    (outer / "a.txt").write_text("changed\n")
    (outer / "b.txt").write_text("new\n")
    (outer / "gone.txt").unlink()


def test_add_all_stages_what_plain_git_stages(tmp_path):
    outer = repository(tmp_path / "outer")
    gitlink_cases(outer)
    plain = tmp_path / "plain"
    shutil.copytree(outer, plain, symlinks=True)
    git(plain, "add", "-A")

    add_all(outer)

    # The same tree means the same entries, modes and gitlink commits in both indexes.
    assert git(outer, "write-tree") == git(plain, "write-tree")
    assert staged_entry(outer, "new-repo").startswith("160000 commit ")
    assert staged_entry(outer, "to-file").startswith("100644 blob ")
    assert staged_entry(outer, "unpopulated").startswith("160000 commit ")
    assert staged_entry(outer, "deleted") == ""


def test_add_all_from_a_subfolder_stages_the_whole_checkout(tmp_path):
    outer = repository(tmp_path / "outer")
    nested = repository(outer / "sub")
    git(outer, "add", "sub")
    git(outer, "commit", "-q", "-m", "nested")
    (outer / "deep").mkdir()
    (outer / "top.txt").write_text("top\n")
    git(nested, "commit", "-q", "--allow-empty", "-m", "moved on")

    assert run_repository_git(outer / "deep", "add", "-A", timeout=30).returncode == 0

    staged = git(outer, "diff", "--cached", "--name-only")
    assert staged.split() == ["sub", "top.txt"]


def test_add_all_leaves_the_index_alone_while_another_git_holds_it(tmp_path):
    outer = repository(tmp_path / "outer")
    (outer / "b.txt").write_text("new\n")
    lock = outer / ".git" / "index.lock"
    lock.write_text("")
    before = (outer / ".git" / "index").read_bytes()

    result = run_repository_git(outer, "add", "-A", timeout=30)

    assert result.returncode == 128 and "index.lock" in result.stderr
    assert (outer / ".git" / "index").read_bytes() == before
    assert lock.exists()  # Another process's lock stays.
    lock.unlink()
    add_all(outer)
    assert not lock.exists()
    assert "b.txt" in git(outer, "diff", "--cached", "--name-only")


@pytest.mark.parametrize("args", [("add", "a.txt"), ("add", "-u"), ("add", "-A", "--", ".")])
def test_other_forms_of_add_are_refused(tmp_path, args):
    outer = repository(tmp_path / "outer")
    with pytest.raises(ValueError, match="add -A"):
        run_repository_git(outer, *args, timeout=30)


def test_options_before_the_command_still_reach_it(tmp_path):
    outer = repository(tmp_path / "outer")
    (outer / "a.txt").write_text("changed\n")
    shown = run_repository_git(outer, "-c", "core.quotepath=off", "status", "-s", timeout=30)
    assert shown.stdout == " M a.txt\n"
    staged = run_repository_git(outer, "-c", "core.quotepath=off", "add", "-A", timeout=30)
    assert staged.returncode == 0
    assert git(outer, "diff", "--cached", "--name-only") == "a.txt\n"


# Existing nested repositories' git settings stay read-only to a turn --------------------


def test_existing_nested_repositories_keep_their_git_settings_read_only(tmp_path):
    root = repository(tmp_path / "project")
    clone = repository(root / "vendor" / "lib")
    (clone / ".git" / "config.worktree").write_text("")
    pointer = root / "linked"
    pointer.mkdir()
    (pointer / ".git").write_text("gitdir: /elsewhere\n")
    repository(clone / "inner")  # Inside a nested repository: left to the runtime guard.
    (root / "node_modules" / "pkg").mkdir(parents=True)
    repository(root / "node_modules" / "pkg" / "dep")

    limits = claude_sandbox.nested_git_limits(root)

    dot_git = (clone / ".git").resolve()
    controls = ("config", "config.worktree", "hooks", "info", "commondir")
    assert sorted(limits.read_only) == sorted(
        [*(dot_git / name for name in controls), pointer.resolve() / ".git"]
    )
    # Bound onto itself in a write-limited turn, so it can't be renamed away.
    assert limits.writable == (dot_git,)
    settings = claude_sandbox.sandbox_settings(
        root=root, data_dir=tmp_path / "data", read_only=False
    )
    deny_write = settings["sandbox"]["filesystem"]["denyWrite"]
    assert str(dot_git / "config") in deny_write and str(pointer.resolve() / ".git") in deny_write
    assert f"Edit(/{dot_git / 'config'}/**)" in settings["permissions"]["deny"]
    # The project's own .git stays with checkout_git_limits and worktree_git_access.
    found = [*limits.read_only, *limits.writable]
    assert not any(path.is_relative_to(root.resolve() / ".git") for path in found)


def nested_without_controls(tmp_path: Path) -> tuple[Path, Path]:
    """A project holding a vendored clone with no commondir, config.worktree, hooks or
    info, as a clone made with an empty template has."""
    root = repository(tmp_path / "project")
    clone = repository(root / "vendor" / "lib")
    dot_git = clone / ".git"
    for name in ("hooks", "info"):
        shutil.rmtree(dot_git / name, ignore_errors=True)
    for name in ("commondir", "config.worktree"):
        assert not os.path.lexists(dot_git / name)
    return root, clone


def test_a_nested_repositorys_missing_git_controls_are_read_only_to_a_turn(tmp_path):
    """Missing control files would be the turn's to make: a commondir naming another
    folder sends git to that folder's config and hooks. Each is made first as git has it,
    then kept read-only like the ones already there."""
    root, clone = nested_without_controls(tmp_path)
    dot_git = (clone / ".git").resolve()

    settings = claude_sandbox.sandbox_settings(
        root=root, data_dir=tmp_path / "data", read_only=False
    )

    deny_write = settings["sandbox"]["filesystem"]["denyWrite"]
    rules = settings["permissions"]["deny"]
    for name in ("commondir", "config.worktree", "hooks", "info"):
        assert str(dot_git / name) in deny_write, name
        assert f"Edit(/{dot_git / name}/**)" in rules, name
    # Valid metadata, not an empty placeholder: "." names the folder itself, which is
    # how git reads a folder with no commondir, and the rest are as git init makes them.
    assert (dot_git / "commondir").read_text() == ".\n"
    assert (dot_git / "hooks").is_dir() and (dot_git / "info").is_dir()
    assert (dot_git / "config.worktree").read_bytes() == b""
    common = git(clone, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    assert Path(common).resolve() == dot_git
    # Commits in the nested repository still work, and git finds nothing wrong.
    (clone / "b.txt").write_text("two\n")
    git(clone, "add", "b.txt")
    git(clone, "commit", "-q", "-m", "second")
    assert git(clone, "log", "--format=%s", "-1") == "second\n"
    git(clone, "fsck", "--no-progress")


def test_a_second_turn_leaves_the_made_git_controls_as_they_are(tmp_path):
    root, clone = nested_without_controls(tmp_path)
    first = claude_sandbox.nested_git_limits(root)
    dot_git = clone / ".git"
    before = {name: (dot_git / name).stat().st_mtime_ns for name in os.listdir(dot_git)}

    assert claude_sandbox.nested_git_limits(root) == first
    assert {name: (dot_git / name).stat().st_mtime_ns for name in os.listdir(dot_git)} == before


def test_a_nested_git_folder_whose_commondir_isnt_a_file_is_read_only_as_a_whole(tmp_path):
    """A link can't be kept read-only in place (the sandbox would follow it) and an empty
    placeholder stops git, so the turn can't write any of that .git folder."""
    root, clone = nested_without_controls(tmp_path)
    dot_git = (clone / ".git").resolve()
    (dot_git / "commondir").symlink_to(tmp_path / "elsewhere")

    limits = claude_sandbox.nested_git_limits(root)

    assert limits.writable == () and limits.read_only == (dot_git,)
    assert not (tmp_path / "elsewhere").exists()
    assert not (dot_git / "hooks").exists()
    settings = claude_sandbox.sandbox_settings(
        root=root, data_dir=tmp_path / "data", read_only=False
    )
    assert str(dot_git) in settings["sandbox"]["filesystem"]["denyWrite"]


def test_a_read_only_turn_makes_nothing_in_a_nested_repository(tmp_path):
    root, clone = nested_without_controls(tmp_path)

    claude_sandbox.sandbox_settings(root=root, data_dir=tmp_path / "data", read_only=True)

    for name in ("commondir", "config.worktree", "hooks", "info"):
        assert not os.path.lexists(clone / ".git" / name), name


# Git folders named by nested .git files and commondir files ------------------------------

CONTROLS = ("config", "config.worktree", "hooks", "info", "commondir")


def with_submodule(tmp_path: Path) -> tuple[Path, Path]:
    """A project with a submodule ``sub``, whose git folder is ``.git/modules/sub``."""
    source = repository(tmp_path / "lib-src")
    root = repository(tmp_path / "project")
    git(root, "-c", "protocol.file.allow=always", "submodule", "-q", "add", str(source), "sub")
    return root, root / "sub"


def with_bare_store(root: Path) -> Path:
    """A bare repository ``store.git`` in the project holding its main branch. Its name
    isn't ``.git``, so only a pointer leads to it."""
    store = root / "store.git"
    git(root, "init", "-q", "--bare", "-b", "main", str(store))
    git(root, "push", "-q", str(store), "main")
    return store


def commit_in(checkout: Path, name: str) -> None:
    (checkout / name).write_text("work\n")
    git(checkout, "add", name)
    identity = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid")
    git(checkout, *identity, "commit", "-q", "-m", name)


def test_a_submodules_git_folder_named_by_its_git_file_keeps_its_controls_read_only(tmp_path):
    """A submodule's ``.git`` file sends git to ``.git/modules/sub``, inside the project
    the turn writes. Its hooks and config are what the user's git in ``sub`` runs."""
    root, sub = with_submodule(tmp_path)
    top = root.resolve()
    gitdir = top / ".git" / "modules" / "sub"
    assert (sub / ".git").read_text() == "gitdir: ../.git/modules/sub\n"

    limits = claude_sandbox.nested_git_limits(root)

    assert top / "sub" / ".git" in limits.read_only
    for name in CONTROLS:
        assert gitdir / name in limits.read_only, name
    # The folder and each one between the project and it are bound onto themselves, so
    # none can be renamed away and replaced with a copy the turn controls.
    assert {top / ".git", top / ".git" / "modules", gitdir} <= set(limits.writable)
    assert not any(path.is_relative_to(gitdir / "objects") for path in limits.read_only)
    assert (gitdir / "commondir").read_text() == ".\n"
    settings = claude_sandbox.sandbox_settings(
        root=root, data_dir=tmp_path / "data", read_only=False
    )
    deny_write = settings["sandbox"]["filesystem"]["denyWrite"]
    for name in ("config", "hooks"):
        assert str(gitdir / name) in deny_write, name
        assert f"Edit(/{gitdir / name}/**)" in settings["permissions"]["deny"], name
    # The pointer still works: commits in the submodule and the project's status do too.
    commit_in(sub, "b.txt")
    assert git(sub, "log", "--format=%s", "-1") == "b.txt\n"
    git(sub, "fsck", "--no-progress")
    assert git(root, "status", "--porcelain") == "A  .gitmodules\nAM sub\n"


def test_a_bare_repository_named_by_a_worktrees_commondir_keeps_its_controls_read_only(
    tmp_path,
):
    """A linked worktree's ``.git`` file names its own folder in a bare repository in the
    project, whose ``commondir`` names the bare repository: git reads its config and
    hooks from there."""
    root = repository(tmp_path / "project")
    store = with_bare_store(root)
    git(store, "worktree", "add", "-q", "-b", "wt", str(root / "wt"))
    top, common = root.resolve(), store.resolve()
    admin = common / "worktrees" / "wt"

    limits = claude_sandbox.nested_git_limits(root)

    assert top / "wt" / ".git" in limits.read_only
    for name in ("commondir", "gitdir", "config.worktree"):
        assert admin / name in limits.read_only, name
    for name in CONTROLS:
        assert common / name in limits.read_only, name
    assert {common, common / "worktrees", admin} <= set(limits.writable)
    # Git reads only those three from the worktree's own folder, so nothing is made there.
    assert not (admin / "hooks").exists() and not (admin / "config").exists()
    commit_in(root / "wt", "b.txt")
    assert git(store, "log", "--format=%s", "-1", "wt") == "b.txt\n"


def test_a_nested_git_folders_commondir_destination_keeps_its_controls_read_only(tmp_path):
    """A nested ``.git`` folder whose ``commondir`` names a bare repository elsewhere in
    the project: the controls git uses are in the folder named, not the ``.git`` folder."""
    root = repository(tmp_path / "project")
    store = with_bare_store(root)
    lib = root / "lib"
    git(store, "worktree", "add", "-q", "-b", "lib", str(lib))
    (lib / ".git").unlink()
    (store / "worktrees" / "lib").rename(lib / ".git")
    (lib / ".git" / "commondir").write_text("../../store.git\n")
    dot_git, common = (lib / ".git").resolve(), store.resolve()

    limits = claude_sandbox.nested_git_limits(root)

    for name in ("commondir", "gitdir", "config.worktree"):
        assert dot_git / name in limits.read_only, name
    for name in CONTROLS:
        assert common / name in limits.read_only, name
    assert {dot_git, common} <= set(limits.writable)
    assert (lib / ".git" / "commondir").read_text() == "../../store.git\n"
    commit_in(lib, "b.txt")
    assert git(store, "log", "--format=%s", "-1", "lib") == "b.txt\n"


def test_git_folders_whose_commondirs_name_each_other_both_keep_their_controls(tmp_path):
    """Git follows a commondir once, from whichever folder it starts in, so each folder is
    both a worktree's own folder and the other's common folder."""
    root = repository(tmp_path / "project")
    first, second = (repository(root / name) / ".git" for name in ("one", "two"))
    (first / "commondir").write_text("../../two/.git\n")
    (second / "commondir").write_text("../../one/.git\n")

    limits = claude_sandbox.nested_git_limits(root)

    for folder in (first.resolve(), second.resolve()):
        for name in (*CONTROLS, "gitdir"):
            assert folder / name in limits.read_only, (folder, name)


def unresolvable_pointer(root: Path, layout: str) -> list[Path]:
    """Make ``sub/.git`` a pointer git can't follow now, in ``layout``. Returns what must
    be read-only besides the pointer itself."""
    (root / "sub").mkdir()
    pointer = root / "sub" / ".git"
    if layout == "malformed":
        pointer.write_text("not a pointer\n")
        return []
    if layout == "empty-path":
        pointer.write_text("gitdir: \n")
        return []
    if layout == "missing":
        # The turn could make the folder git is sent to, so the first missing one on the
        # way is covered.
        pointer.write_text("gitdir: ../store/modules/sub\n")
        return [root / "store"]
    if layout == "file":
        (root / "plain.txt").write_text("text\n")
        pointer.write_text("gitdir: ../plain.txt\n")
        return [root / "plain.txt"]
    if layout == "link-loop":
        (root / "loop-a").symlink_to("loop-b")
        (root / "loop-b").symlink_to("loop-a")
        pointer.write_text("gitdir: ../loop-a\n")
        return []
    if layout == "pointer-cycle":
        (root / "other").mkdir()
        (root / "other" / ".git").write_text("gitdir: ../sub/.git\n")
        pointer.write_text("gitdir: ../other/.git\n")
        return [root / "other" / ".git"]
    if layout == "linked":
        # A link in the project the turn could point elsewhere: where it leads now is
        # read-only as a whole.
        git(root, "init", "-q", "--bare", str(root / ".git" / "modules" / "sub"))
        (root / "link").symlink_to(".git")
        pointer.write_text("gitdir: ../link/modules/sub\n")
        return [root / ".git" / "modules" / "sub"]
    if layout == "no-head":
        # Not a repository to git until it has a HEAD, which the turn can't make.
        (root / "store").mkdir()
        pointer.write_text("gitdir: ../store\n")
        return [root / "store" / "HEAD"]
    if layout == "outside":
        repository(root.parent / "elsewhere")
        pointer.write_text(f"gitdir: {root.parent / 'elsewhere' / '.git'}\n")
        return []
    raise AssertionError(layout)


@pytest.mark.parametrize(
    "layout",
    [
        "malformed",
        "empty-path",
        "missing",
        "file",
        "link-loop",
        "pointer-cycle",
        "linked",
        "no-head",
        "outside",
    ],
)
def test_a_nested_git_file_git_cant_follow_now_cant_start_working_for_the_turn(tmp_path, layout):
    root = repository(tmp_path / "project")
    expected = unresolvable_pointer(root, layout)
    top = root.resolve()
    before = sorted(str(path) for path in tmp_path.rglob("*"))

    limits = claude_sandbox.nested_git_limits(root)

    assert limits.writable == ()
    assert set(limits.read_only) == {
        top / "sub" / ".git",
        *(Path(os.path.realpath(path.parent)) / path.name for path in expected),
    }
    # Nothing is made, inside the project or out of it.
    assert sorted(str(path) for path in tmp_path.rglob("*")) == before
    settings = claude_sandbox.sandbox_settings(
        root=root, data_dir=tmp_path / "data", read_only=False
    )
    deny_write = settings["sandbox"]["filesystem"]["denyWrite"]
    assert all(str(path) in deny_write for path in limits.read_only)


def test_a_commondir_naming_a_missing_folder_in_the_project_is_covered(tmp_path):
    root = repository(tmp_path / "project")
    clone = repository(root / "lib")
    (clone / ".git" / "commondir").write_text("../../gone/common\n")

    limits = claude_sandbox.nested_git_limits(root)

    assert root.resolve() / "gone" in limits.read_only
    assert (clone / ".git").resolve() / "commondir" in limits.read_only
    assert not (root / "gone").exists()


# Pointer files padded past 4,096 bytes ---------------------------------------------------

# Git drops the line ends at the end of a pointer file, then stops at its first NUL, and
# takes a .git file of up to 1 MiB and a commondir of any size.
PADDINGS = {
    "newlines": b"\n" * 5000,
    "crlf": b"\r\n" * 3000,
    "nul-then-anything": b"\0" + b"x" * 5000,
    # Cut to exactly 1 MiB with the path, the most git takes (padded_worktree).
    "1-mib": b"\n" * (1 << 20),
}


def git_path(checkout: Path, flag: str) -> Path | None:
    """Where git run in ``checkout`` finds its git folder (``--git-dir``) or common folder
    (``--git-common-dir``), or None when git refuses the checkout."""
    found = subprocess.run(
        ["git", "-C", str(checkout), "rev-parse", "--path-format=absolute", flag],
        capture_output=True,
        text=True,
    )
    return Path(found.stdout.strip()).resolve() if found.returncode == 0 else None


def padded_worktree(tmp_path: Path, padding: bytes) -> tuple[Path, Path, Path]:
    """A linked worktree ``wt`` of the bare ``store.git`` in the project, its ``.git``
    file padded. Returns the project, the worktree and the bare repository."""
    root = repository(tmp_path / "project")
    store = with_bare_store(root)
    git(store, "worktree", "add", "-q", "-b", "wt", str(root / "wt"))
    pointer = root / "wt" / ".git"
    pointer.write_bytes((pointer.read_bytes().rstrip(b"\n") + padding)[: 1 << 20])
    assert pointer.stat().st_size > 4096
    return root, root / "wt", store.resolve()


@pytest.mark.parametrize("padding", PADDINGS.values(), ids=PADDINGS.keys())
def test_a_padded_git_file_still_protects_the_folders_git_reads(tmp_path, padding):
    """Padding a ``.git`` file past 4,096 bytes doesn't change the folder git reads, so
    the folder it names and that folder's common folder keep their controls read-only."""
    root, worktree, common = padded_worktree(tmp_path, padding)
    admin = common / "worktrees" / "wt"
    assert git_path(worktree, "--git-dir") == admin
    assert git_path(worktree, "--git-common-dir") == common

    limits = claude_sandbox.nested_git_limits(root)

    assert root.resolve() / "wt" / ".git" in limits.read_only
    for name in ("commondir", "gitdir", "config.worktree"):
        assert admin / name in limits.read_only, name
    for name in CONTROLS:
        assert common / name in limits.read_only, name
    assert {common, common / "worktrees", admin} <= set(limits.writable)
    # Commits in the padded worktree still work.
    commit_in(worktree, "b.txt")
    assert git(common, "log", "--format=%s", "-1", "wt") == "b.txt\n"


@pytest.mark.parametrize(
    "padding",
    [PADDINGS["newlines"], PADDINGS["crlf"], PADDINGS["nul-then-anything"], b"\n" * 300_000],
    ids=["newlines", "crlf", "nul-then-anything", "300-kib"],
)
def test_a_padded_commondir_still_protects_the_folder_git_reads(tmp_path, padding):
    """A nested ``.git`` folder's ``commondir`` padded past 4,096 bytes still sends git to
    the bare repository, whose controls stay read-only."""
    root = repository(tmp_path / "project")
    store = with_bare_store(root)
    lib = root / "lib"
    git(store, "worktree", "add", "-q", "-b", "lib", str(lib))
    (lib / ".git").unlink()
    (store / "worktrees" / "lib").rename(lib / ".git")
    (lib / ".git" / "commondir").write_bytes(b"../../store.git" + padding)
    dot_git, common = (lib / ".git").resolve(), store.resolve()
    assert git_path(lib, "--git-common-dir") == common

    limits = claude_sandbox.nested_git_limits(root)

    for name in ("commondir", "gitdir", "config.worktree"):
        assert dot_git / name in limits.read_only, name
    for name in CONTROLS:
        assert common / name in limits.read_only, name
    assert {dot_git, common} <= set(limits.writable)
    commit_in(lib, "b.txt")
    assert git(store, "log", "--format=%s", "-1", "lib") == "b.txt\n"


@pytest.mark.parametrize(
    "content",
    [
        b"gitdir: ../store.git" + b"\n" * (1 << 20),
        b"gitdir: " + b"./" * 2500 + b"../store.git\n",
    ],
    ids=["over-1-mib", "path-over-4096-bytes"],
)
def test_a_git_file_git_refuses_for_its_size_adds_nothing(tmp_path, content):
    """Git refuses a ``.git`` file over 1 MiB, and can't open a path over 4,096 bytes."""
    root = repository(tmp_path / "project")
    with_bare_store(root)
    (root / "sub").mkdir()
    (root / "sub" / ".git").write_bytes(content)
    assert git_path(root / "sub", "--git-dir") is None

    limits = claude_sandbox.nested_git_limits(root)

    assert limits.writable == ()
    assert limits.read_only == (root.resolve() / "sub" / ".git",)


def test_a_line_end_before_a_nul_is_part_of_the_path_git_reads(tmp_path):
    """Git drops line ends only at the very end of the file, so before a NUL they stay in
    the path: it names ``store.git\\n``, which the turn mustn't make, not ``store.git``."""
    root = repository(tmp_path / "project")
    with_bare_store(root)
    (root / "sub").mkdir()
    (root / "sub" / ".git").write_bytes(b"gitdir: ../store.git\n\0")
    assert git_path(root / "sub", "--git-dir") is None

    limits = claude_sandbox.nested_git_limits(root)

    top = root.resolve()
    assert set(limits.read_only) == {top / "sub" / ".git", top / "store.git\n"}


@pytest.mark.parametrize(
    "content",
    [
        b"./" * 2500 + b"../../store.git\n",
        b"../../store.git" + b"\n" * ((1 << 20) + 1),
    ],
    ids=["path-over-4096-bytes", "over-1-mib"],
)
def test_a_commondir_git_follows_but_raticode_cant_read_refuses_the_turn(tmp_path, content):
    """Git reads a ``commondir`` whole and looks up its path a folder at a time, so it
    follows one Raticode won't read: the turn is refused, not run with the bare
    repository's hooks and config writable."""
    root = repository(tmp_path / "project")
    store = with_bare_store(root)
    lib = repository(root / "lib")
    (lib / ".git" / "commondir").write_bytes(content)
    assert git_path(lib, "--git-common-dir") == store.resolve()

    with pytest.raises(git_pointer.NestedGitPointerUnreadable, match="commondir"):
        claude_sandbox.nested_git_limits(root)
    with pytest.raises(git_pointer.NestedGitPointerUnreadable):
        claude_sandbox.sandbox_settings(root=root, data_dir=tmp_path / "data", read_only=False)


def test_reading_a_padded_pointer_stops_at_its_limits(tmp_path, monkeypatch):
    """A commondir is read no further than 1 MiB, however large it is."""
    commondir = tmp_path / "commondir"
    with commondir.open("wb") as handle:
        handle.write(b"../store.git")
        handle.truncate(64 << 20)  # 64 MiB of NULs after the path, which git ignores.
    real_read = os.read
    read: list[int] = []

    def counted(fd: int, size: int) -> bytes:
        data = real_read(fd, size)
        read.append(len(data))
        return data

    monkeypatch.setattr(git_pointer.os, "read", counted)
    assert git_pointer.read_pointer(commondir, gitfile=False) == b"../store.git"
    assert sum(read) <= 4097
    commondir.write_bytes(b"../store.git" + b"\n" * (8 << 20))
    read.clear()
    with pytest.raises(git_pointer.NestedGitPointerUnreadable, match="1 MiB"):
        git_pointer.read_pointer(commondir, gitfile=False)
    assert sum(read) <= (1 << 20) + 2 * 64 * 1024


def test_a_commondir_path_longer_than_one_lookup_still_protects_its_folder(tmp_path):
    """A path just under 4,096 bytes, added to the folder holding it, is longer than the
    system looks up at once. Git resolves it a folder at a time, and so does Raticode."""
    root = repository(tmp_path / "project")
    store = with_bare_store(root)
    lib = repository(root / "lib")
    # ".." isn't dropped before the lookup, as "." is: each step leaves and re-enters .git.
    named = b"../.git/" * 505 + b"../../store.git"
    assert len(named) < 4096 < len(os.fsencode(lib / ".git")) + len(named)
    (lib / ".git" / "commondir").write_bytes(named + b"\n")
    assert git_path(lib, "--git-common-dir") == store.resolve()

    limits = claude_sandbox.nested_git_limits(root)

    for name in CONTROLS:
        assert store.resolve() / name in limits.read_only, name


# Submodules in a linked worktree, submodules of submodules, folder floods ------------------


def test_a_worktrees_submodule_keeps_its_git_folder_in_the_admin_folder_read_only(tmp_path):
    """In a linked worktree a submodule's git folder is the worktree's admin folder's
    ``modules/<name>``, outside the checkout but writable to the turn. Its config is what
    the user's own ``git status`` in the worktree reads, fsmonitor included."""
    root, _ = with_submodule(tmp_path)
    git(root, "-c", "user.name=Test", "-c", "user.email=t@example.invalid", "commit", "-qm", "sub")
    worktree = root / ".worktrees" / "task"
    git(root, "worktree", "add", "-q", "-b", "task", str(worktree))
    git(worktree, "-c", "protocol.file.allow=always", "submodule", "-q", "update", "--init")
    admin = (root / ".git" / "worktrees" / "task").resolve()
    gitdir = admin / "modules" / "sub"
    assert gitdir.is_dir()

    limits = claude_sandbox.nested_git_limits(worktree)

    for name in CONTROLS:
        assert gitdir / name in limits.read_only, name
    assert {admin / "modules", gitdir} <= set(limits.writable)
    assert not any(path.is_relative_to(gitdir / "objects") for path in limits.read_only)
    # Commits in the worktree's submodule still work.
    commit_in(worktree / "sub", "b.txt")
    assert git(worktree / "sub", "log", "--format=%s", "-1") == "b.txt\n"


def test_a_submodule_of_a_submodule_keeps_its_controls_read_only(tmp_path):
    """``.git/modules/a/modules/b`` is the git folder of submodule ``b`` inside submodule
    ``a``; a plain ``git status`` in the project reads its config too."""
    inner = repository(tmp_path / "inner-src")
    middle = repository(tmp_path / "middle-src")
    git(middle, "-c", "protocol.file.allow=always", "submodule", "-q", "add", str(inner), "b")
    git(middle, "commit", "-qm", "b")
    root = repository(tmp_path / "project")
    git(root, "-c", "protocol.file.allow=always", "submodule", "-q", "add", str(middle), "a")
    git(
        root,
        "-c",
        "protocol.file.allow=always",
        "submodule",
        "-q",
        "update",
        "--init",
        "--recursive",
    )
    gitdir = root.resolve() / ".git" / "modules" / "a" / "modules" / "b"
    assert gitdir.is_dir()

    limits = claude_sandbox.nested_git_limits(root)

    for name in CONTROLS:
        assert gitdir / name in limits.read_only, name
    assert gitdir in limits.writable


def test_a_head_planted_above_a_submodules_git_folder_doesnt_hide_it(tmp_path):
    root, _ = with_submodule(tmp_path)
    top = root.resolve()
    gitdir = top / ".git" / "modules" / "vendor" / "lib"
    git(root, "init", "-q", "--bare", str(gitdir))
    # The turn makes vendor look like a git folder of its own.
    (gitdir.parent / "HEAD").write_text("ref: refs/heads/main\n")
    (gitdir.parent / "objects").mkdir()

    limits = claude_sandbox.nested_git_limits(root)

    for name in CONTROLS:
        assert gitdir / name in limits.read_only, name


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="needs POSIX modes that bind root")
def test_a_submodule_folder_the_look_cant_read_is_read_only_as_a_whole(tmp_path):
    """An earlier turn can take the read bit off ``.git/modules/vendor``, so the next
    turn's look doesn't find ``vendor/lib`` in it, then put the bit back and change lib's
    config. A folder the look can't read must be read-only as a whole instead."""
    root, _ = with_submodule(tmp_path)
    modules = root.resolve() / ".git" / "modules"
    gitdir = modules / "vendor" / "lib"
    git(root, "init", "-q", "--bare", str(gitdir))
    for folder in (gitdir.parent, modules):
        folder.chmod(0)
        try:
            limits = claude_sandbox.nested_git_limits(root)
        finally:
            folder.chmod(0o755)
        assert folder in limits.read_only, folder


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="needs POSIX modes that bind root")
@pytest.mark.parametrize("mode", [0o000, 0o300])
def test_a_project_folder_the_look_cant_read_is_read_only_as_a_whole(tmp_path, mode):
    """An earlier turn can take the read bit off ``vendor`` so the next turn's look
    doesn't find ``vendor/lib/.git``, then put the bit back and plant a hook or an
    fsmonitor in lib's config, which the user's own git in ``vendor/lib`` runs. A folder
    the look can't read must be read-only as a whole, and a missing one changes nothing."""
    root = repository(tmp_path / "project")
    lib = repository(root / "vendor" / "lib")
    vendor = lib.parent.resolve()
    control = claude_sandbox.nested_git_limits(root)
    assert lib.resolve() / ".git" / "config" in control.read_only
    vendor.chmod(mode)
    try:
        limits = claude_sandbox.nested_git_limits(root)
    finally:
        vendor.chmod(0o755)
    assert vendor in limits.read_only


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="needs POSIX modes that bind root")
@pytest.mark.parametrize("mode", [0o000, 0o300])
def test_an_unreadable_worktrees_folder_keeps_every_linked_worktrees_admin_files(tmp_path, mode):
    """A turn in the main checkout can take the read bit off ``.git/worktrees`` so the
    next turn's look finds no linked worktree, then put it back and point a worktree's
    ``commondir`` at a folder with its own hooks. Both looks must keep ``worktrees``
    read-only as a whole instead of dropping every admin folder's protection."""
    root = repository(tmp_path / "main")
    git(root, "worktree", "add", "-q", str(tmp_path / "linked"))
    worktrees = root / ".git" / "worktrees"
    control = claude_sandbox.checkout_git_limits(root / ".git", [root])
    assert worktrees / "linked" / "commondir" in control.read_only
    worktrees.chmod(mode)
    try:
        checkout = claude_sandbox.checkout_git_limits(root / ".git", [root])
        nested = claude_sandbox.nested_git_limits(root)
    finally:
        worktrees.chmod(0o755)
    assert worktrees in checkout.read_only
    assert worktrees.resolve() in {path.resolve() for path in nested.read_only}


def test_a_folder_flood_refuses_the_turn_instead_of_leaving_nested_repositories_writable(
    tmp_path, monkeypatch
):
    """An earlier turn can leave empty folders that sort before a nested repository; the
    look for nested repositories must not stop short and leave that one writable."""
    root = repository(tmp_path / "project")
    repository(root / "zz-vendored")
    for index in range(40):
        (root / f"aa-{index:02d}").mkdir()
    monkeypatch.setattr(claude_sandbox, "_NESTED_REPOSITORY_FOLDER_LIMIT", 30)

    with pytest.raises(git_pointer.NestedRepositoryScanTooLarge, match="more than 30 folders"):
        claude_sandbox.nested_git_limits(root)
    # The refusal is the one every sandboxed turn and workflow step already refuses on.
    assert issubclass(
        git_pointer.NestedRepositoryScanTooLarge, git_pointer.NestedGitPointerUnreadable
    )


def test_a_turn_in_the_main_checkout_cant_change_a_linked_worktrees_submodule_config(tmp_path):
    """A turn in the main checkout may write ``.git/worktrees/<id>``, where a linked
    worktree keeps its submodules' git folders; the user's ``git status`` in that worktree
    reads their config."""
    root, _ = with_submodule(tmp_path)
    git(root, "-c", "user.name=Test", "-c", "user.email=t@example.invalid", "commit", "-qm", "sub")
    worktree = root / ".worktrees" / "task"
    git(root, "worktree", "add", "-q", "-b", "task", str(worktree))
    git(worktree, "-c", "protocol.file.allow=always", "submodule", "-q", "update", "--init")
    admin = root.resolve() / ".git" / "worktrees" / "task"
    gitdir = admin / "modules" / "sub"
    assert gitdir.is_dir()

    limits = claude_sandbox.nested_git_limits(root)
    checkout = claude_sandbox.checkout_git_limits(root / ".git", [root])
    read_only = {*limits.read_only, *checkout.read_only}

    for name in CONTROLS:
        assert gitdir / name in read_only, name
    assert {admin / "modules", gitdir} <= set(limits.writable)
    # Commits in that worktree's submodule still work.
    commit_in(worktree / "sub", "c.txt")
    assert git(worktree / "sub", "log", "--format=%s", "-1") == "c.txt\n"
