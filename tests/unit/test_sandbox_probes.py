"""The real-sandbox tests' probe helper fails whenever a probe proves nothing."""

from __future__ import annotations

import os
import shlex
import sys
from pathlib import Path

import pytest

from tests.helpers.sandbox_probes import run_probe

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the probes run sh")


def _folder(tmp_path: Path) -> tuple[Path, str]:
    folder = tmp_path / "secret folder"
    folder.mkdir()
    (folder / "key").write_text("key", encoding="utf-8")
    script = (
        f"cat {shlex.quote(str(folder / 'key'))} && echo READ-KEY; "
        f"touch {shlex.quote(str(folder / 'planted'))} && echo PLANTED; echo RAN"
    )
    return folder, script


def test_a_sandbox_that_does_nothing_fails(tmp_path: Path) -> None:
    folder, script = _folder(tmp_path)
    with pytest.raises(AssertionError, match=r"let the probe print \['READ-KEY', 'PLANTED'\]"):
        run_probe(
            script,
            ["sh", "-c", script],
            forbidden=["READ-KEY", "PLANTED"],
            allowed=["RAN"],
            restore=[folder],
        )


def test_a_probe_that_never_reaches_its_target_fails(tmp_path: Path) -> None:
    folder, script = _folder(tmp_path)
    (folder / "key").unlink()  # a mistyped path looks the same
    with pytest.raises(AssertionError, match=r"never printed \['READ-KEY'\]"):
        run_probe(
            script,
            ["false", "sh", "-c", script],
            forbidden=["READ-KEY", "PLANTED"],
            allowed=["RAN"],
            restore=[folder],
        )


def test_a_sandboxed_run_that_prints_nothing_fails(tmp_path: Path) -> None:
    folder, script = _folder(tmp_path)
    with pytest.raises(AssertionError, match=r"sandboxed run never printed \['RAN'\]"):
        run_probe(
            script,
            ["false", "sh", "-c", script],
            forbidden=["READ-KEY", "PLANTED"],
            allowed=["RAN"],
            restore=[folder],
        )


def test_the_sandbox_command_must_run_the_same_script(tmp_path: Path) -> None:
    _, script = _folder(tmp_path)
    with pytest.raises(AssertionError, match="must end in sh -c"):
        run_probe("echo RAN", ["sh", "-c", script], forbidden=["READ-KEY"], allowed=["RAN"])


@pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0,
    reason="needs file permissions that apply to this user",
)
def test_a_working_sandbox_passes_and_the_bare_runs_changes_are_put_back(tmp_path: Path) -> None:
    folder, script = _folder(tmp_path)
    # Stands in for a sandbox: it locks the folder, then runs the probe.
    lock = (
        "import os, sys; "
        f"os.chmod({str(folder / 'key')!r}, 0); os.chmod({str(folder)!r}, 0o500); "
        "os.execvp(sys.argv[1], sys.argv[1:])"
    )
    try:
        result = run_probe(
            script,
            [sys.executable, "-c", lock, "sh", "-c", script],
            forbidden=["READ-KEY", "PLANTED"],
            allowed=["RAN"],
            restore=[folder],
        )
    finally:
        folder.chmod(0o700)
        (folder / "key").chmod(0o600)
    assert "RAN" in result.stdout
    # The bare run planted a file; it was removed before the sandboxed run.
    assert sorted(path.name for path in folder.iterdir()) == ["key"]
