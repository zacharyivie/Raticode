"""Time Rem's scheduling loop and run saves with a long list of threads in the window.

The window sends Rem every thread it has. ``RemHome.tick`` runs four times a second and
reads the config of every run under way; each save of a run writes that run back. This
times both, and a workflow scan of a project beside the running loop, because the loop
holds Python while it decodes JSON and everything else in the backend waits.

Usage, from the repository root:

    PYTHONPATH=src .venv/bin/python benchmarks/rem_saved_threads.py [COPY_OF_A_DATA_FOLDER]

With a folder (a copy of Rem's ``rem-home.sqlite3``, never the live one: the probe changes
runs) it times that store. Without one it fills throwaway stores with 100, 1,000 and 3,000
threads. To compare two commits, run it with each one's ``src`` as PYTHONPATH, in turns.
"""

from __future__ import annotations

import json
import statistics
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import gofer.ui.rem_home as rem_home
from gofer.rattish.project_scan import scan_project_workflows
from gofer.ui.chat_jobs import ChatJobs
from gofer.ui.chat_steering import ChatSteering
from gofer.ui.rem_home import RemHome
from gofer.ui.rem_home_models import Recipe

# As on the maintainer's computer: eight workers, and four older runs whose result is
# unknown, which the loop keeps watching too.
WORKERS = 8
UNKNOWN = 4
ROUNDS = 40
SCANS = 40
REPOSITORY = Path(__file__).resolve().parents[1]


def open_home(data: Path) -> RemHome:
    def generate(*_: Any) -> dict[str, Any]:
        raise RuntimeError("The benchmark never asks a model")

    home = RemHome(
        data,
        source=None,
        jobs=ChatJobs(data),
        steering=ChatSteering(data),
        authorize=lambda config, root: None,
        generate=generate,
        start=False,
        quiet_seconds=0,
    )
    # This process owns the store already, so the first tick skips recovery, and nothing
    # hourly or on a timer runs inside a sample.
    home.owned = True
    never = float("inf")
    home.next_cleanup = home.next_self_work = home.next_plan_check = never
    home.next_computer_goal = never
    home.plans_due = False
    home.db_snapshots.tick = lambda: None
    home.deliver_outcomes = lambda **_: None
    return home


def fill(home: RemHome, threads: int) -> None:
    root = "/home/someone/Projects/example/example"
    listed = [
        {
            "archived": False,
            "id": f"00000000-0000-4000-8000-{number:012d}",
            "projectRoot": root,
            "title": f"Thread {number}: " + "what the user asked for in it, in some words. " * 2,
            "updatedAt": "2026-12-22T16:16:11.366Z",
        }
        for number in range(threads)
    ]
    home.configure({"provider": "codex", "workspace_snapshot": {"threads": listed}})
    with home.store.connect() as db:
        config = home.store.setting(db, "config")
        for number in range(WORKERS + UNKNOWN):
            recipe = Recipe.model_validate(
                {
                    "title": f"Task {number}",
                    "prompt": "Check the export. " * 200,
                    "type": "research",
                    "acceptance_criteria": [{"id": "check", "description": "It was checked"}],
                }
            )
            task = home.store.add_task(db, recipe)
            task["next_occurrence_at"] = None
            home.store.put(db, "tasks", task)
            home.store.add_run(db, task, f"bench:{number}", config)


