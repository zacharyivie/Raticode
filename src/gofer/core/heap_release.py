"""Give memory the backend has freed back to the system.

On Linux with glibc, the allocator raises its mmap threshold each time a large block
is freed, so after the first few, blocks of hundreds of kilobytes (Rem's run records
average about 480 KB) are placed in the heap instead of their own mappings. Once
freed, small blocks allocated between them keep the heap from shrinking. A backend
that read every run once at startup kept about 1.5 GB it no longer used, measured on
a copy of a real 1.9 GB Rem database, and the system moved that memory to swap.

Fixing the threshold keeps large blocks in their own mappings, which go back to the
system as soon as they are freed. A regular trim returns the whole free pages left
inside every thread's heap. Other platforms and C libraries are left as they are.
"""

from __future__ import annotations

import ctypes
import logging
import platform
import sys
import threading
from collections.abc import Callable

_logger = logging.getLogger(__name__)

# mallopt's parameter number for the mmap threshold (glibc's malloc.h).
M_MMAP_THRESHOLD = -3
# Blocks at least this large get their own mapping. glibc's starting value; setting it
# explicitly is what stops glibc from raising it.
MMAP_THRESHOLD_BYTES = 256 * 1024
# How often the backend trims. A trim of a 130 MB heap took 4 ms.
RELEASE_INTERVAL_SECONDS = 60.0


def _glibc() -> ctypes.CDLL | None:
    if not sys.platform.startswith("linux") or platform.libc_ver()[0] != "glibc":
        return None
    try:
        return ctypes.CDLL("libc.so.6")
    except OSError:
        return None


def keep_large_blocks_returnable() -> bool:
    """Fix glibc's mmap threshold, so freed large blocks go back at once. False elsewhere."""
    libc = _glibc()
    return bool(libc and libc.mallopt(M_MMAP_THRESHOLD, MMAP_THRESHOLD_BYTES))


def release_freed_memory() -> bool:
    """Return whole free pages in every heap to the system. False where nothing can."""
    libc = _glibc()
    if libc is None:
        return False
    libc.malloc_trim(0)
    return True


def start_heap_release(interval: float = RELEASE_INTERVAL_SECONDS) -> Callable[[], None]:
    """Set the threshold now and trim every ``interval`` seconds; returns the stop call."""
    if not keep_large_blocks_returnable():
        return lambda: None
    stopped = threading.Event()

    def loop() -> None:
        while not stopped.wait(interval):
            try:
                release_freed_memory()
            except Exception:  # pragma: no cover - a C call that doesn't raise
                _logger.debug("Couldn't return freed memory to the system", exc_info=True)

    threading.Thread(target=loop, daemon=True, name="raticode-heap-release").start()
    return stopped.set
