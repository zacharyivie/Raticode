"""Recursive native file watchers that start only over a folder tree small enough to watch.

Rem's chat change tracker and the Second Brain index both watch a whole folder tree.
Native recursive registration takes one OS watch per folder, ignored folders included,
so each first counts the tree against its own limits and falls back to scanning when
the tree is too big or the watcher can't start. The trigger service keeps its own
observer, which also reports event-queue overflow.
"""

from __future__ import annotations

from pathlib import Path
from time import monotonic

from watchdog.events import (
    DirCreatedEvent,
    DirDeletedEvent,
    DirModifiedEvent,
    DirMovedEvent,
    FileCreatedEvent,
    FileDeletedEvent,
    FileModifiedEvent,
    FileMovedEvent,
    FileSystemEventHandler,
)
from watchdog.observers import Observer
from watchdog.observers.api import BaseObserver

from gofer.utils.atomic_output import scandir_without_links

WATCH_EVENT_TYPES = (
    FileCreatedEvent,
    FileDeletedEvent,
    FileModifiedEvent,
    FileMovedEvent,
    DirCreatedEvent,
    DirDeletedEvent,
    DirModifiedEvent,
    DirMovedEvent,
)


def watch_scope_is_bounded(
    root: Path, *, max_directories: int, max_entries: int, deadline: float
) -> bool:
    """Whether ``root`` has at most these folders and entries, counted before ``deadline``.

    ``deadline`` is a ``time.monotonic()`` value. Ignored folders such as ``.git`` and
    ``node_modules`` count too, because native recursive registration watches them.
    An unreadable folder or a symbolic link in ``root``'s own path counts as unbounded.
    """
    directories = [root]
    directory_count = 0
    entries = 0
    try:
        while directories:
            directory_count += 1
            if directory_count > max_directories or monotonic() >= deadline:
                return False
            current = directories.pop()
            with scandir_without_links(current) as children:
                for entry in children:
                    entries += 1
                    if entries > max_entries or monotonic() >= deadline:
                        return False
                    if entry.is_dir(follow_symlinks=False):
                        # scandir on a descriptor returns entry.name as its path.
                        # Resolve against the pinned directory just listed.
                        directories.append(current / entry.name)
        return True
    except OSError:
        return False


def start_recursive_observer(root: Path, handler: FileSystemEventHandler) -> BaseObserver | None:
    """Start a recursive watcher on ``root`` for file and folder changes, or return None.

    A network filesystem or exhausted OS watches make scheduling or starting fail with
    OSError or RuntimeError; the half-started observer is then stopped and joined.
    """
    observer = Observer()
    try:
        observer.schedule(handler, str(root), recursive=True, event_filter=list(WATCH_EVENT_TYPES))
        observer.start()
    except (OSError, RuntimeError):
        observer.stop()
        if observer.is_alive():
            observer.join(timeout=2)
        return None
    return observer
