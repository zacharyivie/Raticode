"""Every synchronous child stops through stop_process_tree, helpers included."""

from __future__ import annotations

import os
import shlex
import signal
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from gofer.core import provider_accounts as accounts
from gofer.core import provider_auth as auth
from gofer.rattish import web_render
from gofer.ui import brain_pdf, worktree_setup
from gofer.utils import process as process_module

POSIX = pytest.mark.skipif(os.name == "nt", reason="checks POSIX process groups")

# A leader that leaves a helper behind: SIGTERM ends sh's `wait`, not the sleep.
HELPER = "sleep 300 & echo $! > pid; wait"
# The helper also ignores SIGTERM, so only the group's SIGKILL can end it.
STUBBORN_HELPER = "(trap '' TERM; exec sleep 300) & echo $! > pid; wait"


def _helper_pid(pid_file: Path, timeout: float = 10.0) -> int:
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        text = pid_file.read_text().strip() if pid_file.exists() else ""
        if text.isdigit():
            return int(text)
        time.sleep(0.02)
    raise AssertionError(f"the helper never wrote {pid_file}")


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:
        # A killed helper whose parent already exited waits as a zombie for init.
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except (OSError, IndexError):
        return True
    return state != "Z"


def _gone_soon(pid: int, timeout: float = 5.0) -> bool:
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        if not _alive(pid):
            return True
        time.sleep(0.05)
    return False


