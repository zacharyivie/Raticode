"""The one ``git`` helper tests use to build and read throwaway repositories.

The autouse ``isolated_gofer_data_dir`` fixture already gives every test an empty HOME
and drops Raticode's ``GIT_CONFIG_*`` settings, so the git run here never sees the
developer's own config. The identity is passed with ``-c`` so commits work in a fresh
repository; ``GIT_AUTHOR_*``/``GIT_COMMITTER_*`` in the environment still win over it.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path

IDENTITY = (
    "-c",
    "user.name=Test",
    "-c",
    "user.email=test@example.invalid",
    "-c",
    "commit.gpgsign=false",
    # Git runs automatic maintenance detached after a commit; its lock file and packs
    # would appear in a throwaway repository while a test reads or lists it.
    "-c",
    "maintenance.auto=false",
    "-c",
    "gc.auto=0",
)
TIMEOUT_SECONDS = 120


def git(
    cwd: Path | str,
    *args: str,
    env: Mapping[str, str] | None = None,
    when: datetime | str | None = None,
    check: bool = True,
) -> str:
    """Run ``git -C cwd *args`` and return its stripped stdout.

    ``env`` is laid over ``os.environ``. ``when`` sets both the author and committer
    date. With ``check`` a failing command raises ``CalledProcessError`` that names
    git's stderr; without it the (possibly empty) stdout comes back regardless.
    """
    run_env = {**os.environ, **(env or {})}
    if when is not None:
        stamp = when.isoformat() if isinstance(when, datetime) else when
        run_env["GIT_AUTHOR_DATE"] = run_env["GIT_COMMITTER_DATE"] = stamp
    done = subprocess.run(
        ["git", "-C", str(cwd), *IDENTITY, *args],
        capture_output=True,
        text=True,
        env=run_env,
        timeout=TIMEOUT_SECONDS,
        check=False,
    )
    if check and done.returncode != 0:
        error = subprocess.CalledProcessError(done.returncode, done.args, done.stdout, done.stderr)
        error.add_note(f"git stderr: {done.stderr.strip()}")
        raise error
    return done.stdout.strip()
