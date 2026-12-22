"""The backend logs which code kept Python busy while its threads waited for it."""

from __future__ import annotations

import logging
import re
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from gofer.core import python_busy

# Ticks short enough to count many late wake-ups in a second, a threshold one busy
# thread passes in about a third of that second, and a window longer than the busy loop.
TICK = 0.01
WINDOW = 1.5
THRESHOLD = 0.1
BUSY_FOR = 1.0


class Records(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)

    def warnings(self) -> list[str]:
        return [r.getMessage() for r in self.records if r.levelno == logging.WARNING]


@pytest.fixture
def records() -> Iterator[tuple[logging.Logger, Records]]:
    log = logging.getLogger(f"test-python-busy-{id(object())}")
    log.propagate = False
    log.setLevel(logging.DEBUG)
    handler = Records()
    log.addHandler(handler)
    yield log, handler
    log.removeHandler(handler)


def spin_in_python(until: float) -> None:
    count = 0
    while time.monotonic() < until:
        count += 1


def sleep_a_lot(until: float) -> None:
    while time.monotonic() < until:
        time.sleep(0.001)


def wait_on_lock(lock: threading.Lock, until: float) -> None:
    lock.acquire(timeout=max(0.0, until - time.monotonic()))


def wait_in_with_lock(lock: threading.Lock, entered: threading.Event) -> None:
    entered.set()
    with lock:
        pass


def lines_of(function: Callable[..., object]) -> set[int]:
    return {line for _, _, line in function.__code__.co_lines() if line is not None}


def entries(message: str) -> list[tuple[list[tuple[str, int, str]], int]]:
    """The places a warning names, busiest first: each one's frames and sample count.

    A place is ``file:line function``, then its callers after `` <- ``.
    """
    named = message.split("busiest code", 1)[1].split(": ", 1)[1]
    found = []
    for chain, count in re.findall(r"(.+?) \((\d+) samples?\)(?:, |$)", named):
        frames = [
            (file, int(line), function)
            for file, line, function in (
                re.fullmatch(r"([\w.]+):(\d+) (\w+)", frame).groups()  # type: ignore[union-attr]
                for frame in chain.split(" <- ")
            )
        ]
        found.append((frames, int(count)))
    return found


def places(message: str) -> list[tuple[str, int, str]]:
    """The innermost frame of each place a warning names, busiest first."""
    return [frames[0] for frames, _ in entries(message)]


def samples_by_function(message: str) -> Counter[str]:
    """How many samples a warning counts for each innermost function it names."""
    counts: Counter[str] = Counter()
    for frames, count in entries(message):
        counts[frames[0][2]] += count
    return counts


def own_module(suffix: str, source: str) -> dict[str, Any]:
    """Run ``source`` as module ``<this module>.<suffix>`` from file ``<suffix>.py``.

    Its functions see this module's names, such as ``spin_in_python``.
    """
    names: dict[str, Any] = {**globals(), "__name__": f"{__name__}.{suffix}"}
    exec(compile(source, f"{suffix}.py", "exec"), names)
    return names


def watch_threads() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name == "python-busy-watch"]


def start(log: logging.Logger) -> Callable[[], None]:
    return python_busy.start_busy_watch(
        tick=TICK, window=WINDOW, threshold=THRESHOLD, package=__name__, log=log
    )


