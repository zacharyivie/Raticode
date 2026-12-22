"""Run a shell probe without the sandbox first, then inside it.

A real-sandbox test runs a script that tries something the sandbox must stop and prints
a marker when it succeeds (``cat key && echo READ-KEY``). The marker missing from the
sandboxed run proves nothing by itself: a mistyped path or a target the test never made
gives the same output. So the probe first runs with no sandbox and must print every
marker, which shows each target exists and the probe reaches it. The folders the probe
changes are then put back, and the same script runs sandboxed, where every forbidden
marker must be missing and every allowed one present.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

# Signs in stderr that bubblewrap couldn't make a namespace here, as inside another sandbox.
_NO_NAMESPACE_SIGNS = ("bwrap", "namespace", "operation not permitted", "panicked")


def bubblewrap_starts() -> bool:
    """Whether bubblewrap is installed here and can make its namespaces."""
    if not sys.platform.startswith("linux") or shutil.which("bwrap") is None:
        return False
    probe = subprocess.run(
        ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "true"],
        capture_output=True,
        check=False,
    )
    return probe.returncode == 0


def run_probe(
    script: str,
    sandboxed: Sequence[str],
    *,
    forbidden: Sequence[str],
    allowed: Sequence[str],
    restore: Sequence[Path] = (),
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    fatal_errors: Sequence[str] = (),
    timeout: float = 60,
) -> subprocess.CompletedProcess[str]:
    """Run ``sh -c script`` bare, then ``sandboxed``, and return the sandboxed result.

    ``sandboxed`` is the full sandbox command and must end in ``sh -c script``.
    ``forbidden`` are the markers the sandbox must stop; ``allowed`` the ones it must let
    through, at least one, so a sandboxed run that printed nothing isn't taken for a pass.
    Both runs must print every marker of both kinds without the sandbox. ``restore`` are
    the files and folders the probe may change: they are copied before the bare run and
    put back after it. ``fatal_errors`` are stderr texts that fail the test before the
    check that skips it where bubblewrap can't start.
    """
    plain = ["sh", "-c", script]
    assert list(sandboxed[-3:]) == plain, "the sandbox command must end in sh -c <script>"
    assert forbidden, "a probe needs at least one marker the sandbox must stop"
    assert allowed, "a probe needs at least one marker that shows the sandboxed run ran"
    environ = dict(env) if env is not None else None
    with tempfile.TemporaryDirectory(prefix="probe-snapshot-") as snapshots:
        copies = _snapshot(restore, Path(snapshots))
        bare = subprocess.run(
            plain, capture_output=True, text=True, cwd=cwd, env=environ, timeout=timeout
        )
        unreached = [marker for marker in (*forbidden, *allowed) if marker not in bare.stdout]
        assert unreached == [], (
            f"without the sandbox the probe never printed {unreached}, so the sandboxed "
            f"run can't show the sandbox stopped it\nstdout: {bare.stdout}\n"
            f"stderr: {bare.stderr}"
        )
        _put_back(copies)
    try:
        result = subprocess.run(
            list(sandboxed), capture_output=True, text=True, cwd=cwd, env=environ, timeout=timeout
        )
    except OSError as exc:  # pragma: no cover - the sandbox program can't start
        pytest.skip(f"the sandbox can't start here: {exc}")
    for text in fatal_errors:
        assert text not in result.stderr, result.stderr
    error = result.stderr.lower()
    if all(marker not in result.stdout for marker in allowed) and any(
        sign in error for sign in _NO_NAMESPACE_SIGNS
    ):
        pytest.skip(f"bubblewrap can't start here: {result.stderr.strip()[:300]}")
    missing = [marker for marker in allowed if marker not in result.stdout]
    assert missing == [], (
        f"the sandboxed run never printed {missing}\nstdout: {result.stdout}\n"
        f"stderr: {result.stderr}"
    )
    leaked = [marker for marker in forbidden if marker in result.stdout]
    assert leaked == [], (
        f"the sandbox let the probe print {leaked}\nstdout: {result.stdout}\n"
        f"stderr: {result.stderr}"
    )
    return result


def _snapshot(paths: Sequence[Path], folder: Path) -> list[tuple[Path, Path | None]]:
    copies: list[tuple[Path, Path | None]] = []
    for index, path in enumerate(paths):
        copy = folder / str(index)
        if path.is_dir():
            shutil.copytree(path, copy, symlinks=True)
        elif path.exists():
            shutil.copy2(path, copy)
        else:
            copies.append((path, None))
            continue
        copies.append((path, copy))
    return copies


def _put_back(copies: list[tuple[Path, Path | None]]) -> None:
    for path, copy in copies:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        elif path.exists() or path.is_symlink():
            path.unlink()
        if copy is None:
            continue
        if copy.is_dir():
            shutil.copytree(copy, path, symlinks=True)
        else:
            shutil.copy2(copy, path)
