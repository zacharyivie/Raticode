"""The shared test git helper: identity, dates, environment and failures."""

from __future__ import annotations

import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from tests.helpers.git import git


def test_commits_in_a_fresh_repository_with_the_test_identity(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "commit", "-q", "--allow-empty", "-m", "first")
    assert git(tmp_path, "log", "-1", "--format=%an <%ae>|%cn <%ce>") == (
        "Test <test@example.invalid>|Test <test@example.invalid>"
    )
    assert git(tmp_path, "rev-parse", "--abbrev-ref", "HEAD") == "main"


def test_when_sets_both_dates_and_env_merges_over_the_process_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git(tmp_path, "init", "-q", "-b", "main")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Kept")
    when = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone(timedelta(hours=-7)))
    git(
        tmp_path,
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "dated",
        env={"GIT_AUTHOR_NAME": "Given"},
        when=when,
    )
    shown = git(tmp_path, "log", "-1", "--format=%an|%cn|%aI|%cI")
    assert shown == "Given|Kept|2026-01-02T03:04:05-07:00|2026-01-02T03:04:05-07:00"


def test_a_failure_raises_with_stderr_unless_check_is_off(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q")
    with pytest.raises(subprocess.CalledProcessError) as failed:
        git(tmp_path, "rev-parse", "--verify", "no-such-ref")
    assert any(note.startswith("git stderr: fatal:") for note in failed.value.__notes__)
    assert git(tmp_path, "rev-parse", "--verify", "-q", "no-such-ref", check=False) == ""