def wait_for_warning(handler: Records, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while not handler.warnings() and time.monotonic() < deadline:
        time.sleep(0.05)


def run_threads(*threads: threading.Thread) -> None:
    for thread in threads:
        thread.daemon = True
        thread.start()


def test_a_busy_python_loop_is_logged_once_naming_its_code(
    records: tuple[logging.Logger, Records],
) -> None:
    log, handler = records
    stop = start(log)
    try:
        run_threads(threading.Thread(target=spin_in_python, args=(time.monotonic() + BUSY_FOR,)))
        wait_for_warning(handler, WINDOW + 5)
    finally:
        stop()

    warnings = handler.warnings()
    assert len(warnings) == 1, warnings
    assert re.match(r"Backend threads waited \d+\.\d s of the last \d+ s", warnings[0])
    file, line, function = places(warnings[0])[0]
    assert (file, function) == ("test_python_busy.py", "spin_in_python")
    assert line in lines_of(spin_in_python)


def test_sleeping_and_lock_waiting_threads_log_nothing_and_stop_ends_the_watch(
    records: tuple[logging.Logger, Records],
) -> None:
    log, handler = records
    lock = threading.Lock()
    lock.acquire()
    until = time.monotonic() + BUSY_FOR
    stop = start(log)
    try:
        assert watch_threads()
        run_threads(
            threading.Thread(target=sleep_a_lot, args=(until,)),
            threading.Thread(target=sleep_a_lot, args=(until,)),
            threading.Thread(target=wait_on_lock, args=(lock, until)),
        )
        time.sleep(WINDOW + 0.5)
    finally:
        stop()
        lock.release()

    assert handler.warnings() == []
    assert watch_threads() == []


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads Linux CPU times")
def test_threads_waiting_in_own_code_are_left_out_of_the_busiest_code(
    records: tuple[logging.Logger, Records],
) -> None:
    log, handler = records
    lock = threading.Lock()
    lock.acquire()
    entered = threading.Event()
    stop = start(log)
    try:
        run_threads(
            threading.Thread(target=wait_in_with_lock, args=(lock, entered)),
            threading.Thread(target=sleep_a_lot, args=(time.monotonic() + BUSY_FOR,)),
        )
        entered.wait(5)
        run_threads(threading.Thread(target=spin_in_python, args=(time.monotonic() + BUSY_FOR,)))
        wait_for_warning(handler, WINDOW + 5)
    finally:
        stop()
        lock.release()

    [warning] = handler.warnings()
    samples = samples_by_function(warning)
    # Both waiting threads have this file's code as their innermost frame, like the busy
    # one; their CPU time is what leaves them out. Without that the sleeping thread
    # outnumbers the busy one, so a stray sample of each is all this allows.
    assert samples.most_common(1)[0][0] == "spin_in_python", warning
    assert samples["spin_in_python"] > sum(samples.values()) / 2, warning
    assert samples["sleep_a_lot"] <= 1, warning
    assert samples["wait_in_with_lock"] <= 1, warning


def test_one_busy_loop_reached_from_two_callers_is_named_once_per_caller(
    records: tuple[logging.Logger, Records],
) -> None:
    log, handler = records
    open_project = own_module(
        "open_project", "def open_project(until):\n    spin_in_python(until)\n"
    )["open_project"]
    refresh_board = own_module(
        "refresh_board", "def refresh_board(until):\n    spin_in_python(until)\n"
    )["refresh_board"]
    stop = start(log)
    try:
        until = time.monotonic() + BUSY_FOR
        run_threads(
            threading.Thread(target=open_project, args=(until,)),
            threading.Thread(target=refresh_board, args=(until,)),
        )
        wait_for_warning(handler, WINDOW + 5)
    finally:
        stop()

    [warning] = handler.warnings()
    callers = set()
    for frames, _ in entries(warning):
        file, line, function = frames[0]
        if function != "spin_in_python":
            continue
        assert file == "test_python_busy.py" and line in lines_of(spin_in_python), warning
        assert len(frames) == 2, warning
        callers.add(frames[1])
    # The same loop shows as its own place for each caller.
    assert callers == {
        ("open_project.py", 2, "open_project"),
        ("refresh_board.py", 2, "refresh_board"),
    }, warning


def test_five_long_places_keep_the_warning_within_a_thousand_characters(
    records: tuple[logging.Logger, Records],
) -> None:
    log, handler = records
    watch = python_busy._BusyWatch(
        tick=TICK, window=WINDOW, threshold=THRESHOLD, package=__name__, log=log
    )
    long = "x" * 80
    for number in range(5):
        # Three modules deep, each function named far past what a place may hold.
        inner = own_module(
            f"inner{number}",
            f"import sys\ndef inner_{number}_{long}():\n    return sys._getframe()\n",
        )
        middle = own_module(
            f"middle{number}",
            f"def middle_{number}_{long}(inner):\n    return inner()\n",
        )
        outer = own_module(
            f"outer{number}",
            f"def outer_{number}_{long}(middle, inner):\n    return middle(inner)\n",
        )
        frame = outer[f"outer_{number}_{long}"](
            middle[f"middle_{number}_{long}"], inner[f"inner_{number}_{long}"]
        )
        place = watch.own_place(frame)
        del frame
        assert place is not None
        assert place.startswith(f"inner{number}.py:3 inner_{number}_x"), place
        assert len(place) == python_busy.PLACE_CHARS and place.endswith("..."), place
        watch.places[place] = 9_999_999 - number
    watch.lost = 9999.9
    watch.report(9999.0)

    [warning] = handler.warnings()
    assert warning.count(" samples)") == 5, warning
    assert len(warning) <= 1000, len(warning)
    assert "waiting for Python or running C code that lets other threads run" in warning


def test_a_failing_log_handler_does_not_stop_the_watch() -> None:
    class FailsOnce(logging.Logger):
        def __init__(self) -> None:
            super().__init__("fails-once")
            self.calls = 0

        def warning(self, msg: object, *args: object, **kwargs: object) -> None:  # type: ignore[override]
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("handler broke")

    log = FailsOnce()
    stop = python_busy.start_busy_watch(
        tick=TICK, window=0.5, threshold=0.05, package=__name__, log=log
    )
    try:
        spin_in_python(time.monotonic() + 0.1)
        run_threads(threading.Thread(target=spin_in_python, args=(time.monotonic() + 1.6,)))
        deadline = time.monotonic() + 6
        while log.calls < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
        assert watch_threads()
    finally:
        stop()
    assert log.calls >= 2


ROUTE_WORKFLOW_ID = "secret-flow-7f3a"


class HandlerFailed(Exception):
    pass


def route_handler(tmp_path: Any, monkeypatch: pytest.MonkeyPatch, payload: Any) -> Any:
    """A request handler whose workflow logs route runs ``payload`` and sends nothing."""
    from email.message import Message

    from gofer.ui import server

    handler = server.GoferUiRequestHandler.__new__(server.GoferUiRequestHandler)
    handler.headers = Message()
    monkeypatch.setattr(handler, "_request_data_dir", lambda query: tmp_path)
    monkeypatch.setattr(handler, "_send_json", lambda *args, **kwargs: None)
    monkeypatch.setattr(server, "list_workflow_run_logs_payload", payload)
    return handler


def logs_path() -> Any:
    from urllib.parse import urlparse

    return urlparse(f"/api/workflows/{ROUTE_WORKFLOW_ID}/logs?status=failed&q=hidden-words")


def spin_until(done: list[bool]) -> None:
    # A plain flag: a call into threading would be sampled as a wait and left out.
    while not done:
        pass


def test_a_thread_inside_a_route_handler_names_the_route_template_only(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    inside = threading.Event()
    done: list[bool] = []

    def read_logs(workflow_id: str, data_dir: Any, **kwargs: Any) -> list[object]:
        assert workflow_id == ROUTE_WORKFLOW_ID
        inside.set()
        spin_until(done)
        return []

    handler = route_handler(tmp_path, monkeypatch, read_logs)
    answering = threading.Thread(target=handler._answer_route, args=("GET", logs_path()))
    outside = threading.Thread(target=spin_until, args=(done,))
    run_threads(answering, outside)
    watch = python_busy._BusyWatch(
        tick=TICK, window=WINDOW, threshold=THRESHOLD, package=__name__, log=logging.getLogger()
    )
    try:
        assert inside.wait(5)
        seen = watch.unparked_places()
    finally:
        done.append(True)
        answering.join(5)
        outside.join(5)

    place = seen[answering.ident]  # type: ignore[index]
    assert place.startswith("test_python_busy.py:"), place
    assert place.endswith(" [GET /api/workflows/*/logs]"), place
    assert len(place) <= python_busy.PLACE_CHARS
    for value in (ROUTE_WORKFLOW_ID, "failed", "hidden-words", "?"):
        assert value not in place, place
    # A thread outside any route shows no route.
    assert "[" not in seen[outside.ident], seen  # type: ignore[index]
    assert answering.ident not in python_busy._routes


def test_a_route_entry_is_removed_after_its_handler_raises(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    during: list[str | None] = []

    def read_logs(workflow_id: str, data_dir: Any, **kwargs: Any) -> list[object]:
        during.append(python_busy._routes.get(threading.get_ident()))
        raise HandlerFailed()

    handler = route_handler(tmp_path, monkeypatch, read_logs)
    with pytest.raises(HandlerFailed):
        handler._answer_route("GET", logs_path())

    assert during == ["GET /api/workflows/*/logs"]
    assert threading.get_ident() not in python_busy._routes


def test_a_route_keeps_its_whole_template_when_the_frames_are_cut() -> None:
    watch = python_busy._BusyWatch(
        tick=TICK, window=WINDOW, threshold=THRESHOLD, package=__name__, log=logging.getLogger()
    )
    inner = own_module(
        "inner_long", f"import sys\ndef inner_{'x' * 160}():\n    return sys._getframe()\n"
    )
    frame = inner[f"inner_{'x' * 160}"]()
    route = "POST /api/workflows/*/approvals/*/*/approve"
    place = watch.own_place(frame, route)
    del frame
    assert place is not None
    assert len(place) == python_busy.PLACE_CHARS, place
    assert place.startswith("inner_long.py:3 inner_x") and place.endswith(f"... [{route}]")
