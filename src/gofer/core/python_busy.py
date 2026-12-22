"""Naming the code that keeps the backend's Python busy while other threads wait for it.

Only one thread runs Python at a time. A thread back from a file, socket or SQLite call
waits for the running one to give Python up, up to ``sys.getswitchinterval()`` (5 ms) each
time, or for a whole C call that keeps it, such as decoding a large JSON record. While
one thread is busy, others that make many such calls slow down a lot: the workflow walk
of the Raticode repository takes about 18 ms alone and over 20 s beside one busy thread.

``start_busy_watch`` starts one daemon thread that sleeps for ``TICK`` and measures how
late it wakes. Idle, it wakes about 0.1 ms late; beside one busy thread, about 5 ms
late on every tick. While it is late it reads ``sys._current_frames()`` and keeps, for
each thread not parked in a lock, socket or selector wait, a place: its innermost frame
in Raticode's own code and up to ``CALLERS`` callers from other Raticode modules, as in
``workspaces.py:748 _registered_workflow_is_in_workspace <- artifacts.py:687
_registered_source <- api.py:445 _registered_rattish_payload``. Places are counted per
whole chain, so one hot line reached from two features shows as two places. Each
``WINDOW`` in which the watch waited for Python more than ``THRESHOLD`` seconds, in late
wake-ups and in its samples' own file reads, is logged once, naming the places seen
most. Only file names, line numbers, function names and route templates are logged,
never values; each place is cut to ``PLACE_CHARS`` so the line stays within 1,000
characters, and a failing log handler can't stop the watch.

A sampled thread isn't always the one holding Python. One back from a file, socket or
SQLite call may be waiting to get Python back, and one in C code that lets other threads
run, such as a SQLite query, runs outside Python; either has the line that made the call
as its innermost frame, and the warning says so.

A thread waiting in Raticode's own code, as in ``with self._lock:`` or ``time.sleep``,
has that code as its innermost frame, the same as a busy one. On Linux the watch reads
each such thread's CPU time across a short pause and leaves out the ones that didn't
run; elsewhere they count as busy.

A thread answering an HTTP request has its route recorded with ``serving_route`` for as
long as it answers, and its place ends in that route's template, as in ``api.py:1639
_rattish_run_directory [GET /api/workflows/*/logs]``. The template has ``*`` for each
parameter, so no workflow ID, other path value or query string is logged. Threads
outside a route, such as Rem's loops, show no route.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from types import FrameType

logger = logging.getLogger(__name__)

# How long the watch sleeps between checks of how late it woke.
TICK = 0.05
# How often the watch decides whether to log.
WINDOW = 60.0
# A window in which the watch waited for Python longer than this many seconds is logged.
THRESHOLD = 5.0
# A wake-up later than this counts and is sampled. Other processes' load makes an idle
# watch up to about 3 ms late now and then; one busy Python thread, 5 ms every tick.
LATE = 0.002
# How many places in the code the warning names.
NAMED_PLACES = 5
# How many callers from other Raticode modules a place names after its innermost frame.
CALLERS = 2
# The longest a place may be; a longer one is cut and ends in "...". Five places, their
# sample counts and the warning's own words then fit in 1,000 characters.
PLACE_CHARS = 136
# The pause between two reads of a thread's CPU time, and what a thread must have run
# between them to count as busy: this share of the time and at least RAN_NS. A busy
# thread runs for at least a switch interval while the watch waits to get Python back.
# One that wakes from a 1 ms sleep a thousand times a second runs about 1% of the time,
# but one wake can be a larger share of a gap barely longer than the pause.
CPU_PAUSE = 0.001
RAN_SHARE = 0.05
RAN_NS = 500_000
# Modules whose code a thread is parked in when it is its innermost frame: lock,
# condition, queue, socket, selector and child process waits.
WAIT_MODULES = frozenset(
    {
        "threading",
        "queue",
        "selectors",
        "socket",
        "ssl",
        "socketserver",
        "subprocess",
        "asyncio.base_events",
        "asyncio.selector_events",
        "multiprocessing.connection",
    }
)


# The route template each thread is answering, by thread ident. Only the thread itself
# writes its entry and the watch only reads it; single dict operations need no lock.
_routes: dict[int, str] = {}


@contextmanager
def serving_route(route: str) -> Iterator[None]:
    """Name ``route``, such as ``GET /api/workflows/*/logs``, in this thread's place.

    Pass the route's template, never the request's path: the warning must hold no values.
    """
    ident = threading.get_ident()
    outer = _routes.get(ident)
    _routes[ident] = route
    try:
        yield
    finally:
        if outer is None:
            _routes.pop(ident, None)
        else:
            _routes[ident] = outer


def start_busy_watch(
    *,
    tick: float = TICK,
    window: float = WINDOW,
    threshold: float = THRESHOLD,
    package: str = "gofer",
    log: logging.Logger = logger,
) -> Callable[[], None]:
    """Start the watch; returns the call that stops it and waits for its thread to end.

    ``package`` is the module name whose frames are named; tests pass their own.
    """
    watch = _BusyWatch(tick=tick, window=window, threshold=threshold, package=package, log=log)
    thread = threading.Thread(target=watch.run, name="python-busy-watch", daemon=True)
    thread.start()

    def stop() -> None:
        watch.stopped.set()
        thread.join(timeout=max(1.0, tick * 4))

    return stop


def _module(frame: FrameType) -> str:
    name = frame.f_globals.get("__name__")
    return name if isinstance(name, str) else ""


def _cpu_ns(native_id: int) -> int | None:
    """The CPU time in ns a thread of this process has run, from Linux's schedstat."""
    try:
        fd = os.open(f"/proc/self/task/{native_id}/schedstat", os.O_RDONLY)
    except OSError:
        return None
    try:
        return int(os.read(fd, 128).split()[0])
    except (OSError, ValueError, IndexError):
        return None
    finally:
        os.close(fd)


def _cut(chain: str, route: str) -> str:
    """``chain`` then ``route`` in at most ``PLACE_CHARS``, cutting ``chain`` first."""
    room = PLACE_CHARS - len(route)
    if room < PLACE_CHARS // 2:  # No route template is this long; cut it all evenly.
        chain, route, room = chain + route, "", PLACE_CHARS
    if len(chain) > room:
        chain = chain[: room - 3] + "..."
    return chain + route


class _BusyWatch:
    """The watch thread's state: time lost and code seen in the window so far."""

    def __init__(
        self, *, tick: float, window: float, threshold: float, package: str, log: logging.Logger
    ) -> None:
        self.tick = tick
        self.window = window
        self.threshold = threshold
        self.package = package
        self.log = log
        self.stopped = threading.Event()
        self.reads_cpu = sys.platform.startswith("linux") and Path("/proc/self/task").is_dir()
        self.lost = 0.0
        self.places: Counter[str] = Counter()

    def run(self) -> None:
        began = time.monotonic()
        while True:
            asleep = time.monotonic()
            ran = time.thread_time()
            if self.stopped.wait(self.tick):
                return
            late = time.monotonic() - asleep - self.tick
            if late > LATE:
                paused = 0.0
                try:
                    paused = self.sample()
                except Exception:  # A sample that fails must not stop the watch.
                    logger.debug("Couldn't sample busy threads", exc_info=True)
                # The sample's own file reads give Python up and wait to get it back too,
                # so the time lost is all of this pass less the tick, the pause and the
                # CPU time this thread ran.
                waited = time.monotonic() - asleep - self.tick - paused
                self.lost += max(late, waited - (time.thread_time() - ran))
            woke = time.monotonic()
            if woke - began >= self.window:
                self.report(woke - began)
                began = woke
                self.lost = 0.0
                self.places.clear()

    def own_place(self, frame: FrameType | None, route: str | None = None) -> str | None:
        """The innermost frame in ``package`` and its callers from other modules, or None.

        Each frame is ``file:line function``, callers after ``<-``, at most ``CALLERS`` of
        them, each from a ``package`` module not named yet, then ``[route]`` when the
        thread is answering one. The frames are cut first, so the route stays whole.
        """
        frames: list[str] = []
        modules: set[str] = set()
        while frame is not None and len(frames) <= CALLERS:
            name = _module(frame)
            if name not in modules and (
                name == self.package or name.startswith(self.package + ".")
            ):
                code = frame.f_code
                frames.append(f"{Path(code.co_filename).name}:{frame.f_lineno} {code.co_name}")
                modules.add(name)
            frame = frame.f_back
        if not frames:
            return None
        return _cut(" <- ".join(frames), f" [{route}]" if route else "")

    def sample(self) -> float:
        """Count the place each thread that isn't waiting runs in ``package``'s code.

        Returns how long it paused to read CPU times.
        """
        seen = self.unparked_places()
        paused = 0.0
        if seen and self.reads_cpu:
            seen = self.ran(seen)
            paused = CPU_PAUSE
        self.places.update(seen.values())
        return paused

    def unparked_places(self) -> dict[int, str]:
        """Each other thread's place in ``package``'s code, less threads parked in a wait.

        The frames go when this returns, so none outlives the sample.
        """
        me = threading.get_ident()
        seen: dict[int, str] = {}
        for ident, frame in sys._current_frames().items():
            if ident == me or _module(frame) in WAIT_MODULES:
                continue
            place = self.own_place(frame, _routes.get(ident))
            if place is not None:
                seen[ident] = place
        return seen

    def ran(self, seen: dict[int, str]) -> dict[int, str]:
        """``seen`` less the threads that barely ran, or ended, across a short pause."""
        native = {t.ident: t.native_id for t in threading.enumerate() if t.native_id is not None}
        before = {
            ident: (native[ident], _cpu_ns(native[ident]), time.monotonic())
            for ident in seen
            if ident in native
        }
        time.sleep(CPU_PAUSE)
        kept = dict(seen)
        for ident, (native_id, used, read_at) in before.items():
            if used is None:
                continue  # Its CPU time couldn't be read, so it may be busy.
            after = _cpu_ns(native_id)
            between = (time.monotonic() - read_at) * 1e9
            # A thread whose CPU time is gone ended during the pause.
            if after is None or after - used < max(RAN_NS, between * RAN_SHARE):
                del kept[ident]
        return kept

    def report(self, elapsed: float) -> None:
        if self.lost <= self.threshold:
            return
        busiest = ", ".join(
            f"{place} ({count} sample{'' if count == 1 else 's'})"
            for place, count in self.places.most_common(NAMED_PLACES)
        )
        try:
            self.log.warning(
                "Backend threads waited %.1f s of the last %.0f s for Python to be free; "
                "busiest code, where a thread may also have been waiting for Python or "
                "running C code that lets other threads run, such as a SQLite query: %s",
                self.lost,
                elapsed,
                busiest or "none found running in Raticode's code",
            )
        except Exception:  # A failing log handler must not stop the watch.
            logger.debug("Couldn't log busy Python", exc_info=True)
