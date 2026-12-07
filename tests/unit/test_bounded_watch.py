from __future__ import annotations

import time
from typing import Any

import pytest
from watchdog.events import FileSystemEventHandler

from gofer.utils import bounded_watch


def _limits(**overrides: Any) -> dict[str, Any]:
    limits = {"max_directories": 100, "max_entries": 100, "deadline": time.monotonic() + 5}
    limits.update(overrides)
    return limits


def test_scope_counts_ignored_folders_against_both_limits(tmp_path):
    root = tmp_path / "tree"
    nested = root / "node_modules" / "pkg"
    nested.mkdir(parents=True)
    (nested / "index.js").write_text("")
    assert bounded_watch.watch_scope_is_bounded(root, **_limits())
    # Root, node_modules and pkg are three folders; node_modules, pkg and index.js three entries.
    assert bounded_watch.watch_scope_is_bounded(root, **_limits(max_directories=3))
    assert not bounded_watch.watch_scope_is_bounded(root, **_limits(max_directories=2))
    assert bounded_watch.watch_scope_is_bounded(root, **_limits(max_entries=3))
    assert not bounded_watch.watch_scope_is_bounded(root, **_limits(max_entries=2))


def test_scope_past_its_deadline_is_unbounded(tmp_path):
    assert not bounded_watch.watch_scope_is_bounded(
        tmp_path, **_limits(deadline=time.monotonic() - 1)
    )


def test_scope_does_not_follow_links(tmp_path):
    target = tmp_path / "target"
    (target / "deep").mkdir(parents=True)
    (tmp_path / "root").mkdir()
    (tmp_path / "root" / "link").symlink_to(target, target_is_directory=True)
    assert bounded_watch.watch_scope_is_bounded(tmp_path / "root", **_limits(max_directories=1))
    # A link in the root's own path is refused rather than followed.
    assert not bounded_watch.watch_scope_is_bounded(tmp_path / "root" / "link", **_limits())


def test_missing_root_is_unbounded(tmp_path):
    assert not bounded_watch.watch_scope_is_bounded(tmp_path / "missing", **_limits())


@pytest.mark.parametrize("failure", [OSError("no watches left"), RuntimeError("cannot add watch")])
def test_observer_that_cannot_start_is_stopped_and_dropped(tmp_path, monkeypatch, failure):
    calls: list[str] = []

    class Refusing:
        def schedule(self, handler, path, *, recursive, event_filter):
            calls.append("schedule")
            assert recursive and set(event_filter) == set(bounded_watch.WATCH_EVENT_TYPES)

        def start(self):
            raise failure

        def stop(self):
            calls.append("stop")

        def is_alive(self):
            return True

        def join(self, timeout):
            calls.append("join")

    monkeypatch.setattr(bounded_watch, "Observer", Refusing)
    assert bounded_watch.start_recursive_observer(tmp_path, FileSystemEventHandler()) is None
    assert calls == ["schedule", "stop", "join"]


def test_observer_starts_and_reports_a_new_file(tmp_path):
    seen: list[str] = []

    class Handler(FileSystemEventHandler):
        def on_any_event(self, event):
            seen.append(str(event.src_path))

    observer = bounded_watch.start_recursive_observer(tmp_path, Handler())
    if observer is None:
        pytest.skip("Native filesystem watcher unavailable")
    try:
        (tmp_path / "new.txt").write_text("new")
        deadline = time.monotonic() + 3
        while not any(path.endswith("new.txt") for path in seen):
            if time.monotonic() >= deadline:
                pytest.fail("Watcher missed a new file")
            time.sleep(0.01)
    finally:
        observer.stop()
        observer.join(timeout=2)