@pytest.fixture
def helpers() -> Iterator[list[int]]:
    """Helper PIDs a test saw; any left running are killed so a failure leaks nothing."""
    seen: list[int] = []
    yield seen
    for pid in seen:
        if _alive(pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass


def _start(cwd: Path, script: str = HELPER) -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        ["sh", "-c", script],
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def _stops_helper(
    tmp_path: Path, helpers: list[int], stop: Callable[[subprocess.Popen[bytes]], None]
) -> subprocess.Popen[bytes]:
    process = _start(tmp_path)
    helper = _helper_pid(tmp_path / "pid")
    helpers.append(helper)
    stop(process)
    assert process.returncode is not None
    assert _gone_soon(helper), "the child's helper outlived the stop"
    return process


@POSIX
def test_stop_process_tree_ends_the_helper(tmp_path: Path, helpers: list[int]) -> None:
    _stops_helper(tmp_path, helpers, process_module.stop_process_tree)


@POSIX
def test_stop_process_tree_kills_the_group_after_the_leader_exited(
    tmp_path: Path, helpers: list[int]
) -> None:
    process = _start(tmp_path, STUBBORN_HELPER)
    helper = _helper_pid(tmp_path / "pid")
    helpers.append(helper)
    started = time.monotonic()
    process_module.stop_process_tree(process, grace=1.0)
    # sh took the SIGTERM and exited; the sleep that ignores it got the group's SIGKILL.
    assert process.returncode == -signal.SIGTERM
    assert time.monotonic() - started < 5
    assert _gone_soon(helper)


@POSIX
def test_stop_process_tree_kills_a_child_that_leads_no_group(tmp_path: Path) -> None:
    process = subprocess.Popen(["sleep", "300"], stdin=subprocess.DEVNULL)
    process_module.stop_process_tree(process)
    assert process.returncode == -signal.SIGKILL


@POSIX
def test_a_cancelled_account_sign_in_leaves_no_helper(tmp_path: Path, helpers: list[int]) -> None:
    scratch = tmp_path / "scratch"
    scratch.mkdir()

    def stop(process: subprocess.Popen[bytes]) -> None:
        sign_in = accounts._SignIn(process=process, folder=tmp_path, scratch=scratch, label="CLI")
        accounts.SignIns()._stop(sign_in)

    _stops_helper(tmp_path, helpers, stop)
    assert not scratch.exists()


@POSIX
def test_a_cancelled_provider_login_leaves_no_helper(tmp_path: Path, helpers: list[int]) -> None:
    _stops_helper(tmp_path, helpers, auth.ProviderAuthSessions._stop)


@POSIX
def test_worktree_setup_past_its_time_limit_leaves_no_helper(
    tmp_path: Path, helpers: list[int]
) -> None:
    found: list[int] = []

    def watch() -> None:
        found.append(_helper_pid(tmp_path / "pid"))

    watcher = threading.Thread(target=watch)
    watcher.start()
    step = worktree_setup._run_command(
        HELPER, tmp_path, dict(os.environ), time.monotonic() + 1.5, None
    )
    watcher.join()
    helpers.extend(found)
    assert step["ok"] is False
    assert found and _gone_soon(found[0])


@POSIX
def test_a_pdf_reader_that_never_starts_leaves_no_helper(
    tmp_path: Path, helpers: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    pid_file = tmp_path / "pid"
    script = HELPER.replace("> pid", f"> {shlex.quote(str(pid_file))}")
    monkeypatch.setattr(brain_pdf, "_command", lambda: ["sh", "-c", script])
    monkeypatch.setattr(brain_pdf, "STARTUP_LIMIT", 1.0)
    with pytest.raises(brain_pdf.PdfReaderNotStarted):
        brain_pdf.read_pdf(b"%PDF-1.7", max_text=1024)
    helper = _helper_pid(pid_file, timeout=0.5)
    helpers.append(helper)
    assert _gone_soon(helper)


@POSIX
def test_a_timed_out_page_render_leaves_no_helper(tmp_path: Path, helpers: list[int]) -> None:
    pid_file = tmp_path / "pid"
    browser = tmp_path / "browser"
    browser.write_text(
        "#!/bin/sh\n" + HELPER.replace("> pid", f"> {shlex.quote(str(pid_file))}") + "\n"
    )
    browser.chmod(0o755)
    with pytest.raises(web_render.RenderError):
        web_render.render_page(
            "http://site.test/",
            browser=str(browser),
            scratch_dir=tmp_path / "scratch",
            timeout_seconds=1.5,
        )
    helper = _helper_pid(pid_file, timeout=0.5)
    helpers.append(helper)
    assert _gone_soon(helper)


class _FakeWindowsProcess:
    pid = 4321

    def __init__(self, *, exits: bool = True) -> None:
        self.returncode: int | None = None
        self.exits = exits
        self.killed = False
        self.waits: list[float | None] = []

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        self.waits.append(timeout)
        if self.returncode is None:
            raise subprocess.TimeoutExpired("child", timeout or 0)
        return self.returncode

    def kill(self) -> None:
        self.killed = True
        self.returncode = 1


@pytest.fixture
def windows(monkeypatch: pytest.MonkeyPatch) -> list[tuple[list[str], dict[str, Any]]]:
    calls: list[tuple[list[str], dict[str, Any]]] = []
    monkeypatch.setattr(process_module.sys, "platform", "win32")
    monkeypatch.setattr(process_module.os, "name", "nt")
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    monkeypatch.setattr(
        process_module.os,
        "killpg",
        lambda *_args: pytest.fail("Windows has no process groups to signal"),
        raising=False,
    )
    return calls


def test_windows_stops_the_tree_with_taskkill_then_forces_it(
    windows: list[tuple[list[str], dict[str, Any]]], monkeypatch: pytest.MonkeyPatch
) -> None:
    child = _FakeWindowsProcess()

    def run(command: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
        windows.append((command, options))
        if "/F" in command:
            child.returncode = 1
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(process_module.subprocess, "run", run)
    process_module.stop_process_tree(child, grace=3)  # type: ignore[arg-type]
    assert [command for command, _ in windows] == [
        ["taskkill", "/PID", "4321", "/T"],
        ["taskkill", "/PID", "4321", "/T", "/F"],
    ]
    for _, options in windows:
        assert options["timeout"] == process_module._TASKKILL_SECONDS
        assert options["creationflags"] == 0x08000000
        assert options["check"] is False
    # The polite taskkill got the grace period before the forced one.
    assert child.waits[0] == 3
    assert child.killed is False


@pytest.mark.parametrize(
    "failure",
    [FileNotFoundError("taskkill"), subprocess.TimeoutExpired(["taskkill"], 10)],
)
def test_windows_falls_back_to_killing_the_child_when_taskkill_fails(
    windows: list[tuple[list[str], dict[str, Any]]],
    monkeypatch: pytest.MonkeyPatch,
    failure: Exception,
) -> None:
    child = _FakeWindowsProcess()

    def run(command: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
        windows.append((command, options))
        raise failure

    monkeypatch.setattr(process_module.subprocess, "run", run)
    process_module.stop_process_tree(child)  # type: ignore[arg-type]
    assert len(windows) == 2
    assert child.killed is True
    assert child.returncode == 1


def test_taskkill_appears_only_in_the_process_helpers() -> None:
    root = Path(__file__).resolve().parents[2] / "src" / "gofer"
    users = sorted(
        str(path.relative_to(root))
        for path in root.rglob("*.py")
        if "taskkill" in path.read_text(encoding="utf-8")
    )
    assert users == [str(Path("utils") / "process.py")]
