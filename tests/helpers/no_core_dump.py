"""A first line for fake helpers that die by a signal on purpose, so they leave no core dump.

Some tests run a stand-in helper that calls os.abort() or raises SIGTRAP, so the code
under test can report a signal death. On Linux each of those deaths used to start
systemd-coredump and store a core file. Setting RLIMIT_CORE to 0 doesn't stop that:
when core_pattern pipes to a program, the kernel ignores RLIMIT_CORE. Marking the
process not dumpable (prctl PR_SET_DUMPABLE, 0) makes the kernel skip the core dump
entirely, while the process still dies by the same signal.

Put NO_CORE_DUMP at the very start of the fake's Python source. The setting is reset
when a process runs a new program, so it has to run in the process that crashes.
"""

from __future__ import annotations

PR_SET_DUMPABLE = 4

NO_CORE_DUMP = f"""\
import sys as _no_core_sys
if _no_core_sys.platform.startswith("linux"):
    import ctypes as _no_core_ctypes
    _no_core_ctypes.CDLL(None).prctl({PR_SET_DUMPABLE}, 0, 0, 0, 0)
del _no_core_sys
"""