def watch_runs(home: RemHome) -> list[str]:
    """Mark the newest runs as under way or unknown, and give the first ones a worker."""
    alive = threading.Event()
    worker = threading.Thread(target=alive.wait, daemon=True)
    worker.start()
    with home.store.connect() as db:
        for table in ("outbox", "lease"):
            db.execute(f"DELETE FROM {table}")
        conversation = home.store.setting(db, "conversation")
        conversation.update(turn_state="idle", waiting=[], processed=conversation.get("pending"))
        home.store.set_setting(db, "conversation", conversation)
        found = [
            row[0]
            for row in db.execute(
                "SELECT id FROM runs ORDER BY rowid DESC LIMIT ?", (WORKERS + UNKNOWN,)
            )
        ]
        db.execute(
            "UPDATE runs SET state='succeeded', body=json_set(body, '$.state', 'succeeded') "
            "WHERE state NOT IN ('succeeded', 'blocked', 'cancelled', 'failed')"
        )
        for number, identity in enumerate(found):
            run = home.store.get(db, "runs", identity)
            run.update(state="executing" if number < WORKERS else "outcome_unknown")
            run.pop("pending_recipe", None)
            home.store.put(db, "runs", run)
    active = found[:WORKERS]
    home.workers = {identity: (worker, threading.Event()) for identity in active}
    return active


def written() -> int:
    """Bytes this process passed to write calls so far, or 0 where Linux's count is missing."""
    try:
        lines = Path("/proc/self/io").read_text(encoding="ascii").splitlines()
    except OSError:
        return 0
    return next(int(line.split()[1]) for line in lines if line.startswith("wchar"))


def sampled(step: Callable[[], object], rounds: int = ROUNDS) -> dict[str, float]:
    """Median time of ``step``: this thread's CPU, and by the clock, in milliseconds."""
    step()
    cpu, wall = [], []
    for _ in range(rounds):
        started, used = time.perf_counter(), time.thread_time()
        step()
        cpu.append(1000 * (time.thread_time() - used))
        wall.append(1000 * (time.perf_counter() - started))
    return {
        "cpu_ms": round(statistics.median(cpu), 3),
        "wall_ms": round(statistics.median(wall), 3),
    }


def scans_beside_the_loop(home: RemHome) -> dict[str, float]:
    """A project's workflow scan while the loop ticks at the app's own pace."""
    stop = threading.Event()

    def loop() -> None:
        while not stop.is_set():
            home.tick()
            stop.wait(0.25)

    ticking = threading.Thread(target=loop, daemon=True)
    ticking.start()
    times = []
    try:
        for _ in range(SCANS):
            started = time.perf_counter()
            scan_project_workflows(REPOSITORY)
            times.append(1000 * (time.perf_counter() - started))
            # Spread the samples over the loop's quarter second.
            time.sleep(0.037)
    finally:
        stop.set()
        ticking.join()
    times.sort()
    return {
        "p50_ms": round(statistics.median(times), 1),
        "p90_ms": round(times[int(0.9 * len(times))], 1),
    }


def measure(home: RemHome) -> dict[str, Any]:
    active = watch_runs(home)
    result: dict[str, Any] = {"tick": sampled(home.tick)}
    # A tick that started, stopped or changed a run would time something else.
    assert set(home.workers) == set(active)
    before = written()
    result["save a run"] = sampled(lambda: home._update(active[0], turn_label="Working"))
    result["save a run"]["bytes_written"] = round((written() - before) / (ROUNDS + 1))

    def settings() -> None:
        with home.store.read() as db:
            home.store.setting(db, "config")

    result["read Rem's settings"] = sampled(settings)
    result["workflow scan beside the loop"] = scans_beside_the_loop(home)
    return result


def main() -> None:
    source = {"source": str(Path(rem_home.__file__).parents[2])}
    if len(sys.argv) > 1:
        started = time.perf_counter()
        home = open_home(Path(sys.argv[1]))
        try:
            rem_home.SLIM_PAUSE_SECONDS = 0.0
            home.slim_runs()
            upgrade = {"open_and_upgrade_s": round(time.perf_counter() - started, 1)}
            print(json.dumps({**source, **upgrade, **measure(home)}))
        finally:
            home.close()
        return
    for threads in (100, 1000, 3000):
        with tempfile.TemporaryDirectory(prefix="rem-threads-bench-") as folder:
            home = open_home(Path(folder))
            try:
                fill(home, threads)
                print(json.dumps({**source, "threads": threads, **measure(home)}))
            finally:
                home.close()


if __name__ == "__main__":
    main()
