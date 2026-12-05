"""Fake helpers that crash on purpose still die by their signal but leave no core dump."""

from __future__ import annotations

import signal
import subprocess
import sys

import pytest

from tests.helpers.no_core_dump import NO_CORE_DUMP

LINUX = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="prctl is Linux-only")


@LINUX
def test_a_fake_that_aborts_is_not_dumpable_and_still_dies_by_sigabrt() -> None:
    # PR_GET_DUMPABLE is 3. The kernel skips the core dump, and systemd-coredump, for a
    # process that isn't dumpable, even when core_pattern pipes to a program.
    script = NO_CORE_DUMP + (
        "import ctypes, os\n"
        "print(ctypes.CDLL(None).prctl(3, 0, 0, 0, 0), flush=True)\n"
        "os.abort()\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, timeout=30
    )
    assert result.stdout.strip() == "0"
    assert result.returncode == -signal.SIGABRT


@LINUX
def test_a_fake_without_the_snippet_would_be_dumpable() -> None:
    script = "import ctypes\nprint(ctypes.CDLL(None).prctl(3, 0, 0, 0, 0))\n"
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, timeout=30
    )
    assert result.stdout.strip() == "1"


def test_the_snippet_runs_quietly_on_every_platform() -> None:
    result = subprocess.run(
        [sys.executable, "-c", NO_CORE_DUMP + "print('ok')"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == "ok\n"
