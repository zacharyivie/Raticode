"""RecordFiles: Rem's home's decision record files, their lock and the background check.

What a write commits is covered end to end in test_rem_decision_records.py; these hold
the parts RemHome hands to RecordFiles: the monitor-only check, the lock and the
writer-run callback.
"""

from __future__ import annotations

import ast
import threading
from pathlib import Path

import pytest

import gofer.ui.rem_home_records as records_module
from gofer.ui.rem_home import RemHome
from gofer.ui.rem_home_records import RecordFiles
from tests.unit.test_rem_home import home  # noqa: F401


def test_the_check_starts_only_from_the_monitor_and_once_per_interval(
    monkeypatch: pytest.MonkeyPatch,
):
    on_monitor = [False]
    files = RecordFiles(None, lambda project: False, lambda: on_monitor[0])  # type: ignore[arg-type]
    ran = threading.Semaphore(0)
    monkeypatch.setattr(files, "check", ran.release)
    clock = [1000.0]
    monkeypatch.setattr(records_module.time, "monotonic", lambda: clock[0])
    # A test or request thread that ticks by hand never starts it.
    files.start_check()
    assert files.record_check is None
    on_monitor[0] = True
    files.start_check()
    assert ran.acquire(timeout=5)
    first = files.record_check
    assert first is not None and first.name == "rem-decision-records"
    first.join(5)
    # Not due yet: no second check.
    files.start_check()
    assert files.record_check is first and not ran.acquire(timeout=0.1)
    clock[0] += records_module.RECORD_CHECK_SECONDS
    files.start_check()
    assert ran.acquire(timeout=5) and files.record_check is not first


def test_a_write_waits_for_the_records_lock(monkeypatch: pytest.MonkeyPatch):
    files = RecordFiles(None, lambda project: False, lambda: False)  # type: ignore[arg-type]
    monkeypatch.setattr(files, "_read", lambda project: None)
    done = threading.Event()

    def write_in_thread() -> None:
        assert files.write("/nowhere") == []
        done.set()

    with files.records_lock:
        writer = threading.Thread(target=write_in_thread, daemon=True)
        writer.start()
        assert not done.wait(0.2)
    assert done.wait(5)


def test_the_home_asks_its_own_writer_running_at_call_time(
    home: RemHome,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
):
    # Tests patch home._writer_running on the instance; the record writer must see it.
    monkeypatch.setattr(home, "_writer_running", lambda project: project == "/busy")
    assert home.record_writer.writer_running("/busy") is True
    assert home.record_writer.writer_running("/idle") is False
    assert home.record_writer.store is home.store
    assert home.record_writer.monitor_is_current() is False


def test_the_module_never_imports_rem_home_at_runtime():
    source = Path(records_module.__file__).read_text()
    runtime: list[str] = []
    for node in ast.parse(source).body:
        if isinstance(node, ast.ImportFrom):
            runtime.append(node.module or "")
            runtime.extend(f"{node.module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Import):
            runtime.extend(alias.name for alias in node.names)
    assert not [name for name in runtime if name.startswith("gofer.ui.rem_home.")]
    assert "gofer.ui.rem_home" not in runtime
