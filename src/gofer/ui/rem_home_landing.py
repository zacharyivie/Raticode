"""Check that a writer task's worktree branch reached the project's integration branch.

A project's worktree skill (such as ``worktree-dev-flow``) has each change made on its
own branch and then fast-forwarded into a local integration branch. Which branch that is
is a per-project decision (topic ``branch.integration`` in ``rem_decisions``): Raticode
has no built-in one. Workers sometimes stopped after committing, so a task could succeed
while its work never reached that branch. Rem records the repository's branch tips when a
run starts and, before accepting the run, looks for branches this run created or moved,
and named in its own commands or result, that the integration branch does not contain.
"""

from __future__ import annotations

import json
import re
import shlex
import subprocess
from pathlib import Path
from typing import Any

from gofer.core import commit_attribution
from gofer.ui import ticket_patch
from gofer.utils.git_worktrees import branch_folders, main_checkout, parse_worktree_list
from gofer.utils.process import run_repository_git

GIT_TIMEOUT_SECONDS = 30
# Runs recorded before the landing branch became a per-project decision only landed on
# dev; this names that history and is never a default for a new run.
LEGACY_LANDING_BRANCH = "dev"
# Branches that are never a single change's feature branch, besides the project's own
# integration branch.
SHARED_BRANCHES = frozenset({"dev", "main", "master", "stage", "test", "release"})
# Branches a release is built or run from (decision D-4: work lands on dev, and agents
# never move test, stage or main). A task that names one for its work (``land_on``) is
# refused unless it is the project's own landing branch, which only the user sets.
RELEASE_BRANCHES = frozenset({"main", "master", "stage", "test"})

# Tasks that ask for the work to stay off the integration branch, such as a prototype for
# the user to try. The branch is named as written, or as "the integration branch".
_OPT_OUT_BRANCH = (
    r"\b(?:do not|don't|dont|never|without)\s+(?:\w+\s+){{0,3}}?"
    r"(?:merg\w*|land\w*|fast-forward\w*|integrat\w*)\b[^.\n]{{0,40}}"
    r"(?:\b{branch}\b|\bintegration branch\b)"
)
_OPT_OUT = re.compile(
    r"\b(?:do not|don't|dont|never|without)\s+(?:\w+\s+){0,3}?"
    r"(?:merg\w*|land\w*|fast-forward\w*|integrat\w*)\b[^.\n]{0,40}\bintegration branch\b"
    r"|\bleave\s+(?:it|them|the\s+(?:work|change|changes|branch))\s+on\s+(?:its|the|a)\s+"
    r"(?:own\s+)?branch\b",
    re.IGNORECASE,
)


