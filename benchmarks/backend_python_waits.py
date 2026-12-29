"""Seconds other threads wait for Python beside the backend's repeated reads.

Times what an open Second Brain page and a paired phone ask for again and again, one
at a time: the CPU time the asking thread uses, the wall time, and the time
``core/python_busy.py`` counts as waiting beside it, the number its warning adds up.

    PYTHONPATH=src .venv/bin/python benchmarks/backend_python_waits.py [COPY] [--only NAME]

Without ``COPY`` it times the phone's reads on a generated store. With it, it times the
Second Brain reads: ``COPY`` is a data folder holding a copy of
``second-brains/library.sqlite3``. That library is opened without the background check,
so nothing is indexed or written to the brain's folder; Library health still looks at
the real files its links name. ``--json`` prints the samples.
"""

from __future__ import annotations

import argparse
import json
import logging
import secrets
import statistics
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import uuid4

from gofer.core.python_busy import TICK, _BusyWatch

THREADS = 300
MESSAGES = 40
BODY = "The backend answered this message with a few sentences about the change. " * 65


def measure(action: Callable[[], Any], rounds: int) -> dict[str, Any]:
    """CPU, wall and waited milliseconds of each round of ``action`` on its own thread."""
    samples: dict[str, list[float]] = {"cpu": [], "wall": [], "waited": []}
    for _ in range(rounds):
        watch = _BusyWatch(
            tick=TICK,
            window=3600,
            threshold=3600,
            package="gofer",
            log=logging.getLogger("benchmark"),
        )
        watcher = threading.Thread(target=watch.run, daemon=True)
        used: list[float] = []

        def work(used: list[float] = used) -> None:
            wall, cpu = time.perf_counter(), time.thread_time()
            action()
            used += [time.thread_time() - cpu, time.perf_counter() - wall]

        watcher.start()
        time.sleep(0.1)
        idle = watch.lost
        worker = threading.Thread(target=work)
        worker.start()
        worker.join()
        time.sleep(TICK * 2)
        watch.stopped.set()
        watcher.join()
        samples["cpu"].append(used[0] * 1000)
        samples["wall"].append(used[1] * 1000)
        samples["waited"].append((watch.lost - idle) * 1000)
    return {key: [round(value, 1) for value in values] for key, values in samples.items()}


class _Secrets(dict[str, str]):
    put = dict.__setitem__
    delete = dict.pop


def phone(folder: Path) -> dict[str, Callable[[], Any]]:
    """The desktop window's thread poll and one phone sync, on a nearly full phone share."""
    from gofer.devices.application import DeviceApplication
    from gofer.devices.registry import DeviceRegistry

    registry = DeviceRegistry(folder, _Secrets(), initialize=True)
    peer, pin = str(uuid4()), secrets.token_bytes(32)
    registry.propose(peer, pin, "controller", registry.clock() + 300)
    registry.confirm(peer, pin.hex())
    ready = {"type": "session.ready_ack", "device_id": peer, "trust_revision": 1}
    registry.acknowledge(peer, pin, "controller", ready)
    app = DeviceApplication(registry)
    app.workspace.enable(peer, True)
    context = {
        "project_id": str(uuid4()),
        "resource_ids": [],
        "provider": "codex",
        "model": "model-a",
        "permission_mode": "read-only",
        "project_path": str(folder),
    }
    messages = [
        {"id": f"m{index}", "role": "assistant" if index % 2 else "user", "body": BODY}
        for index in range(MESSAGES)
    ]
    known = {}
    with registry.transaction():
        for index in range(THREADS):
            title, updated = f"Thread {index}", f"2026-12-{index % 28 + 1:02d}"
            shared = app.workspace.exchange(
                peer,
                {"id": f"thread-{index}", "title": title, "updatedAt": updated},
                messages,
                {**context, "title": title},
                None,
            )
            known[shared["thread_id"]] = shared["sync_token"]
    stored = registry.db.execute(
        "SELECT COUNT(*), SUM(LENGTH(value)) FROM device_workspace_threads"
    ).fetchone()
    print(f"{stored[0]} shared threads, {stored[1] / 2**20:.0f} MiB", flush=True)

    def poll() -> None:
        with registry.lock:
            changed = [t for t in known if known[t] != app.workspace.sync_token(peer, t)]
        assert not changed

    def sync() -> None:
        offset: int | None = 0
        seen = 0
        while offset is not None:
            sent[0] += 1
            answer = app.handle(
                peer,
                {
                    "version": 2,
                    "id": str(uuid4()),
                    "thread_id": None,
                    "request_id": str(uuid4()),
                    "sequence": sent[0],
                    "type": "sync.request",
                    "payload": {
                        "after_sequence": cursor[0],
                        "limit": 100,
                        "include_connection": True,
                        "include_thread_details": True,
                        "include_activity": True,
                        "threads_offset": offset,
                    },
                },
            )[-1]
            cursor[0] = answer["sequence"]
            seen += len(answer["payload"]["threads"])
            offset = answer["payload"]["next_threads_offset"]
        assert seen == THREADS, seen

    cursor: list[int | None] = [None]
    sent = [0]
    return {"desktop window's thread poll": poll, "phone sync, every page": sync}


def second_brain(data: Path) -> dict[str, Callable[[], Any]]:
    from gofer.ui.brain_library import HEALTH_RECHECK_SECONDS, BrainLibrary

    library = BrainLibrary(data, start=False, recover=False)
    known = library.snapshot()["revision"]

    def minute() -> None:
        assert library._fs_checked_at is not None
        library._fs_checked_at -= HEALTH_RECHECK_SECONDS + 1
        assert library.poll(known) == {"unchanged": True, "revision": known}

    def changed() -> None:
        library._health_cache = None
        library.recheck_health()
        library.snapshot()

    return {
        "Second Brain poll, minute recheck, nothing new": minute,
        "Second Brain poll between rechecks": lambda: library.poll(known),
        "Second Brain read after a change": changed,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("copy", nargs="?", type=Path)
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--only", default="", help="time only the reads whose name has this")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    results = {}
    with tempfile.TemporaryDirectory() as folder:
        actions = second_brain(args.copy) if args.copy else phone(Path(folder))
        for name, action in actions.items():
            if args.only not in name:
                continue
            action()  # Warm caches; the app has been running for hours.
            results[name] = measure(action, args.rounds)
            cpu, wall, waited = (statistics.median(results[name][k]) for k in results[name])
            print(
                f"{name:48} CPU {cpu:8.1f} ms  wall {wall:8.1f} ms  waited {waited:8.1f} ms",
                flush=True,
            )
    if args.json:
        print(json.dumps(results))


if __name__ == "__main__":
    main()