def _git(cwd: Path | str, *args: str) -> str | None:
    try:
        result = run_repository_git(cwd, *args, timeout=GIT_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout if result.returncode == 0 else None


def landing_opted_out(prompt: str, branch: str | None = None) -> bool:
    """True when the task says its work must not be merged into the integration branch."""
    prompt = prompt or ""
    if _OPT_OUT.search(prompt):
        return True
    if not branch:
        return False
    return bool(re.search(_OPT_OUT_BRANCH.format(branch=re.escape(branch)), prompt, re.I))


def branch_tips(project: str | Path, branch: str | None = None) -> dict[str, str] | None:
    """Local branch tips of the project's repository.

    None when it isn't a repository, or when ``branch`` is given and doesn't exist.
    """
    if not project or not Path(project).is_dir():
        return None
    out = _git(project, "for-each-ref", "--format=%(refname:lstrip=2) %(objectname)", "refs/heads")
    if out is None:
        return None
    tips = dict(line.split(" ", 1) for line in out.splitlines() if " " in line)
    return tips if branch is None or branch in tips else None


def _worktrees(project: str | Path) -> tuple[str | None, dict[str, str]]:
    """The main checkout's path and each checked-out branch's worktree path."""
    records = parse_worktree_list(_git(project, "worktree", "list", "--porcelain", "-z"))
    return main_checkout(records), branch_folders(records)


# How a run's shell commands are read for the git invocations that write a branch. Each
# git invocation is read on its own, by its subcommand: a read (log, merge-base,
# merge-tree, branch --contains) never makes a branch the run's, even when another
# command on the same line writes, and a word such as "reset" inside a branch name is
# just part of the name. Before this, `git merge-base X dev; git branch -r` counted as
# writing X, so a release run was held for a test-suite branch it only looked at.
_SEPARATORS = re.compile(r"&&|\|\||\$\(|[;|\n()`]")
# Git's own options before the subcommand that take a value.
_GIT_VALUE_OPTIONS = frozenset(
    {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env"}
)
# Subcommands that move the branch checked out in the folder they run in.
_HEAD_WRITES = frozenset(
    {"commit", "merge", "rebase", "cherry-pick", "am", "reset", "revert", "pull"}
)
# Option values a rebase takes, which aren't the branches it is given.
_REBASE_VALUE_OPTIONS = frozenset(
    {"--onto", "-s", "--strategy", "-X", "--strategy-option", "-x", "--exec"}
)
# git branch options that only list branches, and those that create, move or copy one.
_BRANCH_LISTING = frozenset(
    {
        "-a", "--all", "-r", "--remotes", "-l", "--list", "-v", "-vv", "--verbose",
        "--contains", "--no-contains", "--merged", "--no-merged", "--points-at",
        "--show-current", "--format", "--sort", "--column", "--no-column", "--color",
        "--no-color", "-i", "--ignore-case", "-u", "--set-upstream-to", "--unset-upstream",
        "--edit-description",
    }
)  # fmt: skip
_BRANCH_RENAMES = frozenset({"-m", "-M", "--move", "-c", "-C", "--copy"})
_BRANCH_DELETES = frozenset({"-d", "-D", "--delete"})


class GitWrite:
    """One git invocation that writes a branch: the folder it ran in, whether it moves
    the branch checked out there (``head``), and the branches it names as written."""

    __slots__ = ("folder", "head", "named")

    def __init__(self, folder: str | None, head: bool, named: set[str]) -> None:
        self.folder, self.head, self.named = folder, head, named


def _command_text(command: str) -> str:
    """A trace's shell text: the command field of a JSON tool input, or the text itself."""
    try:
        value = json.loads(command)
    except ValueError:
        return command
    if isinstance(value, dict):
        value = value.get("command") or value.get("cmd") or ""
    if isinstance(value, list):
        # An argv list, quoted again so a path with spaces stays one word.
        return shlex.join(str(v) for v in value)
    return value if isinstance(value, str) else command


def _tokens(text: str) -> list[str]:
    try:
        return shlex.split(text)
    except ValueError:
        # A part cut out of a quoted `bash -lc '…'` string.
        return [t.strip("'\"") for t in text.split()]


def _option(arg: str) -> str:
    return arg.split("=", 1)[0]


def _positionals(args: list[str], valued: frozenset[str] = frozenset()) -> list[str]:
    """The arguments that aren't options or option values, up to ``--``."""
    found: list[str] = []
    skip = False
    for arg in args:
        if skip:
            skip = False
        elif arg == "--":
            break
        elif arg.startswith("-"):
            skip = arg in valued
        else:
            found.append(arg)
    return found


def _branch_name(ref: str) -> str:
    return ref.lstrip("+").removeprefix("refs/heads/")


def _write_of(sub: str, rest: list[str], where: str | None) -> GitWrite | None:
    """What one git subcommand with its arguments writes, or None for a read."""
    flags = {_option(a) for a in rest if a.startswith("-")}
    if sub in _HEAD_WRITES:
        if sub == "rebase":
            given = _positionals(rest, _REBASE_VALUE_OPTIONS)
            if len(given) >= 2:
                # `git rebase <upstream> <branch>` rebases the branch it names.
                return GitWrite(where, False, {given[-1]})
        return GitWrite(where, True, set())
    given = _positionals(rest)
    if sub == "branch":
        if flags & _BRANCH_DELETES or not given:
            return None
        if flags & _BRANCH_RENAMES:
            return GitWrite(where, False, set(given))
        if flags & _BRANCH_LISTING:
            return None
        # `git branch <name> [<start>]` creates <name>; the start point is only read.
        return GitWrite(where, False, {given[0]})
    if sub in {"checkout", "switch"}:
        made = {"-b", "-B", "--orphan", "-c", "-C", "--create", "--force-create"}
        for index, arg in enumerate(rest[:-1]):
            if arg in made:
                return GitWrite(where, False, {rest[index + 1]})
        return None
    if sub == "worktree":
        if not given or given[0] != "add":
            return None
        named: set[str] = set()
        for index, arg in enumerate(rest[:-1]):
            if arg in {"-b", "-B"}:
                named.add(rest[index + 1])
        # Positionals after "add" with -b's value taken out: <path> [<commit-ish>]. The
        # commit-ish is only a start point; commits made in the new folder later move
        # the branch checked out there, which ``head`` and the folder account for.
        place = _positionals(rest, frozenset({"-b", "-B", "--reason"}))[1:]
        folder = place[0] if place else where
        if folder and where and not Path(folder).is_absolute():
            folder = str(Path(where) / folder)
        return GitWrite(folder, True, named)
    if sub == "update-ref":
        if "-d" in flags or not given:
            return None
        return GitWrite(where, False, {_branch_name(given[0])})
    if sub == "replay":
        # Since Git 2.56 replay moves the branches it replays (and --advance's branch):
        # the right side of each range, never --onto's commit or an excluded ^ref.
        replayed = _positionals(rest, frozenset({"--onto", "--advance"}))
        named = {
            arg.split("..")[-1]
            for arg in replayed
            if not arg.startswith("^") and arg.split("..")[-1]
        }
        for index, arg in enumerate(rest[:-1]):
            if arg == "--advance":
                named.add(rest[index + 1])
        return GitWrite(where, False, named)
    if sub in {"push", "fetch"} and given[:1] == ["."]:
        # `git push . HEAD:dev` moves a local branch.
        return GitWrite(where, False, {_branch_name(s.split(":")[-1]) for s in given[1:]})
    return None


# Git subcommands, to find where one starts after an unquoted path with spaces.
_SUBCOMMANDS = frozenset(
    {
        *_HEAD_WRITES, "branch", "checkout", "switch", "worktree", "update-ref", "replay",
        "push", "fetch", "log", "status", "diff", "show", "rev-parse", "rev-list",
        "merge-base", "merge-tree", "reflog", "for-each-ref", "ls-files", "cat-file", "add",
        "rm", "mv", "stash", "tag", "remote", "config", "describe", "blame", "grep", "clean",
        "restore", "apply", "notes", "gc", "fsck", "init", "clone", "ls-remote", "cherry",
        "range-diff", "shortlog", "var", "symbolic-ref", "check-ignore", "format-patch",
    }
)  # fmt: skip


def _redirect(token: str) -> bool:
    """A shell redirection such as ``2>/dev/null`` or ``>log``, which ends a folder."""
    return bool(re.match(r"\d*[<>]", token)) or token == "&>"


def _cd_folder(tokens: list[str]) -> tuple[int, str | None]:
    """Where a ``cd`` starts in a part's words and the folder it names, or (len, None).

    The ``cd`` can sit anywhere in the part, such as inside ``bash -lc 'cd X && …'``,
    whose first part reads ``bash -lc 'cd X``. Its folder is the rest of the part up to
    a redirection, so a folder written without quotes around its spaces is read whole.
    """
    for index, token in enumerate(tokens):
        if token != "cd":
            continue
        words: list[str] = []
        for word in tokens[index + 1 :]:
            if _redirect(word):
                break
            words.append(word)
        if words and words != ["-"]:
            return index, " ".join(words)
    return len(tokens), None


def _git_at(tokens: list[str]) -> int | None:
    """The index of the git executable in a part's words, given by name or by path."""
    for index, token in enumerate(tokens):
        if token == "git" or token.endswith("/git"):
            return index
    return None


def git_writes(command: str) -> list[GitWrite]:
    """Each git invocation in one shell command that writes a branch.

    A folder comes from the invocation's ``-C`` or the last ``cd`` before it, anywhere in
    the command (also inside a ``bash -lc '…'`` string or an argv list); None when the
    command names neither. A folder written without quotes around its spaces is read
    whole: ``cd`` takes the rest of its part, and ``-C`` the words up to the subcommand.
    """
    folder: str | None = None
    found: list[GitWrite] = []
    for part in _SEPARATORS.split(_command_text(command)):
        tokens = _tokens(part.strip())
        start, named = _cd_folder(tokens)
        if named is not None:
            folder = named
        # A git after the cd in the same part would be part of its folder's words.
        at = _git_at(tokens[:start])
        if at is None:
            continue
        args = tokens[at + 1 :]
        # The index of the next subcommand at or after each word, from one backwards
        # pass, so a run of many -C options is read in linear time.
        next_sub = [len(args)] * (len(args) + 1)
        for index in range(len(args) - 1, -1, -1):
            next_sub[index] = index if args[index] in _SUBCOMMANDS else next_sub[index + 1]
        # -C folders join onto the last absolute one (or the cd folder) once at the end,
        # as joining each onto a growing path would be quadratic.
        base, position = folder, 0
        joined: list[str] = []
        while position < len(args) and args[position].startswith("-"):
            option = args[position]
            if option == "-C" and position + 1 < len(args):
                end = next_sub[position + 2]
                if end == len(args):
                    end = position + 2
                given = " ".join(args[position + 1 : end])
                if (joined or base) and not given.startswith("/"):
                    joined.append(given)
                else:
                    base, joined = given, []
                position = end
                continue
            position += 2 if option in _GIT_VALUE_OPTIONS else 1
        if position >= len(args):
            continue
        where = str(Path(base, *joined)) if joined and base is not None else base
        write = _write_of(args[position], args[position + 1 :], where)
        if write is not None:
            found.append(write)
    return found


def _same_folder(folder: str, path: str) -> bool:
    folder, path = folder.rstrip("/"), path.rstrip("/")
    return folder == path or folder.startswith(path + "/")


def _all_writes(commands: list[str]) -> list[GitWrite]:
    """The git writes of all the given commands, each command read once per check.

    No command is skipped for its length: an unreadable answer never hides work.
    """
    return [write for command in commands for write in git_writes(command)]


def _written_by(branch: str, path: str | None, writes: list[GitWrite]) -> bool:
    """True when one of the run's git invocations writes the branch by name, or moves
    the branch checked out in its folder."""
    for write in writes:
        if branch in write.named:
            return True
        if write.head and path and write.folder and _same_folder(write.folder, path):
            return True
    return False


# The commands kept as proof that a run wrote a branch, so a later turn can read them
# again: a few per branch, and none so long that keeping it would bloat the run.
EVIDENCE_COMMANDS = 3
EVIDENCE_COMMAND_CHARS = 8000


def write_evidence(
    project: str | Path, branches: list[str], commands: list[str]
) -> dict[str, list[str]]:
    """For each branch, the run's commands that write it, by name or by its folder."""
    _, paths = _worktrees(project)
    parsed = [
        (command, git_writes(command))
        for command in commands
        if len(command) <= EVIDENCE_COMMAND_CHARS
    ]
    kept: dict[str, list[str]] = {}
    for branch in branches:
        found = [
            command for command, writes in parsed if _written_by(branch, paths.get(branch), writes)
        ]
        if found:
            kept[branch] = found[:EVIDENCE_COMMANDS]
    return kept


def recheck_known(
    project: str | Path,
    known: list[str] | tuple[str, ...],
    evidence: dict[str, list[str]],
    others: frozenset[str] | set[str] = frozenset(),
) -> list[str]:
    """The branches an earlier turn found this run wrote that still read as its own.

    A branch saved with the commands that wrote it stays only while those commands
    still write it as read now, so a branch an older reading of a command misattributed
    is let go. One saved before commands were kept stays unless it is another task's
    own change worktree branch (``others``): run 841e8499 was held for the test-suite
    overhaul's branch that way.
    """
    _, paths = _worktrees(project) if evidence else (None, {})
    parsed: dict[str, list[GitWrite]] = {}
    kept = []
    for branch in known:
        proof = evidence.get(branch)
        if proof:
            writes: list[GitWrite] = []
            for command in proof:
                if command not in parsed:
                    parsed[command] = git_writes(command)
                writes.extend(parsed[command])
            if _written_by(branch, paths.get(branch), writes):
                kept.append(branch)
        elif branch not in others:
            kept.append(branch)
    return kept


def written_branches(
    project: str | Path,
    before: dict[str, str],
    commands: list[str],
    known: list[str] | tuple[str, ...] = (),
    *,
    integration: str,
) -> list[str]:
    """Feature branches this run created or moved and wrote to, landed or not."""
    now = branch_tips(project, integration)
    if now is None:
        return []
    main, paths = _worktrees(project)
    writes = _all_writes(commands)
    found = []
    for branch, tip in sorted(now.items()):
        if branch in SHARED_BRANCHES or branch == integration or before.get(branch) == tip:
            continue
        path = paths.get(branch)
        if path and path == main:
            continue
        if branch in known or _written_by(branch, path, writes):
            found.append(branch)
    return found


def _made_commits(project: str | Path, tip: str, before: dict[str, str]) -> bool:
    """Whether ``tip`` has commits that no branch had when the run started.

    True when git can't say, so an unreadable answer never hides work.
    """
    starts = sorted({commit for commit in before.values() if commit})
    if not starts:
        return True
    out = _git(project, "rev-list", "--count", tip, "--not", *starts)
    return not (out and out.strip() == "0")


def branch_worktrees(project: str | Path) -> dict[str, str]:
    """Each checked-out branch's worktree folder, the project's own checkout left out."""
    main, paths = _worktrees(project)
    return {branch: path for branch, path in paths.items() if path != main}


def unlanded_branches(
    project: str | Path,
    before: dict[str, str],
    commands: list[str],
    known: list[str] | tuple[str, ...] = (),
    *,
    integration: str,
) -> list[dict[str, Any]]:
    """Branches this run wrote to that the integration branch does not fully contain.

    ``before`` is :func:`branch_tips` from when the run started. ``commands`` are the
    run's own shell command inputs. A branch counts only when it was created or moved
    during the run and one of those commands wrote to it by name or folder, so branches
    of tasks working at the same time, which this run may have read, aren't its own.
    ``known`` are branches an earlier turn of the same run was already found to own;
    a repair turn that runs no git command doesn't make them someone else's.
    """
    now = branch_tips(project, integration)
    if now is None:
        return []
    main, paths = _worktrees(project)
    writes = _all_writes(commands)
    found: list[dict[str, Any]] = []
    for branch, tip in sorted(now.items()):
        if branch in SHARED_BRANCHES or branch == integration or before.get(branch) == tip:
            continue
        path = paths.get(branch)
        if path and path == main:
            # The project's own checkout is the user's, never a task's feature branch.
            continue
        if branch not in known and not _written_by(branch, path, writes):
            continue
        ahead = _git(project, "rev-list", "--count", f"{integration}..{tip}")
        commits = int(ahead.strip()) if ahead and ahead.strip().isdigit() else 0
        dirty = bool(
            path and (_git(path, "status", "--porcelain", "--untracked-files=no") or "").strip()
        )
        if commits and not dirty and not _made_commits(project, tip, before):
            # A bookmark, such as a backup of dev before a reset: the branch points at
            # a commit some branch already had when the run started, so it holds no
            # work of this run's to land.
            continue
        if commits or dirty:
            found.append(
                {"branch": branch, "worktree": path, "commits": commits, "uncommitted": dirty}
            )
    return found


def landing_feedback(branches: list[dict[str, Any]], integration: str) -> str:
    """Repair instructions for the worker, naming each branch and what is missing."""
    parts = []
    for item in branches:
        where = f" (worktree {item['worktree']})" if item.get("worktree") else ""
        problems = []
        if item["commits"]:
            problems.append(f"{item['commits']} commit(s) not on {integration}")
        if item["uncommitted"]:
            problems.append("uncommitted changes to tracked files")
        parts.append(f"{item['branch']}{where}: {', '.join(problems)}")
    return (
        f"The work hasn't landed on local {integration}: "
        + "; ".join(parts)
        + ". Finishing the task includes the worktree skill's land step, and this task "
        "already authorizes it: commit the change, rebase onto "
        f"{integration}, rerun the checks, then fast-forward {integration} "
        f"(`git -C <folder where {integration} is checked out> merge --ff-only "
        f"<branch>`, or `git fetch . <branch>:{integration}` when it isn't checked "
        "out). That folder may be the project's own checkout; fast-forwarding it there is "
        "allowed when it has no uncommitted changes. Don't push. If it can't land, for "
        "example because that folder has uncommitted changes or the rebase conflicts, say "
        "so plainly as the first line of your result."
    )


def tip_of(project: str | Path, branch: str) -> str:
    """The branch's commit in the project's repository, or "" when it can't be read."""
    out = _git(project, "rev-parse", "--verify", f"refs/heads/{branch}^{{commit}}")
    return (out or "").strip()


def contains(project: str | Path, branch: str, commit: str) -> bool:
    """Whether the project's local ``branch`` contains ``commit``."""
    tip = tip_of(project, branch)
    if not tip or not re.fullmatch(r"[0-9a-f]{7,64}", commit):
        return False
    return _git(project, "merge-base", "--is-ancestor", commit, tip) is not None


# Raticode lands the change worktrees it makes itself (``rem_home_worktree``'s
# plan_landing_worktree) after the review accepts the work: it moves the branch onto the
# newest local integration branch and fast-forwards that branch. The worker never runs
# those steps, and nothing reaches the integration branch before the review.

LAND_ATTEMPTS = 3
# Wait before trying again when the landing branch's checkout has uncommitted changes.
LAND_RETRY_SECONDS = 10
REBASE_TIMEOUT_SECONDS = 120
# Committer for the moved commits when git has no identity configured; authors stay.
FALLBACK_IDENTITY = ("user.name=Raticode", "user.email=support@raticode.dev")


def _result(
    cwd: Path | str,
    *args: str,
    timeout: float = GIT_TIMEOUT_SECONDS,
    config: tuple[str, ...] = (),
) -> subprocess.CompletedProcess[str]:
    try:
        return run_repository_git(cwd, *args, timeout=timeout, config=config)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(list(args), 1, "", str(exc))


def _ancestor(repository: str, older: str, newer: str) -> bool:
    return _result(repository, "merge-base", "--is-ancestor", older, newer).returncode == 0


def landed_commits(worktree: dict[str, Any], tip: str, onto: str) -> int | None:
    """How many commits landing ``tip`` on the integration branch at ``onto`` brought.

    A fast-forward brings ``onto..tip``. When the branch was already in the integration
    branch (a worker landed it), its own commits count from where it left that branch,
    which the branch's reflog tells even after a rebase onto newer work
    (``ticket_patch.fork_point``); the worktree's ``base`` only when the reflog can't.
    Merge commits are left out; None when git can't say.
    """
    since = landed_since(worktree, tip, onto)
    if not since:
        return None
    out = _git(str(worktree["repository"]), "rev-list", "--count", "--no-merges", f"{since}..{tip}")
    try:
        return int((out or "").strip())
    except ValueError:
        return None


# The most commits one branch's record lists (rem_commit_records).
BRANCH_COMMITS = 500


def commits_between(repository: str | Path, since: str, tip: str) -> list[tuple[str, str]] | None:
    """Each commit in ``since..tip`` with its author time, newest first; merges left out.

    At most BRANCH_COMMITS; None when git can't read the range.
    """
    if not since or not tip:
        return None
    out = _git(
        repository,
        "log",
        "--no-merges",
        f"--max-count={BRANCH_COMMITS}",
        "--format=%H %aI",
        f"{since}..{tip}",
        "--",
    )
    if out is None:
        return None
    found = []
    for line in out.splitlines():
        commit, _, when = line.strip().partition(" ")
        if re.fullmatch(r"[0-9a-f]{40,64}", commit) and when:
            found.append((commit, when))
    return found


def landed_since(worktree: dict[str, Any], tip: str, onto: str) -> str:
    """Where the commits landing ``tip`` on ``onto`` brought start (landed_commits), or ""."""
    repository = str(worktree["repository"])
    if not tip:
        return ""
    since = onto if tip != onto and _ancestor(repository, onto, tip) else ""
    if not since:
        try:
            since = (
                ticket_patch.fork_point(
                    repository,
                    tip,
                    str(worktree.get("lands") or "") or None,
                    str(worktree.get("base") or "") or None,
                    str(worktree.get("branch") or "") or None,
                )
                or ""
            )
        except ticket_patch.PatchError:
            since = ""
    return since


def _tail(result: subprocess.CompletedProcess[str]) -> str:
    return ((result.stderr or "") + (result.stdout or "")).strip()[-600:]


def uncommitted(checkout: str | Path) -> bool:
    """Whether a checkout has uncommitted changes to tracked files."""
    return bool((_git(checkout, "status", "--porcelain", "--untracked-files=no") or "").strip())


def carried_by(repository: str | Path, branch: str, other: str) -> bool:
    """Whether every commit of ``other`` has an equivalent change on ``branch``."""
    out = _git(repository, "cherry", branch, other)
    return out is not None and not any(line.startswith("+") for line in out.splitlines())


def move_onto(worktree: dict[str, Any], integration: str) -> dict[str, Any]:
    """Put the change worktree's branch on the tip of local ``integration``.

    Returns ``outcome``: ``current`` (it already starts there), ``moved`` (rebased),
    ``landed`` (the integration branch already holds it), ``conflict`` with the
    conflicting ``files``, ``merges`` (a merge commit a rebase would drop), or
    ``error`` with git's ``detail``. ``tip`` and ``onto`` are the commits involved. A
    conflict or error leaves the branch where it was.

    Before it moves, the branch's own commits lose their Co-authored-by lines while
    Settings > Rem > Remove Co-authored-by lines is on (``commit_attribution.clean_branch``):
    git's commit-msg hook never sees a commit made with ``commit-tree``, ``cherry-pick``
    or ``--no-verify``. Then ``cleaned_from`` is the tip before, whose trees the new tip
    keeps.
    """
    repository = str(worktree["repository"])
    checkout = str(worktree["checkout"])
    branch = str(worktree["branch"])
    onto = tip_of(repository, integration)
    tip = tip_of(repository, branch)
    if not onto or not tip:
        return {"outcome": "error", "detail": f"git couldn't read {branch} or {integration}"}
    found: dict[str, Any] = {"tip": tip, "onto": onto}
    if _ancestor(repository, tip, onto):
        return {"outcome": "landed", **found}
    try:
        cleaned = commit_attribution.clean_branch(repository, branch, onto, tip)
    except OSError as exc:
        return {
            "outcome": "error",
            "detail": f"Raticode couldn't remove Co-authored-by lines from {branch}: {exc}",
            **found,
        }
    if cleaned != tip:
        found = {"tip": cleaned, "onto": onto, "cleaned_from": tip}
        tip = cleaned
    if _ancestor(repository, onto, tip):
        return {"outcome": "current", **found}
    if (_git(repository, "rev-list", "--merges", f"{onto}..{tip}") or "").strip():
        return {"outcome": "merges", **found}
    head = (_git(checkout, "symbolic-ref", "-q", "HEAD") or "").strip()
    if head != f"refs/heads/{branch}":
        # A worker can point its worktree's HEAD at another branch, such as main. The
        # rebase runs outside its sandbox, so it would rewrite that branch instead.
        shown = head.removeprefix("refs/heads/") or "a detached HEAD"
        return {
            "outcome": "error",
            "detail": f"the worktree is on {shown}, not its own branch {branch}",
            **found,
        }
    identity = () if _git(repository, "var", "GIT_COMMITTER_IDENT") else FALLBACK_IDENTITY
    rebased = _result(
        checkout,
        "rebase",
        "--no-autostash",
        onto,
        timeout=REBASE_TIMEOUT_SECONDS,
        config=("commit.gpgsign=false", *identity),
    )
    if rebased.returncode == 0:
        moved = tip_of(repository, branch)
        if moved and _ancestor(repository, onto, moved):
            return {"outcome": "moved", "tip": moved, "onto": onto, "was": tip}
        return {"outcome": "error", "detail": "the branch didn't end up on " + integration}
    files = (_git(checkout, "diff", "--name-only", "--diff-filter=U") or "").split()
    _result(checkout, "rebase", "--abort")
    if files:
        return {"outcome": "conflict", "files": files[:40], **found}
    return {"outcome": "error", "detail": _tail(rebased), **found}


def fast_forward(worktree: dict[str, Any], integration: str, tip: str, onto: str) -> dict[str, Any]:
    """Move local ``integration`` from ``onto`` to ``tip``, never with a merge commit.

    Where the branch is checked out, ``git merge --ff-only`` there, refused while that
    folder has uncommitted changes (``dirty`` with its ``folder``); elsewhere a
    compare-and-swap ``update-ref``. ``moved`` when the branch is no longer at ``onto``.
    """
    repository = str(worktree["repository"])
    if tip_of(repository, integration) != onto or not _ancestor(repository, onto, tip):
        return {"outcome": "moved"}
    _, paths = _worktrees(repository)
    folder = paths.get(integration)
    if folder:
        if uncommitted(folder):
            return {"outcome": "dirty", "folder": folder}
        done = _result(folder, "merge", "--ff-only", tip)
    else:
        done = _result(
            repository,
            "update-ref",
            "-m",
            f"Raticode: land {worktree['branch']}",
            f"refs/heads/{integration}",
            tip,
            onto,
        )
    now = tip_of(repository, integration)
    if now == tip:
        return {"outcome": "landed"}
    if now != onto:
        return {"outcome": "moved"}
    return {"outcome": "error", "detail": _tail(done)}


def conflict_feedback(worktree: dict[str, Any], integration: str, moved: dict[str, Any]) -> str:
    """Repair instructions when Raticode can't move the branch onto the integration branch."""
    branch, checkout = worktree["branch"], worktree["checkout"]
    if moved["outcome"] == "conflict":
        problem = (
            f"rebasing {branch} onto local {integration} ({str(moved.get('onto'))[:12]}) "
            "conflicts in " + ", ".join(moved.get("files") or [])
        )
        fix = f"run `git -C {checkout} rebase {integration}`, resolve the conflicts"
    elif moved["outcome"] == "merges":
        problem = (
            f"{integration} moved and {branch} holds a merge commit, which a rebase would drop"
        )
        fix = f"bring it up to date with `git -C {checkout} merge {integration}`"
    else:
        problem = f"git couldn't move {branch} onto local {integration}: {moved.get('detail')}"
        fix = f"run `git -C {checkout} rebase {integration}` and fix what stops it"
    return (
        f"The review accepted the work, but Raticode couldn't land it: {problem}. In the "
        f"worktree, {fix}, rerun the checks and commit. Don't fast-forward {integration} "
        "yourself: Raticode lands the branch after the next review. If it can't be fixed, "
        "say so plainly as the first line of your result."
    )


def elsewhere_feedback(branches: list[dict[str, Any]], worktree: dict[str, Any]) -> str:
    """Repair instructions when the work went to a branch other than the task's own."""
    names = ", ".join(item["branch"] for item in branches)
    return (
        f"The review accepted the work, but it is on {names}, not on this task's branch "
        f"{worktree['branch']} in the worktree Raticode made ({worktree['checkout']}), "
        "and only that branch lands. Put every commit of the change on "
        f"{worktree['branch']} (for example with git cherry-pick in that worktree), "
        "rerun the checks and stop. Don't fast-forward the landing branch yourself: "
        "Raticode lands the task's branch after the next review."
    )


def moving_feedback(worktree: dict[str, Any], integration: str, attempts: int) -> str:
    """Repair instructions when the integration branch kept moving during the landing."""
    return (
        f"The review accepted the work, but local {integration} moved {attempts} times "
        f"while Raticode was landing {worktree['branch']}, so it didn't land. Bring the "
        f"branch up to date with `git -C {worktree['checkout']} rebase {integration}`, "
        "rerun the checks and commit. Don't fast-forward it yourself: Raticode lands the "
        "branch after the next review."
    )


def checked_head_feedback(commit: str, integration: str, tip: str) -> str:
    """Repair instructions when the landing branch lacks the commit Raticode checked."""
    at = f" (at {tip[:12]})" if tip else ""
    return (
        f"Raticode's project check ran on commit {commit[:12]}, but local {integration}"
        f"{at} doesn't contain it, so the work that landed isn't the work that was "
        f"checked. Land the checked commit: rebase the work's branch onto {integration}, "
        f"rerun the checks, then fast-forward {integration} to that branch. Don't push. "
        "If it can't land, say so plainly as the first line of your result."
    )
